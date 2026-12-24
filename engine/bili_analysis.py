# -*- coding: utf-8 -*-
"""bili_analysis.py —— 评论区延伸分析：
  1) 账号足迹：在指定范围内扫描某 UID 的主楼/楼中楼发言（不是全站历史，报告写清覆盖范围）
  2) 跨视频雷同评论：归一化精确匹配 + 可选的近似重复聚类（字符 n-gram Jaccard）

注意：B站没有“按 UID 查全站历史评论”的公开接口。账号足迹只能扫描你选定的视频范围，
报告与 UI 都会明确提示这一点。所有评论都复用 bili_digest 的全量评论抓取（含全部楼中楼）。
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
import unicodedata
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import bili_digest as bd


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def _timestamp_name() -> str:
    return datetime.now().strftime('%Y%m%d_%H%M%S')


def _parse_bvids(text: str):
    # BVID 的 BV 后 10 位是大小写敏感的 base62 编码，不能 .upper()（否则全变 404）
    return list(dict.fromkeys(re.findall(r'(BV[a-zA-Z0-9]{10})', str(text or ''), re.I)))


def resolve_account_mid(target: str, cookie: str = "") -> tuple:
    """UID 直接返回；否则按昵称搜一个用户（取首个结果）。返回 (mid, uname)。"""
    t = str(target or '').strip()
    if t.isdigit():
        return t, ""
    if not t:
        raise ValueError("目标账号不能为空")
    url = ("https://api.bilibili.com/x/web-interface/search/type?search_type=bili_user&keyword="
           + urllib.parse.quote(t) + "&page=1")
    data = bd.http_get_json(url, headers={'Referer': 'https://search.bilibili.com/'}, cookie=cookie)
    if data.get('code') != 0:
        raise RuntimeError(f"搜索用户失败: [{data.get('code')}] {data.get('message')}")
    res = (data.get('data') or {}).get('result') or []
    for it in res:
        mid = it.get('mid')
        if mid:
            uname = re.sub(r'<[^>]+>', '', it.get('uname') or '')
            return str(mid), uname
    raise RuntimeError(f"未找到昵称包含「{t}」的用户，请直接填 UID")


def _resolve_scope_videos(scope_kind: str, scope_value: str, max_videos: int,
                          cookie: str, progress=None) -> list:
    """返回 [{bvid,title}]；scope_kind: videos|keyword|up。"""
    seen = set()
    out = []

    def add(bvid, title=''):
        if bvid and bvid not in seen and len(out) < max_videos:
            seen.add(bvid)
            out.append({'bvid': bvid, 'title': title})

    if scope_kind == 'videos':
        for bv in _parse_bvids(scope_value):
            add(bv)
        if not out:
            raise ValueError("视频列表里没有解析出 BV 号（每行一个 BV 或视频链接）")
        return out
    if scope_kind == 'keyword':
        kw = str(scope_value or '').strip()
        if not kw:
            raise ValueError("关键词不能为空")
        vids = bd.search_bilibili_videos(kw, count=max_videos, cookie=cookie)
        for v in vids:
            add(v.get('bvid'), v.get('title') or '')
        if not out:
            raise RuntimeError(f"关键词「{kw}」没有搜到视频")
        return out
    if scope_kind == 'up':
        mid = bd.resolve_up_mid(str(scope_value or '').strip())
        if progress:
            progress(f"正在拉取 UP主 {mid} 的投稿视频列表…")
        vids, total = bd.get_user_video_list(mid, order='pubdate', page_size=50, cookie=cookie)
        vids.sort(key=lambda v: v.get('pubdate', 0), reverse=True)
        for v in vids:
            add(v.get('bvid'), v.get('title') or '')
        if not out:
            raise RuntimeError("该 UP 主没有投稿视频")
        return out
    raise ValueError(f"不支持的 scope_kind: {scope_kind}")


# ---------------------------------------------------------------------------
# 账号足迹
# ---------------------------------------------------------------------------

def _iter_video_comments(bvid: str, cookie: str, comment_mode: str = 'all_100',
                         progress=None):
    """抓一个视频的全部评论（含楼中楼）。返回 (v_info, comments, mode_desc)。"""
    v_info = bd.get_video_view(bvid, cookie=cookie)
    total_reply = (v_info.get('stat') or {}).get('reply', 0)
    comments, mode_desc = bd.get_video_comments(
        aid=v_info['aid'],
        total_reply_count=total_reply,
        comment_mode=comment_mode,
        max_count=20,
        include_replies=True,
        cookie=cookie,
        comment_type=1,
        refer_url=f"https://www.bilibili.com/video/{bvid}",
    )
    if progress:
        nested = sum(len(c.get('sub_replies') or []) for c in comments)
        progress(f"  {bvid}：主楼 {len(comments)} 条 / 楼中楼 {nested} 条（{mode_desc}）")
    return v_info, comments, mode_desc


def _write_json(path: Path, payload: dict) -> str:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    return str(path.resolve())


def run_account_footprint(target_user: str, scope_kind: str, scope_value: str,
                          max_videos: int = 10, output_path: str = None,
                          comment_mode: str = 'all_100', cookie: str = "") -> dict:
    """扫描目标账号在所选视频范围下的评论（主楼+全部楼中楼）。"""
    active_cookie = cookie.strip() if cookie else bd.load_saved_cookie()
    t0 = time.time()
    target_mid, uname_hint = resolve_account_mid(target_user, active_cookie)
    print(f"[*] 目标账号 UID={target_mid} {('(' + uname_hint + ')') if uname_hint else ''}，范围: {scope_kind}", file=sys.stderr)

    videos = _resolve_scope_videos(scope_kind, scope_value, max_videos, active_cookie,
                                   progress=lambda m: print("[*] " + m, file=sys.stderr))
    print(f"[*] 即将扫描 {len(videos)} 个视频（评论模式 {comment_mode}，含全部楼中楼）", file=sys.stderr)

    hits = []
    scanned = []
    main_total = 0
    nested_total = 0
    failed = []
    target_key = str(target_mid)
    for idx, v in enumerate(videos, 1):
        bvid = v['bvid']
        print(f"[{idx}/{len(videos)}] 扫描视频 {bvid} ...", file=sys.stderr)
        try:
            v_info, comments, mode_desc = _iter_video_comments(bvid, active_cookie, comment_mode)
        except Exception as exc:
            failed.append({'bvid': bvid, 'error': str(exc)[:200]})
            print(f"[!] 扫描 {bvid} 失败: {str(exc)[:120]}", file=sys.stderr)
            continue
        title = v_info.get('title') or v.get('title') or ''
        sub_by_id = {}
        for c in comments:
            sub_by_id[str(c.get('rpid'))] = c.get('uname') or ''
            for s in (c.get('sub_replies') or []):
                sub_by_id[str(s.get('rpid'))] = s.get('uname') or ''
        scanned.append({'bvid': bvid, 'title': title, 'main_count': len(comments),
                        'nested_count': sum(len(c.get('sub_replies') or []) for c in comments)})
        main_total += len(comments)
        nested_total += sum(len(c.get('sub_replies') or []) for c in comments)

        for c in comments:
            if str(c.get('mid')) == target_key:
                hits.append({
                    'bvid': bvid, 'video_title': title, 'comment_type': '主楼评论',
                    'uname': c.get('uname') or '', 'mid': c.get('mid'), 'ctime': c.get('ctime') or 0,
                    'like': c.get('like') or 0, 'message': c.get('message') or '',
                    'rpid': c.get('rpid'), 'root': c.get('rpid'), 'parent': 0,
                    'reply_to': None, 'link': f"https://www.bilibili.com/video/{bvid}#reply{c.get('rpid')}",
                })
            for s in (c.get('sub_replies') or []):
                if str(s.get('mid')) != target_key:
                    continue
                try:
                    pid = str(s.get('parent') or '')
                    if pid and pid != str(c.get('rpid')):
                        pname = sub_by_id.get(pid) or ''
                    else:
                        pname = c.get('uname') or ''
                except Exception:
                    pname = ''
                hits.append({
                    'bvid': bvid, 'video_title': title, 'comment_type': '楼中楼回复',
                    'uname': s.get('uname') or '', 'mid': s.get('mid'), 'ctime': s.get('ctime') or 0,
                    'like': s.get('like') or 0, 'message': s.get('message') or '',
                    'rpid': s.get('rpid'), 'root': c.get('rpid'), 'parent': s.get('parent') or 0,
                    'reply_to': pname or None,
                    'link': f"https://www.bilibili.com/video/{bvid}#reply{s.get('rpid')}",
                })
        time.sleep(0.3)

    hits.sort(key=lambda h: (h.get('ctime') or 0), reverse=True)

    # 渲染 Markdown
    scope_desc = {'videos': '指定视频列表', 'keyword': '关键词搜索结果',
                  'up': 'UP主最新投稿视频'}.get(scope_kind, scope_kind)
    lines = [
        f"# 🔍 B站账号足迹扫描报告：{uname_hint or target_mid}\n",
        f"> 🎯 **目标账号**：`{target_mid}`{'（' + uname_hint + '）' if uname_hint else ''}  \n"
        f"> 🌐 **扫描范围**：`{scope_desc}` → `{str(scope_value)[:120]}`  \n"
        f"> 📺 **覆盖视频**：`{len(scanned)}` 个 ｜ 💬 **扫描主楼**：`{main_total}` 条 ｜ "
        f"🧵 **扫描楼中楼**：`{nested_total}` 条 ｜ 🎯 **命中发言**：`{len(hits)}` 条  \n"
        f"> ⏱️ **评论模式**：`{comment_mode}`（含全部楼中楼） ｜ 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`  \n",
        "> ⚠️ **重要说明**：B站没有公开“按 UID 查全站历史评论”的接口，本报告**只覆盖上面所选范围的视频评论区**；"
        "未扫描到的视频/动态/直播等处的发言不包含在内，不能当作该账号的全站历史。\n",
        "### 📺 覆盖扫描的视频\n",
    ]
    for i, sv in enumerate(scanned, 1):
        lines.append(f"{i}. [{sv['title']}](https://www.bilibili.com/video/{sv['bvid']}) (`{sv['bvid']}`) "
                     f"· 主楼 {sv['main_count']} / 楼中楼 {sv['nested_count']}")
    if failed:
        lines.append("\n> ⚠️ 扫描失败：")
        for f in failed:
            lines.append(f"> - {f['bvid']}：{f['error']}")
    lines += ["\n### 💬 命中发言（按时间倒序）\n"]
    if not hits:
        lines.append(f"> 在本次扫描的 {len(scanned)} 个视频里没有发现 UID `{target_mid}` 的主楼或楼中楼发言。\n")
    for i, h in enumerate(hits, 1):
        lines.append(f"#### #{i} [{h.get('uname','')}](https://space.bilibili.com/{h.get('mid','')}) ｜ {h['comment_type']} ｜ 👍 {h.get('like',0)} ｜ 🕒 {bd.format_pubdate(h.get('ctime',0))}")
        lines.append(f"**所在视频**：[{h['video_title']}](https://www.bilibili.com/video/{h['bvid']})（`{h['bvid']}`）")
        if h.get('reply_to'):
            lines.append(f"> 回复对象：**@{h['reply_to']}**")
        lines.append(h.get('message') or '')
        lines.append(f"[原评论直达]({h['link']})")
        lines.append("---")

    md = "\n".join(lines) + f"\n\n*Generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*"

    out_file = _resolve_out_file(output_path, f"账号足迹_{bd.sanitize_component(str(target_mid), 30)}_{_timestamp_name()}.md")
    out_file.write_text(md, encoding='utf-8')
    json_file = _write_json(out_file.with_suffix('.json'), {
        'schemaVersion': 1, 'kind': 'account-footprint', 'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'target_mid': str(target_mid), 'uname_hint': uname_hint, 'scope_kind': scope_kind,
        'scope_value': scope_value, 'comment_mode': comment_mode,
        'scanned_videos': scanned, 'failed': failed,
        'coverage': {'main_total': main_total, 'nested_total': nested_total, 'hit_count': len(hits)},
        'hits': hits,
    })

    return {
        'status': 'success', 'kind': 'account-footprint',
        'target_user': str(target_user), 'target_mid': str(target_mid),
        'uname': uname_hint, 'scanned_videos_count': len(scanned),
        'failed_count': len(failed), 'main_total': main_total, 'nested_total': nested_total,
        'hit_comments_count': len(hits), 'output_file': str(out_file.resolve()),
        'json_file': json_file,
        'markdown_preview': md[:3000] + ('\n\n…(已完整保存)' if len(md) > 3000 else ''),
        'elapsed_sec': round(time.time() - t0, 1),
    }


def _resolve_out_file(output_path: str, default_name: str) -> Path:
    if not output_path:
        bd.ensure_default_dir()
        return bd.DEFAULT_OUTPUT_DIR / default_name
    p = Path(output_path)
    if p.is_dir() or not p.suffix:
        p.mkdir(parents=True, exist_ok=True)
        return p / default_name
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------
# 雷同评论
# ---------------------------------------------------------------------------

def normalize_comment_text(text: str) -> str:
    """评论归一化：NFKC + 小写 + 仅保留字母/数字/汉字（去掉空白、标点、emoji）。"""
    s = unicodedata.normalize('NFKC', str(text or '')).lower()
    out = []
    for ch in s:
        if ch.isalnum():
            out.append(ch)
    return ''.join(out)


def _shingles(norm: str):
    """字符 3-gram 集合（短文本退化为全部子串）。"""
    if len(norm) < 3:
        return {norm} if norm else set()
    return {norm[i:i + 3] for i in range(len(norm) - 2)}


class _UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra


def _collect_comment_items(bvid: str, v_info: dict, comments: list) -> list:
    items = []
    title = v_info.get('title') or ''
    for c in comments:
        if (c.get('message') or '').strip():
            items.append({
                'bvid': bvid, 'video_title': title, 'kind': '主楼',
                'uname': c.get('uname') or '', 'mid': c.get('mid'),
                'ctime': c.get('ctime') or 0, 'like': c.get('like') or 0,
                'message': c.get('message') or '', 'rpid': c.get('rpid'),
                'root': c.get('rpid'), 'parent': 0,
                'link': f"https://www.bilibili.com/video/{bvid}#reply{c.get('rpid')}",
            })
        for s in (c.get('sub_replies') or []):
            if (s.get('message') or '').strip():
                items.append({
                    'bvid': bvid, 'video_title': title, 'kind': '楼中楼',
                    'uname': s.get('uname') or '', 'mid': s.get('mid'),
                    'ctime': s.get('ctime') or 0, 'like': s.get('like') or 0,
                    'message': s.get('message') or '', 'rpid': s.get('rpid'),
                    'root': c.get('rpid'), 'parent': s.get('parent') or 0,
                    'link': f"https://www.bilibili.com/video/{bvid}#reply{s.get('rpid')}",
                })
    return items


def run_duplicate_analysis(video_list: str = "", keyword: str = "", count: int = 5,
                           min_len: int = 6, threshold: float = 0.85,
                           include_near: bool = True, output_path: str = None,
                           comment_mode: str = 'all_100', cookie: str = "") -> dict:
    """多视频评论区雷同检测。支持精确（归一化后相同）与近似（字符 3-gram Jaccard）."""
    active_cookie = cookie.strip() if cookie else bd.load_saved_cookie()
    t0 = time.time()
    bvids = _parse_bvids(video_list) if video_list else []
    if not bvids and keyword:
        vids = bd.search_bilibili_videos(keyword, count=max(count, 1), cookie=active_cookie)
        bvids = [v['bvid'] for v in vids]
    bvids = list(dict.fromkeys(bvids))[:20]
    if len(bvids) < 2:
        raise ValueError("至少需要 2 个视频（BV 号/链接，每行一个；或用关键词搜出至少 2 个视频）")

    print(f"[*] 雷同评论分析：{len(bvids)} 个视频，模式={comment_mode}，min_len={min_len}，"
          f"threshold={threshold}，近似={include_near}", file=sys.stderr)

    all_items = []
    scanned = []
    failed = []
    for idx, bv in enumerate(bvids, 1):
        print(f"[{idx}/{len(bvids)}] 抓取 {bv} 的评论…", file=sys.stderr)
        try:
            v_info, comments, _ = _iter_video_comments(bv, active_cookie, comment_mode)
        except Exception as exc:
            failed.append({'bvid': bv, 'error': str(exc)[:200]})
            print(f"[!] {bv} 抓取失败: {str(exc)[:120]}", file=sys.stderr)
            continue
        its = _collect_comment_items(bv, v_info, comments)
        all_items.extend(its)
        scanned.append({'bvid': bv, 'title': v_info.get('title') or '', 'comments': len(its)})
        time.sleep(0.3)

    # 归一化
    usable = []
    for it in all_items:
        n = normalize_comment_text(it.get('message') or '')
        if len(n) < min_len:
            continue
        usable.append((n, it))

    groups = defaultdict(list)
    for n, it in usable:
        groups[n].append(it)

    # 精确组（跨 ≥2 个视频）
    exact_groups = {}
    for n, arr in groups.items():
        vs = {x['bvid'] for x in arr}
        if len(vs) >= 2:
            exact_groups[n] = arr

    near_pairs = []
    if include_near and len(groups) > 1:
        # 倒排索引 + 候选对计数
        inv = defaultdict(list)
        for n in groups:
            for g in _shingles(n):
                inv[g].append(n)
        pair_overlap = Counter()
        for g, arr in inv.items():
            if len(arr) > 800 or len(arr) < 2:
                continue
            arr = sorted(arr)
            for i in range(len(arr)):
                for j in range(i + 1, len(arr)):
                    pair_overlap[(arr[i], arr[j])] += 1
        sets = {n: _shingles(n) for n in groups}
        for (a, b), ov in pair_overlap.items():
            if a in exact_groups and b in exact_groups:
                continue
            jac = ov / max(1, len(sets[a]) + len(sets[b]) - ov)
            if jac >= threshold:
                near_pairs.append({'a': a, 'b': b, 'score': round(jac, 4)})

    # 用并查集把 exact/near 关系连成簇
    uf = _UF()
    for n in groups:
        uf.find(n)
    for n in exact_groups:
        uf.find(n)
    for p in near_pairs:
        uf.union(p['a'], p['b'])

    clusters_by_root = defaultdict(set)
    for n in groups:
        clusters_by_root[uf.find(n)].add(n)
    # 只保留有跨视频重复的簇
    clusters = []
    for root, ns in clusters_by_root.items():
        arr = []
        for n in ns:
            arr.extend(groups[n])
        videos = {x['bvid'] for x in arr}
        if len(videos) < 2:
            continue
        # 代表文案：取出现次数最多的原文
        reps = Counter(x['message'] for x in arr)
        rep = reps.most_common(1)[0][0] if reps else ''
        # 是否全部归一化相同
        is_exact = len({normalize_comment_text(x['message']) for x in arr}) == 1
        mids = {str(x.get('mid')) for x in arr if x.get('mid')}
        clusters.append({'items': arr, 'videos': sorted(videos), 'representative': rep,
                         'is_exact': is_exact, 'member_count': len(arr),
                         'author_count': len(mids)})
    clusters.sort(key=lambda c: (-c['member_count'], -len(c['videos'])))
    exact_count = sum(1 for c in clusters if c['is_exact'])

    # Markdown 报告
    lines = [
        f"# 🧬 B站跨视频雷同评论分析报告\n",
        f"> 🎬 **分析视频数**：`{len(scanned)}` ｜ 💬 **参与分析评论**：`{len(usable)}` 条（已过滤短于 {min_len} 字的）  \n"
        f"> 🎯 **精确雷同组**：`{exact_count}` ｜ 🧬 **近似雷同组**：`{len(clusters) - exact_count}` ｜ "
        f"⚙️ **归一化**：NFKC+小写+去空白/标点/emoji ｜ **近似阈值**：`{threshold}`（3-gram Jaccard）  \n"
        f"> 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n",
        "### 📺 分析来源视频\n",
    ]
    for i, sv in enumerate(scanned, 1):
        lines.append(f"{i}. [{sv['title']}](https://www.bilibili.com/video/{sv['bvid']}) (`{sv['bvid']}`) · {sv['comments']} 条评论")
    if failed:
        lines.append("\n> ⚠️ 抓取失败：")
        for f in failed:
            lines.append(f"> - {f['bvid']}：{f['error']}")
    lines.append("\n---\n")
    if not clusters:
        lines.append(f"> 在 {len(scanned)} 个视频的 {len(usable)} 条长评论中，没有发现跨视频的归一化相同评论"
                     + ("，也没有发现达到相似度阈值的近似评论。" if include_near else "。")) 
    for ci, c in enumerate(clusters[:200], 1):
        lines.append(f"### 雷同组 #{ci} · {c['member_count']} 次 ｜ 跨 {len(c['videos'])} 个视频 ｜ {c['author_count']} 个账号 ｜ {'精确' if c['is_exact'] else '近似'}")
        lines.append(f"> **文案代表**：{c['representative']}")
        lines.append("")
        for it in sorted(c['items'], key=lambda x: (-(x.get('like') or 0), x.get('ctime') or 0)):
            lines.append(f"- **[{it.get('uname','')}](https://space.bilibili.com/{it.get('mid','')})** "
                         f"· [视频](https://www.bilibili.com/video/{it['bvid']}) `{it['bvid']}` "
                         f"· {it['kind']} · 👍 {it.get('like',0)} · 🕒 {bd.format_pubdate(it.get('ctime',0))} "
                         f"· [原评论]({it['link']})：{it['message']}")
        lines.append("")
    md = "\n".join(lines) + f"\n\n*Generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*"

    out_file = _resolve_out_file(output_path, f"雷同评论分析_{_timestamp_name()}.md")
    out_file.write_text(md, encoding='utf-8')
    json_file = _write_json(out_file.with_suffix('.json'), {
        'schemaVersion': 1, 'kind': 'comment-duplicates', 'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'params': {'min_len': min_len, 'threshold': threshold, 'include_near': include_near, 'comment_mode': comment_mode},
        'scanned_videos': scanned, 'failed': failed, 'analyzed_comments': len(usable),
        'exact_group_count': exact_count, 'near_group_count': len(clusters) - exact_count,
        'near_pairs': near_pairs[:200],
        'clusters': [{'representative': c['representative'], 'is_exact': c['is_exact'],
                      'member_count': c['member_count'], 'author_count': c['author_count'],
                      'videos': c['videos'], 'items': c['items']} for c in clusters[:200]],
    })

    return {
        'status': 'success', 'kind': 'comment-duplicates',
        'videos_scanned': len(scanned), 'videos_failed': len(failed),
        'comments_analyzed': len(usable), 'exact_group_count': exact_count,
        'near_group_count': len(clusters) - exact_count, 'total_group_count': len(clusters),
        'output_file': str(out_file.resolve()), 'json_file': json_file,
        'markdown_preview': md[:3000] + ('\n\n…(已完整保存)' if len(md) > 3000 else ''),
        'elapsed_sec': round(time.time() - t0, 1),
    }
