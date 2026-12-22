import json
from unittest.mock import patch

import pytest
from module.gacha.records import WarpImportError, normalize, plan_account, publish, read_bytes, unchanged


def prepare_import(source, target, mode="merge"):
    incoming = normalize(json.loads(source.read_bytes()))
    return plan_account(incoming, target, read_bytes(target), mode)


def data(ids=(1, 2), uid='100000001'):
    return {'info': {'uid': uid, 'lang': 'zh-cn', 'region_time_zone': 8, 'srgf_version': 'v1.0'},
            'list': [{'id': str(i), 'gacha_type': '11', 'rank_type': '4', 'name': '三月七',
                      'item_type': '角色', 'time': '2026-11-13 12:00:00'} for i in ids]}


def put(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False), encoding='utf-8')
    return path


@pytest.fixture
def files(tmp_path):
    return put(tmp_path / 'import.json', data((2, 3))), put(tmp_path / 'warp.json', data())


def test_merge_and_exact_backup(files):
    source, target = files
    before = target.read_bytes()
    plan = prepare_import(source, target)
    assert (plan.existing_count, plan.incoming_count, plan.added_count, plan.duplicate_count) == (2, 2, 1, 1)
    backup = publish(plan)
    assert backup.read_bytes() == before
    assert [r['id'] for r in json.loads(target.read_bytes())['list']] == ['1', '2', '3']
    assert not list(target.parent.glob('*.tmp'))


def test_first_import_and_repeat(tmp_path):
    source = put(tmp_path / 'input.json', data((1, 1, 2)))
    target = tmp_path / 'warp.json'
    plan = prepare_import(source, target)
    assert plan.duplicate_count == 1
    assert publish(plan) is None
    assert prepare_import(source, target).added_count == 0


def test_mismatch_preserves(files):
    source, target = files
    before = target.read_bytes()
    put(source, data(uid='100000002'))
    with pytest.raises(WarpImportError, match='账号不一致'):
        prepare_import(source, target)
    assert target.read_bytes() == before


@pytest.mark.parametrize('field,value', [('lang', 'en-us'), ('region_time_zone', -5)])
def test_locale_difference_merges_and_keeps_existing_metadata(files, field, value):
    source, target = files
    other = data((2, 3)); other['info'][field] = value
    put(source, other)
    plan = prepare_import(source, target)
    assert plan.data['info'][field] == data()['info'][field]
    assert [r['id'] for r in plan.data['list']] == ['1', '2', '3']


def test_merge_fills_missing_locale_metadata(tmp_path):
    base = data((1,))
    base['info'].pop('lang')
    base['info'].pop('region_time_zone')
    target = put(tmp_path / 'warp.json', base)
    source = put(tmp_path / 'import.json', data((1, 2)))
    plan = prepare_import(source, target)
    assert plan.data['info']['lang'] == 'zh-cn'
    assert plan.data['info']['region_time_zone'] == 8
    assert [r['id'] for r in plan.data['list']] == ['1', '2']


def test_single_uigf(tmp_path):
    sample = data()
    source = put(tmp_path / 'input.json', {'info': {'version': 'v4.1'}, 'hkrpg': [
        {'uid': sample['info']['uid'], 'timezone': 8, 'lang': 'zh-cn', 'list': sample['list']}]})
    assert prepare_import(source, tmp_path / 'warp.json').data['list'] == sample['list']


@pytest.mark.parametrize('accounts', [[], [{}, {}]])
def test_multiple_or_empty_accounts(accounts):
    with pytest.raises(WarpImportError, match='单账号'):
        normalize({'info': {}, 'hkrpg': accounts})


@pytest.mark.parametrize('mutation', [
    lambda d: d['info'].pop('uid'),
    lambda d: d['list'][0].pop('id'),
    lambda d: d['list'][0].update(id=True),
    lambda d: d['list'][0].pop('gacha_type'),
    lambda d: d['list'][0].update(uid='200000002'),
])
def test_invalid_records(mutation):
    sample = data(); mutation(sample)
    with pytest.raises(WarpImportError):
        normalize(sample)


@pytest.mark.parametrize('mutation', [
    lambda d: d['info'].pop('lang'),
    lambda d: d['info'].update(region_time_zone=99),
    lambda d: d['list'][0].update(gacha_type='999'),
    lambda d: d['list'][0].update(rank_type='0'),
    lambda d: d['list'][0].update(rank_type=''),
    lambda d: d['list'][0].update(name=''),
    lambda d: d['list'][0].update(item_type=''),
    lambda d: d['list'][0].update(time='invalid'),
    lambda d: d['list'][0].pop('time'),
    lambda d: d['list'][0].update(uid=''),
])
def test_complete_mode_strictly_validates_game_records(mutation):
    sample = data(); mutation(sample)
    with pytest.raises(WarpImportError):
        normalize(sample, complete=True)


def test_records_may_lack_optional_fields(tmp_path):
    # Imported and saved files may omit optional fields, locale/timezone, or use non-standard values.
    old = data((1, 2, 3))
    old['info'].update(lang=None, region_time_zone=None)
    old['list'][0].update(name=None, item_type=None, rank_type=None, time=None, uid='')
    for key in ('name', 'item_type', 'rank_type', 'time'):
        old['list'][1].pop(key)
    old['list'][1]['uid'] = '0'
    old['list'][2].update(rank_type='0', gacha_type='999', time='2026/11/13 9:5:0')
    with pytest.raises(WarpImportError):
        normalize(old, complete=True)
    normalized = normalize(old)
    assert normalized['info']['lang'] == '' and normalized['info']['region_time_zone'] is None
    rows = normalized['list']
    assert [(r['name'], r['item_type'], r['rank_type'], r['time']) for r in rows[:2]] == [('', '', '', '')] * 2
    assert (rows[2]['rank_type'], rows[2]['gacha_type'], rows[2]['time']) == ('', '999', '2026-11-13 09:05:00')
    target = put(tmp_path / 'warp.json', old)
    publish(prepare_import(put(tmp_path / 'import.json', data((1, 4))), target))
    merged = {r['id']: r for r in json.loads(target.read_bytes())['list']}
    assert merged['1']['name'] == '三月七' and merged['1']['rank_type'] == '4' and merged['1']['time'] == '2026-11-13 12:00:00'
    assert merged['2']['rank_type'] == '' and '4' in merged
    # Importing the incomplete file again keeps the values already filled in.
    publish(prepare_import(put(tmp_path / 'import.json', old), target))
    assert json.loads(target.read_bytes())['list'][0]['name'] == '三月七'


def test_import_accepts_flexible_time_formats_and_invalid_time():
    sample = data((1, 2, 3, 4))
    sample['list'][0]['time'] = '2026-11-13T12:34:56Z'
    sample['list'][1]['time'] = '2026/1/3 8:9'
    sample['list'][2]['time'] = '2026-11-13'
    sample['list'][3]['time'] = 'not-a-time'
    assert [r['time'] for r in normalize(sample)['list']] == [
        '2026-11-13 12:34:56', '2026-01-03 08:09:00', '2026-11-13 00:00:00', '']


@pytest.mark.parametrize('key', ['id', 'gacha_type'])
def test_records_still_need_id_and_pool(key):
    old = data()
    old['list'][0][key] = None
    with pytest.raises(WarpImportError, match=rf'\({key}, '):
        normalize(old)


def test_conflicting_id_keeps_existing_and_enriches_missing_fields(files):
    source, target = files
    incoming = data((1, 2, 3))
    incoming['list'][0].update(name='其他角色', item_type='光锥', gacha_id='2001')
    put(source, incoming)
    plan = prepare_import(source, target)
    assert (plan.added_count, plan.duplicate_count) == (1, 2)
    rows = {r['id']: r for r in plan.data['list']}
    assert rows['1']['name'] == '三月七' and rows['1']['item_type'] == '角色' and rows['1']['gacha_id'] == '2001'
    assert '3' in rows


def test_changed_after_preview(files):
    source, target = files
    plan = prepare_import(source, target)
    put(target, data((4,)))
    before = target.read_bytes()
    with pytest.raises(WarpImportError, match='发生变化'):
        publish(plan)
    assert target.read_bytes() == before


@pytest.mark.parametrize('operation', ['replace', 'fsync'])
def test_failed_write_keeps_original(files, operation):
    source, target = files
    plan = prepare_import(source, target)
    with patch('module.gacha.records.os.' + operation, side_effect=OSError('disk error')):
        with pytest.raises(OSError):
            publish(plan)
    assert target.read_bytes() == plan.original
    assert not list(target.parent.glob('*.tmp'))


def test_bad_existing_file_never_overwritten(files):
    source, target = files
    target.write_bytes(b'{invalid')
    with pytest.raises(ValueError):
        prepare_import(source, target)
    assert target.read_bytes() == b'{invalid'


def test_mutation_before_replace(files):
    source, target = files
    plan = prepare_import(source, target)
    calls = []
    def concurrent(plan):
        calls.append(1)
        if len(calls) == 2:
            put(target, data((99,)))
        unchanged(plan)
    with pytest.raises(WarpImportError):
        publish(plan, check=concurrent)
    assert json.loads(target.read_bytes())['list'][0]['id'] == '99'


def test_explicit_replace_keeps_exact_backup(files):
    source, target = files
    before = target.read_bytes()
    plan = prepare_import(source, target, mode='replace')
    assert plan.mode == 'replace' and plan.removed_count == 1
    backup = publish(plan)
    assert backup.read_bytes() == before
    assert [r['id'] for r in json.loads(target.read_bytes())['list']] == ['2', '3']


def test_replace_allows_conflict_and_locale_change(files):
    source, target = files
    incoming = data(); incoming['list'][0]['name'] = 'March 7th'
    incoming['info']['lang'] = 'en-us'
    incoming['info']['region_time_zone'] = -5
    put(source, incoming)
    plan = prepare_import(source, target, mode='replace')
    publish(plan)
    assert json.loads(target.read_bytes()) == incoming


def test_explicit_replace_can_change_single_account(files):
    source, target = files
    before = target.read_bytes()
    put(source, data(uid='100000002'))
    plan = prepare_import(source, target, mode='replace')
    assert plan.existing_uid == '100000001'
    backup = publish(plan)
    assert backup.read_bytes() == before
    assert json.loads(target.read_bytes())['info']['uid'] == '100000002'


def test_replace_write_failure_preserves_original(files):
    source, target = files
    plan = prepare_import(source, target, mode='replace')
    with patch('module.gacha.records.os.replace', side_effect=OSError('locked')):
        with pytest.raises(OSError):
            publish(plan)
    assert target.read_bytes() == plan.original
    assert next(target.parent.glob('*.bak')).read_bytes() == plan.original


def test_unknown_mode(files):
    source, target = files
    with pytest.raises(ValueError, match='Unknown import mode'):
        prepare_import(source, target, mode='unknown')


def test_replace_unreadable_file_backups_raw_bytes(files):
    source, target = files
    target.write_bytes(b'{broken')
    plan = prepare_import(source, target, mode='replace')
    assert plan.existing_unreadable
    backup = publish(plan)
    assert backup.read_bytes() == b'{broken'
    assert len(json.loads(target.read_bytes())['list']) == 2
