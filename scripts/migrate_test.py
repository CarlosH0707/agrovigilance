import hashlib

import pytest

from scripts.migrate import Migration, MigrationError, discover, pending


def write(directory, name, sql="SELECT 1;"):
    (directory / name).write_text(sql, encoding="utf-8")


def test_discover_orders_by_version(tmp_path):
    write(tmp_path, "V0002__second.sql")
    write(tmp_path, "V0001__first.sql")

    assert [m.version for m in discover(tmp_path)] == ["0001", "0002"]


@pytest.mark.parametrize(
    "name",
    [
        "0001__DDL__old_style.sql",
        "V1__short.sql",
        "V0001__CamelCase.sql",
        "V0001_one_underscore.sql",
    ],
)
def test_discover_rejects_bad_names(tmp_path, name):
    write(tmp_path, name)

    with pytest.raises(MigrationError, match="fora do padrão"):
        discover(tmp_path)


def test_discover_rejects_repeated_version(tmp_path):
    write(tmp_path, "V0001__a.sql")
    write(tmp_path, "V0001__b.sql")

    with pytest.raises(MigrationError, match="repetida"):
        discover(tmp_path)


def test_pending_returns_everything_on_empty_db(tmp_path):
    write(tmp_path, "V0001__a.sql")

    assert [m.version for m in pending(discover(tmp_path), {})] == ["0001"]


def test_pending_skips_applied(tmp_path):
    write(tmp_path, "V0001__a.sql")
    write(tmp_path, "V0002__b.sql")
    first, _ = discover(tmp_path)

    result = pending(discover(tmp_path), {"0001": first.checksum})

    assert [m.version for m in result] == ["0002"]


def test_pending_nothing_when_all_applied(tmp_path):
    write(tmp_path, "V0001__a.sql")
    applied = {m.version: m.checksum for m in discover(tmp_path)}

    assert pending(discover(tmp_path), applied) == []


def test_pending_fails_when_applied_migration_changed(tmp_path):
    write(tmp_path, "V0001__a.sql")
    applied = {m.version: m.checksum for m in discover(tmp_path)}
    write(tmp_path, "V0001__a.sql", "SELECT 2;")

    with pytest.raises(MigrationError, match="mudou depois de aplicada"):
        pending(discover(tmp_path), applied)


def test_pending_fails_when_applied_migration_is_missing(tmp_path):
    write(tmp_path, "V0002__b.sql")

    with pytest.raises(MigrationError, match="não está no disco"):
        pending(discover(tmp_path), {"0001": "abc"})


def test_pending_rejects_version_below_last_applied(tmp_path):
    write(tmp_path, "V0001__a.sql")
    write(tmp_path, "V0002__b.sql")
    write(tmp_path, "V0003__c.sql")
    by_version = {m.version: m for m in discover(tmp_path)}
    applied = {v: by_version[v].checksum for v in ("0001", "0003")}

    with pytest.raises(MigrationError, match=r"V0002__b\.sql.*0003"):
        pending(discover(tmp_path), applied)


def test_pending_accepts_version_above_last_applied(tmp_path):
    write(tmp_path, "V0001__a.sql")
    write(tmp_path, "V0003__c.sql")
    first, _ = discover(tmp_path)

    assert [m.version for m in pending(discover(tmp_path), {"0001": first.checksum})] == ["0003"]


def test_discover_hashes_the_raw_bytes_and_decodes_utf8(tmp_path):
    raw = "SELECT 'ação';\r\n".encode()
    (tmp_path / "V0001__a.sql").write_bytes(raw)

    [migration] = discover(tmp_path)

    assert migration.sql == "SELECT 'ação';\r\n"
    assert migration.checksum == hashlib.sha256(raw).hexdigest()


def mig(version: str, sql: str = "SELECT 1;") -> Migration:
    return Migration(version, f"V{version}__x.sql", sql, hashlib.sha256(sql.encode()).hexdigest())


def applied_of(*versions: str) -> dict[str, str]:
    return {v: mig(v).checksum for v in versions}


def test_ca5_gap_in_applied_with_lower_pending_raises():
    migrations = [mig("0001"), mig("0002"), mig("0004"), mig("0005")]
    with pytest.raises(MigrationError):
        pending(migrations, applied_of("0001", "0004"))  # 0002 ficou para trás


def test_ca5_nothing_applied_returns_all_in_order():
    migrations = [mig("0001"), mig("0002"), mig("0003")]
    assert pending(migrations, {}) == migrations


def test_ca5_everything_applied_returns_empty():
    migrations = [mig("0001"), mig("0002")]
    assert pending(migrations, applied_of("0001", "0002")) == []


def test_ca5_pending_above_last_applied_is_returned_even_with_gap():
    migrations = [mig("0001"), mig("0002"), mig("0005"), mig("0009")]
    assert pending(migrations, applied_of("0001", "0002")) == [mig("0005"), mig("0009")]


def test_ca5_only_applied_is_highest_and_lower_is_pending_raises():
    with pytest.raises(MigrationError):
        pending([mig("0001"), mig("0003")], applied_of("0003"))


def test_ca5_equal_version_applied_is_skipped():
    migrations = [mig("0001"), mig("0002"), mig("0003")]
    assert pending(migrations, applied_of("0001", "0002", "0003")) == []


def test_ca5_varied_applied_prefixes_never_raise_and_return_the_suffix():
    migrations = [mig(f"{i:04d}") for i in range(1, 8)]
    for k in range(len(migrations) + 1):
        applied = applied_of(*[m.version for m in migrations[:k]])
        assert pending(migrations, applied) == migrations[k:]


def test_ca5_any_pending_below_max_applied_raises():
    migrations = [mig(f"{i:04d}") for i in range(1, 7)]
    versions = [m.version for m in migrations]
    for hole in versions[:-1]:
        applied = applied_of(*[v for v in versions if v != hole])
        with pytest.raises(MigrationError):
            pending(migrations, applied)


def test_ca5_existing_errors_still_raised_changed_and_missing():
    with pytest.raises(MigrationError):
        pending([mig("0001", "SELECT 2;")], applied_of("0001"))
    with pytest.raises(MigrationError):
        pending([], applied_of("0001"))
