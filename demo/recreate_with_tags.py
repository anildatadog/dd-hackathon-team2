"""
Delete all cases for all demo projects and recreate with a rich tag taxonomy.

Tags applied to every case:
  app_name:<app>            - which application (payments, identity, checkout, planet_express)
  migration_type:<type>     - logs | apm | infra
  team:<team>               - payments | identity | checkout | planet_express
  stage:<stage>             - discover | design | build | validate
  case_kind:<kind>          - work | entry_check | exit_check

Gate relationship tags (entry/exit cases only):
  gate_to:<next_stage>      - on exit cases  (e.g. gate_to:design)
  gate_from:<prev_stage>    - on entry cases (e.g. gate_from:discover)

Usage:
    DD_API_KEY=<key> DD_APP_KEY=<key> python3 demo/recreate_with_tags.py [--dry-run] [--live]
"""

from __future__ import annotations
import json, os, sys, time
from pathlib import Path
import httpx

BASE_URL = "https://api.datadoghq.com"
HEADERS = {
    "DD-API-KEY": os.environ.get("DD_API_KEY", ""),
    "DD-APPLICATION-KEY": os.environ.get("DD_APP_KEY", ""),
    "Content-Type": "application/json",
}

SNAPSHOT_PATH = Path(__file__).parent / "case_snapshot.json"
IDS_PATH      = Path(__file__).parent / "demo_structure_ids.json"

STAGES = ["Discover", "Design", "Build", "Validate"]

# Project metadata
PROJECT_META = {
    "PAYLOG":  {"app": "payments",      "team": "payments",      "migration_type": "logs"},
    "PAYAPM":  {"app": "payments",      "team": "payments",      "migration_type": "apm"},
    "IDNLOG":  {"app": "identity",      "team": "identity",      "migration_type": "logs"},
    "CHKAPM":  {"app": "checkout",      "team": "checkout",      "migration_type": "apm"},
    "PEXINF":  {"app": "planet_express","team": "planet_express","migration_type": "infra"},
}

# Stage status spread per project (how far along each project is)
PROJECT_STAGE_STATUS = {
    "PAYLOG": {"Discover": "CLOSED",      "Design": "CLOSED",      "Build": "IN_PROGRESS", "Validate": "OPEN"},
    "PAYAPM": {"Discover": "CLOSED",      "Design": "IN_PROGRESS", "Build": "OPEN",         "Validate": "OPEN"},
    "IDNLOG": {"Discover": "IN_PROGRESS", "Design": "OPEN",        "Build": "OPEN",         "Validate": "OPEN"},
    "CHKAPM": {"Discover": "OPEN",        "Design": "OPEN",        "Build": "OPEN",         "Validate": "OPEN"},
    "PEXINF": {"Discover": "IN_PROGRESS", "Design": "OPEN",        "Build": "OPEN",         "Validate": "OPEN"},
}

STAGE_NEXT = {"Discover": "Design", "Design": "Build", "Build": "Validate"}
STAGE_PREV = {"Design": "Discover", "Build": "Design", "Validate": "Build"}


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _post(path: str, payload: dict):
    r = httpx.post(f"{BASE_URL}{path}", headers=HEADERS, json=payload, timeout=20)
    r.raise_for_status()
    return r.json()

def _delete(path: str):
    r = httpx.delete(f"{BASE_URL}{path}", headers=HEADERS, timeout=20)
    return r

def fetch_project_id(project_key: str) -> str | None:
    r = httpx.get(f"{BASE_URL}/api/v2/cases/projects", headers=HEADERS, timeout=20)
    for p in r.json().get("data", []):
        if p.get("attributes", {}).get("key") == project_key:
            return p["id"]
    return None

def transition_case(case_id: str, status: str) -> None:
    if status in ("IN_PROGRESS", "CLOSED"):
        _post(f"/api/v2/cases/{case_id}/status", {
            "data": {"type": "case", "attributes": {"status": status}}
        })


# ---------------------------------------------------------------------------
# Tag builder
# ---------------------------------------------------------------------------

def classify_case(title: str, existing_tags: list[str]) -> str:
    """Return case_kind based on title prefix or existing tag."""
    existing_kind = next((t.split(":", 1)[1] for t in existing_tags if t.startswith("case_kind:")), None)
    if existing_kind:
        return existing_kind
    if title.startswith("[ENTRY]"):
        return "entry_check"
    if title.startswith("[EXIT]"):
        return "exit_check"
    return "work"

def infer_stage(title: str, existing_tags: list[str]) -> str | None:
    """Return capitalised stage name from existing tags."""
    for t in existing_tags:
        if t.startswith("stage:"):
            return t.split(":", 1)[1].capitalize()
    # fallback: can't infer from title alone
    return None

def build_tags(project_key: str, stage: str, case_kind: str) -> list[str]:
    meta = PROJECT_META[project_key]
    tags = [
        f"app_name:{meta['app']}",
        f"migration_type:{meta['migration_type']}",
        f"team:{meta['team']}",
        f"stage:{stage.lower()}",
        f"case_kind:{case_kind}",
    ]
    if case_kind == "exit_check" and stage in STAGE_NEXT:
        tags.append(f"gate_to:{STAGE_NEXT[stage].lower()}")
    if case_kind == "entry_check" and stage in STAGE_PREV:
        tags.append(f"gate_from:{STAGE_PREV[stage].lower()}")
    return tags


# ---------------------------------------------------------------------------
# Stage inference for original 4 projects (no entry/exit, ordered by position)
# ---------------------------------------------------------------------------

def assign_stages_to_cases(cases: list[dict]) -> list[tuple[dict, str]]:
    """
    For projects without [ENTRY]/[EXIT] structure, assign stages by position.
    12 cases → 3 per stage in order Discover, Design, Build, Validate.
    """
    result = []
    cases_per_stage = len(cases) // len(STAGES)
    for i, c in enumerate(cases):
        stage = STAGES[min(i // cases_per_stage, len(STAGES) - 1)]
        result.append((c, stage))
    return result


# ---------------------------------------------------------------------------
# PEXINF stage inference (uses [ENTRY]/[EXIT] title prefixes)
# ---------------------------------------------------------------------------

PEXINF_STAGE_MAP = {
    # Discover
    1: "Discover", 2: "Discover", 3: "Discover", 4: "Discover", 5: "Discover", 6: "Discover",
    # Design
    7: "Design", 8: "Design", 9: "Design", 10: "Design", 11: "Design", 12: "Design",
    # Build
    13: "Build", 14: "Build", 15: "Build", 16: "Build", 17: "Build", 18: "Build", 19: "Build", 20: "Build",
    # Validate
    21: "Validate", 22: "Validate", 23: "Validate", 24: "Validate", 25: "Validate", 26: "Validate",
}


# ---------------------------------------------------------------------------
# Delete cases
# ---------------------------------------------------------------------------

def delete_cases_for_project(project_key: str, cases: list[dict]) -> None:
    print(f"  Deleting {len(cases)} cases for {project_key}...")
    ok = fail = 0
    for c in cases:
        r = _delete(f"/api/v2/cases/{c['id']}")
        if r.status_code in (200, 204, 404):
            ok += 1
        else:
            print(f"    ⚠️  {c['key']} delete failed: {r.status_code}")
            fail += 1
        time.sleep(0.1)
    print(f"    ✅ {ok} deleted, {fail} failed")


# ---------------------------------------------------------------------------
# Recreate cases
# ---------------------------------------------------------------------------

def get_type_id_for_stage(stage: str) -> str:
    ids = json.loads(IDS_PATH.read_text())
    for ct in ids.get("case_types", []):
        if ct["name"] == stage:
            return ct["id"]
    raise ValueError(f"No case type id found for stage {stage}")

def get_project_id(project_key: str) -> str:
    ids = json.loads(IDS_PATH.read_text())
    for p in ids.get("projects", []):
        if p["key"] == project_key:
            return p["id"]
    # fallback: fetch live
    pid = fetch_project_id(project_key)
    if not pid:
        raise ValueError(f"Project {project_key} not found")
    return pid

def create_case(project_id: str, type_id: str, title: str, description: str,
                tags: list[str]) -> str:
    data = _post("/api/v2/cases", {
        "data": {
            "type": "case",
            "attributes": {
                "title": title,
                "description": description,
                "priority": "NOT_DEFINED",
                "type_id": type_id,
                "tags": tags,
            },
            "relationships": {
                "project": {"data": {"id": project_id, "type": "project"}}
            },
        }
    })
    return data["data"]["id"]

def recreate_project(project_key: str, snapshot_cases: list[dict]) -> None:
    print(f"\n→ Recreating cases for {project_key}")
    project_id = get_project_id(project_key)
    stage_status = PROJECT_STAGE_STATUS[project_key]
    created = []

    if project_key == "PEXINF":
        for c in snapshot_cases:
            num = int(c["key"].split("-")[1])
            stage = PEXINF_STAGE_MAP.get(num, "Discover")
            kind = classify_case(c["title"], c["tags"])
            tags = build_tags(project_key, stage, kind)
            type_id = get_type_id_for_stage(stage)
            target_status = stage_status[stage]

            case_id = create_case(project_id, type_id, c["title"], c["description"], tags)
            created.append({"id": case_id, "stage": stage, "kind": kind})
            print(f"  ✅ [{stage:<10}] [{kind:<12}] {c['title'][:55]}")
            print(f"       tags: {tags}")

            if target_status != "OPEN":
                time.sleep(0.3)
                try:
                    transition_case(case_id, target_status)
                    print(f"       → {target_status}")
                except Exception as e:
                    print(f"       ⚠️  transition failed: {e}")
            time.sleep(0.3)

    else:
        # Original 4 projects: 12 cases, 3 per stage in order
        stage_assigned = assign_stages_to_cases(snapshot_cases)
        for c, stage in stage_assigned:
            kind = "work"
            tags = build_tags(project_key, stage, kind)
            type_id = get_type_id_for_stage(stage)
            target_status = stage_status[stage]

            case_id = create_case(project_id, type_id, c["title"], c["description"], tags)
            created.append({"id": case_id, "stage": stage, "kind": kind})
            print(f"  ✅ [{stage:<10}] {c['title'][:60]}")
            print(f"       tags: {tags}")

            if target_status != "OPEN":
                time.sleep(0.3)
                try:
                    transition_case(case_id, target_status)
                    print(f"       → {target_status}")
                except Exception as e:
                    print(f"       ⚠️  transition failed: {e}")
            time.sleep(0.3)

    print(f"  → {project_key}: {len(created)} cases created")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    if not HEADERS["DD-API-KEY"] or not HEADERS["DD-APPLICATION-KEY"]:
        print("❌ DD_API_KEY and DD_APP_KEY required")
        sys.exit(1)

    snapshot = json.loads(SNAPSHOT_PATH.read_text())

    if "--dry-run" in sys.argv:
        print("\n=== DRY RUN — Tags that will be applied ===\n")
        for project_key, cases in snapshot.items():
            print(f"\n{project_key}:")
            if project_key == "PEXINF":
                for c in cases:
                    num = int(c["key"].split("-")[1])
                    stage = PEXINF_STAGE_MAP.get(num, "Discover")
                    kind = classify_case(c["title"], c["tags"])
                    tags = build_tags(project_key, stage, kind)
                    print(f"  [{stage:<10}] [{kind:<12}] {c['title'][:50]}")
                    print(f"    → {tags}")
            else:
                for c, stage in assign_stages_to_cases(cases):
                    tags = build_tags(project_key, stage, "work")
                    print(f"  [{stage:<10}] {c['title'][:50]}")
                    print(f"    → {tags}")
        return

    if "--live" in sys.argv:
        print("\n=== PHASE 1: Delete all existing cases ===\n")
        for project_key, cases in snapshot.items():
            delete_cases_for_project(project_key, cases)
            time.sleep(0.5)

        print("\n=== PHASE 2: Recreate with enriched tags ===")
        for project_key, cases in snapshot.items():
            recreate_project(project_key, cases)

        print("\n✅ Done")
        return

    print("Usage: --dry-run to preview | --live to execute")

if __name__ == "__main__":
    main()
