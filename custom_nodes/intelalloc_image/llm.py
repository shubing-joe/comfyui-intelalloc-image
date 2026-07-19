"""Intelalloc relay LLM node for ComfyUI.

Calls the relay's OpenAI-compatible /v1/chat/completions with the models the
codex CLI uses (gpt-5.6-luna, gpt-5.6-sol, ...). Auth and User-Agent are read
at runtime from ~/.codex/intelalloc-image/config.json. Typical use in this
workspace: design/refine image prompts before the Intelalloc image node.
"""

import json
import urllib.error
import urllib.request

from . import _load_cfg
from .image_api import DailyLimitError, with_key_rotation

MODELS = ["gpt-5.6-luna", "gpt-5.6-sol", "gpt-5.5", "gpt-5.4"]
TIMEOUT = 300

PROMPT_DESIGNER_SYSTEM = (
    "You are an image-generation art director. Turn the user's brief into ONE "
    "concrete image prompt for the gpt-image-2 model. Rules: output ONLY the "
    "prompt text, no quotes, no preamble; English unless the user explicitly "
    "wants another language; max 120 words; describe subject, composition, "
    "palette, lighting, texture, and mood."
)


def _chat_url(cfg):
    return cfg["endpoint"].rsplit("/images/", 1)[0] + "/chat/completions"


def _chat(cfg, model, system, user_text):
    messages = []
    if system.strip():
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": user_text})
    payload = {"model": model, "messages": messages}

    def attempt(key):
        req = urllib.request.Request(
            _chat_url(cfg),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
                "User-Agent": cfg.get("user_agent", "comfyui-intelalloc/1.0"),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:600]
            if e.code == 429 and "USAGE_LIMIT_EXCEEDED" in body:
                raise DailyLimitError("relay DAILY_LIMIT_EXCEEDED") from e
            raise RuntimeError(f"relay LLM HTTP {e.code}: {body}") from e
        content = data["choices"][0]["message"].get("content") or ""
        if not content.strip():
            raise RuntimeError("relay LLM returned empty content")
        return content.strip()

    return with_key_rotation(cfg, attempt)


class IntelallocLLM:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": ""}),
                "model": (MODELS, {"default": "gpt-5.6-luna"}),
                "system": (
                    "STRING",
                    {"multiline": True, "default": PROMPT_DESIGNER_SYSTEM},
                ),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("text",)
    FUNCTION = "run"
    CATEGORY = "api/intelalloc"
    DESCRIPTION = (
        "Calls relay chat models (gpt-5.6-luna / sol / 5.5 / 5.4) via "
        "/v1/chat/completions. Default system prompt turns a brief into an "
        "image prompt; clear the system field for raw chat."
    )

    def run(self, prompt, model, system):
        if not prompt.strip():
            raise ValueError("prompt is empty")
        cfg = _load_cfg()
        if not cfg.get("api_key"):
            raise RuntimeError("api_key missing in intelalloc config")
        return (_chat(cfg, model, system, prompt),)


NODE_CLASS_MAPPINGS = {
    "IntelallocLLM": IntelallocLLM,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "IntelallocLLM": "Intelalloc LLM (relay)",
}
