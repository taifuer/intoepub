# IntoEPUB

**Turn the page. Into EPUB.**

[简体中文](README.md) · [Six examples](examples/README.md#english) · [Agent instructions](AGENTS.md)

Give your AI agent a PDF, scan, Word document or text file. Get a reflowable EPUB with adjustable text and a navigable table of contents.

## Send this with your document

> Use https://github.com/taifuer/intoepub to turn the attached document into an EPUB. Follow AGENTS.md in the repository. Keep the original title and byline, prepare a cover, rebuild the contents and paragraphs, check the text and send me the EPUB file.

If the agent already has this repository open, just ask it to **turn this document into an EPUB**. Mention a particular reader or any details that matter, such as keeping interview answers separate from commentary or checking dates and footnotes against a scan.

Your agent needs access to the source and repository, permission to run local programs, and a way to return files. A private repository requires access to that repository. You can use this workflow without installing a Skill or Plugin or running commands yourself.

## A report before and after reflow

The original PDF wraps one sentence across two lines.

```text
River Survey
We counted the boats near the bend
from the same bench on both days.

Monday brought three boats. Tuesday brought five.
```

**River Survey** becomes a navigation entry. The reader lays out the two paragraphs at your chosen font size.

> We counted the boats near the bend from the same bench on both days.
>
> Monday brought three boats. Tuesday brought five.

Ask your agent for a sample book or [compare all six examples](examples/README.md#english), including native and image-only versions of the same report and short book.

## What your agent can check

| Input | Reading details |
| --- | --- |
| Text and mixed PDFs | Text layers, column order, running headers and paragraphs across pages |
| Scanned PDFs and page images | OCR, punctuation, numbers, references and figures against the page |
| Word DOCX | Heading levels, paragraphs, direct bold and italic styles, simple tables. Complex numbering, images and footnotes need separate handling |
| Plain text | Encoding, hard wraps, interviews, verse and dialogue |

The agent should return the EPUB with a short description of what was checked and what remains open. A draft or candidate still needs review in the target reader. Source material and working files stay in a separate book project.

## More ways to use IntoEPUB

- For repeated use, optionally [install the Skill or Plugin](docs/distribution.md) and invoke `$intoepub`.
- For scripting, see the [CLI and source guide](docs/source-adapters.md#english), [typography](docs/typography.md) and [illustrated course books](docs/slide-books.md).
- Agents can read [AGENTS.md](AGENTS.md) and follow the shared [production workflow](skills/intoepub/SKILL.md). The detailed editorial guides are in Chinese.

[MIT](LICENSE) covers the toolkit, documentation and original examples. External software, fonts and source materials retain their own terms.
