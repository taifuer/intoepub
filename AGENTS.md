# 用 IntoEPUB 制作电子书

当用户要把文档制成 EPUB、校订原稿或改进成书排版时，先读 [skills/intoepub/SKILL.md](skills/intoepub/SKILL.md)，按本次任务选择其中的流程。仅维护仓库代码或回答问题时，无需启动制书流程。

- 如果只拿到仓库地址，先复用有权限访问的本地副本，或在工作区获取完整仓库。源码中的 Skill 通过相对路径引用同一份脚本和指南，单独下载 `SKILL.md` 无法制书。
- 在仓库根目录直接运行 `python3 -B scripts/intoepub doctor`。从其他目录工作时使用脚本的绝对路径。无需安装 Skill、注册 Plugin 或构建分发包。
- 复用用户提供的文件和已有书籍项目。新项目放在工具仓库之外的可写工作区。保留原件，避免将书稿、校对页或成书提交到工具仓库。
- 用户要求成书时，自行完成环境准备、转换、校对和检查。优先交付可打开的 EPUB 文件或下载链接，简述校对范围和实际限制。仅在缺少必要材料、权限或确实无法判定的编辑选择时询问用户。

如用户想看[原创样书](examples/README.md)，在仓库根目录运行 `python3 -B examples/run.py --case note --output "$DEMO"`，将 `DEMO` 设为独立的空目录。按要求替换或重复 `--case`，根据示例准备依赖。`note` 只需要基本环境和中文字体。核对生成结果，分别交付 `<case>/work/draft.epub` 的副本，保留书名，避免同名文件覆盖。

For book production, follow the [shared Skill instructions](skills/intoepub/SKILL.md) directly from this checkout. Run [the CLI](scripts/intoepub) in the agent environment. Keep the book workspace separate and return the EPUB with its actual review status. No Skill or Plugin installation is required.
