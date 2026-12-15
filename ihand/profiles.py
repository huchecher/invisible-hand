"""Built-in macOS Application Expert Profiles (v4.0 Pillar 3).

Encodes battle-tested macOS app quirks so every agent immediately gets expert-level reliability
without wasting turns rediscovering app-specific behaviors!
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class AppProfile:
    id: str
    display_name: str
    bundle_ids: tuple[str, ...]
    aliases: tuple[str, ...]
    wake_enhanced_ax: bool = False
    prefer_som_vision: bool = False
    tips: tuple[str, ...] = field(default_factory=tuple)
    shortcuts: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


BUILTIN_PROFILES: tuple[AppProfile, ...] = (
    AppProfile(
        id="wechat",
        display_name="微信 (WeChat 4.x)",
        bundle_ids=("com.tencent.xinwechat",),
        aliases=("wechat", "weixin", "微信"),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·微信] 聊天输入框 (AXTextArea) 支持 set_value 零光标直写并读回验证。",
            "[专家档案·微信] Send 按钮对 AXPress 不触发发送；获批对外发送后，请先 focus 输入框再调用 hands_key(app_name='WeChat', key='enter') 直投回车发送！",
        ),
        shortcuts={"search": "cmd+f", "send": "enter"},
    ),
    AppProfile(
        id="safari",
        display_name="Safari 浏览器",
        bundle_ids=("com.apple.safari",),
        aliases=("safari",),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·Safari] 已自动唤醒 AXWebArea 网页无障碍树；遇到鼠标悬停才展开的隐藏菜单（如公众号封面『+ 拖拽或选择封面』），调用 hands_act(kind='hover', ref=...) 即可 35ms 瞬移触发并自动归位鼠标！",
            "[专家档案·Safari] 点击上传按钮弹出系统文件选择框后，直接调用 hands_pick_file(file_path='/绝对路径') 一键穿透上传，无需人工翻目录。",
        ),
        shortcuts={"new_tab": "cmd+t", "address_bar": "cmd+l", "paste": "Edit -> Paste"},
    ),
    AppProfile(
        id="chrome",
        display_name="Google Chrome / Arc / Brave",
        bundle_ids=("com.google.chrome", "company.thebrowser.browser", "com.brave.browser", "com.microsoft.edgemac"),
        aliases=("google chrome", "chrome", "arc", "brave browser", "microsoft edge"),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·浏览器] 已唤醒完整 DOM 无障碍树；遇到 CSS :hover 菜单用 kind='hover'，遇到文件上传框直接调 hands_pick_file(file_path=...)。",
        ),
        shortcuts={"new_tab": "cmd+t", "address_bar": "cmd+l"},
    ),
    AppProfile(
        id="apple_notes",
        display_name="苹果备忘录 (Notes)",
        bundle_ids=("com.apple.notes",),
        aliases=("notes", "备忘录"),
        wake_enhanced_ax=False,
        tips=(
            "[专家档案·备忘录] 左侧长笔记列表已启用智能折叠，右侧正文区为 AXTextArea（支持 set_value 或 type_text）；新建备忘录用 hands_key(app_name='Notes', key='cmd+n')。",
        ),
        shortcuts={"new_note": "cmd+n", "search": "cmd+opt+f"},
    ),
    AppProfile(
        id="feishu",
        display_name="飞书 / Lark",
        bundle_ids=("com.electron.lark", "com.bytedance.feishu"),
        aliases=("feishu", "lark", "飞书"),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·飞书] 已自动注入 AXManualAccessibility 唤醒 Electron 渲染树；全局搜索快捷键为 cmd+k，富文本框支持 type_text 剪贴板无损输入。",
        ),
        shortcuts={"quick_jump": "cmd+k", "send": "enter"},
    ),
    AppProfile(
        id="dingtalk",
        display_name="钉钉 (DingTalk)",
        bundle_ids=("com.alibaba.dingtalkmac",),
        aliases=("dingtalk", "钉钉"),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·钉钉] 已开启 Electron 无障碍增强；搜索联系人可用 cmd+f，无名自绘图标可用 hands_snapshot(target='vision', som=true) 视觉打标。",
        ),
        shortcuts={"search": "cmd+f"},
    ),
    AppProfile(
        id="obsidian",
        display_name="Obsidian 知识库",
        bundle_ids=("md.obsidian",),
        aliases=("obsidian",),
        wake_enhanced_ax=True,
        tips=(
            "[专家档案·Obsidian] 命令面板快捷键为 cmd+p，快速切换笔记为 cmd+o；已自动唤醒 CodeMirror 无障碍节点。",
        ),
        shortcuts={"command_palette": "cmd+p", "quick_switcher": "cmd+o"},
    ),
    AppProfile(
        id="jianying",
        display_name="剪映专业版 / CapCut",
        bundle_ids=("com.lemon.lvpro", "com.lemon.capcutmac"),
        aliases=("剪映专业版", "jianyingpro", "capcut"),
        wake_enhanced_ax=False,
        prefer_som_vision=True,
        tips=(
            "[专家档案·剪映] 剪映采用自绘 OpenGL/Metal 画布，标准 AX 节点较少；强烈建议调用 hands_snapshot(target='vision', som=true) 生成带编号的 SoM 视觉打标图进行精准操控！",
        ),
        shortcuts={"split": "cmd+b", "export": "cmd+e", "play_pause": "space"},
    ),
    AppProfile(
        id="finder",
        display_name="访达 (Finder)",
        bundle_ids=("com.apple.finder",),
        aliases=("finder", "访达"),
        wake_enhanced_ax=False,
        tips=(
            "[专家档案·Finder] 优先通过 select_menu 操作顶部菜单栏（如 ['文件', '新建文件夹']），跳转任意目录可用 cmd+shift+g。",
        ),
        shortcuts={"go_to_folder": "cmd+shift+g", "new_folder": "cmd+shift+n"},
    ),
)


def match_app_profile(app_name: str = "", bundle_id: str = "") -> AppProfile | None:
    b_low = (bundle_id or "").strip().casefold()
    n_low = (app_name or "").strip().casefold()
    for prof in BUILTIN_PROFILES:
        if b_low and any(b_low == bid or b_low.startswith(bid) for bid in prof.bundle_ids):
            return prof
        if n_low and any(n_low == al or al in n_low for al in prof.aliases):
            return prof
    return None


def list_app_profiles() -> list[dict[str, Any]]:
    return [p.to_dict() for p in BUILTIN_PROFILES]
