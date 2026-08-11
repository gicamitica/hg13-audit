from pumpburst.timeutil import iso_local, iso_utc, monotonic_ms, now_local


def test_display_timezone_is_bucharest():
    value = now_local()
    assert getattr(value.tzinfo, "key", None) == "Europe/Bucharest"
    assert "+" in iso_local(value)
    assert iso_utc().endswith("Z")


def test_monotonic_clock_is_available():
    assert monotonic_ms() > 0
