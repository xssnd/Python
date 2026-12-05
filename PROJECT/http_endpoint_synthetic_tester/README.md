# HTTP/HTTPS Endpoint Synthetic Transaction Tester

Measures a multi-step web login journey: GET login/CSRF, POST credentials, then GET and validate the dashboard. Intended for authorized monitoring accounts and systems only.

## Requirements
- Python 3.10+
- `python -m pip install requests`

## Configure
Copy `config.example.json` and adjust paths, form fields, expected response codes, and assertions. Store credentials in environment variables; never put secrets in the JSON file.

```bash
export SYNTH_USER='monitor-user'
export SYNTH_PASS='use-a-secret-manager'
python endpoint_tester.py --config config.json --count 5 --interval 60 --json-out results.jsonl --csv-out steps.csv
```

## Notes
- TLS certificate verification is enabled by default. Do not disable it outside isolated test environments.
- CSRF extraction defaults to a common hidden-input pattern; set `csrf_regex` for your application's markup. Cookie names and form field names are configurable.
- `login_success_text`, `login_failure_text`, and `dashboard_text` provide application-specific assertions.
- Avoid high-frequency polling and use a dedicated least-privilege monitoring account.
