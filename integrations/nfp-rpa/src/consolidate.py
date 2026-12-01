"""Valida e consolida exportacoes XLSX do Production Plan [R+F] do N-FP (RPA)."""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

SCHEMA_VERSION = "nfp-rpa@1.0.0"
PLANT_FILE_PATTERN = re.compile(r"Production_Plan_(N[A-Z0-9]+)\.xlsx")
DAY_COLUMN_PATTERN = re.compile(r"\d{2}/\d{2}")


def _normalize_label(value: Any) -> str:
    """Colapsa espacos (inclusive NBSP) e remove espacos nas pontas.

    O N-FP pode emitir 'Plant ', 'Target Id' ou 'Target\u00a0ID'; sem isso o
    cabecalho inteiro e rejeitado e o lote falha so no final.
    """
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\u00a0", " ")).strip()


def _stream_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _cell_at(row: tuple[Any, ...], index: int) -> Any:
    """Leitura tolerante a linhas mais curtas que o cabecalho.

    read_only + reset_dimensions pode produzir linhas de largura menor que o
    header quando as ultimas celulas estao vazias; row[index] estouraria
    IndexError e viraria traceback em vez de ValueError amigavel.
    """
    return row[index] if index < len(row) else None


def _subtotal_patterns(day_indices: list[int], line_column: str | None) -> list[re.Pattern[str]]:
    criteria = "null:null" if line_column is None else f"(?:null:null|{line_column}:{line_column})"
    patterns = []
    for i in day_indices:
        column = get_column_letter(i + 1)
        patterns.append(
            re.compile(
                rf'=SUMIFS\(\$?{column}:\$?{column}\s*,\s*'
                rf'(?:B:B\s*,\s*""\s*,\s*{criteria}\s*,\s*"<> "\s*'
                rf'|{criteria}\s*,\s*"[^"]+"\s*,\s*B:B\s*,\s*"<>"\s*)'
                rf'\)'
            )
        )
    return patterns


def consolidate(files: list[Path]) -> dict[str, Any]:
    if not files:
        raise ValueError("Informe ao menos um arquivo XLSX para consolidacao.")
    columns: list[str] = []
    sources: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str], dict[str, Any]] = {}

    for source_id, path in enumerate(files, 1):
        match = PLANT_FILE_PATTERN.fullmatch(path.name)
        if not match:
            raise ValueError("Nome fora do padrao do exportador.")
        with ZipFile(path) as archive:
            if archive.testzip():
                raise ValueError(f"XLSX corrompido: {path.name}")
        book = load_workbook(path, read_only=True)
        try:
            if book.sheetnames != ["Production_Plan_R+F"]:
                raise ValueError(f"Aba inesperada: {path.name}")
            sheet = book.active
            # O N-FP pode declarar A1 como dimensao de uma planilha inteira.
            sheet.reset_dimensions()
            rows = iter(sheet.rows)
            header = [cell.value for cell in next(rows, ())]
            if len(header) < 3:
                raise ValueError(f"Cabecalho ausente: {path.name}")
            if [_normalize_label(c) for c in header[:2]] != ["Plant", "Target ID"]:
                raise ValueError(f"Cabecalho incompativel: {path.name}")
            day_indices = [
                i
                for i, label in enumerate(header)
                if isinstance(label, str) and DAY_COLUMN_PATTERN.fullmatch(label)
            ]
            dates = [header[i] for i in day_indices]
            if (
                not dates
                or not all(isinstance(label, str) and label.strip() for label in header)
                or day_indices != list(range(day_indices[0], day_indices[-1] + 1))
                or len(set(dates)) != len(dates)
                or (columns and dates != columns)
            ):
                raise ValueError(f"Cabecalho incompativel: {path.name}")
            columns = dates
            tally: Counter[str] = Counter()
            summaries: list[int] = []
            invalid_subtotals = 0
            line_column = (
                get_column_letter(header.index("Line") + 1)
                if "Line" in header
                else None
            )
            expected_formulas = _subtotal_patterns(day_indices, line_column)
            for number, row in enumerate(rows, 2):
                if all(
                    (c := _cell_at(row, i)) is None or c.value is None
                    for i in range(len(header))
                ):
                    # Linha totalmente vazia entre blocos: o openpyxl em
                    # read_only as emite; ignorar e mais seguro que falhar.
                    continue
                plant_cell, target_cell = _cell_at(row, 0), _cell_at(row, 1)
                plant = plant_cell.value if plant_cell is not None else None
                target = target_cell.value if target_cell is not None else None
                days = [_cell_at(row, i) for i in day_indices]
                if (
                    target is None
                    and plant in (None, " ")
                    and all(
                        cell is not None
                        and getattr(cell, "data_type", None) == "f"
                        and isinstance(cell.value, str)
                        and pattern.fullmatch(cell.value)
                        for cell, pattern in zip(days, expected_formulas, strict=True)
                    )
                ):
                    invalid_subtotals += any(
                        "null:null" in str(cell.value) for cell in days
                    )
                    summaries.append(number)
                    continue
                if not all(isinstance(v, str) and v.strip() for v in (plant, target)):
                    raise ValueError(
                        f"Identificacao incompleta: {path.name}, linha {number}"
                    )
                quantities: dict[str, int] = {}
                for day, cell in zip(dates, days, strict=True):
                    if cell is None:
                        continue
                    value = cell.value
                    if value is None:
                        continue
                    if (
                        getattr(cell, "data_type", None) != "n"
                        or type(value) not in (int, float)
                        or value < 0
                        or value != int(value)
                    ):
                        raise ValueError(
                            f"Quantidade inesperada: {path.name}, linha {number}, {day}"
                        )
                    quantities[day] = int(value)
                tally[plant] += 1
                key = (plant, target)
                previous = by_key.get(key)
                if previous is not None:
                    if previous["quantities_by_day"] != quantities:
                        original = (
                            sources[previous["source_id"] - 1]["file"]
                            if previous["source_id"] < source_id
                            else path.name
                        )
                        raise ValueError(
                            f"Quantidades conflitantes: {original}, linha "
                            f"{previous['source_row']}, e {path.name}, linha {number}."
                        )
                    previous.setdefault("additional_sources", []).append(
                        {"source_id": source_id, "source_row": number}
                    )
                else:
                    record: dict[str, Any] = {
                        "source_id": source_id,
                        "source_row": number,
                        "plant": plant,
                        "target_id": target,
                        "quantities_by_day": quantities,
                        "additional_sources": [],
                    }
                    by_key[key] = record
                    records.append(record)
            sources.append(
                {
                    "id": source_id,
                    "file": path.name,
                    "sheet": sheet.title,
                    "sha256": _stream_sha256(path),
                    "requested_plant": match[1],
                    "requested_plant_present": match[1] in tally,
                    "detail_rows": tally.total(),
                    "detail_rows_by_plant": dict(tally),
                    "null_reference_summary_count": invalid_subtotals,
                    "excluded_summary_rows": summaries,
                }
            )
        finally:
            book.close()

    warnings: list[dict[str, Any]] = [
        {
            "code": "requested_plant_absent",
            "source_id": source["id"],
            "requested_plant": source["requested_plant"],
        }
        for source in sources
        if source["detail_rows"] and not source["requested_plant_present"]
    ]
    excluded = sum(source["null_reference_summary_count"] for source in sources)
    if excluded:
        warnings.append(
            {
                "code": "subtotal_formula_null_reference",
                "excluded_row_count": excluded,
            }
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "report": "Production Plan [R+F]",
        "date_columns": columns,
        "day_format": "MM/DD",
        "missing_quantity_policy": "Omitted day keys represent blank cells.",
        "validation": {
            "status": "review_required" if warnings else "structural_checks_passed",
            "warnings": warnings,
        },
        "sources": sources,
        "record_count": len(records),
        "records": records,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".json":
        parser.error("O destino deve ser um arquivo JSON.")
    result = consolidate(args.files)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temp: Path | None = None
    try:
        with NamedTemporaryFile(
            "w", dir=args.output.parent, encoding="utf-8", delete=False
        ) as out:
            temp = Path(out.name)
            json.dump(result, out, ensure_ascii=False, allow_nan=False, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        # os.replace e atomico no mesmo filesystem e nao deixa o destino
        # ausente se o processo morrer entre a escrita e o rename.
        os.replace(temp, args.output)
        temp = None
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    print(f"{result['record_count']} registros salvos em {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())