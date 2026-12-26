import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest


WORKTREE_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_JS_PATH = WORKTREE_ROOT / "Android" / "app" / "src" / "main" / "assets" / "webcloud" / "bridge.js"
NODE_BIN = shutil.which("node")


def _strip_js_comments_and_strings(source: str) -> str:
    """移除 JS 注释与字符串字面量，便于静态语法守卫准确扫描代码本体。"""
    out = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        # 单行注释
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue
        # 多行注释
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
            continue
        # 单双引号字符串 / 模板字符串
        if ch in ("'", '"', "`"):
            quote = ch
            i += 1
            while i < n:
                c = source[i]
                if c == "\\":
                    i += 2
                    continue
                if c == quote:
                    i += 1
                    break
                i += 1
            out.append('""')
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def test_bridge_file_exists_and_declares_version_and_adapter():
    assert BRIDGE_JS_PATH.is_file(), f"缺少 bridge.js: {BRIDGE_JS_PATH}"
    source = BRIDGE_JS_PATH.read_text(encoding="utf-8")
    assert "var BRIDGE_VERSION = '2026.12.1';" in source
    assert "var OFFICIAL_ADAPTER = {" in source
    assert "webpackChunkcloudgame_web_app" in source
    assert "53638" not in source, "严禁写死原型 webpack 数字模块 ID 53638"


def test_bridge_strict_es2018_syntax_guard():
    source = BRIDGE_JS_PATH.read_text(encoding="utf-8")
    code = _strip_js_comments_and_strings(source)

    forbidden_patterns = [
        (r"\?\.", "禁止使用可选链 ?."),
        (r"\?\?", "禁止使用空值合并 ?? 或 ??="),
        (r"\|\|=", "禁止使用逻辑赋值 ||="),
        (r"&&=", "禁止使用逻辑赋值 &&="),
        (r"\bObject\s*\.\s*hasOwn\b", "禁止使用 Object.hasOwn"),
        (r"\.\s*at\s*\(", "禁止使用 Array/String.prototype.at"),
        (r"\bglobalThis\b", "禁止使用 globalThis，请使用 window"),
        (r"#[A-Za-z_][A-Za-z0-9_]*", "禁止使用私有类字段 #x"),
        (r"\bcatch\s*\{", "禁止使用 ES2019 省略参数的 catch {}"),
        (r"\.\s*replaceAll\s*\(", "禁止使用 ES2021 String.prototype.replaceAll"),
    ]
    for pattern, reason in forbidden_patterns:
        matches = re.findall(pattern, code)
        assert not matches, f"{reason}，命中: {matches}"


NODE_HARNESS_JS = r"""
const fs = require('fs');
const vm = require('vm');

const scenarioJson = fs.readFileSync(0, 'utf8');
const scenario = JSON.parse(scenarioJson);
const bridgeSource = fs.readFileSync(scenario.bridgePath, 'utf8');

function createHarness(config) {
  const cfg = config || {};
  let fakeNow = 1000;
  let nextTimerId = 1;
  const scheduledTimers = new Map();
  const dispatchedEvents = [];
  const windowEvents = [];
  const docEvents = [];
  const pastedTexts = [];
  const bodyEvents = [];
  const frameChannelMessages = [];
  const createdCanvases = [];
  const clicks = [];
  const spyReads = {
    aidTextReads: 0,
    cookieReads: 0,
  };

  function FakeEvent(type, init) {
    this.type = type;
    if (init && typeof init === 'object') {
      Object.assign(this, init);
    }
  }

  class MockElement {
    constructor(def) {
      this.tagName = (def.tagName || 'DIV').toUpperCase();
      this.id = def.id || '';
      this.className = def.className || '';
      this.attrs = Object.assign({}, def.attrs || {});
      this._visible = def.visible !== false;
      this.isConnected = def.isConnected !== false;
      this.style = Object.assign({}, def.style || {});
      this._rect = def.rect || { left: 0, top: 0, x: 0, y: 0, width: 100, height: 40 };
      this._text = def.text || '';
      this.parent = null;
      this.children = [];
      this.width = def.width || 0;
      this.height = def.height || 0;
      this.videoWidth = def.videoWidth || 0;
      this.videoHeight = def.videoHeight || 0;
      this.readyState = def.readyState;
      this.currentTime = def.currentTime;
      this._spyAidText = Boolean(def.spyAidText);
      this._onClick = def.onClick || null;
      this._throwAfterDispatches = def.throwAfterDispatches || 0;
      this._dispatchCount = 0;
      this.events = [];

      if (this._spyAidText) {
        Object.defineProperty(this, 'textContent', {
          enumerable: true,
          get: () => {
            spyReads.aidTextReads += 1;
            return this._text;
          },
        });
        Object.defineProperty(this, 'innerText', {
          enumerable: true,
          get: () => {
            spyReads.aidTextReads += 1;
            return this._text;
          },
        });
      }

      const kids = def.children || [];
      for (const childDef of kids) {
        const child = new MockElement(childDef);
        child.parent = this;
        this.children.push(child);
      }
    }

    get textContent() {
      if (this.children.length) {
        return this._text + this.children.map((c) => c.textContent).join('');
      }
      return this._text;
    }

    get innerText() {
      if (!this._visible) return '';
      if (this.children.length) {
        return this._text + this.children.filter((c) => c._visible).map((c) => c.innerText).join('');
      }
      return this._text;
    }

    getClientRects() {
      return this._visible ? [this._rect] : [];
    }

    getBoundingClientRect() {
      return Object.assign({}, this._rect);
    }

    click() {
      clicks.push(this.id || this.className || this._text || this.tagName);
      if (this._onClick && typeof onClickHandlers[this._onClick] === 'function') {
        onClickHandlers[this._onClick](this);
      }
    }

    focus() {}

    dispatchEvent(ev) {
      this._dispatchCount += 1;
      if (this._throwAfterDispatches > 0 && this._dispatchCount > this._throwAfterDispatches) {
        throw new Error('Simulated layer dispatch failure during drag');
      }
      this.events.push(ev);
      dispatchedEvents.push({
        target: this.id || this.className || this.tagName,
        type: ev.type,
        event: ev,
      });
      return true;
    }

    matches(selectorList) {
      const parts = String(selectorList).split(',').map((s) => s.trim()).filter(Boolean);
      return parts.some((sel) => matchSingleSelector(this, sel));
    }

    closest(selector) {
      let cur = this;
      while (cur) {
        if (cur.matches(selector)) return cur;
        cur = cur.parent;
      }
      return null;
    }

    querySelectorAll(selectorList) {
      const out = [];
      const walk = (node) => {
        for (const child of node.children) {
          if (child.matches(selectorList)) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }

    querySelector(selectorList) {
      return this.querySelectorAll(selectorList)[0] || null;
    }

    getElementsByClassName(cls) {
      return this.querySelectorAll('.' + cls);
    }
  }

  function matchSimpleToken(el, token) {
    // Handle chained simple selectors like div.user-aid.wel-card__aid or [aria-labelledby*='foo']
    let rest = token.trim();
    if (!rest) return false;
    // Extract attribute selectors
    const attrRe = /\[([^\]=*~^$|]+)(?:(\*?=)['"]?([^'"\]]*)['"]?)?\]/g;
    let m;
    while ((m = attrRe.exec(rest)) !== null) {
      const attrName = m[1].trim();
      const op = m[2];
      const expected = m[3];
      const actual = attrName === 'class' ? el.className : (el.attrs[attrName] !== undefined ? String(el.attrs[attrName]) : null);
      if (actual === null) return false;
      if (op === '=' && actual !== expected) return false;
      if (op === '*=' && actual.indexOf(expected) === -1) return false;
    }
    rest = rest.replace(attrRe, '');
    // Extract pseudo-classes like :nth-child(n) or :first-child
    const pseudoRe = /:([a-z-]+)(?:\(([^)]+)\))?/g;
    while ((m = pseudoRe.exec(rest)) !== null) {
      const pName = m[1];
      const pArg = m[2];
      if (!el.parent) return false;
      const idx = el.parent.children.indexOf(el) + 1;
      if (pName === 'first-child' && idx !== 1) return false;
      if (pName === 'nth-child' && idx !== Number(pArg)) return false;
    }
    rest = rest.replace(pseudoRe, '');
    // Tag, #id, .class
    const idMatches = rest.match(/#[A-Za-z0-9_-]+/g) || [];
    for (const idTok of idMatches) {
      if (el.id !== idTok.slice(1)) return false;
    }
    rest = rest.replace(/#[A-Za-z0-9_-]+/g, '');
    const clsMatches = rest.match(/\.[A-Za-z0-9_-]+/g) || [];
    const elClasses = el.className.split(/\s+/).filter(Boolean);
    for (const cTok of clsMatches) {
      if (elClasses.indexOf(cTok.slice(1)) === -1) return false;
    }
    rest = rest.replace(/\.[A-Za-z0-9_-]+/g, '');
    if (rest && rest !== '*') {
      if (el.tagName !== rest.toUpperCase()) return false;
    }
    return true;
  }

  function matchSingleSelector(el, selector) {
    // Support descendant (' ') and direct child ('>') combinators.
    const tokens = [];
    let buf = '';
    let inBracket = false;
    let inQuote = null;
    for (let i = 0; i < selector.length; i += 1) {
      const ch = selector[i];
      if (inQuote) {
        buf += ch;
        if (ch === inQuote) inQuote = null;
        continue;
      }
      if (ch === "'" || ch === '"') {
        inQuote = ch;
        buf += ch;
        continue;
      }
      if (ch === '[') {
        inBracket = true;
        buf += ch;
        continue;
      }
      if (ch === ']') {
        inBracket = false;
        buf += ch;
        continue;
      }
      if (!inBracket && (ch === '>' || ch === ' ')) {
        if (buf.trim()) tokens.push(buf.trim());
        buf = '';
        if (ch === '>') tokens.push('>');
        continue;
      }
      buf += ch;
    }
    if (buf.trim()) tokens.push(buf.trim());
    if (!tokens.length) return false;

    let ti = tokens.length - 1;
    if (!matchSimpleToken(el, tokens[ti])) return false;
    ti -= 1;
    let cur = el;
    while (ti >= 0) {
      if (tokens[ti] === '>') {
        ti -= 1;
        cur = cur.parent;
        if (!cur || !matchSimpleToken(cur, tokens[ti])) return false;
        ti -= 1;
      } else {
        let p = cur.parent;
        let found = false;
        while (p) {
          if (matchSimpleToken(p, tokens[ti])) {
            cur = p;
            found = true;
            break;
          }
          p = p.parent;
        }
        if (!found) return false;
        ti -= 1;
      }
    }
    return true;
  }

  const root = new MockElement({ tagName: 'HTML', visible: true });
  const body = cfg.earlyDocumentStart ? null : new MockElement({ tagName: 'BODY', visible: true });
  if (body) {
    body.parent = root;
    root.children.push(body);
    body.dispatchEvent = (ev) => {
      bodyEvents.push(ev);
      return true;
    };
  }

  const onClickHandlers = {};

  function addNode(def, parent) {
    const el = new MockElement(def);
    const targetParent = parent || body || root;
    el.parent = targetParent;
    targetParent.children.push(el);
    return el;
  }

  for (const elDef of (cfg.elements || [])) {
    addNode(elDef, body || root);
  }

  // Attach Pinia stores onto #app if configured.
  if (cfg.piniaStores) {
    let appEl = root.querySelector('#app');
    if (!appEl) {
      appEl = addNode({ tagName: 'DIV', id: 'app', visible: true }, body || root);
    }
    const storeMap = new Map();
    for (const [name, storeVal] of Object.entries(cfg.piniaStores)) {
      const storeObj = Object.assign({}, storeVal);
      if (name === 'client' && storeObj._hasStopGame) {
        storeObj.stopGameCalls = [];
        storeObj.stopGame = function (a, b) {
          storeObj.stopGameCalls.push([a, b]);
          storeObj.isConnect = false;
          storeObj.isStart = false;
        };
      }
      if (name === 'gameMouse') {
        storeObj.lockPointerCalls = 0;
        storeObj.setCursorStatusCalls = 0;
        storeObj.lockPointer = function () {
          storeObj.lockPointerCalls += 1;
          if (storeObj._syncOnLock) {
            storeObj.isCursorLocked = true;
            storeObj.isCursorStatusSynced = true;
          }
          return Promise.resolve();
        };
        storeObj.setCursorStatus = function () {
          storeObj.setCursorStatusCalls += 1;
          return Promise.resolve();
        };
      }
      storeMap.set(name, storeObj);
    }
    appEl.__vue_app__ = {
      config: {
        globalProperties: {
          $pinia: { _s: storeMap },
        },
      },
    };
  }

  if (cfg.spawnPaidConfirmOnQueueClick) {
    onClickHandlers.spawnPaidConfirm = () => {
      addNode({
        tagName: 'DIV',
        className: 'el-dialog',
        attrs: { role: 'dialog' },
        text: '是否使用星云币时长进入游戏？',
        children: [
          { tagName: 'BUTTON', className: 'btn-decline', text: '暂不使用' },
          { tagName: 'BUTTON', className: 'btn-confirm', text: '确定' },
        ],
      }, body || root);
    };
  }

  if (cfg.spawnQueueExitConfirmOnQuitClick) {
    onClickHandlers.spawnQueueExitConfirm = () => {
      addNode({
        tagName: 'DIV',
        className: 'van-popup van-dialog clg-confirm-dialog',
        attrs: { role: 'dialog', 'aria-labelledby': '提示' },
        children: [
          { tagName: 'DIV', className: 'van-dialog__header', text: '提示' },
          {
            tagName: 'DIV',
            className: 'van-dialog__content',
            children: [
              { tagName: 'DIV', className: 'van-dialog__message', text: '退出排队后再次进入将重新排队' },
            ],
          },
          {
            tagName: 'DIV',
            className: 'van-dialog__footer',
            children: [
              { tagName: 'BUTTON', id: 'btn-keep-queue', className: 'van-dialog__cancel', text: '继续排队' },
              { tagName: 'BUTTON', id: 'btn-confirm-exit-queue', className: 'van-dialog__confirm', text: '确认退出' },
            ],
          },
        ],
      }, body || root);
    };
  }

  function DocumentCtor() {}
  function ElementCtor() {}
  ElementCtor.prototype = MockElement.prototype;

  const doc = {
    readyState: cfg.earlyDocumentStart ? 'loading' : 'complete',
    body: body,
    head: cfg.earlyDocumentStart ? null : new MockElement({ tagName: 'HEAD', visible: false }),
    querySelector: (sel) => (body || root).querySelector(sel),
    querySelectorAll: (sel) => (body || root).querySelectorAll(sel),
    dispatchEvent: (ev) => {
      docEvents.push(ev);
      if (ev && ev.type === 'paste' && cfg.pasteListener) {
        const text = ev.clipboardData && typeof ev.clipboardData.getData === 'function'
          ? ev.clipboardData.getData('text/plain')
          : '';
        if (!cfg.pasteListenerReturnsEmpty) {
          pastedTexts.push(text);
        }
      }
      return true;
    },
    exitPointerLock: () => {},
    createElement: (tag) => {
      if (String(tag).toLowerCase() !== 'canvas') {
        return new MockElement({ tagName: tag });
      }
      const canvasObj = {
        tagName: 'CANVAS',
        width: 0,
        height: 0,
        drawCalls: [],
        contextCalls: [],
        toDataURLCalls: [],
        getContext: (type, opts) => {
          canvasObj.contextCalls.push({ type, opts: opts || null });
          if (cfg.failCanvasContext) return null;
          return {
            drawImage: (...args) => {
              if (cfg.throwOnDrawImage) throw new Error('SecurityError: tainted canvas');
              canvasObj.drawCalls.push(args.slice(1));
            },
            getImageData: (x, y, w, h) => {
              if (cfg.throwOnGetImageData) throw new Error('SecurityError: getImageData blocked');
              const byteLen = w * h * 4;
              if (cfg.subviewImageData) {
                // Allocate larger backing buffer with non-zero byteOffset to test slice safety.
                const backing = new ArrayBuffer(byteLen + 64);
                const view = new Uint8ClampedArray(backing, 16, byteLen);
                view[0] = 11;
                view[1] = 22;
                view[2] = 33;
                view[3] = 255;
                return { width: w, height: h, data: view };
              }
              const view = new Uint8ClampedArray(byteLen);
              view[0] = 44;
              view[1] = 55;
              view[2] = 66;
              view[3] = 255;
              return { width: w, height: h, data: view };
            },
          };
        },
        toDataURL: (mime, quality) => {
          canvasObj.toDataURLCalls.push({ mime, quality });
          if (cfg.throwOnToDataURL) throw new Error('SecurityError: toDataURL blocked');
          return 'data:' + mime + ';base64,AAAA';
        },
      };
      createdCanvases.push(canvasObj);
      return canvasObj;
    },
  };
  Object.defineProperty(doc, 'cookie', {
    enumerable: true,
    get: () => {
      spyReads.cookieReads += 1;
      return 'COOKIE_SECRET=should_never_be_read';
    },
  });

  const sdkCalls = [];
  let webpackChunk = undefined;
  if (cfg.webpackSdkMode === 'custom_id') {
    const fakeCache = {
      1001: { id: 1001, exports: { foo: () => {} } },
      'mod_99999_new_build': {
        id: 'mod_99999_new_build',
        exports: {
          $: {
            mouseMove: function (pos, delta) {
              sdkCalls.push({ pos, delta });
            },
            stopGame: function () {},
          },
        },
      },
    };
    const fakeReq = function () { return null; };
    fakeReq.c = fakeCache;
    webpackChunk = {
      push: function (chunk) {
        if (Array.isArray(chunk) && typeof chunk[2] === 'function') {
          chunk[2](fakeReq);
        }
      },
    };
  } else if (cfg.webpackSdkMode === 'empty') {
    const fakeReq = function () { return null; };
    fakeReq.c = { 1001: { id: 1001, exports: { noop: 1 } } };
    webpackChunk = {
      push: function (chunk) {
        if (Array.isArray(chunk) && typeof chunk[2] === 'function') {
          chunk[2](fakeReq);
        }
      },
    };
  }

  const sandbox = {
    console,
    Date,
    Math,
    Number,
    String,
    Boolean,
    Array,
    Object,
    Map,
    Set,
    Symbol,
    Promise,
    Error,
    RegExp,
    JSON,
    ArrayBuffer,
    Uint8Array,
    Uint8ClampedArray,
    parseInt,
    Infinity,
    NaN,
    performance: { now: () => fakeNow },
    setTimeout: (fn, delay) => {
      const id = nextTimerId++;
      scheduledTimers.set(id, { id, fn, runAt: fakeNow + Number(delay || 0), delay: Number(delay || 0) });
      return id;
    },
    clearTimeout: (id) => {
      scheduledTimers.delete(id);
    },
    navigator: {
      userAgent: cfg.userAgent || 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0.0.0 Safari/537.36',
    },
    innerWidth: cfg.viewportWidth !== undefined ? cfg.viewportWidth : 1920,
    innerHeight: cfg.viewportHeight !== undefined ? cfg.viewportHeight : 1080,
    devicePixelRatio: cfg.dpr !== undefined ? cfg.dpr : 1,
    getComputedStyle: (el) => ({
      display: (el && el.style && el.style.display) || 'block',
      visibility: (el && el.style && el.style.visibility) || 'visible',
    }),
    Document: DocumentCtor,
    Element: ElementCtor,
    Event: FakeEvent,
    MouseEvent: FakeEvent,
    KeyboardEvent: FakeEvent,
    WheelEvent: FakeEvent,
    document: doc,
    dispatchEvent: (ev) => {
      windowEvents.push(ev);
      return true;
    },
  };
  sandbox.window = sandbox;
  if (webpackChunk !== undefined) {
    sandbox.webpackChunkcloudgame_web_app = webpackChunk;
  }
  if (!cfg.noFrameChannel) {
    sandbox.m7frameChannel = {
      postMessage: (msg) => {
        if (msg instanceof ArrayBuffer) {
          const bytes = new Uint8Array(msg);
          frameChannelMessages.push({
            type: 'arraybuffer',
            byteLength: msg.byteLength,
            first4: Array.from(bytes.slice(0, 4)),
          });
        } else {
          frameChannelMessages.push({
            type: 'string',
            data: String(msg),
          });
        }
      },
    };
  }

  function advanceTime(ms) {
    const target = fakeNow + ms;
    while (true) {
      let earliest = null;
      for (const t of scheduledTimers.values()) {
        if (t.runAt <= target && (!earliest || t.runAt < earliest.runAt)) {
          earliest = t;
        }
      }
      if (!earliest) break;
      scheduledTimers.delete(earliest.id);
      fakeNow = earliest.runAt;
      earliest.fn();
    }
    fakeNow = target;
  }

  vm.createContext(sandbox);
  vm.runInContext(bridgeSource, sandbox);

  return {
    sandbox,
    advanceTime,
    reinject: () => vm.runInContext(bridgeSource, sandbox),
    getState: () => ({
      clicks,
      windowEvents: windowEvents.map((e) => ({
        type: e.type, key: e.key, code: e.code, keyCode: e.keyCode, which: e.which,
        location: e.location,
        shiftKey: e.shiftKey, ctrlKey: e.ctrlKey, altKey: e.altKey, repeat: e.repeat,
      })),
      dispatchedEvents: dispatchedEvents.map((item) => ({
        target: item.target,
        type: item.type,
        clientX: item.event.clientX,
        clientY: item.event.clientY,
        button: item.event.button,
        buttons: item.event.buttons,
        movementX: item.event.movementX,
        movementY: item.event.movementY,
        shiftKey: item.event.shiftKey,
        ctrlKey: item.event.ctrlKey,
        altKey: item.event.altKey,
      })),
      bodyEvents: bodyEvents.map((e) => ({
        type: e.type, deltaY: e.deltaY, clientX: e.clientX, clientY: e.clientY,
        shiftKey: e.shiftKey, ctrlKey: e.ctrlKey, altKey: e.altKey,
      })),
      docEvents: docEvents.map((e) => ({ type: e.type })),
      pastedTexts,
      frameChannelMessages,
      createdCanvasCount: createdCanvases.length,
      canvasDrawCalls: createdCanvases.map((c) => c.drawCalls),
      canvasToDataURLCalls: createdCanvases.map((c) => c.toDataURLCalls),
      sdkCalls,
      pendingTimerCount: scheduledTimers.size,
      spyReads,
      stopGameCalls: (() => {
        const appEl = root.querySelector('#app');
        if (!appEl || !appEl.__vue_app__) return [];
        const c = appEl.__vue_app__.config.globalProperties.$pinia._s.get('client');
        return (c && c.stopGameCalls) || [];
      })(),
    }),
  };
}

const h = createHarness(scenario.config);
const results = [];
for (const step of (scenario.steps || [])) {
  if (step.op === 'call') {
    const fn = h.sandbox.m7cloud[step.method];
    results.push(fn.apply(h.sandbox.m7cloud, step.args || []));
  } else if (step.op === 'advance') {
    h.advanceTime(step.ms);
    results.push({ advanced: step.ms });
  } else if (step.op === 'reinject') {
    const before = h.sandbox.m7cloud;
    h.reinject();
    results.push({ sameRef: h.sandbox.m7cloud === before, version: h.sandbox.m7cloud.version });
  } else if (step.op === 'version') {
    results.push({ version: h.sandbox.m7cloud.version, relativeStats: h.sandbox.m7cloud.relativeStats });
  }
}

process.stdout.write(JSON.stringify({ results, state: h.getState() }));
"""


def _run_node_scenario(config: dict, steps: list[dict]) -> dict:
    if not NODE_BIN:
        pytest.skip("当前环境未安装 node，跳过 Node.js vm 运行时测试")
    payload = json.dumps({"bridgePath": str(BRIDGE_JS_PATH), "config": config, "steps": steps}, ensure_ascii=False)
    proc = subprocess.run(
        [NODE_BIN, "-e", NODE_HARNESS_JS],
        input=payload,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"Node 运行失败 (rc={proc.returncode}):\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    return json.loads(proc.stdout)


def test_document_start_early_injection_and_idempotency():
    out = _run_node_scenario(
        config={"earlyDocumentStart": True},
        steps=[
            {"op": "version"},
            {"op": "call", "method": "probe"},
            {"op": "reinject"},
        ],
    )
    ver, probe, reinject = out["results"]
    assert ver["version"] == "2026.12.1"
    assert ver["relativeStats"] == {"dom": 0, "sdkFallback": 0}
    assert probe["ok"] is True
    assert probe["bridgeVersion"] == "2026.12.1"
    assert probe["entryState"] is None
    assert probe["loggedIn"] is False
    assert probe["passportRect"] is None
    assert reinject["sameRef"] is True
    assert reinject["version"] == "2026.12.1"


def test_probe_signed_in_lobby_wallet_and_zero_privacy_leak():
    out = _run_node_scenario(
        config={
            "viewportWidth": 1920,
            "viewportHeight": 1080,
            "dpr": 1,
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "user-aid wel-card__aid",
                    "text": "通行证ID: 9988776655",
                    "spyAidText": True,
                    "rect": {"left": 1673.28, "top": 815.724, "width": 146.688, "height": 18.036},
                },
                {"tagName": "DIV", "className": "wel-card__content--start", "text": "开始游戏"},
                {"tagName": "DIV", "className": "guide-close-btn__x"},
            ],
            "piniaStores": {
                "login": {
                    "loginComplete": True,
                    "userInfo": {
                        "aid": "SECRET_AID_12345",
                        "nickname": "SecretTrailblazer",
                        "uid": "100012345",
                    },
                    "combo_token": "SECRET_TOKEN_XYZ",
                },
                "common": {
                    "walletInfo": {
                        "free_time": {"free_time": "600"},
                        "coin": {"coin_num": 600},
                        "total_time": 660,
                        "play_card": {"play_card_status": 0},
                    }
                },
            },
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    probe = out["results"][0]
    raw_json = json.dumps(probe, ensure_ascii=False)

    assert probe["ok"] is True
    assert probe["bridgeVersion"] == "2026.12.1"
    assert probe["entryState"] == "signed_in_lobby"
    assert probe["loggedIn"] is True
    assert probe["desktopUa"] is True
    assert probe["viewport"] == {"width": 1920, "height": 1080, "dpr": 1}
    assert probe["wallet"] == {
        "freeMin": 600,
        "paidMin": 60,
        "playCardActive": False,
        "source": "pinia",
    }
    assert probe["dialogs"]["hasGuideClose"] is True
    assert probe["passportRect"] == {"x": 0.8715, "y": 0.7553, "w": 0.0764, "h": 0.0167}

    # 严格零隐私泄露校验
    for secret in (
        "SECRET_AID_12345",
        "SecretTrailblazer",
        "100012345",
        "SECRET_TOKEN_XYZ",
        "9988776655",
        "COOKIE_SECRET",
    ):
        assert secret not in raw_json
    assert out["state"]["spyReads"]["aidTextReads"] == 0
    assert out["state"]["spyReads"]["cookieReads"] == 0


def test_probe_wallet_dom_fallback_and_playcard_store():
    dom_out = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "user-aid wel-card__aid"},
                {"tagName": "DIV", "className": "wel-card__content--start"},
                {"tagName": "DIV", "className": "wallet-item ft", "text": "免费时长 480 分钟"},
                {"tagName": "DIV", "className": "wallet-item coin", "text": "星云币时长 35 分钟"},
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert dom_out["results"][0]["wallet"] == {
        "freeMin": 480,
        "paidMin": 35,
        "playCardActive": False,
        "source": "dom",
    }

    pc_out = _run_node_scenario(
        config={
            "piniaStores": {
                "common": {
                    "walletInfo": {
                        "free_time": {"free_time": 0},
                        "coin": {"coin_num": 0},
                        "play_card": {"play_card_status": 0},
                    }
                },
                "walletPlaycard": {"isPlayCardActive": True},
            }
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert pc_out["results"][0]["wallet"] == {
        "freeMin": 0,
        "paidMin": 0,
        "playCardActive": True,
        "source": "pinia",
    }


def test_probe_login_mobile_queue_loading_and_player_readiness():
    # 未登录 iframe
    login_out = _run_node_scenario(
        config={
            "userAgent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) Mobile Safari/537.36",
            "elements": [{"tagName": "IFRAME", "id": "mihoyo-login-platform-iframe"}],
            "piniaStores": {"login": {"loginComplete": False, "userInfo": {}}},
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    p = login_out["results"][0]
    assert p["entryState"] == "login"
    assert p["loggedIn"] is False
    assert p["desktopUa"] is False

    # 队列选择
    select_out = _run_node_scenario(
        config={"elements": [{"tagName": "DIV", "attrs": {"aria-labelledby": "请选择排队队列"}}]},
        steps=[{"op": "call", "method": "probe"}],
    )
    assert select_out["results"][0]["entryState"] == "select_queue"

    # 排队中（.time-hide__text 与 .single-row .single-row__val）
    q1 = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "waiting-in-queue-box"},
                {"tagName": "DIV", "className": "time-hide__text", "text": " 预估排队时间30分钟以上 "},
            ],
            "piniaStores": {"dispatch": {"isQueuing": True}},
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert q1["results"][0]["entryState"] == "in_queue"
    assert q1["results"][0]["queue"] == {"queuing": True, "waitText": "预估排队时间30分钟以上"}

    q2 = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "waiting-in-queue-box"},
                {
                    "tagName": "DIV",
                    "className": "single-row",
                    "children": [{"tagName": "SPAN", "className": "single-row__val", "text": " 10~20 分钟 "}],
                },
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert q2["results"][0]["queue"] == {"queuing": True, "waitText": "预计等待时间: 10~20分钟"}

    # 加载中优先级高于 game-player
    loading_out = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "game-loading"},
                {"tagName": "DIV", "className": "game-player"},
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert loading_out["results"][0]["entryState"] == "game_loading"

    # <canvas 300x150> 未就绪 vs <canvas 1920x1080> 就绪
    c_unready = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "game-player"},
                {"tagName": "CANVAS", "className": "game-player__video", "width": 300, "height": 150},
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert c_unready["results"][0]["entryState"] == "game_running"
    assert c_unready["results"][0]["player"]["sourceTag"] == "CANVAS"
    assert c_unready["results"][0]["player"]["frameReady"] is False

    c_ready = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "game-player"},
                {"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080},
                {"tagName": "DIV", "className": "game-player__event-layer"},
            ],
            "piniaStores": {
                "client": {"isConnect": True, "isStart": True, "isReady": True, "showGameMenu": False},
                "gameMouse": {
                    "isOutside": False,
                    "isCursorStatusSynced": True,
                    "isCursorLocked": True,
                    "isRemoteCursorLocked": True,
                },
            },
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    pl = c_ready["results"][0]["player"]
    assert pl["frameReady"] is True
    assert pl["pcEventLayer"] is True
    assert pl["connected"] is True
    assert pl["started"] is True
    assert pl["ready"] is True
    assert pl["gameMenu"] is False
    assert pl["pointer"] == {"outside": False, "synced": True, "localLocked": True, "remoteLocked": True}

    # <video readyState=1 vs 4>
    v1 = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "game-player"},
                {
                    "tagName": "VIDEO",
                    "className": "game-player__video",
                    "videoWidth": 1920,
                    "videoHeight": 1080,
                    "readyState": 1,
                    "currentTime": 0,
                },
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert v1["results"][0]["player"]["sourceTag"] == "VIDEO"
    assert v1["results"][0]["player"]["readyState"] == 1
    assert v1["results"][0]["player"]["frameReady"] is False

    v4 = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "game-player"},
                {
                    "tagName": "VIDEO",
                    "className": "game-player__video",
                    "videoWidth": 1920,
                    "videoHeight": 1080,
                    "readyState": 4,
                    "currentTime": 12.5,
                },
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert v4["results"][0]["player"]["readyState"] == 4
    assert v4["results"][0]["player"]["currentTime"] == 12.5
    assert v4["results"][0]["player"]["frameReady"] is True


def test_probe_dialogs_keywords_and_visibility():
    cases = [
        (
            [{"tagName": "DIV", "attrs": {"aria-labelledby": "温馨提示"}, "text": "星云币时长不足，请前往充值"}],
            {},
            {"insufficientTime": True, "disconnected": None, "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "attrs": {"aria-labelledby": "温馨提示"}, "visible": False, "text": "星云币时长不足"}],
            {},
            {"insufficientTime": False, "disconnected": None, "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "className": "el-dialog", "text": "账号在另一处重复登录，连接已断开"}],
            {},
            {"insufficientTime": False, "disconnected": "duplicate_login", "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "attrs": {"role": "dialog"}, "text": "您的会话已经结束，请重新进入"}],
            {},
            {"insufficientTime": False, "disconnected": "session_ended", "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "attrs": {"role": "dialog"}, "text": "长时间未操作，已为您断开连接"}],
            {},
            {"insufficientTime": False, "disconnected": "kicked_idle", "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "attrs": {"role": "dialog"}, "text": "连接中断，请点击退出游戏"}],
            {},
            {"insufficientTime": False, "disconnected": "network", "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "className": "game-player"}],
            {"client": {"isConnect": False, "isStart": True, "disconnectedTime": 1700000000}},
            {"insufficientTime": False, "disconnected": "network", "paidTimeConfirm": False, "browserUnsupported": False},
        ),
        (
            [{"tagName": "DIV", "className": "browser-unsupported", "text": "当前浏览器无法运行云游戏"}],
            {},
            {"insufficientTime": False, "disconnected": None, "paidTimeConfirm": False, "browserUnsupported": True},
        ),
        (
            [{"tagName": "DIV", "attrs": {"role": "dialog"}, "text": "是否使用星云币时长进入游戏"}],
            {},
            {"insufficientTime": False, "disconnected": None, "paidTimeConfirm": True, "browserUnsupported": False},
        ),
        (
            [
                {
                    "tagName": "DIV",
                    "className": "page-modal-shell",
                    "text": "星云币时长不足",
                    "children": [{"tagName": "DIV", "className": "game-player"}],
                }
            ],
            {},
            {"insufficientTime": False, "disconnected": None, "paidTimeConfirm": False, "browserUnsupported": False},
        ),
    ]
    for elements, stores, expected in cases:
        out = _run_node_scenario(
            config={"elements": elements, "piniaStores": stores or None},
            steps=[{"op": "call", "method": "probe"}],
        )
        dialogs = out["results"][0]["dialogs"]
        for key, val in expected.items():
            assert dialogs[key] == val, f"期望 dialogs.{key} == {val}, 实际 {dialogs}"


def test_actions_success_and_explicit_bridge_mismatch():
    # clickEnter 正常（含先关引导）
    ok_enter = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "user-aid wel-card__aid"},
                {"tagName": "DIV", "className": "guide-close-btn__x"},
                {"tagName": "DIV", "className": "wel-card__content--start"},
            ]
        },
        steps=[{"op": "call", "method": "clickEnter", "args": [{"signedInLobbyOnly": True}]}],
    )
    assert ok_enter["results"][0]["ok"] is True
    assert ok_enter["results"][0]["clicked"] is True
    assert ok_enter["results"][0]["guideClosed"] is True
    assert ok_enter["state"]["clicks"] == ["guide-close-btn__x", "wel-card__content--start"]

    # clickEnter(signedInLobbyOnly=True) 在未登录大厅拒绝点击
    unauth_enter = _run_node_scenario(
        config={"elements": [{"tagName": "DIV", "className": "wel-card__content--start"}]},
        steps=[{"op": "call", "method": "clickEnter", "args": [{"signedInLobbyOnly": True}]}],
    )
    assert unauth_enter["results"][0]["ok"] is False
    assert unauth_enter["results"][0]["code"] == "webview_not_logged_in"
    assert unauth_enter["state"]["clicks"] == []

    # clickEnter 缺失开始按钮显式返回 webview_bridge_mismatch
    miss_enter = _run_node_scenario(
        config={"elements": [{"tagName": "DIV", "className": "user-aid wel-card__aid"}]},
        steps=[{"op": "call", "method": "clickEnter", "args": [{"signedInLobbyOnly": True}]}],
    )
    assert miss_enter["results"][0]["ok"] is False
    assert miss_enter["results"][0]["code"] == "webview_bridge_mismatch"
    assert miss_enter["results"][0]["detail"] == "enterStartBtn"
    assert miss_enter["results"][0]["bridgeVersion"] == "2026.12.1"

    # openLogin 正常与缺失
    ok_login = _run_node_scenario(
        config={"elements": [{"tagName": "BUTTON", "className": "welcome-wrapper__btn"}]},
        steps=[{"op": "call", "method": "openLogin"}],
    )
    assert ok_login["results"][0]["ok"] is True
    assert ok_login["results"][0]["clicked"] is True

    miss_login = _run_node_scenario(
        config={"elements": []},
        steps=[{"op": "call", "method": "openLogin"}],
    )
    assert miss_login["results"][0]["ok"] is False
    assert miss_login["results"][0]["code"] == "webview_bridge_mismatch"
    assert miss_login["results"][0]["detail"] == "welcomeBtn"

    # selectQueue 快速/普通/付费不足回退/二次确认弹窗拒点/缺失报错
    queue_elements = [
        {
            "tagName": "DIV",
            "attrs": {"aria-labelledby": "请选择排队队列"},
            "children": [
                {"tagName": "DIV", "id": "fast-q", "className": "coin-prior-choose-item-include-info"},
                {"tagName": "DIV", "id": "normal-q", "className": "coin-prior-choose-item-include-info"},
            ],
        }
    ]
    q_fast = _run_node_scenario(
        config={
            "elements": queue_elements,
            "piniaStores": {"common": {"walletInfo": {"free_time": {"free_time": 600}, "coin": {"coin_num": 60}}}},
        },
        steps=[{"op": "call", "method": "selectQueue", "args": [True]}],
    )
    assert q_fast["results"][0]["ok"] is True
    assert q_fast["results"][0]["queueIndex"] == 0
    assert q_fast["state"]["clicks"] == ["fast-q"]

    q_fallback = _run_node_scenario(
        config={
            "elements": queue_elements,
            "piniaStores": {"common": {"walletInfo": {"free_time": {"free_time": 600}, "coin": {"coin_num": 0}}}},
        },
        steps=[{"op": "call", "method": "selectQueue", "args": [True]}],
    )
    assert q_fallback["results"][0]["ok"] is True
    assert q_fallback["results"][0]["queueIndex"] == 1
    assert q_fallback["results"][0]["fallbackToNormal"] is True
    assert q_fallback["state"]["clicks"] == ["normal-q"]

    q_confirm_decline = _run_node_scenario(
        config={
            "spawnPaidConfirmOnQueueClick": True,
            "elements": [
                {
                    "tagName": "DIV",
                    "attrs": {"aria-labelledby": "请选择排队队列"},
                    "children": [
                        {"tagName": "DIV", "id": "fast-q", "className": "coin-prior-choose-item-include-info"},
                        {
                            "tagName": "DIV",
                            "id": "normal-q",
                            "className": "coin-prior-choose-item-include-info",
                            "onClick": "spawnPaidConfirm",
                        },
                    ],
                }
            ],
        },
        steps=[{"op": "call", "method": "selectQueue", "args": [False]}],
    )
    assert q_confirm_decline["results"][0]["ok"] is False
    assert q_confirm_decline["results"][0]["code"] == "cloud_paid_time_disabled"
    assert q_confirm_decline["results"][0]["declined"] is True
    assert q_confirm_decline["state"]["clicks"] == ["normal-q", "btn-decline"]

    q_miss = _run_node_scenario(
        config={"elements": []},
        steps=[{"op": "call", "method": "selectQueue", "args": [False]}],
    )
    assert q_miss["results"][0]["ok"] is False
    assert q_miss["results"][0]["code"] == "webview_bridge_mismatch"
    assert q_miss["results"][0]["detail"] == "queueSelectDialog"

    # dismissOverlays 关闭引导与普通提示，但绝不误关时长不足或断线弹窗
    dismiss_out = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "guide-close-btn__x"},
                {
                    "tagName": "DIV",
                    "className": "el-dialog",
                    "text": "新手网页提示",
                    "children": [{"tagName": "BUTTON", "className": "btn-ok", "text": "我知道了"}],
                },
                {
                    "tagName": "DIV",
                    "attrs": {"aria-labelledby": "温馨提示"},
                    "text": "星云币时长不足",
                    "children": [{"tagName": "BUTTON", "className": "btn-protected", "text": "我知道了"}],
                },
            ]
        },
        steps=[{"op": "call", "method": "dismissOverlays"}],
    )
    assert dismiss_out["results"][0]["ok"] is True
    assert dismiss_out["results"][0]["dismissed"] == 2
    assert dismiss_out["state"]["clicks"] == ["guide-close-btn__x", "btn-ok"]

    # stopGame 正常与缺失
    ok_stop = _run_node_scenario(
        config={"piniaStores": {"client": {"isConnect": True, "isStart": True, "_hasStopGame": True}}},
        steps=[{"op": "call", "method": "stopGame"}],
    )
    assert ok_stop["results"][0]["ok"] is True
    assert ok_stop["results"][0]["called"] is True
    assert ok_stop["state"]["stopGameCalls"] == [[True, False]]

    miss_stop = _run_node_scenario(
        config={"piniaStores": {"client": {"isConnect": True}}},
        steps=[{"op": "call", "method": "stopGame"}],
    )
    assert miss_stop["results"][0]["ok"] is False
    assert miss_stop["results"][0]["code"] == "webview_bridge_mismatch"
    assert miss_stop["results"][0]["detail"] == "client.stopGame"
    assert miss_stop["results"][0]["message"] == miss_stop["results"][0]["error"]


def test_inputs_key_mouse_drag_wheel_relative_and_release_all():
    game_elements = [
        {
            "tagName": "DIV",
            "className": "game-player",
            "children": [
                {
                    "tagName": "DIV",
                    "className": "game-player__event-layer",
                    "rect": {"left": 100, "top": 50, "x": 100, "y": 50, "width": 960, "height": 540},
                }
            ],
        }
    ]

    # 按键 5s 自动释放 + mouse click/wheel/drag + 缺失事件层报错
    key_mouse_out = _run_node_scenario(
        config={
            "elements": game_elements,
            "piniaStores": {"client": {"isConnect": True, "isStart": True}},
        },
        steps=[
            {"op": "call", "method": "key", "args": ["w", True]},
            {"op": "advance", "ms": 5000},
            {"op": "call", "method": "mouse", "args": ["click", 960, 540]},
            {"op": "call", "method": "mouse", "args": ["wheel", 960, 540, {"deltaY": -120}]},
            {"op": "call", "method": "mouse", "args": ["wheel", 960, 120, {"x": 960, "y": 540, "deltaY": 120}]},
            {"op": "call", "method": "mouse", "args": ["drag", 200, 200, {"endX": 800, "endY": 500, "durationMs": 200, "steps": 4}]},
            {"op": "advance", "ms": 250},
            {"op": "call", "method": "mouse", "args": ["down", 400, 300]},
            {"op": "call", "method": "mouse", "args": ["move", 600, 400]},
            {"op": "advance", "ms": 5000},
        ],
    )
    r_key, _, r_click, r_wheel, r_wheel_host, r_drag, _, r_down, r_move, _ = key_mouse_out["results"]
    assert r_key["ok"] is True and r_key["safetyReleaseMs"] == 5000
    assert [e["type"] for e in key_mouse_out["state"]["windowEvents"]] == ["keydown", "keyup"]
    assert key_mouse_out["state"]["windowEvents"][0]["code"] == "KeyW"

    assert r_click["ok"] is True
    assert r_wheel["ok"] is True and r_wheel["deltaY"] == -120
    assert r_wheel_host["ok"] is True and r_wheel_host["deltaY"] == 120
    assert key_mouse_out["state"]["bodyEvents"] == [
        {"type": "wheel", "deltaY": -120, "clientX": 580, "clientY": 320, "shiftKey": False, "ctrlKey": False, "altKey": False},
        {"type": "wheel", "deltaY": 120, "clientX": 580, "clientY": 320, "shiftKey": False, "ctrlKey": False, "altKey": False},
    ]

    assert r_drag["ok"] is True and r_drag["steps"] == 4
    assert r_down["ok"] is True and r_move["ok"] is True
    drag_events = key_mouse_out["state"]["dispatchedEvents"]
    # 末尾应为 mouse('down') + move 后的 5000ms 自动释放 mouseup（坐标为移动后的 600,400）
    assert drag_events[-1]["type"] == "mouseup"
    assert drag_events[-1]["clientX"] == pytest.approx(100 + 600 * 960 / 1920)
    assert drag_events[-1]["clientY"] == pytest.approx(50 + 400 * 540 / 1080)
    # drag 完成时的 mouseup 也应在历史事件中
    drag_up_events = [
        e for e in drag_events
        if e["type"] == "mouseup"
        and abs(e["clientX"] - (100 + 800 * 960 / 1920)) < 1e-6
        and abs(e["clientY"] - (50 + 500 * 540 / 1080)) < 1e-6
    ]
    assert len(drag_up_events) == 1
    assert key_mouse_out["state"]["pendingTimerCount"] == 0

    # 中途 releaseAll 取消按住的键、拖动与定时器
    rel_out = _run_node_scenario(
        config={
            "elements": game_elements,
            "piniaStores": {"client": {"isConnect": True, "isStart": True}},
        },
        steps=[
            {"op": "call", "method": "key", "args": ["shift", True]},
            {"op": "call", "method": "key", "args": ["a", True]},
            {"op": "call", "method": "mouse", "args": ["drag", 100, 100, {"endX": 900, "endY": 700, "durationMs": 400, "steps": 8}]},
            {"op": "advance", "ms": 100},
            {"op": "call", "method": "releaseAll"},
            {"op": "advance", "ms": 5000},
        ],
    )
    release_res = rel_out["results"][4]
    assert release_res["ok"] is True
    assert release_res["releasedKeys"] == 2
    assert release_res["releasedMouse"] is True
    assert release_res["cancelledDrag"] is True
    assert rel_out["state"]["pendingTimerCount"] == 0
    assert rel_out["state"]["dispatchedEvents"][-1]["type"] == "mouseup"

    # relative DOM 优先路径
    dom_rel = _run_node_scenario(
        config={
            "elements": game_elements,
            "piniaStores": {
                "client": {"isConnect": True, "showGameMenu": False},
                "gameMouse": {"isRemoteCursorLocked": True, "_syncOnLock": True},
            },
        },
        steps=[
            {"op": "call", "method": "relative", "args": [250, -30]},
            {"op": "call", "method": "probe"},
        ],
    )
    r_dom = dom_rel["results"][0]
    assert r_dom["ok"] is True
    assert r_dom["path"] == "dom"
    assert r_dom["relativeStats"] == {"dom": 1, "sdkFallback": 0}
    move_evs = [e for e in dom_rel["state"]["dispatchedEvents"] if e["type"] == "mousemove"]
    assert move_evs[-1]["movementX"] == 250
    assert move_evs[-1]["movementY"] == -30
    assert dom_rel["results"][1]["relativeStats"] == {"dom": 1, "sdkFallback": 0}

    # relative SDK fallback 按 webpack 模块特征搜索（使用非 53638 模块 ID）
    sdk_rel = _run_node_scenario(
        config={
            "elements": game_elements,
            "webpackSdkMode": "custom_id",
            "piniaStores": {
                "client": {"isConnect": True, "showGameMenu": False},
                "gameMouse": {"isRemoteCursorLocked": True, "isCursorStatusSynced": False, "isCursorLocked": False},
            },
        },
        steps=[{"op": "call", "method": "relative", "args": [120, 15]}],
    )
    r_sdk = sdk_rel["results"][0]
    assert r_sdk["ok"] is True
    assert r_sdk["path"] == "sdk_fallback"
    assert r_sdk["relativeStats"] == {"dom": 0, "sdkFallback": 1}
    assert sdk_rel["state"]["sdkCalls"] == [{"pos": {"x": 0.5, "y": 0.5}, "delta": {"x": 120, "y": 15}}]

    # relative SDK 特征缺失时显式报错 webview_bridge_mismatch
    sdk_miss = _run_node_scenario(
        config={
            "elements": game_elements,
            "webpackSdkMode": "empty",
            "piniaStores": {
                "client": {"isConnect": True, "showGameMenu": False},
                "gameMouse": {"isRemoteCursorLocked": True, "isCursorStatusSynced": False},
            },
        },
        steps=[{"op": "call", "method": "relative", "args": [120, 0]}],
    )
    assert sdk_miss["results"][0]["ok"] is False
    assert sdk_miss["results"][0]["code"] == "webview_bridge_mismatch"
    assert sdk_miss["results"][0]["detail"] == "sdk_relative_mouse"

    # 事件层缺失时 mouse/key 显式报 webview_bridge_mismatch
    no_layer = _run_node_scenario(
        config={"elements": []},
        steps=[
            {"op": "call", "method": "mouse", "args": ["click", 100, 100]},
            {"op": "call", "method": "key", "args": ["w", True]},
        ],
    )
    for res in no_layer["results"]:
        assert res["ok"] is False
        assert res["code"] == "webview_bridge_mismatch"
        assert res["detail"] == "gameEventLayer"

    # 异步 drag 定时器回调中发生异常时应自动清理拖拽与鼠标状态，不遗留悬挂定时器
    drag_err = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "game-player",
                    "children": [
                        {
                            "tagName": "DIV",
                            "className": "game-player__event-layer",
                            "rect": {"left": 0, "top": 0, "x": 0, "y": 0, "width": 1920, "height": 1080},
                            "throwAfterDispatches": 3,
                        }
                    ],
                }
            ],
            "piniaStores": {"client": {"isConnect": True, "isStart": True}},
        },
        steps=[
            {"op": "call", "method": "mouse", "args": ["drag", 100, 100, {"endX": 800, "endY": 500, "durationMs": 200, "steps": 4}]},
            {"op": "advance", "ms": 250},
            {"op": "call", "method": "releaseAll"},
        ],
    )
    assert drag_err["results"][0]["ok"] is True
    assert drag_err["state"]["pendingTimerCount"] == 0
    assert drag_err["results"][2]["ok"] is True
    assert drag_err["results"][2]["releasedMouse"] is False
    assert drag_err["results"][2]["cancelledDrag"] is False


def test_capture_frame_rgba_arraybuffer_jpeg_and_error_paths():
    # RGBA ArrayBuffer（带 subview byteOffset slice 校验 + 离屏 Canvas 复用）
    rgba_out = _run_node_scenario(
        config={
            "subviewImageData": True,
            "elements": [
                {"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080},
            ],
        },
        steps=[
            {"op": "call", "method": "captureFrame", "args": [101, "auto", 92, [0, 0, 1, 1], True]},
            {"op": "call", "method": "captureFrame", "args": [102, "auto", 92, [0.25, 0.25, 0.5, 0.5], True]},
        ],
    )
    r1, r2 = rgba_out["results"]
    assert r1 == {"ok": True, "dispatched": True, "reqId": 101, "format": "rgba", "bridgeVersion": "2026.12.1"}
    assert r2 == {"ok": True, "dispatched": True, "reqId": 102, "format": "rgba", "bridgeVersion": "2026.12.1"}
    assert rgba_out["state"]["createdCanvasCount"] == 1

    msgs = rgba_out["state"]["frameChannelMessages"]
    assert len(msgs) == 4
    meta1 = json.loads(msgs[0]["data"])
    assert meta1["reqId"] == 101 and meta1["ok"] is True and meta1["format"] == "rgba"
    assert meta1["width"] == 1920 and meta1["height"] == 1080 and meta1["frameSeq"] == 1
    assert meta1["bridgeVersion"] == "2026.12.1"
    assert msgs[1]["type"] == "arraybuffer"
    assert msgs[1]["byteLength"] == 1920 * 1080 * 4
    assert msgs[1]["first4"] == [11, 22, 33, 255]

    meta2 = json.loads(msgs[2]["data"])
    assert meta2["reqId"] == 102 and meta2["width"] == 960 and meta2["height"] == 540 and meta2["frameSeq"] == 2
    assert msgs[3]["byteLength"] == 960 * 540 * 4
    assert rgba_out["state"]["canvasDrawCalls"][0][1] == [480, 270, 960, 540, 0, 0, 960, 540]

    # JPEG 字符串通道（useArrayBuffer=False）与 PNG
    enc_out = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080},
            ],
        },
        steps=[
            {"op": "call", "method": "captureFrame", "args": [201, "auto", 92, [0, 0, 1, 1], False]},
            {"op": "call", "method": "captureFrame", "args": [202, "png", 100, [0, 0, 1, 1], False]},
            {"op": "call", "method": "captureFrame", "args": [203, "jpeg", 1, [0, 0, 1, 1], False]},
            {"op": "call", "method": "captureFrame", "args": [204, "jpeg", 0.85, [0, 0, 1, 1], False]},
        ],
    )
    assert enc_out["results"][0]["format"] == "jpeg"
    assert enc_out["results"][1]["format"] == "png"
    assert enc_out["results"][2]["format"] == "jpeg"
    assert enc_out["results"][3]["format"] == "jpeg"
    assert enc_out["state"]["createdCanvasCount"] == 1
    enc_msgs = enc_out["state"]["frameChannelMessages"]
    jpeg_payload = json.loads(enc_msgs[0]["data"])
    assert jpeg_payload["reqId"] == 201 and jpeg_payload["ok"] is True and jpeg_payload["format"] == "jpeg"
    assert jpeg_payload["dataUrl"] == "data:image/jpeg;base64,AAAA"
    assert jpeg_payload["bridgeVersion"] == "2026.12.1"
    assert enc_out["state"]["canvasToDataURLCalls"][0][0] == {"mime": "image/jpeg", "quality": 0.92}
    assert enc_out["state"]["canvasToDataURLCalls"][0][2] == {"mime": "image/jpeg", "quality": 1}
    assert enc_out["state"]["canvasToDataURLCalls"][0][3] == {"mime": "image/jpeg", "quality": 0.85}

    png_payload = json.loads(enc_msgs[1]["data"])
    assert png_payload["format"] == "png" and png_payload["dataUrl"] == "data:image/png;base64,AAAA"

    # 错误回传：<canvas 300x150> / <video readyState=1> / drawImage 异常 / 缺通道
    err_300 = _run_node_scenario(
        config={"elements": [{"tagName": "CANVAS", "className": "game-player__video", "width": 300, "height": 150}]},
        steps=[{"op": "call", "method": "captureFrame", "args": [301, "auto", 92, [0, 0, 1, 1], True]}],
    )
    assert err_300["results"][0]["ok"] is False and err_300["results"][0]["code"] == "webview_no_frame"
    err_300_msg = json.loads(err_300["state"]["frameChannelMessages"][0]["data"])
    assert err_300_msg["reqId"] == 301 and err_300_msg["ok"] is False and err_300_msg["errorCode"] == "webview_no_frame"

    err_vid = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "VIDEO",
                    "className": "game-player__video",
                    "videoWidth": 1920,
                    "videoHeight": 1080,
                    "readyState": 1,
                }
            ]
        },
        steps=[{"op": "call", "method": "captureFrame", "args": [302, "auto", 92, [0, 0, 1, 1], False]}],
    )
    assert err_vid["results"][0]["ok"] is False and err_vid["results"][0]["code"] == "webview_no_frame"

    err_sec = _run_node_scenario(
        config={
            "throwOnGetImageData": True,
            "elements": [{"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080}],
        },
        steps=[{"op": "call", "method": "captureFrame", "args": [303, "rgba", 92, [0, 0, 1, 1], True]}],
    )
    assert err_sec["results"][0]["ok"] is False and err_sec["results"][0]["code"] == "webview_frame_failed"
    err_sec_msg = json.loads(err_sec["state"]["frameChannelMessages"][0]["data"])
    assert err_sec_msg["errorCode"] == "webview_frame_failed" and "getImageData blocked" in err_sec_msg["error"]

    err_chan = _run_node_scenario(
        config={
            "noFrameChannel": True,
            "elements": [{"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080}],
        },
        steps=[{"op": "call", "method": "captureFrame", "args": [304, "auto", 92, [0, 0, 1, 1], True]}],
    )
    assert err_chan["results"][0]["ok"] is False
    assert err_chan["results"][0]["code"] == "webview_frame_failed"
    assert err_chan["results"][0]["bridgeVersion"] == "2026.12.1"

    # 显式请求 rgba 但 useArrayBuffer=False（旧版 WebView 82~113）立即返回错误且不发送 ArrayBuffer
    err_no_ab = _run_node_scenario(
        config={
            "elements": [{"tagName": "CANVAS", "className": "game-player__video", "width": 1920, "height": 1080}],
        },
        steps=[{"op": "call", "method": "captureFrame", "args": [305, "rgba", 92, [0, 0, 1, 1], False]}],
    )
    assert err_no_ab["results"][0]["ok"] is False
    assert err_no_ab["results"][0]["code"] == "webview_frame_failed"
    assert err_no_ab["results"][0]["detail"] == "array_buffer_unsupported"
    assert err_no_ab["results"][0]["bridgeVersion"] == "2026.12.1"
    assert len(err_no_ab["state"]["frameChannelMessages"]) == 1
    assert err_no_ab["state"]["frameChannelMessages"][0]["type"] == "string"
    err_no_ab_msg = json.loads(err_no_ab["state"]["frameChannelMessages"][0]["data"])
    assert err_no_ab_msg["reqId"] == 305
    assert err_no_ab_msg["ok"] is False
    assert err_no_ab_msg["errorCode"] == "webview_frame_failed"
    assert err_no_ab_msg["detail"] == "array_buffer_unsupported"


def test_dismiss_overlays_handles_setting_guide_steps_and_user_agreement():
    out = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "game-player",
                    "children": [
                        {
                            "tagName": "DIV",
                            "className": "game-menu-setting-guide",
                            "children": [
                                {
                                    "tagName": "DIV",
                                    "id": "step1-btn",
                                    "className": "game-menu-setting-guide__step-btn",
                                    "text": "下一步（1/3）",
                                    "visible": False,
                                },
                                {
                                    "tagName": "DIV",
                                    "id": "step2-btn",
                                    "className": "game-menu-setting-guide__step-btn",
                                    "text": "下一步（2/3）",
                                    "visible": True,
                                },
                            ],
                        }
                    ],
                },
                {
                    "tagName": "DIV",
                    "className": "van-dialog",
                    "text": "用户协议和隐私政策提示",
                    "children": [
                        {"tagName": "BUTTON", "id": "agree-cancel", "className": "van-button van-dialog__cancel", "text": "拒绝"},
                        {"tagName": "BUTTON", "id": "agree-confirm", "className": "van-button van-dialog__confirm", "text": "接受"},
                    ],
                },
                {
                    "tagName": "DIV",
                    "className": "van-dialog",
                    "text": "是否使用星云币时长进入游戏？",
                    "children": [
                        {"tagName": "BUTTON", "id": "paid-confirm", "className": "van-button van-dialog__confirm", "text": "接受"},
                    ],
                },
            ]
        },
        steps=[
            {"op": "call", "method": "probe"},
            {"op": "call", "method": "dismissOverlays"},
        ],
    )
    probe, dismissed = out["results"]
    assert probe["dialogs"]["hasGuideClose"] is True
    assert dismissed["ok"] is True
    assert dismissed["dismissed"] == 2
    assert "setting_guide_step" in dismissed["actions"]
    assert "agreement_accept" in dismissed["actions"]
    # 受保护的付费时长确认弹窗与隐藏步骤绝不会被误点
    assert out["state"]["clicks"] == ["step2-btn", "agree-confirm"]


def test_probe_detects_render_failed_compatible_mode_dialog_and_pinia_flag():
    # 1. 未开启兼容模式时弹出的兼容模式引导弹窗 -> compatible_mode_prompt + compatibleModePrompt=True，且不受 dismissOverlays 误点
    dlg_out = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "van-dialog clg-dialog",
                    "text": "提示 加载失败，开拓者可以尝试开启兼容模式后重新启动游戏 立即切换",
                    "children": [
                        {"tagName": "BUTTON", "id": "switch-compat", "className": "van-dialog__confirm", "text": "立即切换"},
                    ],
                }
            ]
        },
        steps=[
            {"op": "call", "method": "probe"},
            {"op": "call", "method": "dismissOverlays"},
        ],
    )
    probe, dismissed = dlg_out["results"]
    assert probe["dialogs"]["disconnected"] == "compatible_mode_prompt"
    assert probe["dialogs"]["compatibleModePrompt"] is True
    assert dismissed["dismissed"] == 0
    assert dlg_out["state"]["clicks"] == []

    # 2. 已开启兼容模式后仍触发的「换浏览器/下载客户端」加载失败弹窗 -> render_failed，compatibleModePrompt=False
    dl_out = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "van-dialog clg-dialog",
                    "text": "提示 加载失败，开拓者可以尝试切换其他浏览器或下载《云•星穹铁道》移动端体验游戏 退出游戏",
                    "children": [
                        {"tagName": "BUTTON", "id": "exit-game", "className": "van-dialog__cancel", "text": "退出游戏"},
                    ],
                }
            ]
        },
        steps=[
            {"op": "call", "method": "probe"},
            {"op": "call", "method": "dismissOverlays"},
        ],
    )
    dl_probe, dl_dismissed = dl_out["results"]
    assert dl_probe["dialogs"]["disconnected"] == "render_failed"
    assert dl_probe["dialogs"]["compatibleModePrompt"] is False
    assert dl_dismissed["dismissed"] == 0

    # 3. client.isRenderFailHandled=true 时结合 settings/compatibleModeSwitch.current 区分
    flag_compat_off = _run_node_scenario(
        config={
            "elements": [{"tagName": "DIV", "className": "game-player"}],
            "piniaStores": {
                "client": {"isConnect": True, "isStart": True, "isRenderFailHandled": True},
                "settings/compatibleModeSwitch": {"current": False},
            },
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert flag_compat_off["results"][0]["dialogs"]["disconnected"] == "compatible_mode_prompt"
    assert flag_compat_off["results"][0]["dialogs"]["compatibleModePrompt"] is True

    flag_out = _run_node_scenario(
        config={
            "elements": [{"tagName": "DIV", "className": "game-player"}],
            "piniaStores": {
                "client": {"isConnect": True, "isStart": True, "isRenderFailHandled": True},
                "settings/compatibleModeSwitch": {"current": True},
            },
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert flag_out["results"][0]["dialogs"]["disconnected"] == "render_failed"
    assert flag_out["results"][0]["dialogs"]["compatibleModePrompt"] is False


def test_apply_stream_settings_updates_pinia_store_and_local_storage():
    """bridge.applyStreamSettings 通过 Pinia update() 同步写入内存状态与 localStorage，避免被 settings.init() 重置。"""
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

const storageMap = new Map();
const localStorage = {
  getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
  setItem: (k, v) => { storageMap.set(k, String(v)); },
};

// 模拟官方 VueUse useStorage({ listenToStorageChanges: false }) + Pinia settings/* store
const memSettings = {};
function makeSettingStore(key, defaultVal) {
  const s = {
    current: defaultVal,
    updateCalls: [],
    async update(val) {
      this.updateCalls.push(val);
      memSettings[key] = val;
      this.current = val;
      localStorage.setItem('clgm_web_app_settings_hkrpg_cn', JSON.stringify(memSettings));
    },
    init() {
      this.current = memSettings[key] !== undefined ? memSettings[key] : defaultVal;
    },
  };
  return s;
}

const cs = makeSettingStore('compatibleModeSwitch', false);
const fsStore = makeSettingStore('fpsSetting', 60);
const gs = makeSettingStore('showGameMenuSettingGuide', true);
const stores = new Map([
  ['settings/compatibleModeSwitch', cs],
  ['settings/fpsSetting', fsStore],
  ['settings/showGameMenuSettingGuide', gs],
  ['connectV2', { videoCoding: { get codeType() { return cs.current ? 'ForceH264' : 'WrappedH265'; } } }],
]);

const appEl = {
  __vue_app__: { config: { globalProperties: { $pinia: { _s: stores } } } },
};
const sandbox = {
  window: { localStorage },
  document: { querySelector: (sel) => (sel === '#app' ? appEl : null) },
  performance: { now: () => 1000 },
  Map, Set, Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date,
  setTimeout, clearTimeout,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.runInNewContext(src, sandbox);

const r1 = sandbox.window.m7cloud.applyStreamSettings({ compatibleMode: true, fps: 30, hideSettingGuide: true });
// 模拟官方页面后续触发 settings.init()，验证不会被重置回 false / true
cs.init();
fsStore.init();
gs.init();
const afterInit = { compat: cs.current, fps: fsStore.current, guide: gs.current };

// 关闭兼容模式时应同步切回 false / WrappedH265
const r2 = sandbox.window.m7cloud.applyStreamSettings({ compatibleMode: false, fps: 30, hideSettingGuide: true });
cs.init();
const afterDisable = { compat: cs.current, ls: JSON.parse(localStorage.getItem('clgm_web_app_settings_hkrpg_cn')) };

// store 不存在时返回 appliedViaStore=false, storageChanged=true
stores.clear();
const r3 = sandbox.window.m7cloud.applyStreamSettings({ compatibleMode: true, fps: 30, hideSettingGuide: true });

process.stdout.write(JSON.stringify({ r1, afterInit, r2, afterDisable, r3 }));
"""
    proc = subprocess.run(
        [NODE_BIN, "-e", script, str(BRIDGE_JS_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["r1"]["ok"] is True
    assert out["r1"]["appliedViaStore"] is True
    assert out["r1"]["compatibleMode"] is True
    assert out["r1"]["codeType"] == "ForceH264"
    assert out["afterInit"] == {"compat": True, "fps": 30, "guide": False}

    assert out["r2"]["ok"] is True
    assert out["r2"]["appliedViaStore"] is True
    assert out["r2"]["compatibleMode"] is False
    assert out["r2"]["codeType"] == "WrappedH265"
    assert out["afterDisable"]["compat"] is False
    assert out["afterDisable"]["ls"]["compatibleModeSwitch"] is False

    assert out["r3"]["ok"] is True
    assert out["r3"]["appliedViaStore"] is False
    assert out["r3"]["storageChanged"] is True


def test_apply_stream_settings_locks_game_lang_and_prewrites_at_document_start():
    """非简中系统下同步将 settings/gameLang 与 localStorage 锁定为 zh-CN，且仅在 document-start 预写。"""
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

function runCase(opts) {
  const storageMap = new Map(opts.initialStorage || []);
  const localStorage = {
    getItem: (k) => (storageMap.has(k) ? storageMap.get(k) : null),
    setItem: (k, v) => { storageMap.set(k, String(v)); },
  };
  const memSettings = Object.assign({}, opts.initialMem || {});
  function makeSettingStore(key, defaultVal) {
    return {
      current: defaultVal,
      updateCalls: [],
      async update(val) {
        this.updateCalls.push(val);
        memSettings[key] = val;
        this.current = val;
        localStorage.setItem('clgm_web_app_settings_hkrpg_cn', JSON.stringify(memSettings));
      },
      init() {
        this.current = memSettings[key] !== undefined ? memSettings[key] : defaultVal;
      },
    };
  }
  const stores = new Map();
  const cs = opts.withCompat === false ? null : makeSettingStore('compatibleModeSwitch', false);
  const gl = opts.withGameLang === false ? null : makeSettingStore('gameLang', 'zh-TW');
  if (cs) stores.set('settings/compatibleModeSwitch', cs);
  if (gl) stores.set('settings/gameLang', gl);
  const appEl = { __vue_app__: { config: { globalProperties: { $pinia: { _s: stores } } } } };
  const sandbox = {
    window: { localStorage, location: opts.location || { hostname: 'sr.mihoyo.com' } },
    document: {
      readyState: opts.readyState || 'complete',
      querySelector: (sel) => (sel === '#app' ? appEl : null),
    },
    performance: { now: () => 1000 },
    Map, Set, Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date,
    setTimeout, clearTimeout,
  };
  sandbox.window.window = sandbox.window;
  sandbox.window.document = sandbox.document;
  vm.runInNewContext(src, sandbox);

  const afterLoadLs = localStorage.getItem('clgm_web_app_settings_hkrpg_cn');
  const res = opts.callApply === false
    ? null
    : sandbox.window.m7cloud.applyStreamSettings({
        compatibleMode: true,
        fps: 30,
        hideSettingGuide: true,
        gameLang: 'zh-CN',
      });
  if (gl) gl.init();
  return {
    afterLoadLs: afterLoadLs ? JSON.parse(afterLoadLs) : null,
    res,
    gameLangAfterInit: gl ? gl.current : null,
    finalLs: localStorage.getItem('clgm_web_app_settings_hkrpg_cn')
      ? JSON.parse(localStorage.getItem('clgm_web_app_settings_hkrpg_cn'))
      : null,
  };
}

// 1. 繁体系统下 settings/gameLang 初始为 zh-TW，applyStreamSettings 应同步改回 zh-CN 且 init() 不重置
const c1 = runCase({ readyState: 'complete' });
// 2. settings/gameLang 尚未挂载时，即便 compatibleModeSwitch 已挂载，appliedViaStore 也应为 false 以触发重载
const c2 = runCase({
  readyState: 'complete',
  withGameLang: false,
  initialStorage: [['clgm_web_app_settings_hkrpg_cn', JSON.stringify({ gameLang: 'zh-TW' })]],
});
// 3. document-start（readyState=loading）注入时，Vue 启动前即把旧 zh-TW 预写为 zh-CN
const c3 = runCase({
  readyState: 'loading',
  callApply: false,
  initialStorage: [['clgm_web_app_settings_hkrpg_cn', JSON.stringify({ gameLang: 'zh-TW', fpsSetting: 60 })]],
});
// 4. onPageFinished（readyState=complete）注入时不提前改写 localStorage，避免掩盖 storageChanged
const c4 = runCase({
  readyState: 'complete',
  withCompat: false,
  withGameLang: false,
  initialStorage: [['clgm_web_app_settings_hkrpg_cn', JSON.stringify({ compatibleModeSwitch: true, fpsSetting: 30, showGameMenuSettingGuide: false, showGameMenuSettingGuideMigratedFromUseConfig: true, gameLang: 'zh-TW' })]],
});

process.stdout.write(JSON.stringify({ c1, c2, c3, c4 }));
"""
    proc = subprocess.run(
        [NODE_BIN, "-e", script, str(BRIDGE_JS_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)

    assert out["c1"]["res"]["ok"] is True
    assert out["c1"]["res"]["appliedViaStore"] is True
    assert out["c1"]["res"]["gameLang"] == "zh-CN"
    assert out["c1"]["gameLangAfterInit"] == "zh-CN"
    assert out["c1"]["finalLs"]["gameLang"] == "zh-CN"

    assert out["c2"]["res"]["ok"] is True
    assert out["c2"]["res"]["appliedViaStore"] is False
    assert out["c2"]["res"]["storageChanged"] is True
    assert out["c2"]["finalLs"]["gameLang"] == "zh-CN"

    assert out["c3"]["afterLoadLs"]["gameLang"] == "zh-CN"
    assert out["c3"]["afterLoadLs"]["fpsSetting"] == 60

    assert out["c4"]["afterLoadLs"]["gameLang"] == "zh-TW"
    assert out["c4"]["res"]["appliedViaStore"] is False
    assert out["c4"]["res"]["storageChanged"] is True
    assert out["c4"]["finalLs"]["gameLang"] == "zh-CN"


def test_set_clipboard_hooks_read_text_and_dispatches_paste():
    """bridge.setClipboard 同时覆写 navigator.clipboard.readText 并派发 paste 事件以适配云游戏粘贴。"""
    # 1. 有 navigator.clipboard（即使原 readText 拒绝权限）也应通过 readText hook 返回文本并派发 paste
    ok_out = _run_node_scenario(
        config={
            "pasteListener": True,
            "piniaStores": {"client": {"showGameMenu": False}},
        },
        steps=[{"op": "call", "method": "setClipboard", "args": ["SR8888\r\n"]}],
    )
    res = ok_out["results"][0]
    assert res["ok"] is True
    assert res["hooked"] is True
    assert res["method"] == "clipboard_read_hook"
    assert res["readByPage"] is True
    assert ok_out["state"]["pastedTexts"] == ["SR8888"]

    # 2. 验证 navigator.clipboard.readText() 确实能读回刚写入的文本，并在 stopGame 后清空
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');
const docEvents = [];
const sandbox = {
  window: null,
  navigator: {
    clipboard: {
      readText: () => Promise.reject(new Error('NotAllowedError')),
      writeText: () => Promise.resolve(),
    },
  },
  document: {
    querySelector: () => null,
    querySelectorAll: () => [],
    dispatchEvent: (e) => { docEvents.push(e); return true; },
  },
  Event: class { constructor(t) { this.type = t; } },
  Promise,
  Map,
  Date,
  Math,
  Number,
  String,
  Object,
  Array,
  Error,
  setTimeout,
  clearTimeout,
};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(src, sandbox);
(async () => {
  const r = sandbox.m7cloud.setClipboard('IFYOUAREREADINGTHIS\n');
  const read1 = await sandbox.navigator.clipboard.readText();
  sandbox.m7cloud.setClipboard('SR8888');
  const read2 = await sandbox.navigator.clipboard.readText();
  process.stdout.write(JSON.stringify({ r, read1, read2, pasteCount: docEvents.filter(e => e.type === 'paste').length }));
})();
"""
    proc = subprocess.run(
        [NODE_BIN, "-e", script, str(BRIDGE_JS_PATH)],
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=10,
        check=True,
    )
    data = json.loads(proc.stdout)
    assert data["r"]["ok"] is True and data["r"]["hooked"] is True
    assert data["read1"] == "IFYOUAREREADINGTHIS"
    assert data["read2"] == "SR8888"
    assert data["pasteCount"] == 2

    # 3. 空串直接拒绝
    empty_out = _run_node_scenario(
        config={"pasteListener": True},
        steps=[{"op": "call", "method": "setClipboard", "args": ["\r\n"]}],
    )
    assert empty_out["results"][0]["ok"] is False
    assert empty_out["results"][0]["code"] == "invalid_argument"


CAPABILITY_HTML_PATH = Path(__file__).resolve().parents[2] / "Android" / "app" / "src" / "main" / "assets" / "webcloud" / "capability_check.html"


def _extract_capability_script() -> str:
    html = CAPABILITY_HTML_PATH.read_text(encoding="utf-8")
    m = re.search(r"<script>([\s\S]*?)</script>", html)
    assert m is not None, "capability_check.html 必须包含内联 <script>"
    return m.group(1)


def _run_capability_probe_scenario(scenario: dict) -> dict:
    script = _extract_capability_script()
    harness = r"""
const vm = require('vm');
const scenario = JSON.parse(process.argv[1]);
const scriptSource = process.argv[2];

let posted = null;
let peersClosed = 0;

function makeCanvas() {
  return {
    width: 0,
    height: 0,
    getContext(kind) {
      if (kind !== '2d') return null;
      if (scenario.canvasThrows) throw new Error('SecurityError');
      if (scenario.noCanvas2d) return null;
      return {
        fillStyle: '',
        fillRect() {},
        getImageData() {
          if (scenario.badCanvasPixel) return { data: new Uint8ClampedArray([0, 0, 0, 255]) };
          return { data: new Uint8ClampedArray([18, 52, 86, 255]) };
        },
      };
    },
    toDataURL(mime) {
      if (scenario.badDataUrl) return 'data:,';
      return 'data:' + mime + ';base64,AAAA';
    },
  };
}

class FakeDataChannel {
  constructor(peer) {
    this._peer = peer;
    this.onopen = null;
    this.onmessage = null;
    this.onerror = null;
  }
  send(msg) {
    if (this._remote && typeof this._remote.onmessage === 'function') {
      setTimeout(() => this._remote.onmessage({ data: msg }), 1);
    }
  }
  close() {}
}

class FakeRTCPeerConnection {
  constructor(cfg) {
    this._cfg = cfg || {};
    this.onicecandidate = null;
    this.ondatachannel = null;
    this._dc = null;
  }
  addTransceiver(kind, opts) {
    if (scenario.noAddTransceiver) throw new Error('not supported');
    this._transceiver = { kind, opts };
  }
  createDataChannel(label) {
    if (scenario.dcError) throw new Error('dc_unsupported');
    this._dc = new FakeDataChannel(this);
    return this._dc;
  }
  async createOffer() {
    if (this._transceiver) {
      const sdp = scenario.noH264
        ? 'v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\na=rtpmap:96 VP8/90000\r\n'
        : 'v=0\r\nm=video 9 UDP/TLS/RTP/SAVPF 96 97\r\na=rtpmap:96 H264/90000\r\na=rtpmap:97 H265/90000\r\n';
      return { type: 'offer', sdp };
    }
    return { type: 'offer', sdp: 'v=0\r\nm=application 9 DTLS/SCTP 5000\r\n' };
  }
  async createAnswer() {
    return { type: 'answer', sdp: 'v=0\r\nm=application 9 DTLS/SCTP 5000\r\n' };
  }
  async setLocalDescription(desc) {
    this._local = desc;
    if (desc && desc.type === 'offer' && this._dc && !scenario.dcTimeout) {
      this._peerOfferReady = true;
    }
  }
  async setRemoteDescription(desc) {
    this._remoteDesc = desc;
    if (desc && desc.type === 'answer' && this._dc && !scenario.dcTimeout) {
      const remoteCh = new FakeDataChannel(null);
      this._dc._remote = remoteCh;
      setTimeout(() => {
        if (FakeRTCPeerConnection._lastCallee && typeof FakeRTCPeerConnection._lastCallee.ondatachannel === 'function') {
          FakeRTCPeerConnection._lastCallee.ondatachannel({ channel: remoteCh });
        }
        if (typeof this._dc.onopen === 'function') this._dc.onopen();
      }, 2);
    }
    if (desc && desc.type === 'offer') {
      FakeRTCPeerConnection._lastCallee = this;
    }
  }
  async addIceCandidate() {}
  close() {
    peersClosed += 1;
  }
}

if (scenario.noAddTransceiver) {
  delete FakeRTCPeerConnection.prototype.addTransceiver;
}

const sandbox = {
  console,
  Date,
  Math,
  JSON,
  Promise,
  Proxy,
  Symbol,
  WeakMap,
  setTimeout: (fn, ms) => setTimeout(fn, scenario.dcTimeout ? (ms === 2500 ? 25 : Math.min(ms, 200)) : ms),
  clearTimeout,
  document: {
    createElement(tag) {
      if (tag === 'canvas') return makeCanvas();
      return {};
    },
  },
  navigator: scenario.userAgent ? { userAgent: scenario.userAgent } : undefined,
  WebSocket: scenario.noWebSocket ? undefined : function WebSocket() {},
  RTCPeerConnection: scenario.noWebRTC ? undefined : FakeRTCPeerConnection,
  RTCDataChannel: scenario.noWebRTC ? undefined : FakeDataChannel,
  MediaStreamTrack: scenario.noMediaStreamTrack ? undefined : function MediaStreamTrack() {},
  VideoDecoder: scenario.noVideoDecoder ? undefined : function VideoDecoder() {},
  RTCRtpReceiver: { prototype: { createEncodedStreams() {} } },
};
sandbox.window = sandbox;
sandbox.m7capChannel = {
  postMessage(str) {
    posted = JSON.parse(str);
  },
};

vm.runInNewContext(scriptSource, sandbox);

function waitDone(tries) {
  if (posted !== null || tries <= 0) {
    process.stdout.write(JSON.stringify({ posted, peersClosed }));
    process.exit(0);
  }
  setTimeout(() => waitDone(tries - 1), 10);
}
waitDone(80);
"""
    proc = subprocess.run(
        ["node", "-e", harness, json.dumps(scenario), script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=10,
    )
    return json.loads(proc.stdout)


def test_capability_check_html_syntax_and_all_probe_branches():
    script = _extract_capability_script()
    # 严禁引入现代运算符（?. / ?? / ||=），保证旧版 Chromium WebView 也能完整回报缺失项。
    assert "?." not in script
    assert "??" not in script
    assert "||=" not in script
    assert "=>" not in script

    # 1. 全量支持场景（同时透传 navigator.userAgent 供厂商包解析真实 Chromium 主版本）
    honor_ua = "Mozilla/5.0 (Linux; Android 14; PGT-AN10; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/116.0.5845.163 Mobile Safari/537.36"
    ok_res = _run_capability_probe_scenario({"userAgent": honor_ua})
    p = ok_res["posted"]
    assert p is not None and p["ok"] is True
    assert p["userAgent"] == honor_ua
    assert p["proxy"] is True
    assert p["webSocket"] is True
    assert p["rtcPeerConnection"] is True
    assert p["rtcDataChannel"] is True
    assert p["mediaStreamTrack"] is True
    assert p["addTransceiver"] is True
    assert p["h264Sdp"] is True
    assert p["h265Sdp"] is True
    assert p["dataChannelLoopback"] == "ok"
    assert p["canvas2d"] is True
    assert ok_res["peersClosed"] == 3  # 1 个 H264 探测 PC + 2 个 DataChannel 环回 PC 均已释放

    # 2. 缺 H.264 解码器
    no_h264 = _run_capability_probe_scenario({"noH264": True})["posted"]
    assert no_h264["addTransceiver"] is True
    assert no_h264["h264Sdp"] is False
    assert no_h264["h264Error"] == "no_h264_in_sdp"

    # 3. 缺 addTransceiver（旧内核）
    no_tr = _run_capability_probe_scenario({"noAddTransceiver": True})["posted"]
    assert no_tr["addTransceiver"] is False
    assert no_tr["h264Sdp"] is False

    # 4. Canvas 2D SecurityError
    bad_canvas = _run_capability_probe_scenario({"canvasThrows": True})["posted"]
    assert bad_canvas["canvas2d"] is False
    assert "SecurityError" in bad_canvas["canvasError"]

    # 5. DataChannel 环回超时 -> 返回 timeout（供 Kotlin 判 INDETERMINATE）
    dc_timeout = _run_capability_probe_scenario({"dcTimeout": True})["posted"]
    assert dc_timeout["dataChannelLoopback"] == "timeout"
    assert dc_timeout["h264Sdp"] is True


def test_probe_detects_lobby_network_error_modal_as_disconnected():
    out = _run_node_scenario(
        config={
            "elements": [
                {"tagName": "DIV", "className": "user-aid wel-card__aid"},
                {"tagName": "DIV", "className": "wel-card__content--start", "text": "进入游戏"},
                {
                    "tagName": "DIV",
                    "className": "mihoyo-dialog",
                    "attrs": {"role": "dialog"},
                    "text": "网络错误 当前网络异常,请稍后重试 好的",
                },
            ]
        },
        steps=[{"op": "call", "method": "probe"}],
    )
    assert out["results"][0]["dialogs"]["disconnected"] == "network"


def test_keyboard_location_and_mouse_modifier_forwarding():
    out = _run_node_scenario(
        config={
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "game-player",
                    "children": [
                        {
                            "tagName": "DIV",
                            "className": "game-player__event-layer",
                            "rect": {"left": 0, "top": 0, "width": 1920, "height": 1080},
                        }
                    ],
                }
            ],
            "piniaStores": {
                "client": {"isConnect": True, "isStart": True, "isReady": True},
            },
        },
        steps=[
            {"op": "call", "method": "key", "args": ["alt", True]},
            {"op": "call", "method": "key", "args": ["ralt", True]},
            {"op": "call", "method": "key", "args": ["w", True]},
            {"op": "call", "method": "mouse", "args": ["click", 416, 82]},
            {"op": "call", "method": "key", "args": ["w", False]},
            {"op": "call", "method": "key", "args": ["ralt", False]},
            {"op": "call", "method": "key", "args": ["alt", False]},
            # 原生按住 Alt 时通过 extra 透传 altKey，防止官方 mousedown 监听自动释放 AltLeft。
            {"op": "call", "method": "mouse", "args": ["click", 416, 82, {"altKey": True}]},
            {"op": "call", "method": "mouse", "args": ["drag", 100, 100, {"endX": 200, "endY": 200, "durationMs": 0, "altKey": True, "shiftKey": True}]},
            {"op": "call", "method": "mouse", "args": ["wheel", 416, 82, {"deltaY": 120, "ctrlKey": True}]},
        ],
    )
    win = out["state"]["windowEvents"]
    assert win[0]["code"] == "AltLeft" and win[0]["location"] == 1 and win[0]["altKey"] is True
    assert win[1]["code"] == "AltRight" and win[1]["location"] == 2 and win[1]["altKey"] is True
    assert win[2]["code"] == "KeyW" and win[2]["location"] == 0 and win[2]["altKey"] is True

    mouse_events = [e for e in out["state"]["dispatchedEvents"] if e["type"] in ("mousemove", "mousedown", "mouseup")]
    # 第 1 次 click（DOM 持有 Alt）的 move/down/up 均带 altKey=True
    assert all(e["altKey"] is True for e in mouse_events[:3])
    # 第 2 次 click（原生持有 Alt，经 extra.altKey 透传）的 move/down/up 均带 altKey=True
    assert all(e["altKey"] is True and e["shiftKey"] is False for e in mouse_events[3:6])
    # drag 透传 altKey + shiftKey
    drag_events = mouse_events[6:]
    assert len(drag_events) >= 4
    assert all(e["altKey"] is True and e["shiftKey"] is True for e in drag_events)

    wheel_events = out["state"]["bodyEvents"]
    assert len(wheel_events) == 1
    assert wheel_events[0]["ctrlKey"] is True and wheel_events[0]["altKey"] is False


def test_queue_select_dialog_official_dom_not_misclassified_as_paid_confirm():
    """官方「请选择排队队列」弹窗含「消耗星云币时长」副文案且卡片可能为 hide-info，不得误判为付费确认或报改版。"""
    official_queue_dom = [
        {
            "tagName": "DIV",
            "className": "clg-custom-dialog__scroll-overlay",
            "children": [
                {
                    "tagName": "DIV",
                    "className": "van-popup van-dialog clg-confirm-dialog custom-dialog clg-coin-prior-choose-dialog",
                    "attrs": {"role": "dialog", "aria-labelledby": "请选择排队队列"},
                    "children": [
                        {"tagName": "DIV", "className": "van-dialog__header", "text": "请选择排队队列"},
                        {
                            "tagName": "DIV",
                            "className": "van-dialog__content",
                            "children": [
                                {
                                    "tagName": "DIV",
                                    "id": "fast-q",
                                    "className": "coin-prior-choose-item coin-prior-choose-item-include-info choose-item",
                                    "text": "加速排队 星云币时长快速通道队列 此队列仅能消耗星云币时长进入游戏 预计等待 <15 秒",
                                },
                                {
                                    "tagName": "DIV",
                                    "id": "normal-q",
                                    "className": "coin-prior-choose-item coin-prior-choose-item-hide-info choose-item",
                                    "text": "普通队列 此队列优先消耗免费时长进入游戏",
                                },
                            ],
                        },
                        {"tagName": "DIV", "className": "cutom-dialog-close-btn"},
                    ],
                }
            ],
        }
    ]

    # 1. probe() 识别为 select_queue，且不误报 paidTimeConfirm / insufficientTime
    probed = _run_node_scenario(
        config={"elements": official_queue_dom},
        steps=[{"op": "call", "method": "probe"}],
    )
    p = probed["results"][0]
    assert p["entryState"] == "select_queue"
    assert p["dialogs"]["paidTimeConfirm"] is False
    assert p["dialogs"]["insufficientTime"] is False

    # 2. 关闭付费时长：点普通队列（hide-info 卡片），不误报 cloud_paid_time_disabled
    sel_normal = _run_node_scenario(
        config={
            "elements": official_queue_dom,
            "piniaStores": {"common": {"walletInfo": {"free_time": {"free_time": 416}, "coin": {"coin_num": 100}}}},
        },
        steps=[{"op": "call", "method": "selectQueue", "args": [False]}],
    )
    assert sel_normal["results"][0]["ok"] is True
    assert sel_normal["results"][0]["queueIndex"] == 1
    assert sel_normal["results"][0]["queueType"] == "normal"
    assert sel_normal["state"]["clicks"] == ["normal-q"]

    # 3. 开启付费时长且有星云币余额：点快速通道队列，不抛 Paid time confirmation button not found
    sel_fast = _run_node_scenario(
        config={
            "elements": official_queue_dom,
            "piniaStores": {"common": {"walletInfo": {"free_time": {"free_time": 600}, "coin": {"coin_num": 20}}}},
        },
        steps=[{"op": "call", "method": "selectQueue", "args": [True]}],
    )
    assert sel_fast["results"][0]["ok"] is True
    assert sel_fast["results"][0]["queueIndex"] == 0
    assert sel_fast["results"][0]["queueType"] == "fast"
    assert sel_fast["state"]["clicks"] == ["fast-q"]

    # 4. 仅凭 .clg-coin-prior-choose-dialog（无 aria-labelledby）也能兜底识别并点击
    class_only_dom = [
        {
            "tagName": "DIV",
            "className": "van-dialog clg-confirm-dialog clg-coin-prior-choose-dialog",
            "attrs": {"role": "dialog"},
            "children": [
                {"tagName": "DIV", "id": "fast-only", "className": "coin-prior-choose-item coin-prior-choose-item-hide-info"},
                {"tagName": "DIV", "id": "normal-only", "className": "coin-prior-choose-item coin-prior-choose-item-hide-info"},
            ],
        }
    ]
    cls_res = _run_node_scenario(
        config={"elements": class_only_dom},
        steps=[
            {"op": "call", "method": "probe"},
            {"op": "call", "method": "selectQueue", "args": [False]},
        ],
    )
    assert cls_res["results"][0]["entryState"] == "select_queue"
    assert cls_res["results"][1]["ok"] is True
    assert cls_res["state"]["clicks"] == ["normal-only"]


def test_paid_time_confirm_official_vant_dom_not_insufficient_and_finds_buttons():
    """官方 Vant 付费二次确认弹窗含「无法消耗免费时长」和嵌套 header/content，应准确识别且找到确认/取消按钮。"""
    vant_paid_confirm_dom = [
        {
            "tagName": "DIV",
            "className": "van-popup van-dialog clg-confirm-dialog",
            "attrs": {"role": "dialog", "aria-labelledby": "是否使用星云币时长进入游戏"},
            "children": [
                {"tagName": "DIV", "className": "van-dialog__header", "text": "是否使用星云币时长进入游戏"},
                {
                    "tagName": "DIV",
                    "className": "van-dialog__content",
                    "children": [
                        {
                            "tagName": "DIV",
                            "className": "van-dialog__message",
                            "text": "使用后可优先排队进入游戏，本次游戏仅可使用星云币时长，无法消耗免费时长",
                        }
                    ],
                },
                {
                    "tagName": "DIV",
                    "className": "van-dialog__footer",
                    "children": [
                        {"tagName": "BUTTON", "id": "btn-cancel", "className": "van-dialog__cancel", "text": "暂不使用"},
                        {"tagName": "BUTTON", "id": "btn-ok", "className": "van-dialog__confirm", "text": "确认使用"},
                    ],
                },
            ],
        }
    ]

    probed = _run_node_scenario(
        config={"elements": vant_paid_confirm_dom},
        steps=[{"op": "call", "method": "probe"}],
    )
    dialogs = probed["results"][0]["dialogs"]
    assert dialogs["paidTimeConfirm"] is True
    assert dialogs["insufficientTime"] is False

    confirm_res = _run_node_scenario(
        config={"elements": vant_paid_confirm_dom},
        steps=[{"op": "call", "method": "selectQueue", "args": [True]}],
    )
    assert confirm_res["results"][0]["ok"] is True
    assert confirm_res["results"][0]["action"] == "confirm_paid_time"
    assert confirm_res["state"]["clicks"] == ["btn-ok"]

    decline_res = _run_node_scenario(
        config={"elements": vant_paid_confirm_dom},
        steps=[{"op": "call", "method": "selectQueue", "args": [False]}],
    )
    assert decline_res["results"][0]["ok"] is False
    assert decline_res["results"][0]["code"] == "cloud_paid_time_disabled"
    assert decline_res["results"][0]["declined"] is True
    assert decline_res["state"]["clicks"] == ["btn-cancel"]


def test_leave_queue_clicks_quit_and_confirms_vant_dialog():
    """退出排队应点击 .waiting-in-queue-footer 并确认官方 Vant 弹窗「确认退出」，触发服务端 leaveDispatchQueue。"""
    # 1. 不在排队时返回 not_queuing
    idle = _run_node_scenario(
        config={"elements": [{"tagName": "DIV", "className": "user-aid wel-card__aid"}]},
        steps=[{"op": "call", "method": "leaveQueue"}],
    )
    assert idle["results"][0]["ok"] is True
    assert idle["results"][0]["action"] == "not_queuing"
    assert idle["results"][0]["queuing"] is False

    # 2. 点击退出排队同步弹出确认弹窗 -> 一次完成两步点击
    sync_out = _run_node_scenario(
        config={
            "spawnQueueExitConfirmOnQuitClick": True,
            "elements": [
                {
                    "tagName": "DIV",
                    "className": "waiting-in-queue",
                    "children": [
                        {
                            "tagName": "DIV",
                            "id": "queue-quit",
                            "className": "waiting-in-queue-footer waiting-in-queue__bottom__footer",
                            "text": "退出排队",
                            "onClick": "spawnQueueExitConfirm",
                        }
                    ],
                }
            ],
            "piniaStores": {"dispatch": {"isQueuing": True}},
        },
        steps=[{"op": "call", "method": "leaveQueue"}],
    )
    assert sync_out["results"][0]["ok"] is True
    assert sync_out["results"][0]["action"] == "clicked_and_confirmed"
    assert sync_out["state"]["clicks"] == ["queue-quit", "btn-confirm-exit-queue"]

    # 3. 确认弹窗已打开时只点「确认退出」且不会被 dismissOverlays 误关
    confirm_only_dom = [
        {
            "tagName": "DIV",
            "className": "waiting-in-queue",
            "children": [
                {"tagName": "DIV", "id": "queue-quit", "className": "waiting-in-queue-footer", "text": "退出排队"}
            ],
        },
        {
            "tagName": "DIV",
            "className": "van-popup van-dialog clg-confirm-dialog",
            "attrs": {"role": "dialog", "aria-labelledby": "提示"},
            "children": [
                {"tagName": "DIV", "className": "van-dialog__header", "text": "提示"},
                {
                    "tagName": "DIV",
                    "className": "van-dialog__content",
                    "children": [
                        {"tagName": "DIV", "className": "van-dialog__message", "text": "退出排队后再次进入将重新排队"}
                    ],
                },
                {
                    "tagName": "DIV",
                    "className": "van-dialog__footer",
                    "children": [
                        {"tagName": "BUTTON", "id": "btn-keep", "className": "van-dialog__cancel", "text": "继续排队"},
                        {"tagName": "BUTTON", "id": "btn-exit", "className": "van-dialog__confirm", "text": "确认退出"},
                    ],
                },
            ],
        },
    ]
    step2 = _run_node_scenario(
        config={"elements": confirm_only_dom, "piniaStores": {"dispatch": {"isQueuing": True}}},
        steps=[
            {"op": "call", "method": "dismissOverlays"},
            {"op": "call", "method": "leaveQueue"},
        ],
    )
    assert step2["results"][0]["dismissed"] == 0
    assert step2["results"][1]["ok"] is True
    assert step2["results"][1]["action"] == "confirm_leave_queue"
    assert step2["state"]["clicks"] == ["btn-exit"]


def test_game_uid_fetch_starts_polls_and_handles_failures():
    """bridge.startGameUidFetch / readGameUidFetch 应非阻塞拉取角色 UID，过滤非法值并在异常/超时时降级。"""
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

let fetchImpl = null;
const sandbox = {
  window: { localStorage: { getItem: () => null, setItem: () => {} } },
  document: { querySelector: () => null, querySelectorAll: () => [] },
  performance: { now: () => 1000 },
  fetch: (url, opts) => fetchImpl(url, opts),
  AbortController,
  Map, Set, Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date, isFinite,
  setTimeout, clearTimeout,
};
sandbox.window.window = sandbox.window;
sandbox.window.document = sandbox.document;
vm.runInNewContext(src, sandbox);

(async () => {
  const api = sandbox.window.m7cloud;
  let resolver = null;
  let seenCredentials = null;
  fetchImpl = (_url, opts) => {
    seenCredentials = opts && opts.credentials;
    return new Promise((res) => { resolver = res; });
  };

  const started = api.startGameUidFetch(1000);
  const pending = api.readGameUidFetch(started.reqId);
  resolver({
    ok: true,
    async json() {
      return {
        retcode: 0,
        data: {
          list: [
            { game_biz: 'hkrpg_cn', game_uid: '100000001' },
            { game_biz: 'hk4e_cn', game_uid: '100000099' },
            { game_biz: 'hkrpg_cn', game_uid: '100000002' },
            { game_biz: 'hkrpg_cn', game_uid: '100000001' },
            { game_biz: 'hkrpg_cn', game_uid: '0' },
          ],
        },
      };
    },
  });
  await new Promise((r) => setTimeout(r, 20));
  const finished = api.readGameUidFetch(started.reqId);

  // 超时自动 abort 并置 done=true, uids=[]
  let aborted = false;
  fetchImpl = (_url, opts) => new Promise((_res, rej) => {
    opts.signal.addEventListener('abort', () => { aborted = true; rej(new Error('aborted')); });
  });
  const startedTimeout = api.startGameUidFetch(35);
  await new Promise((r) => setTimeout(r, 80));
  const timedOut = api.readGameUidFetch(startedTimeout.reqId);

  // 未知 reqId 安全返回 done=true, uids=[]
  const unknown = api.readGameUidFetch('uid_missing');

  process.stdout.write(JSON.stringify({ seenCredentials, started, pending, finished, timedOut, aborted, unknown }));
})();
"""
    proc = subprocess.run(
        [NODE_BIN, "-e", script, str(BRIDGE_JS_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["seenCredentials"] == "include"
    assert out["started"]["ok"] is True
    assert out["started"]["done"] is False
    assert out["pending"]["done"] is False
    assert out["finished"]["ok"] is True
    assert out["finished"]["done"] is True
    assert out["finished"]["uids"] == ["100000001", "100000002"]
    assert out["timedOut"]["done"] is True
    assert out["timedOut"]["uids"] == []
    assert out["aborted"] is True
    assert out["unknown"]["done"] is True
    assert out["unknown"]["uids"] == []


def test_keep_playing_uses_pinia_and_sdk_fallback():
    """bridge.keepPlaying 应优先通过 Pinia client.onAnyAction 保活，未连接时不发包，缺接口时回退 SDK。"""
    script = r"""
const fs = require('fs');
const vm = require('vm');
const src = fs.readFileSync(process.argv[1], 'utf8');

function runCase(opts) {
  const piniaCalls = [];
  const sdkCalls = [];
  const sdkObj = opts.withSdk ? {
    mouseMove(a, b) {},
    keepPlaying() { sdkCalls.push('keepPlaying'); },
  } : null;
  const stores = new Map();
  if (opts.clientStore) {
    stores.set('client', opts.clientStore(piniaCalls));
  }
  const appEl = opts.noApp ? null : {
    __vue_app__: { config: { globalProperties: { $pinia: { _s: stores } } } },
  };
  const chunks = [];
  if (sdkObj) {
    chunks.push = function (chunk) {
      const cb = chunk[2];
      cb({ c: { 10: { exports: { default: { core: sdkObj } } } } });
      return 1;
    };
  }
  const sandbox = {
    window: {
      localStorage: { getItem: () => null, setItem: () => {} },
      webpackChunkcloudgame_web_app: sdkObj ? chunks : undefined,
    },
    document: {
      querySelector: (sel) => (sel === '#app' ? appEl : null),
      querySelectorAll: () => [],
    },
    performance: { now: () => 1000 },
    Map, Set, Promise, Object, Array, Number, String, Boolean, Math, JSON, Error, RegExp, Date, Symbol, isFinite,
    setTimeout, clearTimeout,
  };
  sandbox.window.window = sandbox.window;
  sandbox.window.document = sandbox.document;
  vm.runInNewContext(src, sandbox);
  const res = sandbox.window.m7cloud.keepPlaying();
  return { res, piniaCalls, sdkCalls };
}

const c1 = runCase({
  withSdk: true,
  clientStore: (calls) => ({ isConnect: true, onAnyAction(a, b, c) { calls.push([a, b, c]); } }),
});
const c2 = runCase({
  withSdk: true,
  clientStore: (calls) => ({ isConnect: false, onAnyAction(a, b, c) { calls.push([a, b, c]); } }),
});
const c3 = runCase({
  withSdk: true,
  clientStore: () => ({ isConnect: true }),
});
const c4 = runCase({
  withSdk: true,
  clientStore: () => ({ isConnect: true, onAnyAction() { throw new Error('boom'); } }),
});
const c5 = runCase({ withSdk: false, noApp: true });

process.stdout.write(JSON.stringify({ c1, c2, c3, c4, c5 }));
"""
    proc = subprocess.run(
        [NODE_BIN, "-e", script, str(BRIDGE_JS_PATH)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=15,
    )
    out = json.loads(proc.stdout)
    assert out["c1"]["res"]["ok"] is True
    assert out["c1"]["res"]["sent"] is True
    assert out["c1"]["res"]["via"] == "pinia.onAnyAction"
    assert out["c1"]["piniaCalls"] == [[True, False, True]]
    assert out["c1"]["sdkCalls"] == []

    assert out["c2"]["res"]["ok"] is True
    assert out["c2"]["res"]["sent"] is False
    assert out["c2"]["res"]["via"] == "not_connected"
    assert out["c2"]["piniaCalls"] == []
    assert out["c2"]["sdkCalls"] == []

    assert out["c3"]["res"]["ok"] is True
    assert out["c3"]["res"]["sent"] is True
    assert out["c3"]["res"]["via"] == "sdk.keepPlaying"
    assert out["c3"]["sdkCalls"] == ["keepPlaying"]

    assert out["c4"]["res"]["ok"] is True
    assert out["c4"]["res"]["sent"] is True
    assert out["c4"]["res"]["via"] == "sdk.keepPlaying"
    assert out["c4"]["sdkCalls"] == ["keepPlaying"]

    assert out["c5"]["res"]["ok"] is True
    assert out["c5"]["res"]["sent"] is False
    assert out["c5"]["res"]["via"] == "unavailable"




