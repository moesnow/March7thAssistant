import os
import io
import json
from pathlib import Path
import sys
import time
import platform
import re
import subprocess
import unicodedata
from utils.logger.logger import Logger
from utils.memory_diagnostics import ocr_memory_usage, report_memory
from typing import Optional
from PIL import Image, ImageDraw
import atexit
import gc


# OCR 耗时阈值（秒），超过此值时累计一次“慢”
OCR_SLOW_THRESHOLD = 5.0
# 连续 2 次“慢”即降级：第 1 次容忍预热残余的冷启动，第 2 次确认真慢
OCR_SLOW_CONSECUTIVE_LIMIT = 2
# DML 预热耗时硬上限（秒）。弱 GPU 首帧 shader 编译可达数分钟，
# 超过此上限视为 DML 不可用，直接降级，避免用户长时间空等。
OCR_WARMUP_HARD_LIMIT = 30.0
# 固定图片压测表明，RapidOCR 在连续多次识别时会创建大量中间 ndarray、
# RapidOCROutput、以及 to_json 生成的 Python 容器对象。它们并非真正泄漏，
# 但往往要等到 full GC 才会集中回收，所以任务管理器里会表现为 RSS 快速
# 爬升、达到高点后瞬间回落的锯齿。这里通过周期性 full GC 优先压低峰值内存。
#
# 这个值越小，峰值越低，但 full GC 触发越频繁；这里先取一个对 OCR 热路径
# 较低侵入的经验值 20，优先解决长时间任务中的内存峰值问题。
OCR_PERIODIC_FULL_GC_INTERVAL = 20
OCR_MEMORY_CHECK_INTERVAL = 10


def matches_game_text(text, target, include, aliases):
    """只在比较时展开目标，保留 OCR 原文、文字框和调用方要求的中文目标。"""
    if not aliases:
        return target in text if include else target == text

    def normalize(value):
        return "".join(unicodedata.normalize("NFKC", value).split())

    actual = normalize(text)
    for candidate in (target, *aliases.get(target, ())):
        expected = normalize(candidate)
        if not expected:
            continue
        # 领取是动作，已领取是状态。短按钮不能通过子串命中「受取済」「一括受取」。
        if expected == actual:
            return True
        if include and target != "领取" and len(expected) > 1 and expected in actual:
            return True
    return False


OCR_MODE_AUTO = "auto"
OCR_MODE_GPU = "gpu"
OCR_MODE_ONNX_DML = "onnx_dml"
OCR_MODE_CPU = "cpu"
OCR_MODE_OPENVINO_CPU = "openvino_cpu"
OCR_MODE_ONNX_CPU = "onnx_cpu"
# Android 端 NCNN CPU 推理模式（不暴露到桌面端配置枚举）
OCR_MODE_NCNN_CPU = "ncnn_cpu"

OCR_MODE_CHOICES = {
    OCR_MODE_AUTO,
    OCR_MODE_GPU,
    OCR_MODE_ONNX_DML,
    OCR_MODE_CPU,
    OCR_MODE_OPENVINO_CPU,
    OCR_MODE_ONNX_CPU,
}


class OCR:
    game_text: dict[str, list[str]] | None = None

    def __init__(self, logger: Optional[Logger] = None, replacements=None):
        """初始化OCR类"""
        self.ocr = None
        self.logger = logger
        self.replacements = replacements
        self._use_dml = None  # None 表示未初始化，True/False 表示是否使用 DML
        self._dml_fallback = False  # 是否已降级到 CPU 模式
        self._selected_mode = OCR_MODE_AUTO  # 配置中的 OCR 模式
        self._resolved_mode = OCR_MODE_AUTO  # 实际生效的 OCR 模式（可能因环境回退）
        self._using_ncnn = False  # 当前是否使用 NCNN 引擎（Android）
        self._ncnn_fallback = False  # 是否已从 NCNN 降级到 ONNXRuntime
        self._last_runtime_params = None  # 保留最近一次传入的 runtime_params，供运行时降级复用
        self._next_memory_check = None  # 仅监测原计划使用 OpenVINO 的会话，包括降级后
        self._cfg = None  # 配置对象引用，延迟获取避免循环导入
        self.ocr_time = 0.0
        self.ocr_count = 0
        self._periodic_gc_interval = OCR_PERIODIC_FULL_GC_INTERVAL
        self._slow_count = 0  # DML 连续慢速计数，达到阈值才降级
        self._slow_threshold = OCR_SLOW_THRESHOLD  # 单次慢速阈值（秒），可被配置覆盖

    def _maybe_collect_garbage(self):
        """在长时间 OCR 循环下定期触发 full GC，优先压低峰值内存。

        根据固定图复现结果，内存的快速上涨主要不是输入图片被重复拷贝，
        而是 RapidOCR 在输出构造阶段堆积了大量短生命周期对象。这些对象
        在引用关系彻底断开前，RSS 会维持在高位，看起来像“内存泄漏”；
        实际上执行一次 full GC 后会明显回落。

        因此这里不在每次 OCR 后都强制回收，而是按次数做周期性 full GC，
        在控制峰值内存和避免过高额外开销之间做折中。
        """
        if self._periodic_gc_interval <= 0 or self.ocr_count <= 0:
            return
        if self.ocr_count % self._periodic_gc_interval == 0:
            gc.collect()

    def _is_memory_low(self) -> bool:
        """可用物理内存低于 1 GiB 时优先使用 ONNXRuntime CPU。"""
        try:
            import psutil
            return psutil.virtual_memory().available < 1024 ** 3
        except Exception as error:
            self.logger.debug(f"无法读取可用物理内存：{error}")
            return False

    def _check_ocr_memory(self, now):
        """降级后继续检测和限频告警，不反复重建引擎。"""
        if self._next_memory_check is None or now < self._next_memory_check:
            return
        self._next_memory_check = now + OCR_MEMORY_CHECK_INTERVAL
        if not self._is_memory_low():
            return
        report_memory(self.logger, f"OCR({self._resolved_mode})")
        if self._resolved_mode == OCR_MODE_OPENVINO_CPU:
            self._switch_to_onnx()

    def _switch_to_onnx(self):
        before = ocr_memory_usage()
        self.exit_ocr()
        self.instance_ocr(force_onnx=True)
        self._next_memory_check = time.monotonic() + OCR_MEMORY_CHECK_INTERVAL
        self.logger.info(f"OpenVINO 已切换至 ONNXRuntime(CPU)。"
                         f"切换前：{before}；切换后：{ocr_memory_usage()}")

    def _disable_openvino_telemetry(self):
        """在导入 OpenVINO 前显式关闭 telemetry，避免额外统计和写入用户目录。"""
        try:
            from openvino_telemetry.utils.opt_in_checker import ConsentCheckResult, OptInChecker
        except Exception:
            return

        try:
            if getattr(OptInChecker, "_march7th_telemetry_disabled", False):
                return

            def disabled_check(_checker_self, enable_opt_in_dialog=False, disable_in_ci=False):
                return ConsentCheckResult.DECLINED

            def disabled_create_or_check_consent_dir(_checker_self):
                return False

            def disabled_update_result(_checker_self, _result):
                return False

            OptInChecker.check = disabled_check
            OptInChecker.create_or_check_consent_dir = disabled_create_or_check_consent_dir
            OptInChecker.update_result = disabled_update_result
            OptInChecker._march7th_telemetry_disabled = True
            if self.logger is not None:
                self.logger.debug("已通过进程内补丁禁用 OpenVINO telemetry")
        except Exception as e:
            if self.logger is not None:
                self.logger.debug(f"关闭 OpenVINO telemetry 失败: {e}")

    def _disable_openvino_runtime_cache(self):
        """给 RapidOCR 的 OpenVINO CPU 配置补一项 runtime cache 限制。"""
        try:
            from rapidocr.inference_engine.openvino.device_config import CPUConfig
        except Exception as e:
            if self.logger is not None:
                self.logger.debug(f"加载 RapidOCR OpenVINO 配置失败: {e}")
            return

        if getattr(CPUConfig, "_march7th_runtime_cache_disabled", False):
            return

        original_get_config = CPUConfig.get_config

        def patched_get_config(config_self):
            config = original_get_config(config_self)
            # Workaround from https://github.com/openvinotoolkit/openvino/issues/31188#issuecomment-3076842147
            config.setdefault("CPU_RUNTIME_CACHE_CAPACITY", "0")
            return config

        CPUConfig.get_config = patched_get_config
        CPUConfig._march7th_runtime_cache_disabled = True
        if self.logger is not None:
            self.logger.debug("已禁用 OpenVINO CPU runtime cache")

    @staticmethod
    def _disable_kleidiai_for_rapidocr():
        # RapidOCR 3.8.1 没有暴露 ORT 的 session config entry。
        from rapidocr.inference_engine.onnxruntime import OrtInferSession

        if getattr(OrtInferSession, "_march7th_kleidiai_disabled", False):
            return
        original_init = OrtInferSession._init_sess_opts

        def init_session_options(config):
            options = original_init(config)
            options.add_session_config_entry("mlas.disable_kleidiai", "1")
            return options

        OrtInferSession._march7th_original_init_sess_opts = staticmethod(original_init)
        OrtInferSession._init_sess_opts = staticmethod(init_session_options)
        OrtInferSession._march7th_kleidiai_disabled = True

    def _get_config(self):
        """延迟获取配置对象，避免循环导入"""
        if self._cfg is None:
            try:
                from module.config import cfg
                self._cfg = cfg
            except Exception as e:
                self.logger.warning(f"获取配置失败：{e}，将使用默认设置")
        return self._cfg

    def _get_selected_mode(self) -> str:
        """读取 OCR 模式配置，并兼容旧版布尔值。"""
        cfg = self._get_config()
        if cfg is not None:
            try:
                value = cfg.ocr_gpu_acceleration
                if isinstance(value, bool):
                    return OCR_MODE_AUTO if value else OCR_MODE_CPU
                if isinstance(value, str) and value in OCR_MODE_CHOICES:
                    return value
            except Exception:
                pass
        return OCR_MODE_AUTO

    def _set_mode(self, mode: str):
        """写入 OCR 模式配置。"""
        cfg = self._get_config()
        if cfg is not None:
            try:
                cfg.set_value("ocr_gpu_acceleration", mode)
            except Exception as e:
                self.logger.warning(f"保存配置失败：{e}")

    def _disable_gpu_acceleration(self):
        """禁用 GPU 加速；仅在自动模式时把配置写回 cpu 模式。

        这里写回 cpu 而不是具体的 onnx_cpu/openvino_cpu：cpu 由
        choose_cpu_fallback_engine 解析到 OpenVINO 或 ONNXRuntime，是上游刻意
        的设计（OpenVINO CPU 吞吐更优，内存问题已有定期重建与不足降级两层治理），
        写死 onnx_cpu 反而会让降级后的用户整体变慢。
        """
        cfg = self._get_config()
        raw_mode = None
        if cfg is not None:
            try:
                raw_mode = cfg.get_value("ocr_gpu_acceleration", OCR_MODE_AUTO)
            except Exception:
                raw_mode = None

        should_persist = (raw_mode == OCR_MODE_AUTO) or (raw_mode is True)
        if should_persist:
            self._set_mode(OCR_MODE_CPU)
            self.logger.info("已自动切换 OCR 加速模式为 CPU")
        else:
            self.logger.info("已降级到 CPU 模式")

    def _check_windows_version(self):
        """检查是否为 Windows 10 Build 18362 及以上"""
        try:
            if sys.platform != "win32":
                return False
            return sys.getwindowsversion().build >= 18362
        except Exception as e:
            self.logger.warning(f"检查 Windows 版本失败：{e}，将关闭 DML")
            return False

    def _is_unicode_error(self, e: Exception) -> bool:
        """检查异常是否为 UnicodeDecodeError（直接或通过异常链）"""
        if isinstance(e, UnicodeDecodeError):
            return True
        # 检查异常链中的原始异常
        if e.__cause__ is not None and isinstance(e.__cause__, UnicodeDecodeError):
            return True
        # 检查异常消息中是否包含 UnicodeDecodeError
        if "UnicodeDecodeError" in str(e):
            return True
        return False

    def _normalize_machine(self) -> str:
        """规范化 CPU 架构名称。"""
        machine = platform.machine().lower()
        if machine in {"amd64", "x86_64", "x64", "intel64"}:
            return "x86_64"
        if machine in {"arm64", "aarch64"} or machine.startswith(("armv8", "armv9")):
            return "arm64"
        if machine.startswith("armv7"):
            return "armv7"
        return machine

    def _version_at_least(self, current_version: str, minimum_version: str) -> bool:
        """比较版本号，忽略非数字后缀。"""
        current_parts = tuple(int(part) for part in re.findall(r"\d+", str(current_version)))
        minimum_parts = tuple(int(part) for part in re.findall(r"\d+", str(minimum_version)))
        if not current_parts or not minimum_parts:
            return False
        max_length = max(len(current_parts), len(minimum_parts))
        current_parts += (0,) * (max_length - len(current_parts))
        minimum_parts += (0,) * (max_length - len(minimum_parts))
        return current_parts >= minimum_parts

    def _get_linux_os_release(self):
        """读取 Linux 发行版信息。"""
        try:
            return platform.freedesktop_os_release()
        except Exception:
            release = {}
            try:
                with open("/etc/os-release", "r", encoding="utf-8") as release_file:
                    for line in release_file:
                        if "=" not in line:
                            continue
                        key, value = line.rstrip().split("=", 1)
                        release[key] = value.strip().strip('"')
            except Exception:
                return {}
            return release

    def _get_cpu_brand_string(self) -> str:
        """尽可能获取可用于判断的 CPU 型号字符串。"""
        try:
            if sys.platform == "win32":
                import winreg

                with winreg.OpenKey(
                    winreg.HKEY_LOCAL_MACHINE,
                    r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                ) as cpu_key:
                    brand_string, _ = winreg.QueryValueEx(cpu_key, "ProcessorNameString")
                    if brand_string:
                        return str(brand_string).strip().lower()
            elif sys.platform == "darwin":
                brand_string = subprocess.check_output(
                    ["sysctl", "-n", "machdep.cpu.brand_string"],
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="locale",
                ).strip()
                if brand_string:
                    return brand_string.lower()
            else:
                with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as cpuinfo_file:
                    for line in cpuinfo_file:
                        if line.startswith(("model name", "Hardware")) and ":" in line:
                            return line.split(":", 1)[1].strip().lower()
        except Exception:
            pass

        fallback_values = [platform.processor(), os.environ.get("PROCESSOR_IDENTIFIER", "")]
        for fallback_value in fallback_values:
            if fallback_value:
                return str(fallback_value).strip().lower()
        return ""

    def _get_cpu_flags(self):
        """尝试获取 CPU 指令集标记。"""
        flags = set()
        try:
            if sys.platform == "linux":
                with open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore") as cpuinfo_file:
                    for line in cpuinfo_file:
                        if line.startswith(("flags", "Features")) and ":" in line:
                            _, raw_flags = line.split(":", 1)
                            flags.update(raw_flags.strip().lower().split())
            elif sys.platform == "darwin":
                for sysctl_name in ("machdep.cpu.features", "machdep.cpu.leaf7_features"):
                    try:
                        raw_flags = subprocess.check_output(
                            ["sysctl", "-n", sysctl_name],
                            stderr=subprocess.DEVNULL,
                            text=True,
                            encoding="locale",
                        ).strip()
                    except Exception:
                        continue
                    flags.update(raw_flags.lower().split())
            elif sys.platform == "win32":
                import ctypes

                # PF_SSE4_2_INSTRUCTIONS_AVAILABLE = 38
                if ctypes.windll.kernel32.IsProcessorFeaturePresent(38):
                    flags.update({"sse4_2", "sse4.2"})
        except Exception:
            return set()
        return flags

    def _is_supported_openvino_cpu(self):
        """按官方支持矩阵做保守的 CPU 型号判断。"""
        machine = self._normalize_machine()
        cpu_brand = self._get_cpu_brand_string()
        normalized_cpu_brand = re.sub(r"[^a-z0-9]+", " ", cpu_brand).strip()
        cpu_flags = self._get_cpu_flags()

        if machine in {"arm64", "armv7"}:
            if sys.platform == "darwin" and machine != "arm64":
                return False, "macOS 仅支持 Apple silicon (arm64) 使用 OpenVINO"
            return True, ""

        if machine != "x86_64":
            return False, f"不支持的 CPU 架构: {machine or 'unknown'}"

        if "intel" not in normalized_cpu_brand:
            return False, f"当前 CPU 不在 OpenVINO 支持列表中: {cpu_brand or 'unknown'}"

        if re.search(r"\bcore(?:\s+tm)?\s+ultra\b", normalized_cpu_brand):
            return True, ""

        core_match = re.search(
            r"\b(?:i[3579]|m[357])\s+((?:[6-9]|1[0-4])[a-z]?[0-9]{2,3}[a-z0-9]{0,2})\b",
            normalized_cpu_brand,
        )
        if core_match and "core" in normalized_cpu_brand:
            model_code = core_match.group(1)
            generation_match = re.match(r"(1[0-4]|[6-9])", model_code)
            generation = int(generation_match.group(1)) if generation_match is not None else 0
            if 6 <= generation <= 14:
                return True, ""

        if re.search(r"\bxeon\b.*\b(?:6\d{3}[a-z0-9]{0,2}|6)\b", normalized_cpu_brand):
            return True, ""

        if "xeon" in normalized_cpu_brand and any(series in normalized_cpu_brand for series in ("bronze", "silver", "gold", "platinum", "max")):
            scalable_match = re.search(r"\b([3-9][0-9]{3}[a-z]?)\b", normalized_cpu_brand)
            if scalable_match:
                return True, ""

        if "atom" in normalized_cpu_brand:
            if re.search(r"\b(?:x\d{1,2}(?:\s*[a-z])?\d{3,4}|x\d{4,5}[a-z]{0,2})\b", normalized_cpu_brand):
                return True, ""
            if "sse4_2" in cpu_flags or "sse4.2" in cpu_flags:
                return True, ""

        if "pentium" in normalized_cpu_brand and re.search(r"\bn(?:4200|4205|3350|3355|3450|3455)\b", normalized_cpu_brand):
            return True, ""

        return False, f"当前 CPU 不在 OpenVINO 支持列表中: {cpu_brand or 'unknown'}"

    def _is_supported_openvino_os(self):
        """按官方支持矩阵做操作系统判断。"""
        system_name = platform.system()
        machine = self._normalize_machine()
        is_64bit = sys.maxsize > 2 ** 32

        if system_name == "Windows":
            if not is_64bit:
                return False, "Windows 使用 OpenVINO 需要 64 位系统"
            if machine != "x86_64":
                return False, f"Windows 当前架构不在 OpenVINO 支持列表中: {machine or 'unknown'}"
            try:
                windows_version = sys.getwindowsversion()
            except Exception as e:
                return False, f"无法识别 Windows 版本: {e}"
            if windows_version.major < 10:
                return False, "OpenVINO 仅支持 Windows 10/11 64-bit"
            return True, ""

        if system_name == "Darwin":
            if not is_64bit:
                return False, "macOS 使用 OpenVINO 需要 64 位系统"
            mac_version = platform.mac_ver()[0]
            if not self._version_at_least(mac_version, "12.6"):
                return False, f"macOS 版本过低: {mac_version or 'unknown'}，需要 12.6+"
            if machine not in {"x86_64", "arm64"}:
                return False, f"当前 macOS 架构不受支持: {machine or 'unknown'}"
            return True, ""

        if system_name == "Linux":
            linux_release = self._get_linux_os_release()
            distro_id = linux_release.get("ID", "").lower()
            version_id = linux_release.get("VERSION_ID", "")
            kernel_version = platform.release()

            if distro_id == "ubuntu":
                if machine == "arm64":
                    if version_id.startswith("20.04"):
                        return True, ""
                    return False, f"ARM64 仅支持 Ubuntu 20.04，当前为 Ubuntu {version_id or 'unknown'}"
                if not is_64bit:
                    return False, "Ubuntu 使用 OpenVINO 需要 64 位系统"
                minimum_kernel = None
                if version_id.startswith("24.04"):
                    minimum_kernel = "6.8"
                elif version_id.startswith(("22.04", "20.04")):
                    minimum_kernel = "5.15"
                else:
                    return False, f"当前 Ubuntu 版本不在 OpenVINO 支持列表中: {version_id or 'unknown'}"
                if not self._version_at_least(kernel_version, minimum_kernel):
                    return False, f"Ubuntu {version_id} 需要 Kernel {minimum_kernel}+，当前为 {kernel_version}"
                return True, ""

            if distro_id == "centos":
                if not is_64bit:
                    return False, "CentOS 使用 OpenVINO 需要 64 位系统"
                if machine != "x86_64":
                    return False, f"CentOS 当前架构不在 OpenVINO 支持列表中: {machine or 'unknown'}"
                if version_id.startswith("7"):
                    return True, ""
                return False, f"当前 CentOS 版本不在 OpenVINO 支持列表中: {version_id or 'unknown'}"

            if distro_id == "rhel":
                if not is_64bit:
                    return False, "RHEL 使用 OpenVINO 需要 64 位系统"
                if machine != "x86_64":
                    return False, f"RHEL 当前架构不在 OpenVINO 支持列表中: {machine or 'unknown'}"
                if version_id.split(".", 1)[0] in {"8", "9"}:
                    return True, ""
                return False, f"当前 RHEL 版本不在 OpenVINO 支持列表中: {version_id or 'unknown'}"

            if distro_id == "opensuse-tumbleweed":
                if machine in {"x86_64", "arm64"} and is_64bit:
                    return True, ""
                return False, f"openSUSE Tumbleweed 当前架构不受支持: {machine or 'unknown'}"

            return False, f"当前 Linux 发行版不在 OpenVINO 支持列表中: {distro_id or 'unknown'}"

        return False, f"当前操作系统不在 OpenVINO 支持列表中: {system_name or 'unknown'}"

    def _can_use_openvino_fallback(self):
        """检查 Auto/CPU 回落路径是否允许使用 OpenVINO。"""
        # 当前暂不启用 OpenVINO CPU 支持检测入口，直接返回 True 以允许使用 OpenVINO。

        # os_supported, os_reason = self._is_supported_openvino_os()
        # if not os_supported:
        #     return False, os_reason

        # cpu_supported, cpu_reason = self._is_supported_openvino_cpu()
        # if not cpu_supported:
        #     return False, cpu_reason

        return True, ""

    def _load_thresholds(self):
        """从配置加载慢速阈值，缺失或非法时回退到默认常量。"""
        cfg = self._get_config()
        if cfg is None:
            return
        try:
            threshold = float(cfg.get_value("ocr_slow_threshold", OCR_SLOW_THRESHOLD))
            # 过滤负数与 NaN（NaN 比较恒为 False，被条件自然排除）；
            # 极大值合法，等效于关闭自动降级
            self._slow_threshold = (
                threshold if threshold > 0 else OCR_SLOW_THRESHOLD
            )
        except Exception:
            self._slow_threshold = OCR_SLOW_THRESHOLD

    def _warmup_dml(self) -> float:
        """DML 首帧推理需要编译 shader、上传权重，冷启动开销很大。

        在初始化阶段做一次预热推理，把冷启动耗时消化在这里，避免首次
        真实 OCR 因首帧过慢被慢速检测误判为“DML 过慢”而降级到 CPU。
        高度 200 大于 Global.min_height(155)，确保 det 算子被触发；
        白图检不出 det 框时 rec 分支不会执行，因此需画上文字让
        det + rec 全链路完成编译。

        返回本次预热的实测耗时（秒），供调用方判断 DML 是否慢到不可用。
        """
        warmup_img = Image.new("RGB", (320, 200), "white")
        ImageDraw.Draw(warmup_img).text((40, 60), "Hello World 123", fill="black")
        start = time.monotonic()
        self.ocr(warmup_img)
        elapsed = time.monotonic() - start
        self.logger.info(f"DML 预热完成，耗时 {elapsed:.2f} 秒")
        return elapsed

    def _resolve_engine(self, selected_mode, force_cpu=False, force_onnx=False):
        """根据配置模式和运行环境解析实际引擎与 DML 开关。"""
        from rapidocr import EngineType
        import importlib.util

        windows_supported = self._check_windows_version()
        has_onnxruntime = importlib.util.find_spec("onnxruntime") is not None
        has_openvino = importlib.util.find_spec("openvino") is not None
        openvino_fallback_supported = False
        openvino_unsupported_reason = ""
        openvino_warning_emitted = False

        if has_openvino:
            openvino_fallback_supported, openvino_unsupported_reason = self._can_use_openvino_fallback()

        def choose_cpu_fallback_engine():
            nonlocal openvino_warning_emitted
            if openvino_fallback_supported:
                return EngineType.OPENVINO
            if has_openvino and not openvino_warning_emitted:
                self.logger.warning(
                    f"当前环境不满足 OpenVINO CPU 要求，已回退到 ONNXRuntime(CPU): {openvino_unsupported_reason}"
                )
                openvino_warning_emitted = True
            return EngineType.ONNXRUNTIME

        def resolve_mode_for_engine(engine_type, use_dml_flag=False):
            if use_dml_flag:
                return OCR_MODE_ONNX_DML
            if engine_type == EngineType.OPENVINO:
                return OCR_MODE_OPENVINO_CPU
            return OCR_MODE_ONNX_CPU

        effective_mode = selected_mode
        if force_cpu:
            effective_mode = OCR_MODE_CPU
        if force_onnx:
            effective_mode = OCR_MODE_ONNX_CPU

        prefer_engine = EngineType.ONNXRUNTIME
        use_dml = False

        if effective_mode == OCR_MODE_AUTO:
            if windows_supported and has_onnxruntime:
                use_dml = True
                prefer_engine = EngineType.ONNXRUNTIME
            else:
                prefer_engine = choose_cpu_fallback_engine()
        elif effective_mode in (OCR_MODE_GPU, OCR_MODE_ONNX_DML):
            if windows_supported and has_onnxruntime:
                use_dml = True
                prefer_engine = EngineType.ONNXRUNTIME
            else:
                self.logger.warning("当前环境不支持 ONNXRuntime(DirectML)，已回退到 CPU 模式")
                effective_mode = OCR_MODE_CPU if effective_mode == OCR_MODE_GPU else OCR_MODE_ONNX_CPU
                if effective_mode == OCR_MODE_CPU:
                    prefer_engine = choose_cpu_fallback_engine()
                else:
                    prefer_engine = EngineType.ONNXRUNTIME
        elif effective_mode == OCR_MODE_CPU:
            prefer_engine = choose_cpu_fallback_engine()
        elif effective_mode == OCR_MODE_OPENVINO_CPU:
            if has_openvino:
                prefer_engine = EngineType.OPENVINO
            else:
                self.logger.warning("未检测到 OpenVINO，已回退到 ONNXRuntime(CPU)")
                prefer_engine = EngineType.ONNXRUNTIME
                effective_mode = OCR_MODE_ONNX_CPU
        elif effective_mode == OCR_MODE_ONNX_CPU:
            prefer_engine = EngineType.ONNXRUNTIME
        else:
            self.logger.warning(f"未知 OCR 模式 {effective_mode}，已回退为自动模式")
            effective_mode = OCR_MODE_AUTO
            if windows_supported and has_onnxruntime:
                use_dml = True
                prefer_engine = EngineType.ONNXRUNTIME
            else:
                prefer_engine = choose_cpu_fallback_engine()

        return prefer_engine, use_dml, resolve_mode_for_engine(prefer_engine, use_dml_flag=use_dml)

    def _try_init_ncnn(self, base_params, ncnn_config):
        """尝试按 ncnn_config 初始化 Android NCNN OCR；任何异常或探测拦截均返回 None 以便回退 ORT。"""
        from module.ocr.ncnn_engine import NcnnProbeGuard, build_ncnn_rapidocr

        probe_path = ncnn_config.get("probe_path")
        probe_key = ncnn_config.get("probe_key")
        guard = NcnnProbeGuard(probe_path, probe_key) if probe_path and probe_key else None
        need_probe = True
        if guard is not None:
            allowed, block_reason = guard.check()
            if not allowed:
                self.logger.warning(block_reason)
                return None
            need_probe = not guard.is_verified()
            if need_probe:
                guard.begin_probe()

        try:
            engine = build_ncnn_rapidocr(base_params, ncnn_config)
            if need_probe:
                try:
                    engine.warmup_and_verify()
                except Exception:
                    engine.close()
                    raise
                if guard is not None:
                    guard.mark_verified()
            return engine
        except Exception as exc:
            if guard is not None:
                guard.mark_python_failure(str(exc))
            self.logger.warning(f"NCNN 初始化失败，已自动回退到 ONNXRuntime(CPU)：{exc}")
            return None

    def _configure_game_text(self, params):
        from module.connection_values import configured_backend, configured_profile

        self.game_text = None
        config = self._get_config()
        if (getattr(config, "game_language", None) != "ja_JP"
                or configured_profile(config) != "pc_1080" or configured_backend(config) != "local"):
            return

        from rapidocr import LangRec, OCRVersion
        # RapidOCR 将支持日文的 PP-OCRv5 中日英通用模型注册在 CH 下。
        model = Path("assets/model/ch_PP-OCRv5_rec_mobile.onnx")
        if not model.is_file():
            raise FileNotFoundError(f"缺少日语 OCR 模型，请修复安装：{model}")
        self.game_text = json.loads(Path("assets/config/game_text_ja.json").read_bytes())
        params["Rec.lang_type"] = LangRec.CH
        params["Rec.ocr_version"] = OCRVersion.PPOCRV5
        params["Rec.model_path"] = str(model.resolve())
        self.logger.info(f"使用日语 OCR（PP-OCRv5），已加载 {len(self.game_text)} 个游戏词条")

    def instance_ocr(self, log_level: str = "error", force_cpu: bool = False, force_onnx: bool = False,
                     *, runtime_params=None, ncnn_config=None):
        """实例化OCR，若ocr实例未创建，则创建之"""
        if self.ocr is None:
            try:
                self.logger.debug("开始初始化OCR...")
                start_time = time.monotonic()
                if runtime_params is not None:
                    self._last_runtime_params = runtime_params
                self._selected_mode = self._get_selected_mode()
                self._load_thresholds()

                if ncnn_config and not force_onnx and not getattr(self, "_ncnn_fallback", False):
                    ncnn_base_params = {
                        "Global.use_cls": False,
                        "Global.min_height": 155,
                        "Global.log_level": log_level,
                    }
                    ncnn_engine = self._try_init_ncnn(ncnn_base_params, ncnn_config)
                    if ncnn_engine is not None:
                        self.ocr = ncnn_engine
                        self._use_dml = False
                        self._next_memory_check = None
                        self._using_ncnn = True
                        self._resolved_mode = OCR_MODE_NCNN_CPU
                        elapsed_time = time.monotonic() - start_time
                        self.logger.debug(
                            f"初始化OCR完成（NCNN CPU，threads={getattr(ncnn_engine, 'num_threads', '?')}），耗时: {elapsed_time:.2f} 秒"
                        )
                        atexit.register(self.exit_ocr)
                        return
                    self._ncnn_fallback = True
                    force_onnx = True

                from rapidocr import EngineType, LangDet, ModelType, OCRVersion, RapidOCR
                self._using_ncnn = False
                prefer_engine, use_dml, resolved_mode = self._resolve_engine(
                    self._selected_mode,
                    force_cpu=force_cpu,
                    force_onnx=force_onnx,
                )
                monitor_memory = prefer_engine == EngineType.OPENVINO
                if monitor_memory and self._is_memory_low():
                    report_memory(self.logger, "OCR 初始化")
                    self.logger.info("可用内存低于 1 GiB，跳过 OpenVINO，直接使用 ONNXRuntime(CPU)")
                    prefer_engine = EngineType.ONNXRUNTIME
                    resolved_mode = OCR_MODE_ONNX_CPU
                self._resolved_mode = resolved_mode

                if force_cpu:
                    self._dml_fallback = True
                    self.logger.warning("强制使用 CPU 模式初始化 OCR")

                self._use_dml = use_dml
                self.logger.debug(f"OCR 模式：配置={self._selected_mode}，生效={self._resolved_mode}")
                self.logger.debug(f"DML 支持：{'启用' if use_dml else '禁用'}")

                if prefer_engine == EngineType.OPENVINO:
                    self._disable_openvino_telemetry()
                    self._disable_openvino_runtime_cache()

                params = {
                    # "Global.use_det": False,
                    "Global.use_cls": False,
                    # "Global.use_rec": False,
                    # min_height (int) : 图像最小高度（单位是像素），低于这个值，会跳过文本检测阶段，直接进行后续识别
                    # 用于过滤只有一行文本的图像，为了兼容之前使用的 PaddleOCR-json 的情况，大概值是 155
                    "Global.min_height": 155,
                    # "Global.width_height_ratio": -1,
                    # "Global.text_score": 0.7,
                    "Global.log_level": log_level,
                    "EngineConfig.onnxruntime.use_dml": use_dml,
                    "Det.lang_type": LangDet.CH,
                    "Det.ocr_version": OCRVersion.PPOCRV4,
                    "Cls.ocr_version": OCRVersion.PPOCRV4,
                    "Rec.ocr_version": OCRVersion.PPOCRV4,
                    "Det.model_type": ModelType.MOBILE,
                    "Rec.model_type": ModelType.MOBILE,
                    "Det.engine_type": prefer_engine,
                    "Cls.engine_type": prefer_engine,
                    "Rec.engine_type": prefer_engine,
                }
                resolved_runtime_params = runtime_params() if callable(runtime_params) else runtime_params
                if resolved_runtime_params:
                    params.update(resolved_runtime_params)
                self._configure_game_text(params)

                # 891
                machine = self._normalize_machine()
                if machine.startswith(("arm", "aarch")) and prefer_engine == EngineType.OPENVINO:
                    params["Det.engine_type"] = EngineType.ONNXRUNTIME

                # Apple Silicon 上连续检测变化的游戏画面时，ORT 1.26 的
                # KleidiAI 路径会持续占用内存。混合 OpenVINO 模式也用 ORT 做检测。
                if sys.platform == "darwin" and machine == "arm64":
                    self._disable_kleidiai_for_rapidocr()

                try:
                    self.ocr = RapidOCR(params=params)
                except Exception as e_engine:
                    if prefer_engine == EngineType.OPENVINO:
                        report_memory(self.logger, "OCR 初始化", error=e_engine)
                        self.logger.debug(f"使用引擎 OpenVINO 初始化 OCR 失败: {e_engine}")
                        prefer_engine = EngineType.ONNXRUNTIME
                        self._resolved_mode = OCR_MODE_ONNX_CPU
                        self.logger.debug(f"尝试回退到 ONNXRuntime 并重新初始化 OCR")
                        params["Det.engine_type"] = prefer_engine
                        params["Cls.engine_type"] = prefer_engine
                        params["Rec.engine_type"] = prefer_engine
                        self.ocr = RapidOCR(params=params)
                    else:
                        raise

                self.logger.debug("初始化OCR完成")
                elapsed_time = time.monotonic() - start_time
                self.logger.debug(f"OCR初始化耗时: {elapsed_time:.2f} 秒")

                # DML 预热：消化首帧 shader 编译开销，避免慢速检测误杀冷启动。
                # 预热失败、或实测耗时超过硬上限（弱 GPU 首帧可达数分钟），都说明
                # DML 实际不可用，立即降级到 CPU 模式并持久化（auto 模式下否则每次
                # 重建都会再撞 DML）。force_cpu 会使 _use_dml=False，重建时不会再
                # 触发预热，因此无递归。
                if self._use_dml:
                    try:
                        warmup_elapsed = self._warmup_dml()
                    except Exception as we:
                        report_memory(self.logger, "OCR DML 预热", error=we)
                        self.logger.warning(f"DML 预热失败: {we}，降级到 CPU 模式")
                        self._disable_gpu_acceleration()
                        self.ocr = None
                        self.instance_ocr(force_cpu=True)
                        return
                    if warmup_elapsed > OCR_WARMUP_HARD_LIMIT:
                        self.logger.warning(
                            f"DML 预热耗时 {warmup_elapsed:.2f}s 超过上限 {OCR_WARMUP_HARD_LIMIT:.0f}s，"
                            f"判定 DML 不可用，降级到 CPU 模式"
                        )
                        self._disable_gpu_acceleration()
                        self.ocr = None
                        self.instance_ocr(force_cpu=True)
                        return

                self._next_memory_check = 0.0 if monitor_memory else None
                if self._resolved_mode == OCR_MODE_OPENVINO_CPU:
                    # 模型加载本身也可能使可用内存跌破阈值。
                    self._check_ocr_memory(time.monotonic())
                atexit.register(self.exit_ocr)
            except Exception as e:
                report_memory(self.logger, "OCR 初始化", error=e)
                self.logger.error(f"初始化OCR失败：{e}")
                raise RuntimeError("初始化OCR失败")

    def exit_ocr(self):
        """退出OCR实例，清理资源"""
        self._slow_count = 0  # 连续慢速计数以单次实例生命周期为界，重建后重新累计
        self._using_ncnn = False
        if self.ocr is not None:
            try:
                close_fn = getattr(self.ocr, "close", None)
                if callable(close_fn):
                    close_fn()
                self.ocr = None
                gc.collect()
                self.logger.debug("OCR资源已释放")
            except Exception as e:
                self.logger.error(f"清理OCR资源失败：{e}")

            if self.ocr_count > 0:
                avg_time = self.ocr_time / self.ocr_count
                self.logger.debug(f"共执行 {self.ocr_count} 次 OCR，平均用时 {avg_time:.2f} 秒")
                self.ocr_time = 0.0
                self.ocr_count = 0

    def convert_format(self, result):
        """转换OCR结果格式，返回统一的数据格式"""
        if result is None:
            return False
        return [[item['box'], (item['txt'], item['score'])] for item in result]

    def _infer(self, img, recognition_only=False):
        if not recognition_only:
            return self.ocr(img).to_json()
        # 已定位的单行可直接进入识别模型，避免孤立数字被检测器漏掉。
        # 不切换 RapidOCR 的 use_det 属性，以免影响随后或并发的普通 OCR。
        pixels = self.ocr.load_img(img)
        result = self.ocr.recognize_txt([pixels])
        height, width = pixels.shape[:2]
        box = [[0, 0], [width, 0], [width, height], [0, height]]
        return [{"box": box, "txt": text.strip(), "score": float(score)}
                for text, score in zip(result.txts or (), result.scores or ())
                if text.strip() and score >= self.ocr.text_score]

    @staticmethod
    def _describe_image_shape(img):
        if isinstance(img, Image.Image):
            return f"{img.size[0]}x{img.size[1]}"
        shape = getattr(img, "shape", None)
        if shape is not None:
            return "x".join(str(dim) for dim in shape)
        return type(img).__name__

    def run(self, img, max_retries=3, *, recognition_only=False):
        """执行 OCR 识别。重试和降级均失败时向调用方传递原始异常。"""
        self.instance_ocr()
        try:
            # start_time = time.monotonic()
            if not isinstance(img, Image.Image):
                if isinstance(img, str):
                    img = Image.open(os.path.abspath(img))
                # else:  # 默认为 np.ndarray，避免需要import numpy
                #     image = Image.fromarray(image)
            # elapsed_time = time.monotonic() - start_time
            # self.logger.debug(f"图像预处理耗时: {elapsed_time:.2f} 秒")

            # image_stream = io.BytesIO()
            # image.save(image_stream, format="PNG")
            # image_bytes = image_stream.getvalue()
            # elapsed_time = time.monotonic() - start_time
            # self.logger.debug(f"图像转换为字节流耗时: {elapsed_time:.2f} 秒")

            # 重试机制，处理 DML 偶发的 UnicodeDecodeError
            # 注意：UnicodeDecodeError 会被 rapidocr 包装成 ONNXRuntimeError，需要检查异常链
            last_error = None
            for attempt in range(max_retries):
                try:
                    # 记录开始时间，用于检测 DML 是否过慢
                    start_time = time.monotonic()
                    thread_time = getattr(time, "thread_time", None)
                    cpu_start = thread_time() if callable(thread_time) else None
                    # 连续 OCR 压测表明，峰值内存主要就在这一条调用链里产生：
                    # RapidOCR 会先构造包含原图引用和中间结果的输出对象，再转换
                    # 为 JSON 风格的 Python 结构。后续 replace_strings/convert_format
                    # 只是在此基础上继续处理，并不是主要的内存来源。
                    original_dict = self._infer(img, recognition_only)
                    finished_at = time.monotonic()
                    elapsed_time = finished_at - start_time
                    cpu_elapsed = max(0.0, thread_time() - cpu_start) if cpu_start is not None else None
                    # self.logger.debug(f"OCR执行耗时: {elapsed_time:.2f} 秒")
                    self.ocr_time += elapsed_time
                    self.ocr_count += 1

                    # 非 DML 引擎（如 Android/CPU 的 onnx_cpu、openvino_cpu）出现单次长卡顿时输出诊断日志
                    if not self._use_dml and elapsed_time >= self._slow_threshold:
                        cpu_diagnostic = f"{cpu_elapsed:.2f}s" if cpu_elapsed is not None else "不可用"
                        self.logger.warning(
                            f"OCR 推理耗时较长：{elapsed_time:.2f}s（线程CPU={cpu_diagnostic}，"
                            f"引擎={getattr(self, '_resolved_mode', 'unknown')}，"
                            f"尺寸={self._describe_image_shape(img)}）"
                        )

                    # 检测 DML 是否过慢：第 1 次容忍预热残余的冷启动，第 2 次确认
                    # 真慢后即降级，避免在弱 GPU 上让用户长时间空等。
                    if self._use_dml and not self._dml_fallback and elapsed_time > self._slow_threshold:
                        self._slow_count += 1
                        self.logger.warning(
                            f"OCR 执行耗时 {elapsed_time:.2f}s 超过阈值 {self._slow_threshold}s"
                            f"（连续 {self._slow_count}/{OCR_SLOW_CONSECUTIVE_LIMIT} 次）"
                        )
                        if self._slow_count >= OCR_SLOW_CONSECUTIVE_LIMIT:
                            self.logger.warning(f"DML 连续 {OCR_SLOW_CONSECUTIVE_LIMIT} 次过慢，降级到 CPU 模式...")
                            self._slow_count = 0
                            self._disable_gpu_acceleration()
                            self.exit_ocr()
                            self.instance_ocr(force_cpu=True)
                            # 用 CPU 模式重新执行一次
                            original_dict = self._infer(img, recognition_only)
                            self.logger.info("已切换到 CPU 模式")
                    elif self._slow_count > 0:
                        # 稳态恢复正常，重置连续慢速计数
                        self._slow_count = 0

                    results = self.replace_strings(original_dict)
                    # 成功路径最适合触发周期性回收：此时本轮 OCR 的业务处理已经完成，
                    # 主流程通常不会再需要 RapidOCR 生成的中间对象，可以优先压低峰值。
                    self._maybe_collect_garbage()
                    self._check_ocr_memory(finished_at)
                    return results
                except Exception as e:
                    # 检查是否为编码错误（直接或通过异常链）
                    if self._is_unicode_error(e):
                        last_error = e
                        self.logger.warning(f"OCR 执行出现编码错误，正在重试 ({attempt + 1}/{max_retries})")
                        continue
                    # 其他 ONNXRuntimeError 直接降级到 CPU 模式，不重试
                    if "ONNXRuntimeError" in type(e).__name__ or "ONNXRuntimeError" in str(e):
                        if self._use_dml and not self._dml_fallback:
                            report_memory(self.logger, "OCR(onnx_dml)", error=e)
                            self.logger.warning(f"OCR 执行出现 ONNX 错误: {e}，直接降级到 CPU 模式...")
                            self._disable_gpu_acceleration()
                            self.exit_ocr()
                            self.instance_ocr(force_cpu=True)
                            try:
                                original_dict = self._infer(img, recognition_only)
                                self.logger.info("CPU 模式执行成功")
                                results = self.replace_strings(original_dict)
                                # 降级到 CPU 后仍会走同样的输出构造流程，因此同样保留
                                # 周期性 full GC 以控制长时间循环时的峰值内存。
                                self._maybe_collect_garbage()
                                return results
                            except Exception as cpu_e:
                                self.logger.error(f"CPU 模式仍然失败: {cpu_e}")
                                raise
                    # NCNN 执行失败时降级到 ONNXRuntime
                    if getattr(self, "_using_ncnn", False) and not getattr(self, "_ncnn_fallback", False):
                        self.logger.warning(f"NCNN 执行失败: {e}，尝试降级到 ONNXRuntime(CPU)...")
                        self._ncnn_fallback = True
                        self.exit_ocr()
                        self.instance_ocr(force_onnx=True, runtime_params=getattr(self, "_last_runtime_params", None))
                        try:
                            original_dict = self._infer(img, recognition_only)
                            self.logger.info("已切换到 ONNXRuntime(CPU) 模式")
                            results = self.replace_strings(original_dict)
                            self._maybe_collect_garbage()
                            return results
                        except Exception as onnx_e:
                            self.logger.error(f"ONNXRuntime 模式仍然失败: {onnx_e}")
                            raise
                    # OpenVINO 执行失败时降级到 ONNXRuntime
                    if self._resolved_mode == OCR_MODE_OPENVINO_CPU:
                        report_memory(self.logger, "OCR(openvino_cpu)", error=e)
                        self.logger.warning(f"OpenVINO 执行失败: {e}，尝试降级到 ONNXRuntime...")
                        self._switch_to_onnx()
                        try:
                            original_dict = self._infer(img, recognition_only)
                            results = self.replace_strings(original_dict)
                            self._maybe_collect_garbage()
                            return results
                        except Exception as onnx_e:
                            self.logger.error(f"ONNXRuntime 模式仍然失败: {onnx_e}")
                            raise
                    raise  # 其他异常继续抛出

            # 所有重试都失败，尝试关闭 DML 重新初始化
            if self._use_dml and not self._dml_fallback:
                self.logger.warning("DML 模式多次失败，尝试降级到 CPU 模式...")
                self._disable_gpu_acceleration()
                self.exit_ocr()
                self.instance_ocr(force_cpu=True)
                original_dict = self._infer(img, recognition_only)
                self.logger.info("CPU 模式执行成功")
                return self.replace_strings(original_dict)

            if last_error is not None:
                raise last_error
            raise ValueError("max_retries 必须大于 0")
        except Exception as e:
            report_memory(self.logger, f"OCR({getattr(self, '_resolved_mode', 'unknown')})", error=e)
            raise

    def replace_strings(self, results):
        """替换OCR结果中的错误字符串，并记录所有替换详情到日志"""
        if results is None or len(results) == 0:
            self.logger.debug("OCR识别结果为空")
            return results

        # 中文错字表包含无条件子串替换，会破坏正常日文汉字。
        if self.replacements is not None and self.game_text is None:
            direct = self.replacements.get("direct", {}) or {}
            conditional = self.replacements.get("conditional", {}) or {}
            for item in results:
                # 跳过没有文本键的项
                if not isinstance(item, dict) or "txt" not in item:
                    continue
                orig = item["txt"]
                new_text = orig
                details = []

                # 直接替换：无条件替换所有匹配项
                for old_str, new_str in direct.items():
                    if not old_str:
                        continue
                    count = new_text.count(old_str)
                    if count > 0:
                        new_text = new_text.replace(old_str, new_str)
                        details.append(f'direct: "{old_str}" -> "{new_str}" ({count}次)')

                # 补全短词干时一并吸收已有的前后缀，避免缺引号时重复补上整段地名。
                for old_str, new_str in conditional.items():
                    if not old_str or old_str not in new_text:
                        continue
                    pattern = re.escape(old_str)
                    if old_str in new_str:
                        prefix, _, suffix = new_str.partition(old_str)
                        punctuation = "「」『』\"'“”‘’—-·:：，,。"
                        decoration = f"[{re.escape(punctuation)}]*"

                        def affix_pattern(parts):
                            # 最长重叠优先；标点可以缺失或错读，主体只匹配规范名称已有的字。
                            return "(?:" + "|".join(
                                "".join(decoration if char in punctuation else re.escape(char) for char in part)
                                for part in parts
                            ) + ")"

                        before = affix_pattern(prefix[index:] for index in range(len(prefix) + 1))
                        after = affix_pattern(suffix[:length] for length in range(len(suffix), -1, -1))
                        pattern = before + pattern + after
                    corrected, count = re.subn(pattern, lambda _: new_str, new_text)
                    if corrected != new_text:
                        new_text = corrected
                        details.append(f'conditional: "{old_str}" -> "{new_str}" ({count}次)')

                # 如果发生了替换，更新并记录详细信息
                if new_text != orig:
                    item["txt"] = new_text
                    try:
                        self.logger.debug(f'OCR文本已替换: 原始内容 "{orig}" 替换内容 "{new_text}"')
                        self.logger.debug(f'替换细节: {details}')
                    except Exception:
                        # 避免日志记录本身抛出异常影响流程
                        self.logger.debug(f'OCR文本已替换 (日志格式化失败)')

        self.log_results(results)
        return results

    def log_results(self, modified_dict):
        """记录OCR识别结果"""
        if modified_dict and len(modified_dict) > 0 and "txt" in modified_dict[0]:
            print_list = [item["txt"] for item in modified_dict]
            self.logger.debug(f"OCR识别结果: {print_list}")
        else:
            self.logger.debug(f"OCR识别结果: {modified_dict}")

    def recognize_single_line(self, image, blacklist=None):
        """识别图片中的单行文本，支持黑名单过滤"""
        results = self.convert_format(self.run(image))
        if results:
            for text, score in (item[1] for item in results):
                if not blacklist or all(char != text for char in blacklist):
                    return text, score
        return None

    def recognize_multi_lines(self, image, *, recognition_only=False):
        """识别图片中的多行文本"""
        if recognition_only:
            return self.convert_format(self.run(image, recognition_only=True))
        return self.convert_format(self.run(image))
