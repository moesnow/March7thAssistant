"""不可知域造物调试台；有消耗的确认只发送一次，以实际结果记账。"""

import re
import time

from module.logger import log
from tasks.weekly import unknowable_ui as ui


def number(frame, area):
    values = []
    for label in frame.texts(area):
        if re.fullmatch(r"[×xX]?\d[\d,]*", label.text):
            values.append(int(re.sub(r"[×xX,]", "", label.text)))
    if len(values) == 1:
        return values[0]
    # 金额小字容易在全图漏检，只补读同一帧的金额区域，不重新截图或重发消费。
    from module.ocr import ocr
    # 金额旁的碎片图标、分隔线会干扰整块单行识别，先检测局部文字再识别数值。
    result = ocr.recognize_multi_lines(frame.crop(area))
    values = []
    for _, (text, confidence) in result or []:
        text = re.sub(r"\s", "", text)
        if confidence >= .5 and re.fullmatch(r"[×xX]?\d[\d,]*", text):
            values.append(int(re.sub(r"[×xX,]", "", text)))
    return values[0] if len(values) == 1 else None


class Workbench:
    def __init__(self, owner, *, budget):
        self.owner = owner
        self.budget = budget
        self.upgraded = 0
        self.synthesized = 0
        self.rewritten = 0
        self.reserve = 0

    def run(self, frame, *, rewrite_limit=20):
        owner = self.owner
        with owner._operation(360):
            frame = self._submenu(frame, "权杖改装", "bench_upgrade")
            frame = self.upgrade(frame)
            unfinished = any(not card.full for card in ui.upgrade_cards(frame))
            # 最后一个位面没有后续调试台，其余位面为未满级权杖保留改装资金。
            self.reserve = 500 if unfinished and (owner.stage is None or owner.stage.plane != 4) else 0
            frame = self._submenu(frame, "组件合成", "bench_synthesis")
            frame = self.synthesize(frame)
            if rewrite_limit > 0 and self.budget > self.reserve:
                frame = self._submenu(frame, "组件覆写", "bench_rewrite")
                frame = self.rewrite(frame, limit=rewrite_limit)
            return self.finish(frame)

    def finish(self, frame):
        with self.owner._operation(90):
            for _ in range(16):
                if frame.page == "field":
                    return frame
                if not frame.page.startswith("bench_"):
                    # 合成后短暂返回调试台，奖励可能随后才出现，退出时仍按结果页处理。
                    frame = self._settle(frame, "bench_menu")
                    continue
                self.owner._key("esc")
                self.owner._sleep(.3)
                frame = self.owner._observe()
            raise RuntimeError("调试台退出期间页面多次变化，已保留当前进度")

    def _close_receipt(self, frame, page):
        self.owner._key("esc")
        return self.owner._wait(lambda f: f.page == page, 10)

    def _paid(self, frame, text, cost, done):
        if cost is None or cost < 0 or cost > self.budget:
            raise RuntimeError("调试台费用未确认或超过本次碎片预算")
        with self.owner._operation(20):
            label = frame.find(text, area=(900, 930, 1900, 1060))
            if not label:
                raise RuntimeError(f"未找到调试台的{text}按钮")
            self.owner._click(frame, label.point)
            frame = self.owner._wait(done, 18)
            self.budget -= cost
            return frame

    def upgrade(self, frame):
        owner = self.owner
        if frame.page == "close":
            frame = self._close_receipt(frame, "bench_upgrade")
        blocked = set()
        for _ in range(6):
            frame = owner._wait(lambda f: f.page == "bench_upgrade" and bool(ui.upgrade_cards(f)), 8, frame=frame)
            candidates = [card for card in ui.upgrade_cards(frame) if not card.full and card.name not in blocked]
            if not candidates:
                return frame
            ranked = []
            for index, card in enumerate(candidates):
                frame = owner._action(frame, lambda f, card=card: card.point if f.page == "bench_upgrade" else None,
                                      lambda f, card=card: ui.upgrade_selection(f, card.point),
                                      "切换改装权杖后未确认详情", seconds=8, attempts=2)
                card = ui.upgrade_selection(frame, card.point)
                if frame.has("已满级", area=(1500, 930, 1900, 1050)):
                    blocked.add(card.name)
                    continue
                if not frame.light_button((1440, 955, 1880, 1015)):
                    owner._sleep(.25)
                    frame = owner._observe()
                    if not frame.light_button((1440, 955, 1880, 1015)):
                        blocked.add(card.name)
                        continue
                tendency, green = ui.green_tag_rank(frame, (1450, 340, 1900, 415), owner.tendency)
                ranked.append(ui.Choice(index, card.point, card.name, tendency=tendency, green=green))
            if not ranked:
                return frame
            choice = ui.choose_option(ranked, "scepter")
            frame = owner._action(frame, lambda f: choice.point if f.page == "bench_upgrade" else None,
                                  lambda f: ui.upgrade_selection(f, choice.point),
                                  "未确认待改装权杖", seconds=8)
            selected = ui.upgrade_selection(frame, choice.point)
            choice = ui.Choice(choice.index, choice.point, selected.name)
            frame = owner._text_action(frame, "改装预览", lambda f: f.page == "bench_preview",
                                       "未打开权杖改装预览", area=(1500, 930, 1900, 1050))
            cost = number(frame, (1500, 960, 1640, 1050))
            if cost is None:
                raise RuntimeError("无法识别本次权杖改装所需碎片")
            if cost > self.budget:
                blocked.add(choice.name)
                owner._key("esc")
                frame = owner._wait(lambda f: f.page == "bench_upgrade", 10)
                continue
            frame = self._paid(frame, "改装", cost, lambda f: f.page == "close"
                               and f.has("权杖改装", area=(700, 30, 1250, 180))
                               and f.has(choice.name, area=(700, 440, 1250, 530)))
            self.upgraded += 1
            log.info(f"权杖改装已完成：{choice.name}，消耗 {cost} 宇宙碎片")
            frame = self._close_receipt(frame, "bench_upgrade")
        return frame

    def synthesize(self, frame):
        owner = self.owner
        # 材料详情展开时标题会变暗，仍以材料槽、剩余次数和合成按钮核对页面。
        if frame.page != "bench_synthesis":
            raise RuntimeError("未确认当前为组件合成页面")
        frame = owner._wait(lambda f: f.page == "bench_synthesis" and ui.workbench_remaining(f) is not None,
                            8, frame=frame)
        remaining = ui.workbench_remaining(frame)
        if remaining is None:
            raise RuntimeError("无法读取调试台合成剩余次数")
        if remaining == 0:
            return frame
        cards = ui.inventory_cards(frame)
        for _ in range(4):
            if len(cards) >= 4:
                break
            owner._sleep(.3)
            frame = owner._observe()
            cards = ui.inventory_cards(frame)
        selected = [card for card in cards if card.selected]
        count = ui.synthesis_slots(frame)
        if len(selected) != count or any(card.protected for card in selected):
            raise RuntimeError("合成材料选中状态不明确，已保留当前选择")
        rarity = selected[0].rarity if selected else next((level for level in (1, 2)
                  if sum(card.rarity == level and not card.protected for card in cards) >= 4), None)
        if rarity not in (1, 2) or any(card.rarity != rarity for card in selected):
            log.info("没有四个可用的同星级组件，跳过本次合成")
            return frame
        candidates = [card for card in cards if card.rarity == rarity and not card.protected and not card.selected]
        if len(candidates) < 4-count:
            log.info("没有足够的未标红组件，跳过本次合成")
            return frame
        for card in candidates[:4-count]:
            owner._click(frame, card.point)
            count += 1
            frame = owner._wait(lambda f, count=count: ui.synthesis_slots(f) == count, 10)
        if ui.synthesis_slots(frame) != 4 or not frame.light_button((1090, 955, 1580, 1015)):
            raise RuntimeError("四个合成材料尚未确认或合成按钮不可用")
        frame = self._paid(frame, "合成", 0, lambda f: f.page in ("component", "close")
                           or ui.workbench_remaining(f) == 0
                           or f.has("组件合成", area=(700, 30, 1250, 180)))
        self.synthesized += 1
        log.info("调试台组件合成已完成，消耗四个同星级组件")
        return self._settle(frame, "bench_synthesis")

    def _settle(self, frame, page):
        owner = self.owner
        with owner._operation(70):
            skips = 0
            stable_since = None
            for _ in range(25):
                # 连续奖励结束后可能返回其他调试台子页，由调用方继续导航或退出。
                if frame.page in (page, "bench_menu", "bench_upgrade", "bench_synthesis", "bench_rewrite", "field"):
                    if stable_since is None:
                        stable_since = time.monotonic()
                    if time.monotonic()-stable_since >= 1.5:
                        return frame
                    owner._sleep(.3)
                    frame = owner._observe()
                    continue
                stable_since = None
                if frame.page in ("component", "scepter", "curio"):
                    frame = owner._select(frame)
                elif frame.page == "scepter_replace":
                    frame = owner._replace_scepter(frame)
                elif frame.page == "domain_tutorial":
                    frame = owner._close_domain_tutorial(frame)
                elif frame.page == "close" or skips < 6:
                    owner._key("esc")
                    skips += 1
                    owner._sleep(.2)
                    frame = owner._observe()
                else:
                    owner._sleep(.5)
                    frame = owner._observe()
            raise RuntimeError("调试台结果暂时无法关闭，已保留已确认的操作进度")

    def _submenu(self, frame, title, page):
        owner = self.owner
        results = ("component", "scepter", "curio", "scepter_replace", "close", "domain_tutorial")
        with owner._operation(90):
            for _ in range(10):
                if frame.page == page:
                    return frame
                if frame.page in results:
                    frame = self._settle(frame, page)
                elif frame.page == "unknown":
                    frame = owner._wait(lambda f: f.page != "unknown", 10, frame=frame)
                elif frame.page == "field":
                    frame = owner._open_workbench(frame)
                elif frame.page == "bench_menu":
                    frame = owner._text_action(frame, title, lambda f: f.page in (page, *results),
                                               f"未进入{title}", area=(1100, 180, 1850, 900))
                else:
                    owner._key("esc")
                    frame = owner._wait(lambda f: f.page in ("bench_menu", "field", *results), 10)
            raise RuntimeError(f"切换{title}期间页面多次变化，已保留当前进度")

    def rewrite(self, frame, *, limit=20):
        owner = self.owner
        for _ in range(max(0, min(20, limit))):
            frame = self._submenu(frame, "组件覆写", "bench_rewrite")
            frame = owner._wait(lambda f: f.page == "bench_rewrite" and (ui.workbench_remaining(f) is not None
                                or owner.actual_difficulty is not None and owner.actual_difficulty >= 3
                                and f.has("覆写", area=(1250, 930, 1580, 1055))), 8, frame=frame)
            remaining = ui.workbench_remaining(frame)
            if remaining == 0:
                return frame
            if remaining is None and (owner.actual_difficulty is None or owner.actual_difficulty < 3):
                raise RuntimeError("无法确认本次组件覆写剩余次数")
            cards = [card for card in ui.inventory_cards(frame) if not card.protected and card.rarity in (1, 2)]
            if not cards:
                return frame
            rarity = min(card.rarity for card in cards)
            picked = False
            for card in (card for card in cards if card.rarity == rarity):
                owner._click(frame, card.point)
                owner._sleep(.15)
                frame = owner._wait(lambda f, point=card.point: f.page == "bench_rewrite" and ui.rewrite_name(f)
                                    and any(item.point == point and item.highlighted for item in ui.inventory_cards(f)), 8)
                if ui.green_tag_rank(frame, (1130, 765, 1530, 835), owner.tendency) == (0, 0):
                    picked = True
                    break
            if not picked:
                log.info("未找到可覆写的低星级灰色词条组件，保留当前构筑继续挑战")
                return frame
            name = ui.rewrite_name(frame)
            if not frame.light_button((1090, 955, 1580, 1015)):
                log.info("覆写按钮当前不可用，继续挑战")
                return frame
            cost = number(frame, (1100, 950, 1220, 1040))
            if cost is None:
                raise RuntimeError("无法读取本次组件覆写费用")
            if cost > self.budget-self.reserve:
                log.info("当前可用于覆写的碎片不足，保留改装资金继续挑战")
                return frame
            def acknowledged(current):
                after = ui.rewrite_name(current)
                return (current.page in ("component", "close")
                        or remaining is not None and ui.workbench_remaining(current) == remaining-1
                        or current.page == "bench_rewrite" and after is not None and after != name)
            frame = self._paid(frame, "覆写", cost, acknowledged)
            self.rewritten += 1
            log.info(f"组件覆写已完成 {self.rewritten} 次，消耗 {cost} 宇宙碎片")
            frame = self._settle(frame, "bench_rewrite")
            owner._sleep(.2)
            frame = owner._observe()
        return frame
