"""Synthetic source contract: no corporate responses or credentials."""

from copy import deepcopy
from datetime import date
from decimal import Decimal

import pytest


def envelope(org="SYN-A", day="2026-06-15", *, version="SYN-V1", rows=None):
    from app.nfp_contract import plan_filters

    rows = [row(day)] if rows is None else rows
    return {
        "loadVerInfo": {
            "lastPlanVer": version,
            "orgId": org,
            "createUser": "DO-NOT-RETAIN",
        },
        "filters": {
            **plan_filters(org, date.fromisoformat(day)),
            "planDate": "2026-06-14",
        },
        "columns": list(row(day)),
        "count": len(rows),
        "rows": rows,
    }


def row(day="2026-06-15", **changes):
    return {
        "Plant": "SYN-PLANT",
        "Target ID": "000012",
        "Demand ID": "000034",
        "W/O": "000056",
        "Model": "SYN-MODEL",
        "Suffix": "SYN",
        "Model.Suffix": "SYN-MODEL.SYN",
        "Line": "SYN-LINE",
        "Lot Qty": 90,
        "W/O Status": "UNMAPPED-SYNTHETIC",
        "Date": day,
        "Qty": "4.125",
        "PST": day,
        "PET": None,
        "Due Date": day,
        "W/O Complete": None,
        "Result Qty": 0,
        "Period Qty": 9,
        "OQC Pass": 1,
        **changes,
    }


def unit(document, org="SYN-A", day="2026-06-15"):
    from app.nfp_contract import validate_response

    return validate_response(document, org, date.fromisoformat(day))


def test_discovery_uses_codevalue_not_orgid_and_normalizes_duplicates():
    from app.nfp_contract import discover_organizations

    assert discover_organizations(
        [
            {"codeValue": " syn-b ", "orgId": "WRONG"},
            {"codeValue": "SYN-A"},
            {"codeValue": "SYN-B"},
        ]
    ) == ["SYN-A", "SYN-B"]


@pytest.mark.parametrize(
    "document", [[], {}, [{"orgId": "WRONG"}], [{"codeValue": ""}], [{"codeValue": 42}]]
)
def test_discovery_fails_closed(document):
    from app.nfp_contract import NfpError, discover_organizations

    with pytest.raises(NfpError, match="discovery_contract"):
        discover_organizations(document)


def test_response_minimizes_unknown_fields_and_never_promotes_quantities():
    d = envelope()
    d["rows"][0]["Comment1"] = "DO-NOT-RETAIN"
    result = unit(d)
    assert "DO-NOT-RETAIN" not in str(result)
    assert result["rows"][0]["Qty"] == "4.125"
    from app.nfp_contract import pipeline_input, reconcile

    reconciled = reconcile([("SYN-A", "artifact-a", result)])
    assert len(reconciled["accepted"]) == 1
    item = pipeline_input(reconciled, 7)
    from app.pipeline import run_pipeline_batch

    class Repository:
        def transition_execution(self, *args):
            pass

        def commit_pipeline(self, execution_id, result):
            self.result = result

    repository = Repository()
    result = run_pipeline_batch(
        execution_id="synthetic",
        inputs=[item],
        repository=repository,
        classified_at="2026-06-15T12:00:00Z",
    )
    values = result["normalized_records"][0]["values"]
    assert values["workorder_number"] == "000056"
    assert values["nfp_daily_quantity"] == "4.125"
    assert values["plant"] == "SYN-PLANT"
    assert "organization_code" not in values
    assert "planned_quantity" not in values
    assert "produced_quantity" not in values
    assert "oqc_flag" not in values
    assert (
        result["processing"]["consolidation"]["workorders"][0]["planned_quantity"]
        is None
    )


def test_demand_without_workorder_is_retained_without_fictitious_workorder():
    from app.nfp_contract import reconcile

    result = reconcile([("SYN-A", "a", unit(envelope(rows=[row(**{"W/O": None})])))])
    assert result["accepted"][0]["values"]["workorder_number"] is None
    assert result["accepted"][0]["values"]["demand_id"] == "000034"


def test_overlap_deduplicates_without_adding_quantities_and_keeps_all_origins():
    from app.nfp_contract import reconcile

    a = unit(envelope())
    b = unit(envelope("SYN-B"), "SYN-B")
    result = reconcile([("SYN-A", "a", a), ("SYN-B", "b", b)])
    assert len(result["accepted"]) == 1
    assert result["duplicates"] == 1
    assert len(result["accepted"][0]["origins"]) == 2
    assert Decimal(result["accepted"][0]["values"]["nfp_daily_quantity"]) == Decimal(
        "4.125"
    )
    reverse = reconcile([("SYN-B", "b", b), ("SYN-A", "a", a)])
    assert result == reverse


def test_conflict_excludes_entire_identity_instead_of_choosing_a_winner():
    from app.nfp_contract import reconcile

    a, b = envelope(), envelope("SYN-B")
    b["rows"][0]["Qty"] = "5"
    result = reconcile([("SYN-A", "a", unit(a)), ("SYN-B", "b", unit(b, "SYN-B"))])
    assert result["accepted"] == []
    assert len(result["rejected"]) == 1
    assert result["rejected"][0]["code"] == "nfp_overlap_conflict"
    assert len(result["rejected"][0]["origins"]) == 2


def test_daily_identity_is_distinct_from_workorder_total():
    from app.nfp_contract import reconcile

    result = reconcile(
        [
            ("SYN-A", "a", unit(envelope())),
            ("SYN-A", "b", unit(envelope(day="2026-06-16"), day="2026-06-16")),
        ]
    )
    assert len(result["accepted"]) == 2
    assert {x["values"]["lot_quantity"] for x in result["accepted"]} == {"90"}


def test_changed_version_for_same_organization_blocks_publication():
    from app.nfp_contract import NfpError, reconcile

    with pytest.raises(NfpError, match="version_changed"):
        reconcile(
            [
                ("SYN-A", "a", unit(envelope())),
                (
                    "SYN-A",
                    "b",
                    unit(
                        envelope(day="2026-06-16", version="SYN-V2"), day="2026-06-16"
                    ),
                ),
            ]
        )


@pytest.mark.parametrize(
    "change",
    [
        {"count": 9},
        {"rows": {}},
        {"next": "/page2"},
        {"filters": {}},
        {"loadVerInfo": {}},
        {"columns": []},
    ],
)
def test_malformed_or_incomplete_envelope_is_not_accepted(change):
    from app.nfp_contract import NfpError

    d = deepcopy(envelope())
    d.update(change)
    with pytest.raises(NfpError):
        unit(d)


@pytest.mark.parametrize("value", [True, -1, "NaN", "Infinity", "1e999999", "abc"])
def test_invalid_quantity_is_a_record_rejection_not_a_silent_zero(value):
    from app.nfp_contract import reconcile

    d = envelope(rows=[row(Qty=value)])
    result = reconcile([("SYN-A", "a", unit(d))])
    assert result["accepted"] == []
    assert result["rejected"][0]["code"] == "nfp_invalid_quantity"


def test_null_and_zero_remain_distinct():
    from app.nfp_contract import reconcile

    d = envelope(rows=[row(Qty=None), row(**{"Target ID": "000013", "Qty": 0})])
    result = reconcile([("SYN-A", "a", unit(d))])
    assert [x["values"]["nfp_daily_quantity"] for x in result["accepted"]] == [
        None,
        "0",
    ]


def test_valid_empty_unit_is_not_a_missing_response():
    assert unit(envelope(rows=[]))["rows"] == []


def test_nested_data_in_mapped_field_blocks_entire_response():
    from app.nfp_contract import NfpError

    with pytest.raises(NfpError, match="response_contract"):
        unit(envelope(rows=[row(Qty={"unexpected": "data"})]))


def test_decimal_equivalence_does_not_create_conflict():
    from app.nfp_contract import reconcile

    a, b = envelope(rows=[row(Qty="4")]), envelope("SYN-B", rows=[row(Qty="4.00")])
    result = reconcile([("SYN-A", "a", unit(a)), ("SYN-B", "b", unit(b, "SYN-B"))])
    assert result["duplicates"] == 1
    assert result["rejected"] == []


def test_filter_value_types_and_plan_version_date_cannot_drift():
    from app.nfp_contract import NfpError

    d = envelope()
    d["filters"]["lineSum"] = 1
    with pytest.raises(NfpError):
        unit(d)
    d = envelope()
    d["filters"]["planDate"] = {"unexpected": "value"}
    with pytest.raises(NfpError):
        unit(d)


def test_negative_zero_reconciles_with_zero_without_false_conflict():
    from app.nfp_contract import reconcile

    result = reconcile(
        [
            ("SYN-A", "a", unit(envelope(rows=[row(Qty="-0.00")]))),
            ("SYN-B", "b", unit(envelope("SYN-B", rows=[row(Qty=0)]), "SYN-B")),
        ]
    )
    assert result["duplicates"] == 1


def test_synthetic_json_tabular_and_horizontal_workbook_agree_by_daily_bucket(tmp_path):
    from openpyxl import Workbook, load_workbook

    from app.nfp_contract import pipeline_input, reconcile

    d1, d2 = "2026-06-15", "2026-06-16"
    result = reconcile(
        [
            ("SYN-A", "a", unit(envelope(rows=[row(Qty=4)]))),
            ("SYN-A", "b", unit(envelope(day=d2, rows=[row(d2, Qty=7)]), day=d2)),
        ]
    )
    table = pipeline_input(result, 1)["tables"][0]
    fields = [header.canonical for header in table[1]]
    actual = {
        r[fields.index("bucket_date")]: r[fields.index("nfp_daily_quantity")]
        for r in table[2]
    }
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["workorder_number", "demand_id", "Lot Qty", d1, d2])
    sheet.append(["000056", "000034", 90, 4, 7])
    path = tmp_path / "synthetic-nfp-daily.xlsx"
    workbook.save(path)
    with path.open("rb") as stream:
        loaded = load_workbook(stream, read_only=True, data_only=True)
        try:
            headers, record = list(loaded.active.values)
            assert record[:3] == ("000056", "000034", 90)
            assert {day: int(actual[day]) for day in (d1, d2)} == dict(
                zip(headers[3:], record[3:])
            )
        finally:
            loaded.close()
