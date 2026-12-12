"""Reserve old request IDs without queueing old work or granting evidence."""
import json

from psycopg.types.json import Jsonb


def import_requests(db, project, workflow, requests):
    if db.execute("SELECT 1 FROM managed_report_requests WHERE project_id=%s LIMIT 1", (project,)).fetchone():
        raise ValueError("target already has requests")
    for row in requests:
        finalized = row["state"] == "finalized"
        if not finalized and row["state"] != "reconcile":
            raise ValueError("unresolved request")
        response = Jsonb(json.loads(row["response_json"])) if finalized else None
        db.execute(
            "INSERT INTO managed_report_requests "
            "(project_id,workflow_id,request_id,fingerprint,state,response,created_at,updated_at,sqlite_replay) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true)",
            (project, workflow, row["request_id"], bytes.fromhex(row["fingerprint"]),
             "finalized" if finalized else "interrupted", response, row["created_at"], row["updated_at"]),
        )
