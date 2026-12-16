# 自定义适配器

常规文档可通过 [`intoepub init`](source-adapters.md) 导入。多版本合并、复杂表格或跨页注释需要专门的解析与校验逻辑时，可使用[项目模板](../templates/book/)实现自定义适配器。

## 项目配置

在仓库或独立 Skill 根目录执行以下命令，在用户主目录下创建独立的书籍项目。

```sh
TOOL_ROOT="$PWD"
BOOK=$(mktemp -d "$HOME/river-notes.XXXXXXXX") &&
cp -R "$TOOL_ROOT/templates/book/." "$BOOK/" &&
mkdir "$BOOK/source" "$BOOK/assets" &&
printf '%s\n' "$BOOK"
```

1. 将原稿或固定快照存入 `source/`，保留原件。用 `config/sources.json` 登记各来源的版本、相对路径、SHA-256、页码范围及用途，指定唯一的正文底本。
2. 将封面、插图和图表存入 `assets/`。封面使用 JPEG 或 PNG。为非装饰图片提供替代文本，记录裁切、旋转等处理。
3. 在 `config/acceptance.json` 中填写书名、署名、章数、注释数、图片数、必有及禁用短语、输出路径和[验收等级](precision-epub-workflow.md)。各配置文件使用同一 `book_id`，替换模板中的 `replace-me` 和待填写项。
4. 在 `scripts/build_book.py` 中实现 `build_book`，生成符合[书籍数据模型](book-schema.md)的 `work/book.json`。将更正依据写入 `config/corrections.json`，应用前核对原文及位置。
5. 在 `scripts/audit_content.py` 中实现 `audit_source_specific`，核对文字、页码、插图及版本差异。对漏页、未解决的 OCR 疑点或缺乏依据的修改报告错误。

## 构建与验收

完成适配器后，在同一终端生成正文、检查内容并构建候选文件。

```sh
python3 "$BOOK/scripts/build_book.py" &&
python3 "$BOOK/scripts/audit_content.py" &&
python3 "$TOOL_ROOT/scripts/release_book.py" --book-dir "$BOOK" --mode candidate
```

检查 `reports/acceptance.json`，将 `artifact.sha256` 记录到 `reports/visual-review.json` 的 `artifact_sha256`。按[制作与验收流程](precision-epub-workflow.md)在目标阅读器中检查候选文件，记录结果和证据。通过后将验收状态设为 `pass`。

```sh
python3 "$TOOL_ROOT/scripts/release_book.py" --book-dir "$BOOK" --mode release
```

`draft` 等级不能正式发布。只有通过全部检查且重建文件与已验收候选文件的 SHA-256 一致时，工具才会将 EPUB 写入书籍项目的 `dist/`。
