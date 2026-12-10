# Environment catalog

Set `SUPERVISOR_ENVIRONMENT_CATALOG` to an operator-controlled JSON file and `SUPERVISOR_TOOL_CACHE` to an existing directory writable only by the setup worker and trusted operators. Configure both paths for the management listener and setup worker. Use a separately provisioned cache on each worker host. The worker requires no root privileges.

The version 1 catalog accepts releases for Git, Python, .NET, Node.js, npm, pnpm and psql. A release without an artifact allows compatible host or cached versions. To enable installation, stage a standalone executable from a trusted source and provide its absolute path and verified lowercase SHA-256 digest.

```json
{
  "version": 1,
  "tools": [
    {"name": "git", "version": "2.39.5"},
    {
      "name": "node",
      "version": "22.14.0",
      "artifact": "/srv/approved-artifacts/node-22.14.0",
      "sha256": "<replace with the verified 64-character hex digest>"
    }
  ],
  "services": [
    {"id": "development-db", "kind": "postgresql", "host": "postgres.internal", "port": 5432}
  ]
}
```

After discovery, select tool releases and service IDs in the project's **Environment profile**, save it, and run the environment step. The worker probes version output and considers a tool compatible when its major and minor match and its patch meets or exceeds the requested patch. It prefers the host, then a verified compatible cache entry, then the approved artifact. A new artifact must report its exact pinned version before publication. The job history distinguishes each outcome.

Dependent service IDs map to operator-supplied PostgreSQL or Redis endpoints. The worker checks protocol reachability without credentials. A passing probe verifies the listener protocol and leaves authentication and application health to later verification. Profile changes fence older jobs and invalidate downstream setup evidence.
