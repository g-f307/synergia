# Fallback RPA para a fonte N-FP (`nfp-rpa@1.0.0`)

Este documento descreve a integração de **fallback via RPA** para o planejamento
**N-FP (`Production Plan [R+F]`)**, concebida como **plano B operacional** caso a
integração principal via API (#234) fique indisponível por falha de rede,
expiração de token ou indisponibilidade do endpoint externo.

## Arquitetura e fluxo

```text
nfp-worker (imagem integrations/nfp-rpa/Dockerfile: Python 3.12 + Node + Playwright/Chromium)
  → integrations/nfp-rpa/src/export.cjs (--all ou --nwm<N>, delegando login automatizado quando .env local está presente)
  → integrations/nfp-rpa/src/production-plan.cjs (navegação N-FP GERP + descoberta de plantas + XLSX)
  → integrations/nfp-rpa/src/consolidate.py (integridade XLSX, SUMIFS, SHA-256, deduplicação → JSON nfp-rpa@1.0.0)
  → POST /integrations/nfp/rpa/ingest ou conclusão pelo nfp_worker (revalidação de delegação + import.create + destino IAM)
  → backend/app/nfp_rpa_contract.py + nfp_rpa_repository.py
  → pipeline existente (executions, source_files, nfp_collections, nfp_publications, nfp_plan_buckets, auditoria)
```

## Garantias e limites

- **API principal preservada e desacoplada**: nenhuma rota, contrato ou comportamento da
  integração principal `nfp-api@1.0.0` (#234) é alterado. O `nfp_worker` processa
  a fila RPA mesmo quando `NFP_ENABLED=false` ou quando a configuração da API
  principal está indisponível.
- **Fail-closed por padrão**: `NFP_RPA_FALLBACK_ENABLED` inicia como `false`.
  Quando desabilitado, `POST /integrations/nfp/rpa/ingest` e
  `POST /integrations/nfp/rpa/trigger` respondem `503 nfp_rpa_disabled`.
- **Revalidação de delegação e segregação IAM**: `organization_id` é explícito e
  verificado contra a permissão `import.create` ativa e a organização ativa em
  `iam_organizations`. No worker, a delegação (e a revisão da sincronização com
  lock `FOR SHARE` quando vinculada a `sync_run_id`) é revalidada antes da
  execução do executor RPA e novamente de forma transacional na publicação.
  `requested_plant` e `Plant` nunca alteram ou expandem permissões IAM.
- **Idempotência atômica e precisão exata**:
  - Reservas por `(organization_id, idempotency_key)` e publicações por
    `(organization_id, fingerprint)` usam lock transacional + `ON CONFLICT`,
    recuperando a mesma coleta para payload equivalente e retornando
    `409 nfp_idempotency_conflict` para payload divergente sob concorrência.
  - Quantidades são canonicalizadas sem arredondamento silencioso até o limite
    `numeric(37,12)` (25 dígitos inteiros e 12 decimais).
  - Lotes equivalentes reutilizam a execução via `nfp_publications` preservando
    histórico imutável e vigência `A → B → A` em `workorder_snapshot_query()`.
  - `POST /integrations/nfp/collections/{collection_id}/replay` recusa coletas
    `nfp-rpa:fallback` com `409 nfp_replay_not_supported` (e o controle é
    ocultado na tela de detalhe).
- **Buckets diários isolados**: `Qty` continua restrita a `nfp_plan_buckets`
  com proveniência `nfp-rpa@1.0.0` e não altera indicadores de produção
  realizada ou quantidade total planejada.
- **Credenciais e artefatos locais protegidos**: credenciais locais
  (`integrations/nfp-rpa/.env`), planilhas baixadas e arquivos de diagnóstico
  (`integrations/nfp-rpa/downloads/`, `diagnostic*.json*`) permanecem fora do
  Git e da imagem via `.gitignore` e `.dockerignore`.

## Acionamento automático e manual

1. **Automático (após tentativas da API)**: quando uma coleta da API N-FP falha
   com erro elegível de disponibilidade/transporte/credencial (`nfp_network`,
   `nfp_timeout`, `nfp_upstream`, `nfp_rate_limited`, `nfp_retry_after_exceeded`,
   `nfp_attempts_exhausted`, `nfp_credentials`, `nfp_disabled` — ou
   `nfp_units_incomplete` somente quando todas as unidades com falha tiveram
   causa elegível, nunca por erro determinístico de contrato) após atingir
   `NFP_RPA_FALLBACK_AFTER_ATTEMPTS` (padrão: `3`), e estando ativos
   `NFP_RPA_FALLBACK_ENABLED=true` e `NFP_RPA_COMMAND`, o `nfp_worker` aciona o
   fallback RPA automaticamente com timeout (`NFP_RPA_TIMEOUT_SECONDS`, padrão
   `600`s) e ingere o JSON consolidado no pipeline, preservando o registro da
   falha original da API.
2. **Manual pela interface ou API**: na tela **Sincronização N-FP**, o gestor
   pode acionar o botão **Executar fallback RPA** (`POST /integrations/nfp/rpa/trigger`),
   que reserva uma coleta durável (`202 Accepted`) para o `nfp_worker` processar
   mesmo com a API principal desabilitada.
3. **Execução containerizada (`nfp-worker`)**:
   O serviço `nfp-worker` no [docker-compose.yml](../docker-compose.yml) usa
   [integrations/nfp-rpa/Dockerfile](../integrations/nfp-rpa/Dockerfile) com
   Python 3.12, `openpyxl`, Node.js, Playwright e Chromium instalados, além do
   código de `integrations/nfp-rpa/src` e `NFP_RPA_COMMAND` padrão configurado.
4. **Execução CLI + ingestão direta**:
   ```bash
   node integrations/nfp-rpa/src/export.cjs --all
   ```
   E envio do JSON consolidado para `POST /integrations/nfp/rpa/ingest` com
   `{ "organization_id", "idempotency_key", "reference_date", "batch" }`.
5. Consultar o resultado nas rotas existentes (`/integrations/nfp/collections/{collection_id}/buckets` e `/executions/{execution_id}`).
