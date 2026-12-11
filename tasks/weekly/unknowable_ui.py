"""不可知域 PC 画面识别，坐标统一为 1920×1080。"""

from dataclasses import dataclass
from functools import cached_property, lru_cache
import re

import cv2
import numpy as np
from PIL import Image

from utils.image_utils import ImageUtils


WHOLE = (0, 0, 1920, 1080)
FIRST_TEAM_SLOT_NAME_AREA = (1540, 290, 1810, 355)
FIRST_TEAM_SLOT_LABEL_AREA = (1600, 295, 1795, 345)
FIRST_TEAM = (372, 165)  # PC 预设列表首行标题栏；与队伍名称无关。
TEAM_SLOTS = (1150, 1240, 1330, 1425)
TENDENCIES = ("终结技", "持续伤害", "追加攻击", "击破")
MODES = ("分形档案", "庸众集")
COLLECTION_LEVELS = ("伟大谎言", "记住他们", "发条世界", "打印真实", "熄灭火焰", "躯壳迁移")
TOMB_LEVEL = "谁人的陵寝"
FRACTAL_STORY_LEVELS = ("消逝的帝国", "未来的预演", "冰冷的技术", "知识的中心")
PLANE_LENGTHS = (4, 8, 6)
PORTAL_LABELS = ("区域-战斗", "区域-首领", "区域-精英", "区域-遭遇", "区域-事件", "区域-奖励", "区域-休整", "区域-谬误")


def portal_color(text):
    match = re.fullmatch(r"区域[-·]?(战斗|精英|首领|遭遇|事件|奖励|休整|谬误)", text)
    if not match:
        return None
    return ("red" if match[1] in ("战斗", "精英", "首领", "遭遇") else "green" if match[1] == "休整"
            else "purple" if match[1] == "谬误" else "blue")


def _is_aha_name(text):
    return "阿哈" in text


def first_slot_is_aha(frame):
    """判断右侧队伍栏 1 号位是否为星神★阿哈（含群星乐透及漏读星号变体）。"""
    if frame is None or not hasattr(frame, "texts"):
        return False
    cached = getattr(frame, "_first_slot_is_aha_cache", None)
    if cached is not None:
        return cached
    labels = frame.texts(FIRST_TEAM_SLOT_NAME_AREA)
    if any(_is_aha_name(label.text) for label in labels):
        result = True
    elif any(portal_color(label.text) is None and "调试台" not in label.text
             for label in frame.texts(FIRST_TEAM_SLOT_LABEL_AREA)):
        # 全图 OCR 已在 1 号位名称区读出其他角色名，不再额外补跑局部 OCR。
        result = False
    elif not hasattr(frame, "crop"):
        result = False
    else:
        patch = frame.crop(FIRST_TEAM_SLOT_NAME_AREA)
        if not patch.size or int(patch.max()) - int(patch.min()) < 30:
            result = False
        else:
            from module.ocr import ocr

            raw = ocr.recognize_multi_lines(patch) or []
            result = any(
                confidence >= 0.50 and _is_aha_name(re.sub(r"\s", "", text))
                for _, (text, confidence) in raw
            )
    try:
        frame._first_slot_is_aha_cache = result
    except Exception:
        pass
    return result


@dataclass(frozen=True)
class Stage:
    plane: int
    area: int
    kind: str

    @property
    def key(self):
        return self.plane, self.area

    @property
    def boss(self):
        return self.area == self.total

    @property
    def total(self):
        return 1 if self.plane == 4 else PLANE_LENGTHS[self.plane - 1]

    @property
    def final(self):
        return self.key == (3, 6)


def parse_stage(text):
    text = re.sub(r"\s", "", text).replace("（", "(").replace("）", ")")
    text = text.replace("第—位面", "第一位面")
    match = re.search(r"(?<!\d)\(?(\d+)/([1468])\)?第([一二三四]?)位面", text)
    if not match:
        if re.search(r"第四位面.*?区域[-·]?(谬误|首领)", text):
            return Stage(4, 1, "谬误")
        return None
    area, total, plane = match.groups()
    plane = "一二三四".index(plane) + 1 if plane else (4 if total == "1" else PLANE_LENGTHS.index(int(total)) + 1)
    if int(total) != (1 if plane == 4 else PLANE_LENGTHS[plane - 1]) or not 1 <= int(area) <= int(total):
        return None
    suffix = text[match.end():]
    kind = re.search(r"战斗|首领|精英|遭遇|事件|奖励|休整|谬误", suffix)
    # 悬浮装置名称可能盖住区域类型；固定首领、精英和休整区仍可按编号确认。
    fixed = {(1, 4): "首领", (2, 4): "精英", (2, 8): "首领",
             (3, 5): "休整", (3, 6): "首领", (4, 1): "谬误"}
    kind = kind[0] if kind else fixed.get((plane, int(area))) if "区域" in suffix else None
    return Stage(plane, int(area), kind) if kind else None


@dataclass(frozen=True)
class Label:
    text: str
    point: tuple[int, int]


@dataclass(frozen=True)
class CollectionCard:
    name: str
    point: tuple[int, int]
    completed: bool | None


@dataclass(frozen=True)
class Choice:
    index: int
    point: tuple[int, int]
    name: str
    catalog: bool = False
    tendency: int = 0
    green: int = 0
    synthesis: bool = False

    @property
    def rank(self):
        return self.catalog, self.tendency, self.green, self.synthesis


@dataclass(frozen=True)
class UpgradeCard:
    index: int
    point: tuple[int, int]
    name: str
    full: bool


def upgrade_cards(frame):
    result = []
    for label in sorted(frame.texts((30, 320, 1400, 395)), key=lambda label: label.point[0]):
        index = round((label.point[0]-150)/225)
        if not 0 <= index <= 2 or abs(label.point[0]-(150+225*index)) > 90:
            continue
        x = 150+225*index
        result.append(UpgradeCard(index, (x, 280), label.text,
                                  frame.has("已满级", area=(x-100, 395, x+100, 465))))
    return tuple(result)


def upgrade_selection(frame, point):
    if frame.page != "bench_upgrade":
        return None
    card = next((card for card in upgrade_cards(frame) if card.point == point), None)
    return card if card and frame.has(card.name, area=(1400, 110, 1900, 180)) else None


def green_tag_rank(frame, area, tendency):
    left, top, right, bottom = area
    tags = []
    for label in frame.texts(area):
        x, y = label.point
        hsv = cv2.cvtColor(frame.crop((max(left, x-65), max(top, y-14), min(right, x+65), min(bottom, y+14))), cv2.COLOR_RGB2HSV)
        if np.count_nonzero(cv2.inRange(hsv, (35, 45, 90), (95, 255, 255))) >= 20:
            tags.append(label.text)
    return sum(tendency in tag for tag in tags), sum(tendency not in tag for tag in tags)


@dataclass(frozen=True)
class InventoryCard:
    point: tuple[int, int]
    rarity: int
    selected: bool
    protected: bool
    highlighted: bool = False


def inventory_cards(frame):
    result = []
    for row in range(6):
        for column in range(6):
            left, top = 48+115*column, 240+127*row
            strip = cv2.cvtColor(frame.crop((left+5, top+99, left+92, top+107)), cv2.COLOR_RGB2HSV)
            hue, saturation, value = np.median(strip, axis=(0, 1))
            rarity = (1 if 80 <= hue <= 115 else 2 if 116 <= hue <= 155 else 3 if 5 <= hue <= 45 else 0)
            if not rarity or saturation < 45 or value < 45:
                continue
            pixels = frame.crop((left, top, left+97, top+109)).astype(np.int16)
            edges = np.zeros(pixels.shape[:2], dtype=bool)
            edges[:4] = edges[-4:] = True
            edges[:, :4] = edges[:, -4:] = True
            red = (pixels[:, :, 0] > 110) & (pixels[:, :, 0] > pixels[:, :, 1]+50) & (pixels[:, :, 0] > pixels[:, :, 2]+50)
            protected = np.count_nonzero(red & edges) > 25
            badge = frame.crop((left-8, top-8, left+26, top+26))
            selected = np.count_nonzero(np.min(badge, axis=2) > 190) > 150
            outer = cv2.cvtColor(frame.crop((left-6, top-6, left+103, top+115)), cv2.COLOR_RGB2HSV)
            outer_edges = np.zeros(outer.shape[:2], dtype=bool)
            outer_edges[:4] = outer_edges[-4:] = True
            outer_edges[:, :4] = outer_edges[:, -4:] = True
            mint = cv2.inRange(outer, (50, 60, 150), (100, 255, 255))
            highlighted = np.count_nonzero(mint.astype(bool) & outer_edges) > 40
            result.append(InventoryCard((left+49, top+55), rarity, bool(selected), bool(protected), bool(highlighted)))
    return tuple(result)


def synthesis_slots(frame):
    return sum(np.count_nonzero(np.min(frame.crop((x-23, 754, x+23, 800)), axis=2) > 170) > 100
               for x in (1092, 1253, 1412, 1571))


def workbench_remaining(frame):
    for label in frame.texts((1100, 900, 1560, 1055)):
        if match := re.search(r"剩余次数(\d+)", label.text):
            return int(match[1])
    return None


def rewrite_name(frame):
    labels = frame.texts((1120, 435, 1540, 515))
    return labels[0].text if len(labels) == 1 else None


def replacement_selected(frame, index):
    if not hasattr(frame, "crop"):
        return False
    y = (532, 669, 807)[index]
    pixels = cv2.cvtColor(frame.crop((75, y-58, 125, y+58)), cv2.COLOR_RGB2HSV)
    return bool(np.count_nonzero(cv2.inRange(pixels, (50, 60, 150), (100, 255, 255))) > 150)


def replacement_focused(frame, index):
    """查看详情的权杖在左右边缘呈金色括号；同名/锁定替换时点击其他权杖只会移动金框。"""
    if not hasattr(frame, "crop"):
        return False
    y = (532, 669, 807)[index]
    pixels = cv2.cvtColor(frame.crop((75, y-58, 125, y+58)), cv2.COLOR_RGB2HSV)
    return bool(np.count_nonzero(cv2.inRange(pixels, (10, 80, 150), (35, 255, 255))) > 150)


def choose_option(options, kind):
    """图鉴、词条、合成依次比较；相同时三选中、二选左。"""
    if not options:
        return None
    preferred = 1 if len(options) == 3 else 0
    return max(options, key=lambda item: (
        (item.catalog,) if kind == "curio" else item.rank,
        item.index == preferred, -item.index,
    ))


@lru_cache(maxsize=24)
def template(path):
    return ImageUtils.read_image(path)


class Frame:
    def __init__(self, image, labels=(), *, ocr_read=None):
        if image.mode != "RGB":
            image = image.convert("RGB")
        if image.size != (1920, 1080):
            image = image.resize((1920, 1080))
        self.image = image
        self.labels = tuple(labels)
        self.ocr_read = bool(self.labels) if ocr_read is None else bool(ocr_read)

    @classmethod
    def read(cls, image, *, areas=None):
        from module.ocr import ocr

        frame = cls(image, ocr_read=True)
        labels = []
        for area in areas or (WHOLE,):
            result = ocr.recognize_multi_lines(frame.crop(area))
            labels.extend(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box) / len(box)),
                area[1]+round(sum(p[1] for p in box) / len(box)),
            )) for box, (text, confidence) in (result or []) if confidence >= 0.50)
        frame.labels = tuple(labels)
        if frame.page == "unknown":
            # 场景背景复杂时全图可能漏掉左上角小字，用同一帧局部复核区域标题。
            area = (0, 10, 700, 65)
            result = ocr.recognize_multi_lines(frame.crop(area))
            frame.labels += tuple(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box)/len(box)),
                area[1]+round(sum(p[1] for p in box)/len(box)),
            )) for box, (text, confidence) in result or [] if confidence >= .5)
            frame.__dict__.pop("stage", None)
            frame.__dict__.pop("page", None)
        if (frame.page == "home" and frame.home_mode == "庸众集"
                and len(frame.collection_cards) != len(COLLECTION_LEVELS)):
            area = (280, 300, 1780, 1030)
            result = ocr.recognize_multi_lines(frame.crop(area))
            frame.labels += tuple(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box)/len(box)),
                area[1]+round(sum(p[1] for p in box)/len(box)),
            )) for box, (text, confidence) in result or [] if confidence >= .5)
            frame.__dict__.pop("collection_cards", None)
        if frame.page in ("scepter", "component", "curio") and not frame.choices(""):
            # 翻牌时全图文字可能合并卡名和说明；仅重读同一帧的卡名区域。
            area = (275, 400, 1645, 560)
            result = ocr.recognize_multi_lines(frame.crop(area))
            names = tuple(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box)/len(box)),
                area[1]+round(sum(p[1] for p in box)/len(box)),
            )) for box, (text, confidence) in result or [] if confidence >= .5)
            frame.labels = tuple(label for label in frame.labels
                                 if not (275 <= label.point[0] < 1645 and 440 <= label.point[1] < 525)) + names
        if frame.page in ("bench_synthesis", "bench_rewrite") and workbench_remaining(frame) is None:
            area = (1100, 900, 1560, 1055)
            result = ocr.recognize_multi_lines(frame.crop(area))
            frame.labels += tuple(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box)/len(box)),
                area[1]+round(sum(p[1] for p in box)/len(box)),
            )) for box, (text, confidence) in result or [] if confidence >= .5)
        if frame.page == "setup" and frame.difficulty is None and frame.has("难题等级", contains=True):
            # 标题中的孤立数字（尤其是 1）容易被文本检测漏掉，定位后直接识别这一行。
            result = ocr.recognize_multi_lines(frame.crop((620, 125, 795, 180)), recognition_only=True)
            for _, (text, confidence) in result or []:
                if confidence >= .8 and re.fullmatch(r"难题等级[0-6]", re.sub(r"\s", "", text)):
                    frame.labels += (Label(re.sub(r"\s", "", text), (710, 153)),)
        if frame.tomb_missing_on_home:
            # 复杂背景或暗化状态下全图 OCR 可能漏掉「谁人的陵寝」，对同一帧局部复核。
            area = (1040, 460, 1360, 580)
            result = ocr.recognize_multi_lines(frame.crop(area))
            frame.labels += tuple(Label(re.sub(r"\s", "", text), (
                area[0]+round(sum(p[0] for p in box)/len(box)),
                area[1]+round(sum(p[1] for p in box)/len(box)),
            )) for box, (text, confidence) in result or [] if confidence >= .5)
            frame.__dict__.pop("page", None)
        return frame

    @cached_property
    def pixels(self):
        return np.asarray(self.image)

    def crop(self, area):
        left, top, right, bottom = area
        return self.pixels[top:bottom, left:right]

    def light_button(self, area):
        pixels = self.crop(area)
        return bool(pixels.size and np.mean(np.min(pixels, axis=2) > 140) > .30)

    def texts(self, area=WHOLE):
        left, top, right, bottom = area
        return tuple(label for label in self.labels
                     if left <= label.point[0] < right and top <= label.point[1] < bottom)

    def find(self, *targets, area=WHOLE, contains=False):
        return next((label for label in self.texts(area)
                     if label.text in targets or contains and any(text in label.text for text in targets)), None)

    def has(self, *targets, **kwargs):
        return self.find(*targets, **kwargs) is not None

    @cached_property
    def _empty_slots(self):
        return tuple(bool(self.match("./assets/images/share/universe/empty_character_slot.png",
                                     (x-28, 940, x+28, 995), .8)) for x in TEAM_SLOTS)

    @cached_property
    def empty_team(self):
        return all(self._empty_slots)

    @cached_property
    def team_size(self):
        # 先排除匹配空槽人形模板的位置，避免半透明红底等背景透色被误判为角色头像。
        return sum(
            not empty and np.count_nonzero(cv2.inRange(
                cv2.cvtColor(self.crop((x-20, 949, x+20, 989)), cv2.COLOR_RGB2HSV),
                (0, 35, 55), (179, 255, 255))) >= 120
            for x, empty in zip(TEAM_SLOTS, self._empty_slots)
        )

    @property
    def team_panel(self):
        return self.has("角色列表", "预设编队", area=(0, 0, 580, 170))

    @property
    def preset_panel(self):
        return self.team_panel and self.light_button((305, 76, 550, 103))

    @property
    def home_mode(self):
        if self.has("分形档案", area=(1550, 860, 1910, 1040), contains=True):
            return "庸众集"
        if (self.has("庸众集", area=(1550, 860, 1910, 1040), contains=True)
                or self.has(TOMB_LEVEL, *FRACTAL_STORY_LEVELS, area=(300, 150, 1700, 950))):
            return "分形档案"
        return None

    @property
    def story_chapter(self):
        return next((name for name in FRACTAL_STORY_LEVELS
                     if self.has(name, area=(50, 30, 550, 170))
                     or self.has(name, area=(1050, 90, 1500, 170))), None)

    @property
    def tomb_missing_on_home(self):
        """主界面已呈现分形档案前置剧情关卡，但未出现「谁人的陵寝」与「庸众集」入口。"""
        return (self.page == "home"
                and self.home_mode == "分形档案"
                and not self.has(TOMB_LEVEL, area=(300, 150, 1700, 950))
                and not self.has("庸众集", area=(1550, 860, 1910, 1040), contains=True)
                and self.has(*FRACTAL_STORY_LEVELS, area=(300, 150, 1700, 950)))

    @property
    def collection_level(self):
        return next((name for name in COLLECTION_LEVELS if self.has(name, area=(50, 30, 550, 170))), None)

    @property
    def selected_tendency(self):
        if self.page == "tendency":
            return next((value for value in TENDENCIES
                         if self.has(value, area=(600, 850, 1400, 930), contains=True)), None)
        label = self.find(*TENDENCIES, area=(1100, 790, 1550, 880))
        return label.text if label else None

    @cached_property
    def collection_cards(self):
        cards = []
        for name in COLLECTION_LEVELS:
            label = self.find(name, area=(280, 300, 1780, 1030))
            if label is None:
                continue
            x, y = label.point
            area = (max(0, x-340), max(0, y-45), x-140, min(1080, y+75))
            complete = bool(self.match("./assets/images/share/unknowable/collection_complete.png", area, .85, (.85, 1.15)))
            opened = bool(self.match("./assets/images/share/unknowable/collection_open.png", area, .85, (.9, 1.1)))
            cards.append(CollectionCard(name, label.point, complete if complete != opened else None))
        return tuple(cards)

    @property
    def difficulty(self):
        for area, pattern in (((580, 110, 815, 190), r"难题等级([0-6])"),
                              ((270, 250, 450, 315), r"追加难题\+([0-6])")):
            for label in self.texts(area):
                if match := re.search(pattern, label.text):
                    return int(match[1])
        if self.has("难题模式", area=(300, 250, 750, 600)) and self.has("后解锁", contains=True):
            return 0
        return None

    def difficulty_button_enabled(self, increase):
        if self.has("难题模式", area=(300, 250, 750, 600)) and self.has("后解锁", contains=True):
            return False
        area = (812, 530, 835, 566) if increase else (235, 530, 258, 566)
        pixels = self.crop(area).astype(np.int16)
        # 可用按钮和边框呈红色；达到已解锁上限时变为灰色。
        return np.count_nonzero((pixels[:, :, 0] > pixels[:, :, 1]+40) & (pixels[:, :, 0] > 100)) >= 20

    @property
    def fourth_rounds(self):
        return next((int(match[1]) for label in self.texts((600, 300, 1400, 390))
                     if (match := re.search(r"额外轮次计数[：:]?(\d+)", label.text))), None)

    @property
    def fourth_cost(self):
        return next((int(match[1]) for label in self.texts((600, 385, 1780, 450))
                     if (match := re.search(r"需要消耗(\d+)额外轮次计数", label.text))), None)

    def match(self, path, area=WHOLE, threshold=.86, scales=None):
        sample = template(path)
        pixels = cv2.cvtColor(self.crop(area), cv2.COLOR_RGB2BGR)
        if sample is None or min(pixels.shape[:2]) == 0:
            return None
        if scales is not None:
            score, (x, y) = ImageUtils.scale_and_match_template(pixels, sample, scale_range=scales)
        elif pixels.shape[0] >= sample.shape[0] and pixels.shape[1] >= sample.shape[1]:
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(pixels, sample, cv2.TM_CCOEFF_NORMED))
        else:
            return None
        if score < threshold:
            return None
        return (area[0] + x + sample.shape[1] // 2, area[1] + y + sample.shape[0] // 2)

    @cached_property
    def stage(self):
        labels = self.texts((0, 15, 650, 55))
        found = next((stage for label in labels if (stage := parse_stage(label.text))), None)
        return found or parse_stage("".join(label.text for label in sorted(labels, key=lambda label: label.point[0])))

    @cached_property
    def battle(self):
        return bool(self.match("./assets/images/purefiction/battle_speed.png", (1520, 0, 1840, 100), .88, (.58, 1.05))
                    or self.match("./assets/images/purefiction/battle_pause.png", (1770, 0, 1920, 100), .88))

    def round_key(self, area):
        # 场景明暗会改变键帽底色，核对金色圆环的尺寸、封闭轮廓与黑色中心。
        pixels = self.crop(area)
        hsv = cv2.cvtColor(pixels, cv2.COLOR_RGB2HSV)
        mask = cv2.inRange(hsv, (12, 55, 100), (45, 255, 255))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, width, height = cv2.boundingRect(contour)
            if not (26 <= width <= 48 and 26 <= height <= 48 and .80 < width/height < 1.25):
                continue
            area = cv2.contourArea(contour)
            perimeter = cv2.arcLength(contour, True)
            if perimeter and 4*np.pi*area/perimeter**2 > .75:
                core = hsv[y+height//3:y+2*height//3, x+width//3:x+2*width//3]
                if np.mean(core[:, :, 2]) < 190:
                    return True
        return False

    @cached_property
    def target_locked(self):
        # 暂停使用原锁定识别，保留以便后续对照。
        # area = (550, 20, 1400, 95)
        # if self.round_key(area):
        #     return True
        # # 金色布景会和键帽外圈连成一片，改从黑色圆心核对周围的金色圆环。
        # hsv = cv2.cvtColor(self.crop(area), cv2.COLOR_RGB2HSV)
        # dark = cv2.inRange(hsv, (0, 0, 0), (179, 255, 100))
        # gold = cv2.inRange(hsv, (12, 55, 100), (45, 255, 255)) > 0
        # contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        # for contour in contours:
        #     x, y, width, height = cv2.boundingRect(contour)
        #     if not (26 <= width <= 42 and 26 <= height <= 42 and .80 < width/height < 1.25):
        #         continue
        #     perimeter = cv2.arcLength(contour, True)
        #     if not perimeter or 4*np.pi*cv2.contourArea(contour)/perimeter**2 <= .75:
        #         continue
        #     if x < 4 or y < 4 or x+width+4 > hsv.shape[1] or y+height+4 > hsv.shape[0]:
        #         continue
        #     yy, xx = np.ogrid[:height+8, :width+8]
        #     radius = ((xx-(width-1)/2-4)/(width/2))**2 + ((yy-(height-1)/2-4)/(height/2))**2
        #     rim = (radius >= 1) & (radius <= 1.5)
        #     if np.mean(gold[y-4:y+height+4, x-4:x+width+4][rim]) >= .45:
        #         return True
        # # 细金边可能无法分割成完整圆环，模板也必须在 OCR 前参与即时锁定检测。
        # return bool(self.match("./assets/images/share/unknowable/target_lock.png", (550, 20, 1400, 160), .86))
        # 与差分宇宙使用相同的敌对目标模板、裁剪范围和阈值。
        return bool(self.match("./assets/images/screen/divergent_universe/enemy.png", (675, 41, 949, 78), .9))

    @cached_property
    def interaction_ready(self):
        return self.round_key((1050, 560, 1135, 665))

    @cached_property
    def hud_collapse_button(self):
        return self.match("./assets/images/screen/divergent_universe/show.png", (383, 57, 454, 105), .9)

    @cached_property
    def page(self):
        from tasks.weekly.weekly_reward import WEEKLY_TITLE

        if self.has("混沌涟漪", contains=True):
            return "story_required"
        if self.has("点击空白处关闭", "点击领取今日补给", area=(700, 740, 1220, 1080)):
            return "close"
        if self.has("权限解锁", area=(750, 80, 1180, 220)):
            return "unlock"
        if self.has("积分奖励", area=WEEKLY_TITLE):
            return "weekly_reward"
        if self.has("积分线已更新", area=(700, 420, 1220, 650)):
            return "score_update"
        if (self.has("结束本场战斗并重置", area=(500, 450, 1450, 570), contains=True)
                and self.has("取消", area=(550, 610, 900, 750))
                and self.has("确认", area=(1000, 610, 1450, 750))):
            return "exit"
        if (self.has("切换为队伍中预设的命途", area=(450, 420, 1470, 720), contains=True)
                and self.has("取消", "取消启用", area=(500, 660, 960, 880))
                and self.has("确认", "确认启用", area=(960, 660, 1450, 880))):
            return "path_switch"
        if (self.has("替换权杖", area=(50, 30, 350, 170))
                or self.has("替换权杖", area=(700, 40, 1250, 135))):
            return "scepter_replace"
        if self.has("不可知域", area=(650, 170, 1300, 320), contains=True):
            return "domain_tutorial"
        if (self.has("第四位面开启", area=(100, 550, 600, 710))
                and self.has("确认前往", area=(980, 690, 1450, 810))):
            return "fourth_entry"
        if self.has("合成", area=(1100, 930, 1600, 1055)) and workbench_remaining(self) is not None:
            return "bench_synthesis"
        if self.has("改装预览", area=(700, 50, 1250, 180)) and self.has("改装", area=(1550, 930, 1900, 1060)):
            return "bench_preview"
        for title, page in (("组件覆写", "bench_rewrite"), ("组件合成", "bench_synthesis"),
                            ("权杖改装", "bench_upgrade")):
            if self.has(title, area=(50, 30, 550, 170)):
                return page
        # 场景内的悬浮名称也可能移到左上角，菜单还须有右侧功能选项。
        if (self.has("造物调试台", area=(50, 30, 550, 170))
                and self.has("组件覆写", "组件合成", "权杖改装", area=(1100, 180, 1850, 900))):
            return "bench_menu"
        choices = (("选择权杖", "scepter"), ("选择组件", "component"), ("选择奇物", "curio"))
        for title, page in choices + (("事件", "event"),):
            if self.has(title, area=(50, 30, 350, 170), contains=title != "事件"):
                return page
        for title, page in choices:
            if self.has(title, area=(600, 70, 1320, 205), contains=True):
                return page
        if self.has("获得额外组件", area=(550, 90, 1380, 210), contains=True):
            return "component"
        if self.has("请选择倾向", area=(600, 120, 1320, 300)):
            return "tendency"
        if self.has("返回主界面", area=(450, 880, 1500, 1050)):
            return "result"
        if (self.has("战斗失败", "挑战失败", area=(500, 100, 1400, 650))
                or self.has("全队已倒下", area=(500, 100, 1400, 650), contains=True)):
            return "defeat"
        if self.has("继续进度", area=(1400, 900, 1910, 1040)):
            return "resume"
        if self.has("启动「模拟宇宙」", area=(1400, 900, 1910, 1040)):
            return "setup"
        if (self.home_mode == "庸众集" and self.has("不可知域", area=(50, 20, 350, 150))
                or self.has(TOMB_LEVEL, area=(300, 150, 1700, 950))
                or self.has("不可知域", area=(50, 20, 350, 150))
                and (self.has("重整模型") or self.has(*FRACTAL_STORY_LEVELS, area=(300, 150, 1700, 950)))):
            return "home"
        if (self.has("结束并结算", "结束探索", "确认结算", "暂离", "继续挑战", "继续探索", area=(100, 600, 1840, 1050))
                or self.has("结束并结算", "结束探索", "确认结束进程", "结算并重置进度", contains=True)
                and self.has("确认", "确定", area=(600, 600, 1600, 1050))):
            return "exit"
        if self.stage:
            return "field"
        if self.battle:
            return "battle"
        if self.has("扩展装置", area=(80, 20, 300, 120)):
            return "expansion"
        if self.match("./assets/images/screen/divergent_universe/event_option.png", threshold=.90):
            return "event"
        if any(self.match(f"./assets/images/screen/divergent_universe/event_{kind}.png", threshold=.9)
               for kind in ("next", "choose", "leave")):
            return "event"
        return "unknown"

    @cached_property
    def single_card_layout(self):
        gray = cv2.cvtColor(self.pixels, cv2.COLOR_RGB2GRAY)
        edges = np.abs(cv2.Sobel(gray, cv2.CV_16S, 1, 0, ksize=3))
        columns = np.count_nonzero(edges[270:820] > 40, axis=0)
        def border(x):
            return np.max(columns[x-15:x+16]) >= 250
        return border(755) and border(1165) and not any(border(x) for x in (285, 695, 1225, 1635))

    def choices(self, tendency):
        # 卡名位于插图和说明之间。动画背面没有卡名，等待翻面再选择。
        names = self.texts((275, 440, 1645, 525))
        groups = []
        for label in sorted(names, key=lambda item: item.point[0]):
            if not groups or abs(label.point[0] - groups[-1].point[0]) > 150:
                groups.append(label)
        if len(groups) not in (1, 2, 3) or len(groups) == 1 and not self.single_card_layout:
            return ()
        centers = (490, 960, 1430) if len(groups) == 3 else (725, 1195) if len(groups) == 2 else (960,)
        if len(groups) == 1:
            groups = [min(names, key=lambda label: abs(label.point[1]-500))]
        if any(abs(label.point[0] - x) > 100 for label, x in zip(groups, centers)):
            return ()
        result = []
        for index, (name, center) in enumerate(zip(groups, centers)):
            left, right = center - 205, center + 205
            catalog = bool(self.match("./assets/images/share/unknowable/catalog.png", (left, 225, right, 340), .85))
            green_labels = []
            for label in self.texts((left, 780, right, 860)):
                x, y = label.point
                hsv = cv2.cvtColor(self.crop((max(left, x-65), y-14, min(right, x+65), y+14)), cv2.COLOR_RGB2HSV)
                if np.count_nonzero(cv2.inRange(hsv, (35, 45, 90), (95, 255, 255))) >= 20:
                    green_labels.append(label.text)
            count = any(re.search(r"[×xX]2", label.text) for label in self.texts((left, 240, left+120, 345)))
            result.append(Choice(index, (center, 470), name.text, catalog,
                                 sum(tendency in label for label in green_labels),
                                 sum(tendency not in label for label in green_labels), count))
        return tuple(result)


@dataclass(frozen=True)
class Portal:
    color: str
    point: tuple[int, int]
    size: int


_PORTAL_COLOR_ORDER = ("red", "blue", "green", "purple")
_PORTAL_COLOR_RANGES = {
    "red": (((0, 110, 170), (24, 255, 255)), ((170, 110, 170), (179, 255, 255))),
    "blue": (((95, 100, 175), (125, 255, 255)),),
    "green": (((35, 80, 130), (94, 255, 255)),),
    "purple": (((126, 80, 160), (169, 255, 255)),),
}
_PORTAL_SOURCES = {
    "red": (("portal_combat", 28, 300), ("portal_red_far", 20, 150), ("portal_boss", 20, 220),
            ("portal_boss_sharp", 20, 220), ("portal_boss_face", 18, 140), ("portal_elite", 20, 140),
            ("portal_encounter", 18, 140), ("portal_purple", 18, 140)),
    "blue": (("portal_blue", 20, 300), ("portal_blue_far", 20, 150), ("portal_question", 18, 140),
             ("portal_reward", 18, 220)),
    "green": (("portal_rest", 20, 200),),
    "purple": (("portal_purple", 18, 240), ("portal_boss_sharp", 20, 240)),
}
# 远景菱形光晕与弱纹理远图缺少清晰白色前景，保留灰度匹配；其余中央白色几何图标改用最小通道白度匹配，
# 剥离高饱和火焰/漩涡背景，兼容高/低 Bloom 泛光与不同明暗场景。
_PORTAL_GRAY_TEMPLATES = frozenset({"portal_red_far", "portal_blue_far", "portal_boss_face"})
_PORTAL_CLOSE_KERNEL = np.ones((3, 3), np.uint8)


def _portal_whiteness(pixels):
    c0, c1, c2 = cv2.split(pixels)
    # 轻微高斯平滑（sigma=0.6）统一低泛光锐利描边与高泛光模板频段，抑制亚像素相位差且避免引入背景误检。
    return cv2.GaussianBlur(cv2.min(cv2.min(c0, c1), c2), (0, 0), 0.6)


@lru_cache(maxsize=24)
def _portal_template_channel(filename):
    image = template(f"./assets/images/share/unknowable/{filename}.png")
    if filename in _PORTAL_GRAY_TEMPLATES:
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # min(B, G, R) == min(R, G, B)，高饱和彩色漩涡落到接近 0，白色中央图标保持高亮。
    return _portal_whiteness(image)


@lru_cache(maxsize=2048)
def _portal_scaled_template(filename, tw):
    source = _portal_template_channel(filename)
    th = round(tw * source.shape[0] / source.shape[1])
    return cv2.resize(source, (tw, th), interpolation=cv2.INTER_AREA)


def _portal_scales(minimum, upper, ratio=1.085):
    """按恒定比例生成候选尺度，避免锐利线条图标落入粗采样间隙。"""
    if upper < minimum:
        return ()
    count = max(1, int(np.ceil(np.log(max(upper / minimum, 1.0)) / np.log(ratio))) + 1)
    return tuple(dict.fromkeys(round(size) for size in np.geomspace(minimum, upper, count)))


def _portal_pixels(image):
    if isinstance(image, Frame):
        return image.pixels
    if isinstance(image, np.ndarray) and image.shape == (1080, 1920, 3):
        return image
    if image.mode != "RGB":
        image = image.convert("RGB")
    if image.size != (1920, 1080):
        image = image.resize((1920, 1080))
    return np.asarray(image)


def _merge_portal_boxes(boxes):
    """合并同一区域内紧邻或重叠的色块，避免碎片特效重复扫描同一片像素。"""
    merged = []
    for x, y, width, height in sorted(boxes, key=lambda item: item[2] * item[3], reverse=True):
        x2, y2 = x + width, y + height
        for index, (mx, my, mx2, my2, mw, md) in enumerate(merged):
            if x <= mx2 + 12 and x2 >= mx - 12 and y <= my2 + 24 and y2 >= my - 24:
                nx, ny, nx2, ny2 = min(x, mx), min(y, my), max(x2, mx2), max(y2, my2)
                if (nx2 - nx) * (ny2 - ny) <= 1.8 * (width * height + (mx2 - mx) * (my2 - my)):
                    merged[index] = (nx, ny, nx2, ny2, max(mw, width), max(md, width, height))
                    break
        else:
            merged.append((x, y, x2, y2, width, max(width, height)))
    return [(max(0, x - 20), max(80, y - 80), min(1920, x2 + 20), min(850, y2 + 20), mw, md)
            for x, y, x2, y2, mw, md in merged]


def find_portals(image, *, colors=None, stop_on_match=False):
    """先按颜色取候选，再核对中央图案，排除地毯、符文与角色特效。"""
    pixels = _portal_pixels(image)
    selected_colors = _PORTAL_COLOR_ORDER if colors is None else tuple(
        dict.fromkeys(color for color in colors if color in _PORTAL_COLOR_RANGES))
    if not selected_colors:
        return ()
    # 只转换掩码有效区 y=[150, 850), x=[30, 1900)，跳过顶部、底部与左右边缘。
    hsv = cv2.cvtColor(pixels[150:850, 30:1900], cv2.COLOR_RGB2HSV)
    gray_roi = None
    white_roi = None
    result = []
    for color in selected_colors:
        ranges = _PORTAL_COLOR_RANGES[color]
        mask = cv2.inRange(hsv, *ranges[0])
        for low, high in ranges[1:]:
            mask |= cv2.inRange(hsv, low, high)
        mask[:30, :450] = 0       # 对应全图 [:180, :480]
        mask[20:650, 1610:] = 0   # 对应全图 [170:800, 1640:]
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _PORTAL_CLOSE_KERNEL,
                                borderType=cv2.BORDER_CONSTANT, borderValue=0)
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
        boxes = []
        for index in range(1, count):
            x, y, width, height, area = stats[index]
            if not (12 <= width <= 650 and 15 <= height <= 760 and .25 < width/height < 2):
                continue
            if not .12 < area / (width * height) < .90:
                continue
            boxes.append((int(x + 30), int(y + 150), int(width), int(height)))
        if not boxes:
            continue
        for left, top, right, bottom, width, size_dim in _merge_portal_boxes(boxes):
            patch_gray = None
            patch_white = None
            patch_gray_half = None
            patch_white_half = None
            best = (0.0, None, 0, None, 18, 0)
            for filename, minimum, maximum in _PORTAL_SOURCES[color]:
                upper = min(width * 1.8, maximum)
                if upper < minimum:
                    continue
                is_gray = filename in _PORTAL_GRAY_TEMPLATES
                if is_gray:
                    if gray_roi is None:
                        gray_roi = cv2.cvtColor(pixels[80:850], cv2.COLOR_RGB2GRAY)
                    if patch_gray is None:
                        patch_gray = gray_roi[top - 80:bottom - 80, left:right]
                    patch = patch_gray
                else:
                    if white_roi is None:
                        white_roi = _portal_whiteness(pixels[80:850])
                    if patch_white is None:
                        patch_white = white_roi[top - 80:bottom - 80, left:right]
                    patch = patch_white
                for tw in _portal_scales(minimum, upper):
                    sample = _portal_scaled_template(filename, tw)
                    th = sample.shape[0]
                    if th > patch.shape[0] or tw > patch.shape[1]:
                        continue
                    if tw >= 36 and patch.shape[0] >= 72 and patch.shape[1] >= 72:
                        if is_gray:
                            if patch_gray_half is None:
                                patch_gray_half = cv2.resize(
                                    patch_gray, (patch_gray.shape[1] // 2, patch_gray.shape[0] // 2),
                                    interpolation=cv2.INTER_AREA)
                            patch_half = patch_gray_half
                        else:
                            if patch_white_half is None:
                                patch_white_half = cv2.resize(
                                    patch_white, (patch_white.shape[1] // 2, patch_white.shape[0] // 2),
                                    interpolation=cv2.INTER_AREA)
                            patch_half = patch_white_half
                        half_sample = _portal_scaled_template(filename, max(8, tw // 2))
                        if half_sample.shape[0] <= patch_half.shape[0] and half_sample.shape[1] <= patch_half.shape[1]:
                            _, half_score, _, _ = cv2.minMaxLoc(
                                cv2.matchTemplate(patch_half, half_sample, cv2.TM_CCOEFF_NORMED))
                            if half_score < .62:
                                continue
                    _, score, _, position = cv2.minMaxLoc(cv2.matchTemplate(patch, sample, cv2.TM_CCOEFF_NORMED))
                    if score > best[0]:
                        best = (score, (int(left + position[0] + tw // 2), int(top + position[1] + th // 2)),
                                tw, filename, minimum, int(upper))
                if best[0] >= .88:
                    break
            if .76 <= best[0] < .84 and best[3] is not None:
                # 尖冠图案也用于红色首领入口。补查相邻整数尺寸，避免粗采样漏掉正面图案。
                filename = best[3]
                best_min, best_upper = best[4], best[5]
                patch = patch_gray if filename in _PORTAL_GRAY_TEMPLATES else patch_white
                for tw in range(max(best_min, best[2] - 3), min(best_upper, best[2] + 3) + 1):
                    sample = _portal_scaled_template(filename, tw)
                    th = sample.shape[0]
                    if th > patch.shape[0] or tw > patch.shape[1]:
                        continue
                    _, score, _, position = cv2.minMaxLoc(cv2.matchTemplate(patch, sample, cv2.TM_CCOEFF_NORMED))
                    if score > best[0]:
                        best = (score, (int(left + position[0] + tw // 2), int(top + position[1] + th // 2)),
                                tw, filename, best_min, best_upper)
            # 靠近后的首领图案受火焰动画影响会轻微波动；只给足够大的红色图案留出余量。
            threshold = .82 if color == "red" and best[2] >= 32 else .84
            if best[0] >= threshold and not any(item.color == color and abs(item.point[0] - best[1][0]) < 20
                                                and abs(item.point[1] - best[1][1]) < 20 for item in result):
                result.append(Portal(color, best[1], size_dim))
        if stop_on_match and result:
            break
    return tuple(sorted(result, key=lambda portal: (portal.color != "red", abs(portal.point[0] - 960))))


_BASE_FIND_PORTALS = find_portals


def portal_text_targets(frame, existing=(), *, colors=None):
    """仅根据当前帧已有 OCR 悬浮文字补充入口目标，不重复执行图案识别。"""
    allowed = None if colors is None else set(colors)
    result = list(existing)
    added = []
    for label in frame.texts((100, 90, 1620, 850)):
        if 1020 <= label.point[0] < 1620 and 550 <= label.point[1] < 720:
            continue  # 交互面板属于 HUD，不能用它的位置调整视角。
        if (700 <= label.point[0] < 1220 and label.point[1] < 210 and frame.stage
                and frame.has(f"{frame.stage.area}/{frame.stage.total}", area=(820, 90, 1100, 160), contains=True)):
            continue  # 刚进入或重进区域时顶部中央的「N/M 区域-…」横幅属于当前区域标题，不是出口悬浮字。
        color = portal_color(label.text)
        if not color or allowed is not None and color not in allowed:
            continue
        nearby = [item for item in result if abs(item.point[0] - label.point[0]) < max(90, min(item.size, 160))]
        if nearby:
            # 遭遇也可能是红色入口，以实拍颜色为准，文字只补充没有图案识别结果的目标。
            continue
        if not any(item.color == color and abs(item.point[0] - label.point[0]) < 40 for item in result):
            portal = Portal(color, (label.point[0], label.point[1] + 50), 40)
            result.append(portal)
            added.append(portal)
    return tuple(sorted(added, key=lambda item: (item.color != "red", abs(item.point[0] - 960))))


def portal_targets(frame, *, colors=None, stop_on_match=False):
    if find_portals is _BASE_FIND_PORTALS:
        result = list(find_portals(frame, colors=colors, stop_on_match=stop_on_match))
    else:
        result = list(find_portals(frame.image))
        if colors is not None:
            allowed = set(colors)
            result = [item for item in result if item.color in allowed]
    if frame.labels:
        result.extend(portal_text_targets(frame, result, colors=colors))
    return tuple(sorted(result, key=lambda item: (item.color != "red", abs(item.point[0] - 960))))


_BASE_PORTAL_TARGETS = portal_targets


def track_portal(frame, previous, expected_point):
    """只跟踪已经核验的红色入口，图案暂被遮挡时不重新按颜色选择任意目标。"""
    if previous is None or previous.color != "red" or expected_point is None:
        return None
    expected_x, expected_y = expected_point
    if not 30 <= expected_x < 1640 or not 150 <= expected_y < 650:
        return None
    pixels = _portal_pixels(frame if isinstance(frame, Frame) else frame.image)
    hsv = cv2.cvtColor(pixels[150:650, 30:1640], cv2.COLOR_RGB2HSV)
    # 缩窄橙色范围，防止入口火焰与休整区金色背景连成一片。
    mask = cv2.inRange(hsv, (0, 110, 170), (13, 255, 255))
    mask |= cv2.inRange(hsv, (170, 110, 170), (179, 255, 255))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _PORTAL_CLOSE_KERNEL,
                            borderType=cv2.BORDER_CONSTANT, borderValue=0)
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidates = []
    for x, y, width, height, area in stats[1:count]:
        if not (15 <= width <= 350 and 45 <= height <= min(500, max(150, previous.size*2.5))
                and .12 < width/height < 1.5 and .12 < area/(width*height) < .95):
            continue
        point = int(x + 30 + width / 2), int(y + 150 + height / 2)
        dx, dy = abs(point[0]-expected_x), abs(point[1]-expected_y)
        if dx <= 180 and dy <= 90:
            score = dx/180+dy/90+.1*abs(np.log(max(width, height)/max(1, previous.size)))
            candidates.append((score, Portal("red", point, int(max(previous.size, width, height)))))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def distinct_event_boxes(boxes, tolerance=(30, 30)):
    """合并全图、局部以及同次推理重复报告的画框，保留彼此不同的事件。"""
    result = []
    for box in boxes:
        (x1, y1), (x2, y2) = box
        area = max(0, x2-x1)*max(0, y2-y1)
        if not area:
            continue
        duplicate = False
        for (left, top), (right, bottom) in result:
            other_area = (right-left)*(bottom-top)
            intersection = max(0, min(x2, right)-max(x1, left))*max(0, min(y2, bottom)-max(y1, top))
            close = (abs((x1+x2-left-right)/2) < tolerance[0]
                     and abs((y1+y2-top-bottom)/2) < tolerance[1])
            if (close or intersection/(area+other_area-intersection) >= .5
                    or intersection/min(area, other_area) >= .8):
                duplicate = True
                break
        if not duplicate:
            result.append(box)
    return result
