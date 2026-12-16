# `book.json` 输入规范

`scripts/package_epub.py` 读取 UTF-8 JSON，并将引用的图片与正文打包为可重排 EPUB 3。内部文件名全部使用 ASCII。

## 顶层字段

- `schema_version`: 当前为 `1`，供上游标记版本。
- `metadata`: 必填对象。`title` 必填；支持 `creator`/`creators`/`author`、`language`、`identifier`、`publisher`、`date`、`modified`、`description`、`rights`、`source`、`subject`/`subjects`。无障碍元数据可用 `access_mode`/`access_modes`、`accessibility_feature`/`accessibility_features`、`accessibility_hazard`/`accessibility_hazards`、`access_mode_sufficient`/`access_modes_sufficient` 和 `accessibility_summary`，分别写入对应的 `schema:` 属性。
- `cover`: 可为图片路径，或 `{ "src": "...", "alt": "..." }`。精校发布的正式封面只允许 PNG 或 JPEG，并由 `acceptance.json` 中的 `requirements.require_raster_cover` 同时检查扩展名和文件签名；SVG、WebP 等仍可作为普通插图。未提供封面时，打包器通过 Pillow 生成 PNG（需合适字体）。显式旧 SVG 封面仍可打包，但不能越过正式发布的栅格封面门槛。
- `chapters`: 非空章节数组。
- `css`: 可选的附加 CSS 文本。

原稿没有署名时，正文模型和验收配置均显式填写 `"creators": []`。有署名时，正文模型中的作者可写成字符串、字符串数组，或 `{ "name": "...", "role": "aut", "file_as": "..." }` 对象。若未提供 `identifier`，打包器会根据书名、作者和来源生成稳定的 UUID。`modified` 使用 ISO-8601；设置它或环境变量 `SOURCE_DATE_EPOCH` 可获得可复现 ZIP 时间戳。

封面和插图的相对路径优先在 `--assets` 指定的目录中查找，默认素材目录是 `book.json` 同级的 `assets/`。找不到时依次尝试相对于 `book.json` 的路径和素材目录内的同名文件。审计与打包使用相同的查找顺序，这样工作目录中的预览图不会覆盖正式素材。绝对路径直接指向指定文件。

## 章节

```json
{
  "id": "chapter-one",
  "title": "第一章",
  "nav_title": "第一章",
  "language": "zh-CN",
  "kind": "bodymatter chapter",
  "linear": true,
  "nav_children": [{ "title": "第一节", "id": "section-1" }],
  "blocks": []
}
```

`id` 在全书中唯一；省略时生成。`title` 必填，`nav_title` 默认等于标题。`language` 可覆盖全书语言，用于英文摘要等异语章节。`kind` 写入正文 `epub:type`，常用值为 `frontmatter`、`bodymatter chapter` 和 `backmatter`。`nav_children` 支持嵌套的 `children`/`nav_children`，本章锚点用 `id` 或 `anchor`，跨章锚点另加 `chapter_id`。

## 块类型

- `pagebreak`: `{ "page": 1, "label": "1", "id": "page-1" }`。生成 EPUB pagebreak 语义及 nav/NCX page-list。
- `heading`: `level` 为 1–6，另支持 `text`、`id`、`class`。
- `paragraph`: 支持纯文本 `text`，或受控行内 XHTML `html`；另支持 `id`、`class`。
- `image`: 必须有 `src`，支持 `alt`、`caption`、`caption_html`、`id`、`class`。图片类型支持 PNG、JPEG、GIF、SVG、WebP。可选 `max_width_em` 必须为有限正数，如 `8.2`。设置后外层 `figure` 以当前字号为单位限制最大宽度并居中，图片占满容器，图注也在该容器内。省略时沿用原有样式。详见[课件与公式示例](slide-books.md)。
- `footnotes`: `notes` 中每项支持 `id`、`marker`、`text`/`html`、`ref_ids`。生成 `aside epub:type="footnote"` 和一个或多个正文回链。
- `raw_html`: 插入 `html` 中的受控 XHTML 片段。

正文脚注引用由段落的 `html` 明确表达，例如：

```xml
正文<a epub:type="noteref" role="doc-noteref" id="fnref-1" href="#fn-1">①</a>
```

若原书在同一段落中跨页，可把页码语义放进段落的受控 XHTML，避免为了页界拆成两个段落：

```xml
上一页文字<span epub:type="pagebreak" role="doc-pagebreak" id="page-2" aria-label="2" title="2"></span>下一页文字
```

打包器会扫描顶层和行内的全部 pagebreak，并统一写入 nav/NCX page-list。每个 pagebreak 都必须有唯一的 `id`。

所有受控 XHTML 在打包前都会放入带 XHTML 与 EPUB 命名空间的容器中解析；不接受未闭合标签或 `&nbsp;` 这类未声明实体（应改用 `&#160;`）。打包完成后还会检查图片、目录、页码和脚注的内部链接。

## 命令

```bash
python3 scripts/package_epub.py --book work/book.json --assets work/assets -o dist/book.epub
python3 scripts/package_epub.py --validate dist/book.epub
```
