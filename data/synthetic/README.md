# Arquivos sintéticos

`report_email_preview.json` é um snapshot exclusivamente sintético da #254,
com nulo, zero e cobertura desconhecida. Alimenta o renderizador de exemplo
do template v16; não contém resultado operacional ou destinatários reais.

Os arquivos na raiz são exemplos mínimos válidos para cada fonte. O diretório
`invalid/` contém entradas deliberadamente inválidas; elas são evidências de
teste e jamais devem ser usadas como base para corrigir dados de origem.

| Arquivo inválido | Fonte usada no teste | Cenário |
| --- | --- | --- |
| `missing-required-column.csv` | N-FP | cabeçalho obrigatório ausente/alterado |
| `empty-data.csv` | N-FP | arquivo sem linhas de dados |
| `invalid-values.csv` | N-FP | Workorder ausente, quantidade e data inválidas; organização desconhecida quando o catálogo configurado não contém `UNKNOWN` |
| `duplicate-serial.csv` | OWM | serial duplicado |
| `consolidation_records.json` | todas | consolidação completa, parcial, inexistente, PQ, PM, lote e organização divergentes |
| `wo-status-reference.csv` | referência | resultado esperado equivalente à `WO Status.xlsx` para a massa sintética |
| `rules_scenarios.json` | consolidação | catálogo completo de classificações, fila ativa, histórico e divergência |
| `formula-errors.csv` | N-FP | `#VALUE!` e referência `#REF!` preservados |
| `unmatched-key.csv` | TMS | chave de Workorder sem correspondência |
| `database_example.json` | API e banco | execução, Workorder, lote e serial mínimos para consultas |

Uma linha inteiramente vazia é registrada como aviso. Erros de estrutura,
campos, tipos, fórmulas, identificadores e relacionamentos são impeditivos.
O relatório produzido ao lado do original contém arquivo, aba, linha, coluna,
severidade, código e motivo de cada ocorrência.

## Gerador reproduzível

`scripts/generate_synthetic_data.py` gera dados claramente fictícios para
N-FP, OWM, GMES/OQC e TMS. O algoritmo usa somente um gerador pseudoaleatório
local, seed configurável e calendário fixo; portanto não depende do relógio,
rede, banco ou estado global. Todos os identificadores começam com `SYN-` e os
arquivos declaram que não contêm informação real ou pessoal.

Os formatos canônicos reproduzem os contratos atuais: N-FP em XLSX, OWM e TMS
em JSON e GMES/OQC em CSV. `--formats all` também produz cada fonte nos três
formatos aceitos. O XLSX tem propriedades e ZIP normalizados para que duas
execuções equivalentes sejam idênticas inclusive em SHA-256.

```powershell
python scripts/generate_synthetic_data.py `
  --profile small `
  --scenario comprehensive `
  --seed 20260830 `
  --output artifacts/synthetic/small-comprehensive
```

O diretório de saída precisa estar vazio. O `manifest.json` registra versão do
gerador e do schema, seed, perfil, cenário, fontes, formatos, entidades,
contagens, SHA-256 de cada arquivo, valores ausentes, resultados esperados e
amostras determinísticas de Workorders, lotes e seriais por organização. A
própria geração reabre os arquivos e valida o manifesto antes de concluir.

Degraus sem perfil nomeado usam dimensões explícitas. Os dois argumentos são
obrigatórios em conjunto, a quantidade de seriais não pode ser menor que a de
Workorders e `--profile` não pode ser combinado com eles:

```bash
python scripts/generate_synthetic_data.py \
  --workorders 680 \
  --serials 8800 \
  --scenario valid \
  --seed 20260830 \
  --output artifacts/synthetic/v01-valid
```

## Perfis

| Perfil | Workorders | Seriais | Uso sugerido |
| --- | ---: | ---: | --- |
| `minimal` | 4 | 12 | fixture versionada e teste rápido |
| `small` | 50 | 500 | desenvolvimento local e demonstração |
| `medium` | 1.000 | 12.000 | homologação funcional |
| `reference` | 6.800 | 88.000 | massa próxima ao volume de referência |

Os degraus de desempenho definidos no plano são gerados com os pares abaixo:

| Cenário | Workorders | Seriais |
| --- | ---: | ---: |
| `V01` (10%) | 680 | 8.800 |
| `V02` (25%) | 1.700 | 22.000 |
| `V03` (50%) | 3.400 | 44.000 |
| `V04` (75%) | 5.100 | 66.000 |
| `V05` (referência) | 6.800 | 88.000 |
| `V06` (125%) | 8.500 | 110.000 |
| `V07` (150%) | 10.200 | 132.000 |
| `V08` (200%) | 13.600 | 176.000 |

Use o perfil `reference` em `V05`; nos demais, informe as duas dimensões. As
massas acima de referência são exclusivas do ambiente isolado de ruptura.

Como `POST /imports` vincula toda a requisição a uma organização IAM, bundles
destinados ao fluxo HTTP devem conter somente o código correspondente. Use
`--organization-count 1` e selecione o primeiro código com
`--organization-start`. Para testes de isolamento, gere um bundle distinto por
organização:

```bash
python scripts/generate_synthetic_data.py \
  --profile reference \
  --organization-count 1 \
  --organization-start 1 \
  --output artifacts/synthetic/v05-org001-valid
```

O JSON de referência possui aproximadamente 40 MiB. No ambiente de desempenho,
configure `UPLOAD_MAX_BYTES_OWM` com valor suficiente antes de iniciar a API e
registre o limite efetivo; o padrão geral de 25 MiB rejeita esse arquivo por
contrato.

Somente as fixtures `minimal-valid` e `minimal-comprehensive` são versionadas.
Os demais perfis devem ser gerados em `artifacts/synthetic/`, diretório ignorado
pelo Git, e publicados como artefatos temporários quando necessário.

## Catálogo de cenários

| Cenário no manifesto | Evidência esperada |
| --- | --- |
| `fully_valid` | hierarquia Workorder, Demand ID, lote e serial consistente |
| `source_divergence` | quantidade planejada divergente entre fontes |
| `workorder_absent`, `lot_absent` | relacionamento incompleto ou sem correspondência |
| `invalid_serial`, `duplicate_serial` | formato inválido e duplicidade impeditiva |
| `unknown_organization` | organização fora do catálogo sintético |
| `partial_release` | parte da quantidade permanece pendente |
| `oqc_pending`, `oqc_hold`, `long_term_hold` | decisões e retenções de qualidade |
| `rework`, `ship_block` | retrabalho e bloqueio de expedição |
| `required_data_absent` | campo obrigatório ausente |
| `invalid_date_and_quantity` | tipo e data incompatíveis com o contrato |

Use `--scenario valid` para comprovar o fluxo completo sem rejeições e
`--scenario comprehensive` para a massa com erros e divergências intencionais.
Uma seed igual produz o mesmo conjunto lógico e os mesmos bytes; seeds distintas
preservam a estrutura e alteram valores gerados.

## Total Decision (#140)

`total-decision_minimal.xlsx` é inteiramente sintético: duas linhas de cabeçalhos mesclados, linha de totais, quatro registros válidos e sentinelas inventadas em campos restritos e negados. Os totais e sentinelas nunca devem aparecer nos registros normalizados.

Regeneração determinística: `python scripts/generate_total_decision_fixture.py data/synthetic/total-decision_minimal.xlsx`. Use `--edge` para gerar separadamente casos de data não interpretável, estado desconhecido, quantidade negativa, identidade ausente e fórmula. Nenhum valor foi copiado dos arquivos reais. Corpus, manifestos e testes amplos de volume pertencem à #141.

## Corpus de ingestão (#141)

[`ingestion-v1/`](ingestion-v1/README.md) congela onze casos inteiramente
inventados de WO Status e Total Decision, com hashes, gabaritos, reconciliação
e casos de erro. Verificação: `python scripts/build_ingestion_corpus.py`.
Perfis maiores são temporários: `python scripts/run_ingestion_validation.py
--profile local`. Procedimentos, concorrência, opt-in de arquivos integrais e
limitações estão em [ingestion-corpus-validation.md](../../docs/ingestion-corpus-validation.md).
