"""Task manifest and completion files shared by verification and workflow tests."""

MARKERS = "TASK_COMPLETIONS.md"
SPEC = "TASK_MANIFEST.md"
BASE = "a" * 40
REQUIRED = "- [required] T01@1: complete the required check"
OPTIONAL = "- [optional] T02@1: complete the optional check"


def manifest(*rows, revision=1, baseline=BASE):
    return "\n".join(("# Task Manifest", f"Revision: {revision}", f"Baseline: {baseline}", *rows))
