"""Fictional demo data for local runs.

``DEMO_ACCOUNT_EMAILS`` lists every account ``alita.seed`` creates. Outside
production these accounts may skip the required two-step sign-in, so a demo
works with one click and no authenticator app (see ``alita.mfa.required_for``
and ``DEMO_REQUIRE_TWO_STEP``). In production the list changes nothing: the
seed refuses to run there and two-step stays required for admins.
"""

DEMO_ACCOUNT_EMAILS = frozenset(
    {
        "admin@dim.edu",
        "ananya.rao@dim.edu",
        "vikram.iyer@dim.edu",
        "aarav@dim.edu",
        "diya@dim.edu",
        "kabir@dim.edu",
        "meera@dim.edu",
        "rohan@dim.edu",
        "faculty@northfield.edu",
        "student@northfield.edu",
    }
)
