from skyrim_autotest.dashboard import admission_status

def _agpk_same(observed, expected):
    if type(observed) is not type(expected):
        return False
    if type(expected) is list:
        return len(observed) == len(expected) and all(_agpk_same(a, b) for a, b in zip(observed, expected))
    if type(expected) is dict:
        return (all(type(key) is str for key in observed) and observed.keys() == expected.keys()
                and all(_agpk_same(observed[key], expected[key]) for key in expected))
    return observed == expected


def test_dashboard_admission():
    observed = admission_status(0)
    assert _agpk_same(observed, 'ready')
    observed = admission_status(1)
    assert _agpk_same(observed, 'queued')
    observed = admission_status(2)
    assert _agpk_same(observed, 'queued')
