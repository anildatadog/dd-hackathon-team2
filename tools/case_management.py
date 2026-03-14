"""
Tool: create_dd_cases

Creates Datadog Case Management cases from the generated backlog.
Uses Datadog Cases API (v2): https://docs.datadoghq.com/api/latest/case-management/
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import httpx

from tools.customer import _load_full_config

CUSTOMERS_DIR = Path(__file__).parent.parent / "customers"


def _cdir(customer_id: str) -> Path:
    return CUSTOMERS_DIR / customer_id


def _dd_base_url(cfg: dict) -> str:
    site = cfg.get("dd_site", "datadoghq.com")
    sites = {
        "datadoghq.com": "https://api.datadoghq.com",
        "datadoghq.eu": "https://api.datadoghq.eu",
        "us3.datadoghq.com": "https://api.us3.datadoghq.com",
        "us5.datadoghq.com": "https://api.us5.datadoghq.com",
        "ap1.datadoghq.com": "https://api.ap1.datadoghq.com",
    }
    return sites.get(site, f"https://api.{site}")


def _dd_headers(cfg: dict) -> dict:
    return {
        "DD-API-KEY": cfg["dd_api_key"],
        "DD-APPLICATION-KEY": cfg.get("dd_app_key", ""),
        "Content-Type": "application/json",
    }


def create_dd_cases(
    customer_id: str,
    dry_run: bool = True,
    project_key: str = "",
    layer_filter: str = "all",
) -> str:
    """
    POST the approved backlog to Datadog Case Management API.

    BULK SAFEGUARD:
    - dry_run=True (default): shows all cases that will be created, requires YES
    - dry_run=False: creates cases; saves created IDs to generated/dd_case_ids.json

    Args:
        customer_id: Customer slug
        dry_run: Preview without creating (default True — must explicitly set False)
        project_key: DD Case Management project key/id (from config or passed here)
        layer_filter: 'all' or one of: apm_instrumentation, monitor_metadata,
                      service_catalog, servicenow_routing
    """
    cdir = _cdir(customer_id)
    cfg = _load_full_config(customer_id)

    if not cfg.get("dd_api_key"):
        return f"❌ No DD credentials for '{customer_id}'."

    backlog_path = cdir / "generated" / "dd_case_backlog.json"
    if not backlog_path.exists():
        return (
            f"❌ No case backlog found for '{customer_id}'.\n"
            f"   Run generate_dd_case_backlog {customer_id} first."
        )

    backlog = json.loads(backlog_path.read_text())
    layers = backlog.get("layers", [])

    # Apply layer filter
    if layer_filter != "all":
        layers = [l for l in layers if l.get("layer_id") == layer_filter]

    all_cases = []
    for layer in layers:
        for case in layer.get("cases", []):
            all_cases.append({
                "layer": layer["layer_id"],
                "layer_title": layer["title"],
                **case,
            })

    if not all_cases:
        return f"✅ No cases to create (layer_filter='{layer_filter}' returned empty)."

    total = len(all_cases)

    # ── DRY RUN ───────────────────────────────────────────────────────────────
    if dry_run:
        lines = [
            f"⚠️  BULK OPERATION — DRY RUN PREVIEW",
            f"   About to create {total} DD Cases for customer '{customer_id}'",
            f"   Layer filter: {layer_filter}",
            f"   Environment: {cfg.get('dd_site', 'datadoghq.com')}",
            f"",
            f"Cases to be created:",
        ]
        for i, c in enumerate(all_cases[:25], 1):
            priority_label = {"0": "CRITICAL", "1": "HIGH", "2": "MEDIUM", "3": "LOW"}.get(
                c.get("priority", "2"), "MEDIUM"
            )
            lines.append(f"  {i:>3}. [{priority_label}] {c['title'][:70]}")
            lines.append(f"       Layer: {c['layer_title']}")
        if total > 25:
            lines.append(f"  ... and {total - 25} more cases")
        lines.append(
            f"\n  This will CREATE {total} cases in Datadog Case Management.\n"
            f"  Set dry_run=False to proceed."
        )
        return "\n".join(lines)

    # ── LIVE CREATION ─────────────────────────────────────────────────────────
    # Resolve project key
    proj_key = project_key or cfg.get("dd_case_project_key", "")
    if not proj_key:
        return (
            f"❌ No DD Case Management project key configured.\n"
            f"   Pass project_key=<key> or set dd_case_project_key in config.json.\n"
            f"   Find project keys at: https://app.datadoghq.com/cases"
        )

    base_url = _dd_base_url(cfg)
    headers = _dd_headers(cfg)

    created_ids = []
    failed = []

    for case in all_cases:
        payload = {
            "data": {
                "type": "case",
                "attributes": {
                    "title": case["title"][:200],
                    "description": case.get("description", ""),
                    "priority": {"0": "P1", "1": "P2", "2": "P3", "3": "P4"}.get(case.get("priority", "2"), case.get("priority", "P3")),
                    "type": "STANDARD",
                },
                "relationships": {
                    "project": {
                        "data": {"type": "project", "id": proj_key}
                    }
                }
            }
        }

        try:
            r = httpx.post(
                f"{base_url}/api/v2/cases",
                headers=headers,
                json=payload,
                timeout=20,
            )
            r.raise_for_status()
            case_data = r.json().get("data", {})
            created_ids.append({
                "id": case_data.get("id"),
                "title": case["title"],
                "layer": case["layer"],
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            })
        except Exception as e:
            failed.append({"title": case["title"], "error": str(e)})

    # Save created IDs for rollback
    ids_path = cdir / "generated" / "dd_case_ids.json"
    ids_path.write_text(json.dumps(created_ids, indent=2))

    lines = [
        f"✅ DD Cases created: {len(created_ids)}/{total}",
        f"   Created IDs saved to: {ids_path}",
        f"   Failed: {len(failed)}",
    ]

    if failed:
        lines.append("\nFailed cases:")
        for f in failed[:5]:
            lines.append(f"  • {f['title'][:60]}: {f['error']}")

    return "\n".join(lines)
