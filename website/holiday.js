// 官网和文档站按访客设备的当地日期切换，与客户端圣诞日历一致。
(function () {
  'use strict';

  function isChristmas(date) {
    return date.getMonth() === 11 && date.getDate() >= 24 && date.getDate() < 28;
  }

  function nextMidnight(date) {
    const next = new Date(date);
    next.setHours(24, 0, 0, 0);
    return next;
  }

  const root = document.documentElement;
  const dark = window.matchMedia('(prefers-color-scheme: dark)');
  const assets = '/assets/app/images/christmas/';
  const icon = document.querySelector('link[rel="icon"]');
  const dailyIcon = icon.getAttribute('href');
  const dailySizes = icon.getAttribute('sizes');
  const art = document.querySelector('.hero .art');
  const mascots = '.art .chibi, .ph-hero picture img, .peek img, .gift img, .not-found picture img, main > picture img';
  const overview = document.querySelector('.desktop-shot');
  const festiveShot = document.createElement('source');
  if (overview) {
    // 让 picture 沿用原生懒加载。节日截图不可用时退回日常的响应式图片。
    festiveShot.type = 'image/webp';
    overview.querySelector('img').addEventListener('error', () => festiveShot.remove());
  }
  let timer, mode = '', avatar, ornament, unhang;

  // 下载区的插画按需加载，Docsify 的 404 插画也可能在路由切换后才出现。
  function fitHat(img) {
    img.parentElement.classList.toggle('with-hat', !!mode && img.naturalWidth > 0);
  }

  function onPicture(event) {
    if (event.target.matches?.(mascots)) fitHat(event.target);
  }

  function hang(image) {
    const button = art.querySelector('.ornament');
    const toast = art.querySelector('.toast');
    const portrait = toast.querySelector('img');
    const run = art.querySelector('.run');
    const wish = toast.querySelector('[role="status"]');
    const greetings = ['圣诞快乐呀！', '愿你满载而归！', '一起去看雪吧！', '今天也要开心哦！'];
    let reset, count = 0;

    // 卡片间距不足时，借用通知头像的位置。始终保留同一个按钮和点击进度。
    function place() {
      const top = toast.getBoundingClientRect().bottom;
      const gap = run.getBoundingClientRect().top - top - 10;
      const width = Math.min(95, art.clientWidth * 0.2, gap * image.naturalWidth / image.naturalHeight);
      const compact = width < 44;
      const bounds = art.getBoundingClientRect();
      const slot = portrait.getBoundingClientRect();
      art.classList.toggle('compact-ornament', compact);
      art.classList.toggle('has-ornament', !compact);
      button.style.width = compact ? '' : width + 'px';
      button.style.left = compact ? (slot.left + slot.width / 2 - bounds.left) + 'px' : '';
      button.style.top = ((compact ? slot.top + slot.height / 2 : top) - bounds.top) + 'px';
    }

    function clearGreeting() {
      button.classList.remove('ring');
      if (art.classList.contains('souvenir-open')) return;
      wish.textContent = '';
      wish.previousElementSibling.hidden = false;
    }

    function ring() {
      clearTimeout(reset);
      // 与客户端一样，从当前角度向另一侧摆。连点时也重新起摆，不先跳回竖直位置。
      const from = getComputedStyle(image).transform;
      const direction = from !== 'none' && new DOMMatrixReadOnly(from).b > 0 ? -1 : 1;
      image.style.setProperty('--swing-from', from);
      image.style.setProperty('--swing-direction', direction);
      if (button.classList.contains('ring')) {
        button.classList.remove('ring');
        void button.offsetWidth; // 先让浏览器应用移除，再同时重播摆动和雪花。
      }
      button.classList.add('ring');
      // 从点击所在帧开始计时，切换配色时即使下一帧延后，也能直接显示摆动进度。
      const swing = image.getAnimations?.().find(animation => animation.animationName === 'swing');
      if (swing && document.timeline.currentTime != null) swing.startTime = document.timeline.currentTime;
      if (art.classList.contains('souvenir-open')) return;
      wish.previousElementSibling.hidden = true;
      if (++count < 5) {
        const choices = greetings.filter(text => text !== wish.textContent);
        wish.textContent = choices[Math.floor(Math.random() * choices.length)];
        reset = setTimeout(clearGreeting, 3200);
        return;
      }

      // 车票只保留在当前页面，换挂饰或跨日时也保留首次留影的日期。
      const today = new Date();
      run.querySelector('.postmark').textContent = (today.getMonth() + 1) + '.' + today.getDate();
      wish.textContent = '咔嚓！合影留念！';
      art.classList.add('souvenir-open');
      root.classList.add('taking-photo');
      // 列车最后入场。动效结束、取消或被禁用后，只留下静态车票。
      const finish = () => root.classList.remove('taking-photo');
      const arrival = run.querySelector('.ticket-train').getAnimations?.()[0]?.finished;
      if (arrival) arrival.then(finish, finish);
      else finish();
    }

    image.alt = '';
    image.addEventListener('animationend', () => button.classList.remove('ring'));
    button.appendChild(image);
    button.addEventListener('click', ring);
    place();
    button.hidden = false;
    const observer = new ResizeObserver(place);
    [art, toast, run].forEach(el => observer.observe(el));
    return function () {
      observer.disconnect();
      clearTimeout(reset);
      clearGreeting();
      button.removeEventListener('click', ring);
      button.hidden = true;
      image.remove();
      art.classList.remove('has-ornament', 'compact-ornament');
    };
  }

  function refresh() {
    const now = new Date();
    clearTimeout(timer);
    // 除本地零点外，每分钟校正一次前台改时或切换时区。
    timer = setTimeout(refresh, Math.min(60000, nextMidnight(now) - now));
    const next = isChristmas(now) ? (dark.matches ? 'dark' : 'light') : '';
    if (mode === next) return;
    mode = next;
    root.classList.toggle('christmas', !!mode);
    document.querySelectorAll(mascots).forEach(fitHat);
    if (unhang) unhang();
    unhang = ornament = null;
    for (const name of ['crown', 'flake', 'banner', 'pom']) {
      const key = '--christmas-' + name;
      if (mode) root.style.setProperty(key, 'url("' + assets + mode + '-' + name + '.webp?v=1")');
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
      avatar.onload = function () {
        if (this !== avatar) return;
        if (!isChristmas(new Date())) return refresh();
        root.style.setProperty('--christmas-avatar', 'url("' + this.src + '")');
        icon.sizes = '128x128';
        icon.href = this.src;
      };
      avatar.src = assets + 'notification.png?v=1';
    }
    if (art && window.ResizeObserver) {
      ornament = new Image();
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
  window.addEventListener('pageshow', refresh);
  window.addEventListener('focus', refresh);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  if (dark.addEventListener) dark.addEventListener('change', refresh);
  refresh();
})();
