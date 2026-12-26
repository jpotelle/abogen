#!/usr/bin/env python3
"""Chapter Review: local EPUB / TXT chapter marking. Python 3.10+, standard library.

Run: python ChapterReview.py
Choose Firefox or Chrome on startup. Use --browser firefox or --browser chrome
to skip the prompt. Progress and preferences stay in the local ChapterReview
data folder. Reopen the identical book in either browser to resume.
Open book resumes a review. Open without saved edits starts a temporary
review with the usual automatic corrections. Export a copy to keep changes.
Accept or dismiss suggestions. Switch between
Review and Raw text with R. Scroll freely or click a paragraph to select it.
Double-click a paragraph in Raw text to correct it. Opening graphics appear
in both views. In the editor, select the graphic and press Delete or Backspace,
or type a replacement letter. Ctrl+Z undoes the edit. Only the exported
copy changes. Shared images are retained wherever they are still in use.
In TXT, # on chapter suggestions expands to CHAPTER. Standalone chapter
numbers get a CHAPTER prefix at matching EPUB contents links or when you
approve them as chapters. The number keeps its original spelling. TXT and EPUB
imports replace \\! with !. Each correction can be undone in Raw text. Use the
Edited paragraphs list to view the originals or revert a paragraph.
Reopening a book restores approved and denied contractions without rescoring
them. Only undecided, eligible contractions get a second grammar check with
spaCy when the English model is available. Chapter Review looks for Abogen
and then tries the current Python environment. Book → Review status shows the result.
No Abogen server, internet connection or additional setup is required.
Automatic contractions are applied unless denied. Possible contractions
are previewed in context and applied only when approved. In either list,
Y approves, N denies and U clears the selected contraction decision.
EPUB export removes narration and related metadata. If no headings are
approved, existing EPUB navigation is retained. By default, EPUB sources
keep their contents and styling. TXT sources use English and support
paragraph-level narration choices for the ChapterReview build of Abogen.
Use Silent at any paragraph in Review or Raw text. Silence to end includes the
selected paragraph. Uncheck Silent to remove just one paragraph from all manual
ranges. Undo silence restores the last change. Add section adds an EPUB contents
link without changing the text. File starts without links are navigation aids only.
Use Silence ranges to silence any inclusive paragraph intervals for TXT or EPUB.
Mark the first and last paragraph while reading or type their numbers. Manual
ranges override narration decisions and cross headings. They are independent
of the older TXT mark defaults. EPUB sources need the Abogen range importer.
Use Contents to jump to original EPUB destinations or approved contents marks.
Switching panes keeps the selected paragraph. Return to results restores a previous list.
Use E to edit the selection. TXT files offer a paragraph preview before opening.
EPUB export automatically fills missing metadata from approved marks.
Cover (Shift+C) previews the book cover and lets you add or replace it with
a JPEG or PNG. Restore the original at any time. Only EPUB exports include
the image. Saved reviews keep their selected cover in Reviews/Covers.
Press ? in the reading workspace for all shortcuts. The strip below the text
shows actions for the current selection. M opens or closes marking controls.
Use B and F to select a silence range, or Esc to cancel the start.
Ctrl+C stops the app.
EPUB suggestions also use contents links, heading tags and file boundaries.
"""

from __future__ import annotations

import argparse
import base64
import bisect
import difflib
import hashlib
import html.entities
import io
import itertools
import json
import os
import posixpath
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.dom import Node, minidom
from xml.parsers.expat import ExpatError
from xml.sax.saxutils import escape

XHTML = "http://www.w3.org/1999/xhtml"
OPS = "http://www.idpf.org/2007/ops"
NCX = "http://www.daisy.org/z3986/2005/ncx/"
MIME = b"application/epub+zip"
# Both the UI and export use this single set of defaults.
GROUPS = {
    "Book identification": ["Book title", "Book subtitle", "Author", "Series", "Volume"],
    "Publication": ["Publisher", "Copyright", "ISBN", "Edition", "Publication date"],
    "Front matter": ["Dedication", "Epigraph", "Acknowledgments", "Foreword", "Preface",
                     "Introduction", "Author's note", "Front matter"],
    "Navigation": ["Table of contents", "List of illustrations", "List of tables"],
    "Main content": ["Prologue", "Part", "Chapter", "Subtitle", "Section", "Subsection",
                     "Interlude", "Scene break", "Epilogue"],
    "Special content": ["Block quotation", "Poetry", "Letter", "Illustration caption", "Footnote", "Body text"],
    "Back matter": ["Afterword", "Appendix", "Glossary", "Bibliography", "Index", "Endnotes",
                    "About the author", "Colophon", "Back matter"],
}
KINDS = tuple(k for group in GROUPS.values() for k in group)
IDENTITY = set(GROUPS["Book identification"] + GROUPS["Publication"])
NO_VOICE = set(GROUPS["Publication"] + GROUPS["Navigation"] + ["Dedication", "Scene break", "Index"])
HEADINGS = set(GROUPS["Front matter"] + GROUPS["Back matter"] + GROUPS["Navigation"] +
               ["Prologue", "Part", "Chapter", "Section", "Subsection", "Interlude", "Epilogue"]) - {"Epigraph"}
DEFAULTS = {k: dict(toc=k in HEADINGS and k not in GROUPS["Navigation"], speak=k not in NO_VOICE)
            for k in KINDS}
STYLES = {
    "Book title": "text-align:center; font-size:1.8em; font-weight:bold",
    "Book subtitle": "text-align:center; font-size:1.2em; font-style:italic",
    "Subtitle": "text-align:center; font-style:italic; display:block",
    "Author": "text-align:center; font-size:1.15em",
    "Epigraph": "font-style:italic; margin:1em 2em",
    "Scene break": "text-align:center; margin:1em 0; display:block",
    "Block quotation": "margin:1em 2em",
    "Poetry": "white-space:pre-wrap; margin-left:2em",
    "Letter": "margin:1em 2em",
    "Illustration caption": "text-align:center; font-style:italic",
    "Footnote": "font-size:0.9em",
}
for _kind in IDENTITY:
    STYLES.setdefault(_kind, "text-align:center")

MAX_BOOK = 128 * 1024**2
MAX_EPUB = 8 * 1024**3
MAX_XML = 32 * 1024**2
MAX_COVER = 16 * 1024**2


def clean(s):
    return " ".join(s.split())


def canonical(s):
    return clean(unicodedata.normalize("NFKC", s).replace("\xad", "")).casefold()


units = "one two three four five six seven eight nine".split()
teens = "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
tens = "twenty thirty forty fifty sixty seventy eighty ninety".split()
numbers = {name: n for n, name in enumerate(["zero", *units, *teens])}
for n, ten in enumerate(tens, 2):
    numbers[ten] = n * 10
    numbers.update({ten + " " + unit: n * 10 + i for i, unit in enumerate(units, 1)})
numbers["one hundred"] = 100
ordinal_units = "first second third fourth fifth sixth seventh eighth ninth".split()
ordinal_teens = "tenth eleventh twelfth thirteenth fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth".split()
ordinals = {word: n for n, word in enumerate(ordinal_units + ordinal_teens, 1)}
for n, ten in enumerate(tens, 2):
    ordinals[ten[:-1] + "ieth"] = n * 10
    ordinals.update({ten + " " + unit: n * 10 + i for i, unit in enumerate(ordinal_units, 1)})
roman_values = dict(i=1, v=5, x=10, l=50, c=100, d=500, m=1000)
romans = re.compile(r"(?=[mdclxvi])m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})$")
front = r"prolog(?:ue)?|preface|foreword|introduction|dedication|epigraph|preamble|prelude|opening|dramatis personae|cast of characters|copyright|acknowledg(?:e)?ments?|(?:author|editor|translator|publisher)[’']?s note|note (?:to|from) the (?:reader|author)"
back = r"epilog(?:ue)?|afterword|coda|postscript|conclusion|endnotes|notes|bibliography|glossary|index|appendi(?:x|ces)|about the author|further reading|the end|colophon|references"


def number(s):
    s = re.sub(r"[-‐‑–]", " ", s.strip(" .:()[]~*—–-"))
    s = re.sub(r"^the ", "", clean(s))
    return bool(
        re.fullmatch(r"\d{1,4}[a-z]?", s) or romans.fullmatch(s) or s in numbers or s in ordinals
        or s in ("last", "final")
    )


def chapter_value(text):
    """Compare chapter numbers across notation without rewriting their spelling."""
    s = canonical(text).strip(" .:()[]")
    if re.fullmatch(r"\d{1,4}", s):
        return int(s)
    if romans.fullmatch(s):
        total = previous = 0
        for letter in reversed(s):
            value = roman_values[letter]
            total += -value if value < previous else value
            previous = value
        return total
    s = re.sub(r"[-‐‑–]", " ", s)
    return numbers.get(s, ordinals.get(s))


def chapter_link_matches(title, value):
    """A chapter label may use a different notation or include a subtitle."""
    named = re.match(r"^(?:chapter|chap\.?|ch\.?)\s+", title)
    if not named:
        return chapter_value(title) == value
    number_text = re.split(r"[:–—]|\s+-\s+", title[named.end():], maxsplit=1)[0]
    return chapter_value(number_text) == value


def refine_suggestions(lines, results):
    """Use visible text only. Keep ambiguous matches in Other possibilities."""
    labels = {k.casefold(): k for k in HEADINGS | {"Epigraph", "Copyright", "Interlude"}}
    labels.update({"contents": "Table of contents", "list of figures": "List of illustrations",
                   "acknowledgements": "Acknowledgments", "appendices": "Appendix",
                   "prolog": "Prologue", "epilog": "Epilogue", "author’s note": "Author's note",
                   "notes": "Endnotes", "references": "Bibliography", "intermission": "Interlude"})
    rules = [
        (r"^(?:copyright\b|©|\(c\)\s*\d{4}|all rights reserved\b)", "Copyright"),
        (r"^isbn(?:[- ]?1[03])?\b|^(?:97[89][ -]?)(?:\d[ -]?){9}\d$", "ISBN"),
        (r"^(?:published by|publisher\s*[:\-]|imprint:)", "Publisher"),
        (r"^(?:publication date|first published|published (?:in )?\d{4})", "Publication date"),
        (r"^(?:edition:|(?:first|second|third|revised|illustrated|digital|[0-9]+(?:st|nd|rd|th)) (?:\w+ )?edition\b)", "Edition"),
        (r"^(?:author|written by)\s*[:\- ]", "Author"),
        (r"^title\s*:", "Book title"), (r"^subtitle\s*:", "Book subtitle"),
        (r"^series\s*:", "Series"), (r"^(?:volume|vol\.?)\s*[:#]?\s*(?:\d+(?:\.\d+)?|[ivxlcdm]+)$", "Volume"),
        (r"^appendix(?:\s+[a-z0-9]+)?(?:\s*[:—–-]|$)", "Appendix"),
        (r"^interlude\b", "Interlude"), (r"^letter\s+(?:\d+|[ivxlcdm]+|to\b)", "Letter"),
        (r"^\d+\.\d+\.\d+\.?\s+\S", "Subsection"),
        (r"^(?:fig(?:ure)?\.?|illustration|plate)\s+\d+\b", "Illustration caption"),
        (r"^(?:footnote\s+\d+|\[\d+\]\s+)", "Footnote"),
    ]
    for i, raw in enumerate(lines):
        if len(raw) > 450:
            continue
        s = canonical(raw).strip(" #.:-–—")
        name = re.split(r"\s*[:—–]\s*", s, maxsplit=1)[0]
        if name in labels and name not in {"part", "chapter", "section", "subsection"}:
            kind = labels[name]
            results[i] = [kind, kind + " heading", False]
            continue
        for pattern, kind in rules:
            if re.search(pattern, s):
                results[i] = [kind, "Possible " + kind.lower(), kind in {"Letter", "Footnote", "Illustration caption"}]
                break
        else:
            if i < 12 and re.fullmatch(r"by\s+.{2,70}", s) and not raw.endswith((".", "!", "?")):
                results[i] = ["Author", "Possible byline", True]
            elif (i < 25 and re.fullmatch(r"(?:for|to)\s+.{2,85}", s)
                  and len(s.split()) <= 12 and results.get(i-1, [None])[0] != "Dedication"):
                results[i] = ["Dedication", "Possible dedication", True]
    # A dedication heading and the following dedication form one suggestion.
    for i in list(results):
        if i and results[i][1] == "Short title or capitalized line" and results.get(i-1, [None])[0] == "Dedication":
            del results[i]
    if not lines:
        return
    # A short opening line alone is weak evidence. A nearby byline strengthens it.
    byline = next((i for i in range(1, min(5, len(lines))) if results.get(i, [None])[0] == "Author"), None)
    first_line = results.get(0)
    if (not first_line or first_line[1] == "Short title or capitalized line") and (
        byline or (first_line and len(lines) > 1)
    ) and len(lines[0]) < 120 and not lines[0].endswith((".", "?", "!")):
        results[0] = ["Book title", "Possible book title", not byline]
    if results.get(0, [None])[0] == "Book title" and len(lines) > 1:
        if results.get(1, [None, ""])[1] == "Short title or capitalized line" or (
            byline == 2 and 1 not in results and len(lines[1]) < 100
        ):
            results[1] = ["Book subtitle", "Possible book subtitle", True]


def suggest(lines, txt=True):
    """Map paragraph indices to type, evidence and secondary flag, using only text."""
    texts = [canonical(t) for t in lines]
    results = {}
    for i, raw in enumerate(lines):
        s = texts[i]
        if not s or len(s) > 150:
            continue

        def add(kind, reason, weak=False, index=i):
            results[index] = [kind, reason, weak]

        if re.fullmatch(r"(?:[\s*#~_\-—–=•●◇◆✦✧⁂·❦§♦✶✻✽☙∞❧✵✴✸]){3,}|[⁂❦❧◆✦§]", s):
            add("Scene break", "Ornamental divider", True)
            continue
        if s.startswith("#") and not txt:
            continue
        s = re.sub(r"^#{1,6}\s+", "", s).strip(" *~_—–-•#")
        if not s:
            continue
        s = re.sub(r"^c\s+h\s+a\s+p\s+t\s+e\s+r\b", "chapter", s)
        prefix = re.match(
            r"^(chapter|chap\.?|ch\.?|part|book|volume|vol\.?|section|act|scene|interlude|intermission|episode|canto|letter|day)(?=$|[\s\d_.:—–#-])",
            s,
        )
        if prefix:
            word = prefix.group(1).rstrip(".")
            rest = s[prefix.end() :].lstrip(" .#:_—–-")
            typ = (
                "Part"
                if word in ("part", "book", "volume", "vol")
                else "Chapter"
                if word in ("chapter", "ch", "chap", "episode", "interlude", "intermission")
                else "Section"
            )
            first = re.split(r"[:.,\s—–-]", rest)[0]
            if (
                not rest
                or number(rest)
                or number(first)
                or word in ("chapter", "interlude", "intermission")
            ):
                weak = (
                    len(s.split()) > 10
                    or (rest and not number(rest) and s.endswith((".", "!", "?")))
                    or (
                        bool(rest)
                        and not number(first)
                        and not number(rest)
                        and word not in ("interlude", "intermission")
                    )
                )
                add(typ, "Named division" if not weak else "Possible mention in prose", bool(weak))
                continue
        if re.fullmatch(r"(?:the )?\w+ (chapter|part|book)", s) and number(s.rsplit(" ", 1)[0]):
            add("Chapter" if s.endswith("chapter") else "Part", "Number before heading")
        elif re.fullmatch(rf"(?:{front})(?:\s*[:—–-]\s*.+|\s+[ivx\d]+)?[.:]?", s):
            add("Front matter", "Opening section")
        elif re.fullmatch(rf"(?:{back})(?:\s+[a-z\d]+)?(?:\s*[:—–-]\s*.+)?[.:]?", s):
            add("Back matter", "Closing section")
        elif number(s):
            add(
                "Chapter",
                "Standalone number",
                s in ("i", "v", "x", "c", "d", "l", "m") and raw.islower(),
            )
        elif re.match(r"^\d+(?:\.\d+){1,3}\s+\S", s) and len(s.split()) <= 10:
            add("Section", "Numbered subsection", True)
        elif re.match(r"^(?:\d{1,3}|[ivxlcdm]{1,7})\s*[.):—–-]\s*\S", s) and len(s.split()) <= 12:
            add("Chapter", "Number and title", s.endswith("."))
        elif (
            len(s.split()) <= 10
            and re.match(r"^(?:\d{1,3}|[IVXLCDM]{1,7})\s+[A-Z]", raw)
            and not s.endswith(".")
        ):
            add("Chapter", "Number followed by a possible title", True)
        elif re.match(r"^#{1,6}\s+\S", raw):
            add("Section", "Text heading marker")
        elif len(s) <= 70 and len(s.split()) <= 9 and not re.search(r'[.!?,;:”"’…]$', s):
            words = re.findall(r"[^\W\d_]+", raw)
            titled = (
                words
                and words[0][0].isupper()
                and all(
                    w[0].isupper()
                    or w.casefold()
                    in {
                        "the",
                        "a",
                        "an",
                        "and",
                        "or",
                        "in",
                        "to",
                        "as",
                        "for",
                        "on",
                        "from",
                        "of",
                        "with",
                        "at",
                        "by",
                        "but",
                        "into",
                        "is",
                        "out",
                        "up",
                    }
                    for w in words
                )
            )
            if len(s) > 1 and (raw.isupper() or titled):
                add("Chapter", "Short title or capitalized line", True)
    if txt:
        refine_suggestions(lines, results)
    # A short title immediately below a strong heading is a secondary suggestion.
    for i, item in results.items():
        if item[1] == "Short title or capitalized line":
            previous = results.get(i - 1)
            if previous and not previous[2] and previous[0] in ("Chapter", "Part", "Section"):
                item[:2] = ["Subtitle", "Possible subtitle"]
    # A printed contents list can look exactly like chapters. Keep it reviewable.
    for i, item in results.items():
        if item[2] or item[0] not in ("Chapter", "Part", "Section"):
            continue
        if (
            sum(
                j in results and results[j][0] in ("Chapter", "Part", "Section")
                for j in range(i - 3, i + 4)
            )
            >= 4
        ):
            item[1] += " · possible contents list"
    return results


def xml(data):
    if len(data) > MAX_XML:
        raise ValueError("An XML document is too large for this text-book utility.")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        s = data.decode("utf-16")
    else:
        enc = re.match(rb"""\s*<\?xml[^>]*encoding=["']([\w.-]+)""", data[:200], re.I)
        codec = enc.group(1).decode("ascii").lower() if enc else "utf-8-sig"
        if codec not in (
            "utf-8",
            "utf8",
            "utf-8-sig",
            "windows-1252",
            "cp1252",
            "iso-8859-1",
            "us-ascii",
        ):
            raise ValueError("Unsupported XML encoding. Try exporting as UTF-8 TXT in Calibre.")
        s = data.decode(codec)
    if re.search(r"<!ENTITY\s", s, re.I) or "\x00" in s:
        raise ValueError("Custom XML entities and binary XML are unsupported.")

    # Legacy XHTML can use named HTML entities without a locally available DTD.
    def expand(match):
        key = match.group(1)
        if (
            not key
            or key in ("amp", "apos", "lt", "gt", "quot")
            or key not in html.entities.name2codepoint
        ):
            return match[0]
        return "&#%d;" % html.entities.name2codepoint[key]

    s = re.sub(r"<!\[CDATA\[.*?\]\]>|<!--.*?-->|&([A-Za-z][\w]+);", expand, s, flags=re.S)
    try:
        return minidom.parseString(s)
    except ExpatError as exc:
        raise ValueError(f"Invalid EPUB XML ({exc}). Try a TXT export from Calibre.") from exc


def tags(el, name):
    return el.getElementsByTagNameNS("*", name)


def first(el, name):
    found = tags(el, name)
    if not found:
        raise ValueError(f"Missing {name} in the EPUB.")
    return found[0]


def elem(parent, name, attrs=None, text=None):
    doc = parent.ownerDocument
    tag = (parent.prefix + ":" if parent.prefix else "") + name
    e = doc.createElementNS(parent.namespaceURI, tag)
    for k, v in (attrs or {}).items():
        e.setAttribute(k, v)
    if text is not None:
        e.appendChild(doc.createTextNode(text))
    parent.appendChild(e)
    return e


def plain(n):
    if n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
        return n.data
    return "".join(plain(x) for x in n.childNodes)


def text_nodes(node):
    if node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
        yield node
    for child in node.childNodes:
        yield from text_nodes(child)


def clear(n):
    while n.firstChild:
        n.removeChild(n.firstChild)


def unique(used, base):
    s = base
    i = 1
    while s in used:
        i += 1
        s = base + "-" + str(i)
    used.add(s)
    return s


def strings(doc):
    return {e.getAttribute("id") for e in tags(doc, "*") if e.hasAttribute("id")}


def href(base, filename):
    return quote(posixpath.relpath(filename, posixpath.dirname(base) or "."), safe="/-._~")


def local(base, link):
    path = urlsplit(link)
    if path.scheme or path.netloc:
        raise ValueError("Remote spine or navigation files are unsupported.")
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(path.path)))


def serialize(d):
    return d.toxml(encoding="utf-8")


def xhtml(title, body):
    return (
        f'<!DOCTYPE html><html xmlns="{XHTML}" xmlns:epub="{OPS}"><head><title>'
        + escape(title)
        + "</title></head><body>"
        + body
        + "</body></html>"
    ).encode()


def pack(files):
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", MIME, compress_type=zipfile.ZIP_STORED)
        for name, data in files.items():
            archive.writestr(name, data)
    return mem.getvalue()


def refinement(el, prop):
    ref = el.getAttribute("id")
    if ref:
        for m in tags(el.parentNode, "meta"):
            if m.getAttribute("property") == prop and m.getAttribute("refines") == "#" + ref:
                return plain(m).strip()
    return ""


def main_title(meta):
    titles = tags(meta, "title")
    return next((e for e in titles if refinement(e, "title-type") == "main"),
                next((e for e in titles if refinement(e, "title-type") != "subtitle"), None))


def publication_fields(meta):
    fields = {}
    labels = {"creator": "Author", "title": "Title", "publisher": "Publisher",
              "rights": "Copyright", "identifier": "Identifier", "date": "Date",
              "belongs-to-collection": "Series", "group-position": "Volume",
              "schema:bookEdition": "Edition"}
    for el in meta.childNodes:
        if el.nodeType == Node.ELEMENT_NODE:
            key = el.getAttribute("property") if el.localName == "meta" else el.localName
            if key == "title" and refinement(el, "title-type") == "subtitle":
                fields.setdefault("Subtitle", []).append(plain(el).strip())
            elif key in labels:
                fields.setdefault(labels[key], []).append(plain(el).strip())
            elif el.localName == "meta" and el.getAttribute("name") in ("calibre:series", "calibre:series_index"):
                label = "Series" if el.getAttribute("name") == "calibre:series" else "Volume"
                fields.setdefault(label, []).append(el.getAttribute("content"))
    return fields


def txt_paragraphs(data, mode):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1252")
    text = text.replace("\f", "\n\n")
    text = re.sub(r"[\x00-\x08\x0b-\x0c\x0e-\x1f]", "", text)
    lines = text.splitlines()
    if mode == "wrap":
        paras = [clean(x) for x in re.split(r"\n[ \t]*\n+", "\n".join(lines))]
    else:
        paras = [x.strip() for x in lines]
    return [p for p in paras if p]


def txt_book(data, title, mode):
    body = "".join("<p>" + escape(p) + "</p>" for p in txt_paragraphs(data, mode))
    return pack(
        {
            "META-INF/container.xml": b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="EPUB/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
            "EPUB/book.opf": f"""<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="uid">urn:uuid:{uuid.uuid4()}</dc:identifier>
<dc:title>{escape(title)}</dc:title><dc:language>en</dc:language></metadata>
<manifest><item id="story" href="book.xhtml" media-type="application/xhtml+xml"/></manifest>
<spine><itemref idref="story"/></spine></package>""".encode(),
            "EPUB/book.xhtml": xhtml(title, body),
        }
    )


BLOCKS = set(
    "body section article main aside header footer div p blockquote li ul ol h1 h2 h3 h4 h5 h6 pre hr dl dt dd address figure figcaption table tbody thead tr td th".split()
)
SKIP = set("script style nav svg math audio video noscript template".split())
HEADABLE = set("p div h1 h2 h3 h4 h5 h6".split())


# Strip read-aloud resources before constructing the review model. In particular,
# never inflate the (potentially multi-gigabyte) audio entries in an EPUB.
MEDIA_EXT = re.compile(
    r"\.(?:aac|aifc?|aiff|amr|au|caf|flac|m4[abpv]|mka|mkv|mov|mp[234a]|mpeg|mpg|oga|ogg|ogv|opus|smil?|vtt|srt|wav|wave|webm|weba|wma|wmv|avi|3gp|ac3|midi?|mpga|m3u8?)$",
    re.I,
)
MEDIA_META = re.compile(
    r"^(?:media:|abogen:|media-overlay|dtb:(?:totalTime|multimediaType|multimediaContent)|(?:[\w.-]+:)?(?:narrator|voice|speakerMode|audio(?:duration|codec|book)?|readaloud|duration)$)",
    re.I,
)
IMG_EXT = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".avif": "image/avif",
}


def is_media(value, mime=""):
    value = value.strip()
    typ = mime.lower().split(";")[0].strip()
    if typ.startswith(
        ("audio/", "video/", "application/smil", "application/ogg", "text/vtt", "application/ttml")
    ):
        return True
    if re.match(r"data:(?:audio|video)/", value, re.I):
        return True
    return bool(MEDIA_EXT.search(unquote(value.split("#")[0].split("?")[0])))


def remove(n, unwrap=False):
    if n.parentNode is None:
        return
    parent = n.parentNode
    if unwrap:
        while n.firstChild:
            parent.insertBefore(n.firstChild, n)
    parent.removeChild(n)


def drop_attr(el, name):
    if el.hasAttribute(name):
        el.removeAttribute(name)


def update_modified(opf):
    if opf.documentElement.getAttribute("version").startswith("3"):
        meta = first(opf, "metadata")
        mod = next(
            (
                m
                for m in tags(meta, "meta")
                if m.getAttribute("property") == "dcterms:modified" and not m.hasAttribute("refines")
            ),
            None,
        )
        if mod is None:
            mod = elem(meta, "meta", {"property": "dcterms:modified"})
        clear(mod)
        mod.appendChild(opf.createTextNode(time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))


def clean_package(opf, opath, excluded):
    """Remove overlay hooks, resource references and narrator-only metadata."""
    manifest = first(opf, "manifest")
    metadata = first(opf, "metadata")
    gone = set()
    narrators = set()
    highlights = {"-epub-media-overlay-active", "-epub-media-overlay-playing"}

    def discard(e):
        if e.getAttribute("id"):
            gone.add(e.getAttribute("id"))
        remove(e)

    for el in list(tags(manifest, "item")):
        ref = el.getAttribute("href")
        path = local(opath, ref) if not re.match(r"^(?:[a-z]+:|//)", ref, re.I) else None
        if is_media(ref, el.getAttribute("media-type")) or path in excluded:
            if path:
                excluded.add(path)
            discard(el)
            continue
        drop_attr(el, "media-overlay")
        if el.hasAttribute("properties"):
            props = [
                p
                for p in el.getAttribute("properties").split()
                if not p.startswith(("media:", "media-overlay"))
            ]
            if props:
                el.setAttribute("properties", " ".join(props))
            else:
                drop_attr(el, "properties")
    for m in list(tags(metadata, "meta")):
        prop = m.getAttribute("property").lower()
        if prop in ("media:active-class", "media:playback-active-class"):
            highlights.add(plain(m).strip().lstrip("."))
        if prop == "role" and plain(m).strip().lower() in ("nrt", "narrator"):
            narrators.add(m.getAttribute("refines").lstrip("#"))
    narrators.discard("")
    # Keep the author if they also performed the recording.
    for m in list(tags(metadata, "meta")):
        if m.getAttribute("property").lower() == "role" and plain(m).strip().lower() not in (
            "nrt",
            "narrator",
        ):
            narrators.discard(m.getAttribute("refines").lstrip("#"))
    for m in list(tags(metadata, "*")):
        prop = (m.getAttribute("property") or m.getAttribute("name")).lower()
        val = (m.getAttribute("content") or plain(m)).strip().lower()
        if (
            MEDIA_META.match(prop)
            or m.getAttribute("id") in narrators
            or (m.getAttribute("opf:role") or m.getAttribute("role")).lower() in ("nrt", "narrator")
            or (prop == "role" and val in ("nrt", "narrator"))
            or (
                prop.startswith("schema:access")
                and any(
                    k in val
                    for k in (
                        "auditory",
                        "synchronizedaudio",
                        "synchronisedaudio",
                        "mediaoverlay",
                        "audiodescription",
                        "audiobook",
                    )
                )
            )
            or (m.localName == "type" and val in ("sound", "audiobook", "audiovisual"))
            or (
                m.localName == "link" and is_media(m.getAttribute("href"), m.getAttribute("media-type"))
            )
        ):
            discard(m)
    while True:
        before = len(gone)
        for e in list(tags(opf, "*")):
            if e.getAttribute("refines").lstrip("#") in gone or e.getAttribute("idref") in gone:
                discard(e)
                continue
            for a in ("fallback", "fallback-style", "handler"):
                if e.getAttribute(a) in gone:
                    drop_attr(e, a)
            if e.localName in ("reference", "link") and is_media(e.getAttribute("href")):
                discard(e)
        if len(gone) == before:
            break
    for n in (opf.documentElement, metadata):
        for name in ("xmlns:media", "xmlns:abogen"):
            if n.hasAttribute(name):
                # Do not remove a prefix that is still used as an XML name.
                if not any(
                    x.prefix == name[6:]
                    or any(a.startswith(name[6:] + ":") for a in x.attributes.keys())
                    for x in tags(n, "*")
                ):
                    drop_attr(n, name)
        prefix = re.sub(r"(?:^|\s)(?:media|abogen):\s+\S+", "", n.getAttribute("prefix")).strip()
        if prefix:
            n.setAttribute("prefix", prefix)
        else:
            drop_attr(n, "prefix")
    return highlights - {""}


def clean_doc(doc, path, excluded, highlights, narrated, linked):
    def bad(value):
        if is_media(value):
            return True
        return bool(
            value
            and not value.startswith("#")
            and not re.match(r"^(?:[\w+.-]+:|//)", value)
            and local(path, value) in excluded
        )

    for n in list(tags(doc, "*")):
        if n.parentNode is None:
            continue
        tag = n.localName.lower()
        src = n.getAttribute("src") or n.getAttribute("data")
        link = n.getAttribute("href") or n.getAttribute("xlink:href")
        attr = n.getAttribute("class").split()
        mime = n.getAttribute("type")
        if tag == "source" and n.parentNode.localName in ("audio", "video"):
            remove(n)
            continue
        if tag in ("audio", "video", "track", "bgsound") or (
            tag in ("source", "object", "embed", "iframe") and (is_media(src, mime) or bad(src))
        ):
            if tag == "video" and n.getAttribute("poster"):
                img = doc.createElementNS(XHTML, "img")
                img.setAttribute("src", n.getAttribute("poster"))
                img.setAttribute("alt", n.getAttribute("title"))
                n.parentNode.insertBefore(img, n)
            # Preserve illustrations and real fallback paragraphs inside players.
            for child in list(n.childNodes):
                if child.nodeType == Node.ELEMENT_NODE and child.localName in (
                    "img",
                    "svg",
                    "picture",
                    "p",
                    "div",
                    "figure",
                ):
                    n.parentNode.insertBefore(child, n)
            remove(n)
            continue
        if (
            tag == "pre"
            and "chapter-original" in attr
            and (n.hasAttribute("hidden") or n.getAttribute("aria-hidden") == "true")
        ):
            remove(n)
            continue
        if tag == "meta" and MEDIA_META.match(n.getAttribute("name") or n.getAttribute("property")):
            remove(n)
            continue
        if tag == "link" and (
            bad(link) or is_media(link, mime) or n.getAttribute("as") in ("audio", "video")
        ):
            remove(n)
            continue
        if bad(link):
            if tag == "a" and not n.getAttribute("id"):
                remove(n, True)
                continue
            drop_attr(n, "href")
            drop_attr(n, "xlink:href")
        if (
            tag == "style"
            and n.firstChild
            and n.firstChild.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE)
        ):
            n.firstChild.data = clean_css(n.firstChild.data, highlights)
        if tag == "script" and (
            bad(src)
            or (narrated and re.search(r"mediaOverlay|media-overlay|new Audio\s*\(", plain(n), re.I))
        ):
            remove(n)
            continue
        if tag == "a" and not link and not n.attributes.length:
            continue
        for key in ("onclick", "onload", "onplay", "onpause", "onended", "ontimeupdate"):
            if n.hasAttribute(key) and re.search(
                r"audio|mediaOverlay|media-overlay|\.play\(|\.pause\(", n.getAttribute(key), re.I
            ):
                drop_attr(n, key)
        if n.hasAttribute("style"):
            n.setAttribute("style", clean_css(n.getAttribute("style"), highlights))
        sync = narrated and ("chunk" in attr or "chunk-group" in attr)
        for a in list(n.attributes.keys()):
            if (
                a.lower().startswith(("data-audio-", "data-smil-", "data-media-overlay-"))
                or a
                in (
                    "media-overlay",
                    "data-audio",
                    "data-audio-src",
                    "data-audio-id",
                    "data-voice",
                    "data-speaker",
                    "data-smil",
                    "data-clip-begin",
                    "data-clip-end",
                    "data-start-time",
                    "data-end-time",
                    "data-media-overlay",
                    "clipBegin",
                    "clipEnd",
                    "epub:textref",
                )
                or (sync and a in ("data-level", "data-group"))
            ):
                n.removeAttribute(a)
        if attr:
            rest = [
                k for k in attr if k not in highlights and not (sync and k in ("chunk", "chunk-group"))
            ]
            if rest:
                n.setAttribute("class", " ".join(rest))
            else:
                drop_attr(n, "class")
        if sync and tag == "span" and n.getAttribute("id") not in linked:
            drop_attr(n, "id")
        if sync and tag == "span" and not (set(n.attributes.keys()) - {"id"}):
            # Remove the narration span while keeping its target available to links.
            if n.hasAttribute("id"):
                parent = n.parentNode
                if not parent.hasAttribute("id") and parent.firstChild == n:
                    parent.setAttribute("id", n.getAttribute("id"))
                else:
                    continue
            remove(n, True)


def clean_css(css, highlights):
    def url(m):
        return "none" if is_media(m[1].strip(" '\"")) else m[0]

    css = re.sub(r"url\(([^)]*)\)", url, css, flags=re.I)

    def rule(match):
        selectors = [
            sel
            for sel in match[1].split(",")
            if not any(re.search(r"\." + re.escape(c) + r"(?![\w-])", sel) for c in highlights)
        ]
        return ",".join(selectors) + match[2] if selectors else ""

    if not any("." + c in css for c in highlights):
        return css
    return re.sub(r"(?<![^{}])([^{}]+)(\{[^{}]*\})", rule, css)


def prepare_epub(stream):
    """Build the in-memory working copy from non-audio entries only."""
    with zipfile.ZipFile(stream) as z:
        names = z.namelist()
        if (
            len(names) > 30000
            or len(names) != len(set(names))
            or any(n.startswith("/") or "\\" in n or ".." in n.split("/") for n in names)
        ):
            raise ValueError("Unsafe, excessive or duplicate ZIP entries.")
        if "META-INF/signatures.xml" in names or any(e.flag_bits & 1 for e in z.infolist()):
            raise ValueError("Signed or encrypted EPUBs cannot be rewritten here.")

        def load(name):
            if z.getinfo(name).file_size > MAX_XML:
                raise ValueError("XML file exceeds 32 MiB.")
            return xml(z.read(name))

        roots = tags(load("META-INF/container.xml"), "rootfile")
        if len(roots) != 1:
            raise ValueError("Choose a single-rendition EPUB.")
        opath = roots[0].getAttribute("full-path")
        opf = load(opath)
        excluded = {name for name in names if is_media(name)}
        narrated = bool(
            excluded
            or any(
                x.hasAttribute("media-overlay")
                or is_media(x.getAttribute("href"), x.getAttribute("media-type"))
                for x in tags(opf, "item")
            )
        )
        highlights = clean_package(opf, opath, excluded)
        if sum(e.file_size for e in z.infolist() if e.filename not in excluded) > 512 * 1024**2:
            raise ValueError("Text, graphics and supporting files exceed 512 MiB unpacked.")
        types = {}
        for item in tags(opf, "item"):
            ref = item.getAttribute("href")
            if not re.match(r"^(?:[\w+.-]+:|//)", ref):
                types[local(opath, ref)] = item.getAttribute("media-type")
        linked = set()
        if narrated:
            for ref in names:
                if ref in excluded or not ref.lower().endswith(
                    (".xhtml", ".html", ".htm", ".ncx", ".opf", ".css")
                ):
                    continue
                if z.getinfo(ref).file_size > MAX_XML:
                    raise ValueError("Document exceeds 32 MiB.")
                text = unquote(z.read(ref).decode("utf-8", "replace"))
                linked.update(re.findall(r"#([^\s\"'<>){]+)", text))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as dest:
            dest.writestr("mimetype", MIME, compress_type=zipfile.ZIP_STORED)
            for entry in z.infolist():
                name = entry.filename
                if name == "mimetype" or entry.is_dir() or name in excluded:
                    continue
                ext = posixpath.splitext(name)[1].lower()
                typ = types.get(name, "")
                if name == opath:
                    data = serialize(opf)
                elif ext in (".html", ".xhtml", ".htm", ".ncx", ".svg") or typ in (
                    "application/xhtml+xml",
                    "text/html",
                    "image/svg+xml",
                    "application/x-dtbncx+xml",
                ):
                    doc = load(name)
                    clean_doc(doc, name, excluded, highlights, narrated, linked)
                    data = serialize(doc)
                    doc.unlink()
                elif ext == ".css" or typ == "text/css":
                    data = z.read(name)
                    text = data.decode("latin-1")
                    if narrated:
                        text = re.sub(r"\.chunk-group\s+\.chunk\s*\{[^{}]+\}", "", text)
                        text = re.sub(r"\.chunk-group\s*\{[^{}]+\}", "", text)
                    data = clean_css(text, highlights).encode("latin-1")
                else:
                    data = z.read(name)
                dest.writestr(name, data)
        opf.unlink()
        return output.getvalue(), narrated


def is_graphic(n):
    return n.localName in ("img", "svg", "picture") or (
        n.localName == "object" and n.getAttribute("type").lower().startswith("image/")
    )


def graphic_block(root):
    """Return one image, False for empty spacers, or None at other content."""
    if root.localName == "br":
        return False
    if root.hasAttribute("hidden"):
        return None
    if is_graphic(root):
        return root
    if root.localName not in ("div", "span", "p", "figure", "a", "b", "i", "em", "strong"):
        return None
    found = False
    for child in root.childNodes:
        if child.nodeType == Node.ELEMENT_NODE:
            image = graphic_block(child)
            if image is None or (found and image):
                return None
            if image:
                found = image
        elif child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE) and child.data.strip():
            return None
    return found


def leading_image(anchor):
    """Recognize a standalone ornament or initial directly before the text."""
    node = anchor
    while node.parentNode and node.parentNode.nodeType == Node.ELEMENT_NODE:
        prev = node.previousSibling
        while prev:
            if prev.nodeType == Node.ELEMENT_NODE:
                candidate = graphic_block(prev)
                if candidate is not False:
                    return candidate
            elif prev.nodeType != Node.COMMENT_NODE and getattr(prev, "data", "").strip():
                return None
            prev = prev.previousSibling
        node = node.parentNode
        if node.localName in ("body", "section", "article"):
            break
    return None


def remove_graphic(pic):
    # Retain destinations of TOC links even when the graphic is the target.
    doc = pic.ownerDocument
    parent = pic.parentNode
    for target in [pic, *tags(pic, "*")]:
        if target.hasAttribute("id") or target.hasAttribute("xml:id"):
            prefix = parent.prefix + ":" if parent.prefix else ""
            anchor = doc.createElementNS(XHTML, prefix + "span")
            for attr in ("id", "xml:id"):
                if target.hasAttribute(attr):
                    anchor.setAttribute(attr, target.getAttribute(attr))
            parent.insertBefore(anchor, pic)
    remove(pic)


# Caption and illustration markers take precedence over proximity to a heading.
ARTWORK = re.compile(
    r"(?<![a-z])(?:fig(?:ure)?s?|figcap(?:tion)?|caption|illus(?:tration|trations|t)?|"
    r"photo(?:graph)?|plate|frontis(?:piece)?|cover(?:image)?|map|diagram|chart|"
    r"portrait|drawing|painting|artwork|logo|titlepage)(?![a-z])", re.I
)
INITIAL = re.compile(r"drop[ _-]?(?:cap|letter)|lettrine|(?:^|\W)initial(?:s|\W|$)", re.I)
ORNAMENT = re.compile(r"ornament|decoration|decorative|flourish|dingbat|vignette|chapter[ _-]?head", re.I)


def graphic_marker(el):
    return " ".join(el.getAttribute(k) for k in ("class", "id", "role", "epub:type"))


def opening_graphic(pic, info, opening):
    """Only offer a leading initial or an opening ornament for editing."""
    hints = [posixpath.basename(info["file"])]
    if pic.localName in ("picture", "svg"):
        hints.extend(graphic_marker(n) for n in tags(pic, "*") if n.localName in ("image", "img"))
    el = pic
    figure = False
    while el.nodeType == Node.ELEMENT_NODE:
        if el.localName in ("figcaption", "caption", "aside", "nav", "table") or el.hasAttribute("aria-describedby"):
            return False
        hints.append(graphic_marker(el))
        if el.localName == "figure":
            figure = True
            if tags(el, "figcaption") or clean(plain(el)):
                return False
        if el.localName in ("section", "article", "body"):
            break
        for direction in ("previousSibling", "nextSibling"):
            sibling = getattr(el, direction)
            while sibling and sibling.nodeType != Node.ELEMENT_NODE:
                if sibling.nodeType == Node.TEXT_NODE and sibling.data.strip():
                    break
                sibling = getattr(sibling, direction)
            if sibling and sibling.nodeType == Node.ELEMENT_NODE:
                if sibling.localName == "figcaption" or re.search("caption|figcap", graphic_marker(sibling), re.I):
                    return False
        el = el.parentNode
    hints = " ".join(hints)
    alt = info["alt"]
    if ARTWORK.search(hints) or ARTWORK.search(alt):
        return False
    if info["letter"] or INITIAL.search(hints + " " + alt):
        return True
    if not opening or (alt and not ORNAMENT.search(alt)):
        return False
    return not figure or bool(ORNAMENT.search(hints + " " + alt))


def image_info(pic, path):
    image = pic
    if pic.localName == "picture" and tags(pic, "img"):
        image = first(pic, "img")
    if pic.localName == "svg" and tags(pic, "image"):
        image = first(pic, "image")
    ref = next(
        (image.getAttribute(x) for x in ("src", "href", "xlink:href", "data") if image.hasAttribute(x)),
        "",
    )
    alt = next(
        (
            clean(e.getAttribute(a))
            for e in (image, pic)
            for a in ("alt", "aria-label", "title")
            if clean(e.getAttribute(a))
        ),
        "",
    )
    if not alt and tags(pic, "title"):
        alt = clean(plain(first(pic, "title")))
    letter = re.fullmatch(r"(?:(?:drop[- ]?cap|initial|letter)\s*[:\-]?\s*)?([^\W_])", alt, re.I)
    filename = ""
    if ref and not ref.startswith("#") and not re.match(r"^(?:[\w+.-]+:|//)", ref):
        filename = local(path, ref)
    info = {"alt": alt[:160], "letter": letter[1] if letter else "", "file": filename}
    # Only serve previews as image URLs. Never put EPUB markup in the HTML page.
    if ref.startswith("data:") and len(ref) <= 7 * 1024**2:
        if ref[5:].split(",", 1)[0].split(";", 1)[0].lower() in IMG_EXT.values():
            info["preview"] = ref
    elif pic.localName == "svg" and not filename:
        svg = pic.cloneNode(True)
        svg.setAttribute("xmlns", "http://www.w3.org/2000/svg")
        svg.setAttribute("xmlns:xlink", "http://www.w3.org/1999/xlink")
        if svg.prefix:
            svg.setAttribute("xmlns:" + svg.prefix, "http://www.w3.org/2000/svg")
        data = serialize(svg)
        if len(data) <= 5 * 1024**2:
            info["preview"] = "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")
        svg.unlink()
    return info


def cover_type(data):
    """The browser decodes the picture. Check the bytes independently of its filename."""
    if not isinstance(data, bytes) or not 0 < len(data) <= MAX_COVER:
        raise ValueError("Choose a cover image up to 16 MiB.")
    if (data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") and len(data) >= 57
            and b"IDAT" in data and data.endswith(b"IEND\xaeB`\x82")):
        return ".png", "image/png"
    if (data.startswith(b"\xff\xd8\xff") and b"\xff\xda" in data
            and data.rstrip().endswith(b"\xff\xd9")):
        return ".jpg", "image/jpeg"
    raise ValueError("Choose a valid JPEG or PNG cover.")


def decode_cover(encoded):
    if not isinstance(encoded, str) or len(encoded) > (MAX_COVER + 2) // 3 * 4:
        raise ValueError("Choose a cover image up to 16 MiB.")
    data = base64.b64decode(encoded, validate=True)
    cover_type(data)
    return data


def image_url(data, mime):
    return "data:" + mime + ";base64," + base64.b64encode(data).decode("ascii")


def preview(raw, cap, limit=5 * 1024**2):
    if cap.get("preview"):
        return cap["preview"]
    path = cap.get("file")
    mime = IMG_EXT.get(posixpath.splitext(path)[1].lower())
    if not path or not mime:
        return ""
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        if path not in z.namelist() or z.getinfo(path).file_size > limit:
            return ""
        return image_url(z.read(path), mime)


def unescape_exclamations(nodes, count):
    """Remove only the specified backslashes, even across inline tag boundaries."""
    text = "".join(node.data for node in nodes)
    positions = (m.start() for m in re.finditer(r"\\!", text))
    pending = iter(itertools.islice(positions, count))
    pos = next(pending, None)
    start = 0
    for node in nodes:
        if pos is None:
            break
        end = start + len(node.data)
        if pos < end:
            chunks = []
            cursor = 0
            while pos is not None and pos < end:
                chunks.append(node.data[cursor : pos - start])
                cursor = pos - start + 1
                pos = next(pending, None)
            node.data = "".join(chunks) + node.data[cursor:]
        start = end


def apply_contractions(nodes, text):
    """Insert apostrophes in place, even in long runs of repeated styled words."""
    # Spaces may be collapsed on screen. Retain every original space and tag.
    letters = iter("".join(text.split()))

    def replace(match):
        char = next(letters, "")
        prefix = ""
        if char in ("'", "’") and char != match[0]:
            prefix, char = char, next(letters, "")
        if char != match[0] and not (match[0] == "i" and char == "I"):
            raise ValueError("Contraction edit no longer matches the paragraph.")
        return prefix + char

    for node in nodes:
        node.data = re.sub(r"\S", replace, node.data)
    if clean("".join(node.data for node in nodes)) != text:
        raise ValueError("Could not preserve formatting for a contraction edit.")


def edit_nodes(nodes, old, new):
    """Apply character differences to existing inline text nodes, retaining tags."""
    if old == new:
        return
    # Map each displayed character (including collapsed whitespace) to source offsets.
    original = "".join(t.data for t in nodes)
    spans = []
    for m in re.finditer(r"\s+|\S", original):
        if m[0].isspace() and (m.start() == 0 or m.end() == len(original)):
            continue
        spans.append(m.span())
    if len(old) != len(spans):
        raise ValueError("Could not align this paragraph with its markup.")
    ends = list(itertools.accumulate(len(n.data) for n in nodes))
    starts = [0] + ends[:-1]
    # Preserve the original spacing, including nonbreaking spaces, wherever unchanged.
    left = 0
    while left < min(len(old), len(new)) and old[left] == new[left]:
        left += 1
    right = 0
    while right < min(len(old), len(new)) - left and old[-1 - right] == new[-1 - right]:
        right += 1
    a, b = old[left : len(old) - right], new[left : len(new) - right]
    diff = difflib.SequenceMatcher(None, a, b, autojunk=max(len(a), len(b)) > 4000)
    for action, i, j, k, l in reversed(diff.get_opcodes()):
        if action == "equal":
            continue
        i += left
        j += left
        start = spans[i][0] if i < len(spans) else spans[-1][1]
        end = spans[j - 1][1] if j > i else start
        if i == j and i and (i == len(old) or old[i].isspace()):
            # Insert at the end of the preceding formatted word.
            first_node = bisect.bisect_left(ends, start)
        else:
            first_node = bisect.bisect_right(ends, start)
        last_node = bisect.bisect_left(ends, end) if end > start else first_node
        for index in range(first_node, last_node + 1):
            t = nodes[index]
            lo = max(start - starts[index], 0)
            hi = min(end, ends[index]) - starts[index]
            t.data = t.data[:lo] + (b[k:l] if index == first_node else "") + t.data[hi:]
    if clean("".join(t.data for t in nodes)) != new:
        raise ValueError("Unable to preserve the text across inline formatting.")


def paragraphs(doc, details=None):
    """Yield visible paragraph text, its first text node, and any whole block."""
    out = []

    def block(root):
        pieces = []
        initial = None
        start = len(out)
        # Some legacy conversions are a single long text node with newlines.
        literal = root.localName == "pre" or (
            root.localName in ("body", "section", "div", "p")
            and not any(
                x.nodeType == Node.ELEMENT_NODE and x.localName != "span" for x in root.childNodes
            )
            and plain(root).strip().count("\n") >= 2
        )
        nested = False

        def flush():
            nonlocal initial
            if pieces:
                text = clean("".join(t.data for t in pieces))
                if text:
                    anchor = next(t for t in pieces if t.data.strip())
                    out.append([text, anchor, None])
                    if details is not None:
                        details.append(
                            (pieces.copy(), initial if initial is not None else leading_image(anchor))
                        )
                pieces.clear()
            initial = None

        def visit(n):
            nonlocal nested, initial
            if n.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
                if literal and "\n" in n.data:
                    lines = n.data.splitlines(True)
                    for line in lines:
                        t = doc.createTextNode(line)
                        n.parentNode.insertBefore(t, n)
                        pieces.append(t)
                        if line.endswith(("\r", "\n")):
                            flush()
                    n.parentNode.removeChild(n)
                else:
                    pieces.append(n)
                return
            if n.nodeType != Node.ELEMENT_NODE:
                return
            name = n.localName.lower()
            if is_graphic(n):
                if (
                    initial is None
                    and not any(x.data.strip() for x in pieces)
                    and not n.hasAttribute("hidden")
                ):
                    initial = n
                return
            if name in SKIP or n.hasAttribute("hidden") or n.getAttribute("aria-hidden") == "true":
                return
            if name == "br":
                flush()
            elif name in BLOCKS:
                nested = True
                flush()
                block(n)
            else:
                for child in list(n.childNodes):
                    visit(child)

        for child in list(root.childNodes):
            visit(child)
        flush()
        if not nested and len(out) == start + 1 and root.localName in HEADABLE:
            out[start][2] = root

    block(first(doc, "body"))
    return out


def contents_nav(root):
    """Find the EPUB contents, excluding the page list and landmarks."""
    return next(
        (el for el in tags(root, "nav")
         if "toc" in el.getAttributeNS(OPS, "type").split()
         or "toc" in el.getAttribute("epub:type").split()
         or "doc-toc" in el.getAttribute("role").split()),
        None,
    )


def contents_items(doc, ncx, nodes=False):
    """Yield labels, relative links and nesting depths in the book's TOC order."""
    def children(parent, *names):
        return (n for n in parent.childNodes
                if n.nodeType == Node.ELEMENT_NODE and n.localName in names)

    def walk(parent, depth):
        for item in children(parent, "navPoint" if ncx else "li"):
            if ncx:
                label = next(children(item, "navLabel"), None)
                link = next(children(item, "content"), None)
                target = link.getAttribute("src") if link else ""
            else:
                label = next(children(item, "a", "span"), None)
                target = label.getAttribute("href") if label else ""
            title = ""
            if label:
                title = clean(plain(label) or label.getAttribute("aria-label")
                              or label.getAttribute("title"))
                if not title:
                    title = clean(" ".join(img.getAttribute("alt") for img in tags(label, "img")))
            if title or target:
                yield (item, target.strip()) if nodes else (title, target.strip(), depth, label)
            if ncx:
                yield from walk(item, depth + 1)
            else:
                for sublist in children(item, "ol"):
                    yield from walk(sublist, depth + 1)

    if ncx:
        for root in tags(doc, "navMap"):
            yield from walk(root, 0)
    else:
        nav = contents_nav(doc)
        if nav:
            for root in children(nav, "ol"):
                yield from walk(root, 0)


def paragraph_targets(doc, indices, details):
    """Resolve containers, inline IDs and empty anchors just before a paragraph."""
    text_nodes = {}
    for i in indices:
        for piece in details[i][0]:
            if piece.data.strip():
                text_nodes[piece] = i
    targets = {"": indices.start}
    following = None

    def visit(n):
        nonlocal following
        # Reverse document order leaves the first readable paragraph at or
        # after each element in 'following', bounded to this XHTML file.
        if n in text_nodes:
            following = text_nodes[n]
        if n.nodeType != Node.ELEMENT_NODE:
            return
        for child in reversed(n.childNodes):
            visit(child)
        if following is not None:
            for attr in ("id", "xml:id", "name") if n.localName == "a" else ("id", "xml:id"):
                value = n.getAttribute(attr)
                if value:
                    targets[value] = following

    visit(first(doc, "body"))
    root = doc.documentElement
    for attr in ("id", "xml:id"):
        if root.getAttribute(attr):
            targets[root.getAttribute(attr)] = indices.start
    return targets


def validate_sections(data, count):
    if not isinstance(data, dict) or any(
        not re.fullmatch(r"0|[1-9][0-9]{0,9}", k) or int(k) >= count
        or not isinstance(v, str) or not v.strip() or len(v) > 180
        or re.search(r"[\x00-\x1f]", v) for k, v in data.items()
    ):
        raise ValueError("Invalid section name or paragraph number.")
    return {int(k): v.strip() for k, v in data.items()}


def validate_ranges(ranges, count):
    if not isinstance(ranges, list) or any(
        not isinstance(pair, list) or len(pair) != 2
        or any(type(n) is not int for n in pair) or not 0 <= pair[0] <= pair[1] < count
        for pair in ranges
    ):
        raise ValueError("Invalid silence range. Check the first and last paragraph numbers.")
    return ranges


def text_digest(lines):
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


class Book:
    def __init__(self, raw):
        self.raw = raw
        self.paras = []
        self.caps = {}
        self.details = []
        self.removed_images = set()
        self.edited = set()
        self.docs = {}
        self.nav = self.ncx = None
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            ids = z.namelist()
            self.names = set(ids)
            if len(ids) != len(self.names) or any(
                n.startswith("/") or "\\" in n or ".." in n.split("/") for n in ids
            ):
                raise ValueError("Unsafe or duplicate archive paths.")
            if sum(e.file_size for e in z.infolist()) > 512 * 1024**2 or len(ids) > 30000:
                raise ValueError(
                    "Use the original text EPUB or a TXT export. Book exceeds the unpacked limit."
                )
            if "META-INF/signatures.xml" in ids or any(e.flag_bits & 1 for e in z.infolist()):
                raise ValueError("Signed or encrypted EPUBs cannot be rewritten here.")

            def read(name):
                if name not in self.names:
                    raise ValueError(f"Missing EPUB file: {name}")
                if z.getinfo(name).file_size > MAX_XML:
                    raise ValueError("XML file exceeds 32 MiB.")
                try:
                    return xml(z.read(name))
                except ValueError as e:
                    raise ValueError(f"{name}: {e}") from e

            container = read("META-INF/container.xml")
            self.opath = first(container, "rootfile").getAttribute("full-path")
            self.opf = read(self.opath)
            self.pkg = self.opf.documentElement
            self.v3 = self.pkg.getAttribute("version").startswith("3")
            self.man = first(self.opf, "manifest")
            self.spine = first(self.opf, "spine")
            self.meta = first(self.opf, "metadata")
            title = main_title(self.meta)
            self.title = clean(plain(title)) if title else "Untitled"
            items = {e.getAttribute("id"): e for e in tags(self.man, "item")}

            def path(e):
                return local(self.opath, e.getAttribute("href"))

            cover_ids = {m.getAttribute("content") for m in tags(self.meta, "meta")
                         if m.getAttribute("name") == "cover"}
            self.covers = {path(e) for k, e in items.items()
                           if (k in cover_ids or "cover-image" in e.getAttribute("properties").split())
                           and not re.match(r"^(?:[\w+.-]+:|//)", e.getAttribute("href"))}
            for k, e in items.items():
                if "nav" in e.getAttribute("properties").split():
                    self.nav = path(e)
                if e.getAttribute("media-type") == "application/x-dtbncx+xml" and (
                    not self.ncx or self.spine.getAttribute("toc") == k
                ):
                    self.ncx = path(e)
                    self.ncx_id = k
            for ref in tags(self.spine, "itemref"):
                item = items.get(ref.getAttribute("idref"))
                if item is None:
                    raise ValueError("An EPUB spine entry has no manifest item.")
                if item.getAttribute("media-type") not in ("application/xhtml+xml", "text/html"):
                    continue
                name = path(item)
                if name == self.nav or name in self.docs:
                    continue
                d = read(name)
                self.docs[name] = d
                for txt, node, block in paragraphs(d, self.details):
                    self.paras.append((txt, name, node, block))
            if self.nav and self.nav in self.names:
                self.docs[self.nav] = read(self.nav)
            if self.ncx and self.ncx in self.names:
                self.docs[self.ncx] = read(self.ncx)
        if not self.paras:
            raise ValueError("No readable paragraphs found. Use a text EPUB or a TXT file.")
        self.lines = [x[0] for x in self.paras]
        seen = set()
        for i, (_, pic) in enumerate(self.details):
            if pic is not None and pic not in seen:
                self.caps[i] = image_info(pic, self.paras[i][1])
                seen.add(pic)

        self.find_cover()
        self.load_silence()

    def find_cover(self):
        """Match a declared cover to its page, never to arbitrary illustrations."""
        self.cover_page = None
        self.cover_pictures = {}
        self.cover_path = next((n for n in sorted(self.covers) if n in self.names
                                and posixpath.splitext(n)[1].lower() in IMG_EXT), "")
        guide = set()
        for ref in tags(self.opf, "reference"):
            if ref.getAttribute("type") == "cover":
                link = ref.getAttribute("href")
                if not re.match(r"^(?:[\w+.-]+:|//)", link):
                    guide.add(local(self.opath, link))
        if self.nav in self.docs:
            for link in tags(self.docs[self.nav], "a"):
                dest = link.getAttribute("href")
                if ("cover" in link.getAttributeNS(OPS, "type").split()
                        and not re.match(r"^(?:[\w+.-]+:|//)", dest)):
                    guide.add(local(self.nav, dest))
        for page in guide:
            if page in self.names and posixpath.splitext(page)[1].lower() in IMG_EXT:
                self.covers.add(page)
                self.cover_path = self.cover_path or page
        first_page = next(iter(self.docs), None)
        text_pages = {p[1] for p in self.paras}
        # Calibre can retain an extra non-linear cover page pointing at the
        # same asset. Do not redirect illustrations embedded in the story.
        nonlinear = {ref.getAttribute("idref") for ref in tags(self.spine, "itemref")
                     if ref.getAttribute("linear") == "no"}
        secondary = {local(self.opath, item.getAttribute("href")) for item in tags(self.man, "item")
                     if item.getAttribute("id") in nonlinear
                     and not re.match(r"^(?:[\w+.-]+:|//)", item.getAttribute("href"))}
        for page, doc in self.docs.items():
            if page in (self.nav, self.ncx):
                continue
            named = page in guide or bool(re.fullmatch(
                r"(?:cover(?:page)?|frontcover|titlepage)\.x?html?", posixpath.basename(page), re.I))
            body = first(doc, "body")
            explicit = page in guide or "cover" in body.getAttributeNS(OPS, "type").split()
            if not (explicit or named or page == first_page or page in secondary):
                continue
            images = [e for e in tags(body, "*") if e.localName in ("img", "image")
                      or (e.localName == "object" and e.getAttribute("type").startswith("image/"))]
            for pic in images:
                info = image_info(pic, page)
                path = info["file"]
                marked = (pic.getAttribute("role") == "doc-cover" or
                          "cover" in pic.getAttributeNS(OPS, "type").split())
                if not (explicit or marked) and page in text_pages and not named:
                    continue
                if path not in self.covers and not marked:
                    hint = re.fullmatch(r"(?:front[-_ ]?)?cover(?:[-_ ]?image)?(?:[.]\w+)?",
                                        posixpath.basename(path), re.I)
                    if len(images) != 1 or not (explicit or (page not in text_pages and (named or hint))):
                        continue
                self.cover_pictures[page] = pic
                if not self.cover_page or page in guide:
                    self.cover_page = page
                if path:
                    self.covers.add(path)
                    self.cover_path = self.cover_path or path
                break

    def set_cover(self, data, changes):
        """Change only the cover reference. The old image may be used elsewhere."""
        ext, mime = cover_type(data)
        for item in tags(self.man, "item"):
            props = item.getAttribute("properties").split()
            if "cover-image" in props:
                props.remove("cover-image")
                if props:
                    item.setAttribute("properties", " ".join(props))
                else:
                    drop_attr(item, "properties")
        for m in list(tags(self.meta, "meta")):
            if m.getAttribute("name") == "cover":
                remove(m)
        name, key = self.add_item("cover", ext, mime)
        new_item = tags(self.man, "item")[-1]
        if self.v3:
            new_item.setAttribute("properties", "cover-image")
        elem(self.meta, "meta", {"name":"cover", "content":key})
        self.removed_images.update(self.covers)
        for page, pic in self.cover_pictures.items():
            link = href(page, name)
            if pic.localName == "image":
                for attr in ("href", "xlink:href"):
                    if pic.hasAttribute(attr):
                        pic.setAttribute(attr, link)
                pic.setAttribute("preserveAspectRatio", "xMidYMid meet")
                parent = pic.parentNode
                if parent.localName == "svg":
                    parent.setAttribute("preserveAspectRatio", "xMidYMid meet")
            else:
                if pic.localName == "object":
                    pic.setAttribute("type", mime)
                    pic.setAttribute("data", link)
                else:
                    pic.setAttribute("src", link)
                for attr in ("srcset", "width", "height"):
                    drop_attr(pic, attr)
                if pic.parentNode.localName == "picture":
                    for source in list(tags(pic.parentNode, "source")):
                        remove(source)
                sizing = "max-width:100%;max-height:100%;width:auto;height:auto"
                style = pic.getAttribute("style").rstrip(" ;")
                if not style.endswith(sizing):
                    pic.setAttribute("style", (style + ";" if style else "") + sizing)
            changes[page] = serialize(self.docs[page])
        page = self.cover_page
        if not page:
            page, page_id = self.add_item("cover-page", ".xhtml", "application/xhtml+xml")
            image = ('<div style="text-align:center"><img alt="Cover" '
                     f'style="max-width:100%;max-height:100%" src="{href(page, name)}"/></div>')
            changes[page] = xhtml("Cover", image)
            if not self.v3:
                changes[page] = changes[page].replace(
                    b"<!DOCTYPE html>", b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
                    b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">')
            ref = elem(self.spine, "itemref", {"idref": page_id})
            self.spine.insertBefore(ref, first(self.spine, "itemref"))
        references = [e for e in tags(self.opf, "reference") if e.getAttribute("type") == "cover"]
        if not self.v3 and not references:
            guide = next(iter(tags(self.opf, "guide")), None) or elem(self.pkg, "guide")
            references.append(elem(guide, "reference", {"type":"cover", "title":"Cover"}))
        for ref in references:
            ref.setAttribute("href", href(self.opath, page))
        if self.nav in self.docs:
            for link in tags(self.docs[self.nav], "a"):
                if "cover" in link.getAttributeNS(OPS, "type").split():
                    link.setAttribute("href", href(self.nav, page))
                    changes[self.nav] = serialize(self.docs[self.nav])
        return name

    def load_silence(self):
        """A previously exported book can be reviewed again, including its ranges."""
        self.range_file = self.range_item = None
        self.embedded_ranges = []
        self.flat_review = (
            list(dict.fromkeys(p[1] for p in self.paras)) == ["EPUB/book.xhtml"]
            and first(self.docs["EPUB/book.xhtml"], "body").getAttribute("data-chapter-review") == "1"
        )
        if self.flat_review:
            for i, (_, _, _, block) in enumerate(self.paras):
                if block is not None and block.getAttribute("data-cr-silent") == "1":
                    if self.embedded_ranges and self.embedded_ranges[-1][1] == i - 1:
                        self.embedded_ranges[-1][1] = i
                    else:
                        self.embedded_ranges.append([i, i])
        for item in tags(self.man, "item"):
            if item.getAttribute("media-type") != "application/xml":
                continue
            ref = item.getAttribute("href")
            if not re.fullmatch(r"review-silence[0-9]*\.xml", ref):
                continue
            name = local(self.opath, ref)
            with zipfile.ZipFile(io.BytesIO(self.raw)) as archive:
                if archive.getinfo(name).file_size > MAX_XML:
                    raise ValueError("Silence index is too large.")
                index = xml(archive.read(name))
            root = index.documentElement
            if root.tagName != "chapter-review-ranges" or root.getAttribute("version") != "1":
                index.unlink()
                continue
            if self.range_item is not None:
                raise ValueError("Duplicate silence index.")
            self.range_file, self.range_item = name, item
            if root.getAttribute("digest") != text_digest(self.lines):
                raise ValueError("This EPUB changed after silence was marked. Reopen the original book.")
            self.embedded_ranges = validate_ranges([
                [int(r.getAttribute("first")), int(r.getAttribute("last"))] for r in tags(root, "range")
            ], len(self.lines))
            index.unlink()

    def silence_index(self, ranges, labels):
        """Locate reviewed paragraphs in the original XHTML, without duplicating book text."""
        index = xml(b'<chapter-review-ranges version="1"/>')
        root = index.documentElement
        root.setAttribute("digest", text_digest(self.lines))
        for a, b in ranges:
            elem(root, "range", {"first":str(a), "last":str(b)})
        for path, group in itertools.groupby(range(len(self.paras)), key=lambda i: self.paras[i][1]):
            # Positions count Unicode characters in body text, including whitespace
            # and hidden nodes. Unselected runs (e.g. SVG titles) are never spoken.
            offsets = {}
            def measure(node, pos):
                if node.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
                    offsets[node] = pos
                    return pos + len(node.data)
                for child in node.childNodes:
                    pos = measure(child, pos)
                return pos
            measure(first(self.docs[path], "body"), 0)
            part = elem(root, "document", {"path":path})
            for i in group:
                spans = []
                for piece in self.details[i][0]:
                    if not piece.data:
                        continue
                    start = offsets[piece]
                    end = start + len(piece.data)
                    if spans and spans[-1][1] == start:
                        spans[-1][1] = end
                    else:
                        spans.append([start, end])
                attrs = {"spans":" ".join(f"{a}:{b}" for a, b in spans)}
                block = self.paras[i][3]
                if block is not None and block.localName in ("h1", "h2", "h3", "h4", "h5", "h6"):
                    attrs["tag"] = block.localName
                if i in labels:
                    attrs["label"] = labels[i]
                elem(part, "p", attrs)
        data = serialize(index)
        index.unlink()
        if len(data) > MAX_XML:
            raise ValueError("Silence index exceeds 32 MiB.")
        return data

    def visible_graphics(self, flags, contents):
        # Keep the complete lookup for older saved edits, including hidden pictures.
        targets = {entry["index"] for entry in contents if entry["index"] is not None}
        for i, info in self.caps.items():
            if info["file"] in self.covers:
                continue
            opening = i in targets or i == 0 or self.paras[i - 1][1] != self.paras[i][1]
            if not opening:
                prev = self.paras[i - 1][3]
                opening = (
                    (prev is not None and prev.localName in ("h1", "h2", "h3", "h4", "h5", "h6"))
                    or (i - 1 in targets and len(self.lines[i - 1]) <= 150)
                    or flags.get(i - 1, [""])[0] in ("Chapter", "Prologue", "Epilogue", "Part", "Interlude", "Subtitle")
                )
            if re.match(r"^(?:fig(?:ure)?\.?|plate|illustration|photo(?:graph)?|map|caption)"
                        r"(?:\s*\d|\s+[ivxlcdm]+\b|\s*[:.—–])", self.lines[i], re.I):
                continue
            if opening_graphic(self.details[i][1], info, opening):
                yield i, {k: v for k, v in info.items() if k != "preview"}

    def _contents_documents(self):
        """Resolve the same paragraph targets for navigation and label edits."""
        if not (self.nav or self.ncx):
            return
        ranges = {}
        start = 0
        for path, group in itertools.groupby(self.paras, key=lambda p: p[1]):
            end = start + sum(1 for _ in group)
            ranges[path] = range(start, end)
            start = end
        targets = {}
        for base, ncx in ((self.nav, False), (self.ncx, True)):
            if base not in self.docs:
                continue
            entries = []
            for title, link, depth, label in contents_items(self.docs[base], ncx):
                index = None
                if link:
                    try:
                        path = local(base, link)
                        fragment = unquote(urlsplit(link).fragment)
                    except ValueError:
                        path = None
                    if path in ranges:
                        if not fragment:
                            index = ranges[path].start
                        else:
                            if path not in targets:
                                targets[path] = paragraph_targets(self.docs[path], ranges[path], self.details)
                            index = targets[path].get(fragment)
                if not title and index is not None:
                    title = self.lines[index][:150]
                entries.append((dict(title=title or "Untitled", index=index,
                                     depth=depth, group=not link), label))
            yield base, entries

    def source_contents(self):
        """Return navigation data only. Never mutate the source TOC or create marks."""
        unresolved = []
        for _, items in self._contents_documents():
            entries = [entry for entry, label in items]
            if any(e["index"] is not None for e in entries):
                return entries
            if not unresolved:
                unresolved = entries
        return unresolved

    def chapter_suggestions(self, txt=False):
        flags = suggest(self.lines, txt)
        contents = [] if txt else self.source_contents()
        resolved = [e for e in contents if e["index"] is not None]
        # An earlier export of an unstructured book may have only a start link.
        if (not resolved or (len(resolved) == 1 and resolved[0]["index"] == 0
                and canonical(resolved[0]["title"]) in {canonical(self.title), "start", "beginning", "text"}
                and chapter_value(resolved[0]["title"]) is None)):
            contents = []
        numbered = self.numbered_chapters(flags, contents, txt)
        return flags, contents, numbered

    def numbered_chapters(self, flags, contents, txt=False):
        """Map standalone numbers to whether a chapter is already confirmed.

        Structure and sequencing rank suggestions. Only a matching contents
        destination, an existing chapter mark or user approval authorizes edits.
        """
        linked = {}
        for entry in contents:
            if entry["index"] is not None:
                linked.setdefault(entry["index"], []).append(canonical(entry["title"]))
        candidates = {}
        values = {}
        for i, (text, path, anchor, block) in enumerate(self.paras):
            tag = block.localName if block is not None else ""
            heading = tag in ("h1", "h2", "h3", "h4", "h5", "h6")
            start = not txt and (not i or self.paras[i - 1][1] != path)
            if not linked and heading and len(text) <= 150 and not text.startswith("#"):
                if i not in flags or flags[i][1] == "Short title or capitalized line":
                    flags[i] = ["Chapter", tag.upper() + " heading", not start and tag != "h1"]
            if len(text) > 40:
                continue
            value = chapter_value(text)
            if value is None:
                continue
            candidates[i] = False
            kind = block.getAttribute("data-cr-kind") if block is not None else ""
            node = anchor.parentNode
            while node.nodeType == Node.ELEMENT_NODE:
                if ("pagebreak" in node.getAttributeNS(OPS, "type").split()
                        or "doc-pagebreak" in node.getAttribute("role").split()
                        or (node.localName == "a" and node.hasAttribute("href") and i not in linked)):
                    break
                node = node.parentNode
            if node.nodeType == Node.ELEMENT_NODE or (kind and kind != "Chapter"):
                flags.pop(i, None)
                continue
            if kind == "Chapter" or any(chapter_link_matches(t, value) for t in linked.get(i, ())):
                candidates[i] = True
                flags[i] = ["Chapter", "Existing chapter mark" if kind else "Matching contents link", False]
                continue
            if i in linked:
                # A bare IV can be Part IV, a plate, or another non-chapter.
                flags.pop(i, None)
                continue
            flag = flags.get(i)
            if not flag or flag[0] != "Chapter":
                continue
            # The seven-line density check can reach past the printed list
            # into a real chapter separated from it by prose.
            if ("possible contents list" in flag[1] and not heading
                    and any(j in flags and flags[j][0] in ("Chapter", "Part", "Section")
                            for j in (i - 1, i + 1))):
                continue
            evidence = []
            if heading:
                evidence.append(tag.upper() + " heading")
            if start:
                evidence.append("file start")
            if not evidence and (re.fullmatch(r"\d{4}", text) or
                    (i and i + 1 < len(self.lines) and self.lines[i + 1][:1].islower()
                     and self.lines[i - 1][-1] not in ".!?…’”")):
                flags[i] = ["Chapter", "Possible page number or year", True]
                continue
            values[i] = value
            flags[i] = ["Chapter", " · ".join(evidence) or "Standalone number", not evidence]

        for a, b in itertools.pairwise(values):
            if b > a + 1 and values[b] == values[a] + 1:
                for index in (a, b):
                    if "numbering sequence" not in flags[index][1]:
                        flags[index][1] += " · numbering sequence"
                        flags[index][2] = False
        return candidates

    def apply_edits(self, edits):
        prefixed = {}
        for idx, change in edits.items():
            i = int(idx)
            if i < 0 or i >= len(self.lines):
                raise ValueError("Invalid paragraph number.")
            old, path, anchor, block = self.paras[i]
            text = clean(change["text"])
            if not text or re.search(r"[\x00-\x1f\ufffe\uffff]", text) or len(text) > len(old) + 16384:
                raise ValueError("A correction must leave one nonempty paragraph.")
            pieces, pic = self.details[i]
            if (change.get("autoChapter") and text == "CHAPTER " + old
                    and chapter_value(old) is not None):
                prefixed[i] = old
                if block is not None and block.getAttribute("data-cr-toc") == old:
                    block.setAttribute("data-cr-toc", text)
            if change.get("remove"):
                if i not in self.caps or pic is None:
                    raise ValueError("The opening graphic could not be identified safely.")
                if self.caps[i]["file"]:
                    self.removed_images.add(self.caps[i]["file"])
                remove_graphic(pic)
            # Keep punctuation inside its original formatting and link, even
            # when a heading is also changed or punctuation is repeated.
            count = change.get("autoBang", 0)
            if type(count) is int and 0 < count <= len(old) and not change.get("bangBase"):
                unescape_exclamations(pieces, count)
                old = clean("".join(node.data for node in pieces))
            if "beforeWords" in change:
                base = change["beforeWords"] or old
                edit_nodes(pieces, old, base)
                apply_contractions(pieces, text)
            else:
                edit_nodes(pieces, old, text)
            anchor = next(x for x in pieces if x.data.strip())
            self.paras[i] = (text, path, anchor, block)
            self.lines[i] = text
            self.edited.add(path)
        if prefixed:
            # Keep the original links, nesting, custom labels and inline markup.
            # Update a bare label only at its own edited destination.
            for base, items in self._contents_documents():
                for entry, label in items:
                    i = entry["index"]
                    if i not in prefixed or label is None or clean(plain(label)) != prefixed[i]:
                        continue
                    edit_nodes(list(text_nodes(label)), prefixed[i], self.lines[i])
                    self.edited.add(base)

    def unused_images(self, changes):
        """Discard only assets with no remaining use. Keep shared art and covers."""
        candidates = set(self.removed_images)
        if not candidates:
            return set()
        items = {}
        cover_ids = {
            m.getAttribute("content")
            for m in tags(self.meta, "meta")
            if m.getAttribute("name") == "cover"
        }
        for item in tags(self.man, "item"):
            ref = item.getAttribute("href")
            if re.match(r"^(?:[\w+.-]+:|//)", ref):
                continue
            path = local(self.opath, ref)
            if path in candidates:
                if (
                    "cover-image" in item.getAttribute("properties").split()
                    or item.getAttribute("id") in cover_ids
                    or not item.getAttribute("media-type").startswith("image/")
                ):
                    candidates.discard(path)
                else:
                    items[path] = item
        candidates.intersection_update(items)
        with zipfile.ZipFile(io.BytesIO(self.raw)) as z:
            for name in z.namelist():
                if not candidates:
                    break
                if name == self.opath:
                    continue
                if posixpath.splitext(name)[1].lower() in (
                    ".jpg",
                    ".jpeg",
                    ".webp",
                    ".png",
                    ".gif",
                    ".avif",
                    ".woff",
                    ".woff2",
                    ".otf",
                    ".ttf",
                ):
                    continue
                data = changes[name] if name in changes else z.read(name)
                content = unquote(data.decode("utf-8", "replace"))
                for path in list(candidates):
                    filename = posixpath.basename(path)
                    if filename in content or escape(filename) in content:
                        # "review-cover.png" is not a reference to "cover.png".
                        if path not in self.covers or any(re.search(r"(?<![\w.-])" + re.escape(f), content)
                                                          for f in (filename, escape(filename))):
                            candidates.discard(path)
        for path in list(candidates):
            item = items[path]
            key = item.getAttribute("id")
            if any(
                e.getAttribute("fallback") == key
                or e.getAttribute("refines") == "#" + key
                or e.getAttribute("idref") == key
                or (
                    e.localName in ("reference", "link")
                    and posixpath.basename(path) in unquote(e.getAttribute("href"))
                )
                for e in tags(self.opf, "*")
            ):
                candidates.discard(path)
            else:
                remove(item)
        return candidates

    def add_item(self, base, ext, mime, nav=False):
        ids = strings(self.opf)
        key = unique(ids, "review-" + base)
        folder = posixpath.dirname(self.opath)
        filename = posixpath.join(folder, "review-" + base + ext)
        k = 1
        while filename in self.names:
            k += 1
            filename = posixpath.join(folder, "review-" + base + str(k) + ext)
        self.names.add(filename)
        attrs = {"id": key, "media-type": mime, "href": href(self.opath, filename)}
        if nav:
            attrs["properties"] = "nav"
        elem(self.man, "item", attrs)
        return filename, key

    def navigation(self, toc, changes):
        if self.v3 or self.nav:
            if not self.nav:
                self.nav, _ = self.add_item("contents", ".xhtml", "application/xhtml+xml", True)
            doc = self.docs.get(self.nav) or xml(xhtml("Contents", ""))
            body = first(doc, "body")
            nav = contents_nav(body)
            if nav is None:
                nav = elem(body, "nav")
                elem(nav, "h1", text="Contents")
            if not nav.getAttributeNS(OPS, "type"):
                nav.setAttribute("xmlns:epub", OPS)
                nav.setAttribute("epub:type", "toc")
            lists = [
                n for n in nav.childNodes if n.nodeType == Node.ELEMENT_NODE and n.localName == "ol"
            ]
            ol = lists[0] if lists else elem(nav, "ol")
            clear(ol)
            for extra in lists[1:]:
                nav.removeChild(extra)
            for title, path, anchor in toc:
                elem(
                    elem(ol, "li"),
                    "a",
                    {"href": href(self.nav, path) + "#" + quote(anchor, safe="")},
                    title,
                )
            changes[self.nav] = serialize(doc)
        if self.ncx or not self.v3:
            if not self.ncx:
                self.ncx, self.ncx_id = self.add_item("toc", ".ncx", "application/x-dtbncx+xml")
            self.spine.setAttribute("toc", self.ncx_id)
            doc = self.docs.get(self.ncx)
            if doc is None:
                doc = xml(
                    f'<ncx xmlns="{NCX}" version="2005-1"><head/><docTitle/><navMap/></ncx>'.encode()
                )
                ids = tags(self.meta, "identifier")
                ident = next(
                    (
                        x
                        for x in ids
                        if x.getAttribute("id") == self.pkg.getAttribute("unique-identifier")
                    ),
                    None,
                )
                uid = plain(ident if ident is not None else first(self.meta, "identifier"))
                for name, val in (
                    ("uid", uid),
                    ("depth", "1"),
                    ("totalPageCount", "0"),
                    ("maxPageNumber", "0"),
                ):
                    elem(first(doc, "head"), "meta", {"name": "dtb:" + name, "content": val})
                elem(first(doc, "docTitle"), "text", text=self.title)
            navmap = first(doc, "navMap")
            for n in list(tags(navmap, "navPoint")):
                if n.parentNode == navmap:
                    navmap.removeChild(n)
            used = strings(doc)
            for m in tags(doc, "meta"):
                if m.getAttribute("name") == "dtb:depth":
                    m.setAttribute("content", "1")
            # Preserve any page list. Avoid reusing playOrder values from the old TOC.
            ordered = not tags(doc, "pageTarget") and not tags(doc, "navTarget")
            for i, (title, path, anchor) in enumerate(toc, 1):
                attrs = {"id": unique(used, "review-point-" + str(i))}
                if ordered:
                    attrs["playOrder"] = str(i)
                point = elem(navmap, "navPoint", attrs)
                elem(elem(point, "navLabel"), "text", text=title)
                elem(point, "content", {"src": href(self.ncx, path) + "#" + quote(anchor, safe="")})
            changes[self.ncx] = serialize(doc)
        changes[self.opath] = serialize(self.opf)

    def fill_metadata(self, marks, txt):
        """Use confirmed paragraphs only. Existing publication fields take priority."""
        values = {}
        for i, (kind, _, _) in sorted(marks.items()):
            if kind in IDENTITY:
                text = re.sub(r"^(?:(?:book )?(?:title|subtitle)|author|series|publisher|edition|publication date)\s*:\s*",
                              "", self.lines[i], flags=re.I)
                if kind == "Author":
                    text = re.sub(r"^(?:written )?by\s+", "", text, flags=re.I)
                if kind == "Publisher":
                    text = re.sub(r"^published by\s+", "", text, flags=re.I)
                if text and text not in values.setdefault(kind, []):
                    values[kind].append(text)
        if not values:
            return
        dc = "http://purl.org/dc/elements/1.1/"
        if not self.meta.hasAttribute("xmlns:dc"):
            self.meta.setAttribute("xmlns:dc", dc)
        ids = strings(self.opf)

        def add_dc(name, value):
            el = self.opf.createElementNS(dc, "dc:" + name)
            self.meta.appendChild(el)
            el.appendChild(self.opf.createTextNode(value))
            return el

        def refine(el, prop, value):
            ref = el.getAttribute("id") or unique(ids, "review-meta")
            el.setAttribute("id", ref)
            elem(self.meta, "meta", {"refines": "#" + ref, "property": prop}, value)

        def fill(el, name, value):
            if el is None:
                return add_dc(name, value)
            clear(el)
            el.appendChild(self.opf.createTextNode(value))
            return el

        title = main_title(self.meta)
        if values.get("Book title") and (txt or title is None or not plain(title).strip()):
            self.title = values["Book title"][0]
            title = fill(title, "title", self.title)
        if self.v3 and values.get("Book subtitle"):
            subtitle = next((t for t in tags(self.meta, "title")
                             if refinement(t, "title-type") == "subtitle"), None)
            if subtitle is None and title is not None and len(tags(self.meta, "title")) == 1:
                if not refinement(title, "title-type"):
                    refine(title, "title-type", "main")
                refine(add_dc("title", values["Book subtitle"][0]), "title-type", "subtitle")
            elif subtitle is not None and not plain(subtitle).strip():
                fill(subtitle, "title", values["Book subtitle"][0])
        for kind, name in (("Author", "creator"), ("Publisher", "publisher"), ("Copyright", "rights")):
            existing = tags(self.meta, name)
            if not any(plain(el).strip() for el in existing):
                for n, value in enumerate(values.get(kind, [])):
                    fill(existing[n] if n < len(existing) else None, name, value)
        dates = tags(self.meta, "date")
        if values.get("Publication date") and not any(plain(el).strip() for el in dates):
            date = re.search(r"\b\d{4}(?:-\d{2}(?:-\d{2})?)?\b", values["Publication date"][0])
            if date:
                try:
                    time.strptime(date[0], ("%Y", "%Y-%m", "%Y-%m-%d")[date[0].count("-")])
                except ValueError:
                    pass
                else:
                    fill(dates[0] if dates else None, "date", date[0])
        if not any("isbn" in plain(e).lower() or e.getAttribute("opf:scheme").lower() == "isbn"
                   or re.fullmatch(r"[\d -]{9,22}[\dxX]", plain(e)) for e in tags(self.meta, "identifier")):
            for code in values.get("ISBN", []):
                code = re.sub(r"^isbn(?:[- ]?1[03])?\s*:?\s*", "", code, flags=re.I)
                code = re.sub(r"[\s-]", "", code).upper()
                if re.fullmatch(r"(?:\d{9}[\dX]|97[89]\d{10})", code):
                    nums = [10 if d == "X" else int(d) for d in code]
                    if (len(nums) == 10 and sum((10-i)*n for i,n in enumerate(nums)) % 11 == 0) or (
                        len(nums) == 13 and sum((1 if i%2 == 0 else 3)*n for i,n in enumerate(nums)) % 10 == 0
                    ):
                        add_dc("identifier", "urn:isbn:" + code)
                        break
        metadata = tags(self.meta, "meta")
        props = {el.getAttribute("property") for el in metadata}
        legacy = {el.getAttribute("name"): el for el in metadata if el.hasAttribute("name")}
        collections = [el for el in metadata if el.getAttribute("property") == "belongs-to-collection"]
        series = next((el for el in collections if refinement(el, "collection-type") == "series"),
                      next((el for el in collections if not refinement(el, "collection-type")), None))
        if values.get("Series") and series is None and "calibre:series" not in legacy:
            if self.v3:
                series = elem(self.meta, "meta", {"property":"belongs-to-collection"}, values["Series"][0])
                refine(series, "collection-type", "series")
            else:
                legacy["calibre:series"] = elem(self.meta, "meta", {
                    "name":"calibre:series", "content":values["Series"][0]})
        if values.get("Volume") and "calibre:series_index" not in legacy:
            number = re.search(r"\b(\d+(?:\.\d+)?|[ivxlcdm]+)\b", values["Volume"][0], re.I)
            if number:
                position = number[0] if number[0][0].isdigit() else chapter_value(number[0])
                if position and series is not None and not refinement(series, "group-position"):
                    refine(series, "group-position", str(position))
                elif position and series is None and "calibre:series" in legacy:
                    elem(self.meta, "meta", {"name":"calibre:series_index", "content":str(position)})
        if self.v3 and values.get("Edition") and "schema:bookEdition" not in props:
            elem(self.meta, "meta", {"property":"schema:bookEdition"}, values["Edition"][0])

    def add_section_links(self, additions, changes):
        """Insert links in reading order without flattening the existing navigation."""
        starts = {}
        for i, (_, path, _, _) in enumerate(self.paras):
            starts.setdefault(path, []).append(i)
        targets = {}

        for base, ncx in ((self.nav, False), (self.ncx, True)):
            if base not in self.docs:
                continue
            doc = self.docs[base]
            nav = first(doc, "navMap") if ncx else contents_nav(doc)
            if not nav:
                raise ValueError("Cannot safely add links to this contents page.")
            root = nav if ncx else first(nav, "ol")
            used = strings(doc)

            def position(link):
                try:
                    path = local(base, link)
                    fragment = unquote(urlsplit(link).fragment)
                except ValueError:
                    return None
                if path not in starts:
                    return None
                if not fragment:
                    return starts[path][0]
                if path not in targets:
                    ix = range(starts[path][0], starts[path][-1] + 1)
                    targets[path] = paragraph_targets(self.docs[path], ix, self.details)
                return targets[path].get(fragment)

            links = []
            for item, link in contents_items(doc, ncx, nodes=True):
                index = position(link) if link else None
                if index is not None:
                    links.append((index, item))
            for i, title, path, anchor in additions:
                if any(k == i for k, _ in links):
                    continue
                following = next((node for k, node in links if k > i), None)
                parent = following.parentNode if following else root
                dest = href(base, path) + ("#" + quote(anchor, safe="") if anchor else "")
                if ncx:
                    props = {"id": unique(used, "review-section-" + str(i + 1))}
                    # NCX page and navigation links share playOrder values.
                    ordered = []
                    for kind in ("navPoint", "pageTarget", "navTarget"):
                        for n in tags(doc, kind):
                            value = n.getAttribute("playOrder")
                            if value.isdecimal():
                                ordered.append((int(value), n))
                    if ordered:
                        rank = next((v for v, n in ordered if n is following),
                                    max(v for v, _ in ordered) + 1)
                        for v, n in ordered:
                            if v >= rank:
                                n.setAttribute("playOrder", str(v + 1))
                        props["playOrder"] = str(rank)
                    item = elem(parent, "navPoint", props)
                    elem(elem(item, "navLabel"), "text", text=title)
                    elem(item, "content", {"src":dest})
                else:
                    item = elem(parent, "li")
                    elem(item, "a", {"href":dest}, title)
                if following:
                    parent.insertBefore(item, following)
            changes[base] = serialize(doc)

    def export(self, marks, *, options=None, txt=False, preserve=False, ranges=None, sections=None, cover=None):
        # Reparse for each export so editing decisions never alters the input.
        used = {}
        # Navigation labels have no paragraph rows to verify against the spine.
        touched = self.edited - {self.nav, self.ncx}
        changes = {name: serialize(self.docs[name]) for name in self.edited - touched}
        toc = []
        original_by_doc = {}
        for value, path, _, _ in self.paras:
            original_by_doc.setdefault(path, []).append(value)
        self.fill_metadata(marks, txt)
        options = options or {}
        ranges = validate_ranges(self.embedded_ranges if ranges is None else ranges, len(self.lines))
        # The independent ranges are a union. Preserve separate records for editing.
        manual = bytearray(len(self.lines))
        stop = -1
        for a, b in sorted(ranges):
            start = max(stop + 1, a)
            if start <= b:
                manual[start:b + 1] = b"\1" * (b + 1 - start)
                stop = b
        flat = txt or self.flat_review
        if flat and (marks or ranges or self.flat_review):
            path = self.paras[0][1]
            first(self.docs[path], "body").setAttribute("data-chapter-review", "1")
            touched.add(path)
            end, speak = -1, True
            for j, (_, _, _, paragraph) in enumerate(self.paras):
                if paragraph is None:
                    raise ValueError("Cannot identify a paragraph in this reviewed text edition.")
                if txt and j in marks:
                    opt = options.get(j, {})
                    speak = opt.get("speak", DEFAULTS[marks[j][0]]["speak"])
                    end = opt.get("end", j)
                if manual[j] or (j <= end and not speak):
                    paragraph.setAttribute("data-cr-silent", "1")
                elif paragraph.hasAttribute("data-cr-silent"):
                    paragraph.removeAttribute("data-cr-silent")
        labels = {}
        if ranges and not flat:
            for entry in self.source_contents():
                if entry["index"] is not None:
                    labels.setdefault(entry["index"], entry["title"])
        new_labels = {}
        for i, (kind, label, keep) in sorted(marks.items()):
            opt = options.get(i, {})
            include = opt.get("toc", DEFAULTS[kind]["toc"]) and not preserve
            text, name, anchor, block = self.paras[i]
            doc = self.docs[name]
            if not txt and keep and not include:
                continue
            if name not in used:
                used[name] = strings(doc)
            touched.add(name)
            if block is None:
                parent = anchor.parentNode
                tag = (parent.prefix + ":" if parent.prefix else "") + "span"
                block = doc.createElementNS(parent.namespaceURI, tag)
                parent.insertBefore(block, anchor)
                block.appendChild(anchor)
            if txt:
                block.setAttribute("data-cr-kind", kind)
                if include:
                    block.setAttribute("data-cr-toc", label or text)
            if not keep:
                level = {"Section": "h2", "Subsection": "h3"}.get(kind, "h1")
                if block.localName in HEADABLE and (kind in HEADINGS or block.localName.startswith("h")):
                    tag = (block.prefix + ":" if block.prefix else "") + (level if kind in HEADINGS else "p")
                    doc.renameNode(block, block.namespaceURI, tag)
                rule = STYLES.get(kind)
                if kind in HEADINGS and block.localName == "span":
                    rule = "font-weight:bold; font-size:1.25em"
                classes = block.getAttribute("class").split()
                role_class = "review-" + re.sub(r"[^a-z]+", "-", kind.lower()).strip("-")
                if role_class not in classes:
                    block.setAttribute("class", " ".join([*classes, role_class]))
                if rule:
                    style = block.getAttribute("style").rstrip(" ;")
                    if not style.endswith(rule):
                        block.setAttribute("style", (style + "; " if style else "") + rule)
            if not include:
                continue
            ref = block.getAttribute("id")
            if not ref:
                ref = unique(used[name], "review-" + str(i + 1))
                block.setAttribute("id", ref)
            toc.append((label or text, name, ref))
            new_labels[i] = label or text
        additions = []
        for i, title in sorted((sections or {}).items()):
            if i in new_labels:
                continue
            _, name, anchor, block = self.paras[i]
            ref = ""
            if self.flat_review and block is not None:
                block.setAttribute("data-cr-toc", title)
                touched.add(name)
            if i and self.paras[i-1][1] == name:
                # A file-level destination is sufficient at a spine break.
                if block is None or self.paras[i-1][3] is block:
                    parent = anchor.parentNode
                    tag = (parent.prefix + ":" if parent.prefix else "") + "span"
                    block = self.docs[name].createElementNS(parent.namespaceURI, tag)
                    parent.insertBefore(block, anchor)
                    block.appendChild(anchor)
                ref = block.getAttribute("id")
                if not ref:
                    ref = unique(strings(self.docs[name]), "review-section-" + str(i+1))
                    block.setAttribute("id", ref)
                touched.add(name)
            additions.append((i, title, name, ref))
        if additions and (toc or not (self.nav or self.ncx)):
            by_index = dict(zip(sorted(new_labels), toc))
            for i, title, name, ref in additions:
                if not ref:
                    body = first(self.docs[name], "body")
                    if not body.getAttribute("id"):
                        body.setAttribute("id", unique(strings(self.docs[name]), "review-start"))
                        touched.add(name)
                    ref = body.getAttribute("id")
                by_index[i] = (title, name, ref)
                new_labels[i] = title
            toc = [by_index[i] for i in sorted(by_index)]
            additions = []
        if additions:
            self.add_section_links(additions, changes)
            labels.update({i:title for i, title, _, _ in additions})
        for name in touched:
            content = serialize(self.docs[name])
            # An HTML5 doctype in a legacy EPUB 2 is not an XHTML 1.1 doctype.
            if (
                not self.v3
                and self.docs[name].doctype is not None
                and not self.docs[name].doctype.publicId
            ):
                content = content.replace(
                    b"<!DOCTYPE html>",
                    b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
                    b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">',
                    1,
                )
            changes[name] = content
        if toc:
            self.navigation(toc, changes)
        elif (not self.nav and self.v3) or (not self.v3 and not self.ncx):
            # A flat source may lack navigation. Give it one valid starting link.
            if not self.paras:
                raise ValueError("No text in the book.")
            name = self.paras[0][1]
            body = first(self.docs[name], "body")
            if not body.getAttribute("id"):
                body.setAttribute("id", unique(strings(self.docs[name]), "review-start"))
            changes[name] = serialize(self.docs[name])
            self.navigation([(self.title, name, body.getAttribute("id"))], changes)
        if cover is not None:
            cover_name = self.set_cover(cover, changes)
        skip = self.unused_images(changes)
        if ranges and not flat:
            name = self.range_file or self.add_item("silence", ".xml", "application/xml")[0]
            changes[name] = self.silence_index(ranges, new_labels or labels)
        elif self.range_item is not None:
            remove(self.range_item)
            skip.add(self.range_file)
        update_modified(self.opf)
        changes[self.opath] = serialize(self.opf)
        for name, blob in changes.items():
            test = xml(blob)
            if name in touched:
                before = original_by_doc[name]
                after = [p[0] for p in paragraphs(test)]
                if before != after:
                    raise ValueError(f"Paragraph verification failed for {name}. No EPUB written.")
            test.unlink()
        if cover is not None:
            changes[cover_name] = cover
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(self.raw)) as orig, zipfile.ZipFile(output, "w") as z:
            z.writestr("mimetype", MIME, compress_type=zipfile.ZIP_STORED)
            z.comment = orig.comment
            for e in orig.infolist():
                if e.filename == "mimetype" or e.filename in skip:
                    continue
                if e.filename in changes:
                    z.writestr(e.filename, changes.pop(e.filename), compress_type=zipfile.ZIP_DEFLATED)
                else:
                    z.writestr(e.filename, orig.read(e), compress_type=e.compress_type)
            for name, blob in changes.items():
                z.writestr(name, blob, compress_type=zipfile.ZIP_DEFLATED)
        with zipfile.ZipFile(io.BytesIO(output.getvalue())) as check:
            if check.testzip():
                raise ValueError("EPUB integrity check failed.")
        return output.getvalue()


def markdown(lines, marks):
    result = []
    for i, line in enumerate(lines):
        if i in marks:
            kind, label, keep = marks[i]
            if kind == "Scene break" and not keep:
                line = "* * *"
            elif kind == "Subtitle" and not keep:
                line = "*" + re.sub(r"([\\*])", r"\\\1", line) + "*"
            elif not keep and kind in ("Book subtitle", "Epigraph", "Illustration caption"):
                line = "*" + line + "*"
            elif kind == "Block quotation" and not keep:
                line = "> " + line
            elif kind in HEADINGS or kind == "Book title":
                prefix = {"Section":"## ", "Subsection":"### "}.get(kind, "# ")
                if not keep:
                    line = prefix + re.sub(r"^#{1,6}\s+", "", line)
        result.append(line)
    return ("\n\n".join(result) + "\n").encode("utf-8")


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Chapter Review</title>
<style>
:root{color-scheme:dark;--bg:#10171f;--card:#19232f;--line:#394858;--ink:#f2f6fc;--muted:#becbda;--mint:#79e0c6;--warm:#f5c67d;--size:22px}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.45 system-ui,"Segoe UI",sans-serif}
h1,h2,p{margin:0}h1{font-size:clamp(32px,4vw,48px);line-height:1.16;letter-spacing:-.025em}
button,input,select{font:inherit;border-radius:8px;border:1px solid #53687d;background:#202e3d;color:var(--ink);padding:.54em .78em;min-width:0}
input::placeholder{color:#b7c5d6;opacity:1}button,select,input[type=checkbox]{cursor:pointer}button{font-weight:600}button:hover:not(:disabled),select:hover{border-color:var(--mint);background:#304458}
button:disabled{opacity:.45;cursor:default}
button.primary{background:var(--mint);border-color:var(--mint);color:#082b29}button.primary:hover:not(:disabled){background:#aff7dd}
:focus-visible{outline:3px solid var(--warm);outline-offset:3px}
[hidden]{display:none!important}.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.grow{flex:1;min-width:0}
.fine,small{color:var(--muted);font-size:.94rem}
.label{color:var(--mint);font-size:.87rem;font-weight:750;text-transform:uppercase;letter-spacing:.115em}
#home{margin:9vh auto;width:min(710px,93vw);padding:2.5rem;border:1px solid var(--line);border-radius:20px;background:var(--card)}
#home h1{margin:16px 0 20px}#home p{margin:16px 0;max-width:60ch}
#home .bar{margin:22px 0}#home.drag{outline:3px dashed var(--mint)}
hr{border:0;border-top:1px solid var(--line);margin:24px 0}
#workspace{height:100dvh;display:grid;grid-template-rows:auto minmax(0,1fr)}
header{padding:14px 24px;border-bottom:1px solid var(--line);background:var(--card)}
#bookTitle{font-size:1.14rem;max-width:48vw;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.split{display:grid;grid-template-columns:clamp(295px,27vw,408px) minmax(0,1fr);min-height:0}
aside{border-right:1px solid var(--line);display:flex;flex-direction:column;min-height:0;background:#141d28}
.filters{display:grid;gap:10px;padding:16px;border-bottom:1px solid var(--line)}.filters select,.filters input{width:100%}
#filter{font-weight:600}#queue{position:relative;overflow:auto;flex:1;padding:8px;scrollbar-gutter:stable}
.row{display:block;width:100%;background:transparent;text-align:left;padding:12px;border:1px solid transparent;font-weight:500;line-height:1.3}
.row span{display:block;text-overflow:ellipsis;overflow:hidden;white-space:nowrap}
.row small{display:block;margin-bottom:5px;font-size:.84rem}
.row[aria-current=true]{background:#1d4142;border-color:var(--mint)}.ok{color:var(--mint)}.weak{color:var(--warm)}

#pager button{padding:4px 12px}
main{display:flex;flex-direction:column;min-height:0;min-width:0}
#reader{overflow-y:auto;flex:1;min-height:0;scrollbar-gutter:stable;padding:12px clamp(18px,4vw,72px)}
#reader article{margin:auto;max-width:82ch}
.para{display:block;width:100%;background:none;border:1px solid transparent;padding:12px 18px;border-radius:10px;color:#dce4ef;text-align:left;position:relative;overflow-wrap:anywhere;font:400 var(--size)/1.5 Georgia,"Times New Roman",serif}
.para small{font:600 .82rem/1.4 system-ui,sans-serif;display:block;margin-bottom:6px;color:#aebed2}
.para.current{margin:9px 0;background:#173936;color:#f5fffc;border:1px solid var(--mint);border-left:5px solid var(--mint);font-size:calc(var(--size) * 1.13);font-weight:600}
.para.current small{color:var(--mint);font-size:.91rem}
#wordPanel{padding:14px 20px;background:var(--card);border-top:1px solid var(--line);display:grid;gap:12px}
#wordPanel strong{font-size:1.25rem;color:var(--mint)}
#context mark{color:#201805;background:#ffda8b;border-radius:.16em;padding:0 .08em}
#decision{max-height:52vh;overflow:auto;padding:12px 20px;border-top:1px solid var(--line);background:var(--card);display:grid;gap:10px}
#decision label{font-size:.94rem;color:var(--muted)}#decision label>*:not(input[type=checkbox]){display:block;width:100%;margin-top:4px;color:var(--ink);font-size:1.03rem}
input[type=checkbox]{width:18px;height:18px;accent-color:var(--mint);vertical-align:middle}
#status{margin-left:auto}#why{overflow-wrap:anywhere}
dialog{background:var(--card);color:var(--ink);border:1px solid var(--line);border-radius:14px;width:min(550px,94vw);padding:26px}
dialog::backdrop{background:#040911bf}dialog p{margin:16px 0}
#ranges{max-height:13vh;overflow:auto}#outline{max-height:24vh;overflow:auto;padding-left:28px;overflow-wrap:anywhere}
#outline li{padding:.22em .1em}#outline small{margin-left:.65em}
@media(max-width:950px){.split{grid-template-columns:270px minmax(0,1fr)}#decision{padding:10px}header{padding:10px}#toolbar{padding:8px}#reader{padding:8px}#status{margin:0}}
@media(max-width:750px){.split{display:block;overflow:auto}#workspace{height:auto}#bookTitle{max-width:77vw}aside{max-height:340px;border-bottom:1px solid var(--line)}#reader{overflow:visible}main{overflow:visible}#decision{position:sticky;bottom:0;z-index:2}.filters{padding:8px}#home{padding:20px}#decision label.grow{flex-basis:180px}body{font-size:16px}}
#views{display:inline-flex;border:1px solid #586e82;border-radius:9px;padding:3px;gap:2px;background:#101720}
#views button{color:#cbd7e6;background:transparent;border:0;padding:.32em .77em;border-radius:6px}
#views button[aria-selected=true]{background:#22514c;color:#abffea}
#views button[aria-selected=false]:hover{background:#354659}
#rawPanel{display:flex;flex-direction:column;min-height:0;flex:1}
#rawScroll{flex:1;overflow:auto;min-height:0;overflow-anchor:none;scrollbar-gutter:stable;padding:12px clamp(8px,2.8vw,48px)}
#rawBook{max-width:86ch;margin:auto}
#rawBook p{position:relative;margin:0 0 0 4rem;border-left:4px solid transparent;padding:.42em .75em;cursor:text;overflow-wrap:anywhere;font:400 var(--size)/1.55 Georgia,"Times New Roman",serif}
#rawBook p::before{content:attr(data-n);white-space:nowrap;position:absolute;right:calc(100% + .7rem);top:calc(.42em + 6px);font:500 .92rem/1.5 system-ui,sans-serif;font-variant-numeric:tabular-nums;color:#a4b8ce;cursor:pointer}
#rawBook p:hover{background:#1c2c3b}
#rawBook p[aria-current=true]{background:#173936;border-left-color:var(--mint);color:#f5fffc}
#rawBook p[aria-current=true]::before{font-weight:750;color:var(--mint)}
#rawActions{background:var(--card);padding:12px 18px;border-top:1px solid var(--line)}
#rawActions span{flex:1 1 240px}
#returnList{font-size:.94rem;white-space:normal;text-align:left;color:var(--mint)}
@media(max-width:750px){#rawScroll{flex:none;height:60dvh;min-height:220px}#rawActions{padding:10px}#rawBook p{margin-left:3rem}#rawBook p::before{font-size:.78rem}#rawActions span{flex-basis:100%}}
#rawBook p.edited{box-shadow:inset 3px 0 var(--warm);background-color:#322e26}
#rawBook p.edited[aria-current=true]{background-color:#1c403c}

#saved{overflow-wrap:anywhere}
#editor{width:min(760px,95vw);max-height:94dvh;overflow:auto}
#editor h2{margin-bottom:12px}
#editText{display:block;width:100%;box-sizing:border-box;resize:vertical;white-space:pre-wrap;overflow:auto;overflow-wrap:anywhere;min-height:7rem;height:clamp(140px,24vh,300px);padding:.7em;color:var(--ink);background:#0e1720;border:1px solid #7890a6;border-radius:8px;margin:8px 0 12px;font:400 var(--size)/1.52 Georgia,serif}
#originalBox{margin:12px 0}#originalBox summary{cursor:pointer}
#originalText{max-height:22vh;overflow:auto;overflow-wrap:anywhere}
#capPanel{padding:10px 14px;background:#263340;margin:12px 0;border-radius:10px}
.openingGraphic{display:inline-block;vertical-align:middle;object-fit:contain;max-width:min(7em,45%);height:2.6em;min-width:1em;margin:4px .12em 4px 4px;background:white;color:#111;border-radius:3px}
#editText .openingGraphic{height:3.5em;cursor:pointer}
#editText .openingGraphic.selected{outline:4px solid var(--mint);outline-offset:1px;background:#acf5ee}
#editError{margin:8px 0}
#rawActions span{flex:1 1 155px}
#revert{margin-right:auto}
#editsHelp{margin-bottom:10px}
#navTabs,#chapterSteps{display:grid;grid-template-columns:1fr 1fr;gap:5px;padding:10px 12px}
#navTabs{border-bottom:1px solid var(--line)}
#navTabs button,#chapterSteps button{font-size:1rem;padding:.45em .2em}
#chapterSteps button{line-height:1.25;text-wrap:balance}
#navTabs [aria-selected=false]{background:transparent;border-color:transparent;color:var(--muted)}
#navTabs [aria-selected=true]{background:#22514c;color:#abffea;border-color:#478b80}
#listPane,#contentsPane{display:flex;flex-direction:column;flex:1;min-height:0}
#contentsSource{padding:0 15px 9px;border-bottom:1px solid var(--line)}
#contentsList{flex:1;min-height:0;position:relative;overflow:auto;padding:8px;scrollbar-gutter:stable}
#contentsList .row{overflow-wrap:anywhere;padding:10px 8px 10px calc(10px + var(--indent));line-height:1.38}
#contentsList .row[aria-current=true]{color:#bffbed;font-weight:650}
#contentsList .row small{margin:4px 0 0}
#contentsList .section{font-weight:700;color:var(--mint)}
#contentsList .missing{color:var(--muted)}
#contentsList .fine{padding:12px}
#pager{padding:5px 16px}
@media(max-width:750px){aside{height:365px;max-height:365px}#listPane .filters{max-height:160px;overflow:auto}}
#paragraphBar{padding:8px 22px;gap:8px;background:#152332;border-bottom:1px solid var(--line)}
#paragraphBar label{cursor:pointer;white-space:nowrap;margin-right:4px}
#location{flex:1 1 170px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#sectionName{width:100%;margin:6px 0 14px}
.boundary{border-top:2px solid var(--mint)!important}
.boundary:before{content:attr(data-boundary);display:block;color:var(--mint);font:600 .9rem system-ui;padding:4px 0;overflow-wrap:anywhere}
#rawBook p.boundary:before{content:attr(data-n);color:var(--mint)}
#rawBook .breakLabel:before{content:attr(data-text)}
#rawBook .breakLabel{display:block;font:600 .91rem system-ui;color:var(--mint);margin:4px 0}
.row.unlisted{color:var(--warm);font-weight:500}
#silenceDialog{width:min(810px,96vw);max-height:92dvh;overflow:auto}
#limits{display:grid;grid-template-columns:1fr 1fr;gap:18px;margin-bottom:14px}
#limits label{display:block;font-weight:600}#limits input{width:100%;margin:6px 0}
#limits .fine{overflow-wrap:anywhere;min-height:3em}
#rangeMessage{min-height:1.6em;margin-top:7px}
#rangeList{max-height:32vh;overflow:auto;margin:0 0 14px}
.rangeEntry{padding:12px 4px;border-top:1px solid var(--line)}
.rangeEntry small{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#rangeTotal{margin:8px 0;font-size:1.05em}
#markEnd,#markStart:has(+ #markEnd:not([hidden])){color:var(--warm);border-color:var(--warm)}
.silentRange::after{content:'Silent';display:inline-block;margin-left:.6em;padding:.05em .42em;color:var(--warm);border:1px solid #ab8452;border-radius:5px;font:600 .88rem system-ui;vertical-align:middle}
@media(max-width:600px){#limits{grid-template-columns:1fr}.rangeEntry .grow{flex-basis:100%}}
/* Workspace sizing. The text pane takes all free space. */
header{padding:8px 16px}
header button,#tools button,#tools input,.filters select,#all,#rawActions button,#decision button,#decision input,#decision select,#wordPanel button,#ruleEdit{padding:.32em .58em;font-size:1rem}
#saved{color:var(--muted)}
#notice{color:var(--warm);overflow-wrap:anywhere}
#notice::before{content:" · "}
#jumpForm button:focus-visible,#toolbar button:focus-visible{outline-offset:1px}
#position:empty{display:none}
#bookTitle{max-width:100%}
#tools{display:grid;gap:8px;padding:12px;border-bottom:1px solid var(--line)}
#tools>*{width:100%;min-width:0}
#jumpForm{flex-wrap:nowrap;gap:7px;font-size:1rem;color:var(--muted)}
#number{width:5rem;font-variant-numeric:tabular-nums}
#returnList{overflow-wrap:anywhere}
#navTabs,#chapterSteps{padding:8px 10px}
#chapterSteps button{padding:.45em .15em;font-size:.96rem}
#contentsSource{padding:7px 12px 10px}
#contentsList .row{padding-block:9px}
#contentsList .row.unlisted{border:1px dashed #a47845;margin-block:4px}
#queue .row:focus-visible,#contentsList .row:focus-visible{outline-offset:-3px}
#queue .row small{font-size:.91rem}
.filters{gap:7px;padding:10px 12px;grid-template-columns:minmax(0,1fr)}
.filters select{min-width:0;max-width:100%}
#toolbar,#paragraphBar,#rawActions{padding:7px 14px;gap:7px}
#toolbar button,#paragraphBar button{font-size:1rem;padding:.32em .52em}
#views{flex-shrink:0}
#where{white-space:nowrap;text-align:center;font-variant-numeric:tabular-nums;flex:1 0 auto}
#position{padding:5px 16px;min-height:32px;border-bottom:1px solid var(--line);background:#131e2b}
#location{flex:1 1 140px}
#position:has(#location:empty) #location{display:none}
#muteReason{overflow-wrap:anywhere;max-width:100%}
#ruleEdit{font-size:.92rem;padding:3px 8px}
#paragraphBar label{color:var(--ink)}
#paragraphBar label:has(input:checked){color:var(--warm)}
#paragraphBar button[aria-expanded=true]{border-color:var(--mint);color:var(--mint)}
#decision,#wordPanel{flex:none;max-height:min(42dvh,calc(100% - 300px));overflow:auto;gap:7px;padding:9px 15px}
#decision .bar,#wordPanel .bar{gap:7px 12px}
#decision label{min-width:0;max-width:100%}
#decision select,#decision input,#typeQuery{max-width:100%}
#decision #kind{max-width:19rem}
#decision #typeQuery{width:10rem}
#decision #labelRow{flex-basis:170px}
#decision #through{width:7em;display:inline-block}
#decision #effect{color:var(--mint);font-size:.93rem}
#decision .bar:has(>#effect[hidden]){display:none}
#decision #status{color:var(--mint)}
#decision #why{max-width:100%}
#wordPanel strong{overflow-wrap:anywhere}
#dialog,#splitDialog{width:min(720px,95vw)}
dialog{overflow-wrap:anywhere;overflow:auto;max-height:94dvh}
#outline{padding-inline-start:36px;max-height:30dvh}
#mode{max-width:100%;display:block;margin-top:6px}
#splitPreview{overflow:auto;max-height:34dvh;padding-left:2em;font:1.2rem/1.5 Georgia,serif}
#splitPreview li{margin-bottom:10px}
#splitPreview li::marker,#outline li::marker{color:var(--mint);font:1rem system-ui}
#silentList summary{cursor:pointer;color:var(--warm)}
#rangeList small{max-width:100%}
@media(max-width:1200px){
 #toolbar,#paragraphBar,#rawActions{padding:6px 9px;gap:6px}
 #toolbar button,#paragraphBar button{font-size:.96rem;padding:.34em .45em}
 #decision,#wordPanel{padding:7px 10px}
 #chapterSteps button{font-size:.94rem}
}
@media(max-width:1030px){
 #toolbar #prev,#toolbar #next{padding:.32em .7em}
 #where{font-size:.91rem}
 #tools{padding:8px}
 #rawHint{display:none}
 #decision .bar,#wordPanel .bar{gap:6px}
 #decision,#wordPanel{max-height:36dvh}

}
@media(max-width:850px),(max-height:560px){
 header{padding:5px 10px}
 #toolbar,#paragraphBar{gap:5px;padding:5px 7px}
 #toolbar button,#paragraphBar button{padding:.3em .4em}
 #reader{padding:6px}
 .para{padding:8px}
 #navTabs,#chapterSteps,.filters,#tools{padding:6px}
 #contentsSource{padding:4px 8px}
 #decision,#wordPanel{max-height:32dvh}
}
@media(min-width:751px){
 #workspace{min-height:490px}
 aside,main{overflow:auto}
 #reader,#rawPanel{min-height:135px}
 #queue,#contentsList{min-height:90px}
 
 #listPane{min-height:240px}
 #contentsPane{min-height:230px}
}
@media(max-width:750px){
 #home{margin:4vh auto}
 header .grow{flex:1 1 45%}
 #bookTitle{max-width:70vw}
 aside{height:44dvh;min-height:340px;max-height:460px;overflow:auto}
 #listPane,#contentsPane{min-height:210px}
 #tools{grid-template-columns:minmax(0,1fr) minmax(195px,1fr)}
 #returnList{grid-column:1/-1}
 #reader{overflow:auto;flex:none;height:52dvh;min-height:210px}
 #decision,#wordPanel{position:static;max-height:none}
 #position{padding:5px 9px}
 #toolbar{justify-content:center}
 #paragraphBar{justify-content:flex-start}
 #toolbar #where{order:5;flex:1 0 100%}
 #decision label.grow{flex-basis:100%}
 #wordPanel .bar .grow{flex-basis:100%}
 #sectionDialog,#silenceDialog,#dialog{padding:16px}
}
@media(max-width:460px){
 #tools{grid-template-columns:minmax(0,1fr)}
 #navTabs button,#chapterSteps button{font-size:.94rem}
 .rangeEntry button{padding:.35em .55em}
 #rangeTotal{flex-basis:100%}
 #bookTitle{max-width:100%}
}
@media(max-width:1030px){.stepUnit{display:none}}
/* One line below the reading pane. Keep the reference reachable at any width. */
#keyStrip{display:flex;align-items:center;gap:10px;padding:4px 12px;background:#152433;border-top:1px solid var(--line);color:var(--ink);font-size:1rem}
#keyHints{position:relative;display:flex;align-items:center;flex:1;min-width:0;gap:16px;overflow:hidden}
.keyHint,#keyHelp{display:inline-flex;flex:none;gap:.42em;align-items:center;white-space:nowrap}
#keyHelp{padding:2px 7px;font-size:1rem}
kbd{display:inline-block;background:#0b1822;border:1px solid #628d93;border-bottom-width:2px;border-radius:5px;color:#92f3d6;text-align:center;padding:0 .34em;min-width:1.55em;font:700 1rem/1.38 system-ui,sans-serif}
#keyDialog{width:min(850px,96vw)}
#keyDialog h3{color:var(--mint);font-size:1.05rem;margin:10px 0 5px}
#keyList{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,312px),1fr));gap:8px 26px}
#keyList .keyHint{display:flex;padding:3px 0;white-space:normal}
#keyList .inactive{color:var(--muted)}
#keyList .inactive kbd{color:var(--muted);border-color:var(--line)}
#keyList small{margin-left:auto;font-size:.85rem}
#keyList kbd{flex:none;min-width:4.7em}
@media(max-width:950px){#keyHints{gap:10px}#keyStrip{padding:4px 7px;gap:4px}}
#keyDialog>.bar{position:sticky;top:0;background:var(--card);padding:4px 0}
#keyDialog p{margin:9px 0}
#coverButton{display:inline-flex;align-items:center;gap:.48em}
#coverThumb{height:1.55em;max-width:2em;object-fit:contain}
#coverDialog{width:min(680px,94vw)}
#coverLayout{display:grid;grid-template-columns:1fr 1fr;align-items:center;gap:24px;margin:18px 0}
#coverStage{display:grid;place-items:center;height:clamp(170px,42dvh,390px);background:#0b131d;
 border:1px dashed #638397;border-radius:10px;text-align:center;padding:12px}
#coverStage img{width:100%;height:100%;min-height:0;object-fit:contain}
#coverStage:has(img:not([hidden])){grid-template-rows:minmax(0,1fr);border-style:solid}
#coverDialog.drag #coverStage{outline:3px solid var(--mint)}
#coverDialog h3{font-size:1.08rem}
#coverDialog footer{border-top:1px solid var(--line);padding-top:16px;justify-content:flex-end}
#coverDialog p{margin:10px 0}
#restoreCover{margin-top:10px}
@media(max-width:560px){#coverLayout{grid-template-columns:1fr;gap:14px}#coverStage{height:28dvh}}
</style></head>
<body>
<input type=file id=file accept=".epub,.txt" hidden>
<input type=file id=freshFile accept=".epub,.txt" hidden>
<section id=home>
<div class=label>Chapter Review &nbsp; / &nbsp; Local edition</div>
<h1>Review a book</h1>
<p>Open or drop an EPUB or TXT file to resume. Check the text, organize contents and choose which paragraphs Abogen should skip.</p>
<div class=bar>
<button id=open class=primary>Open book</button>
<button id=fresh aria-describedby=freshHelp>Open without saved edits</button>
<button id=sample>Try a sample</button>
</div>
<p class=fine id=freshHelp><strong>Open without saved edits</strong> starts a temporary review with automatic corrections. Export a copy to keep changes. Your saved review stays untouched.</p>
<p id=loading role=status></p>
<hr>
<p class=fine>Books stay on this computer. Regular reviews resume in either browser. TXT supports UTF-8, UTF-16 and Windows-1252.</p>
</section>
<dialog id=splitDialog aria-labelledby=splitTitle>
<form method=dialog>
<h2 id=splitTitle>TXT paragraph breaks</h2>
<p id=splitName></p>
<label for=mode>Start a paragraph at</label>
<select id=mode><option value=lines>Each nonblank line</option><option value=wrap>Blank lines only (wrapped text)</option></select>
<p id=splitCount class=ok role=status></p><ol id=splitPreview></ol>
<div class=bar><button id=splitOpen value=open class=primary>Open book</button><button value=cancel>Cancel</button></div>
</form></dialog>
<dialog id=coverDialog aria-labelledby=coverTitle>
<h2 id=coverTitle>Book cover</h2>
<div id=coverLayout>
<div id=coverStage><img id=coverPreview alt="Book cover preview" hidden><span id=coverEmpty class=fine>No cover</span></div>
<div>
<h3 id=coverLabel></h3>
<p id=coverSize class=fine role=status></p>
<p>Choose or drop a JPEG or PNG up to 16 MiB. The EPUB keeps the original image quality.</p>
<input type=file id=coverFile accept=".jpg,.jpeg,.png,image/jpeg,image/png" hidden>
<button id=chooseCover>Choose image…</button>
<button id=restoreCover hidden>Restore original</button>
<p id=coverError class=weak role=alert></p>
</div></div>
<footer class=bar><button id=cancelCover>Cancel</button><button class=primary id=applyCover disabled>Use cover</button></footer>
</dialog>
<dialog id=bookMenu aria-labelledby=menuTitle>
<h2 id=menuTitle>Review status</h2>
<p id=counts></p><p id=grammarStatus class=fine role=status></p>
<p id=bookInfo class=fine></p>
<p><button id=shortcuts>Keyboard shortcuts (?)</button></p>
<div class=bar><button id=other>Change book or try sample</button><button id=reset>Reset edits and decisions</button>
<button id=menuDone class=primary>Done</button></div>
</dialog>
<div id=workspace hidden>
<header class=bar>
<button id=menu aria-haspopup=dialog>Book ▾</button>
<div class=grow><h2 id=bookTitle></h2><div class=fine><span id=temporaryLabel class=weak hidden>Temporary · </span><span id=saved role=status></span><span id=notice role=status hidden></span></div></div>
<button id=retry hidden>Retry</button>
<button id=reopen>Open</button>
<button id=coverButton aria-haspopup=dialog><img id=coverThumb alt="" hidden><span id=coverAction>Cover</span></button>
<button id=export class=primary>Export copy</button>
</header>
<div class=split>
<aside>
<div id=navTabs role=tablist aria-label="Book navigation">
<button id=contentsTab role=tab aria-controls=contentsPane aria-selected=false tabindex=-1>Contents</button>
<button id=listTab role=tab aria-controls=listPane aria-selected=true>Review</button>
</div>
<div id=tools>
<input type=search id=find placeholder="Search book…" aria-label="Search book">
<form id=jumpForm class=bar>
<label for=number>Paragraph</label><input id=number class=grow type=number min=1 step=1 required>
<button id=go title="Go to paragraph (G, then Enter)">Go</button></form>
<button id=returnList hidden>Return to results</button>
</div>
<section id=contentsPane role=tabpanel aria-labelledby=contentsTab hidden>
<div id=chapterSteps>
<button id=previousChapter aria-label="Previous chapter">Previous chapter</button>
<button id=nextChapter aria-label="Next chapter">Next chapter</button>
</div>
<div id=contentsSource class=fine></div>
<nav id=contentsList aria-label="Table of contents"></nav>
</section>
<section id=listPane role=tabpanel aria-labelledby=listTab>
<div class=filters>
<select id=filter aria-label="Which paragraphs to show"></select>
<div class="bar fine"><span class=grow id=total></span><button id=all>All paragraphs</button></div>
</div>
<div id=queue aria-label="Paragraphs"></div>
<div class="bar fine" id=pager><button id=pgPrev aria-label="Previous list page">‹</button><span id=page class=grow></span><button id=pgNext aria-label="Next list page">›</button></div>
</section>
</aside>
<main>
<div id=toolbar class=bar>
<div id=views role=tablist aria-label="Reading view">
<button id=reviewTab role=tab aria-selected=true aria-controls=reader title="Review selected paragraph">Review</button>
<button id=rawTab role=tab aria-selected=false aria-controls=rawPanel tabindex=-1 title="Read the complete book text">Raw text</button>
</div>
<button id=prev aria-label="Previous match">← Prev</button><button id=next aria-label="Next match">Next →</button>
<span class="grow fine" id=where></span>

<button id=smaller aria-label="Decrease text size">A−</button><button id=larger aria-label="Increase text size">A+</button>
</div>
<div id=paragraphBar class=bar>
<label><input type=checkbox id=silentHere aria-describedby=muteReason> <b id=silentLabel>Silent</b></label>
<button id=toEnd>Silence to end</button>
<button id=markStart>Mark range</button><button id=markEnd hidden>Mark end</button>
<button id=silences>Ranges</button><button id=quickUndo hidden>Undo silence</button>
<button id=edit>Edit text</button><button id=mark>Mark as…</button>
<button id=sectionBtn>Add section</button>
</div>
<div id=position class="bar fine"><span id=location></span><span id=muteReason class=weak></span><button id=ruleEdit hidden>Edit TXT mark</button></div>
<div id=reader role=tabpanel tabindex=0 aria-labelledby=reviewTab><article id=context></article></div>
<div id=rawPanel role=tabpanel aria-labelledby=rawTab hidden>
<div id=rawScroll tabindex=0 aria-label="Full book text" aria-describedby=rawHint><article id=rawBook></article></div>
<div id=rawActions class=bar>
<span id=rawHint class=fine>Double-click a paragraph to edit it.</span>
<button id=locate>Show selection</button><button id=undoText disabled>Undo edit</button>
</div>
</div>
<div id=keyStrip role=group aria-label="Keyboard shortcuts">
<div id=keyHints></div>
<button id=keyHelp aria-haspopup=dialog aria-label="Keyboard shortcuts"><kbd>?</kbd> Keys</button>
</div>
<div id=wordPanel hidden>
<div id=wordPolicy class=fine></div>
<div class=bar aria-live=polite><strong id=proposal class=grow></strong><span id=wordTotal class=fine></span></div>
<div class=bar>
<button id=useWord class=primary>Use correction</button><button id=keepWord>Keep original</button><button id=wordUndo>Undo</button>

</div>
</div>
<div id=decision hidden>
<div class=bar><span id=why class=fine></span><strong id=status></strong></div>
<div class=bar>
<label>Mark as<select id=kind></select></label>
<button id=typeSearch>Find type</button>
<input type=search id=typeQuery aria-label="Filter mark types" placeholder="Find type…" hidden>
<label class=grow id=labelRow>Contents label (optional)<input id=label maxlength=250 placeholder="Use paragraph text"></label>
</div>
<div class=bar>
<label><input type=checkbox id=toc> Include in contents</label>
<label id=voiceRow><input type=checkbox id=speak> Narrate TXT mark</label>
<label id=keepRow><input type=checkbox id=keep> Keep original styling</label>
</div>
<div id=rangeRow><label>Silence through paragraph <input id=through type=number step=1 required style="width:6em;display:inline-block"></label>
<span class=fine id=endText></span><div class=fine>The next approved mark ends this TXT setting. Independent silence ranges stay in effect.</div></div>
<div class=bar>
<span id=effect class=fine></span></div><div class=bar>
<button id=yes class=primary>Approve</button><button id=no>Dismiss</button><button id=undo>Undo</button>
<button id=hideMark>Close</button>
</div>
</div>
</main>
</div></div>
<dialog id=keyDialog aria-labelledby=keyTitle>
<div class=bar><h2 class=grow id=keyTitle>Keyboard shortcuts</h2><button class=primary id=keyClose title="Close (Esc)">Close</button></div>
<p class=fine>Press a key while reading. Shortcuts pause while you type. Press Esc to leave a field or close a dialog.</p>
<div id=keyList></div>
<p class=fine>In the paragraph editor, Ctrl+Enter saves, Ctrl+Z undoes and Esc cancels. In a set of tabs, use the arrow keys to switch tabs.</p>
</dialog>
<dialog id=editor aria-labelledby=editTitle>
<h2 id=editTitle>Edit paragraph</h2>
<div id=capPanel hidden><div class=bar>
<div class="grow fine" id=capDesc role=status></div>
<button id=insert hidden>Replace with letter</button>
<button id=restoreGraphic hidden>Restore graphic</button>
</div></div>
<div id=editText contenteditable="plaintext-only" role=textbox aria-label="Paragraph text" aria-describedby="editsHelp" spellcheck=true></div>
<div class=fine id=editsHelp>One paragraph at a time. Ctrl+Z undoes. Ctrl+Enter saves. Esc cancels.</div>
<details id=originalBox><summary>Original text</summary><p id=originalText></p></details>
<div class=weak id=editError role=alert></div>
<div class=bar><button id=revert>Revert to original</button><button id=editCancel title="Cancel (Esc)" aria-keyshortcuts="Escape">Cancel</button><button class=primary id=editSave title="Save edit (Ctrl+Enter)" aria-keyshortcuts="Control+Enter">Save edit</button></div>
</dialog>
<dialog id=sectionDialog aria-labelledby=sectionAt>
<form id=sectionForm>
<h2 id=sectionAt></h2>
<p>Add a link to the EPUB contents. This leaves the text and narration settings unchanged.</p>
<label for=sectionName>Section name</label><input id=sectionName required maxlength=180>
<div class=bar><button class=primary type=submit>Save section</button>
<button id=removeSection type=button>Remove section</button>
<button id=cancelSection type=button>Cancel</button></div>
</form></dialog>
<dialog id=silenceDialog aria-labelledby=silenceTitle>
<div class=bar><h2 id=silenceTitle class=grow>Silence ranges</h2><button id=silenceDone>Done</button></div>
<p class=fine>Both endpoints are included. Enter the same number twice to silence one paragraph. Text stays visible. These ranges override narration across any headings.</p>
<form id=silenceForm>
<div id=limits>
<div><label for=silenceFirst>First paragraph</label><input type=number id=silenceFirst min=1 step=1 required>
<div id=firstSample class=fine></div></div>
<div><label for=silenceLast>Last paragraph</label><input type=number id=silenceLast min=1 step=1 required>
<div id=lastSample class=fine></div></div>
</div>
<div class=bar><button class=primary id=applySilence type=submit>Add range</button>
<button type=button id=cancelRange hidden>Cancel edit</button><span id=spanSize class=fine></span></div>
</form>
<div id=rangeMessage class=weak role=status></div>
<div class=bar><h3 class=grow id=rangeTotal></h3><button id=undoRange disabled>Undo range change</button></div>
<div id=rangeList></div>
<div class=fine id=rangeNote></div>
</dialog>
<dialog id=dialog>
<h2>Export a copy</h2><p id=summary></p>
<label id=preserveRow><input id=preserve type=checkbox checked> Keep original EPUB contents</label><p id=outlineStatus class=ok role=status></p><div id=metadata></div>
<ol id=outline></ol>
<details id=silentList><summary id=silentCount></summary><p id=ranges class=fine></p></details>
<p class=fine id=explain></p>
<div class=bar><button id=make class=primary>Save EPUB</button><button id=md>Save Markdown</button><button id=cancel>Close</button></div>
<p id=err role=alert class=weak></p>
</dialog>
<script>
const $=id=>document.getElementById(id), token='__TOKEN__';
const groups=__GROUPS__,defaults=__DEFAULTS__;
const modes={main:'Likely headings',printed:'Possible printed contents',extra:'Other possibilities',pending:'All undecided flags',yes:'Approved',no:'Dismissed',caps:'Opening graphics',automatic:'Automatic contractions',words:'Possible contractions',edits:'Edited paragraphs',book:'All paragraphs'};
// Keep the full taxonomy searchable without duplicating the suggested type.
function markTypes(current,query=''){
 scheduleKeys();
 const sel=$('kind'),seen=new Set(),q=query.trim().toLowerCase();
 sel.replaceChildren();
 function add(title,kinds){
  const g=node('optgroup','');g.label=title;
  for(const k of kinds){
   if(!k||seen.has(k))continue;
   const label=k==='Subtitle'?'Subtitle (chapter)':k;
   if(q&&!(label+' '+title).toLowerCase().includes(q))continue;
   g.append(new Option(label,k));seen.add(k)
  }
  if(g.childElementCount)sel.append(g)
 }
 if(!q){
  add('Suggested',[flags[active]?.[0]]);
  add('Common',book.txt?['Book title','Chapter','Subtitle','Dedication','Body text']:['Chapter','Section','Subtitle','Body text'])
 }
 for(const [title,kinds] of Object.entries(groups))add(title,kinds);
 if(seen.has(current))sel.value=current;
 $('yes').disabled=$('no').disabled=!seen.size;
 sel.disabled=!seen.size;
 if(!seen.size)sel.add(new Option('No matching types',''))
}
let manualMark=false,collapsed=false,ruleStart=-1;
let book,lines=[],flags={},choices={},active=-1,rows=[],page=0,zoom=22,toastTimer;
const limit=75;
let rawView=false,rawSelected=null,returnTo=null,centerFrame=0;
const drafts=new Map();
let edits={},editHistory=[],original=[],caps={},editing=-1;
// Remember explicit reversions independently of the review decision.
let revertedPrefixes=new Set();
// The image is a single noneditable child. Use the browser's native selection,
// deletion, typing and undo so a replacement letter is one editing operation.
const previews=new Map();
function loadGraphic(img){
 const i=img.dataset.index;
 if(!caps[i])return;
 const key=caps[i].file||i;
 if(!previews.has(key)){
  previews.set(key,post('image',JSON.stringify({id:book.id,index:i})).then(r=>r.text()).catch(()=>''))
 }
 previews.get(key).then(src=>{
  if(src)img.src=src;
  else img.title='Preview unavailable. '+img.title
 })
}
const lazyGraphics=new IntersectionObserver(entries=>{
 for(const {target,isIntersecting} of entries)if(isIntersecting){
  lazyGraphics.unobserve(target);
  if(target.isConnected)loadGraphic(target)
 }
},{rootMargin:'400px'});
function makeGraphic(i,lazy=false){
 const img=document.createElement('img');
 img.className='openingGraphic';img.dataset.index=i;
 img.alt=caps[i].alt||'Opening graphic';
 img.title=img.alt+' · '+(caps[i].file?.split('/').pop()||'Embedded graphic');
 img.draggable=false;img.contentEditable='false';
 if(lazy)lazyGraphics.observe(img);else loadGraphic(img);
 return img
}
function visibleGraphic(i){return !!caps[i]&&!edits[i]?.remove}
function markLine(p,i){
 boundary(p,i);p.classList.toggle('edited',!!edits[i]);p.classList.toggle('silentRange',!!silentMask[i]);
 if(visibleGraphic(i))p.prepend(makeGraphic(i,true));
 p.title=[edits[i]?'Edited':'',visibleGraphic(i)?'Opening graphic':'','Double-click to edit'].filter(Boolean).join(' · ')
}
function selectGraphic(){
 const box=$('editText'),img=box.querySelector('img');
 if(!img)return;
 box.focus();
 const r=document.createRange();r.selectNode(img);
 const sel=getSelection();sel.removeAllRanges();sel.addRange(r)
}
document.addEventListener('selectionchange',()=>{
 if(editing<0)return;
 const img=$('editText').querySelector('img'),sel=getSelection();
 if(img)img.classList.toggle('selected',!sel.isCollapsed&&sel.containsNode(img,true))
});
function graphicHelp(){
 const cap=caps[editing];
 $('capPanel').hidden=!cap;
 if(!cap)return;
 const present=!!$('editText').querySelector('img');
 $('insert').hidden=!present||!cap.letter;
 $('insert').textContent='Replace with “'+cap.letter+'”';
 $('restoreGraphic').hidden=present||!edits[editing]?.remove;
 $('capDesc').textContent=present?'Select the graphic, then type a letter or press Delete or Backspace.':
  edits[editing]?.remove?'Opening graphic removed.':'Graphic removed. Ctrl+Z restores it.'
}
function editParagraph(i,selectImage=false){
 if(i<0||$('editor').open)return;
 if(i!==active)selectRaw(i);
 getSelection().removeAllRanges();
 editing=i;
 $('editTitle').textContent='Edit paragraph '+(i+1);
 $('originalText').textContent=original[i];$('originalBox').open=false;
 $('editError').textContent='';$('revert').disabled=!edits[i];
 // A fresh editing host isolates the undo history of each paragraph.
 const box=$('editText').cloneNode(false);
 $('editText').replaceWith(box);
 if(visibleGraphic(i))box.append(makeGraphic(i));
 box.append(document.createTextNode(lines[i]));
 box.onmousedown=e=>{
  if(e.button===0&&e.target.tagName==='IMG'){e.preventDefault();selectGraphic()}
 };
 box.onclick=e=>{if(e.target.tagName==='IMG')selectGraphic()};
 box.ondrop=e=>e.preventDefault();
 box.onkeydown=e=>{
  const img=box.querySelector('img'),sel=getSelection();
  if(!img||!sel.isCollapsed||e.altKey||e.metaKey||e.ctrlKey)return;
  const before=sel.anchorNode===box&&sel.anchorOffset===0;
  const after=(sel.anchorNode===box&&sel.anchorOffset===1)||
              (sel.anchorNode===img.nextSibling&&sel.anchorOffset===0);
  // Firefox may skip an inline object at a line boundary. Set its precise
  // range before letting the browser carry out the undoable deletion.
  if((before&&e.key==='Delete')||(after&&e.key==='Backspace'))selectGraphic();
  if((after&&e.key==='ArrowLeft')||(before&&e.key==='ArrowRight')){
   e.preventDefault();
   if(e.shiftKey)selectGraphic();
   else sel.collapse(box,before?1:0)
  }
 };
 box.onbeforeinput=e=>{
  if(['insertParagraph','insertLineBreak'].includes(e.inputType)){e.preventDefault();return}
  // Keep an undeleted image anchored at the start of the paragraph.
  const sel=getSelection(),img=box.querySelector('img');
  if(img&&e.inputType.startsWith('insert')&&sel.isCollapsed&&sel.anchorNode===box&&sel.anchorOffset===0)
   sel.collapse(box,1)
 };
 box.oninput=graphicHelp;
 graphicHelp();
 $('editor').showModal();box.focus();
 if(selectImage&&visibleGraphic(i))selectGraphic();
 else getSelection().collapse(box.lastChild,0);
 box.scrollTop=0
}
$('insert').onclick=()=>{
 selectGraphic();
 document.execCommand('insertText',false,caps[editing].letter)
};
$('restoreGraphic').onclick=()=>{
 const box=$('editText');
 box.prepend(makeGraphic(editing));graphicHelp();box.focus();
 getSelection().collapse(box,1)
};
// English contractions only. Use whole words, never infer possessive endings.
const clearForms=new Map(),ambiguousForms=new Map();
function forms(map,values){
 for(const form of values.split(/\s+/))map.set(form.replace("'",""),form.indexOf("'"))
}
forms(clearForms,"aren't couldn't didn't doesn't don't hadn't hasn't haven't isn't mustn't needn't shouldn't wasn't weren't wouldn't mightn't oughtn't daren't shan't ain't could've should've would've might've must've i've you're you've you'll you'd he's she's they'd they're they'll they've we've what're what's that'll that's there's here's who's where's when's why's how's who'll what'll there'll who'd how'd what'd where'd that'd")
forms(ambiguousForms,"i'm i'd i'll we'd we'll we're he'll she'd she'll he'd it's let's won't can't")
// English clause patterns. A lone dictionary match is insufficient for these
// words. Keep token lookahead inside punctuation boundaries, including quotes.
const lexicon=s=>new Set(s.trim().split(/\s+/));
const baseVerbs=lexicon(`
 be have go see get do take tell come find call make give say bring know show meet try wait help send put
 need want leave stay keep ask talk work look start move stop let run catch pay buy write read turn check
 hear remember follow understand win die live happen change think return drive walk eat sleep love play open
 close join learn use believe watch pick pass head hold lose decide spend ride sit stand speak sing finish
 visit arrive feel save break miss fix carry accept agree allow answer appear avoid become begin build burn
 care choose clean climb collect consider continue cook cross cut dance deal deliver depend disappear
 discover discuss draw drink drop end enjoy enter escape expect explain face fail fall fight fill fly forget
 forgive gather grow guess handle hate hide hit hope hurry imagine invite jump kill kiss laugh lead lie
 listen manage marry matter mean mind notice offer order own pack park plan point prefer prepare promise
 protect prove pull push reach realize receive recognize repeat replace rest ring rise roll rush search seem
 sell serve set share shoot smile sound study succeed suggest suppose survive teach thank throw train travel
 trust wake wear wish wonder worry yell abandon accompany admit afford announce apologize approach argue
 attack attempt bake beat bet bother celebrate chase clear count cover cry dare deny describe design destroy
 doubt dress examine exist explore feed fetch figure fit force form grab greet hang hurt include introduce
 kick knock land lay light lift load lock name owe paint phone quit raise refuse relax remind report require
 rescue scream shake shut sign slip strike swim switch touch treat wash whisper regret arrange behave sail
 depart unpack respond reply flee contact guarantee convince warn hunt pretend seek borrow rely solve claim
 whistle step recall risk exercise question surprise march board focus lend react like`);
const pastForms=lexicon(`
 been gone seen done heard known thought made taken found given told left felt said read bought brought
 caught driven eaten flown forgotten gotten got grown held kept lost met paid put run sent slept spoken stood
 understood worn won written broken fallen had become come begun led ridden spent sat lain hidden learnt
 meant returned decided tried wanted hoped promised failed saved missed walked worked called arrived asked
 stayed lived loved learned expected`);
const adjectives=lexicon(`
 ready sure sorry here there home back set late early alone right wrong lost trapped safe fine happy grateful
 glad afraid tired lucky done finished together free busy good bad better worse best great okay ok certain
 clear interested able unable alive dead stuck close far near different real serious proud excited worried
 scared hungry thirsty cold hot warm sick ill exhausted prepared supposed meant bound allowed expected needed
 welcome new next first last strong weak young old equal responsible careful aware surprised thrilled
 delighted pleased confused disappointed angry annoyed frightened nervous curious comfortable quiet smart
 brave married surrounded hurt caught outnumbered doomed broke desperate willing eager anxious determined
 upset familiar confident short nearly bored crazy kidding joking talking playing working waiting running
 actually leaving`);
const weather=lexicon(`
 raining snowing hailing pouring drizzling freezing getting happening coming going`);
const impersonal=lexicon(`
 sunny cloudy windy dark cold hot warm cool true obvious clear possible impossible okay ok fine easy hard
 difficult strange funny nice good great wonderful amazing beautiful terrible awful over late early gone time
 alright right wrong safe important simple complicated enough worth fair official better worse different
 dangerous normal`);
const subjects=lexicon(`
 i you he she it we they who which what there these those people things children men women both many some
 several few others`);
const determiners=lexicon(`
 a an the this that these those my your his her its our their some any one every each another no`);
const prepositions=lexicon(`
 of for with on in at to as about from into inside near outside beside behind under through by off over
 across around without before after between against past beyond during toward towards along`);
const auxiliaries=lexicon(`
 is am are was were has have had can could will would may might must should did does do shall`);
const modifiers=lexicon(`
 also already always almost actually certainly definitely even eventually finally hardly just likely maybe
 never nearly often only probably quite really recently rarely soon sometimes still surely usually simply
 perhaps possibly suddenly clearly obviously immediately slowly quickly quietly easily later both all each
 once now truly ever desperately apparently`);
const degree=lexicon(`
 very so too really pretty quite rather incredibly extremely completely totally absolutely especially almost
 nearly surprisingly far terribly`);
const complement=lexicon(`
 think thinks thought know knows knew hope hopes hoped sure certain guess suppose believe believes believed
 expect expects expected imagine figured assume assumes afraid glad wish bet doubt promise swear say says
 said tell told hear heard see saw wonder wondering decided convinced insist worry suspect reckon realize
 realized remember understand mean means meant`);
const linkers=lexicon(`
 if whether because unless while although though until when once since whenever wherever before after why how
 where then now maybe perhaps soon surely tomorrow yes no`);
const continuations=lexicon(`
 and or but yet so`);
const timeWords=lexicon(`
 now today tomorrow tonight soon later again yesterday still already here there outside inside together too
 enough yet indeed anyway instead finally as first next last anymore ever then`);
// A relative clause or a parenthetical can separate "were" from its subject.
// Distinguish "the words she said were true" from "she said were ready".
function existingSubject(tokens,j,gap,joined,left){
 const [prev='',before='',prior='',earlier='']=left;
 if(j&&gap(j-1).includes(',')){
  let k=j-1;
  while(k>0&&j-k<10&&joined(k-1))k--;
  if(k&&gap(k-1).includes(',')&&!/^(yes|no|well|look|now|oh|okay|hey|please|listen|so|then|actually|anyway|honey|dear)$/i.test(tokens[k][0]))return true
 }
 if(complement.has(prev)){
  if(/^(who|which|that|whom)$/.test(before))return true;
  const pronoun=/^(he|she|we|i|you|they|it)$/.test(before);
  const opening=/^(do|does|did|can|could|would|will|should|if|as|but|and|or|when|why|that|what|then|how|so|now|think|know|because|sure|thought|maybe|perhaps)$/.test(prior);
  if(pronoun&&!opening&&(determiners.has(earlier)||/s$/.test(prior)||/^(which|whom)$/.test(prior)))return true
 }
 if((modifiers.has(prev)||linkers.has(prev))&&subjects.has(before))return true;
 // Most coordinated verbs share a subject ("they left and were lost").
 // A repeated clause opener can instead signal "we're ready and we're going".
 if(!continuations.has(prev)||prev==='so'||j<2||(!before&&!gap(j-2).includes(',')))return false;
 for(let k=j-2;k>=0&&k>=j-7;k--){
  if(k<j-2&&!joined(k))break;
  if(/^were$/i.test(tokens[k][0])&&(!k||!joined(k-1)||/^(if|think|know|because)$/i.test(tokens[k-1][0])))return false
 }
 return true
}
function clauseContext(tokens,j,gap,joined,s){
 const left=[],right=[];
 for(let k=j-1;k>=0&&k>=j-4&&joined(k);k--)left.push(tokens[k][0].toLowerCase());
 for(let k=j+1;k<tokens.length&&k<=j+6&&joined(k-1);k++)right.push(tokens[k][0].toLowerCase());
 const [prev='',before='']=left,[next='',after='']=right;
 const punct=j?gap(j-1):'';
 const start=!j||/[.?!;:,“‘"—–(]/u.test(punct);
 const objectClause=/^(me|her|him|us|them|you)$/.test(prev)&&/^(tell|tells|told|assure|assured|promise|promised|remind|reminded|show|showed|warn|warned)$/.test(before);
 const embeddedQuestion=/^(what|where|when|how|why|whether)$/.test(prev)&&
  (complement.has(before)||/^(about|ask|asks|asked|decide|decided|exactly|explain|explained)$/.test(before)||!before);
 const front=start||objectClause||embeddedQuestion||linkers.has(prev)||complement.has(prev)||continuations.has(prev)||
  prev==='that'&&(complement.has(before)||before==='fact'||before==='so'||before==='now')||
  (modifiers.has(prev)||prev==='please')&&(!before||complement.has(before)||linkers.has(before)||continuations.has(before));
 const hasSubject=/^were$/i.test(tokens[j][0])&&existingSubject(tokens,j,gap,joined,left);
 const end=j+right.length;
 const stop=end+1<tokens.length?gap(end):s.slice(tokens[end].index+tokens[end][0].length);
 // Skip intervening adverbs, but retain the first words for fixed phrases.
 let k=0;
 while(k+1<right.length&&k<4&&(modifiers.has(right[k])||/^[a-z]{3,}ly$/.test(right[k])&&!/^(only|family|friendly|early|likely|lonely|ugly|apply|reply|supply)$/.test(right[k])))k++;
 const head=right[k]||'',tail=right[k+1]||'';
 let h=0;
 while(h+1<right.length&&h<4&&(modifiers.has(right[h])||degree.has(right[h])||right[h]==='not'))h++;
 const predicate=right[h]||'',following=right[h+1]||'';
 return {prev,next,after,front,head,tail,predicate,following,question:stop.includes('?'),embeddedQuestion,hasSubject,right}
}
function grammar(w,c){
 // 1 applies the contraction, 0 asks for review, -1 keeps ordinary prose.
 const {prev,next,after,front,head,tail,predicate,following,question,embeddedQuestion,hasSubject,right}=c;
 const noun=determiners.has(prev)&&!front;
 const verb=baseVerbs.has(head);
 const likelySubject=subjects.has(prev)||/^(that|this|everyone|someone|nobody|everybody|anyone)$/.test(prev);
 const finite=t=>auxiliaries.has(t)||/^(shone|began|came|went|fell|made|ended|passed|ran|turned|grew|left|rose|took|broke|seemed|stood|became|lay|felt|remained|looked|rang|shook|burned|spread|filled|lit|died)$/.test(t)||/^[a-z]{3,}ed$/.test(t);
 const progressive=/^[a-z]{2,}ing$/.test(predicate)&&!/^(nothing|something|anything|everything|morning|evening|thing|king|spring|during|ceiling)$/.test(predicate);
 const adjective=adjectives.has(predicate)||impersonal.has(predicate);
 const predEnd=!following||timeWords.has(following)||prepositions.has(following)||continuations.has(following)||linkers.has(following)||/^(that|than|enough|out|up|down)$/.test(following);
 switch(w){
 case 'well':case 'hell':case 'shell':case 'ill':
  if(!next||noun||prepositions.has(prev)&&!front)return -1;
  // Recognize ordinary adverbs, interjections, nouns and fixed expressions.
  if(w==='well'){
   if(prev==='how'&&auxiliaries.has(next))return -1;
   if(/^(very|so|quite|how|felt|feel|feels|feeling|get|got|did|done|went|works|work|doing|do|know|knew|all|slept|sleep|too|pretty|rather|equally|seems|was|is|are|live|eat|play|worked|goes|played|may|might|could|would|should|can|will|just)$/.test(prev)&&!front)return -1;
   if(/^(done|known|worth|aware|enough|into|over|under|before|after|being|as|and|or|of|in|on|at|for|with|to|prepared|dressed|appointed|trained|suited|equipped|off|past|above|below|outside|beyond|within|ahead|now|yes|no|then|i|you|he|she|we|they|it|that|this|what|why|how|water|depth|pump|drilling|said|played|deserved|written|spent|built|made|kept|received|understood|established)$/.test(next))return -1;
   if(/^(read|run|meaning|fed|set|cut|put|paid|lit|worn)$/.test(next)&&(!after||/^(man|woman|people|company|business|town|school|book|room|place|and|but)$/.test(after)))return -1;
  }
  if(w==='ill'&&(/^(was|is|been|fell|fall|feels|felt|feel|became|very|seriously|gravely|terminally|mentally|looked|still|got|so|too|quite|taken|grew|made)$/.test(prev)||/^(will|health|effects?|temper|fate|luck|advised|feeling|intent|mannered|treatment|omen|wind|repute|ease|at|with|and|or|for|from|of|to)$/.test(next)))return -1;
  if(w==='hell'&&(/^(of|and|or|in|on|out|to|for|with|from|is|was|has|had|itself|yes|no|yeah|i|you|he|she|they|we|what|why|if|the|hath|freezes|bent|broke|breaks|fire|awaits)$/.test(next)||/^(like|bloody|living|absolute|pure|raise|raised|give|gave|catch|caught|all|until)$/.test(prev)))return -1;
  if(w==='shell'&&/^(out|fish|script|command|prompt|shock|company|game|casings?|fragment|fire|hole|code|account|access|fish|collection|exploded|fell|burst|hit|landed|broke|of|is|was|has|had|and|or)$/.test(next))return -1;
  if(front&&verb)return 1;
  if(front&&/^(never|always|just|soon|probably|surely|finally|eventually|also|still|perhaps)$/.test(next))return 0;
  if(!front&&(likelySubject||auxiliaries.has(prev)||finite(prev)))return -1;
  return verb||front&&w==='ill'?0:-1;
 case 'were':
  // An explicit subject needs "were". Questions often invert it with a noun.
  if(!next||!front||likelySubject&&!embeddedQuestion||auxiliaries.has(prev))return -1;
  if(hasSubject)return -1;
  if(next==='the'&&(!question||complement.has(prev))&&/^(only|first|last|same|ones|best|worst|next)$/.test(after))return 1;
  if(/^(you|we|they|he|she|it|these|those|i|the|any|some|his|her|my|your|their|such|none|others|anyone|people|children|men|women)$/.test(next))return -1;
  if(next==='there'&&(question||/^(a|an|any|more|no|some|many|other|ever)$/.test(after)))return -1;
  if(question&&(determiners.has(next)||/^(all|both|only|many|any|more|fewer|most)$/.test(next)&&!adjective&&!progressive))return -1;
  if(finite(following)&&!progressive&&!adjective)return -1;
  if(question&&!embeddedQuestion&&!complement.has(prev)&&!linkers.has(prev)){
   if(progressive&&following&&!predEnd)return -1;
   return adjective||progressive?0:-1
  }
  if(progressive||adjective&&(predEnd||/^(what|where|who|why|how|whether|if|when|which|you|they|we|he|she|i|it)$/.test(following))||pastForms.has(predicate)&&predEnd)return 1;
  if(/^(in|on|at|out|off|up|down|under|behind|inside|outside|from|with|near|through|about|almost|over|against|within)$/.test(predicate)&&following)return 1;
  if(/^(a|an)$/.test(predicate)&&following)return 1;
  if(/^(not|all|both|still|just|almost)$/.test(next)&&after||adjective)return 0;
  return -1;
 case 'its':
  if(!next||next==='own'||noun||prepositions.has(prev)&&!front)return -1;
  if(!front&&/^(raised|opened|closed|wagged|shook|turned|took|gave|found|made|held|used|saw|kept|changed|moved|showed|spread|lifted|lost|licked|put|on|by|its|has|had|was|is)$/.test(prev))return -1;
  if(front&&/^(a|an|the|not|my|your|their|our|his|her|been|mine|yours|hers|ours|theirs|me|you|him|them|us)$/.test(head))return 1;
  if(finite(after)||finite(following)||/^(own|very)$/.test(next)&&/^(existence|name|nature|heart|core|purpose|presence|essence|life|soul|foundation)$/.test(after))return -1;
  // Possessive + adjective + noun + finite verb ("Its cold surface glittered").
  if(following&&(!predEnd||predicate==='time'||continuations.has(following))){
   const rest=right.slice(right.indexOf(predicate)+2);
   if(following==='to'?rest.some(t=>auxiliaries.has(t)):rest.some(finite))return -1
  }
  if(front&&/^(getting|becoming|growing)$/.test(head)&&(adjectives.has(tail)||impersonal.has(tail)||/^(very|too|really|rather|much|so|even|a)$/.test(tail)))return 1;
  if(front&&weather.has(predicate)&&(predEnd||/^(hard|heavily|again|more|less|cats|all|like|out|pretty|nonstop)$/.test(following)||/ly$/.test(following)))return 1;
  if(front&&impersonal.has(predicate)&&predEnd)return 1;
  if(front&&/^(going|about|supposed|starting|beginning|trying)$/.test(head)&&tail==='to')return 1;
  if(front&&/^(about|high|past)$/.test(next)&&after==='time')return 1;
  if(front&&/^(here|there|back|up|down|too|ready|safe|done|wrong|late|early|fine|okay|ok|enough)$/.test(predicate)&&predEnd)return 1;
  if(front&&/^(in|on|at|under|behind|inside|outside|near|like|for|from|over|with)$/.test(head)&&tail)return 1;
  if(front&&/^(just|really|too|very|so|always|still|only|already|nearly|almost|never)$/.test(next)&&adjective&&!predEnd)return -1;
  return impersonal.has(next)||weather.has(next)||/^(light|about|here|there|up|down|like|all|still|better|worse)$/.test(next)?0:-1;
 case 'shed':case 'wed':case 'id':case 'hed':
  if(!next||noun||!front&&likelySubject)return -1;
  if(w==='id'&&/^(card|badge|number|tag|photo|check|document|is|was|and|of|for|to|scanner|theft|code|verification)$/.test(next))return -1;
  if(w==='shed'&&/^(a|an|the|his|her|its|our|their|some|light|tears?|blood|skin|weight|is|was|and|or|in|on|with|door|roof|wall|floor|window|behind|stood|fell|burned)$/.test(next))return -1;
  if(w==='wed'&&/^(in|on|at|to|the|a|his|her|their|with|and|or|last|soon|young|before|after|again|today|tomorrow|yesterday)$/.test(next))return -1;
  if(!front&&(auxiliaries.has(prev)||prepositions.has(prev)||/^(just|newly|finally|recently)$/.test(prev)))return -1;
  if(front&&(verb||pastForms.has(head)||/^(rather|better|prefer|like|never|already|just|always)$/.test(head)||/^[a-z]{3,}ed$/.test(head)))return 1;
  return front||verb?0:-1;
 case 'lets':
  if(!next||/^(me|us|him|her|them|it|you|out|in|off|loose|down|up|a|the)$/.test(next)||likelySubject)return -1;
  if(front&&(verb||next==='not'&&baseVerbs.has(after)))return 1;
  return front?0:-1;
 case 'cant':case 'wont':
  if(!next)return likelySubject?1:-1;
  if(noun||/^(of|toward|to|and|or)$/.test(next))return -1;
  if(likelySubject||front&&/^(you|i|we|he|she|they|it|anyone|somebody|someone|people)$/.test(next))return 1;
  if(prev&&!front&&!prepositions.has(prev)&&!auxiliaries.has(prev)&&verb)return 1;
  return 0;
 case 'im':
  if(!next||noun||/^(via|an|send|sent|text)$/.test(prev)||/^(me|him|her|them|you|message)$/.test(next))return -1;
  return front&&(adjective||progressive||pastForms.has(predicate)||/^(a|an|the|not|so|really|very|in|on|out|at|from|too|just|only|here|there|going|getting|being|feeling|called|sorry)$/.test(next))?1:0;
 }
 return 0
}
let apostrophe="'",wordVotes={},pendingWords={},wordCount=0,baseEdits={},scanning=false;
let autoWords={},autoCount=0,appliedTypes={},wordRows=[],rowIndex=-1;
function bookApostrophe(){
 let balance=0;
 for(const s of original){
  for(const m of s.matchAll(/\p{L}(['’])(?=\p{L})/gu))balance+=m[1]==='’'?1:-1
 }
 return balance>0?'’':"'"
}
// Keep punctuation and heading edits underneath the word corrections. An
// occurrence number stays stable across changes to "#" and escaped punctuation.
const wordTokens=/\b(?:https?:\/\/|www\.)\S+|\b[\w.+-]+@[\w.-]+|[\p{L}\p{M}\p{N}_]+(?:['’ʼ-][\p{L}\p{M}\p{N}_]+)*/giu;
const possibleWord=new RegExp('\\b(?:'+[...clearForms.keys(),...ambiguousForms.keys()].join('|')+')\\b','i');
// Retain the list for each reviewed occurrence during this session. Undo
// clears its vote immediately, leaving it undecided for the next opening.
const reviewedClasses=new Map();
function* nativeWords(i,s,forScan=false){
 const seen=new Map();
 if(!wordVotes[i]?.skip&&possibleWord.test(s)){
  const tokens=Array.from(s.matchAll(wordTokens));
  const gap=j=>s.slice(tokens[j].index+tokens[j][0].length,tokens[j+1].index);
  const joined=j=>j>=0&&j+1<tokens.length&&/^\s+$/u.test(gap(j));
  for(let j=0;j<tokens.length;j++){
   const {0:raw,index}=tokens[j],w=raw.toLowerCase();
   const split=clearForms.get(w)??ambiguousForms.get(w);
   if(!split||!(raw===w||raw===w.toUpperCase()||raw===w[0].toUpperCase()+w.slice(1)))continue;
   if(/[\/@#\\]/.test(s[index-1]||'')||/^[\/@]|^\\(?![!?])|^\.[a-z]{2,}\b/.test(s.slice(index+raw.length,index+raw.length+12)))continue;
   const n=(seen.get(w)||0)+1;seen.set(w,n);
   const key=w+'.'+n;
   // Count every occurrence before skipping it. Identical words elsewhere
   // in this paragraph must keep their own keys, decisions and text offsets.
   const reviewed=reviewedClasses.get(i+':'+key);
   if(reviewed!==undefined){
    if(!forScan)yield {key,w,raw,index,split,confidence:reviewed};
    continue
   }
   let confidence=1;
   if(ambiguousForms.has(w)){
    confidence=grammar(w,clauseContext(tokens,j,gap,joined,s));
    if(raw==='Im'&&confidence===0)confidence=1;
    if(/^(ID|IM|WED)$/.test(raw)&&confidence>=0)confidence=0
   }
   yield {key,w,raw,index,split,confidence}
  }
 }
}
// The scan runs before displaying or saving a book. Keep only changes to the
// native classification. User votes are applied separately by renderWords.
const grammarChanges=new Map();
function* grammarContexts(){
 for(let i=0;i<original.length;i++){
  const s=baseEdits[i]?.text??original[i];
  for(const {key,w,raw,index,confidence} of nativeWords(i,s,true)){
   if(!(confidence===1&&w==='were'||confidence===0&&/^(id|hed|shed|wed|ill|hell|shell)$/.test(w)))continue;
   // Keep the two halves separate. Browser offsets use UTF-16 and Python
   // indexes Unicode characters, which differ for some book illustrations.
   const end=index+raw.length;
   const before=s.slice(Math.max(0,index-1024),index).replace(/^[\uDC00-\uDFFF]/,'').split(' ').slice(-23).join(' ');
   const after=s.slice(end,end+1024).replace(/[\uD800-\uDBFF]$/,'').split(' ').slice(0,24).join(' ');
   yield {id:i+':'+key,context:[before,raw,after],confidence}
  }
 }
}
async function grammarPass(){
 grammarChanges.clear();
 const status=$('grammarStatus'),candidates=grammarContexts();
 let checked=0,source='';
 try{
  while(true){
   const batch=[];
   while(batch.length<256){
    const next=candidates.next();
    if(next.done)break;
    batch.push(next.value)
   }
   if(!batch.length)break;
   $('loading').textContent='Checking contractions with spaCy… '+checked.toLocaleString()+' checked';
   const data=await (await post('grammar',JSON.stringify({id:book.id,rows:batch.map(b=>b.context)}))).json();
   if(!data.source){
    grammarChanges.clear();
    status.textContent=data.failed?'Native rules only · spaCy check failed':'Native rules only · spaCy or English model unavailable';
    return
   }
   source=data.source;
   data.changes.forEach((change,j)=>{
    if(change)grammarChanges.set(batch[j].id,1-batch[j].confidence)
   });
   checked+=batch.length
  }
  status.textContent=checked?'spaCy ('+source+') · '+checked.toLocaleString()+' checked':'No contractions need a second pass'
 }catch(error){
  // Never mix a partially processed book with the native-only fallback.
  grammarChanges.clear();
  status.textContent='Native rules only · spaCy check failed';
  console.warn('Contraction check failed',error)
 }
}
function renderWords(i,openingReview=null){
 const base=baseEdits[i],s=base?.text??original[i],votes=wordVotes[i];
 let cursor=0,out='',applied=0;
 const pending=[],automatic=[];
 let approvals=0;
 if(!scanning){
  for(const {key,w,raw,index,split,confidence:native} of nativeWords(i,s)){
   const vote=votes?.[key],confidence=vote?native:grammarChanges.get(i+':'+key)??native;
   if(openingReview&&vote)openingReview.add(i+':'+key);
   if(!vote&&confidence<0)continue;
   let to=raw.slice(0,split)+apostrophe+raw.slice(split);
   if(/^(ill|im|id|ive)$/.test(w))to='I'+to.slice(1);
   const use=vote==='use'||(!vote&&confidence===1);
   const item={key,from:raw,to,at:index+applied,applied:use,vote};
   (confidence===1?automatic:pending).push(item);
   if(!use)continue;
   if(confidence!==1)approvals++;
   out+=s.slice(cursor,index)+to;cursor=index+raw.length;applied++;
   if(openingReview&&(!vote||confidence===1))editHistory.push([i,undefined,undefined,{key,auto:true}])
  }
 }
 autoCount+=automatic.length-(autoWords[i]?.length||0);
 if(automatic.length)autoWords[i]=automatic;else delete autoWords[i];
 if(applied)appliedTypes[i]={automatic:applied-approvals,approved:approvals};else delete appliedTypes[i];
 wordCount+=pending.length-(pendingWords[i]?.length||0);
 if(pending.length)pendingWords[i]=pending;else delete pendingWords[i];
 lines[i]=applied?out+s.slice(cursor):s;
 if(applied)edits[i]={...base,text:lines[i],remove:!!base?.remove,beforeWords:base?.text??null};
 else if(base)edits[i]=base;else delete edits[i];
 const p=$('rawBook').children[i];
 if(p){p.textContent=lines[i];markLine(p,i)}
 return applied
}
function wordMode(f=$('filter').value){return f==='words'||f==='automatic'}
function wordTotal(f){return f==='automatic'?autoCount:wordCount}
function editKinds(i){
 const base=baseEdits[i],kinds=[];
 if(base?.autoChapter)kinds.push('Chapter prefix');
 if(base?.autoBang)kinds.push('Punctuation');
 if(base&&(base.bangBase||(!base.autoChapter&&!base.autoBang)))kinds.push('Manual edit');
 if(appliedTypes[i]?.automatic)kinds.push('Automatic contraction');
 if(appliedTypes[i]?.approved)kinds.push('Approved contraction');
 return kinds.join(' · ')
}
function wordPanel(){
 scheduleKeys();
 const f=$('filter').value,mode=wordMode(f),automatic=f==='automatic';
 const item=mode?wordRows[rowIndex]:null,remaining=wordTotal(f);
 const suggestions=['main','extra','printed','pending','yes','no'].includes(f);
 $('decision').hidden=rawView||active<0||mode||collapsed||!(manualMark||suggestions);
 $('mark').textContent=$('decision').hidden?(choices[active]?'Edit mark':'Mark as…'):'Hide mark';
 $('mark').setAttribute('aria-expanded',String(!$('decision').hidden));
 $('wordPanel').hidden=rawView||!mode||active<0;
 if(!mode)return;
 $('useWord').disabled=$('keepWord').disabled=!item;
 $('wordUndo').disabled=!item?.vote;
 $('proposal').textContent=item?item.from+' → '+item.to+' · '+(item.vote==='use'?'Approved':item.vote==='keep'?'Denied':automatic?'Applied automatically':'Awaiting review'):remaining?'No matches in this search.':'No more words to review in this list.';
 const open=Object.values(group(f)).flat().filter(w=>!w.vote).length;
 $('wordTotal').textContent=remaining+' total · '+open+(automatic?' automatic':' undecided');
 $('wordPolicy').textContent=automatic?'Applied automatically. Deny to restore the original.':'Preview only. Approve to apply this change.';
 $('useWord').textContent=item?'Approve “'+item.to+'”':'Approve';
 $('keepWord').textContent=item?'Deny · '+(automatic?'restore':'keep')+' “'+item.from+'”':'Deny'
}
function decideWord(use){
 const i=active,item=wordRows[rowIndex],list=$('filter').value;
 if(rawView||!wordMode(list)||!item)return;
 const next=Math.min(rowIndex+1,rows.length-1);
 editHistory=editHistory.filter(([p,,,step])=>!(p===i&&step?.list===list&&step.key===item.key));
 editHistory.push([i,undefined,undefined,{key:item.key,list}]);
 reviewedClasses.set(i+':'+item.key,list==='automatic'?1:0);
 (wordVotes[i]??={})[item.key]=use?'use':'keep';
 renderWords(i);updateFilters();refresh(rows[next],wordRows[next]?.key)
}
$('useWord').onclick=()=>decideWord(true);
$('keepWord').onclick=()=>decideWord(false);
$('wordUndo').onclick=()=>{
 const i=active,item=wordRows[rowIndex];
 if(rawView||!wordMode()||!item?.vote)return;
 editHistory=editHistory.filter(([p,,,step])=>!(p===i&&step?.list&&step.key===item.key));
 delete wordVotes[i][item.key];
 renderWords(i);updateFilters();refresh(i,item.key)
};
// Record each correction separately, even when loading many chapters at once.
function recordChange(i,edit,saveUndo=true,graphicOnly=false){
 if(saveUndo){
  editHistory.push([i,baseEdits[i],undefined,{votes:wordVotes[i]}]);
  // A manual paragraph edit or revert supersedes the scan until undone.
  if(!graphicOnly)wordVotes[i]={skip:true}
 }
 if(edit)baseEdits[i]=edit;else delete baseEdits[i];
 renderWords(i)
}
// Apply punctuation edits before the optional chapter prefix. Keep one
// undo step per occurrence without storing a paragraph copy for each one.
function correctExclamations(i,base,limit=Infinity){
 const source=base??original[i];
 let count=0;
 const text=source.replace(/\\!/g,(match,offset)=>{
  if(count>=limit)return match;
  // Earlier replacements have shortened the string by one character each.
  editHistory.push([i,undefined,offset-count]);
  count++;
  return '!'
 });
 if(count)recordChange(i,{text,remove:!!edits[i]?.remove,autoBang:count,bangBase:base},false);
 return count
}
function withoutPrefix(i,edit){
 if(!edit?.autoBang)return edit?.remove?{text:original[i],remove:true}:undefined;
 let left=edit.autoBang;
 const text=original[i].replace(/\\!/g,m=>left-- > 0?'!':m);
 return {text,remove:!!edit.remove,autoBang:edit.autoBang}
}
function prefixCandidate(i){
 return (book.txt&&original[i].startsWith('#'))||Object.hasOwn(book.numbered,i)
}
function syncChapterPrefix(i){
 const choice=choices[i],edit=baseEdits[i];
 const marker=book.txt&&original[i].startsWith('#');
 const chapter=choice?choice.state==='yes'&&choice.kind==='Chapter':
  marker?flags[i]?.[0]==='Chapter':book.numbered[i];
 if(!chapter){
  if(edit?.autoChapter){
   recordChange(i,withoutPrefix(i,edit),false);
   editHistory=editHistory.filter(([index,,offset,word])=>index!==i||offset!==undefined||word);
   return true
  }
  return false
 }
 if(!prefixCandidate(i)||revertedPrefixes.has(i)||edit?.autoChapter||edit?.bangBase||
    (edit&&!edit.autoBang&&edit.text!==original[i]))return false;
 // Keep the title and any internal # characters. Avoid "CHAPTER CHAPTER 3".
 const rest=(edit?.text??original[i]).replace(/^#+\s*/u,'').replace(/^chapter(?=\b|\d)\s*/iu,'');
 const text='CHAPTER'+(rest?(/^[.:,–—-]/u.test(rest)?'':' ')+rest:'');
 editHistory.push([i,edit]);
 recordChange(i,{...edit,text,remove:!!edit?.remove,autoChapter:true},false);
 return true
}
function applyChange(i,edit,saveUndo=true,graphicOnly=false){
 if(!edit?.autoChapter&&prefixCandidate(i)&&(!edit||edits[i]?.autoChapter))revertedPrefixes.add(i);
 if(edit?.autoChapter)revertedPrefixes.delete(i);
 recordChange(i,edit,saveUndo,graphicOnly);
 updateFilters();
 // Keep the paragraph visible if an edit removes the current search hit.
 const q=$('find').value.trim().toLocaleLowerCase();
 if(!allowed(i,$('filter').value)|| (q&&!lines[i].toLocaleLowerCase().includes(q)&&!(choices[i]?.label||'').toLocaleLowerCase().includes(q))){
  if(!allowed(i,$('filter').value))$('filter').value='book';
  $('find').value=''
 }
 refresh(i);persist()
}
function saveCorrection(){
 const text=$('editText').innerText.trim().replace(/\s+/gu,' ');
 if(!text){$('editError').textContent='Keep at least one character in the paragraph.';return}
 if(/[\r\n]/.test($('editText').innerText.trim())){$('editError').textContent='Edit one paragraph at a time. Remove line breaks before saving.';return}
 if(text.length>original[editing].length+16384){$('editError').textContent='The change is too long for a paragraph correction.';return}
 const remove=caps[editing]?!$('editText').querySelector('img'):!!edits[editing]?.remove;
 const i=editing;
 $('editor').close();
 if(text!==lines[i])applyChange(i,text===original[i]&&!remove?null:{text,remove});
 else if(remove!==!!edits[i]?.remove){
  // A picture-only change must preserve accepted and rejected contractions.
  const base={text:original[i],...baseEdits[i],remove};
  applyChange(i,!remove&&base.text===original[i]?null:base,true,true)
 }
}
$('rawBook').ondblclick=e=>{
 const p=e.target.closest('p[data-n]');
 if(p)editParagraph(Number(p.dataset.n)-1,e.target.tagName==='IMG')
};
$('edit').onclick=()=>editParagraph(active);
$('context').ondblclick=e=>{
 if(e.target.closest('.current'))editParagraph(active,e.target.tagName==='IMG')
};
$('editSave').onclick=saveCorrection;
$('editCancel').onclick=()=>$('editor').close();
$('editor').onclose=()=>{editing=-1;$('editText').replaceChildren();$(rawView?'rawScroll':'reader').focus({preventScroll:true})};
$('editor').onkeydown=e=>{
 if((e.ctrlKey||e.metaKey)&&e.key==='Enter'){e.preventDefault();saveCorrection()}
};
$('revert').onclick=()=>{
 const i=editing;
 $('editor').close();applyChange(i,null)
};
$('undoText').onclick=()=>{
 if(!editHistory.length)return;
 const [i,old,offset,word]=editHistory.pop();
 if(word?.key){
  if(word.auto){
   reviewedClasses.set(i+':'+word.key,1);
   (wordVotes[i]??={})[word.key]='keep'
  }else delete wordVotes[i][word.key];
  renderWords(i);updateFilters();
  if(!allowed(i,$('filter').value))$('filter').value='book';
  $('find').value='';refresh(i,word.key);return
 }
 if(word){
  if(word.votes)wordVotes[i]=word.votes;else delete wordVotes[i]
 }
 if(offset===undefined){applyChange(i,old,false);return}
 const text=baseEdits[i].text.slice(0,offset)+'\\'+baseEdits[i].text.slice(offset);
 const {autoBang,bangBase,remove}=baseEdits[i];
 const previous=bangBase||remove?{text:bangBase??original[i],remove}:null;
 applyChange(i,autoBang>1?{text,remove,autoBang:autoBang-1,bangBase}:previous,false)
};
// The sidebar and the reading view are independent. Contents uses the complete
// paragraph list, so neither a review filter nor a search can hide a target.
let sections={},fileStarts=new Set(),locations=[],linkedStarts=new Set();
function sectionControls(){
 const i=active,ok=i>=0&&i<lines.length;
 const link=locations.findLast(e=>!e.file&&e.index<=i);
 const file=locations.findLast(e=>e.file&&e.index<=i&&(!link||e.index>link.index));
 $('location').textContent=ok?[link&&link.title+' · ¶ '+(link.index+1),file&&'File start · ¶ '+(file.index+1)].filter(Boolean).join('  /  '):'';
 $('location').title=$('location').textContent;
 $('sectionBtn').hidden=!!book.txt||(!sections[i]&&linkedStarts.has(i));
 $('sectionBtn').disabled=$('mark').disabled=$('edit').disabled=!ok;
 $('sectionBtn').textContent=sections[i]?'Edit section':'Add section';
 $('sectionBtn').title='Add a link without changing text, styling or narration';
 $('silentHere').disabled=!ok;
 $('silentHere').checked=ok&&!!silentMask[i];
 $('silentLabel').textContent='Silent';
 ruleStart=ok?rules.find(([a,b])=>a<=i&&i<=b)?.[0]??-1:-1;
 const reason=[];
 if(ok&&manualMask[i])reason.push('Range '+rangeName(manualRanges.find(([a,b])=>a<=i&&i<=b)));
 if(ruleStart>=0)reason.push(choices[ruleStart].kind+' · ¶ '+(ruleStart+1));
 $('muteReason').textContent=reason.join(' + ');
 $('ruleEdit').hidden=ruleStart<0;
 $('position').hidden=!reason.length&&!$('location').textContent;
 $('silentHere').title=ruleStart>=0&&!manualMask[i]?'Edit the TXT mark controlling this paragraph':'Toggle manual silence for this paragraph';
 $('toEnd').disabled=!ok||!i||!!(silentMask[i]&&silentMask.indexOf(0,i)===-1);
 $('toEnd').title=ok?'Silence paragraphs '+(i+1)+' through '+lines.length:'';
 $('quickUndo').hidden=!silenceUndo.length;
 $('quickUndo').disabled=!silenceUndo.length;
}
function boundary(p,i){
 const text=sections[i]?'Section · '+sections[i]:fileStarts.has(i)&&i?'New EPUB file':'';
 p.classList.toggle('boundary',!!text);
 if(p.dataset.n){
  p.querySelector('.breakLabel')?.remove();
  if(text){
   const label=node('span','','breakLabel');label.dataset.text=text;p.prepend(label)
  }
 }
 if(text)p.dataset.boundary=text;else delete p.dataset.boundary
}
$('sectionBtn').onclick=()=>{
 $('sectionAt').textContent=(sections[active]?'Edit section at paragraph ':'Add section at paragraph ')+(active+1);
 $('sectionName').value=sections[active]||lines[active].slice(0,120);
 $('removeSection').hidden=!sections[active];
 $('sectionDialog').showModal();$('sectionName').select()
};
function editSection(name){
 if(name)sections[active]=name;else delete sections[active];
 $('sectionDialog').close();
 const raw=$('rawBook').children[active];
 if(raw)boundary(raw,active);
 buildContents();selectRow(rowIndex);persist()
}
$('removeSection').onclick=()=>editSection('');
$('cancelSection').onclick=()=>$('sectionDialog').close();
$('sectionForm').onsubmit=e=>{
 e.preventDefault();
 const name=$('sectionName').value.trim();
 if(name)editSection(name);else $('sectionName').focus()
};
$('silentHere').onchange=()=>{
 const i=active;
 if(i<0)return;
 if(!$('silentHere').checked&&!manualMask[i]&&ruleStart>=0){
  $('silentHere').checked=true;editRule(ruleStart);return
 }
 if($('silentHere').checked)changeRange(-1,[i,i]);
 else{
  // Punch a one-paragraph hole in each covering range, including overlaps.
  silenceUndo.push({snapshot:silence});
  silence=silence.flatMap(([a,b])=>i<a||i>b?[[a,b]]:
   [...(a<i?[[a,i-1]]:[]),...(i<b?[[i+1,b]]:[])]);
  finishRangeChange('Removed ¶ '+(i+1)+' from manual silence ranges');
  if(ruleStart>=0)notify('Manual silence removed. The TXT mark at ¶ '+(ruleStart+1)+' still applies.')
 }
};
$('toEnd').onclick=()=>{
 if(active<=0)return;
 const last=lines.length-1;
 const tail=silence.findIndex(([a,b])=>a>active&&b===last);
 changeRange(tail,[active,last]);
 notify('Silent from ¶ '+(active+1)+' to the end of the book.')
};
$('quickUndo').onclick=()=>$('undoRange').click();
let inContents=false,reviewPlace=null,chapterPlace=null;
let chapters=[],chapterRows=[],chapterIndex=-1,selectedLink=null,chapterSteps=new Set();
function listPlace(){
 return {filter:$('filter').value,query:$('find').value,index:active,
         key:wordRows[rowIndex]?.key||'',raw:rawView}
}
function showPane(contents){
 inContents=contents;
 $('contentsPane').hidden=!contents;$('listPane').hidden=contents;
 for(const tab of [$('contentsTab'),$('listTab')]){
  const on=(tab.id==='contentsTab')===contents;
  tab.setAttribute('aria-selected',String(on));tab.tabIndex=on?0:-1
 }
 $('find').placeholder=contents?'Search book…':'Search this list…';
 $('find').setAttribute('aria-label',contents?'Search book':'Search this list');
 $('returnList').hidden=!returnTo
}
function profileFor(input){
 const resolved=input.contents.filter(e=>Number.isInteger(e.index));
 const useful=resolved.some(e=>e.title.trim().toLowerCase()!==input.title.trim().toLowerCase()&&
  !/^(?:start|begin(?:ning)?|cover|text|book|title(?: page)?|contents|table of contents|untitled|main(?: text)?|read|chapter 1|chapter i|body(?:matter)?|introduction to the book)$/i.test(e.title.trim()));
 const multiple=new Set(resolved.map(e=>e.index)).size>1;
 return {source:input.hasNav,preferContents:multiple||useful,
         missing:input.contents.filter(e=>e.index===null&&!e.group).length}
}
let profile,entrySteps=new Set();
function buildContents(){
 const source=profile.source;
 const entries=source?book.contents.map(e=>edits[e.index]?.autoChapter&&e.title===original[e.index]
  ?{...e,title:lines[e.index]}:e):approved()
  .filter(([,a])=>a.toc??defaults[a.kind].toc)
  .map(([i,a])=>({title:a.label||lines[i],index:Number(i),depth:0,kind:a.kind}));
 linkedStarts=new Set(entries.map(e=>e.index).filter(Number.isInteger));
 const additions=[];
 for(const [key,title] of Object.entries(sections))
  if(!linkedStarts.has(+key))additions.push({title,index:+key,depth:0,added:true});
 const linkCount=entries.filter(e=>Number.isInteger(e.index)).length+additions.length;
 for(const i of fileStarts)if(!linkedStarts.has(i)&&!sections[i])
  additions.push({title:'File start · ¶ '+(i+1),index:i,depth:0,file:true});
 for(const e of additions.sort((a,b)=>a.index-b.index)){
  const pos=entries.findIndex(x=>Number.isInteger(x.index)&&x.index>e.index);
  entries.splice(pos<0?entries.length:pos,0,e)
 }
 locations=entries.filter(e=>Number.isInteger(e.index)).sort((a,b)=>a.index-b.index);
 const panel=$('contentsList'),fragment=document.createDocumentFragment();
 chapters=[];chapterRows=[];chapterIndex=-1;selectedLink=null;
 chapterSteps.clear();entrySteps.clear();
 for(const {title,index,depth,group,kind,file,added} of entries){
  const linked=Number.isInteger(index);
  const b=node(linked?'button':'div',title,'row'+(linked?'':group?' section':' missing'));
  b.style.setProperty('--indent',Math.min(depth,6)*15+'px');
  if(linked){
   const j=chapters.length;
   const heading=flags[index];
   if(!file)entrySteps.add(j);
   const named=/^(?:chapter|chap\.?|ch\.?)(?=\s|\d|$)/i.test(title.trim());
   const number=/^(?:\d+|[ivxlcdm]+)[.:\s–—-]*$/i.test(title.trim());
   if(!file&&!added&&(source?(named||(number&&heading?.[0]==='Chapter'&&!heading[2])):kind==='Chapter'))chapterSteps.add(j);
   if(file){
    b.classList.add('unlisted');b.append(node('small',lines[index].slice(0,65)));
   }else if(added)b.append(node('small','New section · ¶ '+(index+1),'ok'));
   b.title='Go to paragraph '+(index+1);
   b.onclick=()=>goChapter(j);
   chapters.push(index);chapterRows.push(b)
  }else if(!group)b.append(node('small','No readable destination','weak'));
  fragment.append(b)
 }
 if(!linkCount)fragment.prepend(node('p',book.txt?'Use Mark as and approve a type with “Include in contents” to add a link.':'Use Add section to link a paragraph, or approve headings and rebuild contents at export.','fine'));
 // With no clear sequence of chapters, step through the linked entries.
 // Every readable entry, including subsections, remains directly clickable.
 const seq=[...chapterSteps].map(j=>chapters[j]);
 if(seq.length<2||seq.some((x,i)=>i>0&&x<=seq[i-1]))chapterSteps.clear();
 const unit=chapterSteps.size?'chapter':'entry';
 $('chapterSteps').hidden=new Set([...entrySteps].map(j=>chapters[j])).size<2;
 for(const id of ['previousChapter','nextChapter']){
  const action=(id==='previousChapter'?'Previous ':'Next ')+unit;
  $(id).textContent=action;$(id).setAttribute('aria-label',action)
 }
 panel.replaceChildren(fragment);
 const missing=profile.missing;
 const hints=additions.filter(e=>e.file).length;
 $('contentsSource').textContent=[source?'EPUB contents':'Approved marks',linkCount+' link'+(linkCount===1?'':'s'),
   missing&&missing+' unreachable',hints&&hints+' unlisted file start'+(hints===1?'':'s')].filter(Boolean).join(' · ');
 syncContents()
}
function adjacentChapter(direction){
 const steps=chapterSteps.size?chapterSteps:entrySteps;
 // The visible list can be independent of the last clicked contents link.
 let at=active;
 if(steps.has(chapterIndex))at=chapters[chapterIndex];
 let best=-1;
 for(const j of steps){
  const distance=(chapters[j]-at)*direction;
  if(distance>0&&(best<0||distance<(chapters[best]-at)*direction))best=j
 }
 return best
}
function syncContents(reveal=false){
 // Follow the closest preceding destination in reading order. Retain the
 // actual clicked link if two labels share a paragraph (e.g. part and chapter).
 let j=-1;
 for(let k=0;k<chapters.length;k++){
  if(chapters[k]<=active&&(j<0||chapters[k]>chapters[j]||
     (chapters[k]===chapters[j]&&k===chapterIndex)))j=k
 }
 chapterIndex=j;
 const b=chapterRows[j];
 $('previousChapter').disabled=adjacentChapter(-1)<0;
 $('nextChapter').disabled=adjacentChapter(1)<0;
 if(!inContents)return;
 if(b===selectedLink&&!reveal)return;
 selectedLink?.removeAttribute('aria-current');
 selectedLink=b;
 if(!b)return;
 b.setAttribute('aria-current','true');
 const panel=$('contentsList');
 if(b.offsetTop<panel.scrollTop)panel.scrollTop=b.offsetTop;
 else if(b.offsetTop+b.offsetHeight>panel.scrollTop+panel.clientHeight)
  panel.scrollTop=b.offsetTop+b.offsetHeight-panel.clientHeight
}
function goChapter(j){
 if(j<0||j>=chapters.length)return;
 chapterIndex=j;
 selectRow(chapters[j]);
 syncContents(true)
}
// Navigation changes the selection only on an explicit jump or list choice.
let places=new Map();
let lastList='book';
function rememberList(){
 if(inContents)return;
 const place=listPlace();
 if(place.index>=0)places.set(place.filter,place);
 return place
}
function offerReturn(place){
 if(!place||place.index<0||!hasList(place.filter))return;
 returnTo=place;
 $('returnList').textContent='← Return to results · '+modes[place.filter]+' · ¶ '+(place.index+1);
 $('returnList').hidden=false
}
function hasList(f){return [...$('filter').options].some(o=>o.value===f)}
function allAt(i){
 manualMark=collapsed=false;
 $('filter').value='book';$('find').value='';refresh(i)
}
function switchPane(contents){
 if(contents===inContents)return;
 const i=active>=0?active:chapterPlace?.index??0;
 if(contents){
  const place=rememberList();
  reviewPlace=place.filter!=='book'||place.query?place:returnTo||place;
  if(place.filter!=='book'||place.query)offerReturn(place)
 }else chapterPlace={index:i,raw:rawView};
 showPane(contents);
 allAt(i);
 if(!contents&&reviewPlace?.index>=0&&(reviewPlace.filter!=='book'||reviewPlace.query))offerReturn(reviewPlace);
 syncContents(true);showView(rawView)
}
$('jumpForm').onsubmit=e=>{
 e.preventDefault();
 const i=$('number').valueAsNumber-1;
 if(inContents)selectRaw(i);
 else if(!rows.includes(i)){offerReturn(rememberList());allAt(i)}
 else selectRaw(i);
 showView(rawView,true)
};
$('contentsTab').onclick=()=>switchPane(true);
$('listTab').onclick=()=>switchPane(false);
$('previousChapter').onclick=()=>goChapter(adjacentChapter(-1));
$('nextChapter').onclick=()=>goChapter(adjacentChapter(1));
$('navTabs').onkeydown=e=>{
 if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
 e.preventDefault();e.stopPropagation();
 switchPane(e.key==='Home'||(e.key!=='End'&&!inContents));
 $(inContents?'contentsTab':'listTab').focus()
};

function rememberDraft(){
 if(active<0||!$('kind').value)return;
 drafts.set(active,markValues())
}
function forgetReturn(){returnTo=null;$('returnList').hidden=true}
function syncRaw(){
 // The working paragraph array is shared with Review. Render it just once per book.
 const text=$('rawBook');
 if(!text.childElementCount){
  const fragment=document.createDocumentFragment();
  lines.forEach((line,i)=>{
   const p=node('p',line);
   p.dataset.n=i+1;markLine(p,i);
   fragment.append(p)
  });
  text.append(fragment)
 }
 rawSelected?.removeAttribute('aria-current');
 rawSelected=active<0?null:text.children[active];
 rawSelected?.setAttribute('aria-current','true');
 $('locate').disabled=$('edit').disabled=active<0;

 $('rawHint').textContent=active>=0&&edits[active]?'Edited · Double-click to change.':'Double-click a paragraph to edit it.';

}
function showView(raw,focus=false){
 rawView=raw;
 $('reader').hidden=raw;
 wordPanel();
 $('rawPanel').hidden=!raw;
 for(const tab of [$('reviewTab'),$('rawTab')]){
  const selected=(tab.id==='rawTab')===raw;
  tab.setAttribute('aria-selected',String(selected));
  tab.tabIndex=selected?0:-1;
 }
 if(raw)syncRaw();
 if(focus)$(raw?'rawScroll':'reader').focus({preventScroll:true});
 center();persist()
}
function selectRaw(i){
 if(i===active)return;
 if(!rows.includes(i)){
  if(!returnTo)offerReturn(rememberList());
  allAt(i)
 }else select(i)
}
function recall(place){
 const {filter,query,index,key,raw}=place;
 forgetReturn();showPane(false);
 $('filter').value=hasList(filter)?filter:'book';$('find').value=query;
 refresh(index,key);showView(!!raw,true)
}
$('returnList').onclick=()=>recall(returnTo);
$('rawBook').onclick=e=>{
 const p=e.target.closest('p[data-n]');
 if(!p||!window.getSelection().isCollapsed)return;
 selectRaw(Number(p.dataset.n)-1);cancelAnimationFrame(centerFrame)
};
$('reviewTab').onclick=()=>showView(false,true);
$('rawTab').onclick=()=>showView(true,true);
$('locate').onclick=()=>{center();$('rawScroll').focus({preventScroll:true})};
$('views').addEventListener('keydown',e=>{
 if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
 e.stopPropagation();e.preventDefault();
 showView(e.key==='Home'?false:e.key==='End'?true:!rawView);
 $(rawView?'rawTab':'reviewTab').focus({preventScroll:true})
});
for(const id of ['label','keep','toc','speak','through'])$(id).addEventListener('input',()=>{kindChange();rememberDraft()});
$('preserve').onchange=()=>{showExport();persist()};
function notify(msg){clearTimeout(toastTimer);$('notice').textContent=msg;$('notice').hidden=false;toastTimer=setTimeout(()=>$('notice').hidden=true,5500)}
async function post(action,body,opts={}){
 const r=await fetch('/'+action,{method:'POST',body,headers:{'X-Review':token,...opts}});
 if(!r.ok)throw new Error(await r.text());
 return r
}
// Send only the newest pending snapshot, with at most one request in flight.
let revision='',savedState='',pending='',saving=null,restoring=false,conflict=false;
// Keep exact, independent paragraph intervals. Merge only for counting and display.
let manualMask=new Uint8Array(),manualRanges=[],rules=[],effective=[];
let silence=[],silenceStart=null,silenceUndo=[],editingRange=-1,silentMask=new Uint8Array();
function mergedRanges(input){
 const merged=[];
 for(const [a,b] of input.slice().sort((x,y)=>x[0]-y[0])){
  const last=merged[merged.length-1];
  if(last&&a<=last[1]+1)last[1]=Math.max(last[1],b);
  else merged.push([a,b])
 }
 return merged
}
function markedSilence(){
 if(!book.txt)return [];
 const marks=approved(),result=[];
 marks.forEach(([key,a],n)=>{
  if(a.speak??defaults[a.kind].speak)return;
  result.push([+key,Math.min(a.end??+key,Number(marks[n+1]?.[0]??lines.length)-1)])
 });
 return result
}
function rangeName([a,b]){return '¶ '+(a+1)+(a===b?'':'–'+(b+1))}
function rangeCount(input){return input.reduce((n,[a,b])=>n+b-a+1,0)}
function markButtons(){
 scheduleKeys();
 sectionControls();
 $('markStart').disabled=active<0&&silenceStart===null;
 $('markStart').textContent=silenceStart===null?'Mark range':'Cancel start ¶ '+(silenceStart+1);
 $('markStart').title=silenceStart===null?'Start a silence range at the selected paragraph':'Cancel this start';
 $('markEnd').hidden=silenceStart===null;
 $('markEnd').disabled=active<0||active<silenceStart;
 $('markEnd').title=active<silenceStart?'Choose a paragraph at or after the start':'';
 $('markEnd').textContent='Mark end'+(active<0?'':' ¶ '+(active+1))
}
function syncSilence(){
 manualRanges=mergedRanges(silence);rules=markedSilence();
 effective=mergedRanges([...manualRanges,...rules]);
 manualMask=new Uint8Array(lines.length);
 for(const [a,b] of manualRanges)manualMask.fill(1,a,b+1);
 silentMask=manualMask.slice();
 for(const [a,b] of rules)silentMask.fill(1,a,b+1);
 $('silences').textContent='Ranges'+(effective.length?' ('+effective.length+')':'');
 $('silences').title='Manage silence ranges and type paragraph numbers';
 markButtons();
 const raw=$('rawBook').children;
 for(let i=0;i<raw.length;i++)raw[i].classList.toggle('silentRange',!!silentMask[i]);
 for(const p of $('context').children)if(p.dataset.paragraph!==undefined)
  p.classList.toggle('silentRange',!!silentMask[Number(p.dataset.paragraph)])
}
function rangePreview(){
 const a=$('silenceFirst').valueAsNumber,b=$('silenceLast').valueAsNumber;
 const valid=x=>Number.isInteger(x)&&x>=1&&x<=lines.length;
 const sample=x=>valid(x)?lines[x-1].slice(0,115)+(lines[x-1].length>115?'…':''):'';
 $('firstSample').textContent=sample(a);$('lastSample').textContent=sample(b);
 $('silenceLast').setCustomValidity(b<a?'The last paragraph must be at or after the first.':'');
 $('spanSize').textContent=valid(a)&&valid(b)&&b>=a?(b-a+1)+' paragraph'+(a===b?'':'s'):'';
 $('rangeMessage').textContent=''
}
function setRangeFields(a,b,index=-1){
 editingRange=index;
 $('applySilence').textContent=index<0?'Add range':'Save range';
 $('cancelRange').hidden=index<0;
 $('silenceFirst').max=$('silenceLast').max=lines.length;
 $('silenceFirst').value=a+1;$('silenceLast').value=b+1;rangePreview()
}
function refreshRangeList(){
 const panel=$('rangeList'),total=rangeCount(effective);
 $('rangeTotal').textContent=total+' silent paragraph'+(total===1?'':'s')+' · '+silence.length+' manual range'+(silence.length===1?'':'s')+(rules.length?' · '+rules.length+' TXT rule'+(rules.length===1?'':'s'):'');
 $('undoRange').disabled=!silenceUndo.length;
 $('rangeNote').textContent='Overlaps count once. Removing a range leaves the others in effect.';
 panel.replaceChildren();
 silence.map(([a,b],idx)=>({a,b,idx})).sort((x,y)=>x.a-y.a||x.b-y.b).forEach(({a,b,idx})=>{
  const row=node('div','','bar rangeEntry'),label=node('div','','grow');
  label.append(node('strong',rangeName([a,b])),node('small',lines[a].slice(0,65)));
  row.append(label);
  for(const [name,action] of [
   ['Go to',()=>{$('silenceDialog').close();selectRaw(a);center()}],
   ['Edit',()=>{setRangeFields(a,b,idx);$('silenceFirst').focus()}],
   ['Remove',()=>changeRange(idx,null)]
  ]){
   const button=node('button',name);button.onclick=action;
   button.title=name+' '+rangeName([a,b]);row.append(button)
  }
  panel.append(row)
 });
 for(const [a,b] of rules){
  const row=node('div','','bar rangeEntry'),btn=node('button','Edit TXT mark');
  btn.onclick=()=>{$('silenceDialog').close();editRule(a)};
  row.append(node('strong',rangeName([a,b])+' · '+choices[a].kind,'grow'),btn);panel.append(row)
 }
 if(!silence.length)panel.append(node('p','Use Mark range and Mark end while reading, or enter endpoints above.','fine'))
}
function changeRange(idx,pair){
 const old=idx<0?null:silence[idx];
 if(idx<0)idx=silence.length;
 silenceUndo.push({idx,old,insert:!pair});
 if(pair)silence.splice(idx,old?1:0,pair);
 else silence.splice(idx,1);
 finishRangeChange(pair?'Saved '+rangeName(pair):'Removed '+rangeName(old))
}
function finishRangeChange(message){
 silenceStart=null;syncSilence();persist();refreshRangeList();
 const i=Math.max(0,active);
 setRangeFields(i,i);$('rangeMessage').textContent=message
}
$('undoRange').onclick=()=>{
 const {idx,old,insert,snapshot}=silenceUndo.pop();
 if(snapshot)silence=snapshot;
 else if(insert)silence.splice(idx,0,old);
 else if(old)silence[idx]=old;
 else silence.splice(idx,1);
 finishRangeChange('Range change undone')
};
function openSilence(a,b){
 setRangeFields(a,b);refreshRangeList();
 $('silenceDialog').showModal();$('silenceFirst').focus();$('silenceFirst').select()
}
$('silences').onclick=()=>{
 const i=Math.max(0,active);
 openSilence(silenceStart??i,Math.max(silenceStart??0,i))
};
$('markStart').onclick=()=>{
 silenceStart=silenceStart===null?active:null;markButtons();
 if(silenceStart!==null)notify('Select the last paragraph and press F or choose Mark end.');
 else notify('Range selection canceled.')
};
$('markEnd').onclick=()=>openSilence(silenceStart,active);
$('silenceDone').onclick=()=>$('silenceDialog').close();
$('cancelRange').onclick=()=>{const i=Math.max(0,active);setRangeFields(i,i)};
$('silenceFirst').oninput=$('silenceLast').oninput=rangePreview;
$('silenceForm').onsubmit=e=>{
 e.preventDefault();
 const a=$('silenceFirst').valueAsNumber-1,b=$('silenceLast').valueAsNumber-1;
 if(silence.some(([x,y],i)=>i!==editingRange&&x===a&&y===b)){
  $('rangeMessage').textContent='That range is already in the list.';return
 }
 changeRange(editingRange,[a,b])
};

// Only the digest travels with routine review snapshots. The image is sent
// once per change and with EPUB exports, including temporary reviews.
let coverId='',coverSrc='',savedCoverId='',candidate=null,coverRequest=0;
function coverBytes(src){return src.slice(src.indexOf(',')+1)}
function updateCover(){
 const src=coverId?coverSrc:book.originalCover;
 $('coverAction').textContent=coverId&&!coverSrc?'Cover missing':book.hasCover||coverId?'Cover':'Add cover';
 $('coverThumb').hidden=!src;
 if(src)$('coverThumb').src=src;else $('coverThumb').removeAttribute('src')
}
function showCoverImage(src,label){
 const img=$('coverPreview');
 $('coverLabel').textContent=label;
 $('coverSize').textContent='';
 $('coverEmpty').textContent=book.hasCover||coverId&&candidate===null?'Preview unavailable':'No cover';
 $('coverEmpty').hidden=!!src;img.hidden=!src;
 img.onload=()=>{$('coverSize').textContent=img.naturalWidth+' × '+img.naturalHeight+' pixels'};
 img.onerror=()=>{img.hidden=true;$('coverEmpty').hidden=false};
 if(src)img.src=src;else img.removeAttribute('src')
}
$('coverButton').onclick=()=>{
 candidate=null;
 $('applyCover').disabled=true;
 $('applyCover').textContent='Use cover';
 $('chooseCover').textContent=coverId||book.hasCover?'Replace image…':'Choose image…';
 $('restoreCover').hidden=!coverId;
 $('restoreCover').textContent=book.hasCover?'Restore original':'Remove added cover';
 $('coverError').textContent=coverId&&!coverSrc?'Saved image unavailable. Choose a picture or undo the cover change.':'';
 showCoverImage(coverId?coverSrc:book.originalCover,coverId?'Selected cover':book.hasCover?'Original cover':'Add a cover');
 $('coverDialog').showModal();$('chooseCover').focus()
};
$('chooseCover').onclick=()=>$('coverFile').click();
async function chooseCover(file){
 if(!file)return;
 const request=++coverRequest;
 $('applyCover').disabled=true;
 $('coverError').textContent='';
 try{
  if(file.size>16*1024**2)throw Error('Choose a smaller picture (16 MiB maximum).');
  const bytes=await file.arrayBuffer(),head=new Uint8Array(bytes);
  const mime=head[0]===137&&head[1]===80?'image/png':head[0]===255&&head[1]===216?'image/jpeg':'';
  if(!mime)throw Error('Choose a JPEG or PNG image.');
  const src=await new Promise((resolve,reject)=>{
   const reader=new FileReader();
   reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(Error('Could not read this file.'));
   reader.readAsDataURL(new Blob([bytes],{type:mime}))
  });
  const img=new Image();img.src=src;
  try{await img.decode()}catch{throw Error('Cannot decode this picture. Choose a valid JPEG or PNG.')}
  const id=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');
  if(request!==coverRequest)return;
  candidate={src,id};
  showCoverImage(src,file.name);
  $('applyCover').textContent='Use cover';
  $('applyCover').disabled=id===coverId&&!!coverSrc;
  $('applyCover').focus()
 }catch(err){
  if(request===coverRequest)$('coverError').textContent=err.message
 }
}
$('coverFile').onchange=()=>{chooseCover($('coverFile').files[0]);$('coverFile').value=''};
$('coverDialog').ondragover=e=>{e.preventDefault();$('coverDialog').classList.add('drag')};
$('coverDialog').ondragleave=()=>$('coverDialog').classList.remove('drag');
$('coverDialog').ondrop=e=>{
 e.preventDefault();$('coverDialog').classList.remove('drag');chooseCover(e.dataTransfer.files[0])
};
$('restoreCover').onclick=()=>{
 coverRequest++;candidate={id:'',src:''};
 showCoverImage(book.originalCover,book.hasCover?'Original cover':'No cover');
 $('coverError').textContent='';
 $('applyCover').textContent=book.hasCover?'Use original':'Remove cover';
 $('applyCover').disabled=false;$('applyCover').focus()
};
$('cancelCover').onclick=()=>$('coverDialog').close();
$('coverDialog').onclose=()=>{coverRequest++;candidate=null;$('coverPreview').removeAttribute('src')};
$('applyCover').onclick=()=>{
 if(!candidate)return;
 if(coverId&&!coverSrc&&candidate.id===coverId)savedState='';
 coverId=candidate.id;coverSrc=candidate.src;
 $('coverDialog').close();updateCover();persist();
 notify(coverId?'Cover selected for EPUB export':book.hasCover?'Original cover restored':'Added cover removed')
};

function snapshot(){
 const wordOrder=[];
 for(const [i,,,step] of editHistory){
  if(step?.list&&wordVotes[i]?.[step.key])wordOrder.push([i,step.key,step.list])
 }
 return JSON.stringify({cover:coverId,inContents,reviewPlace:inContents?reviewPlace:listPlace(),
  chapterPlace:inContents?{index:active,raw:rawView}:chapterPlace,
  places:Object.fromEntries(places),returnTo,
  silence,sections,choices,edits,wordVotes,wordOrder,activeWord:wordRows[rowIndex]?.key,checkedExclamations:true,checkedEpubExclamations:!book.txt,revertedPrefixes:[...revertedPrefixes],active,filter:$('filter').value,zoom,raw:rawView,preserve:$('preserve').checked})
}
function saveStatus(message,error=false){
 $('saved').textContent=message;
 $('saved').style.color=error?'#ffb9a9':'';
 $('retry').hidden=!error||conflict
}
async function flushProgress(){
 try{
  while(pending!==savedState){
   const next=pending;
   saveStatus('Saving…');
   const sentCover=coverId;
   const extra=sentCover&&coverSrc&&sentCover!==savedCoverId?',"coverData":'+JSON.stringify(coverBytes(coverSrc)):'';
   const body='{"id":'+JSON.stringify(book.id)+',"revision":'+JSON.stringify(revision)+extra+',"state":'+next+'}';
   const res=await fetch('/progress',{method:'POST',body,headers:{'X-Review':token},
       keepalive:new Blob([body]).size<60000});
   if(!res.ok){
    conflict=res.status===409;
    throw new Error(await res.text())
   }
   revision=await res.text();savedState=next;savedCoverId=sentCover
  }
  saveStatus('Saved on this PC');
  return true
 }catch(e){
  saveStatus('Unsaved. '+e.message,true);
  return false
 }finally{saving=null}
}
// Compare only review work, so navigating a temporary book never triggers
// a discard warning. Opening scans establish the initial baseline.
let temporaryBaseline='';
function temporaryWork(){
 return JSON.stringify({cover:coverId,silence,sections,edits,choices,wordVotes,revertedPrefixes:[...revertedPrefixes]})
}
function unsavedWork(){
 if($('workspace').hidden)return false;
 return book?.temporary?temporaryWork()!==temporaryBaseline:!!saving||pending!==savedState
}
function persist(){
 if(restoring||!book||book.temporary||$('workspace').hidden)return;
 pending=snapshot();
 if(conflict)return;
 if(!saving&&!conflict&&pending===savedState&&!$('retry').hidden)saveStatus('No unsaved changes');
 if(!saving&&pending!==savedState)saving=flushProgress()
}
$('retry').onclick=persist;
window.addEventListener('beforeunload',e=>{
 if(unsavedWork()){e.preventDefault();e.returnValue=true}
});
async function chooseSplit(file,headers,temporary){
 const modes=await (await post('inspect',file,{...headers,'X-Temporary':temporary?'1':'0'})).json();
 const dialog=$('splitDialog'),select=$('mode');
 $('splitName').textContent=file.name;
 for(const opt of select.options){
  opt.text=(opt.value==='wrap'?'Blank lines only (wrapped text)':'Each nonblank line')+(modes[opt.value].saved?' · Saved review':'')
 }
 select.value=modes.wrap.saved&&!modes.lines.saved?'wrap':'lines';
 select.onchange=()=>{
  const m=modes[select.value];
  $('splitCount').textContent=m.total.toLocaleString()+' paragraphs'+(m.saved?' · Resume saved review':temporary?' · Temporary':'');
  $('splitPreview').replaceChildren(...m.sample.map(t=>node('li',t)));
  $('splitOpen').disabled=!m.total
 };
 select.onchange();dialog.returnValue='';dialog.showModal();
 return new Promise(resolve=>dialog.onclose=()=>resolve(dialog.returnValue==='open'))
}
async function openBook(file,demo=false,temporary=false){
 if((!file&&!demo)||$('open').disabled)return;
 if(file&&file.size>(/\.epub$/i.test(file.name)?8*1024**3:128*1024**2)){$('loading').textContent='Choose an EPUB up to 8 GiB or TXT up to 128 MiB.';$('file').value='';return}
 $('loading').textContent=file?.size>128*1024**2?'Reading the local book and removing narration from the working copy…':'Reading paragraphs…';
 $('fresh').disabled=$('sample').disabled=$('open').disabled=true;
 try{
 const headers={'X-Filename':encodeURIComponent(demo?'Harbor Lights.txt':file.name),'X-Mode':$('mode').value};
 if(file&&/\.txt$/i.test(file.name)){
  if(!await chooseSplit(file,headers,temporary)){$('loading').textContent='';return}
  headers['X-Mode']=$('mode').value
 }
 book=await (await post(demo?'demo':temporary?'fresh':'load',demo?'':file,headers)).json();
 original=book.lines;lines=original.slice();flags=book.flags;caps=book.caps||{};previews.clear();lazyGraphics.disconnect();
 restoring=true;conflict=false;revision=book.revision;
 profile=profileFor(book);manualMark=collapsed=false;
 $('number').max=lines.length;$('number').placeholder='1–'+lines.length;
 showPane(false);chapterPlace=reviewPlace=null;
 drafts.clear();forgetReturn();rawSelected=null;$('rawBook').replaceChildren();showView(false);
 const prior=book.progress;zoom=prior?.zoom??22;
 coverId=prior?.cover||'';coverSrc=book.savedCover||'';savedCoverId=coverSrc?coverId:'';
 updateCover();
 places=new Map(Object.entries(prior?.places||{}));
 sections=prior?.sections??{};fileStarts=new Set(book.fileStarts);locations=[];linkedStarts.clear();
 silence=prior?.silence??book.silence??[];silenceStart=null;silenceUndo=[];
 $('preserve').checked=book.hasNav&&(prior?.preserve??true);
 edits={};baseEdits={};editHistory=[];wordVotes=prior?.wordVotes||{};
 pendingWords={};wordCount=0;autoWords={};autoCount=0;appliedTypes={};wordRows=[];rowIndex=-1;scanning=true;apostrophe=bookApostrophe();
 for(const [i,entry] of Object.entries(prior?.edits||{})){
  const {beforeWords,...base}=entry;
  if(beforeWords===null)continue;
  if(beforeWords!==undefined)base.text=beforeWords;
  baseEdits[i]=edits[i]=base
 }
 revertedPrefixes=new Set(prior?.revertedPrefixes||[]);
 choices=prior?.choices||{};active=prior?.active??-1;
 // Older versions saved checkedExclamations even for EPUBs they never scanned.
 const checked=book.txt?prior?.checkedExclamations:prior?.checkedEpubExclamations;
 let expanded=0,unescaped=0;
 for(let i=0;i<original.length;i++){
  const priorEdit=edits[i];
  if(priorEdit)lines[i]=priorEdit.text;
  if(priorEdit?.autoBang){
   // Replay only the changes still present after any individual undos.
   correctExclamations(i,priorEdit.bangBase,priorEdit.autoBang)
  }else if(!checked&&lines[i].includes('\\!')){
   // In older reviews, retain any manual changes as the undo target.
   const base=priorEdit&&!priorEdit.autoChapter?priorEdit.text:undefined;
   unescaped+=correctExclamations(i,base)
  }
  if(edits[i]?.autoChapter)editHistory.push([i,withoutPrefix(i,edits[i])]);
  if(prefixCandidate(i)&&syncChapterPrefix(i)&&!priorEdit?.autoChapter)expanded++
 }
 // Load the saved lists before either pass. A raw-text undo records
 // "keep" without a list entry. Older reviews only listed possible words.
 reviewedClasses.clear();
 const order=prior?.wordOrder?.slice()??[];
 for(const [i,key,list] of order)reviewedClasses.set(i+':'+key,list==='automatic'?1:0);
 for(const [i,votes] of Object.entries(wordVotes)){
  for(const [key,vote] of Object.entries(votes)){
   const id=i+':'+key;
   if(key==='skip'||reviewedClasses.has(id))continue;
   const automatic=vote==='keep'&&(prior?.wordOrder!==undefined||clearForms.has(key.split('.')[0]));
   reviewedClasses.set(id,automatic?1:0);
   if(!automatic)order.push([Number(i),key,'words'])
  }
 }
 await grammarPass();
 scanning=false;
 const matchedVotes=new Set();
 let corrected=0,rescored=false;
 for(let i=0;i<lines.length;i++){
  const applied=renderWords(i,matchedVotes);
  if(applied&&prior?.edits?.[i]?.text!==lines[i])corrected+=applied;
  // A previous automatic change may have moved back to review.
  if(prior?.edits?.[i]?.beforeWords!==undefined&&prior.edits[i].text!==lines[i])rescored=true
 }
 for(const [i,key,list] of order){
  if(!matchedVotes.has(i+':'+key))continue;
  if(list==='automatic'&&wordVotes[i][key]==='keep')editHistory.push([i,undefined,undefined,{key,auto:true}]);
  editHistory.push([i,undefined,undefined,{key,list}])
 }
 clearTimeout(toastTimer);$('notice').hidden=true;
 $('bookTitle').textContent=book.title;$('bookTitle').title=book.name;
 $('home').hidden=true;$('workspace').hidden=false;$('find').value='';
 updateFilters();

 reviewPlace=prior?.reviewPlace??{
  filter:prior?.filter||(count('main')?'main':count('extra')?'extra':'book'),
  query:'',index:active,key:prior?.activeWord||'',raw:prior?.raw??false
 };
 chapterPlace=prior?.chapterPlace??null;
 showPane(prior?.inContents??profile.preferContents);
 // Older reviews could include printed contents in Likely headings.
 if(reviewPlace.index>=0&&allowed(reviewPlace.index,'printed')&&
    ['main','extra'].includes(reviewPlace.filter))reviewPlace.filter='printed';
 $('filter').value=inContents||!hasList(reviewPlace.filter)?'book':reviewPlace.filter;
 if(prior?.returnTo)offerReturn(prior.returnTo);
 else if(inContents&&reviewPlace.index>=0&&(reviewPlace.query||reviewPlace.filter!=='book'))offerReturn(reviewPlace);
 $('find').value=inContents?'':reviewPlace.query;
 size(0);
 refresh(inContents?(chapterPlace?.index??(active>=0?active:0)):reviewPlace.index,
         inContents?null:reviewPlace.key);
 showView(inContents?(chapterPlace?.raw??prior?.raw??false):reviewPlace.raw);
 $('temporaryLabel').hidden=!book.temporary;
 temporaryBaseline=book.temporary?temporaryWork():'';
 savedState=pending=book.temporary?'':snapshot();restoring=false;
 saveStatus(book.temporary?'Autosave off · Export to keep edits':prior?'Saved on this PC':'Autosave on this PC');
 if(expanded||unescaped||corrected||rescored){savedState='';persist()}
 if(expanded||unescaped||corrected){
  const total=expanded+unescaped+corrected;
  notify(total+' automatic correction'+(total===1?'':'s')+' · See Edited paragraphs')
 }else if(prior&&(Object.keys(choices).length||Object.keys(edits).length))notify('Review restored');
 else if(book.narrated)notify('Narration removed from the working copy. The original is unchanged.');

 $('loading').textContent='';
 }catch(e){$('loading').textContent=e.message}
 finally{$('fresh').disabled=$('sample').disabled=$('open').disabled=false;$('freshFile').value=$('file').value=''}
}
function state(i){return choices[i]?.state}
function allowed(i,f){
 if(f==='automatic')return !!autoWords[i];
 if(f==='words')return !!pendingWords[i];
 if(f==='caps')return !!caps[i];
 if(f==='edits')return !!edits[i];
 const flag=flags[i];
 const printed=flag?.[1].includes('possible contents list');
 if(f==='printed')return !!printed;
 if(printed&&(f==='main'||f==='extra'))return false;
 return f==='book'||(f==='yes'||f==='no'?state(i)===f:f==='pending'?flag&&!state(i):flag&&!!flag[2]===(f==='extra'))
}
function group(f){return f==='automatic'?autoWords:f==='words'?pendingWords:f==='caps'?caps:f==='edits'?edits:f==='yes'||f==='no'?choices:flags}
function count(f){
 if(wordMode(f))return wordTotal(f);
 if(f==='book')return lines.length;
 return Object.keys(group(f)).filter(i=>allowed(i,f)).length
}
function updateFilters(){
 const sel=$('filter'),old=sel.value;sel.replaceChildren();
 const counts=Object.fromEntries(Object.keys(modes).map(f=>[f,count(f)]));
 const unanswered=Object.values(pendingWords).flat().filter(w=>!w.vote).length;
 function add(title,keys){
  const g=node('optgroup','');g.label=title;
  for(const k of keys){
   if(!counts[k])continue;
   if(k==='pending'&&counts.pending===counts.main+counts.extra+counts.printed&&
      [counts.main,counts.extra,counts.printed].filter(Boolean).length===1&&old!==k)continue;
   const label=k==='words'&&unanswered?unanswered+' pending · Contractions':modes[k];
   g.append(new Option(label+' ('+counts[k]+')',k))
  }
  if(g.childElementCount)sel.append(g)
 }
 if(profile.preferContents)add('Text review',['words','caps']);
 add(profile.preferContents?'Optional headings':'Structure',['main','extra','printed','pending']);
 if(!profile.preferContents)add('Text review',['words','caps']);
 add('Inspect changes',['automatic','edits','yes','no']);
 add('Read',['book']);
 sel.value=hasList(old)?old:'book';
 $('counts').textContent=counts.yes+' approved · '+counts.no+' dismissed · '+counts.edits+' edited · '+unanswered+' possible contractions awaiting review';
 $('listTab').textContent=unanswered?'Review list ('+unanswered+')':'Review list';
 $('listTab').title=unanswered?'Possible contractions awaiting review':'Browse paragraphs and review suggestions';
 if(returnTo&&!hasList(returnTo.filter))forgetReturn();
 $('undoText').disabled=!editHistory.length;
 $('export').disabled=false;
 buildContents();syncSilence()
}
function refresh(want=-1,key=null){
 const q=$('find').value.trim().toLocaleLowerCase(),f=$('filter').value;
 lastList=f;
 $('all').hidden=f==='book';
 $('filter').hidden=$('filter').length===1;
 rows=[];wordRows=[];
 const source=group(f);
 const consider=i=>{
  if(!allowed(i,f))return;
  const match=!q||lines[i].toLocaleLowerCase().includes(q);
  if(wordMode(f)){
   for(const item of source[i]){
    if(!match&&!item.from.toLocaleLowerCase().includes(q)&&!item.to.toLocaleLowerCase().includes(q))continue;
    rows.push(i);wordRows.push(item)
   }
  }else if(match||(choices[i]?.label||'').toLocaleLowerCase().includes(q))rows.push(i)
 };
 if(f==='book')lines.forEach((_,i)=>consider(i));else Object.keys(source).forEach(i=>consider(Number(i)));
 let idx=key?rows.findIndex((i,j)=>i===want&&wordRows[j]?.key===key):-1;
 if(idx<0)idx=rows.findIndex(i=>i>=want);
 selectRow(idx<0?0:idx)
}
function node(tag,s,cls=''){let n=document.createElement(tag);n.textContent=s;n.className=cls;return n}
function list(){
 const q=$('queue'),f=$('filter').value;
 q.replaceChildren();
 $('total').textContent=wordMode(f)?rows.length+' of '+wordTotal(f)+' words':rows.length.toLocaleString()+' of '+lines.length.toLocaleString()+' paragraphs';
 $('pager').hidden=rows.length<=limit;$('page').textContent='Page '+(page+1)+' / '+Math.ceil(rows.length/limit);
 $('pgPrev').disabled=!page;$('pgNext').disabled=(page+1)*limit>=rows.length;
 for(let j=page*limit;j<Math.min(rows.length,(page+1)*limit);j++){
  const i=rows[j],b=node('button','','row'),a=choices[i],word=wordRows[j];
  b.setAttribute('aria-current',String(rowIndex===j));
  if(word){
   b.append(node('small','¶ '+(i+1)+' · '+word.from+' → '+word.to+' · '+(word.vote==='use'?'Approved':word.vote==='keep'?'Denied':f==='automatic'?'Applied':'Awaiting review'),word.vote==='use'?'ok':'weak'));
   const end=word.at+(word.applied?word.to.length:word.from.length);
   b.append(node('span',lines[i].slice(Math.max(0,word.at-18),word.at)+(word.vote==='keep'?word.from:word.to)+lines[i].slice(end,end+45)))
  }else{
   const mark=state(i)==='yes'?(book.txt&&!(a.speak??defaults[a.kind].speak)?'Approved · Silent':'Approved'):state(i)==='no'?'Dismissed':flags[i]?.[2]?'Possible':'';
   const label=f==='edits'?editKinds(i):edits[i]?'Edited':'';
   b.append(node('small',[i+1,mark,a?.kind||flags[i]?.[0],caps[i]?(edits[i]?.remove?'Graphic removed':'Graphic'):'',label].filter(Boolean).join('   ·   '),state(i)==='yes'?'ok':flags[i]?.[2]?'weak':''));
   b.append(node('span',f==='edits'?lines[i].slice(0,180):a?.label||lines[i].slice(0,180)))
  }
  b.onclick=()=>selectRow(j);q.append(b)
 }
 const sel=q.querySelector('[aria-current=true]');
 if(sel){if(sel.offsetTop<q.scrollTop)q.scrollTop=sel.offsetTop;else if(sel.offsetTop+sel.offsetHeight>q.scrollTop+q.clientHeight)q.scrollTop=sel.offsetTop+sel.offsetHeight-q.clientHeight}
 else q.scrollTop=0;
 if(!rows.length)q.append(node('p','No matches here. Try another list or clear the search.','fine'))
}
function select(i){selectRow(rows.indexOf(i))}
function selectRow(j){
 const i=rows[j]??-1;
 if(i!==active){
  manualMark=collapsed=false;$('decision').scrollTop=0
 }
 const unit=$('filter').value==='book'&&!$('find').value?'paragraph':'result';
 for(const id of ['prev','next']){
  const name=(id==='prev'?'Previous ':'Next ')+unit;
  $(id).setAttribute('aria-label',name);$(id).title=name;
  $(id).replaceChildren(document.createTextNode(id==='prev'?'← Prev':'Next'),node('span',' '+unit,'stepUnit'));
  if(id==='next')$(id).append(' →')
 }
 $('number').value=i<0?'':i+1;
 $('edit').textContent=i>=0&&caps[i]?'Edit paragraph':'Edit text';
 active=i;markButtons();rowIndex=i<0?-1:j;page=Math.max(0,Math.floor(rowIndex/limit));
 syncContents();if(!inContents)list();

 $('prev').disabled=j<=0;$('next').disabled=j<0||j>=rows.length-1;
 $('where').textContent=i<0?'':unit==='paragraph'?'¶ '+(i+1)+' of '+lines.length:(j+1)+' of '+rows.length+'  ·  ¶ '+(i+1);
 $('undo').disabled=i<0||!choices[i];
 const el=$('context');el.replaceChildren();wordPanel();
 if(rawView)syncRaw();
 if(i<0){el.append(node('p','Choose another list or use All paragraphs to find a paragraph.'));persist();return}
 const a=choices[i],flag=flags[i],form=drafts.get(i)||a;
 setMark(form?.kind||flag?.[0]||'Body text',form);
 $('status').textContent=a?.state==='yes'?'Approved':a?.state==='no'?'Dismissed':flag?'Suggestion':'Manual mark';
 $('status').className=a?.state==='yes'?'ok':'';
 $('yes').textContent=a?.state==='yes'?'Update approval':'Approve';
 kindChange();
 for(let k=Math.max(0,i-2);k<=Math.min(lines.length-1,i+2);k++){
 const cur=i===k;
 const p=node(cur?'div':'button','','para'+(cur?' current':''));
 boundary(p,k);p.dataset.paragraph=k;p.classList.toggle('silentRange',!!silentMask[k]);
 const pos=cur?'Selected':k<i?'Before':'After';
 p.append(node('small',pos+'  ·  ¶ '+(k+1)+(edits[k]?'  ·  Edited':'')+(caps[k]&&edits[k]?.remove?'  ·  Graphic removed':'')+(state(k)==='yes'?'  ·  Approved':'')),document.createTextNode(lines[k]));
 if(visibleGraphic(k))p.insertBefore(makeGraphic(k),p.lastChild);
 const word=cur&&wordMode()?wordRows[rowIndex]:null;
 if(word){
  p.lastChild.remove();
  p.append(document.createTextNode(lines[k].slice(0,word.at)),node('mark',word.vote==='keep'?word.from:word.to),document.createTextNode(lines[k].slice(word.at+(word.applied?word.to.length:word.from.length))))
 }
 if(!cur){p.title='Review this paragraph';p.onclick=()=>jump(k)}
 el.append(p)
 }
 center();persist()
}
function center(){
 cancelAnimationFrame(centerFrame);
 centerFrame=requestAnimationFrame(()=>{
  const box=$(rawView?'rawScroll':'reader');
  const sel=rawView?rawSelected:box.querySelector('.current mark')||box.querySelector('.current');
  if(!sel)return;
  const delta=sel.getBoundingClientRect().top-box.getBoundingClientRect().top;
  box.scrollTop+=delta-Math.max(10,(box.clientHeight-sel.offsetHeight)/2);
  if(matchMedia('(max-width:750px)').matches&&document.activeElement!==$('find')){
   if(rawView)$('toolbar').scrollIntoView({block:'start'});
   else if(document.activeElement===$('reader'))sel.scrollIntoView({block:'center'})
  }
 })
}
// Reflow can move the selected paragraph by many screens in a long book.
let resizeTimer;
window.addEventListener('resize',()=>{
 clearTimeout(resizeTimer);
 resizeTimer=setTimeout(()=>{if(!$('workspace').hidden)center()},80)
});
function jump(i){selectRaw(i)}
function size(delta){scheduleKeys();zoom=Math.min(40,Math.max(16,zoom+delta));document.documentElement.style.setProperty('--size',zoom+'px');center();persist()}
function defaultEnd(i,kind){
 if(!book.txt||!['Dedication','Table of contents','Index','List of tables','List of illustrations'].includes(kind))return i;
 if(kind==='Dedication'&&!/^dedication[.:\s]*$/i.test(lines[i]))return i;
 for(let j=i+1;j<lines.length;j++){
  if(choices[j]?.state==='yes'||(flags[j]&&!flags[j][2]))return j-1;
  if(kind==='Dedication'&&j>=i+8)return i+1
 }
 return kind==='Dedication'?Math.min(i+1,lines.length-1):lines.length-1
}
function markValues(){
 return {kind:$('kind').value,label:$('label').value.trim(),keep:$('keep').checked,
         toc:$('toc').checked,speak:$('speak').checked,end:Number($('through').value)-1}
}
function setMark(kind,form){
 $('typeQuery').hidden=true;$('typeQuery').value='';$('typeSearch').textContent='Find type';
 markTypes(kind);
 applyMarkDefaults(kind,form)
}
function applyMarkDefaults(kind,form){
 const base=defaults[kind];
 $('toc').checked=form?.toc??base.toc;
 $('speak').checked=form?.speak??base.speak;
 $('through').min=active+1;$('through').max=lines.length;
 $('through').value=(form?.end??defaultEnd(active,kind))+1;
 $('keep').checked=form?.keep??(!book.txt||(!flags[active]&&lines[active].length>75));
 $('label').value=form?.label||'';
 $('label').placeholder=lines[active].slice(0,70);
 $('voiceRow').hidden=!book.txt;
 kindChange()
}
function kindChange(){
 const kind=$('kind').value,flag=flags[active];
 $('label').disabled=$('labelRow').hidden=!$('toc').checked;
 $('rangeRow').hidden=!book.txt||$('speak').checked;
 const end=Number($('through').value)-1;
 $('endText').textContent=Number.isInteger(end)&&end>=active&&end<lines.length?' Silent through “'+lines[end].slice(0,55)+'”':'';
 $('why').textContent=flag?.[0]===kind?(flag[2]?'Possible · ':'Likely · ')+flag[1]:'Manual selection';
 const effects=[];
 if(kind==='Chapter'&&prefixCandidate(active)&&!baseEdits[active]&&!revertedPrefixes.has(active))
  effects.push('Add CHAPTER prefix');
 if(!$('keep').checked)effects.push('Apply '+kind+' styling');
 if($('toc').checked)effects.push(book.hasNav?'Link only if rebuilding contents':'Include in contents');
 if([...groups['Book identification'],...groups.Publication].includes(kind))
  effects.push(book.txt&&kind==='Book title'?'Set book title':'Fill eligible metadata');
 $('effect').textContent=effects.join(' · ');
 $('effect').hidden=!effects.length
}
function showMark(open){
 if(open&&wordMode()){offerReturn(rememberList());allAt(active)}
 manualMark=open;collapsed=!open;
 if(open){
  showView(false);$('kind').focus({preventScroll:true})
 }else{wordPanel();$('mark').focus({preventScroll:true})}
 center()
}
$('mark').onclick=()=>showMark($('decision').hidden);
$('hideMark').onclick=()=>showMark(false);
function editRule(i){
 selectRaw(i);showMark(true);$('speak').focus()
}
$('ruleEdit').onclick=()=>editRule(ruleStart);
$('typeSearch').onclick=()=>{
 const input=$('typeQuery');
 input.hidden=!input.hidden;
 $('typeSearch').textContent=input.hidden?'Find type':'All types';
 if(!input.hidden)input.focus();
 else{markTypes(drafts.get(active)?.kind||choices[active]?.kind||flags[active]?.[0]||'Body text');$('kind').focus()}
};
$('typeQuery').oninput=()=>{
 const input=$('typeQuery');
 markTypes($('kind').value,input.value);
 if($('kind').value){applyMarkDefaults($('kind').value);rememberDraft()}
};
function decide(answer){
 if(active<0||$('decision').hidden||!$('kind').value)return;
 const i=active,idx=rows.indexOf(i),f=$('filter').value;
 const a={state:answer,...markValues()};
 if(!a.toc)a.label='';
 if(!book.txt||a.speak||answer==='no')a.end=i;
 else if(!$('through').reportValidity())return;
 drafts.delete(active);
 choices[i]=a;
 syncChapterPrefix(i);
 const stay=manualMark||f==='book';
 manualMark=false;
 const advance=stay?undefined:rows.slice(idx+1).concat(rows.slice(0,idx)).find(k=>!state(k));
 updateFilters();
 if(stay){refresh(i)}
 else if(['yes','no','caps','edits'].includes(f)){refresh(rows[idx+1]??i)}
 else if(advance!==undefined)refresh(advance);
 else{
 refresh(i);
 if(f==='main'&&count('extra'))notify('Likely headings reviewed. Select Other possibilities in the list menu or export your copy.');
 else notify('This list is reviewed. Check Approved or export your copy.')
 }
 persist()
}
function undo(){
 const i=active;
 if(i<0||$('decision').hidden||!choices[i])return;
 drafts.delete(i);forgetReturn();delete choices[i];
 syncChapterPrefix(i);
 updateFilters();
 if(!allowed(i,$('filter').value)){$('filter').value='book';$('find').value=''}
 refresh(i);persist()
}
function approved(){return Object.entries(choices).filter(([i,a])=>a.state==='yes')}
function exportRequest(format){
 return JSON.stringify({id:book.id,format,coverData:format==='epub'&&coverId?coverBytes(coverSrc):'',marks:approved(),silence,sections,edits,preserve:$('preserve').checked})
}
let previewNumber=0;
async function showExport(){
 const n=++previewNumber;
 const replacement=approved().some(([,a])=>a.toc??defaults[a.kind].toc);
 $('preserveRow').hidden=book.txt||!book.hasNav||!replacement;
 const keep=book.hasNav&&(!replacement||$('preserve').checked);
 const muted=rangeCount(effective);
 const auto=Object.values(appliedTypes).reduce((n,t)=>n+t.automatic,0)+Object.values(baseEdits).reduce((n,e)=>n+(e.autoBang||0)+Number(!!e.autoChapter),0);
 const pending=Object.values(pendingWords).flat().filter(w=>!w.vote).length;
 const removed=Object.values(edits).filter(e=>e.remove).length;
 const amount=(n,unit,plural=unit+'s')=>n+' '+(n===1?unit:plural);
 $('summary').textContent=[coverId&&(book.hasCover?'Cover replaced':'Cover added'),amount(count('edits'),'edited paragraph'),amount(auto,'automatic fix','automatic fixes'),
  pending&&amount(pending,'pending contraction')+' excluded',removed&&amount(removed,'opening graphic')+' removed',
  count('pending')&&amount(count('pending'),'optional structure suggestion')+' excluded'].filter(Boolean).join(' · ');
 $('outline').replaceChildren();$('metadata').replaceChildren();
 $('silentList').hidden=!muted;
 $('silentCount').textContent=muted+' silent paragraph'+(muted===1?'':'s')+' in Abogen';
 $('ranges').textContent=effective.map(rangeName).join('  •  ');
 $('explain').textContent=(keep?'Original contents and added sections are preserved. ':book.hasNav?'Approved links and added sections replace original contents. ':'')+
  (muted?'Silent text stays visible. ':'')+(book.narrated?'Embedded audio and synchronization data removed. ':'')+
  'Markdown includes text only, without narration settings.';
 const all=muted===lines.length;
 $('err').textContent=all?'Leave at least one paragraph available for narration before exporting the EPUB.':'';
 $('make').disabled=$('md').disabled=true;
 $('outlineStatus').textContent='Checking contents and metadata…';
 if(!$('dialog').open)$('dialog').showModal();
 try{
  const info=await (await post('preview',exportRequest('epub'))).json();
  if(n!==previewNumber)return;
  for(const e of info.contents){
   const li=node('li',e.title);
   li.style.marginInlineStart=Math.min(e.depth,6)+'em';
   if(!e.group)li.append(node('small',e.index===null?'No readable paragraph':
     (sections[e.index]===e.title?'Added · ':'')+'¶ '+(e.index+1)));
   $('outline').append(li)
  }
  $('outlineStatus').textContent='Contents · '+amount(info.contents.length,'entry','entries');
  for(const [field,values] of Object.entries(info.changed))
   $('metadata').append(node('div',field+' → '+values.join(', ')));
  if(JSON.stringify(mergedRanges(info.ranges))!==JSON.stringify(effective))
   throw new Error('The exported silence does not match the review. Check the ranges before saving.');
  if(coverId&&!coverSrc)$('err').textContent='Saved image unavailable. Close this dialog and open Cover to choose or restore a picture.';
  $('make').disabled=all||!!(coverId&&!coverSrc)
 }catch(e){
  if(n!==previewNumber)return;
  $('outlineStatus').textContent='Preview unavailable';$('err').textContent=e.message
 }finally{
  if(n===previewNumber)$('md').disabled=false
 }
}
async function save(ext){
 const n=previewNumber,ready=!$('make').disabled;
 $('err').textContent='Building and checking the copy…';$('md').disabled=$('make').disabled=$('preserve').disabled=true;
 try{
 const r=await post('save',exportRequest(ext));
 const url=URL.createObjectURL(await r.blob()),a=document.createElement('a');
 a.href=url;a.download=book.name.replace(/\.[^.]+$/,'')+'-chapters.'+ext;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
 if(n!==previewNumber)return;
 if(book.temporary&&ext==='epub')temporaryBaseline=temporaryWork();
 $('err').textContent='Sent '+a.download+' to your browser’s downloads.'
 }catch(e){$('err').textContent=e.message}
 finally{
  $('preserve').disabled=false;
  if(n===previewNumber){$('md').disabled=false;$('make').disabled=!ready}
 }
}
$('open').onclick=()=>$('file').click();
$('file').onchange=()=>openBook($('file').files[0]);
$('fresh').onclick=()=>$('freshFile').click();
$('freshFile').onchange=()=>openBook($('freshFile').files[0],false,true);
$('sample').onclick=()=>openBook(null,true);
$('menu').onclick=()=>{
 $('bookInfo').textContent=book.name+' · '+lines.length.toLocaleString()+' paragraphs'+(book.narrated?' · Embedded narration removed':'');
 $('bookMenu').showModal()
};
$('menuDone').onclick=()=>$('bookMenu').close();
$('other').onclick=$('reopen').onclick=async()=>{
 $('bookMenu').close();
 $('other').disabled=true;
 try{
  persist();
  if(saving)await saving;
  if(unsavedWork()&&!confirm(book.temporary?
    'Discard the changes in this temporary review? Cancel to export a copy first.':
    'Your latest changes have not been saved. Discard them and change books?'))return;
  pending=savedState;$('workspace').hidden=true;$('home').hidden=false;
  clearTimeout(toastTimer);$('notice').hidden=true;$('open').focus()
 }finally{$('other').disabled=false}
};
$('filter').onchange=()=>{
 const f=$('filter').value;
 if(active>=0)places.set(lastList,{...listPlace(),filter:lastList});
 forgetReturn();manualMark=collapsed=false;
 const prior=places.get(f);
 $('find').value=prior?.query||'';
 refresh(prior?.index??-1,prior?.key);
 showView(prior?.raw??['caps','edits'].includes(f),true)
};
$('all').onclick=()=>{offerReturn(rememberList());allAt(Math.max(0,active));$('find').focus()};
$('find').oninput=()=>{
 if(inContents){
  const q=$('find').value;switchPane(false);$('find').value=q
 }
 refresh()
};
$('kind').onchange=()=>{applyMarkDefaults($('kind').value);rememberDraft()};
$('prev').onclick=()=>selectRow(rowIndex-1);$('next').onclick=()=>selectRow(rowIndex+1);
$('pgPrev').onclick=()=>selectRow((page-1)*limit);$('pgNext').onclick=()=>selectRow((page+1)*limit);
$('yes').onclick=()=>decide('yes');$('no').onclick=()=>decide('no');$('undo').onclick=undo;
$('smaller').onclick=()=>size(-2);$('larger').onclick=()=>size(2);
$('reset').onclick=()=>{if(confirm('Clear decisions and text edits? The cover, silence ranges and section links will be kept.')){
 for(const i of Object.keys(flags))if(book.numbered[i]||(book.txt&&flags[i][0]==='Chapter'&&original[i].startsWith('#')))revertedPrefixes.add(Number(i));
 $('bookMenu').close();places.clear();manualMark=collapsed=false;
 choices={};drafts.clear();edits={};baseEdits={};editHistory=[];pendingWords={};wordCount=0;autoWords={};autoCount=0;appliedTypes={};wordRows=[];rowIndex=-1;wordVotes={};
 reviewedClasses.clear();grammarChanges.clear();
 for(let i=0;i<original.length;i++)if(possibleWord.test(original[i]))wordVotes[i]={skip:true};
 showPane(false);reviewPlace=chapterPlace=null;
 lines=original.slice();$('rawBook').replaceChildren();forgetReturn();updateFilters();$('filter').value=count('main')?'main':'book';$('find').value='';refresh();persist()}};
$('export').onclick=showExport;$('make').onclick=()=>save('epub');$('md').onclick=()=>save('md');$('cancel').onclick=()=>$('dialog').close();
// The key handler, shortcut strip, tooltips and reference share the same actions.
function focusReading(){
 $(rawView?'rawScroll':'reader').focus({preventScroll:true})
}
function focusField(id){
 $(id).focus();$(id).select()
}
function stepContents(direction){
 switchPane(true);
 goChapter(adjacentChapter(direction));
 focusReading()
}
function commands(){
 const markOpen=!$('decision').hidden,words=!$('wordPanel').hidden;
 const range=silenceStart!==null,unit=chapterSteps.size?'chapter':'entry';
 const section=!!sections[active],result=$('filter').value!=='book'||$('find').value.trim();
 const entries=!$('chapterSteps').hidden&&active>=0;
 const items=[];
 function add(group,key,label,id,enabled=true,run=null){
  const control=$(id);
  items.push({group,key,label,id,enabled:!!enabled&&!control.disabled,
   run:run||(()=>control.click())})
 }
 add('Navigate','C','Contents','contentsTab',true,()=>{switchPane(true);focusReading()});
 add('Navigate','V','Review list','listTab',true,()=>{switchPane(false);focusReading()});
 add('Navigate','G','Go to paragraph','number',true,()=>focusField('number'));
 add('Navigate','/',inContents?'Search book':'Search list','find',true,()=>focusField('find'));
 add('Navigate','←',result?'Previous result':'Previous paragraph','prev');
 add('Navigate','→',result?'Next result':'Next paragraph','next');
 add('Navigate','[','Previous '+unit,'previousChapter',entries,()=>stepContents(-1));
 add('Navigate',']','Next '+unit,'nextChapter',entries,()=>stepContents(1));
 add('Read and edit','R',rawView?'Review':'Raw text',rawView?'reviewTab':'rawTab');
 add('Read and edit','E','Edit text','edit');
 add('Read and edit','M',markOpen?'Close mark':choices[active]?'Edit mark':'Mark as','mark');
 add('Read and edit','A',section?'Edit section':'Add section','sectionBtn',!$('sectionBtn').hidden);
 add('Read and edit','−','Smaller text','smaller',zoom>16);
 add('Read and edit','+','Larger text','larger',zoom<40);
 add('Read and edit','Shift+C','Book cover','coverButton');
 add('Read and edit','X','Export copy','export');
 add('Read and edit','?','Shortcuts','keyHelp');
 add('Read and edit','Esc',range?'Cancel range':'Close mark',range?'markStart':'hideMark',range||markOpen);
 add('Review','Y','Approve',words?'useWord':'yes',words||markOpen);
 add('Review','N',words?'Deny':'Dismiss',words?'keepWord':'no',words||markOpen);
 add('Review','U',rawView?'Undo edit':'Undo decision',rawView?'undoText':words?'wordUndo':'undo',rawView||words||markOpen);
 add('Silence','S',ruleStart>=0&&!manualMask[active]?'Edit TXT silence':
      manualMask[active]?'Clear silence here':'Silent','silentHere');
 add('Silence','Shift+S','Silence to end','toEnd');
 add('Silence','B','Begin range','markStart',!range);
 add('Silence','F','Finish range','markEnd',range);
 add('Silence','Shift+R','Manage ranges','silences');
 add('Silence','Shift+U','Undo silence','quickUndo');
 return items
}
function shortcutHint(key,label){
 const hint=node('span','','keyHint');
 hint.append(node('kbd',key),document.createTextNode(label));
 return hint
}
function showKeys(){
 const content=$('keyList');
 content.replaceChildren();
 let last='',group;
 for(const cmd of commands()){
  if(last!==cmd.group){
   last=cmd.group;group=node('section','');
   group.append(node('h3',last));content.append(group)
  }
  const hint=shortcutHint(cmd.key,cmd.label);
  if(!cmd.enabled){
   hint.classList.add('inactive');
   hint.append(node('small','Unavailable'))
  }
  group.append(hint)
 }
 $('keyDialog').showModal();
 $('keyClose').focus()
}
$('keyHelp').onclick=showKeys;
$('keyClose').onclick=()=>$('keyDialog').close();
$('shortcuts').onclick=()=>{$('bookMenu').close();showKeys()};

function fieldFocused(el){
 return el.isContentEditable||el.matches('select,textarea,input:not([type=checkbox]):not([type=radio])')
}
function fitHints(){
 const strip=$('keyHints');
 for(const hint of strip.children)
  hint.style.visibility=hint.offsetLeft+hint.offsetWidth<=strip.clientWidth?'visible':'hidden'
}
new ResizeObserver(fitHints).observe($('keyHints'));
const keyNames={'←':'ArrowLeft','→':'ArrowRight','−':'-','+':'Plus',Esc:'Escape'};
const originalTitles=new WeakMap();
function refreshKeys(){
 if($('workspace').hidden||!book)return;
 const keys=new Map();
 for(const cmd of commands()){
  const el=$(cmd.id);
  // A few titles are regenerated when the paragraph or navigation mode changes.
  const prev=originalTitles.get(el);
  const base=prev&&el.title===prev.rendered?prev.base:el.title;
  const rendered=cmd.enabled?(base||cmd.label)+' ('+cmd.key+')':base;
  if(el.title!==rendered)el.title=rendered;
  originalTitles.set(el,{base,rendered});
  if(cmd.enabled){
   el.setAttribute('aria-keyshortcuts',keyNames[cmd.key]||cmd.key);
   keys.set(cmd.key,cmd.label)
  }else el.removeAttribute('aria-keyshortcuts')
 }
 $('silentHere').parentNode.title=$('silentHere').title;
 const strip=$('keyHints'),focus=document.activeElement;
 const hints=[];
 if(fieldFocused(focus)){
  if(focus===$('kind'))hints.push(['M','Close mark'],['Tab','Next control'],['Esc','Close mark']);
  else{
   if(focus===$('number'))hints.push(['Enter','Go to paragraph']);
   if(focus===$('find'))hints.push(['Enter','Read results']);
   hints.push(['Tab','Next control'],['Esc','Return to text'])
  }
 }else{
  const order=[];
  if(silenceStart!==null)order.push('F','Esc','G','[',']');
  if(!$('decision').hidden||!$('wordPanel').hidden)order.push('Y','N','U');
  if(rawView)order.push('E','U','R');
  if(manualMask[active]||ruleStart>=0)order.push('S','Shift+U','Shift+R');
  if(fileStarts.has(active))order.push('A');
  if(silenceUndo.length)order.push('Shift+U');
  order.push('M','E','S','B','R','G','/','[',']','A','Shift+S','Shift+R','Shift+U',inContents?'V':'C','X');
  for(const key of new Set(order))if(keys.has(key))hints.push([key,keys.get(key)])
 }
 strip.replaceChildren(...hints.map(([key,label])=>shortcutHint(key,label)));
 fitHints()
}
// Coalesce control updates after a selection, decision or change of focus.
let keysQueued=false;
function scheduleKeys(){
 if(keysQueued)return;
 keysQueued=true;
 queueMicrotask(()=>{keysQueued=false;refreshKeys()})
}
document.addEventListener('focusin',scheduleKeys);
document.addEventListener('focusout',scheduleKeys);
document.addEventListener('close',scheduleKeys,true);
document.addEventListener('keydown',e=>{
 if(e.defaultPrevented||e.isComposing||e.repeat||e.altKey||e.metaKey||e.ctrlKey||
    $('workspace').hidden||document.querySelector('dialog[open]'))return;
 const el=e.target;
 if(fieldFocused(el)){
  // Native editors and type-ahead own printable keys. The mark picker
  // reserves M so the same shortcut can close the panel it just opened.
  if(el===$('kind')&&(e.key==='Escape'||e.key.toLowerCase()==='m')){
   e.preventDefault();showMark(false)
  }else if(e.key==='Escape'||(el===$('find')&&e.key==='Enter')){
   e.preventDefault();focusReading();center()
  }
  return
 }
 if(e.key==='Enter'&&el===$('rawScroll')&&active>=0){
  e.preventDefault();showView(false,true);return
 }
 let key=({'ArrowLeft':'←','ArrowRight':'→',Escape:'Esc','-':'−'})[e.key]||e.key;
 if(/^[a-z]$/i.test(key))key=(e.shiftKey?'Shift+':'')+key.toUpperCase();
 const cmd=commands().find(item=>item.key===key&&item.enabled);
 if(cmd){e.preventDefault();cmd.run();scheduleKeys()}
});
document.addEventListener('dragover',e=>{e.preventDefault();$('home').classList.add('drag')});
document.addEventListener('dragleave',()=>$('home').classList.remove('drag'));
document.addEventListener('drop',e=>{e.preventDefault();$('home').classList.remove('drag');if(!$('home').hidden)openBook(e.dataTransfer.files[0])});
</script></body></html>""".replace("__GROUPS__", json.dumps(GROUPS)).replace("__DEFAULTS__", json.dumps(DEFAULTS))

DEMO = """Harbor Lights
An island story
PROLOGUE
The harbor bell rang twice that winter. No one saw the ship that rang it.
Years later, Ellis would still wake to the sound of the second stroke.
CHAPTER ONE
The Letter
At six in the morning a blue envelope slid under the kitchen door.
Ellis turned it over. Someone had drawn a tiny lighthouse on the back.
* * *
By noon the sky had cleared. Every fishing boat was still tied to the quay.
His sister waited on the landing, the same blue envelope in her hand.
CHAPTER TWO
They crossed the channel in a borrowed skiff.
A light swept across the empty water, then stopped at the mouth of the bay.
Epilogue
The island has no lighthouse now. But the lantern is still there."""


def data_directory():
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local" / "share") / "ChapterReview"


def write_json(path, value):
    """Replace a complete document, keeping the old one if writing fails."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as tmp:
            temp_path = Path(tmp.name)
            json.dump(value, tmp, ensure_ascii=False, indent=2)
            tmp.write("\n")
            tmp.flush()
            os.fsync(tmp.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


FILTERS = {"printed", "main", "extra", "pending", "yes", "no", "book", "caps", "edits", "words", "automatic"}


def validate_progress(state, count, caps):
    """Reject damaged files and out-of-range references before using a review."""
    if not (
        isinstance(state, dict)
        and isinstance(state.get("cover", ""), str)
        and re.fullmatch(r"(?:[0-9a-f]{64})?", state.get("cover", ""))
        and type(state.get("active")) is int
        and -1 <= state["active"] < count
        and type(state.get("zoom")) is int
        and 16 <= state["zoom"] <= 40
        and type(state.get("raw")) is bool
        and state.get("filter") in FILTERS
        and type(state.get("checkedExclamations", False)) is bool
        and type(state.get("checkedEpubExclamations", False)) is bool
        and isinstance(state.get("revertedPrefixes", []), list)
        and all(type(i) is int and 0 <= i < count for i in state.get("revertedPrefixes", []))
    ):
        raise ValueError("Invalid reading position.")
    # Old reviews may only contain the active position. Each new position
    # uses the same validated format as the original review list.
    def check_place(place, chapter=False):
        if not (isinstance(place, dict) and type(place.get("index")) is int
                and (0 if chapter else -1) <= place["index"] < count
                and type(place.get("raw")) is bool):
            raise ValueError("Invalid sidebar position.")
        if not chapter and not (
            place.get("filter") in FILTERS and isinstance(place.get("query"), str)
            and isinstance(place.get("key"), str)
            and re.fullmatch(r"(?:[a-z]+\.[1-9][0-9]*)?", place["key"])
        ):
            raise ValueError("Invalid review list position.")

    if type(state.get("inContents", False)) is not bool:
        raise ValueError("Invalid navigation pane.")
    for key in ("reviewPlace", "chapterPlace", "returnTo"):
        if state.get(key) is not None:
            check_place(state[key], chapter=key == "chapterPlace")
    places = state.get("places", {})
    if not isinstance(places, dict):
        raise ValueError("Invalid review lists.")
    for key, place in places.items():
        check_place(place)
        if key != place["filter"]:
            raise ValueError("Invalid review list name.")
    validate_ranges(state.get("silence", []), count)
    validate_sections(state.get("sections", {}), count)
    votes = state.get("wordVotes", {})
    if not isinstance(votes, dict):
        raise ValueError("Invalid contraction decisions.")
    for idx, decisions in votes.items():
        if not (re.fullmatch(r"0|[1-9][0-9]{0,9}", idx) and int(idx) < count
                and isinstance(decisions, dict) and all(
                    (key == "skip" and value is True)
                    or (re.fullmatch(r"[a-z]+\.[1-9][0-9]*", key) and value in ("use", "keep"))
                    for key, value in decisions.items())):
            raise ValueError("Invalid contraction decision.")
    active_word = state.get("activeWord", "")
    order = state.get("wordOrder", [])
    if not (isinstance(active_word, str) and re.fullmatch(r"(?:[a-z]+\.[1-9][0-9]*)?", active_word)
            and isinstance(order, list) and all(
                isinstance(step, list) and len(step) == 3
                and type(step[0]) is int and 0 <= step[0] < count
                and isinstance(step[1], str) and votes.get(str(step[0]), {}).get(step[1]) in ("use", "keep")
                and step[2] in ("words", "automatic") for step in order)):
        raise ValueError("Invalid contraction review history.")
    for group in ("choices", "edits"):
        items = state.get(group)
        if not isinstance(items, dict):
            raise TypeError("Invalid review data.")
        for idx, item in items.items():
            if not (re.fullmatch(r"0|[1-9][0-9]{0,9}", idx) and int(idx) < count and isinstance(item, dict)):
                raise ValueError("Invalid review paragraph.")
            if group == "choices":
                if not (
                    item.get("state") in ("yes", "no")
                    and item.get("kind") in KINDS
                    and isinstance(item.get("label"), str)
                    and len(item["label"]) <= 250
                    and type(item.get("keep")) is bool
                    and all(type(item.get(k, True)) is bool for k in ("speak","toc"))
                    and type(item.get("end", int(idx))) is int
                    and int(idx) <= item.get("end", int(idx)) < count
                ):
                    raise ValueError("Invalid review decision.")
            elif not (
                isinstance(item.get("text"), str)
                and item["text"].strip()
                and (item.get("beforeWords") is None or isinstance(item["beforeWords"], str))
                and type(item.get("remove")) is bool
                and type(item.get("autoChapter", False)) is bool
                and type(item.get("autoBang", 0)) is int
                and 0 <= item.get("autoBang", 0) <= len(item["text"])
                and isinstance(item.get("bangBase", ""), str)
                and (not item["remove"] or int(idx) in caps)
            ):
                raise ValueError("Invalid text correction.")


def read_review(path, key, count, caps):
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, ""
    try:
        record = json.loads(raw)
        if record["version"] != 1 or record["bookId"] != key:
            raise ValueError("Wrong book or review version.")
        if not re.fullmatch(r"[0-9a-f]{32}", record["revision"]):
            raise ValueError("Invalid review revision.")
        validate_progress(record["state"], count, caps)
        return record["state"], record["revision"]
    except (TypeError, ValueError, KeyError) as exc:
        raise ValueError(f"Cannot load the review at {path}. Move it aside to start over. {exc}") from exc


class ReviewStore:
    """One review per book. Keep cover bytes out of routine autosave requests."""

    def __init__(self, directory):
        self.directory = directory / "Reviews"
        self.lock = threading.Lock()

    def path(self, key):
        # key is always calculated server-side from the uploaded bytes and TXT mode.
        return self.directory / (key + ".chapterreview.json")

    def cover_path(self, key, digest):
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid cover reference.")
        return self.directory / "Covers" / f"{key}-{digest}.image"

    def read_cover(self, key, digest):
        with self.cover_path(key, digest).open("rb") as file:
            data = file.read(MAX_COVER + 1)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("The saved cover has changed.")
        return image_url(data, cover_type(data)[1])

    def load(self, key, count, caps):
        with self.lock:
            return read_review(self.path(key), key, count, caps)

    def save(self, key, name, count, caps, payload):
        state = payload["state"]
        validate_progress(state, count, caps)
        path = self.path(key)
        with self.lock:
            previous, revision = read_review(path, key, count, caps)
            if payload["revision"] != revision:
                return None
            old = (previous or {}).get("cover", "")
            digest = state.get("cover", "")
            if digest and (digest != old or payload.get("coverData")):
                data = decode_cover(payload.get("coverData"))
                if hashlib.sha256(data).hexdigest() != digest:
                    raise ValueError("The selected cover does not match this review.")
                target = self.cover_path(key, digest)
                target.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                    tmp.write(data)
                try:
                    os.replace(tmp.name, target)
                finally:
                    Path(tmp.name).unlink(missing_ok=True)
            revision = secrets.token_hex(16)
            write_json(
                path, {"version": 1, "bookId": key, "source": name, "revision": revision, "state": state}
            )
            if old and old != digest:
                try:
                    self.cover_path(key, old).unlink(missing_ok=True)
                except OSError:
                    pass  # The review has already been committed.
            return revision


BROWSERS = {"firefox": "Firefox", "chrome": "Chrome"}


def browser_path(browser):
    if os.name == "nt":
        import winreg

        exe = browser + ".exe"
        app_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths" + "\\" + exe
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive, app_path, 0, winreg.KEY_READ | view) as reg:
                        value = winreg.QueryValueEx(reg, "")[0]
                    path = Path(os.path.expandvars(value.strip('"')))
                    if path.is_absolute() and path.is_file():
                        return path
                except OSError:
                    continue
        folder = "Mozilla Firefox" if browser == "firefox" else "Google/Chrome/Application"
        for var in ("LOCALAPPDATA", "ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
            if base := os.environ.get(var):
                path = Path(base) / folder / exe
                if path.is_file():
                    return path
        return None
    if sys.platform == "darwin":
        app = "Firefox" if browser == "firefox" else "Google Chrome"
        exe = "firefox" if browser == "firefox" else app
        for base in (Path("/Applications"), Path.home() / "Applications"):
            path = base / (app + ".app") / "Contents/MacOS" / exe
            if path.is_file():
                return path
    commands = (
        ("firefox", "firefox-esr")
        if browser == "firefox"
        else ("google-chrome", "google-chrome-stable", "chrome", "chromium")
    )
    for cmd in commands:
        if found := shutil.which(cmd):
            return Path(found)
    return None


def choose_browser(available, default):
    """Use a native window where Tk is installed, otherwise use the terminal."""
    try:
        import tkinter as tk
        from tkinter import ttk
    except ImportError:
        tk = None
    if tk is not None:
        try:
            root = tk.Tk()
        except tk.TclError:
            pass
        else:
            root.title("Chapter Review")
            root.resizable(False, False)
            box = ttk.Frame(root, padding=20)
            box.pack()
            selected = tk.StringVar(root, value=default)
            ttk.Label(box, text="Open Chapter Review in", font=("TkDefaultFont", 13)).pack(
                anchor="w", pady=(0, 8)
            )
            for key, label in BROWSERS.items():
                enabled = key in available
                radio = ttk.Radiobutton(
                    box,
                    text=label if enabled else label + " (not found)",
                    value=key,
                    variable=selected,
                    state="normal" if enabled else "disabled",
                )
                radio.pack(anchor="w", pady=4)
                if key == default:
                    radio.focus_set()
            ttk.Label(box, text="Your choice will be remembered.").pack(pady=(8, 16))
            controls = ttk.Frame(box)
            controls.pack(anchor="e")

            def cancel(event=None):
                selected.set("")
                root.quit()

            ttk.Button(controls, text="Cancel", command=cancel).pack(side="left", padx=6)
            ttk.Button(controls, text="Open", default="active", command=root.quit).pack(side="left")
            root.protocol("WM_DELETE_WINDOW", cancel)
            root.bind("<Escape>", cancel)
            root.bind("<Return>", lambda event: root.quit())
            root.mainloop()
            answer = selected.get()
            root.destroy()
            return answer
    if not sys.stdin or not sys.stdin.isatty():
        return default
    for i, (key, label) in enumerate(BROWSERS.items(), 1):
        print(f"  {i}. {label}" + ("" if key in available else " (not found)"))
    while True:
        try:
            answer = input(f"Choose browser [Enter for {BROWSERS[default]}, Q to quit] ").strip().lower()
        except EOFError:
            return default
        if answer == "q":
            return ""
        answer = {"1": "firefox", "2": "chrome", "": default}.get(answer, answer)
        if answer in available:
            return answer
        print("Choose an installed browser.")


def launch_browser(url, directory, requested):
    settings = directory / "settings.json"
    available = {b: path for b in BROWSERS if (path := browser_path(b))}
    if not available or (requested and requested not in available):
        print("Browser not found. Open the address above manually.")
        return True
    try:
        previous = json.loads(settings.read_text(encoding="utf-8"))["browser"]
    except (OSError, ValueError, KeyError, TypeError):
        previous = None
    default = previous if isinstance(previous, str) and previous in available else next(iter(available))
    choice = requested or choose_browser(available, default)
    if not choice:
        return False
    try:
        subprocess.Popen([str(available[choice]), url])
    except OSError as exc:
        print(f"Could not open {BROWSERS[choice]}. {exc} Open the address above manually.")
    else:
        try:
            write_json(settings, {"browser": choice})
        except OSError as exc:
            print(f"Could not remember your browser choice. {exc}")
    return True


# Keep the model in a separate interpreter. The Abogen environment may use
# a different version of Python or compiled packages from Chapter Review.
_SPACY_SPLIT = {"id": 1, "ill": 1, "hed": 2, "shed": 3, "wed": 2,
                "hell": 2, "shell": 3, "were": 2}


def _parse_pair(row):
    before, raw, after = row
    w = raw.lower()
    cut = _SPACY_SPLIT[w]
    fixed = raw[:cut] + "'" + raw[cut:]
    if w in ("id", "ill"):
        fixed = "I" + fixed[1:]
    return before + raw + after, before + fixed + after


def _change_class(row, original, proposed):
    """Require evidence from both parses before promoting a review item."""
    before, raw, _ = row
    w = raw.lower()
    start = len(before)
    old = original.char_span(start, start + len(raw), alignment_mode="expand")
    if not old:
        return False
    first = old[0]
    if w == "were":
        # A subject or coordination suggests a past-tense verb. Require review.
        return len(old) == 1 and (first.dep_ == "conj" or any(
            child.dep_ in ("nsubj", "nsubjpass", "expl") for child in first.children
        ))
    new = proposed.char_span(start, start + len(raw) + 1, alignment_mode="expand")
    if not new or len(new) != 2 or first.text in ("ID", "WED"):
        return False
    subject, aux = new
    if not (subject.tag_ == "PRP" and subject.dep_ in ("nsubj", "nsubjpass")
            and subject.head.i > subject.i):
        return False
    distance = aux.head.i - aux.i
    modal = (aux.tag_ in ("MD", "VBD") and aux.dep_ == "aux"
             and distance > 0 and aux.head.tag_ in ("VB", "VBN"))
    if w in ("id", "hed", "shed", "wed"):
        finite = aux.tag_ in ("VBP", "VBZ", "VBD") and (
            aux.dep_ in ("aux", "auxpass") or any(
                c.i > aux.i and c.dep_ in ("attr", "acomp", "prep", "advmod", "neg", "expl")
                for c in aux.children
            )
        )
        return (modal or finite) and len(old) == 2 and first.tag_ == "PRP" and first.dep_ in (
            "nsubj", "nsubjpass"
        )
    # ill / hell / shell need a following verb in the original as well.
    return (modal and first.tag_ in ("NNP", "NN", "UH") and first.dep_ in ("nsubj", "intj")
            and aux.head.tag_ == "VB" and distance <= 3 and old.end < len(original)
            and original[old.end].tag_ in ("VB", "VBP"))


def _grammar_worker():
    # Only the local helper reads this pipe. No server, downloads or book files.
    import contextlib
    output = sys.stdout
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import spacy
            nlp = spacy.load("en_core_web_sm", exclude=["ner", "lemmatizer"])
            if not nlp.has_pipe("tagger") or not nlp.has_pipe("parser"):
                raise RuntimeError("The English pipeline needs a tagger and parser.")
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            if not isinstance(exc, ModuleNotFoundError):
                print(f"spaCy unavailable. {exc}", file=sys.stderr)
            print("null", file=output, flush=True)
            return 2
        for line in sys.stdin:
            rows = json.loads(line)
            docs = iter(nlp.pipe((s for row in rows for s in _parse_pair(row)), batch_size=96))
            changes = [_change_class(row, next(docs), next(docs)) for row in rows]
            print(json.dumps(changes), file=output, flush=True)
    return 0


def installation_path():
    override = os.environ.get("ABOGEN_INSTALLATION")
    if override:
        return Path(override)
    if os.name == "nt":
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"Software\Abogen", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                return Path(winreg.QueryValueEx(key, "Manifest")[0])
        except OSError:
            pass
    return None


def grammar_interpreters():
    manifest = installation_path()
    if manifest and manifest.is_absolute():
        try:
            meta = json.loads(manifest.read_text(encoding="utf-8"))
            exe = manifest.parent / "venv" / "Scripts" / "python.exe"
            if (meta["schema"] == 2 and Path(meta["python"]) == exe and exe.is_file()
                    and Path(meta["install"]) == manifest.parent):
                yield "Abogen", exe
        except (OSError, KeyError, TypeError, ValueError):
            pass
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        exe = exe.with_name("python.exe")
    yield "Python", exe


class GrammarPass:
    """One lazily started model per review server, shared across books and tabs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.child = None
        self.active = None

    def _stop(self):
        child, self.child = self.child, None
        if child is not None:
            if child.poll() is None:
                child.kill()
            child.wait()
            try:
                child.stdin.close()
            except OSError:
                pass
            child.stdout.close()

    def close(self):
        with self.lock:
            self._stop()

    def check(self, rows):
        if not (isinstance(rows, list) and 0 < len(rows) <= 256 and all(
            isinstance(row, list) and len(row) == 3
            and all(isinstance(s, str) and len(s) <= 1024 for s in row)
            and row[1].lower() in _SPACY_SPLIT for row in rows
        )):
            raise ValueError("Invalid contraction contexts.")
        request = json.dumps(rows) + "\n"
        with self.lock:
            failed = False
            if self.child is not None and self.child.poll() is not None:
                self._stop()
            active = [self.active] if self.child is not None else []
            tried = set()
            for source, exe in itertools.chain(active, grammar_interpreters()):
                if exe in tried:
                    continue
                tried.add(exe)
                try:
                    if self.child is None:
                        # Isolate Abogen. For the current interpreter allow user-site
                        # packages, but never import modules from the book directory.
                        args = ["-I"]
                        if source == "Python" and sys.version_info >= (3, 11):
                            args = ["-E", "-P"]
                        self.child = subprocess.Popen(
                            [str(exe), *args, "-B", "-u", "-X", "utf8",
                             str(Path(__file__).resolve()), "--grammar-worker"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                        )
                        self.active = (source, exe)
                    child = self.child
                    timer = threading.Timer(90, child.kill)
                    timer.daemon = True
                    timer.start()
                    try:
                        child.stdin.write(request)
                        child.stdin.flush()
                        changes = json.loads(child.stdout.readline())
                        if changes is None:
                            self._stop()
                            continue
                        if not (isinstance(changes, list) and len(changes) == len(rows)
                                and all(type(c) is bool for c in changes)):
                            raise ValueError("Bad grammar result.")
                        return dict(source=source, changes=changes)
                    finally:
                        timer.cancel()
                except (OSError, ValueError) as exc:
                    failed = True
                    print(f"spaCy ({source}) failed. {exc}", file=sys.stderr)
                    self._stop()
            return dict(source="", failed=failed)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, mime="text/plain; charset=utf-8", status=200):
        if isinstance(data, str):
            data = data.encode()
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; img-src data:; frame-ancestors 'none'; base-uri 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host or self.path != "/":
            return self.reply("Not found", status=404)
        self.reply(PAGE.replace("__TOKEN__", self.server.token), "text/html; charset=utf-8")

    def do_POST(self):
        server = self.server
        if (
            self.headers.get("Host") != server.host
            or self.headers.get("X-Review") != server.token
            or self.headers.get("Origin", "http://" + server.host) != "http://" + server.host
        ):
            return self.reply("Reopen the review window from Python.", status=403)
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.path in ("/load", "/fresh", "/demo", "/inspect"):
                name = unquote(self.headers.get("X-Filename", ""))
                mode = self.headers.get("X-Mode", "lines")
                demo = self.path == "/demo"
                if demo:
                    name, mode = "Harbor Lights.txt", "lines"
                if not name.lower().endswith((".txt", ".epub")):
                    raise ValueError("Choose a .epub or .txt file.")
                txt = name.lower().endswith(".txt")
                if not 0 <= length <= (MAX_BOOK if txt else MAX_EPUB):
                    raise ValueError("Choose an EPUB up to 8 GiB or a TXT up to 128 MiB.")
                digest = hashlib.sha256()
                with tempfile.SpooledTemporaryFile(max_size=16 * 1024**2) as upload:
                    if demo:
                        upload.write(DEMO.encode())
                        digest.update(DEMO.encode())
                    remaining = length
                    while remaining:
                        data = self.rfile.read(min(1024 * 1024, remaining))
                        if not data:
                            raise ValueError("Incomplete upload.")
                        digest.update(data)
                        upload.write(data)
                        remaining -= len(data)
                    if self.path == "/inspect":
                        if not txt:
                            raise ValueError("Only TXT files need a paragraph preview.")
                        upload.seek(0)
                        source = upload.read()
                        modes = {}
                        for split in ("lines", "wrap"):
                            check = digest.copy()
                            check.update(split.encode())
                            preview_lines = txt_paragraphs(source, split)
                            modes[split] = dict(
                                total=len(preview_lines), sample=[p[:360] for p in preview_lines[:4]],
                                saved=self.headers.get("X-Temporary") != "1" and
                                      server.reviews.path(check.hexdigest()).is_file(),
                            )
                            del preview_lines
                        return self.reply(json.dumps(modes), "application/json")
                    digest.update(mode.encode() if txt else b"epub")
                    key = digest.hexdigest()
                    upload.seek(0)
                    if txt:
                        raw = txt_book(upload.read(), name[:-4], mode)
                        narrated = False
                    else:
                        raw, narrated = prepare_epub(upload)
                book = Book(raw)
                lines = book.lines
                flags, contents, numbered = book.chapter_suggestions(txt)
                temporary = self.path == "/fresh"
                # Skip disk access entirely, including validation of a damaged review.
                if temporary:
                    progress, revision = None, ""
                else:
                    progress, revision = server.reviews.load(key, len(lines), book.caps)
                saved_cover = ""
                if progress and progress.get("cover"):
                    try:
                        saved_cover = server.reviews.read_cover(key, progress["cover"])
                    except (OSError, ValueError):
                        # Keep the text edits accessible even if a user moved
                        # just the review JSON without its cover.
                        pass
                server.current = (key, raw, txt, book.caps, name, len(lines))
                # Load images on demand, including embedded SVG and data URLs.
                caps = dict(book.visible_graphics(flags, contents))
                response = dict(
                    lines=lines,
                    flags=flags,
                    numbered=numbered,
                    contents=contents,
                    silence=book.embedded_ranges,
                    fileStarts=[] if txt else [i for i, p in enumerate(book.paras)
                                              if not i or p[1] != book.paras[i - 1][1]],
                    hasNav=bool(contents),
                    title=book.title,
                    hasCover=bool(book.covers or book.cover_page),
                    originalCover=preview(raw, {"file":book.cover_path}, MAX_COVER) if book.cover_path else "",
                    savedCover=saved_cover,
                    name=name,
                    txt=txt,
                    temporary=temporary,
                    id="temporary-" + key if temporary else key,
                    caps=caps,
                    narrated=narrated,
                    progress=progress,
                    revision=revision,
                )
                for d in [book.opf, *book.docs.values()]:
                    d.unlink()
                return self.reply(json.dumps(response, ensure_ascii=False), "application/json")
            if self.path not in ("/save", "/preview", "/image", "/progress", "/grammar") or not server.current:
                raise ValueError("Choose a book first.")
            if not 0 < length <= MAX_BOOK:
                raise ValueError("Invalid request length.")
            payload = json.loads(self.rfile.read(length))
            key, raw, txt, caps, name, count = server.current
            # Both modes can use the same book in different tabs. Only the
            # regular review ID may write to the per-book autosave file.
            temporary = payload["id"] == "temporary-" + key
            if not temporary and payload["id"] != key:
                raise ValueError("A different book was opened in another tab. Reopen this book first.")
            if self.path == "/grammar":
                result = server.grammar.check(payload["rows"])
                return self.reply(json.dumps(result), "application/json")
            if self.path == "/progress":
                if temporary:
                    return self.reply("Temporary reviews cannot overwrite saved reviews.", status=403)
                revision = server.reviews.save(key, name, count, caps, payload)
                if revision is None:
                    return self.reply("A newer review exists. Reopen the book to load it.", status=409)
                return self.reply(revision)
            if self.path == "/image":
                cap = caps.get(int(payload["index"]))
                return self.reply(preview(raw, cap) if cap else "")
            book = Book(raw)
            book.apply_edits(payload.get("edits", {}))
            marks = {}
            options = {}
            for idx, m in payload["marks"]:
                i = int(idx)
                label = clean(m.get("label", ""))
                if (
                    i in marks
                    or i < 0
                    or i >= len(book.lines)
                    or m["kind"] not in KINDS
                    or m["state"] != "yes"
                    or len(label) > 250
                    or re.search(r"[\x00-\x1f]", label)
                ):
                    raise ValueError("Invalid selection.")
                opt = {**DEFAULTS[m["kind"]], "end":i}
                for field in ("speak","toc","end"):
                    if field in m:
                        opt[field] = m[field]
                if type(opt["end"]) is not int or not i <= opt["end"] < count or any(
                    type(opt[k]) is not bool for k in ("speak","toc")
                ):
                    raise ValueError("Invalid narration or contents settings.")
                options[i] = opt
                marks[i] = (m["kind"], label, bool(m["keep"]))
            if payload["format"] == "md":
                return self.reply(markdown(book.lines, marks), "text/markdown; charset=utf-8")
            before = publication_fields(book.meta) if self.path == "/preview" else {}
            cover = decode_cover(payload["coverData"]) if payload.get("coverData") else None
            result = book.export(marks, options=options, txt=txt, cover=cover,
                                 sections={} if txt else validate_sections(payload.get("sections", {}), count),
                                 ranges=validate_ranges(payload.get("silence", book.embedded_ranges), count),
                                 preserve=not txt and bool(book.nav or book.ncx) and payload.get("preserve", True))
            for d in [book.opf, *book.docs.values()]:
                d.unlink()
            if self.path == "/preview":
                # Read the actual navigation, including NCX fallback, nesting and new
                # section links. No preview copy is written to the user's disk.
                preview_book = Book(result)
                after = publication_fields(preview_book.meta)
                info = dict(contents=preview_book.source_contents(),
                            changed={k: v for k, v in after.items() if before.get(k) != v},
                            ranges=preview_book.embedded_ranges)
                for d in [preview_book.opf, *preview_book.docs.values()]:
                    d.unlink()
                return self.reply(json.dumps(info), "application/json")
            return self.reply(result, "application/epub+zip")
        except (BrokenPipeError, ConnectionResetError):
            return
        except zipfile.BadZipFile:
            self.reply("Invalid EPUB archive. Check the file and try again.", status=400)
        except Exception as exc:
            self.reply("Could not process the book. " + str(exc), status=400)


def review_server(port, directory):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.host = f"127.0.0.1:{server.server_port}"
    server.token = secrets.token_hex(24)
    server.current = None
    server.grammar = GrammarPass()
    server.reviews = ReviewStore(directory)
    return server


def main():
    parser = argparse.ArgumentParser(description="Review chapter headings in a local browser.")
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--no-browser", action="store_true", help="Print the URL without opening it")
    launch.add_argument("--browser", choices=BROWSERS, help="Use and remember this browser without prompting")
    parser.add_argument("--data-dir", type=Path, default=data_directory(), help="Directory for reviews and preferences")
    parser.add_argument("--port", type=int, default=42763)
    args = parser.parse_args()
    try:
        server = review_server(args.port, args.data_dir)
    except OSError as e:
        sys.exit(f"Could not start ChapterReview on 127.0.0.1:{args.port}. {e} Choose another port with --port.")
    with server:
        url = f"http://{server.host}/"
        print(
            "Chapter Review    " + url + "\nKeep this window open during review. Press Ctrl+C to stop.",
            flush=True,
        )
        print(f"Reviews    {server.reviews.directory}", flush=True)
        if not args.no_browser and not launch_browser(url, args.data_dir, args.browser):
            return
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nStopped.")
        finally:
            server.grammar.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--grammar-worker"]:
        sys.exit(_grammar_worker())
    main()
