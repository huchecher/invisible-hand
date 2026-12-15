<div align="center">

<img src="assets/icon-256.png" width="112" height="112" alt="Invisible Hand Icon" />

# Invisible Hand

### **Stop letting AI hijack your cursor.**
**A local-first, 7-layer macOS Computer-Use Engine that lets AI agents operate your Mac silently in the background — without stealing your mouse, focus, or screen.**

[![Version](https://img.shields.io/badge/version-v5.4.0-06B6D4?style=flat-square)](https://github.com/huchecher/invisible-hand)
[![Platform](https://img.shields.io/badge/macOS-Apple%20Silicon%20%7C%20Intel-111318?style=flat-square&logo=apple&logoColor=white)](https://github.com/huchecher/invisible-hand)
[![MCP](https://img.shields.io/badge/MCP-Native%20Stdio%20Server-10B981?style=flat-square)](https://modelcontextprotocol.io)
[![License](https://img.shields.io/badge/license-Apache--2.0-F59E0B?style=flat-square)](LICENSE)
[![Tests](https://img.shields.io/badge/test%20suites-18%2F18%20passing-10B981?style=flat-square)](tests/test_all.py)

[**English**](README.md) · [**简体中文**](README_CN.md) · [**Security Model**](SECURITY.md) · [**Contributing**](CONTRIBUTING.md)

</div>

---

## Why Invisible Hand?

Most "Computer Use" agents work like a slow intern: take a full-screen screenshot, guess `(x, y)` pixels, steal your mouse cursor, click blindly, and repeat. You are forced to sit there and watch your own computer get hijacked.

**Invisible Hand flips the paradigm.** It compiles a native macOS daemon (`InvisibleHandDaemon.app`) and routes every agent request through a **7-layer semantic execution funnel** — from zero-UI system intents (`sdef` / Shortcuts) and cursorless Accessibility (`AXPress` / `AXValue`), to occluded-window X-ray capture (`CGWindowID`), a 20-tab headless shadow browser pool, and Apple Vision Set-of-Mark (SoM) icon tagging.

| Capability | Traditional Screenshot Agents | **Invisible Hand v5.4** |
| :--- | :--- | :--- |
| **Mouse & Focus** | Steals your cursor & foreground window | **Zero cursor movement** for Layer 0–3; 35ms micro-hover snap-back |
| **Occluded Windows** | Blind when another window covers target | **`CGWindowID` X-ray capture** sees & controls windows buried underneath |
| **Multi-Agent Concurrency** | Agents fight over screen & clipboard | **Dual-layer app/seat locks** + strict per-agent window pinning |
| **macOS TCC Permissions** | Breaks across Claude / Codex / Terminal | **Grant once** to `InvisibleHandDaemon.app`; shared by all MCP/CLI agents |
| **Browser Parallelism** | Opens visible windows one by one | **Headless ShadowWeb Pool** runs 20+ tabs concurrently with 0 windows |
| **Undo & Auditability** | Irreversible side effects | **APFS zero-copy TimeMachine** (`renamex_np` atomic swap) + `/replay` theater |
| **Crash & Pause Safety** | Re-runs steps or ignores cancel | **SQLite WAL step ledger**, exact-once crash resume & instant cooperative pause |
| **Prompt Injection Defense** | Blindly obeys hidden web instructions | **Untrusted web sanitizer** + cross-app secret exfiltration taint firewall |

---

## Visual Showcase

### Phantom HUD — Obsidian Carbon & Moonlight Wireframes
A native SwiftUI floating HUD & menu bar console (`InvisibleHandConsole.app`) that collapses into a minimal Dynamic Island capsule while agents work, and expands on demand for **L3 Human Approval**, **TimeMachine Undo**, and **Local Privacy Auditing**.

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/hud-control.png" alt="Phantom HUD Control Deck" /><br/>
      <sub><b>Control Deck</b> · Live speed profile, panic lock & playbook launcher</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/hud-approval.png" alt="L3 Security Approval Gate" /><br/>
      <sub><b>L2/L3 Security Gate</b> · High-risk actions pause for 1-click confirmation</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/hud-replay.png" alt="Black-Box Replay & APFS TimeMachine" /><br/>
      <sub><b>Flight Recorder & TimeMachine</b> · Frame-by-frame replay + 1-click rollback</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/hud-trust.png" alt="Local Privacy & Memory Ledger" /><br/>
      <sub><b>Local Trust Ledger</b> · 100% offline SQLite memory & taint-guard telemetry</sub>
    </td>
  </tr>
</table>

### Occluded Background Window X-Ray & Set-of-Mark (SoM) Vision
Even when a target window is **completely buried behind other windows** — or uses custom icon-only canvases with zero AX labels — Invisible Hand captures its clean layer via `CGWindowID` and overlays numbered neon SoM badges using Apple's on-device Neural Engine Vision framework.

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/occluded-xray.png" alt="Occluded Background Window X-Ray" /><br/>
      <sub><b>Background Window X-Ray</b> · Clean capture without raising window to front</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/som-vision.png" alt="Apple Vision OCR + Set-of-Mark Icon Tagging" /><br/>
      <sub><b>Apple Vision + SoM 2.0</b> · On-device CJK/EN OCR + pure-icon badge detection</sub>
    </td>
  </tr>
</table>

---

## 7-Layer Execution Architecture

```mermaid
flowchart TD
    Agents["AI Agents (Claude Code · Codex · Cursor · Antigravity · CLI)"]
    MCP["MCP Stdio Server / Authenticated Loopback API (127.0.0.1:17880)"]
    Bus["Router · Safety Gate (L1/L2/L3) · Multi-Agent Lock · Prompt Immunity"]

    L0["Layer 0 · IntentHand (sdef Dictionary + Apple Shortcuts + Batch AppleEvents)"]
    L1["Layer 1 · AxHand (PyObjC Accessibility · @s:e Refs · Smart Prune · NSOpenPanel)"]
    L2["Layer 2 · WebHand (Zero-Dep Stdlib CDP + Safari/Chrome JXA DOM Bridge)"]
    L3["Layer 3 · ShadowWebPool (20+ Parallel Headless Chrome Tabs · 0 Visible Windows)"]
    L4["Layer 4 · VisionHand 2.0 (Apple Vision Offline OCR + Set-of-Mark + CGWindowID X-Ray)"]
    L5["Layer 5 · MobileHand (macOS Native iPhone Mirroring + ADB)"]
    L6["Layer 6 · Persistence & Trust (APFS TimeMachine · Flight Replay · Memory Graph · Durable Jobs)"]

    Agents --> MCP --> Bus
    Bus --> L0
    Bus --> L1
    Bus --> L2
    Bus --> L3
    Bus --> L4
    Bus --> L5
    Bus --> L6
```

---

## Key Features

- **Layer 0 Native System Intents (`IntentHand`)**: Inspects any macOS app's `/usr/bin/sdef` dictionary, executes Apple Shortcuts, and runs zero-UI batch intents (`notes.create` with concurrent dedup, `notes.search`, `reminders.create`, `browser.tabs`, `finder.selection`, `mail.draft`) in ~200ms without moving the cursor.
- **Qualified Snapshot Refs (`@s<id>:e<idx>`) & Smart List Pruning**: Automatically folds 200+ repetitive table/outline rows (preserving head, selection, and tail) so LLMs stay within token budgets, and validates element identity before acting (`STALE_REF` / `SNAPSHOT_EXPIRED` protection).
- **Zero-Interference Multi-Agent Coordination**: Cross-app parallelism, per-app FIFO mutexes, clipboard locking, and strict `hands_pin_window` isolation so multiple agents never collide.
- **Native `NSOpenPanel` / `NSSavePanel` Penetration (`hands_pick_file`)**: Handles macOS ViewBridge out-of-process `openAndSavePanelService` dialogs with Unicode/space/`#` file paths and verifies dialog closure.
- **APFS TimeMachine & Black-Box `/replay` Theater**: Zero-copy `cp -cR` file/directory checkpoints with Darwin kernel `renamex_np(..., RENAME_SWAP)` atomic rollback (0ms missing-path window), plus a local web replay player at `http://127.0.0.1:17880/replay`.
- **Crash-Safe Multi-Day Durable Jobs**: SQLite WAL job & step engine (`after_seconds`, `file_glob`, `window_text`) with atomic single-claim, exact-once `SIGKILL` crash recovery, and instant cooperative pause (`paused` CAS guard).
- **Local Personal Memory & Zero-Token Playbooks**: Remembers your preferred folders, style rules, and parameterized `{{var}}` Playbooks (including Teach-Mode recording) stored strictly in local SQLite (`~/.invisible-hand/memory.db`).

---

## Quick Start (60 Seconds)

### Prerequisites
- macOS 13+ (tested on macOS 26.5 Apple Silicon)
- Xcode Command Line Tools (`clang`, `swiftc`) & Python 3.11+

### 1. Clone & One-Click Install

```bash
git clone https://github.com/huchecher/invisible-hand.git
cd invisible-hand
./install.sh
```

What `./install.sh` does automatically:
1. Installs Python dependencies (`fastapi`, `uvicorn`, `pydantic`, `Pillow`, `pyobjc-*`) into a clean `.venv` (if not already present).
2. Compiles native `~/Applications/InvisibleHandDaemon.app` (Mach-O linked to `Python.framework`) and `~/Applications/InvisibleHandConsole.app` (SwiftUI Phantom HUD).
3. Registers `ihand` CLI (`~/.local/bin/ihand`) and auto-configures MCP integrations.
4. Opens **System Settings -> Privacy & Security -> Accessibility**.

### 2. Grant One-Time macOS Permission
1. In **Accessibility**, click `+` and add `~/Applications/InvisibleHandDaemon.app`.
2. *(Optional, for Vision OCR & occluded window X-ray)* Add the same app in **Screen Recording**.
3. Restart the daemon once so macOS TCC picks up the grant:

```bash
ihand daemon stop && ihand daemon start
ihand doctor
```

You should see `"ax_trusted_in_current_process": true` and all 7 hands ready. Open the web console & replay theater anytime at:
- Control & Approval Bus: `http://127.0.0.1:17880`
- Black-Box Replay Theater: `http://127.0.0.1:17880/replay`

> **Note on unsigned binaries / Gatekeeper**: Because open-source builds use local ad-hoc signing (`codesign --sign -`), if you download a prebuilt `.dmg` instead of running `./install.sh`, clear quarantine once before opening: `xattr -cr "/Applications/Install Invisible Hand.app"`.

---

## Connect Any AI Agent (MCP)

Invisible Hand ships a zero-dependency **MCP stdio server** (`ihand mcp`) exposing 14 high-leverage tools (`hands_status`, `hands_list_apps`, `hands_open_app`, `hands_snapshot`, `hands_act`, `hands_pick_file`, `hands_batch`, `hands_key`, `hands_playbooks`, `hands_pin_window`, `hands_intent`, `hands_memory`, `hands_timemachine`, `hands_autonomous`, `hands_approvals`).

### Claude Code / Codex / Cursor / Antigravity (`mcpServers`)

```json
{
  "mcpServers": {
    "invisible-hand": {
      "command": "/Users/<your-user>/.local/bin/ihand",
      "args": ["mcp"]
    }
  }
}
```

### CLI Examples

```bash
# Health check & permission status
ihand doctor

# Layer 0: Inspect Safari's native AppleScript/sdef capabilities (no UI)
ihand intent --action inspect_sdef --app "Safari"

# Zero-cursor Accessibility snapshot of Finder (with smart list pruning)
ihand snapshot --app "Finder"

# Occluded background window X-ray + Apple Vision Set-of-Mark icon tagging
ihand snapshot --app "Notes" --target vision --som --background

# Create a zero-copy APFS TimeMachine checkpoint before editing a folder
ihand undo --checkpoint-file ~/Documents/invoices

# Launch 20-tab headless shadow browser batch
ihand shadow --urls "https://example.com" "https://www.iana.org"
```

---

## Verification & Quality

Run the full 18-suite automated test harness (covering SnapshotStore, Smart Pruning, SoM Vision, SafetyGate, Multi-Agent Concurrency, Prompt Injection Immunity, APFS Atomic Swap, Durable Job Crash/Pause Recovery, and live Headless Chrome CDP DOM edge cases):

```bash
python3 tests/test_all.py
```

---

## License & Disclaimer

Licensed under the [Apache License 2.0](LICENSE).  
Invisible Hand is intended strictly for **authorized personal automation and local agent orchestration**. See [SECURITY.md](SECURITY.md) for our threat model and vulnerability reporting policy.
