# PoC de RPA do GERP

Atualizado em 30/11/2026. A PoC acessa o GERP pelo SSO, abre o Oracle Forms e extrai o **OQC WIP Check** com filtro de **Receipt Date** e **Outgoing Status = Hold**. A execução individual valida um TSV. O lote descobre as responsabilidades disponíveis, exporta a consulta de cada uma e consolida os resultados em `wip-check.json`.

## Fluxo implementado

| Etapa | O que o executor faz |
| --- | --- |
| SSO | `RPA/GERP/web.cjs` abre o Chromium do Playwright em uma janela redimensionável de 1280 × 900 pixels com perfil temporário. Reutiliza o login assistido de `RPA/NFP/linux.cjs`, instalado localmente. O operador acompanha o SSO e intervém quando o fluxo configurado solicita. |
| Portal | Abre **My System → GERP (GERP)**. Dá preferência ao painel expandido quando as duas opções de **My System** estão visíveis. Fecha **NOTICE** antes dos cliques em **Inquiry S/N** e **GO!**, inclusive quando o aviso aparece após o carregamento dos favoritos. |
| JNLP | Valida o formato do `frmservlet.jnlp` e guarda o arquivo em um diretório privado sob `/tmp`. Em `--desktop`, abre o arquivo com `javaws`. Na etapa inicial, se o Forms recusar o login, o executor web tenta obter um novo JNLP uma vez na mesma sessão do SSO. |
| Responsabilidades | O desktop usa Python, PyVizion, OCR e X11/XWayland para reconhecer o Forms. Trata as variações do diálogo **Organizations** e confirma o código completo da responsabilidade no título do **Navigator**, inclusive na NW8. |
| WIP Check | Abre **Form Functions** com `Ctrl+L`, pesquisa `%WIP CHECK`, confere a organização, aplica as datas e confirma o status **Hold**. Aguarda o resultado da busca antes de exportar. |
| Validação | Aciona **File → Export**, aguarda o TSV na pasta monitorada e confere sua correspondência com o resultado. Em lote, aguarda um arquivo válido por responsabilidade antes de publicar o JSON. |

Os recortes de **Find**, mudança de responsabilidade e saída ficam em [componentes](../componentes/). O roteiro visual com capturas completas fica no material local de `RPA/Processo_GERP`.

## Preparar o ambiente

Execute na raiz do repositório com a versão de Node de `web/.nvmrc`, acesso à rede corporativa ou VPN e a cópia local de `RPA/NFP/linux.cjs` com os auxiliares da estação. A etapa web depende dessa cópia. A autenticação lê `RPA/.env`. Use o modelo para configurar as quatro variáveis do SSO. [Exemplo de configuração](../../.env-example)

Para a etapa desktop, use Python 3.12, `javaws`, ImageMagick (`magick`), Tesseract com idioma inglês e uma sessão gráfica X11 ou XWayland. O executor usa `xdg-user-dir` para localizar a pasta de downloads quando `--downloads` é omitido.

```bash
npm ci --prefix web
node web/node_modules/playwright/cli.js install chromium
python3.12 -m venv RPA/.venv
RPA/.venv/bin/python -m pip install -r RPA/requirements.txt
```

Mantenha o Oracle Forms em primeiro plano durante a automação de desktop. A rodada real descrita abaixo foi reproduzida em Xfce/X11. Em Wayland, o sistema pode pedir autorização para controlar teclado e mouse.

O Chromium gerenciado pelo Playwright recebe o JNLP. O **Oracle Forms delega o download do TSV ao navegador padrão do Linux**. Para receber também os TSVs no Chromium, selecione o Chromium de sistema como navegador padrão. Se o navegador usar um destino diferente da pasta Downloads do Linux, passe o diretório em `--downloads`. Esse argumento aponta a pasta monitorada, que precisa existir fora do repositório.

## Executar a PoC

```bash
# Somente web, até baixar o JNLP
node RPA/GERP/web.cjs

# Consulta individual da NW4
node RPA/GERP/web.cjs --desktop --organizacao NW4 --inicio 2026-01-01 --fim 2026-01-31

# Lote de responsabilidades
node RPA/GERP/web.cjs --desktop --todas --inicio 2026-01-01 --fim 2026-01-31
```

O modo individual usa **NW1** por padrão e termina com a linha `TSV NW1 validado` quando essa é a organização escolhida. O arquivo validado fica em `/tmp/synergia-gerp-wip-*/`. O modo `--todas` lista no terminal as responsabilidades cujo código tem o formato `NW` seguido de dígitos. Esse modo exporta um TSV por organização, inclusive quando a consulta está vazia.

Para rodar apenas o lote de desktop, deixe uma única janela **GERP Production** aberta e execute o comando abaixo.

```bash
RPA/.venv/bin/python RPA/GERP/desktop.py \
  --todas --inicio 2026-01-01 --fim 2026-01-31
```

## Validação e saída

- Quando o Forms confirma zero registros, o validador exige um TSV com os cabeçalhos e sem linhas de dados. Quando há registros, confere um **Hold Group Code** da grade contra o arquivo e valida o status das linhas.
- O lote registra os filtros, as contagens por organização e os detalhes de cada hold com sua origem. Usa `sem_holds` quando todas as consultas confirmam zero registros e `com_holds` quando há linhas. Arquivo faltante ou divergente interrompe a publicação.
- Ao concluir, o terminal imprime o caminho do `/tmp/synergia-gerp-lote-*/wip-check.json`. Os TSVs originais ficam na pasta de downloads do navegador.

### Exemplo sintético de consolidação

O TSV de NW1 contém uma linha. O TSV de NW4 contém apenas o mesmo cabeçalho.

```tsv
Hold Group Code	Status	Change Reason
NW1H1234567	Hold	Inspeção
```

```json
{
  "status": "com_holds",
  "mensagem": "Holds encontrados no período consultado.",
  "filtros": {
    "receipt_date_inicio": "2026-08-26",
    "receipt_date_fim": "2026-11-26",
    "outgoing_status": "Hold"
  },
  "organizacoes": [
    {"organizacao": "NW1", "total_registros": 1},
    {"organizacao": "NW4", "total_registros": 0}
  ],
  "total_registros": 1,
  "holds": [
    {
      "organizacao": "NW1",
      "dados": {"Hold Group Code": "NW1H1234567", "Status": "Hold", "Change Reason": "Inspeção"}
    }
  ]
}
```

## Evidências e próximos passos

- Em 27/11/2026, o acesso real pelo portal baixou um JNLP válido e abriu o Oracle Forms. A rodada de **26/08/2026 a 26/11/2026** confirmou quatro TSVs válidos com zero registros para **NW1, NW4, NW7 e NW8** e gerou `sem_holds` para esse período. [Relatório da etapa web](relatorio-etapa-web.md)
- Na consulta individual reportada pelo operador para **01/01/2026 a 31/01/2026**, a **NW1** gerou um TSV válido com zero linhas.
- No checkout do PR, passaram **4 testes web com Chromium** e **7 testes Python**. Os testes com dados sintéticos cobrem a geração do JSON com holds. Seguem pendentes a conferência entre grade, TSV e JSON com holds reais e a execução corporativa com o Chromium após a troca. [Issue #242](https://github.com/g-f307/synergia/issues/242)

```bash
node --test RPA/GERP/web.test.cjs
RPA/.venv/bin/python -m unittest discover -s RPA/GERP -p 'test_*.py'
```

Mantenha credenciais, sessões, JNLPs e arquivos operacionais no ambiente autorizado.
