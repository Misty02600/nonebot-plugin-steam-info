from pathlib import Path
from uuid import uuid4

from PIL import Image


def test_remove_group_deletes_group_data_and_avatar():
    from nonebot_plugin_steam_info.core.data_models import BindRecord
    from nonebot_plugin_steam_info.infra.stores import GroupStore

    tmp_path = Path("cache") / f"test_remove_group_{uuid4().hex}"
    store = GroupStore(tmp_path / "groups.json")
    avatar = Image.new("RGB", (8, 8), color="red")

    store.add_bind("1001", BindRecord(user_id="42", steam_id="steam-42"))
    store.update_info("1001", avatar, "Test Group")

    avatar_path = tmp_path / "avatars" / "1001.png"
    assert "1001" in store.get_all_parent_ids()
    assert avatar_path.exists()

    store.remove_group("1001")

    assert "1001" not in store.get_all_parent_ids()
    assert not avatar_path.exists()


def test_old_sync_flags_do_not_disable_reachable_groups_or_rewrite_file(tmp_path):
    import json

    from nonebot_plugin_steam_info.infra.stores import GroupStore

    path = tmp_path / "groups.json"
    path.write_text(
        json.dumps(
            {
                "groups": {
                    "1001": {
                        "sync_disabled": True,
                        "binds": [{"user_id": "42", "steam_id": "1"}],
                    },
                    "1002": {"sync_disabled": True, "disabled": True},
                }
            }
        ),
        encoding="utf-8",
    )
    original = path.read_bytes()
    store = GroupStore(path)
    assert store.get_enabled_parent_ids() == ["1001"]
    assert store.get_all_steam_ids("1001") == ["1"]
    assert not store.is_disabled("1001")
    assert store.is_disabled("1002")
    assert path.read_bytes() == original
