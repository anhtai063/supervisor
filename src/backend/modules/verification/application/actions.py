"""One external dispatch per trusted run. GitHub is the source of merge evidence."""
import time


class Actions:
    def __init__(self, worker, bindings):
        self.worker = worker
        self.bindings = bindings

    def process(self, claims, *, report):
        repository = int(claims["repository_id"])
        workflow, branch = self.bindings[repository]
        if claims["ref"] != "refs/heads/" + branch:
            raise ValueError("unexpected workflow branch")
        run = f"{repository}:{claims['run_id']}"
        queue = self.worker.queue
        with queue.elected() as db:
            if db is None:
                return None
            item = queue.action_item(db, workflow, run, report)
            if not item:
                return None
            key, original, current = item
            waiting = current["state"] == "waiting"
            state = current.copy()

            def save(result, *, dispatch=False):
                revision = None
                if dispatch:
                    if (not waiting or result.get("action_run") != run or claims["exp"] <= time.time()):
                        raise ValueError("expired or duplicate grant")
                    revision = original["release"]["revision"]
                elif not waiting:
                    result = dict(result, action_run=current["action_run"])
                queue.persist(db, key, state, result, revision)
                state.clear()
                state.update(result)

            try:
                if (original["repository_id"] != repository or original["release"]["mode"] != "direct"
                        or original["target_branch"] != branch):
                    raise ValueError("wrong release")
                if waiting and original["base_sha"] != claims["sha"]:
                    project = self.worker.submissions.registry.get_workflow(key[0], workflow)
                    with self.worker.apps[workflow][0].repository(project, original) as repo:
                        if repo.tip(branch) == original["base_sha"]:
                            return None  # Delayed run on an older commit.
                    raise ValueError("superseded release base")
                return self.worker.advance(key, original, state, save, external_run=run)
            except (ValueError, KeyError, TypeError, LookupError):
                save({**state, "state": "blocked", "reason": "verification_or_policy_changed"})
                raise
