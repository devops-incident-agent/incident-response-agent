"""Configuration for a monitored Azure App Service."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_system.adapters.azure import AzureRecoveryAdapter

LABEL = r"^[A-Za-z0-9][A-Za-z0-9_.-]*$"
RecoveryAction = Literal["restart", "rollback"]


class RecoveryPolicy(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    allowed_actions: list[RecoveryAction] = Field(default_factory=list, max_length=2)
    rollback_slot: str = Field(default="", pattern=r"^(?:[A-Za-z0-9][A-Za-z0-9-]*)?$", max_length=60)

    @model_validator(mode="after")
    def validate_rollback(self):
        if "rollback" in self.allowed_actions and (
            not self.rollback_slot or self.rollback_slot.lower() == "production"
        ):
            raise ValueError("Rollback requires a non-production slot holding the previous release.")
        return self


class ServiceInput(RecoveryPolicy):
    name: str = Field(min_length=1, max_length=80)
    environment: str = Field(min_length=1, max_length=40)
    prometheus_job: str = Field(pattern=LABEL, max_length=100)
    error_threshold: float = Field(gt=0, lt=1)
    azure_subscription: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    azure_resource_group: str = Field(pattern=LABEL, max_length=90)
    azure_app_name: str = Field(pattern=LABEL, max_length=60)
    github_repository: str = Field(default="", pattern=r"^(?:[\w.-]+/[\w.-]+)?$", max_length=180)

    def adapter(self) -> AzureRecoveryAdapter:
        return AzureRecoveryAdapter(
            self.azure_subscription, self.azure_resource_group, self.azure_app_name, self.rollback_slot
        )


class MonitoredService(ServiceInput):
    id: str
    scrape_url: str
    azure_resource: str
