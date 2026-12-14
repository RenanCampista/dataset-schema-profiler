#!/usr/bin/env python3
"""Executa harmonização integral sem persistir conteúdos nem chamar a API."""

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.rules import RuleCatalog
from dataset_schema_profiler.harmonization.transformer import Harmonizer
from dataset_schema_profiler.sources.catalog import SourceCatalog, SourceSpec
from dataset_schema_profiler.sources.readers import SourceReadStats

VERSION = "1.1.0"
DEFAULT_REPORT = Path("reports/schema/schema_report_v0.2.3.json")
DEFAULT_MAPPING = Path("analysis/canonical/model_v1_mapping.csv")
DEFAULT_RULES = Path("config/model_v1_analysis_rules.json")
DEFAULT_OVERRIDES = Path("config/curation_overrides.json")
DEFAULT_OUTPUT = Path("work/harmonization")
REASONS = (
    "missing_published_at",
    "missing_origin",
    "invalid_required_value",
    "unresolved_collision",
    "invalid_aggregate",
)
QUARANTINE_COLUMNS = ("source_id", "dataset_id", "schema_id", "platform", "row_number", "reasons")
_HARMONIZER: Harmonizer | None = None


def initialize_worker(mapping_path: str, rules_path: str) -> None:
    global _HARMONIZER
    _HARMONIZER = Harmonizer(RuleCatalog(Path(mapping_path), Path(rules_path)))


def source_key(spec: SourceSpec) -> str:
    return hashlib.sha256(spec.context.source_id.encode("utf-8")).hexdigest()[:16]


def source_state(
    spec: SourceSpec,
    mapping_hash: str,
    rules_hash: str,
    overrides_hash: str,
    implementation_hash: str,
    limit: int,
) -> dict[str, Any]:
    stat = spec.context.source_path.stat()
    return {
        "version": VERSION,
        "source_id": spec.context.source_id,
        "file_size": stat.st_size,
        "file_mtime_ns": stat.st_mtime_ns,
        "mapping_sha256": mapping_hash,
        "rules_sha256": rules_hash,
        "overrides_sha256": overrides_hash,
        "implementation_sha256": implementation_hash,
        "effective_path": spec.effective_path,
        "max_rows_per_source": limit,
    }


def process_source(  # noqa: C901
    spec: SourceSpec,
    output_dir: Path,
    state: dict[str, Any],
    sample_limit: int,
) -> dict[str, Any]:
    if _HARMONIZER is None:
        raise RuntimeError("Harmonizer não inicializado no worker")
    key = source_key(spec)
    partial = output_dir / "_quarantine" / f"{key}.csv"
    error_path = output_dir / "_errors" / f"{key}.csv"
    partial.parent.mkdir(parents=True, exist_ok=True)
    error_path.parent.mkdir(parents=True, exist_ok=True)
    counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()
    reason_combinations: Counter[str] = Counter()
    issue_counts: Counter[tuple[str, str]] = Counter()
    samples: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    reader_stats = SourceReadStats()

    with (
        partial.open("w", encoding="utf-8", newline="") as handle,
        error_path.open("w", encoding="utf-8", newline="") as error_handle,
    ):
        writer = csv.DictWriter(handle, fieldnames=QUARANTINE_COLUMNS)
        error_writer = csv.DictWriter(error_handle, fieldnames=QUARANTINE_COLUMNS)
        writer.writeheader()
        error_writer.writeheader()
        for context, record in spec.records(reader_stats):
            result = _HARMONIZER.transform(record, context)
            counts["total_read"] += 1
            counts[result.status.value.lower()] += 1
            canonical = result.canonical_record
            if canonical is not None:
                counts["author_materialized"] += canonical.author is not None
                counts["container_materialized"] += canonical.container_candidate is not None
                counts["group_materialized"] += bool(
                    canonical.container_candidate
                    and canonical.container_candidate.get("type") == "GROUP"
                )
                counts["content_external_id_present"] += bool(canonical.content.get("external_id"))
                counts["records_with_media"] += bool(canonical.media)
                counts["media_items"] += len(canonical.media)
            if result.status.value == "QUARANTINED":
                reason_combinations["|".join(sorted(result.reasons))] += 1
                for reason in result.reasons:
                    reason_counts[reason] += 1
                writer.writerow(
                    {
                        "source_id": context.source_id,
                        "dataset_id": context.dataset_id,
                        "schema_id": context.schema_id,
                        "platform": context.platform,
                        "row_number": context.row_number,
                        "reasons": "|".join(sorted(result.reasons)),
                    }
                )
            elif result.status.value == "ERROR":
                error_writer.writerow(
                    {
                        "source_id": context.source_id,
                        "dataset_id": context.dataset_id,
                        "schema_id": context.schema_id,
                        "platform": context.platform,
                        "row_number": context.row_number,
                        "reasons": "|".join(sorted(result.reasons)),
                    }
                )
            for issue in result.issues:
                issue_key = (issue.code, issue.target)
                issue_counts[issue_key] += 1
                if len(samples[issue_key]) < sample_limit:
                    samples[issue_key].append(
                        {
                            "row_number": context.row_number,
                            "source_field": issue.source_field,
                            "detail": issue.detail[:200],
                        }
                    )
            if (
                state["max_rows_per_source"]
                and counts["total_read"] >= state["max_rows_per_source"]
            ):
                break

    for reason, value in reader_stats.issues.items():
        issue_counts[(reason, "__reader__")] += value
        samples[(reason, "__reader__")].extend(
            {"row_number": "", "source_field": "", "detail": item}
            for item in reader_stats.samples.get(reason, [])[:sample_limit]
        )
    payload = {
        "state": state,
        "source_id": spec.context.source_id,
        "dataset_id": spec.context.dataset_id,
        "dataset_name": spec.context.dataset_name,
        "schema_id": spec.context.schema_id,
        "platform": spec.context.platform,
        "effective_path": spec.effective_path,
        "counts": dict(counts),
        "reasons": dict(reason_counts),
        "reason_combinations": dict(reason_combinations),
        "issues": [
            {
                "code": code,
                "target": target,
                "count": count,
                "samples": samples[(code, target)],
            }
            for (code, target), count in sorted(issue_counts.items())
        ],
        "quarantine_path": str(partial),
        "error_path": str(error_path),
    }
    checkpoint = output_dir / "_checkpoints" / f"{key}.json"
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    temporary = checkpoint.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(checkpoint)
    return payload


def write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def aggregate(rows: list[dict[str, Any]], keys: tuple[str, ...]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, ...], Counter[str]] = defaultdict(Counter)
    for row in rows:
        key = tuple(str(row[field]) for field in keys)
        grouped[key].update(row["counts"])
        grouped[key].update({f"reason_{name}": value for name, value in row["reasons"].items()})
    return [
        {**dict(zip(keys, key, strict=True)), **counts} for key, counts in sorted(grouped.items())
    ]


def finish(
    results: list[dict[str, Any]],
    output_dir: Path,
    mapping_hash: str,
    rules_hash: str,
    override_count: int,
) -> dict[str, Any]:
    source_rows = aggregate(
        results, ("platform", "schema_id", "dataset_id", "dataset_name", "source_id")
    )
    columns = [
        "platform",
        "schema_id",
        "dataset_id",
        "dataset_name",
        "source_id",
        "total_read",
        "importable",
        "quarantined",
        "error",
        "author_materialized",
        "container_materialized",
        "group_materialized",
        "content_external_id_present",
        "records_with_media",
        "media_items",
        *(f"reason_{reason}" for reason in REASONS),
        "reason_other",
    ]
    write_csv(output_dir / "harmonization_by_source.csv", source_rows, columns)
    write_csv(
        output_dir / "harmonization_by_schema.csv",
        aggregate(results, ("platform", "schema_id")),
        columns[:2] + columns[5:],
    )
    write_csv(
        output_dir / "harmonization_by_platform.csv",
        aggregate(results, ("platform",)),
        columns[:1] + columns[5:],
    )

    totals: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    combinations: Counter[str] = Counter()
    quarantine_rows = []
    issue_rows = []
    for result in results:
        totals.update(result["counts"])
        reasons.update(result["reasons"])
        combinations.update(result["reason_combinations"])
        for reason, count in result["reasons"].items():
            quarantine_rows.append(
                {
                    "platform": result["platform"],
                    "schema_id": result["schema_id"],
                    "dataset_id": result["dataset_id"],
                    "source_id": result["source_id"],
                    "reason": reason,
                    "records": count,
                }
            )
        for issue in result["issues"]:
            issue_rows.append(
                {
                    "platform": result["platform"],
                    "schema_id": result["schema_id"],
                    "dataset_id": result["dataset_id"],
                    "source_id": result["source_id"],
                    **issue,
                    "samples": json.dumps(issue["samples"], ensure_ascii=False),
                }
            )
    write_csv(
        output_dir / "quarantine_summary.csv",
        quarantine_rows,
        ["platform", "schema_id", "dataset_id", "source_id", "reason", "records"],
    )
    write_csv(
        output_dir / "issue_summary.csv",
        issue_rows,
        ["platform", "schema_id", "dataset_id", "source_id", "code", "target", "count", "samples"],
    )
    for name, key in (
        ("quarantine_records.csv", "quarantine_path"),
        ("error_records.csv", "error_path"),
    ):
        with (output_dir / name).open("w", encoding="utf-8", newline="") as merged:
            writer = csv.writer(merged)
            writer.writerow(QUARANTINE_COLUMNS)
            for result in sorted(results, key=lambda item: item["source_id"]):
                with Path(result[key]).open("r", encoding="utf-8", newline="") as handle:
                    reader = csv.reader(handle)
                    next(reader)
                    writer.writerows(reader)

    summary = {
        "version": VERSION,
        "sources_processed": len(results),
        "sources_missing": [],
        "overrides_effective": override_count,
        "mapping_sha256": mapping_hash,
        "rules_sha256": rules_hash,
        "totals": dict(totals),
        "importable_percent": round(totals["importable"] / totals["total_read"] * 100, 6)
        if totals["total_read"]
        else 0,
        "quarantine_reasons": dict(reasons),
        "quarantine_reason_combinations": dict(combinations),
    }
    (output_dir / "harmonization_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--datasets-root", type=Path, default=Path("datasets"))
    parser.add_argument("--mapping", type=Path, default=DEFAULT_MAPPING)
    parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)
    parser.add_argument("--curation-overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-rows-per-source", type=int, default=0)
    parser.add_argument("--sample-limit", type=int, default=3)
    parser.add_argument("--only-platform", action="append", default=[])
    parser.add_argument("--source-id", action="append", default=[])
    parser.add_argument("--schema-id", action="append", default=[])
    parser.add_argument("--resume", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    catalog = SourceCatalog(args.report, args.datasets_root, args.curation_overrides)
    platforms = {item.upper() for item in args.only_platform}
    specs = catalog.sources(platforms=platforms or None)
    if args.source_id:
        selected = set(args.source_id)
        specs = [spec for spec in specs if spec.context.source_id in selected]
    if args.schema_id:
        selected_schemas = set(args.schema_id)
        specs = [spec for spec in specs if spec.context.schema_id in selected_schemas]
    if not specs:
        raise RuntimeError("Nenhuma fonte selecionada")
    mapping_hash = hashlib.sha256(args.mapping.read_bytes()).hexdigest()
    rules_hash = hashlib.sha256(args.rules.read_bytes()).hexdigest()
    overrides_hash = hashlib.sha256(args.curation_overrides.read_bytes()).hexdigest()
    package_root = Path(__file__).resolve().parents[1] / "src" / "dataset_schema_profiler"
    implementation_hash = hashlib.sha256(
        b"".join(path.read_bytes() for path in sorted(package_root.rglob("*.py")))
    ).hexdigest()
    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    results = []
    pending = []
    for spec in specs:
        state = source_state(
            spec,
            mapping_hash,
            rules_hash,
            overrides_hash,
            implementation_hash,
            args.max_rows_per_source,
        )
        checkpoint = output / "_checkpoints" / f"{source_key(spec)}.json"
        if args.resume and checkpoint.exists():
            saved = json.loads(checkpoint.read_text(encoding="utf-8"))
            if (
                saved.get("state") == state
                and Path(saved["quarantine_path"]).exists()
                and Path(saved["error_path"]).exists()
            ):
                results.append(saved)
                continue
        pending.append((spec, state))

    with ProcessPoolExecutor(
        max_workers=max(1, args.workers),
        initializer=initialize_worker,
        initargs=(str(args.mapping.resolve()), str(args.rules.resolve())),
    ) as executor:
        futures = {
            executor.submit(process_source, spec, output, state, args.sample_limit): spec
            for spec, state in pending
        }
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            print(f"[{len(results)}/{len(specs)}] {result['source_id']}", flush=True)

    summary = finish(results, output, mapping_hash, rules_hash, len(catalog.overrides))
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
