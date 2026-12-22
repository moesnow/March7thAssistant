from app.common.notice import NoticeEvent, NoticeLevel
from utils import paths
from module.ocr import ocr
from module.workflow import build_crop_expression, generate_capture_path, to_workflow_relative_path
from module.localization import tr, tn
from PySide6.QtWidgets import QMainWindow, QLabel, QHBoxLayout, QWidget, QScrollArea, QApplication, QStyle, QFileDialog
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QPixmap, QPainter, QPen, QImage, QColor
from PIL import Image
import cv2
import numpy as np
from utils import clipboard
import os
import sys
import atexit
import re

from qfluentwidgets import LineEdit, MessageBox, MessageBoxBase, PushButton, SubtitleLabel


def _copy_text(text: str) -> bool:
    try:
        clipboard.copy(text)
        return True
    except (clipboard.ClipboardError, OSError):
        return False


def _show_msg(parent, title: str, content: str, *, level: NoticeLevel):
    """保留可选中的结果，自动复制失败后仍能手动复制。"""
    from app.components.mascot_dialog import add_notice_icon
    w = MessageBox(title, content, parent)
    add_notice_icon(w, level)
    w.setContentCopyable(True)
    w.hideCancelButton()
    w.yesButton.setText(tr("确定"))
    w.exec()


class _InputDialog(MessageBoxBase):
    """带输入框的 Fluent 风格对话框"""

    def __init__(self, title: str, placeholder: str = "", parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(title, self.widget)
        self.inputEdit = LineEdit(self.widget)
        self.inputEdit.setPlaceholderText(placeholder)
        self.inputEdit.setClearButtonEnabled(True)
        self.inputEdit.returnPressed.connect(self.yesButton.click)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.inputEdit)
        self.widget.setMinimumWidth(420)
        self.yesButton.setText(tr("确定"))
        self.cancelButton.setText(tr("取消"))

    def validate(self) -> bool:
        return bool(self.inputEdit.text().strip())


class ScreenshotApp(QMainWindow):
    def __init__(self, screenshot: Image.Image, window_options=None):
        """
        初始化应用界面和功能。
        参数:
        - screenshot: PIL Image对象，表示要显示的截图。
        """
        try:
            from module.logger import log
            super().__init__()
            self.screenshot = screenshot
            self.window_options = window_options or {}
            log.debug(f"截图尺寸: {screenshot.size}")
            atexit.register(ocr.exit_ocr)

            # 初始化选择区域工具
            self.selection_rect = None
            self.start_x = None
            self.start_y = None
            self.current_x = None
            self.current_y = None
            self.is_drawing = False
            self.template_match_rect = None
            self.door_rect = None
            self.event_rects = []
            self.crop_rect = None
            self.need_maximize = False  # 是否需要最大化窗口

            self.setup_ui()
        except Exception as e:
            from module.logger import log
            log.error(f"ScreenshotApp.__init__ 发生异常: {e}")
            import traceback
            log.error(traceback.format_exc())
            raise

    def setup_ui(self):
        """
        配置窗口和UI元素。
        """
        try:
            from module.logger import log
            self.setWindowTitle(tr("游戏截图"))
            self.setWindowIcon(self.style().standardIcon(QStyle.StandardPixmap.SP_DesktopIcon))

            # 获取屏幕的 DPI 缩放因子
            screen = QApplication.primaryScreen()
            self.dpi_scale = screen.devicePixelRatio() if screen else 1.0
            log.debug(f"DPI 缩放因子: {self.dpi_scale}")

            # 转换PIL Image到QPixmap
            log.debug("开始转换 PIL Image 到 QPixmap...")
            img_data = self.screenshot.tobytes("raw", "RGB")
            qimage = QImage(img_data, self.screenshot.width, self.screenshot.height,
                            self.screenshot.width * 3, QImage.Format.Format_RGB888)
            log.debug(f"QImage 创建成功，尺寸: {qimage.width()}x{qimage.height()}")

            # 计算逻辑尺寸（缩小后在高DPI下显示为原始大小）
            self.logical_width = int(self.screenshot.width / self.dpi_scale)
            self.logical_height = int(self.screenshot.height / self.dpi_scale)
            log.debug(f"逻辑尺寸: {self.logical_width}x{self.logical_height}")

            # 将图像缩放到逻辑尺寸
            original_pixmap = QPixmap.fromImage(qimage)
            self.pixmap = original_pixmap.scaled(
                self.logical_width, self.logical_height,
                Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            log.debug(f"QPixmap 缩放后尺寸: {self.pixmap.width()}x{self.pixmap.height()}")
        except Exception as e:
            from module.logger import log
            log.error(f"setup_ui 转换图像时发生异常: {e}")
            import traceback
            log.error(traceback.format_exc())
            raise

        # 创建中心部件和布局
        try:
            central_widget = QWidget()
            self.setCentralWidget(central_widget)

            # 创建垂直布局
            from PySide6.QtWidgets import QVBoxLayout
            main_layout = QVBoxLayout(central_widget)
            main_layout.setContentsMargins(0, 0, 0, 0)
            main_layout.setSpacing(0)

            # 创建滚动区域
            scroll_area = QScrollArea()
            scroll_area.setWidgetResizable(False)  # 不自动调整大小
            scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

            # 创建画布标签
            self.canvas_label = QLabel()
            self.canvas_label.setPixmap(self.pixmap)
            self.canvas_label.setScaledContents(False)  # 不缩放内容
            self.canvas_label.setMouseTracking(True)
            self.canvas_label.mousePressEvent = self.on_mouse_press
            self.canvas_label.mouseMoveEvent = self.on_mouse_move
            self.canvas_label.mouseReleaseEvent = self.on_mouse_release

            # 将标签放入滚动区域
            scroll_area.setWidget(self.canvas_label)
            main_layout.addWidget(scroll_area)

            # 创建按钮布局
            button_layout = QHBoxLayout()
            button_layout.setContentsMargins(5, 5, 5, 5)
            button_layout.setSpacing(5)

            # 创建按钮
            buttons_config = [
                (tr("显示坐标"), self.show_coordinate_result),
                (tr("复制坐标"), self.copy_coordinate_result_to_clipboard),
                (tr("输入坐标"), self.draw_crop_rect),
                (tr("模板匹配"), self.match_template),
                (tr("OCR识别"), self.show_ocr_selection),
                (tr("识别随意门"), self.detect_random_door),
                (tr("识别事件"), self.detect_events),
                (tr("保存完整截图"), self.save_full_screenshot),
                (tr("保存选取截图"), self.save_selection_screenshot),
                *self._build_workflow_capture_buttons()
            ]

            for text, slot in buttons_config:
                btn = PushButton(text)
                btn.clicked.connect(slot)
                button_layout.addWidget(btn)

            button_layout.addStretch()
            main_layout.addLayout(button_layout)

            # 按钮区域高度
            button_area_height = 40

            # 设置窗口大小

            # 获取可用屏幕区域（排除任务栏等）
            screen = QApplication.primaryScreen()
            available_geometry = screen.availableGeometry()
            available_width = available_geometry.width()
            available_height = available_geometry.height()
            log.debug(f"可用屏幕区域: {available_width}x{available_height}")
            log.debug(f"截图逻辑尺寸: {self.logical_width}x{self.logical_height}")

            # 计算窗口所需的尺寸（包括边框等额外空间）
            window_frame_width = 20  # 窗口边框宽度估计
            window_frame_height = 40  # 窗口标题栏高度估计
            needed_width = self.logical_width + window_frame_width
            needed_height = self.logical_height + button_area_height + window_frame_height

            # 判断截图是否能在屏幕内完整显示
            if needed_width <= available_width and needed_height <= available_height:
                # 截图不大，可以完整显示，调整窗口大小使截图刚好显示全
                log.debug("截图可以完整显示，调整窗口大小")
                # 额外增加一些像素避免滚动条出现
                extra_padding = 4
                window_width = self.logical_width + extra_padding
                window_height = self.logical_height + button_area_height + extra_padding
                # 计算居中位置
                pos_x = (available_width - window_width) // 2
                pos_y = (available_height - window_height) // 2
                self.setGeometry(pos_x, pos_y, window_width, window_height)
            else:
                # 截图太大，使用最大化或设置为可用区域大小
                log.debug("截图太大，将窗口设置为最大化")
                self.setGeometry(100, 100, self.logical_width, self.logical_height + button_area_height)
                self.need_maximize = True  # 标记需要最大化，在外部调用

            # 设置窗口置顶标志（不在这里显示窗口）
            log.debug("设置窗口置顶标志...")
            # 修复关闭窗口按钮无法点击的问题
            self.setWindowFlags(
                Qt.WindowType.Window |
                Qt.WindowType.WindowCloseButtonHint |
                Qt.WindowType.WindowMinimizeButtonHint |
                Qt.WindowType.WindowMaximizeButtonHint |
                Qt.WindowType.WindowStaysOnTopHint
            )
            # 使用定时器来移除置顶
            QTimer.singleShot(100, self.remove_topmost)
        except Exception as e:
            log.error(f"setup_ui 创建UI时发生异常: {e}")
            import traceback
            log.error(traceback.format_exc())
            raise

    def _build_workflow_capture_buttons(self):
        workflow_capture_kind = self.window_options.get("workflow_capture_kind")
        if workflow_capture_kind == "template":
            return [(tr("⭐保存为流程图像模板⭐"), self.save_workflow_template)]
        if workflow_capture_kind == "ocr":
            return [(tr("⭐保存为流程 OCR 区域⭐"), self.save_workflow_ocr_region)]
        return []

    def remove_topmost(self):
        """取消保持最前面状态"""
        # 修复关闭窗口按钮无法点击的问题
        self.setWindowFlags(
            Qt.WindowType.Window |
            Qt.WindowType.WindowCloseButtonHint |
            Qt.WindowType.WindowMinimizeButtonHint |
            Qt.WindowType.WindowMaximizeButtonHint
        )
        self.show()

    def closeEvent(self, event):
        """
        在窗口关闭时调用：先尝试清理 OCR 相关资源。
        """
        try:
            ocr.exit_ocr()
        except Exception:
            pass
        event.accept()

    def on_mouse_press(self, event):
        """
        处理鼠标按下事件，记录开始选择的坐标。
        """
        if event.button() == Qt.MouseButton.LeftButton:
            self.start_x = event.x()
            self.start_y = event.y()
            self.current_x = event.x()
            self.current_y = event.y()
            self.is_drawing = True

    def on_mouse_move(self, event):
        """
        处理鼠标移动事件，用于绘制选择区域。
        """
        if self.is_drawing:
            self.current_x = event.x()
            self.current_y = event.y()
            self.update_canvas()

    def on_mouse_release(self, event):
        """
        处理鼠标释放事件。
        """
        if event.button() == Qt.MouseButton.LeftButton:
            self.is_drawing = False
            self.current_x = event.x()
            self.current_y = event.y()
            self.update_canvas()

    def update_canvas(self):
        """
        更新画布，重绘截图和选择框。
        """
        # 创建新的QPixmap并绘制
        new_pixmap = self.pixmap.copy()
        painter = QPainter(new_pixmap)

        # 绘制手动框选区域（粉色）
        if self.start_x is not None and self.current_x is not None:
            selection_pen = QPen(QColor(0xf1, 0x8c, 0xb9))
            selection_pen.setWidth(3)
            painter.setPen(selection_pen)

            x = min(self.start_x, self.current_x)
            y = min(self.start_y, self.current_y)
            width = abs(self.current_x - self.start_x)
            height = abs(self.current_y - self.start_y)
            painter.drawRect(x, y, width, height)

        # 绘制模板匹配区域（绿色）
        if self.template_match_rect is not None:
            x, y, width, height = self.template_match_rect
            match_pen = QPen(QColor(0x2e, 0xcc, 0x71))
            match_pen.setWidth(3)
            painter.setPen(match_pen)
            painter.drawRect(x, y, width, height)

        # 绘制随意门检测区域（黄色）
        if self.door_rect is not None:
            x, y, width, height = self.door_rect
            door_pen = QPen(QColor(0xff, 0xd7, 0x00))
            door_pen.setWidth(3)
            painter.setPen(door_pen)
            painter.drawRect(x, y, width, height)

        # 绘制事件检测区域（橙色）
        if self.event_rects:
            event_pen = QPen(QColor(0xff, 0x8c, 0x00))
            event_pen.setWidth(3)
            painter.setPen(event_pen)
            for rect in self.event_rects:
                x, y, width, height = rect
                painter.drawRect(x, y, width, height)

        # 绘制输入的 Crop 区域（蓝色）
        if self.crop_rect is not None:
            x, y, width, height = self.crop_rect
            crop_pen = QPen(QColor(0x34, 0x98, 0xdb))
            crop_pen.setWidth(3)
            painter.setPen(crop_pen)
            painter.drawRect(x, y, width, height)

        painter.end()
        self.canvas_label.setPixmap(new_pixmap)

    def get_selection_info(self):
        """
        获取当前选择区域的坐标和尺寸（转换为原始截图的像素坐标）。
        返回:
        - 选择区域的起始x, y坐标，以及宽度和高度（原始像素坐标）。
        """
        if self.start_x is None or self.current_x is None:
            return None

        # 逻辑坐标（缩放后的坐标）
        logical_x = min(self.start_x, self.current_x)
        logical_y = min(self.start_y, self.current_y)
        logical_width = abs(self.current_x - self.start_x)
        logical_height = abs(self.current_y - self.start_y)

        if logical_width == 0 or logical_height == 0:
            return None

        # 转换为原始截图的像素坐标
        x = int(logical_x * self.dpi_scale)
        y = int(logical_y * self.dpi_scale)
        width = int(logical_width * self.dpi_scale)
        height = int(logical_height * self.dpi_scale)

        return x, y, width, height

    def show_coordinate_result(self):
        """
        显示当前选择区域的坐标和尺寸。
        """
        selection_info = self.get_selection_info()
        if selection_info:
            x, y, width, height = selection_info
            result = f"X: {x}, Y: {y}, Width: {width}, Height: {height}"
            _show_msg(self, tr("结果"), result, level=NoticeLevel.INFO)
        else:
            _show_msg(self, tr("结果"), tr("还没有选择区域呢"), level=NoticeLevel.WARNING)

    def copy_coordinate_result_to_clipboard(self):
        """
        将当前选择区域的坐标和尺寸复制到剪贴板。
        """
        selection_info = self.get_selection_info()
        if selection_info:
            x, y, width, height = selection_info
            text = f"({x} / {self.screenshot.width}, {y} / {self.screenshot.height}, {width} / {self.screenshot.width}, {height} / {self.screenshot.height})"
            copied = _copy_text(text)
            event = NoticeEvent.COMPLETED if copied else NoticeEvent.FAILED
            _show_msg(self, tr("结果"), text + "\n" + (tr("复制到剪贴板成功") if copied else tr("复制失败")),
                      level=event.level)
        else:
            _show_msg(self, tr("结果"), tr("还没有选择区域呢"), level=NoticeLevel.WARNING)

    def _parse_crop_value(self, crop_text):
        """
        解析 crop 文本，支持比例表达式和逗号分隔的像素坐标。

        支持格式：
        - (x / screen_w, y / screen_h, width / screen_w, height / screen_h)
        - x, y, width, height
        """
        if not crop_text:
            raise ValueError(tr("请输入 crop 值"))

        normalized_text = crop_text.strip()
        if normalized_text.startswith("(") and normalized_text.endswith(")"):
            normalized_text = normalized_text[1:-1].strip()

        parts = [part.strip() for part in normalized_text.split(",")]
        if len(parts) != 4:
            raise ValueError(tr("crop 值必须包含 4 个部分"))

        values = []
        denominators = [self.screenshot.width, self.screenshot.height, self.screenshot.width, self.screenshot.height]
        for index, part in enumerate(parts):
            if "/" in part:
                match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)", part)
                if not match:
                    raise ValueError(tr("比例格式不正确"))
                numerator = float(match.group(1))
                denominator = float(match.group(2))
                if denominator <= 0:
                    raise ValueError(tr("比例分母必须大于 0"))

                expected_denominator = denominators[index]
                if abs(denominator - expected_denominator) > 1e-6:
                    raise ValueError(tr("第 {index} 项分母应为 {expected}").format(
                        index=index + 1, expected=expected_denominator))
                values.append(int(round(numerator)))
            else:
                try:
                    values.append(int(round(float(part))))
                except ValueError as exc:
                    raise ValueError(tr("像素坐标格式不正确")) from exc

        x, y, width, height = values
        if width <= 0 or height <= 0:
            raise ValueError(tr("宽度和高度必须大于 0"))
        if x < 0 or y < 0:
            raise ValueError(tr("X 和 Y 不能小于 0"))
        if x + width > self.screenshot.width or y + height > self.screenshot.height:
            raise ValueError(tr("crop 区域超出截图范围"))

        return x, y, width, height

    def draw_crop_rect(self):
        """
        输入 crop 值并在画面中绘制对应区域。
        """
        _dialog = _InputDialog(
            tr("输入 Crop 值"),
            tr("支持 (x / 宽, y / 高, width / 宽, height / 高) 或 x, y, width, height"),
            parent=self
        )
        if not _dialog.exec():
            return
        crop_text = _dialog.inputEdit.text()

        try:
            x, y, width, height = self._parse_crop_value(crop_text)
        except ValueError as exc:
            _show_msg(self, tr("输入 Crop 值"), str(exc), level=NoticeLevel.WARNING)
            return

        logical_x = int(x / self.dpi_scale)
        logical_y = int(y / self.dpi_scale)
        logical_w = max(1, int(width / self.dpi_scale))
        logical_h = max(1, int(height / self.dpi_scale))
        self.crop_rect = (logical_x, logical_y, logical_w, logical_h)
        self.update_canvas()

        _show_msg(
            self,
            tr("输入 Crop 值"),
            tr("已绘制区域: X={x}, Y={y}, Width={width}, Height={height}").format(
                x=x, y=y, width=width, height=height)
            + "\n" + tr("（已使用蓝色矩形标记）"),
            level=NoticeEvent.COMPLETED.level,
        )

    def save_full_screenshot(self):
        """
        保存截图到本地文件夹，文件名带时间戳。
        """
        import datetime
        folder_path = paths.screenshots_dir()
        os.makedirs(folder_path, exist_ok=True)
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        screenshot_path = os.path.join(os.path.abspath(folder_path), f"screenshot_{timestamp}.png")
        self.screenshot.save(screenshot_path)
        self._start_file(os.path.dirname(screenshot_path))

    def save_selection_screenshot(self):
        """
        保存用户选择区域的截图到本地文件夹，文件名带时间戳。
        """
        import datetime
        selection_info = self.get_selection_info()
        if selection_info:
            x, y, width, height = selection_info
            # 使用PIL的crop方法裁剪出选择区域
            cropped_image = self.screenshot.crop((x, y, x + width, y + height))
            folder_path = paths.screenshots_dir()
            if not os.path.exists(folder_path):
                os.makedirs(folder_path)
            timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            screenshot_path = os.path.join(os.path.abspath(folder_path), f"selection_{timestamp}.png")
            cropped_image.save(screenshot_path)
            self._start_file(os.path.dirname(screenshot_path))
        else:
            _show_msg(self, tr("保存选区截图"), tr("还没有选择区域呢"), level=NoticeLevel.WARNING)

    def save_workflow_template(self):
        self._save_workflow_capture("template")

    def save_workflow_ocr_region(self):
        self._save_workflow_capture("ocr")

    def _save_workflow_capture(self, kind: str):
        selection_info = self.get_selection_info()
        if not selection_info:
            _show_msg(self, tr("保存流程素材"), tr("请先框选一个区域"), level=NoticeLevel.WARNING)
            return

        x, y, width, height = selection_info
        cropped_image = self.screenshot.crop((x, y, x + width, y + height))
        workflow_name = self.window_options.get("workflow_name")
        try:
            file_path = generate_capture_path(kind, workflow_name)
            cropped_image.save(file_path)
        except OSError as error:
            _show_msg(self, tr("文件保存失败"), str(error), level=NoticeEvent.FAILED.level)
            return

        relative_path = to_workflow_relative_path(file_path, workflow_name)
        crop_expression = build_crop_expression(x, y, width, height, self.screenshot.width, self.screenshot.height)

        if kind == "template":
            copied = _copy_text(relative_path)
            clipboard_hint = tr("模板路径")
            title = tr("流程图像模板")
        else:
            copied = _copy_text(crop_expression)
            clipboard_hint = tr("Crop 表达式")
            title = tr("流程 OCR 区域")

        event = NoticeEvent.COMPLETED if copied else NoticeEvent.PARTIAL
        copy_status = tr("已复制到剪贴板") if copied else tr("复制失败")
        _show_msg(self, title, tr("已保存到") + f"：{relative_path}\nCrop：{crop_expression}\n{copy_status}：{clipboard_hint}",
                  level=event.level)

    def format_ocr_result(self, result):
        """
        格式化OCR识别的结果。

        Args:
            result: OCR识别的原始结果列表，每个元素包含识别的文本和位置信息。

        Returns:
            格式化后的文本字符串，每行文本之间用换行符分隔。
        """
        # 使用列表推导式和join方法将识别结果转换成字符串，每行之间用换行符分隔
        text_lines = [box[1][0] for box in result]
        formatted_text = "\n".join(text_lines)
        return formatted_text

    def show_ocr_selection(self):
        """
        对用户选择的截图区域进行OCR识别，并显示识别结果。
        """
        import time
        selection_info = self.get_selection_info()
        if selection_info:
            x, y, width, height = selection_info
            cropped_image = self.screenshot.crop((x, y, x + width, y + height))  # 裁剪选中区域
            start_time = time.monotonic()
            result = ocr.recognize_multi_lines(cropped_image)  # 进行OCR识别
            end_time = time.monotonic()
        else:
            # 没有选择区域，则对整个截图进行OCR识别
            start_time = time.monotonic()
            result = ocr.recognize_multi_lines(self.screenshot)  # 进行OCR识别
            end_time = time.monotonic()
        if result:
            # 如果识别出结果，处理并显示结果
            text = self.format_ocr_result(result)  # 格式化OCR识别的结果
            copied = _copy_text(text)
            event = NoticeEvent.COMPLETED if copied else NoticeEvent.PARTIAL
            _show_msg(self, tr("OCR识别结果"),
                      text + "\n\n" + (tr("复制到剪贴板成功") if copied else tr("复制失败")) + "\n"
                      + tr("识别耗时: {seconds} 秒").format(seconds=f"{end_time - start_time:.2f}"),
                      level=event.level)
        else:
            _show_msg(self, tr("OCR识别结果"), tr("没有识别出任何内容"), level=NoticeLevel.INFO)

    def match_template(self):
        """
        选择模板图片并在当前截图中进行模板匹配，显示最高置信度并绘制匹配区域。
        """
        template_path, _ = QFileDialog.getOpenFileName(
            self,
            tr("选择模板图片"),
            "",
            "Image Files (*.png *.jpg *.jpeg *.bmp *.webp)"
        )

        if not template_path:
            return

        # 使用 imdecode 兼容中文路径
        try:
            template_data = np.fromfile(template_path, dtype=np.uint8)
            template_bgr = cv2.imdecode(template_data, cv2.IMREAD_COLOR)
        except (OSError, cv2.error):
            template_bgr = None

        if template_bgr is None:
            _show_msg(self, tr("模板匹配"), tr("模板图片加载失败"), level=NoticeEvent.FAILED.level)
            return

        screenshot_bgr = cv2.cvtColor(np.array(self.screenshot), cv2.COLOR_RGB2BGR)

        screen_h, screen_w = screenshot_bgr.shape[:2]
        template_h, template_w = template_bgr.shape[:2]
        if template_w > screen_w or template_h > screen_h:
            _show_msg(self, tr("模板匹配"), tr("模板尺寸大于截图尺寸，无法匹配"), level=NoticeLevel.WARNING)
            return

        result = cv2.matchTemplate(screenshot_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)

        top_left_x, top_left_y = max_loc
        logical_x = int(top_left_x / self.dpi_scale)
        logical_y = int(top_left_y / self.dpi_scale)
        logical_w = max(1, int(template_w / self.dpi_scale))
        logical_h = max(1, int(template_h / self.dpi_scale))
        self.template_match_rect = (logical_x, logical_y, logical_w, logical_h)
        self.update_canvas()

        _show_msg(
            self,
            tr("模板匹配结果"),
            tr("最高置信度: {value}").format(value=f"{max_val:.4f}") + "\n"
            + tr("匹配区域: X={x}, Y={y}, Width={width}, Height={height}").format(
                x=top_left_x, y=top_left_y, width=template_w, height=template_h) + "\n"
            + tr("（已使用绿色矩形标记）"),
            level=NoticeEvent.COMPLETED.level,
        )

    def _run_yolo_on_screenshot(self, target, method="single", threshold=0.25):
        """在截图工具内部的截图上运行YOLO，不重新截图。"""
        from module.automation import auto
        old_screenshot = auto.screenshot
        old_scale = getattr(auto, 'screenshot_scale_factor', 1)
        old_pos = getattr(auto, 'screenshot_pos', (0, 0))
        auto.screenshot = self.screenshot
        auto.screenshot_scale_factor = 1
        auto.screenshot_pos = (0, 0)
        try:
            if method == "single":
                return auto.find_yolo_element(target, threshold=threshold, relative=True)
            else:
                return auto.find_yolo_with_multiple_targets(target, threshold=threshold, relative=True)
        finally:
            auto.screenshot = old_screenshot
            auto.screenshot_scale_factor = old_scale
            auto.screenshot_pos = old_pos

    def _yolo_box_to_logical(self, top_left, bottom_right):
        """将YOLO返回的像素坐标转换为逻辑显示坐标。"""
        logical_x = int(top_left[0] / self.dpi_scale)
        logical_y = int(top_left[1] / self.dpi_scale)
        logical_w = max(1, int((bottom_right[0] - top_left[0]) / self.dpi_scale))
        logical_h = max(1, int((bottom_right[1] - top_left[1]) / self.dpi_scale))
        return logical_x, logical_y, logical_w, logical_h

    def detect_random_door(self):
        top_left, bottom_right = self._run_yolo_on_screenshot(
            target={"model_path": "./assets/model/divergent.onnx", "names": ["door", "event"], "target_class": "door"},
            method="single",
            threshold=0.01
        )
        if top_left is None:
            _show_msg(self, tr("识别随意门"), tr("没有检测到随意门"), level=NoticeLevel.INFO)
            return
        logical_x, logical_y, logical_w, logical_h = self._yolo_box_to_logical(top_left, bottom_right)
        self.door_rect = (logical_x, logical_y, logical_w, logical_h)
        self.update_canvas()

        _show_msg(
            self,
            tr("识别随意门"),
            tr("检测区域: X={x}, Y={y}, Width={width}, Height={height}").format(
                x=int(top_left[0]), y=int(top_left[1]),
                width=int(bottom_right[0] - top_left[0]), height=int(bottom_right[1] - top_left[1]))
            + "\n" + tr("（已使用黄色矩形标记）"),
            level=NoticeEvent.COMPLETED.level,
        )

    def detect_events(self):
        results = self._run_yolo_on_screenshot(
            target={"model_path": "./assets/model/divergent.onnx", "names": ["door", "event"], "target_class": "event"},
            method="multiple",
            threshold=0.2
        )
        if not results:
            _show_msg(self, tr("识别事件"), tr("没有检测到事件"), level=NoticeLevel.INFO)
            return
        self.event_rects = []
        for top_left, bottom_right in results:
            self.event_rects.append(self._yolo_box_to_logical(top_left, bottom_right))
        self.update_canvas()

        _show_msg(
            self,
            tr("识别事件"),
            tn("检测到 {count} 个事件", len(results)) + "\n" + tr("（已使用橙色矩形标记）"),
            level=NoticeEvent.COMPLETED.level,
        )

    def _start_file(self, path):
        if sys.platform == 'win32':
            os.startfile(path)
        elif sys.platform == 'darwin':
            os.system(f'open "{path}"')
        else:
            os.system(f'xdg-open "{path}"')
