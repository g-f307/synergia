# PoC de extração do Production Plan [R+F] do N-FP

A PoC roda localmente e avalia a obtenção do plano de produção pelo portal corporativo. O operador autentica a sessão no Chrome. O executor usa Node.js e Playwright para abrir o N-FP e exportar a consulta. O modo em lote usa Python e `openpyxl` para validar e consolidar os arquivos.

## Fluxo

1. Abrir o SSO no Chrome, concluir a autenticação manual e aguardar os controles do portal autenticado.
2. Localizar **My System**, escolher **N-FP (GERP)** e abrir **Analysis → Production Plan [R+F]**.
3. Selecionar a plant no filtro. No modo `--todas`, descobrir sequencialmente as opções elegíveis exibidas pelo seletor e percorrê-las. As datas e os demais filtros seguem os valores da tela.
4. Clicar em **Search** e aguardar o carregamento ou a transição de disponibilidade de **Download** antes de solicitar o XLSX.
5. No modo em lote, validar os arquivos da rodada e gerar `production_plan_unificado.json` após a última exportação.

## Execução

Execute na raiz do repositório com a versão de Node de `web/.nvmrc`, Chrome instalado e acesso autorizado ao portal. Instale as dependências com `npm ci --prefix web`. O lote e o teste integrado também precisam de Python com `openpyxl`. Se necessário, use `NFP_PYTHON` para apontar para o executável desse ambiente.

```bash
node RPA/NFP/exportar.cjs --nwm4
node RPA/NFP/exportar.cjs --todas
node --test RPA/NFP/navigation.test.cjs RPA/NFP/export.test.cjs
```

`--nw4` equivale a `--nwm4`. Sem argumento, o executor consulta NW1. As exportações são guardadas em subpastas exclusivas em `RPA/NFP/downloads/`. A execução cria `lote-*` no modo `--todas`. Se uma etapa do lote falhar, os XLSX já baixados ficam disponíveis para diagnóstico.

Para validar arquivos já exportados, passe explicitamente os caminhos pertencentes à mesma rodada.

```bash
python3 RPA/NFP/consolidar.py \
  'RPA/NFP/downloads/<execução>/Production_Plan_NW1.xlsx' \
  --output RPA/NFP/downloads/production_plan_unificado.json
```

## Contrato da consolidação

- Cada fonte registra o SHA-256, a plant consultada e as plantas declaradas nas linhas. A plant consultada e a plant da linha são valores distintos.
- Cada registro identifica a linha de origem e preserva o `Target ID` e as quantidades diárias. O cabeçalho usa `MM/DD`. Células vazias são omitidas do mapa de quantidades e zeros explícitos são preservados.
- Repetições de `Plant` e `Target ID` com quantidades iguais geram um registro com proveniências adicionais. Quantidades conflitantes interrompem a consolidação.
- A validação exclui subtotais pelo padrão de fórmula. Se a planilha tiver subtotais com referência `null:null` ou registros sem a plant consultada, a saída sinaliza `review_required` para conferência.

## Evidências e limites

Os testes sintéticos cobrem a confirmação da sessão no portal, as variações de navegação, a seleção da plant, a espera da busca, o download e a consolidação em lote. O piloto local já alcançou o relatório e baixou arquivos reais. A homologação funcional ainda precisa comparar a grade e o XLSX para o mesmo filtro, confirmar a relação entre a plant solicitada e as plantas retornadas e validar os subtotais com o responsável pelos dados.

Credenciais, capturas reais, HTML de sessão, diagnósticos e arquivos operacionais ficam no ambiente local. A PoC tem como escopo a extração e a validação local. Um conector para o Synergia depende de uma decisão posterior de arquitetura e homologação.
