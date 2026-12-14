"""Contratos internos da harmonização, independentes de HTTP e persistência."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from enum import Enum
from pathlib import Path
from typing import Any


class HarmonizationStatus(str, Enum):  # noqa: UP042 - compatível com Python 3.10
    IMPORTABLE = "IMPORTABLE"
    QUARANTINED = "QUARANTINED"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class SourceContext:
    source_id: str
    dataset_id: str
    schema_id: str
    platform: str
    content_kind: str
    content_kinds: tuple[str, ...]
    source_path: Path
    row_number: int = 0
    dataset_name: str = ""

    def at_row(self, number: int) -> SourceContext:
        """Mantém a identidade da fonte e altera apenas a linha observada."""
        return replace(self, row_number=number)

    def as_transform_context(self) -> dict[str, Any]:
        return {
            "platform": self.platform,
            "content_kind": self.content_kind,
            "content_kinds": self.content_kinds,
        }

    def lineage_base(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "dataset_id": self.dataset_id,
            "schema_id": self.schema_id,
            "platform": self.platform,
            "source_path": str(self.source_path),
            "row_number": self.row_number,
        }


@dataclass(frozen=True, slots=True)
class HarmonizationIssue:
    code: str
    target: str = ""
    source_field: str = ""
    detail: str = ""


@dataclass(slots=True)
class CanonicalRecord:
    content: dict[str, Any]
    author: dict[str, Any] | None = None
    engagement: dict[str, Any] | None = None
    media: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    container_candidate: dict[str, Any] | None = None

    def to_api_payload(self, *, container_id: int | None = None) -> dict[str, Any]:
        """Serializa após a resolução externa do Container pelo futuro importador."""
        if self.author is None and container_id is None:
            raise ValueError("ContainerCandidate exige resolução antes de ContentCreate")
        payload = {
            **self.content,
            "author": self.author,
            "engagement": self.engagement,
            "media": self.media,
            "relations": self.relations,
            "hashtags": self.hashtags,
        }
        if container_id is not None:
            payload["container_id"] = container_id
        return payload


@dataclass(slots=True)
class HarmonizationResult:
    status: HarmonizationStatus
    canonical_record: CanonicalRecord | None
    issues: list[HarmonizationIssue]
    reasons: list[str]
    lineage: dict[str, Any]
