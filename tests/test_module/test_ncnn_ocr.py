"""Android NCNN OCR 推理引擎、大小核线程策略、原生崩溃守卫与 ORT 降级单元测试。"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from zipfile import ZipFile

import numpy as np
import pytest

from module.ocr.ncnn_engine import (
    NcnnInferSession,
    NcnnProbeGuard,
    NcnnRuntimeError,
    resolve_android_ocr_threads,
    select_android_ocr_threads,
)
from module.ocr.ocr import OCR, OCR_MODE_NCNN_CPU, OCR_MODE_ONNX_CPU


ROOT = Path(__file__).resolve().parents[2]


def _make_sysfs(tmp_path: Path, *, capacities=None, freqs=None) -> Path:
    root = tmp_path / "cpu"
    root.mkdir(parents=True, exist_ok=True)
    count = len(capacities) if capacities is not None else len(freqs or [])
    for idx in range(count):
        cpu_dir = root / f"cpu{idx}"
        cpu_dir.mkdir()
        if capacities is not None and capacities[idx] is not None:
            (cpu_dir / "cpu_capacity").write_text(f"{capacities[idx]}\n", encoding="ascii")
        if freqs is not None and freqs[idx] is not None:
            cpufreq = cpu_dir / "cpufreq"
            cpufreq.mkdir()
            (cpufreq / "cpuinfo_max_freq").write_text(f"{freqs[idx]}\n", encoding="ascii")
    return root


class TestAndroidThreadSelection:
    def test_sd660_4_plus_4_via_cpu_capacity(self, tmp_path):
        root = _make_sysfs(tmp_path, capacities=[534, 534, 534, 534, 1024, 1024, 1024, 1024])
        threads, detail = resolve_android_ocr_threads(sysfs_root=root)
        assert threads == 4
        assert "cpu_capacity" in detail

    def test_budget_2_plus_6_avoids_little_core_stragglers(self, tmp_path):
        # 2×A76 + 6×A55：只应开 2 线程，避免拖到小核导致 OpenMP 栅栏降速
        root_cap = _make_sysfs(tmp_path / "cap", capacities=[350] * 6 + [1024] * 2)
        assert select_android_ocr_threads(sysfs_root=root_cap) == 2

        root_freq = _make_sysfs(tmp_path / "freq", freqs=[1800000] * 6 + [2200000] * 2)
        assert select_android_ocr_threads(sysfs_root=root_freq) == 2

    def test_sd870_tri_cluster_fixes_ncnn_single_big_core_bug(self, tmp_path):
        # 骁龙 870: 4×1.80 + 3×2.42 + 1×3.19，ncnn 默认 (min+max)/2=2.495 会误判为 1 大核
        root = _make_sysfs(tmp_path, freqs=[1804800] * 4 + [2419200] * 3 + [3187200])
        threads, detail = resolve_android_ocr_threads(sysfs_root=root)
        assert threads == 4
        assert "clusters=3" in detail

    def test_sd8_gen3_clamped_to_max_threads(self, tmp_path):
        root = _make_sysfs(tmp_path, freqs=[2270000] * 2 + [2960000] * 2 + [3150000] * 3 + [3300000])
        assert select_android_ocr_threads(sysfs_root=root) == 4

    def test_sd8_elite_all_big_2_plus_6_uses_4_threads(self, tmp_path):
        # 2×4.32 GHz + 6×3.53 GHz：两簇都是大核，不应只开 2 线程
        root = _make_sysfs(tmp_path, freqs=[3530000] * 6 + [4320000] * 2)
        threads, detail = resolve_android_ocr_threads(sysfs_root=root)
        assert threads == 4
        assert "all_big_2cluster" in detail

    def test_mumu_emulator_4_homogeneous_vcpus(self, tmp_path):
        root = _make_sysfs(tmp_path, freqs=[3200000] * 4)
        assert select_android_ocr_threads(sysfs_root=root) == 4

    def test_high_core_emulator_clamped_to_4(self, tmp_path):
        root = _make_sysfs(tmp_path, freqs=[3000000] * 12)
        assert select_android_ocr_threads(sysfs_root=root) == 4

    def test_missing_sysfs_falls_back_to_ncnn_then_cpu_count(self, tmp_path):
        missing = tmp_path / "no-such-dir"
        fake_ncnn = SimpleNamespace(get_physical_big_cpu_count=lambda: 3)
        assert select_android_ocr_threads(sysfs_root=missing, ncnn_module=fake_ncnn) == 3
        assert select_android_ocr_threads(cpu_count=2, sysfs_root=missing) == 2
        assert select_android_ocr_threads(cpu_count=1, sysfs_root=missing) == 1


class TestNcnnProbeGuard:
    def test_verified_lifecycle(self, tmp_path):
        guard = NcnnProbeGuard(tmp_path / "probe.json", "v1:arm64:abc")
        assert guard.check() == (True, None)
        assert guard.is_verified() is False

        guard.begin_probe()
        assert guard.is_verified() is False
        guard.mark_verified()
        assert guard.is_verified() is True
        assert guard.check() == (True, None)

    def test_stale_probing_blocks_after_native_crash_and_resets_on_upgrade(self, tmp_path):
        probe_file = tmp_path / "probe.json"
        first = NcnnProbeGuard(probe_file, "v1:arm64:abc")
        first.begin_probe()
        # 模拟进程在 import ncnn 或首帧推理时 SIGILL 崩溃，未调用 mark_verified()

        second = NcnnProbeGuard(probe_file, "v1:arm64:abc")
        allowed, reason = second.check()
        assert allowed is False
        assert "进程中断" in reason

        third = NcnnProbeGuard(probe_file, "v1:arm64:abc")
        allowed3, reason3 = third.check()
        assert allowed3 is False
        assert "跳过 NCNN" in reason3

        upgraded = NcnnProbeGuard(probe_file, "v2:arm64:def")
        assert upgraded.check() == (True, None)

    def test_python_failure_clears_probing_marker(self, tmp_path):
        probe_file = tmp_path / "probe.json"
        guard = NcnnProbeGuard(probe_file, "v1:arm64:abc")
        guard.begin_probe()
        guard.mark_python_failure("ImportError")
        assert guard.check() == (True, None)


class _FakeOpt:
    def __init__(self):
        self.num_threads = 0
        self.use_vulkan_compute = True
        self.use_fp16_packed = True
        self.use_fp16_storage = True
        self.use_fp16_arithmetic = True
        self.use_bf16_storage = True
        self.lightmode = False


class _FakeMat:
    def __init__(self, arr):
        self.arr = arr
        self.cloned = False

    def clone(self):
        copy = _FakeMat(np.array(self.arr, copy=True))
        copy.cloned = True
        return copy

    def __array__(self, dtype=None, copy=None):
        return np.array(self.arr, dtype=dtype, copy=bool(copy) if copy is not None else False)


class _FakeExtractor:
    def __init__(self, output_fn):
        self._output_fn = output_fn
        self.inputs = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def input(self, name, mat):
        assert mat.cloned is True, "必须传入 clone() 后的对齐 Mat，避免悬空指针"
        self.inputs[name] = mat
        return 0

    def extract(self, name):
        return self._output_fn(self.inputs["in0"].arr, name)


class _FakeNet:
    def __init__(self, output_fn, *, param_rc=0, model_rc=0):
        self.opt = _FakeOpt()
        self._output_fn = output_fn
        self._param_rc = param_rc
        self._model_rc = model_rc
        self.cleared = False
        self.loaded = []

    def load_param(self, path):
        self.loaded.append(("param", path))
        return self._param_rc

    def load_model(self, path):
        self.loaded.append(("model", path))
        return self._model_rc

    def create_extractor(self):
        return _FakeExtractor(self._output_fn)

    def clear(self):
        self.cleared = True


class TestNcnnInferSession:
    def test_locks_pure_cpu_fp32_and_normalizes_det_and_rec_shapes(self, tmp_path):
        param = tmp_path / "m.ncnn.param"
        bin_file = tmp_path / "m.ncnn.bin"
        param.write_bytes(b"7767517\n")
        bin_file.write_bytes(b"\x00")

        created_nets = []

        def make_fake_ncnn(output_fn):
            def net_factory():
                net = _FakeNet(output_fn)
                created_nets.append(net)
                return net
            return SimpleNamespace(Net=net_factory, Mat=_FakeMat)

        det_ncnn = make_fake_ncnn(lambda arr, name: (0, _FakeMat(np.ones((arr.shape[1], arr.shape[2]), dtype=np.float32))))
        det_sess = NcnnInferSession(param, bin_file, num_threads=3, expected_ndim=4, ncnn_module=det_ncnn)
        opt = created_nets[-1].opt
        assert opt.num_threads == 3
        assert opt.use_vulkan_compute is False
        assert opt.use_fp16_packed is False
        assert opt.use_fp16_storage is False
        assert opt.use_fp16_arithmetic is False
        assert opt.use_bf16_storage is False
        assert opt.lightmode is True

        det_out = det_sess(np.zeros((1, 3, 64, 96), dtype=np.float32))
        assert det_out.shape == (1, 1, 64, 96)
        det_sess.close()
        assert created_nets[-1].cleared is True

        rec_ncnn = make_fake_ncnn(lambda arr, name: (0, _FakeMat(np.zeros((8, 6625), dtype=np.float32))))
        rec_sess = NcnnInferSession(param, bin_file, num_threads=2, expected_ndim=3, ncnn_module=rec_ncnn)
        rec_out = rec_sess(np.zeros((2, 3, 48, 320), dtype=np.float32))
        assert rec_out.shape == (2, 8, 6625)
        assert rec_sess.have_key() is False
        assert rec_sess.get_character_list() == []

    def test_load_or_extract_failure_raises_ncnn_runtime_error(self, tmp_path):
        param = tmp_path / "m.ncnn.param"
        bin_file = tmp_path / "m.ncnn.bin"
        param.write_bytes(b"bad")
        bin_file.write_bytes(b"bad")

        bad_load = SimpleNamespace(Net=lambda: _FakeNet(lambda a, n: (0, None), model_rc=-1), Mat=_FakeMat)
        with pytest.raises(NcnnRuntimeError, match="bin"):
            NcnnInferSession(param, bin_file, ncnn_module=bad_load)

        bad_extract = SimpleNamespace(Net=lambda: _FakeNet(lambda a, n: (-1, None)), Mat=_FakeMat)
        sess = NcnnInferSession(param, bin_file, ncnn_module=bad_extract)
        with pytest.raises(NcnnRuntimeError, match="extract"):
            sess(np.zeros((1, 3, 32, 32), dtype=np.float32))

    def test_managed_pool_allocators_clear_after_det_and_close_in_safe_order(self, tmp_path):
        param = tmp_path / "m.ncnn.param"
        bin_file = tmp_path / "m.ncnn.bin"
        param.write_bytes(b"7767517\n")
        bin_file.write_bytes(b"\x00")

        events = []

        class _TrackingAlloc:
            def __init__(self, tag):
                self.tag = tag
                self.ratio = None
                self.clears = 0

            def set_size_compare_ratio(self, ratio):
                self.ratio = ratio

            def clear(self):
                self.clears += 1
                events.append(f"clear_{self.tag}")

        class _TrackingNet(_FakeNet):
            def clear(self):
                super().clear()
                events.append("clear_net")

        allocs = []

        def make_alloc(tag):
            def factory():
                a = _TrackingAlloc(tag)
                allocs.append(a)
                return a
            return factory

        det_ncnn = SimpleNamespace(
            Net=lambda: _TrackingNet(lambda arr, name: (0, _FakeMat(np.ones((arr.shape[1], arr.shape[2]), dtype=np.float32)))),
            Mat=_FakeMat,
            UnlockedPoolAllocator=make_alloc("blob"),
            PoolAllocator=make_alloc("ws"),
        )
        det_sess = NcnnInferSession(param, bin_file, expected_ndim=4, ncnn_module=det_ncnn)
        assert [a.ratio for a in allocs] == [0.75, 0.75]

        det_sess(np.zeros((1, 3, 64, 64), dtype=np.float32))
        assert [a.clears for a in allocs] == [1, 1]

        events.clear()
        det_sess.close()
        assert events == ["clear_net", "clear_blob", "clear_ws"]


class TestOcrNcnnIntegrationAndFallback:
    @pytest.fixture(autouse=True)
    def _isolate_global_ocr_hooks(self, monkeypatch):
        from importlib import import_module

        ocr_module = import_module("module.ocr.ocr")
        monkeypatch.setattr(OCR, "_disable_kleidiai_for_rapidocr", staticmethod(lambda: None))
        monkeypatch.setattr(ocr_module, "atexit", SimpleNamespace(register=Mock()))

    def _make_ocr(self):
        ocr = OCR(logger=MagicMock(), replacements=None)
        ocr._cfg = SimpleNamespace(
            ocr_gpu_acceleration="auto",
            get_value=lambda key, default=None: default,
            set_value=lambda key, value: None,
        )
        return ocr

    def test_ncnn_init_success_skips_lazy_ort_params(self, monkeypatch, tmp_path):
        import module.ocr.ncnn_engine as ncnn_engine

        fake_engine = SimpleNamespace(
            num_threads=4,
            warmup_and_verify=Mock(),
            close=Mock(),
            __call__=lambda img: SimpleNamespace(to_json=lambda: []),
        )
        monkeypatch.setattr(ncnn_engine, "build_ncnn_rapidocr", Mock(return_value=fake_engine))

        ocr = self._make_ocr()
        lazy_ort = Mock(side_effect=AssertionError("NCNN 成功时不应触发 ONNX 参数校验"))
        ncnn_cfg = {
            "det_param": "d.param",
            "det_bin": "d.bin",
            "rec_param": "r.param",
            "rec_bin": "r.bin",
            "rec_keys_path": "keys.txt",
            "num_threads": 4,
            "probe_path": str(tmp_path / "probe.json"),
            "probe_key": "v1:arm64:hash",
        }
        ocr.instance_ocr(runtime_params=lazy_ort, ncnn_config=ncnn_cfg)

        assert ocr._using_ncnn is True
        assert ocr._resolved_mode == OCR_MODE_NCNN_CPU
        fake_engine.warmup_and_verify.assert_called_once()
        lazy_ort.assert_not_called()

        ocr.exit_ocr()
        fake_engine.close.assert_called_once()
        assert ocr._using_ncnn is False

    def test_ncnn_init_failure_falls_back_to_ort(self, monkeypatch, tmp_path):
        import rapidocr
        import module.ocr.ncnn_engine as ncnn_engine

        monkeypatch.setattr(
            ncnn_engine,
            "build_ncnn_rapidocr",
            Mock(side_effect=NcnnRuntimeError("simulated missing wheel")),
        )
        fake_ort_engine = SimpleNamespace(name="ort")
        rapid_factory = Mock(return_value=fake_ort_engine)
        monkeypatch.setattr(rapidocr, "RapidOCR", rapid_factory)

        ocr = self._make_ocr()
        lazy_ort = Mock(return_value={"EngineConfig.onnxruntime.intra_op_num_threads": 4})
        ncnn_cfg = {
            "det_param": "d.param",
            "det_bin": "d.bin",
            "rec_param": "r.param",
            "rec_bin": "r.bin",
            "rec_keys_path": "keys.txt",
            "num_threads": 4,
            "probe_path": str(tmp_path / "probe.json"),
            "probe_key": "v1:arm64:hash",
        }
        ocr.instance_ocr(runtime_params=lazy_ort, ncnn_config=ncnn_cfg)

        assert ocr.ocr is fake_ort_engine
        assert ocr._using_ncnn is False
        assert ocr._ncnn_fallback is True
        assert ocr._resolved_mode == OCR_MODE_ONNX_CPU
        lazy_ort.assert_called_once()
        rapid_factory.assert_called_once()

    def test_ncnn_runtime_error_falls_back_to_ort_transparently(self, monkeypatch):
        import rapidocr
        import module.ocr.ncnn_engine as ncnn_engine

        class BrokenNcnn:
            num_threads = 4

            def warmup_and_verify(self):
                pass

            def close(self):
                pass

            def __call__(self, img):
                raise NcnnRuntimeError("runtime boom")

        class GoodOrt:
            def __call__(self, img):
                return SimpleNamespace(to_json=lambda: [{"box": [[0, 0], [10, 0], [10, 10], [0, 10]], "txt": "成功", "score": 0.99}])

        monkeypatch.setattr(ncnn_engine, "build_ncnn_rapidocr", Mock(return_value=BrokenNcnn()))
        monkeypatch.setattr(rapidocr, "RapidOCR", Mock(return_value=GoodOrt()))

        ocr = self._make_ocr()
        lazy_ort = Mock(return_value={"EngineConfig.onnxruntime.intra_op_num_threads": 4})
        ocr.instance_ocr(runtime_params=lazy_ort, ncnn_config={"num_threads": 4})
        assert ocr._using_ncnn is True

        result = ocr.run(np.zeros((100, 100, 3), dtype=np.uint8))
        assert result == [{"box": [[0, 0], [10, 0], [10, 10], [0, 10]], "txt": "成功", "score": 0.99}]
        assert ocr._using_ncnn is False
        assert ocr._ncnn_fallback is True
        assert ocr._resolved_mode == OCR_MODE_ONNX_CPU
        lazy_ort.assert_called_once()


def test_prepare_wheels_renames_ncnn_cpython_so(tmp_path):
    spec = importlib.util.spec_from_file_location("prepare_wheels_under_test", ROOT / "Android/app/prepare_wheels.py")
    prepare_wheels = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare_wheels)

    src = tmp_path / "ncnn-1.0.20261020-1-cp314-cp314-android_24_arm64_v8a.whl"
    dst = tmp_path / "out.whl"
    with ZipFile(src, "w") as wheel:
        wheel.writestr("ncnn/__init__.py", "from .ncnn import *\n")
        wheel.writestr("ncnn/ncnn.cpython-314.so", b"\x7fELFfake")
        wheel.writestr("ncnn-1.0.20261020.dist-info/RECORD", "")

    prepare_wheels.prepare(src, dst)
    with ZipFile(dst) as wheel:
        names = set(wheel.namelist())
        assert "ncnn/ncnn.so" in names
        assert "ncnn/ncnn.cpython-314.so" not in names
        record = wheel.read("ncnn-1.0.20261020.dist-info/RECORD").decode("utf-8")
        assert "ncnn/ncnn.so,sha256=" in record


def test_bundled_ncnn_models_match_android_task_sha256():
    spec = importlib.util.spec_from_file_location(
        "android_task_sha_check", ROOT / "Android/app/src/main/python/android_task.py"
    )
    android_task = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(android_task)

    model_dir = ROOT / "Android/app/src/main/ocr-models"
    for key, (filename, expected) in android_task._NCNN_MODELS.items():
        path = model_dir / filename
        android_task._verify_sha256(path, expected, f"NCNN 模型 {key}")
