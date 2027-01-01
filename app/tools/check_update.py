from __future__ import annotations

from concurrent.futures import CancelledError
from enum import Enum

from PySide6.QtCore import QCoreApplication, QThread, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from qfluentwidgets import InfoBarPosition, TextWrap

from module.config import cfg
from module.localization import tr
from module.update.version_check import (
    MIRRORCHYAN_ERROR_RESOURCE_NOT_FOUND,
    OFFICIAL_DOWNLOAD_URL,
    VersionCheckError,
    check_for_update,
    is_macos_bundle_update_supported,
    recover_github_info_from_manifest,
    supports_in_app_update,
)
from module.update.changelog import (ChangelogCancelled, clean_release_body,
                                     collect_update_notes, fetch_changelog,
                                     render_update_markdown)
from module.logger import log
from utils.version import Version

from ..card.messagebox_custom import MessageBoxUpdate
from ..common.notice import NoticeEvent
from ..components.update_notice import show_update_notice
from .network_check import NetworkCheckThread


class UpdateStatus(Enum):
    SUCCESS = 1
    UPDATE_AVAILABLE = 2
    FAILURE = 0


_parse_release_body = clean_release_body


class UpdateNotesThread(QThread):
    """补充历史记录；生命周期由主窗口管理，不随弹窗销毁。"""

    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, current, target, latest_note, api_base, prerelease, timeout, parent=None):
        super().__init__(parent)
        self.current = current
        self.target = target
        self.latest_note = latest_note
        self.api_base = api_base
        self.prerelease = prerelease
        self.timeout = timeout

    def run(self):
        try:
            if Version(self.current, strict=True) >= Version(self.target, strict=True):
                raise ValueError("更新记录区间无效")
            document = fetch_changelog(
                self.target, preferred_base=self.api_base, timeout=self.timeout,
                cancelled=self.isInterruptionRequested,
            )
            result = collect_update_notes(document, self.current, self.target,
                                          self.latest_note, self.prerelease)
            if not self.isInterruptionRequested():
                self.loaded.emit(result)
        except ChangelogCancelled:
            pass
        except Exception as error:
            log.warning(f"历史更新记录加载失败：{error.__cause__ or error}")
            if not self.isInterruptionRequested():
                self.failed.emit(tr("历史更新记录暂时无法加载，仍可正常更新"))

    @Slot()
    def cancelAndWait(self):
        self.requestInterruption()
        self.wait()


class UpdateThread(NetworkCheckThread):
    """后台检查更新线程。"""

    updateSignal = Signal(UpdateStatus)

    def __init__(self, timeout: int, flag: bool, parent=None):
        super().__init__(parent)
        self.timeout = timeout
        self.flag = flag
        self.error_msg = ""
        self.title = ""
        self.content = ""
        self.version = ""
        self.github_assert_url = ""
        self.github_assert_name = ""
        self.github_assert_sha256 = ""
        self.mirrorchyan_assert_url = ""
        self.mirrorchyan_assert_name = ""
        self.mirrorchyan_assert_sha256 = ""
        self.html_url = ""
        self.current_version = ""
        self.latest_note = ""
        self.api_base = ""
        self.prerelease = False
        self.mirror_version_mismatch = False
        self.mirror_unavailable_reason = ""
        self.has_compatible_macos_dmg: bool | None = None

    def check(self):
        try:
            in_app_update = supports_in_app_update()
            macos_bundle = is_macos_bundle_update_supported()
            source = cfg.update_source
            cdk = (cfg.mirrorchyan_cdk or "").strip()
            prerelease = cfg.update_prerelease_enable
            self.current_version = cfg.version
            self.prerelease = prerelease
            github_full = bool(cfg.update_full_enable)

            # 更新源选择 Mirror酱 且 CDK 非空时，直接通过 Mirror酱 检查更新（不再先请求 GitHub API）。
            if in_app_update and source == "MirrorChyan" and cdk:
                mirror_unavailable = False
                try:
                    mirror_info = check_for_update(
                        "MirrorChyan",
                        cdk,
                        prerelease,
                        full=True,
                        mirrorchyan_fallback=False,
                        http=self.http,
                    )
                except VersionCheckError as mirror_error:
                    if mirror_error.error_code == MIRRORCHYAN_ERROR_RESOURCE_NOT_FOUND:
                        log.warning(f"Mirror酱 暂未提供当前平台或通道安装包，改用开源渠道检查更新: {mirror_error}")
                        self.mirror_unavailable_reason = tr("该渠道暂未提供当前平台安装包，请稍后重试")
                        mirror_info = None
                        mirror_unavailable = True
                    else:
                        raise

                if not mirror_unavailable:
                    if mirror_info is None:
                        self.updateSignal.emit(UpdateStatus.SUCCESS)
                        return

                    self.version = mirror_info.version
                    self.html_url = mirror_info.html_url
                    self.latest_note = mirror_info.release_note or ""
                    self.api_base = mirror_info.api_base
                    raw_has_dmg = getattr(mirror_info, "has_compatible_macos_dmg", None)
                    self.has_compatible_macos_dmg = None if raw_has_dmg is None else bool(raw_has_dmg)
                    self.mirrorchyan_assert_url = mirror_info.url
                    self.mirrorchyan_assert_name = mirror_info.file_name
                    self.mirrorchyan_assert_sha256 = mirror_info.sha256

                    # 直接从 Mirror酱 返回的更新日志隐藏清单本地恢复 GitHub 下载信息，无需额外请求 GitHub API。
                    try:
                        github_from_manifest = recover_github_info_from_manifest(
                            self.version,
                            self.latest_note,
                            full=github_full,
                            require_asset=True,
                            allow_missing_asset=macos_bundle,
                        )
                    except VersionCheckError:
                        github_from_manifest = None

                    if github_from_manifest is not None and github_from_manifest.url:
                        self.github_assert_url = github_from_manifest.url
                        self.github_assert_name = github_from_manifest.file_name
                        self.github_assert_sha256 = github_from_manifest.sha256
                        if (
                            macos_bundle
                            and self.github_assert_sha256
                            and self.mirrorchyan_assert_sha256
                            and self.mirrorchyan_assert_sha256 != self.github_assert_sha256
                        ):
                            self.mirrorchyan_assert_url = ""
                            self.mirrorchyan_assert_name = ""
                            self.mirrorchyan_assert_sha256 = ""
                            self.mirror_version_mismatch = True

                    self._emit_update_available()
                    return

            # 其他情况优先访问 GitHub API，失败后再自动回退到 Mirror酱 无 CDK 更新日志清单。
            if in_app_update:
                github_kwargs = {"prerelease": prerelease, "full": github_full, "http": self.http}
                if macos_bundle:
                    github_kwargs["allow_missing_asset"] = True
                github_info = check_for_update("GitHub", **github_kwargs)
            else:
                github_info = check_for_update(
                    "GitHub",
                    prerelease=prerelease,
                    full=False,
                    http=self.http,
                    require_asset=False,
                )

            if github_info is None:
                self.updateSignal.emit(UpdateStatus.SUCCESS)
                return

            macos_missing_dmg = (
                macos_bundle
                and getattr(github_info, "has_compatible_macos_dmg", None) is False
            )

            if in_app_update and not macos_missing_dmg:
                self.github_assert_url = github_info.url
                self.github_assert_name = github_info.file_name
                self.github_assert_sha256 = github_info.sha256
            else:
                self.github_assert_url = ""
                self.github_assert_name = ""
                self.github_assert_sha256 = ""
                self.mirrorchyan_assert_url = ""
                self.mirrorchyan_assert_name = ""
                self.mirrorchyan_assert_sha256 = ""
                self.mirror_version_mismatch = False
                self.mirror_unavailable_reason = ""
            self.html_url = github_info.html_url
            self.version = github_info.version
            self.latest_note = github_info.release_note or ""
            self.api_base = github_info.api_base
            raw_has_dmg = getattr(github_info, "has_compatible_macos_dmg", None)
            self.has_compatible_macos_dmg = None if raw_has_dmg is None else bool(raw_has_dmg)

            self._emit_update_available()

        except CancelledError:
            raise
        except Exception as e:
            self.error_msg = e.reason if isinstance(e, VersionCheckError) else str(e)
            self.updateSignal.emit(UpdateStatus.FAILURE)

    def _emit_update_available(self):
        clean_note = _parse_release_body(self.latest_note)
        self.title = tr("发现新版本")
        self.content = render_update_markdown(clean_note)
        self.updateSignal.emit(UpdateStatus.UPDATE_AVAILABLE)


def checkUpdate(self, timeout: int = 5, flag: bool = False, silent: bool = False):
    """检查更新，并根据更新状态显示不同的信息或执行更新操作。"""
    from utils.desktop_twin import in_desktop_twin

    if getattr(self, "_quitting", False) or (in_desktop_twin() and (flag or silent)):
        return

    suppress_feedback = silent or (flag and not cfg.check_update)

    def open_update_window(
        assert_url: str,
        assert_name: str,
        assert_sha256: str,
        message_box,
        *,
        fallback_url: str = "",
        expected_version: str | None = None,
    ):
        if not supports_in_app_update() or not assert_url or not assert_name:
            target_url = fallback_url or OFFICIAL_DOWNLOAD_URL
            log.warning(f"当前平台或版本不支持应用内自动更新，已改为打开链接: {target_url}")
            if message_box is not None:
                message_box.reject()
            QDesktopServices.openUrl(QUrl(target_url))
            return

        from module.update.update_window import show_update_window

        message_box.reject()
        main_window = self.window() if hasattr(self, "window") else self
        show_update_window(
            main_window,
            assert_url,
            assert_name,
            assert_sha256,
            expected_version=expected_version,
        )

    def handle_update(status: UpdateStatus):
        if thread.cancelled or self.update_thread is not thread:
            return
        update_thread = thread
        main_window = self.window() if hasattr(self, "window") else self
        if main_window is None:
            main_window = self

        if status == UpdateStatus.UPDATE_AVAILABLE:
            if hasattr(main_window, "setDetectedUpdateVersion"):
                try:
                    main_window.setDetectedUpdateVersion(update_thread.version)
                except Exception:
                    pass

            if suppress_feedback:
                return

            can_in_app_update = supports_in_app_update() and bool(
                update_thread.github_assert_url or update_thread.mirrorchyan_assert_url
            )
            message_box = MessageBoxUpdate(
                update_thread.title,
                update_thread.content,
                self.window(),
                release_url=update_thread.html_url,
                has_macos_dmg=update_thread.has_compatible_macos_dmg,
                can_in_app_update=can_in_app_update,
            )
            message_box.prepareHistory(update_thread.current_version, update_thread.version,
                                       update_thread.latest_note)
            if can_in_app_update:
                if update_thread.mirror_version_mismatch:
                    message_box.showMirrorMismatch()
                elif update_thread.mirror_unavailable_reason:
                    message_box.showMirrorUnavailable(update_thread.mirror_unavailable_reason)

            notes_thread = UpdateNotesThread(
                update_thread.current_version, update_thread.version, update_thread.latest_note,
                update_thread.api_base, update_thread.prerelease, timeout, main_window,
            )
            # 强引用保留到线程结束，关闭弹窗只取消请求，不提前销毁运行中的 QThread。
            if not hasattr(main_window, "_update_notes_threads"):
                main_window._update_notes_threads = set()
            main_window._update_notes_threads.add(notes_thread)
            notes_thread.loaded.connect(message_box.setHistory)
            notes_thread.failed.connect(message_box.setHistoryError)
            message_box.historyCancelled.connect(notes_thread.requestInterruption)
            notes_thread.finished.connect(lambda: main_window._update_notes_threads.discard(notes_thread))
            notes_thread.finished.connect(notes_thread.deleteLater)
            application = QCoreApplication.instance()
            if application is not None:
                application.aboutToQuit.connect(notes_thread.cancelAndWait)
            main_window.destroyed.connect(notes_thread.cancelAndWait)
            notes_thread.start()

            def handle_github_click():
                open_update_window(
                    update_thread.github_assert_url,
                    update_thread.github_assert_name,
                    update_thread.github_assert_sha256,
                    message_box,
                    fallback_url=update_thread.html_url,
                    expected_version=update_thread.version,
                )

            def handle_mirrorchyan_click():
                if not update_thread.mirrorchyan_assert_url:
                    show_update_notice(
                        NoticeEvent.DEGRADED.level,
                        tr('请在“设置 → 更新 → 更新源”中选择 Mirror酱 并填写有效 CDK'),
                        title=tr("尚未配置 Mirror酱 更新源 (╥╯﹏╰╥)"),
                        position=InfoBarPosition.TOP,
                        duration=5000,
                        parent=self,
                    )
                    return
                open_update_window(
                    update_thread.mirrorchyan_assert_url,
                    update_thread.mirrorchyan_assert_name,
                    update_thread.mirrorchyan_assert_sha256,
                    message_box,
                    fallback_url=update_thread.html_url,
                    expected_version=update_thread.version,
                )

            if can_in_app_update:
                if hasattr(message_box, "githubUpdateCard") and message_box.githubUpdateCard:
                    message_box.githubUpdateCard.clicked.connect(handle_github_click)
                if hasattr(message_box, "mirrorchyanUpdateCard") and message_box.mirrorchyanUpdateCard:
                    message_box.mirrorchyanUpdateCard.clicked.connect(handle_mirrorchyan_click)

            if message_box.exec():
                target_url = update_thread.html_url or ("" if can_in_app_update else OFFICIAL_DOWNLOAD_URL)
                if target_url:
                    QDesktopServices.openUrl(QUrl(target_url))

        elif status == UpdateStatus.SUCCESS:
            if hasattr(main_window, "setDetectedUpdateVersion"):
                try:
                    main_window.setDetectedUpdateVersion(None)
                except Exception:
                    pass

            if suppress_feedback:
                return

            show_update_notice(
                NoticeEvent.COMPLETED.level, "",
                title=tr("当前是最新版本(＾∀＾●)"),
                position=InfoBarPosition.TOP,
                duration=1000,
                parent=self,
            )
        else:
            if suppress_feedback:
                return

            message = tr("检查更新失败，请稍后重试。")
            # Fluent 横排标题和正文会把较长的译文挤出主窗口，诊断信息另起一行。
            if reason := update_thread.error_msg.strip():
                message += f"\n{reason}"
            message, _ = TextWrap.wrap(message, 56, False)
            show_update_notice(
                NoticeEvent.FAILED.level, message,
                position=InfoBarPosition.TOP,
                duration=5000,
                parent=self,
            )

    # 防止重复启动
    existing = getattr(self, "update_thread", None)
    if existing is not None:
        if existing.isRunning():
            if suppress_feedback:
                return
            show_update_notice(
                NoticeEvent.IN_PROGRESS.level, tr("请稍候，更新检查仍在进行中"),
                title=tr("正在检测更新"),
                position=InfoBarPosition.TOP,
                duration=1000,
                parent=self,
            )
            return
        try:
            existing.deleteLater()
        except Exception:
            pass
        self.update_thread = None

    thread = UpdateThread(timeout, flag, self)
    thread.updateSignal.connect(handle_update)
    self.update_thread = thread
    thread.start()
