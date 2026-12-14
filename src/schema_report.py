from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any, TextIO

import pandas as pd

PROFILER_VERSION = "0.2.2"

SUPPORTED_EXTENSIONS = {
    ".csv": "csv",
    ".tsv": "csv",
    ".txt": "csv",
    ".xlsx": "excel",
    ".xls": "excel",
    ".json": "json",
    ".jsonl": "jsonl",
    ".ndjson": "jsonl",
}

DELIMITER_CANDIDATES = (",", ";", "\t", "|")
ENCODING_CANDIDATES = ("utf-8-sig", "utf-8", "cp1252", "latin-1")

# Nomes reservados de manifesto. Esses arquivos descrevem um dataset lógico e
# não são analisados como fontes de dados.
MANIFEST_FILENAMES = {"dataset-manifest.json", "dataset_manifest.json"}

DEFAULT_CURATION_OVERRIDES_PATH = (
    Path(__file__).resolve().parents[1] / "config" / "curation_overrides.json"
)
CURATED_DIRECTORY_NAME = "curated"

# Estes conjuntos são usados SOMENTE para classificar se uma fonte parece conter
# conteúdo social (postagens, respostas, citações, repostagens ou comentários).
# Eles não alteram o schema e não são usados para harmonizar atributos.
SOCIAL_TEXT_FIELD_NAMES = {
    "text",
    "content",
    "body",
    "message",
    "caption",
    "comment",
    "post_message",
    "post_text",
    "post_content",
    "tweet_text",
    "description",
    "legenda",
    "voice_to_text",
    "alt_text",
    "videotitle",
    "videodescription",
    "video_title",
    "video_description",
}

# Caminhos estruturais comuns em JSON/exports que também carregam conteúdo textual.
SOCIAL_TEXT_PATHS = {
    "edge_media_to_caption.edges",
    "link_attachment.caption",
    "link_attachment.description",
}

TEMPORAL_FIELD_NAMES = {
    "date",
    "time",
    "created",
    "created_at",
    "created_time",
    "createdtime",
    "createdtime_utc",
    "creation_time",
    "timestamp",
    "post_published",
    "published_at",
    "publishedat",
    "date_created",
    "datecreated",
    "date_posted",
    "post_created",
    "post_created_date",
    "post_created_time",
    "create_time",
    "comment_date",
    "taken_at_timestamp",
    "original_date",
    "edit_date",
    "modified_time",
}

COMMENT_FIELD_HINTS = {
    "comment",
    "comment_id",
    "comment_user",
    "comment_user_url",
    "comment_date",
    "comment_url",
    "tagged_users_in_comment",
}

REPLY_FIELD_PREFIXES = (
    "reply_",
    "reply_to_",
    "in_reply_to_",
)

QUOTE_FIELD_PREFIXES = (
    "quoted_",
    "quote_",
)

REPOST_FIELD_PREFIXES = (
    "rt_",
    "retweet_",
    "repost_",
)

REPOST_FIELD_HINTS = {
    "is_retweet",
    "retweets",
}

# Arrays com estes nomes normalmente pertencem a um registro (mídias,
# anexos, entidades etc.) e não representam uma coleção de registros do
# dataset. A lista reduz falsos positivos ao procurar um container JSON.
JSON_NESTED_ARRAY_HINTS = {
    "attachments",
    "entities",
    "hashtags",
    "images",
    "links",
    "media",
    "mentions",
    "photos",
    "reactions",
    "urls",
    "videos",
}


class DatasetReadError(RuntimeError):
    """Erro controlado ao tentar extrair a estrutura de uma fonte de dados."""


class JsonStreamCursor:
    """Cursor incremental para inspecionar JSON sem carregar o arquivo inteiro.

    O cursor usa ``json.JSONDecoder.raw_decode`` para valores individuais e um
    pequeno buffer textual. Isso permite obter uma amostra dos primeiros
    registros de arrays JSON grandes sem materializar todo o dataset em memória.
    """

    def __init__(self, stream: TextIO, chunk_size: int = 64 * 1024) -> None:
        self.stream = stream
        self.chunk_size = chunk_size
        self.decoder = json.JSONDecoder()
        self.buffer = ""
        self.pos = 0
        self.eof = False

    def _compact(self) -> None:
        if self.pos > 0:
            self.buffer = self.buffer[self.pos :]
            self.pos = 0

    def _fill(self) -> bool:
        if self.eof:
            return False

        # Evita manter indefinidamente no buffer texto já consumido.
        if self.pos > 1024 * 1024 or self.pos == len(self.buffer):
            self._compact()

        chunk = self.stream.read(self.chunk_size)
        if chunk == "":
            self.eof = True
            return False

        self.buffer += chunk
        return True

    def _ensure_char(self) -> bool:
        while self.pos >= len(self.buffer):
            if not self._fill():
                return False
        return True

    def skip_whitespace(self) -> None:
        while True:
            if not self._ensure_char():
                return
            if not self.buffer[self.pos].isspace():
                return
            self.pos += 1

    def peek(self) -> str | None:
        self.skip_whitespace()
        if not self._ensure_char():
            return None
        return self.buffer[self.pos]

    def consume(self, expected: str | None = None) -> str:
        self.skip_whitespace()
        if not self._ensure_char():
            raise DatasetReadError("Fim inesperado do arquivo JSON.")

        char = self.buffer[self.pos]
        if expected is not None and char != expected:
            raise DatasetReadError(f"JSON inválido: esperado {expected!r}, encontrado {char!r}.")

        self.pos += 1
        return char

    def decode_value(self) -> Any:
        self.skip_whitespace()

        while True:
            if not self._ensure_char():
                raise DatasetReadError("Fim inesperado ao interpretar valor JSON.")

            try:
                value, end = self.decoder.raw_decode(self.buffer, self.pos)
            except json.JSONDecodeError as exc:
                if self.eof:
                    raise DatasetReadError(
                        f"JSON inválido próximo à posição {exc.pos}: {exc.msg}."
                    ) from exc

                previous_length = len(self.buffer)
                self._fill()
                if len(self.buffer) == previous_length and self.eof:
                    raise DatasetReadError(
                        f"JSON inválido próximo à posição {exc.pos}: {exc.msg}."
                    ) from exc
                continue

            self.pos = end
            return value

    def skip_array_remainder(self) -> None:
        """Consome o restante de um array quando já estamos dentro dele.

        A posição corrente deve estar depois de um item do array. O método
        percorre caracteres até o colchete que encerra o array corrente,
        respeitando strings e arrays aninhados.
        """

        depth = 1
        in_string = False
        escaped = False

        while depth > 0:
            if not self._ensure_char():
                raise DatasetReadError("Array JSON não foi encerrado corretamente.")

            char = self.buffer[self.pos]
            self.pos += 1

            if in_string:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    in_string = False
                continue

            if char == '"':
                in_string = True
            elif char == "[":
                depth += 1
            elif char == "]":
                depth -= 1


def normalize_header(header: Any) -> str:
    """Normaliza apenas a FORMA do nome da coluna, sem harmonizar semântica.

    Exemplos:
        "Created At" -> "created_at"
        "Post.Owner.ID" -> "post.owner.id"
        "Tweet Text" -> "tweet_text"

    Importante: sinônimos como ``message`` e ``text`` continuam distintos.
    A equivalência semântica deve ser tratada posteriormente, na etapa de
    harmonização, e não durante a caracterização dos schemas.
    """

    value = str(header).strip()

    # Remove BOM Unicode e a forma mojibake mais comum (UTF-8 BOM lido como
    # Latin-1/CP1252). Isso evita criar um schema artificial só porque um
    # fragmento de arquivo começou com "ï»¿text" em vez de "text".
    for prefix in ("\ufeff", "ï»¿"):
        if value.startswith(prefix):
            value = value[len(prefix) :]

    value = value.strip().lower()
    value = re.sub(r"\s+", "_", value)
    value = re.sub(r"[^\w\.]", "_", value, flags=re.UNICODE)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def normalize_headers(headers: Iterable[Any]) -> list[str]:
    """Normaliza, remove vazios/duplicados e mantém ordem de ocorrência."""

    normalized: list[str] = []
    seen: set[str] = set()

    for header in headers:
        value = normalize_header(header)
        if not value or value in seen:
            continue
        seen.add(value)
        normalized.append(value)

    return normalized


def schema_fingerprint(headers: Iterable[str]) -> str:
    """Gera um identificador estável a partir do conjunto de atributos."""

    canonical = "\x1f".join(sorted(set(headers)))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return f"schema_{digest}"


def schema_similarity(schema1: Iterable[str], schema2: Iterable[str]) -> float:
    """Calcula similaridade de Jaccard entre dois conjuntos de atributos."""

    set1 = set(schema1)
    set2 = set(schema2)
    union = set1 | set2

    if not union:
        return 1.0

    return len(set1 & set2) / len(union)


def _leaf_field_name(column: str) -> str:
    return column.rsplit(".", 1)[-1]


def _is_temporal_field(column: str) -> bool:
    """Reconhece evidência temporal sem confundir, por exemplo, time_zone."""

    normalized = normalize_header(column)
    leaf = _leaf_field_name(normalized)

    if normalized in TEMPORAL_FIELD_NAMES or leaf in TEMPORAL_FIELD_NAMES:
        return True

    if "time_zone" in normalized or normalized.endswith("timezone"):
        return False

    # Captura nomes compostos como views_date_last_refreshed ou published_date.
    return bool(
        re.search(r"(^|_)(date|timestamp)($|_)", leaf)
        or re.search(r"(^|_)(created|creation|published|posted)($|_)", leaf)
    )


def _is_social_text_field(column: str) -> bool:
    normalized = normalize_header(column)
    leaf = _leaf_field_name(normalized)
    return (
        normalized in SOCIAL_TEXT_FIELD_NAMES
        or leaf in SOCIAL_TEXT_FIELD_NAMES
        or normalized in SOCIAL_TEXT_PATHS
    )


def classify_social_content(headers: Iterable[str]) -> dict[str, Any]:
    """Classifica, de forma conservadora, o papel estrutural da fonte.

    A classificação é baseada exclusivamente nos nomes dos atributos. Ela não
    tenta decidir o tipo de cada registro individual. Em schemas capazes de
    representar mais de um tipo (por exemplo, tweets com campos de reply, quote
    e retweet), ``content_kind`` é ``mixed`` e as evidências são preservadas.

    Comentários são conteúdo válido e NÃO são descartados.
    """

    normalized_headers = [normalize_header(header) for header in headers]
    normalized_headers = [header for header in normalized_headers if header]

    text_matches = sorted(
        {header for header in normalized_headers if _is_social_text_field(header)}
    )
    temporal_matches = sorted(
        {header for header in normalized_headers if _is_temporal_field(header)}
    )

    is_social_content = bool(text_matches and temporal_matches)

    comment_evidence = sorted(
        {
            header
            for header in normalized_headers
            if _leaf_field_name(header) in COMMENT_FIELD_HINTS or header in COMMENT_FIELD_HINTS
        }
    )
    reply_evidence = sorted(
        {
            header
            for header in normalized_headers
            if _leaf_field_name(header).startswith(REPLY_FIELD_PREFIXES)
            or header.startswith(REPLY_FIELD_PREFIXES)
        }
    )
    quote_evidence = sorted(
        {
            header
            for header in normalized_headers
            if _leaf_field_name(header).startswith(QUOTE_FIELD_PREFIXES)
            or header.startswith(QUOTE_FIELD_PREFIXES)
        }
    )
    repost_evidence = sorted(
        {
            header
            for header in normalized_headers
            if _leaf_field_name(header).startswith(REPOST_FIELD_PREFIXES)
            or header.startswith(REPOST_FIELD_PREFIXES)
            or _leaf_field_name(header) in REPOST_FIELD_HINTS
            or header in REPOST_FIELD_HINTS
        }
    )

    kinds: list[str] = []
    if is_social_content:
        # Quando há evidência explícita de comentário, o registro é tratado como
        # comentário, ainda que também possua referências ao post de origem.
        if comment_evidence:
            kinds.append("comment")
        else:
            kinds.append("post")

        if reply_evidence:
            kinds.append("reply")
        if quote_evidence:
            kinds.append("quote")
        if repost_evidence:
            kinds.append("repost")

    if not kinds:
        content_kind = "unknown"
    elif len(kinds) == 1:
        content_kind = kinds[0]
    else:
        content_kind = "mixed"

    return {
        "is_social_content": is_social_content,
        "content_kind": content_kind,
        "content_kinds": kinds,
        "text_evidence": text_matches,
        "temporal_evidence": temporal_matches,
        "kind_evidence": {
            "comment": comment_evidence,
            "reply": reply_evidence,
            "quote": quote_evidence,
            "repost": repost_evidence,
        },
    }


def decode_sample(raw: bytes) -> tuple[str, str]:
    """Decodifica uma amostra usando uma sequência determinística de fallbacks."""

    for encoding in ENCODING_CANDIDATES:
        try:
            return raw.decode(encoding), encoding
        except UnicodeDecodeError:
            continue

    # latin-1 cobre qualquer byte, então este ponto é apenas defensivo.
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def detect_json_encoding(raw: bytes) -> str:
    """Detecta encodings usuais de JSON, considerando BOMs UTF."""

    if raw.startswith(b"\x00\x00\xfe\xff") or raw.startswith(b"\xff\xfe\x00\x00"):
        return "utf-32"
    if raw.startswith(b"\xfe\xff") or raw.startswith(b"\xff\xfe"):
        return "utf-16"
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"

    _, encoding = decode_sample(raw)
    return encoding


def read_text_sample(file_path: Path, sample_size: int = 64 * 1024) -> tuple[str, str]:
    with file_path.open("rb") as file:
        raw = file.read(sample_size)
    return decode_sample(raw)


def _delimiter_score(
    sample: str,
    delimiter: str,
    max_records: int = 30,
) -> tuple[float, int, int]:
    """Pontua um delimitador pela consistência do número de campos por registro."""

    try:
        reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
        counts: list[int] = []

        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            counts.append(len(row))
            if len(counts) >= max_records:
                break

        if not counts:
            return 0.0, 0, 0

        frequencies = Counter(counts)
        mode_fields, mode_frequency = frequencies.most_common(1)[0]

        if mode_fields <= 1:
            return 0.0, mode_fields, mode_frequency

        consistency = mode_frequency / len(counts)
        # Favorece consistência, usando a quantidade de campos apenas como desempate.
        score = consistency * 1000 + min(mode_fields, 200)
        return score, mode_fields, mode_frequency

    except csv.Error:
        return 0.0, 0, 0


def detect_delimiter(sample: str, extension: str) -> str:
    """Detecta o delimitador sem depender apenas da contagem bruta de caracteres."""

    scored = [
        (delimiter, *_delimiter_score(sample, delimiter)) for delimiter in DELIMITER_CANDIDATES
    ]

    best_delimiter, best_score, _, _ = max(scored, key=lambda item: item[1])

    if best_score == 0:
        return "\t" if extension.lower() == ".tsv" else ","

    return best_delimiter


def _non_empty_cells(row: Iterable[Any]) -> list[str]:
    values: list[str] = []
    for cell in row:
        if pd.isna(cell):
            continue
        value = str(cell).strip()
        if value:
            values.append(value)
    return values


def choose_header_row(rows: list[list[Any]]) -> int:
    """Escolhe uma linha de cabeçalho em uma pequena prévia do arquivo.

    A heurística é conservadora: mantém a primeira linha, exceto quando uma
    linha posterior possui claramente mais células preenchidas. Isso permite
    ignorar preâmbulos como "Exported by ..." sem tentar inferir tipos de dados.
    """

    if not rows:
        return 0

    counts = [len(_non_empty_cells(row)) for row in rows]
    first_count = counts[0]
    max_count = max(counts)

    # A primeira linha já parece um cabeçalho tabular plausível.
    if first_count >= 2 and first_count >= max_count * 0.75:
        return 0

    # Há evidência forte de um preâmbulo/metadata antes da tabela.
    minimum_expected = max(2, int(max_count * 0.75))
    if max_count >= max(3, first_count * 2):
        for index, count in enumerate(counts):
            if count >= minimum_expected:
                return index

    return 0


def _deduplicate_raw_headers(headers: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()

    for header in headers:
        if pd.isna(header):
            continue
        value = str(header).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        result.append(value)

    return result


def read_csv_headers(file_path: Path, preview_rows: int) -> dict[str, Any]:
    sample, encoding = read_text_sample(file_path)
    delimiter = detect_delimiter(sample, file_path.suffix)

    try:
        reader = csv.reader(io.StringIO(sample), delimiter=delimiter)
        rows: list[list[str]] = []

        for row in reader:
            if not any(str(cell).strip() for cell in row):
                continue
            rows.append(row)
            if len(rows) >= preview_rows:
                break

    except csv.Error as exc:
        raise DatasetReadError(f"Falha ao interpretar CSV: {exc}") from exc

    if not rows:
        raise DatasetReadError("Arquivo vazio ou sem linhas legíveis.")

    header_row = choose_header_row(rows)
    raw_headers = _deduplicate_raw_headers(rows[header_row])

    if not raw_headers:
        raise DatasetReadError("Nenhum cabeçalho válido foi identificado.")

    return {
        "raw_headers": raw_headers,
        "encoding": encoding,
        "delimiter": delimiter,
        "header_row": header_row,
    }


def read_excel_sources(file_path: Path, preview_rows: int) -> list[dict[str, Any]]:
    """Extrai um schema por planilha do arquivo Excel."""

    try:
        workbook = pd.ExcelFile(file_path)
    except Exception as exc:  # dependências de engine variam por formato
        raise DatasetReadError(f"Falha ao abrir workbook: {exc}") from exc

    sources: list[dict[str, Any]] = []

    for sheet_name in workbook.sheet_names:
        try:
            preview = pd.read_excel(
                workbook,
                sheet_name=sheet_name,
                header=None,
                nrows=preview_rows,
                dtype=object,
            )
        except Exception as exc:
            sources.append(
                {
                    "sheet_name": sheet_name,
                    "status": "error",
                    "error": f"Falha ao ler planilha: {exc}",
                }
            )
            continue

        rows = preview.values.tolist()
        if not rows:
            sources.append(
                {
                    "sheet_name": sheet_name,
                    "status": "error",
                    "error": "Planilha vazia.",
                }
            )
            continue

        header_row = choose_header_row(rows)
        raw_headers = _deduplicate_raw_headers(rows[header_row])

        if not raw_headers:
            sources.append(
                {
                    "sheet_name": sheet_name,
                    "status": "error",
                    "error": "Nenhum cabeçalho válido foi identificado.",
                }
            )
            continue

        sources.append(
            {
                "sheet_name": sheet_name,
                "status": "ok",
                "raw_headers": raw_headers,
                "header_row": header_row,
                "encoding": None,
                "delimiter": None,
            }
        )

    return sources


def json_value_type(value: Any) -> str:
    """Retorna uma descrição estrutural simples para um valor JSON."""

    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        if not value:
            return "array<empty>"

        element_types = {json_value_type(item) for item in value[:20]}
        if len(element_types) == 1:
            return f"array<{next(iter(element_types))}>"
        return "array<mixed>"

    return type(value).__name__


def flatten_json_record(
    record: dict[str, Any],
    *,
    parent: str = "",
) -> dict[str, str]:
    """Transforma um objeto JSON em caminhos estruturais.

    Objetos aninhados são representados por notação de ponto. Arrays são
    mantidos como um único atributo e NÃO são expandidos por índice ou pelos
    campos de seus elementos, evitando schemas dependentes do tamanho do array.
    """

    fields: dict[str, str] = {}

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
                fields[path] = "object<empty>"
            continue

        fields[path] = json_value_type(value)

    return fields


def merge_json_record_fields(
    records: Iterable[dict[str, Any]],
) -> tuple[list[str], dict[str, list[str]]]:
    """Une atributos observados em uma amostra de registros JSON."""

    raw_headers: list[str] = []
    seen_headers: set[str] = set()
    type_sets: dict[str, set[str]] = defaultdict(set)

    for record in records:
        fields = flatten_json_record(record)
        for path, field_type in fields.items():
            if path not in seen_headers:
                seen_headers.add(path)
                raw_headers.append(path)
            type_sets[path].add(field_type)

    return raw_headers, {path: sorted(types) for path, types in sorted(type_sets.items())}


def read_jsonl_structure(file_path: Path, preview_rows: int) -> dict[str, Any]:
    with file_path.open("rb") as file:
        raw_sample = file.read(64 * 1024)

    encoding = detect_json_encoding(raw_sample)
    records: list[dict[str, Any]] = []
    invalid_sample_lines: list[dict[str, Any]] = []

    try:
        with file_path.open("r", encoding=encoding) as file:
            for line_number, line in enumerate(file, start=1):
                if not line.strip():
                    continue

                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    invalid_sample_lines.append(
                        {
                            "line": line_number,
                            "error": exc.msg,
                        }
                    )
                    # O objetivo é obter uma amostra estrutural. Continuamos
                    # procurando registros válidos, mas registramos os erros.
                    if len(invalid_sample_lines) >= preview_rows:
                        break
                    continue

                if isinstance(value, dict):
                    records.append(value)
                    if len(records) >= preview_rows:
                        break

    except UnicodeError as exc:
        raise DatasetReadError(f"Falha de encoding ao ler JSON Lines: {exc}") from exc

    if not records:
        raise DatasetReadError("Nenhum objeto JSON válido foi encontrado nas linhas amostradas.")

    raw_headers, field_types = merge_json_record_fields(records)

    if not raw_headers:
        raise DatasetReadError("Nenhum atributo foi identificado nos registros JSON Lines.")

    return {
        "raw_headers": raw_headers,
        "field_types": field_types,
        "encoding": encoding,
        "record_path": "$line",
        "sampled_records": len(records),
        "schema_inference": "union of structural fields from sampled JSON Lines records",
        "sample_parse_errors": invalid_sample_lines,
    }


def _read_json_array_candidate(
    cursor: JsonStreamCursor,
    *,
    record_path: str,
    preview_rows: int,
) -> dict[str, Any] | None:
    """Inspeciona um array JSON e retorna uma amostra se ele contiver objetos."""

    cursor.consume("[")
    next_char = cursor.peek()

    if next_char == "]":
        cursor.consume("]")
        return None

    first_value = cursor.decode_value()

    if not isinstance(first_value, dict):
        # Não é um array de registros. Consumimos apenas o restante para que o
        # scanner do objeto possa continuar procurando outro container.
        cursor.skip_array_remainder()
        return None

    records = [first_value]

    while len(records) < preview_rows:
        next_char = cursor.peek()

        if next_char == "]":
            cursor.consume("]")
            break
        if next_char != ",":
            raise DatasetReadError(
                f"JSON inválido no array de registros {record_path}: esperado ',' ou ']'."
            )

        cursor.consume(",")
        value = cursor.decode_value()
        if isinstance(value, dict):
            records.append(value)

    # Se já obtivemos a amostra desejada, não é necessário percorrer o restante
    # do array. O chamador encerra a busca assim que encontra o container.
    raw_headers, field_types = merge_json_record_fields(records)

    return {
        "raw_headers": raw_headers,
        "field_types": field_types,
        "record_path": record_path,
        "sampled_records": len(records),
        "schema_inference": "union of structural fields from sampled JSON records",
    }


def _scan_json_object(
    cursor: JsonStreamCursor,
    *,
    path: str,
    preview_rows: int,
) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Procura recursivamente o primeiro array de objetos em um objeto JSON.

    Enquanto procura, coleta campos escalares/objetos aninhados. Se nenhum
    container de registros for encontrado, esses campos permitem tratar o JSON
    raiz como um único registro.
    """

    cursor.consume("{")
    object_fields: dict[str, str] = {}

    if cursor.peek() == "}":
        cursor.consume("}")
        return None, object_fields

    while True:
        key = cursor.decode_value()
        if not isinstance(key, str):
            raise DatasetReadError("JSON inválido: chave de objeto não é string.")

        cursor.consume(":")
        field_path = f"{path}.{key}" if path else key
        next_char = cursor.peek()

        if next_char == "{":
            candidate, nested_fields = _scan_json_object(
                cursor,
                path=field_path,
                preview_rows=preview_rows,
            )
            if candidate is not None:
                return candidate, object_fields
            object_fields.update(nested_fields)

        elif next_char == "[":
            normalized_key = normalize_header(key)

            if normalized_key in JSON_NESTED_ARRAY_HINTS:
                # Arrays sabidamente associados ao interior de um registro são
                # tratados como atributos atômicos. Não expandimos seus itens.
                cursor.consume("[")
                if cursor.peek() == "]":
                    cursor.consume("]")
                    object_fields[field_path] = "array<empty>"
                else:
                    first_value = cursor.decode_value()
                    object_fields[field_path] = json_value_type([first_value])
                    cursor.skip_array_remainder()
            else:
                candidate = _read_json_array_candidate(
                    cursor,
                    record_path=f"$.{field_path}" if field_path else "$",
                    preview_rows=preview_rows,
                )
                if candidate is not None:
                    return candidate, object_fields
                object_fields[field_path] = "array"

        else:
            value = cursor.decode_value()
            object_fields[field_path] = json_value_type(value)

        next_char = cursor.peek()
        if next_char == "}":
            cursor.consume("}")
            break
        if next_char != ",":
            raise DatasetReadError("JSON inválido: esperado ',' ou '}' em objeto.")
        cursor.consume(",")

    return None, object_fields


def read_json_structure(file_path: Path, preview_rows: int) -> dict[str, Any]:
    """Extrai estrutura de JSON regular sem carregar o arquivo inteiro.

    Casos suportados:
      * array de objetos na raiz;
      * objeto contendo um array de objetos, inclusive em propriedades aninhadas;
      * objeto único, tratado como um registro quando não há coleção de objetos.

    Ao encontrar uma coleção de objetos, são lidos no máximo ``preview_rows``
    registros. Arrays internos aos registros não são expandidos.
    """

    with file_path.open("rb") as file:
        raw_sample = file.read(64 * 1024)

    encoding = detect_json_encoding(raw_sample)

    try:
        with file_path.open("r", encoding=encoding) as file:
            cursor = JsonStreamCursor(file)
            root = cursor.peek()

            if root is None:
                raise DatasetReadError("Arquivo JSON vazio.")

            if root == "[":
                candidate = _read_json_array_candidate(
                    cursor,
                    record_path="$",
                    preview_rows=preview_rows,
                )
                if candidate is None:
                    raise DatasetReadError(
                        "O array JSON raiz não contém objetos que possam definir um schema."
                    )

            elif root == "{":
                candidate, object_fields = _scan_json_object(
                    cursor,
                    path="",
                    preview_rows=preview_rows,
                )

                if candidate is None:
                    if not object_fields:
                        raise DatasetReadError(
                            "O objeto JSON raiz não contém atributos estruturais."
                        )
                    candidate = {
                        "raw_headers": list(object_fields.keys()),
                        "field_types": {
                            key: [value] for key, value in sorted(object_fields.items())
                        },
                        "record_path": "$",
                        "sampled_records": 1,
                        "schema_inference": "single JSON object",
                    }

            else:
                raise DatasetReadError("JSON raiz deve ser um objeto ou um array de objetos.")

    except UnicodeError as exc:
        raise DatasetReadError(f"Falha de encoding ao ler JSON: {exc}") from exc

    if not candidate["raw_headers"]:
        raise DatasetReadError("Nenhum atributo estrutural foi identificado no JSON.")

    return {
        **candidate,
        "encoding": encoding,
        "sample_parse_errors": [],
    }


def relative_posix_path(file_path: Path, base_path: Path) -> str:
    try:
        return file_path.relative_to(base_path).as_posix()
    except ValueError:
        return file_path.as_posix()


def _is_in_curated_directory(file_path: Path, base_path: Path) -> bool:
    """Indica se o arquivo está abaixo de um diretório reservado ``curated``."""

    try:
        relative = file_path.relative_to(base_path)
    except ValueError:
        return False
    return any(part.lower() == CURATED_DIRECTORY_NAME for part in relative.parent.parts)


def _walk_files_without_curated(base_path: Path) -> list[Path]:
    """Descobre arquivos sem entrar em subárvores chamadas ``curated``."""

    discovered: list[Path] = []
    for root, directory_names, file_names in os.walk(base_path):
        directory_names[:] = sorted(
            (name for name in directory_names if name.lower() != CURATED_DIRECTORY_NAME),
            key=str.lower,
        )
        root_path = Path(root)
        discovered.extend(root_path / name for name in sorted(file_names, key=str.lower))
    return sorted(discovered, key=lambda path: path.as_posix().lower())


def _resolve_dataset_relative_path(raw_path: str, base_path: Path) -> tuple[str, Path]:
    candidate = Path(raw_path)
    if candidate.is_absolute():
        raise ValueError("caminho deve ser relativo ao diretório de datasets")

    resolved = (base_path / candidate).resolve()
    try:
        relative = resolved.relative_to(base_path).as_posix()
    except ValueError as exc:
        raise ValueError("caminho escapa do diretório de datasets") from exc
    return relative, resolved


def load_curation_overrides(
    base_path: Path,
    config_path: Path | None,
) -> tuple[dict[str, Path], list[dict[str, Any]]]:
    """Carrega substituições ``original -> curated`` sem mudar a identidade da fonte."""

    if config_path is None:
        return {}, []

    config_path = config_path.resolve()
    if not config_path.exists():
        return {}, []

    config_label = config_path.as_posix()
    errors: list[dict[str, Any]] = []
    try:
        with config_path.open("r", encoding="utf-8-sig") as file:
            data = json.load(file)
    except Exception as exc:
        return {}, [{"path": config_label, "error": f"Overrides de curadoria inválidos: {exc}"}]

    replacements = data.get("replacements") if isinstance(data, dict) else None
    repeated = data.get("repeated_header_cleanup") if isinstance(data, dict) else None
    if not isinstance(replacements, dict) and not isinstance(repeated, dict):
        return {}, [
            {
                "path": config_label,
                "error": "Overrides de curadoria devem conter replacements ou repeated_header_cleanup.",
            }
        ]

    from dataset_schema_profiler.sources.overrides import load_path_overrides

    overrides: dict[str, Path] = {}
    for original_value, curated_value in load_path_overrides(config_path).items():
        if not isinstance(original_value, str) or not isinstance(curated_value, str):
            errors.append(
                {
                    "path": config_label,
                    "error": "Cada override deve mapear dois caminhos em formato string.",
                }
            )
            continue

        try:
            original_relative, _ = _resolve_dataset_relative_path(original_value, base_path)
            curated_relative, curated_path = _resolve_dataset_relative_path(
                curated_value,
                base_path,
            )
        except ValueError as exc:
            errors.append(
                {
                    "path": config_label,
                    "error": f"Override inválido {original_value!r}: {exc}.",
                }
            )
            continue

        if not _is_in_curated_directory(curated_path, base_path):
            errors.append(
                {
                    "path": config_label,
                    "error": (f"Destino de override não está em curated/: {curated_relative}"),
                }
            )
            continue
        if not curated_path.is_file():
            errors.append(
                {
                    "path": config_label,
                    "error": f"Arquivo curated não encontrado: {curated_relative}",
                }
            )
            continue

        overrides[original_relative] = curated_path

    return overrides, errors


def build_source_record(
    *,
    file_path: Path,
    base_path: Path,
    source_path: Path | None = None,
    raw_headers: list[str],
    header_row: int | None,
    encoding: str | None,
    delimiter: str | None,
    sheet_name: str | None = None,
    record_path: str | None = None,
    sampled_records: int | None = None,
    schema_inference: str | None = None,
    field_types: dict[str, list[str]] | None = None,
    sample_parse_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    source_path = source_path or file_path
    normalized_headers = normalize_headers(raw_headers)
    classification = classify_social_content(normalized_headers)
    stat = file_path.stat()

    source_suffix = ""
    if sheet_name is not None:
        source_suffix = f"#sheet={sheet_name}"
    elif record_path is not None:
        source_suffix = f"#records={record_path}"

    source_relative = relative_posix_path(source_path, base_path)
    analysis_relative = relative_posix_path(file_path, base_path)
    record = {
        "source_id": f"{source_relative}{source_suffix}",
        "file": source_path.name,
        "path": source_relative,
        "extension": file_path.suffix.lower(),
        "size_bytes": stat.st_size,
        "size_mib": round(stat.st_size / (1024 * 1024), 3),
        "sheet_name": sheet_name,
        "record_path": record_path,
        "encoding": encoding,
        "delimiter": delimiter,
        "header_row": header_row,
        "raw_headers": raw_headers,
        "normalized_headers": normalized_headers,
        "num_columns": len(normalized_headers),
        "schema_id": schema_fingerprint(normalized_headers),
        "sampled_records": sampled_records,
        "schema_inference": schema_inference,
        "field_types": field_types,
        "sample_parse_errors": sample_parse_errors or [],
        **classification,
    }
    if source_path != file_path:
        record["analysis_path"] = analysis_relative
        record["curation_override_applied"] = True
    return record


def inspect_supported_file(
    file_path: Path,
    base_path: Path,
    preview_rows: int,
    *,
    source_path: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Retorna fontes analisadas e erros encontrados para um arquivo."""

    source_path = source_path or file_path
    source_relative = relative_posix_path(source_path, base_path)
    analysis_relative = relative_posix_path(file_path, base_path)

    def error_record(**values: Any) -> dict[str, Any]:
        result = {"path": source_relative, **values}
        if source_path != file_path:
            result["analysis_path"] = analysis_relative
            result["curation_override_applied"] = True
        return result

    kind = SUPPORTED_EXTENSIONS[file_path.suffix.lower()]
    records: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    if kind == "csv":
        try:
            metadata = read_csv_headers(file_path, preview_rows)
            records.append(
                build_source_record(
                    file_path=file_path,
                    base_path=base_path,
                    source_path=source_path,
                    raw_headers=metadata["raw_headers"],
                    header_row=metadata["header_row"],
                    encoding=metadata["encoding"],
                    delimiter=metadata["delimiter"],
                    schema_inference="declared tabular header",
                )
            )
        except Exception as exc:
            errors.append(
                error_record(
                    sheet_name=None,
                    record_path=None,
                    error=str(exc),
                )
            )

        return records, errors

    if kind == "json" or kind == "jsonl":
        try:
            metadata = (
                read_json_structure(file_path, preview_rows)
                if kind == "json"
                else read_jsonl_structure(file_path, preview_rows)
            )
            records.append(
                build_source_record(
                    file_path=file_path,
                    base_path=base_path,
                    source_path=source_path,
                    raw_headers=metadata["raw_headers"],
                    header_row=None,
                    encoding=metadata["encoding"],
                    delimiter=None,
                    record_path=metadata["record_path"],
                    sampled_records=metadata["sampled_records"],
                    schema_inference=metadata["schema_inference"],
                    field_types=metadata["field_types"],
                    sample_parse_errors=metadata.get("sample_parse_errors", []),
                )
            )
        except Exception as exc:
            errors.append(
                error_record(
                    sheet_name=None,
                    record_path=None,
                    error=str(exc),
                )
            )

        return records, errors

    try:
        excel_sources = read_excel_sources(file_path, preview_rows)
    except Exception as exc:
        return [], [
            error_record(
                sheet_name=None,
                record_path=None,
                error=str(exc),
            )
        ]

    for source in excel_sources:
        if source["status"] != "ok":
            errors.append(
                error_record(
                    sheet_name=source.get("sheet_name"),
                    record_path=None,
                    error=source.get("error"),
                )
            )
            continue

        records.append(
            build_source_record(
                file_path=file_path,
                base_path=base_path,
                source_path=source_path,
                raw_headers=source["raw_headers"],
                header_row=source["header_row"],
                encoding=None,
                delimiter=None,
                sheet_name=source["sheet_name"],
                schema_inference="declared tabular header",
            )
        )

    return records, errors


def build_schema_groups(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa apenas schemas EXATAMENTE iguais após normalização sintática."""

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for source in sources:
        grouped[source["schema_id"]].append(source)

    schemas: list[dict[str, Any]] = []

    for schema_id, members in grouped.items():
        headers = sorted(set(members[0]["normalized_headers"]))

        raw_variants: dict[str, set[str]] = defaultdict(set)
        for member in members:
            for raw in member["raw_headers"]:
                normalized = normalize_header(raw)
                if normalized:
                    raw_variants[normalized].add(raw)

        classification = classify_social_content(headers)

        schemas.append(
            {
                "schema_id": schema_id,
                "headers": headers,
                "num_columns": len(headers),
                "count_sources": len(members),
                "count_files": len({member["path"] for member in members}),
                "count_logical_datasets": len(
                    {member.get("logical_dataset_id", member["path"]) for member in members}
                ),
                "logical_datasets": sorted(
                    {member.get("logical_dataset_id", member["path"]) for member in members}
                ),
                "is_social_content": classification["is_social_content"],
                "content_kind": classification["content_kind"],
                "content_kinds": classification["content_kinds"],
                "social_content_evidence": {
                    "text": classification["text_evidence"],
                    "temporal": classification["temporal_evidence"],
                    "kinds": classification["kind_evidence"],
                },
                "raw_header_variants": {
                    key: sorted(values) for key, values in sorted(raw_variants.items())
                },
                "sources": [member["source_id"] for member in members],
            }
        )

    schemas.sort(key=lambda item: (-item["count_sources"], item["schema_id"]))
    return schemas


def find_similar_schema_pairs(
    schemas: list[dict[str, Any]],
    threshold: float,
) -> list[dict[str, Any]]:
    """Lista schemas semelhantes sem fundi-los em um mesmo grupo."""

    similar: list[dict[str, Any]] = []

    for left, right in combinations(schemas, 2):
        similarity = schema_similarity(left["headers"], right["headers"])
        if similarity < threshold or similarity >= 1.0:
            continue

        left_headers = set(left["headers"])
        right_headers = set(right["headers"])

        similar.append(
            {
                "schema_a": left["schema_id"],
                "schema_b": right["schema_id"],
                "similarity": round(similarity, 6),
                "only_a": sorted(left_headers - right_headers),
                "only_b": sorted(right_headers - left_headers),
            }
        )

    similar.sort(key=lambda item: (-item["similarity"], item["schema_a"], item["schema_b"]))
    return similar


def file_sha256(file_path: Path, chunk_size: int = 8 * 1024 * 1024) -> str:
    """Calcula SHA-256 em streaming, sem carregar o arquivo inteiro na memória."""

    digest = hashlib.sha256()
    with file_path.open("rb") as file:
        while chunk := file.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def analyze_duplicate_files(
    files: list[Path],
    base_path: Path,
    hash_mode: str,
    analysis_paths: dict[Path, Path] | None = None,
) -> dict[str, Any]:
    """Detecta arquivos físicos idênticos por tamanho + SHA-256.

    ``candidates`` (padrão) calcula hash apenas para grupos de mesmo tamanho,
    evitando uma leitura completa de arquivos grandes que não têm candidato a
    duplicata. ``all`` calcula hash de todos os arquivos; ``none`` desativa.
    """

    if hash_mode not in {"none", "candidates", "all"}:
        raise ValueError(f"Modo de hash inválido: {hash_mode}")

    analysis_paths = analysis_paths or {}

    def effective_path(file_path: Path) -> Path:
        return analysis_paths.get(file_path, file_path)

    by_size: dict[int, list[Path]] = defaultdict(list)
    for file_path in files:
        by_size[effective_path(file_path).stat().st_size].append(file_path)

    if hash_mode == "none":
        to_hash: list[Path] = []
    elif hash_mode == "all":
        to_hash = list(files)
    else:
        to_hash = [
            file_path
            for same_size_files in by_size.values()
            if len(same_size_files) > 1
            for file_path in same_size_files
        ]

    hashes: dict[str, str] = {}
    for index, file_path in enumerate(sorted(to_hash), start=1):
        relative = relative_posix_path(file_path, base_path)
        analysis_path = effective_path(file_path)
        analysis_relative = relative_posix_path(analysis_path, base_path)
        suffix = "" if analysis_path == file_path else f" -> {analysis_relative}"
        print(f"[hash {index}/{len(to_hash)}] {relative}{suffix}")
        hashes[relative] = file_sha256(analysis_path)

    by_hash: dict[tuple[int, str], list[str]] = defaultdict(list)
    for file_path in to_hash:
        relative = relative_posix_path(file_path, base_path)
        digest = hashes[relative]
        by_hash[(effective_path(file_path).stat().st_size, digest)].append(relative)

    duplicate_groups = []
    for (size_bytes, digest), members in by_hash.items():
        if len(members) < 2:
            continue
        duplicate_groups.append(
            {
                "sha256": digest,
                "size_bytes": size_bytes,
                "count_files": len(members),
                "files": sorted(members),
            }
        )

    duplicate_groups.sort(key=lambda item: (-item["size_bytes"], item["sha256"]))

    return {
        "hash_mode": hash_mode,
        "hashed_files": len(to_hash),
        "hashes": hashes,
        "duplicate_groups": duplicate_groups,
        "duplicate_physical_files": sum(group["count_files"] for group in duplicate_groups),
    }


def _manifest_paths(base_path: Path) -> list[Path]:
    return sorted(
        [
            path
            for path in _walk_files_without_curated(base_path)
            if path.name.lower() in MANIFEST_FILENAMES
        ],
        key=lambda path: path.as_posix().lower(),
    )


def load_dataset_manifests(
    base_path: Path,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Carrega manifests que agrupam vários arquivos em um dataset lógico.

    Formato mínimo::

        {
          "dataset_id": "twitter_dataset_x",
          "parts": ["part_01.csv", "part_02.csv"]
        }

    ``part_glob`` também é aceito (string ou lista), por exemplo
    ``"part_*.csv"``. Caminhos são relativos ao diretório do manifesto.
    """

    manifests: list[dict[str, Any]] = []
    file_map: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []

    for manifest_path in _manifest_paths(base_path):
        relative_manifest = relative_posix_path(manifest_path, base_path)

        try:
            with manifest_path.open("r", encoding="utf-8-sig") as file:
                data = json.load(file)
        except Exception as exc:
            errors.append({"path": relative_manifest, "error": f"Manifest inválido: {exc}"})
            continue

        if not isinstance(data, dict):
            errors.append({"path": relative_manifest, "error": "Manifest deve ser um objeto JSON."})
            continue

        dataset_id = str(data.get("dataset_id", "")).strip()
        if not dataset_id:
            errors.append(
                {"path": relative_manifest, "error": "Campo obrigatório 'dataset_id' ausente."}
            )
            continue

        manifest_dir = manifest_path.parent
        matched_paths: set[Path] = set()

        parts = data.get("parts", [])
        if parts is None:
            parts = []
        if not isinstance(parts, list) or not all(isinstance(item, str) for item in parts):
            errors.append(
                {"path": relative_manifest, "error": "'parts' deve ser uma lista de caminhos."}
            )
            continue

        for part in parts:
            matched_paths.add((manifest_dir / part).resolve())

        part_glob = data.get("part_glob", [])
        if isinstance(part_glob, str):
            part_glob = [part_glob]
        if part_glob is None:
            part_glob = []
        if not isinstance(part_glob, list) or not all(isinstance(item, str) for item in part_glob):
            errors.append(
                {
                    "path": relative_manifest,
                    "error": "'part_glob' deve ser string ou lista de strings.",
                }
            )
            continue

        for pattern in part_glob:
            matched_paths.update(
                path.resolve()
                for path in manifest_dir.glob(pattern)
                if path.is_file() and not _is_in_curated_directory(path.resolve(), base_path)
            )

        curated_parts = {
            path for path in matched_paths if _is_in_curated_directory(path, base_path)
        }
        for curated_part in sorted(curated_parts):
            errors.append(
                {
                    "path": relative_manifest,
                    "error": (
                        "Parte declarada em curated/ foi ignorada; manifests devem apontar "
                        f"para o original: {relative_posix_path(curated_part, base_path)}"
                    ),
                }
            )
        matched_paths.difference_update(curated_parts)

        if not matched_paths:
            errors.append(
                {
                    "path": relative_manifest,
                    "error": "Manifest não selecionou nenhum arquivo físico.",
                }
            )
            continue

        resolved_parts: list[str] = []
        manifest_metadata = {
            "dataset_id": dataset_id,
            "name": data.get("name") or dataset_id,
            "platform": data.get("platform"),
            "original_file": data.get("original_file"),
            "original_record_count": data.get("original_record_count"),
            "original_line_count": data.get("original_line_count"),
            "split": bool(data.get("split", len(matched_paths) > 1)),
            "notes": data.get("notes"),
            "manifest_path": relative_manifest,
            "origin": "manifest",
        }

        for physical_path in sorted(matched_paths):
            if not physical_path.exists():
                errors.append(
                    {
                        "path": relative_manifest,
                        "error": f"Parte declarada não encontrada: {physical_path}",
                    }
                )
                continue

            try:
                relative_part = relative_posix_path(physical_path, base_path)
            except Exception:
                relative_part = physical_path.as_posix()

            if relative_part in file_map:
                errors.append(
                    {
                        "path": relative_manifest,
                        "error": (
                            f"Arquivo já associado a outro dataset lógico: {relative_part} "
                            f"({file_map[relative_part]['dataset_id']})."
                        ),
                    }
                )
                continue

            file_map[relative_part] = manifest_metadata
            resolved_parts.append(relative_part)

        manifests.append(
            {
                **manifest_metadata,
                "resolved_parts": resolved_parts,
                "num_physical_files": len(resolved_parts),
            }
        )

    return manifests, file_map, errors


def _implicit_logical_dataset_id(relative_path: str) -> str:
    digest = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:12]
    return f"dataset_{digest}"


def _platform_hint(relative_path: str) -> str | None:
    parts = Path(relative_path).parts
    return parts[0] if parts else None


def attach_logical_dataset_metadata(
    sources: list[dict[str, Any]],
    manifest_file_map: dict[str, dict[str, Any]],
    hashes: dict[str, str],
) -> None:
    """Adiciona identidade de arquivo físico e dataset lógico a cada fonte."""

    for source in sources:
        relative_path = source["path"]
        manifest = manifest_file_map.get(relative_path)

        if manifest is not None:
            source["logical_dataset_id"] = manifest["dataset_id"]
            source["logical_dataset_name"] = manifest["name"]
            source["logical_dataset_origin"] = "manifest"
            source["platform_hint"] = manifest.get("platform") or _platform_hint(relative_path)
        else:
            source["logical_dataset_id"] = _implicit_logical_dataset_id(relative_path)
            source["logical_dataset_name"] = relative_path
            source["logical_dataset_origin"] = "implicit_single_file"
            source["platform_hint"] = _platform_hint(relative_path)

        source["physical_file_sha256"] = hashes.get(relative_path)


def build_logical_datasets(
    sources: list[dict[str, Any]],
    manifests: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Resume arquivos/fontes físicos sob a identidade de dataset lógico."""

    manifest_by_id = {manifest["dataset_id"]: manifest for manifest in manifests}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for source in sources:
        grouped[source["logical_dataset_id"]].append(source)

    logical_datasets: list[dict[str, Any]] = []
    for dataset_id, members in grouped.items():
        physical_files = sorted({member["path"] for member in members})
        schema_ids = sorted({member["schema_id"] for member in members})
        manifest = manifest_by_id.get(dataset_id)

        size_by_file: dict[str, int] = {}
        for member in members:
            size_by_file.setdefault(member["path"], member["size_bytes"])

        content_kinds = sorted(
            {kind for member in members for kind in member.get("content_kinds", [])}
        )

        logical_content_kind = (
            "unknown"
            if not content_kinds
            else content_kinds[0]
            if len(content_kinds) == 1
            else "mixed"
        )

        logical_datasets.append(
            {
                "dataset_id": dataset_id,
                "name": (manifest or {}).get("name") or members[0]["logical_dataset_name"],
                "platform": (manifest or {}).get("platform") or members[0].get("platform_hint"),
                "origin": "manifest" if manifest else "implicit_single_file",
                "manifest_path": (manifest or {}).get("manifest_path"),
                "split": (manifest or {}).get("split", len(physical_files) > 1),
                "original_file": (manifest or {}).get("original_file"),
                "original_record_count": (manifest or {}).get("original_record_count"),
                "original_line_count": (manifest or {}).get("original_line_count"),
                "num_physical_files": len(physical_files),
                "physical_files": physical_files,
                "num_sources": len(members),
                "source_ids": sorted(member["source_id"] for member in members),
                "schema_ids": schema_ids,
                "num_exact_schemas": len(schema_ids),
                "total_size_bytes": sum(size_by_file.values()),
                "is_social_content": any(member["is_social_content"] for member in members),
                "content_kind": logical_content_kind,
                "content_kinds": content_kinds,
            }
        )

    logical_datasets.sort(key=lambda item: (str(item.get("platform") or ""), item["dataset_id"]))
    return logical_datasets


def analyze_datasets(
    base_path: Path,
    *,
    preview_rows: int,
    similarity_threshold: float,
    hash_mode: str,
    curation_overrides_path: Path | None = DEFAULT_CURATION_OVERRIDES_PATH,
) -> dict[str, Any]:
    base_path = base_path.resolve()

    if not base_path.exists():
        raise FileNotFoundError(f"Diretório não encontrado: {base_path}")
    if not base_path.is_dir():
        raise NotADirectoryError(f"O caminho informado não é um diretório: {base_path}")

    manifest_paths = set(_manifest_paths(base_path))
    manifests, manifest_file_map, manifest_errors = load_dataset_manifests(base_path)
    curation_overrides, curation_errors = load_curation_overrides(
        base_path,
        curation_overrides_path,
    )

    # Manifests são metadados; curated/ só é acessado por override explícito.
    files = sorted(
        (path for path in _walk_files_without_curated(base_path) if path not in manifest_paths),
        key=lambda path: path.as_posix().lower(),
    )

    files_by_relative = {relative_posix_path(path, base_path): path for path in files}
    analysis_paths: dict[Path, Path] = {}
    for original_relative, curated_path in curation_overrides.items():
        original_path = files_by_relative.get(original_relative)
        if original_path is None:
            curation_errors.append(
                {
                    "path": original_relative,
                    "error": "Original de override não encontrado na descoberta normal.",
                }
            )
            continue
        analysis_paths[original_path] = curated_path

    def effective_path(file_path: Path) -> Path:
        return analysis_paths.get(file_path, file_path)

    supported_files = [
        path for path in files if effective_path(path).suffix.lower() in SUPPORTED_EXTENSIONS
    ]
    unsupported_files = [
        path for path in files if effective_path(path).suffix.lower() not in SUPPORTED_EXTENSIONS
    ]

    sources: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = [*manifest_errors, *curation_errors]

    for index, source_path in enumerate(supported_files, start=1):
        file_path = effective_path(source_path)
        relative = relative_posix_path(source_path, base_path)
        analysis_relative = relative_posix_path(file_path, base_path)
        suffix = "" if source_path == file_path else f" -> {analysis_relative}"
        print(f"[{index}/{len(supported_files)}] Processando: {relative}{suffix}")

        file_sources, file_errors = inspect_supported_file(
            file_path,
            base_path,
            preview_rows,
            source_path=source_path,
        )
        sources.extend(file_sources)
        errors.extend(file_errors)

    duplicate_analysis = analyze_duplicate_files(
        files,
        base_path,
        hash_mode,
        analysis_paths,
    )
    attach_logical_dataset_metadata(
        sources,
        manifest_file_map,
        duplicate_analysis["hashes"],
    )

    schemas = build_schema_groups(sources)
    similar_pairs = find_similar_schema_pairs(schemas, similarity_threshold)
    logical_datasets = build_logical_datasets(sources, manifests)

    extension_counts = Counter(path.suffix.lower() or "<sem_extensao>" for path in files)
    supported_extension_counts = Counter(source["extension"] for source in sources)
    inference_counts = Counter(source["schema_inference"] for source in sources)

    social_content_sources = sum(1 for source in sources if source["is_social_content"])
    content_kind_counts = Counter(source["content_kind"] for source in sources)
    logical_content_kind_counts = Counter(dataset["content_kind"] for dataset in logical_datasets)

    return {
        "metadata": {
            "profiler_version": PROFILER_VERSION,
            "generated_at_utc": datetime.now(UTC).isoformat(),
            "base_path": base_path.as_posix(),
            "schema_definition": (
                "exact normalized structural field set; nested JSON object fields use dot paths"
            ),
            "header_normalization": "syntactic only; no semantic alias mapping",
            "social_content_classification": (
                "heuristic based on structural field names; comments are valid social content"
            ),
            "logical_dataset_policy": (
                "physical files listed in dataset-manifest.json are grouped as one "
                "logical dataset; otherwise each physical file is one implicit logical dataset"
            ),
            "curation_override_policy": (
                "curated/ is excluded from normal discovery; an original keeps its source identity "
                "while an explicitly configured curated replacement is read for analysis"
            ),
            "curation_overrides_config": (
                curation_overrides_path.resolve().as_posix()
                if curation_overrides_path is not None
                else None
            ),
            "duplicate_detection": (
                "physical-file equality confirmed by SHA-256; candidate mode hashes only "
                "same-size files"
            ),
            "hash_mode": hash_mode,
            "json_array_policy": (
                "arrays inside records are represented as one field and are not expanded"
            ),
            "json_schema_inference": (
                "union of structural fields observed in up to preview_rows sampled records"
            ),
            "similarity_metric": "Jaccard",
            "similarity_threshold": similarity_threshold,
            "preview_rows": preview_rows,
        },
        "summary": {
            "total_files_found": len(files),
            "physical_files_found": len(files),
            "manifest_files_found": len(manifest_paths),
            "supported_files_found": len(supported_files),
            "unsupported_files_found": len(unsupported_files),
            "logical_datasets_found": len(logical_datasets),
            "sources_analyzed": len(sources),
            "curation_overrides_configured": len(curation_overrides),
            "curation_overrides_applied": len(analysis_paths),
            "sources_with_errors": len(errors),
            "social_content_sources": social_content_sources,
            "non_social_content_sources": len(sources) - social_content_sources,
            "content_kind_counts": dict(sorted(content_kind_counts.items())),
            "logical_dataset_content_kind_counts": dict(
                sorted(logical_content_kind_counts.items())
            ),
            "num_exact_schemas": len(schemas),
            "num_similar_schema_pairs": len(similar_pairs),
            "duplicate_groups": len(duplicate_analysis["duplicate_groups"]),
            "duplicate_physical_files": duplicate_analysis["duplicate_physical_files"],
            "hashed_files": duplicate_analysis["hashed_files"],
            "extensions_found": dict(sorted(extension_counts.items())),
            "analyzed_extensions": dict(sorted(supported_extension_counts.items())),
            "schema_inference_methods": dict(sorted(inference_counts.items())),
        },
        "manifests": manifests,
        "curation_overrides": [
            {
                "original_path": relative_posix_path(original_path, base_path),
                "analysis_path": relative_posix_path(curated_path, base_path),
            }
            for original_path, curated_path in sorted(
                analysis_paths.items(),
                key=lambda item: item[0].as_posix().lower(),
            )
        ],
        "logical_datasets": logical_datasets,
        "schemas": schemas,
        "similar_schema_pairs": similar_pairs,
        "duplicate_analysis": {
            key: value for key, value in duplicate_analysis.items() if key != "hashes"
        },
        "sources": sources,
        "errors": errors,
        "unsupported_files": [
            {
                "path": relative_posix_path(path, base_path),
                "extension": effective_path(path).suffix.lower(),
                "size_bytes": effective_path(path).stat().st_size,
                "sha256": duplicate_analysis["hashes"].get(relative_posix_path(path, base_path)),
                **(
                    {
                        "analysis_path": relative_posix_path(effective_path(path), base_path),
                        "curation_override_applied": True,
                    }
                    if effective_path(path) != path
                    else {}
                ),
            }
            for path in unsupported_files
        ],
    }


def save_report(report: dict[str, Any], output_file: Path) -> None:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=2, ensure_ascii=False)
        file.write("\n")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Caracteriza arquivos de datasets e identifica schemas exatos a partir "
            "de cabeçalhos ou atributos estruturais, sem aplicar harmonização semântica."
        )
    )

    parser.add_argument(
        "dataset_path",
        nargs="?",
        type=Path,
        default=Path("./datasets"),
        help="Diretório raiz dos datasets (padrão: ./datasets).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=Path("schema_report.json"),
        help="Arquivo JSON de saída (padrão: schema_report.json).",
    )
    parser.add_argument(
        "--preview-rows",
        type=int,
        default=20,
        help=(
            "Máximo de linhas/registros iniciais usados para detectar cabeçalhos "
            "ou inferir schemas JSON (padrão: 20)."
        ),
    )
    parser.add_argument(
        "--similarity-threshold",
        type=float,
        default=0.95,
        help="Limiar Jaccard para listar pares de schemas semelhantes (padrão: 0.95).",
    )
    parser.add_argument(
        "--hash-mode",
        choices=("none", "candidates", "all"),
        default="candidates",
        help=(
            "Estratégia de SHA-256: 'candidates' calcula apenas para arquivos de mesmo "
            "tamanho (padrão), 'all' calcula para todos e 'none' desativa."
        ),
    )
    parser.add_argument(
        "--curation-overrides",
        type=Path,
        default=DEFAULT_CURATION_OVERRIDES_PATH,
        help=(
            "JSON de substituições original -> curated (padrão: "
            "config/curation_overrides.json do projeto)."
        ),
    )

    args = parser.parse_args()

    if args.preview_rows < 1:
        parser.error("--preview-rows deve ser maior ou igual a 1.")
    if not 0.0 <= args.similarity_threshold <= 1.0:
        parser.error("--similarity-threshold deve estar entre 0 e 1.")

    return args


def main() -> None:
    args = parse_args()

    report = analyze_datasets(
        args.dataset_path,
        preview_rows=args.preview_rows,
        similarity_threshold=args.similarity_threshold,
        hash_mode=args.hash_mode,
        curation_overrides_path=args.curation_overrides,
    )
    save_report(report, args.output)

    summary = report["summary"]
    print(f"\nDataset Schema Profiler v{PROFILER_VERSION}")
    print("Análise concluída.")
    print(f"Relatório: {args.output}")
    print(f"Arquivos físicos encontrados: {summary['physical_files_found']}")
    print(f"Datasets lógicos: {summary['logical_datasets_found']}")
    print(f"Fontes analisadas: {summary['sources_analyzed']}")
    print(f"Overrides curated aplicados: {summary['curation_overrides_applied']}")
    print(f"Schemas exatos: {summary['num_exact_schemas']}")
    print(f"Fontes de conteúdo social: {summary['social_content_sources']}")
    print(f"Grupos de arquivos duplicados: {summary['duplicate_groups']}")
    print(f"Erros: {summary['sources_with_errors']}")


if __name__ == "__main__":
    main()
