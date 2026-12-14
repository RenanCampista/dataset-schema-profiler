# Como interpretar as decisões de mapeamento

[English](mapping_decisions.md) · **Português (Brasil)** · [Visão geral do projeto](../README.pt-BR.md)

Filtre [a matriz](../analysis/canonical/model_v1_mapping.csv) por `platform`, `schema_id` e `source_field`. Consulte `semantic_concept`, a entidade e o campo de destino, `transformation`, `decision` e `rule_id`. A matriz contém 594 mapeamentos, 330 derivações e 562 descartes. Uma decisão pode usar metadados contextuais ou compartilhar o campo de origem com outra decisão.

| Fonte | Campo | Tratamento observado |
|---|---|---|
| TikTok | `like_count` | Conversão da contagem para `Engagement.likes_count` |
| Instagram | `likes_number` | Mesma métrica de curtidas da publicação |
| Facebook | `likes_at_posting` | Métrica da conta fora do escopo da contagem de curtidas do conteúdo |
| Facebook | `description` | Descarte nos esquemas examinados. A mensagem da publicação tem campo próprio |
| YouTube | `description` | Representação textual em `Content.text` |
| Twitter/X | `latitude` | Descarte porque o modelo avaliado não possui destino para coordenadas geográficas |

A auditoria examinou o preenchimento de cada campo descartado. Das 562 decisões, 454 tinham valores e nenhuma correspondência identificada, 43 tinham valores e uma hipótese de representação alternativa e 65 não tiveram preenchimento observado. A revisão técnica separou estas últimas em 64 campos localizados e um desencontro de chave. Uma hipótese de representação alternativa não comprova a preservação de todos os valores.

## Limites históricos

- A identidade externa é opcional. Um identificador científico com precisão perdida não é expandido para inventar dígitos.
- No Telegram, a versão avaliada empregou o identificador local da mensagem. A composição com o canal ou supergrupo permanece uma limitação. Apenas o campo `channel_id` não basta para inferir autoria neste modelo.
- Para parte das datas sem fuso recuperável, a versão avaliada adotou UTC como convenção operacional. O [diagnóstico temporal](../analysis/canonical/requirements/canonical_requirements_summary.json) distingue esse caso de UTC comprovado.
- A consolidação histórica preservou a primeira ocorrência gravada com sucesso de cada identidade reconhecida. Variações entre coletas podem ter sido perdidas. A lógica de persistência fica fora desta distribuição.
