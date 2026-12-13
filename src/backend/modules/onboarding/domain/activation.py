"""Portal activation identifiers and configuration rules."""
from hashlib import sha256
import json
from uuid import UUID

from modules.platform.command_args import split_command
from modules.policy.domain.task_manifest import FULL_OID, parse_manifest


class ActivationError(ValueError):
    pass


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def uuid_value(value):
    try:
        return UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise ActivationError("invalid identifier") from None


def agent_commands(data, project, timeout_caps):
    commit, manifest = data.get("commit"), data.get("manifest")
    build, test, timeout = data.get("build_cmd", ""), data.get("test_cmd"), data.get("timeout")
    if (not isinstance(commit, str) or not FULL_OID.fullmatch(commit) or not isinstance(manifest, str)
            or not isinstance(build, str) or not isinstance(test, str) or not test.strip()
            or type(timeout) is not int or not 1 <= timeout <= timeout_caps.get(project, 120)):
        raise ActivationError("invalid commit, manifest, or verifier commands")
    parse_manifest(manifest)
    if (build.strip() and not split_command(build)) or not split_command(test):
        raise ActivationError("invalid verifier command")
    return commit, manifest, build, test, timeout


def reviewer_config(data, credential, models, previous):
    model, budget = data.get("model"), data.get("budget")
    if (model not in models or "budget" not in data
            or (budget is not None and (type(budget) is not int or not 1 <= budget <= 100))):
        raise ActivationError("invalid reviewer model or budget")
    config = {"credential_id": credential, "model": model, "budget": budget}
    if "review_timeout" in data:
        timeout = data["review_timeout"]
        if type(timeout) is not int or not 1 <= timeout <= 300:
            raise ActivationError("invalid reviewer timeout")
        config["review_timeout"] = timeout
    elif previous and "review_timeout" in previous:
        config["review_timeout"] = previous["review_timeout"]
    return config
