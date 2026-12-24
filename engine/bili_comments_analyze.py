# -*- coding: utf-8 -*-
"""快速统计 bili-digest 评论 Markdown：点赞分布、高赞榜单、关键词主题分布。"""
import re
import sys
from collections import Counter

HEAD_RE = re.compile(
    r'^#### #\d+\s+\[(?P<name>[^\]]+)\]\(https://space\.bilibili\.com/(?P<mid>\d+)\)\s+'
    r'`Lv\.(?P<level>\d+)`\s*(?:\[大会员\])?\s*｜\s*👍\s*(?P<like>\d+)\s*｜\s*🕒\s*(?P<ctime>\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})'
)
SUB_RE = re.compile(
    r'^> - \*\*\[(?P<name>[^\]]+)\]\(https://space\.bilibili\.com/(?P<mid>\d+)\)\*\*'
    r'(?:\s*👍\s*(?P<like>\d+))?\s*:\s*(?P<msg>.*)$'
)

BUCKETS = {
    '国产替代/自研': ['国产', '自研', '华为', '替代', '光刻', '中芯', '昇腾', '鸿蒙', '自主'],
    '稀土/反制': ['稀土', '反制', '对等', '制裁他', '制裁美国', '断供'],
    '美国管制/霸权': ['美国', '老美', '美帝', '霸权', '卡脖子', '管制', '制裁', '封锁', '听证'],
    '英伟达/老黄': ['英伟达', '老黄', '黄仁勋', '皮衣', 'GPU', '显卡', 'N卡', 'nvda'],
    '游戏玩家/消费级': ['游戏', '玩家', '4090', '5090', '打游戏', '臭打游戏', '卡吧'],
    'AI/算力/AGI': ['ai', 'AI', '算力', 'AGI', '大模型', '人工智能', '推理', 'Token'],
    '开源/闭源': ['开源', '闭源', 'hugging', '达里奥', 'anthropic', 'openai'],
    '支持作者/质量': ['三连', '讲得好', '分析', '到位', '预言', 'up', 'UP', '喵工', '喵公', '博主', '长津', '长金'],
    '嘲讽/看衰': ['搞笑', '笑话', '可笑', '想多了', '意淫', '吹', '洗', '绷', '乐', '典', '急了', '破防'],
    '资本/金融': ['资本', '华尔街', '股价', '市值', '债券', 'abs', 'ABS', 'spv', 'SPV', '金融', '股票'],
}


def main():
    path = sys.argv[1]
    out = sys.argv[2]

    floors = []
    cur = None
    cur_body = []
    replies_all = []
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            m = HEAD_RE.match(line)
            if m:
                if cur:
                    cur['message'] = '\n'.join(cur_body).strip()
                    floors.append(cur)
                cur = {
                    'name': m.group('name'), 'like': int(m.group('like')),
                    'ctime': m.group('ctime'), 'message': '', 'replies': [],
                }
                cur_body = []
                continue
            if cur is None:
                continue
            sm = SUB_RE.match(line)
            if sm:
                cur['replies'].append({'like': int(sm.group('like') or 0),
                                       'msg': sm.group('msg').strip()})
                continue
            if line.strip() == '---':
                continue
            if not line.startswith('> '):
                cur_body.append(line)
    if cur:
        cur['message'] = '\n'.join(cur_body).strip()
        floors.append(cur)

    for fl in floors:
        replies_all.extend(fl['replies'])

    lines = []
    lines.append(f'主楼 {len(floors)} 条，楼中楼 {len(replies_all)} 条，合计 {len(floors)+len(replies_all)} 条')
    likes = sorted((f['like'] for f in floors), reverse=True)
    lines.append(f"主楼点赞：最高 {likes[0]}，第二 {likes[1] if len(likes)>1 else 0}，"
                 f"≥100 赞 {sum(1 for x in likes if x>=100)} 条，≥10 赞 {sum(1 for x in likes if x>=10)} 条，"
                 f"0 赞 {sum(1 for x in likes if x==0)} 条")
    rl = sorted((r['like'] for r in replies_all), reverse=True)
    lines.append(f"楼中楼点赞：最高 {rl[0] if rl else 0}，≥10 赞 {sum(1 for x in rl if x>=10)} 条")

    lines.append('\n== 高赞主楼 TOP 35 ==')
    for i, fl in enumerate(sorted(floors, key=lambda f: -f['like'])[:35], 1):
        txt = ' '.join(fl['message'].split())[:160]
        lines.append(f"{i:02d}. 👍{fl['like']:>4} | 回复{len(fl['replies'])} | {fl['name']}: {txt}")

    lines.append('\n== 高赞楼中楼 TOP 25 ==')
    for i, r in enumerate(sorted(replies_all, key=lambda r: -r['like'])[:25], 1):
        txt = ' '.join(r['msg'].split())[:140]
        lines.append(f"{i:02d}. 👍{r['like']:>4} | {txt}")

    lines.append('\n== 主题关键词命中（主楼+楼中楼全文，单条可多命中）==')
    total_like = sum(f['like'] for f in floors)
    for name, kws in BUCKETS.items():
        cnt, likes = 0, 0
        for fl in floors:
            text = fl['message'] + ' ' + ' '.join(r['msg'] for r in fl['replies'])
            low = text.lower()
            if any(k.lower() in low for k in kws):
                cnt += 1
                likes += fl['like'] + sum(r['like'] for r in fl['replies'])
        lines.append(f'{name}: 命中 {cnt} 条，相关点赞合计 {likes}')

    d = Counter(f['ctime'][:10] for f in floors)
    lines.append('\n== 主楼日期分布 ==')
    for k in sorted(d):
        lines.append(f'{k}: {d[k]} 条')

    with open(out, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write('\n'.join(lines))
    print(f'[OK] {out}')


if __name__ == '__main__':
    main()
