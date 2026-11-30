import time
import os
import sys
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import (
    TimeoutException,
    WebDriverException,
    ElementClickInterceptedException,
    NoSuchElementException
)

# URLs conforme o plano
URL_GMES_DIRECT = "https://az.gmes2.lge.com/main"
URL_PORTAL_FALLBACK = "https://gmes.lge.com"

# Seletores das Etapas 5 a 8
SEL_CLOCK = "#topNavArea > nav > div.h_right_col > div.clock_box > div > time"
SEL_OQC_BUTTON = "#topNavArea > nav > div.mr-auto.mes_gnb.navbar-nav > a:nth-child(8)"
SEL_OQC_MANAGEMENT = "#topNavArea > nav > div.mr-auto.mes_gnb.navbar-nav > a:nth-child(2)"
SEL_TOTAL_DECISION_ACCORDION = "#mes_container > div > div > div:nth-child(4) > div > div.card-header > button"
SEL_TOTAL_DECISION_SUBMENU = "#mes_container > div > div > div:nth-child(4) > div > div.collapse.show > div > a:nth-child(1) > span > span"


def setup_driver(download_dir=None):
    """
    Configura o ChromeDriver para execução no Chrome instalado.
    Mantém opções similares às do NFP (permissão de downloads, inicialização limpa).
    """
    chrome_options = Options()
    chrome_options.add_argument("--start-maximized")
    chrome_options.add_argument("--disable-notifications")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")

    if download_dir:
        os.makedirs(download_dir, exist_ok=True)
        prefs = {
            "download.default_directory": os.path.abspath(download_dir),
            "download.prompt_for_download": False,
            "download.directory_upgrade": True,
            "safebrowsing.enabled": True,
        }
        chrome_options.add_experimental_option("prefs", prefs)

    driver = webdriver.Chrome(options=chrome_options)
    return driver


def check_gmes_ready(driver, timeout=10):
    """
    Verifica se a página do GMES 2.0 carregou com sucesso e os elementos principais estão acessíveis.
    """
    try:
        current_url = driver.current_url.lower()
        if "az.gmes2.lge.com" not in current_url:
            return False

        WebDriverWait(driver, timeout).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "#topNavArea, .mes_gnb"))
        )
        return True
    except (TimeoutException, WebDriverException):
        return False


def navigate_to_gmes(driver, direct_url=URL_GMES_DIRECT, fallback_url=URL_PORTAL_FALLBACK, timeout=30):
    """
    Tenta acessar diretamente o GMES 2.0 (az.gmes2.lge.com/main).
    """
    print(f"[Navegação] Tentando acesso direto ao GMES 2.0: {direct_url}")
    try:
        driver.get(direct_url)
    except Exception as e:
        print(f"[Aviso] Erro de rede ou DNS ao tentar acessar URL direta: {e}")

    print("Aguardando carregamento da interface GMES 2.0...")
    start_time = time.time()
    
    while time.time() - start_time < timeout:
        current_url = driver.current_url.lower()
        
        if "az.gmes2.lge.com" in current_url:
            if check_gmes_ready(driver, timeout=5):
                print("[Sucesso] GMES 2.0 carregado com sucesso!")
                return True
        
        if any(term in current_url for term in ["sso.lge.com", "login", "ssoagent", "auth"]):
            print(f"[Info] Redirecionamento de autenticação detectado ({current_url}).")
            print("Por favor, conclua o login/autenticação manual no navegador aberto...")
            timeout = max(timeout, 120)

        time.sleep(2)

    print(f"\n[Atenção] Não foi possível validar o acesso direto ao GMES 2.0 em {timeout}s.")
    print(f"URL atual: {driver.current_url}")
    
    escolha = input("Deseja tentar abrir o portal inicial GMES_LGE(GV) (gmes.lge.com)? [s/N]: ").strip().lower()
    if escolha == "s":
        print(f"Acessando portal inicial: {fallback_url}")
        driver.get(fallback_url)
        print("Portal aberto. Realize o login e navegação manual até o GMES 2.0.")
        return False

    return False


def safe_click(driver, element, desc="elemento"):
    """
    Realiza o clique garantindo visibilidade e usando JavaScript como fallback
    caso ocorra interceptação de clique por overlays ou popups.
    """
    try:
        element.click()
    except ElementClickInterceptedException:
        print(f"[Aviso] Clique normal interceptado no {desc}. Tentando via JavaScript click...")
        driver.execute_script("arguments[0].click();", element)


def close_clock_popup_if_visible(driver):
    """
    Etapa 5 (Alerta): O botão OQC pode estar coberto pelo popup do relógio.
    Verifica se o relógio está presente e interage caso necessário para fechar o overlay.
    """
    try:
        clock_elements = driver.find_elements(By.CSS_SELECTOR, SEL_CLOCK)
        if clock_elements and clock_elements[0].is_displayed():
            # Verifica se há algum popup de calendário/horário aberto sobrepondo
            popups = driver.find_elements(By.CSS_SELECTOR, ".clock_layer, .clock_popup, .popover, .wj-popup")
            popups_visiveis = [p for p in popups if p.is_displayed()]
            if popups_visiveis:
                print("[Etapa 5] Popup do relógio/horário detectado. Clicando no relógio para fechar...")
                clock_elements[0].click()
                time.sleep(0.5)
    except Exception as e:
        print(f"[Info] Verificação do relógio: {e}")


def step_5_open_oqc_module(driver, wait_timeout=15):
    """
    Etapa 5 – Acessar o módulo OQC
    Clica no botão OQC no menu superior do GMES 2.0.
    """
    print("\n--- [Etapa 5] Acessando módulo OQC ---")
    wait = WebDriverWait(driver, wait_timeout)

    # 1. Trata possível popup de relógio sobrepondo o menu
    close_clock_popup_if_visible(driver)

    # 2. Localiza o botão OQC (tenta seletor exato e fallback por texto "OQC")
    try:
        btn_oqc = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, SEL_OQC_BUTTON)))
    except TimeoutException:
        print("[Aviso] Seletor exato do botão OQC não respondeu a tempo. Buscando por texto 'OQC'...")
        btn_oqc = wait.until(
            EC.element_to_be_clickable((By.XPATH, "//div[contains(@class, 'mes_gnb')]//a[contains(text(), 'OQC')]"))
        )

    print("Clicando no botão OQC...")
    safe_click(driver, btn_oqc, "Botão OQC")
    time.sleep(2)
    print("[Etapa 5 Concluída] Módulo OQC acionado.")


def step_6_open_oqc_management(driver, wait_timeout=15):
    """
    Etapa 6 – Abrir 'OQC Management'
    No menu superior do GMES OQC, clicar em 'OQC Management'.
    """
    print("\n--- [Etapa 6] Abrindo OQC Management ---")
    wait = WebDriverWait(driver, wait_timeout)

    try:
        btn_mgmt = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, SEL_OQC_MANAGEMENT)))
    except TimeoutException:
        print("[Aviso] Seletor exato do OQC Management não encontrado. Buscando por texto...")
        btn_mgmt = wait.until(
            EC.element_to_be_clickable((By.XPATH, "//div[contains(@class, 'mes_gnb')]//a[contains(text(), 'OQC Management')]"))
        )

    print("Clicando em 'OQC Management'...")
    safe_click(driver, btn_mgmt, "Menu OQC Management")
    time.sleep(2)
    print("[Etapa 6 Concluída] OQC Management aberto.")


def step_7_expand_total_decision(driver, wait_timeout=15):
    """
    Etapa 7 – Expandir 'Total Decision'
    No menu lateral esquerdo, clicar no menu suspenso Total Decision.
    """
    print("\n--- [Etapa 7] Expandindo menu lateral Total Decision ---")
    wait = WebDriverWait(driver, wait_timeout)

    # Verifica se já está expandido antes de clicar
    try:
        submenu_existente = driver.find_elements(By.CSS_SELECTOR, SEL_TOTAL_DECISION_SUBMENU)
        if submenu_existente and submenu_existente[0].is_displayed():
            print("[Info] Accordion 'Total Decision' já se encontra expandido.")
            return
    except Exception:
        pass

    try:
        accordion_btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, SEL_TOTAL_DECISION_ACCORDION)))
    except TimeoutException:
        print("[Aviso] Seletor exato do accordion não encontrado. Buscando por texto no menu lateral...")
        accordion_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, "//*[@id='mes_container']//button[contains(., 'Total Decision')]"))
        )

    print("Clicando no menu acordeão Total Decision...")
    safe_click(driver, accordion_btn, "Accordion Total Decision")
    time.sleep(1)
    print("[Etapa 7 Concluída] Total Decision expandido.")


def step_8_select_total_decision(driver, wait_timeout=15):
    """
    Etapa 8 – Selecionar 'Total Decision'
    Entre as opções exibidas, clicar no item 'Total Decision'.
    """
    print("\n--- [Etapa 8] Selecionando o item Total Decision ---")
    wait = WebDriverWait(driver, wait_timeout)

    try:
        item_btn = wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, SEL_TOTAL_DECISION_SUBMENU)))
    except TimeoutException:
        print("[Aviso] Seletor CSS exato do submenu não encontrado. Buscando por XPath de texto...")
        item_btn = wait.until(
            EC.element_to_be_clickable((By.XPATH, "//*[@id='mes_container']//div[contains(@class, 'collapse')]//a[contains(., 'Total Decision')]"))
        )

    print("Clicando na opção Total Decision...")
    safe_click(driver, item_btn, "Submenu Total Decision")
    time.sleep(3)
    print("[Etapa 8 Concluída] Tela de Total Decision selecionada e carregada.")


def run_flow_up_to_step_8(driver):
    """
    Executa o encadeamento das etapas 5 a 8 sequencialmente.
    """
    step_5_open_oqc_module(driver)
    step_6_open_oqc_management(driver)
    step_7_expand_total_decision(driver)
    step_8_select_total_decision(driver)


if __name__ == "__main__":
    print("=== Automação GMES 2.0 - Etapas 1 até 8 ===")
    print("Iniciando navegador Chrome...")
    try:
        driver = setup_driver()
        sucesso = navigate_to_gmes(driver)
        
        if sucesso:
            print("\nIniciando execução das Etapas 5 a 8...")
            run_flow_up_to_step_8(driver)
            print("\n🎉 Etapas 5 a 8 concluídas com sucesso!")
            print("A tela do relatório Total Decision deve estar visível agora.")
        else:
            print("\nNavegação inicial não concluída.")
            
        input("\nPressione [Enter] no terminal para encerrar o navegador...")
    except KeyboardInterrupt:
        print("\nOperação cancelada pelo usuário.")
    except Exception as err:
        print(f"\n[Erro na execução]: {err}")
        input("\nPressione [Enter] após verificar a tela no navegador...")
    finally:
        try:
            driver.quit()
        except:
            pass
