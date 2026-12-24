# -*- coding: utf-8 -*-
"""
bili_subtitle_export.py —— 从 bili-digest 字幕 Markdown 导出 SRT / 逐句文本 / 段落版文本。

用法：
    python bili_subtitle_export.py <字幕版.md> [--outdir 输出目录] [--basename 前缀]

输入格式（bili-digest 生成的字幕块）：
    - **⏱️ `00:15`** 如何在新的框架中

输出（默认同目录、同前缀）：
    <basename>.srt        标准字幕（起止时间按相邻句推算，末句 +3s）
    <basename>_逐句.txt    带时间戳的逐句文本
    <basename>_段落.txt    合并短句后的自然段落（遇句末标点或约 8 句切段）
"""
import os
import re
import sys

LINE_RE = re.compile(r'^- \*\*⏱️ `(?P<ts>\d{2}:\d{2}(?::\d{2})?)`\*\* (?P<text>.*)$')


def to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.split(':')]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def fmt_srt_time(sec: float) -> str:
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f'{h:02d}:{m:02d}:{s:02d},{ms:03d}'


def main():
    if len(sys.argv) < 2:
        print('用法: python bili_subtitle_export.py <字幕版.md> [--outdir 目录] [--basename 前缀]')
        return 2

    src = sys.argv[1]
    outdir = os.path.dirname(os.path.abspath(src))
    basename = os.path.splitext(os.path.basename(src))[0]
    args = sys.argv[2:]
    for i, a in enumerate(args):
        if a == '--outdir' and i + 1 < len(args):
            outdir = args[i + 1]
        if a == '--basename' and i + 1 < len(args):
            basename = args[i + 1]

    entries = []
    with open(src, encoding='utf-8') as fh:
        for line in fh:
            m = LINE_RE.match(line.rstrip('\n'))
            if m:
                entries.append([to_seconds(m.group('ts')), m.group('text').strip()])

    if not entries:
        print('[!] 未在文件中找到字幕行（格式应为 - **⏱️ `mm:ss`** 文本）')
        return 1

    # 起止时间：下一句开始即本句结束；间隔过大按 4s 封顶；末句 +3s
    spans = []
    for idx, (start, text) in enumerate(entries):
        if idx + 1 < len(entries):
            nxt = entries[idx + 1][0]
            end = min(nxt, start + 6) if nxt > start else start + 1
        else:
            end = start + 3
        spans.append((start, max(end, start + 1), text))

    os.makedirs(outdir, exist_ok=True)
    srt_path = os.path.join(outdir, basename + '.srt')
    with open(srt_path, 'w', encoding='utf-8', newline='\n') as fh:
        for i, (start, end, text) in enumerate(spans, 1):
            fh.write(f'{i}\n{fmt_srt_time(start)} --> {fmt_srt_time(end)}\n{text}\n\n')

    ts_path = os.path.join(outdir, basename + '_逐句.txt')
    with open(ts_path, 'w', encoding='utf-8', newline='\n') as fh:
        for start, _end, text in spans:
            fh.write(f'[{start // 60:02d}:{start % 60:02d}] {text}\n')

    # 段落版：短句拼接，遇句末标点收段，否则最多 8 句一段
    para_path = os.path.join(outdir, basename + '_段落.txt')
    END_PUNCT = '。！？!?；;'
    buf, sent_count = '', 0
    with open(para_path, 'w', encoding='utf-8', newline='\n') as fh:
        for start, _end, text in spans:
            buf += text.strip()
            sent_count += 1
            if (buf and buf[-1] in END_PUNCT) or sent_count >= 8:
                fh.write(f'[{start // 60:02d}:{start % 60:02d}] {buf}\n')
                buf, sent_count = '', 0
        # 若结尾残留
        if buf:
            fh.write(f'[{spans[-1][0] // 60:02d}:{spans[-1][0] % 60:02d}] {buf}\n')

    print(f'[OK] 字幕 {len(spans)} 句 -> {srt_path}')
    print(f'     {ts_path}')
    print(f'     {para_path}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
