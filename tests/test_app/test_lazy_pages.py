"""页面按需构建：启动时只建总览，其余页面在首次访问或点开时才构造。"""
import sys
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QProcess
from PySide6.QtWidgets import QApplication

from tests.test_app.test_language_switch import window, switch_language


def test_startup_builds_only_overview(window):
    """启动后不为用户看不到的页面付构建成本。"""
    assert window.homeInterface is not None
    built = set(window._pages)
    for name in ("taskInterface", "specialInterface", "settingInterface", "warpInterface", "toolsInterface",
                 "workflowInterface", "helpInterface"):
        assert name not in built, f"{name} 不应该在启动时构建"
        # 占位页占住堆栈与导航位置，导航项已经存在。
        assert name in window._page_slots
        assert window.navigationInterface.widget(name) is not None


def test_navigation_builds_page_in_place(window):
    """点开页面后真实控件顶替占位页，堆栈数量与导航高亮都不变。"""
    window.stackedWidget.setAnimationEnabled(False)
    count = window.stackedWidget.count()
    assert count == 10

    task = window.taskInterface
    assert window._pages["taskInterface"] is task
    assert "taskInterface" not in window._page_slots
    assert window.stackedWidget.indexOf(task) >= 0
    assert window.stackedWidget.count() == count

    window.openPage("taskInterface")
    assert window.stackedWidget.currentWidget() is task
    # 只构建被点开的那一页，其它页面仍然等着。
    assert "settingInterface" not in window._pages


def test_background_page_creation_preserves_navigation_animation(window, qtbot):
    window.stackedWidget.setAnimationEnabled(True)
    window.openPage('helpInterface')
    help_page = window.helpInterface
    view = window.stackedWidget.view
    assert window._navigation_animation_running
    help_index = view.indexOf(help_page)
    window.ensurePage('toolsInterface')
    assert view.indexOf(help_page) == help_index
    qtbot.waitUntil(lambda: not window._navigation_animation_running, timeout=2000)
    assert view.currentWidget() is help_page
    assert all(info.widget is view.widget(i) for i, info in enumerate(view.aniInfos))


def test_failed_build_can_retry(window, monkeypatch):
    """构造失败不能把页面变成死键：构建器要保留，下次访问仍能重试。"""
    from app.help_interface import HelpInterface

    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("构造失败")

    monkeypatch.setitem(window._page_builders, "helpInterface", broken)
    with pytest.raises(RuntimeError):
        window.ensurePage("helpInterface")
    assert "helpInterface" in window._page_builders, "失败后必须保留构建器"

    with pytest.raises(RuntimeError):
        window.ensurePage("helpInterface")
    assert len(calls) == 2, "第二次访问应当再次尝试构造"

    monkeypatch.setitem(window._page_builders, "helpInterface", lambda: HelpInterface(window))
    page = window.ensurePage("helpInterface")
    assert window._pages["helpInterface"] is page
    assert "helpInterface" not in window._page_builders


def test_remembered_autoplot_restores_without_opening_toolbox(window, monkeypatch):
    from app import main_window, tools_interface
    values = {'autoplot_remember_enable': True, 'autoplot_enable': True}
    original_get = main_window.cfg.get_value
    monkeypatch.setattr(main_window.cfg, 'get_value', lambda key, default=None: values.get(key, original_get(key, default)))
    monkeypatch.setattr(main_window.sys, 'platform', 'win32')
    starts = []
    monkeypatch.setattr(tools_interface.tool, 'start', lambda name: starts.append(name))
    monkeypatch.setattr(tools_interface.tool, 'update_plot_options', lambda options: None)

    window._restoreAutoPlot()
    assert starts == ['plot']
    assert window.builtPage('toolsInterface') is not None
    window._restoreAutoPlot()
    assert starts == ['plot']


def test_startup_schedules_remembered_autoplot(window, monkeypatch, qtbot):
    from app import main_window

    original_get = main_window.cfg.get_value
    values = {'autoplot_remember_enable': True, 'autoplot_enable': True}
    monkeypatch.setattr(main_window.cfg, 'get_value', lambda key, default=None: values.get(key, original_get(key, default)))
    monkeypatch.setattr(main_window.sys, 'platform', 'win32')
    calls = []
    monkeypatch.setattr(window, '_restoreAutoPlot', lambda: calls.append(True))
    monkeypatch.setattr(window, 'startup_task', None)
    monkeypatch.setattr(window, 'start_minimized_to_tray', True)
    window._finishStartup()
    qtbot.waitUntil(lambda: bool(calls), timeout=1000)
    assert calls == [True]


@pytest.mark.parametrize('window', [{'control_backend': 'local', 'ui_profile': 'pc_1080'}], indirect=True)
@pytest.mark.parametrize('source,task_id,rotate', [
    ('startup', 'main', False), ('startup', 'daily', False), ('startup', 'main', True),
    ('external', 'power', False), ('manual', 'main', False),
    ('full', 'main', False), ('overview', 'power', False), ('shortcut', 'daily', False),
    ('tools', 'screen_test', False), ('tools', 'character_export', False),
    ('tools', 'redemption', False), ('special', 'kitchen', False), ('special', 'dreamland', False),
    pytest.param('tools', 'mobileui_update', False,
                 marks=pytest.mark.skipif(sys.platform != 'win32', reason='触屏模式入口仅支持 Windows')),
    ('notify', 'notify', False),
])
def test_task_launch_signal_reaches_process_with_metadata(window, monkeypatch, qtbot, tmp_path, source, task_id, rotate):
    """走各个启动入口和真实 Qt 信号，只拦截最终的子进程启动。"""
    from module.config import cfg
    from tasks.base.tasks import start_task

    controller = window.runController
    launch = Mock(wraps=controller.startTask)
    process_start = Mock()
    monkeypatch.setattr(controller, 'startTask', launch)
    monkeypatch.setattr(window.accountModel, 'active', lambda: rotate)
    monkeypatch.setattr(QProcess, 'start', process_start)

    if source == 'external':
        window.handle_external_activate(task=task_id)
        qtbot.waitUntil(lambda: launch.called, timeout=1000)
    elif source == 'startup':
        window.startup_task = task_id
        window._executeStartupTask()
    elif source == 'manual':
        start_task(task_id)
    elif source == 'full':
        window.startFullTask()
    elif source == 'overview':
        assert window.homeInterface.model.start_task(task_id)
    elif source == 'shortcut':
        assert window.homeInterface.model.launch_shortcut(task_id)
    elif source == 'notify':
        window.settingInterface.pages['notify'].host.testNotifyCard.button.click()
    elif source == 'special':
        window.specialInterface.pages[task_id].header.runButton.click()
    elif source == 'tools':
        if task_id == 'redemption':
            from app.card.messagebox_custom import MessageBoxEditCode
            cfg.config['redemption_code'] = ['TESTCODE']
            monkeypatch.setattr(MessageBoxEditCode, 'exec', lambda _: True)
        elif task_id == 'mobileui_update':
            game_path = tmp_path / 'game.exe'
            game_path.touch()
            cfg.config.update(game_path=str(game_path), genshin_starRail_fps_unlocker_allow=True,
                              genshin_starRail_fps_unlocker_path=str(tmp_path / 'missing-unlocker'))
        page = window.toolsInterface
        card = {'screen_test': page.screenTestCard, 'character_export': page.characterExportCard,
                'redemption': page.redemptionCodeCard, 'mobileui_update': page.cloudTouchCard}[task_id]
        card.button.click()

    startup = source in ('startup', 'external')
    payload = ({'program': 'self', 'args': task_id, 'trigger': 'startup', 'account': 'all'}
               if startup else task_id)
    launch.assert_called_once_with(payload)
    process_start.assert_called_once()
    arguments = process_start.call_args.args[1]
    assert task_id in arguments
    assert ('--startup-task' in arguments) == startup
    assert ('--account' in arguments) == rotate
    if rotate:
        assert arguments[arguments.index('--account') + 1] == 'all'
    assert controller.current_task == task_id
    assert not any('当前后端不支持' in entry.text for entry in controller.log_entries())


def test_lazy_pages_stay_enabled_during_desktop_twin(window):
    window._desktop_twin_hosting = True
    help_page = window.ensurePage('helpInterface')
    task_page = window.ensurePage('taskInterface')
    assert help_page.isEnabled()
    assert task_page.isEnabled()


def test_language_switch_keeps_visited_category_state(window, qtbot):
    """切语言后，已访问但非当前分类的滚动位置与展开状态要保留。"""
    setting = window.settingInterface
    window.stackedWidget.setAnimationEnabled(False)
    scene = setting.pages["game"]
    setting.showCategory("game")
    scene.verticalScrollBar().setValue(80)
    setting.showCategory("advanced")

    switch_language(qtbot, window, "en_US")
    refreshed = window.settingInterface
    assert refreshed is not setting
    game = refreshed.pages["game"]
    assert game.verticalScrollBar().value() == 80


def test_accounts_switch_avoids_stacked_repolish(window, monkeypatch):
    """切到账号页不应触发 stackedWidget 全树样式重算。"""
    assert window.accountsInterface.property("isStackedTransparent") is False
    set_style = Mock(wraps=window.stackedWidget.setStyle)
    monkeypatch.setattr(window.stackedWidget, "setStyle", set_style)
    window.switchTo(window.accountsInterface)
    assert window.stackedWidget.currentWidget() is window.accountsInterface
    set_style.assert_not_called()


def test_settings_state_reuses_loaded_defaults(monkeypatch):
    """settings_state 优先复用 Config 启动时载入的默认配置，不再二次解析 YAML。"""
    from app.content import settings_state
    from module.config import cfg
    from module.settings_registry import find_setting

    monkeypatch.setattr(settings_state, "_defaults", Mock(side_effect=AssertionError("不应重新解析 YAML")))
    item = find_setting("ui_theme")
    values = settings_state.defaults_for(item, cfg)
    assert values == {"ui_theme": cfg._account_defaults["ui_theme"]}
    assert isinstance(settings_state.is_modified(item, cfg), bool)


def test_switch_animation_disabled_by_default(window):
    """默认关闭一级切页弹入动画，切页即时呈现。"""
    assert not window.stackedWidget.isAnimationEnabled()


def test_idle_prewarm_builds_pages_and_preserves_changelog_badge(window, monkeypatch):
    """空闲预热会逐片构建页面和子分类，但不会清除帮助页的更新日志未读徽章。"""
    window._prewarm_timer.stop()
    assert "taskInterface" not in window._pages

    # 按优先顺序单步推进直到顶层页面全部就绪
    for _ in range(15):
        window._runPrewarmStep()
        if all(name in window._pages for name in window.PREWARM_PAGE_ORDER):
            break
    assert all(name in window._pages for name in window.PREWARM_PAGE_ORDER)

    # 帮助页默认文档和其余文档都能通过预热建好，且不把更新日志标成已读。
    help_page = window.builtPage("helpInterface")
    mark_seen = Mock(wraps=help_page.badge.mark_seen)
    monkeypatch.setattr(help_page.badge, "mark_seen", mark_seen)
    help_page.prewarmDocument("Changelog")
    assert "Changelog" in help_page.pages
    assert help_page.current is None
    mark_seen.assert_not_called()


def test_idle_prewarm_prioritizes_current_page_and_pauses_when_busy(window):
    """停留在设置页时优先预热该页剩余分类；弹出模态框、桌面分身接管或隐藏时暂停。"""
    from PySide6.QtWidgets import QDialog

    window._prewarm_timer.stop()
    window.openPage("settingInterface")
    setting = window.settingInterface
    before = set(setting.pages.built())
    window._runPrewarmStep()
    after = set(setting.pages.built())
    assert len(after) == len(before) + 1

    dialog = QDialog(window)
    dialog.setModal(True)
    dialog.show()
    try:
        assert window._canPrewarm() == "defer"
    finally:
        dialog.close()

    window._desktop_twin_hosting = True
    assert window._canPrewarm() == "ready"
    window._desktop_twin_hosting = False

    window.hide()
    assert not window._prewarm_timer.isActive()
    assert window._canPrewarm() == "stop"


def test_idle_prewarm_isolates_failures_without_infinite_retry(window, monkeypatch):
    """单页预热失败时记录跳过，不拖垮其它页也不死循环，且保留手动点击重试机会。"""
    window._prewarm_timer.stop()
    calls = []

    def broken():
        calls.append(1)
        raise RuntimeError("prewarm failure")

    monkeypatch.setitem(window._page_builders, "taskInterface", broken)
    window._runPrewarmStep()
    assert calls == [1]
    assert "taskInterface" in window._prewarm_failed
    assert "taskInterface" in window._page_builders
    # 下一步应跳过失败项，继续预热后续页面。
    window._runPrewarmStep()
    assert calls == [1]
    assert "settingInterface" in window._pages


@pytest.fixture
def _no_auto_prewarm(monkeypatch):
    """避免慢速环境下 window fixture 等待期间自动预热提前构造页面。"""
    from app.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_schedulePrewarm", lambda *a, **k: None)


def test_backend_switch_skips_unbuilt_pages_and_avoids_spurious_rebuild(_no_auto_prewarm, window, monkeypatch):
    """单账号切换运行方式不应提前构造未打开页面，也不应触发账号绑定重建。"""
    from app import main_window as module
    from app.content import backend
    from module.config import cfg

    window._prewarm_timer.stop()
    window.stackedWidget.setAnimationEnabled(False)
    monkeypatch.setattr(module.auto, "reload_connection", Mock())
    monkeypatch.setattr(module.screen, "reload_profile", Mock())
    # 恢复可写内存配置（不落盘），以便 backend.switch_backend 真正切换控制后端。
    monkeypatch.setattr(cfg, "set_values", lambda values: cfg.config.update(values))

    binding_events = Mock()
    window.accountModel.bindingChanged.connect(binding_events)

    # 1. 仅打开设置页，其余页面尚未构建：切换运行方式不得强制构建 taskInterface / specialInterface / toolsInterface
    window.openPage("settingInterface")
    assert window.builtPage("taskInterface") is None
    assert window.builtPage("specialInterface") is None
    assert window.builtPage("toolsInterface") is None

    assert backend.switch_backend(window, "cloud") is True
    assert backend.switch_backend(window, "adb") is True
    assert window.builtPage("taskInterface") is None
    assert window.builtPage("specialInterface") is None
    assert window.builtPage("toolsInterface") is None
    binding_events.assert_not_called()

    # 2. 即使任务页和专项页已构建，单账号下切换运行方式也不会触发 rebuild
    task = window.ensurePage("taskInterface")
    special = window.ensurePage("specialInterface")
    task_rebuild = Mock(wraps=task.rebuild)
    special_rebuild = Mock(wraps=special.rebuild)
    monkeypatch.setattr(task, "rebuild", task_rebuild)
    monkeypatch.setattr(special, "rebuild", special_rebuild)

    assert backend.switch_backend(window, "cloud") is True
    binding_events.assert_not_called()
    task_rebuild.assert_not_called()
    special_rebuild.assert_not_called()


def test_task_and_special_rebuild_only_builds_current_subpage_and_defers_rest(window, qtbot):
    """全量预热后触发 rebuild 时只同步重建当前子页，其余子页按需延迟恢复状态。"""
    window._prewarm_timer.stop()
    window.stackedWidget.setAnimationEnabled(False)

    # 1. TaskInterface：预建全部子任务页并折叠非当前任务的可折叠分组、设置滚动位置
    task = window.ensurePage("taskInterface")
    for task_id in list(task.pages):
        task.ensurePage(task_id)
    assert len(task.pages.built()) == len(task.pages)

    other_id = next(tid for tid in task.pages if tid != "power")
    other_page = task.pages[other_id]
    collapsible_key = next((k for k, v in other_page.views.items() if v.header is not None), None)
    if collapsible_key is not None:
        initial_expanded = other_page.views[collapsible_key].isExpanded()
        other_page.views[collapsible_key].setExpanded(not initial_expanded)

    task.showTask("power")
    task.rebuild(account_changed=True)

    # 重建后仅立即构造当前选中的 power 子页，其余子页交回懒加载/预热
    assert set(task.pages.built()) == {"power"}
    assert task.currentTask() == "power"

    # 访问其它子页时自动按需构建并恢复之前的分组展开状态
    rebuilt_other = task.ensurePage(other_id)
    assert other_id in task.pages.built()
    if collapsible_key is not None:
        assert rebuilt_other.views[collapsible_key].isExpanded() is (not initial_expanded)

    # 2. SpecialInterface：同理，rebuild 只同步构建当前选中的专项子页
    special = window.ensurePage("specialInterface")
    for sid in list(special.pages):
        special.ensurePage(sid)
    assert len(special.pages.built()) == len(special.pages)
    target_special = list(special.pages)[-1]
    special.showTask(target_special)
    special.rebuild(account_changed=True)
    assert set(special.pages.built()) == {target_special}
    assert special.currentTask() == target_special

