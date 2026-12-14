# Reproducing the analysis with the public edition

**English** · [Português (Brasil)](reproducibility.pt-BR.md) · [Project overview](../README.md)

Run the commands from the project root after completing `uv sync --locked`. Use a separate output directory for your own work. Git ignores `work/`.

## 1. Steps that run without the private collection

~~~sh
uv run --locked python src/generate_semantic_inventory.py reports/schema/schema_report_v0.2.3.json --output-dir work/inventory --csv-only
uv run --locked python src/canonical_concepts.py
uv run --locked python tools/analyze_model_v1.py analyze --report reports/schema/schema_report_v0.2.3.json --dbml docs/models/v1/dbdiagram.dbml --semantic-map analysis/semantic/semantic_resolutions.csv --rules config/model_v1_analysis_rules.json --output-dir work/coverage
uv run --locked python -m pytest -q
~~~

The public edition includes a reduced, pseudonymized historical catalog. The identifiers `source_NNN` and `dataset_NNN` are local to this edition. The catalog preserves platform directories, extensions and structural relationships. No reverse lookup table is included. The curation configuration describes 28 historical overrides using pseudonymized paths. The files they refer to are private.

The reproduction test checks the contents and number of occurrences of each row in six structural CSVs, including the 1,486 mapping decisions. Row order does not matter. The program starts from the reviewed resolutions. The human review itself cannot be regenerated.

The current generator reproduces all 372 names in the sanitized historical inventory. Its suggestions for `videos_duration` and `user_default_image` differ from the archived suggestions. The final matrix relies on contextual resolutions and remains unchanged. The glossary at `work/canonical_concepts.csv` summarizes the final resolutions with descriptions where available. Its public generator runs without the private review notebooks.

## 2. End-to-end run with synthetic data

~~~sh
uv run --locked python src/schema_report.py examples/datasets --curation-overrides examples/curation_overrides.json --output work/demo-report.json
uv run --locked python tools/dry_run_harmonization.py --report work/demo-report.json --datasets-root examples/datasets --curation-overrides examples/curation_overrides.json --workers 1 --output-dir work/demo
uv run --locked python scripts/demo.py
~~~

Expect eight inputs, seven importable records, one quarantined record and zero errors. See `work/demo/harmonization_summary.json` for the summary. The per-record demo uses the bundled minimal catalog. For your own data, generate a new report, choose a fresh output directory and check that the schema, platform, field meanings and rules agree. New schemas require review.

## 3. Historical evidence

- `analysis/canonical/requirements/` and `analysis/canonical/empirical_final/` document earlier assessments with different mapping versions. Initial counts of records lacking an origin differ from final quarantine totals.
- `analysis/canonical/harmonization_v3/` contains the final assessment. Tests verify the two hashes in the summary. The distribution preserves the line endings of the two corresponding files.
- `analysis/canonical/discarded_empirical_full_v1/` contains aggregate results from the discard audit. The script `scripts/audit_discarded_fields.py` checks the study matrix dimensions and requires access to the sources to repeat the measurements.
- The consolidation summary accounts for records after harmonization. Import execution, databases, production code and retrieval experiments are outside this edition.

Historical figures come from existing reports. Synthetic examples exercise the code without reproducing the run on 64,656,100 records. The distribution excludes historical post texts, individual failure values, original filenames, credentials, execution histories and real record coordinates. Structural and aggregate metadata may distinguish rare datasets. Pseudonymization cannot guarantee anonymity when combined with external information.

## 4. Curation and local files

`tools/dataset_validator.py` takes a CSV path. `tools/curate_twitter_repeated_headers.py` requires explicit dataset selection with `--dataset-id`. The script `tools/curate_twitter_quality_issues.py` implements two corrections specific to historical formats. Inspect these utilities and work on private copies before using them. The demo does not run them. Review inputs and locally generated reports before sharing.

To check the distributed files, run `uv run --locked python scripts/verify_release.py`. The manifest excludes itself and provides no digital signature.
