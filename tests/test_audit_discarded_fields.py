"""Valida contagens lexicais e unidades da auditoria sem acessar o corpus."""

import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SPEC = importlib.util.spec_from_file_location(
    "discard_audit", ROOT / "scripts/audit_discarded_fields.py"
)
audit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


@pytest.mark.parametrize(
    ("value", "state"),
    [
        (audit.MISSING, 0),
        (None, 1),
        ("", 2),
        (" \t", 2),
        ([], 3),
        ({}, 4),
        ("0", 5),
        ("false", 5),
        ("null", 5),
        ("[]", 5),
        ("{}", 5),
        (0, 5),
        (False, 5),
        ([None], 5),
        ({"x": None}, 5),
    ],
)
def test_presence_states(value, state):
    assert audit.value_state(value)[0] == state


def source(path, metadata, dataset="logical_shared"):
    return SimpleNamespace(
        context=SimpleNamespace(
            source_path=path,
            source_id=path.name,
            dataset_id=dataset,
            schema_id="s",
            platform="TWITTER",
        ),
        effective_path=str(path),
        metadata=metadata,
    )


def test_csv_short_rows_are_absent_not_null(tmp_path):
    path = tmp_path / "part1.csv"
    path.write_text('ID,Valor\n1,\n2\n3,null\n4,"  "\n5,0\n', encoding="utf-8")
    result = audit.inspect_source(source(path, {"extension": ".csv"}), ["valor"], 0)
    field = result["fields"]["valor"]
    assert result["rows_examined"] == 5
    assert result["eof"]
    assert field["absent"] == 1
    assert field["null"] == 0
    assert field["empty_text"] == 2
    assert field["filled"] == 2
    assert result["reader_issues"] == {"row_width_mismatch": 1}


def test_json_nested_null_empty_and_missing(tmp_path):
    pytest.importorskip("ijson")
    path = tmp_path / "data.json"
    path.write_text(
        json.dumps(
            {
                "GraphImages": [
                    {"user": {"id": None}, "items": [], "blob": {}},
                    {"user": {"id": "null"}, "items": [None], "blob": {}},
                    {},
                ]
            }
        ),
        encoding="utf-8",
    )
    result = audit.inspect_source(
        source(path, {"extension": ".json", "record_path": "$.GraphImages"}),
        ["user.id", "items", "blob"],
        0,
    )
    assert result["error"] is None
    assert result["fields"]["user.id"]["null"] == 1
    assert result["fields"]["user.id"]["filled"] == 1
    assert result["fields"]["user.id"]["absent"] == 1
    assert result["fields"]["items"]["empty_list"] == 1
    assert result["fields"]["items"]["filled"] == 1
    assert result["fields"]["blob"]["empty_object"] == 2


def test_xlsx_nulls_and_false_are_distinct(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "cells.xlsx"
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["id", "value"])
    sheet.append([1, None])
    sheet.append([2, False])
    sheet.append([3, "null"])
    book.save(path)
    book.close()
    result = audit.inspect_source(source(path, {"extension": ".xlsx"}), ["value"], 0)
    assert result["error"] is None
    assert result["fields"]["value"]["null"] == 1
    assert result["fields"]["value"]["filled"] == 2


def test_parts_share_dataset_and_limits_are_conservative(tmp_path):
    results = []
    for i in range(2):
        path = tmp_path / f"part{i}.csv"
        path.write_text("id,x\n1,yes\n2,no\n", encoding="utf-8")
        results.append(audit.inspect_source(source(path, {"extension": ".csv"}), ["x"], 1))
    assert sum(r["rows_examined"] for r in results) == 2
    assert len({r["dataset_id"] for r in results}) == 1
    assert not any(r["eof"] for r in results)


def test_categories_do_not_follow_generic_rule():
    assert audit.analytical_category("geo.coordinates")[0] == "GEOGRAFIA"
    assert audit.analytical_category("author.posts_count")[0] == "ATRIBUTOS_AUTORIA"
    assert audit.analytical_category("unknown")[0] == "REVISAO_PENDENTE"


def test_matrix_mismatch_is_explicit():
    with pytest.raises(ValueError, match="Matriz diverge"):
        audit.decisions([], [])


def test_failed_read_is_not_complete(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text('{"records":[{"a":1},', encoding="utf-8")
    pytest.importorskip("ijson")
    result = audit.inspect_source(
        source(path, {"extension": ".json", "record_path": "$.records"}), ["a"], 0
    )
    assert result["error"] is not None
    assert not result["eof"]


def test_curated_replacement_does_not_include_original_again(tmp_path):
    from dataset_schema_profiler.sources.catalog import SourceCatalog

    (tmp_path / "raw.csv").write_text("x\nold\n", encoding="utf-8")
    (tmp_path / "curated.csv").write_text("x\nnew\n", encoding="utf-8")
    report = tmp_path / "report.json"
    report.write_text(
        json.dumps(
            {
                "logical_datasets": [{"dataset_id": "logical_shared"}],
                "sources": [
                    {
                        "source_id": "part1",
                        "path": "raw.csv",
                        "schema_id": "s",
                        "platform": "TWITTER",
                        "logical_dataset_id": "logical_shared",
                    }
                ],
            }
        )
    )
    overrides = tmp_path / "overrides.json"
    overrides.write_text(json.dumps({"replacements": {"raw.csv": "curated.csv"}}))
    specs = SourceCatalog(report, tmp_path, overrides, repo_root=tmp_path).sources()
    assert len(specs) == 1
    stats = audit.SourceReadStats()
    assert list(audit.audit_records(specs[0], stats)) == [{"x": "new"}]


def test_aggregate_counts_opportunities_not_unique_contents():
    rows = [
        {
            "platform": "TWITTER",
            "absent": 1,
            "null": 0,
            "empty_text": 1,
            "empty_list": 0,
            "empty_object": 0,
            "filled": 2,
        }
        for _ in range(2)
    ]
    group = audit.aggregate(rows, "platform")["TWITTER"]
    assert group["decisions"] == 2
    assert group["records_eligible"] == 8
    assert group["filled"] == 4


def test_normalization_mismatch_is_counted_without_remapping(tmp_path):
    path = tmp_path / "header.csv"
    path.write_text("weighted � count\n7\n", encoding="utf-8")
    result = audit.inspect_source(source(path, {"extension": ".csv"}), ["weighted_�_count"], 0)
    assert result["fields"]["weighted_�_count"]["absent"] == 1
    alternative = result["normalization_alternatives"]["weighted_�_count"]
    assert alternative["alternative_key"] == "weighted_count"
    assert alternative["filled"] == 1


def test_cli_full_resume_and_source_change_guard(tmp_path, monkeypatch):
    """Duas partes sintéticas: retomar deve reutilizar resultados sem reler dados."""
    from concurrent.futures import Future

    class InlinePool:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def submit(self, fn, *args):
            future = Future()
            future.set_result(fn(*args))
            return future

    monkeypatch.setattr(audit, "ProcessPoolExecutor", InlinePool)
    paths = {
        "mapping": "analysis/canonical/model_v1_mapping.csv",
        "semantics": "analysis/semantic/semantic_resolutions.csv",
        "report": "reports/schema/schema_report_v0.2.3.json",
        "rules": "config/model_v1_analysis_rules.json",
        "overrides": "config/curation_overrides.json",
        "reference": "analysis/canonical/harmonization_v3/harmonization_by_source.csv",
    }
    for relative in paths.values():
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
    for name in [
        "sources/readers.py",
        "sources/catalog.py",
        "sources/overrides.py",
        "harmonization/transforms.py",
    ]:
        path = tmp_path / "src/dataset_schema_profiler" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# hash fixture\n")
    mapping = []
    for decision, count in audit.EXPECTED.items():
        for index in range(count):
            mapping.append(
                {
                    "schema_id": "s",
                    "platform": "TWITTER",
                    "source_field": f"{decision}_{index}",
                    "semantic_concept": "geo.coordinates",
                    "canonical_entity": "",
                    "canonical_field": "",
                    "transformation": "",
                    "decision": decision,
                    "coverage_eligible": "false",
                    "rule_id": "discard_geo",
                }
            )
    audit.write_csv(tmp_path / paths["mapping"], mapping)
    audit.write_csv(
        tmp_path / paths["semantics"],
        [
            {key: row[key] for key in ("schema_id", "platform", "source_field", "semantic_concept")}
            for row in mapping
        ],
    )
    audit.write_json(tmp_path / paths["rules"], {})
    audit.write_json(tmp_path / paths["overrides"], {})
    datasets = tmp_path / "datasets"
    datasets.mkdir()
    (datasets / "part1.csv").write_text("discarded_0\na\nb\n")
    (datasets / "part2.csv").write_text("discarded_0\nc\n")
    audit.write_json(
        tmp_path / paths["report"],
        {
            "logical_datasets": [{"dataset_id": "logical_shared"}],
            "sources": [
                {
                    "source_id": f"part{i}",
                    "path": f"part{i}.csv",
                    "logical_dataset_id": "logical_shared",
                    "schema_id": "s",
                    "platform": "TWITTER",
                    "extension": ".csv",
                }
                for i in [1, 2]
            ],
        },
    )
    audit.write_csv(
        tmp_path / paths["reference"],
        [{"source_id": "part1", "total_read": 2}, {"source_id": "part2", "total_read": 1}],
    )
    output = tmp_path / "output"
    command = ["--root", str(tmp_path), "--output", str(output)]
    assert audit.main(command) == 0
    summary = json.loads((output / "discarded_fields_summary.json").read_bytes())
    assert summary["scope_complete"]
    assert summary["records_examined"] == 3
    assert summary["logical_datasets_examined"] == 1
    assert summary["field_occurrence_metrics"]["records_eligible"] == 3 * 562
    assert summary["field_occurrence_metrics"]["filled"] == 3

    def forbidden_read(*args):
        raise AssertionError("Retomada não deve reler fontes concluídas")

    monkeypatch.setattr(audit, "inspect_source", forbidden_read)
    assert audit.main([*command, "--resume"]) == 0
    (datasets / "part1.csv").write_text("discarded_0\nchanged\n")
    with pytest.raises(ValueError, match="Fonte mudou"):
        audit.main([*command, "--resume"])
