"""Chaquopy 入口。游戏任务、界面图、OCR 和 Android 控制器都来自仓库。"""
from datetime import datetime
from functools import lru_cache, reduce
import hashlib
from hashlib import file_digest
import importlib
import inspect
import json
import logging
import os
from pathlib import Path
import sys
import time
import traceback
import zipfile


_MODELS = {
    "Det": ("ch_PP-OCRv4_det_infer.onnx", "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9"),
    "Rec": ("ch_PP-OCRv4_rec_infer.onnx", "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b"),
    "Cls": ("ch_ppocr_mobile_v2.0_cls_infer.onnx", "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c"),
}
_NCNN_MODELS = {
    "det_param": ("ch_PP-OCRv4_det_infer.ncnn.param", "4e07173813c87069d0cbd839c5d00bcc232611f40cc0b05e9baf4773ef5993d9"),
    "det_bin": ("ch_PP-OCRv4_det_infer.ncnn.bin", "cbacb103f93ba123115b0d8891b93146f6773cc58f457c0fa1c22c0a2264ec3a"),
    "rec_param": ("ch_PP-OCRv4_rec_infer.ncnn.param", "3b80ee05b2bb85fd85a848b33b9645795e72019993cd22113df3ee2fc3f1ffd0"),
    "rec_bin": ("ch_PP-OCRv4_rec_infer.ncnn.bin", "f91ebdcf4d6b58c58a87704160e59d07ae56bc2d5021eae09d095c5a20bf7525"),
}
_PPOCR_DICT = ("ppocr_keys_v1.txt", "28b2362ad4ab2dc38769aa72feb535e3a9ddb3fd2a7585a05920e6393b1dc7f7")
_NCNN_MODEL_FINGERPRINT = "-".join(digest[:8] for _, digest in _NCNN_MODELS.values())

# 前三项与 main.py 的 touch_actions 一致，兑换码与 main.py 的 redemption 子任务一致。
# tests/test_tasks/test_android_entry.py 会对照。
TASK_TARGETS = {
    "ROUTINE": ("tasks.touch.rewards", "routine"),
    "DAILY": ("tasks.touch.rewards", "run_daily_training"),
    "POWER": ("tasks.touch.power", "run_standalone"),
    "REDEEM": ("tasks.daily.redemption", "Redemption.start"),
}
# 单任务入口的步骤名，与 module.overview.plan 的步骤名相同。
SINGLE_STEPS = {"DAILY": "每日实训", "POWER": "清体力", "REDEEM": "兑换码"}
# 网页云游戏单任务/循环任务的步骤名，与 Kotlin StepId 对齐。
WEBCLOUD_SINGLE_STEPS = {
    **SINGLE_STEPS,
    "CURRENCY_WARS": "货币战争",
    "CURRENCY_WARS_LOOP": "货币战争",
    "DIVERGENT": "差分宇宙",
    "DIVERGENT_LOOP": "差分宇宙",
    "FORGOTTEN_HALL": "混沌回忆",
    "PURE_FICTION": "虚构叙事",
    "APOCALYPTIC": "末日幻影",
    "UNKNOWABLE": "模拟宇宙·不可知域",
}
PROGRESS_KEYS = (
    "power_plan",
    "last_run_timestamp",
    "echo_of_war_timestamp",
    "already_used_codes",
)
WEBCLOUD_PROGRESS_KEYS = (
    *PROGRESS_KEYS,
    "weekly_relic_cleanup_timestamp",
    "asset_self_molding_resin_timestamp",
    "asset_ember_special_pass_timestamp",
    "asset_ember_regular_pass_timestamp",
    "asset_ember_tracks_of_destiny_timestamp",
    "currencywars_timestamp",
    "weekly_divergent_timestamp",
    "forgottenhall_timestamp",
    "purefiction_timestamp",
    "apocalyptic_timestamp",
)
# 手机上固定的配置。game_optimization_enable 只用来放行自动战斗检测。
FIXED_SETTINGS = {
    "control_backend": "adb",
    "ui_profile": "touch_720",
    "game_optimization_enable": True,
}
RUN_MODE_ADB = "ADB"
RUN_MODE_WEBVIEW_CLOUD = "WEBVIEW_CLOUD"
# 网页云游戏支持的电脑版任务集合。
WEBCLOUD_TASKS = frozenset({
    "MAIN",
    "ROUTINE",
    "DAILY",
    "POWER",
    "REDEEM",
    "CURRENCY_WARS",
    "CURRENCY_WARS_LOOP",
    "DIVERGENT",
    "DIVERGENT_LOOP",
    "FORGOTTEN_HALL",
    "PURE_FICTION",
    "APOCALYPTIC",
    "UNKNOWABLE",
})
# 网页版 PC 云游戏固定配置：屏蔽安卓无意义项或强制云游戏兼容项。
WEBCLOUD_FIXED_SETTINGS = {
    "control_backend": "cloud",
    "ui_profile": "pc_1080",
    "game_optimization_enable": True,
    "activity_journey_highlights_notification_enable": False,
    "asset_lc3_star_superimpose_enable": False,
    "weekly_divergent_stable_mode": True,
    "unknowable_debug": False,
    "cloud_game_login_timeout": 10,
}
# 虚拟屏的画面尺寸。出错时只保存整屏画面，局部截图不留。
FRAME_SIZE = (1280, 720)
# 网页版 PC 云游戏的整屏画面尺寸。
WEBCLOUD_FRAME_SIZE = (1920, 1080)
_MISSING = object()
# 循环模式连续失败保护上限，避免异常页面死循环白耗云游戏时长。
_WEBCLOUD_LOOP_MAX_CONSECUTIVE_FAILURES = 3
# Kotlin 的 TaskConfig.toSettings() 每轮都写全这些键，界面契约里有对照表。
SETTING_KEYS = frozenset({
    # 体力与副本
    "power_enable", "power_plan", "power_plan_keep", "power_plan_continue",
    "instance_type", "instance_names", "use_reserved_trailblaze_power", "use_fuel",
    "prefer_fuel_tickets",
    "build_target_enable", "build_target_scheme", "build_target_ornament_weekly_count",
    "build_target_use_user_instance_when_only_erosion_and_ornament",
    "instance_team_enable", "instance_team_number", "instance_teams",
    "borrow_enable", "borrow_character_enable", "borrow_friends", "borrow_scroll_times",
    "echo_of_war_enable", "echo_of_war_start_day_of_week",
    "tp_before_instance", "relic_bag_cleanup_enable", "instance_names_challenge_count", "auto_battle_detect_enable",
    "break_down_level_four_relicset", "weekly_relic_smart_discard_enable", "weekly_relic_cleanup_day_of_week",
    # 奖励与日常
    "reward_enable", "reward_dispatch_enable", "reward_mail_enable", "reward_assist_enable",
    "reward_quest_enable", "reward_srpass_enable", "reward_redemption_code_enable", "reward_message_enable",
    "reward_achievement_enable",
    "redemption_code", "already_used_codes", "daily_enable", "daily_material_enable",
    "daily_memory_one_enable", "daily_memory_one_team",
    # 客户端与云游戏
    "adb_game_client", "cloud_game_use_paid_time", "cloud_game_max_queue_time", "cloud_game_use_mobile_data",
    "cloud_game_compatible_mode",
    # 活动与每月资产（网页版 PC）
    "activity_enable", "activity_dailycheckin_enable", "activity_gardenofplenty_enable",
    "activity_gardenofplenty_instance_type", "activity_realmofthestrange_enable", "activity_planarfissure_enable",
    "asset_manager_enable", "asset_self_molding_resin_enable",
    "asset_ember_special_pass_enable", "asset_ember_regular_pass_enable", "asset_ember_tracks_of_destiny_enable",
    # 货币战争
    "currencywars_enable", "currencywars_type", "currencywars_time_limit",
    "currencywars_rank_difficulty", "currencywars_unfinished_match",
    "currencywars_bonus_enable", "currencywars_fast_mode", "currencywars_inmatch_guide",
    "currencywars_strategy", "currencywars_investment_priority", "currencywars_remembrance_trailblazer_name",
    # 差分宇宙
    "weekly_divergent_enable", "weekly_divergent_type", "weekly_divergent_level",
    "weekly_divergent_bonus_enable", "divergent_auto_save_enable",
    "divergent_station_priority_enable", "divergent_station_priority", "divergent_station_disabled",
    # 逐光捡金：混沌回忆 / 虚构叙事 / 末日幻影
    "forgottenhall_enable", "forgottenhall_stellar_enable", "forgottenhall_level",
    "forgottenhall_team1", "forgottenhall_team2", "forgottenhall_team3",
    "purefiction_enable", "purefiction_stellar_enable", "purefiction_level",
    "purefiction_team1", "purefiction_team2", "purefiction_team3",
    "apocalyptic_enable", "apocalyptic_stellar_enable", "apocalyptic_level",
    "apocalyptic_team1", "apocalyptic_team2", "apocalyptic_team3",
    # 模拟宇宙·不可知域
    "unknowable_mode", "unknowable_tendency", "unknowable_difficulty",
    "unknowable_team_number", "unknowable_fourth_plane", "unknowable_workbench",
    "unknowable_rewrite_limit", "unknowable_count", "unknowable_retry_defeat",
    "unknowable_time_limit", "unknowable_max_restarts",
    # 消息推送（手机端可配：总开关、推送截图 / 仅推送错误、QQ 官方机器人）
    "notification_enable", "notify_level", "notify_send_images",
    "notify_qqbot_enable", "notify_qqbot_appid", "notify_qqbot_client_secret",
    "notify_qqbot_openid", "notify_qqbot_group_openid",
})


def build_settings(payload, run_mode=RUN_MODE_ADB):
    """校验 Kotlin 传来的设置，多键或少键都报错，再按运行方式叠加固定配置。"""
    if run_mode == RUN_MODE_ADB:
        fixed = FIXED_SETTINGS
    elif run_mode == RUN_MODE_WEBVIEW_CLOUD:
        fixed = WEBCLOUD_FIXED_SETTINGS
    else:
        raise ValueError(f"不支持的运行方式：{run_mode}")
    values = json.loads(payload)
    if not isinstance(values, dict):
        raise ValueError("任务设置应为 JSON 对象")
    missing = SETTING_KEYS - values.keys()
    extra = values.keys() - SETTING_KEYS
    if missing or extra:
        raise ValueError(f"任务设置的键与约定不符：缺少 {sorted(missing)}，多出 {sorted(extra)}")
    return {**values, **fixed}


def _verify_sha256(path, expected, label):
    if not path.is_file():
        raise FileNotFoundError(f"缺少 {label}：{path}")
    with path.open("rb") as handle:
        if file_digest(handle, "sha256").hexdigest() != expected:
            raise ValueError(f"{label}校验失败：{path.name}")


@lru_cache(maxsize=1)
def _android_ocr_threads():
    from module.ocr.ncnn_engine import resolve_android_ocr_threads

    return resolve_android_ocr_threads()


@lru_cache(maxsize=1)
def _ocr_parameters():
    import rapidocr

    threads, _ = _android_ocr_threads()
    model_dir = Path(rapidocr.__file__).parent / "models"
    params = {
        "Global.model_root_dir": str(model_dir),
        "EngineConfig.onnxruntime.intra_op_num_threads": threads,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    for task, (name, expected) in _MODELS.items():
        path = model_dir / name
        _verify_sha256(path, expected, "OCR 模型")
        params[f"{task}.model_path"] = str(path)
    return params


@lru_cache(maxsize=2)
def _ncnn_ocr_parameters(workdir_str):
    """校验 APK 打包的 NCNN 模型与字典，返回 NCNN 配置；缺失或损坏时抛出异常由上层回退 ORT。"""
    import platform
    import rapidocr

    workdir = Path(workdir_str)
    ncnn_dir = workdir / "assets" / "model" / "ocr"
    paths = {}
    for key, (name, expected) in _NCNN_MODELS.items():
        path = ncnn_dir / name
        _verify_sha256(path, expected, "NCNN OCR 模型")
        paths[key] = str(path)

    dict_name, dict_expected = _PPOCR_DICT
    dict_path = Path(rapidocr.__file__).parent / "models" / dict_name
    _verify_sha256(dict_path, dict_expected, "OCR 字典")

    version_file = workdir / "assets" / "config" / "version.txt"
    app_version = version_file.read_text(encoding="utf-8").strip() if version_file.is_file() else "unknown"
    threads, thread_detail = _android_ocr_threads()
    probe_key = f"{app_version}:{platform.machine()}:{_NCNN_MODEL_FINGERPRINT}"
    return {
        **paths,
        "rec_keys_path": str(dict_path),
        "num_threads": threads,
        "thread_detail": thread_detail,
        "probe_path": str(workdir / "ncnn_ocr_probe.json"),
        "probe_key": probe_key,
    }


class _ApkCorruptedError(RuntimeError):
    """安装包内置运行库（Chaquopy .imy）校验失败时抛出的结构化异常。"""

    code = "apk_corrupted"


def _find_exception_in_chain(error, exc_type):
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, exc_type):
            return current
        current = current.__cause__ or current.__context__
    return None


def _sha1_reader(read_chunk, remaining=None):
    digest = hashlib.sha1()
    left = remaining
    while True:
        size = 256 * 1024 if left is None else min(256 * 1024, left)
        if size <= 0:
            break
        chunk = read_chunk(size)
        if not chunk:
            break
        digest.update(chunk)
        if left is not None:
            left -= len(chunk)
    return digest.hexdigest()


def _log_apk_zip_diagnostics(log, error):
    """遇到 zipfile.BadZipFile 时采集只读的 APK 与 requirements-common.imy 完整性线索。"""
    log.error(f"安装包内置运行库损坏（zipfile.BadZipFile）：{error}")
    try:
        from com.chaquo.python import Python
        import java.chaquopy

        context = Python.getPlatform().getApplication()
        source_dir = str(context.getApplicationInfo().sourceDir or "")
        apk_size = os.path.getsize(source_dir) if source_dir and os.path.isfile(source_dir) else None

        expected_sha1 = None
        build_file = java.chaquopy.AssetFile(context, "chaquopy/build.json")
        try:
            build_meta = json.loads(build_file.read().decode("utf-8"))
            expected_sha1 = (build_meta.get("assets") or {}).get("requirements-common.imy")
        finally:
            build_file.close()

        uncompressed = False
        offset = None
        length = None
        fd_note = None
        try:
            afd = context.getAssets().openFd("chaquopy/requirements-common.imy")
            try:
                uncompressed = True
                offset = int(afd.getStartOffset())
                length = int(afd.getLength())
            finally:
                afd.close()
        except Exception as fd_error:
            fd_note = f"{type(fd_error).__name__}: {fd_error}"

        asset_sha1 = None
        try:
            asset_file = java.chaquopy.AssetFile(context, "chaquopy/requirements-common.imy")
            try:
                asset_sha1 = _sha1_reader(asset_file.read)
            finally:
                asset_file.close()
        except Exception as read_error:
            asset_sha1 = f"error({type(read_error).__name__})"

        file_sha1 = None
        if uncompressed and source_dir and offset is not None and length is not None and os.path.isfile(source_dir):
            try:
                with open(source_dir, "rb") as handle:
                    handle.seek(offset)
                    file_sha1 = _sha1_reader(handle.read, remaining=length)
            except Exception as file_error:
                file_sha1 = f"error({type(file_error).__name__})"

        parts = [
            f"apk_size={apk_size}",
            f"imy_uncompressed={uncompressed}",
            f"expected_sha1={expected_sha1}",
            f"asset_sha1={asset_sha1}",
            f"file_sha1={file_sha1}",
        ]
        if offset is not None and length is not None:
            parts.append(f"imy_range={offset}+{length}")
        if fd_note:
            parts.append(f"openFd={fd_note}")
        log.warning("安装包运行库完整性诊断：" + ", ".join(parts))
    except Exception as diag_error:
        log.debug(f"跳过安装包运行库完整性诊断：{diag_error}")


def _init_android_ocr(ocr, bridge, log, workdir=None):
    """统一初始化 Android OCR：优先使用 NCNN 纯 CPU FP32，异常或首启崩溃时自动回退 ORT。"""
    bridge.ocrStarting()
    started = time.monotonic()
    root = str(Path(workdir).resolve() if workdir else Path.cwd().resolve())
    ncnn_cfg = None
    try:
        ncnn_cfg = _ncnn_ocr_parameters(root)
    except Exception as error:
        bad_zip = _find_exception_in_chain(error, zipfile.BadZipFile)
        if bad_zip is not None:
            _log_apk_zip_diagnostics(log, bad_zip)
            raise _ApkCorruptedError(f"安装包内置运行库损坏：{bad_zip}") from error
        log.warning(f"未启用 NCNN OCR，将使用 ONNXRuntime(CPU)：{error}")

    try:
        ocr.instance_ocr(
            force_onnx=(ncnn_cfg is None),
            runtime_params=_ocr_parameters,
            ncnn_config=ncnn_cfg,
        )
    except Exception as error:
        bad_zip = _find_exception_in_chain(error, zipfile.BadZipFile)
        if bad_zip is not None:
            _log_apk_zip_diagnostics(log, bad_zip)
            raise _ApkCorruptedError(f"安装包内置运行库损坏：{bad_zip}") from error
        raise
    elapsed = time.monotonic() - started
    bridge.ocrReady(round(elapsed * 1000))
    resolved = getattr(ocr, "_resolved_mode", None)
    threads, thread_detail = _android_ocr_threads()
    if isinstance(resolved, str) and resolved:
        log.info(f"OCR 运行时就绪（{resolved}，{threads} 线程，{thread_detail}），用时 {elapsed:.2f} 秒")
    else:
        log.info(f"OCR 运行时就绪，用时 {elapsed:.2f} 秒")
    return elapsed


class _TaskLog(logging.Handler):
    """把任务日志转给 Kotlin，并记下当前步骤里最后一条错误，作为这一步失败的原因。

    日志先去掉 UID 再交给 Kotlin。出错时优先获取新整屏，失败才用缓存，只留在内存里，
    收尾时遮挡 UID 后才写入文件，给「反馈」里的一键上报和打包用。
    """

    # 第一次出错时的画面和最近两次的。
    MAX_FRAMES = 3
    # 收尾时用 OCR 找画面里其他位置的账号标识，超时后剩下的画面只遮固定位置。
    MASK_SECONDS = 10

    def __init__(self, bridge, visible_level=logging.INFO, frame_size=FRAME_SIZE):
        from utils.logger.colorcodefilter import ColorCodeFilter
        from utils.privacy import scrub_text

        super().__init__(logging.DEBUG)
        self.setFormatter(ColorCodeFilter())
        self.scrub = scrub_text
        self.bridge = bridge
        self.visible_level = visible_level
        self.frame_size = frame_size
        self.step = None
        self.last_error = None
        # 组合任务里后续步骤会清空 last_error，这里单独留住本轮首次失败原因，
        # 避免收尾通知把后来成功步骤的摘要当成失败原因。
        self.first_failure = None
        self.diagnostics = []
        self.last_flush = time.monotonic()
        self.screen = None
        self.screen_time = 0
        self.screen_seq = None
        self.screen_passport_rect = None
        self.frames = []
        self.skipped_sensitive_frames = 0
        self.capture_error_screen = None
        self.get_passport_rect = None
        self._capturing_error = False

    def begin_step(self, name):
        self.step = name
        self.last_error = None

    def emit(self, record):
        title = getattr(record, "section_title", None)
        message = self.formatter.color_pattern.sub("", title) if title is not None else self.format(record)
        message = self.scrub(message)
        time_ms = int(record.created * 1000)
        if record.levelno < logging.INFO:
            stamp = self.formatter.formatTime(record, "%H:%M:%S")
            self.diagnostics.append((time_ms, f"{stamp} {message[:2000]}"))
            if len(self.diagnostics) >= 32 or time.monotonic() - self.last_flush >= 2:
                self.flush_diagnostics()
            return
        if record.levelno < self.visible_level:
            return
        self.flush_diagnostics()
        if record.levelno >= logging.ERROR:
            level = "ERROR"
            # run_steps 补的「<步骤名>未完成」不含原因，保留它之前的那条。
            if title is None and message != f"{self.step}未完成":
                self.keep_frame(time_ms, message)
                self.last_error = message
                if self.first_failure is None:
                    self.first_failure = message
            elif title is None and self.last_error is None:
                self.keep_frame(time_ms, message)
        elif record.levelno >= logging.WARNING:
            level = "WARNING"
        else:
            level = "INFO"
        self.bridge.log(time_ms, level, "TASK", message, title is not None)

    def flush_diagnostics(self):
        if self.diagnostics:
            start_ms = self.diagnostics[0][0]
            self.bridge.log(start_ms, "DEBUG", "TASK", "\n".join(text for _, text in self.diagnostics), False)
            self.diagnostics.clear()
            self.last_flush = time.monotonic()

    def remember_screen(self, image, *, seq=None, passport_rect=None):
        """记下最近的整屏，报错时无法取得新画面便回退到它。"""
        valid_seq = type(seq) is int and seq > 0
        repeated = valid_seq and self.screen is not None and seq == self.screen_seq
        self.screen = image
        self.screen_seq = seq if valid_seq else None
        self.screen_passport_rect = passport_rect
        if not repeated:
            self.screen_time = int(time.time() * 1000)

    def keep_frame(self, time_ms, message):
        if self._capturing_error:
            return
        self._capturing_error = True
        try:
            cached = True
            reason = None
            if self.capture_error_screen is not None and not self.bridge.isCancelled():
                try:
                    result = self.capture_error_screen()
                    if result and getattr(result[0], "size", None) == self.frame_size:
                        passport_rect = None
                        if callable(self.get_passport_rect):
                            try:
                                passport_rect = self.get_passport_rect()
                            except Exception:
                                passport_rect = None
                        self.remember_screen(result[0], passport_rect=passport_rect)
                        cached = False
                    else:
                        reason = "未取得可用的整屏画面"
                except Exception as error:
                    reason = self.scrub(_error_caption(str(error)))
            screen = self.screen
            if screen is None or any(frame[2] is screen for frame in self.frames):
                return
            frame_seq = self.screen_seq
            frame = (time_ms, self.screen_time, screen, _error_caption(message), cached, frame_seq,
                     self.screen_passport_rect, _is_login_caption(message))
            if len(self.frames) < self.MAX_FRAMES:
                self.frames.append(frame)
            else:
                self.frames[1:] = [self.frames[2], frame]
            if cached and reason is not None:
                stamp = datetime.fromtimestamp(self.screen_time / 1000).strftime("%Y-%m-%d %H:%M:%S")
                age = max(0, time_ms - self.screen_time) / 1000
                sequence = f"，seq={frame_seq}" if frame_seq is not None else ""
                self.bridge.log(time_ms, "WARNING", "TASK",
                                f"报错时获取新整屏截图失败，使用 {stamp} 的缓存画面（距报错 {age:.1f} 秒{sequence}）：{reason}", False)
        finally:
            self._capturing_error = False

    def save_frames(self, directory, ocr=None, cloud=False, *, pc=False, passport_rect=None):
        """遮挡 UID 后把出错画面写进 directory，frames.json 记下每张的时间和对应的错误。"""
        from utils.privacy import is_sensitive_login_screen, mask_pc_frame, mask_touch_frame

        frames, self.frames = self.frames, []
        self.skipped_sensitive_frames = 0
        if not frames:
            return []
        folder = Path(directory)
        deadline = time.monotonic() + self.MASK_SECONDS
        index = []
        for error_time, screen_time, screen, caption, cached, frame_seq, frame_passport_rect, sensitive_caption in frames:
            image = screen.convert("RGB")
            lines = None
            if ocr is not None and time.monotonic() < deadline:
                try:
                    lines = ocr.recognize_multi_lines(image) or []
                except Exception:
                    # OCR 自己会记下原因；这张只遮固定位置，App 里会提示用户点开检查。
                    lines = None
            login_caption = sensitive_caption or _is_login_caption(caption)
            if (lines is not None and is_sensitive_login_screen(lines)) or (lines is None and login_caption):
                self.skipped_sensitive_frames += 1
                continue
            if not index:
                folder.mkdir(parents=True, exist_ok=True)
            if pc:
                mask_pc_frame(image, lines, passport_rect=frame_passport_rect or passport_rect)
            else:
                mask_touch_frame(image, lines, cloud)
            name = f"error-{len(index) + 1}.png"
            partial = folder / f"{name}.part"
            image.save(partial, "PNG")
            os.replace(partial, folder / name)
            # 只有 OCR 确实识别出内容才算完成文字复查；空结果不能作为出站核验依据。
            index.append({"file": name, "error_time": error_time, "frame_time": screen_time,
                          "message": caption, "ocr": bool(lines), "cached": cached})
            if frame_seq is not None:
                index[-1]["frame_seq"] = frame_seq
        if index:
            (folder / "frames.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        return index


_LOGIN_CAPTION_TOKENS = (
    "手动登录", "manual_action_required", "登录或安全验证", "webview_not_logged_in", "尚未登录",
)


def _is_login_caption(message):
    return bool(message) and any(token in message for token in _LOGIN_CAPTION_TOKENS)


def _error_caption(message):
    """一条错误日志的简短说明：异常栈取最后一行，其余取第一行。"""
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if not lines:
        return ""
    return (lines[-1] if lines[0].startswith("Traceback") else lines[0])[:160]


def _extract_game_exit_summary(event):
    """从看门狗退出或回迁熔断事件提取精简、脱敏的归因摘要，供 App 展示分级排查建议。"""
    name = event.get("event")
    summary = {}
    if name == "move_back_failed" and event.get("final") and event.get("reason") == "game_exited_after_move_back":
        summary["exit_context"] = "after_move_back"
        if event.get("pulled_to_primary") is True:
            summary["pulled_to_primary"] = True
        return summary
    if name != "game_exited":
        return None
    diagnostics = event.get("diagnostics")
    assessment = diagnostics.get("assessment") if isinstance(diagnostics, dict) else None
    if isinstance(assessment, dict):
        for key in ("category", "basis", "caller_hint"):
            value = assessment.get(key)
            if isinstance(value, str) and value:
                summary[key] = value
        for key in ("reason", "status"):
            value = assessment.get(key)
            if type(value) is int:
                summary[key] = value
        exit_info = assessment.get("exit_info")
        if isinstance(exit_info, dict):
            if "reason" not in summary and type(exit_info.get("reason")) is int:
                summary["reason"] = exit_info["reason"]
            if "status" not in summary and type(exit_info.get("status")) is int:
                summary["status"] = exit_info["status"]
    observation = event.get("observation")
    if isinstance(observation, dict):
        context = observation.get("exit_context")
        if isinstance(context, str) and context:
            summary["exit_context"] = context
        if observation.get("pulled_to_primary_without_sdk") is True:
            summary["pulled_to_primary"] = True
    return summary or None


def _read_controller_passport_rect(controller):
    """读取网页云游戏控制器提供的动态大厅通行证 ID 坐标框（如有）。"""
    if controller is None:
        return None
    getter = getattr(controller, "get_passport_rect", None)
    if callable(getter):
        try:
            rect = getter()
            if rect is not None:
                return rect
        except Exception:
            pass
    for attr in ("passport_rect", "last_passport_rect"):
        rect = getattr(controller, attr, None)
        if rect is not None:
            return rect
    return None


def _remember_screens(handler, controller, frame_size=None):
    """启动和任务每次取到整屏画面时交给 handler，返回撤掉这层包装的函数。"""
    expected_size = frame_size or getattr(handler, "frame_size", FRAME_SIZE)
    previous = vars(controller).get("capture_frame", _MISSING)
    capture_frame = controller.capture_frame

    def take_and_remember(*args, **kwargs):
        result = capture_frame(*args, **kwargs)
        if result and getattr(result[0], "size", None) == expected_size:
            handler.remember_screen(
                result[0],
                seq=getattr(controller, "frame_sequence", None),
                passport_rect=_read_controller_passport_rect(controller),
            )
        return result

    controller.capture_frame = take_and_remember

    def restore():
        if previous is _MISSING:
            vars(controller).pop("capture_frame", None)
        else:
            controller.capture_frame = previous

    return restore


# ── 安卓端消息出站守卫 ─────────────────────────────────────────────────────
# 桌面端的通知策略不做改动；安卓端所有出站图片统一在此核验脱敏，
# 并记下本轮已投递的通知，避免重复补发或沿用上一轮收件人。
_NOTIFICATION_STATE = {
    "frames_dir": None,
    "verified_frames": frozenset(),
    "delivered": [],
    "host_failures": set(),
    "pc": False,
    "cloud": True,
    "passport_rect": None,
}


def _reset_notifiers():
    """每轮开始清空上一轮的推送渠道，配置写入失败时不再发给上一轮收件人。"""
    try:
        from module.notification import notif
        notif.notifiers = {}
    except Exception:
        pass


def _sanitize_notification_image(image):
    """核验并生成脱敏后的出站图片；无法确认已脱敏时返回 None（改发文字）。"""
    import io

    frames_dir = _NOTIFICATION_STATE.get("frames_dir")
    if isinstance(image, (str, os.PathLike)):
        path = Path(image)
        if (frames_dir and path.parent == Path(frames_dir)
                and path.name in _NOTIFICATION_STATE.get("verified_frames", ())
                and path.is_file()):
            return str(path)
    try:
        from PIL import Image as PILImage

        # 通知接口同时支持 PIL.Image.Image 实例、路径与文件流，逐类取 RGB 副本。
        if isinstance(image, PILImage.Image):
            frame = image.convert("RGB")
        else:
            if isinstance(image, io.BytesIO):
                image.seek(0)
            frame = PILImage.open(image).convert("RGB")
    except Exception:
        return None
    try:
        from module.ocr import ocr as ocr_engine
        lines = ocr_engine.recognize_multi_lines(frame)
    except Exception:
        lines = None
    # OCR 不可用、超时或没有识别到任何文字，都无法确认画面已脱敏，改发纯文字。
    if not lines:
        return None
    try:
        from utils.privacy import is_sensitive_login_screen, mask_pc_frame, mask_touch_frame
        if is_sensitive_login_screen(lines):
            return None
        if _NOTIFICATION_STATE.get("pc"):
            mask_pc_frame(frame, lines, passport_rect=_NOTIFICATION_STATE.get("passport_rect"))
        else:
            mask_touch_frame(frame, lines, _NOTIFICATION_STATE.get("cloud", True))
        output = io.BytesIO()
        frame.save(output, format="PNG")
        output.seek(0)
        return output
    except Exception:
        return None


def _install_notification_guard():
    """一次性包装 notif.notify，对所有出站图片做统一脱敏核验并记录本轮投递。"""
    from module.notification import notif
    from module.notification.notification import NotificationLevel

    if getattr(notif, "_m7a_guard", False):
        return
    original = notif.notify

    def guarded(content="", image=None, level=NotificationLevel.ALL,
                _image_already_processed=False, **kwargs):
        if image is not None:
            # 确认本次没有图片出站渠道时直接丢弃图片，避免无谓的整屏拷贝、OCR 与 PNG 编码。
            has_image_channel = bool(
                notif.image_enable
                and getattr(notif, "_has_image_notifier", lambda: False)()
            )
            if not has_image_channel:
                image = None
            else:
                clean = _sanitize_notification_image(image)
                if clean is None:
                    logging.getLogger("m7a.notification").warning(
                        "通知截图未通过脱敏核验，改为仅发送文字"
                    )
                image = clean
        try:
            original(content=content, image=image, level=level,
                     _image_already_processed=_image_already_processed, **kwargs)
        finally:
            # 记录本轮经过级别过滤的通知，供收尾判断是否已投递过结果；
            # 渠道为空时 notify 是空操作，去重与否都不影响实际投递。
            if notif.level_filter != NotificationLevel.ERROR or level == NotificationLevel.ERROR:
                _NOTIFICATION_STATE["delivered"].append((level, content))

    notif.notify = guarded
    notif._m7a_guard = True


def _begin_notification_round(frames_dir=None, *, pc=False, cloud=True, passport_rect=None):
    """每轮任务开始：清空上一轮投递记录与渠道，必要时安装出站守卫。"""
    _NOTIFICATION_STATE.update({
        "frames_dir": str(frames_dir) if frames_dir else None,
        "verified_frames": frozenset(),
        "delivered": [],
        "host_failures": set(),
        "pc": pc,
        "cloud": cloud,
        "passport_rect": passport_rect,
    })
    _reset_notifiers()
    _install_notification_guard()


def _save_error_frames(handler, directory, ocr, cloud, log, *, pc=False, passport_rect=None):
    """收尾时把出错画面遮挡后存下。这一步失败不影响任务结果，只记一条警告。"""
    try:
        saved = handler.save_frames(directory, ocr, cloud, pc=pc, passport_rect=passport_rect)
    except Exception as error:
        log.warning(f"出错时的游戏画面未能保存：{error}")
        return []
    if saved:
        log.info(f"已保存出错时的游戏画面 {len(saved)} 张，UID 已遮挡。需要反馈时，点「反馈」一键上报")
        unchecked = sum(not item["ocr"] for item in saved)
        if unchecked:
            log.info(f"其中 {unchecked} 张没能用文字识别复查，只遮了固定位置，发出去之前请点开看一眼")
    elif handler.last_error and handler.screen is None:
        log.warning("本轮未取得可用的整屏游戏画面，无法保存出错截图")
    if getattr(handler, "skipped_sensitive_frames", 0):
        log.info(f"为保护账号隐私，已跳过保存 {handler.skipped_sensitive_frames} 张登录或验证页面截图")
    # 只把经过 OCR 复查确认脱敏的画面列入出站白名单，其余画面改发纯文字。
    _NOTIFICATION_STATE["frames_dir"] = str(directory)
    _NOTIFICATION_STATE["verified_frames"] = frozenset(
        item["file"] for item in saved if item.get("ocr")
    )
    return saved or []


def _error_notification_message(error, fallback=""):
    """用通知模板把失败原因格式化成文案；模板缺失时退化为固定文案。"""
    template = cfg_get("notify_template", {}) or {}
    text = getattr(error, "notification_message", None) or str(error) or fallback or "任务未完成"
    try:
        return template.get("ErrorOccurred", "发生错误 {error}").format(error=text)
    except Exception:
        return f"发生错误 {text}"


def _is_user_stopped(bridge):
    """只有用户主动取消才对结果通知保持静默；WebView 故障等强制结束仍算真实故障。"""
    method = getattr(bridge, "isUserStopped", None)
    if callable(method):
        try:
            return bool(method())
        except Exception:
            pass
    return bool(bridge.isCancelled())


def _notify_task_result(log, message, saved_frames, frames_dir, level=None, host_code=None):
    """把本轮结果补发到消息推送渠道。

    桌面端由 main.py 在任务收尾时调用 notif.flush_batch() / notif.notify()；
    安卓端重写了任务调度，必须在这里显式补上。先冲刷任务过程中合并收集的通知，
    只有本轮尚未投递过对应结果时才补发一条，避免同一轮失败重复推送；
    继续遵守 notif 内部的通知级别过滤。发送失败只记警告，不影响任务结果。

    host_code 非空时按宿主故障码独立去重：宿主故障是任务内错误之外的最终结果，
    即使本轮已发过任务 ERROR（如差分失败），仍应补发一次该故障通知。
    """
    from module.notification import notif
    from module.notification.notification import NotificationLevel

    level = level or NotificationLevel.ERROR
    try:
        # 先冲刷任务过程中合并收集的通知（notify_merge=true 时有效）。
        notif.flush_batch()
        if not message:
            return
        if host_code is not None:
            host_failures = _NOTIFICATION_STATE.setdefault("host_failures", set())
            if host_code in host_failures:
                return
        else:
            delivered = _NOTIFICATION_STATE.get("delivered", [])
            # 失败通知只要本轮已发过 ERROR 就不再补发；成功摘要在本轮尚无任何投递时才补发。
            if level == NotificationLevel.ERROR:
                if any(sent_level == NotificationLevel.ERROR for sent_level, _ in delivered):
                    return
            elif delivered:
                return
        image = None
        if frames_dir:
            for frame in saved_frames or ():
                candidate = Path(frames_dir) / frame["file"]
                if candidate.is_file() and frame.get("ocr", True):
                    image = str(candidate)
                    break
        notif.notify(content=message, image=image, level=level)
        if host_code is not None:
            _NOTIFICATION_STATE.setdefault("host_failures", set()).add(host_code)
    except Exception as error:
        log.warning(f"任务结果通知发送失败：{type(error).__name__}: {error}")


def _report_device_disconnect(bridge, error):
    from module.logger import log

    try:
        bridge.deviceDisconnected(str(error))
    except Exception as diagnostic_error:
        log.warning(f"设备服务断连诊断未能取得：{diagnostic_error}")


class _AppSession:
    # 覆盖设备端善后进程首次冷启动就绪（3s）+ 静音执行（5s）与余量，避免服务端未返回前客户端先拆连接。
    _AUDIO_TIMEOUT = 10
    # 设备端偶尔卡顿几秒才回包（实测有约 8.5 秒才写回取帧响应的），过了请求时限再多等这么久，
    # 不要 4 秒一到就拆连接、中断整轮任务。收尾时不再多等。
    _LATE_REPLY_GRACE = 8.0

    def __init__(self, client, bridge):
        self.client = client
        client.late_reply_grace = self._LATE_REPLY_GRACE
        self.bridge = bridge
        self._muted_package = None
        self._disconnect_reported = False
        # 收尾时即使已经按了停止，也要能关闭云·星穹铁道。
        self.cleaning = False

    def request(self, command, **params):
        from module.game.adb_transport import AdbError
        from utils.pause import RunStopRequested

        if self.bridge.isCancelled() and not self.cleaning and params.get("action") != "up":
            raise RunStopRequested()
        try:
            return self.client.request(command, **params)
        except AdbError as error:
            if error.code == "disconnected":
                self.report_disconnection(error)
            raise

    def report_disconnection(self, error):
        if not self._disconnect_reported:
            self._disconnect_reported = True
            _report_device_disconnect(self.bridge, error)

    def set_game_mute(self, package, on):
        if on:
            self._muted_package = package
        self.bridge.audioRecoveryPending(True)
        result, _ = self.request("mute", timeout=self._AUDIO_TIMEOUT, package=package, on=on)
        if not on:
            self.bridge.audioRecoveryPending(False)
        return result

    def record_event(self, event):
        name = event["event"]
        if name == "cloud_state":
            # 云·星穹铁道的大厅、排队和进入游戏，进度原文 Python 日志里已经记过。
            self.bridge.cloudState(str(event.get("state") or ""), event.get("progress"))
            return
        if name == "startup_input_unresponsive":
            # 启动期连续点按标题无响应，提示文字已由任务日志记录，这里只通知 App 提前展示排查提示。
            self.bridge.startupInputUnresponsive()
            return
        if name == "startup_display_degraded":
            # 启动期检测到标题文字可见但画面存在缩放或模糊，提示文字已由任务日志记录，这里通知 App 提前展示排查提示。
            details = event.get("details")
            payload = json.dumps(details, ensure_ascii=False) if isinstance(details, dict) and details else None
            self.bridge.startupDisplayDegraded(payload)
            return
        if name in {"game_exited", "recovery_failed"} or (name == "move_back_failed" and event.get("final")):
            level = "ERROR"
        elif name in {"watchdog_error", "manual_action_required", "move_back_failed",
                      "move_back_frame_timeout", "frames_stalled", "relaunch_failed"} or (
            name == "device_wake" and (event.get("tripped") or event.get("error") or event.get("panel_reapplied") is False)
        ):
            level = "WARNING"
        else:
            level = "INFO"
        diagnostics = event.get("diagnostics")
        visible_event = {key: value for key, value in event.items() if key != "diagnostics"}
        self.bridge.log(int(time.time() * 1000), level, "DEVICE", f"ADB 看门狗 {name}：{visible_event}", False)
        if name == "device_wake" and event.get("panel_reapplied") is False and event.get("panel_off", False) is False:
            self.bridge.panelChanged(False)
            self.bridge.log(int(time.time() * 1000), "WARNING", "DEVICE",
                            "唤醒后未能重新关闭实体面板，已切换为保持亮屏状态", False)
        if isinstance(diagnostics, dict):
            # 独立写入诊断日志，原始系统记录及两次复核都随「上报问题」上传，不挤占可见日志。
            for section, evidence in diagnostics.items():
                self.bridge.log(int(time.time() * 1000), "DEBUG", "DEVICE",
                                f"游戏退出诊断 {section}：{evidence}", False)
        exit_summary = _extract_game_exit_summary(event)
        if exit_summary:
            notify_exit = getattr(self.bridge, "gameExitDetails", None)
            if callable(notify_exit):
                notify_exit(json.dumps(exit_summary, ensure_ascii=False))
        if name == "watchdog_started":
            display = (event.get("task") or {}).get("display_id")
        elif name == "task_display_changed":
            display = event.get("to")
        else:
            display = event.get("display_id")
        # 仅区分界面事件。设备尚有移回次数时，不能提前显示最终失败。
        if name == "move_back_failed" and event.get("final") is False:
            name = "move_back_retrying"
        self.bridge.gameEvent(name, display if display is not None else -1)

    def is_game_running(self):
        status, _ = self.request("status")
        return status["watchdog"].get("pid", -1) > 0

    def close(self):
        from module.game.adb_transport import AdbError
        from module.logger import log

        try:
            if self._muted_package is not None and not self.client.closed:
                package, self._muted_package = self._muted_package, None
                try:
                    self.client.request("mute", timeout=self._AUDIO_TIMEOUT, package=package, on=False)
                    self.bridge.audioRecoveryPending(False)
                except AdbError as error:
                    log.warning(f"游戏音频恢复仍待确认：{error}")
            if not self.client.closed:
                self.client.request("shutdown", timeout=2)
        finally:
            self.client.close()


def _accepts_kwarg(fn, name):
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())


def _call_with_optional_summary(fn, *args, on_summary=None, **kwargs):
    if on_summary is not None and _accepts_kwarg(fn, "on_summary"):
        kwargs["on_summary"] = on_summary
    return fn(*args, **kwargs)


def _any_webcloud_activity_enabled(cfg):
    return bool(cfg.activity_enable) and any((
        cfg.activity_dailycheckin_enable,
        cfg.activity_gardenofplenty_enable,
        cfg.activity_realmofthestrange_enable,
        cfg.activity_planarfissure_enable,
    ))


def _any_webcloud_double_activity_enabled(cfg):
    return bool(cfg.activity_enable) and any((
        cfg.activity_gardenofplenty_enable,
        cfg.activity_realmofthestrange_enable,
        cfg.activity_planarfissure_enable,
    ))


def _any_webcloud_reward_enabled(cfg):
    return bool(cfg.reward_enable) and any((
        cfg.reward_dispatch_enable,
        cfg.reward_mail_enable,
        cfg.reward_assist_enable,
        cfg.reward_srpass_enable,
        cfg.reward_message_enable,
        cfg.reward_achievement_enable,
    ))


def _run_webcloud_composite(cfg, *, full_run, on_summary, on_step):
    """网页版电脑日常（ROUTINE）与完整运行（MAIN）扁平步骤编排，步骤名与 Kotlin StepId 对齐。"""
    from module.localization import tr
    from module.overview import plan
    from tasks.base.task_steps import run_steps
    from tasks.daily.buildtarget import BuildTarget
    from tasks.daily.daily import Daily
    from tasks.daily.redemption import Redemption
    from tasks.power.policy import SupportDemand
    from tasks.power.power import Power
    import tasks.reward as reward
    from tasks.weekly.echoofwar import Echoofwar

    summaries = []
    step_summaries = {}

    def collector(name):
        if on_summary is None and on_step is None:
            return None

        def collect(text):
            if text:
                summaries.append(text)
                step_summaries[name] = text

        return collect

    demand = SupportDemand()

    def query_support():
        demand.pending = Daily.support_demand(full_run=full_run).pending

    def run_activity():
        import tasks.activity as pc_activity
        return pc_activity.start(support=demand)

    steps = []
    if cfg.reward_enable and cfg.reward_redemption_code_enable:
        steps.append(("兑换码", Redemption.get))
    if cfg.power_enable and cfg.break_down_level_four_relicset:
        steps.append(("每周遗器清理", Power.run_weekly_relic_cleanup))
    if cfg.power_enable and cfg.build_target_enable:
        steps.append(("培养目标", BuildTarget.init_build_targets))
    if cfg.power_enable or _any_webcloud_double_activity_enabled(cfg):
        steps.append(("查询支援实训", query_support))
    if _any_webcloud_activity_enabled(cfg):
        steps.append(("活动", run_activity))
    if cfg.power_enable and cfg.echo_of_war_enable:
        if not full_run or plan.due("week", cfg.get_value("echo_of_war_timestamp", 0), cfg.refresh_hour):
            steps.append(("历战余响", lambda: Echoofwar.start(support=demand)))
    if cfg.power_enable:
        steps.append(("清体力", lambda: _call_with_optional_summary(
            Power.run, skip_weekly_cleanup=True, support=demand, on_summary=collector("清体力"),
        )))

    if full_run:
        if cfg.asset_manager_enable and cfg.asset_self_molding_resin_enable:
            if plan.due("month", cfg.get_value("asset_self_molding_resin_timestamp", 0), cfg.refresh_hour):
                from tasks.daily.synthesis import Synthesis
                steps.append(("合成自塑尘脂", Synthesis.self_molding_resin))
        if cfg.asset_manager_enable and any(
            cfg.get_value(base + "_enable", False) and plan.ember_due(cfg, base + "_timestamp")
            for _, base, _ in plan.EMBER_ITEMS
        ):
            from tasks.daily.ember_exchange import EmberExchange
            steps.append(("余烬兑换", EmberExchange.start))
        if cfg.currencywars_enable and plan.due("week", cfg.get_value("currencywars_timestamp", 0), cfg.refresh_hour):
            steps.append(("货币战争", Daily._run_currency_wars))
        if cfg.weekly_divergent_enable and plan.due("week", cfg.get_value("weekly_divergent_timestamp", 0), cfg.refresh_hour):
            steps.append(("差分宇宙", Daily._run_weekly_divergent))
        if cfg.forgottenhall_enable and plan.due("week", cfg.get_value("forgottenhall_timestamp", 0), cfg.refresh_hour):
            import tasks.challenge as pc_challenge
            steps.append(("混沌回忆", lambda: pc_challenge.start("memoryofchaos")))
        if cfg.purefiction_enable and plan.due("week", cfg.get_value("purefiction_timestamp", 0), cfg.refresh_hour):
            import tasks.challenge as pc_challenge
            steps.append(("虚构叙事", lambda: pc_challenge.start("purefiction")))
        if cfg.apocalyptic_enable and plan.due("week", cfg.get_value("apocalyptic_timestamp", 0), cfg.refresh_hour):
            import tasks.challenge as pc_challenge
            steps.append(("末日幻影", lambda: pc_challenge.start("apocalyptic")))

    if _any_webcloud_reward_enabled(cfg):
        steps.append(("日常领奖", reward.start))
    if cfg.daily_enable or (cfg.reward_enable and cfg.reward_quest_enable):
        steps.append(("每日实训", lambda: _call_with_optional_summary(
            Daily.run, full_run=full_run, on_summary=collector("每日实训"),
        )))

    def report(name, state):
        on_step(name, state, step_summaries.get(name))

    result = run_steps(steps, on_step=None if on_step is None else report)
    if summaries and on_summary is not None:
        on_summary(tr("；").join(summaries))
    return result


def _run_webcloud_routine(cfg, *, on_summary, on_step):
    """网页版电脑日常扁平步骤编排，步骤名与 Kotlin TaskSteps.StepId 对齐。"""
    return _run_webcloud_composite(cfg, full_run=False, on_summary=on_summary, on_step=on_step)


def _run_webcloud_main(cfg, *, on_summary, on_step):
    """网页版电脑完整运行扁平步骤编排，步骤名与 Kotlin TaskSteps.StepId 对齐。"""
    return _run_webcloud_composite(cfg, full_run=True, on_summary=on_summary, on_step=on_step)


def _run_webcloud_loop(task_label, run_once, bridge, log):
    """循环运行电脑版周常玩法，连续多次失败时自动止损，避免空耗云游戏时长。"""
    from utils.pause import RunStopRequested, pause_ctl

    completed = 0
    consecutive_failures = 0
    while True:
        pause_ctl.checkpoint()
        if bridge.isCancelled():
            raise RunStopRequested()
        ok = run_once() is not False
        if bridge.isCancelled():
            raise RunStopRequested()
        if ok:
            completed += 1
            consecutive_failures = 0
            log.info(f"{task_label}循环已完成第 {completed} 轮，准备继续下一轮")
        else:
            consecutive_failures += 1
            log.warning(
                f"{task_label}循环本轮未完成（连续失败 {consecutive_failures}/{_WEBCLOUD_LOOP_MAX_CONSECUTIVE_FAILURES}）"
            )
            if consecutive_failures >= _WEBCLOUD_LOOP_MAX_CONSECUTIVE_FAILURES:
                log.error(f"{task_label}连续 {_WEBCLOUD_LOOP_MAX_CONSECUTIVE_FAILURES} 轮未完成，已自动停止循环")
                return False


_WEBCLOUD_BOOT_CANDIDATES = frozenset({"main", "menu", "monthly_card", "click_enter", "start_game"})
_WEBCLOUD_NON_READY_SCREENS = frozenset({"click_enter", "start_game", "enter_cloud_game", "monthly_card"})
_WEBCLOUD_MAX_UNRESPONSIVE_ENTRY_CLICKS = 4
_WEBCLOUD_STARTUP_POPUPS = (
    ("./assets/images/screen/click_enter.png", 0.9, "点击进入", 3.0),
    ("./assets/images/screen/start_game.png", 0.9, "开始游戏", 2.5),
    ("./assets/images/screen/agree_update.png", 0.9, "同意协议更新", 1.5),
    ("./assets/images/screen/cloud/accept.png", 0.9, "免责声明接受", 1.5),
    ("./assets/images/screen/cloud/next_time.png", 0.9, "添加到桌面下次再说", 1.5),
    ("./assets/images/screen/cloud/close.png", 0.9, "关闭网页保存提示", 1.5),
)


def _frames_nearly_identical(img_a, img_b, *, threshold=1.5):
    """极轻量 64x36 灰度平均绝对差对比，用于判定连续点击标题入口后画面是否完全无响应。"""
    if img_a is None or img_b is None:
        return False
    if not (hasattr(img_a, "resize") and hasattr(img_b, "resize")):
        return False
    try:
        a_bytes = img_a.resize((64, 36)).convert("L").tobytes()
        b_bytes = img_b.resize((64, 36)).convert("L").tobytes()
        if not a_bytes or len(a_bytes) != len(b_bytes):
            return False
        mad = sum(abs(x - y) for x, y in zip(a_bytes, b_bytes)) / float(len(a_bytes))
        return mad <= float(threshold)
    except Exception:
        return False


def _sleep_webcloud_startup(seconds, bridge):
    from utils.pause import RunStopRequested, pause_ctl

    deadline = time.monotonic() + max(0.0, float(seconds))
    while True:
        pause_ctl.checkpoint()
        if bridge.isCancelled():
            raise RunStopRequested()
        left = deadline - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.1, left))


def _wait_for_webcloud_game_ready(controller, screen, auto, bridge, cfg, log, *, timeout_seconds=None, poll_interval=1.0):
    """在云游戏串流首帧后，自动点击标题页进入游戏并等待进入游戏内可操作界面。"""
    from module.game.cloud_errors import WebCloudError
    from utils.pause import RunStopRequested, pause_ctl

    timeout = float(timeout_seconds) if timeout_seconds is not None else float(getattr(cfg, "start_game_timeout", 10) or 10) * 60.0
    timeout = max(5.0, timeout)

    def active_now():
        return time.monotonic() - pause_ctl.paused_seconds

    start_at = active_now()
    clicked_enter_at = None
    last_entry_target = None
    last_entry_frame = None
    unresponsive_entry_clicks = 0
    last_overlay_check_at = -1e9
    last_ocr_check_at = -1e9
    last_esc_at = -1e9
    check_interruptions = getattr(controller, "check_cloud_game_interruptions", None)
    dismiss_overlays = getattr(controller, "dismiss_overlays", None)

    def note_entry_click(target_key, target_label, frame_snapshot):
        nonlocal last_entry_target, last_entry_frame, unresponsive_entry_clicks
        if last_entry_target == target_key and _frames_nearly_identical(last_entry_frame, frame_snapshot):
            unresponsive_entry_clicks += 1
            if unresponsive_entry_clicks >= _WEBCLOUD_MAX_UNRESPONSIVE_ENTRY_CLICKS:
                raise WebCloudError(
                    "webview_input_unresponsive",
                    f"连续 {unresponsive_entry_clicks} 次点击「{target_label}」后画面无变化，网页输入无响应",
                    detail=target_key,
                )
        else:
            unresponsive_entry_clicks = 0
        last_entry_target = target_key
        last_entry_frame = frame_snapshot

    def reset_entry_tracking():
        nonlocal last_entry_target, last_entry_frame, unresponsive_entry_clicks
        last_entry_target = None
        last_entry_frame = None
        unresponsive_entry_clicks = 0

    while True:
        pause_ctl.checkpoint()
        if bridge.isCancelled():
            raise RunStopRequested()
        if callable(check_interruptions):
            check_interruptions()
        now = active_now()
        if callable(dismiss_overlays) and (now - start_at) <= 45.0 and (now - last_overlay_check_at) >= 2.5:
            last_overlay_check_at = now
            dismiss_overlays(respect_pause=True, max_rounds=4)

        auto.take_screenshot()
        current_frame = getattr(auto, "screenshot", None)

        if screen.get_current_screen(
            autotry=False,
            max_retries=1,
            take_screenshot=False,
            allow_text_fallback=False,
            candidate_screens=_WEBCLOUD_BOOT_CANDIDATES,
        ):
            cur = getattr(screen, "current_screen", None)
            if cur not in _WEBCLOUD_NON_READY_SCREENS:
                log.info(f"游戏已进入可操作界面：{cur}")
                return True
            if cur == "monthly_card":
                reset_entry_tracking()
                auto.click_element("./assets/images/screen/monthly_card.png", "image", 0.88, take_screenshot=False)
                log.info("检测到月卡界面，已点击领取")
                _sleep_webcloud_startup(2.0, bridge)
                continue
            if cur == "click_enter":
                if auto.click_element("./assets/images/screen/click_enter.png", "image", 0.9, take_screenshot=False):
                    note_entry_click("click_enter", "点击进入", current_frame)
                    clicked_enter_at = active_now()
                    log.info("检测到「点击进入」，已点击进入游戏")
                    _sleep_webcloud_startup(3.0, bridge)
                    continue
            if cur == "start_game":
                if auto.click_element("./assets/images/screen/start_game.png", "image", 0.9, take_screenshot=False):
                    note_entry_click("start_game", "开始游戏", current_frame)
                    log.info("检测到「开始游戏」，已点击")
                    _sleep_webcloud_startup(2.5, bridge)
                    continue

        acted = False
        for img_path, threshold, label, wait_s in _WEBCLOUD_STARTUP_POPUPS:
            if auto.click_element(img_path, "image", threshold, take_screenshot=False):
                if label == "点击进入":
                    note_entry_click("click_enter", label, current_frame)
                    clicked_enter_at = active_now()
                elif label == "开始游戏":
                    note_entry_click("start_game", label, current_frame)
                else:
                    reset_entry_tracking()
                log.info(f"启动阶段检测到「{label}」，已点击")
                _sleep_webcloud_startup(wait_s, bridge)
                acted = True
                break
        if acted:
            continue

        if auto.click_element("./assets/images/zh_CN/base/confirm.png", "image", 0.9, take_screenshot=False):
            reset_entry_tracking()
            log.info("启动阶段检测到确认弹窗，已点击确认")
            _sleep_webcloud_startup(2.0, bridge)
            continue

        if last_entry_target is not None and not _frames_nearly_identical(last_entry_frame, current_frame):
            reset_entry_tracking()

        now = active_now()
        if clicked_enter_at is not None or (now - start_at) >= 90.0:
            if screen.get_current_screen(
                autotry=False,
                max_retries=1,
                take_screenshot=False,
                allow_text_fallback=False,
            ):
                cur = getattr(screen, "current_screen", None)
                if cur not in _WEBCLOUD_NON_READY_SCREENS:
                    log.info(f"游戏已进入可操作界面：{cur}")
                    return True
            if (now - last_ocr_check_at) >= 12.0:
                last_ocr_check_at = now
                dismiss_popup = getattr(screen, "dismiss_startup_popup", None) or getattr(screen, "dismiss_story_recap", None)
                if callable(dismiss_popup) and dismiss_popup(take_screenshot=False):
                    _sleep_webcloud_startup(2.0, bridge)
                    continue
            if clicked_enter_at is not None and (now - clicked_enter_at) >= 20.0 and (now - last_esc_at) >= 8.0:
                last_esc_at = now
                auto.press_key("esc")
                log.debug("启动进入游戏后尚未识别到主界面，发送 Esc 尝试关闭弹窗")
                _sleep_webcloud_startup(2.0, bridge)
                continue

        if (now - start_at) >= timeout:
            raise WebCloudError("webview_page_not_ready", "等待进入游戏主界面超时")
        _sleep_webcloud_startup(poll_interval, bridge)


def _log_webcloud_vision_stats(log, ocr, auto, controller, run_started_at):
    """输出本轮手机端视觉识别与取帧耗时统计，便于 T4/T8 性能记录。"""
    parts = []
    if run_started_at is not None:
        parts.append(f"总耗时 {max(0.0, time.monotonic() - run_started_at):.1f} 秒")
    if ocr is not None:
        ocr_count = int(getattr(ocr, "ocr_count", 0) or 0)
        ocr_time = float(getattr(ocr, "ocr_time", 0.0) or 0.0)
        parts.append(f"OCR {ocr_count} 次共 {ocr_time:.2f} 秒")
    if auto is not None:
        tm_count = int(getattr(auto, "template_match_count", 0) or 0)
        tm_time = float(getattr(auto, "template_match_time", 0.0) or 0.0)
        parts.append(f"模板匹配 {tm_count} 次共 {tm_time:.2f} 秒")
    get_frame_stats = getattr(controller, "get_frame_stats", None)
    if callable(get_frame_stats):
        stats = get_frame_stats() or {}
        f_count = int(stats.get("count", 0) or 0)
        f_total = float(stats.get("total_s", 0.0) or 0.0)
        p50 = float(stats.get("p50_ms", 0.0) or 0.0)
        p95 = float(stats.get("p95_ms", 0.0) or 0.0)
        parts.append(f"取帧 {f_count} 次共 {f_total:.2f} 秒（P50={p50:.1f}ms，P95={p95:.1f}ms）")
    if parts:
        log.info("本轮识别与取帧统计：" + "；".join(parts))


def _run_webcloud(task, settings, language, bridge, *, frames_dir=None, web_host=None):
    """网页版 WebView 云游戏（pc_1080）任务入口。"""
    from module.config import cfg
    from module.localization import load_language
    from module.logger import log
    from utils.pause import RunStopRequested

    loggers = (log.logger, log.logger_title)
    original_level = log.logger.level
    effective_level = log.logger.getEffectiveLevel()
    handler = _TaskLog(bridge, visible_level=effective_level, frame_size=WEBCLOUD_FRAME_SIZE)
    existing_levels = [(output, output.level) for output in log.logger.handlers]
    for output, level in existing_levels:
        output.setLevel(max(level, effective_level))
    log.logger.setLevel(min(effective_level, logging.DEBUG))
    for logger in loggers:
        logger.addHandler(handler)
    controller = ocr = auto = restore_capture = None
    configured = ocr_ready = False
    run_started_at = time.monotonic()
    # 本轮收尾补发给消息推送渠道的文案与级别；取消时留空，只冲刷已收集的通知。
    result_message = None
    result_level = None
    _begin_notification_round(frames_dir, pc=True, cloud=True)

    def report_progress():
        try:
            payload = {
                key: cfg.get_value(key, 0 if key.endswith("_timestamp") else None)
                for key in WEBCLOUD_PROGRESS_KEYS
            }
            bridge.reportProgress(json.dumps(payload, ensure_ascii=False))
        except Exception as error:
            log.warning(f"未能把任务进度交回 App：{error}")

    try:
        if bridge.isCancelled():
            raise RunStopRequested()
        if task not in WEBCLOUD_TASKS:
            log.error(f"网页云游戏暂不支持任务：{task}")
            return "unsupported_task"
        values = build_settings(settings, run_mode=RUN_MODE_WEBVIEW_CLOUD)
        cfg.set_values(values)
        _init_notifiers(log)

        set_value = cfg.set_value
        had_set_value_override = "set_value" in vars(cfg)

        def set_value_and_report(key, value):
            result = set_value(key, value)
            if key in WEBCLOUD_PROGRESS_KEYS:
                report_progress()
            return result

        cfg.set_value = set_value_and_report
        configured = True
        load_language(language)

        from module.game import get_game_controller
        from module.ocr import ocr

        _init_android_ocr(ocr, bridge, log)
        ocr_ready = True

        if bridge.isCancelled():
            raise RunStopRequested()

        controller = get_game_controller("cloud")
        attach_web_host = getattr(controller, "attach_web_host", None)
        if callable(attach_web_host):
            attach_web_host(web_host, bridge)
        if callable(getattr(controller, "capture_frame", None)):
            restore_capture = _remember_screens(handler, controller, frame_size=WEBCLOUD_FRAME_SIZE)
        if frames_dir:
            handler.get_passport_rect = lambda: _read_controller_passport_rect(controller)
            capture_error = getattr(controller, "capture_error_frame", None)
            if callable(capture_error):
                handler.capture_error_screen = capture_error
            elif callable(getattr(controller, "capture_frame", None)):
                handler.capture_error_screen = lambda: controller.capture_frame(crop=(0, 0, 1, 1), prefer_frame=False)

        automation_loaded = "module.automation" in sys.modules
        from module.automation import auto
        from module.screen import screen
        from tasks.base.task_steps import FATAL_GAME_ERRORS, GameRecoveryError
        from tasks.daily.daily import Daily
        from tasks.power.policy import PowerError
        from tasks.power.power import Power
        if task in ("MAIN", "ROUTINE"):
            importlib.import_module("tasks.daily.buildtarget")
            importlib.import_module("tasks.daily.redemption")
            importlib.import_module("tasks.reward")
            importlib.import_module("tasks.weekly.echoofwar")
            if _any_webcloud_activity_enabled(cfg):
                importlib.import_module("tasks.activity")
            if cfg.power_enable and cfg.break_down_level_four_relicset:
                importlib.import_module("tasks.power.weekly_relic_cleanup")
        if task == "MAIN":
            if cfg.asset_manager_enable and any(cfg.get_value(base + "_enable", False) for _, base, _ in (
                ("星轨专票", "asset_ember_special_pass", 5),
                ("星轨通票", "asset_ember_regular_pass", 5),
                ("命运的足迹", "asset_ember_tracks_of_destiny", 2),
            )):
                importlib.import_module("tasks.daily.ember_exchange")
            if cfg.currencywars_enable:
                importlib.import_module("tasks.weekly.currency_wars")
            if cfg.weekly_divergent_enable:
                importlib.import_module("tasks.weekly.divergent_universe")
            if cfg.forgottenhall_enable or cfg.purefiction_enable or cfg.apocalyptic_enable:
                importlib.import_module("tasks.challenge")
        elif task == "REDEEM":
            importlib.import_module("tasks.daily.redemption")
        elif task in ("CURRENCY_WARS", "CURRENCY_WARS_LOOP"):
            importlib.import_module("tasks.weekly.currency_wars")
        elif task in ("DIVERGENT", "DIVERGENT_LOOP"):
            importlib.import_module("tasks.weekly.divergent_universe")
        elif task in ("FORGOTTEN_HALL", "PURE_FICTION", "APOCALYPTIC"):
            importlib.import_module("tasks.challenge")
        elif task == "UNKNOWABLE":
            importlib.import_module("tasks.weekly.unknowable")
        build_target = sys.modules.get("tasks.daily.buildtarget")
        if build_target is not None:
            build_target.BuildTarget.reset()

        # 复用进程或跨模式切换后刷新输入与 1080p 界面图，冷启动则复用刚刚绑定的控制器。
        if automation_loaded or auto.connection != ("cloud", "pc_1080"):
            auto.reload_connection()
        if hasattr(auto, "reset_match_stats"):
            auto.reset_match_stats()
        if ocr is not None:
            ocr.ocr_time = 0.0
            ocr.ocr_count = 0
        screen.reload_profile()

        started = time.monotonic()
        if bridge.isCancelled():
            raise RunStopRequested()
        if callable(getattr(bridge, "webPageReady", None)):
            bridge.webPageReady()
        start_process = getattr(controller, "start_game_process", None)
        if callable(start_process):
            if start_process() is False:
                raise RuntimeError("网页云游戏启动失败")
        if bridge.isCancelled():
            raise RunStopRequested()
        enter_cloud = getattr(controller, "enter_cloud_game", None)
        if callable(enter_cloud):
            if enter_cloud() is False:
                raise RuntimeError("进入网页云游戏失败")
        if bridge.isCancelled():
            raise RunStopRequested()
        _wait_for_webcloud_game_ready(controller, screen, auto, bridge, cfg, log)
        if bridge.isCancelled():
            raise RunStopRequested()
        elapsed = time.monotonic() - started
        log.info(f"网页云游戏进入游戏就绪，用时 {elapsed:.1f} 秒")
        bridge.gameReady(round(elapsed * 1000))

        summary = None

        def keep_summary(text):
            nonlocal summary
            summary = text

        def report_step(name, state, step_summary=None):
            if state == "started":
                handler.begin_step(name)
                detail = None
            elif state == "succeeded":
                detail = step_summary
            else:
                detail = handler.last_error
                # 失败步骤只记 WARNING 时 last_error 为空，仍从该步骤保存原因；
                # 不用 step_summary（单任务传入的是成功摘要），避免把「兑换成功 1 个」当成失败原因。
                if handler.first_failure is None:
                    handler.first_failure = detail or f"{name}未完成"
            bridge.reportStep(name, state, detail)

        def run_single_step(step_name, action):
            report_step(step_name, "started")
            try:
                ok = action()
            except GameRecoveryError as error:
                if getattr(error, "code", None):
                    raise
                log.error(f"{step_name}未完成：{error}")
                ok = False
            except FATAL_GAME_ERRORS:
                raise
            except PowerError as error:
                if getattr(error, "code", None):
                    raise
                log.error(f"清体力失败：{error}")
                ok = False
            report_step(step_name, "failed" if ok is False else "succeeded", summary)
            return ok

        if task == "MAIN":
            succeeded = _run_webcloud_main(cfg, on_summary=keep_summary, on_step=report_step)
        elif task == "ROUTINE":
            succeeded = _run_webcloud_routine(cfg, on_summary=keep_summary, on_step=report_step)
        elif task == "DAILY":
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["DAILY"],
                lambda: _call_with_optional_summary(Daily.run, on_summary=keep_summary),
            )
        elif task == "POWER":
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["POWER"],
                lambda: _call_with_optional_summary(
                    Power.run, skip_weekly_cleanup=True, on_summary=keep_summary,
                ),
            )
        elif task == "REDEEM":
            from tasks.daily.redemption import Redemption
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["REDEEM"],
                lambda: _call_with_optional_summary(Redemption.start, on_summary=keep_summary),
            )
        elif task == "CURRENCY_WARS":
            from tasks.weekly.currency_wars import CurrencyWars
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["CURRENCY_WARS"],
                lambda: CurrencyWars().start(),
            )
        elif task == "CURRENCY_WARS_LOOP":
            from tasks.weekly.currency_wars import CurrencyWars
            war = CurrencyWars()
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["CURRENCY_WARS_LOOP"],
                lambda: _run_webcloud_loop("货币战争", lambda: war.start(loop=True), bridge, log),
            )
        elif task == "DIVERGENT":
            from tasks.weekly.divergent_universe import DivergentUniverse
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["DIVERGENT"],
                lambda: DivergentUniverse().start(),
            )
        elif task == "DIVERGENT_LOOP":
            from tasks.weekly.divergent_universe import DivergentUniverse
            universe = DivergentUniverse()
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["DIVERGENT_LOOP"],
                lambda: _run_webcloud_loop("差分宇宙", universe.start, bridge, log),
            )
        elif task in ("FORGOTTEN_HALL", "PURE_FICTION", "APOCALYPTIC"):
            import tasks.challenge as pc_challenge
            mode_map = {
                "FORGOTTEN_HALL": "memoryofchaos",
                "PURE_FICTION": "purefiction",
                "APOCALYPTIC": "apocalyptic",
            }
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS[task],
                lambda: pc_challenge.start(mode_map[task]),
            )
        elif task == "UNKNOWABLE":
            from tasks.weekly.unknowable import UnknowableDomain
            succeeded = run_single_step(
                WEBCLOUD_SINGLE_STEPS["UNKNOWABLE"],
                lambda: UnknowableDomain().start(),
            )
        else:
            log.error(f"网页云游戏暂不支持任务：{task}")
            return "unsupported_task"

        if bridge.isCancelled():
            return "stopped"
        if succeeded is False:
            # 单任务失败（如清体力未完成）：桌面端由 game.stop 发送 ERROR 通知，安卓端在这里补上。
            failure = (getattr(handler, "first_failure", None)
                       or getattr(handler, "last_error", None))
            if not failure:
                # 仅记 WARNING 的任务返回 False 时（如兑换码部分成功、部分无回执），
                # 不能把成功摘要直接当失败原因，需区分「未完成」与「已完成部分」。
                failure = f"任务未完成（已完成：{summary}）" if summary else "任务未完成"
            result_message = _error_notification_message(failure)
            return "task_failed"
        from module.notification.notification import NotificationLevel
        if summary:
            bridge.reportSummary(summary)
        # 成功但任务没有提供摘要时（如单跑不可知域分形档案），仍补发一条完成通知；
        # ALL 级别在「仅推送错误」模式下由 notif 过滤，本轮已投递过则会去重。
        result_message = summary or "任务已完成"
        result_level = NotificationLevel.ALL
        return "success"
    except RunStopRequested:
        log.info("任务已停止")
        return "stopped"
    except Exception as error:
        if bridge.isCancelled():
            return "stopped"
        code = getattr(error, "code", None)
        if code is None:
            bad_zip = _find_exception_in_chain(error, zipfile.BadZipFile)
            if bad_zip is not None:
                _log_apk_zip_diagnostics(log, bad_zip)
                code = "apk_corrupted"
            else:
                code = "runtime_error"
        try:
            if code in ("webview_not_logged_in", "manual_action_required"):
                log.error(f"{code}：{error}")
            log.error(traceback.format_exc())
        except RunStopRequested:
            log.info("任务已停止")
            return "stopped"
        if bridge.isCancelled():
            return "stopped"
        # 异常终止：补发 ERROR 通知，沿用桌面端的文案与失败码。
        result_message = _error_notification_message(error)
        return code
    finally:
        handler.capture_error_screen = None
        handler.get_passport_rect = None
        final_passport_rect = _read_controller_passport_rect(controller)
        if configured:
            if had_set_value_override:
                cfg.set_value = set_value
            else:
                del cfg.set_value
            report_progress()
        bridge.cleaning()
        try:
            exit_confirmed = False
            if controller is not None:
                finish_run = getattr(controller, "finish_run", None)
                if callable(finish_run):
                    exit_confirmed = finish_run(graceful=not bridge.isCancelled()) is not False
                else:
                    stop_game = getattr(controller, "stop_game", None)
                    if callable(stop_game):
                        exit_confirmed = stop_game() is not False
            if exit_confirmed and callable(getattr(bridge, "webExitConfirmed", None)):
                bridge.webExitConfirmed()
        except Exception as error:
            log.warning(f"网页云游戏收尾异常：{error}")
        finally:
            try:
                if restore_capture is not None:
                    restore_capture()
                saved_frames = []
                if frames_dir:
                    saved_frames = _save_error_frames(
                        handler,
                        frames_dir,
                        ocr if ocr_ready else None,
                        True,
                        log,
                        pc=True,
                        passport_rect=final_passport_rect,
                    )
                if not _is_user_stopped(bridge):
                    _notify_task_result(log, result_message, saved_frames, frames_dir, level=result_level)
                _log_webcloud_vision_stats(log, ocr if ocr_ready else None, auto, controller, run_started_at)
                if auto is not None and hasattr(auto, "clear_yolo_sessions"):
                    auto.clear_yolo_sessions()
                if ocr is not None:
                    ocr.exit_ocr()
            finally:
                try:
                    handler.flush_diagnostics()
                finally:
                    for logger in loggers:
                        logger.removeHandler(handler)
                    log.logger.setLevel(original_level)
                    for output, level in existing_levels:
                        output.setLevel(level)


def run(workdir, token, sdk, version, model, is_emulator, task, settings, panel_off, mute_game, language, bridge,
        frames_dir=None, run_mode=RUN_MODE_ADB, web_host=None):
    """frames_dir 不为空时，收尾时把遮挡过 UID 的出错画面存到这里。"""
    os.chdir(workdir)
    if workdir not in sys.path:
        sys.path.insert(0, workdir)
    os.environ["MARCH7TH_NON_INTERACTIVE"] = "1"

    if run_mode == RUN_MODE_WEBVIEW_CLOUD:
        return _run_webcloud(task, settings, language, bridge, frames_dir=frames_dir, web_host=web_host)
    if run_mode != RUN_MODE_ADB:
        from module.logger import log

        log.error(f"不支持的运行方式：{run_mode}")
        return "unsupported_run_mode"

    from module.config import cfg
    from module.localization import load_language
    from module.logger import log
    from utils.pause import RunStopRequested

    loggers = (log.logger, log.logger_title)
    original_level = log.logger.level
    effective_level = log.logger.getEffectiveLevel()
    handler = _TaskLog(bridge, visible_level=effective_level)
    existing_levels = [(output, output.level) for output in log.logger.handlers]
    for output, level in existing_levels:
        output.setLevel(max(level, effective_level))
    log.logger.setLevel(min(effective_level, logging.DEBUG))
    for logger in loggers:
        logger.addHandler(handler)
    controller = session = ocr = restore_capture = None
    configured = ocr_ready = game_ready = keep_awake_enabled = False
    # 认不出客户端时按云·星穹铁道多遮一块。
    cloud = True
    # 本轮收尾补发给消息推送渠道的文案与级别；取消时留空，只冲刷已收集的通知。
    result_message = None
    result_level = None
    _begin_notification_round(frames_dir, pc=False, cloud=True)

    def report_progress():
        try:
            bridge.reportProgress(json.dumps({key: cfg.get_value(key) for key in PROGRESS_KEYS}, ensure_ascii=False))
        except Exception as error:
            log.warning(f"未能把任务进度交回 App：{error}")

    try:
        if bridge.isCancelled():
            raise RunStopRequested()
        module_name, entry = TASK_TARGETS[task]
        values = build_settings(settings, run_mode=RUN_MODE_ADB)
        cfg.set_values(values)
        _init_notifiers(log)
        cloud = values.get("adb_game_client") == "cloud"
        _NOTIFICATION_STATE["cloud"] = cloud
        # 同进程内从网页云游戏切回 ADB 时，需要同步回触屏 720p 的输入和界面图。
        auto_module = sys.modules.get("module.automation")
        if auto_module is not None and getattr(auto_module.auto, "connection", None) == ("cloud", "pc_1080"):
            auto_module.auto.reload_connection()
            screen_module = sys.modules.get("module.screen")
            if screen_module is not None:
                screen_module.screen.reload_profile()

        # 每批结算先写入配置，再交回 App，缩短任务进程被杀时的进度丢失窗口。
        set_value = cfg.set_value
        had_set_value_override = "set_value" in vars(cfg)

        def set_value_and_report(key, value):
            result = set_value(key, value)
            if key in PROGRESS_KEYS:
                report_progress()
            return result

        cfg.set_value = set_value_and_report
        configured = True
        load_language(language)

        from module.game import get_game_controller
        from module.game.adb_ready import ProcessFreezeTracker, wait_for_game
        from module.game.adb_transport import (
            AdbDevice, AdbEnvironment, AdbError, ServiceClient, check_service_hello, get_adb_game_client)
        from module.ocr import ocr
        target = reduce(getattr, entry.split("."), importlib.import_module(module_name))
        # App 进程会连续执行多轮，培养目标读到的副本缓存在类上。每轮和电脑版一样重新读取。
        build_target = sys.modules.get("tasks.daily.buildtarget")
        if build_target is not None:
            build_target.BuildTarget.reset()
        # 等 Python 模块可用再请 Kotlin 启动设备端服务，避免冷导入耗尽握手期限。
        _init_android_ocr(ocr, bridge, log, workdir=workdir)
        ocr_ready = True

        port = bridge.openDevice()
        if bridge.isCancelled():
            raise RunStopRequested()
        session = _AppSession(ServiceClient(port, token), bridge)
        check_service_hello(session.client.hello)
        preview_port = session.client.hello.get("preview_port")
        if type(preview_port) is int and 0 < preview_port <= 65535:
            bridge.previewReady(preview_port)
        environment = AdbEnvironment(None, AdbDevice("android", "device", model), sdk, version,
                                     "physical", (0, 0), True, is_emulator)
        controller = get_game_controller("adb")
        restore_capture = _remember_screens(handler, controller)
        if frames_dir:
            handler.capture_error_screen = controller.capture_error_frame
        controller.attach_virtual_session(environment, session, on_event=session.record_event)
        display_id = controller.prepare_display()
        bridge.displayReady(display_id)
        log.info(f"已创建 1280×720 虚拟屏，display {display_id}")
        if "keep_awake" in session.client.hello.get("features", ()):
            try:
                keep_awake_result, _ = session.request("keep_awake", on=True)
                keep_awake_enabled = True
                if isinstance(keep_awake_result, dict) and keep_awake_result.get("keep_awake"):
                    log.debug(f"已开启设备端防息屏保活：{keep_awake_result['keep_awake']}")
            except AdbError as error:
                if error.code in {"disconnected", "invalid_response"}:
                    raise
                log.warning(f"未能保持系统唤醒：{error}")
        else:
            log.warning("设备端服务不支持保持系统唤醒")
        if not keep_awake_enabled:
            bridge.gameEvent("keep_awake_unavailable", -1)
        # 关闭时也发一次，让设备端修复旧版本留下的静音记录。静音失败不影响任务，但传输已断连时立即中止。
        try:
            result = session.set_game_mute(get_adb_game_client(cfg).package, mute_game)
            if mute_game:
                log.info("已静音游戏，任务结束后恢复")
            elif result["original_mode"] == "ignore":
                log.warning("系统设置里游戏的声音已被关闭，小助手不会改动它")
        except AdbError as error:
            if error.code in {"disconnected", "invalid_response"}:
                raise
            log.warning(f"未能设置游戏静音：{error}")
            if mute_game:
                bridge.gameEvent("mute_unavailable", -1)
        started = time.monotonic()
        startup_budget = min(cfg.start_game_timeout * 60, 600)
        startup_deadline = started + startup_budget
        freeze_tracker = ProcessFreezeTracker(
            stage="launch",
            was_in_background=lambda: bridge.wasInBackgroundRecently(),
        )
        freeze_tracker.start()
        try:
            controller.start_game_process(recover_startup=True)
            freeze_tracker.set_stage("wait_for_game")
            wait_for_game(
                controller,
                startup_deadline - time.monotonic(),
                recover_without_frame=controller.recover_game_start,
                freeze_tracker=freeze_tracker,
                total_budget=startup_budget,
                on_login_retry=lambda: bridge.gameEvent("login_network_retrying", -1),
            )
            controller.finish_game_startup()
        finally:
            freeze_tracker.stop()
        if bridge.isCancelled():
            raise RunStopRequested()
        elapsed = time.monotonic() - started
        log.info(f"游戏画面就绪，用时 {elapsed:.1f} 秒")
        bridge.gameReady(round(elapsed * 1000))
        game_ready = True
        if panel_off:
            try:
                result, _ = session.request("screen_power", on=False)
            except AdbError as error:
                if error.code not in {"unsupported", "cleanup_unavailable"}:
                    raise
                bridge.panelChanged(False)
                log.warning(f"这台设备暂不支持关闭屏幕，将保持亮屏继续任务：{error}")
            else:
                bridge.panelChanged(result["panel_off"])
                if result["panel_off"]:
                    log.info("已关闭实体面板，保持系统唤醒")
                else:
                    log.warning("设备未关闭屏幕，将保持亮屏继续任务")

        summary = None

        def keep_summary(text):
            nonlocal summary
            summary = text

        def report_step(name, state, step_summary=None):
            if state == "started":
                handler.begin_step(name)
                detail = None
            elif state == "succeeded":
                detail = step_summary
            else:
                detail = handler.last_error
                # 失败步骤只记 WARNING 时 last_error 为空，仍从该步骤保存原因；
                # 不用 step_summary（单任务传入的是成功摘要），避免把「兑换成功 1 个」当成失败原因。
                if handler.first_failure is None:
                    handler.first_failure = detail or f"{name}未完成"
            bridge.reportStep(name, state, detail)

        # 与 Windows 的触屏入口相同：返回值不是 False 就算成功。
        if task == "ROUTINE":
            succeeded = target(on_summary=keep_summary, on_step=report_step)
        else:
            # Windows 的单任务入口不经过 run_steps，这里只在前后各报一次。
            step = SINGLE_STEPS[task]
            report_step(step, "started")
            succeeded = target(on_summary=keep_summary)
            if succeeded is False and not bridge.isCancelled():
                from module.automation import auto
                from module.game.adb_cloud import raise_if_cloud_floating_ball
                raise_if_cloud_floating_ball(cfg, auto, logger=log, take_screenshot=True)
            report_step(step, "failed" if succeeded is False else "succeeded", summary)
        if bridge.isCancelled():
            return "stopped"
        if succeeded is False:
            # 单任务失败（如清体力未完成）：桌面端由 game.stop 发送 ERROR 通知，安卓端在这里补上。
            failure = (getattr(handler, "first_failure", None)
                       or getattr(handler, "last_error", None))
            if not failure:
                # 仅记 WARNING 的任务返回 False 时（如兑换码部分成功、部分无回执），
                # 不能把成功摘要直接当失败原因，需区分「未完成」与「已完成部分」。
                failure = f"任务未完成（已完成：{summary}）" if summary else "任务未完成"
            result_message = _error_notification_message(failure)
            return "task_failed"
        from module.notification.notification import NotificationLevel
        if summary:
            bridge.reportSummary(summary)
        # 成功但任务没有提供摘要时（如单跑不可知域分形档案），仍补发一条完成通知；
        # ALL 级别在「仅推送错误」模式下由 notif 过滤，本轮已投递过则会去重。
        result_message = summary or "任务已完成"
        result_level = NotificationLevel.ALL
        return "success"
    except RunStopRequested:
        log.info("任务已停止")
        return "stopped"
    except Exception as error:
        if bridge.isCancelled():
            return "stopped"
        if game_ready and ocr_ready and cloud and not getattr(error, "code", None):
            try:
                from module.automation import auto
                from module.game.adb_cloud import CLOUD_FLOATING_BALL_ERROR_CODE, raise_if_cloud_floating_ball
                raise_if_cloud_floating_ball(cfg, auto, logger=log, take_screenshot=True)
            except RunStopRequested:
                log.info("任务已停止")
                return "stopped"
            except Exception as floating_error:
                if getattr(floating_error, "code", None) == CLOUD_FLOATING_BALL_ERROR_CODE:
                    error = floating_error
        if getattr(error, "code", None) == "device_asleep" and session is not None and not session.client.closed:
            try:
                power_status, _ = session.client.request("status", timeout=2)
                log.debug(f"息屏中止时设备电源快照：{power_status.get('power')}")
            except Exception as status_error:
                log.debug(f"息屏中止时读取设备电源快照失败：{status_error}")
        if (getattr(error, "code", None) in {
                "frame_timeout", "virtual_display_black", "game_start_timeout",
                "display_scale_abnormal", "game_stuck_off_display"}
                and controller is not None and session is not None and not session.client.closed
                and not bridge.isCancelled()):
            collector = getattr(controller, "log_frame_timeout_evidence", None)
            if callable(collector):
                try:
                    collector(timeout=5.0)
                except RunStopRequested:
                    log.info("任务已停止")
                    return "stopped"
                except Exception as evidence_error:
                    log.debug(f"启动或停帧中止时补采系统诊断失败：{evidence_error}")
        code = getattr(error, "code", None)
        if code is None:
            bad_zip = _find_exception_in_chain(error, zipfile.BadZipFile)
            if bad_zip is not None:
                _log_apk_zip_diagnostics(log, bad_zip)
                code = "apk_corrupted"
            else:
                code = "runtime_error"
        try:
            if code == "disconnected":
                if session is not None:
                    session.report_disconnection(error)
                else:
                    _report_device_disconnect(bridge, error)
                log.error(str(error))
            log.error(traceback.format_exc())
        except RunStopRequested:
            log.info("任务已停止")
            return "stopped"
        if bridge.isCancelled():
            return "stopped"
        if code == "manual_action_required":
            # 看门狗只知道窗口超时。识别到具体原因时另行通知界面，保留原错误码和诊断日志。
            action = getattr(error, "manual_action", None)
            if action in ("login", "exit_dialog"):
                bridge.gameEvent("manual_" + action, -1)
        # 异常终止（含设备/运行时错误）：补发 ERROR 通知，沿用桌面端的文案与失败码。
        result_message = _error_notification_message(error)
        return code
    finally:
        handler.capture_error_screen = None
        if configured:
            if had_set_value_override:
                cfg.set_value = set_value
            else:
                del cfg.set_value
            report_progress()
        bridge.cleaning()
        try:
            if session is not None:
                session.cleaning = True
                # 收尾只尽力而为，设备端没回应就按原时限放弃。
                session.client.late_reply_grace = 0.0
                if keep_awake_enabled and not session.client.closed:
                    try:
                        session.client.request("keep_awake", on=False, timeout=2)
                    except Exception:
                        pass
            if controller is not None:
                # 云·星穹铁道每轮结束都关闭 App；按了停止时不再走正常退出，直接强行停止。
                controller.finish_run(graceful=not bridge.isCancelled())
            if session is not None and not session.client.closed:
                session.close()
        except Exception as error:
            log.warning(f"设备端连接结束：{error}")
        finally:
            try:
                if restore_capture is not None:
                    restore_capture()
                saved_frames = []
                if frames_dir:
                    saved_frames = _save_error_frames(handler, frames_dir, ocr if ocr_ready else None, cloud, log)
                if not _is_user_stopped(bridge):
                    _notify_task_result(log, result_message, saved_frames, frames_dir, level=result_level)
                if ocr is not None:
                    ocr.exit_ocr()
            finally:
                try:
                    handler.flush_diagnostics()
                finally:
                    for logger in loggers:
                        logger.removeHandler(handler)
                    log.logger.setLevel(original_level)
                    for output, level in existing_levels:
                        output.setLevel(level)

def notify_host_failure(workdir, code):
    """宿主按最终状态判定的真实故障（如 WebView 渲染进程退出、暂停超时、清理未完成）。

    Python 侧此时可能因为收到停止信号而静默，这里由宿主补发一次 ERROR 通知；
    按故障码独立去重，不被任务内已发的 ERROR 抑制，渠道未启用时由 notif 过滤。
    """
    _prepare_workspace(workdir)
    from module.logger import log

    host_code = str(code or "任务未完成")
    message = _error_notification_message(host_code)
    _notify_task_result(log, message, [], None, host_code=host_code)


def cfg_get(key, default=None):
    """从共享配置读值；配置模块尚未就绪时返回默认值。"""
    try:
        from module.config import cfg
        return cfg.get_value(key, default)
    except Exception:
        return default


# ── 消息推送（QQ 官方机器人）──────────────────────────────────────────────
# 设置页随任务配置一起把推送开关和机器人参数传下来；每轮写入配置后刷新通知器。
# 发送测试消息与自动绑定收件标识由设置页通过下面的两个入口直接调用。
_NOTIFIER_DETAIL_LIMIT = 200
QQBOT_DRAFT_KEYS = (
    "notify_qqbot_appid",
    "notify_qqbot_client_secret",
    "notify_qqbot_openid",
    "notify_qqbot_group_openid",
)


def _init_notifiers(log):
    """按当前配置刷新推送渠道；初始化失败只记警告，不影响任务本身。"""
    try:
        from module.notification.manager import init_notifiers
        init_notifiers()
    except Exception as error:
        log.warning(f"消息推送初始化失败：{error}")


def _prepare_workspace(workdir):
    """直接调用推送接口前把工作目录与导入路径切到解压目录，和 run 的入口保持一致。"""
    os.chdir(workdir)
    if workdir not in sys.path:
        sys.path.insert(0, workdir)
    os.environ["MARCH7TH_NON_INTERACTIVE"] = "1"


def _qqbot_draft(payload):
    """解析设置页传来的 QQ 官方机器人参数，四项与配置键同名，返回清理后的完整字典。"""
    values = json.loads(payload or "{}")
    if not isinstance(values, dict):
        raise ValueError("QQ 官方机器人设置应为 JSON 对象")
    draft = {}
    for key in QQBOT_DRAFT_KEYS:
        value = values.get(key, "")
        if value is None:
            value = ""
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValueError(f"{key} 应为字符串")
        draft[key] = str(value).strip()
    return draft


def _qqbot_reply(ok, code="", detail="", **extra):
    """给 App 的 JSON 结果：固定的 ok / code，失败时附一句说明（不包含凭证）。"""
    if len(detail) > _NOTIFIER_DETAIL_LIMIT:
        detail = detail[:_NOTIFIER_DETAIL_LIMIT] + "…"
    return json.dumps({"ok": bool(ok), "code": str(code), "detail": str(detail), **extra}, ensure_ascii=False)


def test_qqbot_notification(workdir, payload):
    """按设置页当前填写的 QQ 官方机器人参数发送一条测试消息。

    参数校验与发送沿用桌面端的 module.notification.channels.send_test，
    返回 JSON：{"ok": bool, "code": str, "detail": str}。
    """
    _prepare_workspace(workdir)
    try:
        draft = _qqbot_draft(payload)
    except Exception as error:
        return _qqbot_reply(False, "config", str(error))
    try:
        from module.config import cfg
        from module.notification import channels
        delivery = channels.send_test(cfg, "qqbot", draft)
    except Exception as error:
        return _qqbot_reply(False, "failed", str(error))
    return _qqbot_reply(delivery.success, delivery.code)


def bind_qqbot_openid(workdir, payload, on_ready=None):
    """临时监听机器人网关事件，捕获单聊 openid 或群聊 group_openid。

    payload 含四项机器人参数（与配置键同名）、mode（user 或 group）、
    可选的 verify_code（消息内容需包含的验证码）和 timeout（监听秒数，默认 60）。
    on_ready 为网关就绪（收到 READY）时回调一次的 Java Runnable，供 App 提示用户发送验证码。
    返回 JSON：成功时带 target（配置键名）与 value，失败时带 code 与说明。
    """
    _prepare_workspace(workdir)
    try:
        values = json.loads(payload or "{}")
        if not isinstance(values, dict):
            raise ValueError("绑定参数应为 JSON 对象")
        draft = _qqbot_draft(json.dumps({key: values.get(key, "") for key in QQBOT_DRAFT_KEYS}, ensure_ascii=False))
    except Exception as error:
        return _qqbot_reply(False, "config", str(error))
    mode = str(values.get("mode") or "")
    if mode not in ("user", "group"):
        return _qqbot_reply(False, "config", "绑定方式应为 user（单聊）或 group（群聊）")
    if not draft["notify_qqbot_appid"] or not draft["notify_qqbot_client_secret"]:
        return _qqbot_reply(False, "config", "请先填写机器人 AppID 和 AppSecret")
    verify_code = str(values.get("verify_code") or "").strip()
    try:
        timeout = min(max(float(values.get("timeout", 60)), 1.0), 120.0)
    except (TypeError, ValueError):
        timeout = 60.0
    try:
        from module.notification.qqbot import QqBotOpenIdBinder
        binder = QqBotOpenIdBinder(
            {"appid": draft["notify_qqbot_appid"], "client_secret": draft["notify_qqbot_client_secret"]},
            logging.getLogger("m7a.qqbot.bind"),
        )
        captured = binder.capture(mode, verify_code=verify_code or None, timeout=timeout, on_ready=on_ready)
    except TimeoutError as error:
        return _qqbot_reply(False, "timeout", str(error))
    except ValueError as error:
        return _qqbot_reply(False, "config", str(error))
    except Exception as error:
        return _qqbot_reply(False, "failed", str(error))
    target = "notify_qqbot_openid" if mode == "user" else "notify_qqbot_group_openid"
    return _qqbot_reply(True, target=target, value=captured)
