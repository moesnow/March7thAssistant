"""逐光捡金编队：共用一次角色扫描，位置仅用于滚动，点击前重新匹配。"""
import time
from typing import NamedTuple

import cv2
import numpy as np

from module.logger import log
from tasks.base.list_drag import changed_ratio, drag_list


# 仅截取左侧头像和滚动条，不包含上方页签、下方排序按钮及右侧敌人。
LIST_CROP = (30 / 1920, 166 / 1080, 560 / 1920, 766 / 1080)
PAGE_STEP = 460  # 一行高约 158，保留至少一整行重叠
MAX_DRAGS = 12


class SelectionError(RuntimeError):
    """无法确认列表位置或入队结果，停止向本队发送操作。"""


class Scrollbar(NamedTuple):
    top: int
    bottom: int
    origin: int

    @property
    def offset(self):
        # 用滑块高度估算已卷走的内容高度，误差由新截图校正。
        return round(max(0, self.top - self.origin) * 766 / (self.bottom - self.top))


class Position(NamedTuple):
    offset: int | None
    x: int
    y: int


def scrollbar(frame):
    """1080p 编队列表的滑块位于 x=575..578，查找比两侧亮的连续竖条。"""
    strip = np.asarray(frame.crop((536, 0, 558, frame.height)).convert('L'), dtype=np.int16)
    sides = (strip[:, :4].mean(axis=1) + strip[:, -4:].mean(axis=1)) / 2
    contrast = strip[:, 8:14].max(axis=1) - sides
    bright = contrast > 45
    edges = np.flatnonzero(np.diff(np.r_[False, bright, False]))
    top, bottom = max(zip(edges[::2], edges[1::2]), key=lambda pair: pair[1] - pair[0], default=(0, 0))
    if bottom - top >= 32:
        # 星启轨道比常规低 12 像素。通过滑块上方的暗色轨道区分，避免把半行误判为到顶。
        stellar = top >= 24 and np.median(contrast[12:23]) < 8 and np.median(contrast[24:34]) > 8
        return Scrollbar(int(top), int(bottom), 24 if stellar else 12)
    return None


def _still(before, after):
    old, new = scrollbar(before), scrollbar(after)
    if old and new:
        return abs(old.top - new.top) <= 1 and abs(old.bottom - new.bottom) <= 1
    return old == new and changed_ratio(before, after) <= 0.015


def _joined(before, after, x, y):
    """同一头像上半部变暗（或暗色头像轻微变暗且底部新增高对比度队伍条），排除仅有悬停边框和列表移动。"""
    box = (x - 42, y - 32, x + 42, y + 54)
    old = np.asarray(before.crop(box).convert('L'), dtype=np.float32)
    new = np.asarray(after.crop(box).convert('L'), dtype=np.float32)
    upper_drop = float((old[:48] - new[:48]).mean())
    ncc = float(cv2.matchTemplate(new[:48], old[4:44, 4:-4], cv2.TM_CCOEFF_NORMED).max())
    if ncc < 0.7:
        return False
    band = new[58:84]
    old_band = old[58:84]
    # 浅色头像本身也很亮，与套上暗色遮罩后的预期亮度比较。
    if float((band > 175).mean()) <= 0.55 or float((band - old_band * 0.7).mean()) <= 30:
        return False
    if upper_drop >= 12:
        return True
    # 暗色头发/背景头像（如远坂凛）加遮罩后绝对亮度差偏小，结合底部新出现的高亮队伍条正向确认入队。
    return bool(
        upper_drop >= 3.0
        and ncc >= 0.85
        and float((old_band > 175).mean()) < 0.30
        and float((band - old_band).mean()) > 45.0
    )


class CharacterList:
    def __init__(self, auto):
        self.auto = auto
        self.positions = {}
        self.matched_templates = {}
        self.remaining = set()

    def begin(self, *teams):
        """清空编队后登记本关需要的所有人。同一任务跨关仅保留位置提示。"""
        self.remaining = {name for team in teams for name, _ in team}
        self.positions = {name: pos for name, pos in self.positions.items() if name in self.remaining}
        self.matched_templates = {
            name: tpl for name, tpl in self.matched_templates.items() if name in self.remaining
        }

    def _capture(self):
        return self.auto.take_screenshot(crop=LIST_CROP)[0]

    def _move(self, distance):
        # 正数浏览更下方的角色，松手前停顿，减少惯性引起的漏行。
        dy = min(abs(distance), PAGE_STEP)
        start, end = (430 / 1920, 840 / 1080), (430 / 1920, (840 - dy) / 1080)
        if distance < 0:
            start, end = end, start
        if not drag_list(self.auto, start, end, crop=LIST_CROP, duration=0.5, end_pause=0.25,
                         settle=0.2, poll_interval=0.12, is_stable=_still):
            raise SelectionError("角色列表拖动中断或未停稳")
        return self.auto.screenshot

    def _top(self):
        frame = self._capture()
        unchanged = 0
        for _ in range(MAX_DRAGS):
            bar = scrollbar(frame)
            if bar and bar.top <= bar.origin + 2:
                return frame
            previous, frame = frame, self._move(-PAGE_STEP)
            # 短列表可能没有滑块，连续两次向上滚动均无位移才认为到顶。
            unchanged = unchanged + 1 if _still(previous, frame) else 0
            if unchanged >= 2:
                if not scrollbar(frame):
                    return frame
                break
        raise SelectionError("未能将角色列表滚动到顶部")

    CHARACTER_SKIN_VARIANTS = {
        "Firefly": ("Firefly", "FireflySpringMissive"),
        "RuanMei": ("RuanMei", "RuanMeiPlumblossomLetter"),
        "March7th": ("March7th", "March7thNascentSpring"),
        "Castorice": ("Castorice", "CastoriceGossamerFlutter"),
        "Hyacine": ("Hyacine", "HyacineWarmCottonSkies"),
        "Sparxie": ("Sparxie", "SparxieCandyCoatedWaves"),
        "Evanescia": ("Evanescia", "EvanesciaLunarBlossoming"),
        "AeonAha": ("AeonAha", "AeonAhaStarLotto"),
    }

    @staticmethod
    def _path(name):
        return f"./assets/images/share/character/{name}.png"

    def _match(self, name, frame):
        # 本轮所有模板共用同一张列表截图。relative=True 保持与裁剪图同一坐标系。
        # 兼容已穿戴皮肤的角色头像变体（如风堇/遐蝶/流萤/阮梅等皮肤立绘）。
        variants = list(self.CHARACTER_SKIN_VARIANTS.get(name, (name,)))
        preferred = self.matched_templates.get(name)
        if preferred and preferred in variants:
            variants.remove(preferred)
            variants.insert(0, preferred)
        box = None
        matched_variant = name
        for variant in variants:
            is_skin = variant != name
            threshold = 0.68 if is_skin else 0.7
            try:
                box = self.auto.find_element(
                    self._path(variant), "image", threshold, take_screenshot=False, relative=True
                )
            except KeyError:
                if is_skin:
                    continue
                raise
            if box:
                matched_variant = variant
                break
        if not box:
            return None
        self.matched_templates[name] = matched_variant
        (left, top), (right, bottom) = box
        x, y = (left + right) // 2, (top + bottom) // 2
        if y < 46 or y + 54 > frame.height:
            return None
        bar = scrollbar(frame)
        return Position(bar.offset if bar else None, x, y)

    def _scan(self, names, step=PAGE_STEP):
        pending = set(names)
        frame = self._top()
        unchanged = 0
        for page in range(MAX_DRAGS + 1):
            for name in sorted(pending):
                pos = self._match(name, frame)
                if pos:
                    self.positions[name] = pos
                    pending.remove(name)
            if not pending:
                return
            bar = scrollbar(frame)
            if page == MAX_DRAGS or unchanged >= 2 or (bar and bar.bottom >= frame.height - 3):
                break
            previous, frame = frame, self._move(step)
            unchanged = unchanged + 1 if _still(previous, frame) else 0
        # 发生惯性跳行或一帧漏识别时，只补扫遗漏的人。
        if step == PAGE_STEP:
            self._scan(pending, step=320)
            return
        raise SelectionError(f"角色列表未找到：{'、'.join(sorted(pending))}")

    def _locate(self, name) -> bool:
        hint = self.positions[name]
        frame = self._capture()
        for _ in range(MAX_DRAGS):
            pos = self._match(name, frame)
            if pos:
                self.positions[name] = pos
                return True
            bar = scrollbar(frame)
            if not bar or hint.offset is None:
                break
            distance = hint.offset + hint.y - bar.offset - frame.height // 2
            if abs(distance) < 60:
                break
            previous, frame = frame, self._move(distance)
            if _still(previous, frame):
                break
        return False

    def _select_one(self, name):
        for _ in range(2):
            if not self._locate(name):
                # 位置失效时只补找当前头像，找到就停。无滚动条时也能就地选中。
                self._scan({name})
                if not self._locate(name):
                    break

            # click_element 会重新截图。用它缓存的点击前画面匹配坐标，避免列表移动后在旧位置确认。
            template_name = self.matched_templates.get(name, name)
            threshold = 0.68 if template_name != name else 0.7
            self.auto.click_element(self._path(template_name), "image", threshold, crop=LIST_CROP)
            before = self.auto.screenshot
            pos = self._match(name, before)
            if not pos:
                if self.auto.last_click_status == "not_found":
                    continue  # 未发出点击，可以重新定位。
                break
            self.positions[name] = pos
            # 后台输入可能在按下后才报告中断，先看实际入队状态，防止重点击取消选择。
            for _ in range(6):
                time.sleep(0.2)
                after = self._capture()
                if _joined(before, after, pos.x, pos.y):
                    return
            # 没看到入队标记时，仅在原头像仍完整、原位且未变化时允许再点一次。
            current = self._match(name, after)
            box = (pos.x - 40, pos.y - 35, pos.x + 40, pos.y + 48)
            if current != pos or changed_ratio(before.crop(box), after.crop(box)) > 0.04:
                break
        raise SelectionError(f"未能确认 {name} 入队，停止本次选人")

    def select(self, team):
        names = [name for name, _ in team]
        self.remaining.update(names)
        try:
            missing = self.remaining.difference(self.positions)
            if missing:
                self._scan(missing)
            for name in names:
                self._select_one(name)
                self.remaining.discard(name)
        except SelectionError as error:
            log.error(str(error))
            self.positions.clear()
            self.matched_templates.clear()
            return False
        return True
