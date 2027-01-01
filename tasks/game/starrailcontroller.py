import time
from typing import Literal, Optional
from module.config.config import Config
import sys
if sys.platform == 'win32':
    from module.game.local import LocalGameController
    import pywintypes
    import win32api
    import win32con
    import win32gui
    from utils.registry.star_rail_setting import (
        get_game_resolution, set_game_resolution, get_registry_key_path,
        get_auto_battle_open_setting, get_is_save_battle_speed_setting, get_user_speed_up_open_setting,
        set_auto_battle_open_setting, set_is_save_battle_speed_setting, set_user_speed_up_open_setting,
    )
    from utils.registry.game_auto_hdr import get_game_auto_hdr, set_game_auto_hdr
    from utils.registry.gameaccount import gamereg_uid
    from utils.temporary_graphics import (
        begin_temporary_auto_hdr, begin_temporary_resolution, restore_temporary_display,
    )
else:
    # Linux（Wine/Proton）：窗口与进程接口由 module.game.linux 提供，
    # 注册表类设置（分辨率、HDR、战斗开关）暂不支持，下方方法在 Linux 下跳过。
    from module.game.linux import LinuxGameController as LocalGameController
from utils.logger.logger import Logger
from utils.pause import pause_ctl


class GameResolutionMismatch(ValueError):
    """游戏窗口的实际分辨率持续与目标不符。"""


class StarRailController(LocalGameController):
    def __init__(self, cfg: Config, logger: Optional[Logger] = None) -> None:
        super().__init__(cfg=cfg, logger=logger)
        self.game_resolution = None
        self._resolution_registry_path = None
        self._resolution_backed_up = False
        self.game_auto_hdr = None
        self._auto_hdr_backed_up = False
        if sys.platform == 'linux':
            from utils.x11 import ensure_xauthority_file
            ensure_xauthority_file()
        import pyautogui
        self.screen_resolution = pyautogui.size()

    def change_resolution(self, width: int, height: int):
        """通过注册表修改游戏分辨率"""
        if sys.platform != 'win32':
            self.log_debug("Linux 暂不支持通过注册表修改游戏分辨率，跳过")
            return
        self.game_resolution = None
        self._resolution_registry_path = None
        self._resolution_backed_up = False
        try:
            game_path = self.game_path if isinstance(self.game_path, str) and self.game_path else None
            registry_path = get_registry_key_path(game_path) if game_path is not None else get_registry_key_path()
            if not isinstance(registry_path, str) or not registry_path:
                self.log_debug("未找到当前客户端对应的注册表项，跳过修改游戏分辨率")
                return
            current = get_game_resolution(registry_path=registry_path)
            if not current:
                return
            screen_width, screen_height = self.screen_resolution
            is_fullscreen = False if screen_width > width or screen_height > height else True
            if current[0] == width and current[1] == height and current[2] == is_fullscreen:
                return
            if not begin_temporary_resolution(registry_path, current, (width, height, is_fullscreen), self.logger):
                self.log_warning("无法记录临时分辨率备份，本次跳过修改游戏分辨率")
                return
            self._resolution_registry_path = registry_path
            self._resolution_backed_up = True
            self.game_resolution = current
            try:
                set_game_resolution(width, height, is_fullscreen, registry_path=registry_path)
            except Exception:
                restore_temporary_display(final=False, part="resolution")
                self._resolution_backed_up = False
                self.game_resolution = None
                self._resolution_registry_path = None
                raise
            self.log_debug(
                f"修改游戏分辨率: {current[0]}x{current[1]} ({'全屏' if current[2] else '窗口'}) "
                f"--> {width}x{height} ({'全屏' if is_fullscreen else '窗口'})"
            )
        except FileNotFoundError:
            self.log_debug("指定的注册表项未找到")
        except Exception as e:
            self.log_error(f"读取注册表值时发生错误: {e}")

    def restore_resolution(self):
        """通过注册表恢复游戏分辨率"""
        try:
            if getattr(self, "_resolution_backed_up", False) is True:
                restore_temporary_display(final=False, part="resolution")
                self._resolution_backed_up = False
                self.game_resolution = None
                self._resolution_registry_path = None
                return
            if self.game_resolution:
                registry_path = getattr(self, "_resolution_registry_path", None)
                if isinstance(registry_path, str):
                    set_game_resolution(
                        self.game_resolution[0], self.game_resolution[1], self.game_resolution[2],
                        registry_path=registry_path,
                    )
                else:
                    set_game_resolution(self.game_resolution[0], self.game_resolution[1], self.game_resolution[2])
                self.log_debug(f"恢复游戏分辨率: {self.game_resolution[0]}x{self.game_resolution[1]} ({'全屏' if self.game_resolution[2] else '窗口'})")
                self.game_resolution = None
                self._resolution_registry_path = None
        except Exception as e:
            self.log_error(f"写入注册表值时发生错误: {e}")

    def change_auto_hdr(self, status: Literal["enable", "disable", "unset"] = "unset"):
        """通过注册表修改游戏自动 HDR 设置"""
        if sys.platform != 'win32':
            self.log_debug("Linux 暂不支持通过注册表修改游戏自动 HDR，跳过")
            return
        status_map = {"enable": "启用", "disable": "禁用", "unset": "未设置"}
        self.game_auto_hdr = None
        self._auto_hdr_backed_up = False
        try:
            if not isinstance(self.game_path, str) or not self.game_path:
                self.log_debug("未配置有效的游戏路径，跳过修改游戏自动 HDR")
                return
            current = get_game_auto_hdr(self.game_path)
            if current == status:
                return
            if not begin_temporary_auto_hdr(self.game_path, current, status, self.logger):
                self.log_warning("无法记录临时自动 HDR 备份，本次跳过修改游戏自动 HDR")
                return
            self._auto_hdr_backed_up = True
            self.game_auto_hdr = current
            try:
                set_game_auto_hdr(self.game_path, status)
            except Exception:
                restore_temporary_display(final=False, part="auto_hdr")
                self._auto_hdr_backed_up = False
                self.game_auto_hdr = None
                raise
            self.log_debug(f"修改游戏自动 HDR: {status_map.get(current)} --> {status_map.get(status)}")
        except Exception as e:
            self.log_debug(f"修改游戏自动 HDR 设置时发生错误：{e}")

    def restore_auto_hdr(self):
        """通过注册表恢复游戏自动 HDR 设置"""
        status_map = {"enable": "启用", "disable": "禁用", "unset": "未设置"}
        try:
            if getattr(self, "_auto_hdr_backed_up", False) is True:
                restore_temporary_display(final=False, part="auto_hdr")
                self._auto_hdr_backed_up = False
                self.game_auto_hdr = None
                return
            if self.game_auto_hdr:
                set_game_auto_hdr(self.game_path, self.game_auto_hdr)
                self.log_debug(f"恢复游戏自动 HDR: {status_map.get(self.game_auto_hdr)}")
                self.game_auto_hdr = None
        except Exception as e:
            self.log_debug(f"恢复游戏自动 HDR 设置时发生错误：{e}")

    def resize_game_window(self, width: int, height: int, *, deadline: Optional[float] = None) -> bool:
        """在当前显示器的工作区内调整普通窗口的客户区尺寸。"""
        try:
            hwnd = self.get_window_handle()
            if not hwnd:
                return False
            if sys.platform != "win32":
                try:
                    return self._resize_game_window_linux(width, height, deadline=deadline)
                except Exception as e:
                    self.log_warning(f"调整游戏窗口失败：{e}")
                    return False
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_STYLE)
            if style & (win32con.WS_MINIMIZE | win32con.WS_MAXIMIZE):
                return False
            if (style & win32con.WS_CAPTION) != win32con.WS_CAPTION:
                return False

            left, top, right, bottom = win32gui.GetWindowRect(hwnd)
            _, _, client_width, client_height = win32gui.GetClientRect(hwnd)
            # 使用当前窗口的边框尺寸，避免按主显示器的 DPI 计算。
            outer_width = width + (right - left - client_width)
            outer_height = height + (bottom - top - client_height)
            monitor = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
            work_left, work_top, work_right, work_bottom = win32api.GetMonitorInfo(monitor)["Work"]
            if outer_width > work_right - work_left or outer_height > work_bottom - work_top:
                self.log_warning(f"游戏所在显示器的工作区无法容纳 {width}x{height} 的游戏窗口，请移动到更大的显示器或在游戏内切换全屏")
                return False

            x = min(max(left, work_left), work_right - outer_width)
            y = min(max(top, work_top), work_bottom - outer_height)
            flags = win32con.SWP_NOACTIVATE | win32con.SWP_NOZORDER | win32con.SWP_ASYNCWINDOWPOS
            pause_ctl.check_stop()
            if deadline is not None and time.monotonic() >= deadline:
                return False
            win32gui.SetWindowPos(hwnd, 0, x, y, outer_width, outer_height, flags)
            self.log_info(f"已请求将游戏窗口调整为 {width}x{height}，正在重新检查")
            return True
        except pywintypes.error as e:
            self.log_warning(f"调整游戏窗口失败：{e}")
            return False

    def _resize_game_window_linux(self, width: int, height: int, *, deadline: Optional[float] = None) -> bool:
        """Linux 下按窗口管理器的工作区调整客户区尺寸，与 Windows 分支语义一致。"""
        from module.game import linux
        hwnd = self.get_window_handle()
        if linux.is_minimized(hwnd):
            return False
        geometry = linux.window_geometry(hwnd)
        if geometry is None:
            return False
        # 使用当前窗口的边框尺寸，避免按屏幕尺寸计算。
        outer_width = width + (geometry["width"] - geometry["client_width"])
        outer_height = height + (geometry["height"] - geometry["client_height"])
        work_left, work_top, work_width, work_height = linux.work_area()
        if work_width > 0 and work_height > 0:
            if outer_width > work_width or outer_height > work_height:
                self.log_warning(f"游戏所在显示器的工作区无法容纳 {width}x{height} 的游戏窗口，请移动到更大的显示器或在游戏内切换全屏")
                return False
            x = min(max(geometry["left"], work_left), work_left + work_width - outer_width)
            y = min(max(geometry["top"], work_top), work_top + work_height - outer_height)
        else:
            x = geometry["left"]
            y = geometry["top"]
        pause_ctl.check_stop()
        if deadline is not None and time.monotonic() >= deadline:
            return False
        if not linux.resize_window(hwnd, width, height, x=x, y=y):
            self.log_warning("调整游戏窗口失败")
            return False
        self.log_info(f"已请求将游戏窗口调整为 {width}x{height}，正在重新检查")
        return True

    def check_resolution(self, target_width: int, target_height: int, *, auto_resize: bool = False) -> None:
        """
        检查游戏窗口的分辨率是否匹配目标分辨率。

        如果游戏窗口的分辨率与目标分辨率不匹配，则记录错误并抛出异常。
        启用自动调整时，先尝试调整普通游戏窗口，再检查实际客户区尺寸。

        参数:
            target_width (int): 目标分辨率的宽度。
            target_height (int): 目标分辨率的高度。
        """
        max_checks = 5
        check_interval = 10
        started_at = time.monotonic()
        deadline = started_at + (max_checks - 1) * check_interval
        next_check = started_at + check_interval
        resize_requested = False
        attempt = 1
        while attempt <= max_checks:
            pause_ctl.checkpoint()
            resolution = self.get_resolution()
            pause_ctl.checkpoint()
            if not resolution or min(resolution) <= 0:
                raise RuntimeError("游戏分辨率获取失败")
            window_width, window_height = resolution

            if window_width == target_width and window_height == target_height:
                self.log_debug(f"游戏分辨率: {window_width}x{window_height}")
                return

            if auto_resize and not resize_requested and time.monotonic() < deadline:
                resize_requested = self.resize_game_window(target_width, target_height, deadline=deadline)
                if resize_requested:
                    # 快检是额外检查，不占用原有次数，也不推迟第 40 秒的最后一次检查。
                    time.sleep(min(1, max(0, deadline - time.monotonic())))
                    continue

            self.log_error(
                f"游戏分辨率: {window_width}x{window_height}，请在游戏设置内手动切换为 {target_width}x{target_height} 窗口（没有窗口再选择全屏幕）运行"
            )

            if attempt == max_checks or time.monotonic() >= deadline:
                break
            wait_seconds = max(0, next_check - time.monotonic())
            self.log_error(f"将在 {wait_seconds:.0f} 秒后重新检查分辨率（第 {attempt}/{max_checks} 次）")
            time.sleep(wait_seconds)
            next_check += check_interval
            attempt += 1

        raise GameResolutionMismatch(
            f"游戏分辨率不正确（当前 {window_width}x{window_height}，需要 {target_width}x{target_height}）"
        )

    def check_resolution_ratio(self, target_width: int, target_height: int) -> None:
        """
        检查游戏窗口的分辨率和比例是否符合目标设置。

        如果游戏窗口的分辨率小于目标分辨率或比例不正确，则记录错误并抛出异常。
        如果桌面分辨率不符合最小推荐值，也会记录错误建议。

        参数:
            target_width (int): 目标分辨率的宽度。
            target_height (int): 目标分辨率的高度。
        """
        resolution = self.get_resolution()
        if not resolution:
            raise RuntimeError("游戏分辨率获取失败")
        window_width, window_height = resolution

        screen_width, screen_height = self.screen_resolution

        if window_width < target_width or window_height < target_height:
            self.log_error(f"游戏分辨率: {window_width}x{window_height} 请在游戏设置内切换为 {target_width}x{target_height} 窗口或全屏运行")
            if screen_width < 1920 or screen_height < 1080:
                self.log_error(f"桌面分辨率: {screen_width}x{screen_height} 你可能需要更大的显示器或使用 HDMI/VGA 显卡欺骗器")
            raise ValueError("游戏分辨率过低")
        elif abs(window_width / window_height - (target_width / target_height)) > 0.01:
            self.log_error(f"游戏分辨率: {window_width}x{window_height} 请在游戏设置内切换为 {target_width}:{target_height} 比例")
            raise ValueError("游戏分辨率比例不正确")
        else:
            if window_width != target_width or window_height != target_height:
                self.log_error(f"游戏分辨率: {window_width}x{window_height} ≠ {target_width}x{target_height} 可能出现未预期的错误")
                time.sleep(2)
            else:
                self.log_debug(f"游戏分辨率: {window_width}x{window_height}")
            self.log_debug(f"桌面分辨率: {screen_width}x{screen_height}")

    def change_auto_battle(self, status: bool, *, uid: Optional[str] = None) -> None:
        if sys.platform != 'win32':
            self.log_debug("Linux 暂不支持通过注册表修改战斗设置，跳过")
            return
        try:
            game_path = self.game_path if isinstance(self.game_path, str) and self.game_path else None
            if game_path is not None:
                registry_path = get_registry_key_path(game_path)
                if not isinstance(registry_path, str) or not registry_path:
                    self.log_debug("未找到当前客户端对应的注册表项，跳过修改游戏战斗设置")
                    return
                kwargs = {"registry_path": registry_path}
            else:
                kwargs = {}
            auto_battle_status = get_auto_battle_open_setting(**kwargs)
            if auto_battle_status is not None and auto_battle_status != status:
                set_auto_battle_open_setting(status, **kwargs)
                self.log_debug(f"修改自动战斗状态: {'开启' if auto_battle_status else '关闭'} --> {'开启' if status else '关闭'}")
            save_battle_status = get_is_save_battle_speed_setting(**kwargs)
            if save_battle_status is not None and save_battle_status != status:
                set_is_save_battle_speed_setting(status, **kwargs)
                self.log_debug(f"修改沿用自动战斗设置: {'启用' if save_battle_status else '禁用'} --> {'启用' if status else '禁用'}")
            bound = getattr(self._config, "bound_account", None) if self._config is not None else None
            target_uid = uid if uid is not None else (bound if isinstance(bound, str) and bound else gamereg_uid(game_path))
            if target_uid:
                user_speed_up_status = get_user_speed_up_open_setting(str(target_uid), **kwargs)
                if user_speed_up_status is not None and user_speed_up_status != status:
                    set_user_speed_up_open_setting(str(target_uid), status, **kwargs)
                    self.log_debug(f"修改战斗二倍速状态: {'开启' if user_speed_up_status else '关闭'} --> {'开启' if status else '关闭'}")
            else:
                self.log_debug("未检测到 UID，跳过修改战斗二倍速设置")
        except OSError as e:
            self.log_error(f"无法读取或修改游戏战斗设置，跳过自动战斗与二倍速检测：{e}")
