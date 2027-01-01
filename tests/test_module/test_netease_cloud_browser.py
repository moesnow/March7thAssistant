"""显式指定 MARCH7TH_DRIVER_PATH 时，用离线 Chromium 验证悬浮窗、触摸和剪贴板。"""
import os
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import quote

import pytest
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

from module.game import netease_cloud as netease


@pytest.fixture(scope="module")
def browser():
    driver_path = os.getenv("MARCH7TH_DRIVER_PATH")
    if not driver_path:
        pytest.skip("离线浏览器验证需显式指定 MARCH7TH_DRIVER_PATH，不自动下载驱动")
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-background-networking")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        options.add_argument("--no-sandbox")
    if binary := os.getenv("MARCH7TH_BROWSER_PATH"):
        options.binary_location = binary
    driver = netease.webdriver.Chrome(options=options, service=Service(driver_path))
    try:
        yield driver
    finally:
        driver.quit()


@pytest.fixture
def player(browser):
    # 复现已验证的播放器、浮球和独立提示层；不访问网易或导入登录态。
    html = """<!doctype html><meta charset="utf-8"><style>
        body {margin:0} .video, video {position:absolute;inset:0;width:100%;height:100%}
        .flyme {position:absolute;left:0;top:340px;width:100px;height:80px;z-index:10}
        .flyme span {display:block;width:100%;height:100%;visibility:visible;pointer-events:auto}
        .confirm-shade {position:absolute;left:700px;top:100px;width:300px;height:100px;z-index:20}
        </style><div id="app"><div class="video"><video></video></div>
        <div class="flyme move new left"><span>礼包角标</span></div>
        <div class="confirm-shade">剩余免费时长不足2分钟</div></div>
        <script>window.hits=[];document.addEventListener('touchstart', e=>hits.push(e.target.tagName));</script>"""
    browser.get("data:text/html;charset=utf-8," + quote(html))
    cfg = SimpleNamespace(get_value=lambda _key, default=None: default)
    controller = netease.NeteaseCloudController(cfg)
    controller.driver = browser
    controller._mode(True)
    controller._geometry = controller._video()
    try:
        yield controller
    finally:
        controller.driver = None


def test_navigation_during_import_cannot_write_to_another_page(player, monkeypatch):
    # 模拟起初地址正确，但实际执行写入时已换页。离线页无法访问 localStorage。
    driver = Mock(current_url="https://cg.163.com/")
    driver.execute_script.side_effect = player.driver.execute_script
    monkeypatch.setattr(player, "driver", driver)
    monkeypatch.setattr(netease.session, "read_state", lambda _: {"cookies": [], "origins": [{"localStorage": []}]})
    with pytest.raises(netease.NeteaseCloudError) as caught:
        player._apply_state(None)
    assert caught.value.code == "unexpected_origin"
    driver.execute_script.assert_called_once()


def test_float_and_badge_become_transparent_to_touch(player):
    driver = player.driver
    assert driver.execute_script("return document.elementFromPoint(8,370).tagName") == "SPAN"
    driver.execute_script(netease._FLOAT_GUARD_SCRIPT)
    player._touch("down", 5, 370)
    player._touch("move", 35, 370)
    player._touch("up")
    assert driver.execute_script("return hits") == ["VIDEO"]
    assert driver.execute_script("return getComputedStyle(document.querySelector('.flyme span')).visibility") == "hidden"
    assert driver.execute_script("return document.elementFromPoint(8,370).tagName") == "VIDEO"


def test_new_or_moved_float_remains_hidden(player):
    driver = player.driver
    driver.execute_script(netease._FLOAT_GUARD_SCRIPT)
    driver.execute_script("""
        const previous=document.querySelector('.flyme'), next=previous.cloneNode(true);
        previous.remove(); next.style.left='500px'; document.querySelector('#app').appendChild(next);
    """)
    assert driver.execute_script("return document.elementFromPoint(508,370).tagName") == "VIDEO"
    # 前端删除样式后再次应用也不产生重复节点。
    driver.execute_script("document.getElementById('m7a-netease-float-guard').remove()")
    driver.execute_script(netease._FLOAT_GUARD_SCRIPT)
    driver.execute_script(netease._FLOAT_GUARD_SCRIPT)
    assert driver.execute_script("return document.querySelectorAll('#m7a-netease-float-guard').length") == 1
    assert driver.execute_script("return document.elementFromPoint(508,370).tagName") == "VIDEO"


def test_time_and_disconnect_dialogs_remain_visible_and_block_touch(player):
    driver = player.driver
    driver.execute_script(netease._FLOAT_GUARD_SCRIPT)
    assert "不足2分钟" in driver.find_element("css selector", ".confirm-shade").text
    driver.execute_script("document.querySelector('.confirm-shade').textContent='网络连接中断，请重新连接'")
    assert driver.find_element("css selector", ".confirm-shade").is_displayed()
    with pytest.raises(netease.NeteaseCloudError) as caught:
        player._touch("down", 750, 150)
    assert caught.value.code == "input_obstructed"
    assert driver.execute_script("return hits") == []


def test_guard_is_scoped_to_netease_player(player):
    player._protect_player()
    assert player.driver.execute_script("return document.getElementById('m7a-netease-float-guard')") is None
    assert player.driver.execute_script("return document.elementFromPoint(8,370).tagName") == "SPAN"


def test_window_override_and_screenshot_leave_android_layout_unchanged(player):
    player.driver.set_window_size(900, 600)
    player._mode(False)
    assert player.driver.execute_script("return [innerWidth,innerHeight]") == [1280, 720]
    player._mode(True)
    player.driver.refresh()
    for _ in range(2):
        video = player._video()
        assert video["viewport"] == [1280, 720] and video["scale"] == 1
        assert (video["x"], video["y"], video["w"], video["h"]) == (0, 0, 1280, 720)
        assert player._capture_video(video).size == (1280, 720)
    assert player._video()["viewport"] == [1280, 720]


def test_game_card_is_scrolled_clear_of_membership_bar(player):
    player._mode(False)
    player.driver.execute_script("""
        window.chosen = [];
        document.body.innerHTML = `
          <div style="height:1600px"></div>
          <div class="flex-box position-dom">崩坏：星穹铁道
            <button class="g-Btn" onclick="chosen.push('game')">秒玩</button></div>
          <div style="height:800px"></div>
          <div style="position:fixed;inset:auto 0 0;height:90px" onclick="chosen.push('pay')">会员</div>`;
    """)
    assert player._click_game_card() is True
    assert player.driver.execute_script("return chosen") == ["game"]


def test_lost_device_metrics_block_taps_until_new_frames_are_ready(player):
    browser = player.driver
    browser.set_window_size(940, 610)
    browser.execute_script("""
        const v = document.querySelector('video');
        v.style.background = 'linear-gradient(90deg, black, white)';
        window.frameClock = 0;
        Object.defineProperties(v, {
            readyState: {value: 4}, videoWidth: {value: 1280}, videoHeight: {value: 720},
            currentTime: {get() {return ++window.frameClock}}
        });
    """)
    player._cdp("Emulation.clearDeviceMetricsOverride", {})
    assert player._video()["viewport"] != [1280, 720]
    assert player.send_input("tap", x=640, y=360) is False
    assert player._video()["viewport"] == [1280, 720]
    assert browser.execute_script("return hits") == []
    for _ in range(3):
        assert player.capture_frame() is False
    assert player.capture_frame()[0].size == (1280, 720)
    assert player.send_input("tap", x=640, y=360)
    assert browser.execute_script("return hits") == ["VIDEO"]


def test_clipboard_only_dispatches_codes_and_dismisses_reverse_prompt(player, monkeypatch):
    browser = player.driver
    browser.execute_script("""
        window.sent = [];
        window.copied = 0;
        const app = document.querySelector('#app');
        window.promptForCopy = message => {
            const shade = document.createElement('div');
            shade.className = 'confirm-shade';
            shade.innerHTML = '<div class="run_clipborad"><div class="cofirm-msg"></div><button>复制</button></div>';
            shade.querySelector('.cofirm-msg').textContent = message;
            shade.querySelector('button').onclick = () => copied++;
            shade.onclick = e => { if (e.target === shade) shade.remove(); };
            app.appendChild(shade);
        };
        window.videoPlayer = {
            $options: {name: 'pvideo'}, $el: app.querySelector('.video'), gameType: 'mobile',
            setMobilePasteToCloud() {},
            socketSend(kind, payload) {
                sent.push([kind, payload.cmd]);
                promptForCopy('粘贴板有新内容，是否需要复制到手机上');
            }
        };
        app.__vue__ = {$children: [videoPlayer]};
    """)
    # 直接运行正式脚本，先确认离线页被拒绝，再为脚本单独模拟播放器的地址。
    assert browser.execute_script(netease._CLIPBOARD_SCRIPT, "REJECT") == "unavailable"
    driver = Mock(current_url="https://cg.163.com/run.html?test")
    location = "const location = {origin: 'https://cg.163.com', pathname: '/run.html'};"
    driver.execute_script.side_effect = lambda script, *args: browser.execute_script(location + script, *args)
    monkeypatch.setattr(player, "driver", driver)
    monkeypatch.setattr(player, "_health", lambda: True)
    assert player.copy("中文码") is True
    assert player.copy("AB12cd") is True
    browser.execute_script("promptForCopy('粘贴板有新内容，是否需要复制到云端')")
    assert player.copy("STALE") is False
    browser.execute_script("promptForCopy('剩余时长不足')")
    assert player.copy("BLOCKED") is False
    assert browser.execute_script("return !!document.querySelector('.run_clipborad')")
    browser.execute_script("document.querySelector('.run_clipborad').parentElement.remove(); videoPlayer.gameType='pc'")
    assert player.copy("PC") is False
    assert browser.execute_script("return sent") == [["input", "29 中文码"], ["input", "29 AB12cd"]]
    assert browser.execute_script("return copied") == 0
