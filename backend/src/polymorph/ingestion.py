"""Validate and inventory before writing any content. Archive names never become disk paths."""

import io
import json
import os
import re
import stat
import zipfile
import zlib
from hashlib import sha256
from pathlib import Path

from .config import Settings
from .db import Problem, Repo
from .hashing import digest

MB = 1024**2
SKIP = {
    ".git",
    "node_modules",
    ".venv",
    "target",
    "build",
    "dist",
    "__pycache__",
    ".ssh",
    ".aws",
    ".codex",
    ".agents",
}
SUFFIX = {
    ".c": "C",
    ".h": "C header",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C++ header",
    ".hh": "C++ header",
    ".hxx": "C++ header",
}
SECRET = re.compile(
    r'-----BEGIN [^\n]*PRIVATE KEY|\b(?:AKIA[A-Z0-9]{16}|ghp_\w{25,}|sk-[\w-]{25,})|(?i:(password|api_key|access_token)\s*=\s*["\'][^"\']{6,})'
)


def save(cfg: Settings, value: dict) -> str:
    key = digest(value)
    folder = cfg.data / "objects"
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = folder / key
    if not path.exists():
        from tempfile import NamedTemporaryFile

        with NamedTemporaryFile(dir=folder, mode="w", delete=False) as out:
            json.dump(value, out, ensure_ascii=False)
        os.replace(out.name, path)
    return key


def read(cfg: Settings, key: str) -> dict:
    if not re.fullmatch("[0-9a-f]{64}", key):
        raise Problem("Invalid object")
    value = json.loads((cfg.data / "objects" / key).read_bytes())
    if digest(value) != key:
        raise Problem("Corrupt artifact", 409)
    return value


def validate(cfg, entries):
    files: dict[str, str] = {}
    seen: set[str] = set()
    parents: set[str] = set()
    regular: set[str] = set()
    unsupported: list[str] = []
    inventory = []
    total = 0
    tree: dict = {}
    for count, (name, size, directory, reader) in enumerate(entries, 1):
        parts = name.split("/")
        if (
            count > cfg.max_files
            or len(parts) > 16
            or len(name) > 512
            or any(
                p in {"", ".", ".."} or not re.fullmatch(r"[\w. +()-]{1,180}", p)
                for p in parts
            )
        ):
            raise Problem("Unsafe path or too many entries")
        key = name.casefold()
        prefix = {"/".join(parts[:i]).casefold() for i in range(1, len(parts))}
        if key in seen or regular & prefix or (not directory and key in parents):
            raise Problem("Conflicting paths")
        seen.add(key)
        parents.update(prefix)
        if directory:
            continue
        regular.add(key)
        total += size
        if total > cfg.max_extracted_mb * MB:
            raise Problem("Extraction limit", 413)
        if any(
            p.lower() in SKIP
            or p.lower().startswith((".env", "id_rsa", "id_ed25519"))
            or p.lower().endswith((".key", ".pem", ".p12"))
            for p in parts
        ):
            continue
        ext = Path(name).suffix.lower()
        if ext not in SUFFIX:
            unsupported.append(name)
            continue
        if size > cfg.max_source_mb * MB:
            raise Problem("Source too large", 413)
        raw = reader()
        try:
            text = raw.decode("utf8")
        except UnicodeError:
            raise Problem("Invalid encoding")
        if (
            len(raw) != size
            or re.search("[\x00-\x08\x0e-\x1f]", text)
            or SECRET.search(text)
        ):
            raise Problem("Unsafe or binary content")
        files[name] = text
        branch = tree
        for p in parts[:-1]:
            branch = branch.setdefault(p, {})
        branch[parts[-1]] = None
        inventory.append(
            {
                "path": name,
                "language": SUFFIX[ext],
                "size_bytes": size,
                "lines": len(text.splitlines()),
                "digest": sha256(raw).hexdigest(),
            }
        )
    if not files:
        raise Problem("No supported source files")
    return files, {"tree": tree, "unsupported": unsupported, "inventory": inventory}


def upload(cfg: Settings, name: str, raw: bytes):
    if len(raw) > cfg.max_upload_mb * MB:
        raise Problem("Upload too large", 413)
    if not name.lower().endswith(".zip"):
        return validate(cfg, [(name, len(raw), False, lambda: raw)])
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:

            def entries():
                for item in z.infolist():
                    if (
                        item.orig_filename != item.filename
                        or stat.S_IFMT(item.external_attr >> 16)
                        not in {0, stat.S_IFREG, stat.S_IFDIR}
                        or item.flag_bits & 1
                        or item.compress_type not in {0, 8}
                        or item.file_size > max(1, item.compress_size) * 200
                    ):
                        raise Problem("Unsafe archive entry")
                    yield (
                        item.filename.removesuffix("/"),
                        item.file_size,
                        item.is_dir(),
                        lambda i=item: z.read(i),
                    )

            return validate(cfg, entries())
    except (zipfile.BadZipFile, zlib.error, RuntimeError, UnicodeError, EOFError):
        raise Problem("Invalid archive")


def local(cfg: Settings, path: str):
    if not cfg.workspace_root or cfg.app_env != "development":
        raise Problem("Local registration disabled", 403)
    root = cfg.workspace_root.resolve()
    base = root / path
    if (
        Path(path).is_absolute()
        or ".." in Path(path).parts
        or any(p.lower() in SKIP or p.startswith(".env") for p in Path(path).parts)
        or not base.resolve().is_relative_to(root)
        or not base.is_dir()
        or any(p.is_symlink() for p in [base, *base.parents] if p.is_relative_to(root))
    ):
        raise Problem("Invalid workspace")

    def entries():
        for folder, dirs, names in os.walk(base):
            dirs[:] = [x for x in dirs if x.lower() not in SKIP]
            for n in dirs + names:
                p = Path(folder) / n
                if p.is_symlink() or not (p.is_dir() or p.is_file()):
                    raise Problem("Unsafe workspace entry")
                yield (
                    p.relative_to(base).as_posix(),
                    p.stat().st_size,
                    p.is_dir(),
                    p.read_bytes,
                )

    return validate(cfg, entries())


def snapshot(r: Repo, cfg: Settings, pid: str, parsed) -> dict:
    files, meta = parsed
    p = r.get("projects", pid)
    key = save(cfg, files)
    if p["snapshot_id"] and r.get("snapshots", p["snapshot_id"])["digest"] == key:
        return r.get("snapshots", p["snapshot_id"])
    items = meta.pop("inventory")
    s = r.put(
        "snapshots",
        dict(
            **meta,
            digest=key,
            previous_analysis=p["analysis_id"],
            duplicate=bool(r.one("snapshots", digest=key)),
            file_count=len(items),
            lines=sum(x["lines"] for x in items),
        ),
        projects=pid,
    )
    for item in items:
        r.put("files", item, snapshots=s["id"])
    r.update(
        "projects",
        p,
        snapshot_id=s["id"],
        analysis_id=None,
        assembly_id=None,
        status="UPLOADED",
    )
    return s
