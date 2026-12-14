# Dataset Schema Profiler

[English](README.md) · **Português (Brasil)**

O Dataset Schema Profiler transforma exportações históricas de redes sociais em uma representação comum de publicações, comentários, autores, contextos de publicação, engajamento, metadados de mídia e relações entre conteúdos. Abrange Facebook, Instagram, Telegram, TikTok, Twitter/X e YouTube.

**Comece pelos [oito registros sintéticos](examples/README.pt-BR.md)** para observar como o harmonizador trata registros importáveis, casos de quarentena e identificadores imprecisos. Para investigar um campo, filtre a [matriz de mapeamento](analysis/canonical/model_v1_mapping.csv) por plataforma, esquema e campo de origem.

## Instalação e primeiros passos

Use Python 3.11 ou posterior e [uv](https://docs.astral.sh/uv/). Execute os comandos na raiz do projeto.

~~~sh
uv sync --locked
uv run --locked python scripts/demo.py
uv run --locked python -m pytest -q
~~~

A demonstração imprime em JSON sete registros importáveis e um em quarentena. Compare a saída com o [resultado esperado](examples/expected/results.json). Após a instalação das dependências, a demonstração funciona localmente, sem API, credenciais ou banco de dados.

## Contexto da pesquisa e resultados

Renan Campista desenvolveu essa abordagem para integrar uma parcela do acervo histórico do Laboratório de Internet e Ciência de Dados (LABIC). O estudo concentrou-se no texto e nos metadados associados. Documentou como os campos foram interpretados e quais informações o modelo comum permitiu preservar.

| Unidade | Quantidade |
|---|---:|
| Plataformas | 6 |
| Arquivos físicos | 274 |
| Conjuntos lógicos | 250 |
| Esquemas estruturais | 46 |
| Nomes de campos normalizados distintos | 372 |
| Combinações distintas de plataforma, esquema e campo | 1.192 |
| Resoluções semânticas documentadas | 1.193 |
| Decisões de mapeamento | 1.486 |
| Registros de origem processados | 64.656.100 |
| Registros importáveis | 64.078.195 |
| Registros em quarentena | 577.905 |

Um registro importável satisfaz os requisitos de ingestão. Vários registros podem descrever a mesma publicação. Em uma etapa posterior, o repositório armazenou 29.481.750 conteúdos. O [balanço da consolidação](analysis/consolidation_summary.json) contabiliza 34.596.440 ocorrências com identidade existente ou conflito e cinco falhas de persistência. O total armazenado não permite determinar o número exato de publicações distintas.

## Metodologia e guia do repositório

| Etapa da pesquisa | Onde consultar |
|---|---|
| Caracterizar estruturas e agrupar arquivos relacionados | [Catálogo estrutural](reports/schema/schema_report_v0.2.3.json) e [perfilador](src/schema_report.py) |
| Priorizar a revisão e interpretar nomes ambíguos | [Metodologia](docs/methodology.pt-BR.md), [inventário de campos](analysis/semantic/semantic_field_inventory.csv) e [resoluções semânticas](analysis/semantic/semantic_resolutions.csv) |
| Mapear campos para o modelo canônico | [Modelo DBML](docs/models/v1/dbdiagram.dbml), [regras declarativas](config/model_v1_analysis_rules.json) e [harmonizador](src/dataset_schema_profiler/harmonization/) |
| Examinar informações excluídas do modelo | [Decisões de mapeamento](docs/mapping_decisions.pt-BR.md) e [auditoria por campo](analysis/canonical/discarded_empirical_full_v1/discarded_fields_audit.csv) |
| Conferir os cálculos | [Guia de reprodução](docs/reproducibility.pt-BR.md), [testes](tests/) e [resumo histórico da harmonização](analysis/canonical/harmonization_v3/harmonization_summary.json) |

## Reprodutibilidade, acesso aos dados e limitações

O catálogo público e as decisões revisadas permitem regenerar os seis CSVs estruturais. Os exemplos sintéticos exercitam o código de transformação. A repetição integral da execução histórica depende do acervo privado. Esta edição exclui os registros históricos individuais, as notas de revisão com valores reais, o importador e a aplicação de produção.

O catálogo público usa identificadores substitutos para arquivos e conjuntos. Combinações raras de metadados estruturais ainda podem ser reconhecíveis. Guarde entradas privadas em `datasets/` e saídas locais em `work/`. Revise os relatórios gerados antes de compartilhá-los, pois podem conter caminhos e amostras de valores. Reserve a pasta `examples/` para dados sintéticos.

## Citação e licença

Ao citar o software, indique Renan Campista, *Dataset Schema Profiler* e a versão utilizada. Consulte os metadados em [CITATION.cff](CITATION.cff). A [licença MIT](LICENSE) aplica-se ao código. O acesso ao acervo e a autorização para redistribuí-lo são questões independentes.
