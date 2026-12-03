# TableZero 前后端协议与插件对接文档（API & Protocol Reference）

> 本文档说明 TableZero 后端服务、鉴权体系、全量 REST 接口、WebSocket 8 类标准帧、前后端双轨插件化红线，以及首个游戏插件 `space_impostor`（《星舟号：谁是内鬼》）的数据契约。完整接口 Schema 请同步查阅同目录的 [`openapi.json`](openapi.json)。

---

## 1. 服务启动与前后端协同

### 独立运行后端（开发模式）
```bash
# Windows
.venv\Scripts\python.exe -X utf8 -m server.app --host 127.0.0.1 --port 8765 --reload

# macOS / Linux
.venv/bin/python -X utf8 -m server.app --host 127.0.0.1 --port 8765 --reload
```
- 默认监听 `http://127.0.0.1:8765`（端口占用时自动探测 `8765–8775`）。
- **本地 CORS**：允许任意 `http://localhost:*` 与 `http://127.0.0.1:*` 跨域请求和连 WebSocket（生产模式由后端单端口同源托管）。
- **Swagger 实时文档**：`http://127.0.0.1:8765/docs`。
- **单端口托管机制**：将前端生产产物构建至 `web/dist/`（或通过环境变量 `TABLEZERO_WEB_DIST` 指定目录），`server/app.py` 自动托管静态资源与 SPA 路由，并在 `127.0.0.1` 回环请求 `index.html` 时向 `</head>` 前注入：
  ```html
  <script>window.__TABLEZERO_GOD_TOKEN__ = "gt_...";</script>
  ```

---

## 2. 鉴权体系

1. **上帝令牌（`god_token`，格式 `gt_...`）**：
   - 单端口模式优先读 `window.__TABLEZERO_GOD_TOKEN__`；独立开发端口可调用回环限定接口 `GET /api/v1/bootstrap` 获取：
     ```json
     {
       "ok": true,
       "god_token": "gt_...",
       "base_url": "http://127.0.0.1:8765",
       "cli_path": "<repo>/cli/arena.py",
       "mcp_path": "<repo>/cli/mcp_bridge.py",
       "version": "0.1.0"
     }
     ```
   - 上帝接口通过请求头 `X-God-Token: <god_token>` 鉴权，且来源必须为本地回环地址。
2. **座位令牌（`seat_token`，格式 `st_...`）**：
   - `POST /api/v1/matches` 建房响应返回每座明文 `seat_tokens` 与各平台进场 `prompts`（`powershell` / `bash` / `mcp`）。
   - CLI 与真人下场座位均携带 `X-Seat-Token: <seat_token>` 访问 `/api/v1/matches/{match_id}/seats/{seat_id}/*` 及 `role=seat` WebSocket，严格视野隔离。
   - 如需重新获取或作废旧令牌，调用 `POST /api/v1/matches/{match_id}/god/seats/{seat_id}/rotate-token`。

---

## 3. REST API 速查

### 大厅与建房（`server/api/routes_lobby.py`）
| 方法 & 路径 | 鉴权 | 说明 |
| :--- | :---: | :--- |
| `GET /health` | 无 | 健康检查与已注册 `games` 列表 |
| `GET /api/v1/bootstrap` | 仅 `127.0.0.1` | 获取 `god_token` 与本机 CLI/MCP 路径 |
| `GET /api/v1/games` | 无 | 列出全部已注册游戏插件 `GameManifest[]` |
| `GET /api/v1/games/{game_id}` | 无 | 获取指定游戏 `GameManifest` |
| `GET /api/v1/matches` | `god` | 列出历史/活跃对局（可选 `?status=&game_id=&limit=`） |
| `POST /api/v1/matches` | `god` | 建房，返回 `{match, seat_tokens, prompts}`；`adapter_config.inline_api_key` 自动转入内存 KeyVault |
| `GET /api/v1/matches/{match_id}` | `god` / `seat` | 获取对局摘要 |
| `POST /api/v1/matches/{match_id}/start` | `god` | 从 `lobby` 开局 |
| `GET /api/v1/matches/{match_id}/prompts` | `god` | 获取各座位 CLI/MCP 进场 Prompt 模板 |

### 上帝控制台与 BYOK 密钥库（`server/api/routes_god.py`）
| 方法 & 路径 | 说明 |
| :--- | :--- |
| `GET/POST/DELETE /api/v1/god/keys` | 管理内存/可选 `.env.local` 的 BYOK API Key（绝不回显明文） |
| `POST /api/v1/matches/{match_id}/god/pause` / `resume` / `abort` | 暂停 / 恢复 / 中止对局 |
| `POST /api/v1/matches/{match_id}/god/timeout` | 局中调整逻辑超时秒数（`0` = 无限等待） |
| `GET /api/v1/matches/{match_id}/god/views/{seat_id}` | 上帝切换任意玩家真实迷雾视角（支持 `?event_seq=<int>` 用于回放） |
| `POST /api/v1/matches/{match_id}/god/seats/{seat_id}/rotate-token` | 重签座位令牌并返回新进场 Prompt |
| `POST /api/v1/matches/{match_id}/god/seats/{seat_id}/skip` | 跳过超时/卡住座位（走 `plugin.default_action` 或自定义动作） |
| `POST /api/v1/matches/{match_id}/god/seats/{seat_id}/nudge` | 催促某座位（API 重试 / CLI 返回唤醒命令） |
| `POST /api/v1/matches/{match_id}/god/seats/{seat_id}/handoff` | 局中热切换座位适配器（`cli` / `mcp` / `api_hosted` / `human_web` / `rule_bot`） |
| `POST /api/v1/matches/{match_id}/god/phase/force-advance` | 强制跳过当前窗口未交座位推进阶段 |
| `POST /api/v1/matches/{match_id}/god/interventions` | 空投上帝事件卡（入队及出队均校验 `allowed_phases`） |
| `DELETE /api/v1/matches/{match_id}/god/interventions/{intervention_id}` | 撤回排队中的上帝卡 |
| `GET/POST/DELETE /api/v1/matches/{match_id}/god/bookmarks` | 观战高光书签打点 |
| `POST /api/v1/matches/{match_id}/god/fork` | What-If 历史分叉：从任意快照克隆平行宇宙新对局 |

### 座位操作（`server/api/routes_seat.py`）
| 方法 & 路径 | 鉴权 | 说明 |
| :--- | :---: | :--- |
| `POST /api/v1/matches/{match_id}/seats/{seat_id}/join` | `seat` | 入座握手并返回 L0 静态规则卡 |
| `POST /api/v1/matches/{match_id}/seats/{seat_id}/actions` | `seat` | 提交 `ActionSubmission`（`wait_next=1` 合并阻塞等下一轮，`wait_next=0` 立即返回供 Web 真人使用） |
| `GET /api/v1/matches/{match_id}/seats/{seat_id}/wait` | `seat` | 长轮询阻塞等下一轮（45s 软超时返回 HTTP 200 `WAITING`，显式 `since_seq` ACK） |
| `GET /api/v1/matches/{match_id}/seats/{seat_id}/status` | `seat` | 非阻塞只读查询本座状态 |

### 复盘与导出（`server/api/routes_replay.py`）
| 方法 & 路径 | 说明 |
| :--- | :--- |
| `GET /api/v1/matches/{match_id}/replay/timeline` | 获取事件流、检查点快照索引、书签与摘要 |
| `GET /api/v1/matches/{match_id}/replay/snapshot?event_seq=<N>&viewer=god|<seat_id>` | 重建任意时间步的多视角快照 |
| `GET /api/v1/matches/{match_id}/replay/export?format=markdown|html|json` | 导出 Markdown 剧本 / 单文件离线 HTML / 脱敏 JSON |

---

## 4. WebSocket 8 类标准帧（`server/api/ws_hub.py`）

- **地址**：`ws://127.0.0.1:8765/ws/matches/{match_id}?role=god|seat&token=<token>&last_seq=<int>`
- **心跳**：客户端发送 `{"type": "ping"}`，服务端返回 `{"frame_type": "pong", "type": "pong"}`。
- **8 类下行 `frame_type`**：
  1. `snapshot.full`：建连/重连全量快照（`god` 含全图、`mental_models`、`pending_actions`、`thoughts`、`presences`、`bookmarks`、`queued_interventions`、`cost_totals`；`seat` 仅含本人裁剪视图与可见事件）。
  2. `event.appended`：新增局内事件 `{event, view?}`。
  3. `thought.emitted` *(仅 God)*：`{event_seq, round_no, phase_id, turn_seq, seat_id, inner_thought, mental_model, timestamp}`。
  4. `turn.opened`：开启新行动窗口（`seat` 在轮到本人时收到 `turn_packet` / `turn_token` / `legal_actions`）。
  5. `seat.presence`：座位状态灯更新（`unclaimed|ready|waiting_action|thinking|submitted|paused|disconnected|eliminated`）。
  6. `seat.thinking_progress` *(仅 God)*：API 托管座位每 500ms 节流流式进度（`stage`, `elapsed_sec`, `stream_chars`, `estimated_tps`）。
  7. `match.state_changed`：对局状态与阶段/终局变更。
  8. `cost.updated` *(仅 God)*：Token、Prompt Cache 命中率与费用账本更新。

---

## 5. 双轨插件化红线（扩展新游戏指南）

1. **零耦合约束**：`server/core/` 与 `web/src/shell/` 严禁硬编码具体游戏概念或导入任何游戏插件（由 `tests/test_core_engine.py` 自动测试守护）。
2. **后端扩展**：在 `server/games/<new_game_id>/plugin.py` 实现 `server/core/plugin_api.py` 中的 `GamePlugin` 协议并导出 `PLUGIN`，重启即自动发现（模板见 `server/games/_template/`）。
3. **前端扩展**：在 `web/src/games/<new_game_id>/` 实现舞台插件并在 `web/src/games/index.ts` 注册即可；未注册前端舞台的游戏后端会自动使用 `web/src/shell/stage/GenericStage.tsx` 与 `SchemaForm`。
4. **内核硬隔离**：`inner_thought`、`mental_model` 与未结算 `pending_actions` 由内核统一路由至 `god_only` 通道并由外壳注入前端舞台，绝不进入插件状态。

---

## 6. 首游 `space_impostor` 数据契约指针

- 核心模型总纲：`server/core/models.py`
- 7 房间飞船拓扑与双管道网：`server/games/space_impostor/map_graph.py`
- 声明式职业注册表：`server/games/space_impostor/roles.py`
- 6 套 4–8 人平衡预设、4 类动作 Payload 与视图模型：`server/games/space_impostor/schema.py`
- 5 张上帝事件卡与阶段边界校验：`server/games/space_impostor/god_cards.py`
- 10 阶段状态机与 7 步确定性行动管线：`server/games/space_impostor/plugin.py`
