"""
Hackathon Team 2 — Demo Structure

Structure:
  Project   = one per team per migration type (e.g. "Payments — Logs Migration")
  Case Type = stage (Discover / Design / Build / Validate)
  Cases     = atomic tasks within that stage

Usage:
    DD_API_KEY=<key> DD_APP_KEY=<key> python3 demo/create_demo_structure.py
    DD_API_KEY=<key> DD_APP_KEY=<key> python3 demo/create_demo_structure.py --live
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import httpx

BASE_URL = "https://api.datadoghq.com"
CREATED_IDS_PATH = Path(__file__).parent / "demo_structure_ids.json"

HEADERS = {
    "DD-API-KEY": os.environ.get("DD_API_KEY", ""),
    "DD-APPLICATION-KEY": os.environ.get("DD_APP_KEY", ""),
    "Content-Type": "application/json",
}

# ---------------------------------------------------------------------------
# Stage-based case types
# ---------------------------------------------------------------------------

STAGE_TYPES = [
    {"name": "Discover", "description": "Inventory and scoping tasks before design begins"},
    {"name": "Design",   "description": "Architecture and planning tasks before build begins"},
    {"name": "Build",    "description": "Implementation and deployment tasks"},
    {"name": "Validate", "description": "Verification, sign-off, and SLO confirmation tasks"},
]

# ---------------------------------------------------------------------------
# Projects: one per team per migration type
# ---------------------------------------------------------------------------

PROJECTS = [
    {"name": "Payments — Logs Migration",  "key": "PAYLOG",  "app": "payments",  "type": "logs"},
    {"name": "Payments — APM Migration",   "key": "PAYAPM",  "app": "payments",  "type": "apm"},
    {"name": "Identity — Logs Migration",  "key": "IDNLOG",  "app": "identity",  "type": "logs"},
    {"name": "Checkout — APM Migration",   "key": "CHKAPM",  "app": "checkout",  "type": "apm"},
]

# ---------------------------------------------------------------------------
# Atomic cases per project-type combination
# (stage, title, description, target_status)
# ---------------------------------------------------------------------------

CASES = {
    "logs": {
        "Discover": [
            ("Inventory all log sources and emitting services",
             "List every service, host, and container emitting logs. Include log path, format, and owner team.\n\nDone: log source inventory sheet complete.",
             "CLOSED"),
            ("Estimate daily ingest volume (GB/day)",
             "Calculate current daily log volume from Splunk. Break down by source.\n\nDone: volume estimate confirmed with app team.",
             "CLOSED"),
            ("Identify log formats in use (JSON, syslog, plain text)",
             "Catalogue the format of each log source. Flag any non-standard formats needing custom parsers.\n\nDone: format inventory complete, parser gaps identified.",
             "CLOSED"),
        ],
        "Design": [
            ("Define pipeline processor chain",
             "Design the Datadog log pipeline: remapper, grok parser, category processor, status remapper.\n\nDone: pipeline design reviewed and approved.",
             "CLOSED"),
            ("Define index pattern and retention policy",
             "Agree on index naming pattern and retention tier (hot/warm). Estimate index cost.\n\nDone: index config documented, cost estimate signed off.",
             "CLOSED"),
            ("Define exclusion filters for noisy log sources",
             "Identify high-volume, low-value log lines to exclude. Define exclusion filter patterns.\n\nDone: exclusion filters documented, estimated % reduction confirmed.",
             "IN_PROGRESS"),
        ],
        "Build": [
            ("Create Datadog log pipeline with agreed processors",
             "Implement the pipeline in Datadog. Test against sample logs.\n\nDone: pipeline live, sample logs parsing correctly.",
             "OPEN"),
            ("Configure index rules and exclusion filters",
             "Set up indexes and exclusion filters per the design. Verify routing.\n\nDone: indexes and filters live, log routing confirmed.",
             "OPEN"),
            ("Create log-based monitors: error rate and volume drop",
             "Create monitors for error rate spike and ingestion volume drop. Link to runbook.\n\nDone: monitors in OK state for 1hr.",
             "OPEN"),
        ],
        "Validate": [
            ("Confirm >100 logs/min sustained for 24hrs",
             "Verify ingestion volume is stable. Check for gaps or drops.\n\nDone: volume chart green for 24hrs, no gaps.",
             "OPEN"),
            ("Validate pipeline parsing accuracy on live logs",
             "Spot-check parsed fields in Log Explorer. Confirm structured fields are correct.\n\nDone: parsing accuracy >95%, confirmed by app team.",
             "OPEN"),
            ("Team sign-off on log volume SLO",
             "Present SLO dashboard to app team lead. Collect written sign-off on case.\n\nDone: sign-off comment recorded on case.",
             "OPEN"),
        ],
    },
    "apm": {
        "Discover": [
            ("Map service dependencies and downstream calls",
             "Document all upstream callers and downstream dependencies of the service.\n\nDone: dependency map complete and reviewed.",
             "CLOSED"),
            ("Identify instrumentation method (auto vs manual tracing)",
             "Confirm language/runtime and assess auto-instrumentation coverage. Flag gaps needing manual spans.\n\nDone: instrumentation approach agreed.",
             "CLOSED"),
            ("Confirm service naming convention and environment tags",
             "Agree on service name slug, env tag values, and version tagging approach.\n\nDone: naming convention documented and shared with app team.",
             "CLOSED"),
        ],
        "Design": [
            ("Define APM SLO targets (latency p99, error rate)",
             "Agree baseline latency and error rate targets with app team lead.\n\nDone: SLO targets documented.",
             "IN_PROGRESS"),
            ("Plan agent deployment strategy (rolling vs blue-green)",
             "Select deployment approach. Confirm rollback plan.\n\nDone: deployment plan reviewed by app team.",
             "OPEN"),
            ("Define custom span tags for business context",
             "Identify business attributes to add as span tags (customer_id, order_type, etc).\n\nDone: custom tag list agreed.",
             "OPEN"),
        ],
        "Build": [
            ("Deploy Datadog agent with APM enabled",
             "Install agent with APM and appropriate language tracer. Confirm agent reporting.\n\nDone: agent visible in Infrastructure list.",
             "OPEN"),
            ("Instrument service and confirm traces in APM",
             "Apply auto or manual instrumentation. Verify traces appear in APM.\n\nDone: traces visible in Service Catalog.",
             "OPEN"),
            ("Create APM monitors: latency p99 and error rate",
             "Create monitors for p99 latency breach and error rate spike. Link to runbook.\n\nDone: monitors created and in OK state.",
             "OPEN"),
        ],
        "Validate": [
            ("Confirm end-to-end trace coverage across service entry points",
             "Verify all entry points are traced. Check for missing spans.\n\nDone: trace coverage confirmed by app team.",
             "OPEN"),
            ("Validate p99 latency baseline over 7 days",
             "Confirm p99 latency is stable and within SLO target for 7 days.\n\nDone: latency chart reviewed, baseline set.",
             "OPEN"),
            ("Team sign-off on APM SLO",
             "Present APM SLO dashboard to app team lead. Collect written sign-off.\n\nDone: sign-off comment recorded on case.",
             "OPEN"),
        ],
    },
}

# Status spread per project — how far along each project is
PROJECT_STAGE_STATUS = {
    "PAYLOG": {"Discover": "CLOSED",      "Design": "CLOSED",      "Build": "IN_PROGRESS", "Validate": "OPEN"},
    "PAYAPM": {"Discover": "CLOSED",      "Design": "IN_PROGRESS", "Build": "OPEN",        "Validate": "OPEN"},
    "IDNLOG": {"Discover": "IN_PROGRESS", "Design": "OPEN",        "Build": "OPEN",        "Validate": "OPEN"},
    "CHKAPM": {"Discover": "OPEN",        "Design": "OPEN",        "Build": "OPEN",        "Validate": "OPEN"},
}

# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _post(path: str, payload: dict) -> dict:
    r = httpx.post(f"{BASE_URL}{path}", headers=HEADERS, json=payload, timeout=20)
    r.raise_for_status()
    return r.json()


def create_case_type(name: str, description: str) -> str:
    data = _post("/api/v2/cases/types", {
        "data": {"type": "case_type", "attributes": {"name": name, "description": description}}
    })
    return data["data"]["id"]


def create_project(name: str, key: str) -> str:
    data = _post("/api/v2/cases/projects", {
        "data": {"type": "project", "attributes": {"name": name, "key": key}}
    })
    return data["data"]["id"]


def create_case(project_id: str, type_id: str, title: str, description: str,
                app: str, migration_type: str, stage: str) -> str:
    data = _post("/api/v2/cases", {
        "data": {
            "type": "case",
            "attributes": {
                "title": title,
                "description": description,
                "priority": "NOT_DEFINED",
                "type_id": type_id,
                "tags": [
                    f"app_name:{app}",
                    f"migration_type:{migration_type}",
                    f"stage:{stage.lower()}",
                ],
            },
            "relationships": {
                "project": {"data": {"id": project_id, "type": "project"}}
            },
        }
    })
    return data["data"]["id"]


def transition_case(case_id: str, status: str) -> None:
    if status in ("IN_PROGRESS", "CLOSED"):
        _post(f"/api/v2/cases/{case_id}/status", {
            "data": {"type": "case", "attributes": {"status": status}}
        })


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------

def dry_run() -> None:
    total_cases = sum(
        len(tasks)
        for proj in PROJECTS
        for tasks in CASES[proj["type"]].values()
    )
    print(f"\n⚠️  DRY RUN — {len(STAGE_TYPES)} case types, {len(PROJECTS)} projects, {total_cases} cases")
    print(f"   Run with --live to execute\n")

    print("Case types (stages):")
    for st in STAGE_TYPES:
        print(f"  {st['name']}")
    print()

    for proj in PROJECTS:
        stage_status = PROJECT_STAGE_STATUS[proj["key"]]
        print(f"  Project: {proj['name']} (key: {proj['key']})")
        for stage, tasks in CASES[proj["type"]].items():
            status = stage_status[stage]
            for title, _, _ in tasks:
                print(f"    [{stage:<10}] [{status:<12}] {title}")
        print()


# ---------------------------------------------------------------------------
# Live run
# ---------------------------------------------------------------------------

def live_run() -> None:
    if not HEADERS["DD-API-KEY"] or not HEADERS["DD-APPLICATION-KEY"]:
        print("❌ DD_API_KEY and DD_APP_KEY environment variables required")
        sys.exit(1)

    created = {"case_types": [], "projects": [], "cases": []}

    # 1. Create stage-based case types
    print("→ Creating stage case types...")
    type_ids = {}
    for st in STAGE_TYPES:
        type_id = create_case_type(st["name"], st["description"])
        type_ids[st["name"]] = type_id
        created["case_types"].append({"id": type_id, "name": st["name"]})
        print(f"  ✅ {st['name']} ({type_id})")
        time.sleep(0.2)

    # 2. Create projects and cases
    for proj in PROJECTS:
        print(f"\n→ Creating project: {proj['name']} ({proj['key']})")
        try:
            project_id = create_project(proj["name"], proj["key"])
            created["projects"].append({"id": project_id, "name": proj["name"], "key": proj["key"]})
            print(f"  ✅ Project ID: {project_id}")
        except httpx.HTTPStatusError as e:
            print(f"  ❌ Failed: {e.response.status_code} {e.response.text[:200]}")
            continue

        stage_status = PROJECT_STAGE_STATUS[proj["key"]]

        for stage, tasks in CASES[proj["type"]].items():
            target_status = stage_status[stage]
            type_id = type_ids[stage]

            for title, desc, _ in tasks:
                try:
                    case_id = create_case(
                        project_id=project_id,
                        type_id=type_id,
                        title=title,
                        description=desc,
                        app=proj["app"],
                        migration_type=proj["type"],
                        stage=stage,
                    )
                    created["cases"].append({
                        "id": case_id,
                        "project_key": proj["key"],
                        "stage": stage,
                        "status": target_status,
                        "title": title,
                    })
                    print(f"  ✅ [{stage:<10}] {title[:60]}")

                    if target_status != "OPEN":
                        time.sleep(0.3)
                        try:
                            transition_case(case_id, target_status)
                            print(f"             → {target_status}")
                        except Exception as te:
                            print(f"             ⚠️  transition failed: {te}")

                    time.sleep(0.3)

                except httpx.HTTPStatusError as e:
                    print(f"  ❌ Case failed: {e.response.status_code} {e.response.text[:200]}")

    CREATED_IDS_PATH.write_text(json.dumps(created, indent=2))
    print(f"\n✅ Done — {len(created['projects'])} projects, {len(created['cases'])} cases")
    print(f"   IDs saved to: {CREATED_IDS_PATH}")
    print(f"   View: https://app.datadoghq.com/cases")


if __name__ == "__main__":
    if "--live" in sys.argv:
        live_run()
    else:
        dry_run()
