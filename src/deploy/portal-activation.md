# Portal activation

Enable `SUPERVISOR_PORTAL_ACTIVATION=on` only on a managed listener configured with PostgreSQL and the management portal. Point `SUPERVISOR_SETUP_ROOT` and `SUPERVISOR_TOOL_CACHE` to the same directories used by the setup worker. Select the allowed reviewer models through `SUPERVISOR_PORTAL_REVIEWER_MODELS`. Private HTTPS remotes use the shared vault configuration. Existing operator JSON profiles can continue to serve their own workflows.

1. Complete Git connection, discovery and environment setup. Issue project-scoped agent and reviewer credentials from the portal.
2. Select the agent credential and workflow. Approve the committed task manifest, the full verification commit SHA and the build and test commands. Replacing this configuration requires explicit confirmation and invalidates subsequent setup evidence.
3. Run Verification. The setup worker must execute tests successfully in a private, offline filesystem and network namespace. The committed manifest must match the approved revision.
4. Select the reviewer credential and model and set the project's daily review limit. For a new reviewer, the portal starts at four per UTC day. Clear the field to allow unlimited reviews while keeping usage accounting. The portal displays the Reviewer Worker binding and the agent's MCP configuration. Set the indicated token environment variables in the respective clients and use the same MCP endpoint. Run the existing Reviewer Worker with the displayed binding on a host that can read the project's Git clone.
5. Call `prove_project_activation` over MCP with the selected agent credential and workflow UUID. The shared Reviewer Worker reads the verified snapshot and submits an advisory action. Refresh the activation evidence and activate from the portal before the check expires.

Ordinary managed reports require activation. The activation check uses the project budget and the workflow STOP generation. The configured credentials must still be active when activation succeeds. Activation fixes the reviewer credential and model.

An admin can change the daily review limit after activation in Web Admin. The activation API accepts an integer from 1 to 100 or `null` as the budget. It also accepts a `review_timeout` from 1 to 300 seconds, with a default of 45 seconds for portal-managed workflows. An update that omits the timeout preserves the existing value.

The legacy MCP authorization and decision rules still apply to their existing workflows.

## Automatic activation for approved projects

At deployment, set `SUPERVISOR_PORTAL_ACTIVATION_PROFILES` to the path of an
operator-owned JSON file. Leave it unset on environments using the existing
activation flow. The file maps project UUIDs to approved `workflow_id`,
`commit` (full SHA), `manifest` (text), `build_cmd`, `test_cmd`, and
`timeout` fields. Approve changes to the commit, commands, or manifest through
the same process as other verifier profiles. Web Admin enables activation once
Git, Discovery and Environment have passed.

Run one `python -m reviewer.portal_worker` process per portal database as a
service from `src/`. Configure the same portal database, setup root, vault key
ring and profiles file as the listener. Give the service the loopback MCP v2
URL in `SUPERVISOR_PORTAL_REVIEWER_MCP_URL`, the Codex CLI path in
`SUPERVISOR_PORTAL_REVIEWER_CODEX`, and an approved mapping of portal model
names to provider model IDs in
`SUPERVISOR_PORTAL_REVIEWER_PROVIDER_MODELS`. Configure the CLI to use the approved provider (for example, 9router) and provision its credentials
for the service at deployment. Keep credentials out of the profiles file.
The service verifies the MCP advisory using the project and workflow binding.
A missing provider configuration leaves the project unactivated and Web Admin
shows a retryable Reviewer error.

After an automatic request starts, the portal stores the project's two role
secrets encrypted under its vault key ring. Keep those keys available when
restoring the database. Existing project tokens can be administered using the
established revocation process.


## Web Admin Reviewer connection

An Admin can open **Cấu hình LLM** and enter the OpenAI Responses base URL, API key and
two model IDs. The portal probes both models before saving. The activation smoke review
uses the cheap model. The Reviewer selects strong for decisions outside the activation probe.
Until a connection is saved, the activation worker uses its operator-configured Codex provider.

By default, an Admin can configure any valid HTTP or HTTPS OpenAI Responses URL
that the environment can reach. Operators who need to restrict outbound Reviewer
requests can set the same comma-separated `SUPERVISOR_REVIEWER_ALLOWED_ORIGINS`
on the managed listener and the activation worker. Each entry is a scheme, host
and optional port, for example `https://provider.example.com`.

Keep previous vault keys available during rotation until the Reviewer configuration has
been saved again. Saving on the same base URL with an empty API key re-encrypts the existing
key with the current vault key. The worker reads the updated configuration for each review.
