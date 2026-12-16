# 同一条河，六种原稿

[返回首页](../README.md) · [English](#english)

示例中的文字和表格均为本项目原创，采用[项目许可](../LICENSE)。报告和短书各有一份文字 PDF 和一份模拟扫描 PDF，方便对照同一份原稿经不同流程转换后的结果。模拟扫描件只含图像，没有隐藏文字层，适合测试清晰印刷页的 OCR。旧书常见的歪斜、磨损和污渍需要另外验证。

| 示例 | 原稿 | 重点检查 |
| --- | --- | --- |
| `note` | 《纸船》中文 TXT | 同一句的两行合并，空行后另起一段 |
| `report` | River Survey 文字 PDF | 无章号的报告标题、两段正文 |
| `scan-report` | River Survey 模拟扫描 PDF | OCR 后的断句和分段能否与 `report` 对齐 |
| `book` | The Last Ferry 文字 PDF | 两章目录，每章一段正文 |
| `scan` | The Last Ferry 模拟扫描 PDF | 对照 `book` 核对章名、拼写和标点 |
| `word` | 《渡口手记》Word DOCX | 两章一节、相邻自然段、粗斜体和表头 |

## 运行示例

在仓库根目录激活 Python 3.10 或更高版本的虚拟环境。运行全部示例需要 Poppler、Tesseract 及其英语识别数据、DejaVu Sans 和中文字体。在 Debian 或 Ubuntu 上可安装 `poppler-utils tesseract-ocr tesseract-ocr-eng fonts-dejavu-core fonts-wqy-zenhei fontconfig`。

```sh
python3 -m pip install -r examples/requirements.txt
demo=$(mktemp -d)
python3 examples/run.py --output "$demo"
echo "$demo"
```

只看 Word 时，在脚本命令末尾加 `--case word`。对比短书的两个版本时，加 `--case book --case scan`。每次运行请使用新的空目录。脚本在本地生成原稿、草稿、缓存与校对页。

## 对照原稿

在输出目录中找到对应示例，打开 `work/draft.epub` 和 `work/proof/index.html`。先从原页核对标题和换行，再看右侧的重排段落。打开 `config/edits.json` 可以看到合段、分段及文字更正的依据。

脚本用已知原稿逐行核对 PDF 提取结果，记录 OCR 差异，再检查重建后的标题和段落。识别结果可能随引擎和字体变化。遇到行数不匹配时，脚本会停止比对。即使文字完全一致，草稿也会保留人工复核任务。

## English

[English home](../README.en.md)

All text and tables are original and covered by the [project license](../LICENSE). Compare a report (`report`, `scan-report`) or a short book (`book`, `scan`) in native and image-only PDF form. The simulated scans reproduce clean printed pages. Try `word` for DOCX headings, emphasis and table headers, or `note` for Chinese plain text.

Activate a Python 3.10+ virtual environment in the repository root. Install Poppler, Tesseract with English language data, DejaVu Sans and a Chinese font. To compare the two book versions, run the following commands. Omit both `--case` options to generate all six examples.

```sh
python3 -m pip install -r examples/requirements.txt
demo=$(mktemp -d)
python3 examples/run.py --case book --case scan --output "$demo"
echo "$demo"
```

Open `<case>/work/draft.epub` and `<case>/work/proof/index.html` under the printed directory. The generator checks PDF text and paragraph boundaries against the original strings, logs OCR corrections in `<case>/config/edits.json` and stops if line counts differ. Page reviews stay open for human inspection.
