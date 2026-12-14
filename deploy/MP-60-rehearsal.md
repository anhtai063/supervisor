# MP-60 SQLite to PostgreSQL rehearsal

Use a disposable PostgreSQL database and an offline copy of the current R7
SQLite authority. The rehearsal module is separate from the Supervisor
listener, PostgreSQL registry migrations, and the SQLite write path.

| SQLite tables | PostgreSQL rehearsal mapping |
| --- | --- |
| repositories, workflows, sessions, rounds | Original repository, workflow, session and round identifiers, watermarks, verdicts and history |
| requests, request_queue | Request identity, fingerprint, final response, queue ordering, ownership and fence |
| task_manifests, manifest_tasks, coverage_evidence | Manifest and task revisions, commit, verification profile and linked round |
| notification_outbox, decision_queue | Delivery and decision identities, state and payloads |
| llm_budget_days, llm_attempts | Daily counters, attempt outcomes, retry lineage and token accounting |
| schema_migrations, legacy_imports | Original schema checksums and pre-R1 import provenance |

Tables and columns keep their names. SQLite INTEGER maps to PostgreSQL
bigint, TEXT maps to text, and NULL remains NULL. Primary keys keep their
column order. JSON held in SQLite TEXT retains its original representation.
The module checks the source against the current R7 schema and SQLite integrity
and foreign-key checks. A digest covers the version and ordered contents of
every table. The import checks the digest by reading back PostgreSQL before
commit. Replay checks the same digest, and a different snapshot cannot take
over an existing rehearsal schema. Transaction-scoped locking serializes
imports to the same schema. Failed imports roll back the schema and all rows.

The PostgreSQL schema is an offline mirror. It does not supply managed project
identities or implement live request, decision, or accounting transitions.
Restore recreates the canonical SQLite schema with its constraints and
triggers, compares all rows and validates SQLite integrity and foreign keys
before publishing a new file. No dual writes or authority switch are involved.
Production cutover and SQLite removal remain a separate PO decision.

Run the isolated rehearsal from the checkout root with a disposable DSN in
TEST_PROJECT_REGISTRY_POSTGRES_DSN.

    python -m pytest -q src/backend/modules/ops/tests/infrastructure/test_sqlite_pg_rehearsal.py

The test uses synthetic rows in every legacy table, races four imports, checks
replay and conflict, injects an interrupted import, verifies the rollback and
retry, checks round-trip parity, and rejects a corrupted mirror. It compares
the source file hash before and after the rehearsal.
