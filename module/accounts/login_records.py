"""游戏登录框里「保留的登录记录」：整理和比对脱敏账号，按一帧画面的文字决定下一步。

这里只处理文字和坐标，不碰游戏，坐标是 1920×1080 设计分辨率，对应国服电脑客户端：
标题页右侧「登出」→ 弹窗确认选中「退出并保留登录记录」→「退出」→ 登录框展开记录 → 点目标号码 →「进入游戏」。

安全规则：
- 不点「退出并清除登录记录」；保留那一项没选中时先选中，确认不了就取消登出。
- 记录列表只点号码文字。右侧同一列是各条记录的删除按钮，登录框右上角是关闭按钮，都不点。
- 标题页右侧最下面的「退出」是退出游戏，只在登出弹窗里找「退出」按钮。
- 出现安全验证、手机号或验证码页立即停下，保留现场。
"""

import re
import time
import unicodedata
from dataclasses import dataclass, replace

from .errors import AccountError

# 区域：x, y, 宽, 高
RIGHT_BUTTONS = (1740, 0, 180, 620)  # 公告、设置、登出或登入，最下面的「退出」是退出游戏
DIALOG = (600, 300, 720, 700)  # 登录框、记录列表、登出弹窗
BANNER = (520, 110, 880, 150)  # 「账号，欢迎进入游戏」
BOTTOM = (520, 760, 880, 320)  # 「点击进入」「开始游戏」
CENTER = (400, 150, 1120, 800)  # 安全验证一类的弹窗
TRIANGLE_X = 1198  # 登录框号码右侧的下拉三角；展开后同一列往下是各条记录的删除按钮
ROW_CLICK_MAX_X = 940  # 点记录行时不越过登录框中线
# B 服（Bilibili SDK 登录窗）切换流程的坐标参考任务包，同样换算到 1920×1080 设计坐标。
BILI_PHONE = (round(0.0395 * 1920), round(0.0745 * 1080))  # 标题页左上角手机图标
BILI_EXIT_ACCOUNT = (round(0.9689 * 1920), round(0.9266 * 1080))  # 「退出账号」
BILI_SELECT = (round(0.5099 * 1920), round(0.4097 * 1080))  # 「同意」后的账号入口
# B 服「登录记录」弹窗（com.gsc.login_record.LoginRecordActivity）坐标，按 1280×720 虚拟屏换算到 1920×1080。
BILI_TRIANGLE_X = 1209  # 账号行右侧下拉三角
BILI_RECORD_Y = 444  # 账号行高度
BILI_LOGIN_BUTTON = (960, 605)  # 蓝色「登录」按钮中心
BILI_ACCOUNT_AREA = (640, 390, 620, 420)  # 展开后的账号列表区域
BILI_LOGIN_AREA = (890, 520, 190, 140)  # B 服「登录」按钮区域
# B 服账号列表只占登录记录卡片中间一块，不能沿用官服整屏的滑动位置；
# 在 B 服账号区域内部从列表底部滑到顶部。
BILI_SCROLL_PATH = (
    BILI_ACCOUNT_AREA[0] + BILI_ACCOUNT_AREA[2] // 2,
    BILI_ACCOUNT_AREA[1] + BILI_ACCOUNT_AREA[3] - 30,
    BILI_ACCOUNT_AREA[0] + BILI_ACCOUNT_AREA[2] // 2,
    BILI_ACCOUNT_AREA[1] + 30,
)  # 账号列表下滑路径
# 官服「游戏内切换账号」入口，按实机 1280×720 虚拟屏截图换算到 1920×1080 设计坐标。
# 正确路径：主界面左上角手机图标 → 手机菜单右侧栏最下角的电源/退出按钮 →
# 「提示 是否返回登录页面？」的「确认」→ 标题页右侧「登出」→「确认切换账号？」的「确认」→
# 未登录标题页右侧「登入」展开登录框。
# 手机菜单的退出按钮是没有文字的电源图标，实机 1280×720 中心约 (1237, 650)，OCR 读不到文字。
CN_IN_GAME_PHONE = BILI_PHONE  # (76, 80) 左上角手机图标
CN_IN_GAME_EXIT_AREA = (1660, 560, 260, 520)  # 右侧栏，读到「退出」文字时优先按文字位置点
CN_IN_GAME_EXIT = (1856, 975)
CN_IN_GAME_CONFIRM_AREA = (960, 520, 560, 280)  # 「是否返回登录页面？」与「确认切换账号？」弹窗的确认按钮
CN_IN_GAME_RETURN_CONFIRM = (1220, 704)  # 「是否返回登录页面？」弹窗的「确认」
CN_IN_GAME_CONFIRM = (1162, 601)  # 「确认切换账号？」弹窗的「确认」
CN_IN_GAME_LOGOUT_AREA = (1700, 100, 220, 500)  # 标题页右侧「登出/登入」
CN_IN_GAME_LOGOUT = (1805, 260)  # 未登录标题页右侧「登入」
CN_IN_GAME_TITLE_LOGOUT = (1806, 381)  # 已登录标题页右侧「登出」
# 已进入登录流程的画面：出现这些画面就交回常规登录记录流程，不再按游戏内入口处理。
CN_IN_GAME_LOGIN_SCREENS = ("return_login", "confirm_switch", "logout_dialog", "credentials", "logged_out",
                            "record_box", "record_list", "welcome", "verification", "bilibili")
# 原尺寸识别时，星号旁边的数字偶尔被吞掉（155******22 认成 155*****2），这两块有号码时放大重认一次。
ZOOM_AREAS = (DIALOG, BANNER)

STARS = str.maketrans({c: "*" for c in "＊∗⁎✱✲✳※٭"})
# OCR 容易认混的字，比对账号前两边都换成同一个：邮箱里的字母 o 常被认成 0，l、i 常被认成 1，点被认成逗号。
LOOKALIKES = str.maketrans({"o": "0", "i": "1", "l": "1", "|": "1", ",": ".", "。": "."})
VERIFY_WORDS = ("安全验证", "滑块", "拼图", "图形验证", "人机验证", "完成验证", "依次点击", "拖动")
CREDENTIAL_WORDS = ("手机号", "验证码", "密码", "扫码", "二维码", "注册")
# 源代码进入游戏状态机处理的异常状态：这些画面出现时切号状态机只等待，
# 不能按登录记录坐标下滑或误报「登录记录里没有这个账号」。
STARTUP_EXCEPTION_WORDS = (
    "隐私政策", "隐私协议", "登录异常", "登入異常", "网络异常", "網路異常",
    "确认退出游戏", "確認退出遊戲", "是否退出游戏", "资源更新", "正在下载",
    "校验资源", "选择要使用的应用", "1001_3",
)
# 启动 logo、健康游戏忠告、游戏前详阅等启动画面，不能当登录记录或标题页处理。
BOOT_WORDS = ("游戏前详阅", "抵制不良游戏", "健康游戏忠告", "拒绝盗版游戏", "适宜年龄")
TIME_PATTERN = re.compile(r"刚刚|昨天|前天|\d+\s*(秒|分钟|小时|天|周|个月|月|年)前")
PHONE = re.compile(r"(?:\+?86)?(1\d{10})")
PHONE_WITH_EXTRA_MARK = re.compile(r"""(1[0-9]{2})\*+([0-9])[.,'":;。、“”‘’·]([0-9])""")
EMAIL = re.compile(r"([^@\s]+)@([^@\s]+\.[^@\s]+)")
EDGE = re.compile(r"^[^\w*]+|[^\w*]+$")
# 登录记录里除了手机号、邮箱，还有米游社登录产生的中文昵称；这些是界面用语，不是账号。
CJK = re.compile(r"[\u4e00-\u9fff]")
UI_WORDS = ("登录", "进入", "退出", "取消", "账号", "验证", "手机", "密码", "扫码", "二维码", "注册", "欢迎",
            "开始", "游戏", "星穹", "列车", "登出", "登入", "确认", "关闭", "点击", "公告", "设置",
            "bilibili", "哔哩哔哩", "mihoyo", "hoyoverse", "米哈游", "崩坏", "星穹铁道")
SWITCH_TIMEOUT = 180


def clean(text):
    """OCR 结果和用户输入统一成半角小写、去掉空白，星号的各种写法都当作 *。"""
    text = unicodedata.normalize("NFKC", str(text or "")).translate(STARS)
    return re.sub(r"\s+", "", text).lower()


def mask_hint(value):
    """把用户填写的账号整理成要保存的样子。完整的手机号和邮箱先遮挡，只留头尾。"""
    text = clean(value)
    if not text:
        return ""
    if len(text) > 64:
        raise ValueError("账号太长，请照游戏登录框里显示的样子填写")
    if "*" in text:
        parts = [part for part in re.split(r"\*+", text) if part]
        visible = sum(map(len, parts))
        # 手机号至少露出 3 位；中文昵称本身短，露出 2 个汉字也算有效。
        if text.startswith("*") or text.endswith("*") or len(parts) < 2 or not (
            visible >= 3 or (visible >= 2 and _has_letter(text))
        ):
            raise ValueError("请照游戏登录框里显示的样子填写，星号前后都要有字，合起来至少 3 个字，例如 138******66")
        return text
    phone = PHONE.fullmatch(text.replace("-", ""))
    if phone:
        digits = phone.group(1)
        return f"{digits[:3]}******{digits[-2:]}"
    email = EMAIL.fullmatch(text)
    if email:
        local, domain = email.groups()
        return f"{local[:1]}***@{domain}"
    if len(text) >= 2 and _has_letter(text):
        # 米游社登录的账号可能直接显示中文昵称，照原样保存。
        return text
    raise ValueError("请照游戏登录框里显示的样子填写，例如 138******66、邮箱或米游社昵称")


def _has_letter(text):
    return any(c.isalpha() for c in text)


def _key(text):
    return clean(text).translate(LOOKALIKES)


def _pattern(hint):
    text = _key(hint)
    parts = [re.escape(part) for part in re.split(r"\*+", text) if part]
    if not parts:
        return None
    return re.compile("^" + ".*".join(parts) + "$")


def _matches_account(hint, shown):
    """比对星号两边露出的部分，忽略星号个数和 OCR 容易认混的字符。"""
    pattern = _pattern(hint)
    text = EDGE.sub("", _key(shown))
    return bool(pattern and text and pattern.fullmatch(text))


def _matches_phone_with_mark(hint, shown):
    """原图和放大图都可能把 47 读成 4.7。只允许标准脱敏手机号的两位尾号间多一个标点。"""
    match = PHONE_WITH_EXTRA_MARK.fullmatch(clean(shown))
    return bool(match and clean(hint) == f"{match[1]}******{match[2]}{match[3]}")


def same_account(hint, shown):
    return _matches_account(hint, shown) or _matches_phone_with_mark(hint, shown)


def banner_account(text):
    """「137******20，欢迎进入游戏」里的账号部分。按「欢迎」切开，邮箱里的点被认成逗号也不会截断。"""
    head = unicodedata.normalize("NFKC", str(text or "")).split("欢迎", 1)[0]
    return head.strip().rstrip(",.、。").strip()


def _banner_verifiable(hint):
    """横幅显示的是游戏内昵称，只有手机号、邮箱与登录记录一致，能用来核对。"""
    text = clean(hint)
    return "@" in text or bool(re.fullmatch(r"\+?(?:86)?1[\d*]*\d", text))


@dataclass(frozen=True)
class Line:
    """一行 OCR 文字，坐标是 1920×1080 设计分辨率。"""

    text: str
    x: float
    y: float
    w: float
    h: float
    zoomed: str = ""  # 放大重认的读法，没有重认时为空

    @property
    def readings(self):
        return (self.text, self.zoomed) if self.zoomed else (self.text,)

    @property
    def cx(self):
        return self.x + self.w / 2

    @property
    def cy(self):
        return self.y + self.h / 2

    def inside(self, area):
        left, top, width, height = area
        return left <= self.cx <= left + width and top <= self.cy <= top + height


def _plain(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(text or "")))


def find(lines, text, area=None, *, exact=False):
    for line in lines:
        plain = _plain(line.text)
        if (plain == text if exact else text in plain) and (area is None or line.inside(area)):
            return line
    return None


def is_startup_exception(lines):
    """这一帧是否属于进入游戏状态机处理的异常画面（隐私政策、网络异常、资源更新等）。"""
    return any(any(word in _plain(line.text) for word in STARTUP_EXCEPTION_WORDS) for line in lines)


def _looks_like_account(text, hint=None):
    text = clean(text)
    if ("*" in text or "@" in text) and any(c.isalnum() for c in text):
        return True
    if hint and same_account(hint, text):
        return True
    # 中文昵称、纯英文/数字昵称（如 B 服的 gddydd）都算账号；排除时间、界面按钮一类文字。
    if len(text) < 2 or not (CJK.search(text) or any(c.isalpha() for c in text)):
        return False
    return not TIME_PATTERN.search(text) and not any(word in text for word in UI_WORDS)


def accounts_in(lines, hint=None):
    """登录框里像账号的行，从上到下。第一行是当前选中的账号。"""
    found = [line for line in lines if line.inside(DIALOG) and _looks_like_account(line.text, hint)
             and "欢迎" not in line.text]
    return sorted(found, key=lambda line: line.cy)


def zoom_areas(lines, hint=None):
    """这一帧里有账号、要放大重认的区域。"""
    return [area for area in ZOOM_AREAS
            if any(line.inside(area) and _looks_like_account(line.text, hint) for line in lines)]


def with_zoomed(lines, area, zoomed, hint=None):
    """把放大重认的读法记到区域里的账号行上，坐标仍用原来的。放大后一行可能拆成几段，同一行的从左到右拼起来。"""

    def same_row(line, piece):
        return (abs(piece.cy - line.cy) <= max(line.h, piece.h) / 2
                and line.x - line.h <= piece.cx <= line.x + line.w + line.h)

    merged = []
    for line in lines:
        if line.inside(area) and _looks_like_account(line.text, hint):
            text = "".join(piece.text for piece in sorted(zoomed, key=lambda piece: piece.x) if same_row(line, piece))
            if _looks_like_account(text, hint):
                line = replace(line, zoomed=text)
        merged.append(line)
    return merged


def shows_account(hint, line, match=same_account):
    """这一行是不是这个账号。原尺寸和放大重认的读法有一个对上就算。"""
    return any(match(hint, text) for text in line.readings)


def classify(lines, bilibili=False):
    """按这一帧的文字判断在哪个画面。几个画面同时出现时，弹窗优先。"""
    if any(any(word in _plain(line.text) for word in BOOT_WORDS) for line in lines):
        return "boot"
    central = [clean(line.text) for line in lines if line.inside(CENTER)]
    if any(word in text for text in central for word in VERIFY_WORDS):
        return "verification"
    if bilibili:
        # B 服「登录记录」弹窗与官服登录框一样走「下拉三角→选账号→登录」流程。
        title = find(lines, "登录记录") or find(lines, "登入記錄") or find(lines, "登錄記錄")
        if title:
            rows = accounts_in(lines, None)
            action = (find(lines, "切换其他账号") or find(lines, "切換其他帳號")
                      or find(lines, "登录", BILI_LOGIN_AREA, exact=True)
                      or find(lines, "登入", BILI_LOGIN_AREA, exact=True))
            if action:
                return "record_list" if len(rows) >= 2 else "record_box"
            # 下拉展开后「登录」「切换其他账号」被账号列表替换，只剩标题和账号行。
            return "record_list" if rows else "record_box"
    elif any("bilibili" in clean(line.text) or "哔哩哔哩" in line.text for line in lines):
        return "bilibili"
    # 手机菜单点「退出」后先弹「提示 是否返回登录页面？」（取消在左、确认在右）。
    if (find(lines, "返回登录页面") and find(lines, "取消", exact=True)
            and (find(lines, "确认", exact=True) or find(lines, "确定", exact=True))):
        return "return_login"
    # 点「登出」后游戏会先弹「确认切换账号？」（取消在左、确认在右），确认后才进登录记录。
    if (find(lines, "确认切换账号") and find(lines, "取消", exact=True)
            and (find(lines, "确认", exact=True) or find(lines, "确定", exact=True))):
        return "confirm_switch"
    dialog = [line for line in lines if line.inside(DIALOG)]
    if find(dialog, "退出登录") and find(dialog, "保留登录记录"):
        return "logout_dialog"
    if any(word in clean(line.text) for line in dialog for word in CREDENTIAL_WORDS):
        return "credentials"
    others = find(dialog, "登录其他账号")
    # 下拉列表展开后会出现多行账号；时间字样和「登录其他账号」都可能被下拉框遮挡或漏读。
    if (others and any(TIME_PATTERN.search(_plain(line.text)) for line in dialog)) or len(accounts_in(lines, None)) >= 2:
        return "record_list"
    if others and find(dialog, "进入游戏", exact=True):
        return "record_box"
    if find(lines, "欢迎进入游戏", BANNER):
        return "welcome"
    # 手机版右侧按钮的安全边距与电脑版不同，标题页只认唯一文字，不限制固定区域。
    if find(lines, "登出", exact=True) and (find(lines, "点击进入") or find(lines, "开始游戏")):
        return "title"
    if find(lines, "登入", exact=True):
        return "logged_out"
    return "other"


class LoginSwitch:
    """在游戏的登录界面里切到目标账号。每次 step 看一帧、最多点一下。

    step 返回 "acted"（点了东西，这一轮别再动）、"waiting"（不是切号要处理的画面，原流程只做通用弹窗）
    或 "done"（切号已经完成或不需要，交回原来的启动流程）。失败时抛出 AccountError。
    frame() 返回当前画面的 Line 列表；click(x, y) 点击设计坐标；
    checked(keep, clear) 返回两个单选框是否选中；on_expired() 在记录失效时记下登录过期；
    trace(screen) 在画面变化时记日志。
    """

    def __init__(self, hint, *, logout, frame, click, checked, allow_password=False, on_expired=None,
                 bilibili=False, in_game=False, triangle_x=TRIANGLE_X, swipe=None,
                 scroll_path=(960, 820, 960, 480), trace=None, clock=time.monotonic, timeout=SWITCH_TIMEOUT,
                 in_game_main=None, in_game_menu=None, phone_click=None, page_error_after=None):
        self.hint = hint or ""
        self.need_logout = bool(logout)
        self.allow_password = allow_password
        self.bilibili = bilibili
        self.in_game = in_game and not bilibili
        self._cn_entry = "phone" if self.in_game else None
        self.triangle_x = triangle_x
        self._scroll_path = scroll_path
        self._swipe = swipe
        self._scroll_stalls = 0
        self._last_scroll_rows = None
        self._other_since = None
        # 仅 Android 多账号传入：见过登录框/记录列表后在未知画面停留过久就报错，
        # 让上层触发杀后台重启切号；桌面端为 None，沿用原来的等待逻辑。
        self._page_error_after = page_error_after
        self.entered = False  # 已对目标账号点过「进入游戏」或「登录」
        self.saw_records = False
        self.password_fallback = False
        self.bili_started = False
        self.bili_stage = None
        self._bili_at = 0.0
        self._bili_select_at = 0.0
        self._bili_opened = False
        self._bili_picked = False
        self._frame, self._click, self._checked = frame, click, checked
        self._on_expired, self._trace, self._traced = on_expired, trace, None
        self._in_game_main = in_game_main or (lambda: False)
        self._in_game_menu = in_game_menu or (lambda: False)
        # 仅 Android 传入：复用主线 screen.click_screen('main') 按模板定位手机图标点一次，
        # 不用固定坐标反复点同一位置（手机菜单页同位置也有图标，容易多点点错）。
        self._phone_click = phone_click
        self._cn_phone_at = None
        self._cn_phone_retried = False
        self._clock, self._timeout = clock, timeout
        self._deadline = None
        self._tries, self._last = {}, {}

    def step(self):
        lines = self._frame()
        if self._cn_entry not in (None, "done"):
            result = self._step_cn_in_game(lines)
            if result is not None:
                return result
            self._cn_entry = "done"
        screen = classify(lines, bilibili=self.bilibili)
        if screen != "other":
            self._other_since = None
        if self._trace is not None and screen != self._traced:
            self._traced = screen
            self._trace(screen)
        if screen == "welcome":
            return self._on_welcome(lines)
        if (self.entered or not self.need_logout) and screen in ("other", "title"):
            # B 服点「登录」后先等欢迎横幅核对账号，避免登错号；横幅不来时短暂等待后交回原流程。
            if self.bilibili and self.entered and self._clock() - self._last.get("bili_login", 0) < 15:
                return "acted"
            # 不需要切号，或者已经对目标账号点过「进入游戏」：交回原来的启动流程。
            return "done"
        if screen != "other" and self._deadline is None:
            self._deadline = self._clock() + self._timeout
        if self._deadline is not None and self._clock() > self._deadline:
            raise AccountError("account_switch_failed", "游戏内切换账号超时，已保留游戏现场")
        return getattr(self, "_on_" + screen)(lines)

    def _act(self, key, limit, cooldown, x, y):
        now = self._clock()
        if now - self._last.get(key, float("-inf")) < cooldown:
            return "waiting"
        if self._tries.get(key, 0) >= limit:
            raise AccountError("account_switch_failed", "游戏内切换账号时，同一步重复多次没有反应，已保留游戏现场")
        self._tries[key] = self._tries.get(key, 0) + 1
        self._last[key] = now
        self._click(x, y)
        return "acted"

    def _require_hint(self):
        if not self.hint:
            raise AccountError(
                "account_no_login_record", "还没有填写「登录记录中的账号」，请在账号页的账号详情里填写"
            )

    def _on_other(self, lines):
        if is_startup_exception(lines):
            return "waiting"
        # 已见过登录框/记录列表但下拉展开后的画面 OCR 认不出时，继续下滑找目标账号。
        if self.saw_records and self._scroll_records(lines):
            self._other_since = None
            return "acted"
        if self._page_error_after is not None and self.saw_records:
            # 流程已经深入到登录界面却长时间停在识别不了的画面：多半是偶发弹窗盖住了页面，
            # 按固定坐标继续点只会白点，报错交回上层触发杀后台重启切号。
            now = self._clock()
            if self._other_since is None:
                self._other_since = now
            elif now - self._other_since >= self._page_error_after:
                raise AccountError(
                    "account_page_unknown",
                    "切换账号时画面长时间无法识别，可能被异常页面挡住，已保留游戏现场",
                )
        return "waiting"

    def _on_boot(self, lines):
        # 启动 logo、健康游戏忠告、游戏前详阅、加载画面：还没到登录界面，继续等。
        return "waiting"

    def _on_verification(self, lines):
        raise AccountError("account_verification", "游戏要求安全验证，请本人完成后再运行，已保留游戏现场")

    def _on_bilibili(self, lines):
        raise AccountError("account_unsupported", "B 服客户端不支持游戏内切换账号，请在账号页改用登录快照", 2)

    def _trace_stage(self, stage):
        if self._trace is not None:
            self._trace(stage)

    def _step_cn_in_game(self, lines):
        """官服游戏内切换入口（不杀进程）：手机图标→右侧「退出」→「确认」→标题页「登入」展开登录框。

        每一步都先确认画面真的到了对应的游戏界面再点，读不到时也只用上一个已确认画面的固定坐标兜底：
        - 游戏还在启动、加载或停在标题页时不点任何东西，返回 "idle" 让原启动流程点「点击进入」，
          等真正进入游戏主界面后再开始局内切号；不会在启动画面或登录页上盲点手机菜单。
        - 已经出现登录框、确认弹窗、未登录标题页等登录界面时直接交回常规登录记录流程。
        """
        if is_startup_exception(lines):
            return "waiting"
        screen = classify(lines)
        if self._deadline is not None and self._clock() > self._deadline:
            raise AccountError("account_switch_failed", "游戏内切换账号超时，已保留游戏现场")
        stage = self._cn_entry
        # 主界面/手机菜单都由图像识别互斥判定；手机页面里同一位置也有图标，不能靠单个模板猜主界面。
        # 菜单页的 OCR 可能被误判成登录记录，所以图像判定不能按 OCR 分类跳过。
        if stage in ("phone", "exit"):
            in_menu, in_main = self._in_game_menu(), self._in_game_main()
        else:
            in_menu, in_main = False, False
        if stage == "exit" and self._page_error_after is not None and screen == "other" \
                and not in_menu and not in_main:
            # 点过手机后既不是手机菜单也不是主界面，卡在异常页面（如活动弹窗）时触发保底，
            # 不再继续盲点坐标；stage == "phone" 时主界面 OCR 常只有「12+」被判为 other，不能计时。
            now = self._clock()
            if self._other_since is None:
                self._other_since = now
            elif now - self._other_since >= self._page_error_after:
                raise AccountError(
                    "account_page_unknown",
                    "切换账号时画面长时间无法识别，可能被异常页面挡住，已保留游戏现场",
                )
        elif screen != "other":
            self._other_since = None
        if stage == "phone":
            if in_main and not in_menu:
                self._require_hint()
                if self._deadline is None:
                    self._deadline = self._clock() + self._timeout
                self._trace_stage("cn_phone")
                if self._phone_click is not None:
                    # 复用主线 screen.click_screen('main')：按模板定位手机图标中心点一次，
                    # 匹配不到就不点，不用固定坐标在同一位置反复点。
                    if self._phone_click():
                        self._cn_phone_at = self._clock()
                        self._cn_entry = "exit"
                        return "acted"
                    return "waiting"
                result = self._act("cn_phone", 3, 10, *CN_IN_GAME_PHONE)
                if result == "acted":
                    self._cn_phone_at = self._clock()
                    self._cn_entry = "exit"
                return result
            if screen in CN_IN_GAME_LOGIN_SCREENS:
                return None
            return "idle"
        if stage == "exit":
            exit_line = self._exit_line(lines)
            if exit_line is not None and (in_menu or not self._phone_click):
                self._trace_stage("cn_exit")
                result = self._act("cn_exit", 4, 6, exit_line.cx, exit_line.cy)
                if result == "acted":
                    self._cn_entry = "confirm"
                return result
            if in_menu and self._clock() - (self._cn_phone_at or 0) >= 2:
                # 手机菜单已经展开但没读到「退出」文字，按实机量出的按钮坐标兜底。
                # 菜单页左上角同位置图标可能同时命中主界面模板，菜单优先，不能因此卡住。
                self._trace_stage("cn_exit")
                result = self._act("cn_exit_btn", 3, 8, *CN_IN_GAME_EXIT)
                if result == "acted":
                    self._cn_entry = "confirm"
                return result
            if in_main and not in_menu and not self._cn_phone_retried:
                # 抄主线 wait_for_screen_change：确认仍在原界面才补发一次，最多补发一次，
                # 不再用固定坐标反复点同一位置（手机页面同位置也有图标，容易点错）。
                self._cn_phone_retried = True
                self._trace_stage("cn_phone")
                if self._phone_click is not None:
                    clicked = bool(self._phone_click())
                    if clicked:
                        self._cn_phone_at = self._clock()
                    return "acted" if clicked else "waiting"
                result = self._act("cn_phone", 3, 10, *CN_IN_GAME_PHONE)
                if result == "acted":
                    self._cn_phone_at = self._clock()
                return result
            if screen in CN_IN_GAME_LOGIN_SCREENS:
                return None
            return "waiting"
        if stage == "confirm":
            confirm = (find(lines, "确认", CN_IN_GAME_CONFIRM_AREA, exact=True)
                       or find(lines, "确定", CN_IN_GAME_CONFIRM_AREA, exact=True))
            has_cancel = find(lines, "取消", exact=True) is not None
            return_login = find(lines, "返回登录页面")
            if screen in ("return_login", "confirm_switch") or return_login or (confirm is not None and has_cancel):
                self._trace_stage("cn_confirm")
                if confirm is not None:
                    result = self._act("cn_confirm", 4, 6, confirm.cx, confirm.cy)
                else:
                    point = CN_IN_GAME_RETURN_CONFIRM if return_login or screen == "return_login" else CN_IN_GAME_CONFIRM
                    result = self._act("cn_confirm_btn", 4, 6, *point)
                if result == "acted":
                    self._cn_entry = "logout"
                return result
            if self._in_game_menu():
                exit_line = self._exit_line(lines)
                if exit_line is not None:
                    result = self._act("cn_exit", 4, 6, exit_line.cx, exit_line.cy)
                else:
                    result = self._act("cn_exit_btn", 3, 8, *CN_IN_GAME_EXIT)
                return result
            if screen in ("logged_out", "title", "record_box", "record_list"):
                return None
            return "waiting"
        if stage == "logout":
            if screen in ("record_box", "record_list", "welcome", "credentials", "verification", "bilibili"):
                return None
            if screen in ("logged_out", "title"):
                button = (find(lines, "登出", CN_IN_GAME_LOGOUT_AREA, exact=True)
                          or find(lines, "登入", CN_IN_GAME_LOGOUT_AREA, exact=True))
                self._trace_stage("cn_logout")
                if button is not None:
                    result = self._act("cn_logout", 4, 6, button.cx, button.cy)
                else:
                    point = CN_IN_GAME_LOGOUT if screen == "logged_out" else CN_IN_GAME_TITLE_LOGOUT
                    result = self._act("cn_logout_btn", 3, 6, *point)
                if result == "acted":
                    self._cn_entry = "done"
                return result
            return "waiting"
        return None

    @staticmethod
    def _exit_line(lines):
        for line in lines:
            if line.inside(CN_IN_GAME_EXIT_AREA) and "退出" in _plain(line.text):
                return line
        return None

    def _step_bilibili(self, lines):
        """B 服登录窗：按参考流程「手机图标→退出账号→确认→同意→选账号→登录」，仍用同一套 OCR 与点按规则。"""
        if any(word in clean(line.text) for line in lines if line.inside(CENTER) for word in VERIFY_WORDS):
            raise AccountError("account_verification", "游戏要求安全验证，请本人完成后再运行，已保留游戏现场")
        welcome = find(lines, "欢迎进入游戏", BANNER)
        if welcome:
            readings = [banner_account(text) for text in welcome.readings]
            if self.hint and _banner_verifiable(self.hint):
                same = any(same_account(self.hint, text) for text in readings)
                if same and not self.entered:
                    return "done"
                if self.entered and not same:
                    shown = next((text for text in readings if text), "")
                    raise AccountError("account_mismatch", f"进入的是「{shown}」，不是「{self.hint}」，已停止本账号任务")
            if self.entered:
                return "done"
            return "acted" if self.bili_started else "waiting"
        if self._bili_title(lines):
            if self.entered:
                return "done"
            if not self.bili_started:
                self._require_hint()
                self.bili_started = True
                self._deadline = self._clock() + self._timeout
                self._bili_trace("bili_phone")
                return self._bili_do("bili_phone", 2, 4, *BILI_PHONE, stage="phone")
        if not self.bili_started:
            if any("退出账号" in _plain(line.text) or "退出帐号" in _plain(line.text)
                   or "同意" in _plain(line.text) and "账号" in _plain(line.text)
                   or "bilibili" in clean(line.text) or "哔哩哔哩" in line.text for line in lines):
                self._require_hint()
                self.bili_started = True
                self.bili_stage = "phone"
                self._deadline = self._clock() + self._timeout
            else:
                return "waiting"
        now = self._clock()
        if self._deadline is not None and now > self._deadline:
            raise AccountError("account_switch_failed", "游戏内切换账号超时，已保留游戏现场")
        if self.entered:
            return "acted"  # 已点登录，等游戏进入标题页或欢迎横幅

        # 明确写出的界面文字优先；重复点按由 _act 的冷却与次数上限兜底。
        exit_line = find(lines, "退出账号") or find(lines, "退出帐号")
        confirm = next((line for line in lines if _plain(line.text) in ("确认", "确定")), None)
        agree = find(lines, "同意")
        if exit_line and self.bili_stage in (None, "phone", "menu"):
            self._bili_trace("bili_exit")
            return self._bili_do("bili_exit", 3, 3, exit_line.cx, exit_line.cy, stage="exit")
        if confirm and self.bili_stage in (None, "phone", "exit"):
            self._bili_trace("bili_confirm")
            return self._bili_do("bili_confirm", 3, 3, confirm.cx, confirm.cy, stage="confirm")
        if agree and self.bili_stage in (None, "phone", "exit", "confirm"):
            self._bili_trace("bili_agree")
            result = self._bili_do("bili_agree", 3, 3, agree.cx, agree.cy, stage="agree")
            if result == "acted":
                self._bili_select_at = self._clock() + 6
            return result
        if self.bili_stage == "phone" and now - self._bili_at >= 10:
            # OCR 没认出按钮时按参考任务包的固定坐标兜底点「退出账号」。
            return self._bili_do("bili_exit_btn", 2, 10, *BILI_EXIT_ACCOUNT, stage="exit")
        if self.bili_stage == "agree" and self._bili_select_at and now >= self._bili_select_at:
            self._bili_select_at = 0.0
            self._bili_trace("bili_select")
            return self._bili_do("bili_select", 2, 4, *BILI_SELECT, stage="select")
        if self.bili_stage in ("phone", "exit", "confirm", "agree", "select") or self.bili_stage is None:
            account = self._bili_account_line(lines)
            if account is not None:
                self._bili_trace("bili_account")
                return self._bili_do("bili_account", 3, 3, min(account.cx, BILI_ACCOUNT_AREA[0] + BILI_ACCOUNT_AREA[2]),
                                     account.cy, stage="picked")
            if self.bili_stage == "select" and self._scroll_records(lines, path=BILI_SCROLL_PATH):
                # B 服账号列表也可能一屏显示不完，目标不在可见行时先下滑。
                return "acted"
        if self.bili_stage == "picked":
            login = self._bili_login_line(lines)
            if login is not None:
                self._bili_trace("bili_login")
                result = self._bili_do("bili_login", 3, 3, login.cx, login.cy, stage="entered")
                if result == "acted":
                    self.entered = True
                return result
        if self.bili_stage == "phone" and now - self._bili_at >= 16:
            # 还在原画面：再点一次手机图标，让面板重新展开。
            return self._bili_do("bili_phone", 2, 6, *BILI_PHONE, stage="phone")
        return "acted"

    def _bili_title(self, lines):
        return bool(find(lines, "点击进入") or find(lines, "开始游戏"))

    def _bili_account_line(self, lines):
        for line in lines:
            if not line.inside(BILI_ACCOUNT_AREA):
                continue
            text = clean(line.text)
            if not text or any(word in text for word in UI_WORDS):
                continue
            if shows_account(self.hint, line):
                return line
            hint = clean(self.hint)
            if len(hint) >= 2 and "*" not in hint and hint in text:
                return line
        return None

    def _bili_login_line(self, lines):
        line = find(lines, "登录", BILI_LOGIN_AREA)
        if line and "其他" not in line.text:
            return line
        for candidate in lines:
            if _plain(candidate.text) == "登录":
                return candidate
        return None

    def _bili_trace(self, stage):
        if self._trace is not None and stage != self._traced:
            self._traced = stage
            self._trace(stage)

    def _bili_do(self, key, limit, cooldown, x, y, *, stage):
        result = self._act(key, limit, cooldown, x, y)
        if result == "acted":
            self.bili_stage = stage
            self._bili_at = self._clock()
        return result

    def _on_credentials(self, lines):
        if self.allow_password:
            # 账号开了「登录过期时自动填写账号密码」：交给原来的自动填写。
            self.password_fallback = True
            return "done"
        if self._on_expired is not None:
            self._on_expired()
        if self.entered:
            raise AccountError(
                "account_login_expired",
                f"登录记录「{self.hint}」已失效，请在游戏里重新登录这个账号，退出时选「退出并保留登录记录」",
            )
        raise AccountError(
            "account_record_missing",
            "游戏里没有可用的登录记录，请先在游戏里登录这个账号，退出时选「退出并保留登录记录」",
        )

    def _on_logout_dialog(self, lines):
        keep = find(lines, "退出并保留登录记录")
        clear = find(lines, "退出并清除登录记录")
        cancel = find(lines, "取消", exact=True)
        confirm = None
        if keep:
            confirm = next((line for line in lines if _plain(line.text) == "退出" and line.cy > keep.cy), None)
        if not (keep and clear and confirm):
            return "waiting"
        if self.entered or not self.need_logout:
            # 不是这次切号要登出：关掉弹窗。
            return self._act("cancel", 2, 2, cancel.cx, cancel.cy) if cancel else "waiting"
        keep_on, clear_on = self._checked(keep, clear)
        if keep_on and not clear_on:
            return self._act("confirm_logout", 3, 3, confirm.cx, confirm.cy)
        if self._tries.get("keep", 0) < 2:
            return self._act("keep", 2, 1.5, keep.x + min(60, keep.w / 2), keep.cy)
        if cancel:
            self._click(cancel.cx, cancel.cy)
            raise AccountError(
                "account_switch_failed", "没能确认选中「退出并保留登录记录」，已取消登出，没有清除任何登录记录"
            )
        raise AccountError(
            "account_switch_failed", "没能确认选中「退出并保留登录记录」，已停止切换，没有点「退出」"
        )

    def _on_return_login(self, lines):
        """「提示 是否返回登录页面？」弹窗：只点右边的「确认」，取消在左。"""
        title = find(lines, "返回登录页面")
        cancel = find(lines, "取消", exact=True)
        confirm = find(lines, "确认", exact=True) or find(lines, "确定", exact=True)
        if not (title and cancel):
            return "waiting"
        x, y = (confirm.cx, confirm.cy) if confirm else CN_IN_GAME_RETURN_CONFIRM
        return self._act("confirm_return_login", 3, 2, x, y)

    def _on_confirm_switch(self, lines):
        """「确认切换账号？」弹窗：只点右边的「确认」，取消在左、标题居中作为布局校验。"""
        title = find(lines, "确认切换账号")
        cancel = find(lines, "取消", exact=True)
        confirm = find(lines, "确认", exact=True) or find(lines, "确定", exact=True)
        if not (title and cancel and confirm):
            return "waiting"
        if not (cancel.cx < title.cx < confirm.cx and abs(cancel.cy - confirm.cy) <= 24):
            return "waiting"
        return self._act("confirm_switch", 3, 2, confirm.cx, confirm.cy)

    def _bili_click_login(self, lines, *, require_visible=False):
        login = (find(lines, "登录", BILI_LOGIN_AREA, exact=True)
                 or find(lines, "登入", BILI_LOGIN_AREA, exact=True))
        if login is None and require_visible:
            # 账号列表还展开着（没有「登录」按钮）：先等列表收起，不能盲点固定坐标。
            return "waiting"
        x, y = (login.cx, login.cy) if login else BILI_LOGIN_BUTTON
        result = self._act("bili_login", 3, 3, x, y)
        if result == "acted":
            self.entered = True
        return result

    def _on_bili_record_list(self, lines):
        """B 服登录记录下拉列表：按账号名找目标行，找不到继续下滑；只有完全读不到账号行时才按坐标兜底。"""
        if is_startup_exception(lines):
            return "waiting"
        self.saw_records = True
        self._require_hint()
        if self._bili_picked:
            return self._bili_click_login(lines, require_visible=True)
        shown = accounts_in(lines, self.hint)
        # 展开后的列表里第一行也可以选，不能像官服折叠框那样跳过当前选中行。
        rows = shown
        hits = [line for line in rows if shows_account(self.hint, line)]
        if not hits:
            hits = [line for line in rows if shows_account(self.hint, line, _matches_account)]
        if hits:
            row = hits[0]
            self._bili_picked = True
            return self._act("bili_pick", 3, 2, min(row.x + min(40, row.w / 2), ROW_CLICK_MAX_X), row.cy)
        if self._scroll_records(lines, path=BILI_SCROLL_PATH):
            return "acted"
        if not rows and self._tries.get("bili_pick_fallback", 0) < 1:
            # 展开列表的文字一行都没读出来时才按 B 服坐标点列表首行一次，再由登录后横幅核对账号。
            self._bili_picked = True
            return self._act(
                "bili_pick_fallback", 1, 2,
                BILI_ACCOUNT_AREA[0] + min(80, BILI_ACCOUNT_AREA[2] / 2),
                BILI_ACCOUNT_AREA[1] + 60,
            )
        raise AccountError(
            "account_record_missing",
            f"登录记录里没有「{self.hint}」，请在游戏里登录一次这个账号，退出时选「退出并保留登录记录」",
        )

    def _on_record_list(self, lines):
        if is_startup_exception(lines):
            return "waiting"
        self.saw_records = True
        if self.bilibili:
            return self._on_bili_record_list(lines)
        self._require_hint()
        shown = accounts_in(lines, self.hint)
        rows = [line for line in shown[1:] if line.cy > shown[0].cy + 30] if shown else []
        # 先检查所有行的原图和放大结果，全部未命中时才尝试标点容错。
        hits = [line for line in rows if shows_account(self.hint, line, _matches_account)]
        if not hits:
            hits = [line for line in rows if shows_account(self.hint, line, _matches_phone_with_mark)]
        if len(hits) > 1:
            raise AccountError(
                "account_record_ambiguous",
                f"登录记录里有 {len(hits)} 个账号都像「{self.hint}」，请在账号页补全开头和结尾",
            )
        if not hits and self._scroll_records(lines):
            # 目标账号可能落在列表下方，OCR 没认出当前几行时也先向下滑一屏再找。
            return "acted"
        if not hits:
            if self._tries.get("search", 0) < 2:
                # OCR 偶尔读错一帧，换一帧再找。
                self._tries["search"] = self._tries.get("search", 0) + 1
                return "waiting"
            raise AccountError(
                "account_record_missing",
                f"登录记录里没有「{self.hint}」，请在游戏里登录一次这个账号，退出时选「退出并保留登录记录」",
            )
        row = hits[0]
        return self._act("pick", 3, 2, min(row.x + min(40, row.w / 2), ROW_CLICK_MAX_X), row.cy)

    def _scroll_records(self, lines, path=None):
        """记录列表下滑；连续两次滑动后可见行没变化就认为到底了。"""
        if self._swipe is None:
            return False
        now = self._clock()
        if now - self._last.get("scroll", 0) < 1.0 or self._tries.get("scroll", 0) >= 6:
            return False
        signature = tuple((line.text, round(line.cy)) for line in lines if line.inside(DIALOG))
        if self._page_error_after is not None and not signature:
            # 弹窗区域一行文字都读不出来：多半不是记录列表（加载、异常页面），
            # 不按固定坐标盲滑，让上层尽快发现页面不对。
            return False
        if signature == self._last_scroll_rows:
            self._scroll_stalls += 1
            if self._scroll_stalls >= 2:
                return False
        else:
            self._scroll_stalls = 0
            self._last_scroll_rows = signature
        self._tries["scroll"] = self._tries.get("scroll", 0) + 1
        self._last["scroll"] = now
        self._swipe(*(path or self._scroll_path))
        return True

    def _on_record_box(self, lines):
        self.saw_records = True
        self._require_hint()
        if self.bilibili:
            if self._bili_opened:
                return self._on_bili_record_list(lines)
            shown = accounts_in(lines, self.hint)
            if self._bili_picked or (shown and shows_account(self.hint, shown[0])):
                return self._bili_click_login(lines)
            y = shown[0].cy if shown else BILI_RECORD_Y
            result = self._act("bili_open", 3, 2, BILI_TRIANGLE_X, y)
            if result == "acted":
                self._bili_opened = True
            return result
        shown = accounts_in(lines, self.hint)
        enter = find(lines, "进入游戏", exact=True)
        if not shown or not enter:
            return "waiting"
        if shows_account(self.hint, shown[0]):
            result = self._act("enter", 3, 5, enter.cx, enter.cy)
            if result == "acted":
                self.entered = True
            return result
        return self._act("open", 3, 2, self.triangle_x, shown[0].cy)

    def _on_welcome(self, lines):
        banner = find(lines, "欢迎进入游戏", BANNER)
        readings = [banner_account(text) for text in banner.readings] if banner else []
        shown = next((text for text in readings if text), "")
        if self.hint and shown:
            # 米游社昵称可能与游戏内昵称不同，昵称账号不拿横幅核对，只认登录记录选中结果。
            same = any(same_account(self.hint, text) for text in readings) if _banner_verifiable(self.hint) else self.entered
            if self.entered and not same:
                raise AccountError("account_mismatch", f"进入的是「{shown}」，不是「{self.hint}」，已停止本账号任务")
            if not self.entered:
                # 游戏自动登录的是谁，决定还要不要登出。
                self.need_logout = not same
        # 横幅还在时别让原流程点「开始游戏」，等它消失后由标题页交回。
        return "done" if self.entered or not self.need_logout else "waiting"

    def _on_title(self, lines):
        if self.entered or not self.need_logout:
            return "done"
        button = find(lines, "登出", exact=True)
        return self._act("logout", 4, 3, button.cx, button.cy)

    def _on_logged_out(self, lines):
        if self.entered:
            # 已对目标账号点过「进入游戏」：游戏还在进场，过渡画面偶尔被认成未登录标题页，
            # 这时再点「登入」就是乱点别的按钮，只等待标题页或登录框出现。
            return "waiting"
        button = find(lines, "登入", exact=True)
        return self._act("login", 3, 3, button.cx, button.cy)
