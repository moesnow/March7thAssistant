# coding:utf-8
"""任务定义模块。

**这里的名称是中文原文（msgid），不是译文。** 模块级常量在 import 期求值，
若直接存 `tr()` 的结果，就会被冻结在启动时的语言：切换语言后（界面会热重载）
这些文案仍显示旧语言，且会被写进 config.yaml 变成用户数据。显示时请自行调用 `tr()`：

    from module.localization import tr
    label = tr(AVAILABLE_TASKS[task_id])

详见 I18N.md「模块级常量不要存译文」。
"""

# 可用的任务列表（任务ID -> 名称 msgid）
AVAILABLE_TASKS = {
    "main": "完整运行",
    "routine": "日常",
    "daily": "每日实训",
    "power": "清体力",
    "game_update": "更新游戏",
    "game_pre_download": "预下载游戏",
    "app_update": "更新三月七小助手",
    "currencywars": "货币战争",
    "divergent": "差分宇宙",
    "fight": "锄大地",
    "universe": "模拟宇宙",
    "forgottenhall": "混沌回忆",
    "purefiction": "虚构叙事",
    "apocalyptic": "末日幻影",
    "currencywarsloop": "货币战争循环",
    "currencywarstemp": "货币战争中途接管",
    "divergentloop": "差分宇宙循环",
    "divergenttemp": "差分宇宙中途接管",
    "unknowable": "模拟宇宙·不可知域",
    "unknowabletemp": "不可知域中途接管",
    "universe_gui": "模拟宇宙原生界面",
    "fight_gui": "锄大地原生界面",
    "universe_update": "模拟宇宙更新",
    "fight_update": "锄大地更新",
    "mobileui_update": "触屏模式更新",
    "game": "启动游戏",
    "notify": "测试消息推送",
    "redemption": "兑换码",
    "screen_test": "界面可切换性测试",
    "character_export": "角色面板导出",
    "kitchen": "欢闹厨房",
}

CLI_ONLY_TASKS = {
    "adb_check": "ADB 自检",
}

TOUCH_ROUTINE_TASKS = frozenset({"main", "routine", "daily", "power", "screen_test", "game"})
ANDROID_WEBCLOUD_TASKS = frozenset({
    "main",
    "routine",
    "daily",
    "power",
    "redemption",
    "currencywars",
    "currencywarsloop",
    "divergent",
    "divergentloop",
    "forgottenhall",
    "purefiction",
    "apocalyptic",
    "unknowable",
})
HOST_TASKS = frozenset({"app_update", "notify"})
UNSUPPORTED_TASK = "当前后端不支持，未执行"


def task_is_supported(task_id, config=None):
    import sys
    from module.config.platform import get_control_backend, get_ui_profile

    backend = get_control_backend(config)
    if sys.platform == "android" and backend == "cloud":
        return task_id in ANDROID_WEBCLOUD_TASKS
    if task_id == "adb_check":
        return backend == "adb"
    if task_id in ("unknowable", "unknowabletemp"):
        return (get_ui_profile(config).name == "pc_1080"
                and (backend in ("cloud", "playcover") or sys.platform == "win32" and backend == "local"))
    if task_id == "kitchen":
        return backend in {"local", "cloud", "playcover"} and get_ui_profile(config).name != "touch_720"
    if task_id == "app_update":
        from module.update.version_check import supports_in_app_update
        from utils.desktop_twin import in_desktop_twin

        return supports_in_app_update() and not in_desktop_twin()
    if task_id in HOST_TASKS:
        return True
    if backend == "adb":
        return task_id in TOUCH_ROUTINE_TASKS or task_id == "redemption"
    if backend == "playcover":
        if get_ui_profile(config).name == "pc_1080":
            # iOS 版无兑换码入口，且不包含 Windows 外部工具与角色导出。
            if task_id in (
                "redemption", "fight", "fight_gui", "fight_update",
                "universe", "universe_gui", "universe_update",
                "game_update", "game_pre_download", "character_export",
                "mobileui_update",
            ):
                return False
            return task_id in AVAILABLE_TASKS or task_id == "workflow"
        # 兑换码依赖安卓设备端服务写入剪贴板，PlayCover 触屏模式暂不支持。
        return task_id in TOUCH_ROUTINE_TASKS
    if get_ui_profile(config).name == "touch_720":
        if backend == "cloud":
            return task_id == "mobileui_update"
        return task_id in TOUCH_ROUTINE_TASKS or task_id == "mobileui_update"
    return task_id in AVAILABLE_TASKS or task_id == "workflow"


def supported_tasks(config=None, *, include_cli=False):
    tasks = AVAILABLE_TASKS | CLI_ONLY_TASKS if include_cli else AVAILABLE_TASKS
    return {task_id: name for task_id, name in tasks.items() if task_is_supported(task_id, config)}


def tasks_for_listing(*, include_cli=False):
    import sys
    from module.config.platform import InvalidGameConnection, get_ui_profile

    try:
        get_ui_profile()
        return supported_tasks(include_cli=include_cli)
    except InvalidGameConnection as error:
        # 配置待修复时仍可查看原有任务目录，诊断单独写到 stderr。
        print(error, file=sys.stderr)
        return AVAILABLE_TASKS


# 任务名称映射（兼容旧名称调用方）
TASK_NAMES = AVAILABLE_TASKS

# 支持「暂停/继续」的内置任务白名单。
# 仅针对内置任务 ID；workflow（用户自定义流程）经 workflow 启动路径单独启用
# （运行于 main.py 进程内、走同一套动作卡点），外部/自定义程序与更新、
# 启动器、原生界面类子任务不支持暂停。判定逻辑见 RunController._resolvePauseSupport。
PAUSABLE_TASKS = frozenset({
    "main",
    "routine",
    "daily",
    "power",
    "currencywars",
    "currencywarsloop",
    "currencywarstemp",
    "divergent",
    "divergentloop",
    "divergenttemp",
    "unknowable",
    "unknowabletemp",
    "fight",
    "universe",
    "forgottenhall",
    "purefiction",
    "apocalyptic",
    "redemption",
    "screen_test",
    "character_export",
    "kitchen",
})


def task_display_names(tasks=None) -> dict:
    """任务ID -> 当前语言显示名。

    供 `--list` 等界面输出使用（属界面文案，随 ui_language）；
    日志与配置仍按约定使用 AVAILABLE_TASKS 里的中文原文。
    """
    from module.localization import tr
    return {task_id: tr(name) for task_id, name in (AVAILABLE_TASKS if tasks is None else tasks).items()}
