# Security

Report vulnerabilities through GitHub private vulnerability reporting on this repository. Do not open a public issue.

In scope: key leakage (logs, cache, reports, exports), path traversal in downloads or uploads, script injection into `report.html` or the web console, unsafe XML or archive parsing, the web console listening beyond the configured host.

Keys are read from the environment or `config.toml`, held in memory, and scrubbed from cache keys, logs, errors and exports. The web console binds `127.0.0.1` by default and has no authentication. Do not expose it to a network you do not trust.
