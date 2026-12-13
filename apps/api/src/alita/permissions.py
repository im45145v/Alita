"""Permission codes. Routes check codes, never role names."""

from enum import StrEnum


class Perm(StrEnum):
    INSTITUTION_READ = "institution.read"
    MEMBERS_READ = "members.read"
    MEMBERS_MANAGE = "members.manage"
    AUDIT_READ = "audit.read"
    ANALYTICS_INSTITUTION = "analytics.institution"
    ANALYTICS_COURSE = "analytics.course"
    LEARNING_GOALS_MANAGE = "learning_goals.manage"
    ASSIGNMENT_CREATE = "assignment.create"
    ASSIGNMENT_MANAGE = "assignment.manage"
    ASSIGNMENT_VIEW_ENROLLED = "assignment.view_enrolled"
    ASSIGNMENT_VIEW_ALL = "assignment.view_all"
    RUBRIC_PUBLISH = "rubric.publish"
    SUBMISSION_CREATE_OWN = "submission.create_own"
    SUBMISSION_REVIEW = "submission.review"
    INTERVIEW_TAKE_OWN = "interview.take_own"
    EVALUATION_OVERRIDE = "evaluation.override"
    RESULT_RELEASE = "result.release"
    RESULT_VIEW_OWN = "result.view_own"
    ACCOMMODATIONS_MANAGE = "accommodations.manage"


ROLE_PERMISSIONS: dict[str, frozenset[Perm]] = {
    "institution_admin": frozenset(
        {
            Perm.INSTITUTION_READ,
            Perm.MEMBERS_READ,
            Perm.MEMBERS_MANAGE,
            Perm.AUDIT_READ,
            Perm.ANALYTICS_INSTITUTION,
            Perm.ANALYTICS_COURSE,
            Perm.ASSIGNMENT_VIEW_ALL,
            Perm.LEARNING_GOALS_MANAGE,
            Perm.ACCOMMODATIONS_MANAGE,
        }
    ),
    "faculty": frozenset(
        {
            Perm.INSTITUTION_READ,
            Perm.ANALYTICS_COURSE,
            Perm.ASSIGNMENT_CREATE,
            Perm.ASSIGNMENT_MANAGE,
            Perm.RUBRIC_PUBLISH,
            Perm.SUBMISSION_REVIEW,
            Perm.EVALUATION_OVERRIDE,
            Perm.RESULT_RELEASE,
            Perm.ACCOMMODATIONS_MANAGE,
        }
    ),
    "student": frozenset(
        {
            Perm.INSTITUTION_READ,
            Perm.ASSIGNMENT_VIEW_ENROLLED,
            Perm.SUBMISSION_CREATE_OWN,
            Perm.INTERVIEW_TAKE_OWN,
            Perm.RESULT_VIEW_OWN,
        }
    ),
}

ROLE_LABELS = {
    "institution_admin": "Institution admin",
    "faculty": "Faculty",
    "student": "Student",
}


def permissions_for(roles: list[str]) -> frozenset[Perm]:
    granted: set[Perm] = set()
    for role in roles:
        granted |= ROLE_PERMISSIONS.get(role, frozenset())
    return frozenset(granted)


# Holding any of these makes two-step sign-in mandatory for password sign-in:
# they reach the whole institution (members, audit trail, institution-wide
# analytics, learning goals), so a guessed or reused password must not be
# enough. Checked on the permissions, not the role name.
TWO_STEP_REQUIRED_PERMISSIONS: frozenset[Perm] = frozenset(
    {
        Perm.MEMBERS_READ,
        Perm.MEMBERS_MANAGE,
        Perm.AUDIT_READ,
        Perm.ANALYTICS_INSTITUTION,
        Perm.LEARNING_GOALS_MANAGE,
    }
)


def requires_two_step(roles: list[str]) -> bool:
    return bool(permissions_for(roles) & TWO_STEP_REQUIRED_PERMISSIONS)
