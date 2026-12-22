"""截图和日志离开本机之前去掉账号标识。

安卓 App 打包反馈文件时，用它给出错画面涂黑 UID、给日志去掉 UID 和手机号；
game_mcp 给模型看的触屏截图也遮这里的固定位置。电脑版的排查包和问题上报按电脑版版面遮。
"""
import math
import re

from PIL import ImageDraw

TOUCH_SIZE = (1280, 720)
# 触屏 720p 版面（安卓 App、ADB 的 1280×720 虚拟屏），(左, 上, 右, 下)，右下角含在内。
# 左下是每个界面都有的 UID 水印，加载页把 UID 接在版本号后面、位置更靠右；右上是手机菜单里的 UID。
TOUCH_UID_REGIONS = ((0, 682, 560, 719), (745, 13, 903, 45))
# 云·星穹铁道大厅的通行证 ID 在左上角。进游戏后这里是页面标题，所以只在认出大厅或认不出文字时遮。
CLOUD_PASSPORT_REGION = (0, 0, 460, 96)
_CLOUD_LOBBY_WORDS = ("通行证", "免费时长", "开始游戏", "继续游戏", "星云币", "排队")
# 电脑版版面同样按 1280×720 换算。左下是每个界面都有的 UID 水印，
# 1920×1080 的手机菜单截图里 OCR 框在 (37, 1043)–(160, 1063)。
PC_UID_REGION = (0, 686, 140, 719)
# 只有手机菜单（Esc）右侧面板顶部有 UID、头像、昵称和签名，认出手机菜单才遮，其他界面不遮。
PC_MENU_PROFILE_REGION = (843, 0, 1210, 162)
# 手机菜单右侧面板里的文字，右上角的 UID 没读出来时，读到两个以上也算认出手机菜单。
_PC_MENU_WORDS = ("开拓等级", "均衡等级", "旅情事记", "无名勋礼", "联机玩法", "教学目录", "游戏工具")
# 点进游戏后的加载画面，左下那行是客户端版本号，后面紧跟 UID（实测 OCR 框在 (25, 695)–(394, 709)），认出这行就整行遮。
PC_LOADING_LINE_REGION = (0, 688, 430, 716)
_PC_VERSION_LINE = re.compile(r"(?i)PR[O0]D\s*Win|\d+\.\d+\.\d+_D\d{5,}")
# 浏览器里的云·星穹铁道只有启动大厅和电脑版不同：通行证 ID 在右侧面板下方（实测 OCR 框在 (1115, 543)–(1215, 556)）。
PC_CLOUD_PASSPORT_REGION = (1095, 535, 1240, 564)
_PC_CLOUD_LOBBY_WORDS = ("通行证", "免费时长", "星云币", "畅玩卡")

# 日志：带标识的号码、单独出现的 9 位数字（星穹铁道 UID 的长度）和手机号。
# 只认半角数字，与 App 打包时的复查规则一致。
_LABELED_ID = re.compile(r"(?i)(?<![a-z_])(UID|AID|通行证\s*ID)\s*[:：]?\s*[0-9]{5,}")
_PHONE = re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")
_BARE_UID = re.compile(r"(?<![0-9.])[0-9]{9}(?![0-9.])")
_EMAIL = re.compile(r"(?i)(?<![a-z0-9._%+-])[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}(?![a-z0-9._%+-])")
# 画面：多遮一块数字的代价很小，带标识词的文字、8～12 位数字、邮箱和打了星号的号码都遮。
_PRIVATE_TEXT = re.compile(
    r"(?i)UID|AID|通行证|(?<![0-9])[0-9]{8,12}(?![0-9])|[0-9]+\*{3,}[0-9]+|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}"
)
# 登录/验证表单关键词：命中时禁止将含敏感凭证或验证码的原始截图落盘。
_SENSITIVE_LOGIN_STRONG = (
    "账号密码", "帳號密碼", "手机号登录", "手機號登入", "手机登录", "短信验证码", "簡訊驗證碼",
    "获取验证码", "獲取驗證碼", "输入密码", "輸入密碼", "输入手机号", "輸入手機號",
    "忘记密码", "忘記密碼", "实名认证", "實名認證", "身份证", "身分證",
    "扫码登录", "掃碼登入", "二维码登录", "二維碼登入", "密码登录", "密碼登入",
    "验证码登录", "驗證碼登入", "安全验证", "安全驗證", "米哈游通行证", "米哈遊通行證",
    "verificationcode", "enterpassword", "phonenumber", "forgotpassword", "hoyoverse",
)
_SENSITIVE_LOGIN_CONTEXT = ("登录", "登入", "login", "signin", "密码", "密碼", "password", "验证码", "驗證碼")


def scrub_text(text):
    """把日志里的 UID、通行证 ID、手机号和邮箱换成星号。"""
    text = _LABELED_ID.sub(lambda match: f"{match[1]}:***", text)
    text = _EMAIL.sub("***@***", text)
    text = _PHONE.sub("*" * 11, text)
    return _BARE_UID.sub("*" * 9, text)


def is_sensitive_login_screen(lines):
    """判断 OCR 结果是否属于包含账号密码/手机/邮箱/验证码/实名认证的敏感登录表单页。"""
    if not lines:
        return False
    texts = [text for text in map(_line_text, lines) if text]
    if not texts:
        return False
    joined_norm = "".join("".join(text.split()).lower() for text in texts)
    if any(word in joined_norm for word in _SENSITIVE_LOGIN_STRONG):
        return True
    has_credential = any(_EMAIL.search(text) or _PHONE.search(text) for text in texts)
    if has_credential and any(word in joined_norm for word in _SENSITIVE_LOGIN_CONTEXT):
        return True
    return False


def _line_text(line):
    try:
        text = line[1][0]
    except (TypeError, IndexError, KeyError):
        return None
    return text if isinstance(text, str) else None


def private_boxes(lines, padding=(10, 5)):
    """OCR 结果里像账号标识的文字框，四边各放宽一些。lines 的每项是 [四个顶点, (文字, 置信度)]。"""
    boxes = []
    for line in lines or ():
        text = _line_text(line)
        if text is None or not _PRIVATE_TEXT.search(text):
            continue
        try:
            xs = [float(point[0]) for point in line[0]]
            ys = [float(point[1]) for point in line[0]]
        except (TypeError, ValueError, IndexError):
            continue
        if xs and ys:
            boxes.append((int(min(xs)) - padding[0], int(min(ys)) - padding[1],
                          int(max(xs)) + padding[0], int(max(ys)) + padding[1]))
    return boxes


def _scaled(region, size):
    return tuple(round(value * size[index % 2] / TOUCH_SIZE[index % 2]) for index, value in enumerate(region))


def _fill(image, regions):
    width, height = image.size
    draw = ImageDraw.Draw(image)
    masked = []
    for left, top, right, bottom in regions:
        box = (max(left, 0), max(top, 0), min(right, width - 1), min(bottom, height - 1))
        if box[0] <= box[2] and box[1] <= box[3]:
            draw.rectangle(box, fill="black")
            masked.append(box)
    return masked


def mask_touch_frame(image, lines=None, cloud=False):
    """就地涂黑触屏画面里的账号标识，返回涂黑的矩形。

    lines 是这张图的 OCR 结果，None 表示没能识别。云·星穹铁道认不出文字时，左上角整块遮住。
    """
    regions = [_scaled(region, image.size) for region in TOUCH_UID_REGIONS]
    texts = [text for text in map(_line_text, lines or ()) if text]
    if cloud and (lines is None or any(word in text for text in texts for word in _CLOUD_LOBBY_WORDS)):
        regions.append(_scaled(CLOUD_PASSPORT_REGION, image.size))
    regions.extend(private_boxes(lines))
    return _fill(image, regions)


def _center(line):
    try:
        xs = [float(point[0]) for point in line[0]]
        ys = [float(point[1]) for point in line[0]]
    except (TypeError, ValueError, IndexError):
        return None
    return (sum(xs) / len(xs), sum(ys) / len(ys)) if xs and ys else None


def is_pc_phone_menu(lines, size):
    """电脑版的手机菜单：右上角读到 UID，或者右侧读到两个以上菜单里的文字。"""
    width, height = size
    words = set()
    for line in lines or ():
        text, center = _line_text(line), _center(line)
        if not text or center is None or center[0] < width * 0.6:
            continue
        if center[1] < height * 0.1 and "uid" in text.lower():
            return True
        flat = "".join(text.split())
        words.update(word for word in _PC_MENU_WORDS if word in flat)
    return len(words) >= 2


def is_pc_loading(lines, size):
    """电脑版加载画面：左下角读到客户端版本号，或者 UID 出现在平时水印的右边。"""
    width, height = size
    for line in lines or ():
        text, center = _line_text(line), _center(line)
        if not text or center is None or center[1] < height * 0.9 or center[0] > width * 0.6:
            continue
        if _PC_VERSION_LINE.search(text) or ("uid" in text.lower() and center[0] > width * 0.15):
            return True
    return False


def _rect_box(rect, size, padding=(10, 5)):
    """把动态坐标框（归一化 {x, y, w, h} 或像素四元组）转换为遮挡矩形，非法输入返回 None。"""
    if isinstance(rect, dict):
        raw = (
            rect.get("x", rect.get("left")),
            rect.get("y", rect.get("top")),
            rect.get("w", rect.get("width")),
            rect.get("h", rect.get("height")),
        )
    elif isinstance(rect, (tuple, list)) and len(rect) == 4:
        raw = tuple(rect)
    else:
        return None
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in raw):
        return None
    x, y, w, h = (float(value) for value in raw)
    if w <= 0 or h <= 0 or x < 0 or y < 0:
        return None
    width, height = size
    if x <= 1.0 and y <= 1.0 and w <= 1.0 and h <= 1.0 and x + w <= 1.001 and y + h <= 1.001:
        left = round(x * width)
        top = round(y * height)
        right = round((x + w) * width)
        bottom = round((y + h) * height)
    else:
        left = round(x)
        top = round(y)
        right = round(x + w)
        bottom = round(y + h)
    return (left - padding[0], top - padding[1], right + padding[0], bottom + padding[1])


def mask_pc_frame(image, lines=None, passport_rect=None):
    """就地涂黑电脑版画面里的账号标识，返回涂黑的矩形。

    左下的 UID 水印每张都遮。只在特定界面出现的位置，认出界面才遮：手机菜单右上的 UID、头像、昵称和签名，
    加载画面左下接在版本号后面的 UID，浏览器云游戏大厅的通行证 ID（优先叠加动态 passport_rect，并保留固定区域兜底）。
    lines 为 None（认不出文字）时整张已经打码，这些位置也一并遮住。
    """
    regions = [_scaled(PC_UID_REGION, image.size)]
    if lines is None or is_pc_phone_menu(lines, image.size):
        regions.append(_scaled(PC_MENU_PROFILE_REGION, image.size))
    if lines is None or is_pc_loading(lines, image.size):
        regions.append(_scaled(PC_LOADING_LINE_REGION, image.size))
    texts = [text for text in map(_line_text, lines or ()) if text]
    if lines is None or any(word in text for text in texts for word in _PC_CLOUD_LOBBY_WORDS):
        regions.append(_scaled(PC_CLOUD_PASSPORT_REGION, image.size))
    if passport_rect is not None:
        dynamic = _rect_box(passport_rect, image.size)
        if dynamic is not None:
            regions.append(dynamic)
    regions.extend(private_boxes(lines))
    return _fill(image, regions)
