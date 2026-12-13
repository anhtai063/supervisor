# Cut over to managed PostgreSQL

The listener serves only the stateless managed contract at `/mcp`. The URL used by
old clients now requires a project token, a workflow UUID and, for reports, a stable
request ID and full commit SHA. Remove `/v2` from managed URLs and update proxy
routes. A global bearer, the old reviewer secret and the old ping tool are retired.
There is no automatic migration at service startup.

## Prepare without writing to the destination

1. Keep the previous release and its database backups. Stop intake on the old
   listener, finish pending requests, reviews, notifications and provider calls,
   then stop the old service. Preserve its STOP file. Do not copy a live SQLite file.
   Use a trusted, offline copy of a current R7 database with no journal sidecars.
2. From the checkout root, run `python tools/import_legacy.py PATH_TO_COPY`.
   This reads SQLite only, prints counts and a SHA-256 of the canonical table
   contents. Reconcile any unresolved work on the old system. Never edit rows to
   bypass a refusal. Keep the source and digest together in restricted storage.
3. In the destination environment provision an empty project and a single workflow
   using the admin UI. Apply registry migrations through 022 with the managed
   bootstrap. Enable STOP for this workflow before issuing any client credentials.
   Match the Git remote, approved branches, manifest, reviewer settings, round
   limits and quota to the old installation. R7 has no trustworthy project UUID.
   The operator must verify the source-to-destination mapping independently.
4. Stop the destination API and worker. Back up PostgreSQL. Use a trusted
   environment to set `SUPERVISOR_POSTGRES_DSN`; the import command does not
   load a dotenv file. Keep credentials out of the command line and Git remote.

## Import and verify

```sh
python tools/import_legacy.py PATH_TO_COPY \
  --project PROJECT_UUID --workflow WORKFLOW_UUID \
  --remote https://example.org/team/project.git --apply SOURCE_SHA256
```

The importer takes the managed runtime advisory lock. A transaction inserts
the complete logical archive, day-by-day budget consumption, open session
counters and terminal request records. It does not resume the workflow. An
identical retry checks the archive without overwriting newer target state.
After an uncertain commit, retry the exact command, never a new mapping.

Inspect `sqlite_cutovers` for the target project, compare
`encode(source_digest, 'hex')` with the source digest and reconcile report counts
and budget days before resuming. The snapshot is a UTF-8 JSON object of table
names and ordered rows stored as bytea. Restrict access like a production backup.
Records marked reconcile become interrupted. Final responses remain available
through get_report_status. An exact replay with a legacy short SHA can only
read the matching imported result. New work requires a full SHA.
Historical evidence, manifests, reviewer decisions, notifications,
LLM attempts and rounds are archived, not authorized for new execution.
Old notifications are not resent. Managed advisory review replaces the old
decision providers. Reissue project credentials, use explicit reviewer bindings
and verify the approved environment before manually clearing STOP. If the source
was stopped, leave the destination stopped until the original hold is resolved.

## Recovery

Before accepting new writes, stop the destination, restore its pre-import
PostgreSQL backup if needed and revert client routing to the preserved release.
Never run both writers. Once the managed system has accepted writes, stop
intake and reconcile new state before any rollback. The SQLite snapshot cannot
reconstruct later PostgreSQL activity. Production activation is separate from
this source change.
