# PoC de RPA do N-FP

Atualizado em 30/11/2026. A PoC extrai o **Production Plan [R+F]** pelo portal corporativo e salva os resultados localmente. O modo individual gera um XLSX por consulta. O modo em lote percorre as plantas disponíveis e gera `production_plan_unificado.json` a partir dos arquivos da rodada.

## Fluxo implementado

| Etapa | O que o executor faz |
| --- | --- |
| Autenticação | O executor abre o Chromium do Playwright e aguarda o operador concluir o SSO e o OTP. Em estações com o auxiliar local `RPA/NFP/linux.cjs`, seus módulos e o `RPA/.env` configurado, o comando usa o login assistido da estação. |
| Navegação | Abre **My System → N-FP (GERP) → Analysis → Production Plan [R+F]**. Confirma o destino pela rota do relatório e pelos controles de consulta. |
| Seleção | A execução individual trabalha com códigos `NW` numéricos. Em `--todas`, o executor lê as opções elegíveis do filtro **Plant**, incluindo códigos alfanuméricos que começam com `N`. O período e os demais filtros seguem os valores exibidos no relatório. |
| Consulta e download | Confirma a plant selecionada, aciona **Search** e espera o carregamento ou a transição do botão **Download** antes de salvar o XLSX. |
| Consolidação | `RPA/NFP/consolidar.py` verifica a estrutura e as datas das planilhas, consolida os arquivos da rodada e registra a origem de cada linha no JSON. |

## Executar a PoC

Na raiz do repositório, use a versão de Node indicada em `web/.nvmrc`, uma sessão gráfica e acesso autorizado ao portal pela rede corporativa ou VPN. Instale o Chromium correspondente ao Playwright do projeto.

```bash
npm ci --prefix web
node web/node_modules/playwright/cli.js install chromium
```

O lote e a conversão manual usam Python 3.12 com `openpyxl`. Em Linux, instale as dependências do ambiente compartilhado.

```bash
python3.12 -m venv RPA/.venv
RPA/.venv/bin/python -m pip install -r RPA/requirements.txt
```

No Windows, para a coleta com SSO no navegador, instale o leitor de planilhas no ambiente local.

```powershell
py -3.12 -m venv RPA/.venv
.\RPA\.venv\Scripts\python.exe -m pip install openpyxl==3.1.5
```

O executor prioriza `NFP_PYTHON`, depois o Python de `RPA/.venv` e, por fim, o Python do sistema. Execute o mesmo comando em qualquer estação preparada. Quando solicitado, conclua o SSO e o OTP na janela aberta.

```bash
node RPA/NFP/exportar.cjs --nwm4
node RPA/NFP/exportar.cjs --todas
```

`--nw4` equivale a `--nwm4`. Sem argumento, o executor consulta a **NW1**. Os XLSX ficam em `RPA/NFP/downloads/`, em uma subpasta exclusiva por execução. Em lote, a pasta `lote-*` contém os XLSX e o JSON consolidado. Se uma exportação falhar, os arquivos já recebidos permanecem disponíveis para diagnóstico.

Para converter arquivos de uma rodada já concluída, passe explicitamente os caminhos dos XLSX. Substitua `<execução>` pela pasta real e use o Python com `openpyxl` instalado.

```bash
RPA/.venv/bin/python RPA/NFP/consolidar.py \
  'RPA/NFP/downloads/<execução>/Production_Plan_NW1.xlsx' \
  --output RPA/NFP/downloads/production_plan_unificado.json
```

## Validação e contrato de saída

- A plant solicitada no filtro e a plant declarada na planilha são registradas separadamente. A proveniência inclui o SHA-256 do XLSX, o identificador da fonte e a linha de origem.
- As quantidades por dia usam as datas `MM/DD` do cabeçalho. Dias vazios são omitidos do mapa de quantidades, e zeros explícitos são preservados.
- Registros repetidos com a mesma chave `Plant` e `Target ID` e quantidades iguais guardam as proveniências adicionais. Quantidades conflitantes interrompem a consolidação.
- O conversor exclui os subtotais que correspondem ao padrão de fórmula reconhecido. O resultado vem como `review_required` quando a planilha com detalhes não contém a plant solicitada ou quando uma fórmula de subtotal excluída contém `null:null`.

## Evidências e próximos passos

O piloto real anterior abriu o relatório e baixou XLSX. A planilha da consulta NW5 incluía linhas de outras plantas. A homologação ainda precisa confrontar a grade com o XLSX para o mesmo filtro e confirmar a cobertura por planta e a interpretação dos subtotais.

Em 30/11/2026, a execução corporativa em Linux com `node RPA/NFP/exportar.cjs --todas` descobriu 19 plantas, baixou 19 XLSX e consolidou 5.658 registros. O resultado ficou como `review_required` pela ausência da planta solicitada em dois arquivos e pelo alerta de fórmula de subtotal. A automação de coleta foi exercitada com o auxiliar de SSO disponível naquela estação. A equivalência dos valores com a API segue em validação.

```bash
node --test RPA/NFP/navigation.test.cjs RPA/NFP/export.test.cjs
```

Mantenha arquivos operacionais, credenciais, capturas reais e diagnósticos no ambiente autorizado.
