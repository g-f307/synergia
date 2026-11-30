from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOGS = ROOT / "web/src/app/shared/i18n/catalogs"
DEFAULT_SOURCE = ROOT / "web/src/app"
CATALOG_NAMES = ("pt-BR.json", "en-US.json")
KEY_PATTERN = re.compile(r"['\"]([a-z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+)+)['\"]")
ARTIFICIAL_PLURAL_PATTERN = re.compile(r"\((?:s|es|ões|oes)\)")


def load_catalog(path: Path) -> dict[str, str]:
    content = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(content, dict) or any(
        not isinstance(key, str) or not isinstance(value, str)
        for key, value in content.items()
    ):
        raise ValueError(f"Catálogo inválido: {path}")
    return content


def _validate_plural_pairs(
    locale: str, catalog: dict[str, str], errors: list[str]
) -> None:
    keys = set(catalog)
    for key in sorted(keys):
        if key.endswith(".one"):
            sibling = f"{key.removesuffix('.one')}.other"
            if sibling not in keys:
                errors.append(f"{locale}: chave plural '.other' ausente para {key}")
        elif key.endswith(".other"):
            sibling = f"{key.removesuffix('.other')}.one"
            if sibling not in keys:
                errors.append(f"{locale}: chave singular '.one' ausente para {key}")
        elif key.endswith(".zero"):
            base = key.removesuffix(".zero")
            if f"{base}.one" not in keys or f"{base}.other" not in keys:
                errors.append(f"{locale}: par '.one'/'.other' ausente para {key}")


def validate(catalog_root: Path, source_root: Path) -> list[str]:
    errors: list[str] = []
    catalogs = {
        name.removesuffix(".json"): load_catalog(catalog_root / name)
        for name in CATALOG_NAMES
    }
    reference_keys = set(catalogs["pt-BR"])
    for locale, catalog in catalogs.items():
        keys = set(catalog)
        for key in sorted(reference_keys - keys):
            errors.append(f"{locale}: chave ausente: {key}")
        for key in sorted(keys - reference_keys):
            errors.append(f"{locale}: chave extra: {key}")
        for key, value in sorted(catalog.items()):
            if not value.strip():
                errors.append(f"{locale}: valor vazio: {key}")
            if ARTIFICIAL_PLURAL_PATTERN.search(value):
                errors.append(f"{locale}: plural artificial com parênteses: {key}")
        _validate_plural_pairs(locale, catalog, errors)

    spanish_path = catalog_root / "es-ES.json"
    if not spanish_path.exists() and any(
        key.startswith("feedback.") for key in reference_keys
    ):
        errors.append("es-ES: catálogo obrigatório para a jornada de feedback")
    if spanish_path.exists():
        spanish = load_catalog(spanish_path)
        required = {key for key in reference_keys if key.startswith("feedback.")}
        for key in sorted(required - spanish.keys()):
            errors.append(f"es-ES: chave ausente: {key}")
        for key, value in spanish.items():
            if key not in reference_keys:
                errors.append(f"es-ES: chave extra: {key}")
            if not value.strip():
                errors.append(f"es-ES: valor vazio: {key}")
            if ARTIFICIAL_PLURAL_PATTERN.search(value):
                errors.append(f"es-ES: plural artificial com parênteses: {key}")
        _validate_plural_pairs("es-ES", spanish, errors)

    referenced: set[str] = set()
    for path in source_root.rglob("*"):
        if path.suffix not in {".ts", ".html"} or path.name.endswith(".spec.ts"):
            continue
        source = (
            path.read_text(encoding="utf-8").replace("\\'", "'").replace('\\"', '"')
        )
        referenced.update(KEY_PATTERN.findall(source))
    referenced &= reference_keys
    for key in sorted(reference_keys - referenced):
        errors.append(f"chave órfã: {key}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog-root", type=Path, default=DEFAULT_CATALOGS)
    parser.add_argument("--source-root", type=Path, default=DEFAULT_SOURCE)
    args = parser.parse_args()
    errors = validate(args.catalog_root, args.source_root)
    if errors:
        print("\n".join(errors))
        return 1
    key_count = len(load_catalog(args.catalog_root / "pt-BR.json"))
    spanish_path = args.catalog_root / "es-ES.json"
    spanish_count = len(load_catalog(spanish_path)) if spanish_path.exists() else 0
    coverage = (
        "integral"
        if spanish_count == key_count
        else f"parcial ({spanish_count}/{key_count} chaves — jornada de feedback)"
    )
    print(
        f"OK: {key_count} chaves em pt-BR e en-US, "
        "sem ausências, órfãs ou plurais artificiais; "
        f"es-ES: {coverage}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
