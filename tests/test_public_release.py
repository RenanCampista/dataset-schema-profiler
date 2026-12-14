"""Verifica a publicação usando apenas os artefatos distribuídos e dados sintéticos."""

import csv
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "reports/schema/schema_report_v0.2.3.json"
CANONICAL = ROOT / "analysis/canonical"
SEMANTIC = ROOT / "analysis/semantic/semantic_resolutions.csv"


def execute(*args):
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        env={**os.environ, "PYTHONUTF8": "1"},
    ).stdout.decode("utf-8")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def test_synthetic_pipeline():
    actual = json.loads(execute("scripts/demo.py"))
    assert actual == json.loads((ROOT / "examples/expected/results.json").read_bytes())
    accepted = [r for r in actual if r["status"] == "IMPORTABLE"]
    assert len(accepted) == 7
    assert len({r["platform"] for r in accepted}) == 6
    assert [r["reasons"] for r in actual if r["status"] == "QUARANTINED"] == [["missing_origin"]]


def test_synthetic_schema_fingerprints(tmp_path):
    output = tmp_path / "report.json"
    execute(
        "src/schema_report.py",
        "examples/datasets",
        "--output",
        output,
        "--curation-overrides",
        "examples/curation_overrides.json",
    )
    result = json.loads(output.read_bytes())
    assert not result["errors"]
    reference = json.loads((ROOT / "examples/report.json").read_bytes())
    for report in [reference, result]:
        assert len(report["sources"]) == 6
    assert {s["source_id"]: s["schema_id"] for s in reference["sources"]} == {
        s["source_id"]: s["schema_id"] for s in result["sources"]
    }


def test_structural_reproduction(tmp_path):
    execute(
        "tools/analyze_model_v1.py",
        "analyze",
        "--report",
        CATALOG,
        "--dbml",
        "docs/models/v1/dbdiagram.dbml",
        "--semantic-map",
        SEMANTIC,
        "--rules",
        "config/model_v1_analysis_rules.json",
        "--output-dir",
        tmp_path,
    )
    outputs = list(CANONICAL.glob("model_v1_*.csv"))
    assert len(outputs) == 6

    def records(path):
        with path.open(encoding="utf-8-sig", newline="") as handle:
            return Counter(map(tuple, csv.reader(handle)))

    for original in outputs:
        assert records(original) == records(tmp_path / original.name), original.name


def test_catalog_integrity():
    report = json.loads(CATALOG.read_bytes())
    sources = {r["source_id"]: r for r in report["sources"]}
    groups = {r["dataset_id"]: r for r in report["logical_datasets"]}
    assert (len(sources), len(groups), len(report["schemas"])) == (274, 250, 46)
    for source_id, source in sources.items():
        assert source_id in groups[source["logical_dataset_id"]]["source_ids"]
    for schema in report["schemas"]:
        assert all(sources[s]["schema_id"] == schema["schema_id"] for s in schema["sources"])
    resolutions = rows(SEMANTIC)
    assert len(resolutions) == 1193
    assert len({(r["schema_id"], r["platform"], r["source_field"]) for r in resolutions}) == 1192
    for path in CANONICAL.rglob("*.csv"):
        for row in rows(path):
            if "dataset_id" in row:
                assert row["dataset_id"] in groups
            if "source_id" in row:
                assert sources[row["source_id"]]["logical_dataset_id"] == row["dataset_id"]
            assert not {"samples", "value_samples", "row_number", "effective_path"} & row.keys()


def test_original_harmonization_inputs():
    report = json.loads((CANONICAL / "harmonization_v3/harmonization_summary.json").read_bytes())
    assert report["totals"]["total_read"] == 64656100
    assert report["totals"]["importable"] == 64078195
    for key, path in [
        ("mapping_sha256", CANONICAL / "model_v1_mapping.csv"),
        ("rules_sha256", ROOT / "config/model_v1_analysis_rules.json"),
    ]:
        assert hashlib.sha256(path.read_bytes()).hexdigest() == report[key]
