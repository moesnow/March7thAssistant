import logging
import os
from pathlib import Path
import struct
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from module.config import cfg
from module.gacha import fetch, update
from module.gacha.store import GachaStore
from tests.test_app.test_warp_import import data
from utils import paths

_HEADER_SIZE = 8192
_FILETIME_EPOCH_DELTA_US = 11644473600_000_000


def _make_block_file(entry_size: int, max_entries: int, *, this_file: int, next_file: int = 0) -> bytearray:
    buf = bytearray(_HEADER_SIZE + entry_size * max_entries)
    struct.pack_into("<IIhhiii", buf, 0, 0xC104CAC3, 0x00020000, this_file, next_file, entry_size, 0, max_entries)
    return buf


def _set_alloc(buf: bytearray, start_block: int, count: int = 1, allocated: bool = True) -> None:
    for blk in range(start_block, start_block + count):
        byte_off = 0x50 + (blk // 8)
        mask = 1 << (blk % 8)
        if allocated:
            buf[byte_off] |= mask
        else:
            buf[byte_off] &= ~mask


def _write_key_blocks(
    buf: bytearray, entry_size: int, start_block: int, payload: bytes, *, allocated: bool = True
) -> tuple[int, int]:
    num_blocks = max(1, (len(payload) + entry_size - 1) // entry_size)
    assert num_blocks <= 4
    off = _HEADER_SIZE + start_block * entry_size
    buf[off:off + len(payload)] = payload
    _set_alloc(buf, start_block, num_blocks, allocated=allocated)
    return num_blocks, len(payload)


def _make_addr(file_type: int, num_blocks: int, file_num: int, start_block: int) -> int:
    return (
        0x80000000
        | ((file_type & 0x7) << 28)
        | (((num_blocks - 1) & 0x3) << 24)
        | ((file_num & 0xFF) << 16)
        | (start_block & 0xFFFF)
    )


def _write_entry_store(
    d1: bytearray,
    slot: int,
    *,
    unix_ts: float,
    key_len: int,
    long_key: int,
    state: int = 0,
    allocated: bool = True,
) -> None:
    ctime = int(unix_ts * 1_000_000) + _FILETIME_EPOCH_DELTA_US
    off = _HEADER_SIZE + slot * 256
    struct.pack_into("<IIIiiiQiI", d1, off, 0x12345678, 0, 0, 0, 0, state, ctime, key_len, long_key)
    _set_alloc(d1, slot, 1, allocated=allocated)


def _gacha_url(
    authkey: str,
    *,
    host: str = "public-operation-hkrpg.mihoyo.com",
    path: str = "/common/hkrpg_gacha_record/api/getGachaLog",
    game_biz: str = "hkrpg_cn",
    extra: str = "",
) -> str:
    pad = "x" * 950  # Realistic ~1150B key spanning 2x1KB blocks in data_2.
    return (
        f"https://{host}{path}?authkey_ver=1&sign_type=2&auth_appid=webview_gacha"
        f"&lang=zh-cn&authkey={authkey}&game_biz={game_biz}&pad={pad}{extra}"
    )


def _cache_dir(root: Path, version: str | None = "2.54.0.0") -> Path:
    base = root / "StarRail_Data" / "webCaches"
    cd = (base / version / "Cache" / "Cache_Data") if version else (base / "Cache" / "Cache_Data")
    cd.mkdir(parents=True, exist_ok=True)
    return cd


def _put_single_entry_cache(
    root: Path, authkey: str, ts: float, *, host: str = "public-operation-hkrpg.mihoyo.com",
    game_biz: str = "hkrpg_cn", version: str | None = "2.54.0.0"
) -> Path:
    cd = _cache_dir(root, version=version)
    d1 = _make_block_file(256, 8, this_file=1)
    d2 = _make_block_file(1024, 16, this_file=2)
    url = _gacha_url(authkey, host=host, game_biz=game_biz)
    n, length = _write_key_blocks(d2, 1024, 2, b"1/0/" + url.encode("ascii"))
    _write_entry_store(d1, 0, unix_ts=ts, key_len=length, long_key=_make_addr(3, n, 2, 2))
    (cd / "data_1").write_bytes(d1)
    (cd / "data_2").write_bytes(d2)
    return cd


def test_prefers_newest_creation_time_over_higher_block_offset_and_ignores_evicted(tmp_path):
    cd = _cache_dir(tmp_path)
    d1 = _make_block_file(256, 32, this_file=1)
    d2 = _make_block_file(1024, 256, this_file=2)

    # Older live entry placed at a high offset (blk=100).
    old_url = _gacha_url("EXPIRED_HIGH_OFFSET_KEY")
    n_old, l_old = _write_key_blocks(d2, 1024, 100, b"1/0/" + old_url.encode("ascii"))
    _write_entry_store(d1, 1, unix_ts=1790000000.0, key_len=l_old, long_key=_make_addr(3, n_old, 2, 100))

    # Evicted/unallocated ghost entry sitting at the very tail of data_2 (blk=200).
    ghost_url = _gacha_url("GHOST_EVICTED_TAIL_KEY")
    n_ghost, l_ghost = _write_key_blocks(d2, 1024, 200, b"1/0/" + ghost_url.encode("ascii"), allocated=False)
    _write_entry_store(
        d1, 2, unix_ts=1799000000.0, key_len=l_ghost, long_key=_make_addr(3, n_ghost, 2, 200),
        state=1, allocated=False,
    )

    # Brand-new entry allocated into a recycled low-offset hole (blk=6).
    fresh_url = _gacha_url("FRESH_RECYCLED_LOW_BLOCK_KEY")
    n_fresh, l_fresh = _write_key_blocks(d2, 1024, 6, b"1/0/" + fresh_url.encode("ascii"))
    _write_entry_store(d1, 3, unix_ts=1796511532.0, key_len=l_fresh, long_key=_make_addr(3, n_fresh, 2, 6))

    (cd / "data_1").write_bytes(d1)
    (cd / "data_2").write_bytes(d2)

    client = fetch.WarpClient()
    candidates = client.get_candidates_from_game_dir(tmp_path / "StarRail_Data")
    assert [c.authkey for c in candidates] == ["FRESH_RECYCLED_LOW_BLOCK_KEY", "EXPIRED_HIGH_OFFSET_KEY"]
    assert candidates[0].block == 6 and candidates[0].source == "data_1"
    assert client.get_url_from_cache_text(tmp_path / "StarRail_Data") == fresh_url

    # When data_1 is missing or corrupted, raw fallback still demotes the unallocated ghost block at blk=200.
    (cd / "data_1").write_bytes(b"corrupted header")
    fallback = client.get_candidates_from_game_dir(tmp_path / "StarRail_Data")
    assert fallback[0].authkey != "GHOST_EVICTED_TAIL_KEY"
    assert fallback[-1].authkey == "GHOST_EVICTED_TAIL_KEY" and not fallback[-1].allocated


def test_clean_url_boundary_prevents_cross_block_authkey_pollution_and_truncation(tmp_path):
    cd = _cache_dir(tmp_path)
    d2 = _make_block_file(1024, 32, this_file=2)

    # Preceding block holds a non-gacha in-game webview URL (return37 / csc) separated only by NUL bytes (no \n).
    event_url = (
        "https://api-takumi.mihoyo.com/event/return/index?game_biz=hkrpg_cn"
        "&auth_appid=return37&authkey=WRONG_EVENT_AUTHKEY_EXPIRED"
    )
    _write_key_blocks(d2, 1024, 10, b"1/0/" + event_url.encode("ascii"))

    gacha_url = _gacha_url(
        "CLEAN_GACHA_AUTHKEY",
        host="webstatic.mihoyo.com",
        path="/hkrpg/event/e20211215gacha-v2/index.html",
        game_biz="hkrpg_cn",
    )
    _write_key_blocks(d2, 1024, 12, b"1/0/" + gacha_url.encode("ascii"))
    (cd / "data_2").write_bytes(d2)

    client = fetch.WarpClient()
    url = client.get_url_from_cache_text(tmp_path / "StarRail_Data")
    assert url == gacha_url
    assert "\x00" not in url
    domain, query = client.remove_query_params(url)
    params = parse_qs(query)
    assert domain == "https://public-operation-hkrpg.mihoyo.com"
    assert params["auth_appid"] == ["webview_gacha"]
    assert params["authkey"] == ["CLEAN_GACHA_AUTHKEY"]
    assert params["game_biz"] == ["hkrpg_cn"]


def test_scrolled_warp_history_cache_does_not_anchor_gacha_log_requests(monkeypatch):
    """游戏内「跃迁记录」翻页后，缓存 URL 会带上 page/size/begin_id。

    这些是浏览器的分页状态，不是接口参数：begin_id 会让服务端只返回锚点附近的记录，
    下一页直接为空，于是更新永远只能拿到一页。请求侧必须把它们全部剔除。
    """
    client = fetch.WarpClient()
    url = _gacha_url(
        "SCROLLED_AUTHKEY",
        extra="&page=134&size=5&gacha_type=11&end_id=1765937400015748572"
              "&begin_id=1765937400015748572",
    )
    domain, query = client.remove_query_params(url)
    params = parse_qs(query)
    assert domain == "https://public-operation-hkrpg.mihoyo.com"
    assert params["authkey"] == ["SCROLLED_AUTHKEY"]
    for dropped in ("page", "size", "gacha_type", "end_id", "begin_id"):
        assert dropped not in params

    requested = []

    class _Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"retcode": 0, "data": {"list": [], "region_time_zone": 8}}

    def fake_get(request_url, timeout=None):
        requested.append(request_url)
        return _Response()

    monkeypatch.setattr(fetch.requests, "get", fake_get)
    client.get_gacha_log(domain, "11", query, 1, 20, 0)

    assert len(requested) == 1
    assert "begin_id" not in requested[0]
    assert "&page=1&" in requested[0]
    assert "&size=20&" in requested[0]


def test_supports_data_3_chained_data_1_and_direct_cache_layout(tmp_path):
    cd = _cache_dir(tmp_path, version=None)  # webCaches/Cache/Cache_Data
    d1 = _make_block_file(256, 8, this_file=1, next_file=4)
    d4 = _make_block_file(256, 8, this_file=4, next_file=0)
    d2 = _make_block_file(1024, 16, this_file=2)
    d3 = _make_block_file(4096, 8, this_file=3)

    older_url = _gacha_url("DATA2_OLDER_KEY")
    n2, l2 = _write_key_blocks(d2, 1024, 2, b"1/0/" + older_url.encode("ascii"))
    _write_entry_store(d1, 0, unix_ts=1790000000.0, key_len=l2, long_key=_make_addr(3, n2, 2, 2))

    newer_url = _gacha_url("DATA3_CHAINED_NEWER_KEY", extra="&extra=" + ("y" * 2500))
    n3, l3 = _write_key_blocks(d3, 4096, 1, b"1/0/" + newer_url.encode("ascii"))
    _write_entry_store(d4, 0, unix_ts=1796512000.0, key_len=l3, long_key=_make_addr(4, n3, 3, 1))

    (cd / "data_1").write_bytes(d1)
    (cd / "data_4").write_bytes(d4)
    (cd / "data_2").write_bytes(d2)
    (cd / "data_3").write_bytes(d3)

    candidates = fetch.WarpClient().get_candidates_from_game_dir(tmp_path / "StarRail_Data")
    assert [c.authkey for c in candidates] == ["DATA3_CHAINED_NEWER_KEY", "DATA2_OLDER_KEY"]
    assert candidates[0].version == "default"


@pytest.fixture
def fake_home(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    monkeypatch.delenv("WINEPREFIX", raising=False)
    monkeypatch.setattr(fetch.os.path, "expanduser", lambda p: str(fake_home) + p[1:] if p.startswith("~") else p)
    return fake_home


def test_detect_game_locale_parses_player_logs_and_configured_game_path(tmp_path, fake_home):
    cn_log = fake_home / "AppData/LocalLow/miHoYo/崩坏：星穹铁道/Player.log"
    os_log = fake_home / "AppData/LocalLow/Cognosphere/Star Rail/Player.log"
    cn_log.parent.mkdir(parents=True)
    os_log.parent.mkdir(parents=True)
    # Include invalid UTF-8 bytes to verify errors='ignore' resilience.
    cn_log.write_bytes(
        b"Loading player data from C:/Games [CN]/StarRail_Data/data.unity3d\n"
        b"bad-utf8:\xff\xfe\n"
        b"C:/Games [CN]/StarRail_Data/StreamingAssets\n"
    )
    os_log.write_text("TelemetryInterface path:D:\\Games [Global]\\StarRail_Data\\SDKCaches\n", encoding="utf-8")

    cfg_root = tmp_path / "Configured [Alt]"
    (cfg_root / "StarRail_Data").mkdir(parents=True)

    locales = fetch.WarpClient(game_path=str(cfg_root / "StarRail.exe")).detect_game_locale()
    assert locales is not None and len(locales) == 3
    normalized = [Path(loc.replace("\\", "/")).as_posix() for loc in locales]
    assert "C:/Games [CN]/StarRail_Data" in normalized
    assert "D:/Games [Global]/StarRail_Data" in normalized
    assert str(cfg_root / "StarRail_Data").replace("\\", "/") in normalized


@pytest.mark.skipif(sys.platform == "win32", reason="wine prefix discovery only runs off Windows")
def test_detect_game_locale_maps_wine_prefix_player_log_via_dosdevices(tmp_path, fake_home):
    prefix = fake_home / ".wine"
    (prefix / "dosdevices").mkdir(parents=True)
    # wine 的 z: 按惯例指向宿主根目录；这里指到 tmp_path 便于断言。
    os.symlink(tmp_path, prefix / "dosdevices" / "z:")
    (tmp_path / "games/Star Rail/Game/StarRail_Data").mkdir(parents=True)
    log_file = prefix / "drive_c/users/player/AppData/LocalLow/miHoYo/崩坏：星穹铁道/Player.log"
    log_file.parent.mkdir(parents=True)
    log_file.write_text(
        # 正斜杠与反斜杠两种日志形式都要归一成同一个宿主目录；缺失盘符的记录被忽略。
        "Loading player data from Z:/games/Star Rail/Game/StarRail_Data/data.unity3d\n"
        "WwiseUnity: Setting Plugin DLL path to: Z:\\games\\Star Rail\\Game\\StarRail_Data\\Plugins\n"
        "dead drive Q:/missing/StarRail_Data/\n",
        encoding="utf-8",
    )

    locales = fetch.WarpClient().detect_game_locale()
    assert locales == [str(tmp_path / "games/Star Rail/Game/StarRail_Data")]


def _make_wine_game(prefix, root):
    (prefix / "dosdevices").mkdir(parents=True)
    os.symlink(root.parent, prefix / "dosdevices" / "z:")
    (root / "StarRail_Data").mkdir(parents=True)
    log_file = prefix / "drive_c/users/player/AppData/LocalLow/Cognosphere/Star Rail/Player.log"
    log_file.parent.mkdir(parents=True)
    log_file.write_text(f"Loading player data from Z:/{root.name}/StarRail_Data/data.unity3d\n", encoding="utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="wine prefix discovery only runs off Windows")
@pytest.mark.parametrize("explicit", [False, True])
def test_wineprefix_excludes_newer_default_game_only_when_selected(tmp_path, fake_home, monkeypatch, explicit):
    _make_wine_game(fake_home / ".wine", tmp_path / "default")
    _put_single_entry_cache(tmp_path / "default", "DEFAULT", 1796500001.0)
    prefix = fake_home / ".local/share/honkers-railway-launcher/prefix"
    _make_wine_game(prefix, tmp_path / "selected")
    _put_single_entry_cache(tmp_path / "selected", "SELECTED", 1796500000.0)
    if explicit:
        monkeypatch.setenv("WINEPREFIX", str(prefix))

    urls = fetch.WarpClient().get_urls()
    expected = ["SELECTED"] if explicit else ["DEFAULT", "SELECTED"]
    assert [parse_qs(urlparse(u).query)["authkey"][0] for u in urls] == expected


def test_windows_ignores_inherited_wineprefix(tmp_path, fake_home, monkeypatch):
    monkeypatch.setenv("WINEPREFIX", str(tmp_path / "other"))
    monkeypatch.setattr(fetch, "sys", SimpleNamespace(platform="win32"))
    (tmp_path / "StarRail_Data").mkdir()
    client = fetch.WarpClient(game_path=tmp_path / "StarRail.exe")
    assert client.detect_game_locale() == [str(tmp_path / "StarRail_Data")]


@pytest.mark.skipif(sys.platform == "win32", reason="wine prefix discovery only runs off Windows")
def test_explicit_wineprefix_skips_other_sources_before_reading(tmp_path, fake_home, monkeypatch):
    prefix = tmp_path / "selected"
    (prefix / "dosdevices").mkdir(parents=True)
    monkeypatch.setenv("WINEPREFIX", str(prefix))
    # 所选前缀没有用户目录，不能尝试读取宿主日志、枚举其他前缀或查询独立配置的路径。
    monkeypatch.setattr(fetch, "_add_locales_from_player_log", lambda *a, **kw: pytest.fail("read host log"))
    monkeypatch.setattr(fetch.glob, "glob", lambda *a: pytest.fail("scanned other prefixes"))
    monkeypatch.setattr(fetch, "_configured_game_data_dir", lambda *a: pytest.fail("checked game_path"))
    assert fetch.WarpClient(game_path=tmp_path / "other").detect_game_locale() is None


@pytest.fixture
def expired_attempts(monkeypatch):
    tried = []

    def expired(url, *, timeout):
        tried.append(parse_qs(urlparse(url).query)["authkey"][0])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"retcode": -101, "message": "expired"})

    monkeypatch.setattr(fetch.requests, "get", expired)
    return tried


@pytest.mark.skipif(sys.platform == "win32", reason="wine prefix discovery only runs off Windows")
@pytest.mark.parametrize("scenario", ["invalid", "empty", "configured", "expired"])
def test_update_never_leaves_explicit_wineprefix(tmp_path, fake_home, monkeypatch, expired_attempts, scenario):
    prefix = tmp_path / "A"
    monkeypatch.setenv("WINEPREFIX", str(prefix))
    monkeypatch.setitem(cfg.config, "control_backend", "local")
    if scenario != "invalid":
        _make_wine_game(prefix, tmp_path / "selected")
    if scenario == "expired":
        # 本环境内仍可重试，耗尽后不能转向另一个环境。
        _put_single_entry_cache(tmp_path / "selected", "A1", 1796500002.0)
        _put_single_entry_cache(tmp_path / "selected", "A2", 1796500001.0, version="2.53.0.0")
    if scenario == "configured":
        monkeypatch.setitem(cfg.config, "game_path", str(tmp_path / "other" / "StarRail.exe"))
    else:
        _make_wine_game(fake_home / ".wine", tmp_path / "other")
    _put_single_entry_cache(tmp_path / "other", "B", 1796500000.0)

    store = GachaStore(paths.select(tmp_path / "store"))
    result = update.update_records(store)
    assert not result.success and result.uid is None
    assert expired_attempts == (["A1", "A2"] if scenario == "expired" else [])
    assert "WINEPREFIX" in result.reason
    assert not list(store.directory.glob("*.json"))


def test_cross_locale_picks_newer_global_over_older_cn_and_supports_brackets(tmp_path, monkeypatch):
    cn_root = tmp_path / "Games [CN]"
    os_root = tmp_path / "Games [Global]"
    cfg_root = tmp_path / "Configured [Alt]"

    _put_single_entry_cache(cn_root, "OLD_CN_KEY", 1790000000.0, host="public-operation-hkrpg.mihoyo.com", game_biz="hkrpg_cn")
    _put_single_entry_cache(
        os_root, "NEWER_OS_KEY", 1796000000.0,
        host="public-operation-hkrpg-sg.hoyoverse.com", game_biz="hkrpg_global",
    )
    _put_single_entry_cache(cfg_root, "NEWEST_CFG_KEY", 1796500000.0, host="public-operation-hkrpg.mihoyo.com", game_biz="hkrpg_cn")

    # Even when CN locale is listed first, Global (newer creation_time) wins.
    monkeypatch.setattr(
        fetch.WarpClient,
        "detect_game_locale",
        lambda self: [str(cn_root / "StarRail_Data"), str(os_root / "StarRail_Data")],
    )
    client = fetch.WarpClient()
    urls = client.get_urls()
    assert [parse_qs(urlparse(u).query)["authkey"][0] for u in urls] == ["NEWER_OS_KEY", "OLD_CN_KEY"]
    domain, _ = client.remove_query_params(urls[0])
    assert domain == "https://public-operation-hkrpg-sg.hoyoverse.com"

    # Including a third newer locale ranks all three globally by creation_time.
    monkeypatch.setattr(
        fetch.WarpClient,
        "detect_game_locale",
        lambda self: [str(cn_root / "StarRail_Data"), str(os_root / "StarRail_Data"), str(cfg_root / "StarRail_Data")],
    )
    urls_all = fetch.WarpClient().get_urls()
    assert [parse_qs(urlparse(u).query)["authkey"][0] for u in urls_all] == [
        "NEWEST_CFG_KEY", "NEWER_OS_KEY", "OLD_CN_KEY"
    ]


def test_data_2_extra_catches_allocated_key_missing_from_data_1(tmp_path):
    cd = _cache_dir(tmp_path)
    d1 = _make_block_file(256, 8, this_file=1)
    d2 = _make_block_file(1024, 32, this_file=2)

    tracked = _gacha_url("TRACKED_IN_D1_KEY")
    n1, l1 = _write_key_blocks(d2, 1024, 2, b"1/0/" + tracked.encode("ascii"))
    _write_entry_store(d1, 0, unix_ts=1796000000.0, key_len=l1, long_key=_make_addr(3, n1, 2, 2))

    # Allocated in data_2 during copy window, not yet referenced in data_1.
    untracked = _gacha_url("JUST_WRITTEN_D2_KEY")
    _write_key_blocks(d2, 1024, 8, b"1/0/" + untracked.encode("ascii"), allocated=True)

    (cd / "data_1").write_bytes(d1)
    (cd / "data_2").write_bytes(d2)

    cands = fetch.WarpClient().get_candidates_from_game_dir(tmp_path / "StarRail_Data")
    assert [c.authkey for c in cands] == ["TRACKED_IN_D1_KEY", "JUST_WRITTEN_D2_KEY"]
    assert cands[1].source == "data_2_extra"


def test_update_records_falls_back_on_initial_101_and_logs_without_secrets(tmp_path, monkeypatch):
    cd = _cache_dir(tmp_path)
    d1 = _make_block_file(256, 8, this_file=1)
    d2 = _make_block_file(1024, 32, this_file=2)

    newest_expired = _gacha_url("SECRET_EXPIRED_KEY_001")
    n1, l1 = _write_key_blocks(d2, 1024, 2, b"1/0/" + newest_expired.encode("ascii"))
    _write_entry_store(d1, 0, unix_ts=1796512000.0, key_len=l1, long_key=_make_addr(3, n1, 2, 2))

    valid_second = _gacha_url("SECRET_VALID_KEY_002")
    n2, l2 = _write_key_blocks(d2, 1024, 8, b"1/0/" + valid_second.encode("ascii"))
    _write_entry_store(d1, 1, unix_ts=1796511000.0, key_len=l2, long_key=_make_addr(3, n2, 2, 8))

    (cd / "data_1").write_bytes(d1)
    (cd / "data_2").write_bytes(d2)

    seen_authkeys = []

    def fake_get(url, *, timeout):
        qs = parse_qs(urlparse(url).query)
        ak = qs["authkey"][0]
        gtype = qs["gacha_type"][0]
        end = int(qs["end_id"][0])
        seen_authkeys.append((ak, gtype))
        if ak == "SECRET_EXPIRED_KEY_001":
            payload = {"retcode": -101, "message": "authkey timeout", "data": None}
        else:
            rows = (
                [dict(r, uid="987654321", lang="zh-cn", gacha_type="11")
                 for r in data((2, 1))["list"] if end == 0 or int(r["id"]) < end]
                if gtype == "11" else []
            )
            payload = {"retcode": 0, "message": "OK", "data": {"region_time_zone": 8, "list": rows}}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    monkeypatch.setattr(update, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(cfg.config, "control_backend", "local")
    monkeypatch.setattr(fetch.WarpClient, "detect_game_locale", lambda self: [str(tmp_path / "StarRail_Data")])
    monkeypatch.setattr(fetch.requests, "get", fake_get)
    monkeypatch.setattr(fetch, "time", SimpleNamespace(sleep=lambda _s: None, time=lambda: 1800000000))

    store = GachaStore(paths.select(tmp_path / "store"))
    logger = logging.getLogger("March7thAssistant")
    records = []

    class _Collect(logging.Handler):
        def emit(self, record):
            records.append(record.getMessage())

    handler = _Collect()
    prev_level = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    try:
        result = update.update_records(store)
    finally:
        logger.removeHandler(handler)
        logger.setLevel(prev_level)

    assert result.success and result.uid == "987654321" and result.added["11"] == 2
    assert seen_authkeys[0] == ("SECRET_EXPIRED_KEY_001", "11")
    assert seen_authkeys[1] == ("SECRET_VALID_KEY_002", "11")
    assert "SECRET_VALID_KEY_002" in result.link
    assert "SECRET_EXPIRED_KEY_001" not in result.link

    joined_logs = "\n".join(records)
    assert "SECRET_EXPIRED_KEY_001" not in joined_logs
    assert "SECRET_VALID_KEY_002" not in joined_logs
    assert "987654321" not in joined_logs
    assert "唯一候选=2" in joined_logs
    assert "尝试回退候选 2/2" in joined_logs


@pytest.mark.parametrize("scenario", ["mid_fetch_101", "non_auth_retcode", "all_expired_bounded", "fallback_post_auth_error"])
def test_update_records_fallback_boundaries(tmp_path, monkeypatch, scenario):
    cd = _cache_dir(tmp_path)
    d1 = _make_block_file(256, 16, this_file=1)
    d2 = _make_block_file(1024, 64, this_file=2)

    count = 7 if scenario == "all_expired_bounded" else 2
    for i in range(count):
        url = _gacha_url(f"KEY_{i}")
        blk = 2 + i * 4
        n, length = _write_key_blocks(d2, 1024, blk, b"1/0/" + url.encode("ascii"))
        _write_entry_store(d1, i, unix_ts=1796512000.0 - i * 60, key_len=length, long_key=_make_addr(3, n, 2, blk))

    (cd / "data_1").write_bytes(d1)
    (cd / "data_2").write_bytes(d2)

    tried_keys = []

    def fake_get(url, *, timeout):
        qs = parse_qs(urlparse(url).query)
        ak = qs["authkey"][0]
        gtype = qs["gacha_type"][0]
        end = int(qs["end_id"][0])
        tried_keys.append((ak, gtype))
        if scenario == "all_expired_bounded":
            payload = {"retcode": -101, "message": "authkey timeout", "data": None}
        elif scenario == "non_auth_retcode":
            payload = {"retcode": -110, "message": "visit too frequently", "data": None}
        elif scenario == "fallback_post_auth_error":
            if ak == "KEY_0":
                payload = {"retcode": -101, "message": "authkey timeout", "data": None}
            elif gtype == "11":
                rows = [dict(r, uid="111", lang="zh-cn", gacha_type="11") for r in data((1,))["list"] if end == 0 or int(r["id"]) < end]
                payload = {"retcode": 0, "message": "OK", "data": {"region_time_zone": 8, "list": rows}}
            else:
                payload = {"retcode": 9, "message": "server busy", "data": None}
        elif gtype == "11":
            rows = [dict(r, uid="111", lang="zh-cn", gacha_type="11") for r in data((1,))["list"] if end == 0 or int(r["id"]) < end]
            payload = {"retcode": 0, "message": "OK", "data": {"region_time_zone": 8, "list": rows}}
        else:
            payload = {"retcode": -101, "message": "authkey timeout", "data": None}
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    monkeypatch.setattr(update, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setitem(cfg.config, "control_backend", "local")
    monkeypatch.setattr(fetch.WarpClient, "detect_game_locale", lambda self: [str(tmp_path / "StarRail_Data")])
    monkeypatch.setattr(fetch.requests, "get", fake_get)
    monkeypatch.setattr(fetch, "time", SimpleNamespace(sleep=lambda _s: None, time=lambda: 1800000000))

    store = GachaStore(paths.select(tmp_path / "store"))
    result = update.update_records(store)

    assert not result.success
    assert not store.path("111").exists()
    if scenario == "all_expired_bounded":
        assert [ak for ak, _ in tried_keys] == ["KEY_0", "KEY_1", "KEY_2", "KEY_3", "KEY_4"]
        assert "身份认证已过期" in result.reason
    elif scenario == "fallback_post_auth_error":
        assert "server busy" in result.reason
        assert "身份认证已过期" not in result.reason
    else:
        assert all(ak == "KEY_0" for ak, _ in tried_keys)


def test_cloud_browser_sqldb_yields_newest_page_url_and_skips_polluted_api_urls(tmp_path):
    cache_data = tmp_path / "browser" / "Integrated" / "Default" / "Cache" / "Cache_Data"
    cache_data.mkdir(parents=True)
    page = "/hkrpg/event/e20211215gacha-v2/index.html"

    def page_url(authkey):
        return _gacha_url(authkey, host="webstatic.mihoyo.com", path=page)

    # 主库存旧会话，-wal（追加写）末尾是最新会话；API URL 末位参数粘连 SQLite 字节。
    (cache_data / "sqldb").write_bytes(b"noise\x00" + page_url("OLD_CLOUD_KEY").encode() + b"\x00more")
    (cache_data / "sqldb-wal").write_bytes(
        page_url("MID_CLOUD_KEY").encode() + b"\x00"
        + (_gacha_url("POLLUTED_API_KEY") + "tX").encode() + b"\x00"
        + page_url("NEW_CLOUD_KEY").encode() + b"\x00"
    )
    client = fetch.WarpClient(browser_profile=tmp_path / "browser" / "Integrated")
    urls = client.get_urls()
    keys = [parse_qs(urlparse(u).query)["authkey"][0] for u in urls]
    assert keys[0] == "NEW_CLOUD_KEY"  # wal 中偏移最大的页面 URL 最优先
    assert "MID_CLOUD_KEY" in keys
    assert "OLD_CLOUD_KEY" in keys
    assert "POLLUTED_API_KEY" not in keys  # API URL 不采用，避开末位参数污染
    assert client.candidate_summary(0).startswith("ver=cloud")


@pytest.mark.parametrize("backend", ["local", "cloud"])
@pytest.mark.parametrize("missing", [False, True])
def test_update_never_crosses_sources_or_browser_profiles(
        tmp_path, isolated_layout, monkeypatch, expired_attempts, backend, missing):
    # 本地和当前 Chrome 以外，还保留一份修改时间更新的旧 Edge 配置。
    root = isolated_layout.root / "browser"
    for profile in ("Chrome", "Edge"):
        if missing and backend == "cloud" and profile == "Chrome":
            continue
        cache = root / profile / "Default/Cache/Cache_Data/sqldb"
        cache.parent.mkdir(parents=True)
        page = _gacha_url(profile, host="webstatic.mihoyo.com", path="/hkrpg/event/e20211215gacha-v2/index.html")
        cache.write_bytes(page.encode() + b"\x00")
        stamp = 1796600002 if profile == "Edge" else 1796600001
        os.utime(cache, (stamp, stamp))
    if not (missing and backend == "local"):
        _put_single_entry_cache(tmp_path / "games", "local", 1796600000.0)

    # 新版显式后端优先于遗留开关。
    monkeypatch.setitem(cfg.config, "control_backend", backend)
    monkeypatch.setenv("MARCH7TH_CLOUD_GAME_ENABLE", "true" if backend == "local" else "false")
    monkeypatch.setenv("MARCH7TH_BROWSER_TYPE", "chrome")
    monkeypatch.setitem(cfg.config, "browser_persistent_enable", True)
    if backend == "local":
        monkeypatch.delenv("WINEPREFIX", raising=False)
        monkeypatch.setattr(fetch.WarpClient, "detect_game_locale", lambda self: [tmp_path / "games/StarRail_Data"])
        monkeypatch.setattr(paths, "browser_profile_dir", lambda *a: pytest.fail("accessed browser profiles"))
    else:
        monkeypatch.setattr(fetch.WarpClient, "detect_game_locale", lambda self: pytest.fail("accessed local game"))
        read_bytes = Path.read_bytes

        def read_current_only(path):
            if path.is_relative_to(root / "Edge"):
                pytest.fail("read an inactive browser profile")
            return read_bytes(path)

        monkeypatch.setattr(Path, "read_bytes", read_current_only)

    result = update.update_records(GachaStore(paths.select(tmp_path / "store")))
    assert not result.success and result.uid is None
    if missing:
        assert not expired_attempts
        assert ("当前云游戏浏览器" if backend == "cloud" else "未找到URL") in result.reason
    else:
        assert expired_attempts == ["local" if backend == "local" else "Chrome"]


def test_unsupported_cloud_cache_format_offers_import(isolated_layout, monkeypatch):
    cache = isolated_layout.root / "browser/Integrated/Default/Cache/Cache_Data"
    cache.mkdir(parents=True)
    (cache / "index").touch()
    monkeypatch.setitem(cfg.config, "control_backend", "cloud")
    monkeypatch.setenv("MARCH7TH_BROWSER_TYPE", "integrated")
    monkeypatch.setitem(cfg.config, "browser_persistent_enable", True)
    monkeypatch.setattr(fetch.requests, "get", lambda *a, **kw: pytest.fail("unexpected request"))
    result = update.update_records(GachaStore(isolated_layout))
    assert not result.success and "缓存格式" in result.reason and "文件导入" in result.reason


@pytest.mark.skipif(sys.platform == "win32", reason="wine prefix discovery only runs off Windows")
def test_wineprefix_env_value_is_literal_path_not_glob_pattern(tmp_path, fake_home, monkeypatch):
    # WINEPREFIX 是用户显式指定的前缀，必须按字面路径解析：目录名里的 glob 元字符
    #（"HSR [CN]" 的方括号）若被展开成字符类，会误匹配到相邻的 "HSR C"、反而漏掉
    # 真正指定的前缀。
    real = tmp_path / "prefixes" / "HSR [CN]"
    decoy = tmp_path / "prefixes" / "HSR C"
    _make_wine_game(real, tmp_path / "selected")
    _make_wine_game(decoy, tmp_path / "other")
    monkeypatch.setenv("WINEPREFIX", str(real))

    assert fetch.WarpClient().detect_game_locale() == [str(tmp_path / "selected/StarRail_Data")]
