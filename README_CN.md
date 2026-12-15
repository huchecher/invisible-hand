<div align="center">

<img src="assets/icon-256.png" width="112" height="112" alt="无形之手图标" />

# 无形之手 · Invisible Hand

### **别再让 AI 抢走你的鼠标了。**
**本地优先、7 层融合的 macOS 自主数字分身引擎 —— 让所有 AI 智能体在你看不见的后台静默干活，全程不抢光标、不抢焦点、一切可时光机一键回滚。**

[![Version](https://img.shields.io/badge/version-v5.4.0-06B6D4?style=flat-square)](https://github.com/huchecher/invisible-hand)
[![Platform](https://img.shields.io/badge/macOS-Apple%20Silicon%20%7C%20Intel-111318?style=flat-square&logo=apple&logoColor=white)](https://github.com/huchecher/invisible-hand)
[![MCP](https://img.shields.io/badge/MCP-零依赖原生服务-10B981?style=flat-square)](https://modelcontextprotocol.io)
[![License](https://img.shields.io/badge/license-Apache--2.0-F59E0B?style=flat-square)](LICENSE)
[![Tests](https://img.shields.io/badge/自动化测试-18%2F18%20全通过-10B981?style=flat-square)](tests/test_all.py)

[**English**](README.md) · [**简体中文**](README_CN.md) · [**安全模型**](SECURITY.md) · [**参与贡献**](CONTRIBUTING.md)

</div>

---

## 为什么做「无形之手」？

市面上的 Computer Use 智能体，大多还停留在**「截一张全屏图 → 让模型猜坐标 → 抢走你的鼠标点一下 → 再截屏」**的慢吞吞实习生阶段——AI 干活时，你只能双手离开键盘干瞪眼。

**无形之手从底层重构了范式**：它在 macOS 本机编译独立权限守护进程（`InvisibleHandDaemon.app`），将所有智能体指令按 **7 层语义漏斗** 精准路由——能走第 0 层系统原生意图（`sdef` / Shortcuts）绝不点界面；能走后台零光标 `AXPress` 绝不抢焦点；被其它窗口压在底下的软件，直接通过 `CGWindowID` 单窗透视；查十几个网页直接拉起 20 路无头影子浏览器并发，屏幕上不弹一个窗口。

| 维度 | 传统截屏点击 Agent | **无形之手 v5.4** |
| :--- | :--- | :--- |
| **光标与焦点干扰** | 频繁抢走鼠标、强行置顶窗口 | **第 0–3 层全程零光标移动**；CSS `:hover` 35ms 瞬移后 0pt 归位 |
| **被遮挡窗口操控** | 窗口被盖住即彻底“失明” | **`CGWindowID` 后台单窗透视**，压在最底层也能拍出干净画面并操控 |
| **多智能体并发** | 多个 Agent 抢屏幕、串剪贴板打架 | **应用级 + 物理席位双层并发锁** + 严格锁窗防串窗 |
| **macOS 权限痛点** | 换个终端 / IDE / Agent 就掉权限 | **一次授权 `InvisibleHandDaemon.app`**，Claude / Codex / Cursor 全共享 |
| **多网页并发调研** | 逐个打开可见浏览器窗口 | **无头影子浏览器池**，20+ 标签页后台零窗口并发 |
| **撤销与过程回放** | 改错文件、误点按钮无法回头 | **APFS 写时复制 0 开销时光机**（内核级原子交换）+ `/replay` 逐帧回放剧场 |
| **崩溃与暂停可靠度** | 重启重跑已执行步骤、暂停关不掉 | **SQLite WAL 步级账本**，强杀精确断点续跑、暂停立即拦截零越界 |
| **防网页欺骗与防泄密** | 容易被网页隐藏提示词劫持 | **网页提示词注入脱毒** + 跨应用机密外传污点追踪防火墙 |

---

## 视觉与实机界面预览

### 幻影悬浮窗 HUD · Obsidian Carbon 曜石碳黑美学
原生 SwiftUI 编写的桌面控制台与菜单栏精灵（`InvisibleHandConsole.app`）：平时折叠成极简灵动岛胶囊静默待命，遇到高危动作自动展开 **L3 人工审批护盾**，随时一键 **时光机回滚** 或查阅 **全本地隐私账本**。

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/hud-control.png" alt="幻影控制台" /><br/>
      <sub><b>总线控制面板</b> · 实时调速档位、一键急停锁与零 Token 剧本启动器</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/hud-approval.png" alt="L3 安全审批护盾" /><br/>
      <sub><b>L2/L3 安全闸门</b> · 支付、删除、外发自动挂起等待人工放行</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/hud-replay.png" alt="黑匣子回放与时光机" /><br/>
      <sub><b>黑匣子回放与时光机</b> · 逐帧核查动作过程 + 一键无损回滚</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/hud-trust.png" alt="透明隐私与记忆账本" /><br/>
      <sub><b>全本地信任账本</b> · 离线 SQLite 记忆库与防泄密污点追踪</sub>
    </td>
  </tr>
</table>

### 被遮挡窗口后台透视 & Apple Vision Set-of-Mark (SoM) 打标
哪怕目标窗口被完全盖在最底层，或者遇到自绘画布、剪映等无文字纯图标界面，无形之手也能直接透视截出干净单窗，并用 Apple 神经引擎离线 OCR + SoM 霓虹编号角标精准定位。

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/images/occluded-xray.png" alt="被遮挡窗口后台透视" /><br/>
      <sub><b>后台单窗透视 X-Ray</b> · 窗口不置顶也能干净采图与操控</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/images/som-vision.png" alt="Apple Vision OCR + SoM 纯图标打标" /><br/>
      <sub><b>Apple Vision + SoM 2.0</b> · 离线中英 OCR + 纯图标边缘检测角标</sub>
    </td>
  </tr>
</table>

---

## 7 层执行引擎架构

```mermaid
flowchart TD
    Agents["任意 AI 智能体 (Claude Code · Codex · Cursor · Antigravity · CLI)"]
    MCP["零依赖 MCP Stdio 服务 / 本机令牌鉴权总线 (127.0.0.1:17880)"]
    Bus["智能路由器 · L1/L2/L3 安全闸门 · 多智能体并发锁 · 防注入防火墙"]

    L0["第 0 层 · IntentHand (sdef 应用字典自省 + Apple Shortcuts + 批量 AppleEvents)"]
    L1["第 1 层 · AxHand (PyObjC 语义直驱 · @s:e 引用 · 长列表智能折叠 · 原生文件框穿透)"]
    L2["第 2 层 · WebHand (纯标准库 CDP WebSocket + Safari/Chrome JXA DOM 双通道)"]
    L3["第 3 层 · ShadowWebPool (20+ 路无头影子 Chrome 并发池 · 屏幕上零窗口)"]
    L4["第 4 层 · VisionHand 2.0 (Apple Vision 离线中英 OCR + SoM 纯图标打标 + 单窗透视)"]
    L5["第 5 层 · MobileHand (macOS 原生 iPhone 镜像 + Android ADB)"]
    L6["第 6 层 · 信任与持久层 (APFS 时光机 · 黑匣子回放 · 本地记忆图谱 · 跨重启长任务)"]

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

## 60 秒快速启用

### 环境要求
- macOS 13 及以上（已在 macOS 26.5 Apple Silicon 深度实机验证）
- Xcode Command Line Tools（`clang`、`swiftc`）与 Python 3.11+

### 第一步：克隆并一键部署

```bash
git clone https://github.com/huchecher/invisible-hand.git
cd invisible-hand
./install.sh
```

`./install.sh` 会自动完成：
1. 检测或创建独立 `.venv` 并安装 `fastapi`、`uvicorn`、`pydantic`、`Pillow`、`pyobjc-*`。
2. 编译本机原生 `~/Applications/InvisibleHandDaemon.app` 与 SwiftUI 幻影悬浮窗 `~/Applications/InvisibleHandConsole.app`。
3. 挂载全局命令 `ihand`（`~/.local/bin/ihand`）并自动写入本机智能体 MCP / Skill 配置。
4. 自动弹出「系统设置 → 隐私与安全 → 辅助功能」授权页。

### 第二步：完成一次性 macOS 系统授权
1. 在「**辅助功能**」中点 `+`，添加并勾选 `~/Applications/InvisibleHandDaemon.app`。
2. *（可选，如需离线 OCR 与被遮挡单窗透视）* 在「**屏幕录制**」中同样勾选它。
3. 重启一次守护进程让授权永久生效并体检：

```bash
ihand daemon stop && ihand daemon start
ihand doctor
```

看到 `"ax_trusted_in_current_process": true` 且 7 层手全部 `available: true` 即大功告成！随时可访问：
- 总线控制台与安全护盾：`http://127.0.0.1:17880`
- 黑匣子飞行回放与时光机剧场：`http://127.0.0.1:17880/replay`

> **关于 macOS Gatekeeper 提示**：开源编译版默认采用本机自签名（`codesign --sign -`）。如果朋友直接下载 Release 里的 `.dmg` 安装包而非跑 `./install.sh`，首次打开前执行一次 `xattr -cr "/Volumes/无形之手 Pro v5.4/安装无形之手 Pro.app"` 即可丝滑启动。

---

## 接入任意 AI 智能体（MCP）

内置零依赖标准 **MCP Stdio 服务端**（`ihand mcp`），原生暴露 15 个高杠杆工具（`hands_status`、`hands_snapshot`、`hands_act`、`hands_pick_file`、`hands_batch`、`hands_pin_window`、`hands_intent`、`hands_memory`、`hands_timemachine`、`hands_autonomous` 等）：

```json
{
  "mcpServers": {
    "invisible-hand": {
      "command": "/Users/<你的用户名>/.local/bin/ihand",
      "args": ["mcp"]
    }
  }
}
```

### 常用命令行示例

```bash
# 查看守护进程与 7 层手体检报告
ihand doctor

# 第 0 层：免界面自省 Safari 支持的所有原生系统命令
ihand intent --action inspect_sdef --app "Safari"

# 零光标干扰读取 Finder 语义快照（自动折叠超长列表）
ihand snapshot --app "Finder"

# 被遮挡后台单窗透视 + Apple Vision SoM 纯图标打标
ihand snapshot --app "Notes" --target vision --som --background

# 修改本地目录前打下 0 空间开销 APFS 时光机快照
ihand undo --checkpoint-file ~/Documents/invoices

# 无头影子浏览器多页并发抓取
ihand shadow --urls "https://example.com" "https://www.iana.org"
```

---

## 自动化测试

项目内置 18 套全链路自动化对抗测试（涵盖快照过期校验、长列表折叠、SoM 视觉打标、安全闸门、多智能体并发锁、防提示词注入、APFS 同卷原子回滚、长任务崩溃续跑与暂停拦截、以及真实无头 Chrome CDP DOM 边界）：

```bash
python3 tests/test_all.py
```

---

## 开源协议与安全声明

本项目基于 [Apache-2.0](LICENSE) 开源协议发布。  
无形之手仅用于**个人设备上的合法授权自动化与本地智能体编排**，安全架构与漏洞反馈方式请参阅 [SECURITY.md](SECURITY.md)。
