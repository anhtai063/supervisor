# Managed pre-PR verification

Enable on a candidate Supervisor by setting `SUPERVISOR_PREFLIGHT_BRANCH_PREFIXES`
to a JSON object mapping authorized workflow UUIDs to branch prefixes, for
example `{"00000000-0000-0000-0000-000000000001":"feature/"}`. Use the UUID of the
candidate workflow. With no mapping, the MCP tools are absent. The new table is
installed by the normal PostgreSQL registry migrations.

`SUPERVISOR_PREFLIGHT_PARALLEL` defaults to 2 for the preflight pool and
`SUPERVISOR_PREFLIGHT_PER_PROJECT` defaults to 1. Each project can have at most
32 unfinished preflight requests. These limits apply to preflight. Reports and
setup jobs retain their existing execution controls.

1. Push the branch. With its project agent token, call `start_preflight` on
   `/mcp` with the workflow UUID in `workflow_id`, `request_id`, `branch`, and full `commit` SHA.
2. Poll `get_preflight_status` with the same workflow and request ID. If
   submission times out, resend the same arguments. An existing result is
   scoped to the requesting project and workflow.
3. Use a finished PASS only for its resolved SHA and returned verifier profile.
   To verify a new SHA or explicitly rerun a completed check, use a new request ID.

The service checks branch membership against the configured remote when the
worker fetches the branch. A rewritten or deleted branch can cause queued work
to fail. Each check uses an isolated export and its own temporary Git ref. It
requires an existing verifier profile with filesystem and namespace isolation.
The profile fingerprint is pinned at enqueue. A change before execution causes
the request to finish with `profile_changed`.

Workers renew PostgreSQL leases. An expired lease can be reclaimed with a new
fence. A worker with an expired or superseded lease cannot publish a result.
STOP generation changes and revoked request credentials also block publication.
The API returns diagnostics and exit status. Build logs, reviewer decisions,
task completion and merge remain outside this tool.

For the GitHub source review pilot, use the [review workflow](github-review.md).
