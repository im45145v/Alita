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

The client secret itself goes in the API's environment under the name given
with --secret-env; it is never stored in the database.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita import audit
from alita.models import IdentityProvider, Institution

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
    audit.record(
        db,
        institution_id=institution.id,
        actor_id=None,
        action="sso.provider_added",
        target_type="identity_provider",
        target_id=provider.id,
        details={"slug": slug, "issuer": issuer, "domains": domains},
    )
    return provider


def set_enabled(db: Session, slug: str, enabled: bool) -> IdentityProvider:
    provider = db.scalar(select(IdentityProvider).where(IdentityProvider.slug == slug))
    if provider is None:
        raise ConfigError(f"No provider with slug {slug!r}.")
    provider.enabled = enabled
    audit.record(
        db,
        institution_id=provider.institution_id,
        actor_id=None,
        action="sso.provider_enabled" if enabled else "sso.provider_disabled",
        target_type="identity_provider",
        target_id=provider.id,
        details={"slug": slug},
    )
    return provider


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
            else:
                set_enabled(db, args.slug, args.command == "enable")
                db.commit()
                print(f"{args.slug} {args.command}d.")
        except ConfigError as exc:
            print(exc, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
