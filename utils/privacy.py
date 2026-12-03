"""截图和日志离开本机之前去掉账号标识。

安卓 App 打包反馈文件时，用它给出错画面涂黑 UID、给日志去掉 UID 和手机号；
game_mcp 给模型看的触屏截图也遮这里的固定位置。
"""
import re

from PIL import ImageDraw

TOUCH_SIZE = (1280, 720)
# 触屏 720p 版面（安卓 App、ADB 的 1280×720 虚拟屏），(左, 上, 右, 下)，右下角含在内。
# 左下是每个界面都有的 UID 水印，加载页把 UID 接在版本号后面、位置更靠右；右上是手机菜单里的 UID。
TOUCH_UID_REGIONS = ((0, 682, 560, 719), (745, 13, 903, 45))
# 云·星穹铁道大厅的通行证 ID 在左上角。进游戏后这里是页面标题，所以只在认出大厅或认不出文字时遮。
CLOUD_PASSPORT_REGION = (0, 0, 460, 96)
_CLOUD_LOBBY_WORDS = ("通行证", "免费时长", "开始游戏", "继续游戏", "星云币", "排队")

# 日志：带标识的号码、单独出现的 9 位数字（星穹铁道 UID 的长度）和手机号。
# 只认半角数字，与 App 打包时的复查规则一致。
_LABELED_ID = re.compile(r"(?i)(?<![a-z_])(UID|AID|通行证\s*ID)\s*[:：]?\s*[0-9]{5,}")
_PHONE = re.compile(r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])")
_BARE_UID = re.compile(r"(?<![0-9.])[0-9]{9}(?![0-9.])")
# 画面：多遮一块数字的代价很小，带标识词的文字、8～12 位数字和打了星号的号码都遮。
_PRIVATE_TEXT = re.compile(r"(?i)UID|AID|通行证|(?<![0-9])[0-9]{8,12}(?![0-9])|[0-9]+\*{3,}[0-9]+")


def scrub_text(text):
    """把日志里的 UID、通行证 ID 和手机号换成星号。"""
    text = _LABELED_ID.sub(lambda match: f"{match[1]}:***", text)
    text = _PHONE.sub("*" * 11, text)
    return _BARE_UID.sub("*" * 9, text)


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


def mask_touch_frame(image, lines=None, cloud=False):
    """就地涂黑触屏画面里的账号标识，返回涂黑的矩形。

    lines 是这张图的 OCR 结果，None 表示没能识别。云·星穹铁道认不出文字时，左上角整块遮住。
    """
    width, height = image.size
    regions = [_scaled(region, image.size) for region in TOUCH_UID_REGIONS]
    texts = [text for text in map(_line_text, lines or ()) if text]
    if cloud and (lines is None or any(word in text for text in texts for word in _CLOUD_LOBBY_WORDS)):
        regions.append(_scaled(CLOUD_PASSPORT_REGION, image.size))
    regions.extend(private_boxes(lines))
    draw = ImageDraw.Draw(image)
    masked = []
    for left, top, right, bottom in regions:
        box = (max(left, 0), max(top, 0), min(right, width - 1), min(bottom, height - 1))
        if box[0] <= box[2] and box[1] <= box[3]:
            draw.rectangle(box, fill="black")
            masked.append(box)
    return masked
