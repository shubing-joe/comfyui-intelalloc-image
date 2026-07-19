"""Intelalloc relay quota check node for ComfyUI.

Reads GET /v1/usage on the intelalloc relay (the same base URL and key as
~/.codex/intelalloc-image/config.json) and returns a human-readable quota
summary: total quota, today's spend, and per-model breakdown. This endpoint
stays available even when the generation endpoints are daily-capped, which
makes it the self-diagnosis tool for 429 DAILY_LIMIT_EXCEEDED errors.
"""

import json
import time
import urllib.error
import urllib.request

from . import _load_cfg

TIMEOUT = 60


def _usage_url(cfg):
    base = cfg["endpoint"].rsplit("/images/", 1)[0]
    return base + "/usage"


def _fetch_usage():
    cfg = _load_cfg()
    req = urllib.request.Request(
        _usage_url(cfg),
        headers={
            "Authorization": "Bearer " + cfg["api_key"],
            "User-Agent": cfg.get("user_agent", "comfyui-intelalloc/1.0"),
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"usage HTTP {e.code}: {body}") from e


def _fmt_money(x):
    return f"${x:,.2f}"


class IntelallocQuotaCheck:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("quota_report",)
    FUNCTION = "run"
    CATEGORY = "api/intelalloc"
    DESCRIPTION = (
        "Reads the intelalloc relay /v1/usage and reports total quota, "
        "today's usage, and per-model breakdown. Works even when generation "
        "endpoints are daily-capped."
    )

    def run(self):
        d = _fetch_usage()
        q = d.get("quota", {})
        lines = [
            f"账户状态: {d.get('status')} ({d.get('mode')})",
            f"总额度: {_fmt_money(q.get('used', 0))} / {_fmt_money(q.get('limit', 0))} 已用, "
            f"剩余 {_fmt_money(q.get('remaining', 0))} {q.get('unit', 'USD')}",
        ]
        today = d.get("usage", {}).get("today", {})
        if today:
            lines.append(
                f"今日: {today.get('requests', 0)} 次请求, "
                f"{_fmt_money(today.get('cost', 0))}"
            )
        stats = d.get("model_stats") or []
        if stats:
            lines.append("模型明细 (累计):")
            for m in stats:
                lines.append(
                    f"  {m.get('model')}: {m.get('requests')} 次, "
                    f"{_fmt_money(m.get('actual_cost', m.get('cost', 0)))}"
                )
        lines.append(
            "提示: /v1/usage 不暴露当日限额的阈值；若生成接口返回 429 "
            "DAILY_LIMIT_EXCEEDED，即当日上限已满，次日重置。"
        )
        return ("\n".join(lines),)


NODE_CLASS_MAPPINGS = {
    "IntelallocQuotaCheck": IntelallocQuotaCheck,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "IntelallocQuotaCheck": "Intelalloc Quota Check",
}
