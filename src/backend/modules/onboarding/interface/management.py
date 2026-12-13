"""Management actions for onboarding within the caller's transaction."""
from uuid import UUID

from modules.onboarding.application import management


def onboarding_actions(*, onboarding_sql, portal, origin, environment_enabled, environment_catalog,
                       catalog, setup_state, setup_jobs, enqueue_job, audit, respond, error, inventory):
    def portal_activation(db, request, data, project, role, account):
        if portal is None:
            return error("portal activation is unavailable", 503)
        if request.method == 'GET':
            return respond(management.portal_status(db, project, portal, origin))
        if not isinstance(data, dict):
            return error("invalid activation request", 400)
        action = data.get("action")
        try:
            if not management.configure_portal(
                db, project, data, action, portal, role, account, audit, queue_full=setup_jobs.QueueFull,
            ):
                return error("invalid activation request", 400)
        except management.QueueAtCapacity:
            return error("setup queue is full", 429)
        except management.SetupConflict as failure:
            return error(str(failure), 409)
        return respond(management.portal_status(db, project, portal, origin))

    def environment_profile(db, request, data, project, role, account):
        if request.method == 'GET':
            return respond(management.environment_profile(db, project, onboarding_sql))
        if not environment_enabled:
            return error("environment catalog is unavailable", 503)
        try:
            profile = management.configure_environment(
                db, project, data, role, account, validate=catalog.validate,
                validation_error=environment_catalog.EnvironmentError,
                onboarding_sql=onboarding_sql, setup_state=setup_state, audit=audit,
            )
        except management.InvalidEnvironmentProfile:
            return error("select only approved tool releases and services", 400)
        except management.SetupConflict as failure:
            return error(str(failure), 409)
        return respond(profile)

    def cancel_job(db, request, project, role, account):
        try:
            job = UUID(request.path_params['job_id'])
        except (ValueError, KeyError):
            return error('invalid job', 400)
        try:
            pending = management.cancel_job(db, project, job, role, account, setup_jobs=setup_jobs, audit=audit)
        except management.JobNotFound:
            return error('job not found', 404)
        except management.SetupConflict as failure:
            return error(str(failure), 409)
        if pending:
            return respond({'cancelling': True}, status_code=202)
        return respond({'cancelled': True})

    def invalidate_step(db, data, project, role, account):
        try:
            step, dropped = management.invalidate_step(
                db, project, data, role, account, setup_state=setup_state, audit=audit,
            )
        except management.SetupConflict as failure:
            return error(str(failure), 409)
        return respond({'invalidated': step, 'queued_jobs_cancelled': dropped})

    def setup_queue(db, request, data, project, role, account):
        if request.method == 'GET':
            return respond(setup_jobs.jobs(db, project))
        try:
            ident = management.enqueue_setup_job(
                db, project, data, role, account, enqueue_job=enqueue_job, queue_full=setup_jobs.QueueFull, audit=audit,
            )
        except management.QueueAtCapacity:
            return error('setup queue is full; retry later', 429)
        except management.SetupConflict as failure:
            return error(str(failure), 409)
        return respond({'id':ident},status_code=202)

    def setup_snapshot(db, project):
        return respond(setup_state.snapshot(db, project))

    def environment_inventory():
        return respond({**catalog.describe(), 'inventory': inventory(catalog), 'enabled': environment_enabled})

    return (
        portal_activation, environment_profile, cancel_job, invalidate_step, setup_queue,
        setup_snapshot, environment_inventory,
    )
