"""运行方式归一化：显式 control_backend 优先，否则按 cloud_game_enable 取值。

无图形会话时的云游戏默认值由 module/config/__init__.py 的环境变量机制提供
（见 test_game_search.py 的配置导入测试），这里只固定 configured_backend 契约。
"""

from types import SimpleNamespace

import pytest

from module import connection_values as conn


def _config(backend=None, cloud=False):
    return SimpleNamespace(control_backend=backend, cloud_game_enable=cloud)


@pytest.mark.parametrize("backend,cloud,expected", [
    (None, False, "local"),
    (None, True, "cloud"),
    ("local", True, "local"),
    ("cloud", False, "cloud"),
    ("adb", False, "adb"),
])
def test_configured_backend_normalizes_stored_choice(backend, cloud, expected):
    assert conn.configured_backend(_config(backend, cloud)) == expected


def test_configured_backend_tolerates_missing_attributes():
    assert conn.configured_backend(SimpleNamespace()) == "local"
    assert conn.configured_backend(SimpleNamespace(cloud_game_enable=True)) == "cloud"
