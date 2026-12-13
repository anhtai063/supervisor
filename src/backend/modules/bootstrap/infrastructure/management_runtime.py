"""Assemble the management handler and its persistence and onboarding adapters."""
import os
import shutil
from functools import partial
from pathlib import Path

from modules.access.application.account_management import create_first_account
from modules.access.infrastructure import credential_vault, reviewer_provider
from modules.access.infrastructure import management_queries as access_queries
from modules.access.interface.account_management import account_endpoint
from modules.access.interface.management import reviewer_provider_action
from modules.bootstrap.infrastructure import accounts
from modules.bootstrap.infrastructure.reviewer_settings import allowed_reviewer_origins
from modules.bootstrap.interface.management_router import build_handler
from modules.onboarding.infrastructure import environment_catalog, setup_jobs, setup_state
from modules.onboarding.infrastructure import management_queries as onboarding_queries
from modules.project.application.management import create_project
from modules.project.domain import management as project_rules
from modules.project.infrastructure import connectors
from modules.project.infrastructure import management_queries as project_queries


def build_management_handler(*, dsn, admin_secret, origin, viewer_secret, secret_login, vault_keys,
                             portal, respond, error):
    import psycopg
    from psycopg.errors import UniqueViolation
    if len(admin_secret) < 32 or not origin.startswith('https://') or origin.endswith('/'):
        raise ValueError('management requires a strong separate secret and HTTPS origin')
    if viewer_secret and (len(viewer_secret) < 32 or viewer_secret == admin_secret):
        raise ValueError("viewer secret must be strong and distinct")
    catalog_path = os.environ.get("SUPERVISOR_ENVIRONMENT_CATALOG", "")
    catalog = environment_catalog.Catalog.load(catalog_path)
    environment_enabled = bool(catalog_path and os.environ.get("SUPERVISOR_TOOL_CACHE", ""))

    def audit(db, action, role, account, project=None):
        access_queries.audit(db, action, project, role, account)

    def register(db, data, role, account):
        project, workflow = create_project(
            db, data, validate_project=project_rules.validate_project, project_sql=project_queries,
        )
        setup_state.initialize(db, project)
        audit(db, 'register', role, account, project)
        return project, workflow

    return build_handler(
        devices=connectors,
        audit=audit,
        register=register,
        connect=lambda: psycopg.connect(dsn), unique_violation=UniqueViolation,
        admin_secret=admin_secret, viewer_secret=viewer_secret, secret_login=secret_login,
        origin=origin, portal=portal, vault_keys=vault_keys, catalog=catalog,
        environment_enabled=environment_enabled, enqueue_job=partial(setup_jobs.enqueue, env=os.environ),
        accounts=accounts, vault=credential_vault, access_sql=access_queries, project_sql=project_queries,
        onboarding_sql=onboarding_queries, setup_jobs=setup_jobs, setup_state=setup_state,
        environment_catalog=environment_catalog,
        inventory=partial(
            environment_catalog.inventory, source=os.environ, which=shutil.which,
            probe_root=Path(__file__).resolve().parents[4],
        ),
        account_endpoint=partial(
            account_endpoint,
            accounts=accounts,
            create_first_account=partial(
                create_first_account, any_account=access_queries.any_account, create_account=accounts.create_account,
            ),
            respond=respond,
            error=error,
        ),
        reviewer_provider_endpoint=reviewer_provider_action(
            provider=reviewer_provider, vault_error=credential_vault.VaultError, vault_keys=vault_keys,
            allowed_origins=allowed_reviewer_origins(os.environ), audit=audit, respond=respond, error=error,
        ),
        respond=respond, error=error,
    )
