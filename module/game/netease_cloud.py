"""网易云游戏（安卓版星铁）。独立浏览器目录，复用 touch_720 与标准 CDP。"""
import atexit
import base64
from contextlib import contextmanager
from io import BytesIO
import math
import os
from pathlib import Path
import re
from threading import RLock
import time

from PIL import Image
from selenium import webdriver
from selenium.common.exceptions import ElementClickInterceptedException, StaleElementReferenceException, WebDriverException
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from urllib3.exceptions import HTTPError

from module.game.base import GameControllerBase
from module.game.cloud_errors import WebCloudError
from module.game import netease_session as session
from module.localization import tr
from utils.pause import pause_ctl


ANDROID_UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36")
DESKTOP_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36")
RESOLUTION = (1280, 720)

# 只处理实机确认的浮球及其子控件；保留时长、排队、掉线等其他网页提示。
# CSS 自动覆盖异步创建、拖动和重新挂载的浮球，不改动网易自身的菜单状态。
_FLOAT_GUARD_SCRIPT = """
(() => {
    const install = () => {
        const parent = document.head || document.documentElement;
        if (!parent) return;
        const id = 'm7a-netease-float-guard';
        let style = document.getElementById(id);
        if (!style) {
            style = document.createElement('style');
            style.id = id;
            parent.appendChild(style);
        }
        style.textContent = `
            #app > .flyme, #app > .flyme * {
                visibility: hidden !important;
                pointer-events: none !important;
            }
        `;
    };
    install();
    if (!document.documentElement)
        document.addEventListener('DOMContentLoaded', install, {once: true});
})();
"""
_PLAYER_GUARD_SCRIPT = (
    "if (location.origin === 'https://cg.163.com' && location.pathname === '/run.html') {"
    + _FLOAT_GUARD_SCRIPT + "}"
)

# 只向网易安卓版播放器传入本次兑换码。29 是网页“复制到云端”使用的剪贴板输入。
# 云端变更后会反向询问是否复制回本机。只点该提示的背景，不授予本机剪贴板权限。
_CLIPBOARD_SCRIPT = """
if (window !== window.top || location.origin !== 'https://cg.163.com' || location.pathname !== '/run.html')
    return 'unavailable';
const player = document.querySelector('#app')?.__vue__?.$children?.find(c => c.$options?.name === 'pvideo');
if (player?.gameType !== 'mobile' || typeof player.setMobilePasteToCloud !== 'function'
        || typeof player.socketSend !== 'function' || !player.$el?.contains(document.querySelector('video')))
    return 'unavailable';
const dialog = document.querySelector('.confirm-shade > .run_clipborad');
if (dialog) {
    const message = dialog.querySelector('.cofirm-msg')?.textContent.trim();
    const echo = message === '粘贴板有新内容，是否需要复制到手机上';
    if (!echo && message !== '粘贴板有新内容，是否需要复制到云端') return 'unavailable';
    dialog.parentElement.click();
    return echo ? 'echo' : 'dismissed';
}
if (!arguments.length) return 'clear';
try {
    return player.socketSend('input', {cmd: '29 ' + arguments[0]}) === false ? 'unavailable' : 'sent';
} catch {
    return 'unavailable';
}
"""


class NeteaseCloudError(WebCloudError):
    """保留明确的网易状态，不将失败伪装为可用画面。"""


def read_duration(text):
    """只解析明确标注为剩余的时长，避免把会员广告中的时长当作余额。"""
    match = re.search(r"(?:今日剩余|剩余[：:]?)\s*(?:(\d+)小时)?\s*(\d+)分钟", text)
    return (int(match[1] or 0) * 3600 + int(match[2]) * 60) if match else None


def interruption(text):
    if re.search(r"(?:时长|时间).{0,8}(?:耗尽|用完|已到)|(?:时长|时间).{0,8}不足(?!\s*[1-9]\d*\s*(?:分钟|秒|小时))|免费.{0,8}结束|体验.{0,5}结束", text):
        return "time_exhausted"
    if re.search(r"操作过于频繁|操作太频繁", text):
        return "rate_limited"
    if re.search(r"(?:网络|连接).{0,8}(?:断开|中断|异常|失败)|掉线|重新连接|重连|(?:已经|已)自动退出", text):
        return "disconnected"
    # 全页文本也包含“免排队”广告、入口按钮和选区时的预计等待时间。
    # 已入队的状态和退出按钮优先，即使选区弹窗仍在遮罩后面。
    if re.search(r"(?:正在(?:为您|为你)?|已进入|取消|退出|离开)排队|排队中", text):
        return "queue"
    if "请选择服务器" not in text and "进入游戏" not in text:
        if re.search(r"前面还有\s*\d+\s*(?:人|位|名|个玩家)|预计等待(?:时间)?[：:\s]*\d+\s*(?:小时|分钟|秒)", text):
            return "queue"
    return None


class NeteaseCloudController(GameControllerBase):
    def __init__(self, cfg, logger=None):
        super().__init__(logger=logger)
        self.cfg = cfg
        self.driver = None
        self._lock = RLock()
        self._touch_down = False
        self._point = (0, 0)
        self._reset_video()
        self._reconnects = 0
        self._next_status = 0
        self._free_deadline = None
        self._profile = session.profile_dir()
        self._state = self._profile / "state.json"
        self._lease = None
        self._cancel = None
        self._headless = True
        atexit.register(self.close)

    def _value(self, name, default=None):
        return self.cfg.get_value(name, default)

    def _sleep(self, seconds):
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            self._checkpoint()
            time.sleep(min(.2, max(0, until - time.monotonic())))

    def _checkpoint(self):
        if self._cancel is not None and self._cancel.is_set():
            raise NeteaseCloudError("cancelled", tr("已结束网易登录准备"))
        pause_ctl.checkpoint()

    @contextmanager
    def _browser_errors(self):
        try:
            yield
        except (WebDriverException, HTTPError):
            raise NeteaseCloudError("browser_error", tr("网易浏览器连接失败，请检查网络、Chrome / Chromium 和驱动后重试")) from None

    def _cdp(self, method, args):
        return self.driver.execute_cdp_cmd(method, args)

    def _text(self):
        return self.driver.execute_script("return document.body?.innerText || ''")

    def _click(self, text):
        # 用真实点击而非删除遮罩；只允许调用方列出的免费进入/关闭按钮。
        candidates = self.driver.find_elements(By.XPATH, f"//*[normalize-space(text())='{text}']")
        for element in candidates:
            if element.is_displayed() and element.is_enabled():
                try:
                    element.click()
                    return True
                except (ElementClickInterceptedException, StaleElementReferenceException):
                    return False
        return False

    def _mode(self, mobile):
        width, height = RESOLUTION
        self._cdp("Network.setUserAgentOverride", {
            "userAgent": ANDROID_UA if mobile else DESKTOP_UA,
            "platform": "Android" if mobile else "Linux x86_64",
        })
        self._cdp("Emulation.setTouchEmulationEnabled", {"enabled": mobile, "maxTouchPoints": 1})
        self._cdp("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile,
            "screenWidth": width, "screenHeight": height,
            "screenOrientation": {"type": "landscapePrimary", "angle": 90},
        })
        # 网易会按打开时的窗口布局。Windows 可能限制 Chrome 外窗，先核对实际网页视口。
        if not mobile:
            viewport = self.driver.execute_script("return [innerWidth, innerHeight]")
            if tuple(viewport) != RESOLUTION:
                raise NeteaseCloudError("video_geometry", tr("网易启动视口异常 {viewport}，已停止进入游戏").format(viewport=viewport))

    def _import_state(self):
        source = self._value("netease_cloud_state_path")
        source = Path(source).expanduser() if source else self._state
        if not source.is_file():
            return
        self._apply_state(source)

    def _apply_state(self, source):
        # 浏览器可能已跳转到登录/验证页，写入时还需在同一段脚本中复核来源。
        if not self.driver.current_url.startswith(session.ORIGIN + "/"):
            raise NeteaseCloudError("unexpected_origin", tr("当前页面不是网易云游戏，已停止导入登录态，请检查浏览器页面"))
        try:
            state = session.read_state(source)
        except ValueError as error:
            raise NeteaseCloudError("invalid_state", str(error)) from None
        # 导入新账号时也清除此专用浏览器里旧账号的 cookie/localStorage。
        self._cdp("Network.clearBrowserCookies", {})
        if state["cookies"]:
            self._cdp("Network.setCookies", {"cookies": state["cookies"]})
        applied = self.driver.execute_script("""
            if (location.origin !== arguments[0]) return false;
            localStorage.clear();
            for (const e of arguments[1]) localStorage.setItem(e.name, e.value);
            return true;
        """, session.ORIGIN, state["origins"][0]["localStorage"])
        if applied is not True:
            raise NeteaseCloudError("unexpected_origin", tr("当前页面不是网易云游戏，已停止导入登录态，请检查浏览器页面"))

    def _save_state(self):
        # 临时文件从创建起就是 0600；不记录 cookie、localStorage 或播放器 URL。
        if not self.driver or not self.driver.current_url.startswith(session.ORIGIN + "/"):
            return
        state = {"cookies": self.driver.get_cookies(), "origins": [{
            "origin": session.ORIGIN,
            "localStorage": self.driver.execute_script(
                "if (location.origin !== arguments[0]) return [];"
                "return Object.keys(localStorage).map(name=>({name,value:localStorage.getItem(name)}))", session.ORIGIN),
        }]}
        # 没有完成网易登录时不覆盖上一次有效状态。
        if any(e["name"] == "NCG-token" and e["value"] for e in state["origins"][0]["localStorage"]):
            session.write_state(self._state, state)

    def _open_browser(self, *, headless=None, allow_login=False):
        lease = session.session_lock(self._profile)
        try:
            lease.__enter__()
        except ValueError as error:
            raise NeteaseCloudError("session_busy", str(error)) from None
        self._lease = lease
        self._headless = bool(self._value("browser_headless_enable", True) if headless is None else headless)
        self._free_deadline = None
        self._reconnects = 0
        self._next_status = 0
        options = Options()
        if self._headless:
            options.add_argument("--headless=new")
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            options.add_argument("--no-sandbox")
        options.add_argument("--autoplay-policy=no-user-gesture-required")
        options.add_argument(f"--window-size={RESOLUTION[0]},{RESOLUTION[1]}")
        options.add_argument(f"--user-data-dir={self._profile / 'browser'}")
        binary = os.getenv("MARCH7TH_BROWSER_PATH")
        driver = os.getenv("MARCH7TH_DRIVER_PATH")
        if not binary and not driver:
            # 复用发布包 / Docker 已下载的 Chrome，不改动官方控制器的配置或启动逻辑。
            from module.game.cloud import CloudGameController
            managed_browser = CloudGameController._get_integrated_browser_path()
            managed_driver = CloudGameController._get_integrated_driver_path()
            if Path(managed_browser).is_file() and Path(managed_driver).is_file():
                binary, driver = managed_browser, managed_driver
        if binary:
            options.binary_location = binary
        self.driver = webdriver.Chrome(options=options, service=Service(executable_path=driver))
        self.driver.set_page_load_timeout(45)
        self.driver.set_script_timeout(5)
        self.driver.command_executor._client_config.timeout = 50
        self._cdp("Page.addScriptToEvaluateOnNewDocument", {"source": _PLAYER_GUARD_SCRIPT})
        self._mode(False)
        self.driver.get(session.ORIGIN + "/")
        try:
            if self._state.exists():
                self._load_saved_state()
            else:
                self._import_state()
        except NeteaseCloudError as error:
            if not allow_login or error.code != "invalid_state":
                raise
            self._cdp("Network.clearBrowserCookies", {})
            self.driver.execute_script("if (location.origin === arguments[0]) localStorage.clear()", session.ORIGIN)
            self.log_warning("本机网易登录态无法读取，请在浏览器中重新登录")
        self.driver.refresh()

    def start_game_process(self, *, deadline=None):
        with self._lock, self._browser_errors():
            if self.driver:
                return self._health()
            try:
                self._open_browser()
                self._enter(deadline=deadline)
                self._save_state()
                return True
            except BaseException:
                self.close()
                raise

    def _load_saved_state(self):
        self._apply_state(self._state)

    def prepare_login(self, cancel, progress):
        """GUI 的手动准备流程；不输入账号密码，不点击任何验证码按钮。"""
        self._cancel = cancel
        try:
            self._open_browser(headless=False, allow_login=True)
            progress(tr("请在浏览器中登录网易账号。输入手机号后选择“密码登录”。登录后将进入普通区并使用免费时长。"))
            self._enter()
            self._save_state()
            progress(tr("播放器已打开。请手动完成游戏内登录并进入主界面，再点击“完成并关闭浏览器”。"))
            # 给游戏内手动登录留出时间；始终有超时和取消出口。
            until = time.monotonic() + max(30, float(self._value("netease_cloud_start_timeout", 180)))
            while time.monotonic() < until:
                self._sleep(1)
                if interruption(self._text()) == "time_exhausted":
                    self._raise_status("time_exhausted")
            raise NeteaseCloudError("login_timeout", tr("网易登录准备已超时，浏览器已关闭。需要时可重新打开"))
        except NeteaseCloudError as error:
            if error.code != "cancelled":
                raise
        except (WebDriverException, HTTPError):
            raise NeteaseCloudError("browser_error", tr("网易登录窗口已关闭或连接失败，请重新打开登录准备")) from None
        finally:
            self.close()
            self._cancel = None

    def _enter(self, *, deadline=None):
        budget = max(30, float(self._value("netease_cloud_start_timeout", 180)))
        deadline = deadline or time.monotonic() + budget
        queue_started = None
        queue_elapsed = 0
        max_queue = max(1, float(self._value("netease_cloud_queue_timeout", 600)))
        entered = False
        mobile = False
        self._reset_video()
        next_click = 0
        card_clicked = False
        while True:
            self._checkpoint()
            now = time.monotonic()
            waiting = queue_elapsed + (now - queue_started if queue_started is not None else 0)
            if now >= deadline + waiting:
                break
            text = self._text()
            status = interruption(text)
            if status in ("time_exhausted", "rate_limited"):
                self._raise_status(status)
            if status == "queue":
                if queue_started is None:
                    queue_started = time.monotonic()
                    stage = "播放器" if "/run.html" in self.driver.current_url else "游戏入口"
                    self.log_info(f"网易星铁正在排队（{stage}，累计最多等待 {max_queue:g} 秒）")
                if queue_elapsed + time.monotonic() - queue_started >= max_queue:
                    raise NeteaseCloudError("queue_timeout", tr("网易星铁排队超时，请稍后重试"))
                self._sleep(1)
                continue
            if queue_started is not None:
                queue_elapsed += time.monotonic() - queue_started
                queue_started = None
                self.log_info(f"网易排队提示已消失，累计等待 {queue_elapsed:.0f} 秒")
            if "/run.html" in self.driver.current_url:
                entered = True
                if not mobile:
                    self._mode(True)
                    self.driver.refresh()
                    mobile = True
                    continue
                self._dismiss_overlays()
                if self._video_ready():
                    self.log_info("网易星铁播放器已就绪（安卓版 / touch_720）")
                    return
            elif time.monotonic() >= next_click:
                if not self.driver.execute_script("return localStorage.getItem('NCG-token') || ''"):
                    if self._headless:
                        raise NeteaseCloudError("login_required", tr("网易登录态已失效，请在设置 › 运行方式 › 网易云游戏中重新准备登录或导入登录态"))
                    # 用户自己点击网站登录入口；不触碰任何登录/发码按钮。
                    card_clicked = False
                    self._sleep(1)
                    continue
                if not card_clicked and "请选择服务器" not in text:
                    for close in self.driver.find_elements(By.CSS_SELECTOR, ".confirm-shade [class*=close]"):
                        if close.is_displayed():
                            close.click()
                if "请选择服务器" in text:
                    self._select_normal_server()
                    # 有的账号选择区服后直接启动，有的仍需确认。
                    self._sleep(.5)
                    if "请选择服务器" in self._text():
                        self._click("马上游玩")
                elif "进入游戏" in text and "目前可限时体验" in text:
                    self._record_duration(text)
                    self._click("进入游戏")
                elif not card_clicked and "正在打开" not in text:
                    card_clicked = self._click_game_card()
                next_click = time.monotonic() + 3
            self._sleep(1)
        raise NeteaseCloudError("player_timeout" if entered else "entry_timeout",
                               tr("网易星铁未能在时限内输出连续视频帧，请检查登录、排队或网络"))

    def _click_game_card(self):
        # Chrome 默认把按钮滚到窗口底部，在 720p 下会被固定的会员推荐栏挡住。
        for card in self.driver.find_elements(By.CSS_SELECTOR, ".flex-box.position-dom"):
            try:
                if not card.is_displayed() or "崩坏：星穹铁道" not in card.text:
                    continue
                for button in card.find_elements(By.CSS_SELECTOR, ".g-Btn"):
                    if button.is_displayed() and button.is_enabled():
                        self.driver.execute_script(
                            "arguments[0].scrollIntoView({block:'center',inline:'nearest',behavior:'instant'})", button)
                        button.click()
                        return True
            except (ElementClickInterceptedException, StaleElementReferenceException):
                self.log_warning("网易游戏入口被遮挡或已更新，等待页面稳定后重试")
                return False
        return False

    def _select_normal_server(self):
        # 文字不绑定选择事件；只点真正的单选框，并确认选中，避免误入默认高配区。
        rows = self.driver.find_elements(By.CSS_SELECTOR, "li.serve_normal")
        for row in rows:
            if not row.is_displayed():
                continue
            radio = row.find_element(By.CSS_SELECTOR, ".serve_select")
            if "on" not in (radio.get_attribute("class") or "").split():
                radio.click()
                self._sleep(.2)
            if "on" not in (radio.get_attribute("class") or "").split():
                break
            # 对话框同时展示高配与普通区余额，只读取已选普通区。
            self._record_duration(row.text)
            return
        raise NeteaseCloudError("server_unavailable", tr("未能确认网易普通区已选中，已停止进入游戏"))

    def _record_duration(self, text):
        # 免费余额明确可见才允许启动；不点击任何会员/充值按钮。
        if re.search(r"剩余\s*(?:小于|不足)\s*1\s*分钟", text):
            raise NeteaseCloudError("time_insufficient", tr("网易剩余免费时长不足 1 分钟，已停止进入，请恢复免费时长后重试"))
        seconds = read_duration(text)
        if seconds is None:
            raise NeteaseCloudError("time_unknown", tr("未能读取网易剩余免费时长，停止进入游戏"))
        if seconds <= 0:
            self._raise_status("time_exhausted")
        self._free_deadline = time.monotonic() + seconds
        self.log_info(f"网易可用体验/免费时长约 {seconds // 60} 分钟")

    def _raise_status(self, status):
        messages = {
            "time_exhausted": tr("网易免费时长已用完或不足，请在时长恢复后重试"),
            "rate_limited": tr("网易提示操作过于频繁，已停止本次进入，请稍后重试"),
            "disconnected": tr("网易播放器连接中断，重连次数已用完，请检查网络后重试"),
        }
        raise NeteaseCloudError(status, messages[status])

    def _dismiss_overlays(self):
        self._protect_player()
        try:
            for frame in self.driver.find_elements(By.CSS_SELECTOR, "iframe"):
                if "/checkin/" not in (frame.get_attribute("src") or "") or not frame.is_displayed():
                    continue
                try:
                    self.driver.switch_to.frame(frame)
                    for close in self.driver.find_elements(By.CSS_SELECTOR, "button.pc_close"):
                        if close.is_displayed():
                            close.click()
                finally:
                    self.driver.switch_to.default_content()
            self._click("我知道了")
        except WebDriverException:
            # 关闭中的 iframe 可能已被前端销毁，下次探测继续处理。
            self.driver.switch_to.default_content()

    def _protect_player(self):
        # 重新确认样式，兼容页面刷新、重连以及前端重建节点/删除样式。
        self.driver.execute_script(_PLAYER_GUARD_SCRIPT)

    def _video(self):
        return self.driver.execute_script("""
            const v=document.querySelector('video'); if(!v) return null;
            const r=v.getBoundingClientRect(), view=window.visualViewport;
            return {x:r.x,y:r.y,w:r.width,h:r.height,width:v.videoWidth,height:v.videoHeight,
                    viewport:[view.width,view.height],scale:view.scale,
                    ready:v.readyState,time:v.currentTime};
        """)

    def _reset_video(self):
        self._geometry = self._candidate = None
        self._stable_frames = 0
        self._repair_started = None
        self._last_video_time = None
        self._video_advanced = time.monotonic()

    @staticmethod
    def _valid_geometry(v):
        width, height = RESOLUTION
        return (tuple(v["viewport"]) == RESOLUTION and v["scale"] == 1
                and v["x"] >= 0 and v["y"] >= 0
                and v["x"] + v["w"] <= width and v["y"] + v["h"] <= height
                and v["h"] > 0 and abs(v["w"] / v["h"] - 16 / 9) <= .01
                and v["height"] > 0 and abs(v["width"] / v["height"] - 16 / 9) <= .01)

    def _video_ready(self):
        """启动、重连和运行中共用同一套画面与输入坐标校验。"""
        video = self._video()
        now = time.monotonic()
        if not video or video["ready"] < 2:
            self._geometry = self._candidate = None
            return False
        previous = self._last_video_time
        self._last_video_time = video["time"]
        if previous != video["time"]:
            self._video_advanced = now
        if not self._valid_geometry(video):
            self._geometry = self._candidate = None
            detail = (f"视口 {video['viewport']}，显示 {video['w']:g}×{video['h']:g}，"
                      f"视频 {video['width']}×{video['height']}")
            if self._repair_started is None:
                self._repair_started = now
                self.log_warning(f"网易播放器布局异常（{detail}），暂停输入并恢复横屏")
                self._mode(True)
            elif now - self._repair_started >= 12:
                raise NeteaseCloudError("video_geometry", tr(
                    "网易播放器未恢复横屏 16:9（视口 {viewport}，显示 {display}，视频 {video}），已停止输入"
                ).format(viewport=video["viewport"], display=f"{video['w']:g}×{video['h']:g}",
                         video=f"{video['width']}×{video['height']}"))
            return False
        rect = tuple(video[k] for k in ("x", "y", "w", "h", "width", "height"))
        if rect != self._candidate or previous is None or video["time"] < previous:
            self._candidate = rect
            self._geometry = None
            self._stable_frames = 0
            return False
        if self._geometry is None:
            if video["time"] <= previous:
                return False
            self._stable_frames += 1
            if self._stable_frames < 3:
                return False
            # 黑屏时网络状态栏仍有文字，检查中间区域，避免误报就绪。
            image = self._capture_video(video)
            if image is None:
                return False
            w, h = image.size
            low, high = image.crop((w//8, h//8, w*7//8, h*7//8)).convert("L").getextrema()
            if high - low <= 24:
                return False
        self._repair_started = None
        self._geometry = video
        return True

    def _health(self):
        now = time.monotonic()
        if self._free_deadline is not None and now >= self._free_deadline:
            self._raise_status("time_exhausted")
        if now >= self._next_status:
            self._next_status = now + 2
            status = interruption(self._text())
            if status in ("time_exhausted", "rate_limited"):
                self._raise_status(status)
            self._dismiss_overlays()
            if status == "disconnected":
                self._reconnect()
                return False
        ready = self._video_ready()
        if now - self._video_advanced > 20:
            self._reconnect()
            return False
        return ready

    def _reconnect(self):
        if self._reconnects >= 2:
            self._raise_status("disconnected")
        self._reconnects += 1
        self._touch_down = False
        self.log_warning(f"网易播放器掉线，尝试重连（{self._reconnects}/2）")
        self._sleep(5)
        if "自动退出" in self._text():
            self._click("确定")
            self._sleep(1)
        if "/run.html" not in self.driver.current_url:
            self._mode(False)
            self.driver.get(session.ORIGIN + "/")
            self._enter(deadline=time.monotonic() + 60)
            return
        self._reset_video()
        self._mode(True)
        self.driver.refresh()
        until = time.monotonic() + 45
        while time.monotonic() < until:
            self._sleep(1)
            status = interruption(self._text())
            if status in ("time_exhausted", "rate_limited"):
                self._raise_status(status)
            self._dismiss_overlays()
            if self._video_ready():
                return
        self._video_advanced = time.monotonic() - 21

    def _capture_video(self, v):
        # 使用控制器自己的 CDP 会话。带 clip 的跨会话截图可能重置 Chrome 的模拟视口。
        data = self._cdp("Page.captureScreenshot", {"format": "png", "fromSurface": True,
                                                    "captureBeyondViewport": False})
        image = Image.open(BytesIO(base64.b64decode(data["data"]))).convert("RGB")
        if image.size != RESOLUTION:
            return None
        box = (v["x"], v["y"], v["x"] + v["w"], v["y"] + v["h"])
        if box == (0, 0, *RESOLUTION):
            return image
        return image.crop(box).resize(RESOLUTION, Image.Resampling.LANCZOS)

    def capture_frame(self, crop=(0, 0, 1, 1), *, prefer_frame=True, **_options):
        with self._lock, self._browser_errors():
            if not self.driver or not self._health():
                return False
            image = self._capture_video(self._geometry)
            if image is None:
                return False
            x, y, w, h = crop
            if not all(math.isfinite(n) for n in crop) or not (0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1):
                raise ValueError("无效的截图裁剪区域")
            left, top = int(x * 1280), int(y * 720)
            right, bottom = min(1280, int((x + w) * 1280)), min(720, int((y + h) * 720))
            return image.crop((left, top, right, bottom)), (left, top, right-left, bottom-top), 1

    def get_input_handler(self):
        from module.automation.adb_input import AdbInput
        return AdbInput(self)

    def _touch(self, action, x=None, y=None):
        if action != "up":
            if not all(math.isfinite(n) for n in (x, y)) or not (0 <= x < 1280 and 0 <= y < 720):
                raise ValueError("触摸坐标超出 1280×720")
            self._point = x, y
        if action == "up" and not self._touch_down:
            return True
        v = self._geometry
        points = [] if action == "up" else [{"x": v["x"] + self._point[0] * v["w"] / 1280,
                                             "y": v["y"] + self._point[1] * v["h"] / 720, "id": 0}]
        if action == "down":
            self._protect_player()
            point = points[0]
            hit_video = self.driver.execute_script("""
                const video = document.querySelector('video');
                return !!video && document.elementFromPoint(arguments[0], arguments[1]) === video;
            """, point["x"], point["y"])
            if hit_video is not True:
                raise NeteaseCloudError("input_obstructed",
                    tr("网易播放器的目标位置被网页浮层遮挡，已停止输入，请关闭浮层后重试"))
        self._cdp("Input.dispatchTouchEvent", {
            "type": {"down": "touchStart", "move": "touchMove", "up": "touchEnd"}[action],
            "touchPoints": points})
        self._touch_down = action != "up"
        return True

    def send_input(self, kind, **options):
        from module.automation.input_base import begin_input_dispatch, input_deadline_reached
        with self._lock, self._browser_errors():
            if kind == "touch" and options["action"] == "up":
                return self._touch("up") if self.driver else False
            pause_ctl.checkpoint()
            if not self.driver or input_deadline_reached(time.monotonic()) or not self._health():
                return False
            if not begin_input_dispatch(time.monotonic()):
                return False
            try:
                if kind == "tap":
                    self._touch("down", options["x"], options["y"])
                    self._sleep(.08)
                elif kind == "touch":
                    return self._touch(options["action"], options.get("x"), options.get("y"))
                elif kind == "swipe":
                    start, end = options["points"]
                    duration = options["duration_ms"] / 1000
                    self._touch("down", *start)
                    steps = max(1, math.ceil(duration / .025))
                    for i in range(1, steps + 1):
                        if input_deadline_reached(time.monotonic()):
                            return False
                        self._sleep(duration / steps)
                        self._touch("move", *(start[j] + (end[j]-start[j])*i/steps for j in (0, 1)))
                    self._sleep(options.get("hold_end_ms", 0) / 1000)
                else:
                    raise ValueError(kind)
                return True
            finally:
                if kind != "touch":
                    self._touch("up")

    def get_window_handle(self):
        return 1 if self.driver else 0

    def get_resolution(self):
        return RESOLUTION if self.driver else None

    def is_game_running(self):
        return self.driver is not None

    def switch_to_game(self):
        return self.is_game_running()

    def copy(self, text):
        """只在云手机报告剪贴板更新并关闭提示后允许粘贴，内容由兑换任务核对。"""
        from module.automation.input_base import begin_input_dispatch, input_deadline_reached

        if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9\u4e00-\u9fff]{1,64}", text):
            return False
        with self._lock, self._browser_errors():
            self._checkpoint()
            if not self.driver or input_deadline_reached(time.monotonic()) or not self._health():
                return False
            if not re.match(r"https://cg\.163\.com/run\.html(?:[?#]|$)", self.driver.current_url):
                return False
            if not begin_input_dispatch(time.monotonic()):
                return False
            if self.driver.execute_script(_CLIPBOARD_SCRIPT, text) != "sent":
                self.log_warning("网易云手机剪贴板不可用，已跳过当前兑换码")
                return False

            # 等待本次写入引起的反向提示及其关闭动画。掉线重连后不沿用上次的回执。
            echoed = False
            until = time.monotonic() + 4
            while time.monotonic() < until:
                self._sleep(.2)
                if input_deadline_reached(time.monotonic()) or not self._health():
                    return False
                state = self.driver.execute_script(_CLIPBOARD_SCRIPT)
                if state == "clear" and echoed:
                    return not input_deadline_reached(time.monotonic())
                if state == "echo":
                    echoed = True
                    self._sleep(.3)
                elif state not in ("clear", "dismissed"):
                    break
            self.log_warning("未能确认网易云手机剪贴板更新，已跳过当前兑换码")
            return False

    def describe_startup_error(self, error):
        return NeteaseCloudError(getattr(error, "code", "startup_timeout"),
                                tr("网易星铁尚未进入主界面，请检查游戏内是否需要登录或更新"))

    def close(self):
        with self._lock:
            if self.driver:
                try:
                    self._save_state()
                except (WebDriverException, HTTPError, OSError, ValueError):
                    pass
                finally:
                    try:
                        self.driver.quit()
                    except (WebDriverException, HTTPError):
                        pass
                    finally:
                        self.driver = None
                        self._touch_down = False
            if self._lease is not None:
                self._lease.__exit__(None, None, None)
                self._lease = None

    def stop_game(self):
        self.close()
        return True

    def finish_run(self, *, graceful=True):
        return self.stop_game()
