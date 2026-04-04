from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from x_autoposter.config import AppConfig

_VAR = re.compile(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}")


def render_body_template(body: str, variables: dict[str, Any] | None) -> str:
    if not variables:
        return body

    def repl(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in variables:
            return m.group(0)
        return str(variables[key])

    return _VAR.sub(repl, body)


def default_template_variables(tz_hours: int = 9) -> dict[str, str]:
    tz = timezone(timedelta(hours=tz_hours))
    now = datetime.now(tz)
    return {
        "date": now.strftime("%Y-%m-%d"),
        "datetime": now.isoformat(),
        "date_ja": now.strftime("%Y年%m月%d日"),
    }


def render_post_body_for_config(cfg: "AppConfig", body: str) -> str:
    vars_ = default_template_variables(cfg.rate.post_window_tz_offset_hours)
    if cfg.template_variables:
        vars_.update({k: str(v) for k, v in cfg.template_variables.items()})
    return render_body_template(body, vars_)
