"""Optional semantic diagnostics for isolated C translation units."""

import re
from ctypes import CDLL, Structure, byref, c_char_p, c_int, c_uint, c_ulong, c_void_p
from ctypes.util import find_library
from functools import lru_cache
from pathlib import Path


class UnsavedFile(Structure):
    _fields_ = [("name", c_char_p), ("contents", c_char_p), ("length", c_ulong)]


@lru_cache(maxsize=1)
def _library() -> CDLL | None:
    # Prefer the Python wheel's bundled C library, then a versioned system ABI.
    try:
        import clang.cindex as ci

        bundled = ci.Config.library_path
    except ImportError:
        bundled = None
    candidates = [str(Path(bundled) / "libclang.so")] if bundled else []
    candidates.extend(
        filter(
            None,
            (
                find_library(name)
                for name in ("clang", "clang-21", "clang-20", "clang-19", "clang-18")
            ),
        )
    )
    for name in candidates:
        try:
            lib = CDLL(name)
            for fn, args, ret in (
                ("clang_createIndex", [c_int, c_int], c_void_p),
                (
                    "clang_parseTranslationUnit",
                    [c_void_p, c_char_p, c_void_p, c_int, c_void_p, c_uint, c_uint],
                    c_void_p,
                ),
                ("clang_getNumDiagnostics", [c_void_p], c_uint),
                ("clang_getDiagnostic", [c_void_p, c_uint], c_void_p),
                ("clang_getDiagnosticSeverity", [c_void_p], c_uint),
                ("clang_disposeDiagnostic", [c_void_p], None),
                ("clang_disposeTranslationUnit", [c_void_p], None),
                ("clang_disposeIndex", [c_void_p], None),
            ):
                binding = getattr(lib, fn)
                binding.argtypes = args
                binding.restype = ret
            return lib
        except (AttributeError, OSError):
            continue
    return None


def diagnostics(source: str) -> int | None:
    # No preprocessor, continuations, inline assembly, include queries or user flags.
    if len(source) > 65536 or re.search(
        r"#|%|\?|\\|__|asm|_Pragma|_Embed|import", source
    ):
        return None
    lib = _library()
    if lib is None:
        return None
    raw = source.encode()
    unit = UnsavedFile(b"unit.c", raw, len(raw))
    flags = (c_char_p * 4)(
        b"-nostdinc", b"-std=c17", b"-fno-modules", b"-ferror-limit=8"
    )
    index = lib.clang_createIndex(0, 0)
    if not index:
        return None
    try:
        tu = lib.clang_parseTranslationUnit(
            index, unit.name, flags, 4, byref(unit), 1, 0
        )
        if not tu:
            return None
        try:
            issues = 0
            for i in range(lib.clang_getNumDiagnostics(tu)):
                item = lib.clang_getDiagnostic(tu, i)
                try:
                    issues += int(lib.clang_getDiagnosticSeverity(item) >= 2)
                finally:
                    lib.clang_disposeDiagnostic(item)
            return issues
        finally:
            lib.clang_disposeTranslationUnit(tu)
    finally:
        lib.clang_disposeIndex(index)
