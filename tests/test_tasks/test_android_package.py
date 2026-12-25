"""在 APK 的源码范围内冷启动，避免开发机完整源码掩盖 Android 漏包。"""
import ast
import fnmatch
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZipFile

import pytest


ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "Android/app/src/main/python/android_task.py"


@pytest.fixture
def packaged_project(tmp_path):
    workspace = tmp_path / "project"
    workspace.mkdir()
    # 本地构建后也可直接检查 Gradle 实际生成的 project.zip。
    archive = os.environ.get("M7A_ANDROID_PROJECT_ZIP")
    if archive:
        with ZipFile(archive) as source:
            source.extractall(workspace)
        return workspace

    # 普通 Python CI 无需安装 Android SDK；直接使用构建文件的同一组打包规则。
    gradle = (ROOT / "Android/app/build.gradle").read_text(encoding="utf-8")
    block = re.search(r"    from\(repo\) \{\n(.*?)\n    }", gradle, re.S)
    assert block is not None
    rules = {"include": [], "exclude": []}
    for line in block[1].splitlines():
        if not line.strip() or line.lstrip().startswith("//"):
            continue
        rule = re.fullmatch(r"\s*(include|exclude) (.*)", line)
        assert rule is not None, f"未支持的打包规则：{line}"
        rules[rule[1]].extend(ast.literal_eval(f"[{rule[2]}]"))
    files = set()
    for pattern in rules["include"]:
        # Gradle 的目录 /** 包含文件，Path.glob 的末尾 ** 仅返回目录。
        files.update(ROOT.glob(pattern + "/*" if pattern.endswith("/**") else pattern))
    for source in files:
        relative = source.relative_to(ROOT)
        if not source.is_file() or any(fnmatch.fnmatchcase(relative.as_posix(), p) for p in rules["exclude"]):
            continue
        target = workspace / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)

    ocr_models_dir = ROOT / "Android/app/src/main/ocr-models"
    if ocr_models_dir.is_dir():
        target_ocr_dir = workspace / "assets/model/ocr"
        target_ocr_dir.mkdir(parents=True, exist_ok=True)
        for pattern in ("*.ncnn.param", "*.ncnn.bin"):
            for source in ocr_models_dir.glob(pattern):
                if source.is_file():
                    shutil.copy2(source, target_ocr_dir / source.name)
    return workspace


SMOKE = r'''
import importlib.util
import json
import os
from pathlib import Path
import sys

# 二进制依赖使用宿主实现；项目模块全部在切换平台后从打包目录导入。
import cv2
import numpy
from PIL import Image
import requests
from ruamel.yaml import YAML

workspace, entry, task = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
os.chdir(workspace)
sys.path.insert(0, str(workspace))
sys.platform = "android"
spec = importlib.util.spec_from_file_location("android_task", entry)
android_task = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android_task)

class ImportsReady(BaseException):
    pass

class Bridge:
    def isCancelled(self):
        return False

    def ocrStarting(self):
        from module.config import cfg
        from module.overview.plan import TOUCH, select_steps
        from module.overview.readings import save_reading
        from utils import paths

        assert paths.layout().root == workspace
        assert paths.layout().mode == "legacy"
        assert Path(paths.config_path()) == workspace / "config.yaml"
        assert Path(paths.logs_dir()) == workspace / "logs"
        # 日常编排和体力进度在进入游戏后才调用这些延迟依赖。
        select_steps(TOUCH, cfg, dict.fromkeys(TOUCH, lambda: True), touch=True)
        save_reading(cfg, "overview_power", 120)
        # routine 里延迟导入的兑换码和培养目标，连同它们读取的数据文件。
        from tasks.daily.buildtarget import BuildTarget
        from tasks.daily.redemption import Redemption, load_codes
        from tasks.touch.buildtarget import TouchDefaultHandler, TouchDropHandler
        assert isinstance(load_codes("assets/config/redemption_codes.json"), list)
        assert TouchDropHandler()._instance_drops
        assert TouchDefaultHandler()._valid_instance_names
        # 培养目标读完后会走真实通知入口，关闭推送也不能依赖 APK 外的模块。
        from tasks.base.base import Base
        Base.send_notification_with_screenshot("培养目标已读取", screenshot=Image.new("RGB", (1280, 720)))
        from module.accounts.errors import AccountError
        account_error = AccountError("account_mismatch", "测试账号不符")
        class WrongAccountConfig:
            def set_value(self, key, value):
                raise account_error
        try:
            save_reading(WrongAccountConfig(), "overview_power", 120)
        except AccountError as error:
            assert error is account_error
        else:
            raise AssertionError("账号异常必须继续传播")
        for name, module in tuple(sys.modules.items()):
            if name.split(".")[0] in {"module", "tasks", "utils"}:
                file = getattr(module, "__file__", None)
                assert file is None or Path(file).is_relative_to(workspace), (name, file)
        assert "module.accounts.runtime" not in sys.modules
        raise ImportsReady()

    def log(self, time_ms, level, category, message, heading):
        print(message)

    def reportProgress(self, payload):
        pass

    def cleaning(self):
        pass

with (workspace / "assets/config/config.example.yaml").open(encoding="utf-8") as source:
    defaults = YAML(typ="safe").load(source)
settings = json.dumps({key: defaults[key] for key in android_task.SETTING_KEYS})
try:
    result = android_task.run(str(workspace), "test", 29, "10", "test", False, task,
                              settings, False, False, "zh_CN", Bridge())
except ImportsReady:
    print("Android imports ready:", task)
else:
    raise AssertionError(f"未能完成 Python 初始化：{result}")
'''


def cold_start(workspace, task):
    env = {key: value for key, value in os.environ.items()
           if key not in {"M7A_DATA_DIR", "M7A_SESSION_LAYOUT", "MARCH7TH_CONFIG_READONLY"}}
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c", SMOKE, str(workspace), str(ENTRY), task],
        cwd=workspace, env=env, capture_output=True, text=True, encoding="utf-8", timeout=45,
    )


@pytest.mark.parametrize("task", ["ROUTINE", "DAILY", "POWER", "REDEEM"])
def test_packaged_android_tasks_finish_python_initialization(packaged_project, task):
    result = cold_start(packaged_project, task)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Android imports ready: {task}" in result.stdout


def test_missing_paths_cannot_fall_back_to_the_checkout(packaged_project):
    (packaged_project / "utils/paths.py").unlink()
    result = cold_start(packaged_project, "ROUTINE")
    assert result.returncode != 0
    assert "cannot import name 'paths'" in result.stderr


WEBCLOUD_SMOKE = r'''
import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys

# 二进制依赖使用宿主实现；项目模块全部在切换平台后从打包目录导入。
import cv2
import numpy
from PIL import Image
import requests
from ruamel.yaml import YAML

workspace, entry, task = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
os.chdir(workspace)
sys.path.insert(0, str(workspace))
sys.platform = "android"

spec = importlib.util.spec_from_file_location("android_task", entry)
android_task = importlib.util.module_from_spec(spec)
spec.loader.exec_module(android_task)

# 先验证 module.game 在 android 下冷导入绑定 AndroidWebCloudController，不会拉起桌面 cloud / selenium / psutil。
import module.game as game_module
from module.game.android_cloud import AndroidWebCloudController
from module.game.cloud_errors import WebCloudError
from module.automation.webcloud_input import AndroidWebCloudInput
assert "module.game.cloud" not in sys.modules
assert "selenium" not in sys.modules
assert "psutil" not in sys.modules
real_cloud = game_module.get_game_controller("cloud")
assert isinstance(real_cloud, AndroidWebCloudController)
assert real_cloud is game_module.cloud_game
assert real_cloud.is_headless() is False
real_input = real_cloud.get_input_handler()
assert isinstance(real_input, AndroidWebCloudInput)
real_input.close()
for blocked_backend in ("local", "playcover"):
    try:
        game_module.get_game_controller(blocked_backend)
    except ValueError:
        pass
    else:
        raise AssertionError(f"Android 平台不应放行后端：{blocked_backend}")

import module.ocr as ocr_module
ocr_module.ocr.instance_ocr = lambda **kwargs: None
ocr_module.ocr.exit_ocr = lambda: None
android_task._ocr_parameters = lambda: {}


class WebCloudImportsReady(BaseException):
    pass


class FakeInputHandler:
    def close(self):
        pass

    def __getattr__(self, name):
        return lambda *args, **kwargs: True


class FakeWebCloudController:
    def __init__(self):
        self.attached = None
        self.finished = None

    def attach_web_host(self, web_host, bridge):
        self.attached = (web_host, bridge)

    def get_input_handler(self):
        return FakeInputHandler()

    def capture_frame(self, crop=(0, 0, 1, 1), prefer_frame=True):
        return Image.new("RGB", (1920, 1080)), (0, 0, 1920, 1080), 1.0

    def start_game_process(self):
        from module.automation import auto
        from module.config import cfg
        from module.screen import screen
        from utils.tasks import task_is_supported

        assert self.attached is not None
        assert cfg.control_backend == "cloud"
        assert cfg.ui_profile == "pc_1080"
        assert auto.connection == ("cloud", "pc_1080")
        assert cfg.get_game_hotkey("hotkey_map", "m") == "m"
        assert cfg.get_game_hotkey("hotkey_auto_battle", "v") == "v"

        # 安卓网页版白名单放行全部 14 项电脑版任务，继续屏蔽桌面外置程序与宿主工具。
        for allowed in (
            "main", "routine", "daily", "power", "redemption",
            "currencywars", "currencywarsloop", "divergent", "divergentloop",
            "forgottenhall", "purefiction", "apocalyptic", "unknowable", "dreamland",
        ):
            assert task_is_supported(allowed, cfg) is True, allowed
        for blocked in (
            "unknowabletemp", "currencywarstemp", "divergenttemp", "kitchen",
            "app_update", "notify", "fight", "universe", "workflow",
        ):
            assert task_is_supported(blocked, cfg) is False, blocked

        # 验证全部已开放电脑版任务模块均可从 APK 打包目录冷导入。
        for mod_name in (
            "dynamic_guide",
            "module.config.game_hotkeys",
            "utils.game_key_templates",
            "utils.tasks",
            "utils.privacy",
            "utils.autoplot_config",
            "utils.autoplot_detector",
            "utils.screenshot_util",
            "tasks.base.universe_expansion",
            "tasks.daily.daily",
            "tasks.daily.photo",
            "tasks.daily.synthesis",
            "tasks.daily.buildtarget",
            "tasks.daily.redemption",
            "tasks.daily.ember_exchange",
            "tasks.power.power",
            "tasks.power.instance",
            "tasks.power.character",
            "tasks.power.relicset",
            "tasks.power.battle",
            "tasks.power.policy",
            "tasks.power.readout",
            "tasks.power.supplement",
            "tasks.power.team",
            "tasks.power.fuel_ticket",
            "tasks.power.fuel_ticket_ui",
            "tasks.power.weekly_relic_cleanup",
            "tasks.activity",
            "tasks.challenge",
            "tasks.challenge.memoryofchaos",
            "tasks.challenge.purefiction",
            "tasks.challenge.apocalyptic",
            "tasks.challenge.memoryone",
            "tasks.weekly.echoofwar",
            "tasks.weekly.weekly_reward",
            "tasks.weekly.currency_wars",
            "tasks.weekly.divergent_universe",
            "tasks.weekly.unknowable",
            "tasks.weekly.unknowable_collection",
            "tasks.reward",
            "tasks.reward.achievement",
            "tasks.reward.dispatch",
            "tasks.reward.mail",
            "tasks.reward.assist",
            "tasks.reward.srpass",
            "tasks.reward.message",
            "tasks.reward.quest",
            "tools.dreamland",
        ):
            importlib.import_module(mod_name)

        # 二相乐园游梦记取一帧画面，不经过电脑版的 selenium。
        from tools.dreamland import io as dreamland_io
        assert dreamland_io.capture_frame().bgr.shape == (1080, 1920, 3)

        # 验证 screenshot_util 在安卓平台直接跳过不访问桌面 cloud_game.driver。
        from utils.screenshot_util import save_error_screenshot
        assert save_error_screenshot(None) is None

        # 验证 OpenCV SIFT（货币战争局内动态攻略）可用且 ONNX/NCNN 模型已随包打包。
        assert cv2.SIFT_create() is not None
        assert (workspace / "assets/model/divergent.onnx").is_file()
        assert (workspace / "assets/model/skip.onnx").is_file()
        for rel in (
            "assets/model/ocr/ch_PP-OCRv4_det_infer.ncnn.param",
            "assets/model/ocr/ch_PP-OCRv4_det_infer.ncnn.bin",
            "assets/model/ocr/ch_PP-OCRv4_rec_infer.ncnn.param",
            "assets/model/ocr/ch_PP-OCRv4_rec_infer.ncnn.bin",
        ):
            assert (workspace / rel).is_file(), f"缺少 NCNN OCR 模型：{rel}"
        importlib.import_module("module.ocr.ncnn_engine")

        # 验证 screens.json、initial_local_storage.json 和全部 screens.json 引用图均存在。
        screens_raw = (workspace / "assets/config/screens.json").read_text(encoding="utf-8")
        assert len(screen.screen_map) >= 40
        for rel in sorted(set(re.findall(r"assets/images/[A-Za-z0-9_./\-]+\.png", screens_raw))):
            assert (workspace / rel).is_file(), f"缺少 screens.json 引用图片：{rel}"

        local_storage = json.loads((workspace / "assets/config/initial_local_storage.json").read_text(encoding="utf-8"))
        assert isinstance(local_storage, dict) and local_storage

        # 验证全部已开放电脑版任务关键 1080p 素材都已打包。
        for rel in (
            "assets/images/screen/photo_preview.png",
            "assets/images/screen/cloud/enter_cloud_game.png",
            "assets/images/share/build_target/power.png",
            "assets/images/share/build_target/drop_modal_close.png",
            "assets/images/share/redemption/clear.png",
            "assets/images/share/redemption/paste.png",
            "assets/images/share/synthesis/filter.png",
            "assets/images/share/synthesis/nuclear.png",
            "assets/images/share/synthesis/nuclear_selected.png",
            "assets/images/share/synthesis/resin.png",
            "assets/images/share/synthesis/resin2.png",
            "assets/images/zh_CN/synthesis/synthesis_button.png",
            "assets/images/share/power/trailblaze_power/trailblaze_power.png",
            "assets/images/share/power/trailblaze_power/reserved_trailblaze_power.png",
            "assets/images/share/power/trailblaze_power/fuel.png",
            "assets/images/purefiction/battle_speed.png",
            "assets/images/purefiction/battle_pause.png",
            "assets/images/purefiction/prepare_fight.png",
            "assets/images/purefiction/confirm.png",
            "assets/images/forgottenhall/team1.png",
            "assets/images/apocalyptic/team.png",
            "assets/images/screen/currency_wars/s2_guide_book.png",
            "assets/images/screen/divergent_universe/door.png",
            "assets/images/share/unknowable/catalog.png",
            "assets/images/share/plot/continue.png",
            "assets/images/share/base/F.png",
            "assets/images/share/base/key_prompts/f.png",
            "assets/images/share/base/not_auto.png",
            "assets/images/share/base/RedExclamationMark.png",
            "assets/images/share/ember_exchange/plus.png",
            "assets/images/share/relicset/discard_protection_on.png",
            "assets/images/share/universe/empty_character_slot.png",
            "assets/images/zh_CN/activity/double/receive.png",
            "assets/images/zh_CN/base/use.png",
            "assets/images/zh_CN/ember_exchange/underlined_tab.png",
            "assets/images/zh_CN/universe/one_key_receive.png",
            "assets/images/zh_CN/fight/fight_again.png",
            "assets/images/zh_CN/fight/fight_exit.png",
            "assets/images/zh_CN/fight/fight_fail.png",
            "assets/images/zh_CN/exception/relogin.png",
            "assets/images/zh_CN/exception/retry.png",
            "assets/images/zh_CN/relicset/enter_break.png",
            "assets/images/zh_CN/reward/mail/receive_all.png",
            "assets/images/zh_CN/reward/pass/one_key_receive.png",
            "assets/images/zh_CN/reward/quest/receive.png",
            "assets/images/share/reward/assist/gift.png",
            "assets/images/share/reward/quest/gift.png",
            "assets/images/share/reward/message/unread_incoming_message_icon.png",
        ):
            assert (workspace / rel).is_file(), f"缺少 1080p 任务素材：{rel}"

        # 所有项目模块都必须来自 APK 打包目录，不得泄漏宿主仓库路径。
        for name, mod in tuple(sys.modules.items()):
            if name.split(".")[0] in {"module", "tasks", "tools", "utils", "dynamic_guide"}:
                file = getattr(mod, "__file__", None)
                assert file is None or Path(file).is_relative_to(workspace), (name, file)

        # 不得误加载桌面云游戏、桌面分身、selenium、win32 或外部 Windows 程序任务。
        for forbidden in (
            "module.game.cloud",
            "module.accounts.runtime",
            "utils.desktop_twin",
            "selenium",
            "win32gui",
            "win32api",
            "win32con",
            "pyautogui",
            "mss",
            "pygetwindow",
            "tasks.weekly.universe",
            "tasks.daily.fight",
        ):
            assert forbidden not in sys.modules, f"不应加载桌面专属依赖：{forbidden}"

        raise WebCloudImportsReady()

    def finish_run(self, graceful=True):
        self.finished = graceful


fake_controller = FakeWebCloudController()
orig_get_controller = game_module.get_game_controller


def patched_get_controller(backend=None):
    from module.config import cfg
    from module.config.platform import get_control_backend

    resolved = get_control_backend(cfg) if backend is None else backend
    if resolved == "cloud":
        return fake_controller
    return orig_get_controller(backend)


game_module.get_game_controller = patched_get_controller


class Bridge:
    def __init__(self):
        self.web_page_ready = False
        self.web_exit_confirmed = False

    def isCancelled(self):
        return False

    def ocrStarting(self):
        pass

    def ocrReady(self, elapsed_ms):
        pass

    def webPageReady(self):
        self.web_page_ready = True

    def webExitConfirmed(self):
        self.web_exit_confirmed = True

    def log(self, time_ms, level, category, message, heading):
        print(message)

    def reportProgress(self, payload):
        pass

    def cleaning(self):
        pass


with (workspace / "assets/config/config.example.yaml").open(encoding="utf-8") as source:
    defaults = YAML(typ="safe").load(source)
settings = json.dumps({key: defaults[key] for key in android_task.SETTING_KEYS})
bridge = Bridge()
try:
    result = android_task.run(
        str(workspace), "test", 34, "14", "test", False, task,
        settings, False, False, "zh_CN", bridge,
        run_mode="WEBVIEW_CLOUD", web_host=object(),
    )
except WebCloudImportsReady:
    assert bridge.web_page_ready is True
    assert fake_controller.finished is True
    assert bridge.web_exit_confirmed is True
    print("Android webcloud imports ready:", task)
else:
    raise AssertionError(f"未能完成网页云游戏 Python 初始化：{result}")
'''


def cold_start_webcloud(workspace, task):
    env = {key: value for key, value in os.environ.items()
           if key not in {"M7A_DATA_DIR", "M7A_SESSION_LAYOUT", "MARCH7TH_CONFIG_READONLY"}}
    return subprocess.run(
        [sys.executable, "-I", "-X", "utf8", "-c", WEBCLOUD_SMOKE, str(workspace), str(ENTRY), task],
        cwd=workspace, env=env, capture_output=True, text=True, encoding="utf-8", timeout=45,
    )


@pytest.mark.parametrize("task", [
    "MAIN", "ROUTINE", "DAILY", "POWER", "REDEEM",
    "CURRENCY_WARS", "CURRENCY_WARS_LOOP",
    "DIVERGENT", "DIVERGENT_LOOP",
    "FORGOTTEN_HALL", "PURE_FICTION", "APOCALYPTIC",
    "UNKNOWABLE", "DREAMLAND",
])
def test_packaged_android_webcloud_tasks_cold_start(packaged_project, task):
    result = cold_start_webcloud(packaged_project, task)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"Android webcloud imports ready: {task}" in result.stdout


def test_packaged_project_excludes_desktop_only_modules(packaged_project):
    assert (packaged_project / "assets/config/screens.json").is_file()
    assert (packaged_project / "assets/config/initial_local_storage.json").is_file()
    assert (packaged_project / "assets/model/divergent.onnx").is_file()
    assert (packaged_project / "assets/model/skip.onnx").is_file()
    assert (packaged_project / "assets/model/ocr/ch_PP-OCRv4_det_infer.ncnn.param").is_file()
    assert (packaged_project / "assets/model/ocr/ch_PP-OCRv4_det_infer.ncnn.bin").is_file()
    assert (packaged_project / "assets/model/ocr/ch_PP-OCRv4_rec_infer.ncnn.param").is_file()
    assert (packaged_project / "assets/model/ocr/ch_PP-OCRv4_rec_infer.ncnn.bin").is_file()
    assert (packaged_project / "module/ocr/ncnn_engine.py").is_file()
    for excluded in (
        "module/game/cloud.py",
        "tasks/weekly/universe.py",
        "tasks/daily/fight.py",
        "utils/desktop_twin.py",
        "tools/kitchen.py",
        "tools/dreamland/__main__.py",
    ):
        assert not (packaged_project / excluded).exists(), f"不应打包桌面专属文件：{excluded}"
