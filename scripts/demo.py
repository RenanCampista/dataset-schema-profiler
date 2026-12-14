"""Exibe somente a representação dos exemplos sintéticos da distribuição."""

import json
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dataset_schema_profiler.harmonization.rules import RuleCatalog  # noqa: E402
from dataset_schema_profiler.harmonization.transformer import Harmonizer  # noqa: E402
from dataset_schema_profiler.sources.catalog import SourceCatalog  # noqa: E402
from dataset_schema_profiler.sources.readers import SourceReadStats  # noqa: E402


def demo():
    """Processa os seis arquivos sintéticos com o mesmo catálogo de regras do estudo."""
    sources = SourceCatalog(
        ROOT / "examples/report.json",
        ROOT / "examples/datasets",
        ROOT / "examples/curation_overrides.json",
        repo_root=ROOT / "examples",
    )
    harmonizer = Harmonizer(
        RuleCatalog(
            ROOT / "analysis/canonical/model_v1_mapping.csv",
            ROOT / "config/model_v1_analysis_rules.json",
        )
    )
    for spec in sorted(sources.sources(), key=lambda item: item.context.platform):
        for context, record in spec.records(SourceReadStats()):
            result = harmonizer.transform(record, context)
            yield {
                "platform": context.platform,
                "row": context.row_number,
                "status": result.status.value,
                "reasons": result.reasons,
                "issues": [issue.code for issue in result.issues],
                "canonical": asdict(result.canonical_record) if result.canonical_record else None,
            }


if __name__ == "__main__":
    print(json.dumps(list(demo()), ensure_ascii=False, indent=2, default=str))
