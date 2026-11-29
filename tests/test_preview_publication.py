from pathlib import Path

from sentinel_live.preview_publication import PreviewStore


def test_only_the_latest_compile_can_replace_or_clear_the_active_preview(tmp_path: Path) -> None:
    local = PreviewStore(tmp_path / "preview.sqlite3")
    concurrent = PreviewStore(local.path)

    first = local.begin()
    assert local.finish(first, b"first frame")
    first_frame = local.read()
    assert first_frame is not None

    older = local.begin()
    latest = concurrent.begin()
    assert concurrent.read() == first_frame
    assert not local.finish(older, b"older frame")
    assert concurrent.finish(latest, b"latest frame")
    assert not local.finish(older, None)
    latest_frame = local.read()
    assert latest_frame is not None and latest_frame.png == b"latest frame"

    pending = concurrent.begin()
    local.clear()
    assert not concurrent.finish(pending, b"late frame")
    assert concurrent.read() is None
