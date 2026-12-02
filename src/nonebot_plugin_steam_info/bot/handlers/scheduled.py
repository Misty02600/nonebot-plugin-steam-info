import asyncio

import nonebot
from nonebot.adapters import Bot
from nonebot.log import logger
from nonebot_plugin_apscheduler import scheduler

from ..service import client, config, group_store, steam_state
from .broadcast import broadcast_steam_info

_poll_lock = asyncio.Lock()
_baseline_bot: Bot | None = None
_baseline_groups: set[str] = set()


@scheduler.scheduled_job(
    "interval", seconds=config.steam_request_interval, id="update_steam_info"
)
async def fetch_and_broadcast_steam_info() -> None:
    """只查询在线 QQ Bot 能到达的群，首次取得玩家状态时建立基线。"""
    async with _poll_lock:
        bot = next(
            (b for b in nonebot.get_bots().values() if b.type == "OneBot V11"), None
        )
        if bot is None:
            _baseline_groups.clear()
            logger.warning("无在线 OneBot V11 Bot，跳过本轮 Steam 播报")
            return
        await _poll_qq_groups(bot)


async def _poll_qq_groups(bot: Bot) -> None:
    """在同一轮内使用同一个 QQ Bot 查询群列表并发送状态变化。"""
    global _baseline_bot
    if _baseline_bot is not bot:
        _baseline_groups.clear()
        _baseline_bot = bot

    try:
        groups = await bot.call_api("get_group_list")
        visible = {str(group["group_id"]) for group in groups}
    except Exception as exc:
        _baseline_groups.clear()
        logger.warning(f"获取 QQ 群列表失败，跳过本轮 Steam 播报：{type(exc).__name__}")
        return

    bindings = {
        gid: ids
        for gid in group_store.get_enabled_parent_ids()
        if gid in visible and (ids := group_store.get_all_steam_ids(gid))
    }
    _baseline_groups.intersection_update(bindings)
    steam_ids = sorted({sid for ids in bindings.values() for sid in ids})
    if not steam_ids:
        logger.debug("当前 QQ Bot 没有可参与 Steam 播报的群绑定")
        return

    result = await client.get_users_info(steam_ids)
    players = result["response"]["players"]
    if not players or nonebot.get_bots().get(bot.self_id) is not bot:
        _baseline_groups.clear()
        return

    previous = {gid: steam_state.get_players(ids) for gid, ids in bindings.items()}
    steam_state.update_by_players(players)
    initialized = 0
    for index, (gid, ids) in enumerate(bindings.items()):
        current = steam_state.get_players(ids)
        if not current or group_store.is_disabled(gid):
            _baseline_groups.discard(gid)
            continue
        if gid not in _baseline_groups:
            _baseline_groups.add(gid)
            initialized += 1
            continue
        if nonebot.get_bots().get(bot.self_id) is not bot:
            _baseline_groups.clear()
            return
        try:
            sent = await broadcast_steam_info(bot, gid, previous[gid], current)
        except Exception as exc:
            logger.exception(f"群 {gid} Steam 播报失败: {exc}")
            continue
        if sent and index < len(bindings) - 1 and config.steam_broadcast_send_delay > 0:
            await asyncio.sleep(config.steam_broadcast_send_delay)

    if initialized:
        logger.info(
            f"Steam 播报基线已建立：本轮新增 {initialized} 个 QQ 群，"
            f"参与轮询 {len(bindings)} 个群，查询 {len(steam_ids)} 个账号，返回 {len(players)} 个"
        )


@nonebot.get_driver().on_bot_connect
async def initialize_qq(bot: Bot) -> None:
    if bot.type != "OneBot V11" or config.steam_disable_broadcast_on_startup:
        return
    async with _poll_lock:
        if nonebot.get_bots().get(bot.self_id) is bot and _baseline_bot is not bot:
            await _poll_qq_groups(bot)
