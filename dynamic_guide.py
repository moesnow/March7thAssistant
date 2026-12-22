# -*- coding: utf-8 -*-
"""任务内动态攻略读取：打开游戏内攻略面板第一条，识别阵容，构造 Lineup。

供 currency_wars.py 在"进入对局后、开始打之前"调用，实现每局自动选第一条攻略。
只用传入的 Automation 对象（已提权、已初始化），不新建进程、不冲突。
"""
import json
import os
import re
import time
from pathlib import Path

import sys

def _asset_root() -> Path:
    """冻结后 __file__ 在 libraries/ 下，而 assets 随 exe 放在同级（见 module/localization）。"""
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    return base if (base / "assets").is_dir() else Path(__file__).resolve().parent

ROOT = _asset_root()
CH_DIR = ROOT / "assets" / "images" / "share" / "character"
NAMES = json.loads((ROOT / "assets" / "config" / "character_names.json").read_text(encoding="utf-8"))
_IS_ANDROID = sys.platform == "android" or hasattr(sys, "getandroidapilevel")
from utils.paths import error_screenshots_dir
OUT_DIR = Path(error_screenshots_dir())  # 读攻略失败的诊断截图与本次读到的攻略，落在项目标准日志目录
if not _IS_ANDROID:
    OUT_DIR.mkdir(parents=True, exist_ok=True)


def _save_debug_image(image, filename):
    if _IS_ANDROID:
        return
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    image.save(OUT_DIR / filename)

# 面板导航坐标（截图1920x1080）
GUIDE_ICON = (1585, 35, 1635, 95)       # 对局右上角四个图标最左的书本（实测 x1590-1635,y35-95）
RECOMMEND_TAB = None                    # 推荐攻略 tab 位置由 OCR 实时定位（对局面板默认已选中）
FIRST_TITLE = (70, 245, 440, 280)       # 列表第一条标题区
BACK_DETAIL = (45, 35, 80, 75)          # 详情页左上返回
BACK_LIST = (1825, 38, 1875, 85)        # 列表右上返回

# 头像框（详情页截图坐标）
FRONT_BOXES = [(815 + i * 135, 325, 815 + i * 135 + 130, 495) for i in range(4)]
BACK_BOXES = [(500 + i * 118, 570, 500 + i * 118 + 112, 740) for i in range(5)]

# SIFT 阈值
MIN_MATCHES = 10   # 实测 front_0 瓦尔特=13分/top2=7分，旧阈值15+2倍会漏掉主C
RATIO = 1.5


def _click(auto, box, retries=3):
    # 截图可能被缩放到 1920 宽（4K 下 screenshot_scale_factor < 1），
    # 点击前须乘回缩放系数，否则点在约一半位置。
    ox, oy = auto.screenshot_pos[0], auto.screenshot_pos[1]
    scale = getattr(auto, "screenshot_scale_factor", 1) or 1
    sb = ((ox + box[0] * scale, oy + box[1] * scale),
          (ox + box[2] * scale, oy + box[3] * scale))
    for _ in range(retries):
        if auto.click_element_with_pos(sb):
            return True
        time.sleep(0.6)
    return False


def _texts(auto):
    import numpy as np
    from module.ocr import ocr
    return [(t, b) for b, (t, c) in (ocr.recognize_multi_lines(np.array(auto.screenshot)) or [])]


def _dismiss_overlays(auto, logger):
    """关掉挡在备战页上的一次性弹窗（本局奇遇/节点说明等），否则书本图标点不到。"""
    for _ in range(4):
        auto.take_screenshot()
        words = [t for t, _ in _texts(auto)]
        if not any("点击空白处继续" in t or "本局奇遇" in t or "节点说明" in t for t in words):
            return True
        # 点画面中央空白处关弹窗（避开按钮/卡片），_click 已处理 4K 缩放
        _click(auto, (700, 560, 760, 620), retries=1)
        import time as _t
        _t.sleep(0.7)
    return False


def _read_detail(auto, logger):
    """从当前对局打开攻略面板→第一条详情，返回 (texts, image)。失败返回 (None, None)。"""
    if not _dismiss_overlays(auto, logger):
        logger.warning("动态攻略：备战页弹窗未关掉，跳过")
        return None, None
    # 先在游戏截图里识别书本图标再点（找不到就不点，避免盲点误操作）。
    # 项目标准做法：click_element 内部 find_element 定位后走统一输入通道，前后台一致。
    if not auto.click_element("./assets/images/screen/currency_wars/s2_guide_book.png", "image", 0.9,
                              max_retries=3, crop=(1550 / 1920, 20 / 1080, 390 / 1920, 100 / 1080)):
        logger.warning("动态攻略：未找到攻略面板入口（书本图标），跳过")
        return None, None
    # 面板加载需要时间（任务内 OCR 上下文更重），轮询直到出现列表或超时
    texts = []
    for _ in range(5):
        time.sleep(0.6)
        auto.take_screenshot()
        texts = _texts(auto)
        if any("热门攻略" in t or "推荐攻略" in t or "攻略" in t for t, _ in texts):
            break
    if not any("热门攻略" in t or "推荐攻略" in t for t, _ in texts):
        logger.warning(f"动态攻略：未识别到攻略列表，跳过。当前文字={[t for t, _ in texts][:12]}")
        _save_debug_image(auto.screenshot, "reread_fail.png")
        _back_to_battle(auto)
        return None, None
    # 对局内面板第二层有「推荐攻略|热门攻略|收藏」，推荐攻略才是按当前阵容动态推荐的列表。
    # 默认通常已选中推荐攻略，但显式点一次以防游戏记住了别的 tab（上层"热门攻略"也含同名，取 y<170 的下层）。
    rec = next((b for t, b in texts if "推荐攻略" in t), None)
    if rec:
        _click(auto, (rec[0][0] - 5, rec[0][1] - 5, rec[2][0] + 5, rec[2][1] + 5))
        # 等列表真正切换：轮询到带【】的攻略标题出现（推荐条目都带【】）。
        # 只 sleep 固定时间是竞态——切 tab 慢时会点到旧热门攻略的第一条。
        for _ in range(6):
            time.sleep(0.4)
            auto.take_screenshot()
            texts = _texts(auto)
            if any(t.startswith("【") and "】" in t for t, _ in texts):
                break
        logger.debug("动态攻略：已点选下层「推荐攻略」tab")
    else:
        logger.warning("动态攻略：未识别到「推荐攻略」tab，沿用默认选中项")
    # 优先点 OCR 定位到的第一条【】标题（列表刷新后仍是实际首条），
    # 找不到才退回固定坐标 FIRST_TITLE。
    first_box = next((b for t, b in texts if t.startswith("【") and "】" in t), None)
    if first_box:
        # recognize_multi_lines 的 box 是四个 [x,y] 顶点，不是 (x1,y1,x2,y2)，
        # 必须像 rec 那样逐点解包，否则 first_box[0]-5 会 TypeError。
        opened = _click(auto, (max(first_box[0][0] - 5, 0), max(first_box[0][1] - 5, 0),
                               first_box[2][0] + 5, first_box[2][1] + 5))
    else:
        opened = _click(auto, FIRST_TITLE)
    if not opened:
        logger.warning("动态攻略：无法打开第一条攻略，跳过")
        _back_to_battle(auto)
        return None, None
    # 轮询等详情页出现（"攻略详情"或"运营思路"），确保截图是完整详情页
    for _ in range(5):
        time.sleep(0.6)
        auto.take_screenshot()
        detail_texts = _texts(auto)
        if any("攻略详情" in t or "运营思路" in t or "阵容详情" in t for t, _ in detail_texts):
            return detail_texts, auto.screenshot.copy()
    logger.warning("动态攻略：详情页未加载完成，跳过")
    _save_debug_image(auto.screenshot, "reread_detail_fail.png")
    _back_to_battle(auto)
    return None, None


def _back_to_battle(auto, texts=None):
    """从详情/列表返回对局。用「看到备战标志」做成功判据，不靠「面板文字消失」（OCR 单帧会漏字）。"""
    for _ in range(8):
        auto.take_screenshot()  # 关键：必须重读当前页，不能用调用方的旧截图
        texts = _texts(auto)
        words = [t for t, _ in texts]
        # 注意：详情页也有"前台区域/后台区域"（展示阵容），不能用它判对局！
        # 对局专属标志：备战阶段 / 商店 / 购买经验 / 出战，且绝不能有"攻略详情"。
        in_panel = any("攻略详情" in t or "运营思路" in t or "热门攻略" in t or "我的阵容" in t for t in words)
        in_battle = any("备战阶段" in t or "商店" in t or "购买经验" in t or "出战" in t for t in words)
        if in_battle and not in_panel:
            return True
        # 详情页和列表页的返回箭头都在右上角同一位置（实测），统一用 BACK_LIST。
        # BACK_DETAIL（左上）是错的——那里只有"货币战争 攻略详情"标题，没有返回键。
        _click(auto, BACK_LIST, retries=2)
        time.sleep(0.8)
    return False


def _match_avatars(image):
    """详情页 9 张卡面 → SIFT 配对角色名。返回 (front, back, details)。"""
    import cv2
    import numpy as np
    from PIL import Image

    sift = cv2.SIFT_create(nfeatures=300, contrastThreshold=0.02)
    gallery = {}
    for p in CH_DIR.glob("*.png"):
        g = cv2.cvtColor(np.array(Image.open(p).convert("RGB")), cv2.COLOR_RGB2BGR)
        gray = cv2.cvtColor(g, cv2.COLOR_BGR2GRAY)
        k, d = sift.detectAndCompute(gray, None)
        if d is not None:
            gallery[p.stem] = (k, d)
    bf = cv2.BFMatcher()
    details = {}

    def has_c_mark(card):
        """头像左上角黄色圆圈 C 标志（与 detect_cores.py 同阈值）：有C的黄色像素>8。"""
        rgb = cv2.cvtColor(card, cv2.COLOR_BGR2RGB)
        corner = rgb[:28, :28]
        return int(((corner[:, :, 0] > 140) & (corner[:, :, 1] > 105) & (corner[:, :, 2] < 95)).sum()) > 8

    c_cards = []

    def one(box, prefix, index):
        card = cv2.cvtColor(np.array(image.crop(box).convert("RGB")), cv2.COLOR_RGB2BGR)
        marked = has_c_mark(card)
        k, d = sift.detectAndCompute(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), None)
        if d is None:
            return None
        scores = []
        for en, (kg, dg) in gallery.items():
            ms = bf.knnMatch(d, dg, k=2)
            good = [m for m, n in ms if m.distance < 0.72 * n.distance]
            scores.append((len(good), en))
        scores.sort(reverse=True)
        top = scores[0]
        second = scores[1][0] if len(scores) > 1 else 0
        name = NAMES.get(top[1], top[1]) if top[0] >= MIN_MATCHES and top[0] >= RATIO * second else None
        details[f"{prefix}_{index}"] = [
            {"score": s, "en": en, "cn": NAMES.get(en, en)} for s, en in scores[:3]
        ]
        if marked and name:
            c_cards.append(name)  # C 标志角色的名字（输出C，可能多个）
        return name

    front = [n for i, b in enumerate(FRONT_BOXES) if (n := one(b, "front", i))]
    back = [n for i, b in enumerate(BACK_BOXES) if (n := one(b, "back", i))]
    return front, back, details, c_cards


def _parse_operation(text):
    result = {"level_from": (1, 2), "three_star_level": 9, "settle_with": (), "key_supports": ()}
    if not text:
        return result
    m = re.search(r"(\d+)\s*级\s*搜", text)
    if m:
        result["three_star_level"] = int(m.group(1))
    m = re.search(r"装备先给([\u4e00-\u9fa5]{2,4})", text)
    if m:
        result["key_supports"] = (m.group(1),)
    return result


def read_and_build_lineup(auto, logger, save=True):
    """主入口：读第一条攻略→构造 Lineup。返回 (Lineup, info) 或 (None, None)。"""
    texts, image = _read_detail(auto, logger)
    if texts is None:
        return None, None
    try:
        # 头像图片异步加载：文字("攻略详情")先渲染，头像可能还是占位色块。
        # 用识别结果本身当就绪判据，不完整就在当前详情页重截重试，不重新导航。
        # 识别必须在 try 内：OpenCV/SIFT 异常时 finally 仍会关闭攻略面板返回棋盘。
        front, back, details, c_cards = _match_avatars(image)
        for attempt in range(3):
            if len(front) >= 2 and len(front) + len(back) >= 4:
                break
            logger.debug(f"动态攻略：头像未加载完(第{attempt+1}次) front={front} back={back}，等待重截")
            time.sleep(0.8)
            auto.take_screenshot()
            image = auto.screenshot.copy()
            front, back, details, c_cards = _match_avatars(image)
        title = next((t for t, _ in texts if t.startswith("【") and "】" in t), "")
        title_targets = dict(re.findall(r"(\d+)\s*([\u4e00-\u9fa5]{2,6})", title))
        bonds = []
        for i, (t, b) in enumerate(texts):
            m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*/\s*(\d+)\s*", t)
            if not m:
                continue
            name = next((texts[j][0] for j in range(i - 1, max(-1, i - 4), -1)
                         if 1 <= len(texts[j][0]) <= 8 and texts[j][1][1][1] < b[0][1]), "")
            if name:
                target = next((int(n) for n, nm in title_targets.items() if nm == name or name in nm), 0)
                bonds.append({"name": name, "target": target, "thresholds": [int(x) for x in m.groups()]})
        operation = next((t for t, _ in texts if len(t) >= 30 and ("开局" in t or "升" in t or "阵容" in t)), "")

        # 识别不完整时宁可回退旧阵容，不能拿残缺阵容覆盖：
        # 漏识别的角色会被 off_roster_bench() 当成阵容外卡卖掉。
        # 详情页共有 4 前台 + 5 后台框，正常攻略至少识别出 2 前台、合计 4 个。
        if len(front) < 2 or len(front) + len(back) < 4:
            tops = {k: (v[0]["cn"], v[0]["score"]) for k, v in details.items()}
            logger.warning(f"动态攻略：头像配对不完整 front={front} back={back} top1={tops} 图尺寸={image.size}")
            _save_debug_image(image, "reread_match_fail.png")
            _back_to_battle(auto)
            return None, None
        op = _parse_operation(operation)
        late_c = front[0]
        transition = op["key_supports"][0] if op["key_supports"] else (front[1] if len(front) > 1 else front[0])
        fallback_core = transition if transition in front + back else late_c
        # 核心 = 头像左上角 C 标志的角色（输出C，可能多个）；没有 C 标志才退回文字推断。
        # 与局外 guide_to_lineup.py 同一套识别，避免"辅助被当核心"。
        detected = [n for n in dict.fromkeys(c_cards) if n in front + back]
        cores = tuple(detected or [fallback_core])
        core = cores[0]
        key_supports = tuple(dict.fromkeys([*op["key_supports"], late_c]))
        stars = tuple((n, 3) for n in dict.fromkeys([*cores, late_c]) if n)

        from tasks.weekly.currency_wars_strategy import Lineup
        lineup = Lineup(
            cores=cores, front=tuple(front), back=tuple(back), stars=stars,
            compatible_front=frozenset(front),
            # _zone_allowed 只看 card 的 front/back 标记和 guide_front，不看 lineup.front。
            # 攻略把只标后台的角色排前台时（如刻律德菈），若不填 guide_front 就永远上不了前台。
            guide_front=frozenset(front),
            combo=frozenset(front + back), combo_goal=0,
            key_supports=key_supports, level_from=op["level_from"],
            three_star_level=op["three_star_level"], settle_with=(), halos=(), emblems=(),
        )
        info = {"title": title, "bonds": bonds, "operation": operation,
                "front": front, "back": back, "core": core, "details": details}
        # 完整诊断（含每个头像 top3 匹配分）只在 DEBUG 输出：普通用户日志里太长看不懂。
        # 事后追溯"当时用的哪份攻略"用 auto_guide.json（下面照常写），不必刷在普通日志。
        top3 = {k: [(x["cn"], x["score"]) for x in v[:3]] for k, v in details.items()}
        logger.debug(f"动态攻略详情 title={title!r} bonds={bonds} operation={operation!r} "
                     f"front={front} back={back} core={core} top3={top3}")
        if save and not _IS_ANDROID:
            OUT_DIR.mkdir(parents=True, exist_ok=True)
            (OUT_DIR / "auto_guide.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.info(f"动态攻略（每局自动读取）：{title} 核心={cores} 前台={tuple(front)} 后台={tuple(back)}")
    except Exception as e:
        logger.warning(f"动态攻略读取失败：{type(e).__name__}: {e}")
        lineup = info = None
    finally:
        _back_to_battle(auto)
    return lineup, info
