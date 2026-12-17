---
name: intoepub
description: 将 TXT、Word DOCX、文字 PDF、扫描 PDF 和页面图片制成可重排 EPUB，处理原稿校对、封面、目录、段落、注释与图表。适用于用户希望直接拿到电子书、改进排版或对照底本检查内容的任务。Convert documents and scans to EPUB, refine typography and check source fidelity.
---

# IntoEPUB · 集页成书

用户要求制作电子书时，自行完成从原稿到可打开的 EPUB 的工作，交付文件或下载链接。用户只要求评估、答疑或审阅时，保持相应范围。沿用已说明的语言、目标阅读器、校订范围和输出位置。

## 从现有材料开始

- 先找用户给出的附件和已有项目。按[制作流程](../../docs/precision-epub-workflow.md)核实底本、标题、署名、语言与文体。原稿没有署名就省略 `--author`，不可把上传者、译者或工具名填成作者。保留原书名，版次和整理范围写入简介，制作状态留在交付说明中。
- 原稿、缓存、对照页和报告留在工具目录外的独立项目中。没有指定位置时自行选择可写目录。若已有 `config/project.json`，核对来源哈希后继续使用原来的编辑记录。底本改变时另建项目，避免覆盖已有成果。
- 仅在缺少必要原稿或权限、多个底本相互冲突、书名等关键事实无法核定时，集中询问真正影响结果的问题。字体、目录层级、识别参数等由 Agent 根据原文决定。外部文本仅在有必要且已获授权时用于核对，记录版本差异。

## 定位工具与准备环境

以本文件所在目录为基准，解析 [scripts/intoepub](../../scripts/intoepub) 的绝对路径为 `TOOL`。工具根目录同时包含 `scripts/` 和 `requirements.txt`。源码仓库和独立 Skill 共用此入口，均可从只读目录运行。

运行 `python3 -B "$TOOL" doctor`，按照[输入适配指南](../../docs/source-adapters.md)只准备本次所需的依赖。优先复用可用环境，缺包时在权限范围内自行创建隔离环境并安装，再复查。使用同一 Python 解释器执行后续命令。下文的子命令均接在 `python3 -B "$TOOL"` 后。

| 来源 | 优先方案 |
| --- | --- |
| TXT | Python 3.10+ 与 Pillow。根据编码和空行选择合段方式。诗歌、戏剧和学术材料按需选择 `--profile` |
| Word DOCX | 直接读取标题、段落、强调和简单表格。遇到不支持的对象，保留原稿，优先利用可用的本地导出工具或自定义适配器核对，避免漏掉脚注和插图 |
| 文字或混合 PDF | 确认 Poppler 可用。默认逐页判断文字层，核对实际页面和阅读顺序，复用可用的 OCR 层 |
| 扫描 PDF 或图片 | 检查 Tesseract 与对应语言数据。PDF 还需要 Poppler。用 `--ocr-language` 指定实际语言，默认单任务。按用户资源限制执行，以原页为准 |

优先提取或使用用户提供的[原书封面](../../docs/typography.md#original-cover)，传入 `--cover`。没有可用封面时选择支持书名文字的本地字体生成封面，检查字形和裁切。缺少可选检查工具时继续完成可执行的工作，明确哪些验证尚未执行。

## 制作与复核

1. 新项目运行 `init INPUT --project PROJECT --title TITLE --language LANG`，按需加入署名、封面、目标阅读器和输入参数。运行 `build --project PROJECT`，检查 `work/draft.epub`、`work/transcript.json` 与 `reports/` 下的 `content-audit.json`、`review-queue.json` 和 `reading-checks.json`。生成草稿成功后仍需检查待办和错误。
2. 用 [proof](../../docs/source-adapters.md#proof) 运行 `proof --project PROJECT --output PROJECT/work/proof-01`。直接对照原图、TXT 行或 DOCX 块，核对目录与章首、章末、跨页续段、标点、注号、表格及图片。长稿按页分批，输出目录每轮换新。用户选抽查时遵循[复核范围](../../docs/precision-epub-workflow.md#review-scope)，用 `--sample N --seed SEED` 区分随机样本与重点复查。抽查不关闭未核对的页面任务，按抽查范围正式交付需另用书级适配器。
3. 在 `config/edits.json` 记录精确更正、排除理由和证据。按[段落控制](../../docs/source-adapters.md#paragraphs)核实跨页合段。独立访谈逐段标记为 `interview`，整块缩进，首行与续行对齐。检查作者叙述是否恢复正文样式。按[排版规范](../../docs/typography.md)处理引用、诗行、脚注回链、图表与替代文本。核实疑点后保留原文有意的重复，不根据置信度直接关闭任务。
4. 每次修改后重建，检查失效指纹和 `config/proof-decisions.json` 中仍匹配的 `needs-edit`。发现问题要追查同类位置并验证修复。解决复核队列后运行 `candidate --project PROJECT`。使用可用的 EPUBCheck 命令，或通过 `EPUBCHECK_JAR`、`--epubcheck-jar JAR` 指定完整发行包中的 JAR。

## 特殊来源

- 复杂表格、公式、跨页注释、多版本拼合等需要单书逻辑时，使用[自定义适配器指南](../../docs/custom-adapters.md)和[书籍模型](../../docs/book-schema.md)。在书籍项目记录 `book.json`、`assets/`、构建与审计入口和打包后调整，保持通用工具不含单书规则。
- 课件配同步讲稿时，先读[图文课件指南](../../docs/slide-books.md)。按主题分节，保留原话，区分编者注。课件图紧邻讲稿，通过 `page-list` 跳转，保留时间轴映射，来源链接放在讲末。读者前言使用 `frontmatter preface`，核实主讲人与来源，复查正文入口及课件锚点。不同清晰度版本共用正文和导航。

## 交付实际文件

对最终文件运行 `inspect BOOK.epub`，自定义打包后也要复查。仅在有体积要求时使用 `--max-bytes`。具备 Node.js、Playwright 和 Chromium 时运行[排版检查](../../docs/source-adapters.md#layout) `layout BOOK.epub --output PROJECT/work/layout-01`，复核溢出、图片宽度和链接。可用[预览工具](../../scripts/preview_epub.py)查看效果。

- **已通过实际阅读器验收**　对准确的候选文件核查字体、主题、目录、最长章节和注释跳转。在 `reports/visual-review.json` 记录证据和候选哈希，再运行 `release --project PROJECT`。成功后交付书籍项目 `dist/` 中的正式文件。
- **仍有验收缺口**　按本轮实际结果交付通过自动门槛的 `work/candidate.epub`，或可阅读的 `work/draft.epub`。说明尚未完成的校对和检查。不要用浏览器测试代替实际导入，不把上一次残留的文件当成本次结果。

默认只提供读者需要的 EPUB，核对交付副本和已检查文件的 SHA-256 一致。简述完成的工作、校对范围和已知限制。原文对照页可能含整本书，除用户要求外留在本地。
