"""Run a module's isolated cases in a fresh process: python -m tests.isolated access."""
import argparse
import os
from pathlib import Path
import sys


# Mixed files still contain integration cases. Name the independent functions
# explicitly so pytest reports a missing target if one is moved or renamed.
TESTS = Path(__file__).resolve().parent
SHARED = TESTS / "system"
MODULES = TESTS.parent / "src" / "backend" / "modules"

SUITES = {
    "platform": {
        MODULES / "platform/tests/test_command_args.py": None,
    },
    "access": {
        MODULES / "access/tests/infrastructure/test_accounts.py": ("hash_is_salted_verifiable_and_hides_the_password",
                     "weak_or_malformed_passwords_are_rejected", "username_rules"),
        SHARED / "test_credential_vault.py": ("keyring_parsing_and_validation", "encryption_is_authenticated_and_bound_to_its_aad",
                             "secret_validation", "host_validation", "remote_must_be_plain_https",
                             "secret_and_auth_never_print_or_pickle", "git_env_is_host_scoped_and_redaction_removes_every_form"),
    },
    "policy": {
        MODULES / "policy/tests/domain/test_rules.py": None,
        SHARED / "test_task_manifest.py": ("manifest_identity_is_stable_under_reordering",
                          "manifest_rejects_implicit_or_ambiguous_scope",
                          "revision_and_scope_changes_invalidate_manifest_identity"),
        SHARED / "test_llm.py": ("rejects_unsafe_instruction", "safety_categories_preserve_rejections",
                "freeform_or_inapplicable_actions_cannot_override_next_task", "terminal_hard_rule_cannot_be_overridden"),
    },
    "project": {
        SHARED / "test_release_policy.py": ("approved_branch_modes", "invalid_policy_is_rejected"),
    },
    "ops": {
        MODULES / "ops/tests/infrastructure/test_legacy_resources.py": None,
        MODULES / "ops/tests/infrastructure/test_llm_attempts.py": None,
        MODULES / "ops/tests/infrastructure/test_notification_outbox.py": None,
        SHARED / "test_r13.py": ("invalid_snapshot_cannot_be_upgraded_or_repaired_during_inspection",),
        SHARED / "test_r15.py": ("snapshot_with_possible_writer_is_never_recovered",),
    },
    "verification": {
        MODULES / "verification/tests/application/test_signature.py": None,
        MODULES / "verification/tests/infrastructure/test_verifier.py": None,
        MODULES / "verification/tests/infrastructure/test_managed_verifier.py": None,
        MODULES / "verification/tests/infrastructure/test_verifier_abort.py": None,
        SHARED / "test_task_commit.py": ("rejects_wrong_revision_sha_inherited_and_multiple_markers", "rejects_merge_history"),
        SHARED / "test_preflight.py": ("verifier_fingerprint_preserves_persisted_preflight_format",),
        SHARED / "test_r15.py": ("invalid_sha_never_participates_in_trusted_signature",),
        SHARED / "test_isolated_executor.py": ("environment_is_built_from_names_not_filtered_from_a_copy",
                              "policy_refuses_to_pass_credentials_or_scratch_names"),
        SHARED / "test_cancellation_recovery.py": ("windows_descendants_stop_after_timeout_or_supervisor_exit",),
    },
}


class ImportBoundary:
    """Apply only to this invocation, including imports inside fixtures and functions."""

    def __init__(self, module):
        self.allowed = {module, "platform", "policy"}
        self.violations = set()

    def find_spec(self, fullname, path=None, target=None):
        parts = fullname.removeprefix("backend.").split(".")
        if (parts[0] in {"psycopg", "mcp", "uvicorn", "httpx"}
                or (parts[0] == "modules" and len(parts) > 1 and parts[1] not in self.allowed)):
            self.violations.add(fullname)
            raise ImportError(f"Dependency outside isolated suite: {fullname}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", choices=sorted(SUITES))
    module = parser.parse_args().module
    targets = []
    for path, names in SUITES[module].items():
        if names is None:
            targets.append(str(path))
        else:
            targets.extend(f"{path}::test_{name}" for name in names)

    os.environ.pop("TEST_PROJECT_REGISTRY_POSTGRES_DSN", None)
    os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    boundary = ImportBoundary(module)
    sys.meta_path.insert(0, boundary)
    import pytest

    result = pytest.main(["-q", "-rs", "-p", "pytest_asyncio.plugin", "-p", "no:cacheprovider", *targets])
    if boundary.violations:
        print("Imports outside suite:", sorted(boundary.violations), file=sys.stderr)
        return 1
    return result


if __name__ == "__main__":
    sys.exit(main())
