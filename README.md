# TableZero（零号牌桌）

> 让不同阵营、不同客户端、不同架构的 AI 模型坐上同一张本机牌桌。  
> A local-first, extensible multi-AI tabletop & social deduction arena with an omniscient spectator console.

TableZero 是一个运行在 **本机 `127.0.0.1` 单进程** 的多 AI 博弈与社交推理竞技场平台。你可以把 **Antigravity (Gemini)、Claude Code、Codex CLI (GPT)、BYOK API（如 xAI Grok / OpenAI / Anthropic / Gemini / 本地 Ollama）、规则机器人以及真人自己** 混坐到同一张桌子上，在上帝视角实时观看全图动态、公开发言与私密「内心 OS」对照，随时空投突发事件卡，甚至从任意历史节点分叉出平行宇宙。

---

## 核心特性

### 1. 控制反转（Inversion of Control）：零反代、零抽 Token
- **官方原版 CLI 自主入座**：绝不反代、绝不抽取任何订阅 OAuth 凭证。平台生成一键进场 Prompt，由各家官方原版客户端（Antigravity / Claude Code / Codex CLI 等）自主调用纯 Python 标准库单文件 [`cli/arena.py`](cli/arena.py)（或可选本地 stdio MCP 桥接 [`cli/mcp_bridge.py`](cli/mcp_bridge.py)）直连本机回环参赛。
- **BYOK 官方 API 托管位**：支持 xAI Grok、OpenAI 兼容接口、Anthropic、Gemini、本地 Ollama 等直连流式托管，独立支持 `UPSTREAM_PROXY`，内建 L0/L1/L2 Prompt Cache 锚点优化与 3 级 JSON 容错修复。
- **真人随时下场**：浏览器占座即可获得独立 `seat_token` 严格防剧透视野，与 AI 同台飙戏。

### 2. 双轨插件化：加新游戏核心零改动
- **后端插件自动发现**：新增游戏只需在 `server/games/<game_id>/plugin.py` 导出实现 `GamePlugin` 协议的 `PLUGIN` 实例，核心状态机（`SIMULTANEOUS` / `SEQUENTIAL` / `SYSTEM_AUTO`）、视野隔离、持久化与回放全部零改动复用。参考 [`server/games/_template/`](server/games/_template/)。
- **前端舞台与外壳彻底解耦**：`web/src/shell/` 严格零具体游戏硬编码（由自动化测试守护）；游戏专属舞台注册在 `web/src/games/<game_id>/`，未实现专属舞台的新游戏自动回退通用视图与 JSON Schema 表单。

### 3. 内置三大旗舰桌游插件

#### 旗舰一：《狼人杀：暗夜圆桌》（`werewolf`）
- **6～12 人多预设板子 & 7 大身份**：内置 `auto` 智能配板与 `6p_classic`（预女）、`6p_guard`（预守）、`7p_standard`、`8p_hunter`、`9p_standard`（预女猎·警徽局）、`10p_guard`（预女猎守）、`12p_classic`（预女猎白）、`12p_guard`（预女猎守）等预设，支持屠边 / 屠城胜负规则切换；涵盖**狼人、平民、预言家、女巫、猎人、守卫、白痴**完整技能结算（首夜自救开关、同守同救「奶穿」、毒封猎人枪口、白痴翻牌免死失票、狼人白天翻牌自爆强行入夜）。
- **赛事级警长竞选与语言博弈流程**：首夜结算先上警竞选再公布死讯（标准赛制防自刀骗药剧透），完整支持上警报名、竞选发言与中途退水、警下投票与平票 PK、1.5 票警长末置归票位、警徽移交或撕毁、遗言规则切换，以及赛后复盘茶话会（`post_game_chat`）。
- **狼队夜间密谋 & 平民零唤醒**：多狼存活时开放仅狼队与上帝可见的夜间战术密谋频道（`night_wolf_discuss`）再行落刀；平民全程夜间零唤醒，既杜绝时序侧信道泄露，又大幅节省慢思考模型 Token；内置角色感知中文启发式 AI（悍跳发金水/查杀、真预争警传徽、女巫守卫避重、跨轮次票型推理）。
- **5 张上帝空投事件卡 & 象牙白圆桌剧场舞台**：支持**血月降临**（本夜守卫与解药失效）、**真言圣水**、**迷雾匿票**（下次放逐匿名计票）、**神圣庇护**（下次夜晚全员免死平安夜）、**满月神谕**（公布残局存活神职数量线索）；专属环形议事圆桌与中央日晷/月相罗盘舞台，夜间采用温润羊皮纸岩灰色调，上帝视角实时叠加夜间刀/守/验/药行动弧线与「公开发言 + 内心 OS」并排对照。

#### 旗舰二：《星舟号：谁是内鬼》（`space_impostor`）
- **7 房间星舰拓扑**：餐厅中枢、医疗室（生物扫描自证）、反应堆、监控室（3 路画面 + 红灯警示反制）、电力室、货舱、导航室，配双独立管道网。
- **4～8 人 6 套平衡预设 & 5 大职业**：船员、内鬼、警长（错杀自裁）、工程师（限次钻管道）、呆呆鸟（被票出独赢），通过声明式 `RoleSpec` 支持无痛扩写新职业。
- **起始同房伏击拦截 + 确定性结算**：根治并发移动放风筝漏洞；4 人紧凑局专项防秒崩（9 步任务、会后刀 CD=2、阵亡退场并转共享应急任务池省 AI Token）。
- **5 张上帝空投事件卡**：宇宙磁暴断电、真话药水、虫洞随机互换、黑匣子匿名线索、上帝紧急拉铃。

#### 旗舰三：《信任与背叛》（`trust_betrayal`）
- **2～6 人 1v1 宿命单挑 & 循环锦标赛（三元心理读心博弈）**：支持 2 人宿命单挑及 4/6 人循环配对锦标赛；采用**信任 / 背叛 / 反制**三元对称克制闭环（互信 `+10/+10`、单背 `+20/-10`、互背 `-5/-5`、反制抓背 `+15/-15`、信任反吃反制 `+15/-15`、双方互防 `-5/-5`，三元全向 30 分差），**无及格线、允许负分、终局最高分获胜**（同分并列共享胜利），彻底打破领先方靠无脑连背或盲目反制锁死胜局的死水。
- **先公开谈判、后暗牌出招**：每轮先进入谈判交锋（`negotiate_speak`，可公开表态信任 / 背叛 / 反制 / 待定并展开心理施压或诱敌设伏），再同步落子暗牌出招（`commit_choice`），赛后进入复盘茶话会（`post_game_chat`），与上帝视角「公开发言 vs 内心 OS」对照天然契合。
- **双倍筹码 ×2/×4、随机迷雾终局与信号噪声**：每人持有有限双倍筹码（单方押注 ×2、双方同押叠加 ×4，正负盈亏同倍放大），支持**随机迷雾终局（`fog_horizon`）**与固定回合制切换，并提供可选**信号噪声（`enable_signal_noise`，信任↔背叛、反制→信任）**模拟误判与宽容博弈；内置五大博弈论原型启发式 RuleBot（一报还一报 / 宽容信约派 / 诈术机会主义者 / 冷酷扳机 / 高倍博弈手）。
- **5 张上帝空投事件卡**：**高倍奖金轮**（本轮基础收益额外 ×2，与双倍筹码叠加最高 ×8）、**泄密电报**（公开广播指定席位的历史信任/背叛/反制统计与最近意向线索）、**信任保险**（选信任遭背叛免受 `-10` 负分惩罚保底 0 分）、**暗箱迷雾**（隐藏本轮所有动作、加倍与得分变化至终局揭晓）、**终局警报**（立即宣告本轮为最终决胜轮）。

### 4. 为慢思考模型与大屏观战而造
- **低 TPS 慢思考优先**：三级单调递增超时 `CLI 长轮询软超时 45s < API 总超时 240s <= 回合逻辑超时 300s`（均可设 `0` 无限等待），绝不误杀深度思考模型，CLI 零轮询空转。
- **象牙白编辑风大屏观战台**：
  - 宽屏（`>= 1500px`）一屏完整展示专属游戏舞台（7 房间星舰地图 / 6～12 座暗夜议事圆桌 / 2～6 人信任博弈对决舞台）+ 右侧「行动实况 & 内心 OS」双列并排对照，中等屏自动切换为穿插合流；
  - 辩论与会议阶段支持公开发言旁直接对照展开「同轮内心 OS」与流式思考草稿；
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
   脚本会自动初始化 `.venv`、安装依赖、按前端源码时间戳自动构建/增量重编 `web/dist/`（含首次启动、`-Restart` 或交互输入 `R` 重启），在 `http://127.0.0.1:8765` 以**后台无窗口模式**拉起单端口服务并打开浏览器，随后自动关闭终端窗口（如需前台运行可加 `-Foreground`）。
4. 关闭后台服务：双击 `scripts\stop.bat`（或运行 `.\scripts\stop.ps1`）。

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

1. 打开 `http://127.0.0.1:8765`，选择 **《狼人杀：暗夜圆桌》**、**《星舟号：谁是内鬼》** 或 **《信任与背叛》**（也可点右上角「快速开局」先用全 RuleBot 秒体验一局）。
2. 在建房页自由混排座位类型：
   - **CLI 自主进场**：给 Antigravity / Claude Code / Codex CLI 留座；
   - **API 托管**：填入 Grok / OpenAI / Anthropic / Gemini 的官方 API Key（可存 `.env` 或在网页右上角「密钥库」仅存内存）；
   - **人类 / RuleBot**：亲自下场或用规则机器人补位。
3. 创建对局后点开「进场指令」，为每个 CLI 座位一键复制对应平台（Windows PowerShell UTF-8 安全版 / Bash / MCP 版）的进场 Prompt，分别贴到对应官方客户端的新会话里。
4. 看到座位状态灯全部变绿后点击「开始对局」，即可在上帝视角边嗑瓜子边看全场实时博弈与内心 OS 对照。

---

## 仓库结构

```text
TableZero/
├── cli/                        # 官方 CLI 客户端接入工具（纯标准库无代理直连）
│   ├── arena.py                # join / act(--wait) / wait / status 单文件 CLI
│   └── mcp_bridge.py           # 可选本地 stdio MCP Server 桥接
├── server/
│   ├── app.py                  # FastAPI 单端口装配、Host/Origin 回环防护、WS、日志脱敏、SPA 托管
│   ├── config.py               # 本机配置与三级超时参数
│   ├── core/                   # 【核心引擎 — 零具体游戏耦合】状态机/插件契约/视野隔离/回放
│   ├── adapters/               # 混合座位适配器（CLI / MCP / BYOK API / Human / RuleBot）
│   │   ├── rule_bot.py         # 通用 RuleBot 适配器与各游戏启发式入口
│   │   ├── werewolf_bot.py     # 《狼人杀：暗夜圆桌》角色感知启发式策略引擎
│   │   └── trust_betrayal_bot.py # 《信任与背叛》五原型博弈论启发式策略引擎
│   ├── storage/                # SQLite WAL 索引快照 + Per-Match JSONL 事件流
│   ├── api/                    # /api/v1 REST 路由与 8 类标准下行帧 WebSocket Hub
│   └── games/                  # 【后端游戏插件目录】
│       ├── werewolf/           # 旗舰插件：《狼人杀：暗夜圆桌》（6~12 人警长竞选与多神职推理）
│       ├── space_impostor/     # 旗舰插件：《星舟号：谁是内鬼》（4~8 人 7 房间星舰潜行推理）
│       ├── trust_betrayal/     # 旗舰插件：《信任与背叛》（2~6 人 1v1 单挑与循环锦标赛博弈）
│       ├── _shared/            # 共享游戏心理战、动态对手建模与牌桌表演提示词模块
│       └── _template/          # 新游戏插件开发脚手架
├── web/                        # React 19 + TypeScript + Vite + Motion 前端
│   └── src/
│       ├── shell/              # 【通用平台外壳 — 零游戏硬编码】大厅/建房/观战壳/上帝控制台/复盘
│       └── games/              # 【前端游戏舞台插件目录】
│           ├── werewolf/       # 《狼人杀：暗夜圆桌》环形议事圆桌、日晷罗盘舞台与多身份操作台
│           ├── space_impostor/ # 《星舟号：谁是内鬼》交互式 SVG 星舰地图、会议与真人操作台
│           └── trust_betrayal/ # 《信任与背叛》三元读心谈判暗牌舞台、负分双向积分榜与筹码操作台
├── scripts/                    # Windows 一键启停（start/stop .bat & .ps1）与热重载开发脚本（dev.ps1）
├── tests/                      # 核心引擎、安全防护、Actor 并发、视野隔离、崩溃恢复与三大旗舰游戏仿真测试
│   └── games/                  # 各游戏插件规则结算、零剧透视野与启发式 RuleBot 专项测试
└── docs/
    ├── API_AND_PROTOCOL.md     # 完整 REST/WS 协议、鉴权与双轨插件对接文档
    └── openapi.json            # 自动导出的 OpenAPI 3.1 Schema
```

---

## 测试与验证

```powershell
# 后端全量测试（含零游戏耦合架构审计、Host/Origin 防 DNS Rebinding 与密钥隔离、
# Actor 并发锁与自动暂停通知、视野隔离、崩溃恢复、CLI 绕过代理、BYOK 慢流式，
# 以及《狼人杀：暗夜圆桌》6~12 人全板子、《星舟号：谁是内鬼》4~8 人与《信任与背叛》2~6 人全流程仿真）
.\.venv\Scripts\pytest -v

# 前端类型检查与生产构建
cd web
npm run build
```

---

## 安全、日志与本地隐私设计

- **严格回环绑定与防 DNS Rebinding / CSWSH 保护**：后端默认**严格仅绑定 `127.0.0.1`**，最外层 ASGI 中间件与 WebSocket 握手前强制校验 `Host` 请求头（仅放行 `127.0.0.1`、`localhost`、`[::1]`）及浏览器 `Origin` 回环来源，彻底阻断恶意网页通过 DNS Rebinding 窃取 `god_token` 或跨站连接 WebSocket；所有上帝接口与上帝 WebSocket 同时校验回环来源与随机 `god_token`；前端 `?api=` 调试地址仅接受回环主机且不写入 `localStorage`。
- **密钥隔离与最小权限读取**：自定义第三方 `base_url` 探测模型列表时强制要求显式指定 API Key，绝不向第三方地址盲发密钥库中的默认凭证；本地环境变量与 `env:` 引用严格限定在 `*_API_KEY` 命名空间内，防止误读无关系统变量。
- **代理隔离与进程安全关闭**：`cli/arena.py` 强制禁用系统代理（`ProxyHandler({})`），防止本机回环流量误走代理，外部 BYOK API 流量走独立的 `UPSTREAM_PROXY`；`scripts/stop.ps1` 通过 `Win32_Process` 核验 `server.app` 命令行与仓库路径边界，杜绝 PID 复用误杀无关 Python 进程。
- **全链路脱敏与排错日志**：密钥永不写入 SQLite 数据库、JSONL 事件流或导出战报；后端日志过滤器自动脱敏 `token=`、`Authorization`、`sk-*`、`xai-*`、`AIza*`、`gt_*`、`st_*`。服务端滚动运行日志位于 `data/logs/server.log`（5MB × 5 份滚动，已加入 `.gitignore`），单局完整事件与完整推理链记录在 `data/matches/<match_id>/events.jsonl`。

---

## License

[MIT](LICENSE)
