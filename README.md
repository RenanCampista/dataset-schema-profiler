# Dataset Schema Profiler

**English** · [Português (Brasil)](README.pt-BR.md)

Dataset Schema Profiler maps historical social media exports to a common model for posts, comments, authors, publication contexts, engagement, media metadata and relationships. It covers Facebook, Instagram, Telegram, TikTok, Twitter/X and YouTube.

**Start with the [eight synthetic records](examples/README.md)** to see what the harmonizer accepts, what it sends to quarantine and how it handles an unreliable identifier. To examine a particular field, open the [mapping matrix](analysis/canonical/model_v1_mapping.csv) and filter by platform, schema and source field.

## Installation and quick start

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/). Run from the project root.

~~~sh
uv sync --locked
uv run --locked python scripts/demo.py
uv run --locked python -m pytest -q
~~~

The demo prints JSON for seven importable records and one quarantined record. Compare it with the [expected output](examples/expected/results.json). Once dependencies are installed, the demo runs locally without an API, credentials or a database.

## Research context and results

Renan Campista developed this approach to integrate a subset of the historical collections of the Laboratório de Internet e Ciência de Dados (LABIC). The study focused on text and associated metadata. It recorded how fields were interpreted and which information the common model could preserve.

| Unit | Count |
|---|---:|
| Platforms | 6 |
| Physical files | 274 |
| Logical datasets | 250 |
| Structural schemas | 46 |
| Distinct normalized field names | 372 |
| Distinct platform, schema and field combinations | 1,192 |
| Documented semantic resolutions | 1,193 |
| Mapping decisions | 1,486 |
| Source records processed | 64,656,100 |
| Importable records | 64,078,195 |
| Quarantined records | 577,905 |

An importable record meets the requirements for ingestion. Multiple records may describe the same post. In a subsequent, separate step, the repository stored 29,481,750 content items. The [consolidation summary](analysis/consolidation_summary.json) accounts for 34,596,440 occurrences with an existing identity or a conflict and five persistence failures. The stored count does not establish the number of unique posts.

## Methodology and repository guide

| Research step | Where to look |
|---|---|
| Profile file structures and group related exports | [Structural catalog](reports/schema/schema_report_v0.2.3.json) and [profiler](src/schema_report.py) |
| Assign review priorities and interpret ambiguous names | [Methodology](docs/methodology.md), [field inventory](analysis/semantic/semantic_field_inventory.csv) and [semantic resolutions](analysis/semantic/semantic_resolutions.csv) |
| Map fields to the canonical model | [DBML model](docs/models/v1/dbdiagram.dbml), [declarative rules](config/model_v1_analysis_rules.json) and [harmonizer](src/dataset_schema_profiler/harmonization/) |
| Examine information excluded from the model | [Mapping decisions](docs/mapping_decisions.md) and [field-level audit](analysis/canonical/discarded_empirical_full_v1/discarded_fields_audit.csv) |
| Check the calculations | [Reproduction guide](docs/reproducibility.md), [tests](tests/) and [historical harmonization summary](analysis/canonical/harmonization_v3/harmonization_summary.json) |

## Reproducibility, data access and limitations

The public catalog and reviewed decisions let you regenerate the six structural CSVs. The synthetic examples exercise the transformation code. Repeating the full historical run requires the private collection. This edition excludes individual historical records, review notes containing real values, the importer and the production application.

The public catalog uses substitute identifiers for files and datasets. Rare combinations of structural metadata may still be recognizable. Keep private inputs in `datasets/` and local outputs in `work/`. Review generated reports for source paths and sample values before sharing them. Reserve `examples/` for synthetic data.

## Citation and license

Cite Renan Campista, *Dataset Schema Profiler*, and the version you used. [CITATION.cff](CITATION.cff) contains the software citation metadata. The [MIT license](LICENSE) applies to the code. Access to the underlying collection and permission to redistribute it are separate matters.
