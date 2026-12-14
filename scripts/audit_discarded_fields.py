"""Audita descartes sobre fontes curadas, sem executar harmonização ou importação."""

from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataset_schema_profiler.harmonization.rules import read_csv_rows  # noqa: E402
from dataset_schema_profiler.harmonization.transforms import normalize_header  # noqa: E402
from dataset_schema_profiler.sources.catalog import SourceCatalog  # noqa: E402
from dataset_schema_profiler.sources.readers import (  # noqa: E402
    SourceReadStats,
    flatten_json_record,
    header_mapping,
    iter_source_records,
    safe_csv_field_size_limit,
)

VERSION = "1.0.0"
STATES = ("absent", "null", "empty_text", "empty_list", "empty_object", "filled")
MISSING = object()
EXPECTED = {"mapped": 594, "derived": 330, "discarded": 562}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def value_state(value):
    """Não interpreta sentinelas textuais nem desserializa estruturas em strings."""
    if value is MISSING:
        return 0, None
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 1, "null"
    if isinstance(value, str):
        return (2 if not value.strip() else 5), "string"
    if isinstance(value, (list, tuple)):
        return (3 if not value else 5), "list"
    if isinstance(value, dict):
        return (4 if not value else 5), "object"
    return 5, type(value).__name__


def analytical_category(concept):
    """Classifica o conceito explícito, nunca a regra genérica de descarte."""
    if concept.startswith("geo.") or concept in {"author.location", "container.country"}:
        return "GEOGRAFIA", "conceito geográfico explícito"
    if concept.startswith("provenance.export") or concept in {
        "provenance.unused_export_column",
        "provenance.ingestion_error",
        "provenance.ingestion_error_code",
        "provenance.ingestion_warning",
        "provenance.ingestion_warning_code",
    }:
        return "TECNICO_EXPORTACAO", "conceito técnico/exportação explícito"
    for prefix, category in (
        ("provenance.", "PROVENIENCIA_AQUISICAO"),
        ("commercial.", "COMERCIAL"),
        ("annotation.", "METRICAS_ANOTACOES"),
        ("engagement.", "METRICAS_ANOTACOES"),
        ("platform.", "ESPECIFICO_PLATAFORMA"),
        ("author.", "ATRIBUTOS_AUTORIA"),
        ("container.", "ATRIBUTOS_CONTAINER"),
        ("media.", "ATRIBUTOS_MIDIA"),
        ("relation.", "CONTEXTO_RELACOES"),
        ("comment.", "CONTEXTO_COMENTARIOS"),
    ):
        if concept.startswith(prefix):
            return category, f"família semântica {prefix}; não implica equivalência de informação"
    if concept.startswith("content."):
        return "ATRIBUTOS_CONTEUDO", "conceito de conteúdo; relevância e redundância não inferidas"
    return "REVISAO_PENDENTE", "conceito sem classificação analítica segura"


def decisions(mapping, semantics):
    """Mantém cada decisão contextual e expõe hipóteses de correspondência separadamente."""
    totals = Counter(row["decision"] for row in mapping)
    if dict(totals) != EXPECTED or len(mapping) != 1486:
        raise ValueError(f"Matriz diverge de 1486/562: {dict(totals)}; não foi modificada")
    semantic_index = {
        (r["schema_id"], r["platform"], r["source_field"]): r["semantic_concept"] for r in semantics
    }
    kept = defaultdict(list)
    for row in mapping:
        if row["decision"] in {"mapped", "derived"}:
            kept[row["schema_id"], row["platform"]].append(row)
    result = []
    seen = set()
    for row in mapping:
        if row["decision"] != "discarded":
            continue
        key = row["schema_id"], row["platform"], row["source_field"]
        if key in seen:
            raise ValueError(f"Decisão descartada duplicada: {key}")
        seen.add(key)
        category, evidence = analytical_category(row["semantic_concept"])
        candidates = [
            {
                "source_field": other["source_field"],
                "target": other["canonical_entity"] + "." + other["canonical_field"],
                "transformation": other["transformation"],
            }
            for other in kept[key[:2]]
            if other["semantic_concept"] == row["semantic_concept"]
            or other["source_field"] == row["source_field"]
        ]
        result.append(
            {
                **row,
                "decision_id": "|".join(key),
                "analytical_category": category,
                "category_evidence": evidence,
                "semantic_resolution_status": (
                    "matches"
                    if semantic_index.get(key) == row["semantic_concept"]
                    else "missing"
                    if key not in semantic_index
                    else "differs"
                ),
                "representation_hypothesis": candidates,
                "redundancy_confirmed": False,
            }
        )
    return result, dict(totals)


def audit_csv(path, metadata, stats):
    """Reutiliza cabeçalhos e convenções CSV; não completa células ausentes com None."""
    safe_csv_field_size_limit()
    encoding = metadata.get("encoding") or "utf-8-sig"
    if metadata.get("schema_id") == "schema_a6c77d767fe3" and encoding == "latin-1":
        encoding = "utf-8-sig"
    delimiter = metadata.get("delimiter") or ("\t" if path.suffix.lower() == ".tsv" else ",")
    with path.open(encoding=encoding, errors="replace", newline="") as handle:
        reader = csv.reader(handle, delimiter=delimiter)
        nonempty = (row for row in reader if any(str(cell).strip() for cell in row))
        for _ in range(int(metadata.get("header_row") or 0)):
            next(nonempty)
        header = next(nonempty)
        names, indexes = header_mapping(header)
        if not names:
            raise ValueError("Cabeçalho vazio")
        if len(names) < sum(bool(str(x).strip()) for x in header):
            stats.add("normalized_header_collision")
        for row in nonempty:
            if len(row) != len(header):
                stats.add("row_width_mismatch")
            yield {
                name: row[index]
                for name, index in zip(names, indexes, strict=True)
                if index < len(row)
            }


class UTF8Stream:
    """Transcodifica blocos do encoding declarado sem materializar o JSON inteiro."""

    def __init__(self, handle):
        self.handle = handle

    def read(self, size=-1):
        if size < 0:
            raise ValueError("Leitura integral de JSON não permitida")
        return self.handle.read(size).encode("utf-8")


def audit_records(spec, stats):
    """Usa streaming JSON e os mesmos caminhos e flattening do leitor consolidado."""
    path, metadata = spec.context.source_path, spec.metadata
    extension = (metadata.get("extension") or path.suffix).lower()
    if extension in {".csv", ".tsv", ".txt"}:
        yield from audit_csv(path, metadata, stats)
    elif extension == ".json":
        import ijson

        prefix = metadata.get("record_path") or "$"
        if prefix == "$line" or not prefix.startswith("$"):
            raise ValueError(f"record_path não suportado: {prefix}")
        prefix = prefix.removeprefix("$.") if prefix != "$" else ""
        # O corpus consolidado declara arrays de registros nos dois JSON.
        item_prefix = f"{prefix}.item" if prefix else "item"
        with path.open(
            "r", encoding=metadata.get("encoding") or "utf-8-sig", errors="replace"
        ) as handle:
            for item in ijson.items(UTF8Stream(handle), item_prefix, use_float=True):
                if isinstance(item, dict):
                    yield flatten_json_record(item)
                else:
                    stats.add("json_non_object_record")
    else:
        for _, record in iter_source_records(path, metadata, stats):
            yield record


def inspect_source(spec, fields, limit):
    """Conta uma fonte incrementalmente; mantém apenas contadores por campo."""
    started = time.monotonic()
    stats = SourceReadStats()
    states = [[0] * len(STATES) for _ in fields]
    types = [Counter() for _ in fields]
    alternatives = {
        name: normalize_header(name) for name in fields if normalize_header(name) != name
    }
    alternative_counts = {name: [0] * len(STATES) for name in alternatives}
    rows = 0
    error = None
    stat = spec.context.source_path.stat()
    eof = False
    records = audit_records(spec, stats)
    try:
        iterator = itertools.islice(records, limit) if limit else records
        for record in iterator:
            for index, name in enumerate(fields):
                state, kind = value_state(record.get(name, MISSING))
                states[index][state] += 1
                if kind is not None:
                    types[index][kind] += 1
            for name, alternative in alternatives.items():
                state, _ = value_state(record.get(alternative, MISSING))
                alternative_counts[name][state] += 1
            rows += 1
        eof = not limit or rows < limit
    except Exception as exc:
        # Não registra valores brutos nem mensagens que possam conter dados pessoais.
        error = type(exc).__name__
    finally:
        records.close()
    after = spec.context.source_path.stat()
    changed = (stat.st_size, stat.st_mtime_ns) != (after.st_size, after.st_mtime_ns)
    return {
        "source_id": spec.context.source_id,
        "dataset_id": spec.context.dataset_id,
        "schema_id": spec.context.schema_id,
        "platform": spec.context.platform,
        "effective_path": spec.effective_path,
        "resolved_path": str(spec.context.source_path),
        "bytes_total": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "rows_examined": rows,
        "eof": eof,
        "error": error,
        "source_changed": changed,
        "normalization_alternatives": {
            name: {"alternative_key": alternatives[name], **dict(zip(STATES, counts, strict=True))}
            for name, counts in alternative_counts.items()
        },
        "reader_issues": dict(stats.issues),
        "seconds": time.monotonic() - started,
        "fields": {
            name: {**dict(zip(STATES, counts, strict=True)), "types": dict(kinds)}
            for name, counts, kinds in zip(fields, states, types, strict=True)
        },
    }


def write_json(path, data):
    """Publica JSON atomicamente para permitir retomada de fontes concluídas."""
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def write_csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(
            {
                k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                for k, v in row.items()
            }
            for row in rows
        )


def metrics(counts):
    total = sum(counts[state] for state in STATES)
    empty = sum(counts[state] for state in ("empty_text", "empty_list", "empty_object"))
    return {
        "records_eligible": total,
        "present": total - counts["absent"],
        "nonnull": total - counts["absent"] - counts["null"],
        **{state: counts[state] for state in STATES},
        "empty": empty,
        "fill_percentage": 100 * counts["filled"] / total if total else None,
    }


def aggregate(decision_rows, key):
    groups = defaultdict(lambda: {"decisions": 0, **dict.fromkeys(STATES, 0)})
    for row in decision_rows:
        group = groups[row[key]]
        group["decisions"] += 1
        for state in STATES:
            group[state] += row[state]
    return {
        key: {"decisions": group["decisions"], **metrics(group)}
        for key, group in sorted(groups.items())
    }


def publish(output, decision_list, results, parameters):  # noqa: C901
    """Separa decisões, oportunidades de campo e registros de fontes físicas."""
    indexes = defaultdict(list)
    for result in results:
        indexes[result["schema_id"], result["platform"]].append(result)
    details, by_source = [], []
    zero_fields = []
    for decision in decision_list:
        counts = Counter(dict.fromkeys(STATES, 0))
        kinds = Counter()
        eligible_sources = indexes[decision["schema_id"], decision["platform"]]
        for result in eligible_sources:
            field = result["fields"][decision["source_field"]]
            for state in STATES:
                counts[state] += field[state]
            kinds.update(field["types"])
            by_source.append(
                {
                    "decision_id": decision["decision_id"],
                    "platform": decision["platform"],
                    "schema_id": decision["schema_id"],
                    "source_field": decision["source_field"],
                    "dataset_id": result["dataset_id"],
                    "source_id": result["source_id"],
                    "effective_path": result["effective_path"],
                    "eof": result["eof"],
                    **metrics(field),
                    "observed_types": field["types"],
                }
            )
        status = (
            "NOT_EXAMINED"
            if not sum(counts.values())
            else "NO_FILLED_VALUES_OBSERVED"
            if not counts["filled"]
            else "REPRESENTATION_HYPOTHESIS"
            if decision["representation_hypothesis"]
            else "FILLED_WITHOUT_IDENTIFIED_CORRESPONDENCE"
        )
        row = {
            **decision,
            "sources_examined": len(eligible_sources),
            "logical_datasets_examined": len({r["dataset_id"] for r in eligible_sources}),
            **metrics(counts),
            "observed_types": dict(kinds),
            "empirical_status": status,
        }
        details.append(row)
        if row["records_eligible"] and not row["present"]:
            zero_fields.append(row["decision_id"])
    totals = Counter(dict.fromkeys(STATES, 0))
    for row in details:
        for state in STATES:
            totals[state] += row[state]
        assert row["filled"] <= row["nonnull"] <= row["present"] <= row["records_eligible"]
        assert row["absent"] + row["null"] + row["empty"] + row["filled"] == row["records_eligible"]
    dimensions = {
        name: aggregate(details, name)
        for name in ("platform", "schema_id", "semantic_concept", "analytical_category")
    }
    global_metrics = metrics(totals)
    for values in dimensions.values():
        for key in ("records_eligible", "filled", "absent", "null", "empty"):
            assert sum(group[key] for group in values.values()) == global_metrics[key]
        assert sum(group["decisions"] for group in values.values()) == 562
    reference = parameters["reference_rows"]
    differences = [
        {
            "source_id": r["source_id"],
            "expected": reference.get(r["source_id"]),
            "observed": r["rows_examined"],
        }
        for r in results
        if r["eof"] and reference.get(r["source_id"]) != r["rows_examined"]
    ]
    summary = {
        "version": VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "parameters": parameters,
        "matrix_totals": EXPECTED,
        "scope_complete": len(results) == parameters["catalog_sources"]
        and all(r["eof"] and not r["error"] and not r["source_changed"] for r in results),
        "physical_sources_examined": len(results),
        "logical_datasets_examined": len({r["dataset_id"] for r in results}),
        "records_examined": sum(r["rows_examined"] for r in results),
        "records_by_platform": dict(
            Counter(
                {
                    p: sum(r["rows_examined"] for r in results if r["platform"] == p)
                    for p in {r["platform"] for r in results}
                }
            )
        ),
        "field_occurrence_metrics": global_metrics,
        "by_dimension": dimensions,
        "decision_status_counts": dict(Counter(r["empirical_status"] for r in details)),
        "never_located_fields": zero_fields,
        "field_key_mismatches": [
            {"source_id": r["source_id"], "schema_id": r["schema_id"], "field": name, **values}
            for r in results
            for name, values in r["normalization_alternatives"].items()
        ],
        "semantic_resolution_counts": dict(
            Counter(r["semantic_resolution_status"] for r in details)
        ),
        "reference_row_differences": differences,
        "read_errors": [
            {"source_id": r["source_id"], "error": r["error"]} for r in results if r["error"]
        ],
        "reader_issues": dict(sum((Counter(r["reader_issues"]) for r in results), Counter())),
        "source_changes": [r["source_id"] for r in results if r["source_changed"]],
        "note": (
            "Oportunidades de campo não são publicações únicas nem informações exclusivas perdidas."
        ),
    }
    write_csv(output / "discarded_fields_audit.csv", details)
    if by_source:
        write_csv(output / "discarded_fields_by_source.csv", by_source)
    write_json(
        output / "sources.json", [{k: v for k, v in r.items() if k != "fields"} for r in results]
    )
    write_json(output / "discarded_fields_summary.json", summary)
    write_report(output, summary, details)
    return summary


def write_report(output, summary, details):
    """Publica evidências agregadas sem reproduzir dados pessoais das fontes."""

    def n(value):
        return f"{value:,}".replace(",", ".")

    lines = [
        "# Auditoria empírica dos atributos descartados",
        "",
        "## Escopo e unidade de análise",
        "",
        f"Cobertura integral: **{summary['scope_complete']}**. "
        f"Foram examinados **{n(summary['records_examined'])} registros**, "
        f"{summary['physical_sources_examined']} fontes físicas e "
        f"{summary['logical_datasets_examined']} datasets lógicos.",
        "",
        "A matriz foi conferida: 1.486 decisões (594 mapped, 330 derived, 562 discarded). "
        "Cada decisão é uma chave plataforma/esquema/campo. As oportunidades abaixo são "
        "pares decisão/registro elegível, não Contents nem informações exclusivas perdidas. "
        "Datasets divididos são agrupados pelo dataset_id consolidado; cada arquivo efetivo "
        "é lido uma vez. Não há deduplicação entre ocorrências históricas.",
        "",
        "## Método e critérios",
        "",
        "SourceCatalog e curation_overrides resolvem a mesma população curada do dry-run. "
        "Os normalizadores de cabeçalhos e o flattening JSON são reutilizados. "
        "CSV é lexical: células vazias são textos vazios e células além do fim de uma "
        "linha curta são ausentes. XLSX usa data_only/read_only: célula em branco "
        "é None, sem distinguir NULL intencional de célula vazia física; fórmulas sem "
        "cache também podem resultar em None. JSON preserva null e ausência; "
        "objetos não vazios são achatados como no leitor original, listas não são expandidas. "
        "Listas/objetos literalmente vazios são vazios; estruturas com membros nulos "
        "continuam estruturalmente preenchidas. Strings '0', 'false', 'null', '[]' e '{}' "
        "são preenchidas. Nenhuma delas é convertida em nulo. Tipos são observados no "
        "formato lido, não tipos inferidos por conteúdo. Linhas totalmente vazias são "
        "ignoradas como no leitor anterior. Não se executam transformações ou HTTP.",
        "",
        "Categorias analíticas derivam de conceitos explícitos, não da regra genérica. "
        "REVIEW/REVISAO_PENDENTE é mantido quando não há conceito classificável. "
        "A correspondência com campos mapped/derived de mesmo conceito ou mesmo campo "
        "é hipótese: não comprova equivalência de valores, sucesso de transformação "
        "ou preservação em banco. Nenhuma redundância foi declarada comprovada.",
        "",
        "## Resultados por plataforma",
        "",
        "| Plataforma | Decisões | Oportunidades elegíveis | Preenchidas | Preenchimento |",
        "|---|---:|---:|---:|---:|",
    ]
    for platform, group in summary["by_dimension"]["platform"].items():
        pct = group["fill_percentage"]
        lines.append(
            f"| {platform} | {group['decisions']} | {n(group['records_eligible'])} "
            f"| {n(group['filled'])} | {pct:.2f}% |"
            if pct is not None
            else f"| {platform} | {group['decisions']} | 0 | 0 | não examinado |"
        )
    lines += [
        "",
        "## Categorias de informação",
        "",
        "| Categoria analítica | Decisões | Ocorrências preenchidas |",
        "|---|---:|---:|",
    ]
    for category, group in summary["by_dimension"]["analytical_category"].items():
        lines.append(f"| {category} | {group['decisions']} | {n(group['filled'])} |")
    lines += [
        "",
        "## Exemplos rastreáveis sem valores pessoais",
        "",
        "Um exemplo por categoria; a seleção é determinística pelo maior volume "
        "de preenchimento, não uma amostra aleatória.",
        "",
    ]
    for category in summary["by_dimension"]["analytical_category"]:
        row = max(
            (r for r in details if r["analytical_category"] == category), key=lambda r: r["filled"]
        )
        lines.append(
            f"- {category}: `{row['decision_id']}`, conceito "
            f"`{row['semantic_concept']}`, regra `{row['rule_id']}`; "
            f"{n(row['filled'])} preenchidas; estado `{row['empirical_status']}`."
        )
    lines += [
        "",
        "## Interpretação e limitações",
        "",
        "**Observações empíricas:** "
        + json.dumps(summary["decision_status_counts"], ensure_ascii=False)
        + ".",
        "",
        "**Hipóteses:** atributos com possível representação em outro destino "
        "necessitam validação dos valores e transformações antes de serem chamados "
        "redundantes. Zero preenchimento é restrito ao universo examinado.",
        "",
        "**Interpretação:** geografia, proveniência, detalhes de reações e atributos "
        "de perfil/mídia podem sustentar análises fora do modelo canônico. "
        "Sua presença mede alcance de preservação, não relevância universal nem "
        "uma quantidade aditiva de informações perdidas. A categoria pode ser ampla "
        "sem que seus membros sejam semanticamente equivalentes.",
        "",
        "Não se auditam valores persistidos nem o efeito da deduplicação. "
        "Classificação original e regras são preservadas. Decodificação usa o "
        "encoding efetivo consolidado, inclusive suas limitações já conhecidas; "
        "não se corrige mojibake nesta auditoria. Hashes dos artefatos e estatísticas "
        "size/mtime dos arquivos fornecem rastreabilidade, mas não são um hash "
        "integral novo do corpus.",
        "",
        f"Campos nunca localizados: {len(summary['never_located_fields'])}. "
        f"Falhas de leitura: {len(summary['read_errors'])}. "
        f"Divergências vs dry-run: {len(summary['reference_row_differences'])}. "
        f"Issues dos leitores: `{summary['reader_issues']}`. "
        f"Resoluções semânticas: `{summary['semantic_resolution_counts']}`.",
        "",
        "Consistência conferida: preenchidas ≤ não nulas ≤ presentes ≤ elegíveis; "
        "ausentes + nulas + vazias + preenchidas = elegíveis. Agregações por "
        "plataforma/esquema/conceito/categoria reconciliam com as 562 decisões "
        "e com os totais de ocorrências. Pilotos não estimam taxas globais.",
        "",
    ]
    (output / "DISCARDED_FIELDS_AUDIT.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):  # noqa: C901
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--semantics", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--overrides", type=Path)
    parser.add_argument("--datasets-root", type=Path)
    parser.add_argument("--platform", action="append")
    parser.add_argument("--schema-id", action="append")
    parser.add_argument("--source-id", action="append")
    parser.add_argument("--max-rows-per-source", type=int, default=0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--inventory-only", action="store_true")
    args = parser.parse_args(argv)
    if args.max_rows_per_source < 0 or args.workers < 1:
        parser.error("Limite deve ser não negativo e workers deve ser positivo")
    root = args.root.resolve()
    paths = {
        "mapping": args.mapping or root / "analysis/canonical/model_v1_mapping.csv",
        "semantics": args.semantics or root / "analysis/semantic/semantic_resolutions.csv",
        "rules": args.rules or root / "config/model_v1_analysis_rules.json",
        "report": args.report or root / "reports/schema/schema_report_v0.2.3.json",
        "overrides": args.overrides or root / "config/curation_overrides.json",
        "reference": root / "analysis/canonical/harmonization_v3/harmonization_by_source.csv",
    }
    decision_list, totals = decisions(
        read_csv_rows(paths["mapping"]), read_csv_rows(paths["semantics"])
    )
    specs = SourceCatalog(
        paths["report"], args.datasets_root or root / "datasets", paths["overrides"], repo_root=root
    ).sources()
    selected = [
        spec
        for spec in specs
        if (not args.platform or spec.context.platform in args.platform)
        and (not args.schema_id or spec.context.schema_id in args.schema_id)
        and (not args.source_id or spec.context.source_id in args.source_id)
    ]
    if not selected:
        raise ValueError("Nenhuma fonte selecionada")
    print(
        json.dumps(
            {
                "mapping": totals,
                "sources": len(selected),
                "datasets": len({s.context.dataset_id for s in selected}),
                "effective_bytes": sum(s.context.source_path.stat().st_size for s in selected),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    if args.inventory_only:
        return 0
    if any(s.metadata.get("extension") == ".json" for s in selected):
        import ijson  # noqa: F401
    output = args.output.resolve()
    if output.exists() and not args.resume:
        raise FileExistsError("Saída existente; use outra pasta ou --resume explicitamente")
    output.mkdir(parents=True, exist_ok=True)
    parts = output / "_sources"
    parts.mkdir(exist_ok=True)
    parameters = {
        "version": VERSION,
        "input_sha256": {k: sha(p) for k, p in paths.items()},
        "script_sha256": sha(Path(__file__)),
        "reader_sha256": sha(root / "src/dataset_schema_profiler/sources/readers.py"),
        "catalog_sha256": sha(root / "src/dataset_schema_profiler/sources/catalog.py"),
        "overrides_code_sha256": sha(root / "src/dataset_schema_profiler/sources/overrides.py"),
        "transforms_sha256": sha(root / "src/dataset_schema_profiler/harmonization/transforms.py"),
        "catalog_sources": len(specs),
        "selected_sources": len(selected),
        "max_rows_per_source": args.max_rows_per_source,
        "source_ids": [s.context.source_id for s in selected],
        "reference_rows": {
            r["source_id"]: int(r["total_read"]) for r in read_csv_rows(paths["reference"])
        },
        "python": sys.version,
        "workers": args.workers,
    }
    state_path = output / "run_parameters.json"
    if state_path.exists() and json.loads(state_path.read_bytes()) != parameters:
        raise ValueError("Retomada incompatível com código/parâmetros/artefatos; não sobrescrever")
    write_json(state_path, parameters)
    fields = defaultdict(list)
    for d in decision_list:
        fields[d["schema_id"], d["platform"]].append(d["source_field"])
    tasks, results = [], []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for spec in selected:
            key = hashlib.sha256(spec.context.source_id.encode()).hexdigest()[:20]
            path = parts / f"{key}.json"
            if path.exists():
                cached = json.loads(path.read_bytes())
                stat = spec.context.source_path.stat()
                if (cached["bytes_total"], cached["mtime_ns"], cached["effective_path"]) != (
                    stat.st_size,
                    stat.st_mtime_ns,
                    spec.effective_path,
                ):
                    raise ValueError(f"Fonte mudou: {spec.context.source_id}")
                if not cached["error"] and not cached["source_changed"]:
                    results.append(cached)
                    continue
            task = pool.submit(
                inspect_source,
                spec,
                fields[spec.context.schema_id, spec.context.platform],
                args.max_rows_per_source,
            )
            tasks.append((task, path))
        destinations = dict(tasks)
        for task in as_completed(destinations):
            result = task.result()
            write_json(destinations[task], result)
            results.append(result)
            print(
                f"[{len(results)}/{len(selected)}] {result['platform']} "
                f"rows={result['rows_examined']} eof={result['eof']} "
                f"error={result['error']} {result['source_id']}",
                flush=True,
            )
    results.sort(key=lambda r: r["source_id"])
    summary = publish(output, decision_list, results, parameters)
    write_json(
        output / "artifact_hashes.json",
        {
            str(p.relative_to(output)): sha(p)
            for p in sorted(output.rglob("*"))
            if p.is_file() and p.name != "artifact_hashes.json"
        },
    )
    print(
        json.dumps(
            {
                k: summary[k]
                for k in (
                    "scope_complete",
                    "records_examined",
                    "field_occurrence_metrics",
                    "read_errors",
                )
            }
        ),
        flush=True,
    )
    return 2 if summary["read_errors"] or summary["source_changes"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
