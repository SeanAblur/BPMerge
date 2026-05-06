"""
BP IR v5 extraction.

The cpp `BPGraphSurgery.DumpAllAsJson` returns most of the IR as a single JSON
document; `DumpClassSettings` returns the parent-class + interfaces snippet.
This module deserializes both and merges them, then runs canonicalization
(stable link order, drop-empty-guid).

Schema (v5):
{
  "version": 5,
  "class_settings": {
    "parent_class": "/Script/.../X" | "/Game/.../X.X_C",
    "interfaces":  ["/Script/.../I", ...]
  },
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

v4 → v5 auto-upgrade: external IR JSON without `class_settings` gets an empty
default ({"parent_class": "", "interfaces": []}) inserted on read.
"""
import json

import unreal


_EMPTY_CLASS_SETTINGS = {"parent_class": "", "interfaces": []}


def extract_ir(blueprint):
    """UBlueprint → IR v5 dict.

    Two cpp calls: DumpAllAsJson (graphs/variables/widgets) + DumpClassSettings
    (parent_class + interfaces). Both are JSON; merged here.
    """
    raw = unreal.BPGraphSurgery.dump_all_as_json(blueprint)
    if not raw:
        return {"version": 5, "class_settings": dict(_EMPTY_CLASS_SETTINGS),
                "graphs": {}, "variables": {}, "widgets": {}}

    ir = json.loads(raw)

    # Class settings (P2-A): pulled separately, merged under top-level key.
    cs_raw = unreal.BPGraphSurgery.dump_class_settings(blueprint)
    if cs_raw:
        try:
            ir["class_settings"] = json.loads(cs_raw)
        except json.JSONDecodeError:
            ir["class_settings"] = dict(_EMPTY_CLASS_SETTINGS)

    # Canonicalize: ensure every required top-level key exists. The cpp writer
    # always emits these for non-null Blueprints, but defensive defaults make
    # the rest of the Python pipeline insensitive to schema drift.
    ir["version"] = 5  # always v5 from cpp now
    ir.setdefault("class_settings", dict(_EMPTY_CLASS_SETTINGS))
    ir.setdefault("graphs", {})
    ir.setdefault("variables", {})
    ir.setdefault("widgets", {})

    # Sort interfaces deterministically — cpp emits in declaration order which
    # may shift across saves. diff_ir compares as a set, but stable ordering keeps
    # JSON-on-disk diffs minimal.
    cs = ir["class_settings"]
    if isinstance(cs.get("interfaces"), list):
        cs["interfaces"] = sorted(cs["interfaces"])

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


def upgrade_ir_v4_to_v5(ir):
    """In-place upgrade of an externally-loaded v4 IR dict to v5.

    Adds an empty class_settings section if missing and bumps the version.
    No-op for v5+ inputs. Useful when loading IR JSON written by an older
    bp-merge version.
    """
    if ir.get("version", 4) >= 5:
        return ir
    ir.setdefault("class_settings", dict(_EMPTY_CLASS_SETTINGS))
    ir["version"] = 5
    return ir
