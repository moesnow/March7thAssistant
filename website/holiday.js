// 三个入口共用换装逻辑。文档与 404 页不加载首页的车票、交互和样式。
function loadHomeStyle() {
  return new Promise((resolve, reject) => {
    const style = document.createElement('link');
    style.rel = 'stylesheet';
    style.fetchPriority = 'low';
    style.href = '/website/christmas.css?v=1';
    style.media = 'print';
    style.onload = () => {
      style.media = 'all';
      resolve();
    };
    style.onerror = reject;
    document.head.appendChild(style);
  });
}

export async function start(isChristmas) {
  const art = document.querySelector('.hero .art');
  let hang;
  if (art) {
    const [home] = await Promise.all([import('./christmas.js?v=1'), loadHomeStyle()]);
    // 下载样式和脚本时不阻塞首屏。立绘先显示，解码失败也不能阻止其他内容。
    const hero = art.querySelector('.chibi');
    if (!hero.complete) {
      await new Promise(resolve => {
        hero.addEventListener('load', resolve, { once: true });
        hero.addEventListener('error', resolve, { once: true });
      });
    }
    hang = home.setup(art);
  }
  const root = document.documentElement;
  const dark = window.matchMedia('(prefers-color-scheme: dark)');
  const assets = '/assets/app/images/christmas/';
  const icon = document.querySelector('link[rel="icon"]');
  const dailyIcon = icon.getAttribute('href');
  const dailySizes = icon.getAttribute('sizes');
  const mascots = '.art .chibi, .ph-hero picture img, .peek img, .gift img, .not-found picture img, main > picture img';
  const overview = document.querySelector('.desktop-shot');
  const festiveShot = document.createElement('source');
  if (overview) {
    // 让 picture 沿用原生懒加载。节日截图不可用时退回日常的响应式图片。
    festiveShot.type = 'image/webp';
    overview.querySelector('img').addEventListener('error', () => festiveShot.remove());
  }
  let mode = '', avatar, ornament, unhang;

  // 下载区的插画按需加载，Docsify 的 404 插画也可能在路由切换后才出现。
  function fitHat(img) {
    img.parentElement.classList.toggle('with-hat', !!mode && img.naturalWidth > 0);
  }

  function onPicture(event) {
    if (event.target.matches?.(mascots)) fitHat(event.target);
  }

  function refresh() {
    const now = new Date();
    const next = isChristmas(now) ? (dark.matches ? 'dark' : 'light') : '';
    if (mode === next) return;
    mode = next;
    root.classList.toggle('christmas', !!mode);
    document.querySelectorAll(mascots).forEach(fitHat);
    if (unhang) unhang();
    unhang = ornament = null;
    for (const name of ['crown', 'flake', 'banner', 'pom']) {
      const key = '--christmas-' + name;
      const base = name === 'flake' ? assets : '/website/img/christmas-';
      if (mode) root.style.setProperty(key, 'url("' + base + mode + '-' + name + '.webp?v=1")');
      else root.style.removeProperty(key);
    }
    if (overview) {
      if (mode) {
        festiveShot.srcset = '/website/img/app-home-christmas-' + mode + '.webp?v=1';
        if (!festiveShot.isConnected) overview.prepend(festiveShot);
      } else {
        festiveShot.remove();
      }
    }
    if (!mode) {
      avatar = null;
      root.style.removeProperty('--christmas-avatar');
      icon.href = dailyIcon;
      icon.sizes = dailySizes;
      return;
    }

    // 图片加载成功才替换。跨日或改主题后，旧请求不能覆盖当前显示。
    if (!avatar) {
      avatar = new Image();
      avatar.fetchPriority = 'low';
      avatar.onload = function () {
        if (this !== avatar) return;
        if (!isChristmas(new Date())) return refresh();
        root.style.setProperty('--christmas-avatar', 'url("' + this.src + '")');
        icon.sizes = '128x128';
        icon.href = this.src;
      };
      avatar.src = '/website/img/christmas-avatar.webp?v=1';
    }
    if (art && window.ResizeObserver) {
      ornament = new Image();
      ornament.fetchPriority = 'low';
      ornament.onload = function () {
        if (this !== ornament) return;
        if (!isChristmas(new Date())) return refresh();
        unhang = hang(this);
      };
      ornament.src = assets + mode + '-ornament.webp?v=1';
    }
  }

  document.addEventListener('load', onPicture, true);
  document.addEventListener('error', onPicture, true);
  if (dark.addEventListener) dark.addEventListener('change', refresh);
  return refresh;
}
