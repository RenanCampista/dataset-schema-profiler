import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dataset_schema_profiler.harmonization.transforms import (
    parse_datetime_brazil_abbreviation,
    parse_datetime_value,
    parse_published_datetime_sao_paulo,
    parse_published_datetime_utc_convention,
)


def test_brt_and_brst_keep_distinct_offsets():
    brt = parse_datetime_brazil_abbreviation("2020-01-01 12:00:00 BRT")
    brst = parse_datetime_brazil_abbreviation("2020-01-01 12:00:00 BRST")

    assert brt.status == brst.status == "success"
    assert parse_datetime_value(brt.values[0]).utcoffset() == timedelta(hours=-3)
    assert parse_datetime_value(brst.values[0]).utcoffset() == timedelta(hours=-2)


def test_invalid_brazil_timestamp_is_reported_as_failure():
    result = parse_datetime_brazil_abbreviation("não é data BRT")
    assert result.status == "failed"
    assert result.reason == "invalid_datetime"


def test_brt_requires_approved_transformation():
    assert parse_published_datetime_utc_convention("2020-01-01 12:00:00 BRT").status == "failed"
    assert parse_datetime_brazil_abbreviation("2020-01-01 12:00:00").values == [
        "2020-01-01T12:00:00+00:00"
    ]


def test_utc_convention_attaches_timezone_without_shifting_clock():
    result = parse_published_datetime_utc_convention("2020-01-01 12:30:00")
    assert result.values == ["2020-01-01T12:30:00+00:00"]


def test_provenance_rule_recovers_sao_paulo_before_converting_to_utc():
    result = parse_published_datetime_sao_paulo("2020-01-01 12:30:00")
    assert result.values == ["2020-01-01T15:30:00+00:00"]


def test_time_only_cannot_become_published_at():
    result = parse_published_datetime_utc_convention("12:30:00")
    assert result.status == "failed"


def test_time_only_with_brt_cannot_borrow_execution_date():
    result = parse_datetime_brazil_abbreviation("12:30:00 BRT")
    assert result.status == "failed"
