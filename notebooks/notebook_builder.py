"""
CI Hygiene Notebook: generate a Datadog Notebook with CI health report.

generate_hygiene_notebook  → creates a DD Notebook via Notebooks API
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from core.dd_api import DatadogClient, DDApiError


_LOOKBACK_TO_LIVE_SPAN = {1: "1d", 2: "2d", 7: "1w", 30: "1mo"}


def _md_cell(text: str) -> dict:
    return {
        "type": "notebook_cells",
        "attributes": {"definition": {"type": "markdown", "text": text}},
    }


def _query_value_cell(
    title: str,
    query: str,
    aggregator: str = "avg",
    unit: str = "",
    precision: int = 0,
    live_span: str = "1w",
    size: str = "m",
) -> dict:
    defn: dict = {
        "type": "query_value",
        "title": title,
        "requests": [{"q": query, "aggregator": aggregator}],
        "autoscale": True,
        "precision": precision,
    }
    if unit:
        defn["custom_unit"] = unit
    return {
        "type": "notebook_cells",
        "attributes": {
            "definition": defn,
            "time": {"live_span": live_span},
            "graph_size": size,
        },
    }


def _timeseries_cell(
    title: str,
    query: str,
    display_type: str = "line",
    live_span: str = "1w",
    size: str = "l",
) -> dict:
    return {
        "type": "notebook_cells",
        "attributes": {
            "definition": {
                "type": "timeseries",
                "title": title,
                "requests": [{"q": query, "display_type": display_type}],
                "yaxis": {"include_zero": True},
            },
            "time": {"live_span": live_span},
            "graph_size": size,
        },
    }


def _toplist_cell(
    title: str,
    query: str,
    live_span: str = "1w",
    size: str = "l",
) -> dict:
    return {
        "type": "notebook_cells",
        "attributes": {
            "definition": {
                "type": "toplist",
                "title": title,
                "requests": [{"q": query}],
            },
            "time": {"live_span": live_span},
            "graph_size": size,
        },
    }


def _org_section_cells(org: str, features: dict, live_span: str = "1w") -> list[dict]:
    """Return all notebook cells for a single org section."""
    f = f"git.repository_url:*github.com/{org}/*"
    cells = []

    cells.append(_md_cell(f"## {org}\n\n---"))

    cells.append(_md_cell("### Coverage\n\nHow many repositories are actively running pipelines."))
    cells.append(_query_value_cell(
        title="Active repos (pipelines in window)",
        query=f"count_nonzero(sum:ci_app.pipelines.total{{{f}}} by {{git.repository_url}}.rollup(sum, 604800))",
        aggregator="last", live_span=live_span, size="s",
    ))
    cells.append(_timeseries_cell(
        title="Pipeline runs by repository",
        query=f"sum:ci_app.pipelines.total{{{f}}} by {{git.repository_url}}.rollup(sum, 86400)",
        display_type="bars", live_span=live_span,
    ))

    cells.append(_md_cell("### Reliability\n\nPipeline pass rate and failure patterns."))
    cells.append(_query_value_cell(
        title="Pass rate",
        query=f"(sum:ci_app.pipelines.total{{{f},status:success}} / sum:ci_app.pipelines.total{{{f}}}) * 100",
        aggregator="avg", unit="%", precision=1, live_span=live_span, size="s",
    ))
    cells.append(_timeseries_cell(
        title="Pipeline runs by status",
        query=f"sum:ci_app.pipelines.total{{{f}}} by {{status}}.rollup(sum, 3600)",
        display_type="bars", live_span=live_span,
    ))
    cells.append(_toplist_cell(
        title="Top failing pipelines",
        query=f"top(sum:ci_app.pipelines.total{{{f},status:error}} by {{pipeline_name}}, 10, 'sum', 'desc')",
        live_span=live_span,
    ))

    cells.append(_md_cell("### Speed\n\nAverage pipeline duration. Elevated duration can indicate resource contention or slow jobs."))
    cells.append(_timeseries_cell(
        title="Average pipeline duration",
        query=f"avg:ci_app.pipelines.duration{{{f}}}.rollup(avg, 3600)",
        display_type="line", live_span=live_span,
    ))

    cells.append(_md_cell("### Branch Activity\n\nDistribution of pipeline runs across branches."))
    cells.append(_toplist_cell(
        title="Most active branches",
        query=f"top(sum:ci_app.pipelines.total{{{f}}} by {{git.branch}}, 20, 'sum', 'desc')",
        live_span=live_span,
    ))
    cells.append(_timeseries_cell(
        title="Daily pipeline volume by branch",
        query=f"sum:ci_app.pipelines.total{{{f}}} by {{git.branch}}.rollup(sum, 86400)",
        display_type="bars", live_span=live_span,
    ))

    cells.append(_md_cell("### Runner Health\n\nPipelines stuck in running state indicate GitHub Actions runner availability issues."))
    cells.append(_query_value_cell(
        title="Pipelines stuck running (>30m)",
        query=f"sum:ci_app.pipelines.total{{{f},status:running}}.rollup(sum, 1800)",
        aggregator="sum", live_span=live_span, size="s",
    ))

    if features.get("test_visibility"):
        cells.append(_md_cell("### Test Health\n\nFlaky tests and test pass rates (Test Visibility enabled)."))
        cells.append(_toplist_cell(
            title="Flaky tests",
            query=f"top(sum:ci_app.tests.runs{{{f},test_is_new:false,test_status:fail}} by {{test_full_name}}, 20, 'sum', 'desc')",
            live_span=live_span,
        ))

    return cells


async def generate_hygiene_notebook(
    customer_dir: Path,
    dd_api_key: str,
    dd_app_key: str = "",
    dd_site: str = "datadoghq.com",
    lookback_days: int = 7,
    org_filter: list[str] | None = None,
) -> str:
    """Create a Datadog Notebook with CI hygiene report for all ci_ok orgs."""
    gap_path = customer_dir / "gap_analysis.json"
    if not gap_path.exists():
        return "ERROR: No gap_analysis found. Run generate_gap_report first."

    cfg_path = customer_dir / "config.json"
    if not cfg_path.exists():
        return "ERROR: Customer not registered. Run add_customer first."

    if lookback_days not in _LOOKBACK_TO_LIVE_SPAN:
        return f"ERROR: lookback_days must be one of {sorted(_LOOKBACK_TO_LIVE_SPAN)}; got {lookback_days}."

    if not dd_app_key:
        return "ERROR: dd_app_key is required to create a notebook (notebooks_write scope needed)."

    cfg = json.loads(cfg_path.read_text())
    gap_data = json.loads(gap_path.read_text())
    features = cfg.get("features", {})
    customer_id = cfg.get("customer_id", customer_dir.name)

    ci_ok_orgs = sorted(
        org for org, data in gap_data.get("orgs", {}).items()
        if data.get("status") == "ci_ok"
    )
    if org_filter:
        ci_ok_orgs = [o for o in ci_ok_orgs if o in org_filter]

    if not ci_ok_orgs:
        return (
            "No ci_ok orgs found — notebook not created.\n"
            "Run generate_gap_report first. Hygiene report only covers orgs with CI data flowing."
        )

    live_span = _LOOKBACK_TO_LIVE_SPAN.get(lookback_days, "1w")
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    cells = [_md_cell(
        f"# CI Hygiene Report — {customer_id}\n\n"
        f"Generated: {generated_at} | Orgs: {len(ci_ok_orgs)} | Lookback: {lookback_days}d\n\n"
        f"CI/CD health signals for all active orgs. Data is live from Datadog CI Visibility."
    )]
    for org in ci_ok_orgs:
        cells.extend(_org_section_cells(org, features, live_span))

    client = DatadogClient(dd_api_key, dd_app_key, dd_site)
    notebook_name = f"CI Hygiene Report — {customer_id} — {generated_at}"
    try:
        result = await client.create_notebook(notebook_name, cells, live_span)
    except DDApiError as e:
        return f"ERROR creating notebook: {e}"

    notebook_id = result.get("data", {}).get("id", "unknown")
    notebook_url = f"https://app.{dd_site}/notebook/{notebook_id}"

    return "\n".join([
        f"Hygiene notebook created: {notebook_url}",
        f"Name: {notebook_name}",
        f"Orgs covered ({len(ci_ok_orgs)}): {', '.join(ci_ok_orgs)}",
        "",
        "Share this link with engineering leadership for a live CI/CD health overview.",
    ])
