import base64
import io
import json
import os
import random
import re
import ssl
import time
import urllib.error
import urllib.request
import uuid

import numpy as np
import torch
from PIL import Image, ImageFilter, ImageOps

MAX_RETRY_COUNT = 2
TIMEOUT = 60 * 60
RETRYABLE_HTTP = {408, 409, 425, 500, 503, 504, 524}
UPLOAD_OPTIMIZE_MAX_EDGE = 2048
UPLOAD_OPTIMIZE_JPEG_QUALITY = 85
UPLOAD_OPTIMIZE_MIN_BYTES = 512 * 1024
WHITE_KEY_THRESHOLD = 240


class DailyLimitError(RuntimeError):
    pass


class ImageResponseError(RuntimeError):
    pass


def auth_headers(cfg, extra=None, key=None):
    headers = {
        "Authorization": "Bearer " + (key or cfg["api_key"]),
        "User-Agent": cfg["user_agent"],
        "Accept": "text/event-stream",
        "Cache-Control": "no-cache",
    }
    if extra:
        headers.update(extra)
    return headers


# ---------- multi-key failover (per-key daily cap on the relay) ----------

KEY_CURSOR_PATH = os.path.expanduser("~/.codex/intelalloc-image/.key_cursor")


def _keys(cfg):
    keys = [k for k in (cfg.get("api_keys") or []) if isinstance(k, str) and k]
    if not keys and cfg.get("api_key"):
        keys = [cfg["api_key"]]
    return keys


def _read_cursor(n):
    try:
        with open(KEY_CURSOR_PATH, "r", encoding="utf-8") as f:
            return int(f.read().strip()) % max(n, 1)
    except Exception:
        return 0


def _write_cursor(i):
    try:
        with open(KEY_CURSOR_PATH, "w", encoding="utf-8") as f:
            f.write(str(i))
    except OSError:
        pass


def with_key_rotation(cfg, fn):
    """Run fn(api_key), failing over to the next key on DailyLimitError.

    Starts from the last-known-good key (persisted cursor), tries each key at
    most once, and only raises when every key is daily-capped.
    """
    keys = _keys(cfg)
    if not keys:
        raise RuntimeError("intelalloc config 缺少 api_key / api_keys")
    start = _read_cursor(len(keys))
    last_exc = None
    for step in range(len(keys)):
        idx = (start + step) % len(keys)
        try:
            result = fn(keys[idx])
            _write_cursor(idx)
            return result
        except DailyLimitError as exc:
            last_exc = exc
    raise DailyLimitError(
        f"全部 {len(keys)} 个 key 的当日限额均已用完，次日重置后自动恢复，"
        "或联系中转站管理员提高当日限额。"
    ) from last_exc


def explain_http(error):
    try:
        body = error.read().decode("utf-8", "replace")[:600]
    except OSError:
        body = ""
    if error.code == 429 and any(
        code in body for code in ("USAGE_LIMIT_EXCEEDED", "DAILY_LIMIT_EXCEEDED")
    ):
        return DailyLimitError(
            "中转站当日出图限额已用完，与节点或本机无关；限额次日自动重置，"
            "也可用 Intelalloc Quota Check 节点查看账户额度。"
        )
    if error.code == 429:
        return RuntimeError("relay HTTP 429: 请求过于频繁，请稍后重试。")
    return RuntimeError(f"relay HTTP {error.code}: {body}")


def _send(request):
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            return read_image_response(response)
    except urllib.error.HTTPError as error:
        raise explain_http(error) from error


def _with_retries(fn):
    for attempt in range(MAX_RETRY_COUNT + 1):
        try:
            return fn()
        except DailyLimitError:
            raise
        except (
            RuntimeError,
            urllib.error.URLError,
            TimeoutError,
            ssl.SSLError,
            ConnectionError,
        ) as exc:
            retryable = isinstance(exc, RuntimeError) and any(
                f"relay HTTP {code}" in str(exc) for code in RETRYABLE_HTTP | {429}
            )
            transient = isinstance(
                exc, (urllib.error.URLError, TimeoutError, ssl.SSLError, ConnectionError)
            )
            if attempt >= MAX_RETRY_COUNT or not (retryable or transient):
                raise
            time.sleep(min(8.0, 1.0 * (2 ** attempt)) + random.random() * 0.25)


def _decode_b64(value):
    value = re.sub(r"^data:image/[^;]+;base64,", "", value.strip())
    return base64.b64decode(value)


def _extract_b64s(payload):
    if not isinstance(payload, dict):
        return []
    images = []
    for key in ("b64_json", "partial_image_b64", "image", "image_b64", "image_base64"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            images.append(value)
    for key in ("data", "result"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            images.extend(_extract_b64s(nested))
        if isinstance(nested, list):
            for item in nested:
                images.extend(_extract_b64s(item))
    return images


def _decode_images(values):
    images = []
    for value in values:
        with Image.open(io.BytesIO(_decode_b64(value))) as image:
            images.append(image.copy())
    return images


def read_streamed(text):
    event_name = ""
    data_lines = []
    values = []
    for line in [*text.splitlines(), ""]:
        if not line.strip():
            values.extend(_process_event(event_name, "\n".join(data_lines)))
            event_name = ""
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        name, separator, value = line.partition(":")
        if separator and name.lower() == "event":
            event_name = value.lstrip()
        elif separator and name.lower() == "data":
            data_lines.append(value.lstrip())
    if not values:
        raise ImageResponseError("relay SSE 流结束但没有最终图片")
    return _decode_images(values)


def _process_event(event_name, data_text):
    data_text = (data_text or "").strip()
    if not data_text or data_text == "[DONE]":
        return []
    try:
        payload = json.loads(data_text)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    event_type = str(payload.get("type") or event_name)
    if "failed" in event_type.lower() or "error" in event_type.lower():
        raise ImageResponseError("relay SSE 返回出图错误")
    if "partial" in event_type.lower():
        return []
    return _extract_b64s(payload)


def _looks_like_sse(text):
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(":"):
            continue
        return stripped.startswith(("event:", "data:"))
    return False


def read_image_response(response):
    content_type = response.headers.get("Content-Type", "")
    text = response.read().decode("utf-8", errors="replace")
    if "text/event-stream" in content_type.lower() or _looks_like_sse(text):
        return read_streamed(text)
    payload = json.loads(text)
    values = _extract_b64s(payload)
    if not values:
        raise ImageResponseError("relay returned no image: " + text[:400])
    return _decode_images(values)


def _optimize_upload(pil_image, force):
    image = ImageOps.exif_transpose(pil_image)
    image.thumbnail(
        (UPLOAD_OPTIMIZE_MAX_EDGE, UPLOAD_OPTIMIZE_MAX_EDGE),
        Image.Resampling.LANCZOS,
    )
    if image.mode in {"RGBA", "LA"}:
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image.convert("RGB"), mask=image.getchannel("A"))
        image = background
    else:
        image = image.convert("RGB")
    png_buffer = io.BytesIO()
    image.save(png_buffer, format="PNG")
    png_bytes = png_buffer.getvalue()
    if not force and len(png_bytes) < UPLOAD_OPTIMIZE_MIN_BYTES:
        return png_bytes, "image/png", "input.png"
    jpeg_buffer = io.BytesIO()
    image.save(
        jpeg_buffer,
        format="JPEG",
        quality=UPLOAD_OPTIMIZE_JPEG_QUALITY,
        optimize=True,
    )
    jpeg_bytes = jpeg_buffer.getvalue()
    if len(jpeg_bytes) < len(png_bytes):
        return jpeg_bytes, "image/jpeg", "input.jpg"
    return png_bytes, "image/png", "input.png"


def post_json(url, payload, cfg):
    def attempt(key):
        request = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=auth_headers(
                cfg, {"Content-Type": "application/json; charset=utf-8"}, key=key
            ),
            method="POST",
        )
        return _with_retries(lambda: _send(request))

    return with_key_rotation(cfg, attempt)


def post_multipart(url, fields, pil_images, cfg):
    boundary = "----IntelAllocImage" + uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(("--" + boundary + "\r\n").encode("utf-8"))
        parts.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        encoded = json.dumps(value) if isinstance(value, bool) else str(value)
        parts.extend((encoded.encode("utf-8"), b"\r\n"))
    force = len(pil_images) > 1
    for index, image in enumerate(pil_images, start=1):
        data, mime, original_name = _optimize_upload(image, force)
        base, extension = os.path.splitext(original_name)
        filename = f"{base}-{index}{extension}"
        parts.append(("--" + boundary + "\r\n").encode("utf-8"))
        parts.append(
            (
                f'Content-Disposition: form-data; name="image[]"; filename="{filename}"\r\n'
                f"Content-Type: {mime}\r\n\r\n"
            ).encode("utf-8")
        )
        parts.extend((data, b"\r\n"))
    parts.append(("--" + boundary + "--\r\n").encode("utf-8"))

    def attempt(key):
        request = urllib.request.Request(
            url,
            data=b"".join(parts),
            headers=auth_headers(
                cfg,
                {"Content-Type": f"multipart/form-data; boundary={boundary}"},
                key=key,
            ),
            method="POST",
        )
        return _with_retries(lambda: _send(request))

    return with_key_rotation(cfg, attempt)


def tensor_to_pils(image_tensor):
    images = []
    for image in image_tensor:
        array = (image.cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
        images.append(Image.fromarray(array))
    return images


def fit_image_to_size(image, size):
    if image.size == size:
        return image
    return ImageOps.fit(
        image,
        size,
        method=Image.Resampling.LANCZOS,
        centering=(0.5, 0.5),
    )


def white_key_to_alpha(image):
    rgb = image.convert("RGB")
    hsv = np.asarray(rgb.convert("HSV"))
    white = (hsv[:, :, 2] > WHITE_KEY_THRESHOLD) & (
        hsv[:, :, 1] < 255 - WHITE_KEY_THRESHOLD
    )
    alpha = Image.fromarray(np.where(white, 0, 255).astype(np.uint8))
    alpha = alpha.filter(ImageFilter.GaussianBlur(radius=1))
    output = rgb.convert("RGBA")
    output.putalpha(alpha)
    return output


def pils_to_tensor(pil_images):
    mode = (
        "RGBA"
        if any(
            "A" in image.getbands() or "transparency" in image.info
            for image in pil_images
        )
        else "RGB"
    )
    size = pil_images[0].size
    fill = (0, 0, 0, 0) if mode == "RGBA" else (255, 255, 255)
    arrays = [
        np.asarray(
            ImageOps.pad(
                image.convert(mode),
                size,
                method=Image.Resampling.LANCZOS,
                color=fill,
            ),
            dtype=np.float32,
        )
        / 255.0
        for image in pil_images
    ]
    return torch.from_numpy(np.stack(arrays))
