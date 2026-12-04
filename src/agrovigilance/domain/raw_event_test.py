from agrovigilance.domain.raw_event import RawStatus


def test_ca3_raw_status_is_the_closed_cycle_of_the_raw_event():
    assert {s.value for s in RawStatus} == {"received", "processed", "rejected"}
    assert RawStatus("processed") == "processed"  # texto do banco vira o enum
