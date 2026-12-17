# ChapterReview input

On the kt-dev Web UI, upload the EPUB generated from a TXT source in ChapterReview as a new book. The setup page shows the paragraphs that will be spoken. Keep all chapters selected to retain the entire written book. An approved dedication can appear in the contents and remain silent.

Use ChapterReview to add, remove, or reorder paragraphs before import. Reimport the book after changing its structure. Existing saved jobs have their own chapter overrides and chunks.

## How import works

A ChapterReview TXT export uses one XHTML file at `EPUB/book.xhtml`. The body carries `data-chapter-review="1"`. Its direct children are paragraphs and headings through h3. Each child can have these attributes.

- `data-cr-kind` identifies the approved structure.
- `data-cr-toc` holds the visible label for a contents entry.
- `data-cr-silent="1"` keeps the paragraph visible and omits it from speech preparation.

The reader keeps silent sections with adjacent spoken text. The EPUB writer restores them in order, assigns navigation anchors independently, and attaches SMIL clips only to spoken chunks. The book title, byline, and chapter headings use their own paragraph settings. The generated title introduction and synthesized chapter prefixes are suppressed for these books.

An ordinary EPUB without the marker uses the usual import path. Markdown does not carry these settings.
