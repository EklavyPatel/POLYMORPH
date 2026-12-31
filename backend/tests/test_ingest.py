import io
import zipfile

import pytest

from polymorph.config import Settings
from polymorph.db import Problem
from polymorph.ingestion import upload


def archive(files):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as z:
        for name, b in files:
            z.writestr(name, b)
    return stream.getvalue()


@pytest.mark.parametrize(
    "bad", ["../a.c", "/a.c", "a\\b.c", "A.c", "a.c/other.c", "a/./s.c", "C:/a.c"]
)
def test_invalid(bad):
    with pytest.raises(Problem):
        upload(Settings(), "x.zip", archive([("a.c", "x"), (bad, "y")]))


def test_filter():
    files, info = upload(
        Settings(),
        "x.zip",
        archive([("a.c", "x"), (".env", "secret"), ("b.pdf", b"abc")]),
    )
    assert files == {"a.c": "x"} and len(info["unsupported"]) == 1


def test_local(tmp_path):
    from polymorph.ingestion import local

    cfg = Settings(workspace_root=tmp_path)
    (tmp_path / "demo.c").write_text("int demo;")
    assert local(cfg, ".")[0] == {"demo.c": "int demo;"}
    with pytest.raises(Problem):
        local(cfg, "..")
    (tmp_path / "link.c").symlink_to(tmp_path / "demo.c")
    with pytest.raises(Problem):
        local(cfg, ".")


def test_limits():
    for raw in [
        b"\x00",
        b"\xff",
        b"x" * (2 * 1024 * 1024 + 1),
        b"-----BEGIN PRIVATE KEY-----",
    ]:
        with pytest.raises(Problem):
            upload(Settings(), "demo.c", raw)
    with pytest.raises(Problem):
        upload(Settings(), "demo.zip", b"broken")
    item = zipfile.ZipInfo("link.c")
    item.external_attr = 0o120777 << 16
    with pytest.raises(Problem):
        upload(Settings(), "demo.zip", archive([(item, "../../x")]))
