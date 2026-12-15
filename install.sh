#!/usr/bin/env bash
# 无形之手 Pro (Invisible Hand Pro v5.4.0) — 一键全自动安装与智能体挂载脚本 (macOS)
set -euo pipefail

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
echo "=========================================================="
echo "  无形之手 Pro (Invisible Hand v5.4.0) · macOS 安装程序"
echo "=========================================================="

if [ "$(uname -s)" != "Darwin" ]; then
  echo "❌ 本工具仅支持 macOS 系统。"
  exit 1
fi

if ! command -v clang >/dev/null 2>&1 || ! command -v swiftc >/dev/null 2>&1; then
  echo "⚠️ 未检测到 Xcode Command Line Tools (clang / swiftc)，正在为你调起系统安装..."
  xcode-select --install || true
  echo "安装完成后请重新运行: bash install.sh"
  exit 1
fi

# Find Python >= 3.10
SYS_PY=""
for cand in "/opt/homebrew/bin/python3" "/usr/local/bin/python3" "$(command -v python3 || true)"; do
  if [ -n "${cand}" ] && [ -x "${cand}" ]; then
    if "${cand}" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      SYS_PY="${cand}"
      break
    fi
  fi
done

if [ -z "${SYS_PY}" ]; then
  echo "❌ 未找到 Python 3.10+，请先安装 Python（例如 brew install python）。"
  exit 1
fi
echo "✓ 使用 Python: ${SYS_PY} ($(${SYS_PY} --version))"

# Check if required modules exist in SYS_PY; if not, create local .venv automatically
if "${SYS_PY}" -c 'import fastapi, uvicorn, pydantic, AppKit, ApplicationServices, Quartz, Vision' 2>/dev/null; then
  echo "✓ 当前 Python 环境依赖齐全，免创建虚拟环境"
  ACTIVE_PY="${SYS_PY}"
else
  echo "→ 正在创建独立虚拟环境 (.venv) 并安装 PyObjC / FastAPI 依赖..."
  "${SYS_PY}" -m venv "${ROOT_DIR}/.venv"
  ACTIVE_PY="${ROOT_DIR}/.venv/bin/python3"
  "${ACTIVE_PY}" -m pip install --upgrade pip -q
  "${ACTIVE_PY}" -m pip install -q \
    fastapi uvicorn pydantic Pillow \
    pyobjc-core pyobjc-framework-Cocoa pyobjc-framework-Quartz \
    pyobjc-framework-ApplicationServices pyobjc-framework-Vision
  echo "✓ 依赖安装完成"
fi

chmod +x "${ROOT_DIR}/bin/ihand" "${ROOT_DIR}/scripts/install_integrations.py"

echo "→ 正在编译原生权限守护进程 (InvisibleHandDaemon.app) 与幻影悬浮窗 (InvisibleHandConsole.app)..."
IHAND_PYTHON="${ACTIVE_PY}" "${ROOT_DIR}/bin/ihand" daemon install-launchd >/dev/null
IHAND_PYTHON="${ACTIVE_PY}" "${ROOT_DIR}/bin/ihand" ui build >/dev/null
echo "✓ 原生 macOS 应用编译完成 -> ~/Applications/"

echo "→ 正在自动接入本机 AI 智能体 (MCP + Skills)..."
"${ACTIVE_PY}" "${ROOT_DIR}/scripts/install_integrations.py"

echo "→ 正在拉起后台守护进程与右上角幻影悬浮窗..."
IHAND_PYTHON="${ACTIVE_PY}" "${ROOT_DIR}/bin/ihand" daemon start >/dev/null
IHAND_PYTHON="${ACTIVE_PY}" "${ROOT_DIR}/bin/ihand" ui >/dev/null

echo ""
echo "=========================================================="
echo "🎉 安装完成！只剩最后 1 步（macOS 首次安全授权，仅需一次）："
echo "1. 即将为你自动打开「系统设置 -> 隐私与安全 -> 辅助功能」"
echo "2. 点击左下角「+」，找到并勾选："
echo "   ~/Applications/InvisibleHandDaemon.app"
echo "   （如需离线 OCR 截屏兜底，在「屏幕录制」中也同样勾选它）"
echo "3. 勾选后执行下面一行重启守护进程即永久生效："
echo "   ~/.local/bin/ihand daemon stop && ~/.local/bin/ihand daemon start"
echo "=========================================================="

IHAND_PYTHON="${ACTIVE_PY}" "${ROOT_DIR}/bin/ihand" permissions --pane accessibility >/dev/null 2>&1 || true
