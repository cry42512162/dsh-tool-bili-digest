# -*- coding: utf-8 -*-
"""bili_danmaku.py —— B站视频弹幕抓取 + 高频 TOP10（精确计数 / 归一化合并计数）。

接口：
  * 主通道：/x/v2/dm/web/seg.so（protobuf，6 分钟一段，实时弹幕池，比 XML 更全）
  * 回退：  /x/v1/dm/list.so?oid=<cid>（raw deflate XML，仅实时弹幕池，上限较小）
纯标准库解析（手写 varint/protobuf 读取），不引入额外依赖。
"""
from __future__ import annotations

import html
import math
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
import zlib
from collections import Counter

import bili_digest as bd


# ---------------------------------------------------------------------------
# protobuf 最小解析
# ---------------------------------------------------------------------------

def _varint(buf: bytes, i: int):
    n = 0
    shift = 0
    while True:
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if not (b & 0x80):
            return n, i
        shift += 7
        if shift > 70:
            raise ValueError("varint too long")


def _fields(buf: bytes):
    """极简 protobuf wire 解析：只产出 (field_no, wire_type, value)。"""
    i = 0
    out = []
    n = len(buf)
    while i < n:
        tag, i = _varint(buf, i)
        field = tag >> 3
        wire = tag & 7
        if wire == 0:
            v, i = _varint(buf, i)
            out.append((field, wire, v))
        elif wire == 2:
            ln, i = _varint(buf, i)
            if i + ln > n:
                raise ValueError("truncated length-delimited field")
            out.append((field, wire, buf[i:i + ln]))
            i += ln
        elif wire == 1:
            out.append((field, wire, buf[i:i + 8]))
            i += 8
        elif wire == 5:
            out.append((field, wire, buf[i:i + 4]))
            i += 4
        elif wire == 3 or wire == 4:
            # groups 已废弃；忽略但尽力跳过
            out.append((field, wire, None))
        else:
            raise ValueError("bad wire type %d" % wire)
    return out


def _parse_dm_segment(raw: bytes) -> list:
    """解析 DmSegMobileReply（repeated DanmakuElem elems = 1）。"""
    items = []
    for f, w, v in _fields(raw):
        if f != 1 or w != 2:
            continue
        elem = {}
        for ef, ew, ev in _fields(v):
            if ew != 2 and ew != 0:
                continue
            if ef == 7 and ew == 2:
                elem['content'] = ev.decode('utf-8', errors='ignore')
            elif ef == 2 and ew == 0:
                elem['progress'] = ev
            elif ef == 3 and ew == 0:
                elem['mode'] = ev
            elif ef == 4 and ew == 0:
                elem['fontsize'] = ev
            elif ef == 5 and ew == 0:
                elem['color'] = ev
            elif ef == 6 and ew == 2:
                elem['mid_hash'] = ev.decode('utf-8', errors='ignore')
            elif ef == 8 and ew == 0:
                elem['ctime'] = ev
            elif ef == 9 and ew == 0:
                elem['weight'] = ev
            elif ef == 11 and ew == 0:
                elem['pool'] = ev
            elif ef == 1 and ew == 0:
                elem['id'] = ev
            elif ef == 12 and ew == 2:
                elem['id_str'] = ev.decode('utf-8', errors='ignore')
            elif ef == 13 and ew == 0:
                elem['attr'] = ev
        if elem.get('content') is not None:
            items.append(elem)
    return items


def _decode_xml(raw: bytes) -> str:
    for fn in (lambda b: zlib.decompress(b, -15), zlib.decompress,
               lambda b: __import__('gzip').decompress(b), lambda b: b):
        try:
            t = fn(raw)
            if b'<i>' in t or b'<d ' in t:
                return t.decode('utf-8', errors='ignore')
        except Exception:
            pass
    return raw.decode('utf-8', errors='ignore')


def _parse_dm_xml(text: str) -> list:
    items = []
    for m in re.finditer(r'<d\s+p="([^"]+)"\s*>(.*?)</d>', text, flags=re.S):
        p = html.unescape(m.group(1)).split(',')
        content = html.unescape(m.group(2))
        try:
            progress = int(round(float(p[0]) * 1000))
            mode = int(p[1])
            ctime = int(p[4]) if len(p) > 4 and p[4] else 0
            mid_hash = p[6] if len(p) > 6 else ''
            idv = p[7] if len(p) > 7 else ''
        except Exception:
            continue
        items.append({
            'content': content,
            'progress': progress,
            'mode': mode,
            'ctime': ctime,
            'mid_hash': mid_hash,
            'id_str': idv,
        })
    return items


# ---------------------------------------------------------------------------
# 抓取
# ---------------------------------------------------------------------------

def _fetch_bytes(url: str, headers: dict, timeout: int = 15):
    """返回 bytes；HTTP 304 返回 None；412/429 指数退避重试。"""
    last = None
    for attempt in range(3):
        try:
            return bd._hard_read(urllib.request.Request(url, headers=headers), timeout=timeout)
        except Exception as exc:
            last = exc
            msg = str(exc)
            if 'HTTP 304' in msg:
                return None
            if any(k in msg for k in ('HTTP 412', 'HTTP 429', 'HTTP 503')):
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
    raise last


def fetch_danmaku(v_info: dict, cookie: str = "") -> dict:
    """抓取视频的弹幕并统计 TOP10。返回 dict（含 items? 默认不返回全量）。"""
    cid = v_info.get('cid')
    aid = v_info.get('aid')
    bvid = v_info.get('bvid', '')
    duration = int(v_info.get('duration') or 0)
    if not cid:
        raise ValueError("缺少 cid，无法抓取弹幕")
    headers = {
        **bd.DEFAULT_HEADERS,
        'Cookie': cookie or bd.load_saved_cookie(),
        'Referer': f'https://www.bilibili.com/video/{bvid}',
        'Origin': 'https://www.bilibili.com',
    }
    items = []
    source = 'none'
    # 1) protobuf 分段（时长/360 向上取整；多给 1 段容错）
    seg_max = max(1, math.ceil(duration / 360)) + 1 if duration else 3
    got_proto = False
    for seg in range(1, seg_max + 1):
        url = (f"https://api.bilibili.com/x/v2/dm/web/seg.so?type=1&oid={cid}"
               f"&pid={aid}&segment_index={seg}")
        try:
            raw = _fetch_bytes(url, headers)
        except Exception as exc:
            print(f"[Warn] 弹幕分段 {seg} 失败: {str(exc)[:120]}", file=sys.stderr)
            break
        if raw is None or not raw:
            break
        try:
            elems = _parse_dm_segment(raw)
        except Exception as exc:
            print(f"[Warn] 弹幕分段 {seg} 解析失败: {str(exc)[:120]}", file=sys.stderr)
            break
        if not elems:
            # 空段也视为到底（后面没有更多）
            break
        got_proto = True
        items.extend(elems)
        time.sleep(0.15)
    # 2) XML 回退 / 补充
    if not got_proto:
        url = f"https://api.bilibili.com/x/v1/dm/list.so?oid={cid}"
        try:
            raw = _fetch_bytes(url, headers)
            if raw:
                xml_items = _parse_dm_xml(_decode_xml(raw))
                if xml_items:
                    items.extend(xml_items)
                    source = 'xml'
        except Exception as exc:
            print(f"[Warn] XML 弹幕回退失败: {str(exc)[:120]}", file=sys.stderr)
    else:
        source = 'protobuf'

    # 去重（dmid 优先）
    dedup = []
    seen = set()
    for it in items:
        content = (it.get('content') or '').strip()
        if not content:
            continue
        key = it.get('id_str') or it.get('id') or (
            it.get('progress'), it.get('mid_hash'), content)
        key = str(key)
        if key in seen:
            continue
        seen.add(key)
        dedup.append({**it, 'content': content})

    stats = summarize_danmaku(dedup, video_stat_total=int((v_info.get('stat') or {}).get('danmaku') or 0))
    stats['source'] = source
    stats['items'] = dedup
    return stats


# ---------------------------------------------------------------------------
# 统计 + 渲染
# ---------------------------------------------------------------------------

def normalize_danmaku_text(text: str) -> str:
    """归一化：NFKC / 小写 / 去空白与符号 / 连续重复字压成一个。"""
    s = unicodedata.normalize('NFKC', str(text or '')).strip().lower()
    out = []
    for ch in s:
        if ch.isspace():
            continue
        try:
            cat = unicodedata.category(ch)
        except Exception:
            cat = 'Cn'
        if cat.startswith(('P', 'S')):
            continue
        if out and out[-1] == ch:
            continue
        out.append(ch)
    return ''.join(out)


def summarize_danmaku(items: list, video_stat_total: int = 0) -> dict:
    exact = Counter()
    norm = Counter()
    norm_of = {}
    first_progress = {}
    for it in items:
        txt = (it.get('content') or '').strip()
        if not txt:
            continue
        exact[txt] += 1
        nt = normalize_danmaku_text(txt)
        if nt:
            norm[nt] += 1
            norm_of[txt] = nt
        pr = it.get('progress') or 0
        if txt not in first_progress or pr < first_progress[txt]:
            first_progress[txt] = pr
    total = sum(exact.values())
    top = []
    for i, (txt, cnt) in enumerate(
            sorted(exact.items(), key=lambda kv: (-kv[1], -norm.get(norm_of.get(kv[0], ''), 0), first_progress.get(kv[0], 0)))[:10], 1):
        nt = norm_of.get(txt, '')
        top.append({
            'rank': i,
            'text': txt,
            'count': cnt,
            'norm_text': nt,
            'norm_count': norm.get(nt, cnt),
            'first_progress': first_progress.get(txt, 0),
            'share': round(cnt / total, 4) if total else 0,
        })
    return {
        'fetched': total,
        'unique_texts': len(exact),
        'normalized_unique': len(norm),
        'video_stat_total': video_stat_total,
        'top10': top,
    }


def fmt_ms(ms) -> str:
    try:
        ms = int(ms or 0)
    except Exception:
        return "00:00"
    sec = ms // 1000
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def render_danmaku_section(stats: dict) -> list:
    """生成 Markdown 的「高频弹幕 TOP10」一节（返回行列表）。"""
    lines = ["### 🔥 高频弹幕 TOP10", ""]
    if not stats:
        return lines
    total = stats.get('fetched', 0)
    stat_total = stats.get('video_stat_total', 0)
    src = stats.get('source', '')
    src_txt = "分段弹幕接口（protobuf）" if src == 'protobuf' else ("XML 弹幕接口" if src == 'xml' else "无")
    lines.append(
        f"> 📊 本次抓到 **{total}** 条弹幕（去重后原文 {stats.get('unique_texts', 0)} 种 / "
        f"归一化后 {stats.get('normalized_unique', 0)} 种）  "
    )
    lines.append(
        f"> 🎬 视频显示弹幕总数：`{stat_total}` ｜ 来源：`{src_txt}` ｜ "
        "⚠️ 抓取的是实时弹幕池的一部分（可能因池容量/风控少于视频显示总数，非历史全量）\n"
    )
    top = stats.get('top10') or []
    if not top:
        lines.append("*（未抓到可统计的弹幕）*")
        lines.append("")
        return lines
    lines.append("| # | 弹幕原文 | 精确次数 | 归一化合并数 | 首现时间 | 占比 |")
    lines.append("| :-: | :--- | :-: | :-: | :-: | :-: |")
    for t in top:
        txt = str(t.get('text') or '').replace('|', '\\|').replace('\n', ' ')
        if len(txt) > 60:
            txt = txt[:57] + '…'
        lines.append(
            f"| {t.get('rank')} | {txt} | {t.get('count')} | {t.get('norm_count')} | "
            f"`{fmt_ms(t.get('first_progress'))}` | {t.get('share', 0) * 100:.2f}% |"
        )
    lines.append("")
    lines.append("> 说明：精确次数按原文（去首尾空白）统计；归一化合并数为 NFKC/去空白符号/小写/连续重复字压缩后的同族计数。")
    lines.append("")
    return lines
