# Portal activation

Enable `SUPERVISOR_PORTAL_ACTIVATION=on` only on a managed listener configured with PostgreSQL and the management portal. Point `SUPERVISOR_SETUP_ROOT` and `SUPERVISOR_TOOL_CACHE` to the same directories used by the setup worker. Select the allowed reviewer models through `SUPERVISOR_PORTAL_REVIEWER_MODELS`. Private HTTPS remotes use the shared vault configuration. Existing operator JSON profiles can continue to serve their own workflows.

1. Complete Git connection, discovery and environment setup. Issue project-scoped agent and reviewer credentials from the portal.
2. Select the agent credential and workflow. Approve the committed task manifest, the full verification commit SHA and the build and test commands. Replacing this configuration requires explicit confirmation and invalidates subsequent setup evidence.
3. Run Verification. The setup worker must execute tests successfully in a private, offline filesystem and network namespace. The committed manifest must match the approved revision.
4. Select the reviewer credential and model and set the project's daily review limit. For a new reviewer, the portal starts at four per UTC day. Clear the field to allow unlimited reviews while keeping usage accounting. The portal displays the Reviewer Worker binding and the agent's MCP configuration. Set the indicated token environment variables in the respective clients and use the same MCP endpoint. Run the existing Reviewer Worker with the displayed binding on a host that can read the project's Git clone.
5. Call `prove_project_activation` over MCP with the selected agent credential and workflow UUID. The shared Reviewer Worker reads the verified snapshot and submits an advisory action. Refresh the activation evidence and activate from the portal before the check expires.

Ordinary managed reports require activation. The activation check uses the project budget and the workflow STOP generation. The configured credentials must still be active when activation succeeds. Activation fixes the reviewer credential and model.

An admin can change the daily review limit after activation in Web Admin. The activation API accepts an integer from 1 to 100 or `null` as the budget. It also accepts a `review_timeout` from 1 to 300 seconds, with a default of 45 seconds for portal-managed workflows. An update that omits the timeout preserves the existing value.

## Automatic activation for approved projects

Set `SUPERVISOR_PORTAL_ACTIVATION_PROFILES` to an operator-owned JSON file. The file maps project UUIDs to approved `workflow_id`, `commit` (full SHA), `manifest` (text), `build_cmd`, `test_cmd`, and `timeout` fields. Leave it unset to use manual activation. Web Admin enables **Xác minh và kích hoạt** once Git, Discovery and Environment have passed.

Run one `python -m modules.bootstrap.interface.activation_worker` process from `src/backend/` for each portal database. Configure the same `SUPERVISOR_POSTGRES_DSN`, `SUPERVISOR_SETUP_ROOT`, `SUPERVISOR_TOOL_CACHE`, vault keys and profile file as the API. Set `SUPERVISOR_PORTAL_REVIEWER_MCP_URL` to the API's loopback HTTP `/mcp` URL and `SUPERVISOR_PORTAL_REVIEWER_CODEX` to the Codex CLI path. When using the operator-configured Codex provider as a fallback, set `SUPERVISOR_PORTAL_REVIEWER_PROVIDER_MODELS` to a JSON object mapping portal model aliases to provider model IDs and configure the provider in the service's Codex configuration.

The worker uses the project's bound agent and reviewer credentials and stores their encrypted form under its vault key ring. Keep the vault keys available when restoring the database. Existing project tokens can be revoked through the portal.

## Web Admin Reviewer connection

An admin can open **Cấu hình LLM** to enter the OpenAI Responses base URL, API key and two model IDs. Web Admin checks both models before saving. The activation worker uses the cheap model for onboarding proofs. To use the strong model for runtime advisories, launch `python -m modules.bootstrap.interface.activation_worker --bindings /path/to/reviewer-bindings.json --mcp-url http://127.0.0.1:PORT/mcp` from `src/backend/` with the same PostgreSQL and vault configuration. Supply the reviewer token using the `token_env` entry in each trusted binding. Both modes reload the provider settings for each poll and pass requests through a short-lived loopback proxy, keeping the provider key in the bootstrap process.

To limit which OpenAI Responses URLs admins can configure, set the same comma-separated `SUPERVISOR_REVIEWER_ALLOWED_ORIGINS` on the API and worker services. Each entry is a scheme, host and optional port. Keep the previous vault keys during rotation until the provider settings have been saved again. Saving the same base URL with an empty API key keeps its existing key and encrypts it with the current vault key.
