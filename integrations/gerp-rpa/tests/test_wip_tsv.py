from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from wip_tsv import GerpError, consolidate


class ConsolidateWipTest(unittest.TestCase):
    organizations = ["NW1", "NW4"]
    start = date(2026, 8, 26)
    end = date(2026, 11, 26)
    header = "Hold Group Code\tStatus\tChange Reason\t\n"

    def setUp(self):
        stage = TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.directory = Path(stage.name)

    def export(self, organization, rows="", group=None, encoding="utf-8", header=None):
        path = self.directory / f"{organization}.tsv"
        path.write_text((header or self.header) + rows, encoding=encoding)
        return path, group

    def report(self, **exports):
        return consolidate(self.organizations, exports, self.start, self.end)

    def test_all_exports_confirmed_empty(self):
        report = self.report(NW1=self.export("NW1"), NW4=self.export("NW4", encoding="utf-16"))

        self.assertEqual(report["status"], "sem_holds")
        self.assertEqual(report["total_registros"], 0)
        self.assertEqual(report["holds"], [])
        self.assertEqual([item["organizacao"] for item in report["organizacoes"]], self.organizations)

    def test_combines_holds_from_different_responsibilities(self):
        nw1 = self.export("NW1", "NW1H1234567\tHold\tInspeção\t\n", "NW1H1234567", "cp1252")
        nw4 = self.export("NW4", "NW4H9876543\tHold\tAguardando\t\n", "NW4H9876543")
        report = self.report(NW1=nw1, NW4=nw4)

        self.assertEqual(report["status"], "com_holds")
        self.assertEqual(report["total_registros"], 2)
        self.assertEqual([row["organizacao"] for row in report["holds"]], self.organizations)
        self.assertEqual(report["holds"][0]["dados"]["Change Reason"], "Inspeção")

    def test_rejects_missing_export_and_inconsistent_rows(self):
        empty = self.export("NW1")
        with self.assertRaisesRegex(GerpError, "Falta uma exportação"):
            self.report(NW1=empty)

        cases = (
            ("NW4H9876543\tHold\tAguardando\t\n", None, "zero registros"),
            ("NW4H9876543\tReleased\tAguardando\t\n", "NW4H9876543", "status diferente de Hold"),
            ("NW4H9876543\tHold\tAguardando\t\n", "NW4H1111111", "conferido na tela"),
            (
                "NW4H9876543\tHold\tAguardando\t\nNW8H1234568\tHold\tOutro\t\n",
                "NW4H9876543",
                "incompatível com a responsabilidade",
            ),
            (
                "NW4H9876543\tHold\tAguardando\t\nMALFORMED\tHold\tOutro\t\n",
                "NW4H9876543",
                "incompatível com a responsabilidade",
            ),
            ("NW8H9876543\tHold\tAguardando\t\n", "NW8H9876543", "não pertence à responsabilidade"),
        )
        for rows, group, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(GerpError, reason):
                self.report(NW1=empty, NW4=self.export("NW4", rows, group))

    def test_rejects_inconsistent_headers(self):
        nw1 = self.export("NW1")
        nw4 = self.export("NW4", header="Hold Group Code\tStatus\n")
        with self.assertRaisesRegex(GerpError, "cabeçalho difere"):
            self.report(NW1=nw1, NW4=nw4)
