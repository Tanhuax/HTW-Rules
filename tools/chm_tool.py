#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
HTW CHM 一体化维护与编译工具流 (tools/chm_tool.py)

设计目标：
  1. 以 `CHM源码/` 作为日常增量维护的单一源码源（Single Source of Truth），
     改内容不再需要每次从 .chm 全量解包。
  2. 自动维护 WinCHM 风格 HTML 模板、GBK 安全编码、可点击上级面包屑与 .hhc 目录树。
  3. 编译时自动通过 robocopy 增量镜像至纯 ASCII 临时目录，临时注册 tools/hhw/itcc.dll
     （生成完整中文全文搜索索引 $FIftiMain），编译后自动清理临时注册表项。
  4. 可选一键联动 tools/decompile_chm.py 重建 `HTW规则书/` Markdown 知识库与变更对比。

常用命令示例：
  # 1. 初始化/重置源码目录（仅换大版本时需跑一次）
  python tools/chm_tool.py unpack "releases/无限恐怖规则HTW2.12.5.chm"

  # 2. 检索节点路径与文件名
  python tools/chm_tool.py find "灵能校准"

  # 3. 精准修改已有页面文本
  python tools/chm_tool.py replace --path "超凡技能 > 法术列表 > 灵能 > 超能系" --old "旧文本" --new "新文本"

  # 4. 新增或覆盖单页资源（自动建父目录、自动生成面包屑、自动挂入 .hhc）
  python tools/chm_tool.py add --path "物品栏目 > 饰品 > 科技本质 > D级饰品" --title "便携注射器" --file "便携注射器.txt"

  # 5. 移动节点及整棵子树（自动修正全部后代页面面包屑）
  python tools/chm_tool.py move --src "物品栏目 > 消耗品 > 药剂 > 酒精" --dst "物品栏目 > 消耗品"

  # 6. 全量体检（零悬空链接 / 零编码问题 / .hhc 树完整性）
  python tools/chm_tool.py check

  # 7. 一键增量编译 CHM 并同步更新 HTW规则书/ Markdown 知识库
  python tools/chm_tool.py build -o "releases/无限恐怖规则HTW2.12.5.chm" --sync-md
"""

from __future__ import annotations

import argparse
import datetime
import html as html_mod
import os
import pathlib
import re
import shutil
import subprocess
import sys
import urllib.parse
import winreg
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

ROOT_DIR = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_SRC_DIR = ROOT_DIR / "CHM源码"
DEFAULT_HHW_DIR = ROOT_DIR / "tools" / "hhw"
DEFAULT_MD_DIR = ROOT_DIR / "HTW规则书"
DEFAULT_BACKUP_DIR = ROOT_DIR / "backups"
ASCII_BUILD_DIR = pathlib.Path(r"C:\Temp\htw_chm_build")
ASCII_HHW_DIR = pathlib.Path(r"C:\Temp\htw_chm_hhw")

# itcc.dll 编译 CHM 全文检索 ($FIftiMain) 所需的全部未预注册 CLSID 与 ProgID
ITCC_CLSIDS = [
    "{4662DAA2-D393-11D0-9A56-00C04FB68BF7}",
    "{4662DAA3-D393-11D0-9A56-00C04FB68BF7}",
    "{4662DAA4-D393-11D0-9A56-00C04FB68BF7}",
    "{4CF34C30-9BF9-11D0-8764-00A0C913F764}",
    "{4E7DA031-9C11-11D0-8764-00A0C913F764}",
    "{3FD68660-36CA-11D1-B767-00A0C913F764}",
    "{3BB91D41-998B-11D0-A850-00AA006C7D01}",
    "{1F403BB1-9997-11D0-A850-00AA006C7D01}",
    "{B1A6CA91-A479-11D0-9741-00AA006117EB}",
    "{98258914-B6AB-11D0-9D92-00A0C90F55A5}",
    "{8FA0D5A1-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A2-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A4-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A5-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A6-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A7-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5A9-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5AA-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5AB-DEDF-11D0-9A61-00C04FB68BF7}",
    "{8FA0D5AD-DEDF-11D0-9A61-00C04FB68BF7}",
]

ITCC_PROGIDS = {
    "ITIR.SystemWordSink": "{8FA0D5A9-DEDF-11D0-9A61-00C04FB68BF7}",
    "ITIR.SystemWordSink.4": "{8FA0D5A9-DEDF-11D0-9A61-00C04FB68BF7}",
    "ITIR.CmdInt": "{4662DAA2-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.CmdInt.4": "{4662DAA2-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.SvMgr": "{4662DAA3-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.SvMgr.4": "{4662DAA3-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.GroupBuild": "{4662DAA4-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.GroupBuild.4": "{4662DAA4-D393-11D0-9A56-00C04FB68BF7}",
    "ITIR.WWFilterBuild": "{8FA0D5AB-DEDF-11D0-9A61-00C04FB68BF7}",
    "ITIR.WWFilterBuild.4": "{8FA0D5AB-DEDF-11D0-9A61-00C04FB68BF7}",
    "ITIR.FTIBuild": "{8FA0D5AA-DEDF-11D0-9A61-00C04FB68BF7}",
    "ITIR.FTIBuild.4": "{8FA0D5AA-DEDF-11D0-9A61-00C04FB68BF7}",
}


# ---------------------------------------------------------------------------
# 编码与 WinCHM HTML 工具
# ---------------------------------------------------------------------------

def read_gbk(path: pathlib.Path) -> str:
    raw = path.read_bytes()
    for enc in ("gb18030", "utf-8"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("gb18030", errors="replace")


def write_gbk(path: pathlib.Path, text: str) -> None:
    path.write_bytes(text.encode("gbk", errors="xmlcharrefreplace"))


def sanitize_filename(name: str) -> str:
    trans = str.maketrans({
        "/": "_", "\\": "_", ":": "：", "*": "×", "?": "？",
        '"': "”", "<": "《", ">": "》", "|": "｜", " ": "",
    })
    return name.translate(trans)


def text_to_html_br(body_text: str) -> str:
    lines = body_text.replace("\r\n", "\n").replace("\r", "\n").strip("\n").split("\n")
    out: List[str] = []
    for line in lines:
        s = line.rstrip()
        out.append("&nbsp;" if s == "" else html_mod.escape(s, quote=False))
    return "<BR>".join(out)


def parse_path(path_str: str) -> Tuple[str, ...]:
    parts = [p.strip() for p in re.split(r"\s*(?:>|/|》)\s*", path_str.strip()) if p.strip()]
    if not parts:
        raise ValueError(f"无效路径: {path_str!r}")
    return tuple(parts)


# ---------------------------------------------------------------------------
# HHC 目录树模型
# ---------------------------------------------------------------------------

@dataclass
class HHCNode:
    name: str
    local: str = ""
    image: str = "11"
    children: List["HHCNode"] = field(default_factory=list)


def parse_hhc(text: str) -> Tuple[str, str, HHCNode]:
    m_start = re.search(r"<UL>", text, re.I)
    m_end = text.rfind("</BODY>")
    if not m_start or m_end <= 0:
        raise ValueError("HHC 格式异常：未找到 <UL> 或 </BODY>")
    prefix = text[: m_start.start()]
    suffix = text[m_end:]
    body = text[m_start.start() : m_end]

    root = HHCNode("__ROOT__", "", "")
    stack: List[HHCNode] = [root]
    last_node = root
    token_re = re.compile(
        r"<UL>|</UL>|<LI>\s*<OBJECT[^>]*>(.*?)</OBJECT>", re.S | re.I
    )
    for m in token_re.finditer(body):
        tok = m.group(0)
        up = tok.upper()
        if up == "<UL>":
            stack.append(last_node)
        elif up == "</UL>":
            if len(stack) <= 1:
                raise ValueError("HHC 存在多余的 </UL>")
            stack.pop()
        else:
            inner = m.group(1)
            mn = re.search(r'name="Name"\s+value="([^"]*)"', inner, re.I)
            ml = re.search(r'name="Local"\s+value="([^"]*)"', inner, re.I)
            mi = re.search(r'name="ImageNumber"\s+value="([^"]*)"', inner, re.I)
            node = HHCNode(
                name=mn.group(1) if mn else "",
                local=ml.group(1) if ml else "",
                image=mi.group(1) if mi else "11",
            )
            stack[-1].children.append(node)
            last_node = node

    if len(stack) != 1:
        raise ValueError(f"HHC 存在未闭合的 <UL>（残留深度 {len(stack)}）")
    return prefix, suffix, root


def serialize_hhc(prefix: str, suffix: str, root: HHCNode) -> str:
    out: List[str] = [prefix]

    def emit(children: List[HHCNode]) -> None:
        if not children:
            return
        out.append("<UL>")
        for ch in children:
            out.append('<LI><OBJECT type="text/sitemap">\r\n')
            out.append(f'<param name="Name" value="{ch.name}">\r\n')
            out.append(f'<param name="Local" value="{ch.local}">\r\n')
            out.append(f'<param name="ImageNumber" value="{ch.image}">\r\n')
            out.append("</OBJECT>\r\n")
            if ch.children:
                emit(ch.children)
        out.append("</UL>")

    emit(root.children)
    out.append("\r\n" + suffix)
    return "".join(out)


# ---------------------------------------------------------------------------
# CHMWorkspace：核心编程接口（可独立导入用于批量脚本）
# ---------------------------------------------------------------------------

class CHMWorkspace:
    def __init__(self, src_dir: pathlib.Path = DEFAULT_SRC_DIR):
        self.src_dir = pathlib.Path(src_dir)
        hhcs = sorted(self.src_dir.glob("*.hhc"))
        if not hhcs:
            raise FileNotFoundError(
                f"未在 {self.src_dir} 中找到 .hhc 文件，请先运行: python tools/chm_tool.py unpack <chm文件>"
            )
        self.hhc_path = hhcs[0]
        self.prefix, self.suffix, self.root = parse_hhc(read_gbk(self.hhc_path))
        self._head_tpl, self._foot_tpl = self._load_html_shell()

    def _load_html_shell(self) -> Tuple[str, str]:
        for cand in ("朏魄含光.htm", "零：简介.2032.htm", "HTW2.12.5.htm"):
            p = self.src_dir / cand
            if p.exists():
                sample = read_gbk(p)
                if '<div id="winchm_template_top">' in sample and '<div id="winchm_template_footer">' in sample:
                    return (
                        sample[: sample.index('<div id="winchm_template_top">')],
                        sample[sample.index('<div id="winchm_template_footer">') :],
                    )
        for p in self.src_dir.glob("*.htm"):
            sample = read_gbk(p)
            if '<div id="winchm_template_top">' in sample and '<div id="winchm_template_footer">' in sample:
                return (
                    sample[: sample.index('<div id="winchm_template_top">')],
                    sample[sample.index('<div id="winchm_template_footer">') :],
                )
        raise RuntimeError("未找到可用的 WinCHM HTML 模板页面")

    def save(self) -> None:
        write_gbk(self.hhc_path, serialize_hhc(self.prefix, self.suffix, self.root))

    def find_node_with_chain(self, path: Tuple[str, ...]) -> Tuple[HHCNode, List[HHCNode]]:
        cur = self.root
        chain: List[HHCNode] = []
        for seg in path:
            matches = [c for c in cur.children if c.name == seg]
            if len(matches) != 1:
                avail = [c.name for c in cur.children[:20]]
                raise KeyError(
                    f"在 {cur.name!r} 下查找 {seg!r} 失败（匹配 {len(matches)} 个），可选子项: {avail}"
                )
            cur = matches[0]
            chain.append(cur)
        return cur, chain

    def ensure_dir(self, path: Tuple[str, ...], image: str = "1") -> Tuple[HHCNode, List[HHCNode]]:
        cur = self.root
        chain: List[HHCNode] = []
        for seg in path:
            matches = [c for c in cur.children if c.name == seg]
            if matches:
                cur = matches[0]
            else:
                node = HHCNode(name=seg, local="", image=image)
                cur.children.append(node)
                cur = node
            chain.append(cur)
        return cur, chain

    def build_breadcrumb_prefix(self, ancestor_chain: List[HHCNode]) -> str:
        segs = ["帮助"]
        for anc in ancestor_chain:
            escaped = html_mod.escape(anc.name, quote=False)
            if anc.local:
                segs.append(f'<A href="{anc.local}">{escaped}</A>')
            else:
                segs.append(escaped)
        return " &gt; ".join(segs) + " &gt; "

    def build_page_html(self, title: str, ancestor_chain: List[HHCNode], body_text: str) -> str:
        head = re.sub(
            r"<title>.*?</title>",
            f"<title>{html_mod.escape(title, quote=False)}</title>",
            self._head_tpl,
            count=1,
            flags=re.S | re.I,
        )
        bc_prefix = self.build_breadcrumb_prefix(ancestor_chain)
        top_div = (
            '<div id="winchm_template_top">&nbsp;<FONT size=2 face=微软雅黑> \r\n'
            f'{bc_prefix} </FONT><font size=2 face="Microsoft YaHei" font>'
            f"{html_mod.escape(title, quote=False)}</FONT>\r\n"
            "</div>\r\n"
        )
        body_html = text_to_html_br(body_text)
        container = (
            '<div id="winchm_template_container">\r\n'
            f'\t<div id="winchm_template_content"><FONT face=微软雅黑>'
            f'<FONT size=4><STRONG>{html_mod.escape(title, quote=False)}</STRONG></FONT><BR>'
            f"{body_html}</FONT></div>\t\r\n"
            "\t"
        )
        return head + top_div + container + self._foot_tpl

    def _unique_filename(self, title: str) -> str:
        base = sanitize_filename(title)
        cand = f"{base}.htm"
        if not (self.src_dir / cand).exists():
            return cand
        i = 2
        while (self.src_dir / f"{base}_{i}.htm").exists():
            i += 1
        return f"{base}_{i}.htm"

    def add_page(
        self,
        parent_path: Tuple[str, ...],
        title: str,
        body_text: str,
        filename: Optional[str] = None,
        image: str = "11",
        overwrite: bool = False,
        create_parents: bool = True,
    ) -> HHCNode:
        parent, chain = (
            self.ensure_dir(parent_path)
            if create_parents
            else self.find_node_with_chain(parent_path)
        )
        existing = [c for c in parent.children if c.name == title]
        if existing:
            if not overwrite:
                raise FileExistsError(f"节点已存在: {' > '.join(parent_path)} > {title}（如需覆盖请传 overwrite=True）")
            node = existing[0]
            fn = node.local or filename or self._unique_filename(title)
            node.local = fn
            if image:
                node.image = image
        else:
            fn = filename or self._unique_filename(title)
            if (self.src_dir / fn).exists() and not overwrite:
                fn = self._unique_filename(title)
            node = HHCNode(name=title, local=fn, image=image)
            parent.children.append(node)

        html_out = self.build_page_html(title, chain, body_text)
        write_gbk(self.src_dir / fn, html_out)
        return node

    def replace_text(
        self,
        node_path: Tuple[str, ...],
        old: str,
        new: str,
        use_regex: bool = False,
        expect_count: int = 1,
    ) -> pathlib.Path:
        node, _ = self.find_node_with_chain(node_path)
        if not node.local:
            raise ValueError(f"节点 {' > '.join(node_path)} 没有绑定 HTML 文件")
        fp = self.src_dir / node.local
        text = read_gbk(fp)
        if use_regex:
            updated, n = re.subn(old, new, text)
        else:
            n = text.count(old)
            updated = text.replace(old, new)
        if expect_count > 0 and n != expect_count:
            raise AssertionError(
                f"在 {fp.name} 中替换失败：期望匹配 {expect_count} 次，实际匹配 {n} 次 (old={old[:40]!r})"
            )
        if n == 0:
            raise AssertionError(f"在 {fp.name} 中未匹配到目标文本: {old[:60]!r}")
        write_gbk(fp, updated)
        return fp

    def append_text(self, node_path: Tuple[str, ...], extra_text: str) -> pathlib.Path:
        node, _ = self.find_node_with_chain(node_path)
        if not node.local:
            raise ValueError(f"节点 {' > '.join(node_path)} 没有绑定 HTML 文件")
        fp = self.src_dir / node.local
        text = read_gbk(fp)
        extra_html = "<BR>" + text_to_html_br(extra_text)
        # 在 winchm_template_content 闭合前插入
        for anchor in ("</P></FONT></div>", "</FONT></FONT></div>", "</FONT></div>"):
            idx = text.find(anchor)
            if idx >= 0:
                updated = text[:idx] + extra_html + text[idx:]
                write_gbk(fp, updated)
                return fp
        raise RuntimeError(f"无法定位 {fp.name} 的正文结束锚点")

    def move_node(
        self,
        src_path: Tuple[str, ...],
        dst_parent_path: Tuple[str, ...],
        after_sibling: Optional[str] = None,
    ) -> int:
        if len(src_path) < 2:
            raise ValueError("不支持移动顶层根节点")
        src_parent, _ = self.find_node_with_chain(src_path[:-1])
        idx_list = [i for i, c in enumerate(src_parent.children) if c.name == src_path[-1]]
        if len(idx_list) != 1:
            raise KeyError(f"未唯一匹配源节点: {' > '.join(src_path)}")
        node = src_parent.children.pop(idx_list[0])

        dst_parent, dst_chain = self.find_node_with_chain(dst_parent_path)
        if after_sibling:
            sib_idx = [i for i, c in enumerate(dst_parent.children) if c.name == after_sibling]
            if len(sib_idx) == 1:
                dst_parent.children.insert(sib_idx[0] + 1, node)
            else:
                dst_parent.children.append(node)
        else:
            dst_parent.children.append(node)

        # 递归刷新该节点及全部子孙页面的面包屑
        updated = 0

        def refresh_bc(cur: HHCNode, anc_chain: List[HHCNode]) -> None:
            nonlocal updated
            if cur.local:
                fp = self.src_dir / cur.local
                if fp.exists():
                    t = read_gbk(fp)
                    new_top = (
                        '<div id="winchm_template_top">&nbsp;<FONT size=2 face=微软雅黑> \r\n'
                        f'{self.build_breadcrumb_prefix(anc_chain)} </FONT>'
                        f'<font size=2 face="Microsoft YaHei" font>'
                        f"{html_mod.escape(cur.name, quote=False)}</FONT>\r\n"
                        "</div>"
                    )
                    t2, n = re.subn(
                        r'<div id="winchm_template_top">.*?</div>',
                        new_top,
                        t,
                        count=1,
                        flags=re.S | re.I,
                    )
                    if n == 1:
                        write_gbk(fp, t2)
                        updated += 1
            for ch in cur.children:
                refresh_bc(ch, anc_chain + [cur])

        refresh_bc(node, dst_chain)
        return updated

    def walk(self) -> List[Tuple[Tuple[str, ...], HHCNode]]:
        res: List[Tuple[Tuple[str, ...], HHCNode]] = []

        def dfs(node: HHCNode, path: Tuple[str, ...]) -> None:
            for ch in node.children:
                p = path + (ch.name,)
                res.append((p, ch))
                dfs(ch, p)

        dfs(self.root, ())
        return res

    def check(self) -> Tuple[int, List[str]]:
        issues: List[str] = []
        items = self.walk()
        for path, node in items:
            if not node.local:
                continue
            if "%" in node.local or " " in node.local:
                issues.append(f"含空格/百分号路径: {' > '.join(path)} -> {node.local}")
            fp = self.src_dir / node.local
            if not fp.exists():
                issues.append(f"悬空链接: {' > '.join(path)} -> {node.local}")
            try:
                node.local.encode("gbk")
            except UnicodeEncodeError:
                issues.append(f"非 GBK 文件名: {node.local}")
        return len(items), issues


# ---------------------------------------------------------------------------
# 解包、注册表与编译逻辑
# ---------------------------------------------------------------------------

def cmd_unpack(chm_path: pathlib.Path, out_dir: pathlib.Path) -> None:
    chm_path = chm_path.resolve()
    out_dir = out_dir.resolve()
    if not chm_path.exists():
        raise FileNotFoundError(f"CHM 文件不存在: {chm_path}")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"[1/2] 正在调用 hh.exe 解包 {chm_path.name} -> {out_dir} ...")
    subprocess.run(["hh.exe", "-decompile", str(out_dir), str(chm_path)], check=True)

    # 自动修复带空格/%20 的文件名（如 生命之树 (2).htm）
    hhcs = sorted(out_dir.glob("*.hhc"))
    if hhcs:
        hhc_p = hhcs[0]
        hhc_txt = read_gbk(hhc_p)
        fixed = 0
        for p in list(out_dir.iterdir()):
            if p.is_file() and " " in p.name:
                new_name = p.name.replace(" ", "")
                encoded = urllib.parse.quote(p.name, safe="()._-~")
                p.rename(out_dir / new_name)
                hhc_txt = hhc_txt.replace(encoded, new_name).replace(p.name, new_name)
                fixed += 1
        if fixed:
            write_gbk(hhc_p, hhc_txt)
            print(f"      已自动归一化 {fixed} 个含空格文件名以兼容 hhc.exe")

    ws = CHMWorkspace(out_dir)
    total, issues = ws.check()
    print(f"[2/2] 解包完成：共 {total} 个目录节点，体检问题 {len(issues)} 处。")
    for iss in issues[:10]:
        print("      [WARN]", iss)


class TemporaryITCCRegistration:
    """仅在编译期间向 HKCU 注册 tools/hhw/itcc.dll（生成中文全文搜索索引 $FIftiMain），结束后自动清理。"""

    def __init__(self, itcc_dll_path: pathlib.Path, keep: bool = False):
        self.itcc_dll_path = str(itcc_dll_path)
        self.keep = keep

    def _set_reg(self, subkey: str, name: str, value: str) -> None:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_WRITE) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, value)

    def _del_tree(self, subkey: str) -> None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_ALL_ACCESS) as k:
                while True:
                    try:
                        child = winreg.EnumKey(k, 0)
                        self._del_tree(f"{subkey}\\{child}")
                    except OSError:
                        break
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, subkey)
        except FileNotFoundError:
            pass

    def __enter__(self) -> "TemporaryITCCRegistration":
        for clsid in ITCC_CLSIDS:
            for base in (r"Software\Classes\WOW6432Node\CLSID", r"Software\Classes\CLSID"):
                sk = f"{base}\\{clsid}\\InprocServer32"
                self._set_reg(sk, "", self.itcc_dll_path)
                self._set_reg(sk, "ThreadingModel", "Both")
        for progid, clsid in ITCC_PROGIDS.items():
            self._set_reg(f"Software\\Classes\\{progid}\\CLSID", "", clsid)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.keep:
            return
        for progid in ITCC_PROGIDS:
            self._del_tree(f"Software\\Classes\\{progid}")
        for clsid in ITCC_CLSIDS:
            for base in (r"Software\Classes\WOW6432Node\CLSID", r"Software\Classes\CLSID"):
                self._del_tree(f"{base}\\{clsid}")


def cmd_build(
    src_dir: pathlib.Path,
    output_chm: pathlib.Path,
    title: Optional[str],
    default_topic: str,
    hhw_dir: pathlib.Path,
    sync_md: bool,
    keep_reg: bool,
    backup: bool,
) -> None:
    src_dir = src_dir.resolve()
    output_chm = output_chm.resolve()
    hhw_dir = hhw_dir.resolve()
    title = title or output_chm.stem

    for req in ("hhc.exe", "hha.dll", "itcc.dll"):
        if not (hhw_dir / req).exists():
            raise FileNotFoundError(f"缺少编译器组件: {hhw_dir / req}")

    # 1. 体检
    ws = CHMWorkspace(src_dir)
    total, issues = ws.check()
    print(f"[1/5] 源码体检：{total} 个目录节点，发现问题 {len(issues)} 处。")
    if issues:
        for iss in issues[:15]:
            print("      [ERR]", iss)
        raise RuntimeError("源码存在问题，终止编译")

    # 2. 生成 .hhp
    html_files = sorted(
        p.name for p in src_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".htm", ".html")
    )
    if default_topic not in html_files:
        # 回退到目录第一个有 local 的节点
        first_locals = [n.local for _, n in ws.walk() if n.local]
        default_topic = first_locals[0] if first_locals else html_files[0]

    hhc_name = ws.hhc_path.name
    hhp_text = (
        "[OPTIONS]\r\n"
        "Binary Index=Yes\r\n"
        "Compatibility=1.1 or later\r\n"
        "Compiled file=OUTPUT.chm\r\n"
        f"Contents file={hhc_name}\r\n"
        "Default Window=Main\r\n"
        f"Default topic={default_topic}\r\n"
        "Display compile progress=No\r\n"
        "Full-text search=Yes\r\n"
        "Language=0x804 Chinese (Simplified, PRC)\r\n"
        f"Title={title}\r\n"
        "\r\n"
        "[WINDOWS]\r\n"
        f'Main="{title}","{hhc_name}",,"{default_topic}","{default_topic}",,,,,0x63520,250,0x384e,[10,10,1024,768],0xb0000,,,,,,0\r\n'
        "\r\n"
        "[FILES]\r\n"
        + "\r\n".join(html_files)
        + "\r\n"
    )
    hhp_path = src_dir / "project.hhp"
    hhp_path.write_bytes(hhp_text.encode("gb18030"))

    # 3. 增量镜像至纯 ASCII 目录（robocopy 仅拷贝变更文件，二次编译 <0.5s）
    print(f"[2/5] 增量同步 {len(html_files)} 个页面到 {ASCII_BUILD_DIR} ...")
    ASCII_BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ASCII_HHW_DIR.mkdir(parents=True, exist_ok=True)
    rc_sync = subprocess.run(
        [
            "robocopy", str(src_dir), str(ASCII_BUILD_DIR),
            "/MIR", "/MT:16", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XF", "OUTPUT.chm",
        ],
        capture_output=True,
    ).returncode
    if rc_sync >= 8:
        raise RuntimeError(f"robocopy 同步源码失败 (rc={rc_sync})")
    rc_hhw = subprocess.run(
        [
            "robocopy", str(hhw_dir), str(ASCII_HHW_DIR),
            "/MIR", "/NFL", "/NDL", "/NJH", "/NJS", "/NP",
        ],
        capture_output=True,
    ).returncode
    if rc_hhw >= 8:
        raise RuntimeError(f"robocopy 同步编译器失败 (rc={rc_hhw})")

    # 4. 调用 hhc.exe 编译（带临时 itcc.dll 注册以启用中文全文搜索）
    print("[3/5] 正在运行 hhc.exe 编译 CHM（含中文全文搜索索引） ...")
    built_chm = ASCII_BUILD_DIR / "OUTPUT.chm"
    if built_chm.exists():
        built_chm.unlink()

    env = os.environ.copy()
    env["TEMP"] = r"C:\Temp"
    env["TMP"] = r"C:\Temp"

    with TemporaryITCCRegistration(ASCII_HHW_DIR / "itcc.dll", keep=keep_reg):
        proc = subprocess.run(
            [str(ASCII_HHW_DIR / "hhc.exe"), "project.hhp"],
            cwd=str(ASCII_BUILD_DIR),
            env=env,
            capture_output=True,
        )

    out_msg = proc.stdout.decode("gb18030", errors="replace")
    tail = [l for l in out_msg.splitlines() if l.strip()][-12:]
    for line in tail:
        print("     ", line)

    if proc.returncode != 1 or not built_chm.exists():
        raise RuntimeError(f"hhc.exe 编译失败 (rc={proc.returncode})")

    chm_bytes = built_chm.read_bytes()
    has_fts = b"FIftiMain" in chm_bytes
    if not has_fts:
        raise RuntimeError("校验失败：生成的 CHM 缺少全文搜索索引 $FIftiMain！")
    print(f"[4/5] 编译成功：{len(chm_bytes):,} 字节，全文搜索索引 $FIftiMain=OK")

    # 5. 备份并输出成品
    backup_path: Optional[pathlib.Path] = None
    if backup and output_chm.exists():
        DEFAULT_BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = DEFAULT_BACKUP_DIR / f"{output_chm.stem}_{ts}.chm"
        shutil.copy2(output_chm, backup_path)
        print(f"      已自动备份旧版 -> {backup_path.relative_to(ROOT_DIR)}")

    shutil.copy2(built_chm, output_chm)
    print(f"      已输出新版 CHM -> {output_chm}")

    # 6. 可选：联动 decompile_chm.py 同步重建 HTW规则书/
    if sync_md:
        print("[5/5] 正在同步重建 HTW规则书/ Markdown 知识库 ...")
        decompile_script = ROOT_DIR / "tools" / "decompile_chm.py"
        cmd = [sys.executable, str(decompile_script), str(output_chm), "-o", str(DEFAULT_MD_DIR)]
        if backup_path and backup_path.exists():
            cmd.extend(["--old-chm", str(backup_path)])
        subprocess.run(cmd, check=True)
    else:
        print("[5/5] 完成（未开启 --sync-md，跳过重建 HTW规则书/）。")


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="HTW CHM 一体化维护与编译工具")
    parser.add_argument("--src", type=pathlib.Path, default=DEFAULT_SRC_DIR, help="CHM 源码目录（默认 CHM源码/）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_unp = sub.add_parser("unpack", help="解包 CHM 到源码目录")
    p_unp.add_argument("chm", type=pathlib.Path, help="源 .chm 路径")

    p_chk = sub.add_parser("check", help="检查源码目录完整性与悬空链接")

    p_find = sub.add_parser("find", help="在目录树中按关键词检索节点")
    p_find.add_argument("keyword", help="关键词")

    p_mk = sub.add_parser("mkdir", help="在目录树中新建目录节点")
    p_mk.add_argument("--path", required=True, help="目录路径，如 '功法运转 > ... > 专属配套技能'")

    p_add = sub.add_parser("add", help="新增或覆盖单个页面")
    p_add.add_argument("--path", required=True, help="父目录路径")
    p_add.add_argument("--title", required=True, help="页面标题")
    p_add.add_argument("--file", type=pathlib.Path, help="纯文本正文文件（UTF-8）")
    p_add.add_argument("--text", help="直接传入正文字符串")
    p_add.add_argument("--strip-first-line", action="store_true", help="自动去掉正文首行标题")
    p_add.add_argument("--image", default="11", help="目录图标编号（11=页面，3=带正文目录）")
    p_add.add_argument("--overwrite", action="store_true", help="允许覆盖同名节点")

    p_rep = sub.add_parser("replace", help="在已有页面中精准替换文本")
    p_rep.add_argument("--path", required=True, help="目标页面目录路径")
    p_rep.add_argument("--old", required=True, help="待替换文本")
    p_rep.add_argument("--new", required=True, help="新文本")
    p_rep.add_argument("--regex", action="store_true", help="使用正则表达式替换")

    p_app = sub.add_parser("append", help="向已有页面正文末尾追加文本")
    p_app.add_argument("--path", required=True, help="目标页面目录路径")
    p_app.add_argument("--text", required=True, help="追加内容")

    p_mv = sub.add_parser("move", help="移动目录节点及其子树并自动更新面包屑")
    p_mv.add_argument("--src-path", required=True, help="源节点路径")
    p_mv.add_argument("--dst-parent", required=True, help="目标父目录路径")
    p_mv.add_argument("--after", help="插入到指定同级节点之后")

    p_bld = sub.add_parser("build", help="增量编译 CHM（可选同步重建 Markdown 知识库）")
    p_bld.add_argument("-o", "--output", type=pathlib.Path, required=True, help="输出 .chm 路径")
    p_bld.add_argument("--title", help="CHM 窗口标题（默认同文件名）")
    p_bld.add_argument("--default-topic", default="零：简介.2032.htm", help="默认首页文件名")
    p_bld.add_argument("--hhw", type=pathlib.Path, default=DEFAULT_HHW_DIR, help="hhc.exe 所在目录")
    p_bld.add_argument("--sync-md", action="store_true", help="编译后同步重建 HTW规则书/")
    p_bld.add_argument("--keep-reg", action="store_true", help="保留 HKCU 的 itcc.dll 注册项")
    p_bld.add_argument("--no-backup", action="store_true", help="覆盖前不自动备份旧版")

    args = parser.parse_args()

    if args.cmd == "unpack":
        cmd_unpack(args.chm, args.src)
    elif args.cmd == "check":
        ws = CHMWorkspace(args.src)
        total, issues = ws.check()
        print(f"节点总数: {total}，问题数: {len(issues)}")
        for iss in issues:
            print("  [ERR]", iss)
        sys.exit(1 if issues else 0)
    elif args.cmd == "find":
        ws = CHMWorkspace(args.src)
        hits = [(p, n) for p, n in ws.walk() if args.keyword in p[-1] or args.keyword in n.local]
        print(f"命中 {len(hits)} 项:")
        for p, n in hits[:50]:
            print(f"  {' > '.join(p)}  [{n.local or '<目录>'}]")
    elif args.cmd == "mkdir":
        ws = CHMWorkspace(args.src)
        ws.ensure_dir(parse_path(args.path))
        ws.save()
        print(f"已创建目录: {args.path}")
    elif args.cmd == "add":
        ws = CHMWorkspace(args.src)
        if args.file:
            body = args.file.read_text(encoding="utf-8-sig").replace("\r\n", "\n").strip()
            if args.strip_first_line:
                body = body.split("\n", 1)[1].strip()
        elif args.text is not None:
            body = args.text
        else:
            raise ValueError("必须提供 --file 或 --text")
        node = ws.add_page(
            parse_path(args.path),
            args.title,
            body,
            image=args.image,
            overwrite=args.overwrite,
        )
        ws.save()
        print(f"已写入页面: {args.path} > {args.title} [{node.local}]")
    elif args.cmd == "replace":
        ws = CHMWorkspace(args.src)
        fp = ws.replace_text(parse_path(args.path), args.old, args.new, use_regex=args.regex)
        print(f"已更新页面: {fp.name}")
    elif args.cmd == "append":
        ws = CHMWorkspace(args.src)
        fp = ws.append_text(parse_path(args.path), args.text)
        print(f"已追加内容: {fp.name}")
    elif args.cmd == "move":
        ws = CHMWorkspace(args.src)
        n = ws.move_node(parse_path(args.src_path), parse_path(args.dst_parent), after_sibling=args.after)
        ws.save()
        print(f"已移动节点并刷新 {n} 个页面面包屑")
    elif args.cmd == "build":
        cmd_build(
            src_dir=args.src,
            output_chm=args.output,
            title=args.title,
            default_topic=args.default_topic,
            hhw_dir=args.hhw,
            sync_md=args.sync_md,
            keep_reg=args.keep_reg,
            backup=not args.no_backup,
        )


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(line_buffering=True)
    main()
