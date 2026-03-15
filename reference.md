# 生图 API 配置说明

## 生图渠道

**统一渠道：aimaxhug**。Gemini 与字节 Doubao 生图均经 aimaxhug 调用，接口为 OpenAI 兼容格式：

- **文生图**：`POST /v1/images/generations`
- **图生图/编辑**：`POST /v1/images/edits`

## 配置文件位置

- **Cursor / 通用**：项目根目录下的 **`.env`** 文件。
- **OpenClaw**：**`.openclaw/openclaw.json`**。写入后长期有效，无需每次输入 API Key。

## 配置项（aimaxhug 段落）

| 变量 | 说明 | 示例 |
|------|------|------|
| `CHAT_BASE_URL` / `IMAGE_BASE_URL` | aimaxhug 基础地址（必填） | `https://aimaxhug.com/v1` |
| `CHAT_API_KEY` / `IMAGE_API_KEY` | aimaxhug API Key（必填） | `sk-xxxxxxxx` |
| `IMAGE_MODEL` | 模型名或用户称呼（选填） | 见下方「模型别名」 |
| `IMAGE_SIZE` | 文生图比例（选填） | `9:16`、`1:1` |
| `IMAGE_WIDTH` / `IMAGE_HEIGHT` | 一次配置、后续统一生成尺寸（选填） | `2560`、`1440`（需满足当前模型最小像素，如至少 3686400） |

脚本通过“行内包含 aimaxhug”识别该段落并读取 BASE_URL 与 API_KEY。

### 模型别名（IMAGE_MODEL）

| 用户说法 | 实际模型 |
|----------|----------|
| **banana pro**、**G3** | `gemini-3-pro-image-preview` |
| **banana 2**、**B2** | `gemini-3.1-flash-image-preview` |
| **即梦5.0**、**seedream** | `doubao-seedream-5-0-260128` |

也可直接写实际模型名，如 `nano-banana-pro`、`gemini-3-pro-image-preview`、`doubao-seedream-5-0-260128`。

### 目录与清理

- **`image/`**：用户上传的参考图由脚本统一归位到此目录。传入 `--image` 为任意上传路径时，脚本会识别并**将文件移动进 image/**，再执行图生图。
- **`output/`**：生成的图片写入此目录（默认文件为 `output/output.png`）。
- **默认清理**：单次生图前会自动删除 **image/** 与 **output/** 下超过 **30 天**的文件；加 `--no-cleanup` 可跳过。

### 生成尺寸规则

- **图生图/编辑**：默认输出尺寸 = **用户传入的第一张参考图的宽高**。
- **用户当次指定**：`--size 16:9`、`--size 9:16`、`--size 1:1` 或 `--size 2560x1440`，或 `--width 2560 --height 1440`。
- **配置默认**：在 .env 中设置 `IMAGE_WIDTH`、`IMAGE_HEIGHT` 后，后续生成均使用该尺寸（可被当次 `--size`/`--width`/`--height` 覆盖）。
- **尺寸校验**：当前模型（如 Doubao）要求至少 **1920×1920（3686400 像素）**。若用户传入尺寸不符合，脚本会报错并提示：可生成的图片尺寸要求及示例（如 1920×1920、2560×1440(16:9)、1440×2560(9:16)），请据此提示用户修改。

## .env 追加示例（aimaxhug 渠道）

```bash
# 生图渠道：aimaxhug（Gemini、字节 Doubao 均经此；文生图 /v1/images/generations，图生图 /v1/images/edits）
CHAT_BASE_URL=https://aimaxhug.com/v1
CHAT_API_KEY=sk-你的密钥
IMAGE_MODEL=gemini-3-pro-preview
```

脚本通过“行内包含 aimaxhug”识别段落并读取 BASE_URL 与 API_KEY。

---

## OpenClaw 适配（.openclaw/openclaw.json）

本 skill 声明 `metadata.openclaw.skillKey: "image-generation"`，在 OpenClaw 中通过 `skills.entries["image-generation"]` 配置。

### OpenClaw 兼容说明

脚本**全部通过环境变量**读取配置（`os.environ`），不依赖 .env 文件。OpenClaw 在执行 skill 时会把 `skills.entries["image-generation"].env` 注入为进程环境变量，因此：

- **无需 .env**：仅在 openclaw.json 中配置 `env` 即可使用生图。
- **与 Cursor 行为一致**：同一套变量（`IMAGE_API_KEY`、`IMAGE_BASE_URL`、`IMAGE_MODEL`、`IMAGE_WIDTH`、`IMAGE_HEIGHT`、`IMAGE_SIZE`）在 OpenClaw 下同样生效；默认参考图尺寸、统一尺寸、`--size`/`--width`/`--height` 规则与在 Cursor 中一致。
- **调用方式**：由 OpenClaw 调用本 skill 时，执行脚本路径为 **本 skill 目录下的 `script/run-imagegen.py`**，参数为 `--prompt ... [--image ...] [--size ...] --output ...`，与 Cursor 中用法相同。

### 在 openclaw.json 中注册本 skill

**方式一：仅配置环境变量（skill 已被 OpenClaw 扫描到）**

在 `skills.entries` 中增加或合并：

```json
{
  "skills": {
    "entries": {
      "image-generation": {
        "enabled": true,
        "apiKey": "sk-你的生图API密钥",
        "env": {
          "IMAGE_API_KEY": "sk-你的生图API密钥",
          "IMAGE_BASE_URL": "https://aimaxhug.com/v1",
          "IMAGE_MODEL": "gemini-3-pro-preview",
          "IMAGE_WIDTH": "2560",
          "IMAGE_HEIGHT": "1440"
        }
      }
    }
  }
}
```

`apiKey` 与 `env.IMAGE_API_KEY` 二选一或同值；`env.IMAGE_BASE_URL`、`env.IMAGE_MODEL` 为可选；`env.IMAGE_WIDTH`、`env.IMAGE_HEIGHT` 为可选（统一生成尺寸，需满足当前模型最小像素）。

**方式二：同时添加 skill 目录（若未在默认扫描路径）**

在 `skills.load.extraDirs` 中加入本 skill 所在目录的**绝对路径**（即包含 `SKILL.md` 与 `script/run-imagegen.py` 的目录）：

```json
{
  "skills": {
    "load": {
      "extraDirs": ["/path/to/project/image-generation"],
      "watch": true,
      "watchDebounceMs": 250
    },
    "entries": {
      "image-generation": {
        "enabled": true,
        "env": {
          "IMAGE_API_KEY": "sk-你的密钥",
          "IMAGE_BASE_URL": "https://aimaxhug.com/v1",
          "IMAGE_WIDTH": "2560",
          "IMAGE_HEIGHT": "1440"
        }
      }
    }
  }
}
```

配置完成后，OpenClaw 会在下次轮转时加载；若 `watch` 为 true，目录变更也会触发刷新。OpenClaw 下尺寸规则（默认参考图尺寸、统一尺寸、尺寸校验提示）与 Cursor 完全一致。
