# ChapterReview input

Upload the EPUB exported by ChapterReview as a new book in the kt-dev Web UI. The source in ChapterReview can be an EPUB or a TXT file. Check the silent paragraph count at the chapter selection step. The job log reports the silent and spoken counts for the selected chapters. Keep all chapters selected to retain the entire written book. An approved dedication can appear in the contents and remain silent.

Use ChapterReview to add, remove, or reorder paragraphs before import. After changing text, structure or silence ranges, export again and start a new upload. Reusing an old job keeps its previous upload. Abogen rebuilds speech chunks from the reviewed source at conversion time.

## How import works

For an EPUB source, ChapterReview can store inclusive paragraph ranges in a separate XML file outside the reading order (`review-silence.xml` or a numbered variant). Abogen checks the indexed text against the recorded digest before preparing speech. If the text has changed, export again from ChapterReview.

A ChapterReview TXT export uses one XHTML file at `EPUB/book.xhtml`. The body carries `data-chapter-review="1"`. Its direct children are paragraphs and headings through h6. Each child can have these attributes.

- `data-cr-kind` identifies the approved structure.
- `data-cr-toc` holds the visible label for a contents entry.
- `data-cr-silent="1"` keeps the paragraph visible and omits it from speech preparation.

The reader keeps silent sections with adjacent spoken text. The EPUB writer restores them in order, assigns navigation anchors independently, and attaches SMIL clips only to spoken chunks. The book title, byline, and chapter headings use their own paragraph settings. The generated title introduction and synthesized chapter prefixes are suppressed for these books.

An ordinary EPUB without either form of review data uses the usual import path. Markdown does not carry these settings.
