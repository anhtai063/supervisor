"""Branch name validation shared by Git integrations."""
import re

_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*")


def valid_branch(branch: str, *, max_length: int = 200) -> bool:
    return (len(branch) <= max_length and branch != "HEAD"
            and _BRANCH.fullmatch(branch) is not None
            and ".." not in branch and not branch.endswith(".")
            and all(part and not part.startswith(".") and not part.endswith(".lock")
                    for part in branch.split("/")))
