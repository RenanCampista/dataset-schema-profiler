"""Seleção do mapping compilado e contexto semântico das fontes."""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import SourceContext
from .transforms import apply_transformation, norm_platform

MAPPING_REQUIRED_COLUMNS = {
    "schema_id",
    "platform",
    "source_field",
    "semantic_concept",
    "canonical_entity",
    "canonical_field",
    "transformation",
    "decision",
    "rule_id",
}


def read_csv_rows(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_mapping(path: Path) -> list[dict[str, str]]:  # noqa: C901
    rows = read_csv_rows(path)
    if not rows:
        raise RuntimeError(f"Mapping vazio: {path}")

    missing = MAPPING_REQUIRED_COLUMNS - set(rows[0])
    if missing:
        raise RuntimeError(
            f"Mapping não possui as colunas obrigatórias: {', '.join(sorted(missing))}"
        )

    valid = []
    invalid_decisions = Counter()
    for row in rows:
        decision = row.get("decision", "").strip().lower()
        if decision in {"mapped", "derived"}:
            valid.append(row)
        elif decision not in {"discarded", "unmapped", "unresolved"}:
            invalid_decisions[decision or "<vazio>"] += 1

    if invalid_decisions:
        raise RuntimeError(f"Decisões inválidas no mapping: {dict(invalid_decisions)}")

    if not valid:
        raise RuntimeError("Mapping não possui linhas mapped/derived para validar.")

    # Garante que uma transformação nova não passe despercebida.
    unsupported: set[str] = set()
    for row in valid:
        transformation = row["transformation"].strip()
        probe = apply_transformation(
            transformation,
            "1",
            {
                "platform": row.get("platform", ""),
                "content_kind": "post",
                "content_kinds": ["post"],
            },
        )
        if probe.status == "failed" and probe.reason == "unsupported_transformation":
            unsupported.add(transformation)

    if unsupported:
        raise RuntimeError(
            "Há transformações ainda não implementadas no validador: "
            + ", ".join(sorted(unsupported))
        )

    return valid


def mapping_index(
    rows: list[dict[str, str]],
) -> tuple[
    dict[tuple[str, str], list[dict[str, str]]],
    dict[str, list[dict[str, str]]],
]:
    exact: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    by_schema: dict[str, list[dict[str, str]]] = defaultdict(list)

    for row in rows:
        schema_id = row["schema_id"].strip()
        platform = norm_platform(row.get("platform"))
        exact[(schema_id, platform)].append(row)
        by_schema[schema_id].append(row)

    return dict(exact), dict(by_schema)


def source_platform(source: dict[str, Any], dataset: dict[str, Any] | None) -> str:
    return norm_platform(
        source.get("platform_hint") or source.get("platform") or (dataset or {}).get("platform")
    )


def source_dataset_id(source: dict[str, Any]) -> str:
    return str(source.get("logical_dataset_id") or source.get("dataset_id") or "")


def source_content_context(
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
) -> tuple[str, list[str]]:
    kind = source.get("content_kind") or (dataset or {}).get("content_kind") or ""
    kinds = source.get("content_kinds") or (dataset or {}).get("content_kinds") or []
    if isinstance(kinds, str):
        kinds = [item.strip() for item in re.split(r"[,|/;]+", kinds) if item.strip()]
    return str(kind), [str(item) for item in kinds]


def mapping_for_source(
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
    exact_index: dict[tuple[str, str], list[dict[str, str]]],
    schema_index: dict[str, list[dict[str, str]]],
) -> list[dict[str, str]]:
    schema_id = str(source.get("schema_id") or "")
    platform = source_platform(source, dataset)

    exact = exact_index.get((schema_id, platform))
    if exact:
        return exact

    candidates = schema_index.get(schema_id, [])
    candidate_platforms = {norm_platform(row.get("platform")) for row in candidates}
    if len(candidate_platforms) == 1:
        return candidates

    raise RuntimeError(
        f"Não foi possível resolver mapping para schema={schema_id}, "
        f"platform={platform}, source={source.get('source_id')}"
    )


def metadata_value(
    source_field: str,
    source: dict[str, Any],
    dataset: dict[str, Any] | None,
) -> Any:
    if source_field == "__platform__":
        return source_platform(source, dataset)
    if source_field == "__content_kind__":
        kind, _ = source_content_context(source, dataset)
        return kind
    return None


@dataclass(frozen=True, slots=True)
class MappingRule:
    source_field: str
    semantic_concept: str
    entity: str
    field: str
    transformation: str
    rule_id: str

    @classmethod
    def from_row(cls, row: dict[str, str]) -> MappingRule:
        return cls(
            source_field=row["source_field"].strip(),
            semantic_concept=row["semantic_concept"].strip(),
            entity=row["canonical_entity"].strip(),
            field=row["canonical_field"].strip(),
            transformation=row["transformation"].strip(),
            rule_id=row["rule_id"].strip(),
        )


@dataclass(frozen=True, slots=True)
class TemporalCandidateRule:
    source_fields: tuple[str, ...]
    transformation: str
    rule_id: str

    @property
    def source_field(self) -> str:
        return "+".join(self.source_fields)


class RuleCatalog:
    """Carrega o mapping compilado e as políticas declarativas uma única vez."""

    def __init__(self, mapping_path: Path, rules_path: Path):
        rows = load_mapping(mapping_path)
        self.exact, self.by_schema = mapping_index(rows)
        self.rules = json.loads(rules_path.read_text(encoding="utf-8"))
        self.temporal_policies = self.rules["temporal_policies"]
        self.harmonization = self.rules.get("harmonization", {})
        self.brazil_abbreviation_schemas = {
            schema_id
            for rule in self.rules["rules"]
            if any(
                output.get("transformation") == "parse_datetime_brazil_abbreviation"
                for output in rule.get("outputs", [])
            )
            for schema_id in (
                rule.get("match", {}).get("schema_id", [])
                if isinstance(rule.get("match", {}).get("schema_id", []), list)
                else [rule["match"]["schema_id"]]
            )
        }
        self._compiled: dict[tuple[str, str], tuple[MappingRule, ...]] = {}

    def for_context(self, context: SourceContext) -> tuple[MappingRule, ...]:
        key = (context.schema_id, context.platform)
        if key not in self._compiled:
            source = {
                "schema_id": context.schema_id,
                "platform_hint": context.platform,
                "source_id": context.source_id,
            }
            selected = mapping_for_source(source, None, self.exact, self.by_schema)
            self._compiled[key] = tuple(MappingRule.from_row(row) for row in selected)
        return self._compiled[key]

    def temporal_policy(self, context: SourceContext) -> dict[str, Any]:
        return self.temporal_policies.get("schemas", {}).get(context.schema_id, {})

    def temporal_candidates(
        self, context: SourceContext, mappings: tuple[MappingRule, ...]
    ) -> tuple[tuple[TemporalCandidateRule, ...], bool]:
        """Retorna candidatos ordenados ou assinala precedência não declarada."""
        mapped = {
            row.source_field: row
            for row in mappings
            if row.entity == "Content" and row.field == "published_at"
        }
        policy = self.temporal_policy(context)
        specified = policy.get("candidates")
        if specified is None:
            fields = set(mapped)
            if len(fields) > 1:
                precedence = self.temporal_policies.get("default", {}).get(
                    "candidate_precedence", []
                )
                if not fields.issubset(precedence):
                    return (), True
                specified = [{"field": field} for field in precedence if field in fields]
            else:
                specified = [{"field": field} for field in fields]
        fallback = next(iter(mapped.values()), None)
        candidates = []
        for item in specified:
            fields = tuple(item.get("combine", [])) or (str(item["field"]),)
            if len(fields) == 1 and fields[0] not in mapped:
                return (), True
            if (
                len(fields) > 1
                and len({row.transformation for row in mapped.values()}) > 1
                and "transformation" not in item
            ):
                return (), True
            rule = mapped.get(fields[0]) or fallback
            if rule is None:
                return (), True
            candidates.append(
                TemporalCandidateRule(
                    fields,
                    str(item.get("transformation") or rule.transformation),
                    str(item.get("rule_id") or rule.rule_id),
                )
            )
        return tuple(candidates), False

    def collision_policy(self, entity: str, field: str) -> str | dict[str, Any]:
        target = f"{entity}.{field}"
        return self.harmonization.get("collision_policies", {}).get(
            target, self.harmonization.get("default_collision_policy", "require_equal")
        )
