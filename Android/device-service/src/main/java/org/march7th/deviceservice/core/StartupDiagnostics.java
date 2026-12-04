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
    private static final Pattern WINDOW_FIELDS = Pattern.compile(
            "(mDisplayId|taskId|mHasSurface|isOnScreen|isVisible|isReadyForDisplay\\(\\))=(\\d+|true|false)");
    private static final Pattern DISPLAY = Pattern.compile("Display: mDisplayId=(\\d+)");
    private static final Pattern LAYER = Pattern.compile(
            "^(?:[-+*]\\s*)?(?:(?:Output )?Layer|[a-zA-Z]+Layer)\\b");
    private static final Pattern BUFFER = Pattern.compile(
            "\\b(?:composition type|slot|isVisible|buffer|frame|frameNumber|activeBuffer)\\s*=\\s*"
                    + "(?:\\[[^\\]]{0,80}\\]|[-\\w.]+)", Pattern.CASE_INSENSITIVE);

    private StartupDiagnostics() {}

    static JSONObject collect(JSONObject out, JSONObject watchdog, int displayId) throws JSONException {
        return collect(out, watchdog, displayId, Long.MAX_VALUE);
    }

    static JSONObject collect(JSONObject out, JSONObject watchdog, int displayId, long deadline) throws JSONException {
        if (watchdog == null || displayId < 0 || watchdog.optInt("target_display_id", -1) != displayId) return out;
        String pkg = watchdog.getString("package");
        String windows = dump(out, "window", deadline, "dumpsys", "-t", "1", "window", pkg);
        out.put("windows", gameWindows(windows, pkg));

        // 服务端只保留目标游戏层的渲染字段，限制系统 dump 占用的内存。
        String layers = dump(out, "layers", deadline, "sh", "-c", "dumpsys -t 1 SurfaceFlinger | head -c 1048576");
        out.put("game_layers", gameLayers(layers, pkg));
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
