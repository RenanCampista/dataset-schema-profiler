# Demonstração sintética

[English](README.md) · **Português (Brasil)** · [Visão geral do projeto](../README.pt-BR.md)

Os CSVs foram criados para esta edição com cabeçalhos de seis esquemas do estudo. Nomes, endereços e identificadores são exemplos inventados sem associação pretendida a contas reais. O programa trata URLs como texto e não as acessa.

| Plataforma | Comportamento observável em `uv run --locked python scripts/demo.py` |
|---|---|
| Facebook | O identificador da página alimenta a autoria e o do post vem da URL. A hora BRT mantém o deslocamento. |
| Instagram | O código da publicação é preservado. |
| Telegram | Uma mensagem tem origem válida e a outra fica em quarentena por ausência de origem. |
| TikTok | O exemplo transforma as curtidas e produz mídia de vídeo. |
| Twitter/X | O primeiro identificador conserva os zeros iniciais. O segundo perde a candidatura por notação científica. |
| YouTube | Título e descrição ocupam campos distintos. |

O arquivo `report.json` é um catálogo mínimo exclusivo desses exemplos. O resultado de referência está em `expected/results.json`. Veja o [roteiro completo](../docs/reproducibility.pt-BR.md) para gerar o catálogo novamente e processar os CSVs.
