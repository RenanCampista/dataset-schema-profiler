"""Rotinas específicas para dois formatos legados. Use cópias locais dos CSVs."""

import argparse
import csv
import json
from pathlib import Path


def curate_a(source: Path) -> None:
    output_dir = source.parent / "curated"
    output_dir.mkdir(parents=True, exist_ok=True)

    curated_path = output_dir / f"{source.stem}_curated.csv"
    report_path = output_dir / f"{source.stem}_curation.json"
    rejected_path = output_dir / f"{source.stem}_rejected.jsonl"

    total = 0
    accepted = 0
    rejected = 0

    second_column_non_empty = 0
    first_column_non_numeric = 0
    last_column_not_url = 0

    with source.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as input_file:
        reader = csv.reader(
            input_file,
            delimiter=",",
            quotechar='"',
        )

        original_header = next(reader)

        if len(original_header) != 21:
            raise RuntimeError(
                f"Esperava 21 colunas no header original, mas encontrei {len(original_header)}."
            )

        # Mantemos toda a informação existente.
        #
        # Coluna 0:
        #   índice sequencial gerado pelo exportador.
        #
        # Coluna 1:
        #   coluna anônima aparentemente vazia.
        #
        # Coluna 21:
        #   existe nos registros, mas não existe no header;
        #   os exemplos mostram URL do perfil do autor.
        corrected_header = original_header.copy()

        corrected_header[0] = "export_row_number"
        corrected_header[1] = "unused_export_column"
        corrected_header.append("author_profile_url")

        with (
            curated_path.open(
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as curated_file,
            rejected_path.open(
                "w",
                encoding="utf-8",
            ) as rejected_file,
        ):
            writer = csv.writer(
                curated_file,
                delimiter=",",
                quotechar='"',
                quoting=csv.QUOTE_MINIMAL,
            )

            writer.writerow(corrected_header)

            for logical_record, row in enumerate(reader, start=1):
                total += 1

                # A estrutura observada deve possuir 22 colunas.
                if len(row) != 22:
                    rejected += 1

                    rejected_file.write(
                        json.dumps(
                            {
                                "logical_record": logical_record,
                                "reason": (f"expected_22_found_{len(row)}"),
                                "row": row,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )

                    continue

                # Verificações auxiliares de qualidade.
                if not row[0].strip().isdigit():
                    first_column_non_numeric += 1

                if row[1].strip():
                    second_column_non_empty += 1

                last_value = row[21].strip()

                if last_value and not last_value.startswith(
                    (
                        "https://twitter.com/",
                        "https://www.twitter.com/",
                        "https://x.com/",
                        "https://www.x.com/",
                    )
                ):
                    last_column_not_url += 1

                writer.writerow(row)
                accepted += 1

    report = {
        "source_file": str(source),
        "curated_file": str(curated_path),
        "original_header_columns": len(original_header),
        "curated_header_columns": len(corrected_header),
        "records": {
            "total": total,
            "accepted": accepted,
            "rejected": rejected,
        },
        "quality_checks": {
            "first_column_non_numeric": first_column_non_numeric,
            "second_column_non_empty": second_column_non_empty,
            "last_column_not_profile_url": last_column_not_url,
        },
        "curation_actions": [
            "renamed anonymous column 0 to export_row_number",
            "renamed anonymous column 1 to unused_export_column",
            "added missing header author_profile_url for column 21",
            "preserved multiline Tweet Text values using standard CSV parsing",
            "preserved all structurally valid records",
        ],
        "source_modified": False,
    }

    with report_path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            report,
            file,
            ensure_ascii=False,
            indent=2,
        )

    print("\n=== Formato A ===")
    print(f"Registros: {total}")
    print(f"Aceitos: {accepted}")
    print(f"Rejeitados: {rejected}")
    print(f"Coluna anônima 1 preenchida: {second_column_non_empty}")
    print(f"Última coluna incompatível com URL de perfil: {last_column_not_url}")
    print(f"Curated: {curated_path}")
    print(f"Relatório: {report_path}")


# ---------------------------------------------------------------------
# 2. Formato B
# ---------------------------------------------------------------------


def curate_b(source: Path) -> None:
    output_dir = source.parent / "curated"
    output_dir.mkdir(parents=True, exist_ok=True)

    curated_path = output_dir / f"{source.stem}_curated.csv"
    report_path = output_dir / f"{source.stem}_curation.json"
    rejected_path = output_dir / f"{source.stem}_rejected.jsonl"

    total = 0
    accepted = 0

    exact_repeated_headers = 0
    partial_repeated_headers = 0
    incompatible = 0

    repeated_header_lines = []

    with source.open(
        "r",
        encoding="utf-8-sig",
        newline="",
    ) as input_file:
        reader = csv.reader(
            input_file,
            delimiter="|",
            quotechar='"',
        )

        header = next(reader)
        expected_columns = len(header)

        with (
            curated_path.open(
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as curated_file,
            rejected_path.open(
                "w",
                encoding="utf-8",
            ) as rejected_file,
        ):
            writer = csv.writer(
                curated_file,
                delimiter="|",
                quotechar='"',
                quoting=csv.QUOTE_MINIMAL,
            )

            # Apenas um header no arquivo final.
            writer.writerow(header)

            for logical_line, row in enumerate(reader, start=2):
                total += 1

                # Header completo repetido.
                if row == header:
                    exact_repeated_headers += 1
                    repeated_header_lines.append(logical_line)
                    continue

                # Segurança adicional:
                # header aparentemente repetido, mas não idêntico.
                #
                # Não incluímos silenciosamente no curated.
                if len(row) >= 5 and row[:5] == header[:5]:
                    partial_repeated_headers += 1
                    repeated_header_lines.append(logical_line)

                    rejected_file.write(
                        json.dumps(
                            {
                                "logical_line": logical_line,
                                "reason": "probable_repeated_header",
                                "row": row,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )

                    continue

                if len(row) != expected_columns:
                    incompatible += 1

                    rejected_file.write(
                        json.dumps(
                            {
                                "logical_line": logical_line,
                                "reason": (f"expected_{expected_columns}_found_{len(row)}"),
                                "row": row,
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )

                    continue

                writer.writerow(row)
                accepted += 1

    report = {
        "source_file": str(source),
        "curated_file": str(curated_path),
        "delimiter": "|",
        "expected_columns": expected_columns,
        "records_after_original_header": total,
        "accepted_records": accepted,
        "removed_exact_repeated_headers": (exact_repeated_headers),
        "removed_probable_repeated_headers": (partial_repeated_headers),
        "incompatible_records": incompatible,
        "repeated_header_lines": repeated_header_lines,
        "curation_actions": [
            "preserved original pipe delimiter",
            "preserved first header",
            "removed repeated headers found among data records",
            "preserved all structurally valid data records",
        ],
        "source_modified": False,
    }

    with report_path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            report,
            file,
            ensure_ascii=False,
            indent=2,
        )

    print("\n=== Formato B ===")
    print(f"Colunas: {expected_columns}")
    print(f"Registros analisados: {total}")
    print(f"Aceitos: {accepted}")
    print(f"Headers exatos removidos: {exact_repeated_headers}")
    print(f"Headers prováveis removidos: {partial_repeated_headers}")
    print(f"Registros incompatíveis: {incompatible}")
    print(f"Curated: {curated_path}")
    print(f"Relatório: {report_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", choices=["a", "b"])
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    handler = curate_a if args.layout == "a" else curate_b
    handler(args.source)


if __name__ == "__main__":
    main()
