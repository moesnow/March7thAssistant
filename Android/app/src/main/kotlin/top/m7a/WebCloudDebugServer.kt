package top.m7a

/**
 * 仅 Debug 构建启用的本机回环调试通道接口（方案 §9）。
 *
 * Release 源集提供空实现，不包含任何 ServerSocket 代码。
 */
interface WebCloudDebugHook {
    fun start(host: WebCloudHost, controller: TaskController)
    fun stop()
}
