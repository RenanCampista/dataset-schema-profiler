from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


def normalize_field_name(value: str) -> str:
    return value.strip().lower()


def classify_coverage(percent: float) -> str:
    if percent == 0:
        return "ausente"
    if percent < 5:
        return "muito raro"
    if percent < 20:
        return "raro"
    if percent < 50:
        return "moderado"
    if percent < 80:
        return "comum"
    return "muito comum"


def load_report(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def get_sources(report: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Tenta localizar a lista de fontes no schema_report.

    Ajuste esta função caso a chave usada pelo seu relatório seja diferente.
    """
    for key in (
        "sources",
        "files",
        "datasets",
        "analyzed_sources",
    ):
        value = report.get(key)

        if isinstance(value, list):
            return value

    raise RuntimeError("Não foi possível localizar a lista de fontes no schema report.")


def get_schema_id(source: dict[str, Any]) -> str | None:
    return source.get("schema_id") or source.get("exact_schema_id") or source.get("schema")


def get_platform(source: dict[str, Any]) -> str:
    return str(source.get("platform_hint") or source.get("platform") or "UNKNOWN")


def get_logical_dataset_id(source: dict[str, Any]) -> str:
    """
    Prioriza o identificador lógico do dataset.

    Isso é importante para não contar as 20 partes do Twitter
    como 20 datasets diferentes.
    """
    return str(
        source.get("logical_dataset_id")
        or source.get("dataset_id")
        or source.get("logical_dataset")
        or source.get("source_path")
        or source.get("path")
        or source.get("file")
        or source.get("filename")
        or id(source)
    )


def extract_field_names(source: dict[str, Any]) -> set[str]:
    """
    Obtém os nomes dos campos do registro do schema report.
    """

    candidates = (
        source.get("normalized_headers"),
        source.get("raw_headers"),
        source.get("fields"),
        source.get("field_names"),
        source.get("columns"),
        source.get("schema_fields"),
    )

    for value in candidates:
        if isinstance(value, list):
            result = set()

            for item in value:
                if isinstance(item, str):
                    result.add(normalize_field_name(item))

                elif isinstance(item, dict):
                    name = item.get("name") or item.get("field") or item.get("source_field")

                    if name:
                        result.add(normalize_field_name(str(name)))

            if result:
                return result

    return set()


def analyze(
    report: dict[str, Any],
    requested_fields: list[str],
) -> dict[str, Any]:
    sources = get_sources(report)

    targets = {normalize_field_name(field) for field in requested_fields}

    all_datasets: set[str] = set()
    matching_datasets: set[str] = set()

    all_schemas: set[str] = set()
    matching_schemas: set[str] = set()

    matching_sources = []
    platforms = Counter()

    field_hits_by_dataset: dict[str, set[str]] = defaultdict(set)
    field_hits_by_schema: dict[str, set[str]] = defaultdict(set)

    for source in sources:
        fields = extract_field_names(source)

        dataset_id = get_logical_dataset_id(source)
        schema_id = get_schema_id(source)
        platform = get_platform(source)

        all_datasets.add(dataset_id)

        if schema_id:
            all_schemas.add(schema_id)

        matched = fields.intersection(targets)

        if not matched:
            continue

        matching_datasets.add(dataset_id)

        if schema_id:
            matching_schemas.add(schema_id)

        platforms[platform] += 1

        field_hits_by_dataset[dataset_id].update(matched)

        if schema_id:
            field_hits_by_schema[schema_id].update(matched)

        matching_sources.append(
            {
                "dataset_id": dataset_id,
                "schema_id": schema_id,
                "platform": platform,
                "matched_fields": sorted(matched),
                "path": (
                    source.get("source_path")
                    or source.get("path")
                    or source.get("file")
                    or source.get("filename")
                ),
            }
        )

    total_datasets = len(all_datasets)
    total_schemas = len(all_schemas)

    dataset_count = len(matching_datasets)
    schema_count = len(matching_schemas)

    dataset_percent = dataset_count / total_datasets * 100 if total_datasets else 0

    schema_percent = schema_count / total_schemas * 100 if total_schemas else 0

    return {
        "requested_fields": sorted(targets),
        "datasets": {
            "matching": dataset_count,
            "total": total_datasets,
            "percent": dataset_percent,
            "classification": classify_coverage(dataset_percent),
        },
        "schemas": {
            "matching": schema_count,
            "total": total_schemas,
            "percent": schema_percent,
            "classification": classify_coverage(schema_percent),
        },
        "platforms": dict(platforms),
        "matching_sources": matching_sources,
    }


def print_result(result: dict[str, Any]) -> None:
    print()
    print("=" * 70)
    print("COBERTURA DE CAMPOS")
    print("=" * 70)

    print(
        "Campos considerados:",
        ", ".join(result["requested_fields"]),
    )

    datasets = result["datasets"]

    print()
    print("Datasets lógicos")
    print(f"  {datasets['matching']} / {datasets['total']}")
    print(f"  Cobertura: {datasets['percent']:.2f}%")
    print(f"  Classificação: {datasets['classification']}")

    schemas = result["schemas"]

    print()
    print("Schemas")
    print(f"  {schemas['matching']} / {schemas['total']}")
    print(f"  Cobertura: {schemas['percent']:.2f}%")
    print(f"  Classificação: {schemas['classification']}")

    print()
    print("Plataformas")

    if result["platforms"]:
        for platform, count in sorted(result["platforms"].items()):
            print(f"  {platform}: {count} fonte(s)")
    else:
        print("  Nenhuma ocorrência.")

    print()
    print("Fontes correspondentes")

    for source in result["matching_sources"]:
        print(
            f"  [{source['platform']}] "
            f"{source['schema_id']} | "
            f"{source['path']} | "
            f"{', '.join(source['matched_fields'])}"
        )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Calcula a cobertura de um campo ou conjunto de aliases nos datasets e schemas."
        )
    )

    parser.add_argument(
        "report",
        type=Path,
        help="Caminho para schema_report JSON.",
    )

    group = parser.add_mutually_exclusive_group(required=True)

    group.add_argument(
        "--field",
        help="Um único nome de campo.",
    )

    group.add_argument(
        "--fields",
        nargs="+",
        help=("Vários nomes físicos tratados como aliases do mesmo conceito."),
    )

    args = parser.parse_args()

    fields = [args.field] if args.field else args.fields

    report = load_report(args.report)
    result = analyze(report, fields)

    print_result(result)


if __name__ == "__main__":
    main()
