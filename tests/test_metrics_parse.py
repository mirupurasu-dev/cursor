from x_autoposter.metrics_parse import parse_count


def test_parse_plain() -> None:
    assert parse_count("42") == 42
    assert parse_count("1,234") == 1234


def test_parse_k() -> None:
    assert parse_count("12K") == 12000
    assert parse_count("1.5k") == 1500


def test_parse_man() -> None:
    assert parse_count("1.2万") == 12000


def test_parse_empty() -> None:
    assert parse_count(None) is None
    assert parse_count("") is None
    assert parse_count("-") is None
