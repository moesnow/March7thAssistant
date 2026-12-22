#!/usr/bin/env bash
set -euo pipefail

# 在 macOS / POSIX 上构建 ADB 设备端 DEX JAR（m7a-device-service.jar），
# 并按参数复制到打包目录或目标文件路径。参考 .github/scripts/stage-adb-service.ps1。
#
# 用法：
#   .github/scripts/stage-adb-service.sh                        # 仅构建到 Android/device-service/build/outputs/m7a-device-service.jar
#   .github/scripts/stage-adb-service.sh --package-root <dir>   # 构建并复制到 <dir>/assets/binary/m7a-device-service.jar
#   .github/scripts/stage-adb-service.sh --output <path.jar>    # 构建并复制到指定 .jar 路径
#   .github/scripts/stage-adb-service.sh <dir-or-jar-path>      # 自动按 .jar 后缀区分文件或目录

usage() {
    cat <<'EOF' >&2
用法: stage-adb-service.sh [--package-root <目录> | --output <目标.jar> | <目录或.jar路径>]
EOF
}

package_root=""
output_jar=""

while (( $# > 0 )); do
    case "$1" in
        --package-root)
            if (( $# < 2 )); then
                usage
                exit 2
            fi
            package_root="$2"
            shift 2
            ;;
        --output)
            if (( $# < 2 )); then
                usage
                exit 2
            fi
            output_jar="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            if [[ -n "$package_root" || -n "$output_jar" ]]; then
                usage
                exit 2
            fi
            if [[ "$1" == *.jar ]]; then
                output_jar="$1"
            else
                package_root="$1"
            fi
            shift
            ;;
    esac
done

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/../.." && pwd)"
android_dir="$repo_root/Android"

if [[ -z "${JAVA_HOME:-}" ]]; then
    if [[ -n "${JAVA_HOME_21_ARM64:-}" ]]; then
        export JAVA_HOME="$JAVA_HOME_21_ARM64"
    elif [[ -n "${JAVA_HOME_21_X64:-}" ]]; then
        export JAVA_HOME="$JAVA_HOME_21_X64"
    elif [[ "$(uname -s)" == "Darwin" ]] && [[ -x /usr/libexec/java_home ]]; then
        if detected_java="$(/usr/libexec/java_home -v 21 2>/dev/null)"; then
            export JAVA_HOME="$detected_java"
        fi
    fi
fi

sdk_root="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [[ -z "$sdk_root" && -f "$android_dir/local.properties" ]]; then
    sdk_root="$(sed -n 's/^sdk\.dir=//p' "$android_dir/local.properties" | tr -d '\r' | head -n 1)"
fi
if [[ -z "$sdk_root" && "$(uname -s)" == "Darwin" && -d "$HOME/Library/Android/sdk" ]]; then
    sdk_root="$HOME/Library/Android/sdk"
fi
if [[ -z "$sdk_root" || ! -d "$sdk_root" ]]; then
    echo "错误：请将 ANDROID_HOME 指向有效的 Android SDK 目录。" >&2
    exit 1
fi
export ANDROID_HOME="$sdk_root"
export ANDROID_SDK_ROOT="$sdk_root"

platform="$(sed -n 's/^m7a\.androidPlatform=//p' "$android_dir/gradle.properties" | tr -d '\r' | head -n 1)"
build_tools="$(sed -n 's/^m7a\.buildTools=//p' "$android_dir/gradle.properties" | tr -d '\r' | head -n 1)"
if [[ -z "$platform" || -z "$build_tools" ]]; then
    echo "错误：无法从 Android/gradle.properties 读取 m7a.androidPlatform 或 m7a.buildTools。" >&2
    exit 1
fi

missing=()
[[ -f "$sdk_root/platforms/$platform/android.jar" ]] || missing+=("platforms;$platform")
[[ -f "$sdk_root/build-tools/$build_tools/lib/d8.jar" ]] || missing+=("build-tools;$build_tools")

if (( ${#missing[@]} > 0 )); then
    sdkmanager=""
    for candidate in \
        "$sdk_root/cmdline-tools/latest/bin/sdkmanager" \
        "$sdk_root"/cmdline-tools/*/bin/sdkmanager; do
        if [[ -x "$candidate" ]]; then
            sdkmanager="$candidate"
            break
        fi
    done
    if [[ -z "$sdkmanager" ]] && command -v sdkmanager >/dev/null 2>&1; then
        sdkmanager="$(command -v sdkmanager)"
    fi
    if [[ -z "$sdkmanager" ]]; then
        echo "错误：缺少 Android SDK 组件（${missing[*]}），且未找到 sdkmanager。" >&2
        exit 1
    fi

    for attempt in 1 2 3; do
        if ( set +o pipefail; yes | "$sdkmanager" "--sdk_root=$sdk_root" --install "${missing[@]}" ); then
            break
        elif (( attempt == 3 )); then
            echo "错误：安装 Android SDK 组件失败（${missing[*]}）。" >&2
            exit 1
        fi
        delay=$((10 * attempt))
        echo "::warning::sdkmanager 安装组件失败，${delay} 秒后重试（第 $((attempt + 1))/3 次）" >&2
        sleep "$delay"
    done
fi

gradle_args=(
    --project-dir "$android_dir"
    --no-daemon
    --configure-on-demand
)
if [[ "${GITHUB_ACTIONS:-}" == "true" && -f "$repo_root/.github/scripts/gradle-ci-repos.init.gradle" ]]; then
    gradle_args+=(--init-script "$repo_root/.github/scripts/gradle-ci-repos.init.gradle")
fi
gradle_args+=(:device-service:assemble)

# 只配置 device-service 项目，避免解析 APK 所需的 Android Gradle Plugin。
"$android_dir/gradlew" "${gradle_args[@]}"

built_jar="$android_dir/device-service/build/outputs/m7a-device-service.jar"
if [[ ! -f "$built_jar" ]]; then
    echo "错误：构建完成后未找到 $built_jar" >&2
    exit 1
fi

if [[ -n "$output_jar" ]]; then
    mkdir -p "$(dirname "$output_jar")"
    cp -f "$built_jar" "$output_jar"
    echo "已将 ADB 设备端 JAR 复制到：$output_jar"
elif [[ -n "$package_root" ]]; then
    binary_dir="$package_root/assets/binary"
    mkdir -p "$binary_dir"
    cp -f "$built_jar" "$binary_dir/m7a-device-service.jar"
    echo "已将 ADB 设备端 JAR 复制到：$binary_dir/m7a-device-service.jar"
else
    echo "已构建 ADB 设备端 JAR：$built_jar"
fi
