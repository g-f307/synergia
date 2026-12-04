"""Render a clearly synthetic visual example, with no DB or network access."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.email_contracts import EmailAttachment  # noqa: E402
from app.report_email_rendering import render_report_email  # noqa: E402
from app.reports import ReportDataResponse, _export_payload  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--long-name", action="store_true")
    args = parser.parse_args()
    item = ReportDataResponse.model_validate(
        json.loads(
            (ROOT / "data/synthetic/report_email_preview.json").read_text(
                encoding="utf-8"
            )
        )
    ).model_dump()
    content, mime, name = _export_payload(item, "json")
    rendered = render_report_email(
        routine_name="EXEMPLO SINTÉTICO — Consolidação por período",
        organization_name=(
            "Organização sintética com nome extenso " * 8
            if args.long_name
            else "Organização sintética"
        ),
        reports=[item],
        attachments=[EmailAttachment(name, mime.split(";")[0], content)],
        public_base_url="https://app.example.invalid",
    )
    # Exclusive creation avoids overwriting an unrelated document.
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(rendered.html)
    print(args.output)


if __name__ == "__main__":
    main()
