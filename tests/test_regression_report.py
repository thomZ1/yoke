from scripts.regression import compare


def test_nodes_are_compared_by_identity_even_at_constant_count():
    old = {"same": "not_run", "gone": "not_run", "now_off": "not_run"}
    new = {"same": "passed", "new": "passed", "now_off": "deselected"}
    assert compare(new, old) == dict(added=["new"], removed=["gone"], selection_changed=["now_off"])
