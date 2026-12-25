/*
 * March7thAssistant Android WebView Cloud Game Page Bridge
 * Inject only into the official Honkai: Star Rail cloud game origin (https://sr.mihoyo.com).
 * Syntax target: strict ES2018 (Chromium 69/82+ compatible; no optional chaining, nullish
 * coalescing, logical assignment, Object.hasOwn, Array.prototype.at, private fields, or globalThis).
 */
(function () {
  'use strict';

  if (typeof window === 'undefined' || !window) {
    return;
  }

  var BRIDGE_VERSION = '2026.12.1';

  // Idempotent guard: safe for both DOCUMENT_START_SCRIPT and onPageFinished re-injection.
  if (window.m7cloud && window.m7cloud.version === BRIDGE_VERSION) {
    return;
  }

  var SAFETY_RELEASE_MS = 5000;
  var MAX_RELATIVE_DELTA = 2000;
  var MAX_DRAG_DURATION_MS = 4500;
  var MAX_WAIT_TEXT_LEN = 80;
  var GAME_ROLES_API_URL = 'https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn';
  var gameUidFetchSeq = 0;
  var gameUidFetchTasks = Object.create(null);
  var gameUidFetchOrder = [];

  function normalizeGameUid(value) {
    var text;
    if (value === null || value === undefined || typeof value === 'boolean') {
      return null;
    }
    text = String(value).trim();
    return /^[1-9]\d*$/.test(text) ? text : null;
  }

  function trimGameUidFetchTasks() {
    var oldId;
    while (gameUidFetchOrder.length > 8) {
      oldId = gameUidFetchOrder.shift();
      if (oldId && oldId in gameUidFetchTasks) {
        delete gameUidFetchTasks[oldId];
      }
    }
  }

  // All dependencies on official cloud-game page internals are centralized here.
  var OFFICIAL_ADAPTER = {
    piniaRootSelector: '#app',
    piniaPropertyPath: ['__vue_app__', 'config', 'globalProperties', '$pinia'],
    stores: {
      client: 'client',
      gameMouse: 'gameMouse',
      common: 'common',
      dispatch: 'dispatch',
      login: 'login',
      home: 'home',
      walletPlaycard: 'walletPlaycard',
      settings: 'settings',
      compatibleModeSwitch: 'settings/compatibleModeSwitch',
      fpsSetting: 'settings/fpsSetting',
      showGameMenuSettingGuide: 'settings/showGameMenuSettingGuide',
      gameLang: 'settings/gameLang',
      connectV2: 'connectV2'
    },
    webpackChunk: 'webpackChunkcloudgame_web_app',
    sdkMethodSignature: 'mouseMove',
    selectors: {
      gamePlayer: '.game-player',
      gameVideo: '.game-player__video',
      gameEventLayer: '.game-player__event-layer',
      gameLoading: '.game-loading',
      enterStartBtn: 'div.wel-card__content--start',
      welcomeBtn: '.welcome-wrapper__btn',
      userAid: 'div.user-aid.wel-card__aid',
      userAidFallback: '.wel-card__aid',
      guideCloseBtn: 'div.guide-close-btn__x',
      overlayGuideClose: 'div.guide-close-btn__x, .guide-close-btn',
      settingGuideStepBtn: '.game-menu-setting-guide__step-btn',
      loginIframe: '#mihoyo-login-platform-iframe',
      queueSelectDialog: "[aria-labelledby*='请选择排队队列'], .clg-coin-prior-choose-dialog",
      queueChoiceItem: '.coin-prior-choose-item, .coin-prior-choose-item-include-info',
      waitingInQueue: "[class*='waiting-in-queue']",
      queueQuitBtn: '.waiting-in-queue-footer, .waiting-in-queue__bottom__footer',
      queueTimeHideText: '.time-hide__text',
      queueSingleRow: '.single-row',
      queueSingleRowVal: '.single-row .single-row__val',
      walletCoin: '.wallet-item.coin',
      walletFree: '.wallet-item.ft',
      walletCoinValue: '.wallet-item.coin > div.left > span:nth-child(1) > span.left__value > span:nth-child(1)',
      walletFreeValue: '.wallet-item.ft > div.left > span > span:nth-child(2)',
      dialogRoots: "[role='dialog'], [aria-labelledby='温馨提示'], [aria-modal='true'], .van-dialog, .el-dialog, .el-message-box, .cg-dialog, .mihoyo-dialog, .clg-confirm-dialog",
      dialogContainers: "[role='dialog'], [aria-labelledby='温馨提示'], [aria-modal='true'], .van-dialog, .el-dialog, .el-message-box, .cg-dialog, .mihoyo-dialog, [class*='dialog'], [class*='modal'], [class*='popup'], [class*='not-support'], [class*='unsupported'], [class*='browser-tip'], [class*='disconnect'], [class*='error-tip']"
    },
    dialogKeywords: {
      insufficientTime: [
        '星云币时长不足',
        '无法消耗免费时长',
        '您的畅玩卡已到期且星云币时长不足',
        '免费时长已耗尽',
        '游戏时间已耗尽',
        '游戏时长已耗尽',
        '剩余时长不足',
        '时长已用尽'
      ],
      paidTimeConfirm: [
        '是否使用星云币时长进入游戏',
        '使用星云币时长进入游戏'
      ],
      paidTimeDeclineButtons: [
        '暂不使用',
        '取消'
      ],
      paidTimeConfirmButtons: [
        '确定',
        '确认',
        '继续使用',
        '立即使用',
        '使用'
      ],
      disconnectDuplicateLogin: [
        '账号在另一处重复登录',
        '账号在其他设备登录',
        '已在其他设备登录',
        '异地登录',
        '重复登录'
      ],
      disconnectKickedIdle: [
        '长时间未操作',
        '长时间无操作',
        '挂机超时',
        '操作超时'
      ],
      disconnectSessionEnded: [
        '您的会话已经结束',
        '会话已结束',
        '本次游戏已结束',
        '游戏会话已结束'
      ],
      disconnectNetwork: [
        '连接中断',
        '网络中断',
        '与服务器连接断开',
        '网络连接已断开',
        '服务器连接中断',
        '当前网络异常',
        '网络异常，请稍后重试',
        '网络异常,请稍后重试',
        '网络错误',
        '重新连接'
      ],
      compatibleModePrompt: [
        '尝试开启兼容模式',
        '开启兼容模式后重新启动',
        '切换至兼容模式',
        '当前渲染性能不足'
      ],
      disconnectRenderFailed: [
        '切换其他浏览器或下载',
        '下载《云•星穹铁道》',
        '下载《云·星穹铁道》'
      ],
      browserUnsupported: [
        '当前浏览器无法运行',
        '当前浏览器不支持',
        '浏览器版本较低',
        '不支持当前浏览器',
        '浏览器暂不支持',
        '请更换浏览器'
      ],
      safeOverlayDismissButtons: [
        '我知道了',
        '知道了',
        '跳过引导',
        '下次再说',
        '暂不保存',
        '下一步'
      ],
      agreementDialogs: [
        '用户协议',
        '隐私政策',
        '免责声明'
      ],
      agreementAcceptButtons: [
        '接受',
        '同意'
      ],
      queueExitConfirm: [
        '退出排队后再次进入将重新排队'
      ],
      queueExitConfirmButtons: [
        '确认退出',
        '确定退出',
        '确定',
        '确认'
      ],
      queueExitCancelButtons: [
        '继续排队',
        '取消'
      ]
    }
  };

  var timers = new Map();
  var heldKeys = new Map();
  var dragTimers = [];
  var activeDragToken = 0;
  var dragSeq = 0;
  var heldMousePoint = null;
  var frameSeq = 0;
  var chunkProbeSeq = 0;
  var captureCanvasRgba = null;
  var captureCanvasEncoded = null;
  var cachedSdkFallback = null;
  var clipboardBuffer = null;
  var clipboardReadHooked = false;
  var origClipboardReadText = null;
  var relativeStats = {
    dom: 0,
    sdkFallback: 0
  };

  var KEY_TABLE = {
    esc: ['Escape', 'Escape', 27],
    escape: ['Escape', 'Escape', 27],
    enter: ['Enter', 'Enter', 13],
    'return': ['Enter', 'Enter', 13],
    space: [' ', 'Space', 32],
    tab: ['Tab', 'Tab', 9],
    backspace: ['Backspace', 'Backspace', 8],
    'delete': ['Delete', 'Delete', 46],
    shift: ['Shift', 'ShiftLeft', 16],
    lshift: ['Shift', 'ShiftLeft', 16],
    shiftleft: ['Shift', 'ShiftLeft', 16],
    'left shift': ['Shift', 'ShiftLeft', 16],
    rshift: ['Shift', 'ShiftRight', 16],
    shiftright: ['Shift', 'ShiftRight', 16],
    'right shift': ['Shift', 'ShiftRight', 16],
    ctrl: ['Control', 'ControlLeft', 17],
    control: ['Control', 'ControlLeft', 17],
    lctrl: ['Control', 'ControlLeft', 17],
    ctrlleft: ['Control', 'ControlLeft', 17],
    controlleft: ['Control', 'ControlLeft', 17],
    'left ctrl': ['Control', 'ControlLeft', 17],
    'left control': ['Control', 'ControlLeft', 17],
    rctrl: ['Control', 'ControlRight', 17],
    ctrlright: ['Control', 'ControlRight', 17],
    controlright: ['Control', 'ControlRight', 17],
    'right ctrl': ['Control', 'ControlRight', 17],
    'right control': ['Control', 'ControlRight', 17],
    alt: ['Alt', 'AltLeft', 18],
    option: ['Alt', 'AltLeft', 18],
    lalt: ['Alt', 'AltLeft', 18],
    altleft: ['Alt', 'AltLeft', 18],
    'left alt': ['Alt', 'AltLeft', 18],
    ralt: ['Alt', 'AltRight', 18],
    altright: ['Alt', 'AltRight', 18],
    'right alt': ['Alt', 'AltRight', 18],
    left: ['ArrowLeft', 'ArrowLeft', 37],
    arrowleft: ['ArrowLeft', 'ArrowLeft', 37],
    up: ['ArrowUp', 'ArrowUp', 38],
    arrowup: ['ArrowUp', 'ArrowUp', 38],
    right: ['ArrowRight', 'ArrowRight', 39],
    arrowright: ['ArrowRight', 'ArrowRight', 39],
    down: ['ArrowDown', 'ArrowDown', 40],
    arrowdown: ['ArrowDown', 'ArrowDown', 40],
    '`': ['`', 'Backquote', 192],
    '~': ['~', 'Backquote', 192],
    grave: ['`', 'Backquote', 192],
    '-': ['-', 'Minus', 189],
    minus: ['-', 'Minus', 189],
    '=': ['=', 'Equal', 187],
    equals: ['=', 'Equal', 187],
    '[': ['[', 'BracketLeft', 219],
    bracketleft: ['[', 'BracketLeft', 219],
    ']': [']', 'BracketRight', 221],
    bracketright: [']', 'BracketRight', 221],
    ',': [',', 'Comma', 188],
    comma: [',', 'Comma', 188],
    '.': ['.', 'Period', 190],
    period: ['.', 'Period', 190],
    '/': ['/', 'Slash', 191],
    slash: ['/', 'Slash', 191]
  };

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function assignObj(target) {
    var i, src, keys, j, k;
    for (i = 1; i < arguments.length; i += 1) {
      src = arguments[i];
      if (!src || typeof src !== 'object') {
        continue;
      }
      keys = Object.keys(src);
      for (j = 0; j < keys.length; j += 1) {
        k = keys[j];
        target[k] = src[k];
      }
    }
    return target;
  }

  function nowMs() {
    if (typeof performance !== 'undefined' && performance && typeof performance.now === 'function') {
      return performance.now();
    }
    return Date.now();
  }

  function round1(v) {
    return Math.round(v * 10) / 10;
  }

  function round4(v) {
    return Math.round(v * 10000) / 10000;
  }

  function clamp01(v) {
    if (!Number.isFinite(v)) {
      return 0;
    }
    if (v < 0) {
      return 0;
    }
    if (v > 1) {
      return 1;
    }
    return v;
  }

  function errorMessage(err) {
    if (err && typeof err === 'object' && err.message) {
      return String(err.message);
    }
    return String(err);
  }

  function makeError(code, detail, message) {
    var err = new Error(message || detail || code);
    err.m7Code = code;
    err.m7Detail = detail || null;
    return err;
  }

  function mismatchError(detail, message) {
    return makeError(
      'webview_bridge_mismatch',
      detail,
      message || ('Official page adapter mismatch: ' + detail)
    );
  }

  function runSafe(fn) {
    var out, resp, code;
    try {
      out = fn();
      if (out && typeof out === 'object') {
        if (out.bridgeVersion === undefined) {
          out.bridgeVersion = BRIDGE_VERSION;
        }
        return out;
      }
      return {
        ok: true,
        value: out,
        bridgeVersion: BRIDGE_VERSION
      };
    } catch (err) {
      code = err && err.m7Code ? String(err.m7Code) : 'bridge_error';
      resp = {
        ok: false,
        code: code,
        error: errorMessage(err),
        message: errorMessage(err),
        bridgeVersion: BRIDGE_VERSION
      };
      if (err && err.m7Detail) {
        resp.detail = String(err.m7Detail);
      }
      return resp;
    }
  }

  function getDoc() {
    return typeof document !== 'undefined' ? document : null;
  }

  function queryOne(selector, root) {
    var target = root || getDoc();
    if (!target || typeof target.querySelector !== 'function') {
      return null;
    }
    try {
      return target.querySelector(selector);
    } catch (e) {
      return null;
    }
  }

  function queryAll(selector, root) {
    var target = root || getDoc();
    var list;
    if (!target || typeof target.querySelectorAll !== 'function') {
      return [];
    }
    try {
      list = target.querySelectorAll(selector);
      return list ? Array.prototype.slice.call(list) : [];
    } catch (e) {
      return [];
    }
  }

  function isVisible(el) {
    var rects, cs;
    if (!el) {
      return false;
    }
    if (el.isConnected === false) {
      return false;
    }
    if (typeof el.getClientRects === 'function') {
      rects = el.getClientRects();
      if (!rects || !rects.length) {
        return false;
      }
    }
    if (typeof window.getComputedStyle === 'function') {
      try {
        cs = window.getComputedStyle(el);
        if (cs) {
          if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') {
            return false;
          }
        }
      } catch (e) {
        // Ignore computed style errors on detached or mock nodes.
      }
    }
    if (el.style) {
      if (el.style.display === 'none' || el.style.visibility === 'hidden' || el.style.visibility === 'collapse') {
        return false;
      }
    }
    return true;
  }

  function findVisible(selector, root) {
    var items = queryAll(selector, root);
    var i;
    for (i = 0; i < items.length; i += 1) {
      if (isVisible(items[i])) {
        return items[i];
      }
    }
    return null;
  }

  function hasVisible(selector, root) {
    return Boolean(findVisible(selector, root));
  }

  function getPinia() {
    var node = queryOne(OFFICIAL_ADAPTER.piniaRootSelector);
    var path = OFFICIAL_ADAPTER.piniaPropertyPath;
    var i;
    for (i = 0; i < path.length; i += 1) {
      if (!node || typeof node !== 'object') {
        return null;
      }
      node = node[path[i]];
    }
    return node && typeof node === 'object' ? node : null;
  }

  function getStore(name) {
    var p = getPinia();
    var map;
    if (!p) {
      return null;
    }
    map = p._s;
    if (!map) {
      return null;
    }
    if (typeof map.get === 'function') {
      return map.get(name) || null;
    }
    if (typeof map === 'object' && hasOwn(map, name)) {
      return map[name] || null;
    }
    return null;
  }

  function toNonNegInt(value) {
    var s, n;
    if (typeof value === 'number') {
      if (Number.isFinite(value) && value >= 0) {
        return Math.floor(value);
      }
      return null;
    }
    if (typeof value === 'string') {
      s = value.trim();
      if (/^\d+$/.test(s)) {
        n = parseInt(s, 10);
        return Number.isFinite(n) && n >= 0 ? n : null;
      }
    }
    return null;
  }

  function toPositiveInt(value) {
    var n = toNonNegInt(value);
    return n !== null && n > 0 ? n : null;
  }

  function parseFirstInt(text) {
    var m, n;
    if (typeof text !== 'string') {
      return null;
    }
    m = /(\d+)/.exec(text);
    if (!m) {
      return null;
    }
    n = parseInt(m[1], 10);
    return Number.isFinite(n) && n >= 0 ? n : null;
  }

  function safeDim(value) {
    var n = Number(value);
    if (Number.isFinite(n) && n > 0) {
      return Math.floor(n);
    }
    return 0;
  }

  function containsAny(text, keywords) {
    var i;
    if (!text) {
      return false;
    }
    for (i = 0; i < keywords.length; i += 1) {
      if (text.indexOf(keywords[i]) !== -1) {
        return true;
      }
    }
    return false;
  }

  function elementText(el) {
    if (!el) {
      return '';
    }
    if (typeof el.innerText === 'string' && el.innerText) {
      return el.innerText;
    }
    if (typeof el.textContent === 'string') {
      return el.textContent;
    }
    return '';
  }

  function isPlayCardStatusActive(status) {
    var up;
    if (status === true || status === 1 || status === '1') {
      return true;
    }
    if (typeof status === 'string') {
      up = status.trim().toUpperCase();
      if (
        up === 'ACTIVE' ||
        up === 'PLAY_CARD_STATUS_ACTIVE' ||
        up === 'VALID' ||
        up === 'IN_USE'
      ) {
        return true;
      }
    }
    return false;
  }

  function isPlayCardObjectActive(pc) {
    if (!pc || typeof pc !== 'object') {
      return false;
    }
    if (pc.play_card_status !== undefined && pc.play_card_status !== null) {
      return isPlayCardStatusActive(pc.play_card_status);
    }
    if (pc.status !== undefined && pc.status !== null) {
      return isPlayCardStatusActive(pc.status);
    }
    if (pc.active === true || pc.is_active === true || pc.isActive === true) {
      return true;
    }
    return false;
  }

  function isPlayCardStoreActive(st) {
    if (!st || typeof st !== 'object') {
      return false;
    }
    if (
      st.isPlayCardActive === true ||
      st.isPlaycardActive === true ||
      st.hasPlayCard === true ||
      st.hasValidPlayCard === true ||
      st.playCardActive === true ||
      st.isActive === true ||
      st.isValid === true
    ) {
      return true;
    }
    if (
      isPlayCardObjectActive(st.playCard) ||
      isPlayCardObjectActive(st.playCardInfo) ||
      isPlayCardObjectActive(st.play_card)
    ) {
      return true;
    }
    if (st.play_card_status !== undefined && st.play_card_status !== null) {
      return isPlayCardStatusActive(st.play_card_status);
    }
    return false;
  }

  function readWalletDomValue(exactSelector, containerSelector) {
    var exact, exactVal, container, valEl, v;
    exact = findVisible(exactSelector);
    if (exact) {
      exactVal = parseFirstInt(elementText(exact));
      if (exactVal !== null) {
        return exactVal;
      }
    }
    container = findVisible(containerSelector);
    if (!container) {
      return null;
    }
    valEl = queryOne('.left__value', container);
    if (valEl) {
      v = parseFirstInt(elementText(valEl));
      if (v !== null) {
        return v;
      }
    }
    return parseFirstInt(elementText(container));
  }

  function readWallet() {
    var S = OFFICIAL_ADAPTER.selectors;
    var common = getStore(OFFICIAL_ADAPTER.stores.common);
    var playcardStore = getStore(OFFICIAL_ADAPTER.stores.walletPlaycard);
    var freeMin = null;
    var paidMin = null;
    var playCardActive = false;
    var fromPinia = false;
    var wi, totalMin, coinObj, rawCoin, exchange, diff, domFree, domPaid;

    if (common && common.walletInfo && typeof common.walletInfo === 'object') {
      wi = common.walletInfo;
      if (wi.free_time && typeof wi.free_time === 'object') {
        freeMin = toNonNegInt(wi.free_time.free_time);
      } else if (wi.free_time !== undefined && wi.free_time !== null) {
        freeMin = toNonNegInt(wi.free_time);
      }

      totalMin = toNonNegInt(wi.total_time);
      coinObj = wi.coin;
      if (coinObj && typeof coinObj === 'object') {
        rawCoin = toNonNegInt(coinObj.coin_num);
        exchange = toPositiveInt(coinObj.exchange);
        if (rawCoin !== null) {
          if (exchange !== null && exchange > 1) {
            paidMin = Math.floor(rawCoin / exchange);
          } else if (totalMin !== null && freeMin !== null) {
            diff = totalMin - freeMin;
            if (rawCoin > 0 && diff >= 0 && rawCoin !== diff && Math.floor(rawCoin / 10) === diff) {
              paidMin = diff;
            } else {
              paidMin = rawCoin;
            }
          } else {
            paidMin = rawCoin;
          }
        }
      } else if (coinObj !== undefined && coinObj !== null) {
        paidMin = toNonNegInt(coinObj);
      }

      if (wi.play_card && typeof wi.play_card === 'object') {
        if (isPlayCardObjectActive(wi.play_card)) {
          playCardActive = true;
        }
      }

      if (freeMin !== null || paidMin !== null || (wi.play_card && typeof wi.play_card === 'object')) {
        fromPinia = true;
      }
    }

    if (playcardStore && typeof playcardStore === 'object') {
      if (isPlayCardStoreActive(playcardStore)) {
        playCardActive = true;
        fromPinia = true;
      }
    }

    if (!fromPinia || (freeMin === null && paidMin === null)) {
      domFree = readWalletDomValue(S.walletFreeValue, S.walletFree);
      domPaid = readWalletDomValue(S.walletCoinValue, S.walletCoin);
      if (domFree !== null || domPaid !== null) {
        if (freeMin === null) {
          freeMin = domFree;
        }
        if (paidMin === null) {
          paidMin = domPaid;
        }
        return {
          freeMin: freeMin,
          paidMin: paidMin,
          playCardActive: playCardActive,
          source: fromPinia ? 'pinia' : 'dom'
        };
      }
    }

    return {
      freeMin: freeMin,
      paidMin: paidMin,
      playCardActive: playCardActive,
      source: fromPinia ? 'pinia' : 'none'
    };
  }

  function hasAidDomElement() {
    var S = OFFICIAL_ADAPTER.selectors;
    return hasVisible(S.userAid) || hasVisible(S.userAidFallback);
  }

  function getEntryState() {
    var S = OFFICIAL_ADAPTER.selectors;
    var signedIn, enterAvailable, welcomeBtnVisible;
    if (hasVisible(S.gameLoading)) {
      return 'game_loading';
    }
    if (hasVisible(S.gamePlayer)) {
      return 'game_running';
    }
    if (hasVisible(S.queueSelectDialog)) {
      return 'select_queue';
    }
    if (hasVisible(S.waitingInQueue)) {
      return 'in_queue';
    }
    if (hasVisible(S.loginIframe)) {
      return 'login';
    }
    signedIn = hasAidDomElement();
    enterAvailable = hasVisible(S.enterStartBtn);
    if (signedIn && enterAvailable) {
      return 'signed_in_lobby';
    }
    welcomeBtnVisible = hasVisible(S.welcomeBtn);
    if (signedIn || enterAvailable || welcomeBtnVisible) {
      return 'lobby';
    }
    return null;
  }

  function isLoggedIn() {
    var S = OFFICIAL_ADAPTER.selectors;
    var loginStore, storeComplete, storeHasAid, storeLoggedIn;
    var hasAidDom, inGameOrQueue;
    if (hasVisible(S.loginIframe)) {
      return false;
    }
    hasAidDom = hasAidDomElement();
    loginStore = getStore(OFFICIAL_ADAPTER.stores.login);
    // Privacy: read boolean presence of userInfo.aid only; never extract or return its value.
    storeComplete = Boolean(loginStore && loginStore.loginComplete);
    storeHasAid = Boolean(loginStore && loginStore.userInfo && loginStore.userInfo.aid);
    storeLoggedIn = storeComplete && storeHasAid;
    inGameOrQueue =
      hasVisible(S.gamePlayer) ||
      hasVisible(S.gameLoading) ||
      hasVisible(S.waitingInQueue);
    return Boolean(hasAidDom || storeLoggedIn || inGameOrQueue);
  }

  function readQueue() {
    var S = OFFICIAL_ADAPTER.selectors;
    var dispatchStore = getStore(OFFICIAL_ADAPTER.stores.dispatch);
    var domQueuing = hasVisible(S.waitingInQueue);
    var storeQueuing = Boolean(dispatchStore && dispatchStore.isQueuing);
    var waitText = null;
    var timeHide, raw, valEl, cleaned;

    timeHide = findVisible(S.queueTimeHideText);
    if (timeHide) {
      raw = String(timeHide.textContent || '').trim();
      if (raw) {
        waitText = raw.slice(0, MAX_WAIT_TEXT_LEN);
      }
    }

    if (!waitText) {
      valEl = findVisible(S.queueSingleRowVal);
      if (valEl) {
        cleaned = String(valEl.textContent || '').replace(/\s+/g, '').trim();
        if (cleaned) {
          waitText = ('预计等待时间: ' + cleaned).slice(0, MAX_WAIT_TEXT_LEN);
        }
      }
    }

    return {
      queuing: Boolean(domQueuing || storeQueuing),
      waitText: waitText
    };
  }

  function isQueueSelectElement(el) {
    var S = OFFICIAL_ADAPTER.selectors;
    if (!el) {
      return false;
    }
    if (el.matches && el.matches(S.queueSelectDialog)) {
      return true;
    }
    if (el.closest && el.closest(S.queueSelectDialog)) {
      return true;
    }
    if (queryOne(S.queueSelectDialog, el)) {
      return true;
    }
    return false;
  }

  function isDialogSubElement(el) {
    var S = OFFICIAL_ADAPTER.selectors;
    var parent, cls;
    if (!el) {
      return false;
    }
    if (el.matches && el.matches(S.dialogRoots)) {
      return false;
    }
    parent = el.parentElement || el.parentNode || el.parent || null;
    if (parent && parent.closest && parent.closest(S.dialogRoots)) {
      return true;
    }
    if (queryOne(S.dialogRoots, el)) {
      return true;
    }
    cls = typeof el.className === 'string' ? el.className : '';
    if (
      cls &&
      /(?:dialog|modal|popup)__(?:header|title|body|content|message|footer|close|btn|mask|overlay|wrap)/.test(cls) &&
      parent &&
      parent.closest &&
      parent.closest(S.dialogContainers)
    ) {
      return true;
    }
    return false;
  }

  function collectVisibleDialogs() {
    var S = OFFICIAL_ADAPTER.selectors;
    var all = queryAll(S.dialogContainers);
    var out = [];
    var i, el;
    for (i = 0; i < all.length; i += 1) {
      el = all[i];
      if (!isVisible(el)) {
        continue;
      }
      if (el.matches && (el.matches(S.userAid) || el.matches(S.userAidFallback))) {
        continue;
      }
      if (queryOne(S.userAidFallback, el) || queryOne(S.gamePlayer, el)) {
        continue;
      }
      if (isQueueSelectElement(el) || isDialogSubElement(el)) {
        continue;
      }
      out.push(el);
    }
    return out;
  }

  function getSettingSubStore(storeName, rootKey) {
    var sub = getStore(storeName);
    var root;
    if (sub) {
      return sub;
    }
    root = getStore(OFFICIAL_ADAPTER.stores.settings);
    if (root && rootKey && root[rootKey]) {
      return root[rootKey];
    }
    return null;
  }

  function readCompatibleModeCurrent() {
    var cs = getSettingSubStore(OFFICIAL_ADAPTER.stores.compatibleModeSwitch, 'compatibleModeSwitch');
    if (cs && typeof cs.current === 'boolean') {
      return cs.current;
    }
    return null;
  }

  function readGameLangCurrent() {
    var gl = getSettingSubStore(OFFICIAL_ADAPTER.stores.gameLang, 'gameLang');
    if (gl && typeof gl.current === 'string' && gl.current) {
      return gl.current;
    }
    return null;
  }

  function prewriteDefaultGameLang() {
    var storageKey = 'clgm_web_app_settings_hkrpg_cn';
    var raw, obj;
    try {
      if (typeof document === 'undefined' || !document || document.readyState !== 'loading') {
        return;
      }
      if (typeof window === 'undefined' || !window.localStorage || !window.location) {
        return;
      }
      if (window.location.hostname !== 'sr.mihoyo.com') {
        return;
      }
      raw = window.localStorage.getItem(storageKey);
      obj = {};
      if (raw) {
        try {
          obj = JSON.parse(raw) || {};
        } catch (eParse) {
          obj = {};
        }
      }
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        obj = {};
      }
      if (obj.gameLang !== 'zh-CN') {
        obj.gameLang = 'zh-CN';
        window.localStorage.setItem(storageKey, JSON.stringify(obj));
      }
    } catch (ePrewrite) {}
  }

  function readDialogs() {
    var K = OFFICIAL_ADAPTER.dialogKeywords;
    var S = OFFICIAL_ADAPTER.selectors;
    var visibleDialogs = collectVisibleDialogs();
    var texts = [];
    var combined, i, disconnected, compatibleModePrompt, client, playerMounted, compatCurrent;

    for (i = 0; i < visibleDialogs.length; i += 1) {
      texts.push(elementText(visibleDialogs[i]));
    }
    combined = texts.join('\n');

    disconnected = null;
    compatibleModePrompt = false;
    if (containsAny(combined, K.disconnectDuplicateLogin)) {
      disconnected = 'duplicate_login';
    } else if (containsAny(combined, K.disconnectKickedIdle)) {
      disconnected = 'kicked_idle';
    } else if (containsAny(combined, K.disconnectSessionEnded)) {
      disconnected = 'session_ended';
    } else if (containsAny(combined, K.compatibleModePrompt)) {
      disconnected = 'compatible_mode_prompt';
      compatibleModePrompt = true;
    } else if (containsAny(combined, K.disconnectRenderFailed)) {
      disconnected = 'render_failed';
    } else if (containsAny(combined, K.disconnectNetwork)) {
      disconnected = 'network';
    }

    if (!disconnected) {
      client = getStore(OFFICIAL_ADAPTER.stores.client);
      playerMounted = hasVisible(S.gamePlayer) || Boolean(client && client.isStart);
      if (playerMounted && client && client.isRenderFailHandled === true) {
        compatCurrent = readCompatibleModeCurrent();
        if (compatCurrent === false) {
          disconnected = 'compatible_mode_prompt';
          compatibleModePrompt = true;
        } else {
          disconnected = 'render_failed';
        }
      } else if (
        playerMounted &&
        client &&
        client.isConnect === false &&
        client.disconnectedTime !== null &&
        client.disconnectedTime !== undefined
      ) {
        disconnected = 'network';
      }
    }

    var hasAgreement = false;
    var paidTimeConfirm = false;
    var insufficientTime = false;
    var dlgPaidConfirm;
    for (i = 0; i < visibleDialogs.length; i += 1) {
      dlgPaidConfirm = containsAny(texts[i], K.paidTimeConfirm);
      if (dlgPaidConfirm) {
        paidTimeConfirm = true;
      } else if (containsAny(texts[i], K.insufficientTime)) {
        insufficientTime = true;
      }
      if (containsAny(texts[i], K.agreementDialogs)) {
        hasAgreement = true;
      }
    }

    return {
      insufficientTime: insufficientTime,
      paidTimeConfirm: paidTimeConfirm,
      compatibleModePrompt: compatibleModePrompt,
      disconnected: disconnected,
      browserUnsupported: containsAny(combined, K.browserUnsupported),
      hasGuideClose: hasVisible(S.guideCloseBtn) || hasVisible(S.settingGuideStepBtn) || hasAgreement
    };
  }

  function readPlayer() {
    var S = OFFICIAL_ADAPTER.selectors;
    var source = queryOne(S.gameVideo);
    var layer = queryOne(S.gameEventLayer);
    var client = getStore(OFFICIAL_ADAPTER.stores.client);
    var mouse = getStore(OFFICIAL_ADAPTER.stores.gameMouse);
    var sourceTag = source && source.tagName ? String(source.tagName).toUpperCase() : null;
    var width = 0;
    var height = 0;
    var readyState = null;
    var currentTime = null;
    var frameReady = false;
    var readyVal = null;

    if (sourceTag === 'VIDEO') {
      width = safeDim(source.videoWidth);
      height = safeDim(source.videoHeight);
      if (typeof source.readyState === 'number' && Number.isFinite(source.readyState)) {
        readyState = source.readyState;
      }
      if (typeof source.currentTime === 'number' && Number.isFinite(source.currentTime)) {
        currentTime = source.currentTime;
      }
      frameReady = width > 0 && height > 0 && readyState !== null && readyState >= 2;
    } else if (sourceTag === 'CANVAS') {
      width = safeDim(source.width);
      height = safeDim(source.height);
      frameReady = width > 0 && height > 0 && !(width === 300 && height === 150);
    }

    if (client && client.isReady !== undefined && client.isReady !== null) {
      readyVal = Boolean(client.isReady);
    }

    return {
      sourceTag: sourceTag,
      width: width,
      height: height,
      readyState: readyState,
      currentTime: currentTime,
      frameReady: frameReady,
      pcEventLayer: isVisible(layer),
      connected: client ? Boolean(client.isConnect) : null,
      started: client ? Boolean(client.isStart) : null,
      ready: readyVal,
      gameMenu: client ? Boolean(client.showGameMenu) : null,
      pointer: mouse ? {
        outside: Boolean(mouse.isOutside),
        synced: Boolean(mouse.isCursorStatusSynced),
        localLocked: Boolean(mouse.isCursorLocked),
        remoteLocked: Boolean(mouse.isRemoteCursorLocked)
      } : null
    };
  }

  function readPassportRect() {
    var S = OFFICIAL_ADAPTER.selectors;
    var el = findVisible(S.userAid) || findVisible(S.userAidFallback);
    var vw, vh, rect, left, top, x1, y1, x2, y2;
    if (!el || typeof el.getBoundingClientRect !== 'function') {
      return null;
    }
    // Privacy: never read el.textContent or el.innerText.
    vw = Number(window.innerWidth) || 0;
    vh = Number(window.innerHeight) || 0;
    if (vw <= 0 || vh <= 0) {
      return null;
    }
    rect = el.getBoundingClientRect();
    if (!rect || !(rect.width > 0) || !(rect.height > 0)) {
      return null;
    }
    left = typeof rect.left === 'number' ? rect.left : (typeof rect.x === 'number' ? rect.x : 0);
    top = typeof rect.top === 'number' ? rect.top : (typeof rect.y === 'number' ? rect.y : 0);
    x1 = clamp01(left / vw);
    y1 = clamp01(top / vh);
    x2 = clamp01((left + rect.width) / vw);
    y2 = clamp01((top + rect.height) / vh);
    if (x2 <= x1 || y2 <= y1) {
      return null;
    }
    return {
      x: round4(x1),
      y: round4(y1),
      w: round4(x2 - x1),
      h: round4(y2 - y1)
    };
  }

  function readViewport() {
    var dpr = Number(window.devicePixelRatio);
    return {
      width: Number(window.innerWidth) || 0,
      height: Number(window.innerHeight) || 0,
      dpr: Number.isFinite(dpr) && dpr > 0 ? dpr : 1
    };
  }

  function isDesktopUa() {
    var ua = window.navigator && typeof window.navigator.userAgent === 'string'
      ? window.navigator.userAgent
      : '';
    return /Windows NT|Macintosh|X11/.test(ua);
  }

  function findDialogMatching(keywords) {
    var dialogs = collectVisibleDialogs();
    var best = null;
    var bestLen = Infinity;
    var i, txt;
    for (i = 0; i < dialogs.length; i += 1) {
      txt = elementText(dialogs[i]);
      if (containsAny(txt, keywords) && txt.length < bestLen) {
        best = dialogs[i];
        bestLen = txt.length;
      }
    }
    return best;
  }

  function findButtonByText(container, includePhrases, excludePhrases) {
    var candidates, i, el, txt;
    if (!container) {
      return null;
    }
    candidates = queryAll("button, [role='button'], a, div[class*='btn'], span[class*='btn']", container);
    for (i = 0; i < candidates.length; i += 1) {
      el = candidates[i];
      if (!isVisible(el)) {
        continue;
      }
      txt = String(elementText(el)).replace(/\s+/g, '').trim();
      if (!txt || txt.length > 24) {
        continue;
      }
      if (excludePhrases && containsAny(txt, excludePhrases)) {
        continue;
      }
      if (containsAny(txt, includePhrases)) {
        return el;
      }
    }
    return null;
  }

  function requirePlayerLayer() {
    var layer = queryOne(OFFICIAL_ADAPTER.selectors.gameEventLayer);
    var client;
    if (!isVisible(layer)) {
      throw mismatchError('gameEventLayer', 'PC game event layer (.game-player__event-layer) is not visible');
    }
    client = getStore(OFFICIAL_ADAPTER.stores.client);
    if (client && !client.isConnect) {
      throw makeError('webview_disconnected', 'client_not_connected', 'Cloud game is not connected');
    }
    if (typeof layer.dispatchEvent === 'function') {
      layer.dispatchEvent(new MouseEvent('mouseenter', { view: window }));
    }
    if (typeof layer.focus === 'function') {
      try {
        layer.focus({ preventScroll: true });
      } catch (e) {
        layer.focus();
      }
    }
    return layer;
  }

  function logicalToClient(layer, x, y) {
    var nx = Number(x);
    var ny = Number(y);
    var rect, left, top;
    if (!Number.isFinite(nx) || !Number.isFinite(ny) || nx < 0 || nx > 1920 || ny < 0 || ny > 1080) {
      throw makeError('invalid_argument', 'coordinates', 'Coordinates must be inside the logical 1920x1080 game frame');
    }
    rect = layer.getBoundingClientRect();
    left = typeof rect.left === 'number' ? rect.left : (typeof rect.x === 'number' ? rect.x : 0);
    top = typeof rect.top === 'number' ? rect.top : (typeof rect.y === 'number' ? rect.y : 0);
    return {
      clientX: left + nx * rect.width / 1920,
      clientY: top + ny * rect.height / 1080
    };
  }

  function dispatchMouse(layer, type, point, extra) {
    var mods = {
      shiftKey: Boolean(extra && extra.shiftKey) || heldKeys.has('ShiftLeft') || heldKeys.has('ShiftRight'),
      ctrlKey: Boolean(extra && extra.ctrlKey) || heldKeys.has('ControlLeft') || heldKeys.has('ControlRight'),
      altKey: Boolean(extra && extra.altKey) || heldKeys.has('AltLeft') || heldKeys.has('AltRight')
    };
    var init = assignObj(
      { view: window, bubbles: true, cancelable: true },
      point || {},
      extra || {},
      mods
    );
    var ev = new MouseEvent(type, init);
    if (extra && typeof extra.movementX === 'number' && ev.movementX !== extra.movementX) {
      try {
        Object.defineProperty(ev, 'movementX', { value: extra.movementX });
      } catch (e) {
        // Ignore if non-configurable.
      }
    }
    if (extra && typeof extra.movementY === 'number' && ev.movementY !== extra.movementY) {
      try {
        Object.defineProperty(ev, 'movementY', { value: extra.movementY });
      } catch (e) {
        // Ignore if non-configurable.
      }
    }
    return layer.dispatchEvent(ev);
  }

  function resolveKeyInfo(rawKey) {
    var key = String(rawKey === undefined || rawKey === null ? '' : rawKey).trim().toLowerCase();
    var fMatch;
    if (hasOwn(KEY_TABLE, key)) {
      return KEY_TABLE[key];
    }
    if (/^[a-z]$/.test(key)) {
      return [key, 'Key' + key.toUpperCase(), key.toUpperCase().charCodeAt(0)];
    }
    if (/^[0-9]$/.test(key)) {
      return [key, 'Digit' + key, key.charCodeAt(0)];
    }
    fMatch = /^f([1-9]|1[0-2])$/.exec(key);
    if (fMatch) {
      return [key.toUpperCase(), key.toUpperCase(), 111 + Number(fMatch[1])];
    }
    throw makeError('invalid_argument', 'unsupported_key', 'Unsupported key: ' + key);
  }

  function createKeyboardEvent(type, info, repeat) {
    var code = info[1];
    var location = 0;
    if (code.slice(-4) === 'Left') {
      location = 1;
    } else if (code.slice(-5) === 'Right') {
      location = 2;
    }
    var ev = new KeyboardEvent(type, {
      key: info[0],
      code: code,
      keyCode: info[2],
      which: info[2],
      location: location,
      bubbles: true,
      cancelable: true,
      repeat: Boolean(repeat),
      shiftKey: heldKeys.has('ShiftLeft') || heldKeys.has('ShiftRight'),
      ctrlKey: heldKeys.has('ControlLeft') || heldKeys.has('ControlRight'),
      altKey: heldKeys.has('AltLeft') || heldKeys.has('AltRight')
    });
    if (ev.keyCode !== info[2]) {
      try {
        Object.defineProperty(ev, 'keyCode', { value: info[2] });
      } catch (e) {
        // Ignore on strict platforms.
      }
    }
    if (ev.which !== info[2]) {
      try {
        Object.defineProperty(ev, 'which', { value: info[2] });
      } catch (e) {
        // Ignore on strict platforms.
      }
    }
    return ev;
  }

  function forgetTimer(id) {
    var timer = timers.get(id);
    if (timer) {
      clearTimeout(timer);
    }
    timers.delete(id);
  }

  function releaseKey(info) {
    forgetTimer(info[1]);
    heldKeys.delete(info[1]);
    window.dispatchEvent(createKeyboardEvent('keyup', info, false));
  }

  function clearDragTimers(releaseIfHeld) {
    var hadActive = activeDragToken !== 0 || dragTimers.length > 0;
    var i, layer;
    activeDragToken = 0;
    for (i = 0; i < dragTimers.length; i += 1) {
      clearTimeout(dragTimers[i]);
    }
    dragTimers = [];
    if (releaseIfHeld && heldMousePoint) {
      layer = queryOne(OFFICIAL_ADAPTER.selectors.gameEventLayer);
      if (layer) {
        dispatchMouse(layer, 'mouseup', heldMousePoint, { button: 0, buttons: 0 });
      }
      heldMousePoint = null;
      forgetTimer('mouse');
    }
    return hadActive;
  }

  function armMouseSafetyTimer() {
    forgetTimer('mouse');
    timers.set('mouse', setTimeout(function () {
      var layer = queryOne(OFFICIAL_ADAPTER.selectors.gameEventLayer);
      activeDragToken = 0;
      if (heldMousePoint && layer) {
        dispatchMouse(layer, 'mouseup', heldMousePoint, { button: 0, buttons: 0 });
      }
      heldMousePoint = null;
      forgetTimer('mouse');
    }, SAFETY_RELEASE_MS));
  }

  function releaseAllInternal() {
    var keysToRelease = [];
    var hadHeldMouse = Boolean(heldMousePoint);
    var hadActiveDrag = clearDragTimers(false);
    var layer, i;

    heldKeys.forEach(function (info) {
      keysToRelease.push(info);
    });
    for (i = 0; i < keysToRelease.length; i += 1) {
      releaseKey(keysToRelease[i]);
    }

    layer = queryOne(OFFICIAL_ADAPTER.selectors.gameEventLayer);
    if (heldMousePoint && layer) {
      dispatchMouse(layer, 'mouseup', heldMousePoint, { button: 0, buttons: 0 });
    }
    heldMousePoint = null;
    forgetTimer('mouse');

    timers.forEach(function (timerId) {
      clearTimeout(timerId);
    });
    timers.clear();

    return {
      releasedKeys: keysToRelease.length,
      releasedMouse: hadHeldMouse,
      cancelledDrag: hadActiveDrag
    };
  }

  function installPointerShim() {
    var sym = Symbol.for('March7thAssistant.relativeMouse');
    var doc = getDoc();
    var docDesc, nativeGetter, nativeRequest, nativeExit, state;
    if (!doc || window[sym]) {
      return;
    }
    docDesc = typeof Document !== 'undefined' && Document.prototype
      ? Object.getOwnPropertyDescriptor(Document.prototype, 'pointerLockElement')
      : null;
    nativeGetter = docDesc && typeof docDesc.get === 'function' ? docDesc.get : null;
    nativeRequest = typeof Element !== 'undefined' && Element.prototype
      ? Element.prototype.requestPointerLock
      : null;
    nativeExit = typeof doc.exitPointerLock === 'function' ? doc.exitPointerLock : null;
    state = { element: null };
    window[sym] = state;

    Object.defineProperty(doc, 'pointerLockElement', {
      configurable: true,
      get: function () {
        if (state.element && state.element.isConnected) {
          return state.element;
        }
        return nativeGetter ? (nativeGetter.call(doc) || null) : null;
      }
    });

    if (typeof Element !== 'undefined' && Element.prototype) {
      Element.prototype.requestPointerLock = function () {
        var args = Array.prototype.slice.call(arguments);
        if (!this.closest || !this.closest(OFFICIAL_ADAPTER.selectors.gamePlayer)) {
          return nativeRequest
            ? nativeRequest.apply(this, args)
            : Promise.reject(new Error('No native pointer lock'));
        }
        state.element = this;
        doc.dispatchEvent(new Event('pointerlockchange'));
        return Promise.resolve();
      };
    }

    doc.exitPointerLock = function () {
      if (!state.element) {
        return nativeExit ? nativeExit.call(doc) : undefined;
      }
      state.element = null;
      doc.dispatchEvent(new Event('pointerlockchange'));
    };
  }

  function isSdkMouseCarrier(obj) {
    var sig = OFFICIAL_ADAPTER.sdkMethodSignature;
    if (!obj || (typeof obj !== 'object' && typeof obj !== 'function')) {
      return false;
    }
    if (obj === window || obj === getDoc() || obj === window.m7cloud) {
      return false;
    }
    try {
      return typeof obj[sig] === 'function';
    } catch (e) {
      return false;
    }
  }

  function scoreSdkCandidate(obj) {
    var score = 1;
    var bonusMethods = ['mouseDown', 'mouseUp', 'keyDown', 'keyUp', 'stopGame', 'keepPlaying', 'sendData', 'wheel'];
    var i;
    try {
      if (obj[OFFICIAL_ADAPTER.sdkMethodSignature].length >= 2) {
        score += 2;
      }
      for (i = 0; i < bonusMethods.length; i += 1) {
        if (typeof obj[bonusMethods[i]] === 'function') {
          score += 1;
        }
      }
    } catch (e) {
      // Ignore getter errors while scoring.
    }
    return score;
  }

  function findSdkFallback() {
    var chunks, webpackRequire, cache, ids, i, entry, exp;
    var best = null;
    var bestScore = -1;

    function consider(candidate) {
      var s;
      if (!isSdkMouseCarrier(candidate)) {
        return;
      }
      s = scoreSdkCandidate(candidate);
      if (s > bestScore) {
        best = candidate;
        bestScore = s;
      }
    }

    function inspectExports(exportsObj) {
      var keys, j, val, subKeys, k, subVal;
      if (!exportsObj || (typeof exportsObj !== 'object' && typeof exportsObj !== 'function')) {
        return;
      }
      consider(exportsObj);
      try {
        keys = Object.keys(exportsObj);
      } catch (e) {
        return;
      }
      for (j = 0; j < keys.length; j += 1) {
        try {
          val = exportsObj[keys[j]];
        } catch (e) {
          continue;
        }
        consider(val);
        if (keys[j] === 'default' && val && typeof val === 'object') {
          try {
            subKeys = Object.keys(val);
          } catch (e2) {
            continue;
          }
          for (k = 0; k < subKeys.length; k += 1) {
            try {
              subVal = val[subKeys[k]];
            } catch (e3) {
              continue;
            }
            consider(subVal);
          }
        }
      }
    }

    if (cachedSdkFallback && isSdkMouseCarrier(cachedSdkFallback)) {
      return cachedSdkFallback;
    }
    cachedSdkFallback = null;

    chunks = window[OFFICIAL_ADAPTER.webpackChunk];
    if (!chunks || typeof chunks.push !== 'function') {
      return null;
    }

    webpackRequire = null;
    try {
      chunks.push([
        ['m7cloud-sdk-probe-' + Date.now() + '-' + (++chunkProbeSeq)],
        {},
        function (req) {
          webpackRequire = req;
        }
      ]);
    } catch (e) {
      return null;
    }

    if (!webpackRequire || !webpackRequire.c || typeof webpackRequire.c !== 'object') {
      return null;
    }

    cache = webpackRequire.c;
    ids = Object.keys(cache);
    for (i = 0; i < ids.length; i += 1) {
      entry = cache[ids[i]];
      if (!entry || typeof entry !== 'object') {
        continue;
      }
      exp = entry.exports;
      inspectExports(exp);
    }

    if (best) {
      cachedSdkFallback = best;
    }
    return best;
  }

  function getReusableCanvas(forRgba) {
    var doc = getDoc();
    if (!doc || typeof doc.createElement !== 'function') {
      return null;
    }
    if (forRgba) {
      if (!captureCanvasRgba) {
        captureCanvasRgba = doc.createElement('canvas');
      }
      return captureCanvasRgba;
    }
    if (!captureCanvasEncoded) {
      captureCanvasEncoded = doc.createElement('canvas');
    }
    return captureCanvasEncoded;
  }

  function postFrameError(channel, reqId, errorCode, message, detail) {
    if (channel && typeof channel.postMessage === 'function') {
      try {
        channel.postMessage(JSON.stringify({
          reqId: reqId,
          ok: false,
          errorCode: errorCode,
          error: message,
          detail: detail || null,
          bridgeVersion: BRIDGE_VERSION
        }));
      } catch (e) {
        // Ignore secondary postMessage errors.
      }
    }
    return {
      ok: false,
      code: errorCode,
      error: message,
      detail: detail || null,
      reqId: reqId,
      bridgeVersion: BRIDGE_VERSION
    };
  }

  var api = {
    version: BRIDGE_VERSION,

    probe: function () {
      return runSafe(function () {
        return {
          ok: true,
          bridgeVersion: BRIDGE_VERSION,
          entryState: getEntryState(),
          loggedIn: isLoggedIn(),
          wallet: readWallet(),
          queue: readQueue(),
          dialogs: readDialogs(),
          player: readPlayer(),
          passportRect: readPassportRect(),
          viewport: readViewport(),
          desktopUa: isDesktopUa(),
          relativeStats: {
            dom: relativeStats.dom,
            sdkFallback: relativeStats.sdkFallback
          },
          frameSeq: frameSeq
        };
      });
    },

    clickEnter: function (opts) {
      return runSafe(function () {
        var S = OFFICIAL_ADAPTER.selectors;
        var signedInOnly = Boolean(opts && opts.signedInLobbyOnly);
        var state = getEntryState();
        var guideBtn, guideClosed, enterBtn;

        if (state === 'game_running' || state === 'game_loading') {
          return {
            ok: true,
            clicked: false,
            alreadyEntered: true,
            entryState: state,
            bridgeVersion: BRIDGE_VERSION
          };
        }
        if (state === 'in_queue' || state === 'select_queue') {
          return {
            ok: true,
            clicked: false,
            alreadyInQueue: true,
            entryState: state,
            bridgeVersion: BRIDGE_VERSION
          };
        }
        if (state === 'login') {
          return {
            ok: false,
            code: 'webview_not_logged_in',
            detail: 'login_iframe_visible',
            entryState: state,
            error: 'Login iframe is visible',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        if (signedInOnly && state !== 'signed_in_lobby') {
          if (isLoggedIn() && !findVisible(S.enterStartBtn)) {
            throw mismatchError('enterStartBtn', 'Signed in but enter game button (div.wel-card__content--start) not found');
          }
          return {
            ok: false,
            code: 'webview_not_logged_in',
            detail: 'not_signed_in_lobby',
            entryState: state,
            error: 'Current state is not signed_in_lobby',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        guideClosed = false;
        guideBtn = findVisible(S.guideCloseBtn);
        if (guideBtn && typeof guideBtn.click === 'function') {
          guideBtn.click();
          guideClosed = true;
        }

        state = getEntryState();
        if (state === 'game_running' || state === 'game_loading') {
          return {
            ok: true,
            clicked: false,
            guideClosed: guideClosed,
            alreadyEntered: true,
            entryState: state,
            bridgeVersion: BRIDGE_VERSION
          };
        }
        if (signedInOnly && state !== 'signed_in_lobby') {
          return {
            ok: false,
            code: 'webview_not_logged_in',
            detail: 'left_signed_in_lobby',
            guideClosed: guideClosed,
            entryState: state,
            error: 'Left signed_in_lobby before clicking enter button',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        enterBtn = findVisible(S.enterStartBtn);
        if (!enterBtn || typeof enterBtn.click !== 'function') {
          throw mismatchError('enterStartBtn', 'Enter game button (div.wel-card__content--start) not found');
        }
        enterBtn.click();
        return {
          ok: true,
          clicked: true,
          guideClosed: guideClosed,
          entryState: state,
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    selectQueue: function (preferPaid) {
      return runSafe(function () {
        var S = OFFICIAL_ADAPTER.selectors;
        var K = OFFICIAL_ADAPTER.dialogKeywords;
        var wantPaid = Boolean(preferPaid);
        var wallet = readWallet();
        var playCardActive = Boolean(wallet.playCardActive);
        var paidConfirmDialog, declineBtn, confirmBtn;
        var dialog, items, useFast, fallbackToNormal, queueIndex, target, postConfirm;

        paidConfirmDialog = findDialogMatching(K.paidTimeConfirm);
        if (paidConfirmDialog) {
          if (!wantPaid && !playCardActive) {
            declineBtn = findButtonByText(paidConfirmDialog, K.paidTimeDeclineButtons, null);
            if (declineBtn && typeof declineBtn.click === 'function') {
              declineBtn.click();
            }
            return {
              ok: false,
              code: 'cloud_paid_time_disabled',
              detail: 'paid_time_confirm',
              declined: Boolean(declineBtn),
              error: 'Paid time confirmation dialog appeared while paid time is disabled',
              bridgeVersion: BRIDGE_VERSION
            };
          }
          confirmBtn = findButtonByText(
            paidConfirmDialog,
            K.paidTimeConfirmButtons,
            K.paidTimeDeclineButtons
          );
          if (!confirmBtn || typeof confirmBtn.click !== 'function') {
            throw mismatchError('paidTimeConfirmButton', 'Paid time confirmation button not found');
          }
          confirmBtn.click();
          return {
            ok: true,
            clicked: true,
            action: 'confirm_paid_time',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        dialog = findVisible(S.queueSelectDialog);
        if (!dialog) {
          throw mismatchError('queueSelectDialog', 'Queue selection dialog not found');
        }

        useFast = false;
        fallbackToNormal = false;
        if (playCardActive) {
          useFast = true;
        } else if (wantPaid) {
          if (wallet.source !== 'none' && wallet.paidMin !== null && wallet.paidMin <= 0) {
            useFast = false;
            fallbackToNormal = true;
          } else {
            useFast = true;
          }
        }
        queueIndex = useFast ? 0 : 1;

        items = queryAll(S.queueChoiceItem, dialog);
        if (!items.length && typeof dialog.getElementsByClassName === 'function') {
          items = Array.prototype.slice.call(
            dialog.getElementsByClassName('coin-prior-choose-item')
          );
          if (!items.length) {
            items = Array.prototype.slice.call(
              dialog.getElementsByClassName('coin-prior-choose-item-include-info')
            );
          }
        }
        target = items.length > queueIndex ? items[queueIndex] : null;
        if (!target || !isVisible(target) || typeof target.click !== 'function') {
          throw mismatchError('queueChoiceItem', 'Queue choice item index ' + queueIndex + ' not found');
        }
        target.click();

        postConfirm = findDialogMatching(K.paidTimeConfirm);
        if (postConfirm) {
          if (!wantPaid && !playCardActive) {
            declineBtn = findButtonByText(postConfirm, K.paidTimeDeclineButtons, null);
            if (declineBtn && typeof declineBtn.click === 'function') {
              declineBtn.click();
            }
            return {
              ok: false,
              code: 'cloud_paid_time_disabled',
              detail: 'paid_time_confirm',
              queueIndex: queueIndex,
              declined: Boolean(declineBtn),
              error: 'Paid time confirmation dialog appeared while paid time is disabled',
              bridgeVersion: BRIDGE_VERSION
            };
          }
        }

        return {
          ok: true,
          clicked: true,
          queueIndex: queueIndex,
          queueType: queueIndex === 0 ? 'fast' : 'normal',
          fallbackToNormal: fallbackToNormal,
          paidTimeConfirmVisible: Boolean(postConfirm),
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    openLogin: function () {
      return runSafe(function () {
        var S = OFFICIAL_ADAPTER.selectors;
        var btn;
        if (hasVisible(S.loginIframe)) {
          return {
            ok: true,
            clicked: false,
            alreadyOpen: true,
            bridgeVersion: BRIDGE_VERSION
          };
        }
        btn = findVisible(S.welcomeBtn);
        if (!btn || typeof btn.click !== 'function') {
          throw mismatchError('welcomeBtn', 'Login trigger button (.welcome-wrapper__btn) not found');
        }
        btn.click();
        return {
          ok: true,
          clicked: true,
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    dismissOverlays: function () {
      return runSafe(function () {
        var S = OFFICIAL_ADAPTER.selectors;
        var K = OFFICIAL_ADAPTER.dialogKeywords;
        var actions = [];
        var guideButtons = queryAll(S.overlayGuideClose);
        var stepGuideButtons = queryAll(S.settingGuideStepBtn);
        var dialogs, i, btn, dlg, txt, btnTxt, isProtected;

        for (i = 0; i < guideButtons.length; i += 1) {
          btn = guideButtons[i];
          if (!isVisible(btn) || typeof btn.click !== 'function') {
            continue;
          }
          if (btn.closest && btn.closest(S.gamePlayer)) {
            continue;
          }
          btn.click();
          actions.push('guide_close');
        }

        for (i = 0; i < stepGuideButtons.length; i += 1) {
          btn = stepGuideButtons[i];
          if (!isVisible(btn) || typeof btn.click !== 'function') {
            continue;
          }
          btnTxt = String(elementText(btn)).replace(/\s+/g, '').trim();
          if (btnTxt && !containsAny(btnTxt, K.safeOverlayDismissButtons)) {
            continue;
          }
          btn.click();
          actions.push('setting_guide_step');
        }

        dialogs = collectVisibleDialogs();
        for (i = 0; i < dialogs.length; i += 1) {
          dlg = dialogs[i];
          if (dlg.closest && dlg.closest(S.gamePlayer)) {
            continue;
          }
          if (dlg.matches && dlg.matches(S.queueSelectDialog)) {
            continue;
          }
          if (queryOne(S.loginIframe, dlg)) {
            continue;
          }
          txt = elementText(dlg);
          isProtected =
            containsAny(txt, K.insufficientTime) ||
            containsAny(txt, K.paidTimeConfirm) ||
            containsAny(txt, K.queueExitConfirm) ||
            containsAny(txt, K.disconnectDuplicateLogin) ||
            containsAny(txt, K.disconnectKickedIdle) ||
            containsAny(txt, K.disconnectSessionEnded) ||
            containsAny(txt, K.compatibleModePrompt) ||
            containsAny(txt, K.disconnectRenderFailed) ||
            containsAny(txt, K.disconnectNetwork) ||
            containsAny(txt, K.browserUnsupported);
          if (isProtected) {
            continue;
          }
          btn = null;
          if (containsAny(txt, K.agreementDialogs)) {
            btn = findButtonByText(dlg, K.agreementAcceptButtons, null);
            if (btn && typeof btn.click === 'function') {
              btn.click();
              actions.push('agreement_accept');
              continue;
            }
          }
          btn = findButtonByText(dlg, K.safeOverlayDismissButtons, null);
          if (btn && typeof btn.click === 'function') {
            btn.click();
            actions.push('dialog_dismiss');
          }
        }

        return {
          ok: true,
          dismissed: actions.length,
          actions: actions,
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    leaveQueue: function () {
      return runSafe(function () {
        var S = OFFICIAL_ADAPTER.selectors;
        var K = OFFICIAL_ADAPTER.dialogKeywords;
        var dispatchStore = getStore(OFFICIAL_ADAPTER.stores.dispatch);
        var confirmDialog, confirmBtn, quitBtn, queuing, queueRoots, candidates, i, j, txt;

        confirmDialog = findDialogMatching(K.queueExitConfirm);
        if (confirmDialog) {
          confirmBtn = findButtonByText(
            confirmDialog,
            K.queueExitConfirmButtons,
            K.queueExitCancelButtons
          );
          if (confirmBtn && typeof confirmBtn.click === 'function') {
            confirmBtn.click();
            return {
              ok: true,
              clicked: true,
              action: 'confirm_leave_queue',
              queuing: Boolean(hasVisible(S.waitingInQueue) || (dispatchStore && dispatchStore.isQueuing)),
              bridgeVersion: BRIDGE_VERSION
            };
          }
          throw mismatchError('queueExitConfirmButton', 'Queue exit confirmation button not found');
        }

        queuing = Boolean(hasVisible(S.waitingInQueue) || (dispatchStore && dispatchStore.isQueuing));
        if (!queuing) {
          return {
            ok: true,
            clicked: false,
            action: 'not_queuing',
            queuing: false,
            bridgeVersion: BRIDGE_VERSION
          };
        }

        quitBtn = findVisible(S.queueQuitBtn);
        if (!quitBtn) {
          queueRoots = queryAll(S.waitingInQueue);
          for (i = 0; i < queueRoots.length && !quitBtn; i += 1) {
            if (!isVisible(queueRoots[i])) {
              continue;
            }
            candidates = queryAll('button, div, span', queueRoots[i]);
            for (j = 0; j < candidates.length; j += 1) {
              if (!isVisible(candidates[j])) {
                continue;
              }
              txt = String(elementText(candidates[j])).replace(/\s+/g, '').trim();
              if (txt === '退出排队') {
                quitBtn = candidates[j];
                break;
              }
            }
          }
        }
        if (!quitBtn || typeof quitBtn.click !== 'function') {
          throw mismatchError('queueQuitBtn', 'Queue quit button (.waiting-in-queue-footer) not found');
        }
        quitBtn.click();

        confirmDialog = findDialogMatching(K.queueExitConfirm);
        if (confirmDialog) {
          confirmBtn = findButtonByText(
            confirmDialog,
            K.queueExitConfirmButtons,
            K.queueExitCancelButtons
          );
          if (confirmBtn && typeof confirmBtn.click === 'function') {
            confirmBtn.click();
            return {
              ok: true,
              clicked: true,
              action: 'clicked_and_confirmed',
              queuing: Boolean(hasVisible(S.waitingInQueue) || (dispatchStore && dispatchStore.isQueuing)),
              bridgeVersion: BRIDGE_VERSION
            };
          }
        }

        return {
          ok: true,
          clicked: true,
          action: 'clicked_quit',
          queuing: Boolean(hasVisible(S.waitingInQueue) || (dispatchStore && dispatchStore.isQueuing)),
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    stopGame: function () {
      return runSafe(function () {
        var client, ret;
        clipboardBuffer = null;
        releaseAllInternal();
        client = getStore(OFFICIAL_ADAPTER.stores.client);
        if (!client || typeof client.stopGame !== 'function') {
          throw mismatchError('client.stopGame', 'Pinia client.stopGame is unavailable');
        }
        ret = client.stopGame(true, false);
        if (ret && typeof ret.catch === 'function') {
          ret.catch(function () {});
        }
        return {
          ok: true,
          called: true,
          connected: Boolean(client.isConnect),
          started: Boolean(client.isStart),
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    key: function (keyName, down) {
      return runSafe(function () {
        var info = resolveKeyInfo(keyName);
        var repeat;
        if (typeof down !== 'boolean') {
          throw makeError('invalid_argument', 'down', 'down must be a boolean');
        }
        if (!down) {
          releaseKey(info);
          return {
            ok: true,
            dispatched: true,
            code: info[1],
            down: false,
            source: 'dom',
            confirmation: 'check_new_frame',
            bridgeVersion: BRIDGE_VERSION
          };
        }
        requirePlayerLayer();
        repeat = timers.has(info[1]);
        forgetTimer(info[1]);
        heldKeys.set(info[1], info);
        timers.set(info[1], setTimeout(function () {
          releaseKey(info);
        }, SAFETY_RELEASE_MS));
        window.dispatchEvent(createKeyboardEvent('keydown', info, repeat));
        return {
          ok: true,
          dispatched: true,
          code: info[1],
          down: true,
          source: 'dom',
          safetyReleaseMs: SAFETY_RELEASE_MS,
          confirmation: 'check_new_frame',
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    mouse: function (action, x, y, extra) {
      return runSafe(function () {
        var layer = requirePlayerLayer();
        var opts = extra && typeof extra === 'object' ? extra : {};
        var doc = getDoc();
        var deltaY, wheelInit, wheelPoint, wheelTarget;
        var point, endX, endY, durationMs, steps, token, startX, startY, s;

        if (action === 'wheel') {
          var wx, wy;
          deltaY = opts.deltaY !== undefined && opts.deltaY !== null ? Number(opts.deltaY) : Number(y);
          if (!Number.isFinite(deltaY)) {
            throw makeError('invalid_argument', 'deltaY', 'Wheel deltaY must be finite');
          }
          wheelInit = {
            view: window,
            bubbles: true,
            cancelable: true,
            deltaY: deltaY,
            shiftKey: Boolean(opts.shiftKey) || heldKeys.has('ShiftLeft') || heldKeys.has('ShiftRight'),
            ctrlKey: Boolean(opts.ctrlKey) || heldKeys.has('ControlLeft') || heldKeys.has('ControlRight'),
            altKey: Boolean(opts.altKey) || heldKeys.has('AltLeft') || heldKeys.has('AltRight')
          };
          wx = opts.x !== undefined && opts.x !== null ? Number(opts.x) : Number(x);
          wy = opts.y !== undefined && opts.y !== null
            ? Number(opts.y)
            : (opts.deltaY !== undefined && opts.deltaY !== null ? Number(y) : NaN);
          if (
            Number.isFinite(wx) &&
            Number.isFinite(wy) &&
            wx >= 0 &&
            wx <= 1920 &&
            wy >= 0 &&
            wy <= 1080
          ) {
            wheelPoint = logicalToClient(layer, wx, wy);
            wheelInit.clientX = wheelPoint.clientX;
            wheelInit.clientY = wheelPoint.clientY;
          }
          wheelTarget = doc && doc.body ? doc.body : layer;
          wheelTarget.dispatchEvent(new WheelEvent('wheel', wheelInit));
          return {
            ok: true,
            dispatched: true,
            action: 'wheel',
            deltaY: deltaY,
            source: 'dom',
            confirmation: 'check_new_frame',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        var mouseMods = {
          altKey: Boolean(opts.altKey),
          shiftKey: Boolean(opts.shiftKey),
          ctrlKey: Boolean(opts.ctrlKey)
        };

        if (action === 'drag') {
          startX = Number(x);
          startY = Number(y);
          endX = Number(opts.endX);
          endY = Number(opts.endY);
          point = logicalToClient(layer, startX, startY);
          logicalToClient(layer, endX, endY);
          clearDragTimers(true);
          durationMs = opts.durationMs !== undefined && opts.durationMs !== null
            ? Number(opts.durationMs)
            : 300;
          if (!Number.isFinite(durationMs) || durationMs < 0) {
            durationMs = 300;
          }
          if (durationMs > MAX_DRAG_DURATION_MS) {
            durationMs = MAX_DRAG_DURATION_MS;
          }
          steps = opts.steps !== undefined && opts.steps !== null ? Math.floor(Number(opts.steps)) : 0;
          if (!Number.isFinite(steps) || steps < 2) {
            steps = durationMs === 0 ? 4 : Math.max(4, Math.min(30, Math.round(durationMs / 25)));
          }

          heldMousePoint = point;
          dispatchMouse(layer, 'mousemove', point, assignObj({ buttons: 0 }, mouseMods));
          dispatchMouse(layer, 'mousedown', point, assignObj({ button: 0, buttons: 1 }, mouseMods));

          if (durationMs === 0) {
            for (s = 1; s <= steps; s += 1) {
              point = logicalToClient(
                layer,
                startX + (endX - startX) * (s / steps),
                startY + (endY - startY) * (s / steps)
              );
              heldMousePoint = point;
              dispatchMouse(layer, 'mousemove', point, assignObj({ buttons: 1 }, mouseMods));
            }
            dispatchMouse(layer, 'mouseup', point, assignObj({ button: 0, buttons: 0 }, mouseMods));
            heldMousePoint = null;
            forgetTimer('mouse');
            return {
              ok: true,
              dispatched: true,
              action: 'drag',
              steps: steps,
              durationMs: 0,
              source: 'dom',
              confirmation: 'check_new_frame',
              bridgeVersion: BRIDGE_VERSION
            };
          }

          dragSeq += 1;
          token = dragSeq;
          activeDragToken = token;
          armMouseSafetyTimer();

          (function scheduleDragSteps(dragToken, sx, sy, ex, ey, totalSteps, totalDuration, modsSnapshot) {
            var idx;
            for (idx = 1; idx <= totalSteps; idx += 1) {
              (function (stepIndex) {
                var delay = Math.round(totalDuration * stepIndex / totalSteps);
                var isLast = stepIndex === totalSteps;
                var tid = setTimeout(function () {
                  var currentLayer, progress, curPt;
                  if (activeDragToken !== dragToken) {
                    return;
                  }
                  try {
                    currentLayer = queryOne(OFFICIAL_ADAPTER.selectors.gameEventLayer);
                    if (!currentLayer) {
                      clearDragTimers(false);
                      heldMousePoint = null;
                      forgetTimer('mouse');
                      return;
                    }
                    progress = stepIndex / totalSteps;
                    curPt = logicalToClient(
                      currentLayer,
                      sx + (ex - sx) * progress,
                      sy + (ey - sy) * progress
                    );
                    heldMousePoint = curPt;
                    dispatchMouse(currentLayer, 'mousemove', curPt, assignObj({ buttons: 1 }, modsSnapshot));
                    if (isLast) {
                      dispatchMouse(currentLayer, 'mouseup', curPt, assignObj({ button: 0, buttons: 0 }, modsSnapshot));
                      activeDragToken = 0;
                      dragTimers = [];
                      heldMousePoint = null;
                      forgetTimer('mouse');
                    }
                  } catch (e) {
                    clearDragTimers(false);
                    heldMousePoint = null;
                    forgetTimer('mouse');
                  }
                }, delay);
                dragTimers.push(tid);
              })(idx);
            }
          })(token, startX, startY, endX, endY, steps, durationMs, mouseMods);

          return {
            ok: true,
            dispatched: true,
            action: 'drag',
            steps: steps,
            durationMs: durationMs,
            safetyReleaseMs: SAFETY_RELEASE_MS,
            source: 'dom',
            confirmation: 'check_new_frame',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        point = logicalToClient(layer, x, y);
        if (action === 'move') {
          if (timers.has('mouse')) {
            heldMousePoint = point;
          }
          dispatchMouse(layer, 'mousemove', point, assignObj({ buttons: timers.has('mouse') ? 1 : 0 }, mouseMods));
        } else if (action === 'down') {
          clearDragTimers(false);
          heldMousePoint = point;
          dispatchMouse(layer, 'mousemove', point, assignObj({ buttons: 0 }, mouseMods));
          dispatchMouse(layer, 'mousedown', point, assignObj({ button: 0, buttons: 1 }, mouseMods));
          armMouseSafetyTimer();
        } else if (action === 'up') {
          clearDragTimers(false);
          forgetTimer('mouse');
          heldMousePoint = null;
          dispatchMouse(layer, 'mouseup', point, assignObj({ button: 0, buttons: 0 }, mouseMods));
        } else if (action === 'click') {
          clearDragTimers(true);
          dispatchMouse(layer, 'mousemove', point, assignObj({ buttons: 0 }, mouseMods));
          dispatchMouse(layer, 'mousedown', point, assignObj({ button: 0, buttons: 1 }, mouseMods));
          dispatchMouse(layer, 'mouseup', point, assignObj({ button: 0, buttons: 0 }, mouseMods));
        } else {
          throw makeError('invalid_argument', 'mouse_action', 'Unsupported mouse action: ' + action);
        }

        return {
          ok: true,
          dispatched: true,
          action: action,
          source: 'dom',
          confirmation: 'check_new_frame',
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    relative: function (dx, dy) {
      return runSafe(function () {
        var ndx = Number(dx);
        var ndy = dy === undefined || dy === null ? 0 : Number(dy);
        var layer, client, mouse, rect, left, top, path, sdk;

        if (
          !Number.isFinite(ndx) ||
          !Number.isFinite(ndy) ||
          Math.abs(ndx) > MAX_RELATIVE_DELTA ||
          Math.abs(ndy) > MAX_RELATIVE_DELTA
        ) {
          throw makeError(
            'invalid_argument',
            'relative_bounds',
            'Relative movement must be finite and at most ' + MAX_RELATIVE_DELTA + ' pixels per axis'
          );
        }

        layer = requirePlayerLayer();
        client = getStore(OFFICIAL_ADAPTER.stores.client);
        if (client && client.showGameMenu) {
          throw makeError('game_menu_open', 'showGameMenu', 'Cloud-game menu is open');
        }
        mouse = getStore(OFFICIAL_ADAPTER.stores.gameMouse);
        if (mouse && !mouse.isRemoteCursorLocked) {
          throw makeError('cursor_not_locked', 'isRemoteCursorLocked', 'Remote cursor is unlocked; camera rotation is not applicable');
        }

        installPointerShim();
        if (mouse) {
          if (typeof mouse.lockPointer === 'function') {
            try {
              Promise.resolve(mouse.lockPointer()).catch(function () {});
            } catch (e) {
              // Ignore sync errors from lockPointer and allow fallback.
            }
          }
          if (typeof mouse.setCursorStatus === 'function') {
            try {
              Promise.resolve(mouse.setCursorStatus()).catch(function () {});
            } catch (e2) {
              // Ignore sync errors from setCursorStatus and allow fallback.
            }
          }
        }

        if (mouse && mouse.isCursorStatusSynced && mouse.isCursorLocked) {
          rect = layer.getBoundingClientRect();
          left = typeof rect.left === 'number' ? rect.left : (typeof rect.x === 'number' ? rect.x : 0);
          top = typeof rect.top === 'number' ? rect.top : (typeof rect.y === 'number' ? rect.y : 0);
          dispatchMouse(
            layer,
            'mousemove',
            { clientX: left + rect.width / 2, clientY: top + rect.height / 2 },
            { movementX: ndx, movementY: ndy }
          );
          relativeStats.dom += 1;
          path = 'dom';
        } else {
          sdk = findSdkFallback();
          if (!sdk) {
            throw mismatchError('sdk_relative_mouse', 'Official player SDK mouseMove fallback is unavailable');
          }
          sdk[OFFICIAL_ADAPTER.sdkMethodSignature]({ x: 0.5, y: 0.5 }, { x: ndx, y: ndy });
          relativeStats.sdkFallback += 1;
          path = 'sdk_fallback';
        }

        return {
          ok: true,
          dispatched: true,
          dx: ndx,
          dy: ndy,
          path: path,
          source: path,
          relativeStats: {
            dom: relativeStats.dom,
            sdkFallback: relativeStats.sdkFallback
          },
          confirmation: 'check_new_frame',
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    releaseAll: function () {
      return runSafe(function () {
        var stats = releaseAllInternal();
        return {
          ok: true,
          releasedKeys: stats.releasedKeys,
          releasedMouse: stats.releasedMouse,
          cancelledDrag: stats.cancelledDrag,
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    captureFrame: function (reqId, format, quality, crop, useArrayBuffer) {
      var t0 = nowMs();
      var channel = window.m7frameChannel;
      var rawFmt, fmt, qNum, q, source, tag, sw, sh;
      var c, c0, c1, c2, c3, left, top, width, height;
      var canvas, ctx, tDraw, drawMs, imgData, data, buf, jsMs;
      var mime, tEncStart, dataUrl, encodeMs;

      if (!channel || typeof channel.postMessage !== 'function') {
        return {
          ok: false,
          code: 'webview_frame_failed',
          detail: 'm7frameChannel',
          error: 'm7frameChannel WebMessageListener is unavailable',
          reqId: reqId,
          bridgeVersion: BRIDGE_VERSION
        };
      }

      try {
        rawFmt = format ? String(format).trim().toLowerCase() : 'auto';
        if (rawFmt === 'auto') {
          fmt = useArrayBuffer ? 'rgba' : 'jpeg';
        } else if (rawFmt === 'jpg') {
          fmt = 'jpeg';
        } else {
          fmt = rawFmt;
        }
        if (fmt !== 'rgba' && fmt !== 'jpeg' && fmt !== 'png' && fmt !== 'webp') {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Unsupported frame format: ' + rawFmt, 'format');
        }
        if (fmt === 'rgba' && !useArrayBuffer) {
          return postFrameError(
            channel,
            reqId,
            'webview_frame_failed',
            'ArrayBuffer transport is not supported on this WebView',
            'array_buffer_unsupported'
          );
        }

        source = queryOne(OFFICIAL_ADAPTER.selectors.gameVideo);
        if (!source) {
          return postFrameError(channel, reqId, 'webview_no_frame', 'Cloud-game video or canvas is not available', 'gameVideo');
        }
        tag = source.tagName ? String(source.tagName).toUpperCase() : '';
        if (tag !== 'VIDEO' && tag !== 'CANVAS') {
          return postFrameError(channel, reqId, 'webview_no_frame', 'Unsupported frame source: ' + tag, 'sourceTag');
        }

        if (tag === 'VIDEO') {
          if (typeof source.readyState !== 'number' || !Number.isFinite(source.readyState) || source.readyState < 2) {
            return postFrameError(channel, reqId, 'webview_no_frame', 'Video has no decoded current frame', 'video_ready_state');
          }
          sw = safeDim(source.videoWidth);
          sh = safeDim(source.videoHeight);
          if (!(sw > 0 && sh > 0)) {
            return postFrameError(channel, reqId, 'webview_no_frame', 'Video dimensions are not ready', 'video_dimensions');
          }
        } else {
          sw = safeDim(source.width);
          sh = safeDim(source.height);
          if (!(sw > 0 && sh > 0) || (sw === 300 && sh === 150)) {
            return postFrameError(channel, reqId, 'webview_no_frame', 'Canvas frame source is not ready (' + sw + 'x' + sh + ')', 'canvas_dimensions');
          }
        }

        if (sw > 4096 || sh > 2160) {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Excessive source frame dimensions: ' + sw + 'x' + sh, 'source_bounds');
        }

        c = Array.isArray(crop) && crop.length === 4 ? crop : [0, 0, 1, 1];
        c0 = Number(c[0]);
        c1 = Number(c[1]);
        c2 = Number(c[2]);
        c3 = Number(c[3]);
        if (!Number.isFinite(c0) || !Number.isFinite(c1) || !Number.isFinite(c2) || !Number.isFinite(c3)) {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Invalid crop parameters', 'crop');
        }
        c0 = clamp01(c0);
        c1 = clamp01(c1);
        c2 = clamp01(c2);
        c3 = clamp01(c3);
        left = Math.min(sw - 1, Math.max(0, Math.floor(sw * c0)));
        top = Math.min(sh - 1, Math.max(0, Math.floor(sh * c1)));
        width = Math.min(sw - left, Math.max(1, Math.floor(sw * c2)));
        height = Math.min(sh - top, Math.max(1, Math.floor(sh * c3)));

        canvas = getReusableCanvas(fmt === 'rgba');
        if (!canvas) {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Unable to create offscreen canvas', 'canvas');
        }
        if (canvas.width !== width) {
          canvas.width = width;
        }
        if (canvas.height !== height) {
          canvas.height = height;
        }
        ctx = fmt === 'rgba'
          ? canvas.getContext('2d', { willReadFrequently: true })
          : canvas.getContext('2d');
        if (!ctx) {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Canvas 2D context is unavailable', 'canvas_context');
        }

        ctx.drawImage(source, left, top, width, height, 0, 0, width, height);
        tDraw = nowMs();
        drawMs = round1(tDraw - t0);

        if (fmt === 'rgba') {
          imgData = ctx.getImageData(0, 0, width, height);
          data = imgData && imgData.data;
          if (!data || !data.buffer) {
            return postFrameError(channel, reqId, 'webview_frame_failed', 'getImageData returned empty buffer', 'get_image_data');
          }
          buf = data.buffer;
          if (data.byteOffset !== 0 || buf.byteLength !== data.byteLength) {
            buf = buf.slice(data.byteOffset, data.byteOffset + data.byteLength);
          }
          frameSeq += 1;
          jsMs = round1(nowMs() - t0);
          channel.postMessage(JSON.stringify({
            reqId: reqId,
            ok: true,
            format: 'rgba',
            width: width,
            height: height,
            sourceWidth: sw,
            sourceHeight: sh,
            frameSeq: frameSeq,
            drawMs: drawMs,
            jsMs: jsMs,
            bridgeVersion: BRIDGE_VERSION
          }));
          channel.postMessage(buf);
          return {
            ok: true,
            dispatched: true,
            reqId: reqId,
            format: 'rgba',
            bridgeVersion: BRIDGE_VERSION
          };
        }

        qNum = quality === undefined || quality === null ? 92 : Number(quality);
        if (!Number.isFinite(qNum) || qNum <= 0) {
          qNum = 92;
        }
        q = qNum > 1 ? Math.min(1, Math.max(0.1, qNum / 100)) : Math.min(1, Math.max(0.1, qNum));
        mime = 'image/' + fmt;
        tEncStart = nowMs();
        dataUrl = fmt === 'png' ? canvas.toDataURL(mime) : canvas.toDataURL(mime, q);
        if (typeof dataUrl !== 'string' || dataUrl.indexOf('data:image/') !== 0 || dataUrl.indexOf(';base64,') === -1) {
          return postFrameError(channel, reqId, 'webview_frame_failed', 'Canvas toDataURL produced invalid output', 'to_data_url');
        }
        encodeMs = round1(nowMs() - tEncStart);
        jsMs = round1(nowMs() - t0);
        frameSeq += 1;
        channel.postMessage(JSON.stringify({
          reqId: reqId,
          ok: true,
          format: fmt,
          width: width,
          height: height,
          sourceWidth: sw,
          sourceHeight: sh,
          frameSeq: frameSeq,
          drawMs: drawMs,
          encodeMs: encodeMs,
          jsMs: jsMs,
          dataUrl: dataUrl,
          bridgeVersion: BRIDGE_VERSION
        }));
        return {
          ok: true,
          dispatched: true,
          reqId: reqId,
          format: fmt,
          bridgeVersion: BRIDGE_VERSION
        };
      } catch (err) {
        return postFrameError(channel, reqId, 'webview_frame_failed', errorMessage(err), 'capture_exception');
      }
    },

    /**
     * 同步明文到远端云游戏剪贴板（供兑换码步骤点击游戏内「粘贴」使用）。
     * 官方网页两套剪贴板通道同时支持：
     * 1) 游戏内点「粘贴」触发 SdkCloudInvoker.cloudGetClipboardData -> navigator.clipboard.readText()，
     *    但 Android WebView 默认拒绝网页 clipboard-read 权限；此处在 navigator.clipboard 上安全覆写 readText，
     *    仅当本次由宿主写入 clipboardBuffer 时返回对应文本，退出云游戏时清空。
     * 2) 同时在 document 派发合成 paste 事件，触发官方页 onPaste -> SDK sendClipboardString (IME_CLIPBOARD)。
     */
    setClipboard: function (text) {
      var raw = text === undefined || text === null ? '' : String(text);
      var cleaned = raw.replace(/[\r\n]/g, '');
      var client, menuOpen, hooked, evt, readByPage, sdk, sdkSent, err;

      if (!cleaned) {
        return {
          ok: false,
          code: 'invalid_argument',
          message: 'Clipboard text is empty',
          bridgeVersion: BRIDGE_VERSION
        };
      }

      clipboardBuffer = cleaned;
      hooked = ensureClipboardReadHook();
      client = getStore(OFFICIAL_ADAPTER.stores.client);
      menuOpen = !!(client && client.showGameMenu === true);
      readByPage = false;
      sdkSent = false;
      err = null;

      try {
        try {
          evt = new Event('paste', { bubbles: true, cancelable: true });
        } catch (e1) {
          evt = document.createEvent('Event');
          evt.initEvent('paste', true, true);
        }
        Object.defineProperty(evt, 'clipboardData', {
          configurable: true,
          value: {
            types: ['text/plain'],
            getData: function (type) {
              var t = type ? String(type).toLowerCase() : 'text/plain';
              if (t === 'text/plain' || t === 'text' || t === '') {
                readByPage = true;
                return cleaned;
              }
              return '';
            }
          }
        });
        document.dispatchEvent(evt);
      } catch (e2) {
        err = errorMessage(e2);
      }

      if (!readByPage) {
        try {
          sdk = findSdkFallback();
          if (sdk && typeof sdk.sendClipboardString === 'function') {
            sdkSent = !!sdk.sendClipboardString(cleaned);
          }
        } catch (e3) {
          err = err || errorMessage(e3);
        }
      }

      try {
        if (navigator && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
          navigator.clipboard.writeText(cleaned).catch(function () {});
        }
      } catch (e4) {}

      if (hooked || readByPage || sdkSent) {
        return {
          ok: true,
          dispatched: true,
          method: hooked ? 'clipboard_read_hook' : (readByPage ? 'paste_event' : 'sdk'),
          hooked: hooked,
          readByPage: readByPage,
          sdkSent: sdkSent,
          menuOpen: menuOpen,
          bridgeVersion: BRIDGE_VERSION
        };
      }

      return {
        ok: false,
        code: 'clipboard_not_synced',
        message: err || (menuOpen ? 'Cloud game menu is open; paste listener skipped' : 'Official page clipboard sync unavailable'),
        dispatched: !err,
        hooked: false,
        readByPage: false,
        sdkSent: false,
        menuOpen: menuOpen,
        bridgeVersion: BRIDGE_VERSION
      };
    },

    applyStreamSettings: function (opts) {
      return runSafe(function () {
        var o = opts && typeof opts === 'object' ? opts : {};
        var hasCompat = typeof o.compatibleMode === 'boolean';
        var compatVal = hasCompat ? Boolean(o.compatibleMode) : null;
        var hasFps = typeof o.fps === 'number' && Number.isFinite(o.fps) && o.fps > 0;
        var fpsVal = hasFps ? Math.floor(o.fps) : null;
        var hasHideGuide = typeof o.hideSettingGuide === 'boolean';
        var guideVal = hasHideGuide ? !o.hideSettingGuide : null;
        var hasGameLang = typeof o.gameLang === 'string' && o.gameLang.trim().length > 0;
        var gameLangVal = hasGameLang ? o.gameLang.trim() : null;
        var storageKey = 'clgm_web_app_settings_hkrpg_cn';
        var preObj = {};
        var postObj = {};
        var merged = {};
        var raw = null;
        var storageChanged = false;
        var appliedViaStore = false;
        var requiredStores = 0;
        var appliedRequiredStores = 0;
        var updatedStores = [];
        var cs, fs, gs, gl, connectV2, codeType;

        function readSettingsStorage() {
          var parsed = {};
          if (typeof window === 'undefined' || !window.localStorage) {
            return parsed;
          }
          raw = window.localStorage.getItem(storageKey);
          if (raw) {
            try {
              parsed = JSON.parse(raw) || {};
            } catch (eParse) {
              parsed = {};
            }
          }
          if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
            parsed = {};
          }
          return parsed;
        }

        function applySubStore(store, val, name) {
          var ret;
          if (!store) {
            return false;
          }
          try {
            if (typeof store.update === 'function') {
              ret = store.update(val);
              if (ret && typeof ret.catch === 'function') {
                ret.catch(function () {});
              }
            } else {
              if ('storage' in store) {
                store.storage = val;
              }
              store.current = val;
            }
            updatedStores.push(name);
            return true;
          } catch (e) {
            return false;
          }
        }

        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            preObj = readSettingsStorage();
            if (hasCompat && preObj.compatibleModeSwitch !== compatVal) {
              storageChanged = true;
            }
            if (hasFps && preObj.fpsSetting !== fpsVal) {
              storageChanged = true;
            }
            if (hasHideGuide) {
              if (preObj.showGameMenuSettingGuide !== guideVal) {
                storageChanged = true;
              }
              if (preObj.showGameMenuSettingGuideMigratedFromUseConfig !== true) {
                storageChanged = true;
              }
            }
            if (hasGameLang && preObj.gameLang !== gameLangVal) {
              storageChanged = true;
            }
          }
        } catch (ePreStorage) {}

        if (hasCompat) {
          requiredStores += 1;
          cs = getSettingSubStore(OFFICIAL_ADAPTER.stores.compatibleModeSwitch, 'compatibleModeSwitch');
          if (applySubStore(cs, compatVal, 'compatibleModeSwitch')) {
            appliedRequiredStores += 1;
          }
        }
        if (hasFps) {
          fs = getSettingSubStore(OFFICIAL_ADAPTER.stores.fpsSetting, 'fpsSetting');
          applySubStore(fs, fpsVal, 'fpsSetting');
        }
        if (hasHideGuide) {
          gs = getSettingSubStore(OFFICIAL_ADAPTER.stores.showGameMenuSettingGuide, 'gameMenuSettingGuideSwitch');
          applySubStore(gs, guideVal, 'showGameMenuSettingGuide');
        }
        if (hasGameLang) {
          requiredStores += 1;
          gl = getSettingSubStore(OFFICIAL_ADAPTER.stores.gameLang, 'gameLang');
          if (applySubStore(gl, gameLangVal, 'gameLang')) {
            appliedRequiredStores += 1;
          }
        }
        appliedViaStore = requiredStores > 0 && appliedRequiredStores === requiredStores;

        // 在 Pinia update() 之后再合并写回 localStorage，避免部分 store 缺失时被其它 store 的 VueUse useStorage 整包覆盖。
        try {
          if (typeof window !== 'undefined' && window.localStorage) {
            postObj = readSettingsStorage();
            merged = assignObj({}, preObj, postObj);
            if (hasCompat) {
              merged.compatibleModeSwitch = compatVal;
            }
            if (hasFps) {
              merged.fpsSetting = fpsVal;
            }
            if (hasHideGuide) {
              merged.showGameMenuSettingGuide = guideVal;
              merged.showGameMenuSettingGuideMigratedFromUseConfig = true;
            }
            if (hasGameLang) {
              merged.gameLang = gameLangVal;
            }
            window.localStorage.setItem(storageKey, JSON.stringify(merged));
          }
        } catch (eStorage) {}

        codeType = null;
        try {
          connectV2 = getStore(OFFICIAL_ADAPTER.stores.connectV2);
          if (connectV2 && connectV2.videoCoding && connectV2.videoCoding.codeType !== undefined && connectV2.videoCoding.codeType !== null) {
            codeType = String(connectV2.videoCoding.codeType);
          }
        } catch (eCode) {}

        return {
          ok: true,
          storageChanged: storageChanged,
          appliedViaStore: appliedViaStore,
          updatedStores: updatedStores,
          compatibleMode: readCompatibleModeCurrent(),
          gameLang: readGameLangCurrent(),
          codeType: codeType,
          bridgeVersion: BRIDGE_VERSION
        };
      });
    },

    startGameUidFetch: function (timeoutMs) {
      return runSafe(function () {
        var ms = (typeof timeoutMs === 'number' && isFinite(timeoutMs) && timeoutMs > 0)
          ? Math.floor(timeoutMs)
          : 4000;
        var reqId = 'uid_' + (++gameUidFetchSeq);
        var task = { reqId: reqId, done: false, ok: false, uids: [] };
        var controller = null;
        var timer = null;
        var opts;

        gameUidFetchTasks[reqId] = task;
        gameUidFetchOrder.push(reqId);
        trimGameUidFetchTasks();

        function finish(ok, uids) {
          if (task.done) {
            return;
          }
          task.done = true;
          task.ok = Boolean(ok);
          task.uids = Array.isArray(uids) ? uids : [];
          if (timer !== null) {
            try {
              clearTimeout(timer);
            } catch (eClear) {}
            timer = null;
          }
        }

        if (typeof fetch !== 'function') {
          finish(false, []);
          return { ok: true, reqId: reqId, done: true, uids: [] };
        }

        try {
          if (typeof AbortController === 'function') {
            controller = new AbortController();
          }
        } catch (eAbortInit) {}

        timer = setTimeout(function () {
          try {
            if (controller) {
              controller.abort();
            }
          } catch (eAbort) {}
          finish(false, []);
        }, ms);

        opts = { credentials: 'include' };
        if (controller) {
          opts.signal = controller.signal;
        }

        fetch(GAME_ROLES_API_URL, opts)
          .then(function (resp) {
            return (resp && resp.ok) ? resp.json() : null;
          })
          .then(function (body) {
            var seen, uids, list, i, role, uid;
            if (!body || body.retcode !== 0 || !body.data || !Array.isArray(body.data.list)) {
              finish(false, []);
              return;
            }
            seen = Object.create(null);
            uids = [];
            list = body.data.list;
            for (i = 0; i < list.length; i++) {
              role = list[i];
              if (!role || typeof role !== 'object') {
                continue;
              }
              if (role.game_biz && role.game_biz !== 'hkrpg_cn') {
                continue;
              }
              uid = normalizeGameUid(role.game_uid);
              if (uid && !seen[uid]) {
                seen[uid] = true;
                uids.push(uid);
              }
            }
            finish(true, uids);
          })
          .catch(function () {
            finish(false, []);
          });

        return { ok: true, reqId: reqId, done: task.done, uids: task.uids.slice() };
      });
    },

    readGameUidFetch: function (reqId) {
      return runSafe(function () {
        var key = reqId === undefined || reqId === null ? '' : String(reqId);
        var task = key && gameUidFetchTasks[key];
        if (!task) {
          return { ok: true, reqId: key, done: true, uids: [] };
        }
        return {
          ok: true,
          reqId: task.reqId,
          done: Boolean(task.done),
          uids: task.uids.slice()
        };
      });
    },

    keepPlaying: function () {
      return runSafe(function () {
        var client = getStore(OFFICIAL_ADAPTER.stores.client);
        var sdk;
        if (client && typeof client === 'object') {
          if (client.isConnect === false) {
            return { ok: true, sent: false, via: 'not_connected' };
          }
          if (typeof client.onAnyAction === 'function') {
            if (!client.isConnect) {
              return { ok: true, sent: false, via: 'not_connected' };
            }
            try {
              client.onAnyAction(true, false, true);
              return { ok: true, sent: true, via: 'pinia.onAnyAction' };
            } catch (ePinia) {
              sdk = findSdkFallback();
              if (sdk && typeof sdk.keepPlaying === 'function') {
                sdk.keepPlaying();
                return { ok: true, sent: true, via: 'sdk.keepPlaying' };
              }
              throw ePinia;
            }
          }
        }
        sdk = findSdkFallback();
        if (sdk && typeof sdk.keepPlaying === 'function') {
          sdk.keepPlaying();
          return { ok: true, sent: true, via: 'sdk.keepPlaying' };
        }
        return { ok: true, sent: false, via: 'unavailable' };
      });
    }
  };

  function ensureClipboardReadHook() {
    var clip, proto, wrapper;
    if (clipboardReadHooked) {
      return true;
    }
    if (typeof navigator === 'undefined' || !navigator) {
      return false;
    }
    wrapper = function () {
      if (clipboardBuffer !== null) {
        return Promise.resolve(clipboardBuffer);
      }
      if (typeof origClipboardReadText === 'function') {
        return origClipboardReadText.call(this);
      }
      return Promise.reject(new Error('Clipboard read unavailable'));
    };
    try {
      clip = navigator.clipboard;
      if (clip && typeof clip === 'object') {
        if (typeof clip.readText === 'function') {
          origClipboardReadText = clip.readText;
        }
        try {
          Object.defineProperty(clip, 'readText', {
            configurable: true,
            writable: true,
            value: wrapper
          });
          clipboardReadHooked = true;
          return true;
        } catch (eInst) {
          proto = Object.getPrototypeOf(clip);
          if (proto) {
            Object.defineProperty(proto, 'readText', {
              configurable: true,
              writable: true,
              value: wrapper
            });
            clipboardReadHooked = true;
            return true;
          }
        }
      } else {
        Object.defineProperty(navigator, 'clipboard', {
          configurable: true,
          value: {
            readText: wrapper,
            writeText: function (v) {
              clipboardBuffer = v === undefined || v === null ? '' : String(v);
              return Promise.resolve();
            }
          }
        });
        clipboardReadHooked = true;
        return true;
      }
    } catch (eHook) {
      return false;
    }
    return false;
  }

  Object.defineProperty(api, 'relativeStats', {
    enumerable: true,
    get: function () {
      return {
        dom: relativeStats.dom,
        sdkFallback: relativeStats.sdkFallback
      };
    }
  });

  prewriteDefaultGameLang();
  window.m7cloud = api;
})();
