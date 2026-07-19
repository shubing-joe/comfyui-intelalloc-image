# 任务书：ComfyUI intelalloc 节点套件对齐 IntelAlloc 网页版能力面

> 交接对象：任意编码模型（建议 codex gpt-5.6 xhigh）。
> 本文件自包含，无需其他上下文。按"约束 → 事实 → 任务 → 验收"执行。

## 0. 背景与文件位置

- 环境：WSL2 Linux，ComfyUI 已部署在 `/root/ComfyUI`（venv 在 `/root/ComfyUI/venv`），服务 `http://127.0.0.1:8188`，启动命令：
  `cd /root/ComfyUI && ./venv/bin/python main.py --cpu --listen 127.0.0.1 --port 8188`
- 自定义节点包：`/root/ComfyUI/custom_nodes/intelalloc_image/`
  - `__init__.py` — `IntelallocImageGen` 生图/改图节点（主文件）
  - `llm.py` — `IntelallocLLM` 中转 LLM 节点
  - `kimi_k3.py` — `KimiK3PromptDesigner` K3 节点（OAuth 自动刷新）
  - `quota.py` — `IntelallocQuotaCheck` 额度查询节点
- 凭证：`~/.codex/intelalloc-image/config.json`（含 `api_key`、`endpoint`、`edits_endpoint`、`model`、`user_agent`），**运行时读取，禁止硬编码、禁止打印 key**

## 1. 目标

把节点界面与能力对齐 IntelAlloc 网页版（gpt-image-2）：

- 模式：生成 / 编辑 / 放大 / 去背景
- 输出尺寸：比例（智能、21:9、16:9、3:2、4:3、1:1、3:4、2:3、9:16）× 分辨率（1K、2K、4K、自定义）
- 保留现有：`background`(auto/transparent/opaque)、`n`、`quality`、多参考图（image[] ≤16）、SSE 流解析、额度自查

## 2. 已验证的 API 事实（2026-07-19 实测，勿再重复烧额度验证）

- 端点：`POST /v1/images/generations`（无图）、`POST /v1/images/edits`（multipart，`image[]` 字段，≤16 张）
- 请求体官方字段：`model, prompt, n, size, quality, output_format:"png", stream, partial_images:2, background`
- **无独立 upscale / background-removal 端点**（`/v1/images/upscale`、`background-removal`、`remove-background`、`remove_bg`、`edit/upscale` 均 404）
- **尺寸可靠性**：官方 8 尺寸可靠：`1024x1024, 1536x1024, 1024x1536, 2048x1152, 1152x2048, 2048x2048, 3840x2160, 2160x3840`。非官方尺寸 HTTP 200 但**静默回退到 ~1254x1254 方块**（实测 123x456、2304x1024 均如此）
- 原生输出观察值：1:1 → 1254x1254；一次 16:9 请求 → 1672x941。尺寸对非官方值是建议性的
- 去背景 = 请求体 `background:"transparent"`（gpt-image 官方参数，节点已支持）
- 放大 = edits 带源图 + 放大类提示词（无专用参数）
- 响应：stream:true → SSE（`:` 心跳行 + `event: image_generation.partial_image` ×2 + 最终图）；stream:false → JSON（`data[0].b64_json`）。节点两种都要能解析（现有代码已能）
- 认证：`Authorization: Bearer <api_key>` + **必须带 config.json 里的 user_agent**（Cloudflare 按 UA 过滤，Python 默认 UA 会 403/1010）
- 限额：429 `USAGE_LIMIT_EXCEEDED / DAILY_LIMIT_EXCEEDED` = 按 key 的当日限额，次日重置；`/v1/usage` 不受限可查额度。**验收测试出图调用最多 3 次**，质量一律 low
- K3（api.kimi.com）与中转站是两套独立服务，别混

## 3. 要做的修改

### 3.0 与官方 Partner Node（OpenAI GPT 图像 2）的控件对齐决策

官方节点控件：image_1、mask、提示词、模型、尺寸(auto)、自定义宽度、自定义高度、背景、质量、数量、种子。对齐决策：

- `auto` 尺寸：加入 ratio=智能 时映射为 `"auto"` 原样传给服务端（未验证，验证步骤里测一次；若服务端报错则回退 2048x1152 并在 DESCRIPTION 标注）
- 自定义宽度/高度：以 `custom_size`（`WxH` 单字段）等价承载，不做两个 INT 字段
- **种子 seed：不加**。中转站/gpt-image API 无 seed 参数，放假控件违反"控件必须真实可用"原则
- **mask：不加**。官方 skill 未文档化 edits 的 mask 字段；如需局部编辑走 prompt 描述。若接手模型想验证，可自行 multipart 加 `mask` 文件字段试一次（成本 1 张图），通过则加为可选输入
- `n>1`：官方 body 有 n 字段，照传

### 3.1 `IntelallocImageGen` 界面重构（保持向后兼容的类名与注册名）

widgets 改为（顺序即界面顺序）：
1. `prompt`（多行 STRING）
2. `ratio`（COMBO）：`智能 / 21:9 / 16:9 / 3:2 / 4:3 / 1:1 / 3:4 / 2:3 / 9:16 / 自定义`
3. `resolution`（COMBO）：`1K / 2K / 4K / 自定义`
4. `custom_size`（STRING，默认 `2048x1152`，仅 ratio=自定义 或 resolution=自定义 时生效，格式 `WxH`）
5. `quality`：`low/medium/high`（默认 medium）
6. `background`：`auto/transparent/opaque`（默认 auto）
7. `n`：INT 1-4（默认 1）
8. 可选输入 `image`（IMAGE batch，接入走 edits）
9. 新增加模式 `mode`（COMBO）：`生成/编辑(自动) / 放大 / 去背景`
   - `生成/编辑(自动)`：现状逻辑（有 image 输入 → edits）
   - `放大`：必须有 image 输入；走 edits，prompt 自动前缀 `Upscale this image to the selected resolution, preserve composition and details, no style change. `；尺寸取 resolution 对应值
   - `去背景`：等价于 background=transparent 强制覆盖（有 image 走 edits，无 image 走 generations）

### 3.2 ratio × resolution → 尺寸映射表（内置常量）

官方可靠值（直接用）：
- 16:9 → 2K `2048x1152`，4K `3840x2160`；9:16 → 2K `1152x2048`，4K `2160x3840`
- 1:1 → 1K `1024x1024`，2K `2048x2048`；3:2 → 1K `1536x1024`；2:3 → 1K `1024x1536`
- 智能 → `auto`

非官方值（服务器可能回退 1254x1254，节点要在 DESCRIPTION 和节点 docstring 标注此风险）：
- 16:9 1K `1536x864`；9:16 1K `864x1536`；3:2 2K `2048x1365`；4:3 1K `1024x768` / 2K `2048x1536`；3:4 1K `1152x1536` / 2K `1536x2048`；21:9 2K `2048x878` / 4K `3840x1646`；1:1 4K `4096x4096`；2:3 2K `1365x2048` / 4K `2731x4096`

### 3.3 其他

- 保持 SSE 解析（含 `:` 心跳行兼容）与 JSON 解析
- 429 日限额继续报中文人话
- `n>1` 时官方 body 的 `n` 字段照传；多张返回图取全部并 stack 成 batch 输出（当前只取第一张，需改成全部）
- 更新默认工作流 `/root/ComfyUI/user/default/workflows/Titan 默认工作流 _ K3提示词 + gpt-image-2.json` 的 widgets_values 以匹配新签名

## 4. 验收（全部通过才算完成）

1. `cd /root/ComfyUI && ./venv/bin/python -c "import sys; sys.path.insert(0,'custom_nodes'); import intelalloc_image; print(list(intelalloc_image.NODE_CLASS_MAPPINGS))"` 无报错
2. 重启 ComfyUI 后 `curl -s http://127.0.0.1:8188/object_info/IntelallocImageGen` 显示新 widgets
3. 出图验证（预算 ≤3 次，low 质量）：一次 16:9/2K 生成（验证官方尺寸路径 + 返回尺寸检查），一次带 input 图的去背景（验证 edits + transparent）。用 PIL 读回图片尺寸并打印
4. 额度耗尽时不得报 JSON 原文，必须报中文人话
5. `git diff`（节点目录）只含上述文件改动，无 key 泄漏（grep -r "sk-" 节点目录应为空）

## 5. 交付物

- 改后的节点代码 + 更新后的默认工作流
- 一段 ≤10 行的中文报告：改了什么、验收结果、遗留风险（非官方尺寸回退问题）
