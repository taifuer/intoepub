# IntoEPUB · 集页成书

**Turn the page. Into EPUB.**

[English](README.en.md) · [原创示例](examples/README.md) · [制作规范](docs/制作说明.md) · [Skill 和 Plugin](docs/distribution.md)

IntoEPUB 将 PDF、扫描件、Word 文档和纯文本整理成适合手机和电子阅读器的可重排 EPUB 3 电子书。遇到疑似错字、段落断开或章节划分有误时，可以对照原稿核查，记录修改后重新生成。

## 先做一本小书

需要 Python 3.10 及以上版本。以下命令在仓库根目录的 POSIX 兼容终端中运行。工具默认用系统字体生成封面。中文封面需要可用的中文字体，也可用 `--font` 指定字体文件或用 `--cover` 提供 JPG、PNG 封面。

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 scripts/intoepub doctor
demo=$(mktemp -d)
python3 examples/run.py --case note --output "$demo"
echo "$demo"
```

在命令输出的目录中，用阅读器打开 `note/work/draft.epub`，再用浏览器打开 `note/work/proof/index.html`。核对《纸船》的章名和两段正文，看看原稿前两行怎样合成一句话。

还可以运行[全部六个示例](examples/README.md)，对照同一篇报告和同一本短书的文字版 PDF 与模拟扫描版 PDF，检查 OCR、分段和目录。

## 处理自己的文档

在书籍工作区指定一个新目录。下面以 Word 讲稿为例。

```sh
python3 scripts/intoepub init ../讲稿.docx --project ../lecture \
  --title "讲稿" --author "示例作者" --language zh-CN
python3 scripts/intoepub build --project ../lecture
python3 scripts/intoepub inspect ../lecture/work/draft.epub
python3 scripts/intoepub proof --project ../lecture --output ../lecture/work/proof-01
```

| 输入 | 处理方式 | 需要复核 |
| --- | --- | --- |
| TXT | 检查编码，保留行号，按文体合段 | 对话、访谈、诗行、章节与硬换行 |
| Word DOCX | 读取标题层级、自然段、直接加粗和斜体、简单表格 | 自动编号、插图、合并单元格和脚注等需另行处理 |
| 文字 PDF | Poppler 提取文字、坐标和位图 | 多栏顺序、页眉页脚、矢量图和跨页续段 |
| 扫描 PDF、PNG、JPEG、TIFF | Tesseract 识别，保留坐标和置信度 | 用原页核对文字、标点、注号与图表 |
| 混合 PDF | 逐页选择文字层或 OCR | 文字层不全或已有 OCR 误识的页面 |

OCR 默认只开一个任务。按原稿语言安装对应的识别数据。`--profile` 可选散文 `prose`、学术 `academic`、诗歌 `poetry` 或戏剧 `drama`。

## 从草稿到成书

- 在 `config/edits.json` 中记录精确更正、排除理由、段落和标题调整。重建后核对 `reports/review-queue.json` 和 `reports/reading-checks.json`。
- `proof` 支持按页查看、分层抽查和风险页复查。导出后将决定放入 `config/proof-decisions.json`。仍匹配的“需校订”会阻止生成候选书。
- 复核完成后运行 `candidate`，用 EPUBCheck 检查候选书。`layout` 可以检查浏览器中的窄屏、字号、主题与跳转。再将候选书导入目标阅读器，检查真实分页、字体、目录和注释回链。
- 在 `reports/visual-review.json` 中记录实际验收结果和候选书哈希。`release` 通过验收后把对应版本写入书籍项目的 `dist/`。

## 交给 Agent 制作

在仓库根目录运行 `python3 scripts/build_dist.py`，通过测试后会在 `dist/` 生成独立的 Skill 和 Plugin 安装包。Plugin 已包含完整的 [IntoEPUB Skill](skills/intoepub/SKILL.md)，按[安装说明](docs/distribution.md)任选其一即可。

[输入与编辑配置](docs/source-adapters.md) · [语义排版](docs/typography.md) · [图文课件](docs/slide-books.md) · [自定义书籍模型](docs/book-schema.md)

工具、文档和原创示例采用 [MIT 许可](LICENSE)。原书、图像、字体和外部工具各自遵循原有授权。请将个人书稿、校对记录和对照页保留在独立工作区。
