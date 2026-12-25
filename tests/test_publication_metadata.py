"""Publication metadata from ChapterReview through the Abogen upload and EPUB writer."""
from io import BytesIO
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from abogen.application.conversion_config import ChapterChunkConfig, Epub3ExportConfig
from abogen.application.conversion_planner import build_conversion_plan
from abogen.application.conversion_request import ConversionRequest
from abogen.application.conversion_result import ConversionResult
from abogen.application.conversion_service import _finalize
from abogen.chunking import build_chunks_for_chapters
from abogen.domain.epub_metadata import Publication
from abogen.domain.metadata_helpers import normalize_metadata_map
from abogen.webui.app import create_app
from tools import ChapterReview as cr


def source(extra="", version="3.0"):
    raw = cr.txt_book(b"Contents\nVolume IV\nChapter I\nStory.", "Original", "lines")
    with ZipFile(BytesIO(raw)) as z:
        files = {n: z.read(n) for n in z.namelist() if n != "mimetype"}
    opf = files["EPUB/book.opf"].decode().replace('version="3.0"', f'version="{version}"')
    opf = opf.replace("<metadata ", '<metadata xmlns:opf="http://www.idpf.org/2007/opf" ')
    opf = opf.replace("</metadata>", extra + "</metadata>")
    files["EPUB/book.opf"] = opf.encode()
    return cr.pack(files)


def upload(tmp_path, raw, **changes):
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key", "OUTPUT_FOLDER": str(tmp_path),
                      "UPLOAD_FOLDER": str(tmp_path / "uploads")})
    form = {f"meta_{k}": "" for k in ("title", "subtitle", "author", "description", "publisher", "series", "series_index")}
    form.update(source_file=(BytesIO(raw), "unrelated.epub"), generate_epub3="true", **changes)
    with app.test_client() as client:
        response = client.post("/wizard/upload?format=json", data=form)
        assert response.status_code == 200, response.get_data(as_text=True)[:300]
        return app.extensions["conversion_service"].get_pending_job(response.get_json()["pending_id"])


def export(tmp_path, draft):
    payload = draft.chapters
    chunks = build_chunks_for_chapters([c for c in payload if c["enabled"]], level="paragraph")
    request = ConversionRequest(
        source_path=draft.stored_path, voice="af_heart", read_closing_outro=False, output_format="opus",
        metadata_tags=normalize_metadata_map(draft.metadata_tags),
        epub3_export=Epub3ExportConfig(book_id="new-recording"),
        chapter_chunk=ChapterChunkConfig(chapter_overrides=payload, chunks=chunks, chunk_level="paragraph"),
    )
    plan = build_conversion_plan(request)
    audio = tmp_path / "sample.opus"
    audio.write_bytes(b"placeholder")
    result = ConversionResult(
        audio_path=audio, metadata=plan.metadata,
        chunk_markers=[dict(c, start=i, end=i + 1) for i, c in enumerate(request.chapter_chunk.chunks)],
    )
    _finalize(request, result, plan, Mock())
    with ZipFile(result.epub_path) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        assert opf.find("{*}metadata/{*}identifier").text == "new-recording"
        ids = [e.get("id") for e in opf.iter() if e.get("id")]
        assert len(ids) == len(set(ids))
        assert all(e.get("refines")[1:] in ids for e in opf.iter() if e.get("refines"))
        assert len(opf.findall(".//{*}meta[@property='dcterms:modified']")) == 1
        assert b"stale" not in z.read("OEBPS/content.opf")
        return opf.find("{*}metadata")


def test_text_marks_to_review_to_abogen(tmp_path):
    lines = ["Roses & Rain", "The Return", "By Doe, Jane", "By A. Writer", "Publisher: A & B",
             "Publication date: 2001-02-03", "Copyright 2001", "ISBN 978-0-306-40615-7",
             "Series: Seasons", "Volume 1.2", "Edition: Revised", "CHAPTER I", "The story."]
    kinds = ["Book title", "Book subtitle", "Author", "Author", "Publisher", "Publication date",
             "Copyright", "ISBN", "Series", "Volume", "Edition", "Chapter"]
    book = cr.Book(cr.txt_book("\n".join(lines).encode(), "filename", "lines"))
    raw = book.export({i: (k, "", True) for i, k in enumerate(kinds)}, txt=True)
    draft = upload(tmp_path, raw)
    assert draft.metadata_tags["author"] == "Doe, Jane; A. Writer"
    assert draft.metadata_tags["series_index"] == "1.2"
    meta = export(tmp_path, draft)
    assert [n.text for n in meta.findall("{*}title")] == ["Roses & Rain", "The Return"]
    assert [n.text for n in meta.findall("{*}creator")] == ["Doe, Jane", "A. Writer"]
    assert meta.findtext("{*}publisher") == "A & B"
    assert meta.findtext("{*}rights") == "Copyright 2001"
    assert meta.findtext("{*}date") == "2001-02-03"
    assert "urn:isbn:9780306406157" in [n.text for n in meta.findall("{*}identifier")]
    assert meta.findtext("{*}meta[@property='schema:bookEdition']") == "Revised"
    assert meta.findtext("{*}meta[@property='belongs-to-collection']") == "Seasons"
    assert meta.findtext("{*}meta[@property='group-position']") == "1.2"


@pytest.mark.parametrize("override", [False, True])
def test_legacy_book_and_user_edits(tmp_path, override):
    raw = source("""
        <dc:creator opf:role="aut" opf:file-as="Smith, Pat">Pat Smith</dc:creator>
        <dc:publisher>Original Press</dc:publisher><dc:date>1999-04-06</dc:date>
        <dc:description>Original synopsis</dc:description>
        <dc:subject>Fantasy</dc:subject><dc:subject>Adventure</dc:subject>
        <dc:contributor opf:role="trl">Translator</dc:contributor>
        <dc:contributor opf:role="nrt">stale narrator</dc:contributor>
        <meta name="calibre:series" content="Original Series"/>
        <meta name="calibre:series_index" content="1.2"/>
        <dc:identifier opf:scheme="MOBI-ASIN">B000TEST01</dc:identifier>
    """, "2.0")
    cleaned, _ = cr.prepare_epub(BytesIO(raw))
    book = cr.Book(cleaned)
    reviewed = book.export({0: ("Book title", "", True), 1: ("Volume", "", True),
                            2: ("Chapter", "", False)})
    assert b"stale" not in cr.Book(reviewed).meta.toxml().encode()
    changes = dict(meta_title="New Title", meta_author="Writer, New", meta_publisher="New Press",
                   meta_series="New Series", meta_series_index="3", meta_description="New synopsis")
    draft = upload(tmp_path, reviewed, **(changes if override else {}))
    if not override:
        # Older saved jobs lost these fields before conversion.
        draft.metadata_tags.pop("title")
        draft.metadata_tags.pop("publisher")
    meta = export(tmp_path, draft)
    assert meta.findtext("{*}title") == ("New Title" if override else "Original")
    assert meta.findtext("{*}publisher") == ("New Press" if override else "Original Press")
    assert meta.findtext("{*}description") == ("New synopsis" if override else "Original synopsis")
    assert [n.text for n in meta.findall("{*}creator")] == (["Writer, New"] if override else ["Pat Smith"])
    assert meta.findtext("{*}meta[@property='file-as']") == (None if override else "Smith, Pat")
    assert meta.findtext("{*}meta[@property='belongs-to-collection']") == ("New Series" if override else "Original Series")
    assert meta.findtext("{*}meta[@property='group-position']") == ("3" if override else "1.2")
    assert meta.findtext("{*}date") == "1999-04-06"
    assert [e.text for e in meta.findall("{*}subject")] == ["Fantasy", "Adventure"]
    assert [e.text for e in meta.findall("{*}contributor")] == ["Translator"]
    assert "B000TEST01" in [e.text for e in meta.findall("{*}identifier")]


def test_epub3_refinements_and_empty_fields(tmp_path):
    raw = source("""
        <dc:publisher/>
        <dc:title id="sub">Subtitle</dc:title><meta refines="#sub" property="title-type">subtitle</meta>
        <dc:title id="main">Main Title</dc:title><meta refines="#main" property="title-type">main</meta>
        <meta property="belongs-to-collection" id="series">Existing</meta>
        <meta refines="#series" property="collection-type">series</meta>
        <dc:creator id="author">Writer</dc:creator>
        <meta refines="#author" property="role">aut</meta>
        <meta refines="#author" property="role">nrt</meta>
        <meta property="media:duration">stale</meta>
    """)
    book = cr.Book(cr.prepare_epub(BytesIO(raw))[0])
    assert book.title == "Main Title"
    reviewed = book.export({0: ("Publisher", "", True), 1: ("Volume", "", True)})
    assert cr.publication_fields(cr.Book(reviewed).meta)["Volume"] == ["4"]
    draft = upload(tmp_path, reviewed)
    assert draft.metadata_tags["title"] == "Main Title"
    meta = export(tmp_path, draft)
    assert meta.findtext("{*}title") == "Main Title"
    assert meta.findtext("{*}publisher") == "Contents"
    assert [e.text for e in meta.findall("{*}meta[@property='role']")] == ["aut"]
    assert meta.findtext("{*}meta[@property='group-position']") == "4"
    assert Publication.from_metadata(meta).tags()["subtitle"] == "Subtitle"


def test_replacing_book_discards_prefilled_metadata_only(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test-key", "OUTPUT_FOLDER": str(tmp_path),
                      "UPLOAD_FOLDER": str(tmp_path / "uploads")})
    with app.test_client() as client:
        def submit(raw, **fields):
            data = {"source_file": (BytesIO(raw), "book.epub"), **fields}
            response = client.post("/wizard/upload?format=json", data=data)
            assert response.status_code == 200
            return app.extensions["conversion_service"].get_pending_job(response.get_json()["pending_id"])

        original = submit(source(), meta_title="Old", meta_author="A.", meta_publisher="First")
        replacement = submit(source("<dc:creator>B.</dc:creator>"), pending_id=original.id,
                             meta_title="Old", meta_author="A.", meta_publisher="Changed")
        assert replacement.metadata_tags["title"] == "Original"
        assert replacement.metadata_tags["author"] == "B."
        assert replacement.metadata_tags["publisher"] == "Changed"
