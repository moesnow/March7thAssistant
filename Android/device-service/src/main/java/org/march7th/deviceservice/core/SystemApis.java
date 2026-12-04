package org.march7th.deviceservice.core;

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
                    top == null ? null : top.getPackageName() + "/" + top.getClassName());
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
