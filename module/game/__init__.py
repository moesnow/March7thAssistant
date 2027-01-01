import sys

from module.config import cfg
from module.config.platform import ControlBackend, get_control_backend
from module.logger import log
from module.game.adb import AdbGameController
from module.game.adb_transport import AdbError
from module.game.base import GameControllerBase
from module.localization import tr

if sys.platform == "android":
    from module.game.android_cloud import AndroidWebCloudController

    cloud_game = AndroidWebCloudController(cfg=cfg, logger=log)
else:
    from module.game.cloud import CloudGameController
    from module.game.local import LocalGameController
    from module.game.playcover import PlayCoverGameController

    cloud_game = CloudGameController(cfg=cfg, logger=log)
    local_game = LocalGameController(cfg=cfg, logger=log)
    playcover_game = PlayCoverGameController(cfg=cfg, logger=log)

adb_game = AdbGameController(cfg=cfg, logger=log)


def require_desktop_task(config, task: str) -> None:
    backend = get_control_backend(config)
    if backend == "netease":
        from module.game.netease_cloud import NeteaseCloudError
        raise NeteaseCloudError("desktop_task_unsupported", tr(
            "网易安卓版不支持「{task}」，请使用触屏日常任务"
        ).format(task=task))
    if backend == "adb":
        raise AdbError("desktop_task_unsupported", tr(
            "ADB 模式不支持「{task}」，请使用本地或云游戏后端"
        ).format(task=task))
    if backend == "playcover":
        from module.game.playcover_transport import PlayCoverError
        raise PlayCoverError("desktop_task_unsupported", tr(
            "PlayCover 模式不支持「{task}」，请使用本地或云游戏后端"
        ).format(task=task))


def _get_local_controller() -> GameControllerBase:
    local_game.reload_config(cfg)
    return local_game


_CONTROLLER_FACTORIES = {
    "local": _get_local_controller,
    "cloud": lambda: cloud_game,
    "adb": lambda: adb_game,
    "playcover": lambda: playcover_game,
}

_netease_game = None


def _get_netease_controller():
    global _netease_game
    if _netease_game is None:
        from module.game.netease_cloud import NeteaseCloudController
        _netease_game = NeteaseCloudController(cfg=cfg, logger=log)
    return _netease_game


_CONTROLLER_FACTORIES["netease"] = _get_netease_controller


def get_game_controller(backend: ControlBackend | None = None) -> GameControllerBase:
    if backend is None:
        backend = get_control_backend(cfg)
    if sys.platform == "android" and backend not in ("adb", "cloud"):
        raise ValueError(backend)
    return _CONTROLLER_FACTORIES[backend]()
