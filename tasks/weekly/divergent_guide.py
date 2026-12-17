"""差分宇宙新开局的局内攻略和编队选择。"""

import re
import time
import unicodedata

import cv2
import numpy as np

from module.logger import log


TITLE = (96 / 1920, 63 / 1080, 142 / 1920, 34 / 1080)
TEAM_TITLE = (450 / 1920, 222 / 1080, 138 / 1920, 46 / 1080)
GUIDE_ROWS = (227, 416, 605, 793)  # 四条完整攻略的收藏数中心，不含底部露出的第五条


def parse_favorites(text: str) -> int | None:
    """支持整数、千分位和缩写；不把没有单位的小数猜成收藏数。"""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).upper()
    match = re.fullmatch(r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?([KM万千]?)", text)
    if not match:
        return None
    number, fraction, suffix = match.groups()
    if fraction and not suffix:
        return None
    scale = {"K": 1000, "千": 1000, "M": 1000000, "万": 10000, "": 1}[suffix]
    return round(float(number.replace(",", "") + "." + (fraction or "0")) * scale)


def read_favorites(screenshot):
    """同一帧内只读爱心右侧的数字，保留小数点和单位。"""
    from module.ocr import ocr

    frame = np.asarray(screenshot)
    if frame.shape[:2] != (1080, 1920):
        frame = cv2.resize(frame, (1920, 1080))
    counts = []
    for y in GUIDE_ROWS:
        pixels = np.ascontiguousarray(frame[y - 16:y + 16, 1737:1830, :3])
        lines = ocr.recognize_multi_lines(pixels, recognition_only=True)
        counts.append(parse_favorites(lines[0][1][0]) if lines else None)
    return counts


def _select_guide(auto, use_team):
    if not auto.find_element("攻略推荐", "text", crop=TITLE, max_retries=10, retry_delay=0.5, include=True):
        log.warning("未识别到攻略推荐页，跳过自动应用")
        return
    for _ in range(3):
        time.sleep(0.6)
        auto.take_screenshot()
        counts = read_favorites(auto.screenshot)
        if None not in counts:
            break
    else:
        log.warning(f"前四条攻略的收藏数未能全部识别，跳过自动应用：{counts}")
        return

    index = counts.index(max(counts))
    log.info(f"攻略收藏数 {counts}，选择第 {index + 1} 条")
    # “快速应用”中心位于本条收藏数下方 83 像素。
    apply_crop = (1590 / 1920, (GUIDE_ROWS[index] + 63) / 1080, 115 / 1920, 40 / 1080)
    if not auto.click_element("快速应用", "text", crop=apply_crop, max_retries=3, retry_delay=0.5, include=True):
        log.warning("未能点击对应攻略的“快速应用”，跳过更换编队")
        return
    if not auto.find_element("更换编队", "text", crop=TEAM_TITLE, max_retries=10, retry_delay=0.5, include=True):
        log.warning("未识别到更换编队弹窗，跳过编队选择")
        return

    # 两个按钮分别限定在当前编队和第一支推荐编队所在行，识别失败时不改点另一行。
    if use_team:
        label, row = "使用此队", (1220 / 1920, 461 / 1080, 160 / 1920, 40 / 1080)
    else:
        label, row = "不更换编队", (1190 / 1920, 327 / 1080, 200 / 1920, 46 / 1080)
    if auto.click_element(label, "text", crop=row, max_retries=4, retry_delay=0.5, include=True):
        log.info(f"已点击“{label}”，等待退出编队选择")
        time.sleep(1)
    else:
        log.warning(f"未能点击“{label}”，尝试返回选择方程界面")


def apply_guide(auto, *, use_team: bool):
    """仅在已知攻略页面按 Esc。找不到入口时也要确认仍在方程页才继续选卡。"""
    if (auto.find_element("局内攻略", "text", crop=(85 / 1920, 125 / 1080, 105 / 1920, 46 / 1080),
                          max_retries=3, retry_delay=0.5, include=True)
            and auto.click_element((55 / 1920, 138 / 1080, 20 / 1920, 20 / 1080), "crop")):
        _select_guide(auto, use_team)
    else:
        log.warning("未能打开局内攻略，保留当前编队")

    for _ in range(8):
        if auto.find_element("选择方程", "text", crop=TITLE, include=True):
            return
        if (auto.find_element("更换编队", "text", crop=TEAM_TITLE, include=True)
                or auto.find_element("攻略推荐", "text", crop=TITLE, include=True)):
            auto.press_key("esc")
            time.sleep(1)
        else:
            time.sleep(0.5)
    raise RuntimeError("未能返回选择方程界面，停止本次差分宇宙，避免误点")
