# Do arquivo à representação canônica

[English](methodology.md) · **Português (Brasil)** · [Visão geral do projeto](../README.pt-BR.md)

## Unidades de análise

Uma fonte física é um arquivo. Um conjunto lógico pode reunir vários arquivos, como as partes de uma exportação. Um esquema identifica um conjunto de campos normalizados. A associação dos arquivos aos conjuntos foi conservada no catálogo público. Os nomes substitutos não devem ser interpretados como datas ou ordem de coleta.

O perfilamento em [schema_report.py](../src/schema_report.py) descreve a estrutura dos arquivos. Os 46 esquemas somam 1.179 pares de esquema e campo. O esquema `schema_f3b9392b8d98` tem 13 campos e ocorre no Instagram e no TikTok. Contá-lo separadamente para cada plataforma produz 1.192 combinações de plataforma, esquema e campo. Para `url` em `schema_2b555e7b6c82` do Facebook há duas resoluções, `author.profile_url` e `content.url`. Por isso a tabela inclui 1.193 linhas de dados.

## Heurística e revisão manual

O [gerador do inventário](../src/generate_semantic_inventory.py) usa regras sobre nomes normalizados, padrões e qualificadores. Uma regra sugere família, conceito, justificativa e confiança. A confiança é uma classificação qualitativa. Não há cálculo de probabilidade ou de distância entre nomes.

Na análise contextual, nomes genéricos ambíguos, campos sem classificação e sugestões de baixa confiança recebem prioridade alta. As demais sugestões de confiança média recebem prioridade média e as de confiança alta, prioridade baixa. Na consolidação por nome, o programa considera a menor confiança observada e eleva a prioridade quando há múltiplos conceitos candidatos.

| Nome | Conceito sugerido no inventário | Confiança | Prioridade |
|---|---|---|---|
| `like_count`, `countlike`, `likes_count_fb`, `likes_number` | Curtidas da publicação | Alta | Baixa |
| `likes_at_posting` | Métrica da conta no momento da publicação | Média | Média |
| `description` | Descrição de conteúdo ou de conta, conforme o contexto | Baixa | Alta |

A revisão manual confrontou sugestões com a plataforma, o esquema, os campos relacionados e amostras dos valores. A tabela de resoluções registra o resultado dessa etapa. As notas de revisão com valores reais ficaram privadas. A classificação inicial pode diferir da decisão final.

## Aplicação

O analisador combina as resoluções, o catálogo, o DBML e as regras. O harmonizador usa a matriz resultante para selecionar atributos, transformar valores, resolver candidaturas e verificar os requisitos do registro. As entidades opcionais dependem da evidência disponível. Uma ocorrência sem data utilizável ou sem uma origem representável pode ser colocada em quarentena. Uma falha em um identificador opcional pode gerar um aviso sem impedir a representação do conteúdo.

O modelo inclui metadados de mídia. O processamento não extrai o conteúdo de imagens, vídeos ou áudios. Para uma nova fonte, confira o esquema e o significado dos campos antes de aplicar uma regra. Um cabeçalho compatível não garante equivalência semântica.
