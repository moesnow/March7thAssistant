package org.march7th.deviceservice.core;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.io.FileInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 启动或运行判定无画面时取一次系统侧证据。ROM 的文本格式差异只影响诊断字段。 */
final class StartupDiagnostics {
    private static final Pattern PACKAGE_SAFE = Pattern.compile("[A-Za-z0-9_.]+");
    private static final Pattern WINDOW_FIELDS = Pattern.compile(
            "(mDisplayId|taskId|mHasSurface|isOnScreen|isVisible|isReadyForDisplay\\(\\)"
                    + "|mRequestedWidth|mRequestedHeight|mGlobalScale|mInvGlobalScale|mSizeCompatScale"
                    + "|mFrame|mBounds|mAppBounds)="
                    + "(\\[[^\\]]{1,40}\\]\\[[^\\]]{1,40}\\]|\\[[^\\]]{1,40}\\]|\\d+(?:\\.\\d+)?|true|false)");
    private static final Pattern DISPLAY = Pattern.compile("Display: mDisplayId=(\\d+)");
    private static final Pattern LAYER = Pattern.compile(
            "^(?:[-+*]\\s*)?(?:(?:(?:Output )?Layer|[a-zA-Z]+Layer)\\b|SurfaceView\\[)");
    private static final Pattern BUFFER = Pattern.compile(
            "\\b(?:composition type|slot|isVisible|buffer|frame|frameNumber|activeBuffer"
                    + "|sourceCrop|displayFrame|destinationFrame|bufferSize|scalingMode)\\s*=\\s*"
                    + "(?:\\[[^\\]]{0,80}\\]|[-\\w.]+)", Pattern.CASE_INSENSITIVE);
    private static final Pattern BUFFER_SIZE_HINT = Pattern.compile(
            "\\b(?:activeBuffer|bufferSize|buffer)\\b", Pattern.CASE_INSENSITIVE);
    private static final Pattern BUFFER_DIMS = Pattern.compile("(?<!\\w)(\\d{3,4})\\s*[xX]\\s*(\\d{3,4})(?!\\w)");
    private static final Pattern RECT_BOUNDS = Pattern.compile("\\[(\\d+),(\\d+)\\]\\[(\\d+),(\\d+)\\]");
    private static final Pattern DOWNSCALE_FACTOR = Pattern.compile(
            "(?i)\\b(?:downscaleFactor|downscale)\\s*=\\s*(\\d+(?:\\.\\d+)?)");
    private static final Pattern GAME_MODE_VALUE = Pattern.compile(
            "(?i)\\bgameMode\\s*=\\s*([\\w-]+)");
    private static final String READ_DISPLAY_SETTINGS_CMD =
            "printf 'low_power=%s\\n' \"$(settings get global low_power 2>/dev/null)\"; "
                    + "printf 'low_resolution_switch=%s\\n' \"$(settings get global low_resolution_switch 2>/dev/null)\"; "
                    + "printf 'night_display=%s\\n' \"$(settings get secure night_display_activated 2>/dev/null)\"; "
                    + "printf 'coloros_eyeprotect=%s\\n' \"$(settings get system coloros_eyeprotect_enable 2>/dev/null)\"; "
                    + "printf 'eyeprotect=%s\\n' \"$(settings get system eyeprotect_enable 2>/dev/null)\"; "
                    + "printf 'oplus_eyeprotect=%s\\n' \"$(settings get system oplus_customize_eye_protect_enable 2>/dev/null)\"; "
                    + "printf 'oplus_res_adjust=%s\\n' \"$(settings get system oplus_customize_screen_resolution_adjust 2>/dev/null)\"; "
                    + "printf 'oplus_power_save=%s\\n' \"$(settings get global oplus_customize_power_save_mode 2>/dev/null)\"; "
                    + "printf 'honor_eyeprotect=%s\\n' \"$(settings get system eyes_protection_mode 2>/dev/null)\"; "
                    + "printf 'honor_rog_feature=%s\\n' \"$(settings get global rog_feature 2>/dev/null)\"; "
                    + "printf 'vivo_eyeprotect=%s\\n' \"$(settings get system night_pearl_reading_mode 2>/dev/null)\"; "
                    + "printf 'vivo_power_save=%s\\n' \"$(settings get system power_save_type 2>/dev/null)\"; "
                    + "printf 'vivo_res_switch=%s\\n' \"$(settings get global vivo_screen_resolution 2>/dev/null)\"; "
                    + "printf 'samsung_eyeprotect=%s\\n' \"$(settings get system blue_light_filter 2>/dev/null)\"; "
                    + "printf 'display_size_forced=%s\\n' \"$(settings get global display_size_forced 2>/dev/null)\"; "
                    + "printf 'font_scale=%s\\n' \"$(settings get system font_scale 2>/dev/null)\"";

    private StartupDiagnostics() {}

    static JSONObject collect(JSONObject out, JSONObject watchdog, int displayId) throws JSONException {
        return collect(out, watchdog, displayId, Long.MAX_VALUE);
    }

    static JSONObject collect(JSONObject out, JSONObject watchdog, int displayId, long deadline) throws JSONException {
        if (watchdog == null || displayId < 0 || watchdog.optInt("target_display_id", -1) != displayId) return out;
        String pkg = watchdog.getString("package");
        String windows = dump(out, "window", deadline, "dumpsys", "-t", "1", "window", pkg);
        JSONArray parsedWindows = gameWindows(windows, pkg);
        out.put("windows", parsedWindows);
        String smallBounds = detectSmallWindowBounds(parsedWindows, displayId);
        if (smallBounds != null) {
            out.put("small_window_bounds", smallBounds);
        }

        // 服务端只保留目标游戏层的渲染字段，限制系统 dump 占用的内存。
        String layers = dump(out, "layers", deadline, "sh", "-c", "dumpsys -t 1 SurfaceFlinger | head -c 1048576");
        out.put("game_layers", gameLayers(layers, pkg));
        JSONArray buffers = gameBufferSizes(layers, pkg);
        if (buffers.length() > 0) {
            out.put("game_buffers", buffers);
        }
        int pid = watchdog.optInt("pid", -1);
        if (pid > 0) {
            out.put("process_state", readProcessState(pid, pkg));
            String errors = dump(out, "logcat", deadline, "logcat", "-d", "-t", "80", "--pid=" + pid, "-v", "brief",
                    "BLASTBufferQueue:W", "BufferQueueProducer:W", "BufferQueueConsumer:W", "libEGL:W",
                    "OpenGLRenderer:W", "SurfaceView:W", "*:S");
            JSONArray recent = new JSONArray();
            for (String line : errors.split("\n")) {
                if ((line.startsWith("W/") || line.startsWith("E/")) && recent.length() < 8) {
                    recent.put(line.substring(0, Math.min(line.length(), 240)));
                }
            }
            out.put("graphics_warnings", recent);
        }
        // 最后读取焦点，供单次恢复在注入前判断；缺字段不能当成没有焦点。
        return collectFocus(out, pkg, displayId, deadline);
    }

    /** 仅在 startup_evidence 取证时补充只读游戏模式与显示设置；绝不修改任何系统开关。 */
    static JSONObject collectDisplayEvidence(JSONObject out, JSONObject watchdog, long deadline) throws JSONException {
        if (watchdog == null) return out;
        String pkg = watchdog.optString("package", "");
        JSONObject gameMode = new JSONObject();
        if (PACKAGE_SAFE.matcher(pkg).matches()) {
            String overlay = dump(out, "game_overlay", deadline, "device_config", "get", "game_overlay", pkg);
            parseGameOverlay(gameMode, overlay);
            String gameDump = dump(out, "game_service", deadline, "dumpsys", "-t", "1", "game");
            parseGameDump(gameMode, gameDump, pkg);
        }
        if (gameMode.length() > 0) {
            out.put("game_mode", gameMode);
        }
        String rawSettings = dump(out, "display_settings", deadline, "sh", "-c", READ_DISPLAY_SETTINGS_CMD);
        JSONObject settings = parseDisplaySettings(rawSettings);
        if (settings.length() > 0) {
            out.put("display_settings", settings);
        }
        return out;
    }

    static JSONObject collectFocus(JSONObject out, String pkg, int displayId) throws JSONException {
        return collectFocus(out, pkg, displayId, Long.MAX_VALUE);
    }

    static JSONObject collectFocus(JSONObject out, String pkg, int displayId, long deadline) throws JSONException {
        String displays = dump(out, "focus", deadline, "dumpsys", "-t", "1", "window", "displays");
        return out.put("target_window_focus", windowFocus(displays, pkg, displayId));
    }

    static String windowFocus(String dump, String pkg, int displayId) {
        boolean target = false;
        int indent = -1;
        for (String line : dump.split("\n")) {
            String content = line.trim();
            Matcher id = DISPLAY.matcher(content);
            if (id.find()) {
                target = Integer.toString(displayId).equals(id.group(1));
                indent = line.indexOf(content);
            } else if (!content.isEmpty() && (line.indexOf(content) < indent || content.startsWith("WINDOW MANAGER"))) {
                target = false;
            }
            if (target && content.startsWith("mCurrentFocus=")) {
                return content.contains(pkg + "/") ? "game" : content.endsWith("=null") ? "none" : "other";
            }
        }
        return "unknown";
    }

    static JSONArray gameWindows(String dump, String pkg) throws JSONException {
        JSONArray windows = new JSONArray();
        JSONObject window = null;
        int indent = -1;
        Pattern component = Pattern.compile(Pattern.quote(pkg) + "/[a-zA-Z0-9_.$]+");
        for (String line : dump.split("\n")) {
            String content = line.trim();
            if (content.startsWith("Window #")) {
                Matcher name = component.matcher(line);
                window = name.find() && windows.length() < 12 ? new JSONObject().put("activity", name.group()) : null;
                indent = line.indexOf(content);
                if (window != null) windows.put(window);
            } else if (!content.isEmpty() && line.indexOf(content) <= indent) {
                // Window 结束后的全局字段、缓存和厂商区段不属于这个窗口。
                window = null;
            } else if (window != null) {
                Matcher field = WINDOW_FIELDS.matcher(line);
                while (field.find()) window.put(field.group(1), field.group(2));
            }
        }
        return windows;
    }

    /** 检查目标虚拟屏上的游戏窗口是否被压缩为明显小于 1280x720 的自由小窗/缩框。 */
    static String detectSmallWindowBounds(JSONArray windows, int targetDisplayId) {
        if (windows == null) return null;
        String target = Integer.toString(targetDisplayId);
        for (int i = 0; i < windows.length(); i++) {
            JSONObject win = windows.optJSONObject(i);
            if (win == null) continue;
            if (targetDisplayId >= 0 && win.has("mDisplayId") && !target.equals(win.optString("mDisplayId", ""))) {
                continue;
            }
            for (String key : new String[]{"mBounds", "mFrame", "mAppBounds"}) {
                String raw = win.optString(key, "");
                Matcher m = RECT_BOUNDS.matcher(raw);
                if (!m.find()) continue;
                try {
                    int w = Integer.parseInt(m.group(3)) - Integer.parseInt(m.group(1));
                    int h = Integer.parseInt(m.group(4)) - Integer.parseInt(m.group(2));
                    if (w >= 100 && h >= 100 && (w < 1100 || h < 620)) {
                        return w + "x" + h;
                    }
                } catch (NumberFormatException ignored) {
                }
            }
        }
        return null;
    }

    static JSONObject gameLayers(String dump, String pkg) throws JSONException {
        JSONObject layers = new JSONObject();
        String layer = null;
        int indent = 0;
        for (String line : dump.split("\n")) {
            String content = line.trim();
            if (LAYER.matcher(content).find()) {
                layer = content.contains(pkg + "/") ? content.substring(0, Math.min(content.length(), 220)) : null;
                indent = line.indexOf(content);
            } else if (content.isEmpty() || line.indexOf(content) <= indent) {
                layer = null;
            } else if (layer != null) {
                Matcher field = BUFFER.matcher(content);
                while (field.find()) {
                    if (!layers.has(layer) && layers.length() < 12) layers.put(layer, new JSONArray());
                    JSONArray fields = layers.optJSONArray(layer);
                    if (fields != null && fields.length() < 12) fields.put(field.group());
                }
            }
        }
        return layers;
    }

    /** 提取目标游戏 SurfaceFlinger 图层上的实际 buffer 宽高（如 960x540），辅助识别系统降分辨率。 */
    static JSONArray gameBufferSizes(String dump, String pkg) {
        JSONArray sizes = new JSONArray();
        if (dump == null || pkg == null || pkg.isEmpty()) return sizes;
        String layer = null;
        int indent = 0;
        java.util.LinkedHashSet<String> seen = new java.util.LinkedHashSet<>();
        for (String line : dump.split("\n")) {
            String content = line.trim();
            if (LAYER.matcher(content).find()) {
                layer = content.contains(pkg + "/") ? content : null;
                indent = line.indexOf(content);
            } else if (content.isEmpty() || line.indexOf(content) <= indent) {
                layer = null;
            } else if (layer != null && BUFFER_SIZE_HINT.matcher(content).find()) {
                Matcher dims = BUFFER_DIMS.matcher(content);
                while (dims.find() && seen.size() < 6) {
                    int w = Integer.parseInt(dims.group(1));
                    int h = Integer.parseInt(dims.group(2));
                    if (w >= 100 && w <= 8192 && h >= 100 && h <= 8192) {
                        seen.add(w + "x" + h);
                    }
                }
            }
        }
        for (String size : seen) sizes.put(size);
        return sizes;
    }

    static void parseGameOverlay(JSONObject out, String raw) throws JSONException {
        if (raw == null) return;
        String trimmed = raw.trim();
        if (trimmed.isEmpty() || "null".equalsIgnoreCase(trimmed)
                || trimmed.startsWith("Permission Denial") || trimmed.startsWith("SecurityException")) {
            return;
        }
        out.put("game_overlay", trimmed.substring(0, Math.min(trimmed.length(), 240)));
        Matcher factor = DOWNSCALE_FACTOR.matcher(trimmed);
        if (factor.find()) {
            try {
                double value = Double.parseDouble(factor.group(1));
                if (value > 0.0 && value <= 2.0) {
                    out.put("downscale_factor", value);
                }
            } catch (NumberFormatException ignored) {
            }
        }
    }

    static void parseGameDump(JSONObject out, String dump, String pkg) throws JSONException {
        if (dump == null || pkg == null || pkg.isEmpty()) return;
        StringBuilder snippet = new StringBuilder();
        int follow = 0;
        for (String rawLine : dump.split("\n")) {
            String line = rawLine.trim();
            if (line.isEmpty()) continue;
            boolean matchedPkg = line.contains(pkg);
            if (matchedPkg) {
                follow = 3;
            } else if (follow > 0) {
                follow--;
            } else {
                continue;
            }
            if (!out.has("downscale_factor")) {
                Matcher factor = DOWNSCALE_FACTOR.matcher(line);
                if (factor.find()) {
                    try {
                        double value = Double.parseDouble(factor.group(1));
                        if (value > 0.0 && value <= 2.0) out.put("downscale_factor", value);
                    } catch (NumberFormatException ignored) {
                    }
                }
            }
            if (!out.has("mode")) {
                Matcher mode = GAME_MODE_VALUE.matcher(line);
                if (mode.find()) out.put("mode", mode.group(1));
            }
            if (snippet.length() < 300) {
                if (snippet.length() > 0) snippet.append(" | ");
                snippet.append(line, 0, Math.min(line.length(), 140));
            }
        }
        if (snippet.length() > 0) {
            out.put("dumpsys_game", snippet.substring(0, Math.min(snippet.length(), 300)));
        }
    }

    /** 只保留明确读到非空值的显示/省电设置；null 或空值直接省略，不把缺失当作关闭。 */
    static JSONObject parseDisplaySettings(String raw) throws JSONException {
        JSONObject settings = new JSONObject();
        if (raw == null || raw.isEmpty()) return settings;
        for (String line : raw.split("\n")) {
            int eq = line.indexOf('=');
            if (eq <= 0) continue;
            String key = line.substring(0, eq).trim();
            String value = line.substring(eq + 1).trim();
            if (key.isEmpty() || value.isEmpty() || "null".equalsIgnoreCase(value)
                    || value.contains("Exception") || value.contains("Permission Denial")) {
                continue;
            }
            settings.put(key, value.substring(0, Math.min(value.length(), 64)));
        }
        return settings;
    }

    static JSONObject readProcessState(int pid, String expectedPkg) throws JSONException {
        JSONObject info = new JSONObject().put("pid", pid);
        try {
            String cmdline = readSmallFile("/proc/" + pid + "/cmdline");
            int end = cmdline.indexOf('\0');
            String name = (end < 0 ? cmdline : cmdline.substring(0, end)).trim();
            if (expectedPkg != null && !expectedPkg.isEmpty() && !expectedPkg.equals(name)) {
                return info.put("status", "pid_mismatch")
                        .put("name", name.substring(0, Math.min(name.length(), 120)));
            }
            info.put("status", "ok");
            String stat = readSmallFileOrNull("/proc/" + pid + "/stat");
            String state = parseProcStatState(stat);
            if (state != null) info.put("state", state);
            String wchan = cleanToken(readSmallFileOrNull("/proc/" + pid + "/wchan"), 80);
            if (wchan != null) info.put("wchan", wchan);
            String cgroup = readSmallFileOrNull("/proc/" + pid + "/cgroup");
            if (cgroup != null) {
                JSONArray groups = parseCgroups(cgroup);
                if (groups.length() > 0) info.put("cgroup", groups);
                String v2Path = cgroupV2Path(cgroup);
                if (v2Path != null) {
                    String prefix = "/sys/fs/cgroup" + v2Path;
                    Integer frozen = parseCgroupFrozen(readSmallFileOrNull(prefix + "/cgroup.events"));
                    if (frozen != null) info.put("cgroup_frozen", frozen);
                    Integer freeze = parseBinaryFlag(readSmallFileOrNull(prefix + "/cgroup.freeze"));
                    if (freeze != null) info.put("cgroup_freeze", freeze);
                }
            }
        } catch (IOException | RuntimeException e) {
            info.put("status", "unavailable").put("error", Logger.describe(e));
        }
        return info;
    }

    static String parseProcStatState(String stat) {
        if (stat == null) return null;
        int close = stat.lastIndexOf(')');
        if (close < 0 || close + 2 >= stat.length()) return null;
        String tail = stat.substring(close + 1).trim();
        if (tail.isEmpty()) return null;
        int space = tail.indexOf(' ');
        String state = space < 0 ? tail : tail.substring(0, space);
        return state.length() == 1 ? state : null;
    }

    static JSONArray parseCgroups(String text) {
        JSONArray groups = new JSONArray();
        if (text == null) return groups;
        for (String raw : text.split("\n")) {
            String line = raw.trim();
            if (line.isEmpty()) continue;
            groups.put(line.substring(0, Math.min(line.length(), 120)));
            if (groups.length() >= 6) break;
        }
        return groups;
    }

    static String cgroupV2Path(String text) {
        if (text == null) return null;
        for (String raw : text.split("\n")) {
            String line = raw.trim();
            if (!line.startsWith("0::/")) continue;
            String path = line.substring(3);
            if (path.length() > 160 || path.contains("..") || path.indexOf('\0') >= 0 || path.contains(" ")) {
                return null;
            }
            return "/".equals(path) ? "" : path;
        }
        return null;
    }

    static Integer parseCgroupFrozen(String events) {
        if (events == null) return null;
        for (String raw : events.split("\n")) {
            String line = raw.trim();
            if (!line.startsWith("frozen ")) continue;
            return parseBinaryFlag(line.substring(7));
        }
        return null;
    }

    static Integer parseBinaryFlag(String text) {
        if (text == null) return null;
        String trimmed = text.trim();
        if ("0".equals(trimmed)) return 0;
        if ("1".equals(trimmed)) return 1;
        return null;
    }

    private static String cleanToken(String text, int maxLen) {
        if (text == null) return null;
        String cleaned = text.replace('\0', ' ').trim();
        if (cleaned.isEmpty()) return null;
        return cleaned.substring(0, Math.min(cleaned.length(), maxLen));
    }

    private static String readSmallFileOrNull(String path) {
        try {
            return readSmallFile(path);
        } catch (IOException | RuntimeException ignored) {
            return null;
        }
    }

    private static String readSmallFile(String path) throws IOException {
        byte[] buffer = new byte[4096];
        try (FileInputStream input = new FileInputStream(path)) {
            int count = input.read(buffer);
            if (count <= 0) return "";
            return new String(buffer, 0, count, StandardCharsets.UTF_8);
        }
    }

    private static String dump(JSONObject out, String field, long deadline, String... command) throws JSONException {
        try {
            long remaining = deadline - android.os.SystemClock.elapsedRealtime();
            if (remaining <= 0 || Thread.currentThread().isInterrupted()) {
                out.put(field + "_error", remaining <= 0 ? "deadline" : "stopped");
                return "";
            }
            Shell.Result result = Shell.run(Math.min(1200, remaining), command);
            if (result.ok()) return result.stdout;
            out.put(field + "_error", "exit=" + result.exitCode);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch (Exception e) {
            out.put(field + "_error", Logger.describe(e));
        }
        return "";
    }
}
