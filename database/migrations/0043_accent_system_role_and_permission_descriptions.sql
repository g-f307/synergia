-- Issue #203: Corrigir acentuação das descrições sistêmicas padrão de papéis
-- e permissões sem alterar textos personalizados pelo usuário nem reescrever
-- migrations publicadas (0015 e 0037 permanecem imutáveis).

UPDATE synergia.roles
SET description = 'Administração de identidade e acesso'
WHERE normalized_key = 'admin'
  AND description = 'Administracao de identidade e acesso';

UPDATE synergia.roles
SET description = 'Supervisão operacional'
WHERE normalized_key = 'gestor'
  AND description = 'Supervisao operacional';

UPDATE synergia.roles
SET description = 'Investigação e auditoria operacional'
WHERE normalized_key = 'analista'
  AND description = 'Investigacao e auditoria operacional';

UPDATE synergia.roles
SET description = 'Importação e acompanhamento operacional'
WHERE normalized_key = 'operador'
  AND description = 'Importacao e acompanhamento operacional';

UPDATE synergia.permissions
SET description = 'Consultar execuções'
WHERE normalized_key = 'execution.read'
  AND description = 'Consultar execucoes';

UPDATE synergia.permissions
SET description = 'Consultar pendências'
WHERE normalized_key = 'pending.read'
  AND description = 'Consultar pendencias';

UPDATE synergia.permissions
SET description = 'Iniciar importação'
WHERE normalized_key = 'import.create'
  AND description = 'Iniciar importacao';

UPDATE synergia.permissions
SET description = 'Acompanhar importação'
WHERE normalized_key = 'import.read'
  AND description = 'Acompanhar importacao';

UPDATE synergia.permissions
SET description = 'Baixar evidências'
WHERE normalized_key = 'artifact.export'
  AND description = 'Baixar evidencias';

UPDATE synergia.permissions
SET description = 'Exportar relatórios'
WHERE normalized_key = 'report.export'
  AND description = 'Exportar relatorios';

UPDATE synergia.permissions
SET description = 'Revogar sessões de terceiros'
WHERE normalized_key = 'session.revoke.any'
  AND description = 'Revogar sessoes de terceiros';

UPDATE synergia.permissions
SET description = 'Revogar a própria sessão'
WHERE normalized_key = 'session.revoke.own'
  AND description = 'Revogar a propria sessao';

UPDATE synergia.permissions
SET description = 'Ler assistência informativa de IA'
WHERE normalized_key = 'ai.assistance.read'
  AND description = 'Ler assistencia informativa de IA';

UPDATE synergia.permissions
SET description = 'Solicitar assistência informativa de IA'
WHERE normalized_key = 'ai.assistance.generate'
  AND description = 'Solicitar assistencia informativa de IA';
