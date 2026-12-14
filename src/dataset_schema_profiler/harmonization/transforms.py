"""Transformações puras do mapping canônico, extraídas do validador empírico."""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

NULL_TOKENS = {"null", "none", "nan", "nat", "n/a", "na"}
URL_KEY_HINTS = {
    "url",
    "src",
    "source",
    "href",
    "link",
    "uri",
    "display_url",
    "media_url",
    "video_url",
    "image_url",
    "audio_url",
    "download_url",
    "thumbnail_url",
    "thumbnail",
}
CONTENT_POST_KINDS = {
    "post",
    "posts",
    "publication",
    "content",
    "reply",
    "replies",
    "quote",
    "quotes",
    "repost",
    "reposts",
    "retweet",
    "retweets",
    "forward",
    "forwards",
}
CONTENT_COMMENT_KINDS = {"comment", "comments"}
INSTAGRAM_CONTENT_PATH_RE = re.compile(
    r"^/(?:[A-Za-z0-9._]+/)?(?:p|reel|tv)/([A-Za-z0-9_-]+)(?:/[^/?#]+)?/?$",
    re.IGNORECASE,
)
ISO_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+(?:\.\d+)?)D)?"
    r"(?:T(?:(?P<hours>\d+(?:\.\d+)?)H)?"
    r"(?:(?P<minutes>\d+(?:\.\d+)?)M)?"
    r"(?:(?P<seconds>\d+(?:\.\d+)?)S)?)?$",
    re.IGNORECASE,
)


def instagram_content_permalink_or_skip(value: Any) -> TransformResult:
    normalized = normalize_url(value)

    if normalized.status != "success":
        return normalized

    url = str(normalized.values[0])
    parts = urlsplit(url)

    host = parts.netloc.lower()
    if host not in {"instagram.com", "www.instagram.com"}:
        return TransformResult.failed("not_instagram_url")

    if INSTAGRAM_CONTENT_PATH_RE.match(parts.path):
        return TransformResult.success(url)

    if re.match(r"^/(?:p|reel|tv)/", parts.path, re.IGNORECASE):
        return TransformResult.failed("malformed_instagram_content_permalink")

    return TransformResult.skipped("not_content_permalink")


def instagram_shortcode_from_permalink_or_skip(value: Any) -> TransformResult:
    normalized = normalize_url(value)

    if normalized.status != "success":
        return normalized

    url = str(normalized.values[0])
    parts = urlsplit(url)

    host = parts.netloc.lower()
    if host not in {"instagram.com", "www.instagram.com"}:
        return TransformResult.failed("not_instagram_url")

    match = INSTAGRAM_CONTENT_PATH_RE.match(parts.path)

    if match:
        return TransformResult.success(match.group(1))

    if re.match(r"^/(?:p|reel|tv)/", parts.path, re.IGNORECASE):
        return TransformResult.failed("malformed_instagram_content_permalink")

    return TransformResult.skipped("not_content_permalink")


def instagram_shortcode_or_skip(value: Any) -> TransformResult:
    """Aceita apenas o namespace textual de shortcode de posts."""
    shortcode = str(value).strip()
    if re.fullmatch(r"[A-Za-z0-9_-]+", shortcode) and not shortcode.isdigit():
        return TransformResult.success(shortcode)
    return TransformResult.skipped("not_exact_instagram_shortcode")


def facebook_post_id_from_permalink_or_skip(value: Any) -> TransformResult:
    """Extrai o ID do post apenas de caminhos de permalink conhecidos."""
    normalized = normalize_url(value)
    if normalized.status != "success":
        return normalized
    parts = urlsplit(str(normalized.values[0]))
    if parts.netloc.lower() not in {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
        "web.facebook.com",
    }:
        return TransformResult.skipped("not_facebook_permalink")
    segments = [part for part in parts.path.split("/") if part]
    if (
        len(segments) == 4
        and segments[0].lower() == "groups"
        and segments[1].isdigit()
        and segments[2].lower() == "permalink"
        and segments[3].isdigit()
    ):
        return TransformResult.success(segments[3])
    if (
        len(segments) >= 3
        and segments[1].lower() in {"posts", "videos", "photos", "reel"}
        and segments[-1].isdigit()
    ):
        return TransformResult.success(segments[-1])
    if len(segments) == 2 and segments[0].lower() == "reel" and segments[1].isdigit():
        return TransformResult.success(segments[1])
    if any(part.lower() in {"posts", "videos", "photos", "reel", "permalink"} for part in segments):
        return TransformResult.failed("malformed_facebook_post_permalink")
    return TransformResult.skipped("not_post_permalink")


def facebook_direct_post_id_or_skip(value: Any) -> TransformResult:
    """Mantém apenas a URL numérica direta dos exportadores COP30 auditados."""
    normalized = normalize_url(value)
    if normalized.status != "success":
        return normalized
    parts = urlsplit(str(normalized.values[0]))
    if parts.netloc.lower() not in {"facebook.com", "www.facebook.com"}:
        return TransformResult.skipped("not_facebook_post_url")
    if re.fullmatch(r"/\d+/?", parts.path) and not parts.query:
        return TransformResult.success(parts.path.strip("/"))
    return TransformResult.skipped("not_direct_post_url")


def facebook_post_url_or_skip(value: Any) -> TransformResult:
    """Evita que URL de página concorra com permalink de post."""
    normalized = normalize_url(value)
    if normalized.status != "success":
        return normalized
    parts = urlsplit(str(normalized.values[0]))
    if parts.netloc.lower() in {"facebook.com", "www.facebook.com"}:
        segments = [part for part in parts.path.split("/") if part]
        if len(segments) == 1 and not parts.query:
            return TransformResult.skipped("facebook_page_url_not_post")
    return normalized


def facebook_mixed_source_kind(context: dict[str, Any]) -> str:
    """Distingue PAGE e GROUP pelos permalinks da fonte mista auditada."""
    url = context.get("source_url")
    result = facebook_post_id_from_permalink_or_skip(url)
    if result.status != "success":
        return "UNKNOWN"
    path = urlsplit(str(normalize_url(url).values[0])).path
    return "GROUP" if path.lower().startswith("/groups/") else "PAGE"


def norm_platform(value: Any) -> str:
    return str(value or "").strip().upper()


def normalize_header(header: Any) -> str:
    value = str(header or "").strip().lower()
    value = re.sub(r"\s+", "_", value)
    value = re.sub(r"[^\w\.]", "_", value, flags=re.UNICODE)
    value = re.sub(r"_+", "_", value)
    return value.strip("_")


def is_semantically_empty_structure(value: Any) -> bool:
    parsed = parse_structured_value(value)

    if isinstance(parsed, dict):
        if not parsed:
            return True
        return all(
            is_nullish(item) or is_semantically_empty_structure(item) for item in parsed.values()
        )

    if isinstance(parsed, (list, tuple, set)):
        if not parsed:
            return True
        return all(is_nullish(item) or is_semantically_empty_structure(item) for item in parsed)

    return False


def is_nullish(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return True
        if stripped.lower() in NULL_TOKENS:
            return True
    return False


def non_null_values(values: Iterable[Any]) -> list[Any]:
    return [value for value in values if not is_nullish(value)]


@dataclass
class TransformResult:
    status: str  # success | failed | skipped
    values: list[Any] = field(default_factory=list)
    reason: str = ""

    @classmethod
    def success(cls, value: Any) -> TransformResult:
        if isinstance(value, list):
            values = non_null_values(value)
        else:
            values = [] if is_nullish(value) else [value]
        if not values:
            return cls("failed", [], "transformation_produced_no_value")
        return cls("success", values, "")

    @classmethod
    def failed(cls, reason: str) -> TransformResult:
        return cls("failed", [], reason)

    @classmethod
    def skipped(cls, reason: str) -> TransformResult:
        return cls("skipped", [], reason)


def normalize_text(value: Any) -> TransformResult:
    if isinstance(value, (dict, list, tuple)):
        try:
            value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        except Exception:
            value = str(value)
    text = str(value).strip()
    if not text:
        return TransformResult.failed("empty_after_text_normalization")
    return TransformResult.success(text)


def preserve_identifier_as_string(value: Any) -> TransformResult:
    """Preserva texto lexical e inteiros; rejeita floats sem prova de precisão."""
    if isinstance(value, bool):
        return TransformResult.success("1" if value else "0")
    if isinstance(value, int):
        return TransformResult.success(str(value))
    if isinstance(value, float):
        # Sem o valor lexical de origem, não há prova da precisão do identificador.
        return TransformResult.failed("identifier_float_precision_unverified")
    text = str(value).strip()
    if not text:
        return TransformResult.failed("empty_identifier")
    return TransformResult.success(text)


def normalize_username(value: Any) -> TransformResult:
    text = str(value).strip()
    while text.startswith("@"):
        text = text[1:].strip()
    if not text:
        return TransformResult.failed("empty_username")
    if any(char.isspace() for char in text):
        # Algumas fontes podem trazer display name em campo erroneamente mapeado.
        # Isso deve aparecer como falha, em vez de ser silenciosamente alterado.
        return TransformResult.failed("username_contains_whitespace")
    return TransformResult.success(text)


def normalize_url(value: Any) -> TransformResult:
    text = str(value).strip()
    if not text:
        return TransformResult.failed("empty_url")

    if len(text) >= 2 and (
        (text.startswith('"') and text.endswith('"'))
        or (text.startswith("'") and text.endswith("'"))
    ):
        text = text[1:-1].strip()

    if text.startswith("//"):
        text = "https:" + text
    elif text.lower().startswith("www.") or (
        "://" not in text and re.match(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?:/|$)", text)
    ):
        text = "https://" + text

    try:
        parts = urlsplit(text)
    except ValueError:
        return TransformResult.failed("invalid_url")

    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return TransformResult.failed("unsupported_or_incomplete_url")

    host = parts.netloc.lower()
    scheme = parts.scheme.lower()
    normalized = urlunsplit((scheme, host, parts.path, parts.query, parts.fragment))
    return TransformResult.success(normalized)


def normalize_language(value: Any) -> TransformResult:
    text = str(value).strip().replace("_", "-").lower()
    if not text:
        return TransformResult.failed("empty_language")
    # Conservador o suficiente para aceitar códigos usuais (pt, pt-br, eng),
    # mas rejeitar textos arbitrários.
    if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,8})*", text):
        return TransformResult.failed("invalid_language_code")
    return TransformResult.success(text)


def normalize_boolean_value(value: Any) -> tuple[bool | None, str | None]:
    if isinstance(value, bool):
        return value, None
    if isinstance(value, int) and value in {0, 1}:
        return bool(value), None
    if isinstance(value, float) and not math.isnan(value) and value in {0.0, 1.0}:
        return bool(int(value)), None

    text = str(value).strip().lower()
    truthy = {"1", "true", "t", "yes", "y", "sim", "s"}
    falsy = {"0", "false", "f", "no", "n", "não", "nao"}
    if text in truthy:
        return True, None
    if text in falsy:
        return False, None
    return None, "invalid_boolean"


def normalize_boolean(value: Any) -> TransformResult:
    parsed, error = normalize_boolean_value(value)
    if error:
        return TransformResult.failed(error)
    return TransformResult.success(parsed)


def parse_non_negative_integer(value: Any) -> TransformResult:
    if isinstance(value, bool):
        return TransformResult.failed("boolean_is_not_integer_metric")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float):
        if math.isnan(value) or not value.is_integer():
            return TransformResult.failed("non_integral_numeric_value")
        number = int(value)
    else:
        text = str(value).strip()
        # remove espaços de milhar; aceita 123.0; não adivinha separadores
        text = re.sub(r"\s+", "", text)
        if re.fullmatch(r"[+-]?\d+\.0+", text):
            text = text.split(".", 1)[0]
        if not re.fullmatch(r"[+-]?\d+", text):
            # Formato 1,234 é razoavelmente comum como separador de milhar.
            if re.fullmatch(r"\d{1,3}(?:,\d{3})+", text):
                text = text.replace(",", "")
            else:
                return TransformResult.failed("invalid_integer")
        number = int(text)

    if number < 0:
        return TransformResult.failed("negative_integer")
    return TransformResult.success(number)


def parse_datetime_value(value: Any) -> datetime | None:  # noqa: C901
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        numeric = float(value)
        if math.isnan(numeric):
            return None
        # Unix seconds / milliseconds / microseconds.
        absolute = abs(numeric)
        if absolute >= 1e14:
            numeric /= 1_000_000
        elif absolute >= 1e11:
            numeric /= 1_000
        try:
            return datetime.fromtimestamp(numeric, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None

    text = str(value).strip()
    if not text:
        return None

    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        try:
            return parse_datetime_value(float(text))
        except Exception:
            return None

    # Primeiro tenta ISO, inclusive sufixo Z.
    iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        return datetime.fromisoformat(iso_text)
    except ValueError:
        pass

    # dateutil normalmente já é dependência indireta de pandas. O script
    # continua funcional sem ela, usando um conjunto explícito de formatos.
    try:
        from dateutil import parser as dateutil_parser  # type: ignore

        return dateutil_parser.parse(text)
    except Exception:
        pass

    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y/%m/%d %H:%M:%S",
        "%d/%m/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M:%S",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%a %b %d %H:%M:%S %z %Y",  # Twitter clássico
    )
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_datetime_transform(value: Any) -> TransformResult:
    parsed = parse_datetime_value(value)
    if parsed is None:
        return TransformResult.failed("invalid_datetime")
    if parsed.tzinfo is None:
        return TransformResult.success(parsed.isoformat())
    return TransformResult.success(parsed.astimezone(UTC).isoformat())


def parse_published_datetime_candidate(value: Any) -> datetime | None:
    """Rejeita uma hora isolada antes do parser que usaria a data da execução."""
    if re.search(r"\b(?:BRT|BRST)\b", str(value), flags=re.IGNORECASE):
        return None
    if re.fullmatch(
        r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:AM|PM)?",
        str(value).strip(),
        flags=re.IGNORECASE,
    ):
        return None
    return parse_datetime_value(value)


def parse_datetime_brazil_abbreviation(value: Any) -> TransformResult:
    """Converte BRT e BRST com offsets distintos, preservando o relógio informado."""
    text = str(value).strip()
    match = re.search(r"\b(BRT|BRST)\b", text, flags=re.IGNORECASE)
    if not match:
        return parse_published_datetime_utc_convention(value)

    token = match.group(1).upper()
    without_token = (text[: match.start()] + text[match.end() :]).strip()
    without_token = re.sub(r"\s+", " ", without_token)
    parsed = parse_published_datetime_candidate(without_token)
    if parsed is None:
        return TransformResult.failed("invalid_datetime")
    if parsed.tzinfo is not None and parsed.utcoffset() is not None:
        return TransformResult.failed("timezone_token_with_aware_datetime")

    offset = timedelta(hours=-3 if token == "BRT" else -2)
    return TransformResult.success(parsed.replace(tzinfo=timezone(offset)).isoformat())


def parse_published_datetime_utc_convention(value: Any) -> TransformResult:
    """Garante timezone em published_at; UTC ingênuo é convenção sem deslocamento."""
    parsed = parse_published_datetime_candidate(value)
    if parsed is None:
        return TransformResult.failed("invalid_datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=UTC)
    return TransformResult.success(parsed.astimezone(UTC).isoformat())


def parse_published_datetime_sao_paulo(value: Any) -> TransformResult:
    """Recupera America/Sao_Paulo quando a proveniência direta foi comprovada."""
    parsed = parse_published_datetime_candidate(value)
    if parsed is None:
        return TransformResult.failed("invalid_datetime")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
    return TransformResult.success(parsed.astimezone(UTC).isoformat())


def parse_duration_seconds(value: Any) -> TransformResult:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if math.isnan(number) or number < 0:
            return TransformResult.failed("invalid_duration")
        return TransformResult.success(int(number) if number.is_integer() else number)

    text = str(value).strip()
    if not text:
        return TransformResult.failed("empty_duration")

    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        number = float(text)
        return TransformResult.success(int(number) if number.is_integer() else number)

    match = ISO_DURATION_RE.match(text)
    if match:
        days = float(match.group("days") or 0)
        hours = float(match.group("hours") or 0)
        minutes = float(match.group("minutes") or 0)
        seconds = float(match.group("seconds") or 0)
        total = days * 86400 + hours * 3600 + minutes * 60 + seconds
        return TransformResult.success(int(total) if total.is_integer() else total)

    if re.fullmatch(r"\d{1,3}:\d{1,2}(?::\d{1,2}(?:\.\d+)?)?", text):
        parts = [float(part) for part in text.split(":")]
        if len(parts) == 2:
            total = parts[0] * 60 + parts[1]
        else:
            total = parts[0] * 3600 + parts[1] * 60 + parts[2]
        if total < 0:
            return TransformResult.failed("negative_duration")
        return TransformResult.success(int(total) if total.is_integer() else total)

    return TransformResult.failed("invalid_duration")


def parse_structured_value(value: Any) -> Any:
    if isinstance(value, (dict, list, tuple)):
        return value
    text = str(value).strip()
    if not text:
        return None

    try:
        return json.loads(text)
    except Exception:
        pass
    try:
        return ast.literal_eval(text)
    except Exception:
        return text


def dedupe_preserve_order(values: Iterable[Any]) -> list[Any]:
    result: list[Any] = []
    seen: set[str] = set()
    for value in values:
        key = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        result.append(value)
    return result


def parse_hashtags(value: Any) -> TransformResult:
    parsed = parse_structured_value(value)
    raw_values: list[Any] = []

    if isinstance(parsed, dict):
        # alguns exports armazenam objetos de hashtag; preserva valores textuais
        raw_values.extend(parsed.values())
    elif isinstance(parsed, (list, tuple, set)):
        raw_values.extend(parsed)
    else:
        text = str(parsed).strip()
        hash_matches = re.findall(r"(?<!\w)#([\wÀ-ÖØ-öø-ÿ]+)", text, flags=re.UNICODE)
        if hash_matches:
            raw_values.extend(hash_matches)
        elif "," in text or ";" in text or "|" in text:
            raw_values.extend(re.split(r"[,;|]+", text))
        else:
            # Campos dedicados a hashtag frequentemente armazenam uma lista
            # separada por espaços.
            raw_values.extend(text.split())

    normalized: list[str] = []
    for item in raw_values:
        if isinstance(item, dict):
            candidate = (
                item.get("name")
                or item.get("tag")
                or item.get("hashtag")
                or item.get("text")
                or item.get("value")
            )
            if candidate is None:
                continue
            item = candidate
        text = str(item).strip().lstrip("#").strip()
        if not text:
            continue
        # Hashtag canônica sem '#', em caixa baixa.
        text = text.casefold()
        normalized.append(text)

    normalized = dedupe_preserve_order(normalized)
    if not normalized:
        return TransformResult.failed("no_hashtag_extracted")
    return TransformResult.success(normalized)


def looks_like_url(text: str) -> bool:
    stripped = text.strip()
    return bool(
        re.match(r"^https?://", stripped, flags=re.IGNORECASE)
        or re.match(r"^www\.", stripped, flags=re.IGNORECASE)
        or re.match(r"^//[A-Za-z0-9.-]+\.", stripped)
    )


def collect_urls(value: Any, parent_key: str = "") -> list[str]:  # noqa: C901
    urls: list[str] = []

    if isinstance(value, dict):
        # Dá prioridade a chaves semanticamente relacionadas a URL.
        prioritized = []
        remaining = []
        for key, child in value.items():
            key_norm = normalize_header(key).split(".")[-1]
            if key_norm in URL_KEY_HINTS or key_norm.endswith("_url"):
                prioritized.append((key_norm, child))
            else:
                remaining.append((key_norm, child))

        for key_norm, child in prioritized + remaining:
            urls.extend(collect_urls(child, key_norm))
        return urls

    if isinstance(value, (list, tuple, set)):
        for child in value:
            urls.extend(collect_urls(child, parent_key))
        return urls

    if isinstance(value, str):
        text = value.strip()
        if not text:
            return urls

        # Se a própria string parece serialização de lista/objeto, tenta abrir.
        if text[:1] in "[{" and text[-1:] in "]}":
            parsed = parse_structured_value(text)
            if parsed is not text and isinstance(parsed, (dict, list, tuple)):
                return collect_urls(parsed, parent_key)

        if looks_like_url(text) or parent_key in URL_KEY_HINTS or parent_key.endswith("_url"):
            normalized = normalize_url(text)
            if normalized.status == "success":
                urls.extend(str(v) for v in normalized.values)
        return urls

    return urls


def parse_media_urls(value: Any) -> TransformResult:
    parsed = parse_structured_value(value)
    urls = dedupe_preserve_order(collect_urls(parsed))
    if not urls:
        return TransformResult.failed("no_media_url_extracted")
    return TransformResult.success(urls)


def normalize_media_type(value: Any) -> TransformResult:
    text = str(value).strip().casefold()
    if not text:
        return TransformResult.failed("empty_media_type")

    image_tokens = ("image", "photo", "picture", "foto")
    video_tokens = ("video", "reel", "youtube", "live")
    audio_tokens = ("audio", "sound", "podcast")

    if any(token in text for token in image_tokens):
        return TransformResult.success("IMAGE")
    if any(token in text for token in video_tokens):
        return TransformResult.success("VIDEO")
    if any(token in text for token in audio_tokens):
        return TransformResult.success("AUDIO")

    # Há evidência de mídia, mas o subtipo não pertence às três categorias.
    return TransformResult.success("OTHER")


def regex_extract(value: Any, pattern: str) -> TransformResult:
    text = str(value).strip()
    try:
        match = re.search(pattern, text, flags=re.IGNORECASE)
    except re.error:
        return TransformResult.failed("invalid_regex_in_mapping")
    if not match:
        return TransformResult.failed("regex_no_match")
    extracted = match.group(1) if match.lastindex else match.group(0)
    if not extracted:
        return TransformResult.failed("regex_empty_match")
    return TransformResult.success(extracted)


def content_type_from_metadata(context: dict[str, Any]) -> TransformResult:
    raw_kind = str(context.get("content_kind") or "").strip().lower()
    raw_kinds = context.get("content_kinds") or []
    if isinstance(raw_kinds, str):
        kinds = {item.strip().lower() for item in re.split(r"[,|/;]+", raw_kinds) if item.strip()}
    else:
        kinds = {str(item).strip().lower() for item in raw_kinds if str(item).strip()}

    if raw_kind and raw_kind != "mixed":
        kinds.add(raw_kind)

    if kinds & CONTENT_COMMENT_KINDS:
        non_comment = {k for k in kinds if k not in CONTENT_COMMENT_KINDS and k != "mixed"}
        if non_comment:
            return TransformResult.failed(
                "mixed_comment_and_post_requires_record_level_classification"
            )
        return TransformResult.success("COMMENT")

    if kinds & CONTENT_POST_KINDS:
        return TransformResult.success("POST")

    if raw_kind in CONTENT_COMMENT_KINDS:
        return TransformResult.success("COMMENT")
    if raw_kind in CONTENT_POST_KINDS:
        return TransformResult.success("POST")

    return TransformResult.failed("unknown_content_kind")


def apply_transformation(  # noqa: C901
    transformation: str,
    value: Any,
    context: dict[str, Any],
) -> TransformResult:
    transformation = str(transformation or "").strip()

    if transformation in {"copy", "normalize_text"}:
        return normalize_text(value)

    if transformation == "instagram_content_permalink_or_skip":
        return instagram_content_permalink_or_skip(value)
    if transformation == "instagram_shortcode_from_permalink_or_skip":
        return instagram_shortcode_from_permalink_or_skip(value)
    if transformation == "instagram_shortcode_or_skip":
        return instagram_shortcode_or_skip(value)
    if transformation == "facebook_post_id_from_permalink_or_skip":
        return facebook_post_id_from_permalink_or_skip(value)
    if transformation == "facebook_direct_post_id_or_skip":
        return facebook_direct_post_id_or_skip(value)
    if transformation == "facebook_post_url_or_skip":
        return facebook_post_url_or_skip(value)
    if transformation.startswith("if_facebook_page:"):
        if facebook_mixed_source_kind(context) != "PAGE":
            return TransformResult.skipped("not_facebook_page")
        return apply_transformation(transformation.split(":", 1)[1], value, context)
    if transformation.startswith("if_facebook_group:"):
        if facebook_mixed_source_kind(context) != "GROUP":
            return TransformResult.skipped("not_facebook_group")
        return apply_transformation(transformation.split(":", 1)[1], value, context)
    if transformation == "preserve_identifier_as_string":
        return preserve_identifier_as_string(value)
    if transformation == "normalize_username":
        return normalize_username(value)
    if transformation == "normalize_url":
        return normalize_url(value)
    if transformation == "normalize_language":
        return normalize_language(value)
    if transformation == "normalize_boolean":
        return normalize_boolean(value)
    if transformation == "normalize_media_type":
        return normalize_media_type(value)
    if transformation == "parse_non_negative_integer":
        return parse_non_negative_integer(value)
    if transformation == "parse_datetime":
        return parse_datetime_transform(value)
    if transformation == "parse_datetime_brazil_abbreviation":
        return parse_datetime_brazil_abbreviation(value)
    if transformation == "parse_published_datetime_utc_convention":
        return parse_published_datetime_utc_convention(value)
    if transformation == "parse_published_datetime_sao_paulo":
        return parse_published_datetime_sao_paulo(value)
    if transformation == "parse_duration_seconds":
        return parse_duration_seconds(value)
    if transformation == "parse_normalize_and_explode_hashtags":
        return parse_hashtags(value)

    if transformation in {
        "parse_attachment_objects_and_explode_urls",
        "parse_audio_object_and_extract_url",
        "parse_image_array_and_explode_urls",
        "parse_video_array_and_explode_urls",
    }:
        return parse_media_urls(value)

    if transformation == "copy_schema_platform":
        platform = norm_platform(context.get("platform"))
        return (
            TransformResult.success(platform)
            if platform
            else TransformResult.failed("missing_schema_platform")
        )

    if transformation == "copy_source_platform":
        platform = norm_platform(context.get("platform"))
        return (
            TransformResult.success(platform)
            if platform
            else TransformResult.failed("missing_source_platform")
        )

    if transformation == "map_content_kind_to_POST_or_COMMENT":
        return content_type_from_metadata(context)

    if transformation.startswith("constant_if_true:"):
        constant = transformation.split(":", 1)[1]
        parsed, error = normalize_boolean_value(value)
        if error:
            return TransformResult.failed(error)
        if parsed is False:
            return TransformResult.skipped("condition_false")
        return TransformResult.success(constant)

    if transformation.startswith("constant:"):
        return TransformResult.success(transformation.split(":", 1)[1])

    if transformation.startswith("regex_extract:"):
        pattern = transformation[len("regex_extract:") :]
        return regex_extract(value, pattern)

    return TransformResult.failed("unsupported_transformation")
