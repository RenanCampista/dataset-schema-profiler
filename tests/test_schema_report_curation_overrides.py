from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from schema_report import analyze_datasets


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def analyze(base_path: Path, overrides_path: Path) -> dict[str, object]:
    return analyze_datasets(
        base_path,
        preview_rows=5,
        similarity_threshold=0.95,
        hash_mode="all",
        curation_overrides_path=overrides_path,
    )


def test_curated_override_replaces_analysis_path_without_duplicating_source(
    tmp_path: Path,
) -> None:
    datasets = tmp_path / "datasets"
    original = datasets / "PLATFORM" / "original.csv"
    curated = datasets / "PLATFORM" / "curated" / "original_validated.csv"
    original.parent.mkdir(parents=True)
    curated.parent.mkdir(parents=True)
    original.write_text("legacy_id,legacy_text\n1,old\n", encoding="utf-8")
    curated.write_text("canonical_id,canonical_text,quality_flag\n1,new,true\n", encoding="utf-8")

    write_json(
        original.parent / "dataset-manifest.json",
        {"dataset_id": "dataset_original", "parts": ["original.csv"]},
    )
    write_json(
        curated.parent / "dataset-manifest.json",
        {"dataset_id": "dataset_curated_must_be_ignored", "parts": ["original_validated.csv"]},
    )

    overrides_path = tmp_path / "config" / "curation_overrides.json"
    write_json(
        overrides_path,
        {"replacements": {"PLATFORM/original.csv": "PLATFORM/curated/original_validated.csv"}},
    )

    report = analyze(datasets, overrides_path)
    summary = report["summary"]
    assert summary["physical_files_found"] == 1
    assert summary["manifest_files_found"] == 1
    assert summary["sources_analyzed"] == 1
    assert summary["curation_overrides_configured"] == 1
    assert summary["curation_overrides_applied"] == 1

    assert [manifest["dataset_id"] for manifest in report["manifests"]] == ["dataset_original"]
    source = report["sources"][0]
    assert source["source_id"] == "PLATFORM/original.csv"
    assert source["path"] == "PLATFORM/original.csv"
    assert source["file"] == "original.csv"
    assert source["analysis_path"] == "PLATFORM/curated/original_validated.csv"
    assert source["curation_override_applied"] is True
    assert source["normalized_headers"] == [
        "canonical_id",
        "canonical_text",
        "quality_flag",
    ]
    assert source["physical_file_sha256"] == hashlib.sha256(curated.read_bytes()).hexdigest()
    assert source["logical_dataset_id"] == "dataset_original"
    assert report["logical_datasets"][0]["physical_files"] == ["PLATFORM/original.csv"]
    assert report["curation_overrides"] == [
        {
            "original_path": "PLATFORM/original.csv",
            "analysis_path": "PLATFORM/curated/original_validated.csv",
        }
    ]


def test_invalid_override_falls_back_to_original_and_records_error(tmp_path: Path) -> None:
    datasets = tmp_path / "datasets"
    original = datasets / "PLATFORM" / "original.csv"
    original.parent.mkdir(parents=True)
    original.write_text("original_id,original_text\n1,kept\n", encoding="utf-8")

    overrides_path = tmp_path / "config" / "curation_overrides.json"
    write_json(
        overrides_path,
        {"replacements": {"PLATFORM/original.csv": "PLATFORM/curated/missing.csv"}},
    )

    report = analyze(datasets, overrides_path)

    assert report["summary"]["sources_analyzed"] == 1
    assert report["summary"]["curation_overrides_applied"] == 0
    source = report["sources"][0]
    assert source["path"] == "PLATFORM/original.csv"
    assert source["normalized_headers"] == ["original_id", "original_text"]
    assert "analysis_path" not in source
    assert any("Arquivo curated não encontrado" in error["error"] for error in report["errors"])
