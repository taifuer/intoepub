# IntoEPUB · 集页成书

**Turn the page. Into EPUB.**

[English](README.en.md) · [六个转换示例](examples/README.md) · [制作规范](docs/制作说明.md)

把 PDF、扫描件、Word 文档或纯文本交给 AI Agent，拿到一本能调字号、按章节跳转的 EPUB 电子书。

## 把这句话和原稿一起发给 Agent

> 请用 https://github.com/taifuer/intoepub 把附件制成 EPUB。按仓库里的 AGENTS.md 操作，保留原书名和署名，整理封面、目录和段落，核对文字后直接把 EPUB 发给我。

如果 Agent 已经打开这个仓库，只需说 **“把这份文档做成 EPUB。”** 有偏好时再补一句，比如“我用微信读书，访谈和正文请分开排”或“这是扫描件，请重点核对人名、年份和脚注”。

Agent 需要能读取原稿和仓库、运行本地程序并交付文件。私有仓库需要相应的访问权限。具备这些条件时，你无需安装 Skill、Plugin 或手动运行命令。

## 成书后有什么变化

《纸船》的原稿把一句话折成了两行，空行后才是下一段。

```text
第一章 折痕
把一张纸对折，
沿着旧痕轻轻压平。

雨停了，纸船出发。
```

转换后，**第一章 折痕** 成为目录入口。正文保留两段，行宽由阅读器决定。

> 把一张纸对折，沿着旧痕轻轻压平。
>
> 雨停了，纸船出发。

还可以看[扫描 PDF 和文字 PDF 的对照](examples/README.md#pdf)，以及 [Word 中的标题、强调和表格](examples/README.md#word)。想先试读，可以让 Agent 生成其中一本原创样书。

## 可以交给 Agent 处理的细节

| 原稿 | 处理重点 |
| --- | --- |
| 文字 PDF、混合 PDF | 逐页判断文字层，核对多栏顺序、页眉页脚和跨页续段 |
| 扫描 PDF、页面图片 | 识别文字，对照原页复核标点、数字、注号和图表 |
| Word DOCX | 保留标题层级、自然段、粗斜体和简单表格。复杂编号、插图和脚注需要另行处理 |
| TXT | 检查编码，按文体处理正文、访谈、诗行和台词 |

交付时，Agent 会说明实际校对范围和未验证的项目。若尚未在目标阅读器中验收，会标明草稿或候选状态。原稿、校对记录和中间文件留在独立的书籍工作区。

## 其他用法

- **经常制作电子书**　可选装 [Skill 或 Plugin](docs/distribution.md)，之后用 `$intoepub` 调用。
- **自己运行工具**　查看[命令行与输入配置](docs/source-adapters.md)、[排版规范](docs/typography.md)和[图文课件指南](docs/slide-books.md)。
- **接入 Agent**　从 [AGENTS.md](AGENTS.md) 进入，仓库和安装包共用[制作流程](skills/intoepub/SKILL.md)。

工具、文档和原创示例采用 [MIT 许可](LICENSE)。外部软件、字体和原稿各自遵循原有授权。
