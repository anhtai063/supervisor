"""Pure rules for project and tool selection."""
from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit
from uuid import UUID


AGENT_TOOLS = frozenset({
    "report_and_wait", "get_report_status", "start_preflight", "get_preflight_status",
    "get_review_settings", "submit_for_review", "get_review_submission_status", "get_github_review_context",
})


def origin(value: str) -> str:
    if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/?", value):
        raise ValueError("HTTPS origin required")
    url = urlsplit(value)
    if not url.hostname or url.port == 0:
        raise ValueError("Invalid server")
    return value.lower().rstrip("/")


def repository(value: str) -> str:
    if not value.isprintable() or value.strip() != value:
        raise ValueError("Expected one remote")
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.username is not None
            or url.port not in (443, None) or url.query or url.fragment
            or not re.fullmatch(r"/[A-Za-z0-9._/-]+", url.path)):
        raise ValueError("Expected a credential-free HTTPS origin remote")
    return url.hostname + url.path.rstrip("/").removesuffix(".git")


@dataclass(frozen=True)
class Checkout:
    root: str
    remote: str


@dataclass(frozen=True)
class Binding:
    checkout: Checkout
    project_id: str
    workflow_id: str
    mcp_url: str
    token: str = field(repr=False)

    @classmethod
    def issue(cls, checkout, server, response):
        if (repository(response["git_remote"]) != repository(checkout.remote)
                or response["mcp_url"] != origin(server) + "/mcp"
                or not re.fullmatch(r"[!-~]+", response["token"])):
            raise ValueError("Invalid project binding")
        return cls(checkout, str(UUID(response["project_id"])), str(UUID(response["workflow_id"])),
                   response["mcp_url"], response["token"])

    def arguments(self, name, arguments):
        if name not in AGENT_TOOLS or arguments.get("workflow_id", self.workflow_id) != self.workflow_id:
            raise ValueError("Tool or workflow unavailable")
        return {**arguments, "workflow_id": self.workflow_id}
