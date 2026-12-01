#!/usr/bin/env python3
"""把 build-guide/*.md 合并成一个自包含的单文件 HTML。

用法：
    PYTHONPATH=../.pylib python3 build_html.py
"""
import os
import re
import sys
import html as htmllib

import markdown
from pygments import highlight
from pygments.lexers import get_lexer_by_name, TextLexer
from pygments.formatters import HtmlFormatter

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = [
    ("00-overview.md", "ch00"),
    ("01-core-abstractions.md", "ch01"),
    ("02-task-polymorphism.md", "ch02"),
    ("03-schedulers.md", "ch03"),
    ("04-rebuilders-traces.md", "ch04"),
    ("05-design-space.md", "ch05"),
    ("06-advanced-modules.md", "ch06"),
    ("07-hands-on.md", "ch07"),
    ("08-glossary-faq.md", "ch08"),
]
FILE2ANCHOR = {name: anchor for name, anchor in ORDER}


def slugify(value, separator="-"):
    value = re.sub(r"[^\w\u4e00-\u9fff\s-]", "", value.strip().lower())
    value = re.sub(r"[\s_-]+", separator, value)
    return value.strip(separator)


def link_rewrite(text):
    """把 .md 章节链接改成页内锚点。"""
    def repl(m):
        href = m.group(2)
        base = href.split("#")[0]
        if base in FILE2ANCHOR:
            anchor = FILE2ANCHOR[base]
            return f'{m.group(1)}#{anchor}{m.group(3)}'
        if base == "haskell-syntax.md":
            return f'{m.group(1)}haskell-语法与语义.html{m.group(3)}'
        return m.group(0)
    return re.sub(r"(href=\")([^\"]+\.md(?:#[^\"]*)?)(\")", repl, text)


def highlight_code(html):
    def repl(m):
        lang = m.group(1) or ""
        code = htmllib.unescape(m.group(2))
        try:
            lexer = get_lexer_by_name(lang, stripnl=False) if lang else TextLexer()
        except Exception:
            lexer = TextLexer()
        body = highlight(code, lexer, HtmlFormatter(nowrap=True))
        cls = f"code-block language-{lang}" if lang else "code-block"
        return f'<pre class="{cls}"><code>{body}</code></pre>'
    return re.sub(
        r'<pre><code(?:\s+class="language-([\w+-]+)")?>(.*?)</code></pre>',
        repl, html, flags=re.S)


def convert(md_path):
    text = open(md_path, encoding="utf-8").read()
    md = markdown.Markdown(
        extensions=["tables", "fenced_code", "toc", "sane_lists", "md_in_html"],
        extension_configs={"toc": {"slugify": slugify, "permalink": False}},
    )
    body = md.convert(text)
    body = highlight_code(body)
    body = link_rewrite(body)
    return body, md.toc_tokens


def build():
    chapters, toc = [], []
    for i, (name, anchor) in enumerate(ORDER):
        path = os.path.join(HERE, name)
        if not os.path.exists(path):
            print(f"跳过缺失章节：{name}")
            continue
        body, tokens = convert(path)
        title = tokens[0]["name"] if tokens else name
        chapters.append(
            f'<section class="chapter" id="{anchor}">\n{body}\n</section>'
        )
        toc.append((anchor, title, tokens[0]["children"] if tokens else []))

    skip = {"本章小结", "自测", "检查点"}
    nav_items = []
    for anchor, title, children in toc:
        subs = "".join(
            f'<li class="toc-sub"><a href="#{c["id"]}">{htmllib.escape(c["name"])}</a></li>'
            for c in children
            if c["level"] == 2 and c["name"] not in skip
        )
        nav_items.append(
            f'<li class="toc-chapter"><a href="#{anchor}">{htmllib.escape(title)}</a>'
            f'<ul>{subs}</ul></li>'
        )

    pyg_css = HtmlFormatter(style="friendly").get_style_defs(".code-block")
    page = TEMPLATE.format(
        nav="\n".join(nav_items),
        content="\n".join(chapters),
        pygments=pyg_css,
        title="Build Systems à la Carte 源码导读",
        brand="构建系统源码导读",
        sub="Build Systems à la Carte · snowleopard/build",
        topnote="基于仓库 <code>main</code> 分支（build-1.1），1567 行 Haskell；示例输出在 GHC 9.10.3 上实际运行得到。",
    )
    out = os.path.join(HERE, "build-systems-a-la-carte-源码导读.html")
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"写出 {out}（{len(chapters)} 章，{len(page)//1024} KB）")


TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
:root {{
  --fg: #1f2328; --muted: #59636e; --border: #d1d9e0; --bg: #ffffff;
  --code-bg: #f6f8fa; --accent: #0969da; --accent-soft: #ddf4ff;
}}
* {{ box-sizing: border-box; }}
html {{ scroll-behavior: smooth; }}
body {{
  margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.75 -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC",
        "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
}}
.layout {{ display: flex; max-width: 1400px; margin: 0 auto; }}
nav.sidebar {{
  position: sticky; top: 0; align-self: flex-start;
  width: 330px; max-height: 100vh; overflow-y: auto;
  padding: 28px 20px 60px 28px; border-right: 1px solid var(--border);
  font-size: 14px;
}}
nav.sidebar .brand {{ font-weight: 700; font-size: 17px; margin-bottom: 4px; }}
nav.sidebar .sub {{ color: var(--muted); margin-bottom: 18px; font-size: 13px; }}
nav.sidebar a {{ color: var(--fg); text-decoration: none; }}
nav.sidebar a:hover {{ color: var(--accent); }}
.toc-chapter {{ margin: 10px 0 0; font-weight: 600; }}
.toc-sub {{ margin-left: 0; font-weight: 400; font-size: 13px; color: var(--muted); list-style: none; }}
.toc-sub a {{ color: var(--muted); }}
nav ul {{ padding-left: 14px; margin: 4px 0 10px; }}
main {{ flex: 1; min-width: 0; padding: 36px 56px 120px; max-width: 900px; }}
.chapter {{ border-bottom: 1px solid var(--border); padding-bottom: 40px; margin-bottom: 56px; }}
.chapter:last-child {{ border-bottom: none; }}
h1, h2, h3, h4 {{ line-height: 1.3; margin: 1.6em 0 .6em; scroll-margin-top: 20px; }}
h1 {{ font-size: 30px; margin-top: 0; }}
h2 {{ font-size: 23px; border-bottom: 1px solid var(--border); padding-bottom: .3em; }}
h3 {{ font-size: 19px; }}
h4 {{ font-size: 16px; }}
p {{ margin: .8em 0; }}
a {{ color: var(--accent); }}
blockquote {{
  margin: 1em 0; padding: .2em 1em; color: var(--muted);
  border-left: 4px solid var(--border); background: #fbfcfd;
}}
code {{ font-family: "JetBrains Mono", "SF Mono", Menlo, Consolas, monospace; font-size: .9em; }}
:not(.code-block) > code {{
  background: var(--code-bg); padding: .15em .35em; border-radius: 4px;
}}
pre.code-block {{
  background: var(--code-bg); border: 1px solid var(--border);
  border-radius: 6px; padding: 14px 16px; overflow-x: auto;
  font-size: 13.5px; line-height: 1.55;
}}
pre.code-block code {{ font-size: inherit; }}
table {{ border-collapse: collapse; margin: 1em 0; width: 100%; font-size: 14.5px; display: block; overflow-x: auto; }}
th, td {{ border: 1px solid var(--border); padding: 7px 10px; vertical-align: top; }}
th {{ background: #f6f8fa; }}
tr:nth-child(even) td {{ background: #fbfcfd; }}
details {{
  margin: .4em 0 .4em 1.2em; padding: .5em .9em; border: 1px dashed var(--border);
  border-radius: 6px; background: #fbfcfd;
}}
details summary {{ cursor: pointer; color: var(--muted); font-weight: 600; }}
details[open] summary {{ margin-bottom: .4em; }}
hr {{ border: none; border-top: 1px solid var(--border); margin: 2.2em 0; }}
ul, ol {{ padding-left: 1.6em; }}
li {{ margin: .25em 0; }}
.topnote {{
  margin: 24px 0 0; padding: 12px 16px; background: var(--accent-soft);
  border-radius: 6px; font-size: 14px; color: #1a4f7a;
}}
@media (max-width: 900px) {{
  .layout {{ display: block; }}
  nav.sidebar {{ position: static; width: auto; max-height: none; border-right: none;
                 border-bottom: 1px solid var(--border); }}
  main {{ padding: 20px 18px 80px; }}
}}
@media print {{
  nav.sidebar {{ display: none; }}
  main {{ padding: 0; max-width: none; }}
  .chapter {{ page-break-before: always; }}
}}
{pygments}
</style>
</head>
<body>
<div class="layout">
<nav class="sidebar">
  <div class="brand">{brand}</div>
  <div class="sub">{sub}</div>
  <ul>
  {nav}
  </ul>
  <div class="topnote">{topnote}</div>
</nav>
<main>
{content}
</main>
</div>
</body>
</html>
"""

def build_single(md_name, out_name, title, brand, sub, topnote):
    """把一个 md 转成独立的单文件 HTML。"""
    path = os.path.join(HERE, md_name)
    body, tokens = convert(path)
    # 独立页面里，跨章链接指向主文档的锚点
    for i in range(9):
        body = body.replace(f'href="#ch0{i}"',
                            f'href="build-systems-a-la-carte-源码导读.html#ch0{i}"')
    body = body.replace('href="README.md"',
                        'href="build-systems-a-la-carte-源码导读.html"')
    skip = {"本章小结", "自测", "检查点", "练习"}
    items = []
    for c in tokens:
        if c["level"] == 2 and c["name"] not in skip:
            items.append(
                f'<li class="toc-sub"><a href="#{c["id"]}">{htmllib.escape(c["name"])}</a></li>'
            )
    nav = ('<li class="toc-chapter"><a href="build-systems-a-la-carte-源码导读.html">'
           '← 返回《源码导读》主文档</a></li>'
           '<li class="toc-chapter">本文目录<ul>' + "".join(items) + '</ul></li>')
    page = TEMPLATE.format(
        nav=nav,
        content=f'<section class="chapter" id="doc">\n{body}\n</section>',
        pygments=HtmlFormatter(style="friendly").get_style_defs(".code-block"),
        title=title or md_name,
        brand=brand or "Haskell 语法与语义",
        sub=sub or "",
        topnote=topnote or "",
    )
    out = os.path.join(HERE, out_name)
    with open(out, "w", encoding="utf-8") as f:
        f.write(page)
    print(f"写出 {out}（{len(page)//1024} KB）")


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[1] == "--single":
        build_single(
            sys.argv[2],
            sys.argv[3],
            sys.argv[4] if len(sys.argv) > 4 else "Haskell 语法与语义",
            sys.argv[5] if len(sys.argv) > 5 else "Haskell 语法与语义",
            sys.argv[6] if len(sys.argv) > 6 else "读 build 项目的语法指南",
            '配套《Build Systems à la Carte 源码导读》。代码片段均来自仓库 <code>src/</code>，行号以 <code>main</code> 分支（build-1.1）为准。',
        )
    else:
        build()
