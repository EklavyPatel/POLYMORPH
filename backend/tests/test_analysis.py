import json
from pathlib import Path

from polymorph.analysis import analyze


def example(name):
    folder = Path(__file__).resolve().parents[2] / "examples/trusted-c-projects" / name
    return {p.name: p.read_text() for p in folder.iterdir()}


def indexed(data):
    return {m["name"]: m for m in data["modules"]}


def test_dependencies_and_hashes():
    files = example("arithmetic")
    data = analyze(files, "p")
    assert json.loads(json.dumps(data)) == analyze(
        dict(reversed(list(files.items()))), "p"
    )
    m = indexed(data)
    add = m["add"]
    assert add["status"] == "ELIGIBLE"
    assert add["interface"]["inputs"] == ["int left", "int right"]
    assert add["interface"]["outputs"] == ["int"]
    vector = m["sum_of_squares"]
    assert vector["id"] in add["impact"]["direct_callers"]
    assert vector["id"] in add["impact"]["affected_modules"]
    assert data["order"][-1] == vector["id"]
    assert set(vector["dependencies"]) == {add["id"], m["square"]["id"]}
    assert "int square(int value);" in vector["required_declarations"]
    assert "INCLUDES" in {e["type"] for e in data["graph"]["edges"]}
    files["math_ops.h"] += "\n#define BOUND 5"
    previous = indexed(analyze(files, "p"))
    changed = previous["add"]
    assert changed["id"] == add["id"]
    assert changed["source_hash"] == add["source_hash"]
    assert changed["context_hash"] != add["context_hash"]
    files["basic.c"] = files["basic.c"].replace("left +", "left -")
    changed = indexed(analyze(files, "p"))
    assert changed["add"]["source_hash"] != add["source_hash"]
    assert changed["square"]["context_hash"] == previous["square"]["context_hash"]


def test_group_and_io():
    data = analyze(example("csv"), "p")
    m = indexed(data)
    assert m["digit"]["status"] == "REQUIRES_GROUP_MIGRATION"
    assert m["delimiter"]["id"] in m["digit"]["impact"]["group"]
    assert m["main"]["id"] in m["digit"]["impact"]["affected_modules"]
    assert m["report"]["status"] == "ORIGINAL_RECOMMENDED"
    assert m["calibrate"]["status"] == "ELIGIBLE"


def test_branching_and_baseline():
    data = analyze(example("inventory"), "p")
    m = indexed(data)
    assert m["valid_order"]["complexity"] == 4
    assert m["discount"]["complexity"] == 2
    assert m["discount"]["status"] == "ELIGIBLE"
    assert m["order_total"]["id"] in m["discount"]["impact"]["affected_modules"]


def test_declarations_and_state():
    data = analyze(
        {
            "state.c": """typedef struct Point {int x;} Point;
enum Side {LEFT};
int i;
#define LIMIT 5
int put(Point p){i=p.x;return LIMIT;}
int read_count(void){return i;}"""
        },
        "p",
    )
    assert {"USES_TYPE", "READS", "WRITES", "REFERENCES"} <= {
        e["type"] for e in data["graph"]["edges"]
    }
    m = indexed(data)
    assert m["put"]["status"] != "ELIGIBLE"
    assert m["read_count"]["impact"]["shared_state"] == ["i"]
    assert m["put"]["id"] in m["read_count"]["impact"]["affected_modules"]


def test_incomplete_and_cpp():
    data = analyze(
        {
            "a.cpp": "namespace a { int run(int x){return x*2;} }",
            "b.c": '#include "missing.h"\nint run2(int x){ return f(x); }',
            "err.c": "int broken( {",
        },
        "p",
    )
    assert data["diagnostics"]
    m = indexed(data)
    assert m["run"]["status"] == "REQUIRES_MANUAL_REVIEW"
    assert m["run2"]["status"] != "ELIGIBLE"


def test_ambiguity_indirect_and_static():
    files = {
        "a.c": "static int f(int v){return 3;} int g(int a){return f(a);}",
        "b.c": "static int f(int v){return 2;} int h(int (*fn)(int)){ return fn(2);}",
        "c.c": "int ambiguous(int a){return f(a);} int temporal(void){static int n;return n++;}",
    }
    data = analyze(files, "p")
    m = indexed(data)
    assert m["ambiguous"]["status"] != "ELIGIBLE"
    assert m["h"]["status"] != "ELIGIBLE"
    assert m["temporal"]["status"] != "ELIGIBLE"
    assert len(m["g"]["dependencies"]) == 1
    assert (
        next(f["path"] for f in data["modules"] if f["id"] == m["g"]["dependencies"][0])
        == "a.c"
    )


def test_semantic_adapter_is_optional_and_rejects_includes(monkeypatch):
    from polymorph import semantics

    assert semantics.diagnostics('#include "private"') is None
    assert semantics.diagnostics('%:include "private"') is None
    assert semantics.diagnostics('int f(void){return __has_include("x");}') is None
    if semantics._library() is not None:
        assert semantics.diagnostics("int f(void){return 1;}") == 0
        data = analyze({"a.c": "int *f(void){return 42;}"}, "p")
        assert data["stats"]["semantic_files"] == 1
        assert any("libclang" in d["message"] for d in data["diagnostics"])
    monkeypatch.setattr(semantics, "_library", lambda: None)
    data = analyze({"b.c": "int f(int x){return x+1;}"}, "p")
    assert data["stats"]["semantic_files"] == 0
    assert data["modules"][0]["name"] == "f"


def test_direct_callers_exclude_shared_state():
    data = analyze(
        {"a.c": "int x; void set(int v){x=v;} int get(void){return x;}"}, "p"
    )
    index = indexed(data)
    assert not index["get"]["impact"]["direct_callers"]
    assert index["get"]["id"] in index["set"]["impact"]["group"]
    assert index["set"]["writes"] == ["x"]
    assert not index["set"]["reads"]


def test_block_unsupported_or_ambiguous_definitions():
    files = {
        "a.c": "#ifdef LEGACY\nint f(int x){return x;}\n#endif\nint g(void){return 3;}",
        "b.c": "int g(void){return 2;}",
        "c.cpp": "class C { public: int run(){return 1;} };",
        "d.c": "typedef int *ptr; ptr address(ptr p){return p;}",
    }
    data = analyze(files, "p")
    assert len(data["modules"]) == 5
    assert all(m["status"] != "ELIGIBLE" for m in data["modules"])


def test_extraction_budget():
    import pytest

    with pytest.raises(ValueError, match="budget"):
        analyze({"x.c": "int f(void){return 0;}\n" * 513}, "p")


def test_recursion_and_blocked_caller():
    data = analyze(
        {
            "r.c": "int rec(int n){return n?rec(n-1):0;} int caller(int n){return rec(n);}"
        },
        "p",
    )
    idx = indexed(data)
    assert idx["rec"]["status"] == "REQUIRES_GROUP_MIGRATION"
    assert idx["caller"]["status"] == "REQUIRES_MANUAL_REVIEW"
    assert idx["caller"]["dependency_depth"] == 1
