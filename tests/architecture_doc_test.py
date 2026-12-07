"""ARCHITECTURE.md não pode envelhecer em silêncio (ADR-0029): caminhos citados existem e a lista de módulos está completa."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "src" / "agrovigilance"
DOC = (ROOT / "ARCHITECTURE.md").read_text(encoding="utf-8")
LAYERS = ("domain", "application", "infrastructure", "entrypoints", "scripts")


def cited_paths(text: str) -> list[str]:
    ticks = re.findall(r"`([^`\s]+)`", text)
    ends = r"(\.(py|sql|md|sha256)|/)$"  # arquivo ou pasta
    return [t for t in ticks if re.search(ends, t) and not re.search(r"[<>*{}]", t)]


def exists(path: str) -> bool:
    return (ROOT / path).exists() or (PKG / path).exists()


def layer_blocks(text: str) -> dict[str, str]:
    """O bloco de código de "Organização do código": cada camada começa na coluna 0."""
    block = text.split("## Organização do código")[1].split("```")[1]
    blocks: dict[str, str] = {}
    for line in block.splitlines():
        name = line.split("/")[0] if re.match(r"\w+/", line) else None
        if name in LAYERS:
            current = name
            blocks[current] = ""
        if line.strip() and blocks:
            blocks[current] += line + "\n"
    return blocks


def modules(folder: Path) -> list[str]:
    return sorted(
        p.stem for p in folder.glob("*.py") if p.stem != "__init__" and not p.stem.endswith("_test")
    )


def test_every_repo_path_cited_in_backticks_exists():
    missing = [p for p in cited_paths(DOC) if not exists(p)]
    assert missing == []


def test_every_module_table_and_script_is_listed():
    blocks = layer_blocks(DOC)
    expected = {layer: modules(PKG / layer) for layer in ("domain", "application", "entrypoints")}
    expected["infrastructure"] = sorted(
        d.name
        for d in (PKG / "infrastructure" / "database").glob("*/*")
        if d.is_dir() and d.name != "__pycache__"
    )
    expected["scripts"] = [
        p.name
        for p in (ROOT / "scripts").glob("*.py")
        if not p.stem.endswith("_test") and p.stem != "__init__"
    ]
    unlisted = [
        f"{layer}/{name}"
        for layer, names in expected.items()
        for name in names
        if not re.search(rf"\b{re.escape(name)}\b", blocks.get(layer, ""))
    ]
    assert unlisted == []
