"""Operator command for institution sign-in providers.

Whoever controls a provider can sign in as anyone on that institution's
roster, so providers are added here by the platform operator after checking
with the institution's IT team, not from the institution admin screens.

    python -m alita.sso add --institution dim --slug dim-google \\
        --name "DIM Google Workspace" --issuer https://accounts.google.com \\
        --client-id 1234.apps.googleusercontent.com \\
        --secret-env OIDC_DIM_GOOGLE_SECRET --domains dim.edu
    python -m alita.sso list
    python -m alita.sso disable dim-google
    python -m alita.sso enable dim-google
    python -m alita.sso policy dim --sso-only on     # or off; no flag: show

The client secret itself goes in the API's environment under the name given
with --secret-env; it is never stored in the database.
"""

from __future__ import annotations

import argparse
import re
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import audit, oidc, rls, sign_in_policy
from alita.models import (
    AccountSetupToken,
    AuthSession,
    IdentityProvider,
    Institution,
    Membership,
    User,
)

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,78}[a-z0-9]$")
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,119}$")
DOMAIN = re.compile(r"^(?=.{3,253}$)([a-z0-9-]+\.)+[a-z]{2,}$")


class ConfigError(ValueError):
    pass


def parse_domains(raw: str) -> list[str]:
    domains = sorted({d.strip().lower() for d in raw.split(",") if d.strip()})
    if not domains:
        raise ConfigError("Give at least one email domain.")
    bad = [d for d in domains if not DOMAIN.match(d)]
    if bad:
        raise ConfigError(f"Not an email domain: {', '.join(bad)}")
    return domains


def add_provider(
    db: Session,
    *,
    institution_slug: str,
    slug: str,
    name: str,
    issuer: str,
    client_id: str,
    secret_env: str,
    domains: list[str],
    trust_email: bool = False,
    allow_http: bool = False,
) -> IdentityProvider:
    institution = db.scalar(
        select(Institution).where(Institution.slug == institution_slug)
    )
    if institution is None:
        raise ConfigError(f"No institution with slug {institution_slug!r}.")
    if not SLUG.match(slug):
        raise ConfigError("Slug: 3 to 80 lower-case letters, digits or hyphens.")
    if db.scalar(select(IdentityProvider.id).where(IdentityProvider.slug == slug)):
        raise ConfigError(f"A provider with slug {slug!r} exists.")
    parts = urlsplit(issuer)
    if parts.scheme != "https" and not (allow_http and parts.scheme == "http"):
        raise ConfigError("The issuer must be an https:// address.")
    if not parts.netloc or parts.query or parts.fragment:
        raise ConfigError("The issuer must be a plain address with no query.")
    if not client_id.strip() or len(client_id) > 300:
        raise ConfigError("Give the client ID the provider issued.")
    if not ENV_NAME.match(secret_env):
        raise ConfigError(
            "--secret-env is the NAME of an environment variable, such as "
            "OIDC_DIM_SECRET, not the secret itself."
        )
    if not name.strip() or len(name) > 120:
        raise ConfigError("Give a display name of up to 120 characters.")
    # One domain, one provider: the sign-in page picks the provider by the
    # email's domain.
    for other in db.scalars(select(IdentityProvider)):
        overlap = sorted(set(other.email_domains) & set(domains))
        if overlap:
            raise ConfigError(
                f"{', '.join(overlap)} already belongs to provider {other.slug!r}."
            )
    provider = IdentityProvider(
        institution_id=institution.id,
        slug=slug,
        display_name=name.strip(),
        issuer=issuer,
        client_id=client_id.strip(),
        client_secret_env=secret_env,
        email_domains=domains,
        trust_email=trust_email,
        enabled=True,
    )
    db.add(provider)
    db.flush()
    ended = _recovered(db, institution.id)
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=None,
        action="sso.provider_added",
        target_type="identity_provider",
        target_id=provider.id,
        details={"slug": slug, "issuer": issuer, "domains": domains, **ended},
    )
    return provider


def set_enabled(db: Session, slug: str, enabled: bool) -> IdentityProvider:
    provider = db.scalar(select(IdentityProvider).where(IdentityProvider.slug == slug))
    if provider is None:
        raise ConfigError(f"No provider with slug {slug!r}.")
    provider.enabled = enabled
    ended = _recovered(db, provider.institution_id) if enabled else {}
    audit.record(
        db,
        institution_id=provider.institution_id,
        actor_id=None,
        action="sso.provider_enabled" if enabled else "sso.provider_disabled",
        target_type="identity_provider",
        target_id=provider.id,
        details={"slug": slug, **ended},
    )
    return provider


@dataclass
class PolicyReport:
    institution: str
    sso_only: bool
    changed: bool
    providers: list[str]
    covered_members: int
    covered_never_used_sso: int
    revoked_setup_links: int = 0
    ended_sessions: int = 0

    def lines(self) -> list[str]:
        state = "institution account only" if self.sso_only else "password allowed"
        verb = "is now" if self.changed else "is already" if self.sso_only else "is"
        out = [f"Sign-in at {self.institution} {verb}: {state}."]
        out.append(
            "Enabled providers: "
            + (", ".join(self.providers) or "none")
            + (
                ""
                if self.providers or not self.sso_only
                else " (nobody is covered, so passwords work again)"
            )
        )
        if self.sso_only:
            out.append(
                f"Covered members: {self.covered_members}, of whom "
                f"{self.covered_never_used_sso} have never used institution "
                "sign-in."
            )
        if self.changed and self.sso_only:
            out.append(
                f"Revoked {self.revoked_setup_links} unused setup links and "
                f"ended {self.ended_sessions} sessions of covered members."
            )
        return out


def _institution(db: Session, slug: str) -> Institution:
    institution = db.scalar(select(Institution).where(Institution.slug == slug))
    if institution is None:
        raise ConfigError(f"No institution with slug {slug!r}.")
    return institution


def _covered_members(db: Session, institution: Institution) -> list[User]:
    domains = sign_in_policy.covered_domains(db, institution)
    if not domains:
        return []
    people = db.scalars(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(
            Membership.institution_id == institution.id,
            Membership.status == "active",
        )
        .distinct()
    )
    return [u for u in people if oidc.email_domain(u.email) in domains]


def sign_in_policy_report(
    db: Session, institution_slug: str, *, changed: bool = False
) -> PolicyReport:
    institution = _institution(db, institution_slug)
    covered = _covered_members(db, institution)
    linked = oidc.linked_users(db, [u.id for u in covered])
    return PolicyReport(
        institution=institution.slug,
        sso_only=sign_in_policy.sso_only(institution),
        changed=changed,
        providers=[
            p.slug for p in sign_in_policy.enabled_providers(db, institution.id)
        ],
        covered_members=len(covered),
        covered_never_used_sso=sum(1 for u in covered if u.id not in linked),
    )


def end_covered_access(db: Session, institution: Institution) -> tuple[int, int]:
    """Revoke covered members' unused setup links and end their sessions in
    this institution. Called whenever the policy comes into effect for more
    people: the policy is turned on, or (while it is on) a provider is
    enabled again or added, since sessions opened with a password in the
    meantime would otherwise outlive the policy. Returns (links, sessions)."""
    rls.bind(db, institution_id=institution.id)
    revoked = ended = 0
    when = datetime.now(UTC)
    ids = [u.id for u in _covered_members(db, institution)]
    if not ids:
        return revoked, ended
    for token in db.scalars(
        select(AccountSetupToken).where(
            AccountSetupToken.institution_id == institution.id,
            AccountSetupToken.user_id.in_(ids),
            AccountSetupToken.used_at.is_(None),
            AccountSetupToken.revoked_at.is_(None),
        )
    ):
        token.revoked_at = when
        revoked += 1
    for session in db.scalars(
        select(AuthSession).where(
            AuthSession.institution_id == institution.id,
            AuthSession.user_id.in_(ids),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > when,
        )
    ):
        session.revoked_at = when
        ended += 1
    return revoked, ended


def _recovered(db: Session, institution_id: uuid.UUID) -> dict[str, int]:
    """After a provider is enabled or added: end what passwords gave covered
    members while the policy was not in effect for them."""
    institution = db.get(Institution, institution_id)
    if institution is None or not sign_in_policy.sso_only(institution):
        return {}
    db.flush()
    revoked, ended = end_covered_access(db, institution)
    return {"revoked_setup_links": revoked, "ended_sessions": ended}


def set_sign_in_policy(
    db: Session, institution_slug: str, *, sso_only: bool
) -> PolicyReport:
    """Turn "institution account only" on or off for one institution.

    Turning it on needs an enabled provider, and ends what a password or a
    setup link already gave covered members here: their unused setup links
    are revoked and their sessions in this institution end (sessions don't
    record how they were opened). Passwords are kept, so turning the policy
    off again, or disabling the provider, restores password sign-in. Only
    this institution's rows are touched."""
    institution = _institution(db, institution_slug)
    rls.bind(db, institution_id=institution.id)
    previous = sign_in_policy.sso_only(institution)
    if previous == sso_only:
        return sign_in_policy_report(db, institution_slug)
    if sso_only and not sign_in_policy.enabled_providers(db, institution.id):
        raise ConfigError(
            f"{institution.slug} has no enabled sign-in provider. Add or enable "
            "one first, or its people could not sign in at all."
        )
    sign_in_policy.set_sso_only(institution, sso_only)
    db.flush()
    revoked = ended = 0
    if sso_only:
        revoked, ended = end_covered_access(db, institution)
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=None,
        action="sso.policy_changed",
        target_type="institution",
        target_id=institution.id,
        details={
            "sso_only": sso_only,
            "previous": previous,
            "revoked_setup_links": revoked,
            "ended_sessions": ended,
            "by": "operator",
        },
    )
    report = sign_in_policy_report(db, institution_slug, changed=True)
    report.revoked_setup_links = revoked
    report.ended_sessions = ended
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m alita.sso")
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="Add a provider for an institution")
    add.add_argument("--institution", required=True, help="Institution slug")
    add.add_argument("--slug", required=True, help="Provider slug used in URLs")
    add.add_argument("--name", required=True, help="Shown on the sign-in page")
    add.add_argument("--issuer", required=True)
    add.add_argument("--client-id", required=True)
    add.add_argument(
        "--secret-env", required=True, help="Environment variable with the secret"
    )
    add.add_argument("--domains", required=True, help="Comma-separated domains")
    add.add_argument(
        "--trust-email",
        action="store_true",
        help="Accept emails without email_verified (single-organisation issuer)",
    )
    add.add_argument(
        "--allow-http", action="store_true", help="Local test provider only"
    )
    commands.add_parser("list", help="List providers")
    for verb in ("enable", "disable"):
        sub = commands.add_parser(verb, help=f"{verb.capitalize()} a provider")
        sub.add_argument("slug")
    policy = commands.add_parser(
        "policy", help="Show or set an institution's sign-in policy"
    )
    policy.add_argument("institution", help="Institution slug")
    policy.add_argument(
        "--sso-only",
        choices=("on", "off"),
        help="on: institution account only for covered domains; off: passwords too",
    )
    args = parser.parse_args(argv)

    from alita.database import SessionLocal

    with SessionLocal() as db:
        try:
            if args.command == "add":
                provider = add_provider(
                    db,
                    institution_slug=args.institution,
                    slug=args.slug,
                    name=args.name,
                    issuer=args.issuer,
                    client_id=args.client_id,
                    secret_env=args.secret_env,
                    domains=parse_domains(args.domains),
                    trust_email=args.trust_email,
                    allow_http=args.allow_http,
                )
                db.commit()
                from alita.config import settings

                print(f"Added {provider.slug}.")
                print(f"Set {provider.client_secret_env} in the API environment.")
                print(f"Register this redirect URI: {settings.oidc_redirect_uri}")
            elif args.command == "list":
                for provider, institution in db.execute(
                    select(IdentityProvider, Institution.slug)
                    .join(
                        Institution, Institution.id == IdentityProvider.institution_id
                    )
                    .order_by(IdentityProvider.slug)
                ):
                    state = "enabled" if provider.enabled else "disabled"
                    print(
                        f"{provider.slug}\t{institution}\t{state}\t"
                        f"{provider.issuer}\t{','.join(provider.email_domains)}"
                    )
            elif args.command == "policy":
                report: PolicyReport
                if args.sso_only is None:
                    report = sign_in_policy_report(db, args.institution)
                else:
                    report = set_sign_in_policy(
                        db, args.institution, sso_only=args.sso_only == "on"
                    )
                    db.commit()
                print("\n".join(report.lines()))
            else:
                provider = set_enabled(db, args.slug, args.command == "enable")
                db.commit()
                print(f"{args.slug} {args.command}d.")
                owner = db.get(Institution, provider.institution_id)
                if (
                    owner is not None
                    and sign_in_policy.sso_only(owner)
                    and not sign_in_policy.enabled_providers(db, owner.id)
                ):
                    print(
                        f"{owner.slug} requires institution sign-in, but it "
                        "has no enabled provider now, so its people can use "
                        "passwords again."
                    )
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
