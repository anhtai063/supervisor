"""Opt-in standalone worker. Run with a dedicated service identity and GitHub installation."""
import json
import logging
import os
import time
from pathlib import Path
from uuid import UUID

import httpx
import psycopg

from modules.bootstrap.infrastructure.managed_runtime import build_managed_router
from modules.verification.application.merge import MergeWorker
from modules.verification.infrastructure.github_merge import MergeApp
from modules.verification.infrastructure.merge_queue import MergeQueue


def build_worker(router, settings):
    submissions = router.review_submissions
    apps = {}
    for name, item in settings.items():
        workflow = UUID(name)
        review = submissions.integrations[workflow]
        if not review.client_id or not review.installation_id:
            raise ValueError("App worker requires GitHub App review credentials")
        app = MergeApp({**item, "reviewer_ids": list(review.reviewer_ids), "allow_pr_submission": False})
        if (workflow in apps or app.client_id == review.client_id or app.installation_id == review.installation_id
                or app.repository_id != review.repository_id):
            raise ValueError("separate merge installation required for the reviewed repository")
        promoter = None
        if item["main_branch"] != item["review_branch"]:
            promoter = MergeApp({**item["promotion"], "reviewer_ids": list(review.reviewer_ids),
                                 "allow_pr_submission": False})
            if (promoter.repository_id != review.repository_id or promoter.app_id == app.app_id
                    or promoter.client_id in (review.client_id, app.client_id)
                    or promoter.installation_id in (review.installation_id, app.installation_id)):
                raise ValueError("separate main promotion installation required")
        apps[workflow] = (app, item["main_branch"], item["review_branch"], promoter)
    if not apps:
        raise ValueError("empty merge configuration")
    return MergeWorker(submissions, MergeQueue(router.preflight.queue.connect), apps)


def main():
    if os.environ.get("SUPERVISOR_MERGE_ENABLED") != "on":
        return
    settings = json.loads(Path(os.environ["SUPERVISOR_MERGE_CONFIG"]).read_text(encoding="utf8"))
    portal = {}
    if os.getenv("SUPERVISOR_PORTAL_ACTIVATION", "").strip().lower() == "on":
        from modules.bootstrap.infrastructure.vault_config import load_vault_keys

        portal = dict(portal_root=os.environ["SUPERVISOR_SETUP_ROOT"],
                      tool_cache=os.getenv("SUPERVISOR_TOOL_CACHE"),
                      reviewer_models=tuple(m.strip() for m in os.getenv(
                          "SUPERVISOR_PORTAL_REVIEWER_MODELS", "strong").split(",") if m.strip()),
                      vault_keys=load_vault_keys(os.environ))
    router = build_managed_router(os.environ["SUPERVISOR_POSTGRES_DSN"],
                                  os.getenv("SUPERVISOR_MANAGED_PROFILES"), **portal)
    worker = build_worker(router, settings)
    while True:
        try:
            if worker.tick():
                continue
        except (httpx.HTTPError, psycopg.Error):
            logging.warning("merge service unavailable, reconciling persisted state")
        time.sleep(5)


if __name__ == "__main__":
    main()
