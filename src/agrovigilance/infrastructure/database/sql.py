"""Leitura dos arquivos .sql do repo (ADR-0017)."""

from pathlib import Path
from typing import LiteralString, cast


def read_query(path: Path) -> LiteralString:
    # O texto vem de arquivo do repo, nunca de entrada externa; o cast só informa isso ao psycopg.
    return cast(LiteralString, path.read_text(encoding="utf-8"))
