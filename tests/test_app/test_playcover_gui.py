"""设置页的 PlayCover 卡片：macOS 运行方式选择和环境检查。环境用假对象。"""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from app.content import backend
from app.tools.adb_service import FAIL, PASS, SKIP, WARN, CheckResult
from module.localization import tr


@pytest.fixture
def mac_chooser(qtbot, monkeypatch):
    from app.pages import run_mode
    original = backend.options
    connection = SimpleNamespace(control_backend="local", ui_profile="pc_1080", error=None)
    monkeypatch.setattr(backend, "options", lambda: original("darwin"))
    monkeypatch.setattr(backend, "current", lambda config=None: connection)
    monkeypatch.setattr(run_mode, "in_desktop_twin", lambda: False)

    def make(apple=True):
        monkeypatch.setattr(backend, "supported_platform", lambda: apple)
        chooser = run_mode.RunModeChooser(SimpleNamespace())
        qtbot.addWidget(chooser)
        return chooser, connection
    return make


def test_mac_chooser_keeps_playcover_and_explains_local_client(mac_chooser):
    chooser, connection = mac_chooser()
    assert list(chooser.cards) == ["playcover", "cloud", "adb", "netease"]
    # 沿用旧配置（本地客户端）时所有卡片都不选中，并说明原因。
    assert not any(card.isSelected() for card in chooser.cards.values())
    assert not chooser.errorLabel.isHidden() and "本地客户端" in chooser.errorLabel.text()
    assert [pill.text() for pill in chooser.cards["playcover"].tags] == [tr("实验性"), tr("仅 Apple Silicon")]
    connection.control_backend, connection.ui_profile = "playcover", "touch_720"
    chooser.refresh()
    assert chooser.cards["playcover"].isSelected() and chooser.errorLabel.isHidden()


def test_intel_mac_greys_out_playcover(mac_chooser, monkeypatch, qtbot):
    chooser, _ = mac_chooser(apple=False)
    card = chooser.cards["playcover"]
    assert not card.option.available and card.graphicsEffect() is not None
    assert card.toolTip() == tr("PlayCover 运行方式仅支持 Apple Silicon 芯片的 Mac")
    switched = []
    monkeypatch.setattr(backend, "switch_backend", lambda _window, value: switched.append(value))
    qtbot.mouseClick(card, Qt.MouseButton.LeftButton)
    qtbot.mouseClick(chooser.cards["cloud"], Qt.MouseButton.LeftButton)
    assert switched == ["cloud"]


def test_environment_card_shows_each_result_and_summary(qtbot):
    from app.card.playcover_setting_cards import PlayCoverEnvironmentCard

    def checks(report):
        report(CheckResult("chip", PASS, "Apple Silicon"))
        report(CheckResult("playcover", PASS, "已安装"))
        report(CheckResult("game", PASS, "国服"))
        report(CheckResult("maatools", PASS, "已开启，端口 1717"))
        report(CheckResult("connection", WARN, "已连接", "游戏窗口已最小化"))

    card = PlayCoverEnvironmentCard(run_checks=checks)
    qtbot.addWidget(card)
    assert list(card.rows) == ["chip", "playcover", "game", "maatools", "connection"]
    card.start()
    qtbot.waitUntil(lambda: card.checkButton.text() == tr("重新检查"), timeout=5000)
    assert card.card.contentLabel.text() == tr("可以运行，有 {count} 项需要留意").format(count=1)
    row = card.rows["connection"]
    assert row.detail.text() == "已连接" and row.guide.text() == "游戏窗口已最小化" and not row.guide.isHidden()


def test_environment_card_counts_skipped_items_after_a_failure(qtbot):
    from app.card.playcover_setting_cards import PlayCoverEnvironmentCard

    def checks(report):
        report(CheckResult("chip", FAIL, "Intel"))
        for key in ("playcover", "game", "maatools", "connection"):
            report(CheckResult(key, SKIP, "没检查"))

    card = PlayCoverEnvironmentCard(run_checks=checks, blocker=lambda: False)
    qtbot.addWidget(card)
    with qtbot.waitSignal(card.checkFinished) as finished:
        card.start()
    assert finished.args == [False]
    assert card.card.contentLabel.text() == tr("有 {count} 项没有通过，请按提示处理后重新检查").format(count=5)


def test_environment_card_waits_for_running_task(qtbot):
    from app.card.playcover_setting_cards import PlayCoverEnvironmentCard
    calls = []
    card = PlayCoverEnvironmentCard(run_checks=calls.append, blocker=lambda: True)
    qtbot.addWidget(card)
    card.checkButton.click()
    assert not card.isBusy() and calls == []


@pytest.mark.parametrize("mode,name", [("playcover", "PlayCover"), ("netease", "网易云游戏")])
def test_account_card_displays_backend_name(mode, name):
    from app.content.account_model import AccountModel
    model = SimpleNamespace(
        config=SimpleNamespace(control_backend=mode, cloud_game_enable=False),
        editing=lambda: None,
        _logged=None,
    )
    assert AccountModel.card(model) == (0, tr("开拓者"), tr(name), "")
