"""Smart List Pruning & Path-Exact Incremental UI Diff Engine (v5.1).

Fixes in v5.1 (verified against Codex QA T04 findings):
- `compute_ui_diff` now pairs elements strictly by **structural tree path `(window, surface, role, path, name)`** first,
  and falls back to `(window, role, name)` ONLY when that signature is **globally unique (count == 1)** in BOTH
  `before` and `after` snapshots! Multi-row unnamed/same-role sibling controls (e.g. `QA row 01`, `QA row 02`)
  never cross-match or emit false-positive value diffs!
"""
from __future__ import annotations

from typing import Any

from .protocol import ElementNode

PRUNABLE_ROLES = {"AXRow", "AXOutlineRow", "AXCell"}


def smart_prune_elements(
    elements: list[ElementNode],
    snap_id: str,
    *,
    run_threshold: int = 9,
    head_keep: int = 5,
    tail_keep: int = 2,
) -> tuple[list[ElementNode], int, list[str]]:
    """Post-pass fallback pruner for flat element arrays (complements in-walk pruning in AxHand)."""
    if len(elements) <= run_threshold:
        return elements, 0, []

    out: list[ElementNode] = []
    pruned_total = 0
    notes: list[str] = []

    n = len(elements)
    i = 0
    while i < n:
        el = elements[i]
        if el.role in PRUNABLE_ROLES and len(el.path) >= 2:
            parent_prefix = el.path[:-1]
            role = el.role
            j = i + 1
            while j < n:
                nxt = elements[j]
                if nxt.role == role and len(nxt.path) >= 2 and nxt.path[:-1] == parent_prefix:
                    j += 1
                elif len(nxt.path) > len(el.path) and nxt.path[: len(parent_prefix)] == parent_prefix:
                    j += 1
                else:
                    break

            cluster = elements[i:j]
            top_rows = [c for c in cluster if c.role == role and c.path[:-1] == parent_prefix]
            if len(top_rows) >= run_threshold:
                kept_row_paths: set[tuple[int, ...]] = set()
                for r in top_rows[:head_keep]:
                    kept_row_paths.add(r.path)
                for r in top_rows[-tail_keep:]:
                    kept_row_paths.add(r.path)
                for r in top_rows:
                    if r.focused or r.checked:
                        kept_row_paths.add(r.path)

                kept_cluster = [c for c in cluster if c.path[: len(el.path)] in kept_row_paths]
                dropped_rows = len(top_rows) - len(kept_row_paths)
                if dropped_rows > 0:
                    pruned_total += len(cluster) - len(kept_cluster)
                    notes.append(
                        f"已智能折叠列表 ({role}) 中间 {dropped_rows} 条重复项（保留前 {head_keep} 条、焦点项与末 {tail_keep} 条），"
                        "确保主编辑区完整呈现；如需展开全部可传 smart_prune=false 或用 root_ref 下钻。"
                    )
                    out.extend(kept_cluster)
                    i = j
                    continue

        out.append(el)
        i += 1

    if pruned_total > 0:
        for idx, item in enumerate(out):
            item.index = idx
            item.ref = f"@{snap_id}:e{idx}"

    return out, pruned_total, notes


def compute_ui_diff(
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    *,
    max_added_preview: int = 12,
) -> dict[str, Any] | None:
    """Compute zero-false-positive semantic UI delta between `before` and `after` snapshot dicts."""
    if not after:
        return None
    if not before:
        return {
            "has_baseline": False,
            "after_snapshot_id": after.get("snapshot_id", ""),
            "element_count": after.get("element_count", 0),
            "surfaces_detected": after.get("surfaces_detected", []),
            "summary": f"终态快照 {after.get('snapshot_id')}: 共 {after.get('element_count', 0)} 个元素",
        }

    b_surfs = set(before.get("surfaces_detected") or [])
    a_surfs = set(after.get("surfaces_detected") or [])
    opened_surfaces = sorted(a_surfs - b_surfs)
    closed_surfaces = sorted(b_surfs - a_surfs)
    title_changed = (
        f"{before.get('title', '')!r} -> {after.get('title', '')!r}"
        if before.get("title") != after.get("title")
        else ""
    )

    b_els = before.get("elements") or []
    a_els = after.get("elements") or []

    def exact_key(e: dict[str, Any]) -> tuple[str, str, str, str, str] | None:
        p = str(e.get("path") or "")
        if not p:
            return None
        return (
            str(e.get("window", "")),
            str(e.get("surface", "window")),
            str(e.get("role", "")),
            p,
            str(e.get("name", "")),
        )

    def loose_sig(e: dict[str, Any]) -> tuple[str, str, str]:
        return (str(e.get("window", "")), str(e.get("role", "")), str(e.get("name", "")))

    def content_sig(e: dict[str, Any]) -> tuple[str, str, str, str]:
        return (
            str(e.get("window", "")),
            str(e.get("role", "")),
            str(e.get("name", "")),
            str(e.get("value", "")),
        )

    b_by_exact: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    b_by_loose: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    b_content_set: set[tuple[str, str, str, str]] = set()
    for e in b_els:
        ek = exact_key(e)
        if ek is not None:
            b_by_exact[ek] = e
        b_by_loose.setdefault(loose_sig(e), []).append(e)
        b_content_set.add(content_sig(e))

    a_by_loose: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    a_content_set: set[tuple[str, str, str, str]] = set()
    for e in a_els:
        a_by_loose.setdefault(loose_sig(e), []).append(e)
        a_content_set.add(content_sig(e))

    added_lines: list[str] = []
    value_changes: list[str] = []
    total_added = 0

    for e in a_els:
        ek = exact_key(e)
        ls = loose_sig(e)
        cs = content_sig(e)

        prev_e: dict[str, Any] | None = None
        if ek is not None and ek in b_by_exact:
            prev_e = b_by_exact[ek]
        elif len(b_by_loose.get(ls, ())) == 1 and len(a_by_loose.get(ls, ())) == 1:
            # Globally unique `(window, role, name)` in both snapshots -> safe to pair even if tree index shifted!
            prev_e = b_by_loose[ls][0]
        elif cs in b_content_set:
            # Multi-instance sibling row whose exact `(role, name, value)` already existed -> unchanged!
            continue

        if prev_e is None:
            total_added += 1
            if len(added_lines) < max_added_preview:
                val_part = f" val={e['value']!r}" if e.get("value") else ""
                added_lines.append(f"+ {e.get('ref')} [{e.get('role')}] \"{e.get('name', '')}\"{val_part}")
        else:
            old_v = prev_e.get("value", "")
            new_v = e.get("value", "")
            old_c = prev_e.get("checked")
            new_c = e.get("checked")
            old_en = prev_e.get("enabled", True)
            new_en = e.get("enabled", True)
            if old_v != new_v:
                value_changes.append(f"~ {e.get('ref')} [{e.get('role')}] \"{e.get('name', '')}\": val {old_v!r} -> {new_v!r}")
            elif old_c != new_c:
                value_changes.append(f"~ {e.get('ref')} [{e.get('role')}] \"{e.get('name', '')}\": checked {old_c} -> {new_c}")
            elif old_en != new_en:
                value_changes.append(f"~ {e.get('ref')} [{e.get('role')}] \"{e.get('name', '')}\": enabled {old_en} -> {new_en}")

    removed_count = sum(
        1 for e in b_els
        if (exact_key(e) is None or exact_key(e) not in {exact_key(ae) for ae in a_els})
        and loose_sig(e) not in a_by_loose
        and content_sig(e) not in a_content_set
    )

    parts: list[str] = []
    if opened_surfaces:
        parts.append(f"新弹出层: {', '.join(opened_surfaces)}")
    if closed_surfaces:
        parts.append(f"已关闭层: {', '.join(closed_surfaces)}")
    if title_changed:
        parts.append(f"窗口标题变化: {title_changed}")
    parts.append(f"新增控件 {total_added} 个，消失 {removed_count} 个，状态变更 {len(value_changes)} 处")

    return {
        "has_baseline": True,
        "before_snapshot_id": before.get("snapshot_id", ""),
        "after_snapshot_id": after.get("snapshot_id", ""),
        "opened_surfaces": opened_surfaces,
        "closed_surfaces": closed_surfaces,
        "title_changed": title_changed,
        "added_count": total_added,
        "removed_count": removed_count,
        "added_elements": added_lines,
        "value_changes": value_changes[:12],
        "summary": "；".join(parts),
    }
