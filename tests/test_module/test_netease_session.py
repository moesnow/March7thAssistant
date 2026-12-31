"""网易登录态只在用户选择的位置保存，且不会把其他站点状态带入导出文件。"""
import json
import os

import pytest

from module.game import netease_session as session


@pytest.fixture
def state():
    return {"cookies": [
        {"name": "session", "value": "test-cookie-only", "domain": ".163.com", "path": "/"},
        {"name": "unrelated", "value": "discard", "domain": "example.org", "path": "/"},
        {"name": "unrelated", "value": "discard", "domain": "mail.163.com", "path": "/"},
    ], "origins": [
        {"origin": session.ORIGIN, "localStorage": [{"name": "NCG-token", "value": "test-only"}]},
        {"origin": "https://example.org", "localStorage": [{"name": "private", "value": "discard"}]},
    ]}


def test_import_export_filters_origins_and_keeps_private_permissions(isolated_layout, tmp_path, state):
    source = tmp_path / "source.json"
    source.write_text(json.dumps(state), encoding="utf-8")
    session.import_state(source)
    saved = session.read_state(session.state_path())
    assert [o["origin"] for o in saved["origins"]] == [session.ORIGIN]
    assert [c["name"] for c in saved["cookies"]] == ["session"]
    target = tmp_path / "export" / "netease-state.json"
    session.export_state(target)
    assert json.loads(target.read_text(encoding="utf-8")) == saved
    assert not list(target.parent.glob("*.tmp"))
    if os.name != "nt":
        assert target.stat().st_mode & 0o777 == 0o600
        assert session.state_path().stat().st_mode & 0o777 == 0o600
        assert session.profile_dir().stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("content", ['{"NCG-token":"do-not-log"', '{}', '[]', 'null', '{"origins":null}'])
def test_bad_import_does_not_replace_existing_state_or_echo_content(isolated_layout, tmp_path, state, content):
    session.write_state(session.state_path(), state)
    before = session.state_path().read_bytes()
    source = tmp_path / "bad.json"
    source.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as caught:
        session.import_state(source)
    assert "do-not-log" not in str(caught.value)
    assert session.state_path().read_bytes() == before


def test_browser_session_prevents_import_until_released(isolated_layout, tmp_path, state):
    source = tmp_path / "source.json"
    session.write_state(source, state)
    with session.session_lock():
        with pytest.raises(ValueError, match="正在使用"):
            session.import_state(source)
    session.import_state(source)
    assert session.state_path().is_file()


def test_oversize_state_rejected_without_loading_body(tmp_path, monkeypatch):
    monkeypatch.setattr(session, "MAX_STATE_BYTES", 10)
    source = tmp_path / "large.json"
    source.write_bytes(b"x" * 11)
    with pytest.raises(ValueError, match="无法读取"):
        session.read_state(source)
