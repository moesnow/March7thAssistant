import AppKit
import CoreGraphics
import Darwin
import Foundation
import Security
import WebKit

private let HOST_VERSION = "1.0.0"
private let DEFAULT_CLOUD_URL = "https://sr.mihoyo.com/cloud/"
private let DEFAULT_USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 Safari/605.1.15"
private let MAX_HTTP_BODY_BYTES = 4 * 1024 * 1024

// MARK: - Helpers

private func generateAuthTokenHex(byteCount: Int = 32) -> String {
    var bytes = [UInt8](repeating: 0, count: byteCount)
    let status = SecRandomCopyBytes(kSecRandomDefault, byteCount, &bytes)
    if status != errSecSuccess {
        for idx in 0..<byteCount {
            bytes[idx] = UInt8.random(in: 0...255)
        }
    }
    return bytes.map { String(format: "%02x", $0) }.joined()
}

private func constantTimeEquals(_ a: String, _ b: String) -> Bool {
    let ab = Array(a.utf8)
    let bb = Array(b.utf8)
    guard ab.count == bb.count else { return false }
    var diff: UInt8 = 0
    for i in 0..<ab.count {
        diff |= ab[i] ^ bb[i]
    }
    return diff == 0
}

private func processIsAlive(_ pid: Int32) -> Bool {
    guard pid > 0 else { return false }
    if Darwin.kill(pid, 0) == 0 {
        return true
    }
    return errno == EPERM
}

private func loadBundledAppIcon() -> NSImage? {
    let exeURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
    let resourcesDir = exeURL.deletingLastPathComponent().deletingLastPathComponent().appendingPathComponent("Resources")
    for name in ["March7th.icns", "Evernight.icns"] {
        let candidate = resourcesDir.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: candidate.path), let img = NSImage(contentsOf: candidate) {
            return img
        }
    }
    return nil
}

private func writeSessionFileAtomically(path: String, payload: [String: Any]) throws {
    let url = URL(fileURLWithPath: path)
    let dir = url.deletingLastPathComponent()
    try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
    let data = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
    let tmpPath = path + ".tmp.\(ProcessInfo.processInfo.processIdentifier)"
    let fd = Darwin.open(tmpPath, O_WRONLY | O_CREAT | O_TRUNC, S_IRUSR | S_IWUSR)
    guard fd >= 0 else {
        throw NSError(domain: "POSIX", code: Int(errno))
    }
    defer { Darwin.close(fd) }
    var written = 0
    try data.withUnsafeBytes { rawBuf in
        guard let base = rawBuf.baseAddress else { return }
        while written < data.count {
            let n = Darwin.write(fd, base.advanced(by: written), data.count - written)
            if n <= 0 {
                throw NSError(domain: "POSIX", code: Int(errno))
            }
            written += n
        }
    }
    _ = Darwin.fchmod(fd, S_IRUSR | S_IWUSR)
    if Darwin.rename(tmpPath, path) != 0 {
        _ = Darwin.unlink(tmpPath)
        throw NSError(domain: "POSIX", code: Int(errno))
    }
}

private func removeOwnSessionFileIfMatching(path: String?, expectedPid: Int32) {
    guard let path, !path.isEmpty else { return }
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
          let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
          let filePid = obj["pid"] as? Int,
          Int32(filePid) == expectedPid
    else {
        return
    }
    try? FileManager.default.removeItem(atPath: path)
}

// MARK: - Login iframe registration script (injected into subframes only)

private let LOGIN_IFRAME_REGISTER_SCRIPT = """
(function () {
  'use strict';
  if (window === window.top) return;
  try {
    var host = (location && location.hostname) ? location.hostname.toLowerCase() : '';
    if (!host || (host.indexOf('mihoyo.com') === -1 && host.indexOf('hoyoverse.com') === -1)) return;
  } catch (_) {
    return;
  }
  function notifyHost() {
    try {
      if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.m7loginFrame) {
        window.webkit.messageHandlers.m7loginFrame.postMessage({
          href: String(location.href || ''),
          hasQrBtn: !!document.querySelector('div.qr-login-btn'),
          hasQrImg: !!document.querySelector('img.qr-loaded')
        });
      }
    } catch (_) {}
  }
  notifyHost();
  document.addEventListener('DOMContentLoaded', notifyHost);
  window.addEventListener('load', notifyHost);
})();
"""

// MARK: - HTTP Response Type

enum HTTPResponsePayload: Sendable {
    case binary(data: Data, contentType: String, headers: [String: String])
    case error(status: Int, statusText: String, message: String)

    static func json(_ obj: [String: Any]) -> HTTPResponsePayload {
        let data = (try? JSONSerialization.data(withJSONObject: obj, options: [])) ?? Data("{\"ok\":false}".utf8)
        return .binary(data: data, contentType: "application/json", headers: [:])
    }
}

// MARK: - Captured Frame Record

private struct CapturedFrame {
    let data: Data
    let format: String
    let width: Int
    let height: Int
    let sourceWidth: Int
    let sourceHeight: Int
    let rvfcFrames: Int
}

// MARK: - macOS WKWebView Host Controller

@MainActor
final class MacWebCloudHost: NSObject, WKNavigationDelegate, WKUIDelegate, NSWindowDelegate, WKScriptMessageHandlerWithReply {
    let webView: WKWebView
    let window: NSWindow
    private var popupWindows: [(window: NSWindow, webView: WKWebView)] = []
    private var activityToken: NSObjectProtocol?
    private var currentWindowMode: String = "visible"
    private var wantFullscreen: Bool = false
    private var webContentCrashCount: Int = 0
    private var renderGone: Bool = false
    private var navCommitSeq: Int = 0
    private var navFinishSeq: Int = 0
    private var navErrorSeq: Int = 0
    private var lastNavError: String = ""
    private var lastLoadedURL: String = ""
    private var loginFrameInfo: WKFrameInfo?
    private var pendingFrameContinuations: [String: CheckedContinuation<CapturedFrame, Error>] = [:]
    private var isQuitting: Bool = false
    private var ownerPid: Int32
    private var lastControlActivity: CFAbsoluteTime = CFAbsoluteTimeGetCurrent()
    private var sessionFilePath: String?
    private var profileKey: String
    private var storeUUIDString: String?
    private var ephemeral: Bool
    private var watchdogTimer: Timer?
    private var boundPort: UInt16 = 0
    private let authToken: String

    init(
        bridgeScriptSource: String,
        storeUUID: UUID?,
        ephemeral: Bool,
        initialMode: String,
        fullscreen: Bool,
        ownerPid: Int32,
        sessionFilePath: String?,
        profileKey: String,
        authToken: String
    ) {
        self.wantFullscreen = fullscreen
        self.ownerPid = ownerPid
        self.sessionFilePath = sessionFilePath
        self.profileKey = profileKey
        self.storeUUIDString = storeUUID?.uuidString
        self.ephemeral = ephemeral
        self.authToken = authToken

        let config = WKWebViewConfiguration()
        if ephemeral {
            config.websiteDataStore = .nonPersistent()
        } else if let uuid = storeUUID, #available(macOS 14.0, *) {
            config.websiteDataStore = WKWebsiteDataStore(forIdentifier: uuid)
        } else {
            config.websiteDataStore = .default()
        }
        config.mediaTypesRequiringUserActionForPlayback = []
        config.preferences.javaScriptCanOpenWindowsAutomatically = true
        config.defaultWebpagePreferences.preferredContentMode = .desktop

        let ucc = WKUserContentController()
        let bridgeScript = WKUserScript(
            source: bridgeScriptSource,
            injectionTime: .atDocumentStart,
            forMainFrameOnly: true
        )
        let iframeScript = WKUserScript(
            source: LOGIN_IFRAME_REGISTER_SCRIPT,
            injectionTime: .atDocumentEnd,
            forMainFrameOnly: false
        )
        ucc.addUserScript(bridgeScript)
        ucc.addUserScript(iframeScript)
        config.userContentController = ucc

        let initialRect = NSRect(x: 120, y: 120, width: 1280, height: 720)
        self.webView = WKWebView(frame: NSRect(origin: .zero, size: initialRect.size), configuration: config)
        self.window = NSWindow(
            contentRect: initialRect,
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        super.init()

        window.title = "云·星穹铁道"
        window.isReleasedWhenClosed = false
        window.backgroundColor = .black
        window.contentView = webView
        window.delegate = self

        webView.navigationDelegate = self
        webView.uiDelegate = self
        webView.customUserAgent = DEFAULT_USER_AGENT
        ucc.addScriptMessageHandler(self, contentWorld: .page, name: "m7frame")
        ucc.addScriptMessageHandler(self, contentWorld: .page, name: "m7loginFrame")

        activityToken = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical],
            reason: "March7thAssistant macOS WebKit cloud game session"
        )

        _ = setWindowMode(initialMode, fullscreen: fullscreen)
        startOwnerWatchdog()
    }

    func setBoundPort(_ port: UInt16) {
        self.boundPort = port
        persistSessionFile()
    }

    func recordActivity() {
        lastControlActivity = CFAbsoluteTimeGetCurrent()
    }

    func updateOwnerPid(_ newOwnerPid: Int32) {
        ownerPid = newOwnerPid
        recordActivity()
        persistSessionFile()
    }

    func persistSessionFile() {
        guard let path = sessionFilePath, !path.isEmpty, boundPort > 0 else { return }
        let payload: [String: Any] = [
            "pid": Int(ProcessInfo.processInfo.processIdentifier),
            "port": Int(boundPort),
            "token": authToken,
            "headless": currentWindowMode == "stealth",
            "windowMode": currentWindowMode,
            "profileKey": profileKey,
            "storeUuid": storeUUIDString ?? "",
            "ephemeral": ephemeral,
            "ownerPid": Int(ownerPid),
            "startedAt": Int(Date().timeIntervalSince1970),
        ]
        do {
            try writeSessionFileAtomically(path: path, payload: payload)
        } catch {
            fputs("[m7a-webview-host] WARNING: failed to write session file: \(error)\n", stderr)
        }
    }

    private func startOwnerWatchdog() {
        watchdogTimer?.invalidate()
        watchdogTimer = Timer.scheduledTimer(withTimeInterval: 2.0, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.checkOwnerAlive()
            }
        }
    }

    private func checkOwnerAlive() {
        guard !isQuitting else { return }
        // Only auto-reap orphaned stealth (headless) sessions when their owner died without handoff.
        guard currentWindowMode == "stealth", ownerPid > 0 else { return }
        if processIsAlive(ownerPid) {
            return
        }
        let idleSeconds = CFAbsoluteTimeGetCurrent() - lastControlActivity
        if idleSeconds < 5.0 {
            return
        }
        fputs("[m7a-webview-host] Owner PID \(ownerPid) exited in stealth mode; stopping cloud game and exiting.\n", stderr)
        gracefulQuit(stopCloudGame: true)
    }

    // MARK: - WKNavigationDelegate & WKUIDelegate & NSWindowDelegate

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        webContentCrashCount += 1
        renderGone = true
        loginFrameInfo = nil
        fputs("[m7a-webview-host] WARNING: WebContent process terminated (count=\(webContentCrashCount))\n", stderr)
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        if webView === self.webView {
            navCommitSeq += 1
            renderGone = false
            loginFrameInfo = nil
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        if webView === self.webView {
            navFinishSeq += 1
            renderGone = false
            if currentWindowMode == "stealth" {
                Task { @MainActor in
                    _ = await self.evalJS("window.__m7aWebKitBridge && window.__m7aWebKitBridge.setBackgroundMute(true)")
                }
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if webView === self.webView {
            navErrorSeq += 1
            lastNavError = error.localizedDescription
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if webView === self.webView {
            navErrorSeq += 1
            lastNavError = error.localizedDescription
        }
    }

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        let width = CGFloat(windowFeatures.width?.doubleValue ?? 520.0)
        let height = CGFloat(windowFeatures.height?.doubleValue ?? 640.0)
        let popupSize = NSSize(width: max(420, min(width, 1280)), height: max(520, min(height, 900)))
        let popupFrame = NSRect(origin: NSPoint(x: 180, y: 180), size: popupSize)
        let popupWebView = WKWebView(frame: NSRect(origin: .zero, size: popupSize), configuration: configuration)
        popupWebView.navigationDelegate = self
        popupWebView.uiDelegate = self
        popupWebView.customUserAgent = self.webView.customUserAgent

        let popupWindow = NSWindow(
            contentRect: popupFrame,
            styleMask: [.titled, .closable, .resizable],
            backing: .buffered,
            defer: false
        )
        popupWindow.title = "云·星穹铁道"
        popupWindow.isReleasedWhenClosed = false
        popupWindow.contentView = popupWebView
        popupWindow.center()
        popupWindow.makeKeyAndOrderFront(nil)
        if currentWindowMode != "stealth" {
            NSApp.activate(ignoringOtherApps: true)
        }
        popupWindows.append((window: popupWindow, webView: popupWebView))
        return popupWebView
    }

    func webViewDidClose(_ webView: WKWebView) {
        if let idx = popupWindows.firstIndex(where: { $0.webView === webView }) {
            let entry = popupWindows.remove(at: idx)
            entry.window.orderOut(nil)
            entry.window.close()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor () -> Void
    ) {
        fputs("[m7a-webview-host] JS alert: \(message)\n", stderr)
        completionHandler()
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping @MainActor (Bool) -> Void
    ) {
        fputs("[m7a-webview-host] JS confirm: \(message)\n", stderr)
        completionHandler(true)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender === self.window && !isQuitting {
            gracefulQuit(stopCloudGame: true)
            return false
        }
        return true
    }

    private func closeAllPopups() {
        for entry in popupWindows {
            entry.window.orderOut(nil)
            entry.window.close()
        }
        popupWindows.removeAll()
    }

    // MARK: - WKScriptMessageHandlerWithReply

    @MainActor
    func userContentController(
        _ userContentController: WKUserContentController,
        didReceive message: WKScriptMessage
    ) async -> (Any?, String?) {
        if message.name == "m7loginFrame" {
            self.loginFrameInfo = message.frameInfo
            return (["registered": true], nil)
        }

        guard message.name == "m7frame", let body = message.body as? [String: Any] else {
            return (nil, "invalid_message")
        }
        let reqId = (body["reqId"] as? String) ?? "unknown"
        let b64 = (body["base64"] as? String) ?? ""
        let imgData = Data(base64Encoded: b64) ?? Data()
        let frame = CapturedFrame(
            data: imgData,
            format: (body["format"] as? String) ?? "jpeg",
            width: (body["width"] as? Int) ?? 0,
            height: (body["height"] as? Int) ?? 0,
            sourceWidth: (body["sourceWidth"] as? Int) ?? 0,
            sourceHeight: (body["sourceHeight"] as? Int) ?? 0,
            rvfcFrames: (body["rvfcFrames"] as? Int) ?? 0
        )
        if let cont = self.pendingFrameContinuations.removeValue(forKey: reqId) {
            cont.resume(returning: frame)
        }
        return (["received": true, "bytes": imgData.count], nil)
    }

    // MARK: - Window Mode Switching

    func setWindowMode(_ mode: String, fullscreen: Bool? = nil) -> [String: Any] {
        let targetFullscreen = fullscreen ?? wantFullscreen
        wantFullscreen = targetFullscreen

        if window.styleMask.contains(.fullScreen) {
            window.toggleFullScreen(nil)
        }
        if window.isMiniaturized {
            window.deminiaturize(nil)
        }
        if NSApp.isHidden {
            NSApp.unhide(nil)
        }

        switch mode {
        case "visible":
            currentWindowMode = "visible"
            NSApp.setActivationPolicy(.regular)
            window.ignoresMouseEvents = false
            window.alphaValue = 1.0
            window.isOpaque = true
            window.hasShadow = true
            window.level = .normal
            window.collectionBehavior = [.fullScreenPrimary]
            window.styleMask = [.titled, .closable, .miniaturizable, .resizable]
            window.setContentSize(NSSize(width: 1280, height: 720))
            window.center()
            window.makeKeyAndOrderFront(nil)
            NSApp.activate(ignoringOtherApps: true)
            if targetFullscreen && !window.styleMask.contains(.fullScreen) {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { [weak self] in
                    guard let self, self.currentWindowMode == "visible", !self.window.styleMask.contains(.fullScreen) else { return }
                    self.window.toggleFullScreen(nil)
                }
            }
            Task { @MainActor in
                _ = await self.evalJS("window.__m7aWebKitBridge && window.__m7aWebKitBridge.setBackgroundMute(false)")
            }

        case "stealth":
            currentWindowMode = "stealth"
            closeAllPopups()
            NSApp.setActivationPolicy(.accessory)
            window.styleMask = [.borderless]
            window.setContentSize(NSSize(width: 1280, height: 720))
            if let screenFrame = NSScreen.main?.visibleFrame {
                window.setFrameOrigin(NSPoint(x: screenFrame.origin.x, y: screenFrame.origin.y))
            } else {
                window.setFrameOrigin(NSPoint(x: 0, y: 0))
            }
            window.isOpaque = false
            window.hasShadow = false
            window.alphaValue = 0.002
            window.ignoresMouseEvents = true
            window.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
            window.level = .statusBar
            window.orderFrontRegardless()
            Task { @MainActor in
                _ = await self.evalJS("window.__m7aWebKitBridge && window.__m7aWebKitBridge.setBackgroundMute(true)")
            }

        default:
            return ["ok": false, "error": "unknown_window_mode: \(mode)"]
        }

        persistSessionFile()
        return status()
    }

    // MARK: - Operations

    func status() -> [String: Any] {
        return [
            "ok": true,
            "version": HOST_VERSION,
            "pid": Int(ProcessInfo.processInfo.processIdentifier),
            "port": Int(boundPort),
            "windowMode": currentWindowMode,
            "headless": currentWindowMode == "stealth",
            "isVisible": window.isVisible,
            "isMiniaturized": window.isMiniaturized,
            "isKeyWindow": window.isKeyWindow,
            "occlusionVisible": window.occlusionState.contains(.visible),
            "url": webView.url?.absoluteString ?? lastLoadedURL,
            "title": webView.title ?? "",
            "isLoading": webView.isLoading,
            "navCommitSeq": navCommitSeq,
            "navFinishSeq": navFinishSeq,
            "navErrorSeq": navErrorSeq,
            "lastNavError": lastNavError,
            "renderGone": renderGone,
            "webContentCrashCount": webContentCrashCount,
            "hasLoginFrame": loginFrameInfo != nil,
            "profileKey": profileKey,
            "ownerPid": Int(ownerPid),
        ]
    }

    func navigate(urlString: String) -> [String: Any] {
        guard let url = URL(string: urlString) else {
            return ["ok": false, "error": "invalid_url"]
        }
        let prevCommitSeq = navCommitSeq
        let prevFinishSeq = navFinishSeq
        lastLoadedURL = urlString
        renderGone = false
        loginFrameInfo = nil
        if url.isFileURL {
            webView.loadFileURL(url, allowingReadAccessTo: url.deletingLastPathComponent())
        } else {
            webView.load(URLRequest(url: url))
        }
        return [
            "ok": true,
            "url": urlString,
            "prevCommitSeq": prevCommitSeq,
            "prevFinishSeq": prevFinishSeq,
        ]
    }

    func reload() -> [String: Any] {
        let prevCommitSeq = navCommitSeq
        let prevFinishSeq = navFinishSeq
        renderGone = false
        loginFrameInfo = nil
        webView.reload()
        return [
            "ok": true,
            "prevCommitSeq": prevCommitSeq,
            "prevFinishSeq": prevFinishSeq,
        ]
    }

    func evalJS(_ script: String) async -> [String: Any] {
        do {
            let result = try await webView.evaluateJavaScript(script)
            return decodeJSResult(result)
        } catch {
            return ["ok": false, "error": String(describing: error)]
        }
    }

    func callAsyncJS(_ body: String) async -> [String: Any] {
        do {
            let result = try await webView.callAsyncJavaScript(body, arguments: [:], in: nil, contentWorld: .page)
            return decodeJSResult(result)
        } catch {
            return ["ok": false, "error": String(describing: error)]
        }
    }

    func evalLoginFrame(_ script: String) async -> [String: Any] {
        guard let frameInfo = loginFrameInfo else {
            return ["ok": false, "error": "login_frame_not_ready"]
        }
        do {
            let result: Any? = try await withCheckedThrowingContinuation { cont in
                webView.evaluateJavaScript(script, in: frameInfo, in: .page) { evalResult in
                    switch evalResult {
                    case .success(let value):
                        cont.resume(returning: value)
                    case .failure(let err):
                        cont.resume(throwing: err)
                    }
                }
            }
            return decodeJSResult(result)
        } catch {
            loginFrameInfo = nil
            return ["ok": false, "error": String(describing: error)]
        }
    }

    private func decodeJSResult(_ result: Any?) -> [String: Any] {
        if let str = result as? String,
           let data = str.data(using: .utf8),
           let parsed = try? JSONSerialization.jsonObject(with: data) {
            return ["ok": true, "result": parsed]
        }
        if let result {
            if JSONSerialization.isValidJSONObject(["v": result]) {
                return ["ok": true, "result": result]
            }
            return ["ok": true, "result": String(describing: result)]
        }
        return ["ok": true, "result": NSNull()]
    }

    func captureFrame(crop: [Double], format: String, quality: Double, method: String) async -> HTTPResponsePayload {
        let reqId = "f_\(UUID().uuidString.prefix(8))"
        let safeFormat = (format == "png") ? "png" : "jpeg"
        let safeMethod = (method == "webgl") ? "webgl" : "2d"
        let safeQuality = max(0.1, min(1.0, quality))
        let cropList = crop.count == 4 ? crop : [0.0, 0.0, 1.0, 1.0]

        let frameTask = Task<CapturedFrame, Error> { @MainActor in
            try await withCheckedThrowingContinuation { cont in
                self.pendingFrameContinuations[reqId] = cont
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: 8_000_000_000)
                    if let stale = self.pendingFrameContinuations.removeValue(forKey: reqId) {
                        stale.resume(throwing: NSError(
                            domain: "M7AWebKit",
                            code: -1,
                            userInfo: [NSLocalizedDescriptionKey: "capture_timeout"]
                        ))
                    }
                }
            }
        }

        let optsObj: [String: Any] = [
            "reqId": reqId,
            "crop": cropList,
            "format": safeFormat,
            "quality": safeQuality,
            "method": safeMethod,
        ]
        guard let optsData = try? JSONSerialization.data(withJSONObject: optsObj),
              let optsJSON = String(data: optsData, encoding: .utf8)
        else {
            _ = pendingFrameContinuations.removeValue(forKey: reqId)
            return .json(["ok": false, "error": "invalid_capture_opts"])
        }

        let jsBody = "if (!window.__m7aWebKitBridge) return JSON.stringify({ok:false,error:'bridge_missing'}); return JSON.stringify(await window.__m7aWebKitBridge.captureFrame(\(optsJSON)));"
        let jsRes = await callAsyncJS(jsBody)
        if let ok = jsRes["ok"] as? Bool, !ok {
            if let cont = pendingFrameContinuations.removeValue(forKey: reqId) {
                cont.resume(throwing: NSError(
                    domain: "M7AWebKit",
                    code: -2,
                    userInfo: [NSLocalizedDescriptionKey: (jsRes["error"] as? String) ?? "eval_failed"]
                ))
            }
            return .json(jsRes)
        }
        if let resDict = jsRes["result"] as? [String: Any], (resDict["ok"] as? Bool) == false {
            if let cont = pendingFrameContinuations.removeValue(forKey: reqId) {
                cont.resume(throwing: NSError(
                    domain: "M7AWebKit",
                    code: -3,
                    userInfo: [NSLocalizedDescriptionKey: (resDict["error"] as? String) ?? "capture_failed"]
                ))
            }
            return .json(resDict)
        }

        do {
            let frame = try await frameTask.value
            if frame.data.isEmpty {
                return .json(["ok": false, "error": "empty_frame_data"])
            }
            let contentType = (frame.format == "png") ? "image/png" : "image/jpeg"
            return .binary(
                data: frame.data,
                contentType: contentType,
                headers: [
                    "X-M7A-Capture-Ok": "1",
                    "X-M7A-Format": frame.format,
                    "X-M7A-Width": "\(frame.width)",
                    "X-M7A-Height": "\(frame.height)",
                    "X-M7A-Source-Width": "\(frame.sourceWidth)",
                    "X-M7A-Source-Height": "\(frame.sourceHeight)",
                    "X-M7A-RVFC-Frames": "\(frame.rvfcFrames)",
                ]
            )
        } catch {
            return .json(["ok": false, "error": error.localizedDescription])
        }
    }

    func takePageSnapshot() async -> HTTPResponsePayload {
        do {
            let image: NSImage = try await withCheckedThrowingContinuation { cont in
                webView.takeSnapshot(with: nil) { img, err in
                    if let err {
                        cont.resume(throwing: err)
                    } else if let img {
                        cont.resume(returning: img)
                    } else {
                        cont.resume(throwing: NSError(
                            domain: "M7AWebKit",
                            code: -4,
                            userInfo: [NSLocalizedDescriptionKey: "empty_snapshot"]
                        ))
                    }
                }
            }
            guard let tiff = image.tiffRepresentation,
                  let bitmap = NSBitmapImageRep(data: tiff),
                  let pngData = bitmap.representation(using: .png, properties: [:])
            else {
                return .json(["ok": false, "error": "snapshot_encode_failed"])
            }
            return .binary(
                data: pngData,
                contentType: "image/png",
                headers: [
                    "X-M7A-Capture-Ok": "1",
                    "X-M7A-Format": "png",
                    "X-M7A-Width": "\(bitmap.pixelsWide)",
                    "X-M7A-Height": "\(bitmap.pixelsHigh)",
                ]
            )
        } catch {
            return .json(["ok": false, "error": error.localizedDescription])
        }
    }

    func setClipboard(_ text: String) -> [String: Any] {
        let pb = NSPasteboard.general
        pb.clearContents()
        let ok = pb.setString(text, forType: .string)
        return ["ok": ok]
    }

    func flushCookies() async -> [String: Any] {
        let store = webView.configuration.websiteDataStore.httpCookieStore
        let count: Int = await withCheckedContinuation { cont in
            store.getAllCookies { cookies in
                cont.resume(returning: cookies.count)
            }
        }
        return ["ok": true, "cookieCount": count]
    }

    func getCookiesJSON() async -> [String: Any] {
        let store = webView.configuration.websiteDataStore.httpCookieStore
        let list: [[String: Any]] = await withCheckedContinuation { cont in
            store.getAllCookies { cookies in
                let serialized: [[String: Any]] = cookies.map { c in
                    var dict: [String: Any] = [
                        "name": c.name,
                        "value": c.value,
                        "domain": c.domain,
                        "path": c.path,
                        "secure": c.isSecure,
                        "httpOnly": c.isHTTPOnly,
                    ]
                    if let exp = c.expiresDate {
                        dict["expiry"] = Int(exp.timeIntervalSince1970)
                    }
                    return dict
                }
                cont.resume(returning: serialized)
            }
        }
        return ["ok": true, "cookies": list]
    }

    var isCurrentlyQuitting: Bool { isQuitting }

    func gracefulQuit(stopCloudGame: Bool, replyToTerminate: Bool = false) {
        guard !isQuitting else { return }
        isQuitting = true
        watchdogTimer?.invalidate()
        closeAllPopups()

        let myPid = ProcessInfo.processInfo.processIdentifier
        let sessionPath = self.sessionFilePath

        Task { @MainActor in
            if stopCloudGame {
                _ = await self.evalJS("window.__m7aWebKitBridge && window.__m7aWebKitBridge.releaseAll()")
                _ = await self.evalJS("window.__m7aWebKitBridge && window.__m7aWebKitBridge.stopGame()")
                try? await Task.sleep(nanoseconds: 400_000_000)
            }
            _ = await self.flushCookies()
            removeOwnSessionFileIfMatching(path: sessionPath, expectedPid: myPid)
            if let token = self.activityToken {
                ProcessInfo.processInfo.endActivity(token)
                self.activityToken = nil
            }
            if replyToTerminate {
                NSApp.reply(toApplicationShouldTerminate: true)
            } else {
                NSApp.terminate(nil)
            }
        }
    }
}

// MARK: - Authenticated Local Loopback HTTP Control Server (127.0.0.1 only)

final class LocalControlServer: @unchecked Sendable {
    private let listenFD: Int32
    let port: UInt16
    private let authToken: String
    private let host: MacWebCloudHost
    private let queue = DispatchQueue(label: "top.m7a.webkit.http", qos: .userInitiated, attributes: .concurrent)

    init(port: UInt16, authToken: String, host: MacWebCloudHost) throws {
        self.authToken = authToken
        self.host = host

        let fd = Darwin.socket(AF_INET, SOCK_STREAM, 0)
        guard fd >= 0 else { throw NSError(domain: "POSIX", code: Int(errno)) }
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))

        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = port.bigEndian
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")

        let bindRC = withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindRC == 0 else {
            let code = Int(errno)
            Darwin.close(fd)
            throw NSError(domain: "POSIX", code: code)
        }
        guard Darwin.listen(fd, 32) == 0 else {
            let code = Int(errno)
            Darwin.close(fd)
            throw NSError(domain: "POSIX", code: code)
        }

        var boundAddr = sockaddr_in()
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        _ = withUnsafeMutablePointer(to: &boundAddr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                Darwin.getsockname(fd, $0, &len)
            }
        }
        self.listenFD = fd
        self.port = UInt16(bigEndian: boundAddr.sin_port)
    }

    func start() {
        queue.async { [weak self] in
            guard let self else { return }
            while true {
                var clientAddr = sockaddr_in()
                var addrLen = socklen_t(MemoryLayout<sockaddr_in>.size)
                let clientFD = withUnsafeMutablePointer(to: &clientAddr) {
                    $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                        Darwin.accept(self.listenFD, $0, &addrLen)
                    }
                }
                if clientFD < 0 { break }
                self.queue.async {
                    self.handleClient(clientFD)
                }
            }
        }
    }

    private func sendResponse(fd: Int32, status: Int, statusText: String, contentType: String, extraHeaders: [String: String], body: Data) {
        var header = "HTTP/1.1 \(status) \(statusText)\r\n"
        header += "Content-Type: \(contentType)\r\n"
        header += "Content-Length: \(body.count)\r\n"
        header += "Connection: close\r\n"
        for (k, v) in extraHeaders {
            header += "\(k): \(v)\r\n"
        }
        header += "\r\n"
        var respData = Data(header.utf8)
        respData.append(body)
        respData.withUnsafeBytes { ptr in
            guard let base = ptr.baseAddress else { return }
            var sent = 0
            while sent < respData.count {
                let w = Darwin.write(fd, base.advanced(by: sent), respData.count - sent)
                if w <= 0 { break }
                sent += w
            }
        }
    }

    private func handleClient(_ fd: Int32) {
        defer { Darwin.close(fd) }

        var tv = timeval(tv_sec: 15, tv_usec: 0)
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, socklen_t(MemoryLayout<timeval>.size))

        var buf = Data()
        var chunk = [UInt8](repeating: 0, count: 8192)
        var contentLength = 0
        var headerEnd: Int? = nil
        var headers: [String: String] = [:]

        while true {
            let n = Darwin.read(fd, &chunk, chunk.count)
            if n <= 0 { break }
            buf.append(contentsOf: chunk[0..<n])
            if headerEnd == nil, let range = buf.range(of: Data("\r\n\r\n".utf8)) {
                headerEnd = range.upperBound
                let headerStr = String(data: buf[..<range.lowerBound], encoding: .utf8) ?? ""
                let lines = headerStr.split(separator: "\r\n")
                for line in lines.dropFirst() {
                    if let colon = line.firstIndex(of: ":") {
                        let key = line[..<colon].trimmingCharacters(in: .whitespaces).lowercased()
                        let val = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
                        headers[key] = val
                    }
                }
                contentLength = Int(headers["content-length"] ?? "0") ?? 0
                if contentLength < 0 || contentLength > MAX_HTTP_BODY_BYTES {
                    let errData = Data("{\"ok\":false,\"error\":\"payload_too_large\"}".utf8)
                    sendResponse(fd: fd, status: 413, statusText: "Payload Too Large", contentType: "application/json", extraHeaders: [:], body: errData)
                    return
                }
            }
            if let end = headerEnd, buf.count >= end + contentLength {
                break
            }
            if buf.count > MAX_HTTP_BODY_BYTES + 65536 {
                return
            }
        }

        guard let end = headerEnd else { return }

        let providedToken = headers["x-m7a-token"] ?? ""
        if !constantTimeEquals(providedToken, authToken) {
            let errData = Data("{\"ok\":false,\"error\":\"unauthorized\"}".utf8)
            sendResponse(fd: fd, status: 403, statusText: "Forbidden", contentType: "application/json", extraHeaders: [:], body: errData)
            return
        }

        let headerStr = String(data: buf[..<end], encoding: .utf8) ?? ""
        let firstLine = headerStr.split(separator: "\r\n").first ?? ""
        let parts = firstLine.split(separator: " ")
        let rawPath = parts.count >= 2 ? String(parts[1]) : "/"
        let path = rawPath.split(separator: "?", maxSplits: 1).first.map(String.init) ?? rawPath

        let bodyEnd = min(buf.count, end + contentLength)
        let bodyData = buf.count > end ? Data(buf[end..<bodyEnd]) : Data()
        let jsonBody = (try? JSONSerialization.jsonObject(with: bodyData)) as? [String: Any] ?? [:]

        let sem = DispatchSemaphore(value: 0)
        var payload: HTTPResponsePayload = .json(["ok": false, "error": "unhandled"])

        Task { @MainActor in
            self.host.recordActivity()
            payload = await self.dispatch(path: path, body: jsonBody)
            sem.signal()
        }
        sem.wait()

        switch payload {
        case .binary(let data, let contentType, let extraHeaders):
            sendResponse(fd: fd, status: 200, statusText: "OK", contentType: contentType, extraHeaders: extraHeaders, body: data)
        case .error(let status, let statusText, let message):
            let data = (try? JSONSerialization.data(withJSONObject: ["ok": false, "error": message])) ?? Data("{\"ok\":false}".utf8)
            sendResponse(fd: fd, status: status, statusText: statusText, contentType: "application/json", extraHeaders: [:], body: data)
        }
    }

    @MainActor
    private func dispatch(path: String, body: [String: Any]) async -> HTTPResponsePayload {
        switch path {
        case "/status":
            return .json(host.status())

        case "/heartbeat":
            if let newOwner = body["ownerPid"] as? Int {
                host.updateOwnerPid(Int32(newOwner))
            }
            return .json(["ok": true, "pid": Int(ProcessInfo.processInfo.processIdentifier)])

        case "/adopt":
            let newOwner = (body["ownerPid"] as? Int) ?? 0
            host.updateOwnerPid(Int32(newOwner))
            return .json(host.status())

        case "/navigate":
            let url = (body["url"] as? String) ?? DEFAULT_CLOUD_URL
            return .json(host.navigate(urlString: url))

        case "/reload":
            return .json(host.reload())

        case "/window_mode":
            let mode = (body["mode"] as? String) ?? "visible"
            let fullscreen = body["fullscreen"] as? Bool
            return .json(host.setWindowMode(mode, fullscreen: fullscreen))

        case "/probe":
            let res = await host.evalJS(
                "JSON.stringify({ probe: window.__m7aWebKitBridge ? window.__m7aWebKitBridge.probe() : null, entry: window.__m7aWebKitBridge ? window.__m7aWebKitBridge.entryState() : null })"
            )
            return .json(res)

        case "/capture":
            let cropNums = (body["crop"] as? [NSNumber])?.map { $0.doubleValue } ?? [0.0, 0.0, 1.0, 1.0]
            let format = (body["format"] as? String) ?? "jpeg"
            let quality = (body["quality"] as? NSNumber)?.doubleValue ?? 0.92
            let method = (body["method"] as? String) ?? "2d"
            return await host.captureFrame(crop: cropNums, format: format, quality: quality, method: method)

        case "/snapshot":
            return await host.takePageSnapshot()

        case "/eval":
            let script = (body["script"] as? String) ?? "null"
            if (body["async"] as? Bool) == true {
                return .json(await host.callAsyncJS(script))
            }
            return .json(await host.evalJS(script))

        case "/eval_login_frame":
            let script = (body["script"] as? String) ?? "null"
            return .json(await host.evalLoginFrame(script))

        case "/clipboard":
            let text = (body["text"] as? String) ?? ""
            return .json(host.setClipboard(text))

        case "/cookies":
            return .json(await host.getCookiesJSON())

        case "/flush_cookies":
            return .json(await host.flushCookies())

        case "/quit":
            let stopCloudGame = (body["stopGame"] as? Bool) ?? false
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) {
                self.host.gracefulQuit(stopCloudGame: stopCloudGame)
            }
            return .json(["ok": true, "quitting": true])

        default:
            return .error(status: 404, statusText: "Not Found", message: "unknown_path: \(path)")
        }
    }
}

// MARK: - CLI Argument Parsing & Entry Point

private let cliArgs = CommandLine.arguments

private func argValue(_ flag: String) -> String? {
    if let idx = cliArgs.firstIndex(of: flag), idx + 1 < cliArgs.count {
        return cliArgs[idx + 1]
    }
    let prefix = flag + "="
    for item in cliArgs {
        if item.hasPrefix(prefix) {
            return String(item.dropFirst(prefix.count))
        }
    }
    return nil
}

private func hasFlag(_ flag: String) -> Bool {
    return cliArgs.contains(flag)
}

if hasFlag("--version") {
    print("m7a-webview-host \(HOST_VERSION)")
    exit(0)
}

if hasFlag("--self-check") {
    let arch: String
    #if arch(arm64)
    arch = "arm64"
    #elseif arch(x86_64)
    arch = "x86_64"
    #else
    arch = "unknown"
    #endif
    let info: [String: Any] = [
        "ok": true,
        "version": HOST_VERSION,
        "arch": arch,
        "webkitAvailable": true,
    ]
    if let data = try? JSONSerialization.data(withJSONObject: info, options: [.sortedKeys]),
       let str = String(data: data, encoding: .utf8) {
        print(str)
    }
    exit(0)
}

let bridgePath = argValue("--bridge") ?? ""
guard !bridgePath.isEmpty, let bridgeSource = try? String(contentsOfFile: bridgePath, encoding: .utf8) else {
    fputs("[m7a-webview-host] ERROR: cannot read bridge script at '\(bridgePath)'\n", stderr)
    exit(1)
}

let portArg = UInt16(argValue("--port") ?? "0") ?? 0
let initialURL = argValue("--url") ?? DEFAULT_CLOUD_URL
let initialMode = (argValue("--mode") == "stealth") ? "stealth" : "visible"
let fullscreenFlag = hasFlag("--fullscreen")
let ephemeralFlag = hasFlag("--ephemeral")
let storeUUID = argValue("--store-uuid").flatMap { UUID(uuidString: $0) }
let ownerPidArg = Int32(argValue("--owner-pid") ?? "0") ?? 0
let sessionFilePath = argValue("--session-file")
let profileKey = argValue("--profile-key") ?? "default"
let generatedAuthToken = generateAuthTokenHex()

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    let bridgeSource: String
    let storeUUID: UUID?
    let ephemeral: Bool
    let portArg: UInt16
    let initialURL: String
    let initialMode: String
    let fullscreen: Bool
    let ownerPid: Int32
    let sessionFilePath: String?
    let profileKey: String
    let authToken: String

    var host: MacWebCloudHost?
    var server: LocalControlServer?
    private var sigTermSource: DispatchSourceSignal?
    private var sigIntSource: DispatchSourceSignal?

    init(
        bridgeSource: String,
        storeUUID: UUID?,
        ephemeral: Bool,
        portArg: UInt16,
        initialURL: String,
        initialMode: String,
        fullscreen: Bool,
        ownerPid: Int32,
        sessionFilePath: String?,
        profileKey: String,
        authToken: String
    ) {
        self.bridgeSource = bridgeSource
        self.storeUUID = storeUUID
        self.ephemeral = ephemeral
        self.portArg = portArg
        self.initialURL = initialURL
        self.initialMode = initialMode
        self.fullscreen = fullscreen
        self.ownerPid = ownerPid
        self.sessionFilePath = sessionFilePath
        self.profileKey = profileKey
        self.authToken = authToken
        super.init()
    }

    private func installMenus() {
        let mainMenu = NSMenu()

        let appMenuItem = NSMenuItem()
        mainMenu.addItem(appMenuItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "退出云·星穹铁道", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu

        let editMenuItem = NSMenuItem()
        mainMenu.addItem(editMenuItem)
        let editMenu = NSMenu(title: "Edit")
        editMenu.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu

        NSApp.mainMenu = mainMenu
    }

    private func installSignalHandlers() {
        Darwin.signal(SIGTERM, SIG_IGN)
        Darwin.signal(SIGINT, SIG_IGN)

        let termSrc = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        termSrc.setEventHandler { [weak self] in
            self?.host?.gracefulQuit(stopCloudGame: false)
        }
        termSrc.resume()
        self.sigTermSource = termSrc

        let intSrc = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        intSrc.setEventHandler { [weak self] in
            self?.host?.gracefulQuit(stopCloudGame: false)
        }
        intSrc.resume()
        self.sigIntSource = intSrc
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if let icon = loadBundledAppIcon() {
            NSApp.applicationIconImage = icon
        }
        installMenus()
        installSignalHandlers()

        let h = MacWebCloudHost(
            bridgeScriptSource: bridgeSource,
            storeUUID: storeUUID,
            ephemeral: ephemeral,
            initialMode: initialMode,
            fullscreen: fullscreen,
            ownerPid: ownerPid,
            sessionFilePath: sessionFilePath,
            profileKey: profileKey,
            authToken: authToken
        )
        self.host = h

        do {
            let s = try LocalControlServer(port: portArg, authToken: authToken, host: h)
            s.start()
            self.server = s
            h.setBoundPort(s.port)

            let readyObj: [String: Any] = [
                "ready": true,
                "port": Int(s.port),
                "pid": Int(ProcessInfo.processInfo.processIdentifier),
                "token": authToken,
                "windowMode": initialMode,
            ]
            if let data = try? JSONSerialization.data(withJSONObject: readyObj, options: [.sortedKeys]) {
                var line = data
                line.append(0x0A)
                FileHandle.standardOutput.write(line)
                fflush(stdout)
            }
        } catch {
            fputs("[m7a-webview-host] ERROR: failed to bind HTTP server: \(error)\n", stderr)
            exit(1)
        }

        _ = h.navigate(urlString: initialURL)
    }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        guard let host, !host.isCurrentlyQuitting else {
            return .terminateNow
        }
        host.gracefulQuit(stopCloudGame: true, replyToTerminate: true)
        return .terminateLater
    }

    func applicationWillTerminate(_ notification: Notification) {
        removeOwnSessionFileIfMatching(path: sessionFilePath, expectedPid: ProcessInfo.processInfo.processIdentifier)
    }
}

MainActor.assumeIsolated {
    let app = NSApplication.shared
    app.setActivationPolicy(initialMode == "stealth" ? .accessory : .regular)
    let delegate = AppDelegate(
        bridgeSource: bridgeSource,
        storeUUID: storeUUID,
        ephemeral: ephemeralFlag,
        portArg: portArg,
        initialURL: initialURL,
        initialMode: initialMode,
        fullscreen: fullscreenFlag,
        ownerPid: ownerPidArg,
        sessionFilePath: sessionFilePath,
        profileKey: profileKey,
        authToken: generatedAuthToken
    )
    app.delegate = delegate
    app.run()
}
