"""Game cache discovery and pagination, independent of Qt."""
from bisect import bisect_left
from dataclasses import dataclass
from datetime import datetime
import glob
import logging
import os
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from module.gacha.pools import POOLS
from module.localization import tr

_log = logging.getLogger("March7thAssistant")

_BLOCK_MAGIC = 0xC104CAC3
_BLOCK_HEADER_SIZE = 8192
_ALLOC_MAP_OFFSET = 0x50
_ENTRY_STORE_SIZE = 256
_INLINE_KEY_OFFSET = 0x60
_MAX_INLINE_KEY_LEN = 928
_MAX_KEY_LEN = 16384

_FILETIME_EPOCH_DELTA_US = 11644473600_000_000
_MIN_CREATION_TIME_US = _FILETIME_EPOCH_DELTA_US
_MAX_CREATION_TIME_US = _FILETIME_EPOCH_DELTA_US + 10_000_000_000_000_000

_ADDR_INITIALIZED = 0x80000000
_FILE_TYPE_EXTERNAL = 0
_FILE_TYPE_BLOCK_256 = 2
_FILE_TYPE_BLOCK_1K = 3
_FILE_TYPE_BLOCK_4K = 4
_BLOCK_SIZES = {
    _FILE_TYPE_BLOCK_256: 256,
    _FILE_TYPE_BLOCK_1K: 1024,
    _FILE_TYPE_BLOCK_4K: 4096,
}

_PLAYER_LOG_RE = re.compile(r'[A-Za-z]:[/\\][^\r\n"\'<>|*?\x00]*?[/\\]StarRail_Data[/\\]')
_PLAYER_LOG_SUBDIRS = ('miHoYo/崩坏：星穹铁道', 'Cognosphere/Star Rail')
_WINE_USER_GLOB = "drive_c/users/*/AppData/LocalLow"
_WINE_PREFIX_GLOBS = (
    "~/.wine",
    "~/.local/share/honkers-railway-launcher/prefix",
    "~/.steam/steam/steamapps/compatdata/*/pfx",
    "~/.local/share/Steam/steamapps/compatdata/*/pfx",
    "~/.var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/compatdata/*/pfx",
)
_CLEAN_URL_RE = re.compile(rb'https://[^\x00-\x20\x7f"<>\\]+')
_TOP_CACHE_DIRS_PER_LOCALE = 3
_MAX_AUTHKEY_CANDIDATES = 5


@dataclass(frozen=True, slots=True)
class CacheUrlCandidate:
    url: str
    authkey: str
    api_domain: str
    created_at: float
    source: str
    version: str
    block: int
    allocated: bool
    is_api_url: bool
    path: str


def _resolve_api_domain(host: str, game_biz=()) -> str:
    if (any(v == "hkrpg_global" for v in game_biz)
            or "webstatic-sea" in host or "hkrpg-api-os" in host
            or "api-os-takumi" in host or "hoyoverse.com" in host):
        return "https://public-operation-hkrpg-sg.hoyoverse.com"
    return "https://public-operation-hkrpg.mihoyo.com"


def _parse_gacha_url(url: str):
    """Return (api_domain, authkey, is_api_url, path) if url is a valid Star Rail gacha URL."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https" or not parsed.netloc or not parsed.query:
        return None
    params = parse_qs(parsed.query)
    if "webview_gacha" not in params.get("auth_appid", ()):
        return None
    authkeys = [v for v in params.get("authkey", ()) if v]
    if not authkeys:
        return None
    game_biz = params.get("game_biz", ())
    if not any(v.startswith("hkrpg_") for v in game_biz):
        return None
    api_domain = _resolve_api_domain(parsed.netloc, game_biz)
    is_api_url = "gacha_record/api/" in parsed.path
    return api_domain, authkeys[0], is_api_url, parsed.path


def _copy_cache_file(src: Path, dst: Path) -> None:
    if sys.platform == "win32":
        try:
            from win32api import CopyFile  # 延迟导入，避免非 Windows 平台报错
            CopyFile(str(src), str(dst))
            return
        except ImportError:
            pass
    shutil.copyfile(src, dst)


def _parse_block_header(raw: bytes):
    if len(raw) < _BLOCK_HEADER_SIZE:
        return None
    magic, _version, this_file, next_file, entry_size, _num_entries, max_entries = struct.unpack_from(
        "<IIhhiii", raw, 0
    )
    if magic != _BLOCK_MAGIC or entry_size <= 0 or max_entries < 0:
        return None
    return this_file, next_file, entry_size, max_entries


def _is_block_allocated(raw: bytes, block_index: int) -> bool:
    byte_off = _ALLOC_MAP_OFFSET + (block_index // 8)
    if block_index < 0 or byte_off >= _BLOCK_HEADER_SIZE:
        return False
    return bool(raw[byte_off] & (1 << (block_index % 8)))


def _version_sort_key(name: str):
    parts = [int(part) for part in re.findall(r"\d+", name)]
    return (tuple(parts), name)


def _format_ts(ts: float) -> str:
    if ts <= 0:
        return "unknown"
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        return "unknown"


def _candidate_sort_key(candidate: CacheUrlCandidate):
    return (
        candidate.allocated,
        candidate.source != "data_2_extra",
        candidate.created_at,
        candidate.source == "data_1",
        candidate.is_api_url,
        candidate.block,
    )


def _extract_candidates_from_key_bytes(
    key_bytes: bytes, *, created_at: float, source: str, version: str, block: int, allocated: bool
) -> list[CacheUrlCandidate]:
    if b"webview_gacha" not in key_bytes:
        return []
    found = []
    for match in _CLEAN_URL_RE.finditer(key_bytes):
        raw_url = match.group(0)
        if b"webview_gacha" not in raw_url:
            continue
        url = raw_url.decode("ascii", errors="ignore")
        parsed = _parse_gacha_url(url)
        if parsed is None:
            continue
        api_domain, authkey, is_api_url, path = parsed
        found.append(CacheUrlCandidate(
            url=url,
            authkey=authkey,
            api_domain=api_domain,
            created_at=created_at,
            source=source,
            version=version,
            block=block,
            allocated=allocated,
            is_api_url=is_api_url,
            path=path,
        ))
    return found


def _scan_raw_cache_file(
    raw: bytes, *, file_mtime: float, source: str, version: str
) -> list[CacheUrlCandidate]:
    if b"webview_gacha" not in raw:
        return []
    header = _parse_block_header(raw)
    entry_size = header[2] if header is not None else 0
    found = []
    for match in _CLEAN_URL_RE.finditer(raw):
        raw_url = match.group(0)
        if b"webview_gacha" not in raw_url:
            continue
        url = raw_url.decode("ascii", errors="ignore")
        parsed = _parse_gacha_url(url)
        if parsed is None:
            continue
        api_domain, authkey, is_api_url, path = parsed
        if entry_size > 0 and match.start() >= _BLOCK_HEADER_SIZE:
            start_blk = (match.start() - _BLOCK_HEADER_SIZE) // entry_size
            end_blk = (match.end() - 1 - _BLOCK_HEADER_SIZE) // entry_size
            allocated = all(_is_block_allocated(raw, blk) for blk in range(start_blk, end_blk + 1))
            pos = start_blk
        else:
            allocated = True
            pos = match.start()
        found.append(CacheUrlCandidate(
            url=url,
            authkey=authkey,
            api_domain=api_domain,
            created_at=file_mtime,
            source=source,
            version=version,
            block=pos,
            allocated=allocated,
            is_api_url=is_api_url,
            path=path,
        ))
    return found


def _read_cache_dir_candidates(cache_dir: Path, version: str) -> list[CacheUrlCandidate]:
    """Read gacha URL candidates from a Chromium Cache_Data directory.

    Prefers EntryStore records in data_1 (with exact microsecond creation_time and
    allocation bitmap verification) so block reuse in data_2 never returns an older
    expired authkey, and falls back to strict NUL-delimited scanning when data_1 is
    unavailable.
    """
    with tempfile.TemporaryDirectory() as temp_dir:
        temp_root = Path(temp_dir)
        file_cache: dict[str, bytes | None] = {}

        def load_bytes(filename: str) -> bytes | None:
            if filename in file_cache:
                return file_cache[filename]
            src = cache_dir / filename
            if not src.is_file():
                file_cache[filename] = None
                return None
            dst = temp_root / filename
            try:
                _copy_cache_file(src, dst)
                raw = dst.read_bytes()
            except OSError:
                raw = None
            file_cache[filename] = raw
            return raw

        d1_candidates: list[CacheUrlCandidate] = []
        visited_entry_files: set[int] = set()
        entry_file_num = 1
        while entry_file_num > 0 and entry_file_num not in visited_entry_files:
            visited_entry_files.add(entry_file_num)
            raw_entries = load_bytes(f"data_{entry_file_num}")
            if raw_entries is None:
                break
            header = _parse_block_header(raw_entries)
            if header is None or header[2] != _ENTRY_STORE_SIZE:
                break
            _this_file, next_file, _entry_size, max_entries = header
            total_slots = min(max_entries, (len(raw_entries) - _BLOCK_HEADER_SIZE) // _ENTRY_STORE_SIZE)
            for slot in range(total_slots):
                if not _is_block_allocated(raw_entries, slot):
                    continue
                off = _BLOCK_HEADER_SIZE + slot * _ENTRY_STORE_SIZE
                _h, _nxt, _rnk, _reuse, _refetch, state, ctime, key_len, long_key = struct.unpack_from(
                    "<IIIiiiQiI", raw_entries, off
                )
                if state != 0:
                    continue
                if not (_MIN_CREATION_TIME_US <= ctime <= _MAX_CREATION_TIME_US):
                    continue
                if not (0 < key_len <= _MAX_KEY_LEN):
                    continue

                key_bytes = None
                key_block = slot
                if long_key == 0:
                    if key_len <= _MAX_INLINE_KEY_LEN and off + _INLINE_KEY_OFFSET + key_len <= len(raw_entries):
                        key_bytes = raw_entries[off + _INLINE_KEY_OFFSET:off + _INLINE_KEY_OFFSET + key_len]
                elif long_key & _ADDR_INITIALIZED:
                    ftype = (long_key >> 28) & 0x7
                    if ftype == _FILE_TYPE_EXTERNAL:
                        ext_num = long_key & 0x0FFFFFFF
                        ext_raw = load_bytes(f"f_{ext_num:06x}")
                        if ext_raw is not None and key_len <= len(ext_raw):
                            key_bytes = ext_raw[:key_len]
                            key_block = ext_num
                    elif ftype in _BLOCK_SIZES:
                        expected_size = _BLOCK_SIZES[ftype]
                        target_num = (long_key >> 16) & 0xFF
                        start_blk = long_key & 0xFFFF
                        num_blks = ((long_key >> 24) & 0x3) + 1
                        if key_len <= num_blks * expected_size:
                            target_raw = load_bytes(f"data_{target_num}")
                            target_header = _parse_block_header(target_raw) if target_raw is not None else None
                            if (target_raw is not None and target_header is not None
                                    and target_header[2] == expected_size
                                    and all(_is_block_allocated(target_raw, start_blk + b) for b in range(num_blks))):
                                koff = _BLOCK_HEADER_SIZE + start_blk * expected_size
                                if koff + key_len <= len(target_raw):
                                    key_bytes = target_raw[koff:koff + key_len]
                                    key_block = start_blk

                if key_bytes is None:
                    continue
                unix_ts = (ctime - _FILETIME_EPOCH_DELTA_US) / 1_000_000.0
                d1_candidates.extend(_extract_candidates_from_key_bytes(
                    key_bytes,
                    created_at=unix_ts,
                    source="data_1",
                    version=version,
                    block=key_block,
                    allocated=True,
                ))
            entry_file_num = next_file

        if d1_candidates:
            # Safety net: if a newly allocated key landed in data_2 during the brief copy
            # window between data_1 and data_2, keep it as a secondary candidate.
            seen_keys = {(c.api_domain, c.authkey) for c in d1_candidates}
            raw_d2 = load_bytes("data_2")
            if raw_d2 is not None:
                try:
                    d2_mtime = (cache_dir / "data_2").stat().st_mtime
                except OSError:
                    d2_mtime = 0.0
                for extra in _scan_raw_cache_file(raw_d2, file_mtime=d2_mtime, source="data_2_extra", version=version):
                    if extra.allocated and (extra.api_domain, extra.authkey) not in seen_keys:
                        d1_candidates.append(extra)
            return d1_candidates

        # Fallback when data_1 is missing/unreadable/incompatible: clean NUL-delimited scan of data_2 / data_3.
        raw_candidates: list[CacheUrlCandidate] = []
        for filename in ("data_2", "data_3"):
            raw = load_bytes(filename)
            if raw is None:
                continue
            try:
                file_mtime = (cache_dir / filename).stat().st_mtime
            except OSError:
                file_mtime = 0.0
            raw_candidates.extend(_scan_raw_cache_file(
                raw, file_mtime=file_mtime, source=f"{filename}_raw", version=version
            ))
            if raw_candidates:
                break
        return raw_candidates


def _list_cache_dirs(game_data_dir: Path) -> list[tuple[float, tuple, Path, str]]:
    """Return (latest_mtime, version_sort_key, cache_data_dir, version_label) newest first."""
    web_caches = game_data_dir / "webCaches"
    if not web_caches.is_dir():
        return []
    found: list[tuple[float, tuple, Path, str]] = []
    candidates: list[tuple[Path, str]] = []
    direct = web_caches / "Cache" / "Cache_Data"
    if direct.is_dir():
        candidates.append((direct, "default"))
    try:
        entries = list(web_caches.iterdir())
    except OSError:
        entries = []
    for child in entries:
        if child.is_dir():
            cache_data = child / "Cache" / "Cache_Data"
            if cache_data.is_dir():
                candidates.append((cache_data, child.name))

    for cache_data, version in candidates:
        mtimes = []
        for name in ("data_1", "data_2", "data_3"):
            fp = cache_data / name
            try:
                if fp.is_file():
                    mtimes.append(fp.stat().st_mtime)
            except OSError:
                pass
        if mtimes:
            found.append((max(mtimes), _version_sort_key(version), cache_data, version))

    found.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return found


def _configured_game_data_dir(explicit_game_path=None) -> Path | None:
    raw = explicit_game_path
    if not raw:
        config_mod = sys.modules.get("module.config")
        cfg = getattr(config_mod, "cfg", None)
        if cfg is not None and hasattr(cfg, "get_value"):
            try:
                raw = cfg.get_value("game_path", "")
            except Exception:
                raw = None
    if not isinstance(raw, (str, os.PathLike)) or not str(raw).strip():
        return None
    path = Path(raw)
    if path.name.lower() == "starrail_data":
        data_dir = path
    elif path.is_dir():
        data_dir = path / "StarRail_Data"
    else:
        data_dir = path.parent / "StarRail_Data"
    return data_dir if data_dir.is_dir() else None


def _iter_wine_prefixes():
    """Yield existing wine/Proton prefix roots (directories containing dosdevices).

    Covers an explicit WINEPREFIX, the default ~/.wine, the Honkers Railway Launcher
    prefix, and every Steam Proton compatdata prefix. Missing locations are skipped;
    duplicates are yielded once, in the order listed.
    """
    seen = set()

    def _accept(prefix_path: str) -> Path | None:
        if prefix_path in seen:
            return None
        if (Path(prefix_path) / "dosdevices").is_dir():
            seen.add(prefix_path)
            return Path(prefix_path)
        return None

    # WINEPREFIX 是用户显式指定的前缀，按字面路径解析、不走 glob：值中的元字符
    #（如目录名 "HSR [CN]" 的方括号）会被 glob 当成字符类、误匹配到相邻的其他
    # 前缀，反而漏掉真正指定的目录。内置搜索位置才用 glob 自动展开。
    env_prefix = os.environ.get("WINEPREFIX")
    if env_prefix:
        prefix = _accept(os.path.expanduser(env_prefix))
        if prefix is not None:
            yield prefix
    for pattern in _WINE_PREFIX_GLOBS:
        try:
            matches = sorted(glob.glob(os.path.expanduser(pattern)))
        except (OSError, ValueError):
            continue
        for match in matches:
            prefix = _accept(match)
            if prefix is not None:
                yield prefix


def _wine_path_to_host(win_path: str, prefix: Path) -> Path | None:
    """Map a drive-letter path logged by the game under wine onto the host filesystem.

    The prefix's dosdevices symlinks are the authoritative drive mapping (``z:`` -> ``/``
    by convention), so paths like ``Z:/games/Star Rail/Game/StarRail_Data`` resolve even
    when the log mixes slashes. Returns None when the drive or the directory is absent.
    """
    if len(win_path) < 3 or win_path[1] != ":":
        return None
    rest = win_path[2:].replace("\\", "/").strip("/")
    if not rest:
        return None
    drive_root = prefix / "dosdevices" / (win_path[0].lower() + ":")
    if not drive_root.exists():
        return None
    host = (drive_root / rest).resolve()
    return host if host.is_dir() else None


def _add_locales_from_player_log(log_file_path, add_locale, *, prefix) -> None:
    """Extract StarRail_Data paths from one Player.log and record them as locales.

    Without a prefix (native Windows) the logged drive paths are used as-is; with one
    (wine/Proton) they are mapped onto the host filesystem through dosdevices first.
    """
    try:
        with open(log_file_path, 'r', encoding='utf-8', errors='ignore') as file:
            log_content = file.read()
    except OSError:
        return
    for match in _PLAYER_LOG_RE.findall(log_content):
        if prefix is None:
            add_locale(match)
            continue
        host = _wine_path_to_host(match, prefix)
        if host is not None:
            add_locale(str(host))


def _browser_cache_candidates() -> list[CacheUrlCandidate]:
    """Collect gacha authkey candidates from the managed cloud-game browser cache.

    网页云游戏中的抽卡记录页面由本软件管理的浏览器在本地渲染，authkey URL 会留在
    Chromium 缓存里（Chromium 140+ 为 sqldb 后端）。只采用页面 URL：其 authkey 位于
    参数中段、以 & 结界，不会被存储边界污染；而 API URL 的末位参数（end_id）可能
    粘连 SQLite 相邻字节。sqldb-wal 是追加写，文件内偏移越靠后越新，编码进 block
    参与排名；不同 authkey 之间仍按已有的去重与回退机制处理。
    """
    try:
        from utils import paths
        root = Path(paths.browser_profile_dir())
        files = sorted(root.glob("*/Default/Cache/Cache_Data/sqldb*"))
    except Exception:
        return []
    found: list[CacheUrlCandidate] = []
    for order, fp in enumerate(files):
        try:
            if not fp.is_file():
                continue
            mtime = fp.stat().st_mtime
            raw = fp.read_bytes()
        except OSError:
            continue
        if b"webview_gacha" not in raw:
            continue
        base = order * 1_000_000_000  # 让后枚举的 -wal 在同 mtime 下胜出
        for match in _CLEAN_URL_RE.finditer(raw):
            if b"webview_gacha" not in match.group(0):
                continue
            url = match.group(0).decode("ascii", errors="ignore")
            parsed = _parse_gacha_url(url)
            if parsed is None or parsed[2]:
                continue
            api_domain, authkey, _is_api, path = parsed
            found.append(CacheUrlCandidate(
                url=url,
                authkey=authkey,
                api_domain=api_domain,
                created_at=mtime,
                source="browser_sqldb",
                version="cloud",
                block=base + match.start(),
                allocated=True,
                is_api_url=False,
                path=path,
            ))
    return found


class WarpClient:
    def __init__(self, config=None, *, progress=None, load_uid=None, game_path=None):
        self.progress = progress
        self.load_uid = load_uid
        self.game_path = game_path
        self.error = None
        self.last_retcode = None
        self.has_succeeded_request = False
        self._candidates: list[CacheUrlCandidate] = []
        # Keep the original request sequence: event warps before standard and departure.
        ordered = sorted(POOLS.values(), key=lambda pool: pool.fetch_last)
        self.gacha_type = {pool.id: pool.label for pool in ordered}
        self.info = {
            "uid": "",
            "lang": "",
            "region_time_zone": None,
            "export_timestamp": 0,
            "export_app": "",
            "export_app_version": "",
            "srgf_version": ""
        }
        self.gacha_data = {}
        self.fetched = []
        for type in self.gacha_type:
            self.gacha_data[type] = []
        self._load_config(config)

    def _load_config(self, config):
        if config:
            self.info = config.get("info")
            for item in config.get("list"):
                type = item["gacha_type"]
                self.gacha_data.setdefault(type, []).append(item)

    def reset_for_retry(self):
        """Clear single-attempt error/link state before trying a fallback candidate URL."""
        self.error = None
        self.last_retcode = None
        if hasattr(self, "warplink"):
            delattr(self, "warplink")

    def detect_game_locale(self):
        locales = []
        seen = set()

        def add_locale(raw_path):
            normalized = os.path.normpath(str(raw_path))
            key = os.path.normcase(normalized)
            if key not in seen:
                seen.add(key)
                locales.append(normalized)

        home = os.path.expanduser('~')
        for sub in _PLAYER_LOG_SUBDIRS:
            log_file_path = os.path.join(home, "AppData/LocalLow", sub, "Player.log")
            _add_locales_from_player_log(log_file_path, add_locale, prefix=None)

        if sys.platform != "win32":
            # Game runs under wine/Proton: Player.log lives inside the prefix and the
            # game paths it logs are drive letters, mapped back via each prefix's dosdevices.
            for prefix in _iter_wine_prefixes():
                for local_low in sorted(prefix.glob(_WINE_USER_GLOB)):
                    for sub in _PLAYER_LOG_SUBDIRS:
                        _add_locales_from_player_log(local_low / sub / "Player.log", add_locale, prefix=prefix)

        configured = _configured_game_data_dir(self.game_path)
        if configured is not None:
            add_locale(configured)

        return locales or None

    def get_candidates_from_game_dir(self, game_path) -> list[CacheUrlCandidate]:
        try:
            cache_dirs = _list_cache_dirs(Path(game_path))
            if not cache_dirs:
                return []
            collected: list[CacheUrlCandidate] = []
            for idx, (_mtime, _ver_key, cache_dir, version) in enumerate(cache_dirs):
                if idx >= _TOP_CACHE_DIRS_PER_LOCALE and collected:
                    break
                collected.extend(_read_cache_dir_candidates(cache_dir, version))
            return self._rank_and_dedupe(collected)
        except Exception:
            return []

    @staticmethod
    def _rank_and_dedupe(candidates: list[CacheUrlCandidate]) -> list[CacheUrlCandidate]:
        ordered = sorted(candidates, key=_candidate_sort_key, reverse=True)
        deduped: list[CacheUrlCandidate] = []
        seen: set[tuple[str, str]] = set()
        for candidate in ordered:
            identity = (candidate.api_domain, candidate.authkey)
            if identity in seen:
                continue
            seen.add(identity)
            deduped.append(candidate)
        return deduped

    @staticmethod
    def _interleave_fallback_sources(ranked: list[CacheUrlCandidate]) -> list[CacheUrlCandidate]:
        """让本地缓存来源在回退列表中保有一席，不被云缓存的表观时间挤没。

        browser_sqldb 候选的 created_at 是浏览器数据库文件的 mtime：浏览器写入任何
        无关缓存都会刷新它，一排过期的云缓存 authkey 便会表观上整体变新、在时间
        排序里压过本地游戏缓存的候选，把仍有效的本地 authkey 挤出回退尝试范围。
        首位保持全局最新者不变（云游戏场景下那常是刚访问过的云缓存页面）；其后
        的候选按「本地、云」轮转分配，本地来源只要存在就至少占有一席。
        """
        if len(ranked) < 2:
            return ranked
        local_pool: list[CacheUrlCandidate] = []
        cloud_pool: list[CacheUrlCandidate] = []
        for candidate in ranked[1:]:
            (cloud_pool if candidate.source == "browser_sqldb" else local_pool).append(candidate)
        ordered = [ranked[0]]
        while local_pool or cloud_pool:
            for pool in (local_pool, cloud_pool):
                if pool:
                    ordered.append(pool.pop(0))
        return ordered

    def get_url_from_cache_text(self, game_path):
        candidates = self.get_candidates_from_game_dir(game_path)
        return candidates[0].url if candidates else None

    def get_urls(self) -> list[str]:
        self._candidates = []
        game_locales = self.detect_game_locale()
        all_candidates: list[CacheUrlCandidate] = []
        if game_locales:
            for locale in game_locales:
                all_candidates.extend(self.get_candidates_from_game_dir(locale))
        else:
            _log.info("[gacha] 未发现游戏数据目录")
        # 网页云游戏：抽卡记录页面在本地浏览器渲染，缓存里同样留有 authkey。
        browser_candidates = _browser_cache_candidates()
        if browser_candidates:
            _log.info("[gacha] 云游戏浏览器缓存候选=%d", len(browser_candidates))
        all_candidates.extend(browser_candidates)
        ranked = self._rank_and_dedupe(all_candidates)
        ranked = self._interleave_fallback_sources(ranked)
        self._candidates = ranked
        if ranked:
            top = ranked[0]
            _log.info(
                "[gacha] 缓存目录数=%d 唯一候选=%d 首选版本=%s 来源=%s 时间=%s 块=%d 路径=%s",
                len(game_locales or []), len(ranked), top.version, top.source,
                _format_ts(top.created_at), top.block, top.path,
            )
        else:
            _log.info("[gacha] 扫描 %d 个游戏目录后未找到跃迁缓存链接", len(game_locales or []))
        return [candidate.url for candidate in ranked]

    def get_url(self):
        urls = self.get_urls()
        return urls[0] if urls else None

    def candidate_urls_for(self, primary_url: str, *, limit: int = _MAX_AUTHKEY_CANDIDATES) -> list[str]:
        """Return bounded fallback URL list honoring monkeypatched get_url()."""
        if self._candidates and self._candidates[0].url == primary_url:
            return [candidate.url for candidate in self._candidates[:max(1, limit)]]
        return [primary_url]

    def candidate_summary(self, index: int) -> str:
        if 0 <= index < len(self._candidates):
            c = self._candidates[index]
            return f"ver={c.version} source={c.source} time={_format_ts(c.created_at)} block={c.block}"
        return "custom"

    def remove_query_params(self, url):
        # begin_id 是游戏内「跃迁记录」页面滚动后写入缓存的锚点，服务端会以它为起点返回记录；
        # 不删除会导致每次都只拿到锚点附近的一页、下一页直接为空，历史页永远取不到。
        params_to_remove = ['page', 'size', 'gacha_type', 'end_id', 'begin_id']
        # 解析URL
        parsed_url = urlparse(url)

        # 将查询参数解析为字典
        query_params = parse_qs(parsed_url.query)
        apiDomain = _resolve_api_domain(parsed_url.netloc, query_params.get('game_biz', ()))

        # 删除指定的参数
        for param in params_to_remove:
            query_params.pop(param, None)

        # 重新构建查询字符串
        updated_query = urlencode(query_params, doseq=True)

        return apiDomain, updated_query

    def show_info_message(self, content, title=None):
        if self.progress:
            self.progress(content, title)

    def fail(self, content, title=None):
        self.error = f"{title} · {content}" if title else content
        self.show_info_message(content, title)

    def get_gacha_log(self, api_domain, gacha_type, updated_query, page, size, end_id, max_retry=5):
        gacha_url_path = POOLS[gacha_type].log_endpoint
        url = f'{api_domain}/common/hkrpg_gacha_record/api/{gacha_url_path}?{updated_query}&gacha_type={gacha_type}&page={page}&size={size}&end_id={end_id}'
        if not hasattr(self, 'warplink'):
            self.warplink = url
        self.last_retcode = None
        for i in range(max_retry):
            try:
                response = requests.get(url, timeout=30)
                response.raise_for_status()
                payload = response.json()
                retcode = payload['retcode']
                self.last_retcode = retcode
                if retcode != 0:
                    _log.warning(
                        "[gacha] 接口返回非零状态 retcode=%s pool=%s page=%s message=%s",
                        retcode, gacha_type, page, payload.get('message', ''),
                    )
                    if retcode == -101:
                        self.fail(tr("请重新打开游戏抽卡记录"), tr("身份认证已过期"))
                        return None
                    else:
                        self.fail(payload['message'], tr("请求出错"))
                        return None
                else:
                    self.has_succeeded_request = True
                    self.show_info_message(tr('正在获取{gacha_name}第{page}页').format(gacha_name=self.gacha_type[gacha_type], page=page))
                    return payload['data']
            except Exception:
                self.show_info_message(tr('等待5秒后重试，剩余重试次数：') + str(max_retry - i) + '', tr("请求出错"))
                time.sleep(5)
        self.fail(tr("跃迁数据获取失败(´▔∀▔`)"), tr("请求出错"))
        return None

    def init_info(self, response):
        item = response['list'][0]
        region_time_zone = response['region_time_zone']
        uid = str(item['uid'])
        if self.load_uid is not None:
            self._load_config(self.load_uid(uid))
            self.load_uid = None

        if self.info['uid'] == "":
            self.info['uid'] = uid
        elif self.info['uid'] != uid:
            self.fail(tr("UID与原始数据不一致"), tr("请求出错"))
            return False

        if self.info['lang'] == "":
            self.info['lang'] = item['lang']
        elif self.info['lang'] != item['lang']:
            self.fail(tr("语言与原始数据不一致"), tr("请求出错"))
            return False

        if self.info['region_time_zone'] is None:
            self.info['region_time_zone'] = region_time_zone
        elif self.info['region_time_zone'] != region_time_zone:
            self.fail(tr("时区与原始数据不一致"), tr("请求出错"))
            return False

        return True

    def get_gacha_logs(self, api_domain, gacha_type, updated_query, type="normal"):
        last_id = 0
        gacha_list = []
        page = 1
        size = 20
        end_id = 0
        init = False
        while True:
            if page % 10 == 0:
                time.sleep(1)

            response = self.get_gacha_log(api_domain, gacha_type, updated_query, page, size, end_id)
            time.sleep(0.3)
            if response is None:
                return None

            list = response['list']
            if len(list) == 0:
                return gacha_list[::-1]

            if not self.init_info(response):
                return None
            if not init:
                if type == "normal" and self.gacha_data[gacha_type]:
                    last_id = int(self.gacha_data[gacha_type][-1]["id"])
                init = True
            if page > 1 and int(list[-1]["id"]) >= int(end_id):
                self.fail(tr("记录分页没有前进，请重新打开游戏抽卡记录后重试。"))
                return None

            for item in list:
                if (str(item.get("uid")) != self.info["uid"] or item.get("lang") != self.info["lang"]
                        or str(item.get("gacha_type")) != gacha_type):
                    self.fail(tr("本页记录的账号、语言或卡池不一致，已停止更新。"))
                    return None
                if int(item["id"]) <= last_id:
                    return gacha_list[::-1]
                gacha_list.append({k: v for k, v in item.items() if k not in ("uid", "lang")})

            page += 1
            end_id = list[-1]['id']

    def fetch_data(self, api_domain, updated_query, type="normal"):
        self.fetched = []
        for gtype in self.gacha_type:
            gacha_list = self.get_gacha_logs(api_domain, gtype, updated_query, type)
            if gacha_list is None:
                return False
            else:
                if gacha_list == []:
                    continue
                self.fetched.extend(gacha_list)
                if type == "normal":
                    self.gacha_data[gtype] += gacha_list
                else:
                    last_id = gacha_list[0]['id']

                    # 裁剪错误数据，使用二分查找
                    # 获取所有 ID 列表
                    ids = [int(entry["id"]) for entry in self.gacha_data[gtype]]
                    # 找到第一个 >= last_id 的位置
                    index = bisect_left(ids, int(last_id))
                    # 保留 ID 小于 last_id 的部分
                    self.gacha_data[gtype] = self.gacha_data[gtype][:index]

                    self.gacha_data[gtype] += gacha_list

        self.info['export_timestamp'] = int(time.time())
        self.info['export_app'] = "March7thAssistant"
        try:
            with open("./assets/config/version.txt", 'r', encoding='utf-8') as file:
                version = file.read()
        except Exception:
            version = ""
        self.info['export_app_version'] = version
        self.info['srgf_version'] = "v1.0"
        return True

    def export_data(self):
        gacha_data = []
        for data in self.gacha_data.values():
            gacha_data += data

        sorted_list = sorted(gacha_data, key=lambda x: int(x["id"]))

        config = {
            "info": self.info,
            "list": sorted_list
        }
        return config
