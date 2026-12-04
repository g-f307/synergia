# Relatórios por e-mail — fundação da #254

## Estado da implementação

Esta entrega cobre os blocos 1–5: contratos/persistência, adaptador HTTP LG,
consolidação por período, template v16 e associação à fila existente. Não
entrega agendador nem rotas/telas de gestão de rotinas. Reservar não envia:
o preparo explícito materializa o pacote e o worker processa a fila. Consulte
[consolidação, template e operação](report-email-periodic.md).

## Contrato e autorização

`report-email-routine@1.0.0` identifica uma configuração por organização IAM.
`ReportEmailRepository.save` exige simultaneamente `report.schedule.manage`,
`report.read`, `report.generate` e `report.export` na organização. Revalida
usuário, organização e permissões no banco. Destinatários devem estar ativos
no cadastro `report_email_recipients` dessa organização: um domínio permitido
não basta. O cadastro não possui interface administrativa nesta etapa.

To e CC são normalizados e deduplicados; To prevalece sobre CC. Deve restar
ao menos um endereço distinto em cada campo, com até 20 no total. Rotinas
começam desabilitadas. Frequências diária e semanal aceitam horário HH:MM e
fuso IANA; dias semanais usam segunda=0 e domingo=6. Histórico: 1–366 dias,
padrão 7. Defasagem: 1–168 horas, padrão 48. Exportações iniciais: CSV e JSON.
Filtros seguem os relatórios existentes, sem datas livres na configuração.

O período reservado compreende dias locais completos `[D-N, D)`, com limites
UTC persistidos. A seleção usa `updated_at`, não data de produção.
O repositório permite testar uma reserva manual idempotente por request UUID;
`ReportEmailPipeline.prepare_pending` consome as reservas existentes, sem criar
novos horários agendados.

Editar exige a revisão esperada e gera uma revisão imutável. Edições
concorrentes desatualizadas retornam conflito. Ocorrências antigas em
`queued`, `generating` ou `ready` são canceladas; transmissões em andamento
não são consideradas desfeitas. Uma ocorrência ativa por rotina impede
concorrência e inclui `uncertain`. A trilha imutável espelha eventos mínimos
em `identity_access_events`, aproveitando a auditoria/exportação existentes
sem copiar corpo, destinatários ou anexos para essa trilha.

## Configuração do provedor HTTP

Configurar no ambiente privado do worker, fora do Git. Compose repassa as
variáveis; nenhuma URL corporativa ou conta real é fornecida como padrão.

```dotenv
EMAIL_DELIVERY_ENABLED=true
EMAIL_PROVIDER=lg_email_api
EMAIL_LG_API_ENDPOINT=https://email-api.example.invalid/SMTP
EMAIL_LG_API_ALLOWED_ENDPOINTS=https://email-api.example.invalid/SMTP
EMAIL_LG_API_ALLOWED_RECIPIENTS=team@example.invalid,manager@example.invalid
EMAIL_LG_API_DEFAULT_CC=manager@example.invalid
EMAIL_LG_API_ALLOW_HTTP=false
EMAIL_LG_API_TIMEOUT_SECONDS=20
```

Os valores acima são fictícios. Preservar também as configurações comuns do
worker, remetente e banco descritas no [guia de notificações](email-notifications.md).
Habilitar HTTP sem TLS somente com autorização da infraestrutura e opt-in
explícito. HTTPS verifica certificados. A URL deve corresponder exatamente à
allowlist e usar `/SMTP`, sem credenciais, query ou fragmento. Não há descoberta
de endpoint, proxy automático, redirect nem retry HTTP.

`default_cc` é obrigatório para as notificações existentes, que ainda não têm
CC próprio. Se todo CC coincidir com To, o envio é recusado. A allowlist do
provedor é uma segunda barreira, não substitui a autorização organizacional.

O POST multipart contém `Subject`, `Body`, `To`, `CC` e campos `Files`
repetidos. Anexos são bytes imutáveis CSV/JSON, com nome seguro, SHA-256,
máximo de 5 MiB por arquivo e 10 MiB somados. Não se aceitam caminhos locais.
O worker carrega pacotes imutáveis de relatórios e revalida autorização antes
da transmissão. Não fabrica notificações para representar relatórios.

HTTP 200 registra aceitação, não comprova inbox. A referência
`lg-email-<delivery_uuid>` é local e não representa idempotência do serviço LG.
Falha de conexão anterior ao envio pode seguir retry limitado da fila. Depois
de possível transmissão, timeout, redirect, 5xx ou erro de finalização
produzem `lg_email_confirmation_unknown`, sem reenvio automático. Leases
expirados de entregas LG também exigem reconciliação.

O CLI legado `scripts/reconcile_smtp_delivery.py` aceita entregas LG:
`provider_log` comprova aceitação ou não aceitação; confirmação do destinatário
só comprova aceitação. Manter workers parados durante a reconciliação e seguir
o procedimento do [guia SMTP](smtp-email-provider.md). Nunca concluir
`not_accepted` somente porque a mensagem não apareceu na caixa.

## Migração e verificação

A migration `0047` publica o catálogo de permissões `1.8.0`, cinco tabelas,
índices, constraints de escopo e histórico imutável. A `0048` adiciona o modo
periódico ao relatório e os pacotes/anexos privados imutáveis, vinculando-os à
fila. Provisionar novamente os
grants de runtime após migrar, pelo procedimento de menor privilégio existente.
O rollback recusa histórico e exige tabelas vazias; com dados, desabilitar o
provedor e preservar a migration, sem apagar a trilha para voltar a aplicação.

Testes específicos: `test_report_email_foundation.py`,
`test_report_email_persistence.py`, `test_lg_email_provider.py` e
`test_lg_email_queue_persistence.py`. Os dois testes de persistência exigem
PostgreSQL descartável. Os ensaios de HTTP usam servidor loopback ou transporte
simulado e não enviam mensagens reais. Homologação corporativa com anexos é
uma etapa posterior, autorizada, não comprovada por esses testes.

### Resultado histórico dos blocos 1 e 2

- Backend sem integração: 2.671 testes aprovados e 16 subtestes aprovados.
  Três testes de bytes reproduzíveis de XLSX foram excluídos da última rodada
  após reproduzir as mesmas falhas na `main`, sem mudanças desta entrega.
- Testes específicos de contratos/transporte/auditoria: 92 aprovados.
- PostgreSQL 16: fila SMTP/LG, persistência, idempotência concorrente,
  revogação de permissões, migrações, rollback e menor privilégio verificados.
  Os 47 testes de fila/persistência passaram; após atualizar a expectativa de
  duas novas tabelas append-only, os dois testes de roles também passaram.
  Os quatro testes finais de baseline/rollback passaram.
- Editor Angular: 15 testes aprovados em Chromium headless; compilação
  TypeScript da aplicação e dos testes aprovada. Ruff e `git diff --check`
  aprovados.
- A auditoria documental ampla não passou: faltam índices/entrypoint globais
  e há links históricos inválidos fora desta entrega. Não foi criada uma
  governança global nem um `AGENTS.md` versionado para contornar esse resultado.

O banco descartável daquela rodada foi removido ao terminar. Os containers da aplicação e
as configurações privadas permaneceram intactos. Não houve envio corporativo,
commit, push ou criação de PR nesta etapa.
