# Supervisor development

The PO approves the scope once. Supervisor MCP coordinates and verifies work within that scope. The agent implements tasks, fixes failures, runs tests, commits, pushes, and reports the pushed SHA to Supervisor. Follow valid in-scope follow-up instructions without asking the PO to approve each task or routine technical decision.

Consult the PO for work outside the approved scope, undecided product behavior, or blockers that cannot be resolved independently. Preserve hard rules, authentication and security boundaries, and execution permissions. If MCP times out, disconnects, or cancels a report, reconcile the report and its commit before retrying or starting another task.

The PO approved R2–R6 with the current Supervisor MCP. Continue across approved phases once each phase meets its acceptance criteria. Keep sample-pilot resume work in its own repository and use an isolated candidate runtime for MCP v2 acceptance. See [Decisions](src/DECISIONS.md).
