# Autonomous DevOps Incident Response Agent

An academic team project that demonstrates how an incident response system can detect application failures, investigate evidence, propose a recovery action, and verify the outcome.

The project uses a small FastAPI demo shop to generate realistic HTTP traffic and reproduce checkout errors or slow responses. Prometheus collects the shop’s metrics. The Monitoring Agent reads those metrics and can open an incident when the HTTP server-error rate exceeds 5%.

> **Current status:** All five agent modules are on `main`. The demo shop is hosted on Azure App Service, and the checked-in Prometheus configuration scrapes it over HTTPS. Streamlit reads real incident records through the local API. MongoDB persists those records, and the workflow runs live monitoring, investigation, and verification.

## Run the live workflow

Start the services and run the API and dashboard in separate terminals from the repository root. Each Python terminal should use the same activated virtual environment.

```bash
python -m pip install -r requirements.txt
docker compose up -d prometheus mongodb
python -m uvicorn agent_system.api.main:app --host 127.0.0.1 --port 8765
```

In another terminal:

```bash
python -m streamlit run dashboard/app.py --server.address 127.0.0.1
```

Open [Streamlit](http://127.0.0.1:8501) and [Prometheus Targets](http://127.0.0.1:9090/targets). Streamlit starts with an empty list on a fresh database. The API polls the one healthy `demo_app` target every 15 seconds between checks, saves a real incident when the measured error rate exceeds 5%, and runs evidence collection and diagnosis. Click **Refresh data** to see persisted updates. MongoDB keeps incidents in the Compose volume across service restarts.

For a reproducible local run, follow [Local fault demo](#local-fault-demo). Keep the API running, generate traffic in `errors` mode, and refresh Streamlit. Restart the shop with `FAULT_MODE=none` and continue generating healthy traffic across several scrapes. The Verification Agent resolves the active incident once Prometheus reports an acceptable error rate. To collect actual local logs, start Uvicorn through `2>&1 | tee /tmp/incident-demo.log` in Bash and set `INCIDENT_LOG_FILE=/tmp/incident-demo.log` for the API process. On Windows, use a path both Git Bash and Python can resolve.

Create a local `.env` from `.env.example` for provider configuration. Set `GITHUB_REPOSITORY` for commit evidence and `GROQ_API_KEY` for live diagnosis. The default provider mode is `manual`. For the Azure demo, apply recovery in Azure, then keep traffic running so verification can measure the outcome. Azure log retrieval and recovery operations are still pending. A Render test service can use approval-gated recovery by setting `INCIDENT_PROVIDER=render` and its Render credentials. Its public hostname must match the Prometheus target. Use one API worker and keep the API, dashboard, and development MongoDB on loopback. Add operator authentication and secure database access before hosting these services.

## Contents

- [Run the live workflow](#run-the-live-workflow)
- [The problem](#the-problem)
- [Project status](#project-status)
- [How the system works](#how-the-system-works)
- [Team responsibilities](#team-responsibilities)
- [Technology stack](#technology-stack)
- [Repository structure](#repository-structure)
- [Quick start](#quick-start)
- [Local fault demo](#local-fault-demo)
- [Streamlit dashboard](#streamlit-dashboard)
- [Monitoring behavior](#monitoring-behavior)
- [Incident state](#incident-state)
- [Azure deployment and provider integrations](#azure-deployment-and-provider-integrations)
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
| Root Cause Agent | Implemented | Uses Groq to diagnose incidents from logs, commits, and deployment evidence. |
| Verification Agent | Implemented | Rechecks Prometheus after recovery and returns a resolved or failed status. |
| LangGraph orchestration, incident API, and persistence | Implemented for local use | Runs investigation stages and stores incidents and approval state. |
| Streamlit dashboard | Available with live incidents | Lists incidents and displays diagnosis, approval status, recovery results, verification, and time to resolve. |
| Hosted demo shop | Deployed on Azure | Exposes the public endpoints used by the default Prometheus configuration. |

## How the system works

### Monitoring path available today

```mermaid
flowchart LR
    T[Traffic generator] -->|GET products and POST checkout| D[FastAPI demo shop]
    F[Fault script] -->|Selects FAULT_MODE| D
    P[Prometheus] -->|Scrapes metrics every 15 seconds| D
    M[Monitoring Agent] -->|Queries HTTP 5xx rate| P
    M -->|Returns incident fields above 5 percent| I[Incident state update]
```

### Incident lifecycle and integration status

1. **Detect.** The Monitoring Agent identifies an elevated error rate and creates an incident with the observed metric.
2. **Investigate.** The Log Analysis Agent collects logs, deployment metadata, and relevant GitHub changes, then summarizes the evidence.
3. **Diagnose.** The Root Cause Agent correlates the evidence and identifies the most likely cause.
4. **Recover.** The Recovery Agent proposes an operation such as a rollback or restart, requests approval where required, and records the result.
5. **Verify.** The Verification Agent checks whether the original problem is still present and records the outcome for the incident report.

The current Monitoring Agent runs one check per invocation. The API schedules checks and coordinates agent execution. The existing recovery adapter operates on Render services.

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
| LangGraph | Investigation orchestration and recovery approval support |
| MongoDB | Incident persistence |
| Streamlit | Dashboard with live incident records |
| LangChain and Groq | Structured root-cause diagnosis |
| Azure App Service | Hosts the demo shop |
| Render and GitHub | Render logs, deployments, and recovery operations, plus GitHub commit evidence |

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
│   │   └── verification.py          # Post-recovery metric checks
│   ├── api/                         # Live incident and approval endpoints
│   ├── db/                          # MongoDB incident storage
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
├── tests/                           # Agent, integration, dashboard, and demo shop tests
├── dashboard/                       # Streamlit dashboard and live incident client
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

### 2. Run the Azure monitoring demo

Start Docker Desktop or Docker Engine, then run:

```bash
docker compose up -d
docker compose ps
```

Open [Prometheus Targets](http://localhost:9090/targets). The `demo_app` endpoint should show the Azure hostname over HTTPS and a state of **UP**. The [hosted health endpoint](https://incident-demo-shop-asad-b5guhxb6fbc6ftc3.centralindia-01.azurewebsites.net/health) should return `status: ok` and `fault_mode: none`.

Open the [hosted product catalog](https://incident-demo-shop-asad-b5guhxb6fbc6ftc3.centralindia-01.azurewebsites.net/products) a few times across two or three 15-second scrape intervals. While that traffic is recent, run this one-time monitoring check:

```bash
python -c "from agent_system.agents.monitoring import monitor; print(monitor({}))"
```

Healthy traffic should produce `{}`. This also happens if Prometheus has insufficient data. To distinguish the two, print the rate directly:

```bash
python -c "from agent_system.integrations.prometheus_client import get_error_rate; print(get_error_rate())"
```

Expect `0.0` with healthy traffic and enough samples. If the rate is `None`, generate traffic across more scrape intervals and retry.

## Local fault demo

Run faults on your laptop to keep the shared Azure shop healthy. In [`prometheus/prometheus.yml`](prometheus/prometheus.yml), temporarily set the `demo_app` job to `scheme: http` and target `host.docker.internal:8000`. Keep `metrics_path: /metrics/`. On native Linux Docker Engine, add an `extra_hosts` entry for `host.docker.internal:host-gateway` under the `prometheus` service if the hostname does not resolve.

Start Uvicorn in a separate terminal using Git Bash, macOS, or Linux:

```bash
FAULT_MODE=none python -m uvicorn demo_app.main:app --host 0.0.0.0 --port 8000
```

In PowerShell:

```powershell
$env:FAULT_MODE = 'none'
python -m uvicorn demo_app.main:app --host 0.0.0.0 --port 8000
```

Apply the local scrape configuration and check that the local target is **UP**.

```bash
docker compose up -d --force-recreate prometheus
```

| Endpoint | Purpose |
|---|---|
| `GET /health` | Returns the current fault mode |
| `GET /products` | Returns the demo catalog |
| `GET /products/{product_id}` | Returns one product |
| `POST /checkout` | Simulates an order such as `{"items":[1]}` |
| `GET /metrics/` | Exposes the Prometheus metrics |
| `GET /docs` | Opens the FastAPI documentation |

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

Stop Uvicorn or restart it with `FAULT_MODE=none`. Restore the Azure hostname and `scheme: https` in the Prometheus configuration. Recreate the Prometheus container if you want to resume hosted monitoring. To stop Prometheus:

```bash
docker compose down
```

For standalone traffic testing in Git Bash, the convenience script accepts all three modes. Keep it running in one terminal while the traffic generator runs in another:

```bash
bash scripts/run_demo_fault.sh errors
```

## Streamlit dashboard

Run the dashboard in a separate terminal with your virtual environment active:

```bash
python -m streamlit run dashboard/app.py
```

Open [http://localhost:8501](http://localhost:8501). The dashboard reads incidents from the API, shows detection, diagnosis, recovery, and verification details, and calculates time to resolve. Approve or reject a pending Render recovery from the incident detail view.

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

In this example, `0.12` means 12% of measured requests returned a server error. `detected_at` is recorded in UTC. The shared contract also defines fields for logs, commits, root-cause evidence, approvals, recovery results, verification, and resolution timestamps. The standalone monitoring call returns the update in memory. The live API persists incidents to MongoDB.

## Recovery behavior

The Recovery Agent (`agent_system/agents/recovery.py`) reads the Root Cause diagnosis from `IncidentState` and runs three explicit stages:

1. **Recommend (`propose_recovery`):** Maps `failure_type` (`bad_deployment`, `code_bug`, `resource_exhaustion`, `dependency_failure`, `configuration`, `unknown`), `confidence`, `suspect_commit`, and fallback `root_cause` text to `proposed_action` (`rollback`, `restart`, or `none`). Missing, inconclusive, or low-confidence (`< 0.5`) diagnoses safely resolve to `none` with no Render side effects.
2. **Approve (`approval_gate`):** Never defaults `approved` to `True`. When `proposed_action` is `rollback` or `restart` and `approved` is `None`, it pauses via LangGraph `interrupt()` until resumed with an explicit boolean (`Command(resume=True)` or `Command(resume=False)`), recording `approved_at` in UTC ISO-8601 format only when granted.
3. **Execute (`execute_recovery`):** Runs only when `is_action_approved(state)` is `True`. Calls `RenderAdapter.rollback(service_id, deploy_id)` (selecting the latest non-failed prior deploy unless explicitly provided) or `RenderAdapter.restart(service_id)` and records the outcome or error honestly in `action_result`.

> **Limitations:** Triggering a rollback through the Render API does not disable automatic deploys on Render; follow up with a code revert/fix if autodeploy is enabled. Docker-based counterfactual testing is scoped as a separate P3 milestone.

The Verification Agent retries the Prometheus error-rate check up to four times by default, waiting 15 seconds between attempts. A usable rate at or below 5% sets `verified: true`, `status: resolved`, and `resolved_at`. If the attempts finish without a healthy reading, it sets `verified: false` and `status: failed`. Routing a failed verification back to recovery requires the shared workflow.

## Azure deployment and provider integrations

The demo shop runs on **Azure App Service for Linux** with Python 3.11. The checked-in Prometheus configuration targets that service over HTTPS. Docker Compose runs Prometheus locally on port 9090. The shop was deployed as a Python ZIP package.

To reproduce the deployment, package the contents of `demo_app/` so `main.py` and `requirements.txt` are at the ZIP root. Set `SCM_DO_BUILD_DURING_DEPLOYMENT=true`, set `FAULT_MODE=none`, and configure the App Service startup command:

```bash
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

After deploying, check `/health`, `/products`, and `/metrics/` on the Azure default domain. For another deployment, set its hostname in the Prometheus target, keep `scheme: https`, and recreate Prometheus.

The current platform adapter uses Render APIs for logs, deployment history, restarts, and rollbacks. A full live incident demo on the Azure shop needs Azure implementations of those operations. A demo using the existing Render adapter needs a Render test service that Prometheus also monitors, so that monitoring, investigation, and recovery all refer to the same application.

## Configuration

[`.env.example`](.env.example) lists the project’s environment variables. Keep API keys and tokens out of commits, PR descriptions, and screenshots.

| Variable | Purpose |
|---|---|
| `FAULT_MODE` | Demo shop behavior. Accepts `none`, `errors`, or `slow`. |
| `PROMETHEUS_URL` | Base URL read by the Monitoring Agent. Defaults to `http://localhost:9090`. |
| `RENDER_API_KEY`, `RENDER_SERVICE_ID`, `RENDER_OWNER_ID` | Render integration for logs, deployments, rollback, and restart. The owner ID can be omitted when the service lookup returns it. |
| `GITHUB_TOKEN`, `GITHUB_REPOSITORY` | Read-only GitHub integration. A token is optional for public repositories and recommended for higher rate limits. |
| `GITHUB_OWNER`, `GITHUB_REPO`, `GITHUB_WEBHOOK_SECRET` | Alternative GitHub repository configuration and planned webhook handling |
| `MONGODB_URI`, `MONGODB_DB` | Incident storage |
| `INCIDENT_API_URL` | Dashboard API URL. Defaults to `http://127.0.0.1:8765`. |
| `INCIDENT_PROVIDER`, `INCIDENT_LOG_FILE` | Optional recovery provider and path to captured application logs |
| `GROQ_API_KEY` | Required for live Root Cause Agent model calls |
| `OPENAI_API_KEY`, `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` | Template settings for model integration, tracing, and evaluation |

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

- Add hosted operator authentication and operational history for incident decisions.
- Align monitoring, logs, and recovery on one hosted service for an end-to-end demo.
- Add Azure log retrieval and recovery support.
- Route failed verification to the agreed recovery policy and add agent evaluations and Docker-based recovery testing.

## License

This project is available under the [MIT License](LICENSE).
