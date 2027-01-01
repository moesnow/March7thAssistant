from module.screen import screen
from module.automation import auto
from module.automation.automation import screenshot_retry_timeout
from module.automation.input_base import input_deadline, input_deadline_reached, limit_input_deadline
from module.config import cfg
from module.config.platform import get_control_backend
from module.connection_values import supports_touch_redemption
from module.logger import log
from module.game import get_game_controller
from module.game.adb_transport import AdbError
from utils.color import red, green, yellow
from tasks.base.task_steps import FATAL_GAME_ERRORS, optional_reward
from utils.pause import pause_ctl
import time
import json
import datetime
import sys
from typing import List, Dict, Optional
from module.notification import notif
from module.notification.notification import NotificationLevel


TOUCH_BUTTONS = (300 / 1280, 440 / 720, 680 / 1280, 90 / 720)
TOUCH_INPUT = (245 / 1280, 325 / 720, 790 / 1280, 52 / 720)
TOUCH_RESULT = (260 / 1280, 290 / 720, 760 / 1280, 125 / 720)
TOUCH_RESULT_TITLE = (570 / 1280, 235 / 720, 140 / 1280, 40 / 720)
TOUCH_CLOSE_DIALOG = (300 / 1280, 235 / 720, 680 / 1280, 295 / 720)
TOUCH_ERROR = (245 / 1280, 428 / 720, 790 / 1280, 36 / 720)
CLIPBOARD_PROMPT = ("请求从剪切板粘贴", "请求从剪贴板粘贴")
RESULTS = ("兑换成功", "兑换码已过期", "无效的兑换码", "兑换码已被使用", "已使用过同类型兑换码")


def _wait_for_paste(touch):
    target = "./assets/images/share/redemption/clear.png"
    if not touch:
        return auto.find_element(target, "image", 0.9, max_retries=6, retry_delay=0.5)
    # 部分 Android 首次读取剪贴板会多一层粘贴确认；不重复点击兑换框中的粘贴图标。
    allowed = False
    for _ in range(6):
        if auto.find_element(target, "image", 0.9, crop=TOUCH_INPUT):
            return True
        if not allowed and auto.find_element(CLIPBOARD_PROMPT, "text", include=True, crop=TOUCH_RESULT):
            allowed = auto.click_element("粘贴", "text", crop=TOUCH_BUTTONS)
        time.sleep(0.5)
    return False


def _find_result(touch):
    if not touch:
        return auto.find_element(RESULTS, "text", include=True)
    # 成功弹窗与输入框下方的失败提示条位置不同，避开可能含中文的兑换码本身。
    if auto.find_element("兑换提示", "text", crop=TOUCH_RESULT_TITLE):
        return auto.find_element(RESULTS, "text", include=True, crop=TOUCH_RESULT)
    return auto.find_element(RESULTS[1:], "text", include=True, crop=TOUCH_ERROR)


def _dismiss(touch):
    if not touch:
        return auto.press_key("esc")
    if auto.find_element("兑换提示", "text", crop=TOUCH_RESULT_TITLE):
        return auto.click_element("确认", "text", crop=TOUCH_BUTTONS)
    if auto.find_element(CLIPBOARD_PROMPT, "text", include=True, crop=TOUCH_RESULT):
        auto.click_element("不粘贴", "text", crop=TOUCH_BUTTONS)
    return auto.click_element("取消", "text", crop=TOUCH_BUTTONS)


def _matches_cloud_code(frame, expected):
    """只读当前帧中兑换框的文字，排除右侧清除图标。旧码、截断及识别失败均不提交。"""
    from module.ocr import ocr

    lines = ocr.recognize_multi_lines(frame.crop((245, 325, 980, 377))) or []
    return len(lines) == 1 and lines[0][1][0] == expected


def _submit_touch_code(expected_code=None):
    """网易须在提交帧核对云端粘贴的内容，只发一次确认。ADB 保留原有重试。"""
    attempts, retry_after = 0, 0.0
    max_attempts = 1 if expected_code is not None else 3
    mismatches = 0
    with limit_input_deadline(time.monotonic() + 45), screenshot_retry_timeout(2):
        deadline = input_deadline.get()
        while True:
            pause_ctl.checkpoint()
            if time.monotonic() >= deadline:
                return None
            try:
                if (attempts or expected_code is None) and _find_result(True):
                    result = auto.matched_text
                    pause_ctl.checkpoint()
                    if time.monotonic() < deadline:
                        return result
                    return None
                if attempts < max_attempts and time.monotonic() >= retry_after and screen.check_screen("redemption"):
                    # 页面、非空输入框和按钮取自同一张完整帧，避免点到结果弹窗的“确认”。
                    populated = auto.find_element("./assets/images/share/redemption/clear.png", "image", 0.9,
                                                  take_screenshot=False)
                    button = auto.find_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9,
                                               take_screenshot=False)
                    pause_ctl.checkpoint()
                    if (populated and 245 <= populated[0][0] < populated[1][0] <= 1035
                            and 325 <= populated[0][1] < populated[1][1] <= 377
                            and button and 300 <= button[0][0] < button[1][0] <= 980
                            and 440 <= button[0][1] < button[1][1] <= 530
                            and time.monotonic() < deadline):
                        if expected_code is not None and not _matches_cloud_code(auto.screenshot, expected_code):
                            mismatches += 1
                            if mismatches >= 3:
                                return False
                            time.sleep(0.3)
                            continue
                        pause_ctl.checkpoint()
                        if time.monotonic() >= deadline:
                            return None
                        attempts += 1
                        try:
                            delivered = auto.click_element_with_pos(button)
                            log.debug(f"提交兑换码 {attempts}/{max_attempts}：按钮={button}，点按回执={delivered}")
                        finally:
                            # 回执缺失也先留出响应时间；只有新画面仍为输入页才允许再次提交。
                            retry_after = time.monotonic() + 15
            except Exception as error:
                if isinstance(error, FATAL_GAME_ERRORS) and not (
                    getattr(error, "frame_only", False)
                    or getattr(error, "code", None) in ("frame_timeout", "frame_clock_unavailable")
                ):
                    raise
                log.debug(f"兑换提交结果暂未确认：{error}")
            time.sleep(min(0.3, max(0, deadline - time.monotonic())))


def _close_success_dialog():
    """兑换结果已保存，只重试关闭弹窗；点按、等待和识别共用时限。"""
    attempts, retry_after = 0, 0.0
    with limit_input_deadline(time.monotonic() + 15), screenshot_retry_timeout(2):
        deadline = input_deadline.get()
        while True:
            pause_ctl.checkpoint()
            if time.monotonic() >= deadline:
                break
            try:
                if screen.check_screen("menu"):
                    pause_ctl.checkpoint()
                    if time.monotonic() >= deadline:
                        break
                    log.info("切换到：手机菜单")
                    return True
                if attempts < 3 and time.monotonic() >= retry_after:
                    # 标题和按钮来自同一张新截图，避免误点其他弹窗的同名按钮。
                    title = auto.find_element("兑换提示", "text", crop=TOUCH_CLOSE_DIALOG)
                    if title and time.monotonic() < deadline:
                        button = auto.find_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9,
                                                   take_screenshot=False)
                        pause_ctl.checkpoint()
                        if (button and 440 <= button[0][1] < button[1][1] <= 530
                                and time.monotonic() < deadline):
                            attempts += 1
                            try:
                                delivered = auto.click_element_with_pos(button)
                                log.debug(f"关闭兑换成功弹窗 {attempts}/3：按钮={button}，点按回执={delivered}")
                            finally:
                                # 回执缺失也先等转场；只有新画面仍是原弹窗时才重发。
                                retry_after = time.monotonic() + 2
            except Exception as error:
                if isinstance(error, FATAL_GAME_ERRORS) and not (
                    getattr(error, "frame_only", False)
                    or getattr(error, "code", None) in ("frame_timeout", "frame_clock_unavailable")
                ):
                    raise
                log.debug(f"兑换成功弹窗关闭暂未确认：{error}")
            time.sleep(min(0.3, max(0, deadline - time.monotonic())))
    log.error("兑换已成功并已保存，但确认弹窗未能关闭，已中断本轮兑换")
    return False


REDEMPTION_CODE_URLS = (
    "https://m7a.top/assets/config/redemption_codes.json",
    "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/redemption_codes.json",
)
MIRRORCHYAN_REDEMPTION_API_URL = (
    "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
    "?user_agent=m7a_app&channel=stable"
)


def load_codes(path: str) -> List[Dict]:
    """加载兑换码列表（来自 JSON 文件）。"""
    with open(path, 'r', encoding='utf-8') as f:
        return json.load(f)


def load_codes_from_mirrorchyan(timeout: int = 10) -> list[dict]:
    """从 Mirror酱 公开接口的更新日志隐藏注释中解析兑换码列表（无 CDK 兜底）。"""
    import requests
    from module.update.redemption_manifest import parse_redemption_codes_comment

    resp = requests.get(MIRRORCHYAN_REDEMPTION_API_URL, headers=cfg.useragent, timeout=timeout)
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict) or data.get("code") != 0:
        raise ValueError(f"Mirror酱 返回异常状态: {data.get('code') if isinstance(data, dict) else type(data).__name__}")
    payload = data.get("data")
    if not isinstance(payload, dict):
        raise ValueError("Mirror酱 响应缺少 data 字段")
    release_note = payload.get("release_note")
    if not isinstance(release_note, str):
        raise ValueError("Mirror酱 响应缺少 release_note 字段")
    codes = parse_redemption_codes_comment(release_note)
    if codes is None:
        raise ValueError("Mirror酱 更新日志中缺少有效的兑换码隐藏注释")
    return codes


def load_codes_from_url(urls: list[str], *, mirrorchyan_fallback: bool = True) -> list[dict]:
    """
    并发从多个主 URL 获取 JSON 数据，全部失败后可选回退到 Mirror酱 隐藏注释：
    - 抗 DNS 劫持 / SNI 阻断 / 超时 / 证书错误 / 过滤非 JSON
    """
    import requests
    from requests.exceptions import (
        Timeout, ConnectionError, SSLError, TooManyRedirects
    )
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import json
    import threading

    stop_event = threading.Event()

    def fetch(url: str):
        if stop_event.is_set():
            return None
        try:
            resp = requests.get(url, headers=cfg.useragent, timeout=10)
            if stop_event.is_set():
                return None
            resp.raise_for_status()

            ct = resp.headers.get("Content-Type", "")
            mime = ct.split(";")[0].strip().lower()
            if mime not in ("application/json", "text/plain"):
                raise ValueError(f"非预期的 Content-Type: {ct}")

            try:
                data = resp.json()
            except json.JSONDecodeError:
                raise ValueError("JSON 解析失败")

            if not isinstance(data, list):
                raise ValueError("JSON 结构不符合预期")

            return data

        except (Timeout, ConnectionError, SSLError, TooManyRedirects) as e:
            if not stop_event.is_set():
                log.debug(f"[{url}] 网络错误: {e}")
        except Exception as e:
            if not stop_event.is_set():
                log.debug(f"[{url}] 数据异常: {e}")

        return None

    if urls:
        executor = ThreadPoolExecutor(max_workers=min(5, len(urls)))
        futures = {executor.submit(fetch, url): url for url in urls}

        try:
            for future in as_completed(futures):
                result = future.result()
                if result is not None:
                    stop_event.set()
                    executor.shutdown(wait=False, cancel_futures=True)
                    return result
        except Exception:
            stop_event.set()
            executor.shutdown(wait=False, cancel_futures=True)
            raise

        executor.shutdown(wait=False)

    if mirrorchyan_fallback:
        log.debug("主兑换码地址均不可用，尝试从 Mirror酱 更新日志隐藏注释获取兑换码")
        try:
            return load_codes_from_mirrorchyan()
        except Exception as e:
            log.debug(f"[Mirror酱兑换码兜底] 获取失败: {e}")

    raise RuntimeError("所有 URL 均不可用（可能被 DNS 劫持 / SNI 阻断 / 网络异常）")


def valid_codes_for_server(server: str, now: Optional[datetime.datetime] = None) -> List[str]:
    """返回指定服务器的未过期兑换码列表。"""
    codes, _ = query_valid_codes(server, now)
    return codes


def query_valid_codes(server: str, now: Optional[datetime.datetime] = None) -> tuple[List[str], bool]:
    """返回未过期兑换码和是否回退到了内置列表。expires_at 为 null 表示不过期。"""
    url = list(REDEMPTION_CODE_URLS)
    path = "assets/config/redemption_codes.json"
    try:
        codes = load_codes_from_url(url)
        used_builtin = False
    except Exception as e:
        log.warning(f"获取最新兑换码失败: {e}")
        codes = load_codes(path)
        used_builtin = True

    if now is None:
        now = datetime.datetime.now(datetime.timezone.utc)
    res = []
    for c in codes:
        if c.get("server") != server:
            continue
        exp = c.get("expires_at")
        if exp is None:
            res.append(c.get("code"))
            continue
        if exp.endswith("Z"):
            exp = exp.replace("Z", "+00:00")
        try:
            dt = datetime.datetime.fromisoformat(exp)
        except ValueError:
            log.warning(f"无法解析过期时间: {exp}，跳过该兑换码")
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        if dt > now:
            res.append(c.get("code"))
    return res, used_builtin


GLOBAL_USED_CODE_PREFIX = "global:"


def used_code_key(code: str, server: str) -> str:
    return f"{GLOBAL_USED_CODE_PREFIX}{code}" if server == "global" else code


_used_code_key = used_code_key


def used_codes_for_server(used: List[str], server: Optional[str]) -> List[str]:
    """提取指定服务器对应的已使用兑换码，展示时隐藏内部 global: 前缀。"""
    if server == "global":
        return [
            entry[len(GLOBAL_USED_CODE_PREFIX):]
            for entry in used
            if isinstance(entry, str) and entry.startswith(GLOBAL_USED_CODE_PREFIX)
            and entry[len(GLOBAL_USED_CODE_PREFIX):]
        ]
    if server == "cn":
        return [
            entry for entry in used
            if isinstance(entry, str) and not entry.startswith(GLOBAL_USED_CODE_PREFIX)
        ]
    return [
        entry[len(GLOBAL_USED_CODE_PREFIX):] if entry.startswith(GLOBAL_USED_CODE_PREFIX) else entry
        for entry in used
        if isinstance(entry, str)
    ]


def clear_used_codes_for_server(used: List[str], server: Optional[str]) -> List[str]:
    """仅清空指定服务器的已使用兑换码，保留另一服务器的记录。"""
    if server == "global":
        return [entry for entry in used if isinstance(entry, str) and not entry.startswith(GLOBAL_USED_CODE_PREFIX)]
    if server == "cn":
        return [entry for entry in used if isinstance(entry, str) and entry.startswith(GLOBAL_USED_CODE_PREFIX)]
    return []


def _resolve_redemption_server() -> str | None:
    backend = get_control_backend(cfg)
    if backend == "adb":
        from module.game_clients import get_game_client_server
        return get_game_client_server(cfg)
    if backend in ("cloud", "netease"):
        return "cn"
    if sys.platform == "win32":
        from utils.registry.star_rail_setting import get_server_by_registry
        return get_server_by_registry()
    return "cn"


class Redemption:
    @staticmethod
    def get():
        """尝试从本地或远程加载有效的兑换码，并兑换它们。"""
        log.hr("获取最新兑换码", 0)

        server = _resolve_redemption_server()
        if server is None:
            log.error("无法判断游戏服务器类型，跳过兑换码任务")
            return False

        try:
            codes = valid_codes_for_server(server)
        except Exception as e:
            log.warning(f"获取兑换码失败: {e}")
            return False

        # 判断哪些兑换码是未使用过的
        try:
            used = cfg.already_used_codes
        except AttributeError:
            used = []
        if used is None:
            used = []
        used_set = set(used)
        codes = [code for code in codes if _used_code_key(code, server) not in used_set]

        if not codes:
            log.info("没有找到有效的兑换码")
            log.hr("完成", 2)
            return True

        log.info(f"当前服务器类型为{"国服" if server == "cn" else "国际服"}，找到{len(codes)}个有效兑换码，开始尝试兑换")
        log.hr("完成", 2)
        completed = Redemption.start(codes=codes, send_notification=True)
        # 已使用、已过期等明确结果也会记录在已处理列表。超时或无法操作的兑换码留待下次。
        handled = set(getattr(cfg, "already_used_codes", None) or ())
        return completed and handled.issuperset(used_code_key(code, server) for code in codes)

    @staticmethod
    def start(codes: Optional[List[str]] = None, send_notification: bool = False, on_summary=None) -> bool:
        """使用给定的兑换码列表（若为 None，则使用配置中的 `cfg.redemption_code`）。on_summary 收到各类明确结果的个数。"""
        log.hr("准备使用兑换码", 0)

        codes_to_use = cfg.redemption_code if codes is None else codes

        if not codes_to_use:
            log.error("兑换码列表为空, 跳过任务")
            return False

        server = _resolve_redemption_server() or "cn"

        # 将成功使用的兑换码加入已使用列表并保存配置
        try:
            used = cfg.already_used_codes
        except AttributeError:
            used = []
        if used is None:
            used = []

        successful_codes = []
        confirmed_count = 0
        outcomes = {}
        backend = get_control_backend(cfg)
        touch = supports_touch_redemption(backend)
        confirm_options = {"crop": TOUCH_BUTTONS} if touch else {}
        paste_options = {"crop": TOUCH_INPUT, "max_retries": 3, "retry_delay": 0.5} if touch else {}

        for idx, code in enumerate(codes_to_use, start=1):
            pause_ctl.checkpoint()
            if touch and input_deadline_reached(time.monotonic()):
                log.error("兑换操作已超时，未确认的兑换码留待下次重试")
                return False
            log.info(f"开始使用兑换码: {green(code)} ({idx}/{len(codes_to_use)})")
            screen.change_to('redemption')
            game = get_game_controller()
            try:
                copied = game.copy(code)
            except AdbError as error:
                if error.code not in ("unsupported", "unknown_command"):
                    raise
                log.error(f"设备剪贴板不可用，跳过兑换码任务：{error}")
                return False
            if copied is False or (backend == "netease" and copied is not True):
                log.error(f"复制兑换码失败，未执行粘贴: {red(code)} ({idx}/{len(codes_to_use)})")
                continue
            if auto.click_element("./assets/images/share/redemption/paste.png", "image", 0.9, **paste_options):
                time.sleep(0.5)
                # 兑换窗口刚打开时画面可能尚未更新，单次检测会漏判；不重复粘贴，以免输入框内容叠加
                if _wait_for_paste(touch):
                    time.sleep(0.5)
                    if touch:
                        result = _submit_touch_code(code if backend == "netease" else None)
                        if input_deadline_reached(time.monotonic()):
                            log.error("兑换操作已超时，未确认的兑换码留待下次重试")
                            return False
                    else:
                        auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, **confirm_options)
                        time.sleep(1)
                        # 桌面端保留原有的结果等待；触屏端在上方统一管理提交、回执和重试。
                        result = None
                        for _ in range(10):
                            if _find_result(touch):
                                result = auto.matched_text
                                break
                            time.sleep(1)
                    if result:
                        confirmed_count += 1
                        outcomes[result] = outcomes.get(result, 0) + 1
                    if result == "兑换成功":
                        log.info(f"兑换码使用成功: {green(code)} ({idx}/{len(codes_to_use)})")
                        used_key = _used_code_key(code, server)
                        if used_key not in used:
                            used.append(used_key)
                            successful_codes.append(code)
                            cfg.set_value("already_used_codes", used)
                        if not touch:
                            auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, **confirm_options)
                    elif result:
                        log.info(f"{result}: {yellow(code)} ({idx}/{len(codes_to_use)})")
                        used_key = _used_code_key(code, server)
                        if used_key not in used:
                            used.append(used_key)
                            cfg.set_value("already_used_codes", used)
                        _dismiss(touch)
                    else:
                        if result is False:
                            log.warning("网易云手机输入框内容与兑换码不符或无法识别，未提交，留待下次重试")
                        else:
                            log.warning(f"兑换结果检测超时: {yellow(code)} ({idx}/{len(codes_to_use)})")
                        _dismiss(touch)
                    if touch and result == "兑换成功":
                        if not _close_success_dialog():
                            return False
                    else:
                        screen.wait_for_screen_change('menu')
                    time.sleep(3)
                else:
                    log.error(f"兑换码使用失败: {red(code)} ({idx}/{len(codes_to_use)})")
                    _dismiss(touch)
                    screen.wait_for_screen_change('menu')
                    time.sleep(3)
            else:
                log.error(f"兑换码使用失败: {red(code)} ({idx}/{len(codes_to_use)})")

        if successful_codes:
            msg = f"成功使用了{len(successful_codes)}个兑换码: \n{'\n'.join(successful_codes)}"
            msg_parts = msg.split('\n')
            for part in msg_parts:
                if part.strip():  # 确保非空字符串
                    log.info(part.strip())
            if send_notification:
                with optional_reward("兑换码成功通知"):
                    notif.notify(content=msg, level=NotificationLevel.ALL)

            with optional_reward("兑换码邮件奖励"):
                if touch:
                    from tasks.touch.rewards import claim_mail
                    claim_mail()
                else:
                    # 电脑版领奖模块不随安卓 App 打包，只在这条分支导入。
                    import tasks.reward as reward
                    reward.start_specific("mail")
        elif confirmed_count == len(codes_to_use):
            log.info("所有兑换码均已处理")
        else:
            log.info("没有成功使用任何兑换码")
        if confirmed_count < len(codes_to_use):
            log.warning(f"仍有{len(codes_to_use) - confirmed_count}个兑换码未确认结果，留待下次重试")
        if on_summary is not None and outcomes:
            names = sorted(outcomes, key=lambda name: RESULTS.index(name) if name in RESULTS else len(RESULTS))
            on_summary("，".join(f"{name} {outcomes[name]} 个" for name in names))
        log.hr("完成", 2)
        return confirmed_count == len(codes_to_use)
