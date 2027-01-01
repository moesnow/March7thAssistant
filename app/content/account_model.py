"""主窗口共享的账号数据。快照 I/O 在工作线程中完成，配置绑定在 GUI 线程更新。"""
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
import sys
import threading

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication

from app.common.notice import NoticeLevel
from app.common.run_result import RUN_TONES
from module.accounts import layers, snapshots, status
from module.accounts.differences import differences
from module.accounts.reasons import reason_text
from module.accounts.runtime import running_clients
from module.accounts.store import AccountStore, masked_uid, switch_method
from module.config import cfg
from module.connection_values import configured_backend
from module.localization import tr
from module.logger import log
from utils import runs
from utils.desktop import open_path
from utils.registry import gameaccount
from module.overview.run_data import Outcome


class _AccountWarning(Outcome):
    """操作受限或只完成了一部分，仍需阻止后续动作。"""


def account_rejection_level(result: Outcome, default: NoticeLevel = NoticeLevel.ERROR) -> NoticeLevel:
    return NoticeLevel.WARNING if isinstance(result, _AccountWarning) else default


@dataclass(frozen=True)
class Status:
    kind: str
    text: str
    reason: str = ""


@dataclass(frozen=True)
class Day:
    date: date
    kind: str
    run_id: str = ""


@dataclass(frozen=True)
class AccountInfo:
    uid: str
    masked: str
    name: str
    server: str
    rotate: bool
    plan: str
    game_path: str
    refresh_hour: object
    auto_login: bool
    credentials: str
    login: str
    saved_at: object
    logged_in: bool
    status: Status
    week: tuple = ()
    color: int = 0
    switch_method: str = "snapshot"
    login_hint: str = ""


@dataclass(frozen=True)
class Diff:
    key: str
    icon: str
    page_title: str
    title: str
    value_text: str
    shared_text: str
    subkey: str | None = None


@dataclass(frozen=True)
class Login:
    uid: str
    masked: str
    server: str
    name: str
    saved: bool
    color: int
    hint: str = ""


def _login_state(row):
    """登录这一栏的状态：missing 还没保存快照或没填登录记录，stale 快照要重新保存。"""
    expired = row["login_status"] == "expired"
    if row.get("switch_method") == "game":
        return "missing" if not row.get("login_hint") else "expired" if expired else "ok"
    if not row["has_snapshot"]:
        return "missing"
    return "expired" if expired else "stale" if row.get("stale_snapshot") else "ok"


def _info(row):
    kinds = {"success": "done", "missing": "no_login", "no_hint": "no_login", "stale": "no_login", "path": "need_path",
             "excluded": "off"}
    try:
        saved = datetime.fromtimestamp(row["snapshot_saved_at"]) if row["snapshot_saved_at"] else None
    except (TypeError, ValueError, OverflowError, OSError):
        saved = None
    week = tuple(Day(date.fromisoformat(day["date"]), day["status"], day["run_id"] or "") for day in row["week"])
    return AccountInfo(row["uid"], row["masked_uid"], row["name"], row["server"], row["rotate"], row["plan"],
                       row["game_path"], row["refresh_hour"], row["auto_login"],
                       {"saved": "saved", "resave": "unreadable"}.get(row["password_status"], "none"),
                       _login_state(row), saved, row["is_logged_in"],
                       Status(kinds.get(row["status"], row["status"]), row["status_text"], row.get("reason") or ""),
                       week, row["color"], row.get("switch_method", "snapshot"), row.get("login_hint", ""))


class AccountModel(QObject):
    changed = Signal()
    bindingChanged = Signal()
    operationFinished = Signal(object)
    _workerDone = Signal(object, object)

    def __init__(self, window=None, *, config=None, store=None):
        super().__init__(window)
        self.config = cfg if config is None else config
        readonly = sys.platform != "win32" or getattr(self.config, "_readonly", False)
        self.store = store or AccountStore(role="observer" if readonly else "ui")
        self._infos = ()
        self._index = {}
        self._signature = None
        self._file_stamps = {}
        self._working = False
        self._logged = None
        self._problems = ()
        self._binding_error = ""
        self._watch = QFileSystemWatcher(self)
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._timer.timeout.connect(self._files_changed)
        self._watch.directoryChanged.connect(self._schedule_refresh)
        self._watch.fileChanged.connect(self._schedule_refresh)
        self._workerDone.connect(self._completed)
        self.refresh()

    def _schedule_refresh(self, *_):
        if getattr(self.config, "writes_suspended", False):
            return
        if not self._timer.isActive():
            self._timer.start()

    @staticmethod
    def _stamp(path):
        try:
            stat = path.stat()
            return stat.st_mtime_ns, stat.st_size
        except OSError:
            return None

    def _watch_files(self):
        files = [self.store.index_path]
        for a in self._infos:
            files.extend(self.store.path(a.uid, name) for name in ("state.yaml", "plan.yaml", "login.reg", "secret.bin"))
        stamps = {p: self._stamp(p) for p in files}
        wanted = set()
        for p, stamp in stamps.items():
            if stamp:
                wanted.add(str(p))
            parent = p.parent
            while not parent.is_dir() and parent != parent.parent:
                parent = parent.parent
            wanted.add(str(parent))
        current = set(self._watch.files() + self._watch.directories())
        if current - wanted:
            self._watch.removePaths(list(current - wanted))
        if wanted - current:
            self._watch.addPaths(list(wanted - current))
        return stamps

    def _active_store(self):
        if getattr(self.config, "writes_suspended", False) and self.store.role != "observer":
            return AccountStore(self.store.root, role="observer", storage=self.store.storage)
        return self.store

    def _files_changed(self):
        if self._working or getattr(self.config, "writes_suspended", False):
            return
        old = self._file_stamps
        current = self._watch_files()
        if old != current:
            self.refresh()

    def refresh(self, *, require_sync=False):
        if self._working:
            return True
        self._timer.stop()
        store = self._active_store()
        if store.role == "ui":
            self.config._account_store_ref = store
        target_uid = None
        bound_resolved = False
        try:
            index = store.index()
            effective = layers.supported(self.config, index)
            uid = index["current"] if effective else None
            target_uid, bound_resolved = uid, True
            backend = configured_backend(self.config)
            path = self.config.shared_value("game_path", "")
            logged = self.login(path, store=store) if backend == "local" and sys.platform == "win32" else None
            if (
                not effective
                and store.role == "ui"
                and not getattr(self.config, "writes_suspended", False)
                and index.get("shared_state_owner") is not None
            ):
                owner = index["shared_state_owner"]
                owner_row = next((a for a in index["accounts"] if a["uid"] == owner), None)
                path_server = gameaccount.server_for_path(path) if path else None
                if (
                    layers._shared_backend(self.config) != "local"
                    or owner_row is None
                    or (logged is not None and logged.uid != owner)
                    or (path_server is not None and path_server != owner_row["server"])
                ):
                    store.clear_shared_state_owner()
                    index["shared_state_owner"] = None
                    index["shared_state_claim"] = None
            history = getattr(self.parent(), "runHistory", None)
            infos = tuple(_info(row) for row in status.list_accounts(
                self.config, store, logged_uid=logged.uid if logged else "",
                records=history.records() if history else None))
            problems = store.problems()
            previous = self._signature
            current = next((a for a in infos if a.uid == uid), None)
            plan = store.read(uid, "plan.yaml") if current and current.plan == "independent" else {}
            signature = (
                uid,
                current.plan if current else None,
                current.refresh_hour if current else None,
                current.game_path if current else None,
                plan,
            )
            layer = getattr(self.config, "_account_layer", None)
            layer_role = getattr(getattr(layer, "store", None), "role", None)
            view_changed = signature != previous or self.config.bound_account != uid
            role_mismatch = uid is not None and layer_role != store.role
            needs_bind = view_changed or role_mismatch or getattr(self.config, "_account_binding_blocked", False)
            if needs_bind:
                self._finish_editing()
                self.config.bind_account(uid, store=store)
            elif uid:
                state = store.path(uid, "state.yaml")
                if self._stamp(state) != self._file_stamps.get(state):
                    self.config.reload_account_files()
            bound_layer = getattr(self.config, "_account_layer", None)
            bound_role = getattr(getattr(bound_layer, "store", None), "role", None)
            if self.config.bound_account != uid or (uid is not None and bound_role != store.role):
                raise RuntimeError("账号绑定状态未同步完成")
            self.config._account_binding_blocked = False
            self._binding_error = ""
            self._logged = logged
            self._infos = infos
            self._index = index
            self._problems = problems
            self._signature = signature
            self._file_stamps = self._watch_files()
            if previous is not None and view_changed:
                self.bindingChanged.emit()
            self.changed.emit()
            return True
        except (OSError, ValueError, RuntimeError) as error:
            log.warning(f"读取账号资料失败：{error}")
            layer = getattr(self.config, "_account_layer", None)
            layer_role = getattr(getattr(layer, "store", None), "role", None)
            role_mismatch = (
                (bound_resolved and target_uid is not None and layer_role != store.role)
                or (not bound_resolved and layer is not None and layer_role != store.role)
            )
            uid_mismatch = bound_resolved and self.config.bound_account != target_uid
            account_involved = (
                require_sync
                or uid_mismatch
                or role_mismatch
                or (bound_resolved and (target_uid is not None or self.config.bound_account is not None))
                or (not bound_resolved and (self.config.bound_account is not None or self._index.get("enabled", False)))
            )
            if account_involved:
                self.config._account_binding_blocked = True
                self._binding_error = str(error)
            self.changed.emit()
            return False

    @staticmethod
    def _finish_editing():
        focus = QApplication.focusWidget()
        if focus:
            focus.clearFocus()

    def accounts(self):
        return self._infos

    def current(self):
        return self._index.get("current")

    def active(self):
        return bool(self._index and layers.supported(self.config, self._index))

    def enabled(self):
        return self._index.get("enabled", False)

    def editing(self):
        return next((a for a in self._infos if a.uid == self.current()), None) if self.active() else None

    def busy(self):
        controller = getattr(self.parent(), "runController", None)
        return self._working or bool(controller and controller.isTaskRunning()) or bool(runs.read_active_run())

    def working(self):
        return self._working

    def problems(self):
        """账号数据读取、转换时遇到的问题，已按当前语言翻译。"""
        return self._problems

    def binding_blocked(self):
        return bool(getattr(self.config, "_account_binding_blocked", False))

    def binding_error(self):
        return self._binding_error if self.binding_blocked() else ""

    def readonly(self):
        return (
            self.store.role != "ui"
            or getattr(self.config, "writes_suspended", False)
            or self.binding_blocked()
        )

    def unsupported_reason(self):
        backend = configured_backend(self.config)
        if sys.platform != "win32" or backend != "local":
            return tr("多账号轮流仅支持 Windows 上的「本地客户端」运行方式，当前按单账号运行")
        return ""

    def default_hour(self):
        return self.config.shared_value("refresh_hour", 4)

    def inherit_name(self):
        a = next((a for a in self._infos if a.logged_in), None) or next(iter(self._infos), None)
        return a.name if a else ""

    def login(self, path="", *, store=None):
        if sys.platform != "win32" or configured_backend(self.config) != "local" and not path:
            return None
        path = path or self.config.shared_value("game_path", "")
        value = gameaccount.gamereg_uid(path)
        if value is None:
            return None
        uid = str(value)
        rows = (store or self._active_store()).index()["accounts"]
        row = next((r for r in rows if r["uid"] == uid), {})
        colors = [r["color"] for r in rows]
        return Login(uid, masked_uid(uid), gameaccount.server_for_path(path) or "cn", row.get("name", ""),
                     bool(row), row.get("color", min(range(6), key=colors.count)), row.get("login_hint", ""))

    def switch_method(self):
        """国服账号的切换方式：game 在游戏登录框里选登录记录，snapshot 写回登录快照。"""
        return switch_method(self._index, "cn")

    def method_for(self, server):
        return switch_method(self._index, server)

    def card(self):
        from app.accounts.account_list import server_text
        backend = configured_backend(self.config)
        a = self.editing()
        if a:
            if a.login == "expired":
                return a.color, a.name, tr("登录过期"), "error"
            tone = RUN_TONES.get(a.status.kind)
            if tone in ("error", "warning"):
                return a.color, a.name, a.status.text, tone
        elif backend != "local":
            from app.content.backend import names
            return 0, tr("开拓者"), names().get(backend, backend), ""
        else:
            a = self._logged
        if not a:
            return 0, tr("开拓者"), tr("未保存账号"), ""
        return a.color, a.name or tr("开拓者"), f"{server_text(a.server)} · UID {a.masked}", ""

    def diffs(self, uid):
        from module.task_catalog import BY_ID

        def icon(page):
            # 完整运行顺序在总览里调整，用总览的图标。
            return BY_ID[page].icon if page in BY_ID else "FIF.HOME" if page == "overview" else "FIF.SETTING"

        return tuple(Diff(d.key, icon(d.page), d.page_title, d.title,
                          d.account_text, d.shared_text, d.subkey) for d in differences(self.config, uid, store=self._active_store()))

    def _outcome(self, operation):
        try:
            result = operation()
            return result if isinstance(result, Outcome) else Outcome(True)
        except (OSError, ValueError, RuntimeError) as error:
            if isinstance(error, OSError):
                return Outcome(False, tr("无法读写账号文件或登录信息：{error}").format(error=str(error)))
            return Outcome(False, reason_text(getattr(error, "reason", None), tr(str(error))))

    def _write_guard(self, *, selecting=False):
        # 只读时不能切换正在查看的账号。提交设置时被拒绝则是保存失败。
        rejected = _AccountWarning if selecting else Outcome
        if self.binding_blocked():
            return rejected(False, tr("读取最新账号配置失败，已暂停账号相关编辑和任务启动，请稍后重试"))
        if self.readonly():
            return rejected(False, tr("账号资料当前只读"))
        return None

    def _change(self, operation, *, selecting=False):
        if (blocked := self._write_guard(selecting=selecting)) is not None:
            return blocked
        if self._working:
            return _AccountWarning(False, tr("正在处理账号操作，请稍后再试"))
        result = self._outcome(operation)
        # 写入本身失败时始终保留 _outcome 的错误，不能被后续刷新结果覆盖。
        if not self.refresh() and result.ok:
            return _AccountWarning(False, tr("账号设置已保存，但读取最新账号配置失败，请稍后重试"))
        return result

    def _background(self, operation, after=None):
        if (blocked := self._write_guard()) is not None:
            return blocked
        if self.busy():
            return _AccountWarning(False, tr("任务或账号操作正在运行，请稍后再试"))
        self._working = True
        def worker():
            try:
                result = self._outcome(operation)
            except Exception as error:
                log.error(f"账号操作失败：{type(error).__name__}")
                result = Outcome(False, tr("账号操作未完成"))
            self._workerDone.emit(result, after)
        threading.Thread(target=worker, daemon=True).start()
        self.changed.emit()
        return Outcome(True, tr("正在处理账号操作"))

    def _completed(self, result, after):
        self._working = False
        # 后续回调依据后台操作本身的结果，界面还要说明账号资料是否已刷新。
        feedback = result
        if not self.refresh() and result.ok:
            feedback = _AccountWarning(False, result.text + "\n" + tr("账号配置同步失败"))
        self.operationFinished.emit(feedback)
        if result.ok and after:
            after()

    def set_current(self, uid):
        self._finish_editing()
        return self._change(lambda: self.store.set_current(uid), selecting=True)

    def set_enabled(self, on):
        if self.busy():
            return _AccountWarning(False, tr("任务正在运行，结束后才能更改多账号开关"))
        self._finish_editing()
        return self._change(lambda: layers.set_enabled(self.store, self.config, bool(on)))

    def rename(self, uid, name):
        return self._change(lambda: self.store.update(uid, name=name))

    def reorder(self, order):
        return self._change(lambda: self.store.reorder(order))

    def set_switch_method(self, method):
        if self.busy():
            return _AccountWarning(False, tr("任务正在运行，结束后才能更改切换方式"))
        return self._change(lambda: self.store.set_switch_method(method))

    def set_login_hint(self, uid, hint):
        return self._change(lambda: self.store.update(uid, login_hint=hint))

    def set_rotate(self, uid, on):
        return self._change(lambda: self.store.update(uid, rotate=bool(on)))

    def set_plan(self, uid, mode):
        self._finish_editing()
        return self._change(lambda: self.store.update(uid, plan=mode))

    def set_game_path(self, uid, path):
        return self._change(lambda: self.store.update(uid, game_path=path))

    def set_refresh_hour(self, uid, hour):
        return self._change(lambda: self.store.update(uid, refresh_hour=hour))

    def set_auto_login(self, uid, on):
        return self._change(lambda: self.store.update(uid, auto_login=bool(on)))

    def save_credentials(self, uid, login, password):
        if not login or not password:
            return _AccountWarning(False, tr("账号和密码都需要填写"))
        return self._change(lambda: self.store.save_credentials(uid, login, password))

    def clear_credentials(self, uid):
        return self._change(lambda: self.store.clear_credentials(uid))

    def restore_shared(self, uid, diff):
        return self._change(lambda: self.config.restore_shared(diff.key, diff.subkey, uid=uid, store=self.store))

    def delete(self, uid):
        controller = getattr(self.parent(), "runController", None)
        record = (controller._record if controller else {}) or runs.read_active_run() or {}
        record = runs.load_run(record.get("run_id")) or record
        reserved = {a.get("uid") for a in (record.get("rotation") or {}).get("accounts", ())
                    if a.get("status") in ("running", "waiting")}
        reserved.add((record.get("account") or {}).get("uid"))
        if self.busy() and (uid in reserved or not any(reserved)):
            return _AccountWarning(False, tr("此账号正在运行或等待轮流，暂时无法删除"))
        return self._change(lambda: self.store.delete(uid))

    def add_current(self, name, path="", expected_uid=None, hint=None):
        """hint 不是 None 时按在游戏登录框里切换的方式添加：只记下账号和登录记录，不保存快照。"""
        if hint is not None:
            target = path or self.config.shared_value("game_path", "")

            def add():
                value = gameaccount.gamereg_uid(target)
                if value is None:
                    raise ValueError("未找到已登录的游戏账号")
                if expected_uid is not None and str(value) != str(expected_uid):
                    raise ValueError("当前登录的 UID 与所选账号不符")
                fields = {"server": gameaccount.server_for_path(target) or "cn", "login_hint": hint, "name": name}
                if path:
                    fields["game_path"] = path
                self.store.add(str(value), **fields)
                self.store.clear_shared_state_owner(unless_uid=str(value))
                return Outcome(True, tr("账号已添加"))
            return self._background(add)

        def save():
            uid = snapshots.save_current(self.store, path or None, expected_uid=expected_uid)
            if name:
                self.store.update(uid, name=name)
            return Outcome(True, tr("登录已保存"))
        return self._background(save)

    def save_login(self, uid):
        info = next((a for a in self.accounts() if a.uid == uid), None)
        if info is None:
            return Outcome(False, tr("找不到指定账号"))
        return self.add_current("", info.game_path, uid)

    def clear_game_login(self):
        def clear():
            snapshots.clear_login(self.store)
            return Outcome(True, tr("游戏登录信息和设置已清除"))
        return self._background(clear)

    def switch_to(self, uid):
        if (blocked := self._write_guard(selecting=True)) is not None:
            return blocked
        if sys.platform != "win32":
            return _AccountWarning(False, tr("切换登录需要 Windows 本地客户端"))
        active = self.active()
        if active:
            result = self.set_current(uid)
            if not result.ok:
                return result
        info = next((a for a in self._infos if a.uid == uid), None)
        if info is not None and info.switch_method == "game":
            # 不写注册表：按账号运行时在游戏登录框里切换。
            return (Outcome(True, tr("已切换查看的账号，按账号运行时会在游戏登录框里切换")) if active else
                    _AccountWarning(False, tr("这个账号在游戏登录框里切换，请在游戏里登出后选择它")))
        try:
            in_use = self.busy() or bool(running_clients())
        except (OSError, RuntimeError) as error:
            return Outcome(False, reason_text(getattr(error, "reason", None), str(error)))
        if in_use:
            return (Outcome(True, tr("已切换查看的账号，下次运行时切换登录")) if active else
                    _AccountWarning(False, tr("游戏或任务仍在运行，请结束后再切换登录")))
        return self.prepare_login(uid)

    def prepare_login(self, uid, after=None):
        info = next((a for a in self._infos if a.uid == uid), None)
        if info is not None and info.switch_method == "game":
            return _AccountWarning(False, tr("这个账号在游戏登录框里切换，请在游戏里登出后选择它"))

        def switch():
            snapshots.switch_login(self.store, uid)
            return Outcome(True, tr("已切换登录"))
        return self._background(switch, after)

    def open_folder(self, uid):
        """uid 为 None 时打开整个账号目录。"""
        return self._outcome(lambda: open_path(
            str(self.store.root if uid is None else self.store.path(uid, "state.yaml").parent)))

    def run(self, uid):
        from utils.desktop_twin import desktop_twin_accounts_active
        twin_active = getattr(self.parent(), "_desktop_twin_session", None) is not None
        if (self.binding_blocked() or not desktop_twin_accounts_active(self, twin_active=twin_active)
                or self.busy() or self.store.account(uid) is None):
            return Outcome(False, tr("此账号现在无法运行"))
        self.parent()._onStartTask({"program": "self", "args": "main", "account": uid})
        return Outcome(True)

    def run_all(self):
        from utils.desktop_twin import desktop_twin_accounts_active
        twin_active = getattr(self.parent(), "_desktop_twin_session", None) is not None
        if (self.binding_blocked() or not desktop_twin_accounts_active(self, twin_active=twin_active)
                or self.busy() or not any(a.rotate for a in self.accounts())):
            return Outcome(False, tr("当前没有可轮流运行的账号"))
        self.parent().runController.start_all()
        return Outcome(True)
