"""Conservative migration units from bounded, reproducible syntax facts."""

from collections import Counter, defaultdict
from graphlib import TopologicalSorter
from posixpath import dirname, join, normpath, splitext
from time import monotonic
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from .syntax import digest, parse

try:
    import networkx as nx
except ImportError:
    nx = None

Info = dict[str, Any]
Adjacency = dict[str, set[str]]
EXTENSIONS = {".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hxx", ".hh"}


def closure(arcs: Adjacency, start: str) -> set[str]:
    visited = set()
    pending = list(arcs[start])
    while pending:
        key = pending.pop()
        if key not in visited:
            visited.add(key)
            pending.extend(arcs[key] - visited)
    return visited


class Graph:
    def __init__(self, project_id: str):
        self.prefix = project_id
        self.nodes: dict[str, Info] = {}
        self.edges: set[tuple[str, str, str]] = set()
        self.network = nx.MultiDiGraph() if nx is not None else None
        self.node("project", project_id, key=project_id)

    def node(self, kind: str, name: str, path: str = "", key: str | None = None) -> str:
        uid = key or str(uuid5(NAMESPACE_URL, f"{self.prefix}\0{kind}\0{path}\0{name}"))
        self.nodes[uid] = {"id": uid, "type": kind, "label": name, "path": path}
        if self.network is not None:
            self.network.add_node(uid, **self.nodes[uid])
        return uid

    def edge(self, source: str, kind: str, target: str) -> None:
        self.edges.add((source, kind, target))
        if self.network is not None:
            self.network.add_edge(source, target, key=kind, type=kind)
        if len(self.edges) > 20000:
            raise ValueError("graph exceeds analysis budget")

    def data(self) -> Info:
        edges = (
            self.edges
            if self.network is None
            else {(a, k, b) for a, b, k in self.network.edges(keys=True)}
        )
        return {
            "nodes": list(self.nodes.values()),
            "edges": [
                {"source": s, "type": kind, "target": t} for s, kind, t in sorted(edges)
            ],
        }


def category(m: Info) -> str:
    calls = set(m["calls"])
    name = m["name"].lower()
    if any(c.startswith(("pthread_", "mtx_", "atomic_", "thrd_")) for c in calls):
        return "CONCURRENCY"
    if (
        calls
        & {
            "printf",
            "scanf",
            "read",
            "write",
            "fprintf",
            "puts",
            "fopen",
            "fclose",
            "fwrite",
            "fread",
            "getchar",
            "putchar",
        }
        or name == "main"
    ):
        return "IO"
    if m["shared_state"]:
        return "STATE_MANAGEMENT"
    if m["external"]:
        return "EXTERNAL_INTEGRATION"
    if any(s in name for s in ("parse", "delimiter", "digit", "token")):
        return "PARSING"
    if any(s in name for s in ("convert", "transform", "calibrate", "normalize")):
        return "DATA_TRANSFORMATION"
    if any(s in name for s in ("order", "price", "discount", "inventory", "valid")):
        return "BUSINESS_LOGIC"
    return "COMPUTATION"


def link_files(graph: Graph, units: dict[str, Info]) -> tuple[Adjacency, set[str]]:
    includes: Adjacency = {path: set() for path in units}
    unresolved = set()
    for path, file in units.items():
        graph.edge(graph.prefix, "DEPENDS_ON", file["id"])
    for path, file in units.items():
        for target in file["includes"]:
            relative = normpath(join(dirname(path), target))
            if relative in units or target in units:
                name = relative if relative in units else target
                includes[path].add(name)
                dest = units[name]["id"]
            else:
                unresolved.add(path)
                dest = graph.node("external", target)
            graph.edge(file["id"], "INCLUDES", dest)
    return includes, unresolved


def index_functions(
    graph: Graph, units: dict[str, Info]
) -> tuple[dict[str, Info], dict[str, list[Info]]]:
    modules = {}
    named: dict[str, list[Info]] = defaultdict(list)
    for path, file in units.items():
        counts: Counter[str] = Counter()
        for m in file["functions"]:
            name = m["name"]
            counts[name] += 1
            suffix = f"#{counts[name]}" if counts[name] > 1 else ""
            key = graph.node("module", name + suffix, path)
            m["id"] = key
            m["function_id"] = graph.node("function", name + suffix, path)
            graph.edge(file["id"], "DEPENDS_ON", key)
            graph.edge(key, "DEPENDS_ON", m["function_id"])
            named[name].append(m)
            modules[key] = m
    return modules, named


def resolve(
    graph: Graph,
    units: dict[str, Info],
    modules: dict[str, Info],
    named: dict[str, list[Info]],
) -> Adjacency:
    includes, missing = link_files(graph, units)
    symbols: dict[str, list[Info]] = defaultdict(list)
    for path, file in units.items():
        for symbol in file["symbols"]:
            symbols[symbol["name"]].append(symbol)
            if symbol["type"] != "prototype":
                symbol["id"] = graph.node(symbol["type"], symbol["name"], path)
                graph.edge(file["id"], "DEPENDS_ON", symbol["id"])
    arcs: Adjacency = {uid: set() for uid in modules}
    shared: dict[str, set[str]] = defaultdict(set)
    for key, m in modules.items():
        path = m["path"]
        file = units[path]
        problems = m["blockers"]
        headers = closure(includes, path) - {path}
        scope = headers | {path}
        m["context_hash"] = digest(
            file["context"] + "".join(units[p]["digest"] for p in sorted(headers))
        )
        if file["cpp"] or path.endswith(".h"):
            problems.append("experimental C++ or header definition")
        if any(units[p]["syntax_errors"] or units[p]["semantic_issues"] for p in scope):
            problems.append("parser diagnostics")
        if scope & missing:
            problems.append("unresolved include")
        if any(
            s["id"] != key
            and (s["path"] == path or not (s["internal"] or m["internal"]))
            for s in named[m["name"]]
        ):
            problems.append("ambiguous definition")
        refs = set(m["references"])
        calls = set(m["calls"])
        if m["types"]:
            problems.append("non-primitive type layout")
        if any(
            sym["path"] in scope and sym["type"] in {"macro", "global"}
            for local in m.pop("locals")
            for sym in symbols[local]
        ):
            problems.append("shadowed name or macro expansion")
        declarations = set()
        external = []
        state = set()
        macros = set()
        for ref in sorted(set(m["types"] + m["calls"]) | refs | {m["name"]}):
            declared = False
            for sym in symbols[ref]:
                kind = sym["type"]
                if sym["path"] not in scope:
                    continue
                declared = True
                declarations.add(sym["declaration"])
                if kind == "prototype":
                    continue
                if kind == "global":
                    state.add(ref)
                    shared[ref].add(key)
                    if ref in m["reads"]:
                        graph.edge(m["function_id"], "READS", sym["id"])
                    if ref in m["writes"]:
                        graph.edge(m["function_id"], "WRITES", sym["id"])
                elif kind == "type":
                    graph.edge(m["function_id"], "USES_TYPE", sym["id"])
                elif kind == "macro":
                    macros.add(ref)
                    graph.edge(m["function_id"], "REFERENCES", sym["id"])
            if ref in calls or (ref in refs and ref in named):
                candidates = [
                    x for x in named[ref] if not x["internal"] or x["path"] == path
                ]
                local = [x for x in candidates if x["path"] == path and x["internal"]]
                targets = local or candidates
                if len(targets) != 1:
                    problems.append("ambiguous or unresolved dependency")
                if ref not in calls:
                    problems.append("function value reference")
                for target in targets:
                    arcs[key].add(target["id"])
                    declarations.add(target["interface"]["signature"] + ";")
                    graph.edge(
                        m["function_id"],
                        "CALLS" if ref in calls else "REFERENCES",
                        target["function_id"],
                    )
                if targets:
                    continue
            elif declared or ref == m["name"]:
                continue
            external.append(ref)
            graph.edge(
                m["function_id"],
                "CALLS" if ref in calls else "REFERENCES",
                graph.node("external", ref),
            )
        if state:
            problems.append("shared state")
        if macros:
            problems.append("macro expansion required")
        if external:
            problems.append("external dependencies")
        m.update(
            shared_state=sorted(state),
            external=external,
            macro_usage=sorted(macros),
            required_declarations=sorted(declarations),
        )
        m["category"] = category(m)
        if m["category"] in {"IO", "CONCURRENCY"}:
            problems.append("effectful boundary")
        if sum(map(len, declarations)) > 65536:
            raise ValueError("declaration budget exceeded")
    for members in shared.values():
        for uid in members:
            arcs[uid].update(members - {uid})
    return arcs


def groups(arcs: Adjacency, reachable: Adjacency) -> dict[str, tuple[str, ...]]:
    if nx is not None:
        components = nx.strongly_connected_components(nx.DiGraph(arcs))
        return {uid: tuple(sorted(group)) for group in components for uid in group}
    return {
        k: tuple(sorted({k} | {t for t in reached if k in reachable[t]}))
        for k, reached in reachable.items()
    }


def impacts(graph: Graph, modules: dict[str, Info], arcs: Adjacency) -> list[str]:
    incoming: Adjacency = {uid: set() for uid in arcs}
    for uid, neighbors in arcs.items():
        for target in neighbors:
            incoming[target].add(uid)
            graph.edge(uid, "DEPENDS_ON", target)
    reachable = {uid: closure(arcs, uid) for uid in arcs}
    components = groups(arcs, reachable)
    condensed = {
        group: sorted({components[t] for uid in group for t in arcs[uid]} - {group})
        for group in sorted(set(components.values()))
    }
    order: list[str] = []
    depth: dict[tuple[str, ...], int] = {}
    for group in TopologicalSorter(condensed).static_order():
        depth[group] = max((depth[x] + 1 for x in condensed[group]), default=0)
        order.extend(group)
    for uid in order:
        m = modules[uid]
        group = components[uid]
        deps = sorted(arcs[uid])
        callers = sorted(incoming[uid])
        affected = sorted(closure(incoming, uid) - {uid})
        downstream = reachable[uid] - {uid}
        problems = m["blockers"]
        status = "ELIGIBLE"
        if uid in reachable[uid]:
            problems.append("cyclic dependencies")
            status = "REQUIRES_GROUP_MIGRATION"
        elif m["category"] in ("IO", "CONCURRENCY"):
            status = "ORIGINAL_RECOMMENDED"
        elif problems or any(modules[t]["status"] != "ELIGIBLE" for t in deps):
            if any(modules[t]["status"] != "ELIGIBLE" for t in deps):
                problems.append("blocked dependency")
            status = "REQUIRES_MANUAL_REVIEW"
        confidence = "LOW" if problems else "MEDIUM"
        difficulty = (
            "HIGH"
            if problems or m["complexity"] > 10
            else "MEDIUM"
            if deps or m["complexity"] > 5
            else "LOW"
        )
        targets = ["rust", "blood", "rattle"] if status == "ELIGIBLE" else []
        if deps or m["complexity"] > 5 or m["category"] == "PARSING":
            targets = targets[:1]
        m.update(
            status=status,
            confidence=confidence,
            dependencies=deps,
            fan_in=len(callers),
            fan_out=len(deps),
            dependency_depth=depth[group],
            coupling=len(set(callers + deps)),
            difficulty=difficulty,
            supported_targets=targets,
        )
        m["impact"] = {
            "required_declarations": m["required_declarations"],
            "direct_callers": [
                caller for caller in callers if m["name"] in modules[caller]["calls"]
            ],
            "downstream_dependencies": sorted(downstream),
            "affected_modules": affected,
            "shared_state": m["shared_state"],
            "interface": m["interface"],
            "blockers": problems,
            "suggested_order": [t for t in order if t == uid or t in downstream],
            "confidence": confidence,
            "group": list(group),
        }
    return order


def analyze(files: dict[str, str], project_id: str) -> Info:
    graph = Graph(str(project_id))
    units: dict[str, Info] = {}
    functions = symbols = 0
    deadline = monotonic() + 20
    for path, source in sorted(files.items()):
        if monotonic() > deadline:
            raise ValueError("analysis deadline exceeded")
        if splitext(path)[1].lower() not in EXTENSIONS:
            continue
        file = parse(path, source, len(units) < 32)
        functions += len(file["functions"])
        symbols += len(file["symbols"])
        if functions > 512 or symbols > 5000:
            raise ValueError("project exceeds analysis budget")
        file["id"] = graph.node("file", path, path)
        units[path] = file
    modules, named = index_functions(graph, units)
    arcs = resolve(graph, units, modules, named)
    order = impacts(graph, modules, arcs)
    diagnostics = []
    for path, file in units.items():
        if any("unresolved include" in m["blockers"] for m in file["functions"]):
            diagnostics.append(
                {"path": path, "message": "One or more transitive includes unavailable"}
            )
        if file["syntax_errors"]:
            diagnostics.append(
                {"path": path, "message": "Tree-sitter found syntax errors"}
            )
        if file["semantic_issues"] is None:
            diagnostics.append(
                {
                    "path": path,
                    "message": "Syntax only. Semantic analysis unavailable or outside isolated C subset.",
                }
            )
        elif file["semantic_issues"]:
            diagnostics.append(
                {"path": path, "message": "libclang reported semantic issues"}
            )
        if file["grammar"] == "cpp" and not file["cpp"]:
            diagnostics.append(
                {"path": path, "message": "C analyzed with fallback C++ grammar"}
            )
    return {
        "modules": list(modules.values()),
        "graph": graph.data(),
        "order": order,
        "diagnostics": diagnostics,
        "declarations": [s for f in units.values() for s in f["symbols"]],
        "stats": {
            "files": len(units),
            "lines": sum(f["lines"] for f in units.values()),
            "function_count": len(modules),
            "nodes": len(graph.nodes),
            "edges": len(graph.edges),
            "semantic_files": sum(
                f["semantic_issues"] is not None for f in units.values()
            ),
            "graph_engine": "networkx" if nx else "stdlib",
            "cycles": len(
                {
                    tuple(m["impact"]["group"])
                    for m in modules.values()
                    if m["status"] == "REQUIRES_GROUP_MIGRATION"
                }
            ),
        },
    }
