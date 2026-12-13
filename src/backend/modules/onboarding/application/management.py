"""Manage portal configuration and setup state inside the caller's transaction."""


class SetupConflict(Exception):
    pass


class JobNotFound(Exception):
    pass


class QueueAtCapacity(Exception):
    pass


class InvalidEnvironmentProfile(Exception):
    pass


def automatic_activation_for(db, project, portal):
    automatic = getattr(portal, "automatic", None)
    if automatic and automatic.status(db, project) is not None:
        return automatic
    return None


def portal_status(db, project, portal, origin):
    status = portal.status(db, project, origin)
    automatic = getattr(portal, "automatic", None)
    if automatic:
        details = automatic.status(db, project)
        if details is not None:
            status["automatic"] = details
            status.pop("agent_config", None)
            status.pop("reviewer_binding", None)
    return status


def configure_portal(db, project, data, action, portal, role, account, audit, *, queue_full):
    automatic = automatic_activation_for(db, project, portal)
    try:
        if automatic:
            if action == "verify_and_activate":
                if not automatic.start(db, project):
                    return True
            elif action == "review_budget" and "budget" in data:
                automatic.save_budget(db, project, data["budget"])
            else:
                raise SetupConflict("use automatic project activation")
        elif action == "agent":
            portal.save_agent(db, project, data)
        elif action == "reviewer":
            portal.save_reviewer(db, project, data)
        elif action == "activate":
            portal.activate(db, project)
        else:
            return False
    except queue_full as exc:
        db.rollback()
        raise QueueAtCapacity from exc
    except ValueError as exc:
        db.rollback()
        raise SetupConflict(str(exc)) from exc
    audit(db, f"portal_{action}", role, account, project)
    return True


def environment_profile(db, project, onboarding_sql):
    row = onboarding_sql.profile(db, project)
    return row[0] if row else None


def configure_environment(db, project, data, role, account, *, validate, validation_error,
                          onboarding_sql, setup_state, audit):
    try:
        profile = validate(data)
    except validation_error as exc:
        raise InvalidEnvironmentProfile from exc
    conflict = save_environment(
        db, project, profile, role, account, onboarding_sql=onboarding_sql, setup_state=setup_state, audit=audit,
    )
    if conflict:
        raise SetupConflict(conflict)
    return profile


def save_environment(db, project, profile, role, account, *, onboarding_sql, setup_state, audit):
    # Lock project steps before invalidating revisions and cancelling queued jobs.
    states = onboarding_sql.lock_setup_steps(db, project)
    if len(states) != 8 or any(state != 'passed' for _, state in states[:3]):
        return "complete discovery before saving an environment profile"
    current = onboarding_sql.profile(db, project)
    if current and current[0] == profile:
        return None
    try:
        setup_state.invalidate(db, project, 4)
    except ValueError:
        return "environment profile is frozen"
    setup_state.cancel_queued(db, project, 4)
    onboarding_sql.save_profile(db, project, profile)
    audit(db, 'environment_profile', role, account, project)
    return None


def cancel_job(db, project, job, role, account, *, setup_jobs, audit):
    try:
        outcome = setup_jobs.cancel(db, project, job)
    except LookupError as exc:
        raise JobNotFound from exc
    except ValueError as exc:
        raise SetupConflict("job cannot be cancelled") from exc
    pending = outcome == 'cancelling'
    audit(db, 'setup_cancel_request' if pending else 'setup_cancel', role, account, project)
    return pending


def invalidate_step(db, project, data, role, account, *, setup_state, audit):
    try:
        step = data['step']
        setup_state.invalidate(db, project, step)
    except (ValueError, KeyError, TypeError) as exc:
        raise SetupConflict("invalidation unavailable") from exc
    dropped = setup_state.cancel_queued(db, project, step)
    audit(db, 'setup_invalidate', role, account, project)
    return step, dropped


def enqueue_setup_job(db, project, data, role, account, *, enqueue_job, queue_full, audit):
    try:
        ident = enqueue_job(db, project, data['step'])
    except queue_full as exc:
        raise QueueAtCapacity from exc
    except (ValueError, KeyError, TypeError) as exc:
        raise SetupConflict("step unavailable") from exc
    audit(db, 'setup_enqueue', role, account, project)
    return ident
