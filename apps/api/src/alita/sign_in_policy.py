"""Per-institution sign-in policy: "institution account only" (SSO only).

An institution may require its people to sign in with its OpenID Connect
provider instead of an Alita password. The setting lives in
``institutions.configuration`` as ``{"sign_in": {"sso_only": true}}`` and is
changed only by the platform operator (``python -m alita.sso policy``),
because whoever controls the sign-in policy controls access. Institution
admins see it read-only.

Who is covered: a member of institution I is covered when I has the policy
on and the member's email domain belongs to one of I's *enabled* providers.
A domain belongs to at most one provider (``alita.sso.add_provider``), so an
email is covered by at most one institution: the one that owns its domain.

What the policy refuses for covered people:

* password sign-in into I (``POST /auth/login``). A person who also belongs
  to another institution without the policy can still sign in there with
  their password; login picks the oldest active membership that is allowed.
* issuing a setup link for them in I (admin re-issue, roster import), and
  using one that was issued earlier.

Break-glass: the operator turns the policy off with the same command, or
disables the provider (no enabled provider, nobody covered). Passwords are
never cleared when the policy goes on, so either step restores password
sign-in for people who had one.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from alita.models import IdentityProvider, Institution
from alita.oidc import email_domain, provider_for_email

KEY = "sign_in"

# Shown on the login page and returned by the API. Generic on purpose: the
# same answer for every email in a covered domain, whatever the password.
SSO_REQUIRED = (
    "Your institution requires you to sign in with your institution account. "
    "Use Sign in with your institution."
)
SETUP_LINK_OFF = (
    "Your institution requires you to sign in with your institution account, "
    "so this setup link no longer works. Use Sign in with your institution on "
    "the sign-in page."
)
ISSUE_REFUSED = (
    "This institution requires sign-in with the institution account for this "
    "person's email domain, so setup links are turned off. Ask the person to "
    "use Sign in with your institution. Only the platform operator can change "
    "this policy."
)


def sso_only(institution: Institution) -> bool:
    stored = (institution.configuration or {}).get(KEY)
    return isinstance(stored, dict) and stored.get("sso_only") is True


def set_sso_only(institution: Institution, value: bool) -> None:
    current = (institution.configuration or {}).get(KEY)
    section = dict(current) if isinstance(current, dict) else {}
    section["sso_only"] = value
    # Assign a new dict so the JSON column is seen as changed.
    institution.configuration = {**(institution.configuration or {}), KEY: section}


def enabled_providers(db: Session, institution_id: uuid.UUID) -> list[IdentityProvider]:
    return list(
        db.scalars(
            select(IdentityProvider)
            .where(
                IdentityProvider.institution_id == institution_id,
                IdentityProvider.enabled.is_(True),
            )
            .order_by(IdentityProvider.slug)
        )
    )


def covered_domains(db: Session, institution: Institution) -> set[str]:
    """Email domains whose members may only use institution sign-in here
    (empty when the policy is off)."""
    if not sso_only(institution):
        return set()
    return {
        domain
        for provider in enabled_providers(db, institution.id)
        for domain in provider.email_domains
    }


def covered_in(db: Session, institution: Institution, email: str) -> bool:
    return email_domain(email) in covered_domains(db, institution)


def covered_emails(
    db: Session, institution: Institution, emails: Iterable[str]
) -> set[str]:
    domains = covered_domains(db, institution)
    return {e for e in emails if domains and email_domain(e) in domains}


def blocking_institution(
    db: Session, email: str
) -> tuple[Institution, IdentityProvider] | None:
    """The institution, if any, that refuses password sign-in for this email,
    with the provider to use instead. Depends only on the email's domain, so
    it says nothing about whether an account exists."""
    provider = provider_for_email(db, email)
    if provider is None:
        return None
    institution = db.get(Institution, provider.institution_id)
    if institution is None or not sso_only(institution):
        return None
    return institution, provider


def status(db: Session, institution: Institution) -> dict[str, object]:
    """What institution admins see (read-only)."""
    providers = enabled_providers(db, institution.id)
    on = sso_only(institution)
    return {
        "sso_only": on,
        # On but no enabled provider: nobody is covered (break-glass state).
        "in_effect": on and bool(providers),
        "covered_domains": sorted(covered_domains(db, institution)),
        "providers": [
            {"name": p.display_name, "domains": sorted(p.email_domains)}
            for p in providers
        ],
        "changed_by": "platform operator",
    }
