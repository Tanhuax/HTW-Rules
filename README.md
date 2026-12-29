# 无限恐怖规则（HTW / 豚规）规则书与协作维护仓库

本仓库托管 **无限恐怖规则（HTW / 豚规）** 的结构化 UTF-8 Markdown 规则知识库、CHM 自动化维护/编译工具链，以及 2.0 至今的正式版 CHM 归档，便于玩家在线查阅、AI 辅助检索以及多人协作勘误发版。

- **当前最新版本**：`HTW 2.12.5`（[下载最新 CHM](./releases/无限恐怖规则HTW2.12.5.chm)）
- **在线总目录**：[`HTW规则书/_INDEX.md`](./HTW规则书/_INDEX.md)
- **全书词条速查表**：[`HTW规则书/_CATALOG.tsv`](./HTW规则书/_CATALOG.tsv)（6,200+ 独立词条，含分类路径、支线价格与精确行号）
- **最近一次变更对比**：[`HTW规则书/_CHANGELOG.md`](./HTW规则书/_CHANGELOG.md)
- **多人待更新队列**：[`待更新队列.md`](./待更新队列.md)

---

## 目录结构

```text
HTW-Rules/
├── README.md                              # 仓库总览与使用指南
├── CONTRIBUTING.md                        # 多人协作、勘误登记与发版规范
├── 待更新队列.md                            # 暂存待合入的勘误、数值调整与新资源
├── HTW规则书/                              # UTF-8 Markdown 规则知识库（由 CHM 自动逆向编译）
│   ├── _INDEX.md                          # 全书目录树索引
│   ├── _CATALOG.tsv                       # 全书词条速查表
│   ├── _CHANGELOG.md                      # 新旧版本差异对比报告
│   ├── 01_基础规则/
│   ├── 02_血统之书/
│   ├── 03_功法运转/
│   ├── 04_超凡技能/
│   ├── 05_物品栏目/
│   └── 06_未完成资源（暂不开放）/
├── tools/                                 # 维护与编译工具链
│   ├── chm_tool.py                        # CHM 解包、增量编辑、体检、编译一体化工具
│   ├── decompile_chm.py                   # CHM → Markdown 知识库逆向编译与版本对比工具
│   ├── requirements.txt                   # Python 依赖（仅 decompile_chm.py 需要）
│   └── hhw/                               # 便携 Microsoft HTML Help 编译组件（hhc/hha/itcc）
├── releases/                              # 正式版 CHM 归档（2.0 ~ 最新版）
│   ├── 无限恐怖规则HTW2.12.5.chm           # 当前最新版
│   └── history/                           # 2.0 ~ 2.12.3 历史正式版
├── CHM源码/                                # (gitignored) 本地维护源码，由 unpack 命令生成
└── backups/                               # (gitignored) 本地编译自动生成的旧版备份
```

---

## 正式版 CHM 归档

| 版本 | 文件 | 说明 |
| --- | --- | --- |
| **HTW 2.12.5（最新）** | [`releases/无限恐怖规则HTW2.12.5.chm`](./releases/无限恐怖规则HTW2.12.5.chm) | 当前维护版本 |
| HTW 2.12.3 | [`releases/history/无限恐怖规则HTW2.12.3.chm`](./releases/history/无限恐怖规则HTW2.12.3.chm) | 历史正式版 |
| HTW 2.11.2 | [`releases/history/无限恐怖规则HTW2.11.2.chm`](./releases/history/无限恐怖规则HTW2.11.2.chm) | 历史正式版 |
| HTW 2.5 | [`releases/history/无限恐怖规则HTW2.5.chm`](./releases/history/无限恐怖规则HTW2.5.chm) | 历史正式版 |
| HTW 2.4 | [`releases/history/无限恐怖规则HTW2.4.chm`](./releases/history/无限恐怖规则HTW2.4.chm) | 历史正式版 |
| HTW 2.3 | [`releases/history/无限恐怖规则HTW2.3三周年特别版.chm`](./releases/history/无限恐怖规则HTW2.3三周年特别版.chm) | 三周年特别版 |
| HTW 2.2 | [`releases/history/无限恐怖规则HTW2.2.chm`](./releases/history/无限恐怖规则HTW2.2.chm) | 历史正式版 |
| HTW 2.1 | [`releases/history/无限恐怖规则HTW2.1.chm`](./releases/history/无限恐怖规则HTW2.1.chm) | 历史正式版 |
| HTW 2.0 | [`releases/history/无限恐怖规则HTW2.0.chm`](./releases/history/无限恐怖规则HTW2.0.chm) | 历史正式版 |

---

## 快速检索规则书

clone 本仓库后，推荐使用 `ripgrep` (`rg`) 检索 `HTW规则书/`：

```powershell
# 1. 按词条名秒级定位（返回板块、分类路径、支线价格与精确 文件:行号）
rg "明玄剑诀" HTW规则书/_CATALOG.tsv

# 2. 全文关键词搜索
rg "不可避免" HTW规则书/
```

---

## 维护工具快速上手（Windows）

### 环境要求

- **操作系统**：Windows（解包与编译依赖系统自带的 `hh.exe` 与 `tools/hhw/hhc.exe`）
- **Python**：Python 3.9+
- 安装逆向编译依赖（仅 `decompile_chm.py` 需要）：

```powershell
pip install -r tools/requirements.txt
```

### 常用维护命令

```powershell
# 1. 从最新 CHM 解包生成本地维护源码目录 CHM源码/（不入库，按需生成）
python tools/chm_tool.py unpack "releases/无限恐怖规则HTW2.12.5.chm"

# 2. 检索目录节点路径与对应文件名
python tools/chm_tool.py find "明玄剑诀"

# 3. 精准修改已有页面文本
python tools/chm_tool.py replace --path "功法运转 > 武学本质 > 剑修 > 明玄剑诀" --old "旧文本" --new "新文本"

# 4. 追加正文 / 新增页面 / 移动子树
python tools/chm_tool.py append --path "A > B > C" --text "新增说明"
python tools/chm_tool.py add --path "物品栏目 > 饰品 > 科技本质 > D级饰品" --title "示例物品" --file "draft.txt" --strip-first-line
python tools/chm_tool.py move --src-path "旧路径" --dst-parent "新父路径"

# 5. 全量体检（检查悬空链接、非 GBK 文件名、目录树完整性）
python tools/chm_tool.py check

# 6. 一键增量编译 CHM（含中文全文搜索索引 $FIftiMain）并同步重建 HTW规则书/
python tools/chm_tool.py build -o "releases/无限恐怖规则HTW2.12.5.chm" --sync-md
```

完整多人协作规范、PR 提交流程与新版本发布步骤请参阅 [`CONTRIBUTING.md`](./CONTRIBUTING.md)。
