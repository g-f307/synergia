"""Consulta e exportação do WIP Check no Oracle Forms."""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from PIL import Image, ImageOps
from pyvizion.core.matcher import ImageMatcher
from pyvizion.core.reader import TextReader
from pyvizion.settings import Settings
import pytesseract

from gerp_x11 import GerpDisplay, GerpError
from wip_tsv import consolidate, normalized, validate_export


COMPONENTS = Path(__file__).resolve().with_name("componentes")
ROOT = Path(__file__).resolve().parents[3]
MONTHS = "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split()
FORM_TITLE = (12, 50, 720, 90)
NAVIGATOR_TITLE = (0, 62, 775, 91)
NAVIGATOR_LABEL = (108, 69, 164, 84)
ORGANIZATION_CODE = re.compile(r"NW[0-9]+")
# The opening parenthesis in Oracle Forms can be read as an i or a brace.
NAVIGATOR_RESPONSIBILITY = re.compile(
    r"\bSP\s*INVM\s+General\s+User\s*[({i]\s*(NW[0-9]+)\s*[)}]", re.IGNORECASE,
)
FIRST_GROUP = (38, 254, 154, 280)
RECEIPT_DATE_FIELDS = ((125, 107, 231, 127), (246, 107, 348, 127))
DOWNLOAD_NAME = re.compile(r"fnd_gfm_\d+(?: \(\d+\))?\.tsv", re.IGNORECASE)
RENEW_JNLP = 20
EMPTY_QUERY = object()


class JnlpLoginError(GerpError):
    pass


def wait_for(check, description, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = check()
        if result:
            return result
        time.sleep(0.2)
    raise GerpError(f"Tempo esgotado ao {description}.")


def forms_date(value):
    return f"{value.day:02d}-{MONTHS[value.month - 1]}-{value.year:04d}"


def organization_code(value):
    code = value.upper()
    if not ORGANIZATION_CODE.fullmatch(code):
        raise argparse.ArgumentTypeError("informe NW seguido de um número, por exemplo NW4")
    return code


def date_on_screen(text):
    # Tesseract can read the V, or its antialiasing, as a yen symbol.
    return normalized(text.replace("¥", "V")).replace("NOVV", "NOV")


def read_code(image, bounds, alphabet, light_text=False, threshold=None):
    line = image.crop(bounds).convert("L")
    if light_text:
        line = ImageOps.autocontrast(ImageOps.invert(line))
    line = line.resize((line.width * 6, line.height * 6), Image.Resampling.LANCZOS)
    if threshold is None:
        line = ImageOps.expand(line, 12, 235)
    else:
        line = ImageOps.expand(line.point(lambda level: 255 if level >= threshold else 0), 16, 255)
    return pytesseract.image_to_string(
        line, config=f"--psm 7 -c tessedit_char_whitelist={alphabet}", timeout=3,
    ).strip()


def read_word(image, bounds, light_text=False):
    line = image.crop(bounds).convert("L")
    if light_text:
        line = ImageOps.invert(line)
    line = ImageOps.autocontrast(line).resize((line.width * 4, line.height * 4))
    return pytesseract.image_to_string(ImageOps.expand(line, 12, 255), config="--psm 8", timeout=3)



class WipCheck:
    def __init__(self, window, organization="NW1", use_responsibility=False):
        self.window = window
        self.organization = organization
        self.use_responsibility = use_responsibility or organization != "NW1"
        self.matcher = ImageMatcher(image_dirs=[str(COMPONENTS)])
        self.reader = TextReader(Settings(ocr_quality="fast", ocr_upscale=3, fuzzy=0))

    def label(self, image, text, bounds):
        hits, _ = self.reader.find(image.crop(bounds), text, exact=True)
        if hits:
            x, y, width, height = hits[0].box
            return x + bounds[0] + width // 2, y + bounds[1] + height // 2
        return None

    def icon(self, image, name, bounds, precision):
        match = self.matcher.in_image(
            name, image.crop(bounds), precision=precision, scales=(1, 0.9, 0.95, 1.05, 1.1), origin=bounds[:2],
        )
        if match:
            x, y, width, height = match.region
            return x + width // 2, y + height // 2
        return None

    def replace(self, point, text):
        self.window.activate()
        self.window.click(point)
        self.window.key("End")
        for _ in range(16):
            self.window.key("BackSpace")
        self.window.write(text)

    def text_line(self, image, bounds):
        return self.reader.read(image.crop(bounds), line=True)

    def receipt_date_confirmed(self, image, field, value):
        expected = normalized(value)
        return (
            date_on_screen(self.text_line(image, field)) == expected
            or date_on_screen(read_code(image, field, "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"))
            == expected
        )

    def set_receipt_dates(self, start, end):
        dates = (
            (RECEIPT_DATE_FIELDS[0], (150, 115), start),
            (RECEIPT_DATE_FIELDS[1], (280, 115), end),
        )

        def dates_confirmed():
            image = self.window.image()
            return all(self.receipt_date_confirmed(image, field, value) for field, _, value in dates)

        for attempt in range(3):
            image = self.window.image() if attempt else None
            for field, point, value in dates:
                if image is None or not self.receipt_date_confirmed(image, field, value):
                    self.replace(point, value)
            self.window.key("Tab")
            try:
                wait_for(dates_confirmed, "confirmar as duas datas visíveis em Receipt Date", timeout=12)
                return
            except GerpError:
                if attempt == 2:
                    raise

    def check_java_login(self, image):
        width, height = image.size
        dialog = (max(0, width // 2 - 560), max(0, height // 2 - 130),
                  min(width, width // 2 + 600), min(height, height // 2 + 180))
        if self.label(image, "Cannot complete applications logon", dialog):
            raise JnlpLoginError("O Oracle Forms recusou o login. Baixe um novo JNLP do GERP.")

    def functions_dialog(self, image):
        return self.label(image, "Form Functions", (10, 60, 760, 320))

    def functions_find(self, image, point):
        x, y = point
        find = (x + 35, y + 250, x + 275, y + 490)
        if not self.functions_dialog(image):
            return None
        cancel = self.label(image, "Cancel", (x + 75, y + 235, x + 560, y + 635))
        if cancel:
            cancel_x, row = cancel
            button = self.label(image, "Find", (max(0, x - 30), row - 18, cancel_x - 12, row + 18))
            if button:
                return button
        return self.label(image, "Find", find) or self.icon(image, "botao_procurar.png", find, 0.61)

    def responsibilities_dialog(self, image):
        return (
            self.label(image, "Responsibilities", (100, 85, 760, 280))
            or self.label(image, "Responsibilities", (162, 151, 440, 180))
        )

    def responsibility_organizations(self, image):
        if not self.navigator_organization(image):
            return None
        # Isolate the title bar so the Navigator and table text do not mask it in OCR.
        return (
            self.label(image, "Organizations", (120, 90, 720, 150))
            or self.label(image, "Organizations", (149, 185, 247, 205))
            or self.label(image, "Organizations", (120, 90, 720, 280))
        )

    def organization_find(self, image, title):
        x, y = title
        buttons = (x, y + 115, x + 220, y + 465)
        cancel = self.label(image, "Cancel", (x + 140, buttons[1], x + 375, buttons[3]))
        if cancel:
            cancel_x, row = cancel
            point = self.label(image, "Find", (buttons[0], row - 17, min(cancel_x - 12, buttons[2]), row + 17))
            if point:
                return point
        return self.icon(image, "botao_procurar.png", buttons, 0.58)

    def select_organization(self, point, organization, form_opened):
        print(f"Selecionando a organização {organization} no diálogo Organizations.", flush=True)
        x, y = point
        self.replace((x + 30, y + 47), organization)
        title_area = (max(0, x - 64), max(0, y - 15), x + 336, y + 110)

        def selection_action():
            image = self.window.image()
            title = self.label(image, "Organizations", title_area)
            if not title:
                title = self.label(image, "Organizations", (max(0, x - 42), max(0, y - 11), x + 56, y + 9))
            if title:
                find = self.organization_find(image, title)
                return (find,) if find else None
            if form_opened(image):
                return (None,)
            return None

        find, = wait_for(selection_action, "localizar Find em Organizations ou confirmar a abertura do formulário")
        if find:
            self.window.click(find)

    def navigator_organization(self, image):
        # Inactive MDI titles have lower contrast while Organizations has focus.
        title = self.label(image, "Navigator", NAVIGATOR_TITLE) or self.label(image, "Navigator", NAVIGATOR_LABEL)
        if title:
            x, y = title
            line = read_word(image, (max(0, x - 32), y - 11, x + 237, y + 7), light_text=True)
            role = NAVIGATOR_RESPONSIBILITY.search(line)
            if role:
                return role.group(1).upper()
            line = read_word(
                image, (max(0, x - 37), y - 13, x + 208, y + 12), light_text=True,
            )
            role = NAVIGATOR_RESPONSIBILITY.search(line)
            if role:
                return role.group(1).upper()
            token = read_code(image, (x + 151, y - 10, x + 218, y + 6), "NW0123456789()", light_text=True)
            if token.startswith("(") and token.endswith(")") and ORGANIZATION_CODE.fullmatch(token[1:-1]):
                return token[1:-1]
            compact = (x + 138, y - 9, x + 205, y + 8)
            code = read_code(image, compact, "NW0123456789", light_text=True)
            if ORGANIZATION_CODE.fullmatch(code):
                return code
            for left, right in ((165, 211), (167, 203), (150, 225)):
                code = read_code(image, (x + left, y - 11, x + right, y + 9), "NW0123456789", light_text=True)
                if ORGANIZATION_CODE.fullmatch(code):
                    return code
        return None

    def open_responsibilities(self):
        point = self.responsibilities_dialog(self.window.image())
        if point:
            return point
        print("Abrindo Responsibilities pelo ícone de chapéu.", flush=True)
        self.window.activate()
        hat = (130, 31, 193, 58)
        hat_point = wait_for(lambda: self.icon(
            self.window.image(), "botao_mudar_responsabilidade.png", hat, 0.82,
        ), "localizar o ícone de chapéu")
        self.window.click(hat_point)
        last_click = time.monotonic()

        def opened():
            nonlocal last_click
            found = self.responsibilities_dialog(self.window.image())
            if found:
                return found
            if time.monotonic() - last_click >= 8:
                self.window.activate()
                self.window.click(hat_point)
                last_click = time.monotonic()
            return None

        return wait_for(opened, "abrir Responsibilities")

    def find_responsibility(self, point, filter_text):
        x, y = point
        self.replace((x + 35, y + 46), filter_text)
        find = (x + 20, y + 283, x + 104, y + 341)

        def find_button():
            image = self.window.image()
            title = self.responsibilities_dialog(image)
            if not title:
                return None
            left, top = title
            cancel = self.label(image, "Cancel", (left + 45, top + 165, left + 400, top + 630))
            if cancel:
                cancel_x, row = cancel
                button = self.label(image, "Find", (max(0, left - 60), row - 18, cancel_x - 12, row + 18))
                if button:
                    return button
            button = self.label(image, "Find", (max(0, left - 55), top + 165, left + 175, top + 540))
            return button or self.icon(image, "botao_procurar.png", find, 0.58)

        self.window.click(wait_for(find_button, "localizar Find em Responsibilities"))

    def switch_responsibility(self, point):
        if point is None and self.navigator_organization(self.window.image()) == self.organization:
            return
        print(f"Selecionando a responsabilidade da {self.organization}.", flush=True)
        self.find_responsibility(point or self.open_responsibilities(), f"%{self.organization})")

        def responsibility_confirmed():
            image = self.window.image()
            return not self.responsibilities_dialog(image) and self.navigator_organization(image) == self.organization

        wait_for(responsibility_confirmed, f"confirmar a responsabilidade da {self.organization}")

    def close_inquiry(self):
        self.window.activate()
        self.window.click(wait_for(lambda: self.icon(self.window.image(), "botao_sair.png", (640, 55, 1070, 83), 0.84),
                                  "fechar a consulta atual"))

    def initial_inquiry(self, image):
        label = self.label(image, "Inquiry S/N", FORM_TITLE)
        if label:
            return label
        title = normalized(read_word(image, (18, 59, 111, 80), light_text=True))
        # On some renderers OCR reads the slash in the title as an I.
        return title.startswith(("INQUIRYSIN", "INQUIRYSN"))

    def initial_navigator(self, point):
        self.select_organization(point, "NW1", self.initial_inquiry)
        wait_for(lambda: self.initial_inquiry(self.window.image()), "abrir a consulta inicial da NW1")
        self.close_inquiry()

    def starting_view(self):
        image = self.window.image()
        if self.label(image, "WIP Check", FORM_TITLE):
            return "report", None
        dialog = self.functions_dialog(image)
        if dialog:
            return "functions", dialog
        organizations = self.label(image, "Organizations", (18, 65, 735, 141))
        if organizations:
            return "organizations", organizations
        role_organizations = self.responsibility_organizations(image)
        if role_organizations:
            return "responsibility_organizations", role_organizations
        responsibilities = self.responsibilities_dialog(image)
        if responsibilities:
            return "responsibilities", responsibilities
        if self.initial_inquiry(image):
            return "initial_inquiry", None
        if self.label(image, "Navigator", NAVIGATOR_TITLE):
            return "navigator", None
        self.check_java_login(image)
        return None

    def responsibility_page(self, image, point, limit):
        x, y = point
        codes = []
        for index in range(limit):
            top = y + 89 + index * 19
            selected = max(image.getpixel((x + 180, top + 8))) < 155
            row = normalized(read_word(image, (x - 38, top - 1, x + 166, top + 19), light_text=selected))
            match = re.fullmatch(r"SPINVMGENERALUSERI?(NW[A-Z0-9]+)", row)
            if not match:
                return None
            codes.append(match.group(1))
        return codes

    def discover_responsibilities(self):
        self.window.maximize()
        state, point = wait_for(self.starting_view, "reconhecer a tela inicial do Oracle Forms")
        self.window.activate()
        if state in ("initial_inquiry", "report"):
            self.close_inquiry()
        elif state == "organizations":
            self.initial_navigator(point)
        elif state in ("functions", "responsibility_organizations"):
            self.window.key("Escape")
        if state != "responsibilities":
            wait_for(lambda: self.label(self.window.image(), "Navigator", NAVIGATOR_TITLE), "voltar ao Navigator")
            point = self.open_responsibilities()
        self.find_responsibility(point, "%NW%")

        def first_page():
            image = self.window.image()
            status = self.text_line(image, (0, image.height - 53, 315, image.height - 25))
            choices = re.search(r"choices in list\W*(\d+)", status, re.IGNORECASE)
            if not choices or int(choices.group(1)) == 0:
                return None
            count = int(choices.group(1))
            page = self.responsibility_page(image, point, min(10, count))
            return (page, count) if page else None

        page, count = wait_for(first_page, "ler a lista de responsabilidades e sua contagem no GERP")
        seen = set(page)
        if count > len(page):
            x, y = point
            self.window.click((x + 5, y + 98))
        while len(seen) < count:
            self.window.key("Next")

            def next_page():
                candidates = self.responsibility_page(self.window.image(), point, min(10, count))
                return candidates if candidates and set(candidates) - seen else None

            seen.update(wait_for(next_page, "ler as demais responsabilidades da lista"))
        if len(seen) != count:
            raise GerpError("A leitura da lista não corresponde à contagem de responsabilidades do GERP.")
        organizations = sorted((code for code in seen if ORGANIZATION_CODE.fullmatch(code)), key=lambda code: int(code[2:]))
        if not organizations:
            raise GerpError("O GERP não apresentou responsabilidades NW numéricas para a consulta.")
        print(f"Responsabilidades numéricas encontradas: {', '.join(organizations)}.", flush=True)
        return organizations

    def open_report(self):
        # The browser may take focus when Forms delegates the previous TSV.
        self.window.activate()
        self.window.maximize()
        state, point = wait_for(self.starting_view, "reconhecer a tela inicial do Oracle Forms")
        if state == "responsibility_organizations":
            return
        if state == "report":
            print("Reabrindo o WIP Check para iniciar uma consulta com a grade limpa.", flush=True)
        if state in ("initial_inquiry", "report"):
            self.close_inquiry()

        if state == "organizations":
            self.initial_navigator(point)

        if state != "functions":
            if self.use_responsibility:
                self.switch_responsibility(point if state == "responsibilities" else None)
            title = wait_for(lambda: self.label(self.window.image(), "Navigator", NAVIGATOR_TITLE), "voltar ao Navigator")
            self.window.activate()
            print("Buscando WIP Check no Navigator com Ctrl+L.", flush=True)
            x, y = title
            self.window.click((x + 85, y + 115))
            self.window.key("l", "Control_L")
            retry_at = time.monotonic() + 6

            def functions_or_retry():
                nonlocal retry_at
                image = self.window.image()
                dialog = self.functions_dialog(image)
                if dialog:
                    return dialog
                if retry_at and time.monotonic() >= retry_at:
                    if not self.label(image, "Navigator", NAVIGATOR_TITLE):
                        return None
                    if self.use_responsibility and self.navigator_organization(image) != self.organization:
                        return None
                    print("O Navigator continua aberto. Repetindo Ctrl+L uma vez.", flush=True)
                    self.window.activate()
                    self.window.click((x + 85, y + 115))
                    self.window.key("l", "Control_L")
                    retry_at = None
                return None

            point = wait_for(functions_or_retry, "abrir Form Functions com Ctrl+L")

        x, y = point
        self.replace((x + 52, y + 47), "%WIP CHECK")
        self.window.click(wait_for(lambda: self.functions_find(self.window.image(), point),
                                  "localizar Find em Form Functions"))
        print("Busca por WIP Check enviada. Aguardando o formulário ou o diálogo Organizations.", flush=True)

    def report_organization(self, image):
        if not self.label(image, "WIP Check", FORM_TITLE):
            return None
        # The responsibility appears at the end of the blue title, beside "Ltda".
        for bounds in ((433, 61, 470, 75), (431, 60, 470, 76)):
            code = read_code(image, bounds, "NW0123456789", light_text=True)
            if ORGANIZATION_CODE.fullmatch(code):
                return code
        # Binarize antialiased title text if the digits were unreadable in grayscale.
        code = read_code(image, (433, 61, 470, 75), "NW0123456789)", light_text=True, threshold=150)
        if code.endswith(")") and ORGANIZATION_CODE.fullmatch(code[:-1]):
            return code[:-1]
        for bounds in ((428, 58, 470, 75), (419, 58, 482, 76)):
            title = read_code(image, bounds, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789", light_text=True)
            code = ORGANIZATION_CODE.search(title.upper())
            if code:
                return code.group(0)
            title = read_word(image, bounds, light_text=True)
            code = ORGANIZATION_CODE.search(title.upper())
            if code:
                return code.group(0)
        return None

    def query(self, start, end):
        selected_organization = False

        def ready():
            nonlocal selected_organization
            image = self.window.image()
            organization = self.report_organization(image)
            if not organization:
                if self.use_responsibility and not selected_organization:
                    point = self.responsibility_organizations(image)
                    if point:
                        if self.navigator_organization(image) != self.organization:
                            raise GerpError(f"Organizations abriu fora da responsabilidade {self.organization}.")
                        selected_organization = True
                        self.select_organization(
                            point, self.organization,
                            lambda frame: self.report_organization(frame) == self.organization,
                        )
                return None
            if organization != self.organization:
                raise GerpError(
                    f"O WIP Check abriu sob a responsabilidade {organization}. "
                    f"A consulta solicitada é da {self.organization}."
                )
            return image

        image = wait_for(ready, f"confirmar a responsabilidade do WIP Check para {self.organization}")
        if not self.label(image, "Hold", (90, 110, 300, 175)):
            raise GerpError("Confirme Outgoing Status em Hold antes de consultar o WIP Check.")
        self.window.activate()
        print(f"Consultando {self.organization} de {start} a {end} por Receipt Date.", flush=True)
        self.set_receipt_dates(start, end)
        first_field, last_field = RECEIPT_DATE_FIELDS
        find = (800, 110, 980, 175)
        initial = self.window.image()
        before = initial.crop(FIRST_GROUP).tobytes()
        status_bar = (0, initial.height - 53, 790, initial.height - 25)
        previous_status = initial.crop(status_bar).tobytes()
        date_fields = (first_field[0], first_field[1], last_field[2], last_field[3])
        previous_dates = initial.crop(date_fields).tobytes()
        self.window.click(wait_for(lambda: self.label(self.window.image(), "Find", find),
                                  "localizar Find no WIP Check"))
        print("Datas conferidas e Find acionado. Aguardando o resultado do GERP.", flush=True)

        def first_record():
            image = self.window.image()
            if image.crop(status_bar).tobytes() != previous_status or image.crop(date_fields).tobytes() != previous_dates:
                status = normalized(self.text_line(image, status_bar))
                if "FRM40350" in status or "QUERYCAUSEDNORECORDS" in status:
                    return EMPTY_QUERY
            if image.crop(FIRST_GROUP).tobytes() == before:
                return None
            group = read_code(image, FIRST_GROUP, "NWH0123456789").replace(" ", "")
            return group if re.fullmatch(fr"{self.organization}H\d{{7,12}}", group) else None

        result = wait_for(first_record, "confirmar o resultado após Find", timeout=90)
        if result is EMPTY_QUERY:
            print("O GERP confirmou zero registros para o período.", flush=True)
            return None
        return result

    def export(self):
        print("Exportando o resultado pelo menu File → Export.", flush=True)
        self.window.activate()
        self.window.click(wait_for(lambda: self.label(self.window.image(), "File", (0, 0, 60, 40)),
                                  "localizar o menu File"))
        self.window.click(wait_for(lambda: self.label(self.window.image(), "Export", (0, 80, 240, 230)),
                                  "localizar Export no menu File"))


def download_state(directory):
    result = {}
    for item in directory.iterdir():
        if DOWNLOAD_NAME.fullmatch(item.name) and item.is_file() and not item.is_symlink():
            try:
                info = item.stat()
            except FileNotFoundError:
                continue
            result[item] = (info.st_ino, info.st_mtime_ns, info.st_size)
    return result


def wait_for_export(directory, previous, timeout):
    last_seen = {}

    def finished():
        nonlocal last_seen
        current = {file: mark for file, mark in download_state(directory).items()
                   if previous.get(file) != mark and mark[2] > 0}
        stable = [file for file, mark in current.items() if last_seen.get(file) == mark]
        last_seen = current
        if len(current) > 1:
            raise GerpError("Mais de um TSV novo do GERP apareceu na pasta de downloads.")
        return stable[0] if stable else None

    return wait_for(finished, "receber um novo TSV do navegador", timeout)


def download_export(pilot, folder):
    previous = download_state(folder)
    pilot.export()
    return wait_for_export(folder, previous, timeout=90)


def export_validated(pilot, folder, group):
    file = download_export(pilot, folder)
    output = Path(tempfile.mkdtemp(prefix="synergia-gerp-wip-", dir="/tmp")) / f"wip-check-{pilot.organization.lower()}.tsv"
    try:
        shutil.copyfile(file, output)
        rows = validate_export(output, group, organization=pilot.organization)
    except (OSError, GerpError):
        output.unlink(missing_ok=True)
        output.parent.rmdir()
        raise
    return output, rows


def emit_progress(stage, percent, *, organization=None, completed=None, total=None):
    payload = {"stage": stage, "percent": percent}
    if organization is not None:
        payload["organization"] = organization
    if completed is not None:
        payload["completed_organizations"] = completed
    if total is not None:
        payload["total_organizations"] = total
    print(f"GERP_PROGRESS {json.dumps(payload, ensure_ascii=False)}", flush=True)


def run_batch(window, folder, start, end, final_file, expected):
    emit_progress("discovering_orgs", 35)
    if expected:
        organizations = sorted(set(expected), key=lambda code: int(code[2:]))
        print(f"Usando responsabilidades configuradas: {', '.join(organizations)}.", flush=True)
    else:
        organizations = WipCheck(window).discover_responsibilities()
    total = len(organizations)
    with tempfile.TemporaryDirectory(prefix="gerp-tsv-", dir="/tmp") as stage:
        exports = {}
        for index, organization in enumerate(organizations, 1):
            start_pct = 40 + int(50 * (index - 1) / total)
            emit_progress(
                "collecting_org", start_pct,
                organization=organization, completed=index - 1, total=total,
            )
            print(f"Consultando responsabilidade {organization} ({index}/{total}).", flush=True)
            pilot = WipCheck(window, organization, use_responsibility=True)
            try:
                pilot.open_report()
                group = pilot.query(forms_date(start), forms_date(end))
                file = Path(stage) / f"wip-check-{organization.lower()}.tsv"
                shutil.copyfile(download_export(pilot, folder), file)
            except JnlpLoginError:
                raise
            except (OSError, GerpError) as error:
                raise GerpError(f"Lote interrompido em {organization}. {error}") from error
            exports[organization] = (file, group)
            done_pct = 40 + int(50 * index / total)
            emit_progress(
                "org_exported", done_pct,
                organization=organization, completed=index, total=total,
            )
            print(f"TSV da {organization} recebido.", flush=True)
        emit_progress("validating", 92, completed=total, total=total)
        report = consolidate(organizations, exports, start, end)

    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=final_file.parent, delete=False
    ) as stream:
        staged_json = Path(stream.name)
        try:
            json.dump(report, stream, ensure_ascii=False, allow_nan=False)
            stream.close()
            staged_json.replace(final_file)
        finally:
            staged_json.unlink(missing_ok=True)
    print(f"{report['mensagem']} Total de registros: {report['total_registros']}. JSON: {final_file}")


def open_java(desktop, jnlp):
    before = desktop.windows()
    process = None
    if jnlp:
        if not jnlp.is_file() or jnlp.suffix.lower() != ".jnlp":
            raise GerpError("Informe um arquivo JNLP do GERP recém-baixado.")
        print("Abrindo o Oracle Forms com javaws.", flush=True)
        java_log_path = Path(tempfile.gettempdir()) / "gerp-javaws-last.log"
        java_log = java_log_path.open("w+", encoding="utf-8")
        process = subprocess.Popen(
            ["javaws", str(jnlp.resolve())],
            stdin=subprocess.DEVNULL, stdout=java_log, stderr=subprocess.STDOUT,
        )
        try:
            def find_forms():
                found = desktop.windows() - before
                if found:
                    return found
                if desktop.windows_by_title("Security Warning"):
                    raise GerpError(
                        "O Java Web Start solicitou confirmação do publicador do Oracle Forms. "
                        "Confira o certificado de assinatura configurado para o GERP."
                    )
                return None

            candidates = wait_for(find_forms, "abrir GERP Production", timeout=180)
            if len(candidates) != 1:
                raise GerpError("O JNLP não abriu uma única janela GERP Production.")
            return desktop.open_window(next(iter(candidates))), process
        except BaseException:
            try:
                tree = subprocess.run(
                    ["xwininfo", "-root", "-tree"],
                    capture_output=True, text=True, timeout=3,
                ).stdout
                titles = [
                    line.strip() for line in tree.splitlines()
                    if '"' in line and "has no name" not in line
                ][:6]
                if titles:
                    print(f"Janelas X11: {' ; '.join(titles)}", flush=True)
            except OSError:
                pass
            close_java(process)
            try:
                java_log.flush()
                java_log.seek(0)
                lines = [line.strip() for line in java_log.read().splitlines() if line.strip()]
                interesting = [
                    line for line in lines
                    if any(tok in line for tok in ("Exception", "Error", "Caused by", "Fatal", "Denied"))
                ]
                summary = interesting[-4:] if interesting else lines[-3:]
                if summary:
                    print(f"Saída javaws: {' | '.join(summary)}", flush=True)
            except OSError:
                pass
            raise
        finally:
            java_log.close()
    else:
        candidates = before
    if len(candidates) != 1:
        raise GerpError("Abra uma única janela GERP Production ou informe o JNLP com --jnlp.")
    return desktop.open_window(next(iter(candidates))), process


def _descendant_pids(root_pid):
    children = {}
    proc = Path("/proc")
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text(encoding="utf-8")
                parent_pid = int(stat.rsplit(")", 1)[1].split()[1])
                children.setdefault(parent_pid, []).append(int(entry.name))
            except (OSError, ValueError, IndexError):
                continue
    ordered = []
    stack = [root_pid]
    seen = {root_pid}
    while stack:
        current = stack.pop()
        for child_pid in children.get(current, ()):
            if child_pid not in seen:
                seen.add(child_pid)
                ordered.append(child_pid)
                stack.append(child_pid)
    ordered.reverse()
    ordered.append(root_pid)
    return ordered


def _signal_pids(pids, sig):
    for pid in pids:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass


def close_java(process):
    if process is None:
        return
    pids = _descendant_pids(process.pid)
    _signal_pids(pids, signal.SIGTERM)
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _signal_pids(_descendant_pids(process.pid), signal.SIGKILL)
        process.wait()
        return
    remaining = [pid for pid in pids if pid != process.pid]
    if remaining:
        _signal_pids(remaining, signal.SIGKILL)


def stop(signum, _frame):
    raise SystemExit(128 + signum)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--jnlp", type=Path, help="arquivo recém-baixado a abrir com javaws")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--organizacao", type=organization_code, default="NW1")
    selection.add_argument("--todas", action="store_true", help="consulta as responsabilidades NW numéricas e consolida o lote em JSON")
    parser.add_argument("--inicio", type=date.fromisoformat, required=True, help="Receipt Date inicial em AAAA-MM-DD")
    parser.add_argument("--fim", type=date.fromisoformat, required=True, help="Receipt Date final em AAAA-MM-DD")
    parser.add_argument("--downloads", type=Path, default=None, help="pasta de downloads do navegador padrão")
    parser.add_argument("--output", type=Path, help="arquivo JSON do lote em diretório privado")
    parser.add_argument("--responsabilidades", nargs="+", type=organization_code)
    args = parser.parse_args()
    if args.inicio > args.fim:
        parser.error("--inicio deve ser anterior ou igual a --fim")
    if args.todas and not args.output:
        parser.error("--todas exige --output")
    output = args.output.resolve() if args.output else None
    if output and (not args.todas or output.is_relative_to(ROOT) or not output.parent.is_dir()):
        parser.error("--output exige --todas e um diretório existente fora do repositório")
    folder = args.downloads
    if folder is None:
        env_downloads = os.environ.get("GERP_RPA_DOWNLOADS")
        if env_downloads:
            folder = Path(env_downloads)
        else:
            folder = Path(subprocess.check_output(["xdg-user-dir", "DOWNLOAD"], text=True).strip())
    folder = folder.expanduser().resolve()
    if not folder.is_dir() or folder.is_relative_to(ROOT):
        parser.error("a pasta de downloads deve existir fora do repositório")

    os.umask(0o077)
    signal.signal(signal.SIGTERM, stop)
    window, java = open_java(GerpDisplay(), args.jnlp)
    try:
        if args.todas:
            run_batch(window, folder, args.inicio, args.fim, output, args.responsabilidades)
            return
        pilot = WipCheck(window, args.organizacao)
        pilot.open_report()
        group = pilot.query(forms_date(args.inicio), forms_date(args.fim))
        output, rows = export_validated(pilot, folder, group)
        comparison = " e um código conferido na tela" if group is not None else ""
        print(f"TSV {args.organizacao} validado com {rows} registros{comparison}. Arquivo: {output}")
    finally:
        close_java(java)


if __name__ == "__main__":
    try:
        main()
    except JnlpLoginError as error:
        print(error, file=sys.stderr)
        sys.exit(RENEW_JNLP)
    except (GerpError, OSError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
