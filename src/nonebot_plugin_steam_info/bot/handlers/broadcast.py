from __future__ import annotations

import time

from nonebot import on_command
from nonebot.adapters import Bot
from nonebot.log import logger
from nonebot_plugin_alconna import Image, Target, Text, UniMessage
from nonebot_plugin_uninfo import Uninfo
from PIL import Image as PILImage

from ...core.models import ProcessedPlayer
from ...infra.draw import vertically_concatenate_images
from ...infra.render import render_friends_status, render_start_gaming
from ...infra.utils import (
    convert_player_name_to_nickname,
    fetch_avatar,
    image_to_bytes,
    simplize_steam_player_data,
)
from ..nonebot_utils import get_parent_id
from ..service import (
    cache_path,
    config,
    group_store,
    steam_state,
)

enable = on_command("steamenable", aliases={"启用steam"}, priority=10)
disable = on_command("steamdisable", aliases={"禁用steam"}, priority=10)


@enable.handle()
async def enable_handle(session: Uninfo):
    parent_id = get_parent_id(session)
    if parent_id is None:
        await enable.finish("暂不支持在私聊中使用该命令")

    group_store.enable(parent_id)

    await enable.finish("已启用 Steam 播报")


@disable.handle()
async def disable_handle(session: Uninfo):
    parent_id = get_parent_id(session)
    if parent_id is None:
        await disable.finish("暂不支持在私聊中使用该命令")

    group_store.disable(parent_id)

    await disable.finish("已禁用 Steam 播报")


async def broadcast_steam_info(
    bot: Bot,
    parent_id: str,
    old_players: list[ProcessedPlayer],
    new_players: list[ProcessedPlayer],
) -> bool:
    if group_store.is_disabled(parent_id):
        return False

    play_data = steam_state.compare(old_players, new_players)

    msg = []
    for entry in play_data:
        player: ProcessedPlayer = entry["player"]
        old_player: ProcessedPlayer | None = entry.get("old_player")

        if entry["type"] == "start":
            msg.append(
                f"{player['personaname']} 开始玩 {player.get('gameextrainfo', '')} 了"
            )
        elif entry["type"] in ["stop", "change"] and old_player is not None:
            time_start = old_player.get("game_start_time") or 0
            time_stop = time.time()
            hours = int((time_stop - time_start) / 3600)
            minutes = int((time_stop - time_start) % 3600 / 60)
            time_str = (
                f"{hours} 小时 {minutes} 分钟" if hours > 0 else f"{minutes} 分钟"
            )

            if entry["type"] == "change":
                msg.append(
                    f"{player['personaname']} 玩了 {time_str} {old_player.get('gameextrainfo', '')} 后，开始玩 {player.get('gameextrainfo', '')} 了"
                )
            else:
                msg.append(
                    f"{player['personaname']} 玩了 {time_str} {old_player.get('gameextrainfo', '')} 后不玩了"
                )
        elif entry["type"] == "error":
            msg.append(
                f"出现错误！{player['personaname']}\nNew: {player.get('gameextrainfo')}\nOld: {old_player.get('gameextrainfo') if old_player else 'N/A'}"
            )
        else:
            logger.error(f"未知的播报类型: {entry['type']}")

    if msg == []:
        return False

    text_content = "\n".join(msg)
    image_bytes: bytes | None = None

    if config.steam_broadcast_type == "all":
        steam_status_data = [
            convert_player_name_to_nickname(
                (await simplize_steam_player_data(player, config.proxy, cache_path)),
                parent_id,
                group_store,
            )
            for player in new_players
        ]

        parent_avatar, parent_name = group_store.get_info(parent_id)
        image = await render_friends_status(
            parent_avatar,
            parent_name,
            steam_status_data,
            config.steam_render_mode,
        )
        image_bytes = image_to_bytes(image)
        uni_msg = UniMessage([Text(text_content), Image(raw=image_bytes)])
    elif config.steam_broadcast_type == "part":
        images: list[PILImage.Image] = []
        for entry in play_data:
            if entry["type"] == "start":
                bind_info = group_store.get_bind_by_steam_id(
                    parent_id, entry["player"]["steamid"]
                )
                nickname = bind_info.nickname if bind_info else None
                img = await render_start_gaming(
                    (await fetch_avatar(entry["player"], cache_path, config.proxy)),
                    entry["player"]["personaname"],
                    entry["player"].get("gameextrainfo", ""),
                    nickname,
                    config.steam_render_mode,
                )
                images.append(img)
        if images == []:
            uni_msg = UniMessage([Text(text_content)])
        else:
            image = (
                vertically_concatenate_images(images) if len(images) > 1 else images[0]
            )
            image_bytes = image_to_bytes(image)
            uni_msg = UniMessage([Text(text_content), Image(raw=image_bytes)])
    elif config.steam_broadcast_type == "none":
        uni_msg = UniMessage([Text(text_content)])
    else:
        logger.error(f"未知的播报类型: {config.steam_broadcast_type}")
        return False

    if group_store.is_disabled(parent_id):
        return False

    target = Target.group(parent_id, adapter=bot.type)
    try:
        await uni_msg.send(target, bot)
    except Exception as exc:
        logger.warning(
            f"群 {parent_id} Steam 播报发送失败: "
            f"type={config.steam_broadcast_type}, "
            f"lines={len(msg)}, "
            f"image_bytes={len(image_bytes) if image_bytes is not None else 0}, "
            f"error={exc}"
        )
        raise
    return True
