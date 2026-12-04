# ADR 0004 — Rotinas versionadas e transporte HTTP de e-mail

Status: aceito para os blocos 1–5 da #254; scheduler e gestão web pendentes.

## Contexto

A fila de e-mail existente entrega notificações. Relatórios periódicos precisam
de configuração, autorização organizacional, revisão e período imutáveis, sem
fabricar notificações para representar relatórios. O provedor LG expõe POST
multipart, não SMTP de rede, e não oferece contrato de idempotência remota.

## Decisão

Separar rotinas, revisões, ocorrências e trilha de eventos. Usar autorização
conjunta de gestão/leitura/geração/exportação e cadastro de destinatários por
organização. Reservar períodos UTC derivados de dias completos no fuso IANA.
Usar revisão esperada para edição, chave de requisição para idempotência e
unicidade parcial para impedir duas ocorrências ativas da mesma rotina.

Adicionar `lg_email_api` à abstração de provedores existente. Transportar apenas
bytes de anexos validados; não abrir arquivos indicados pelo usuário. Fixar
allowlist de endpoint e destinatários, CC obrigatório e HTTPS por padrão.
Classificar possível transmissão sem confirmação como resultado incerto,
exigindo reconciliação antes de reenviar. Preservar SMTP e captura local.

## Consequências

O modo periódico usa as tabelas de relatórios existentes, com execução nula
explicitamente identificada por `generation_mode=periodic`. Versões por execução
mantêm sua origem obrigatória. Pacotes e anexos privados são imutáveis e entram
na mesma transação de geração, antes da transmissão desacoplada. Selecionar o
Workorder atual antes do período evita somar versões ou reconstruir uma história
que o armazenamento não preserva. Consulte [o contrato periódico](../report-email-periodic.md).

A migration é aditiva, mas o rollback não pode apagar histórico. A fundação não
ativa uma agenda: snapshots, template e fila já estão associados; agendamento
e gestão web permanecem blocos separados. A referência local da
entrega não evita duplicação remota por conta própria. A operação deve manter
procedimentos de reconciliação e autorização corporativa de destinatários.

Detalhes operacionais: [fundação](../report-email-foundation.md).
