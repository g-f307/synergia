"""Verificação das exportações do WIP Check e consolidação dos holds."""

import csv
from hashlib import sha256
from io import StringIO
import re

try:
    from gerp_x11 import GerpError
except ImportError:
    class GerpError(RuntimeError):
        pass


def normalized(text):
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def is_valid_hold_group_code(organization, value):
    return bool(re.fullmatch(rf"{re.escape(organization)}H[0-9]{{7,12}}", normalized(value)))


def read_export(file, expected_group, organization=None):
    raw = file.read_bytes()
    encodings = ("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp1252")
    for encoding in encodings:
        try:
            content = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise GerpError("Não foi possível decodificar o TSV do GERP.")

    rows = list(csv.reader(StringIO(content, newline=""), delimiter="\t"))
    header_index = next((index for index, row in enumerate(rows) if "HOLDGROUPCODE" in map(normalized, row)), None)
    if header_index is None:
        raise GerpError("O TSV não contém a coluna Hold Group Code do WIP Check.")
    header = [name.strip() for name in rows[header_index]]
    while header and not header[-1]:
        header.pop()
    keys = list(map(normalized, header))
    if "STATUS" not in keys or not all(keys) or len(keys) != len(set(keys)):
        raise GerpError("O TSV do WIP Check contém cabeçalhos ausentes ou duplicados.")

    group_index = keys.index("HOLDGROUPCODE")
    status_index = keys.index("STATUS")
    records = []
    for row in rows[header_index + 1:]:
        if not any(value.strip() for value in row):
            continue
        if len(row) < len(header) or any(value.strip() for value in row[len(header):]):
            raise GerpError("Uma linha do TSV não corresponde ao cabeçalho do WIP Check.")
        records.append(row[:len(header)])

    if expected_group is None and records:
        raise GerpError("O TSV contém linhas embora o GERP tenha informado zero registros.")
    if organization is not None and expected_group is not None and not is_valid_hold_group_code(organization, expected_group):
        raise GerpError("O Hold Group Code conferido na tela não pertence à responsabilidade informada.")
    if expected_group is not None and not any(normalized(row[group_index]) == expected_group for row in records):
        raise GerpError("O Hold Group Code conferido na tela não apareceu no TSV baixado.")
    if any(not row[group_index].strip() or normalized(row[status_index]) != "HOLD" for row in records):
        raise GerpError("O TSV contém um registro sem Hold Group Code ou com status diferente de Hold.")
    if organization is not None and any(
        not is_valid_hold_group_code(organization, row[group_index]) for row in records
    ):
        raise GerpError("O TSV contém um Hold Group Code incompatível com a responsabilidade.")
    return header, records


def validate_export(file, expected_group, organization=None):
    _, records = read_export(file, expected_group, organization=organization)
    return len(records)


def consolidate(organizations, exports, start, end):
    if not organizations or len(organizations) != len(exports) or set(organizations) != exports.keys():
        raise GerpError("Falta uma exportação válida para concluir o lote de responsabilidades.")

    headers = None
    summaries = []
    holds = []
    for organization in organizations:
        file, expected_group = exports[organization]
        try:
            columns, records = read_export(file, expected_group, organization=organization)
            if headers is None:
                headers = columns
            if list(map(normalized, columns)) != list(map(normalized, headers)):
                raise GerpError("O cabeçalho difere do restante das exportações.")
        except GerpError as error:
            raise GerpError(f"{organization}: {error}") from error
        summaries.append({
            "organizacao": organization,
            "total_registros": len(records),
            "sha256_tsv": sha256(file.read_bytes()).hexdigest(),
            "hold_conferido": expected_group,
        })
        holds.extend({"organizacao": organization, "dados": dict(zip(headers, row))} for row in records)

    return {
        "schema_version": "gerp-wip-rpa@1.0.0",
        "status": "com_holds" if holds else "sem_holds",
        "mensagem": "Holds encontrados no período consultado." if holds else "Nenhum hold encontrado no período consultado.",
        "filtros": {"receipt_date_inicio": start.isoformat(), "receipt_date_fim": end.isoformat(), "outgoing_status": "Hold"},
        "organizacoes": summaries,
        "total_registros": len(holds),
        "holds": holds,
    }
