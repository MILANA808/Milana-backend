# Security Policy

- Report vulnerabilities privately.
- Do not publish private keys.
- Verify releases with `scripts/verify_release.py`.

## Deployment credentials

The admin API is disabled unless `AKSI_ADMIN_TOKEN` is explicitly configured in the deployment secret manager. Never use a committed or predictable development token. Generate a unique high-entropy value and rotate it if it may have been exposed. The `.env.example` file intentionally leaves this value blank.

Browser-side keys and tokens are not protected from same-origin script execution. Do not expose administrative credentials to frontend code.
