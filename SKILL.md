---
name: image-generation
version: 1.0.0
description: >-
  经 aimaxhug 渠道生成与编辑图片，支持 Gemini（Banana Pro/G3、Banana 2/B2）与即梦 Doubao（即梦5.0/seedream）。先检查并引导配置 API Key（.env 或 OpenClaw 的 .openclaw/openclaw.json），配置后执行文生图或图生图。Use when the user provides an image and a text prompt for image generation, 图生图, 文生图, or asks to generate or edit images.
metadata:
  openclaw:
    emoji: "🖼️"
    skillKey: "image-generation"
    requires:
      env: ["IMAGE_API_KEY"]
---

# 生图（图生图 / 文生图）

经 **aimaxhug** 渠道调用生图 API，支持文生图与图生图/编辑；多模型可选，尺寸可默认参考图或配置/当次指定。

## Why This Skill

| Feature | This Skill |
|---------|------------|
| **渠道** | 统一 aimaxhug，OpenAI 兼容格式（/v1/images/generations、/v1/images/edits） |
| **模型** | Banana Pro / G3、Banana 2 / B2、即梦5.0 / seedream，别名即用 |
| **尺寸** | 图生图默认参考图尺寸；可配置统一尺寸或当次 `--size` / `--width` `--height` |
| **OpenClaw** | 已兼容，`entries["image-generation"].env` 注入，与 .env 行为一致 |
| **配置** | .env 或 .openclaw/openclaw.json，长期有效 |

**Bottom line:** 一处配置（aimaxhug），多模型别名，图生图默认与参考图同尺寸，支持 OpenClaw。

## 目录与清理

- **用户上传的图片**：调用时传入 `--image` 指向用户上传位置（任意路径即可）。脚本会**识别该路径**：若不在 **`image/`** 目录内，会先**将图片移动进 `image/`**，再使用该路径进行图生图。
- **生成的图片**：统一写入 **`output/`** 目录（不指定 `--output` 时为 `output/output.png`）。
- **默认清理**：每次单次生图前会自动清理 **`image/`** 与 **`output/`** 下**超过 30 天**的文件；加 `--no-cleanup` 可跳过清理。

## Quick Start

从本 skill 所在目录（`image-generation/`）执行，或将 `{baseDir}` 替换为该目录路径：

```bash
# 文生图（输出到 output/output.png）
python {baseDir}/script/run-imagegen.py --prompt "一只可爱的猫，卡通风格"

# 图生图/编辑（参考图放 image/，输出到 output/）
python {baseDir}/script/run-imagegen.py --prompt "改成油画风格" --image image/ref.png
```

## Usage

### 文生图

```bash
python {baseDir}/script/run-imagegen.py --prompt "your prompt" --output output.png
```

可选：`--size 16:9` 或 `--size 2560x1440`，或 `--width 2560 --height 1440`（需满足当前模型最小像素，如至少 1920×1920）。

### 图生图/编辑

传入用户上传的参考图路径（可为由上传得到任意路径）；脚本会先将其移入 **`image/`**，再生成并写入 **`output/`**：

```bash
python {baseDir}/script/run-imagegen.py --prompt "edit instructions" --image /path/to/uploaded.png
```

不指定 `--output` 时生成图写入 **`output/output.png`**；也可指定 `--output output/自定义名.png`。

- 默认输出尺寸为**用户传入的第一张参考图的尺寸**（不足最小像素时按比例放大）。
- 可选：`--size 16:9`、`--width` / `--height`；或通过环境变量 `IMAGE_WIDTH`、`IMAGE_HEIGHT` 配置统一尺寸。
- 加 `--no-cleanup` 可跳过本次对 image/、output/ 的 30 天清理。

支持的输入格式：PNG, JPG, JPEG, GIF, WEBP（参考图）。

## Environment

设置 **aimaxhug** 所需变量（任一组即可）：

- `IMAGE_API_KEY` 或 `CHAT_API_KEY`
- `IMAGE_BASE_URL` 或 `CHAT_BASE_URL`（如 `https://aimaxhug.com/v1`）

可写在项目根目录 **`.env`**（含 `aimaxhug` 的段落），或 OpenClaw 的 **`.openclaw/openclaw.json`** 中 `skills.entries["image-generation"].env`。

可选：`IMAGE_MODEL`（模型或别名）、`IMAGE_WIDTH`、`IMAGE_HEIGHT`（统一尺寸）、`IMAGE_SIZE`（比例）。

**若未配置**：先提示用户提供 API Key 与 Base URL，再写入 .env 或 openclaw.json；详见 [reference.md](reference.md)。

## How It Works

- 生图渠道统一为 **aimaxhug**，接口为 OpenAI 兼容：文生图 `POST /v1/images/generations`，图生图/编辑 `POST /v1/images/edits`。
- 脚本从 **环境变量** 读取配置；OpenClaw 将 `entries["image-generation"].env` 注入为进程环境变量，与 .env 行为一致。
- 模型由 `IMAGE_MODEL` 决定，支持别名解析；尺寸在未指定时：图生图用参考图尺寸，文生图用配置或默认。

## Model

| 用户说法 | 实际模型 |
|----------|----------|
| **banana pro** / **G3** | gemini-3-pro-image-preview |
| **banana 2** / **B2** | gemini-3.1-flash-image-preview |
| **即梦5.0** / **seedream** | doubao-seedream-5-0-260128 |

通过环境变量 `IMAGE_MODEL` 指定，例如：`IMAGE_MODEL=G3`、`IMAGE_MODEL=seedream`。也可直接写实际模型名。

## Examples

```bash
# 文生图（输出到 output/output.png）
python {baseDir}/script/run-imagegen.py --prompt "海边日落，写实风格"

# 文生图并指定 16:9，输出到 output/city.png
python {baseDir}/script/run-imagegen.py --prompt "城市天际线" --output output/city.png --size 16:9

# 图生图：参考图在 image/，默认使用参考图尺寸，输出到 output/
python {baseDir}/script/run-imagegen.py --prompt "改成水彩风格" --image image/photo.jpg

# 图生图并指定尺寸
python {baseDir}/script/run-imagegen.py --prompt "改成水彩风格" --image image/photo.jpg --output output/watercolor.png --size 16:9
```

更多配置项、尺寸规则与 OpenClaw 示例见 [reference.md](reference.md)。
