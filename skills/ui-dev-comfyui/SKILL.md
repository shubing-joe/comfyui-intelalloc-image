---
name: ui-dev-comfyui
description: Use when iterating on UI/visual design with image-generation prototypes — turning briefs into multiple style-direction images via the intelalloc relay (gpt-image-2) in ComfyUI, previewing/comparing directions, injecting chosen assets into MagicPath canvases, and driving the repo implementation. Covers the local node pack (Intelalloc Image / LLM / K3 / QuotaCheck), the default workflows, size/quota gotchas, and the "transfer local code layout into MagicPath pixel-perfect" methodology.
---

# UI Dev × ComfyUI Pipeline

一套"生图做 UI 设计原型"的完整工作流：brief → LLM 设计提示词 → 多风格变体出图 → 评审预览 → 注入 MagicPath → 仓库实施。本 skill 是操作手册；节点代码在 ComfyUI 的 `custom_nodes/intelalloc_image/`。

## 0. 环境前提

- ComfyUI：`/root/ComfyUI`，启动 `cd /root/ComfyUI && setsid nohup ./venv/bin/python main.py --cpu --listen 127.0.0.1 --port 8188 &`，浏览器 `http://127.0.0.1:8188`
- 节点包（分类 `api/intelalloc`）：
  - `Intelalloc Image (gpt-image-2)` — 生图/编辑/放大/去背景，ratio×resolution 控制
  - `Intelalloc LLM (relay)` — gpt-5.6-luna/sol 等，提示词设计
  - `Kimi K3 Prompt Designer` — K3 提示词设计（OAuth 自动刷新，长效）
  - `Intelalloc Quota Check` — 额度自查（限额时也能用）
- 凭证：`~/.codex/intelalloc-image/config.json`（图像/LLM）、`~/.kimi-code/credentials/kimi-code.json`（K3），全部运行时读取，禁止硬编码、禁止打印

## 1. 标准工作流：多风格方向探索（风格发散）

画布：`Kimi K3 Prompt Designer`（或 Intelalloc LLM）→ `Intelalloc Image` → `PreviewImage` + `SaveImage`

每个方向跑一次，只改 style/brief：

| 方向 | style 参数 | 适用 |
|---|---|---|
| minimalist-monochrome | `minimalist-monochrome` | 黑白编辑风营销页/品牌 |
| dark-terminal-cockpit | `dark-terminal-cockpit` | 深色驾驶舱产品 UI |
| editorial-paper | `editorial-paper` | 暖纸编辑风 |

- 出图一律先 `quality=low` 探方向，定了方向再上 medium/high（省额度）
- 比例：营销 hero 用 16:9/2K；方形资产 1:1/1K；竖版 9:16/2K
- 变体评审：agent 直接读 `/root/ComfyUI/output/*.png` 做视觉评审，用户浏览器里 Preview 即可

## 2. 必须知道的坑（全部实测）

1. **尺寸是建议性的**：服务端可能不按请求尺寸出图（甚至官方 2048x1152 也回退过 1254x1254）。**以节点 `info` 输出的 actual 为准**；重要用途出图后必须读回尺寸检查
2. **非官方尺寸静默回退**：只信官方 8 尺寸（1024x1024 / 1536x1024 / 1024x1536 / 2048x1152 / 1152x2048 / 2048x2048 / 3840x2160 / 2160x3840）；其余映射是建议
3. **真透明不支持**：`background=transparent` 会 400。去背景模式是白底替代方案（prompt 驱动）
4. **429 按 key 日限额**：撞线后次日重置；批量出图前跑 Quota Check；`USAGE_LIMIT_EXCEEDED` 不重试
5. **UA 过滤**：请求必须带 config.json 的 user_agent（Cloudflare 1010）
6. **放大模式**：必须接 image 输入；本质是 edits + upscale 提示词，不是真超分
7. **K3 token**：15 分钟短效但节点已自动刷新（auth.kimi.com/api/oauth/token），无需干预

## 3. 资产注入 MagicPath

出图定稿后喂进 MagicPath 项目（默认项目 ID `429139318100078592`）：

```bash
npx -y magicpath-ai image add 429139318100078592 /root/ComfyUI/output/<file>.png -o json
# 或中继方生图（不耗 intelalloc 额度）：
npx -y magicpath-ai image generate --prompt "..." --out /tmp/x.png -o json
```

- 画布组件里用图：`code start` 后把图放进 `<workdir>/assets/`，TSX/CSS 引用，submit 时自动换成稳定 CDN URL
- 规则：终端产品 UI 原型用代码做（MagicPath canvas），位图资产（hero 背景/纹理/插画/品牌板）用本 pipeline 出；不要反过来

## 4. 本地代码 → MagicPath 像素级转移（transfer 方法论）

把本地仓库 UI 搬进 MagicPath 做设计迭代基底：

1. 读本地设计根基：全局 CSS/设计 token、字体、共享组件、布局父级（决定保真度）
2. `npx -y magicpath-ai code start --project <id> --dir <workdir> --name "..." --width 1440 --height 900 -o json`
3. 在 `src/components/generated/` 里**忠实重建**目标界面（React + Tailwind v4），交互全部接 state，样例数据打 SAMPLE 标
4. `code submit --wait`；失败读诊断只改允许文件
5. 对照本地运行效果验收（字体是常见丢失点——CJK 记得 Noto Sans SC + PingFang/雅黑兜底）

## 5. 与仓库实施的衔接

- 设计方向在 MagicPath 评审通过后，按 `redesign-existing-projects` skill 纪律实施：审计 → tokens → primitives → 外壳 → 模块样板 → 铺开
- 后端/数据契约/逻辑/测试一律不碰
- 验证：`tsc --noEmit` + 全量测试 + 前后截图对比

## 6. 快速命令卡

```bash
# 服务状态
curl -s http://127.0.0.1:8188/system_stats
# 节点签名
curl -s http://127.0.0.1:8188/object_info/IntelallocImageGen
# 额度
cd /root/ComfyUI && ./venv/bin/python -c "import sys; sys.path.insert(0,'custom_nodes'); from intelalloc_image.quota import IntelallocQuotaCheck as Q; print(Q().run()[0])"
# 出图（API 方式，不经画布）
curl -s -X POST http://127.0.0.1:8188/prompt -H "Content-Type: application/json" -d '{"prompt":{"1":{"class_type":"IntelallocImageGen","inputs":{"prompt":"...","ratio":"16:9","resolution":"2K","custom_size":"2048x1152","quality":"low","background":"auto","n":1,"mode":"生成/编辑(自动)"}},"2":{"class_type":"SaveImage","inputs":{"filename_prefix":"x","images":["1",0]}}}}'
```
