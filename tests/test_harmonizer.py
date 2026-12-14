from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.models import HarmonizationStatus, SourceContext
from dataset_schema_profiler.harmonization.rules import RuleCatalog
from dataset_schema_profiler.harmonization.transformer import Harmonizer

FIELDS = (
    "schema_id",
    "platform",
    "source_field",
    "semantic_concept",
    "canonical_entity",
    "canonical_field",
    "transformation",
    "decision",
    "coverage_eligible",
    "rule_id",
)


def make_harmonizer(
    tmp_path: Path,
    extra: list[tuple[str, str, str, str, str]],
    *,
    temporal_policy: dict | None = None,
    brazil: bool = False,
    collision_policies: dict | None = None,
) -> tuple[Harmonizer, SourceContext]:
    rows = [
        ("__platform__", "platform", "Content", "platform", "copy_schema_platform"),
        (
            "__content_kind__",
            "content.type",
            "Content",
            "type",
            "map_content_kind_to_POST_or_COMMENT",
        ),
        *extra,
    ]
    mapping = tmp_path / "mapping.csv"
    with mapping.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        writer.writeheader()
        for index, (source_field, semantic, entity, field, transformation) in enumerate(rows):
            writer.writerow(
                {
                    "schema_id": "schema_test",
                    "platform": "TWITTER",
                    "source_field": source_field,
                    "semantic_concept": semantic,
                    "canonical_entity": entity,
                    "canonical_field": field,
                    "transformation": transformation,
                    "decision": "mapped",
                    "coverage_eligible": "true",
                    "rule_id": f"test_{index}",
                }
            )
    rules = {
        "rules": [
            {
                "match": {"schema_id": ["schema_test"]},
                "outputs": [{"transformation": "parse_datetime_brazil_abbreviation"}],
            }
        ]
        if brazil
        else [],
        "temporal_policies": {
            "default": {"candidate_precedence": ["created_at", "time"]},
            "schemas": {"schema_test": temporal_policy or {}},
        },
        "harmonization": {
            "default_collision_policy": "require_equal",
            "collision_policies": collision_policies or {},
            "media_generic_type": "OTHER",
        },
    }
    rules_path = tmp_path / "rules.json"
    rules_path.write_text(json.dumps(rules), encoding="utf-8")
    context = SourceContext(
        "dataset/file.csv",
        "dataset",
        "schema_test",
        "TWITTER",
        "post",
        ("post",),
        tmp_path / "file.csv",
        row_number=7,
    )
    return Harmonizer(RuleCatalog(mapping, rules_path)), context


def test_utc_convention_author_and_hashtags(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            (
                "tags",
                "content.hashtags",
                "Hashtag",
                "value",
                "parse_normalize_and_explode_hashtags",
            ),
        ],
    )
    result = harmonizer.transform(
        {"date": "2024-04-30 09:51:07", "user": "@Pessoa", "tags": "#Saúde #saúde"}, context
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.content["published_at"] == "2024-04-30T09:51:07+00:00"
    assert result.canonical_record.author["username"] == "Pessoa"
    assert result.canonical_record.hashtags == ["saúde"]
    assert result.lineage["published_at_lineage"] == "utc_convention"
    assert result.lineage["row_number"] == 7
    assert result.canonical_record.to_api_payload()["published_at"].endswith("+00:00")


def test_multiple_quarantine_reasons(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            )
        ],
    )
    result = harmonizer.transform({}, context)
    assert result.status == HarmonizationStatus.QUARANTINED
    assert result.reasons == ["missing_published_at", "missing_origin"]


def test_brt_brst_and_time_only(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_datetime_brazil_abbreviation",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
        ],
        brazil=True,
    )
    brt = harmonizer.transform({"date": "2020-01-01 12:00:00 BRT", "user": "a"}, context)
    brst = harmonizer.transform({"date": "2020-01-01 12:00:00 BRST", "user": "a"}, context)
    assert brt.canonical_record.content["published_at"].endswith("-03:00")
    assert brst.canonical_record.content["published_at"].endswith("-02:00")
    assert brt.lineage["published_at_lineage"] == "source_timezone_aware"
    isolated = harmonizer.transform({"date": "12:00:00 BRT", "user": "a"}, context)
    assert "missing_published_at" in isolated.reasons


def test_combined_date_time_fallback_and_coalesce(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "post_created",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
        ],
        temporal_policy={
            "candidates": [
                {"field": "post_created"},
                {"combine": ["post_created_date", "post_created_time"]},
            ]
        },
    )
    result = harmonizer.transform(
        {"post_created_date": "2023-05-01", "post_created_time": "09:30:00", "user": "a"},
        context,
    )
    assert result.canonical_record.content["published_at"] == "2023-05-01T09:30:00+00:00"
    assert result.lineage["published_at_source_field"] == "post_created_date+post_created_time"


def test_media_explosion_and_optional_failure(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            ("images", "media.images", "Media", "type", "constant:IMAGE"),
            ("images", "media.images", "Media", "url", "parse_image_array_and_explode_urls"),
            (
                "bad",
                "media.attachments",
                "Media",
                "url",
                "parse_attachment_objects_and_explode_urls",
            ),
        ],
    )
    result = harmonizer.transform(
        {
            "date": "2020-01-01T00:00:00Z",
            "user": "a",
            "images": '["https://a.example/1", "https://a.example/2"]',
            "bad": "sem URL",
        },
        context,
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.media == [
        {"type": "IMAGE", "url": "https://a.example/1"},
        {"type": "IMAGE", "url": "https://a.example/2"},
    ]
    assert any(issue.code == "transformation_failed" for issue in result.issues)


def test_media_duration_without_url_is_preserved(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            ("duration", "media.duration_seconds", "Media", "type", "constant:VIDEO"),
            ("duration", "media.duration_seconds", "Media", "duration", "parse_duration_seconds"),
        ],
    )
    result = harmonizer.transform(
        {"date": "2020-01-01T00:00:00Z", "user": "a", "duration": "PT1M30S"},
        context,
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.media == [{"type": "VIDEO", "duration": 90}]


def test_media_type_without_url_is_preserved(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            ("media_type", "media.type", "Media", "type", "normalize_media_type"),
        ],
    )
    result = harmonizer.transform(
        {"date": "2020-01-01T00:00:00Z", "user": "a", "media_type": "video"},
        context,
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.media == [{"type": "VIDEO"}]


def test_relations_group_fragments_without_internal_target(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            (
                "reply_id",
                "relation.reply.target_id",
                "Relation",
                "relation_type",
                "constant:REPLY_TO",
            ),
            (
                "reply_id",
                "relation.reply.target_id",
                "Relation",
                "target_external_id",
                "preserve_identifier_as_string",
            ),
            (
                "reply_user",
                "relation.reply.author_username",
                "Relation",
                "target_author_username",
                "normalize_username",
            ),
            (
                "rt_id",
                "relation.repost.target_id",
                "Relation",
                "relation_type",
                "constant:REPOST_OF",
            ),
            (
                "rt_id",
                "relation.repost.target_id",
                "Relation",
                "target_external_id",
                "preserve_identifier_as_string",
            ),
        ],
    )
    result = harmonizer.transform(
        {
            "date": "2020-01-01T00:00:00Z",
            "user": "a",
            "reply_id": 10,
            "reply_user": "@b",
            "rt_id": 20,
        },
        context,
    )
    assert result.canonical_record.relations == [
        {"relation_type": "REPLY_TO", "target_external_id": "10", "target_author_username": "b"},
        {"relation_type": "REPOST_OF", "target_external_id": "20"},
    ]


def test_optional_collision_omits_field_without_quarantine(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            (
                "id",
                "content.external_id",
                "Content",
                "external_id",
                "preserve_identifier_as_string",
            ),
            (
                "shortcode",
                "content.external_id",
                "Content",
                "external_id",
                "preserve_identifier_as_string",
            ),
        ],
    )
    result = harmonizer.transform(
        {"date": "2020-01-01T00:00:00Z", "user": "a", "id": "123", "shortcode": "ABC"},
        context,
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.content["external_id"] is None
    assert any(issue.code == "unresolved_collision" for issue in result.issues)


def test_container_candidate_needs_future_resolution(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("group", "container.name", "Container", "name", "normalize_text"),
            ("group", "container.name", "Container", "platform", "copy_source_platform"),
            ("group", "container.name", "Container", "type", "constant:GROUP"),
        ],
    )
    result = harmonizer.transform({"date": "2020-01-01T00:00:00Z", "group": "Grupo"}, context)
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.author is None
    assert result.canonical_record.container_candidate["name"] == "Grupo"
    with pytest.raises(ValueError):
        result.canonical_record.to_api_payload()
    assert result.canonical_record.to_api_payload(container_id=5)["container_id"] == 5


def test_declared_scalar_coalesce_uses_field_precedence(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "date",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
            ("text", "content.text", "Content", "text", "normalize_text"),
            ("description", "content.description", "Content", "text", "normalize_text"),
        ],
        collision_policies={
            "Content.text": {"strategy": "coalesce", "precedence": ["text", "description"]}
        },
    )
    result = harmonizer.transform(
        {
            "date": "2020-01-01T00:00:00Z",
            "user": "a",
            "text": "principal",
            "description": "secundário",
        },
        context,
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.content["text"] == "principal"


def test_missing_temporal_precedence_is_quarantined(tmp_path: Path) -> None:
    harmonizer, context = make_harmonizer(
        tmp_path,
        [
            (
                "one",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            (
                "two",
                "content.published_at",
                "Content",
                "published_at",
                "parse_published_datetime_utc_convention",
            ),
            ("user", "author.username", "Author", "username", "normalize_username"),
        ],
    )
    result = harmonizer.transform(
        {"one": "2020-01-01T00:00:00Z", "two": "2020-01-02T00:00:00Z", "user": "a"}, context
    )
    assert result.status == HarmonizationStatus.QUARANTINED
    assert "unresolved_collision" in result.reasons
    assert "missing_published_at" in result.reasons
