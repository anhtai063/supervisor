"""Persistent onboarding state; execution evidence must come from trusted jobs."""
STEPS = ('Registration','Git connection','Discovery','Environment','Agent configuration','Verification','Workflow configuration','Activation')


def initialize(db, project_id):
    db.execute("""INSERT INTO project_setup_steps(project_id,step,state)
        SELECT %s,n,CASE WHEN n=1 THEN 'passed' WHEN n=2 THEN 'pending' ELSE 'locked' END
        FROM generate_series(1,8) n ON CONFLICT DO NOTHING""", (project_id,))


def snapshot(db, project_id):
    return [dict(step=n,name=STEPS[n-1],state=state,revision=rev) for n,state,rev in db.execute(
        'SELECT step,state,revision FROM project_setup_steps WHERE project_id=%s ORDER BY step',(project_id,))]


def invalidate(db, project_id, step):
    if type(step) is not int or not 2 <= step <= 8:
        raise ValueError('invalid step')
    rows = db.execute('SELECT step,state FROM project_setup_steps WHERE project_id=%s ORDER BY step FOR UPDATE',(project_id,)).fetchall()
    if len(rows)!=8 or any(state!='passed' for n,state in rows if n<step):
        raise ValueError('previous steps incomplete')
    if db.execute("SELECT 1 FROM portal_workflow_activation WHERE project_id=%s AND activated_at IS NOT NULL",
                  (project_id,)).fetchone():
        raise ValueError("active workflow configuration is frozen")
    db.execute("""UPDATE project_setup_steps SET revision=revision+1,
        state=CASE WHEN step=%s THEN 'pending' ELSE 'locked' END
        WHERE project_id=%s AND step >= %s""",(step,project_id,step))


def cancel_queued(db, project, from_step):
    """After invalidation, drop queued jobs whose result could no longer be accepted."""
    from psycopg.types.json import Jsonb
    return db.execute("UPDATE setup_jobs SET state='failed',finished_at=now(),evidence=%s WHERE project_id=%s AND state='queued' AND step>=%s",
                      (Jsonb({'error':'invalidated'}),project,from_step)).rowcount
