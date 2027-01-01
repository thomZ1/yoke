"""Resolve topic precedence across stores before cutting the outgoing memory block."""

import json

from .memory_ref import Ref, numbers
from .memory_topics import TESTS, query_topics


def rank(project, query, branch=None, preferred=(), linked=(), *, tree=None, overrides=()):
    learning = project.learning
    groups = {}
    requested = query_topics(query) if branch is not None else set()
    if branch is not None or tree is not None:
        local = learning.exp.scored(query, tree, preferred=linked + numbers(preferred, "A"))
        groups["A"] = local
        if branch is not None:
            local.extend((0, 0, item) for item in learning.exp.context_candidates(branch, requested))
            if learning.state()[1]:
                # The personal store revalidates both retrieval paths, including legacy rows.
                shared = learning.shared.scored(query)
                shared.extend((0, 0, item) for item in learning.shared.preferences(None, facets=True))
                groups["G"] = shared

    facets = {item["facet"] for group in groups.values() for _, _, item in group if item["facet"]}
    manual = project.experience.scored(query, tree, preferred=numbers(preferred, ""))
    manual.extend(project.experience.confirmed(facets, tree))

    # A confirmed override inherits the task link, never the conflicting text.
    linked_facets = {item["facet"] for _, _, item in groups.get("A", ()) if item["id"] in linked}
    blocked = set()
    ranked = []
    for kind, group in [("", manual), *groups.items()]:
        for score, used, item in group:
            facet = item["facet"]
            if kind and (kind, facet) in overrides:
                continue
            if kind == "A" and facet in TESTS and requested & TESTS and facet not in requested:
                continue
            if facet in blocked:
                continue
            ref = Ref(kind, item["id"])
            priority = (facet in linked_facets, facet in requested)
            ranked.append(((priority, score, used), ref, item))
        blocked.update(item["facet"] for _, _, item in group if item["facet"])
    for _, ref, item in sorted(ranked, key=lambda row: row[0], reverse=True):
        yield dict(id=ref.wire, source=item["source"], content=item["content"])


def limit(items, required=()):
    """On revalidation inspect the original IDs in wire order, without filling gaps."""
    if required:
        by_id = {item["id"]: item for item in items}
        items = (by_id[key] for key in required if key in by_id)
    result = []
    seen = set()
    for item in items:
        if item["id"] in seen:
            continue
        if len(json.dumps(result + [item], ensure_ascii=False).encode()) <= 2048:
            result.append(item)
            seen.add(item["id"])
            if len(result) == 3:
                break
    return result
