from module.config import cfg
from module.screen import screen
from module.automation import auto
from module.logger import log
from module.notification.notification import NotificationLevel
from tasks.base.base import Base
from tasks.base.list_drag import drag_list
from tasks.base.task_steps import FATAL_GAME_ERRORS
from tasks.power.policy import normalize
from utils.screenshot_util import save_error_screenshot
import re
import time


class Synthesis:

    @staticmethod
    def material():
        if cfg.daily_material_enable:
            try:
                log.hr("准备合成材料", 2)
                screen.change_to('material')
                # 筛选规则
                time.sleep(2)
                if auto.click_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=10):
                    # 等待筛选界面弹出
                    time.sleep(2)
                    if auto.click_element("通用培养材料", "text", max_retries=10, crop=(478.0 / 1920, 350.0 / 1080, 981.0 / 1920, 399.0 / 1080)):
                        time.sleep(2)
                        if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                            time.sleep(2)
                            # 多次重试避免选中没反应
                            for _ in range(4):
                                auto.click_element("./assets/images/share/synthesis/nuclear.png", "image", 0.85, max_retries=10)
                                time.sleep(2)
                                if auto.find_element("./assets/images/share/synthesis/nuclear_selected.png", "image", 0.85, max_retries=10):
                                    if not Synthesis._verify_training_recipe():
                                        return False
                                    if auto.click_element("./assets/images/zh_CN/synthesis/synthesis_button.png", "image", 0.9, max_retries=10):
                                        time.sleep(2)
                                        if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                                            time.sleep(2)
                                            if auto.click_element("./assets/images/zh_CN/base/click_close.png", "image", 0.8, max_retries=10):
                                                time.sleep(2)
                                                log.info("合成材料完成")
                                                return True
                                    break
                log.error("合成材料失败")
            except Exception as e:
                log.error(f"合成材料失败: {e}")
        return False

    @staticmethod
    def _verify_training_recipe():
        auto.take_screenshot(crop=(0.51, 0.63, 0.41, 0.23))
        auto.perform_ocr()
        text = "\n".join(normalize(value) for _, (value, _) in auto.ocr_result)
        amount = re.search(r"^合成数量:?\s*(\d+)$", text, re.MULTILINE)
        materials = re.search(r"^(\d+)/3$", text, re.MULTILINE)
        if not amount or int(amount[1]) != 1 or not materials:
            log.error("未确认合成数量为 1 且只消耗 3 个熄灭原核")
            return False
        if int(materials[1]) < 3:
            log.info("熄灭原核库存不足，跳过实训合成")
            return False
        return True

    @staticmethod
    def self_molding_resin():
        try:
            log.hr("准备合成自塑尘脂", 2)
            screen.change_to("material")
            time.sleep(2)
            if auto.click_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=10):
                time.sleep(2)
                if auto.click_element("遗器培养材料", "text", max_retries=10, crop=(478.0 / 1920, 350.0 / 1080, 981.0 / 1920, 399.0 / 1080)):
                    time.sleep(2)
                    if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                        time.sleep(2)
                        resin_crop = (75 / 1920, 103 / 1080, 421 / 1920, 331 / 1080)
                        if auto.click_element("./assets/images/share/synthesis/resin.png", "image", 0.9, crop=resin_crop) or auto.click_element("./assets/images/share/synthesis/resin2.png", "image", 0.9, crop=resin_crop):
                            time.sleep(1)
                            if auto.find_element("自塑尘脂", "text", crop=(1088 / 1920, 125 / 1080, 193 / 1920, 61 / 1080)):
                                time.sleep(1)
                                if auto.find_element("已达上限", "text", crop=(1087 / 1920, 848 / 1080, 200 / 1920, 44 / 1080)):
                                    log.info("自塑尘脂已达上限，无需合成")
                                    cfg.save_timestamp("asset_self_molding_resin_timestamp")
                                    return True
                                if auto.find_element("合成所需材料不足", "text",
                                                     crop=(0.45, 0.72, 0.40, 0.16), include=True):
                                    log.warning("自塑尘脂合成材料不足，保留本月任务，下次运行重试")
                                    return None
                                if auto.click_element("./assets/images/share/synthesis/plus.png", "image", 0.9, crop=(1520 / 1920, 832 / 1080, 86 / 1920, 69 / 1080)):
                                    time.sleep(2)
                                if auto.click_element("./assets/images/zh_CN/synthesis/synthesis_button.png", "image", 0.9, max_retries=10):
                                    time.sleep(2)
                                    if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                                        time.sleep(2)
                                        if coordinates := auto.find_element("./assets/images/zh_CN/base/click_close.png", "image", 0.8, max_retries=10):
                                            Base.send_notification_with_screenshot("自塑尘脂合成完成", NotificationLevel.ALL)
                                            time.sleep(1)
                                            auto.click_element_with_pos(coordinates)
                                            time.sleep(2)
                                            cfg.save_timestamp("asset_self_molding_resin_timestamp")
                                            log.info("自塑尘脂合成完成")
                                            return True
            log.error("自塑尘脂合成失败")
        except Exception as e:
            log.error(f"自塑尘脂合成失败: {e}")
        return False

    @staticmethod
    def consumables():
        try:
            log.hr("准备合成消耗品", 2)
            screen.change_to('consumables')
            # 筛选规则
            if auto.click_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=10):
                # 等待筛选界面弹出
                time.sleep(2)
                if auto.click_element("防御类消耗品", "text", max_retries=10, crop=(472.0 / 1920, 347.0 / 1080, 970.0 / 1920, 268.0 / 1080)):
                    if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                        time.sleep(2)
                        # 多次重试避免选中没反应
                        for _ in range(4):
                            auto.click_element("./assets/images/share/synthesis/defensive_medicine.png", "image", 0.8, max_retries=10)
                            if auto.find_element("./assets/images/share/synthesis/defensive_medicine_selected.png", "image", 0.8, max_retries=10):
                                if auto.click_element("./assets/images/zh_CN/synthesis/synthesis_button.png", "image", 0.9, max_retries=10):
                                    if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                                        if auto.click_element("./assets/images/zh_CN/base/click_close.png", "image", 0.8, max_retries=10):
                                            log.info("合成消耗品完成")
                                            return True
                                break
            log.error("合成消耗品失败")
        except Exception as e:
            log.error(f"合成消耗品失败: {e}")
        return False

    @staticmethod
    def use_consumables(recursion=True):
        try:
            log.hr("准备使用消耗品", 2)
            screen.change_to('bag_consumables')
            # 筛选规则
            if auto.click_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=10):
                # 等待筛选界面弹出
                time.sleep(2)
                if auto.click_element("防御类消耗品", "text", max_retries=10, crop=(472.0 / 1920, 347.0 / 1080, 970.0 / 1920, 268.0 / 1080)):
                    if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                        time.sleep(2)
                        # 多次重试避免选中没反应
                        for _ in range(4):
                            if auto.click_element("./assets/images/share/synthesis/defensive_medicine.png", "image", 0.8, max_retries=10):
                                if auto.find_element("./assets/images/share/bag/defensive_medicine_selected.png", "image", 0.8, max_retries=10):
                                    if auto.click_element("./assets/images/zh_CN/base/use.png", "image", 0.9, max_retries=10):
                                        if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=10):
                                            auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, max_retries=2)
                                            if auto.find_element("./assets/images/screen/bag/bag_consumables.png", "image", 0.9, max_retries=10):
                                                log.info("使用消耗品完成")
                                                return True
                                    break
                                continue
                            elif recursion:
                                log.info("没有可用的消耗品，尝试合成")
                                if Synthesis.consumables():
                                    return Synthesis.use_consumables(False)
                                else:
                                    break
                            else:
                                break
            log.error("使用消耗品失败")
        except Exception as e:
            log.error(f"使用消耗品失败: {e}")
        return False

    LC3_MAX_SCAN_ROUNDS = 40
    LC3_MAX_NO_PROGRESS_ROUNDS = 5
    LC3_GRID_CROP = (110 / 1920, 120 / 1080, 1160 / 1920, 800 / 1080)
    LC3_DETAIL_TITLE_CROP = (1395 / 1920, 130 / 1080, 445 / 1920, 50 / 1080)
    LC3_MATERIAL_SLOTS_CROP = (1490 / 1920, 785 / 1080, 385 / 1920, 115 / 1080)

    @staticmethod
    def _click_lc3_control(image_path, text_fallback, threshold=0.9, crop=(0, 0, 1, 1)):
        if auto.click_element(image_path, "image", threshold, crop=crop):
            return True
        if text_fallback:
            return bool(auto.click_element(text_fallback, "text", crop=crop, include=True))
        return False

    @staticmethod
    def _pos_already_tried(tgt, tried_positions, tolerance=25):
        ((left, top), (right, bottom)) = tgt
        cx, cy = (left + right) / 2, (top + bottom) / 2
        return any(abs(cx - tx) <= tolerance and abs(cy - ty) <= tolerance for tx, ty in tried_positions)

    @staticmethod
    def _record_tried_pos(tgt, tried_positions):
        ((left, top), (right, bottom)) = tgt
        tried_positions.append(((left + right) / 2, (top + bottom) / 2))

    @staticmethod
    def _take_crop_frame(crop):
        try:
            shot = auto.take_screenshot(crop=crop)
        except FATAL_GAME_ERRORS:
            raise
        except Exception:
            return None
        if isinstance(shot, tuple) and shot and hasattr(shot[0], "convert"):
            frame = shot[0]
            return frame.copy() if hasattr(frame, "copy") else frame
        return None

    @staticmethod
    def _capture_lc3_grid():
        return Synthesis._take_crop_frame(Synthesis.LC3_GRID_CROP)

    @staticmethod
    def _grid_moved(before, after, threshold=0.015):
        if before is None or after is None:
            return None
        from tasks.base.list_drag import changed_ratio
        return changed_ratio(before, after) >= threshold

    @staticmethod
    def _clamp_crop(crop):
        if not isinstance(crop, tuple) or len(crop) != 4:
            return crop
        x, y, w, h = crop
        if not all(isinstance(v, (int, float)) for v in (x, y, w, h)):
            return crop
        x1 = max(0.0, min(1.0, float(x)))
        y1 = max(0.0, min(1.0, float(y)))
        x2 = max(0.0, min(1.0, float(x + w)))
        y2 = max(0.0, min(1.0, float(y + h)))
        if x2 <= x1 or y2 <= y1:
            return None
        return (x1, y1, x2 - x1, y2 - y1)

    @staticmethod
    def _cell_is_selected(tgt):
        """核对候选格上下边框是否出现高亮白框，确认点击实际落在该光锥上。"""
        ((left, top), (_, bottom)) = tgt
        strips = [
            Synthesis._clamp_crop(auto.calculate_crop_with_pos((left - 15, bottom + 70), (125, 35))),
            Synthesis._clamp_crop(auto.calculate_crop_with_pos((left - 15, top - 55), (125, 40))),
        ]
        import numpy as np
        for strip_crop in strips:
            if strip_crop is None:
                continue
            frame = Synthesis._take_crop_frame(strip_crop)
            if frame is None:
                continue
            rgb = np.asarray(frame.convert("RGB"))
            if rgb.size == 0:
                continue
            white = (rgb[:, :, 0] >= 230) & (rgb[:, :, 1] >= 230) & (rgb[:, :, 2] >= 230)
            if float(white.mean(axis=1).max()) >= 0.50:
                return True
        return False

    @staticmethod
    def _detail_title_is_three_star():
        """核对右侧详情面板光锥名称为 3 星蓝色（排除 4 星紫、5 星金及空标题）。"""
        frame = Synthesis._take_crop_frame(Synthesis.LC3_DETAIL_TITLE_CROP)
        if frame is None:
            return False
        import numpy as np
        rgb = np.asarray(frame.convert("RGB"), dtype=np.int16)
        if rgb.size == 0:
            return False
        fg = rgb.max(axis=2) >= 120
        fg_count = int(fg.sum())
        if fg_count < 20:
            return False
        blue = fg & ((rgb[:, :, 2] - rgb[:, :, 0]) >= 25) & ((rgb[:, :, 1] - rgb[:, :, 0]) >= 10) & (rgb[:, :, 2] >= 140)
        return (int(blue.sum()) / fg_count) >= 0.50

    @staticmethod
    def _classify_selected_rarity(tgt):
        """在点击候选光锥后，于新一帧区分 3★('three')、4/5★('higher') 与无法确认('unknown')。"""
        time.sleep(0.3)
        ((left, top), (right, bottom)) = tgt
        crop_box = auto.calculate_crop_with_pos((left, bottom + 30), (80, 60))

        image_detail_three = auto.find_element(
            "./assets/images/share/lc/three_rarity.png",
            "image",
            threshold=0.85,
            crop=crop_box,
        )
        image_detail_four = auto.find_element(
            "./assets/images/share/lc/four_rarity.png",
            "image",
            threshold=0.85,
            crop=crop_box,
        )
        image_detail_five = auto.find_element(
            "./assets/images/share/lc/five_rarity.png",
            "image",
            threshold=0.86,
            crop=crop_box,
        )
        log.info(
            f"光锥详情检测结果: 3星:{image_detail_three}, 4星:{image_detail_four}, 5星:{image_detail_five}"
        )
        if image_detail_four or image_detail_five:
            return "higher"
        if not image_detail_three:
            return "unknown"

        if not Synthesis._cell_is_selected(tgt):
            log.warning("候选光锥格未检测到白色选中框，可能点击未生效，跳过该候选")
            return "unknown"

        if not Synthesis._detail_title_is_three_star():
            log.warning("右侧详情区标题颜色未确认为 3星蓝色，跳过该候选")
            return "unknown"
        return "three"

    @staticmethod
    def _confirm_selected_is_three_star(tgt):
        """在点击候选光锥后，于新一帧正向核对候选格星级、选中白框与右侧详情区 3 星蓝色标题。"""
        return Synthesis._classify_selected_rarity(tgt) == "three"

    @staticmethod
    def _confirm_sort_ascending(sort_icon_pos):
        """正向核对排序按钮已切换为升序图标（而非仅因漏识别降序图标就默认升序）。"""
        if auto.find_element("./assets/images/share/synthesis/descend.png", "image", 0.9):
            return False
        if not (isinstance(sort_icon_pos, tuple) and len(sort_icon_pos) == 2):
            return False
        ((left, top), (right, bottom)) = sort_icon_pos
        width = max(1, int(round(right - left)))
        height = max(1, int(round(bottom - top)))
        pad = max(12, int(round(max(width, height) * 0.35)))
        icon_crop = Synthesis._clamp_crop(
            auto.calculate_crop_with_pos((left - pad, top - pad), (width + 2 * pad, height + 2 * pad))
        )
        if not isinstance(icon_crop, tuple) or len(icon_crop) != 4:
            return False
        frame = Synthesis._take_crop_frame(icon_crop)
        if frame is None:
            return False

        from pathlib import Path
        import cv2
        import numpy as np
        from PIL import Image

        tpl_path = Path("./assets/images/share/synthesis/descend.png")
        if not tpl_path.is_file():
            tpl_path = Path(__file__).resolve().parents[2] / "assets" / "images" / "share" / "synthesis" / "descend.png"
        if not tpl_path.is_file():
            return False
        try:
            with Image.open(tpl_path) as tpl_img:
                desc_tpl = np.asarray(tpl_img.convert("L"), dtype=np.uint8)
        except OSError:
            return False

        patch_gray = np.asarray(frame.convert("L"), dtype=np.uint8)
        th, tw = desc_tpl.shape[:2]
        if patch_gray.shape[0] < th or patch_gray.shape[1] < tw:
            return False

        asc_tpl = cv2.rotate(desc_tpl, cv2.ROTATE_180)
        asc_score = float(cv2.matchTemplate(patch_gray, asc_tpl, cv2.TM_CCOEFF_NORMED).max())
        desc_score = float(cv2.matchTemplate(patch_gray, desc_tpl, cv2.TM_CCOEFF_NORMED).max())
        return (
            np.isfinite(asc_score)
            and np.isfinite(desc_score)
            and asc_score >= 0.85
            and asc_score >= desc_score + 0.15
        )

    @staticmethod
    def lc3star_superimpose():
        entered_bag = False
        fatal = False
        try:
            log.hr("准备3星光锥自动叠加", 2)
            screen.change_to("bag_lc")
            entered_bag = True
            log.info("点击排序按钮")
            if auto.click_element(
                "./assets/images/share/synthesis/filter.png",
                "image",
                0.9,
                offset=(150, 0),
            ):
                time.sleep(1)
                log.info("按稀有度排序")
                if Synthesis._click_lc3_control(
                    "./assets/images/zh_CN/lc/rarity.png", "稀有度", 0.9
                ):
                    log.info("升序排序光锥")
                    rarity_asc_confirmed = False
                    descending = auto.find_element(
                        "./assets/images/share/synthesis/descend.png",
                        "image",
                        0.9,
                    )
                    if descending:
                        if not auto.click_element_with_pos(descending):
                            raise RuntimeError("无法切换光锥排序顺序")
                        time.sleep(0.5)
                        rarity_asc_confirmed = Synthesis._confirm_sort_ascending(descending)
                    log.hr("开始叠加3星光锥")
                    not_find_times = 0
                    no_progress_rounds = 0
                    scan_rounds = 0
                    stagnant_drags = 0
                    tried_on_screen = []
                    while not_find_times < 5 and scan_rounds < Synthesis.LC3_MAX_SCAN_ROUNDS:
                        scan_rounds += 1
                        target_id = ["four", "three", "two", "one"]
                        find_target = False
                        progressed = False
                        seen_higher_rarity = False
                        for tid in target_id:
                            targets = auto.find_element(
                                f"./assets/images/share/lc/{tid}.png",
                                "image_with_multiple_targets",
                                0.82,
                                crop=Synthesis.LC3_GRID_CROP,
                            )
                            for tgt in targets:
                                if Synthesis._pos_already_tried(tgt, tried_on_screen):
                                    continue
                                log.info(f"检测到光锥位置: {tgt}")
                                if not auto.click_element_with_pos(tgt):
                                    raise RuntimeError("无法选中检测到的光锥")
                                rarity = Synthesis._classify_selected_rarity(tgt)
                                if rarity != "three":
                                    if rarity == "higher":
                                        seen_higher_rarity = True
                                    log.info("跳过非3星光锥")
                                    Synthesis._record_tried_pos(tgt, tried_on_screen)
                                    continue

                                find_target = True
                                log.info(f"找到3星光锥位置: {tgt}")
                                outcome = Synthesis._superimpose_selected_light_cone()
                                if outcome == "superimposed":
                                    log.info("3星光锥叠加完成，继续查找")
                                    progressed = True
                                    no_progress_rounds = 0
                                    stagnant_drags = 0
                                    tried_on_screen.clear()
                                    break
                                if outcome == "unknown":
                                    raise RuntimeError("三星光锥叠影结果未确认，停止继续操作")
                                log.info("本光锥未出现叠加结果，继续查找同屏其他光锥")
                                Synthesis._record_tried_pos(tgt, tried_on_screen)
                            if progressed:
                                break

                        if progressed:
                            not_find_times = 0
                            continue

                        # 仅在已正向确认稀有度升序时，遇到 4/5 星区域且本屏无更多可叠加 3 星光锥才提前结束
                        if seen_higher_rarity and rarity_asc_confirmed:
                            log.info("已确认稀有度升序并进入 4/5 星光锥区域且无更多可叠加的 3 星光锥，结束扫描")
                            return True

                        before_drag = Synthesis._capture_lc3_grid()
                        if find_target:
                            no_progress_rounds += 1
                            if not drag_list(auto, (1280 / 1920, 810 / 1080), (1280 / 1920, 650 / 1080),
                                             crop=(140 / 1920, 150 / 1080, 1110 / 1920, 760 / 1080), duration=1.0):
                                return False
                            after_drag = Synthesis._capture_lc3_grid()
                            moved = Synthesis._grid_moved(before_drag, after_drag)
                            if moved is False:
                                stagnant_drags += 1
                                if stagnant_drags >= 2:
                                    log.info("列表已到底部且无更多可叠加的3星光锥，结束扫描")
                                    return True
                            else:
                                tried_on_screen.clear()
                                stagnant_drags = 0
                            if no_progress_rounds >= Synthesis.LC3_MAX_NO_PROGRESS_ROUNDS:
                                log.info("连续多次未发现可叠加的3星光锥，结束扫描")
                                return True
                            not_find_times = 0
                        else:
                            if not drag_list(auto, (1280 / 1920, 810 / 1080), (1280 / 1920, 410 / 1080),
                                             crop=(140 / 1920, 150 / 1080, 1110 / 1920, 760 / 1080), duration=1.0):
                                return False
                            after_drag = Synthesis._capture_lc3_grid()
                            moved = Synthesis._grid_moved(before_drag, after_drag)
                            if moved is False:
                                stagnant_drags += 1
                                if stagnant_drags >= 2:
                                    log.info("列表已到底部且无更多可叠加的3星光锥，结束扫描")
                                    return True
                            else:
                                tried_on_screen.clear()
                                stagnant_drags = 0
                            not_find_times += 1

                    return True
        except FATAL_GAME_ERRORS:
            fatal = True
            raise
        except Exception as e:
            log.error(f"3星光锥自动叠加失败: {e}")
            try:
                save_error_screenshot(log)
            except Exception:
                pass
        finally:
            if entered_bag and not fatal:
                try:
                    screen.change_to("main")
                except FATAL_GAME_ERRORS:
                    raise
                except Exception as cleanup_error:
                    log.debug(f"3星光锥叠加后返回主界面失败: {cleanup_error}")
        return False

    @staticmethod
    def _superimpose_selected_light_cone():
        if not Synthesis._click_lc3_control("./assets/images/zh_CN/lc/detail.png", "详情", 0.9):
            raise RuntimeError("无法打开三星光锥详情")
        time.sleep(3)
        if not Synthesis._click_lc3_control("./assets/images/share/lc/superimpose.png", "叠影", 0.9):
            raise RuntimeError("无法打开三星光锥叠影页")
        time.sleep(2)

        outcome = "no_material"
        auto_place = auto.find_element("./assets/images/zh_CN/lc/auto_superimpose.png", "image", 0.9)
        if not auto_place:
            auto_place = auto.find_element("自动置入", "text", include=True)
        if auto_place:
            slots_before = Synthesis._take_crop_frame(Synthesis.LC3_MATERIAL_SLOTS_CROP)
            if not auto.click_element_with_pos(auto_place):
                raise RuntimeError("无法点击自动置入")
            time.sleep(2)
            slots_after = Synthesis._take_crop_frame(Synthesis.LC3_MATERIAL_SLOTS_CROP)
            if Synthesis._grid_moved(slots_before, slots_after, threshold=0.04) is True:
                apply = auto.find_element("./assets/images/zh_CN/lc/superimpose.png", "image", 0.9)
                if not apply:
                    apply = auto.find_element("叠影", "text", crop=(1450 / 1920, 880 / 1080, 420 / 1920, 140 / 1080), include=True)
                if apply:
                    if not auto.click_element_with_pos(apply):
                        raise RuntimeError("无法点击叠影")
                    time.sleep(2)
                    receipt = auto.find_element("./assets/images/zh_CN/lc/close.png", "image", 0.9, max_retries=5)
                    if not receipt:
                        receipt = auto.find_element("点击空白处关闭", "text", max_retries=3, include=True)
                    if receipt:
                        if not auto.click_element_with_pos(receipt):
                            raise RuntimeError("三星光锥叠加完成后无法关闭结果")
                        outcome = "superimposed"
                    else:
                        outcome = "unknown"

        time.sleep(2)
        if auto.press_key("esc") is False:
            time.sleep(1)
            if not auto.find_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=3):
                # 仅在仍停留于叠影/详情页时才重试一次 ESC，避免过渡期误把已返回的光锥背包退到手机菜单
                if not auto.find_element("./assets/images/share/lc/superimpose.png", "image", 0.9) and not auto.find_element("叠影", "text", include=True):
                    raise RuntimeError("无法返回光锥列表")
                if auto.press_key("esc") is False:
                    time.sleep(1)
                else:
                    time.sleep(2)
                if not auto.find_element("./assets/images/share/synthesis/filter.png", "image", 0.9, max_retries=3):
                    raise RuntimeError("无法返回光锥列表")
        else:
            time.sleep(2)
        return outcome

    # @staticmethod
    # def asset_special_pass_exchange():
    #     try:
    #         log.hr("准备自动兑换专票", 2)
    #     except Exception as e:
    #         log.error(f"专票自动兑换失败: {e}")
    #     return False
