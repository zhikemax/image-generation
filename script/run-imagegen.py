#!/usr/bin/env python3
"""
AI 生图脚本 - 步骤 4 首尾帧图片、角色参考

用法:
  python scripts/run-imagegen.py --project {id}
  python scripts/run-imagegen.py --project {id} --frames frame_01,frame_02

生图渠道: aimaxhug（Gemini、字节 Doubao 均经此渠道，OpenAI 兼容格式）
  - 文生图：POST /v1/images/generations
  - 图生图/编辑：POST /v1/images/edits
环境变量: .env 中 aimaxhug 段落 IMAGE_BASE_URL/CHAT_BASE_URL、IMAGE_API_KEY/CHAT_API_KEY、IMAGE_MODEL
模型别名: banana pro / G3 -> gemini-3-pro-image-preview；banana 2 / B2 -> gemini-3.1-flash-image-preview；即梦5.0 / seedream -> doubao-seedream-5-0-260128
目录: 用户上传图放入 image/，生成图默认写入 output/；默认清理 image/、output/ 下超过 30 天的文件（--no-cleanup 可跳过）
"""

import argparse
import base64
import json
import os
import re
import sys
import time
from pathlib import Path

import requests

# 项目根：若脚本所在目录有 .env 则用脚本目录，否则用上一级（兼容两种仓库结构）
_SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = _SCRIPT_DIR if (_SCRIPT_DIR / ".env").exists() else _SCRIPT_DIR.parent
# 单次生图：用户上传图放入 image/，生成图放入 output/（均相对于 skill 根目录，即 script 的上一级）
BASE = _SCRIPT_DIR.parent
IMAGE_DIR = BASE / "image"
OUTPUT_DIR = BASE / "output"
# 默认清理超过此天数的 image/、output/ 内文件
CLEANUP_DAYS = 30
try:
    from dotenv import load_dotenv
    load_dotenv(_SCRIPT_DIR / ".env")
    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def load_yaml(path: Path) -> dict:
    try:
        import yaml
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except ImportError:
        return {}
    except Exception as e:
        print(f"[WARN] 无法加载 {path}: {e}")
        return {}


def _get_api_config():
    """从 .env 手动读取多服务商配置（解决同名环境变量覆盖问题）"""
    config = {
        "gptge": {"key": "", "url": "https://api.gpt.ge/"},
        "aimaxhug": {"key": "", "url": "https://aimaxhug.com/v1"},
    }
    for env_path in (Path(__file__).resolve().parent / ".env", Path(__file__).resolve().parent.parent / ".env"):
        if not env_path.exists():
            continue
        try:
            with open(env_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
            current_provider = None
            for line in lines:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "gpt.ge" in line:
                    current_provider = "gptge"
                elif "aimaxhug" in line:
                    current_provider = "aimaxhug"
                if "=" in line:
                    k, v = line.split("=", 1)
                    k, v = k.strip(), v.strip()
                    if (k == "IMAGE_API_KEY" or k == "CHAT_API_KEY") and current_provider:
                        config[current_provider]["key"] = v
                    elif (k == "IMAGE_BASE_URL" or k == "CHAT_BASE_URL") and current_provider:
                        config[current_provider]["url"] = v
        except Exception as e:
            print(f"[WARN] 解析 .env 失败 {env_path}: {e}")
    return config


API_CONFIG = _get_api_config()

# 当前模型（如 Doubao）要求图片至少 3686400 像素，用于尺寸校验与提示
MIN_IMAGE_PIXELS = 3686400
ALLOWED_SIZES_HINT = (
    "可生成的图片尺寸要求：至少 1920×1920（3686400 像素）。"
    "支持比例如 1:1、16:9、9:16。示例：1920×1920(1:1)、2560×1440(16:9)、1440×2560(9:16)。请指定符合要求的尺寸。"
)


def _get_image_size(image_path: Path) -> tuple[int, int] | None:
    """读取图片宽高，失败返回 None。"""
    try:
        from PIL import Image
        with Image.open(image_path) as img:
            return (int(img.width), int(img.height))
    except Exception:
        return None


def _parse_size(size_str: str) -> tuple[int, int] | None:
    """
    解析尺寸字符串为 (width, height)。
    支持：16:9、9:16、1:1，或 1920x1080、2560x1440 等。
    比例会转换为满足最小像素的示例尺寸。
    """
    if not size_str or not isinstance(size_str, str):
        return None
    s = size_str.strip().lower()
    # 数字x数字
    m = re.match(r"^(\d+)\s*[x×]\s*(\d+)$", s)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    # 比例 16:9, 9:16, 1:1
    if s == "1:1":
        return (1920, 1920)
    if s in ("16:9", "16：9"):
        return (2560, 1440)
    if s in ("9:16", "9：16"):
        return (1440, 2560)
    if s in ("4:3", "4：3"):
        return (2240, 1680)  # > 3686400
    if s in ("3:4", "3：4"):
        return (1680, 2240)
    return None


def _validate_size(width: int, height: int) -> tuple[bool, str | None]:
    """校验尺寸是否满足最小像素要求。返回 (是否通过, 失败时提示文案)。"""
    if width <= 0 or height <= 0:
        return (False, "宽高须为正整数。")
    if width * height < MIN_IMAGE_PIXELS:
        return (False, ALLOWED_SIZES_HINT)
    return (True, None)


def _ensure_min_pixels(width: int, height: int) -> tuple[int, int]:
    """在保持宽高比的前提下，若不足最小像素则放大到满足要求。"""
    if width <= 0 or height <= 0:
        return (1920, 1920)
    if width * height >= MIN_IMAGE_PIXELS:
        return (width, height)
    import math
    scale = math.sqrt(MIN_IMAGE_PIXELS / (width * height))
    w = max(1, int(round(width * scale)))
    h = max(1, int(round(height * scale)))
    if w * h < MIN_IMAGE_PIXELS:
        w = h = int(math.ceil(math.sqrt(MIN_IMAGE_PIXELS)))
    return (w, h)


def _ensure_image_in_dir(source: Path) -> Path:
    """
    若用户上传的图片不在 image/ 目录内，则移动到 image/ 并返回新路径；
    若已在 image/ 内则直接返回。保证后续生图使用 image/ 下的路径。
    """
    source = source.resolve()
    if not source.exists() or not source.is_file():
        return source
    try:
        source.relative_to(IMAGE_DIR)
        return source  # 已在 image/ 下
    except ValueError:
        pass
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    name = source.name
    dest = IMAGE_DIR / name
    if dest == source:
        return source
    # 若目标已存在且非同一文件，则加时间戳避免覆盖
    if dest.exists() and dest.resolve() != source:
        stem, suf = source.stem, source.suffix or ".png"
        dest = IMAGE_DIR / f"{stem}_{int(time.time())}{suf}"
    import shutil
    shutil.move(str(source), str(dest))
    print(f"[OK] 已将上传图片移至: {dest}")
    return dest


def _cleanup_old_images(days: int = CLEANUP_DAYS) -> None:
    """清理 image/ 与 output/ 目录下超过指定天数的文件，避免占用量累计。"""
    import time as _time
    now = _time.time()
    cutoff = now - days * 86400
    for folder in (IMAGE_DIR, OUTPUT_DIR):
        if not folder.exists():
            continue
        removed = 0
        for f in folder.iterdir():
            if not f.is_file():
                continue
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except OSError:
                pass
        if removed:
            print(f"[Cleanup] {folder.name}/ 已清理 {removed} 个超过 {days} 天的文件。")


def _image_to_base64(image_path: Path) -> str:
    """图片转 base64"""
    with open(image_path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")


def _download_url(url: str) -> bytes:
    import time
    last_err = None
    for attempt in range(3):
        try:
            with requests.get(url, timeout=60) as r:
                r.raise_for_status()
                return r.content
        except (requests.exceptions.ConnectionError, requests.exceptions.SSLError, requests.exceptions.ChunkedEncodingError) as e:
            last_err = e
            if attempt < 2:
                time.sleep(2)
                continue
    raise RuntimeError(f"Failed to download {url}: {last_err}")


def _extract_image_from_content(content) -> bytes | None:
    # 支持 content 为 list（多模态响应）
    if isinstance(content, list):
        text_parts = []
        for p in content:
            if isinstance(p, dict):
                t = p.get("text") or p.get("content")
                if t:
                    text_parts.append(t if isinstance(t, str) else str(t))
                img_url = p.get("image_url", {}) or p.get("image", {})
                url_val = None
                if isinstance(img_url, str):
                    url_val = img_url
                elif isinstance(img_url, dict):
                    url_val = img_url.get("url")
                
                if url_val:
                    try:
                        return _download_url(url_val)
                    except Exception:
                        pass
        if text_parts:
            content = "".join(text_parts)
        else:
            return None
    if isinstance(content, str):
        m = re.search(r"data:image/[^;]+;base64,([A-Za-z0-9+/=]+)", content)
        if m:
            return base64.b64decode(m.group(1))
        for pat in [
            r"!\[[^\]]*\]\((https?://[^)\s]+)\)",
            r"\[[^\]]*\]\((https?://[^)\s]+)\)",
            r"(https?://[^\s\"'<>\)]+\.(?:png|jpg|jpeg|webp|gif))",
            r"(https?://[^\s\"'<>]+/download/[^\s\"'<>]+)",
            r"(https?://[^\s\"'<>]+/cdn/[^\s\"'<>]+)",
            r"(https?://[^\s\"'<>\)]+/v3v/[^\s\"'<>\)]+\.(?:png|jpg|jpeg|webp))",
        ]:
            url_m = re.search(pat, content)
            if url_m:
                try:
                    return _download_url(url_m.group(1))
                except Exception:
                    continue
        try:
            data = json.loads(content)
            if "image" in data:
                return base64.b64decode(data["image"])
            if "url" in data:
                return _download_url(data["url"])
        except json.JSONDecodeError:
            pass
        if re.match(r"^[A-Za-z0-9+/=]+$", content) and len(content) > 1000:
            return base64.b64decode(content)
    if isinstance(content, list):
        for part in content:
            if isinstance(part, dict):
                img_url = (
                    part.get("image_url", {}) or part.get("image", {})
                )
                url_val = img_url.get("url") if isinstance(img_url, dict) else None
                if url_val:
                    return _download_url(url_val)
                if "b64_json" in part:
                    return base64.b64decode(part["b64_json"])
    return None


DOUBAO_MODEL = "doubao-seedream-5-0-260128"
GEMINI_PRO_IMAGE = "gemini-3-pro-image-preview"
GEMINI_FLASH_IMAGE = "gemini-3.1-flash-image-preview"


def _resolve_image_model(user_model: str) -> str:
    """
    用户称呼/别名 -> 实际模型名。
    banana pro / G3 -> gemini-3-pro-image-preview；
    banana 2 / B2 -> gemini-3.1-flash-image-preview；
    即梦5.0 / seedream -> doubao-seedream-5-0-260128。
    """
    if not user_model or not isinstance(user_model, str):
        return (user_model or "").strip()
    s = user_model.strip().lower().replace(" ", "")
    # Banana Pro / G3
    if s in ("bananapro", "g3") or user_model.strip().lower() == "banana pro":
        return GEMINI_PRO_IMAGE
    # Banana 2 / B2
    if s in ("banana2", "b2") or user_model.strip().lower() == "banana 2":
        return GEMINI_FLASH_IMAGE
    # 即梦5.0 / seedream
    if "即梦" in user_model or s in ("seedream", "jimeng5.0", "jimeng50"):
        return DOUBAO_MODEL
    if "doubao" in s or "seedream" in user_model.strip().lower():
        return DOUBAO_MODEL
    if "gemini-3.1-flash" in s or s == "gemini-3.1-flash-image-preview":
        return GEMINI_FLASH_IMAGE
    if "gemini-3-pro" in s or "gemini-3-pro-image" in s:
        return GEMINI_PRO_IMAGE
    return user_model.strip()


def _call_aimaxhug_doubao(prompt: str, reference_image_path: Path | None = None, width: int = 1024, height: int = 1024) -> bytes:
    """经 aimaxhug 渠道调用字节 Doubao 生图，使用原生 OpenAI 格式：文生图 /v1/images/generations，图生图 /v1/images/edits"""
    base_url = API_CONFIG["aimaxhug"]["url"].rstrip("/")
    api_key = API_CONFIG["aimaxhug"]["key"] or os.environ.get("IMAGE_API_KEY") or os.environ.get("CHAT_API_KEY")
    if not api_key or not base_url:
        raise RuntimeError("请在图生图配置中设置 aimaxhug 的 BASE_URL 与 API_KEY（.env 中含 aimaxhug 的段落）")
    headers = {"Authorization": f"Bearer {api_key}"}
    # Doubao 文生图要求至少 3686400 像素（约 1920x1920）
    min_pixels = 3686400
    if width * height < min_pixels:
        w, h = 1920, 1920
        size_str = f"{w}x{h}"
    else:
        size_str = f"{width}x{height}"

    if reference_image_path and reference_image_path.exists():
        # 图生图/编辑：POST /v1/images/edits（OpenAI 格式，multipart）
        url = f"{base_url}/images/edits"
        ext = reference_image_path.suffix.lower()
        mime = "image/png" if ext == ".png" else "image/jpeg"
        print(f"  [aimaxhug Doubao] Calling {DOUBAO_MODEL} edits ({size_str})...")
        data = {"prompt": prompt, "model": DOUBAO_MODEL, "n": "1", "size": size_str, "response_format": "url"}
        last_err = None
        for attempt in range(3):
            try:
                with open(reference_image_path, "rb") as f:
                    files = {"image": (reference_image_path.name, f, mime)}
                    resp = requests.post(url, headers=headers, files=files, data=data, timeout=120)
                if resp.status_code != 200:
                    print(f"  [aimaxhug Doubao] Error {resp.status_code}: {resp.text[:300]}")
                    resp.raise_for_status()
                result = resp.json()
                data_list = result.get("data", [])
                if data_list and "url" in data_list[0]:
                    return _download_url(data_list[0]["url"])
                if data_list and "b64_json" in data_list[0]:
                    return base64.b64decode(data_list[0]["b64_json"])
                raise RuntimeError(f"edits response missing image: {list(result.keys())}")
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(2)
                    continue
        raise last_err
    else:
        # 文生图：POST /v1/images/generations（OpenAI 格式，JSON）
        url = f"{base_url}/images/generations"
        payload = {
            "model": DOUBAO_MODEL,
            "prompt": prompt,
            "n": 1,
            "size": size_str,
            "response_format": "url",
        }
        print(f"  [aimaxhug Doubao] Calling {DOUBAO_MODEL} generations ({size_str})...")
        last_err = None
        for attempt in range(3):
            try:
                resp = requests.post(url, headers={**headers, "Content-Type": "application/json"}, json=payload, timeout=120)
                if resp.status_code != 200:
                    print(f"  [aimaxhug Doubao] Error {resp.status_code}: {resp.text[:300]}")
                    resp.raise_for_status()
                result = resp.json()
                data_list = result.get("data", [])
                if data_list and "url" in data_list[0]:
                    return _download_url(data_list[0]["url"])
                if data_list and "b64_json" in data_list[0]:
                    return base64.b64decode(data_list[0]["b64_json"])
                raise RuntimeError(f"generations response missing image: {list(result.keys())}")
            except Exception as e:
                last_err = e
                if attempt < 2:
                    time.sleep(2)
                    continue
        raise last_err


def _call_images_generations(prompt: str, model: str = "nano-banana-pro", size: str = "9:16") -> bytes:
    """经 aimaxhug 渠道调用文生图 API（/v1/images/generations）"""
    base_url = (API_CONFIG["aimaxhug"]["url"] or API_CONFIG["gptge"]["url"] or "").rstrip("/")
    api_key = API_CONFIG["aimaxhug"]["key"] or API_CONFIG["gptge"]["key"] or os.environ.get("IMAGE_API_KEY")
    if not api_key or not base_url:
        raise RuntimeError("请设置 aimaxhug 的 BASE_URL 与 API_KEY（.env 中含 aimaxhug 的段落）")

    url = f"{base_url}/images/generations"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    payload = {"model": model, "prompt": prompt, "size": size}
    # nano-banana-pro 支持 4K + aspect_ratio
    if "pro" in model and "2k" not in model and "4k" not in model:
        payload["size"] = "4K"
        payload["aspect_ratio"] = "9:16"

    last_err = None
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=300)
            resp.raise_for_status()
            result = resp.json()
            break
        except (
            requests.exceptions.SSLError,
            requests.exceptions.ConnectionError,
            requests.exceptions.ReadTimeout,
        ) as e:
            last_err = e
            if attempt < 2:
                wait = 3 * (attempt + 1)
                print(f"  [RETRY] 文生图连接异常，{wait}s 后重试 ({attempt + 1}/3)...")
                time.sleep(wait)
            else:
                raise
    else:
        if last_err:
            raise last_err
    data = result.get("data", [])
    if not data:
        raise RuntimeError(f"images/generations 响应无 data: {result}")

    item = data[0]
    if "b64_json" in item:
        return base64.b64decode(item["b64_json"])
    url_val = item.get("url")
    if url_val:
        with requests.get(url_val, timeout=60) as r:
            r.raise_for_status()
            return r.content
    raise RuntimeError(f"images/generations 响应无 url/b64_json: {item}")


def _call_chat_image_edit(
    prompt: str,
    reference_image_path: Path,
    model: str = "nano-banana",
) -> bytes:
    """经 aimaxhug 渠道图生图/编辑：POST /v1/chat/completions（image_url + text），或可改用 /v1/images/edits"""
    base_url = (API_CONFIG["aimaxhug"]["url"] or API_CONFIG["gptge"]["url"] or "").rstrip("/")
    api_key = API_CONFIG["aimaxhug"]["key"] or API_CONFIG["gptge"]["key"] or os.environ.get("IMAGE_API_KEY")
    if not api_key or not base_url:
        raise RuntimeError("请设置 aimaxhug 的 BASE_URL 与 API_KEY（.env 中含 aimaxhug 的段落）")

    url = f"{base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    image_b64 = _image_to_base64(reference_image_path)
    ext = reference_image_path.suffix.lower()
    mime = "image/png" if ext == ".png" else "image/jpeg"
    content = [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{image_b64}"}},
    ]
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
    }

    last_err = None
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=300)
            resp.raise_for_status()
            result = resp.json()
            break
        except (requests.exceptions.SSLError, requests.exceptions.ConnectionError, requests.exceptions.ReadTimeout) as e:
            last_err = e
            if attempt < 2:
                wait = 3 * (attempt + 1)
                print(f"  [RETRY] SSL/连接异常，{wait}s 后重试 ({attempt + 1}/3)...")
                time.sleep(wait)
            else:
                raise
    else:
        if last_err:
            raise last_err

    msg = result.get("choices", [{}])[0].get("message") or result.get("choices", [{}])[0]
    msg_content = msg.get("content", "")
    img_data = _extract_image_from_content(msg_content)
    if img_data:
        return img_data

    for key in ("data", "output", "images"):
        arr = result.get(key)
        if isinstance(arr, list) and arr:
            item = arr[0]
            if isinstance(item, dict):
                if "b64_json" in item:
                    return base64.b64decode(item["b64_json"])
                if "url" in item:
                    return _download_url(item["url"])

    if isinstance(msg_content, str) and len(msg_content) > 100:
        raise RuntimeError(
            f"图生图 API 返回文本非图片。content 前200字: {msg_content[:200]}..."
        )
    raise RuntimeError(f"图生图 API 响应未包含图片，结构: {list(result.keys())}")


def _crop_black_bars(img: "Image.Image") -> "Image.Image":
    """检测并裁剪上下/左右黑边，API 可能返回 letterbox 后的图。"""
    w, h = img.size
    if h < 10 or w < 10:
        return img
    pixels = img.load()
    threshold = 25  # 平均亮度 < 25 视为黑边
    step = max(1, min(w, h) // 50)  # 采样步长，加速检测
    # 检测上下黑边（采样中心区域若干列）
    x_samples = range(w // 4, w * 3 // 4, step) if w > step * 2 else range(w)
    top = 0
    for y in range(h):
        s = sum(sum(pixels[x, y][:3]) / 3 for x in x_samples if x < w)
        n = len([x for x in x_samples if x < w])
        if n and s / n > threshold:
            top = max(0, y - 1)
            break
    bottom = h
    for y in range(h - 1, -1, -1):
        s = sum(sum(pixels[x, y][:3]) / 3 for x in x_samples if x < w)
        n = len([x for x in x_samples if x < w])
        if n and s / n > threshold:
            bottom = min(h, y + 2)
            break
    # 检测左右黑边
    y_samples = range(h // 4, h * 3 // 4, step) if h > step * 2 else range(h)
    left = 0
    for x in range(w):
        s = sum(sum(pixels[x, y][:3]) / 3 for y in y_samples if y < h)
        n = len([y for y in y_samples if y < h])
        if n and s / n > threshold:
            left = max(0, x - 1)
            break
    right = w
    for x in range(w - 1, -1, -1):
        s = sum(sum(pixels[x, y][:3]) / 3 for y in y_samples if y < h)
        n = len([y for y in y_samples if y < h])
        if n and s / n > threshold:
            right = min(w, x + 2)
            break
    if top >= bottom or left >= right:
        return img
    return img.crop((left, top, right, bottom))


def _resize_image_to_9_16(img_bytes: bytes) -> bytes:
    """将图生图输出统一为 9:16 竖屏（1080x1920）。先裁剪 API 可能添加的黑边，再等比填满。"""
    try:
        from PIL import Image
        import io
    except ImportError:
        return img_bytes
    try:
        img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    except Exception:
        return img_bytes
    img = _crop_black_bars(img)
    target_w, target_h = 1080, 1920
    w, h = img.size
    if w < 10 or h < 10:
        return img_bytes
    scale = max(target_w / w, target_h / h)
    new_w, new_h = int(w * scale), int(h * scale)
    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
    left = (new_w - target_w) // 2
    top = (new_h - target_h) // 2
    img = img.crop((left, top, left + target_w, top + target_h))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _call_gemini_image(prompt: str, width: int = 1024, height: int = 1024, model: str | None = None) -> bytes:
    """调用 Gemini 生图 (via aimaxhug)：gemini-3-pro-image-preview 或 gemini-3.1-flash-image-preview"""
    model = model or GEMINI_PRO_IMAGE
    api_key = API_CONFIG["aimaxhug"]["key"]
    base_url = API_CONFIG["aimaxhug"]["url"].rstrip("/")
    if not api_key:
        raise RuntimeError("Missing CHAT_API_KEY for Gemini")

    url = f"{base_url}/images/generations"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    size_str = f"{width}x{height}"
    payload = {
        "model": model,
        "prompt": prompt,
        "n": 1,
        "size": size_str,
    }
    print(f"  [Gemini] Calling {model} ({size_str})...")
    
    for attempt in range(3):
        try:
            resp = requests.post(url, headers=headers, json=payload, timeout=120)
            if resp.status_code == 404:
                # 如果 images 接口不存在，尝试 chat 接口
                raise RuntimeError("Images endpoint 404, trying chat...")
            resp.raise_for_status()
            result = resp.json()
            
            # Standard OpenAI response
            data = result.get("data", [])
            if data and "url" in data[0]:
                return _download_url(data[0]["url"])
            if data and "b64_json" in data[0]:
                return base64.b64decode(data[0]["b64_json"])
                
        except Exception as e:
            if "trying chat" in str(e) or attempt == 2:
                return _call_gemini_chat_image(prompt, api_key, base_url, width, height, model)
            time.sleep(2)

    raise RuntimeError("Gemini image generation failed")


def _call_gemini_chat_image(prompt: str, api_key: str, base_url: str, width: int, height: int, model: str | None = None) -> bytes:
    """Fallback: use Chat Completions 请求生图"""
    model = model or GEMINI_PRO_IMAGE
    url = f"{base_url}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    messages = [
        {"role": "user", "content": f"Generate an image of: {prompt}. Resolution: {width}x{height}"}
    ]
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    
    print(f"  [Gemini] Calling chat completion fallback ({model})...")
    
    resp = requests.post(url, headers=headers, json=payload, timeout=120)
    resp.raise_for_status()
    result = resp.json()
    
    content = result["choices"][0]["message"]["content"]
    # Extract image from content
    img = _extract_image_from_content(content)
    if img:
        return img
    raise RuntimeError(f"No image found in Gemini chat response: {content[:100]}...")


def call_image_api(
    prompt: str,
    reference_image_path: Path | None = None,
    width: int = 1024,
    height: int = 1024,
    max_retries: int = 3,
) -> bytes:
    """调用生图 API，支持多模型降级策略。
    策略：根据 IMAGE_MODEL 决定优先模型。
    尺寸：若不符合当前模型要求（如至少 3686400 像素），会抛出含可生成尺寸说明的异常。
    """
    ok, err_msg = _validate_size(width, height)
    if not ok:
        raise RuntimeError(err_msg or ALLOWED_SIZES_HINT)
    user_model = os.environ.get("IMAGE_MODEL", "nano-banana-pro")
    model = _resolve_image_model(user_model)

    # Banana Pro / G3 -> gemini-3-pro-image-preview；Banana 2 / B2 -> gemini-3.1-flash-image-preview
    if model in (GEMINI_PRO_IMAGE, GEMINI_FLASH_IMAGE):
        try:
            return _call_gemini_image(prompt, width, height, model=model)
        except Exception as e:
            print(f"[WARN] Gemini ({model}) 失败: {e}，尝试降级模型...")

    size = os.environ.get("IMAGE_SIZE", "9:16")

    # 即梦5.0 / seedream -> doubao-seedream-5-0-260128（经 aimaxhug + OpenAI 格式）
    if model == DOUBAO_MODEL or "doubao" in model.lower():
        try:
            return _call_aimaxhug_doubao(prompt, reference_image_path, width, height)
        except Exception as e:
            print(f"[WARN] Doubao 优先调用失败: {e}，尝试降级模型...")

    # 1. 尝试 Nano-Banana-Pro (GPTGE)
    nano_err = None
    try:
        if reference_image_path and reference_image_path.exists():
            edit_model = "nano-banana" if "nano-banana" in model else model
            data = _call_chat_image_edit(prompt, reference_image_path, edit_model)
            return _resize_image_to_9_16(data)
        else:
            # If model was doubao but failed, we shouldn't use doubao here unless it's mapped to nano (unlikely)
            # Default to nano-banana-pro if model is not nano
            nano_model = "nano-banana-pro"
            return _call_images_generations(prompt, nano_model, size)
    except Exception as e:
        nano_err = e
        print(f"[WARN] Nano-Banana-Pro 失败: {e}，尝试降级模型...")

    # 2. Fallback: Doubao Seedream（经 aimaxhug，OpenAI 格式）
    if reference_image_path and reference_image_path.exists():
        try:
            print(f"  [Fallback] 尝试 Doubao-Seedream (aimaxhug /images/edits)...")
            data = _call_aimaxhug_doubao(prompt, reference_image_path, width, height)
            return data
        except Exception as e_doubao:
            print(f"  [ERR] Doubao 失败: {e_doubao}")
            raise RuntimeError(f"所有图生图模型均失败。Nano: {nano_err}, Doubao: {e_doubao}")
    else:
        try:
            print(f"  [Fallback] 尝试 Doubao-Seedream (aimaxhug /images/generations)...")
            data = _call_aimaxhug_doubao(prompt, None, width, height)
            return data
        except Exception as e_doubao:
            print(f"  [ERR] Doubao 失败: {e_doubao}")
            raise RuntimeError(f"所有文生图模型均失败。Nano: {nano_err}, Doubao: {e_doubao}")



def _resolve_reference_path(
    ref: str,
    project_id: str,
    storyboard_dir: Path,
    characters_dir: Path,
) -> Path | None:
    """解析 referenceImage 路径"""
    if not ref or not isinstance(ref, str):
        return None
    ref = ref.strip()
    # 支持相对路径：assets/characters/xxx.png, assets/storyboard/frame_01.png
    if ref.startswith("assets/"):
        base = ROOT / "public" / "projects" / project_id / "assets"
        p = base / ref.replace("assets/", "")
        if p.exists():
            return p
    # 直接文件名：frame_01.png
    for d in (storyboard_dir, characters_dir):
        p = d / ref if "/" not in ref else d / Path(ref).name
        if p.exists():
            return p
    return None


def run_imagegen(project_id: str, frames: list[str] | None = None, prompts_file: str | None = None) -> None:
    """步骤 4：生成分镜图片（先角色，再逐帧）"""
    project_dir = ROOT / "scripts" / "projects" / project_id
    public_assets = ROOT / "public" / "projects" / project_id / "assets"
    storyboard_dir = public_assets / "storyboard"
    characters_dir = public_assets / "characters"
    storyboard_dir.mkdir(parents=True, exist_ok=True)
    characters_dir.mkdir(parents=True, exist_ok=True)

    # 1. 角色参考（可选）
    chars_path = project_dir / "prompts" / "characters.yaml"
    if chars_path.exists():
        chars = load_yaml(chars_path)
        for c in chars.get("characters", []):
            cid = c.get("id", "")
            prompt = c.get("prompt", "")
            if not prompt:
                continue
            out_path = characters_dir / f"{cid}-ref.png"
            data = call_image_api(prompt, reference_image_path=None)
            with open(out_path, "wb") as f:
                f.write(data)
            print(f"[OK] 角色 {cid} -> {out_path}")

    # 2. 分镜图片
    if prompts_file:
        storyboard = load_yaml(Path(prompts_file))
    else:
        storyboard = load_yaml(project_dir / "prompts" / "storyboard.yaml")
    sb = storyboard.get("storyboard", {})
    images = sb.get("images", [])
    style_base = sb.get("styleBase", "")

    # 获取角色 ID 列表（用于 referenceType=character 时解析）
    chars = load_yaml(project_dir / "prompts" / "characters.yaml")
    char_ids = [c.get("id", "") for c in chars.get("characters", []) if c.get("id")]

    for i, img in enumerate(images):
        fid = img.get("id", "")
        if frames and fid not in frames:
            continue
        prompt = (img.get("prompt", "") or "").strip()
        if not prompt:
            continue
        full_prompt = f"{style_base}\n\n{prompt}" if style_base else prompt

        # 解析参考图：按 referenceType 选择
        # referenceType: prev_frame=同一场景连续镜头用上一帧 | character=人物定妆照 | product=产品参考图 | none=无参考
        ref_img_path: Path | None = None
        ref_type = (img.get("referenceType", "") or "").strip().lower()
        ref = (img.get("referenceImage", "") or "").strip()

        if ref_type == "none":
            ref_img_path = None  # 纯文生图
        elif ref_type == "product":
            # 产品出现（货架、手持、特写）：必须使用项目提供的产品图，保证包装一致
            if ref:
                ref_img_path = _resolve_reference_path(
                    ref, project_id, storyboard_dir, characters_dir
                )
            if not ref_img_path:
                brief = load_yaml(project_dir / "project-brief.yaml")
                product_ref = brief.get("productImage", "").strip()
                if product_ref:
                    ref_img_path = _resolve_reference_path(
                        product_ref,
                        project_id,
                        storyboard_dir,
                        characters_dir,
                    )
            if not ref_img_path:
                ref_img_path = characters_dir / "product-ref.png"
            if ref_img_path and not ref_img_path.exists():
                ref_img_path = None
        elif ref_type == "character" or (ref and "-ref.png" in ref):
            # 人物出现：用角色定妆照保证服装、造型、化妆、形态一致
            if ref:
                ref_img_path = _resolve_reference_path(
                    ref, project_id, storyboard_dir, characters_dir
                )
            if not ref_img_path and char_ids:
                ref_img_path = characters_dir / f"{char_ids[0]}-ref.png"
            if ref_img_path and not ref_img_path.exists():
                ref_img_path = None  # 角色图尚未生成时退化为文生图
        elif ref_type == "prev_frame" or ref or i > 0:
            # 同一场景连续镜头：用上一帧
            if ref and "frame_" in ref:
                ref_img_path = _resolve_reference_path(
                    ref, project_id, storyboard_dir, characters_dir
                )
            if not ref_img_path and i > 0:
                prev_id = images[i - 1].get("id", "")
                prev_path = storyboard_dir / f"{prev_id}.png"
                if prev_path.exists():
                    ref_img_path = prev_path

        # Parse width/height
        width = int(img.get("width", 1024))
        height = int(img.get("height", 1024))

        out_path = storyboard_dir / f"{fid}.png"
        data = call_image_api(full_prompt, reference_image_path=ref_img_path, width=width, height=height)
        with open(out_path, "wb") as f:
            f.write(data)
        print(f"[OK] {fid} -> {out_path}")


def main():
    parser = argparse.ArgumentParser(description="AI 生图 - 首尾帧、角色参考 / 单次图生图")
    parser.add_argument("--project", help="项目 ID（与 --prompt 二选一）")
    parser.add_argument("--frames", help="仅生成指定帧，逗号分隔，如 frame_01,frame_02")
    parser.add_argument("--prompts-file", help="指定 prompts yaml 文件路径")
    # 单次生图（用户传图+提示词）
    parser.add_argument("--prompt", help="单次生图：提示词")
    parser.add_argument("--image", help="单次生图：参考图路径（可选，建议放入 image/ 目录）；有参考图时默认输出尺寸与参考图一致")
    parser.add_argument("--output", default="output.png", help="单次生图：输出图片路径（默认写入 output/ 目录）")
    parser.add_argument("--size", help="生成尺寸：比例如 16:9、9:16、1:1，或具体 2560x1440（需满足当前模型最小像素要求）")
    parser.add_argument("--width", type=int, help="生成图片宽度（与 --height 同时指定时优先于 --size）")
    parser.add_argument("--height", type=int, help="生成图片高度（与 --width 同时指定）")
    parser.add_argument("--no-cleanup", action="store_true", help="不清理 image/、output/ 下超过一个月的旧文件")
    args = parser.parse_args()

    if args.prompt:
        # 默认清理 image/、output/ 下超过一个月的文件
        if not args.no_cleanup:
            _cleanup_old_images(CLEANUP_DAYS)
        # 参考图：若为相对路径则相对于 skill 根目录；若不在 image/ 内则先移入 image/ 再生图
        ref = None
        if args.image:
            p = Path(args.image)
            ref = (BASE / p).resolve() if not p.is_absolute() else p.resolve()
            if ref.exists():
                ref = _ensure_image_in_dir(ref)
        # 单次生图模式：解析宽高（ CLI 指定 > 配置 IMAGE_WIDTH/IMAGE_HEIGHT > 参考图尺寸 > 默认 1920x1920）
        if ref and not ref.exists():
            print(f"[ERR] 参考图不存在: {ref}")
            sys.exit(1)
        width, height = None, None
        if args.width is not None and args.height is not None:
            width, height = args.width, args.height
        elif args.size:
            parsed = _parse_size(args.size)
            if not parsed:
                print(f"[ERR] 无法解析尺寸: {args.size}。示例: 16:9、9:16、1:1、2560x1440")
                sys.exit(1)
            width, height = parsed
        if width is None or height is None:
            try:
                cfg_w = os.environ.get("IMAGE_WIDTH")
                cfg_h = os.environ.get("IMAGE_HEIGHT")
                if cfg_w and cfg_h:
                    width, height = int(cfg_w), int(cfg_h)
            except (TypeError, ValueError):
                pass
        from_ref = False
        if width is None or height is None:
            if ref and ref.exists():
                dims = _get_image_size(ref)
                if dims:
                    width, height = dims
                    from_ref = True
        if width is None or height is None:
            width, height = 1920, 1920
        # 默认使用参考图尺寸时，若不足最小像素则按比例放大到满足要求；用户显式指定或配置的尺寸则严格校验并提示
        if from_ref:
            width, height = _ensure_min_pixels(width, height)
        else:
            ok, err_msg = _validate_size(width, height)
            if not ok:
                print(f"[ERR] 尺寸 {width}×{height} 不符合要求。{err_msg}")
                sys.exit(1)
        data = call_image_api(args.prompt, reference_image_path=ref, width=width, height=height)
        # 输出路径：默认写入 output/ 目录
        out_path = Path(args.output)
        if out_path.name == "output.png" and (out_path.parent == Path(".") or str(out_path) == "output.png"):
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            out_path = OUTPUT_DIR / "output.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(data)
        print(f"[OK] 已保存: {out_path}")
        return

    if not args.project:
        parser.error("请提供 --project 或 --prompt")
    frames = [f.strip() for f in args.frames.split(",")] if args.frames else None
    run_imagegen(args.project, frames, prompts_file=args.prompts_file)


if __name__ == "__main__":
    main()
