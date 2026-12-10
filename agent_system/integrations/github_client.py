"""Small GitHub REST client used by the Log Analysis Agent."""

from __future__ import annotations

import os
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self

import httpx
from dotenv import load_dotenv


class GitHubClientError(RuntimeError):
    """Raised when GitHub cannot provide the requested repository data."""


class GitHubClient:
    """Fetch recent commits and their changed files from one repository."""

    def __init__(
        self,
        owner: str | None = None,
        repo: str | None = None,
        token: str | None = None,
        base_url: str = "https://api.github.com",
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        load_dotenv()
        configured_repository = os.getenv("GITHUB_REPOSITORY", "")
        configured_owner, configured_repo = _split_repository(configured_repository)
        self.owner = owner or configured_owner or os.getenv("GITHUB_OWNER", "")
        self.repo = repo or configured_repo or os.getenv("GITHUB_REPO", "")
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None

        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        
        resolved_token = token if token is not None else os.getenv("GITHUB_TOKEN", "")
        if resolved_token:
            headers["Authorization"] = f"Bearer {resolved_token}"
        self._client = client or httpx.Client(headers=headers, timeout=timeout)

    def close(self) -> None:
        """Close the HTTP client when this instance created it."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def get_commits(
        self,
        limit: int = 20,
        branch: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return recent commits, including normalized changed-file details."""
        _validate_limit(limit)
        repository = self._repository_path()
        params: dict[str, Any] = {"per_page": min(limit, 100)}
        if branch:
            params["sha"] = branch
        if since:
            params["since"] = since
        if until:
            params["until"] = until

        commits = self._get_json(f"/repos/{repository}/commits", params=params)
        if not isinstance(commits, list):
            raise GitHubClientError("GitHub returned an unexpected commits response")

        normalized: list[dict[str, Any]] = []
        for commit in commits[:limit]:
            if not isinstance(commit, Mapping):
                continue
            commit_data = commit
            files = commit.get("files") or commit.get("changed_files")
            if files is None:
                sha = str(commit.get("sha", ""))
                if sha:
                    details = self._get_json(
                        f"/repos/{repository}/commits/{sha}",
                        params={"per_page": 100},
                    )
                    if isinstance(details, Mapping):
                        merged_commit = dict(commit)
                        merged_commit.update(details)
                        commit_data = merged_commit
                        files = details.get("files", [])
            normalized.append(_normalize_commit(commit_data, files or []))
        return normalized

    def get_recent_commits(
        self,
        limit: int = 20,
        branch: str | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict[str, Any]]:
        """Compatibility name for callers that ask for recent history."""
        return self.get_commits(limit=limit, branch=branch, since=since, until=until)

    def get_changed_files(self, commit_sha: str) -> list[dict[str, Any]]:
        """Return normalized file changes for one commit SHA."""
        if not commit_sha:
            raise ValueError("commit_sha must not be empty")
        repository = self._repository_path()
        page = 1
        changed_files: list[dict[str, Any]] = []
        while True:
            commit = self._get_json(
                f"/repos/{repository}/commits/{commit_sha}",
                params={"page": page, "per_page": 100},
            )
            files = commit.get("files", []) if isinstance(commit, Mapping) else []
            if not isinstance(files, list):
                raise GitHubClientError("GitHub returned an unexpected files response")
            changed_files.extend(_normalize_file(file) for file in files if isinstance(file, Mapping))
            if len(files) < 100:
                break
            page += 1
        return changed_files

    def _repository_path(self) -> str:
        if not self.owner or not self.repo:
            raise GitHubClientError(
                "GitHub repository is not configured; set GITHUB_REPOSITORY or "
                "GITHUB_OWNER and GITHUB_REPO"
            )
        return f"{self.owner}/{self.repo}"

    def _get_json(self, path: str, params: Mapping[str, Any] | None = None) -> Any:
        try:
            response = self._client.get(f"{self.base_url}{path}", params=params)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500]
            raise GitHubClientError(
                f"GitHub request failed with HTTP {exc.response.status_code}: {detail}"
            ) from exc
        except httpx.HTTPError as exc:
            raise GitHubClientError(f"GitHub request failed: {exc}") from exc

        try:
            return response.json()
        except ValueError as exc:
            raise GitHubClientError("GitHub returned invalid JSON") from exc


GithubClient = GitHubClient


def _split_repository(repository: str) -> tuple[str, str]:
    owner, separator, repo = repository.partition("/")
    if not separator or not owner or not repo:
        return "", ""
    return owner, repo.removesuffix(".git")


def _validate_limit(limit: int) -> None:
    if not 1 <= limit <= 100:
        raise ValueError("limit must be between 1 and 100")


def _normalize_commit(commit: Mapping[str, Any], files: list[Any]) -> dict[str, Any]:
    commit_data = commit.get("commit")
    commit_data = commit_data if isinstance(commit_data, Mapping) else {}
    author = commit.get("author")
    author = author if isinstance(author, Mapping) else {}
    commit_author = commit_data.get("author")
    commit_author = commit_author if isinstance(commit_author, Mapping) else {}
    changed_files = [
        _normalize_file(file) for file in files if isinstance(file, Mapping)
    ]
    message_lines = str(commit_data.get("message", "")).splitlines()
    committer = commit_data.get("committer")
    committer = committer if isinstance(committer, Mapping) else {}
    return {
        "sha": str(commit.get("sha", "")),
        "message": message_lines[0] if message_lines else "",
        "author": author.get("login") or commit_author.get("name", "unknown"),
        "authored_at": commit_author.get("date"),
        "committed_at": committer.get("date"),
        "url": commit.get("html_url") or commit.get("url"),
        "changed_files": changed_files,
    }


def _normalize_file(file: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "filename": str(file.get("filename", "")),
        "status": str(file.get("status", "")),
        "additions": int(file.get("additions", 0)),
        "deletions": int(file.get("deletions", 0)),
        "changes": int(file.get("changes", 0)),
        "patch": file.get("patch"),
    }
