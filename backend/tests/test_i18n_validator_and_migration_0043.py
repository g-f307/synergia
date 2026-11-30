from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import validate_i18n  # noqa: E402


def test_validate_i18n_passes_for_repository_catalogs() -> None:
    errors = validate_i18n.validate(
        ROOT / "web/src/app/shared/i18n/catalogs",
        ROOT / "web/src/app",
    )
    assert errors == []


def test_validate_i18n_rejects_artificial_plurals_and_incomplete_plural_pairs(
    tmp_path: Path,
) -> None:
    catalogs = tmp_path / "catalogs"
    source = tmp_path / "src"
    catalogs.mkdir()
    source.mkdir()

    (catalogs / "pt-BR.json").write_text(
        json.dumps(
            {
                "demo.total": "{count} item(s)",
                "demo.count.one": "{count} item",
                "feedback.sample": "Exemplo",
            }
        ),
        encoding="utf-8",
    )
    (catalogs / "en-US.json").write_text(
        json.dumps(
            {
                "demo.total": "{count} item(s)",
                "demo.count.one": "{count} item",
                "feedback.sample": "Sample",
            }
        ),
        encoding="utf-8",
    )
    (catalogs / "es-ES.json").write_text(
        json.dumps({"feedback.sample": "Ejemplo"}),
        encoding="utf-8",
    )
    (source / "demo.ts").write_text(
        "const keys = ['demo.total', 'demo.count.one', 'feedback.sample'];",
        encoding="utf-8",
    )

    errors = validate_i18n.validate(catalogs, source)
    assert any("plural artificial" in err for err in errors)
    assert any("chave plural '.other' ausente" in err for err in errors)


def test_migration_0043_only_updates_exact_system_defaults() -> None:
    migration = (
        ROOT
        / "database/migrations/0043_accent_system_role_and_permission_descriptions.sql"
    )
    sql = migration.read_text(encoding="utf-8")
    cleaned = "\n".join(
        line for line in sql.splitlines() if not line.strip().startswith("--")
    )
    statements = [stmt.strip() for stmt in cleaned.split(";") if stmt.strip()]
    assert len(statements) == 14
    for stmt in statements:
        assert stmt.startswith("UPDATE synergia.")
        assert "WHERE normalized_key =" in stmt
        assert "AND description =" in stmt
