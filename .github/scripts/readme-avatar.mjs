// 仅在上游 main 运行。三张图片在同一提交中发布，不继承主线文件。
import {setTimeout as delay} from 'node:timers/promises';
import {pathToFileURL} from 'node:url';
import {filenames, registry} from './readme-avatar-registry.mjs';

export const {avatarAt, imagesAt} = registry;

const repo = 'moesnow/March7thAssistant';
const branch = 'assets/readme-avatar';
const roles = Object.keys(filenames);
const ref = 'refs/heads/' + branch;
const rawBase = 'https://raw.githubusercontent.com/' + repo + '/' + ref + '/';

function sameImages(before, target) {
  return roles.every(role => before?.[role]?.sha === target[role].sha);
}

class Retry extends Error {}

export async function sync(mode, env, {request = fetch, now = () => new Date(), sleep = delay, avatars = registry} = {}) {
  if (!['check', 'apply'].includes(mode) || env.GITHUB_REPOSITORY !== repo ||
      env.GITHUB_REF !== 'refs/heads/main' || !['push', 'schedule', 'workflow_dispatch'].includes(env.GITHUB_EVENT_NAME) ||
      !env.GITHUB_SHA || !env.GH_TOKEN) {
    throw new Error('只允许上游 main 合入、定时或手动运行');
  }

  async function api(path, method = 'GET', body) {
    let response;
    try {
      response = await request('https://api.github.com/repos/' + repo + '/git/' + path, {
        method,
        redirect: 'error',
        signal: AbortSignal.timeout(15000),
        headers: {
          Authorization: 'Bearer ' + env.GH_TOKEN,
          Accept: 'application/vnd.github+json',
          'Content-Type': 'application/json',
        },
        body: body && JSON.stringify(body),
      });
    } catch {
      throw new Retry('GitHub API 请求未完成');
    }
    // 只有目标分支自身的 404 才表示需要初始化，不能把权限或对象读取失败当成空仓库。
    if (response.status === 404 && path === 'ref/heads/' + branch) return null;
    if ([408, 409, 429].includes(response.status) || response.status >= 500 ||
        (response.status === 422 && path.startsWith('refs'))) {
      throw new Retry('GitHub API ' + response.status + '，请检查并发写入或分支规则');
    }
    if (!response.ok) throw new Error('GitHub API ' + response.status + '，请检查分支和权限');
    const data = await response.json().catch(() => { throw new Retry('GitHub API 回执不完整'); });
    if (!data || typeof data !== 'object') throw new Error('GitHub API 回执异常');
    return data;
  }

  async function current() {
    const head = await api('ref/heads/' + branch);
    if (head === null) return null;
    if (head.ref !== ref || head.object?.type !== 'commit' || !head.object.sha) {
      throw new Error('资源分支引用异常');
    }
    // 按同一提交核对完整文件树。不能用主线快照、额外文件或符号链接初始化资源分支。
    const commit = await api('commits/' + head.object.sha);
    const {tree, truncated} = await api('trees/' + commit.tree.sha);
    // 唯一可迁移的旧布局是单个已审核的 current.png。三图布局逐项查找，不依赖树的返回顺序。
    const expected = tree?.length === 1 ? ['avatar'] : roles;
    const images = {};
    const invalid = '资源分支应仅含已审核的三张图片或旧版 current.png，停止自动覆盖';
    if (truncated !== false || !Array.isArray(tree) || tree.length !== expected.length) throw new Error(invalid);
    for (const role of expected) {
      const file = tree.find(entry => entry?.path === filenames[role]);
      if (file?.type !== 'blob' || file.mode !== '100644' || !avatars.accepts(file)) throw new Error(invalid);
      images[role] = file;
    }
    return {head: head.object.sha, images};
  }

  for (let attempt = 1; ; attempt++) {
    try {
      const before = await current();
      const target = avatars.imagesAt(now());
      if (sameImages(before?.images, target)) return false;
      if (mode === 'check') return true;

      const main = await api('ref/heads/main');
      if (main.object.sha !== env.GITHUB_SHA) throw new Error('main 已前进，请在最新版本重新运行');
      const tree = await api('trees', 'POST', {
        tree: roles.map(role => ({path: filenames[role], mode: '100644', type: 'blob', sha: target[role].sha})),
      });
      if (!tree.sha) throw new Error('缺少图片文件树回执');
      const labels = new Set(roles.map(role => target[role].label));
      const commit = await api('commits', 'POST', {
        message: 'chore: 更新 README 图片（' + [...labels].join('、') + '）',
        tree: tree.sha,
        parents: before ? [before.head] : [],
      });
      if (!commit.sha) throw new Error('缺少图片提交回执');
      if (!sameImages(avatars.imagesAt(now()), target)) throw new Retry('准备图片时跨日');

      // 最后一步才发布。首次只创建，已有分支仅允许从刚核对过的提交快进。
      const result = before
        ? await api('refs/heads/' + branch, 'PATCH', {sha: commit.sha, force: false})
        : await api('refs', 'POST', {ref, sha: commit.sha});
      if (result.ref !== ref || result.object?.sha !== commit.sha) {
        throw new Error('分支回执与目标图片不符，请复核资源分支');
      }
      if (!sameImages(avatars.imagesAt(now()), target)) throw new Retry('写入期间跨日');
      return true;
    } catch (error) {
      // 发布冲突或回执丢失时先重读分支，禁止强推和盲目重放。
      if (!(error instanceof Retry) || attempt >= 3) throw error;
      await sleep(2000 * attempt);
    }
  }
}

// 按 README 的固定地址匿名验收。CDN 缓存迟到时只重读图片，不触发重复提交。
export async function verifyAvatar({request = fetch, now = () => new Date(), sleep = delay, avatars = registry} = {}) {
  const verified = {};
  for (let attempt = 1; ; attempt++) {
    const target = avatars.imagesAt(now());
    const failures = [];
    for (const role of roles) {
      if (verified[role]?.sha === target[role].sha) continue;
      const name = filenames[role];
      try {
        const response = await request(rawBase + name, {redirect: 'error', signal: AbortSignal.timeout(15000)});
        if (!response.ok || response.headers.get('content-type')?.split(';')[0] !== 'image/png') {
          throw new Error('未返回 PNG，HTTP ' + response.status);
        }
        const bytes = Buffer.from(await response.arrayBuffer());
        if (!bytes.equals(target[role].bytes)) throw new Error('公开图片与北京时间当天源图不符，请检查缓存');
        verified[role] = target[role];
      } catch (error) {
        failures.push(name + ' ' + error.message);
      }
    }
    if (!failures.length && sameImages(verified, avatars.imagesAt(now()))) return;
    if (attempt >= 3) throw new Error(failures.join('，') || '核验图片时跨日，请重新检查');
    await sleep(5000 * attempt);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const mode = process.argv[2];
  const changed = await sync(mode, process.env);
  if (!changed || mode === 'apply') await verifyAvatar();
  console.log('changed=' + changed);
}
