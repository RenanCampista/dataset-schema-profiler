#!/usr/bin/env python3
"""Gera o gráfico da cobertura estrutural (TCC, Seção 5.2).

Local sugerido: dataset-schema-profiler/scripts/gerar_grafico_cobertura_estrutural.py

Execução a partir da raiz do projeto:
    uv run --with matplotlib python scripts/gerar_grafico_cobertura_estrutural.py

Entrada padrão:
    analysis/canonical/model_v1_platform_utilization.csv
Saídas padrão:
    figuras/fig-campos-por-plataforma.{png,svg,pdf}

Os caminhos relativos são resolvidos a partir da raiz do projeto,
independentemente do diretório atual de execução.
"""

import argparse
import csv
from pathlib import Path

import matplotlib.pyplot as plt

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = Path("analysis/canonical/model_v1_platform_utilization.csv")
DEFAULT_OUTPUT_DIR = Path("figuras")


def resolve_from_project(path: Path) -> Path:
    return path if path.is_absolute() else PROJECT_ROOT / path


def read_rows(csv_path: Path) -> list[dict[str, str]]:
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"Relatório não encontrado: {csv_path}\n"
            "Gere os relatórios do profiler antes de executar o gráfico, "
            "ou use --input para informar o CSV correto."
        )
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {
            "platform",
            "mapped_or_derived_schema_fields",
            "discarded_schema_fields",
        }
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Colunas ausentes em {csv_path}: {', '.join(sorted(missing))}")
        rows = list(reader)
    if not rows:
        raise ValueError(f"O relatório CSV está vazio: {csv_path}")
    return rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, default=DEFAULT_INPUT,
        help=f"CSV de utilização por plataforma (padrão: {DEFAULT_INPUT})",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
        help=f"Pasta de saída (padrão: {DEFAULT_OUTPUT_DIR})",
    )
    args = parser.parse_args()

    csv_path = resolve_from_project(args.input)
    output_dir = resolve_from_project(args.output_dir)
    rows = read_rows(csv_path)

    platforms = [row["platform"].capitalize() for row in rows]
    represented = [int(row["mapped_or_derived_schema_fields"]) for row in rows]
    discarded = [int(row["discarded_schema_fields"]) for row in rows]
    totals = [mapped + dropped for mapped, dropped in zip(represented, discarded, strict=True)]

    fig, ax = plt.subplots(figsize=(9, 4.7))
    y = list(range(len(platforms)))
    ax.barh(y, represented, label="Mapeados ou derivados")
    ax.barh(y, discarded, left=represented, label="Descartados")
    ax.set_yticks(y, labels=platforms)
    ax.invert_yaxis()
    ax.set_xlabel("Ocorrências de campos físicos nos esquemas por plataforma")
    ax.set_xlim(0, max(totals) * 1.17)
    ax.spines[["top", "right"]].set_visible(False)
    ax.legend(loc="lower right", frameon=False)
    for i, total in enumerate(totals):
        ax.text(total + 3, i, str(total), va="center", fontsize=9)

    fig.tight_layout()
    output_dir.mkdir(parents=True, exist_ok=True)
    for ext in ("png", "svg", "pdf"):
        dest = output_dir / f"fig-campos-por-plataforma.{ext}"
        fig.savefig(dest, dpi=220, bbox_inches="tight")
        print(f"Gerado: {dest}")
    plt.close(fig)


if __name__ == "__main__":
    main()
