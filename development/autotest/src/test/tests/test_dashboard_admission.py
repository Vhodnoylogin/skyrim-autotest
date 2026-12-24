import unittest
from skyrim_autotest.dashboard import admission_status


def test_dashboard_admission():
    for count, expected in enumerate(('ready', 'queued', 'queued')):
        observed = admission_status(count)
        assert type(observed) is str and observed == expected


def load_tests(loader, tests, pattern):
    tests.addTest(unittest.FunctionTestCase(test_dashboard_admission))
    return tests
