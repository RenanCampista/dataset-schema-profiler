"""Curadoria de cabeçalhos repetidos para conjuntos lógicos selecionados."""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

DEFAULT_DATASETS_ROOT = Path("datasets")
DEFAULT_REPORT = Path("reports/schema/schema_report_v0.2.3.json")
DEFAULT_OVERRIDES = Path("config/curation_overrides.json")
DEFAULT_REPORT_OUT = Path("work/curation/twitter_repeated_headers_report.csv")
DEFAULT_OVERRIDE_FRAGMENT = Path("work/curation/twitter_repeated_headers_overrides.json")


ORIGINAL_KEYS = {
    "original",
    "source",
    "source_path",
    "original_path",
    "raw_path",
    "identity_path",
    "path",
}
CURATED_KEYS = {
    "curated",
    "curated_path",
    "replacement",
    "replacement_path",
    "selected",
    "selected_path",
    "analysis_path",
    "effective_path",
}

ENCODINGS = ("utf-8-sig", "utf-8", "cp1252", "latin-1")
DELIMITERS = (",", ";", "\t", "|")


def normalize_cell(value: Any) -> str:
    text = str(value if value is not None else "").strip()
    text = re.sub(r"\s+", " ", text)
    return text.casefold()


def row_matches_header(row: list[str], header: list[str]) -> bool:
    if len(row) != len(header):
        return False
    return [normalize_cell(v) for v in row] == [normalize_cell(v) for v in header]


def source_dataset_id(source: dict[str, Any]) -> str:
    return str(source.get("logical_dataset_id") or source.get("dataset_id") or "")


def source_id(source: dict[str, Any]) -> str:
    return str(source.get("source_id") or source.get("path") or "")


def looks_like_data_path(value: str) -> bool:
    lower = value.lower()
    return (
        "/" in value
        or "\\" in value
        or lower.endswith((".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json", ".jsonl", ".ndjson"))
    )


def collect_override_pairs(node: Any, output: dict[str, str]) -> None:
    """Mesma estratégia permissiva usada pelo validador empírico."""
    if isinstance(node, dict):
        lower = {str(k).lower(): v for k, v in node.items()}

        original = next(
            (lower[k] for k in ORIGINAL_KEYS if k in lower and isinstance(lower[k], str)),
            None,
        )
        curated = next(
            (lower[k] for k in CURATED_KEYS if k in lower and isinstance(lower[k], str)),
            None,
        )
        if original and curated:
            output[Path(original).as_posix()] = Path(curated).as_posix()

        for key, value in node.items():
            if (
                isinstance(key, str)
                and isinstance(value, str)
                and looks_like_data_path(key)
                and looks_like_data_path(value)
            ):
                output[Path(key).as_posix()] = Path(value).as_posix()

        for value in node.values():
            collect_override_pairs(value, output)

    elif isinstance(node, list):
        for value in node:
            collect_override_pairs(value, output)


def load_override_payload(path: Path) -> Any:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_override_pairs(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    payload = load_override_payload(path)
    result: dict[str, str] = {}
    collect_override_pairs(payload, result)
    return result


def resolve_existing_path(
    relative: str,
    datasets_root: Path,
    repo_root: Path,
) -> Path | None:
    raw = Path(relative)
    candidates: list[Path] = []

    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.append(datasets_root / raw)
        candidates.append(repo_root / raw)

        parts = raw.parts
        if parts and parts[0].lower() == datasets_root.name.lower():
            candidates.append(datasets_root / Path(*parts[1:]))

    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return None


def resolve_effective_source(
    original_relative: str,
    datasets_root: Path,
    repo_root: Path,
    overrides: dict[str, str],
) -> tuple[Path | None, str]:
    normalized = Path(original_relative).as_posix()
    effective = overrides.get(normalized, normalized)
    resolved = resolve_existing_path(effective, datasets_root, repo_root)
    return resolved, effective


def decode_sample(raw: bytes) -> tuple[str, str]:
    for encoding in ENCODINGS:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def delimiter_score(sample: str, delimiter: str) -> tuple[float, int]:
    try:
        reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
        widths: list[int] = []
        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            widths.append(len(row))
            if len(widths) >= 30:
                break
        if not widths:
            return 0.0, 0

        frequencies: dict[int, int] = {}
        for width in widths:
            frequencies[width] = frequencies.get(width, 0) + 1
        mode_width, frequency = max(frequencies.items(), key=lambda item: (item[1], item[0]))
        consistency = frequency / len(widths)
        return consistency * 1000 + min(mode_width, 200), mode_width
    except csv.Error:
        return 0.0, 0


def detect_csv_format(path: Path) -> tuple[str, str]:
    with path.open("rb") as handle:
        raw = handle.read(128 * 1024)
    sample, encoding = decode_sample(raw)

    if path.suffix.lower() == ".tsv":
        return encoding, "\t"

    scored = [(delimiter, *delimiter_score(sample, delimiter)) for delimiter in DELIMITERS]
    delimiter, score, _ = max(scored, key=lambda item: item[1])
    if score <= 0:
        delimiter = ","
    return encoding, delimiter


def choose_header_row(rows: list[list[str]]) -> int:
    """
    Mesmo princípio conservador do profiler: prefere a primeira linha,
    exceto quando há forte evidência de preâmbulo.
    """
    if not rows:
        return 0

    counts = [sum(1 for cell in row if str(cell).strip()) for row in rows]
    first_count = counts[0]
    max_count = max(counts)

    if first_count >= 2 and first_count >= max_count * 0.75:
        return 0

    minimum_expected = max(2, int(max_count * 0.75))
    if max_count >= max(3, first_count * 2):
        for index, count in enumerate(counts):
            if count >= minimum_expected:
                return index
    return 0


def inspect_header(
    path: Path,
    encoding: str,
    delimiter: str,
) -> tuple[int, list[str]]:
    preview: list[list[str]] = []
    with path.open(
        "r",
        encoding=encoding,
        newline="",
        errors="replace",
    ) as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            preview.append(row)
            if len(preview) >= 20:
                break

    if not preview:
        raise RuntimeError("arquivo vazio ou sem linhas legíveis")

    header_index = choose_header_row(preview)
    return header_index, preview[header_index]


def curated_relative_path(original_relative: str) -> str:
    original = Path(original_relative)
    suffix = original.suffix or ".csv"
    name = f"{original.stem}_repeated_headers_curated{suffix}"
    return (original.parent / "curated" / name).as_posix()


def curate_csv(
    input_path: Path,
    output_path: Path,
    *,
    encoding: str,
    delimiter: str,
    header_row: int,
    header: list[str],
) -> dict[str, int]:
    output_path.parent.mkdir(parents=True, exist_ok=True)

    rows_before_header = 0
    data_rows_kept = 0
    repeated_headers_removed = 0
    empty_rows_kept = 0

    with (
        input_path.open(
            "r",
            encoding=encoding,
            newline="",
            errors="replace",
        ) as src,
        output_path.open(
            "w",
            encoding="utf-8",
            newline="",
        ) as dst,
    ):
        reader = csv.reader(src, delimiter=delimiter)
        writer = csv.writer(dst, delimiter=delimiter)

        non_empty_seen = -1
        header_written = False

        for row in reader:
            is_empty = not any(str(cell).strip() for cell in row)

            if not header_written:
                if is_empty:
                    # preserva linhas vazias de preâmbulo, embora sejam raras
                    writer.writerow(row)
                    continue

                non_empty_seen += 1
                if non_empty_seen < header_row:
                    writer.writerow(row)
                    rows_before_header += 1
                    continue

                # Linha de header oficial
                writer.writerow(row)
                header_written = True
                continue

            if is_empty:
                writer.writerow(row)
                empty_rows_kept += 1
                continue

            if row_matches_header(row, header):
                repeated_headers_removed += 1
                continue

            writer.writerow(row)
            data_rows_kept += 1

    return {
        "rows_before_header": rows_before_header,
        "data_rows_kept": data_rows_kept,
        "repeated_headers_removed": repeated_headers_removed,
        "empty_rows_kept": empty_rows_kept,
    }


def add_overrides_to_config(
    config_path: Path,
    new_pairs: dict[str, str],
) -> None:
    """
    Preserva o JSON atual e adiciona uma seção independente.
    O validador empírico encontra pares recursivamente.
    """
    payload = load_override_payload(config_path) if config_path.exists() else {}

    if not isinstance(payload, dict):
        raise RuntimeError(
            "curation_overrides.json não é um objeto JSON no topo; "
            "use o fragmento gerado e faça o merge manualmente."
        )

    bucket = payload.setdefault("repeated_header_cleanup", {})
    if not isinstance(bucket, dict):
        raise RuntimeError("A chave repeated_header_cleanup já existe e não é um objeto.")

    bucket.update(new_pairs)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Remove cabeçalhos repetidos dos datasets Twitter identificados."
    )
    parser.add_argument(
        "--datasets-root",
        type=Path,
        default=DEFAULT_DATASETS_ROOT,
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=DEFAULT_REPORT,
    )
    parser.add_argument(
        "--curation-overrides",
        type=Path,
        default=DEFAULT_OVERRIDES,
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=DEFAULT_REPORT_OUT,
    )
    parser.add_argument(
        "--override-fragment",
        type=Path,
        default=DEFAULT_OVERRIDE_FRAGMENT,
    )
    parser.add_argument(
        "--update-overrides",
        action="store_true",
        help="Registra automaticamente os novos caminhos no JSON de overrides.",
    )
    parser.add_argument("--dataset-id", action="append", required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not args.datasets_root.exists():
        raise SystemExit(f"Diretório não encontrado: {args.datasets_root}")
    if not args.report.exists():
        raise SystemExit(f"schema_report não encontrado: {args.report}")

    repo_root = Path.cwd().resolve()
    datasets_root = args.datasets_root.resolve()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    sources = report.get("sources")

    if not isinstance(sources, list):
        raise RuntimeError("schema_report não possui uma lista 'sources'.")

    overrides = load_override_pairs(args.curation_overrides)

    selected = [source for source in sources if source_dataset_id(source) in set(args.dataset_id)]

    found_ids = {source_dataset_id(source) for source in selected}
    missing_dataset_ids = sorted(set(args.dataset_id) - found_ids)

    if missing_dataset_ids:
        print(
            "AVISO: datasets lógicos não encontrados no report: " + ", ".join(missing_dataset_ids),
            file=sys.stderr,
        )

    if not selected:
        raise RuntimeError("Nenhuma fonte alvo foi encontrada no schema_report.")

    print(f"Fontes físicas selecionadas: {len(selected)} em {len(found_ids)} datasets lógicos.")

    report_rows: list[dict[str, Any]] = []
    new_overrides: dict[str, str] = {}

    for index, source in enumerate(
        sorted(selected, key=lambda item: source_id(item).casefold()),
        start=1,
    ):
        original_relative = Path(str(source.get("path") or "")).as_posix()
        sid = source_id(source)
        dataset_id = source_dataset_id(source)

        print(f"[{index}/{len(selected)}] {dataset_id} | {sid}")

        input_path, effective_relative = resolve_effective_source(
            original_relative,
            datasets_root,
            repo_root,
            overrides,
        )

        base_row = {
            "dataset_id": dataset_id,
            "source_id": sid,
            "original_path": original_relative,
            "effective_input_path": effective_relative,
            "curated_path": "",
            "encoding": "",
            "delimiter": "",
            "header_row": "",
            "repeated_headers_removed": 0,
            "data_rows_kept": 0,
            "status": "",
            "note": "",
        }

        if input_path is None:
            base_row["status"] = "missing"
            base_row["note"] = "arquivo de entrada não encontrado"
            report_rows.append(base_row)
            print("    NÃO ENCONTRADO")
            continue

        if input_path.suffix.lower() not in {".csv", ".tsv", ".txt"}:
            base_row["status"] = "skipped"
            base_row["note"] = "formato não tabular textual"
            report_rows.append(base_row)
            print("    IGNORADO: formato não suportado por esta curadoria")
            continue

        try:
            encoding, delimiter = detect_csv_format(input_path)
            header_row, header = inspect_header(
                input_path,
                encoding,
                delimiter,
            )

            curated_relative = curated_relative_path(original_relative)
            curated_path = datasets_root / curated_relative

            stats = curate_csv(
                input_path,
                curated_path,
                encoding=encoding,
                delimiter=delimiter,
                header_row=header_row,
                header=header,
            )

            base_row.update(
                {
                    "curated_path": curated_relative,
                    "encoding": encoding,
                    "delimiter": "\\t" if delimiter == "\t" else delimiter,
                    "header_row": header_row,
                    "repeated_headers_removed": stats["repeated_headers_removed"],
                    "data_rows_kept": stats["data_rows_kept"],
                }
            )

            if stats["repeated_headers_removed"] > 0:
                base_row["status"] = "curated"
                new_overrides[original_relative] = curated_relative
                print(f"    removidos: {stats['repeated_headers_removed']} cabeçalhos repetidos")
            else:
                # Não precisamos introduzir um novo override se a entrada atual
                # já estava limpa (ex.: uma parte previamente curada).
                base_row["status"] = "already_clean"
                base_row["note"] = (
                    "nenhum header repetido; arquivo curado auxiliar pode ser removido"
                )
                try:
                    curated_path.unlink()
                    # remove a pasta curated se ficou vazia
                    try:
                        curated_path.parent.rmdir()
                    except OSError:
                        pass
                except FileNotFoundError:
                    pass
                base_row["curated_path"] = ""
                print("    nenhum cabeçalho repetido encontrado")

        except Exception as exc:
            base_row["status"] = "error"
            base_row["note"] = f"{type(exc).__name__}: {exc}"
            print(f"    ERRO: {exc}", file=sys.stderr)

        report_rows.append(base_row)

    args.report_out.parent.mkdir(parents=True, exist_ok=True)
    columns = [
        "dataset_id",
        "source_id",
        "original_path",
        "effective_input_path",
        "curated_path",
        "encoding",
        "delimiter",
        "header_row",
        "repeated_headers_removed",
        "data_rows_kept",
        "status",
        "note",
    ]
    with args.report_out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(report_rows)

    args.override_fragment.parent.mkdir(parents=True, exist_ok=True)
    args.override_fragment.write_text(
        json.dumps(
            {"repeated_header_cleanup": new_overrides},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    if args.update_overrides and new_overrides:
        add_overrides_to_config(args.curation_overrides, new_overrides)
        print(f"Overrides atualizados: {args.curation_overrides}")

    total_removed = sum(int(row["repeated_headers_removed"] or 0) for row in report_rows)
    curated_count = sum(row["status"] == "curated" for row in report_rows)
    error_count = sum(row["status"] == "error" for row in report_rows)
    missing_count = sum(row["status"] == "missing" for row in report_rows)

    print("\nCuradoria concluída.")
    print(f"Fontes verificadas: {len(report_rows)}")
    print(f"Fontes com curadoria aplicada: {curated_count}")
    print(f"Headers repetidos removidos: {total_removed}")
    print(f"Arquivos ausentes: {missing_count}")
    print(f"Erros: {error_count}")
    print(f"Relatório: {args.report_out}")
    print(f"Fragmento de overrides: {args.override_fragment}")

    if new_overrides and not args.update_overrides:
        print(
            "\nOs arquivos foram gerados, mas curation_overrides.json NÃO foi "
            "alterado. Rode novamente com --update-overrides ou faça o merge "
            "do fragmento manualmente."
        )


if __name__ == "__main__":
    main()
