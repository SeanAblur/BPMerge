"""
BP IR v4 extraction.

The cpp `BPGraphSurgery.DumpAllAsJson` returns the entire IR as a single JSON
document. This module just deserializes it and runs a few small canonicalization
steps that the Python pipeline expects (e.g. always-present `widgets` key).

Schema (v4):
{
  "version": 4,
  "graphs": {
    "<graph_name>": {
      "kind": "ubergraph|function|macro|delegate",
      "nodes": {
        "<node_id>": {
          "class": "K2Node_X",
          "pos": [x, y],
          "guid": "...",          (32-hex digits, may be empty)
          "meta": { ... },        (per-K2Node-class fields)
          "pins": {
            "<pin_name>": {
              "dir": 0|1,
              "default": "...",
              "default_text": "...",   (optional; omitted if empty)
              "default_object": "..."  (optional)
            }
          }
        }
      },
      "links": [ {"from": [n,p], "from_idx": i, "to": [n,p]}, ... ]
    }
  },
  "variables": {
    "<var_name>": {"category", "subobject", "default", "guid"}
  },
  "widgets": {
    "<widget_name>": {"class", "parent", "is_root", "props", "slot_props"}
  }
}
"""
import json

import unreal


def extract_ir(blueprint):
    """UBlueprint → IR v4 dict.

    Single cpp call returns the whole IR as JSON. No regex parsing, no per-section
    glue — the cpp is the source of truth.
    """
    raw = unreal.BPGraphSurgery.dump_all_as_json(blueprint)
    if not raw:
        return {"version": 4, "graphs": {}, "variables": {}, "widgets": {}}

    ir = json.loads(raw)

    # Canonicalize: ensure every required top-level key exists. The cpp writer
    # always emits these for non-null Blueprints, but defensive defaults make
    # the rest of the Python pipeline insensitive to schema drift.
    ir.setdefault("version", 4)
    ir.setdefault("graphs", {})
    ir.setdefault("variables", {})
    ir.setdefault("widgets", {})

    # Canonicalize: drop empty `default_text` / `default_object` on pins. The
    # cpp writer omits them when empty, but `default` is always emitted (may be
    # empty string) to match the legacy line-based contract.
    for graph in ir["graphs"].values():
        # Sort links deterministically (cpp emits in node-iteration order; sort
        # by (from_node, from_pin, from_idx) so diff_ir's set-based comparison
        # stays stable across re-saves).
        if "links" in graph:
            graph["links"].sort(key=lambda L: (
                L["from"][0], L["from"][1], L.get("from_idx", 0),
                L["to"][0], L["to"][1],
            ))
        # Drop empty guid (older saves had no guid; the cpp writer always emits
        # it now, but a 32-zero or empty value should be treated as absent so
        # rename detection doesn't misfire).
        for node in graph.get("nodes", {}).values():
            g = node.get("guid", "")
            if not g or g == "0" * 32:
                node.pop("guid", None)

    for var in ir["variables"].values():
        g = var.get("guid", "")
        if not g or g == "0" * 32:
            var.pop("guid", None)

    return ir


def ir_to_json(ir, *, indent=2):
    return json.dumps(ir, indent=indent, sort_keys=True, ensure_ascii=False)
