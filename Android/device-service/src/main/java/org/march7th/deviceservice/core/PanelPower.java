package org.march7th.deviceservice.core;

import java.lang.reflect.Method;

/** 先解析全部面板和接口，再改变电源；荣耀不能试加载可能直接 abort 的 android_servers。 */
final class PanelPower {
    interface DisplayControlLoader {
        Class<?> load() throws ReflectiveOperationException;
    }

    private final Method setMode;
    private final Object[] tokens;

    private PanelPower(Method setMode, Object[] tokens) {
        this.setMode = setMode;
        this.tokens = tokens;
        for (Object token : tokens) {
            if (token == null) {
                throw new IllegalStateException("no physical display token");
            }
        }
    }

    static PanelPower resolve(int sdk, boolean honor, Class<?> surfaceControl, Class<?> binderType,
                              DisplayControlLoader loader) throws ReflectiveOperationException {
        Method setMode = surfaceControl.getMethod("setDisplayPowerMode", binderType, int.class);
        if (sdk < 34 || honor) {
            try {
                Object token;
                try {
                    token = surfaceControl.getMethod("getInternalDisplayToken").invoke(null);
                } catch (NoSuchMethodException missing) {
                    token = surfaceControl.getMethod("getBuiltInDisplay", int.class).invoke(null, 0);
                }
                return new PanelPower(setMode, new Object[]{token});
            } catch (NoSuchMethodException missing) {
                if (!honor) throw missing;
                // 部分荣耀固件保留了物理屏接口，也可以安全地使用。
            }
        }

        Method getIds;
        Method getToken;
        try {
            getIds = surfaceControl.getMethod("getPhysicalDisplayIds");
            getToken = surfaceControl.getMethod("getPhysicalDisplayToken", long.class);
        } catch (NoSuchMethodException missing) {
            if (honor) {
                throw new NoSuchMethodException("HONOR has no safe panel power API; android_servers loading skipped");
            }
            Class<?> displayControl = loader.load();
            getIds = displayControl.getMethod("getPhysicalDisplayIds");
            getToken = displayControl.getMethod("getPhysicalDisplayToken", long.class);
        }
        long[] ids = (long[]) getIds.invoke(null);
        if (ids == null || ids.length == 0) {
            throw new IllegalStateException("no physical display");
        }
        Object[] tokens = new Object[ids.length];
        for (int i = 0; i < ids.length; i++) {
            tokens[i] = getToken.invoke(null, ids[i]);
        }
        return new PanelPower(setMode, tokens);
    }

    void set(boolean on) throws ReflectiveOperationException {
        int mode = on ? 2 : 0; // POWER_MODE_NORMAL : POWER_MODE_OFF
        for (Object token : tokens) {
            setMode.invoke(null, token, mode);
        }
    }
}
