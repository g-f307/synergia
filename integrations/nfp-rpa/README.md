# N-FP RPA Fallback (`integrations/nfp-rpa`)

Módulo oficial de **fallback via RPA** para a fonte **N-FP (`Production Plan [R+F]`)**, usado como plano B operacional caso a integração principal por API (#234) fique indisponível.

## Escopo e princípios

- **SSO/OTP assistido pelo operador**: o navegador abre em modo visível para autenticação corporativa. Nenhuma automação/OCR de CAPTCHA ou credencial é armazenada no repositório.
- **Descoberta dinâmica de plantas**: o lote (`--all` / `--todas`) enumera automaticamente os códigos elegíveis no filtro **Plant** do portal N-FP (GERP) e confirma o ciclo de busca antes de cada download.
- **Consolidação determinística (`nfp-rpa@1.0.0`)**: `src/consolidate.py` valida integridade ZIP/XLSX, aba `Production_Plan_R+F`, cabeçalhos `MM/DD`, exclusão segura de subtotais `SUMIFS`, deduplicação com proveniências adicionais, conflito explícito de quantidades e alertas (`requested_plant_absent`, `subtotal_formula_null_reference`).
- **Ingestão no SYNERGIA**: o JSON consolidado pode ser publicado no pipeline existente pelo endpoint privado `POST /integrations/nfp/rpa/ingest` (sob `NFP_RPA_FALLBACK_ENABLED=true`, permissão `import.create` e destino IAM explícito).

## Pré-requisitos

Reutiliza os ambientes oficiais do repositório (não cria `.venv` separado):

```bash
npm ci --prefix web
python3.12 -m venv backend/.venv
backend/.venv/bin/python -m pip install --require-hashes -r backend/requirements-dev-py312.lock
```

## Execução

```bash
# Exportação em lote de todas as plantas descobertas + consolidação JSON
node integrations/nfp-rpa/src/export.cjs --all

# Exportação individual de uma planta específica
node integrations/nfp-rpa/src/export.cjs --nwm4

# Consolidação manual de XLSX já exportados
backend/.venv/bin/python integrations/nfp-rpa/src/consolidate.py \
  integrations/nfp-rpa/downloads/<lote>/Production_Plan_*.xlsx \
  --output integrations/nfp-rpa/downloads/<lote>/production_plan_unificado.json
```

## Testes sintéticos

```bash
node --test integrations/nfp-rpa/tests/navigation.test.cjs integrations/nfp-rpa/tests/export.test.cjs
```

Ver documentação completa de integração e operação em [docs/nfp-rpa-fallback.md](../../docs/nfp-rpa-fallback.md).
