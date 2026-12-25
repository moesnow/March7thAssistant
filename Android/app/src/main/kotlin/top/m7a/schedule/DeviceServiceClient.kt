package top.m7a.schedule

import android.content.Context
import org.json.JSONObject
import top.m7a.DeviceAccess
import top.m7a.DeviceLease
import top.m7a.Privilege
import top.m7a.newToken
import java.io.Closeable
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.Socket

/** 解锁时临时启动设备端服务并注入触摸/按键的最小客户端。 */
internal class DeviceServiceClient private constructor(
    private val socket: Socket,
    private val lease: DeviceLease?,
) : Closeable {
    private val input = DataInputStream(socket.getInputStream().buffered())
    private val output = DataOutputStream(socket.getOutputStream().buffered())
    private var nextId = 0

    fun request(cmd: String, params: JSONObject = JSONObject()): JSONObject {
        val id = ++nextId
        val header = JSONObject().apply {
            put("id", id)
            put("cmd", cmd)
            val keys = params.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                put(key, params.get(key))
            }
        }
        val bytes = header.toString().toByteArray(Charsets.UTF_8)
        output.writeInt(bytes.size)
        output.writeInt(0)
        output.write(bytes)
        output.flush()
        val headerLength = input.readInt()
        val payloadLength = input.readInt()
        if (headerLength !in 1..(1 shl 20) || payloadLength !in 0..(64 shl 20)) {
            throw IllegalStateException("invalid response frame")
        }
        val headerBytes = ByteArray(headerLength)
        input.readFully(headerBytes)
        if (payloadLength > 0) input.skipBytes(payloadLength)
        val response = JSONObject(String(headerBytes, Charsets.UTF_8))
        if (response.optInt("id") != id || !response.optBoolean("ok", false)) {
            val error = response.optJSONObject("error")
            throw IllegalStateException(error?.optString("message")?.ifBlank { error.optString("code") } ?: "device service error")
        }
        return response
    }

    override fun close() {
        runCatching { socket.close() }
        runCatching { lease?.close() }
    }

    companion object {
        fun open(context: Context, privilege: Privilege, cancelled: () -> Boolean = { false }): DeviceServiceClient? {
            return runCatching {
                val token = newToken()
                val lease = DeviceAccess(context) {}.open(privilege, token, cancelled)
                val socket = Socket()
                socket.tcpNoDelay = true
                socket.connect(InetSocketAddress("127.0.0.1", lease.port), 5_000)
                val client = DeviceServiceClient(socket, lease)
                try {
                    val hello = client.request("hello", JSONObject().apply {
                        put("protocol", 1)
                        put("token", token)
                        put("events", false)
                    })
                    val features = hello.optJSONArray("features")
                    val supported = features == null || (0 until features.length()).any {
                        features.optString(it) == "unlock_input"
                    }
                    if (!supported) {
                        client.close()
                        return null
                    }
                    client
                } catch (error: Exception) {
                    client.close()
                    throw error
                }
            }.getOrNull()
        }
    }
}
