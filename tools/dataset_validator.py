import argparse
import csv
from pathlib import Path


def validate_csv(path: Path) -> None:
    with path.open(
        "r",
        encoding="utf-8-sig",
        newline="",
        errors="replace",
    ) as file:
        reader = csv.reader(file)

        header = next(reader)
        expected_columns = len(header)

        invalid_rows = []
        invalid_count = 0
        total_rows = 0

        for line_number, row in enumerate(reader, start=2):
            total_rows += 1

            if len(row) != expected_columns:
                invalid_count += 1

                if len(invalid_rows) < 20:
                    invalid_rows.append(
                        {
                            "line": line_number,
                            "expected": expected_columns,
                            "found": len(row),
                        }
                    )

        # print(f"Linhas analisadas: {total_rows}")
        # print(f"Linhas incompatíveis: {invalid_count}")

    print(f"Arquivo: {path}")
    print(f"Colunas esperadas: {expected_columns}")
    print(f"Linhas analisadas: {total_rows}")
    print(f"Linhas incompatíveis: {invalid_count}")

    for error in invalid_rows:
        print(error)

    with path.open(
        "r",
        encoding="utf-8-sig",
        newline="",
        errors="replace",
    ) as file:
        reader = csv.reader(
            file,
            delimiter=",",
            quotechar='"',
            strict=True,
        )

        _index = 0
        try:
            for _index, _row in enumerate(reader, start=1):
                pass
        except csv.Error as exc:
            print(f"Erro CSV próximo ao registro {_index}: {exc}")
            print(f"Linha física aproximada: {reader.line_num}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Verifica a largura dos registros CSV.")
    parser.add_argument("source", type=Path)
    validate_csv(parser.parse_args().source)
