"""Configuration shared by bootstrap entry points that use the Reviewer provider."""


def allowed_reviewer_origins(env):
    return frozenset(
        value.strip().lower()
        for value in env.get("SUPERVISOR_REVIEWER_ALLOWED_ORIGINS", "").split(",")
        if value.strip()
    )
