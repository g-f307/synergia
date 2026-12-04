# #254 — Verificação local dos blocos 3–5

Escopo: consolidação por período, template v16 e vinculação à fila existente.
Base `8828d89`, branch `feature/254-report-email-foundation`, alterações locais
sem commit. Não houve envio real, push, PR ou atualização da aplicação em execução.

## Matriz de evidências

| Comportamento | Teste/artefato |
| --- | --- |
| Workorder atual único, nulos/zero, OQC sem multiplicação e envio dos mesmos bytes uma vez | `test_periodic_pipeline_deduplicates_snapshots_and_sends_frozen_pair_once` |
| Corte sem ressuscitar versão antiga nem incluir publicação futura | `test_window_does_not_resurrect_an_old_snapshot_when_current_row_is_outside_period`, `test_cut_does_not_include_a_current_execution_published_after_reservation` |
| Vazio, cobertura desconhecida e proveniência completa fresca/desatualizada | `test_empty_policy_is_recorded_without_inventing_data`, `test_unknown_coverage_blocks_by_default_without_partial_artifacts`, `test_complete_source_provenance_distinguishes_fresh_from_stale` |
| Concorrência idempotente e falha do segundo anexo sem publicação parcial | `test_two_preparers_produce_one_immutable_package`, `test_failure_of_second_report_rolls_back_first_artifact_and_all_deliveries` |
| Revogação e pausa após claim, antes da decisão de envio | `test_recipient_revocation_before_post_blocks_delivery`, `test_pause_after_claim_is_revalidated_before_transmission` |
| 5xx incerto e reconciliação accepted/not_accepted mantendo hashes | `test_ambiguous_http_result_quarantines_occurrence_and_reconciliation_preserves_bytes` |
| Worker oficial com opt-in e captura local | `test_existing_worker_cli_prepares_reserved_report_only_with_explicit_opt_in` |
| HTML escapado, versão exata, período, atualização limitante entre tipos e validação de escopo | `test_report_email_rendering.py` |
| Baseline, rollback e grants dos pacotes | `test_migration_runner.py`, `test_db_roles_persistence.py` |
| Catálogo/detalhe não inventam link de execução | testes de componentes de relatórios |

## Verificações executadas

- Backend: `pytest -q --tb=line -m 'not integration'`: 2.676 aprovados e
  três falhas preexistentes de reprodução binária XLSX. Após os testes adicionais,
  a rodada excluindo somente essas três falhas teve 2.677 aprovados e 16 subtestes
  aprovados. Testes acrescentados depois foram executados separadamente, sem
  presumir nova contagem integral ou CI verde pela soma.
- PostgreSQL 16 descartável: migrations, roles, relatórios, fila SMTP/LG,
  captura e persistência: **137 aprovados**.
- Pipeline/renderização/persistência de rotinas/auditoria após ajustes finais
  de corte e campos: **79 aprovados**. Reconciliação com nova tentativa
  comprovada, acrescentada depois: **2 aprovados**.
- Rodada final de `test_report_email_pipeline.py` e `test_report_email_rendering.py`:
  **23 aprovados**, incluindo o exit code de preparo bloqueado e as duas
  resoluções de reconciliação.
- `npm test -- --watch=false --browsers=ChromeHeadless`: **556 aprovados**;
  catálogo/detalhe dirigido: **36 aprovados**.
- `npm run lint`, `npm run build`, `ruff check backend scripts`, `compileall`,
  `scripts/validate_i18n.py` e `git diff --check`: aprovados. Build mantém
  warnings de orçamento CSS de componentes existentes; nenhum CSS foi alterado
  nem os limites suprimidos nesta entrega.

Falhas XLSX conhecidas, reproduzidas na mesma base antes desta etapa:

1. `test_ingestion_corpus.py::test_regeneration_reproduces_frozen_bytes_and_all_cases`;
2. `test_ingestion_corpus.py::test_semantic_comparison_rejects_modified_golden_even_if_its_hash_is_updated`;
3. `test_total_decision_spec.py::test_synthetic_workbook_is_reproducible`.

Não foram modificados os fixtures congelados para ocultar essas falhas.
Os testes PostgreSQL usaram credenciais sintéticas e databases isolados;
as configurações privadas da aplicação não foram lidas ou copiadas.

## Inspeção visual sintética

O CLI `scripts/render_report_email_example.py` usou o mesmo renderizador do envio
e uma fixture versionada, sem banco/rede. Chromium isolado renderizou:

- [Desktop, 1024 × 1600](template-desktop.png);
- [Tela estreita com nome extenso, 390 × 2200](template-mobile-long-name.png).
- [Imagens bloqueadas, 1024 × 1600](template-images-blocked.png).

Inspecionados logo, hierarquia, largura de 800 px, quebra de texto/hash sem corte
lateral, avisos, links e rodapé vinho. Isso não comprova Outlook nem recebimento
do fluxo integrado no webmail LG.

## Documentação e pendências

Atualizados fundação, contrato periódico, ADR 0004, arquitetura, versionamento,
contratos públicos, rastreabilidade e fixture. `audit_docs.py` não passou:
faltam entrypoint/índices globais, há links históricos quebrados e exemplos
antigos sinalizados como conexão de banco. A estrutura ausente também impede
indexar as páginas novas segundo esse helper. Não foi criado `AGENTS.md`
versionado nem alterada documentação histórica não relacionada para contornar
o resultado. **Portão documental global: não satisfeito.**

Continuam pendentes scheduler/recuperação de horários, API/UI das rotinas,
E2E dessa jornada e homologação corporativa do fluxo completo. A #254 não
está concluída por esta entrega parcial.
