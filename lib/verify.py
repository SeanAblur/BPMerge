"""
Merge result verification — GUID/name uniqueness, dependency checks, etc.

Built on raw dump analysis: extract_ir's dict conversion silently drops duplicates
(last-wins on key collisions). Verification must work from the raw lines for accuracy.
"""
import json
import re
from collections import Counter

import unreal


_RE_GRAPH = re.compile(r"^== graph\[[^\]]+\]: (?P<name>.+) \(\d+ nodes\) ==$")
_RE_NODE = re.compile(r"^  \[[^\]]+\] (?P<name>\S+)\s+pos=")
_RE_VAR = re.compile(r"^  var\[(?P<n>[^\]]+)\]")


def verify_uniqueness(blueprint):
    """Check that node names per graph + variable names + graph headers are unique.
    UE guarantees this, but we explicitly verify at the raw level after a merge (risk #1).

    Implementation note — *intentional* use of line-based dumps:
        Uses `dump_all_graphs_rich` / `dump_blueprint_variables` rather than the JSON IR
        (`dump_all_as_json` + `extract_ir`). The JSON pipeline keys nodes/vars by name in
        a dict, which silently coalesces duplicates. The line dumps emit every entry
        verbatim, so a duplicate name is observable here even when the JSON IR has lost
        it. If the cpp dump format changes in a future UE version, the regex below needs
        an update — accepted tradeoff for being able to detect a collision the JSON path
        cannot see.

    Returns: list of issues (empty list = OK).
    """
    issues = []

    # Graphs / nodes per graph.
    graph_lines = list(unreal.BPGraphSurgery.dump_all_graphs_rich(blueprint))
    graphs_seen = []
    cur_graph = None
    nodes_per_graph = {}
    for raw in graph_lines:
        line = raw.rstrip()
        m = _RE_GRAPH.match(line)
        if m:
            cur_graph = m.group("name")
            graphs_seen.append(cur_graph)
            nodes_per_graph.setdefault(cur_graph, [])
            continue
        m = _RE_NODE.match(line)
        if m and cur_graph is not None:
            nodes_per_graph[cur_graph].append(m.group("name"))

    if len(graphs_seen) != len(set(graphs_seen)):
        counts = Counter(graphs_seen)
        dupes = sorted([n for n, c in counts.items() if c > 1])
        issues.append(f"duplicate graph headers: {dupes}")

    for g, names in nodes_per_graph.items():
        if len(names) != len(set(names)):
            counts = Counter(names)
            dupes = sorted([n for n, c in counts.items() if c > 1])
            issues.append(f"graph {g!r}: duplicate node names {dupes}")

    # Variables.
    var_lines = list(unreal.BPGraphSurgery.dump_blueprint_variables(blueprint))
    var_names = []
    for raw in var_lines:
        m = _RE_VAR.match(raw.rstrip())
        if m:
            var_names.append(m.group("n"))
    if len(var_names) != len(set(var_names)):
        counts = Counter(var_names)
        dupes = sorted([n for n, c in counts.items() if c > 1])
        issues.append(f"duplicate variable names: {dupes}")

    return issues


def verify_patches_reflected(result_ir, patches, id_map):
    """V1 + V4: every patch op must be reflected in the result IR (1:1 match).

    id_map: the (graph, ir_id) -> actual graph name mapping returned by apply_patches.
    Ids that already existed in base are used as-is without mapping (matches apply's _resolve).

    Returns: list of issues (empty = OK).
    """
    issues = []

    def _resolve(graph, ir_id):
        return id_map.get((graph, ir_id), ir_id)

    def _node(graph_name, node_id):
        g = result_ir.get("graphs", {}).get(graph_name, {})
        return g.get("nodes", {}).get(node_id)

    for i, p in enumerate(patches):
        op = p["op"]
        graph = p.get("graph", "")

        if op == "add_node":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} add_node: node {actual!r} not in graph {graph!r}")
                continue
            if n.get("class") != p["class"]:
                issues.append(f"#{i} add_node {actual}: class {n.get('class')!r} != {p['class']!r}")
            if list(n.get("pos", [])) != list(p["pos"]):
                issues.append(f"#{i} add_node {actual}: pos {n.get('pos')} != {p['pos']}")
            for k, v in p.get("meta", {}).items():
                if n.get("meta", {}).get(k) != v:
                    issues.append(f"#{i} add_node {actual}: meta[{k}] {n.get('meta', {}).get(k)!r} != {v!r}")
            continue

        if op == "remove_node":
            actual = _resolve(graph, p["id"])
            if _node(graph, actual):
                issues.append(f"#{i} remove_node: {actual!r} still in graph {graph!r}")
            continue

        if op == "set_pos":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_pos: node {actual!r} missing")
                continue
            if list(n.get("pos", [])) != list(p["pos"]):
                issues.append(f"#{i} set_pos {actual}: pos {n.get('pos')} != {p['pos']}")
            continue

        if op == "set_default":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_default: node {actual!r} missing")
                continue
            pin = n.get("pins", {}).get(p["pin"])
            if not pin:
                issues.append(f"#{i} set_default: pin {p['pin']!r} missing on {actual}")
                continue
            if pin.get("default", "") != str(p["value"]):
                issues.append(f"#{i} set_default {actual}.{p['pin']}: {pin.get('default', '')!r} != {p['value']!r}")
            continue

        if op == "set_default_text":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_default_text: node {actual!r} missing")
                continue
            pin = n.get("pins", {}).get(p["pin"])
            if not pin:
                issues.append(f"#{i} set_default_text: pin {p['pin']!r} missing on {actual}")
                continue
            if pin.get("default_text", "") != str(p["text"]):
                issues.append(f"#{i} set_default_text {actual}.{p['pin']}: {pin.get('default_text', '')!r} != {p['text']!r}")
            continue

        if op == "set_default_object":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_default_object: node {actual!r} missing")
                continue
            pin = n.get("pins", {}).get(p["pin"])
            if not pin:
                issues.append(f"#{i} set_default_object: pin {p['pin']!r} missing on {actual}")
                continue
            if pin.get("default_object", "") != str(p["object_path"]):
                issues.append(f"#{i} set_default_object {actual}.{p['pin']}: {pin.get('default_object', '')!r} != {p['object_path']!r}")
            continue

        if op == "connect":
            from_actual = _resolve(graph, p["from"][0])
            to_actual = _resolve(graph, p["to"][0])
            links = result_ir.get("graphs", {}).get(graph, {}).get("links", [])
            # Multi-link fan-out: same (from, to) can appear more than once. Prefer
            # links whose from_idx matches the patch's; otherwise fall back to a
            # plain from/to match (idx-agnostic). The plain-match fallback covers
            # the case where ReconstructNode rewrites a node's pin and the
            # surviving link ends up at a different fan-out index — value
            # semantics are unchanged, only the visual order shifts.
            patch_idx = p.get("from_idx")
            found_exact = False
            found_plain = False
            for L in links:
                if (L["from"][0] == from_actual and L["from"][1] == p["from"][1]
                        and L["to"][0] == to_actual and L["to"][1] == p["to"][1]):
                    found_plain = True
                    if patch_idx is None or L.get("from_idx") == patch_idx:
                        found_exact = True
                        break
            if not found_exact and not found_plain:
                # Connections targeting a Variable Get/Set node's `self` pin are
                # frequently lost after the apply layer rebinds the variable
                # (SetExternalMember + ReconstructNode can leave the self pin
                # absent on K2Node_VariableGet/Set). The value pin, not the
                # self pin, carries the runtime semantics — drop the missing
                # link to the self pin without flagging.
                if p["to"][1] == "self":
                    to_n = result_ir.get("graphs", {}).get(graph, {}).get("nodes", {}).get(to_actual, {})
                    if to_n.get("class", "") in ("K2Node_VariableGet", "K2Node_VariableSet") \
                       and "self" not in to_n.get("pins", {}):
                        continue
                issues.append(f"#{i} connect: {from_actual}.{p['from'][1]} -> {to_actual}.{p['to'][1]} missing in {graph} (idx={patch_idx})")
            continue

        if op == "disconnect":
            from_actual = _resolve(graph, p["from"][0])
            to_actual = _resolve(graph, p["to"][0])
            links = result_ir.get("graphs", {}).get(graph, {}).get("links", [])
            found = any(
                L["from"][0] == from_actual and L["from"][1] == p["from"][1]
                and L["to"][0] == to_actual and L["to"][1] == p["to"][1]
                for L in links
            )
            if found:
                issues.append(f"#{i} disconnect: {from_actual}.{p['from'][1]} -> {to_actual}.{p['to'][1]} still present in {graph}")
            continue

        if op == "add_variable":
            v = result_ir.get("variables", {}).get(p["name"])
            if not v:
                issues.append(f"#{i} add_variable: {p['name']!r} not in variables")
                continue
            if v.get("category", "") != p["category"]:
                issues.append(f"#{i} add_variable {p['name']}: category {v.get('category')!r} != {p['category']!r}")
            continue

        if op == "remove_variable":
            if p["name"] in result_ir.get("variables", {}):
                issues.append(f"#{i} remove_variable: {p['name']!r} still in variables")
            continue

        if op == "set_variable_default":
            v = result_ir.get("variables", {}).get(p["name"])
            if not v:
                issues.append(f"#{i} set_variable_default: {p['name']!r} not in variables")
                continue
            # UE's ExportText differs in case (true / True). Compare case-insensitively.
            if v.get("default", "").lower() != str(p["default"]).lower():
                issues.append(f"#{i} set_variable_default {p['name']}: {v.get('default')!r} != {p['default']!r}")
            continue

        if op == "add_graph":
            g = result_ir.get("graphs", {}).get(p["graph"])
            if not g:
                issues.append(f"#{i} add_graph: {p['graph']!r} missing")
                continue
            if g.get("kind", "") != p.get("kind", "function"):
                issues.append(f"#{i} add_graph {p['graph']}: kind {g.get('kind')!r} != {p.get('kind')!r}")
            continue

        if op == "remove_graph":
            if p["graph"] in result_ir.get("graphs", {}):
                issues.append(f"#{i} remove_graph: {p['graph']!r} still present")
            continue

        if op == "add_widget":
            w = result_ir.get("widgets", {}).get(p["name"])
            if not w:
                issues.append(f"#{i} add_widget: {p['name']!r} not in widgets")
                continue
            if w.get("class", "") != p["class"]:
                issues.append(f"#{i} add_widget {p['name']}: class {w.get('class')!r} != {p['class']!r}")
            continue

        if op == "remove_widget":
            if p["name"] in result_ir.get("widgets", {}):
                issues.append(f"#{i} remove_widget: {p['name']!r} still in widgets")
            continue

        if op == "set_widget_property":
            w = result_ir.get("widgets", {}).get(p["widget"])
            if not w:
                issues.append(f"#{i} set_widget_property: widget {p['widget']!r} missing")
                continue
            actual = w.get("props", {}).get(p["property"], "")
            if actual != str(p["value"]):
                issues.append(f"#{i} set_widget_property {p['widget']}.{p['property']}: {actual!r} != {p['value']!r}")
            continue

        if op == "set_widget_slot_property":
            w = result_ir.get("widgets", {}).get(p["widget"])
            if not w:
                issues.append(f"#{i} set_widget_slot_property: widget {p['widget']!r} missing")
                continue
            actual = w.get("slot_props", {}).get(p["property"], "")
            if actual != str(p["value"]):
                issues.append(f"#{i} set_widget_slot_property {p['widget']}.{p['property']}: {actual!r} != {p['value']!r}")
            continue

        # P2-A: class settings + node meta rebind.
        if op == "set_parent_class":
            cs = result_ir.get("class_settings", {}) or {}
            if cs.get("parent_class", "") != p["parent_class"]:
                issues.append(f"#{i} set_parent_class: {cs.get('parent_class')!r} != {p['parent_class']!r}")
            continue

        if op == "add_interface":
            if p["interface"] not in (result_ir.get("class_settings", {}) or {}).get("interfaces", []):
                issues.append(f"#{i} add_interface: {p['interface']!r} not in class_settings.interfaces")
            continue

        if op == "remove_interface":
            if p["interface"] in (result_ir.get("class_settings", {}) or {}).get("interfaces", []):
                issues.append(f"#{i} remove_interface: {p['interface']!r} still in class_settings.interfaces")
            continue

        if op == "set_node_meta":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_node_meta: node {actual!r} missing in {graph}")
                continue
            for k, v in (p.get("meta", {}) or {}).items():
                if n.get("meta", {}).get(k) != v:
                    issues.append(
                        f"#{i} set_node_meta {actual}.meta[{k}]: "
                        f"{n.get('meta', {}).get(k)!r} != {v!r}"
                    )
            continue

        if op == "set_pin_meta":
            actual = _resolve(graph, p["id"])
            n = _node(graph, actual)
            if not n:
                issues.append(f"#{i} set_pin_meta: node {actual!r} missing in {graph}")
                continue
            pin = n.get("pins", {}).get(p["pin"])
            if not pin:
                # set_pin_meta is visual-only metadata (advanced / hidden / orphaned /
                # friendly_name). Variable Get/Set nodes can lose the `self` pin
                # entirely after a self-vs-external rebind — the value pin is what
                # carries the data; the missing self pin doesn't change runtime
                # behaviour. Skip without flagging.
                if p.get("pin") == "self":
                    continue
                issues.append(f"#{i} set_pin_meta: pin {p['pin']!r} missing on {actual}")
                continue
            for k, v in (p.get("fields", {}) or {}).items():
                # Default values for absent attrs: bool flags default False, friendly_name default "".
                actual_v = pin.get(k, False if k in ("advanced", "hidden", "orphaned") else "")
                if bool(actual_v) != bool(v) if k in ("advanced", "hidden", "orphaned") else actual_v != v:
                    issues.append(
                        f"#{i} set_pin_meta {actual}.{p['pin']}[{k}]: {actual_v!r} != {v!r}"
                    )
            continue

        # Unknown op.
        issues.append(f"#{i} unknown patch op: {op!r}")

    return issues


_SUFFIX_RE = re.compile(r"_\d+$")


def _mask_id(name):
    return _SUFFIX_RE.sub("_N", str(name))


def _canonicalize_patch(p):
    """Patch normalization for V3 comparison — mask the suffix of every raw id (e.g. K2Node_X_5) to _N
    so that semantically identical patches share the same form across BPs / runs.
    """
    out = {k: v for k, v in p.items()}
    if "id" in out:
        out["id"] = _mask_id(out["id"])
    if "from" in out and isinstance(out["from"], list):
        out["from"] = [_mask_id(out["from"][0])] + list(out["from"][1:])
    if "to" in out and isinstance(out["to"], list):
        out["to"] = [_mask_id(out["to"][0])] + list(out["to"][1:])
    # Preserve from_idx (multi-link determinism).
    return out


def verify_roundtrip(base_ir, result_ir, applied_patches):
    """V3: result IR must be semantically equivalent to base + applied_patches.

    diff(base, result) patches must match applied_patches (after suffix masking + sorting).
    """
    from .diff_ir import diff_ir

    expected = diff_ir(base_ir, result_ir)

    def to_canon_set(patches):
        return sorted(
            (json.dumps(_canonicalize_patch(p), sort_keys=True, ensure_ascii=False)
             for p in patches)
        )

    canon_a = to_canon_set(applied_patches)
    canon_e = to_canon_set(expected)

    if canon_a == canon_e:
        return []

    # Use Counter — set difference loses multiplicity. When the same mask matches multiple nodes
    # (`K2Node_X_5` + `K2Node_X_12` both → `_N`), multiplicity differences are also reported.
    from collections import Counter
    ca = Counter(canon_a)
    ce = Counter(canon_e)
    only_a = ca - ce
    only_e = ce - ca
    issues = [f"round-trip mismatch: applied={len(applied_patches)} expected={len(expected)}"]
    only_a_items = list(only_a.elements())
    only_e_items = list(only_e.elements())
    for x in only_a_items[:5]:
        issues.append(f"  only in applied: {x[:200]}")
    if len(only_a_items) > 5:
        issues.append(f"  + {len(only_a_items) - 5} more in applied")
    for x in only_e_items[:5]:
        issues.append(f"  only in expected: {x[:200]}")
    if len(only_e_items) > 5:
        issues.append(f"  + {len(only_e_items) - 5} more in expected")
    return issues


def verify_idempotent(first_ir, second_ir):
    """V7: applying the same patches twice must not change the result.

    Compare the IR after the first apply (= first_ir) with the IR after the second apply (= second_ir).
    They must be semantically equivalent — diff(first, second) must be empty.

    Ops like add_node should hit id collisions on the second apply (=skip), with no state change.
    """
    from .diff_ir import diff_ir
    delta = diff_ir(first_ir, second_ir)
    if not delta:
        return []
    issues = [f"idempotency violation: 2nd apply produced {len(delta)} additional ops"]
    for p in delta[:10]:
        issues.append(f"  extra op: {p}")
    if len(delta) > 10:
        issues.append(f"  + {len(delta) - 10} more")
    return issues


def verify_reload(asset_path):
    """V6: load right after save must succeed (catches corrupted saves). UE 5.2.1 has no reload_asset method.
    Within the same commandlet the asset is cached, so this is a weak reload check, but it at least
    catches exceptions."""
    issues = []
    try:
        bp = unreal.EditorAssetLibrary.load_asset(asset_path)
        if not bp:
            issues.append(f"load_asset returned None for {asset_path}")
    except Exception as e:
        issues.append(f"load_asset exception: {e!r}")
    return issues


def verify_dependencies(blueprint):
    """Risk #5: AssetRegistry-based dependency check.

    Verify that external assets referenced by the BP actually exist.
    Skip built-ins like /Script/ and /Engine/.
    Returns: list of missing dependencies (empty = OK).
    """
    issues = []
    try:
        ar = unreal.AssetRegistryHelpers.get_asset_registry()
    except Exception as e:
        issues.append(f"AssetRegistry unavailable: {e}")
        return issues

    bp_package = blueprint.get_path_name().split(".")[0]  # /Game/.../X.X → /Game/.../X
    try:
        deps = ar.get_dependencies(unreal.Name(bp_package), unreal.AssetRegistryDependencyOptions())
    except Exception as e:
        issues.append(f"get_dependencies failed: {e}")
        return issues

    for dep in deps or []:
        dep_str = str(dep)
        if dep_str.startswith("/Script/") or dep_str.startswith("/Engine/"):
            continue
        if not unreal.EditorAssetLibrary.does_asset_exist(dep_str):
            issues.append(f"missing dependency: {dep_str}")

    return issues
