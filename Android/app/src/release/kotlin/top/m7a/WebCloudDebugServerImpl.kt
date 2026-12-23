package top.m7a

/** Release 构建空实现：零 ServerSocket 代码，零网络暴露面。 */
object WebCloudDebugServerImpl : WebCloudDebugHook {
    override fun start(host: WebCloudHost, controller: TaskController) = Unit
    override fun stop() = Unit
}
