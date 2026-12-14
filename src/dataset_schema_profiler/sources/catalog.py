"""Catálogo das fontes físicas e seus metadados do schema_report final."""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..harmonization.models import SourceContext
from ..harmonization.rules import source_content_context, source_dataset_id, source_platform
from .overrides import load_path_overrides, resolve_source_path
from .readers import SourceReadStats, iter_source_records


@dataclass(frozen=True, slots=True)
class SourceSpec:
    metadata: dict[str, Any]
    dataset: dict[str, Any] | None
    context: SourceContext
    effective_path: str

    def records(self, stats: SourceReadStats) -> Iterator[tuple[SourceContext, dict[str, Any]]]:
        """Expõe registros já lidos sem transferir I/O ao Harmonizer."""
        for number, record in iter_source_records(self.context.source_path, self.metadata, stats):
            yield self.context.at_row(number), record


class SourceCatalog:
    """Resolve o mesmo conjunto curado de fontes usado nas validações finais."""

    def __init__(
        self,
        report_path: Path,
        datasets_root: Path,
        overrides_path: Path,
        *,
        repo_root: Path | None = None,
    ):
        self.report = json.loads(report_path.read_text(encoding="utf-8"))
        self.datasets_root = datasets_root.resolve()
        self.repo_root = (repo_root or Path.cwd()).resolve()
        self.overrides = load_path_overrides(overrides_path)
        self.datasets = {
            str(item.get("dataset_id") or item.get("logical_dataset_id") or ""): item
            for item in self.report["logical_datasets"]
        }

    def sources(self, *, platforms: set[str] | None = None) -> list[SourceSpec]:
        specs: list[SourceSpec] = []
        missing: list[str] = []
        for source in self.report["sources"]:
            dataset_id = source_dataset_id(source)
            dataset = self.datasets.get(dataset_id)
            platform = source_platform(source, dataset)
            if platforms and platform not in platforms:
                continue
            path, effective = resolve_source_path(
                str(source.get("path") or ""),
                self.datasets_root,
                self.repo_root,
                self.overrides,
            )
            if path is None:
                missing.append(effective)
                continue
            content_kind, content_kinds = source_content_context(source, dataset)
            context = SourceContext(
                source_id=str(source.get("source_id") or source.get("path") or ""),
                dataset_id=dataset_id,
                schema_id=str(source.get("schema_id") or ""),
                platform=platform,
                content_kind=content_kind,
                content_kinds=tuple(content_kinds),
                source_path=path,
                dataset_name=str(
                    (dataset or {}).get("name") or source.get("logical_dataset_name") or ""
                ),
            )
            specs.append(SourceSpec(source, dataset, context, effective))
        if missing:
            raise FileNotFoundError(f"Fontes curadas ausentes ({len(missing)}): {missing[:5]}")
        return specs
