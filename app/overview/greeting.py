"""总览顶部的问候区：状态胶囊、标题、说明、运行阶段、操作按钮，右侧是 Q 版小人和星轨背景。"""
import math
import sys
from pathlib import Path

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QElapsedTimer, QEvent, QPoint, QPointF, QRect, QRectF, \
    QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QBitmap, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen, \
    QPixmap, QPixmapCache, QRegion, QTransform
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, DropDownPushButton, FluentIcon as FIF, PrimaryPushButton, PushButton, \
    isDarkTheme, setCustomStyleSheet

from app.common.holiday import current_holiday, holiday_clock
from app.common.design_tokens import DARK, EVERNIGHT_RED, LIGHT
from app.common.fonts import ui_font_css
from app.common.mascot import Mascot, load_mascot, mascot_path, with_mascot_hat
from app.common.notice import NoticeEvent
from app.common.run_result import LEVEL_BADGES, RUN_BADGES
from app.components.image_crossfade import ImageCrossFade
from module.localization import tr
from module.overview.snapshot import PHASE_NAMES

from .ornament import ChristmasOrnament
from .star_track import COLORS, paint_background, paint_star_track, rgba
from .style import GREETING_TONES, accent, animations_enabled, primary_button_qss, tinted_button_qss, with_alpha
from .widgets import PHASES, ChipButton, ElidedTitleLabel, LinkButton, PhaseProgress, Pill

MASCOT_HEIGHT = 172
MASCOT_MAX_WIDTH = 236
GREETING_MIN_HEIGHT = 188
# 给最宽的打字姿势及其回弹留出位置。左侧布局、星轨均不随姿势变动。
OVERVIEW_ART_WIDTH = 216
OVERVIEW_ANCHOR_RIGHT = 102
SWING_ROOM = 24
STANDING_HEIGHT = 232 / 1.5
SEATED_HEIGHT = 243 / 1.5
# （发顶所在行，鞋底中心占图宽的比例）。撑伞图的基准从可见伞尖算起。
MARCH_LANDMARKS = {Mascot.FULL: (2, .55), Mascot.OK: (3, .49), Mascot.LOST: (2, .47),
                   Mascot.WAVE: (3, .56), Mascot.TYPING: (3, .52), Mascot.DIZZY: (47, .48)}
EVERNIGHT_LANDMARKS = {Mascot.FULL: (9, .54), Mascot.OK: (19, .45), Mascot.LOST: (19, .48),
                       Mascot.WAVE: (89, .41), Mascot.TYPING: (20, .59)}
# 点小人的形变和安卓端首页一致：70 毫秒压到底，再由弹簧弹回。
SQUASH_WIDTH, SQUASH_HEIGHT = 0.14, 0.22
PRESS_MS, BOUNCE_MS = 70, 660
PRESS_CURVE = QEasingCurve(QEasingCurve.Type.BezierSpline)
PRESS_CURVE.addCubicBezierSegment(QPointF(0.4, 0.0), QPointF(0.2, 1.0), QPointF(1.0, 1.0))
SPRING_DAMPING, SPRING_STIFFNESS = 0.30, 700.0
SPRING_DECAY = SPRING_DAMPING * math.sqrt(SPRING_STIFFNESS)
SPRING_SPEED = math.sqrt(SPRING_STIFFNESS) * math.sqrt(1 - SPRING_DAMPING ** 2)
STRETCH = math.exp(-math.pi * SPRING_DECAY / SPRING_SPEED)  # 第一次弹起的幅度，相对压到底
LINK_ACTIONS = {"view_run", "view_reason", "report_issue"}
SECONDARY_ACTIONS = {"choose_task", "toggle_pause", "restore_result"}
ICONS = {"start_full": FIF.PLAY, "continue": FIF.PLAY, "start_task": FIF.SYNC,
         "retry_run": FIF.SYNC, "configure": FIF.SETTING, "view_result": FIF.DOCUMENT}


def squash_amount(elapsed, start=0.0):
    """点击后 elapsed 毫秒时的形变：1 是压到底，0 是原样，负数是弹起时拉长。start 是点击那一刻的形变。"""
    if elapsed < PRESS_MS:
        return start + (1.0 - start) * PRESS_CURVE.valueForProgress(elapsed / PRESS_MS)
    if elapsed >= BOUNCE_MS:
        return 0.0
    t = (elapsed - PRESS_MS) / 1000
    swing = math.cos(SPRING_SPEED * t) + SPRING_DECAY / SPRING_SPEED * math.sin(SPRING_SPEED * t)
    return math.exp(-SPRING_DECAY * t) * swing


def _trim_overview_art(pixmap, pose, *, umbrella):
    """按鞋底定位；撑伞图还要从可见伞尖开始量取可用高度。"""
    alpha = pixmap.toImage().convertToFormat(QImage.Format.Format_Alpha8)
    top = 0
    if umbrella:
        # WebP 空白处可能残留极淡的像素，保留伞尖的抗锯齿轮廓。
        top = next((y for y in range(alpha.height()) if max(alpha.constScanLine(y)[:alpha.width()]) >= 8), 0)
    left, right = 0, alpha.width()
    if pose == Mascot.TYPING:
        # 两张打字图的鞋都在这里；两侧的桌脚和椅轮可能比鞋底更低。
        left, right = round(right * 0.44), round(right * 0.64)
    for y in reversed(range(alpha.height())):
        row = alpha.constScanLine(y)[left:right]
        if sum(value >= 128 for value in row) >= 3:
            if top or y + 1 < pixmap.height():
                return pixmap.copy(0, top, pixmap.width(), y + 1 - top)
            break
    return pixmap


class MascotWidget(QWidget):
    """Q 版小人。点一下会压扁再弹回，连点时从当前的形变继续。"""
    clicked = Signal()  # 左键完整地点了一下；总览用它数长夜彩蛋的连点
    imageChanged = Signal()

    def __init__(self, parent=None, *, max_width=MASCOT_MAX_WIDTH, overview=False):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._max_width = max_width
        self._overview = overview
        self._bottom_margin = 0 if overview else 2
        self._pose = Mascot.FULL
        self._override = None
        self._evernight = False
        self._ratio = 0.0
        self._pixmap = QPixmap()
        self._footX = 0.5
        self._squash = self._squash_start = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(float(BOUNCE_MS))
        self.animation.setDuration(BOUNCE_MS)
        self.animation.valueChanged.connect(self._advance)
        holiday_clock().changed.connect(self._reload)

    def setPose(self, pose, *, evernight=False):
        if (pose, evernight) != (self._pose, self._evernight) or self._pixmap.isNull():
            self._pose, self._evernight = pose, evernight
            self._reload()

    def setOverride(self, pose):
        if pose != self._override:
            self._override = pose
            self._reload()

    def pose(self):
        return self._override or self._pose

    def _reload(self):
        pose = self.pose()
        ratio = self.devicePixelRatioF() or 1.0
        self._ratio = ratio
        if self._overview:
            pixmap = self._overviewPixmap(pose, ratio)
        else:
            height = MASCOT_HEIGHT
            pixmap = load_mascot(pose, height, ratio, evernight=self._evernight)
            if pixmap.width() / ratio > self._max_width:
                height = int(height * self._max_width / (pixmap.width() / ratio))
                pixmap = load_mascot(pose, height, ratio, evernight=self._evernight)
        self._pixmap = pixmap
        # 压扁时变宽，弹起时变高，所有姿势都保留完整的动画空间。
        canvas_height = math.ceil(max(MASCOT_HEIGHT, self._drawSize().height()) * (1 + SQUASH_HEIGHT * STRETCH)) + 2
        if self._overview:
            canvas_height += SWING_ROOM
        width = OVERVIEW_ART_WIDTH if self._overview else self.imageSize().width() + 2 * self._sideRoom()
        self.setFixedSize(width, canvas_height)
        self.update()
        self.imageChanged.emit()

    def _overviewPixmap(self, pose, ratio):
        path = mascot_path(pose, evernight=self._evernight, overview=True)
        night = "/evernight/" in path
        landmarks = EVERNIGHT_LANDMARKS if night else MARCH_LANDMARKS
        crown, self._footX = landmarks.get(pose, (0, 0.5))
        holiday = current_holiday()
        key = f"overview-mascot:{Path(path).absolute()}:{ratio}:{holiday}"
        cached = QPixmapCache.find(key)
        if cached is not None:
            return cached
        source = QPixmap(path)
        if source.isNull():
            return source
        source = _trim_overview_art(source, pose, umbrella=night and pose == Mascot.WAVE)
        span = source.height() - 1 - crown
        figure_height = SEATED_HEIGHT if pose == Mascot.TYPING else STANDING_HEIGHT
        art_height = figure_height * source.height() / span
        pixel_height = min(math.ceil(art_height * ratio), round(GREETING_MIN_HEIGHT * ratio))
        pixmap = source.scaledToHeight(pixel_height, Qt.SmoothTransformation)
        # 在当前屏幕缩放下再找一次鞋底，消除最后一行的半透明留白。
        pixmap = _trim_overview_art(pixmap, pose, umbrella=False)
        if holiday:
            # 先量原画再戴帽，鞋底和人物比例不动。点击轮廓随最终图一起重算。
            pixmap = with_mascot_hat(pixmap, path, expand=True, holiday=holiday)
        pixmap.setDevicePixelRatio(ratio)
        QPixmapCache.insert(key, pixmap)
        return pixmap

    def _sideRoom(self):
        return math.ceil(self.imageSize().width() * SQUASH_WIDTH / 2) + 2

    def _drawSize(self):
        return self._pixmap.deviceIndependentSize()

    def imageSize(self):
        size = self._drawSize()
        return QSize(round(size.width()), round(size.height()))

    def imageRect(self):
        """没有形变时插画在控件里的位置。"""
        size = self.imageSize()
        x = round(self._anchorX() - self._footX * size.width())
        return QRect(QPoint(x, self.height() - self._bottom_margin - size.height()), size)

    def _anchorX(self):
        return OVERVIEW_ART_WIDTH - OVERVIEW_ANCHOR_RIGHT if self._overview else self.width() / 2

    def bounce(self):
        if not animations_enabled():
            return
        self._squash_start = self._squash
        self.animation.stop()
        self.animation.start()

    def _advance(self, elapsed):
        self._squash = squash_amount(elapsed, self._squash_start)
        self.update()

    def _scale(self):
        return 1 + SQUASH_WIDTH * self._squash, 1 - SQUASH_HEIGHT * self._squash

    def event(self, event):
        if (event.type() in (QEvent.Type.Show, QEvent.Type.DevicePixelRatioChange)
                and abs((self.devicePixelRatioF() or 1.0) - self._ratio) > 0.01):
            self._reload()
        return super().event(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.bounce()
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        self.paintArtwork(QPainter(self))

    def _artTransform(self):
        size = self._drawSize() if self._overview else self.imageSize()
        # 立绘宽度和道具各异，所有姿势都从同一个落脚点起跳。
        transform = QTransform.fromTranslate(self._anchorX(), self.height() - self._bottom_margin)
        transform.scale(*self._scale())
        return transform.translate(-size.width() * self._footX, -size.height())

    def paintArtwork(self, painter):
        if self._pixmap.isNull():
            return
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        if self._overview:
            # 在 125%、150% 等缩放下，横幅底边可能落在半个物理像素上。
            transform = painter.deviceTransform()
            y = transform.map(QPointF(0, self.height())).y()
            painter.translate(0, (math.floor(y + 0.5) - y) / transform.m22())
        painter.setTransform(self._artTransform(), True)
        painter.drawPixmap(QPointF(), self._pixmap)


class HomeMascot(MascotWidget):
    """总览人偶。只记住横向落点，提起的高度在松手后归零。"""
    frameChanged = Signal()

    def __init__(self, parent):
        super().__init__(parent, overview=True)
        self._horizontal = None
        self._rise = 0
        self._press = None
        self._dragging = False
        self._outline = QRegion()
        # x 是绕肩部的摆角，y 是提起程度（1 为提起，0 为落地）。
        self._motion = QPointF()
        self._velocity = QPointF()
        self._clock = QElapsedTimer()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._step)
        self._fall = QVariantAnimation(self)
        self._fall.setEasingCurve(QEasingCurve.Type.InQuad)
        self._fall.setEndValue(0.0)
        self._fall.valueChanged.connect(self._setRise)
        self._fall.finished.connect(self.bounce)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.imageChanged.connect(self._onImageChanged)
        self.animation.valueChanged.connect(self._refresh)

    def _onImageChanged(self):
        # 只在换图时取一次轮廓。透明处仍可点击下方的按钮，轮廓略微外扩以保留抗锯齿。
        size = self._drawSize().toSize()
        alpha = self._pixmap.scaled(size).toImage().createAlphaMask(Qt.ImageConversionFlag.ThresholdAlphaDither)
        region = QRegion(QBitmap.fromImage(alpha))
        region |= region.translated(2, 0) | region.translated(-2, 0)
        self._outline = region | region.translated(0, 2) | region.translated(0, -2)
        self.place()

    def _setRise(self, rise):
        self._rise = round(rise)
        if not self._rise:
            # 落地这一帧就收起提拉和摆动，否则旋转限位会按外扩的点击轮廓把鞋底垫高。
            self._timer.stop()
            self._motion, self._velocity = QPointF(), QPointF()
        self.place()

    def place(self, foot=None):
        card = self.parentWidget().size()
        size = self.imageSize()
        if (self._horizontal is None and foot is None) or size.isEmpty():
            self.move(card.width() - self.width(), card.height() - self.height())
        else:
            # 横向按脚底定位，竖向允许越过横幅上沿，给提起和晃动留出空间。
            # 贴左边落地时，打字姿势压扁后只能向右延展。加宽画布，不改变落脚点。
            self.setFixedWidth(OVERVIEW_ART_WIDTH + SWING_ROOM)
            anchor = round(size.width() * self._footX)
            room = max(0, card.width() - size.width())
            if foot is not None:
                self._horizontal = max(0, min((foot.x() - anchor) / max(1, room), 1))
                self._rise = max(0, round(card.height() - foot.y()))
            headroom = self.parentWidget().mapTo(self.window(), QPoint()).y()
            # 倾斜和拉伸时，打字姿势的头发和椅脚还需要约 28 像素的高度。
            overhang = min(round(size.height() / 4), headroom - 28)
            travel = max(0, card.height() - size.height() + overhang)
            self._rise = min(self._rise, travel)
            bottom = card.height() - self._rise
            self.move(round(self._horizontal * room) + anchor - self._anchorX(), bottom - self.height())
        self._refresh()

    def _refresh(self):
        self.setMask(self._artTransform().map(self._outline))
        self.update()
        self.frameChanged.emit()

    def drawsAboveCard(self):
        return self.y() + self.mask().boundingRect().top() < 0

    def _artTransform(self):
        height = self._drawSize().height()
        angle, lift = self._motion.x(), self._motion.y()
        transform = QTransform.fromTranslate(self._anchorX(), self.height() - 7 * lift)
        transform.translate(0, -height * 0.65)
        transform.rotate(angle)
        transform.translate(0, height * 0.65)
        sx, sy = self._scale()
        transform.scale(sx * (1 - 0.04 * lift), sy * (1 + 0.04 * lift))
        size = self._drawSize()
        transform.translate(-size.width() * self._footX, -size.height())
        return self._keepInFrame(transform)

    def _keepInFrame(self, transform):
        # 贴边时回弹也要留在可绘制区域内；顶边由总览页的上边距接着画。
        card = self.parentWidget()
        top = max(0, -self.mapTo(self.window(), QPoint()).y()) if self._rise or self._motion.y() > 0 else 0
        left, right = max(0, -self.x()), min(self.width(), card.width() - self.x())
        # 旋转后按真实轮廓限位，避免伞角的透明留白把鞋底挤出画布。
        bounds = (QRectF(transform.map(self._outline).boundingRect()) if transform.isRotating()
                  else transform.mapRect(QRectF(QPointF(), self._drawSize())))
        dx = max(left - bounds.left(), min(0, right - bounds.right()))
        dy = min(self.height() - bounds.bottom(), max(0, top - bounds.top()))
        return transform * QTransform.fromTranslate(dx, dy)

    def _spring(self, delta=QPointF()):
        if not self._animate:
            return
        # 横向加速让脚落后于手，竖向抖动让身体伸缩。限制快速甩动的冲量。
        self._velocity.setX(max(-400, min(400, self._velocity.x() + delta.x() * 4)))
        self._velocity.setY(max(-26, min(26, self._velocity.y() - delta.y() * 0.26)))
        if not self._timer.isActive():
            self._clock.start()
            self._timer.start()

    def _step(self):
        target = QPointF(0, float(self._press is not None))
        # 分小步积分，低帧率或窗口从后台恢复时也不会越摆越大。
        remaining = min(self._clock.restart(), 64) / 1000
        while remaining > 0:
            dt = min(remaining, 0.008)
            self._velocity += ((target - self._motion) * 520 - self._velocity * 19) * dt
            self._motion += self._velocity * dt
            remaining -= dt
        self._motion.setX(max(-13, min(13, self._motion.x())))
        self._motion.setY(max(-0.3, min(1.35, self._motion.y())))
        if (self._motion - target).manhattanLength() < 0.01 and self._velocity.manhattanLength() < 0.2:
            self._motion, self._velocity = target, QPointF()
            self._timer.stop()
        self._refresh()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self._fall.stop()
        # 不同缩放比例的屏幕交界处，全局逻辑坐标可能不连续。始终用横幅内的坐标。
        self._press = self._last = self.mapToParent(event.position())
        self._foot = QPointF(self.x() + self._anchorX(), self.y() + self.height())
        self._animate = animations_enabled()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self._spring()
        event.accept()

    def _drag(self, point):
        delta = point - self._press
        if not self._dragging:
            if delta.manhattanLength() < QApplication.startDragDistance():
                return
            # 确认拖动后再打断上一次回弹，避免空中压扁，同时保留普通连点的衔接。
            self._dragging = True
            self.animation.stop()
            self._squash = 0.0
        self.place(self._foot + delta)
        self._spring(point - self._last)
        self._last = point

    def mouseMoveEvent(self, event):
        if self._press is None:
            return super().mouseMoveEvent(event)
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._drag(self.mapToParent(event.position()))
            event.accept()
        else:
            self._release()

    def _release(self, *, bounce=False):
        dragged = self._dragging
        self._press, self._dragging = None, False
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        if self._rise and bounce and self._animate:
            # 先加速落到横幅底边，再由 finished 触发压扁和回弹。
            self._spring()
            rise = self._rise
            self._fall.setDuration(min(220, max(90, round(22 * math.sqrt(rise)))))
            self._fall.setStartValue(float(rise))
            self._fall.start()
        else:
            if self._rise or dragged:
                self._setRise(0)
            else:
                self._spring()
            if bounce:
                self.bounce()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            event.ignore()
            return
        self._drag(self.mapToParent(event.position()))
        clicked = not self._dragging and self.rect().contains(event.position().toPoint())
        self._release(bounce=True)
        if clicked:
            self.clicked.emit()
        event.accept()

    def event(self, event):
        if (event.type() in (QEvent.Type.Hide, QEvent.Type.WindowDeactivate, QEvent.Type.UngrabMouse)
                and self._press is not None):
            self._release()
        return super().event(event)


class LogoHint(QLabel):
    """连点 LOGO 或总览小人时的提示，从小人左侧往上飘（沿用旧主页横幅上的写法）。"""

    def __init__(self, parent, anchor):
        super().__init__(parent)
        self._anchor = anchor
        self._source = "logo"
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        if sys.platform == "darwin":
            default_fonts = '"PingFang SC", ".AppleSystemUIFont"'
        else:
            default_fonts = '"Sans Serif Collection", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif'
        hint_fonts = ui_font_css(default_fonts)
        self.setStyleSheet(f'color: #ff91c1; font-family: {hint_fonts}; font-size: 18px; font-weight: 600;')
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._progress = 0.0
        self._text_path = QPainterPath()
        self._outline_path = QPainterPath()
        self._shadow_path = QPainterPath()
        self._motion = QEasingCurve(QEasingCurve.Type.OutCubic)
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self.animation.setDuration(5000)
        self.animation.valueChanged.connect(self._advance)
        self.animation.finished.connect(self.hide)
        parent.installEventFilter(self)
        self.retranslateUi()
        self.hide()

    def retranslateUi(self):
        if self._source == "mascot":
            text = tr('别戳啦！本姑娘头好晕( ꩜ ᯅ ꩜;)')
        else:
            text = tr('别晃啦！本姑娘头好晕( ꩜ ᯅ ꩜;)')
        if text != self.text():
            self.setText(text)
            if self.animation.state() != QAbstractAnimation.State.Stopped:
                self._prepareText()
                self.update()

    def _prepareText(self):
        self.ensurePolished()
        path = QPainterPath()
        path.addText(0, 0, self.font(), self.text())
        bounds = path.boundingRect()
        self._text_path = path.translated(-bounds.left(), -bounds.top())
        stroke = QPainterPathStroker()
        stroke.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        stroke.setWidth(2.3)
        self._outline_path = stroke.createStroke(self._text_path)
        stroke.setWidth(4.0)
        self._shadow_path = stroke.createStroke(self._text_path).united(self._text_path).translated(0, 2.0)

    def play(self, source="logo"):
        self.animation.stop()
        self._source = source
        self.retranslateUi()
        self._prepareText()
        self.setGeometry(self.parentWidget().rect())
        self._advance(0.0)
        self.show()
        self.raise_()
        self.animation.start()

    def dismiss(self):
        self.animation.stop()
        self.hide()

    def _advance(self, progress):
        self._progress = float(progress)
        self.update()

    def textRect(self):
        bounds = self._text_path.boundingRect()
        travel = self._motion.valueForProgress(self._progress)
        start_y, end_y = self.height() * 0.80, self.height() * 0.16
        center_y = start_y + (end_y - start_y) * travel
        right = self._anchor()
        x = (self.width() - bounds.width()) / 2 if right is None else right - bounds.width()
        x = max(12.0, min(x, self.width() - bounds.width() - 12.0))
        return QRectF(x, max(0.0, center_y - bounds.height() / 2), bounds.width(), bounds.height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(1.0 - self._progress)
        painter.translate(self.textRect().topLeft())
        painter.fillPath(self._shadow_path, QColor(30, 10, 25, 115))
        painter.fillPath(self._outline_path, QColor('#622640'))
        painter.fillPath(self._text_path, QColor('#ff91c1'))

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)


class GreetingCard(QWidget):
    actionTriggered = Signal(object, object)  # Button、被点的控件
    menuRequested = Signal(QPoint)
    mascotClicked = Signal()
    themeRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("overviewGreeting")
        self._evernight = False
        self._background_path = None
        self._background = QImage()
        self._cover = (QSize(), QImage())
        self._surface_cache = None
        self._buttons_key = None
        self._buttons = []
        self._themeWanted = True  # 快照里记的：还没点过「界面主题」按钮
        self._themeUsed = False  # 本次运行点过；保存失败时也不再出现

        self.pill = Pill(self, dot=True, strong=True, height=24)
        # 只在长夜主题下显示、点过一次就不再出现：不知道去哪切回原主题的人，点这里直接到设置里的「界面主题」。
        self.themeButton = ChipButton(FIF.BRUSH, self, height=24)
        self.themeButton.clicked.connect(self._onThemeClicked)
        self.themeButton.hide()
        self.titleLabel = ElidedTitleLabel(self)
        self.descriptionLabel = BodyLabel(self)
        self.descriptionLabel.setWordWrap(True)
        self.descriptionLabel.setTextColor(QColor(66, 66, 66), QColor(222, 222, 222))
        self.descriptionLabel.setMaximumWidth(640)
        self.phaseBox = QWidget(self)
        phaseLayout = QVBoxLayout(self.phaseBox)
        phaseLayout.setContentsMargins(0, 12, 0, 0)
        self.phaseProgress = PhaseProgress(self.phaseBox)
        self.phaseProgress.setMaximumWidth(560)
        phaseLayout.addWidget(self.phaseProgress)
        self.buttonBox = QWidget(self)
        self.buttonLayout = QHBoxLayout(self.buttonBox)
        self.buttonLayout.setContentsMargins(0, 0, 0, 0)
        self.buttonLayout.setSpacing(8)
        self.ornament = ChristmasOrnament(self)
        self.themeButton.raise_()
        self.mascot = HomeMascot(self)
        self.mascot.clicked.connect(self.mascotClicked)
        self.crossfade = ImageCrossFade(self)
        self.logoHint = LogoHint(self, self._hintRight)
        self.logoHint.animation.finished.connect(lambda: self.mascot.setOverride(None))

        self.vBox = QVBoxLayout(self)
        self.vBox.setContentsMargins(28, 20, OVERVIEW_ART_WIDTH, 20)
        self.vBox.setSpacing(0)
        self.topRow = QHBoxLayout()
        self.topRow.setContentsMargins(0, 0, 0, 0)
        self.topRow.setSpacing(12)
        self.topRow.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.topRow.addStretch(1)
        self.topRow.addWidget(self.themeButton, 0, Qt.AlignmentFlag.AlignVCenter)
        self.vBox.addLayout(self.topRow)
        self.vBox.addSpacing(8)
        self.vBox.addWidget(self.titleLabel)
        self.vBox.addSpacing(2)
        self.vBox.addWidget(self.descriptionLabel)
        self.vBox.addWidget(self.phaseBox)
        self.vBox.addSpacing(16)
        self.vBox.addWidget(self.buttonBox, 0, Qt.AlignmentFlag.AlignLeft)
        self.vBox.addStretch(1)
        self.setMinimumHeight(GREETING_MIN_HEIGHT)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.menuRequested.emit(self.mapToGlobal(pos)))
        holiday_clock().changed.connect(self._refreshHoliday)

    def _refreshHoliday(self):
        self.crossfade.finish()
        self._surface_cache = None
        self._placeOrnament()
        self.update()

    # ---------- 数据 ----------
    def render(self, greeting, *, show_mascot=True, background="", evernight=False, theme_button=True):
        self._evernight = evernight
        self._themeWanted = theme_button
        self._syncThemeButton()
        if greeting is None:
            state, badge, title, description, pose, buttons, phase = (
                None, tr("总览"), tr("暂时读不到运行状态"), tr("稍后会自动重试。"), "chibi_full", (), None)
            tone, mark = LEVEL_BADGES[NoticeEvent.RETRYING.level]
        else:
            state, badge, title, description = greeting.state, greeting.badge, greeting.title, greeting.description
            pose, buttons, phase = greeting.mascot, greeting.buttons, greeting.phase
            tone, mark = RUN_BADGES.get(greeting.run_status, (GREETING_TONES.get(state, "neutral"), None))
        surface = QColor(0, 0, 0, 72) if (isDarkTheme() or evernight) else QColor(255, 255, 255, 235)
        self.pill.setPill(badge, tone, mark=mark, evernight=evernight, surface=surface)
        self.titleLabel.setFullText(title)
        self.descriptionLabel.setText(description)
        running = state == "running" and phase in PHASES
        self.phaseBox.setVisible(running)
        if running:
            self.phaseProgress.setPhase(phase, [tr(PHASE_NAMES[name]) for name in PHASES], evernight=evernight)
        self._setButtons(tuple(buttons))
        self.mascot.setVisible(show_mascot)
        try:
            pose = Mascot(pose)
        except ValueError:
            pose = Mascot.FULL
        self.mascot.setPose(pose, evernight=evernight)
        self._setBackground(background)
        self._placeOrnament()
        self.update()

    def _setBackground(self, path):
        path = path or ""
        if path == self._background_path:
            return
        self._background_path = path
        self._background = QImage(path) if path else QImage()
        self._cover = (QSize(), QImage())

    @staticmethod
    def _category(action, has_button):
        if action == "return_home":
            return "home"
        if action in LINK_ACTIONS:
            return "link" if has_button else "secondary"
        if action == "stop":
            return "danger"
        if action in SECONDARY_ACTIONS:
            return "secondary"
        return "primary"

    def _setButtons(self, buttons):
        key = (tuple((b.id, b.text, b.link, b.target) for b in buttons), self._evernight)
        if key == self._buttons_key:
            for widget in self._buttons:
                if isinstance(widget, LinkButton):
                    widget.refreshStyle()
            return
        self._buttons_key = key
        focus_index = next((index for index, widget in enumerate(self._buttons) if widget.hasFocus()), None)
        if focus_index is not None:
            # 隐藏焦点按钮会让 Qt 逐个聚焦后面的卡片，滚动区域也会跟着向下跳。
            self._buttons[focus_index].clearFocus()
        for widget in self._buttons:
            self.buttonLayout.removeWidget(widget)
            widget.hide()
            widget.deleteLater()
        self._buttons = []
        has_button = any(button.id not in LINK_ACTIONS and button.id != "return_home" for button in buttons)
        order = {"primary": 0, "danger": 0, "secondary": 1, "home": 2, "link": 3}
        for button in sorted(buttons, key=lambda b: order[self._category(b.id, has_button)]):
            widget = self._makeButton(button, self._category(button.id, has_button))
            widget.clicked.connect(lambda _=False, b=button, w=widget: self.actionTriggered.emit(b, w))
            self.buttonLayout.addWidget(widget)
            self._buttons.append(widget)
        self.buttonBox.setVisible(bool(self._buttons))
        if focus_index is not None and self._buttons:
            self._buttons[min(focus_index, len(self._buttons) - 1)].setFocus(Qt.FocusReason.OtherFocusReason)

    def _makeButton(self, button, category):
        parent = self.buttonBox
        if button.id in ("return_home", "restore_result"):
            return PushButton(FIF.LEFT_ARROW, button.text, parent)
        if category == "link":
            widget = LinkButton(button.text + " ›", parent, size=14)
            widget.setEvernight(self._evernight)
            widget.setFixedHeight(32)
            return widget
        if button.id == "choose_task":
            return DropDownPushButton(button.text, parent)
        if button.id == "start_all":
            return PushButton(FIF.PEOPLE, button.text, parent)
        if button.id == "toggle_pause":
            icon = FIF.PLAY if button.text == tr("继续任务") else FIF.PAUSE
            return PushButton(icon, button.text, parent)
        if category == "secondary":
            return PushButton(button.text, parent)
        if category == "danger":
            light, dark = tinted_button_qss(self._evernight)
            color = QColor(EVERNIGHT_RED if self._evernight else LIGHT.accent_ink)
            dark_color = QColor(EVERNIGHT_RED if self._evernight else DARK.accent_ink)
            widget = PushButton(FIF.CLOSE.colored(color, dark_color), button.text, parent)
            setCustomStyleSheet(widget, light, dark)
            return widget
        widget = PrimaryPushButton(ICONS.get(button.id, FIF.PLAY), button.text, parent)
        light, dark = primary_button_qss(self._evernight)
        setCustomStyleSheet(widget, light, dark)
        return widget

    # ---------- 长夜与彩蛋 ----------
    def setEvernightMode(self, active, animate=False):
        if animate and self.isVisible() and active != self._evernight:
            previous = self._surfaceImage()
            self._evernight = active
            self.crossfade.play(previous, self._clipPath())
            self.mascot.bounce()
        else:
            self.crossfade.finish()
            self._evernight = active
        self._syncThemeButton()
        self._placeOrnament()
        self.update()

    def _syncThemeButton(self):
        self.themeButton.setText(tr("界面主题"))
        self.themeButton.setEvernight(self._evernight)
        self.themeButton.setVisible(self._evernight and self._themeWanted and not self._themeUsed)

    def _onThemeClicked(self):
        self._themeUsed = True
        self._syncThemeButton()
        self.themeRequested.emit()

    def playLogoHint(self, source="logo"):
        if not self.mascot.isHidden():
            self.mascot.setOverride(Mascot.DIZZY)
        self.logoHint.play(source)

    def dismissLogoHint(self, *, keep_dizzy=False):
        self.logoHint.dismiss()
        self.mascot.setOverride(Mascot.DIZZY if keep_dizzy else None)

    # ---------- 布局与绘制 ----------
    def _hintRight(self):
        """提示文字的右端贴着小人左侧，像是她在说话；没有小人时居中。"""
        if not self.mascot.isHidden():
            return self.mascot.x() + self.mascot.imageRect().x() - 4
        return None

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.mascot.place()
        self._placeOrnament()

    def _fadeFrom(self):
        return min(self.width() * .46, 520)

    def _placeOrnament(self):
        holiday = current_holiday() if self._background.isNull() else None
        mode = self._mode() if holiday else None
        self.ornament.place(mode, self._fadeFrom(), holiday=holiday)

    def _mode(self):
        if self._evernight:
            return "evernight"
        return "dark" if isDarkTheme() else "light"

    def _clipPath(self):
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        return path

    def _coverImage(self):
        size = self.size()
        if self._cover[0] != size:
            image = self._background.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                            Qt.TransformationMode.SmoothTransformation)
            x = image.width() - size.width()
            y = max(0, (image.height() - size.height()) // 2)
            self._cover = (QSize(size), image.copy(x, y, size.width(), size.height()))
        return self._cover[1]

    def _paintSurface(self, painter, mode, holiday):
        rect = QRectF(self.rect())
        if not self._background.isNull():
            painter.drawImage(rect.topLeft(), self._coverImage())
            veil = QLinearGradient(rect.topLeft(), rect.topRight())
            base = QColor(255, 255, 255) if mode == "light" else QColor(24, 22, 30)
            veil.setColorAt(0.0, with_alpha(base, 0.88))
            veil.setColorAt(0.5, with_alpha(base, 0.62))
            veil.setColorAt(1.0, with_alpha(base, 0.05))
            painter.fillRect(rect, veil)
            return
        paint_background(painter, rect, mode)
        paint_star_track(painter, rect, mode, rect.right() - OVERVIEW_ANCHOR_RIGHT,
                         fade_from=self._fadeFrom(), track_height=GREETING_MIN_HEIGHT,
                         holiday=holiday)

    def _surfaceImage(self):
        size = self.size()
        ratio = self.devicePixelRatioF() or 1.0
        mode = self._mode()
        holiday = current_holiday() if self._background.isNull() else None
        key = (size, ratio, mode, self._background.cacheKey(), holiday)
        if self._surface_cache is not None and self._surface_cache[0] == key:
            return self._surface_cache[1]

        image = QImage(max(1, round(size.width() * ratio)), max(1, round(size.height() * ratio)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setClipPath(self._clipPath())
        self._paintSurface(painter, mode, holiday)
        painter.end()
        self._surface_cache = (key, image)
        return image

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(QPoint(0, 0), self._surfaceImage())
        painter.setPen(QPen(rgba(COLORS[self._mode()]["border"]), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(self._clipPath())
