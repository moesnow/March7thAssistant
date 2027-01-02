package top.m7a.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.interaction.collectIsHoveredAsState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.requiredSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.zIndex
import top.m7a.GameClient
import top.m7a.R
import top.m7a.StepResult
import top.m7a.StepStatus

internal enum class Tone { NEUTRAL, ACTIVE, SUCCESS, WARNING, ERROR }

internal class ToneColors(val container: Color, val content: Color, val accent: Color)

@Composable
@ReadOnlyComposable
internal fun Tone.colors(): ToneColors {
    val scheme = MaterialTheme.colorScheme
    val brand = LocalBrand.current
    return when (this) {
        Tone.NEUTRAL -> ToneColors(scheme.surfaceContainerHigh, scheme.onSurfaceVariant, scheme.outline)
        Tone.ACTIVE -> ToneColors(scheme.primaryContainer, scheme.onPrimaryContainer, scheme.primary)
        Tone.SUCCESS -> ToneColors(brand.successContainer, brand.onSuccessContainer, brand.success)
        Tone.WARNING -> ToneColors(brand.warningContainer, brand.onWarningContainer, brand.warning)
        Tone.ERROR -> ToneColors(scheme.errorContainer, scheme.onErrorContainer, scheme.error)
    }
}

/** 页面里的卡片：白底细边，深色下用略亮的面。 */
@Composable
internal fun PanelCard(
    modifier: Modifier = Modifier,
    onClick: (() -> Unit)? = null,
    padding: PaddingValues = PaddingValues(16.dp),
    content: @Composable ColumnScope.() -> Unit,
) {
    val shape = MaterialTheme.shapes.large
    val color = LocalBrand.current.card
    val border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant)
    if (onClick == null) {
        Surface(modifier.fillMaxWidth(), shape, color, border = border) { Column(Modifier.padding(padding), content = content) }
    } else {
        Surface(onClick, modifier.fillMaxWidth(), shape = shape, color = color, border = border) {
            Column(Modifier.padding(padding), content = content)
        }
    }
}

@Composable
internal fun StatusPill(result: RunNotice) {
    StatusPill(tr(result.pill), result.level.tone, indicator = result.level.icon)
}

@Composable
internal fun StatusPill(
    text: String, tone: Tone, modifier: Modifier = Modifier, container: Color? = null,
    indicator: ImageVector? = null,
) {
    val colors = tone.colors()
    Row(
        modifier.clip(CircleShape).background(container ?: colors.container).padding(horizontal = 10.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(8.dp), contentAlignment = Alignment.Center) {
            if (indicator == null) Spacer(Modifier.size(8.dp).clip(CircleShape).background(colors.accent))
            else Icon(indicator, null, Modifier.requiredSize(14.dp), tint = colors.accent)
        }
        Spacer(Modifier.width(6.dp))
        Text(text, style = MaterialTheme.typography.labelMedium, color = when {
            container == null -> colors.content
            LocalEvernight.current -> colors.accent
            else -> MaterialTheme.colorScheme.onSurface
        })
    }
}

@Composable
internal fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier.padding(start = 4.dp, top = 8.dp),
        style = MaterialTheme.typography.titleSmall,
        color = MaterialTheme.colorScheme.primary,
    )
}

@Composable
internal fun IconBadge(icon: ImageVector, tone: Tone = Tone.ACTIVE, modifier: Modifier = Modifier) {
    val colors = tone.colors()
    Box(modifier.size(40.dp).clip(CircleShape).background(colors.container), contentAlignment = Alignment.Center) {
        Icon(icon, null, Modifier.size(22.dp), tint = if (tone == Tone.NEUTRAL) colors.content else colors.accent)
    }
}

/** 设置项和状态行：左侧图标或头像，标题、当前取值加说明，右侧可放开关、状态或箭头。media 放在标题下面，例如一排队伍头像。 */
@Composable
internal fun SettingRow(
    title: String,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    iconTone: Tone = Tone.ACTIVE,
    value: String? = null,
    summary: String? = null,
    summaryMaxLines: Int = Int.MAX_VALUE,
    enabled: Boolean = true,
    onClick: (() -> Unit)? = null,
    leading: @Composable (() -> Unit)? = null,
    titleBadge: @Composable (() -> Unit)? = null,
    media: @Composable (() -> Unit)? = null,
    trailing: @Composable (() -> Unit)? = null,
) {
    Row(
        modifier
            .fillMaxWidth()
            .then(if (onClick != null) Modifier.clickable(enabled, role = Role.Button, onClick = onClick) else Modifier)
            .heightIn(min = 64.dp)
            .padding(horizontal = 16.dp, vertical = 12.dp)
            .alpha(if (enabled) 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (leading != null) {
            leading()
            Spacer(Modifier.width(14.dp))
        } else if (icon != null) {
            IconBadge(icon, iconTone)
            Spacer(Modifier.width(14.dp))
        }
        Column(Modifier.weight(1f)) {
            if (titleBadge == null) {
                Text(title, style = MaterialTheme.typography.titleMedium)
            } else {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Text(title, Modifier.align(Alignment.CenterVertically), style = MaterialTheme.typography.titleMedium)
                    Box(Modifier.align(Alignment.CenterVertically)) { titleBadge() }
                }
            }
            media?.invoke()
            if (value != null) {
                Text(
                    value,
                    style = MaterialTheme.typography.bodyMedium,
                    color = MaterialTheme.colorScheme.primary,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            if (summary != null) {
                Text(
                    summary,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = summaryMaxLines,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
        if (trailing != null) {
            Spacer(Modifier.width(12.dp))
            trailing()
        } else if (onClick != null) {
            Icon(M7Icons.ChevronRight, null, tint = MaterialTheme.colorScheme.outline)
        }
    }
}

/** 数字步进器：两侧加减，中间可以直接输入。输入只收数字，超出范围的值收进范围。 */
@Composable
internal fun Stepper(
    value: Int,
    range: IntRange,
    onChange: (Int) -> Unit,
    label: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
) {
    val scheme = MaterialTheme.colorScheme
    val focus = LocalFocusManager.current
    val digits = range.last.toString().length
    var text by remember(value) { mutableStateOf(value.toString()) }
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        IconButton({ onChange(value - 1) }, enabled = enabled && value > range.first) {
            Icon(M7Icons.Remove, "${tr(R.string.stepper_minus)} $label")
        }
        BasicTextField(
            value = text,
            onValueChange = { input ->
                text = input.filter(Char::isDigit).take(digits)
                text.toIntOrNull()?.let { onChange(it.coerceIn(range)) }
            },
            modifier = Modifier
                .width((digits * 12 + 28).dp)
                .clip(MaterialTheme.shapes.small)
                .border(1.dp, if (enabled) scheme.outline else scheme.outlineVariant, MaterialTheme.shapes.small)
                .onFocusChanged { if (!it.isFocused) text = value.toString() }
                .semantics { contentDescription = label }
                .padding(vertical = 10.dp),
            enabled = enabled,
            singleLine = true,
            textStyle = MaterialTheme.typography.titleMedium.copy(
                color = if (enabled) scheme.onSurface else scheme.onSurfaceVariant, textAlign = TextAlign.Center,
            ),
            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number, imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(onDone = { focus.clearFocus() }),
            cursorBrush = SolidColor(scheme.primary),
        )
        IconButton({ onChange(value + 1) }, enabled = enabled && value < range.last) {
            Icon(M7Icons.Add, "${tr(R.string.stepper_plus)} $label")
        }
    }
}

/** 标题、说明和可选范围在左，步进器在右。 */
@Composable
internal fun StepperRow(
    title: String,
    value: Int,
    range: IntRange,
    onChange: (Int) -> Unit,
    modifier: Modifier = Modifier,
    summary: String? = null,
    enabled: Boolean = true,
) {
    Row(
        modifier.fillMaxWidth().heightIn(min = 64.dp).padding(start = 16.dp, end = 8.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f).alpha(if (enabled) 1f else 0.5f)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            val hint = tr(R.string.stepper_range, range.first, range.last)
            Text(
                if (summary == null) hint else "$summary\n$hint",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Spacer(Modifier.width(8.dp))
        Stepper(value, range, onChange, title, enabled = enabled)
    }
}

/** 可折叠的设置组：标题行显示图标、名称、一行摘要和展开箭头。 */
@Composable
internal fun ExpandableGroup(
    title: String,
    summary: String,
    icon: ImageVector,
    expanded: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
    content: @Composable ColumnScope.() -> Unit,
) {
    val scheme = MaterialTheme.colorScheme
    PanelCard(modifier, padding = PaddingValues(0.dp)) {
        val action = tr(if (expanded) R.string.task_collapse else R.string.task_expand)
        val status = tr(if (expanded) R.string.state_expanded else R.string.state_collapsed)
        Row(
            Modifier
                .fillMaxWidth()
                .clickable(onClickLabel = action, role = Role.Button, onClick = onToggle)
                .semantics { stateDescription = status }
                .heightIn(min = 72.dp)
                .padding(horizontal = 16.dp, vertical = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconBadge(icon)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                Text(
                    summary, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
            Spacer(Modifier.width(8.dp))
            Icon(M7Icons.ExpandMore, null, Modifier.rotate(if (expanded) 180f else 0f), tint = scheme.onSurfaceVariant)
        }
        AnimatedVisibility(expanded) {
            Column {
                HorizontalDivider(color = scheme.outlineVariant)
                content()
            }
        }
    }
}

/** 一个步骤的结果：状态图标、步骤名和说明。running 表示这一轮还在进行。 */
@Composable
internal fun StepResultRow(
    step: StepResult,
    modifier: Modifier = Modifier,
    running: Boolean = false,
    detailOverride: String? = null,
) {
    val scheme = MaterialTheme.colorScheme
    val level = step.status.resultLevel
    val tint = when {
        level != null -> level.tone.colors().accent
        step.status == StepStatus.RUNNING -> scheme.primary
        else -> scheme.outline
    }
    val muted = step.status == StepStatus.PENDING || step.status == StepStatus.DISABLED
    val status = if (running && step.status == StepStatus.PENDING) R.string.step_waiting else step.status.label
    Row(modifier.fillMaxWidth().semantics(mergeDescendants = true) {}.padding(vertical = 6.dp)) {
        Icon(step.status.resultIcon, tr(status), Modifier.padding(top = 1.dp).size(20.dp), tint = tint)
        Spacer(Modifier.width(10.dp))
        Row(
            Modifier.widthIn(min = 72.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                stepName(step),
                style = MaterialTheme.typography.titleSmall,
                color = if (muted) scheme.onSurfaceVariant else scheme.onSurface,
            )
            step.client?.let { client ->
                val tagColor = when (client) {
                    GameClient.CN -> scheme.primary
                    GameClient.BILIBILI -> scheme.tertiary
                    GameClient.CLOUD -> LocalBrand.current.warning
                    GameClient.GLOBAL -> scheme.secondary
                }
                Spacer(Modifier.width(6.dp))
                Surface(
                    color = tagColor.copy(alpha = 0.16f),
                    shape = MaterialTheme.shapes.small,
                    contentColor = tagColor,
                ) {
                    Text(
                        tr(client.label),
                        Modifier.padding(horizontal = 6.dp, vertical = 1.dp),
                        style = MaterialTheme.typography.labelSmall,
                        color = tagColor,
                        maxLines = 1,
                    )
                }
            }
        }
        Spacer(Modifier.width(10.dp))
        Text(
            detailOverride ?: stepDetail(step, running), Modifier.weight(1f),
            style = MaterialTheme.typography.bodyMedium,
            color = if (level == NoticeLevel.ERROR) tint else scheme.onSurfaceVariant,
        )
    }
}

/** 步骤清单：没启用的步骤收成一行「另有 N 项未启用」，点开再看。running 同 StepResultRow。 */
@Composable
internal fun StepList(steps: List<StepResult>, running: Boolean = false) {
    val scheme = MaterialTheme.colorScheme
    var showHidden by rememberSaveable { mutableStateOf(false) }
    val shown = steps.filter { it.listed }
    val hidden = steps.filterNot { it.listed }
    for (step in shown) StepResultRow(step, running = running)
    if (hidden.isNotEmpty()) {
        val action = tr(if (showHidden) R.string.task_collapse else R.string.task_expand)
        Row(
            Modifier
                .fillMaxWidth()
                .clip(MaterialTheme.shapes.small)
                .clickable(onClickLabel = action, role = Role.Button) { showHidden = !showHidden }
                .heightIn(min = 40.dp)
                .padding(vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(M7Icons.Remove, null, Modifier.size(20.dp), tint = scheme.outline)
            Spacer(Modifier.width(10.dp))
            Text(
                tr(R.string.steps_disabled_more, hidden.size), Modifier.weight(1f),
                style = MaterialTheme.typography.bodyMedium, color = scheme.onSurfaceVariant,
            )
            Icon(M7Icons.ExpandMore, null, Modifier.rotate(if (showHidden) 180f else 0f), tint = scheme.onSurfaceVariant)
        }
        AnimatedVisibility(showHidden) {
            Column {
                for (step in hidden) StepResultRow(step, running = running)
            }
        }
    }
}

internal val StepStatus.label: Int
    get() = when (this) {
        StepStatus.PENDING -> R.string.step_pending
        StepStatus.RUNNING -> R.string.step_running
        StepStatus.DONE -> R.string.step_done
        StepStatus.FAILED -> R.string.step_failed
        StepStatus.STOPPED -> R.string.step_stopped
        StepStatus.DISABLED -> R.string.step_disabled
    }

@Composable
internal fun SwitchRow(
    title: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    summary: String? = null,
    enabled: Boolean = true,
) {
    Row(
        modifier
            .fillMaxWidth()
            .toggleable(value = checked, enabled = enabled, role = Role.Switch, onValueChange = onCheckedChange)
            .heightIn(min = 64.dp)
            .padding(horizontal = 16.dp, vertical = 12.dp)
            .alpha(if (enabled) 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (icon != null) {
            IconBadge(icon)
            Spacer(Modifier.width(14.dp))
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            if (summary != null) {
                Text(summary, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        Spacer(Modifier.width(12.dp))
        Switch(checked, null, enabled = enabled)
    }
}

@Composable
internal fun RowDivider() {
    HorizontalDivider(Modifier.padding(horizontal = 16.dp), color = MaterialTheme.colorScheme.outlineVariant)
}

@Composable
private fun Modifier.evernightInfoBackground(): Modifier {
    val scheme = MaterialTheme.colorScheme
    return background(Brush.linearGradient(listOf(scheme.primary.copy(alpha = 0.16f), scheme.secondary.copy(alpha = 0.13f))))
}

// 长夜普通提示的图标统一使用淡紫色，警告等状态保留各自的颜色。
internal fun ColorScheme.evernightNoticeTint(evernight: Boolean, tone: Tone): Color? =
    if (evernight && tone == Tone.NEUTRAL) secondary else null

@Composable
internal fun Notice(
    level: NoticeLevel,
    text: String,
    modifier: Modifier = Modifier,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    Notice(text, modifier, level.tone, level.icon, actionLabel, onAction)
}

@Composable
internal fun NoticeContainer(
    tone: Tone,
    icon: ImageVector,
    modifier: Modifier = Modifier,
    padding: PaddingValues = PaddingValues(12.dp),
    content: @Composable RowScope.(ToneColors) -> Unit,
) {
    val colors = tone.colors()
    val infoTint = MaterialTheme.colorScheme.evernightNoticeTint(LocalEvernight.current, tone)
    val background = if (infoTint != null) Modifier.evernightInfoBackground() else Modifier.background(colors.container)
    Row(
        modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).then(background).padding(padding),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Icon(icon, null, Modifier.padding(top = 1.dp).size(18.dp), tint = infoTint ?: colors.accent)
        content(colors)
    }
}

@Composable
internal fun Notice(
    text: String,
    modifier: Modifier = Modifier,
    tone: Tone = NoticeLevel.INFO.tone,
    icon: ImageVector = tone.defaultNoticeIcon,
    actionLabel: String? = null,
    onAction: (() -> Unit)? = null,
) {
    val hasAction = actionLabel != null && onAction != null
    NoticeContainer(
        tone = tone,
        icon = icon,
        modifier = modifier,
        padding = PaddingValues(
            start = 12.dp,
            end = if (hasAction) 4.dp else 12.dp,
            top = 12.dp,
            bottom = if (hasAction) 6.dp else 12.dp,
        ),
    ) { colors ->
        if (hasAction) {
            Column(Modifier.weight(1f)) {
                Text(text, Modifier.padding(end = 8.dp), style = MaterialTheme.typography.bodySmall, color = colors.content)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onClick = onAction, contentPadding = PaddingValues(horizontal = 8.dp, vertical = 0.dp)) {
                        Text(actionLabel, style = MaterialTheme.typography.labelMedium)
                    }
                }
            }
        } else {
            Text(text, style = MaterialTheme.typography.bodySmall, color = colors.content)
        }
    }
}

/** 分段选择默认等宽，较长的标签可以按内容分配空间。marked 里的选项没选中时带一个圆点，值是读屏时的说明。 */
@Composable
internal fun <T> Segmented(
    options: List<Pair<T, String>>,
    selected: T,
    onSelect: (T) -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    selectedArtwork: Painter? = null,
    labelWeights: List<Float>? = null,
    marked: Map<T, String> = emptyMap(),
) {
    val scheme = MaterialTheme.colorScheme
    val track = if (selectedArtwork == null) Modifier.clip(CircleShape) else Modifier
    Row(
        modifier.fillMaxWidth().then(track).background(scheme.surfaceContainerHigh, CircleShape).padding(4.dp)
            .alpha(if (enabled) 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        options.forEachIndexed { index, (value, label) ->
            val active = value == selected
            val artwork = if (active && selectedArtwork != null) Modifier.drawBehind {
                val ratio = selectedArtwork.intrinsicSize.width / selectedArtwork.intrinsicSize.height
                val width = minOf(size.width * 2, (size.height + 32.dp.toPx()) * ratio)
                val height = width / ratio
                // 原画伞帽在从左数约七成处。让伞帽衬在字后，触须向左舒展。
                val left = minOf(size.width / 2 - width * 0.70f, size.width + 4.dp.toPx() - width)
                translate(left, (size.height - height) / 2) {
                    with(selectedArtwork) { draw(Size(width, height), alpha = 0.54f) }
                }
            } else Modifier
            val note = marked[value]?.takeUnless { active }
            Box(
                Modifier
                    .weight(labelWeights?.get(index) ?: 1f)
                    .zIndex(if (active && selectedArtwork != null) -1f else 0f)
                    .background(if (active) scheme.primary else Color.Transparent, CircleShape)
                    .then(artwork)
                    .clip(CircleShape)
                    .selectable(selected = active, enabled = enabled, role = Role.RadioButton) { onSelect(value) }
                    .heightIn(min = 40.dp)
                    .padding(horizontal = if (labelWeights == null) 8.dp else 2.dp),
                contentAlignment = Alignment.Center,
            ) {
                Box {
                    Text(
                        label,
                        style = MaterialTheme.typography.labelLarge,
                        color = if (active) scheme.onPrimary else if (selectedArtwork != null) scheme.onSurface else scheme.onSurfaceVariant,
                        textAlign = TextAlign.Center,
                        maxLines = if (labelWeights == null) 1 else Int.MAX_VALUE,
                    )
                    // 圆点放在文字右上角外面，文字还是居中。
                    if (note != null) {
                        Box(
                            Modifier.align(Alignment.TopEnd).offset(x = 9.dp).size(7.dp).clip(CircleShape)
                                .background(scheme.primary).semantics { contentDescription = note }
                        )
                    }
                }
            }
        }
    }
}

internal enum class ActionStyle { START, STOP, PLAIN }

/** 首页底部的主按钮，拇指够得到的位置，够高够宽。compact 用在两个按钮并排的时候。 */
@Composable
internal fun BigActionButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    style: ActionStyle = ActionStyle.START,
    enabled: Boolean = true,
    loading: Boolean = false,
    compact: Boolean = false,
) {
    val scheme = MaterialTheme.colorScheme
    val brand = LocalBrand.current
    val interactions = remember { MutableInteractionSource() }
    val pressed by interactions.collectIsPressedAsState()
    val hovered by interactions.collectIsHoveredAsState()
    val nightButton = LocalEvernight.current && style != ActionStyle.PLAIN
    val (brush, content) = when (style) {
        ActionStyle.START -> when {
            nightButton && pressed -> SolidColor(Color(0xFFC55960)) to Color(0xFF3A2224)
            nightButton && hovered -> SolidColor(Color(0xFFD56068)) to brand.onAction
            nightButton -> SolidColor(scheme.primary) to brand.onAction
            else -> Brush.horizontalGradient(listOf(brand.actionStart, brand.actionEnd)) to brand.onAction
        }
        ActionStyle.STOP -> if (nightButton) {
            val opacity = if (pressed) 0.24f else if (hovered) 0.18f else 0.12f
            SolidColor(scheme.primary.copy(alpha = opacity)) to scheme.primary
        } else SolidColor(scheme.inverseSurface) to scheme.inverseOnSurface
        ActionStyle.PLAIN -> Brush.horizontalGradient(listOf(scheme.secondaryContainer, scheme.secondaryContainer)) to scheme.onSecondaryContainer
    }
    Row(
        modifier
            .fillMaxWidth()
            .height(60.dp)
            .alpha(if (enabled) 1f else 0.55f)
            .clip(CircleShape)
            .background(brush)
            .then(if (nightButton && style == ActionStyle.STOP) Modifier.border(1.dp, scheme.primary.copy(alpha = 0.35f), CircleShape) else Modifier)
            .clickable(interactionSource = interactions, indication = if (nightButton) null else androidx.compose.foundation.LocalIndication.current,
                enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = if (compact) 12.dp else 24.dp),
        horizontalArrangement = Arrangement.Center,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(20.dp), color = content, strokeWidth = 2.5.dp)
            Spacer(Modifier.width(12.dp))
        } else if (icon != null) {
            Icon(icon, null, Modifier.size(if (compact) 22.dp else 26.dp), tint = content)
            Spacer(Modifier.width(if (compact) 6.dp else 8.dp))
        }
        Text(
            text, style = if (compact) MaterialTheme.typography.titleMedium else MaterialTheme.typography.titleLarge,
            color = content, maxLines = 1, overflow = TextOverflow.Ellipsis,
        )
    }
}

/** 二级页顶部：返回和标题，右侧可以放一个操作。 */
@Composable
internal fun SubPageBar(
    title: String,
    onBack: () -> Unit,
    modifier: Modifier = Modifier,
    action: (@Composable () -> Unit)? = null,
) {
    Row(
        modifier.fillMaxWidth().height(56.dp).evernightBackground().padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(
            Modifier.size(48.dp).clip(CircleShape).clickable(role = Role.Button, onClickLabel = tr(R.string.back), onClick = onBack),
            contentAlignment = Alignment.Center,
        ) {
            Icon(M7Icons.ArrowBack, tr(R.string.back))
        }
        Text(
            title, Modifier.padding(start = 4.dp).weight(1f), style = MaterialTheme.typography.titleLarge,
            maxLines = 1, overflow = TextOverflow.Ellipsis,
        )
        if (action != null) action()
    }
}

/** 一级页的大标题。 */
@Composable
internal fun ScreenTitle(title: String, modifier: Modifier = Modifier, subtitle: String? = null) {
    Column(modifier.padding(horizontal = 4.dp, vertical = 4.dp)) {
        Text(title, style = MaterialTheme.typography.headlineSmall)
        if (subtitle != null) {
            Text(subtitle, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

internal sealed interface StepState {
    object DONE : StepState
    object CURRENT : StepState
    object PENDING : StepState
    class Result(val level: NoticeLevel) : StepState
}

/** 竖排步骤：左侧序号和连接线，右侧标题与内容。整步只有一句话时用正文字号的 titleStyle。 */
@Composable
internal fun StepItem(
    number: Int,
    title: String,
    state: StepState,
    modifier: Modifier = Modifier,
    last: Boolean = false,
    titleStyle: TextStyle = MaterialTheme.typography.titleMedium,
    content: @Composable ColumnScope.() -> Unit = {},
) {
    val scheme = MaterialTheme.colorScheme
    val brand = LocalBrand.current
    val (fill, onFill) = when (state) {
        StepState.DONE -> brand.success to scheme.surface
        StepState.CURRENT -> scheme.primary to scheme.onPrimary
        StepState.PENDING -> scheme.surfaceContainerHighest to scheme.onSurfaceVariant
        is StepState.Result -> state.level.tone.colors().let { it.container to it.accent }
    }
    Row(modifier.fillMaxWidth().height(IntrinsicSize.Min)) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.size(28.dp).clip(CircleShape).background(fill), contentAlignment = Alignment.Center) {
                when (state) {
                    StepState.DONE -> Icon(M7Icons.Check, null, Modifier.size(18.dp), tint = onFill)
                    is StepState.Result -> Icon(state.level.icon, null, Modifier.size(20.dp), tint = onFill)
                    else -> Text(number.toString(), style = MaterialTheme.typography.labelLarge, color = onFill)
                }
            }
            if (!last) {
                Box(
                    Modifier.padding(vertical = 4.dp).width(2.dp).weight(1f)
                        .background(if (state == StepState.DONE) brand.success.copy(alpha = 0.5f) else scheme.outlineVariant)
                )
            }
        }
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f).padding(top = 2.dp, bottom = if (last) 0.dp else 18.dp)) {
            Text(
                title,
                style = titleStyle,
                color = if (state == StepState.PENDING) scheme.onSurfaceVariant else scheme.onSurface,
            )
            content()
        }
    }
}

@Composable
internal fun BodyText(text: String, modifier: Modifier = Modifier) {
    Text(text, modifier, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

/** 图标加一段说明，用在提示清单里。 */
@Composable
internal fun TipRow(icon: ImageVector, text: String, modifier: Modifier = Modifier, tone: Tone = Tone.NEUTRAL) =
    TipRow(icon, AnnotatedString(text), modifier, tone)

/** boxed 为假时长夜主题也不给每行加底色，用在一张卡片里连着好几行、还夹着警告的清单。 */
@Composable
internal fun TipRow(
    icon: ImageVector, text: AnnotatedString, modifier: Modifier = Modifier, tone: Tone = Tone.NEUTRAL, boxed: Boolean = true,
) {
    val scheme = MaterialTheme.colorScheme
    val infoTint = if (boxed) scheme.evernightNoticeTint(LocalEvernight.current, tone) else null
    val row = if (infoTint != null) Modifier.padding(vertical = 2.dp).clip(MaterialTheme.shapes.medium)
        .evernightInfoBackground().padding(horizontal = 8.dp, vertical = 6.dp) else Modifier.padding(vertical = 8.dp)
    Row(modifier.fillMaxWidth().then(row), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        val tint = infoTint ?: if (tone == Tone.NEUTRAL) scheme.primary else tone.colors().accent
        Icon(icon, null, Modifier.padding(top = 2.dp).size(20.dp), tint = tint)
        Text(text, style = MaterialTheme.typography.bodyMedium)
    }
}
