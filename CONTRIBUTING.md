# 多人协作与维护指南

欢迎参与 **无限恐怖规则（HTW / 豚规）** 的日常勘误、整理与版本维护！

本仓库采用 **「CHM 工具链驱动编译 + UTF-8 Markdown 派生视图审查」** 的协作模式：

- `CHM源码/` 包含近 5,000 个 GBK 编码的 WinCHM HTML 文件，不纳入 Git 追踪（避免仓库膨胀与 GitHub 网页乱码）。
- `HTW规则书/` 由 `tools/decompile_chm.py` 从编译后的 CHM 自动逆向生成，提供纯净的 UTF-8 Markdown 文本，便于 PR 逐行 Diff 审阅。
- **重要原则**：请勿直接手工修改 `HTW规则书/` 下的 `.md` 文件作为最终改动，否则下次执行 `--sync-md` 时会被覆盖。所有正式改动都应登记至 `待更新队列.md` 或通过 `tools/chm_tool.py` 写入 `CHM源码/` 后编译同步。

---

## 协作方式一：轻量登记勘误 / 新资源（无需本地编译）

适合日常发现错别字、规则勘误、数值微调，或在非 Windows 环境下参与协作：

1. Fork 本仓库并创建新分支（例如 `fix/mingxuan-errata`）。
2. 在 [`待更新队列.md`](./待更新队列.md) 的「待合入条目」下按统一模板追加条目，标明 `[待合入]`、精确的 **CHM 路径**、**原文**与**修改后文本**。
3. 提交 Pull Request，等待维护者审阅合入，攒够一批后统一编译发版。

> 也可以直接在 GitHub Issues 中反馈问题，由维护者整理进 `待更新队列.md`。

---

## 协作方式二：维护者批量合入与编译发版（Windows）

适合执行批量合入、修正页面内容并重新生成 CHM 与 Markdown 知识库：

### 1. 同步最新主分支并解包源码

```powershell
git checkout main
git pull origin main

# 从当前最新 CHM 解包生成本地 CHM源码/
python tools/chm_tool.py unpack "releases/无限恐怖规则HTW2.12.5.chm"
```

### 2. 执行修改

- **单条修改**：使用 `tools/chm_tool.py` 的 `replace` / `append` / `add` / `move` 命令。
- **批量合入**：可直接导入 `tools/chm_tool.py` 中的 `CHMWorkspace` 与 `parse_path` 编写临时脚本（脚本勿提交到仓库），按 `待更新队列.md` 批量改写并补录更新纪要。

### 3. 体检、编译并同步重建 Markdown 知识库

```powershell
# 源码完整性体检
python tools/chm_tool.py check

# 编译当前版本（原地更新）并同步重建 HTW规则书/
python tools/chm_tool.py build -o "releases/无限恐怖规则HTW2.12.5.chm" --sync-md
```

如果是**发布新版本号**（例如从 `2.12.5` 升至 `2.12.6`）：

1. 先将旧版 `releases/无限恐怖规则HTW2.12.5.chm` 移入 `releases/history/`。
2. 执行编译输出新版：
   ```powershell
   python tools/chm_tool.py build -o "releases/无限恐怖规则HTW2.12.6.chm" --sync-md
   ```
3. 手动生成跨版本变更对比（可选，如覆盖编译已自动生成可跳过）：
   ```powershell
   python tools/decompile_chm.py "releases/无限恐怖规则HTW2.12.6.chm" -o "HTW规则书" --old-chm "releases/history/无限恐怖规则HTW2.12.5.chm"
   ```
4. 更新 `README.md` 中的当前版本号与历史版本表格。

### 4. 更新队列状态并提交 PR

1. 将 `待更新队列.md` 中本次已合入的条目标记为 `[已合入 vX.X.X]` 并移入「已合入归档」。
2. 使用 `git diff HTW规则书/` 检查本次改动的 Markdown 差异，确认无意外污染。
3. 提交变更并推送发起 Pull Request：
   ```powershell
   git checkout -b release/v2.12.6
   git add HTW规则书/ releases/ 待更新队列.md README.md
   git commit -m "chore(release): 合入批量勘误并发布 HTW 2.12.6"
   git push -u origin release/v2.12.6
   ```

---

## 避免二进制冲突的约定

由于 `.chm` 是二进制文件无法自动合并，多人同时维护时建议遵循以下约定：

1. **勘误走队列**：零散改动优先提 PR 到 `待更新队列.md`（纯文本，几乎不会冲突）。
2. **发版锁顺序**：需要编译更新 `releases/*.chm` 前，先在协作者群或 Issue 中同步，基于最新 `main` 拉分支编译并尽快合并。
3. **不提交无关文件**：请勿将个人草稿 `.txt` / `.docx`、`CHM源码/`、`backups/` 或临时批量脚本提交到仓库。
