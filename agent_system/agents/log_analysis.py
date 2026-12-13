"""Log Analysis Agent implementation."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterable, Mapping
from typing import Any

from dotenv import load_dotenv

from agent_system.adapters.render import RenderAdapter
from agent_system.graph.state import IncidentState
from agent_system.integrations.github_client import GitHubClient

ERROR_PATTERN = re.compile(
    r"\b(?:error|exception|traceback|fatal|failed|failure)\b|\b5\d\d\b",
    re.IGNORECASE,
)

MAX_SUMMARY_LENGTH = 2_000


def log_analysis(
    state: IncidentState,
    github_client: GitHubClient | None = None,
    render_adapter: RenderAdapter | None = None,
    *,
    fetch_render: bool = True,
    fetch_github: bool = True,
) -> IncidentState:
    """Collect incident evidence and return the fields to merge into state."""
    load_dotenv()
    existing_logs = list(state.get("logs", []))
    existing_commits = list(state.get("commits", []))
    deployment = state.get("deployment") or {}
    service_id = (state.get("service_id") or os.getenv("RENDER_SERVICE_ID", "")) if fetch_render else ""

    if not state.get("incident_id") and not (existing_logs or existing_commits):
        return {}

    if render_adapter is None and service_id:
        render_adapter = RenderAdapter()

    if render_adapter is not None and service_id:
        fetched_logs = render_adapter.get_logs(service_id)
        deployments = render_adapter.get_deployments(service_id)
        existing_logs = fetched_logs or existing_logs
        if deployments:
            deployment = deployments[0]

    repository_configured = bool(
        os.getenv("GITHUB_REPOSITORY")
        or (os.getenv("GITHUB_OWNER") and os.getenv("GITHUB_REPO"))
    )

    if fetch_github and github_client is None and repository_configured:
        github_client = GitHubClient()

    if github_client is not None:
        existing_commits = github_client.get_commits(limit=20)

    result: IncidentState = {
        "logs": existing_logs,
        "commits": existing_commits,
        "error_summary": summarize_evidence(existing_logs, existing_commits, deployment),
    }

    if deployment:
        result["deployment"] = deployment
        
    return result


def analyze(
    state: IncidentState,
    github_client: GitHubClient | None = None,
    render_adapter: RenderAdapter | None = None,
) -> IncidentState:
    """Compatibility name for workflow nodes that call the agent `analyze`."""
    return log_analysis(state, github_client=github_client, render_adapter=render_adapter)


def summarize_evidence(
    logs: Iterable[Any],
    commits: Iterable[Mapping[str, Any]],
    deployment: Mapping[str, Any] | None = None,
) -> str:
    """Create a bounded, deterministic summary for the Root Cause Agent."""
    normalized_logs = [_normalize_log(log) for log in logs]
    error_logs = [log for log in normalized_logs if ERROR_PATTERN.search(log)]
    if error_logs:
        summary = f"Detected {len(error_logs)} error log(s): {_join(error_logs[:3])}."
    elif normalized_logs:
        summary = f"No explicit error markers found in {len(normalized_logs)} log(s)."
    else:
        summary = "No logs were returned for this incident."

    commit_summaries = [_summarize_commit(commit) for commit in commits]
    if commit_summaries:
        summary += f" Recent code changes: {_join(commit_summaries[:3])}."
    if deployment:
        deployment_id = deployment.get("id") or deployment.get("deployId") or "unknown"
        status = deployment.get("status") or "unknown"
        summary += f" Latest deployment {deployment_id} is {status}."
    return summary[:MAX_SUMMARY_LENGTH]


def _normalize_log(log: Any) -> str:
    if isinstance(log, str):
        return log.strip()
    if isinstance(log, Mapping):
        message = log.get("message") or log.get("text") or log.get("log")
        if message is not None:
            return str(message).strip()
        return json.dumps(log, sort_keys=True, default=str)
    return str(log).strip()


def _summarize_commit(commit: Mapping[str, Any]) -> str:
    message = str(commit.get("message") or "unlabeled commit").splitlines()[0]
    sha = str(commit.get("sha") or "unknown")[:8]
    changed_files = commit.get("changed_files") or commit.get("files") or []
    file_names = []
    for changed_file in changed_files:
        if isinstance(changed_file, Mapping):
            filename = changed_file.get("filename") or changed_file.get("path")
            if filename:
                file_names.append(str(filename))
        elif changed_file:
            file_names.append(str(changed_file))
    files = f" ({', '.join(file_names[:4])})" if file_names else ""
    return f"{sha} {message}{files}"


def _join(values: Iterable[str]) -> str:
    return " | ".join(value.replace("\n", " ")[:240] for value in values)
