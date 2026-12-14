"""Leitores streaming de fontes e normalização de cabeçalhos."""

from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..harmonization.transforms import is_nullish, normalize_header


def sample_text(value: Any, max_len: int = 300) -> str:
    if isinstance(value, (dict, list, tuple)):
        try:
            text = json.dumps(value, ensure_ascii=False, default=str)
        except Exception:
            text = repr(value)
    else:
        text = str(value)
    text = text.replace("\r", "\\r").replace("\n", "\\n")
    return text if len(text) <= max_len else text[: max_len - 3] + "..."


def safe_csv_field_size_limit() -> None:
    limit = sys.maxsize
    while limit > 0:
        try:
            csv.field_size_limit(limit)
            return
        except OverflowError:
            limit //= 10


@dataclass
class ReaderIssue:
    reason: str
    value_sample: str = ""


@dataclass
class SourceReadStats:
    issues: Counter[str] = field(default_factory=Counter)
    samples: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))

    def add(self, reason: str, sample: Any = "", sample_limit: int = 5) -> None:
        self.issues[reason] += 1
        if len(self.samples[reason]) < sample_limit:
            self.samples[reason].append(sample_text(sample))


def header_mapping(raw_headers: Iterable[Any]) -> tuple[list[str], list[int]]:
    normalized: list[str] = []
    source_indexes: list[int] = []
    seen: set[str] = set()

    for index, raw in enumerate(raw_headers):
        name = normalize_header(raw)
        if not name or name in seen:
            continue
        seen.add(name)
        normalized.append(name)
        source_indexes.append(index)

    return normalized, source_indexes


def build_record_from_row(
    row: list[Any],
    names: list[str],
    indexes: list[int],
) -> dict[str, Any]:
    record: dict[str, Any] = {}
    for name, index in zip(names, indexes, strict=True):
        record[name] = row[index] if index < len(row) else None
    return record


def iter_csv_records(
    path: Path,
    source: dict[str, Any],
    stats: SourceReadStats,
) -> Iterator[tuple[int, dict[str, Any]]]:
    safe_csv_field_size_limit()

    encoding = source.get("encoding") or "utf-8-sig"
    if source.get("schema_id") == "schema_a6c77d767fe3" and encoding == "latin-1":
        # Esses CSVs contêm BOM UTF-8 apesar do metadado legado latin-1.
        encoding = "utf-8-sig"
    delimiter = source.get("delimiter")
    if not delimiter:
        delimiter = "\t" if path.suffix.lower() == ".tsv" else ","

    header_row = int(source.get("header_row") or 0)

    with path.open("r", encoding=encoding, newline="", errors="replace") as handle:
        reader = csv.reader(handle, delimiter=str(delimiter))
        non_empty_index = -1
        headers: list[str] | None = None
        indexes: list[int] | None = None
        expected_width: int | None = None
        output_row = 0

        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            non_empty_index += 1

            if non_empty_index < header_row:
                continue

            if non_empty_index == header_row:
                headers, indexes = header_mapping(row)
                expected_width = len(row)
                if not headers:
                    raise RuntimeError(f"Cabeçalho vazio em {path}")
                continue

            assert headers is not None and indexes is not None
            output_row += 1

            if expected_width is not None and len(row) != expected_width:
                stats.add(
                    "row_width_mismatch",
                    f"row={output_row}; expected={expected_width}; actual={len(row)}",
                )

            yield output_row, build_record_from_row(row, headers, indexes)


def iter_xlsx_records(
    path: Path,
    source: dict[str, Any],
    stats: SourceReadStats,
) -> Iterator[tuple[int, dict[str, Any]]]:
    try:
        from openpyxl import load_workbook  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "openpyxl é necessário para validar arquivos XLSX. Instale-o no ambiente do projeto."
        ) from exc

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet_name = source.get("sheet_name")
        if sheet_name and sheet_name in workbook.sheetnames:
            sheet = workbook[sheet_name]
        elif len(workbook.sheetnames) == 1:
            sheet = workbook[workbook.sheetnames[0]]
        else:
            raise RuntimeError(
                f"Planilha {sheet_name!r} não encontrada em {path}; "
                f"disponíveis={workbook.sheetnames}"
            )

        header_row = int(source.get("header_row") or 0)
        headers: list[str] | None = None
        indexes: list[int] | None = None
        expected_width: int | None = None
        output_row = 0

        for excel_index, cells in enumerate(sheet.iter_rows(values_only=True)):
            row = list(cells)

            if excel_index < header_row:
                continue
            if excel_index == header_row:
                headers, indexes = header_mapping(row)
                expected_width = len(row)
                if not headers:
                    raise RuntimeError(f"Cabeçalho vazio em {path}#{sheet.title}")
                continue

            if not any(not is_nullish(cell) for cell in row):
                continue

            assert headers is not None and indexes is not None
            output_row += 1
            if expected_width is not None and len(row) != expected_width:
                stats.add(
                    "row_width_mismatch",
                    f"row={output_row}; expected={expected_width}; actual={len(row)}",
                )
            yield output_row, build_record_from_row(row, headers, indexes)
    finally:
        workbook.close()


def flatten_json_record(record: dict[str, Any], parent: str = "") -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key, value in record.items():
        raw_key = str(key).strip()
        if not raw_key:
            continue
        path = f"{parent}.{raw_key}" if parent else raw_key
        if isinstance(value, dict):
            nested = flatten_json_record(value, parent=path)
            if nested:
                fields.update(nested)
            else:
                fields[normalize_header(path)] = value
        else:
            fields[normalize_header(path)] = value
    return fields


def resolve_json_record_path(payload: Any, record_path: str | None) -> Any:
    if not record_path or record_path == "$":
        return payload
    if record_path == "$line":
        return payload
    if not record_path.startswith("$."):
        raise RuntimeError(f"record_path JSON não suportado: {record_path}")

    current = payload
    for token in record_path[2:].split("."):
        if not isinstance(current, dict) or token not in current:
            raise RuntimeError(f"record_path {record_path} não encontrado.")
        current = current[token]
    return current


def iter_json_records(
    path: Path,
    source: dict[str, Any],
    stats: SourceReadStats,
) -> Iterator[tuple[int, dict[str, Any]]]:
    encoding = source.get("encoding") or "utf-8-sig"
    with path.open("r", encoding=encoding, errors="replace") as handle:
        payload = json.load(handle)

    container = resolve_json_record_path(payload, source.get("record_path"))
    if isinstance(container, list):
        iterable = container
    elif isinstance(container, dict):
        iterable = [container]
    else:
        raise RuntimeError(f"Container JSON em {source.get('record_path')!r} não é objeto/array.")

    output_row = 0
    for item in iterable:
        if not isinstance(item, dict):
            stats.add("json_non_object_record", item)
            continue
        output_row += 1
        yield output_row, flatten_json_record(item)


def iter_jsonl_records(
    path: Path,
    source: dict[str, Any],
    stats: SourceReadStats,
) -> Iterator[tuple[int, dict[str, Any]]]:
    encoding = source.get("encoding") or "utf-8-sig"
    output_row = 0

    with path.open("r", encoding=encoding, errors="replace") as handle:
        for physical_line, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                stats.add(
                    "jsonl_parse_error",
                    f"line={physical_line}; {exc.msg}",
                )
                continue
            if not isinstance(value, dict):
                stats.add("jsonl_non_object_record", f"line={physical_line}")
                continue
            output_row += 1
            yield output_row, flatten_json_record(value)


def iter_source_records(
    path: Path,
    source: dict[str, Any],
    stats: SourceReadStats,
) -> Iterator[tuple[int, dict[str, Any]]]:
    extension = str(source.get("extension") or path.suffix).lower()

    if extension in {".csv", ".tsv", ".txt"}:
        yield from iter_csv_records(path, source, stats)
        return
    if extension == ".xlsx":
        yield from iter_xlsx_records(path, source, stats)
        return
    if extension == ".xls":
        raise RuntimeError(
            ".xls não possui leitor streaming implementado. "
            "Converta para .xlsx ou acrescente um adaptador específico."
        )
    if extension == ".json":
        yield from iter_json_records(path, source, stats)
        return
    if extension in {".jsonl", ".ndjson"}:
        yield from iter_jsonl_records(path, source, stats)
        return

    raise RuntimeError(f"Extensão não suportada na validação empírica: {extension}")
