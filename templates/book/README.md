# 自定义适配器书籍模板

普通 TXT/DOCX/PDF/扫描输入优先使用 `intoepub init`，无需实现占位脚本。本模板仅用于多版本拼合或复杂结构等自定义来源适配。

在独立的书籍工作区内，把本目录复制到 `books/<book-id>/`，然后填写所有 `replace-me`、空哈希、`null` 计数和 `pending` 状态。模板故意不能直接发布，避免占位数据被误当成已验收成品。

完整规范见 [`../../docs/precision-epub-workflow.md`](../../docs/precision-epub-workflow.md)，规范正文模型见 [`../../docs/book-schema.md`](../../docs/book-schema.md)。

## 目录契约

```text
books/<book-id>/
├── README.md
├── source/                    冻结的原始来源或其固定快照
├── config/
│   ├── sources.json           版本、角色、SHA-256、页码去向
│   ├── acceptance.json        元数据、预期计数、禁词和发布路径
│   └── corrections.json       可追溯编辑更正
├── assets/                    经确认的封面、图表和插图
├── scripts/
│   ├── build_book.py          本书独有的提取与语义重建
│   └── audit_content.py       本书独有的内容保真证明
├── work/                      可再生中间文件、book.json、候选 EPUB
├── reports/
│   ├── content-audit.json     由书级审计器生成
│   ├── visual-review.json     人工移动端与阅读器验收
│   └── acceptance.json        由共享发布器生成
└── dist/                      只放通过全部门槛的正式 EPUB
```

构建时创建 work/ 和 dist/ 目录。稳定边界是 `work/book.json + assets/`。PDF、OCR、旧 EPUB 或网络校本的取字方法可以不同，但越过这条边界后，所有书都使用同一个通用审计器、打包器和发布器。

## 第一次配置

1. 选择 ASCII `book_id`，例如 `river-notes`。
2. 在 `config/sources.json` 登记每个来源的真实 SHA-256、版本、物理页数和角色；正文权威底本必须唯一。
3. 在 `scripts/build_book.py` 实现本书的提取、去水印、结构化和精确更正断言。
4. 在 `config/acceptance.json` 填入正式元数据、章/页/注/图等预期数量、必有短语和本书禁词。
5. 将每个实质差异写入 `config/corrections.json`，不要只写在代码或聊天记录里。
6. 在 `scripts/audit_content.py` 实现本书独有的字符守恒、OCR 清零、固定修订差异或多版本补入清单。

## 标准命令

先生成规范正文并运行书级保真审计：

```bash
python3 books/<book-id>/scripts/build_book.py
python3 books/<book-id>/scripts/audit_content.py
```

生成候选 EPUB。此阶段会核验来源哈希、`book.json`、内容审计、元数据、禁词、图片替代文本、内部链接和 EPUBCheck，但不会写入正式 `dist/`：

```bash
python3 scripts/release_book.py \
  --book-dir books/<book-id> \
  --mode candidate
```

在 320/430 px、浅色/深色、大字号、实际指定的目标 EPUB 阅读器中检查候选文件。把 `reports/acceptance.json` 中的候选 SHA-256 填入 `reports/visual-review.json`，完成检查后把其顶层 `status` 改为 `pass`。

最后重新构建并发布。只有重建出的哈希与人工检查的候选完全一致，且所有自动门槛仍通过，才会原子写入 `dist/`：

```bash
python3 scripts/release_book.py \
  --book-dir books/<book-id> \
  --mode release
```

工具开发时运行共享回归测试（分发安装后的书籍流程不依赖测试目录）：

```bash
python3 -m unittest -v \
  tests.test_package_epub tests.test_audit_book tests.test_release_book
```

## 实现规则

- 不覆盖或清理原始来源；权威底本与辅助来源的边界必须明确。
- 可靠文字层优先，不能因为 PDF 看起来像纸张就默认整书 OCR。
- 中间文本保留稳定页码、坐标和源 ID；OCR 默认缓存逐页结果并遵守 CPU 上限。
- 自动更正必须精确匹配源文本、位置或哈希；输入变化时应主动失败。
- 注释显示号可以按原书每章重置，技术 ID 必须全书唯一，并保证引用和回链闭环。
- 第三方推广、水印、馆藏/扫描章和广告页不进入正文或图片资产；排除内容要留证据。
- 正式封面只使用 PNG 或 JPEG；`requirements.require_raster_cover` 必须保持为 `true`，扩展名伪装也会阻断发布。
- 正文可重排，不锁死字号和主题颜色；复杂宽表可用清晰图片并提供准确替代文本。
- EPUBCheck 通过只能证明包合规，不能替代来源到正文的内容保真审计。

交付记录应披露底本、辅助来源、排除项、校验数字、人工验收范围、已知限制、成品大小和 SHA-256。书内整理说明默认放在简介 metadata.description 的一段文字中，不增加独立目录项。
