# Relatórios por e-mail — blocos 3, 4 e 5 da #254

## Estado e limites

Implementado: geração consistente por período, template v16 de 800 px e envio
dos pacotes pela fila/worker existente. Os métodos internos não equivalem a
uma jornada web pronta. Agendador, CRUD/ativação pela API e interface de rotinas
continuam pendentes. Nenhum horário novo é calculado pelo código desta etapa.

## Consolidação e contrato

`periodic-report@1.0.0` reutiliza `reports`, `report_versions` e
`report_artifacts`. `generation_mode=periodic` tem `execution_id=null`; o modo
`execution` mantém a execução obrigatória. Cada ocorrência materializa um
relatório com versão 1 por tipo selecionado, sem associar uma execução arbitrária.
O catálogo, leitura da versão exata e exportação existentes continuam protegidos
pelas permissões e escopo IAM. O cliente Angular deixa de criar link de execução
quando ela não existe e usa a execução contribuinte de cada linha na navegação.

A seleção reutiliza `workorder_snapshot_query(view=current)`: uma versão atual
por IAM/número de Workorder, sem somar reimportações. O período `[início,fim)`
incide no `updated_at` da entidade principal: Workorder no consolidado, decisão
no OQC. Selecionar a versão atual vem antes do corte temporal; uma versão antiga
não é ressuscitada se a atual saiu da janela. Isso não reconstrói estado histórico.
Lotes, seriais e pendências respeitam o corte de referência persistido.

OQC seleciona a decisão atual por Workorder/lote/serial e uma pendência de
contexto, sem multiplicar decisões pelo número de pendências relacionadas.
Lotes distintos usam a chave Workorder/lote. Quantidades e nulos são preservados;
contagem de registros não é soma de quantidades. Há limite de 10.000 registros
por tipo e timeout SQL local de 30 segundos.

Um único snapshot PostgreSQL `REPEATABLE READ` inclui os tipos selecionados,
suas versões, bytes CSV/JSON, HTML e entrega. Todos são publicados na mesma
transação: falhar no segundo tipo não deixa o primeiro enfileirado. Geração
concorrente da mesma ocorrência é idempotente; conflito de serialização só é
repetido antes de qualquer transmissão, até três vezes.

O campo `data.periodic` registra base `updated_at`, período UTC, fuso, revisão,
ocorrência, execuções contribuintes, cobertura, atualização e avisos. A cobertura
usa `derive_workorder_data_coverage`, incluindo proveniência e contrato do
pipeline; estado técnico `completed` sozinho não significa dados completos.
Atualização usa o instante de importação persistido dos arquivos contribuintes,
considerando a fonte/entidade limitante mais antiga. Isso é evidência de ingestão,
não prova da data de atualização do sistema externo. Proveniência ausente ou
incompatível deixa cobertura/atualização desconhecidas; geração do arquivo não
é usada como atualização da fonte.

`empty_policy=skip` ignora somente quando todos os tipos estão vazios.
`send_empty` conserva arquivos estruturados com metadados e aviso; ainda respeita
a política de cobertura. `incomplete_policy=block` bloqueia cobertura parcial,
desconhecida ou desatualização. `send_with_warning` exige decisão explícita e
preserva os avisos no HTML, texto simples e anexos. CSV vazio contém uma linha
de metadados, e células textuais continuam protegidas contra fórmulas.

## Template, artefatos e prévia

`report-email-v16@1.0.0` usa o renderizador único `report_email_rendering.py`,
HTML versionado e dois PNG locais em `backend/app/report_email_assets`.
O manifesto registra os hashes dos assets e da referência aprovada. Imagens
são incorporadas por data URI, com fonte de sistema e fundo vinho de fallback.
Conteúdo dinâmico é escapado; a configuração da rotina não aceita HTML/CSS.

Os cartões exibem contagens disponíveis, não valores ilustrativos da referência.
Período, organização, atualização, limitações, nomes, tamanhos e hashes dos
anexos vêm dos snapshots. Links apontam para `/reports/{id}?version={version}`
na base pública configurada, sem token público de download. O renderizador
rejeita um conjunto com organizações ou períodos diferentes.

Gerar exemplo exclusivamente sintético, sem banco, provedor ou arquivo real:

```bash
backend/.venv/bin/python scripts/render_report_email_example.py --output /caminho/novo/preview.html
```

O diretório de saída deve existir e o arquivo não pode existir. `--long-name`
exercita texto extenso. A fixture `data/synthetic/report_email_preview.json`
não representa resultado real. Renderizar uma prévia não envia mensagem.

## Worker e configuração

Além da [configuração do provedor](report-email-foundation.md), o ambiente
privado pode habilitar o preparo no worker finito já existente:

```dotenv
EMAIL_REPORT_PREPARATION_ENABLED=true
EMAIL_REPORT_PUBLIC_BASE_URL=https://app.example.invalid
```

Base acima fictícia: substituir pela URL pública aprovada do Synergia. Não usar
endpoint da API de e-mail, URL recebida do usuário ou credenciais nessa base.
Com `EMAIL_DELIVERY_ENABLED=false`, não há preparo nem transmissão. Com o canal
habilitado e o preparo desabilitado, o worker ainda processa pacotes já na fila;
pausar uma rotina ou desabilitar o canal é o controle de interrupção de envios.

Comando oficial, no ambiente privado configurado, pode transmitir mensagens:

```bash
backend/.venv/bin/python scripts/process_email_notifications.py
```

O processo termina após o lote. Não é serviço contínuo nem scheduler. O Compose
repassa as variáveis ao worker; não foi adicionada porta pública e o container
local em execução não é alterado por um checkout. Não executar o comando acima
com provedor real em CI ou como teste de saúde.

Bloqueio/falha de preparo entra no contador de falhas e no exit code 1 do
worker, mesmo sem haver entrega para transmitir. Uma geração bloqueada não
é registrada como rodada operacional bem-sucedida sem ressalva.

`ReportEmailPipeline.prepare` também pode ser chamado diretamente por um
serviço autorizado para uma ocorrência reservada. Não basta passar UUIDs: o
pedido, delegação, usuário ativo, IAM, revisão, rotina habilitada e destinatários
cadastrados são revalidados na geração, no claim e na decisão anterior ao envio.
O limite de cancelamento é o commit de `send_authorized`: a partir desse ponto
não há garantia de recolher a mensagem, e não se mantém transação aberta durante
o POST. Um nome com chaves não é interpretado como template de notificação.

## Persistência, falhas e recuperação

A migration `0048` acrescenta constraints de origem/escopo, duas tabelas privadas
append-only (`report_email_packages`, `report_email_attachments`) e vínculo
exclusivo entre entrega e ocorrência. Anexos persistem os bytes exatos, MIME,
nome seguro e SHA-256 validado pelo banco. Limites: 5 MiB por anexo, 10 MiB no
conjunto e 256 KiB de HTML. Não são aceitos caminhos ou URLs de arquivos externos.
Reaplicar os grants pelo procedimento de menor privilégio após migrar.

O estado de `email_deliveries` é a autoridade sobre aceitação/incerteza, inclusive
quando atualizado pelo CLI de reconciliação existente. `sent` é apresentado como
aceito pelo serviço, não entregue à caixa. Crash/lease expirado, 5xx ou erro
após possível transmissão ficam incertos, sem retry automático. A ocorrência
incerta impede nova emissão da rotina. Evidência de não aceitação pode autorizar
retry mantendo os mesmos bytes; aceitar por reconciliação não faz outro POST.

Falha no preparo registra código seguro e estado terminal da ocorrência, sem
deixar anexos parciais. A nova tentativa deve ser explícita e criar outra
ocorrência; não há repetição silenciosa a cada tick. Logs e trilha de auditoria
registram IDs, revisão, template, hashes/tamanhos e tentativas, sem corpo,
destinatários, células ou resposta bruta do provedor.

Rollback `0048` exige ausência de histórico periódico; havendo histórico, manter
o schema, pausar rotinas e desabilitar preparo/canal conforme o caso. Não apagar
pacotes incertos para viabilizar reversão. Reverter `0048` antes de `0047`.

## Verificação e itens pendentes

Comandos, resultados, limitações e capturas sintéticas estão no
[registro de verificação](evidence/issue-254/validation-blocks-3-5.md).

Testes: `test_report_email_pipeline.py`, `test_report_email_rendering.py`,
regressões de relatórios, fila SMTP/LG, migrações, grants, componentes de
relatórios e notificações. Dados são sintéticos e os testes HTTP não usam a LG.
Homologar novamente o fluxo integrado na rede LG com autorização antes de
afirmar recebimento real de seus anexos. API/UI de rotinas, scheduler, retomada
de horários e seus E2E continuam pertencendo aos blocos seguintes.
