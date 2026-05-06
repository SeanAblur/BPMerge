"""
Overlap avoidance — detect nodes sharing the same (graph, x, y) in a merge result and shift them.

UE 5 BP NodePos is purely visual (no logic impact). However, if both ours and theirs
add nodes at the same default position (e.g. (0, 0)), they overlap in the graph editor.

Algorithm — simple sweep:
  1. Per graph, bucket nodes by (x, y) → groups of co-located nodes.
  2. Keep the first node of each group; shift the rest sequentially to (x + SHIFT*i, y).
  3. Repeat up to max_iter times — one sweep can introduce new collisions.
  4. Return the list of shifts performed (for reporting).

Call site: merge_in_editor.py, right after apply_patches and before compile.
"""
import unreal


SHIFT_X = 320  # Larger than typical node width. No logic impact.


def arrange_overlaps(blueprint, id_map=None, max_iter=8):
    """Resolve overlaps across all graphs of `blueprint`. Returns a list[dict] of shifts.

    id_map (optional): the (graph, ir_id) -> actual node name mapping returned by
    apply_patches. When provided, only newly added nodes are shifted; base node
    positions are always preserved.
    """
    from .extract_ir import extract_ir

    S = unreal.BPGraphSurgery
    shifts = []

    new_nodes = set()
    if id_map:
        for (graph, _ir_id), actual in id_map.items():
            new_nodes.add((graph, actual))

    last_iter_had_shift = False
    for it in range(max_iter):
        ir = extract_ir(blueprint)
        any_shift = False
        for graph_name, g in ir.get("graphs", {}).items():
            nodes = g.get("nodes", {})
            buckets = {}
            for nid, n in nodes.items():
                pos = tuple(n.get("pos", (0, 0)))
                buckets.setdefault(pos, []).append(nid)
            for (x, y), nids in buckets.items():
                if len(nids) <= 1:
                    continue
                # Policy: when id_map is provided, prefer base nodes (new ones go last).
                #         Otherwise fall back to alphabetical sort.
                def _sort_key(nid):
                    if id_map is None:
                        return (False, nid)
                    is_new = (graph_name, nid) in new_nodes
                    return (is_new, nid)  # base (False) first, new (True) last
                ordered = sorted(nids, key=_sort_key)
                for i, nid in enumerate(ordered[1:], start=1):
                    new_x = x + SHIFT_X * i
                    new_y = y
                    S.set_node_pos(blueprint, graph_name, nid, int(new_x), int(new_y))
                    shifts.append({
                        "graph": graph_name, "node": nid,
                        "from": [int(x), int(y)], "to": [int(new_x), int(new_y)],
                    })
                    any_shift = True
        last_iter_had_shift = any_shift
        if not any_shift:
            break
    if last_iter_had_shift:
        # Reached max_iter and the last iteration still produced shifts — did not converge.
        unreal.log_warning(
            f"[auto_arrange] reached max_iter={max_iter} with overlaps still present. "
            f"Did not converge — manual node positioning required."
        )
    return shifts
