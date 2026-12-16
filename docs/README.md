# IntoEPUB 使用文档

[项目首页](../README.md) · [English](README.en.md)

Agent 可从 [AGENTS.md](../AGENTS.md) 进入[制书流程](../skills/intoepub/SKILL.md)，直接使用仓库中的工具。

## 文档转换

- [转换示例](examples.md) 对比 TXT、DOCX、文字 PDF 与扫描 PDF 的处理结果。
- [输入与校订](source-adapters.md) 介绍环境配置、命令行用法、文字提取、OCR 和原稿对照。
- [排版规范](typography.md) 说明封面、标题、段落、引文、注释和图表的处理方式。
- [制作与验收](precision-epub-workflow.md) 说明底本选择、校对范围、阅读器验收与交付条件。

## 复杂文档

- [图文课件](slide-books.md) 说明幻灯片、逐页讲稿与时间轴的对应关系。
- [自定义适配器](custom-adapters.md) 适用于多版本合并及需要专门解析的文档。
- [书籍数据模型](book-schema.md) 定义 `book.json` 的字段与约束。

## 独立 Skill

从 [GitHub Releases](https://github.com/taifuer/intoepub/releases/latest) 下载 `intoepub-skill-<版本>.zip` 和 `SHA256SUMS`。将两份文件放在同一目录，在该目录中运行 `sha256sum --check SHA256SUMS` 校验安装包。

将压缩包内的 `intoepub/` 完整解压到 Agent 的技能目录。按[环境说明](source-adapters.md)准备依赖，在解压后的 `intoepub/` 目录中运行 `python3 -B scripts/intoepub doctor` 检查运行环境。原稿、校对记录与成书应存放在独立的工作目录。

如需从源码构建，在仓库根目录运行以下命令。构建脚本先运行回归测试，再根据 [VERSION](../VERSION) 生成安装包。

```sh
python3 scripts/build_dist.py
(cd dist && sha256sum --check SHA256SUMS)
```
