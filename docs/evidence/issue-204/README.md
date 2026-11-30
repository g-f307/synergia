# Evidências da issue #204

O registro `../issue-204-validation.json` contém 38 verificações e referencia
22 capturas sintéticas existentes neste diretório. Inclui catálogo e detalhe
de execuções, duplicidade, relatório, usuário administrativo e Modo TV.

## Origem e limites

O campo `commit` do JSON identifica a base do checkout durante a coleta:
`006190ac53d083632b31f256175664e1f5634f20`. A implementação ainda estava no
diretório de trabalho; esse SHA isolado não contém a implementação da #204.
O código foi posteriormente registrado nos commits `1176751` (backend) e
`03b1f49` (frontend). A atualização da versão da API para `0.22.0` é metadado
de publicação e não foi objeto das capturas anteriores.

Os contratos do E2E são simulados com dados sintéticos e permissões explícitas.
As imagens não comprovam integração com uma API ou banco real. O teste
`backend/tests/test_display_context_204_persistence.py` cobre a persistência;
seu resultado não deve ser inferido das capturas.

## Reprodução

Prepare o ambiente conforme `docs/local-environment.md`, com Node 22 e os
serviços exigidos por `web/playwright.config.ts`. Na raiz do repositório:

```bash
cd web
E2E_204_EVIDENCE_DIR=../docs/evidence/issue-204 \
E2E_204_EVIDENCE_JSON=../docs/evidence/issue-204-validation.json \
npm run e2e -- display-context-204.spec.ts
```

O arquivo define dois testes: jornada funcional e matriz visual/acessível.
O comando acima é um roteiro de reprodução, não uma declaração de nova execução.

## Cenários registrados

- Catálogo: execuções com um, vários ou nenhum arquivo; identidade sem UUID principal.
- Detalhe: fonte, arquivo e data; título preservado entre abas; ID técnico secundário.
- Duplicidade: metadados autorizados do envio original e máscara fora do escopo.
- Relatório: contexto da execução, usuário indisponível e nome legível do download.
- Administração: nome autorizado no cabeçalho.
- Modo TV: contexto legível da execução.
- Matriz: 390/768/1440 px, temas claro/escuro e análise Axe sem violações sérias/críticas.
- Zoom: viewport CSS de 576x360 com DPR 2,5, equivalente para reflow a
  1440x900 em 250%; abertura de detalhes por teclado e verificação de limites
  horizontais. As capturas são feitas após o foco rolar o conteúdo interno.

## Conferências na preparação do PR

- `git diff --check`: aprovado.
- Ruff nos arquivos Python alterados: aprovado.
- `backend/.venv/bin/python scripts/validate_i18n.py`: aprovado, 1247 chaves PT/EN.
- `backend/.venv/bin/python scripts/validate_visual_system.py`: aprovado.
- `cd web && npm run lint`: aprovado.
- `cd web && npm run build` (PATH selecionando Node 22.18.0 instalado pelo NVM):
  aprovado com avisos de orçamento de bundle/CSS (bundle inicial: 524,15 kB).
  A primeira tentativa com Node 18 foi recusada pelo Angular CLI.
- Testes Python, Angular e E2E não foram reexecutados na preparação do PR.

As datas e os resultados da coleta visual anterior permanecem no JSON original.
