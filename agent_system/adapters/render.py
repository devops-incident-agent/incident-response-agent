"""Render adapter for service logs, deployments, rollback, and restart."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from types import TracebackType
from typing import Any, Self

import httpx
from dotenv import load_dotenv

from agent_system.adapters.base import PlatformAdapter


class RenderClientError(RuntimeError):
    """Raised when Render cannot provide the requested service data."""


class RenderConfigurationError(RenderClientError):
    """Raised when Render credentials or resource identifiers are missing."""


class RenderAdapter(PlatformAdapter):
    """Interact with Render services, logs, and deployments through Render's v1 API."""

    def __init__(
        self,
        api_key: str | None = None,
        service_id: str | None = None,
        owner_id: str | None = None,
        base_url: str = "https://api.render.com/v1",
        timeout: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        load_dotenv()
        self.api_key = api_key if api_key is not None else os.getenv("RENDER_API_KEY", "")
        self.service_id = service_id or os.getenv("RENDER_SERVICE_ID", "")
        self.owner_id = owner_id or os.getenv("RENDER_OWNER_ID", "")
        self.base_url = base_url.rstrip("/")
        self._owns_client = client is None
        headers = {"Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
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

    def get_service_url(self, service_id: str) -> str:
        """Return the public URL of a Render web service."""
        service = self._get_json(f"/services/{self._resolve_service_id(service_id)}")
        url = service.get("serviceDetails", {}).get("url")
        if not isinstance(url, str) or not url:
            raise RenderConfigurationError("Render service has no public URL")
        return url

    def get_deployments(
        self,
        service_id: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Return the most recent deployment records for a service."""
        _validate_limit(limit)
        resolved_service_id = self._resolve_service_id(service_id)
        payload = self._get_json(
            f"/services/{resolved_service_id}/deploys",
            params={"limit": min(limit, 100)},
        )
        deployments = _extract_collection(payload, "deploys")
        records = []
        for item in deployments:
            if isinstance(item, Mapping):
                deploy = item.get("deploy", item)
                if isinstance(deploy, Mapping):
                    records.append(dict(deploy))
        return records[:limit]

    def get_logs(self, service_id: str | None = None, limit: int = 200) -> list[str]:
        """Return the newest Render log messages for a service."""
        _validate_limit(limit, maximum=200)
        resolved_service_id = self._resolve_service_id(service_id)
        owner_id = self.owner_id or self._get_owner_id(resolved_service_id)
        messages: list[str] = []
        next_start_time: str | None = None
        next_end_time: str | None = None

        while len(messages) < limit:
            params: list[tuple[str, str | int]] = [
                ("ownerId", owner_id),
                ("resource", resolved_service_id),
                ("direction", "backward"),
                ("limit", min(limit - len(messages), 100)),
            ]
            if next_start_time and next_end_time:
                params.extend(
                    [
                        ("startTime", next_start_time),
                        ("endTime", next_end_time),
                    ]
                )
            payload = self._get_json("/logs", params=params)
            logs = _extract_collection(payload, "logs")
            messages.extend(_normalize_log(log) for log in logs)
            if len(messages) >= limit or not isinstance(payload, Mapping):
                break
            if not payload.get("hasMore"):
                break
            next_start_time = _as_optional_string(payload.get("nextStartTime"))
            next_end_time = _as_optional_string(payload.get("nextEndTime"))
            if not next_start_time or not next_end_time or not logs:
                break

        return messages[:limit]

    def rollback(
        self,
        service_id: str | None = None,
        deploy_id: str = "",
    ) -> dict[str, Any]:
        """Roll back a Render service to a previous deployment."""
        if not isinstance(deploy_id, str) or not deploy_id.strip():
            raise ValueError("deploy_id must be a non-empty string")
        resolved_service_id = self._resolve_service_id(service_id)
        payload = self._post_json(
            f"/services/{resolved_service_id}/rollback",
            json_body={"deployId": deploy_id.strip()},
        )
        return dict(payload) if isinstance(payload, Mapping) else {"result": payload}

    def restart(self, service_id: str | None = None) -> dict[str, Any]:
        """Restart a Render service."""
        resolved_service_id = self._resolve_service_id(service_id)
        payload = self._post_json(
            f"/services/{resolved_service_id}/restart",
            allow_empty=True,
        )
        return dict(payload) if isinstance(payload, Mapping) else {"result": payload}

    def _resolve_service_id(self, service_id: str | None) -> str:
        resolved_service_id = service_id or self.service_id
        if not resolved_service_id:
            raise RenderConfigurationError(
                "Render service is not configured; set RENDER_SERVICE_ID"
            )
        return resolved_service_id

    def _get_owner_id(self, service_id: str) -> str:
        payload = self._get_json(f"/services/{service_id}")
        owner_id = payload.get("ownerId") if isinstance(payload, Mapping) else None
        if not owner_id:
            raise RenderConfigurationError(
                "Render workspace is not configured; set RENDER_OWNER_ID"
            )
        return str(owner_id)

    def _get_json(
        self,
        path: str,
        params: Mapping[str, Any] | list[tuple[str, str | int]] | None = None,
    ) -> Any:
        return self._request_json("GET", path, params=params)

    def _post_json(
        self,
        path: str,
        json_body: Mapping[str, Any] | None = None,
        *,
        allow_empty: bool = False,
    ) -> Any:
        return self._request_json("POST", path, json_body=json_body, allow_empty=allow_empty)

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | list[tuple[str, str | int]] | None = None,
        json_body: Mapping[str, Any] | None = None,
        allow_empty: bool = False,
    ) -> Any:
        if not self.api_key:
            raise RenderConfigurationError("Render API key is not configured; set RENDER_API_KEY")
        request_headers: dict[str, str] = {}
        if "accept" not in self._client.headers:
            request_headers["Accept"] = "application/json"
        if "authorization" not in self._client.headers:
            request_headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            response = self._client.request(
                method,
                f"{self.base_url}{path}",
                params=params,
                json=json_body,
                headers=request_headers or None,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:500]
            raise RenderClientError(
                f"Render request failed with HTTP {exc.response.status_code}: {detail}"
            ) from exc
        except httpx.HTTPError as exc:
            raise RenderClientError(f"Render request failed: {exc}") from exc

        if allow_empty and not response.content.strip():
            return {"status": "accepted"}

        try:
            return response.json()
        except ValueError as exc:
            raise RenderClientError("Render returned invalid JSON") from exc


RenderClient = RenderAdapter


def _validate_limit(limit: int, maximum: int = 100) -> None:
    if not 1 <= limit <= maximum:
        raise ValueError(f"limit must be between 1 and {maximum}")


def _extract_collection(payload: Any, key: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, Mapping):
        value = payload.get(key) or payload.get("items") or payload.get("data")
        return value if isinstance(value, list) else []
    raise RenderClientError("Render returned an unexpected collection response")


def _normalize_log(log: Any) -> str:
    if isinstance(log, str):
        return log
    if isinstance(log, Mapping):
        message = log.get("message")
        if message is not None:
            return str(message)
        return json.dumps(log, sort_keys=True, default=str)
    return str(log)


def _as_optional_string(value: Any) -> str | None:
    return str(value) if value is not None else None
