# ADR 0003: sincronização N-FP com janela móvel e delegação do gestor

- **Estado:** implementada; ativação corporativa depende da configuração do gestor
- **Data:** 26/11/2026
- **Referências:** issue #234; [contrato N-FP](../nfp-api-integration.md)

## Contexto

A coleta manual por datas validou o transporte N-FP, mas não mantém cobertura
mensal sem intervenção diária. A interface de importação deve continuar dedicada
a arquivos. O planejamento pode mudar retroativamente e nenhuma organização
externa deve conceder permissões IAM internas.

## Alternativas consideradas

- Cron externo com datas e credencial no comando: rejeitado por duplicar estado,
  dificultar gestão pela aplicação e ampliar exposição do token.
- Renovar somente o dia atual: rejeitado porque ignora revisões e lacunas antigas.
- Coleta mensal única: rejeitada por ampliar indisponibilidade, escopo de retomada
  e pressão sobre a API, além de ultrapassar o limite de sete dias do contrato.

## Decisão

Persistir configuração por IAM e rodadas no PostgreSQL. O worker existente
agenda diariamente uma janela de um mês-calendário, inclusive, e delega cada dia
ao coletor já validado. Publicação atômica por dia, após todas as organizações;
não há atomicidade ou versão global implícita entre dias. Unicidades e locks
impedem duplicação. Respostas vazias válidas contam como cobertura.

O gestor delega explicitamente o trabalho ao habilitá-lo. Não se armazena novo
JWT nem se cria usuário técnico com permissões superiores. A sessão original
serve apenas à proveniência; atividade e permissões atuais do gestor continuam
sendo revalidadas, independentemente de logout. Pausa ou mudança da revisão
invalida a publicação de trabalhos antigos. O token LG fica na implantação.

## Consequências

O serviço precisa permanecer supervisionado e ter conectividade LG. A carga
inicial pode envolver até 32 dias vezes o número de organizações e não é
instantânea. Somente um dia por destino fica pendente; falhas têm até três
rodadas com backoff persistido. Histórico não é apagado nem somado entre versões.
O painel distingue cobertura parcial, completa e desatualizada e expõe lacunas.
Não exige novo serviço, porta, dependência de scheduler ou acesso ao navegador.
