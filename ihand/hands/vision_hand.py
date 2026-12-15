"""Pure Self-Owned Vision 2.1: Occluded Window X-Ray Capture (`CGWindowID`) + Set-of-Mark (SoM) + OCR.

Upgrades in v4.1:
1. **Occluded Background Window X-Ray Capture (`screencapture -x -o -l <CGWindowID>`)**:
   - Even when a target window is 100% covered behind 10 other windows, `VisionHand` queries macOS WindowServer
     for its `CGWindowID` and captures ONLY that window's clean backing buffer (shadowless `-o` for 1:1 coordinate math),
     never bringing the window to the front or disturbing the user!
2. On-device Apple Vision Neural OCR (`zh-Hans`, `zh-Hant`, `en-US`) + Set-of-Mark (`som=True`) pure-icon badges.
3. Exact coordinate projection: maps window-relative normalized boxes back to global logical screen points.
"""
from __future__ import annotations

import os
import platform
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from ..concurrency import find_cg_window
from ..humanizer import bezier_trajectory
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

IS_MAC = platform.system() == "Darwin"

if IS_MAC:
    try:
        import Foundation
        import Quartz
        import Vision

        VISION_AVAILABLE = True
        VISION_ERR = ""
    except Exception as exc:  # pragma: no cover
        VISION_AVAILABLE = False
        VISION_ERR = str(exc)
else:  # pragma: no cover
    VISION_AVAILABLE = False
    VISION_ERR = "仅支持 macOS"

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont

    PIL_AVAILABLE = True
except Exception:  # pragma: no cover
    PIL_AVAILABLE = False


class CornerFailsafeTriggered(RuntimeError):
    """Raised when user slams physical mouse into top-left corner (0..4, 0..4)."""


def get_display_geometry() -> tuple[float, float, float]:
    """Return (logical_width_pts, logical_height_pts, retina_scale)."""
    if not VISION_AVAILABLE:
        return 1440.0, 900.0, 2.0
    display = Quartz.CGMainDisplayID()
    bounds = Quartz.CGDisplayBounds(display)
    mode = Quartz.CGDisplayCopyDisplayMode(display)
    w_pts = float(bounds.size.width) or 1440.0
    h_pts = float(bounds.size.height) or 900.0
    w_px = float(Quartz.CGDisplayModeGetPixelWidth(mode)) if mode else w_pts * 2.0
    env_scale = os.environ.get("IHAND_SCALE") or os.environ.get("BUTLER_SCALE")
    scale = float(env_scale) if env_scale else (w_px / w_pts if w_pts else 2.0)
    return w_pts, h_pts, scale


def get_cursor_position() -> tuple[float, float]:
    if not VISION_AVAILABLE:
        return (500.0, 500.0)
    ev = Quartz.CGEventCreate(None)
    if ev is None:
        return (500.0, 500.0)
    loc = Quartz.CGEventGetLocation(ev)
    return (float(loc.x), float(loc.y))


def check_corner_failsafe() -> None:
    x, y = get_cursor_position()
    if x <= 3.0 and y <= 3.0:
        raise CornerFailsafeTriggered("检测到物理鼠标移至屏幕左上角 (0,0) 紧急急停区，已立即终止动作！")


def _box_iou(a: Bounds, b: Bounds) -> float:
    ix1 = max(a.x, b.x)
    iy1 = max(a.y, b.y)
    ix2 = min(a.x + a.width, b.x + b.width)
    iy2 = min(a.y + a.height, b.y + b.height)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = a.width * a.height + b.width * b.height - inter
    return inter / union if union > 0 else 0.0


def _contains_center(outer: Bounds, inner: Bounds) -> bool:
    cx, cy = inner.center
    return outer.x <= cx <= (outer.x + outer.width) and outer.y <= cy <= (outer.y + outer.height)


class VisionHand:
    name = "vision"

    def __init__(self, store: SnapshotStore, scratch_dir: Path | None = None):
        self.store = store
        self.scratch_dir = scratch_dir or Path(tempfile.gettempdir()) / "invisible-hand-pro"
        self.scratch_dir.mkdir(parents=True, exist_ok=True)

    def available(self) -> tuple[bool, str]:
        if not IS_MAC:
            return False, "当前系统不是 macOS"
        if not VISION_AVAILABLE:
            return False, f"缺少 Quartz/Vision 框架: {VISION_ERR}"
        som_tag = " + SoM 纯图标打标 + 后台透视截窗" if PIL_AVAILABLE else " + 后台透视截窗"
        return True, f"Apple Vision 离线中英 OCR{som_tag} 就绪"

    def capture_screen(
        self,
        out_path: Path | None = None,
        *,
        window_id: int = 0,
    ) -> tuple[bool, Path, str]:
        target = out_path or (
            self.scratch_dir / f"shot-{'w' + str(window_id) + '-' if window_id else ''}{int(time.time() * 1000)}.png"
        )
        cmd = ["screencapture", "-x"]
        if window_id > 0:
            # `-o` omits drop shadow so captured bitmap aligns 1:1 with CGWindowBounds!
            cmd += ["-o", "-l", str(window_id)]
        cmd.append(str(target))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if proc.returncode != 0 or not target.exists() or target.stat().st_size == 0:
            hint = (
                f"窗口 (CGWindowID={window_id}) 截屏失败（请确认该窗口未最小化缩入程序坞 Dock，且已开启屏幕录制权限）"
                if window_id > 0
                else "截屏失败：请在「系统设置 -> 隐私与安全 -> 屏幕录制」授权守护进程"
            )
            return False, target, proc.stderr.strip() or hint
        return True, target, ""

    def run_ocr(
        self,
        image_path: Path,
        max_elements: int = 250,
        capture_bounds: Bounds | None = None,
    ) -> list[tuple[str, float, Bounds]]:
        """Run on-device Apple Vision OCR and map normalized boxes into global logical screen Bounds."""
        if capture_bounds is not None:
            ox, oy, ref_w, ref_h = capture_bounds.x, capture_bounds.y, capture_bounds.width, capture_bounds.height
        else:
            w_pts, h_pts, _ = get_display_geometry()
            # In restricted/headless sandboxes without WindowServer, CGDisplayBounds may return 0 or mismatch synthetic images!
            if w_pts < 200 or h_pts < 200:
                with Image.open(image_path) as _im:
                    w_pts, h_pts = float(_im.width), float(_im.height)
            ox, oy, ref_w, ref_h = 0.0, 0.0, w_pts, h_pts

        url = Foundation.NSURL.fileURLWithPath_(str(image_path))
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setUsesLanguageCorrection_(True)
        req.setRecognitionLanguages_(["zh-Hans", "zh-Hant", "en-US"])

        ok, err = handler.performRequests_error_([req], None)
        if not ok:
            raise RuntimeError(f"Vision OCR 识别失败: {err}")

        results: list[tuple[str, float, Bounds]] = []
        for obs in list(req.results() or [])[:max_elements]:
            top = obs.topCandidates_(1)
            if not top:
                continue
            cand = top[0]
            txt = str(cand.string() or "").strip()
            if not txt:
                continue
            conf = float(cand.confidence())
            bbox = obs.boundingBox()  # Normalized bottom-left origin [0..1]
            bx = ox + float(bbox.origin.x) * ref_w
            bw = float(bbox.size.width) * ref_w
            bh = float(bbox.size.height) * ref_h
            by = oy + (1.0 - float(bbox.origin.y) - float(bbox.size.height)) * ref_h
            results.append((txt, conf, Bounds(bx, by, bw, bh)))

        results.sort(key=lambda item: (round(item[2].y / 14.0), item[2].x))
        return results

    def detect_visual_icon_boxes(
        self,
        image_path: Path,
        existing_ocr: list[tuple[str, float, Bounds]],
        max_icons: int = 90,
        capture_bounds: Bounds | None = None,
    ) -> list[Bounds]:
        """Detect pure-icon / button / UI widget regions not already covered by OCR text!"""
        if not PIL_AVAILABLE:
            return []
        if capture_bounds is not None:
            ox, oy, ref_w, ref_h = capture_bounds.x, capture_bounds.y, capture_bounds.width, capture_bounds.height
        else:
            w_pts, h_pts, _ = get_display_geometry()
            # In restricted/headless sandboxes without WindowServer, CGDisplayBounds may return 0 or mismatch synthetic images!
            if w_pts < 200 or h_pts < 200:
                with Image.open(image_path) as _im:
                    w_pts, h_pts = float(_im.width), float(_im.height)
            ox, oy, ref_w, ref_h = 0.0, 0.0, w_pts, h_pts

        candidates: list[Bounds] = []

        if VISION_AVAILABLE:
            try:
                url = Foundation.NSURL.fileURLWithPath_(str(image_path))
                handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(url, None)
                rreq = Vision.VNDetectRectanglesRequest.alloc().init()
                rreq.setMinimumSize_(0.012)
                rreq.setMaximumObservations_(60)
                rreq.setMinimumConfidence_(0.55)
                if handler.performRequests_error_([rreq], None)[0]:
                    for obs in list(rreq.results() or []):
                        bb = obs.boundingBox()
                        bx = ox + float(bb.origin.x) * ref_w
                        bw = float(bb.size.width) * ref_w
                        bh = float(bb.size.height) * ref_h
                        by = oy + (1.0 - float(bb.origin.y) - float(bb.size.height)) * ref_h
                        if 14 <= bw <= 220 and 14 <= bh <= 90:
                            candidates.append(Bounds(bx, by, bw, bh))
            except Exception:
                pass

        try:
            with Image.open(image_path) as im:
                grid_w = max(90, int(ref_w / 6))
                grid_h = max(60, int(ref_h / 6))
                gray = im.convert("L").resize((grid_w, grid_h), Image.Resampling.BILINEAR)
                edges = gray.filter(ImageFilter.FIND_EDGES)
                px = edges.load()

                visited = [[False] * grid_w for _ in range(grid_h)]
                cell_x = ref_w / grid_w
                cell_y = ref_h / grid_h
                threshold = 42

                for gy in range(2, grid_h - 2):
                    for gx in range(2, grid_w - 2):
                        if visited[gy][gx] or px[gx, gy] < threshold:
                            continue
                        stack = [(gx, gy)]
                        visited[gy][gx] = True
                        min_x = max_x = gx
                        min_y = max_y = gy
                        area = 0
                        while stack:
                            cx, cy = stack.pop()
                            area += 1
                            if cx < min_x:
                                min_x = cx
                            if cx > max_x:
                                max_x = cx
                            if cy < min_y:
                                min_y = cy
                            if cy > max_y:
                                max_y = cy
                            for ny in range(max(1, cy - 1), min(grid_h - 1, cy + 2)):
                                for nx in range(max(1, cx - 1), min(grid_w - 1, cx + 2)):
                                    if not visited[ny][nx] and px[nx, ny] >= threshold:
                                        visited[ny][nx] = True
                                        stack.append((nx, ny))

                        bw_pt = (max_x - min_x + 2) * cell_x
                        bh_pt = (max_y - min_y + 2) * cell_y
                        if 3 <= area <= 130 and 12 <= bw_pt <= 88 and 12 <= bh_pt <= 88:
                            aspect = bw_pt / max(1.0, bh_pt)
                            if 0.40 <= aspect <= 2.5:
                                bx_pt = ox + max(0.0, min_x * cell_x - 3.0)
                                by_pt = oy + max(0.0, min_y * cell_y - 3.0)
                                candidates.append(Bounds(bx_pt, by_pt, bw_pt + 6.0, bh_pt + 6.0))
        except Exception:
            pass

        ocr_boxes = [b for _, _, b in existing_ocr]
        accepted: list[Bounds] = []
        for cand in candidates:
            if any(_box_iou(cand, ob) > 0.18 or _contains_center(ob, cand) for ob in ocr_boxes):
                continue
            if any(_box_iou(cand, ac) > 0.28 or _contains_center(ac, cand) for ac in accepted):
                continue
            accepted.append(cand)
            if len(accepted) >= max_icons:
                break

        accepted.sort(key=lambda b: (round(b.y / 18.0), b.x))
        return accepted

    def render_som_overlay(
        self,
        image_path: Path,
        elements: list[ElementNode],
        capture_bounds: Bounds | None = None,
    ) -> Path:
        """Draw high-contrast neon Set-of-Mark `[idx]` badges & outlines onto an annotated PNG!"""
        out_path = image_path.with_name(f"som-{image_path.stem}.png")
        if not PIL_AVAILABLE:
            return image_path
        if capture_bounds is not None:
            ox, oy, ref_w = capture_bounds.x, capture_bounds.y, capture_bounds.width
        else:
            w_pts, _, _ = get_display_geometry()
            ox, oy, ref_w = 0.0, 0.0, w_pts

        with Image.open(image_path).convert("RGBA") as base:
            overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            px_scale = base.width / max(1.0, ref_w)
            font_sz = max(13, int(12 * px_scale))
            try:
                font = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", font_sz)
            except Exception:
                font = ImageFont.load_default()

            for el in elements:
                if el.bounds is None or el.som_id is None:
                    continue
                x1 = int((el.bounds.x - ox) * px_scale)
                y1 = int((el.bounds.y - oy) * px_scale)
                x2 = int((el.bounds.x - ox + el.bounds.width) * px_scale)
                y2 = int((el.bounds.y - oy + el.bounds.height) * px_scale)

                is_icon = el.role == "SoMIcon"
                stroke_col = (168, 85, 247, 235) if is_icon else (51, 212, 252, 220)
                badge_bg = (126, 34, 206, 242) if is_icon else (8, 145, 178, 242)

                draw.rectangle([x1, y1, x2, y2], outline=stroke_col, width=max(2, int(1.5 * px_scale)))
                label = str(el.som_id)
                tb = draw.textbbox((0, 0), label, font=font)
                tw = tb[2] - tb[0] + int(8 * px_scale)
                th = tb[3] - tb[1] + int(5 * px_scale)
                bx1 = max(0, x1)
                by1 = max(0, y1 - th if y1 >= th else y1)
                draw.rounded_rectangle([bx1, by1, bx1 + tw, by1 + th], radius=int(4 * px_scale), fill=badge_bg)
                draw.text((bx1 + int(4 * px_scale), by1 + int(1 * px_scale)), label, fill=(255, 255, 255, 255), font=font)

            merged = Image.alpha_composite(base, overlay).convert("RGB")
            merged.save(out_path, format="PNG", optimize=True)
        return out_path

    def snapshot(
        self,
        app_name: str = "",
        max_elements: int = 250,
        som: bool = False,
        window_id: int = 0,
        window_title: str = "",
        background: bool = False,
    ) -> HandResult:
        t0 = time.monotonic()
        ok, why = self.available()
        if not ok:
            return HandResult(ok=False, hand=self.name, code="UNAVAILABLE", message=why)

        # Resolve target CGWindowID for X-ray single-window capture (works even when 100% occluded!)
        capture_wid = int(window_id)
        capture_bounds: Bounds | None = None
        resolved_win_title = window_title
        resolved_app = app_name

        if capture_wid > 0 or app_name or window_title:
            win_meta = find_cg_window(window_id=capture_wid, app_name=app_name, title_contains=window_title)
            if win_meta is not None:
                capture_wid = int(win_meta["window_id"])
                wb = win_meta["bounds"]
                capture_bounds = Bounds(wb["x"], wb["y"], wb["width"], wb["height"])
                resolved_app = win_meta["app_name"] or app_name
                resolved_win_title = win_meta["title"] or window_title
            elif app_name and not background:
                subprocess.run(["open", "-a", app_name], capture_output=True, text=True, timeout=5)
                time.sleep(0.22)
                win_meta = find_cg_window(app_name=app_name, title_contains=window_title)
                if win_meta is not None:
                    capture_wid = int(win_meta["window_id"])
                    wb = win_meta["bounds"]
                    capture_bounds = Bounds(wb["x"], wb["y"], wb["width"], wb["height"])
                    resolved_app = win_meta["app_name"] or app_name
                    resolved_win_title = win_meta["title"] or window_title

        # Only bring to foreground if caller explicitly did NOT ask for background AND we couldn't isolate CGWindowID
        if app_name and not background and capture_wid == 0:
            subprocess.run(["open", "-a", app_name], capture_output=True, text=True, timeout=5)
            time.sleep(0.20)

        cap_ok, img_path, cap_err = self.capture_screen(window_id=capture_wid)
        if not cap_ok:
            return HandResult(
                ok=False,
                hand=self.name,
                code="SCREEN_RECORDING_DENIED",
                message=cap_err,
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        # Calibrate `capture_bounds` if `screencapture -l <wid>` composited an attached wider/taller child sheet!
        if capture_wid > 0 and capture_bounds is not None and PIL_AVAILABLE:
            try:
                _, _, disp_scale = get_display_geometry()
                scale = disp_scale if disp_scale >= 1.0 else 2.0
                with Image.open(img_path) as cap_im:
                    actual_w_pt = cap_im.width / scale
                    actual_h_pt = cap_im.height / scale
                if abs(actual_w_pt - capture_bounds.width) > 6.0 or abs(actual_h_pt - capture_bounds.height) > 6.0:
                    # macOS WindowServer centers attached child sheets horizontally on the parent window
                    cx = capture_bounds.x + capture_bounds.width / 2.0
                    new_x = cx - actual_w_pt / 2.0
                    new_y = capture_bounds.y
                    capture_bounds = Bounds(new_x, new_y, actual_w_pt, actual_h_pt)
            except Exception:
                pass

        try:
            ocr_items = self.run_ocr(img_path, max_elements=max_elements, capture_bounds=capture_bounds)
        except Exception as exc:
            return HandResult(ok=False, hand=self.name, code="OCR_FAILED", message=str(exc))

        icon_boxes: list[Bounds] = []
        if som:
            icon_budget = max(20, min(90, max_elements - len(ocr_items)))
            icon_boxes = self.detect_visual_icon_boxes(
                img_path, ocr_items, max_icons=icon_budget, capture_bounds=capture_bounds
            )

        combined_raw: list[tuple[str, str, float, Bounds]] = [
            ("OCRText", txt, conf, b) for txt, conf, b in ocr_items
        ] + [
            ("SoMIcon", f"纯图标控件 ({int(b.center[0])},{int(b.center[1])})", 0.85, b) for b in icon_boxes
        ]
        combined_raw.sort(key=lambda item: (round(item[3].y / 16.0), item[3].x))
        combined_raw = combined_raw[:max_elements]

        snap_id = self.store.new_id()
        elements: list[ElementNode] = []
        for idx, (role, txt, conf, bounds) in enumerate(combined_raw):
            elements.append(
                ElementNode(
                    ref=f"@{snap_id}:e{idx}",
                    index=idx,
                    hand=self.name,
                    role=role,
                    name=txt,
                    window=resolved_win_title,
                    surface="vision",
                    bounds=bounds,
                    confidence=conf,
                    som_id=idx if som else None,
                    live_handle={"center": bounds.center, "window_id": capture_wid},
                )
            )

        som_path_str = ""
        if som and elements:
            som_path = self.render_som_overlay(img_path, elements, capture_bounds=capture_bounds)
            som_path_str = str(som_path)

        w_pts, h_pts, scale = get_display_geometry()
        mode_note = (
            f"单窗透视截屏成功 (CGWindowID={capture_wid}，无视顶层窗口遮挡！窗口坐标={capture_bounds.to_dict() if capture_bounds else {}})"
            if capture_wid > 0
            else f"全屏视觉截屏（逻辑分辨率 {w_pts:g}x{h_pts:g} pt, Retina {scale:g}x）"
        )
        notes = [
            f"{mode_note}：识别出 {len(ocr_items)} 处文字框"
            + (f" + {len(icon_boxes)} 处纯图标/按钮框（标注图：{som_path_str}）" if som else ""),
            "若窗口处于后台遮挡状态，优先使用 AX 手或 hands_key 直投进程；物理鼠标 pixel_click 需窗口未被遮挡。",
        ]
        rec = SnapshotRecord(
            snapshot_id=snap_id,
            created_at=time.monotonic(),
            hand=self.name,
            app_name=resolved_app or "Screen",
            window_id=capture_wid,
            title=resolved_win_title,
            surface="vision",
            som=som,
            screenshot_path=str(img_path),
            som_screenshot_path=som_path_str,
            elements=elements,
            notes=notes,
        )
        self.store.put(rec)
        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=(
                f"视觉{'透视锁窗 ' if capture_wid > 0 else ''}{'SoM + ' if som else ''}OCR 快照完成："
                f"{len(elements)} 个目标，图像位于 {som_path_str or img_path}"
            ),
            snapshot=rec.to_public_dict(compact=True),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )

    def act(self, req: ActionRequest) -> HandResult:
        t0 = time.monotonic()
        ok, why = self.available()
        if not ok:
            return HandResult(ok=False, hand=self.name, code="UNAVAILABLE", message=why)

        target_pt: tuple[float, float] | None = None
        label = ""

        if req.ref:
            rec, node, err_code = self.store.resolve_ref(req.ref)
            if err_code or node is None or rec is None or node.bounds is None:
                return HandResult(
                    ok=False,
                    hand=self.name,
                    code=err_code or "STALE_REF",
                    message=f"视觉引用 {req.ref} 无效或无坐标，请重新 snapshot",
                    disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
                )
            target_pt = node.bounds.center
            label = f"{req.ref} ({node.name!r})"
        elif req.x is not None and req.y is not None:
            _, _, scale = get_display_geometry()
            if req.coord_space == "pixels":
                target_pt = (req.x / scale, req.y / scale)
            else:
                target_pt = (req.x, req.y)
            label = f"({target_pt[0]:.1f}, {target_pt[1]:.1f})"
        elif req.kind != ActionKind.TYPE_TEXT:
            return HandResult(
                ok=False,
                hand=self.name,
                code="INVALID_ARGS",
                message="视觉操作需要提供 @ref 或坐标 (x, y)",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )

        if req.dry_run:
            return HandResult(
                ok=True,
                hand=self.name,
                code="DRY_RUN",
                message=f"[干跑] 视觉 {req.kind.value} {label} -> 逻辑点 {target_pt}",
            )

        if req.kind == ActionKind.HOVER:
            orig_pt = get_cursor_position()
            tx, ty = float(target_pt[0]), float(target_pt[1])
            mv = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (tx, ty), Quartz.kCGMouseButtonLeft)
            if mv is None:
                return HandResult(ok=False, hand=self.name, code="PERMISSION_DENIED", message="无法创建鼠标事件")
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv)
            time.sleep(max(0.02, min(1.5, req.hold_ms / 1000.0)))
            if req.snap_back:
                back = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, orig_pt, Quartz.kCGMouseButtonLeft)
                if back is not None:
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, back)
            return HandResult(
                ok=True,
                hand=self.name,
                code="OK",
                message=f"已在视觉目标 {label} 完成瞬移微悬停" + ("（光标已归位）" if req.snap_back else ""),
                disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        if req.kind == ActionKind.TYPE_TEXT:
            text_val = req.text or ""
            if not text_val:
                return HandResult(ok=False, hand=self.name, code="INVALID_ARGS", message="type_text 需要提供 text")
            if req.app_name:
                subprocess.run(
                    ["osascript", "-e", f'tell application "{req.app_name}" to activate'],
                    capture_output=True,
                    timeout=3,
                )
                time.sleep(0.25)
            src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
            for line_idx, line in enumerate(text_val.split("\n")):
                if line_idx > 0:
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(src, 36, True))
                    time.sleep(0.015)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(src, 36, False))
                    time.sleep(0.02)
                for i in range(0, len(line), 8):
                    chunk = line[i : i + 8]
                    kd = Quartz.CGEventCreateKeyboardEvent(src, 0, True)
                    Quartz.CGEventKeyboardSetUnicodeString(kd, len(chunk), chunk)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, kd)
                    time.sleep(0.012)
                    ku = Quartz.CGEventCreateKeyboardEvent(src, 0, False)
                    Quartz.CGEventKeyboardSetUnicodeString(ku, len(chunk), chunk)
                    Quartz.CGEventPost(Quartz.kCGHIDEventTap, ku)
                    time.sleep(0.025)
            return HandResult(
                ok=True,
                hand=self.name,
                code="OK",
                message=f"已通过 Quartz Unicode 直投输入 {len(text_val)} 字（免疫输入法干扰，支持 iPhone 镜像）",
                disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
                timing_ms=int((time.monotonic() - t0) * 1000),
            )

        if not req.headed:
            return HandResult(
                ok=False,
                hand=self.name,
                code="HEADED_REQUIRED",
                message="视觉/像素点击会移动真实鼠标光标，必须显式传 headed=True（默认优先使用不抢鼠标的 AX 手）",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.SAFE),
            )

        try:
            check_corner_failsafe()
            if req.app_name:
                subprocess.run(
                    ["osascript", "-e", f'tell application "{req.app_name}" to activate'],
                    capture_output=True,
                    timeout=3,
                )
                time.sleep(0.25)
            src = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
            start_pt = get_cursor_position()
            points = bezier_trajectory(start_pt, target_pt, steps=18)
            for px, py in points:
                check_corner_failsafe()
                mv = Quartz.CGEventCreateMouseEvent(
                    src, Quartz.kCGEventMouseMoved, (float(px), float(py)), Quartz.kCGMouseButtonLeft
                )
                if mv is None:
                    return HandResult(
                        ok=False,
                        hand=self.name,
                        code="PERMISSION_DENIED",
                        message="无法创建鼠标事件，请检查辅助功能权限",
                    )
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, mv)
                if req.profile != "instant":
                    time.sleep(0.012)

            final_pt = (float(points[-1][0]), float(points[-1][1]))
            if req.profile != "instant":
                time.sleep(0.12)
            check_corner_failsafe()
            down = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventLeftMouseDown, final_pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(down, Quartz.kCGMouseEventClickState, 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, down)
            time.sleep(0.08)
            up = Quartz.CGEventCreateMouseEvent(src, Quartz.kCGEventLeftMouseUp, final_pt, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetIntegerValueField(up, Quartz.kCGMouseEventClickState, 1)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, up)
            time.sleep(0.03)
        except CornerFailsafeTriggered as exc:
            return HandResult(
                ok=False,
                hand=self.name,
                code="FAILSAFE_ABORTED",
                message=str(exc),
                needs_human="failsafe",
                disposition=Disposition(DeliveryState.NOT_DELIVERED, RetryPolicy.NEVER),
            )

        return HandResult(
            ok=True,
            hand=self.name,
            code="OK",
            message=f"已通过拟人轨迹点击 {label} @ ({final_pt[0]:.0f}, {final_pt[1]:.0f})",
            disposition=Disposition(DeliveryState.DELIVERED_UNVERIFIED, RetryPolicy.INSPECT_FIRST),
            timing_ms=int((time.monotonic() - t0) * 1000),
        )
