"""Seleção semântica única do timestamp de publicação."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any

from .models import SourceContext
from .rules import MappingRule, RuleCatalog, TemporalCandidateRule
from .transforms import (
    apply_transformation,
    is_nullish,
    parse_datetime_brazil_abbreviation,
    parse_published_datetime_candidate,
)


@dataclass(frozen=True, slots=True)
class TemporalAttempt:
    source_field: str
    source_value: Any
    transformation: str
    rule_id: str
    status: str
    reason: str = ""


@dataclass(slots=True)
class TemporalDecision:
    value: str | None = None
    lineage: str = "unusable"
    source_field: str = ""
    attempts: list[TemporalAttempt] = field(default_factory=list)
    unresolved_collision: bool = False


def parse_time_component(value: Any) -> time | None:
    text = str(value).strip()
    for fmt in ("%H:%M:%S.%f", "%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    return None


def candidate_value(record: dict[str, Any], candidate: TemporalCandidateRule) -> Any:
    if len(candidate.source_fields) == 1:
        return record.get(candidate.source_fields[0])
    if len(candidate.source_fields) != 2:
        return None
    date_value, time_value = (record.get(field) for field in candidate.source_fields)
    if is_nullish(date_value) or is_nullish(time_value):
        return None
    parsed_date = parse_published_datetime_candidate(date_value)
    parsed_time = parse_time_component(time_value)
    if parsed_date is None or parsed_time is None:
        return None
    return datetime.combine(parsed_date.date(), parsed_time, tzinfo=parsed_date.tzinfo)


def raw_is_timezone_aware(value: Any, *, brazil_approved: bool) -> bool:
    if re.search(r"\b(?:BRT|BRST)\b", str(value), flags=re.IGNORECASE):
        if not brazil_approved:
            return False
        parsed = parse_datetime_brazil_abbreviation(value)
        return parsed.status == "success"
    parsed = parse_published_datetime_candidate(value)
    return parsed is not None and parsed.tzinfo is not None and parsed.utcoffset() is not None


def resolve_published_at(
    record: dict[str, Any],
    context: SourceContext,
    mappings: tuple[MappingRule, ...],
    catalog: RuleCatalog,
) -> TemporalDecision:
    """Aplica precedência declarativa antes de transformar a data escolhida."""
    decision = TemporalDecision()
    candidates, unresolved = catalog.temporal_candidates(context, mappings)
    if unresolved:
        decision.unresolved_collision = True
        return decision
    policy = catalog.temporal_policy(context)
    transform_context = context.as_transform_context()
    for candidate in candidates:
        raw = candidate_value(record, candidate)
        if is_nullish(raw):
            continue
        result = apply_transformation(candidate.transformation, raw, transform_context)
        decision.attempts.append(
            TemporalAttempt(
                candidate.source_field,
                raw,
                candidate.transformation,
                candidate.rule_id,
                result.status,
                result.reason,
            )
        )
        if result.status != "success" or not result.values:
            continue
        value = str(result.values[0])
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            decision.attempts[-1] = TemporalAttempt(
                candidate.source_field,
                raw,
                candidate.transformation,
                candidate.rule_id,
                "failed",
                "published_at_without_timezone",
            )
            continue
        decision.value = value
        decision.source_field = candidate.source_field
        if raw_is_timezone_aware(
            raw,
            brazil_approved=context.schema_id in catalog.brazil_abbreviation_schemas,
        ):
            decision.lineage = "source_timezone_aware"
        elif policy.get("recover_naive_timezone"):
            decision.lineage = str(policy.get("lineage") or "provenance_recovered")
        else:
            decision.lineage = "utc_convention"
        return decision
    return decision
