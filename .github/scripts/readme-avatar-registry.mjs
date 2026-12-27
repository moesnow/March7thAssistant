// README 头像和两张展示图共用活动表，按北京时间选择。
import {createHash} from 'node:crypto';
import {readFileSync} from 'node:fs';

export const filenames = {avatar: 'current.png', desktop: 'desktop.png', android: 'android.png'};
const roles = Object.keys(filenames);
const calendar = new Intl.DateTimeFormat('en-US', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: 'numeric', day: 'numeric',
});

function source(label, path, digest) {
  const bytes = readFileSync(new URL('../../' + path, import.meta.url));
  if (createHash('sha256').update(bytes).digest('hex') !== digest) {
    throw new Error('README 图片已变化，需要重新审核 ' + path);
  }
  // 沿用主线已审核图片的 Git 对象，无需再次上传二进制内容。
  const sha = createHash('sha1').update('blob ' + bytes.length + '\0').update(bytes).digest('hex');
  return {label, sha, bytes};
}

export function createAvatarRegistry(ordinary, activities) {
  const ids = new Set();
  const priorities = new Set();
  // 旧图可以来自其他活动或年度变体，但只能用于各自登记的文件名。
  const approved = new Map();
  for (const role of roles) {
    const image = ordinary[role];
    approved.set(filenames[role], new Map([[image.sha, image.bytes.length]]));
  }
  for (const activity of activities) {
    const {id, priority, variants = {}} = activity;
    if (!id || ids.has(id)) throw new Error('活动 ID 为空或重复：' + id);
    if (!Number.isInteger(priority) || priorities.has(priority)) throw new Error('活动优先级应为唯一整数：' + priority);
    ids.add(id);
    priorities.add(priority);
    for (const group of [activity, ...Object.values(variants)]) {
      for (const role of roles) {
        const image = group[role];
        if (image) approved.get(filenames[role]).set(image.sha, image.bytes.length);
      }
    }
  }

  const ordered = [...activities].sort((a, b) => b.priority - a.priority);
  function imagesAt(instant) {
    const date = Object.fromEntries(calendar.formatToParts(instant)
      .filter(part => part.type !== 'literal').map(part => [part.type, Number(part.value)]));
    const winner = ordered.find(activity => activity.active(date));
    if (!winner) return ordinary;
    const key = winner.variant?.(date);
    const variant = key != null && Object.hasOwn(winner.variants ?? {}, key) ? winner.variants[key] : null;
    // 先确定唯一活动，再逐项回退。缺图时不借用其他活动的素材。
    return Object.fromEntries(roles.map(role => [role, variant?.[role] ?? winner[role] ?? ordinary[role]]));
  }

  function accepts(file) {
    return Number.isInteger(file.size) && approved.get(file.path)?.get(file.sha) === file.size;
  }

  return {imagesAt, avatarAt: instant => imagesAt(instant).avatar, accepts};
}

const ordinary = {
  avatar: source('日常', 'assets/screenshot/March7th.png',
    '7fd8a34a5fbeeb7d130cac8bec237883b177ff6434d7f67ecdf0bf47f2381a66'),
  desktop: source('日常', 'assets/screenshot/README.png',
    '6780d49b72c044ce628320da034b545adc97272e112751e419371fc69b619855'),
  android: source('日常', 'assets/screenshot/README_Android.png',
    '23ddbf160cd03cca24d4521bc7582aaa121819282c90a56cd120756031d8ca3f'),
};

export const registry = createAvatarRegistry(ordinary, [
  {
    id: 'christmas',
    priority: 20,
    active: ({month, day}) => month === 12 && day >= 24 && day <= 27,
    avatar: source('圣诞', 'Android/app/src/main/res/drawable-nodpi/christmas_brand_logo.png',
      'e736e4110a7aee9d5a5fb567a32aac8f9e273eccf908913dab7bec9281ec4905'),
    desktop: source('圣诞', 'website/img/readme-desktop-christmas.png',
      '4b8802a7c226d0ef47bc6e4c9ba8c59235a72cca3e496dac7805e1a67969746b'),
    android: source('圣诞', 'website/img/readme-android-christmas.png',
      '2eca05a51cbb21f675ddec182346ce4efb8f6e2e08b1a00c54a220698ba7c810'),
  },
]);
