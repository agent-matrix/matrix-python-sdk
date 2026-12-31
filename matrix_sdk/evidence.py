"""Read the public Hub evidence projection without trusting stale or partial claims."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)


class ReleaseIdentity(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="allow")

    publisher: str = Field(
        pattern=r"^[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$", max_length=255
    )
    product_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")
    version: str = Field(
        pattern=r"^\d+(?:\.\d+)+(?:[-+][A-Za-z0-9._+-]+)?$", max_length=128
    )
    transport: Literal["stdio", "sse", "streamable-http"]
    artifact_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")

    @property
    def key(self) -> tuple[str, ...]:
        return (
            self.publisher,
            self.product_id,
            self.version,
            self.transport,
            self.artifact_digest,
        )


class CatalogEvidence(BaseModel):
    model_config = ConfigDict(frozen=True, extra="allow")

    status: Literal[
        "unknown", "verified", "failed", "uncertain", "stale", "untested", "unavailable"
    ]
    release: ReleaseIdentity | None = None
    checked_at: AwareDatetime | None = None
    expires_at: AwareDatetime | None = None
    runtime: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9._+/-]{1,80}$")
    proof_ref: str | None = Field(
        default=None, pattern=r"^proof:[a-zA-Z0-9._:-]{1,128}$"
    )

    @field_validator("checked_at", "expires_at", mode="before")
    @classmethod
    def _instant(cls, value):
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value is not None and not isinstance(value, datetime):
            raise ValueError("expected an ISO date and time")
        return value


def _get(item: Any, key: str) -> Any:
    return item.get(key) if isinstance(item, Mapping) else getattr(item, key, None)


def _matches(
    item: Any, release: ReleaseIdentity, expected: ReleaseIdentity | None
) -> bool:
    if _get(item, "type") != "mcp_server" or _get(item, "version") != release.version:
        return False
    if expected is not None and release.key != expected.key:
        return False
    for field in ("artifact_digest", "product_id", "publisher"):
        supplied = _get(item, field)
        if supplied is not None and supplied != getattr(release, field):
            return False
    registration = _get(item, "mcp_registration")
    server = _get(registration, "server")
    for value in (_get(item, "transport"), _get(server, "transport")):
        if value is not None:
            if not isinstance(value, str) or value.lower() != release.transport:
                return False
    return True


def decode_evidence(
    item: Any,
    *,
    expected: ReleaseIdentity | None = None,
    clock: Callable[[], datetime] | None = None,
) -> CatalogEvidence:
    """Evaluate one row at read time. No network, installation or authority."""
    unknown = CatalogEvidence(status="unknown")
    try:
        evidence = CatalogEvidence.model_validate(
            _get(item, "evidence"), from_attributes=True
        )
    except (ValidationError, TypeError, ValueError):
        return unknown
    if evidence.release and not _matches(item, evidence.release, expected):
        return unknown
    fields = (
        evidence.checked_at,
        evidence.expires_at,
        evidence.runtime,
        evidence.proof_ref,
    )
    if evidence.status in ("unavailable", "untested", "unknown"):
        return unknown if any(v is not None for v in fields) else evidence
    if not evidence.release or not all(fields):
        return unknown
    start, end = evidence.checked_at, evidence.expires_at
    now = clock() if clock else datetime.now(timezone.utc)
    if (
        not start
        or not end
        or start >= end
        or not isinstance(now, datetime)
        or now.utcoffset() is None
    ):
        return unknown
    if not start <= now < end:
        return evidence.model_copy(update={"status": "stale"})
    return evidence
