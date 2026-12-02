from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def polling(tmp_path, monkeypatch):
    from nonebot_plugin_steam_info.bot.handlers import broadcast, scheduled
    from nonebot_plugin_steam_info.core.data_models import BindRecord
    from nonebot_plugin_steam_info.infra.steam_state import SteamInfoState
    from nonebot_plugin_steam_info.infra.stores import GroupStore

    store = GroupStore(tmp_path / "groups.json")
    for gid, sid in [("1001", "1"), ("1002", "2"), ("1003", "3"), ("1004", "1")]:
        store.add_bind(gid, BindRecord(user_id=sid, steam_id=sid))
    store.disable("1003")
    qq = SimpleNamespace(
        type="OneBot V11",
        self_id="qq",
        adapter=SimpleNamespace(get_name=lambda: "OneBot V11"),
        call_api=AsyncMock(return_value=[{"group_id": 1001}, {"group_id": 1003}]),
    )
    discord = SimpleNamespace(type="Discord", self_id="discord", call_api=AsyncMock())
    bots = {"discord": discord, "qq": qq}
    fetch = AsyncMock()
    games = {}

    async def summaries(ids):
        return {
            "response": {
                "players": [
                    {
                        "steamid": sid,
                        "personaname": sid,
                        "gameextrainfo": games.get(sid),
                    }
                    for sid in ids
                ]
            }
        }

    fetch.side_effect = summaries
    state = SteamInfoState()
    cfg = SimpleNamespace(
        steam_broadcast_type="none",
        steam_broadcast_send_delay=0,
        steam_disable_broadcast_on_startup=False,
    )
    for module in (scheduled, broadcast):
        monkeypatch.setattr(module, "config", cfg)
        monkeypatch.setattr(module, "group_store", store)
        monkeypatch.setattr(module, "steam_state", state)
    monkeypatch.setattr(scheduled, "_baseline_groups", set())
    monkeypatch.setattr(scheduled, "_baseline_bot", None)
    monkeypatch.setattr(scheduled.nonebot, "get_bots", lambda: bots)
    monkeypatch.setattr(scheduled, "client", SimpleNamespace(get_users_info=fetch))
    send = AsyncMock()
    monkeypatch.setattr(broadcast.UniMessage, "send", send)
    return SimpleNamespace(
        qq=qq,
        discord=discord,
        bots=bots,
        fetch=fetch,
        send=send,
        games=games,
        run=scheduled.fetch_and_broadcast_steam_info,
        connect=scheduled.initialize_qq,
        path=tmp_path / "groups.json",
    )


async def test_poll_uses_reachable_enabled_groups_and_same_qq_bot(polling):
    r = polling
    original = r.path.read_bytes()
    await r.connect(r.qq)
    r.games["1"] = "Game"
    await r.connect(r.discord)
    r.bots.pop("discord")
    await r.run()
    assert r.fetch.await_count == 2
    r.fetch.assert_awaited_with(["1"])
    r.discord.call_api.assert_not_awaited()
    r.send.assert_awaited_once()
    target, bot = r.send.await_args.args
    assert bot is r.qq
    assert target.id == "1001"
    assert not target.channel
    assert not target.private
    assert r.path.read_bytes() == original


@pytest.mark.parametrize("outage", ["offline", "group_list_failure", "left_group"])
async def test_first_success_after_recovery_only_establishes_baseline(polling, outage):
    r = polling
    original = r.path.read_bytes()
    await r.run()
    if outage == "offline":
        r.bots.pop("qq")
    elif outage == "group_list_failure":
        r.qq.call_api.side_effect = RuntimeError("unavailable")
    else:
        r.qq.call_api.return_value = []

    await r.run()
    assert r.fetch.await_count == 1
    r.bots["qq"] = r.qq
    r.qq.call_api.side_effect = None
    r.qq.call_api.return_value = [{"group_id": 1001}]
    r.games["1"] = "Game"
    await r.run()
    r.send.assert_not_awaited()
    r.games.clear()
    await r.run()
    r.send.assert_awaited_once()
    assert r.path.read_bytes() == original


async def test_newly_reachable_group_with_shared_player_waits_one_round(polling):
    r = polling
    await r.run()
    r.qq.call_api.return_value.append({"group_id": 1004})
    r.games["1"] = "Game"
    await r.run()
    assert [call.args[0].id for call in r.send.await_args_list] == ["1001"]
    r.send.reset_mock()
    r.send.side_effect = [RuntimeError("send failed"), None]
    r.games.clear()
    await r.run()
    assert [call.args[0].id for call in r.send.await_args_list] == ["1001", "1004"]
