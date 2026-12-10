"""Branch name validation shared by preflight and GitHub review."""

import re

_BRANCH = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}")


def valid_branch(branch):
    return (_BRANCH.fullmatch(branch) is not None
            and ".." not in branch and not branch.endswith(".")
            and all(part and not part.startswith(".") and not part.endswith(".lock")
                    for part in branch.split("/")))
