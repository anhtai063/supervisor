"""CLI change review use cases. All workflow and task authority stays on the server."""
import asyncio
import hashlib
import json
import re
from uuid import uuid4


class ReviewError(ValueError):
    """Messages safe to display without including raw transport errors."""


def scope(binding):
    fields = [binding.checkout.root, binding.checkout.remote, binding.project_id,
              binding.workflow_id, binding.mcp_url]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def select_task(settings, selected):
    tasks = settings["task_ids"]
    if not tasks or not all(re.fullmatch("[A-Z][A-Z0-9_-]{0,31}", task) for task in tasks):
        raise ReviewError("No approved task is available.")
    if selected is None and len(tasks) == 1:
        return tasks[0]
    if selected not in tasks:
        raise ReviewError("Select an approved task with --task: " + ", ".join(tasks))
    return selected


def plan(settings, commit, task, owner):
    if settings.get("stop_active") is not False:
        raise ReviewError("Workflow stopped. No submission permitted.")
    if not re.fullmatch("[0-9a-f]{40}", commit):
        raise ReviewError("A full lowercase Git commit SHA is required.")
    task = select_task(settings, task)
    prefixes = settings["allowed_prefixes"]
    if not prefixes or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]*/", prefixes[0]):
        raise ReviewError("No approved task branch prefix is available.")
    branch = prefixes[0] + task.lower() + "-" + commit
    if len(branch) > 200 or branch in (settings["main_branch"], settings["review_branch"]):
        raise ReviewError("Task branch collides with a release branch.")
    args = dict(branch=branch, commit=commit, task_id=task, manifest_revision=settings["manifest_revision"])
    identity = [owner, args, settings["review_branch"], settings["review_branch_revision"], settings["main_branch"]]
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    return dict(args, request_id="cli-" + digest)


async def invoke(call, name, **args):
    result = await call(name, args)
    if result.isError:
        raise ReviewError(f"{name} failed. Check STOP, pairing and workflow settings before retrying.")
    return json.loads(result.content[0].text)


async def lookup(call, request):
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request):
        raise ReviewError("Invalid request ID.")
    result = await invoke(call, "get_review_submission_status", request_id=request)
    if result["request_id"] != request:
        raise ReviewError("Submission identity mismatch.")
    return result


async def wait_for_pull(call, result, seconds=20):
    """A short observation window. MCP continues processing if the terminal exits."""
    pending = ("queued", "running", "publishing")
    deadline = asyncio.get_running_loop().time() + seconds
    while result["status"] in pending:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            break
        await asyncio.sleep(min(2, remaining))
        result = await lookup(call, result["request_id"])
    return result


async def submit(call, git, binding, task, previous, save, fresh=False):
    settings = await invoke(call, "get_review_settings")
    args = plan(settings, git.head(), task, scope(binding))
    if previous and previous["request_id"].split(".")[0] == args["request_id"]:
        args["request_id"] = previous["request_id"]
    current = await lookup(call, args["request_id"])
    if fresh:
        state = (current.get("merge") or {}).get("state")
        if current["status"] != "finished" or state not in (None, "blocked", "waiting"):
            raise ReviewError("A fresh request requires a finished submission without an active or completed merge.")
        args["request_id"] = args["request_id"].split(".")[0] + "." + uuid4().hex
    elif current["status"] != "unknown_request":
        save(args)
        return current
    if settings.get("auto_merge") and not await asyncio.to_thread(
        git.release_parent_matches, binding.checkout, args["commit"],
        settings["review_branch"], settings["main_branch"],
    ):
        raise ReviewError("Auto-merge requires exactly one commit based on the current review and main tips. "
                          "Verify that both branches point to the same commit before submitting.")
    save(args)
    await asyncio.to_thread(git.push_task, binding.checkout, args["branch"], args["commit"])
    if settings != await invoke(call, "get_review_settings"):
        raise ReviewError("Workflow settings changed during push. Review the new settings before retrying.")
    result = await invoke(call, "submit_for_review", **args)
    if result["request_id"] != args["request_id"]:
        raise ReviewError("Submission identity mismatch.")
    return result


async def describe(call, binding, result):
    request = result["request_id"]
    preflight = result.get("preflight") or {}
    review = result.get("review") or {}
    merge = result.get("merge") or {}
    lines = [f"Request {request}", f"Submission {result['status']}"]
    if preflight:
        lines.append(f"Preflight {preflight['status']}")
    if merge and merge["state"] != "waiting":
        if review.get("context"):
            lines.append(f"Pull request {review['context']['pull_url']}")
    elif review.get("status") == "ready":
        saved = review["context"]
        live = await invoke(call, "get_github_review_context", request_id=request,
                            pull_number=saved["pull_number"], task_id=saved["task_id"],
                            manifest_revision=saved["manifest_revision"])
        if (live["project_id"] != binding.project_id or live["workflow_id"] != binding.workflow_id
                or live["request_id"] != request or live["head_sha"] != preflight["resolved_commit"]
                or preflight["status"] != "pass" or not saved["review_marker"]
                or any(live[k] != saved[k] for k in ("pull_number", "review_marker", "head_sha", "base_sha"))):
            raise ReviewError("Review evidence changed. Submit the current revision again with --new.")
        lines += [f"Commit {live['head_sha']}", f"Pull request {live['pull_url']}", f"Review {live['status']}"]
    elif review:
        lines.append(f"Review {review['status']}")
    if merge:
        lines.append(f"Merge {merge['state']}")
        if merge["state"] == "completed":
            if not re.fullmatch("[0-9a-f]{40}", merge["sha"]):
                raise ReviewError("Invalid merge commit.")
            lines.append(f"Release SHA {merge['sha']}")
    return "\n".join(lines)
