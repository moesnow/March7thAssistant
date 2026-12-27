import re
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtWidgets import QWidget
from qfluentwidgets import qconfig, setThemeColor

from app.common.accent import EVERNIGHT_RED, MARCH7TH_PINK
from app.common.mascot import Mascot, load_mascot, mascot_path
from app.overview.greeting import HomeMascot, SQUASH_WIDTH
from app.pages.common import is_evernight
from app.setup.rail import StepRail
from assets.scripts.prepare_mascot import EVERNIGHT, POSES, prepare
from module.overview.samples import sample_snapshot


def test_all_assets():
    directory = Path(mascot_path(Mascot.FULL)).parent
    names = {p.stem for p in directory.glob("*.webp")}
    readme = (directory / "README.md").read_text(encoding="utf-8")
    assert names == {m.value for m in Mascot} == set(POSES.values()) == set(re.findall(r"(chibi_\w+)\.webp", readme))
    assert len(names) == 16
    assert b"webp" in [bytes(fmt) for fmt in QImageReader.supportedImageFormats()]
    assert sum(p.stat().st_size for p in directory.glob("*.webp")) < 1_200_000
    for pose in Mascot:
        img = QImage(mascot_path(pose))
        assert img.hasAlphaChannel() and max(img.width(), img.height()) == 512


def test_evernight_assets():
    directory = Path(mascot_path(Mascot.FULL)).parent / "evernight"
    assert {p.stem for p in directory.glob("*.webp")} == {POSES[name] for name in EVERNIGHT}
    assert sum(p.stat().st_size for p in directory.glob("*.webp")) < 75_000 * len(EVERNIGHT)
    for asset in directory.rglob("*.webp"):
        image = QImage(str(asset))
        assert image.hasAlphaChannel() and max(image.width(), image.height()) == 512
    for state in ("ready", "running", "completed", "failed", "setup", "stopped"):
        pose = Mascot(sample_snapshot(state).greeting.mascot)
        path = Path(mascot_path(pose, evernight=True, overview=True))
        if state == "setup":
            assert path.parent == directory / "overview"
            assert Path(mascot_path(pose, evernight=True)).parent == directory
        else:
            assert path.parent == directory
        regular = Path(mascot_path(pose, overview=True))
        if state == "setup":
            assert regular == directory.parent / "overview" / "chibi_ok.webp"
            assert Path(mascot_path(pose)) == directory.parent / "chibi_ok.webp"
            full_body = QImage(str(regular))
            assert full_body.hasAlphaChannel() and 0 < full_body.width() < full_body.height() == 512
        else:
            assert regular == Path(mascot_path(pose))


def test_same_default_art_uses_same_evernight_art():
    root = Path(mascot_path(Mascot.FULL)).parent
    for pose in Mascot:
        for overview in (False, True):
            regular = Path(mascot_path(pose, overview=overview))
            themed = root / "evernight" / regular.relative_to(root)
            expected = themed if themed.is_file() else regular
            assert Path(mascot_path(pose, evernight=True, overview=overview)) == expected


def test_empty_pages_use_a_bust_and_overview_uses_a_full_figure():
    for evernight in (False, True):
        bust = QImage(mascot_path(Mascot.OK, evernight=evernight))
        overview = QImage(mascot_path(Mascot.OK, evernight=evernight, overview=True))
        assert bust.width() > bust.height() > 0
        assert overview.height() > overview.width() > 0


def test_setup_rail_keeps_march7th_in_evernight(qtbot):
    color = qconfig.get(qconfig.themeColor)
    setThemeColor(EVERNIGHT_RED, save=False)
    try:
        rail = StepRail(5)
        qtbot.addWidget(rail)
        for pose in Mascot:
            rail.setPose(pose)
            assert is_evernight() and rail.mascot.pose() is pose and not rail.mascot._evernight
            assert rail.mascot.imageRect().width() * (1 + SQUASH_WIDTH) <= rail.width()
    finally:
        setThemeColor(color, save=False)


def test_evernight_partial_and_cache(tmp_path, monkeypatch, qapp, christmas_day):
    source = tmp_path / "source"
    source.mkdir()
    original = Image.new("RGBA", (620, 690))
    original.paste((255, 70, 80, 255), (8, 10, 412, 610))
    original.save(source / "长夜月_全身站立.png")
    monkeypatch.chdir(tmp_path)
    dest = Path(mascot_path(Mascot.FULL)).parent
    assert mascot_path(Mascot.FULL, evernight=True) == mascot_path(Mascot.FULL)
    prepare(source, dest, evernight=True)
    path = Path(mascot_path(Mascot.FULL, evernight=True))
    assert path.parent == dest / "evernight"
    first = path.read_bytes()
    prepare(source, dest, evernight=True)
    assert path.read_bytes() == first
    assert mascot_path(Mascot.OK, evernight=True) == mascot_path(Mascot.OK)
    pix = load_mascot(Mascot.FULL, 120, 1.5, evernight=True)
    assert pix.height() == 180 and pix.devicePixelRatio() == 1.5
    assert load_mascot(Mascot.FULL, 120, 1.5, evernight=True).cacheKey() == pix.cacheKey()
    # 这个临时资源目录里只有人偶。缺少帽子时应直接返回日常插画。
    christmas_day(24)
    assert load_mascot(Mascot.FULL, 120, 1.5, evernight=True).toImage() == pix.toImage()


def test_christmas_hats_cover_every_asset_without_changing_label_size(qapp, christmas_day):
    def pictures():
        return {
            mascot_path(pose, evernight=night, overview=overview):
                load_mascot(pose, 128, 1.5, evernight=night, overview=overview)
            for night in (False, True) for overview in (False, True) for pose in Mascot
        }

    normal = pictures()
    directory = Path(mascot_path(Mascot.FULL)).parent
    assert {Path(path) for path in normal} == set(directory.rglob("*.webp"))
    christmas_day(24)
    for path, dressed in pictures().items():
        original = normal[path]
        assert dressed.size() == original.size() and dressed.devicePixelRatio() == 1.5
        assert dressed.toImage() != original.toImage(), path
    # 长夜没有对应的眩晕图，继续用三月七的帽子和插画。
    assert load_mascot(Mascot.DIZZY, 128, 1.5, evernight=True).cacheKey() == (
        load_mascot(Mascot.DIZZY, 128, 1.5).cacheKey())
    christmas_day(28)
    for path, restored in pictures().items():
        assert restored.toImage() == normal[path].toImage()


def test_headwear_uses_actual_art_and_caches_each_variant(qapp, monkeypatch):
    from app.common import mascot
    from utils.holiday import HolidayKey

    selected = []
    load = mascot.holiday_image

    def record(key, role, selector):
        selected.append((key, role, selector))
        return load(key, role, selector)

    monkeypatch.setattr(mascot, "holiday_image", record)
    monkeypatch.setattr(mascot, "current_holiday_key", lambda: active)
    for variant in ("first", "second"):
        active = HolidayKey("christmas", variant)
        for pose, selector in ((Mascot.FULL, "evernight"), (Mascot.DIZZY, "default"),
                               (Mascot.CLOUD, "default"), (Mascot.VIEWFINDER, "default")):
            pixmap = load_mascot(pose, 120, evernight=True)
            assert not pixmap.isNull()
            assert load_mascot(pose, 120, evernight=True).cacheKey() == pixmap.cacheKey()
            assert selected == [(active, "headwear", selector)]
            selected.clear()


def test_home_mascot_hat_keeps_feet_and_drag_position(qtbot, christmas_day):
    card = QWidget()
    qtbot.addWidget(card)
    card.resize(760, 188)
    mascot = HomeMascot(card)
    for night in (False, True):
        for pose in (Mascot.FULL, Mascot.LOST, Mascot.WAVE, Mascot.OK, Mascot.TYPING, Mascot.DIZZY):
            mascot.setPose(pose, evernight=night)
            mascot.place(QPoint(390, card.height()))
            foot = mascot.imageRect().translated(mascot.pos()).bottomLeft()
            normal = mascot._pixmap.toImage()
            outline = mascot.mask()
            christmas_day(24)
            dressed = mascot._pixmap.toImage()
            assert normal != dressed
            assert mascot.imageRect().translated(mascot.pos()).bottomLeft() == foot
            assert card.rect().contains(mascot.imageRect().translated(mascot.pos()))
            assert mascot.mask() != outline and not mascot.mask().contains(QPoint())
            # 圣诞帽在鞋底测量和缩放后合成，人物下半身应逐像素一致。
            height = normal.height() // 2
            assert dressed.copy(0, dressed.height() - height, dressed.width(), height) == (
                normal.copy(0, normal.height() - height, normal.width(), height))
            christmas_day(28)
            assert mascot._pixmap.toImage() == normal and mascot.mask() == outline


@pytest.mark.parametrize("color", [MARCH7TH_PINK, EVERNIGHT_RED])
def test_non_home_artwork_uses_current_date_on_repaint(qtbot, christmas_day, monkeypatch, color):
    from app.common import christmas
    from app.components.update_banner import UpdateBanner
    from app.help.search import EmptyState
    from app.help.side import SupportCard
    from app.toolbox.cards import ArtPanel

    previous = qconfig.get(qconfig.themeColor)
    setThemeColor(color, save=False)
    try:
        for widget, width, height in ((SupportCard(), 202, 104), (EmptyState(), 400, 340),
                                      (UpdateBanner("更新"), 460, 116), (ArtPanel(Mascot.CAMERA), 220, 140)):
            qtbot.addWidget(widget)
            widget.resize(width, height)
            normal = widget.grab().toImage()
            # 休眠唤醒后可能先重绘，随后才收到跨日通知。
            monkeypatch.setattr(christmas, "_local_now", lambda: datetime(2026, 12, 24))
            dressed = widget.grab().toImage()
            assert dressed != normal, type(widget).__name__
            christmas_day(24)
            assert widget.grab().toImage() == dressed
            christmas_day(28)
            assert widget.grab().toImage() == normal
    finally:
        setThemeColor(previous, save=False)
