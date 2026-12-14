"""Regressões dos namespaces e da perda de precisão dos identificadores."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.identifiers import (
    exact_facebook_post_id,
    resolve_scientific_content_id,
)
from dataset_schema_profiler.harmonization.models import HarmonizationStatus, SourceContext
from dataset_schema_profiler.harmonization.rules import RuleCatalog
from dataset_schema_profiler.harmonization.transformer import Harmonizer
from dataset_schema_profiler.harmonization.transforms import (
    instagram_shortcode_or_skip,
    preserve_identifier_as_string,
)

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def harmonizer():
    return Harmonizer(
        RuleCatalog(
            ROOT / "analysis/canonical/model_v1_mapping.csv",
            ROOT / "config/model_v1_analysis_rules.json",
        )
    )


def context(platform, schema):
    return SourceContext(
        "test.csv", "test", schema, platform, "post", ("post",), Path("test.csv"), row_number=1
    )


def test_twitter_scientific_is_optional_and_records_lineage(harmonizer):
    raw = "2.3450000000001E+17"
    result = harmonizer.transform(
        {
            "id": raw,
            "from_user": "person",
            "from_user_id": "123",
            "created_at": "2012-08-24T12:00:00+00:00",
        },
        context("TWITTER", "schema_05d58e3e1e51"),
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.content["external_id"] is None
    assert any(issue.code == "source_identifier_precision_lost" for issue in result.issues)
    step = next(s for s in result.lineage["steps"] if s["target"] == "Content.external_id")
    assert step["source_value"] == raw
    assert step["raw_identifier_discarded"]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.facebook.com/page/posts/1000000000000006/",
        "https://www.facebook.com/page/posts/description/1000000000000006/",
        "https://www.facebook.com/groups/123/permalink/1000000000000006/",
        "https://www.facebook.com/story.php?story_fbid=1000000000000006&id=123",
    ],
)
def test_facebook_scientific_uses_exact_post_namespace(url):
    r = resolve_scientific_content_id(
        "9,12300000000001E+015", {"url": url}, "FACEBOOK", "schema_8c56106189d6"
    )
    assert r.status == "success"
    assert r.values == ["1000000000000006"]
    assert r.reason == "canonical_post_namespace_from_permalink"


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://www.facebook.com/123",
        "https://www.facebook.com/page/videos/123/",
        "https://www.facebook.com/photo.php?fbid=123",
        "https://www.facebook.com/page/photos/123/",
        "https://www.facebook.com/page/posts/pfbid123/",
        "https://example.com/page/posts/123/",
        "https://www.facebook.com.evil.example/page/posts/123/",
        "/search?q=https://www.facebook.com/page/posts/123/",
    ],
)
def test_facebook_no_safe_alternative(url):
    r = resolve_scientific_content_id(
        "9,12300000000001E+015", {"url": url, "profileid": "123"}, "FACEBOOK", "schema_8c56106189d6"
    )
    assert not r.values
    assert exact_facebook_post_id(url) is None


def test_facebook_conflicting_post_ids_are_not_selected():
    r = resolve_scientific_content_id(
        "1e17",
        {"url": "https://facebook.com/a/posts/123", "posturl": "https://facebook.com/a/posts/456"},
        "FACEBOOK",
        "schema_8c56106189d6",
    )
    assert r.status == "failed"
    assert not r.values


@pytest.mark.parametrize("shortcode", ["A1dve04a1aZ", "XYZZqE7Up_y", "D01Bze7LmZs"])
def test_instagram_shortcodes_are_opaque(shortcode):
    assert instagram_shortcode_or_skip(shortcode).values == [shortcode]
    assert preserve_identifier_as_string(shortcode).values == [shortcode]
    assert resolve_scientific_content_id(shortcode, {}, "INSTAGRAM", "schema_4a8f35221d23") is None


@pytest.mark.parametrize(
    "value", [2.3450000000001e17, 9007199254740992.0, 1.0, 1.5, float("inf"), float("nan")]
)
def test_float_does_not_claim_identifier_precision(value):
    result = preserve_identifier_as_string(value)
    assert result.status == "failed"
    assert result.reason == "identifier_float_precision_unverified"
    assert not result.values


@pytest.mark.parametrize(
    "value", ["230000000000000007", "000230000000000000007", 230000000000000007]
)
def test_exact_decimal_is_preserved(value):
    assert preserve_identifier_as_string(value).values == [str(value)]


def test_scientific_detection_is_anchored_and_scoped():
    assert resolve_scientific_content_id("prefix1e17", {}, "TWITTER", "schema_05d58e3e1e51") is None
    assert resolve_scientific_content_id("1e17", {}, "INSTAGRAM", "schema_4a8f35221d23") is None
    assert resolve_scientific_content_id("1e17", {}, "TWITTER", "other_schema") is None


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://www.facebook.com/page/posts/description/1000000000000006/", "1000000000000006"),
        ("https://www.facebook.com/page/videos/1000000000000006/", None),
        ("https://www.facebook.com/page", None),
    ],
)
def test_facebook_harmonizer_keeps_content_importable(harmonizer, url, expected):
    result = harmonizer.transform(
        {
            "id": "9,12300000000001E+015",
            "profileid": "123",
            "time": "2024-01-01T12:00:00+00:00",
            "url": url,
        },
        context("FACEBOOK", "schema_8c56106189d6"),
    )
    assert result.status == HarmonizationStatus.IMPORTABLE
    assert result.canonical_record.content["external_id"] == expected
    assert any(i.code == "source_identifier_precision_lost" for i in result.issues)
    step = next(s for s in result.lineage["steps"] if s["target"] == "Content.external_id")
    assert step["raw_identifier_discarded"]
    if expected:
        assert step["alternative_sources"]["url"]["post_id"] == expected
