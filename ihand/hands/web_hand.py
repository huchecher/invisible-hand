"""Pure Self-Owned Browser Hand: Native CDP (127.0.0.1:9222) + Live macOS Browser JXA Bridge.

Works with your REAL browser without installing Playwright or agent-browser:
- Mode 1 (CDP): If Chrome / Brave / Edge / Arc is running with `--remote-debugging-port=9222`,
  attaches directly over stdlib WebSocket, tags interactive DOM nodes, and clicks/fills/scrolls headlessly.
- Mode 2 (JXA Bridge): Drives Safari or Google Chrome / Arc / Brave active tab via macOS JavaScript for Automation
  (`osascript -l JavaScript`) when "允许 Apple 事件中的 JavaScript" is enabled; otherwise reports clear hint
  so Router can seamlessly read browser `AXWebArea` via `AxHand`!
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from typing import Any

from ..protocol import (
    ActionKind,
    ActionRequest,
    Bounds,
    DeliveryState,
    Disposition,
    ElementNode,
    HandResult,
    RetryPolicy,
    SnapshotRecord,
    SnapshotStore,
)
from .cdp import CdpSession, list_cdp_targets

# Injected DOM inspector: stamps `data-ihand-idx` on visible interactive elements and returns compact metadata.
DOM_SNAPSHOT_JS = r"""
(() => {
  const sels = 'a[href], button, input, textarea, select, summary, [role="button"], [role="link"], [role="textbox"], [role="checkbox"], [role="switch"], [role="menuitemcheckbox"], [role="tab"], [role="menuitem"], [contenteditable="true"]';
  const isElemDisabled = (el) => (
    Boolean(el.disabled) ||
    (typeof el.matches === 'function' && el.matches(':disabled')) ||
    el.getAttribute('aria-disabled') === 'true' ||
    Boolean(el.closest && el.closest('[aria-disabled="true"], [inert]'))
  );
  const readCheckState = (el) => {
    const tag = el.tagName.toLowerCase();
    const type = String(el.type || '').toLowerCase();
    if (tag === 'input' && (type === 'checkbox' || type === 'radio')) {
      return Boolean(el.checked);
    }
    const role = String(el.getAttribute('role') || '').toLowerCase();
    if (el.hasAttribute('aria-checked') || ['checkbox', 'switch', 'menuitemcheckbox', 'menuitemradio'].includes(role)) {
      const ac = String(el.getAttribute('aria-checked') || '').trim().toLowerCase();
      if (ac === 'true') return true;
      if (ac === 'false') return false;
      return null;
    }
    return null;
  };
  const nodes = Array.from(document.querySelectorAll(sels));
  const out = [];
  let idx = 0;
  for (const el of nodes) {
    if (out.length >= MAX_N) break;
    const rect = el.getBoundingClientRect();
    if (rect.width < 2 || rect.height < 2) continue;
    const style = window.getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') continue;
    el.setAttribute('data-ihand-idx', String(idx));
    const tag = el.tagName.toLowerCase();
    const role = el.getAttribute('role') || (tag === 'a' ? 'link' : tag === 'input' ? ('input:' + (el.type || 'text')) : tag);
    const label = (
      el.getAttribute('aria-label') ||
      el.innerText ||
      el.placeholder ||
      el.name ||
      el.title ||
      el.value ||
      ''
    ).replace(/\s+/g, ' ').trim().slice(0, 100);
    const val = (tag === 'input' && el.type === 'password') ? '' : String(el.value || '').slice(0, 100);
    const checked = readCheckState(el);
    out.push({
      idx,
      role,
      name: label,
      value: val,
      checked,
      disabled: isElemDisabled(el),
      bounds: { x: rect.left, y: rect.top, width: rect.width, height: rect.height }
    });
    idx++;
  }
  return JSON.stringify({
    url: location.href,
    title: document.title,
    elements: out
  });
})()
"""

CHROMIUM_APPS = ("Google Chrome", "Arc", "Brave Browser", "Microsoft Edge")
SAFARI_APPS = ("Safari",)


class WebHand:
    name = "web"

    def __init__(self, store: SnapshotStore, cdp_port: int | None = None):
        self.store = store
        self.cdp_port = cdp_port or int(os.environ.get("IHAND_CDP_PORT", "9222"))
        self._jxa_blocked_until: dict[str, float] = {}

    def available(self) -> tuple[bool, str]:
        targets = list_cdp_targets(self.cdp_port)
        if targets:
            return True, f"CDP 已连接 (127.0.0.1:{self.cdp_port}, {len(targets)} 个标签页)"
        if os.uname().sysname == "Darwin":
            return True, "macOS 浏览器桥接就绪（Safari / Chrome JXA + AXWebArea 双通道）"
        return False, "无可用浏览器通道"

    def _run_jxa_js_in_tab(self, browser_app: str, js_code: str, navigate_url: str = "") -> tuple[bool, str]:
        target_browser = browser_app or "Safari"
        payload = json.dumps({"browser": target_browser, "js": js_code, "url": navigate_url})
        jxa = f"""
        const cfg = {payload};
        const app = Application(cfg.browser);
        if (!app.running()) {{
          if (cfg.url) {{ app.activate(); }}
          else {{ throw new Error("浏览器未运行: " + cfg.browser); }}
        }}
        if (cfg.browser === "Safari") {{
          if (app.documents.length === 0) {{ app.Document().make(); }}
          if (cfg.url) {{ app.documents[0].url = cfg.url; delay(1.0); }}
          return app.doJavaScript(cfg.js, {{ in: app.windows[0].currentTab }});
        }} else {{
          if (app.windows.length === 0) {{ app.Window().make(); }}
          const tab = app.windows[0].activeTab;
          if (cfg.url) {{ tab.url = cfg.url; delay(1.0); }}
          return tab.execute({{ javascript: cfg.js }});
        }}
        """
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", jxa],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            return False, (proc.stderr or proc.stdout).strip()
        return True, proc.stdout.strip()

    def _eval_js(self, browser_app: str, js_code: str, url: str = "") -> tuple[bool, str, str]:
        """Returns (ok, output_or_err, backend_used)."""
        targets = list_cdp_targets(self.cdp_port)
        if targets:
            ws_url = targets[0]["webSocketDebuggerUrl"]
            try:
                with CdpSession(ws_url) as cdp:
                    if url:
                        cdp.call("Page.navigate", {"url": url})
                        time.sleep(0.8)
                    res = cdp.call("Runtime.evaluate", {"expression": js_code, "returnByValue": True})
                    val = res.get("result", {}).get("value")
                    if val is None:
                        exc = res.get("exceptionDetails", {})
                        return False, str(exc or res), "cdp"
                    return True, str(val), "cdp"
            except Exception as exc:
                return False, str(exc), "cdp"

        chosen_browser = browser_app if browser_app in (*SAFARI_APPS, *CHROMIUM_APPS) else "Safari"
        now = time.monotonic()
        if not url and self._jxa_blocked_until.get(chosen_browser, 0.0) > now:
            return False, "JXA JavaScript 未开启（已记忆缓存，秒切 AXWebArea）", f"jxa:{chosen_browser}"
        ok, out = self._run_jxa_js_in_tab(chosen_browser, js_code, navigate_url=url)
        if not ok and any(k in out for k in ("JavaScript", "Apple", "1743", "not turned on")):
            self._jxa_blocked_until[chosen_browser] = now + 300.0
        return ok, out, f"jxa:{chosen_browser}"

    def snapshot(self, app_name: str = "", url: str = "", max_elements: int = 200) -> HandResult:
        t0 = time.monotonic()
        js = DOM_SNAPSHOT_JS.replace("MAX_N", str(max_elements))
        ok, raw, backend = self._eval_js(app_name, js, url=url)
        if not ok:
            hint = ""
            if "JavaScript" in raw or "Apple" in raw or "1743" in raw or "not turned on" in raw:
                hint = (
                    "（提示：若想直接读写真实浏览器 DOM，可在 Safari「开发 -> 允许来自 Apple 事件的 JavaScript」"
                    "或 Chrome「视图 -> 开发者 -> 允许来自 Apple 事件的 JavaScript」开启；"
                    "未开启时路由器会自动改走 AX 树读取网页！）"
                )
            return HandResult(
                ok=False,
                hand=self.name,
                code="WEB_BRIDGE_UNAVAILABLE",
                message=f"网页通道 ({backend}) 读取失败：{raw[:240]} {hint}".strip(),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        try:
            parsed = json.loads(raw)
        except Exception as exc:
            return HandResult(ok=False, hand=self.name, code="PARSE_ERROR", message=f"解析 DOM 快照失败: {exc}")

        snap_id = self.store.new_id()
        elements: list[ElementNode] = []
        for item in parsed.get("elements", []):
            i = int(item["idx"])
            b = item.get("bounds")
            bounds = Bounds(b["x"], b["y"], b["width"], b["height"]) if b else None
            elements.append(
                ElementNode(
                    ref=f"@{snap_id}:e{i}",
                    index=i,
                    hand=self.name,
                    role=str(item.get("role", "element")),
                    name=str(item.get("name", "")),
                    value=str(item.get("value", "")),
                    enabled=not bool(item.get("disabled", False)),
                    checked=item.get("checked"),
                    surface="web",
                    bounds=bounds,
                    live_handle={"backend": backend, "browser": app_name or "Safari", "dom_idx": i},
                )
            )

        rec = SnapshotRecord(
            snapshot_id=snap_id,
            created_at=time.monotonic(),
            hand=self.name,
            app_name=app_name or backend,
            url=str(parsed.get("url", "")),
            title=str(parsed.get("title", "")),
            surface="web",
            elements=elements,
            notes=[f"通过 {backend} 读取真实浏览器页面"],
        )
        self.store.put(rec)
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"网页快照成功：{rec.title or rec.url} ({len(elements)} 个可交互元素, {backend})",
            snapshot=rec.to_public_dict(compact=True),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def act(self, req: ActionRequest) -> HandResult:
        t0 = time.monotonic()
        if req.kind == ActionKind.OPEN_APP and req.url:
            if req.dry_run:
                return HandResult(ok=True, hand=self.name, code="DRY_RUN", message=f"[干跑] 打开网页 {req.url}")
            cmd = ["open", "-a", req.app_name, req.url] if req.app_name else ["open", req.url]
            subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            return HandResult(
                ok=True,
                hand=self.name,
                code="OK",
                message=f"已在浏览器打开 {req.url}",
                disposition=Disposition(DeliveryState.DELIVERED_VERIFIED, RetryPolicy.SAFE),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        if req.kind == ActionKind.SCROLL and not req.ref:
            dy = 500 if req.direction == "down" else -500
            if req.dry_run:
                return HandResult(ok=True, hand=self.name, code="DRY_RUN", message=f"[干跑] 网页滚动 {req.direction}")
            ok, out, _ = self._eval_js(req.app_name, f"window.scrollBy({{top: {dy}, behavior: 'smooth'}}); 'ok'")
            return HandResult(
                ok=ok,
                hand=self.name,
                code="OK" if ok else "WEB_ACT_FAILED",
                message="网页已滚动" if ok else out,
                disposition=Disposition(
                    DeliveryState.DELIVERED_UNVERIFIED if ok else DeliveryState.NOT_DELIVERED,
                    RetryPolicy.INSPECT_FIRST if ok else RetryPolicy.SAFE,
                ),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        rec, node, err_code = self.store.resolve_ref(req.ref)
        if err_code or node is None or rec is None or node.hand != self.name:
            return HandResult(
                ok=False,
                hand=self.name,
                code=err_code or "STALE_REF",
                message=f"网页引用 {req.ref} 无效或已过期，请重新 snapshot",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )

        handle: dict[str, Any] = node.live_handle or {}
        dom_idx = int(handle.get("dom_idx", node.index))
        browser = str(handle.get("browser") or req.app_name or "Safari")

        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] Web {req.kind.value} -> {node.format_compact_line()}",
            )

        if req.kind in (ActionKind.PRESS, ActionKind.CHECK, ActionKind.UNCHECK, ActionKind.FOCUS):
            kind_str = req.kind.value
            js = f"""
            (() => {{
              const el = document.querySelector('[data-ihand-idx="{dom_idx}"]');
              if (!el) return JSON.stringify({{ok: false, code: 'STALE_REF', message: 'DOM 元素已不在页面中'}});
              const isDisabled = (
                Boolean(el.disabled) ||
                (typeof el.matches === 'function' && el.matches(':disabled')) ||
                el.getAttribute('aria-disabled') === 'true' ||
                Boolean(el.closest && el.closest('[aria-disabled="true"], [inert]'))
              );
              if (isDisabled) {{
                return JSON.stringify({{ok: false, code: 'ELEMENT_DISABLED', message: '目标网页控件处于禁用 (disabled) 状态，无法执行操作'}});
              }}
              const readCheckState = (node) => {{
                const tag = node.tagName.toLowerCase();
                const type = String(node.type || '').toLowerCase();
                if (tag === 'input' && (type === 'checkbox' || type === 'radio')) {{
                  if (node.indeterminate) return 'mixed';
                  return Boolean(node.checked);
                }}
                const role = String(node.getAttribute('role') || '').toLowerCase();
                if (node.hasAttribute('aria-checked') || ['checkbox', 'switch', 'menuitemcheckbox', 'menuitemradio'].includes(role)) {{
                  const ac = String(node.getAttribute('aria-checked') || '').trim().toLowerCase();
                  if (ac === 'true') return true;
                  if (ac === 'false') return false;
                  if (ac === 'mixed') return 'mixed';
                  return false;
                }}
                return Boolean(node.checked);
              }};
              el.scrollIntoView({{block: 'center', inline: 'center'}});
              const kind = {json.dumps(kind_str)};
              if (kind === 'focus') {{
                el.focus();
                return JSON.stringify({{ok: true, delivery: 'delivered_unverified'}});
              }}
              if (kind === 'check' || kind === 'uncheck') {{
                const want = (kind === 'check');
                const before = readCheckState(el);
                if (before === want) {{
                  return JSON.stringify({{ok: true, already_in_state: true, checked: before, delivery: 'already_in_state'}});
                }}
                el.click();
                const after = readCheckState(el);
                if (after === want) {{
                  return JSON.stringify({{ok: true, checked: after, delivery: 'delivered_verified'}});
                }}
                if (after !== before) {{
                  return JSON.stringify({{
                    ok: false,
                    code: 'CHECK_STATE_MISMATCH',
                    checked: after,
                    previous_checked: before,
                    delivery: 'uncertain',
                    message: '点击后复选框状态已变更 (' + String(before) + ' -> ' + String(after) + ')，但未达预期状态 ' + String(want)
                  }});
                }}
                return JSON.stringify({{ok: false, code: 'CHECK_STATE_UNCHANGED', checked: after, delivery: 'not_delivered', message: '点击后复选框状态未变为预期状态'}});
              }}
              el.click();
              return JSON.stringify({{ok: true, delivery: 'delivered_verified'}});
            }})()
            """
        elif req.kind in (ActionKind.SET_VALUE, ActionKind.TYPE_TEXT):
            js = f"""
            (() => {{
              const el = document.querySelector('[data-ihand-idx="{dom_idx}"]');
              if (!el) return JSON.stringify({{ok: false, code: 'STALE_REF', message: 'DOM 元素已不在页面中'}});
              const isDisabled = (
                Boolean(el.disabled) ||
                Boolean(el.readOnly) ||
                (typeof el.matches === 'function' && el.matches(':disabled')) ||
                el.getAttribute('aria-disabled') === 'true' ||
                el.getAttribute('aria-readonly') === 'true' ||
                Boolean(el.closest && el.closest('[aria-disabled="true"], [inert]'))
              );
              if (isDisabled) {{
                return JSON.stringify({{ok: false, code: 'ELEMENT_DISABLED', message: '目标网页输入框处于禁用或只读状态'}});
              }}
              const val = {json.dumps(req.text)};
              const prevVal = String(el.value ?? '');
              if (el.tagName === 'SELECT') {{
                const opts = Array.from(el.options || []).filter(o => !o.disabled && !(o.parentElement && o.parentElement.tagName === 'OPTGROUP' && o.parentElement.disabled));
                let matched = opts.find(o => o.value === String(val));
                if (!matched) {{
                  matched = opts.find(o => String(o.textContent || '').trim() === String(val));
                }}
                if (!matched) {{
                  return JSON.stringify({{
                    ok: false,
                    code: 'OPTION_NOT_FOUND',
                    readback: prevVal,
                    delivery: 'not_delivered',
                    message: '下拉框中不存在可用选项 ' + JSON.stringify(val) + '，已保持原选择 ' + JSON.stringify(prevVal) + ' 不变'
                  }});
                }}
                if (prevVal === matched.value) {{
                  return JSON.stringify({{ok: true, already_in_state: true, readback: prevVal, delivery: 'already_in_state'}});
                }}
                el.focus();
                const selDesc = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value');
                if (selDesc && selDesc.set) {{ selDesc.set.call(el, matched.value); }} else {{ el.value = matched.value; }}
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                const selRead = String(el.value ?? '');
                const selOk = (selRead === matched.value);
                return JSON.stringify({{
                  ok: selOk,
                  code: selOk ? 'OK' : 'READBACK_MISMATCH',
                  readback: selRead,
                  delivery: selOk ? 'delivered_verified' : 'uncertain',
                  message: selOk ? '' : ('下拉框读回值异常：期望 ' + JSON.stringify(matched.value) + '，实际 ' + JSON.stringify(selRead))
                }});
              }}
              el.focus();
              const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype
                          : el.tagName === 'SELECT' ? HTMLSelectElement.prototype
                          : HTMLInputElement.prototype;
              const desc = Object.getOwnPropertyDescriptor(proto, 'value');
              const setVal = (v) => {{
                if (desc && desc.set) {{ desc.set.call(el, v); }} else {{ el.value = v; }}
              }};
              setVal(val);
              el.dispatchEvent(new Event('input', {{bubbles: true}}));
              el.dispatchEvent(new Event('change', {{bubbles: true}}));
              const readback = String(el.value ?? '');
              const badInput = Boolean(el.validity && el.validity.badInput);
              const isNum = String(el.type || '').toLowerCase() === 'number';
              if (badInput || (isNum && val !== '' && (readback === '' || Number.isNaN(Number(val)) || Number(readback) !== Number(val)))) {{
                setVal(prevVal);
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                return JSON.stringify({{
                  ok: false,
                  code: 'INVALID_INPUT_VALUE',
                  readback: readback,
                  restored: prevVal,
                  message: '网页数字/格式校验拒绝了非法输入值，已保持原值不变'
                }});
              }}
              const exact = (readback === String(val));
              return JSON.stringify({{
                ok: exact,
                code: exact ? 'OK' : 'READBACK_MISMATCH',
                readback: readback,
                delivery: exact ? 'delivered_verified' : 'uncertain',
                message: exact ? '' : ('网页控件读回值与写入值不一致：期望 ' + JSON.stringify(val) + '，实际 ' + JSON.stringify(readback))
              }});
            }})()
            """
        else:
            return HandResult(ok=False, hand=self.name, code="UNSUPPORTED_ACTION", message=f"Web 手不支持 {req.kind.value}")

        ok, raw, _ = self._eval_js(browser, js)
        if not ok:
            return HandResult(
                ok=False,
                hand=self.name,
                code="WEB_ACT_FAILED",
                message=raw[:300],
                disposition=Disposition(DeliveryState.UNCERTAIN, RetryPolicy.INSPECT_FIRST),
            )
        res_obj = json.loads(raw)
        if not res_obj.get("ok"):
            err_code = str(res_obj.get("code", "STALE_REF"))
            err_msg = str(res_obj.get("message") or f"DOM 元素 {req.ref} 操作未生效 ({err_code})")
            if err_code == "STALE_REF":
                err_msg = f"DOM 元素 {req.ref} 已不在页面中，请重拍快照"
            delivery_map = {
                "READBACK_MISMATCH": DeliveryState.UNCERTAIN,
                "CHECK_STATE_MISMATCH": DeliveryState.UNCERTAIN,
                "CHECK_STATE_UNCHANGED": DeliveryState.NOT_DELIVERED,
                "ELEMENT_DISABLED": DeliveryState.NOT_DELIVERED,
                "INVALID_INPUT_VALUE": DeliveryState.NOT_DELIVERED,
                "OPTION_NOT_FOUND": DeliveryState.NOT_DELIVERED,
                "STALE_REF": DeliveryState.NOT_DELIVERED,
            }
            retry_map = {
                "ELEMENT_DISABLED": RetryPolicy.NEVER,
                "INVALID_INPUT_VALUE": RetryPolicy.NEVER,
                "OPTION_NOT_FOUND": RetryPolicy.NEVER,
                "READBACK_MISMATCH": RetryPolicy.INSPECT_FIRST,
                "CHECK_STATE_MISMATCH": RetryPolicy.INSPECT_FIRST,
                "CHECK_STATE_UNCHANGED": RetryPolicy.INSPECT_FIRST,
            }
            return HandResult(
                ok=False,
                hand=self.name,
                code=err_code,
                message=err_msg,
                data={k: v for k, v in res_obj.items() if k not in ("ok", "code", "message")},
                disposition=Disposition(
                    delivery_map.get(err_code, DeliveryState.NOT_DELIVERED),
                    retry_map.get(err_code, RetryPolicy.SAFE),
                    err_code.lower(),
                ),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        already = bool(res_obj.get("already_in_state"))
        deliv_str = str(res_obj.get("delivery") or "delivered_verified")
        deliv = (
            DeliveryState.ALREADY_IN_STATE if already or deliv_str == "already_in_state"
            else DeliveryState.DELIVERED_UNVERIFIED if deliv_str == "delivered_unverified"
            else DeliveryState.DELIVERED_VERIFIED
        )
        retry_pol = RetryPolicy.SAFE if deliv == DeliveryState.ALREADY_IN_STATE else RetryPolicy.INSPECT_FIRST
        msg_prefix = "幂等跳过（已处于目标状态）" if already else f"Web {req.kind.value} 成功"
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"{msg_prefix}：{node.role} {node.name!r}",
            data={k: v for k, v in res_obj.items() if k not in ("ok", "code", "message")},
            disposition=Disposition(deliv, retry_pol),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )
