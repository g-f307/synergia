# Fallback RPA para a fonte N-FP (`nfp-rpa@1.0.0`)

Este documento descreve a integração de **fallback via RPA** para o planejamento
**N-FP (`Production Plan [R+F]`)**, concebida como **plano B operacional** caso a
integração principal via API (#234) fique indisponível por falha de rede,
expiração de token ou indisponibilidade do endpoint externo.

## Arquitetura e fluxo

```text
Operador conclui SSO/OTP no Chromium (sem OCR/CAPTCHA)
  → integrations/nfp-rpa/src/export.cjs (--all ou --nwm<N>)
  → integrations/nfp-rpa/src/production-plan.cjs (navegação N-FP GERP + descoberta de plantas + XLSX)
  → integrations/nfp-rpa/src/consolidate.py (integridade XLSX, SUMIFS, SHA-256, deduplicação → JSON nfp-rpa@1.0.0)
  → POST /integrations/nfp/rpa/ingest (JWT + import.create + destino IAM + NFP_RPA_FALLBACK_ENABLED=true)
  → backend/app/nfp_rpa_contract.py + nfp_rpa_repository.py
  → pipeline existente (executions, source_files, nfp_collections, nfp_publications, nfp_plan_buckets, auditoria)
```

## Garantias e limites

- **API principal preservada**: nenhuma rota, contrato ou comportamento da
  integração principal `nfp-api@1.0.0` (#234) é alterado.
- **Fail-closed por padrão**: `NFP_RPA_FALLBACK_ENABLED` inicia como `false`.
  Quando desabilitado, `POST /integrations/nfp/rpa/ingest` responde `503 nfp_rpa_disabled`.
- **Segregação IAM**: `organization_id` é explícito e verificado contra a
  permissão `import.create` do ator e a organização ativa em `iam_organizations`.
  `requested_plant` e `Plant` nunca alteram ou expandem permissões IAM.
- **Idempotência e vigência**:
  - Repetição da mesma `idempotency_key` com mesmo `request_hash` retorna a
    coleta já publicada sem duplicar registros; payload divergente retorna
    `409 nfp_idempotency_conflict`.
  - Lotes equivalentes reutilizam a execução via `nfp_publications` preservando
    histórico imutável e vigência `A → B → A` em `workorder_snapshot_query()`.
- **Buckets diários isolados**: `Qty` continua restrita a `nfp_plan_buckets`
  com proveniência `nfp-rpa@1.0.0` e não altera indicadores de produção
  realizada ou quantidade total planejada.
- **Autenticação segura**: o executor RPA usa SSO/OTP assistido pelo operador
  na janela visível do Chromium. Credenciais locais, capturas reais, sessões e
  pastas de diagnóstico (`RPA/`, `integrations/nfp-rpa/downloads/`) são
  excluídas via `.gitignore` e `.dockerignore`.

## Acionamento automático e manual

1. **Automático (após tentativas da API)**: quando uma coleta da API N-FP falha
   com erro de disponibilidade/transporte/credencial (`nfp_network`,
   `nfp_http_status`, `nfp_retry_after`, `nfp_credentials`,
   `nfp_units_incomplete`, `nfp_disabled`) após atingir o limiar configurado em
   `NFP_RPA_FALLBACK_AFTER_ATTEMPTS` (padrão: `3`), e estando ativos
   `NFP_RPA_FALLBACK_ENABLED=true` e `NFP_RPA_COMMAND`, o `nfp_worker` aciona o
   fallback RPA automaticamente com timeout (`NFP_RPA_TIMEOUT_SECONDS`, padrão
   `600`s) e ingere o JSON consolidado no pipeline, preservando o registro da
   falha original da API.
2. **Manual pela interface ou API**: na tela **Sincronização N-FP**, o gestor
   pode acionar o botão **Executar fallback RPA** (`POST /integrations/nfp/rpa/trigger`),
   que reserva uma coleta durável (`202 Accepted`) para o `nfp_worker` processar.
3. **Execução CLI + ingestão direta**:
   ```bash
   node integrations/nfp-rpa/src/export.cjs --all
   ```
   E envio do JSON consolidado para `POST /integrations/nfp/rpa/ingest` com
   `{ "organization_id", "idempotency_key", "reference_date", "batch" }`.
4. Consultar o resultado nas rotas existentes (`/integrations/nfp/collections/{collection_id}/buckets` e `/executions/{execution_id}`).
