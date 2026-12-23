package top.m7a

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.ActivityInfo
import android.graphics.Color
import android.os.Bundle
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import androidx.activity.ComponentActivity
import androidx.core.content.ContextCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import java.lang.ref.WeakReference

/**
 * 仅 Debug 构建使用的网页云游戏独立承载页（在 T7 正式界面接入前用于真机登录与端到端实机验收）。
 *
 * 复用正式的 TaskController 与 WebCloudHost，不改动主界面或 top.m7a.ui 包。
 */
class WebCloudDebugActivity : ComponentActivity() {
    private val controller by lazy { TaskController.get(this) }
    private lateinit var container: FrameLayout
    private var screenOffRegistered = false
    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_SCREEN_OFF) {
                controller.onScreenOff()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        ContextCompat.registerReceiver(
            this,
            screenOffReceiver,
            IntentFilter(Intent.ACTION_SCREEN_OFF),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        screenOffRegistered = true

        container = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
        }
        setContentView(container)
        activeInstance = WeakReference(this)

        controller.attachWebView(this, container)
        applyModeFromIntent(intent)
        lifecycleScope.launch {
            controller.state.collect { st ->
                if (st.webLogin == WebLoginState.LOGGED_IN && controller.webHost.viewportMode == WebCloudHost.MODE_GAME_1080) {
                    applyOrientationForMode(WebCloudHost.MODE_GAME_1080)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        applyModeFromIntent(intent)
    }

    private fun applyModeFromIntent(intent: Intent?) {
        val mode = intent?.getStringExtra(EXTRA_MODE)?.trim().orEmpty()
        when (mode) {
            WebCloudHost.MODE_LOGIN_PORTRAIT -> {
                applyOrientationForMode(WebCloudHost.MODE_LOGIN_PORTRAIT)
                controller.openWebLogin()
            }
            WebCloudHost.MODE_GAME_1080 -> {
                applyOrientationForMode(WebCloudHost.MODE_GAME_1080)
                controller.webHost.setViewportMode(WebCloudHost.MODE_GAME_1080)
            }
            else -> {
                applyOrientationForMode(controller.webHost.viewportMode)
            }
        }
    }

    fun applyOrientationForMode(mode: String) {
        runOnUiThread {
            requestedOrientation = if (mode == WebCloudHost.MODE_LOGIN_PORTRAIT) {
                ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
            } else {
                ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
            }
        }
    }

    override fun onStart() {
        super.onStart()
        controller.appVisibilityChanged(true)
    }

    override fun onResume() {
        super.onResume()
        val locked = runCatching { getSystemService(KeyguardManager::class.java).isKeyguardLocked }.getOrDefault(false)
        controller.onActivityForegroundResumed(locked)
    }

    override fun onStop() {
        if (!isChangingConfigurations) {
            controller.appVisibilityChanged(false)
            controller.onActivityBackgrounded()
        }
        super.onStop()
    }

    override fun onDestroy() {
        if (activeInstance?.get() === this) {
            activeInstance = null
        }
        if (screenOffRegistered) {
            runCatching { unregisterReceiver(screenOffReceiver) }
            screenOffRegistered = false
        }
        controller.onActivityDestroyed(this, isChangingConfigurations, isFinishing)
        super.onDestroy()
    }

    companion object {
        const val EXTRA_MODE = "mode"
        @Volatile
        private var activeInstance: WeakReference<WebCloudDebugActivity>? = null

        fun applyOrientation(mode: String) {
            activeInstance?.get()?.applyOrientationForMode(mode)
        }
    }
}
