"""Render portal activation status and client configuration."""
import json


def format_portal_status(*, project, workflow, models, agent, reviewer, activated, origin, root, reviewer_directory):
    result = {"workflow_id": str(workflow), "models": models, "agent": {
        key: agent[key] for key in ("credential_id", "commit", "manifest", "build_cmd", "test_cmd", "timeout")
    }, "reviewer": reviewer, "activated": activated, "mcp_url": origin + "/mcp"}
    result["agent_config"] = (
        '[mcp_servers.supervisor]\nurl = ' + json.dumps(result["mcp_url"])
        + '\nbearer_token_env_var = "SUPERVISOR_AGENT_TOKEN"\n'
    )
    if reviewer:
        result["reviewer_binding"] = [{
            "project_id": str(project), "workflow_id": str(workflow),
            "token_env": "SUPERVISOR_REVIEWER_TOKEN_" + project.hex.upper(),
            "repo_path": str(root / str(project)), "model": reviewer["model"],
            "schema": str(reviewer_directory / "reviewer_schema.json"),
            "instructions": str(reviewer_directory / "REVIEWER_INSTRUCTIONS.md"),
        }]
    return result
