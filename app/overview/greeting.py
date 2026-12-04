"""总览顶部的问候区：状态胶囊、标题、说明、运行阶段、操作按钮，右侧是 Q 版小人和星轨背景。"""
import math

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, \
    QVariantAnimation, Signal
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPainterPathStroker, QPen, \
    QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, DropDownPushButton, FluentIcon as FIF, PrimaryPushButton, PushButton, \
    isDarkTheme, setCustomStyleSheet

from app.common.mascot import Mascot, load_mascot, mascot_path
from app.components.image_crossfade import ImageCrossFade
from module.localization import tr
from module.overview.snapshot import PHASE_NAMES

from .star_track import COLORS, paint_background, paint_star_track, rgba
from .style import GREETING_TONES, accent, animations_enabled, primary_button_qss, tinted_button_qss, with_alpha
from .widgets import PHASES, ChipButton, ElidedTitleLabel, LinkButton, PhaseProgress, Pill

MASCOT_HEIGHT = 172
MASCOT_MAX_WIDTH = 236
GREETING_MIN_HEIGHT = 188
# 文字列沿用原有插画占位。绘制身高单独按发顶到鞋底计，单位为 Qt 逻辑像素。
OVERVIEW_SLOT_HEIGHT = 170
STANDING_HEIGHT = 232 / 1.5
SEATED_HEIGHT = 243 / 1.5
# 原图发顶所在行；撑伞图先裁掉伞尖上方的两行透明像素。
MARCH_CROWN = {Mascot.FULL: 2, Mascot.OK: 3, Mascot.LOST: 2, Mascot.WAVE: 3, Mascot.TYPING: 3, Mascot.DIZZY: 47}
EVERNIGHT_CROWN = {Mascot.FULL: 9, Mascot.OK: 19, Mascot.LOST: 19, Mascot.WAVE: 89, Mascot.TYPING: 20}
# 点小人的形变和安卓端首页一致：70 毫秒压到底，再由弹簧弹回。
SQUASH_WIDTH, SQUASH_HEIGHT = 0.14, 0.22
PRESS_MS, BOUNCE_MS = 70, 660
PRESS_CURVE = QEasingCurve(QEasingCurve.Type.BezierSpline)
PRESS_CURVE.addCubicBezierSegment(QPointF(0.4, 0.0), QPointF(0.2, 1.0), QPointF(1.0, 1.0))
SPRING_DAMPING, SPRING_STIFFNESS = 0.30, 700.0
SPRING_DECAY = SPRING_DAMPING * math.sqrt(SPRING_STIFFNESS)
SPRING_SPEED = math.sqrt(SPRING_STIFFNESS) * math.sqrt(1 - SPRING_DAMPING ** 2)
STRETCH = math.exp(-math.pi * SPRING_DECAY / SPRING_SPEED)  # 第一次弹起的幅度，相对压到底
LINK_ACTIONS = {"view_run", "view_reason"}
SECONDARY_ACTIONS = {"choose_task", "toggle_pause", "restore_result"}
ICONS = {"start_full": FIF.PLAY, "continue": FIF.PLAY, "retry_step": FIF.SYNC, "start_task": FIF.SYNC,
         "configure": FIF.SETTING, "view_result": FIF.DOCUMENT}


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
        self._layout_width = 0
        self._squash = self._squash_start = 0.0
        self.animation = QVariantAnimation(self)
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(float(BOUNCE_MS))
        self.animation.setDuration(BOUNCE_MS)
        self.animation.valueChanged.connect(self._advance)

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

    def _fitsUmbrella(self):
        return self._overview and self._evernight and self.pose() == Mascot.WAVE

    def _reload(self):
        pose = self.pose()
        ratio = self.devicePixelRatioF() or 1.0
        self._ratio = ratio
        height = MASCOT_HEIGHT
        if self._overview and pose != Mascot.TYPING:
            # 发顶在原图中的纵向比例；普通站姿的发顶贴近画布上沿。
            if pose == Mascot.DIZZY:
                crown = 0.092
            elif self._evernight:
                crown = {Mascot.WAVE: 0.178, Mascot.FULL: 0.018}.get(pose, 0.042)
            else:
                crown = 0.01
            target_height = round(OVERVIEW_SLOT_HEIGHT / (1 - crown))
            height = min(GREETING_MIN_HEIGHT - 3, max(MASCOT_HEIGHT, target_height))
        pixmap = load_mascot(pose, height, ratio, evernight=self._evernight, overview=self._overview)
        if not pixmap.isNull() and pixmap.width() / ratio > self._max_width:
            height = int(height * self._max_width / (pixmap.width() / ratio))
            pixmap = load_mascot(pose, height, ratio, evernight=self._evernight, overview=self._overview)
        self._layout_width = round(pixmap.width() / ratio)
        umbrella = self._fitsUmbrella()
        if self._overview and not pixmap.isNull():
            source = QPixmap(mascot_path(pose, evernight=self._evernight, overview=True))
            source = _trim_overview_art(source, pose, umbrella=umbrella)
            crowns = EVERNIGHT_CROWN if self._evernight and pose != Mascot.DIZZY else MARCH_CROWN
            span = source.height() - 1 - crowns.get(pose, 0)
            figure_height = SEATED_HEIGHT if pose == Mascot.TYPING else STANDING_HEIGHT
            art_height = figure_height * source.height() / span
            pixel_height = min(math.ceil(art_height * ratio), round(GREETING_MIN_HEIGHT * ratio))
            pixmap = source.scaledToHeight(pixel_height, Qt.SmoothTransformation)
            # 在当前屏幕缩放下再找一次鞋底，消除最后一行的半透明留白。
            pixmap = _trim_overview_art(pixmap, pose, umbrella=False)
            pixmap.setDevicePixelRatio(ratio)
        self._pixmap = pixmap
        # 压扁时变宽，弹起时变高，两侧和上方留出余量。
        if not umbrella:
            canvas_height = math.ceil(max(MASCOT_HEIGHT, self.imageSize().height()) * (1 + SQUASH_HEIGHT * STRETCH)) + 2
            self.setFixedSize(self.imageSize().width() + 2 * self._sideRoom(), canvas_height)
        self.update()
        self.imageChanged.emit()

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
        x = (self.width() - size.width()) // 2
        return QRect(QPoint(x, self.height() - self._bottom_margin - size.height()), size)

    def placeInCard(self, card_size):
        right = self._layout_width + 56
        if self._fitsUmbrella():
            self.setFixedSize(right, card_size.height())
            self.move(card_size.width() - right, 0)
        else:
            image = self.imageRect()
            self.move(card_size.width() - 32 - image.width() - image.x(), card_size.height() - self.height())
        return right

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
        sx, sy = 1 + SQUASH_WIDTH * self._squash, 1 - SQUASH_HEIGHT * self._squash
        if self._fitsUmbrella() and not self._pixmap.isNull():
            # 横向压扁时避开左侧控件，纵向回弹可以越过卡片上沿。
            sx = min(sx, self.width() / self._drawSize().width())
        return sx, sy

    def drawsAboveCard(self):
        floor = self.y() + self.height() - self._bottom_margin
        return self._drawSize().height() * self._scale()[1] > floor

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

    def paintArtwork(self, painter):
        if self._pixmap.isNull():
            return
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        size = self._drawSize() if self._overview else self.imageSize()
        sx, sy = self._scale()
        painter.translate(self.width() / 2, self.height() - self._bottom_margin)
        if self._overview:
            # 在 125%、150% 等缩放下，横幅底边可能落在半个物理像素上。
            transform = painter.deviceTransform()
            y = transform.dy()
            painter.translate(0, (math.floor(y + 0.5) - y) / transform.m22())
        painter.scale(sx, sy)
        painter.drawPixmap(QPointF(-size.width() / 2, -size.height()), self._pixmap)


class LogoHint(QLabel):
    """连点 LOGO 或总览小人时的提示，从小人左侧往上飘（沿用旧主页横幅上的写法）。"""

    def __init__(self, parent, anchor):
        super().__init__(parent)
        self._anchor = anchor
        self._source = "logo"
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet('color: #ff91c1; font-family: "Sans Serif Collection", "Microsoft YaHei UI", '
                           '"PingFang SC", "Noto Sans CJK SC", sans-serif; font-size: 18px; font-weight: 600;')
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
        self.mascot = MascotWidget(self, overview=True)
        self.mascot.clicked.connect(self.mascotClicked)
        self.crossfade = ImageCrossFade(self)
        self.logoHint = LogoHint(self, self._hintRight)
        self.logoHint.animation.finished.connect(lambda: self.mascot.setOverride(None))

        self.vBox = QVBoxLayout(self)
        self.vBox.setContentsMargins(28, 20, 28, 20)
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
        self.mascot.imageChanged.connect(self._relayout)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(lambda pos: self.menuRequested.emit(self.mapToGlobal(pos)))

    # ---------- 数据 ----------
    def render(self, greeting, *, show_mascot=True, background="", evernight=False, theme_button=True):
        self._evernight = evernight
        self._themeWanted = theme_button
        self._syncThemeButton()
        if greeting is None:
            state, badge, title, description, pose, buttons, phase = (
                "ready", tr("总览"), tr("暂时读不到运行状态"), tr("稍后会自动重试。"), "chibi_full", (), None)
        else:
            state, badge, title, description = greeting.state, greeting.badge, greeting.title, greeting.description
            pose, buttons, phase = greeting.mascot, greeting.buttons, greeting.phase
        surface = QColor(0, 0, 0, 72) if (isDarkTheme() or evernight) else QColor(255, 255, 255, 235)
        self.pill.setPill(badge, GREETING_TONES.get(state, "neutral"), evernight=evernight, surface=surface)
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
        self._relayout()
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
            color = QColor("#ba3032" if self._evernight else "#c93a76")
            dark_color = QColor("#e0656d" if self._evernight else "#f5a3c7")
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

    def _mascotCenter(self):
        if not self.mascot.isHidden():
            return self.mascot.x() + self.mascot.width() / 2
        return self.width() - 150

    def _relayout(self):
        right = self.mascot.placeInCard(self.size()) if not self.mascot.isHidden() else 28
        if self.vBox.contentsMargins().right() != right:
            self.vBox.setContentsMargins(28, 20, right, 20)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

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
            x = max(0, (image.width() - size.width()) // 2)
            y = max(0, (image.height() - size.height()) // 2)
            self._cover = (QSize(size), image.copy(x, y, size.width(), size.height()))
        return self._cover[1]

    def _paintSurface(self, painter, mode, mascot_center):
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
        paint_star_track(painter, rect, mode, mascot_center, fade_from=min(rect.width() * 0.46, 520))

    def _surfaceImage(self):
        size = self.size()
        ratio = self.devicePixelRatioF() or 1.0
        mode = self._mode()
        mascot_center = self._mascotCenter() if self._background.isNull() else None
        key = (size, ratio, mode, self._background.cacheKey(), mascot_center)
        if self._surface_cache is not None and self._surface_cache[0] == key:
            return self._surface_cache[1]

        image = QImage(max(1, round(size.width() * ratio)), max(1, round(size.height() * ratio)),
                       QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setClipPath(self._clipPath())
        self._paintSurface(painter, mode, mascot_center)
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
