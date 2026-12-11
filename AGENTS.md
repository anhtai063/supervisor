# Supervisor development

The PO approves the scope once. Supervisor MCP coordinates and verifies work within that scope. The agent implements tasks, fixes failures, runs tests, commits, pushes, and reports the pushed SHA to Supervisor. Follow valid in-scope follow-up instructions without asking the PO to approve each task or routine technical decision.

Consult the PO for work outside the approved scope, undecided product behavior, or blockers that cannot be resolved independently. Preserve hard rules, authentication and security boundaries, and execution permissions. If MCP times out, disconnects, or cancels a report, reconcile the report and its commit before retrying or starting another task.

The PO approved R2–R6 with the current Supervisor MCP. Continue across approved phases once each phase meets its acceptance criteria. Keep sample-pilot resume work in its own repository and use an isolated candidate runtime for MCP v2 acceptance. See [Decisions](src/DECISIONS.md).

## Supervisor MCP connection

Check that the trusted Codex workspace can list the Supervisor v2 tools before starting the managed workflow. Use the project's agent credential and the approved endpoint for the intended environment. If the workspace cannot connect, record the endpoint or authentication failure in the task status. Use the existing [MCP setup and review submission instructions](src/deploy/github-review.md).

For a workflow that exposes `submit_for_review`, push the task branch and submit the full SHA once. Track the request with `get_review_submission_status` and use the returned PR and review marker. A new SHA or a changed task or release-branch revision needs a new request ID.

## Incremental delivery and acceptance

Split work into small parts with clear acceptance criteria, so each part can be verified and accepted independently wherever dependencies allow. Record the verification result and move each passing part through its required acceptance steps as soon as it is ready.

Track failed or blocked parts separately with the remaining check or blocker. Continue accepting independent parts that pass. Apply the existing review, QA, and deployment gates to each part as required.

## Decision review

Treat a proposed change or workflow as a decision to evaluate. Before endorsing it, check the intended outcome, the assumptions it depends on, and how it fits the current implementation, approved decisions, and team responsibilities. Distinguish verified facts from assumptions. Check the relevant code, configuration, tests, or operational evidence when the recommendation depends on them.

For decisions that materially affect workflow, architecture, security, deployment, or acceptance, examine the strongest case against the proposal. Identify plausible failure modes, how they could affect downstream steps, and what evidence or safeguards would address them. Raise disagreements plainly and explain their consequences. If the proposal is sound, explain which evidence and trade-offs support it.

Compare viable options against the same criteria, including keeping the current approach when it meets the goal. Recommend one option, explain why it is preferable, and state what uncertainty could change the recommendation. Keep the analysis proportionate to the decision. Routine, reversible work can proceed within the approved scope. If a material concern remains after the PO has decided, record it and proceed within the approved scope unless it conflicts with a hard rule or leaves a concrete blocker.
