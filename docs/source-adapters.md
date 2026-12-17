# 输入适配与编辑配置

本页说明如何配置运行环境、导入原稿并复核转换结果。书籍文件保存在独立的工作目录中。

## 环境与命令

在源码仓库根目录直接使用 `scripts/intoepub`。已安装 Skill 时，使用其目录下同名脚本。优先复用现有 Python 环境。若缺少 Pillow，可在工具目录之外创建虚拟环境。下面以 POSIX 终端为例，从包含 `requirements.txt` 和 `scripts/` 的目录运行。

```sh
workspace=$(mktemp -d)
python3 -m venv "$workspace/venv"
. "$workspace/venv/bin/activate"
python3 -m pip install -r requirements.txt
python3 -B scripts/intoepub doctor
```

按当前任务检查依赖。TXT 与简单 DOCX 只需 Python 3.10+、Pillow 和合适的封面字体或现成封面。PDF 另需 Poppler 的 `pdftohtml` 和 `pdftoppm`。扫描页还需 Tesseract 和相应语言数据。`doctor` 显示可用命令和语言。

生成候选书时，工具依次查找 `--epubcheck-jar`、`EPUBCHECK_JAR`、工具根目录 `.tools/epubcheck/epubcheck.jar` 和用户缓存 `~/.cache/intoepub/epubcheck/epubcheck.jar`。如果没有指定或找到 JAR，会尝试运行系统中的 `epubcheck` 命令。用户缓存目录遵守 `XDG_CACHE_HOME`。使用 JAR 时需保留完整发行目录及其依赖。

在书籍工作区执行下列命令，把 `TOOL` 替换为仓库或已安装 Skill 中 `scripts/intoepub` 的绝对路径。

```bash
python3 TOOL doctor
python3 TOOL init input.txt --project my-book --title '书名' --author '作者' \
  --language zh-CN --encoding gb18030 --profile prose \
  --description '以某版为底本，整理目录和版式；校对范围见项目记录。'
python3 TOOL build --project my-book
python3 TOOL audit --project my-book --epub my-book/work/draft.epub
python3 TOOL inspect my-book/work/draft.epub
```

`init` 需要已核实的标题。无署名时省略 `--author`，生成的封面和书籍元数据都不添加作者。`init` 拒绝覆盖非空目录。TXT 默认接受 UTF-8（含 BOM）和带 BOM 的 UTF-16；GB18030/Big5 等显式指定编码，解码失败不会用替代字符继续。PDF 的 `--mode auto|native|ocr` 选择逐页自动、强制文字或整份 OCR；当前不提供逐页模式覆盖，少量异常页可用区域配置/自定义适配器。图片始终 OCR。PDF 或图片项目可用 `python3 TOOL render-page --project my-book --page 1 --output my-book/work/page-1.png` 查看原页。`--ocr-language chi_sim+eng` 可改为 `eng` 等已安装语言；`--dpi` 范围 72–600，默认 200。`--jobs` 默认 1，Linux 上 OCR 并发还受进程可用 CPU 数限制。

扫描 PDF 已带可用 OCR 层时，可保留其文字和坐标，依据原图做精确更正；无须仅因它是扫描件而重新 OCR。`native` 表示提取路径，不表示文字已经校对。补充扫描件应单独检查是否有可用文字层，不能将可复制的封面字或文件元数据误当成全书纯文本。用户选择抽查时见[复核范围](precision-epub-workflow.md#review-scope)，当前需用书级适配器；通用 CLI 未提供跳过逐页复核的抽样开关。

`--cover` 接受真正 PNG/JPEG；未提供时生成 1200×1800 的简洁文字封面。`--font` 或 `EPUB_COVER_FONT` 可指定支持书名文字的字体，否则尝试 fontconfig。必须目视确认没有缺字方框，程序找到字体不等于包含所有字形。

## Word DOCX

直接将 .docx 文件传给 init，使用 Python 标准库读取正文。旧版二进制 .doc 需先另存为 .docx 或导出 PDF。每个非空段落和简单表格对应一个 w000001 形式的单元，序号来自正文中的块位置，空段占位。不同段落保持分开。使用标题样式或大纲 1–6 级建立导航，一级标题分章。普通段落不会按文字猜测章节。正文支持直接设置的粗体、斜体与手动换行。简单矩形表格按行读取，明确标为重复标题行的单元格成为列标题。

复杂编号、合并单元格、页眉页脚、域、超链接、插图、脚注或修订记录超出当前范围。遇到此类对象，建议导出 PDF 对照，或使用书级适配器。校订带行内样式的段落或表格时同时提供对应 render，保持文字和标记一致。对照页按每 40 个正文块分组，核对 Word 原排版仍需打开源文件。

## 可维护边界

修改 `config/project.json` 中的元数据、文体和工具设置，以及 `config/edits.json`；`build` 重建 `sources.json`、`acceptance.json`、`book.json` 与报告，不应把自定义内容直接写进这些生成文件。使用[自定义适配器](custom-adapters.md)时可自行维护验收配置和书级脚本。

`project.json` 可填写 `description`、`publisher`、`date`、`rights`、`subjects`，不填未经核实的信息；`css` 用于必要的文体样式，仍须通过审计与实际阅读。`target_reader` 是实际验收目标标识，默认 `standard-epub`；`release_level` 为 `reading`，可改为规范中的其他等级。换封面后必须核对图片并更新 `cover_sha256`。

已核实的第三方水印、广告文本可列在 `project.json` 的 `forbidden_phrases` 字符串数组中，验收时检查最终 EPUB。按项目配置，避免把其他作品里的正常用词当作广告。

原始来源哈希变化必须建立新项目。原始提取缓存有 SHA-256 锁，禁止直接改字；改变 OCR 设置会重建缓存。需要从头提取时同时移走 `work/extraction.json` 与 `config/extraction-lock.json`，保留来源及编辑记录，重建后核对旧单元 ID 是否仍对应同一位置。

## 编辑字段

新项目由 `init` 建立下述字段。`work/extraction.json` 含未经编辑的单元，`work/transcript.json` 含本次保留单元与排除记录。

- TXT 单元 ID 如 `l000023`，对应物理行号；PDF/OCR 文本如 `p0003-t0007`，图像如 `p0003-i0001`。
- PDF 坐标为左上原点、点单位（72 点/英寸），图片/TIFF 为原始像素。`bbox` 为 `[left, top, right, bottom]`；`render-page` 输出可能是 DPI 放大的像素图，标区域时需按页宽高换算。
- `order` 非空时必须含所有保留单元各一次，包括裁图产生的 `region-0001` 等，防止无声漏项。

```json
{
  "corrections": [{
    "id": "p0003-t0007", "original": "整条原始单元文本",
    "replacement": "整条校订后的文本", "reason": "OCR 误识",
    "evidence": "底本第 3 页该行，已核对原图"
  }],
  "exclude": [{"id": "p0003-t0001", "reason": "第 3 页上缘重复页眉，核对版面后排除"}],
  "regions": [{
    "page": 3, "kind": "table", "bbox": [40, 180, 550, 430],
    "reason": "复杂合并单元格表格保留原图，替代该区域扁平文字",
    "alt": "应根据实际表格填写的信息摘要", "caption": "原表题"
  }],
  "headings": {"p0003-t0002": 1, "p0003-t0003": 2},
  "order": [],
  "paragraphs": {},
  "roles": {},
  "render": {},
  "image_descriptions": {"p0003-i0001": {"alt": "核对原图后填写", "caption": "原图题"}},
  "reviewed_issues": []
}
```

此示例仅说明字段，应替换为项目真实 ID 和内容。`regions.kind` 可为 `image/table/exclude`。区域按源单元中心点选中、移除原文字/图像，并为非排除区域生成 PNG；需检查边缘行和重叠区域，不能以裁图掩盖被误删的文字。复杂表的文字变成图像后，字符报告会如实列为区域替代，仍需核对图像内容与替代文本。

`headings` 的 1 级开新章，2–6 级生成章内嵌套导航，0 禁用该单元的自动标题判定。章、幕、卷等默认开新章，节和场默认放到章内二级目录。“第几场”和“第几部”也可用作量词，带副标题时需有空格、冒号等分隔才会自动识别。含句读的标题、正文中的章节引用、卷与章的上下级关系需根据原书核对，必要时逐条指定级别。

`render` 是按单元 ID 指定的 XHTML 片段，例如引文、诗行、表格、列表、参考文献或注释。片段内字符顺序和英文、数字的词间边界必须与校订后单元一致。段落、单元格和换行标签可以承担分隔作用。新增注释回链可标 `epub:type="backlink"`，不计入源文字核对。示例：

```json
{"render": {"l000012": "<blockquote><p>原始引文。</p></blockquote>"}}
```

<a id="paragraphs"></a>
### 段落与文体配置

TXT 散文和学术资料在初始化时用 `--txt-paragraphs`，或在 `project.json` 中设置 `txt_paragraphs`。默认 `auto` 参考空行、行首缩进和引语开头。每个物理行都是完整段落时选 `lines`。原稿按固定宽度折行、只用空行分段时选 `blank`。诗歌和戏剧默认保留逐行边界。

PDF 合行参考相邻行的坐标、字号和缩进。OCR 还参考识别出的段落。自动判断只在同页进行。访谈与正文、引语与落款、表格两边或跨页续段要回看原图，再按源 ID 调整 `edits.json`。

```json
{
  "roles": {"p0003-t0007": "interview", "p0004-t0002": "body"},
  "paragraphs": {"p0003-t0008": "join", "p0004-t0001": "join", "p0004-t0003": "break"}
}
```

- `break` 从本单元另起一段。`join` 将本单元紧接在上一段末尾，`join-space` 多保留一个词间空格。跨页限相邻页的首个保留单元，页码锚点留在段内。禁止跨标题、图片或自定义 XHTML 合并。确属误识标题时先将 `headings` 设为 0。
- `roles` 支持 `body`、`interview`、`quotation`、`bibliography`、`attribution`、`verse`、`speech` 和 `stage`。角色从新段开始，访谈等特殊段落若含多个物理行，在后续单元显式标 `join` 或 `join-space`。示例中第 3 页末两行和下一页首行组成一段访谈，第 4 页第 2 行恢复为正文。
- 同一单元在非零标题、`render`、段落指令三者中选择一种。显式样式优先于自动标题猜测。更正须保留非空文字，确需整行删除时使用带理由的 `exclude`。

同一单元内的局部引语可使用 `render`。需拆分复杂跨栏、跨页脚注或多单元表格时使用[正文模型](book-schema.md)和书级适配器，保留单元到段落、表格及注释的映射与内容审计，不把大片原文排除后手工补入。

## 复核记录与准确性

`review-queue.json` 列出每页布局问题、OCR 问题、缺少替代文本或 Unicode 异常。阅读页图并处理配置后，先 `build` 取得最新指纹；将已实际解决的记录写入 `reviewed_issues`：

```json
{"id": "layout-page-3", "fingerprint": "从当前队列复制的完整 SHA-256", "status": "accepted", "evidence": "已逐项对照第 3 页：单栏顺序、页眉排除、表格裁切及图题正确；截图/记录路径"}
```

局部更正只使受影响页面的结论失效。跨页合段会重新打开两端的复核任务，调整顺序会影响相邻的阅读边界。缺少 `alt` 与损坏文字必须实际修正，不能仅凭 accepted 关闭。原生提取图片也有哈希锁；篡改最终 EPUB 的文字、图片、样式、元数据或加入额外段落会被重新打包对账拒绝。

字符检查保留英文和数字间的词界，允许部分排版空白差异。诗行缩进、表格位置、OCR 字形和语义顺序仍需与原页核对。

<a id="reading-checks"></a>
## 检查已打包的 EPUB

`build` 和带 `--epub` 的 `audit` 生成 `reports/reading-checks.json`。书级适配器完成目录后处理后，可对最终文件运行 `python3 TOOL inspect BOOK.epub`。该命令只读，输出 JSON，按本仓库 EPUB 结构检查，其他软件生成的电子书可能有不同的封面和导航约定。

- `size_bytes` 为整个 EPUB 的实际字节数。可选 `--max-bytes 30000000` 验证单册不超过 30,000,000 字节，超出时退出码为 2，默认不设上限。检查只读，不自动压缩。
- `image_resources` 和 `compressed_image_bytes` 按 manifest 图片路径去重，含封面。`largest_images` 按 ZIP 内压缩字节数列出最大的十张图片，记录正文引用次数 `body_uses`、首次引用的章节及可用页标。封面未被正文引用时次数为零。
- `errors` 记录结构问题。包内链接错误、目录目标重复、nav 和 NCX 层级或标题不一致、目录与阅读顺序不符、脚注缺少返回入口等都会使检查返回非零。检查不依赖显示编号，每个引用需能返回自身。
- `warnings` 列出同级重名或疑似续篇、长章节、段落、标题、列表项、图表说明和单元格中的异常符号、重复标点、连续重复的长词组或相邻段落，以及四位年份的数字字母混淆。文字提示带文件名、段序、上下文和可用的锚点、页码。页码取自 EPUB 的页码标记，可能与 PDF 物理页或章末注的原注页不同。需结合转录映射核对。
- `suspect-escape` 提示正文中反斜线包裹的函数、误转义的下划线及疑似丢失的标签。代码、数学标记与链接内的字面量不参与此项及重复短语、标点检查。
- `--warn-utf16` 可调整长章提示阈值，默认以 100,000 个 UTF-16 单元提醒复测。包括 XHTML 标记的长度只用于安排测试，不能据此认定平台必定拆章。工具不会自动拆章或改字。
- 提示与 `review-queue.json` 的必审项分别统计。提示不会自动阻止候选生成，需在交付说明中记录抽查范围、已核实的原文和未查疑点。

<a id="proof"></a>
## 对照原稿与重排段落

通用项目完成 `build` 后运行 `proof`。工具检查冻结来源、提取结果、校订配置、转录文件和草稿的哈希，再从草稿 XHTML 读取实际段落和标题。修改来源以外的构建输入后，先重建草稿。每轮使用新的空目录，输出含原页和原文，仅保留在项目本地。

```bash
python3 TOOL proof --project PROJECT --pages 1,3-5 --output PROJECT/work/opening
python3 TOOL proof --project PROJECT --sample 12 --seed 42 --output PROJECT/work/round-1
python3 TOOL proof --project PROJECT --sample 6 --seed 43 \
  --exclude-from PROJECT/work/round-1/plan.json --output PROJECT/work/round-2
```

- 不传页码或样本量时，输出全部页面。长扫描件可先按页码限定范围，减少渲染时间和磁盘占用。PDF 使用物理页，图片按帧，TXT 按每 40 个物理行一组，空组跳过。
- 单用 `--pages` 只看指定页。加上 `--sample N` 时，从去除指定页和历史抽取页的候选中，按书中先后分成 N 个相近大小的区间，每个区间随机选一页。样本量不能超过可抽页数。`--exclude-from` 可重复提供，限同一来源。
- 抽样时另列文字疑点页、OCR 最低词置信度低于 70 且本行未校订的页面，以及跨页段落涉及的物理页。阈值只用于排序复核工作。重点页可能与随机样本重叠，也可能在补查中再次出现。用 `--sample 0` 可只看重点页和指定页。若没有任何符合条件的页面，工具会提示调整范围。
- `plan.json` 记录底本和草稿的 SHA-256、候选范围、种子、随机页、指定页、排除页、重点页和最终选择。只有实际读过的部分才计入校对记录。通过抽检交付仍须在书级流程中明确验收范围。
- 直接打开 `index.html`。左侧为原页、提取行、排除理由和更正对照。右侧显示重排文字及所属章节，点击行或段落可双向定位。核对实际表格、字体和图像布局时另用 EPUB 预览。遇到跨页续段，可跳至本轮选中的相邻页。
- 为疑点填写“原文如此”或“需校订”和核对依据，导出 `proof-decisions.json`。保留历次文件，将最新记录放到项目的 `config/proof-decisions.json`。重新生成对照页时按底本、源行、坐标及疑点内容核对指纹，失效记录列入 `stale_decisions`。导出前的更改只在当前网页中保存。
- 与当前原文和疑点仍匹配的 needs-edit 会阻止候选和正式交付。失效的旧指纹单独提示，需复查。as-printed 记录已核实的原文。
- 校订应写入 `config/edits.json` 并重新构建。疑点结论不改原文，不关闭 `review-queue.json` 中的页面任务，也不会授予精校状态。

<a id="layout"></a>
## 浏览器排版检查

`layout` 适用于本工具打包的 EPUB，依赖可选的 Node.js、Playwright 和 Chromium。可在独立的测试目录安装浏览器依赖并从该目录执行，`TOOL` 和书籍路径使用绝对路径。转换与校对本身不需要这些依赖。

```bash
npm install --no-save playwright
npx playwright install chromium
python3 TOOL layout BOOK.epub --output PROJECT/work/layout-01 --link-limit 0
```

默认使用 Playwright 配套的 Chromium。若机器已有兼容的 Chromium，可省略 `npx playwright install chromium`，用环境变量指定可信可执行文件的绝对路径。例如在 Linux 上运行

```bash
INTOEPUB_CHROMIUM_EXECUTABLE=/usr/bin/chromium python3 TOOL layout BOOK.epub --output PROJECT/work/layout-02
```

路径只由启动命令指定。指定的浏览器无法启动时，检查会报错。报告的 `browser` 字段记录实际运行的浏览器版本。

工具先校验 EPUB 结构，再从临时解压目录加载内容。页面脚本和外部请求停用。每份正文文档检查 320 和 430 px 宽度、80%、100%、160% 字号以及浅色和深色共 12 种组合。检查横向溢出、图像加载、表格、列表、公式和图题边界。逐段检查访谈、诗行、台词和舞台说明的首行是否与续行对齐，参考文献是否使用悬挂缩进。访谈的整体缩进和竖线间距需另行查看。

默认分别选最多 12 个目录入口、12 个注号执行点击和回链测试。`--link-limit 0` 检查全部入口。输出目录需为空，`layout.json` 含 EPUB 哈希、每组测量、失败项和实际点击次数。布局失败保留前八张视口截图，链接失败另存截图。结构错误、浏览器缺失或测试失败均返回非零状态。

`layout` 会临时模拟分页阅读器把 `img` 的最大宽度强制设为栏宽，逐组记录发生放大的图片路径及前后宽度，恢复原样式。`image_width_warnings` 汇总各组 `widthWarnings`，同一张图可能在多个字号下触发。提示供人工复核，不改变通过状态。短公式可用 [`max_width_em`](book-schema.md) 限宽。

Chromium 的连续滚动视图无法复现所有平台的分页、字体替换或导入拆章。目标阅读器中的导入、目录、跨章、注释、选字等仍需单独验收，`layout` 不会修改 `reports/visual-review.json`。

<a id="english"></a>
## CLI quick start

From the tool directory, use Python 3.10+ with Pillow and a font that covers the title. If needed, install the dependencies from `requirements.txt` in a separate virtual environment. PDFs need Poppler. OCR requires Tesseract and matching language data. For an unsigned document, omit `--author`.

```sh
python3 -B scripts/intoepub doctor
demo=$(mktemp -d)
printf 'Chapter 1\nThe first boat arrived\nbefore sunrise.\n' > "$demo/note.txt"
python3 -B scripts/intoepub init "$demo/note.txt" --project "$demo/book" \
  --title "The Crossing" --language en
python3 -B scripts/intoepub build --project "$demo/book"
python3 -B scripts/intoepub inspect "$demo/book/work/draft.epub"
python3 -B scripts/intoepub proof --project "$demo/book" --output "$demo/proof"
echo "$demo"
```

Open `book/work/draft.epub` and `proof/index.html` under the printed directory. Record changes in `config/edits.json` and rebuild. Run `candidate` with EPUBCheck after addressing review tasks, then test the exact candidate in your target reader before `release`.
