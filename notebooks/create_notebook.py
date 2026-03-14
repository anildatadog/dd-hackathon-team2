"""
create_notebook tool

Creates a single Datadog notebook from rows classified as dashboard_widget
in classified.csv. Each eligible row becomes one timeseries cell.

Notebook title: "<customer_id> — Migrated SPL Visualisations"
Saves notebook info to notebooks.json in the customer directory.
"""

import asyncio
import csv
import json
from pathlib import Path

from core.dd_api import DatadogClient

# Map SPL rollup names to DD API compute aggregation values
_ROLLUP_MAP = {
    "p50": "pc50", "p75": "pc75", "p90": "pc90",
    "p95": "pc95", "p99": "pc99",
    "avg": "avg", "sum": "sum", "min": "min", "max": "max",
    "count": "count",
}


def build_notebook_cell(title: str, series: list[dict]) -> dict:
    """
    Build one DD notebook timeseries cell from a list of series specs.

    Each series: {label, query, rollup, measure (@field or ""), group_by [list]}
    """
    requests = []
    for s in series:
        rollup = _ROLLUP_MAP.get(s.get("rollup", "count"), "count")
        measure = s.get("measure", "")
        group_by_fields = s.get("group_by") or []

        compute: dict = {"aggregation": rollup}
        if measure:
            compute["facet"] = measure

        group_by = [
            {"facet": f, "limit": 10, "sort": {"aggregation": rollup, "order": "desc"}}
            for f in group_by_fields
        ]

        requests.append({
            "log_query": {
                "index": "*",
                "search": {"query": s.get("query", "")},
                "compute": compute,
                "group_by": group_by,
            },
            "display_type": "line",
            "style": {"palette": "dog_classic", "line_type": "solid", "line_width": "normal"},
        })

    return {
        "type": "notebook_timeseries_cell",
        "attributes": {
            "definition": {
                "type": "timeseries",
                "title": title,
                "requests": requests,
                "yaxis": {"scale": "linear"},
                "show_legend": True,
            },
            "graph_size": "xl",
            "split_by": {"keys": [], "tags": []},
            "time": None,
        },
    }


async def create_notebook(
    customer_dir: Path,
    dd_api_key: str,
    dd_app_key: str,
    dd_site: str = "datadoghq.com",
    dry_run: bool = False,
) -> str:
    classified_path = customer_dir / "classified.csv"
    if not classified_path.exists():
        return "classified.csv not found. Run ingest_splunk_export first."

    with open(classified_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))

    eligible = [
        r for r in rows
        if r.get("artifact_type") == "dashboard_widget"
    ]
    if not eligible:
        return "No dashboard_widget rows with series_json found in classified.csv."

    cfg_path = customer_dir / "config.json"
    cfg = json.loads(cfg_path.read_text()) if cfg_path.exists() else {}
    customer_id = cfg.get("customer_id", customer_dir.name)
    site = cfg.get("dd_site", dd_site)

    cells = []
    preview_lines = []
    for row in eligible:
        title = row.get("title", "Untitled")
        try:
            series = json.loads(row["series_json"])
        except (json.JSONDecodeError, KeyError):
            preview_lines.append(f"  SKIP {title} — invalid series_json")
            continue
        cells.append(build_notebook_cell(title=title, series=series))
        preview_lines.append(f"  cell: {title} ({len(series)} series)")

    notebook_name = f"{customer_id} — Migrated SPL Visualisations"
    payload = {
        "data": {
            "type": "notebooks",
            "attributes": {
                "name": notebook_name,
                "cells": cells,
                "time": {"live_span": "1h"},
            },
        }
    }

    if dry_run:
        return (
            f"DRY RUN — would create notebook '{notebook_name}' with {len(cells)} cell(s):\n"
            + "\n".join(preview_lines)
        )

    async with DatadogClient(dd_api_key, dd_app_key, site) as client:
        result = await client.create_notebook(payload)

    data = result.get("data", {})
    notebook_id = data.get("id", "unknown")
    attrs = data.get("attributes", {})
    notebook_url = attrs.get("url", "")

    notebooks_path = customer_dir / "notebooks.json"
    existing = json.loads(notebooks_path.read_text()) if notebooks_path.exists() else []
    existing.append({
        "id": notebook_id,
        "name": notebook_name,
        "url": notebook_url,
        "cell_count": len(cells),
    })
    notebooks_path.write_text(json.dumps(existing, indent=2))

    return (
        f"Created notebook '{notebook_name}'\n"
        f"  ID:    {notebook_id}\n"
        f"  URL:   {notebook_url}\n"
        f"  Cells: {len(cells)}\n"
        + "\n".join(preview_lines)
    )
