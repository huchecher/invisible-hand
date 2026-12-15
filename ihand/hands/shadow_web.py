"""Shadow Headless Browser Pool (`ShadowWebPool`) — v5.3 Hardened (#2, #6).

Spawns an invisible background `--headless=new` Chromium engine (Google Chrome / Brave / Edge)
with zero Dock icon, zero desktop window, and zero cursor/focus interference, then fans out
10–25 isolated CDP tab contexts concurrently (`Target.createTarget`) with strict HTTP status,
navigation error (`ECONNREFUSED` / `chrome-error://`), and `document.readyState` verification!
"""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from ..immunity import neutralize_injected_line
from .cdp import CdpSession, _LOOPBACK_OPENER, list_cdp_targets

CHROMIUM_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)


def find_chromium_binary() -> str:
    for p in CHROMIUM_CANDIDATES:
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return ""


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class ShadowWebPool:
    """Manages an on-demand invisible `--headless=new` browser daemon for multi-tab parallel execution."""

    name = "shadow_web"

    def __init__(self, state_dir: Path | None = None):
        base = state_dir or Path(tempfile.gettempdir()) / "invisible-hand-shadow"
        self.profile_dir = base / "shadow-chromium-profile"
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._port: int = 0

    def available(self) -> tuple[bool, str]:
        exe = find_chromium_binary()
        if exe:
            return True, f"无头影子浏览器并发池就绪（内核：{Path(exe).parents[2].name}，支持 20+ 路后台零窗口并行）"
        return True, "无头影子网页池就绪（标准轻量并行模式；安装 Chrome/Brave 可自动升级为完整 JS 渲染内核）"

    def _ensure_headless_browser(self) -> int:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None and self._port > 0:
                return self._port

            exe = find_chromium_binary()
            if not exe:
                return 0

            port = _pick_free_port()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            cmd = [
                exe,
                "--headless=new",
                f"--remote-debugging-port={port}",
                "--remote-allow-origins=http://127.0.0.1",
                f"--user-data-dir={self.profile_dir}",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-gpu",
                "--disable-popup-blocking",
                "--window-size=1440,900",
                "about:blank",
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + 6.0
            while time.monotonic() < deadline:
                if list_cdp_targets(port=port, timeout=0.15):
                    self._proc = proc
                    self._port = port
                    return port
                time.sleep(0.10)

            proc.terminate()
            return 0

    def shutdown(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2.0)
                except Exception:
                    self._proc.kill()
            self._proc = None
            self._port = 0

    def _fetch_one_cdp(self, port: int, url: str, js_expr: str = "", wait_ms: int = 650) -> dict[str, Any]:
        t0 = time.monotonic()
        new_url = f"http://127.0.0.1:{port}/json/new?about:blank"
        target_id = ""
        try:
            req = urllib.request.Request(new_url, method="PUT")
            with _LOOPBACK_OPENER.open(req, timeout=8.0) as resp:
                tab_info = json.loads(resp.read().decode("utf-8"))
            target_id = tab_info.get("id", "")
            ws_url = tab_info.get("webSocketDebuggerUrl", "")
            if not ws_url:
                return {"ok": False, "code": "NO_WS_TARGET", "url": url, "error": "无法获取影子标签页 WebSocket"}

            with CdpSession(ws_url, timeout=10.0) as cdp:
                cdp.call("Network.enable")
                cdp.call("Page.enable")
                nav = cdp.call("Page.navigate", {"url": url})
                nav_err = str(nav.get("errorText") or "").strip()
                main_frame_id = str(nav.get("frameId") or "").strip()
                if not main_frame_id:
                    ft = cdp.call("Page.getFrameTree")
                    main_frame_id = str(((ft.get("frameTree") or {}).get("frame") or {}).get("id") or "").strip()

                # Note: HTTP 204 No Content causes Chromium `Page.navigate` to report `net::ERR_ABORTED` while leaving tab at `about:blank`!
                doc_status: int | None = None
                net_fail_err = ""
                load_fired = False
                subframe_errors: list[dict[str, Any]] = []

                max_wait_s = max(0.08, min(12.0, wait_ms / 1000.0))
                # Allow extra readiness grace for default external HTTPS calls (`wait_ms >= 500`) so slow public sites don't return empty
                ready_budget_s = max(max_wait_s, 2.6 if (url.startswith("https://") and wait_ms >= 500) else max_wait_s)
                deadline = time.monotonic() + ready_budget_s

                while time.monotonic() < deadline:
                    cdp.drain_events(wait_s=min(0.06, max(0.015, deadline - time.monotonic())))
                    for ev in cdp.events:
                        m = ev.get("method")
                        pr = ev.get("params") or {}
                        ev_frame = str(pr.get("frameId") or "").strip()
                        is_main_frame = (not main_frame_id) or (not ev_frame) or (ev_frame == main_frame_id)
                        if m == "Network.responseReceived" and pr.get("type") == "Document":
                            resp_obj = pr.get("response") or {}
                            if "status" in resp_obj:
                                st_code = int(resp_obj["status"])
                                if is_main_frame:
                                    doc_status = st_code
                                elif st_code >= 400:
                                    subframe_errors.append({"frameId": ev_frame, "status": st_code, "url": resp_obj.get("url", "")})
                        elif m == "Network.loadingFailed" and pr.get("type") == "Document":
                            err_t = str(pr.get("errorText") or "")
                            if err_t and err_t != "net::ERR_ABORTED":
                                if is_main_frame:
                                    net_fail_err = err_t
                                else:
                                    subframe_errors.append({"frameId": ev_frame, "error": err_t})
                        elif m == "Page.loadEventFired":
                            load_fired = True

                    if net_fail_err or (nav_err and nav_err != "net::ERR_ABORTED"):
                        break
                    if doc_status == 204:
                        break
                    if load_fired:
                        rem = min(0.16, max(0.0, (t0 + max_wait_s) - time.monotonic()))
                        if rem > 0:
                            time.sleep(rem)
                        break

                if nav_err and nav_err != "net::ERR_ABORTED":
                    return {
                        "ok": False,
                        "code": "NAVIGATION_FAILED",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": nav_err,
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                    }
                if net_fail_err:
                    return {
                        "ok": False,
                        "code": "NAVIGATION_FAILED",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": net_fail_err,
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                    }

                meta_ev = cdp.call(
                    "Runtime.evaluate",
                    {
                        "expression": "(() => ({title: document.title || '', url: location.href, readyState: document.readyState || ''}))()",
                        "returnByValue": True,
                    },
                )
                page_meta = (meta_ev.get("result") or {}).get("value") or {}
                if not isinstance(page_meta, dict):
                    page_meta = {}

                default_extract_js = """
                (() => ({
                    title: document.title || '',
                    url: location.href,
                    readyState: document.readyState || '',
                    text: (document.body ? (document.body.innerText || '') : '').slice(0, 3500),
                    links: Array.from(document.querySelectorAll('a[href]')).slice(0, 20).map(a => ({
                        text: (a.innerText || '').trim().slice(0, 60),
                        href: a.href
                    })).filter(x => x.text)
                }))()
                """
                extract_js = js_expr or default_extract_js
                ev = cdp.call("Runtime.evaluate", {"expression": extract_js, "returnByValue": True, "awaitPromise": True})
                exc_details = ev.get("exceptionDetails")
                res_obj_raw = ev.get("result") or {}
                if exc_details or res_obj_raw.get("subtype") == "error":
                    exc_desc = (
                        ((exc_details or {}).get("exception") or {}).get("description")
                        or (exc_details or {}).get("text")
                        or res_obj_raw.get("description")
                        or "自定义提取表达式执行异常"
                    )
                    return {
                        "ok": False,
                        "code": "EXTRACT_ERROR",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": str(exc_desc),
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                        "data": {**page_meta, "http_status": doc_status},
                    }

                if js_expr and (res_obj_raw.get("type") == "undefined" or res_obj_raw.get("subtype") == "null"):
                    return {
                        "ok": False,
                        "code": "EXTRACT_EMPTY",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": "自定义提取表达式未命中任何节点 (返回 null/undefined)",
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                        "data": {**page_meta, "http_status": doc_status},
                    }

                raw_val = res_obj_raw.get("value")
                if isinstance(raw_val, dict):
                    val: dict[str, Any] = {**page_meta, **raw_val}
                elif raw_val is not None:
                    val = {**page_meta, "value": raw_val, "text": str(raw_val)}
                else:
                    val = dict(page_meta)

                final_loc = str(val.get("url") or page_meta.get("url") or "")

                # If default external HTTPS page had 0 chars while readyState wasn't complete, poll briefly once more
                if (
                    not js_expr
                    and url.startswith("https://")
                    and wait_ms >= 500
                    and doc_status == 200
                    and not str(val.get("text") or "").strip()
                    and str(val.get("readyState") or "") != "complete"
                ):
                    time.sleep(0.45)
                    ev2 = cdp.call("Runtime.evaluate", {"expression": default_extract_js, "returnByValue": True, "awaitPromise": True})
                    v2 = (ev2.get("result") or {}).get("value")
                    if isinstance(v2, dict):
                        val = {**page_meta, **v2}
                        final_loc = str(val.get("url") or final_loc)

                if isinstance(val.get("text"), str):
                    clean_txt, alerts = neutralize_injected_line(val["text"])
                    val["text"] = clean_txt
                    val["empty_body"] = len(clean_txt.strip()) == 0
                    if alerts:
                        val["injection_alerts"] = alerts
                if doc_status is not None:
                    val["http_status"] = doc_status
                if subframe_errors:
                    val["subframe_errors"] = subframe_errors

                if final_loc.startswith("chrome-error://"):
                    return {
                        "ok": False,
                        "code": "BROWSER_ERROR_PAGE",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": f"页面导航落入浏览器错误页 ({final_loc})",
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                        "data": val,
                    }

                if doc_status is not None and doc_status >= 400:
                    return {
                        "ok": False,
                        "code": f"HTTP_{doc_status}",
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status,
                        "error": f"目标页面返回 HTTP 错误状态码 {doc_status}",
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                        "data": val,
                    }

                ready_state = str(val.get("readyState") or "")
                if ready_state == "loading" and doc_status != 204:
                    val["incomplete"] = True
                    return {
                        "ok": False,
                        "code": "INCOMPLETE_DOCUMENT",
                        "incomplete": True,
                        "engine": "headless-cdp",
                        "url": url,
                        "http_status": doc_status or (200 if url.startswith("file://") else None),
                        "error": f"页面在等待预算 ({wait_ms}ms) 内尚未完成主文档流加载 (readyState=loading)",
                        "timing_ms": int((time.monotonic() - t0) * 1000),
                        "data": val,
                    }

                return {
                    "ok": True,
                    "code": "OK_EMPTY" if val.get("empty_body") else "OK",
                    "engine": "headless-cdp",
                    "url": url,
                    "http_status": doc_status or (200 if url.startswith("file://") else None),
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                    "data": val,
                }
        except Exception as exc:
            return {
                "ok": False,
                "code": "SHADOW_FETCH_ERROR",
                "engine": "headless-cdp",
                "url": url,
                "error": str(exc),
                "timing_ms": int((time.monotonic() - t0) * 1000),
            }
        finally:
            if target_id:
                try:
                    with _LOOPBACK_OPENER.open(f"http://127.0.0.1:{port}/json/close/{target_id}", timeout=2.0) as close_resp:
                        close_resp.read()
                except Exception:
                    pass

    def _fetch_one_urllib(self, url: str) -> dict[str, Any]:
        t0 = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36"})
            opener = _LOOPBACK_OPENER if ("127.0.0.1" in url or "localhost" in url or url.startswith("file://")) else urllib.request.build_opener()
            with opener.open(req, timeout=8.0) as resp:
                status = getattr(resp, "status", 200) or 200
                raw = resp.read(250_000).decode("utf-8", errors="replace")
            title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.IGNORECASE | re.DOTALL)
            title = title_m.group(1).strip() if title_m else ""
            stripped = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", raw, flags=re.IGNORECASE)
            stripped = re.sub(r"<[^>]+>", " ", stripped)
            stripped = re.sub(r"\s+", " ", stripped).strip()[:3500]
            clean_txt, alerts = neutralize_injected_line(stripped)
            data: dict[str, Any] = {
                "title": title,
                "url": url,
                "text": clean_txt,
                "http_status": status,
                "empty_body": len(clean_txt.strip()) == 0,
            }
            if alerts:
                data["injection_alerts"] = alerts
            if status >= 400:
                return {
                    "ok": False,
                    "code": f"HTTP_{status}",
                    "engine": "shadow-http",
                    "url": url,
                    "http_status": status,
                    "error": f"HTTP {status}",
                    "timing_ms": int((time.monotonic() - t0) * 1000),
                    "data": data,
                }
            return {
                "ok": True,
                "code": "OK_EMPTY" if data["empty_body"] else "OK",
                "engine": "shadow-http",
                "url": url,
                "http_status": status,
                "timing_ms": int((time.monotonic() - t0) * 1000),
                "data": data,
            }
        except urllib.error.HTTPError as exc:
            return {
                "ok": False,
                "code": f"HTTP_{exc.code}",
                "engine": "shadow-http",
                "url": url,
                "http_status": exc.code,
                "error": f"HTTP {exc.code}: {exc.reason}",
                "timing_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            return {
                "ok": False,
                "code": "NAVIGATION_FAILED",
                "engine": "shadow-http",
                "url": url,
                "error": str(exc),
                "timing_ms": int((time.monotonic() - t0) * 1000),
            }

    def run_parallel(
        self,
        urls: list[str],
        *,
        js_expr: str = "",
        wait_ms: int = 650,
        max_workers: int = 12,
    ) -> dict[str, Any]:
        """Concurrently open & inspect up to `max_workers` invisible shadow tabs without touching user's screen!"""
        if not urls:
            return {"ok": False, "code": "EMPTY_URLS", "message": "urls 列表不能为空"}
        t0 = time.monotonic()
        capped_urls = [u.strip() for u in urls[:25] if u.strip()]
        if not capped_urls:
            return {"ok": False, "code": "EMPTY_URLS", "message": "urls 列表不能为空"}
        port = self._ensure_headless_browser()
        workers = max(1, min(max_workers, len(capped_urls), 16))

        results: list[dict[str, Any]] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            if port > 0:
                futs = [pool.submit(self._fetch_one_cdp, port, u, js_expr, wait_ms) for u in capped_urls]
            else:
                futs = [pool.submit(self._fetch_one_urllib, u) for u in capped_urls]
            for f in futs:
                results.append(f.result())

        succeeded = sum(1 for r in results if r.get("ok"))
        failed = len(results) - succeeded
        empty_count = sum(1 for r in results if r.get("ok") and (r.get("data") or {}).get("empty_body"))
        return {
            "ok": succeeded > 0 and failed == 0,
            "partial_ok": succeeded > 0 and failed > 0,
            "hand": self.name,
            "parallel_tabs": len(capped_urls),
            "succeeded": succeeded,
            "failed": failed,
            "empty_ok_count": empty_count,
            "shadow_headless": True,
            "total_timing_ms": int((time.monotonic() - t0) * 1000),
            "results": results,
        }
