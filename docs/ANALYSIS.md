# Analyzing a snapshot

Pass a mapping of validated relative paths to UTF-8 text and the project UUID to `polymorph.analysis.analyze`. Sorting paths and dependency lists makes the output independent of upload order. A module represents a function definition. UUIDv5 keys include project, node kind, path and symbol name. Repeated definitions receive an ordinal and trigger manual review. A rename or move changes the ID.

## Extraction and confidence

Tree-sitter parses each in-memory translation unit. The pinned setup includes the C grammar and NetworkX. A reduced installation can use Tree-sitter's C++ grammar for both languages and reports that fallback per C file. This may produce different parse trees for C dialects. C++ methods and namespace members are best effort. Every C++ definition requires manual review.

The optional libclang adapter probes the Python package's shared library first and then a system C ABI. It only requests diagnostics from small isolated C files, using an unsaved translation unit, fixed C17 options, no standard include search and no modules. Input filtering rejects preprocessor constructs, continuations, include queries, assembly and other risky syntax for this pass. The semantic pass considers at most the first 32 source files in path order. A warning or error blocks automatic migration for that file. The response counts analyzed translation units in `stats.semantic_files`. Missing libraries, included headers and other exclusions leave syntax analysis available with explicit diagnostics. The backend ignores build scripts and compilation databases.

The parser reports potential symbols, references, declaration excerpts, shared storage, macros and calls. Header matching uses project-relative names and the containing directory. It never opens an include path. Calls resolve by visible function name, preferring file-local static definitions. This is a conservative approximation with limitations in block scopes, aliases, preprocessing, overload resolution and indirect calls. A clean parse leaves confidence at MEDIUM. Known blockers lower it to LOW. Eligibility allows generation only. Compilation, equivalent behavior, numerical bounds, integration and performance need external evidence.

## Graph and impact

Nodes have `id`, `type`, `label` and `path`. Edges have `source`, `target` and `type`. CALLS points from caller to callee. INCLUDES points from file to included file or external name. REFERENCES, USES_TYPE, READS and WRITES link functions to symbols. DEPENDS_ON links project to files, files to units and declarations, modules to function definitions and modules to their direct prerequisites.

Functions sharing global storage get bidirectional module edges even when uses might be read-only. The engine builds a NetworkX multigraph when available and finds strongly connected components on the dependency projection. The standard library fallback computes the same grouping by mutual reachability. `stats.graph_engine` identifies the implementation. A topological traversal on the condensed graph visits prerequisites first. Each cycle including self-recursion blocks independent migration. `impact.group` lists the group. `impact.affected_modules` follows reverse dependencies and includes shared-state peers. `impact.direct_callers` filters incoming dependencies to calls. `impact.suggested_order` restricts the full order to the module and transitive prerequisites.

Each source hash covers the exact function bytes. Context hashes cover non-function content in the defining file and the transitive local header contents. Invalidation must consider dependencies and reverse impact in addition to these hashes. Line ranges are inclusive and one-based. Byte ranges are zero-based and half-open.

## Metrics and limits

* Fan-in and fan-out count distinct immediate incoming and outgoing module dependencies. Coupling counts distinct neighbors in either direction. Depth is the longest path to a leaf in the condensed graph.
* Approximate cyclomatic complexity starts at one and adds one for each conditional, loop, non-default case, catch or logical short circuit. It estimates branching. Profiling is required to identify runtime hotspots.
* Difficulty is HIGH with blockers or complexity above 10, MEDIUM with prerequisites or complexity above 5, otherwise LOW. Category uses syntax facts, function names and known API names. Experimental target eligibility is narrower for parsing, higher complexity and dependent functions. Separate provider and trust checks still apply.
* Analysis limits include 512 definitions, 5,000 symbols, 20,000 edges, 200,000 syntax nodes per file and 65,536 characters of supporting declarations per module. The parser checks a two-second deadline per file and analysis checks a 20-second budget between files. These cooperative checks cannot enforce hard process memory or CPU limits. Use trusted projects only. Run native parsers inside an isolated worker before opening uploads to untrusted users.

## Local checks

From `backend` run `.venv/bin/pytest tests/test_analysis.py`. The arithmetic example exercises cross-file calls, the CSV example contains mutually recursive token readers plus an independent calibration function and retained reporting, and inventory exercises conditionals and integer discounts. These are original fixtures for analysis and simulation. No example is compiled or executed during analysis.
