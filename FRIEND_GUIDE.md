# 无形之手 Pro (Invisible Hand v4.0) · 安装、接入与进阶指南

## 一、零终端图形化安装（推荐：双击 `.dmg` 即可）

1. 双击打开 **`InvisibleHandPro-v4.0.dmg`**，双击里面的 **「安装无形之手 Pro.app」**（如遇首次未知开发者提示，右键点「打开」一次即可）。
2. 点击窗口中的 **「⚡ 一键安装无形之手 Pro v4.0」**：程序会自动部署引擎、编译守护进程与右上角幻影悬浮窗，并自动接入本机主流 AI 智能体。
3. 点击完成页的 **「打开『辅助功能』勾选 InvisibleHandDaemon」**，在系统设置里点 `+` 添加并打开 `~/Applications/InvisibleHandDaemon.app` 开关（建议顺手在「屏幕录制」中也勾上它，用于离线 OCR 与纯图标打标）。

> **备选命令行安装**：若使用 `.zip` 源码包，解压至固定目录后执行 `bash install.sh` 即可。

---

## 二、AI 智能体如何通过 MCP 连接？

### 1. 自动免配（安装器已一键挂载）
已自动写入以下客户端配置，重启对应软件即可直接调用 `invisible-hand` 的 10 大工具：
- **Claude Code**（`~/.claude.json` + `~/.claude/skills/invisible-hand`）
- **Claude Desktop**（`~/Library/Application Support/Claude/claude_desktop_config.json`）
- **Google Antigravity**（`~/.gemini/config/mcp_config.json` + `~/.gemini/config/skills/invisible-hand`）
- **Cursor**（`~/.cursor/mcp.json`）

### 2. 任意其它 MCP 客户端手动配置
```json
{
  "mcpServers": {
    "invisible-hand": {
      "command": "/Users/<你的Mac用户名>/.local/bin/ihand",
      "args": ["mcp"]
    }
  }
}
```

---

## 三、v4.0 王牌新特性速览

1. **⏺ 人类示教录制（零 Token 剧本）**：点击右上角幻影悬浮窗顶部的 **`⏺`** 录制图标，亲自演示一遍固定流程，再点一下停止即可保存为剧本，后续智能体或命令行（`ihand playbook run <名称>`）可毫秒级零推理回放！
2. **原生文件框一键穿透（`hands_pick_file`）**：点击网页/应用上传按钮弹出系统文件框后，智能体直接按路径直投选中文件，告别翻目录死角。
3. **35ms 瞬移微悬停归位（`hover`）**：自动唤醒公众号封面等悬停隐藏菜单，触发后物理鼠标瞬间归位原处，零打扰。
4. **SoM 纯图标视觉标号（`--som`）**：在剪映、画布等自绘无字图标软件中自动给图标打上数字角标，精准定位。
5. **离座手机远程审批**：运行 `ihand remote --webhook "https://open.feishu.cn/..."` 绑定飞书 / 企业微信 / Bark 后，人不在电脑前也能在手机上一键批准或拒绝高危操作！
