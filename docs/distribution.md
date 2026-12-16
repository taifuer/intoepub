# 构建与安装 Skill 和 Plugin

直接使用仓库制书时，Agent 可以读取 `skills/intoepub/SKILL.md` 并运行 `scripts/intoepub`，无需构建或安装。经常在其他项目中调用时，可以把同一套流程安装为 Skill 或 Plugin。

## 从源码构建

在源码根目录安装[输入适配所需依赖](source-adapters.md)，再运行以下命令。构建包含回归测试，第一次使用时建议先运行 `python3 scripts/intoepub doctor`。

```bash
python3 scripts/build_dist.py
cd dist
sha256sum --check SHA256SUMS
```

版本取自 `VERSION`，与 Plugin 清单保持一致。构建器按文件清单收录运行脚本、说明、空白模板和 MIT 许可证，并将 Skill 中的相对链接改写为安装包内的路径。两个 ZIP 均以 `intoepub/` 为根，分别解压。构建报告 `build-report.json` 包含本地环境路径，仅在本机保留。发布附件只需两个 ZIP 和 `SHA256SUMS`。

## Skill

将 `intoepub-skill-<版本>.zip` 中的 `intoepub/` 完整解压到 Agent 的技能目录。以下首次安装示例使用用户目录，已有同名目录时停止。

```bash
# 在仓库根目录执行
version=$(cat VERSION)
mkdir -p ~/.agents/skills
test ! -e ~/.agents/skills/intoepub && \
  unzip "dist/intoepub-skill-$version.zip" -d ~/.agents/skills
python3 ~/.agents/skills/intoepub/scripts/intoepub doctor
```

解压目录中应能看到 `SKILL.md`、`agents/`、`scripts/`、`references/`、`templates/` 和 `requirements.txt`。在运行 Agent 的 Python 环境安装依赖。用 `$intoepub` 请求转换并说明输入文件和输出位置。

## Plugin

将 `intoepub-plugin-<版本>.zip` 解压到独立目录，保留 `.codex-plugin/plugin.json` 与 `skills/intoepub/` 的相对位置。通过支持该清单格式的客户端注册解压后的目录。Plugin 已包含完整 Skill，两者任选一个即可。源码中的 `plugin/` 仅提供构建清单。

## 数据边界

所有原稿、书籍配置、图像、校对记录与 EPUB 都放在独立的书籍工作区。工具可以从只读安装目录运行。浏览器预览与对照页可能包含完整原文，请留在本机。工具包通过测试后，每本书仍需单独运行 EPUBCheck，并在目标阅读器中验收。
