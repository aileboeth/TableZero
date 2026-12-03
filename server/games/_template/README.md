# TableZero 新游戏插件开发脚手架（`_template`）

本目录示范如何在 **平台核心零改动**（无需修改 `server/core/`、`server/adapters/`、`server/storage/`、`server/api/`、`cli/`、`web/src/shell/` 任何一行代码）的前提下，为 TableZero 接入一款全新游戏（以《骗子酒馆》`liars_bar` 为例）。

## 1. 快速接入步骤

1. **复制模板目录**：将 `server/games/_template/` 复制为 `server/games/<your_game_id>/`（目录名不可用 `_` 开头，否则 `PluginRegistry.discover()` 会跳过）。
2. **重命名入口文件**：将 `plugin_skeleton.py` 重命名为 `plugin.py`，并确保模块顶层导出 `PLUGIN` 单例（实现 `server.core.plugin_api.GamePlugin` 协议）。
3. **自动发现生效**：重启后端后，`PluginRegistry.discover()` 会自动加载 `server.games.<your_game_id>.plugin:PLUGIN`，大厅 `GET /api/v1/games` 自动列出该游戏并根据 `manifest.config_schema` 动态渲染配置表单。
4. **前端舞台（可选渐进增强）**：
   - 第一天即使尚未编写前端舞台，通用外壳 `FallbackGenericStage` 也能根据 `ViewProjection` 与 `legal_actions` 完整开玩和观战！
   - 需要定制化视觉舞台时，在 `web/src/games/<your_game_id>/index.ts` 默认导出 `GameStagePlugin`（`gameId` 匹配 `manifest.ui_bundle_id`），Vite `import.meta.glob` 会自动注册。

## 2. 必须遵守的 4 条架构铁律

1. **纯函数与确定性**：状态转换（`init_state`、`apply_action`、`resolve_batch`、`advance_system_phase`、`apply_god_card`）必须对入参 `state` 做深拷贝后再修改，所有随机性必须只使用内核传入的 `ctx.rng`（绝不调用全局 `random`），确保快照恢复、回放与 What-If 历史分叉 100% 确定可重现。
2. **严格信息隔离**：
   - `render_view(state, viewer)` 对普通座位只返回其可见的 `private_state`（例如自己的手牌），严禁泄露其他玩家底牌、牌堆顺序或未公开动作；
   - 任何需要分角色可见的事件，必须拆分为多条 `DomainEventDraft` 并设置精确的 `VisibilityScope(scope="public" | "seats" | "god_only")`；
   - 插件 `state` 与 `render_view` **绝不包含**平台内核独占字段 `inner_thought`、`mental_model`、`pending_actions`。
3. **精准退场与缓存边界**：
   - `get_exited_seats(state)` 返回彻底结束本局交互（无遗言/无死后技能）的淘汰座位，平台据此下发 `ELIMINATED_EXIT` 省去多余 LLM 调用；
   - `is_epoch_boundary(prev_phase, next_phase, state)` 在每手牌/每大轮结束时返回 `True`，提示 API 托管引擎触发 L2 Prompt Cache 压缩。
4. **慢思考与小模型友好**：
   - `get_legal_actions(state, seat_id)` 动态收窄 `params_schema` 枚举，并提供至少 1 条 100% 合法的 `examples`；
   - `validate_action` 失败时返回中文可读的 `reason` 与自修复 `hint`；
   - `default_action` 必须在任意预期状态下 100% 通过 `validate_action`。

## 3. 典型游戏形态与 `TurnMode` 组合速查

| 游戏类型 | 推荐 `TurnMode` 组合 | 关键特性 |
| :--- | :--- | :--- |
| **《谁是内鬼》** | 行动 `simultaneous` + 辩论 `sequential` + 投票 `simultaneous` + 结算 `system_auto` | 局部房间迷雾、`get_exited_seats` 延迟至遗言后 |
| **《骗子酒馆》** | 发牌/开枪 `system_auto` + 出牌/质疑 `sequential` | 私有手牌、扣牌仅上帝可见、每手结束 `is_epoch_boundary=True` |
| **《狼人杀》** | 夜间子集 `expected_seats` + 白天 `sequential` + 投票 `simultaneous` | 平民夜间零唤醒、`scope="seats"` 狼队密聊 |
| **《二维战棋》** | 先攻顺序 `sequential`（同座多 AP 连续保持 `expected_seats=[same_seat]`） | 命中核心同座连动快速路径 |
