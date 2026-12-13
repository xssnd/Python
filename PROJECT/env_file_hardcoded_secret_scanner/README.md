# ENV File & Hardcoded Secret Scanner

Read-only, cross-platform Python utility for finding exposed .env values, hardcoded credentials, API tokens, database URLs, and private-key material in project/application trees.

## Features
- One script for Linux, Windows, and macOS; Python 3.9+ and standard library only.
- Detects common AWS, GitHub, GitLab, Slack, Google and Stripe tokens, JWT-like strings, database/basic-auth URLs, PEM private-key headers, and suspicious credential assignments.
- Scans common source/configuration extensions and environment files; supports extension allowlists and additional directory exclusions.
- Skips dependency/build/VCS folders, hidden paths by default, symlinks, binary files, and oversized files.
- Redacts detected values in text, JSON, and CSV reports.
- Checks POSIX permissions on common private-key files and flags group/other access.
- Severity-based exit code for CI/CD; read-only operation, no credential validation or network calls.
- No third-party dependencies.

## Requirements
- Python 3.9+.
- Read access to the target directory. Run with least privilege necessary.

## Usage

Linux/macOS:
    python3 env_secret_scanner.py /srv/apps

Windows PowerShell:
    py .\env_secret_scanner.py C:\inetpub\wwwroot

JSON/CSV reports:
    python env_secret_scanner.py . --format json --output reports/secrets.json
    python env_secret_scanner.py . --format csv --output reports/secrets.csv

Include hidden directories or customize scan:
    python env_secret_scanner.py . --include-hidden
    python env_secret_scanner.py . --extensions .py,.js,.env,.yaml --exclude-dir cache

Fail CI on high/critical findings:
    python env_secret_scanner.py . --fail-on high

## Exit codes
- 0: completed; no finding at or above the selected threshold.
- 1: finding met the --fail-on threshold.
- 2: invalid target/options or report-writing error.

## Production security workflow
1. Treat confirmed credentials as compromised: revoke/rotate them and review provider audit logs.
2. Move secrets to an approved secret manager or securely injected runtime configuration.
3. Prevent recurrence with pre-commit and CI scanning.
4. Deleting a secret from the latest commit is insufficient if it exists in repository history; coordinate history cleanup carefully.
5. Restrict .env/private-key permissions and keep reports private. Reports redact values but still expose paths and contextual snippets.

## Limitations
Pattern-based detection cannot reliably find arbitrary high-entropy strings, secrets split/encoded across files, encrypted vault contents, runtime-injected values, or every provider token. Generic assignment detection can produce false positives. Redaction is best-effort, not a guarantee for custom formats. No findings does not prove a project is secret-free. Review findings manually before blocking production pipelines.
