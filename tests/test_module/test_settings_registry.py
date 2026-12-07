import subprocess
import sys
from pathlib import Path

from ruamel.yaml import YAML

from module.content_pages import GROUP_BY_ID
from module.settings_registry import SETTINGS, Scope, find_part, find_setting, merge_part, part_value


def test_registry_import_is_independent_of_the_gui_and_local_config():
    subprocess.run([sys.executable, '-c', """
import sys
import module.settings_registry
assert not {'PySide6', 'qfluentwidgets', 'module.config'} & sys.modules.keys()
"""], check=True)


def test_keys_locations_and_scopes_are_consistent():
    example = YAML(typ='safe').load(Path('assets/config/config.example.yaml'))
    assert len({item.id for item in SETTINGS}) == len(SETTINGS)
    assert all((item.page, item.section) in GROUP_BY_ID for item in SETTINGS)
    keys = [key for setting in SETTINGS if not setting.subkey for key in setting.keys]
    locations = [(s.page, s.widget) for s in SETTINGS if s.widget]
    assert len(keys) == len(set(keys))
    assert len(locations) == len(set(locations))
    assert set(keys) <= example.keys()
    for setting in SETTINGS:
        assert set(setting.state_keys + setting.secret_keys) <= set(setting.keys)
        if setting.subkey:
            # 字典里的单项：键仍归主设置，这一项在示例配置里有默认值。
            (key,) = setting.keys
            assert find_setting(key) is not setting and find_setting(setting.id) is setting
            assert setting.subkey in example[key]
        else:
            assert all(find_setting(key) is setting for key in setting.keys)
    assert find_setting('currencywars_timestamp').key_scope('currencywars_timestamp') == Scope.STATE
    assert find_setting('notify_telegram_token').scope == Scope.SECRET
    assert find_setting('github_token').key_scope('github_token') == Scope.SECRET


def test_echo_of_war_entry_has_its_own_card_and_value():
    echo, owner = find_setting('instance_names.历战余响'), find_setting('instance_names')
    assert (echo.page, echo.section, echo.widget) == ('echo', 'instance', 'echoInstanceCard')
    assert owner.page == 'power' and find_part('instance_names', '历战余响') is echo
    assert find_part('instance_names', '凝滞虚影') is None and find_part('power_plan', 0) is None
    names = {'拟造花萼（金）': '回忆之蕾', '历战余响': '毁灭的开端'}
    defaults = {'拟造花萼（金）': '收容舱段', '历战余响': '寒潮的落幕'}
    assert part_value(echo, 'instance_names', names) == '毁灭的开端'
    assert part_value(echo, 'instance_names', None) is None
    assert part_value(owner, 'instance_names', names) == {'拟造花萼（金）': '回忆之蕾'}
    assert merge_part(echo, 'instance_names', names, defaults) == {'拟造花萼（金）': '回忆之蕾', '历战余响': '寒潮的落幕'}
    assert merge_part(owner, 'instance_names', names, defaults) == {'拟造花萼（金）': '收容舱段', '历战余响': '毁灭的开端'}
    assert merge_part(echo, 'instance_names', '损坏的值', defaults) == {'历战余响': '寒潮的落幕'}


def test_about_links_keep_their_ids_and_share_the_header():
    header = find_setting("aboutCard")
    home = find_setting("githubCard")
    assert (header.page, header.section, header.widget) == ("about", "header", "aboutCard")
    assert (home.page, home.section, home.widget) == ("about", "header", "aboutCard.homeButton")
