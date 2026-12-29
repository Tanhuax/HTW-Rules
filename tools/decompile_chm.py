#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTW CHM 逆向编译工具 (CHM -> 结构化聚合 Markdown + 双层检索索引 + 版本对比)

用法示例：
  # 直接从 CHM 编译到 HTW规则书/（自动调用系统 hh.exe 解包并清理临时文件）
  python tools/decompile_chm.py "无限恐怖规则HTW2.12.3.chm" -o "HTW规则书"

  # 同时与旧版 CHM（或已解包目录）对比，生成版本变更报告
  python tools/decompile_chm.py "无限恐怖规则HTW2.12.3.chm" -o "HTW规则书" --old-dir "HTW压缩包_旧2.11.2"
"""

from __future__ import annotations

import argparse
import hashlib
import html
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from bs4 import BeautifulSoup, Comment, NavigableString, Tag

# ---------------------------------------------------------------------------
# 常量与正则规则
# ---------------------------------------------------------------------------

LINK_TOKEN_RE = re.compile(r"\x00LINK:([^\x00]*)\x00([^\x00]*)\x00")

# Word 导出 HTML 常在两个中文字符间的 </FONT> <FONT> 处插入换行缩进空白，需消除
CJK_SPACE_RE = re.compile(
    r"(?<=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef“”‘’—…])\s+"
    r"(?=[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef“”‘’—…])"
)

# Windows 非法路径字符替换映射（保留可读性）
FILENAME_TRANS = str.maketrans({
    "/": "·",
    "\\": "、",
    ":": "：",
    "*": "×",
    "?": "？",
    '"': "”",
    "<": "《",
    ">": "》",
    "|": "｜",
})

# 页内多词条识别：样式1「名称：A+4000」
INLINE_TITLE_PRICE_RE = re.compile(
    r"^([^\s：:\n][^\n：:]{0,28}?)\s*[：:]\s*"
    r"((?:无支线\s*\+\s*\d+|[DCBAS]{1,5}\s*\+\s*\d+|\d+\s*积分|[DCBAS]{1,4}级支线)(?:\s*[/／、，,]\s*[^\n]{1,25})?)$"
)

# 页内多词条识别：价格行「价格：A+4000」
PRICE_LINE_RE = re.compile(
    r"^(?:价格|兑换价格|购买价格|支线价格|费用)\s*[：:]\s*(.+)$"
)

# 不应作为独立词条标题的前缀词
NON_ENTRY_PREFIX_RE = re.compile(
    r"^(?:——|--|—|-|•|·|\*|\d+[.、)）:：点级层]|"
    r"价格|兑换价格|购买价格|支线价格|费用|支线|"
    r"前提|使用前提|学习前提|习得前提|兑换前提|购买前提|强化前提|前置|"
    r"要求[：:]|使用要求|学习要求|习得要求|兑换要求|购买要求|强化要求|需求[：:]|"
    r"强化等级|部位|特性|本质|类型|种类|重量|体积|射程|弹药|装填|耐久|材质|材料|主材料|魔药的主材料|辅助材料|"
    r"常态威能|随意威能|遭遇威能|每日威能|特殊威能|主动威能|被动威能|附魔威能|核心威能|维持[：:]|启动[：:]|"
    r"上品|极品|仙品|下品|中品|完美|"
    r"消化[：:]|扮演[：:]|扮演守则[：:]|仪式[：:]|熟练度\d+|"
    r"注[：:]|备注[：:]|说明[：:]|效果[：:]|条件[：:]|限制[：:]|施法|炼丹时间|支付|"
    r"[A-Za-z]\s*为|"
    r"(?:若|如果|当你|你可以|你获得|你拥有|你的|你每|上述|持续|服用|每轮|每刹那|每次|"
    r"本(?:威能|法术|功法|技能|物品|效果|血统|丹药|装备|武器|防具|载具|次|轮|刹那)|"
    r"此(?:威能|法术|功法|技能|物品|效果|丹药|外|时|前|后)|"
    r"该(?:威能|法术|功法|技能|物品|效果|模块|生物|武器|防具|装备|丹药)|"
    r"在(?:这|本|此|使用|进行|战斗|攻击|移动|计算)))"
)

# 行内包含这些特征时也绝非词条标题（如「吟唱获得1次提升鉴定」「天魔功强化等级6：...」）
NON_ENTRY_CONTENT_RE = re.compile(
    r"(?:获得\d+次提升|提升鉴定|强化等级\d+\s*[：:]|无法叠加|持续\d+)"
)

GRADE_BUCKET_RE = re.compile(
    r"^(?:无支线|[DCBAS](?:-[DCBAS]+)?级.*|[DCBAS]{1,4}支线.*|"
    r"通用.*|基础.*|其他.*|附魔.*|词条.*|列表.*)$"
)

BLOCK_TAGS = {
    "p", "div", "h1", "h2", "h3", "h4", "h5", "h6",
    "ul", "ol", "li", "blockquote", "pre", "hr", "section", "article",
}


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class SubEntry:
    name: str
    price: str
    rel_line_offset: int  # 在处理后段落中的行偏移


@dataclass
class HHCNode:
    title: str
    local: str = ""
    depth: int = 1
    children: List["HHCNode"] = field(default_factory=list)
    parent: Optional["HHCNode"] = None

    # 解析后填充
    body_md: str = ""
    own_price: str = ""
    sub_entries: List[SubEntry] = field(default_factory=list)
    own_lines: int = 0
    total_lines: int = 0

    # 输出定位（用于超链接重写与索引生成）
    target_md_rel: str = ""   # 相对于输出根目录的 .md 路径（POSIX 斜杠）
    target_anchor: str = ""   # Markdown 标题锚点
    target_line: int = 1      # 该节点在目标 .md 中的起始行号

    @property
    def path_titles(self) -> List[str]:
        cur: Optional[HHCNode] = self
        res: List[str] = []
        while cur and cur.depth > 0:
            res.append(cur.title)
            cur = cur.parent
        res.reverse()
        return res


@dataclass
class CatalogItem:
    name: str
    top_section: str
    category_path: str
    price: str
    md_rel_path: str
    line_no: int


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def sanitize_filename(name: str) -> str:
    s = name.translate(FILENAME_TRANS).strip()
    s = re.sub(r"\s+", " ", s).rstrip(". ")
    return s or "未命名"


def make_anchor(heading_text: str) -> str:
    """生成 GitHub / VS Code / Obsidian 兼容的 Markdown 标题锚点。"""
    s = heading_text.strip().lower()
    # 移除常见标点（保留连字符、下划线、中日韩文字、字母数字、空格）
    s = re.sub(r"[^\w\u4e00-\u9fff\s-]", "", s)
    s = re.sub(r"\s+", "-", s).strip("-")
    return s


def extract_chm(chm_path: pathlib.Path, out_dir: pathlib.Path) -> None:
    """使用 Windows 自带 hh.exe 同步解包 CHM。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    hh_exe = shutil.which("hh.exe") or r"C:\Windows\hh.exe"
    if not pathlib.Path(hh_exe).exists():
        raise RuntimeError("未找到 Windows hh.exe，无法直接解包 CHM，请使用 --extracted-dir 指定已解包目录。")
    subprocess.run(
        [hh_exe, "-decompile", str(out_dir), str(chm_path)],
        check=False,
    )
    if not list(out_dir.glob("*.hhc")) and not list(out_dir.glob("*.htm*")):
        raise RuntimeError(f"hh.exe 解包失败，输出目录为空：{out_dir}")


def decode_chm_bytes(raw: bytes) -> str:
    for enc in ("gb18030", "utf-8", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gb18030", errors="replace")


# ---------------------------------------------------------------------------
# 第一步：解析 .hhc 目录树
# ---------------------------------------------------------------------------

def parse_hhc(hhc_path: pathlib.Path) -> HHCNode:
    txt = decode_chm_bytes(hhc_path.read_bytes())
    pat = re.compile(
        r'(</?UL>|<LI>|<param\s+name="(Name|Local)"\s+value="([^"]*)")',
        re.IGNORECASE,
    )
    root = HHCNode(title="ROOT", depth=0)
    stack: List[HHCNode] = [root]
    cur_node: Optional[HHCNode] = None

    for m in pat.finditer(txt):
        tok = m.group(1)
        tl = tok.lower()
        if tl == "<ul>":
            if cur_node is not None:
                stack.append(cur_node)
                cur_node = None
        elif tl == "</ul>":
            cur_node = None
            if len(stack) > 1:
                stack.pop()
        elif tl == "<li>":
            parent = stack[-1]
            cur_node = HHCNode(title="", local="", depth=len(stack), parent=parent)
            parent.children.append(cur_node)
        else:
            if cur_node is not None:
                k = m.group(2).lower()
                v = html.unescape(m.group(3)).strip()
                if k == "name":
                    cur_node.title = v
                elif k == "local":
                    cur_node.local = urllib.parse.unquote(v)

    return root


# ---------------------------------------------------------------------------
# 第二步：HTML -> 纯净 Markdown 转换（保留表格、粗体与内部链接占位符）
# ---------------------------------------------------------------------------

def clean_inline_text(s: str) -> str:
    s = s.replace("\xa0", " ").replace("\u3000", " ")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = re.sub(r" {2,}", " ", s)
    s = CJK_SPACE_RE.sub("", s)
    return s


def render_table_md(table_tag: Tag) -> str:
    rows_data: List[List[str]] = []
    for tr in table_tag.find_all("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if not cells:
            continue
        row: List[str] = []
        for cell in cells:
            cell_md = normalize_md_block(dom_to_md(cell, in_table=True))
            cell_md = re.sub(r"\n+", "<br>", cell_md)
            cell_md = cell_md.replace("|", "\\|")
            row.append(cell_md)
        if any(row):
            rows_data.append(row)

    if not rows_data:
        return ""

    col_count = max(len(r) for r in rows_data)
    norm_rows = [r + [""] * (col_count - len(r)) for r in rows_data]

    lines = [
        "| " + " | ".join(norm_rows[0]) + " |",
        "| " + " | ".join(["---"] * col_count) + " |",
    ]
    for r in norm_rows[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n\n" + "\n".join(lines) + "\n\n"


def dom_to_md(node: Tag, in_table: bool = False) -> str:
    parts: List[str] = []

    for child in node.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            txt = str(child)
            txt = txt.replace("\xa0", " ")
            txt = re.sub(r"[\r\n\t]+", " ", txt)
            parts.append(txt)
            continue
        if not isinstance(child, Tag):
            continue

        tag_name = child.name.lower() if child.name else ""
        if tag_name in ("script", "style", "xml", "head", "meta", "link", "title"):
            continue
        if ":" in tag_name:
            # Word 导出的 <o:p> 等命名空间标签可能包裹真实正文，保留子节点仅去外层标签；
            # 跳过纯 Office 元数据标签（如 w:worddocument、o:smarttagtype 等）
            if tag_name in ("o:p", "st1:chsdate", "st1:chmetcnv", "st1:place", "st1:personname"):
                parts.append(dom_to_md(child, in_table=in_table))
            continue

        cid = (child.get("id") or "").lower()
        if cid in (
            "winchm_template_top",
            "winchm_template_navigation",
            "winchm_template_footer",
            "winchm_template_button",
        ):
            continue

        if tag_name == "br":
            parts.append("\n")
        elif tag_name == "hr":
            parts.append("\n\n---\n\n")
        elif tag_name == "table" and not in_table:
            parts.append(render_table_md(child))
        elif tag_name in ("strong", "b"):
            inner = dom_to_md(child, in_table=in_table)
            # 若内部含换行，逐行加粗非空内容
            if "\n" in inner:
                bold_lines = []
                for ln in inner.split("\n"):
                    ls = ln.strip()
                    bold_lines.append(f"**{ls}**" if ls else "")
                parts.append("\n".join(bold_lines))
            else:
                ls = inner.strip()
                if ls:
                    lead = " " if inner.startswith(" ") else ""
                    trail = " " if inner.endswith(" ") else ""
                    parts.append(f"{lead}**{ls}**{trail}")
                else:
                    parts.append(inner)
        elif tag_name == "a":
            href = (child.get("href") or "").strip()
            inner = dom_to_md(child, in_table=in_table).strip()
            if not inner:
                continue
            if href.lower().startswith(("http://", "https://", "mailto:")):
                parts.append(f"[{inner}]({href})")
            elif href and not href.lower().startswith("javascript:"):
                parts.append(f"\x00LINK:{href}\x00{inner}\x00")
            else:
                parts.append(inner)
        elif tag_name == "li":
            inner = dom_to_md(child, in_table=in_table).strip()
            if inner:
                parts.append(f"\n- {inner}\n")
        elif tag_name in ("h1", "h2", "h3", "h4", "h5", "h6"):
            inner = dom_to_md(child, in_table=in_table).strip()
            inner_clean = re.sub(r"^\*\*(.*)\*\*$", r"\1", inner).strip()
            if inner_clean:
                parts.append(f"\n\n**{inner_clean}**\n")
        elif tag_name in BLOCK_TAGS:
            inner = dom_to_md(child, in_table=in_table)
            if in_table:
                parts.append(inner.strip() + "\n")
            else:
                parts.append("\n\n" + inner.strip() + "\n\n")
        else:
            # span, font, u, i, em 等内联容器
            parts.append(dom_to_md(child, in_table=in_table))

    raw_out = "".join(parts)
    # 合并相邻粗体 **A****B** -> **AB**
    raw_out = raw_out.replace("****", "")
    return raw_out


def normalize_md_block(raw_md: str) -> str:
    out_lines: List[str] = []
    for ln in raw_md.split("\n"):
        if ln.startswith("| ") and ln.endswith(" |"):
            out_lines.append(ln)
            continue
        ln = re.sub(r"[ \t]{2,}", " ", ln).strip()
        ln = CJK_SPACE_RE.sub("", ln)
        out_lines.append(ln)

    res = "\n".join(out_lines)
    res = re.sub(r"\n{3,}", "\n\n", res).strip()
    return res


def html_file_to_md(htm_path: pathlib.Path, node_title: str) -> str:
    raw_html = decode_chm_bytes(htm_path.read_bytes())
    # 移除 Word 条件注释与 XML 命名空间声明
    raw_html = re.sub(r"<!--\[if[^\]]*\]>.*?<!\[endif\]-->", "", raw_html, flags=re.S | re.I)
    raw_html = re.sub(r"<\??xml[^>]*>", "", raw_html, flags=re.I)
    soup = BeautifulSoup(raw_html, "lxml")

    container = soup.find(id="winchm_template_content")
    if container is None:
        container = soup.body or soup

    md = normalize_md_block(dom_to_md(container))
    if not md:
        return ""

    # 去除正文首行与节点标题完全重复的冗余行（如 <STRONG>A级</STRONG>）
    lines = md.split("\n")
    first = lines[0].strip()
    first_unbold = re.sub(r"^\*\*(.+)\*\*$", r"\1", first).strip()
    norm_title = re.sub(r"\s+", "", node_title)
    norm_first = re.sub(r"\s+", "", first_unbold)
    if norm_first and norm_first == norm_title:
        lines = lines[1:]
        while lines and not lines[0].strip():
            lines.pop(0)

    return "\n".join(lines).strip()


# ---------------------------------------------------------------------------
# 第三步：页内词条提取与子标题提升
# ---------------------------------------------------------------------------

def clean_plain_line(line: str) -> str:
    """移除粗体和链接占位符以做纯文本规则识别。"""
    s = LINK_TOKEN_RE.sub(r"\2", line)
    s = s.replace("**", "").strip()
    return s


def extract_single_node_price(lines: List[str], node_title: str) -> str:
    """从单资源叶子页提取价格/支线信息。"""
    m_title = INLINE_TITLE_PRICE_RE.match(node_title)
    if m_title:
        return m_title.group(2).strip()
    for ln in lines[:12]:
        plain = clean_plain_line(ln)
        m = PRICE_LINE_RE.match(plain)
        if m:
            return m.group(1).strip()
        m2 = INLINE_TITLE_PRICE_RE.match(plain)
        if m2 and m2.group(1).strip() == node_title.strip():
            return m2.group(2).strip()
    return ""


def is_valid_subentry_title(plain: str) -> bool:
    """判断一行纯文本是否可能是独立词条标题（而非前提/要求/说明/句子）。"""
    if not plain or len(plain) > 30:
        return False
    if plain.startswith("|"):
        return False
    if plain.endswith(("。", "！", "？", "；", "，", "：", ":", ".")):
        return False
    # 含有句内逗号/句号/分号的行几乎都是风味句或效果句，而非词条名
    if any(ch in plain for ch in ("，", "。", "；")):
        return False
    # 整行被引号包裹的通常是台词/咒语风味句（如「“盔甲护身！”」）
    if len(plain) >= 2 and plain[0] in ('"', "“", "‘", "「", "『") and plain[-1] in ('"', "”", "’", "」", "』"):
        return False
    if NON_ENTRY_PREFIX_RE.match(plain) or NON_ENTRY_CONTENT_RE.search(plain):
        return False
    return True


def is_intervening_meta_or_flavor(plain: str) -> bool:
    """判断一行是否可出现在『词条标题』与『价格：...』之间（如风味描述、使用要求、提升说明）。"""
    if not plain:
        return True
    if plain.startswith("|"):
        return False
    if NON_ENTRY_PREFIX_RE.match(plain) or NON_ENTRY_CONTENT_RE.search(plain):
        return True
    if any(ch in plain for ch in ("，", "。", "；")) or plain.endswith(("！", "？", "”", "」", ".")) or len(plain) > 30:
        return True
    if len(plain) >= 2 and plain[0] in ('"', "“", "‘", "「", "『") and plain[-1] in ('"', "”", "’", "」", "』"):
        return True
    return False


def process_leaf_entries(
    md_text: str,
    node: HHCNode,
    sub_heading_prefix: str,
    allow_single_sub: bool = False,
) -> Tuple[str, str, List[SubEntry]]:
    """
    识别页面内的独立子词条（采用「价格行锚定向上唯一回溯」策略，避免同一价格行重复误切）：
    - Style 1：行内「词条名：A+4000」
    - Style 2：以「价格：...」为锚点，向上跳过可选的风味句与使用要求/前提行，定位唯一词条标题；
      若向上找不到子词条标题（如正文开头的风味句 + 价格行），则视为页面自身价格 own_price。
    """
    if not md_text:
        return md_text, "", []

    top_sec = node.path_titles[0] if node.path_titles else ""
    lines = md_text.split("\n")

    # 基础规则板块不做词条拆分
    if top_sec == "基础规则":
        return md_text, "", []

    n_lines = len(lines)
    candidates_by_idx: Dict[int, Tuple[str, str]] = {}  # title_line_idx -> (entry_name, price)
    claimed_lines: set = set()  # 已被占用的标题行或价格行

    # 1. 样式 1：迷宫术：A+4000
    for i, raw_ln in enumerate(lines):
        plain = clean_plain_line(raw_ln)
        if not plain or len(plain) > 42 or plain.startswith("|"):
            continue
        if NON_ENTRY_PREFIX_RE.match(plain) or NON_ENTRY_CONTENT_RE.search(plain):
            continue
        m1 = INLINE_TITLE_PRICE_RE.match(plain)
        if m1:
            ename = m1.group(1).strip()
            eprice = m1.group(2).strip()
            if (
                ename
                and len(ename) <= 28
                and not NON_ENTRY_PREFIX_RE.match(ename)
                and not NON_ENTRY_CONTENT_RE.search(ename)
            ):
                candidates_by_idx[i] = (ename, eprice)
                claimed_lines.add(i)

    # 2. 样式 2：以每条「价格：...」为锚点向上回溯唯一标题
    own_price_from_preamble = ""
    for j, raw_ln in enumerate(lines):
        if j in claimed_lines:
            continue
        pj = clean_plain_line(raw_ln)
        mp = PRICE_LINE_RE.match(pj)
        if not mp:
            continue
        price_val = mp.group(1).strip()
        claimed_lines.add(j)

        found_idx: Optional[int] = None
        found_title = ""
        fallback_idx: Optional[int] = None
        fallback_title = ""
        non_empty_seen = 0
        intervening_flavor_seen = 0

        for i in range(j - 1, max(-1, j - 8), -1):
            if i in claimed_lines:
                break
            pi = clean_plain_line(lines[i])
            if not pi:
                # 若已经找到了合法标题候选，遇到空行即停止，不跨段落上溯
                if found_idx is not None or fallback_idx is not None or intervening_flavor_seen >= 2:
                    break
                continue
            if pi.startswith("|") or PRICE_LINE_RE.match(pi) or INLINE_TITLE_PRICE_RE.match(pi):
                break
            non_empty_seen += 1
            if non_empty_seen > 4:
                break

            if is_valid_subentry_title(pi):
                prev_raw = lines[i - 1].strip() if i > 0 else ""
                prev_plain = clean_plain_line(prev_raw)
                is_para_start = (
                    i == 0
                    or not prev_raw
                    or prev_raw.endswith(("。", "！", "？", "；"))
                    or any(ch in prev_plain for ch in ("，", "。", "；"))
                    or bool(NON_ENTRY_PREFIX_RE.match(prev_plain))
                    or bool(NON_ENTRY_CONTENT_RE.search(prev_plain))
                )
                if is_para_start:
                    found_idx = i
                    found_title = pi
                    break
                else:
                    # 可能是无句号的短风味行（上方还有真正的词条名，如 锐锋术 / 让武器变得锐利的法术），先暂存继续上溯一行
                    if fallback_idx is None:
                        fallback_idx = i
                        fallback_title = pi
                    continue

            if is_intervening_meta_or_flavor(pi):
                # 已经拿到标题候选后再遇到前一条目的尾部句/元数据，直接停止
                if found_idx is not None or fallback_idx is not None:
                    break
                if not NON_ENTRY_PREFIX_RE.match(pi) and not NON_ENTRY_CONTENT_RE.search(pi):
                    intervening_flavor_seen += 1
                continue
            break

        if found_idx is None and fallback_idx is not None:
            found_idx, found_title = fallback_idx, fallback_title

        if found_idx is not None:
            # 若找到的标题与当前页面节点名完全相同，归为页面自身价格而非子词条
            if found_title.strip() == node.title.strip() and found_idx <= 2:
                if not own_price_from_preamble:
                    own_price_from_preamble = price_val
            else:
                candidates_by_idx[found_idx] = (found_title, price_val)
                claimed_lines.add(found_idx)
        else:
            # 向上未找到独立子标题，且该价格行位于首个子词条之前（或页首附近），归为本页自身价格
            first_cand = min(candidates_by_idx.keys()) if candidates_by_idx else n_lines
            if not own_price_from_preamble and j < first_cand and j <= 12:
                own_price_from_preamble = price_val

    candidates = [(idx, ename, eprice) for idx, (ename, eprice) in sorted(candidates_by_idx.items())]
    is_bucket_title = bool(GRADE_BUCKET_RE.match(node.title))

    if not candidates:
        own_price = own_price_from_preamble or extract_single_node_price(lines, node.title)
        return md_text, own_price, []

    # 非分级桶页面：若仅识别到 1 个子词条，且本页既没有自身价格也不允许单内嵌子词条（如分支总则页），按单资源页处理
    if not is_bucket_title and not allow_single_sub:
        filtered = [c for c in candidates if c[1] != node.title]
        if not filtered or (len(candidates) < 2 and not own_price_from_preamble):
            own_price = own_price_from_preamble or extract_single_node_price(lines, node.title)
            return md_text, own_price, []

    # 提取本页首个子词条之前自带的价格（非分级桶页面，如 绝枪战士 / 凤凰 / 倍力丸）
    own_price = ""
    if not is_bucket_title:
        first_idx = candidates[0][0]
        own_price = own_price_from_preamble or extract_single_node_price(lines[:first_idx], node.title)

    # 将识别到的词条行提升为 Markdown 子标题（确保前后空行以符合 Markdown 规范）
    cand_map = {idx: (ename, eprice) for idx, ename, eprice in candidates}
    new_lines: List[str] = []
    sub_entries: List[SubEntry] = []

    for i, raw_ln in enumerate(lines):
        if i in cand_map:
            ename, eprice = cand_map[i]
            if new_lines and new_lines[-1].strip() != "":
                new_lines.append("")
            rel_offset = len(new_lines)
            plain_ln = clean_plain_line(raw_ln)
            heading_line = f"{sub_heading_prefix} {plain_ln}"
            new_lines.append(heading_line)
            new_lines.append("")
            sub_entries.append(SubEntry(name=ename, price=eprice, rel_line_offset=rel_offset))
        else:
            new_lines.append(raw_ln)

    out_md = "\n".join(new_lines)
    out_md = re.sub(r"\n{3,}", "\n\n", out_md).strip()

    # 重新校准 sub_entries 在压缩空行后的精确行偏移
    final_lines = out_md.split("\n")
    search_from = 0
    for se in sub_entries:
        for k in range(search_from, len(final_lines)):
            if final_lines[k].startswith(sub_heading_prefix + " ") and se.name in final_lines[k]:
                se.rel_line_offset = k
                search_from = k + 1
                break

    return out_md, own_price, sub_entries


# ---------------------------------------------------------------------------
# 第四步：智能目录树聚合与输出规划
# ---------------------------------------------------------------------------

def populate_node_contents(root: HHCNode, disk_files: Dict[str, pathlib.Path]) -> None:
    def walk(node: HHCNode) -> int:
        if node.depth > 0 and node.local:
            loc_file = node.local.split("#")[0].lower()
            fpath = disk_files.get(loc_file)
            if fpath and fpath.exists():
                node.body_md = html_file_to_md(fpath, node.title)
        node.own_lines = len(node.body_md.split("\n")) if node.body_md else 0
        total = node.own_lines
        for child in node.children:
            total += walk(child) + 3
        node.total_lines = total
        return total

    walk(root)


def should_merge_node_as_file(node: HHCNode) -> bool:
    """判断一个含子节点的目录节点是否应当聚合为单个 .md 文件。"""
    if node.depth <= 1:
        return False
    if not node.children:
        return True
    all_leaves = all(not c.children for c in node.children)
    if all_leaves and node.total_lines <= 1200:
        return True
    if node.depth >= 3 and node.total_lines <= 700:
        return True
    if node.depth == 2 and node.title.startswith("未完成") and node.total_lines <= 800:
        return True
    return False


@dataclass
class PlannedDoc:
    rel_path: str              # 例如 "04_超凡技能/法术列表/黑暗法术/血魔法.md"
    breadcrumb: str            # 例如 "超凡技能 > 法术列表 > 黑暗法术 > 血魔法"
    root_node: HHCNode
    is_dir_overview: bool = False
    rendered_md: str = ""
    line_count: int = 0
    entry_count: int = 0


def build_planned_docs(root: HHCNode) -> Tuple[List[PlannedDoc], List[CatalogItem]]:
    docs: List[PlannedDoc] = []
    catalog: List[CatalogItem] = []

    def unique_child_name(used: set, base: str) -> str:
        name = base
        idx = 2
        while name.lower() in used:
            name = f"{base}_{idx}"
            idx += 1
        used.add(name.lower())
        return name

    def render_merged_doc(doc: PlannedDoc) -> None:
        root_n = doc.root_node
        lines: List[str] = [
            f"> 分类路径：{doc.breadcrumb}",
            "",
        ]

        entries_in_doc = 0
        top_sec = root_n.path_titles[0] if root_n.path_titles else ""

        def emit_subtree(n: HHCNode, heading_level: int) -> None:
            nonlocal entries_in_doc
            h_hashes = "#" * min(heading_level, 6)
            sub_hashes = "#" * min(heading_level + 1, 6)

            if lines and lines[-1] != "":
                lines.append("")

            n.target_md_rel = doc.rel_path
            n.target_line = len(lines) + 1
            n.target_anchor = make_anchor(n.title)
            lines.append(f"{h_hashes} {n.title}")
            lines.append("")

            if not n.children:
                processed_md, own_price, subs = process_leaf_entries(n.body_md, n, sub_hashes)
                n.own_price = own_price
                n.sub_entries = subs
                body_start_line = len(lines) + 1
                if processed_md:
                    lines.extend(processed_md.split("\n"))
                else:
                    lines.append("*(暂无正文)*")

                if subs:
                    # 若非分级桶页面本身也有独立价格（如 绝枪战士 / 凤凰 / 倍力丸），同步索引父词条本身
                    if top_sec != "基础规则" and own_price and not GRADE_BUCKET_RE.match(n.title):
                        entries_in_doc += 1
                        catalog.append(CatalogItem(
                            name=n.title,
                            top_section=top_sec,
                            category_path=" > ".join(n.path_titles[:-1]),
                            price=own_price,
                            md_rel_path=doc.rel_path,
                            line_no=n.target_line,
                        ))
                    for se in subs:
                        if se.name == n.title and own_price:
                            continue
                        entries_in_doc += 1
                        catalog.append(CatalogItem(
                            name=se.name,
                            top_section=top_sec,
                            category_path=" > ".join(n.path_titles),
                            price=se.price,
                            md_rel_path=doc.rel_path,
                            line_no=body_start_line + se.rel_line_offset,
                        ))
                elif top_sec != "基础规则" and processed_md:
                    entries_in_doc += 1
                    catalog.append(CatalogItem(
                        name=n.title,
                        top_section=top_sec,
                        category_path=" > ".join(n.path_titles[:-1]),
                        price=own_price,
                        md_rel_path=doc.rel_path,
                        line_no=n.target_line,
                    ))
                else:
                    entries_in_doc += 1
            else:
                if n.body_md:
                    processed_md, own_price, subs = process_leaf_entries(
                        n.body_md, n, sub_hashes, allow_single_sub=True
                    )
                    n.own_price = own_price
                    n.sub_entries = subs
                    body_start_line = len(lines) + 1
                    lines.extend(processed_md.split("\n"))
                    lines.append("")
                    if top_sec != "基础规则" and own_price and not GRADE_BUCKET_RE.match(n.title):
                        entries_in_doc += 1
                        catalog.append(CatalogItem(
                            name=n.title,
                            top_section=top_sec,
                            category_path=" > ".join(n.path_titles[:-1]),
                            price=own_price,
                            md_rel_path=doc.rel_path,
                            line_no=n.target_line,
                        ))
                    for se in subs:
                        if se.name == n.title and own_price:
                            continue
                        entries_in_doc += 1
                        catalog.append(CatalogItem(
                            name=se.name,
                            top_section=top_sec,
                            category_path=" > ".join(n.path_titles),
                            price=se.price,
                            md_rel_path=doc.rel_path,
                            line_no=body_start_line + se.rel_line_offset,
                        ))
                for ch in n.children:
                    # 跳过完全无内容也无子节点的空占位符
                    if not ch.children and not ch.body_md:
                        continue
                    emit_subtree(ch, heading_level + 1)

        if doc.is_dir_overview:
            root_n.target_md_rel = doc.rel_path
            root_n.target_line = len(lines) + 1
            root_n.target_anchor = make_anchor(root_n.title)
            lines.append(f"# {root_n.title}")
            lines.append("")
            if root_n.body_md:
                processed_md, own_price, subs = process_leaf_entries(
                    root_n.body_md, root_n, "##", allow_single_sub=True
                )
                root_n.own_price = own_price
                root_n.sub_entries = subs
                body_start_line = len(lines) + 1
                lines.extend(processed_md.split("\n"))
                if top_sec != "基础规则" and own_price and not GRADE_BUCKET_RE.match(root_n.title):
                    entries_in_doc += 1
                    catalog.append(CatalogItem(
                        name=root_n.title,
                        top_section=top_sec,
                        category_path=" > ".join(root_n.path_titles[:-1]),
                        price=own_price,
                        md_rel_path=doc.rel_path,
                        line_no=root_n.target_line,
                    ))
                for se in subs:
                    if se.name == root_n.title and own_price:
                        continue
                    entries_in_doc += 1
                    catalog.append(CatalogItem(
                        name=se.name,
                        top_section=top_sec,
                        category_path=" > ".join(root_n.path_titles),
                        price=se.price,
                        md_rel_path=doc.rel_path,
                        line_no=body_start_line + se.rel_line_offset,
                    ))
            if entries_in_doc == 0:
                entries_in_doc = 1
        else:
            emit_subtree(root_n, 1)

        doc.rendered_md = "\n".join(lines).strip() + "\n"
        doc.line_count = doc.rendered_md.count("\n")
        doc.entry_count = entries_in_doc

    def traverse(parent_node: HHCNode, dir_parts: List[str]) -> None:
        used_names: set = set()
        for idx, child in enumerate(parent_node.children, start=1):
            # 跳过既无子节点又无正文的空目录占位项
            if not child.children and not child.body_md:
                continue

            raw_safe = sanitize_filename(child.title)
            if child.depth == 1:
                folder_name = unique_child_name(used_names, f"{idx:02d}_{raw_safe}")
                next_parts = dir_parts + [folder_name]
                if child.body_md:
                    ov_rel = "/".join(next_parts + ["_总则.md"])
                    ov_doc = PlannedDoc(
                        rel_path=ov_rel,
                        breadcrumb=" > ".join(child.path_titles),
                        root_node=child,
                        is_dir_overview=True,
                    )
                    render_merged_doc(ov_doc)
                    docs.append(ov_doc)
                traverse(child, next_parts)
            elif should_merge_node_as_file(child):
                fname = unique_child_name(used_names, raw_safe) + ".md"
                rel_p = "/".join(dir_parts + [fname])
                doc = PlannedDoc(
                    rel_path=rel_p,
                    breadcrumb=" > ".join(child.path_titles),
                    root_node=child,
                    is_dir_overview=False,
                )
                render_merged_doc(doc)
                docs.append(doc)
            else:
                folder_name = unique_child_name(used_names, raw_safe)
                next_parts = dir_parts + [folder_name]
                if child.body_md:
                    ov_rel = "/".join(next_parts + ["_总则.md"])
                    ov_doc = PlannedDoc(
                        rel_path=ov_rel,
                        breadcrumb=" > ".join(child.path_titles),
                        root_node=child,
                        is_dir_overview=True,
                    )
                    render_merged_doc(ov_doc)
                    docs.append(ov_doc)
                traverse(child, next_parts)

    traverse(root, [])
    return docs, catalog


# ---------------------------------------------------------------------------
# 第五步：内部超链接重写
# ---------------------------------------------------------------------------

def rewrite_internal_links(root: HHCNode, docs: List[PlannedDoc]) -> Tuple[int, int]:
    """将 [[LINK:xxx.htm|文本]] 改写为准确的相对 Markdown 路径。返回 (成功数, 失效剥离数)。"""
    htm_to_node: Dict[str, HHCNode] = {}

    def collect_map(n: HHCNode) -> None:
        if n.local and n.target_md_rel:
            key = n.local.split("#")[0].lower()
            htm_to_node[key] = n
        for c in n.children:
            collect_map(c)

    collect_map(root)

    rewritten = 0
    stripped = 0

    for doc in docs:
        cur_dir = pathlib.PurePosixPath(doc.rel_path).parent

        def repl(m: re.Match) -> str:
            nonlocal rewritten, stripped
            raw_href = urllib.parse.unquote(m.group(1).strip())
            label = m.group(2).strip()
            target_file = raw_href.split("#")[0].split("/")[-1].split("\\")[-1].lower()
            target_node = htm_to_node.get(target_file)
            if not target_node or not target_node.target_md_rel:
                stripped += 1
                return label

            rewritten += 1
            if target_node.target_md_rel == doc.rel_path:
                return f"[{label}](#{target_node.target_anchor})"

            rel_target = os.path.relpath(target_node.target_md_rel, str(cur_dir)).replace("\\", "/")
            # 对包含空格的路径做 URL 编码以保证 Markdown 链接兼容
            rel_encoded = "/".join(urllib.parse.quote(seg, safe="·：×？《》｜、()（）-_.") for seg in rel_target.split("/"))
            # 若目标节点是目标文件的根节点（第3行 # 标题），直接跳文件即可；若是内部子节则带 #anchor
            if target_node.target_line <= 4:
                return f"[{label}]({rel_encoded})"
            return f"[{label}]({rel_encoded}#{target_node.target_anchor})"

        doc.rendered_md = LINK_TOKEN_RE.sub(repl, doc.rendered_md)

    return rewritten, stripped


# ---------------------------------------------------------------------------
# 第六步：生成 _INDEX.md 与 _CATALOG.tsv
# ---------------------------------------------------------------------------

def write_index_and_catalog(
    out_dir: pathlib.Path,
    chm_name: str,
    docs: List[PlannedDoc],
    catalog: List[CatalogItem],
) -> None:
    # 1. _CATALOG.tsv
    cat_path = out_dir / "_CATALOG.tsv"
    cat_lines = ["名称\t顶层板块\t分类路径\t价格\t文件位置"]
    for item in catalog:
        safe_name = item.name.replace("\t", " ")
        safe_cat = item.category_path.replace("\t", " ")
        safe_price = (item.price or "-").replace("\t", " ")
        cat_lines.append(
            f"{safe_name}\t{item.top_section}\t{safe_cat}\t{safe_price}\t{item.md_rel_path}:{item.line_no}"
        )
    cat_path.write_text("\n".join(cat_lines) + "\n", encoding="utf-8")

    # 2. _INDEX.md
    idx_lines = [
        f"# {chm_name} · 规则书总目录",
        "",
        f"- **聚合文档总数**：{len(docs)} 个 UTF-8 Markdown 文件",
        f"- **收录词条总数**：{len(catalog)} 条（详见同目录 [`_CATALOG.tsv`](./_CATALOG.tsv)）",
        "",
        "## AI 检索指南",
        "",
        "1. **按词条名精准定位**：优先在 `_CATALOG.tsv` 中检索词条名（如 `rg \"斗姥\" HTW规则书/_CATALOG.tsv`），可直接获得分类路径、支线价格与 `文件:行号`。",
        "2. **按体系整篇阅读**：每个职业、法术派系或同支线单品分类已智能聚合为单个 100~800 行的 `.md` 文件，直接读取对应 `.md` 即可一次看全整个体系。",
        "3. **全文关键词搜索**：全目录均为纯净 UTF-8 Markdown，直接使用 `rg \"关键词\" HTW规则书/` 即可。",
        "",
        "---",
        "",
        "## 目录结构",
        "",
    ]

    by_top: Dict[str, List[PlannedDoc]] = defaultdict(list)
    for d in docs:
        top_folder = d.rel_path.split("/")[0]
        by_top[top_folder].append(d)

    for top_folder in sorted(by_top.keys()):
        group = by_top[top_folder]
        total_l = sum(d.line_count for d in group)
        total_e = sum(d.entry_count for d in group)
        idx_lines.append(f"### {top_folder}（{len(group)} 篇 / {total_e} 词条 / {total_l} 行）")
        idx_lines.append("")
        for d in group:
            short_rel = "/".join(d.rel_path.split("/")[1:])
            url_rel = "/".join(urllib.parse.quote(seg, safe="·：×？《》｜、()（）-_.") for seg in d.rel_path.split("/"))
            idx_lines.append(f"- [{short_rel}](./{url_rel}) — {d.entry_count} 词条, {d.line_count} 行")
        idx_lines.append("")

    (out_dir / "_INDEX.md").write_text("\n".join(idx_lines), encoding="utf-8")


# ---------------------------------------------------------------------------
# 第七步：新旧版本对比报告生成
# ---------------------------------------------------------------------------

def collect_flat_snapshot(extracted_dir: pathlib.Path) -> Dict[str, Tuple[str, str]]:
    """
    从已解包 CHM 目录提取 {完整节点路径: (顶层板块, 纯文本指纹)}，
    用于对比两个 CHM 版本之间的新增、移除与正文修改。
    """
    hhc_files = list(extracted_dir.glob("*.hhc"))
    if not hhc_files:
        return {}
    root = parse_hhc(hhc_files[0])
    disk_files = {f.name.lower(): f for f in extracted_dir.iterdir() if f.is_file()}
    populate_node_contents(root, disk_files)

    snap: Dict[str, Tuple[str, str]] = {}

    def walk(n: HHCNode) -> None:
        if n.depth > 0 and (n.body_md or not n.children):
            p_str = " > ".join(n.path_titles)
            top_s = n.path_titles[0]
            # 忽略内部链接文件名哈希差异，只比对纯文本实质内容
            clean_txt = LINK_TOKEN_RE.sub(r"\2", n.body_md)
            clean_txt = re.sub(r"\s+", " ", clean_txt).strip()
            digest = hashlib.md5(clean_txt.encode("utf-8")).hexdigest() if clean_txt else "EMPTY"
            snap[p_str] = (top_s, digest)
        for c in n.children:
            walk(c)

    walk(root)
    return snap


def generate_changelog(
    old_dir: pathlib.Path,
    new_dir: pathlib.Path,
    old_label: str,
    new_label: str,
    out_file: pathlib.Path,
) -> Dict[str, int]:
    old_snap = collect_flat_snapshot(old_dir)
    new_snap = collect_flat_snapshot(new_dir)

    old_keys = set(old_snap.keys())
    new_keys = set(new_snap.keys())

    added = sorted(new_keys - old_keys)
    removed = sorted(old_keys - new_keys)
    common = sorted(old_keys & new_keys)
    modified = [k for k in common if old_snap[k][1] != new_snap[k][1]]

    lines = [
        f"# 版本变更对比：{old_label} → {new_label}",
        "",
        "## 总体统计",
        "",
        f"- **旧版节点页数（{old_label}）**：{len(old_snap)}",
        f"- **新版节点页数（{new_label}）**：{len(new_snap)}",
        f"- **新增路径/词条页**：{len(added)}（含目录重命名迁移项）",
        f"- **移除/重命名旧路径**：{len(removed)}",
        f"- **原路径正文内容修改**：{len(modified)}",
        "",
    ]

    # 按二级分类汇总新增与修改热点
    def group_by_L2(items: List[str]) -> Counter:
        c: Counter = Counter()
        for p in items:
            segs = p.split(" > ")
            key = " > ".join(segs[:3]) if len(segs) >= 3 else p
            c[key] += 1
        return c

    lines.extend([
        "## 新增/迁移热点板块（Top 30 三级目录）",
        "",
        "| 分类路径 | 新增/迁入节点数 |",
        "| --- | --- |",
    ])
    for k, cnt in group_by_L2(added).most_common(30):
        lines.append(f"| {k} | {cnt} |")
    lines.append("")

    lines.extend([
        "## 原地正文修改热点板块（Top 30 三级目录）",
        "",
        "| 分类路径 | 修改节点数 |",
        "| --- | --- |",
    ])
    for k, cnt in group_by_L2(modified).most_common(30):
        lines.append(f"| {k} | {cnt} |")
    lines.append("")

    lines.extend([
        "## 移除/旧版重命名热点板块（Top 20 三级目录）",
        "",
        "| 旧分类路径 | 移除/迁出节点数 |",
        "| --- | --- |",
    ])
    for k, cnt in group_by_L2(removed).most_common(20):
        lines.append(f"| {k} | {cnt} |")
    lines.append("")

    lines.extend([
        "## 原地修改词条完整清单",
        "",
    ])
    for k in modified:
        lines.append(f"- `{k}`")
    lines.append("")

    out_file.write_text("\n".join(lines), encoding="utf-8")
    return {
        "old_total": len(old_snap),
        "new_total": len(new_snap),
        "added": len(added),
        "removed": len(removed),
        "modified": len(modified),
    }


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="将 HTW CHM 规则书逆向编译为结构化 UTF-8 Markdown 知识库")
    parser.add_argument("chm", nargs="?", help="输入的 .chm 文件路径")
    parser.add_argument("-o", "--output", default="HTW规则书", help="输出 Markdown 知识库目录（默认：HTW规则书）")
    parser.add_argument("--extracted-dir", help="直接使用已解包的 CHM 临时目录（跳过 hh.exe 解包）")
    parser.add_argument("--old-dir", help="可选：旧版已解包 CHM 目录，用于生成版本变更对比报告")
    parser.add_argument("--old-chm", help="可选：旧版 .chm 文件路径，用于生成版本变更对比报告")
    args = parser.parse_args()

    if not args.chm and not args.extracted_dir:
        parser.error("请提供输入 .chm 文件路径，或通过 --extracted-dir 指定已解包目录。")

    out_dir = pathlib.Path(args.output).resolve()
    temp_dirs: List[pathlib.Path] = []

    try:
        if args.extracted_dir:
            work_dir = pathlib.Path(args.extracted_dir).resolve()
            chm_title = pathlib.Path(args.chm).stem if args.chm else next(work_dir.glob("*.hhc")).stem
        else:
            chm_path = pathlib.Path(args.chm).resolve()
            if not chm_path.exists():
                raise FileNotFoundError(f"找不到 CHM 文件：{chm_path}")
            chm_title = chm_path.stem
            td = pathlib.Path(tempfile.mkdtemp(prefix="htw_chm_new_"))
            temp_dirs.append(td)
            print(f"[1/5] 正在解包 {chm_path.name} ...")
            extract_chm(chm_path, td)
            work_dir = td

        hhc_list = list(work_dir.glob("*.hhc"))
        if not hhc_list:
            raise RuntimeError(f"在 {work_dir} 中未找到 .hhc 目录树文件！")
        hhc_file = hhc_list[0]

        print(f"[2/5] 正在解析目录树 {hhc_file.name} 并清洗 HTML 正文 ...")
        root = parse_hhc(hhc_file)
        disk_files = {f.name.lower(): f for f in work_dir.iterdir() if f.is_file()}
        populate_node_contents(root, disk_files)

        print("[3/5] 正在执行智能目录聚合与页内词条索引提取 ...")
        docs, catalog = build_planned_docs(root)

        print("[4/5] 正在重写内部超链接并写入 UTF-8 Markdown 文件 ...")
        rewritten_links, stripped_links = rewrite_internal_links(root, docs)

        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        for doc in docs:
            target_p = out_dir / doc.rel_path
            target_p.parent.mkdir(parents=True, exist_ok=True)
            target_p.write_text(doc.rendered_md, encoding="utf-8")

        write_index_and_catalog(out_dir, chm_title, docs, catalog)
        print(
            f"      已生成 {len(docs)} 个 Markdown 文件、{len(catalog)} 条词条索引，"
            f"重写内部链接 {rewritten_links} 处（剥离悬空旧链接 {stripped_links} 处）。"
        )

        # 可选版本对比
        old_extract: Optional[pathlib.Path] = None
        old_label = "旧版"
        if args.old_dir:
            old_extract = pathlib.Path(args.old_dir).resolve()
            old_hhcs = list(old_extract.glob("*.hhc"))
            old_label = old_hhcs[0].stem if old_hhcs else old_extract.name
        elif args.old_chm:
            old_chm_p = pathlib.Path(args.old_chm).resolve()
            old_label = old_chm_p.stem
            td_old = pathlib.Path(tempfile.mkdtemp(prefix="htw_chm_old_"))
            temp_dirs.append(td_old)
            print(f"[5/5] 正在解包旧版 {old_chm_p.name} 以生成变更对比 ...")
            extract_chm(old_chm_p, td_old)
            old_extract = td_old

        if old_extract and old_extract.exists():
            print(f"[5/5] 正在对比 {old_label} -> {chm_title} ...")
            changelog_path = out_dir / "_CHANGELOG.md"
            stats = generate_changelog(old_extract, work_dir, old_label, chm_title, changelog_path)
            print(
                f"      变更对比已写入 {changelog_path.name}："
                f"新增/迁入 {stats['added']}，移除/迁出 {stats['removed']}，原地修改 {stats['modified']}。"
            )

        print(f"[完成] 输出目录：{out_dir}")
    finally:
        for td in temp_dirs:
            shutil.rmtree(td, ignore_errors=True)


if __name__ == "__main__":
    main()
