# IntoEPUB

**Turn the page. Into EPUB.**

[简体中文](README.md) · [Examples](examples/README.md#english) · [Agent Skill](skills/intoepub/SKILL.md) · [Installation](docs/distribution.md)

IntoEPUB turns documents into reflowable EPUB 3 books. It keeps a route back to the source so you can check a suspicious word, see where a paragraph crossed a page, and fix a chapter break without editing the finished EPUB.

## Try it on a short text

Use Python 3.10 or later. The following commands run from the repository root in a POSIX shell. The example uses a new directory outside the checkout.

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 scripts/intoepub doctor

demo=$(mktemp -d)
printf 'Chapter 1\nThe first boat arrived\nbefore sunrise.\n' > "$demo/note.txt"
python3 scripts/intoepub init "$demo/note.txt" --project "$demo/book" \
  --title "The Crossing" --author "Example" --language en
python3 scripts/intoepub build --project "$demo/book"
python3 scripts/intoepub inspect "$demo/book/work/draft.epub"
python3 scripts/intoepub proof --project "$demo/book" --output "$demo/proof"
echo "$demo"
```

Open `book/work/draft.epub` in a reader and `proof/index.html` in a browser. The two wrapped lines should read as one paragraph. Supply a JPG or PNG with `--cover`, or use `--font` to choose a local font for the generated cover.

## Choose an input

| Source | What the tool keeps | What to check |
| --- | --- | --- |
| TXT | Line IDs, encoding and paragraph breaks | Hard wraps, dialogue, poetry and chapter titles |
| Word DOCX | Headings, paragraphs, direct bold and italic styles, simple tables | Complex objects and automatic numbering require another adapter or PDF export |
| Text PDF | Page positions, text runs and embedded bitmap images | Columns, running headers, vector art and reading order |
| Scanned PDF or page images | OCR text, bounding boxes and confidence | Words, punctuation, page boundaries and figures against the original |
| Mixed PDF | Native text or OCR selected per page | Pages with a partial or inaccurate text layer |

PDFs require Poppler. OCR uses Tesseract and the matching language data. The default is one OCR worker. For English scans use `--ocr-language eng`. Use `--profile prose`, `academic`, `poetry` or `drama` to set paragraph behavior.

[Run the six examples](examples/README.md#english) to compare a native PDF with a simulated scan of the same short book or report. All example text is original. The generator works locally.

## Review before delivery

1. Edit `config/edits.json` in the book project, then rebuild. Each correction records the original wording, replacement and evidence. Use `reports/review-queue.json` for page checks and `reports/reading-checks.json` for text and navigation warnings.
2. Use `proof` to compare the draft with its source. Save exported decisions as `config/proof-decisions.json`. An active `needs-edit` decision blocks promotion until addressed.
3. Run `candidate --project PROJECT --epubcheck-jar JAR` after clearing the queue. Check the candidate in the intended reader. Optional `layout` tests widths, font sizes, themes and link targets with Playwright and Chromium.
4. Record the actual reader checks and candidate hash in `reports/visual-review.json`. The `release` command verifies the reviewed book before writing its EPUB to the project's `dist/` directory.

Keep originals, proofs, reports and books in separate local projects. A proof view may contain the entire source.

## Use with an agent

Run `python3 scripts/build_dist.py` to test and build the standalone Skill and Plugin archives. Each contains the same runtime and guides. See [installation](docs/distribution.md), [source adapters](docs/source-adapters.md), [typography](docs/typography.md) and [illustrated course books](docs/slide-books.md). Detailed production guides are in Chinese.

[MIT](LICENSE) covers the toolkit, documentation and original examples. External software, fonts and your source materials retain their own terms.
