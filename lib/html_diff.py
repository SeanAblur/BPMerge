"""
HTML diff viewer — render a merge result as a single self-contained HTML page.

Input:  out_dir/ir_base.json, ir_ours.json, ir_theirs.json, merged.json
        (conflicts.json — only present in abort mode)
Output: out_dir/diff.html

Sections:
  1. Summary (patch counts)
  2. Patches by op (auto-merged)
  3. Conflicts (if any)
  4. Variables / Graphs / Widgets — added / removed / changed across base vs result
"""
import html
import json
import os


_CSS = """
body { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", monospace; margin: 24px; color: #222; }
h1 { font-size: 22px; margin-bottom: 4px; }
h2 { font-size: 16px; margin-top: 24px; border-bottom: 1px solid #ddd; padding-bottom: 4px; }
.summary { background: #f5f5f5; padding: 12px 16px; border-radius: 6px; margin: 12px 0; }
.summary span { display: inline-block; margin-right: 24px; font-size: 13px; }
.summary b { font-size: 18px; }
table { border-collapse: collapse; font-size: 12px; width: 100%; margin: 8px 0; }
th, td { padding: 4px 8px; border: 1px solid #ddd; text-align: left; vertical-align: top; }
th { background: #fafafa; font-weight: 600; }
tr.op-add_node, tr.op-add_variable, tr.op-add_graph, tr.op-add_widget { background: #f0f9f0; }
tr.op-remove_node, tr.op-remove_variable, tr.op-remove_graph, tr.op-remove_widget { background: #fff0f0; }
tr.op-rename_variable { background: #fffbe6; }
tr.op-set_default, tr.op-set_pos, tr.op-set_default_object, tr.op-set_default_text,
tr.op-set_variable_default, tr.op-set_widget_property, tr.op-set_widget_slot_property { background: #f0f4ff; }
tr.op-connect, tr.op-disconnect { background: #f8f8f8; }
.conflict { background: #fff0f0; padding: 12px; border-left: 4px solid #d33; margin: 8px 0; }
.conflict-reason { font-weight: 600; color: #b00; }
.kv { font-family: ui-monospace, Menlo, Consolas, monospace; font-size: 11px; }
.muted { color: #888; font-size: 11px; }
code { background: #f4f4f4; padding: 1px 4px; border-radius: 3px; font-size: 12px; }
"""


def _esc(x):
    return html.escape(str(x), quote=True)


def _patch_summary(patches):
    counts = {}
    for p in patches:
        counts[p["op"]] = counts.get(p["op"], 0) + 1
    return counts


def _render_patches_table(patches):
    if not patches:
        return "<p class='muted'>(no patches)</p>"
    rows = []
    for p in patches:
        op = p.get("op", "?")
        graph = p.get("graph", "")
        details = []
        for k, v in sorted(p.items()):
            if k in ("op", "graph"):
                continue
            details.append(f"<b>{_esc(k)}</b>={_esc(v)}")
        rows.append(
            f"<tr class='op-{_esc(op)}'>"
            f"<td>{_esc(op)}</td>"
            f"<td>{_esc(graph)}</td>"
            f"<td class='kv'>{' '.join(details)}</td>"
            f"</tr>"
        )
    return (
        "<table><thead><tr><th>op</th><th>graph</th><th>fields</th></tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def _render_conflicts(conflicts):
    if not conflicts:
        return "<p class='muted'>(no conflicts — auto-merge succeeded)</p>"
    blocks = []
    for i, c in enumerate(conflicts, 1):
        reason = _esc(c.get("reason", "?"))
        ours = json.dumps(c.get("ours"), ensure_ascii=False)
        theirs = json.dumps(c.get("theirs"), ensure_ascii=False)
        key = c.get("key", "")
        blocks.append(
            f"<div class='conflict'>"
            f"<div class='conflict-reason'>#{i} {reason}</div>"
            f"<div class='muted'>key: <code>{_esc(key)}</code></div>"
            f"<div><b>ours:</b> <span class='kv'>{_esc(ours)}</span></div>"
            f"<div><b>theirs:</b> <span class='kv'>{_esc(theirs)}</span></div>"
            f"</div>"
        )
    return "".join(blocks)


def _render_var_diff(base_vars, ours_vars, theirs_vars, result_vars=None):
    all_names = set(base_vars) | set(ours_vars) | set(theirs_vars) | set(result_vars or {})
    if not all_names:
        return "<p class='muted'>(no variables)</p>"
    has_result = result_vars is not None
    rows = []
    for name in sorted(all_names):
        b = base_vars.get(name, {})
        o = ours_vars.get(name, {})
        t = theirs_vars.get(name, {})
        r = (result_vars or {}).get(name, {})

        def _disp(d):
            if not d:
                return "<span class='muted'>—</span>"
            return _esc(f"{d.get('category', '?')}={d.get('default', '')}")

        result_cell = f"<td>{_disp(r)}</td>" if has_result else ""
        rows.append(
            f"<tr><td><code>{_esc(name)}</code></td>"
            f"<td>{_disp(b)}</td><td>{_disp(o)}</td><td>{_disp(t)}</td>{result_cell}</tr>"
        )
    header_extra = "<th>result</th>" if has_result else ""
    return (
        f"<table><thead><tr><th>name</th><th>base</th><th>ours</th><th>theirs</th>{header_extra}</tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def _render_graphs_summary(base_graphs, ours_graphs, theirs_graphs, result_graphs=None):
    """Per-graph comparison (kind + node count)."""
    all_names = set(base_graphs) | set(ours_graphs) | set(theirs_graphs) | set(result_graphs or {})
    if not all_names:
        return "<p class='muted'>(no graphs)</p>"
    has_result = result_graphs is not None
    rows = []
    for name in sorted(all_names):
        def _disp(g):
            if not g:
                return "<span class='muted'>—</span>"
            return _esc(f"{g.get('kind', '?')} ({len(g.get('nodes', {}))} nodes)")
        b = base_graphs.get(name, {})
        o = ours_graphs.get(name, {})
        t = theirs_graphs.get(name, {})
        r = (result_graphs or {}).get(name, {})
        result_cell = f"<td>{_disp(r)}</td>" if has_result else ""
        rows.append(
            f"<tr><td><code>{_esc(name)}</code></td>"
            f"<td>{_disp(b)}</td><td>{_disp(o)}</td><td>{_disp(t)}</td>{result_cell}</tr>"
        )
    header_extra = "<th>result</th>" if has_result else ""
    return (
        f"<table><thead><tr><th>name</th><th>base</th><th>ours</th><th>theirs</th>{header_extra}</tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def render_diff(out_dir):
    """Read IR/patch JSON files in out_dir and write diff.html. Returns the html file path."""
    def _load(name):
        path = os.path.join(out_dir, name)
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)

    ir_base = _load("ir_base.json") or {}
    ir_ours = _load("ir_ours.json") or {}
    ir_theirs = _load("ir_theirs.json") or {}
    ir_result = _load("ir_result.json")  # post-merge IR (when present, adds a result column)
    merged = _load("merged.json") or []
    conflicts = _load("conflicts.json") or []

    op_counts = _patch_summary(merged)
    sum_html = (
        f"<div class='summary'>"
        f"<span><b>{len(merged)}</b> auto-merge patches</span>"
        f"<span><b>{len(conflicts)}</b> conflicts</span>"
        f"<span>base vars: <b>{len(ir_base.get('variables', {}))}</b>, "
        f"ours vars: <b>{len(ir_ours.get('variables', {}))}</b>, "
        f"theirs vars: <b>{len(ir_theirs.get('variables', {}))}</b></span>"
        f"<span>base graphs: <b>{len(ir_base.get('graphs', {}))}</b></span>"
        f"</div>"
    )

    op_breakdown = (
        "<p class='muted'>"
        + ", ".join(f"<code>{_esc(k)}</code>: {v}" for k, v in sorted(op_counts.items()))
        + "</p>"
    ) if op_counts else "<p class='muted'>(no patches)</p>"

    parts = [
        "<!DOCTYPE html>",
        "<html lang='en'><head><meta charset='utf-8'>",
        "<title>BP Merge Diff</title>",
        f"<style>{_CSS}</style>",
        "</head><body>",
        "<h1>BP Merge Diff</h1>",
        sum_html,
        "<h2>Auto-merged Patches</h2>",
        op_breakdown,
        _render_patches_table(merged),
        "<h2>Conflicts</h2>",
        _render_conflicts(conflicts),
        f"<h2>Variables (base / ours / theirs{' / result' if ir_result else ''})</h2>",
        _render_var_diff(
            ir_base.get("variables", {}),
            ir_ours.get("variables", {}),
            ir_theirs.get("variables", {}),
            ir_result.get("variables", {}) if ir_result else None,
        ),
        f"<h2>Graphs (kind / node count)</h2>",
        _render_graphs_summary(
            ir_base.get("graphs", {}),
            ir_ours.get("graphs", {}),
            ir_theirs.get("graphs", {}),
            ir_result.get("graphs", {}) if ir_result else None,
        ),
        "</body></html>",
    ]

    out_path = os.path.join(out_dir, "diff.html")
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(parts))
    return out_path
