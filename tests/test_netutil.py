from x_autoposter.netutil import format_dashboard_urls


def test_format_urls_loopback() -> None:
    lines = format_dashboard_urls("127.0.0.1", 8765, "abc", paths=["/quick"])
    assert len(lines) == 1
    assert "127.0.0.1:8765/quick?token=abc" in lines[0]


def test_format_urls_all_interfaces_expands() -> None:
    lines = format_dashboard_urls("0.0.0.0", 9000, "tok", paths=["/"])
    assert any("127.0.0.1:9000/?token=tok" in x for x in lines)
