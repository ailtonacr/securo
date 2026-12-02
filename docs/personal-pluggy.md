# Personal Meu Pluggy credentials (fork)

Set `PLUGGY_PERSONAL_CREDENTIALS_ENABLED=true` in the self-hosted Compose environment and deploy backend and frontend from this fork (migration 149). Managed instances and the default instance-wide credential flow are unchanged.

Each signed-in user opens Accounts → Connect bank → My Pluggy credentials, enters their own Client ID and Client Secret, and saves. Securo checks the pair against Pluggy before encrypting it and storing it. The same application Client ID cannot be registered to two Securo users. Credentials cannot be read back, including through the financial access-token API.

New connections are bound to the creating user's application identity and widget items must carry that user's opaque ID. Manual and background sync use the connection owner, not the person requesting sync. Shared workspaces can share the financial records under their existing access rules; only the connection owner can reconnect a personal Pluggy link.

Rotating the secret for the same Client ID preserves links. Removing credentials or changing Client ID stops the old links from syncing; restoring the original application identity resumes them. Legacy global links do not automatically adopt personal credentials: export/retain history and explicitly relink before switching modes. Never copy another person's credentials. Disabling personal mode will not fall back to global credentials for personal links.

Back up the PostgreSQL database and the unique instance SECRET_KEY securely. Workspace exports intentionally exclude provider secrets; re-enter credentials when migrating to another instance. Confirm the terms of the user's Meu Pluggy plan independently before enabling real connections.
