# Autonomous DevOps Incident Response Agent

An academic team project that demonstrates how an incident response system can detect application failures, investigate evidence, propose a recovery action, and verify the outcome.

The project uses a small FastAPI demo shop to generate realistic HTTP traffic and reproduce checkout errors or slow responses. Prometheus collects the shop’s metrics. The Monitoring Agent reads those metrics and can open an incident when the HTTP server-error rate exceeds 5%.

> **Current status:** The demo shop, local Prometheus configuration, traffic and fault scripts, and Monitoring Agent are implemented. The hosted Render deployment and the integrated five-agent workflow are pending.

## Contents

- [The problem](#the-problem)
- [Project status](#project-status)
- [How the system works](#how-the-system-works)
- [Team responsibilities](#team-responsibilities)
- [Technology stack](#technology-stack)
- [Repository structure](#repository-structure)
- [Quick start](#quick-start)
- [Local demo walkthrough](#local-demo-walkthrough)
- [Monitoring behavior](#monitoring-behavior)
- [Incident state](#incident-state)
- [Render deployment](#render-deployment)
- [Configuration](#configuration)
- [Testing and troubleshooting](#testing-and-troubleshooting)
- [Contributing](#contributing)
- [Roadmap](#roadmap)
- [License](#license)

## The problem

When an application starts failing, an engineer usually checks several sources before taking action. Metrics show **what changed**. Logs show **what failed**. Deployment history and source-code changes help explain **why it failed**. After a restart or rollback, the engineer still needs to check whether the service recovered.

This project models that process as a workflow with a shared incident record. Each agent has a specific responsibility, and the planned recovery stage includes human approval for operations that require it.

## Project status

| Component | Status | What it does |
|---|---|---|
| Demo shop | Implemented | Serves products and simulated checkouts, exposes metrics, and supports normal, error, and slow modes. |
| Prometheus | Implemented for local use | Scrapes the shop and evaluates error-rate and latency alerts. |
| Traffic and fault scripts | Implemented | Generate repeatable requests and start the shop in a selected fault mode. |
| Monitoring Agent | Implemented as a single check | Reads the current error rate and returns an incident update when it exceeds the threshold. |
| GitHub and Render integrations | Implemented | Supply recent commits, changed files, logs, deployments, and Render rollback/restart operations. |
| Log Analysis Agent | Implemented as an evidence collector | Combines Render logs, deployment history, and GitHub changes into the shared incident state. |
| Recovery Agent | Implemented with approval gate | Proposes `rollback`, `restart`, or `none`, pauses for human approval, and applies approved Render actions. |
| Root Cause and Verification agents | Implemented / Planned | Root Cause diagnoses incidents; Verification and Docker counterfactual testing (P3) are planned. |
| LangGraph orchestration, incident API, and persistence | Planned | Connect the agents, expose workflow operations, and store incident records. |
| Streamlit dashboard and incident reports | Planned | Show incident status and recovery outcomes. |
| Hosted demo shop | Pending | Deploy the shop on Render and verify that Prometheus can scrape the hosted endpoint. |

## How the system works

### Local demo available today

```mermaid
flowchart LR
    T[Traffic generator] -->|GET products and POST checkout| D[FastAPI demo shop]
    F[Fault script] -->|Selects FAULT_MODE| D
    P[Prometheus] -->|Scrapes metrics every 15 seconds| D
    M[Monitoring Agent] -->|Queries HTTP 5xx rate| P
    M -->|Returns incident fields above 5 percent| I[Incident state update]
```

### Planned incident lifecycle

1. **Detect.** The Monitoring Agent identifies an elevated error rate and creates an incident with the observed metric.
2. **Investigate.** The Log Analysis Agent collects logs, deployment metadata, and relevant GitHub changes, then summarizes the evidence.
3. **Diagnose.** The Root Cause Agent correlates the evidence and identifies the most likely cause.
4. **Recover.** The Recovery Agent proposes an operation such as a rollback or restart, requests approval where required, and records the result.
5. **Verify.** The Verification Agent checks whether the original problem is still present and records the outcome for the incident report.

The current Monitoring Agent runs one check per invocation. Continuous agent execution, automatic handoff, and recovery operations depend on the planned workflow integration.

## Team responsibilities

| Owner | Stage | Responsibilities |
|---|---|---|
| **Asadullah** | Monitoring | Demo shop, Prometheus metrics and alerts, traffic and fault scripts, and incident detection |
| **Ahmad** | Log Analysis | GitHub commits and changed files, Render logs and deployments, and error summaries |
| **Waleed Imran** | Root Cause | Diagnosis, shared incident state, LangGraph workflow, FastAPI workflow endpoints, and MongoDB |
| **Ali Hamza** | Recovery | Render restart and rollback, human approval, and Docker-based recovery testing |
| **Ahsan Imran** | Verification | Post-recovery checks, Streamlit dashboard, and incident reporting |

## Technology stack

| Technology | Use |
|---|---|
| Python 3.11 | Project runtime and GitHub Actions test environment |
| FastAPI and Uvicorn | Demo shop API and local application server |
| Prometheus and `prometheus-client` | Metric instrumentation, scraping, and alert rules |
| HTTPX | Calls the Prometheus HTTP query API |
| Docker Compose | Runs Prometheus locally |
| Ruff, pytest, and GitHub Actions | Linting, automated tests, and CI |
| LangGraph, MongoDB, and Streamlit | Planned workflow orchestration, persistence, and dashboard |
| Render and GitHub | Planned hosted demo, operational evidence, and repository history |

## Repository structure

```text
incident-response-agent/
├── .github/                          # CI, PR template, and code ownership
├── agent_system/
│   ├── adapters/                    # Platform adapter contract and Render integration
│   ├── agents/
│   │   ├── monitoring.py            # Implemented error-rate decision
│   │   ├── log_analysis.py          # Implemented evidence collector
│   │   ├── root_cause.py            # Implemented root cause diagnosis
│   │   ├── recovery.py              # Implemented approval-gated recovery
│   │   └── verification.py          # Planned agent
│   ├── api/                         # Workflow API scaffold
│   ├── db/                          # Persistence scaffold
│   ├── graph/
│   │   └── state.py                 # Shared IncidentState contract
│   └── integrations/
│       ├── github_client.py         # GitHub commits and changed files
│       └── prometheus_client.py     # Prometheus error-rate query
├── demo_app/
│   ├── main.py                      # Demo shop, fault modes, and metrics
│   └── requirements.txt             # Dependencies for deploying the shop
├── prometheus/
│   ├── prometheus.yml               # Scrape target and intervals
│   └── alert_rules.yml              # Error-rate and latency alerts
├── scripts/
│   ├── generate_traffic.py          # Generates product and checkout requests
│   └── run_demo_fault.sh            # Starts the local shop in a selected mode
├── tests/                           # Demo shop, Monitoring Agent, and smoke tests
├── dashboard/                       # Streamlit dashboard scaffold
├── docs/                            # Documentation directory
├── eval/                            # Evaluation scaffold
├── .env.example                     # Environment variable template
├── docker-compose.yml               # Local Prometheus container
├── requirements.txt                 # Project dependencies
└── LICENSE                           # MIT license
```

## Quick start

### Prerequisites

- Git and Python **3.11**
- Docker Desktop with Docker Compose v2
- A terminal in the repository root. On Windows, use Git Bash for the `.sh` script or PowerShell for the commands marked PowerShell.

The local demo uses port **8000** for the shop and port **9090** for Prometheus.

### 1. Clone and install

```bash
git clone https://github.com/devops-incident-agent/incident-response-agent.git
cd incident-response-agent
python -m venv .venv
```

Activate the environment using the command for your terminal:

| Terminal | Command |
|---|---|
| Windows Git Bash | `source .venv/Scripts/activate` |
| Windows PowerShell | `.\.venv\Scripts\Activate.ps1` |
| macOS or Linux | `source .venv/bin/activate` |

Install the project dependencies:

```bash
python -m pip install -r requirements.txt
```

Local monitoring works with the default Prometheus URL and requires no API keys.

### 2. Start the demo shop

In **Terminal 1**, start Uvicorn and leave it running. From PowerShell:

```powershell
$env:FAULT_MODE = 'none'
python -m uvicorn demo_app.main:app --host 0.0.0.0 --port 8000
```

From Git Bash, macOS, or Linux:

```bash
FAULT_MODE=none python -m uvicorn demo_app.main:app --host 0.0.0.0 --port 8000
```

The local Prometheus container reaches the app through `host.docker.internal`. The commands above listen on `0.0.0.0` so Docker Desktop can reach the app. The fault script uses `127.0.0.1` for standalone traffic tests.

| Endpoint | Purpose |
|---|---|
| [`GET /health`](http://127.0.0.1:8000/health) | Returns the shop status and current fault mode |
| [`GET /products`](http://127.0.0.1:8000/products) | Returns the demo product catalog |
| `GET /products/{product_id}` | Returns an individual product when found |
| `POST /checkout` | Accepts an order such as `{"items":[1]}` and simulates checkout |
| [`GET /metrics/`](http://127.0.0.1:8000/metrics/) | Exposes Prometheus metrics |
| [`GET /docs`](http://127.0.0.1:8000/docs) | Opens FastAPI’s interactive API documentation |

### 3. Start Prometheus

In **Terminal 2**, with the Docker engine running:

```bash
docker compose up -d
docker compose ps
```

Open [Prometheus Targets](http://localhost:9090/targets) and check for `demo_app (1/1 up)`. That means the latest request to the shop’s metrics endpoint succeeded.

The checked-in configuration uses `host.docker.internal`, which Docker Desktop supplies. On native Linux Docker Engine, you may need to add the following under `services.prometheus` in your local Compose configuration:

```yaml
extra_hosts:
  - "host.docker.internal:host-gateway"
```

## Local demo walkthrough

### 1. Establish a healthy baseline

Keep the shop running with `FAULT_MODE=none`. In a separate terminal with the virtual environment active:

```bash
python scripts/generate_traffic.py --rounds 35 --delay 1
python -c "from agent_system.integrations.prometheus_client import get_error_rate; print(get_error_rate())"
python -c "from agent_system.agents.monitoring import monitor; print(monitor({}))"
```

Each round sends one `GET /products` and one `POST /checkout`. A completed 35-round run sends 70 requests. Prometheus separately collects the shop’s counters every 15 seconds.

With enough Prometheus samples, the expected healthy result is `0.0` for the error rate and `{}` from the agent. If the query returns `None`, keep generating traffic across additional scrapes and retry.

### 2. Simulate checkout failures

Stop Uvicorn with `Ctrl+C`. Restart it using the same start command from the quick start, with `FAULT_MODE=errors`. Run the same traffic and monitoring commands again.

Product requests should keep returning HTTP `200`, while some checkout requests return HTTP `500`. When the measured error rate exceeds `0.05`, `monitor({})` returns an incident update with `severity: high` and `status: open`.

Run the query while traffic is still recent. The error rate uses a rolling one-minute window.

### 3. Simulate slow responses

Restart the shop with `FAULT_MODE=slow` and run:

```bash
python scripts/generate_traffic.py --rounds 5
```

Product and checkout requests should take about two seconds longer. The PR5 Monitoring Agent’s incident decision uses the HTTP 5xx rate. Prometheus evaluates latency through the separate `HighLatency` rule. To see that rule reach **Firing**, keep slow traffic running across several scrapes and long enough for the condition to hold for one minute.

### 4. Restore normal operation

Restart the shop with `FAULT_MODE=none`, or stop it with `Ctrl+C` when you’re finished. To stop the local Prometheus container:

```bash
docker compose down
```

For standalone traffic testing in Git Bash, the convenience script accepts all three modes. Keep it running in one terminal while the traffic generator runs in another:

```bash
bash scripts/run_demo_fault.sh errors
```

## Monitoring behavior

Prometheus scrapes and evaluates rules every **15 seconds**.

| Signal | How it’s used |
|---|---|
| `http_requests_total` | Counts requests by method, path, and HTTP status |
| `http_request_duration_seconds_bucket` | Provides the histogram used to estimate p95 response time |
| `up{job="demo_app"}` | Shows whether the latest scrape succeeded |
| `HighErrorRate` | Prometheus alert for an HTTP 5xx share above 5% for one minute |
| `HighLatency` | Prometheus alert for estimated p95 latency above 1.5 seconds for one minute |

The Monitoring Agent queries the fraction of **all demo shop HTTP requests** that returned a 5xx response, using samples from the past minute. On each call, it opens an incident if the measured rate is above `0.05` and the supplied state has no incident marked `open` or `awaiting_approval`.

The agent’s one-minute **lookback window** controls which samples it uses. The Prometheus rules’ separate `for: 1m` setting controls how long a condition must stay true before the alert fires. A missing or non-finite rate results in no new incident. A failed request to the Prometheus API surfaces as an error.

Useful queries in [Prometheus Graph](http://localhost:9090/graph):

```promql
up{job="demo_app"}
```

```promql
http_requests_total{job="demo_app",path="/checkout"}
```

```promql
histogram_quantile(
  0.95,
  sum by (le) (rate(http_request_duration_seconds_bucket{job="demo_app"}[1m]))
)
```

## Incident state

[`IncidentState`](agent_system/graph/state.py) is the shared contract. The Monitoring Agent returns five fields when it detects an incident:

```json
{
  "incident_id": "d5d1650e-41d8-4fe9-a002-156e698bcffc",
  "severity": "high",
  "metrics": {
    "error_rate": 0.12
  },
  "detected_at": "2026-12-09T10:00:00+00:00",
  "status": "open"
}
```

In this example, `0.12` means 12% of measured requests returned a server error. `detected_at` is recorded in UTC. The shared contract also defines fields for logs, commits, root-cause evidence, approvals, recovery results, verification, and resolution timestamps. The local monitoring call returns the update in memory. MongoDB persistence is planned.

## Recovery behavior

The Recovery Agent (`agent_system/agents/recovery.py`) reads the Root Cause diagnosis from `IncidentState` and runs three explicit stages:

1. **Recommend (`propose_recovery`):** Maps `failure_type` (`bad_deployment`, `code_bug`, `resource_exhaustion`, `dependency_failure`, `configuration`, `unknown`), `confidence`, `suspect_commit`, and fallback `root_cause` text to `proposed_action` (`rollback`, `restart`, or `none`). Missing, inconclusive, or low-confidence (`< 0.5`) diagnoses safely resolve to `none` with no Render side effects.
2. **Approve (`approval_gate`):** Never defaults `approved` to `True`. When `proposed_action` is `rollback` or `restart` and `approved` is `None`, it pauses via LangGraph `interrupt()` until resumed with an explicit boolean (`Command(resume=True)` or `Command(resume=False)`), recording `approved_at` in UTC ISO-8601 format only when granted.
3. **Execute (`execute_recovery`):** Runs only when `is_action_approved(state)` is `True`. Calls `RenderAdapter.rollback(service_id, deploy_id)` (selecting the latest non-failed prior deploy unless explicitly provided) or `RenderAdapter.restart(service_id)` and records the outcome or error honestly in `action_result`.

> **Limitations:** Triggering a rollback through the Render API does not disable automatic deploys on Render; follow up with a code revert/fix if autodeploy is enabled. Docker-based counterfactual testing is scoped as a separate P3 milestone.

## Render deployment

The repository currently targets the local shop. When the hosted demo is ready, create a **Web Service** in [Render](https://dashboard.render.com/) using this repository.

| Render setting | Value |
|---|---|
| Branch | `main` |
| Runtime | Python |
| Root Directory | `demo_app` |
| Build Command | `pip install -r requirements.txt` |
| Start Command | `uvicorn main:app --host 0.0.0.0 --port $PORT` |
| Environment variable | `FAULT_MODE=none` |
| Health Check Path | `/health` |

Once the service is live, visit `/health`, `/products`, and `/metrics/` on the Render URL. For the hosted scrape check, set `scheme: https` in the `demo_app` job in `prometheus/prometheus.yml` and replace `host.docker.internal:8000` with the hostname Render provides. Keep `metrics_path: /metrics/`.

```bash
docker compose up -d --force-recreate prometheus
```

Confirm that [Prometheus Targets](http://localhost:9090/targets) shows the Render hostname and that the target is **UP**. At this stage, Render hosts the demo shop and Prometheus can continue running locally.

## Configuration

[`.env.example`](.env.example) lists the project’s environment variables. Keep API keys and tokens out of commits, PR descriptions, and screenshots.

| Variable | Purpose |
|---|---|
| `FAULT_MODE` | Demo shop behavior. Accepts `none`, `errors`, or `slow`. |
| `PROMETHEUS_URL` | Base URL read by the Monitoring Agent. Defaults to `http://localhost:9090`. |
| `RENDER_API_KEY`, `RENDER_SERVICE_ID`, `RENDER_OWNER_ID` | Render integration for logs, deployments, rollback, and restart. The owner ID can be omitted when the service lookup returns it. |
| `GITHUB_TOKEN`, `GITHUB_REPOSITORY` | Read-only GitHub integration. A token is optional for public repositories and recommended for higher rate limits. |
| `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_WEBHOOK_SECRET` | Alternative GitHub repository configuration and planned webhook handling |
| `MONGODB_URI`, `MONGODB_DB` | Planned incident storage |
| `OPENAI_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Planned model integration, tracing, and evaluation |

The current Prometheus client reads `PROMETHEUS_URL` from the process environment. To override it, set the variable in the terminal that runs the agent.

The GitHub and Render clients load `.env` automatically. Log analysis can be run after Monitoring creates an incident:

```python
from agent_system.agents.log_analysis import log_analysis

evidence = log_analysis({"incident_id": "incident-123"})
```

## Testing and troubleshooting

Run the same main code checks used by GitHub Actions:

```bash
ruff check .
python -m pytest -q
```

Run the Monitoring or Recovery unit tests independently (all mocked, no Docker, Prometheus, or live Render calls required):

```bash
python -m pytest -q tests/test_monitoring.py
python -m pytest -q tests/test_recovery.py tests/test_render.py
```

The monitoring tests use mocked error rates. You can run them without Docker or a live Prometheus server. To check the Bash script’s syntax on Windows, use **Git Bash**:

```bash
bash -n scripts/run_demo_fault.sh
```

| Symptom | Check |
|---|---|
| Docker reports a missing engine pipe | Start Docker Desktop and check that `docker version` shows both Client and Server. |
| Traffic generator gets `WinError 10061` | Start Uvicorn and open `http://127.0.0.1:8000/health`. |
| Prometheus target is `DOWN` | Read the target’s error message. Check `/metrics/`, the configured address, and whether the container can reach the app. |
| Error rate returns `None` | Generate traffic across multiple scrape intervals, then retry while the samples are recent. |
| Monitoring Agent returns `{}` during fault testing | Print the measured error rate. Also check whether the supplied state already has an active incident. |
| Log Analysis Agent reports missing configuration | Set `GITHUB_REPOSITORY`, `RENDER_API_KEY`, and `RENDER_SERVICE_ID` in `.env`; set `RENDER_OWNER_ID` when Render cannot return the service owner. |

## Contributing

1. Pull the latest `main` before starting a task.
2. Create a small branch for your issue, such as `feat/1-monitoring-agent`.
3. Run Ruff and pytest before pushing. For a change to the demo workflow, record the behavior you observed.
4. Open a PR against `main` and request a teammate’s review.
5. Use `Part of #<issue>` for partial work. Use `Closes #<issue>` when merging will complete the issue’s remaining checklist.

Avoid direct pushes to `main`. Coordinate changes to shared contracts such as `IncidentState` and `PlatformAdapter` with their owners.

## Roadmap

- Deploy the demo shop on Render and verify hosted metric collection.
- Connect the Monitoring Agent to the LangGraph workflow and verify the Log Analysis handoff.
- Fetch and correlate Render deployment evidence and GitHub changes.
- Implement approval-gated recovery and verify service health after recovery.
- Persist incidents in MongoDB and display outcomes in Streamlit.
- Add agent evaluations and Docker-based recovery testing.

## License

This project is available under the [MIT License](LICENSE).
