"""把 PRD markdown 转成可直接阅读的 HTML（零依赖，正则渲染）。

用法：python tools/md2html.py docs/00-产品需求文档-PRD.md 产品需求文档.html
"""
import html
import os
import re
import sys

CSS = """
:root{--bg:#0a0c10;--sf:#11141a;--sf2:#161a22;--sf3:#1c212b;--ln:#242a36;
--ln2:#2e3543;--tx:#e9edf4;--tx2:#a7b0c0;--tx3:#6f7889;--acc:#4c8dff;
--acc2:#6da2ff;--ok:#35d399;--warn:#f5b544;--bad:#f4685f;
--mono:ui-monospace,"SF Mono",Consolas,monospace;
--font:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
*,*::before,*::after{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);font-family:var(--font);
font-size:14px;line-height:1.78;-webkit-font-smoothing:antialiased}
.doc{max-width:960px;margin:0 auto;padding:44px 40px 120px}
h1{font-size:28px;margin:0 0 26px;padding-bottom:14px;
border-bottom:1px solid var(--ln);letter-spacing:-.02em}
h2{font-size:19px;margin:44px 0 16px;padding:10px 0 10px 14px;
border-left:3px solid var(--acc);background:linear-gradient(90deg,var(--sf2),transparent);
border-radius:0 6px 6px 0}
h3{font-size:15px;margin:26px 0 10px;color:var(--acc2)}
h4{font-size:13.5px;margin:18px 0 8px}
p{margin:0 0 13px}
a{color:var(--acc)}
strong{color:#fff;font-weight:620}
code{font-family:var(--mono);font-size:12.5px;background:#07090c;
border:1px solid var(--ln);padding:1px 5px;border-radius:4px;color:#9ecbff}
pre{background:#07090c;border:1px solid var(--ln);border-radius:8px;
padding:14px 16px;overflow-x:auto;margin:0 0 16px}
pre code{background:none;border:none;padding:0;color:#c7d2e3;font-size:12.5px;
line-height:1.72;display:block;white-space:pre}
table{width:100%;border-collapse:separate;border-spacing:0;font-size:12.5px;
margin:0 0 18px;background:var(--sf);border:1px solid var(--ln);
border-radius:8px;overflow:hidden}
th{text-align:left;font-size:10.5px;letter-spacing:.05em;text-transform:uppercase;
color:var(--tx3);background:var(--sf2);padding:9px 13px;
border-bottom:1px solid var(--ln);font-weight:560}
td{padding:8px 13px;border-bottom:1px solid #1a1e26;vertical-align:top}
tr:last-child td{border-bottom:none}
tbody tr:hover td{background:#151920}
blockquote{margin:0 0 16px;padding:10px 16px;border-left:3px solid var(--warn);
background:var(--sf2);border-radius:0 6px 6px 0;color:var(--tx2)}
blockquote p:last-child{margin:0}
hr{border:none;border-top:1px solid var(--ln);margin:32px 0}
ul,ol{margin:0 0 14px;padding-left:24px}
li{margin-bottom:5px}
li>ul,li>ol{margin:6px 0 0}
::-webkit-scrollbar{width:10px;height:10px}
::-webkit-scrollbar-thumb{background:#2b3240;border-radius:5px}
"""


def inline(t):
    """行内渲染：code 先抽出来，避免被后续规则破坏。"""
    codes = []

    def stash(m):
        codes.append(m.group(1))
        return '\x00C%d\x00' % (len(codes) - 1)

    t = re.sub(r'`([^`\n]+)`', stash, t)
    t = html.escape(t)
    t = re.sub(r'\*\*([^*]+)\*\*', r'<strong>\1</strong>', t)
    t = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'<em>\1</em>', t)
    t = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', t)
    for i, c in enumerate(codes):
        t = t.replace('\x00C%d\x00' % i,
                      '<code>%s</code>' % html.escape(c))
    return t


def convert(md):
    lines = md.split('\n')
    out, i, n = [], 0, len(lines)
    list_stack = []          # 'ul' / 'ol'

    def close_lists():
        while list_stack:
            out.append('</%s>' % list_stack.pop())

    while i < n:
        ln = lines[i]

        # 代码块
        if ln.strip().startswith('```'):
            close_lists()
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith('```'):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append('<pre><code>%s</code></pre>'
                       % html.escape('\n'.join(buf)))
            continue

        # 空行
        if not ln.strip():
            close_lists()
            i += 1
            continue

        # 分隔线
        if re.match(r'^\s*---+\s*$', ln):
            close_lists()
            out.append('<hr>')
            i += 1
            continue

        # 标题
        m = re.match(r'^(#{1,4})\s+(.*)$', ln)
        if m:
            close_lists()
            lvl = len(m.group(1))
            out.append('<h%d>%s</h%d>' % (lvl, inline(m.group(2)), lvl))
            i += 1
            continue

        # 表格
        if ln.strip().startswith('|') and i + 1 < n and \
                re.match(r'^\s*\|[\s:|-]+\|\s*$', lines[i + 1]):
            close_lists()
            def cells(row):
                row = row.strip()
                if row.startswith('|'):
                    row = row[1:]
                if row.endswith('|'):
                    row = row[:-1]
                return [c.strip() for c in row.split('|')]

            head = cells(ln)
            i += 2
            body = []
            while i < n and lines[i].strip().startswith('|'):
                body.append(cells(lines[i]))
                i += 1
            out.append('<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>'
                       % (''.join('<th>%s</th>' % inline(c) for c in head),
                          ''.join('<tr>%s</tr>' % ''.join(
                              '<td>%s</td>' % inline(c) for c in r)
                              for r in body)))
            continue

        # 引用
        if ln.strip().startswith('>'):
            close_lists()
            buf = []
            while i < n and lines[i].strip().startswith('>'):
                buf.append(re.sub(r'^\s*>\s?', '', lines[i]))
                i += 1
            out.append('<blockquote>%s</blockquote>'
                       % ''.join('<p>%s</p>' % inline(x) for x in buf))
            continue

        # 有序列表
        m = re.match(r'^(\s*)(\d+)\.\s+(.*)$', ln)
        if m:
            if not list_stack or list_stack[-1] != 'ol':
                close_lists()
                out.append('<ol>')
                list_stack.append('ol')
            out.append('<li>%s</li>' % inline(m.group(3)))
            i += 1
            continue

        # 无序列表
        m = re.match(r'^(\s*)[-*+]\s+(.*)$', ln)
        if m:
            if not list_stack or list_stack[-1] != 'ul':
                close_lists()
                out.append('<ul>')
                list_stack.append('ul')
            out.append('<li>%s</li>' % inline(m.group(2)))
            i += 1
            continue

        # 普通段落
        close_lists()
        buf = [ln]
        i += 1
        while i < n and lines[i].strip() and \
                not re.match(r'^(#{1,4}\s|\s*[-*+]\s|\s*\d+\.\s|>|\||```|-)',
                             lines[i]):
            buf.append(lines[i])
            i += 1
        out.append('<p>%s</p>' % inline(' '.join(x.strip() for x in buf)))

    close_lists()
    return '\n'.join(out)


def main():
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else 'out.html'
    md = open(src, encoding='utf-8').read()
    title = '文档'
    m = re.search(r'^#\s+(.+)$', md, re.M)
    if m:
        title = m.group(1)
    page = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>%s</title><style>%s</style></head><body><div class="doc">'
            '%s</div></body></html>'
            % (html.escape(title), CSS, convert(md)))
    open(dst, 'w', encoding='utf-8').write(page)
    print('  %s  →  %s  (%d KB)'
          % (os.path.basename(src), dst,
             round(os.path.getsize(dst) / 1024, 1)))


if __name__ == '__main__':
    main()
