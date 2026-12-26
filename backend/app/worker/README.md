# worker

Background jobs that run outside the HTTP process. They reuse the same
building blocks as the API: `create_engine_and_session_factory` for the
database, `create_gmail_client` for Gmail and the `build_*` wiring functions
of each module (`app/modules/<module>/deps.py`).

- `main.py`: the worker process. `python -m app.worker.main` runs a pass every
  `WORKER_TRIAGE_INTERVAL_MINUTES`; `--once` runs a single one. Errors are
  logged and tried again in the next pass; SIGTERM and SIGINT finish the emails
  in progress. It does not run migrations.
- `jobs.py`: `run_inbox_triage(...)`, one worker pass (`TriageService.run_inbox`
  plus its state), and `run_email_triage(...)`, one manual run
  (`TriageService.run`). Rules and agent only write to Gmail with their own
  switch (`EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS`, `EMAIL_TRIAGE_APPLY_AGENT_ACTIONS`).
  A pass where Claude was not available ends as failed: the next one starts
  from the same point.
- `state.py`: `worker_state` table, one row per task and mode (dry run or real):
  `last_successful_run` (how far back to read), last attempt, status and error, and the reason, cause
  and date of the last failure (`last_failure_*`).
- `run_triage.py`: command to launch a manual run, which does not touch the
  worker state:

  ```bash
  uv run python -m app.worker.run_triage --limit 20 [--query "newer_than:7d"] \
      [--label INBOX] [--reprocess] [--apply]
  ```

Logs from loggers under `app.worker` go to the `worker` channel. What the agent
does goes to `logs/agents-worker.jsonl` (loop) or `logs/agents-cli.jsonl`
(`run_triage`).
