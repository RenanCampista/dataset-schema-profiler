"""Resolução central de caminhos curados sem mudar a identidade da fonte."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ORIGINAL_KEYS = {
    "original",
    "source",
    "source_path",
    "original_path",
    "raw_path",
    "identity_path",
    "path",
}
CURATED_KEYS = {
    "curated",
    "curated_path",
    "replacement",
    "replacement_path",
    "selected",
    "selected_path",
    "analysis_path",
    "effective_path",
}


def looks_like_data_path(value: str) -> bool:
    lower = value.lower()
    return (
        "/" in value
        or "\\" in value
        or lower.endswith((".csv", ".tsv", ".txt", ".xlsx", ".xls", ".json", ".jsonl", ".ndjson"))
    )


def collect_override_pairs(node: Any, output: dict[str, str]) -> None:
    if isinstance(node, dict):
        lower = {str(k).lower(): v for k, v in node.items()}

        original = next(
            (lower[k] for k in ORIGINAL_KEYS if k in lower and isinstance(lower[k], str)),
            None,
        )
        curated = next(
            (lower[k] for k in CURATED_KEYS if k in lower and isinstance(lower[k], str)),
            None,
        )
        if original and curated:
            output[Path(original).as_posix()] = Path(curated).as_posix()

        # Forma simples {"arquivo/original.csv": "curated/arquivo.csv"}
        for key, value in node.items():
            if (
                isinstance(key, str)
                and isinstance(value, str)
                and looks_like_data_path(key)
                and looks_like_data_path(value)
            ):
                output[Path(key).as_posix()] = Path(value).as_posix()

        for value in node.values():
            collect_override_pairs(value, output)

    elif isinstance(node, list):
        for value in node:
            collect_override_pairs(value, output)


def load_path_overrides(path: Path | None) -> dict[str, str]:
    if path is None or not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Falha ao ler curation overrides {path}: {exc}") from exc

    result: dict[str, str] = {}
    collect_override_pairs(payload, result)
    return result


def resolve_existing_path(
    relative: str,
    datasets_root: Path,
    repo_root: Path,
) -> Path | None:
    raw = Path(relative)
    candidates: list[Path] = []

    if raw.is_absolute():
        candidates.append(raw)
    else:
        candidates.append(datasets_root / raw)
        candidates.append(repo_root / raw)

        parts = raw.parts
        if parts and parts[0].lower() == datasets_root.name.lower():
            stripped = Path(*parts[1:])
            candidates.append(datasets_root / stripped)

    for candidate in candidates:
        if candidate.exists():
            return candidate.resolve()
    return None


def resolve_source_path(
    source_path: str,
    datasets_root: Path,
    repo_root: Path,
    overrides: dict[str, str],
) -> tuple[Path | None, str]:
    normalized = Path(source_path).as_posix()
    override = overrides.get(normalized)

    if override is None:
        # Tenta também casar removendo um prefixo "datasets/".
        prefix = datasets_root.name.rstrip("/") + "/"
        if normalized.lower().startswith(prefix.lower()):
            override = overrides.get(normalized[len(prefix) :])

    effective = override or normalized
    resolved = resolve_existing_path(effective, datasets_root, repo_root)
    return resolved, effective
