"""Development page to review triage results without the frontend.

Registered only with APP_ENV=development (see app/api/main.py) and kept out
of the OpenAPI schema. Plain HTML built here, no template engine: every value
goes through `_e()` (html.escape) because email content is untrusted input.
The run button always launches a DRY run.
"""

from collections.abc import Mapping, Sequence
from html import escape
from typing import Annotated, TypeVar
from urllib.parse import parse_qs, quote, urlencode

from fastapi import APIRouter, Query, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse

from app.integrations.claude_agent.exceptions import UnavailableCause
from app.modules.email_processing.deps import KeywordRulesServiceDep, TriageServiceDep
from app.modules.email_processing.models import KeywordRuleGroup
from app.modules.email_processing.schemas import (
    DecisionSource,
    SignalStrength,
    SignalType,
    TriageResultFilters,
    TriageResultRead,
    TriageRunSummary,
    TriageStatus,
)

dev_router = APIRouter(prefix="/dev", include_in_schema=False)

E = TypeVar("E", TriageStatus, DecisionSource)

PAGE_SIZE = 100
DEFAULT_RUN_LIMIT = 10
MAX_RUN_LIMIT = 100

_STYLE = """
body { font-family: system-ui, sans-serif; margin: 1.5rem; color: #1f2328; }
h1 { font-size: 1.4rem; } h2 { font-size: 1.1rem; margin-top: 2rem; }
table { border-collapse: collapse; width: 100%; font-size: .85rem; }
th, td { border: 1px solid #d0d7de; padding: .3rem .45rem; text-align: left;
         vertical-align: top; }
th { background: #f6f8fa; }
form { display: flex; gap: .6rem; align-items: end; flex-wrap: wrap; margin: .6rem 0; }
label { display: flex; flex-direction: column; font-size: .8rem; gap: .15rem; }
.summary { background: #ddf4ff; border: 1px solid #54aeff; padding: .5rem .8rem; }
.warning { background: #fff8c5; border: 1px solid #d4a72c; padding: .5rem .8rem; }
.muted { color: #656d76; } .tag { font-family: ui-monospace, monospace; }
.status-applied { color: #1a7f37; } .status-failed { color: #cf222e; }
"""


def _e(value: object) -> str:
    return "" if value is None else escape(str(value), quote=True)


def _enum(kind: type[E], raw: str | None) -> E | None:
    try:
        return kind(raw) if raw else None
    except ValueError:
        return None


def _bool(raw: str | None) -> bool | None:
    return {"true": True, "false": False}.get((raw or "").lower())


def _limit(raw: Sequence[str] | None) -> int:
    try:
        value = int(raw[0]) if raw else DEFAULT_RUN_LIMIT
    except ValueError:
        value = DEFAULT_RUN_LIMIT
    return max(1, min(value, MAX_RUN_LIMIT))


def _options(name: str, values: Sequence[str], selected: str | None) -> str:
    options = ['<option value="">(any)</option>'] + [
        f'<option value="{_e(v)}"{" selected" if v == selected else ""}>{_e(v)}</option>'
        for v in values
    ]
    return f'<select name="{_e(name)}">{"".join(options)}</select>'


def _changes(result: TriageResultRead) -> str:
    parts = [f"+{label}" for label in result.added_labels]
    parts += [f"−{label}" for label in result.removed_labels]
    text = " ".join(parts) or "—"
    if result.labels_to_create:
        text += f" (create: {', '.join(result.labels_to_create)})"
    return f'<span class="tag">{_e(text)}</span>'


def _matches(result: TriageResultRead) -> str:
    # Results from before signals existed have no strength.
    return _e(
        ", ".join(
            f"{m.keyword} ({m.field} ×{m.count}{f', {m.strength}' if m.strength else ''})"
            for m in result.matched_keywords
        )
    )


def _guardrail(result: TriageResultRead) -> str:
    return _e(
        ", ".join(f"{s.code} ({s.field} ×{s.count})" for s in result.guardrail_signals)
    )


def _signals(group: KeywordRuleGroup, strength: SignalStrength) -> str:
    return (
        _e(
            ", ".join(
                f"from:{s.value}" if s.type == SignalType.SENDER else s.value
                for s in group.signals
                if s.strength == strength
            )
        )
        or "—"
    )


def _results_table(results: Sequence[TriageResultRead]) -> str:
    if not results:
        return '<p class="muted">No results.</p>'
    rows = []
    for r in results:
        link = f"https://mail.google.com/mail/u/0/#all/{quote(r.gmail_id, safe='')}"
        rows.append(
            "<tr>"
            f"<td>{_e(r.created_at.strftime('%Y-%m-%d %H:%M:%S'))}</td>"
            f"<td>{_e(r.sender)}</td>"
            f'<td><a href="{_e(link)}" target="_blank" rel="noopener noreferrer">'
            f"{_e(r.subject or '(no subject)')}</a></td>"
            f'<td class="status-{_e(r.status)}">{_e(r.status)}</td>'
            f"<td>{_e(r.source)}</td>"
            f"<td>{_e(r.category)}</td>"
            f"<td>{_matches(r) or _guardrail(r)}</td>"
            f"<td>{_changes(r)}</td>"
            f"<td>{'yes' if r.dry_run else 'no'}</td>"
            f'<td class="muted">{_e(r.error)}</td>'
            "</tr>"
        )
    return (
        "<table><thead><tr><th>Date</th><th>From</th><th>Subject</th><th>Status</th><th>Source</th>"
        "<th>Group</th><th>Matched signals</th><th>Changes (planned or applied)</th>"
        "<th>Dry run</th><th>Error</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
    )


def _groups_table(groups: Sequence[KeywordRuleGroup]) -> str:
    if not groups:
        return '<p class="muted">No keyword groups.</p>'
    rows = "".join(
        "<tr>"
        f"<td>{_e(g.priority)}</td>"
        f"<td>{_e(g.label)}</td>"
        f"<td>{'active' if g.is_active else 'inactive'}</td>"
        f"<td>{_signals(g, SignalStrength.STRONG)}</td>"
        f"<td>{_signals(g, SignalStrength.WEAK)}</td>"
        "</tr>"
        for g in groups
    )
    return (
        "<table><thead><tr><th>Priority</th><th>Label</th><th>State</th>"
        "<th>Strong signals</th><th>Weak signals</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _summary_banner(summary: TriageRunSummary | None, batch_id: str | None) -> str:
    if summary is None:
        return ""
    counts = ", ".join(
        f"{name}: {value}" for name, value in summary.model_dump().items()
    )
    return f'<p class="summary">Dry run {_e(batch_id)} — {_e(counts)}</p>'


def _agent_banner(params: Mapping[str, str]) -> str:
    """Claude failed during the run launched from this page."""
    try:
        cause = UnavailableCause(params.get("agent_cause", ""))
        left = int(params.get("agent_left", ""))
    except ValueError:
        return ""
    return (
        f'<p class="warning">Claude was not available ({_e(cause)}): {left} emails '
        "were left without triage, still in INBOX. The keyword rules were "
        "evaluated as usual.</p>"
    )


@dev_router.get("/triage", response_class=HTMLResponse)
async def triage_page(
    request: Request,
    triage: TriageServiceDep,
    rules: KeywordRulesServiceDep,
    status_: Annotated[str | None, Query(alias="status")] = None,
    source: str | None = None,
    category: str | None = None,
    dry_run: str | None = None,
    batch_id: str | None = None,
) -> HTMLResponse:
    filters = TriageResultFilters(
        status=_enum(TriageStatus, status_),
        source=_enum(DecisionSource, source),
        category=category or None,
        dry_run=_bool(dry_run),
        batch_id=batch_id or None,
    )
    page = await triage.search_results(filters, limit=PAGE_SIZE)
    groups = await rules.list_groups()

    # Summary of the run just launched from this page (see run_dev_triage).
    params = request.query_params
    summary = None
    if "processed" in params:
        try:
            summary = TriageRunSummary.model_validate(
                {
                    key: int(params[key])
                    for key in TriageRunSummary.model_fields
                    if key in params
                }
            )
        except ValueError:
            summary = None

    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Triage (dev)</title><style>{_STYLE}</style></head>
<body>
<h1>Email triage — development</h1>
<p class="muted">Keyword rules and, if enabled, the agent. Runs launched here are always dry runs: Gmail is only read.</p>
{_summary_banner(summary, batch_id)}
{_agent_banner(params)}
<form method="post" action="/dev/triage/run">
  <label>Emails to process<input type="number" name="limit" min="1" max="{MAX_RUN_LIMIT}"
    value="{DEFAULT_RUN_LIMIT}"></label>
  <label>Gmail query (optional)<input type="text" name="query" placeholder="newer_than:7d"></label>
  <button type="submit">Launch dry run</button>
</form>

<h2>Results ({page.total} total, latest {len(page.items)})</h2>
<form method="get" action="/dev/triage">
  <label>Status{_options("status", [s.value for s in TriageStatus], filters.status)}</label>
  <label>Source{_options("source", [s.value for s in DecisionSource], filters.source)}</label>
  <label>Group<input type="text" name="category" value="{_e(category)}"></label>
  <label>Dry run{_options("dry_run", ["true", "false"], (dry_run or "").lower() or None)}</label>
  <label>Batch<input type="text" name="batch_id" value="{_e(batch_id)}"></label>
  <button type="submit">Filter</button> <a href="/dev/triage">Clear</a>
</form>
{_results_table(page.items)}

<h2>Keyword groups</h2>
{_groups_table(groups)}
</body></html>"""
    return HTMLResponse(html)


@dev_router.post("/triage/run")
async def run_dev_triage(
    request: Request, triage: TriageServiceDep
) -> RedirectResponse:
    # The form is read by hand: FastAPI's Form() would need python-multipart.
    form = parse_qs((await request.body()).decode("utf-8"))
    query = (form.get("query") or [""])[0].strip() or None
    report = await triage.run(
        limit=_limit(form.get("limit")), query=query, dry_run=True
    )
    params: dict[str, object] = {"batch_id": report.batch_id, **report.summary.model_dump()}
    if report.agent.unavailable:
        params |= {
            "agent_cause": report.agent.unavailable_cause,
            "agent_left": report.agent.left_in_inbox,
        }
    return RedirectResponse(
        f"/dev/triage?{urlencode(params)}", status_code=status.HTTP_303_SEE_OTHER
    )
