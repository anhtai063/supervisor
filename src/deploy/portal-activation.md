# Portal activation

Enable `SUPERVISOR_PORTAL_ACTIVATION=on` only on a managed listener configured with PostgreSQL and the management portal. Point `SUPERVISOR_SETUP_ROOT` and `SUPERVISOR_TOOL_CACHE` to the same directories used by the setup worker. Select the allowed reviewer models through `SUPERVISOR_PORTAL_REVIEWER_MODELS`. Private HTTPS remotes use the shared vault configuration. Existing operator JSON profiles can continue to serve their own workflows.

1. Complete Git connection, discovery and environment setup. Issue project-scoped agent and reviewer credentials from the portal.
2. Select the agent credential and workflow. Approve the committed task manifest, the full verification commit SHA and the build and test commands. Replacing this configuration requires explicit confirmation and invalidates subsequent setup evidence.
3. Run Verification. The setup worker must execute tests successfully in a private, offline filesystem and network namespace. The committed manifest must match the approved revision.
4. Select the reviewer credential and model and set the daily review budget. The portal displays the Reviewer Worker binding and the agent's MCP configuration. Set the indicated token environment variables in the respective clients and use the same MCP endpoint. Run the existing Reviewer Worker with the displayed binding on a host that can read the project's Git clone.
5. Call `prove_project_activation` over MCP with the selected agent credential and workflow UUID. The shared Reviewer Worker reads the verified snapshot and submits an advisory action. Refresh the activation evidence and activate from the portal before the check expires.

Ordinary managed reports require activation. The activation check uses the configured project budget and the workflow STOP generation. The configured credential references must still be active when activation succeeds. The active configuration is frozen. The legacy MCP authorization and decision rules still apply to their existing workflows.
