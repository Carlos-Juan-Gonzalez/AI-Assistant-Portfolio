"""Triage settings of the tests: the defaults, never those of the local .env."""

import os

for name, value in {
    "EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS": "false",
    "EMAIL_TRIAGE_AGENT_ENABLED": "false",
    "EMAIL_TRIAGE_APPLY_AGENT_ACTIONS": "false",
    "EMAIL_TRIAGE_AGENT_MODEL": "claude-haiku-5-5",
    "EMAIL_TRIAGE_AGENT_EFFORT": "low",
    "EMAIL_TRIAGE_MAX_AGENT_CALLS_PER_RUN": "50",
    "EMAIL_TRIAGE_AGENT_EXTRA_CATEGORIES": '["Personal", "Newsletters"]',
    "EMAIL_TRIAGE_ACTIONS_REQUIRING_APPROVAL": '["spam", "trash"]',
    "EMAIL_TRIAGE_MIN_CONFIDENCE": "0.7",
    "EMAIL_TRIAGE_REVIEW_LABEL": "Assistant/Review",
    "EMAIL_TRIAGE_TRASH_LABEL": "Assistant/Trash",
    "EMAIL_TRIAGE_QUARANTINE_LABEL": "Assistant/Quarantine",
}.items():
    os.environ[name] = value  # before anything imports app.core.config
