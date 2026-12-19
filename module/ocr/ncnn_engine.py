"""Android 端 NCNN OCR 推理引擎封装、大小核线程策略与首启原生崩溃守卫。

仅在显式提供 ncnn_config 时由 module.ocr.ocr 延迟加载；桌面端不会导入本模块或 ncnn。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np


DEFAULT_ANDROID_MAX_OCR_THREADS = 4
_PERF_CAPACITY_RATIO = 0.60
_ALL_BIG_FREQ_RATIO = 0.80
_ALL_BIG_MIN_FREQ_KHZ = 2_500_000
_CLUSTER_MERGE_RATIO = 0.95


class NcnnRuntimeError(RuntimeError):
    """NCNN 初始化、模型加载或推理阶段的可恢复异常（供上层自动回退 ORT）。"""


def _iter_cpu_dirs(sysfs_root: Path) -> List[Path]:
    if not sysfs_root.is_dir():
        return []
    cpu_dirs: List[Tuple[int, Path]] = []
    try:
        entries = list(sysfs_root.iterdir())
    except OSError:
        return []
    for entry in entries:
        name = entry.name
        if name.startswith("cpu") and name[3:].isdigit():
            cpu_dirs.append((int(name[3:]), entry))
    cpu_dirs.sort(key=lambda item: item[0])
    return [entry for _, entry in cpu_dirs]


def _read_positive_int(path: Path) -> Optional[int]:
    try:
        raw = path.read_text(encoding="ascii", errors="ignore").strip()
    except OSError:
        return None
    if not raw:
        return None
    try:
        value = int(raw.split()[0])
    except ValueError:
        return None
    return value if value > 0 else None


def _group_frequency_clusters(freqs: List[int]) -> List[Tuple[int, int]]:
    """按降序将相近的最高频率（±5% 内）归为同一核心簇，返回 [(簇最高频, 核心数), ...]。"""
    clusters: List[Tuple[int, int]] = []
    for freq in sorted(freqs, reverse=True):
        if not clusters or freq < int(clusters[-1][0] * _CLUSTER_MERGE_RATIO):
            clusters.append((freq, 1))
        else:
            rep, count = clusters[-1]
            clusters[-1] = (rep, count + 1)
    return clusters


def resolve_android_ocr_threads(
    cpu_count: Optional[int] = None,
    *,
    sysfs_root: str | Path = "/sys/devices/system/cpu",
    ncnn_module: Any = None,
    max_threads: int = DEFAULT_ANDROID_MAX_OCR_THREADS,
) -> Tuple[int, str]:
    """根据 Android CPU 拓扑选择最优 OCR 线程数，并返回判定依据。

    设计目标：
    1. 避免在 2大+6小 等异构 SoC 上溢出到小核导致 OpenMP 栅栏拖尾；
    2. 修正 ncnn 内置 ``(min+max)/2`` 在三簇芯片（如骁龙 870: 1×3.19 + 3×2.42 + 4×1.80）
       上误判为仅 1 颗大核的问题；
    3. 识别全大核 2 簇芯片（如骁龙 8 Elite: 2×4.32 + 6×3.53）与均质/模拟器环境；
    4. 上限收敛在 ``max_threads``（默认 4），防止小张量同步开销及与游戏进程争抢 CPU。
    """
    cap = max(1, int(max_threads))
    detected_total = cpu_count if isinstance(cpu_count, int) and cpu_count > 0 else (os.cpu_count() or 0)

    root = Path(sysfs_root)
    cpu_dirs = _iter_cpu_dirs(root)
    if cpu_dirs and detected_total <= 0:
        detected_total = len(cpu_dirs)

    # 1. 优先读取 Linux EAS 归一化算力 cpu_capacity（同时反映架构 IPC 与最高频）
    capacities = [
        value
        for cpu_dir in cpu_dirs
        if (value := _read_positive_int(cpu_dir / "cpu_capacity")) is not None
    ]
    if len(capacities) >= 2:
        max_cap = max(capacities)
        min_cap = min(capacities)
        total = len(capacities)
        if min_cap < max_cap:
            threshold = max_cap * _PERF_CAPACITY_RATIO
            perf_cores = sum(1 for value in capacities if value >= threshold)
            threads = max(2, min(cap, perf_cores, total)) if total >= 2 else 1
            return threads, f"cpu_capacity(perf={perf_cores}/{total}, range={min_cap}..{max_cap})"
        threads = max(1, min(cap, total))
        return threads, f"cpu_capacity(homogeneous={total})"

    # 2. 回退到 cpufreq/cpuinfo_max_freq 聚类分析（兼容未暴露 cpu_capacity 的旧内核/模拟器）
    freqs = [
        value
        for cpu_dir in cpu_dirs
        if (value := _read_positive_int(cpu_dir / "cpufreq" / "cpuinfo_max_freq")) is not None
    ]
    if freqs:
        total = len(freqs)
        clusters = _group_frequency_clusters(freqs)
        if len(clusters) >= 3:
            # 三簇及以上（1+3+4、1+5+2、1+3+2+2）：去掉最低频小核簇，合并超大核+大核
            perf_cores = sum(count for _, count in clusters[:-1])
            threads = max(2, min(cap, perf_cores, total)) if total >= 2 else 1
            return threads, f"cpufreq(clusters={len(clusters)}, perf={perf_cores}/{total})"
        if len(clusters) == 2:
            high_freq, high_count = clusters[0]
            low_freq, _ = clusters[1]
            if low_freq / float(high_freq) >= _ALL_BIG_FREQ_RATIO and low_freq >= _ALL_BIG_MIN_FREQ_KHZ:
                threads = max(2, min(cap, total)) if total >= 2 else 1
                return threads, f"cpufreq(all_big_2cluster={total}, freq={low_freq}..{high_freq})"
            threads = max(2, min(cap, high_count, total)) if total >= 2 else 1
            return threads, f"cpufreq(2cluster_big={high_count}/{total}, freq={low_freq}..{high_freq})"
        threads = max(1, min(cap, total))
        return threads, f"cpufreq(homogeneous={total}, freq={clusters[0][0]})"

    # 3. 无 sysfs 信息时，回退到 ncnn 大核数或 os.cpu_count()
    if ncnn_module is not None:
        getter = getattr(ncnn_module, "get_physical_big_cpu_count", None) or getattr(ncnn_module, "get_big_cpu_count", None)
        if callable(getter):
            try:
                ncnn_big = int(getter())
                if ncnn_big > 0:
                    threads = max(1, min(cap, ncnn_big))
                    return threads, f"ncnn_big_cpu({ncnn_big})"
            except Exception:
                pass

    fallback_total = detected_total if detected_total > 0 else 2
    threads = max(1, min(cap, fallback_total))
    return threads, f"cpu_count({fallback_total})"


def select_android_ocr_threads(
    cpu_count: Optional[int] = None,
    *,
    sysfs_root: str | Path = "/sys/devices/system/cpu",
    ncnn_module: Any = None,
    max_threads: int = DEFAULT_ANDROID_MAX_OCR_THREADS,
) -> int:
    """返回 Android OCR 推荐线程数（参见 resolve_android_ocr_threads）。"""
    threads, _ = resolve_android_ocr_threads(
        cpu_count=cpu_count,
        sysfs_root=sysfs_root,
        ncnn_module=ncnn_module,
        max_threads=max_threads,
    )
    return threads


class NcnnProbeGuard:
    """首启原生崩溃守卫：防止极少数异常 ROM/指令集在 dlopen 或首帧推理时 SIGILL 导致无限闪退。

    状态机（按 probe_key 隔离，App 升级或模型变更自动重新探测）：
    - 未记录：写入 ``probing`` 并 fsync → 完成导入、加载与微型张量验真后写入 ``verified``；
    - 已是 ``verified``：零额外开销直接放行；
    - 仍是 ``probing``（说明上次在加载/首帧时发生原生进程崩溃）或已是 ``blocked``：
      直接跳过 NCNN，自动回退 ONNXRuntime(CPU)。
    """

    def __init__(self, path: str | Path, probe_key: str):
        self.path = Path(path)
        self.probe_key = str(probe_key)

    def _read_state(self) -> Optional[Dict[str, Any]]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write_state(self, status: str, reason: Optional[str] = None) -> None:
        payload: Dict[str, Any] = {"key": self.probe_key, "status": status}
        if reason:
            payload["reason"] = reason[:240]
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        with tmp.open("wb") as handle:
            handle.write(raw)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, self.path)

    def check(self) -> Tuple[bool, Optional[str]]:
        """返回 ``(allow_ncnn, block_reason)``。"""
        state = self._read_state()
        if not state or state.get("key") != self.probe_key:
            return True, None
        status = state.get("status")
        if status == "verified":
            return True, None
        if status == "probing":
            reason = "上次初始化 NCNN 时发生意外进程中断，已自动回退 ONNXRuntime(CPU)"
            try:
                self._write_state("blocked", "previous_native_crash")
            except OSError:
                pass
            return False, reason
        if status == "blocked":
            detail = state.get("reason") or "blocked"
            return False, f"当前版本已标记跳过 NCNN（{detail}），使用 ONNXRuntime(CPU)"
        return True, None

    def is_verified(self) -> bool:
        state = self._read_state()
        return bool(state and state.get("key") == self.probe_key and state.get("status") == "verified")

    def begin_probe(self) -> None:
        if not self.is_verified():
            try:
                self._write_state("probing")
            except OSError:
                pass

    def mark_verified(self) -> None:
        if not self.is_verified():
            try:
                self._write_state("verified")
            except OSError:
                pass

    def mark_python_failure(self, reason: str) -> None:
        """Python 异常不会留脏 probing 标记（避免误判为原生崩溃），按可重试处理。"""
        state = self._read_state()
        if state and state.get("key") == self.probe_key and state.get("status") == "probing":
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass


class NcnnInferSession:
    """兼容 RapidOCR ``InferSession`` 协议的纯 CPU FP32 NCNN 推理会话。"""

    def __init__(
        self,
        param_path: str | Path,
        bin_path: str | Path,
        *,
        num_threads: int = 4,
        input_name: str = "in0",
        output_name: str = "out0",
        expected_ndim: int = 4,
        ncnn_module: Any = None,
    ):
        self.net = None
        self._blob_allocator = None
        self._workspace_allocator = None
        self.param_path = Path(param_path)
        self.bin_path = Path(bin_path)
        if not self.param_path.is_file():
            raise NcnnRuntimeError(f"缺少 NCNN 模型结构文件：{self.param_path}")
        if not self.bin_path.is_file():
            raise NcnnRuntimeError(f"缺少 NCNN 模型权重文件：{self.bin_path}")

        if ncnn_module is None:
            try:
                import ncnn as ncnn_module  # type: ignore[import-not-found]
            except Exception as error:
                raise NcnnRuntimeError(f"无法导入 ncnn 模块：{error}") from error

        self._ncnn = ncnn_module
        self.input_name = input_name
        self.output_name = output_name
        self.expected_ndim = expected_ndim
        self.num_threads = max(1, int(num_threads))
        self._clear_pool_after_call = (expected_ndim == 4)

        net = self._ncnn.Net()
        # 显式锁定纯 CPU FP32：NCNN 20261020 默认开启 use_fp16_packed/storage/arithmetic，
        # 在 ARMv8.2+ 旗舰机与 x86_64 上会触发半精度存储/运算（x86_64 慢 2x 且存在 #891 风险）；
        # 同时禁止 Vulkan（移动端旧 GPU 易 DEVICE_LOST 且会与游戏抢占 GPU）和 BF16（Rec 掉点）。
        net.opt.num_threads = self.num_threads
        net.opt.use_vulkan_compute = False
        net.opt.use_fp16_packed = False
        net.opt.use_fp16_storage = False
        net.opt.use_fp16_arithmetic = False
        net.opt.use_bf16_storage = False
        net.opt.lightmode = True

        # 显式托管 blob/workspace 内存池并保持 0.75 复用阈值（兼顾同尺寸复用与避免小张量占住超大 slab），
        # Det 每次推理后立即回收，避免 1080p 整屏 Det 结束后常驻 ~800MB 中间缓冲池导致低内存安卓机被 lmkd 杀进程。
        unlocked_cls = getattr(self._ncnn, "UnlockedPoolAllocator", None)
        pool_cls = getattr(self._ncnn, "PoolAllocator", None)
        if callable(unlocked_cls) and callable(pool_cls):
            blob_alloc = unlocked_cls()
            ws_alloc = pool_cls()
            if hasattr(blob_alloc, "set_size_compare_ratio"):
                blob_alloc.set_size_compare_ratio(0.75)
            if hasattr(ws_alloc, "set_size_compare_ratio"):
                ws_alloc.set_size_compare_ratio(0.75)
            net.opt.blob_allocator = blob_alloc
            net.opt.workspace_allocator = ws_alloc
            self._blob_allocator = blob_alloc
            self._workspace_allocator = ws_alloc

        ret_param = net.load_param(str(self.param_path))
        if ret_param != 0:
            self._release_allocators()
            raise NcnnRuntimeError(f"加载 NCNN param 失败（ret={ret_param}）：{self.param_path.name}")
        ret_model = net.load_model(str(self.bin_path))
        if ret_model != 0:
            net.clear()
            del net
            self._release_allocators()
            raise NcnnRuntimeError(f"加载 NCNN bin 失败（ret={ret_model}）：{self.bin_path.name}")
        self.net = net

    def _clear_allocators(self) -> None:
        if self._blob_allocator is not None:
            try:
                self._blob_allocator.clear()
            except Exception:
                pass
        if self._workspace_allocator is not None:
            try:
                self._workspace_allocator.clear()
            except Exception:
                pass

    def _release_allocators(self) -> None:
        self._clear_allocators()
        self._blob_allocator = None
        self._workspace_allocator = None

    def _run_one(self, sample_chw: np.ndarray) -> np.ndarray:
        # 保持连续 float32 缓冲区存活并 clone 到 NCNN 对齐内存，防止非拥有视图悬空指针。
        buf = np.ascontiguousarray(sample_chw, dtype=np.float32)
        width = int(buf.shape[2]) if buf.ndim >= 3 else 0
        mat_in = self._ncnn.Mat(buf).clone()
        try:
            with self.net.create_extractor() as extractor:
                ret_in = extractor.input(self.input_name, mat_in)
                if ret_in not in (0, None):
                    raise NcnnRuntimeError(f"NCNN input({self.input_name}) 失败：ret={ret_in}")
                ret_out, mat_out = extractor.extract(self.output_name)
                if ret_out != 0:
                    raise NcnnRuntimeError(f"NCNN extract({self.output_name}) 失败：ret={ret_out}")
                out = np.array(mat_out, copy=True)
                del mat_out
        finally:
            del mat_in, buf
            if self._clear_pool_after_call or width > 640:
                self._clear_allocators()

        if self.expected_ndim == 4:
            if out.ndim == 2:
                return out[np.newaxis, np.newaxis, :, :]
            if out.ndim == 3:
                return out[np.newaxis, :, :, :]
            if out.ndim == 4:
                return out
        elif self.expected_ndim == 3:
            if out.ndim == 2:
                return out[np.newaxis, :, :]
            if out.ndim == 3:
                return out
        raise NcnnRuntimeError(
            f"NCNN 输出维度不符合预期：got {out.shape}，expected {self.expected_ndim}D"
        )

    def __call__(self, input_content: np.ndarray) -> np.ndarray:
        if self.net is None:
            raise NcnnRuntimeError("NCNN 推理会话已释放")
        if input_content is None or getattr(input_content, "ndim", 0) != 4 or input_content.shape[0] <= 0:
            raise NcnnRuntimeError(
                f"NCNN 输入张量形状无效：{getattr(input_content, 'shape', None)}"
            )
        try:
            batch = input_content.shape[0]
            if batch == 1:
                return self._run_one(input_content[0])
            outputs = [self._run_one(input_content[i]) for i in range(batch)]
            return np.concatenate(outputs, axis=0)
        except NcnnRuntimeError:
            raise
        except Exception as error:
            raise NcnnRuntimeError(f"NCNN 推理异常：{error}") from error

    def have_key(self, key: str = "character") -> bool:
        return False

    def get_character_list(self, key: str = "character") -> List[str]:
        return []

    def close(self) -> None:
        # 必须先销毁 Net 再释放外部 Allocator，防止 NCNN C++ 析构报错 abort。
        net = getattr(self, "net", None)
        self.net = None
        if net is not None:
            try:
                net.clear()
            except Exception:
                pass
            del net
        self._release_allocators()

    def __del__(self) -> None:
        self.close()


def build_ncnn_rapidocr(
    params: Dict[str, Any],
    ncnn_config: Dict[str, Any],
    *,
    ncnn_module: Any = None,
):
    """构建复用 RapidOCR 全部前后处理与解码管线的 NCNN 版 RapidOCR 实例。

    - 复用 RapidOCR 的 ``DetPreProcess``、``DBPostProcess``、``CTCLabelDecode`` 与 ``RapidOCR`` 主流程；
    - ``Global.use_cls=False`` 时不加载方向分类模型，常规路径零 ``onnxruntime`` 导入；
    - 固定 ``Rec.rec_batch_num=1``（保留 ``min_w=320``），消除跨行补零浪费同时保持 100% 文本精度。
    """
    from rapidocr.cal_rec_boxes import CalRecBoxes
    from rapidocr.ch_ppocr_det.main import TextDetector
    from rapidocr.ch_ppocr_det.utils import DBPostProcess
    from rapidocr.ch_ppocr_rec.main import TextRecognizer
    from rapidocr.ch_ppocr_rec.utils import CTCLabelDecode
    from rapidocr.main import DEFAULT_CFG_PATH, RapidOCR, root_dir
    from rapidocr.utils.load_image import LoadImage
    from rapidocr.utils.log import logger as rapid_logger
    from rapidocr.utils.parse_parameters import ParseParams

    cfg = ParseParams.load(DEFAULT_CFG_PATH)
    effective_params = dict(params or {})
    # 屏蔽掉 RapidOCR 参数里与 NCNN 无关的 ORT 路径/引擎覆盖，只保留 Global/Det/Rec 通用参数。
    effective_params["Rec.rec_batch_num"] = 1
    cfg = ParseParams.update_batch(cfg, effective_params)
    if cfg.Global.model_root_dir is None:
        cfg.Global.model_root_dir = root_dir / "models"

    rapid_logger.setLevel(cfg.Global.log_level.upper())

    if cfg.Global.use_cls:
        raise NcnnRuntimeError("NCNN 推理后端暂不支持启用方向分类器（Global.use_cls=True）")

    num_threads = int(ncnn_config.get("num_threads") or select_android_ocr_threads(ncnn_module=ncnn_module))
    rec_keys_path = Path(ncnn_config["rec_keys_path"])
    if not rec_keys_path.is_file():
        raise NcnnRuntimeError(f"缺少 PP-OCR 字符字典：{rec_keys_path}")

    det_session = NcnnInferSession(
        ncnn_config["det_param"],
        ncnn_config["det_bin"],
        num_threads=num_threads,
        expected_ndim=4,
        ncnn_module=ncnn_module,
    )
    try:
        rec_session = NcnnInferSession(
            ncnn_config["rec_param"],
            ncnn_config["rec_bin"],
            num_threads=num_threads,
            expected_ndim=3,
            ncnn_module=ncnn_module,
        )
    except Exception:
        det_session.close()
        raise

    class _NcnnRapidOCR(RapidOCR):
        def __init__(self):
            self.text_score = cfg.Global.text_score
            self.min_height = cfg.Global.min_height
            self.width_height_ratio = cfg.Global.width_height_ratio

            self.use_det = cfg.Global.use_det
            det = TextDetector.__new__(TextDetector)
            det.limit_side_len = cfg.Det.get("limit_side_len")
            det.limit_type = cfg.Det.get("limit_type")
            det.mean = cfg.Det.get("mean")
            det.std = cfg.Det.get("std")
            det.preprocess_op = None
            det.postprocess_op = DBPostProcess(
                thresh=cfg.Det.get("thresh", 0.3),
                box_thresh=cfg.Det.get("box_thresh", 0.5),
                max_candidates=cfg.Det.get("max_candidates", 1000),
                unclip_ratio=cfg.Det.get("unclip_ratio", 1.6),
                use_dilation=cfg.Det.get("use_dilation", True),
                score_mode=cfg.Det.get("score_mode", "fast"),
            )
            det.session = det_session
            self.text_det = det

            self.use_cls = False
            self.text_cls = None

            self.use_rec = cfg.Global.use_rec
            cfg.Rec.font_path = cfg.Global.font_path
            cfg.Rec.model_root_dir = cfg.Global.model_root_dir
            rec = TextRecognizer.__new__(TextRecognizer)
            rec.session = rec_session
            rec.postprocess_op = CTCLabelDecode(character=None, character_path=rec_keys_path)
            rec.rec_batch_num = 1
            rec.rec_image_shape = cfg.Rec["rec_img_shape"]
            rec.cfg = cfg.Rec
            self.text_rec = rec

            self.load_img = LoadImage()
            self.max_side_len = cfg.Global.max_side_len
            self.min_side_len = cfg.Global.min_side_len
            self.cal_rec_boxes = CalRecBoxes()
            self.return_word_box = cfg.Global.return_word_box
            self.return_single_char_box = cfg.Global.return_single_char_box
            self.cfg = cfg
            self.num_threads = num_threads

        def warmup_and_verify(self) -> None:
            det_out = self.text_det.session(np.zeros((1, 3, 64, 64), dtype=np.float32))
            if det_out.shape != (1, 1, 64, 64) or not np.isfinite(det_out).all():
                raise NcnnRuntimeError(f"NCNN Det 自检异常：shape={det_out.shape}")
            rec_out = self.text_rec.session(np.zeros((1, 3, 48, 64), dtype=np.float32))
            vocab_size = len(self.text_rec.postprocess_op.character)
            if rec_out.ndim != 3 or rec_out.shape[0] != 1 or rec_out.shape[2] != vocab_size or not np.isfinite(rec_out).all():
                raise NcnnRuntimeError(f"NCNN Rec 自检异常：shape={rec_out.shape}，vocab={vocab_size}")

        def close(self) -> None:
            self.text_det.session.close()
            self.text_rec.session.close()

    return _NcnnRapidOCR()
