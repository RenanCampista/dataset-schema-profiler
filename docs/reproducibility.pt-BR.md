# Reprodução e limites da edição pública

[English](reproducibility.md) · **Português (Brasil)** · [Visão geral do projeto](../README.pt-BR.md)

Execute os comandos na raiz, com `uv sync --locked` já concluído. Use uma pasta de saída separada para trabalhos próprios. A pasta `work/` é ignorada pelo Git.

## 1. O que pode ser reproduzido sem o acervo

~~~sh
uv run --locked python src/generate_semantic_inventory.py reports/schema/schema_report_v0.2.3.json --output-dir work/inventory --csv-only
uv run --locked python src/canonical_concepts.py
uv run --locked python tools/analyze_model_v1.py analyze --report reports/schema/schema_report_v0.2.3.json --dbml docs/models/v1/dbdiagram.dbml --semantic-map analysis/semantic/semantic_resolutions.csv --rules config/model_v1_analysis_rules.json --output-dir work/coverage
uv run --locked python -m pytest -q
~~~

O catálogo histórico foi reduzido e pseudonimizado. As referências `source_NNN` e `dataset_NNN` são locais a esta edição. A pasta de plataforma, a extensão e os vínculos estruturais foram preservados. Não há tabela de reversão. A configuração de curadoria descreve as 28 substituições históricas em caminhos pseudonimizados. Os arquivos apontados por ela não estão disponíveis aqui.

O teste de reprodução compara, sem depender da ordem das linhas, o conteúdo e a multiplicidade das linhas dos seis CSVs estruturais, incluindo a matriz de 1.486 decisões. A reconstrução parte das resoluções revisadas. A revisão humana não é repetida pelo programa.

O inventário histórico sanitizado contém 372 nomes. O gerador atual reproduz esses nomes, mas as sugestões para `videos_duration` e `user_default_image` diferem do inventário arquivado. Isso não altera a matriz final, que usa as resoluções contextualizadas. O glossário em `work/canonical_concepts.csv` é uma visão das resoluções finais, com descrições quando disponíveis. O código público de geração do glossário dispensa os antigos cadernos privados de revisão.

## 2. Execução de ponta a ponta com dados sintéticos

~~~sh
uv run --locked python src/schema_report.py examples/datasets --curation-overrides examples/curation_overrides.json --output work/demo-report.json
uv run --locked python tools/dry_run_harmonization.py --report work/demo-report.json --datasets-root examples/datasets --curation-overrides examples/curation_overrides.json --workers 1 --output-dir work/demo
uv run --locked python scripts/demo.py
~~~

Há oito entradas, sete importáveis, uma em quarentena e nenhum erro. A saída resumida está em `work/demo/harmonization_summary.json`. A demonstração com saída por registro usa o catálogo mínimo incluído no projeto. Para dados próprios, gere outro relatório, selecione um diretório de saída novo e confirme a compatibilidade entre esquema, plataforma, semântica e regras. Novos esquemas exigem revisão.

## 3. Evidências históricas

- `analysis/canonical/requirements/` e `analysis/canonical/empirical_final/` registram avaliações realizadas em etapas anteriores do desenvolvimento. As versões da matriz usadas nessas etapas diferem da matriz final. Os totais de ausência de origem no diagnóstico inicial não correspondem à quarentena final.
- `analysis/canonical/harmonization_v3/` registra a avaliação final. Os dois hashes do resumo são conferidos pelos testes. A cópia preserva as quebras de linha desses dois arquivos para garantir os hashes.
- `analysis/canonical/discarded_empirical_full_v1/` contém a auditoria agregada de descartes. O programa `scripts/audit_discarded_fields.py` verifica as dimensões da matriz do estudo e depende de fontes acessíveis para repetir as medições.
- A síntese de consolidação documenta o balanço posterior à harmonização. A execução da importação, os bancos, o código de produção e os experimentos de recuperação estão fora desta edição.

Os números históricos foram extraídos de relatórios existentes. Os exemplos sintéticos verificam o comportamento do código e não reproduzem os resultados dos 64.656.100 registros. A distribuição não contém textos, valores de falha individuais, nomes de arquivos originais, credenciais, históricos de execução ou coordenadas de registros reais. Os metadados estruturais e agregados podem distinguir conjuntos raros. A pseudonimização não garante anonimato contra cruzamentos externos.

## 4. Curadoria e arquivos locais

Os utilitários de curadoria foram parametrizados. `tools/dataset_validator.py` recebe o caminho de um CSV. `tools/curate_twitter_repeated_headers.py` requer a indicação explícita de conjuntos com `--dataset-id`. `tools/curate_twitter_quality_issues.py` implementa duas correções específicas para formatos históricos. Inspecione as funções e trabalhe sobre cópias privadas antes de usá-las. Elas não fazem parte da demonstração. Os dados de entrada e os relatórios produzidos localmente precisam de revisão antes de qualquer divulgação.

Para conferir a integridade dos arquivos distribuídos, execute `uv run --locked python scripts/verify_release.py`. O manifesto não inclui a si próprio e não é uma assinatura digital.
