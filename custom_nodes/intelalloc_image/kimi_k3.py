"""Kimi K3 prompt-designer node for ComfyUI.

Calls the Kimi for Coding endpoint (https://api.kimi.com/coding/v1,
OpenAI-compatible chat completions) to turn a rough brief into a polished
image-generation prompt, then feeds it to the Intelalloc image node.

Auth reuses the local kimi-code OAuth credentials
(~/.kimi-code/credentials/kimi-code.json). Tokens are short-lived (~15 min)
and are refreshed whenever the kimi CLI runs; if a call fails with an
expired-token error, run any kimi-code command and retry.
"""

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

CREDENTIALS_PATH = "/root/.kimi-code/credentials/kimi-code.json"
API_URL = "https://api.kimi.com/coding/v1/chat/completions"
OAUTH_TOKEN_URL = "https://auth.kimi.com/api/oauth/token"
OAUTH_CLIENT_ID = "17e5f671-d194-4dfb-9706-5516cb48c098"
MODEL = "k3"
TIMEOUT = 300

STYLE_GUIDES = {
    "minimalist-monochrome": (
        "Style direction: pure black and white editorial luxury. High-fashion "
        "magazine / museum catalog feel. Serif typography as the hero, "
        "oversized type, hairline rules, sharp 90-degree geometry, dramatic "
        "negative space, flat 2D, no gradients, no color, no shadows."
    ),
    "dark-terminal-cockpit": (
        "Style direction: professional dark trading terminal. Off-black zinc "
        "surfaces, dense data grid, 1px dividers, mono numerals, restrained "
        "semantic accents only (cyan for live data, emerald for up, rose for "
        "down). Calm, tool-like, no decoration."
    ),
    "editorial-paper": (
        "Style direction: warm paper editorial. Cream paper background, ink "
        "charcoal text, one muted terracotta accent, serif display type, "
        "thin rules, generous whitespace, subtle grain."
    ),
    "none": "",
}

SYSTEM_PROMPT = (
    "You are an image-generation art director. Turn the user's brief into ONE "
    "concrete image prompt for the gpt-image-2 model. Rules: output ONLY the "
    "prompt text, no quotes, no preamble, no explanations; English unless the "
    "user explicitly wants another language; max 120 words; describe subject, "
    "composition, palette, lighting, texture, and mood; never include "
    "watermark/text-render requests unless the user asks for text in the "
    "image; if the brief asks for UI with readable text, say 'minimal legible "
    "text' instead of listing long copy."
)


def _refresh_and_save(cred):
    """Exchange the refresh_token for a new pair and persist it atomically.

    Same flow the kimi CLI uses (auth.kimi.com/api/oauth/token). The
    refresh_token rotates on every refresh, so the new pair must be written
    back — the CLI reads this same file on its own refresh cycle.
    """
    body = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "refresh_token": cred["refresh_token"],
            "client_id": OAUTH_CLIENT_ID,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        OAUTH_TOKEN_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            d = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(
            "kimi-code token refresh failed (HTTP "
            + str(e.code)
            + "). Run `kimi` once to re-login, then retry."
        ) from e
    new = {
        "access_token": d["access_token"],
        "refresh_token": d.get("refresh_token", cred["refresh_token"]),
        "expires_at": int(time.time()) + int(d.get("expires_in", 900)),
        "scope": d.get("scope", cred.get("scope", "kimi-code")),
        "token_type": d.get("token_type", "Bearer"),
        "expires_in": d.get("expires_in", 900),
    }
    tmp = CREDENTIALS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(new, f)
    os.replace(tmp, CREDENTIALS_PATH)
    os.chmod(CREDENTIALS_PATH, 0o600)
    return new["access_token"]


def _load_access_token():
    with open(CREDENTIALS_PATH, "r", encoding="utf-8") as f:
        cred = json.load(f)
    if cred.get("expires_at", 0) > time.time() + 30:
        return cred["access_token"]
    return _refresh_and_save(cred)


def _chat(prompt_text, token):
    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + token,
            "User-Agent": "kimi-cli/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:600]
        raise RuntimeError(f"kimi K3 HTTP {e.code}: {body}") from e
    return data["choices"][0]["message"].get("content") or ""


class KimiK3PromptDesigner:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "brief": ("STRING", {"multiline": True, "default": ""}),
                "style": (
                    [
                        "minimalist-monochrome",
                        "dark-terminal-cockpit",
                        "editorial-paper",
                        "none",
                    ],
                ),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("image_prompt",)
    FUNCTION = "run"
    CATEGORY = "api/intelalloc"
    DESCRIPTION = (
        "Uses Kimi K3 (api.kimi.com/coding/v1) to rewrite a rough brief into "
        "a polished gpt-image-2 prompt. Auth reuses local kimi-code OAuth."
    )

    def run(self, brief, style):
        if not brief.strip():
            raise ValueError("brief is empty")
        guide = STYLE_GUIDES.get(style, "")
        user_text = f"{guide}\n\nBrief: {brief}" if guide else brief
        token = _load_access_token()
        result = _chat(user_text, token).strip()
        if not result:
            raise RuntimeError("kimi K3 returned an empty prompt")
        return (result,)


NODE_CLASS_MAPPINGS = {
    "KimiK3PromptDesigner": KimiK3PromptDesigner,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "KimiK3PromptDesigner": "Kimi K3 Prompt Designer",
}
