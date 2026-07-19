# comfyui-intelalloc-image

ComfyUI custom nodes for the IntelAlloc relay (`backend.intelalloc.com`) — generate and edit images with **gpt-image-2**, design prompts with relay LLMs (**gpt-5.6-luna / sol**) or **Kimi K3**, and check quota, all inside one canvas. Includes ready-to-use workflow templates and the `ui-dev-comfyui` agent skill.

中文说明见下文。

## Nodes (category `api/intelalloc`)

| Node | What it does |
|---|---|
| **Intelalloc Image (gpt-image-2)** | Text-to-image; connect an `IMAGE` input (batch = up to 16 reference images) to switch to the edits endpoint. Modes: 生成/编辑(自动) · 放大 (upscale via edits) · 去背景 (white-background substitute). Ratio × Resolution size control plus `custom_size`. `size_fix` (default on) center-crops + resizes to the exact requested dimensions client-side; `alpha_from_white` optionally converts the white background to an RGBA + MASK output; `info` output reports requested vs incoming vs final dimensions. |
| **Intelalloc LLM (relay)** | Chat with relay models (`gpt-5.6-luna`, `gpt-5.6-sol`, `gpt-5.5`, `gpt-5.4`) — ships with an image-prompt art-director system prompt; clear it for raw chat. |
| **Kimi K3 Prompt Designer** | Turns a rough brief into a polished image prompt via Kimi K3 (`api.kimi.com/coding/v1`), with style presets (minimalist-monochrome / dark-terminal-cockpit / editorial-paper). OAuth token auto-refreshes. |
| **Intelalloc Quota Check** | Reads `/v1/usage` and reports quota, today's spend, per-model breakdown. Works even while generation endpoints are daily-capped. |

## Install

1. Copy `custom_nodes/intelalloc_image/` into your ComfyUI `custom_nodes/` directory.
2. Create `~/.codex/intelalloc-image/config.json`:

```json
{
  "endpoint": "https://backend.intelalloc.com/v1/images/generations",
  "edits_endpoint": "https://backend.intelalloc.com/v1/images/edits",
  "model": "gpt-image-2",
  "default_size": "2048x1152",
  "default_quality": "medium",
  "user_agent": "codex_cli_rs/0.77.0 (Linux; x86_64) Terminal",
  "api_key": "<your-intelalloc-key>",
  "api_keys": ["<key-1>", "<key-2>"]
}
```

3. (Optional, for the K3 node) have kimi-code CLI credentials at `~/.kimi-code/credentials/kimi-code.json`.
4. Restart ComfyUI.

Credentials are read at runtime from the config files above — never hardcoded. The `user_agent` matters: the relay's Cloudflare rules reject generic library UAs (HTTP 403 / error 1010).

## Workflow templates (`workflows/`)

- **Titan 默认工作流 _ K3提示词 + gpt-image-2.json** — brief → K3 prompt design → gpt-image-2 → preview/save.
- **UI 风格发散 _ 三方向预览.json** — one brief → three style directions (minimalist-monochrome / dark-terminal-cockpit / editorial-paper) rendered side by side for direction review. Uses low quality by default to save quota.

Import via the Workflows sidebar in the ComfyUI frontend.

## Hard-won API facts (read before debugging)

- **Sizes are advisory server-side, exact client-side.** The server may return different dimensions than requested; the node's `size_fix` (on by default) center-crops and resizes to the exact requested size, and `info` shows `requested / actual_in / final`. Turn `size_fix` off to keep the model-native framing.
- **Undocumented sizes silently fall back** to ~1254×1254. Reliable sizes: `1024x1024, 1536x1024, 1024x1536, 2048x1152, 1152x2048, 2048x2048, 3840x2160, 2160x3840`.
- **True transparency is unsupported** (`background: transparent` → HTTP 400). 去背景 mode is a prompt-driven white-background substitute; the optional `alpha_from_white` widget then keys the white background into a real alpha channel + MASK (approximate — avoid for white subjects).
- **HTTP 429 `USAGE_LIMIT_EXCEEDED`** = per-key daily cap, resets next day. The nodes automatically fail over through the `api_keys` list (last-known-good key first), so multiple keys pool their daily allowances; the error is only raised when every key is capped. `/v1/usage` stays available (use the Quota Check node).
- Responses may be JSON or SSE (`text/event-stream` with `:` heartbeat lines and partial-image events); this pack parses both and returns final images only.
- No dedicated upscale / background-removal endpoints exist — both are prompt/params over the standard generations/edits endpoints.

## Agent skill

`skills/ui-dev-comfyui/SKILL.md` is an [Agent Skills](https://agentskills.io)-format playbook that wires these nodes into a UI-design pipeline: style-direction exploration → MagicPath injection → repo implementation. Install it into your agent host (e.g. `npx skills add <this-repo> --skill ui-dev-comfyui`) or copy the folder into your skills directory.

## Credits

- API conventions aligned with the official [IntelAlloc image skill](https://github.com/TakeshiKaneshivo/IntelAlloc-Image-Skill) (`skills/intelalloc-image`).
- Workflow variant organization follows the official ComfyUI "Poster Scene Mockups" template pattern.
