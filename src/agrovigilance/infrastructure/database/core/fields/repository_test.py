from pathlib import Path

from agrovigilance.infrastructure.database.core.fields.repository import FieldRepository


def test_ca8_field_repository_has_no_exists_and_its_sql_is_gone():
    assert not hasattr(FieldRepository, "exists")
    assert not (Path(__file__).parent / "queries/exists.sql").exists()
