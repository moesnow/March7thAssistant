package org.march7th.deviceservice;

import android.net.LocalServerSocket;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;

import org.march7th.deviceservice.core.Logger;

import java.io.Closeable;
import java.io.FileDescriptor;
import java.io.FileNotFoundException;
import java.io.IOException;
import java.nio.file.AccessDeniedException;
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.Locale;

/**
 * 设备端实例锁与善后交接锁的公共策略：
 * 默认使用 /data/local/tmp 下的文件锁，保持与桌面 ADB、旧版进程和 Root 迁移的兼容；
 * 仅当 /data/local/tmp 不可用（ENOENT 且目标路径不是符号链接）时，回退到抽象命名空间 Unix 套接字。
 */
final class ServiceLocks {
    static final Path LOCK_DIR = Paths.get("/data/local/tmp");
    static final Path INSTANCE_LOCK_PATH = LOCK_DIR.resolve("m7a-device-service.lock");
    static final Path CLEANUP_LOCK_PATH = LOCK_DIR.resolve("m7a-device-service.cleanup.lock");
    static final String INSTANCE_SOCKET_NAME = "m7a-device-service.lock";
    static final String CLEANUP_SOCKET_NAME = "m7a-device-service.cleanup.lock";

    private ServiceLocks() {
    }

    static final class PathInfo {
        enum Kind {
            DIR,
            FILE,
            SYMLINK,
            OTHER,
            MISSING,
            ERROR
        }

        final Kind kind;
        final int mode;
        final int uid;
        final int gid;
        final String detail;

        private PathInfo(Kind kind, int mode, int uid, int gid, String detail) {
            this.kind = kind;
            this.mode = mode;
            this.uid = uid;
            this.gid = gid;
            this.detail = detail;
        }

        static PathInfo existing(Kind kind, int mode, int uid, int gid) {
            return new PathInfo(kind, mode & 07777, uid, gid, null);
        }

        static PathInfo missing() {
            return new PathInfo(Kind.MISSING, 0, -1, -1, null);
        }

        static PathInfo error(String detail) {
            return new PathInfo(Kind.ERROR, 0, -1, -1, detail);
        }

        boolean isMissing() {
            return kind == Kind.MISSING;
        }

        boolean isSymlink() {
            return kind == Kind.SYMLINK;
        }

        String describe() {
            switch (kind) {
                case MISSING:
                    return "missing(ENOENT)";
                case ERROR:
                    return "error(" + detail + ")";
                default:
                    return String.format(Locale.US, "%s(mode=%04o uid=%d gid=%d)",
                            kind.name().toLowerCase(Locale.US), mode, uid, gid);
            }
        }
    }

    interface Platform {
        PathInfo lstat(Path path);
        Closeable bindAbstractSocket(String name) throws IOException;
        boolean isEnoent(Throwable error);
        boolean isAddressInUse(Throwable error);
    }

    static Platform androidPlatform() {
        return AndroidPlatform.INSTANCE;
    }

    /** 仅在打开锁文件报 ENOENT，且确认锁路径不是软链接、父目录或目标确实不存在时回退。 */
    static boolean canFallbackToAbstractSocket(Path lockPath, IOException openError, Platform platform) {
        if (!isEnoent(openError, platform)) {
            return false;
        }
        PathInfo target = platform.lstat(lockPath);
        if (target.isSymlink()) {
            return false;
        }
        Path parent = lockPath.getParent();
        PathInfo parentInfo = parent == null ? PathInfo.missing() : platform.lstat(parent);
        return parentInfo.isMissing() || target.isMissing();
    }

    /** 汇总上级目录、锁目录和锁路径的 lstat 状态，便于日志与诊断上报区分缺失、软链接或权限问题。 */
    static String describePaths(Path lockPath, IOException openError, Platform platform) {
        Path parent = lockPath.getParent();
        Path grandParent = parent == null ? null : parent.getParent();
        StringBuilder out = new StringBuilder();
        if (grandParent != null && !grandParent.equals(grandParent.getRoot())) {
            out.append(grandParent).append('=').append(platform.lstat(grandParent).describe()).append(", ");
        }
        if (parent != null) {
            out.append(parent).append('=').append(platform.lstat(parent).describe()).append(", ");
        }
        Path fileName = lockPath.getFileName();
        out.append(fileName == null ? lockPath : fileName).append('=').append(platform.lstat(lockPath).describe());
        if (openError != null) {
            out.append(", open=").append(Logger.describe(openError));
        }
        return out.toString().replace('\r', ' ').replace('\n', ' ');
    }

    static boolean isEnoent(Throwable error, Platform platform) {
        for (Throwable current = error; current != null; current = current.getCause()) {
            if (current instanceof NoSuchFileException) {
                return true;
            }
            if (current instanceof AccessDeniedException) {
                return false;
            }
            if (platform.isEnoent(current)) {
                return true;
            }
            if (current instanceof FileNotFoundException) {
                String message = current.getMessage();
                if (message != null && (message.contains("ENOENT") || message.contains("No such file or directory"))) {
                    return true;
                }
            }
        }
        return false;
    }

    static boolean isAddressInUse(Throwable error, Platform platform) {
        for (Throwable current = error; current != null; current = current.getCause()) {
            if (platform.isAddressInUse(current)) {
                return true;
            }
            String message = current.getMessage();
            if (message != null && (message.contains("EADDRINUSE")
                    || message.toLowerCase(Locale.US).contains("address already in use"))) {
                return true;
            }
        }
        return false;
    }

    /** Android 平台调用隔离在嵌套类内，避免桌面 JVM 单测加载 android.system / android.net 类。 */
    private static final class AndroidPlatform implements Platform {
        static final AndroidPlatform INSTANCE = new AndroidPlatform();

        @Override
        public PathInfo lstat(Path path) {
            try {
                StructStat st = Os.lstat(path.toString());
                PathInfo.Kind kind;
                if (OsConstants.S_ISDIR(st.st_mode)) {
                    kind = PathInfo.Kind.DIR;
                } else if (OsConstants.S_ISREG(st.st_mode)) {
                    kind = PathInfo.Kind.FILE;
                } else if (OsConstants.S_ISLNK(st.st_mode)) {
                    kind = PathInfo.Kind.SYMLINK;
                } else {
                    kind = PathInfo.Kind.OTHER;
                }
                return PathInfo.existing(kind, st.st_mode, st.st_uid, st.st_gid);
            } catch (ErrnoException error) {
                if (error.errno == OsConstants.ENOENT) {
                    return PathInfo.missing();
                }
                String name = OsConstants.errnoName(error.errno);
                return PathInfo.error((name == null ? "errno" : name) + "(" + error.errno + ")");
            } catch (RuntimeException error) {
                return PathInfo.error(Logger.describe(error));
            }
        }

        @Override
        public Closeable bindAbstractSocket(String name) throws IOException {
            LocalServerSocket socket = new LocalServerSocket(name);
            try {
                FileDescriptor fd = socket.getFileDescriptor();
                if (fd != null) {
                    Os.fcntlInt(fd, OsConstants.F_SETFD, OsConstants.FD_CLOEXEC);
                }
                return socket;
            } catch (ErrnoException | RuntimeException error) {
                try {
                    socket.close();
                } catch (IOException ignored) {
                    // 清理失败不覆盖原始错误。
                }
                throw new IOException("cannot configure abstract lock socket " + name, error);
            }
        }

        @Override
        public boolean isEnoent(Throwable error) {
            return error instanceof ErrnoException && ((ErrnoException) error).errno == OsConstants.ENOENT;
        }

        @Override
        public boolean isAddressInUse(Throwable error) {
            return error instanceof ErrnoException && ((ErrnoException) error).errno == OsConstants.EADDRINUSE;
        }
    }
}
