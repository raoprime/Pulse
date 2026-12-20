# Security and privacy

Pulse can read the desktop and control real applications. Run it as a standard Windows user. Keep screen permission limited to the current task where possible.

- Protect `%APPDATA%\Pulse`. Local configuration can contain API keys, and task logs can include message contents.
- Keep the control server bound to localhost. Avoid tunnels, shared machines and untrusted clients.
- Review provider endpoints, proxy headers and fallback rules. They determine which services may receive your data.
- Only install updates from a trusted publisher. The checksum verifies integrity, not publisher identity. See [Updates](UPDATES.md).
- If Pulse behaves unexpectedly, stop the session and inspect the target application before retrying.

Report security issues privately to the repository owner through a verified contact channel. Avoid public posts containing secrets, private screenshots or exploit details. Revoke exposed keys with the affected provider.
