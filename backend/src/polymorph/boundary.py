"""Versioned JSON bridge for reviewed signed 32-bit scalar functions only.

No candidate is imported or executed. The testing service binds unpacked
arguments to its own isolated harness after checking approved input bounds.
"""

import re
from typing import Any

I32 = {"type": "integer", "minimum": -(2**31), "maximum": 2**31 - 1}


def boundary(interface: dict[str, Any]) -> dict[str, Any] | None:
    args = interface["inputs"]
    if interface["outputs"] != ["int"] or any(
        not re.fullmatch(r"int\s+[a-zA-Z_]\w*", arg) for arg in args
    ):
        return None
    names = [arg.split()[-1] for arg in args]
    if "version" in names or len(set(names)) != len(names):
        return None

    def schema(fields):
        properties = {"version": {"const": "1.0"}, **dict.fromkeys(fields, I32)}
        return {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": list(properties),
        }

    return {
        "abi": "signed-i32-json",
        "order": names,
        "request": schema(names),
        "response": schema(["result"]),
        "requires_review": [
            "Confirm sizeof(int) == 4 and signed representation",
            "Apply fixture-specific bounds before evaluation",
        ],
    }


def unpack(contract: dict[str, Any], payload: dict) -> list[int]:
    names = contract["order"]
    if payload.keys() != set(names) | {"version"} or payload["version"] != "1.0":
        raise ValueError("Interface mismatch")
    values = [payload[k] for k in names]
    if any(type(x) is not int or not -(2**31) <= x < 2**31 for x in values):
        raise ValueError("Expected signed i32")
    return values


def pack(result: int) -> dict:
    if type(result) is not int or not -(2**31) <= result < 2**31:
        raise ValueError("Expected signed i32")
    return {"version": "1.0", "result": result}
