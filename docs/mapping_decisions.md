# Reading the mapping decisions

**English** · [Português (Brasil)](mapping_decisions.pt-BR.md) · [Project overview](../README.md)

Filter the [matrix](../analysis/canonical/model_v1_mapping.csv) by `platform`, `schema_id` and `source_field`. Inspect `semantic_concept`, the target entity and field, `transformation`, `decision` and `rule_id`. The matrix contains 594 mappings, 330 derivations and 562 discard decisions. A decision may use contextual metadata or share a source field with another decision.

| Source | Field | Treatment in the study |
|---|---|---|
| TikTok | `like_count` | Converted to a count in `Engagement.likes_count` |
| Instagram | `likes_number` | Represents the same post-level metric |
| Facebook | `likes_at_posting` | Account metric excluded from the post's like count |
| Facebook | `description` | Discarded in the schemas examined. A separate field holds the post message |
| YouTube | `description` | Stored as `Content.text` |
| Twitter/X | `latitude` | Discarded because the model has no target for geographic coordinates |

The audit checked whether each discarded field contained values. Of the 562 decisions, 454 involved populated fields without an identified counterpart, 43 involved populated fields with a possible alternative representation and 65 had no observed values. Technical review traced the last group to 64 located fields and one key mismatch. A possible alternative representation does not establish that all values survived.

## Limitations of the historical study

- External identifiers are optional. The harmonizer avoids reconstructing missing digits from scientific notation when precision has been lost.
- For Telegram, the evaluated version used the local message ID alone. Messages in different channels or supergroups may share that ID. The model cannot infer authorship from `channel_id` alone.
- For some dates without a recoverable time zone, the evaluated version used UTC by convention. The [temporal assessment](../analysis/canonical/requirements/canonical_requirements_summary.json) distinguishes that convention from verified UTC.
- Consolidation retained the first successfully stored occurrence of each recognized identity. Changes between collections may have been lost. The persistence code is outside this distribution.
