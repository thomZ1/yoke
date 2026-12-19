from yoke import view


def test_duration_text():
    assert view.duration_text(0.43) == "0.4s"
    assert view.duration_text(59.1) == "59.1s"
    assert view.duration_text(60) == "1m 00s"
    assert view.duration_text(65.9) == "1m 05s"
    assert view.duration_text(3723.8) == "1h 02m 03s"
