"""Migration aplicada não se edita (ADR-0009): o manifesto trava o conteúdo no repo."""

import hashlib
import shutil
from pathlib import Path

import pytest

from scripts.migrate import MIGRATIONS_DIR, discover

MANIFEST = MIGRATIONS_DIR / "checksums.sha256"
APPEND_HINT = "cd migrations && sha256sum {name} >> checksums.sha256"


def read_manifest(path: Path = MANIFEST) -> dict[str, str]:
    """Formato do `sha256sum`: `<hash>  <arquivo>`; linha em branco é ignorada."""
    entries = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        checksum, separator, name = line.partition("  ")
        if not separator or not name:
            raise ValueError(f"{path.name}:{number}: esperava '<hash>  <arquivo>', veio {line!r}")
        entries[name] = checksum
    return entries


def manifest_problems(directory: Path = MIGRATIONS_DIR, manifest: Path = MANIFEST) -> list[str]:
    on_disk = {m.name: m.checksum for m in discover(directory)}
    listed = read_manifest(manifest)
    problems = []
    for name in sorted(on_disk.keys() - listed.keys()):
        problems.append(
            f"{name} não está no manifesto; acrescente a linha: {APPEND_HINT.format(name=name)}"
        )
    for name in sorted(listed.keys() - on_disk.keys()):
        problems.append(
            f"{name} está no manifesto mas sumiu do disco (migration aplicada não se apaga)"
        )
    for name in sorted(on_disk.keys() & listed.keys()):
        if on_disk[name] != listed[name]:
            problems.append(
                f"{name} mudou depois de entrar no manifesto; crie uma migration nova em vez de editar"
            )
    return problems


def test_manifest_matches_migrations_on_disk():
    assert manifest_problems() == []


def test_edited_migration_is_reported(tmp_path):
    (tmp_path / "V0001__a.sql").write_text("SELECT 1;", encoding="utf-8")
    manifest = tmp_path / "m.sha256"
    manifest.write_text(MANIFEST.read_text().splitlines()[0].split()[0] + "  V0001__a.sql\n")

    [problem] = manifest_problems(tmp_path, manifest)

    assert "V0001__a.sql" in problem and "crie uma migration nova" in problem


def test_new_migration_outside_manifest_is_reported(tmp_path):
    (tmp_path / "V0001__a.sql").write_text("SELECT 1;", encoding="utf-8")
    manifest = tmp_path / "m.sha256"
    manifest.write_text("")

    [problem] = manifest_problems(tmp_path, manifest)

    assert "V0001__a.sql" in problem and "sha256sum V0001__a.sql >> checksums.sha256" in problem


def test_deleted_migration_is_reported(tmp_path):
    manifest = tmp_path / "m.sha256"
    manifest.write_text(f"{'0' * 64}  V0001__a.sql\n")

    [problem] = manifest_problems(tmp_path, manifest)

    assert "V0001__a.sql" in problem


def test_malformed_manifest_line_is_reported_with_its_number(tmp_path):
    manifest = tmp_path / "m.sha256"
    manifest.write_text("lixo\n")

    with pytest.raises(ValueError, match=r"m\.sha256:1"):
        read_manifest(manifest)


def test_blank_manifest_line_is_ignored(tmp_path):
    manifest = tmp_path / "m.sha256"
    manifest.write_text(f"{'0' * 64}  V0001__a.sql\n\n")

    assert read_manifest(manifest) == {"V0001__a.sql": "0" * 64}


def copy_dir(tmp_path):
    dest = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, dest)
    return dest


def test_manifest_is_sha256sum_of_raw_bytes_for_all_migrations():
    files = sorted(MIGRATIONS_DIR.glob("V*.sql"))
    assert len(files) >= 9
    expected = [f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}" for f in files]
    assert MANIFEST.read_text(encoding="utf-8").splitlines() == expected


def test_one_byte_edit_of_v0003_is_reported(tmp_path):
    d = copy_dir(tmp_path)
    target = next(d.glob("V0003__*.sql"))
    target.write_bytes(target.read_bytes() + b" ")

    [problem] = manifest_problems(d, MANIFEST)

    assert target.name in problem and "crie uma migration nova" in problem


def test_crlf_conversion_is_reported(tmp_path):
    d = copy_dir(tmp_path)
    target = next(d.glob("V0001__*.sql"))
    target.write_bytes(target.read_bytes().replace(b"\n", b"\r\n"))

    assert any(target.name in p for p in manifest_problems(d, MANIFEST))


def test_every_migration_edit_is_caught(tmp_path):
    for f in sorted(MIGRATIONS_DIR.glob("V*.sql")):
        d = tmp_path / f.stem
        shutil.copytree(MIGRATIONS_DIR, d)
        (d / f.name).write_bytes(f.read_bytes() + b"\n-- x\n")

        problems = manifest_problems(d, MANIFEST)

        assert len(problems) == 1 and f.name in problems[0]


def test_deleting_a_real_migration_is_reported(tmp_path):
    d = copy_dir(tmp_path)
    victim = next(d.glob("V0005__*.sql"))
    victim.unlink()

    [problem] = manifest_problems(d, MANIFEST)

    assert victim.name in problem
