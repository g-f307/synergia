# Integração de planejamento N-FP — contrato 1.0.0 (#234)

## Escopo e limites semânticos

O transporte `api` usa a fonte lógica `N-FP`, sem substituir os adaptadores de
arquivos. A organização IAM é selecionada explicitamente pelo solicitante;
`targetOrgId` vem da descoberta externa; `Plant` é dado da origem, nunca uma
concessão IAM. Não há criação de organizações ou permissões durante a coleta.

O período é inclusivo, ISO e limitado a sete dias. A consulta é subdividida em
organização/dia. Todas as organizações válidas da descoberta são consideradas;
não há fallback fixo. Descoberta vazia, códigos inválidos e envelopes
incompatíveis são falhas, não ausência de produção.

`nfp-api@1.0.0` lê chaves literais, não posições de planilha. `Qty` é quantidade
decimal do bucket diário (`numeric(37,12)`), distinta de `Lot Qty`, `Period Qty`,
`Result Qty` e `W/O Complete`. Nenhum desses campos é promovido a quantidade
planejada/produzida. `OQC Pass` não cria inspeção, lote, serial ou decisão.
Campos adicionais da linha são descartados; um envelope novo exige revisão do
contrato. Status desconhecidos ficam preservados nos valores originais e
seguem o catálogo existente de normalização, sem equivalências adicionais.

## Identidades e reconciliação

- Solicitação: organização IAM + UUID de idempotência; reutilização com outro
  período/modo retorna conflito.
- Linha/bucket: `Plant`, `Target ID`, `Demand ID`, `Line` e `Date`, nessa ordem.
  Workorder, modelo, status e quantidades são valores comparados, não meios de
  ocultar conflitos em uma nova chave.
- Versão: `lastPlanVer` por organização consultada. Organizações diferentes
  podem ter namespaces diferentes. Mudança dentro da mesma organização bloqueia
  o conjunto; exige nova coleta em vez de misturar períodos de versões distintas.
- Publicação: fingerprint dos valores reconciliados, versões por organização,
  contrato, pipeline e regras, dentro do mesmo IAM. Ordem de organizações e de
  registros não define identidade. Mesmo snapshot reutiliza a execução anterior;
  outro snapshot cria histórico, nunca soma versões como produção adicional.

Sobreposições equivalentes preservam todas as proveniências e apenas um bucket.
Quantidades decimalmente equivalentes, como `4` e `4.00`, não conflitam.
Conflitos excluem toda a identidade da entrada aceita; nenhuma consulta vence
por ordem ou valor. Registros inválidos viram ocorrências explícitas do pipeline.
Demanda sem Workorder permanece normalizada, sem Workorder inventada.

## Arquitetura implementada

Sincronização N-FP → delegação configurada pelo gestor → agendador PostgreSQL
→ fila por dia → worker separado → descoberta
→ respostas minimizadas privadas → reconciliação → pipeline existente → buckets,
execução e consultas existentes. Não há requisição HTTP interna simulando upload.

## Sincronização automática de um mês

A área **Sincronização N-FP** (`/integrations/nfp`) é independente de **Nova
importação**, reservada a arquivos manuais. Os endereços antigos N-FP redirecionam
para a nova área; links de detalhes existentes continuam válidos.

O gestor escolhe explicitamente um destino IAM, ativa/desativa, informa horário
diário `HH:MM` e fuso IANA. `nfp.manage`, `import.create` e `import.read` são
exigidos nesse destino. A migration `0045` concede `nfp.manage` ao papel gestor;
administrar identidades não concede esse privilégio de negócio. O token e a URL
corporativa permanecem exclusivos da implantação, fora do formulário e do banco
de configuração. As alterações de configuração são auditadas com ator, revisão
e valores seguros, sem credenciais.

Ao ativar/salvar, a primeira rodada é imediata. A janela é de **um mês-calendário,
inclusive**: em 26/11, vai de 26/10 a 26/11 (32 dias). Em 31/03, começa em 28/02,
ou 29/02 no ano bissexto. O dia atual deriva do fuso configurado, nunca do relógio
do navegador. Os dois limites são recalculados a cada rodada; nada é apagado
quando um dia sai da janela.

O worker existente também executa o agendador, sem nova porta ou cron externo.
Há uma rodada ativa por destino e no máximo um dia pendente por destino. Cada
dia consulta todas as organizações descobertas e só publica após a conclusão de
todas elas. Lacunas são priorizadas, seguidas pela revisão dos outros dias. A
revisão diária de toda a janela detecta mudanças de planejamento; registros não
são somados entre versões. Uma rodada mensal não é uma transação única nem uma
promessa de versão global atômica da API: a publicação e sua versão são por dia.

O banco persiste configuração, próxima execução, revisão, rodada e vínculo com
as coletas. Locks e unicidades impedem rodadas duplicadas após reinício ou com
workers concorrentes. Se o serviço perder o horário, inicia uma rodada de
recuperação da janela atual, sem enfileirar cada disparo perdido. Se uma rodada
anterior ultrapassar o próximo horário diário, ao concluir eventual coleta em
andamento ela é encerrada como parcial (preservando todo o histórico) e o
agendador abre imediatamente a nova rodada com a janela atualizada, sem rodadas
concorrentes; eventual atraso permanece visível na cobertura.
**Sincronizar agora** participa da rodada em andamento, sem agendar uma cópia.

Falhas de uma unidade usam o orçamento HTTP já existente. O agendador pode
retomar um dia incompleto em até **três rodadas no total**, com espera de pelo
menos 15 minutos entre elas, preservando respostas concluídas e o total de
tentativas. Depois do limite, o dia fica falho; uma rodada diária futura faz
nova tentativa. Não há loop ilimitado. Problemas determinísticos de contrato
continuam visíveis e precisam ser corrigidos, não flexibilizados automaticamente.

A delegação é explícita e durável: o logout/expiração da sessão que configurou o
agendamento não o interrompe. O worker revalida usuário ativo e permissões atuais
do gestor em cada unidade e antes de publicar; revogação bloqueia a coleta.
Desativar ou salvar outra revisão invalida a rodada anterior. Uma chamada HTTP
já em trânsito pode terminar, mas não autoriza publicação após a desativação.
O histórico e as evidências continuam disponíveis.

O painel mostra janela, dias cobertos, dias atualizados no ciclo diário, próxima
rodada, falhas e detalhes por dia. Resposta vazia válida conta como cobertura;
erro não conta. **Completa** exige cobertura atualizada de todos os dias e todas
as organizações descobertas; **parcial** indica lacunas e **desatualizada** indica
cobertura existente sem atualização vigente. Uma nova descoberta de organizações
não pode ser satisfeita por conjuntos antigos menores. A disponibilidade da LG,
do token e do worker é pré-condição: cobertura é verificada, não garantida por
uma API externa indisponível. A última atualização de um dia não significa que
a rodada mensal inteira terminou.

### Contratos de gestão

- `GET /integrations/nfp/source-organizations`: consulta direta e limitada a
  `common/user-org` na LG; devolve somente códigos validados, únicos e ordenados.
  Exige `import.read` e ao menos um destino IAM ativo autorizado. Não retorna
  dados de produção, chaves ou metadados extras da resposta externa. Não cria
  organizações IAM, vínculos ou permissões. Falhas são explícitas, sem lista
  sintética nem fallback fixo. A tela carrega o catálogo ao abrir e permite
  atualização explícita; não dispara descoberta a cada polling de cobertura.
- `GET /integrations/nfp/synchronizations/organizations`: destinos autorizados
  por `import.read`.
- `GET /integrations/nfp/synchronizations/{organization_id}`: configuração e
  cobertura, com leitura segregada por IAM.
- `PUT /integrations/nfp/synchronizations/{organization_id}`: corpo estrito
  `{enabled, timezone, daily_time}`. Não aceita datas, token, URL ou lista externa.
- `POST /integrations/nfp/synchronizations/{organization_id}/run`: antecipação
  idempotente em relação à rodada ativa.

A API limitada de coleta por datas permanece para compatibilidade técnica,
diagnóstico e reprodução, sem formulário de coleta na importação de arquivos.
Na tela, **Organizações N-FP na API LG** mostra o catálogo externo. O seletor
**Destino interno de armazenamento** é separado: define o escopo IAM, não a
organização externa a consultar. Nomes sintéticos do ambiente local continuam
apenas nesse seletor interno; não representam códigos N-FP. Cada coleta descobre
novamente todas as organizações na LG, independentemente do catálogo visualizado.
As decisões de persistência estão na [ADR 0003](adr/0003-nfp-rolling-synchronization.md).

Para um downgrade funcional, pare os escritores e execute o rollback
`database/rollbacks/0045_create_nfp_synchronization.down.sql` antes
de etapas anteriores do catálogo (por exemplo 39/38/37). Ele desabilita as
delegações e a permissão nova sem excluir coletas, tabelas ou evidências. Não
salte diretamente para um rollback antigo com o catálogo 1.7.0 ativo. Restaurar
o catálogo/permissões após um rollback exige procedimento aprovado; não é feito
silenciosamente pelo coletor.

O worker mantém um advisory lock de sessão PostgreSQL para serializar a coleta,
sem manter transação aberta durante chamadas externas. Estado e tentativas são
persistidos antes das consultas; respostas válidas são confirmadas por unidade.
Morte do processo libera o lock e deixa a coleta retomável por outro worker.
Publicação, execução, registros do pipeline e buckets são uma transação única.

Somente todas as unidades válidas permitem publicação. Uma lista vazia válida
conclui a unidade sem registros; falha ou contagem incompatível não cria uma
execução com falsa cobertura completa. O schema específico aceita conjunto vazio;
a regra que rejeita arquivo manual vazio não foi flexibilizada.

## HTTP externo

Rotas fechadas: `GET /api/v1/common/user-org?format=json` e
`POST /api/v1/nfp/production-plan-rf-raw?format=json`. Autenticação Bearer apenas
no backend; não há `/enroll`, redirects, proxy implícito ou desativação de TLS.

Filtros explícitos e incluídos no fingerprint de cada unidade:

| Grupo | Valores |
| --- | --- |
| Seleção | `targetOrgId` descoberto; `fromDate=toDate` do dia |
| Escopo | `itemTypes=[F]`, `productTypes=[SET]`, `modeling=Current`, `bucketType=Daily` |
| Listas sem restrição | `marketCodes=[]`, `lineIds=[]`, `updateFlags=[]` |
| Strings sem restrição | `itemId`, `poSoTo`, `customer`, `productLineCode`, `targetId`, `salesModel`, `dueWeek`, `productType`: vazias |
| Defaults explícitos da origem | `sort=DEFAULT`, `qtyCheck=Remain`, `planType=PST`, `dateCheck=PST`, `lineSum=true`, `itemSum=false`, `shipToSum=false`, `mergedCheck=true` |

`planDate` retornado e `loadVerInfo` minimizado são registrados separadamente do
período solicitado. Horários externos permanecem sem conversão presumida de fuso.
O adaptador não implementa paginação suposta: envelope com continuação ou
`count != len(rows)` é recusado integralmente.

## Configuração e operação

Integração desabilitada por padrão. Configuração ausente/inválida não impede a
API principal de iniciar; a capability informa indisponibilidade apenas do N-FP.
O cliente HTTP `httpx` pertence aos requisitos de produção, não somente aos
requisitos de testes. A imagem backend precisa importar `app.main` e
`app.nfp_client` mesmo antes de habilitar uma coleta.
As mesmas variáveis precisam estar disponíveis no backend e no worker:

| Variável | Default / limite |
| --- | --- |
| `NFP_ENABLED` | `false` |
| `NFP_BASE_URL` | origem HTTPS sem caminho, query ou credencial |
| `NFP_TOKEN` | segredo de implantação; nunca arquivo versionado ou frontend |
| `NFP_HTTP_APPROVED_ORIGIN` | vazio; para HTTP, deve coincidir exatamente com a origem explicitamente autorizada pela TI |
| `NFP_MAX_DAYS` | 7; pode reduzir, não ampliar |
| `NFP_CONNECT_TIMEOUT` | 5 s; máximo 30 |
| `NFP_READ_TIMEOUT` | 60 s; máximo 120 |
| `NFP_ATTEMPT_DEADLINE` | 90 s totais; máximo 180 |
| `NFP_MAX_BYTES` | 10 MiB descompactados por resposta; pode reduzir |
| `NFP_ATTEMPTS` | 3 tentativas por unidade/rodada autorizada; pode reduzir |
| `NFP_RETRY_AFTER_LIMIT` | 60 s; máximo 300 |
| `NFP_COLLECTION_MAX_BYTES` | 128 MiB minimizados; máximo 512 MiB |
| `NFP_COLLECTION_MAX_ROWS` | 100.000; máximo 500.000 |

Os limites agregados bloqueiam a coleta, nunca truncam organizações ou registros.
`401` interrompe novas consultas; `403` falha a unidade. Rede, `429` e `5xx`
recebem backoff exponencial com jitter, até o orçamento persistido. `Retry-After`
acima do limite interrompe a rodada: não é ignorado nem reduzido para repetir antes.

Após aplicar migrations, execute sob supervisão, no diretório `backend`:

```bash
python -m app.nfp_worker
```

Esse processo é contínuo: consulta configurações/agendamento e fila a cada dois
segundos. O agendador só cria coletas em destinos habilitados pelo gestor.
`--once` processa no máximo uma coleta já reservada e termina, sem agendar;
não deve ser confundido com serviço permanente. Reinicie com política de restart
do supervisor e forneça o mesmo `DATABASE_URL` e `IMPORT_STORAGE_DIR` da API.
Não exponha nova porta. Para desativar, suspenda o worker e defina
`NFP_ENABLED=false`; importação manual e leitura dos resultados continuam disponíveis.

O Compose publica o serviço opcional `nfp-worker` no perfil `nfp`, com o mesmo
volume privado e a mesma imagem do backend, sem porta. A automação de deploy
reconhece esse escritor e bloqueia atualização enquanto ele estiver ativo.
Pare-o explicitamente antes de atualizar e reinicie-o somente após a release
confirmada. O `compose.json` privado gerado pela automação fixa a imagem do
worker ao mesmo build aprovado. Exemplo, usando esse arquivo da release:

```bash
docker compose --project-name synergia --env-file /dev/null --file /caminho/privado/da/release/compose.json --profile nfp up -d --no-deps nfp-worker
```

Não inicie esse perfil com `NFP_ENABLED=false`. Para suspendê-lo, use `stop
nfp-worker` com o mesmo projeto/arquivo. Não edite arquivos versionados para
injetar configuração. O encerramento durante uma consulta pode consumir uma
tentativa; a retomada usa o estado persistido e não reinicia o orçamento por crash.

## Artefatos, retomada e reprodução

Respostas minimizadas ficam em `IMPORT_STORAGE_DIR/accepted/N-FP/<coleta>/<sha256>.json`,
fora do diretório público, com arquivos 0600 e diretórios finais 0700. O hash
original é registrado, mas o corpo comercial completo não é retido. Comentários,
usuários externos e colunas sem necessidade operacional são removidos.
Manifesto aceito e artefatos do pipeline usam o armazenamento de importação existente.

Não excluir artefatos referenciados enquanto a coleta, execução ou evidência
precisar ser reproduzida. A retenção segue a política do armazenamento de importação;
nenhum job novo apaga dados automaticamente. O inventário do backup existente
inclui respostas das unidades concluídas, inclusive de coletas incompletas,
no mesmo formato de bundle de entradas aceitas; o dump inclui o controle persistido.
Não colocar esse diretório em Git, volume web público ou evidência de PR.

Uma retomada autorizada reutiliza a lista original e respostas concluídas, abre
novo orçamento limitado para unidades faltantes e mantém o total histórico de
tentativas. Credencial/serviço devem ser corrigidos antes de retomar. Mudança de
versão, contrato ou artefato exige nova coleta/investigação, não mistura silenciosa.

Reprodução usa as referências persistidas e verifica SHA-256 antes de adaptar e
reconciliar, sem consulta externa. Resultado idêntico reutiliza a publicação, sem
duplicar dados operacionais. Não constitui consulta histórica a uma versão do N-FP.

## Validação corporativa e acompanhamento contínuo

Ver [relatório sanitizado e capturas sintéticas](evidence/issue-234/README.md)
para a matriz de critérios de aceite, os testes automatizados, a validação
autorizada pela interface conectada à API LG e os limites operacionais.

Testes automatizados no repositório são sintéticos e nunca contêm credenciais,
tokens ou respostas comerciais reais. Em ambiente corporativo na rede LG, o
acompanhamento operacional contínuo continua sujeito à disponibilidade da API
externa, validade do token configurado na implantação e supervisão do
`nfp-worker`. Não publicar dados reais, tokens ou planilhas no repositório.
