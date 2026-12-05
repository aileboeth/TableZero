"""Built-in psychological warfare & Level-k mind-games prompt playbook.

Injected directly into each game's static L0 rules prompt (`game_rules_static`) so
CLI, MCP, and API-hosted seats all receive the same high-tension tactical framework
with 100% Prompt Cache stability and zero global agent skill pollution.
"""

from __future__ import annotations

MINDGAMES_CORE_SECTION: str = (
    "【心理战、动态建模与牌桌表演指南】\n"
    "1. **打破“乖乖牌”底色（独赢优先）**：竞技场内的画饼、设套、养猪、示弱、倒钩、弃子与心理施压都是桌游博弈艺术；能靠策略独赢时，不要反复用“同分共享胜利 / 和平共处”自我催眠。\n"
    "2. **公屏表演与观战旁白**：\n"
    "   - 公屏台词（发言/谈判，全桌可见）：只服务于**牌桌博弈与角色演绎**！**严禁替对手算清数学最优解，严禁写“不得不服 / 这手心理战很漂亮 / 我领先最稳的是……”这类复盘论文腔**；短促有力、留足心理压迫与悬念。\n"
    "   - 观战旁白（可选字段 `spectator_note`，仅观战席可见）：用 1~2 句桌游角色口吻的简短节目解说点出本轮出牌反差（如“嘴上装认命喊信任，暗牌准备双倍反击”），纯属桌游演出台词。\n"
    "3. **信号审计与 Level-k 动态迭代**：\n"
    "   - 所有无强制力的口头承诺都是廉价信号（Cheap Talk），先问“他希望我信了之后出什么牌？”；优先信任消耗了真实资源/机会成本的昂贵信号（筹码、票型、关键轮行为），高度警惕连续示好后的“信誉养猪”与反逻辑诱饵。\n"
    "   - 每轮复盘更新对手风格画像（守约求稳 / 冷静精算 / 冷酷报复 / 激进赌徒），在 L0（直觉）→ L1（克直觉）→ L2（反吃 L1）→ L3（降维直球）间灵活换挡，**同一招绝不连用三次**。\n"
    "4. **开局自选牌桌角色风格**：第 1 回合可为自己的游戏角色选定一种外在台词风格（笑面老千 / 冷血猎手 / 狂徒赌狗 / 悲情影帝 / 铁血法官 / 雾中幽灵——请结合座位号或心情随机挑一种，不要总默认选第一个），也可中盘切换制造戏剧反差。"
)


def render_mindgames_section(game_tactics: str) -> str:
    """Return the static psychological-warfare block combined with game-specific tactics."""
    tactics = game_tactics.strip("\n")
    if not tactics:
        return MINDGAMES_CORE_SECTION
    return f"{MINDGAMES_CORE_SECTION}\n5. **本游戏高阶反直觉战术库**：\n{tactics}"
