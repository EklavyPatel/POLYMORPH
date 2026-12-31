"""Offline line measurement for Python 3.12+ using PEP 669 and executable bytecode lines."""

import dis
import sys
from collections import defaultdict
from pathlib import Path
from types import CodeType

import pytest


def statements(code):
    lines = {line for _, line in dis.findlinestarts(code) if line and line > 0}
    for child in code.co_consts:
        if isinstance(child, CodeType):
            lines.update(statements(child))
    return lines


def main():
    executed = defaultdict(set)
    monitor = sys.monitoring
    key = monitor.COVERAGE_ID

    def record(code, line):
        if "/src/polymorph/" in code.co_filename:
            executed[code.co_filename].add(line)
        return monitor.DISABLE

    monitor.use_tool_id(key, "polymorph-offline")
    monitor.register_callback(key, monitor.events.LINE, record)
    monitor.set_events(key, monitor.events.LINE)
    status = pytest.main(["-q", "tests"])
    monitor.set_events(key, 0)
    monitor.free_tool_id(key)
    hit = total = 0
    for path in sorted(Path("src/polymorph").resolve().rglob("*.py")):
        lines = statements(compile(path.read_text(), str(path), "exec"))
        covered = lines & executed[str(path)]
        print(
            f"{path.name:22} {len(covered):4}/{len(lines):4} {len(covered) / len(lines):6.1%}"
        )
        total += len(lines)
        hit += len(covered)
    print(f"PEP 669 executable lines {hit}/{total} ({hit / total:.2%})")
    return status


if __name__ == "__main__":
    sys.exit(main())
