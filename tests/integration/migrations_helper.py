"""Banco em um estado anterior: aplica as migrations só até a versão N (sem depender das que vêm depois)."""

import shutil
from pathlib import Path

from scripts.migrate import MIGRATIONS_DIR, migrate


def migrate_up_to(db: str, version: int, workdir: Path) -> list[str]:
    """Aplica as migrations V0001..V<version> de uma cópia em `workdir` e devolve os nomes aplicados."""
    shutil.copytree(MIGRATIONS_DIR, workdir, dirs_exist_ok=True)
    for path in workdir.glob("V*.sql"):
        if int(path.name[1:5]) > version:
            path.unlink()
    return migrate(db, workdir)
