package org.march7th.deviceservice.core;

import java.lang.reflect.Method;

/**
 * IPowerManager 的 userActivity 与 wakeUp 精确反射解析与调用。
 *
 * 不使用 Class.getMethods() 无序遍历，按精确参数签名匹配 Android 10–17 的方法重载。
 */
final class PowerControl {
    static final int DEFAULT_DISPLAY = 0;
    static final int USER_ACTIVITY_EVENT_OTHER = 0;
    static final int WAKE_REASON_APPLICATION = 2;

    private PowerControl() {
    }

    /**
     * 解析 IPowerManager.userActivity：
     * Android 12+ 优先 4 参 (int displayId, long time, int event, int flags)；
     * Android 10–11 回退 3 参 (long time, int event, int flags)。
     */
    static Method resolveUserActivity(Class<?> powerManagerApi) throws NoSuchMethodException {
        try {
            return powerManagerApi.getMethod("userActivity", int.class, long.class, int.class, int.class);
        } catch (NoSuchMethodException older) {
            return powerManagerApi.getMethod("userActivity", long.class, int.class, int.class);
        }
    }

    static void invokeUserActivity(Object powerManager, Method method, long nowUptimeMs, int flags)
            throws ReflectiveOperationException {
        int params = method.getParameterTypes().length;
        if (params == 4) {
            method.invoke(powerManager, DEFAULT_DISPLAY, nowUptimeMs, USER_ACTIVITY_EVENT_OTHER, flags);
        } else if (params == 3) {
            method.invoke(powerManager, nowUptimeMs, USER_ACTIVITY_EVENT_OTHER, flags);
        } else {
            throw new NoSuchMethodException("unexpected userActivity arity: " + params);
        }
    }

    /**
     * 解析 IPowerManager.wakeUp：
     * Android 10–17 标准 4 参 (long time, int reason, String details, String opPackageName)；
     * 兼容旧版/定制 ROM 的 3 参 (long time, String details, String opPackageName)。
     */
    static Method resolveWakeUp(Class<?> powerManagerApi) throws NoSuchMethodException {
        try {
            return powerManagerApi.getMethod("wakeUp", long.class, int.class, String.class, String.class);
        } catch (NoSuchMethodException older) {
            return powerManagerApi.getMethod("wakeUp", long.class, String.class, String.class);
        }
    }

    static void invokeWakeUp(Object powerManager, Method method, long nowUptimeMs,
                             int reason, String details, String opPackageName)
            throws ReflectiveOperationException {
        int params = method.getParameterTypes().length;
        if (params == 4) {
            method.invoke(powerManager, nowUptimeMs, reason, details, opPackageName);
        } else if (params == 3) {
            method.invoke(powerManager, nowUptimeMs, details, opPackageName);
        } else {
            throw new NoSuchMethodException("unexpected wakeUp arity: " + params);
        }
    }
}
