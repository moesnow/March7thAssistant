"""使用临时账号、真实运行文件和无游戏的 Qt 主线程检查三个模型。"""
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import errno
import logging
import os
import sys

import pytest
from PySide6.QtWidgets import QWidget

from module.overview.run_log import LogParser, read_log
from module.accounts.files import write_yaml
from utils import paths, runs
from utils.pause import _atomic_write_json, _read_json

A, B = "100000789", "100000456"


def test_console_and_history_share_incremental_parser(tmp_path):
    text = ("\x1b[36m2026-11-22 14:03:04,105 | DEBUG | 识别\x1b[0m\n+-------+\n| 账 号 |\n+-------+\n"
            "14:04:05 | CRITICAL | 失败\nTraceback\n    stack\n14:05:06 | INFO | 已恢复\n"
            "==========\n---- 任务 ----\n第三方输出\n命令: worker.exe\n最后半行")
    parser = LogParser()
    rules = parser.feed("=====\n-----\n")
    assert all(e.kind == "title" and not e.important for e in rules) and len(rules) == 2
    entries = []
    for char in text:
        entries.extend(parser.feed(char))
    entries.extend(parser.feed("", final=True))
    assert [(e.kind, e.level, e.important) for e in entries[:5]] == [
        ("line", "debug", False), ("title", "info", True), ("line", "error", True),
        ("output", "error", True), ("output", "error", True)]
    assert entries[0].time == "14:03:04" and entries[1].text == "账 号"
    assert [e.important for e in entries[-5:]] == [False, True, True, False, True]
    log = tmp_path / "sample.log"
    log.write_text(text, encoding="utf-8")
    assert read_log(log) == entries
    log.write_text("".join(f"output {i}\n" for i in range(8000)), encoding="utf-8")
    result = read_log(log)
    assert len(result) == 5000 and result[0].text == "output 3000" and result[-1].text == "output 7999"


@pytest.fixture
def host(tmp_path, monkeypatch, qtbot, page_config):
    from app.content.account_model import AccountModel
    from app.content.run_controller import RunController
    from app.content.run_models import RunHistory, ScheduleModel
    from module.accounts.store import AccountStore
    from utils.registry import gameaccount

    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    cfg = page_config("control_backend: local\nauto_set_game_path_enable: false\nafter_finish: Shutdown\n")
    monkeypatch.setattr(cfg, "_account_layer", None)
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda *_: int(A))
    monkeypatch.setattr("app.content.account_model.running_clients", lambda: [])
    monkeypatch.setattr("module.accounts.runtime.current_login", lambda *_: int(A))
    store = AccountStore(role="ui")
    write_yaml(store.index_path, {"enabled": True, "current": A, "accounts": [
        {"name": "虚构甲", "uid": A}, {"name": "虚构乙", "uid": B, "plan": "independent"}]})
    for uid in (A, B):
        store.path(uid, "login.reg").parent.mkdir(exist_ok=True)
        store.path(uid, "login.reg").write_text("展示占位文件", encoding="utf-8")
    for method in ("_RunController__initShortcut", "_startScheduleTimer", "_initOverlayMonitor"):
        monkeypatch.setattr(RunController, method, lambda self: None)
    window = QWidget()
    qtbot.addWidget(window)
    window._onStartTask = Mock()
    window.accountModel = AccountModel(window, store=store, config=cfg)
    window.runController = RunController(window)
    window.runHistory = RunHistory(window)
    window.scheduleModel = ScheduleModel(window)
    yield window
    window.runController.cleanup()
    cfg.bind_account(None)


def save(rid, **fields):
    record = dict(run_id=rid, task="main", status="running", pid=os.getpid(),
                  pid_create_time=runs.process_create_time(os.getpid()), started_at=datetime.now().isoformat(),
                  control_file=runs.run_file(rid, ".control"), trigger="scheduled")
    record.update(fields)
    _atomic_write_json(runs.run_file(rid, ".json"), record)
    return record


def test_login_network_warning_follows_only_the_active_account(host):
    from app.run_interface import RunInterface
    from qfluentwidgets import InfoBarIcon

    page = RunInterface(host).currentPage
    root, child = runs.new_run_id(), runs.new_run_id()
    save(root, rotation={"index": 0, "accounts": [
        {"uid": A, "name": "虚构甲", "status": "running", "run_id": child},
    ]})
    for status, retrying, visible in (("running", True, True), ("running", False, False), ("failed", True, False)):
        save(child, parent_run_id=root, status=status, login_network_retrying=retrying)
        host.runHistory.refresh()
        page.refresh()
        assert page.loginRetry.isHidden() != visible
    assert page.loginRetry._icon == InfoBarIcon.WARNING and "自动重试" in page.loginRetry.content()


def test_parent_child_history_control_tail_and_stale_pid(host, monkeypatch):
    c, h = host.runController, host.runHistory
    root, child = runs.new_run_id(), runs.new_run_id()
    rotation = {"index": 0, "accounts": [
        {"uid": A, "name": "虚构甲", "status": "running", "run_id": child}, {"uid": B, "name": "虚构乙", "status": "waiting"}]}
    record = save(root, rotation=rotation)
    save(child, account={"uid": A, "name": "虚构甲"}, parent_run_id=root, plan=["power", "daily"], current_step="power",
         detail={"msgid": "第 {index} 次", "args": {"index": 2}})
    log = Path(runs.run_file(root, ".log"))
    log.write_text("12:34:56 | INFO | 启动\n半", encoding="utf-8")
    h.refresh()
    v = c.view()
    assert v.account_index == 1 and v.can_pause and v.can_stop and v.can_skip
    assert v.steps[0].note == "第 2 次" and v.steps[1].status == "pending"
    assert c.skip_account() and _read_json(record["control_file"] + ".skip")["child_run_id"] == child
    assert c.toggle_pause() and _read_json(record["control_file"])["command"] == "pause"
    assert c.set_finish_skipped(True) and runs.effective_after_finish("Shutdown", root) == "None"
    assert c.set_finish_skipped(False) and runs.effective_after_finish("None", root) == "Shutdown"
    with log.open("a", encoding="utf-8") as stream:
        stream.write("行\n")
    h.refresh()
    assert [e.text for e in c.log_entries()] == ["启动", "半行"]
    assert h.days()[0][1][0].id == root and h.days(A)[0][1][0].parent_id == root
    assert h.entry(child).account.uid == A and not h.retry_text(h.entry(child))
    c.setDesktopTwinHosting(True)
    assert not c.view().can_stop and not c.skip_account() and not c._control_remote("stop")
    c.setDesktopTwinHosting(False)
    assert c.stop() and _read_json(record["control_file"])["command"] == "stop"
    h.refresh()
    assert c.view().state == "stopping" and not c.toggle_pause() and not c.skip_account()
    with monkeypatch.context() as restricted:
        restricted.setattr(runs, "process_create_time", lambda _: None)
        assert c._live_record() is None
    record["pid_create_time"] -= 600
    _atomic_write_json(runs.run_file(root, ".json"), record)
    assert not c._control_remote("resume") and not c.skip_account()
    assert _read_json(record["control_file"])["command"] == "stop"


def test_host_shows_only_the_twin_game_exit_action(host):
    from module.overview.labels import post_action_label

    controller = host.runController
    controller._record = {"task": "main", "invoker": runs.INVOKER_DESKTOP_TWIN}
    controller._pending_task_meta = {"post_action": "Sleep"}
    assert controller._finish_text([], 0) == ("", False)
    controller._record["args"] = ["--after-finish", "Exit"]
    assert controller._finish_text([], 0) == (post_action_label("Exit"), True)


@pytest.mark.skipif(sys.platform != "win32", reason="桌面分身使用 Windows 命名管道")
def test_desktop_twin_mirrors_gui_output_across_record_refreshes(host, qtbot):
    from app.common.desktop_twin_log import TwinLogPublisher, log_server_key
    from app.content.run_controller import RunController
    from utils.windows_session import SessionIdentity

    controller, history = host.runController, host.runHistory
    session = SessionIdentity(2, 100)
    child = RunController(host)
    controller.setDesktopTwinHosting(True)
    controller.startDesktopTwinLog(session)
    assert controller._twin_log_server is not None, controller.log_entries()
    child.appendLog("启动前检查失败\n")
    publisher = TwinLogPublisher(log_server_key(session, os.getpid()), child)

    def same_entries():
        return controller.log_entries() == child.log_entries()

    qtbot.waitUntil(same_entries)
    child.clear_log()
    child._append("12:34:56 | DEBUG | 调试𠮷\n12:34:57 | ERROR | 出错\nTrace")
    rid = runs.new_run_id()
    save(rid)
    Path(runs.run_file(rid, ".log")).write_text("12:34:56 | DEBUG | 调试𠮷\n", encoding="utf-8")
    qtbot.waitUntil(same_entries)
    history.refresh()
    assert same_entries() and controller._remote and not controller.view().can_stop

    publisher.abort()
    qtbot.waitUntil(lambda: not controller._twin_log_server.has_snapshot)
    with Path(runs.run_file(rid, ".log")).open("a", encoding="utf-8") as stream:
        stream.write("断线期间的文件输出\n")
    history.refresh()
    assert controller.log_entries()[-1].text == "断线期间的文件输出"
    child._append("back", final=True)
    child.appendLog("任务异常结束\n")
    qtbot.waitUntil(same_entries)
    controller.setDesktopTwinHosting(False)
    save(rid, status="failed")
    history.refresh()
    assert same_entries()  # 注销时的最后一次记录刷新仍不能重复追加文件内容。
    assert [e.text for e in controller.log_entries()] == ["调试𠮷", "出错", "Traceback", "任务异常结束"]

    other = runs.new_run_id()
    save(other)
    Path(runs.run_file(other, ".log")).write_text("普通命令行任务\n", encoding="utf-8")
    history.refresh()
    assert [e.text for e in controller.log_entries()] == ["普通命令行任务"]
    child.cleanup()


@pytest.mark.skipif(sys.platform != "win32", reason="桌面分身使用 Windows 命名管道")
@pytest.mark.parametrize("finished_before_refresh", [False, True])
def test_twin_disconnect_follows_the_same_run_to_its_last_line(host, qtbot, finished_before_refresh):
    from app.common.desktop_twin_log import TwinLogPublisher, log_server_key
    from app.content.run_controller import RunController
    from utils.windows_session import SessionIdentity

    controller, history = host.runController, host.runHistory
    session = SessionIdentity(2, 102)
    controller.setDesktopTwinHosting(True)
    controller.startDesktopTwinLog(session)
    child = RunController(host)
    rid = runs.new_run_id()
    save(rid)
    path = Path(runs.run_file(rid, ".log"))
    tick = "12:34:56 | INFO | 等待\n"
    path.write_text(tick * 2, encoding="utf-8")
    child._append(tick)
    child.appendLog("仅分身界面显示的提示\n")
    child._append(tick)
    publisher = TwinLogPublisher(log_server_key(session, os.getpid()), child)
    qtbot.waitUntil(lambda: controller.log_entries() == child.log_entries())
    history.refresh()
    assert controller._remote

    # 最后一批管道数据未送达，任务进程继续写同一个文件。
    with path.open("a", encoding="utf-8") as stream:
        stream.write(tick + "12:34:57 | ERROR | 文件中的错误\nTrace")
    publisher.abort()
    publisher.deleteLater()
    qtbot.waitUntil(lambda: not controller._twin_log_server.has_snapshot)
    expected = ["等待", "仅分身界面显示的提示", "等待", "等待", "文件中的错误"]
    if not finished_before_refresh:
        history.refresh()
        history.refresh()
        assert [entry.text for entry in controller.log_entries()] == expected

    with path.open("a", encoding="utf-8") as stream:
        stream.write("back")
    save(rid, status="failed")
    history.refresh()
    assert [entry.text for entry in controller.log_entries()] == [*expected, "Traceback"]
    assert controller.log_entries()[-1].level == "error"
    controller.setDesktopTwinHosting(False)
    child.cleanup()


def _publish_until_exit(key):
    from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal
    from app.common.desktop_twin_log import TwinLogPublisher
    from module.overview.run_log import LogEntry

    app = QCoreApplication([])
    entries = []

    class Source(QObject):
        logAppended = Signal(list)
        logCleared = Signal()

        def log_entries(self):
            return entries

    source = Source()
    publisher = TwinLogPublisher(key, source)

    def finish_task():
        entries.extend(LogEntry("", "debug", "调试" * 128, important=False) for _ in range(2000))
        source.logAppended.emit(entries)
        entries.append(LogEntry("", "error", "退出前的最后一条错误"))
        source.logAppended.emit(entries[-1:])
        app.quit()

    if publisher.state() == publisher.LocalSocketState.ConnectedState:
        QTimer.singleShot(0, finish_task)
    else:
        publisher.connected.connect(finish_task)
    QTimer.singleShot(5000, app.quit)
    app.exec()


@pytest.mark.skipif(sys.platform != "win32", reason="桌面分身使用 Windows 命名管道")
def test_desktop_twin_flushes_last_error_on_gui_exit(host, qtbot):
    import multiprocessing
    from app.common.desktop_twin_log import log_server_key
    from utils.windows_session import SessionIdentity

    controller = host.runController
    session = SessionIdentity(2, 101)
    controller.setDesktopTwinHosting(True)
    controller.startDesktopTwinLog(session)
    child = multiprocessing.get_context("spawn").Process(target=_publish_until_exit,
                                                          args=(log_server_key(session, os.getpid()),))
    child.start()
    try:
        qtbot.waitUntil(lambda: not child.is_alive(), timeout=15000)
        assert child.exitcode == 0
        qtbot.waitUntil(lambda: len(controller.log_entries()) == 2001)
        assert controller.log_entries()[-1].text == "退出前的最后一条错误"
    finally:
        if child.is_alive():
            child.terminate()
        child.join(3)
        controller.setDesktopTwinHosting(False)


@pytest.mark.parametrize("timed_out,expected", [(True, "timeout"), (False, "stopped")])
def test_cooperative_stop_preserves_why_it_stopped(host, monkeypatch, timed_out, expected):
    from PySide6.QtCore import QProcess
    from module.overview.history import read_record

    controller = host.runController
    proc = QProcess(controller)
    controller.process = proc
    controller._pause_supported = True
    rid = proc._scheduled_run_id = runs.new_run_id()
    monkeypatch.setattr(proc, "state", lambda: QProcess.Running)
    monkeypatch.setattr(proc, "processId", lambda: 123)
    monkeypatch.setattr(controller, "_killProcessTree", Mock())
    record = save(rid, steps=[{"id": "power", "status": "interrupted"}])
    if timed_out:
        controller._onTimeout(proc)
    else:
        controller.stopTask()
        controller._onTimeout(proc)  # 已排队的超时事件不能改写主动停止。
    assert _read_json(controller._pauseControlPath())["command"] == "stop"
    from app.run.cards import CurrentRunCard

    card = CurrentRunCard(host)
    view = controller.view()
    assert view.state == "stopping"
    card.setRunning(view)
    assert card.statusPill._kind == ("error" if timed_out else "neutral")
    assert card.statusPill.text() == ("超时 · 正在停止" if timed_out else "正在停止")
    # 内置任务收到停止指令，按原协议以 6 退出。
    runs.RunSession(record).finish(runs.EXIT_STOPPED)
    controller._onProcessFinished(runs.EXIT_STOPPED, QProcess.NormalExit, proc)
    host.runHistory.refresh()
    saved = runs.load_run(rid)
    assert saved["exit_code"] == runs.EXIT_STOPPED
    assert read_record(rid, saved).status == host.runHistory.entry(rid).status == expected
    assert bool(host.runHistory.days(problems=True)) == timed_out
    assert host.runHistory.entry(rid).steps[0].status == ("timeout" if timed_out else "interrupted")


@pytest.mark.parametrize("matching", [True, False])
def test_timeout_without_run_id_must_match_process_and_control_file(host, monkeypatch, matching):
    from PySide6.QtCore import QProcess

    controller = host.runController
    proc = controller.process = QProcess(controller)
    proc._awaiting_run_id = True
    monkeypatch.setattr(proc, "state", lambda: QProcess.Running)
    monkeypatch.setattr(proc, "processId", lambda: 321)
    monkeypatch.setattr(controller, "_killProcessTree", Mock())
    rid = runs.new_run_id()
    controller._record = save(rid, pid=321 if matching else 123, control_file=controller._pauseControlPath())
    controller._onTimeout(proc)
    save(rid, pid=-1, steps=[{"id": "power", "status": "running"}])
    controller._onProcessFinished(1, QProcess.CrashExit, proc)
    host.runHistory.refresh()
    expected = "timeout" if matching else "aborted"
    assert host.runHistory.entry(rid).status == host.runHistory.entry(rid).steps[0].status == expected


@pytest.mark.parametrize("status", ["running", "success", "failed", "blocked"])
def test_late_stop_reason_does_not_change_an_independent_result(host, status):
    rid = runs.new_run_id()
    record = save(rid, status=status)
    runs.record_stop_reason(rid, "timeout")
    assert runs.load_run(rid) == record


def test_cannot_save_stop_reason_does_not_interrupt_the_next_task(host, monkeypatch, caplog):
    rid = runs.new_run_id()
    original = save(rid, status="stopped")
    with monkeypatch.context() as patch:
        patch.setattr(runs, "_atomic_write_json", Mock(side_effect=OSError("read only")))
        # 应用日志不向根日志器传播，直接捕获，兼容只监听根日志器的 pytest 版本。
        patch.setattr(logging.getLogger("March7thAssistant"), "handlers", [caplog.handler])
        runs.record_stop_reason(rid, "timeout")
    assert any(record.levelno == logging.WARNING and rid in record.getMessage() for record in caplog.records)
    assert runs.load_run(rid) == original


@pytest.mark.parametrize("timed_out,crash,expected", [
    (True, False, "timeout"), (False, True, "failed"), (False, False, "success"),
])
def test_external_program_ending_with_code_zero(host, monkeypatch, timed_out, crash, expected):
    from PySide6.QtCore import QProcess

    controller = host.runController
    controller._begin_gui_record("模拟程序")
    rid = controller._gui_record.run_id
    proc = controller.process = QProcess(controller)
    monkeypatch.setattr(proc, "state", lambda: QProcess.Running)
    monkeypatch.setattr(proc, "processId", lambda: 123)
    monkeypatch.setattr(controller, "_killProcessTree", Mock())
    if timed_out:
        controller._onTimeout(proc)
    controller._onProcessFinished(0, QProcess.CrashExit if crash else QProcess.NormalExit, proc)
    host.runHistory.refresh()
    assert host.runHistory.entry(rid).status == expected
    assert runs.load_run(rid)["exit_code"] == 0
    assert (controller._task_status == "completed") == (expected == "success")


@pytest.mark.parametrize("code", [3, 4, 6])
def test_external_exit_code_does_not_use_assistant_control_codes(host, code):
    from module.overview.history import read_record

    controller = host.runController
    controller.startExternalTask("模拟外部命令")
    rid = controller._gui_record.run_id
    controller.finishExternalTask(code)
    saved = runs.load_run(rid)
    assert (saved["status"], saved["exit_code"], saved["reason"]) == ("failed", code, None)
    host.runHistory.refresh()
    assert read_record(rid, saved).name == host.runHistory.entry(rid).title == "模拟外部命令"


def test_history_problems_exclude_manual_stops(host):
    for status in ("stopped", "interrupted", "aborted", "failed"):
        save(runs.new_run_id(), status=status)
    host.runHistory.refresh()
    problems = {entry.status for _, rows in host.runHistory.days(problems=True) for entry in rows}
    assert problems == {"aborted", "failed"}


@pytest.mark.parametrize("row,fields", [
    ({"status": "failed"}, {"status": "failed"}),
    ({"status": "timeout"}, {"status": "stopped", "stop_reason": "timeout"}),
    ({"status": "partial", "child_status": "partial"},
     {"status": "failed", "steps_finished": True, "steps": [{"id": "power", "status": "success"},
                                                           {"id": "daily", "status": "failed"}]}),
    ({"status": "failed", "child_status": "blocked"}, {"status": "blocked"}),
])
def test_stopped_rotation_keeps_problem_accounts_in_history(host, row, fields):
    history = host.runHistory
    parent, first, second = (runs.new_run_id() for _ in range(3))
    save(parent, status="stopped", rotation={"accounts": [
        {"uid": A, "run_id": first, **row}, {"uid": B, "run_id": second, "status": "stopped"},
    ]})
    save(first, parent_run_id=parent, account={"uid": A}, **fields)
    save(second, status="stopped", parent_run_id=parent, account={"uid": B})
    history.refresh()
    assert history.entry(parent).status == "stopped"
    assert [r.id for _, group in history.days(problems=True) for r in group] == [parent]
    assert [r.id for _, group in history.days(account=A, problems=True) for r in group] == [first]
    assert not history.days(account=B, problems=True)


@pytest.mark.parametrize("first_status", ["success", "skipped", "failed"])
def test_skipped_account_does_not_make_a_partial_rotation_a_problem(host, first_status):
    parent, first, second = (runs.new_run_id() for _ in range(3))
    save(parent, status="failed", exit_code=runs.EXIT_FAILED, rotation={"accounts": [
        {"uid": A, "run_id": first, "status": "skipped", "reason": "skipped"},
        {"uid": B, "run_id": second, "status": "success"},
    ]})
    save(first, parent_run_id=parent, account={"uid": A}, status="stopped", stop_reason="skipped",
         steps=[{"id": "power", "status": first_status}, {"id": "daily", "status": "interrupted"}])
    save(second, parent_run_id=parent, account={"uid": B}, status="success")
    history = host.runHistory
    history.refresh()
    assert history.entry(parent).status == "partial"
    assert [r.id for _, group in history.days() for r in group] == [parent]
    for account, rid in [(None, parent), (A, first)]:
        shown = [r.id for _, group in history.days(account=account, problems=True) for r in group]
        assert shown == ([rid] if first_status == "failed" else [])
    assert not history.days(account=B, problems=True)


@pytest.mark.parametrize("failure", [{}, {"reason": "rotation_finish_failed"}, {"error": "收尾失败"}])
def test_all_skipped_rotation_only_reports_a_real_finish_failure(host, failure):
    parent = runs.new_run_id()
    save(parent, status="failed", exit_code=runs.EXIT_FAILED, **failure,
         rotation={"accounts": [{"uid": A, "status": "skipped"}, {"uid": B, "status": "skipped"}]})
    history = host.runHistory
    history.refresh()
    assert history.entry(parent).status == "failed"
    assert bool(history.days(problems=True)) == bool(failure)


@pytest.mark.parametrize("first_status", ["failed", "success", "skipped"])
def test_stopped_rotation_keeps_failed_steps_of_stopped_account(host, first_status):
    parent, child = runs.new_run_id(), runs.new_run_id()
    save(parent, status="stopped", rotation={"accounts": [
        {"uid": A, "run_id": child, "status": "stopped"}, {"uid": B, "status": "stopped"},
    ]})
    save(child, parent_run_id=parent, account={"uid": A}, status="stopped",
         steps=[{"id": "power", "status": first_status}, {"id": "daily", "status": "interrupted"}])
    history = host.runHistory
    history.refresh()
    for account, rid in [(A, child), (None, parent)]:
        shown = [r.id for _, group in history.days(account=account, problems=True) for r in group]
        assert shown == ([rid] if first_status == "failed" else [])


@pytest.mark.parametrize("status", ["stopped", "interrupted", "skipped"])
def test_manual_stop_keeps_failed_steps_but_not_normal_skips_in_problems(host, status):
    def record(first):
        rid = runs.new_run_id()
        fields = dict(status="stopped", stop_reason="skipped") if status == "skipped" else dict(status=status)
        save(rid, **fields, steps=[{"id": "reward", "status": first}, {"id": "daily", "status": "interrupted"}])
        return rid

    failed = record("failed")
    record("success")
    record("skipped")
    host.runHistory.refresh()
    assert host.runHistory.entry(failed).status == status
    assert [r.id for _, group in host.runHistory.days(problems=True) for r in group] == [failed]


def test_last_result_icon_is_hidden_during_countdown_and_running(host, monkeypatch):
    from dataclasses import replace
    from app.run_interface import CurrentPage

    save(runs.new_run_id(), status="failed", steps=[{"id": "power", "status": "success"},
                                                   {"id": "daily", "status": "failed"}])
    host.runHistory.refresh()
    page = CurrentPage(host.runController, host, host)
    dot = page.card.lastResult
    assert not dot.isHidden() and dot._status == "partial"
    idle = host.runController.view()
    for view in [replace(idle, countdown=10), replace(idle, state="running")]:
        monkeypatch.setattr(host.runController, "view", lambda: view)
        page.refresh()
        assert dot.isHidden()


@pytest.mark.parametrize("scope,fields,states,shown,retry", [
    ({"page_task": "reward"}, {"status": "running", "pid": -1, "current_step": "redemption"},
     [("redemption", "running")], [("redemption", "aborted")], {"page_task": "reward", "retry_step": "redemption"}),
    ({"page_task": "reward"}, {"status": "failed", "steps_finished": True},
     [("redemption", "failed"), ("reward", "success")], [("redemption", "failed"), ("reward", "success")],
     {"page_task": "reward", "retry_step": "redemption"}),
    ({"page_task": "reward"}, {"status": "failed", "steps_finished": True},
     [("reward", "success"), ("reward_quest", "failed")], [("reward", "success"), ("reward_quest", "failed")],
     {"page_task": "reward", "retry_step": "reward_quest"}),
    ({"page_task": "reward", "retry_step": "reward_quest"}, {"status": "blocked", "reason": "busy"},
     [], [], {"page_task": "reward", "retry_step": "reward_quest"}),
    ({"page_task": "assets"}, {"status": "failed", "steps_finished": True},
     [("resin", "success"), ("ember", "failed")], [("resin", "success"), ("ember", "failed")],
     {"page_task": "assets", "retry_step": "ember"}),
    ({"page_task": "echo"}, {"status": "running", "pid": -1}, [], [], {"page_task": "echo"}),
    ({"page_task": "echo"}, {"status": "stopped", "stop_reason": "timeout"},
     [("support", "interrupted")], [("support", "timeout")], {"page_task": "echo"}),
    ({"args": ["routine", "--page-task", "reward"]}, {"status": "stopped"},
     [("redemption", "interrupted")], [("redemption", "interrupted")], {"page_task": "reward"}),
    ({"retry_step": "power"}, {"status": "stopped", "stop_reason": "timeout"},
     [("support", "interrupted")], [("support", "timeout")], {"retry_step": "power"}),
    ({"page_task": "reward", "retry_step": "redemption"}, {"status": "blocked", "reason": "busy"},
     [], [], {"page_task": "reward", "retry_step": "redemption"}),
])
def test_scoped_retry_uses_observed_steps_and_preserves_the_launch_scope(host, scope, fields, states, shown, retry):
    from app.overview_interface import OverviewInterface
    from app.overview_model import OverviewModel
    from module.overview.history import History, read_record
    from module.overview.snapshot import make_greeting

    rid = runs.new_run_id()
    raw = save(rid, task="routine", account=None,
               steps=[{"id": key, "status": state} for key, state in states], **scope, **fields)
    host.runHistory.refresh()
    entry = host.runHistory.entry(rid)
    info = read_record(rid, raw)
    assert [(s.id, s.status) for s in entry.steps] == shown
    assert [(s.name, s.status) for s in entry.steps] == [(s.name, s.status) for s in info.steps]
    assert info.name == entry.title
    greeting = make_greeting(info.started_at, None, None, History(info), (), None)
    button = greeting.buttons[-1]
    assert button.text == host.runHistory.retry_text(entry)
    expected = {"program": "self", "args": "routine", "account": None, **retry}
    assert host.runHistory.retry(entry)
    host._onStartTask.assert_called_once_with(expected)
    host._onStartTask.reset_mock()
    model = OverviewModel(host)
    OverviewInterface._onAction(SimpleNamespace(model=model), button, None)
    host._onStartTask.assert_called_once_with(expected)


@pytest.mark.skipif(sys.platform != "win32", reason="本地账号切换仅在 Windows 启用")
@pytest.mark.parametrize("fields,expected", [({}, B), ({"account": None}, None), ({"account": {"uid": A}}, A)])
def test_page_retry_uses_inherited_account_only_when_the_field_is_missing(host, monkeypatch, fields, expected):
    from app.content.run_models import cfg

    monkeypatch.setattr(type(cfg), "account_inherited", property(lambda self: B))
    rid = runs.new_run_id()
    save(rid, task="routine", args=["routine", "--page-task", "reward"], status="failed",
         steps=[{"id": "reward", "status": "failed"}], **fields)
    host.runHistory.refresh()
    assert host.runHistory.retry(host.runHistory.entry(rid))
    assert host._onStartTask.call_args.args[0]["account"] == expected


@pytest.mark.parametrize("page,step,backend", [
    ("assets", "ember", "adb"), ("reward", "reward_quest", "adb"), ("reward", "redemption", "playcover"),
    (None, "resin", "adb"), (None, "redemption", "playcover"),
    (None, "fight", "cloud"), (None, "universe", "cloud"),
])
def test_overview_and_history_hide_unavailable_retries(host, monkeypatch, page, step, backend):
    from dataclasses import replace
    from app.content.run_models import cfg
    from app.overview_interface import OverviewInterface
    from app.overview_model import OverviewModel
    from module.overview.history import History, read_record
    from module.overview.snapshot import make_greeting

    rid = runs.new_run_id()
    if page:
        raw = save(rid, task="routine", page_task=page, status="failed", account=None,
                   steps=[{"id": step, "status": "failed"}])
    else:
        raw = save(rid, task="main", status="stopped", stop_reason="timeout", account=None,
                   steps=[{"id": step, "status": "interrupted"}])
    host.runHistory.refresh()
    info = read_record(rid, raw)
    greeting = make_greeting(info.started_at, None, None, History(info), (), None)
    retry = greeting.buttons[-1]
    assert retry.text == "重试这一项"
    model = OverviewModel(host, config=cfg)
    snapshot = replace(model.snapshot, greeting=greeting)
    monkeypatch.setattr("app.overview_model.build_snapshot", lambda *a, **kw: snapshot)
    if sys.platform == "win32":
        assert model.refresh().greeting.buttons == greeting.buttons
    monkeypatch.setattr(cfg, "config", dict(cfg.config, control_backend=backend, browser_headless_enable=True))
    assert model.refresh().greeting.buttons == greeting.buttons[:-1]
    entry = host.runHistory.entry(rid)
    assert not host.runHistory.retry_text(entry) and not host.runHistory.retry(entry)
    # 渲染后才切换设备，旧按钮也不能绕过历史记录的限制。
    OverviewInterface._onAction(SimpleNamespace(model=model), retry, None)
    host._onStartTask.assert_not_called()


def test_clicking_overview_retry_reaches_the_original_page_and_failed_action(host, qtbot, monkeypatch):
    from PySide6.QtCore import Qt
    from app.content.run_models import cfg
    from app.overview_interface import OverviewInterface
    from app.overview_model import OverviewModel
    from module.overview.history import History, read_record
    from module.overview.snapshot import make_greeting

    rid = runs.new_run_id()
    record = save(rid, task="routine", page_task="reward", account=None, status="failed", steps_finished=True,
                  steps=[{"id": "reward", "status": "success"}, {"id": "reward_quest", "status": "failed"}])
    host.runHistory.refresh()
    info = read_record(rid, record)
    model = OverviewModel(host, config=cfg)
    page = OverviewInterface(host)
    page.attachModel(model)
    page.greeting.render(make_greeting(info.started_at, None, None, History(info), (), None))
    page.resize(760, 600)
    host.show()
    start = Mock()
    monkeypatch.setattr(host.runController, "_startTask", start)
    monkeypatch.setattr(host, "_onStartTask", host.runController.startTask)
    button = next(b for b in page.greeting._buttons if b.text() == "重试这一项")
    assert button.isVisible() and button.isEnabled()
    qtbot.mouseClick(button, Qt.MouseButton.LeftButton)
    start.assert_called_once_with("routine", 0, page_task="reward", retry_step="reward_quest")


def test_page_steps_keep_execution_order_and_never_include_the_full_plan():
    from module.overview.run_data import run_steps

    raw = dict(page_task="reward", plan=["daily", "power"], current_step="reward",
               steps=[{"id": "redemption", "status": "failed"}, {"id": "reward", "status": "running"}])
    steps = run_steps(raw, "routine", "running", preview=("reward",))
    assert [(s.id, s.status) for s in steps] == [("redemption", "failed"), ("reward", "running")]
    assert [s.name for s in steps] == ["兑换码", "日常领奖"]


def test_scoped_retry_passes_both_page_and_step_to_worker(host, monkeypatch):
    controller = host.runController
    start = Mock()
    monkeypatch.setattr(controller, "_startTask", start)
    controller.startTask({"program": "self", "args": "routine", "page_task": "reward", "retry_step": "redemption"})
    start.assert_called_once_with("routine", 0, page_task="reward", retry_step="redemption")


def test_scoped_retry_rejects_steps_outside_the_page(host):
    rid = runs.new_run_id()
    save(rid, task="routine", page_task="reward", retry_step="power", status="failed")
    host.runHistory.refresh()
    assert not host.runHistory.retry(host.runHistory.entry(rid))
    host._onStartTask.assert_not_called()


def test_timeout_retries_the_same_interrupted_step_in_overview_and_history(host):
    from app.overview_model import OverviewModel
    from module.overview.history import History, read_record
    from module.overview.snapshot import make_greeting

    rid = runs.new_run_id()
    raw = save(rid, status="stopped", stop_reason="timeout", steps=[
        {"id": "power", "status": "failed"}, {"id": "daily", "status": "interrupted"},
    ])
    host.runHistory.refresh()
    info = read_record(rid, raw)
    greeting = make_greeting(info.started_at, None, None, History(info), (), None)
    assert greeting.run_status == "timeout" and greeting.buttons[-1].target == rid
    assert OverviewModel(host).retry_run(rid)
    command = host._onStartTask.call_args.args[0]
    assert command["retry_step"] == "daily"
    assert host.runHistory.retry(host.runHistory.entry(rid))
    assert host._onStartTask.call_args.args[0] == command


def test_history_filters_retry_account_and_caches_unchanged_records(host, monkeypatch):
    h = host.runHistory
    root, child = runs.new_run_id(), runs.new_run_id()
    save(root, status="failed", rotation={"accounts": [{"uid": B, "name": "虚构乙", "status": "failed",
         "reason": "account_login_expired", "run_id": child}]})
    save(child, status="failed", account={"uid": B, "name": "虚构乙"}, parent_run_id=root,
         steps=[{"id": "power", "status": "failed", "error": "副本失败"}])
    for i in range(298):
        save(f"20261120-010000-{i:04x}", status="success", task="daily")
    h.refresh()
    assert len(list(h.records())) == 300
    assert not h._active_timer.isActive() and "登录过期" in h.entry(root).reason
    entry = h.entry(child)
    if sys.platform == "win32":
        assert h.retry_text(entry) == "重试这一项" and h.retry(entry)
        host._onStartTask.assert_called_once_with({"program": "self", "args": "routine", "retry_step": "power", "account": B})
    else:
        assert not h.retry_text(entry) and not h.retry(entry)
        host._onStartTask.assert_not_called()
    spy = Mock(wraps=runs.load_run)
    monkeypatch.setattr(runs, "load_run", spy)
    h.refresh()
    spy.assert_not_called()


def test_history_reruns_a_single_currency_wars_run_instead_of_the_full_run_step(host):
    # 单独运行货币战争失败后重新运行它本身，只有完整运行里的积分奖励一步按 --retry-step 重试。
    h = host.runHistory
    single, full = runs.new_run_id(), runs.new_run_id()
    account = {"uid": A, "name": "虚构甲"}
    save(single, status="failed", task="currencywars", account=account, steps=[{"id": "currencywars", "status": "failed"}])
    save(full, status="failed", account=account, steps=[{"id": "weekly_currencywars", "status": "failed"}])
    h.refresh()
    if sys.platform == "win32":
        assert h.retry_text(h.entry(single)) == "重新运行" and h.retry(h.entry(single))
        host._onStartTask.assert_called_with({"program": "self", "args": "currencywars", "account": A})
        assert h.retry_text(h.entry(full)) == "重试这一项" and h.retry(h.entry(full))
        host._onStartTask.assert_called_with(
            {"program": "self", "args": "routine", "retry_step": "weekly_currencywars", "account": A})
    else:
        assert not h.retry_text(h.entry(single)) and not h.retry_text(h.entry(full))


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地多账号生效")
@pytest.mark.parametrize("entry", ["switcher", "edit_plan", "switch_account"])
@pytest.mark.parametrize("case, icon", [
    ("readonly", "WARNING"), ("working", "WARNING"), ("blocked", "WARNING"),
    ("write_failed", "ERROR"), ("refresh_failed", "WARNING"), ("success", "SUCCESS"),
])
def test_account_selection_notices(host, monkeypatch, entry, case, icon):
    from qfluentwidgets import InfoBar, InfoBarIcon
    from app.accounts.switcher import AccountSwitcher
    from app.accounts_interface import AccountsInterface
    from app.main_window import MainWindow
    from module.overview.run_data import Outcome

    model = host.accountModel
    # 只验证是否进入登录步骤，不读写真实的游戏登录信息。
    login = Mock(return_value=Outcome(True, "已切换登录"))
    monkeypatch.setattr(model, "prepare_login", login)
    write = Mock(wraps=model.store.set_current)
    monkeypatch.setattr(model.store, "set_current", write)
    if case == "readonly":
        monkeypatch.setattr(model, "readonly", lambda: True)
    elif case == "working":
        monkeypatch.setattr(model, "_working", True)
    elif case == "blocked":
        monkeypatch.setattr(model, "binding_blocked", lambda: True)
    elif case == "write_failed":
        write.side_effect = OSError("index write failed")
    elif case == "refresh_failed":
        bind = model.config.bind_account

        def fail_binding(uid, **kwargs):
            if uid == B:
                raise OSError("plan read failed")
            return bind(uid, **kwargs)

        monkeypatch.setattr(model.config, "bind_account", fail_binding)

    host.switchTo = Mock()
    host.taskInterface = QWidget(host)
    if entry == "switcher":
        monkeypatch.setattr(AccountSwitcher, "open", lambda self, target: self.accountClicked.emit(B))
        MainWindow.openAccountSwitcher(host, None)
    else:
        page = AccountsInterface(host)
        assert page.showAccount(B)
        if entry == "edit_plan":
            page.editPlan()
        else:
            page.switchAccount()

    if entry == "switch_account" and case == "success":
        login.assert_called_once_with(B)
    else:
        login.assert_not_called()
    if case in ("readonly", "working", "blocked"):
        write.assert_not_called()
    else:
        write.assert_called_once_with(B)
    assert model.store.index()["current"] == (B if case in ("success", "refresh_failed") else A)
    assert model.current() == (B if case == "success" else A)
    if entry == "edit_plan" and case == "success":
        host.switchTo.assert_called_once_with(host.taskInterface)
        assert not host.findChildren(InfoBar)
    else:
        host.switchTo.assert_not_called()
        bar, = host.findChildren(InfoBar)
        assert bar.icon == InfoBarIcon[icon]
        if case == "write_failed":
            assert "index write failed" in bar.content


@pytest.mark.parametrize("case, expected", [
    ("busy", "WARNING"), ("saved_without_refresh", "WARNING"),
    ("readonly", "ERROR"), ("write_failed", "ERROR"),
])
def test_account_rename_distinguishes_rejection_and_partial_save(host, monkeypatch, case, expected):
    from qfluentwidgets import InfoBar, InfoBarIcon
    from app.accounts_interface import AccountsInterface

    model = host.accountModel
    page = AccountsInterface(host)
    write = Mock()
    monkeypatch.setattr(model.store, "update", write)
    monkeypatch.setattr(model, "refresh", lambda: False)
    monkeypatch.setattr(model, "readonly", lambda: case == "readonly")
    monkeypatch.setattr(model, "_working", case == "busy")
    if case == "write_failed":
        write.side_effect = PermissionError("denied")
    assert not page._run("修改备注名", model.rename, A, "新备注")
    if case in ("busy", "readonly"):
        write.assert_not_called()
    else:
        write.assert_called_once_with(A, name="新备注")
    bar, = host.findChildren(InfoBar)
    assert bar.icon == InfoBarIcon[expected]
    if case == "write_failed":
        assert "denied" in bar.content


def test_busy_account_operations_warn_before_starting(host, monkeypatch):
    from app.common.notice import NoticeLevel
    from app.content.account_model import account_rejection_level

    model = host.accountModel
    monkeypatch.setattr(model, "busy", lambda: True)
    monkeypatch.setattr(model, "active", lambda: False)
    monkeypatch.setattr(model, "readonly", lambda: False)
    worker = Mock()
    results = [model._background(worker), model.set_enabled(False), model.set_switch_method("game"),
               model.delete(A), model.save_credentials(A, "", "")]
    results.append(model.switch_to(B))
    assert all(not result.ok and account_rejection_level(result) == NoticeLevel.WARNING for result in results)
    worker.assert_not_called()
    assert not model.working() and model.store.account(A)


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地多账号生效")
def test_account_binding_state_only_refresh_and_snapshot_failures(host, qtbot, monkeypatch):
    m = host.accountModel
    changes = Mock()
    m.bindingChanged.connect(changes)
    assert m.set_current(B).ok and m.config.bound_account == B and m.editing().uid == B
    changes.reset_mock()
    m.store.modify(B, "state.yaml", lambda state: state.update(last_run_timestamp=123))
    m._files_changed()
    changes.assert_not_called()
    assert m.config.last_run_timestamp == 123
    m.store.modify(B, "plan.yaml", lambda plan: plan.update(power_enable=False))
    m._files_changed()
    changes.assert_called_once()
    assert not m.config.power_enable and m.card()[0] == 1
    from module.accounts.snapshots import SnapshotError
    monkeypatch.setattr("module.accounts.snapshots.switch_login", Mock(side_effect=SnapshotError("game_running", "游戏仍在运行")))
    with qtbot.waitSignal(m.operationFinished, timeout=3000) as result:
        assert m.prepare_login(B).ok
    assert not result.args[0].ok and "游戏" in result.args[0].text
    monkeypatch.setattr("app.content.account_model.running_clients", lambda: [object()])
    assert "下次运行" in m.switch_to(A).text and m.config.bound_account == A
    monkeypatch.setattr(host.runController, "isTaskRunning", lambda: True)
    assert not m.set_enabled(False).ok and not m.delete(A).ok and m.set_current(B).ok


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地多账号生效")
def test_schedule_account_parameters_order_and_per_account_timeout(host, monkeypatch):
    from app.content import run_controller as module
    from module.config import cfg
    c, model = host.runController, host.scheduleModel
    tasks = [{"id": "a", "program": "self", "args": "main", "time": "04:15", "name": "虚构计划", "timeout": 5400},
             {"id": "b", "program": "self", "args": "currencywarstemp", "account": B, "trigger_mode": "chain"}]
    cfg.set_value("scheduled_tasks", tasks)
    assert model.items()[0].account_text == "全部账号轮流" and "90" in model.items()[0].detail
    assert model.items()[1].account_text == "虚构乙" and len(model.week()) == 7
    assert c._account_for("main") == A and c._account_for(c._buildScheduledTaskPayload(tasks[1])) == B
    monkeypatch.setattr(module.QProcess, "start", Mock())
    monkeypatch.setattr(c, "_injectPauseControlEnv", Mock())
    timer = Mock()
    monkeypatch.setattr(c, "_armTaskTimeout", timer)
    c.startTask(c._buildScheduledTaskPayload(tasks[0]))
    args = module.QProcess.start.call_args.args[-1]
    assert args[args.index("--account")+1] == "all" and args[args.index("--account-timeout")+1] == "5400"
    assert timer.call_args.args[-1] == 0
    monkeypatch.setattr("app.schedule_dialog.AddEditScheduleDialog.exec", lambda self: True)
    model.duplicate("b", host)
    assert len(model.items()) == 3 and model.items()[2].id != "b" and model.items()[2].account_text == "虚构乙"
    model.move("b", -1)
    assert model.items()[0].id == "b"
    model.set_enabled("b", False)
    assert not model.items()[0].enabled
    model.remove("b")
    assert len(model.items()) == 2
    assert host.accountModel.set_enabled(False).ok
    assert model.items()[-1].account_problem
    assert not c.runScheduledTask(tasks[1], manual=True)


@pytest.mark.parametrize(("source", "mode", "order"), [
    ("a", None, ["a", "b", "c", "copy", "d"]), ("a", "chain", ["a", "b", "c", "copy", "d"]),
    ("b", None, ["a", "b", "copy", "c", "d"]), ("b", "time", ["a", "b", "c", "copy", "d"]),
    ("d", None, ["a", "b", "c", "d", "copy"]), ("gone", None, ["a", "b", "c", "d", "copy"]),
])
def test_copied_schedule_is_confirmed_first_and_never_cuts_a_chain(host, monkeypatch, source, mode, order):
    from PySide6.QtCore import QTime
    from app import schedule_dialog
    from module.config import cfg
    model = host.scheduleModel
    tasks = [{"id": "a", "name": "计划甲", "program": "self", "args": "main", "time": "04:10", "timeout": 90},
             {"id": "b", "name": "计划乙", "program": "self", "args": "fight", "trigger_mode": "chain"},
             {"id": "c", "name": "计划丙", "program": "self", "args": "divergent", "trigger_mode": "chain", "enabled": False},
             {"id": "d", "name": "计划丁", "program": "self", "args": "daily", "time": "05:00"}]
    cfg.set_value("scheduled_tasks", tasks)
    original = next((task for task in tasks if task["id"] == source), tasks[3])
    item_id = original["id"]
    Dialog = schedule_dialog.AddEditScheduleDialog
    accept, message = Mock(), Mock(return_value=Mock())
    monkeypatch.setattr(Dialog.__mro__[1], "accept", accept)
    monkeypatch.setattr(schedule_dialog, "MessageBox", message)
    titles = []

    def answer(dialog, change):
        titles.append((dialog.titleLabel.text(), dialog.name_edit.text()))
        change(dialog)
        dialog.accept()
        return accept.called

    # 取消，或按时计划没改时间就确认，都不会新增
    monkeypatch.setattr(Dialog, "exec", lambda dialog: False)
    model.duplicate(item_id, host)
    if original.get("trigger_mode") != "chain":
        monkeypatch.setattr(Dialog, "exec", lambda dialog: answer(dialog, lambda _: None))
        model.duplicate(item_id, host)
        assert original["name"] in message.call_args.args[1] and original["time"] in message.call_args.args[1]
    assert model._tasks() == tasks and not accept.called

    def change(dialog):
        dialog.time_picker.setTime(QTime(6, 30))
        if mode:
            dialog._set_trigger_mode(mode)
        if source == "gone":
            model.remove(item_id)
            tasks.remove(original)
            order.remove("d")
    monkeypatch.setattr(Dialog, "exec", lambda dialog: answer(dialog, change))
    model.duplicate(item_id, host)
    saved = model._tasks()
    assert ["copy" if task["id"] not in "abcd" else task["id"] for task in saved] == order
    copy = saved.pop(order.index("copy"))
    assert saved == tasks
    assert (copy["name"], copy["time"], copy["args"]) == (f"{original['name']}（副本）", "06:30", original["args"])
    assert copy["timeout"] == original.get("timeout", 0) and copy["enabled"]
    assert set(titles) == {("复制定时计划", copy["name"])}


@pytest.mark.parametrize("finished_in_wait", [False, True])
def test_quit_rechecks_owned_process_after_finished_signal(host, monkeypatch, finished_in_wait):
    from PySide6.QtCore import QProcess
    c = host.runController
    process = Mock()
    process.state.return_value = QProcess.Running
    process.processId.return_value = 123
    c.process = process
    stop = Mock()
    kill = Mock()
    monkeypatch.setattr(c, "stopTask", stop)
    monkeypatch.setattr(c, "_killProcessTree", kill)
    def wait(ms):
        if finished_in_wait:
            c.process = None
        return finished_in_wait
    process.waitForFinished.side_effect = wait
    c.stopOwnedTasksOnExit()
    stop.assert_called_once()
    assert kill.call_count == (0 if finished_in_wait else 1)
    if not finished_in_wait:
        kill.assert_called_with(123)
    c.process = None


def test_restore_shows_updated_run_and_all_buffered_log_lines(host, qtbot, monkeypatch):
    from dataclasses import replace
    from app.run_interface import RunInterface

    page = RunInterface(host)
    host.resize(1200, 640)
    page.resize(host.size())
    host.show()
    panel = page.currentPage.log
    panel.setFilter("all")
    host.showMinimized()
    qtbot.waitUntil(host.isMinimized)
    old = host.runController.view()
    monkeypatch.setattr(host.runController, "view", lambda: replace(old, countdown=87, finish_text="示例操作"))
    host.runController.changed.emit()
    for line in ("恢复前一行", "恢复前二行"):
        host.runController.appendLog(line + "\n")
    assert "恢复前二行" not in panel.view.toPlainText()
    host.showNormal()
    qtbot.waitUntil(lambda: "恢复前二行" in panel.view.toPlainText())
    assert panel.view.toPlainText().count("恢复前一行") == 1
    assert panel.view.toPlainText().count("恢复前二行") == 1
    assert "87" in page.currentPage.card.footLabel.text()


def test_restore_shows_latest_account_name(host, qtbot):
    from app.accounts_interface import AccountsInterface

    page = AccountsInterface(host)
    host.resize(1200, 640)
    page.resize(host.size())
    host.show()
    host.showMinimized()
    qtbot.waitUntil(host.isMinimized)
    host.accountModel.store.update(A, name="恢复后可见")
    host.accountModel.refresh()
    assert "恢复后可见" not in page.detail.header.nameLabel.text()
    host.showNormal()
    qtbot.waitUntil(lambda: page.detail.header.nameLabel.text() == "恢复后可见")


@pytest.mark.parametrize(("ok", "refreshed", "expected"), [
    (True, True, "success"), (True, False, "warning"),
    (False, True, "error"), (False, False, "error"),
])
def test_account_background_feedback_reports_progress_then_result(host, qtbot, monkeypatch, ok, refreshed, expected):
    import threading
    from app import accounts_interface
    from module.overview.run_data import Outcome

    page = accounts_interface.AccountsInterface(host)
    model = host.accountModel
    calls = []
    after = Mock()
    monkeypatch.setattr(model, "refresh", Mock(return_value=refreshed))
    for method in ("info", "success", "warning", "error"):
        monkeypatch.setattr(accounts_interface.InfoBar, method,
                            lambda title, text, *, kind=method, **kw: calls.append((kind, text)))
    release = threading.Event()
    def operation():
        assert release.wait(3)
        return Outcome(ok, "测试结果")
    try:
        with qtbot.waitSignal(model.operationFinished, timeout=4000):
            assert page._run("账号", model._background, operation, after)
            assert model.working() and calls == [("info", "正在处理账号操作")]
            release.set()
    finally:
        release.set()
    assert not model.working()
    text = "测试结果\n账号配置同步失败" if expected == "warning" else "测试结果"
    assert calls == [("info", "正在处理账号操作"), (expected, text)]
    assert after.call_count == int(ok)


@pytest.mark.parametrize(("clock", "label"), [("09:30", "今天"), ("07:30", "明天")])
def test_next_schedule_names_game_calendar_day(host, monkeypatch, clock, label):
    model = host.scheduleModel
    monkeypatch.setattr(model, "now", lambda: datetime(2026, 11, 24, 8))
    monkeypatch.setattr(model, "_tasks", lambda: [{"id": "test", "time": clock, "name": "样例计划"}])
    assert model.next_text() == f"下次定时：{label} {clock} 样例计划"


@pytest.mark.parametrize("corruption", ["bad yaml: [", "accounts: []\\ncurrent: []"])
@pytest.mark.parametrize("failure", [PermissionError(), OSError(errno.EROFS, "read-only filesystem")])
def test_account_list_survives_external_damage_and_readonly_directory(host, monkeypatch, corruption, failure):
    model = host.accountModel
    model.store.index_path.write_text(corruption.replace("\\n", "\n"), encoding="utf-8")
    before = model.store.index_path.read_bytes()
    monkeypatch.setattr(model.store, "lock", Mock(side_effect=failure))
    model.refresh()
    assert not model.enabled() and {info.uid for info in model.accounts()} == {A, B}
    assert model.store.index_path.read_bytes() == before
    assert all(info.saved_at for info in model.accounts())


def test_account_list_keeps_other_rows_when_snapshot_date_is_unusable(host):
    model = host.accountModel
    model.store.modify(A, "state.yaml", lambda state: state.update(snapshot_saved_at="无法读取"))
    model.store.path(B, "login.reg").unlink()
    model.refresh()
    assert [(a.uid, a.saved_at) for a in model.accounts()] == [(A, None), (B, None)]


@pytest.mark.parametrize(("platform", "environment", "backend"), [
    ("darwin", {}, "local"), ("linux", {}, "local"),
    ("linux", {"MARCH7TH_DOCKER_STARTED": "1"}, "cloud"),
    ("linux", {"TERMUX_VERSION": "test"}, "adb"),
])
def test_unsupported_host_keeps_single_account_behavior(
        qtbot, monkeypatch, tmp_path, page_config, platform, environment, backend):
    from app import accounts_interface
    from app.content import account_model, run_controller
    from app.overview_model import OverviewModel
    from module.accounts import layers, runtime, status
    from module.accounts.store import AccountStore

    cfg = page_config(f"control_backend: {backend}\nauto_set_game_path_enable: false\n")
    monkeypatch.setattr(cfg, "_account_layer", None)
    monkeypatch.setattr(paths, "_layout", paths.select(tmp_path, tmp_path))
    for key, value in environment.items():
        monkeypatch.setenv(key, value)
    for module in (account_model, run_controller, layers, runtime):
        monkeypatch.setattr(module, "sys", SimpleNamespace(platform=platform))
    for method in ("_RunController__initShortcut", "_startScheduleTimer", "_initOverlayMonitor"):
        monkeypatch.setattr(run_controller.RunController, method, lambda self: None)
    monkeypatch.setattr(account_model.gameaccount, "gamereg_uid", Mock(side_effect=AssertionError))
    store = AccountStore()
    write_yaml(store.index_path, {"enabled": True, "current": A, "accounts": [{"uid": A}]})

    def files():
        return {p.relative_to(tmp_path): p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    before = files()
    window = QWidget()
    qtbot.addWidget(window)
    page = accounts_interface.AccountsInterface(window)
    model = window.accountModel
    assert model.readonly() and not model.active() and cfg.bound_account is None
    page.refresh()
    assert "Windows" in model.unsupported_reason() and not page.panel.notice.isHidden()
    assert status.cli_status(cfg)["effective"] is False
    window.runController = controller = run_controller.RunController(window)
    try:
        assert controller._account_for("main") is None and controller._log_overlay is None
        overview = OverviewModel(window, config=cfg)
        assert all(b.id != "start_all" for b in overview.snapshot.greeting.buttons)
        session = Mock()
        runtime.begin_account_run(cfg, None, "daily", session, store=store)
        session.acquire_lock.assert_not_called()
        with pytest.raises(runtime.AccountError) as exc:
            runtime.begin_account_run(cfg, A, "daily", session, store=store)
        assert exc.value.reason == "account_unsupported"
        assert before == files()
        store.index_path.unlink()
        model.refresh()
        page.refresh()
        assert page.stack.currentWidget() is page.empty and "Windows" in page.empty.textLabel.text()
        assert not page.empty.addButton.isEnabled()
    finally:
        controller.cleanup()
