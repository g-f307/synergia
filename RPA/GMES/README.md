# Automação GMES 2.0 - Coleta do OQC (Total Decision)

Este módulo automatiza a navegação no GMES 2.0 (Manaus) utilizando Python e `selenium==4.48.0`, seguindo as boas práticas e tolerância a falhas do modelo RPA NFP.

## Arquivos

- [gmes_navigator.py](file:///home/gustavo/codigos/synergia/RPA/GMES/gmes_navigator.py): Implementação da automação com tratamento resiliente de cliques e overlays.

## Etapas Cobertas no Script

1. **Acesso ao GMES 2.0:** Tenta ir direto para `https://az.gmes2.lge.com/main`, aguardando login/SSO se necessário.
2. **Etapa 5 – Módulo OQC:**
   - Trata o alerta de popup do relógio (`clock_box` / `time`), fechando-o se estiver sobrepondo o menu.
   - Clica no botão **OQC** no menu superior (`#topNavArea`).
3. **Etapa 6 – OQC Management:**
   - Clica em **OQC Management** no menu superior (`a:nth-child(2)` da barra de navegação).
4. **Etapa 7 – Total Decision (Menu Acordeão):**
   - Verifica se o menu lateral já está aberto; se não estiver, clica no botão acordeão para expandir.
5. **Etapa 8 – Total Decision (Item):**
   - Clica no item de menu **Total Decision** para carregar a aba de consulta.
6. **Pausa para Inspeção:** Mantém o navegador aberto até você apertar `[Enter]` no terminal para conferir se a tela carregou corretamente.

## Como Executar na Máquina da Rede Corporativa

Execute usando o interpretador Python do projeto:

```bash
# No Linux/WSL:
backend/.venv/bin/python RPA/GMES/gmes_navigator.py

# No Windows:
backend\.venv\Scripts\python.exe RPA\GMES\gmes_navigator.py
```
