# IntoEPUB

**Turn the page. Into EPUB.**

[简体中文](../README.md) · [CLI guide](source-adapters.md#english) · [Examples](examples.md#english) · [Documentation (Chinese)](README.md)

IntoEPUB converts PDFs, scans, page images, Word documents (DOCX) and plain text (TXT) into reflowable EPUB 3 books. Readers can adjust the font size and navigate by chapter on different screen sizes.

## Usage

Provide the source document and your requirements to an AI agent that can access this repository, read the file and run local programs. The agent can follow the [production guide](../AGENTS.md) directly. You do not need to install a Skill or run commands.

> Please use <https://github.com/taifuer/intoepub> to convert the attachment to EPUB. Preserve the original title and byline, organize the table of contents and paragraphs, check the text and return the EPUB file.

## Features

- **Proofreading** — Extract text, run OCR on scanned pages, compare the result with the source and record corrections.
- **Structure** — Identify heading levels, build the table of contents and restore paragraphs across line and page breaks.
- **Typography** — Prepare the cover, style quotations and interviews, and format figures, tables and notes with backlinks.
- **Quality checks** — Check content completeness, navigation, internal links and layout on narrow screens.

The agent reports the scope of proofreading, any checks performed in the target reader and known limitations.

The code, documentation and original examples are available under the [MIT License](../LICENSE).
