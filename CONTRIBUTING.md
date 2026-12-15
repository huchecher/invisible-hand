# Contributing to Invisible Hand

We welcome pull requests, App Profiles, zero-token Playbooks, bug reports, and macOS compatibility improvements!

## High-Impact Ways to Contribute

1. **App Expert Profiles (`ihand/profiles.py`)**: Add semantic navigation tips, shortcuts, and AX quirks for popular macOS apps (Figma, Notion, WeChat, Lark/Feishu, Slack, Final Cut, Jianying/CapCut, etc.).
2. **Reusable Playbooks**: Share parameterized `{{var}}` Playbooks that run at zero LLM token cost.
3. **Reliability & Edge-Case Tests (`tests/test_all.py`)**: Add regressions for tricky Cocoa/SwiftUI/Electron/WebKit controls.
4. **Documentation & Demos**: Translations, tutorials, and MCP client integration guides.

## Local Development Setup

```bash
git clone https://github.com/huchecher/invisible-hand.git
cd invisible-hand
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn pydantic Pillow \
  pyobjc-core pyobjc-framework-Cocoa pyobjc-framework-Quartz \
  pyobjc-framework-ApplicationServices pyobjc-framework-Vision
```

## Running Tests

```bash
python3 tests/test_all.py
```

All 18 test suites must pass before opening a PR. Please keep commits focused and avoid modifying `InvisibleHandDaemon.app` TCC behavior without testing Accessibility persistence on macOS.
