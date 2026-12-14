"""Confere os arquivos da distribuição pública contra o manifesto local."""

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    entries = (ROOT / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    errors = []
    for entry in entries:
        expected, name = entry.split("  ", 1)
        path = (ROOT / name).resolve()
        if not path.is_relative_to(ROOT) or not path.is_file():
            errors.append(name)
        elif hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            errors.append(name)
    if errors:
        raise SystemExit("Arquivos ausentes ou modificados: " + ", ".join(errors))
    print(f"Integridade verificada para {len(entries)} arquivos.")


if __name__ == "__main__":
    main()
