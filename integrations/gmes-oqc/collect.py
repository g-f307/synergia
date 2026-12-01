import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qsl, urlsplit
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, ZipFile
from zlib import error as ZipCompressionError

from dotenv import load_dotenv
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from playwright.async_api import (
    BrowserContext,
    Download,
    Locator,
    Page,
    Response,
    Route,
    async_playwright,
    expect,
)
from playwright.async_api import (
    Error as PlaywrightError,
)
from playwright.async_api import (
    TimeoutError as PlaywrightTimeoutError,
)

WORKSPACE = Path(__file__).resolve().parent
OUTPUT_DIRECTORY = WORKSPACE / "downloads"
ACTION_TIMEOUT = 25_000
SEARCH_TIMEOUT = 120_000
TOTAL_DECISION_TAB = "#uncontrolled-tab-example-tabpane-OQC2250_TV"
TOTAL_DECISION_SEARCH = "/api/TVInspTotalDecision/exSearch"


class CollectionError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    url: str
    user_id: str = field(repr=False)
    password: str = field(repr=False)
    headless: bool


def origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urlsplit(url)
    return (
        parsed.scheme,
        parsed.hostname,
        parsed.port or {"http": 80, "https": 443}.get(parsed.scheme),
    )


def load_config() -> Config:
    load_dotenv(WORKSPACE / ".env", interpolate=False)
    url = os.getenv("GMES_URL", "")
    user_id = os.getenv("GMES_USER_ID", "")
    password = os.getenv("GMES_PASSWORD", "")
    headless = os.getenv("GMES_HEADLESS", "true")
    if not all((url, user_id, password)):
        raise CollectionError(
            "Configure GMES_URL, GMES_USER_ID e GMES_PASSWORD no .env."
        )

    try:
        parsed = urlsplit(url)
        origin(url)
    except ValueError:
        raise CollectionError("O endereço em GMES_URL é inválido.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise CollectionError(
            "Configure GMES_URL com o endereço de login, sem parâmetros ou credenciais."
        )
    if headless not in {"true", "false"}:
        raise CollectionError("GMES_HEADLESS deve ser true ou false.")

    return Config(url, user_id, password, headless == "true")


def oqc_management(page: Page) -> Locator:
    return page.get_by_text("OQC Management", exact=True).first


async def open_oqc(context: BrowserContext, page: Page, link: Locator) -> Page:
    opened_pages: asyncio.Queue[Page] = asyncio.Queue()

    async def wait_for_management(tab: Page) -> Page:
        await oqc_management(tab).wait_for(state="visible")
        return tab

    async def wait_for_new_tab() -> Page:
        new_tab = await asyncio.wait_for(opened_pages.get(), ACTION_TIMEOUT / 1000)
        return await wait_for_management(new_tab)

    context.on("page", opened_pages.put_nowait)
    tasks = [
        asyncio.create_task(wait_for_management(page)),
        asyncio.create_task(wait_for_new_tab()),
    ]
    try:
        await link.click()
        for task in asyncio.as_completed(tasks):
            try:
                return await task
            except (PlaywrightError, TimeoutError):
                continue
        raise CollectionError("O menu OQC Management não apareceu.")
    finally:
        context.remove_listener("page", opened_pages.put_nowait)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def select_all(page: Page, pane: Locator) -> None:
    label = pane.get_by_text(re.compile(r"^Organization\s*\*?$", re.I)).first
    field = label.locator(
        'xpath=ancestor::*[.//select or .//*[@role="combobox"] or '
        './/*[contains(concat(" ", normalize-space(@class), " "), " wj-combobox ")]][1]'
    )
    await field.wait_for(state="visible")

    native_select = field.locator("select:visible").first
    if await native_select.count():
        await native_select.select_option(label="ALL")
        await expect(native_select.locator("option:checked")).to_have_text(
            "ALL", timeout=ACTION_TIMEOUT
        )
        return

    opener = field.locator(
        ".wj-input-group-btn button:visible, "
        'button[aria-haspopup]:visible, [role="combobox"]:visible'
    ).last
    await opener.click()
    role_option = page.get_by_role("option", name="ALL", exact=True)
    wijmo_option = page.locator(".wj-listbox-item:visible").filter(
        has_text=re.compile(r"^\s*ALL\s*$")
    )
    await role_option.or_(wijmo_option).and_(page.locator(":visible")).click()

    value = field.locator(
        'input.wj-form-control, input[role="combobox"], input:not([type="hidden"])'
    ).first
    if await value.count():
        await expect(value).to_have_value("ALL", timeout=ACTION_TIMEOUT)
    else:
        combo = field.get_by_role("combobox")
        if await combo.get_attribute("aria-valuetext") is not None:
            await expect(combo).to_have_attribute(
                "aria-valuetext", "ALL", timeout=ACTION_TIMEOUT
            )
        else:
            await expect(combo).to_have_text("ALL", timeout=ACTION_TIMEOUT)


async def search(page: Page, pane: Locator) -> int:
    oqc_origin = origin(page.url)

    def is_search_result(response: Response) -> bool:
        if (
            response.request.method != "POST"
            or urlsplit(response.url).path != TOTAL_DECISION_SEARCH
            or origin(response.url) != oqc_origin
        ):
            return False
        try:
            payload = response.request.post_data_json
        except (ValueError, PlaywrightError):
            return False
        # The portal also uses this path for auxiliary requests without a period.
        return (
            isinstance(payload, dict) and {"PERIOD_FROM", "PERIOD_TO"} <= payload.keys()
        )

    async with page.expect_response(
        is_search_result, timeout=SEARCH_TIMEOUT
    ) as pending:
        await pane.get_by_role("button", name="Search", exact=True).click()

    response = await pending.value
    if not response.ok:
        raise CollectionError(
            f"A pesquisa do GMES respondeu com HTTP {response.status}."
        )
    try:
        result = await response.json()
    except (ValueError, PlaywrightError):
        raise CollectionError(
            "O GMES retornou uma resposta inválida para a pesquisa."
        ) from None

    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list):
        raise CollectionError("O GMES não confirmou os registros da pesquisa.")

    row_count = len(rows)
    status = re.compile(rf"^\s*\[?{row_count}\]?\s+rows?\s+searched\.?\s*$", re.I)
    await expect(
        page.locator(".txt_notice_message:visible").filter(has_text=status)
    ).to_be_visible(timeout=SEARCH_TIMEOUT)
    return row_count


def encode_excel_value(value: object) -> str:
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    raise TypeError("O XLSX contém um tipo de célula que não pode ser convertido.")


async def save_json(download: Download, row_count: int) -> Path:
    if Path(download.suggested_filename).suffix.lower() != ".xlsx":
        raise CollectionError("O portal não retornou um arquivo .xlsx.")

    OUTPUT_DIRECTORY.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(prefix=".total-decision-", dir=OUTPUT_DIRECTORY) as staging:
        workbook = Path(staging) / "export.xlsx"
        await download.save_as(workbook)
        workbook.chmod(0o600)

        try:
            with ZipFile(workbook) as bundle:
                required = ("[Content_Types].xml", "xl/workbook.xml")
                if (
                    not all(bundle.getinfo(part).file_size for part in required)
                    or bundle.testzip() is not None
                ):
                    raise BadZipFile
            source = load_workbook(workbook, read_only=True, keep_links=False)
            try:
                sheets = [
                    {
                        "name": sheet.title,
                        "rows": list(sheet.iter_rows(values_only=True)),
                    }
                    for sheet in source.worksheets
                ]
                if not sheets:
                    raise BadZipFile
            finally:
                source.close()
        except (
            BadZipFile,
            InvalidFileException,
            KeyError,
            ParseError,
            RuntimeError,
            ValueError,
            ZipCompressionError,
        ):
            raise CollectionError(
                "O download não contém uma planilha XLSX válida."
            ) from None

        result = {
            "collected_at": datetime.now(UTC).isoformat(),
            "organization": "ALL",
            "searched_rows": row_count,
            "sheets": sheets,
        }
        json_file = Path(staging) / "total-decision.json"
        try:
            with json_file.open("w", encoding="utf-8") as output:
                json.dump(
                    result,
                    output,
                    ensure_ascii=False,
                    allow_nan=False,
                    default=encode_excel_value,
                    indent=2,
                )
                output.write("\n")
        except (TypeError, ValueError):
            raise CollectionError(
                "Não foi possível converter o conteúdo do XLSX para JSON."
            ) from None
        json_file.chmod(0o600)
        # Replace the previous result before TemporaryDirectory removes the workbook.
        return json_file.replace(OUTPUT_DIRECTORY / json_file.name)


async def collect(config: Config) -> tuple[int, Path]:
    step = "iniciar o Chromium"
    password_in_query = False

    async def guard_password(route: Route) -> None:
        nonlocal password_in_query
        query = urlsplit(route.request.url).query
        if any(
            name.casefold() == "password"
            for name, _ in parse_qsl(query, keep_blank_values=True)
        ):
            password_in_query = True
            await route.abort()
        else:
            await route.continue_()

    async with async_playwright() as playwright:
        browser = None
        try:
            browser = await playwright.chromium.launch(
                channel="chromium", headless=config.headless
            )
            context = await browser.new_context(
                accept_downloads=True,
                viewport={"width": 1500, "height": 850},
            )
            context.set_default_timeout(ACTION_TIMEOUT)
            await context.route("**/*", guard_password)

            step = "abrir a página do GMES"
            page = await context.new_page()
            response = await page.goto(config.url, wait_until="domcontentloaded")
            if (
                response is None
                or not response.ok
                or origin(page.url) != origin(config.url)
            ):
                raise CollectionError(
                    "O endereço do GMES não carregou na origem configurada."
                )

            step = "autenticar no GMES"
            await page.get_by_placeholder("USER ID", exact=True).fill(config.user_id)
            await page.get_by_placeholder("PASSWORD", exact=True).fill(config.password)
            await page.get_by_role("button", name="Login", exact=True).click()
            oqc_link = page.locator("#topNavArea").get_by_text("OQC", exact=True)
            await oqc_link.wait_for(state="visible")

            step = "abrir OQC"
            clock = page.locator('.clock_box [aria-expanded="true"]:visible').first
            if await clock.count():
                await clock.click()
            oqc_page = await open_oqc(context, page, oqc_link)

            step = "abrir OQC Management"
            await oqc_management(oqc_page).click()

            step = "expandir o menu Total Decision"
            sidebar = oqc_page.locator("#mes_container")
            total_decision = re.compile(r"^\s*Total\s+Decision\s*$")
            group = sidebar.locator(".card-header button:visible").filter(
                has_text=total_decision
            )
            card = group.locator("xpath=../..")
            item = card.locator("a:visible").filter(has_text=total_decision)
            if not await item.is_visible():
                await group.click()

            step = "abrir a consulta Total Decision"
            await item.click()
            pane = oqc_page.locator(TOTAL_DECISION_TAB)
            await pane.wait_for(state="visible")

            step = "selecionar Organization = ALL"
            await select_all(oqc_page, pane)

            step = "aguardar o resultado da consulta"
            row_count = await search(oqc_page, pane)

            step = "baixar o XLSX e gerar o JSON"
            async with oqc_page.expect_download(
                timeout=SEARCH_TIMEOUT
            ) as pending_download:
                await pane.locator("button.btn_excel:visible").click()
            return row_count, await save_json(await pending_download.value, row_count)

        except (CollectionError, PlaywrightError, AssertionError, OSError) as error:
            if password_in_query:
                raise CollectionError(
                    "O portal tentou incluir a senha na URL. "
                    "A requisição foi bloqueada."
                ) from None
            if isinstance(error, CollectionError):
                detail = str(error)
            elif isinstance(error, (PlaywrightTimeoutError, AssertionError)):
                detail = "tempo limite excedido"
            else:
                detail = "verifique o portal e a configuração"
            raise CollectionError(f"Falha ao {step} ({detail}).") from None
        finally:
            if browser is not None:
                await browser.close()


def main() -> int:
    try:
        row_count, result = asyncio.run(collect(load_config()))
    except CollectionError as error:
        print(error, file=sys.stderr)
        return 1
    print(f"GMES/OQC consultado com Organization = ALL ({row_count} registros).")
    print(f"JSON atualizado em {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
