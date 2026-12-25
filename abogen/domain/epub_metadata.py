"""Publication metadata shared by EPUB import, saved jobs and the EPUB 3 writer.

Keep structured values separate from the flat audio tags. Only descriptive fields
are transferable. Manifest IDs, reading system state and overlays belong to the
specific rendition that supplied them.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from .metadata_helpers import expand_metadata_aliases, normalize_metadata_map

DC = "{http://purl.org/dc/elements/1.1/}"
OPF = "{http://www.idpf.org/2007/opf}"
FIELDS = {"title", "creator", "contributor", "language", "publisher", "date",
          "description", "subject", "rights", "identifier", "source", "coverage", "relation"}
REFINEMENTS = {"title-type", "role", "file-as", "identifier-type", "alternate-script",
               "display-seq", "collection-type", "group-position", "authority", "term"}


@dataclass
class Entry:
    kind: str
    value: str
    # Keep repeated roles and alternate scripts, including scheme and language.
    details: list[tuple[str, str, str, str]] = field(default_factory=list)
    lang: str = ""

    def get(self, prop):
        return next((v for p, v, _, _ in self.details if p == prop), "")


@dataclass
class Publication:
    entries: list[Entry] = field(default_factory=list)

    @classmethod
    def read(cls, path: Path) -> Publication:
        """Read only the package, even for a job with edited chapter overrides."""
        try:
            with ZipFile(path) as z:
                def read_xml(name):
                    if z.getinfo(name).file_size > 32 * 1024**2:
                        raise ValueError("Oversized EPUB metadata")
                    return ET.fromstring(z.read(name))

                root = read_xml("META-INF/container.xml").find(".//{*}rootfile")
                if root is None:
                    raise ValueError("EPUB container has no rootfile")
                package = read_xml(root.attrib["full-path"])
                return cls.from_metadata(package.find("{*}metadata"))
        except (OSError, BadZipFile, ValueError, LookupError, ET.ParseError) as exc:
            logging.getLogger(__name__).warning("Cannot read publication metadata from %s: %s", path, exc)
            return cls()

    @classmethod
    def from_metadata(cls, meta):
        result = cls()
        if meta is None:
            return result
        refs = {}
        legacy = {}
        lang = "{http://www.w3.org/XML/1998/namespace}lang"
        for node in meta.findall("{*}meta"):
            prop = node.get("property")
            ref = node.get("refines", "")
            value = (node.get("content") or node.text or "").strip()
            if not value:
                continue
            if prop in REFINEMENTS and ref.startswith("#"):
                refs.setdefault(ref[1:], []).append((prop, value, node.get("scheme", ""), node.get(lang, "")))
            elif node.get("name"):
                legacy[node.get("name").lower()] = value
        seen = set()
        for node in meta:
            value = "".join(node.itertext()).strip()
            kind = node.tag.removeprefix(DC)
            if node.tag in (OPF + "meta", "meta") and not node.get("refines"):
                kind = node.get("property")
                if kind not in ("belongs-to-collection", "schema:bookEdition"):
                    continue
            elif not node.tag.startswith(DC) or kind not in FIELDS:
                continue
            if not value:
                continue
            entry = Entry(kind, value, list(refs.get(node.get("id"), [])), node.get(lang, ""))
            for prop in ("role", "file-as"):
                attr = node.get(OPF + prop) or node.get(prop)
                if attr and not entry.get(prop):
                    entry.details.append((prop, attr, "marc:relators" if prop == "role" else "", ""))
            if kind in ("creator", "contributor"):
                roles = {v.lower() for p, v, _, _ in entry.details if p == "role"}
                entry.details = [d for d in entry.details if d[0] != "role" or d[1].lower() not in ("nrt", "narrator")]
                if roles and not roles.difference({"nrt", "narrator", "bkp"}):
                    continue
            if kind == "identifier":
                scheme = node.get(OPF + "scheme", "").lower()
                if scheme == "calibre":
                    continue
                if scheme == "uuid" or value.lower().startswith("urn:uuid:") or (
                    not scheme and re.fullmatch(r"[a-fA-F0-9]{8}(?:-?[a-fA-F0-9]{4}){3}-?[a-fA-F0-9]{12}", value)
                ):
                    entry.kind = "source"
                    entry.details = [d for d in entry.details if d[0] != "identifier-type"]
                elif scheme and not entry.get("identifier-type"):
                    entry.details.append(("identifier-type", scheme, "", ""))
            if kind == "date" and node.get(OPF + "event", "publication") != "publication":
                continue
            key = (entry.kind, value, entry.lang, tuple(entry.details))
            if key not in seen:
                seen.add(key)
                result.entries.append(entry)
        title = result.main_title()
        if title and legacy.get("calibre:title_sort") and not title.get("file-as"):
            title.details.append(("file-as", legacy["calibre:title_sort"], "", ""))
        series = result.series()
        name = legacy.get("calibre:series") or legacy.get("series")
        if name and not series:
            series = Entry("belongs-to-collection", name, [("collection-type", "series", "", "")])
            result.entries.append(series)
        index = legacy.get("calibre:series_index") or legacy.get("calibre:seriesindex") or legacy.get("series_index")
        if series and index and not series.get("group-position") and (not name or name == series.value):
            series.details.append(("group-position", index, "", ""))
        return result

    def all(self, kind):
        return [e for e in self.entries if e.kind == kind]

    def main_title(self):
        titles = self.all("title")
        return next((e for e in titles if e.get("title-type") == "main"),
                    next((e for e in titles if e.get("title-type") != "subtitle"), None))

    def series(self):
        collections = self.all("belongs-to-collection")
        return next((e for e in collections if e.get("collection-type") == "series"),
                    next((e for e in collections if not e.get("collection-type")), None))

    def tags(self):
        """Project just the editable fields and audio aliases into the job."""
        tags = {}
        for key in ("publisher", "language", "description", "date"):
            if values := self.all(key):
                tags[key] = values[0].value
        if title := self.main_title():
            tags["title"] = tags["album"] = title.value
        for entry in self.all("title"):
            if entry.get("title-type") == "subtitle":
                tags["subtitle"] = entry.value
                break
        if authors := self.all("creator"):
            tags["artist"] = tags["album_artist"] = tags["author"] = "; ".join(dict.fromkeys(e.value for e in authors))
        if "date" in tags and (year := re.search(r"\b(\d{4})\b", tags["date"])):
            tags["year"] = year[1]
        if "description" in tags:
            tags["comment"] = tags["description"]
        if series := self.series():
            tags["series"] = series.value
            tags["series_index"] = series.get("group-position")
        return expand_metadata_aliases(tags)

    def merge(self, overrides):
        tags = self.tags()
        updates = normalize_metadata_map(overrides)
        tags.update(updates)
        for primary, aliases in (("author", ("authors", "artist", "album_artist", "creator")),
                                 ("description", ("summary", "comment")),
                                 ("series", ("series_name",)), ("series_index", ("series_sequence", "book_number"))):
            value = next((updates[key] for key in (primary, *aliases) if key in updates), None)
            if value:
                tags.update(expand_metadata_aliases({primary: value}))
        return tags

    def render(self, tags, book_id):
        """Rebuild local refinement IDs. Never copy raw XML from the input."""
        original = self.tags()
        main = self.main_title()
        series = self.series()
        subtitle = next((e for e in self.all("title") if e.get("title-type") == "subtitle"), None)
        entries = []
        for key, source in (("title", main), ("subtitle", subtitle)):
            if value := tags.get(key):
                item = source if source and value == source.value else Entry("title", value)
                if tags.get("subtitle") and not item.get("title-type"):
                    item = Entry("title", value, item.details + [("title-type", "main" if key == "title" else key, "", "")], item.lang)
                entries.append(item)
        entries.extend(e for e in self.all("title") if e is not main and e is not subtitle)
        author = tags.get("author") or tags.get("artist")
        if author == "Unknown" and not original.get("author"):
            author = None
        if author and author == original.get("author"):
            entries.extend(self.all("creator"))
        elif author:
            entries.extend(Entry("creator", a) for a in dict.fromkeys(v.strip() for v in author.split(";")) if a)
        for key in ("language", "publisher", "description", "date"):
            if value := tags.get(key):
                entries.extend(self.all(key) if value == original.get(key) else [Entry(key, value)])
        if name := tags.get("series"):
            if series and name == series.value and tags.get("series_index", "") == series.get("group-position"):
                entries.append(series)
            else:
                item = Entry("belongs-to-collection", name, [("collection-type", "series", "", "")])
                if index := tags.get("series_index"):
                    item.details.append(("group-position", index, "", ""))
                entries.append(item)
        entries.extend(e for e in self.entries if e.kind not in
                       {"title", "creator", "language", "publisher", "description", "date"} and e is not series
                       and not (e.kind == "identifier" and e.value == book_id))
        lines = []
        for i, e in enumerate(entries):
            ident = f"pub-{i}"
            element = "dc:" + e.kind if e.kind in FIELDS else "meta"
            attrs = "" if element != "meta" else f' property="{e.kind}"'
            if e.details:
                attrs += f' id="{ident}"'
            if e.lang:
                attrs += f' xml:lang="{escape(e.lang)}"'
            lines.append(f"    <{element}{attrs}>{escape(e.value)}</{element}>")
            for prop, value, scheme, lang in e.details:
                attrs = f' scheme="{escape(scheme)}"' if scheme else ""
                if lang:
                    attrs += f' xml:lang="{escape(lang)}"'
                lines.append(f'    <meta refines="#{ident}" property="{prop}"{attrs}>{escape(value)}</meta>')
        return lines
