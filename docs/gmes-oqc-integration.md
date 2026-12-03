# Integração Híbrida GMES/OQC (RPA Principal + API Complementar)

Este documento descreve a integração **GMES/OQC** no SYNERGIA (#249), estruturada com **RPA Total Decision como canal principal (1º)** e **API GMES Local como canal complementar (2º)**, com reconciliação por campo/granularidade e publicação atômica no pipeline existente.

## Por que RPA principal + API complementar

Validação empírica em ambiente autorizado (`2026-12-02`) confirmou que:

1. O **RPA (`Total Decision` / `OQC2250_TV`)** captura todas as organizações ativas (`ALL`) em ~14 s e é a única fonte autoritativa para identidade de lote OQC (`OQC_LOT_ID`), decisão final (`OK`/`NG`/`HOLD`/`TEST`/sem decisão), `HOLD_QTY`, `UPLOAD_QTY`, `REMAIN_QTY` e `ERP Upload`.
2. A **API GMES (`production-status-by-line-select` com `FLAG = 3-RAW` e `pom-workorder-result-view`)** não substitui a decisão de lote: lotes `TEST` retornam `OQC_RSLT = null`, `OQC_HOLD_QTY` aparece zerado e Workorders com lote anterior aprovado podem retornar `OQC_RSLT = OK` mesmo havendo lote novo pendente ou em HOLD.
3. Em contrapartida, a **API GMES** entrega fatos complementares essenciais de produção que o RPA não contém: `FINISH_QTY`, `COMPLETE_QTY`, `WO_RESULT_QTY`, defeitos/reparos/WMS e Workorders em produção ainda sem lote OQC.

## Arquitetura e fluxo

```text
Tela Angular (/integrations/gmes-oqc) → FastAPI (/integrations/gmes-oqc/*)
  → fila durável PostgreSQL (gmes_collections, gmes_collection_units, gmes_sync_settings)
  → gmes-worker (integrations/gmes-oqc/Dockerfile — Wolfi + Python 3.12 + Chromium, UID 10001)
     1. RPA principal: integrations/gmes-oqc/collect.py → XLSX + manifest gmes-rpa@1.0.0
     2. API complementar (opcional, se GMES_API_ENABLED=true): 5 rotas fechadas GMES Local
     3. Reconciliação por campo/granularidade (gmes_reconciliation.py)
     4. Publicação atômica via TotalDecisionImporter + run_pipeline + gmes_production_facts
```

## Garantias de segurança e operação

- **Fail-closed por padrão:** `GMES_RPA_ENABLED=false` e `GMES_API_ENABLED=false`.
- **Autorização explícita:** alinhada ao contrato operacional do GERP (`import.create` e `import.read` no mesmo escopo IAM, com `execution.reprocess` para replay offline), mantendo o catálogo de permissões em `1.7.0` na migration `0047_create_gmes_oqc_integration.sql`.
- **Segredos isolados:** credenciais do portal residem apenas no `.env` montado em modo `read_only` via `docker-compose.gmes-rpa.yml` (`/run/synergia-gmes-oqc`); tokens de API ficam apenas no backend/worker.
- **Limpeza de processos no timeout:** `gmes_rpa_runner.py` executa em sessão isolada (`start_new_session=True`) e encerra todo o grupo de processos (`os.killpg`) em caso de timeout.
- **Reprodução offline:** artefatos XLSX e JSON da API são persistidos em armazenamento privado (`0700`/`0600`) com verificação SHA-256 para replay sem acesso externo.
