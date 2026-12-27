from utils import paths
from utils.game_options import game_option_enabled
import atexit
import os
import json
import math
import re
import psutil
import platform
import sys
import base64
import requests
import time
import io
import ctypes
import socket
from subprocess import TimeoutExpired
from PIL import Image
from urllib3.exceptions import TimeoutError as TransportTimeoutError
from selenium import webdriver
from selenium.common.exceptions import TimeoutException, SessionNotCreatedException, StaleElementReferenceException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.edge.options import Options as EdgeOptions
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.chromium.options import ChromiumOptions
from selenium.webdriver.chromium.service import ChromiumService
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.selenium_manager import SeleniumManager
from selenium.webdriver.remote.command import Command
from selenium.common.exceptions import WebDriverException

from module.config import Config
from module.game import browser_mirror
from module.game.base import FrameCapture, GameControllerBase
from module.game.cloud_errors import (
    CloudGameDisconnectedError,
    CloudGameLoginTimeoutError,
    CloudGamePageNotReadyError,
    CloudGamePaidTimeExhaustedError,
    CloudGameProbeUnready,
    CloudGameQueueTimeoutError,
    CloudGameZeroDurationError,
)
from module.logger import Logger
# from utils.encryption import wdp_encrypt, wdp_decrypt

from utils.console import is_docker_started
from utils.pause import RunStopRequested, pause_ctl


class _DynamicPath:
    """按当前路径布局动态解析类属性，同时兼容测试在实例或类上覆写。"""

    def __init__(self, getter):
        self._getter = getter

    def __get__(self, instance, owner=None):
        return self._getter()


class CloudGameController(GameControllerBase):
    _exit_cleanup_registered = False
    COOKIE_PATH = _DynamicPath(paths.cookies_path)          # Cookies 保存地址（仅用于调试）
    GAME_URL = "https://sr.mihoyo.com/cloud"            # 游戏地址
    GAME_ROLES_API_URL = "https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn"
    GAME_ROLES_FETCH_TIMEOUT = 4.0
    _GAME_UID_PATTERN = re.compile(r"^[1-9]\d*$")
    _FETCH_GAME_UIDS_SCRIPT = """
        const url = arguments[0];
        const timeoutMs = arguments[1];
        const callback = arguments[arguments.length - 1];
        let settled = false;
        const finish = (uids) => {
            if (settled) return;
            settled = true;
            clearTimeout(timer);
            callback(uids);
        };
        let controller = null;
        try {
            if (typeof AbortController === 'function') {
                controller = new AbortController();
            }
        } catch (e) {}
        const timer = setTimeout(() => {
            try {
                if (controller) controller.abort();
            } catch (e) {}
            finish([]);
        }, timeoutMs);
        if (typeof fetch !== 'function') {
            finish([]);
            return;
        }
        const opts = { credentials: 'include' };
        if (controller) opts.signal = controller.signal;
        fetch(url, opts)
            .then((resp) => (resp && resp.ok ? resp.json() : null))
            .then((body) => {
                if (!body || body.retcode !== 0 || !body.data || !Array.isArray(body.data.list)) {
                    finish([]);
                    return;
                }
                const seen = Object.create(null);
                const uids = [];
                for (let i = 0; i < body.data.list.length; i++) {
                    const role = body.data.list[i];
                    if (!role || typeof role !== 'object') continue;
                    if (role.game_biz && role.game_biz !== 'hkrpg_cn') continue;
                    const uid = String(role.game_uid == null ? '' : role.game_uid).trim();
                    if (/^[1-9]\\d*$/.test(uid) && !seen[uid]) {
                        seen[uid] = true;
                        uids.push(uid);
                    }
                }
                finish(uids);
            })
            .catch(() => finish([]));
    """
    KEEP_PLAYING_INTERVAL = 60.0
    _KEEP_PLAYING_SCRIPT = """
        try {
            const findSdk = () => {
                const sym = Symbol.for('March7thAssistant.cloudSdk');
                const cached = window[sym];
                if (cached && typeof cached.keepPlaying === 'function') {
                    return cached;
                }
                const isSdk = (v) => !!(
                    v &&
                    (typeof v === 'object' || typeof v === 'function') &&
                    v !== window &&
                    v !== document &&
                    typeof v.keepPlaying === 'function' &&
                    (typeof v.stopGame === 'function' || typeof v.mouseMove === 'function')
                );
                const inspect = (exp) => {
                    if (!exp || (typeof exp !== 'object' && typeof exp !== 'function')) return null;
                    if (isSdk(exp)) return exp;
                    let keys = [];
                    try { keys = Object.keys(exp); } catch (e) { return null; }
                    for (let i = 0; i < keys.length; i++) {
                        let val;
                        try { val = exp[keys[i]]; } catch (e) { continue; }
                        if (isSdk(val)) return val;
                        if (keys[i] === 'default' && val && typeof val === 'object') {
                            let subKeys = [];
                            try { subKeys = Object.keys(val); } catch (e) { continue; }
                            for (let j = 0; j < subKeys.length; j++) {
                                let subVal;
                                try { subVal = val[subKeys[j]]; } catch (e) { continue; }
                                if (isSdk(subVal)) return subVal;
                            }
                        }
                    }
                    return null;
                };
                const chunks = window.webpackChunkcloudgame_web_app;
                if (!chunks || typeof chunks.push !== 'function') return null;
                let req = null;
                chunks.push([['__m7a_kp_' + Date.now() + '_' + Math.random().toString(36).slice(2, 8)], {}, (r) => { req = r; }]);
                if (!req || !req.c || typeof req.c !== 'object') return null;
                const ids = Object.keys(req.c);
                for (let i = 0; i < ids.length; i++) {
                    const entry = req.c[ids[i]];
                    if (!entry || typeof entry !== 'object') continue;
                    const found = inspect(entry.exports);
                    if (found) {
                        window[sym] = found;
                        return found;
                    }
                }
                return null;
            };

            const app = document.querySelector('#app');
            const pinia = app && app.__vue_app__ && app.__vue_app__.config &&
                app.__vue_app__.config.globalProperties && app.__vue_app__.config.globalProperties.$pinia;
            const client = pinia && pinia._s && typeof pinia._s.get === 'function'
                ? pinia._s.get('client')
                : null;
            if (client && typeof client === 'object') {
                if (client.isConnect === false) {
                    return { ok: true, sent: false, via: 'not_connected' };
                }
                if (typeof client.onAnyAction === 'function') {
                    if (!client.isConnect) {
                        return { ok: true, sent: false, via: 'not_connected' };
                    }
                    try {
                        client.onAnyAction(true, false, true);
                        return { ok: true, sent: true, via: 'pinia.onAnyAction' };
                    } catch (e) {
                        const fallback = findSdk();
                        if (fallback) {
                            fallback.keepPlaying();
                            return { ok: true, sent: true, via: 'sdk.keepPlaying' };
                        }
                        return { ok: false, sent: false, error: String(e) };
                    }
                }
            }
            const sdk = findSdk();
            if (sdk) {
                sdk.keepPlaying();
                return { ok: true, sent: true, via: 'sdk.keepPlaying' };
            }
            return { ok: true, sent: false, via: 'unavailable' };
        } catch (e) {
            return { ok: false, sent: false, error: String(e) };
        }
    """
    BROWSER_TAG = "--march-7th-assistant-sr-cloud-game"  # 自定义浏览器参数作为标识，用于识别哪些浏览器进程属于三月七小助手
    ENTRY_WAIT_STATES = frozenset(("in_queue", "game_loading"))
    QUEUE_STATES = ENTRY_WAIT_STATES | {"game_running", "select_queue"}
    LOBBY_STATES = frozenset(("lobby", "signed_in_lobby"))
    LOGIN_PAGE_READY_TIMEOUT = 30
    ENTRY_STATE_PROBE_TIMEOUT = 3
    QUEUE_STATE_PROBE_TIMEOUT = 15
    QUEUE_ENTRY_WAIT_TIMEOUT = 30
    QUEUE_LOOP_PROBE_MAX_FAILURES = 2
    _ENTRY_STATE_SCRIPT = """
        const visible = el => el && el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
        const hasVisible = selector => Array.from(document.querySelectorAll(selector)).some(visible);
        const entryState = () => {
            if (hasVisible('.game-loading')) return "game_loading";
            if (hasVisible('.game-player')) return "game_running";
            if (hasVisible("[aria-labelledby*='请选择排队队列'], .clg-coin-prior-choose-dialog")) return "select_queue";
            if (hasVisible("[class*='waiting-in-queue']")) return "in_queue";
            if (hasVisible('#mihoyo-login-platform-iframe')) return "login";
            const signedIn = hasVisible('div.user-aid.wel-card__aid');
            const enterAvailable = hasVisible('div.wel-card__content--start');
            if (signedIn && enterAvailable) return "signed_in_lobby";
            if (signedIn || enterAvailable) return "lobby";
            return null;
        };
    """
    BROWSER_INSTALL_PATH = _DynamicPath(paths.browser_install_dir)  # 浏览器安装路径
    INTEGRATED_BROWSER_VERSION = "140.0.7339.207"      # 浏览器版本
    DISABLE_POINTER_LOCK_SCRIPT = """
        (() => {
            if (window[Symbol.for('March7thAssistant.relativeMouse')]) return;
            const blocked = function () {
                return Promise.reject(new DOMException(
                    'Pointer Lock is disabled in background mode.',
                    'NotAllowedError'
                ));
            };
            Object.defineProperty(Element.prototype, 'requestPointerLock', {
                configurable: true,
                writable: true,
                value: blocked,
            });
            if (document.pointerLockElement && document.exitPointerLock) {
                document.exitPointerLock();
            }
        })();
    """

    @staticmethod
    def _get_platform_dir() -> str:
        """获取当前平台对应的目录名称"""
        system = platform.system()
        machine = platform.machine()

        if system == "Windows":
            if machine in ("AMD64", "x86_64"):
                return "win64"
            elif machine in ("ARM64", "aarch64"):
                return "win-arm64"  # 未验证
            else:
                return "win64"
        elif system == "Darwin":
            if machine == "arm64":
                return "mac-arm64"
            else:
                return "mac64"  # 未验证
        elif system == "Linux":
            if machine in ("ARM64", "aarch64"):
                return "linux-arm64"  # 未验证
            else:
                return "linux64"  # 未验证
        else:
            return "win64"

    @staticmethod
    def _get_integrated_browser_path(browser_install_path: str | None = None) -> str:
        """获取内置浏览器路径"""
        platform_dir = CloudGameController._get_platform_dir()
        browser_install_path = os.path.abspath(browser_install_path or CloudGameController.BROWSER_INSTALL_PATH)
        browser_version = CloudGameController.INTEGRATED_BROWSER_VERSION

        if platform.system() == "Darwin":
            return os.path.join(browser_install_path, "chrome", platform_dir, browser_version, "Google Chrome for Testing.app", "Contents", "MacOS", "Google Chrome for Testing")
        elif platform.system() == "Windows":
            return os.path.join(browser_install_path, "chrome", platform_dir, browser_version, "chrome.exe")
        else:  # Linux
            return os.path.join(browser_install_path, "chrome", platform_dir, browser_version, "chrome")  # 未验证

    @staticmethod
    def _get_integrated_driver_path(browser_install_path: str | None = None) -> str:
        """获取内置驱动路径"""
        platform_dir = CloudGameController._get_platform_dir()
        browser_install_path = os.path.abspath(browser_install_path or CloudGameController.BROWSER_INSTALL_PATH)
        browser_version = CloudGameController.INTEGRATED_BROWSER_VERSION

        if platform.system() == "Darwin":  # macOS
            return os.path.join(browser_install_path, "chromedriver", platform_dir, browser_version, "chromedriver")
        elif platform.system() == "Windows":
            return os.path.join(browser_install_path, "chromedriver", platform_dir, browser_version, "chromedriver.exe")
        else:  # Linux
            return os.path.join(browser_install_path, "chromedriver", platform_dir, browser_version, "chromedriver")  # 未验证
    MAX_RETRIES = 3  # 网页加载重试次数，0=不重试
    PERFERENCES = {
        "profile": {
            "content_settings": {
                "exceptions": {
                    "keyboard_lock": {  # 允许 keyboard_lock 权限
                        "https://sr.mihoyo.com:443,*": {"setting": 1}
                    },
                    "clipboard": {   # 允许剪贴板读取权限
                        "https://sr.mihoyo.com:443,*": {"setting": 1}
                    }
                }
            }
        }
    }

    def __init__(self, cfg: Config, logger: Logger):
        super().__init__(script_path=cfg.script_path, logger=logger)
        self.driver = None
        self._webkit_session = None
        self.cfg = cfg
        self.logger = logger
        self._headless_override = None
        self._preserve_browser_on_exit = True
        self._queue_deadline = None
        self._entry_request = None

        self._last_interruption_check_time = 0.0
        self._last_keep_playing_time: float | None = None

        # 二维码登录通知限流（避免夜间定时任务反复刷屏）
        self._qr_notify_sent_count = 0
        self._qr_notify_max_count = 3
        self._qr_notify_last_link = ""
        self._qr_notify_last_sent_ts = 0.0
        self._qr_notify_min_interval_sec = 60

    def _is_webkit_mode(self) -> bool:
        return getattr(getattr(self, "cfg", None), "browser_type", None) == "webkit"

    def _get_webkit_session(self):
        session = getattr(self, "_webkit_session", None)
        if session is None:
            from module.game.cloud_webkit import WebKitCloudSession
            session = WebKitCloudSession(self)
            self._webkit_session = session
        return session

    def _get_active_webkit_session(self):
        session = getattr(self, "_webkit_session", None)
        if session is not None and session.is_connected():
            return session
        if self._is_webkit_mode():
            return self._get_webkit_session()
        return None

    def _use_webkit(self) -> bool:
        session = getattr(self, "_webkit_session", None)
        if session is not None and session.is_connected():
            return True
        return self._is_webkit_mode()

    def _ensure_exit_cleanup_registered(self) -> None:
        if not self._exit_cleanup_registered:
            atexit.register(self._clean_at_exit)
            self._exit_cleanup_registered = True

    def session_identity(self):
        """返回当前活跃云游戏会话的稳定标识（Selenium 或 macOS WebKit），未连接时返回 None。"""
        session = getattr(self, "_webkit_session", None)
        if session is not None and session.is_connected():
            client = getattr(session, "client", None)
            if client is not None:
                return (
                    "cloud",
                    "webkit",
                    id(client),
                    getattr(client, "pid", None),
                    getattr(client, "port", None),
                    getattr(client, "token", None),
                )
            return ("cloud", "webkit", id(session))
        driver = getattr(self, "driver", None)
        if driver is not None:
            return ("cloud", id(driver))
        return None

    def is_session_active(self) -> bool:
        """返回当前是否持有活跃的云游戏浏览器会话（Selenium 或 macOS WebKit）。"""
        return self.session_identity() is not None

    def dismiss_web_overlays(self) -> bool:
        """清理覆盖在云游戏视频层上的网页 DOM 弹窗（WebKit 生效，其他模式为安全空操作）。"""
        session = getattr(self, "_webkit_session", None)
        if session is not None and session.is_connected():
            return session.dismiss_web_overlays()
        return False

    def _wait_game_page_loaded(self, timeout=30) -> None:
        """等待云崩铁网页加载出来，这里以背景图是否加载出来为准"""
        if not self.driver:
            return

        def background_loaded(driver):
            pause_ctl.checkpoint()
            return driver.execute_script("""
                const img = document.querySelector('#app > div.home-wrapper > picture > img');
                if (!img) return false;
                return img && img.complete && img.naturalWidth > 0;
            """)

        for retry in range(self.MAX_RETRIES + 1):
            pause_ctl.checkpoint()
            if retry > 0:
                self.log_warning(f"页面加载超时，正在刷新重试... ({retry}/{self.MAX_RETRIES})")
                self.driver.refresh()
            try:
                WebDriverWait(self.driver, timeout).until(background_loaded)
                return
            except TimeoutException:
                pass

        raise ConnectionError("页面加载失败，多次刷新无效。")

    def _confirm_viewport_resolution(self) -> None:
        """
        设置网页分辨率大小
        """
        self.driver.execute_cdp_cmd("Emulation.setDeviceMetricsOverride", {
            "width": 1920,
            "height": 1080,
            "deviceScaleFactor": 1,
            "mobile": False
        })

    def _configure_pointer_lock(self, headless: bool) -> None:
        """无窗口运行时禁止网页锁定系统鼠标指针。"""
        if not headless or not self.driver:
            return

        try:
            self.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {
                "source": self.DISABLE_POINTER_LOCK_SCRIPT,
                "runImmediately": True,
            })
            self.log_debug("无窗口模式已禁用 Pointer Lock")
        except Exception as e:
            self.log_warning(f"无窗口模式禁用 Pointer Lock 失败: {e}")

    def _prepare_browser_and_driver(self, browser_type: str, integrated: bool) -> tuple[str, str]:
        browser_root = os.path.abspath(self.BROWSER_INSTALL_PATH)
        self.user_profile_path = os.path.join(paths.browser_profile_dir(browser_root), self.cfg.browser_type.capitalize())
        # 判断环境变量 MARCH7TH_BROWSER_PATH 和 MARCH7TH_DRIVER_PATH，同时存在时优先使用
        env_browser_path = os.environ.get("MARCH7TH_BROWSER_PATH")
        env_driver_path = os.environ.get("MARCH7TH_DRIVER_PATH")
        if env_browser_path and env_driver_path:
            self.log_debug("检测到环境变量 MARCH7TH_BROWSER_PATH 和 MARCH7TH_DRIVER_PATH，优先使用指定路径")
            self.log_debug(f"browser_path = {env_browser_path}")
            self.log_debug(f"driver_path = {env_driver_path}")
            return env_browser_path, env_driver_path

        # 输出平台信息
        platform_dir = self._get_platform_dir()
        self.log_debug(f"检测到系统平台: {platform.system()} {platform.machine()}, 使用目录: {platform_dir}")

        if integrated:
            browser_path = self._get_integrated_browser_path(browser_root)
            driver_path = self._get_integrated_driver_path(browser_root)
            if not os.path.exists(browser_path) or not os.path.exists(driver_path):
                os.makedirs(browser_root, exist_ok=True)
                mirror_error: Exception | None = None
                if getattr(self.cfg, "browser_download_use_mirror", False):
                    mirror_urls = getattr(self.cfg, "browser_mirror_urls", None)
                    chrome_mirror = browser_mirror.normalize_mirror_url(mirror_urls, "chrome")
                    driver_mirror = browser_mirror.normalize_mirror_url(mirror_urls, "chromedriver")
                    self.log_info(
                        f"正在使用镜像源直链下载，浏览器镜像源：{chrome_mirror}，驱动镜像源：{driver_mirror}"
                    )
                    try:
                        browser_path, driver_path = browser_mirror.ensure_integrated_browser_and_driver(
                            browser_root=browser_root,
                            version=self.INTEGRATED_BROWSER_VERSION,
                            platform_dir=platform_dir,
                            mirror_urls=mirror_urls,
                            logger=self.logger,
                        )
                    except RunStopRequested:
                        raise
                    except browser_mirror.MirrorDownloadError as e:
                        mirror_error = e
                        self.log_warning(f"镜像源直链下载失败（{e}），将回退到官方源重试...")

                if not os.path.exists(browser_path) or not os.path.exists(driver_path):
                    args = ["--browser", browser_type,
                            "--cache-path", browser_root,
                            "--browser-version", self.INTEGRATED_BROWSER_VERSION,
                            "--force-browser-download",
                            "--skip-driver-in-path",
                            "--skip-browser-in-path",
                            "--avoid-stats"]
                    try:
                        self.log_info("正在下载浏览器和驱动...")
                        SeleniumManager().binary_paths(args)
                    except WebDriverException as e:
                        if mirror_error is not None:
                            raise RuntimeError(
                                f"浏览器和驱动下载失败（镜像源：{mirror_error}；官方源回退：{e}）"
                            ) from e
                        raise RuntimeError(f"浏览器和驱动下载失败：{e}") from e
        else:
            # 尝试在本地查找浏览器
            os.makedirs(browser_root, exist_ok=True)
            mirror_result: tuple[str, str] | None = None
            mirror_error = None
            if getattr(self.cfg, "browser_download_use_mirror", False) and browser_type in ("chrome", "edge"):
                mirror_urls = getattr(self.cfg, "browser_mirror_urls", None)
                try:
                    mirror_result = browser_mirror.ensure_local_browser_driver(
                        browser_type=browser_type,
                        browser_root=browser_root,
                        platform_dir=platform_dir,
                        mirror_urls=mirror_urls,
                        logger=self.logger,
                    )
                except RunStopRequested:
                    raise
                except browser_mirror.MirrorDownloadError as e:
                    mirror_error = e
                    self.log_warning(f"镜像源直链准备 {browser_type} 驱动失败（{e}），将回退到官方源重试...")

            if mirror_result is not None:
                browser_path, driver_path = mirror_result
            else:
                args = ["--browser", browser_type,
                        "--cache-path", browser_root,
                        "--avoid-browser-download",
                        "--skip-driver-in-path",
                        "--avoid-stats"]
                try:
                    result = SeleniumManager().binary_paths(args)
                except WebDriverException as e:
                    if mirror_error is not None:
                        raise RuntimeError(
                            f"查找 {browser_type} 浏览器或下载驱动出错（镜像源：{mirror_error}；官方源回退：{e}）"
                        ) from e
                    raise RuntimeError(f"查找 {browser_type} 浏览器出错：{e}") from e
                browser_path = result["browser_path"]
                driver_path = result["driver_path"]
        self.log_debug(f"browser_path = {browser_path}")
        self.log_debug(f"driver_path = {driver_path}")
        return browser_path, driver_path

    @staticmethod
    def _get_port_bind_error(port: int) -> OSError | None:
        """检查端口是否可绑定，返回原始错误供日志诊断"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', port))
            return None
        except OSError as e:
            return e

    @classmethod
    def _is_port_available(cls, port: int) -> bool:
        """检查端口是否可绑定（真实 bind 试探，TIME_WAIT 也会判不可用）"""
        return cls._get_port_bind_error(port) is None

    @staticmethod
    def _get_system_assigned_port() -> int:
        """请求操作系统分配可用端口，避免连续端口段被整体保留"""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(('127.0.0.1', 0))
                return s.getsockname()[1]
        except OSError as e:
            error_code = getattr(e, "winerror", None) or e.errno
            error_detail = f"错误码 {error_code}: {e}" if error_code is not None else str(e)
            raise RuntimeError(f"系统自动分配可用端口失败（{error_detail}）") from e

    @staticmethod
    def _get_debug_port_from_cmdline(proc) -> int | None:
        """从进程命令行解析 --remote-debugging-port 的真实端口"""
        try:
            for arg in proc.cmdline():
                if arg.startswith("--remote-debugging-port="):
                    return int(arg.split("=", 1)[1])
        except (psutil.Error, ValueError, IndexError):
            return None
        return None

    def _find_available_port(self, start_port: int, max_retry: int = 10) -> int:
        """优先递增查找可用端口，连续端口均不可用时由系统分配"""
        end_port = min(start_port + max_retry, 65536)
        for port in range(start_port, end_port):
            if self._is_port_available(port):
                return port
        port = self._get_system_assigned_port()
        self.log_warning(
            f"端口范围 {start_port}-{end_port - 1} 均不可用，"
            f"将使用系统分配的端口 {port}"
        )
        return port

    def _get_browser_arguments(self, headless) -> list[str]:
        args = [
            self.BROWSER_TAG,   # 标记浏览器是由脚本启动
            "--disable-infobars",   # 去掉提示 "Chrome测试版仅适用于自动测试。" 和 "浏览器正由自动测试软件控制。"
            "--lang=zh-CN",     # 浏览器语言中文
            "--log-level=3",    # 浏览器日志等级为error
            f"--force-device-scale-factor={float(self.cfg.browser_scale_factor)}",  # 设置缩放
            f"--app={self.GAME_URL}",   # 以应用模式启动
            "--disable-blink-features=AutomationControlled",  # 去除自动化痕迹，防止被人机验证
        ]
        if not headless:
            args += [
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
            ]
        if self.cfg.browser_persistent_enable:
            args += [
                f"--user-data-dir={self.user_profile_path}",   # UserProfile 路径
                "--profile-directory=Default",            # UserProfile 名称
            ]
        if headless:
            args += [
                "--headless=new",  # 无窗口模式
                "--mute-audio",    # 后台静音
            ]

        if self.cfg.cloud_game_fullscreen_enable and not headless:
            args.append("--start-fullscreen")  # 全屏启动
        args.extend(self.cfg.browser_launch_argument)  # 用户自定义参数
        return args

    def _connect_or_create_browser(self, headless=False, *, connect_only=False, preserve_existing=False) -> bool:
        """连接或创建小助手的浏览器，返回是否连接了已有浏览器。"""
        keep_existing = connect_only or preserve_existing
        existing = self.get_m7a_browsers() if connect_only else []
        if connect_only and not existing:
            raise ConnectionError("未检测到正在运行的云游戏浏览器，请先启动游戏")

        browser_type = "chrome" if self.cfg.browser_type in ["integrated", "chrome"] else "edge" if self.cfg.browser_type == "edge" else "chromium"
        integrated = self.cfg.browser_type == "integrated"
        first_run = False
        browser_path, driver_path = self._prepare_browser_and_driver(browser_type, integrated)
        pause_ctl.checkpoint()
        if preserve_existing:
            existing = self.get_m7a_browsers()
        if existing:
            # 当前浏览器可能使用了临时窗口模式，连接时遵循实际进程。
            headless = "--headless=new" in existing[0].cmdline()
            self._headless_override = headless

        # 端口可用性检测：若配置端口被占，递增找一个空闲端口
        try:
            configured_port = int(self.cfg.browser_debug_port)
        except (TypeError, ValueError):
            raise RuntimeError(f"browser_debug_port 配置无效: {self.cfg.browser_debug_port!r}")
        if not 1 <= configured_port <= 65535:
            raise RuntimeError(f"browser_debug_port 超出有效范围: {configured_port}")
        actual_port = configured_port
        bind_error = None if existing else self._get_port_bind_error(configured_port)
        if bind_error is not None:
            self.log_warning(
                f"端口 {configured_port} 无法绑定（{bind_error}），正在查找可用端口..."
            )
            actual_port = self._find_available_port(configured_port)
            self.log_info(f"将使用端口 {actual_port} 启动浏览器")

        if not os.path.exists(self.user_profile_path):
            first_run = True

        if browser_type == "chrome":
            options = ChromeOptions()
            service = ChromeService(executable_path=driver_path, log_path=os.devnull)
            webdriver_type = webdriver.Chrome
        elif browser_type == "edge":
            options = EdgeOptions()
            service = EdgeService(executable_path=driver_path, log_path=os.devnull)
            webdriver_type = webdriver.Edge
        else:  # chromium
            options = ChromiumOptions()
            service = ChromiumService(executable_path=driver_path, log_path=os.devnull)
            webdriver_type = webdriver.Chrome
        # 记录 driver 可执行路径和 service，以便后续清理 chromedriver 进程
        self.driver_path = driver_path
        self._webdriver_service = service
        # 记录 driver pid
        try:
            self._driver_pid = self.driver.service.process.pid
        except AttributeError:
            self._driver_pid = None

        if not self._exit_cleanup_registered:
            atexit.register(self._clean_at_exit)
            self._exit_cleanup_registered = True

        # 关掉 headless 不匹配的浏览器，防止端口冲突
        if not keep_existing:
            self._preserve_browser_on_exit = False
            if self.close_all_m7a_browser(headless=not headless):
                self.log_info(f"已关闭正在运行的{'前台' if headless else '后台'}浏览器")
            existing = self.get_m7a_browsers(headless=headless)
        if existing:
            # 从进程命令行解析真实调试端口（首次启动可能已回退到其它端口）
            reconnect_port = self._get_debug_port_from_cmdline(existing[0]) or configured_port
            try:
                options.debugger_address = f"127.0.0.1:{reconnect_port}"
                pause_ctl.checkpoint()
                self.driver = webdriver_type(service=service, options=options)
                pause_ctl.checkpoint()
                self._configure_pointer_lock(headless)
                result = self.driver.execute_cdp_cmd("Runtime.evaluate", {
                    "expression": "!!window[Symbol.for('March7thAssistant.relativeMouse')]",
                    "returnByValue": True,
                })
                self._relative_mouse_active = result.get("result", {}).get("value") is True
                self.log_info("已连接到现有浏览器")
                return True
            except Exception:
                if keep_existing:
                    raise
                self.log_info("连接现有浏览器失败")
                self.close_all_m7a_browser()
                # 重连失败后重建 options，避免 debugger_address 残留导致 Selenium 尝试重连而非启动新浏览器
                if browser_type == "chrome":
                    options = ChromeOptions()
                elif browser_type == "edge":
                    options = EdgeOptions()
                else:
                    options = ChromiumOptions()

        self.log_info(f"正在启动 {browser_type} 浏览器")
        options.binary_location = browser_path
        options.add_experimental_option("prefs", self.PERFERENCES)  # 允许云游戏权限权限

        self.log_debug(f"启动参数： {self._get_browser_arguments(headless=headless)}")
        # 设置浏览器启动参数
        for arg in self._get_browser_arguments(headless=headless):
            options.add_argument(arg)
        options.add_argument(f"--remote-debugging-port={actual_port}")
        if integrated or is_docker_started():  # 修复 Windows 部分情况下启动 Chrome 报错
            options.add_argument("--no-sandbox")

        # 清理失效的断链 (Broken Symlinks) 防止浏览器无法启动
        if is_docker_started():
            singleton_files = ["SingletonCookie", "SingletonLock", "SingletonSocket"]
            for filename in singleton_files:
                file_path = os.path.join(self.user_profile_path, filename)
                try:
                    # 逻辑：是一个链接，但指向的目标不存在
                    if os.path.islink(file_path) and not os.path.exists(file_path):
                        os.remove(file_path)
                        self.log_debug(f"已清理断开的软链接: {file_path}")
                except Exception as e:
                    self.log_warning(f"处理残留链接失败: {file_path}, 错误: {e}")

        try:
            self.log_debug("启动浏览器中...")
            pause_ctl.checkpoint()
            self.driver = webdriver_type(service=service, options=options)
            self.log_debug("浏览器启动成功")
        except SessionNotCreatedException as e:
            self.log_error(f"浏览器启动失败: {e}")
            # 清理残留文件，防止浏览器无法启动
            if is_docker_started():
                singleton_files = ["SingletonCookie", "SingletonLock", "SingletonSocket"]
                for filename in singleton_files:
                    file_path = os.path.join(self.user_profile_path, filename)
                    try:
                        if os.path.lexists(file_path):
                            os.remove(file_path)
                            self.log_debug(f"已删除残留文件: {file_path}")
                    except Exception as e:
                        self.log_warning(f"删除残留文件失败: {file_path}, 错误: {e}")
            self.log_error("如果设置了浏览器启动参数，请去掉所有浏览器启动参数后重试")
            self.log_error("如果仍然存在问题，请更换浏览器重试")
            raise RuntimeError("浏览器启动失败")
        except Exception as e:
            self.log_error(f"浏览器启动失败: {e}")
            raise RuntimeError("浏览器启动失败")

        pause_ctl.checkpoint()
        self._configure_pointer_lock(headless)
        if not self.cfg.cloud_game_fullscreen_enable:
            self.driver.set_window_size(1920, 1120)
        if first_run or not self.cfg.browser_persistent_enable:
            self._load_initial_local_storage()
        if game_option_enabled(self.cfg, "auto_battle_detect_enable"):
            self.change_auto_battle(True)
        if self.cfg.browser_dump_cookies_enable:
            self._load_cookies()
        pause_ctl.checkpoint()
        self._refresh_page()
        return False

    def _restart_browser(self, headless=False) -> None:
        """重启浏览器"""
        self.stop_game()
        self._connect_or_create_browser(headless=headless)

    def _load_initial_local_storage(self) -> bool:
        """加载初始配置，去除初始引导，免责协议等弹窗"""

        try:
            with open(paths.resource_dir() / "assets/config/initial_local_storage.json", "r", encoding="utf-8") as f:
                data = json.load(f)

            # settings = json.loads(data["clgm_web_app_settings_hkrpg_cn"])
            # settings["videoMode"] = self.cfg.cloud_game_smooth_first_enable if 1 else 0
            # data["clgm_web_app_settings_hkrpg_cn"] = json.dumps(settings)

            # client_config = json.loads(data["clgm_web_app_client_store_config_hkrpg_cn"])
            # client_config["speedLimitGearId"] = self.cfg.cloud_game_video_quality
            # client_config["fabPosition"]["x"] = self.cfg.cloud_game_fab_pos_x
            # client_config["fabPosition"]["y"] = self.cfg.cloud_game_fab_pos_y
            # client_config["showGameStatBar"] = self.cfg.cloud_game_status_bar_enable
            # client_config["gameStatBarType"] = self.cfg.cloud_game_status_bar_type
            # client_config["volume"] = self.cfg.browser_headless_enable if 0 else 1
            # data["clgm_web_app_client_store_config_hkrpg_cn"] = json.dumps(client_config)

            # 注入浏览器
            for key, value in data.items():
                self.driver.execute_script(
                    "window.localStorage.setItem(arguments[0], arguments[1]);",
                    key,
                    value,
                )
            self.log_info("加载初始配置成功")
            return True
        except Exception as e:
            self.log_error(f"加载初始配置失败 {e}")
            return False

    def _save_cookies(self) -> bool:
        """保存 Cookies （Debug only）"""
        if not self.driver:
            return
        try:
            cookies_json = json.dumps(self.driver.get_cookies(), ensure_ascii=False, indent=4)
            os.makedirs(os.path.dirname(os.path.abspath(self.COOKIE_PATH)), exist_ok=True)
            with open(self.COOKIE_PATH, "wb") as f:
                # f.write(wdp_encrypt(cookies_json.encode()))
                f.write(cookies_json.encode())
            self.log_info("登录信息保存成功。")
        except Exception as e:
            self.log_error(f"保存 cookies 失败: {e}")

    def _load_cookies(self) -> bool:
        """加载 Cookies （Debug only）"""
        if not self.driver:
            return False
        try:
            with open(self.COOKIE_PATH, "rb") as f:
                # cookies = json.loads(wdp_decrypt(f.read()).decode())
                cookies = json.loads(f.read().decode())

            for cookie in cookies:
                try:
                    self.driver.add_cookie(cookie)
                except Exception:
                    pass  # 忽略无效 cookie

            self.driver.refresh()
            self.log_info("登录信息加载成功。")
            return True
        except FileNotFoundError:
            self.log_info("cookies 文件不存在。")
            return False
        except Exception as e:
            self.log_error(f"加载 cookies 失败: {e}")
            return False

    def _refresh_page(self) -> None:
        if self.driver:
            self.driver.refresh()
            self._wait_game_page_loaded()

    def _get_remaining_playtime(self) -> tuple[int | None, int | None]:
        """
        获取云游戏剩余时长（分钟），返回 (付费时长, 免费时长)。
        若两者均无法识别则返回 (None, None)。
        """
        if not self.driver:
            return None, None
        try:
            paid_selector = "#app > div.home-wrapper > div.welcome > div.welcome-wrapper > div > div.wel-card__content > div.wel-card__content--wallet > div.wallet-item.coin > div.left > span:nth-child(1) > span.left__value > span:nth-child(1)"
            free_selector = "#app > div.home-wrapper > div.welcome > div.welcome-wrapper > div > div.wel-card__content > div.wel-card__content--wallet > div.wallet-item.ft > div.left > span > span:nth-child(2)"
            paid_els = self.driver.find_elements(By.CSS_SELECTOR, paid_selector)
            free_els = self.driver.find_elements(By.CSS_SELECTOR, free_selector)
            paid_text = paid_els[0].text.strip() if paid_els else None
            free_text = free_els[0].text.strip() if free_els else None
            paid = int(paid_text) if paid_text and paid_text.isdigit() else None
            free = int(free_text) if free_text and free_text.isdigit() else None
            return paid, free
        except StaleElementReferenceException:
            self.log_debug("获取剩余时长失败: 页面元素已更新，将重试")
            return None, None
        except Exception as e:
            self.log_debug(f"获取剩余时长失败: {e}")
            return None, None

    def _check_login(self, timeout=5) -> bool | None:
        """检查是否已经登录；无法确认登录状态时返回 None"""
        driver = self.driver
        if driver is None:
            raise ConnectionError("云游戏浏览器未连接")

        markers = (
            (True, By.CSS_SELECTOR, "div.user-aid.wel-card__aid, .game-player, [class*='waiting-in-queue']"),
            (False, By.ID, "mihoyo-login-platform-iframe"),
        )
        deadline = time.monotonic() + timeout
        client_config = driver.command_executor._client_config
        previous_timeout = client_config.timeout
        probe_timeout = min(previous_timeout, 3) if previous_timeout is not None else 3
        try:
            while True:
                for logged_in, by, selector in markers:
                    pause_ctl.checkpoint()
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return None
                    client_config.timeout = min(probe_timeout, remaining)
                    try:
                        elements = driver.find_elements(by, selector)
                    except (TimeoutException, TransportTimeoutError):
                        break
                    if elements and time.monotonic() < deadline:
                        return logged_in
                time.sleep(max(0, min(0.5, deadline - time.monotonic())))
        finally:
            client_config.timeout = previous_timeout

    def _get_login_timeout_seconds(self) -> int:
        try:
            timeout_minutes = int(self.cfg.get_value("cloud_game_login_timeout", 10))
        except (TypeError, ValueError):
            timeout_minutes = 10
        return max(1, timeout_minutes) * 60

    def _abort_login_timeout(self, timeout_seconds: int) -> None:
        timeout_minutes = timeout_seconds // 60
        message = f"等待云游戏登录超时（{timeout_minutes} 分钟），停止运行"
        from utils.runs import publish_progress
        publish_progress(login_required="cloud")
        self.log_error(message)
        self.stop_game()
        raise CloudGameLoginTimeoutError(message)

    def _check_login_timeout(self, deadline: float, timeout_seconds: int) -> None:
        pause_ctl.check_stop()
        if time.monotonic() >= deadline:
            self._abort_login_timeout(timeout_seconds)

    def _read_entry_state(self, *, timeout: float | None = None) -> str | None:
        pause_ctl.checkpoint()
        if not self.driver:
            return None
        probe_timeout = self.ENTRY_STATE_PROBE_TIMEOUT if timeout is None else float(timeout)
        if probe_timeout <= 0:
            raise CloudGameProbeUnready("云游戏入口状态读取超时")
        client_config = self.driver.command_executor._client_config
        previous_timeout = client_config.timeout
        client_config.timeout = (
            min(previous_timeout, probe_timeout) if previous_timeout is not None else probe_timeout
        )
        try:
            return self.driver.execute_script(self._ENTRY_STATE_SCRIPT + "return entryState();")
        except (TransportTimeoutError, TimeoutException) as error:
            raise CloudGameProbeUnready("云游戏入口状态读取超时") from error
        finally:
            client_config.timeout = previous_timeout

    def _can_continue_queue_selection(self) -> bool:
        return self._entry_request == "sent" and self._queue_deadline is not None

    def startup_entry(self, *, disconnected=False) -> str | None:
        if self._use_webkit():
            return self._get_webkit_session().startup_entry(disconnected=disconnected)
        # 已尝试入场或看到过队列时，回到大厅的瞬间无法证明原请求没有生效。
        entry_pending = self._entry_request is not None or self._queue_deadline is not None
        if not disconnected and not entry_pending and not self._preserve_browser_on_exit:
            return "enter"
        state = self._read_entry_state()
        if state in self.ENTRY_WAIT_STATES:
            if self._entry_request == "sent":
                self._entry_request = "pending"
            return "resume_queue"
        if state == "select_queue" and self._can_continue_queue_selection():
            return "resume_queue"
        if disconnected:
            return "signed_in_lobby" if not entry_pending and state == "signed_in_lobby" else None
        if not entry_pending and state in self.LOBBY_STATES | {"login", "select_queue"}:
            return "enter"
        return None

    def _click_lobby_button(self, button, *, signed_in_lobby_only):
        if not signed_in_lobby_only:
            self.driver.execute_script("arguments[0].click();", button)
            return True
        # 暂停恢复或 DOM 更新可能使旧大厅失效。重入时在浏览器内确认页面和派发输入。
        return self.driver.execute_script(self._ENTRY_STATE_SCRIPT + """
            const state = entryState();
            if (state === "game_running" || state === "game_loading") return state;
            const button = arguments[0];
            if (state !== "signed_in_lobby" || !button.isConnected || !visible(button)) return false;
            button.click();
            return true;
        """, button)

    def _click_enter_game(self, timeout=5, *, signed_in_lobby_only=False) -> bool | str:
        """
        点击‘进入游戏’按钮。
        """
        pause_ctl.checkpoint()
        if not self.driver:
            return False

        lobby_states = {"signed_in_lobby"} if signed_in_lobby_only else self.LOBBY_STATES
        guide_close_selector = "div.guide-close-btn__x"
        enter_button_selector = "div.wel-card__content--start"
        try:
            if self._read_entry_state() in lobby_states:
                guide_close_btn = self.driver.find_elements(By.CSS_SELECTOR, guide_close_selector)
                if guide_close_btn and self._read_entry_state() in lobby_states:
                    # 先关闭 “保存网页地址，下次可一键游玩” 引导弹窗，避免遮挡后续游戏画面。
                    pause_ctl.checkpoint()
                    self._click_lobby_button(guide_close_btn[0], signed_in_lobby_only=signed_in_lobby_only)
            enter_visible = EC.visibility_of_element_located((By.CSS_SELECTOR, enter_button_selector))

            def find_enter_button(driver):
                pause_ctl.checkpoint()
                state = self._read_entry_state()
                if state in self.QUEUE_STATES:
                    return state
                if state in lobby_states:
                    return enter_visible(driver)
                return False

            enter_button = WebDriverWait(
                self.driver, timeout, ignored_exceptions=(CloudGameProbeUnready,)
            ).until(find_enter_button)
            state = enter_button if isinstance(enter_button, str) else self._read_entry_state()
            if state in self.QUEUE_STATES:
                if state == "game_loading" or (signed_in_lobby_only and state == "game_running"):
                    return state
                return False
            if state not in lobby_states:
                raise CloudGameProbeUnready("点击进入前无法确认仍在云游戏大厅")
            pause_ctl.checkpoint()
            self._entry_request = "pending"
            try:
                dispatched = self._click_lobby_button(enter_button, signed_in_lobby_only=signed_in_lobby_only)
            except StaleElementReferenceException:
                # WebDriver 无法解析旧按钮时未执行脚本，可以用新画面重试。
                self._entry_request = None
                raise
            if dispatched is True:
                self._entry_request = "sent"
                self._queue_deadline = None
                return True
            self._entry_request = None
            if dispatched in ("game_running", "game_loading"):
                return dispatched
            raise CloudGameProbeUnready("点击进入时已离开已登录的云游戏大厅")
        except Exception as e:
            self.log_error(f"点击进入游戏按钮游戏异常: {e}")
            raise e

    def _wait_game_canvas_ready(self, timeout=30) -> bool:
        """等待游戏画面 canvas/video 元素出现且尺寸就绪"""
        try:
            WebDriverWait(self.driver, timeout).until(
                lambda d: d.execute_script("""
                    var el = document.querySelector('.game-player__video');
                    if (!el) return false;
                    var w = el.width || el.videoWidth || el.clientWidth;
                    var h = el.height || el.videoHeight || el.clientHeight;
                    return w > 0 && h > 0;
                """)
            )
            self.log_info("游戏画面已加载")
            return True
        except TimeoutException:
            self.log_warning("等待游戏画面加载超时，继续尝试")
            return False

    def reset_queue_wait(self) -> None:
        self._queue_deadline = None
        self._entry_request = None
        self._paid_time = 0
        self._last_keep_playing_time = None
        session = getattr(self, "_webkit_session", None)
        if session is not None:
            session.reset_queue_wait()

    def _read_queue_wait_time(self, *, timeout: float) -> str | None:
        pause_ctl.checkpoint()
        if not self.driver or timeout <= 0:
            return None
        client_config = self.driver.command_executor._client_config
        previous_timeout = client_config.timeout
        client_config.timeout = min(previous_timeout, timeout) if previous_timeout is not None else timeout
        try:
            return self.driver.execute_script("""
                // 方式1: "预估排队时间30分钟以上，建议开拓者错峰进行游戏~"
                var timeHide = document.querySelector('.time-hide__text');
                if (timeHide && timeHide.textContent) {
                    return timeHide.textContent.trim();
                }
                // 方式2: "预计等待时间 10~20 分钟"
                var singleRow = document.querySelector('.single-row');
                if (singleRow) {
                    var valEl = singleRow.querySelector('.single-row__val');
                    if (valEl && valEl.textContent) {
                        return '预计等待时间: ' + valEl.textContent.replace(/\\s+/g, '').trim();
                    }
                }
                return null;
            """)
        except (TransportTimeoutError, TimeoutException, WebDriverException) as error:
            self.log_debug(f"读取云游戏预计等待时间失败（忽略，继续等待排队）: {error}")
            return None
        finally:
            client_config.timeout = previous_timeout

    def _wait_in_queue(self, timeout=600, *, resume_queue=False, waiting_state=None) -> bool:
        """在同一等待期限内排队、加载并等待播放器出现。timeout 为 None 或 <= 0 表示无限制排队。"""
        if self._queue_deadline is None:
            self._queue_deadline = math.inf if (timeout is None or timeout <= 0) else time.monotonic() + timeout

        queue_states = self.QUEUE_STATES - {"select_queue"} if resume_queue else self.QUEUE_STATES

        def remaining_queue_time():
            pause_ctl.checkpoint()
            remaining = self._queue_deadline - time.monotonic()
            if remaining <= 0:
                raise CloudGameQueueTimeoutError("云游戏排队已达到等待时限")
            return remaining

        def read_queue_state(*, max_probe_timeout=None):
            remaining = remaining_queue_time()
            probe_timeout = min(self.QUEUE_STATE_PROBE_TIMEOUT, remaining)
            if max_probe_timeout is not None:
                probe_timeout = min(probe_timeout, max_probe_timeout)
            state = self._read_entry_state(timeout=probe_timeout)
            remaining_queue_time()
            return state

        def queue_status(_):
            state = read_queue_state()
            return state if state in queue_states else None

        def wait_for_queue_status(wait_timeout):
            started_at = time.monotonic()
            wait_limit = started_at + min(wait_timeout, remaining_queue_time())
            last_state = None
            last_probe_error = None
            probe_timeout_logged = False
            while True:
                remaining_queue_time()
                remaining_wait = wait_limit - time.monotonic()
                if remaining_wait <= 0:
                    break
                try:
                    state = read_queue_state(max_probe_timeout=remaining_wait)
                except CloudGameProbeUnready as error:
                    last_probe_error = error
                    remaining_queue_time()
                    remaining_wait = wait_limit - time.monotonic()
                    if remaining_wait <= 0:
                        break
                    if not probe_timeout_logged:
                        self.log_warning(f"读取云游戏入口状态短暂超时，继续等待页面就绪（上次状态：{last_state}）")
                        probe_timeout_logged = True
                    time.sleep(min(0.5, remaining_wait, remaining_queue_time()))
                    continue
                last_state = state
                last_probe_error = None
                if state in queue_states:
                    return state
                remaining_wait = wait_limit - time.monotonic()
                if remaining_wait <= 0:
                    break
                time.sleep(min(0.5, remaining_wait, remaining_queue_time()))

            elapsed = time.monotonic() - started_at
            if last_probe_error is not None:
                raise CloudGameProbeUnready(
                    f"云游戏入口状态读取持续超时（已等待 {elapsed:.1f} 秒，最后状态：{last_state}）"
                ) from last_probe_error
            raise TimeoutException(
                f"等待云游戏进入排队或加载界面超时（已等待 {elapsed:.1f} 秒，最后状态：{last_state}）"
            )

        try:
            # 已确认排队或加载时，接续等待播放器，期间不再选择队列。
            if waiting_state in self.ENTRY_WAIT_STATES:
                status = waiting_state
            else:
                status = wait_for_queue_status(self.QUEUE_ENTRY_WAIT_TIMEOUT)

            select_retries = 0
            while status == "select_queue":
                select_retries += 1
                if select_retries >= 5:
                    self.log_error("选择排队队列超时")
                    return False

                if self.cfg.cloud_game_use_paid_time and getattr(self, '_paid_time', 0) > 0:
                    self.log_info("检测到选择排队队列界面，配置开启了使用付费时间，选择快速队列")
                    queue_index = 0
                else:
                    if self.cfg.cloud_game_use_paid_time:
                        self.log_warning("当前账号付费时间不足，已切换为免费时间。")
                    self.log_info("检测到选择排队队列界面，选择普通队列")
                    queue_index = 1
                remaining_queue_time()
                if self._entry_request == "sent":
                    # 入场成功可以接续选队列，选择回执丢失后只观察队列或播放器。
                    self._entry_request = "pending"
                self.driver.execute_script("""
                    const dialog = Array.from(document.querySelectorAll("[aria-labelledby*='请选择排队队列'], .clg-coin-prior-choose-dialog"))
                        .find(el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible');
                    const items = dialog
                        ? Array.from(dialog.querySelectorAll(".coin-prior-choose-item, .coin-prior-choose-item-include-info"))
                        : [];
                    items[arguments[0]]?.click();
                """, queue_index)
                time.sleep(min(2, remaining_queue_time()))
                status = wait_for_queue_status(self.QUEUE_ENTRY_WAIT_TIMEOUT)

            if status in self.ENTRY_WAIT_STATES:
                if self._entry_request == "sent":
                    self._entry_request = "pending"
                if status == "in_queue":
                    self.log_info("正在排队...")
                loading_reported = False
                last_wait_time = None
                poll_interval = 5  # 每5秒检测一次
                consecutive_probe_timeouts = 0
                while status != "game_running":
                    if status == "game_loading" and not loading_reported:
                        self.log_info("检测到云游戏启动界面，等待播放器出现...")
                        loading_reported = True
                    elif status == "in_queue":
                        remaining_queue_time()
                        # 检测预计等待时间
                        wait_time = self._read_queue_wait_time(
                            timeout=min(self.ENTRY_STATE_PROBE_TIMEOUT, remaining_queue_time())
                        )
                        if wait_time and wait_time != last_wait_time:
                            self.log_info(f"当前状态: {wait_time}")
                            last_wait_time = wait_time
                    time.sleep(min(poll_interval, remaining_queue_time()))
                    try:
                        status = queue_status(self.driver)
                        consecutive_probe_timeouts = 0
                    except CloudGameProbeUnready as error:
                        remaining_queue_time()
                        consecutive_probe_timeouts += 1
                        if (
                            getattr(self, "_preserve_browser_on_exit", False)
                            or consecutive_probe_timeouts > self.QUEUE_LOOP_PROBE_MAX_FAILURES
                        ):
                            raise
                        self.log_warning(
                            f"排队/加载阶段读取云游戏状态超时，将继续重试"
                            f"（{consecutive_probe_timeouts}/{self.QUEUE_LOOP_PROBE_MAX_FAILURES}）：{error}"
                        )
                        status = None
                self.log_info("云游戏已启动，等待游戏画面加载...")
            else:
                self.log_info("游戏已启动，无需排队，等待游戏画面加载...")
            remaining_queue_time()
            self._wait_game_canvas_ready()
            return True
        except CloudGameQueueTimeoutError:
            raise
        except Exception as e:
            import traceback
            traceback.print_exc()
            self.log_error(f"等待排队异常: {e}")
            return False

    def _check_time_insufficient_dialog(self) -> bool:
        """检测时长不足弹窗"""
        if not self.driver:
            return False
        try:
            dialogs = self.driver.find_elements(By.CSS_SELECTOR, "[aria-labelledby='温馨提示']")
            for dialog in dialogs:
                is_displayed = getattr(dialog, "is_displayed", None)
                if callable(is_displayed) and not is_displayed():
                    continue
                content = getattr(dialog, "text", "") or ""
                if "是否使用星云币时长进入游戏" in content or "使用星云币时长进入游戏" in content:
                    continue
                if "星云币时长不足" in content or "无法消耗免费时长" in content:
                    return True
            return False
        except Exception:
            return False

    def check_cloud_game_interruptions(self) -> None:
        """检测云游戏中的中断弹窗（时长不足等），检测到则推送通知并中断运行"""
        if self._use_webkit():
            self._get_webkit_session().check_cloud_game_interruptions()
            return
        if not self.driver:
            return

        now = time.time()
        if now - self._last_interruption_check_time < 20:
            return
        self._last_interruption_check_time = now

        if self._check_time_insufficient_dialog():
            self.log_error("检测到付费时长耗尽弹窗，正在中断运行")
            from module.notification import notif
            from module.notification.notification import NotificationLevel
            notif.notify(
                content="云游戏付费时长已耗尽，无法继续游戏。请重新运行。",
                level=NotificationLevel.ERROR,
            )
            self.stop_game()
            raise CloudGamePaidTimeExhaustedError("云游戏付费时长已耗尽，游戏中断")

    def keep_playing(self, *, force: bool = False) -> bool:
        """通过官方云游戏控制通道节流发送保活信号，重置服务端长时间无操作计时。"""
        if self._use_webkit():
            return self._get_webkit_session().keep_playing(force=force)
        if not getattr(self, "driver", None):
            return False

        now = time.monotonic()
        last_sent = getattr(self, "_last_keep_playing_time", None)
        if not force and last_sent is not None and (now - last_sent) < self.KEEP_PLAYING_INTERVAL:
            return False
        self._last_keep_playing_time = now

        client_config = getattr(getattr(self.driver, "command_executor", None), "_client_config", None)
        previous_timeout = getattr(client_config, "timeout", None)
        restore_timeout = client_config is not None and isinstance(previous_timeout, (int, float))
        if restore_timeout:
            client_config.timeout = min(previous_timeout, 3.0)
        try:
            result = self.driver.execute_script(self._KEEP_PLAYING_SCRIPT)
        except RunStopRequested:
            raise
        except Exception as exc:
            self.log_debug(f"发送云游戏保活信号失败（可忽略）：{exc}")
            return False
        finally:
            if restore_timeout:
                client_config.timeout = previous_timeout

        if isinstance(result, dict):
            if result.get("sent") is True:
                self.log_debug(f"已发送云游戏控制通道保活信号（via={result.get('via')}）")
                return True
            if result.get("ok") is False:
                self.log_debug(f"云游戏控制通道保活返回异常（可忽略）：{result.get('error')}")
        return False

    def _clean_at_exit(self) -> None:
        """关闭本次启动模式对应的后台浏览器，独立接管只释放驱动。"""
        session = getattr(self, "_webkit_session", None)
        if self._preserve_browser_on_exit:
            self._release_attached_driver()
            if session is not None:
                session.release_attached_client()
            return
        if session is not None and session.close_all_m7a_hosts(headless=True, stop_cloud_game=True):
            self.log_info("已关闭所有后台内置浏览器")
        if self.close_all_m7a_browser(headless=True):
            self.log_info("已关闭所有后台浏览器")

    def download_intergrated_browser(self) -> bool:
        self._prepare_browser_and_driver(browser_type="chrome", integrated=True)

    def is_integrated_browser_downloaded(self) -> bool:
        """当前是否已经下载内置浏览器"""
        browser_root = os.path.abspath(self.BROWSER_INSTALL_PATH)
        return (
            os.path.exists(self._get_integrated_browser_path(browser_root))
            and os.path.exists(self._get_integrated_driver_path(browser_root))
        )

    def get_m7a_browsers(self, headless=None) -> list[psutil.Process]:
        """
        获取由小助手打开的浏览器
        headless: None 所有，True 仅 headless 无窗口浏览器，False 仅有窗口浏览器

        return 浏览器的 Process
        """
        if self._use_webkit():
            return self._get_webkit_session().get_m7a_hosts(headless=headless)
        browsers: list[psutil.Process] = []

        browser_names = {
            'chrome.exe', 'msedge.exe', 'chrome', 'msedge', 'google-chrome', 'google-chrome-stable',
            'google chrome', 'google chrome for testing', 'microsoft edge', 'chromium', 'chromium-browser',
        }
        browser_tag = self.BROWSER_TAG

        for path_attr in ('browser_path',):
            if hasattr(self, path_attr):
                p = getattr(self, path_attr)
                if p:
                    browser_names.add(os.path.basename(p).lower())

        env_path = os.environ.get('MARCH7TH_BROWSER_PATH')
        if env_path:
            browser_names.add(os.path.basename(env_path).lower())

        for proc in psutil.process_iter(['pid', 'name']):
            name = proc.info.get('name')
            if not name or name.lower() not in browser_names:
                continue

            try:
                cmdline = proc.cmdline()
            except psutil.Error:
                continue

            if browser_tag not in cmdline:
                continue

            if headless is not None:
                is_headless = "--headless=new" in cmdline
                if headless != is_headless:
                    continue

            browsers.append(proc)

        return browsers

    def close_all_m7a_browser(self, headless=None) -> list[psutil.Process]:
        """
        关闭所有由小助手打开的浏览器
        headless: None 所有，True 仅 headless 无窗口浏览器，False 仅 headful 有窗口浏览器

        return 被关闭浏览器的 Process
        """
        if self._use_webkit():
            return self._get_webkit_session().close_all_m7a_hosts(headless=headless)
        closed_proc = []
        for proc in self.get_m7a_browsers(headless=headless) or []:
            try:
                proc.terminate()
                closed_proc.append(proc)
            except Exception:
                pass

        # 也尝试关闭与当前 driver_path 对应的 chromedriver 进程
        closed = self._terminate_chromedriver_processes()
        if closed:
            closed_proc.extend(closed)
        return closed_proc

    def _terminate_chromedriver_processes(self) -> list[psutil.Process]:
        """单独清理 chromedriver 进程并返回被关闭的进程列表"""
        closed: list[psutil.Process] = []

        # 尝试通过记录的 pid 直接清理 driver
        if hasattr(self, '_driver_pid') and self._driver_pid:
            try:
                p = psutil.Process(self._driver_pid)
                p.terminate()
                closed.append(p)
                return closed
            except psutil.NoSuchProcess:
                pass

        try:
            chromedrivers: list[psutil.Process] = []

            # 只获取轻量字段，避免 ppid / exe 带来的性能问题
            for proc in psutil.process_iter(['pid', 'name']):
                name = proc.info.get('name')
                if name and name.lower() in ('chromedriver.exe', 'chromedriver', 'msedgedriver', 'msedgedriver.exe'):
                    chromedrivers.append(proc)

            current_pid = os.getpid()
            driver_path_norm = None
            if chromedrivers:
                if hasattr(self, 'driver_path'):
                    driver_path = self.driver_path
                else:
                    driver_path = None
                driver_path_norm = os.path.normcase(driver_path) if driver_path else None

            for proc in chromedrivers:
                try:
                    # 优先通过 exe 路径精确匹配
                    if driver_path_norm:
                        try:
                            exe_path = proc.exe()
                        except psutil.Error:
                            exe_path = None

                        if exe_path and os.path.normcase(exe_path) == driver_path_norm:
                            proc.terminate()
                            closed.append(proc)
                            # 已通过 exe 路径精确匹配并终止进程，无需再执行后续的父进程检查
                            continue

                    # 否则仅终止父进程是当前进程的 chromedriver
                    try:
                        if proc.ppid() == current_pid:
                            proc.terminate()
                            closed.append(proc)
                    except psutil.Error:
                        pass

                except psutil.Error:
                    continue
        except psutil.Error as e:
            self.log_error(f"清理 chromedriver 进程时发生 psutil 错误：{e}")

        return closed

    def try_dump_page(self, dump_dir=None) -> None:
        if self._use_webkit():
            self._get_webkit_session().try_dump_page(dump_dir=dump_dir)
            return
        if self.driver:
            dump_dir = dump_dir or paths.webdump_dir()
            os.makedirs(dump_dir, exist_ok=True)
            from datetime import datetime
            ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

            png_path = os.path.join(dump_dir, f"{ts}.png")
            self.driver.save_screenshot(png_path)

            html_path = os.path.join(dump_dir, f"{ts}.html")
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(self.driver.page_source)

            self.log_error(f"相关页面和截图已经保存到：{dump_dir}")

    def _switch_to_login_iframe(self) -> None:
        iframe = WebDriverWait(self.driver, 10).until(
            EC.presence_of_element_located((By.ID, "mihoyo-login-platform-iframe"))
        )
        self.driver.switch_to.frame(iframe)

    def _click_qr_login_button(self) -> None:
        qr_login_button = WebDriverWait(self.driver, 5).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, "div.qr-login-btn"))
        )
        try:
            pause_ctl.checkpoint()
            qr_login_button.click()
            time.sleep(0.5)
        except Exception as click_err:
            self.log_warning(f"点击二维码登录按钮失败: {click_err}")

    def _wait_and_get_qr_img(self):
        self.log_debug("等待二维码加载...")
        qr_img = WebDriverWait(self.driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, "img.qr-loaded"))
        )
        self.log_debug("二维码已加载")
        time.sleep(1)
        return qr_img

    def _save_qr_from_src(self, qr_img, qr_filename) -> None:
        """从元素的 src 保存二维码图片（支持 data URI 与 HTTP URL）。"""
        try:
            qr_src = qr_img.get_attribute("src")
            # data URI 形式
            if qr_src and qr_src.startswith("data:image"):
                b64_data = qr_src.split(",", 1)[1]
                img_bytes = base64.b64decode(b64_data)
                with open(qr_filename, "wb") as f:
                    f.write(img_bytes)
                return

            # 网络图片，使用 requests 下载
            if qr_src and qr_src.startswith("http"):
                resp = requests.get(qr_src, timeout=10)
                resp.raise_for_status()
                with open(qr_filename, "wb") as f:
                    f.write(resp.content)
                return

            # 其他情况回退为元素截图
            qr_img.screenshot(qr_filename)
        except Exception as e:
            self.log_warning(f"保存二维码失败，尝试截图保存: {e}")
            try:
                qr_img.screenshot(qr_filename)
            except Exception as err:
                self.log_error(f"保存二维码失败: {err}")
                raise

    def _save_qr_img(self, qr_img) -> str:
        import os
        # 将二维码保存到 logs 目录，方便 Docker 挂载访问
        os.makedirs(paths.logs_dir(), exist_ok=True)
        qr_filename = paths.qr_login_path()
        self._save_qr_from_src(qr_img, qr_filename)
        self.log_info("=" * 60)
        self.log_info("请使用手机米游社 APP 扫描二维码登录")
        self.log_info(f"二维码图片位置: {os.path.abspath(qr_filename)}")
        return qr_filename

    def _send_qr_notification(self, img_bytes: bytes, qr_link: str) -> bool:
        """通过已配置的通知渠道发送二维码图片

        支持所有启用图片发送的通知渠道（飞书、Telegram、企业微信等）
        并带有限流，避免二维码刷新时重复推送过多通知。
        """
        from module.notification import notif
        from module.notification.notification import NotificationLevel

        now_ts = time.time()

        # 达到上限后不再推送（直到本轮登录结束）
        if self._qr_notify_sent_count >= self._qr_notify_max_count:
            self.log_info(f"二维码登录通知已达上限（{self._qr_notify_max_count}次），本轮不再推送")
            return False

        # 短时间内同链接重复刷新，跳过推送
        if (
            qr_link
            and qr_link == self._qr_notify_last_link
            and (now_ts - self._qr_notify_last_sent_ts) < self._qr_notify_min_interval_sec
        ):
            self.log_debug("二维码链接短时间内重复，跳过本次通知")
            return False

        # 将图片字节转换为 BytesIO
        image_io = io.BytesIO(img_bytes)

        # 发送通知到所有已配置的渠道
        message = "请使用米游社APP扫描二维码登录\n\n链接：" + qr_link
        notif.notify(content=message, image=image_io, level=NotificationLevel.ALL)

        self._qr_notify_sent_count += 1
        self._qr_notify_last_link = qr_link or ""
        self._qr_notify_last_sent_ts = now_ts

        self.log_info(f"二维码登录通知已发送（{self._qr_notify_sent_count}/{self._qr_notify_max_count}）")
        return True

    def _decode_qr_from_element(self, qr_img, qr_filename: str) -> None:
        try:
            import base64
            import numpy as np
            import cv2

            qr_src = qr_img.get_attribute("src")
            img_bytes = None
            if qr_src and qr_src.startswith("data:image"):
                b64_data = qr_src.split(",", 1)[1]
                img_bytes = base64.b64decode(b64_data)
            else:
                with open(qr_filename, "rb") as f:
                    img_bytes = f.read()

            if not img_bytes:
                self.log_debug("二维码图片为空")
                return

            nparr = np.frombuffer(img_bytes, np.uint8)
            img = cv2.imdecode(nparr, cv2.IMREAD_GRAYSCALE)
            if img is None:
                self.log_debug("二维码图片解码失败")
                return

            # 手动补白边
            h, w = img.shape[:2]
            pad = max(10, min(h, w) // 10)  # 10% 尺寸，至少 10px

            img = cv2.copyMakeBorder(
                img,
                pad, pad, pad, pad,
                cv2.BORDER_CONSTANT,
                value=255  # 白色静区
            )

            detector = cv2.QRCodeDetector()
            data, points, _ = detector.detectAndDecode(img)

            if data:
                self.log_info("二维码内容：")
                self.log_info(data)
                self.log_info("提示：你也可以将该内容自行生成二维码后再扫码登录。")

                # 发送二维码登录通知
                try:
                    self._send_qr_notification(img_bytes, data)
                except Exception as e:
                    self.log_warning(f"发送二维码登录通知失败: {e}")
            else:
                self.log_debug("未能解析二维码内容。")

        except Exception as e:
            self.log_warning(f"解析二维码内容失败: {e}")

    def _wait_scan_success_with_refresh(self, qr_filename: str, login_deadline: float = None, timeout_seconds: int = None) -> None:
        import os
        check_interval = 2
        while True:
            pause_ctl.checkpoint()
            if login_deadline is not None and timeout_seconds is not None:
                self._check_login_timeout(login_deadline, timeout_seconds)

            # 成功
            if self.driver.find_elements(By.XPATH, "//*[contains(text(), '扫码成功')]"):
                try:
                    if os.path.exists(qr_filename):
                        os.remove(qr_filename)
                        self.log_debug(f"已删除二维码图片: {os.path.abspath(qr_filename)}")
                except Exception as del_err:
                    self.log_warning(f"删除二维码图片失败: {del_err}")
                self.log_info("扫码成功！请在手机上点击【确认登录】")
                break

            # 过期刷新
            expired_elements = self.driver.find_elements(By.CSS_SELECTOR, "div.qr-expired")
            if expired_elements and expired_elements[0].is_displayed():
                self.log_warning("二维码已过期，正在刷新...")
                try:
                    qr_wrap = self.driver.find_element(By.CSS_SELECTOR, "div.qr-wrap")
                    pause_ctl.checkpoint()
                    qr_wrap.click()
                    time.sleep(1)

                    WebDriverWait(self.driver, 10).until(
                        EC.presence_of_element_located((By.CSS_SELECTOR, "img.qr-loaded"))
                    )
                    self.log_info("二维码已刷新，请重新扫描")

                    try:
                        qr_img = self.driver.find_element(By.CSS_SELECTOR, "img.qr-loaded")
                        self._save_qr_from_src(qr_img, qr_filename)
                        self.log_info("=" * 60)
                        self.log_info("请使用手机米游社 APP 扫描二维码登录")
                        self.log_info(f"二维码图片位置: {os.path.abspath(qr_filename)}")
                        self._decode_qr_from_element(qr_img, qr_filename)
                        self.log_info("=" * 60)
                        self.log_info("等待扫码（二维码过期将自动刷新）...")
                    except Exception as refresh_err:
                        self.log_warning(f"保存刷新后的二维码失败: {refresh_err}")
                except Exception as refresh_err:
                    self.log_error(f"刷新二维码失败: {refresh_err}")
                    break

            time.sleep(check_interval)

    def _run_qr_login_flow(self, login_deadline: float = None, timeout_seconds: int = None) -> None:
        self.log_info("正在切换到二维码登录...")

        # 每次进入二维码登录流程时重置通知限流状态
        self._qr_notify_sent_count = 0
        self._qr_notify_last_link = ""
        self._qr_notify_last_sent_ts = 0.0

        try:
            self._switch_to_login_iframe()
            self._click_qr_login_button()
            qr_img = self._wait_and_get_qr_img()
            try:
                qr_filename = self._save_qr_img(qr_img)
            except Exception as save_err:
                self.log_warning(f"保存二维码截图失败: {save_err}")
                qr_filename = paths.qr_login_path()

            # 初次解码
            self._decode_qr_from_element(qr_img, qr_filename)
            self.log_info("=" * 60)
            self.log_info("等待扫码（二维码过期将自动刷新）...")
            self._wait_scan_success_with_refresh(qr_filename, login_deadline, timeout_seconds)
        except TimeoutException:
            self.log_warning("等待二维码加载超时")
        except Exception as e:
            import traceback
            self.log_error(f"切换二维码登录失败: {e}")
            self.log_error(f"详细错误:\n{traceback.format_exc()}")
            try:
                self.try_dump_page()
            except Exception as dump_err:
                self.log_warning(f"尝试导出页面失败: {dump_err}")
        finally:
            try:
                self.driver.switch_to.default_content()
                self.log_info("已切换回主文档")
            except Exception as switch_err:
                self.log_warning(f"切回主文档失败: {switch_err}")

    def start_game_process(self, headless=None, *, preserve_existing=False) -> bool:
        """启动浏览器进程"""
        if self._is_webkit_mode():
            # 若此前存在已打开的 Selenium 浏览器且不保留，先关闭以免双开冲突
            if not preserve_existing and getattr(self, "driver", None) is not None:
                try:
                    self._release_attached_driver()
                except Exception:
                    pass
            return self._get_webkit_session().start_game_process(
                headless=headless, preserve_existing=preserve_existing
            )
        # 若此前运行过 WebKit 宿主而用户已切换为 Chromium，释放/关闭旧宿主
        session = getattr(self, "_webkit_session", None)
        if session is not None and not preserve_existing:
            if session.is_connected():
                session.stop_game()
        pause_ctl.checkpoint()
        self._preserve_browser_on_exit = preserve_existing
        try:
            self._headless_override = headless
            if headless is None:
                headless = self.cfg.browser_headless_enable
            if preserve_existing:
                self._release_attached_driver()
                attached = self._connect_or_create_browser(headless=headless, preserve_existing=True)
            else:
                attached = self._connect_or_create_browser(headless=headless)
            pause_ctl.checkpoint()
            self._confirm_viewport_resolution()
            self._preserve_browser_on_exit = preserve_existing and attached
            return True
        except Exception as e:
            if preserve_existing:
                self._release_attached_driver()
                raise
            self.log_error(f"启动或连接浏览器失败 {e}")
            return False

    def connect_to_running_game(self) -> bool:
        """为独立运行的流程连接已有云游戏会话，不启动游戏或重新排队。"""
        if self._use_webkit():
            return self._get_webkit_session().connect_to_running_game()
        self.preserve_running_browser()
        try:
            if self.driver is None:
                self._connect_or_create_browser(connect_only=True)
                self._confirm_viewport_resolution()
            if not self.is_in_game():
                self.log_error("云游戏尚未进入游戏画面，请先启动游戏")
                return False
            return True
        except (CloudGameDisconnectedError, CloudGameProbeUnready) as e:
            self.log_warning(str(e))
            return False
        except Exception as e:
            self.log_error(f"连接正在运行的云游戏失败: {e}")
            self._release_attached_driver()
            return False

    def preserve_running_browser(self):
        """保留游戏浏览器，退出时仅释放当前驱动。"""
        self._preserve_browser_on_exit = True

    def _release_attached_driver(self):
        driver, self.driver = self.driver, None
        self._last_keep_playing_time = None
        process = getattr(getattr(driver, "service", None), "process", None)
        # WebDriver quit 会向已接管的会话发命令。只结束本进程启动的驱动服务。
        try:
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=1)
                except TimeoutExpired:
                    process.kill()
        except OSError as error:
            self.log_debug(f"释放云游戏连接驱动失败：{error}")

    def is_headless(self) -> bool:
        """返回本次启动选用的模式，未指定覆盖时遵循配置。"""
        session = getattr(self, "_webkit_session", None)
        if session is not None and session.is_connected():
            return session.is_headless()
        if getattr(self, "_headless_override", None) is not None:
            return bool(self._headless_override)
        return bool(self.cfg.browser_headless_enable)

    def is_game_running(self) -> bool:
        if self._use_webkit():
            return self._get_webkit_session().is_running()
        return super().is_game_running()

    def is_in_game(self) -> bool:
        if self._use_webkit():
            return self._get_webkit_session().is_in_game()
        if not self.driver:
            return False
        client_config = self.driver.command_executor._client_config
        previous_timeout = client_config.timeout
        client_config.timeout = min(previous_timeout, 3) if previous_timeout is not None else 3
        try:
            # 断联后播放器节点仍然存在，不能据此跳过重新连接。
            disconnected = self.driver.find_elements(
                By.XPATH, "//*[normalize-space(text())='连接中断']")
            if any(element.is_displayed() for element in disconnected):
                exit_buttons = self.driver.find_elements(
                    By.XPATH, "//*[normalize-space(text())='退出游戏']")
                if any(element.is_displayed() for element in exit_buttons):
                    raise CloudGameDisconnectedError("云游戏会话已断开")
            return any(element.is_displayed() for element in
                       self.driver.find_elements(By.CSS_SELECTOR, ".game-player"))
        except StaleElementReferenceException as error:
            raise CloudGameProbeUnready("云游戏页面正在更新，暂未确认会话状态") from error
        except (TransportTimeoutError, TimeoutException) as error:
            raise TimeoutError("读取云游戏会话状态超时") from error
        finally:
            client_config.timeout = previous_timeout

    def enter_cloud_game(self, *, resume_queue=False, signed_in_lobby_only=False) -> bool | str:
        """进入云游戏；重入前播放器恢复时返回 game_running。"""
        if self._use_webkit():
            return self._get_webkit_session().enter_cloud_game(
                resume_queue=resume_queue, signed_in_lobby_only=signed_in_lobby_only
            )
        try:
            if resume_queue:
                return self._finish_cloud_entry(resume_queue=not self._can_continue_queue_selection())
            entry = self._read_entry_state()
            if entry == "game_loading":
                return self._finish_cloud_entry(resume_queue=True, waiting_state=entry)
            if signed_in_lobby_only and entry != "signed_in_lobby":
                if entry == "game_running":
                    return entry
                if entry == "in_queue":
                    return self._finish_cloud_entry(resume_queue=True)
                raise CloudGameProbeUnready("重入前无法确认已登录的云游戏大厅")
            if entry == "select_queue" and self.cfg.cloud_game_use_paid_time:
                paid, _ = self._get_remaining_playtime()
                if paid is not None:
                    self._paid_time = paid
            if entry in self.QUEUE_STATES:
                return self._finish_cloud_entry()
            # 检测登录状态
            while not signed_in_lobby_only:
                pause_ctl.checkpoint()
                probe_timeout = 5 if self._preserve_browser_on_exit else self.LOGIN_PAGE_READY_TIMEOUT
                logged_in = self._check_login(timeout=probe_timeout)
                pause_ctl.checkpoint()
                if logged_in:
                    break
                if logged_in is None:
                    if self._preserve_browser_on_exit:
                        raise CloudGameProbeUnready("未确认云游戏登录状态，等待重新读取")
                    raise CloudGamePageNotReadyError("云游戏页面未就绪，未能确认登录状态")
                login_timeout_seconds = self._get_login_timeout_seconds()
                login_deadline = time.monotonic() + login_timeout_seconds
                self.log_info("未登录")

                # 如果是 headless 且配置了自动重启，则以非 headless 模式重启启动让用户登录
                if self.is_headless() and self.cfg.browser_headless_restart_on_not_logged_in:
                    if self._preserve_browser_on_exit and self._read_entry_state() != "login":
                        raise CloudGameProbeUnready("未确认云游戏登录页，保留当前浏览器")
                    self.log_info("无窗口模式下检测到未登录，将以有窗口模式重启浏览器")
                    pause_ctl.checkpoint()
                    self._restart_browser(headless=False)

                # 如果是 headless 且配置了不重启，则尝试二维码登录
                if self.is_headless() and (not self.cfg.browser_headless_restart_on_not_logged_in):
                    self._run_qr_login_flow(login_deadline, login_timeout_seconds)

                self.log_info(f"请在浏览器中完成登录操作，超时时间：{login_timeout_seconds // 60} 分钟")

                # 循环检测用户是否登录
                while True:
                    self._check_login_timeout(login_deadline, login_timeout_seconds)
                    if self._check_login():
                        break
                    time.sleep(2)

                self.log_info("检测到登录成功")

                # 如果为 headless 模式，则重启浏览器回到 headless 模式
                if self.is_headless() and self.cfg.browser_headless_restart_on_not_logged_in:
                    if self.cfg.browser_dump_cookies_enable:
                        self._save_cookies()
                    self.log_info("登录完成，将重启为无窗口模式")
                    pause_ctl.checkpoint()
                    self._restart_browser(headless=True)

            if self.cfg.browser_dump_cookies_enable:
                self._save_cookies()

            # 检测剩余时长，为 0 则直接终止（等待钱包区域渲染，最多 5 秒）
            self.log_info("正在检测云游戏剩余时长...")
            paid, free = None, None
            for _ in range(5):
                pause_ctl.checkpoint()
                paid, free = self._get_remaining_playtime()
                if paid is not None or free is not None:
                    break
                time.sleep(1)

            pause_ctl.checkpoint()
            remaining = (paid or 0) + (free or 0)
            self._paid_time = paid or 0

            if paid is None and free is None:
                self.log_warning("无法识别剩余时长，将继续尝试进入游戏")
            elif remaining == 0:
                if signed_in_lobby_only:
                    entry = self._read_entry_state()
                    if entry == "game_running":
                        return entry
                    if entry in self.ENTRY_WAIT_STATES:
                        return self._finish_cloud_entry(resume_queue=True, waiting_state=entry)
                    if entry != "signed_in_lobby":
                        raise CloudGameProbeUnready("核对剩余时长时已无法确认已登录的云游戏大厅")
                self.log_error("云游戏剩余时长为 0，停止运行")
                raise CloudGameZeroDurationError("云游戏剩余时长为 0，停止运行")
            else:
                self.log_info(f"云游戏剩余时长：{remaining} 分钟（付费：{paid or 0} 分钟，免费：{free or 0} 分钟）")
            if game_option_enabled(self.cfg, "auto_battle_detect_enable"):
                self.change_auto_battle(True, fetch_uid=True)
            entered = self._click_enter_game(signed_in_lobby_only=signed_in_lobby_only)
            if entered == "game_running":
                return entered
            if entered == "game_loading":
                return self._finish_cloud_entry(resume_queue=True, waiting_state=entered)
            return self._finish_cloud_entry(resume_queue=signed_in_lobby_only and entered is not True)
        except (CloudGameLoginTimeoutError, CloudGamePageNotReadyError, CloudGameQueueTimeoutError,
                CloudGameZeroDurationError):
            raise
        except Exception as e:
            self.try_dump_page()
            self.log_error(f"进入云游戏失败: {e}")
            return False

    def _get_max_queue_seconds(self) -> float | None:
        raw = getattr(self.cfg, "cloud_game_max_queue_time", 0)
        if isinstance(raw, bool):
            return None
        try:
            minutes = int(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        return None if minutes <= 0 else minutes * 60

    def _finish_cloud_entry(self, *, resume_queue=False, waiting_state=None) -> bool:
        if not self._wait_in_queue(self._get_max_queue_seconds(),
                                   resume_queue=resume_queue, waiting_state=waiting_state):
            return False
        pause_ctl.checkpoint()
        self._queue_deadline = None
        self._confirm_viewport_resolution()  # 将浏览器内部分辨率设置为 1920x1080
        self.log_info("进入云游戏成功")
        return True

    def _take_video_screenshot(self, crop=(0, 0, 1, 1)) -> tuple[bytes, tuple[int, int]] | None:
        """直接从云游戏画面元素抓取当前帧，避免整页截图开销。"""
        if not self.driver:
            return None

        try:
            result = self.driver.execute_async_script(
                """
                const crop = arguments[0];
                const callback = arguments[arguments.length - 1];

                const safeNumber = (value) => Number.isFinite(value) ? Number(value) : null;
                const buildRect = (rect) => ({
                    x: safeNumber(rect.x),
                    y: safeNumber(rect.y),
                    width: safeNumber(rect.width),
                    height: safeNumber(rect.height),
                });
                const buildSourceDebug = (element) => {
                    if (!element) {
                        return null;
                    }
                    const tagName = element.tagName ? element.tagName.toUpperCase() : null;
                    const computedStyle = window.getComputedStyle(element);
                    return {
                        tagName,
                        className: String(element.className ?? ''),
                        sourceKind: tagName === 'CANVAS' ? 'canvas' : (tagName === 'VIDEO' ? 'video' : 'unknown'),
                        readyState: safeNumber('readyState' in element ? element.readyState : null),
                        networkState: safeNumber('networkState' in element ? element.networkState : null),
                        paused: 'paused' in element ? Boolean(element.paused) : null,
                        ended: 'ended' in element ? Boolean(element.ended) : null,
                        muted: 'muted' in element ? Boolean(element.muted) : null,
                        currentTime: safeNumber('currentTime' in element ? element.currentTime : null),
                        duration: safeNumber('duration' in element ? element.duration : null),
                        videoWidth: safeNumber('videoWidth' in element ? element.videoWidth : null),
                        videoHeight: safeNumber('videoHeight' in element ? element.videoHeight : null),
                        canvasWidth: safeNumber('width' in element ? element.width : null),
                        canvasHeight: safeNumber('height' in element ? element.height : null),
                        clientWidth: safeNumber(element.clientWidth),
                        clientHeight: safeNumber(element.clientHeight),
                        offsetWidth: safeNumber(element.offsetWidth),
                        offsetHeight: safeNumber(element.offsetHeight),
                        currentSrc: typeof element.currentSrc === 'string' && element.currentSrc ? element.currentSrc.slice(0, 300) : null,
                        crossOrigin: 'crossOrigin' in element ? (element.crossOrigin ?? null) : null,
                        rect: buildRect(element.getBoundingClientRect()),
                        display: computedStyle.display,
                        visibility: computedStyle.visibility,
                        opacity: computedStyle.opacity,
                    };
                };
                const getSourceInfo = (element) => {
                    const tagName = element.tagName ? element.tagName.toUpperCase() : '';
                    if (tagName === 'CANVAS') {
                        return {
                            kind: 'canvas',
                            width: safeNumber(element.width) ?? safeNumber(element.clientWidth),
                            height: safeNumber(element.height) ?? safeNumber(element.clientHeight),
                        };
                    }
                    if (tagName === 'VIDEO') {
                        return {
                            kind: 'video',
                            width: safeNumber(element.videoWidth) ?? safeNumber(element.clientWidth),
                            height: safeNumber(element.videoHeight) ?? safeNumber(element.clientHeight),
                        };
                    }
                    return {
                        kind: 'unknown',
                        width: safeNumber(element.width) ?? safeNumber(element.videoWidth) ?? safeNumber(element.clientWidth),
                        height: safeNumber(element.height) ?? safeNumber(element.videoHeight) ?? safeNumber(element.clientHeight),
                    };
                };
                const exportCanvas = (canvas, sourceWidth, sourceHeight, stage, debug) => {
                    debug.stage = stage;
                    canvas.toBlob((blob) => {
                        debug.stage = stage + '_callback';
                        if (!blob) {
                            callback({ error: 'canvas.toBlob 返回空结果', debug });
                            return;
                        }

                        debug.blobSize = blob.size;
                        debug.blobType = blob.type;

                        const reader = new FileReader();
                        reader.onloadend = () => callback({
                            dataUrl: reader.result,
                            sourceWidth,
                            sourceHeight,
                            debug: {
                                ...debug,
                                stage: 'reader_done',
                                dataUrlLength: typeof reader.result === 'string' ? reader.result.length : null,
                            },
                        });
                        reader.onerror = () => callback({
                            error: reader.error ? String(reader.error) : 'FileReader 读取失败',
                            debug: {
                                ...debug,
                                stage: 'reader_failed',
                            },
                        });
                        reader.readAsDataURL(blob);
                    }, 'image/png');
                };

                const debug = {
                    stage: 'init',
                    crop,
                    locationHref: window.location.href,
                    documentReadyState: document.readyState,
                    gamePlayerCount: document.querySelectorAll('.game-player').length,
                    videoCount: document.querySelectorAll('.game-player__video').length,
                    canvasPlayerCount: document.querySelectorAll('#canvas-player.game-player__video').length,
                    timestamp: new Date().toISOString(),
                };

                try {
                    debug.stage = 'query_source';
                    const source = document.querySelector('.game-player__video');
                    debug.video = buildSourceDebug(source);

                    if (!source) {
                        callback({ error: '未找到 .game-player__video 元素', debug });
                        return;
                    }

                    const sourceInfo = getSourceInfo(source);
                    debug.sourceKind = sourceInfo.kind;
                    debug.sourceWidth = sourceInfo.width;
                    debug.sourceHeight = sourceInfo.height;

                    if (sourceInfo.kind === 'unknown') {
                        debug.stage = 'unknown_source';
                        callback({ error: '截图源既不是 canvas 也不是 video', debug });
                        return;
                    }

                    if (!sourceInfo.width || !sourceInfo.height) {
                        debug.stage = 'source_not_ready';
                        callback({ error: '游戏画面元素尺寸为 0，可能尚未开始渲染', debug });
                        return;
                    }

                    debug.stage = 'compute_crop';
                    const sourceWidth = sourceInfo.width;
                    const sourceHeight = sourceInfo.height;
                    const left = Math.min(sourceWidth - 1, Math.max(0, Math.floor(sourceWidth * crop[0])));
                    const top = Math.min(sourceHeight - 1, Math.max(0, Math.floor(sourceHeight * crop[1])));
                    const width = Math.min(sourceWidth - left, Math.max(1, Math.floor(sourceWidth * crop[2])));
                    const height = Math.min(sourceHeight - top, Math.max(1, Math.floor(sourceHeight * crop[3])));
                    debug.captureRect = { left, top, width, height };
                    debug.isFullCrop = left == 0 && top == 0 && width == sourceWidth && height == sourceHeight;

                    if (sourceInfo.kind === 'canvas' && debug.isFullCrop) {
                        exportCanvas(source, sourceWidth, sourceHeight, 'source_canvas_to_blob', debug);
                        return;
                    }

                    debug.stage = 'create_canvas';
                    const canvas = document.createElement('canvas');
                    canvas.width = width;
                    canvas.height = height;

                    const ctx = canvas.getContext('2d', { willReadFrequently: true });
                    if (!ctx) {
                        debug.stage = 'get_context_failed';
                        callback({ error: '无法创建 canvas 2d 上下文', debug });
                        return;
                    }

                    debug.stage = 'draw_image';
                    ctx.drawImage(source, left, top, width, height, 0, 0, width, height);

                    try {
                        debug.stage = 'read_canvas';
                        const pixel = ctx.getImageData(0, 0, Math.min(1, width), Math.min(1, height));
                        debug.sampleRgba = pixel ? Array.from(pixel.data.slice(0, 4)) : null;
                    } catch (readError) {
                        debug.readCanvasError = String(readError);
                    }

                    exportCanvas(canvas, sourceWidth, sourceHeight, 'to_blob', debug);
                } catch (error) {
                    callback({
                        error: String(error),
                        debug: {
                            ...debug,
                            stage: 'exception',
                        },
                    });
                }
                """,
                list(crop),
            )
        except Exception as e:
            page_url = None
            page_title = None
            try:
                page_url = self.driver.current_url
                page_title = self.driver.title
            except Exception:
                pass
            self.log_debug(
                f"执行视频元素截图脚本异常: crop={crop}, url={page_url}, title={page_title}, error={e}"
            )
            raise

        if not result:
            self.log_debug(f"视频元素截图返回空结果: crop={crop}")
            return None

        debug_info = result.get("debug")

        if result.get("error"):
            if debug_info is not None:
                try:
                    self.log_debug(
                        f"视频元素截图失败调试信息: {json.dumps(debug_info, ensure_ascii=False, default=str)}"
                    )
                except Exception as log_err:
                    self.log_debug(f"视频元素截图调试信息序列化失败: {log_err}; 原始调试信息: {debug_info}")
            error_message = result["error"]
            if isinstance(debug_info, dict) and debug_info.get("stage"):
                error_message = f"{error_message} (stage={debug_info['stage']})"
            raise RuntimeError(error_message)

        data_url = result.get("dataUrl")
        if not data_url or "," not in data_url:
            if debug_info is not None:
                try:
                    self.log_debug(
                        f"视频元素截图返回了无效 dataUrl，调试信息: {json.dumps(debug_info, ensure_ascii=False, default=str)}"
                    )
                except Exception as log_err:
                    self.log_debug(f"视频元素截图调试信息序列化失败: {log_err}; 原始调试信息: {debug_info}")
            else:
                self.log_debug(f"视频元素截图返回的 dataUrl 无效: keys={list(result.keys())}")
            return None

        _, encoded = data_url.split(",", 1)
        return base64.b64decode(encoded), (int(result["sourceWidth"]), int(result["sourceHeight"]))

    def _take_browser_screenshot(self) -> bytes | None:
        """使用浏览器原生截图能力作为回退方案。"""
        if not self.driver:
            return None

        # 外层截图重试的60秒上限无法中断阻塞中的WebDriver请求。
        # 限制实际HTTP读取时间；保留调用者原有的更短超时。
        client_config = self.driver.command_executor._client_config
        previous_timeout = client_config.timeout
        client_config.timeout = min(previous_timeout, 15) if previous_timeout is not None else 15
        try:
            self._ensure_window_not_minimized_for_frame_capture()
            try:
                result = self.driver.execute_cdp_cmd(
                    "Page.captureScreenshot", {"format": "jpeg", "quality": 100})
                data = result.get("data") if result else None
                if data:
                    return base64.b64decode(data)
            except Exception as exc:
                # Selenium 可能将 urllib3 超时包装为 WebDriverException。
                pending = [exc]
                seen = set()
                while pending:
                    error = pending.pop()
                    if id(error) in seen:
                        continue
                    seen.add(id(error))
                    if isinstance(error, (TransportTimeoutError, TimeoutException, TimeoutError)):
                        raise TimeoutError("云游戏浏览器截图请求超时") from exc
                    pending.extend(cause for cause in (error.__cause__, error.__context__) if cause is not None)
                self.log_debug(f"CDP 截图失败，回退 WebDriver 截图: {exc}")
            return self.driver.get_screenshot_as_png()
        finally:
            client_config.timeout = previous_timeout

    def _ensure_window_not_minimized_for_frame_capture(self) -> None:
        """视频帧截图依赖前台窗口持续渲染，最小化时先恢复窗口。"""
        if self.is_headless() or sys.platform != "win32":
            return

        hwnd = self.get_window_handle()
        if not hwnd:
            return

        try:
            user32 = ctypes.windll.user32
            SW_RESTORE = 9
            if user32.IsIconic(hwnd):
                self.log_warning("检测到云游戏浏览器已最小化，视频帧可能停止更新，正在恢复窗口")
                user32.ShowWindow(hwnd, SW_RESTORE)
                time.sleep(0.1)
        except Exception as e:
            self.log_debug(f"恢复云游戏窗口失败，继续尝试截图: {e}")

    def take_screenshot(self, crop=(0, 0, 1, 1), prefer_frame=True) -> bytes | tuple[bytes, tuple[int, int]] | None:
        """浏览器内截图"""
        if self._use_webkit():
            return self._get_webkit_session().take_screenshot(crop=crop, prefer_frame=prefer_frame)
        if not self.driver:
            return None

        if self.cfg.cloud_game_use_paid_time:
            self.check_cloud_game_interruptions()
        self.keep_playing()

        return self._take_browser_screenshot()

        # 帧截图有内存占用问题，暂不使用
        if prefer_frame:
            try:
                self._ensure_window_not_minimized_for_frame_capture()
                video_screenshot = self._take_video_screenshot(crop=crop)
                if video_screenshot:
                    return video_screenshot
                else:
                    self.log_debug("游戏画面元素截图失败，回退到浏览器截图")
            except Exception as e:
                self.log_debug(f"游戏画面元素截图失败，回退浏览器截图: {e}")

        return self._take_browser_screenshot()

    @staticmethod
    def _decode_screenshot(screenshot_bytes):
        screenshot = Image.open(io.BytesIO(screenshot_bytes))
        screenshot.load()
        return screenshot.copy()

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True) -> FrameCapture:
        """将云游戏截图转换为共用层使用的帧和坐标。"""
        screenshot_result = self.take_screenshot(crop=crop, prefer_frame=prefer_frame)
        if not screenshot_result:
            return False

        source_width = None
        source_height = None
        screenshot_bytes = screenshot_result
        if isinstance(screenshot_result, tuple):
            screenshot_bytes, (source_width, source_height) = screenshot_result

        try:
            screenshot = self._decode_screenshot(screenshot_bytes)
        except Exception as e:
            self.log_debug(f"游戏画面截图解码失败，回退浏览器截图: {e}")
            screenshot_result = self.take_screenshot(crop=crop, prefer_frame=False)
            if not screenshot_result:
                return False

            source_width = None
            source_height = None
            screenshot_bytes = screenshot_result
            if isinstance(screenshot_result, tuple):
                screenshot_bytes, (source_width, source_height) = screenshot_result
            screenshot = self._decode_screenshot(screenshot_bytes)

        if source_width is None or source_height is None:
            source_width, source_height = screenshot.size
            left = int(source_width * crop[0])
            top = int(source_height * crop[1])
            crop_width = int(source_width * crop[2])
            crop_height = int(source_height * crop[3])
            screenshot = screenshot.crop((left, top, left + crop_width, top + crop_height))
        else:
            left = int(source_width * crop[0])
            top = int(source_height * crop[1])
            crop_width = screenshot.width
            crop_height = screenshot.height

        if self._use_webkit():
            if screenshot.mode != "RGB":
                screenshot = screenshot.convert("RGB")
            expected_w = max(1, int(round(1920 * crop[2])))
            expected_h = max(1, int(round(1080 * crop[3])))
            if abs(screenshot.width - expected_w) > 2 or abs(screenshot.height - expected_h) > 2:
                screenshot = screenshot.resize((expected_w, expected_h), Image.Resampling.BILINEAR)
            left = int(1920 * crop[0])
            top = int(1080 * crop[1])
            crop_width = screenshot.width
            crop_height = screenshot.height

        # Selenium / WebKit 截图分辨率一般就是逻辑 1920x1080 像素，所以 scale_factor 默认为 1
        screenshot_scale_factor = 1

        screenshot_pos = (left, top, crop_width, crop_height)

        return screenshot, screenshot_pos, screenshot_scale_factor

    def execute_cdp_cmd(self, cmd: str, cmd_args: dict):
        return self.driver.execute_cdp_cmd(cmd, cmd_args)

    def get_window_handle(self) -> int:
        if self._use_webkit():
            return 1 if self.is_session_active() else 0
        if sys.platform != "win32":
            self.log_warning("当前平台不支持获取云游戏窗口句柄，将返回 None")
            return None
        import win32gui
        return win32gui.FindWindow(None, "云·星穹铁道")

    def switch_to_game(self) -> bool:
        if self._use_webkit():
            return self._get_webkit_session().switch_to_game()
        if self.is_headless():
            self.log_warning("游戏切换至前台失败：当前为无窗口模式")
            return False
        else:
            return super().switch_to_game()

    def get_input_handler(self):
        if self._use_webkit():
            from module.automation.webkit_input import WebKitCloudInput
            return WebKitCloudInput(cloud_game=self, logger=self.logger)
        from module.automation.cdp_input import CdpInput
        return CdpInput(cloud_game=self, logger=self.logger)

    def copy(self, text):
        if self._use_webkit():
            return self._get_webkit_session().copy(text)
        self.driver.execute_script("""
            (function copy(text) {
                const ta = document.createElement('textarea');
                ta.value = text;
                ta.style.position = 'fixed';
                ta.style.opacity = '0';
                document.body.appendChild(ta);

                ta.focus();
                ta.select();
                document.execCommand('copy');

                document.body.removeChild(ta);
            })(arguments[0]);
        """, text)

    @classmethod
    def _normalize_game_uid(cls, value) -> str | None:
        if value is None or isinstance(value, bool):
            return None
        text = str(value).strip()
        return text if cls._GAME_UID_PATTERN.fullmatch(text) else None

    def _fetch_game_uids(self, timeout: float | None = None) -> list[str]:
        """在已登录的云游戏网页上下文内通过官方角色绑定接口获取星穹铁道 UID 列表。"""
        pause_ctl.checkpoint()
        if not self.driver:
            return []
        fetch_timeout = self.GAME_ROLES_FETCH_TIMEOUT if timeout is None else max(0.5, float(timeout))
        timeout_ms = int(round(fetch_timeout * 1000))
        client_config = getattr(getattr(self.driver, "command_executor", None), "_client_config", None)
        previous_timeout = getattr(client_config, "timeout", None)
        restore_timeout = client_config is not None and isinstance(previous_timeout, (int, float))
        if restore_timeout:
            client_config.timeout = min(previous_timeout, max(fetch_timeout + 3.0, 6.0))
        try:
            raw_uids = self.driver.execute_async_script(
                self._FETCH_GAME_UIDS_SCRIPT,
                self.GAME_ROLES_API_URL,
                timeout_ms,
            )
        except RunStopRequested:
            raise
        except Exception as exc:
            self.log_debug(f"通过网页接口获取星铁 UID 失败（可忽略）：{exc}")
            return []
        finally:
            if restore_timeout:
                client_config.timeout = previous_timeout

        if not isinstance(raw_uids, (list, tuple)):
            return []
        uids: list[str] = []
        for item in raw_uids:
            uid = self._normalize_game_uid(item)
            if uid and uid not in uids:
                uids.append(uid)
        return uids

    def change_auto_battle(self, status: bool, *, fetch_uid: bool = False) -> None:
        """
        从 local storage 中读取并修改 auto battle

        云·星穹铁道 兼容模式技术分析：
        - 配置存储位置: localStorage, 键名: clgm_web_app_settings_hkrpg_cn
        - 配置字段: compatibleModeSwitch (boolean)
        - 核心作用: 强制使用 H264 编码，禁用 HEVC/H265

        视频编码模式对比：
        | 模式           | enableHevc | enableWrappedHevc | compatibleMode | 渲染元素   |
        |---------------|------------|-------------------|----------------|-----------|
        | DefaultH264   | ❌         | ❌                 | ❌              | <video>   |
        | ForceH264     | ❌         | ❌                 | ✅              | <video>   |
        | WrappedH265   | ❌         | ✅                 | ❌              | <canvas>  |
        | NativeH265    | ✅         | ❌                 | ❌              | <video>   |

        编码选择优先级:
        1. compatibleModeSwitch=true → ForceH264 (强制H264)
        2. hevcCodecSwitch=true → NativeH265 (浏览器原生HEVC解码)
        3. wrappedHevcSwitch=true → WrappedH265 (自定义HEVC Pipeline, 需要 hasHevcHardwareDecoder + hasInsertableStreams)
        4. 默认 → DefaultH264

        NativeH265 vs WrappedH265 区别:
        - NativeH265: 浏览器原生 HEVC 解码，性能好但兼容性差 (Safari/部分Edge/Chrome支持)
        - WrappedH265: 通过修改 SDP packetization mode 将 H264 RTP 包装为 HEVC 格式，使用自定义 Pipeline 解码，兼容性更好

        硬件解码与编码方式关系:
        - H264 (Default/Force): 不强制依赖硬件解码，软件解码也能工作 (但性能较差)
        - H265/HEVC (Native/Wrapped): 必须有硬件解码支持，否则会失败并触发回落
        - 硬件检测: hasHevcHardwareDecoder (HEVC硬件解码器) + hasInsertableStreams (Insertable Streams API)
        - WrappedH265 支持条件: isWrappedHevcPipelineSupported = hasHevcHardwareDecoder && hasInsertableStreams

        Docker/无GPU环境编码情况:
        - 通常没有 GPU 直通，hasHevcHardwareDecoder = false
        - WrappedH265 和 NativeH265 都不可用
        - 只能使用 H264 (DefaultH264 或 ForceH264)
        - 例外: forceSupportH265 配置可强制启用 H265 (预览模式/测试用)
        - hevcCodecSwitch 默认值来自服务器 compatConfig.enableHevc 配置

        H264 Profile 区别:
        - 兼容模式 (ForceH264): 只用 Baseline profile (最广泛兼容，性能最低)
        - 非兼容模式 (DefaultH264): 可用 High/Main/Baseline profile (性能更好)

        HEVC 失败回落流程:
        - 触发条件: RtcSDKHEVCDecodingFailureDetected (-1036), RtcSDKOnPlayTimeout (-1037), RtcSDKWrappedHEVCPipelineFailed (-1038)
        - 如果已开启兼容模式: 直接重连
        - 如果未开启兼容模式: 弹窗提示用户选择 (退出游戏 / 开启兼容模式 / 下载客户端)
        """
        if self._use_webkit():
            self._get_webkit_session().change_auto_battle(status, fetch_uid=fetch_uid)
            return
        if not self.driver:
            return
        try:
            raw_cloud = self.driver.execute_script(
                "return window.localStorage.getItem('cg_hkrpg_cn_cloudData');"
            )
        except RunStopRequested:
            raise
        except Exception as exc:
            self.log_debug(f"读取云游戏自动战斗配置失败（可忽略）：{exc}")
            return
        if raw_cloud is not None and not isinstance(raw_cloud, str):
            self.log_debug("云游戏 localStorage 读取返回非字符串结果，跳过自动战斗配置同步")
            return

        try:
            cloud = json.loads(raw_cloud or "{}")
        except Exception:
            cloud = {}
        if not isinstance(cloud, dict):
            cloud = {}
        value = cloud.get("value")
        if not isinstance(value, dict):
            value = {}
            cloud["value"] = value

        try:
            save = json.loads(value.get("RPGCloudSave") or "{}")
        except Exception:
            save = {}
        if not isinstance(save, dict):
            save = {}
        int_dicts = save.get("IntDicts")
        if not isinstance(int_dicts, dict):
            int_dicts = {}

        flag = int(bool(status))
        int_dicts["OtherSettings_AutoBattleOpen"] = flag
        self.log_debug(f"设置自动战斗为 {'开启' if status else '关闭'}")
        int_dicts["OtherSettings_IsSaveBattleSpeed"] = flag
        self.log_debug(f"设置自动战斗状态为 {'保存' if status else '不保存'}")

        uids: list[str] = []
        last_uid = self._normalize_game_uid(int_dicts.get("App_LastUserID"))
        if last_uid:
            uids.append(last_uid)
        fetched_uids: list[str] = []
        if fetch_uid:
            fetched_uids = self._fetch_game_uids()
            for uid in fetched_uids:
                if uid not in uids:
                    uids.append(uid)

        if uids:
            for uid in uids:
                int_dicts[f"User_{uid}_SpeedUpOpen"] = flag
            if not last_uid and fetched_uids:
                self.log_debug(f"已通过网页角色列表获取 UID，设置战斗二倍速为 {'开启' if status else '关闭'}")
            else:
                self.log_debug(f"设置战斗二倍速为 {'开启' if status else '关闭'}")
        elif fetch_uid:
            self.log_debug("未检测到 UID，跳过设置战斗二倍速")
            self.log_info("未检测到 UID，战斗二倍速将在下次启动时自动配置")
        else:
            self.log_debug("登录前暂未检测到 UID，将在登录后自动获取并配置战斗二倍速")

        save["IntDicts"] = int_dicts
        value["RPGCloudSave"] = json.dumps(save)
        next_raw = json.dumps(cloud)

        if next_raw != raw_cloud:
            try:
                self.driver.execute_script(
                    "window.localStorage.setItem('cg_hkrpg_cn_cloudData', arguments[0]);",
                    next_raw,
                )
            except RunStopRequested:
                raise
            except Exception as exc:
                self.log_debug(f"写入云游戏自动战斗配置失败（可忽略）：{exc}")

    _LEAVE_QUEUE_STEP_SCRIPT = """
        const visible = el => !!(el && el.isConnected && el.getClientRects().length && getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden');
        const norm = el => String((el && (el.innerText || el.textContent)) || '').replace(/\\s+/g, '').trim();
        const isStoreQueuing = () => {
            try {
                const app = document.querySelector('#app');
                const pinia = app && app.__vue_app__ && app.__vue_app__.config && app.__vue_app__.config.globalProperties && app.__vue_app__.config.globalProperties.$pinia;
                const dispatch = pinia && pinia._s && pinia._s.get('dispatch');
                return !!(dispatch && dispatch.isQueuing);
            } catch (e) {
                return false;
            }
        };
        const isQueuingNow = () => Array.from(document.querySelectorAll("[class*='waiting-in-queue']")).some(visible) || isStoreQueuing();
        const findConfirmExit = () => {
            const dlgs = Array.from(document.querySelectorAll("[role='dialog'], [aria-modal='true'], .van-dialog, .clg-confirm-dialog, [class*='dialog'], [class*='modal']")).filter(visible);
            let sawDialog = false;
            for (const d of dlgs) {
                if (!norm(d).includes('退出排队后再次进入将重新排队')) continue;
                sawDialog = true;
                const btns = Array.from(d.querySelectorAll("button, [role='button'], a, div[class*='btn'], span[class*='btn']")).filter(visible);
                for (const b of btns) {
                    const t = norm(b);
                    if (!t || t.length > 24 || t.includes('继续排队') || t.includes('取消')) continue;
                    if (t.includes('确认退出') || t.includes('确定退出') || t === '确定' || t === '确认') {
                        return {sawDialog: true, btn: b};
                    }
                }
            }
            return {sawDialog: sawDialog, btn: null};
        };
        const c0 = findConfirmExit();
        if (c0.sawDialog) {
            if (c0.btn) {
                c0.btn.click();
                return {ok: true, action: 'confirm_leave_queue', queuing: isQueuingNow()};
            }
            return {ok: false, action: 'confirm_button_missing', queuing: isQueuingNow()};
        }
        if (!isQueuingNow()) {
            return {ok: true, action: 'not_queuing', queuing: false};
        }
        let quitBtn = Array.from(document.querySelectorAll('.waiting-in-queue-footer, .waiting-in-queue__bottom__footer')).find(visible);
        if (!quitBtn) {
            const roots = Array.from(document.querySelectorAll("[class*='waiting-in-queue']")).filter(visible);
            for (const r of roots) {
                quitBtn = Array.from(r.querySelectorAll('button, div, span')).find(el => visible(el) && norm(el) === '退出排队');
                if (quitBtn) break;
            }
        }
        if (!quitBtn) {
            return {ok: false, action: 'quit_button_missing', queuing: true};
        }
        quitBtn.click();
        const c1 = findConfirmExit();
        if (c1.btn) {
            c1.btn.click();
            return {ok: true, action: 'clicked_and_confirmed', queuing: isQueuingNow()};
        }
        return {ok: true, action: 'clicked_quit', queuing: isQueuingNow()};
    """

    def _leave_queue_if_needed(self, driver, *, timeout: float = 4.0) -> bool:
        """关闭浏览器前若页面处于排队态，先通过官方「退出排队 → 确认退出」触发服务端 leaveDispatchQueue。"""
        deadline = time.monotonic() + max(0.5, float(timeout))
        confirmed_leave = False
        saw_queue = False
        while time.monotonic() < deadline:
            try:
                res = driver.execute_script(self._LEAVE_QUEUE_STEP_SCRIPT)
            except Exception as exc:
                self.log_debug(f"关闭浏览器前检查/退出云游戏排队失败（可忽略）: {exc}")
                return False
            if not isinstance(res, dict):
                return False
            action = res.get("action")
            queuing = bool(res.get("queuing"))
            if action == "not_queuing" and not queuing:
                if saw_queue:
                    if confirmed_leave:
                        settle = min(0.7, max(0.0, deadline - time.monotonic()))
                        if settle > 0:
                            time.sleep(settle)
                    self.log_info("已退出云游戏排队")
                    return True
                return False
            saw_queue = True
            if action in ("confirm_leave_queue", "clicked_and_confirmed"):
                confirmed_leave = True
                if not queuing:
                    settle = min(0.7, max(0.0, deadline - time.monotonic()))
                    if settle > 0:
                        time.sleep(settle)
                    self.log_info("已退出云游戏排队")
                    return True
            if res.get("ok") is False:
                self.log_debug(f"退出云游戏排队未找到目标按钮（{action}），将继续关闭浏览器")
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.2, remaining))
        return False

    def stop_game(self) -> bool:
        """退出游戏，关闭浏览器"""
        if self._use_webkit():
            return self._get_webkit_session().stop_game()
        # 删除可能残留的二维码图片
        try:
            qr_filename = paths.qr_login_path()
            if os.path.exists(qr_filename):
                os.remove(qr_filename)
                self.log_debug(f"已删除残留的二维码图片: {os.path.abspath(qr_filename)}")
        except Exception as e:
            self.log_debug(f"删除二维码图片失败（可忽略）: {e}")

        if self.driver:
            driver = self.driver
            client_config = driver.command_executor._client_config
            previous_timeout = client_config.timeout
            try:
                client_config.timeout = min(previous_timeout, 3) if previous_timeout is not None else 3
                self._leave_queue_if_needed(driver, timeout=4.0)
                client_config.timeout = min(previous_timeout, 15) if previous_timeout is not None else 15
                try:
                    driver.execute(Command.CLOSE)
                    self.log_info("关闭浏览器成功")
                except Exception as exc:
                    self.log_debug(f"关闭浏览器窗口失败，将清理进程: {exc}")
                try:
                    driver.quit()
                except Exception as exc:
                    self.log_debug(f"退出浏览器会话失败，将清理进程: {exc}")
            finally:
                client_config.timeout = previous_timeout
                self.driver = None

        self.reset_queue_wait()

        # 清理所有未正常退出的浏览器
        try:
            if self.close_all_m7a_browser():
                self.log_info("检测到由小助手启动的浏览器，已成功关闭")
        except Exception as e:
            self.log_warning(f"检测到由小助手启动的浏览器，关闭失败: {e}")
            return False

        self._preserve_browser_on_exit = True
        return True
