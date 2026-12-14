# Synthetic demonstration

**English** · [Português (Brasil)](README.pt-BR.md) · [Project overview](../README.md)

These CSV files use headers from six schemas in the study. Names, addresses and identifiers are fictional and have no intended connection to real accounts. The program treats URLs as text and never visits them.

| Platform | What to look for when running `uv run --locked python scripts/demo.py` |
|---|---|
| Facebook | The page ID identifies the author. The post ID comes from the URL. The BRT timestamp retains its offset. |
| Instagram | The post shortcode is preserved. |
| Telegram | One message has a valid origin. The other enters quarantine because its origin is missing. |
| TikTok | The harmonizer converts the like count and creates a video media entry. |
| Twitter/X | The first ID retains its leading zeros. The second is excluded because it appears in scientific notation. |
| YouTube | Title and description occupy separate fields. |

`report.json` is a minimal catalog for these examples only. The reference output is in `expected/results.json`. Follow the [reproduction guide](../docs/reproducibility.md) to regenerate the catalog and process the CSV files.
