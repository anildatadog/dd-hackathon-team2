"""
Link stage-gate cases: [EXIT] in stage N → [ENTRY] in stage N+1.

This creates an explicit dependency graph in the Datadog Case Management UI
so the progression Discover → Design → Build → Validate is enforced visually.

Usage:
    DD_API_KEY=<key> DD_APP_KEY=<key> python3 demo/link_stage_gates.py [--probe] [--live]

Flags:
    --probe   Test the case link API endpoint (no writes)
    --live    Apply all links
    (default) Dry run — print what would be linked
"""

from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import httpx

BASE_URL = "https://api.datadoghq.com"
HEADERS = {
    "DD-API-KEY": os.environ.get("DD_API_KEY", ""),
    "DD-APPLICATION-KEY": os.environ.get("DD_APP_KEY", ""),
    "Content-Type": "application/json",
}

STAGES = ["Discover", "Design", "Build", "Validate"]

# Projects with entry/exit gate cases
GATE_PROJECTS = ["PEXINF"]


# ---------------------------------------------------------------------------
# API helpers
# ---------------------------------------------------------------------------

def _get(path: str, params: dict = None) -> dict:
    r = httpx.get(f"{BASE_URL}{path}", headers=HEADERS, params=params, timeout=20)
    r.raise_for_status()
    return r.json()


def _post(path: str, payload: dict) -> dict:
    r = httpx.post(f"{BASE_URL}{path}", headers=HEADERS, json=payload, timeout=20)
    return r  # return raw — caller inspects status


def fetch_project_id(project_key: str) -> str | None:
    data = _get("/api/v2/cases/projects")
    for p in data.get("data", []):
        if p.get("attributes", {}).get("key") == project_key:
            return p["id"]
    return None


def fetch_cases_for_project(project_key: str) -> list[dict]:
    """Fetch all cases whose key starts with <project_key>-."""
    cases = []
    page = 1
    while True:
        r = httpx.get(f"{BASE_URL}/api/v2/cases", headers=HEADERS, params={
            "page[size]": "100",
            "page[number]": str(page),
        }, timeout=20)
        r.raise_for_status()
        data = r.json()
        batch = data.get("data", [])
        if not batch:
            break
        for c in batch:
            key = c.get("attributes", {}).get("key", "")
            if key.startswith(f"{project_key}-"):
                cases.append(c)
        if len(batch) < 100:
            break
        page += 1
    return cases


# ---------------------------------------------------------------------------
# Link API probe
# ---------------------------------------------------------------------------

def probe_link_api(from_id: str, to_id: str) -> None:
    """Try known relationship endpoint shapes to find what works."""
    print(f"\n=== Probing case link API ===")
    print(f"  from: {from_id}")
    print(f"  to:   {to_id}\n")

    candidates = [
        # shape 1: standard relationship
        (f"/api/v2/cases/{from_id}/relationships", {
            "data": [{"type": "case", "id": to_id}]
        }),
        # shape 2: typed relationship
        (f"/api/v2/cases/{from_id}/relationships", {
            "data": {"type": "case", "id": to_id, "meta": {"relation_type": "RELATES_TO"}}
        }),
        # shape 3: links endpoint
        (f"/api/v2/cases/{from_id}/links", {
            "data": {"type": "case_link", "attributes": {"related_case_id": to_id, "link_type": "BLOCKS"}}
        }),
        # shape 4: relates endpoint
        (f"/api/v2/cases/{from_id}/relates-to", {
            "data": [{"type": "case", "id": to_id}]
        }),
    ]

    for path, payload in candidates:
        r = _post(path, payload)
        print(f"  POST {path}")
        print(f"    status: {r.status_code}")
        if r.status_code not in (404, 405):
            try:
                print(f"    body:   {json.dumps(r.json(), indent=4)[:300]}")
            except Exception:
                print(f"    body:   {r.text[:200]}")
        print()


# ---------------------------------------------------------------------------
# Build gate map
# ---------------------------------------------------------------------------

def build_gate_map(cases: list[dict]) -> dict:
    """
    Returns:
        {
          "Discover": {"EXIT": [<case>,...], "ENTRY": [<case>,...], "WORK": [...]},
          ...
        }
    """
    gate_map = {s: {"EXIT": [], "ENTRY": [], "WORK": []} for s in STAGES}

    for c in cases:
        attrs = c.get("attributes", {})
        title = attrs.get("title", "")
        tags = attrs.get("tags", [])

        # Determine stage from tags
        stage = None
        for tag in tags:
            if tag.startswith("stage:"):
                stage = tag.split(":", 1)[1].capitalize()
                break
        if not stage or stage not in gate_map:
            continue

        # Classify by title prefix and case_kind tag
        kind_tag = next((t for t in tags if t.startswith("case_kind:")), "")
        kind = kind_tag.split(":", 1)[1] if kind_tag else ""

        if title.startswith("[EXIT]") or kind == "exit_check":
            gate_map[stage]["EXIT"].append(c)
        elif title.startswith("[ENTRY]") or kind == "entry_check":
            gate_map[stage]["ENTRY"].append(c)
        else:
            gate_map[stage]["WORK"].append(c)

    return gate_map


# ---------------------------------------------------------------------------
# Dry run
# ---------------------------------------------------------------------------

def dry_run(project_key: str) -> list[tuple]:
    print(f"\n=== DRY RUN — Stage gate links for {project_key} ===\n")
    cases = fetch_cases_for_project(project_key)
    print(f"  Found {len(cases)} cases\n")

    gate_map = build_gate_map(cases)

    pairs = []  # (from_case, to_case, label)

    for i, stage in enumerate(STAGES[:-1]):  # Discover, Design, Build
        next_stage = STAGES[i + 1]
        exit_cases = gate_map[stage]["EXIT"]
        entry_cases = gate_map[next_stage]["ENTRY"]

        if not exit_cases:
            print(f"  ⚠️  No [EXIT] cases found for {stage} — skipping gate")
            continue
        if not entry_cases:
            print(f"  ⚠️  No [ENTRY] cases found for {next_stage} — skipping gate")
            continue

        print(f"  Gate: {stage} → {next_stage}")
        for ex in exit_cases:
            for en in entry_cases:
                ex_title = ex["attributes"]["title"]
                en_title = en["attributes"]["title"]
                print(f"    [{ex['id'][:8]}] {ex_title}")
                print(f"      → [{en['id'][:8]}] {en_title}")
                pairs.append((ex, en, f"{stage}→{next_stage}"))
        print()

    print(f"  Total links to create: {len(pairs)}")
    return pairs


# ---------------------------------------------------------------------------
# Live run
# ---------------------------------------------------------------------------

def live_run(project_key: str, link_fn) -> None:
    pairs = dry_run(project_key)

    if not pairs:
        print("\n  Nothing to link.")
        return

    print(f"\n=== LIVE — Creating {len(pairs)} case links ===\n")
    ok = 0
    fail = 0
    for from_case, to_case, label in pairs:
        r = link_fn(from_case["id"], to_case["id"])
        if r.status_code in (200, 201, 204):
            print(f"  ✅ {label}: {from_case['attributes']['title'][:50]} → {to_case['attributes']['title'][:50]}")
            ok += 1
        else:
            print(f"  ❌ {label}: {r.status_code} — {r.text[:120]}")
            fail += 1

    print(f"\n  Done: {ok} ok, {fail} failed")


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    if not HEADERS["DD-API-KEY"] or not HEADERS["DD-APPLICATION-KEY"]:
        print("❌ DD_API_KEY and DD_APP_KEY required")
        sys.exit(1)

    if "--probe" in sys.argv:
        # Find two real cases to probe with
        cases = fetch_cases_for_project("PEXINF")
        if len(cases) < 2:
            print("❌ Need at least 2 PEXINF cases to probe")
            sys.exit(1)
        probe_link_api(cases[0]["id"], cases[1]["id"])

    elif "--live" in sys.argv:
        # We need to know the working link shape — run --probe first
        # For now, use the relationships endpoint (shape 1) and adjust if probe reveals different
        def link_fn(from_id: str, to_id: str):
            return _post(f"/api/v2/cases/{from_id}/relationships", {
                "data": [{"type": "case", "id": to_id}]
            })

        for key in GATE_PROJECTS:
            live_run(key, link_fn)

    else:
        for key in GATE_PROJECTS:
            dry_run(key)
