"""Offline reconciliation of an Agent's conversion manifest. No writes or network."""


def reconcile(source, target, node_map, edge_map, candidates=None, new_nodes=None, new_edges=None):
    """Node mappings use source ID, edge mappings use zero-based source position."""

    def index(doc):
        result = {n["id"]: n for n in doc["nodes"]}
        if len(result) != len(doc["nodes"]):
            raise ValueError("节点 ID 重复")
        for a, kind, b in doc["edges"]:
            if a not in result or b not in result:
                raise ValueError("关系端点不存在")
        return result

    old, new = index(source), index(target)
    supported = ("contains", "requires_before", "related")
    for edge in target["edges"]:
        if edge[1] not in supported:
            raise ValueError("目标关系类型无效")
    unresolved = []
    unsupported = []

    def check(kind, originals, destinations, mapping, additions):
        origins = {k: [] for k in destinations}
        if mapping.keys() - originals.keys() or additions.keys() - destinations.keys():
            raise ValueError(kind + " 清单中有未知编号")
        for key, value in originals.items():
            info = mapping.get(key, {})
            targets = info.get("targets", [])
            reason = info.get("reason", "").strip()
            if not isinstance(targets, list) or any(t not in destinations for t in targets):
                raise ValueError(f"{kind} {key} 的目标不存在")
            if not targets and not reason:
                unresolved.append(dict(kind=kind, source=key))
            for t in targets:
                origins[t].append(key)
            if kind == "edge":
                if value[1] not in supported:
                    unsupported.append(dict(index=key, edge=value, reason=reason, targets=targets))
                changed = any(
                    destinations[t][1] != value[1]
                    or any(
                        destinations[t][pos] not in node_map.get(value[pos], {}).get("targets", [])
                        for pos in (0, 2)
                    )
                    for t in targets
                )
                if changed and not reason:
                    unresolved.append(dict(kind=kind, source=key, error="关系类型或端点变化需说明"))
        for key, refs in origins.items():
            if not refs and not additions.get(key, "").strip():
                unresolved.append(dict(kind=kind, target=key))
        return origins

    nodes = check("node", old, new, node_map, new_nodes or {})
    edges = check(
        "edge",
        {str(i): e for i, e in enumerate(source["edges"])},
        {str(i): e for i, e in enumerate(target["edges"])},
        edge_map,
        new_edges or {},
    )
    matches = []
    for item in candidates or []:
        node = item["node"]
        ok = node in new and new[node].get("kind", "point") == "point"
        matches.append(dict(item_ref=item["item_ref"], node=node, status="可测点" if ok else "待匹配"))
    return dict(
        unresolved=unresolved,
        unsupported=unsupported,
        node_origins=nodes,
        edge_origins=edges,
        candidates=matches,
    )
