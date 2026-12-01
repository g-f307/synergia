# Coleta GMES/OQC no Fedora

A coleta abre o GMES 2.0 no Chromium do Playwright, autentica com uma conta autorizada e navega por **OQC → OQC Management → Total Decision → Total Decision**. Seleciona **Organization = ALL**, usa o período padrão do portal e exporta o resultado para JSON.

Consulte a [documentação do fluxo e do JSON](docs/README.md) para detalhes sobre os dados coletados, a conversão e a validação.

## Executar

Use Python 3.12 ou posterior no Fedora, com acesso à rede da LG. Na pasta da integração, crie o arquivo local de configuração se ele ainda não existir.

```bash
test -f .env || cp .env-example-gmes .env
chmod 600 .env
```

Preencha `GMES_USER_ID` e `GMES_PASSWORD` no `.env`. Use aspas se o valor contiver `#` ou espaços. Em seguida, instale as dependências e execute a coleta.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m playwright install --no-shell chromium
python collect.py
```

Para acompanhar o navegador durante o teste, defina `GMES_HEADLESS=false` no `.env`. O arquivo com as credenciais e a pasta `downloads/` são ignorados pelo Git.

Cada execução concluída substitui `downloads/total-decision.json` e remove o XLSX temporário. O JSON contém todas as abas e valores das células, com as linhas e colunas na ordem da planilha. Células vazias viram `null`. O campo `searched_rows` registra a quantidade exibida pelo GMES, enquanto `sheets` inclui também os cabeçalhos e totais do XLSX.

Em caso de falha na coleta ou na conversão, o JSON da última execução bem-sucedida continua disponível. O comando informa a etapa que falhou e termina com código diferente de zero.
