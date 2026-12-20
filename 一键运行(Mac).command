#!/bin/bash
set -uo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$APP_DIR/.venv/bin/python"

export PYTHONUTF8=1
export CARRIERSELECTOR_LANG="${CARRIERSELECTOR_LANG:-zh}"

if [ "${1:-}" != "--cli" ]; then
    for app in "$APP_DIR"/dist/*/CarrierSelector.app "$APP_DIR"/dist/CarrierSelector.app; do
        if [ -d "$app" ]; then
            echo "正在打开已构建的 CarrierSelector.app：$app"
            open "$app" --args --lang "$CARRIERSELECTOR_LANG" "$@"
            exit $?
        fi
    done
fi

if [ ! -x "$PYTHON" ]; then
    echo "错误：未找到 Python 虚拟环境：$PYTHON"
    echo "请确认 CarrierSelector/.venv 目录完整。"
    if [ -t 0 ]; then
        read -r -p "按回车键关闭窗口..."
    fi
    exit 1
fi

if [ "${1:-}" = "--cli" ]; then
    shift
    cd "$APP_DIR/engine/core" || exit 1
    echo "提示：正在启动 v7.1.1 冻结核心命令行工具（engine/core/carrier_app.py，保留原版逻辑）。"
    "$PYTHON" carrier_app.py "$@"
    status=$?
else
    cd "$APP_DIR" || exit 1
    echo "正在启动 CarrierSelector 7.1.1（简体中文版）..."
    "$PYTHON" "$APP_DIR/scripts/gui_app_zh.py" "$@"
    status=$?
fi

if [ "$status" -ne 0 ]; then
    echo ""
    echo "程序异常退出（退出码：$status）。"
    if [ -t 0 ]; then
        read -r -p "按回车键关闭窗口..."
    fi
fi

exit "$status"
