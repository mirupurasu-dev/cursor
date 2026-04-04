from x_autoposter.template_render import render_body_template


def test_render_vars() -> None:
    s = render_body_template("Hello {{date}}", {"date": "2026-01-01"})
    assert s == "Hello 2026-01-01"
    assert render_body_template("x {{missing}}", {}) == "x {{missing}}"
