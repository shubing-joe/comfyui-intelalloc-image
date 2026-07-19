"""Intelalloc gpt-image-2 generation and edits node for ComfyUI.

Requested sizes are advisory and the actual dimensions are reported by the info
output. The server does not support true transparency, so remove-background
mode uses a clean white-background prompt instead. Credentials, endpoints,
model, and User-Agent are read from config at runtime.
"""

import importlib
import json
import os
import re

_image_api = importlib.import_module(".image_api", __name__)
_DailyLimitError = _image_api.DailyLimitError
_explain_http = _image_api.explain_http
_fit_image_to_size = _image_api.fit_image_to_size
_pils_to_tensor = _image_api.pils_to_tensor
_post_json = _image_api.post_json
_post_multipart = _image_api.post_multipart
_read_image_response = _image_api.read_image_response
_read_streamed = _image_api.read_streamed
_tensor_to_pils = _image_api.tensor_to_pils
_white_key_to_alpha = _image_api.white_key_to_alpha

CONFIG_PATH = os.path.expanduser("~/.codex/intelalloc-image/config.json")

RATIOS = ["智能", "21:9", "16:9", "3:2", "4:3", "1:1", "3:4", "2:3", "9:16", "自定义"]
RESOLUTIONS = ["1K", "2K", "4K", "自定义"]
QUALITIES = ["low", "medium", "high"]
BACKGROUNDS = ["auto", "transparent", "opaque"]
MODES = ["生成/编辑(自动)", "放大", "去背景"]
SIZE_FIXES = ["裁切+缩放到请求尺寸", "不处理"]
ALPHA_FROM_WHITE = ["关", "开"]
RATIO_RESOLUTION_SIZES = {
    "21:9": {"1K": "1536x658", "2K": "2048x878", "4K": "3840x1646"},
    "16:9": {"1K": "1536x864", "2K": "2048x1152", "4K": "3840x2160"},
    "3:2": {"1K": "1536x1024", "2K": "2048x1365", "4K": "3840x2560"},
    "4:3": {"1K": "1024x768", "2K": "2048x1536", "4K": "3840x2880"},
    "1:1": {"1K": "1024x1024", "2K": "2048x2048", "4K": "4096x4096"},
    "3:4": {"1K": "1152x1536", "2K": "1536x2048", "4K": "3072x4096"},
    "2:3": {"1K": "1024x1536", "2K": "1365x2048", "4K": "2731x4096"},
    "9:16": {"1K": "864x1536", "2K": "1152x2048", "4K": "2160x3840"},
}
OUTPUT_FORMAT = "png"
PARTIAL_IMAGES = 2
MAX_INPUT_IMAGES = 16
UPSCALE_PROMPT_PREFIX = (
    "Upscale this image to the selected resolution, preserve composition and "
    "details, no style change. "
)
REMOVE_BACKGROUND_PROMPT_PREFIX = (
    "Isolate the subject on a clean plain white background, product-cutout style, "
    "no shadows. "
)


class IntelallocImageInputError(ValueError):
    pass


class IntelallocImageConfigError(RuntimeError):
    pass


def _load_cfg():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _resolve_size(ratio, resolution, custom_size):
    if ratio == "自定义" or resolution == "自定义":
        match = re.fullmatch(r"([1-9]\d*)[xX]([1-9]\d*)", custom_size.strip())
        if match is None:
            raise IntelallocImageInputError(
                "custom_size 必须使用 WxH 格式，例如 2048x1152"
            )
        return f"{int(match.group(1))}x{int(match.group(2))}"
    if ratio == "智能":
        return "auto"
    return RATIO_RESOLUTION_SIZES[ratio][resolution]


class IntelallocImageGen:
    """Generate or edit images; remove-background is a white-background substitute."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "prompt": ("STRING", {"multiline": True, "default": ""}),
                "ratio": (RATIOS, {"default": "智能"}),
                "resolution": (RESOLUTIONS, {"default": "2K"}),
                "custom_size": ("STRING", {"default": "2048x1152"}),
                "quality": (QUALITIES, {"default": "medium"}),
                "background": (BACKGROUNDS, {"default": "auto"}),
                "n": ("INT", {"default": 1, "min": 1, "max": 4}),
                "mode": (MODES, {"default": "生成/编辑(自动)"}),
                "size_fix": (SIZE_FIXES, {"default": "裁切+缩放到请求尺寸"}),
                "alpha_from_white": (ALPHA_FROM_WHITE, {"default": "关"}),
            },
            "optional": {
                "image": ("IMAGE",),
            },
        }

    RETURN_TYPES = ("IMAGE", "STRING", "STRING", "MASK")
    RETURN_NAMES = ("image", "revised_prompt", "info", "mask")
    FUNCTION = "run"
    CATEGORY = "api/intelalloc"
    DESCRIPTION = (
        "支持生成/自动编辑、放大和去背景；参考图批次最多 16 张。服务端不支持真透明，"
        "去背景为白底替代方案。白底转透明是近似方案，白色主体慎用。"
    )

    def run(
        self,
        prompt,
        ratio,
        resolution,
        custom_size,
        quality,
        background,
        n,
        mode,
        size_fix,
        alpha_from_white,
        image=None,
    ):
        prompt = prompt.strip()
        if not prompt:
            raise IntelallocImageInputError("prompt is empty")
        if mode == "放大":
            if image is None:
                raise IntelallocImageInputError("放大模式必须连接 image 输入")
            prompt = UPSCALE_PROMPT_PREFIX + prompt
        elif mode == "去背景":
            prompt = REMOVE_BACKGROUND_PROMPT_PREFIX + prompt
            background = "auto"
        elif mode != "生成/编辑(自动)":
            raise IntelallocImageInputError(f"未知模式: {mode}")

        cfg = _load_cfg()
        missing = [
            name
            for name in ("api_key", "endpoint", "edits_endpoint", "model", "user_agent")
            if not cfg.get(name)
        ]
        if missing:
            raise IntelallocImageConfigError(
                f"intelalloc config 缺少字段: {', '.join(missing)}"
            )
        requested_size = _resolve_size(ratio, resolution, custom_size)
        scalar = {
            "model": cfg["model"],
            "prompt": prompt,
            "size": requested_size,
            "quality": quality,
            "output_format": OUTPUT_FORMAT,
            "stream": True,
            "partial_images": PARTIAL_IMAGES,
            "background": background,
        }

        pil_outputs = []
        if image is None:
            for _ in range(n):
                pil_outputs.extend(_post_json(cfg["endpoint"], scalar, cfg))
        else:
            pils = _tensor_to_pils(image)
            if len(pils) > MAX_INPUT_IMAGES:
                raise IntelallocImageInputError(
                    f"edits 最多 {MAX_INPUT_IMAGES} 张参考图, 当前 {len(pils)} 张"
                )
            for _ in range(n):
                pil_outputs.extend(
                    _post_multipart(cfg["edits_endpoint"], scalar, pils, cfg)
                )

        actual_sizes = [output.size for output in pil_outputs]
        size_fix_enabled = size_fix == "裁切+缩放到请求尺寸"
        if size_fix_enabled and requested_size != "auto":
            target_size = tuple(int(value) for value in requested_size.split("x"))
            pil_outputs = [
                _fit_image_to_size(output, target_size) for output in pil_outputs
            ]

        alpha_enabled = mode == "去背景" and alpha_from_white == "开"
        if alpha_enabled:
            pil_outputs = [_white_key_to_alpha(output) for output in pil_outputs]

        image_tensor = _pils_to_tensor(pil_outputs)
        mask = image_tensor[:, :, :, 3] if alpha_enabled else image_tensor.new_zeros(image_tensor.shape[:3])
        info = "\n".join(
            f"requested={requested_size} actual_in={actual_width}x{actual_height} "
            f"final={output.width}x{output.height} mode={mode} "
            f"size_fix={'on' if size_fix_enabled else 'off'}"
            for (actual_width, actual_height), output in zip(actual_sizes, pil_outputs)
        )
        return (image_tensor, "", info, mask)


NODE_CLASS_MAPPINGS = {
    "IntelallocImageGen": IntelallocImageGen,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "IntelallocImageGen": "Intelalloc Image (gpt-image-2)",
}

for _module_name in ("kimi_k3", "llm", "quota"):
    _module = importlib.import_module(f".{_module_name}", __name__)
    NODE_CLASS_MAPPINGS.update(_module.NODE_CLASS_MAPPINGS)
    NODE_DISPLAY_NAME_MAPPINGS.update(_module.NODE_DISPLAY_NAME_MAPPINGS)
