"""本地账号数据、快照、配置和身份隔离。只使用 tmp_path 和假的客户端。"""

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from module.accounts import layers, runtime, snapshots, status, switching
from module.accounts.differences import differences
from module.accounts.store import AccountStore, masked_uid, switch_method, xor_encrypt_to_base64
from module.settings_registry import Scope
from utils import paths
from utils.registry import gameaccount

A, B = "100000789", "100000456"


def snapshot(uid=A, server="cn"):
    path = gameaccount.reg_path_cn if server == "cn" else gameaccount.reg_path_oversea
    return (
        f"Windows Registry Editor Version 5.00\r\n\r\n[HKEY_CURRENT_USER\\{path}]\r\n"
        f'"{gameaccount.uid_key}"=dword:{int(uid):08x}\r\n'
    ).encode("utf-16")


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.delenv("MARCH7TH_CONFIG_READONLY", raising=False)
    monkeypatch.delenv("MARCH7TH_DESKTOP_TWIN", raising=False)
    monkeypatch.delenv(paths.RECOVERY_ENV, raising=False)
    s = AccountStore(tmp_path / "accounts", role="ui")
    for uid in (A, B):
        p = s.path(uid, "login.reg")
        p.parent.mkdir(parents=True)
        p.write_bytes(snapshot(uid))
    s.index()
    return s


@pytest.fixture
def config(tmp_path, store, monkeypatch):
    from module.config.config import Config
    from module.config import config as config_module

    monkeypatch.setattr(config_module, "_DIAG_FILE", str(tmp_path / "diag.log"))
    monkeypatch.setattr(Config, "_readonly", False)
    instance = object.__new__(Config)
    Config.__init__(
        instance,
        "assets/config/version.txt",
        "assets/config/config.example.yaml",
        str(tmp_path / "config.yaml"),
    )
    instance.set_values({"control_backend": "local", "auto_update": True})
    monkeypatch.setattr(layers, "server_for_path", lambda p: "cn")
    monkeypatch.setattr(runtime, "server_for_path", lambda p: "cn")
    monkeypatch.setattr(runtime, "check_client", lambda *a, **k: None)
    monkeypatch.setattr(runtime, "running_clients", lambda: [])
    return instance


@pytest.mark.parametrize(("encoding", "system_encoding", "name"), [
    ("utf-8", "cp1252", "虚构名称"),
    ("gb18030", "utf-8", "虚构名称"),
    ("cp1252", "cp1252", "Renée"),
], ids=["utf-8", "gb18030-fallback", "windows-code-page"])
@pytest.mark.skipif(sys.platform != "win32", reason="旧密码转换使用 Windows DPAPI")
def test_legacy_conversion_and_readonly(tmp_path, encoding, system_encoding, name, monkeypatch):
    monkeypatch.setattr("module.accounts.store.locale", SimpleNamespace(getencoding=lambda: system_encoding))
    root = tmp_path / "accounts"
    root.mkdir()
    (root / (A + ".reg")).write_bytes(snapshot(server="global"))
    (root / (A + ".name")).write_bytes(name.encode(encoding))
    text = xor_encrypt_to_base64("fictional,example,only")
    (root / (A + ".acc")).write_text(text, encoding="ascii")
    observer = AccountStore(root)
    assert observer.index()["accounts"][0]["name"] == name
    assert not observer.index_path.exists()
    with pytest.raises(PermissionError):
        observer.update(A, rotate=False)
    store = AccountStore(root, role="ui")
    row = store.index()["accounts"][0]
    assert row["name"] == name and row["server"] == "global" and row["auto_login"]
    assert store.credentials(A) == ("fictional", "example,only")
    assert b"fictional" not in store.path(A, "secret.bin").read_bytes()
    assert not (root / (A + ".acc")).exists()
    assert not list((tmp_path / "backup").rglob("*.acc"))
    assert len(list((tmp_path / "backup").rglob("*.reg"))) == 1
    assert store.index()["accounts"] == [row]


def test_bad_or_missing_legacy_and_interrupted_archive(tmp_path, monkeypatch):
    import module.accounts.store as module

    root = tmp_path / "accounts"
    root.mkdir()
    (root / (A + ".reg")).write_bytes(snapshot())
    (root / (A + ".name")).write_text("样例", encoding="utf-8")
    (root / (A + ".acc")).write_text("?", encoding="ascii")
    (root / (B + ".name")).write_text("待恢复", encoding="utf-8")
    s = AccountStore(root, role="ui")
    with monkeypatch.context() as patch:
        patch.setattr(module, "move", Mock(side_effect=PermissionError))
        assert s.index()["accounts"][0]["name"] == "样例"
        assert (root / (A + ".reg")).exists()
    assert s.index()["accounts"][0]["uid"] == A
    assert not (root / (A + ".reg")).exists()
    assert (root / (A + ".acc")).exists() and (root / (B + ".name")).exists() and s.issues


def test_corruption_and_unknown_fields(store):
    store.edit_index(lambda i: i.update(added={"field": 7}))
    store.update(A, name="虚构名称", rotate=False, plan="independent")
    assert store.index()["added"] == {"field": 7}
    store.reorder([B, A])
    assert [r["uid"] for r in store.index()["accounts"]] == [B, A]
    for filename in ("state.yaml", "plan.yaml"):
        path = store.path(A, filename)
        path.write_text("[", encoding="utf-8")
        assert store.read(A, filename) == {} and list(path.parent.glob(filename + ".broken-*"))
    store.index_path.write_text("accounts: invalid", encoding="utf-8")
    assert AccountStore(store.root).index()["enabled"] is False and store.index_path.exists()
    assert len(store.index()["accounts"]) == 2 and list(store.root.glob("accounts.yaml.broken-*"))
    assert store.issues


def test_problems_are_translated_and_old_copies_expire(store):
    store.path(A, "state.yaml").write_text("[", encoding="utf-8")
    store.read(A, "state.yaml")
    name = store.account(A)["name"]
    # 另一个进程修复过的损坏文件也要提示，过几天不再提示，副本仍保留。
    fresh = AccountStore(store.root, role="ui")
    assert [text for text in fresh.problems() if name in text and "state.yaml" in text]
    copy = next(store.path(A, "state.yaml").parent.glob("state.yaml.broken-*"))
    copy.rename(copy.with_name("state.yaml.broken-20200101_000000_000000"))
    assert fresh.problems() == ()
    assert any("state.yaml" in text for text in store.problems())  # 本次遇到的一直提示


@pytest.mark.parametrize("role", ["task", "observer", "ui"])
def test_unconverted_password_still_works(tmp_path, monkeypatch, role):
    """只用命令行、还没打开过账号页的用户，登录过期时的自动填写不能失效。"""
    monkeypatch.delenv("MARCH7TH_CONFIG_READONLY", raising=False)
    root = tmp_path / "accounts"
    root.mkdir()
    (root / (A + ".reg")).write_bytes(snapshot())
    (root / (A + ".acc")).write_text(xor_encrypt_to_base64("fictional,ex,ample"), encoding="ascii")
    (root / (B + ".acc")).write_text("?", encoding="ascii")
    s = AccountStore(root, role=role)
    if role == "ui":
        monkeypatch.setattr(AccountStore, "_migrate", Mock(side_effect=OSError("占用")))
    assert s.account(A)["auto_login"] and s.credentials(A) == ("fictional", "ex,ample")
    assert s.password_status(A) == "saved" and s.password_status(B) == "resave"
    assert s.credentials(B) == (None, None) and (root / (A + ".acc")).exists()
    assert s.password_status("100000001") == "missing"


def test_concurrent_state_and_readonly(store):
    def increment(_):
        worker = AccountStore(store.root, role="task")
        worker.modify(A, "state.yaml", lambda s: s.update(count=s.get("count", 0) + 1))

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(increment, range(16)))
    assert store.read(A, "state.yaml")["count"] == 16
    with pytest.raises(PermissionError):
        AccountStore(store.root, role="task").update(A, rotate=False)
    with pytest.raises(PermissionError):
        AccountStore(store.root).modify(A, "state.yaml", lambda s: s.clear())
    assert masked_uid(A) == "1•••789"


def test_delete_never_archives_password(store):
    store.path(A, "secret.bin").write_bytes(b"test-unreadable")
    assert store.password_status(A) == "resave"
    store.delete(A)
    assert store.account(A) is None
    assert not list(store.storage.rglob("secret.bin"))
    assert list((store.storage / "backup" / "已删除账号").rglob("login.reg"))
    store.delete(A)


@pytest.mark.parametrize("role", ["observer", "ui", "task"])
def test_removed_training_option_is_cleaned_from_account_plans(store, role):
    from module.accounts.files import read_yaml

    path = store.path(A, "plan.yaml")
    original = "daily_himeko_try_enable: true\ndaily_material_enable: false\ndaily_memory_one_enable: true\n"
    path.write_text(original, encoding="utf-8")
    reader = AccountStore(store.root, role=role)
    expected = {"daily_material_enable": False, "daily_memory_one_enable": True}

    assert reader.read(A, "plan.yaml") == expected
    if role == "observer":
        assert path.read_text(encoding="utf-8") == original
    else:
        assert read_yaml(path, issue=store.issue) == expected
        path.write_text(original, encoding="utf-8")
        expected["daily_memory_one_enable"] = False
        assert reader.modify(A, "plan.yaml", lambda data: data.update(daily_memory_one_enable=False)) == expected
        assert read_yaml(path, issue=store.issue) == expected


def test_removed_training_option_is_ignored_when_account_cleanup_cannot_be_saved(store, monkeypatch):
    path = store.path(A, "plan.yaml")
    original = "daily_himeko_try_enable: true\ndaily_material_enable: false\n"
    path.write_text(original, encoding="utf-8")
    monkeypatch.setattr("module.accounts.store.write_yaml", Mock(side_effect=PermissionError("文件暂时不可写")))

    assert store.read(A, "plan.yaml") == {"daily_material_enable": False}
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(
    "case", ["wrong_uid", "foreign_section", "nested", "delete", "double_uid", "truncated", "nul"]
)
def test_snapshot_validation(case):
    text = snapshot().decode("utf-16")
    bad = {
        "wrong_uid": snapshot(B),
        "foreign_section": (text + "\n[HKEY_CURRENT_USER\\Other]").encode("utf-16"),
        "nested": (text + "\n[HKEY_CURRENT_USER\\Software\\other]").encode("utf-16"),
        "delete": (text + '\n"item"=-').encode("utf-16"),
        "double_uid": (text + text.splitlines()[-1]).encode("utf-16"),
        "truncated": b"invalid",
        "nul": (text + "\0").encode("utf-16"),
    }[case]
    with pytest.raises(snapshots.SnapshotError) as error:
        snapshots.snapshot_server(bad, A)
    assert error.value.reason == "invalid_snapshot"


@pytest.mark.parametrize(
    "fail, expected",
    [
        (None, None),
        ("running", "game_running"),
        ("import", "registry_failed"),
        ("uid", "account_mismatch"),
        ("missing", "missing_snapshot"),
        ("bad", "invalid_snapshot"),
    ],
)
def test_manual_snapshot_restore(store, monkeypatch, fail, expected):
    actual = [B]
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda *_: int(actual[0]))
    monkeypatch.setattr(gameaccount, "get_reg_path", lambda *_: gameaccount.reg_path_cn)
    local = {"local setting": (b"fictional", 3)}
    monkeypatch.setattr(gameaccount, "local_settings", lambda _: local)
    restored = Mock()
    monkeypatch.setattr(gameaccount, "restore_settings", restored)

    def fake_import(tmp):
        assert Path(tmp).read_bytes() == snapshot()
        if fail == "import":
            raise OSError()
        if fail != "uid":
            actual[0] = A

    monkeypatch.setattr(gameaccount, "gamereg_import", fake_import)

    def idle():
        if fail == "running":
            raise snapshots.SnapshotError("game_running", "请关闭游戏")

    if fail == "missing":
        store.path(A, "login.reg").unlink()
    if fail == "bad":
        store.path(A, "login.reg").write_bytes(snapshot(B))
    if expected:
        with pytest.raises(snapshots.SnapshotError) as error:
            snapshots.switch_login(store, A, ensure_idle=idle)
        assert error.value.reason == expected
    else:
        assert snapshots.switch_login(store, A, ensure_idle=idle)
    assert restored.called == (fail in (None, "import", "uid"))


def test_manual_snapshot_publish_and_backup(store, monkeypatch):
    monkeypatch.setattr(gameaccount, "server_for_path", lambda *_: "cn")
    monkeypatch.setattr(gameaccount, "gamereg_uid", lambda *_: int(A))
    content = snapshot().decode("utf-16") + '"test"="fake"\r\n'
    monkeypatch.setattr(
        gameaccount, "gamereg_export", lambda path, _: Path(path).write_bytes(content.encode("utf-16"))
    )
    assert snapshots.save_current(store) == A
    assert store.read(A, "state.yaml")["login_status"] == "ready"
    assert store.path(A, "login.reg").with_suffix(".reg.bak").read_bytes() == snapshot()
    monkeypatch.setattr(gameaccount, "gamereg_export", lambda path, _: Path(path).write_bytes(snapshot(B)))
    with pytest.raises(snapshots.SnapshotError):
        snapshots.save_current(store)
    assert store.path(A, "login.reg").read_bytes() == content.encode("utf-16")


def test_every_template_key_has_scope(config):
    assert set(config.config) <= layers.SCOPES.keys()
    assert layers.SCOPES["redemption_code"] == Scope.GLOBAL
    assert layers.SCOPES["already_used_codes"] == Scope.STATE


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_binding_isolation_plan_and_notifications(config, store, monkeypatch):
    config.set_value("last_run_timestamp", 13)
    layers.set_enabled(store, config, True, logged_uid=A)
    assert config.last_run_timestamp == 13
    events = []
    config.subscribe(lambda keys, reload: events.append((keys, reload)))
    config.bind_account(B, store=store)
    assert config.last_run_timestamp == 0
    config.save_timestamp("last_run_timestamp")
    assert config.shared_value("last_run_timestamp") == 13
    assert store.read(A, "state.yaml")["last_run_timestamp"] == 13
    assert all(not reload for _, reload in events)
    store.update(B, plan="independent", refresh_hour=0)
    config.reload_account_files()
    assert config.refresh_hour == 0
    base = config.instance_names
    first, second = list(base)[:2]
    config.set_values(
        {"power_enable": not config.power_enable, "instance_names": {**base, first: "虚构副本"}}
    )
    assert config.account_overrides()["instance_names"] == {first: "虚构副本"}
    assert any(r.subkey == first and r.account_text == "虚构副本" for r in differences(config))
    config._write_shared_values({"instance_names": {**base, second: "虚构共享"}})
    assert config.instance_names[second] == "虚构共享"
    config.restore_shared("instance_names", first)
    assert "instance_names" not in config.account_overrides()
    store.update(B, plan="shared")
    config.reload_account_files()
    assert config.power_enable == config.shared_value("power_enable")
    store.update(B, plan="independent")
    config.reload_account_files()
    assert config.power_enable != config.shared_value("power_enable")
    config.set_value("notify_level", "error")
    assert config.shared_value("notify_level") == "error"
    config.set_value("github_token", "fictional-value")
    assert "github_token" not in store.read(B, "plan.yaml")
    with config.standalone_switches(["power_enable"]):
        assert config.power_enable
    monkeypatch.setenv("MARCH7TH_AFTER_FINISH", "Exit")
    assert config.after_finish == "Exit"
    assert {p.name for p in config.account_files()} == {"accounts.yaml", "state.yaml", "plan.yaml"}


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_disable_enable_merge_and_power(config, store):
    stamp = "divergent_universe_daily_completed_timestamp"
    count = stamp.replace("timestamp", "count")
    config.set_values(
        {
            stamp: 10,
            count: 3,
            "already_used_codes": ["sample-a"],
            "overview_power": {"value": 10, "timestamp": 15},
        }
    )
    store.modify(
        A, "state.yaml", lambda s: s.update({stamp: 12, count: 4, "already_used_codes": ["sample-b"]})
    )
    layers.set_enabled(store, config, True, logged_uid=A)
    assert config.get_value(count) == 4 and set(config.already_used_codes) == {"sample-a", "sample-b"}
    assert config.overview_power["value"] == 10
    config.set_value("power_plan", [["sample", "first", 3]])
    base = config.power_plan
    config.consume_power_plan([["sample", "first", 1]], base=base)
    assert config.remaining_power_plan() == [["sample", "first", 1]]
    assert config.shared_value("power_plan") == base and "power_plan" not in config.account_overrides()
    config.set_value("power_plan", [["sample", "second", 2]])
    assert config.remaining_power_plan() == config.power_plan
    config.bind_account(B, store=store)
    assert config.get_value(count) == 0 and config.already_used_codes == []
    config.set_values({stamp: 18, count: 9})
    layers.set_enabled(store, config, False, logged_uid=B)
    assert config.bound_account is None and config.get_value(count) == 9


def test_disabled_same_config_bytes(config, store):
    config.set_value("last_run_timestamp", 42)
    before = Path(config.config_path).read_bytes()
    config.bind_account(A, store=store)
    assert config.bound_account is None
    config.set_value("last_run_timestamp", 42)
    assert Path(config.config_path).read_bytes() == before
    assert not store.path(A, "state.yaml").exists()


@pytest.mark.parametrize("task", ["currencywarstemp", "divergenttemp", "workflow", "kitchen", "dreamland"])
@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_identity_mismatch_blocks_writes(config, store, monkeypatch, task):
    layers.set_enabled(store, config, True, logged_uid=A)
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(B))
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare(config, A, task, Mock(), store=AccountStore(store.root, role="task"))
    assert error.value.reason == "account_mismatch"
    with pytest.raises(runtime.AccountError):
        config.save_timestamp("last_run_timestamp")
    assert config.shared_value("last_run_timestamp") == 0 and not store.read(B, "state.yaml")
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(A))
    runtime.verify_ready(config)
    config.save_timestamp("last_run_timestamp")
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(B))
    with pytest.raises(runtime.AccountError):
        config.set_value("already_used_codes", ["fake"])
    assert not store.read(B, "state.yaml")


def test_unknown_or_ambiguous_name_is_not_resolved():
    rows = [{"uid": A, "name": "虚构甲"}, {"uid": B, "name": "虚构乙"}, {"uid": "100000999", "name": "虚构乙"}]
    assert runtime.resolve({"accounts": rows}, A) is rows[0]
    assert runtime.resolve({"accounts": rows}, "虚构甲") is rows[0]
    for selector in ("不存在的虚构名称", "虚构乙"):
        with pytest.raises(runtime.AccountError) as error:
            runtime.resolve({"accounts": rows}, selector)
        assert error.value.reason == "account_not_found" and error.value.exit_code == 2


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_unsupported_and_implicit_binding(config, store, monkeypatch):
    session = Mock()
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare(config, A, "daily", session, store=store)
    assert error.value.reason == "account_unsupported"
    monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "1")
    layers.set_enabled(store, config, True, logged_uid=A)
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(B))
    monkeypatch.setattr(gameaccount, "get_reg_path", lambda _=None: gameaccount.reg_path_cn)
    runtime.prepare(config, None, "daily", session, store=store)
    assert config.bound_account == B
    # 分身内同样支持指定账号运行和切号。
    runtime.prepare(config, A, "daily", session, store=store)
    assert config.bound_account == A
    runtime.prepare(config, A, "app_update", session, store=store)


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_all_state_keys_are_account_local(config, store):
    layers.set_enabled(store, config, True, logged_uid=A)
    for key in layers.STATE_KEYS:
        original = config.shared_value(key)
        value = (
            ["fictional"]
            if key == "already_used_codes"
            else {"value": 1, "timestamp": 30}
            if key.startswith("overview_")
            else 30
        )
        config.set_value(key, value)
        assert store.read(A, "state.yaml")[key] == value
        assert config.shared_value(key) == original
    config.bind_account(B, store=store)
    assert all(config.get_value(k) == config._account_defaults[k] for k in layers.STATE_KEYS)


def test_region_of_actual_process(monkeypatch):
    import psutil
    from utils import windows_session

    proc = Mock(pid=100, info={"name": "StarRail.exe"})
    proc.exe.return_value = "second"
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [proc])
    monkeypatch.setattr(windows_session, "process_session_id", lambda pid=None: 3)
    monkeypatch.setattr(runtime, "server_for_path", lambda path: "cn" if path == "first" else "global")
    with pytest.raises(runtime.AccountError) as error:
        runtime.check_client("first", require_running=True)
    assert error.value.reason == "account_server_mismatch"
    runtime.check_client("second", require_running=True)
    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [])
    with pytest.raises(runtime.AccountError) as error:
        runtime.check_client("first", require_running=True)
    assert error.value.reason == "account_no_login"


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_login_expiration_and_deadline(config, store, monkeypatch):
    layers.set_enabled(store, config, True, logged_uid=A)
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(A))
    runtime.prepare(config, A, "daily", Mock(), store=AccountStore(store.root, role="task"))
    runtime.mark_expired(config)
    assert store.read(A, "state.yaml")["login_status"] == "expired"
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: None)
    with pytest.raises(runtime.AccountError):
        runtime.verify_ready(config, timeout=0)
    assert store.read(A, "state.yaml")["login_status"] == "expired"
    monkeypatch.setattr(runtime, "gamereg_uid", lambda _: int(A))
    runtime.verify_ready(config)
    assert store.read(A, "state.yaml")["login_status"] == "ready"


def test_name_resolution_and_options(store):
    store.update(A, name="虚构重复")
    store.update(B, name="虚构重复")
    for selector in ("虚构重复", "不存在"):
        with pytest.raises(runtime.AccountError) as error:
            runtime.resolve(store.index(), selector)
        assert error.value.exit_code == 2 and A not in str(error.value) and masked_uid(A) in str(error.value)
    assert runtime.resolve(store.index(), B)["uid"] == B


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_local_view_follows_backend(config, store):
    layers.set_enabled(store, config, True, logged_uid=A)
    config.set_value("last_run_timestamp", 103)
    config.set_value("control_backend", "cloud")
    assert config.bound_account is None and config.last_run_timestamp == 0
    config.set_value("control_backend", "local")
    assert config.bound_account == A and config.last_run_timestamp == 103


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_shared_updates_keep_external_changes_to_other_subkeys(config, store):
    layers.set_enabled(store, config, True, logged_uid=A)
    store.update(A, plan="independent")
    config.reload_account_files()
    original = config.instance_names
    first, second = list(original)[:2]
    store.modify(A, "plan.yaml", lambda data: data.update(instance_names={second: "虚构外部编辑"}))
    config.set_value("instance_names", {**original, first: "虚构当前编辑"})
    assert config.instance_names[second] == "虚构外部编辑"
    assert config.instance_names[first] == "虚构当前编辑"
    assert config.account_value(B, "instance_names") == original


def test_locked_file_retry_and_never_touch_readonly_corruption(store, monkeypatch):
    from module.accounts import files

    path = store.path(A, "state.yaml")
    original = files.os.replace
    attempts = []

    def busy_then_ok(tmp, target):
        if target == path:
            attempts.append(target)
            if len(attempts) < 3:
                raise PermissionError()
        original(tmp, target)

    monkeypatch.setattr(files.os, "replace", busy_then_ok)
    store.modify(A, "state.yaml", lambda d: d.update(last_run_timestamp=17))
    assert len(attempts) == 3
    path.write_bytes(b"[")
    assert AccountStore(store.root).read(A, "state.yaml") == {}
    assert path.read_bytes() == b"["


@pytest.mark.skipif(sys.platform != "win32", reason="验证 Windows DPAPI")
def test_enabled_credentials_respect_policy_and_foreign_machine(config, store, monkeypatch):
    import module.accounts.store as data

    store.save_credentials(A, "fictional", "example,only")
    monkeypatch.setattr(runtime, "AccountStore", lambda: store)
    assert runtime.load_acc_and_pwd(A) == ("fictional", "example,only")
    store.update(A, auto_login=False)
    assert runtime.load_acc_and_pwd(A) == (None, None)
    monkeypatch.setattr(data, "wdp_decrypt", Mock(side_effect=OSError))
    assert store.password_status(A) == "resave"
    store.clear_credentials(A)
    assert store.password_status(A) == "missing"


@pytest.mark.parametrize("alive,graphics_fail", [(True, False), (False, True), (False, False)])
def test_cross_client_close_is_bounded(monkeypatch, alive, graphics_fail):
    import psutil

    previous = Mock()
    monkeypatch.setattr(runtime, "running_clients", lambda: [(previous, "other")])
    monkeypatch.setattr(runtime, "server_for_path", lambda p: "global" if p == "target" else "cn")
    wait = Mock(return_value=([], [previous] if alive else []))
    monkeypatch.setattr(psutil, "wait_procs", wait)
    idle = Mock(
        side_effect=snapshots.SnapshotError("graphics_pending", "测试画质未恢复") if graphics_fail else None
    )
    monkeypatch.setattr(snapshots, "_idle", idle)
    if alive or graphics_fail:
        with pytest.raises(runtime.AccountError) as error:
            runtime.check_client("target", require_running=False, switch=True)
        assert error.value.reason == "account_switch_failed"
    else:
        runtime.check_client("target", require_running=False, switch=True)
    previous.terminate.assert_called_once()
    wait.assert_called_once_with([previous], timeout=8)


def test_instance_difference_translates_stored_names_once(monkeypatch):
    from module.accounts import differences as module
    translate = Mock(side_effect={"收容舱段": "Storage Zone", "拟造花萼（金）": "Calyx (Golden)"}.__getitem__)
    monkeypatch.setattr(module, "tr", translate)
    monkeypatch.setattr(module, "get_instance_names", lambda: {"Calyx (Golden)": {"Storage Zone": ""}})
    assert module.value_text("instance_names", "收容舱段", "拟造花萼（金）") == "Storage Zone"
    assert translate.call_count == 2


def test_full_run_order_difference_reads_as_an_order_and_links_to_the_overview():
    from types import SimpleNamespace
    from module.accounts.differences import differences, value_text
    from module.overview.plan import ORDER_UNITS

    custom = ["prepare", "reward", "daily", *(key for key in ORDER_UNITS if key not in ("prepare", "reward", "daily"))]
    assert value_text("full_run_order", []) == value_text("full_run_order", list(ORDER_UNITS)) == "默认顺序"
    assert value_text("full_run_order", custom) == "日常准备 → 日常领奖 → 每日实训 → 合成自塑尘脂 → …"
    config = SimpleNamespace(account_overrides=lambda uid=None, store=None: {"full_run_order": custom},
                             shared_value=lambda key: [])
    (row,) = differences(config)
    assert (row.title, row.page, row.page_title, row.link) == ("完整运行顺序", "overview", "总览", "page:overview")
    assert (row.account_text, row.shared_text) == (value_text("full_run_order", custom), "默认顺序")


def test_echo_of_war_instance_difference_links_to_its_own_card():
    from types import SimpleNamespace
    from module.accounts.differences import differences

    config = SimpleNamespace(
        account_overrides=lambda uid=None, store=None: {"instance_names": {"历战余响": "寒潮的落幕", "侵蚀隧洞": "睿治之径"}},
        shared_value=lambda key: {"历战余响": "毁灭的开端", "侵蚀隧洞": "勇骑之径"})
    rows = {row.subkey: row for row in differences(config)}
    echo, cavern = rows["历战余响"], rows["侵蚀隧洞"]
    assert (echo.title, echo.page, echo.page_title, echo.link) == (
        "历战余响副本", "echo", "历战余响", "task:echo#instance_names.历战余响")
    assert (cavern.title, cavern.page, cavern.link) == ("副本名称 · 侵蚀隧洞", "power", "task:power#instance_names")


def test_team_difference_identifies_character_and_technique():
    from module.accounts.differences import value_text

    first = value_text("forgottenhall_team1", [["Asta", -1]])
    second = value_text("forgottenhall_team1", [["Asta", 1]])
    assert first != second and "秘技" in first and "1" in second


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_actual_uid_is_rechecked_before_client_selection(config, store, monkeypatch):
    layers.set_enabled(store, config, True, logged_uid=A)
    check = Mock()
    monkeypatch.setattr(runtime, "check_client", check)
    monkeypatch.setattr(runtime, "gamereg_uid", lambda path: int(A))
    runtime.prepare(config, A, "daily", Mock(), store=AccountStore(store.root, role="task"))
    check.assert_not_called()
    # 启动前发现登录的是别的账号：先切号，切完仍不符才停止。
    monkeypatch.setattr(runtime, "gamereg_uid", lambda path: int(B))
    switched = Mock()
    monkeypatch.setattr(switching, "switch", switched)
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare_launch(config)
    assert error.value.reason == "account_mismatch"
    switched.assert_called_once_with(config)
    check.assert_not_called()


@pytest.fixture
def client(config, store, monkeypatch):
    """假的客户端：actual[0] 是注册表里登录的 UID，calls 记录动作顺序。"""
    layers.set_enabled(store, config, True, logged_uid=A)
    state = {"uid": B, "calls": [], "import_ok": True}

    def uid(*_):
        return int(state["uid"]) if state["uid"] else None

    for target in (gameaccount, runtime, switching):
        monkeypatch.setattr(target, "gamereg_uid", uid)
    monkeypatch.setattr(gameaccount, "get_reg_path", lambda *_: gameaccount.reg_path_cn)
    monkeypatch.setattr(gameaccount, "server_for_path", lambda *_: "cn")
    monkeypatch.setattr(gameaccount, "local_settings", lambda _: {"画质": (b"1", 3)})
    monkeypatch.setattr(gameaccount, "restore_settings", lambda *_: state["calls"].append("settings"))
    monkeypatch.setattr(snapshots, "_idle", lambda: state["calls"].append("idle"))
    monkeypatch.setattr(switching, "close_clients", lambda: state["calls"].append("close"))

    def fake_import(tmp):
        state["calls"].append("import")
        if state["import_ok"] is None:
            raise OSError("拒绝访问")
        if state["import_ok"]:
            state["uid"] = A if Path(tmp).read_bytes() == snapshot(A) else B

    monkeypatch.setattr(gameaccount, "gamereg_import", fake_import)
    return state


def worker(store):
    return AccountStore(store.root, role="task")


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_selected_account_is_switched_before_launch(config, store, client):
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    assert client["calls"] == []  # 准备阶段只检查，不动游戏
    runtime.prepare_launch(config)
    assert client["calls"] == ["close", "idle", "import", "settings"] and client["uid"] == A
    runtime.verify_ready(config)
    config.save_timestamp("last_run_timestamp")
    assert store.read(A, "state.yaml")["last_run_timestamp"] and not store.read(B, "state.yaml")
    # 已经是目标账号时什么都不做。
    client["calls"].clear()
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    assert client["calls"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_wrong_account_after_switch_never_writes(config, store, client):
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    client["uid"] = B  # 例如登录过期后，用户在登录页选了别的账号
    with pytest.raises(runtime.AccountError) as error:
        runtime.verify_ready(config)
    assert error.value.reason == "account_mismatch"
    with pytest.raises(runtime.AccountError):
        config.save_timestamp("last_run_timestamp")
    assert not switching.renew(config)
    assert store.path(A, "login.reg").read_bytes() == snapshot(A)


@pytest.mark.parametrize(
    "fault, reason, calls",
    [
        ("missing", "account_no_login", []),
        ("damaged", "account_switch_failed", []),
        ("other_account", "account_switch_failed", []),
        ("server", "account_server_mismatch", []),
        ("close", "account_switch_failed", []),
        ("running", "account_switch_failed", ["close"]),
        ("import", "account_switch_failed", ["close", "idle", "import", "settings"]),
        ("unchanged", "account_switch_failed", ["close", "idle", "import", "settings"]),
        ("stopped", None, ["close"]),
    ],
)
@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_switch_faults_keep_the_game_when_they_can(config, store, client, monkeypatch, fault, reason, calls):
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    path = store.path(A, "login.reg")
    if fault == "missing":
        path.unlink()
    elif fault == "damaged":
        path.write_bytes(b"broken")
    elif fault == "other_account":
        path.write_bytes(snapshot(B))
    elif fault == "server":
        monkeypatch.setattr(gameaccount, "get_reg_path", lambda *_: gameaccount.reg_path_oversea)
    elif fault == "close":
        def refuse():
            raise runtime.AccountError("account_switch_failed", "关不掉")
        monkeypatch.setattr(switching, "close_clients", refuse)
    elif fault == "running":
        def busy():
            raise snapshots.SnapshotError("game_running", "请关闭游戏")
        monkeypatch.setattr(snapshots, "_idle", busy)
    elif fault in ("import", "unchanged"):
        client["import_ok"] = None if fault == "import" else False
    elif fault == "stopped":
        from utils.pause import RunStopRequested, pause_ctl
        monkeypatch.setattr(pause_ctl, "check_stop", Mock(side_effect=RunStopRequested()))
    expected = runtime.AccountError
    if fault == "stopped":
        from utils.pause import RunStopRequested
        expected = RunStopRequested
    with pytest.raises(expected) as error:
        runtime.prepare_launch(config)
    assert client["calls"] == calls
    if reason:
        assert error.value.reason == reason
    assert client["uid"] == B and not store.read(B, "state.yaml")


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_missing_snapshot_fails_before_anything_heavy(config, store, client, monkeypatch):
    store.path(A, "login.reg").unlink()
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare(config, A, "main", Mock(), store=worker(store))
    assert error.value.reason == "account_no_login" and client["calls"] == []
    # 客户端从没登录过、又保存了账号密码时，交给登录页。
    client["uid"] = None
    monkeypatch.setattr(AccountStore, "password_status", lambda *_: "saved")
    store.update(A, auto_login=True)
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    assert client["calls"] == []


@pytest.mark.parametrize("stuck", [False, True])
def test_closing_the_game_is_bounded(monkeypatch, stuck):
    import psutil

    process = Mock()
    alive = [[process], [process] if stuck else []]
    monkeypatch.setattr(switching, "running_clients", Mock(side_effect=[[(process, "game.exe")], []]))
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout: ([], alive.pop(0)))
    monkeypatch.setattr(switching.time, "sleep", lambda _: None)
    if stuck:
        with pytest.raises(runtime.AccountError) as error:
            switching.close_clients()
        assert error.value.reason == "account_switch_failed"
    else:
        switching.close_clients()
    process.terminate.assert_called_once()
    process.kill.assert_called_once()


@pytest.mark.parametrize("twin", [False, True])
@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_snapshot_is_renewed_once_after_the_identity_is_verified(config, store, client, monkeypatch, twin):
    if twin:
        monkeypatch.setenv("MARCH7TH_DESKTOP_TWIN", "1")
    client["uid"] = A
    fresh = snapshot(A).decode("utf-16") + '"token"="new"\r\n'
    exported = Mock(side_effect=lambda path, _: Path(path).write_bytes(fresh.encode("utf-16")))
    monkeypatch.setattr(gameaccount, "gamereg_export", exported)
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    assert not switching.renew(config)  # 还没核对 UID
    runtime.verify_ready(config)
    assert switching.renew(config) and not switching.renew(config)
    exported.assert_called_once()
    assert store.path(A, "login.reg").read_bytes() == fresh.encode("utf-16")
    assert store.path(A, "login.reg").with_suffix(".reg.bak").read_bytes() == snapshot(A)
    assert store.read(A, "state.yaml")["snapshot_saved_at"]


@pytest.mark.parametrize("case", ["expired", "no_snapshot", "export_fails", "unbound"])
@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_snapshot_is_kept_when_it_should_not_be_renewed(config, store, client, monkeypatch, case):
    client["uid"] = A
    exported = Mock(side_effect=OSError("拒绝访问"))
    monkeypatch.setattr(gameaccount, "gamereg_export", exported)
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.verify_ready(config)
    if case == "expired":
        runtime.mark_expired(config)
    elif case == "no_snapshot":
        store.path(A, "login.reg").unlink()
    elif case == "unbound":
        config.bind_account(None)
    assert not switching.renew(config)
    assert exported.called == (case == "export_fails")
    if case == "no_snapshot":
        assert not store.path(A, "login.reg").exists()
    else:
        assert store.path(A, "login.reg").read_bytes() == snapshot(A)


HINT = "155******08"


@pytest.mark.parametrize(("method", "server", "case", "expected"), [
    ("game", "cn", "no_hint", "no_hint"),
    ("snapshot", "cn", "missing", "missing"),
    ("snapshot", "cn", "stale", "stale"),
    ("snapshot", "cn", "stale_mtime", "stale"),
    ("game", "cn", "expired", "expired"),
    ("snapshot", "cn", "expired", "expired"),
    ("game", "cn", "invalid_path", "path"),
    ("snapshot", "cn", "wrong_server", "path"),
    ("game", "cn", "ready", None),
    ("snapshot", "cn", "ready", None),
    ("game", "cn", "excluded", None),
    ("game", "global", "ready", None),
])
def test_cli_status_account_issues(config, store, tmp_path, monkeypatch, method, server, case, expected):
    client = tmp_path / "StarRail.exe"
    client.touch()
    store.set_switch_method(method)
    store.update(A, name="开拓者 · 主号", server=server, game_path=str(client),
                 login_hint="" if case in ("no_hint", "expired") else HINT, rotate=case != "excluded")
    # 同时留下较低优先级的路径问题，核对 expired/no_hint/missing/stale 不被覆盖。
    if case not in ("ready", "excluded", "wrong_server"):
        client.unlink()
    if case == "missing" or (method == "game" and server == "cn" and case in ("expired", "ready")):
        store.path(A, "login.reg").unlink()
    if case == "expired":
        store.modify(A, "state.yaml", lambda state: state.update(login_status="expired"))
    if case in ("stale", "stale_mtime"):
        since = store.path(A, "login.reg").stat().st_mtime + 10
        store.edit_index(lambda index: index.update(snapshot_since=since))
        if case == "stale":
            store.modify(A, "state.yaml", lambda state: state.update(snapshot_saved_at=since - 1))
    monkeypatch.setattr(status, "server_for_path", lambda path: "global" if case == "wrong_server" else server)
    # CLI 不允许扫描记录、取当前登录或读取密码状态。
    blocked = Mock(side_effect=AssertionError("账号状态查询不应访问运行记录、当前登录或密码"))
    monkeypatch.setattr(status, "_history", blocked)
    monkeypatch.setattr(status.runs, "list_run_ids", blocked)
    monkeypatch.setattr(status, "current_login", blocked)
    monkeypatch.setattr(store, "password_status", blocked)
    result = status.cli_status(config, store)
    assert result["switch_methods"] == {"cn": method}
    row = next(row for row in result["list"] if row["uid"] == A)
    assert row == {
        "uid": A, "name": "开拓者 · 主号", "rotate": case != "excluded", "server": server,
        "switch_method": "snapshot" if server == "global" else method, "issue": expected,
    }
    # 账号页仍把不参与轮流显示为 excluded，其他问题保持同一优先级。
    monkeypatch.setattr(status, "_history", lambda *args: ({}, {}))
    monkeypatch.setattr(store, "password_status", lambda uid: "none")
    listed = next(row for row in status.list_accounts(config, store, logged_uid=A, records=[]) if row["uid"] == A)
    assert listed["status"] == (expected or ("excluded" if case == "excluded" else "idle"))
    assert "issue" not in listed


@pytest.mark.parametrize("result", ["running", "success", "failed"])
def test_cli_status_ignores_daily_results(config, store, monkeypatch, result):
    store.set_switch_method("game")
    now = status.datetime(2026, 11, 24, 8)
    history = ({A: result}, {}) if result == "running" else (
        {}, {(A, status.game_day(now, config.shared_value("refresh_hour", 4))): (None, result, "sample", None)})
    monkeypatch.setattr(status, "_history", lambda *args: history)
    listed = next(row for row in status.list_accounts(config, store, now=now, logged_uid=A, records=[]) if row["uid"] == A)
    assert listed["status"] == result
    row = next(row for row in status.cli_status(config, store)["list"] if row["uid"] == A)
    assert row["issue"] == "no_hint"


@pytest.mark.parametrize("failure", [OSError("unreadable"), ValueError("invalid")])
@pytest.mark.parametrize("operation", ["index", "read"])
def test_cli_status_unavailable(config, store, monkeypatch, failure, operation):
    monkeypatch.setattr(store, operation, Mock(side_effect=failure))
    assert status.cli_status(config, store) == {
        "effective": False, "enabled": False, "current": None, "switch_methods": {},
        "list": [], "unavailable": True,
    }


def test_switch_method_defaults_and_login_hints(tmp_path, config, store):
    fresh = AccountStore(tmp_path / "fresh", role="ui")
    assert fresh.index()["switch_methods"] == {"cn": "game"}  # 新安装默认在游戏登录框里切换
    # 测试版里已经保存过快照的账号继续用快照，并写进账号列表。
    assert store.index()["switch_methods"] == {"cn": "snapshot"}
    assert "switch_methods" in store.index_path.read_text(encoding="utf-8")
    assert switch_method(store.index(), "global") == "snapshot"
    store.update(A, login_hint="15512345608")
    assert store.account(A)["login_hint"] == HINT
    with pytest.raises(ValueError):
        store.update(A, login_hint="155")
    # 米游社登录的账号可能是中文昵称，照登录记录原样保存。
    store.update(A, login_hint="昵称")
    assert store.account(A)["login_hint"] == "昵称"
    store.update(A, login_hint=HINT)
    store.add("100000123", server="cn", login_hint=HINT, name="")
    row = store.account("100000123")
    assert row["login_hint"] == HINT and row["name"] == masked_uid("100000123")
    assert not store.path("100000123", "login.reg").exists()
    store.set_switch_method("game")
    rows = {row["uid"]: row for row in status.list_accounts(config, store, logged_uid=A, records=[])}
    assert rows[B]["status"] == "no_hint" and rows[B]["switch_method"] == "game"
    assert rows[A]["status"] != "no_hint"


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_in_game_switch_never_touches_the_registry(config, store, client, monkeypatch):
    store.set_switch_method("game")
    store.update(A, login_hint="15512345608")
    store.path(A, "login.reg").unlink()  # 在游戏登录框里切换不需要快照
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    layer = config._account_layer
    assert client["calls"] == ["close"] and client["uid"] == B
    assert layer.switch_method == "game" and layer.login_switch == "logout" and layer.previous_uid == B
    # 进入游戏前注册表还是上一个账号；登录页属于目标账号，记过期、取密码都不因此拒绝。
    monkeypatch.setattr("module.config.cfg", config)
    monkeypatch.setattr(runtime, "AccountStore", lambda: store)
    assert runtime.load_acc_and_pwd(int(B)) == (None, None)
    runtime.mark_expired(config)
    assert store.read(A, "state.yaml")["login_status"] == "expired"
    waited = []

    def enter_world(seconds):
        waited.append(seconds)
        client["uid"] = A  # 进入游戏后注册表才变成目标账号

    monkeypatch.setattr(runtime.time, "sleep", enter_world)
    runtime.verify_ready(config)
    assert waited and layer.login_switch == "done"
    assert store.read(A, "state.yaml")["login_status"] == "ready"
    assert not switching.renew(config)  # 不导出快照
    config.save_timestamp("last_run_timestamp")
    assert store.read(A, "state.yaml")["last_run_timestamp"] and not store.read(B, "state.yaml")


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_in_game_switch_refuses_a_third_account(config, store, client, monkeypatch):
    store.set_switch_method("game")
    store.update(A, login_hint=HINT)
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    client["uid"] = "100000123"
    monkeypatch.setattr(runtime.time, "sleep", Mock(side_effect=AssertionError("不应等待")))
    with pytest.raises(runtime.AccountError) as error:
        runtime.verify_ready(config)
    assert error.value.reason == "account_mismatch"


@pytest.mark.parametrize("case", ["no_hint", "touch"])
@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_in_game_switch_checks_before_closing_the_game(config, store, client, monkeypatch, case):
    store.set_switch_method("game")
    if case == "touch":
        store.update(A, login_hint=HINT)
        monkeypatch.setattr("module.config.platform.get_ui_profile", lambda *_: SimpleNamespace(name="touch_720"))
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare(config, A, "main", Mock(), store=worker(store))
    assert error.value.reason == ("account_no_login_record" if case == "no_hint" else "account_unsupported")
    assert client["calls"] == []


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_signed_in_target_keeps_the_game_and_only_guards_the_login_box(config, store, client):
    store.set_switch_method("game")
    client["uid"] = A
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    assert client["calls"] == [] and config._account_layer.login_switch == "keep"


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_old_snapshots_need_resaving_after_switching_back(config, store, client):
    store.set_switch_method("game")
    store.set_switch_method("snapshot")
    since = store.index()["snapshot_since"]
    with pytest.raises(runtime.AccountError) as error:
        runtime.prepare(config, A, "main", Mock(), store=worker(store))
    assert error.value.reason == "stale_snapshot" and client["calls"] == []
    rows = {row["uid"]: row for row in status.list_accounts(config, store, logged_uid=B, records=[])}
    assert rows[A]["status"] == "stale" and rows[A]["stale_snapshot"]
    # 重新保存过的快照照常写回。
    os.utime(store.path(A, "login.reg"), (since + 1, since + 1))
    runtime.prepare(config, A, "main", Mock(), store=worker(store))
    runtime.prepare_launch(config)
    assert client["uid"] == A


@pytest.mark.skipif(sys.platform != "win32", reason="需要 Windows 本地账号开关生效")
def test_renamed_echo_compatible_across_account_layers_and_differences(config, store):
    old, new = "蛀星的旧靥", "蛀星的旧魇"
    config.config["instance_names"]["历战余响"] = old
    config.config["power_plan"] = [["历战余响", old, 2]]
    config.config["instance_teams"] = [{"instance_name": old, "team_number": 3}]
    config.save_config()

    layers.set_enabled(store, config, True, logged_uid=A)
    store.update(B, plan="independent")
    store.modify(
        B,
        "state.yaml",
        lambda s: s.update(power_progress={"base": [["历战余响", old, 2]], "remaining": [["历战余响", old, 1]]}),
    )
    config.bind_account(B, store=store)

    assert config.shared_value("instance_names")["历战余响"] == new
    assert config.instance_names["历战余响"] == new
    assert config.power_plan == [["历战余响", new, 2]]
    assert config.instance_teams == [{"instance_name": new, "team_number": 3}]
    assert config.remaining_power_plan() == [["历战余响", new, 1]]

    # 修改独立账号的其他副本不应把旧名历战余响误写成账号覆盖，也不会产生假差异。
    updated = config.get_value("instance_names")
    updated["侵蚀隧洞"] = "霜风之径"
    config.set_value("instance_names", updated)
    assert config.account_overrides(B, store=store)["instance_names"] == {"侵蚀隧洞": "霜风之径"}
    diff_subkeys = {(d.key, d.subkey) for d in differences(config, B, store=store)}
    assert diff_subkeys == {("instance_names", "侵蚀隧洞")}

    # 保存与共享规范化后等价的 power_plan / instance_teams 不应写入账号覆盖。
    config.set_values({"power_plan": [["历战余响", new, 2]], "instance_teams": [{"instance_name": new, "team_number": 3}]})
    assert "power_plan" not in config.account_overrides(B, store=store)
    assert "instance_teams" not in config.account_overrides(B, store=store)

    # 账号计划中若存有旧名且与共享不同，未绑定读取和差异展示都应看到新名。
    config.bind_account(None, store=store)
    config.config["instance_names"]["历战余响"] = "毁灭的开端"
    config.save_config()
    store.modify(B, "plan.yaml", lambda p: p.update(instance_names={"历战余响": old}))
    assert config.account_value(B, "instance_names", store=store)["历战余响"] == new
    assert config.account_overrides(B, store=store)["instance_names"] == {"历战余响": new}
    (echo_diff,) = differences(config, B, store=store)
    assert echo_diff.subkey == "历战余响" and new in echo_diff.account_text and "碎星王虫" in echo_diff.account_text



def test_completed_retry_uses_bound_account_timestamp(config, store, monkeypatch):
    from datetime import datetime, timedelta

    from module.overview.plan import completed_retry_state

    monkeypatch.setattr(layers, "sys", SimpleNamespace(platform="win32"))
    config.set_value("currencywars_enable", True)
    layers.set_enabled(store, config, True, logged_uid=A)
    now = datetime(2026, 12, 9, 12)
    store.modify(A, "state.yaml", lambda data: data.update(
        currencywars_timestamp=(now - timedelta(hours=1)).timestamp()))
    for uid, expected in ((A, "done_week"), (B, None), (A, "done_week")):
        config.bind_account(uid, runtime=True, store=store)
        assert completed_retry_state("weekly_currencywars", config, now=now) == expected


def test_completed_retry_reason_uses_shared_translation(monkeypatch):
    from module.accounts import reasons

    translate = Mock(return_value="Already completed in this cycle")
    monkeypatch.setattr(reasons, "tr", translate)
    assert reasons.reason_text("retry_already_completed") == "Already completed in this cycle"
    translate.assert_called_once_with("本周期已完成")
