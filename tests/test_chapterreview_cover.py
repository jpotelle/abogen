"""Covers are independent of the review's text, navigation and speech decisions."""

import base64
import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pytest

from abogen.text_extractor import extract_from_path
from tools import ChapterReview as cr

ROOT = Path(__file__).parents[1]
PNG = (ROOT / "abogen/assets/icon.png").read_bytes()
JPEG = (ROOT / "demo/bg.jpg").read_bytes()


def edition(version, shared=False):
    """A Calibre-style SVG title page. The story may reuse the same picture."""
    files = {}
    source = cr.txt_book(b"CHAPTER I\nAn opening.\nMore text.", "The Crossing", "lines")
    with ZipFile(BytesIO(source)) as z:
        for name in z.namelist():
            if name != "mimetype":
                files[name] = z.read(name)
    opf = files["EPUB/book.opf"].decode().replace('version="3.0"', f'version="{version}"')
    prop = ' properties="cover-image"' if version == "3.0" else ""
    opf = opf.replace("</metadata>", '<meta name="cover" content="old"/></metadata>')
    opf = opf.replace("<manifest>", '<manifest><item id="old" href="art/cover.png" '
                      f'media-type="image/png"{prop}/><item id="start" href="titlepage.xhtml" '
                      'media-type="application/xhtml+xml"/>')
    opf = opf.replace("<spine>", '<spine><itemref idref="start"/>')
    opf = opf.replace("</package>", '<guide><reference type="cover" title="Cover" '
                      'href="titlepage.xhtml"/></guide></package>')
    files["EPUB/book.opf"] = opf.encode()
    files["EPUB/art/cover.png"] = PNG
    files["EPUB/titlepage.xhtml"] = cr.xhtml("Cover", """
        <svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
             viewBox="0 0 600 900"><image xlink:href="art/cover.png" width="600" height="900"/></svg>""")
    if shared:
        files["EPUB/book.xhtml"] = files["EPUB/book.xhtml"].replace(
            b"</body>", b'<div><img src="art/cover.png" alt="Also used here"/></div></body>')
    return cr.pack(files)


@pytest.mark.parametrize("version", ["2.0", "3.0"])
@pytest.mark.parametrize("shared", [True, False])
def test_replace_svg_cover_and_import_into_abogen(tmp_path, version, shared):
    source = edition(version, shared)
    book = cr.Book(source)
    assert book.cover_path == "EPUB/art/cover.png"
    book.apply_edits({"1": {"text": "Edited opening."}})
    result = book.export({0: ("Chapter", "", True)}, ranges=[[2, 2]], cover=JPEG)
    updated = cr.Book(result)
    assert updated.lines == book.lines
    assert updated.embedded_ranges == [[2, 2]]
    assert updated.title == "The Crossing"
    assert updated.cover_page == "EPUB/titlepage.xhtml"
    assert len(updated.covers) == 1
    assert len(cr.tags(updated.spine, "itemref")) == 2
    new_path = updated.cover_path
    assert new_path.endswith(".jpg")
    with ZipFile(BytesIO(result)) as archive:
        assert archive.read(new_path) == JPEG
        assert ("EPUB/art/cover.png" in archive.namelist()) == shared
        if shared:
            assert archive.read("EPUB/art/cover.png") == PNG
            assert b'art/cover.png' in archive.read("EPUB/book.xhtml")
        image = cr.first(updated.docs[updated.cover_page], "image")
        assert cr.local(updated.cover_page, image.getAttribute("xlink:href")) == new_path
    path = tmp_path / "replaced.epub"
    path.write_bytes(result)
    extracted = extract_from_path(path)
    assert (extracted.cover_image, extracted.cover_mime) == (JPEG, "image/jpeg")
    assert "Edited opening." in extracted.combined_text
    assert "More text." not in extracted.combined_text
    assert cr.Book(source).cover_path == "EPUB/art/cover.png"


def test_add_cover_to_text_then_replace_and_keep_spine_and_contents(tmp_path):
    source = cr.txt_book(b"Chapter One\nA story.\nEnd.", "Short", "lines")
    first = cr.Book(source).export({0: ("Chapter", "", True)}, txt=True, cover=PNG, ranges=[[2, 2]])
    book = cr.Book(first)
    assert book.flat_review and book.cover_page
    assert len(cr.tags(book.spine, "itemref")) == 2
    assert book.lines == ["Chapter One", "A story.", "End."]
    assert book.source_contents()[0]["index"] == 0
    updated = cr.Book(book.export({}, preserve=True, cover=JPEG))
    assert updated.embedded_ranges == [[2, 2]]
    assert updated.lines == book.lines
    assert updated.source_contents() == book.source_contents()
    assert updated.cover_page == book.cover_page
    assert len(cr.tags(updated.spine, "itemref")) == 2
    assert book.cover_path not in updated.names
    assert len([i for i in cr.tags(updated.man, "item") if "cover-image" in i.getAttribute("properties")]) == 1
    path = tmp_path / "added.epub"
    path.write_bytes(updated.raw)
    assert extract_from_path(path).cover_image == JPEG


def test_no_change_preserves_art_and_invalid_pictures_are_refused():
    book = cr.Book(edition("3.0"))
    result = cr.Book(book.export({}))
    assert result.cover_path == book.cover_path
    with ZipFile(BytesIO(result.raw)) as archive:
        assert archive.read(book.cover_path) == PNG
    for bad in (b"", b"<svg/>", PNG[:32], JPEG[:30], b"x" * (cr.MAX_COVER + 1)):
        with pytest.raises(ValueError):
            cr.Book(book.raw).export({}, cover=bad)


def test_cover_saved_once_conflict_checked_and_restorable(tmp_path):
    key = "a" * 64
    store = cr.ReviewStore(tmp_path)
    state = dict(choices={}, edits={}, active=0, zoom=20, raw=False, filter="book")
    payload = dict(state=state, revision="")
    # Reviews from before cover support have no cover key.
    payload["revision"] = store.save(key, "book.txt", 2, {}, payload)
    digest = hashlib.sha256(JPEG).hexdigest()
    state["cover"] = digest
    payload["coverData"] = base64.b64encode(JPEG).decode()
    revision = store.save(key, "book.txt", 2, {}, payload)
    assert revision
    del payload["coverData"]
    assert store.save(key, "book.txt", 2, {}, payload) is None
    assert store.read_cover(key, digest) == cr.image_url(JPEG, "image/jpeg")
    payload["revision"] = revision
    state["active"] = 1
    payload["revision"] = store.save(key, "book.txt", 2, {}, payload)
    assert store.load(key, 2, {}) == (state, payload["revision"])
    assert store.cover_path(key, digest).read_bytes() == JPEG
    state["cover"] = ""
    assert store.save(key, "book.txt", 2, {}, payload)
    assert not store.cover_path(key, digest).exists()
