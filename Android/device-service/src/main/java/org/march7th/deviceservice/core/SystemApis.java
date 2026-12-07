package org.march7th.deviceservice.core;

import android.app.ActivityManager;
import android.content.ComponentName;
import android.os.Build;
import android.os.IBinder;
import android.os.Process;
import android.os.SystemClock;

import org.json.JSONException;
import org.json.JSONObject;
import org.march7th.deviceservice.protocol.StackEntry;

import java.io.File;
import java.io.FileInputStream;
import java.io.IOException;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 通过反射调用的系统隐藏接口，集中放在这里，按系统版本分支。
 *
 * 实机验证过的只有 Android 10（Redmi Note 7，MIUI 12.5）；Android 12 在 MuMu 模拟器上验证过。
 * 标着“未在实机验证”的分支参照 scrcpy（Apache-2.0）的做法编写。
 */
final class SystemApis {
    private static Object activityTaskManager;
    private static Object windowManager;
    private static Object powerManager;
    private static Object displayManagerGlobal;
    private static Method userActivityMethod;
    private static Method wakeUpMethod;

    private static final Pattern STATUS_UID_PATTERN = Pattern.compile("(?m)^Uid:\\s+(\\d+)");
    private static final Pattern WINDOW_DISPLAY_ID = Pattern.compile("\\bmDisplayId=(\\d+)");
    private static final Pattern WINDOW_TASK_ID = Pattern.compile("\\btaskId=(\\d+)");
    private static final Pattern WINDOW_OWNER_UID = Pattern.compile("\\bmOwnerUid=(\\d+)");
    private static final Pattern WINDOW_SESSION = Pattern.compile("mSession=Session\\{[^}]+\\s+(\\d+):(\\d+)\\}");

    /** 同包候选进程快照，用于多同名进程消歧与目标 UID/窗口绑定。 */
    static final class ProcessCandidate {
        final int pid;
        final int uid;
        final int userId;
        final String name;
        final int importance;
        final String source;

        ProcessCandidate(int pid, int uid, String name, int importance, String source) {
            this.pid = pid;
            this.uid = uid;
            this.userId = uid >= 0 ? uid / 100000 : -1;
            this.name = name;
            this.importance = importance;
            this.source = source;
        }

        JSONObject toJson() throws JSONException {
            JSONObject out = new JSONObject().put("pid", pid).put("name", name).put("source", source);
            if (uid >= 0) {
                out.put("uid", uid).put("user_id", userId);
            }
            if (importance >= 0) {
                out.put("importance", importance);
            }
            return out;
        }
    }

    private SystemApis() {
    }

    static IBinder service(String name) throws ReflectiveOperationException {
        return (IBinder) Class.forName("android.os.ServiceManager").getMethod("getService", String.class).invoke(null, name);
    }

    static Object asInterface(String interfaceName, String serviceName) throws ReflectiveOperationException {
        IBinder binder = service(serviceName);
        if (binder == null) {
            throw new IllegalStateException("system service not found: " + serviceName);
        }
        return Class.forName(interfaceName + "$Stub").getMethod("asInterface", IBinder.class).invoke(null, binder);
    }

    private static Method method(String className, String name, Class<?>... types) throws ReflectiveOperationException {
        return Class.forName(className).getMethod(name, types);
    }

    // ---- 进程 ----

    /** 读 /proc/&lt;pid&gt;/cmdline 的第一个参数，进程不存在时返回 null。 */
    static String processName(int pid) {
        byte[] buffer = new byte[256];
        try (FileInputStream in = new FileInputStream("/proc/" + pid + "/cmdline")) {
            int n = in.read(buffer);
            if (n <= 0) {
                return null;
            }
            int end = 0;
            while (end < n && buffer[end] != 0) {
                end++;
            }
            return new String(buffer, 0, end, StandardCharsets.UTF_8);
        } catch (IOException e) {
            return null;
        }
    }

    /** 读 /proc/&lt;pid&gt;/stat 的单字符进程状态（R/S/D/Z/X 等），不可用时返回 null。 */
    static String processStatState(int pid) {
        byte[] buffer = new byte[1024];
        try (FileInputStream in = new FileInputStream("/proc/" + pid + "/stat")) {
            int n = in.read(buffer);
            if (n <= 0) return null;
            String stat = new String(buffer, 0, n, StandardCharsets.UTF_8);
            int close = stat.lastIndexOf(')');
            if (close < 0 || close + 2 >= stat.length()) return null;
            String tail = stat.substring(close + 1).trim();
            if (tail.isEmpty()) return null;
            int space = tail.indexOf(' ');
            String state = space < 0 ? tail : tail.substring(0, space);
            return state.length() == 1 ? state : null;
        } catch (IOException e) {
            return null;
        }
    }

    /** 读 /proc/&lt;pid&gt;/status 的真实 UID，不可用时返回 -1。 */
    static int processUid(int pid) {
        byte[] buffer = new byte[2048];
        try (FileInputStream in = new FileInputStream("/proc/" + pid + "/status")) {
            int n = in.read(buffer);
            if (n <= 0) return -1;
            String text = new String(buffer, 0, n, StandardCharsets.UTF_8);
            Matcher uid = STATUS_UID_PATTERN.matcher(text);
            if (uid.find()) {
                return Integer.parseInt(uid.group(1));
            }
        } catch (IOException | NumberFormatException ignored) {
        }
        return -1;
    }

    /** 优先通过 ActivityManager Binder 列出同名进程（含 UID 与 importance），不可用时回退 /proc。 */
    static List<ProcessCandidate> runningProcesses(String name) {
        List<ProcessCandidate> result = new ArrayList<>();
        try {
            Object manager = asInterface("android.app.IActivityManager", "activity");
            Object value = manager.getClass().getMethod("getRunningAppProcesses").invoke(manager);
            if (value instanceof List<?>) {
                for (Object item : (List<?>) value) {
                    ActivityManager.RunningAppProcessInfo process = (ActivityManager.RunningAppProcessInfo) item;
                    if (name.equals(process.processName) && process.pid > 0) {
                        result.add(new ProcessCandidate(process.pid, process.uid, process.processName,
                                process.importance, "activity_manager"));
                    }
                }
                if (!result.isEmpty()) {
                    return result;
                }
            }
        } catch (ReflectiveOperationException | RuntimeException e) {
            Logger.w("getRunningAppProcesses failed, falling back to /proc", e);
        }
        String[] entries = new File("/proc").list();
        if (entries == null) {
            return result;
        }
        for (String entry : entries) {
            if (entry.isEmpty() || entry.charAt(0) < '0' || entry.charAt(0) > '9') {
                continue;
            }
            int pid;
            try {
                pid = Integer.parseInt(entry);
            } catch (NumberFormatException e) {
                continue;
            }
            if (name.equals(processName(pid))) {
                result.add(new ProcessCandidate(pid, processUid(pid), name, -1, "proc"));
            }
        }
        return result;
    }

    /** 仅在多同名进程消歧或退出复核时按需查询目标屏窗口所属 PID/UID，不进入常规轮询热路径。 */
    static ProcessCandidate findWindowOwner(String packageName, int displayId, int taskId) {
        if (packageName == null || !packageName.matches("[A-Za-z0-9_.]+") || displayId < 0) {
            return null;
        }
        try {
            Shell.Result res = Shell.run(1200, "dumpsys", "-t", "1", "window", packageName);
            if (!res.ok()) return null;
            return parseWindowOwner(res.stdout, packageName, displayId, taskId);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        } catch (Exception e) {
            Logger.w("window owner probe failed", e);
            return null;
        }
    }

    static ProcessCandidate parseWindowOwner(String dump, String packageName, int displayId, int taskId) {
        if (dump == null || dump.isEmpty() || packageName == null || displayId < 0) return null;
        String prefix = packageName + "/";
        ProcessCandidate fallback = null;
        boolean inWindow = false;
        int indent = -1;
        int curDisplay = -1;
        int curTask = -1;
        int curPid = -1;
        int curUid = -1;
        boolean curVisible = false;
        boolean curHasSurface = false;

        String[] lines = dump.split("\n");
        for (int i = 0; i <= lines.length; i++) {
            String line = i < lines.length ? lines[i] : "";
            String content = line.trim();
            boolean startsWindow = i < lines.length && content.startsWith("Window #");
            boolean leavesWindow = i == lines.length || startsWindow
                    || (inWindow && !content.isEmpty() && line.indexOf(content) <= indent);
            if (inWindow && leavesWindow) {
                if (curDisplay == displayId && curPid > 0 && (taskId <= 0 || curTask <= 0 || curTask == taskId)) {
                    ProcessCandidate candidate = new ProcessCandidate(curPid, curUid, packageName, 100, "window_session");
                    if (curVisible || curHasSurface) {
                        return candidate;
                    }
                    if (fallback == null) {
                        fallback = candidate;
                    }
                }
                inWindow = false;
            }
            if (startsWindow) {
                if (line.contains(prefix)) {
                    inWindow = true;
                    indent = line.indexOf(content);
                    curDisplay = -1;
                    curTask = -1;
                    curPid = -1;
                    curUid = -1;
                    curVisible = false;
                    curHasSurface = false;
                }
            } else if (inWindow) {
                Matcher disp = WINDOW_DISPLAY_ID.matcher(line);
                if (disp.find()) curDisplay = parseIntOr(disp.group(1), curDisplay);
                Matcher task = WINDOW_TASK_ID.matcher(line);
                if (task.find()) curTask = parseIntOr(task.group(1), curTask);
                Matcher ownerUid = WINDOW_OWNER_UID.matcher(line);
                if (ownerUid.find()) curUid = parseIntOr(ownerUid.group(1), curUid);
                Matcher session = WINDOW_SESSION.matcher(line);
                if (session.find()) {
                    curPid = parseIntOr(session.group(1), curPid);
                    if (curUid < 0) curUid = parseIntOr(session.group(2), curUid);
                }
                if (line.contains("isVisible=true") || line.contains("isOnScreen=true")) curVisible = true;
                if (line.contains("mHasSurface=true")) curHasSurface = true;
            }
        }
        return fallback;
    }

    private static int parseIntOr(String text, int fallback) {
        try {
            return Integer.parseInt(text);
        } catch (NumberFormatException e) {
            return fallback;
        }
    }

    /** 按进程名找 pid，找不到返回 -1。shell 属于 readproc 组，能看到其他用户的进程。 */
    static int findProcess(String name) {
        String[] entries = new File("/proc").list();
        if (entries == null) {
            return -1;
        }
        for (String entry : entries) {
            if (entry.isEmpty() || entry.charAt(0) < '0' || entry.charAt(0) > '9') {
                continue;
            }
            int pid;
            try {
                pid = Integer.parseInt(entry);
            } catch (NumberFormatException e) {
                continue;
            }
            if (name.equals(processName(pid))) {
                return pid;
            }
        }
        return -1;
    }

    // ---- 显示器 ----

    private static synchronized Object displayManagerGlobal() throws ReflectiveOperationException {
        if (displayManagerGlobal == null) {
            displayManagerGlobal = method("android.hardware.display.DisplayManagerGlobal", "getInstance").invoke(null);
        }
        return displayManagerGlobal;
    }

    static int[] displayIds() throws ReflectiveOperationException {
        Object global = displayManagerGlobal();
        return (int[]) global.getClass().getMethod("getDisplayIds").invoke(global);
    }

    /** 读一个显示器的逻辑尺寸等信息，显示器不存在时返回 null。 */
    static JSONObject displayInfo(int displayId) throws ReflectiveOperationException, JSONException {
        Object global = displayManagerGlobal();
        Object info = global.getClass().getMethod("getDisplayInfo", int.class).invoke(global, displayId);
        if (info == null) {
            return null;
        }
        JSONObject json = new JSONObject();
        json.put("id", displayId);
        json.put("width", intField(info, "logicalWidth"));
        json.put("height", intField(info, "logicalHeight"));
        json.put("dpi", intField(info, "logicalDensityDpi"));
        json.put("rotation", intField(info, "rotation"));
        json.put("flags", intField(info, "flags"));
        json.put("state", intField(info, "state"));
        json.put("type", intField(info, "type"));
        Object name = field(info, "name");
        json.put("name", name == null ? JSONObject.NULL : name.toString());
        Object owner = field(info, "ownerPackageName");
        json.put("owner", owner == null ? JSONObject.NULL : owner.toString());
        return json;
    }

    private static Object field(Object target, String name) throws ReflectiveOperationException {
        Field field = target.getClass().getField(name);
        return field.get(target);
    }

    private static int intField(Object target, String name) throws ReflectiveOperationException {
        return target.getClass().getField(name).getInt(target);
    }

    private static int optIntField(Object target, String name, int fallback) {
        try {
            return target.getClass().getField(name).getInt(target);
        } catch (ReflectiveOperationException | RuntimeException e) {
            return fallback;
        }
    }

    // ---- 任务 ----

    static int currentUserId() throws ReflectiveOperationException {
        return (Integer) method("android.app.ActivityManager", "getCurrentUser").invoke(null);
    }

    static int packageUidForCurrentUser(String packageName) throws ReflectiveOperationException {
        return packageUid(packageName, currentUserId());
    }

    static int packageUid(String packageName, int userId) throws ReflectiveOperationException {
        String api = "android.content.pm.IPackageManager";
        Object manager = asInterface(api, "package");
        if (Build.VERSION.SDK_INT >= 33) {
            return (Integer) method(api, "getPackageUid", String.class, long.class, int.class)
                    .invoke(manager, packageName, 0L, userId);
        }
        return (Integer) method(api, "getPackageUid", String.class, int.class, int.class)
                .invoke(manager, packageName, 0, userId);
    }

    static boolean canControlPlayers(int uid) throws ReflectiveOperationException {
        String api = "android.content.pm.IPackageManager";
        return (Integer) method(api, "checkUidPermission", String.class, int.class)
                .invoke(asInterface(api, "package"), "android.permission.MODIFY_AUDIO_ROUTING", uid) == 0;
    }

    private static synchronized Object activityTaskManager() throws ReflectiveOperationException {
        if (activityTaskManager == null) {
            activityTaskManager = method("android.app.ActivityTaskManager", "getService").invoke(null);
        }
        return activityTaskManager;
    }

    /**
     * 列出全部任务栈。需要 MANAGE_ACTIVITY_STACKS（Android 10、11）或 MANAGE_ACTIVITY_TASKS（Android 12 起），shell 都有。
     *
     * Android 10、11：IActivityTaskManager.getAllStackInfos()，元素是 ActivityManager.StackInfo。
     * Android 12 起：getAllRootTaskInfos()，元素是 ActivityTaskManager.RootTaskInfo（未在实机验证，MuMu 上通过）。
     */
    static List<StackEntry> stacks() throws ReflectiveOperationException {
        Object service = activityTaskManager();
        Class<?> api = Class.forName("android.app.IActivityTaskManager");
        boolean rootTasks = Build.VERSION.SDK_INT >= 31;
        List<?> infos = (List<?>) api.getMethod(rootTasks ? "getAllRootTaskInfos" : "getAllStackInfos").invoke(service);
        List<StackEntry> result = new ArrayList<>();
        if (infos == null) {
            return result;
        }
        for (Object info : infos) {
            ComponentName top = (ComponentName) field(info, "topActivity");
            StackEntry entry = new StackEntry(
                    intField(info, rootTasks ? "taskId" : "stackId"),
                    intField(info, "displayId"),
                    (Boolean) field(info, "visible"),
                    top == null ? null : top.getPackageName() + "/" + top.getClassName(),
                    optIntField(info, "userId", -1));
            int[] ids = (int[]) field(info, rootTasks ? "childTaskIds" : "taskIds");
            String[] names = (String[]) field(info, rootTasks ? "childTaskNames" : "taskNames");
            for (int i = 0; ids != null && i < ids.length; i++) {
                entry.taskIds.add(ids[i]);
                entry.taskNames.add(names != null && i < names.length ? names[i] : null);
            }
            result.add(entry);
        }
        return result;
    }

    /**
     * 把任务栈移到另一个显示器。
     *
     * Android 10、11：moveStackToDisplay(stackId, displayId)。
     * Android 12 起：moveRootTaskToDisplay(rootTaskId, displayId)（未在实机验证，MuMu 上通过）。
     */
    static void moveStackToDisplay(int stackId, int displayId) throws ReflectiveOperationException {
        Object service = activityTaskManager();
        Class<?> api = Class.forName("android.app.IActivityTaskManager");
        Method move;
        try {
            move = api.getMethod("moveRootTaskToDisplay", int.class, int.class);
        } catch (NoSuchMethodException older) {
            move = api.getMethod("moveStackToDisplay", int.class, int.class);
        }
        move.invoke(service, stackId, displayId);
    }

    // ---- 电源与锁屏 ----

    private static synchronized Object windowManager() throws ReflectiveOperationException {
        if (windowManager == null) {
            windowManager = asInterface("android.view.IWindowManager", "window");
        }
        return windowManager;
    }

    private static synchronized Object powerManager() throws ReflectiveOperationException {
        if (powerManager == null) {
            powerManager = asInterface("android.os.IPowerManager", "power");
        }
        return powerManager;
    }

    static boolean keyguardLocked() throws ReflectiveOperationException {
        return (Boolean) method("android.view.IWindowManager", "isKeyguardLocked").invoke(windowManager());
    }

    /** 系统是否处于唤醒（可交互）状态。只关面板不改变这个状态。 */
    static boolean interactive() throws ReflectiveOperationException {
        return (Boolean) method("android.os.IPowerManager", "isInteractive").invoke(powerManager());
    }

    private static synchronized Method userActivityMethod() throws ReflectiveOperationException {
        if (userActivityMethod == null) {
            userActivityMethod = PowerControl.resolveUserActivity(Class.forName("android.os.IPowerManager"));
        }
        return userActivityMethod;
    }

    private static synchronized Method wakeUpMethod() throws ReflectiveOperationException {
        if (wakeUpMethod == null) {
            wakeUpMethod = PowerControl.resolveWakeUp(Class.forName("android.os.IPowerManager"));
        }
        return wakeUpMethod;
    }

    /** 预先解析 IPowerManager 实例与 userActivity 方法，供 keep_awake 同步探测。 */
    static void prepareUserActivity() throws ReflectiveOperationException {
        powerManager();
        userActivityMethod();
    }

    /**
     * 重置系统的息屏计时，是否影响亮度由 flags 决定。需要 DEVICE_POWER，shell 有。
     *
     * Android 12 起按精确 4 参签名 userActivity(displayId, time, event, flags) 解析，
     * Android 10、11 回退 3 参签名 userActivity(time, event, flags)。
     */
    static void userActivity(int flags) throws ReflectiveOperationException {
        PowerControl.invokeUserActivity(powerManager(), userActivityMethod(), SystemClock.uptimeMillis(), flags);
    }

    /**
     * 唤醒处于休眠状态的系统。调用失败时交由上层回退到 KEYCODE_WAKEUP。
     */
    static void wakeUp() throws ReflectiveOperationException {
        String opPackage = Process.myUid() == 0 ? "android" : ShellContext.PACKAGE;
        PowerControl.invokeWakeUp(powerManager(), wakeUpMethod(), SystemClock.uptimeMillis(),
                PowerControl.WAKE_REASON_APPLICATION, "m7a:keep_awake", opPackage);
    }

    /**
     * 只开关实体面板，不改变系统的唤醒状态。
     *
     * Android 10 到 13：SurfaceControl.getInternalDisplayToken() 加 setDisplayPowerMode()。
     * Android 14 起优先探测 SurfaceControl，再使用 DisplayControl。
     * 荣耀固件加载 android_servers 可能直接 abort，只用其保留的 SurfaceControl 接口。
     */
    static void setPanelPower(boolean on) throws ReflectiveOperationException {
        panelPower().set(on);
    }

    static PanelPower panelPower() throws ReflectiveOperationException {
        Class<?> surfaceControl = Class.forName("android.view.SurfaceControl");
        boolean honor = "HONOR".equalsIgnoreCase(Build.BRAND) || "HONOR".equalsIgnoreCase(Build.MANUFACTURER);
        return PanelPower.resolve(Build.VERSION.SDK_INT, honor, surfaceControl, IBinder.class, SystemApis::loadDisplayControl);
    }

    private static Class<?> loadDisplayControl() throws ReflectiveOperationException {
        if (DisplayControlHolder.FAILURE != null) {
            throw new ReflectiveOperationException("cannot initialize DisplayControl", DisplayControlHolder.FAILURE);
        }
        return DisplayControlHolder.TYPE;
    }

    /** Android 14+，未在实机验证。ART 不允许两个仍存活的类加载器加载同一个原生库。 */
    private static final class DisplayControlHolder {
        static final Class<?> TYPE;
        static final Throwable FAILURE;

        static {
            Class<?> type = null;
            Throwable failure = null;
            try {
                type = initializeDisplayControl();
            } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
                failure = e;
            }
            TYPE = type;
            FAILURE = failure;
        }
    }

    private static Class<?> initializeDisplayControl() throws ReflectiveOperationException {
        Class<?> factory = Class.forName("com.android.internal.os.ClassLoaderFactory");
        Method create = factory.getDeclaredMethod("createClassLoader", String.class, String.class, String.class,
                ClassLoader.class, int.class, boolean.class, String.class);
        ClassLoader loader = (ClassLoader) create.invoke(null, "/system/framework/services.jar", null, null,
                ClassLoader.getSystemClassLoader(), 0, true, null);
        Class<?> displayControl = loader.loadClass("com.android.server.display.DisplayControl");
        Method loadLibrary = Runtime.class.getDeclaredMethod("loadLibrary0", Class.class, String.class);
        loadLibrary.setAccessible(true);
        Logger.i("initializing DisplayControl with android_servers");
        loadLibrary.invoke(Runtime.getRuntime(), displayControl, "android_servers");
        return displayControl;
    }
}
