"""Approval-gated recovery for an Azure App Service web app."""

import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile


class AzureRecoveryError(RuntimeError):
    """Azure CLI could not validate the target or complete the operation."""


class AzureRecoveryAdapter:
    def __init__(
        self, subscription: str, resource_group: str, app_name: str, rollback_slot: str = ""
    ):
        values = (subscription, resource_group, app_name)
        if not all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", value) for value in values):
            raise ValueError("Set AZURE_SUBSCRIPTION_ID, AZURE_RESOURCE_GROUP, and AZURE_APP_NAME")
        if rollback_slot and (
            not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", rollback_slot)
            or rollback_slot.lower() == "production"
        ):
            raise ValueError("AZURE_ROLLBACK_SLOT must name a non-production slot")

        self.service_id = f"{subscription}/{resource_group}/{app_name}"
        self.rollback_slot = rollback_slot
        self._scope = [
            "--subscription", subscription, "--resource-group", resource_group, "--name", app_name
        ]

    def _run(self, *arguments: str, timeout: int = 180) -> str:
        cli = shutil.which("az")
        if not cli:
            raise AzureRecoveryError("Install Azure CLI and sign in with az login")
        try:
            result = subprocess.run(
                [cli, "webapp", *arguments, *self._scope, "--only-show-errors"],
                check=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.CalledProcessError as exc:
            raise AzureRecoveryError(
                f"Azure CLI returned exit code {exc.returncode}. Check the CLI login and Azure permissions."
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise AzureRecoveryError("Azure CLI timed out. Check the operation in Azure.") from exc
        except OSError as exc:
            raise AzureRecoveryError("Could not launch Azure CLI") from exc
        return result.stdout.strip()

    def validate_target(self, target: str) -> None:
        hostname = self._run("show", "--query", "defaultHostName", "--output", "tsv")
        monitored = urlsplit(target)
        if not hostname or monitored.scheme != "https" or monitored.hostname != hostname.lower():
            raise ValueError("Azure App Service hostname does not match the Prometheus target")

    def get_application_logs(self, target: str) -> list[str]:
        self.validate_target(target)
        with TemporaryDirectory(prefix="azure-logs-", dir=Path.cwd()) as directory:
            archive = Path(directory).relative_to(Path.cwd()) / "app.zip"
            self._run("log", "download", "--log-file", str(archive), timeout=30)
            try:
                with ZipFile(archive) as logs:
                    files = sorted(
                        (
                            member for member in logs.infolist()
                            if not member.is_dir() and (
                                re.fullmatch(
                                    r"logfiles/\d{4}_\d{2}_\d{2}_[^/]+_docker\.log",
                                    member.filename.lower(),
                                )
                                or member.filename.lower().startswith("logfiles/application/")
                                and member.filename.lower().endswith((".log", ".txt"))
                            )
                        ),
                        key=lambda member: member.date_time,
                    )
                    lines = []
                    for member in files[-4:]:
                        with logs.open(member) as source:
                            source.seek(max(0, member.file_size - 64_000))
                            lines.extend(source.read(64_000).decode(errors="replace").splitlines())
                    return [line for line in lines if line.strip()][-200:]
            except (OSError, BadZipFile) as exc:
                raise AzureRecoveryError("Azure did not return a readable application log archive.") from exc

    def apply(self, action: str) -> str:
        if action == "restart":
            self._run("restart", "--output", "none")
            return "Azure App Service restart requested successfully."
        if action == "rollback" and self.rollback_slot:
            self._run(
                "deployment", "slot", "swap", "--slot", self.rollback_slot,
                "--target-slot", "production", "--output", "none",
            )
            return f"Azure slot '{self.rollback_slot}' swapped into production."
        raise ValueError("Azure rollback requires a configured slot holding the previous release")
