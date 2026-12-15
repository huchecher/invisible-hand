"""Unified CLI (`ihand` v4.0) for Invisible Hand Pro."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from . import __version__
from .client import (
    APP_BUNDLE_PATH,
    CONSOLE_APP_PATH,
    HandsClient,
    build_macos_console_app,
    build_macos_daemon_app,
    ensure_console_app_running,
    install_launch_agent,
    start_daemon_background,
    stop_daemon,
)
from .daemon import run_daemon
from .mcp_server import main as run_mcp_main
from .profiles import list_app_profiles


def _print(data: dict[str, Any], compact_snap: bool = False) -> int:
    if compact_snap and data.get("snapshot") and isinstance(data["snapshot"], dict):
        snap = dict(data["snapshot"])
        compact_text = snap.pop("compact_text", "")
        snap.pop("elements", None)
        header = {**data, "snapshot": snap}
        print(json.dumps(header, ensure_ascii=False, indent=2))
        if compact_text:
            print("\n" + compact_text)
    else:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    return 0 if data.get("ok", True) else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ihand", description=f"无形之手 Pro v{__version__} — 纯自研全智能体 macOS 自主数字分身控制引擎")
    ap.add_argument("-V", "--version", action="version", version=f"ihand {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="全面体检：守护进程、权限、七大手、并发协调器、记忆库与回放状态")
    p_apps = sub.add_parser("apps", help="列出当前正在运行的 macOS 应用（默认过滤后台辅助进程）")
    p_apps.add_argument("--query", default="", help="按名称或 bundle_id 过滤")
    p_apps.add_argument("--all", dest="include_background", action="store_true", help="包含后台辅助进程")
    sub.add_parser("profiles", help="查看内置 macOS 应用专家适配档案列表")

    p_wins = sub.add_parser("windows", help="列出所有窗口及硬件 CGWindowID（含被底层遮挡的窗口）")
    p_wins.add_argument("--app", dest="app_name", default="")
    p_wins.add_argument("--title", default="")

    p_pin = sub.add_parser("pin", help="为智能体锁定目标窗口（支持后台静默穿透，无需窗口置顶）")
    p_pin.add_argument("app_name", nargs="?", default="", help="目标应用名（不传则查看当前所有锁窗状态）")
    p_pin.add_argument("--window-id", type=int, default=0, help="精确锁定指定 CGWindowID")
    p_pin.add_argument("--title", default="", help="按窗口标题包含词锁定")
    p_pin.add_argument("--agent", default="cli", help="智能体标识")
    p_pin.add_argument("--foreground", action="store_true", help="允许前置（默认后台静默不抢焦点）")
    p_pin.add_argument("--strict", action="store_true", help="严格禁止跨应用操作")
    p_pin.add_argument("--clear", action="store_true", help="解除该智能体的窗口锁定")

    p_perm = sub.add_parser("permissions", help="打开 macOS 隐私与安全授权设置面板")
    p_perm.add_argument("--pane", choices=["accessibility", "screen", "automation"], default="accessibility")
    p_perm.add_argument("--open", action="store_true")

    p_daemon = sub.add_parser("daemon", help="管理本机常驻守护进程 handsd")
    p_daemon.add_argument("action", choices=["start", "stop", "status", "run-foreground", "build-app", "install-launchd"])

    p_ui = sub.add_parser("ui", help="管理原生 macOS 幻影悬浮窗与菜单栏应用 (InvisibleHandConsole.app)")
    p_ui.add_argument("action", nargs="?", choices=["open", "build", "restart", "demo"], default="open")

    p_open = sub.add_parser("open", help="打开并前置应用或 URL（零光标干扰）")
    p_open.add_argument("app_or_url", help="应用名称或 https:// 链接")
    p_open.add_argument("--url", default="")

    p_snap = sub.add_parser("snapshot", help="读取目标界面快照（支持单窗无遮挡透视截屏、长列表折叠与 SoM 纯图标打标）")
    p_snap.add_argument("--target", choices=["auto", "native", "menu", "web", "vision"], default="auto")
    p_snap.add_argument("--app", dest="app_name", default="")
    p_snap.add_argument("--window-id", type=int, default=0, help="指定 CGWindowID 进行后台无遮挡单窗透视截屏")
    p_snap.add_argument("--title", dest="window_title", default="", help="按窗口标题过滤")
    p_snap.add_argument("--bg", "--background", dest="background", action="store_true", help="后台静默模式（不将窗口提到顶层）")
    p_snap.add_argument("--agent", default="cli")
    p_snap.add_argument("--url", default="")
    p_snap.add_argument("--surface", choices=["window", "menubar", "sheet", "alert", "focused"], default="window")
    p_snap.add_argument("--skeleton", action="store_true")
    p_snap.add_argument("--root", dest="root_ref", default="")
    p_snap.add_argument("-i", "--interactive", action="store_true")
    p_snap.add_argument("--no-prune", action="store_true", help="禁用长列表智能折叠")
    p_snap.add_argument("--som", action="store_true", help="开启 Set-of-Mark 纯图标视觉打标")
    p_snap.add_argument("--max", dest="max_elements", type=int, default=250)
    p_snap.add_argument("--full-json", action="store_true")

    p_act = sub.add_parser("act", help="对 @ref 或控件名执行语义动作（含 hover / drag / pick_file）")
    p_act.add_argument(
        "kind",
        choices=["press", "set_value", "type_text", "focus", "check", "uncheck", "scroll", "hover", "drag", "pick_file", "pixel_click"],
    )
    p_act.add_argument("ref_or_text", nargs="?", default="")
    p_act.add_argument("--to-ref", default="", help="drag 终点元素 @ref")
    p_act.add_argument("--app", dest="app_name", default="")
    p_act.add_argument("--name", default="")
    p_act.add_argument("--role", default="")
    p_act.add_argument("--text", default="")
    p_act.add_argument("--file", dest="file_path", default="", help="pick_file 本地文件路径")
    p_act.add_argument("--x", type=float, default=None)
    p_act.add_argument("--y", type=float, default=None)
    p_act.add_argument("--to-x", type=float, default=None)
    p_act.add_argument("--to-y", type=float, default=None)
    p_act.add_argument("--no-snap-back", action="store_true", help="hover/drag 后不将鼠标移回原处")
    p_act.add_argument("--headed", action="store_true")
    p_act.add_argument("--profile", choices=["", "instant", "brisk", "careful", "slow"], default="")
    p_act.add_argument("--force-profile", action="store_true")
    p_act.add_argument("--dry-run", action="store_true")
    p_act.add_argument("--no-verify", action="store_true")
    p_act.add_argument("--token", dest="approval_token", default="")

    p_pick = sub.add_parser("pick-file", help="一键穿透 macOS 原生文件打开/保存弹窗选中指定文件")
    p_pick.add_argument("file_path", help="本地文件绝对路径")
    p_pick.add_argument("--app", dest="app_name", default="")
    p_pick.add_argument("--dry-run", action="store_true")

    p_batch = sub.add_parser("batch", help="一次往返极速执行多步 JSON 动作流水线")
    p_batch.add_argument("steps_json")
    p_batch.add_argument("--app", dest="app_name", default="")
    p_batch.add_argument("--no-verify", action="store_true")

    p_rec = sub.add_parser("record", help="人类示教录制模式（人手操作一遍自动保存为可复用剧本）")
    p_rec.add_argument("action", choices=["start", "stop", "status"])
    p_rec.add_argument("name", nargs="?", default="", help="剧本名称")
    p_rec.add_argument("--desc", default="", help="剧本描述")

    p_pb = sub.add_parser("playbook", help="管理或零 Token 一键回放参数化剧本")
    p_pb.add_argument("action", choices=["list", "show", "run"])
    p_pb.add_argument("name", nargs="?", default="")
    p_pb.add_argument("--var", action="append", default=[], metavar="KEY=VAL", help="传入模板参数，如 --var content=你好")

    p_rem = sub.add_parser("remote", help="配置飞书 / 企业微信 / Bark 手机远程审批推送")
    p_rem.add_argument("--webhook", default=None, help="设置 Webhook URL（传空字符串清除）")
    p_rem.add_argument("--kind", choices=["auto", "feishu", "wecom", "bark", "generic"], default="auto")
    p_rem.add_argument("--base-url", default="", help="可选：Tailscale 或局域网回调地址，如 http://100.x.y.z:17880")

    p_intent = sub.add_parser("intent", help="第 0 层系统原生意图总线（sdef 字典探测 / Shortcuts / 零界面动作）")
    p_intent.add_argument("action", choices=["capabilities", "sdef", "shortcuts", "run-shortcut", "run"])
    p_intent.add_argument("target", nargs="?", default="", help="App名、快捷指令名或内置意图名 (如 notes.create)")
    p_intent.add_argument("--params", default="{}", help="JSON 参数字典")

    p_undo = sub.add_parser("undo", help="时光机：一键回滚上一步修改或创建 APFS 零空间文件快照")
    p_undo.add_argument("--list", action="store_true", help="列出可撤销检查点")
    p_undo.add_argument("--checkpoint-file", default="", help="对指定文件或目录创建 APFS 瞬时快照")
    p_undo.add_argument("--id", default="", help="指定回滚的检查点 ID")

    p_replay = sub.add_parser("replay", help="黑匣子过程回放：列出录像或打开可视化回放播放器")
    p_replay.add_argument("--open", action="store_true", help="在浏览器打开可视化逐帧回放界面")

    p_mem = sub.add_parser("memory", help="个人记忆、品味图谱与任务预检 (越用越懂你)")
    p_mem.add_argument("action", choices=["list", "remember", "recall", "preflight", "habits"])
    p_mem.add_argument("query_or_key", nargs="?", default="")
    p_mem.add_argument("value", nargs="?", default="")
    p_mem.add_argument("--cat", default="preference", choices=["asset_path", "system_entry", "taste_style", "app_lesson", "preference"])
    p_mem.add_argument("--app", default="")

    p_job = sub.add_parser("job", help="跨重启持久化长任务与事件触发器")
    p_job.add_argument("action", choices=["list", "create", "cancel"])
    p_job.add_argument("--title", default="")
    p_job.add_argument("--kind", default="after_seconds", choices=["file_glob", "window_text", "after_seconds"])
    p_job.add_argument("--config", default="{}", help="JSON 监听条件")
    p_job.add_argument("--playbook", default="")
    p_job.add_argument("--id", default="")

    p_shadow = sub.add_parser("shadow", help="多路无头影子浏览器并发提取（零桌面干扰）")
    p_shadow.add_argument("urls", nargs="+", help="要并行处理的多个网页 URL")

    p_mob = sub.add_parser("mobile", help="跨端手机控制（macOS 原生 iPhone 镜像 + Android ADB）")
    p_mob.add_argument("action", choices=["status", "iphone-open", "iphone-snapshot", "iphone-key"], default="status", nargs="?")
    p_mob.add_argument("--key", default="home", choices=["home", "app_switcher", "spotlight"])

    p_menu = sub.add_parser("menu", help="无光标点击顶部菜单路径")
    p_menu.add_argument("app_name")
    p_menu.add_argument("items", nargs="+")
    p_menu.add_argument("--dry-run", action="store_true")
    p_menu.add_argument("--token", dest="approval_token", default="")

    p_key = sub.add_parser("key", help="向指定进程直投按键或组合键")
    p_key.add_argument("app_name")
    p_key.add_argument("key")
    p_key.add_argument("--dry-run", action="store_true")

    p_apr = sub.add_parser("approvals", help="查看或处理 L2/L3 审批单")
    p_apr.add_argument("--approve", default="")
    p_apr.add_argument("--reject", default="")
    p_apr.add_argument("--pending", action="store_true")

    p_panic = sub.add_parser("panic", help="触发或解除全局紧急急停开关")
    p_panic.add_argument("--unlock", action="store_true")

    sub.add_parser("mcp", help="以标准 MCP stdio 服务器模式运行")

    args = ap.parse_args(argv)

    if args.cmd == "mcp":
        return run_mcp_main()

    if args.cmd == "profiles":
        return _print({"ok": True, "profiles": list_app_profiles()})

    if args.cmd == "daemon":
        if args.action == "run-foreground":
            run_daemon()
            return 0
        if args.action == "build-app":
            return _print(build_macos_daemon_app())
        if args.action == "install-launchd":
            return _print(install_launch_agent())
        if args.action == "start":
            return _print(start_daemon_background())
        if args.action == "stop":
            return _print(stop_daemon())
        if args.action == "status":
            c = HandsClient()
            return _print({"ok": True, "daemon_alive": c.daemon_alive(), "app_bundle": str(APP_BUNDLE_PATH), **c.status()})

    if args.cmd == "ui":
        import subprocess as _sp

        if args.action == "build":
            return _print(build_macos_console_app())
        if args.action == "restart":
            _sp.run(["pkill", "-x", "InvisibleHandConsole"], capture_output=True)
            res = build_macos_console_app() if not (CONSOLE_APP_PATH / "Contents/MacOS/InvisibleHandConsole").exists() else {"ok": True}
            ensure_console_app_running()
            return _print({**res, "console_app": str(CONSOLE_APP_PATH), "restarted": True})
        if args.action == "demo":
            ensure_console_app_running()
            c = HandsClient()
            return _print(c._request("POST", "/api/approvals/demo", {}))
        ensure_console_app_running()
        _sp.run(["open", "-a", str(CONSOLE_APP_PATH)], capture_output=True)
        return _print({"ok": True, "console_app": str(CONSOLE_APP_PATH)})

    client = HandsClient(prefer_daemon=True)

    if args.cmd == "doctor":
        st = client.status()
        st["app_bundle"] = str(APP_BUNDLE_PATH)
        return _print(st)

    if args.cmd == "apps":
        return _print(client.list_apps(query=args.query, include_background=args.include_background))

    if args.cmd == "windows":
        return _print(client.list_windows(app_name=args.app_name, title=args.title))

    if args.cmd == "pin":
        if args.clear:
            return _print(client.unpin_window(agent_id=args.agent))
        if not args.app_name and not args.window_id and not args.title:
            return _print(client.list_pins())
        return _print(
            client.pin_window(
                agent_id=args.agent,
                app_name=args.app_name,
                window_id=args.window_id,
                window_title=args.title,
                background=not args.foreground,
                strict=args.strict,
            )
        )

    if args.cmd == "permissions":
        res = client.open_permissions(args.pane)
        res["app_bundle_to_authorize"] = str(APP_BUNDLE_PATH)
        return _print(res)

    if args.cmd == "open":
        is_url = args.app_or_url.startswith(("http://", "https://"))
        return _print(
            client.act(
                kind="open_app",
                app_name="" if is_url else args.app_or_url,
                url=args.app_or_url if is_url else args.url,
                profile="instant",
                verify=False,
                agent_id="cli",
            )
        )

    if args.cmd == "snapshot":
        res = client.snapshot(
            target=args.target,
            app_name=args.app_name,
            window_id=args.window_id,
            window_title=args.window_title,
            background=args.background,
            url=args.url,
            surface=args.surface,
            skeleton=args.skeleton,
            root_ref=args.root_ref,
            interactive_only=args.interactive,
            smart_prune=not args.no_prune,
            som=args.som,
            max_elements=args.max_elements,
            agent_id=args.agent,
        )
        return _print(res, compact_snap=not args.full_json)

    if args.cmd == "pick-file":
        res = client.act(
            kind="pick_file",
            file_path=args.file_path,
            app_name=args.app_name,
            dry_run=args.dry_run,
            agent_id="cli",
        )
        return _print(res, compact_snap=True)

    if args.cmd == "act":
        ref = args.ref_or_text if args.ref_or_text.startswith("@") else ""
        text = args.text or ("" if ref else args.ref_or_text)
        res = client.act(
            kind=args.kind,
            ref=ref,
            to_ref=args.to_ref,
            app_name=args.app_name,
            name=args.name,
            role=args.role,
            text=text,
            file_path=args.file_path or (text if args.kind == "pick_file" else ""),
            x=args.x,
            y=args.y,
            to_x=args.to_x,
            to_y=args.to_y,
            snap_back=not args.no_snap_back,
            headed=args.headed,
            profile=args.profile,
            force_profile=args.force_profile,
            dry_run=args.dry_run,
            verify=not args.no_verify,
            approval_token=args.approval_token,
            agent_id="cli",
        )
        return _print(res, compact_snap=True)

    if args.cmd == "batch":
        steps = json.loads(args.steps_json)
        res = client.batch(steps=steps, app_name=args.app_name, verify_at_end=not args.no_verify, agent_id="cli")
        return _print(res, compact_snap=True)

    if args.cmd == "record":
        if args.action == "start":
            return _print(client.recorder_start(name=args.name))
        if args.action == "stop":
            return _print(client.recorder_stop(name=args.name, description=args.desc))
        return _print(client._request("GET", "/api/recorder/status"))

    if args.cmd == "playbook":
        if args.action == "list":
            return _print(client.list_playbooks())
        if args.action == "show":
            return _print(client.get_playbook(args.name))
        if args.action == "run":
            vmap: dict[str, str] = {}
            for pair in args.var:
                if "=" in pair:
                    k, v = pair.split("=", 1)
                    vmap[k.strip()] = v
            return _print(client.run_playbook(args.name, variables=vmap, agent_id="cli"), compact_snap=True)

    if args.cmd == "remote":
        if args.webhook is not None:
            return _print(client.set_remote_config(args.webhook, webhook_kind=args.kind, callback_base_url=args.base_url))
        return _print(client.get_remote_config())

    if args.cmd == "intent":
        if args.action == "capabilities":
            return _print(client.intent(action="builtin", intent="list_capabilities"))
        if args.action == "sdef":
            return _print(client.intent(action="inspect_sdef", app_name=args.target))
        if args.action == "shortcuts":
            return _print(client.intent(action="list_shortcuts"))
        if args.action == "run-shortcut":
            return _print(client.intent(action="run_shortcut", shortcut_name=args.target))
        return _print(client.intent(action="builtin", intent=args.target, params=json.loads(args.params)))

    if args.cmd == "undo":
        if args.list:
            return _print(client.timemachine_list())
        if args.checkpoint_file:
            return _print(client.timemachine_checkpoint_file(args.checkpoint_file, agent_id="cli"))
        return _print(client.timemachine_undo(args.id))

    if args.cmd == "replay":
        data = client.list_replays()
        if args.open:
            import subprocess as _sp
            _sp.run(["open", data.get("player_url", "http://127.0.0.1:17880/replay")], capture_output=True)
        return _print(data)

    if args.cmd == "memory":
        if args.action == "list":
            return _print(client.memory_op(action="recall"))
        if args.action == "remember":
            return _print(client.memory_op(action="remember", category=args.cat, key=args.query_or_key, value=args.value, app_scope=args.app))
        if args.action == "preflight":
            return _print(client.memory_op(action="preflight", goal=args.query_or_key, app_scope=args.app))
        if args.action == "habits":
            return _print(client.memory_op(action="habits"))
        return _print(client.memory_op(action="recall", query=args.query_or_key, app_scope=args.app))

    if args.cmd == "job":
        if args.action == "list":
            return _print(client.jobs_list())
        if args.action == "cancel":
            return _print(client.jobs_op(action="cancel", job_id=args.id))
        return _print(client.jobs_op(action="create", title=args.title, watcher_kind=args.kind, watcher_config=json.loads(args.config), playbook_name=args.playbook))

    if args.cmd == "shadow":
        return _print(client.shadow_web(args.urls))

    if args.cmd == "mobile":
        act_map = {"status": "status", "iphone-open": "iphone_open", "iphone-snapshot": "iphone_snapshot", "iphone-key": "iphone_key"}
        return _print(client.mobile_op(action=act_map[args.action], key=args.key))

    if args.cmd == "menu":
        return _print(
            client.act(
                kind="select_menu",
                app_name=args.app_name,
                menu_path=args.items,
                dry_run=args.dry_run,
                approval_token=args.approval_token,
                agent_id="cli",
            )
        )

    if args.cmd == "key":
        return _print(
            client.act(
                kind="press_key",
                app_name=args.app_name,
                key=args.key,
                dry_run=args.dry_run,
                agent_id="cli",
            )
        )

    if args.cmd == "approvals":
        if args.approve:
            return _print(client.decide_approval(args.approve, approve=True))
        if args.reject:
            return _print(client.decide_approval(args.reject, approve=False))
        return _print(client.list_approvals(pending_only=args.pending))

    if args.cmd == "panic":
        return _print(client.set_panic(locked=not args.unlock))

    return 1


if __name__ == "__main__":
    sys.exit(main())
