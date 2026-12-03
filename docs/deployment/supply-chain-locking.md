# Fixação de dependências Python e cadeia de entrega (#202)

Este documento define o contrato de reprodutibilidade, verificação de hashes e manutenção das dependências Python e Node do SYNERGIA.

## Inventário de intenção vs. locks resolvidos

Os arquivos `.txt` mantêm a **intenção de dependências** (faixas compatíveis); os arquivos `.lock` registram todas as dependências diretas e transitivas com versões exatas (`==`) e digests `sha256`, gerados com **`pip-tools==7.7.0`** via [scripts/compile_python_locks.py](../../scripts/compile_python_locks.py).

| Alvo | Intenção | Lock resolvido | Imagem / ambiente | Escopo |
| --- | --- | --- | --- | --- |
| `py314-alpine` | `backend/requirements.txt` | `backend/requirements-py314.lock` | `docker.io/library/python:3.14-alpine` | Runtime (containers `backend`, `migrate`, workers, performance) |
| `py312-runtime` | `backend/requirements.txt` | `backend/requirements-py312.lock` | `docker.io/library/python:3.12-slim` | Runtime local Python 3.12 |
| `py312-dev` | `backend/requirements-dev.txt` | `backend/requirements-dev-py312.lock` | `docker.io/library/python:3.12-slim` | CI (`backend`, `project-data`) e desenvolvimento Linux/WSL |
| `py312-dev-win` | `backend/requirements-dev-win.txt` | `backend/requirements-dev-py312-win.lock` | Windows nativo Python 3.12 | Desenvolvimento local PowerShell (sem `uvloop`; inclui `colorama` e `tzdata`) |
| `py312-ai-poc` | `backend/requirements-ai-poc.txt` | `backend/requirements-ai-poc-py312.lock` | Python 3.12 (Ubuntu e Windows) | CI portátil e roteiros das PoCs (`jsonschema`, `openpyxl`, `pydantic`) |
| `py312-security` | `backend/requirements-security.txt` | `backend/requirements-security-py312.lock` | `docker.io/library/python:3.12-slim` | CI (`security-release`, inclui `pip-audit==2.10.0` e `pip` com hashes) |
| `py312-nfp-rpa` | `integrations/nfp-rpa/requirements-ocr.txt` | `integrations/nfp-rpa/requirements-ocr.lock` | `cgr.dev/chainguard/wolfi-base` (Python 3.12 glibc) | Runtime adicional do `nfp-worker` (`integrations/nfp-rpa/Dockerfile`, instalado com `--require-hashes` + `pip check`) |
| `node22-nfp-rpa` | `integrations/nfp-rpa/package.json` | `integrations/nfp-rpa/package-lock.json` | `cgr.dev/chainguard/wolfi-base` (`nodejs-22`) | Runtime Playwright do `nfp-worker` (`npm ci --omit=dev`), auditado e coberto por SBOM CycloneDX e Trivy bloqueante no CI |
| GERP desktop | `integrations/gerp-rpa/requirements-desktop.txt` | `integrations/gerp-rpa/requirements-desktop.lock` | Wolfi, Python 3.12 | Worker instala com `--require-hashes`, verifica com `pip check` e reutiliza os locks de OCR e Playwright do N-FP |
| `py312-gmes-rpa` | `integrations/gmes-oqc/requirements.txt` | `integrations/gmes-oqc/requirements.lock` | `cgr.dev/chainguard/wolfi-base` (Python 3.12 glibc) | Runtime Playwright Python do `gmes-worker` (`integrations/gmes-oqc/Dockerfile`, instalado com `--require-hashes` + `pip check`), coberto por SBOM CycloneDX e Trivy bloqueante no CI |

O `gerp-worker` verifica também o SHA-256 do IcedTea-Web antes de extrair seu
runtime. A imagem final tem SBOM CycloneDX e gate próprio de Trivy na CI.

## Instalação reprodutível e verificação

Toda instalação em Docker e CI usa `--require-hashes` seguido de `pip check`:

```bash
# Container runtime (Python 3.14 Alpine)
python -m pip install --no-cache-dir --require-hashes -r backend/requirements-py314.lock
python -m pip check

# CI / desenvolvimento Python 3.12
python -m pip install --require-hashes -r backend/requirements-dev-py312.lock
python -m pip check

# Validação estrutural dos locks (sem rede)
python scripts/compile_python_locks.py --verify
```

## Atualização de locks e revisão de hashes

1. Edite apenas os arquivos de intenção (`backend/requirements*.txt`) com faixas mínimas e compatíveis.
2. Regenere os locks deterministicamente com `pip-tools==7.7.0`:
   ```bash
   python scripts/compile_python_locks.py --compile
   ```
   (ou restrinja a um alvo com `--target py314-alpine`, etc.).
3. Revise no diff do PR:
   - versões alteradas e motivo (correção de CVE/bug ou nova capacidade);
   - integridade de todos os digests `--hash=sha256:...`;
   - ausência de avisos `# WARNING:` ou pacotes sem hash (`python scripts/compile_python_locks.py --verify`).
4. Execute os scanners vigentes sobre os locks atualizados:
   - `pip-audit --no-deps --disable-pip -r backend/requirements-py314.lock --format=json`
   - `pip-audit --no-deps --disable-pip -r backend/requirements-dev-py312.lock --format=json`
   - `pip-audit --no-deps --disable-pip -r backend/requirements-security-py312.lock --format=json`
   - `npm audit --prefix web --omit=dev --json` (runtime) e `npm audit --prefix web --json` (build/dev completo)
   - `trivy image --severity CRITICAL,HIGH --exit-code 1 synergia-backend:local`
   - `python scripts/security_release.py sbom --backend-image synergia-backend:local` (SBOM CycloneDX verificado diretamente contra os 31 pacotes da imagem final, separando ferramentas de dev/CI em `scope: optional`)
   - `python scripts/security_release.py validate` (política, scanner de segredos e SBOM).

## Triagem de vulnerabilidades registrada (#202)

- **Python (`requirements-py314.lock` runtime, `requirements-dev-py312.lock` dev e `requirements-security-py312.lock` ferramentas de segurança)**: 0 vulnerabilidades conhecidas (`pip-audit`).
- **Imagem backend (`synergia-backend:local`, `python:3.14-alpine`)**: 0 achados `CRITICAL`/`HIGH` (`Trivy`).
- **Node runtime (`npm audit --prefix web --omit=dev`)**: 0 vulnerabilidades após patch Angular `20.3.35`.
- **Node build/dev (`npm audit --prefix web`)**: 0 achados `CRITICAL`/`HIGH`; 16 achados `moderate` exclusivamente em `devDependencies` sob `@angular/cli -> pacote -> cacache/npm-packlist -> glob/minimatch` (fora do bundle de produção; correção automática exigiria downgrade quebrado para `@angular/cli@17.3.17`, portanto registrados e acompanhados no relatório `node-dev-dependency-report.json` sem upgrade major forçado).

## Política de tratamento de vulnerabilidades e exceções

- **Achados `CRITICAL` ou `HIGH` em runtime ou imagem final bloqueiam a entrega**, conforme [docs/security-release-policy.json](../security-release-policy.json).
- Atualizações devem ser mínimas e compatíveis com os contratos do sistema (sem `npm audit fix --force` cego e sem upgrade de major de framework).
- Qualquer exceção temporária exige entrada formal em `docs/security-release-policy.json` com `id`, `owner`, `rationale`, `mitigation`, `expires_at` e teste compensatório revisado em PR.
