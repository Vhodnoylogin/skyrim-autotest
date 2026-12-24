import unittest
from tools.build_distribution import package_member

def test_sa_package_filter():
    observed = package_member(0, 0, 0)
    assert type(observed) is int and observed == 0
    observed = package_member(0, 0, 1)
    assert type(observed) is int and observed == 0
    observed = package_member(0, 1, 0)
    assert type(observed) is int and observed == 0
    observed = package_member(0, 1, 1)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 0, 0)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 0, 1)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 1, 0)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 1, 1)
    assert type(observed) is int and observed == 1
    observed = package_member(2, 1, 1)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 2, 1)
    assert type(observed) is int and observed == 0
    observed = package_member(1, 1, 2)
    assert type(observed) is int and observed == 0


def load_tests(loader, tests, pattern):
    tests.addTest(unittest.FunctionTestCase(test_sa_package_filter))
    return tests
