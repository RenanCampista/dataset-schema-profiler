#!/usr/bin/env python3
"""
Validação empírica, em nível de registro, das transformações do modelo canônico v1.

O script NÃO redefine semântica nem escolhe regras. Ele usa como entrada o
`model_v1_mapping.csv` já consolidado pela análise estrutural e executa as
transformações declaradas nesse artefato sobre os valores reais do acervo.

Entradas padrão:
- datasets/
- reports/schema/schema_report_v0.2.3.json
- analysis/canonical/model_v1_mapping.csv
- config/curation_overrides.json (opcional, se existir)

Saídas:
- work/empirical/model_v1_empirical_dataset.csv
- work/empirical/model_v1_empirical_field.csv
- work/empirical/model_v1_empirical_platform.csv
- work/empirical/model_v1_transformation_failures.csv
- work/empirical/model_v1_empirical_summary.json
- work/empirical/_checkpoints/*.json

Definições das métricas:
- rows_total: registros observados para aquela regra de transformação.
- source_non_null: registros cujo valor físico de origem não é nulo/vazio.
  Para pseudo-campos de metadados (__platform__, __content_kind__), todos os
  registros são considerados disponíveis.
- transform_attempted: transformações efetivamente aplicáveis e executadas.
- transform_success: tentativas que produziram pelo menos um valor canônico.
- transform_failed: tentativas aplicáveis que falharam.
- transform_skipped: valores de origem presentes para os quais a própria regra
  determinou que não havia saída a produzir (ex.: constant_if_true com falso).
  Valores nulos de origem NÃO entram como skipped; ficam refletidos pela
  diferença entre rows_total e source_non_null.
- target_non_null: registros que produziram pelo menos um valor não nulo.
- produced_values: quantidade total de valores gerados; pode ser maior que
  target_non_null em transformações que explodem listas/arrays.

A taxa de sucesso usa:
    transform_success / transform_attempted
e, portanto, não penaliza valores ausentes na fonte nem casos condicionais
explicitamente não aplicáveis.

Observações:
- CSV/TSV/TXT e JSON Lines são lidos em streaming.
- XLSX é lido em modo read_only com openpyxl.
- JSON comum usa json.load como fallback da biblioteca padrão. Como o acervo
  atual possui poucos arquivos JSON, isso evita adicionar uma dependência
  obrigatória apenas para essa etapa.
- Checkpoints são salvos por fonte física. Com --resume, um checkpoint só é
  reutilizado quando mapping, arquivo, tamanho, mtime e limite de linhas
  continuam compatíveis.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


from dataset_schema_profiler.harmonization.rules import (
    load_mapping,
    mapping_for_source,
    mapping_index,
    metadata_value,
    source_content_context,
    source_dataset_id,
    source_platform,
)
from dataset_schema_profiler.harmonization.transforms import (
    apply_transformation,
    is_nullish,
    is_semantically_empty_structure,
    norm_platform,
)
from dataset_schema_profiler.sources.overrides import (
    load_path_overrides,
    resolve_source_path,
)
from dataset_schema_profiler.sources.readers import (
    SourceReadStats,
    iter_source_records,
    sample_text,
)

SCRIPT_VERSION = "1.0.0"

DEFAULT_DATASETS_ROOT = Path("datasets")
DEFAULT_REPORT = Path("reports/schema/schema_report_v0.2.3.json")
DEFAULT_MAPPING = Path("analysis/canonical/model_v1_mapping.csv")
DEFAULT_OVERRIDES = Path("config/curation_overrides.json")
DEFAULT_OUTPUT_DIR = Path("work/empirical")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def stable_hash(text: str, size: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:size]


def pct(num: int, den: int) -> float | None:
    if not den:
        return None
    return round(num / den * 100.0, 4)


def rate_or_blank(num: int, den: int) -> str:
    value = pct(num, den)
    return "" if value is None else f"{value:.4f}"


def write_csv(path: Path, rows: Iterable[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


# ---------------------------------------------------------------------------
# Transform result
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Primitive transforms
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Curation/path overrides
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Source readers
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Metrics and failures
# ---------------------------------------------------------------------------

METRIC_IDENTITY_FIELDS = [
    "dataset_id",
    "dataset_name",
    "platform",
    "source_id",
    "schema_id",
    "source_field",
    "semantic_concept",
    "canonical_entity",
    "canonical_field",
    "target_field",
    "transformation",
    "decision",
    "rule_id",
]


@dataclass
class Metric:
    identity: dict[str, str]
    rows_total: int = 0
    source_non_null: int = 0
    transform_attempted: int = 0
    transform_success: int = 0
    transform_failed: int = 0
    transform_skipped: int = 0
    target_non_null: int = 0
    produced_values: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.identity,
            "rows_total": self.rows_total,
            "source_non_null": self.source_non_null,
            "source_non_null_rate": rate_or_blank(self.source_non_null, self.rows_total),
            "transform_attempted": self.transform_attempted,
            "transform_success": self.transform_success,
            "transform_failed": self.transform_failed,
            "transform_skipped": self.transform_skipped,
            "success_rate": rate_or_blank(self.transform_success, self.transform_attempted),
            "target_non_null": self.target_non_null,
            "target_non_null_rate": rate_or_blank(self.target_non_null, self.rows_total),
            "produced_values": self.produced_values,
        }


@dataclass
class FailureAggregate:
    identity: dict[str, str]
    reason: str
    failure_count: int = 0
    samples: list[str] = field(default_factory=list)

    def add(self, value: Any, sample_limit: int) -> None:
        self.failure_count += 1
        if len(self.samples) < sample_limit:
            rendered = sample_text(value)
            if rendered not in self.samples:
                self.samples.append(rendered)

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.identity,
            "failure_reason": self.reason,
            "failure_count": self.failure_count,
            "value_samples": " || ".join(self.samples),
        }


def metric_key(identity: dict[str, str]) -> tuple[str, ...]:
    return tuple(identity.get(field, "") for field in METRIC_IDENTITY_FIELDS)


def failure_key(identity: dict[str, str], reason: str) -> tuple[str, ...]:
    return metric_key(identity) + (reason,)


# ---------------------------------------------------------------------------
# Source processing
# ---------------------------------------------------------------------------


def row_identity(
    mapping_row: dict[str, str],
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
) -> dict[str, str]:
    entity = mapping_row.get("canonical_entity", "").strip()
    field_name = mapping_row.get("canonical_field", "").strip()
    return {
        "dataset_id": source_dataset_id(source),
        "dataset_name": str(
            (dataset or {}).get("name") or source.get("logical_dataset_name") or ""
        ),
        "platform": source_platform(source, dataset),
        "source_id": str(source.get("source_id") or source.get("path") or ""),
        "schema_id": str(source.get("schema_id") or ""),
        "source_field": mapping_row.get("source_field", "").strip(),
        "semantic_concept": mapping_row.get("semantic_concept", "").strip(),
        "canonical_entity": entity,
        "canonical_field": field_name,
        "target_field": f"{entity}.{field_name}" if entity and field_name else "",
        "transformation": mapping_row.get("transformation", "").strip(),
        "decision": mapping_row.get("decision", "").strip(),
        "rule_id": mapping_row.get("rule_id", "").strip(),
    }


def process_source(
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
    file_path: Path,
    mappings: list[dict[str, str]],
    *,
    max_rows: int,
    failure_sample_limit: int,
    progress_every: int,
) -> dict[str, Any]:
    metrics: dict[tuple[str, ...], Metric] = {}
    failures: dict[tuple[str, ...], FailureAggregate] = {}
    reader_stats = SourceReadStats()

    prepared: list[tuple[dict[str, str], dict[str, str], Metric]] = []
    for mapping_row in mappings:
        identity = row_identity(mapping_row, source, dataset)
        key = metric_key(identity)
        metric = metrics.setdefault(key, Metric(identity=identity))
        prepared.append((mapping_row, identity, metric))

    platform = source_platform(source, dataset)
    content_kind, content_kinds = source_content_context(source, dataset)
    context = {
        "platform": platform,
        "content_kind": content_kind,
        "content_kinds": content_kinds,
        "source_id": str(source.get("source_id") or ""),
        "schema_id": str(source.get("schema_id") or ""),
    }

    rows_processed = 0

    for _row_number, record in iter_source_records(file_path, source, reader_stats):
        rows_processed += 1

        for mapping_row, identity, metric in prepared:
            metric.rows_total += 1
            source_field = mapping_row["source_field"].strip()
            pseudo = source_field.startswith("__")

            value = (
                metadata_value(source_field, source, dataset)
                if pseudo
                else record.get(source_field)
            )

            if is_nullish(value):
                # Ausência da fonte não é falha de transformação.
                continue

            metric.source_non_null += 1

            semantic_concept = mapping_row.get("semantic_concept", "").strip()

            collection_concepts = {
                "content.hashtags",
                "media.images",
                "media.videos",
                "media.attachments",
                "media.audio_metadata",
            }

            if semantic_concept in collection_concepts and is_semantically_empty_structure(value):
                metric.transform_skipped += 1
                continue

            result = apply_transformation(
                mapping_row["transformation"],
                value,
                context,
            )

            if result.status == "skipped":
                metric.transform_skipped += 1
                continue

            metric.transform_attempted += 1

            if result.status == "success":
                metric.transform_success += 1
                metric.target_non_null += 1
                metric.produced_values += len(result.values)
            else:
                metric.transform_failed += 1
                fkey = failure_key(identity, result.reason)
                failure = failures.setdefault(
                    fkey,
                    FailureAggregate(identity=identity, reason=result.reason),
                )
                failure.add(value, failure_sample_limit)

        if progress_every > 0 and rows_processed % progress_every == 0:
            print(
                f"    {source.get('source_id')}: {rows_processed:,} registros processados",
                flush=True,
            )

        if max_rows > 0 and rows_processed >= max_rows:
            break

    # Erros/avisos do leitor também são preservados no relatório de falhas.
    reader_identity = {
        "dataset_id": source_dataset_id(source),
        "dataset_name": str(
            (dataset or {}).get("name") or source.get("logical_dataset_name") or ""
        ),
        "platform": platform,
        "source_id": str(source.get("source_id") or source.get("path") or ""),
        "schema_id": str(source.get("schema_id") or ""),
        "source_field": "__reader__",
        "semantic_concept": "",
        "canonical_entity": "",
        "canonical_field": "",
        "target_field": "",
        "transformation": "__reader__",
        "decision": "",
        "rule_id": "",
    }
    for reason, count in reader_stats.issues.items():
        fkey = failure_key(reader_identity, reason)
        failure = failures.setdefault(
            fkey,
            FailureAggregate(identity=reader_identity, reason=reason),
        )
        failure.failure_count += count
        failure.samples.extend(reader_stats.samples.get(reason, [])[:failure_sample_limit])
        failure.samples = failure.samples[:failure_sample_limit]

    return {
        "rows_processed": rows_processed,
        "metrics": [metric.as_dict() for metric in metrics.values()],
        "failures": [failure.as_dict() for failure in failures.values()],
        "reader_issue_count": sum(reader_stats.issues.values()),
    }


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------


def checkpoint_path(output_dir: Path, source_id: str) -> Path:
    safe_name = stable_hash(source_id)
    return output_dir / "_checkpoints" / f"{safe_name}.json"


def file_state(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "resolved_path": path.as_posix(),
        "size_bytes": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
    }


def checkpoint_compatible(
    checkpoint: dict[str, Any],
    *,
    source_id: str,
    mapping_sha256: str,
    resolved_path: Path,
    max_rows: int,
) -> bool:
    expected = {
        "script_version": SCRIPT_VERSION,
        "source_id": source_id,
        "mapping_sha256": mapping_sha256,
        "max_rows_per_source": max_rows,
    }
    for key, value in expected.items():
        if checkpoint.get(key) != value:
            return False

    state = checkpoint.get("file_state") or {}
    current = file_state(resolved_path)
    return (
        state.get("resolved_path") == current["resolved_path"]
        and state.get("size_bytes") == current["size_bytes"]
        and state.get("mtime_ns") == current["mtime_ns"]
    )


def save_checkpoint(
    path: Path,
    *,
    source_id: str,
    mapping_sha256: str,
    resolved_path: Path,
    effective_relative_path: str,
    max_rows: int,
    result: dict[str, Any],
) -> None:
    payload = {
        "script_version": SCRIPT_VERSION,
        "source_id": source_id,
        "mapping_sha256": mapping_sha256,
        "max_rows_per_source": max_rows,
        "effective_relative_path": effective_relative_path,
        "file_state": file_state(resolved_path),
        "result": result,
    }
    write_json(path, payload)


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

NUMERIC_METRIC_FIELDS = [
    "rows_total",
    "source_non_null",
    "transform_attempted",
    "transform_success",
    "transform_failed",
    "transform_skipped",
    "target_non_null",
    "produced_values",
]


def merge_metric_rows(
    rows: Iterable[dict[str, Any]],
    group_fields: list[str],
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], dict[str, Any]] = {}

    for row in rows:
        key = tuple(str(row.get(field, "")) for field in group_fields)
        if key not in grouped:
            base = {field: row.get(field, "") for field in group_fields}
            for numeric in NUMERIC_METRIC_FIELDS:
                base[numeric] = 0
            base["_source_ids"] = set()
            base["_schema_ids"] = set()
            base["_source_fields"] = set()
            base["_semantic_concepts"] = set()
            base["_rule_ids"] = set()
            base["_decisions"] = set()
            grouped[key] = base

        target = grouped[key]
        for numeric in NUMERIC_METRIC_FIELDS:
            target[numeric] += int(row.get(numeric) or 0)

        for column, hidden in (
            ("source_id", "_source_ids"),
            ("schema_id", "_schema_ids"),
            ("source_field", "_source_fields"),
            ("semantic_concept", "_semantic_concepts"),
            ("rule_id", "_rule_ids"),
            ("decision", "_decisions"),
        ):
            value = str(row.get(column, "")).strip()
            if value:
                target[hidden].add(value)

    result: list[dict[str, Any]] = []
    for target in grouped.values():
        target["source_count"] = len(target.pop("_source_ids"))
        target["schema_count"] = len(target.pop("_schema_ids"))
        target["source_fields"] = "|".join(sorted(target.pop("_source_fields")))
        target["semantic_concepts"] = "|".join(sorted(target.pop("_semantic_concepts")))
        target["rule_ids"] = "|".join(sorted(target.pop("_rule_ids")))
        target["decisions"] = "|".join(sorted(target.pop("_decisions")))
        target["source_non_null_rate"] = rate_or_blank(
            target["source_non_null"], target["rows_total"]
        )
        target["success_rate"] = rate_or_blank(
            target["transform_success"], target["transform_attempted"]
        )
        target["target_non_null_rate"] = rate_or_blank(
            target["target_non_null"], target["rows_total"]
        )
        result.append(target)

    result.sort(key=lambda row: tuple(str(row.get(field, "")) for field in group_fields))
    return result


def merge_failures(
    rows: Iterable[dict[str, Any]],
    failure_sample_limit: int,
) -> list[dict[str, Any]]:
    group_fields = [
        "dataset_id",
        "dataset_name",
        "platform",
        "source_field",
        "semantic_concept",
        "canonical_entity",
        "canonical_field",
        "target_field",
        "transformation",
        "decision",
        "rule_id",
        "failure_reason",
    ]
    grouped: dict[tuple[str, ...], dict[str, Any]] = {}

    for row in rows:
        key = tuple(str(row.get(field, "")) for field in group_fields)
        target = grouped.setdefault(
            key,
            {
                **{field: row.get(field, "") for field in group_fields},
                "failure_count": 0,
                "source_ids": set(),
                "samples": [],
            },
        )
        target["failure_count"] += int(row.get("failure_count") or 0)
        source_id = str(row.get("source_id", "")).strip()
        if source_id:
            target["source_ids"].add(source_id)

        samples = [
            item.strip() for item in str(row.get("value_samples", "")).split(" || ") if item.strip()
        ]
        for sample in samples:
            if sample not in target["samples"] and len(target["samples"]) < failure_sample_limit:
                target["samples"].append(sample)

    output: list[dict[str, Any]] = []
    for target in grouped.values():
        output.append(
            {
                **{field: target[field] for field in group_fields},
                "failure_count": target["failure_count"],
                "source_count": len(target["source_ids"]),
                "value_samples": " || ".join(target["samples"]),
            }
        )
    output.sort(
        key=lambda row: (
            row["platform"],
            row["dataset_id"],
            row["target_field"],
            row["transformation"],
            row["failure_reason"],
        )
    )
    return output


def overall_counts(metric_rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    totals = dict.fromkeys(NUMERIC_METRIC_FIELDS, 0)
    for row in metric_rows:
        for field_name in NUMERIC_METRIC_FIELDS:
            totals[field_name] += int(row.get(field_name) or 0)

    totals["source_non_null_rate"] = pct(totals["source_non_null"], totals["rows_total"])
    totals["success_rate"] = pct(totals["transform_success"], totals["transform_attempted"])
    totals["target_non_null_rate"] = pct(totals["target_non_null"], totals["rows_total"])
    return totals


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

DATASET_COLUMNS = [
    "dataset_id",
    "dataset_name",
    "platform",
    "target_field",
    "canonical_entity",
    "canonical_field",
    "transformation",
    "source_count",
    "schema_count",
    "source_fields",
    "semantic_concepts",
    "rule_ids",
    "decisions",
    "rows_total",
    "source_non_null",
    "source_non_null_rate",
    "transform_attempted",
    "transform_success",
    "transform_failed",
    "transform_skipped",
    "success_rate",
    "target_non_null",
    "target_non_null_rate",
    "produced_values",
]

FIELD_COLUMNS = [
    "target_field",
    "canonical_entity",
    "canonical_field",
    "transformation",
    "source_count",
    "schema_count",
    "source_fields",
    "semantic_concepts",
    "rule_ids",
    "decisions",
    "rows_total",
    "source_non_null",
    "source_non_null_rate",
    "transform_attempted",
    "transform_success",
    "transform_failed",
    "transform_skipped",
    "success_rate",
    "target_non_null",
    "target_non_null_rate",
    "produced_values",
]

PLATFORM_COLUMNS = [
    "platform",
    "source_count",
    "schema_count",
    "source_fields",
    "semantic_concepts",
    "rule_ids",
    "decisions",
    "rows_total",
    "source_non_null",
    "source_non_null_rate",
    "transform_attempted",
    "transform_success",
    "transform_failed",
    "transform_skipped",
    "success_rate",
    "target_non_null",
    "target_non_null_rate",
    "produced_values",
]

FAILURE_COLUMNS = [
    "dataset_id",
    "dataset_name",
    "platform",
    "source_field",
    "semantic_concept",
    "canonical_entity",
    "canonical_field",
    "target_field",
    "transformation",
    "decision",
    "rule_id",
    "failure_reason",
    "failure_count",
    "source_count",
    "value_samples",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Executa as transformações do mapping canônico v1 sobre os valores "
            "reais dos datasets e produz métricas empíricas."
        )
    )
    parser.add_argument("--datasets-root", type=Path, default=DEFAULT_DATASETS_ROOT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--curation-overrides",
        type=Path,
        default=DEFAULT_OVERRIDES,
        help="Arquivo JSON opcional com redirecionamentos original -> curado.",
    )
    parser.add_argument(
        "--max-rows-per-source",
        type=int,
        default=0,
        help="0 processa todos os registros; valor >0 executa uma amostra por fonte.",
    )
    parser.add_argument(
        "--failure-samples",
        type=int,
        default=5,
        help="Máximo de exemplos distintos guardados por tipo de falha.",
    )
    parser.add_argument(
        "--progress-every",
        type=int,
        default=100000,
        help="Exibe progresso a cada N registros; 0 desativa.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Reutiliza checkpoints compatíveis já concluídos por fonte.",
    )
    parser.add_argument(
        "--only-platform",
        action="append",
        default=[],
        help="Pode ser repetido. Ex.: --only-platform INSTAGRAM",
    )
    parser.add_argument(
        "--only-dataset",
        action="append",
        default=[],
        help="Pode ser repetido para validar apenas datasets específicos.",
    )

    args = parser.parse_args()
    if args.max_rows_per_source < 0:
        parser.error("--max-rows-per-source deve ser >= 0.")
    if args.failure_samples < 0:
        parser.error("--failure-samples deve ser >= 0.")
    if args.progress_every < 0:
        parser.error("--progress-every deve ser >= 0.")
    return args


def validate_inputs(args: argparse.Namespace) -> None:
    for label, path in (
        ("datasets-root", args.datasets_root),
        ("report", args.report),
        ("mapping", args.mapping),
    ):
        if not path.exists():
            raise SystemExit(f"{label} não encontrado: {path}")


def main() -> None:
    args = parse_args()
    validate_inputs(args)

    repo_root = Path.cwd().resolve()
    datasets_root = args.datasets_root.resolve()
    report_path = args.report.resolve()
    mapping_path = args.mapping.resolve()
    output_dir = args.output_dir.resolve()

    report = json.loads(report_path.read_text(encoding="utf-8"))
    mapping_rows = load_mapping(mapping_path)
    exact_mapping, mapping_by_schema = mapping_index(mapping_rows)
    mapping_sha256 = sha256_file(mapping_path)
    overrides = load_path_overrides(
        args.curation_overrides.resolve()
        if args.curation_overrides and args.curation_overrides.exists()
        else None
    )

    datasets = report.get("logical_datasets")
    sources = report.get("sources")
    if not isinstance(datasets, list) or not isinstance(sources, list):
        raise RuntimeError("schema_report precisa conter logical_datasets e sources.")

    dataset_by_id = {
        str(dataset.get("dataset_id") or dataset.get("logical_dataset_id") or ""): dataset
        for dataset in datasets
    }

    only_platforms = {norm_platform(value) for value in args.only_platform if value.strip()}
    only_datasets = {value.strip() for value in args.only_dataset if value.strip()}

    selected_sources: list[dict[str, Any]] = []
    for source in sources:
        dataset = dataset_by_id.get(source_dataset_id(source))
        platform = source_platform(source, dataset)
        dataset_id = source_dataset_id(source)

        if only_platforms and platform not in only_platforms:
            continue
        if only_datasets and dataset_id not in only_datasets:
            continue
        selected_sources.append(source)

    if not selected_sources:
        raise RuntimeError("Nenhuma fonte corresponde aos filtros informados.")

    output_dir.mkdir(parents=True, exist_ok=True)

    all_metric_rows: list[dict[str, Any]] = []
    all_failure_rows: list[dict[str, Any]] = []
    source_summaries: list[dict[str, Any]] = []
    missing_sources: list[dict[str, str]] = []
    resumed_sources = 0
    processed_sources = 0

    print(
        f"Validação empírica v{SCRIPT_VERSION}: {len(selected_sources)} fontes selecionadas",
        flush=True,
    )

    for index, source in enumerate(selected_sources, start=1):
        source_id = str(source.get("source_id") or source.get("path") or "")
        dataset = dataset_by_id.get(source_dataset_id(source))
        platform = source_platform(source, dataset)
        source_path = str(source.get("path") or "")

        resolved_path, effective_relative_path = resolve_source_path(
            source_path,
            datasets_root,
            repo_root,
            overrides,
        )

        print(
            f"[{index}/{len(selected_sources)}] {platform} | {source_id}",
            flush=True,
        )

        if resolved_path is None:
            print(f"    ARQUIVO NÃO ENCONTRADO: {effective_relative_path}", flush=True)
            missing_sources.append(
                {
                    "source_id": source_id,
                    "dataset_id": source_dataset_id(source),
                    "platform": platform,
                    "reported_path": source_path,
                    "effective_path": effective_relative_path,
                }
            )
            continue

        mappings = mapping_for_source(
            source,
            dataset,
            exact_mapping,
            mapping_by_schema,
        )

        cp_path = checkpoint_path(output_dir, source_id)
        result: dict[str, Any] | None = None

        if args.resume and cp_path.exists():
            try:
                checkpoint = json.loads(cp_path.read_text(encoding="utf-8"))
                if checkpoint_compatible(
                    checkpoint,
                    source_id=source_id,
                    mapping_sha256=mapping_sha256,
                    resolved_path=resolved_path,
                    max_rows=args.max_rows_per_source,
                ):
                    result = checkpoint["result"]
                    resumed_sources += 1
                    print("    checkpoint reutilizado", flush=True)
            except Exception:
                result = None

        if result is None:
            try:
                result = process_source(
                    source,
                    dataset,
                    resolved_path,
                    mappings,
                    max_rows=args.max_rows_per_source,
                    failure_sample_limit=args.failure_samples,
                    progress_every=args.progress_every,
                )
            except Exception as exc:
                print(f"    ERRO DE LEITURA/PROCESSAMENTO: {exc}", flush=True)
                all_failure_rows.append(
                    {
                        "dataset_id": source_dataset_id(source),
                        "dataset_name": str((dataset or {}).get("name") or ""),
                        "platform": platform,
                        "source_id": source_id,
                        "schema_id": str(source.get("schema_id") or ""),
                        "source_field": "__reader__",
                        "semantic_concept": "",
                        "canonical_entity": "",
                        "canonical_field": "",
                        "target_field": "",
                        "transformation": "__reader__",
                        "decision": "",
                        "rule_id": "",
                        "failure_reason": f"source_processing_error:{type(exc).__name__}",
                        "failure_count": 1,
                        "value_samples": sample_text(exc),
                    }
                )
                source_summaries.append(
                    {
                        "source_id": source_id,
                        "dataset_id": source_dataset_id(source),
                        "platform": platform,
                        "rows_processed": 0,
                        "status": "error",
                    }
                )
                continue

            save_checkpoint(
                cp_path,
                source_id=source_id,
                mapping_sha256=mapping_sha256,
                resolved_path=resolved_path,
                effective_relative_path=effective_relative_path,
                max_rows=args.max_rows_per_source,
                result=result,
            )
            processed_sources += 1

        all_metric_rows.extend(result.get("metrics", []))
        all_failure_rows.extend(result.get("failures", []))
        source_summaries.append(
            {
                "source_id": source_id,
                "dataset_id": source_dataset_id(source),
                "platform": platform,
                "rows_processed": int(result.get("rows_processed") or 0),
                "status": "ok",
            }
        )

    dataset_rows = merge_metric_rows(
        all_metric_rows,
        [
            "dataset_id",
            "dataset_name",
            "platform",
            "target_field",
            "canonical_entity",
            "canonical_field",
            "transformation",
        ],
    )
    field_rows = merge_metric_rows(
        all_metric_rows,
        [
            "target_field",
            "canonical_entity",
            "canonical_field",
            "transformation",
        ],
    )
    platform_rows = merge_metric_rows(
        all_metric_rows,
        ["platform"],
    )
    failure_rows = merge_failures(all_failure_rows, args.failure_samples)

    write_csv(
        output_dir / "model_v1_empirical_dataset.csv",
        dataset_rows,
        DATASET_COLUMNS,
    )
    write_csv(
        output_dir / "model_v1_empirical_field.csv",
        field_rows,
        FIELD_COLUMNS,
    )
    write_csv(
        output_dir / "model_v1_empirical_platform.csv",
        platform_rows,
        PLATFORM_COLUMNS,
    )
    write_csv(
        output_dir / "model_v1_transformation_failures.csv",
        failure_rows,
        FAILURE_COLUMNS,
    )

    successful_sources = [item for item in source_summaries if item["status"] == "ok"]
    rows_processed_total = sum(int(item["rows_processed"]) for item in successful_sources)
    datasets_processed = {item["dataset_id"] for item in successful_sources if item["dataset_id"]}
    platforms_processed = {item["platform"] for item in successful_sources if item["platform"]}

    per_platform = {}
    for row in platform_rows:
        platform = row["platform"]
        per_platform[platform] = {
            "rows_total_transformation_context": int(row["rows_total"]),
            "source_non_null": int(row["source_non_null"]),
            "transform_attempted": int(row["transform_attempted"]),
            "transform_success": int(row["transform_success"]),
            "transform_failed": int(row["transform_failed"]),
            "transform_skipped": int(row["transform_skipped"]),
            "success_rate": (float(row["success_rate"]) if row["success_rate"] != "" else None),
            "target_non_null": int(row["target_non_null"]),
            "produced_values": int(row["produced_values"]),
        }

    summary = {
        "script_version": SCRIPT_VERSION,
        "mode": "sample" if args.max_rows_per_source > 0 else "full",
        "max_rows_per_source": args.max_rows_per_source,
        "mapping_sha256": mapping_sha256,
        "sources_selected": len(selected_sources),
        "sources_processed_or_resumed": len(successful_sources),
        "sources_processed_now": processed_sources,
        "sources_resumed": resumed_sources,
        "sources_missing": len(missing_sources),
        "sources_with_processing_error": sum(
            item["status"] == "error" for item in source_summaries
        ),
        "datasets_processed": len(datasets_processed),
        "platforms_processed": sorted(platforms_processed),
        "rows_processed_physical": rows_processed_total,
        "transformation_metrics": overall_counts(all_metric_rows),
        "failure_groups": len(failure_rows),
        "failure_events": sum(int(row["failure_count"]) for row in failure_rows),
        "path_overrides_loaded": len(overrides),
        "missing_sources": missing_sources,
        "platform_metrics": per_platform,
        "outputs": [
            str(output_dir / "model_v1_empirical_dataset.csv"),
            str(output_dir / "model_v1_empirical_field.csv"),
            str(output_dir / "model_v1_empirical_platform.csv"),
            str(output_dir / "model_v1_transformation_failures.csv"),
            str(output_dir / "model_v1_empirical_summary.json"),
        ],
        "metric_semantics": {
            "success_rate": "transform_success / transform_attempted",
            "null_source_policy": (
                "valores nulos/vazios não são tentativas nem falhas de transformação"
            ),
            "conditional_false_policy": ("constant_if_true falso é transform_skipped, não falha"),
            "structural_vs_empirical": (
                "este relatório mede valores reais; não substitui a cobertura estrutural"
            ),
        },
    }
    write_json(output_dir / "model_v1_empirical_summary.json", summary)

    print("\nValidação concluída.", flush=True)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
