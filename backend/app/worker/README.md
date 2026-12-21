# worker — work in progress

Background jobs that run outside the HTTP process. They reuse the same
building blocks as the API: `create_engine_and_session_factory` for the
database, `create_gmail_client` for Gmail and the `build_*` wiring functions
of each module (`app/modules/<module>/deps.py`).

- `jobs.py`: `run_email_triage(...)`, one keyword-only triage run
  (`TriageService.run`). Dry run unless asked otherwise AND
  `EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS=true`.
- `run_triage.py`: command to launch that job by hand:

  ```bash
  uv run python -m app.worker.run_triage --limit 20 [--query "newer_than:7d"] \
      [--label INBOX] [--reprocess] [--apply]
  ```

- `main.py`: intentionally empty. The loop and scheduling (e.g. periodic
  triage or Gmail synchronisation) are not implemented yet.

Logs from loggers under `app.worker` go to the `worker` channel.
