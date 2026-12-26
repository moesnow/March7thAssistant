(function () {
  'use strict';

  if (window.__m7aWebKitBridge) {
    return;
  }

  var GAME_ROLES_API_URL = 'https://api-takumi.mihoyo.com/binding/api/getUserGameRolesByCookie?game_biz=hkrpg_cn';

  function normalizeGameUid(value) {
    if (value === null || value === undefined || typeof value === 'boolean') return null;
    var text = String(value).trim();
    return /^[1-9]\d*$/.test(text) ? text : null;
  }

  function fetchGameUids(timeoutMs) {
    var ms = (typeof timeoutMs === 'number' && isFinite(timeoutMs) && timeoutMs > 0)
      ? Math.floor(timeoutMs)
      : 4000;
    return new Promise(function (resolve) {
      var settled = false;
      var controller = null;
      var timer = null;
      function finish(uids) {
        if (settled) return;
        settled = true;
        if (timer !== null) {
          try { clearTimeout(timer); } catch (_) {}
          timer = null;
        }
        resolve(uids);
      }
      if (typeof fetch !== 'function') {
        finish([]);
        return;
      }
      try {
        if (typeof AbortController === 'function') {
          controller = new AbortController();
        }
      } catch (_) {}
      timer = setTimeout(function () {
        try {
          if (controller) controller.abort();
        } catch (_) {}
        finish([]);
      }, ms);
      var opts = { credentials: 'include' };
      if (controller) opts.signal = controller.signal;
      fetch(GAME_ROLES_API_URL, opts)
        .then(function (resp) {
          return (resp && resp.ok) ? resp.json() : null;
        })
        .then(function (body) {
          if (!body || body.retcode !== 0 || !body.data || !Array.isArray(body.data.list)) {
            finish([]);
            return;
          }
          var seen = Object.create(null);
          var uids = [];
          for (var i = 0; i < body.data.list.length; i++) {
            var role = body.data.list[i];
            if (!role || typeof role !== 'object') continue;
            if (role.game_biz && role.game_biz !== 'hkrpg_cn') continue;
            var uid = normalizeGameUid(role.game_uid);
            if (uid && !seen[uid]) {
              seen[uid] = true;
              uids.push(uid);
            }
          }
          finish(uids);
        })
        .catch(function () {
          finish([]);
        });
    });
  }

  function applyAutoBattleConfig(enabled, extraUids) {
    try {
      var flag = enabled ? 1 : 0;
      var prevRaw = window.localStorage.getItem('cg_hkrpg_cn_cloudData') || '';
      var cloud;
      try {
        cloud = JSON.parse(prevRaw || '{}');
      } catch (_) {
        cloud = {};
      }
      if (!cloud || typeof cloud !== 'object' || Array.isArray(cloud)) cloud = {};
      if (!cloud.value || typeof cloud.value !== 'object' || Array.isArray(cloud.value)) cloud.value = {};
      var save;
      try {
        save = JSON.parse(cloud.value.RPGCloudSave || '{}') || {};
      } catch (_) {
        save = {};
      }
      if (!save || typeof save !== 'object' || Array.isArray(save)) save = {};
      if (!save.IntDicts || typeof save.IntDicts !== 'object' || Array.isArray(save.IntDicts)) save.IntDicts = {};
      save.IntDicts.OtherSettings_AutoBattleOpen = flag;
      save.IntDicts.OtherSettings_IsSaveBattleSpeed = flag;
      var seen = Object.create(null);
      var uids = [];
      var lastUid = normalizeGameUid(save.IntDicts.App_LastUserID);
      if (lastUid) {
        seen[lastUid] = true;
        uids.push(lastUid);
      }
      if (Array.isArray(extraUids)) {
        for (var i = 0; i < extraUids.length; i++) {
          var uid = normalizeGameUid(extraUids[i]);
          if (uid && !seen[uid]) {
            seen[uid] = true;
            uids.push(uid);
          }
        }
      }
      for (var j = 0; j < uids.length; j++) {
        save.IntDicts['User_' + uids[j] + '_SpeedUpOpen'] = flag;
      }
      cloud.value.RPGCloudSave = JSON.stringify(save);
      var nextRaw = JSON.stringify(cloud);
      var changed = (nextRaw !== prevRaw);
      if (changed) {
        window.localStorage.setItem('cg_hkrpg_cn_cloudData', nextRaw);
      }
      return { ok: true, hasUid: uids.length > 0, uidCount: uids.length, changed: changed };
    } catch (e) {
      return { ok: false, error: String(e), changed: false };
    }
  }

  var pageInstanceId = 'p_' + Date.now() + '_' + Math.random().toString(36).slice(2, 10);

  // 0. Virtual clipboard shim so cloudGetClipboardData (navigator.clipboard.readText) works
  //    in WebKit without Safari user-gesture popups and without touching macOS system clipboard.
  var virtualClipboard = null;
  function readVirtualClipboard() {
    if (virtualClipboard && Date.now() <= virtualClipboard.expiresAt) {
      return virtualClipboard.text;
    }
    virtualClipboard = null;
    return null;
  }
  try {
    var clipProto = (typeof window.Clipboard !== 'undefined' && window.Clipboard && window.Clipboard.prototype)
      ? window.Clipboard.prototype
      : null;
    if (clipProto && typeof clipProto.readText === 'function') {
      var origProtoReadText = clipProto.readText;
      Object.defineProperty(clipProto, 'readText', {
        configurable: true,
        writable: true,
        value: function () {
          var v = readVirtualClipboard();
          if (v !== null) return Promise.resolve(v);
          return origProtoReadText.apply(this, arguments);
        }
      });
    } else if (navigator.clipboard && typeof navigator.clipboard.readText === 'function') {
      var origInstReadText = navigator.clipboard.readText;
      Object.defineProperty(navigator.clipboard, 'readText', {
        configurable: true,
        writable: true,
        value: function () {
          var v = readVirtualClipboard();
          if (v !== null) return Promise.resolve(v);
          return origInstReadText.apply(this, arguments);
        }
      });
    } else if (typeof navigator !== 'undefined' && !navigator.clipboard) {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: {
          readText: function () {
            var v = readVirtualClipboard();
            if (v !== null) return Promise.resolve(v);
            return Promise.reject(new Error('Clipboard API unavailable'));
          },
          writeText: function (text) {
            virtualClipboard = { text: String(text == null ? '' : text), expiresAt: Date.now() + 30000 };
            return Promise.resolve();
          }
        }
      });
    }
  } catch (e) {
    console.warn('[m7a-webkit] clipboard shim error:', e);
  }

  // 1. Track AudioContexts and enforce background mute across dynamic media nodes
  var bgMuteActive = false;
  var trackedAudioContexts = [];
  var savedBgMuteStates = null;
  var bgSuspendedAudioContexts = [];

  ['AudioContext', 'webkitAudioContext'].forEach(function (ctorName) {
    var Orig = window[ctorName];
    if (typeof Orig !== 'function' || Orig.__m7aWrapped) return;
    try {
      var Wrapped = function () {
        var ctx = new (Function.prototype.bind.apply(
          Orig,
          [null].concat(Array.prototype.slice.call(arguments))
        ))();
        trackedAudioContexts.push(ctx);
        if (bgMuteActive && typeof ctx.suspend === 'function') {
          try {
            ctx.suspend();
            if (bgSuspendedAudioContexts.indexOf(ctx) === -1) {
              bgSuspendedAudioContexts.push(ctx);
            }
          } catch (_) {}
        }
        return ctx;
      };
      Wrapped.prototype = Orig.prototype;
      Wrapped.__m7aWrapped = true;
      Object.setPrototypeOf(Wrapped, Orig);
      window[ctorName] = Wrapped;
    } catch (_) {}
  });

  // 2. macOS visibility anti-throttling shim (keeps page visible & focused in stealth mode)
  var nativeVisibilityDesc = Object.getOwnPropertyDescriptor(Document.prototype, 'visibilityState');
  var nativeHiddenDesc = Object.getOwnPropertyDescriptor(Document.prototype, 'hidden');
  var spoofVisibility = true;
  try {
    Object.defineProperty(Document.prototype, 'visibilityState', {
      configurable: true,
      enumerable: true,
      get: function () {
        if (spoofVisibility) return 'visible';
        return nativeVisibilityDesc && nativeVisibilityDesc.get
          ? nativeVisibilityDesc.get.call(this)
          : 'visible';
      }
    });
    Object.defineProperty(Document.prototype, 'hidden', {
      configurable: true,
      enumerable: true,
      get: function () {
        if (spoofVisibility) return false;
        return nativeHiddenDesc && nativeHiddenDesc.get
          ? nativeHiddenDesc.get.call(this)
          : false;
      }
    });
    Document.prototype.hasFocus = function () {
      return true;
    };
    window.addEventListener('visibilitychange', function (e) {
      if (spoofVisibility) {
        e.stopImmediatePropagation();
      }
    }, true);
    document.addEventListener('visibilitychange', function (e) {
      if (spoofVisibility) {
        e.stopImmediatePropagation();
      }
    }, true);
  } catch (e) {
    console.warn('[m7a-webkit] visibility shim error:', e);
  }

  // 3. Early Pointer Lock Shim at document_start so VueUse usePointerLock() sees support at boot
  try {
    var ptrSym = Symbol.for('March7thAssistant.pointerLockState');
    var ptrState = window[ptrSym] || (window[ptrSym] = { element: null });
    if (!('pointerLockElement' in document)) {
      Object.defineProperty(Document.prototype, 'pointerLockElement', {
        configurable: true,
        enumerable: true,
        get: function () {
          return (ptrState.element && ptrState.element.isConnected) ? ptrState.element : null;
        }
      });
    } else {
      Object.defineProperty(document, 'pointerLockElement', {
        configurable: true,
        enumerable: true,
        get: function () {
          return (ptrState.element && ptrState.element.isConnected) ? ptrState.element : null;
        }
      });
    }
    Object.defineProperty(Element.prototype, 'requestPointerLock', {
      configurable: true,
      writable: true,
      value: function () {
        ptrState.element = this;
        document.dispatchEvent(new Event('pointerlockchange'));
        return Promise.resolve();
      }
    });
    Object.defineProperty(Document.prototype, 'exitPointerLock', {
      configurable: true,
      writable: true,
      value: function () {
        if (ptrState.element) {
          ptrState.element = null;
          document.dispatchEvent(new Event('pointerlockchange'));
        }
      }
    });
  } catch (e) {
    console.warn('[m7a-webkit] early pointerLock shim error:', e);
  }

  // 4. Pre-write cloud game stream defaults on sr.mihoyo.com before Vue boots
  try {
    if (location.hostname && location.hostname.indexOf('mihoyo.com') !== -1) {
      var lsKey = 'clgm_web_app_settings_hkrpg_cn';
      var raw = localStorage.getItem(lsKey);
      var obj = {};
      if (raw) {
        try { obj = JSON.parse(raw) || {}; } catch (_) { obj = {}; }
      }
      if (!obj || typeof obj !== 'object' || Array.isArray(obj)) {
        obj = {};
      }
      obj.compatibleModeSwitch = true;
      obj.fpsSetting = 30;
      obj.showGameMenuSettingGuide = false;
      obj.gameLang = 'zh-CN';
      localStorage.setItem(lsKey, JSON.stringify(obj));
    }
  } catch (_) {}

  // 5. Video playsinline + rVFC frame counter + dynamic background mute hook
  var rvfcState = {
    supported: false,
    attached: false,
    presentedFrames: 0,
    mediaTime: 0,
    width: 0,
    height: 0,
    lastCallbackMs: 0,
    videoRef: null
  };

  function attachRVFC(video) {
    if (!video || typeof video.requestVideoFrameCallback !== 'function') return;
    rvfcState.supported = true;
    if (rvfcState.videoRef === video && rvfcState.attached) return;
    rvfcState.videoRef = video;
    rvfcState.attached = true;
    function onFrame(now, meta) {
      rvfcState.presentedFrames = (meta && typeof meta.presentedFrames === 'number')
        ? meta.presentedFrames
        : (rvfcState.presentedFrames + 1);
      rvfcState.mediaTime = (meta && typeof meta.mediaTime === 'number') ? meta.mediaTime : 0;
      rvfcState.width = (meta && meta.width) || video.videoWidth || 0;
      rvfcState.height = (meta && meta.height) || video.videoHeight || 0;
      rvfcState.lastCallbackMs = Date.now();
      if (rvfcState.videoRef === video && video.isConnected) {
        try { video.requestVideoFrameCallback(onFrame); } catch (_) { rvfcState.attached = false; }
      } else {
        rvfcState.attached = false;
      }
    }
    try { video.requestVideoFrameCallback(onFrame); } catch (_) { rvfcState.attached = false; }
  }

  function applyMuteToElementIfNeeded(el) {
    if (!bgMuteActive || !el) return;
    if (!Array.isArray(savedBgMuteStates)) {
      savedBgMuteStates = [];
    }
    var recorded = false;
    for (var i = 0; i < savedBgMuteStates.length; i++) {
      if (savedBgMuteStates[i].el === el) {
        recorded = true;
        break;
      }
    }
    if (!recorded) {
      savedBgMuteStates.push({ el: el, prevMuted: !!el.muted });
    }
    try { el.muted = true; } catch (_) {}
  }

  function hookMedia(el) {
    if (!el || el.nodeType !== 1) return;
    var tag = el.tagName ? el.tagName.toUpperCase() : '';
    if (tag === 'VIDEO') {
      try {
        el.playsInline = true;
        el.setAttribute('playsinline', '');
        el.setAttribute('webkit-playsinline', '');
        el.disablePictureInPicture = true;
        el.setAttribute('disablepictureinpicture', '');
      } catch (_) {}
      attachRVFC(el);
      applyMuteToElementIfNeeded(el);
    } else if (tag === 'AUDIO') {
      applyMuteToElementIfNeeded(el);
    }
  }

  try {
    var origCreateElement = Document.prototype.createElement;
    Document.prototype.createElement = function (tagName, options) {
      var el = origCreateElement.call(this, tagName, options);
      if (typeof tagName === 'string') {
        var lower = tagName.toLowerCase();
        if (lower === 'video' || lower === 'audio') hookMedia(el);
      }
      return el;
    };
  } catch (_) {}

  try {
    var origCreateElementNS = Document.prototype.createElementNS;
    Document.prototype.createElementNS = function (ns, tagName, options) {
      var el = origCreateElementNS.call(this, ns, tagName, options);
      if (typeof tagName === 'string') {
        var lower = tagName.toLowerCase();
        if (lower === 'video' || lower === 'audio') hookMedia(el);
      }
      return el;
    };
  } catch (_) {}

  try {
    var origPlay = HTMLMediaElement.prototype.play;
    HTMLMediaElement.prototype.play = function () {
      hookMedia(this);
      return origPlay.apply(this, arguments);
    };
  } catch (_) {}

  try {
    if (typeof HTMLVideoElement !== 'undefined') {
      if (HTMLVideoElement.prototype.webkitEnterFullscreen) {
        HTMLVideoElement.prototype.webkitEnterFullscreen = function () {};
      }
      if (HTMLVideoElement.prototype.webkitEnterFullScreen) {
        HTMLVideoElement.prototype.webkitEnterFullScreen = function () {};
      }
    }
  } catch (_) {}

  try {
    var observer = new MutationObserver(function (mutations) {
      for (var i = 0; i < mutations.length; i++) {
        var added = mutations[i].addedNodes;
        for (var j = 0; j < added.length; j++) {
          var node = added[j];
          if (node && node.nodeType === 1) {
            hookMedia(node);
            if (node.querySelectorAll) {
              var mediaNodes = node.querySelectorAll('video, audio');
              for (var k = 0; k < mediaNodes.length; k++) {
                hookMedia(mediaNodes[k]);
              }
            }
          }
        }
      }
    });
    observer.observe(document.documentElement || document, { childList: true, subtree: true });
  } catch (_) {}

  document.addEventListener('DOMContentLoaded', function () {
    var mediaNodes = document.querySelectorAll('video, audio');
    for (var i = 0; i < mediaNodes.length; i++) {
      hookMedia(mediaNodes[i]);
    }
  });

  // 6. Keyboard mapping and input / capture state
  var KEY_TABLE = {
    'esc': { key: 'Escape', code: 'Escape', vk: 27 },
    'escape': { key: 'Escape', code: 'Escape', vk: 27 },
    'enter': { key: 'Enter', code: 'Enter', vk: 13 },
    'space': { key: ' ', code: 'Space', vk: 32 },
    'tab': { key: 'Tab', code: 'Tab', vk: 9 },
    'backspace': { key: 'Backspace', code: 'Backspace', vk: 8 },
    'delete': { key: 'Delete', code: 'Delete', vk: 46 },
    'shift': { key: 'Shift', code: 'ShiftLeft', vk: 16, location: 1 },
    'shiftleft': { key: 'Shift', code: 'ShiftLeft', vk: 16, location: 1 },
    'shiftright': { key: 'Shift', code: 'ShiftRight', vk: 16, location: 2 },
    'ctrl': { key: 'Control', code: 'ControlLeft', vk: 17, location: 1 },
    'ctrlleft': { key: 'Control', code: 'ControlLeft', vk: 17, location: 1 },
    'ctrlright': { key: 'Control', code: 'ControlRight', vk: 17, location: 2 },
    'alt': { key: 'Alt', code: 'AltLeft', vk: 18, location: 1 },
    'altleft': { key: 'Alt', code: 'AltLeft', vk: 18, location: 1 },
    'altright': { key: 'Alt', code: 'AltRight', vk: 18, location: 2 },
    'windows': { key: 'Meta', code: 'MetaLeft', vk: 91, location: 1 },
    'windowsleft': { key: 'Meta', code: 'MetaLeft', vk: 91, location: 1 },
    'windowsright': { key: 'Meta', code: 'MetaRight', vk: 92, location: 2 },
    'arrowup': { key: 'ArrowUp', code: 'ArrowUp', vk: 38 },
    'arrowdown': { key: 'ArrowDown', code: 'ArrowDown', vk: 40 },
    'arrowleft': { key: 'ArrowLeft', code: 'ArrowLeft', vk: 37 },
    'arrowright': { key: 'ArrowRight', code: 'ArrowRight', vk: 39 },
    '-': { key: '-', code: 'Minus', vk: 189 },
    '=': { key: '=', code: 'Equal', vk: 187 },
    '[': { key: '[', code: 'BracketLeft', vk: 219 },
    ']': { key: ']', code: 'BracketRight', vk: 221 },
    '\\': { key: '\\', code: 'Backslash', vk: 220 },
    ';': { key: ';', code: 'Semicolon', vk: 186 },
    "'": { key: "'", code: 'Quote', vk: 222 },
    ',': { key: ',', code: 'Comma', vk: 188 },
    '.': { key: '.', code: 'Period', vk: 190 },
    '/': { key: '/', code: 'Slash', vk: 191 },
    '`': { key: '`', code: 'Backquote', vk: 192 }
  };
  for (var c = 65; c <= 90; c++) {
    var ch = String.fromCharCode(c);
    KEY_TABLE[ch.toLowerCase()] = { key: ch.toLowerCase(), code: 'Key' + ch, vk: c };
  }
  for (var d = 0; d <= 9; d++) {
    KEY_TABLE[String(d)] = { key: String(d), code: 'Digit' + d, vk: 48 + d };
  }
  for (var f = 1; f <= 12; f++) {
    KEY_TABLE['f' + f] = { key: 'F' + f, code: 'F' + f, vk: 111 + f };
  }

  var reusableCanvas = null;
  var reusableCtx = null;
  var webglCanvas = null;
  var webglGl = null;
  var webglRes = null;
  var activeKeys = {};
  var activeKeyTimers = {};
  var mouseHeldButton = null;
  var mouseSafetyTimer = null;
  var lastLogicalX = 960;
  var lastLogicalY = 540;
  var cachedSdkHit = null;

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function isElementVisible(el) {
    if (!el || !el.getClientRects || !el.getClientRects().length) return false;
    var cs = getComputedStyle(el);
    return !!(cs && cs.visibility !== 'hidden' && cs.display !== 'none' && cs.opacity !== '0');
  }

  function hasVisibleSelector(selector) {
    var nodes = document.querySelectorAll(selector);
    for (var i = 0; i < nodes.length; i++) {
      if (isElementVisible(nodes[i])) return true;
    }
    return false;
  }

  function normText(el) {
    return ((el && (el.innerText || el.textContent)) ? (el.innerText || el.textContent) : '')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function getPiniaMap() {
    try {
      var appEl = document.querySelector('#app');
      var vueApp = appEl && appEl.__vue_app__;
      var pinia = vueApp && vueApp.config && vueApp.config.globalProperties && vueApp.config.globalProperties.$pinia;
      return (pinia && pinia._s) ? pinia._s : null;
    } catch (_) {
      return null;
    }
  }

  function getStore(name) {
    var map = getPiniaMap();
    if (!map || typeof map.get !== 'function') return null;
    try { return map.get(name) || null; } catch (_) { return null; }
  }

  function findSdkInstance() {
    if (cachedSdkHit && cachedSdkHit.sdk &&
        typeof cachedSdkHit.sdk.mouseMove === 'function' &&
        typeof cachedSdkHit.sdk.keyboardKeyDown === 'function') {
      return cachedSdkHit;
    }
    try {
      var winKeys = Object.keys(window);
      for (var wi = 0; wi < winKeys.length; wi++) {
        var wk = winKeys[wi];
        if (wk.indexOf('webpackChunk') !== 0) continue;
        var chunks = window[wk];
        if (!Array.isArray(chunks)) continue;
        var req = null;
        chunks.push([['__m7a_r_' + Date.now()], {}, function (r) { req = r; }]);
        if (!req || !req.m) continue;
        var modIds = Object.keys(req.m);
        for (var mi = 0; mi < modIds.length; mi++) {
          var mid = modIds[mi];
          var fn = req.m[mid];
          if (typeof fn !== 'function') continue;
          var src = '';
          try { src = Function.prototype.toString.call(fn); } catch (_) { continue; }
          if (src.indexOf('SHOW_USER_AGREEMENT_MSG') !== -1 ||
              (src.indexOf('keyboardKeyDown') !== -1 && src.indexOf('mouseMove') !== -1)) {
            try {
              var exp = req(mid);
              if (exp && exp.$ &&
                  typeof exp.$.keyboardKeyDown === 'function' &&
                  typeof exp.$.mouseMove === 'function') {
                cachedSdkHit = { sdk: exp.$, source: wk + ':mod_' + mid + '.$' };
                return cachedSdkHit;
              }
              if (exp && typeof exp.keyboardKeyDown === 'function' && typeof exp.mouseMove === 'function') {
                cachedSdkHit = { sdk: exp, source: wk + ':mod_' + mid };
                return cachedSdkHit;
              }
            } catch (_) {}
          }
        }
      }
    } catch (_) {}
    return { sdk: null, source: null };
  }

  function findVideoSource() {
    var el = document.querySelector('.game-player__video');
    if (el) return el;
    var vids = document.querySelectorAll('video');
    var best = null;
    var bestArea = 0;
    for (var i = 0; i < vids.length; i++) {
      var v = vids[i];
      var area = (v.videoWidth || v.clientWidth || 0) * (v.videoHeight || v.clientHeight || 0);
      if (area > bestArea) {
        best = v;
        bestArea = area;
      }
    }
    return best;
  }

  function getSourceDims(src) {
    if (!src) return { kind: 'none', width: 0, height: 0 };
    var tag = src.tagName ? src.tagName.toUpperCase() : '';
    if (tag === 'VIDEO') {
      return { kind: 'video', width: src.videoWidth || 0, height: src.videoHeight || 0 };
    }
    if (tag === 'CANVAS') {
      return { kind: 'canvas', width: src.width || 0, height: src.height || 0 };
    }
    return { kind: tag.toLowerCase(), width: src.clientWidth || 0, height: src.clientHeight || 0 };
  }

  function getEventLayer() {
    return document.querySelector('.game-player__event-layer')
      || document.querySelector('.game-player')
      || findVideoSource()
      || document.body;
  }

  function logicalToClient(layer, lx, ly) {
    var rect = null;
    var grStore = getStore('gameRect');
    if (grStore && grStore.gameRect && grStore.gameRect.width > 0 && grStore.gameRect.height > 0) {
      rect = {
        left: grStore.gameRect.left || grStore.gameRect.x || 0,
        top: grStore.gameRect.top || grStore.gameRect.y || 0,
        width: grStore.gameRect.width,
        height: grStore.gameRect.height
      };
    } else {
      var vid = findVideoSource();
      var r = (vid || layer).getBoundingClientRect();
      rect = { left: r.left, top: r.top, width: r.width, height: r.height };
    }
    var x = rect.left + (Math.max(0, Math.min(1920, lx)) / 1920) * rect.width;
    var y = rect.top + (Math.max(0, Math.min(1080, ly)) / 1080) * rect.height;
    return {
      clientX: x,
      clientY: y,
      rect: {
        x: Math.round(rect.left),
        y: Math.round(rect.top),
        w: Math.round(rect.width),
        h: Math.round(rect.height)
      }
    };
  }

  function getReusable2DCanvas(w, h) {
    if (!reusableCanvas) {
      reusableCanvas = document.createElement('canvas');
    }
    if (reusableCanvas.width !== w || reusableCanvas.height !== h) {
      reusableCanvas.width = w;
      reusableCanvas.height = h;
    }
    if (!reusableCtx) {
      reusableCtx = reusableCanvas.getContext('2d', { willReadFrequently: true });
    }
    return { canvas: reusableCanvas, ctx: reusableCtx };
  }

  function captureViaWebGL(src, sx, sy, sw, sh, dw, dh, format, quality) {
    var fullW = src.videoWidth || src.width || dw;
    var fullH = src.videoHeight || src.height || dh;
    if (!webglCanvas) {
      webglCanvas = document.createElement('canvas');
    }
    if (webglCanvas.width !== fullW || webglCanvas.height !== fullH) {
      webglCanvas.width = fullW;
      webglCanvas.height = fullH;
    }
    if (!webglGl) {
      webglGl = webglCanvas.getContext('webgl', { preserveDrawingBuffer: true, premultipliedAlpha: false })
        || webglCanvas.getContext('webgl2', { preserveDrawingBuffer: true, premultipliedAlpha: false });
    }
    var gl = webglGl;
    if (!gl) throw new Error('WebGL context unavailable');

    if (!webglRes) {
      var vsSrc = 'attribute vec2 aPos; varying vec2 vUv; void main(){ vUv = vec2(aPos.x*0.5+0.5, 0.5-aPos.y*0.5); gl_Position = vec4(aPos, 0.0, 1.0); }';
      var fsSrc = 'precision mediump float; uniform sampler2D uTex; varying vec2 vUv; void main(){ gl_FragColor = texture2D(uTex, vUv); }';
      function compile(type, code) {
        var shObj = gl.createShader(type);
        gl.shaderSource(shObj, code);
        gl.compileShader(shObj);
        return shObj;
      }
      var prog = gl.createProgram();
      gl.attachShader(prog, compile(gl.VERTEX_SHADER, vsSrc));
      gl.attachShader(prog, compile(gl.FRAGMENT_SHADER, fsSrc));
      gl.linkProgram(prog);
      var buf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
      var tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      webglRes = { prog: prog, buf: buf, tex: tex, aPos: gl.getAttribLocation(prog, 'aPos') };
    }

    gl.viewport(0, 0, fullW, fullH);
    gl.useProgram(webglRes.prog);
    gl.bindBuffer(gl.ARRAY_BUFFER, webglRes.buf);
    gl.enableVertexAttribArray(webglRes.aPos);
    gl.vertexAttribPointer(webglRes.aPos, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, webglRes.tex);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, src);
    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    gl.finish();

    var pair = getReusable2DCanvas(dw, dh);
    pair.ctx.drawImage(webglCanvas, sx, sy, sw, sh, 0, 0, dw, dh);
    var mime = (format === 'png') ? 'image/png' : 'image/jpeg';
    return (format === 'png') ? pair.canvas.toDataURL(mime) : pair.canvas.toDataURL(mime, quality);
  }

  function currentModifierFlags() {
    return {
      shiftKey: !!(activeKeys.shift || activeKeys.shiftleft || activeKeys.shiftright),
      ctrlKey: !!(activeKeys.ctrl || activeKeys.ctrlleft || activeKeys.ctrlright),
      altKey: !!(activeKeys.alt || activeKeys.altleft || activeKeys.altright),
      metaKey: !!(activeKeys.windows || activeKeys.windowsleft || activeKeys.windowsright)
    };
  }

  var SHIFTED_KEY_VALUE = {
    '1': '!', '2': '@', '3': '#', '4': '$', '5': '%',
    '6': '^', '7': '&', '8': '*', '9': '(', '0': ')',
    '-': '_', '=': '+', '[': '{', ']': '}', '\\': '|',
    ';': ':', "'": '"', ',': '<', '.': '>', '/': '?', '`': '~'
  };

  function buildHardenedKeyboardEvent(type, keyInfo, extraMods) {
    var mods = currentModifierFlags();
    if (extraMods) {
      if (extraMods.shiftKey) mods.shiftKey = true;
      if (extraMods.ctrlKey) mods.ctrlKey = true;
      if (extraMods.altKey) mods.altKey = true;
      if (extraMods.metaKey) mods.metaKey = true;
    }
    var resolvedKey = keyInfo.key;
    if (mods.shiftKey && typeof resolvedKey === 'string' && resolvedKey.length === 1) {
      if (resolvedKey >= 'a' && resolvedKey <= 'z') {
        resolvedKey = resolvedKey.toUpperCase();
      } else if (SHIFTED_KEY_VALUE[resolvedKey]) {
        resolvedKey = SHIFTED_KEY_VALUE[resolvedKey];
      }
    }
    var ev = new KeyboardEvent(type, {
      key: resolvedKey,
      code: keyInfo.code,
      keyCode: keyInfo.vk,
      which: keyInfo.vk,
      location: keyInfo.location || 0,
      shiftKey: mods.shiftKey,
      ctrlKey: mods.ctrlKey,
      altKey: mods.altKey,
      metaKey: mods.metaKey,
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window
    });
    function forceProp(name, value) {
      try {
        Object.defineProperty(ev, name, {
          configurable: true,
          enumerable: true,
          get: function () { return value; }
        });
      } catch (_) {}
    }
    forceProp('keyCode', keyInfo.vk);
    forceProp('which', keyInfo.vk);
    forceProp('charCode', 0);
    forceProp('key', resolvedKey);
    forceProp('code', keyInfo.code);
    forceProp('location', keyInfo.location || 0);
    var origGetMod = typeof ev.getModifierState === 'function' ? ev.getModifierState.bind(ev) : null;
    try {
      Object.defineProperty(ev, 'getModifierState', {
        configurable: true,
        value: function (mod) {
          if (mod === 'CapsLock' || mod === 'NumLock') return false;
          if (mod === 'Shift') return mods.shiftKey;
          if (mod === 'Control') return mods.ctrlKey;
          if (mod === 'Alt') return mods.altKey;
          if (mod === 'Meta') return mods.metaKey;
          if (origGetMod) {
            try { return !!origGetMod(mod); } catch (_) { return false; }
          }
          return false;
        }
      });
    } catch (_) {}
    return ev;
  }

  function buildMouseEvent(type, init) {
    var ev = new MouseEvent(type, init);
    if (typeof init.movementX === 'number' && ev.movementX !== init.movementX) {
      try {
        Object.defineProperty(ev, 'movementX', {
          configurable: true,
          get: function () { return init.movementX; }
        });
      } catch (_) {}
    }
    if (typeof init.movementY === 'number' && ev.movementY !== init.movementY) {
      try {
        Object.defineProperty(ev, 'movementY', {
          configurable: true,
          get: function () { return init.movementY; }
        });
      } catch (_) {}
    }
    return ev;
  }

  function dispatchMouseSingle(layer, type, clientX, clientY, buttons, button, alsoPointer) {
    var mods = currentModifierFlags();
    var init = {
      bubbles: true,
      cancelable: true,
      composed: true,
      view: window,
      clientX: clientX,
      clientY: clientY,
      screenX: clientX,
      screenY: clientY,
      buttons: buttons,
      button: button,
      shiftKey: mods.shiftKey,
      ctrlKey: mods.ctrlKey,
      altKey: mods.altKey,
      metaKey: mods.metaKey
    };
    if (alsoPointer && typeof PointerEvent === 'function') {
      var pType = type.replace('mouse', 'pointer');
      try {
        layer.dispatchEvent(new PointerEvent(pType, Object.assign({}, init, {
          pointerId: 1,
          pointerType: 'mouse',
          isPrimary: true,
          width: 1,
          height: 1,
          pressure: buttons ? 0.5 : 0
        })));
      } catch (_) {}
    }
    layer.dispatchEvent(buildMouseEvent(type, init));
  }

  function ensureInsidePlayer() {
    var layer = getEventLayer();
    if (!layer) return { ok: false, reason: 'no_layer' };
    var pt = logicalToClient(layer, lastLogicalX, lastLogicalY);
    var gm = getStore('gameMouse');
    var beforeOutside = gm ? gm.isOutside : null;
    try {
      layer.dispatchEvent(new MouseEvent('mouseenter', {
        bubbles: false, view: window, clientX: pt.clientX, clientY: pt.clientY
      }));
      layer.dispatchEvent(new MouseEvent('mouseover', {
        bubbles: true, view: window, clientX: pt.clientX, clientY: pt.clientY
      }));
      layer.dispatchEvent(new MouseEvent('mousemove', {
        bubbles: true, cancelable: true, view: window, clientX: pt.clientX, clientY: pt.clientY
      }));
    } catch (_) {}
    return {
      ok: true,
      beforeOutside: beforeOutside,
      afterOutside: gm ? gm.isOutside : null
    };
  }

  function readWalletMinutes() {
    var paidSel = '#app > div.home-wrapper > div.welcome > div.welcome-wrapper > div > div.wel-card__content > div.wel-card__content--wallet > div.wallet-item.coin > div.left > span:nth-child(1) > span.left__value > span:nth-child(1)';
    var freeSel = '#app > div.home-wrapper > div.welcome > div.welcome-wrapper > div > div.wel-card__content > div.wel-card__content--wallet > div.wallet-item.ft > div.left > span > span:nth-child(2)';
    var paidEl = document.querySelector(paidSel);
    var freeEl = document.querySelector(freeSel);
    var paidText = paidEl ? (paidEl.textContent || '').trim() : '';
    var freeText = freeEl ? (freeEl.textContent || '').trim() : '';
    var paid = /^\d+$/.test(paidText) ? parseInt(paidText, 10) : null;
    var free = /^\d+$/.test(freeText) ? parseInt(freeText, 10) : null;
    return { paid: paid, free: free };
  }

  function readQueueWaitText() {
    var timeHide = document.querySelector('.time-hide__text');
    if (timeHide && timeHide.textContent) {
      var txt = timeHide.textContent.trim();
      if (txt) return txt;
    }
    var singleRow = document.querySelector('.single-row');
    if (singleRow) {
      var valEl = singleRow.querySelector('.single-row__val');
      if (valEl && valEl.textContent) {
        var val = valEl.textContent.replace(/\s+/g, '').trim();
        if (val) return '预计等待时间: ' + val;
      }
    }
    var queueEl = document.querySelector("[class*='waiting-in-queue']");
    if (queueEl && isElementVisible(queueEl)) {
      return normText(queueEl).slice(0, 120);
    }
    return '';
  }

  function hasExactVisibleText(text) {
    var nodes = document.querySelectorAll('div, span, p, button, h1, h2, h3, h4');
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      if (!isElementVisible(el)) continue;
      if (el.children && el.children.length > 0) continue;
      if (normText(el) === text) return true;
    }
    return false;
  }

  var api = {
    setVisibilitySpoof: function (enabled) {
      spoofVisibility = !!enabled;
      return { ok: true, spoofVisibility: spoofVisibility };
    },

    probe: function () {
      var src = findVideoSource();
      if (src) hookMedia(src);
      var dims = getSourceDims(src);
      var gm = getStore('gameMouse');
      var clientStore = getStore('client') || getStore('gameClient') || getStore('game');
      var sdkHit = findSdkInstance();
      return {
        ts: Date.now(),
        href: location.href,
        readyState: document.readyState,
        nativeVisibilityState: nativeVisibilityDesc && nativeVisibilityDesc.get
          ? nativeVisibilityDesc.get.call(document)
          : null,
        spoofedVisibilityState: document.visibilityState,
        innerWidth: window.innerWidth,
        innerHeight: window.innerHeight,
        dpr: window.devicePixelRatio,
        video: src ? {
          found: true,
          className: src.className || '',
          kind: dims.kind,
          videoWidth: dims.width,
          videoHeight: dims.height,
          clientWidth: src.clientWidth || 0,
          clientHeight: src.clientHeight || 0,
          readyState: typeof src.readyState === 'number' ? src.readyState : -1,
          paused: typeof src.paused === 'boolean' ? src.paused : null,
          muted: typeof src.muted === 'boolean' ? src.muted : null,
          currentTime: typeof src.currentTime === 'number' ? Number(src.currentTime.toFixed(2)) : 0,
          rvfcSupported: rvfcState.supported,
          rvfcFrames: rvfcState.presentedFrames,
          rvfcMediaTime: Number((rvfcState.mediaTime || 0).toFixed(3))
        } : { found: false },
        pinia: {
          gameMouse: gm ? {
            isOutside: gm.isOutside,
            isCursorLocked: gm.isCursorLocked,
            isCursorStatusSynced: gm.isCursorStatusSynced
          } : null,
          clientConnect: clientStore
            ? (typeof clientStore.isConnect !== 'undefined'
              ? clientStore.isConnect
              : (typeof clientStore.connected !== 'undefined' ? clientStore.connected : null))
            : null
        },
        sdkFound: !!sdkHit.sdk
      };
    },

    entryState: function () {
      var state = null;
      if (hasVisibleSelector('.game-loading')) state = 'game_loading';
      else if (hasVisibleSelector('.game-player')) state = 'game_running';
      else if (hasVisibleSelector("[aria-labelledby*='请选择排队队列'], .clg-coin-prior-choose-dialog")) state = 'select_queue';
      else if (hasVisibleSelector("[class*='waiting-in-queue']")) state = 'in_queue';
      else if (hasVisibleSelector('#mihoyo-login-platform-iframe')) state = 'login';
      else {
        var signedIn = hasVisibleSelector('div.user-aid.wel-card__aid');
        var enterAvailable = hasVisibleSelector('div.wel-card__content--start');
        if (signedIn && enterAvailable) state = 'signed_in_lobby';
        else if (signedIn || enterAvailable) state = 'lobby';
      }

      var bgImg = document.querySelector('#app > div.home-wrapper > picture > img');
      var backgroundLoaded = !!(bgImg && bgImg.complete && bgImg.naturalWidth > 0);
      var wallet = readWalletMinutes();

      var disconnectedDialog = false;
      if (hasVisibleSelector('.game-player') && hasExactVisibleText('连接中断') && hasExactVisibleText('退出游戏')) {
        disconnectedDialog = true;
      }

      var timeInsufficientDialog = false;
      var warmDialogs = document.querySelectorAll("[aria-labelledby='温馨提示']");
      for (var w = 0; w < warmDialogs.length; w++) {
        if (!isElementVisible(warmDialogs[w])) continue;
        var wt = normText(warmDialogs[w]);
        if (wt.indexOf('是否使用星云币时长进入游戏') === -1 &&
            wt.indexOf('使用星云币时长进入游戏') === -1 &&
            (wt.indexOf('星云币时长不足') !== -1 || wt.indexOf('无法消耗免费时长') !== -1)) {
          timeInsufficientDialog = true;
          break;
        }
      }

      var renderFailedDialog = false;
      var dlgNodes = document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="modal"], .van-dialog');
      for (var di = 0; di < dlgNodes.length; di++) {
        if (!isElementVisible(dlgNodes[di])) continue;
        var dt = normText(dlgNodes[di]);
        if (dt.indexOf('加载失败') !== -1 &&
            (dt.indexOf('切换其他浏览器') !== -1 || dt.indexOf('开启兼容模式') !== -1)) {
          renderFailedDialog = true;
          break;
        }
      }

      var src = findVideoSource();
      var dims = getSourceDims(src);
      var videoReady = !!(
        src &&
        dims.width > 0 &&
        dims.height > 0 &&
        (dims.kind === 'canvas' || (typeof src.readyState === 'number' && src.readyState >= 2))
      );

      var loggedInMarker = hasVisibleSelector("div.user-aid.wel-card__aid, .game-player, [class*='waiting-in-queue']");
      var loginIframeMarker = hasVisibleSelector('#mihoyo-login-platform-iframe');

      return {
        ok: true,
        pageInstanceId: pageInstanceId,
        state: state,
        href: location.href,
        backgroundLoaded: backgroundLoaded,
        loggedInMarker: loggedInMarker,
        loginIframeMarker: loginIframeMarker,
        paidMinutes: wallet.paid,
        freeMinutes: wallet.free,
        queueText: readQueueWaitText(),
        videoReady: videoReady,
        videoWidth: dims.width,
        videoHeight: dims.height,
        disconnectedDialog: disconnectedDialog,
        timeInsufficientDialog: timeInsufficientDialog,
        renderFailedDialog: renderFailedDialog
      };
    },

    lobbyAction: function (action, opts) {
      opts = opts || {};
      if (action === 'close_guide') {
        var guideBtn = document.querySelector('div.guide-close-btn__x');
        if (guideBtn && isElementVisible(guideBtn)) {
          guideBtn.click();
          return { ok: true, clicked: 'guide-close-btn__x' };
        }
        return { ok: false, reason: 'guide_not_visible' };
      }

      if (action === 'click_start') {
        var guide = document.querySelector('div.guide-close-btn__x');
        if (guide && isElementVisible(guide)) {
          try { guide.click(); } catch (_) {}
        }
        var currentState = api.entryState().state;
        if (currentState === 'game_running' || currentState === 'game_loading') {
          return { ok: true, state: currentState };
        }
        var signedInOnly = !!opts.signedInLobbyOnly;
        var signedIn = document.querySelector('div.user-aid.wel-card__aid');
        var startBtn = document.querySelector('div.wel-card__content--start');
        if (signedInOnly && currentState !== 'signed_in_lobby') {
          return { ok: false, reason: 'left_signed_in_lobby', state: currentState };
        }
        if (!startBtn || !isElementVisible(startBtn)) {
          return { ok: false, reason: 'start_button_not_visible', signedIn: !!(signedIn && isElementVisible(signedIn)) };
        }
        if (!signedIn || !isElementVisible(signedIn)) {
          return { ok: false, reason: 'not_logged_in' };
        }
        try {
          var glStore = getStore('settings/gameLang');
          if (!glStore) {
            var rootSettingsStore = getStore('settings');
            glStore = rootSettingsStore && rootSettingsStore.gameLang ? rootSettingsStore.gameLang : null;
          }
          if (glStore && glStore.current !== 'zh-CN') {
            if (typeof glStore.update === 'function') {
              var langRet = glStore.update('zh-CN');
              if (langRet && typeof langRet.catch === 'function') langRet.catch(function () {});
            } else {
              if ('storage' in glStore) glStore.storage = 'zh-CN';
              glStore.current = 'zh-CN';
            }
          }
        } catch (_) {}
        startBtn.click();
        return { ok: true, clicked: 'wel-card__content--start' };
      }

      if (action === 'select_queue') {
        var usePaid = !!opts.usePaid;
        var queueIndex = usePaid ? 0 : 1;
        var dialogs = document.querySelectorAll("[aria-labelledby*='请选择排队队列'], .clg-coin-prior-choose-dialog");
        var dialog = null;
        for (var dIdx = 0; dIdx < dialogs.length; dIdx++) {
          if (isElementVisible(dialogs[dIdx])) {
            dialog = dialogs[dIdx];
            break;
          }
        }
        if (dialog) {
          var items = dialog.querySelectorAll('.coin-prior-choose-item, .coin-prior-choose-item-include-info');
          if (!items.length && typeof dialog.getElementsByClassName === 'function') {
            items = dialog.getElementsByClassName('coin-prior-choose-item');
            if (!items.length) {
              items = dialog.getElementsByClassName('coin-prior-choose-item-include-info');
            }
          }
          if (items && items.length > queueIndex && isElementVisible(items[queueIndex])) {
            items[queueIndex].click();
            return { ok: true, via: 'index', queueIndex: queueIndex };
          }
        }

        // Fallback text matching if class names shift
        var container = dialog || document.body;
        var candidates = container.querySelectorAll('button, div, span');
        var targetWords = usePaid ? ['快速通道', '畅玩卡', '星云币', '优先'] : ['免费', '普通'];
        var clickedText = null;
        for (var i = 0; i < candidates.length; i++) {
          var el = candidates[i];
          if (!isElementVisible(el)) continue;
          var t = normText(el);
          if (!t || t.length > 24) continue;
          for (var w = 0; w < targetWords.length; w++) {
            if (t.indexOf(targetWords[w]) !== -1) {
              el.click();
              clickedText = t;
              break;
            }
          }
          if (clickedText) break;
        }
        var confirmWords = ['确定', '进入游戏', '开始排队', '确认'];
        var confirmText = null;
        for (var j = 0; j < candidates.length; j++) {
          var cEl = candidates[j];
          if (!isElementVisible(cEl)) continue;
          var ct = normText(cEl);
          if (!ct || ct.length > 16) continue;
          if (confirmWords.indexOf(ct) !== -1) {
            cEl.click();
            confirmText = ct;
            break;
          }
        }
        return { ok: !!(clickedText || confirmText), via: 'text', clicked: clickedText, confirm: confirmText };
      }

      if (action === 'leave_queue') {
        var dispatchStore = null;
        try {
          var appEl = document.querySelector('#app');
          var pinia = appEl && appEl.__vue_app__ && appEl.__vue_app__.config && appEl.__vue_app__.config.globalProperties && appEl.__vue_app__.config.globalProperties.$pinia;
          dispatchStore = pinia && pinia._s && typeof pinia._s.get === 'function' ? pinia._s.get('dispatch') : null;
        } catch (_) {}
        var isQueuingNow = function () {
          return hasVisibleSelector("[class*='waiting-in-queue']") || !!(dispatchStore && dispatchStore.isQueuing);
        };
        var findConfirmExit = function () {
          var nodes = document.querySelectorAll('[role="dialog"], [aria-modal="true"], .van-dialog, .clg-confirm-dialog, [class*="dialog"], [class*="modal"]');
          var sawDialog = false;
          for (var i = 0; i < nodes.length; i++) {
            if (!isElementVisible(nodes[i])) continue;
            if (normText(nodes[i]).indexOf('退出排队后再次进入将重新排队') === -1) continue;
            sawDialog = true;
            var btns = nodes[i].querySelectorAll('button, [role="button"], a, div[class*="btn"], span[class*="btn"]');
            for (var b = 0; b < btns.length; b++) {
              if (!isElementVisible(btns[b])) continue;
              var t = normText(btns[b]);
              if (!t || t.length > 24 || t.indexOf('继续排队') !== -1 || t.indexOf('取消') !== -1) continue;
              if (t.indexOf('确认退出') !== -1 || t.indexOf('确定退出') !== -1 || t === '确定' || t === '确认') {
                return { sawDialog: true, btn: btns[b] };
              }
            }
          }
          return { sawDialog: sawDialog, btn: null };
        };
        var c0 = findConfirmExit();
        if (c0.sawDialog) {
          if (c0.btn) {
            c0.btn.click();
            return { ok: true, action: 'confirm_leave_queue', queuing: isQueuingNow() };
          }
          return { ok: false, action: 'confirm_button_missing', queuing: isQueuingNow() };
        }
        if (!isQueuingNow()) {
          return { ok: true, action: 'not_queuing', queuing: false };
        }
        var quitBtns = document.querySelectorAll('.waiting-in-queue-footer, .waiting-in-queue__bottom__footer');
        var quitBtn = null;
        for (var qi = 0; qi < quitBtns.length; qi++) {
          if (isElementVisible(quitBtns[qi])) {
            quitBtn = quitBtns[qi];
            break;
          }
        }
        if (!quitBtn) {
          var qRoots = document.querySelectorAll("[class*='waiting-in-queue']");
          for (var qr = 0; qr < qRoots.length && !quitBtn; qr++) {
            if (!isElementVisible(qRoots[qr])) continue;
            var qCands = qRoots[qr].querySelectorAll('button, div, span');
            for (var qc = 0; qc < qCands.length; qc++) {
              if (isElementVisible(qCands[qc]) && normText(qCands[qc]) === '退出排队') {
                quitBtn = qCands[qc];
                break;
              }
            }
          }
        }
        if (!quitBtn) {
          return { ok: false, action: 'quit_button_missing', queuing: true };
        }
        quitBtn.click();
        var c1 = findConfirmExit();
        if (c1.btn) {
          c1.btn.click();
          return { ok: true, action: 'clicked_and_confirmed', queuing: isQueuingNow() };
        }
        return { ok: true, action: 'clicked_quit', queuing: isQueuingNow() };
      }

      if (action === 'dismiss_render_fail') {
        var dlgs = document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="modal"], .van-dialog');
        for (var ri = 0; ri < dlgs.length; ri++) {
          if (!isElementVisible(dlgs[ri])) continue;
          var rText = normText(dlgs[ri]);
          if (rText.indexOf('加载失败') === -1) continue;
          var rBtns = dlgs[ri].querySelectorAll('button, [role="button"], .van-button, div, span');
          for (var rb = 0; rb < rBtns.length; rb++) {
            if (!isElementVisible(rBtns[rb])) continue;
            if (normText(rBtns[rb]) === '退出游戏') {
              rBtns[rb].click();
              return { ok: true, clicked: '退出游戏' };
            }
          }
        }
        return { ok: false, reason: 'render_fail_exit_button_not_found' };
      }

      return { ok: false, reason: 'unknown_lobby_action' };
    },

    dismissWebOverlays: function () {
      function isDangerousDialog(text) {
        var bad = ['支付', '充值', '购买', '星云币', '畅玩卡', '退出登录', '注销', '重新登录'];
        for (var i = 0; i < bad.length; i++) {
          if (text.indexOf(bad[i]) !== -1) return true;
        }
        return false;
      }

      // 0. Bookmark/save-page guide close X button
      var guideClose = document.querySelector('div.guide-close-btn__x');
      if (guideClose && isElementVisible(guideClose)) {
        guideClose.click();
        return { ok: true, dismissed: true, kind: 'guide_close_btn', clicked: 'guide-close-btn__x' };
      }

      // 1. Official miHoYo Combo SDK agreement / privacy / disclaimer dialog (.combo-dialog / .van-dialog)
      var comboDialogs = document.querySelectorAll('.combo-dialog, .van-dialog');
      for (var i = 0; i < comboDialogs.length; i++) {
        var dlg = comboDialogs[i];
        if (!isElementVisible(dlg)) continue;
        var dlgText = normText(dlg);
        if (!dlgText || isDangerousDialog(dlgText)) continue;
        var isAgreement = dlgText.indexOf('用户协议') !== -1
          || dlgText.indexOf('隐私') !== -1
          || dlgText.indexOf('免责声明') !== -1
          || dlgText.indexOf('服务使用须知') !== -1;
        if (!isAgreement) continue;

        // Explicitly match positive button text first (never blind-click first DOM button which is '拒绝')
        var btns = dlg.querySelectorAll('.van-dialog__confirm, button, [role="button"], .van-button');
        var targetBtn = null;
        for (var b = 0; b < btns.length; b++) {
          if (!isElementVisible(btns[b])) continue;
          var bt = normText(btns[b]);
          if (bt === '接受' || bt === '同意' || bt === '同意并继续' || bt === '重新阅读') {
            targetBtn = btns[b];
            break;
          }
        }
        if (!targetBtn) {
          var confirmBtn = dlg.querySelector('.van-dialog__confirm');
          if (confirmBtn && isElementVisible(confirmBtn)) {
            var cbt = normText(confirmBtn);
            if (cbt && cbt !== '拒绝' && cbt !== '退出' && cbt !== '取消') {
              targetBtn = confirmBtn;
            }
          }
        }
        if (targetBtn) {
          var clickedLabel = normText(targetBtn);
          targetBtn.click();
          return {
            ok: true,
            dismissed: true,
            kind: 'combo_agreement_dialog',
            clicked: clickedLabel,
            snippet: dlgText.slice(0, 60)
          };
        }
      }

      // 2. Other known cloud-web DOM overlays (add-to-desktop, bookmark, onboarding guide)
      var containers = document.querySelectorAll('[role="dialog"], [class*="dialog"], [class*="modal"], [class*="guide"], [class*="popup"]');
      var safeButtonTexts = ['接受', '下次再说', '下一步', '我知道了'];
      for (var ci = 0; ci < containers.length; ci++) {
        var box = containers[ci];
        if (!isElementVisible(box)) continue;
        if (box.classList && (box.classList.contains('game-player') || box.classList.contains('home-wrapper'))) continue;
        var boxText = normText(box);
        if (!boxText || boxText.length > 1500 || isDangerousDialog(boxText)) continue;
        var isKnownOverlay = boxText.indexOf('用户协议') !== -1
          || boxText.indexOf('隐私') !== -1
          || boxText.indexOf('免责声明') !== -1
          || boxText.indexOf('添加到桌面') !== -1
          || boxText.indexOf('收藏到书签') !== -1
          || boxText.indexOf('快捷键') !== -1
          || boxText.indexOf('菜单') !== -1
          || boxText.indexOf('引导') !== -1;
        if (!isKnownOverlay) continue;

        var cBtns = box.querySelectorAll('button, [role="button"], .van-button, span, div');
        for (var j = 0; j < cBtns.length; j++) {
          var el = cBtns[j];
          if (!isElementVisible(el)) continue;
          if (el.children && el.children.length > 2) continue;
          var t = normText(el);
          if (safeButtonTexts.indexOf(t) !== -1) {
            el.click();
            return {
              ok: true,
              dismissed: true,
              kind: 'web_overlay',
              clicked: t,
              snippet: boxText.slice(0, 60)
            };
          }
        }
      }

      return { ok: true, dismissed: false };
    },

    captureFrame: async function (opts) {
      opts = opts || {};
      var reqId = opts.reqId || ('f_' + Date.now());
      var format = opts.format || 'jpeg';
      var quality = typeof opts.quality === 'number' ? opts.quality : 0.92;
      var method = opts.method || '2d';
      var crop = Array.isArray(opts.crop) && opts.crop.length === 4 ? opts.crop : [0, 0, 1, 1];

      var src = findVideoSource();
      if (!src) return { ok: false, error: 'no_video_element' };
      hookMedia(src);
      var dims = getSourceDims(src);
      if (!dims.width || !dims.height) {
        return { ok: false, error: 'source_zero_dims', dims: dims };
      }

      var sx = Math.max(0, Math.min(dims.width - 1, Math.floor(dims.width * crop[0])));
      var sy = Math.max(0, Math.min(dims.height - 1, Math.floor(dims.height * crop[1])));
      var sw = Math.max(1, Math.min(dims.width - sx, Math.floor(dims.width * crop[2])));
      var sh = Math.max(1, Math.min(dims.height - sy, Math.floor(dims.height * crop[3])));

      var dataUrl = '';
      try {
        if (method === 'webgl') {
          dataUrl = captureViaWebGL(src, sx, sy, sw, sh, sw, sh, format, quality);
        } else {
          var pair = getReusable2DCanvas(sw, sh);
          pair.ctx.drawImage(src, sx, sy, sw, sh, 0, 0, sw, sh);
          var mime = (format === 'png') ? 'image/png' : 'image/jpeg';
          dataUrl = (format === 'png') ? pair.canvas.toDataURL(mime) : pair.canvas.toDataURL(mime, quality);
        }
      } catch (e) {
        return { ok: false, error: 'capture_exception: ' + String(e) };
      }

      var commaIdx = dataUrl.indexOf(',');
      var base64 = commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl;

      var payload = {
        reqId: reqId,
        format: format,
        sourceWidth: dims.width,
        sourceHeight: dims.height,
        width: sw,
        height: sh,
        rvfcFrames: rvfcState.presentedFrames,
        base64: base64
      };

      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.m7frame) {
        await window.webkit.messageHandlers.m7frame.postMessage(payload);
        return { ok: true, reqId: reqId, width: sw, height: sh, sourceWidth: dims.width, sourceHeight: dims.height };
      }
      return { ok: false, error: 'no_m7frame_handler' };
    },

    resetCanvas: function () {
      if (reusableCanvas) {
        reusableCanvas.width = 1;
        reusableCanvas.height = 1;
      }
      if (webglCanvas) {
        webglCanvas.width = 1;
        webglCanvas.height = 1;
      }
      return { ok: true };
    },

    mouseAction: async function (opts) {
      opts = opts || {};
      var action = opts.action || 'click';
      var lx = typeof opts.x === 'number' ? opts.x : lastLogicalX;
      var ly = typeof opts.y === 'number' ? opts.y : lastLogicalY;
      var alsoPointer = !!opts.alsoPointer;
      var button = typeof opts.button === 'number' ? opts.button : 0;
      var buttonsMask = button === 2 ? 2 : 1;
      var layer = getEventLayer();
      if (!layer) return { ok: false, error: 'no_event_layer' };

      lastLogicalX = lx;
      lastLogicalY = ly;
      ensureInsidePlayer();
      var pt = logicalToClient(layer, lx, ly);

      if (action === 'move') {
        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        return { ok: true, action: action, pt: pt };
      }

      if (action === 'down') {
        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        dispatchMouseSingle(layer, 'mousedown', pt.clientX, pt.clientY, buttonsMask, button, alsoPointer);
        mouseHeldButton = button;
        clearTimeout(mouseSafetyTimer);
        mouseSafetyTimer = setTimeout(function () { api.releaseAll(); }, 15000);
        return { ok: true, action: action, pt: pt };
      }

      if (action === 'up') {
        var upBtn = mouseHeldButton !== null ? mouseHeldButton : button;
        dispatchMouseSingle(layer, 'mouseup', pt.clientX, pt.clientY, 0, upBtn, alsoPointer);
        mouseHeldButton = null;
        clearTimeout(mouseSafetyTimer);
        return { ok: true, action: action, pt: pt };
      }

      if (action === 'click') {
        var holdMs = typeof opts.durationMs === 'number' ? opts.durationMs : 55;
        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        dispatchMouseSingle(layer, 'mousedown', pt.clientX, pt.clientY, buttonsMask, button, alsoPointer);
        mouseHeldButton = button;
        await sleep(holdMs);
        dispatchMouseSingle(layer, 'mouseup', pt.clientX, pt.clientY, 0, button, alsoPointer);
        mouseHeldButton = null;
        if (button === 0) {
          try {
            layer.dispatchEvent(new MouseEvent('click', {
              bubbles: true, cancelable: true, view: window,
              clientX: pt.clientX, clientY: pt.clientY, button: 0
            }));
          } catch (_) {}
        }
        return { ok: true, action: action, pt: pt };
      }

      if (action === 'hold') {
        var dur = typeof opts.durationMs === 'number' ? opts.durationMs : 200;
        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        dispatchMouseSingle(layer, 'mousedown', pt.clientX, pt.clientY, buttonsMask, button, alsoPointer);
        mouseHeldButton = button;
        clearTimeout(mouseSafetyTimer);
        mouseSafetyTimer = setTimeout(function () { api.releaseAll(); }, Math.max(dur + 2000, 5000));
        await sleep(dur);
        dispatchMouseSingle(layer, 'mouseup', pt.clientX, pt.clientY, 0, button, alsoPointer);
        mouseHeldButton = null;
        clearTimeout(mouseSafetyTimer);
        return { ok: true, action: action, durationMs: dur, pt: pt };
      }

      if (action === 'drag') {
        var toX = typeof opts.toX === 'number' ? opts.toX : lx + 250;
        var toY = typeof opts.toY === 'number' ? opts.toY : ly;
        var steps = typeof opts.steps === 'number' ? Math.max(2, opts.steps) : 12;
        var totalMs = typeof opts.durationMs === 'number' ? opts.durationMs : 360;
        var endPauseMs = typeof opts.endPauseMs === 'number' ? Math.max(0, opts.endPauseMs) : 0;
        var stepMs = Math.max(10, Math.floor(totalMs / steps));
        var endPt = logicalToClient(layer, toX, toY);

        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        dispatchMouseSingle(layer, 'mousedown', pt.clientX, pt.clientY, buttonsMask, button, alsoPointer);
        mouseHeldButton = button;
        for (var s = 1; s <= steps; s++) {
          var t = s / steps;
          var cx = pt.clientX + (endPt.clientX - pt.clientX) * t;
          var cy = pt.clientY + (endPt.clientY - pt.clientY) * t;
          dispatchMouseSingle(layer, 'mousemove', cx, cy, buttonsMask, button, alsoPointer);
          await sleep(stepMs);
        }
        if (endPauseMs > 0) {
          await sleep(endPauseMs);
        }
        dispatchMouseSingle(layer, 'mouseup', endPt.clientX, endPt.clientY, 0, button, alsoPointer);
        mouseHeldButton = null;
        lastLogicalX = toX;
        lastLogicalY = toY;
        return { ok: true, action: action, from: pt, to: endPt, steps: steps };
      }

      if (action === 'wheel') {
        var deltaY = typeof opts.deltaY === 'number' ? opts.deltaY : 40;
        var deltaX = typeof opts.deltaX === 'number' ? opts.deltaX : 0;
        var repeats = typeof opts.repeats === 'number' ? Math.max(1, opts.repeats) : 1;
        var wheelDelay = typeof opts.stepDelayMs === 'number' ? Math.max(5, opts.stepDelayMs) : 25;
        dispatchMouseSingle(layer, 'mousemove', pt.clientX, pt.clientY, 0, 0, alsoPointer);
        for (var r = 0; r < repeats; r++) {
          var we = new WheelEvent('wheel', {
            bubbles: true,
            cancelable: true,
            composed: true,
            view: window,
            clientX: pt.clientX,
            clientY: pt.clientY,
            deltaX: deltaX,
            deltaY: deltaY,
            deltaMode: 0
          });
          layer.dispatchEvent(we);
          if (r + 1 < repeats) {
            await sleep(wheelDelay);
          }
        }
        return { ok: true, action: action, deltaY: deltaY, repeats: repeats };
      }

      return { ok: false, error: 'unknown_mouse_action' };
    },

    relativeMove: async function (opts) {
      opts = opts || {};
      var dx = typeof opts.dx === 'number' ? opts.dx : 0;
      var dy = typeof opts.dy === 'number' ? opts.dy : 0;
      var autoSteps = Math.max(1, Math.min(8, Math.ceil(Math.hypot(dx, dy) / 45)));
      var steps = typeof opts.steps === 'number' ? Math.max(1, opts.steps) : autoSteps;
      var stepDelayMs = typeof opts.stepDelayMs === 'number' ? opts.stepDelayMs : 14;
      var mode = opts.mode || 'shim';

      var player = document.querySelector('.game-player');
      var layer = getEventLayer();
      ensureInsidePlayer();
      var stepDx = Math.round(dx / steps);
      var stepDy = Math.round(dy / steps);

      function dispatchSdkMove() {
        var sdkHit = findSdkInstance();
        if (!sdkHit.sdk || typeof sdkHit.sdk.mouseMove !== 'function') {
          return null;
        }
        return sdkHit;
      }

      if (mode === 'sdk') {
        var sdkHit = dispatchSdkMove();
        if (!sdkHit) {
          return { ok: false, error: 'sdk_mouseMove_not_found' };
        }
        for (var i = 0; i < steps; i++) {
          sdkHit.sdk.mouseMove({ x: 0.5, y: 0.5 }, { x: stepDx, y: stepDy });
          if (i + 1 < steps) await sleep(stepDelayMs);
        }
        return { ok: true, mode: 'sdk', dx: dx, dy: dy, steps: steps };
      }

      if (!player || !layer) {
        var fallbackSdk = dispatchSdkMove();
        if (fallbackSdk) {
          for (var fi = 0; fi < steps; fi++) {
            fallbackSdk.sdk.mouseMove({ x: 0.5, y: 0.5 }, { x: stepDx, y: stepDy });
            if (fi + 1 < steps) await sleep(stepDelayMs);
          }
          return { ok: true, mode: 'sdk_fallback', dx: dx, dy: dy, steps: steps };
        }
        return { ok: false, error: 'no_player_or_layer' };
      }

      var gm = getStore('gameMouse');
      if (gm && typeof gm.setCursorStatus === 'function') {
        try { await gm.setCursorStatus(); } catch (_) {}
      }
      if (gm && !gm.isCursorLocked && typeof gm.lockPointer === 'function') {
        try { await gm.lockPointer(); } catch (_) {}
      }
      if (!document.pointerLockElement && typeof layer.requestPointerLock === 'function') {
        try { await layer.requestPointerLock(); } catch (_) {}
      }
      var target = document.pointerLockElement || layer;
      var rect = layer.getBoundingClientRect();
      var cx = rect.left + rect.width / 2;
      var cy = rect.top + rect.height / 2;
      for (var s = 0; s < steps; s++) {
        var ev = buildMouseEvent('mousemove', {
          bubbles: true,
          cancelable: true,
          view: window,
          clientX: cx,
          clientY: cy,
          movementX: stepDx,
          movementY: stepDy
        });
        target.dispatchEvent(ev);
        if (s + 1 < steps) await sleep(stepDelayMs);
      }
      return {
        ok: true,
        mode: 'shim',
        dx: dx,
        dy: dy,
        steps: steps,
        pointerLocked: !!document.pointerLockElement
      };
    },

    keyAction: async function (opts) {
      opts = opts || {};
      var rawKey = String(opts.key || '').toLowerCase();
      var action = opts.action || 'tap';
      var mode = opts.mode || 'dom';
      var durationMs = typeof opts.durationMs === 'number'
        ? opts.durationMs
        : (action === 'hold' ? 1000 : 80);
      var keyInfo = KEY_TABLE[rawKey];
      if (!keyInfo) {
        return { ok: false, error: 'unknown_key:' + rawKey };
      }

      ensureInsidePlayer();
      var effectiveMode = mode;
      var sdkHit = { sdk: null, source: null };
      if (effectiveMode === 'sdk') {
        sdkHit = findSdkInstance();
        if (!sdkHit.sdk || typeof sdkHit.sdk.keyboardKeyDown !== 'function') {
          return { ok: false, error: 'sdk_keyboard_not_found' };
        }
      } else {
        var clientStore = getStore('client') || getStore('gameClient') || getStore('game');
        if (clientStore && clientStore.imeStatus && clientStore.imeStatus.activated) {
          var imeSdk = findSdkInstance();
          if (imeSdk.sdk && typeof imeSdk.sdk.keyboardKeyDown === 'function') {
            effectiveMode = 'sdk';
            sdkHit = imeSdk;
          }
        }
      }

      function fireDown() {
        activeKeys[rawKey] = { keyInfo: keyInfo, mode: effectiveMode, sdk: sdkHit.sdk };
        var ev = buildHardenedKeyboardEvent('keydown', keyInfo);
        if (effectiveMode === 'sdk') {
          sdkHit.sdk.keyboardKeyDown(ev);
        } else {
          window.dispatchEvent(ev);
        }
        clearTimeout(activeKeyTimers[rawKey]);
        activeKeyTimers[rawKey] = setTimeout(function () {
          fireUp();
        }, Math.max(durationMs + 2500, 15000));
      }

      function fireUp() {
        clearTimeout(activeKeyTimers[rawKey]);
        delete activeKeyTimers[rawKey];
        var rec = activeKeys[rawKey];
        delete activeKeys[rawKey];
        var ev = buildHardenedKeyboardEvent('keyup', keyInfo);
        if (rec && rec.mode === 'sdk' && rec.sdk && typeof rec.sdk.keyboardKeyUp === 'function') {
          rec.sdk.keyboardKeyUp(ev);
        } else if (effectiveMode === 'sdk' && sdkHit.sdk && typeof sdkHit.sdk.keyboardKeyUp === 'function') {
          sdkHit.sdk.keyboardKeyUp(ev);
        } else {
          window.dispatchEvent(ev);
        }
      }

      if (action === 'down') {
        fireDown();
        return { ok: true, mode: effectiveMode, action: action, key: rawKey };
      }
      if (action === 'up') {
        fireUp();
        return { ok: true, mode: effectiveMode, action: action, key: rawKey };
      }

      fireDown();
      await sleep(durationMs);
      fireUp();
      return { ok: true, mode: effectiveMode, action: action, key: rawKey, durationMs: durationMs };
    },

    setClipboardText: function (text, ttlMs) {
      if (text === null || text === undefined) {
        virtualClipboard = null;
        return { ok: true, cleared: true };
      }
      var str = String(text);
      var ttl = (typeof ttlMs === 'number' && ttlMs > 0) ? ttlMs : 30000;
      virtualClipboard = { text: str, expiresAt: Date.now() + ttl };
      var sdkSent = false;
      if (str.length > 0) {
        try {
          var hit = findSdkInstance();
          if (hit.sdk && typeof hit.sdk.sendClipboardString === 'function') {
            sdkSent = !!hit.sdk.sendClipboardString(str);
          }
        } catch (_) {}
      }
      return { ok: true, length: str.length, sdkSent: sdkSent };
    },

    releaseAll: function () {
      var releasedKeys = [];
      var keys = Object.keys(activeKeys);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        var rec = activeKeys[k];
        clearTimeout(activeKeyTimers[k]);
        delete activeKeyTimers[k];
        delete activeKeys[k];
        var ev = buildHardenedKeyboardEvent('keyup', rec.keyInfo);
        try {
          if (rec.mode === 'sdk' && rec.sdk && typeof rec.sdk.keyboardKeyUp === 'function') {
            rec.sdk.keyboardKeyUp(ev);
          } else {
            window.dispatchEvent(ev);
          }
        } catch (_) {}
        releasedKeys.push(k);
      }
      var releasedMouse = false;
      clearTimeout(mouseSafetyTimer);
      if (mouseHeldButton !== null) {
        var layer = getEventLayer();
        if (layer) {
          var pt = logicalToClient(layer, lastLogicalX, lastLogicalY);
          dispatchMouseSingle(layer, 'mouseup', pt.clientX, pt.clientY, 0, mouseHeldButton, true);
        }
        mouseHeldButton = null;
        releasedMouse = true;
      }
      return { ok: true, releasedKeys: releasedKeys, releasedMouse: releasedMouse };
    },

    resumeVideoIfPaused: function () {
      var v = findVideoSource();
      if (!v) return { ok: false, reason: 'no_video' };
      hookMedia(v);
      var wasPaused = !!v.paused;
      if (typeof v.play === 'function') {
        try {
          var p = v.play();
          if (p && typeof p.catch === 'function') p.catch(function () {});
        } catch (_) {}
      }
      ensureInsidePlayer();
      return {
        ok: true,
        wasPaused: wasPaused,
        paused: !!v.paused,
        readyState: v.readyState,
        rvfcFrames: rvfcState.presentedFrames
      };
    },

    setBackgroundMute: function (muted) {
      var shouldMute = !!muted;
      bgMuteActive = shouldMute;
      var mediaEls = document.querySelectorAll('video, audio');
      var affectedMedia = 0;
      var affectedCtx = 0;

      if (shouldMute) {
        if (savedBgMuteStates === null) {
          savedBgMuteStates = [];
        }
        for (var i = 0; i < mediaEls.length; i++) {
          applyMuteToElementIfNeeded(mediaEls[i]);
          affectedMedia++;
        }
        for (var c = 0; c < trackedAudioContexts.length; c++) {
          var ctx = trackedAudioContexts[c];
          try {
            if (ctx && ctx.state === 'running' && typeof ctx.suspend === 'function') {
              ctx.suspend();
              if (bgSuspendedAudioContexts.indexOf(ctx) === -1) {
                bgSuspendedAudioContexts.push(ctx);
              }
              affectedCtx++;
            }
          } catch (_) {}
        }
        return { ok: true, muted: true, mediaCount: affectedMedia, audioCtxCount: affectedCtx };
      }

      if (Array.isArray(savedBgMuteStates)) {
        for (var j = 0; j < savedBgMuteStates.length; j++) {
          var item = savedBgMuteStates[j];
          if (item.el && item.el.isConnected) {
            try {
              item.el.muted = item.prevMuted;
              affectedMedia++;
            } catch (_) {}
          }
        }
      }
      savedBgMuteStates = null;
      for (var k = 0; k < bgSuspendedAudioContexts.length; k++) {
        var sctx = bgSuspendedAudioContexts[k];
        try {
          if (sctx && sctx.state === 'suspended' && typeof sctx.resume === 'function') {
            sctx.resume();
            affectedCtx++;
          }
        } catch (_) {}
      }
      bgSuspendedAudioContexts = [];
      return { ok: true, muted: false, restoredMedia: affectedMedia, resumedCtx: affectedCtx };
    },

    applyLocalStorage: function (entries) {
      if (!entries || typeof entries !== 'object') {
        return { ok: false, error: 'invalid_entries' };
      }
      var count = 0;
      var keys = Object.keys(entries);
      for (var i = 0; i < keys.length; i++) {
        try {
          window.localStorage.setItem(keys[i], String(entries[keys[i]]));
          count++;
        } catch (_) {}
      }
      return { ok: true, count: count };
    },

    changeAutoBattle: function (enabled, extraUids) {
      return applyAutoBattleConfig(enabled, extraUids);
    },

    fetchGameUids: function (timeoutMs) {
      return fetchGameUids(timeoutMs);
    },

    changeAutoBattleAsync: function (enabled, timeoutMs) {
      return fetchGameUids(timeoutMs).then(function (uids) {
        var result = applyAutoBattleConfig(enabled, uids);
        result.fetchedCount = uids.length;
        return JSON.stringify(result);
      });
    },

    keepPlaying: function () {
      var clientStore = getStore('client') || getStore('gameClient') || getStore('game');
      if (clientStore && typeof clientStore === 'object') {
        if (clientStore.isConnect === false) {
          return { ok: true, sent: false, via: 'not_connected' };
        }
        if (typeof clientStore.onAnyAction === 'function') {
          if (!clientStore.isConnect) {
            return { ok: true, sent: false, via: 'not_connected' };
          }
          try {
            clientStore.onAnyAction(true, false, true);
            return { ok: true, sent: true, via: 'pinia.onAnyAction' };
          } catch (e) {
            var fallbackOnErr = findSdkInstance();
            if (fallbackOnErr.sdk && typeof fallbackOnErr.sdk.keepPlaying === 'function') {
              try {
                fallbackOnErr.sdk.keepPlaying();
                return { ok: true, sent: true, via: 'sdk.keepPlaying' };
              } catch (e2) {
                return { ok: false, sent: false, error: String(e2) };
              }
            }
            return { ok: false, sent: false, error: String(e) };
          }
        }
      }
      var sdkHit = findSdkInstance();
      if (sdkHit.sdk && typeof sdkHit.sdk.keepPlaying === 'function') {
        try {
          sdkHit.sdk.keepPlaying();
          return { ok: true, sent: true, via: 'sdk.keepPlaying' };
        } catch (e) {
          return { ok: false, sent: false, error: String(e) };
        }
      }
      return { ok: true, sent: false, via: 'unavailable' };
    },

    stopGame: function () {
      var clientStore = getStore('client') || getStore('gameClient') || getStore('game');
      if (clientStore && typeof clientStore.stopGame === 'function') {
        try {
          clientStore.stopGame(true, false);
          return { ok: true, via: 'pinia.stopGame' };
        } catch (e) {
          return { ok: false, error: String(e) };
        }
      }
      var sdkHit = findSdkInstance();
      if (sdkHit.sdk && typeof sdkHit.sdk.stopGame === 'function') {
        try {
          sdkHit.sdk.stopGame(true, false);
          return { ok: true, via: 'sdk.stopGame' };
        } catch (e) {
          return { ok: false, error: String(e) };
        }
      }
      return { ok: false, error: 'stopGame_not_found' };
    }
  };

  window.__m7aWebKitBridge = api;
})();
