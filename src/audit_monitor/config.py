"""Typed configuration: database access from the environment, rules and generator from YAML."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

CONFIG_DIR = Path("config")
DATABASE_DIR = Path("database")
SOURCE_DIR = Path("data/generated")
REPORTS_DIR = Path("reports")


class RuleCode(StrEnum):
    DUPLICATE_INVOICE = "DUPLICATE_INVOICE"
    SUPPLIER_DEVIATION = "SUPPLIER_DEVIATION"
    UNKNOWN_SUPPLIER = "UNKNOWN_SUPPLIER"
    PAYMENT_SPLITTING = "PAYMENT_SPLITTING"


class Severity(StrEnum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="POSTGRES_", env_file=".env", extra="ignore")

    db: str = "audit_monitor"
    user: str = "audit_monitor"
    password: SecretStr
    host: str = "localhost"
    port: int = 5432

    def url(self, database: str | None = None) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.user,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=database or self.db,
        )


class _YamlModel(BaseModel):
    # Unknown keys are rejected so that a typo in the YAML cannot silently keep a default.
    model_config = ConfigDict(extra="forbid", frozen=True)

    @classmethod
    def from_yaml(cls, path: Path) -> Self:
        return cls.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


class RuleSettings(_YamlModel):
    enabled: bool = True
    severity: Severity


class SupplierDeviationSettings(RuleSettings):
    minimum_history: int = Field(ge=2)
    deviation_threshold: Decimal = Field(gt=0)
    minimum_scale_ratio: Decimal = Field(gt=0, lt=1)
    minimum_absolute_difference: Decimal = Field(ge=0)


class UnknownSupplierSettings(RuleSettings):
    vendor_code_pattern: str


class PaymentSplittingSettings(RuleSettings):
    window_days: int = Field(ge=0)


class AuditRules(_YamlModel):
    duplicate_invoice: RuleSettings
    supplier_deviation: SupplierDeviationSettings
    unknown_supplier: UnknownSupplierSettings
    payment_splitting: PaymentSplittingSettings


class GeneratorSettings(_YamlModel):
    seed: int
    start_date: date
    months: int = Field(ge=3)
    vendor_count: int = Field(ge=10, le=9000)
    invoice_count: int = Field(ge=200)
    payment_count: int = Field(ge=1)
    duplicate_rate: float = Field(ge=0, le=0.1)
    unusual_amount_rate: float = Field(ge=0, le=0.1)
    unknown_vendor_rate: float = Field(ge=0, le=0.1)
    split_rate: float = Field(ge=0, le=0.05)
    malformed_invoice_count: int = Field(ge=0)
    malformed_payment_count: int = Field(ge=0)
