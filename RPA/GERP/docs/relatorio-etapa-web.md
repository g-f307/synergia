# Relatório da etapa web da PoC do GERP

**Validação no portal corporativo em 27/11/2026.** O comando `node RPA/GERP/web.cjs` concluiu o acesso ao GERP pelo SSO e baixou um `frmservlet.jnlp` real. Esse arquivo é a entrada para abrir o Oracle Forms com `javaws`.

## Percurso validado no piloto

| Etapa | Comportamento validado |
| --- | --- |
| Autenticação | O executor abre o Chrome em tela cheia e reaproveita o login de `RPA/NFP/linux.cjs`. O operador resolve o CAPTCHA do OTP quando solicitado. O fluxo aguarda a confirmação da home do portal. |
| Acesso ao GERP | Na home do SSO, o executor abre **My System** e clica em **GERP (GERP)**. Identifica a página do GERP na mesma aba ou em uma nova e traz a janela para frente em tela cheia. |
| Abertura do favorito | Quando aparece, o executor fecha o aviso **NOTICE**. Em **Favorite Menu**, seleciona **Inquiry S/N** da responsabilidade **SP OWM SCREEN USER(AZ)** e aguarda o botão **GO!** na linha selecionada. |
| Download | Após clicar em **GO!**, aguarda o download do navegador, confere o cabeçalho do JNLP e imprime o caminho do arquivo salvo. |

As capturas numeradas do percurso ficam no material local de `RPA/Processo_GERP/etapas-home-sso`.

## Falhas observadas e correções

- **DNS do SSO.** Na rede externa usada em uma tentativa, o Chrome retornou `ERR_NAME_NOT_RESOLVED` ao abrir o SSO. O executor passou a identificar esse erro e indicar a necessidade de acesso à rede corporativa ou à VPN.
- **Dois controles de My System.** Em uma execução real em tela cheia, o portal mostrou os controles expandido e compacto ao mesmo tempo. O executor passou a priorizar o controle do painel expandido e usar o compacto quando ele for o disponível.

## Resultado da validação

- O comando completo baixou um `frmservlet.jnlp` de válido. A verificação do arquivo confirmou XML válido, elemento raiz `jnlp` e o descritor `applet-desc`.
- O arquivo foi salvo em `/tmp/synergia-gerp-*/frmservlet.jnlp`, com permissões `0700` no diretório e `0600` no arquivo. Credenciais, sessão do navegador e JNLP ficam fora do repositório.
- A versão atual usa o Chromium do Playwright em janela redimensionável. Os quatro testes sintéticos cobrem abertura em nova aba com aviso, abertura na mesma aba pelo painel compacto, aviso tardio e rejeição de HTML recebido no lugar de um JNLP. O cenário com os dois controles confirma a escolha do painel expandido.

## Reprodução

Execute na raiz do repositório após preparar o Chromium do Playwright, a cópia local do login do N-FP com seus auxiliares e o acesso à rede corporativa. [Pré-requisitos](poc-rpa-gerp.md#preparar-o-ambiente)

```bash
node RPA/GERP/web.cjs
node --test RPA/GERP/web.test.cjs
```

## Passagem para o Oracle Forms

O caminho impresso pela etapa web é o argumento de `javaws`. Usar o arquivo recém-baixado, que contém um ticket HTTP da sessão. A abertura da interface é confirmada quando aparecem o **Navigator** e o diálogo **Organizations**. Na versão atual, o modo `--desktop` usa Python com PyVizion para consultar o **OQC WIP Check** por organização e renovar o JNLP uma vez se o Forms recusar o login inicial. [Roteiro da PoC](poc-rpa-gerp.md)

Na verificação de passagem, o `javaws` abriu **GERP Production** com o **Navigator** e o diálogo **Organizations**. O JNLP foi baixado logo antes da abertura, com a sessão do portal mantida ativa durante o teste.
