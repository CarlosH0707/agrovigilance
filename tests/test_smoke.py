import time

import agrovigilance


def test_package_imports():
    assert agrovigilance.__name__ == "agrovigilance"


def test_suite_runs_in_the_exotic_timezone_of_the_conftest():
    assert time.localtime().tm_gmtoff == 14 * 3600
