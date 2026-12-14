#!/usr/bin/env python3
"""Valida, por registro, os requisitos finais de data e origem de Content."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import validate_model_v1_empirical as validator

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.models import SourceContext
from dataset_schema_profiler.harmonization.rules import RuleCatalog
from dataset_schema_profiler.harmonization.temporal import resolve_published_at

VERSION = "1.0.0"
DEFAULT_RULES = Path("config/model_v1_analysis_rules.json")
DEFAULT_OUTPUT = Path("work/requirements")
LINEAGES = (
    "source_timezone_aware",
    "provenance_recovered",
    "utc_convention",
    "unusable",
)


def write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def context_for(source: dict[str, Any], dataset: dict[str, Any] | None) -> dict[str, Any]:
    content_kind, content_kinds = validator.source_content_context(source, dataset)
    return {
        "platform": validator.source_platform(source, dataset),
        "content_kind": content_kind,
        "content_kinds": content_kinds,
        "source_id": str(source.get("source_id") or ""),
        "schema_id": str(source.get("schema_id") or ""),
    }


def mapped_value(
    mapping: dict[str, str],
    record: dict[str, Any],
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
) -> Any:
    field = mapping["source_field"].strip()
    if field.startswith("__"):
        return validator.metadata_value(field, source, dataset)
    return record.get(field)


def transformed_fields(
    record: dict[str, Any],
    mappings: list[dict[str, str]],
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
    entity: str,
    allowed_fields: set[str],
    context: dict[str, Any],
) -> set[str]:
    fields: set[str] = set()
    for mapping in mappings:
        if mapping["canonical_entity"] != entity:
            continue
        if mapping["canonical_field"] not in allowed_fields:
            continue
        value = mapped_value(mapping, record, source, dataset)
        if validator.is_nullish(value):
            continue
        result = validator.apply_transformation(mapping["transformation"], value, context)
        if result.status == "success" and result.values:
            fields.add(mapping["canonical_field"])
    return fields


def process_task(task: dict[str, Any]) -> dict[str, Any]:
    source = task["source"]
    dataset = task["dataset"]
    mappings = task["mappings"]
    schema_id = str(source.get("schema_id") or "")
    context = context_for(source, dataset)
    source_context = SourceContext(
        source_id=str(source.get("source_id") or source.get("path") or ""),
        dataset_id=validator.source_dataset_id(source),
        schema_id=schema_id,
        platform=context["platform"],
        content_kind=context["content_kind"],
        content_kinds=tuple(context["content_kinds"]),
        source_path=Path(task["path"]),
    )
    catalog = RuleCatalog(Path(task["mapping_path"]), Path(task["rules_path"]))
    compiled = catalog.for_context(source_context)
    counts: Counter[str] = Counter()
    temporal_fields: Counter[tuple[str, str]] = Counter()
    reader = validator.SourceReadStats()

    for row_number, record in validator.iter_source_records(Path(task["path"]), source, reader):
        counts["rows"] += 1
        temporal = resolve_published_at(
            record, source_context.at_row(row_number), compiled, catalog
        )
        lineage, source_field = temporal.lineage, temporal.source_field
        counts[f"temporal_{lineage}"] += 1
        temporal_fields[(lineage, source_field)] += 1

        author_fields = transformed_fields(
            record,
            mappings,
            source,
            dataset,
            "Author",
            {"external_id", "username"},
            context,
        )
        container_fields = transformed_fields(
            record,
            mappings,
            source,
            dataset,
            "Container",
            {"external_id", "name", "platform", "type"},
            context,
        )
        author_ok = bool(author_fields & {"external_id", "username"})
        container_ok = (
            bool(container_fields & {"external_id", "name"})
            and "platform" in container_fields
            and "type" in container_fields
        )
        if author_ok and container_ok:
            counts["origin_both"] += 1
        elif author_ok:
            counts["origin_author_only"] += 1
        elif container_ok:
            counts["origin_container_only"] += 1
        else:
            counts["origin_none"] += 1
            if lineage == "unusable":
                counts["temporal_unusable_and_origin_none"] += 1

    return {
        "source_id": str(source.get("source_id") or source.get("path") or ""),
        "dataset_id": validator.source_dataset_id(source),
        "dataset_name": str(
            (dataset or {}).get("name") or source.get("logical_dataset_name") or ""
        ),
        "platform": context["platform"],
        "schema_id": schema_id,
        "counts": dict(counts),
        "temporal_fields": [
            {"lineage": key[0], "source_field": key[1], "records": value}
            for key, value in sorted(temporal_fields.items())
        ],
        "reader_issues": dict(reader.issues),
    }


def aggregate(results: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
    for result in results:
        key = tuple(str(result[field]) for field in keys)
        grouped[key].update(result["counts"])
    rows = []
    for key, counts in sorted(grouped.items()):
        row = dict(zip(keys, key, strict=True))
        row.update(counts)
        rows.append(row)
    return rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--datasets-root", type=Path, default=validator.DEFAULT_DATASETS_ROOT)
    parser.add_argument("--report", type=Path, default=validator.DEFAULT_REPORT)
    parser.add_argument("--mapping", type=Path, default=validator.DEFAULT_MAPPING)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--curation-overrides", type=Path, default=validator.DEFAULT_OVERRIDES)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--only-platform", action="append", default=[])
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    mappings = validator.load_mapping(args.mapping)
    exact, by_schema = validator.mapping_index(mappings)
    datasets = {
        str(item.get("dataset_id") or item.get("logical_dataset_id") or ""): item
        for item in report["logical_datasets"]
    }
    overrides = validator.load_path_overrides(
        args.curation_overrides if args.curation_overrides.exists() else None
    )
    selected = {validator.norm_platform(value) for value in args.only_platform}
    tasks = []
    missing = []
    repo_root = Path.cwd().resolve()
    for source in report["sources"]:
        dataset = datasets.get(validator.source_dataset_id(source))
        platform = validator.source_platform(source, dataset)
        if selected and platform not in selected:
            continue
        path, effective = validator.resolve_source_path(
            str(source.get("path") or ""),
            args.datasets_root.resolve(),
            repo_root,
            overrides,
        )
        if path is None:
            missing.append(str(effective))
            continue
        tasks.append(
            {
                "source": source,
                "dataset": dataset,
                "path": str(path),
                "mappings": validator.mapping_for_source(source, dataset, exact, by_schema),
                "mapping_path": str(args.mapping.resolve()),
                "rules_path": str(args.rules.resolve()),
            }
        )

    results = []
    with ProcessPoolExecutor(max_workers=max(1, args.workers)) as executor:
        futures = {executor.submit(process_task, task): task for task in tasks}
        for index, future in enumerate(as_completed(futures), start=1):
            result = future.result()
            results.append(result)
            print(f"[{index}/{len(tasks)}] {result['source_id']}", flush=True)

    source_rows = aggregate(
        results, ("platform", "schema_id", "dataset_id", "dataset_name", "source_id")
    )
    columns = [
        "platform",
        "schema_id",
        "dataset_id",
        "dataset_name",
        "source_id",
        "rows",
        *(f"temporal_{lineage}" for lineage in LINEAGES),
        "origin_author_only",
        "origin_container_only",
        "origin_both",
        "origin_none",
        "temporal_unusable_and_origin_none",
    ]
    output = args.output_dir
    write_csv(output / "canonical_requirements_by_source.csv", source_rows, columns)
    write_csv(
        output / "canonical_requirements_by_schema.csv",
        aggregate(results, ("platform", "schema_id")),
        columns[:2] + columns[5:],
    )
    write_csv(
        output / "canonical_requirements_by_platform.csv",
        aggregate(results, ("platform",)),
        columns[:1] + columns[5:],
    )

    temporal_rows = []
    for result in results:
        for row in result["temporal_fields"]:
            temporal_rows.append(
                {
                    "platform": result["platform"],
                    "schema_id": result["schema_id"],
                    "dataset_id": result["dataset_id"],
                    "dataset_name": result["dataset_name"],
                    **row,
                }
            )
    write_csv(
        output / "published_at_lineage.csv",
        temporal_rows,
        [
            "platform",
            "schema_id",
            "dataset_id",
            "dataset_name",
            "source_field",
            "lineage",
            "records",
        ],
    )

    total = Counter()
    for result in results:
        total.update(result["counts"])
    payload = {
        "version": VERSION,
        "mapping_sha256": hashlib.sha256(args.mapping.read_bytes()).hexdigest(),
        "rules_sha256": hashlib.sha256(args.rules.read_bytes()).hexdigest(),
        "sources_processed": len(results),
        "sources_missing": missing,
        "totals": dict(total),
        "definitions": {
            "source_timezone_aware": (
                "timestamp selecionado já trazia offset, zona explícita ou semântica Unix epoch"
            ),
            "provenance_recovered": (
                "timezone anexado sem deslocar o relógio por regra de proveniência direta"
            ),
            "utc_convention": (
                "UTC anexado sem deslocar o relógio; convenção operacional, não verdade histórica"
            ),
            "unusable": "nenhum candidato semântico válido pôde ser materializado",
            "origin_none": (
                "nem Author com identidade mínima nem Container válido pôde ser materializado"
            ),
        },
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "canonical_requirements_summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
