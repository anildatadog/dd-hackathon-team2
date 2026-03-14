# Hackathon Team 2 — Migration Project Management + Runbooks

**Q1-2026 Global IS Onsite Hackathon**

Team: David Markham (PM) · Ahil PonArul · Thomas Fong · Anilkumar Pappu · Amanda Ruzza · Julia Joy · Ricardo Martinez · Daniel Smagly · Pawan Salunke

## Deliverable

A Datadog-native framework for modelling end-to-end application migrations using Case Management, Notebooks, and Dashboards — no external tooling required.

## Structure

```
core/
  dd_api.py              # Datadog API client (cases, notebooks)

tools/
  case_management.py     # Bulk case creation from a backlog JSON

notebooks/
  notebook_builder.py    # Cell helpers + migration stage notebook generator
  create_notebook.py     # SPL visualisation notebook (reference)

demo/
  case_backlog.json      # 14 Team 2 hackathon cases (5 layers)
  case_ids.json          # Created case IDs on paptadog (HACK project)
```

## Migration Framework

### 3 Stages

| Stage | Entry | Exit |
|-------|-------|------|
| **Setup** | Intake form submitted, DD org provisioned | Agent running, API key issued, 1 service tagged |
| **Deployment** | Setup complete | Logs >100/min, monitors created, dashboard live |
| **Validation** | Deployment complete | SLOs met for 7 days, team sign-off on case |

### Project & Case Model

One **DD Case Management project per app** (`app_name` as key).  
Cases tagged with `stage:setup/deployment/validation` + `team:<team>` for cross-app KPI rollup.

### Correlation Tag

`app_name:<slug>` — shared across cases, monitors, notebooks, and the Adoption Center dashboard (Team 1).

## Live Demo (paptadog)

- **Project:** `HACK` — [app.datadoghq.com/cases](https://app.datadoghq.com/cases)
- **14 cases** live covering stage structure, case templates, notebooks, KPIs, demo prep

## Quick Start

```bash
pip install httpx anthropic

# Preview cases (dry run)
python3 -c "
from tools.case_management import create_dd_cases
print(create_dd_cases('hackathon-team2', dry_run=True))
"

# Create cases
python3 -c "
from tools.case_management import create_dd_cases
print(create_dd_cases('hackathon-team2', dry_run=False))
"
```

Set `DD_API_KEY` and `DD_APP_KEY` env vars, or add a `customers/hackathon-team2/config.json`.
