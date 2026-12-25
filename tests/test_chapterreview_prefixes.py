"""ChapterReview numbering, with and without existing EPUB navigation."""
from io import BytesIO
import json
import shutil
import subprocess
from zipfile import ZipFile

import pytest
from ebooklib import epub

from tools import ChapterReview as cr


def book_with_numbers(tmp_path, navigation):
    book = epub.EpubBook()
    book.set_identifier("test")
    book.set_language("en")
    book.set_title("The Crossing")
    chapter = epub.EpubHtml(title="Book", file_name="book.xhtml", lang="en")
    chapter.content = """<html><body>
      <h1 id="one"><em>I</em></h1><p>Old text.</p>
      <h2 id="two">2</h2><p>I saw the sea.</p>
      <h3 id="three">Three</h3><p>Rain fell.</p>
      <h4 id="four">Fourth</h4><p>The end.</p>
      <p># 5</p><p role="doc-pagebreak">125</p><h5 id="part">V</h5>
      <h6 id="six">CHAPTER VI</h6>
    </body></html>"""
    book.add_item(chapter)
    book.spine = [chapter]
    if navigation:
        book.add_item(epub.EpubNav())
        book.add_item(epub.EpubNcx())
        targets = [("one", "I"), ("two", "2"), ("three", "Chapter III"),
                   ("four", "Fourth"), ("part", "Part V"), ("six", "Chapter VI")]
        book.toc = [epub.Link("book.xhtml#" + (key if navigation == "valid" else "bad"), title, key)
                    for key, title in targets]
    path = tmp_path / "source.epub"
    epub.write_epub(str(path), book)
    return cr.Book(path.read_bytes())


def test_prefix_existing_destinations_preserves_edits_ranges_and_markup(tmp_path):
    book = book_with_numbers(tmp_path, "valid")
    flags, contents, numbered = book.chapter_suggestions()
    assert [i for i, confirmed in numbered.items() if confirmed] == [0, 2, 4, 6]
    assert not {8, 9, 10}.intersection(flags)
    edits = {str(i): {"text": "CHAPTER " + book.lines[i], "autoChapter": True}
             for i in numbered if numbered[i]}
    edits["1"] = {"text": "Already corrected."}
    book.apply_edits(edits)
    raw = book.export({}, preserve=True, ranges=[[3, 3]])
    output = cr.Book(raw)
    assert output.lines[:7] == ["CHAPTER I", "Already corrected.", "CHAPTER 2",
                               "I saw the sea.", "CHAPTER Three", "Rain fell.", "CHAPTER Fourth"]
    assert output.lines[8:] == ["# 5", "125", "V", "CHAPTER VI"]
    assert output.embedded_ranges == [[3, 3]]
    assert not any(output.chapter_suggestions()[2].values())
    assert [e["index"] for e in output.source_contents()] == [e["index"] for e in contents]
    for path, entries in output._contents_documents():
        assert [e["title"] for e, label in entries] == [
            "CHAPTER I", "CHAPTER 2", "Chapter III", "CHAPTER Fourth", "Part V", "Chapter VI"]
    with ZipFile(BytesIO(raw)) as archive:
        assert b"<em>CHAPTER I</em>" in archive.read("EPUB/book.xhtml")


@pytest.mark.parametrize("navigation", [None, "broken"])
def test_no_usable_toc_ranks_candidates_without_applying_edits(tmp_path, navigation):
    book = book_with_numbers(tmp_path, navigation)
    flags, contents, numbered = book.chapter_suggestions()
    assert not contents and not any(numbered.values())
    assert "file start" in flags[0][1]
    assert "H4 heading" in flags[6][1] and "sequence" in flags[6][1]
    assert 8 not in flags and 9 not in flags
    assert book.lines[0] == "I"


def test_txt_marker_printed_contents_and_sequence_evidence():
    lines = ["# 7", "Contents", "I", "II", "III", "IV", "The opening.",
             "Twenty-one", "A paragraph.", "Twenty-second", "The end."]
    book = cr.Book(cr.txt_book("\n".join(lines).encode(), "Test", "lines"))
    flags, _, numbered = book.chapter_suggestions(txt=True)
    assert flags[0][0] == "Chapter" and 0 not in cr.suggest(lines, txt=False)
    assert "possible contents list" in flags[3][1]
    assert "numbering sequence" in flags[9][1]
    assert not any(numbered.values())
    assert cr.chapter_value("Ⅳ") == cr.chapter_value("Four") == 4
    assert cr.chapter_value("I went home.") is None
    assert cr.chapter_value("IIII") is None


@pytest.mark.skipif(not shutil.which("node"), reason="Node is used only to test the embedded JavaScript")
def test_saved_choices_and_individual_prefix_reversions(tmp_path):
    book = book_with_numbers(tmp_path, "valid")
    flags, _, numbered = book.chapter_suggestions()
    # Run the actual edit functions with just the rendering callbacks stubbed.
    script = cr.PAGE[cr.PAGE.index("function recordChange("):cr.PAGE.index("function saveCorrection(")]
    result = subprocess.run(["node", "-e", """
        const {original,flags,numbered}=JSON.parse(require('fs').readFileSync(0,'utf8'));
        const book={txt:false,numbered},choices={4:{state:'no',kind:'Chapter'}};
        const edits={1:{text:'My correction'},2:{text:'Manually renamed'}};
        const baseEdits={...edits},wordVotes={},lines=original.slice();
        const revertedPrefixes=new Set();
        let editHistory=[];
        function renderWords(i){if(baseEdits[i])edits[i]=baseEdits[i];else delete edits[i]}
        function updateFilters(){} function refresh(){} function persist(){}
        function allowed(){return true} function $(){return {value:''}}
    """ + script + """
        function scan(){original.forEach((_,i)=>{if(prefixCandidate(i))syncChapterPrefix(i)})}
        scan();
        const first=editHistory.map(([i])=>i);
        applyChange(0,null);
        scan();
        choices[4]={state:'yes',kind:'Chapter'};
        syncChapterPrefix(4);
        choices[6]={state:'yes',kind:'Part'};
        syncChapterPrefix(6);
        book.txt=true;
        flags[8]=['Chapter'];
        syncChapterPrefix(8);
        console.log(JSON.stringify({first,edits,reverted:[...revertedPrefixes]}));
    """], input=json.dumps(dict(original=book.lines, flags=flags, numbered=numbered)),
        text=True, capture_output=True, check=True)
    state = json.loads(result.stdout)
    assert state["first"] == [0, 6]
    assert state["reverted"] == [0]
    assert {i: e["text"] for i, e in state["edits"].items()} == {
        "1": "My correction", "2": "Manually renamed", "4": "CHAPTER Three", "8": "CHAPTER 5",
    }
