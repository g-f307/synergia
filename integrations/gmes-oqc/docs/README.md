# Coleta e exportação GMES/OQC

O coletor transforma a planilha **Total Decision** do GMES 2.0 em um JSON local no Fedora. Ele usa Python, Chromium via Playwright e openpyxl. O acesso depende da rede da LG e de uma conta autorizada a consultar e exportar.

## Como a coleta funciona

| Etapa | Comportamento |
| --- | --- |
| Acesso | Abre `GMES_URL` e usa `GMES_USER_ID` e `GMES_PASSWORD` para preencher o formulário do portal. O coletor bloqueia requisições que incluam um parâmetro `password` na URL. |
| Navegação | Abre **OQC**, acompanha a nova aba quando ela aparece e entra em **OQC Management → Total Decision → Total Decision**. |
| Consulta | Seleciona **Organization = ALL** entre as opções disponíveis para a conta. Usa o período que o portal apresenta no formulário e aciona **Search**. Aguarda a resposta da pesquisa e confere se a tela mostra a mesma contagem. |
| Exportação | Aciona o botão de Excel da aba, aguarda o download e verifica a integridade do XLSX. |
| Conversão | Lê os valores de todas as abas, preservando a ordem de linhas e colunas, os cabeçalhos repetidos e a linha de totais. |
| Publicação | Grava o JSON completo em um arquivo temporário, substitui `downloads/total-decision.json` e limpa os arquivos temporários. |

## Dados extraídos

A origem é o XLSX que o portal exporta para os filtros aplicados. As linhas são representadas por arrays, de modo que a posição de cada valor identifica sua coluna mesmo quando há cabeçalhos iguais. Células vazias viram `null`. Números e booleanos mantêm seus tipos. Datas e horários lidos como valores do Excel viram strings ISO 8601, sem atribuir um fuso horário ao valor da célula. Intervalos de tempo viram strings.

No layout verificado de **Total Decision**, as duas primeiras linhas contêm os cabeçalhos, a terceira contém o total e os registros começam na quarta. A contagem de `searched_rows` vem da consulta, por isso é distinta da quantidade de linhas de uma aba. O [contrato do adaptador](../../../docs/total-decision-adapter.md) descreve como a ingestão do Synergia normaliza o XLSX. O JSON deste coletor representa os valores brutos da exportação.

## Resultado

O resultado fica em `integrations/gmes-oqc/downloads/total-decision.json`. Exemplo compacto com dados sintéticos:

```json
{
  "collected_at": "2026-12-01T17:00:00+00:00",
  "organization": "ALL",
  "searched_rows": 1,
  "sheets": [
    {
      "name": "Sheet1",
      "rows": [
        ["Identificação", "Inspeção", null],
        ["WO Name", "Quantidade", "Data"],
        ["Total", 0, null],
        ["000123", 0, "2026-12-01"]
      ]
    }
  ]
}
```

`collected_at` registra quando o arquivo foi gerado, em UTC. A cada sucesso, o coletor atualiza o mesmo caminho. Se houver falha de acesso, pesquisa, download ou conversão, a execução termina com código diferente de zero e preserva o JSON anterior.

## Operação e validação

1. Prepare o ambiente conforme o [README da integração](../README.md) e configure o `.env` local com os dados da conta autorizada.
2. Execute `python collect.py`. Compare o total informado no terminal com a contagem exibida pelo portal para os mesmos filtros.
3. Abra o JSON local e confira `searched_rows`, o nome das abas e uma linha da exportação. Em uma segunda execução, confira o novo `collected_at` no mesmo arquivo.
4. Execute `python -m unittest -v test_collect.py` para testar a conversão, a substituição do JSON e o tratamento de um XLSX inválido com dados sintéticos.

O `.env` e a pasta `downloads/` ficam fora do Git e do contexto das imagens Docker do Synergia. O JSON pode conter dados corporativos. Use-o no ambiente autorizado para a coleta.

O fluxo de coleta foi validado pelo acesso direto ao GMES 2.0 no Chromium do Fedora. A integração com o botão, a API e o pipeline do Synergia é acompanhada na [issue #249](https://github.com/g-f307/synergia/issues/249).
