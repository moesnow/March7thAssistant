import json
from importlib import import_module
from pathlib import Path

import pytest

from module.ocr.ocr import (
    OCR,
    OCR_MODE_CPU,
    OCR_MODE_ONNX_CPU,
    OCR_MODE_OPENVINO_CPU,
    OCR_SLOW_CONSECUTIVE_LIMIT,
    OCR_SLOW_THRESHOLD,
    OCR_WARMUP_HARD_LIMIT,
)


class TestOCRNormalizeMachine:
    def test_amd64_to_x86_64(self):
        ocr = OCR.__new__(OCR)
        # 需要 mock platform.machine()
        import platform
        original = platform.machine
        try:
            platform.machine = lambda: "AMD64"
            assert ocr._normalize_machine() == "x86_64"
        finally:
            platform.machine = original

    def test_x86_64_unchanged(self):
        ocr = OCR.__new__(OCR)
        import platform
        original = platform.machine
        try:
            platform.machine = lambda: "x86_64"
            assert ocr._normalize_machine() == "x86_64"
        finally:
            platform.machine = original

    def test_arm64(self):
        ocr = OCR.__new__(OCR)
        import platform
        original = platform.machine
        try:
            platform.machine = lambda: "arm64"
            assert ocr._normalize_machine() == "arm64"
        finally:
            platform.machine = original


class TestOCRVersionAtLeast:
    def test_higher_version(self):
        ocr = OCR.__new__(OCR)
        assert ocr._version_at_least("1.2.3", "1.0.0") is True

    def test_same_version(self):
        ocr = OCR.__new__(OCR)
        assert ocr._version_at_least("1.0.0", "1.0.0") is True

    def test_lower_version(self):
        ocr = OCR.__new__(OCR)
        assert ocr._version_at_least("0.9.0", "1.0.0") is False

    def test_major_version_diff(self):
        ocr = OCR.__new__(OCR)
        assert ocr._version_at_least("2.0.0", "1.9.9") is True


class TestOCRConvertFormat:
    def test_none_returns_false(self):
        ocr = OCR.__new__(OCR)
        assert ocr.convert_format(None) is False

    def test_valid_result(self):
        ocr = OCR.__new__(OCR)
        result = [
            {"box": [[0, 0], [10, 0], [10, 10], [0, 10]], "txt": "hello", "score": 0.99},
            {"box": [[20, 0], [30, 0], [30, 10], [20, 10]], "txt": "world", "score": 0.95},
        ]
        converted = ocr.convert_format(result)
        assert len(converted) == 2
        # convert_format returns [[box, (txt, score)], ...]
        assert converted[0][0] == [[0, 0], [10, 0], [10, 10], [0, 10]]
        assert converted[0][1] == ("hello", 0.99)
        assert converted[1][0] == [[20, 0], [30, 0], [30, 10], [20, 10]]
        assert converted[1][1] == ("world", 0.95)


class TestRecognitionOnly:
    def test_known_line_bypasses_detection_and_preserves_engine_settings(self):
        import numpy as np
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        pixels = np.zeros((34, 94, 3), dtype=np.uint8)
        engine = SimpleNamespace(
            use_det=True, text_score=0.8,
            load_img=MagicMock(return_value=pixels),
            recognize_txt=MagicMock(return_value=SimpleNamespace(
                txts=(" 6 ", "", "bad"), scores=(0.99, 0.99, 0.4))),
        )
        ocr = OCR.__new__(OCR)
        ocr.ocr = engine
        assert ocr._infer(pixels, True) == [{
            "box": [[0, 0], [94, 0], [94, 34], [0, 34]], "txt": "6", "score": 0.99,
        }]
        assert engine.use_det is True
        assert engine.recognize_txt.call_args.args[0][0] is pixels

    def test_normal_inference_still_uses_detection(self):
        from unittest.mock import MagicMock
        ocr = OCR.__new__(OCR)
        ocr.ocr = MagicMock()
        ocr.ocr.return_value.to_json.return_value = [{"txt": "正常文字"}]
        assert ocr._infer("image") == [{"txt": "正常文字"}]
        ocr.ocr.assert_called_once_with("image")
        ocr.ocr.recognize_txt.assert_not_called()

    def test_rapidocr_output_bypasses_to_json_and_releases_image(self, monkeypatch):
        import numpy as np
        from rapidocr.utils.output import RapidOCROutput

        output = RapidOCROutput(
            img=np.zeros((16, 16, 3), dtype=np.uint8),
            boxes=np.array([[[0, 0], [10, 0], [10, 10], [0, 10]]]),
            txts=("开拓力",),
            scores=(0.98,),
        )
        empty = RapidOCROutput(img=np.zeros((8, 8, 3), dtype=np.uint8))

        def fail_to_json(self):
            raise AssertionError("RapidOCROutput 不应再调用 to_json()")

        monkeypatch.setattr(RapidOCROutput, "to_json", fail_to_json)

        ocr = OCR.__new__(OCR)
        ocr.ocr = lambda _img: output
        assert ocr._infer("image") == [{
            "box": [[0, 0], [10, 0], [10, 10], [0, 10]],
            "txt": "开拓力",
            "score": 0.98,
        }]
        assert output.img is None
        assert output.boxes is None

        ocr.ocr = lambda _img: empty
        assert ocr._infer("image") is None
        assert empty.img is None
        assert empty.boxes is None

    def test_recognition_only_keeps_existing_cpu_fallback(self):
        from unittest.mock import MagicMock

        class ONNXRuntimeError(RuntimeError):
            pass

        ocr = TestRunSlowDegradeStateMachine()._create_running_ocr()
        expected = [{"box": [[0, 0], [10, 0], [10, 10], [0, 10]], "txt": "6", "score": 0.99}]
        ocr._infer = MagicMock(side_effect=[ONNXRuntimeError("failed"), expected])
        assert ocr.run(ocr.img, recognition_only=True) == expected
        assert ocr._infer.call_count == 2
        assert all(call.args[1] is True for call in ocr._infer.call_args_list)
        assert ocr._use_dml is False


class TestOCRReplaceStrings:
    def _create_ocr_with_mock_logger(self):
        from unittest.mock import MagicMock
        ocr = OCR.__new__(OCR)
        ocr.logger = MagicMock()
        ocr.replacements = None
        return ocr

    def test_none_returns_none(self):
        ocr = self._create_ocr_with_mock_logger()
        assert ocr.replace_strings(None) is None

    def test_empty_returns_empty(self):
        ocr = self._create_ocr_with_mock_logger()
        assert ocr.replace_strings([]) == []

    def test_no_replacements(self):
        ocr = self._create_ocr_with_mock_logger()
        results = [{"txt": "hello", "score": 0.99}]
        assert ocr.replace_strings(results) == results

    def test_direct_replacement(self):
        ocr = self._create_ocr_with_mock_logger()
        ocr.replacements = {"direct": {"hello": "world"}, "conditional": {}}
        results = [{"txt": "hello", "score": 0.99}]
        replaced = ocr.replace_strings(results)
        assert replaced[0]["txt"] == "world"

    def test_currency_wars_name_replacement_is_stable_with_a_shop_price(self):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        rows = [{"txt": name} for name in ("刻律德拉1", "刻律德1", "刻律德菈1", "刻律德拉", "刻律德菈")]
        expected = ["刻律德菈1", "刻律德菈1", "刻律德菈1", "刻律德菈", "刻律德菈"]
        assert [row["txt"] for row in ocr.replace_strings(rows)] == expected
        assert [row["txt"] for row in ocr.replace_strings(rows)] == expected

    def test_replacements_preserve_all_configured_instance_names(self):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config"
        ocr.replacements = json.loads((config / "ocr_replacements.json").read_text(encoding="utf-8"))
        instances = json.loads((config / "instance_names.json").read_text(encoding="utf-8"))
        names = [name for group in instances.values() for name in group if name != "无"]
        rows = [{"txt": name} for name in names]
        assert [row["txt"] for row in ocr.replace_strings(rows)] == names
        assert [row["txt"] for row in ocr.replace_strings(rows)] == names

    @pytest.mark.parametrize("location,suffix", [
        ("纷争荒墟", "悬锋城"),
        ("白日梦", "酒店-梦境"),
        ("世界尽头", "酒馆"),
        ("辉痕圣林", "神悟树庭"),
        ("葬忆彼岸", "时光归墟"),
    ])
    @pytest.mark.parametrize("opening,closing", [
        ("", ""), ("「", ""), ("", "」"), ("「", "」"),
        ("『", "』"), ("“", "”"), ('"', '"'), ("'", "'"),
        ("「", "，"), ("", "："), ("“", ","),
    ])
    def test_partial_name_affixes_are_consumed_once(self, location, suffix, opening, closing):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        rows = [{"txt": f"{opening}{location}{closing}{suffix}"}]
        expected = f"「{location}」{suffix}"
        assert ocr.replace_strings(rows)[0]["txt"] == expected
        assert ocr.replace_strings(rows)[0]["txt"] == expected

    @pytest.mark.parametrize("text,expected", [
        ("雷涌之径", "雳涌之径"), ("涌之径", "雳涌之径"),
        ("翼风之形", "巽风之形"), ("风之形", "巽风之形"),
        ("煜目之形", "烬日之形"), ("目之形", "烬日之形"),
        ("苏乐达热砂海选会场", "苏乐达™热砂海选会场"),
        ("苏乐达TM热砂海选会场", "苏乐达™热砂海选会场"),
        ("「白日梦酒店—梦境", "「白日梦」酒店-梦境"),
        ("「纷争荒墟」悬锋", "「纷争荒墟」悬锋城"),
        ("刻律德菈1 刻律德1", "刻律德菈1 刻律德菈1"),
    ])
    def test_short_stems_and_existing_affixes_are_idempotent(self, text, expected):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        rows = [{"txt": text}]
        assert ocr.replace_strings(rows)[0]["txt"] == expected
        assert ocr.replace_strings(rows)[0]["txt"] == expected

    def test_every_configured_replacement_reaches_a_fixed_point(self):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        rows = [{"txt": text} for group in ocr.replacements.values() for text in group]
        first = [row["txt"] for row in ocr.replace_strings(rows)]
        assert [row["txt"] for row in ocr.replace_strings(rows)] == first

    def test_calyx_name_corrections_restore_missing_quotes_once(self):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        for location, suffix in (("世界尽头", "酒馆"), ("葬忆彼岸", "时光归墟"), ("辉痕圣林", "神悟树庭")):
            aliases = (location, f"{location}{suffix}", f"{location}」{suffix}", f"「{location}{suffix}")
            rows = [{"txt": alias} for alias in aliases]
            expected = [f"「{location}」{suffix}"] * len(rows)
            assert [row["txt"] for row in ocr.replace_strings(rows)] == expected
            assert [row["txt"] for row in ocr.replace_strings(rows)] == expected

    def test_calyx_venue_restores_partial_trademark(self):
        ocr = self._create_ocr_with_mock_logger()
        config = Path(__file__).resolve().parents[2] / "assets/config/ocr_replacements.json"
        ocr.replacements = json.loads(config.read_text(encoding="utf-8"))
        rows = [{"txt": "苏乐达T热砂海选会场"}]
        assert ocr.replace_strings(rows)[0]["txt"] == "苏乐达™热砂海选会场"

    def test_conditional_regexes_are_cached_and_recompiled_on_change(self, monkeypatch):
        ocr_module = import_module("module.ocr.ocr")
        compile_calls = 0
        original_compile = ocr_module._compile_conditional_replacements

        def spy_compile(conditional):
            nonlocal compile_calls
            compile_calls += 1
            return original_compile(conditional)

        monkeypatch.setattr(ocr_module, "_compile_conditional_replacements", spy_compile)

        ocr = self._create_ocr_with_mock_logger()
        ocr.replacements = {"direct": {}, "conditional": {"世界尽头": "「世界尽头」酒馆"}}

        assert ocr.replace_strings([{"txt": "世界尽头酒馆"}])[0]["txt"] == "「世界尽头」酒馆"
        assert ocr.replace_strings([{"txt": "世界尽头"}])[0]["txt"] == "「世界尽头」酒馆"
        assert compile_calls == 1

        # 原地修改规则后自动重新编译。
        ocr.replacements["conditional"]["世界尽头"] = "「世界尽头」酒吧"
        assert ocr.replace_strings([{"txt": "世界尽头"}])[0]["txt"] == "「世界尽头」酒吧"
        assert compile_calls == 2


class TestDisableOpenVINOTelemetry:
    def test_disable_openvino_telemetry_does_not_create_consent_files(self, monkeypatch, tmp_path):
        from unittest.mock import MagicMock
        from openvino_telemetry.utils.opt_in_checker import ConsentCheckResult, OptInChecker

        original_check = OptInChecker.check
        original_create_or_check_consent_dir = OptInChecker.create_or_check_consent_dir
        original_update_result = OptInChecker.update_result
        had_flag = hasattr(OptInChecker, "_march7th_telemetry_disabled")
        original_flag = getattr(OptInChecker, "_march7th_telemetry_disabled", None)

        monkeypatch.setenv("HOME", str(tmp_path))
        ocr = OCR.__new__(OCR)
        ocr.logger = MagicMock()

        try:
            ocr._disable_openvino_telemetry()

            intel_dir = tmp_path / "intel"
            assert not intel_dir.exists()

            checker = OptInChecker()
            assert checker.check(enable_opt_in_dialog=False) == ConsentCheckResult.DECLINED
            assert checker.create_or_check_consent_dir() is False
            assert checker.update_result(ConsentCheckResult.DECLINED) is False
            assert not intel_dir.exists()
        finally:
            OptInChecker.check = original_check
            OptInChecker.create_or_check_consent_dir = original_create_or_check_consent_dir
            OptInChecker.update_result = original_update_result
            if had_flag:
                OptInChecker._march7th_telemetry_disabled = original_flag
            elif hasattr(OptInChecker, "_march7th_telemetry_disabled"):
                delattr(OptInChecker, "_march7th_telemetry_disabled")


@pytest.fixture
def isolated_ort_session(monkeypatch):
    from rapidocr.inference_engine import onnxruntime

    original_init = getattr(
        onnxruntime.OrtInferSession,
        "_march7th_original_init_sess_opts",
        onnxruntime.OrtInferSession._init_sess_opts,
    )

    class IsolatedSession(onnxruntime.OrtInferSession):
        _init_sess_opts = staticmethod(original_init)
        _march7th_kleidiai_disabled = False

    monkeypatch.setattr(onnxruntime, "OrtInferSession", IsolatedSession)
    return IsolatedSession


def test_kleidiai_workaround_preserves_rapidocr_session_options(isolated_ort_session):
    from omegaconf import OmegaConf
    from rapidocr import EngineType
    from rapidocr.inference_engine.base import get_engine

    OCR._disable_kleidiai_for_rapidocr()
    factory = get_engine(EngineType.ONNXRUNTIME)._init_sess_opts
    OCR._disable_kleidiai_for_rapidocr()
    assert isolated_ort_session._init_sess_opts is factory
    options = factory(OmegaConf.create({"enable_cpu_mem_arena": False, "inter_op_num_threads": 1}))
    assert options.get_session_config_entry("mlas.disable_kleidiai") == "1"
    assert options.enable_cpu_mem_arena is False
    assert options.inter_op_num_threads == 1


class _FakeConfig:
    """最小配置桩：仅实现 OCR 用到的 get_value / set_value。"""

    def __init__(self, values=None):
        self.values = dict(values or {})

    def get_value(self, key, default=None):
        return self.values.get(key, default)

    def set_value(self, key, value):
        self.values[key] = value


def _create_ocr_for_internal_tests(config_values=None):
    from unittest.mock import MagicMock
    ocr = OCR(logger=MagicMock())
    ocr._cfg = _FakeConfig(config_values)
    return ocr


@pytest.fixture
def openvino_ocr(monkeypatch, isolated_ort_session):
    from unittest.mock import Mock
    import rapidocr

    ocr = _create_ocr_for_internal_tests()

    def resolve(mode, force_cpu=False, force_onnx=False):
        if force_onnx:
            return rapidocr.EngineType.ONNXRUNTIME, False, OCR_MODE_ONNX_CPU
        return rapidocr.EngineType.OPENVINO, False, OCR_MODE_OPENVINO_CPU

    monkeypatch.setattr(ocr, "_resolve_engine", resolve)
    monkeypatch.setattr(ocr, "_disable_openvino_telemetry", Mock())
    monkeypatch.setattr(ocr, "_disable_openvino_runtime_cache", Mock())
    monkeypatch.setattr(ocr, "_is_memory_low", Mock(return_value=False))
    monkeypatch.setattr(import_module("module.ocr.ocr"), "report_memory", Mock())
    monkeypatch.setattr("atexit.register", Mock())
    factory = Mock()
    monkeypatch.setattr(rapidocr, "RapidOCR", factory)
    return ocr, factory


@pytest.mark.parametrize("available, expected", [(1024**3 - 1, True), (1024**3, False)])
def test_memory_threshold(monkeypatch, available, expected):
    from types import SimpleNamespace
    monkeypatch.setattr("psutil.virtual_memory", lambda: SimpleNamespace(available=available))
    assert _create_ocr_for_internal_tests()._is_memory_low() is expected


def test_low_memory_skips_openvino_construction(openvino_ocr):
    import rapidocr
    ocr, factory = openvino_ocr
    ocr._is_memory_low.return_value = True
    ocr.instance_ocr()
    factory.assert_called_once()
    params = factory.call_args.kwargs["params"]
    assert all(params[f"{model}.engine_type"] == rapidocr.EngineType.ONNXRUNTIME for model in ("Det", "Rec", "Cls"))
    assert ocr._resolved_mode == OCR_MODE_ONNX_CPU and not ocr._use_dml
    assert ocr._next_memory_check is not None


def test_memory_drops_during_openvino_initialization(openvino_ocr):
    ocr, factory = openvino_ocr
    ocr._is_memory_low.side_effect = [False, True]
    ocr.instance_ocr()
    assert factory.call_count == 2 and ocr._resolved_mode == OCR_MODE_ONNX_CPU


def test_memory_fallback_logs_before_after_and_keeps_monitoring(openvino_ocr, monkeypatch):
    from unittest.mock import Mock
    ocr, factory = openvino_ocr
    usage = Mock(side_effect=["1.25 GiB", "0.58 GiB"])
    monkeypatch.setattr(import_module("module.ocr.ocr"), "ocr_memory_usage", usage)
    ocr.instance_ocr()
    ocr._is_memory_low.reset_mock()
    ocr._is_memory_low.return_value = True
    now = ocr._next_memory_check
    ocr._check_ocr_memory(now)
    assert any("1.25 GiB" in c.args[0] and "0.58 GiB" in c.args[0] for c in ocr.logger.info.call_args_list)
    next_check = ocr._next_memory_check
    ocr._check_ocr_memory(next_check - 1)
    ocr._is_memory_low.assert_called_once()
    ocr._check_ocr_memory(next_check)
    assert ocr._is_memory_low.call_count == 2
    assert usage.call_count == 2 and factory.call_count == 2
    assert ocr._resolved_mode == OCR_MODE_ONNX_CPU


def test_oom_during_inference_records_switch_and_retries_once(openvino_ocr, monkeypatch):
    from unittest.mock import Mock
    module = import_module("module.ocr.ocr")
    ocr, factory = openvino_ocr
    usage = Mock(return_value="1 GiB")
    monkeypatch.setattr(module, "ocr_memory_usage", usage)
    error = RuntimeError("bad allocation")
    monkeypatch.setattr(ocr, "_infer", Mock(side_effect=[error, []]))
    assert ocr.run(None) == []
    module.report_memory.assert_called_once_with(ocr.logger, "OCR(openvino_cpu)", error=error)
    assert usage.call_count == 2 and factory.call_count == 2
    assert ocr._resolved_mode == OCR_MODE_ONNX_CPU


def test_failed_openvino_init_does_not_rebuild_onnx_again_on_low_memory(openvino_ocr):
    ocr, factory = openvino_ocr
    engine = object()
    error = MemoryError("bad allocation")
    factory.side_effect = [error, engine]

    ocr.instance_ocr()
    import_module("module.ocr.ocr").report_memory.assert_called_once_with(ocr.logger, "OCR 初始化", error=error)
    ocr._is_memory_low.return_value = True
    ocr._check_ocr_memory(ocr._next_memory_check)

    assert factory.call_count == 2
    assert ocr.ocr is engine
    assert ocr._resolved_mode == OCR_MODE_ONNX_CPU

    # 下一轮释放后重新选用 OpenVINO 时仍应检查内存。
    ocr.ocr = None
    ocr._is_memory_low.return_value = False
    factory.side_effect = [object()]
    ocr.instance_ocr()
    assert ocr._resolved_mode == OCR_MODE_OPENVINO_CPU
    assert ocr._next_memory_check is not None


@pytest.mark.parametrize(
    ("platform_name", "machine", "mode", "disable_kleidiai"),
    [
        ("darwin", "arm64", OCR_MODE_ONNX_CPU, True),
        ("darwin", "aarch64", OCR_MODE_OPENVINO_CPU, True),
        ("darwin", "x86_64", OCR_MODE_ONNX_CPU, False),
        ("linux", "aarch64", OCR_MODE_ONNX_CPU, False),
        ("win32", "ARM64", OCR_MODE_ONNX_CPU, False),
    ],
)
def test_instance_ocr_configures_kleidiai_by_platform(
    monkeypatch, isolated_ort_session, platform_name, machine, mode, disable_kleidiai,
):
    from importlib import import_module
    from types import SimpleNamespace
    from unittest.mock import Mock

    import rapidocr
    from omegaconf import OmegaConf
    from rapidocr.inference_engine.base import get_engine

    ocr_module = import_module("module.ocr.ocr")
    monkeypatch.setattr(ocr_module, "sys", SimpleNamespace(platform=platform_name))
    monkeypatch.setattr(ocr_module, "platform", SimpleNamespace(machine=lambda: machine))
    monkeypatch.setattr(ocr_module, "atexit", SimpleNamespace(register=Mock()))

    ocr = _create_ocr_for_internal_tests()
    ocr.ocr = None
    ocr._cfg.ocr_gpu_acceleration = mode
    monkeypatch.setattr(ocr, "_can_use_openvino_fallback", Mock(return_value=(True, "")))
    monkeypatch.setattr(ocr, "_disable_openvino_telemetry", Mock())
    monkeypatch.setattr(ocr, "_disable_openvino_runtime_cache", Mock())
    monkeypatch.setattr(ocr, "_is_memory_low", Mock(return_value=False))

    def create_rapidocr(*, params):
        engine = get_engine(params["Det.engine_type"])
        assert engine is isolated_ort_session
        options = engine._init_sess_opts(OmegaConf.create({"enable_cpu_mem_arena": False}))
        return SimpleNamespace(options=options)

    rapidocr_factory = Mock(side_effect=create_rapidocr)
    monkeypatch.setattr(rapidocr, "RapidOCR", rapidocr_factory)

    ocr.instance_ocr()

    rapidocr_factory.assert_called_once()
    params = rapidocr_factory.call_args.kwargs["params"]
    expected_rec_engine = (
        rapidocr.EngineType.OPENVINO if mode == OCR_MODE_OPENVINO_CPU else rapidocr.EngineType.ONNXRUNTIME
    )
    assert params["Rec.engine_type"] == expected_rec_engine
    if disable_kleidiai:
        assert ocr.ocr.options.get_session_config_entry("mlas.disable_kleidiai") == "1"
    else:
        with pytest.raises(RuntimeError, match=r"mlas\.disable_kleidiai"):
            ocr.ocr.options.get_session_config_entry("mlas.disable_kleidiai")


class TestLoadThresholds:
    def test_missing_config_keeps_defaults(self):
        ocr = _create_ocr_for_internal_tests()
        assert ocr._load_thresholds() is None
        assert ocr._slow_threshold == OCR_SLOW_THRESHOLD

    def test_invalid_values_fall_back_to_defaults(self):
        ocr = _create_ocr_for_internal_tests({"ocr_slow_threshold": -1})
        ocr._load_thresholds()
        assert ocr._slow_threshold == OCR_SLOW_THRESHOLD

        ocr = _create_ocr_for_internal_tests({"ocr_slow_threshold": float("nan")})
        ocr._load_thresholds()
        assert ocr._slow_threshold == OCR_SLOW_THRESHOLD

    def test_valid_values_applied(self):
        ocr = _create_ocr_for_internal_tests({"ocr_slow_threshold": 8.0})
        ocr._load_thresholds()
        assert ocr._slow_threshold == 8.0

    def test_huge_threshold_keeps_degrade_disabled(self):
        ocr = _create_ocr_for_internal_tests({"ocr_slow_threshold": float("inf")})
        ocr._load_thresholds()
        assert ocr._slow_threshold == float("inf")


class TestDisableGpuAcceleration:
    def test_auto_persists_cpu(self):
        ocr = _create_ocr_for_internal_tests({"ocr_gpu_acceleration": "auto"})
        ocr._disable_gpu_acceleration()
        assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU

    def test_legacy_bool_true_persists_cpu(self):
        ocr = _create_ocr_for_internal_tests({"ocr_gpu_acceleration": True})
        ocr._disable_gpu_acceleration()
        assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU

    def test_explicit_mode_not_overwritten(self):
        for mode in ("gpu", "onnx_dml"):
            ocr = _create_ocr_for_internal_tests({"ocr_gpu_acceleration": mode})
            ocr._disable_gpu_acceleration()
            assert ocr._cfg.values["ocr_gpu_acceleration"] == mode

    def test_explicit_cpu_mode_not_overwritten(self):
        ocr = _create_ocr_for_internal_tests({"ocr_gpu_acceleration": OCR_MODE_CPU})
        ocr._disable_gpu_acceleration()
        assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU


class TestExitOcrResetsSlowCount:
    def test_exit_resets_pending_slow_count(self):
        ocr = _create_ocr_for_internal_tests()
        ocr.ocr = None
        ocr.ocr_time = 0.0
        ocr.ocr_count = 0
        ocr._slow_count = 2
        ocr.exit_ocr()
        assert ocr._slow_count == 0


class TestRunSlowDegradeStateMachine:
    def _create_running_ocr(self, config_values=None):
        from unittest.mock import MagicMock
        from PIL import Image as PILImage

        ocr = _create_ocr_for_internal_tests(config_values)
        ocr._use_dml = True
        ocr._dml_fallback = False
        ocr._periodic_gc_interval = 0
        ocr.ocr_time = 0.0
        ocr.ocr_count = 0
        ocr.img = PILImage.new("RGB", (32, 32), "white")

        def make_engine():
            engine = MagicMock()
            engine.return_value.to_json.return_value = []
            return engine

        ocr.ocr = make_engine()

        def fake_instance_ocr(force_cpu=False, force_onnx=False, **kwargs):
            # 模拟 force_cpu 重建后的关键状态变化
            if force_cpu:
                ocr._use_dml = False
                ocr.ocr = make_engine()
        ocr.instance_ocr = MagicMock(side_effect=fake_instance_ocr)
        return ocr

    @pytest.mark.parametrize("method", ["recognize_single_line", "recognize_multi_lines"])
    def test_inference_failure_preserves_original_error(self, method):
        ocr = self._create_running_ocr()
        ocr._use_dml = False
        error = RuntimeError("[ONNXRuntimeError] : 1 : FAIL : bad allocation")
        ocr.ocr.side_effect = error
        with pytest.raises(RuntimeError) as caught:
            getattr(ocr, method)(ocr.img)
        assert caught.value is error

    @pytest.mark.parametrize("use_dml", [False, True])
    def test_exhausted_retries_propagate_last_error(self, use_dml, monkeypatch):
        from unittest.mock import Mock

        ocr = self._create_running_ocr()
        ocr._use_dml = use_dml
        errors = [UnicodeDecodeError("utf8", b"\xff", 0, 1, "invalid") for _ in range(4)]
        infer = Mock(side_effect=errors)
        monkeypatch.setattr(ocr, "_infer", infer)
        with pytest.raises(UnicodeDecodeError) as caught:
            ocr.recognize_multi_lines(ocr.img)
        assert infer.call_count == (4 if use_dml else 3)
        assert caught.value is errors[infer.call_count - 1]

    def test_consecutive_slow_calls_trigger_degrade(self):
        ocr = self._create_running_ocr({"ocr_gpu_acceleration": "auto"})
        ocr._slow_threshold = -1  # 任何耗时都计为一次“慢”

        degrade_calls = []
        original_disable = OCR._disable_gpu_acceleration

        def counting_disable(self_inner):
            degrade_calls.append(1)
            self_inner._set_mode(OCR_MODE_CPU)

        OCR._disable_gpu_acceleration = counting_disable
        try:
            ocr.run(ocr.img)
            assert len(degrade_calls) == 0  # 第 1 次慢不降级，容忍冷启动残余
            assert ocr._slow_count == OCR_SLOW_CONSECUTIVE_LIMIT - 1

            ocr.run(ocr.img)
            assert len(degrade_calls) == 1  # 第 2 次慢即触发降级
            assert ocr._slow_count == 0
            assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU
            assert ocr._use_dml is False  # 已切换到 CPU 模式
        finally:
            OCR._disable_gpu_acceleration = original_disable

    def test_fast_call_resets_pending_slow_count(self):
        ocr = self._create_running_ocr()
        ocr._slow_threshold = -1

        ocr.run(ocr.img)
        assert ocr._slow_count == 1

        ocr._slow_threshold = 999999  # 恢复正常速度
        ocr.run(ocr.img)
        assert ocr._slow_count == 0

    def test_non_dml_slow_call_logs_warning_without_dml_degrade(self, monkeypatch):
        import sys
        from unittest.mock import MagicMock

        ocr_mod = sys.modules["module.ocr.ocr"]
        ocr = self._create_running_ocr({"ocr_gpu_acceleration": "cpu"})
        ocr._use_dml = False
        ocr._resolved_mode = OCR_MODE_ONNX_CPU
        ocr._slow_threshold = 5.0
        ocr._disable_gpu_acceleration = MagicMock()

        ticks = iter([100.0, 108.5])
        monkeypatch.setattr(ocr_mod.time, "monotonic", lambda: next(ticks))

        ocr.run(ocr.img)

        ocr._disable_gpu_acceleration.assert_not_called()
        assert ocr._slow_count == 0
        assert ocr._dml_fallback is False
        ocr.logger.warning.assert_called_once()
        message = ocr.logger.warning.call_args.args[0]
        assert "8.50s" in message
        assert OCR_MODE_ONNX_CPU in message
        assert "32x32" in message


class TestWarmupDmlFallback:
    def _create_ocr_for_instance(self, config_values=None):
        ocr = _create_ocr_for_internal_tests(config_values)
        ocr._selected_mode = "auto"
        ocr._resolved_mode = "auto"
        ocr.ocr = None
        ocr._use_dml = None
        ocr._dml_fallback = False
        ocr.ocr_time = 0.0
        ocr.ocr_count = 0
        return ocr

    def _prepare_instance_ocr(self, monkeypatch, ocr):
        """替换 RapidOCR 构造与递归重建，保留真实 instance_ocr 主体逻辑。"""
        from unittest.mock import MagicMock
        import rapidocr

        fake_engine = MagicMock()
        fake_engine.return_value.to_json.return_value = []
        rebuilds = []

        def fake_instance_ocr(force_cpu=False, force_onnx=False, **kwargs):
            rebuilds.append(force_cpu)
            if force_cpu:
                ocr._dml_fallback = True
                ocr._use_dml = False
                ocr.ocr = fake_engine

        monkeypatch.setattr(rapidocr, "RapidOCR", lambda params: fake_engine)
        monkeypatch.setattr(ocr, "_check_windows_version", lambda: True)
        real_instance = ocr.instance_ocr
        ocr.instance_ocr = MagicMock(side_effect=fake_instance_ocr)
        return real_instance, rebuilds

    def test_warmup_exception_degrades_and_persists_cpu(self, monkeypatch):
        from unittest.mock import MagicMock

        ocr = self._create_ocr_for_instance({"ocr_gpu_acceleration": "auto"})
        ocr._warmup_dml = MagicMock(side_effect=RuntimeError("dml broken"))
        real_instance, rebuilds = self._prepare_instance_ocr(monkeypatch, ocr)

        real_instance()

        assert rebuilds == [True]
        assert ocr._use_dml is False
        assert ocr._dml_fallback is True
        assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU

    def test_warmup_over_hard_limit_degrades_and_persists_cpu(self, monkeypatch):
        from unittest.mock import MagicMock

        ocr = self._create_ocr_for_instance({"ocr_gpu_acceleration": "auto"})
        ocr._warmup_dml = MagicMock(return_value=OCR_WARMUP_HARD_LIMIT + 5.0)
        real_instance, rebuilds = self._prepare_instance_ocr(monkeypatch, ocr)

        real_instance()

        assert rebuilds == [True]
        assert ocr._use_dml is False
        assert ocr._dml_fallback is True
        assert ocr._cfg.values["ocr_gpu_acceleration"] == OCR_MODE_CPU

    def test_warmup_within_limit_keeps_dml(self, monkeypatch):
        from unittest.mock import MagicMock

        ocr = self._create_ocr_for_instance({"ocr_gpu_acceleration": "auto"})
        ocr._warmup_dml = MagicMock(return_value=OCR_WARMUP_HARD_LIMIT - 1.0)
        real_instance, rebuilds = self._prepare_instance_ocr(monkeypatch, ocr)

        real_instance()

        assert rebuilds == []
        assert ocr._use_dml is True
        assert ocr._dml_fallback is False
        assert ocr._cfg.values.get("ocr_gpu_acceleration") == "auto"
