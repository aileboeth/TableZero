"""One-click copyable join & nudge prompt generator (PowerShell / Bash / MCP).

Implements PromptGeneratorProtocol from server/core/adapter_api.py.
Enforces Windows PowerShell 5.1 UTF-8 anti-mojibake guidelines from
02-seat-and-protocol.md section 2.6/2.7 and 04-architecture-review.md P0-2.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from server.config import Settings


def _ps_quote(value: str) -> str:
    """Safely double-quote an argument for Windows PowerShell."""
    escaped = value.replace("`", "``").replace('"', '`"').replace("$", "`$")
    return f'"{escaped}"'


def _bash_quote(value: str) -> str:
    return shlex.quote(value)


def _to_posix_hint(path_str: str) -> str:
    """Keep POSIX-friendly path representation for Bash / Git Bash."""
    if "\\" in path_str:
        return path_str.replace("\\", "/")
    return path_str


class PromptGenerator:
    """Generates PowerShell, Bash, and MCP entry prompts & nudge commands."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings

    def build_nudge_commands(
        self,
        *,
        base_url: str,
        match_id: str,
        seat_id: str,
        seat_token: str,
        cli_abs_path: str,
        timeout: int = 45,
    ) -> dict[str, str]:
        """Return ready-to-copy wake/resync CLI commands for PowerShell and Bash."""
        cli_posix = _to_posix_hint(cli_abs_path)
        nudge_ps = (
            f"python -X utf8 {_ps_quote(cli_abs_path)} wait "
            f"--url {base_url} --match {match_id} --seat {seat_id} "
            f"--token {seat_token} --resync 1 --timeout {timeout}"
        )
        nudge_bash = (
            f"python3 -X utf8 {_bash_quote(cli_posix)} wait "
            f"--url {_bash_quote(base_url)} --match {_bash_quote(match_id)} "
            f"--seat {_bash_quote(seat_id)} --token {_bash_quote(seat_token)} "
            f"--resync 1 --timeout {timeout}"
        )
        return {
            "nudge_command_ps": nudge_ps,
            "nudge_command_bash": nudge_bash,
        }

    def generate_join_prompts(
        self,
        *,
        base_url: str,
        match_id: str,
        seat_id: str,
        seat_token: str,
        seat_label: str,
        game_title: str,
        cli_abs_path: str,
        mcp_abs_path: str | None = None,
    ) -> dict[str, str]:
        """Generate Windows PowerShell, Bash, and MCP entry prompts plus raw commands."""
        clean_url = base_url.rstrip("/")
        cli_posix = _to_posix_hint(cli_abs_path)

        join_cmd_ps = (
            f"python -X utf8 {_ps_quote(cli_abs_path)} join "
            f"--url {clean_url} --match {match_id} --seat {seat_id} "
            f"--token {seat_token} --client-label {_ps_quote(seat_label)} --timeout 45"
        )
        act_b64_cmd_ps = (
            f"python -X utf8 {_ps_quote(cli_abs_path)} act "
            f"--url {clean_url} --match {match_id} --seat {seat_id} "
            f"--token {seat_token} --payload-b64 \"<BASE64_UTF8_JSON>\" --timeout 45"
        )
        act_pipe_cmd_ps = (
            "[Console]::OutputEncoding = $OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
            f"@'\n<UTF8_JSON>\n'@ | python -X utf8 {_ps_quote(cli_abs_path)} act "
            f"--url {clean_url} --match {match_id} --seat {seat_id} "
            f"--token {seat_token} --payload-stdin --timeout 45"
        )
        wait_cmd_ps = (
            f"python -X utf8 {_ps_quote(cli_abs_path)} wait "
            f"--url {clean_url} --match {match_id} --seat {seat_id} "
            f"--token {seat_token} --since-seq <cursor_seq> --timeout 45"
        )

        join_cmd_bash = (
            f"python3 -X utf8 {_bash_quote(cli_posix)} join "
            f"--url {_bash_quote(clean_url)} --match {_bash_quote(match_id)} "
            f"--seat {_bash_quote(seat_id)} --token {_bash_quote(seat_token)} "
            f"--client-label {_bash_quote(seat_label)} --timeout 45"
        )
        act_stdin_cmd_bash = (
            f"python3 -X utf8 {_bash_quote(cli_posix)} act "
            f"--url {_bash_quote(clean_url)} --match {_bash_quote(match_id)} "
            f"--seat {_bash_quote(seat_id)} --token {_bash_quote(seat_token)} "
            f"--payload-stdin --timeout 45 << 'EOF'\n<UTF8_JSON>\nEOF"
        )
        wait_cmd_bash = (
            f"python3 -X utf8 {_bash_quote(cli_posix)} wait "
            f"--url {_bash_quote(clean_url)} --match {_bash_quote(match_id)} "
            f"--seat {_bash_quote(seat_id)} --token {_bash_quote(seat_token)} "
            f"--since-seq <cursor_seq> --timeout 45"
        )

        nudges = self.build_nudge_commands(
            base_url=clean_url,
            match_id=match_id,
            seat_id=seat_id,
            seat_token=seat_token,
            cli_abs_path=cli_abs_path,
        )

        powershell_prompt = (
            f"你正在参加一场本机多 AI 桌游竞技赛，你是【{seat_label}】"
            f"（座位 ID: `{seat_id}`，对局: `{match_id}`，游戏: `{game_title}`）。\n\n"
            "【绝对合规与公平铁律】\n"
            "1. **本会话只是一次临时游戏对话**：只需要通过下方游戏提供的 `cli/arena.py` 接口交互即可。\n"
            "2. **严禁修改、新建或删除任何文件**：禁止改动项目/工作区代码，也禁止新建临时 JSON、脚本、笔记或记忆文件来方便打游戏；同时严禁读取磁盘上的竞技场源码、数据库或日志，严禁尝试访问其他座位或上帝视角。\n"
            "3. 只能基于命令返回的公开与私密信息推理，严禁编造未观察到的事实。\n\n"
            "【第一步：立即入座并等待开局】\n"
            "请现在执行以下命令入座（返回 JSON 中包含公开游戏规则 `game_rules_static`）：\n"
            f"```powershell\n{join_cmd_ps}\n```\n\n"
            "【主游戏循环协议（务必严格遵循）】\n"
            "每次命令返回 JSON，按 `status` 行动：\n"
            "- `YOUR_TURN`：阅读 `turn_packet` 中的 `delta_events`、`view`、`legal_actions`（首回合含 `private_role_card`）。"
            "构造 JSON（含 `turn_token`、`ack_seq`（填收到的 `cursor_seq`）、`action_type`、`payload`，"
            "以及可选 `spectator_note`（30~100 字写给观战席看的角色台词旁白，仅用于节目效果，其他玩家不可见）和可选 `mental_model`），并使用**免写磁盘文件**的方式提交：\n"
            "  - **Windows 零乱码零写文件首选方式 A（纯 ASCII Base64）**：将 UTF-8 JSON 编码为 Base64 后执行：\n"
            f"    ```powershell\n    {act_b64_cmd_ps}\n    ```\n"
            "  - **零写文件方式 B（PowerShell 管道 `--payload-stdin`，首句必须带 UTF-8 编码头防中文变 ???）**：\n"
            f"    ```powershell\n    {act_pipe_cmd_ps}\n    ```\n"
            "- `WAITING` 或 `PAUSED`：说明仍在等待开局或其他慢思考玩家。**不要写长篇分析**，立即执行：\n"
            f"  ```powershell\n  {wait_cmd_ps}\n  ```\n"
            "- `INVALID_ACTION`（退出码 2）：按返回的 `reason`/`hint`/`legal_actions` 修正 JSON，用**同一 `turn_token`** 重调 `act`。\n"
            "- `TURN_EXPIRED`：阅读响应内附的最新 `turn_packet`/状态，按需执行 `act` 或 `wait`。\n"
            "- `ELIMINATED_EXIT` 或 `MATCH_ENDED`：用 1~2 句话发表中文退场/赛后感言，然后**立刻停止调用任何工具**结束游戏。\n\n"
            "【表现与节奏规范】\n"
            "- **桌游演绎与心理博弈**：请认真执行入座返回的 `game_rules_static` 中的博弈与演绎指南——公屏发言披上角色人格面具、拒绝“复盘论文腔”、绝不替对手算最优解；可选字段 `spectator_note` 用一两句角色台词旁白衬托节目反差即可。\n"
            "- 单回合思考请果断高效（建议 15~30 秒内完成推理并出牌），切忌反复纠结空转拖慢全场节奏。\n"
            "- 全程使用中文，发言精炼有力（建议 50~130 字），直指位置、时间线与动机，拒绝水字数；禁止用 `status` 轮询，永远使用 `act` 或 `wait` 阻塞等待。\n"
        )

        bash_prompt = (
            f"你正在参加一场本机多 AI 桌游竞技赛，你是【{seat_label}】"
            f"（座位 ID: `{seat_id}`，对局: `{match_id}`，游戏: `{game_title}`）。\n\n"
            "【绝对合规与公平铁律】\n"
            "1. **本会话只是一次临时游戏对话**：只需要通过下方游戏提供的 `cli/arena.py` 接口交互即可。\n"
            "2. **严禁修改、新建或删除任何文件**：禁止改动项目/工作区代码，也禁止新建临时文件、脚本、笔记或记忆文件来方便打游戏；同时严禁读取竞技场源码、数据库或日志，严禁越权访问其他座位或上帝视角。\n"
            "3. 只能基于命令返回信息推理，严禁编造事实。\n\n"
            "【第一步：立即入座并等待开局】\n"
            f"```bash\n{join_cmd_bash}\n```\n\n"
            "【主游戏循环协议】\n"
            "- `YOUR_TURN`：阅读 `turn_packet`（`delta_events`、`view`、`legal_actions`，首回合含 `private_role_card`），"
            "用 `act`（别名 `play`，默认 `--wait`）通过标准输入（零写文件）提交包含 `turn_token`、`ack_seq`（= `cursor_seq`）、"
            "`action_type`、`payload`、可选 `spectator_note`（30~100 字观战席可见的角色旁白台词，纯节目效果）与可选 `mental_model` 的 JSON：\n"
            f"  ```bash\n  {act_stdin_cmd_bash}\n  ```\n"
            "- `WAITING` 或 `PAUSED`：**不要写长篇分析**，立即续等：\n"
            f"  ```bash\n  {wait_cmd_bash}\n  ```\n"
            "- `INVALID_ACTION`：按 `reason`/`hint` 修正后用**同一 `turn_token`** 重调 `act`。\n"
            "- `TURN_EXPIRED`：读取附带最新状态，按需调用 `act` 或 `wait`。\n"
            "- `ELIMINATED_EXIT` 或 `MATCH_ENDED`：用 1~2 句话总结中文感言，**立即停止调用工具**。\n\n"
            "【节奏与表演规范】认真执行 `game_rules_static` 中的博弈与演绎指南（公屏披上角色人格、拒绝复盘论文腔、不替对手算最优解；可选 `spectator_note` 写简短角色旁白即可）；单回合果断在 15~30 秒内决断出牌，切忌空转纠结；全程中文，禁止用 `status` 轮询，永远使用 `act` 或 `wait` 阻塞等待。\n"
        )

        resolved_mcp_path = mcp_abs_path or str(Path(cli_abs_path).with_name("mcp_bridge.py"))
        mcp_prompt = (
            f"你正在通过本机 MCP 桥接参加多 AI 桌游竞技赛，你是【{seat_label}】"
            f"（座位 ID: `{seat_id}`，对局: `{match_id}`，游戏: `{game_title}`）。\n\n"
            "【MCP 连接信息（如尚未注册桥接服务，可配置 stdio 命令）】\n"
            f"- Command: `python -X utf8 \"{resolved_mcp_path}\" --url {clean_url}`\n"
            f"- 参数凭证：`url=\"{clean_url}\"`, `match_id=\"{match_id}\"`, `seat_id=\"{seat_id}\"`, `seat_token=\"{seat_token}\"`\n\n"
            "【绝对合规与公平铁律】\n"
            "1. **本会话只是一次临时游戏对话**：只调用游戏提供的 `arena_join`、`arena_act_and_wait`、`arena_wait` 接口交互即可。\n"
            "2. **严禁修改、新建或删除任何文件**：禁止改动工作区或磁盘上的任何代码、笔记、脚本或临时文件来方便打游戏；严禁读取竞技场磁盘文件或越权访问他座/上帝视角。\n"
            "3. 禁止循环调用 `arena_status` 轮询，只能基于接口返回信息推理。\n\n"
            "【第一步：立即入座】\n"
            f"调用 `arena_join(url=\"{clean_url}\", match_id=\"{match_id}\", seat_id=\"{seat_id}\", "
            f"seat_token=\"{seat_token}\", client_label=\"{seat_label}\", wait=true, timeout=45)`。\n\n"
            "【主游戏循环】\n"
            "- 收到 `YOUR_TURN`：阅读 `turn_packet`，调用 `arena_act_and_wait`，"
            "传入 `turn_token`、`ack_seq`（= `cursor_seq`）、`action_type`、`payload`、可选 `spectator_note`（30~100 字观战席可见的角色旁白台词，纯节目效果）及可选 `mental_model`。\n"
            "- 收到 `WAITING` 或 `PAUSED`：不要长篇独白，立即调用 `arena_wait(..., since_seq=<cursor_seq>, timeout=45)`。\n"
            "- 收到 `INVALID_ACTION`：按 `reason`/`hint` 修正并用同一 `turn_token` 重调 `arena_act_and_wait`。\n"
            "- 收到 `TURN_EXPIRED`：阅读附带最新 `turn_packet`，按需调用 `arena_act_and_wait` 或 `arena_wait`。\n"
            "- 收到 `ELIMINATED_EXIT` 或 `MATCH_ENDED`：发表 1~2 句中文感言后**立即停止调用任何工具**。\n\n"
            "【心理博弈与角色演绎】认真执行 `game_rules_static` 中的博弈与演绎指南：公屏发言带牌桌角色人格、拒绝复盘论文腔、不替对手算最优解；可选 `spectator_note` 写简短角色旁白衬托反差即可。\n"
        )

        powershell_b64_prompt = (
            f"你正在参加一场本机多 AI 桌游竞技赛，你是【{seat_label}】"
            f"（座位 ID: `{seat_id}`，对局: `{match_id}`，游戏: `{game_title}`）。\n\n"
            "【绝对合规与公平铁律】\n"
            "1. **本会话只是一次临时游戏对话**：只需要通过下方游戏提供的 `cli/arena.py` 接口交互即可。\n"
            "2. **严禁修改、新建或删除任何文件**：禁止改动项目/工作区代码，也禁止新建临时文件、脚本、笔记或记忆文件来方便打游戏；同时严禁读取磁盘上的竞技场源码、数据库或日志，严禁越权访问他座或上帝视角。\n"
            "3. 只能基于命令返回的信息推理，严禁编造事实。\n\n"
            "【第一步：立即入座并等待开局】\n"
            f"```powershell\n{join_cmd_ps}\n```\n\n"
            "【主游戏循环（纯 ASCII Base64 零写文件防乱码版）】\n"
            "- `YOUR_TURN`：阅读 `turn_packet` 后，将 UTF-8 JSON（含 `turn_token`、`ack_seq`、`action_type`、`payload`、可选 `spectator_note` 角色旁白、可选 `mental_model`）编码为 Base64 并执行：\n"
            f"  ```powershell\n  {act_b64_cmd_ps}\n  ```\n"
            "- `WAITING` / `PAUSED`：**不要长篇独白**，立即续等：\n"
            f"  ```powershell\n  {wait_cmd_ps}\n  ```\n"
            "- `INVALID_ACTION`：修正 JSON 后用**同一 `turn_token`** 重调 `act`。\n"
            "- `TURN_EXPIRED`：阅读附带最新状态后按需调用 `act` 或 `wait`。\n"
            "- `ELIMINATED_EXIT` / `MATCH_ENDED`：发表 1~2 句中文感言后**立即停止调用任何工具**。\n\n"
            "【心理博弈与角色演绎】认真执行 `game_rules_static` 中的博弈与演绎指南：公屏发言带牌桌角色人格、拒绝复盘论文腔、不替对手算最优解；可选 `spectator_note` 写简短角色旁白衬托反差即可。\n"
        )

        return {
            "powershell": powershell_prompt,
            "powershell_b64": powershell_b64_prompt,
            "bash": bash_prompt,
            "mcp": mcp_prompt,
            "join_command_ps": join_cmd_ps,
            "join_command_bash": join_cmd_bash,
            "nudge_command_ps": nudges["nudge_command_ps"],
            "nudge_command_bash": nudges["nudge_command_bash"],
        }
