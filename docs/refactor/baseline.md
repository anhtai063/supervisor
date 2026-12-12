# Refactor test baseline

Use this record when comparing a refactor against the same platform and test configuration. A failure is comparable only when the test ID and failure mode both match. Rerun any newly failing test on the candidate and, if it still fails, on the pre-slice revision. A skipped test provides no verification for that environment.

## Windows, Python 3.12

The source before and after the `VerifyResult` extraction (`ab1ef5d` and `8b23fe0`) was tested with pytest 9.2, without `TEST_PROJECT_REGISTRY_POSTGRES_DSN`. Each run collected 715 test cases from `src/tests`. Running from the repository root also collected the standalone verifier test under `tools`.

The following failures were observed on both revisions:

| Test | Failure mode |
| --- | --- |
| `test_verifier.py::test_timeout_kills_and_cleans` | The build hit the timeout before the test phase ran. |
| `test_verifier_abort.py::test_abort_during_a_run_returns_aborted_cleans_the_worktree_and_stops_the_command` | The directory was removed but Git kept its worktree registration. |
| `test_verifier_abort.py::test_an_abort_that_races_a_finished_command_is_never_a_pass_or_a_test_failure[finished-ok]` | Git kept the worktree registration after abort and cleanup. |
| `test_verifier_abort.py::test_an_abort_that_races_a_finished_command_is_never_a_pass_or_a_test_failure[finished-failing]` | Git kept the worktree registration after abort and cleanup. |

The Windows backup snapshot test failed with `WinError 5` on the first run and passed on the second. The R7 decision-routing acceptance test timed out in the grouped second run and passed on its isolated rerun. These intermittent outcomes still require reruns if they recur.

Before the test directory move, the working tree collected 717 tests from the repository root. Its expanded architecture gate reported the onboarding import cycle among `portal_activation`, `setup_jobs`, and `setup_worker`. That cycle must be resolved before recording a passing architecture gate. Keep the import violation baseline empty.
