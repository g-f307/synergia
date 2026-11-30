from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STYLES = ROOT / "web/src/styles.css"
SHELL = ROOT / "web/src/app/app.component.html"
SHELL_STYLES = ROOT / "web/src/app/app.component.css"
THEME = ROOT / "web/src/app/core/theme.service.ts"
EVIDENCE = ROOT / "docs/evidence"


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.removeprefix("#")
    return tuple(int(value[index : index + 2], 16) for index in (0, 2, 4))  # type: ignore[return-value]


def _luminance(value: str) -> float:
    channels = []
    for channel in _rgb(value):
        normalized = channel / 255
        linear = (
            normalized / 12.92
            if normalized <= 0.04045
            else ((normalized + 0.055) / 1.055) ** 2.4
        )
        channels.append(linear)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(foreground: str, background: str) -> float:
    lighter, darker = sorted(
        (_luminance(foreground), _luminance(background)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def validate() -> None:
    css = STYLES.read_text(encoding="utf-8").lower()
    shell = (
        SHELL.read_text(encoding="utf-8")
        + SHELL_STYLES.read_text(encoding="utf-8")
        + THEME.read_text(encoding="utf-8")
    ).lower()
    all_css = css + shell
    required_tokens = {
        "--syn-primary:#a50034",
        "--syn-bg:#f3f4f6",
        "--syn-sidebar-width:260px",
        "--syn-header-height:72px",
        "font-family:lgeiheadline",
        "font-family:lgeitext",
    }
    missing = sorted(token for token in required_tokens if token not in css)
    if missing:
        raise ValueError(f"Tokens visuais ausentes: {missing}")
    for asset in (
        "logo-horizontal.png",
        "logo-dark-horizontal.svg",
        "synergia-logo-vertical.svg",
        "simbolo.png",
        "lgeitextttf-regular.ttf",
    ):
        if asset not in css + shell:
            raise ValueError(f"Ativo visual oficial não utilizado: {asset}")
    for breakpoint in ("1365px", "1023px", "767px"):
        if not re.search(rf"@media\([^)]*{breakpoint}", all_css):
            raise ValueError(f"Breakpoint responsivo ausente: {breakpoint}")
    if "data.js" in css + shell or "prototype-pages" in css + shell:
        raise ValueError("A aplicação não pode depender do runtime do protótipo")
    checks = (
        ("#111111", "#ffffff"),
        ("#a50034", "#ffffff"),
        ("#ffffff", "#087f62"),
        ("#ffffff", "#b4232c"),
    )
    failures = [pair for pair in checks if _contrast(*pair) < 4.5]
    if failures:
        raise ValueError(f"Contraste AA insuficiente: {failures}")
    tokens = {}
    for selector in (":root", "[data-theme=dark]"):
        block = re.search(re.escape(selector) + r"\{([^}]+)\}", css)
        if block is None:
            raise ValueError(f"Tema visual ausente: {selector}")
        tokens.update(re.findall(r"(--[\w-]+):([^;]+)", block.group(1)))
        text_pairs = (
            ("text/card", tokens["--syn-text"], tokens["--syn-bg-card"], 4.5),
            (
                "text-secondary/card",
                tokens["--syn-text-secondary"],
                tokens["--syn-bg-card"],
                4.5,
            ),
            (
                "text-secondary/bg",
                tokens["--syn-text-secondary"],
                tokens["--syn-bg"],
                4.5,
            ),
            ("link/card", tokens["--syn-link"], tokens["--syn-bg-card"], 4.5),
            ("link/bg", tokens["--syn-link"], tokens["--syn-bg"], 4.5),
            (
                "link/primary-light",
                tokens["--syn-link"],
                tokens["--syn-primary-light"],
                4.5,
            ),
            ("white/primary", "#ffffff", tokens["--syn-primary"], 4.5),
            ("white/brand-surface", "#ffffff", tokens["--syn-brand-surface"], 4.5),
            ("white/success-solid", "#ffffff", tokens["--syn-success-solid"], 4.5),
            ("white/info-solid", "#ffffff", tokens["--syn-info-solid"], 4.5),
            ("white/attention-solid", "#ffffff", tokens["--syn-attention-solid"], 4.5),
            ("white/error-solid", "#ffffff", tokens["--syn-error-solid"], 4.5),
            ("white/partial-solid", "#ffffff", tokens["--syn-partial-solid"], 4.5),
            (
                "success/success-bg",
                tokens["--syn-success"],
                tokens["--syn-success-bg"],
                4.5,
            ),
            ("info/info-bg", tokens["--syn-info"], tokens["--syn-info-bg"], 4.5),
            (
                "attention/attention-bg",
                tokens["--syn-attention"],
                tokens["--syn-attention-bg"],
                4.5,
            ),
            ("error/error-bg", tokens["--syn-error"], tokens["--syn-error-bg"], 4.5),
            (
                "partial/partial-bg",
                tokens["--syn-partial"],
                tokens["--syn-partial-bg"],
                4.5,
            ),
            (
                "unavailable/unavailable-bg",
                tokens["--syn-unavailable"],
                tokens["--syn-unavailable-bg"],
                4.5,
            ),
            ("focus/card", tokens["--syn-focus"], tokens["--syn-bg-card"], 3.0),
            ("focus/bg", tokens["--syn-focus"], tokens["--syn-bg"], 3.0),
            (
                "chart-bar/card",
                tokens["--syn-chart-bar"],
                tokens["--syn-bg-card"],
                3.0,
            ),
            (
                "chart-bar/primary-light",
                tokens["--syn-chart-bar"],
                tokens["--syn-primary-light"],
                3.0,
            ),
            ("primary/card", tokens["--syn-primary"], tokens["--syn-bg-card"], 3.0),
            (
                "icon-control/card",
                "#ffffff"
                if "invert(1)" in tokens.get("--syn-icon-filter", "")
                else "#a50034",
                tokens["--syn-bg-card"],
                3.0,
            ),
        )
        for label, fg, bg, minimum in text_pairs:
            ratio = _contrast(fg, bg)
            if ratio < minimum:
                raise ValueError(
                    f"Contraste insuficiente em {label} ({selector}): "
                    f"{fg}/{bg} = {ratio:.2f}:1 < {minimum}:1"
                )
    journeys = ("login", "profile", "import", "execution")
    viewports = ("desktop", "mobile")
    for capture in (
        f"issue-69-{journey}-{viewport}.png"
        for journey in journeys
        for viewport in viewports
    ):
        path = EVIDENCE / capture
        if not path.is_file() or path.stat().st_size < 5_000:
            raise ValueError(f"Captura visual ausente ou inválida: {capture}")
    for capture in (
        "issue-60-dashboard-desktop.png",
        "issue-60-dashboard-mobile.png",
    ):
        path = EVIDENCE / capture
        if not path.is_file() or path.stat().st_size < 5_000:
            raise ValueError(f"Captura visual ausente ou inválida: {capture}")
    for capture in (
        f"issue-72-{surface}-{theme}-{viewport}.png"
        for surface in ("login", "shell")
        for theme in ("light", "dark")
        for viewport in ("desktop", "mobile")
    ):
        path = EVIDENCE / capture
        if not path.is_file() or path.stat().st_size < 5_000:
            raise ValueError(f"Captura visual ausente ou invalida: {capture}")
    print(
        "Sistema visual validado: tokens, ativos, contraste AA, "
        "3 breakpoints e capturas."
    )


if __name__ == "__main__":
    validate()
