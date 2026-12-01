import io
import json
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import collect
from openpyxl import Workbook


class DownloadStub:
    suggested_filename = "Total Decision.xlsx"

    def __init__(self, content: bytes) -> None:
        self.content = content

    async def save_as(self, path: Path) -> None:
        path.write_bytes(self.content)


def workbook_download(identifier: str) -> DownloadStub:
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Cabeçalho", "Cabeçalho", "Data"])
    sheet.append(["Total", 0, None])
    sheet.append([identifier, None, datetime(2026, 12, 1, 13)])
    workbook.create_sheet("Notas").append(["Ação", True])
    with io.BytesIO() as buffer:
        workbook.save(buffer)
        return DownloadStub(buffer.getvalue())


class SaveJsonTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)
        self.enterContext(patch.object(collect, "OUTPUT_DIRECTORY", self.output))

    async def test_preserves_sheets_cells_and_types(self) -> None:
        result = await collect.save_json(workbook_download("0012"), row_count=1)

        data = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(data["searched_rows"], 1)
        self.assertEqual(data["organization"], "ALL")
        self.assertEqual(
            data["sheets"],
            [
                {
                    "name": "Sheet",
                    "rows": [
                        ["Cabeçalho", "Cabeçalho", "Data"],
                        ["Total", 0, None],
                        ["0012", None, "2026-12-01T13:00:00"],
                    ],
                },
                {"name": "Notas", "rows": [["Ação", True]]},
            ],
        )
        self.assertEqual(list(self.output.iterdir()), [result])

    async def test_replaces_previous_json_at_same_path(self) -> None:
        previous = await collect.save_json(workbook_download("0012"), row_count=1)
        result = await collect.save_json(workbook_download("0099"), row_count=1)

        self.assertEqual(result, previous)
        data = json.loads(result.read_text(encoding="utf-8"))
        self.assertEqual(data["sheets"][0]["rows"][2][0], "0099")
        self.assertEqual(list(self.output.iterdir()), [result])

    async def test_keeps_previous_json_if_export_is_invalid(self) -> None:
        previous = await collect.save_json(workbook_download("0012"), row_count=1)
        original = previous.read_bytes()

        with self.assertRaises(collect.CollectionError):
            await collect.save_json(DownloadStub(b"<html>invalid</html>"), row_count=1)

        self.assertEqual(previous.read_bytes(), original)
        self.assertEqual(list(self.output.iterdir()), [previous])


if __name__ == "__main__":
    unittest.main()
