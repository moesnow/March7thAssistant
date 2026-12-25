package top.m7a.schedule

import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.startRootCommand
import top.m7a.startShizukuCommand
import java.io.ByteArrayOutputStream
import java.io.OutputStream
import java.util.concurrent.TimeUnit

/** 通过 Shizuku / Root 执行短命令或启动长驻命令进程。 */
internal object ScheduleShell {
    fun start(privilege: Privilege, permission: PermissionState, argv: List<String>): Process? {
        if (permission != PermissionState.READY) return null
        return runCatching {
            when (privilege) {
                Privilege.SHIZUKU -> startShizukuCommand(argv.toTypedArray())
                Privilege.ROOT -> startRootCommand("exec " + argv.joinToString(" ") { quote(it) })
            }
        }.getOrNull()
    }

    /** 运行短命令并丢弃输出，返回是否以 0 退出。 */
    fun run(
        privilege: Privilege,
        permission: PermissionState,
        argv: List<String>,
        timeoutMs: Long = 10_000L,
    ): Boolean {
        val process = start(privilege, permission, argv) ?: return false
        return runCatching {
            val reader = Thread {
                runCatching { process.inputStream.copyTo(OutputStream.nullOutputStream()) }
            }.apply { isDaemon = true; start() }
            val exited = process.waitFor(timeoutMs, TimeUnit.MILLISECONDS)
            if (!exited) {
                process.destroy()
                return@runCatching false
            }
            reader.join(500)
            process.exitValue() == 0
        }.getOrDefault(false)
    }

    /** 运行短命令并读取文本输出。 */
    fun captureText(
        privilege: Privilege,
        permission: PermissionState,
        argv: List<String>,
        timeoutMs: Long = 10_000L,
    ): String? {
        val process = start(privilege, permission, argv) ?: return null
        val buffer = ByteArrayOutputStream()
        return runCatching {
            val reader = Thread {
                runCatching {
                    val input = process.inputStream
                    val chunk = ByteArray(8192)
                    while (true) {
                        val read = input.read(chunk)
                        if (read <= 0) break
                        if (buffer.size() + read <= MAX_TEXT_BYTES) buffer.write(chunk, 0, read)
                    }
                }
            }.apply { isDaemon = true; start() }
            val exited = process.waitFor(timeoutMs, TimeUnit.MILLISECONDS)
            if (!exited) process.destroy()
            reader.join(500)
            buffer.toString(Charsets.UTF_8.name()).ifBlank { null }
        }.getOrNull()
    }

    private fun quote(value: String): String = "'" + value.replace("'", "'\\''") + "'"

    private const val MAX_TEXT_BYTES = 1 shl 20
}
