# From source files to the canonical model

**English** · [Português (Brasil)](methodology.pt-BR.md) · [Project overview](../README.md)

## Units of analysis

A physical source is one file. A logical dataset can span several files, such as parts of a single export. A schema identifies a set of normalized fields. The public catalog preserves the relationship between files and datasets. The substitute names do not encode dates or collection order.

[schema_report.py](../src/schema_report.py) profiles file structures. The 46 schemas contain 1,179 schema–field pairs. Instagram and TikTok share the 13 fields of `schema_f3b9392b8d98`. Counting them separately for each platform yields 1,192 platform–schema–field combinations. In Facebook schema `schema_2b555e7b6c82`, the field `url` has two resolutions, `author.profile_url` and `content.url`. This accounts for the 1,193 data rows in the resolutions table.

## Heuristics and manual review

The [inventory generator](../src/generate_semantic_inventory.py) applies rules to normalized names, patterns and qualifiers. Each match suggests a family and a concept, with a rationale and a qualitative confidence level. The procedure computes neither probabilities nor distances between names.

Ambiguous generic names, unclassified fields and low-confidence suggestions receive high review priority. Among the remaining suggestions, medium confidence leads to medium priority and high confidence to low priority. When grouping fields by name, the program takes the lowest observed confidence and raises the priority if several concepts are plausible.

| Name | Suggested concept | Confidence | Review priority |
|---|---|---|---|
| `like_count`, `countlike`, `likes_count_fb`, `likes_number` | Likes on the post | High | Low |
| `likes_at_posting` | Account metric at publication time | Medium | Medium |
| `description` | Content or account description, depending on context | Low | High |

Manual review checked the suggestions against the platform, schema, related fields and sample values. The resolutions table records the resulting interpretations, which may differ from the initial suggestions. Review notes containing real values remain private.

## Applying the decisions

The analyzer combines the resolutions, catalog, DBML model and rules. The harmonizer uses the resulting matrix to select fields, transform values, resolve competing candidates and check record requirements. It creates optional entities when the data support them. A record without a usable publication date or a representable origin may enter quarantine. An invalid optional identifier can trigger a warning while leaving the record importable.

The model includes media metadata. The pipeline does not extract content from images, video or audio. Before applying rules to a new source, check both its schema and field meanings. Matching headers alone cannot establish semantic equivalence.
