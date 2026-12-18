package top.m7a.ui

import android.content.pm.ActivityInfo
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import top.m7a.R
import top.m7a.TaskState
import top.m7a.WebLoginState

/**
 * 内置登录页：宿主切到手机版网页（login_portrait），用户用短信验证码或密码登录。
 * 宿主每秒探测一次，登录成功后自己切回电脑版大厅，这里看到登录态变成已登录就返回。
 */
@Composable
internal fun WebLoginScreen(state: TaskState, actions: AppActions, navigator: Navigator, demoMode: Boolean) {
    val activity = LocalActivity.current
    // 手机版登录页按竖屏排版。
    DisposableEffect(activity) {
        val previous = activity?.requestedOrientation
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_PORTRAIT
        onDispose {
            if (activity != null && previous != null) activity.requestedOrientation = previous
        }
    }
    val login by rememberUpdatedState(state.webLogin)
    DisposableEffect(Unit) {
        actions.openWebLogin()
        // 没登录就离开：停止探测，让宿主回到电脑版页面。
        onDispose { if (login == WebLoginState.LOGGING_IN) actions.closeWebLogin() }
    }
    // 只认打开登录页以后才变成的已登录，进来时残留的旧状态不算。
    var waiting by remember { mutableStateOf(false) }
    LaunchedEffect(state.webLogin) {
        when (state.webLogin) {
            WebLoginState.LOGGING_IN -> waiting = true
            WebLoginState.LOGGED_IN -> if (waiting) navigator.back()
            else -> Unit
        }
    }
    Column(Modifier.fillMaxSize().imePadding()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            SubPageBar(tr(R.string.web_login_title), navigator.back, Modifier.weight(1f))
            IconButton(actions.openWebLogin, Modifier.padding(end = 4.dp), enabled = !state.busy) {
                Icon(M7Icons.Refresh, tr(R.string.web_login_refresh))
            }
        }
        Text(
            tr(R.string.web_login_hint),
            Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, bottom = 10.dp),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Box(Modifier.weight(1f).fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainerLow)) {
            if (demoMode) {
                Box(
                    Modifier.fillMaxSize().padding(16.dp)
                        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, MaterialTheme.shapes.large),
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        tr(R.string.web_login_demo),
                        Modifier.padding(24.dp),
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        textAlign = TextAlign.Center,
                    )
                }
            } else {
                WebViewSlot(actions.attachWebView, actions.detachWebView, Modifier.fillMaxSize())
            }
        }
    }
}
