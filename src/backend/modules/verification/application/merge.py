"""Only the elected, isolated worker may dispatch an approved change."""
from modules.project.application.project_routing import ProjectWorkflow
from modules.verification.domain.merge import require_scope


class MergeWorker:
    def __init__(self, submissions, queue, apps):
        self.submissions = submissions
        self.queue = queue
        self.apps = apps

    def tick(self):
        with self.queue.elected() as db:
            if db is None:
                return False
            item = self.queue.take(db, self.apps.keys())
            if not item:
                return False
            key, original, current = item
            state = current.copy()

            def save(next_result, *, dispatch=False):
                self.queue.persist(db, key, state, next_result,
                                   original["release"]["revision"] if dispatch else None)
                state.clear()
                state.update(next_result)

            try:
                self.advance(key, original, state, save)
            except (ValueError, KeyError, TypeError, LookupError):
                save({**state, "state": "blocked", "reason": "verification_or_policy_changed"})
            return True

    def advance(self, key, original, state, save, *, external_run=None):
        project, workflow, request = key
        registry = self.submissions.registry
        review = self.submissions.integrations[workflow]
        app, allowed_main, allowed_target, promoter = self.apps[workflow]
        if (original["release"]["main"], original["target_branch"]) != (allowed_main, allowed_target):
            raise ValueError("branch outside worker allowlist")

        def validate():
            registration = registry.get_workflow(project, workflow)
            if registration is None:
                raise ValueError("workflow missing")
            context = ProjectWorkflow(registration, workflow)
            evidence = self.submissions.preflight.validate_evidence(
                context, request, original["task_id"], original["manifest_revision"])
            target = registry.get_review_branch(project)
            policy = registry.get_release_policy(project)
            if (target is None or target.name != allowed_target or target.revision != original["review_branch_revision"]
                    or evidence["commit"] != original["head_sha"] or evidence["profile"] != original["profile"]
                    or evidence["manifest_digest"] != original["manifest_digest"]
                    or evidence["branch"] != original["branch"] or evidence["release"] != original["release"]):
                raise ValueError("preflight mismatch")
            require_scope(original, original, policy, registration)
            return context, target, evidence, policy

        snapshot = validate()
        context, target, evidence, policy = snapshot
        with app.repository(context.project, original) as repo:
            if state["state"] == "waiting":
                live = review.read(context, original["pull_number"], evidence, review_branch=target)
                if not require_scope(original, live, policy, context.project):
                    return
                tree = repo.prepare()
                fresh = review.read(context, original["pull_number"], evidence, review_branch=target)
                if not require_scope(original, fresh, policy, context.project) or validate() != snapshot:
                    raise ValueError("approval changed")
                intent = {"state": "dispatching", "tree": tree, "reviews": fresh["reviews"]}
                if external_run is not None:
                    if policy.mode != "direct":
                        raise ValueError("Actions can only merge directly")
                    save(dict(intent, action_run=external_run), dispatch=True)
                    return {field: original[field] for field in (
                        "repository_id", "pull_number", "target_branch", "head_sha", "base_sha")}
                save(intent, dispatch=True)
                sha = repo.merge()
                save({**state, "state": "reconciling", "sha": sha})
            # A lost response must never cause a second merge or ref update.
            sha = repo.merged_commit(state["tree"])
            if not sha:
                attempt = state.get("observations", 0) + 1
                save({**state, "state": "reconciling" if attempt < 5 else "blocked",
                      "observations": attempt, "reason": "unconfirmed_merge"})
                return
            if state.get("sha", sha) != sha:
                raise ValueError("unexpected merge result")
            main = policy.main_branch
            if repo.tip(main) != sha:
                if policy.mode != "integration" or state["state"] == "promoting":
                    raise ValueError("release not confirmed")
                if repo.tip(main) != original["base_sha"]:
                    raise ValueError("release advanced")
                with promoter.repository(context.project, original) as promotion:
                    self.promote(promotion, review, context, original, state, validate, snapshot, save, sha)
            if repo.tip(main) != sha or repo.merged_commit(state["tree"]) != sha:
                raise ValueError("release moved")
            save({"state": "completed", "sha": sha, "tree": state["tree"], "reviews": state["reviews"]})

    @staticmethod
    def promote(repo, review, context, original, state, validate, snapshot, save, sha):
        main = original["release"]["main"]
        repo.protection(main, review=False)
        if (repo.tip(main) != original["base_sha"]
                or not review.confirm_merged_reviews(context, original, state["reviews"])
                or validate() != snapshot):
            raise ValueError("release changed")
        save({**state, "state": "promoting", "sha": sha}, dispatch=True)
        repo.promote(sha)
