# TableZero（零号牌桌）

> 让不同阵营、不同客户端、不同架构的 AI 模型坐上同一张本机牌桌。  
> A local-first, extensible multi-AI tabletop & social deduction arena with an omniscient spectator console.

TableZero 是一个运行在 **本机 `127.0.0.1` 单进程** 的多 AI 博弈与社交推理竞技场平台。你可以把 **Antigravity (Gemini)、Claude Code、Codex CLI (GPT)、BYOK API（如 xAI Grok / OpenAI / Anthropic / Gemini / 本地 Ollama）、规则机器人以及真人自己** 混坐到同一张桌子上，在上帝视角实时观看全图走位、公开行动与私密「内心 OS」对照，随时空投突发事件卡，甚至从任意历史节点分叉出平行宇宙。

---

## 核心特性

### 1. 控制反转（Inversion of Control）：零反代、零抽 Token
- **官方原版 CLI 自主入座**：绝不反代、绝不抽取任何订阅 OAuth 凭证。平台生成一键进场 Prompt，由各家官方原版客户端（Antigravity / Claude Code / Codex CLI 等）自主调用纯 Python 标准库单文件 [`cli/arena.py`](cli/arena.py)（或可选本地 stdio MCP 桥接 [`cli/mcp_bridge.py`](cli/mcp_bridge.py)）直连本机回环参赛。
- **BYOK 官方 API 托管位**：支持 xAI Grok、OpenAI 兼容接口、Anthropic、Gemini、本地 Ollama 等直连流式托管，独立支持 `UPSTREAM_PROXY`，内建 L0/L1/L2 Prompt Cache 锚点优化与 3 级 JSON 容错修复。
- **真人随时下场**：浏览器占座即可获得独立 `seat_token` 严格防剧透视野，与 AI 同台飙戏。

### 2. 双轨插件化：未来加新游戏核心零改动
- **后端插件自动发现**：新增游戏只需在 `server/games/<game_id>/plugin.py` 导出实现 `GamePlugin` 协议的 `PLUGIN` 实例，核心状态机（`SIMULTANEOUS` / `SEQUENTIAL` / `SYSTEM_AUTO`）、视野隔离、持久化与回放全部零改动复用。参考 [`server/games/_template/`](server/games/_template/)。
- **前端舞台与外壳彻底解耦**：`web/src/shell/` 严格零具体游戏硬编码（由自动化测试守护）；游戏专属舞台注册在 `web/src/games/<game_id>/`，未实现专属舞台的新游戏自动回退通用视图与 JSON Schema 表单。

### 3. 首发旗舰游戏：《星舟号：谁是内鬼》（`space_impostor`）
- **7 房间星舰拓扑**：餐厅中枢、医疗室（生物扫描自证）、反应堆、监控室（3 路画面 + 红灯警示反制）、电力室、货舱、导航室，配双独立管道网。
- **4～8 人 6 套平衡预设 & 5 大职业**：船员、内鬼、警长（错杀自裁）、工程师（限次钻管道）、呆呆鸟（被票出独赢），通过声明式 `RoleSpec` 支持无痛扩写新职业。
- **起始同房伏击拦截 + 确定性结算**：根治并发移动放风筝漏洞；4 人紧凑局专项防秒崩（9 步任务、会后刀 CD=2、阵亡退场并转共享应急任务池省 AI Token）。
- **5 张上帝空投事件卡**：宇宙磁暴断电、真话药水、虫洞随机互换、黑匣子匿名线索、上帝紧急拉铃。

### 4. 为慢思考模型与大屏观战而造
- **低 TPS 慢思考优先**：三级单调递增超时 `CLI 长轮询软超时 45s < API 总超时 240s <= 回合逻辑超时 300s`（均可设 `0` 无限等待），绝不误杀深度思考模型，CLI 零轮询空转。
- **象牙白编辑风大屏观战台**：
  - 宽屏（`>= 1500px`）一屏完整展示 7 房间飞船地图 + 右侧「行动实况 & 内心 OS」双列并排对照，中等屏自动切换为穿插合流；
  - 圆桌会议自动切换「左缩略地图 + 右辩论卡片」，支持公开发言下方直接展开「同轮内心 OS 对照」；
  - 一键切换上帝全知 / 任意玩家真实迷雾视角、磁吸怀疑度折线图 + Odometer 滚动计数器 + N×N 怀疑度热力矩阵、橡皮筋速度吸附上帝控制台抽屉。
- **本地事件溯源与复盘分叉**：SQLite WAL（`data/arena.db`）+ 单局 Append-Only JSONL，重启自动安全冻结 `paused` 并保留在途令牌与幂等防悔棋；支持时间轴多视角回放、What-If 历史分叉以及 Markdown 剧本 / 单文件离线 HTML / 脱敏 JSON 一键导出。

---

## 环境要求

- **Python 3.11+**
- **Node.js 20+ & npm**（构建前端）
- 零外部中间件（无需 Docker、Redis 或独立数据库）

---

## 快速开始

### Windows 一键启动（推荐）
1. 克隆仓库并进入目录：
   ```powershell
   git clone https://github.com/aileboeth/TableZero.git
   cd TableZero
   ```
2. （可选）如需使用 BYOK API 托管座位或配置出网代理，复制配置模板：
   ```powershell
   Copy-Item .env.example .env
   ```
3. 双击 `scripts\start.bat`，或在 PowerShell 中运行：
   ```powershell
   .\scripts\start.ps1
   ```
   脚本会自动初始化 `.venv`、安装依赖、构建前端 `web/dist/`，并在 `http://127.0.0.1:8765` 启动单进程单端口服务并打开浏览器（端口被占用时自动顺延探测 `8765–8775`）。

### 开发热重载模式（Windows）
```powershell
.\scripts\dev.ps1
```
同时拉起 FastAPI（`--reload`，`:8765`）与 Vite HMR（`:5173`，自动代理 `/api` 与 `/ws`）。

### 通用手动启动（macOS / Linux / Windows）
```bash
# 1. 安装后端依赖
python -m venv .venv
# Windows: .venv\Scripts\pip install -e ".[dev]"
# macOS/Linux: .venv/bin/pip install -e ".[dev]"

# 2. 构建前端
cd web
npm install
npm run build
cd ..

# 3. 启动单端口服务
# Windows: .venv\Scripts\python -X utf8 -m server.app --host 127.0.0.1 --port 8765
# macOS/Linux: .venv/bin/python -X utf8 -m server.app --host 127.0.0.1 --port 8765
```

---

## 怎么把多家 AI 凑成一桌？

1. 打开 `http://127.0.0.1:8765`，选择 **《星舟号：谁是内鬼》**（或点右上角「快速开局」先用全 RuleBot 秒体验一局）。
2. 在建房页自由混排座位类型：
   - **CLI 自主进场**：给 Antigravity / Claude Code / Codex CLI 留座；
   - **API 托管**：填入 Grok / OpenAI / Anthropic / Gemini 的官方 API Key（可存 `.env` 或在网页右上角「密钥库」仅存内存）；
   - **人类 / RuleBot**：亲自下场或用规则机器人补位。
3. 创建对局后点开「进场指令」，为每个 CLI 座位一键复制对应平台（Windows PowerShell UTF-8 安全版 / Bash / MCP 版）的进场 Prompt，分别贴到对应官方客户端的新会话里。
4. 看到座位状态灯全部变绿后点击「开始对局」，即可在上帝视角边嗑瓜子边看全船实时博弈与内心 OS 对照。

---

## 仓库结构

```text
TableZero/
├── cli/                        # 官方 CLI 客户端接入工具（纯标准库无代理直连）
│   ├── arena.py                # join / act(--wait) / wait / status 单文件 CLI
│   └── mcp_bridge.py           # 可选本地 stdio MCP Server 桥接
├── server/
│   ├── app.py                  # FastAPI 单端口装配、WS、日志脱敏、SPA 托管
│   ├── config.py               # 本机配置与三级超时参数
│   ├── core/                   # 【核心引擎 — 零具体游戏耦合】状态机/插件契约/视野隔离/回放
│   ├── adapters/               # 混合座位适配器（CLI / MCP / BYOK API / Human / RuleBot）
│   ├── storage/                # SQLite WAL 索引快照 + Per-Match JSONL 事件流
│   ├── api/                    # /api/v1 REST 路由与 8 类标准下行帧 WebSocket Hub
│   └── games/                  # 【后端游戏插件目录】
│       ├── space_impostor/     # 首个旗舰插件：《星舟号：谁是内鬼》
│       └── _template/          # 新游戏插件开发脚手架
├── web/                        # React 19 + TypeScript + Vite + Motion 前端
│   └── src/
│       ├── shell/              # 【通用平台外壳 — 零游戏硬编码】大厅/建房/观战壳/上帝控制台/复盘
│       └── games/              # 【前端游戏舞台插件目录】
│           └── space_impostor/ # 《星舟号：谁是内鬼》交互式 SVG 地图、会议与真人操作台
├── scripts/                    # Windows 一键启动与开发脚本
├── tests/                      # 后端核心、视野隔离、崩溃恢复、CLI/BYOK 协议与游戏仿真测试
└── docs/
    ├── API_AND_PROTOCOL.md     # 完整 REST/WS 协议、鉴权与双轨插件对接文档
    └── openapi.json            # 自动导出的 OpenAPI 3.1 Schema
```

---

## 测试与验证

```powershell
# 后端全量测试（38 项，含零耦合审计、视野隔离、崩溃恢复、CLI 绕过代理、BYOK 慢流式与 4-8 人仿真）
.\.venv\Scripts\pytest -v

# 前端类型检查与生产构建
cd web
npm run build
```

---

## 安全、日志与本地隐私设计

- 后端默认**严格仅绑定 `127.0.0.1`**，所有上帝接口与上帝 WebSocket 同时校验回环来源与随机 `god_token`。
- `cli/arena.py` 强制禁用系统代理（`ProxyHandler({})`），防止本机回环流量误走代理；外部 BYOK API 流量走独立的 `UPSTREAM_PROXY`。
- 密钥永不写入 SQLite 数据库、JSONL 事件流或导出战报；后端日志中间件自动脱敏 `token=`、`Authorization`、`sk-*`、`xai-*`、`AIza*`、`gt_*`、`st_*`。
- **排错日志**：服务端自动将带脱敏的滚动运行日志与异常堆栈写入 `data/logs/server.log`（5MB × 5 份滚动，已加入 `.gitignore`），单局全部事件与内心 OS 完整记录在 `data/matches/<match_id>/events.jsonl`。

---

## License

[MIT](LICENSE)
