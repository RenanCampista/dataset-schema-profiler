"""Monta um agregado canônico a partir de um registro já lido."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from .identifiers import exact_facebook_post_id, resolve_scientific_content_id
from .models import (
    CanonicalRecord,
    HarmonizationIssue,
    HarmonizationResult,
    HarmonizationStatus,
    SourceContext,
)
from .rules import MappingRule, RuleCatalog
from .temporal import resolve_published_at
from .transforms import apply_transformation, is_nullish, is_semantically_empty_structure

COLLECTION_CONCEPTS = {
    "content.hashtags",
    "media.images",
    "media.videos",
    "media.attachments",
    "media.audio_metadata",
}
CONTENT_FIELDS = (
    "external_id",
    "text",
    "title",
    "url",
    "language",
)
RELATION_TYPES = {
    "comment": "COMMENT_ON",
    "reply": "REPLY_TO",
    "quote": "QUOTE_OF",
    "repost": "REPOST_OF",
    "forward": "FORWARD_OF",
}
RELATION_TARGET_FIELDS = (
    "target_external_id",
    "target_url",
    "target_author_external_id",
    "target_author_username",
)


@dataclass(frozen=True, slots=True)
class Candidate:
    mapping: MappingRule
    value: Any
    source_value: Any


def _sample(value: Any, limit: int = 200) -> str:
    rendered = str(value).replace("\r", "\\r").replace("\n", "\\n")
    return rendered[:limit]


class Harmonizer:
    """Não lê arquivos nem acessa serviços; aplica regras compiladas por fonte."""

    def __init__(self, catalog: RuleCatalog):
        self.catalog = catalog

    def transform(self, record: dict[str, Any], context: SourceContext) -> HarmonizationResult:
        try:
            return self._transform(record, context)
        except Exception as exc:
            return HarmonizationResult(
                status=HarmonizationStatus.ERROR,
                canonical_record=None,
                issues=[HarmonizationIssue("unexpected_error", detail=repr(exc))],
                reasons=["unexpected_error"],
                lineage={**context.lineage_base(), "steps": []},
            )

    def _transform(self, record: dict[str, Any], context: SourceContext) -> HarmonizationResult:  # noqa: C901
        mappings = self.catalog.for_context(context)
        issues: list[HarmonizationIssue] = []
        steps: list[dict[str, Any]] = []
        candidates: dict[tuple[str, str], list[Candidate]] = defaultdict(list)
        transformation_context = {**context.as_transform_context(), "source_url": record.get("url")}

        for mapping in mappings:
            if mapping.entity == "Content" and mapping.field == "published_at":
                continue
            raw = self._source_value(record, context, mapping.source_field)
            if is_nullish(raw):
                continue
            if mapping.semantic_concept in COLLECTION_CONCEPTS and is_semantically_empty_structure(
                raw
            ):
                continue
            identity_resolution = None
            if (
                mapping.entity == "Content"
                and mapping.field == "external_id"
                and mapping.source_field == "id"
            ):
                identity_resolution = resolve_scientific_content_id(
                    raw, record, context.platform, context.schema_id
                )
            result = identity_resolution or apply_transformation(
                mapping.transformation, raw, transformation_context
            )
            if identity_resolution is not None:
                issues.append(
                    HarmonizationIssue(
                        "source_identifier_precision_lost",
                        "Content.external_id",
                        "id",
                        "raw_identifier_discarded; " + identity_resolution.reason,
                    )
                )
            steps.append(
                {
                    "source_field": mapping.source_field,
                    "target": f"{mapping.entity}.{mapping.field}",
                    "semantic_concept": mapping.semantic_concept,
                    "transformation": mapping.transformation,
                    "rule_id": mapping.rule_id,
                    "source_value": _sample(raw),
                    "status": result.status,
                    "reason": result.reason,
                }
            )
            if identity_resolution is not None:
                steps[-1].update(
                    {
                        "transformation": "resolve_scientific_content_id",
                        "rule_id": "approved_scientific_content_identity_v1",
                        "original_transformation": mapping.transformation,
                        "raw_identifier_discarded": True,
                        "alternative_sources": {
                            field: {"source_value": record[field], "post_id": post_id}
                            for field in ("url", "posturl")
                            if (post_id := exact_facebook_post_id(record.get(field))) is not None
                        }
                        if context.platform == "FACEBOOK"
                        else {},
                        "result_values": result.values,
                    }
                )
            if result.status == "failed":
                issues.append(
                    HarmonizationIssue(
                        "transformation_failed",
                        f"{mapping.entity}.{mapping.field}",
                        mapping.source_field,
                        result.reason,
                    )
                )
            elif result.status == "success":
                for value in result.values:
                    candidates[(mapping.entity, mapping.field)].append(
                        Candidate(mapping, value, raw)
                    )

        temporal = resolve_published_at(record, context, mappings, self.catalog)
        for attempt in temporal.attempts:
            steps.append(
                {
                    "source_field": attempt.source_field,
                    "target": "Content.published_at",
                    "transformation": attempt.transformation,
                    "rule_id": attempt.rule_id,
                    "source_value": _sample(attempt.source_value),
                    "status": attempt.status,
                    "reason": attempt.reason,
                }
            )
            if attempt.status == "failed":
                issues.append(
                    HarmonizationIssue(
                        "transformation_failed",
                        "Content.published_at",
                        attempt.source_field,
                        attempt.reason,
                    )
                )

        reasons: list[str] = []
        if temporal.unresolved_collision:
            issues.append(HarmonizationIssue("unresolved_collision", "Content.published_at"))
            reasons.append("unresolved_collision")
        if temporal.value is None:
            reasons.append("missing_published_at")
            if temporal.attempts:
                reasons.append("invalid_required_value")

        content: dict[str, Any] = dict.fromkeys(CONTENT_FIELDS)
        for field in ("platform", "type", *CONTENT_FIELDS):
            value = self._scalar(candidates[("Content", field)], "Content", field, issues)
            if value is not None:
                content[field] = value
        content["published_at"] = temporal.value
        if content.get("platform") not in {
            "TWITTER",
            "INSTAGRAM",
            "YOUTUBE",
            "FACEBOOK",
            "TELEGRAM",
            "TIKTOK",
        } or content.get("type") not in {"POST", "COMMENT"}:
            reasons.append("invalid_required_value")

        author = self._assemble_scalar_entity("Author", candidates, issues)
        if author is not None:
            if not (author.get("external_id") or author.get("username")):
                issues.append(HarmonizationIssue("invalid_aggregate", "Author"))
                author = None
            else:
                author["platform"] = context.platform

        container = self._assemble_scalar_entity("Container", candidates, issues)
        if container is not None and not (
            (container.get("external_id") or container.get("name"))
            and container.get("platform")
            and container.get("type")
        ):
            issues.append(HarmonizationIssue("invalid_aggregate", "Container"))
            container = None
        if author is None and container is None:
            reasons.append("missing_origin")
            if any(
                issue.code == "invalid_aggregate" and issue.target in {"Author", "Container"}
                for issue in issues
            ):
                reasons.append("invalid_aggregate")
            if any(
                issue.code == "unresolved_collision"
                and issue.target.startswith(("Author.", "Container."))
                for issue in issues
            ):
                reasons.append("unresolved_collision")

        engagement = self._assemble_scalar_entity("Engagement", candidates, issues)
        media = self._assemble_media(candidates, issues)
        relations = self._assemble_relations(candidates, issues)
        hashtags = self._assemble_hashtags(candidates)
        reasons = list(dict.fromkeys(reasons))
        lineage = {
            **context.lineage_base(),
            "published_at_lineage": temporal.lineage,
            "published_at_source_field": temporal.source_field,
            "steps": steps,
        }
        if reasons:
            return HarmonizationResult(
                HarmonizationStatus.QUARANTINED, None, issues, reasons, lineage
            )
        canonical = CanonicalRecord(
            content, author, engagement, media, relations, hashtags, container
        )
        return HarmonizationResult(HarmonizationStatus.IMPORTABLE, canonical, issues, [], lineage)

    @staticmethod
    def _source_value(record: dict[str, Any], context: SourceContext, field: str) -> Any:
        if field == "__platform__":
            return context.platform
        if field == "__content_kind__":
            return context.content_kind
        return record.get(field)

    def _scalar(
        self,
        options: list[Candidate],
        entity: str,
        field: str,
        issues: list[HarmonizationIssue],
    ) -> Any:
        if not options:
            return None
        unique: list[Any] = []
        for option in options:
            if option.value not in unique:
                unique.append(option.value)
        if len(unique) == 1:
            return unique[0]
        policy = self.catalog.collision_policy(entity, field)
        if isinstance(policy, dict) and policy.get("strategy") == "coalesce":
            precedence = policy.get("precedence") or []
            fields = {option.mapping.source_field for option in options}
            if not precedence or not fields.issubset(precedence):
                raise ValueError(f"coalesce sem precedência completa: {entity}.{field}")
            selected_field = next(field for field in precedence if field in fields)
            selected = [
                option.value for option in options if option.mapping.source_field == selected_field
            ]
            if all(value == selected[0] for value in selected):
                return selected[0]
            issues.append(HarmonizationIssue("unresolved_collision", f"{entity}.{field}"))
            return None
        if policy != "require_equal":
            raise ValueError(f"Política de colisão desconhecida: {policy}")
        issues.append(
            HarmonizationIssue(
                "unresolved_collision",
                f"{entity}.{field}",
                ",".join(sorted({option.mapping.source_field for option in options})),
                "candidatos transformados divergentes",
            )
        )
        return None

    def _assemble_scalar_entity(
        self,
        entity: str,
        candidates: dict[tuple[str, str], list[Candidate]],
        issues: list[HarmonizationIssue],
    ) -> dict[str, Any] | None:
        fields = sorted(field for owner, field in candidates if owner == entity)
        values = {
            field: self._scalar(candidates[(entity, field)], entity, field, issues)
            for field in fields
        }
        return {field: value for field, value in values.items() if value is not None} or None

    @staticmethod
    def _assemble_hashtags(candidates: dict[tuple[str, str], list[Candidate]]) -> list[str]:
        values = candidates[("Hashtag", "value")]
        return list(dict.fromkeys(str(item.value) for item in values if str(item.value).strip()))

    def _assemble_media(  # noqa: C901
        self,
        candidates: dict[tuple[str, str], list[Candidate]],
        issues: list[HarmonizationIssue],
    ) -> list[dict[str, Any]]:
        groups: dict[tuple[str, str], dict[str, list[Candidate]]] = defaultdict(
            lambda: defaultdict(list)
        )
        extras: dict[str, list[Candidate]] = defaultdict(list)
        for (entity, field), options in candidates.items():
            if entity != "Media":
                continue
            for option in options:
                semantic = option.mapping.semantic_concept
                if semantic in {"media.type", "media.duration_seconds", "media.dimensions"}:
                    extras[field].append(option)
                else:
                    groups[(semantic, option.mapping.source_field)][field].append(option)

        media: list[dict[str, Any]] = []
        url_groups = 0
        generic = self.catalog.harmonization.get("media_generic_type", "OTHER")
        for group in groups.values():
            urls = list(dict.fromkeys(str(item.value) for item in group.get("url", [])))
            if not urls:
                continue
            url_groups += 1
            types = {str(item.value) for item in group.get("type", [])}
            specific = types - {generic}
            if len(specific) > 1:
                issues.append(HarmonizationIssue("unresolved_collision", "Media.type"))
                continue
            media_type = next(iter(specific or types), None)
            for url in urls:
                item: dict[str, Any] = {"url": url}
                if media_type:
                    item["type"] = media_type
                media.append(item)

        all_extra_types = {str(item.value) for item in extras.get("type", [])}
        explicit_types = all_extra_types - {generic}
        if len(explicit_types) == 1 and url_groups == 1:
            chosen_type = next(iter(explicit_types))
            for item in media:
                if item.get("type") in (None, generic):
                    item["type"] = chosen_type
                elif item["type"] != chosen_type:
                    issues.append(HarmonizationIssue("unresolved_collision", "Media.type"))
        elif len(explicit_types) > 1 and media:
            issues.append(HarmonizationIssue("unresolved_collision", "Media.type"))

        attributes: dict[str, Any] = {}
        for field in ("duration", "width", "height"):
            values = extras.get(field, [])
            if values:
                value = self._scalar(values, "Media", field, issues)
                if value is not None:
                    attributes[field] = value
        if len(media) == 1:
            media[0].update(attributes)
        elif media and attributes:
            for field in attributes:
                issues.append(HarmonizationIssue("invalid_aggregate", f"Media.{field}"))
        elif not media and attributes:
            allowed_types = explicit_types or all_extra_types
            if len(allowed_types) == 1:
                media.append({"type": next(iter(allowed_types)), **attributes})
            else:
                issues.append(HarmonizationIssue("invalid_aggregate", "Media.type"))
        elif not media and len(explicit_types) == 1:
            # O tipo específico observado é evidência de mídia mesmo sem URL.
            media.append({"type": next(iter(explicit_types))})
        elif not media and len(explicit_types) > 1:
            issues.append(HarmonizationIssue("unresolved_collision", "Media.type"))

        result = []
        seen: set[tuple[Any, ...]] = set()
        for item in media:
            if "type" not in item:
                issues.append(HarmonizationIssue("invalid_aggregate", "Media.type"))
                continue
            key = tuple(item.get(field) for field in ("type", "url", "duration", "width", "height"))
            if key not in seen:
                seen.add(key)
                result.append(item)
        return result

    def _assemble_relations(  # noqa: C901
        self,
        candidates: dict[tuple[str, str], list[Candidate]],
        issues: list[HarmonizationIssue],
    ) -> list[dict[str, Any]]:
        type_by_source = {
            item.mapping.source_field: str(item.value)
            for item in candidates[("Relation", "relation_type")]
        }
        by_slot: dict[str, dict[str, list[Candidate]]] = defaultdict(lambda: defaultdict(list))
        for (entity, field), options in candidates.items():
            if entity != "Relation":
                continue
            for option in options:
                concept = option.mapping.semantic_concept
                parts = concept.split(".")
                if len(parts) > 1 and parts[0] == "relation" and parts[1] in RELATION_TYPES:
                    slot = parts[1]
                else:
                    relation_type = type_by_source.get(option.mapping.source_field)
                    slot = next(
                        (name for name, value in RELATION_TYPES.items() if value == relation_type),
                        "",
                    )
                if slot:
                    by_slot[slot][field].append(option)
                else:
                    issues.append(
                        HarmonizationIssue(
                            "invalid_aggregate", f"Relation.{field}", option.mapping.source_field
                        )
                    )

        relations = []
        for slot, fields in by_slot.items():
            relation_type = self._scalar(
                fields.get("relation_type", []), "Relation", "relation_type", issues
            )
            if relation_type is None:
                continue
            if relation_type != RELATION_TYPES[slot]:
                issues.append(HarmonizationIssue("unresolved_collision", "Relation.relation_type"))
                continue
            relation: dict[str, Any] = {"relation_type": relation_type}
            for field in (*RELATION_TARGET_FIELDS, "target_platform"):
                value = self._scalar(fields.get(field, []), "Relation", field, issues)
                if value is not None:
                    relation[field] = value
            if not any(relation.get(field) for field in RELATION_TARGET_FIELDS):
                issues.append(
                    HarmonizationIssue("invalid_aggregate", "Relation", detail="alvo ausente")
                )
                continue
            relations.append(relation)
        return relations
