"""GMES/OQC Total Decision RPA collector (standalone CLI + Synergia worker contract gmes-rpa@1.0.0)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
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
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

WORKSPACE = Path(__file__).resolve().parent
OUTPUT_DIRECTORY = WORKSPACE / "downloads"
ACTION_TIMEOUT = 25_000
SEARCH_TIMEOUT = 120_000
TOTAL_DECISION_TAB = "#uncontrolled-tab-example-tabpane-OQC2250_TV"
TOTAL_DECISION_SEARCH = "/api/TVInspTotalDecision/exSearch"
SCHEMA_VERSION = "gmes-rpa@1.0.0"
RUNNER_VERSION = "1.0.0"
EXIT_CODE_AWAITING_AUTH = 2


class CollectionError(Exception):
    pass


class AuthenticationRequiredError(CollectionError):
    pass


@dataclass(frozen=True)
class Config:
    url: str
    user_id: str = field(repr=False)
    password: str = field(repr=False)
    headless: bool
    organization: str = "ALL"
    period_from: str | None = None
    period_to: str | None = None
    output_dir: Path | None = None
    manifest_json: Path | None = None


def origin(url: str) -> tuple[str, str | None, int | None]:
    parsed = urlsplit(url)
    return (
        parsed.scheme,
        parsed.hostname,
        parsed.port or {"http": 80, "https": 443}.get(parsed.scheme),
    )


def _format_iso_period(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    text = raw.strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise CollectionError(f"Data inválida para período: {text}") from None


def load_config() -> Config:
    load_dotenv(WORKSPACE / ".env", interpolate=False)
    url = os.getenv("GMES_URL", "").strip()
    user_id = os.getenv("GMES_USER_ID", "").strip()
    password = os.getenv("GMES_PASSWORD", "").strip()
    headless = os.getenv("GMES_HEADLESS", "true").strip().lower()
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

    out_dir_raw = (os.getenv("GMES_RPA_OUTPUT_DIR") or "").strip()
    manifest_raw = (os.getenv("GMES_RPA_MANIFEST_JSON") or "").strip()
    organization = (os.getenv("GMES_RPA_ORGANIZATION") or "ALL").strip() or "ALL"
    period_from = _format_iso_period(os.getenv("GMES_RPA_PERIOD_FROM"))
    period_to = _format_iso_period(os.getenv("GMES_RPA_PERIOD_TO"))

    return Config(
        url=url,
        user_id=user_id,
        password=password,
        headless=(headless == "true"),
        organization=organization,
        period_from=period_from,
        period_to=period_to,
        output_dir=Path(out_dir_raw) if out_dir_raw else None,
        manifest_json=Path(manifest_raw) if manifest_raw else None,
    )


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


async def select_organization(
    page: Page, pane: Locator, target: str = "ALL"
) -> list[str]:
    label = pane.get_by_text(re.compile(r"^Organization\s*\*?$", re.I)).first
    field_el = label.locator(
        'xpath=ancestor::*[.//select or .//*[@role="combobox"] or '
        './/*[contains(concat(" ", normalize-space(@class), " "), " wj-combobox ")]][1]'
    )
    await field_el.wait_for(state="visible")

    native_select = field_el.locator("select:visible").first
    if await native_select.count():
        discovered = [
            text.strip()
            for text in await native_select.locator("option").all_inner_texts()
            if text.strip()
        ]
        await native_select.select_option(label=target)
        await expect(native_select.locator("option:checked")).to_have_text(
            target, timeout=ACTION_TIMEOUT
        )
        return [o for o in discovered if o.upper() != "ALL"]

    opener = field_el.locator(
        ".wj-input-group-btn button:visible, "
        'button[aria-haspopup]:visible, [role="combobox"]:visible'
    ).last
    await opener.click()
    options_loc = page.locator(".wj-listbox-item:visible, [role='option']:visible")
    discovered = [t.strip() for t in await options_loc.all_inner_texts() if t.strip()]

    role_option = page.get_by_role("option", name=target, exact=True)
    wijmo_option = page.locator(".wj-listbox-item:visible").filter(
        has_text=re.compile(rf"^\s*{re.escape(target)}\s*$")
    )
    await role_option.or_(wijmo_option).and_(page.locator(":visible")).first.click()

    value = field_el.locator(
        'input.wj-form-control, input[role="combobox"], input:not([type="hidden"])'
    ).first
    if await value.count():
        await expect(value).to_have_value(target, timeout=ACTION_TIMEOUT)
    else:
        combo = field_el.get_by_role("combobox")
        if await combo.get_attribute("aria-valuetext") is not None:
            await expect(combo).to_have_attribute(
                "aria-valuetext", target, timeout=ACTION_TIMEOUT
            )
        else:
            await expect(combo).to_have_text(target, timeout=ACTION_TIMEOUT)
    return [o for o in discovered if o.upper() != "ALL"]


async def select_all(page: Page, pane: Locator) -> None:
    await select_organization(page, pane, "ALL")


def _format_for_input(iso_date: str, existing_value: str) -> str:
    parsed = date.fromisoformat(iso_date)
    sample = existing_value.strip()
    if re.match(r"^\d{4}/\d{2}/\d{2}$", sample):
        return parsed.strftime("%Y/%m/%d")
    if re.match(r"^\d{2}/\d{2}/\d{4}$", sample):
        return parsed.strftime("%m/%d/%Y")
    if re.match(r"^\d{1,2}/\d{1,2}/\d{4}$", sample):
        return f"{parsed.month}/{parsed.day}/{parsed.year}"
    if re.match(r"^\d{8}$", sample):
        return parsed.strftime("%Y%m%d")
    return parsed.isoformat()


_EN_MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}


def _parse_calendar_month(label_text: str) -> tuple[int, int] | None:
    parts = label_text.strip().split()
    if len(parts) == 2 and parts[0].lower() in _EN_MONTHS and parts[1].isdigit():
        return int(parts[1]), _EN_MONTHS[parts[0].lower()]
    return None


async def _pick_wijmo_calendar_date(cal: Locator, target: date) -> None:
    month_loc = cal.locator('[wj-part="span-month"]').first
    for _ in range(36):
        raw_month = (await month_loc.inner_text()).strip()
        cur = _parse_calendar_month(raw_month)
        if cur is None:
            raise CollectionError(
                f"Cabeçalho de mês inesperado no calendário Period: {raw_month!r}."
            )
        if cur == (target.year, target.month):
            break
        if cur > (target.year, target.month):
            await cal.locator('[wj-part="btn-prev"]').first.click()
        else:
            await cal.locator('[wj-part="btn-next"]').first.click()
        await expect(month_loc).not_to_have_text(raw_month, timeout=ACTION_TIMEOUT)
    day_cell = (
        cal.locator(
            'table[wj-part="tbl-month"] td:not(.wj-day-othermonth):not(.wj-header)'
        )
        .filter(has_text=re.compile(rf"^\s*{target.day}\s*$"))
        .first
    )
    await day_cell.click(timeout=ACTION_TIMEOUT)


async def apply_period(
    page: Page, pane: Locator, period_from: str | None, period_to: str | None
) -> None:
    if not period_from or not period_to:
        return
    label = pane.get_by_text(re.compile(r"^Period\s*\*?$", re.I)).first
    if not await label.count():
        raise CollectionError("Campo Period não encontrado na tela Total Decision.")
    container = label.locator(
        'xpath=ancestor::*[count(.//input[not(@type="hidden")]) >= 2][1]'
    )
    if not await container.count():
        raise CollectionError("Container de datas do campo Period não encontrado.")
    inputs = container.locator('input:not([type="hidden"]):visible')
    if await inputs.count() < 2:
        raise CollectionError("Inputs visíveis do filtro Period não encontrados.")

    targets: list[tuple[int, str, str]] = []
    needs_change = False
    for idx, iso_target in ((0, period_from), (1, period_to)):
        current = (await inputs.nth(idx).input_value()).strip()
        target_val = _format_for_input(iso_target, current)
        targets.append((idx, iso_target, target_val))
        if current != target_val:
            needs_change = True
    if not needs_change:
        return

    cal_btn = container.locator("button:has(.wj-glyph-calendar):visible").first
    if not await inputs.nth(0).is_editable() and await cal_btn.count():
        await cal_btn.click(timeout=ACTION_TIMEOUT)
        popup = page.locator(".wj-popup:visible").first
        await popup.wait_for(state="visible", timeout=ACTION_TIMEOUT)
        calendars = popup.locator(".wj-calendar")
        if await calendars.count() < 2:
            raise CollectionError("Calendários de período não encontrados no popup.")
        for idx, iso_target, _target_val in targets:
            await _pick_wijmo_calendar_date(
                calendars.nth(idx), date.fromisoformat(iso_target)
            )
        if await popup.is_visible():
            await page.keyboard.press("Escape")
    else:
        for idx, _iso_target, target_val in targets:
            field_input = inputs.nth(idx)
            if not await field_input.is_editable():
                raise CollectionError(
                    "Campo Period não está editável na tela Total Decision."
                )
            await field_input.click(timeout=ACTION_TIMEOUT)
            await page.keyboard.press("Control+a")
            await page.keyboard.type(target_val, delay=15)
            await page.keyboard.press("Tab")

    for idx, _iso_target, target_val in targets:
        try:
            await expect(inputs.nth(idx)).to_have_value(target_val, timeout=5_000)
        except AssertionError:
            applied = (await inputs.nth(idx).input_value()).strip()
            raise CollectionError(
                f"Filtro Period não aceitou a data solicitada ({target_val}; atual={applied!r})."
            ) from None


async def search(
    page: Page, pane: Locator
) -> tuple[int, list[dict[str, Any]], dict[str, Any]]:
    oqc_origin = origin(page.url)
    captured_payload: dict[str, Any] = {}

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
        if isinstance(payload, dict) and {"PERIOD_FROM", "PERIOD_TO"} <= payload.keys():
            captured_payload.update(payload)
            return True
        return False

    async with page.expect_response(
        is_search_result, timeout=SEARCH_TIMEOUT
    ) as pending:
        await pane.get_by_role("button", name="Search", exact=True).click()

    response = await pending.value
    if response.status in {401, 403}:
        raise AuthenticationRequiredError(
            "Sessão expirada ou acesso recusado na pesquisa."
        )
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
    return row_count, [r for r in rows if isinstance(r, dict)], captured_payload


def encode_excel_value(value: object) -> str:
    if isinstance(value, (date, time)):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    raise TypeError("O XLSX contém um tipo de célula que não pode ser convertido.")


MAX_XLSX_COMPRESSED_BYTES = 50 * 1024 * 1024
MAX_XLSX_UNCOMPRESSED_BYTES = 150 * 1024 * 1024
MAX_XLSX_ZIP_ENTRIES = 200
MAX_XLSX_SHEETS = 20
MAX_XLSX_ROWS = 100_000
MAX_XLSX_COLS = 200
MAX_XLSX_CELLS = 5_000_000


def validate_and_parse_xlsx(workbook_path: Path) -> list[dict[str, Any]]:
    try:
        if workbook_path.stat().st_size > MAX_XLSX_COMPRESSED_BYTES:
            raise CollectionError("Planilha XLSX excede o limite de tamanho comprimido.")
        with ZipFile(workbook_path) as bundle:
            infos = bundle.infolist()
            if len(infos) > MAX_XLSX_ZIP_ENTRIES:
                raise CollectionError("Planilha XLSX excede o limite de entradas ZIP.")
            if sum(info.file_size for info in infos) > MAX_XLSX_UNCOMPRESSED_BYTES:
                raise CollectionError(
                    "Planilha XLSX excede o limite de tamanho descompactado."
                )
            required = ("[Content_Types].xml", "xl/workbook.xml")
            if (
                not all(bundle.getinfo(part).file_size for part in required)
                or bundle.testzip() is not None
            ):
                raise BadZipFile
        source = load_workbook(workbook_path, read_only=True, keep_links=False)
        try:
            if len(source.worksheets) > MAX_XLSX_SHEETS:
                raise CollectionError("Planilha XLSX excede o limite de abas.")
            sheets: list[dict[str, Any]] = []
            total_rows = 0
            total_cells = 0
            for sheet in source.worksheets:
                sheet_rows = []
                for row in sheet.iter_rows(values_only=True):
                    total_rows += 1
                    if total_rows > MAX_XLSX_ROWS:
                        raise CollectionError(
                            "Planilha XLSX excede o limite máximo de linhas."
                        )
                    if len(row) > MAX_XLSX_COLS:
                        raise CollectionError(
                            "Planilha XLSX excede o limite máximo de colunas."
                        )
                    total_cells += len(row)
                    if total_cells > MAX_XLSX_CELLS:
                        raise CollectionError(
                            "Planilha XLSX excede o limite máximo de células."
                        )
                    sheet_rows.append(row)
                sheets.append({"name": sheet.title, "rows": sheet_rows})
            if not sheets:
                raise BadZipFile
            return sheets
        finally:
            source.close()
    except CollectionError:
        raise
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


def count_xlsx_data_rows(sheets: list[dict[str, Any]]) -> int:
    """Count non-empty data rows in the primary worksheet excluding header and
    summary rows (Total Decision exports use 2 header rows + 1 summary row,
    with data starting at row 4)."""
    if not sheets:
        return 0
    rows = sheets[0].get("rows") or []
    if len(rows) <= 1:
        return 0
    header_row_0 = [str(c or "").strip().lower() for c in rows[0]]
    is_total_decision_layout = len(rows) >= 3 and (
        any(c is None for c in rows[0])
        or any(
            h in {"organization", "oqc lot", "total decision", "lot id"}
            for h in header_row_0
        )
    )
    start_idx = 3 if is_total_decision_layout else 1
    data_rows = 0
    for row in rows[start_idx:]:
        if not any(cell is not None and str(cell).strip() != "" for cell in row):
            continue
        first_non_empty = next(
            (
                str(cell).strip().lower()
                for cell in row
                if cell is not None and str(cell).strip()
            ),
            "",
        )
        if first_non_empty in {"total", "sum", "subtotal"}:
            continue
        data_rows += 1
    return data_rows


async def save_json(
    download: Download,
    row_count: int,
    *,
    organization: str = "ALL",
    discovered_organizations: list[str] | None = None,
    period_from: str | None = None,
    period_to: str | None = None,
    search_rows: list[dict[str, Any]] | None = None,
    search_payload: dict[str, Any] | None = None,
    output_dir: Path | None = None,
    manifest_json: Path | None = None,
) -> Path:
    if Path(download.suggested_filename).suffix.lower() != ".xlsx":
        raise CollectionError("O portal não retornou um arquivo .xlsx.")

    target_dir = output_dir or OUTPUT_DIRECTORY
    target_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(target_dir, 0o700)

    with TemporaryDirectory(prefix=".total-decision-", dir=target_dir) as staging:
        workbook = Path(staging) / "export.xlsx"
        await download.save_as(workbook)
        workbook.chmod(0o600)

        sheets = validate_and_parse_xlsx(workbook)
        if manifest_json is not None:
            if isinstance(search_payload, dict):
                raw_judge = (
                    search_payload.get("JUDGE")
                    or search_payload.get("JUDGE_LIST")
                    or search_payload.get("TOTAL_DECISION_RESULT")
                )
                if raw_judge:
                    judge_tokens = {
                        tok.strip().upper()
                        for tok in str(raw_judge).split(",")
                        if tok.strip()
                    }
                    required_judges = {"OK", "NG", "HOLD", "TEST", "PROGRESS"}
                    if judge_tokens and not (required_judges <= judge_tokens):
                        raise CollectionError(
                            f"Filtro de decisão restrito detectado ({raw_judge})."
                        )
            xlsx_data_rows = count_xlsx_data_rows(sheets)
            max_live_delta = max(5, int(row_count * 0.05))
            if xlsx_data_rows < row_count:
                raise CollectionError(
                    f"XLSX exportado truncado: pesquisa retornou {row_count} linhas "
                    f"mas a planilha contém apenas {xlsx_data_rows}."
                )
            if xlsx_data_rows > row_count + max_live_delta:
                raise CollectionError(
                    f"XLSX exportado excede a tolerância de novos lotes em tempo real "
                    f"(pesquisa={row_count}, xlsx={xlsx_data_rows})."
                )
        xlsx_bytes = workbook.read_bytes()
        xlsx_sha256 = hashlib.sha256(xlsx_bytes).hexdigest()
        collected_at = datetime.now(UTC).isoformat()

        result = {
            "collected_at": collected_at,
            "organization": organization,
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
        final_json = json_file.replace(target_dir / json_file.name)

        if manifest_json is not None:
            xlsx_final_name = "total-decision.xlsx"
            xlsx_staged = Path(staging) / xlsx_final_name
            xlsx_staged.write_bytes(xlsx_bytes)
            xlsx_staged.chmod(0o600)
            xlsx_staged.replace(target_dir / xlsx_final_name)

            rows_list = search_rows or []
            if rows_list:
                rows_staged = Path(staging) / "search_rows.json"
                rows_staged.write_text(
                    json.dumps(rows_list, ensure_ascii=False), encoding="utf-8"
                )
                rows_staged.chmod(0o600)
                rows_staged.replace(target_dir / "search_rows.json")

            source_org_ids = sorted(
                {str(r["ORG_ID"]).strip() for r in rows_list if r.get("ORG_ID")}
            )
            source_line_ids = sorted(
                {str(r["LINE_ID"]).strip() for r in rows_list if r.get("LINE_ID")}
            )
            prod_dates = sorted(
                {
                    str(r["PROD_DATE"]).strip()[:10]
                    for r in rows_list
                    if r.get("PROD_DATE") and len(str(r["PROD_DATE"]).strip()) >= 10
                }
            )
            today_iso = datetime.now(UTC).date().isoformat()
            payload = search_payload or {}
            raw_judge = (
                payload.get("OQC_RSLT")
                or payload.get("JUDGE")
                or payload.get("TOTAL_DECISION_RESULT")
            )
            judge_filter = (
                ",".join(str(v) for v in raw_judge)
                if isinstance(raw_judge, list)
                else (str(raw_judge).strip() if raw_judge else "ALL")
            )
            manifest_payload = {
                "schema_version": SCHEMA_VERSION,
                "status": "ok",
                "runner_version": RUNNER_VERSION,
                "collected_at": collected_at,
                "organization": organization,
                "period_from": _format_iso_period(period_from) or today_iso,
                "period_to": _format_iso_period(period_to) or today_iso,
                "searched_rows": row_count,
                "xlsx_data_rows": count_xlsx_data_rows(sheets),
                "xlsx_filename": xlsx_final_name,
                "xlsx_sha256": xlsx_sha256,
                "discovered_organizations": discovered_organizations or [],
                "judge_filter": judge_filter,
                "source_org_ids": source_org_ids,
                "source_line_ids": source_line_ids,
                "earliest_prod_date": prod_dates[0] if prod_dates else None,
            }
            manifest_staged = Path(staging) / "manifest.json"
            manifest_staged.write_text(
                json.dumps(manifest_payload, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            manifest_staged.chmod(0o600)
            manifest_staged.replace(manifest_json)

        return final_json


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
                channel="chromium",
                headless=config.headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            context = await browser.new_context(
                accept_downloads=True,
                viewport={"width": 1500, "height": 850},
                timezone_id=os.getenv("GMES_RPA_TIMEZONE", "America/Manaus"),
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
            # Filter visible + first to avoid strict-mode violation when duplicate OQC nodes exist.
            oqc_link = (
                page.locator("#topNavArea")
                .get_by_text("OQC", exact=True)
                .and_(page.locator(":visible"))
                .first
            )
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

            step = f"selecionar Organization = {config.organization}"
            discovered_orgs = await select_organization(
                oqc_page, pane, config.organization
            )

            if config.period_from and config.period_to:
                step = f"preencher Period ({config.period_from}..{config.period_to})"
                await apply_period(
                    oqc_page, pane, config.period_from, config.period_to
                )

            step = "aguardar o resultado da consulta"
            row_count, search_rows, search_payload = await search(oqc_page, pane)
            sent_from = _format_iso_period(str(search_payload.get("PERIOD_FROM") or ""))
            sent_to = _format_iso_period(str(search_payload.get("PERIOD_TO") or ""))
            if config.period_from and sent_from and sent_from != config.period_from:
                raise CollectionError(
                    f"Período inicial enviado ({sent_from}) diverge do solicitado "
                    f"({config.period_from})."
                )
            if config.period_to and sent_to and sent_to != config.period_to:
                raise CollectionError(
                    f"Período final enviado ({sent_to}) diverge do solicitado "
                    f"({config.period_to})."
                )

            step = "baixar o XLSX e gerar o JSON"
            async with oqc_page.expect_download(
                timeout=SEARCH_TIMEOUT
            ) as pending_download:
                await pane.locator("button.btn_excel:visible").click()
            result_path = await save_json(
                await pending_download.value,
                row_count,
                organization=config.organization,
                discovered_organizations=discovered_orgs,
                period_from=str(
                    search_payload.get("PERIOD_FROM") or config.period_from or ""
                ),
                period_to=str(
                    search_payload.get("PERIOD_TO") or config.period_to or ""
                ),
                search_rows=search_rows,
                search_payload=search_payload,
                output_dir=config.output_dir,
                manifest_json=config.manifest_json,
            )
            return row_count, result_path

        except AuthenticationRequiredError:
            raise
        except (CollectionError, PlaywrightError, AssertionError, OSError) as error:
            if password_in_query:
                raise CollectionError(
                    "O portal tentou incluir a senha na URL. A requisição foi bloqueada."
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
        cfg = load_config()
        row_count, result = asyncio.run(collect(cfg))
    except AuthenticationRequiredError as error:
        print(error, file=sys.stderr)
        return EXIT_CODE_AWAITING_AUTH
    except CollectionError as error:
        print(error, file=sys.stderr)
        return 1
    print(
        f"GMES/OQC consultado com Organization = {cfg.organization} ({row_count} registros)."
    )
    print(f"JSON atualizado em {result}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
