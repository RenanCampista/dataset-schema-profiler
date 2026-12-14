"""Regressões das decisões de origem e identidade para o corpus histórico."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.models import HarmonizationStatus, SourceContext
from dataset_schema_profiler.harmonization.rules import RuleCatalog
from dataset_schema_profiler.harmonization.transformer import Harmonizer
from dataset_schema_profiler.harmonization.transforms import (
    instagram_shortcode_from_permalink_or_skip,
)
from dataset_schema_profiler.sources.readers import SourceReadStats, iter_csv_records

ROOT = Path(__file__).resolve().parents[1]
HARMONIZER = Harmonizer(
    RuleCatalog(
        ROOT / "analysis/canonical/model_v1_mapping.csv",
        ROOT / "config/model_v1_analysis_rules.json",
    )
)


def transform(schema: str, platform: str, record: dict[str, str]):
    context = SourceContext(
        "teste.csv", "dataset_teste", schema, platform, "post", ("post",), ROOT / "teste.csv"
    )
    return HARMONIZER.transform(record, context)


def test_facebook_page_author_post_id_and_video() -> None:
    result = transform(
        "schema_7bfe2f1d1fc9",
        "FACEBOOK",
        {
            "post_created": "2024-04-30 09:51:07 BRT",
            "facebook_id": "100000000000001",
            "page_name": "Projeto Demo",
            "user_name": "projeto_demo",
            "url": "https://www.facebook.com/10000000002/posts/10000000000000003",
            "video_length": "00:00:30",
            "post_views": "100",
            "total_views": "120",
            "total_views_for_all_crossposts": "300",
        },
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    record = result.canonical_record
    assert record.author["external_id"] == "100000000000001"
    assert record.author["display_name"] == "Projeto Demo"
    assert record.author["username"] == "projeto_demo"
    assert record.container_candidate is None
    assert record.content["external_id"] == "10000000000000003"
    assert record.media[0]["type"] == "VIDEO"
    assert record.engagement["views_count"] == 100


def test_facebook_mixed_source_classifies_each_permalink() -> None:
    base = {"created": "2024-04-30 09:51:07 BRT", "facebook_id": "100000000000004"}
    page = transform(
        "schema_657eeb387571",
        "FACEBOOK",
        {**base, "page_name": "Página", "url": "https://www.facebook.com/example/posts/123"},
    )
    group = transform(
        "schema_657eeb387571",
        "FACEBOOK",
        {
            **base,
            "page_name": "Grupo",
            "url": "https://www.facebook.com/groups/100000000000004/permalink/456",
        },
    )
    assert page.status == group.status == HarmonizationStatus.IMPORTABLE
    assert page.canonical_record.author["external_id"] == "100000000000004"
    assert page.canonical_record.container_candidate is None
    assert page.canonical_record.content["external_id"] == "123"
    assert group.canonical_record.author is None
    assert group.canonical_record.container_candidate["external_id"] == "100000000000004"
    assert group.canonical_record.container_candidate["type"] == "GROUP"
    assert group.canonical_record.content["external_id"] == "456"


def test_instagram_shortcode_conflict_and_numeric_id_exclusion() -> None:
    base = {"date_posted": "2024-04-30T09:51:07Z", "user_posted": "exemplo"}
    safe = transform(
        "schema_4e5e9c9ff4d1",
        "INSTAGRAM",
        {
            **base,
            "pk": "3000000000000000005",
            "post_id": "3000000000000000005",
            "content_id": "DemoCode001",
            "shortcode": "DemoCode001",
            "url": "https://www.instagram.com/p/DemoCode001/",
        },
    )
    conflict = transform(
        "schema_4e5e9c9ff4d1",
        "INSTAGRAM",
        {
            **base,
            "shortcode": "DemoCode001",
            "url": "https://www.instagram.com/p/OutroCodigo/",
        },
    )
    numeric_only = transform(
        "schema_4e5e9c9ff4d1",
        "INSTAGRAM",
        {**base, "pk": "3000000000000000005"},
    )
    assert safe.canonical_record.content["external_id"] == "DemoCode001"
    assert conflict.canonical_record.content["external_id"] is None
    assert any(issue.code == "unresolved_collision" for issue in conflict.issues)
    assert numeric_only.canonical_record.content["external_id"] is None


def test_facebook_bom_is_decoded_before_header_normalization(tmp_path: Path) -> None:
    path = tmp_path / "page.csv"
    path.write_bytes("﻿Page Name,Facebook Id\nPágina,123\n".encode())
    source = {"schema_id": "schema_a6c77d767fe3", "encoding": "latin-1"}
    rows = list(iter_csv_records(path, source, SourceReadStats()))
    assert rows == [(1, {"page_name": "Página", "facebook_id": "123"})]


def test_instagram_permalink_with_descriptive_slug_preserves_post_code() -> None:
    url = "https://www.instagram.com/conta/p/Demo-X_0002/legenda-descritiva/"
    assert instagram_shortcode_from_permalink_or_skip(url).values == ["Demo-X_0002"]
    search = "/search?q=https://www.instagram.com/p/Demo-X_0002/"
    assert instagram_shortcode_from_permalink_or_skip(search).status == "failed"
