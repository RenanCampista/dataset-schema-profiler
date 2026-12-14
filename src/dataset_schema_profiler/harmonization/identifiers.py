"""Políticas de identidade numérica aprovadas para fontes com perda de precisão."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .transforms import TransformResult

SCIENTIFIC_IDENTIFIER_RE = re.compile(r"^[+-]?\d+(?:[.,]\d+)?[eE][+-]?\d+$")
SCIENTIFIC_CONTENT_SCHEMAS = {
    ("TWITTER", "schema_05d58e3e1e51"),
    ("FACEBOOK", "schema_8c56106189d6"),
}
FACEBOOK_POST_PATH_RE = re.compile(
    r"/(?:groups/[^/]+/(?:posts|permalink)|[^/]+/posts(?:/[^/]+)?)/(\d+)/?"
)


def exact_facebook_post_id(value: Any) -> str | None:
    """Aceita somente URL direta de post dos padrões aprovados nesta auditoria."""
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return None
    if parts.scheme not in {"https", "http"} or parts.netloc.lower() not in {
        "facebook.com",
        "www.facebook.com",
        "m.facebook.com",
    }:
        return None
    match = FACEBOOK_POST_PATH_RE.fullmatch(parts.path)
    if match:
        return match[1]
    if parts.path in {"/permalink.php", "/story.php"}:
        ids = parse_qs(parts.query).get("story_fbid", [])
        if len(ids) == 1 and re.fullmatch(r"\d+", ids[0]):
            return ids[0]
    return None


def resolve_scientific_content_id(
    raw: Any, record: dict[str, Any], platform: str, schema_id: str
) -> TransformResult | None:
    """Descarta o ID impreciso; escolhe, quando autorizado, o namespace do post."""
    if (platform, schema_id) not in SCIENTIFIC_CONTENT_SCHEMAS:
        return None
    if not isinstance(raw, str) or not SCIENTIFIC_IDENTIFIER_RE.fullmatch(raw.strip()):
        return None
    if platform == "FACEBOOK":
        exact = {
            post_id
            for field in ("url", "posturl")
            if (post_id := exact_facebook_post_id(record.get(field))) is not None
        }
        if len(exact) == 1:
            return TransformResult(
                "success", [next(iter(exact))], "canonical_post_namespace_from_permalink"
            )
        if len(exact) > 1:
            return TransformResult.failed("conflicting_exact_post_identifiers")
    return TransformResult.skipped("source_identifier_precision_lost")
