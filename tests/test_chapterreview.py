"""The spoken version may omit material that stays visible and navigable."""

from pathlib import Path
from unittest.mock import Mock
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest
from ebooklib import epub

from abogen.application.chapter_selection import build_chapter_payload
from abogen.application.conversion_config import ChapterChunkConfig, Epub3ExportConfig
from abogen.application.conversion_executor import _prepare_chapter
from abogen.application.conversion_planner import build_conversion_plan
from abogen.application.conversion_request import ConversionRequest
from abogen.chunking import build_chunks_for_chapters
from abogen.domain.normalization import TTSContext
from abogen.epub3.exporter import build_epub3_package
from abogen.text_extractor import extract_from_path, reviewed_chapters


def _source(path):
    book = epub.EpubBook()
    book.set_identifier("sample")
    book.set_language("en")
    book.set_title("Road")
    chapter = epub.EpubHtml(title="Road", file_name="book.xhtml", lang="en")
    chapter.content = """<html><body>
      <h1 data-cr-toc="Dedication" data-cr-silent="1">Dedication</h1>
      <p data-cr-silent="1">For my dog.</p>
      <h1 data-cr-toc="CHAPTER 1">CHAPTER 1</h1>
      <p>The road was empty. We went on.</p>
      <p data-cr-silent="1">* * *</p>
      <p>Rain fell.</p>
      <h1 data-cr-toc="CHAPTER 2" data-cr-silent="1">CHAPTER 2</h1>
      <p>Sunrise.</p>
      <h1 data-cr-toc="Index" data-cr-silent="1">Index</h1>
      <p data-cr-silent="1">Road, 1</p>
    </body></html>"""
    book.add_item(chapter)
    book.add_item(epub.EpubNav())
    book.spine = [chapter]
    book.toc = [chapter]
    epub.write_epub(str(path), book)
    with ZipFile(path) as archive:
        files = [(n, archive.read(n)) for n in archive.namelist()]
    with ZipFile(path, "w") as archive:
        for name, data in files:
            if name == "EPUB/book.xhtml":
                data = data.replace(b"<body>", b'<body data-chapter-review="1">')
            archive.writestr(name, data)


@pytest.mark.parametrize("level", ["paragraph", "sentence", None])
def test_reviewed_book_keeps_silent_sections_in_print_only(tmp_path: Path, level):
    path = tmp_path / "review.epub"
    _source(path)
    extraction = extract_from_path(path)
    chapters = build_chapter_payload(extraction.chapters)
    assert len(chapters) == 2 and all(c["enabled"] for c in chapters)
    request = ConversionRequest(
        source_path=path,
        original_filename=path.name,
        read_title_intro=True,
        epub3_export=Epub3ExportConfig(book_id="review"),
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=chapters,
            chunks=build_chunks_for_chapters(chapters, level=level),
            chunk_level=level,
        )
        if level
        else None,
    )
    plan = build_conversion_plan(request)
    assert not plan.intro
    spoken = []
    for c in plan.chapters:
        work = _prepare_chapter(c, c.index, request, Mock(), Mock(), Mock(), TTSContext(), False)
        assert work.heading is None
        spoken.extend(job.text for job in work.jobs())
    assert (
        " ".join(" ".join(spoken).split())
        == "CHAPTER one. The road was empty. We went on. Rain fell. Sunrise."
    )

    audio = tmp_path / "sound.opus"
    audio.write_bytes(b"audio")
    chunks = request.chapter_chunk.chunks
    result = build_epub3_package(
        output_path=tmp_path / "output.epub",
        book_id="review",
        extraction=plan.extraction,
        metadata_tags={},
        chapter_markers=[],
        chunks=chunks,
        audio_path=audio,
        chunk_markers=[dict(chunk, start=i, end=i + 1) for i, chunk in enumerate(chunks)],
    )
    with ZipFile(result) as archive:
        nav = ET.fromstring(archive.read("OEBPS/nav.xhtml"))
        links = {a.text: a.get("href") for a in nav.findall(".//{*}a")}
        assert list(links) == ["Dedication", "CHAPTER 1", "CHAPTER 2", "Index"]
        for title, link in links.items():
            file, anchor = link.split("#")
            doc = ET.fromstring(archive.read("OEBPS/" + file))
            assert "".join(doc.find(f".//*[@id='{anchor}']").itertext()).strip() == title
        for i, silent in [
            (1, ["Dedication", "For my dog.", "* * *"]),
            (2, ["CHAPTER 2", "Index", "Road, 1"]),
        ]:
            name = f"chapter_{i:04d}"
            doc = ET.fromstring(archive.read(f"OEBPS/text/{name}.xhtml"))
            smil = ET.fromstring(archive.read(f"OEBPS/smil/{name}.smil"))
            assert [n.text for n in doc.findall(".//*[@class='review-silent']")] == silent
            for node in smil.findall(".//{*}text"):
                anchor = node.get("src").split("#")[1]
                assert doc.find(f".//*[@id='{anchor}']").get("class") == "chunk"


def test_all_silent_does_not_fall_back_to_reading_everything(tmp_path):
    path = tmp_path / "silent.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr(
            "EPUB/book.xhtml",
            '<html xmlns="http://www.w3.org/1999/xhtml">'
            '<body data-chapter-review="1"><p data-cr-silent="1">Private.</p></body></html>',
        )
    with pytest.raises(ValueError, match="No narrated paragraphs"):
        reviewed_chapters(path)


@pytest.mark.parametrize("level", ["paragraph", "sentence"])
@pytest.mark.parametrize("txt", [False, True], ids=["epub-index", "txt-inline"])
def test_review_ranges_override_stale_speech_chunks(tmp_path, txt, level):
    from tools import ChapterReview as cr

    path = tmp_path / "reviewed.epub"
    book = cr.Book(cr.txt_book(b"Read.\nSkip.\nSkip too.\nLast.", "Test", "lines"))
    path.write_bytes(book.export({}, txt=txt, ranges=[[1, 1], [1, 2]]))
    chapters = build_chapter_payload(extract_from_path(path).chapters, source_name=path.name)
    assert [c["review_silent"] for c in chapters] == [2]
    assert chapters[0]["text"].split() == ["Read.", "Last."]

    chapters[0]["text"] = "Read.\n\nSkip.\n\nSkip too.\n\nLast."
    stale = build_chunks_for_chapters(chapters, level=level)
    stale[0].update(speaker_label="Narrator", normalized_text="Skip.")
    request = ConversionRequest(
        source_path=path,
        epub3_export=Epub3ExportConfig(book_id="review"),
        chapter_chunk=ChapterChunkConfig(
            chapter_overrides=chapters, chunks=stale, chunk_level=level,
        ),
    )
    plan = build_conversion_plan(request)
    chunks = request.chapter_chunk.chunks
    assert [c["text"] for c in chunks] == ["Read.", "Last."]
    assert chunks[0]["speaker_label"] == "Narrator"
    work = _prepare_chapter(plan.chapters[0], 1, request, Mock(), Mock(), Mock(), TTSContext(), False)
    assert [job.text for job in work.jobs()] == ["Read.", "Last."]


def test_unreadable_epub_does_not_use_cached_narration(tmp_path):
    path = tmp_path / "broken.epub"
    path.write_bytes(b"invalid")
    request = ConversionRequest(
        source_path=path,
        chapter_chunk=ChapterChunkConfig(chapter_overrides=[{"title": "Old", "text": "Stale."}]),
    )
    with pytest.raises(ValueError, match="Cannot verify the source EPUB"):
        build_conversion_plan(request)


def test_changed_text_invalidates_epub_silence_index(tmp_path):
    from tools import ChapterReview as cr

    path = tmp_path / "indexed.epub"
    book = cr.Book(cr.txt_book(b"Read.\nSkip.", "Test", "lines"))
    path.write_bytes(book.export({}, ranges=[[1, 1]]))
    assert reviewed_chapters(path)[0].text == "Read."
    changed = tmp_path / "changed.epub"
    with ZipFile(path) as src, ZipFile(changed, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename.endswith(".xhtml"):
                data = data.replace(b"Read.", b"Edit.")
            dst.writestr(item, data)
    with pytest.raises(ValueError, match="Silence index does not match"):
        reviewed_chapters(changed)
