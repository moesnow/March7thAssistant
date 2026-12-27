// node --test .github/scripts/readme-avatar.test.mjs，全程用本地图片和内存响应。
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createAvatarRegistry} from './readme-avatar-registry.mjs';
import {avatarAt, imagesAt, sync, verifyAvatar} from './readme-avatar.mjs';

const ordinary = {path: 'current.png', mode: '100644', type: 'blob', sha: '71993c516435ac1b94c8208cde01dc6962ce8287', size: 65634};
const christmas = {...ordinary, sha: '77cd1725d59d08842b7e4d296246be4b8adb8623', size: 103695};
const normal = [
  ordinary,
  {...ordinary, path: 'desktop.png', sha: 'fe04298cc4ce3a24dffcc46d457e4472f27496a3', size: 1285980},
  {...ordinary, path: 'android.png', sha: '3120578f06c35cbc3ed35a95f27859aa40abd237', size: 1413239},
];
const festive = [
  christmas,
  {...ordinary, path: 'desktop.png', sha: 'fd4f4eaa279f649c9d90b43165d86c6a9a00a61e', size: 1327710},
  {...ordinary, path: 'android.png', sha: 'ce06aea5b4ad1cdcf43cfa6eea9de9f596d53c20', size: 1508368},
];
const treeFor = files => files.map(({path, mode, type, sha}) => ({path, mode, type, sha}));
const start = new Date('2026-12-23T16:00:00Z');
const end = new Date('2026-12-27T16:00:00Z');
const env = {
  GITHUB_REPOSITORY: 'moesnow/March7thAssistant', GITHUB_REF: 'refs/heads/main',
  GITHUB_EVENT_NAME: 'schedule', GITHUB_SHA: 'main-head', GH_TOKEN: 'offline',
};
const head = {object: {sha: env.GITHUB_SHA}};
const ref = 'refs/heads/assets/readme-avatar';
const api = 'https://api.github.com/repos/moesnow/March7thAssistant/git/';
const result = {ref, object: {type: 'commit', sha: 'new-commit'}};
const publish = [{sha: 'new-tree'}, {sha: 'new-commit'}, result];

function existing(files, sha = 'old-commit') {
  const tree = Array.isArray(files) ? files : [files];
  return [{ref, object: {sha, type: 'commit'}}, {tree: {sha: 'old-tree'}}, {tree, truncated: false}];
}

function fixture(responses, times = [start], avatars) {
  const calls = [];
  const options = {
    avatars,
    sleep: async () => {},
    now: () => times.length > 1 ? times.shift() : times[0],
    request: async (url, init) => {
      calls.push({url, method: init.method, body: init.body && JSON.parse(init.body)});
      const next = responses.shift();
      if (next instanceof Error) throw next;
      if (next instanceof Response) return next;
      return typeof next === 'number' ? new Response(null, {status: next}) : Response.json(next);
    },
  };
  return {calls, run: (mode, changes) => sync(mode, {...env, ...changes}, options)};
}

test('北京时间 12 月 24 日进入、28 日恢复，其他日期均为日常', () => {
  function check(date, expected) {
    const {avatar, desktop, android} = imagesAt(date);
    assert.equal(avatarAt(date), avatar);
    assert.deepEqual([avatar, desktop, android].map(image => [image.sha, image.bytes.length]),
                     expected.map(file => [file.sha, file.size]));
  }
  for (const boundary of [start, end]) {
    check(new Date(+boundary - 1), boundary === start ? normal : festive);
    check(boundary, boundary === start ? festive : normal);
  }
  for (let day = Date.UTC(2026, 0, 1); day < Date.UTC(2029, 0, 1); day += 86400000) {
    const date = new Date(day);
    const expected = date.getUTCMonth() === 11 && [24, 25, 26, 27].includes(date.getUTCDate());
    check(date, expected ? festive : normal);
  }
});

// 以下两项只用于离线测试，不进入正式活动表。按北京时间，1 月 1 日两项活动重叠，2 日只剩低优先级活动。
const daily = imagesAt(end);
const base = {label: '通用图', sha: 'base', bytes: Buffer.from('base')};
const special = {label: '年度图', sha: 'special', bytes: Buffer.from('special')};
const other = {label: '另一活动', sha: 'other', bytes: Buffer.from('other')};
const first = {
  id: 'first', priority: 2, active: ({month, day}) => month === 1 && day === 1,
  avatar: base, variant: ({year}) => String(year), variants: {2027: {avatar: special}},
};
const second = {
  id: 'second', priority: 1, active: ({month, day}) => month === 1 && day <= 2, avatar: other,
};
const jan1 = new Date('2026-12-31T16:00:00Z');
const jan2 = new Date('2027-01-01T16:00:00Z');
const jan3 = new Date('2027-01-02T16:00:00Z');

test('活动 ID 和优先级各自唯一，优先级必须为整数', () => {
  assert.throws(() => createAvatarRegistry(daily, [first, {...second, id: first.id}]), /ID/);
  for (const priority of [first.priority, 1.5, undefined]) {
    assert.throws(() => createAvatarRegistry(daily, [first, {...second, priority}]), /优先级/);
  }
});

test('按北京时间先选活动再选变体，调换顺序不影响结果，缺变体用本活动通用图', () => {
  const lower = {...second, variant: () => assert.fail('不应计算落选活动的变体')};
  for (const activities of [[first, lower], [lower, first]]) {
    const avatars = createAvatarRegistry(daily, activities);
    assert.equal(avatars.avatarAt(new Date(+jan1 - 1)), daily.avatar);
    assert.equal(avatars.avatarAt(jan1), special);
    assert.equal(avatars.avatarAt(new Date('2027-12-31T16:00:00Z')), base);
  }
  const inherited = {...first, variant: () => 'constructor'};
  assert.equal(createAvatarRegistry(daily, [inherited]).avatarAt(jan1), base);
});

test('同一活动按用途独立回退，变体缺项用本活动通用图，活动缺项用日常图', () => {
  const {desktop, android} = imagesAt(start);
  const high = {...first, desktop, variants: {2027: {avatar: special}, 2028: {android}}};
  const low = {...second, android};
  const avatars = createAvatarRegistry(daily, [low, high]);
  assert.deepEqual(avatars.imagesAt(jan1), {avatar: special, desktop, android: daily.android});
  assert.deepEqual(avatars.imagesAt(new Date('2027-12-31T16:00:00Z')), {avatar: base, desktop, android});
  assert.deepEqual(avatars.imagesAt(jan2), {avatar: other, desktop: daily.desktop, android});
  assert.deepEqual(avatars.imagesAt(jan3), daily);
});

test('变体、活动通用图和日常图均可作为上一张图，切换和恢复无需另列白名单', async () => {
  const avatars = createAvatarRegistry(daily, [second, first]);
  for (const [before, time, target] of [
    [daily.avatar, jan1, special], [special, jan2, other], [other, jan3, daily.avatar], [base, jan2, other],
  ]) {
    const old = {...ordinary, sha: before.sha, size: before.bytes.length};
    const {calls, run} = fixture([...existing([old, ...normal.slice(1)]), head, ...publish], [time], avatars);
    assert.equal(await run('apply'), true);
    assert.equal(calls[4].body.tree[0].sha, target.sha);
    assert.ok(calls[5].body.message.includes(target.label));
    assert.equal(calls[6].body.force, false);
  }
  for (const file of [christmas, {...ordinary, sha: special.sha, size: 1}]) {
    const {calls, run} = fixture(existing(file), [jan1], avatars);
    await assert.rejects(run('apply'), /停止自动覆盖/);
    assert.ok(calls.every(c => c.method === 'GET'));
  }
});

test('只有年度桌面图变化时也会发布、核对提交说明并在跨日后恢复', async () => {
  const avatars = createAvatarRegistry(daily, [{
    id: 'preview', priority: 1, active: first.active, variant: first.variant, variants: {2027: {desktop: special}},
  }]);
  const files = [ordinary, {...normal[1], sha: special.sha, size: special.bytes.length}, normal[2]];
  const {calls, run} = fixture([...existing(normal), head, ...publish,
                                ...existing(files), head, ...publish], [jan1, jan1, jan2], avatars);
  assert.equal(await run('apply'), true);
  assert.deepEqual(calls[4].body.tree, treeFor(files));
  assert.equal(calls[5].body.message, 'chore: 更新 README 图片（日常、年度图）');
  assert.deepEqual(calls.at(-3).body.tree, treeFor(normal));
  assert.equal(calls.at(-2).body.message, 'chore: 更新 README 图片（日常）');
});

test('更新跨过两个活动的切换点时重新选图，公开地址按同一注册表核验', async () => {
  const avatars = createAvatarRegistry(daily, [first, second]);
  const {calls, run} = fixture([...existing(ordinary), head, ...publish.slice(0, 2),
    ...existing(ordinary), head, ...publish], [jan1, jan2], avatars);
  assert.equal(await run('apply'), true);
  assert.deepEqual(calls.filter(c => c.url === api + 'trees').map(c => c.body.tree[0].sha), [special.sha, other.sha]);
  assert.equal(calls.filter(c => c.method === 'PATCH').length, 1);
  await verifyAvatar({
    avatars, now: () => jan2, sleep: async () => {},
    request: async url => png(rawImages(avatars.imagesAt(jan2))[url]),
  });
});

test('拒绝 fork、其他分支、PR 和无凭据调用', async () => {
  const {calls, run} = fixture([]);
  for (const changes of [{GITHUB_REPOSITORY: 'fork/March7thAssistant'}, {GITHUB_REF: 'refs/heads/topic'},
                         {GITHUB_EVENT_NAME: 'pull_request'}, {GH_TOKEN: ''}]) {
    await assert.rejects(run('apply', changes), /只允许/);
  }
  assert.equal(calls.length, 0);
});

test('合入、定时和手动均可初始化，检查作业全程只读', async () => {
  for (const event of ['push', 'schedule', 'workflow_dispatch']) {
    const {calls, run} = fixture([404, ...existing(normal), ...existing(christmas), ...existing(festive)]);
    assert.equal(await run('check', {GITHUB_EVENT_NAME: event}), true);
    assert.equal(await run('check'), true);
    assert.equal(await run('check'), true);
    assert.equal(await run('check'), false);
    assert.ok(calls.every(c => c.method === 'GET'));
  }
});

test('首发只建立含当天三张图片的独立根提交，最后一步才创建分支', async () => {
  for (const date of [start, end]) {
    const {calls, run} = fixture([404, head, ...publish], [date]);
    assert.equal(await run('apply', {GITHUB_EVENT_NAME: 'push'}), true);
    assert.deepEqual(calls.map(c => c.method + ' ' + c.url), [
      'GET ' + api + 'ref/heads/assets/readme-avatar', 'GET ' + api + 'ref/heads/main',
      'POST ' + api + 'trees', 'POST ' + api + 'commits', 'POST ' + api + 'refs',
    ]);
    assert.deepEqual(calls[2].body, {tree: treeFor(date === start ? festive : normal)});
    assert.equal(calls[3].body.tree, 'new-tree');
    assert.deepEqual(calls[3].body.parents, []);
    assert.deepEqual(calls[4].body, {ref, sha: 'new-commit'});
  }
});

test('仅有已审核头像的旧分支一次快进补齐三图，头像相同也执行迁移', async () => {
  for (const legacy of [ordinary, christmas]) {
    const {calls, run} = fixture([...existing(legacy), head, ...publish, ...existing(festive)]);
    assert.equal(await run('apply'), true);
    assert.deepEqual(calls[4].body.tree, treeFor(festive));
    assert.deepEqual(calls[5].body.parents, ['old-commit']);
    assert.equal(calls[6].body.force, false);
    assert.equal(await run('apply'), false);
    assert.equal(calls.filter(c => c.method === 'PATCH').length, 1);
  }
});

test('任一用途单独落后也更新完整三图，无变化时不依赖树的顺序', async () => {
  for (const i of [0, 1, 2]) {
    const old = festive.map((file, index) => index === i ? normal[i] : file);
    const {calls, run} = fixture([...existing(old), head, ...publish, ...existing([...festive].reverse())]);
    assert.equal(await run('apply'), true);
    assert.deepEqual(calls[4].body.tree, treeFor(festive));
    assert.equal(await run('apply'), false);
    assert.equal(calls.filter(c => c.method === 'PATCH').length, 1);
  }
});

test('更新只按核验过的提交快进，重复运行不写入', async () => {
  const {calls, run} = fixture([...existing(normal), head, ...publish, ...existing(festive, 'new-commit')]);
  assert.equal(await run('apply'), true);
  assert.equal(calls[1].url, api + 'commits/old-commit');
  assert.equal(calls[2].url, api + 'trees/old-tree');
  assert.deepEqual(calls[4].body.tree, treeFor(festive));
  assert.deepEqual(calls[5].body.parents, ['old-commit']);
  assert.deepEqual(calls[6], {method: 'PATCH', url: api + 'refs/heads/assets/readme-avatar',
                            body: {sha: 'new-commit', force: false}});
  assert.equal(await run('apply'), false);
  assert.ok(calls.slice(7).every(c => c.method === 'GET'));
});

test('初始化期间跨日，发布前重新选图，发布后跨日只补一次快进', async () => {
  const early = fixture([404, head, ...publish.slice(0, 2), 404, head, ...publish], [start, end]);
  assert.equal(await early.run('apply'), true);
  assert.equal(early.calls.filter(c => c.url === api + 'refs').length, 1);
  assert.deepEqual(early.calls.at(-3).body.tree, treeFor(normal));

  const late = fixture([404, head, ...publish, ...existing(festive), head, ...publish], [start, start, end]);
  assert.equal(await late.run('apply'), true);
  assert.deepEqual(late.calls.at(-3).body.tree, treeFor(normal));
  assert.equal(late.calls.at(-1).method, 'PATCH');
});

test('建分支冲突或丢失回执时先重读，已有正确图片就结束', async () => {
  for (const error of [409, 422, new Error('offline'), new Response('{')]) {
    const {calls, run} = fixture([404, head, ...publish.slice(0, 2), error, ...existing(festive)]);
    assert.equal(await run('apply'), false);
    assert.equal(calls.filter(c => c.url === api + 'refs').length, 1);
    assert.ok(calls.slice(5).every(c => c.method === 'GET'));
  }
});

test('并发写入陌生文件后拒绝覆盖，断网重试最多三次', async () => {
  for (const before of [[404], existing(ordinary)]) {
    const {calls, run} = fixture([...before, head, ...publish.slice(0, 2), 422,
                                  ...existing({...ordinary, sha: 'unknown'})]);
    await assert.rejects(run('apply'), /停止自动覆盖/);
    assert.equal(calls.filter(c => c.url.startsWith(api + 'refs')).length, 1);
  }
  const {calls, run} = fixture([503, 503, 503]);
  await assert.rejects(run('apply'), /503/);
  assert.equal(calls.length, 3);
});

test('权限、引用、树读取或主线异常时终止，不将其他 404 当作缺分支', async () => {
  const [branch, commit] = existing(ordinary);
  for (const responses of [[403], [null], [404, 403], [404, 404], [404, {object: {sha: 'later'}}],
                           [{...branch, ref: 'refs/heads/main'}], [branch, 404], [branch, commit, 404],
                           [branch, commit, {tree: [ordinary], truncated: true}],
                           [branch, commit, {tree: [ordinary, christmas]}], [branch, commit, {tree: []}],
                           existing({...ordinary, path: 'other.png'}), existing({...ordinary, mode: '120000'}),
                           existing({...ordinary, size: 1}), existing({...ordinary, sha: 'unknown'}),
                           [...existing(ordinary), {object: {sha: 'later'}}]]) {
    const {calls, run} = fixture(responses);
    await assert.rejects(run('apply'));
    assert.ok(calls.every(c => c.method === 'GET'));
  }
  await assert.rejects(fixture([404, head, ...publish.slice(0, 2), 403]).run('apply'), /403/);
  await assert.rejects(fixture([404, head, ...publish.slice(0, 2), branch]).run('apply'), /回执/);
  for (const replies of [[{}], [{sha: 'new-tree'}, {}]]) {
    const {calls, run} = fixture([404, head, ...replies]);
    await assert.rejects(run('apply'), /回执/);
    assert.ok(calls.every(c => !c.url.startsWith(api + 'refs')));
  }
});

test('拒绝残缺、重复、额外文件及跨用途替换，逐项核对文件长度和 Git 对象', async () => {
  const [avatar, desktop, android] = normal;
  const invalid = [[desktop], [android], [avatar, desktop], [avatar, android], [desktop, android],
    [avatar, desktop, desktop], [...normal, {...avatar, path: 'extra.png'}],
    [{...desktop, path: 'current.png'}], [avatar, {...desktop, path: 'android.png'}, {...android, path: 'desktop.png'}]];
  for (const role of [0, 1, 2]) {
    for (const change of [{mode: '120000'}, {type: 'tree'}, {sha: 'unknown'}, {size: 1}, {size: undefined}]) {
      invalid.push(normal.map((file, i) => i === role ? {...file, ...change} : file));
    }
  }
  for (const files of invalid) {
    const {calls, run} = fixture(existing(files));
    await assert.rejects(run('apply'), /停止自动覆盖/);
    assert.ok(calls.every(c => c.method === 'GET'));
  }
});

test('旧分支迁移遇到冲突时重读三图，只从新核验的父提交快进', async () => {
  const {calls, run} = fixture([...existing(ordinary), head, ...publish.slice(0, 2), 409,
                                ...existing(normal, 'updated'), head, ...publish]);
  assert.equal(await run('apply'), true);
  assert.deepEqual(calls.at(-2).body.parents, ['updated']);
  assert.deepEqual(calls.at(-3).body.tree, treeFor(festive));
  assert.ok(calls.filter(c => c.method === 'PATCH').every(c => c.body.force === false));
});

const raw = 'https://raw.githubusercontent.com/moesnow/March7thAssistant/' + ref + '/';
function rawImages({avatar, desktop, android}) {
  return {[raw + 'current.png']: avatar.bytes, [raw + 'desktop.png']: desktop.bytes, [raw + 'android.png']: android.bytes};
}

function png(bytes, type = 'image/png') {
  return new Response(bytes, {headers: {'Content-Type': type}});
}

test('三个固定地址匿名验收，短暂 404 或旧缓存只重读未通过的图片', async () => {
  const urls = [];
  const expected = rawImages(imagesAt(start));
  const stale = raw + 'desktop.png';
  await verifyAvatar({
    now: () => start, sleep: async () => {},
    request: async (url, options) => {
      urls.push(url);
      if (options.headers || options.method || options.redirect !== 'error') throw new Error('必须匿名直读');
      if (url === stale && urls.length === 2) return new Response(null, {status: 404});
      if (url === stale && urls.length === 4) return png(daily.desktop.bytes);
      return png(expected[url]);
    },
  });
  assert.deepEqual(urls, [...Object.keys(expected), stale, stale]);
});

test('验收期间跨日不能以昨日三图报成功', async () => {
  const urls = [];
  await verifyAvatar({
    now: () => urls.length < 3 ? start : end, sleep: async () => {},
    request: async url => {
      urls.push(url);
      return png(rawImages(urls.length <= 3 ? imagesAt(start) : daily)[url]);
    },
  });
  const names = Object.keys(rawImages(daily));
  assert.deepEqual(urls, [...names, ...names]);
});

test('任一公开地址内容或类型持续错误均不能报告成功', async () => {
  const expected = rawImages(imagesAt(start));
  for (const bad of Object.keys(expected)) {
    const reads = [];
    await assert.rejects(verifyAvatar({
      now: () => start, sleep: async () => {},
      request: async url => {
        reads.push(url);
        if (url !== bad) return png(expected[url]);
        return bad.endsWith('android.png') ? png(expected[url], 'text/html') : png(rawImages(daily)[url]);
      },
    }), error => error.message.includes(bad.split('/').at(-1)) && /公开图片|未返回 PNG/.test(error.message));
    assert.deepEqual(reads, [...Object.keys(expected), bad, bad]);
  }
});
