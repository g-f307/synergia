"""One versioned renderer for preview and transmission; no user HTML."""

import base64
from dataclasses import dataclass
from datetime import datetime
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import urlsplit
from uuid import UUID

from app.email_contracts import EmailAttachment

TEMPLATE_VERSION = "report-email-v16@1.0.0"
ASSETS = Path(__file__).with_name("report_email_assets")
TITLES = {
    "workorder_consolidated": "Workorders consolidadas",
    "oqc_summary": "Sumário OQC",
}
WARNINGS = {
    "coverage_unknown": "A cobertura das fontes não foi determinada.",
    "coverage_partial": "Há dados parciais nas fontes selecionadas.",
    "stale_data": "A atualização dos dados excede o limite configurado.",
    "freshness_unknown": "A atualização relevante das fontes não foi determinada.",
    "no_data": "Não há registros no período selecionado.",
}


@dataclass(frozen=True)
class RenderedReportEmail:
    subject: str
    body: str
    html: str
    template_version: str = TEMPLATE_VERSION


def validate_public_base_url(value: str) -> str:
    try:
        url = urlsplit(value)
        if (
            url.scheme not in {"http", "https"}
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
            or any(ord(c) < 33 or c in '<>"\\' for c in value)
            or url.port is not None
            and not 1 <= url.port <= 65535
        ):
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Invalid EMAIL_REPORT_PUBLIC_BASE_URL") from None
    return value.rstrip("/")


def render_report_email(
    *,
    routine_name: str,
    organization_name: str,
    reports: list[dict],
    attachments: list[EmailAttachment],
    public_base_url: str,
    preview_mode: bool = False,
    is_test: bool = False,
) -> RenderedReportEmail:
    base = validate_public_base_url(public_base_url)
    if not reports or len(reports) > 2:
        raise ValueError("Invalid report set")
    template = Template((ASSETS / "template-v16.html").read_text(encoding="utf-8"))

    def image(name):
        return "data:image/png;base64," + base64.b64encode(
            (ASSETS / name).read_bytes()
        ).decode("ascii")

    cards, links, metadata, text, plain_metadata = [], [], [], [], []
    warning_codes = set()
    for report in reports:
        data = report["data"]
        periodic = data["periodic"]
        first = reports[0]
        if report["organization_id"] != first["organization_id"] or any(
            periodic[key] != first["data"]["periodic"][key]
            for key in ("period_start", "period_end", "timezone", "date_basis")
        ):
            raise ValueError("Mixed report scope or period")
        warning_codes.update(periodic["warnings"])
        title = TITLES[report["report_type"]]
        count = data["count"]
        cards.append(
            '<td class="metric" valign="top" style="padding:18px 20px;">'
            f'<p style="color:#686868;font-size:12px;">{title}</p>'
            f'<p style="font-size:18px;font-weight:600;">{count}</p></td>'
        )
        if preview_mode:
            links.append(
                '<p align="center" style="color:#686868;font-size:13px;">'
                f"{title} — prévia sem persistência "
                "(link da versão oficial gerado no envio)"
                "</p>"
            )
            text.append(f"{title}: {count} (prévia).")
        else:
            report_id = UUID(str(report["report_id"]))
            version = int(report["version"])
            if version < 1:
                raise ValueError("Invalid report version")
            url = f"{base}/reports/{report_id}?version={version}"
            links.append(
                '<p align="center"><a style="display:inline-block;'
                "border-radius:28px;padding:14px 24px;background:#A50034;"
                "color:#FFFFFF;text-decoration:none;"
                f'font-size:14px;" href="{escape(url, quote=True)}">'
                f"{title} · v{version}</a></p>"
            )
            text.append(f"{title}: {count}. {url}")
    periodic = reports[0]["data"]["periodic"]
    updates = [r["data"]["periodic"]["last_updated_at"] for r in reports]
    limiting_update = (
        min(datetime.fromisoformat(value) for value in updates).isoformat()
        if all(updates)
        else None
    )
    for key, value in (
        (
            "Base temporal",
            "Atualização dos registros (updated_at); "
            "não é data de produção ou inspeção",
        ),
        (
            "Período UTC [início, fim)",
            periodic["period_start"] + " — " + periodic["period_end"],
        ),
        ("Fuso da rotina", periodic["timezone"]),
        ("Referência", reports[0]["reference_at"].isoformat()),
        (
            "Atualização limitante das fontes",
            limiting_update or "Não determinada",
        ),
    ):
        plain_metadata.append(f"{key}: {value}")
        metadata.append(
            '<tr><th scope="row" align="left" style="padding:14px 18px;'
            f'color:#686868;font-size:13px;font-weight:400;">{escape(key)}</th>'
            '<td style="padding:14px 18px;font-size:13px;">'
            f"{escape(str(value))}</td></tr>"
        )
    warnings = [WARNINGS[code] for code in sorted(warning_codes)]
    warning_html = "".join(
        f'<p style="padding:14px;background:#FFF4DB;color:#563700;">{escape(w)}</p>'
        for w in warnings
    )
    listed = "".join(
        f"<li>{escape(a.filename)} — {len(a.content)} bytes — SHA-256 "
        f'<span style="word-break:break-all;">{a.sha256}</span></li>'
        for a in attachments
    )
    html = template.substitute(
        logo=image("synergia-logo-white.png"),
        footer=image("synergia-footer-v15.png"),
        name=escape(routine_name),
        organization=escape(organization_name),
        cards="".join(cards),
        metadata="".join(metadata),
        warnings=warning_html,
        attachments=listed,
        links="".join(links),
    )
    if len(html.encode("utf-8")) > 262144:
        raise ValueError("report_email_html_limit")
    prefix = "[TESTE] " if is_test else ""
    subject = f"{prefix}SYNERGIA — {routine_name}"
    body = "\n".join(
        [routine_name, organization_name, *plain_metadata, *warnings, *text]
    )
    return RenderedReportEmail(subject=subject, body=body, html=html)
