---
name: intoepub
description: 将 TXT、Word DOCX、文字 PDF、扫描 PDF 和页面图片制成可重排的 EPUB 电子书。用于文档转书、排版优化、OCR 校订和原稿核对，涵盖封面、目录、注释、图表与阅读器验收。Convert documents and scans to reflowable EPUBs, refine typography and check source fidelity.
---

# IntoEPUB · 集页成书

在用户的工作区创建独立的书籍项目，保持工具安装目录不变。以本文件所在目录为 `<skill-dir>`，从这里定位辅助工具。下文的 `init`、`build`、`proof` 等均为 `intoepub` 的子命令。

## 确认底本和制作范围

先读[制作流程](../../docs/precision-epub-workflow.md)。结合原稿和用户要求，确认版本、语言、文体、目标阅读器和校对范围。扫描件以原页图像为准，已有 OCR 文字可用时优先复用。仅在有必要且已获授权时参考外部文本，记录具体版本和差异。

多版本拼合、复杂表格、数学公式和跨页注释可能需要人工重建。先判断是否需要[自定义项目模板](../../templates/book/README.md)，再决定是否运行通用构建命令。使用[书籍模型](../../docs/book-schema.md)定义 `book.json` 与 `assets/`。将单本书的页码、校订规则和适配脚本保留在书籍项目中，记录实际构建入口、审计步骤、共享工具以及打包后的目录和资源调整。

## 生成与校订

1. 运行 `python3 <skill-dir>/../../scripts/intoepub doctor`，按[输入适配说明](../../docs/source-adapters.md)检查依赖。使用 `init INPUT --project PROJECT --title TITLE --author AUTHOR` 初始化，按原稿选择语言、编码、OCR 模式与语言、文体和目标阅读器。优先使用合适的原书 JPG 或 PNG 封面，生成封面时确认字体完整。详见[封面规范](../../docs/typography.md#original-cover)。
2. 运行 `build --project PROJECT`。草稿在 `work/draft.epub`，转录单元在 `work/transcript.json`，复核任务在 `reports/review-queue.json`。另查 `reports/reading-checks.json`，关注目录、链接、可疑文字和较长的章节文件。
3. 运行 `proof --project PROJECT --output PROJECT/work/proof-01`，用[离线对照页](../../docs/source-adapters.md#proof)逐项比较原图、TXT 行或 DOCX 内容块与草稿。核对原始目录和章节开头。为图片撰写说明前，查看实际原页和提取的图像。
4. 按[编辑配置](../../docs/source-adapters.md)修改 `config/edits.json`。保留原文，记录更正前后的文字、排除理由及依据。根据原稿确定 TXT 换行方式，用[段落控制](../../docs/source-adapters.md#paragraphs)区分访谈与正文，确认跨页续段后再合并。根据[排版规范](../../docs/typography.md)处理散文、诗歌、戏剧、引用、脚注和表格。
5. 修改后重新构建。复核结果与相关内容的指纹绑定，检查失效记录并处理仍匹配的 `needs-edit`。对照原稿核实疑点，包括脚注，保留原文有意的重复，注明尚未查证的内容。置信度只用于安排复核顺序，验收记录只填写实际完成的检查。

若用户选择抽查，按[复核范围](../../docs/precision-epub-workflow.md#review-scope)执行 `proof --sample N --seed SEED` 并提供项目和输出目录。分别记录随机样本与定向检查，以及更正和局限。抽查后通用流程的逐页任务仍保持开放。按抽查范围交付时，使用书籍项目自己的适配器。

## 图文课件

有同步讲稿时，先读[课件与逐页讲稿制作指南](../../docs/slide-books.md)。按主题分节，让课件图紧邻可重排的讲稿。保留原话，明确区分编者注。项目中保留页码与时间轴映射，通过 `page-list` 跳转到课件，来源链接集中在每讲末尾。

需要介绍课程时，写一篇简短的读者前言，注明主讲人、来源和已核实的课程与录像链接。用 `frontmatter preface` 标记，省略课件页码。插入前言后核对正文入口仍指向第一讲，课件链接仍到达原图。不同清晰度版本共用正文和导航。有体积要求时才使用 `inspect --max-bytes`，并检查 `layout` 报告中的图片宽度提示。

## 验收与交付

1. 复核队列清空后运行 `candidate --project PROJECT --epubcheck-jar JAR`，核对来源、正文模型、打包资源和 EPUBCheck 结果。也可通过 `EPUBCHECK_JAR` 指定校验器。
2. 对最终文件运行 `inspect BOOK.epub`。自定义打包或调整目录后，重新验证实际交付的文件。长章先导入目标阅读器测试，再考虑排版调整。
3. 有 Node.js、Playwright 和 Chromium 时，运行[浏览器排版检查](../../docs/source-adapters.md#layout) `layout BOOK.epub --output PROJECT/work/layout-01`。每轮使用新的空目录，逐项复查失败记录。也可用[预览工具](../../scripts/preview_epub.py)在本地查看效果。
4. 将候选书导入指定阅读器，按规范检查视口、字号和主题。在 `reports/visual-review.json` 记录真实证据与候选文件的 SHA-256。浏览器检查不能代替实际阅读器验收。运行 `release --project PROJECT --epubcheck-jar JAR` 重新构建，只有与验收版本一致的文件才能进入书籍项目的 `dist/`。

交付时说明文件路径、已完成的验证、未覆盖范围和已知限制。阅读器尚未验收时，明确标注交付的是草稿或候选书。底本和整理说明简写为简介 `description` 中的一段文字。保留正式书名，除非用户明确要求，制作日志不进入目录。
