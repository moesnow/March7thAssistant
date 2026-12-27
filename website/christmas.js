// 只在官网首页的节日样式加载成功后插入，避免未套用样式的车票和按钮占用版面。
export function setup(art) {
  const root = document.documentElement;
  art.closest('.hero').insertAdjacentHTML('afterbegin', '<div class="garland" aria-hidden="true"></div>');
  art.querySelector('.run').insertAdjacentHTML('beforebegin', '<button class="ornament" type="button" hidden aria-label="摇一摇圣诞挂饰，查看三月七的祝福" title="摇一摇圣诞挂饰"></button>');
  document.querySelector('.foot-brand').insertAdjacentHTML('beforeend', '<p class="foot-wish">开拓者，圣诞快乐！</p>');

  return function hang(image) {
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
      run.insertAdjacentHTML('beforeend', ticket);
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
  };
}

// 票面沿用首页的 SVG 图标和配色。仅首次解锁时插入，换色、跨日均复用原节点。
const ticket = `
  <div class="souvenir">
    <svg class="souvenir-orbit" viewBox="0 0 212 224" preserveAspectRatio="none" fill="none" stroke="currentColor" aria-hidden="true">
      <path d="M19 7H193Q194 17 205 18V206Q194 207 193 217H19Q18 207 7 206V18Q18 17 19 7Z"/>
      <path stroke="var(--rule)" d="M20 9H192Q194 18 203 20V204Q194 206 192 215H20Q18 206 9 204V20Q18 18 20 9Z"/>
      <path stroke="var(--rule)" d="M8 192Q83 229 204 177M8 195Q83 232 204 180"/>
      <path d="M0 15V209" stroke-dasharray="3 3" stroke-width="2"/>
    </svg>
    <div class="ticket-stub">
      <svg class="ticket-rail" viewBox="0 0 60 220" preserveAspectRatio="none" fill="none" stroke="currentColor" aria-hidden="true">
        <path stroke-width="1.6" d="M16 7H44Q45 15 53 16V204Q45 205 44 213H16Q15 205 7 204V16Q15 15 16 7Z"/>
        <path d="M15 175V93L46 54V120L15 157M45 175V93L14 54V120L45 157M10 173H50"/>
        <path fill="currentColor" stroke="none" d="M26 49H28V124L10 144V137L26 119ZM34 49H32V124L50 144V137L34 119ZM10 151L30 129L50 151V156L34 139V169H26V139L10 156Z"/>
      </svg>
      <svg class="ticket-flower" viewBox="0 0 32 32" aria-hidden="true">
        <defs>
          <linearGradient id="petal-foil" x2="100%" y2="90%">
            <stop stop-color="#fff9d9"/><stop offset=".44" stop-color="#93deff"/><stop offset="1" stop-color="#f5a7dd"/>
          </linearGradient>
          <path id="ticket-petal" d="M16 16Q0 17 1 1Q17 0 16 16Z" fill="url(#petal-foil)"/>
        </defs>
        <use href="#ticket-petal"/><use href="#ticket-petal" transform="rotate(90 16 16)"/>
        <use href="#ticket-petal" transform="rotate(180 16 16)"/><use href="#ticket-petal" transform="rotate(270 16 16)"/>
      </svg>
      <span class="postmark"></span>
    </div>
    <svg class="souvenir-camera" viewBox="-56 -10 212 110" aria-hidden="true">
      <use href="#i-spark" x="-29" y="18" width="16" height="16"/>
      <use href="#i-spark" x="-8" y="8" width="8" height="8"/>
      <use href="#i-spark" x="113" y="61" width="13" height="13"/>
      <use href="#i-spark" x="101" y="78" width="7" height="7"/>
      <!-- 列车从相机背后穿过，车头和车厢共用一条斜向轨道。 -->
      <defs>
        <clipPath id="ticket-route"><rect x="-101" y="-26" width="213" height="45"/></clipPath>
        <linearGradient id="ticket-foil" gradientUnits="userSpaceOnUse" x1="0" x2="34" y2="12" spreadMethod="reflect">
          <stop stop-color="var(--metal-dark)"/><stop offset=".44" stop-color="var(--metal)"/>
          <stop offset=".62" stop-color="var(--metal-light)"/><stop offset=".76" stop-color="var(--metal)"/>
          <stop offset="1" stop-color="var(--metal-dark)"/>
        </linearGradient>
        <g id="ticket-coach">
          <path d="M0 -10Q0 -14 6 -14H37Q43 -14 43 -10Z
            M0 -8H43V3H0Z M4 -5V1H9V-5Z M12 -5V1H17V-5Z M20 -5V1H25V-5Z M28 -5V1H33V-5Z M36 -5V1H40V-5Z
            M0 5H43V9H39L36 12H7L4 9H0Z"/>
          <circle cx="10" cy="12" r="4"/><circle cx="33" cy="12" r="4"/>
        </g>
      </defs>
      <g transform="translate(50 48) rotate(-18)" clip-path="url(#ticket-route)" fill="url(#ticket-foil)" fill-rule="evenodd">
        <path d="M-101 18L104 17L91 19H-99Z"/>
        <g class="ticket-train">
          <path d="M-97 6H45V8H-97Z"/>
          <use href="#ticket-coach" x="-98"/>
          <use href="#ticket-coach" x="-52"/>
          <use href="#ticket-coach" x="-6"/>
          <path d="M39 -16Q40 -21 46 -21H59L65 -16Z M41 -14H61V3H41Z M45 -11V-3H50V-11Z M53 -11V-3H58V-11Z
            M63 -9H82V3H63Z M84 -9H86Q91 -9 91 -3V3H84Z M63 -11V-13Q66 -18 69 -13V-11Z
            M74 -11L72 -18H70V-22H83V-18H81L79 -11Z M39 5H93L99 14H88L84 8H39Z"/>
          <g fill="none" stroke="url(#ticket-foil)" stroke-width="2.5">
            <circle cx="50" cy="10" r="6"/><circle cx="65" cy="10" r="6"/><circle cx="79" cy="11" r="5"/>
            <path d="M49 11H78" stroke-linecap="round"/>
          </g>
          <circle cx="92" cy="-3" r="3"/>
          <path d="M97 -6L106 -11L107 -8ZM98 -4H109V-2H98ZM97 0L107 2L106 5Z"/>
        </g>
      </g>
      <g transform="rotate(12 50 45)">
        <rect class="shutter" x="20" y="17" width="15" height="10" rx="3" fill="#2468ba"/>
        <rect x="11" y="23" width="76" height="48" rx="9" fill="#237ccb"/>
        <rect x="14" y="25" width="73" height="44" rx="7" fill="#34b7f3"/>
        <path d="M12 34h14q5 0 5 5v31H20a9 9 0 0 1-9-9Z" fill="#268ddc"/>
        <path d="M36 27v-9q0-6 6-6h18q6 0 6 6v9" fill="#319fe6"/>
        <rect x="45" y="15" width="10" height="14" rx="2" fill="#eefaff" stroke="#207ec1" stroke-width="2"/>
        <circle cx="76" cy="34" r="5" fill="white"/>
        <circle cx="54" cy="51" r="22" fill="#278ad7"/>
        <circle cx="56" cy="50" r="20" fill="#eaf9ff"/>
        <circle cx="56" cy="50" r="16" fill="#384b83" stroke="#b6cef6" stroke-width="2"/>
        <circle cx="58" cy="52" r="10" fill="#28386a"/>
        <path d="M47 49q0-7 8-8" fill="none" stroke="#90d5ff" stroke-width="3" stroke-linecap="round"/>
        <circle cx="63" cy="56" r="2.5" fill="white"/>
      </g>
      <g class="flash">
        <use href="#i-spark" x="62" y="6" width="28" height="28" color="#ffbd49"/>
        <use href="#i-spark" x="66" y="10" width="20" height="20" color="#fffdf1"/>
      </g>
    </svg>
    <small>圣诞限定留影</small>
    <strong>开拓者，圣诞快乐！</strong>
    <span>下一站，也一起去看雪吧。</span>
    <span class="ticket-name">三月七 · 星穹列车</span>
  </div>`;
