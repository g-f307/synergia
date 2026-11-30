"""Valida e consolida exportações do Production Plan R+F."""
import argparse
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter


def consolidate(files):
    columns, sources, records = [], [], []
    by_key = {}
    for source_id, path in enumerate(files, 1):
        match = re.fullmatch(r"Production_Plan_(N[A-Z0-9]+)\.xlsx", path.name)
        if not match:
            raise ValueError("Nome fora do padrão do exportador.")
        with ZipFile(path) as archive:
            if archive.testzip():
                raise ValueError(f"XLSX corrompido: {path.name}")
        book = load_workbook(path, read_only=True)
        try:
            if book.sheetnames != ["Production_Plan_R+F"]:
                raise ValueError(f"Aba inesperada: {path.name}")
            sheet = book.active
            # O NFP pode declarar A1 como dimensão de uma planilha inteira.
            sheet.reset_dimensions()
            rows = iter(sheet.rows)
            header = [c.value for c in next(rows, ())]
            day_indices = [i for i, label in enumerate(header)
                           if isinstance(label, str) and re.fullmatch(r"\d{2}/\d{2}", label)]
            dates = [header[i] for i in day_indices]
            if (header[:2] != ["Plant", "Target ID"] or not dates
                    or not all(isinstance(label, str) and label.strip() for label in header)
                    or day_indices != list(range(day_indices[0], day_indices[-1] + 1))
                    or len(set(dates)) != len(dates) or (columns and dates != columns)):
                raise ValueError(f"Cabeçalho incompatível: {path.name}")
            columns = dates
            tally, summaries = Counter(), []
            invalid_subtotals = 0
            line_column = get_column_letter(header.index("Line") + 1) if "Line" in header else None
            criteria = "null:null" if line_column is None else f"(?:null:null|{line_column}:{line_column})"
            expected_formulas = []
            for i in day_indices:
                column = get_column_letter(i + 1)
                expected_formulas.append(re.compile(
                    rf'=SUMIFS\({column}:{column},(?:B:B,"",{criteria},"<> "'
                    rf'|{criteria},"[^"]+",B:B,"<>")\)'
                ))
            for number, row in enumerate(rows, 2):
                if not day_indices[-1] < len(row) <= len(header):
                    raise ValueError(f"Largura inesperada: {path.name}, linha {number}")
                plant, target = row[0].value, row[1].value
                days = [row[i] for i in day_indices]
                if target is None and plant in (None, " ") and all(
                    c.data_type == "f" and pattern.fullmatch(c.value)
                    for c, pattern in zip(days, expected_formulas, strict=True)
                ):
                    invalid_subtotals += any("null:null" in cell.value for cell in days)
                    summaries.append(number)
                    continue
                if not all(isinstance(v, str) and v.strip() for v in (plant, target)):
                    raise ValueError(f"Identificação incompleta: {path.name}, linha {number}")
                quantities = {}
                for day, cell in zip(dates, days, strict=True):
                    v = cell.value
                    if v is None:
                        continue
                    if cell.data_type != "n" or type(v) not in (int, float) or v < 0 or v != int(v):
                        raise ValueError(f"Quantidade inesperada: {path.name}, linha {number}, {day}")
                    quantities[day] = int(v)
                tally[plant] += 1
                key = (plant, target)
                previous = by_key.get(key)
                if previous is not None:
                    if previous["quantities_by_day"] != quantities:
                        original = sources[previous["source_id"] - 1]["file"] if previous["source_id"] < source_id else path.name
                        raise ValueError(
                            f"Quantidades conflitantes: {original}, linha {previous['source_row']}, "
                            f"e {path.name}, linha {number}."
                        )
                    previous.setdefault("additional_sources", []).append(dict(source_id=source_id, source_row=number))
                else:
                    record = dict(source_id=source_id, source_row=number, plant=plant,
                                  target_id=target, quantities_by_day=quantities)
                    by_key[key] = record
                    records.append(record)
            sources.append(dict(id=source_id, file=path.name, sheet=sheet.title,
                                sha256=sha256(path.read_bytes()).hexdigest(),
                                requested_plant=match[1], requested_plant_present=match[1] in tally,
                                detail_rows=tally.total(), detail_rows_by_plant=dict(tally),
                                null_reference_summary_count=invalid_subtotals,
                                excluded_summary_rows=summaries))
        finally:
            book.close()
    warnings = [
        dict(code="requested_plant_absent", source_id=s["id"], requested_plant=s["requested_plant"])
        for s in sources if s["detail_rows"] and not s["requested_plant_present"]
    ]
    excluded = sum(s["null_reference_summary_count"] for s in sources)
    if excluded:
        warnings.append(dict(code="subtotal_formula_null_reference", excluded_row_count=excluded))
    return dict(report="Production Plan [R+F]", date_columns=columns, day_format="MM/DD",
                missing_quantity_policy="Omitted day keys represent blank cells.",
                validation=dict(status="review_required" if warnings else "structural_checks_passed",
                                warnings=warnings),
                sources=sources, record_count=len(records), records=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.suffix.lower() != ".json":
        parser.error("O destino deve ser um arquivo JSON.")
    result = consolidate(args.files)
    with NamedTemporaryFile(mode="w", dir=args.output.parent, encoding="utf-8", delete=False) as out:
        temp = Path(out.name)
        try:
            json.dump(result, out, ensure_ascii=False, allow_nan=False, indent=2)
            out.write("\n")
            out.close()
            temp.replace(args.output)
        finally:
            temp.unlink(missing_ok=True)
    print(f"{result['record_count']} registros salvos em {args.output}")
