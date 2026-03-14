"""
Datadog API client for CI/CD onboarding.

Key endpoints:
  - CI Pipelines aggregation  → discover which orgs have data flowing
  - DORA API                  → validate deployment/failure events
  - Monitors CRUD             → create pipeline failure monitors
"""

import asyncio
import json
from datetime import datetime, timezone, timedelta
from typing import Optional

import httpx


class DDApiError(Exception):
    pass


class DatadogClient:
    def __init__(self, api_key: str, app_key: str = "", site: str = "datadoghq.com"):
        self.api_key = api_key
        self.app_key = app_key
        self.base_url = f"https://api.{site}"
        self._headers = {
            "DD-API-KEY": api_key,
            "DD-APPLICATION-KEY": app_key,
            "Content-Type": "application/json",
        }

    # ------------------------------------------------------------------
    # CI Pipelines
    # ------------------------------------------------------------------

    async def get_active_orgs(self, lookback_hours: int = 168) -> list[dict]:
        """Discover active CI orgs by paginating the pipeline events search endpoint.

        Uses GET /api/v2/ci/pipelines/events filtered to pipeline-level GitHub events
        and aggregates by repository URL to extract GitHub org names.

        Returns list of {org, repo_count, event_count, repos} dicts.
        """
        now = datetime.now(timezone.utc)
        start = now - timedelta(hours=lookback_hours)
        from_ts = start.strftime("%Y-%m-%dT%H:%M:%SZ")
        to_ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")

        orgs: dict[str, dict] = {}
        cursor: Optional[str] = None
        page_size = 1000
        max_pages = 10  # cap at 10k events

        async with httpx.AsyncClient(timeout=30) as client:
            for _ in range(max_pages):
                params: dict = {
                    "filter[query]": "ci_level:pipeline @ci.provider.name:github",
                    "filter[from]": from_ts,
                    "filter[to]": to_ts,
                    "page[limit]": page_size,
                }
                if cursor:
                    params["page[cursor]"] = cursor

                resp = await client.get(
                    f"{self.base_url}/api/v2/ci/pipelines/events",
                    headers=self._headers,
                    params=params,
                )
                if resp.status_code != 200:
                    raise DDApiError(f"CI pipelines search failed: {resp.status_code} {resp.text}")

                data = resp.json()
                events = data.get("data", [])

                for event in events:
                    attrs = event.get("attributes", {}).get("attributes", {})
                    repo_url = (
                        attrs.get("git", {}).get("repository_url", "")
                        or attrs.get("git", {}).get("repository", {}).get("url", "")
                        or attrs.get("@git.repository_url", "")
                    )
                    if not repo_url or "github.com" not in repo_url:
                        continue
                    parts = repo_url.rstrip("/").replace(".git", "").split("/")
                    if len(parts) < 2:
                        continue
                    org = parts[-2]
                    repo = parts[-1]
                    if org not in orgs:
                        orgs[org] = {"org": org, "repos": set(), "event_count": 0}
                    orgs[org]["repos"].add(repo)
                    orgs[org]["event_count"] += 1

                cursor = data.get("meta", {}).get("page", {}).get("after")
                if not cursor or len(events) < page_size:
                    break

        return [
            {
                "org": v["org"],
                "repo_count": len(v["repos"]),
                "event_count": v["event_count"],
                "repos": sorted(v["repos"]),
            }
            for v in orgs.values()
        ]

    async def get_pipeline_events_sample(
        self, org: str, limit: int = 10, lookback_hours: int = 24
    ) -> list[dict]:
        """Fetch a sample of pipeline events for a specific org to inspect tags."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(hours=lookback_hours)

        payload = {
            "data": {
                "attributes": {
                    "from": int(start.timestamp()) * 1000,
                    "to": int(now.timestamp()) * 1000,
                    "filter": {"query": f"@git.repository_url:*github.com/{org}/*"},
                    "page": {"limit": limit},
                    "sort": "-timestamp",
                },
                "type": "ci_app_pipeline_events_request",
            }
        }

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}/api/v2/ci/pipelines/events:search",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code != 200:
                return []
            return resp.json().get("data", [])

    # ------------------------------------------------------------------
    # DORA
    # ------------------------------------------------------------------

    async def send_dora_deployment(
        self,
        service: str,
        started_at: datetime,
        finished_at: datetime,
        env: str = "prod",
        repository_url: str = "",
        commit_sha: str = "",
        version: str = "",
    ) -> dict:
        """POST a deployment event to DD DORA API (max 18h old)."""
        payload = {
            "data": {
                "attributes": {
                    "service": service,
                    "started_at": int(started_at.timestamp()),
                    "finished_at": int(finished_at.timestamp()),
                    "env": env,
                }
            }
        }
        if repository_url:
            payload["data"]["attributes"]["git"] = {"repository_url": repository_url}
            if commit_sha:
                payload["data"]["attributes"]["git"]["sha"] = commit_sha
        if version:
            payload["data"]["attributes"]["version"] = version

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{self.base_url}/api/v2/dora/deployment",
                headers=self._headers,
                json=payload,
            )
            return {"status_code": resp.status_code, "body": resp.json() if resp.content else {}}

    async def get_dora_events(
        self, service: str, lookback_hours: int = 24, event_type: str = "deployment"
    ) -> list[dict]:
        """Query DORA events to confirm they are flowing."""
        now = datetime.now(timezone.utc)
        start = now - timedelta(hours=lookback_hours)

        endpoint = f"{self.base_url}/api/v2/dora/{event_type}s"
        params = {
            "filter[from]": start.isoformat(),
            "filter[to]": now.isoformat(),
            "filter[service]": service,
            "page[limit]": 10,
        }

        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(endpoint, headers=self._headers, params=params)
            if resp.status_code != 200:
                return []
            return resp.json().get("data", [])

    # ------------------------------------------------------------------
    # Monitors
    # ------------------------------------------------------------------

    async def list_monitors(self, tags: list[str] | None = None, name_filter: str = "") -> list[dict]:
        params: dict = {"page_size": 200}
        if tags:
            params["monitor_tags"] = ",".join(tags)
        if name_filter:
            params["name"] = name_filter

        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.get(
                f"{self.base_url}/api/v1/monitor",
                headers=self._headers,
                params=params,
            )
            if resp.status_code != 200:
                raise DDApiError(f"list_monitors failed: {resp.status_code}")
            return resp.json()

    async def create_monitor(self, payload: dict) -> dict:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}/api/v1/monitor",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code not in (200, 201):
                raise DDApiError(f"create_monitor failed: {resp.status_code} {resp.text}")
            return resp.json()

    async def validate_api_connectivity(self) -> bool:
        """Quick connectivity test — validate DD site + credentials."""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.get(
                    f"{self.base_url}/api/v1/validate",
                    headers=self._headers,
                )
                return resp.status_code == 200
        except Exception:
            return False

    async def create_notebook(
        self, name: str, cells: list[dict], live_span: str = "1w"
    ) -> dict:
        """Create a Datadog Notebook via the Notebooks API v1.

        Args:
            name: Notebook title shown in the DD UI.
            cells: List of notebook_cells dicts built by hygiene.py cell factories.
            live_span: Default time window for the notebook.

        Returns:
            Full API response. Raises DDApiError on non-2xx.
        """
        payload = {
            "data": {
                "type": "notebooks",
                "attributes": {
                    "name": name,
                    "time": {"live_span": live_span},
                    "status": "published",
                    "cells": cells,
                },
            }
        }
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{self.base_url}/api/v1/notebooks",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code not in (200, 201):
                raise DDApiError(
                    f"create_notebook failed: {resp.status_code} {resp.text[:500]}"
                )
            return resp.json()
