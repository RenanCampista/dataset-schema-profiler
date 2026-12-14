#!/usr/bin/env python3
"""
Análise declarativa de cobertura do modelo canônico.

Princípio:
- Nenhum schema_id, plataforma, campo do modelo ou decisão semântica fica
  codificado no Python.
- O modelo é lido do DBML.
- As decisões de mapeamento e restrições ficam em um JSON externo.
- A resolução semântica schema + plataforma + source_field -> semantic_concept
  fica em um CSV externo.

Subcomandos:

1) Criar uma resolução semântica inicial a partir do model_v1_mapping.csv antigo:

   python tools/analyze_model_v1.py bootstrap-semantic \
     --mapping analysis/canonical/model_v1_mapping.csv \
     --output work/bootstrap.csv

   O CSV gerado deve ser revisado/corrigido quando necessário. A partir daí,
   ele passa a ser a entrada semântica da análise, e não o mapping antigo.

2) Gerar novamente os artefatos:

   python tools/analyze_model_v1.py analyze \
     --report reports/schema/schema_report_v0.2.3.json \
     --dbml docs/models/v1/dbdiagram.dbml \
     --semantic-map analysis/semantic/semantic_resolutions.csv \
     --rules config/model_v1_analysis_rules.json \
     --output-dir work/coverage

Saídas:
- model_v1_mapping.csv
- model_v1_field_coverage.csv
- model_v1_platform_coverage.csv
- model_v1_dataset_gaps.csv
- model_v1_dataset_coverage.csv
- model_v1_platform_utilization.csv

A análise é estrutural. Transformações declaradas como derivadas podem ser
marcadas no JSON com counts_for_coverage=false quando ainda precisam ser
validadas por valores reais.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# CSV helpers
# ---------------------------------------------------------------------------


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: Iterable[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def pct(num: int, den: int) -> float:
    return round((num / den * 100.0) if den else 0.0, 2)


def classify(percent: float) -> str:
    if percent == 0:
        return "absent"
    if percent < 5:
        return "very_rare"
    if percent < 20:
        return "rare"
    if percent < 50:
        return "moderate"
    if percent < 80:
        return "common"
    return "very_common"


# ---------------------------------------------------------------------------
# DBML parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DbmlField:
    entity: str
    field: str
    db_type: str
    not_null: bool
    primary_key: bool
    increment: bool


def entity_name(table_name: str) -> str:
    return "".join(part[:1].upper() + part[1:] for part in table_name.split("_"))


def parse_dbml(path: Path) -> dict[str, dict[str, DbmlField]]:
    """
    Parser intencionalmente pequeno para o subconjunto usado pelo dbdiagram:
      Table foo {
        field type [pk, not null, increment, ref: > bar.id]
      }

    O script não codifica nomes de tabela/campo; tudo vem do DBML.
    """
    tables: dict[str, dict[str, DbmlField]] = {}
    current_table: str | None = None
    in_indexes = False

    table_re = re.compile(r"^\s*Table\s+([A-Za-z_][\w]*)\s*\{\s*$")
    field_re = re.compile(
        r"^\s*([A-Za-z_][\w]*)\s+([A-Za-z_][\w]*(?:\([^)]*\))?)\s*(\[[^\]]*\])?\s*$"
    )

    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("//"):
            continue

        table_match = table_re.match(raw)
        if table_match:
            current_table = table_match.group(1)
            tables[current_table] = {}
            in_indexes = False
            continue

        if current_table is None:
            continue

        if line.startswith("indexes"):
            in_indexes = True
            continue

        if line == "}":
            if in_indexes:
                in_indexes = False
            else:
                current_table = None
            continue

        if in_indexes or line.startswith("Note:") or line.startswith("Ref:"):
            continue

        match = field_re.match(raw)
        if not match:
            continue

        field, db_type, attrs = match.groups()
        attrs_text = (attrs or "").lower()
        entity = entity_name(current_table)
        tables[current_table][field] = DbmlField(
            entity=entity,
            field=field,
            db_type=db_type,
            not_null="not null" in attrs_text,
            primary_key=bool(re.search(r"\bpk\b", attrs_text)),
            increment="increment" in attrs_text,
        )

    if not tables:
        raise RuntimeError(f"Nenhuma tabela encontrada no DBML: {path}")

    return tables


def model_fields_from_dbml(tables: dict[str, dict[str, DbmlField]]) -> dict[str, list[str]]:
    return {entity_name(table): list(fields) for table, fields in tables.items()}


def dbml_target_set(tables: dict[str, dict[str, DbmlField]]) -> set[tuple[str, str]]:
    return {(field.entity, field.field) for fields in tables.values() for field in fields.values()}


# ---------------------------------------------------------------------------
# Schema report normalization
# ---------------------------------------------------------------------------


def norm_platform(value: Any) -> str:
    return str(value or "").strip().upper()


def norm_kind(value: Any) -> set[str]:
    """
    Normaliza o tipo estrutural sem transformar "mixed" em post+comment.

    "mixed" significa que o dataset/schema exige classificação por registro.
    Portanto, restrições exclusivas de POST ou COMMENT não devem reprovar o
    dataset inteiro durante a análise estrutural.
    """
    if value is None:
        return {"unknown"}

    values: list[str] = []
    if isinstance(value, list):
        values = [str(v) for v in value]
    else:
        values = re.split(r"[,|/;]+", str(value))

    result: set[str] = set()
    for item in values:
        v = item.strip().lower()
        if not v:
            continue
        if v in {"post", "posts", "publication", "content"}:
            result.add("post")
        elif v in {"comment", "comments"}:
            result.add("comment")
        elif v == "mixed":
            result.add("mixed")
        else:
            result.add("unknown")

    return result or {"unknown"}


def schema_index(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(s["schema_id"]): s for s in report.get("schemas", [])}


def schema_platforms(report: dict[str, Any]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)

    for source in report.get("sources", []):
        schema_id = source.get("schema_id")
        if not schema_id:
            continue
        platform = norm_platform(source.get("platform_hint") or source.get("platform"))
        if platform:
            result[str(schema_id)].add(platform)

    for dataset in report.get("logical_datasets", []):
        platform = norm_platform(dataset.get("platform"))
        for schema_id in dataset.get("schema_ids", []) or []:
            if platform:
                result[str(schema_id)].add(platform)

    # fallback: schema-level metadata
    for schema in report.get("schemas", []):
        schema_id = str(schema["schema_id"])
        platform = norm_platform(schema.get("platform") or schema.get("platform_hint"))
        if platform:
            result[schema_id].add(platform)

    return result


def schema_kinds(report: dict[str, Any]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)

    for schema in report.get("schemas", []):
        schema_id = str(schema["schema_id"])
        for key in ("content_kind", "content_kinds", "kind"):
            if key in schema:
                result[schema_id].update(norm_kind(schema.get(key)))

    for source in report.get("sources", []):
        schema_id = source.get("schema_id")
        if not schema_id:
            continue
        for key in ("content_kind", "content_kinds", "kind"):
            if key in source:
                result[str(schema_id)].update(norm_kind(source.get(key)))

    return result


def logical_datasets(report: dict[str, Any]) -> list[dict[str, Any]]:
    datasets = report.get("logical_datasets")
    if isinstance(datasets, list):
        return datasets
    raise RuntimeError("schema_report não possui logical_datasets.")


def dataset_kinds(
    dataset: dict[str, Any],
    kinds_by_schema: dict[str, set[str]],
) -> set[str]:
    result: set[str] = set()

    for key in ("content_kind", "content_kinds", "kind"):
        if key in dataset:
            result.update(norm_kind(dataset.get(key)))

    for schema_id in dataset.get("schema_ids", []) or []:
        result.update(kinds_by_schema.get(str(schema_id), set()))

    if "unknown" in result and len(result) > 1:
        result.discard("unknown")

    return result or {"unknown"}


# ---------------------------------------------------------------------------
# Semantic map
# ---------------------------------------------------------------------------

SEMANTIC_COLUMNS = [
    "schema_id",
    "platform",
    "source_field",
    "semantic_concept",
]


def bootstrap_semantic(mapping_path: Path, output_path: Path) -> None:
    """
    Extrai somente a camada semântica do mapping antigo.

    IMPORTANTE: o resultado deve ser revisado quando houver descobertas novas
    (por exemplo, um facebook_id que represente grupo e não postagem).
    """
    rows = read_csv(mapping_path)
    required = {"schema_id", "platform", "source_field", "semantic_concept"}
    if not rows or not required <= set(rows[0]):
        raise RuntimeError(
            "O mapping informado não contém schema_id, platform, source_field e semantic_concept."
        )

    output: set[tuple[str, str, str, str]] = set()

    for row in rows:
        source_field = row["source_field"].strip()
        if not source_field or source_field.startswith("__"):
            continue

        platforms = [
            norm_platform(p) for p in re.split(r"[,|]+", row.get("platform", "")) if p.strip()
        ] or [""]

        concept = row.get("semantic_concept", "").strip()

        for platform in platforms:
            output.add(
                (
                    row["schema_id"].strip(),
                    platform,
                    source_field,
                    concept,
                )
            )

    write_csv(
        output_path,
        (dict(zip(SEMANTIC_COLUMNS, values)) for values in sorted(output)),
        SEMANTIC_COLUMNS,
    )


def load_semantic_map(path: Path) -> dict[tuple[str, str, str], list[str]]:
    rows = read_csv(path)
    if not rows:
        raise RuntimeError(f"Mapa semântico vazio: {path}")

    required = set(SEMANTIC_COLUMNS)
    if not required <= set(rows[0]):
        raise RuntimeError(f"{path} precisa conter as colunas: {', '.join(SEMANTIC_COLUMNS)}")

    exact: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    fallback: dict[tuple[str, str], list[str]] = defaultdict(list)

    for row in rows:
        schema_id = row["schema_id"].strip()
        platform = norm_platform(row.get("platform"))
        field = row["source_field"].strip()
        concept = row["semantic_concept"].strip()

        if not schema_id or not field:
            continue

        if platform:
            key = (schema_id, platform, field)
            if concept not in exact[key]:
                exact[key].append(concept)
        else:
            key2 = (schema_id, field)
            if concept not in fallback[key2]:
                fallback[key2].append(concept)

    # guarda os dois níveis no mesmo dicionário por meio de chaves especiais
    result: dict[tuple[str, str, str], list[str]] = dict(exact)
    for (schema_id, field), concepts in fallback.items():
        result[(schema_id, "", field)] = concepts
    return result


def concepts_for(
    semantic_map: dict[tuple[str, str, str], list[str]],
    schema_id: str,
    platform: str,
    source_field: str,
) -> list[str]:
    return (
        semantic_map.get((schema_id, platform, source_field))
        or semantic_map.get((schema_id, "", source_field))
        or [""]
    )


# ---------------------------------------------------------------------------
# Declarative rules
# ---------------------------------------------------------------------------


def load_rules(path: Path) -> dict[str, Any]:
    config = json.loads(path.read_text(encoding="utf-8"))
    if "rules" not in config:
        raise RuntimeError("Arquivo de regras não possui a chave 'rules'.")
    return config


def scalar_or_list_matches(expected: Any, actual: str) -> bool:
    if isinstance(expected, list):
        return any(scalar_or_list_matches(item, actual) for item in expected)
    return str(expected).strip().lower() == str(actual).strip().lower()


def match_rule(rule: dict[str, Any], ctx: dict[str, str]) -> bool:
    match = rule.get("match", {})

    for key in ("schema_id", "platform", "source_field", "semantic_concept"):
        if key in match and not scalar_or_list_matches(match[key], ctx.get(key, "")):
            return False

    regex_fields = {
        "schema_id_regex": "schema_id",
        "platform_regex": "platform",
        "source_field_regex": "source_field",
        "semantic_concept_regex": "semantic_concept",
    }
    for regex_key, ctx_key in regex_fields.items():
        if regex_key in match:
            if not re.search(str(match[regex_key]), ctx.get(ctx_key, ""), re.IGNORECASE):
                return False

    return True


def rule_specificity(rule: dict[str, Any]) -> int:
    match = rule.get("match", {})
    score = 0
    weights = {
        "schema_id": 100,
        "schema_id_regex": 80,
        "platform": 40,
        "platform_regex": 30,
        "source_field": 30,
        "source_field_regex": 20,
        "semantic_concept": 15,
        "semantic_concept_regex": 10,
    }
    for key, weight in weights.items():
        if key in match:
            score += weight
    return score


def choose_rule(rules: list[dict[str, Any]], ctx: dict[str, str]) -> dict[str, Any] | None:
    candidates = [rule for rule in rules if match_rule(rule, ctx)]
    if not candidates:
        return None

    ranked = sorted(
        candidates,
        key=lambda r: (
            int(r.get("priority", 0)),
            rule_specificity(r),
            str(r.get("id", "")),
        ),
        reverse=True,
    )

    best = ranked[0]
    best_key = (int(best.get("priority", 0)), rule_specificity(best))
    tied = [r for r in ranked if (int(r.get("priority", 0)), rule_specificity(r)) == best_key]

    if len(tied) > 1:
        ids = ", ".join(str(r.get("id", "<sem-id>")) for r in tied)
        raise RuntimeError(
            f"Regras ambíguas para {ctx}: {ids}. "
            "Ajuste priority ou torne o seletor mais específico."
        )

    return best


# ---------------------------------------------------------------------------
# Mapping generation
# ---------------------------------------------------------------------------

MAPPING_COLUMNS = [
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
]


def mapping_rows(
    report: dict[str, Any],
    semantic_map: dict[tuple[str, str, str], list[str]],
    config: dict[str, Any],
    dbml_targets: set[tuple[str, str]],
) -> list[dict[str, str]]:
    rules = config["rules"]
    schemas = schema_index(report)
    platforms_by_schema = schema_platforms(report)

    rows: list[dict[str, str]] = []

    for schema_id, schema in sorted(schemas.items()):
        platforms = sorted(platforms_by_schema.get(schema_id) or {""})
        headers = schema.get("headers", []) or []

        for platform in platforms:
            for source_field in headers:
                concepts = concepts_for(semantic_map, schema_id, platform, str(source_field))

                for concept in concepts:
                    ctx = {
                        "schema_id": schema_id,
                        "platform": platform,
                        "source_field": str(source_field),
                        "semantic_concept": concept,
                    }
                    rule = choose_rule(rules, ctx)

                    if rule is None:
                        # "unresolved" = significado semântico ainda desconhecido.
                        # "unmapped" = significado conhecido, mas sem destino/regra no v1.
                        decision = "unresolved" if not concept else "unmapped"
                        rows.append(
                            {
                                "schema_id": schema_id,
                                "platform": platform,
                                "source_field": str(source_field),
                                "semantic_concept": concept,
                                "canonical_entity": "",
                                "canonical_field": "",
                                "transformation": "",
                                "decision": decision,
                                "coverage_eligible": "false",
                                "rule_id": "",
                            }
                        )
                        continue

                    rule_id = str(rule.get("id", ""))
                    top_decision = rule.get("decision")

                    if top_decision in {"discarded", "unresolved", "unmapped"}:
                        rows.append(
                            {
                                "schema_id": schema_id,
                                "platform": platform,
                                "source_field": str(source_field),
                                "semantic_concept": concept,
                                "canonical_entity": "",
                                "canonical_field": "",
                                "transformation": "",
                                "decision": str(top_decision),
                                "coverage_eligible": "false",
                                "rule_id": rule_id,
                            }
                        )
                        continue

                    outputs = rule.get("outputs", [])
                    if not outputs:
                        raise RuntimeError(
                            f"Regra {rule_id} casa com {ctx}, mas não possui outputs."
                        )

                    for output in outputs:
                        entity = str(output["entity"])
                        field = str(output["field"])
                        target = (entity, field)

                        if target not in dbml_targets:
                            raise RuntimeError(
                                f"Regra {rule_id} aponta para {entity}.{field}, "
                                "mas esse campo não existe no DBML."
                            )

                        decision = str(output.get("decision", "mapped"))
                        if decision not in {"mapped", "derived"}:
                            raise RuntimeError(
                                f"Output da regra {rule_id} possui decisão inválida: {decision}"
                            )

                        rows.append(
                            {
                                "schema_id": schema_id,
                                "platform": platform,
                                "source_field": str(source_field),
                                "semantic_concept": concept,
                                "canonical_entity": entity,
                                "canonical_field": field,
                                "transformation": str(output.get("transformation", "copy")),
                                "decision": decision,
                                "coverage_eligible": str(
                                    bool(output.get("counts_for_coverage", True))
                                ).lower(),
                                "rule_id": rule_id,
                            }
                        )

    # Campos derivados de metadados do schema_report.
    for meta in config.get("metadata_mappings", []):
        source_field = str(meta["source_field"])
        semantic_concept = str(meta.get("semantic_concept", ""))

        for schema_id in sorted(schemas):
            platforms = sorted(platforms_by_schema.get(schema_id) or {""})
            for platform in platforms:
                for output in meta.get("outputs", []):
                    entity = str(output["entity"])
                    field = str(output["field"])
                    if (entity, field) not in dbml_targets:
                        raise RuntimeError(
                            f"metadata_mapping aponta para campo inexistente: {entity}.{field}"
                        )
                    rows.append(
                        {
                            "schema_id": schema_id,
                            "platform": platform,
                            "source_field": source_field,
                            "semantic_concept": semantic_concept,
                            "canonical_entity": entity,
                            "canonical_field": field,
                            "transformation": str(output.get("transformation", "")),
                            "decision": "derived",
                            "coverage_eligible": str(
                                bool(output.get("counts_for_coverage", True))
                            ).lower(),
                            "rule_id": str(meta.get("id", "")),
                        }
                    )

    rows.sort(
        key=lambda r: (
            r["schema_id"],
            r["platform"],
            r["source_field"],
            r["semantic_concept"],
            r["canonical_entity"],
            r["canonical_field"],
            r["rule_id"],
        )
    )
    return rows


# ---------------------------------------------------------------------------
# Dataset target resolution
# ---------------------------------------------------------------------------


def positive_mapping(row: dict[str, str]) -> bool:
    return (
        row["decision"] in {"mapped", "derived"}
        and row["coverage_eligible"].lower() == "true"
        and bool(row["canonical_entity"])
        and bool(row["canonical_field"])
    )


def apply_derived_fields(
    targets: set[tuple[str, str]],
    config: dict[str, Any],
) -> set[tuple[str, str]]:
    result = set(targets)

    # Campos sempre gerados internamente.
    for ref in config.get("system_generated_fields", []):
        entity, field = ref.split(".", 1)
        result.add((entity, field))

    # Regras genéricas de derivação de FK/ID interno.
    changed = True
    while changed:
        changed = False

        for rule in config.get("derived_fields", []):
            target_ref = str(rule["field"])
            entity, field = target_ref.split(".", 1)
            target = (entity, field)

            if target in result:
                continue

            ok = False

            if "when_any" in rule:
                required = {tuple(ref.split(".", 1)) for ref in rule["when_any"]}
                ok = bool(required & result)

            elif "when_all" in rule:
                required = {tuple(ref.split(".", 1)) for ref in rule["when_all"]}
                ok = required <= result

            elif "when_entity_has_any" in rule:
                wanted_entity = str(rule["when_entity_has_any"])
                excluded = {tuple(ref.split(".", 1)) for ref in rule.get("exclude", [])}
                ok = any(e == wanted_entity and (e, f) not in excluded for e, f in result)

            if ok:
                result.add(target)
                changed = True

    return result


def targets_by_schema_platform(
    mapping: list[dict[str, str]],
) -> dict[tuple[str, str], set[tuple[str, str]]]:
    result: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for row in mapping:
        if positive_mapping(row):
            result[(row["schema_id"], row["platform"])].add(
                (row["canonical_entity"], row["canonical_field"])
            )
    return result


def dataset_targets(
    report: dict[str, Any],
    mapping: list[dict[str, str]],
    config: dict[str, Any],
) -> dict[str, set[tuple[str, str]]]:
    by_schema_platform = targets_by_schema_platform(mapping)
    result: dict[str, set[tuple[str, str]]] = {}

    for dataset in logical_datasets(report):
        dataset_id = str(dataset["dataset_id"])
        platform = norm_platform(dataset.get("platform"))

        targets: set[tuple[str, str]] = set()
        for schema_id in dataset.get("schema_ids", []) or []:
            targets |= by_schema_platform.get((str(schema_id), platform), set())
            # fallback para schema sem plataforma explícita no mapa semântico
            targets |= by_schema_platform.get((str(schema_id), ""), set())

        result[dataset_id] = apply_derived_fields(targets, config)

    return result


# ---------------------------------------------------------------------------
# Constraints / gaps
# ---------------------------------------------------------------------------


def condition_applies(
    constraint: dict[str, Any],
    kinds: set[str],
    platform: str,
    targets: set[tuple[str, str]],
) -> bool:
    when = constraint.get("when")
    if not when:
        return True

    if "platform_in" in when:
        allowed = {norm_platform(v) for v in when["platform_in"]}
        if platform not in allowed:
            return False

    if "content_kind_any" in when:
        expected = {str(v).lower() for v in when["content_kind_any"]}
        if not (expected & kinds):
            return False

    if "content_kind_all" in when:
        expected = {str(v).lower() for v in when["content_kind_all"]}
        if not expected <= kinds:
            return False

    if "entity_present" in when:
        entity = str(when["entity_present"])
        if not any(e == entity for e, _ in targets):
            return False

    if "target_any" in when:
        expected_targets = {tuple(ref.split(".", 1)) for ref in when["target_any"]}
        if not (expected_targets & targets):
            return False

    return True


def evaluate_constraints(
    report: dict[str, Any],
    targets_by_dataset: dict[str, set[tuple[str, str]]],
    config: dict[str, Any],
) -> tuple[list[dict[str, str]], dict[str, dict[str, int]]]:
    kinds_by_schema = schema_kinds(report)
    gaps: list[dict[str, str]] = []
    gap_counts: dict[str, dict[str, int]] = defaultdict(lambda: {"core": 0, "optional": 0})

    for dataset in logical_datasets(report):
        dataset_id = str(dataset["dataset_id"])
        platform = norm_platform(dataset.get("platform"))
        kinds = dataset_kinds(dataset, kinds_by_schema)
        targets = targets_by_dataset[dataset_id]

        for constraint in config.get("constraints", []):
            if not condition_applies(constraint, kinds, platform, targets):
                continue

            missing_all: list[str] = []
            for ref in constraint.get("all_of", []):
                entity, field = ref.split(".", 1)
                if (entity, field) not in targets:
                    missing_all.append(ref)

            any_of = constraint.get("any_of", [])
            missing_any = False
            if any_of:
                any_targets = {tuple(ref.split(".", 1)) for ref in any_of}
                missing_any = not bool(any_targets & targets)

            if missing_all or missing_any:
                constraint_id = str(constraint["id"])
                scope = str(constraint.get("scope", "core")).lower()
                if scope not in {"core", "optional"}:
                    raise RuntimeError(f"Constraint {constraint_id} possui scope inválido: {scope}")

                missing_parts = list(missing_all)
                if missing_any:
                    missing_parts.append("ANY(" + "|".join(any_of) + ")")

                gaps.append(
                    {
                        "dataset_id": dataset_id,
                        "dataset_name": str(dataset.get("name", "")),
                        "platform": platform,
                        "content_kind": "|".join(sorted(kinds)),
                        "schema_ids": "|".join(str(x) for x in dataset.get("schema_ids", []) or []),
                        "constraint_id": constraint_id,
                        "gap_scope": scope,
                        "missing": "|".join(missing_parts),
                    }
                )
                gap_counts[dataset_id][scope] += 1

    gaps.sort(key=lambda r: (r["platform"], r["dataset_id"], r["gap_scope"], r["constraint_id"]))
    return gaps, {k: dict(v) for k, v in gap_counts.items()}


# ---------------------------------------------------------------------------
# Coverage outputs
# ---------------------------------------------------------------------------


def field_coverage(
    report: dict[str, Any],
    tables: dict[str, dict[str, DbmlField]],
    targets_by_dataset: dict[str, set[tuple[str, str]]],
    config: dict[str, Any],
) -> list[dict[str, Any]]:
    datasets = logical_datasets(report)
    total = len(datasets)
    system = set(config.get("system_generated_fields", []))

    rows: list[dict[str, Any]] = []

    for table, fields in tables.items():
        for field_name, field in fields.items():
            target = (field.entity, field_name)
            matching = sum(
                target in targets_by_dataset[str(dataset["dataset_id"])] for dataset in datasets
            )
            percent = pct(matching, total)

            ref = f"{field.entity}.{field_name}"
            if ref in system or field.increment:
                requirement = "system_generated"
            elif field.not_null:
                requirement = "dbml_not_null"
            else:
                requirement = "optional_or_conditional"

            rows.append(
                {
                    "canonical_entity": field.entity,
                    "canonical_field": field_name,
                    "requirement": requirement,
                    "datasets_matching": matching,
                    "datasets_total": total,
                    "coverage_percent": percent,
                    "classification": classify(percent),
                }
            )

    rows.sort(key=lambda r: (r["canonical_entity"], r["canonical_field"]))
    return rows


def platform_coverage(
    report: dict[str, Any],
    tables: dict[str, dict[str, DbmlField]],
    targets_by_dataset: dict[str, set[tuple[str, str]]],
) -> list[dict[str, Any]]:
    datasets = logical_datasets(report)
    platforms = sorted({norm_platform(dataset.get("platform")) for dataset in datasets})

    rows: list[dict[str, Any]] = []

    for table, fields in tables.items():
        for field_name, field in fields.items():
            target = (field.entity, field_name)

            for platform in platforms:
                platform_datasets = [
                    dataset
                    for dataset in datasets
                    if norm_platform(dataset.get("platform")) == platform
                ]
                total = len(platform_datasets)
                matching = sum(
                    target in targets_by_dataset[str(dataset["dataset_id"])]
                    for dataset in platform_datasets
                )
                percent = pct(matching, total)

                rows.append(
                    {
                        "canonical_entity": field.entity,
                        "canonical_field": field_name,
                        "platform": platform,
                        "datasets_matching": matching,
                        "datasets_total": total,
                        "coverage_percent": percent,
                        "classification": classify(percent),
                    }
                )

    rows.sort(
        key=lambda r: (
            r["canonical_entity"],
            r["canonical_field"],
            r["platform"],
        )
    )
    return rows


def dataset_coverage_rows(
    report: dict[str, Any],
    targets_by_dataset: dict[str, set[tuple[str, str]]],
    gap_counts: dict[str, dict[str, int]],
) -> list[dict[str, Any]]:
    kinds_by_schema = schema_kinds(report)
    rows: list[dict[str, Any]] = []

    for dataset in logical_datasets(report):
        dataset_id = str(dataset["dataset_id"])
        kinds = dataset_kinds(dataset, kinds_by_schema)
        counts = gap_counts.get(dataset_id, {"core": 0, "optional": 0})
        core_gaps = int(counts.get("core", 0))
        optional_gaps = int(counts.get("optional", 0))
        total_gaps = core_gaps + optional_gaps

        rows.append(
            {
                "dataset_id": dataset_id,
                "dataset_name": str(dataset.get("name", "")),
                "platform": norm_platform(dataset.get("platform")),
                "content_kind": "|".join(sorted(kinds)),
                "schema_ids": "|".join(str(x) for x in dataset.get("schema_ids", []) or []),
                "canonical_targets_available": len(targets_by_dataset[dataset_id]),
                "core_gap_count": core_gaps,
                "optional_gap_count": optional_gaps,
                "total_gap_count": total_gaps,
                "core_representable": str(core_gaps == 0).lower(),
                "fully_representable": str(total_gaps == 0).lower(),
                "requires_record_level_validation": str("mixed" in kinds).lower(),
            }
        )

    rows.sort(key=lambda r: (r["platform"], r["dataset_id"]))
    return rows


def platform_utilization(
    report: dict[str, Any],
    mapping: list[dict[str, str]],
    gap_counts: dict[str, dict[str, int]],
) -> list[dict[str, Any]]:
    datasets = logical_datasets(report)
    platforms = sorted({norm_platform(dataset.get("platform")) for dataset in datasets})

    schemas_by_platform: dict[str, set[str]] = defaultdict(set)
    for dataset in datasets:
        platform = norm_platform(dataset.get("platform"))
        schemas_by_platform[platform].update(str(x) for x in dataset.get("schema_ids", []) or [])

    physical_rows = [row for row in mapping if not row["source_field"].startswith("__")]

    rows: list[dict[str, Any]] = []

    for platform in platforms:
        platform_datasets = [
            dataset for dataset in datasets if norm_platform(dataset.get("platform")) == platform
        ]
        total_datasets = len(platform_datasets)

        core_ok = 0
        full_ok = 0
        for dataset in platform_datasets:
            dataset_id = str(dataset["dataset_id"])
            counts = gap_counts.get(dataset_id, {"core": 0, "optional": 0})
            core_gaps = int(counts.get("core", 0))
            optional_gaps = int(counts.get("optional", 0))
            if core_gaps == 0:
                core_ok += 1
            if core_gaps == 0 and optional_gaps == 0:
                full_ok += 1

        platform_rows = [
            row
            for row in physical_rows
            if row["platform"] == platform and row["schema_id"] in schemas_by_platform[platform]
        ]

        physical_keys = {(row["schema_id"], row["source_field"]) for row in platform_rows}
        positive_keys = {
            (row["schema_id"], row["source_field"])
            for row in platform_rows
            if positive_mapping(row)
        }
        discarded_keys = {
            (row["schema_id"], row["source_field"])
            for row in platform_rows
            if row["decision"] == "discarded"
        }
        unmapped_keys = {
            (row["schema_id"], row["source_field"])
            for row in platform_rows
            if row["decision"] == "unmapped"
        }
        unresolved_keys = {
            (row["schema_id"], row["source_field"])
            for row in platform_rows
            if row["decision"] == "unresolved"
        }

        rows.append(
            {
                "platform": platform,
                "datasets_total": total_datasets,
                "datasets_core_representable": core_ok,
                "datasets_fully_representable": full_ok,
                "datasets_with_core_gaps": total_datasets - core_ok,
                "datasets_with_any_gaps": total_datasets - full_ok,
                "core_utilization_percent": pct(core_ok, total_datasets),
                "full_utilization_percent": pct(full_ok, total_datasets),
                "physical_schema_fields": len(physical_keys),
                "mapped_or_derived_schema_fields": len(positive_keys),
                "field_mapping_percent": pct(len(positive_keys), len(physical_keys)),
                "discarded_schema_fields": len(discarded_keys),
                "unmapped_schema_fields": len(unmapped_keys),
                "unresolved_schema_fields": len(unresolved_keys),
            }
        )

    return rows


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_mapping_against_report(
    report: dict[str, Any],
    mapping: list[dict[str, str]],
) -> None:
    platforms_by_schema = schema_platforms(report)

    expected: set[tuple[str, str, str]] = set()
    for schema in report.get("schemas", []):
        schema_id = str(schema["schema_id"])
        platforms = platforms_by_schema.get(schema_id) or {""}
        for platform in platforms:
            for field in schema.get("headers", []) or []:
                expected.add((schema_id, platform, str(field)))

    observed = {
        (row["schema_id"], row["platform"], row["source_field"])
        for row in mapping
        if not row["source_field"].startswith("__")
    }

    if expected != observed:
        missing = sorted(expected - observed)[:10]
        extra = sorted(observed - expected)[:10]
        raise RuntimeError(
            "O mapping não cobre exatamente schema+platform+source_field. "
            f"missing={missing} extra={extra}"
        )


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------


def analyze(args: argparse.Namespace) -> None:
    report = json.loads(args.report.read_text(encoding="utf-8"))
    tables = parse_dbml(args.dbml)
    targets = dbml_target_set(tables)
    semantic_map = load_semantic_map(args.semantic_map)
    config = load_rules(args.rules)

    mapping = mapping_rows(
        report=report,
        semantic_map=semantic_map,
        config=config,
        dbml_targets=targets,
    )
    validate_mapping_against_report(report, mapping)

    targets_dataset = dataset_targets(report, mapping, config)
    gaps, gap_counts = evaluate_constraints(report, targets_dataset, config)

    field_rows = field_coverage(report, tables, targets_dataset, config)
    platform_rows = platform_coverage(report, tables, targets_dataset)
    dataset_rows = dataset_coverage_rows(report, targets_dataset, gap_counts)
    utilization_rows = platform_utilization(report, mapping, gap_counts)

    output_dir: Path = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    write_csv(
        output_dir / "model_v1_mapping.csv",
        mapping,
        MAPPING_COLUMNS,
    )
    write_csv(
        output_dir / "model_v1_field_coverage.csv",
        field_rows,
        [
            "canonical_entity",
            "canonical_field",
            "requirement",
            "datasets_matching",
            "datasets_total",
            "coverage_percent",
            "classification",
        ],
    )
    write_csv(
        output_dir / "model_v1_platform_coverage.csv",
        platform_rows,
        [
            "canonical_entity",
            "canonical_field",
            "platform",
            "datasets_matching",
            "datasets_total",
            "coverage_percent",
            "classification",
        ],
    )
    write_csv(
        output_dir / "model_v1_dataset_gaps.csv",
        gaps,
        [
            "dataset_id",
            "dataset_name",
            "platform",
            "content_kind",
            "schema_ids",
            "constraint_id",
            "gap_scope",
            "missing",
        ],
    )
    write_csv(
        output_dir / "model_v1_dataset_coverage.csv",
        dataset_rows,
        [
            "dataset_id",
            "dataset_name",
            "platform",
            "content_kind",
            "schema_ids",
            "canonical_targets_available",
            "core_gap_count",
            "optional_gap_count",
            "total_gap_count",
            "core_representable",
            "fully_representable",
            "requires_record_level_validation",
        ],
    )
    write_csv(
        output_dir / "model_v1_platform_utilization.csv",
        utilization_rows,
        [
            "platform",
            "datasets_total",
            "datasets_core_representable",
            "datasets_fully_representable",
            "datasets_with_core_gaps",
            "datasets_with_any_gaps",
            "core_utilization_percent",
            "full_utilization_percent",
            "physical_schema_fields",
            "mapped_or_derived_schema_fields",
            "field_mapping_percent",
            "discarded_schema_fields",
            "unmapped_schema_fields",
            "unresolved_schema_fields",
        ],
    )

    summary = {
        "datasets": len(logical_datasets(report)),
        "mapping_rows": len(mapping),
        "mapping_decisions": dict(sorted(Counter(row["decision"] for row in mapping).items())),
        "gaps_total": len(gaps),
        "core_gaps": sum(1 for row in gaps if row["gap_scope"] == "core"),
        "optional_gaps": sum(1 for row in gaps if row["gap_scope"] == "optional"),
        "platform_core_utilization": {
            row["platform"]: row["core_utilization_percent"] for row in utilization_rows
        },
        "platform_full_utilization": {
            row["platform"]: row["full_utilization_percent"] for row in utilization_rows
        },
        "outputs": [
            str(output_dir / "model_v1_mapping.csv"),
            str(output_dir / "model_v1_field_coverage.csv"),
            str(output_dir / "model_v1_platform_coverage.csv"),
            str(output_dir / "model_v1_dataset_gaps.csv"),
            str(output_dir / "model_v1_dataset_coverage.csv"),
            str(output_dir / "model_v1_platform_utilization.csv"),
        ],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Análise declarativa do modelo canônico v1.")
    sub = parser.add_subparsers(dest="command", required=True)

    boot = sub.add_parser(
        "bootstrap-semantic",
        help=(
            "Extrai schema+platform+source_field+semantic_concept do mapping "
            "antigo para criar uma entrada semântica independente."
        ),
    )
    boot.add_argument("--mapping", type=Path, required=True)
    boot.add_argument("--output", type=Path, required=True)

    ana = sub.add_parser(
        "analyze",
        help="Gera mapping, coberturas, gaps e aproveitamento por plataforma.",
    )
    ana.add_argument("--report", type=Path, required=True)
    ana.add_argument("--dbml", type=Path, required=True)
    ana.add_argument("--semantic-map", type=Path, required=True)
    ana.add_argument("--rules", type=Path, required=True)
    ana.add_argument("--output-dir", type=Path, required=True)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "bootstrap-semantic":
        bootstrap_semantic(args.mapping, args.output)
        print(args.output)
        return

    if args.command == "analyze":
        analyze(args)
        return


if __name__ == "__main__":
    main()
