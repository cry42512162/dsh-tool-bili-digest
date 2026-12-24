# -*- coding: utf-8 -*-
"""
Bilibili Video Digest, AI Subtitle & Comment Extractor (B站全功能视频知识与评论提取器)
支持功能：
1. 提取视频元数据、官方 AI 总结/分段大纲、官方 AI/CC 完整逐句字幕、精选热门评论及楼中楼树；
2. 主题/关键词智能搜索，并自动批量提取 Top 视频生成系列 Markdown 笔记与专题索引；
3. 用户评论足迹定向深度挖掘：在指定关键词/视频批次中批量检索特定用户（昵称或UID）的发言记录。
"""

import sys
import os
import re
import time
import json
import ssl
import socket
import uuid
import hashlib
import threading
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime
from pathlib import Path

# ── 强制 IPv4：规避本机「残缺 IPv6」导致的 HTTPS 挂起 ──────────────
# 现象：校园网/运营商路由器下发了 IPv6 地址(SLAAC)，但 IPv6 数据链路并不通。
# getaddrinfo 默认会把 AAAA(IPv6) 排在 A(IPv4) 前面，urlopen/create_connection 于是
# 先连 IPv6 → 一直挂起（且不快速回落到 IPv4），表现为「B站/百度等所有 HTTPS 卡死」。
# 直连 IPv4 却秒通。此处锁定 getaddrinfo 仅返回 AF_INET，从根上规避。
_ORIG_GETADDRINFO = socket.getaddrinfo
def _ipv4_only_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    return _ORIG_GETADDRINFO(host, port, socket.AF_INET, type, proto, flags)
socket.getaddrinfo = _ipv4_only_getaddrinfo

# SSL 容错上下文
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

# 统一默认输出目录（可移植：环境变量 > 本机遗留目录 > 用户目录）
_LEGACY_OUTPUT_DIR = Path(r"D:\软件\AI工具\输出\B站")

def _resolve_default_output_dir() -> Path:
    env_out = os.environ.get("BILI_DIGEST_OUTPUT_DIR", "").strip()
    if env_out:
        return Path(env_out).expanduser()
    try:
        if _LEGACY_OUTPUT_DIR.exists():
            return _LEGACY_OUTPUT_DIR
    except OSError:
        pass
    return Path.home() / "BiliDigest" / "output"

DEFAULT_OUTPUT_DIR = _resolve_default_output_dir()

def ensure_default_dir() -> Path:
    """确保统一输出目录存在"""
    DEFAULT_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return DEFAULT_OUTPUT_DIR

def format_date_compact(ts: int) -> str:
    """时间戳转 YYYY-MM-DD"""
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        ts = 0
    if not ts:
        return datetime.now().strftime("%Y-%m-%d")
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

def format_datetime_stamp() -> str:
    """当前时间戳 YYYYMMDD_HHMMSS"""
    return datetime.now().strftime("%Y%m%d_%H%M%S")

def sanitize_component(text: str, max_len: int = 50) -> str:
    """清洗单一部分的文本（如 UP 主、关键词、标题），过滤非法字符"""
    clean = re.sub(r'[\\/*?:"<>|\[\]\(\)\s]+', '_', text).strip('_')
    return clean[:max_len] if clean else "unknown"

def build_video_filename(pubdate_ts: int, up_name: str, title: str, bvid: str, index_prefix: str = "") -> str:
    """
    【标准化命名规则】
    单视频：{YYYY-MM-DD}_[{UP主}]_{清洗标题}_({BVID}).md
    批量序号版：{01}_{YYYY-MM-DD}_[{UP主}]_{清洗标题}_({BVID}).md
    """
    date_str = format_date_compact(pubdate_ts)
    clean_up = sanitize_component(up_name, max_len=30)
    clean_title = sanitize_component(title, max_len=60)
    
    prefix = f"{index_prefix}_" if index_prefix else ""
    return f"{prefix}{date_str}_[{clean_up}]_{clean_title}_({bvid}).md"

# 凭据配置文件路径（跨会话/跨环境稳定）：
# DSH 应用内插件进程与命令行进程的 DSH_HOME 可能不同，导致 Cookie 只在单一环境可见。
# 固定一个"主路径"（用户家目录 ~/.dsh），并额外探测 DSH_HOME 路径作为兼容读取源；
# 保存时同时写入所有候选路径，确保任意环境都能读到同一份 Cookie。
_CRED_NAME = "bilibili_credentials.json"
_HOME_CRED = Path.home() / ".dsh" / _CRED_NAME
_ENV_CRED = Path(os.environ.get("DSH_HOME", "")) / _CRED_NAME if os.environ.get("DSH_HOME") else None
CRED_CANDIDATES = [p for p in (_HOME_CRED, _ENV_CRED) if p]
CREDENTIALS_FILE = _HOME_CRED  # 主保存路径（固定，不随环境漂移）

DEFAULT_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
    'Referer': 'https://www.bilibili.com/',
    'Accept': 'application/json, text/plain, */*',
    'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'
}

# WBI 编码混淆表
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52
]

def make_buvid() -> str:
    """生成合法的游客 buvid3 标识"""
    return f"{uuid.uuid4()}infoc"

def get_buvid_pair() -> dict:
    """
    通过 B 站官方手指 SPI 接口申请成对的 buvid3 / buvid4 设备标识。
    这是通过 /x/polymer/web-dynamic/v1/feed/space 等动态流接口 -352 风控的核心前置步骤。
    """
    try:
        data = http_get_json('https://api.bilibili.com/x/frontend/finger/spi', cookie="")
        if data.get('code') == 0:
            d = data.get('data', {})
            b3 = d.get('b_3') or make_buvid()
            b4 = d.get('b_4') or ""
            return {'buvid3': b3, 'buvid4': b4}
    except Exception:
        pass
    b3 = make_buvid()
    return {'buvid3': b3, 'buvid4': ""}

def build_dynamic_headers(mid: str, cookie: str = "") -> dict:
    """
    为动态/空间接口构建带成对 buvid 设备标识的请求头，绕开 -352 风控。
    关键：必须剥离旧的 buvid3/buvid4，注入 spi 接口签发的成对新值。
    """
    pair = get_buvid_pair()
    user_cookie = cookie if cookie else load_saved_cookie()
    # 剥离旧 buvid3 / buvid4（load_saved_cookie 会塞入随机假 buvid3，需替换为 spi 真值）
    parts = []
    for seg in user_cookie.split(';'):
        seg = seg.strip()
        if not seg or seg.lower().startswith('buvid3') or seg.lower().startswith('buvid4') or seg.lower().startswith('b_nut'):
            continue
        parts.append(seg)
    auth_cookie = '; '.join(parts)
    buvid_cookie = f"buvid3={pair['buvid3']}; "
    if pair.get('buvid4'):
        buvid_cookie += f"buvid4={pair['buvid4']}; b_nut={int(time.time())}; "
    final_cookie = buvid_cookie + auth_cookie
    return {
        'Cookie': final_cookie,
        'Referer': f'https://space.bilibili.com/{mid}/dynamic',
        'Origin': 'https://space.bilibili.com'
    }

def _read_cred_file(path: Path) -> str:
    """从单个凭据文件读取并返回规范化 Cookie 字符串；失败返回空"""
    try:
        if not path.exists():
            return ""
        data = json.loads(path.read_text(encoding="utf-8"))
        cookie = (data.get("cookie") or "").strip()
        if not cookie and data.get("SESSDATA"):
            cookie = f"SESSDATA={data['SESSDATA']};"
        return cookie
    except Exception:
        return ""

def load_saved_cookie() -> str:
    """
    读取已保存的 B 站 Cookie（跨会话稳定）。
    依次探测所有候选路径，返回最新更新的一份，确保在 DSH 应用进程与命令行进程
    （二者 DSH_HOME 可能不同）之间都能读到同一份 Cookie。
    """
    best_cookie = ""
    best_ts = ""
    seen = set()
    for path in CRED_CANDIDATES:
        try:
            rp = str(path.resolve())
        except Exception:
            rp = str(path)
        if rp in seen:
            continue
        seen.add(rp)
        cookie = _read_cred_file(path)
        if not cookie:
            continue
        # 用文件里记录的 updated_at 判断新旧
        try:
            ts = json.loads(path.read_text(encoding="utf-8")).get("updated_at", "") or ""
        except Exception:
            ts = ""
        if (not best_cookie) or (ts > best_ts):
            best_cookie, best_ts = cookie, ts
    if best_cookie:
        if "buvid3" not in best_cookie:
            best_cookie = f"buvid3={make_buvid()}; {best_cookie}"
        return best_cookie
    return f"buvid3={make_buvid()};"

def save_cookie(cookie_str: str) -> bool:
    """持久化保存 B 站 Cookie（同时写入所有候选路径，保证跨环境可读）"""
    try:
        cookie_clean = cookie_str.strip()
        if "=" not in cookie_clean and len(cookie_clean) > 20:
            cookie_clean = f"SESSDATA={cookie_clean}"
        data = {
            "cookie": cookie_clean,
            "updated_at": datetime.now().isoformat()
        }
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        written = False
        seen = set()
        for path in CRED_CANDIDATES:
            try:
                rp = str(path.resolve())
            except Exception:
                rp = str(path)
            if rp in seen:
                continue
            seen.add(rp)
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(payload, encoding="utf-8")
                written = True
            except Exception:
                continue
        return written
    except Exception as e:
        print(f"[Error saving cookie]: {e}", file=sys.stderr)
        return False

NET_ERR = ("⚠️ 网络/代理不通：B 站 HTTPS 连接在限时内未完成（TLS 握手/连接挂起）。"
           "常见原因：本机需走 Clash 代理(127.0.0.1:7897)但代理未启动 → 请先开启 Clash 后重试；"
           "或网络/防火墙拦截了 443 端口。")


def _hard_read(req, timeout: int = 12) -> bytes:
    """在守护线程中执行 urlopen 并施加硬性总超时看门狗，避免 TLS 握手挂起导致 CLI 卡死。
    成功返回响应体 bytes；超时或网络类错误抛出带明确「开代理」提示的 RuntimeError。"""
    box = {}

    def _worker():
        try:
            with urllib.request.urlopen(req, context=SSL_CTX, timeout=timeout) as r:
                box['data'] = r.read()
        except Exception as e:
            box['err'] = e

    th = threading.Thread(target=_worker, daemon=True)
    th.start()
    th.join(timeout + 2)
    if 'data' in box:
        return box['data']
    err = box.get('err')
    if th.is_alive():
        # 看门狗超时：连接仍在挂起
        raise RuntimeError(NET_ERR)
    if isinstance(err, urllib.error.HTTPError):
        # HTTP 层错误（404/412 风控等）：交由调用方按业务错误重试，不误判为断网
        try:
            body = err.read()[:200].decode('utf-8', errors='ignore')
        except Exception:
            body = ''
        raise RuntimeError(f"B站接口返回 HTTP {err.code}: {err.reason} {body}")
    if isinstance(err, (urllib.error.URLError, TimeoutError, ConnectionError, OSError)):
        raise RuntimeError(f"{NET_ERR}\n原始错误: {type(err).__name__}: {err}")
    raise RuntimeError(f"请求失败: {type(err).__name__}: {err}")


def http_get_json(url: str, headers: dict = None, cookie: str = "") -> dict:
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    # 若调用方已在 headers 中自带 Cookie（如动态接口的成对 buvid），则不再覆盖
    if 'Cookie' not in (headers or {}):
        req_headers['Cookie'] = cookie if cookie else load_saved_cookie()
    req = urllib.request.Request(url, headers=req_headers)
    content = _hard_read(req, timeout=12).decode('utf-8', errors='ignore')
    return json.loads(content)

def http_get_json_retry(url: str, headers: dict = None, cookie: str = "",
                        attempts: int = 4, base_wait: float = 2.5) -> dict:
    """高频评论分页专用：对 412/429 风控与瞬时 HTTP 错误做指数退避重试。
    只重试「风控类」错误，网络断连/代理未开等直接抛出，不无谓等待。"""
    last_err = None
    for i in range(attempts):
        try:
            return http_get_json(url, headers=headers, cookie=cookie)
        except Exception as e:
            last_err = e
            msg = str(e)
            retriable = any(k in msg for k in ('HTTP 412', 'HTTP 429', 'HTTP 503', '-412'))
            if not retriable or i == attempts - 1:
                raise
            wait = base_wait * (2 ** i)
            print(f"[!] 风控/限流命中，{wait:.1f}s 后重试（第 {i + 1}/{attempts} 次）: {msg[:120]}",
                  file=sys.stderr)
            time.sleep(wait)
    raise last_err

def http_get_text(url: str, headers: dict = None, cookie: str = "", timeout: int = 15) -> str:
    """抓取任意网页/接口的原始文本（HTML），用于专栏 read 页等场景"""
    req_headers = dict(DEFAULT_HEADERS)
    if headers:
        req_headers.update(headers)
    if 'Cookie' not in (headers or {}):
        req_headers['Cookie'] = cookie if cookie else load_saved_cookie()
    req = urllib.request.Request(url, headers=req_headers)
    return _hard_read(req, timeout=timeout).decode('utf-8', errors='ignore')

def resolve_target_bvid(target: str) -> str:
    """从输入的 URL、短链或 BV 号中提取标准 bvid"""
    target = target.strip()
    m = re.search(r'(BV[a-zA-Z0-9]{10})', target, re.IGNORECASE)
    if m:
        return m.group(1)
    if "b23.tv" in target:
        try:
            req = urllib.request.Request(target, headers=DEFAULT_HEADERS)
            opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler)
            with opener.open(req, timeout=8) as res:
                real_url = res.geturl()
                m2 = re.search(r'(BV[a-zA-Z0-9]{10})', real_url, re.IGNORECASE)
                if m2:
                    return m2.group(1)
        except Exception:
            pass
    m3 = re.search(r'/video/(BV[a-zA-Z0-9]{10})', target, re.IGNORECASE)
    if m3:
        return m3.group(1)
    m4 = re.search(r'av(\d+)', target, re.IGNORECASE)
    if m4:
        aid = m4.group(1)
        try:
            v_data = http_get_json(f"https://api.bilibili.com/x/web-interface/view?aid={aid}")
            if v_data.get('code') == 0:
                return v_data['data']['bvid']
        except Exception:
            pass
    return target

def get_mixin_key(orig: str) -> str:
    return ''.join([orig[i] for i in MIXIN_KEY_ENC_TAB[:32]])

# WBI 混淆 Key 进程级缓存（nav 接口偶发较慢，避免重复请求）
_WBI_MIXIN_CACHE = {'key': None, 'ts': 0}

def get_wbi_mixin_key(cookie: str = "") -> str:
    """获取 WBI 混淆 Key（带 10 分钟进程级缓存，避免重复慢请求）"""
    now = time.time()
    if _WBI_MIXIN_CACHE['key'] and (now - _WBI_MIXIN_CACHE['ts']) < 600:
        return _WBI_MIXIN_CACHE['key']
    try:
        data = http_get_json('https://api.bilibili.com/x/web-interface/nav', cookie="")
        wbi_img = data.get('data', {}).get('wbi_img', {})
        img_key = wbi_img.get('img_url', '').rsplit('/', 1)[1].split('.')[0]
        sub_key = wbi_img.get('sub_url', '').rsplit('/', 1)[1].split('.')[0]
        key = get_mixin_key(img_key + sub_key)
        _WBI_MIXIN_CACHE['key'] = key
        _WBI_MIXIN_CACHE['ts'] = now
        return key
    except Exception:
        return _WBI_MIXIN_CACHE['key'] or "ea1db124af3c7062474693fa704f4ff8"

def enc_wbi(params: dict, mixin_key: str) -> dict:
    params['wts'] = round(time.time())
    sorted_params = dict(sorted(params.items()))
    query = '&'.join([f"{k}={urllib.parse.quote(str(v), safe='')}" for k, v in sorted_params.items()])
    w_rid = hashlib.md5((query + mixin_key).encode('utf-8')).hexdigest()
    params['w_rid'] = w_rid
    return params

def format_timestamp(sec: float) -> str:
    """秒数转 00:00:00 格式"""
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"

def format_pubdate(ts: int) -> str:
    try:
        ts = int(ts)
    except (TypeError, ValueError):
        return "未知"
    if not ts:
        return "未知"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

def sanitize_filename(name: str) -> str:
    clean = re.sub(r'[\\/*?:"<>|]', '_', name)
    clean = re.sub(r'\s+', ' ', clean).strip()
    return clean[:100]

def get_video_view(bvid: str, cookie: str = "") -> dict:
    url = f"https://api.bilibili.com/x/web-interface/view?bvid={bvid}"
    data = http_get_json(url, cookie=cookie)
    if data.get('code') != 0:
        raise RuntimeError(f"获取视频信息失败: [{data.get('code')}] {data.get('message')}")
    return data['data']

def get_ai_conclusion(bvid: str, cid: int, up_mid: int, cookie: str = "") -> dict:
    """获取官方 AI 视频总结"""
    try:
        mixin_key = get_wbi_mixin_key(cookie)
        params = enc_wbi({'bvid': bvid, 'cid': cid, 'up_mid': up_mid}, mixin_key)
        query_str = urllib.parse.urlencode(params)
        url = f"https://api.bilibili.com/x/web-interface/view/conclusion/get?{query_str}"
        headers = {'Referer': f'https://www.bilibili.com/video/{bvid}'}
        res = http_get_json(url, headers=headers, cookie=cookie)
        if res.get('code') == 0:
            return res.get('data', {})
        return {'code': res.get('code'), 'message': res.get('message')}
    except Exception as e:
        return {'error': str(e)}

def get_subtitles_detail(bvid: str, aid: int, cid: int, cookie: str = "") -> dict:
    """
    高保真获取官方 AI 字幕与外挂 CC 字幕详细列表及全文
    """
    headers = {'Referer': f'https://www.bilibili.com/video/{bvid}'}
    mixin_key = get_wbi_mixin_key(cookie)
    subtitles_info = {
        'has_subtitles': False,
        'lan_doc': '',
        'is_ai': False,
        'lines': []  # [{'from': 1.2, 'to': 3.5, 'text': '...'}]
    }

    # 1. 尝试 player/wbi/v2
    try:
        params = enc_wbi({'aid': aid, 'cid': cid, 'bvid': bvid}, mixin_key)
        query_str = urllib.parse.urlencode(params)
        url = f"https://api.bilibili.com/x/player/wbi/v2?{query_str}"
        pd = http_get_json(url, headers=headers, cookie=cookie)
        sub_list = pd.get('data', {}).get('subtitle', {}).get('subtitles', [])
    except Exception:
        sub_list = []

    # 2. 备用尝试 player/v2
    if not sub_list:
        try:
            url_v2 = f"https://api.bilibili.com/x/player/v2?bvid={bvid}&cid={cid}"
            pd_v2 = http_get_json(url_v2, headers=headers, cookie=cookie)
            sub_list = pd_v2.get('data', {}).get('subtitle', {}).get('subtitles', [])
        except Exception:
            sub_list = []

    if not sub_list:
        return subtitles_info

    # 优先选取中文字幕（ai-zh 或 zh-CN）
    selected = sub_list[0]
    for s in sub_list:
        if 'zh' in s.get('lan', ''):
            selected = s
            break

    sub_url = selected.get('subtitle_url', '')
    if sub_url.startswith('//'):
        sub_url = 'https:' + sub_url

    if not sub_url:
        return subtitles_info

    try:
        sub_content = http_get_json(sub_url, headers=headers)
        body = sub_content.get('body', [])
        lines = []
        for b in body:
            txt = b.get('content', '').strip()
            if txt:
                lines.append({
                    'from': b.get('from', 0),
                    'to': b.get('to', 0),
                    'text': txt
                })
        if lines:
            subtitles_info['has_subtitles'] = True
            subtitles_info['lan_doc'] = selected.get('lan_doc', '中文')
            subtitles_info['is_ai'] = bool(selected.get('ai_type') or 'ai' in selected.get('lan', ''))
            subtitles_info['lines'] = lines
    except Exception as e:
        print(f"[Warn] Fetch subtitle lines error: {e}", file=sys.stderr)

    return subtitles_info

def normalize_sub_reply(sub: dict) -> dict:
    """把评论接口返回的原始二级回复统一为内部标准结构（预览与楼中楼补齐共用）"""
    su = sub.get('member', {}) or {}
    sc = sub.get('content', {}) or {}
    return {
        'rpid': sub.get('rpid'),
        'uname': su.get('uname', '未知用户'),
        'mid': su.get('mid'),
        'level': (su.get('level_info') or {}).get('current_level', 0),
        'is_vip': bool((su.get('vip') or {}).get('status', 0)),
        'like': sub.get('like', 0),
        'ctime': sub.get('ctime', 0),
        'message': sc.get('message', '').strip(),
        'root': sub.get('root', 0),
        'parent': sub.get('parent', 0),
        'dialog': sub.get('dialog', 0),
    }

def _collect_video_comment_floors(aid: int, comment_type: int, headers: dict, cookie: str, limit: int) -> list:
    """多路并集抓取视频主楼评论（rpid 去重）。

    B 站新版 WBI 游标接口 /x/v2/reply/wbi/main 在部分稿件上会「提前 is_end」，
    实测 BV12PHL63EAq：游标只给 24 楼，而稿件实际 31 楼 / 60 条（漏 7 楼）。
    故此处合并四条链路取并集：
      A) /x/v2/reply?sort=2（热门分页）
      B) /x/v2/reply?sort=0（时间分页）
      C) /x/v2/reply/wbi/main mode=3（热门游标）
      D) /x/v2/reply/wbi/main mode=2（时间游标）
    """
    comments = []
    seen = set()

    def push(raw_replies):
        for r in raw_replies or []:
            if len(comments) >= limit:
                return
            rp = r.get('rpid')
            if not rp or rp in seen:
                continue
            seen.add(rp)
            user = r.get('member', {}) or {}
            content = r.get('content', {}) or {}
            comments.append({
                'rpid': rp,
                'uname': user.get('uname', '未知用户'),
                'mid': user.get('mid'),
                'level': (user.get('level_info') or {}).get('current_level', 0),
                'is_vip': bool((user.get('vip') or {}).get('status', 0)),
                'like': r.get('like', 0),
                'ctime': r.get('ctime', 0),
                'message': (content.get('message') or '').strip(),
                'rcount': r.get('rcount', 0),
                'root': r.get('root', 0),
                'parent': r.get('parent', 0),
                'dialog': r.get('dialog', 0),
                'sub_replies': [normalize_sub_reply(s) for s in (r.get('replies') or [])],
            })

    # 分页深度可调（默认 30 页；全量深挖可用 BILI_DIGEST_MAX_PAGES 放大，如 100）
    try:
        max_pages = max(30, int(os.environ.get('BILI_DIGEST_MAX_PAGES', '30')))
    except (TypeError, ValueError):
        max_pages = 30
    try:
        page_sleep = max(0.4, float(os.environ.get('BILI_DIGEST_PAGE_SLEEP', '0.45')))
    except (TypeError, ValueError):
        page_sleep = 0.45
    try:
        start_page = max(1, int(os.environ.get('BILI_DIGEST_PAGE_START', '1')))
    except (TypeError, ValueError):
        start_page = 1

    # 链路 A/B：老接口分页
    for sort in ('2', '0'):
        for pn in range(start_page, max_pages + 1):
            if len(comments) >= limit:
                break
            url = (f"https://api.bilibili.com/x/v2/reply?pn={pn}&type={comment_type}"
                   f"&oid={aid}&sort={sort}&ps=20&nohot=0")
            try:
                data = http_get_json_retry(url, headers=headers, cookie=cookie)
            except Exception as e:
                print(f"[Warn] reply pn={pn} sort={sort} 失败: {e}", file=sys.stderr)
                break
            d = data.get('data') or {}
            reps = d.get('replies') or []
            page_info = d.get('page') or {}
            push(reps)
            if not reps:
                break
            if page_info.get('count') and len(comments) >= page_info.get('count'):
                break
            time.sleep(page_sleep)

    # 链路 C/D：WBI 游标
    for mode in (() if start_page > 1 else ('3', '2')):
        next_offset = 0
        for _ in range(max_pages):
            if len(comments) >= limit:
                break
            try:
                mixin_key = get_wbi_mixin_key(cookie)
                params = {'oid': str(aid), 'type': str(comment_type), 'mode': mode, 'next': str(next_offset)}
                url = ("https://api.bilibili.com/x/v2/reply/wbi/main?"
                       + urllib.parse.urlencode(enc_wbi(params, mixin_key)))
                data = http_get_json_retry(url, headers=headers, cookie=cookie)
            except Exception as e:
                print(f"[Warn] wbi mode={mode} 失败: {e}", file=sys.stderr)
                break
            d = data.get('data') or {}
            reps = d.get('replies') or []
            cursor = d.get('cursor') or {}
            push(reps)
            if cursor.get('is_end') or not reps:
                break
            nxt = cursor.get('next')
            if not nxt or nxt == next_offset:
                break
            next_offset = nxt
            time.sleep(page_sleep)

    return comments


def get_video_comments(aid: int, total_reply_count: int = 0, comment_mode: str = "hot_60", max_count: int = 20, include_replies: bool = True, cookie: str = "", comment_type: int = 1, refer_url: str = "", expand_full: bool = True) -> tuple[list, str]:
    """
    获取视频/动态/专栏评论，支持两种核心模式与自定义模式：
    - hot_60: 只抓取热门评论（前 60% 权重热门评论，兼顾精简与高价值）
    - all_100: 全量抓取（100% 完整覆盖，遍历所有可用评论直至完结，安全上限 1500 楼）
    - custom: 按照指定的具体数量抓取
    comment_type: 1=视频稿件, 11/12=动态, 17=纯文字动态（与 B 站业务线保持一致）
    楼中楼：include_replies=True 时，无论哪种评论模式，都会对每层主楼逐页补齐
    全部楼中楼（原专栏专用能力已通用化到全管线）；expand_full=False 可跳过补齐
    （仅供小样本探测等场景），设置环境变量 BILI_DIGEST_NO_EXPAND=1 可全局停用。
    返回 (comments_list, mode_description_text)
    """
    comments = []
    next_offset = 0
    page_num = 1
    use_fallback = False

    if not refer_url:
        refer_url = f"https://www.bilibili.com/video/av{aid}" if comment_type == 1 else "https://www.bilibili.com/"
    headers = {
        'Referer': refer_url,
        'Origin': 'https://www.bilibili.com'
    }

    # 动态确定实际抓取目标数量
    mode_str = str(comment_mode).lower().strip()
    if mode_str in ["hot_60", "hot", "60", "60%"]:
        actual_mode = "hot_60"
        if total_reply_count > 0:
            target_limit = max(10, min(300, round(total_reply_count * 0.6)))
            mode_desc = f"🔥 精选热门评论（覆盖前 60% 热度评论，共计划抓取约 {target_limit} 条）"
        else:
            target_limit = max(15, round(max_count * 0.6)) if max_count else 30
            mode_desc = f"🔥 精选热门评论（前 60% 权重）"
    elif mode_str in ["all_100", "all", "100", "100%", "full"]:
        actual_mode = "all_100"
        try:
            all_cap = max(1500, int(os.environ.get('BILI_DIGEST_ALL_LIMIT', '1500')))
        except (TypeError, ValueError):
            all_cap = 1500
        target_limit = min(all_cap, total_reply_count) if total_reply_count > 0 else all_cap
        mode_desc = "🌐 全量评论抓取（100% 完整覆盖，安全防频控遍历）"
    else:
        actual_mode = "custom"
        target_limit = max_count if max_count > 0 else 20
        mode_desc = f"📌 自定义抓取（目标数量: {target_limit} 条）"

    union_done = False
    if actual_mode == 'all_100':
        # 全量模式：多路并集（老接口 sort=2/0 + WBI 游标 mode=3/2），避免 WBI 游标提前 is_end 漏楼
        try:
            comments = _collect_video_comment_floors(aid, comment_type, headers, cookie, target_limit)
            union_done = True
            print(f"[i] 多路并集主楼 {len(comments)} 条（目标上限 {target_limit}）", file=sys.stderr)
        except Exception as e:
            print(f"[Warn] 多路并集失败，回退单路游标: {e}", file=sys.stderr)
            comments = []
        if union_done and not include_replies:
            for c in comments:
                c['sub_replies'] = []

    while not union_done and len(comments) < target_limit:
        if not use_fallback:
            try:
                mixin_key = get_wbi_mixin_key(cookie)
                params = {
                    'oid': str(aid),
                    'type': str(comment_type),
                    'mode': '3'
                }
                if str(next_offset).isdigit():
                    params['next'] = str(next_offset)
                else:
                    params['pagination_str'] = '{"offset":""}' if not next_offset else str(next_offset)
                signed = enc_wbi(params, mixin_key)
                url = f"https://api.bilibili.com/x/v2/reply/wbi/main?{urllib.parse.urlencode(signed)}"
            except Exception:
                url = f"https://api.bilibili.com/x/v2/reply/main?next={next_offset}&type={comment_type}&oid={aid}&mode=3"
        else:
            url = f"https://api.bilibili.com/x/v2/reply?pn={page_num}&type={comment_type}&oid={aid}&sort=2&ps=20"

        try:
            data = http_get_json(url, headers=headers, cookie=cookie)
            if data.get('code') != 0:
                if not use_fallback:
                    use_fallback = True
                    continue
                break
            d = data.get('data', {})
            replies = d.get('replies', [])
            if os.environ.get('BILI_DIGEST_DEBUG') and replies:
                print(f"[DEBUG] url={url}\n[DEBUG] first_reply={json.dumps(replies[0], ensure_ascii=False)[:1500]}", file=sys.stderr)
            if not replies:
                if not use_fallback and len(comments) == 0:
                    use_fallback = True
                    continue
                break
            for r in replies:
                user = r.get('member', {})
                content = r.get('content', {})
                cmt_item = {
                    'rpid': r.get('rpid'),
                    'uname': user.get('uname', '未知用户'),
                    'mid': user.get('mid'),
                    'level': user.get('level_info', {}).get('current_level', 0),
                    'is_vip': bool(user.get('vip', {}).get('status', 0)),
                    'like': r.get('like', 0),
                    'ctime': r.get('ctime', 0),
                    'message': content.get('message', '').strip(),
                    'rcount': r.get('rcount', 0),
                    'root': r.get('root', 0),
                    'parent': r.get('parent', 0),
                    'dialog': r.get('dialog', 0),
                    'sub_replies': []
                }
                if include_replies and r.get('replies'):
                    for sub in r['replies']:
                        cmt_item['sub_replies'].append(normalize_sub_reply(sub))
                comments.append(cmt_item)
                if len(comments) >= target_limit:
                    break

            if use_fallback:
                page_num += 1
                page_info = d.get('page', {})
                total_count = page_info.get('count', 0)
                if total_count and len(comments) >= total_count:
                    break
            else:
                cursor = d.get('cursor', {})
                if cursor.get('is_end'):
                    break
                next_offset = cursor.get('next', next_offset + 1)
            time.sleep(0.25)
        except Exception as e:
            if not use_fallback:
                use_fallback = True
                continue
            print(f"[Warn] Fetch comments error: {e}", file=sys.stderr)
            break

    # 楼中楼全量补齐（所有评论模式 hot_60/all_100/custom 统一生效）：
    # 主楼接口每层只返回少量预览回复，这里逐楼分页拉全该楼全部二级回复。
    if expand_full and include_replies and comments and not os.environ.get('BILI_DIGEST_NO_EXPAND'):
        try:
            added = expand_nested_replies(comments, str(aid), comment_type, cookie, refer_url=refer_url)
        except Exception as e:
            print(f"[Warn] 楼中楼补齐失败: {e}", file=sys.stderr)
            added = 0
        if added:
            total_subs = sum(len(c.get('sub_replies') or []) for c in comments)
            mode_desc += f" ｜🧩 已逐楼补齐楼中楼 +{added} 条（现共 {total_subs} 条）"
            print(f"[i] 已补齐楼中楼 {added} 条（现共 {total_subs} 条）", file=sys.stderr)

    return comments, mode_desc

def _reply_node(raw: dict) -> dict:
    """把二级回复（新结构或 B站原始结构）统一成渲染用节点。"""
    if not isinstance(raw, dict):
        return {}
    if 'sub_replies' in raw or 'replies' in raw:
        # 不太可能走到这里，防御一下
        return {}
    if 'member' in raw:
        return normalize_sub_reply(raw)
    return {
        'rpid': raw.get('rpid'),
        'uname': raw.get('uname') or '未知用户',
        'mid': raw.get('mid') or '',
        'level': raw.get('level') or 0,
        'is_vip': bool(raw.get('is_vip')),
        'like': raw.get('like') or 0,
        'ctime': raw.get('ctime') or 0,
        'message': (raw.get('message') or '').strip(),
        'root': raw.get('root') or 0,
        'parent': raw.get('parent') or 0,
        'dialog': raw.get('dialog') or 0,
    }


def _build_reply_tree(subs: list, root_rpid) -> tuple:
    """按 parent 关系建树；父级缺失/环则挂到主楼并打标。返回 (roots, children, nodes_by_id, orphan_flags)。"""
    nodes = []
    seen = set()
    for raw in subs or []:
        n = _reply_node(raw)
        rid = n.get('rpid')
        if not rid or str(rid) in seen:
            continue
        seen.add(str(rid))
        nodes.append(n)
    nodes_by_id = {str(n['rpid']): n for n in nodes}
    root_key = str(root_rpid) if root_rpid not in (None, '') else '__root__'
    children = {}
    roots = []
    orphan = set()
    for n in nodes:
        pid = str(n.get('parent') or '')
        nid = str(n['rpid'])
        if pid and pid not in (root_key, '0') and pid in nodes_by_id and pid != nid:
            children.setdefault(pid, []).append(n)
        else:
            if pid and pid not in (root_key, '0') and pid not in nodes_by_id:
                orphan.add(nid)
            roots.append(n)
    children.setdefault(root_key, [])
    # 仅用于给主楼排序（把作为主楼直系回复的节点也算进来）
    key_sort = lambda n: (n.get('ctime') or 0, str(n.get('rpid') or ''))
    roots.sort(key=key_sort)
    for arr in children.values():
        arr.sort(key=key_sort)
    # 环兜底：所有节点（含 root 的 children）都跑一遍 DFS，visited 防重复
    return roots, children, nodes_by_id, orphan


def render_reply_tree(c: dict) -> list:
    """渲染一层主楼下的全部楼中楼（树状 Markdown 引用块）。返回行列表。"""
    subs = c.get('sub_replies') or c.get('replies') or []
    if not subs:
        return []
    try:
        declared = int(c.get('replies_declared', c.get('rcount', 0)) or 0)
    except (TypeError, ValueError):
        declared = 0
    fetched = len(subs)
    complete = c.get('replies_complete')
    if complete is None:
        complete = fetched >= declared
    shown_total = max(declared, fetched)
    lines = [f"> **楼中楼回复 ({fetched}/{shown_total})**："]
    if not complete:
        lines.append(f"> ⚠️ 未全量：接口只返回 {fetched} 条（声称 {declared} 条，可能被删除/折叠/风控截断）")

    roots, children, nodes_by_id, orphan = _build_reply_tree(subs, c.get('rpid'))
    visited = set()

    def emit(node: dict, depth: int, parent_name: str = ""):
        nid = str(node.get('rpid'))
        if nid in visited:
            return
        visited.add(nid)
        uname = (node.get('uname') or '未知用户').replace('[', '【').replace(']', '】')
        mid = node.get('mid') or ''
        like = node.get('like') or 0
        ct = node.get('ctime') or 0
        msg = (node.get('message') or '').replace('\n', ' ').strip()
        indent = '  ' * depth
        prefix = '↳ ' if depth > 0 else ''
        if depth > 0:
            pname = parent_name or '已删除的用户'
            reply_note = f"回复 **@{pname}**："
            if nid in orphan:
                reply_note = "回复 **@已删除/折叠的评论**："
        else:
            reply_note = ''
        parts = [f"**[{uname}](https://space.bilibili.com/{mid})**"]
        parts.append(reply_note + msg)
        meta = []
        if like:
            meta.append(f"👍 {like}")
        if ct:
            meta.append(f"🕒 {format_pubdate(ct)}")
        suffix = (" ｜ " + " ｜ ".join(meta)) if meta else ""
        lines.append(f"> {indent}- {prefix}" + " ".join(parts) + suffix)
        for ch in children.get(nid, []):
            emit(ch, depth + 1, uname)

    for n in roots:
        emit(n, 0)
    # 兜底：因环或奇怪 parent 没被访问到的节点，按顶层补出
    for n in nodes_by_id.values():
        if str(n.get('rpid')) not in visited:
            emit(n, 0)
    lines.append("")
    return lines


def render_comment_section(comments: list, comment_mode_desc: str = "", heading: str = "视频评论区") -> list:
    """统一的评论区渲染：主楼 + 完整/未完整的楼中楼树。"""
    lines = [f"### 💬 {heading}（{comment_mode_desc or '精选热门评论'} ｜ 共提取 {len(comments)} 条楼层）", ""]
    if not comments:
        lines.append("*暂无评论或未能读取到评论内容。*")
        lines.append("")
        return lines
    for idx, c in enumerate(comments, 1):
        uname = c.get('uname') or '未知用户'
        mid = c.get('mid') or ''
        level = c.get('level') if c.get('level') not in (None, '') else 0
        vip_badge = " [大会员]" if c.get('is_vip') else ""
        likes = f"👍 {c.get('like', 0)}"
        ctime = format_pubdate(c.get('ctime', 0))
        msg = (c.get('message') or '').strip()
        lines.append(f"#### #{idx} [{uname}](https://space.bilibili.com/{mid}) `Lv.{level}`{vip_badge} ｜ {likes} ｜ 🕒 {ctime}")
        lines.append(msg)
        lines.append("")
        lines.extend(render_reply_tree(c))
        lines.append("---")
    lines.append("")
    return lines


def render_markdown(v_info: dict, ai_info: dict, sub_info: dict, comments: list, include_subtitles: bool = True, comment_mode_desc: str = "", danmaku_info: dict = None) -> str:
    """渲染为高质量结构化 Markdown"""
    bvid = v_info.get('bvid', '')
    title = v_info.get('title', '未知视频')
    desc = v_info.get('desc', '').strip()
    owner = v_info.get('owner', {})
    up_name = owner.get('name', '未知UP主')
    up_mid = owner.get('mid', '')
    pic = v_info.get('pic', '')
    pubdate = format_pubdate(v_info.get('pubdate', 0))
    duration_str = format_timestamp(v_info.get('duration', 0))
    tname = v_info.get('tname', '未分类')
    stat = v_info.get('stat', {})
    
    video_url = f"https://www.bilibili.com/video/{bvid}"
    up_url = f"https://space.bilibili.com/{up_mid}"

    lines = []
    lines.append(f"# {title}\n")
    if pic:
        lines.append(f"[![视频封面]({pic})]({video_url})\n")
    
    lines.append(f"> 🔗 **视频直达**：[{video_url}]({video_url})  \n"
                 f"> 👤 **UP主**：[{up_name}]({up_url}) (UID: `{up_mid}`)  \n"
                 f"> 📅 **发布时间**：`{pubdate}` ｜ ⏱️ **时长**：`{duration_str}` ｜ 🏷️ **分区**：`{tname}`\n")

    # 统计数据表格
    lines.append("### 📊 数据概览\n")
    lines.append("| 播放量 | 点赞数 | 投币数 | 收藏数 | 转发数 | 弹幕总数 | 评论总数 |")
    lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    lines.append(f"| {stat.get('view', 0):,} | {stat.get('like', 0):,} | {stat.get('coin', 0):,} | {stat.get('favorite', 0):,} | {stat.get('share', 0):,} | {stat.get('danmaku', 0):,} | {stat.get('reply', 0):,} |\n")

    # 视频简介
    lines.append("### 📝 视频简介\n")
    if desc:
        desc_lines = "\n".join([f"> {dl}" for dl in desc.splitlines() if dl.strip()])
        lines.append(f"{desc_lines}\n")
    else:
        lines.append("> *（UP主未填写视频简介）*\n")

    # AI 视频总结 / 大纲
    lines.append("### 💡 核心内容摘要与分段大纲\n")
    mr = ai_info.get('model_result', {})
    if mr:
        summary = mr.get('summary', '').strip()
        outline = mr.get('outline', [])
        if summary:
            lines.append(f"**【AI 一句话速览】**\n\n{summary}\n")
        if outline:
            lines.append("**【分段节点解析】**\n")
            for sec in outline:
                sec_title = sec.get('title', '分段')
                sec_ts = format_timestamp(sec.get('timestamp', 0))
                lines.append(f"- **⏱️ `{sec_ts}` ｜ {sec_title}**")
                for pi in sec.get('part_outline', []):
                    pi_txt = pi.get('part', '').strip()
                    if pi_txt:
                        lines.append(f"  - {pi_txt}")
            lines.append("")
    else:
        lines.append("*(注：该视频未生成官方 AI 总结。如需获取，请确保已配置有效 B 站账号 Cookie)*\n")

    # 官方 AI 字幕 / 外挂 CC 字幕完整展示
    if include_subtitles:
        lines.append("### 📜 视频完整逐句字幕\n")
        if sub_info.get('has_subtitles') and sub_info.get('lines'):
            sub_type = "🤖 官方 AI 智能生成字幕" if sub_info.get('is_ai') else "✍️ 人工/外挂 CC 字幕"
            total_words = sum([len(line['text']) for line in sub_info['lines']])
            lines.append(f"> 语言：`{sub_info.get('lan_doc')}` ｜ 类型：`{sub_type}` ｜ 总计：`{len(sub_info['lines'])}` 句（约 {total_words:,} 字）\n")
            lines.append("<details open>\n<summary><b>点击折叠/展开完整逐句字幕明细</b></summary>\n<br>\n")
            for sl in sub_info['lines']:
                ts_str = format_timestamp(sl['from'])
                lines.append(f"- **⏱️ `{ts_str}`** {sl['text']}")
            lines.append("\n</details>\n")
        else:
            lines.append("> *（该视频暂未检测到官方外挂或 AI 字幕文件）*\n")

    if danmaku_info:
        from bili_danmaku import render_danmaku_section
        lines.extend(render_danmaku_section(danmaku_info))

    # 评论区展示（统一：主楼 + 全部楼中楼树）
    lines.extend(render_comment_section(comments, comment_mode_desc, "视频评论区"))

    lines.append(f"\n*Generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    return "\n".join(lines)

def save_comments_json(md_file, comments: list, meta: dict = None) -> str:
    """把评论树（含 root/parent/dialog）落成 <md 同名>.comments.json，供分析/导出使用。"""
    p = Path(md_file)
    side = p.with_suffix('.comments.json')
    payload = {
        'schemaVersion': 1,
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'meta': meta or {},
        'comments': comments or [],
    }
    side.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding='utf-8')
    return str(side.resolve())


def run_digest(target: str, max_comments: int = 20, comment_mode: str = "hot_60", include_replies: bool = True, include_subtitles: bool = True, output_path: str = None, cookie: str = "", index_prefix: str = "", with_ai: bool = True, with_danmaku: bool = False, save_danmaku_detail: bool = False) -> dict:
    """提取单视频完整信息、字幕与评论"""
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    bvid = resolve_target_bvid(target)
    if not bvid.startswith("BV"):
        raise ValueError(f"无法从输入中解析出有效的 BV 号: {target}")

    v_info = get_video_view(bvid, cookie=active_cookie)
    aid = v_info['aid']
    cid = v_info['cid']
    up_mid = v_info['owner']['mid']
    up_name = v_info['owner'].get('name', '未知UP主')
    pubdate = v_info.get('pubdate', 0)
    title = v_info.get('title', bvid)
    stat = v_info.get('stat', {})
    total_reply = stat.get('reply', 0)

    ai_info = get_ai_conclusion(bvid, cid, up_mid, cookie=active_cookie) if with_ai else {}
    sub_info = get_subtitles_detail(bvid, aid, cid, cookie=active_cookie) if include_subtitles else {}
    comments, mode_desc = get_video_comments(
        aid=aid,
        total_reply_count=total_reply,
        comment_mode=comment_mode,
        max_count=max_comments,
        include_replies=include_replies,
        cookie=active_cookie
    )

    danmaku_info = None
    danmaku_items = []
    danmaku_error = ""
    if with_danmaku:
        try:
            from bili_danmaku import fetch_danmaku
            dm = fetch_danmaku(v_info, active_cookie)
            danmaku_items = dm.pop('items', None) or []
            danmaku_info = dm
        except Exception as dm_err:
            danmaku_error = str(dm_err)[:200]
            print(f"[Warn] 弹幕抓取失败: {danmaku_error}", file=sys.stderr)
    md_content = render_markdown(v_info, ai_info, sub_info, comments, include_subtitles=include_subtitles, comment_mode_desc=mode_desc, danmaku_info=danmaku_info)

    # 规范化文件名生成
    std_filename = build_video_filename(pubdate, up_name, title, bvid, index_prefix=index_prefix)

    if not output_path:
        base_dir = ensure_default_dir()
        out_file = base_dir / std_filename
    else:
        out_file = Path(output_path)
        if out_file.is_dir() or not out_file.suffix:
            out_file = out_file / std_filename

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(md_content, encoding='utf-8')
    comments_json_file = save_comments_json(out_file, comments, {
        'bvid': bvid, 'aid': aid, 'cid': cid, 'title': v_info.get('title'),
        'up_name': v_info.get('owner', {}).get('name'), 'comment_mode': comment_mode,
        'comment_mode_desc': mode_desc,
    })
    danmaku_detail_file = ""
    if with_danmaku and danmaku_items and save_danmaku_detail:
        dp = out_file.with_suffix('.danmaku.json')
        dp.write_text(json.dumps({
            'schemaVersion': 1, 'bvid': bvid, 'cid': cid,
            'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'items': danmaku_items,
        }, ensure_ascii=False), encoding='utf-8')
        danmaku_detail_file = str(dp.resolve())

    return {
        "status": "success",
        "bvid": bvid,
        "title": v_info.get('title'),
        "up_name": v_info.get('owner', {}).get('name'),
        "comment_count": len(comments),
        "comment_mode": comment_mode,
        "comment_mode_desc": mode_desc,
        "has_ai_conclusion": bool(ai_info.get('model_result')),
        "has_subtitles": bool(sub_info.get('has_subtitles')),
        "subtitle_lines": len(sub_info.get('lines', [])),
        "comments_json_file": comments_json_file,
        "has_danmaku": bool(danmaku_info),
        "danmaku_fetched": (danmaku_info or {}).get('fetched', 0),
        "danmaku_top10": (danmaku_info or {}).get('top10', []),
        "danmaku_error": danmaku_error,
        "danmaku_detail_file": danmaku_detail_file,
        "output_file": str(out_file.resolve()),
        "markdown_preview": md_content[:1500] + ("\n\n...(余下内容已完整保存至 Markdown 文件)..." if len(md_content) > 1500 else "")
    }

def search_bilibili_videos(keyword: str, count: int = 5, order: str = "totalrank", cookie: str = "") -> list:
    """搜索特定关键词的相关视频"""
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    encoded = urllib.parse.quote(keyword)
    url = f"https://api.bilibili.com/x/web-interface/search/type?search_type=video&keyword={encoded}&order={order}&page=1"
    headers = {'Referer': 'https://search.bilibili.com/'}
    data = http_get_json(url, headers=headers, cookie=active_cookie)
    if data.get('code') != 0:
        # 降级尝试 search/all/v2
        url_all = f"https://api.bilibili.com/x/web-interface/search/all/v2?keyword={encoded}&page=1"
        data = http_get_json(url_all, headers=headers, cookie=active_cookie)
        res_list = []
        for cat in data.get('data', {}).get('result', []):
            if cat.get('result_type') == 'video':
                res_list.extend(cat.get('data', []))
    else:
        res_list = data.get('data', {}).get('result', [])

    videos = []
    for item in res_list[:count]:
        bvid = item.get('bvid')
        title = item.get('title', '').replace('<em class="keyword">', '').replace('</em>', '').strip()
        author = item.get('author', '').strip()
        pubdate = item.get('pubdate', 0)
        videos.append({
            'bvid': bvid,
            'title': title,
            'author': author,
            'pubdate': pubdate,
            'play': item.get('play', 0),
            'url': f"https://www.bilibili.com/video/{bvid}"
        })
    return videos

def run_search_and_digest(keyword: str, count: int = 3, order: str = "totalrank", comment_mode: str = "hot_60", max_comments: int = 15, include_subtitles: bool = True, output_dir: str = None, cookie: str = "", with_ai: bool = True, with_danmaku: bool = False) -> dict:
    """【功能②】搜索一个方面的视频，并批量提取摘要、AI字幕与评论"""
    if not output_dir:
        base_dir = ensure_default_dir()
        clean_kw = sanitize_component(keyword, max_len=30)
        date_folder = format_date_compact(0)
        out_dir_path = base_dir / f"专题_{clean_kw}_{date_folder}"
    else:
        out_dir_path = Path(output_dir)

    out_dir_path.mkdir(parents=True, exist_ok=True)

    print(f"[*] 正在搜索关于「{keyword}」的优质视频 (数量: {count}, 排序: {order}, 评论模式: {comment_mode})...", file=sys.stderr)
    video_list = search_bilibili_videos(keyword, count=count, order=order, cookie=cookie)
    if not video_list:
        return {"status": "error", "message": f"未找到关于「{keyword}」的相关视频"}

    results = []
    index_md_lines = [
        f"# 📺 B站专题检索与知识笔记：{keyword}\n",
        f"> 🔍 **检索关键词**：`{keyword}` ｜ 📊 **抓取视频数**：`{len(video_list)}` ｜ 💬 **评论模式**：`{comment_mode}` ｜ 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n",
        "### 📑 视频目录与概览\n",
        "| # | 视频标题 | UP主 | BV号 | 播放量 | 独立笔记链接 |",
        "| :-: | :--- | :--- | :---: | :---: | :---: |"
    ]

    for idx, v in enumerate(video_list, start=1):
        bvid = v['bvid']
        print(f"[{idx}/{len(video_list)}] 正在处理: {v['title']} ({bvid})...", file=sys.stderr)
        try:
            res = run_digest(
                target=bvid,
                max_comments=max_comments,
                comment_mode=comment_mode,
                include_replies=True,
                include_subtitles=include_subtitles,
                output_path=str(out_dir_path),
                cookie=cookie,
                index_prefix=f"{idx:02d}",
                with_ai=with_ai,
                with_danmaku=with_danmaku,
            )
            results.append(res)
            file_name = Path(res['output_file']).name
            index_md_lines.append(f"| {idx} | [{v['title']}]({v['url']}) | {v['author']} | `{bvid}` | {v['play']:,} | [{file_name}](./{urllib.parse.quote(file_name)}) |")
            time.sleep(0.5)
        except Exception as e:
            print(f"[!] 处理视频 {bvid} 失败: {e}", file=sys.stderr)

    index_md_lines.append("\n---\n")
    clean_kw = sanitize_component(keyword, max_len=30)
    index_file = out_dir_path / f"00_【专题总览】_{clean_kw}_{format_date_compact(0)}.md"
    index_file.write_text("\n".join(index_md_lines), encoding='utf-8')

    return {
        "status": "success",
        "keyword": keyword,
        "processed_count": len(results),
        "output_directory": str(out_dir_path.resolve()),
        "index_file": str(index_file.resolve()),
        "videos": results
    }

def scan_user_comments_in_video(aid: int, bvid: str, video_title: str, target_user: str, max_pages: int = 5, cookie: str = "") -> list:
    """在指定视频中深度扫描特定用户的评论（主楼与所有二级回复）"""
    found = []
    target_str = str(target_user).strip()
    is_target_mid = target_str.isdigit()
    target_mid_num = int(target_str) if is_target_mid else -1
    # 接口返回的 mid 可能是字符串（大 UID 尤其常见），统一转字符串比较，避免 int/str 永不相等
    target_mid_key = str(target_mid_num) if is_target_mid else ""

    next_offset = 0
    headers = {'Referer': 'https://www.bilibili.com/'}

    for page in range(max_pages):
        url = f"https://api.bilibili.com/x/v2/reply/main?next={next_offset}&type=1&oid={aid}&mode=3"
        try:
            data = http_get_json(url, headers=headers, cookie=cookie)
            if data.get('code') != 0:
                break
            d = data.get('data', {})
            replies = d.get('replies', [])
            if not replies:
                break

            for r in replies:
                user = r.get('member', {})
                u_mid = user.get('mid')
                u_name = user.get('uname', '')
                r_content = r.get('content', {}).get('message', '').strip()

                # 匹配主楼
                hit_main = (is_target_mid and str(u_mid) == target_mid_key) or (not is_target_mid and target_str in u_name)
                if hit_main:
                    found.append({
                        'bvid': bvid,
                        'video_title': video_title,
                        'type': '主楼评论',
                        'uname': u_name,
                        'mid': u_mid,
                        'ctime': r.get('ctime', 0),
                        'like': r.get('like', 0),
                        'message': r_content,
                        'reply_to': None
                    })

                # 深入匹配二级楼中楼回复：先逐楼补齐该层全部楼中楼（主楼接口只给预览），再全量比对
                sub_replies = [normalize_sub_reply(s) for s in (r.get('replies', []) or [])]
                try:
                    rcount = int(r.get('rcount') or 0)
                except (TypeError, ValueError):
                    rcount = 0
                if rcount > len(sub_replies) and not os.environ.get('BILI_DIGEST_NO_EXPAND'):
                    wrapper = {'rpid': r.get('rpid'), 'rcount': rcount, 'sub_replies': sub_replies}
                    try:
                        expand_nested_replies([wrapper], str(aid), 1, cookie,
                                              refer_url=f"https://www.bilibili.com/video/{bvid}")
                    except Exception:
                        pass
                    sub_replies = wrapper['sub_replies']
                for sub in sub_replies:
                    sub_mid = sub.get('mid')
                    sub_uname = sub.get('uname', '')
                    sub_content = sub.get('message', '')

                    hit_sub = (is_target_mid and str(sub_mid) == target_mid_key) or (not is_target_mid and target_str in sub_uname)
                    if hit_sub:
                        found.append({
                            'bvid': bvid,
                            'video_title': video_title,
                            'type': '楼中楼回复',
                            'uname': sub_uname,
                            'mid': sub_mid,
                            'ctime': sub.get('ctime', 0),
                            'like': sub.get('like', 0),
                            'message': sub_content,
                            'reply_to': f"{u_name}（主楼: {r_content[:35]}...）"
                        })

            cursor = d.get('cursor', {})
            if cursor.get('is_end'):
                break
            next_offset = cursor.get('next', next_offset + 1)
            time.sleep(0.2)
        except Exception:
            break

    return found

def run_find_user_comments(target_user: str, search_scope: str, max_videos: int = 5, scan_pages: int = 5, output_path: str = None, cookie: str = "") -> dict:
    """【功能③】批量查询指定用户在之前、别的视频处的评论与回复"""
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    scope = search_scope.strip()
    
    # 解析要扫描的视频列表
    target_bvids = []
    # 如果用户给的是一组 BV 号或链接
    bv_matches = re.findall(r'(BV[a-zA-Z0-9]{10})', scope, re.IGNORECASE)
    if bv_matches:
        target_bvids = list(dict.fromkeys(bv_matches))[:max_videos]
    else:
        # 当作搜索关键词，搜出该主题的一批热门视频进行深度扫描
        print(f"[*] 正在检索与主题「{scope}」相关的视频进行用户评论挖掘...", file=sys.stderr)
        searched = search_bilibili_videos(scope, count=max_videos, cookie=active_cookie)
        target_bvids = [v['bvid'] for v in searched]

    if not target_bvids:
        return {"status": "error", "message": f"未能在指定的检索范围「{search_scope}」中找到有效视频"}

    print(f"[*] 开始在 {len(target_bvids)} 个视频中深度扫描用户「{target_user}」的历史发言...", file=sys.stderr)
    all_hits = []
    scanned_videos = []

    for idx, bvid in enumerate(target_bvids, start=1):
        try:
            v_info = get_video_view(bvid, cookie=active_cookie)
            aid = v_info['aid']
            title = v_info['title']
            scanned_videos.append({'bvid': bvid, 'title': title})
            print(f"[{idx}/{len(target_bvids)}] 正在扫描: {title} ({bvid})...", file=sys.stderr)
            hits = scan_user_comments_in_video(aid, bvid, title, target_user, max_pages=scan_pages, cookie=active_cookie)
            if hits:
                print(f"  -> 命中 {len(hits)} 条评论！", file=sys.stderr)
                all_hits.extend(hits)
            time.sleep(0.3)
        except Exception as e:
            print(f"[!] 扫描视频 {bvid} 失败: {e}", file=sys.stderr)

    # 渲染 Markdown 报告
    md_lines = [
        f"# 🔍 B站用户评论足迹与发言挖掘报告：{target_user}\n",
        f"> 🎯 **目标用户**：`{target_user}`  \n"
        f"> 🌐 **检索范围/主题**：`{scope}`  \n"
        f"> 📊 **扫描视频数**：`{len(scanned_videos)}` 个 ｜ 💬 **命中发言条数**：`{len(all_hits)}` 条  \n"
        f"> 🕒 **检索时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n",
        "### 📺 覆盖扫描视频清单\n"
    ]
    for sv in scanned_videos:
        md_lines.append(f"- [{sv['title']}](https://www.bilibili.com/video/{sv['bvid']}) (`{sv['bvid']}`)")
    md_lines.append("\n---\n")

    md_lines.append("### 💬 挖掘到的用户发言记录清单\n")
    if not all_hits:
        md_lines.append(f"> *在上述 {len(scanned_videos)} 个视频的前 {scan_pages} 页评论区中，未发现用户 `{target_user}` 的发言记录。*\n")
    else:
        for i, hit in enumerate(all_hits, start=1):
            pub_time = format_pubdate(hit['ctime'])
            likes = f"👍 {hit['like']}"
            md_lines.append(f"#### #{i} [{hit['uname']}](https://space.bilibili.com/{hit['mid']}) ｜ {hit['type']} ｜ {likes} ｜ 🕒 {pub_time}")
            md_lines.append(f"**所在视频**：[{hit['video_title']}](https://www.bilibili.com/video/{hit['bvid']})\n")
            if hit['reply_to']:
                md_lines.append(f"> **回复对象**：{hit['reply_to']}\n")
            md_lines.append(f"{hit['message']}\n")
            md_lines.append("---")

    md_lines.append(f"\n*Report generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    report_content = "\n".join(md_lines)

    clean_u = sanitize_component(target_user, max_len=30)
    std_filename = f"用户评论挖掘_[{clean_u}]_{format_datetime_stamp()}.md"

    if not output_path:
        base_dir = ensure_default_dir()
        out_file = base_dir / std_filename
    else:
        out_file = Path(output_path)
        if out_file.is_dir() or not out_file.suffix:
            out_file = out_file / std_filename

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(report_content, encoding='utf-8')

    return {
        "status": "success",
        "target_user": target_user,
        "scanned_videos_count": len(scanned_videos),
        "hit_comments_count": len(all_hits),
        "output_file": str(out_file.resolve()),
        "markdown_preview": report_content[:1500] + ("\n\n...(余下内容已完整保存至 Markdown 文件)..." if len(report_content) > 1500 else "")
    }

# =========================================================================
#  【UP主动态】模块：动态正文、配图、转发原内容、动态专属评论树全量提取
# =========================================================================

def resolve_dynamic_id(target: str) -> str:
    """
    从输入中解析出标准纯数字动态 ID：
    支持 t.bilibili.com/<id>、t.bilibili.com/opus/<id>、b23.tv 动态短链、纯数字 ID。
    """
    target = target.strip()
    # 纯数字动态 ID
    if re.fullmatch(r'\d{15,25}', target):
        return target
    # t.bilibili.com 路径
    m = re.search(r't\.bilibili\.com/(?:opus/)?(\d{15,25})', target)
    if m:
        return m.group(1)
    # b23.tv 短链解析
    if "b23.tv" in target:
        try:
            req = urllib.request.Request(target, headers=DEFAULT_HEADERS)
            opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler)
            with opener.open(req, timeout=8) as res:
                real_url = res.geturl()
                m2 = re.search(r't\.bilibili\.com/(?:opus/)?(\d{15,25})', real_url)
                if m2:
                    return m2.group(1)
        except Exception:
            pass
    # 兜底：抽取任意一串 15-25 位长数字
    m3 = re.search(r'(\d{15,25})', target)
    if m3:
        return m3.group(1)
    raise ValueError(f"无法从输入中解析出有效的动态 ID: {target}")

def resolve_up_mid(target: str) -> str:
    """从 UP 主主页链接或纯数字 UID 中解析出标准 mid"""
    target = target.strip()
    if re.fullmatch(r'\d{5,20}', target):
        return target
    m = re.search(r'space\.bilibili\.com/(\d{5,20})', target)
    if m:
        return m.group(1)
    if "b23.tv" in target:
        try:
            req = urllib.request.Request(target, headers=DEFAULT_HEADERS)
            opener = urllib.request.build_opener(urllib.request.HTTPRedirectHandler)
            with opener.open(req, timeout=8) as res:
                real_url = res.geturl()
                m2 = re.search(r'space\.bilibili\.com/(\d{5,20})', real_url)
                if m2:
                    return m2.group(1)
        except Exception:
            pass
    m3 = re.search(r'(\d{5,20})', target)
    if m3:
        return m3.group(1)
    raise ValueError(f"无法从输入中解析出有效的 UP 主 UID: {target}")

def get_dynamic_detail(dynamic_id: str, cookie: str = "") -> dict:
    """
    获取单条动态的完整结构化数据（正文、图片、转发原内容、作者、统计、评论挂载 ID）。
    此接口 (/x/polymer/web-dynamic/v1/detail) 无需 WBI 签名，稳定性极高。
    """
    url = f"https://api.bilibili.com/x/polymer/web-dynamic/v1/detail?id={dynamic_id}&features=itemOpusStyle"
    referer = f"https://t.bilibili.com/{dynamic_id}"
    headers = {'Referer': referer, 'Origin': 'https://t.bilibili.com'}
    data = http_get_json(url, headers=headers, cookie=cookie)
    if data.get('code') != 0:
        raise RuntimeError(f"获取动态详情失败: [{data.get('code')}] {data.get('message')}")
    return data.get('data', {}).get('item', {})

def parse_dynamic_item(item: dict) -> dict:
    """
    将 B 站 Polymer 动态对象统一解析为扁平结构，兼容各类动态类型
    （DYNAMIC_TYPE_AV 投稿 / DYNAMIC_TYPE_WORD 纯文字 / DYNAMIC_TYPE_DRAW 图文 /
     DYNAMIC_TYPE_FORWARD 转发 / DYNAMIC_TYPE_ARTICLE 专栏 / DYNAMIC_TYPE_LIVE 直播等）。
    """
    modules = item.get('modules', {}) or {}
    author_mod = modules.get('module_author', {}) or {}
    dyn_mod = modules.get('module_dynamic', {}) or {}
    stat_mod = modules.get('module_stat', {}) or {}
    basic = item.get('basic', {}) or {}

    dyn_type = item.get('type', '')
    dyn_id = item.get('id_str', '')

    # --- 作者信息（兼容 detail 接口用 pub_ts、feed 接口用 pub_date；二者均可能为 str/int） ---
    raw_pub = author_mod.get('pub_ts') or author_mod.get('pub_date') or 0
    try:
        pub_ts = int(raw_pub)
    except (TypeError, ValueError):
        pub_ts = 0
    author = {
        'name': author_mod.get('name', '未知用户'),
        'mid': author_mod.get('mid', ''),
        'pub_date': pub_ts,
        'pub_time': author_mod.get('pub_time', ''),
        'pub_action': author_mod.get('pub_action', ''),
        'face': author_mod.get('face', ''),
    }

    # --- 动态正文（desc） ---
    desc = dyn_mod.get('desc') or {}
    desc_text = (desc.get('text') or '').strip() if isinstance(desc, dict) else str(desc or '').strip()

    # --- 主体内容（major：视频/图文/专栏/直播等） ---
    major = dyn_mod.get('major') or {}
    major_type = major.get('type', '')
    content_title = ''
    content_summary = ''
    content_cover = ''
    content_url = ''
    content_duration = ''
    content_images = []

    if major_type == 'MAJOR_TYPE_ARCHIVE':
        arch = major.get('archive', {}) or {}
        content_title = arch.get('title', '')
        content_summary = arch.get('desc', '')
        content_cover = arch.get('cover', '')
        content_duration = arch.get('duration_text', '')
        bvid = arch.get('bvid', '')
        if bvid:
            content_url = f"https://www.bilibili.com/video/{bvid}"
    elif major_type == 'MAJOR_TYPE_PICTURES':
        pics = major.get('pictures', []) or content_images
        for p in pics:
            src = p.get('src', '')
            if src:
                content_images.append(src)
    elif major_type == 'MAJOR_TYPE_ARTICLE':
        art = major.get('article', {}) or {}
        content_title = art.get('title', '')
        content_cover = art.get('covers', [''])[0] if art.get('covers') else ''
        jum_url = art.get('jump_url', '')
        if jum_url:
            content_url = f"https:{jum_url}" if jum_url.startswith('//') else jum_url
    elif major_type == 'MAJOR_TYPE_LIVE':
        live = major.get('live', {}) or {}
        content_title = live.get('title', '')
        content_cover = live.get('cover', '')
        jum_url = live.get('jump_url', '')
        if jum_url:
            content_url = f"https:{jum_url}" if jum_url.startswith('//') else jum_url
    elif major_type == 'MAJOR_TYPE_NONE':
        pass
    else:
        # 其他未知 major 类型：尽量把所有可能字段都兜底抓出来
        for k in ('archive', 'article', 'live', 'pictures', 'none', 'pgc', 'course', 'batchlive'):
            sub = major.get(k)
            if isinstance(sub, dict) and sub:
                content_title = sub.get('title') or content_title
                content_cover = sub.get('cover') or content_cover
                content_summary = sub.get('desc') or content_summary
                break

    # --- 转发原内容（origin / orig） ---
    origin_info = None
    orig = dyn_mod.get('orig')
    if orig and isinstance(orig, dict):
        origin_info = parse_dynamic_item(orig)

    # --- 投票/附加组件（additional） ---
    additional = dyn_mod.get('additional') or {}
    additional_type = additional.get('type', '')

    # --- 话题标签 ---
    topic = dyn_mod.get('topic') or {}
    topic_name = topic.get('name', '')

    # --- 统计数据 ---
    stat = {
        'comment': (stat_mod.get('comment') or {}).get('count', 0),
        'forward': (stat_mod.get('forward') or {}).get('count', 0),
        'like': (stat_mod.get('like') or {}).get('count', 0),
    }

    # --- 评论挂载信息 ---
    comment_id = basic.get('comment_id_str') or basic.get('comment_id') or ''
    comment_type = basic.get('comment_type') or 0

    if not comment_id:
        if dyn_type == 'DYNAMIC_TYPE_AV':
            arch = major.get('archive', {}) or {}
            comment_id = str(arch.get('aid') or '')
            comment_type = 1
        else:
            comment_id = str(dyn_id)
            if not comment_type:
                comment_type = 11 if dyn_type == 'DYNAMIC_TYPE_DRAW' else 17
    else:
        if not comment_type:
            comment_type = 1 if dyn_type == 'DYNAMIC_TYPE_AV' else (11 if dyn_type == 'DYNAMIC_TYPE_DRAW' else 17)

    return {
        'dynamic_id': dyn_id,
        'dyn_type': dyn_type,
        'author': author,
        'desc_text': desc_text,
        'content_title': content_title,
        'content_summary': content_summary,
        'content_cover': content_cover,
        'content_url': content_url,
        'content_duration': content_duration,
        'content_images': content_images,
        'origin_info': origin_info,
        'additional_type': additional_type,
        'topic_name': topic_name,
        'stat': stat,
        'comment_id': str(comment_id),
        'comment_type': int(comment_type),
    }

def get_space_dynamics(mid: str, count: int = 12, cookie: str = "", max_retries: int = 3) -> list:
    """
    获取指定 UP 主空间最新的一批动态列表（原始 items 列表）。
    采用成对 buvid 设备指纹 + WBI 签名以最大程度通过 -352 风控。
    动态空间接口对脚本访问有较强风控，偶发空结果/异常，故内置多次重试。
    """
    mixin_key = get_wbi_mixin_key(cookie)
    last_err = None
    for attempt in range(max_retries):
        all_items = []
        offset = ""
        seen = set()
        iter_guard = 0
        try:
            while len(all_items) < count and iter_guard < 10:
                iter_guard += 1
                params = {
                    'host_mid': str(mid),
                    'offset': offset,
                    'features': 'itemOpusStyle',
                }
                signed = enc_wbi(params, mixin_key)
                qs = urllib.parse.urlencode(signed)
                url = f"https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space?{qs}"
                headers = build_dynamic_headers(mid, cookie=cookie)
                data = http_get_json(url, headers=headers, cookie=cookie)
                if data.get('code') != 0:
                    last_err = f"[{data.get('code')}] {data.get('message')}"
                    if all_items:
                        break
                    raise RuntimeError(last_err)
                d = data.get('data', {}) or {}
                items = d.get('items', []) or []
                if not items:
                    break
                for it in items:
                    iid = it.get('id_str')
                    if iid and iid not in seen:
                        seen.add(iid)
                        all_items.append(it)
                        if len(all_items) >= count:
                            break
                if not d.get('has_more'):
                    break
                offset = d.get('offset', '')
                if not offset:
                    break
                time.sleep(0.4)
            if all_items:
                return all_items
        except Exception as e:
            last_err = str(e)
            if NET_ERR in str(e):
                # 网络/代理不通：重试无意义，立即快速失败
                raise RuntimeError(NET_ERR)
        # 空结果或异常：换一个全新 buvid 设备指纹重试
        if attempt < max_retries - 1:
            time.sleep(1.0 + attempt)
    # 全部重试仍失败
    raise RuntimeError(f"获取 UP 主动态列表失败（已重试 {max_retries} 次）: {last_err or '动态流为空'}")

def get_user_video_list(mid: str, order: str = "pubdate", page_size: int = 50,
                        max_pages: int = 200, cookie: str = "", max_retries: int = 3) -> tuple:
    """
    分页拉取指定 UP 主的全部投稿视频列表（x/space/wbi/arc/search）。
    WBI 签名 + 成对 buvid 设备指纹穿透风控；自动翻页直到取完全部投稿。
    返回 (videos_list, total_count)。
    """
    mixin_key = get_wbi_mixin_key(cookie)
    last_err = None
    for attempt in range(max_retries):
        all_videos = []
        total = None
        try:
            headers = build_dynamic_headers(mid, cookie=cookie)
            for pn in range(1, max_pages + 1):
                params = {
                    'mid': str(mid),
                    'ps': str(page_size),
                    'pn': str(pn),
                    'order': order,
                    'platform': 'web',
                    'web_location': '1550101',
                }
                signed = enc_wbi(params, mixin_key)
                url = f"https://api.bilibili.com/x/space/wbi/arc/search?{urllib.parse.urlencode(signed)}"
                data = http_get_json(url, headers=headers, cookie=cookie)
                code = data.get('code')
                if code != 0:
                    last_err = f"[{code}] {data.get('message')}"
                    if all_videos:
                        break
                    raise RuntimeError(last_err)
                d = data.get('data') or {}
                if total is None:
                    total = int((d.get('page') or {}).get('count') or 0)
                vlist = (d.get('list') or {}).get('vlist') or []
                if not vlist:
                    break
                for v in vlist:
                    all_videos.append({
                        'bvid': v.get('bvid', ''),
                        'aid': v.get('aid', 0),
                        'title': v.get('title', ''),
                        'pubdate': int(v.get('created') or 0),
                        'duration': v.get('length', ''),
                        'play': v.get('play', 0),
                        'description': (v.get('description') or '').strip(),
                    })
                if total is not None and len(all_videos) >= total:
                    break
                if len(vlist) < page_size:
                    break
                time.sleep(0.5)
            if all_videos:
                return all_videos, (total if total is not None else len(all_videos))
        except Exception as e:
            last_err = str(e)
            if NET_ERR in str(e):
                raise RuntimeError(NET_ERR)
        # 空结果或异常：换一个全新 buvid 设备指纹重试
        if attempt < max_retries - 1:
            time.sleep(1.5 + attempt)
    raise RuntimeError(f"获取 UP 主投稿视频列表失败（已重试 {max_retries} 次）: {last_err or '列表为空'}")

def run_user_video_list(target: str, order: str = "pubdate", sort: str = "asc",
                        page_size: int = 50, output_path: str = None, cookie: str = "") -> dict:
    """
    【功能⑤】提取指定 UP 主全部投稿视频清单（标题 + 发布时间），按发布时间排序，
    生成规范化 Markdown 列表文件。
    """
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    mid = resolve_up_mid(target)

    # 取 UP 主昵称（失败回退用 UID）
    try:
        nav_data = http_get_json(f"https://api.bilibili.com/x/space/acc/info?mid={mid}", cookie=active_cookie)
        up_name = nav_data.get('data', {}).get('name', mid)
    except Exception:
        up_name = mid

    videos, total = get_user_video_list(mid, order=order, page_size=page_size, cookie=active_cookie)
    videos.sort(key=lambda v: v['pubdate'], reverse=(sort == 'desc'))

    # 渲染 Markdown
    lines = []
    lines.append(f"# {up_name} 的全部投稿视频清单（共 {len(videos)} 个）\n")
    lines.append(f"> 👤 **UP 主**：[{up_name}](https://space.bilibili.com/{mid}) (UID: `{mid}`)  \n"
                 f"> 📅 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}` ｜ "
                 f"📊 **接口统计总数**：`{total}` ｜ 实际提取：`{len(videos)}`  \n"
                 f"> 🔀 **排序**：按发布时间{'降序（最新在前）' if sort == 'desc' else '升序（最早在前）'}\n")
    lines.append("| # | 发布时间 | 视频标题 | 时长 | 播放量 | BV号 |")
    lines.append("|---|---------|---------|------|-------|------|")
    for i, v in enumerate(videos, 1):
        pub = format_pubdate(v['pubdate'])
        title = (v['title'] or '').replace('|', '丨')
        bvid = v['bvid']
        play = v['play']
        try:
            play = f"{int(play):,}"
        except (TypeError, ValueError):
            play = str(play)
        lines.append(f"| {i} | {pub} | [{title}](https://www.bilibili.com/video/{bvid}) "
                     f"| {v['duration']} | {play} | `{bvid}` |")
    md_content = "\n".join(lines) + "\n"

    std_filename = f"UP主全部视频清单_[{sanitize_component(up_name, 30)}]_({len(videos)}个).md"
    if not output_path:
        base_dir = ensure_default_dir()
        out_file = base_dir / std_filename
    else:
        out_file = Path(output_path)
        if out_file.is_dir() or not out_file.suffix:
            out_file = out_file / std_filename
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(md_content, encoding='utf-8')
    comments_json_file = save_comments_json(out_file, comments, {
        'dynamic_id': dynamic_id, 'kind': 'dynamic', 'title': parsed.get('content_title') or (parsed.get('desc_text') or '')[:40],
        'author': parsed.get('author', {}).get('name'), 'comment_mode': comment_mode,
        'comment_mode_desc': mode_desc,
    })

    return {
        "status": "success",
        "up_name": up_name,
        "mid": mid,
        "total_reported": total,
        "video_count": len(videos),
        "sort": sort,
        "output_file": str(out_file.resolve()),
        "first": {"title": videos[0]['title'], "pubdate": format_pubdate(videos[0]['pubdate'])} if videos else None,
        "last": {"title": videos[-1]['title'], "pubdate": format_pubdate(videos[-1]['pubdate'])} if videos else None,
    }

def render_dynamic_markdown(parsed: dict, comments: list, comment_mode_desc: str = "", is_forward_opener: bool = False) -> str:
    """
    将一条动态（含嵌套转发原内容、附加组件、动态专属评论树）渲染为高质量 Markdown。
    """
    lines = []
    title = parsed.get('content_title') or parsed.get('desc_text') or "无标题动态"
    if len(title) > 50:
        title = title[:50] + "…"
    author = parsed.get('author', {})
    up_name = author.get('name', '未知用户')
    up_mid = author.get('mid', '')
    dyn_id = parsed.get('dynamic_id', '')
    pub_ts = author.get('pub_date', 0)
    stat = parsed.get('stat', {})
    topic_name = parsed.get('topic_name', '')
    dyn_url = f"https://t.bilibili.com/{dyn_id}"
    up_url = f"https://space.bilibili.com/{up_mid}"

    type_emoji = {
        'DYNAMIC_TYPE_AV': '🎬 视频投稿动态',
        'DYNAMIC_TYPE_WORD': '✏️ 纯文字动态',
        'DYNAMIC_TYPE_DRAW': '🖼️ 图文动态',
        'DYNAMIC_TYPE_FORWARD': '🔁 转发动态',
        'DYNAMIC_TYPE_ARTICLE': '📰 专栏动态',
        'DYNAMIC_TYPE_LIVE': '📡 直播动态',
        'DYNAMIC_TYPE_PGC': '📺 番剧动态',
        'DYNAMIC_TYPE_COMMON_SQUARE': '📢 通用动态',
    }.get(parsed.get('dyn_type', ''), '📄 动态')

    lines.append(f"# {title}\n")
    if parsed.get('content_cover'):
        lines.append(f"[![动态配图]({parsed['content_cover']})]({dyn_url})\n")

    lines.append(f"> 🔗 **动态直达**：[{dyn_url}]({dyn_url})  \n"
                 f"> 👤 **作者**：[{up_name}]({up_url}) (UID: `{up_mid}`)  \n"
                 f"> 📅 **发布时间**：`{format_pubdate(pub_ts)}` ｜ 🏷️ **动态类型**：`{type_emoji}`\n")
    if topic_name:
        lines.append(f"> 🏷️ **关联话题**：`#{topic_name}#\n")

    # 统计概览
    lines.append("### 📊 互动数据概览\n")
    lines.append("| 评论数 | 转发数 | 点赞数 |")
    lines.append("| :---: | :---: | :---: |")
    lines.append(f"| {stat.get('comment', 0):,} | {stat.get('forward', 0):,} | {stat.get('like', 0):,} |\n")

    # 动态正文
    lines.append("### 📝 动态正文\n")
    if parsed.get('desc_text'):
        desc_lines = "\n".join([f"> {dl}" for dl in parsed['desc_text'].splitlines() if dl.strip()])
        lines.append(f"{desc_lines}\n")
    elif parsed.get('content_title'):
        lines.append(f"> {parsed['content_title']}\n")
        if parsed.get('content_summary'):
            lines.append(f"> {parsed['content_summary']}\n")
    else:
        lines.append("> *（此动态以纯图片/视频为主体，无文字正文）*\n")

    # 正文配图（图文动态）
    if parsed.get('content_images'):
        lines.append("### 🖼️ 动态配图\n")
        for img in parsed['content_images']:
            lines.append(f"- [![配图]({img})]({img})")
        lines.append("")

    # 关联主体内容（视频/专栏/直播）
    if parsed.get('content_url') or parsed.get('content_duration'):
        lines.append("### 📌 关联主体内容\n")
        if parsed.get('content_title'):
            lines.append(f"**{parsed['content_title']}**  \n")
        if parsed.get('content_duration'):
            lines.append(f"⏱️ 时长：`{parsed['content_duration']}`  \n")
        if parsed.get('content_url'):
            lines.append(f"🔗 跳转链接：[{parsed['content_url']}]({parsed['content_url']})\n")

    # 附加组件（投票/抽奖等）
    if parsed.get('additional_type') and parsed['additional_type'] != 'ADDITIONAL_TYPE_NONE':
        add_name = {
            'ADDITIONAL_TYPE_VOTE': '🗳️ 投票组件',
            'ADDITIONAL_TYPE_LOTTERY': '🎁 抽奖组件',
            'ADDITIONAL_TYPE_UGC': '🎬 关联视频',
            'ADDITIONAL_TYPE_GOODS': '🛒 商品卡片',
        }.get(parsed['additional_type'], '📎 附加组件')
        lines.append(f"### {add_name}\n\n> *（该动态附带互动组件，详情请前往动态原页查看）*\n")

    # 嵌套转发原内容
    origin = parsed.get('origin_info')
    if origin:
        lines.append("---\n\n### 🔁 转发的原动态内容\n")
        origin_author = origin.get('author', {})
        origin_type = origin.get('dyn_type', '')
        origin_emoji = type_emoji.get(origin_type, '📄 原动态')
        lines.append(f"> 📌 **原作者**：[{origin_author.get('name', '未知')}]({f'https://space.bilibili.com/' + str(origin_author.get('mid', ''))}) ｜ 🏷️ **类型**：`{origin_emoji}`\n")
        if origin.get('desc_text'):
            o_desc = "\n".join([f"> {dl}" for dl in origin['desc_text'].splitlines() if dl.strip()])
            lines.append(f"{o_desc}\n")
        if origin.get('content_title'):
            lines.append(f"> **原标题**：{origin['content_title']}\n")
        if origin.get('content_url'):
            lines.append(f"> 🔗 原内容链接：[{origin['content_url']}]({origin['content_url']})\n")

    # 动态评论区（与视频评论区共用同一套 hot_60 / all_100 / custom 引擎）
    lines.extend(render_comment_section(comments, comment_mode_desc, "动态评论区"))

    lines.append(f"\n*Generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    return "\n".join(lines)

def build_dynamic_filename(parsed: dict, index_prefix: str = "") -> str:
    """
    动态笔记的规范化命名：
    {序号_}{YYYY-MM-DD}_[{作者名}]_动态_{标题摘要}_({动态ID}).md
    """
    author = parsed.get('author', {})
    up_name = author.get('name', '未知UP主')
    pub_ts = author.get('pub_date', 0)
    date_str = format_date_compact(pub_ts)
    clean_up = sanitize_component(up_name, max_len=30)
    title = parsed.get('content_title') or parsed.get('desc_text') or '无标题'
    clean_title = sanitize_component(title, max_len=45)
    dyn_id = parsed.get('dynamic_id', '')
    prefix = f"{index_prefix}_" if index_prefix else ""
    return f"{prefix}{date_str}_[{clean_up}]_动态_{clean_title}_({dyn_id}).md"

def run_dynamic_digest(target: str, comment_mode: str = "hot_60", max_comments: int = 20, include_replies: bool = True, output_path: str = None, cookie: str = "", index_prefix: str = "") -> dict:
    """
    【功能④-A】提取单条动态（正文/配图/转发原内容/互动数据）及其评论树，生成规范化 Markdown。
    """
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    dynamic_id = resolve_dynamic_id(target)

    item = get_dynamic_detail(dynamic_id, cookie=active_cookie)
    parsed = parse_dynamic_item(item)

    # 获取动态评论（复用通用 hot_60 / all_100 / custom 引擎）
    comment_id = parsed.get('comment_id')
    comment_type = parsed.get('comment_type', 1)
    total_reply = parsed.get('stat', {}).get('comment', 0)
    comments = []
    mode_desc = ""
    if comment_id:
        comments, mode_desc = get_video_comments(
            aid=comment_id,
            total_reply_count=total_reply,
            comment_mode=comment_mode,
            max_count=max_comments,
            include_replies=include_replies,
            cookie=active_cookie,
            comment_type=comment_type,
            refer_url=f"https://t.bilibili.com/{dynamic_id}"
        )

    md_content = render_dynamic_markdown(parsed, comments, comment_mode_desc=mode_desc)

    std_filename = build_dynamic_filename(parsed, index_prefix=index_prefix)
    if not output_path:
        base_dir = ensure_default_dir()
        out_file = base_dir / std_filename
    else:
        out_file = Path(output_path)
        if out_file.is_dir() or not out_file.suffix:
            out_file = out_file / std_filename

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(md_content, encoding='utf-8')

    return {
        "status": "success",
        "dynamic_id": dynamic_id,
        "dyn_type": parsed.get('dyn_type'),
        "author": parsed.get('author', {}).get('name'),
        "title": parsed.get('content_title') or (parsed.get('desc_text') or '')[:40],
        "comment_count": len(comments),
        "comment_mode": comment_mode,
        "comment_mode_desc": mode_desc,
        "like_count": parsed.get('stat', {}).get('like', 0),
        "comments_json_file": comments_json_file,
        "output_file": str(out_file.resolve()),
        "markdown_preview": md_content[:1500] + ("\n\n...(余下内容已完整保存至 Markdown 文件)..." if len(md_content) > 1500 else "")
    }

def run_space_dynamics(target: str, count: int = 6, comment_mode: str = "hot_60", max_comments: int = 15, include_replies: bool = True, output_dir: str = None, cookie: str = "") -> dict:
    """
    【功能④-B】批量获取指定 UP 主最新的一批动态，逐条提取其正文与评论，生成系列笔记与总览索引。
    """
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    mid = resolve_up_mid(target)

    if not output_dir:
        base_dir = ensure_default_dir()
        # 先尝试获取 UP 主昵称用于文件夹命名
        try:
            nav_data = http_get_json(f"https://api.bilibili.com/x/space/acc/info?mid={mid}", cookie=active_cookie)
            up_name = nav_data.get('data', {}).get('name', mid)
        except Exception:
            up_name = mid
        clean_up = sanitize_component(up_name, max_len=30)
        date_folder = format_date_compact(0)
        out_dir_path = base_dir / f"UP主动态_{clean_up}_{date_folder}"
    else:
        out_dir_path = Path(output_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    print(f"[*] 正在拉取 UP 主（UID: {mid}）的最新 {count} 条动态...", file=sys.stderr)
    items = get_space_dynamics(mid, count=count, cookie=active_cookie)
    if not items:
        return {"status": "error", "message": f"未能在 UP 主（UID: {mid}）的动态流中取到任何动态内容（可能该 UP 主近期无动态或触发了风控）"}

    results = []
    index_md_lines = [
        f"# 📢 UP主最新动态合集：{up_name}\n",
        f"> 👤 **UP主**：`{up_name}` (UID: `{mid}`) ｜ 📊 **拉取动态数**：`{len(items)}` ｜ 💬 **评论模式**：`{comment_mode}` ｜ 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n",
        "### 📑 动态目录与概览\n",
        "| # | 动态正文摘要 | 动态类型 | 发布时间 | 点赞数 | 评论数 | 独立笔记链接 |",
        "| :-: | :--- | :--- | :---: | :---: | :---: | :---: |"
    ]

    for idx, item in enumerate(items, start=1):
        try:
            parsed = parse_dynamic_item(item)
            dyn_id = parsed.get('dynamic_id')
            print(f"[{idx}/{len(items)}] 正在处理动态: {dyn_id} ({parsed.get('dyn_type')})...", file=sys.stderr)

            # 获取该动态评论
            comment_id = parsed.get('comment_id')
            comment_type = parsed.get('comment_type', 1)
            total_reply = parsed.get('stat', {}).get('comment', 0)
            comments = []
            mode_desc = ""
            if comment_id:
                comments, mode_desc = get_video_comments(
                    aid=comment_id,
                    total_reply_count=total_reply,
                    comment_mode=comment_mode,
                    max_count=max_comments,
                    include_replies=include_replies,
                    cookie=active_cookie,
                    comment_type=comment_type,
                    refer_url=f"https://t.bilibili.com/{dyn_id}"
                )

            md_content = render_dynamic_markdown(parsed, comments, comment_mode_desc=mode_desc)
            std_filename = build_dynamic_filename(parsed, index_prefix=f"{idx:02d}")
            out_file = out_dir_path / std_filename
            out_file.write_text(md_content, encoding='utf-8')

            summary_text = (parsed.get('desc_text') or parsed.get('content_title') or '无正文')[:30].replace('\n', ' ')
            type_short = parsed.get('dyn_type', '').replace('DYNAMIC_TYPE_', '')
            pub_str = format_pubdate(parsed.get('author', {}).get('pub_date', 0))
            file_name = out_file.name
            index_md_lines.append(
                f"| {idx} | {summary_text} | `{type_short}` | {pub_str} | {parsed.get('stat', {}).get('like', 0):,} | {parsed.get('stat', {}).get('comment', 0):,} | [{file_name}](./{urllib.parse.quote(file_name)}) |"
            )
            results.append({
                "dynamic_id": dyn_id,
                "dyn_type": parsed.get('dyn_type'),
                "title": parsed.get('content_title') or summary_text,
                "comment_count": len(comments),
                "output_file": str(out_file.resolve())
            })
            time.sleep(0.4)
        except Exception as e:
            print(f"[!] 处理动态失败: {e}", file=sys.stderr)

    index_md_lines.append("\n---\n")
    index_file = out_dir_path / f"00_【UP主动态总览】_{sanitize_component(up_name, max_len=20)}_{format_date_compact(0)}.md"
    index_file.write_text("\n".join(index_md_lines), encoding='utf-8')

    return {
        "status": "success",
        "up_mid": mid,
        "up_name": up_name,
        "dynamics_count": len(results),
        "output_directory": str(out_dir_path.resolve()),
        "index_file": str(index_file.resolve()),
        "dynamics": results
    }

# =========================================================================
#  【专栏文章（read / cv / opus 专栏）】模块
# =========================================================================

def resolve_article_id(target: str) -> str:
    """从任意专栏输入中提取 cv 号（纯数字，不含 cv 前缀）。"""
    t = str(target).strip()
    m = re.search(r'/read/cv(\d+)', t, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r'(?:^|\s)cv(\d+)', t, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.search(r'/opus/(\d+)', t, re.IGNORECASE)
    if m:
        return m.group(1)
    if re.fullmatch(r'\d{6,}', t):
        return t
    raise ValueError(f"无法从输入中解析专栏 ID: {target}")

def get_article_detail(cv_id: str, cookie: str = "") -> dict:
    """
    抓取专栏 read 页的 window.__INITIAL_STATE__，返回 detail 对象。
    该 /x/article/view 接口有强风控(-352)，故直接解析公开 read 页。
    read 页偶发"安全验证"中间页(约3KB)，故轮换「桌面/移动 UA × 登录/游客 Cookie」
    多组请求头 + 指数退避重试，最大化穿透率。
    """
    url = f"https://www.bilibili.com/read/cv{cv_id}"
    accept = 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'
    saved_cookie = cookie if cookie else load_saved_cookie()
    guest_cookie = f"buvid3={make_buvid()};"
    combos = [
        {'headers': {'Referer': url, 'Accept': accept}, 'cookie': saved_cookie},                       # 桌面+登录
        {'headers': {'Referer': url, 'Accept': accept, 'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1'}, 'cookie': saved_cookie},  # 移动+登录
        {'headers': {'Referer': url, 'Accept': accept}, 'cookie': guest_cookie},                       # 桌面+游客
        {'headers': {'Referer': url, 'Accept': accept, 'User-Agent': 'Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1'}, 'cookie': guest_cookie},  # 移动+游客
    ]
    last_err = None
    max_rounds = 2  # 每组最多跑两轮，共最多 8 次尝试
    for rnd in range(max_rounds):
        for combo in combos:
            try:
                html = http_get_text(url, headers=combo['headers'], cookie=combo['cookie'], timeout=18)
                idx = html.find('window.__INITIAL_STATE__=')
                if idx >= 0:
                    start = html.find('=', idx) + 1
                    state, _ = json.JSONDecoder().raw_decode(html[start:].lstrip())
                    det = state.get('detail')
                    if det:
                        return det
                    last_err = "INITIAL_STATE 缺少 detail 字段"
                else:
                    last_err = f"页面被风控拦截（安全验证中间页，长度={len(html)}）"
            except Exception as e:
                last_err = str(e)
                if NET_ERR in str(e):
                    # 网络/代理不通：换请求头重试也无意义，立即快速失败
                    raise RuntimeError(NET_ERR)
            time.sleep(0.8 + rnd * 0.6)
    raise RuntimeError(f"抓取专栏 cv{cv_id} 失败（已重试 {max_rounds*len(combos)} 次）: {last_err}")

def get_article_via_api(cv_id: str, cookie: str = "") -> dict:
    """
    通过官方接口 /x/article/view?id=<cv> 抓取专栏全文（read 页被 412 风控时的主力通道）。
    返回与 read 页 detail 同构的结构，可直接交给 parse_article 解析。
    接口返回 data.opus.content.paragraphs（与 read 页同 schema），优先复用；
    否则回退 data.content 纯文本 + content_pic_list 配图。
    """
    url = f"https://api.bilibili.com/x/article/view?id={cv_id}"
    headers = {
        'Referer': f'https://www.bilibili.com/read/cv{cv_id}',
        'Accept': 'application/json, text/plain, */*',
    }
    data = http_get_json(url, headers=headers, cookie=cookie)
    code = data.get('code')
    if code != 0:
        raise RuntimeError(f"x/article/view 返回 [{code}] {data.get('message')}")
    d = data.get('data') or {}
    if not d:
        raise RuntimeError(f"x/article/view 无数据 (cv{cv_id})")

    opus = d.get('opus') or {}
    paragraphs = ((opus.get('content') or {}).get('paragraphs')) or []
    if not paragraphs:
        # 回退：把纯文本 content 切成段落，配图从 content_pic_list 取
        text = (d.get('content') or '').strip()
        paras = []
        for blk in re.split(r'\n\s*\n|\r\n\r\n', text):
            blk = blk.strip()
            if blk:
                paras.append({'para_type': 1, 'text': {'nodes': [{'word': {'words': blk}}]}})
        pics = d.get('content_pic_list') or []
        if isinstance(pics, list) and pics:
            pic_items = []
            for p in pics:
                u = p.get('url') if isinstance(p, dict) else p
                if u:
                    pic_items.append({'url': u})
            if pic_items:
                paras.append({'para_type': 2, 'pic': {'pics': pic_items}})
        paragraphs = paras

    author = d.get('author') or {}
    stats = d.get('stats') or {}
    opus_id = d.get('dyn_id_str') or (str(opus.get('opus_id')) if opus.get('opus_id') else '') or str(d.get('id') or '')
    return {
        'id_str': opus_id,
        'basic': {'id': d.get('id'), 'title': d.get('title')},
        'modules': [
            {'module_title': {'text': d.get('title') or ''}},
            {'module_author': {
                'name': author.get('name', '未知用户'),
                'mid': author.get('mid', ''),
                'pub_ts': d.get('publish_time') or d.get('ctime') or 0,
            }},
            {'module_content': {'paragraphs': paragraphs}},
            {'module_stat': {
                'comment': {'count': stats.get('reply', 0) or 0},
                'like': {'count': stats.get('like', 0) or 0},
                'forward': {'count': stats.get('share', 0) or 0},
            }},
        ],
        '_source': 'api',
    }

def _render_paragraphs_to_markdown(paragraphs: list) -> str:
    """将专栏 paragraphs 结构渲染为 Markdown 正文（文字 + 配图）。"""
    out = []
    for p in paragraphs or []:
        ptype = p.get('para_type')
        if ptype == 1:  # 文字段落
            nodes = (p.get('text') or {}).get('nodes') or []
            words = []
            for n in nodes:
                if n.get('word'):
                    w = n['word'].get('words')
                    if w:
                        style = n['word'].get('style') or {}
                        if style.get('bold') and '\n' not in w:
                            w = f"**{w}**"
                        words.append(w)
                elif n.get('link'):  # 内链/文集链接节点
                    lt = n['link'] or {}
                    show = lt.get('show_text') or lt.get('text') or ''
                    href = lt.get('link') or ''
                    words.append(f"[{show}]({href})" if show and href else show)
                elif n.get('emote'):  # 表情节点
                    em = n['emote'] or {}
                    url = em.get('url') or em.get('pic') or ''
                    txt = em.get('text') or em.get('name') or ''
                    words.append(f"![{txt}]({url})" if url and txt else (txt or url))
            text = ''.join(words).strip()
            if text:
                out.append(text)
        elif ptype == 2:  # 图片段落
            pics = (p.get('pic') or {}).get('pics') or []
            for pic in pics:
                u = pic.get('url') or pic.get('live_url')
                if u:
                    out.append(f"![专栏配图]({u})")
        elif ptype == 3:  # 引用
            nodes = (p.get('text') or {}).get('nodes') or []
            text = ''.join((n.get('word') or {}).get('words', '') for n in nodes).strip()
            if text:
                out.append(f"> {text}")
        else:  # 其他类型尝试通用提取
            txt = p.get('text')
            if isinstance(txt, dict):
                nodes = txt.get('nodes') or []
                text = ''.join((n.get('word') or {}).get('words', '') for n in nodes).strip()
                if text:
                    out.append(text)
    return '\n\n'.join(out)

def parse_article(detail: dict) -> dict:
    """从 read 页 detail 结构解析专栏元数据与正文 Markdown。"""
    basic = detail.get('basic') or {}
    modules = detail.get('modules') or []
    merged = {}
    for mod in modules:
        if isinstance(mod, dict):
            for k, v in mod.items():
                if k != 'module_type' and v is not None:
                    merged[k] = v
    title_mod = merged.get('module_title') or {}
    title = title_mod.get('text') or basic.get('title') or '无标题专栏'
    title = re.sub(r'\s*-\s*哔哩哔哩\s*$', '', str(title)).strip()
    author_mod = merged.get('module_author') or {}
    author = {
        'name': author_mod.get('name', '未知用户'),
        'mid': author_mod.get('mid', ''),
        'pub_date': author_mod.get('pub_ts') or author_mod.get('pub_date') or 0,
    }
    content_mod = merged.get('module_content') or {}
    body_md = _render_paragraphs_to_markdown(content_mod.get('paragraphs') or [])
    stat_mod = merged.get('module_stat') or {}
    def _cnt(node):
        if isinstance(node, dict):
            return node.get('count', 0) or 0
        return 0
    stat = {
        'comment': _cnt(stat_mod.get('comment')),
        'forward': _cnt(stat_mod.get('forward')),
        'like': _cnt(stat_mod.get('like')),
    }
    return {
        'cv_id': str(detail.get('id_str') or basic.get('id') or ''),
        'dynamic_id': str(detail.get('id_str') or ''),
        'comment_id': str(detail.get('id_str') or ''),
        'comment_type': 1,
        'title': title,
        'author': author,
        'body_md': body_md,
        'stat': stat,
        'url': f"https://www.bilibili.com/read/cv{detail.get('id_str') or basic.get('id') or ''}",
    }

def render_article_markdown(parsed: dict, comments: list, comment_mode_desc: str = "", content_mode: str = "both") -> str:
    """渲染专栏笔记。content_mode: body=仅正文 / comments=仅评论 / both=正文+评论。"""
    a = parsed.get('author', {})
    pub_ts = a.get('pub_date', 0)
    stat = parsed.get('stat', {})
    if content_mode not in ("body", "comments", "both"):
        content_mode = "both"
    mode_label = {"body": "仅专栏正文", "comments": "仅评论", "both": "专栏正文 + 评论"}[content_mode]
    lines = []
    lines.append(f"# {parsed.get('title', '无标题专栏')}")
    lines.append("")
    lines.append(f"> 🔗 **专栏直达**：[{parsed.get('url','')}]({parsed.get('url','')})  ")
    lines.append(f"> 👤 **作者**：[{a.get('name','未知')}](https://space.bilibili.com/{a.get('mid','')}) (UID: `{a.get('mid','')}`)  ")
    lines.append(f"> 📅 **发布时间**：`{format_pubdate(pub_ts)}` ｜ 📝 **类型**：`📰 专栏文章` ｜ 🗂️ **抓取模式**：`{mode_label}`")
    lines.append("")
    lines.append("### 📊 互动数据概览")
    lines.append("")
    lines.append("| 点赞数 | 评论数 | 分享数 |")
    lines.append("| :---: | :---: | :---: |")
    lines.append(f"| {stat.get('like',0):,} | {stat.get('comment',0):,} | {stat.get('forward',0):,} |")
    lines.append("")
    if content_mode in ("body", "both"):
        lines.append("### 📖 专栏正文")
        lines.append("")
        lines.append(parsed.get('body_md') or '*（正文为空或未能解析）*')
        lines.append("")
    if content_mode in ("comments", "both"):
        lines.extend(render_comment_section(comments, comment_mode_desc, "专栏评论区"))
    else:
        lines.append("> 💬 *本次为「仅专栏正文」模式，未抓取评论。*")
        lines.append("")
    if content_mode == "comments":
        lines.append("> 📖 *本次为「仅评论」模式，未抓取专栏正文。*")
        lines.append("")
    lines.append(f"*Generated by DSH Bilibili Digest Plugin on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}*")
    return "\n".join(lines)

def build_article_filename(parsed: dict, index_prefix: str = "") -> str:
    a = parsed.get('author', {})
    date_str = format_date_compact(a.get('pub_date', 0))
    clean_up = sanitize_component(a.get('name', '未知UP主'), max_len=30)
    clean_title = sanitize_component(parsed.get('title', '无标题'), max_len=45)
    prefix = f"{index_prefix}_" if index_prefix else ""
    return f"{prefix}{date_str}_[{clean_up}]_专栏_{clean_title}_({parsed.get('cv_id','')}).md"

def expand_nested_replies(comments: list, oid: str, comment_type: int, cookie: str, refer_url: str = "") -> int:
    """
    补齐楼中楼：主楼接口 (/x/v2/reply/wbi/main) 每层只返回少量预览回复，
    这里对 rcount > 已抓数的楼层逐个分页拉取 /x/v2/reply/reply，直到拿全该楼全部楼中楼。
    已通用化：视频(type=1)/动态(11,17)/专栏(11,12,17) 全管线、hot_60/all_100/custom 全模式均可调用。

    保留 root / parent / dialog 的关系字段，供渲染层拼装树状结构；
    记录 replies_complete / replies_declared / replies_fetched 让上层能显示是否全量。
    返回本次新增的楼中楼条数。
    """
    added = 0
    if not refer_url:
        refer_url = ("https://www.bilibili.com/video/av" + str(oid)
                     if str(comment_type).strip() == '1' else "https://www.bilibili.com/")
    headers = {
        'Referer': refer_url,
        'Origin': 'https://www.bilibili.com'
    }
    try:
        max_reply_pages = max(50, int(os.environ.get('BILI_DIGEST_MAX_REPLY_PAGES', '50')))
    except (TypeError, ValueError):
        max_reply_pages = 50
    for c in comments:
        try:
            rcount = int(c.get('rcount') or 0)
        except (TypeError, ValueError):
            rcount = 0
        subs = c.get('sub_replies') or []
        root = c.get('rpid')
        c['replies_declared'] = rcount
        if not root or rcount <= len(subs):
            c['sub_replies'] = subs
            c['replies_fetched'] = len(subs)
            c['replies_complete'] = bool(rcount <= len(subs))
            continue
        have = {str(s.get('rpid')) for s in subs}
        pn = 1
        stall = 0
        while len(subs) < rcount and pn <= max_reply_pages:
            url = (f"https://api.bilibili.com/x/v2/reply/reply?"
                   f"type={comment_type}&oid={oid}&root={root}&ps=20&pn={pn}")
            try:
                data = http_get_json_retry(url, headers=headers, cookie=cookie)
            except Exception:
                break
            if data.get('code') != 0:
                break
            d = data.get('data') or {}
            rs = d.get('replies') or []
            if not rs:
                break
            page_new = 0
            for sub in rs:
                rid = str(sub.get('rpid'))
                if rid in have:
                    continue
                have.add(rid)
                subs.append(normalize_sub_reply(sub))
                added += 1
                page_new += 1
            page = d.get('page') or {}
            total = page.get('count') or 0
            if total and len(subs) >= total:
                break
            # ⚠️ 服务端会把已删除/被折叠的回复过滤掉，因此可能返回「不满一页」的中间页，
            # 不能据此判定末页（否则会漏抓后续页）。以「空页」为结束信号；
            # 连续 3 页都没有新增唯一回复才判定停滞退出，防止异常分页死循环。
            if page_new:
                stall = 0
            else:
                stall += 1
                if stall >= 3:
                    break
            pn += 1
            time.sleep(0.3)
        subs.sort(key=lambda s: (s.get('ctime') or 0, str(s.get('rpid') or '')))
        c['sub_replies'] = subs
        c['replies_fetched'] = len(subs)
        c['replies_complete'] = bool(len(subs) >= rcount)
    return added

def fetch_article_comments(parsed: dict, cv_id: str, comment_mode: str, max_comments: int,
                           include_replies: bool, cookie: str) -> tuple:
    """
    专栏评论多候选探测：专栏/opus 评论的 oid×type 组合因业务线而异（read 页与
    /x/article/view 通道拿到的 id 也不同），逐个用小样本探测，命中后按用户模式全量抓取。
    返回 (comments, mode_desc)。
    """
    total_reply = parsed.get('stat', {}).get('comment', 0)
    refer = parsed.get('url') or f"https://www.bilibili.com/read/cv{cv_id}"
    opus_id = str(parsed.get('comment_id') or '')
    seen = []
    for oid in (str(cv_id), opus_id):
        if oid and oid not in seen:
            seen.append(oid)
    # type=12 为专栏/opus 评论真实通道；cv 号与视频 aid 可能撞号，故不探测 type=1（会误命中无关视频评论）
    combos = [(oid, t) for oid in seen for t in (12, 11, 17)]
    for oid, ctype in combos:
        try:
            probe, _ = get_video_comments(
                aid=oid, total_reply_count=total_reply, comment_mode='custom',
                max_count=5, include_replies=include_replies, cookie=cookie,
                comment_type=ctype, refer_url=refer, expand_full=False)
        except Exception:
            probe = []
        if probe:
            print(f"[i] 专栏评论命中候选 oid={oid} type={ctype}（{len(probe)} 条样本）", file=sys.stderr)
            # 正式抓取：get_video_comments 内部会对每层主楼逐页补齐全部楼中楼（全模式生效）
            comments, mode_desc = get_video_comments(
                aid=oid, total_reply_count=total_reply, comment_mode=comment_mode,
                max_count=max_comments, include_replies=include_replies, cookie=cookie,
                comment_type=ctype, refer_url=refer)
            return comments, mode_desc
        time.sleep(0.4)
    return [], "（未命中任何评论候选通道）"

def run_article_digest(target: str, comment_mode: str = "hot_60", max_comments: int = 20, include_replies: bool = True, output_path: str = None, cookie: str = "", index_prefix: str = "", content_mode: str = "both") -> dict:
    """
    【功能④-B】提取专栏文章（正文/配图/互动数据）及其评论树，生成规范化 Markdown。
    """
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    cv_id = resolve_article_id(target)
    # 主通道：官方 /x/article/view 接口（快且稳）；被风控时回退解析公开 read 页
    try:
        detail = get_article_via_api(cv_id, cookie=active_cookie)
        parsed = parse_article(detail)
    except Exception as api_err:
        print(f"[i] API 通道失败，回退 read 页: {str(api_err)[:80]}", file=sys.stderr)
        detail = get_article_detail(cv_id, cookie=active_cookie)
        parsed = parse_article(detail)
    # 保留原始 cv 号用于展示/命名（detail.id_str 是 opus 号，仅用于取评论）
    parsed['cv_id'] = str(cv_id)
    parsed['url'] = f"https://www.bilibili.com/read/cv{cv_id}"

    comment_id = parsed.get('comment_id')
    total_reply = parsed.get('stat', {}).get('comment', 0)
    comments = []
    mode_desc = ""
    if content_mode not in ("body", "comments", "both"):
        content_mode = "both"
    if content_mode in ("comments", "both") and (comment_id or cv_id):
        comments, mode_desc = fetch_article_comments(
            parsed, cv_id, comment_mode, max_comments, include_replies, active_cookie)

    md = render_article_markdown(parsed, comments, mode_desc, content_mode=content_mode)

    # 落盘
    if output_path:
        out = Path(output_path)
        if out.suffix.lower() == '.md':
            out_file = out
            out_file.parent.mkdir(parents=True, exist_ok=True)
        else:
            out_file = out / build_article_filename(parsed, index_prefix)
            out_file.parent.mkdir(parents=True, exist_ok=True)
    else:
        ensure_default_dir()
        out_file = DEFAULT_OUTPUT_DIR / build_article_filename(parsed, index_prefix)
    out_file.write_text(md, encoding='utf-8')
    comments_json_file = ""
    if content_mode in ("comments", "both"):
        comments_json_file = save_comments_json(out_file, comments, {
            'cv_id': str(cv_id), 'kind': 'article', 'title': parsed.get('title'),
            'author': parsed.get('author', {}).get('name'), 'article_content_mode': content_mode,
            'comment_mode': comment_mode, 'comment_mode_desc': mode_desc,
        })

    return {
        "status": "success",
        "detected_type": "ARTICLE",
        "cv_id": parsed.get('cv_id'),
        "title": parsed.get('title'),
        "author": parsed.get('author', {}).get('name'),
        "like_count": parsed.get('stat', {}).get('like', 0),
        "comment_count": len(comments),
        "comment_mode": comment_mode,
        "comment_mode_desc": mode_desc,
        "article_content_mode": content_mode,
        "comments_json_file": comments_json_file,
        "output_file": str(out_file.resolve()),
        "markdown_preview": md[:4000]
    }

# =========================================================================
#  【UP 主全部专栏（文章列表 + 全文批量抓取）】模块
# =========================================================================

def get_up_name(mid: str, cookie: str = "") -> str:
    """获取 UP 主昵称：优先 x/web-interface/card（稳定），回退 x/space/acc/info，最后回退 UID。"""
    for url in (f"https://api.bilibili.com/x/web-interface/card?mid={mid}",
                f"https://api.bilibili.com/x/space/acc/info?mid={mid}"):
        try:
            d = http_get_json(url, cookie=cookie)
            if d.get('code') == 0:
                data = d.get('data') or {}
                name = (data.get('card') or {}).get('name') or data.get('name')
                if name:
                    return name
        except Exception:
            continue
    return str(mid)

def get_user_article_list(mid: str, page_size: int = 30, max_pages: int = 200,
                           cookie: str = "", max_retries: int = 3) -> tuple:
    """
    分页拉取指定 UP 主的全部专栏文章列表（x/space/wbi/article）。
    WBI 签名 + 成对 buvid 设备指纹穿透风控；自动翻页直到取完全部专栏。
    返回 (articles_list, total_count)。
    """
    mixin_key = get_wbi_mixin_key(cookie)
    last_err = None
    for attempt in range(max_retries):
        all_arts = []
        seen = set()
        total = None
        try:
            headers = build_dynamic_headers(mid, cookie=cookie)
            for pn in range(1, max_pages + 1):
                params = {
                    'mid': str(mid),
                    'ps': str(page_size),
                    'pn': str(pn),
                    'order': 'pubdate',
                    'platform': 'web',
                    'web_location': '1550101',
                }
                signed = enc_wbi(params, mixin_key)
                url = f"https://api.bilibili.com/x/space/wbi/article?{urllib.parse.urlencode(signed)}"
                data = http_get_json(url, headers=headers, cookie=cookie)
                code = data.get('code')
                if code != 0:
                    last_err = f"[{code}] {data.get('message')}"
                    if all_arts:
                        break
                    raise RuntimeError(last_err)
                d = data.get('data') or {}
                if total is None:
                    total = int(d.get('count') or 0)
                    if total == 0 and not (d.get('articles') or []):
                        return [], 0  # 该 UP 主确实没有专栏，不算失败
                alist = d.get('articles') or d.get('list') or []
                if not alist:
                    break
                for a in alist:
                    cv_id = a.get('id') or a.get('aid') or a.get('id_str')
                    if not cv_id or str(cv_id) in seen:
                        continue
                    seen.add(str(cv_id))
                    stat = a.get('stats') or a.get('stat') or {}
                    if not isinstance(stat, dict):
                        stat = {}
                    cat = a.get('category')
                    cat_name = cat.get('name', '') if isinstance(cat, dict) else str(cat or '')
                    imgs = a.get('image_urls') or a.get('images') or []
                    if isinstance(imgs, str):
                        imgs = [imgs]
                    def _num(*vals):
                        for v in vals:
                            try:
                                return int(v)
                            except (TypeError, ValueError):
                                continue
                        return 0
                    all_arts.append({
                        'id': str(cv_id),
                        'title': a.get('title', ''),
                        'summary': (a.get('summary') or a.get('desc') or '').strip(),
                        'pubdate': _num(a.get('publish_time'), a.get('pubdate'), a.get('ctime'), a.get('created')),
                        'category': cat_name,
                        'cover': (imgs[0] if imgs else a.get('banner_url') or ''),
                        'like': _num(stat.get('like'), a.get('like')),
                        'reply': _num(stat.get('reply'), a.get('reply'), a.get('comment'), stat.get('comment')),
                        'view': _num(stat.get('view'), a.get('view')),
                    })
                if total is not None and len(all_arts) >= total:
                    break
                if len(alist) < page_size:
                    break
                time.sleep(0.5)
            if all_arts or total == 0:
                return all_arts, (total if total is not None else len(all_arts))
        except Exception as e:
            last_err = str(e)
            if NET_ERR in str(e):
                raise RuntimeError(NET_ERR)
        # 空结果或异常：稍候重试
        if attempt < max_retries - 1:
            time.sleep(1.5 + attempt)
    raise RuntimeError(f"获取 UP 主专栏列表失败（已重试 {max_retries} 次）: {last_err or '列表为空'}")

def run_user_articles(target: str, output_dir: str = None, cookie: str = "",
                      with_comments: bool = False, comment_mode: str = "hot_60",
                      max_comments: int = 15, include_replies: bool = True,
                      max_articles: int = 0, sort: str = "desc",
                      sleep: float = 1.0, content_mode: str = None) -> dict:
    """
    【功能⑤-B】批量抓取指定 UP 主的全部专栏：逐篇提取正文全文（配图/互动数据），
    生成系列 Markdown 笔记 + 00_总览索引目录。
    - 默认不抓评论（更快更稳），with_comments=True 时逐篇抓评论树。
    - max_articles=0 表示抓取全部专栏。
    - sleep：每篇之间的请求间隔秒数（额外叠加 0~0.4s 随机抖动防频控），默认 1.0s。
    """
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    if content_mode is None:
        content_mode = "both" if with_comments else "body"
    if content_mode not in ("body", "comments", "both"):
        content_mode = "both"
    with_comments = content_mode in ("comments", "both")
    content_mode_label = {"body": "仅专栏正文", "comments": "仅评论", "both": "专栏正文 + 评论"}[content_mode]
    mid = resolve_up_mid(target)

    # 取 UP 主昵称（card 接口优先，失败回退 UID）
    up_name = get_up_name(mid, cookie=active_cookie)

    if not output_dir:
        base_dir = ensure_default_dir()
        out_dir_path = base_dir / f"UP主专栏_{sanitize_component(up_name, max_len=30)}_{format_date_compact(0)}"
    else:
        out_dir_path = Path(output_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    print(f"[*] 正在分页拉取 UP 主（UID: {mid}）的全部专栏列表...", file=sys.stderr)
    articles, total = get_user_article_list(mid, cookie=active_cookie)
    if not articles:
        return {"status": "success", "message": f"UP 主（UID: {mid}, {up_name}）没有任何专栏文章",
                "up_name": up_name, "mid": mid, "total_reported": total,
                "article_count": 0, "output_directory": str(out_dir_path.resolve())}

    articles.sort(key=lambda a: a['pubdate'], reverse=(sort != 'asc'))
    if max_articles and max_articles > 0:
        articles = articles[:max_articles]

    mode_desc = ("未抓取（仅专栏正文模式）" if not with_comments else "")
    results = []
    failed = []
    index_md_lines = [
        f"# 📰 UP主全部专栏合集：{up_name}\n",
        f"> 👤 **UP主**：`{up_name}` (UID: `{mid}`) (https://space.bilibili.com/{mid})  \n"
        f"> 📊 **接口统计专栏总数**：`{total}` ｜ 本次抓取：`{len(articles)}` ｜ "
        f"🗂️ **专栏模式**：`{content_mode_label}` ｜ "
        f"💬 **评论**：{'每篇抓取 ' + comment_mode if with_comments else '未抓取'}  \n"
        f"> 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}` ｜ "
        f"🔀 **排序**：按发布时间{'降序（最新在前）' if sort != 'asc' else '升序（最早在前）'}\n",
        "### 📑 专栏目录与概览\n",
        "| # | 发布时间 | 专栏标题 | 分类 | 点赞 | 评论 | 浏览 | 独立笔记链接 |",
        "| :-: | :---: | :--- | :--- | :---: | :---: | :---: | :---: |"
    ]

    for idx, art in enumerate(articles, start=1):
        cv_id = art['id']
        try:
            print(f"[{idx}/{len(articles)}] 正在抓取专栏 cv{cv_id}: {art.get('title','')[:40]} ...", file=sys.stderr)
            # 主通道：官方 /x/article/view 接口（快且稳）；被风控时回退解析公开 read 页
            parsed = None
            try:
                detail = get_article_via_api(cv_id, cookie=active_cookie)
                parsed = parse_article(detail)
            except Exception as api_err:
                print(f"    [i] API 通道失败，回退 read 页: {str(api_err)[:80]}", file=sys.stderr)
                detail = get_article_detail(cv_id, cookie=active_cookie)
                parsed = parse_article(detail)
            parsed['cv_id'] = cv_id
            parsed['url'] = f"https://www.bilibili.com/read/cv{cv_id}"
            # 列表接口数据兜底（read 页解析失败时保底）
            if not parsed.get('title') or parsed['title'] == '无标题专栏':
                parsed['title'] = art.get('title') or parsed.get('title')
            if not parsed.get('body_md') and art.get('summary'):
                parsed['body_md'] = f"*（正文未能解析，以下为列表接口摘要）*\n\n> {art['summary']}"
            for k, fallback in (('like', art.get('like', 0)), ('comment', art.get('reply', 0))):
                if not parsed.get('stat', {}).get(k):
                    parsed.setdefault('stat', {})[k] = fallback

            comments = []
            mode_desc = ""
            if content_mode in ("comments", "both"):
                comment_id = parsed.get('comment_id')
                if comment_id or cv_id:
                    comments, cdesc = fetch_article_comments(
                        parsed, cv_id, comment_mode, max_comments, include_replies, active_cookie)
                    if cdesc:
                        mode_desc = cdesc

            md_content = render_article_markdown(parsed, comments, mode_desc, content_mode=content_mode)
            out_file = out_dir_path / build_article_filename(parsed, index_prefix=f"{idx:02d}")
            out_file.write_text(md_content, encoding='utf-8')
            comments_json_file = ""
            if content_mode in ("comments", "both"):
                comments_json_file = save_comments_json(out_file, comments, {
                    'cv_id': cv_id, 'kind': 'article', 'title': parsed.get('title'),
                    'author': parsed.get('author', {}).get('name'),
                    'article_content_mode': content_mode,
                    'comment_mode': comment_mode, 'comment_mode_desc': mode_desc,
                })

            title_txt = (parsed.get('title') or art.get('title') or '无标题').replace('|', '丨').replace('\n', ' ')
            index_md_lines.append(
                f"| {idx} | {format_pubdate(art.get('pubdate', 0))} | [{title_txt[:50]}](./{urllib.parse.quote(out_file.name)}) "
                f"| {art.get('category') or '—'} | {art.get('like', 0):,} | {art.get('reply', 0):,} | {art.get('view', 0):,} "
                f"| [cv{cv_id}](https://www.bilibili.com/read/cv{cv_id}) |"
            )
            results.append({
                "cv_id": cv_id,
                "title": parsed.get('title'),
                "pubdate": format_pubdate(art.get('pubdate', 0)),
                "comment_count": len(comments),
                "comments_json_file": comments_json_file,
                "output_file": str(out_file.resolve())
            })
            # 节流：基础间隔 + 0~0.4s 随机抖动，降低频控概率
            time.sleep(max(0.2, float(sleep)) + (time.time() % 1) * 0.4)
        except Exception as e:
            print(f"[!] 处理专栏 cv{cv_id} 失败: {e}", file=sys.stderr)
            failed.append({"cv_id": cv_id, "title": art.get('title', ''), "error": str(e)})

    index_md_lines.append("\n---\n")
    if failed:
        index_md_lines.append(f"\n> ⚠️ **抓取失败 {len(failed)} 篇**：\n")
        for fitem in failed:
            index_md_lines.append(f"> - cv{fitem['cv_id']} 《{fitem['title']}》 — {fitem['error']}\n")
    index_file = out_dir_path / f"00_【UP主专栏总览】_{sanitize_component(up_name, max_len=20)}_{format_date_compact(0)}.md"
    index_file.write_text("\n".join(index_md_lines), encoding='utf-8')

    return {
        "status": "success",
        "up_mid": mid,
        "up_name": up_name,
        "total_reported": total,
        "article_count": len(results),
        "failed_count": len(failed),
        "with_comments": with_comments,
        "article_content_mode": content_mode,
        "output_directory": str(out_dir_path.resolve()),
        "index_file": str(index_file.resolve()),
        "failed": failed,
        "articles": results,
    }

def run_user_videos_digest(target: str, max_videos: int = 5, comment_mode: str = "hot_60",
                           max_comments: int = 15, include_subtitles: bool = True,
                           with_ai: bool = True, with_danmaku: bool = False,
                           output_dir: str = None, cookie: str = "") -> dict:
    """抓取 UP 主最新 N 个投稿视频，逐个生成完整视频笔记（同 digest 管线）."""
    active_cookie = cookie.strip() if cookie else load_saved_cookie()
    mid = resolve_up_mid(target)
    up_name = get_up_name(mid, cookie=active_cookie)
    print(f"[*] 正在拉取 UP 主（UID: {mid}）的投稿视频列表...", file=sys.stderr)
    videos, total = get_user_video_list(mid, order='pubdate', page_size=50, cookie=active_cookie)
    videos.sort(key=lambda v: v.get('pubdate', 0), reverse=True)
    if max_videos and max_videos > 0:
        videos = videos[:max_videos]
    if not output_dir:
        out_dir_path = ensure_default_dir() / f"UP主视频_{sanitize_component(up_name, max_len=30)}_{format_date_compact(0)}"
    else:
        out_dir_path = Path(output_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    results = []
    failed = []
    index_lines = [
        f"# 📺 UP主最新投稿视频合集：{up_name}\n",
        f"> 👤 **UP主**：`{up_name}` (UID: `{mid}`) ｜ 🔗 https://space.bilibili.com/{mid}  \n"
        f"> 📊 **接口统计投稿总数**：`{total}` ｜ 本次抓取：`{len(videos)}` 个  \n"
        f"> 💬 **评论模式**：`{comment_mode}` ｜ 🕒 **生成时间**：`{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}`\n",
        "### 📑 视频目录\n",
        "| # | 发布时间 | 标题 | BV号 | 独立笔记链接 |",
        "| :-: | :---: | :--- | :---: | :---: |",
    ]
    for idx, v in enumerate(videos, 1):
        print(f"[{idx}/{len(videos)}] 正在抓取视频: {(v.get('title') or '')[:40]} ({v.get('bvid')}) ...", file=sys.stderr)
        try:
            res = run_digest(
                target=v['bvid'], max_comments=max_comments, comment_mode=comment_mode,
                include_replies=True, include_subtitles=include_subtitles,
                output_path=str(out_dir_path), cookie=active_cookie, index_prefix=f"{idx:02d}",
                with_ai=with_ai, with_danmaku=with_danmaku,
            )
            results.append(res)
            title_txt = (v.get('title') or '').replace('|', '丨').replace('\n', ' ')
            index_lines.append(f"| {idx} | {format_pubdate(v.get('pubdate', 0))} | [{title_txt[:50]}]({res['output_file']}) | `{v['bvid']}` | [{Path(res['output_file']).name}](./{urllib.parse.quote(Path(res['output_file']).name)}) |")
        except Exception as exc:
            failed.append({'bvid': v.get('bvid'), 'title': v.get('title'), 'error': str(exc)[:200]})
            print(f"[!] {v.get('bvid')} 抓取失败: {str(exc)[:120]}", file=sys.stderr)
        time.sleep(0.5)
    index_file = out_dir_path / f"00_【UP主投稿视频总览】_{sanitize_component(up_name, max_len=20)}_{format_date_compact(0)}.md"
    index_file.write_text("\n".join(index_lines), encoding='utf-8')
    return {
        "status": "success", "up_mid": mid, "up_name": up_name, "total_reported": total,
        "video_count": len(videos), "processed_count": len(results), "failed_count": len(failed),
        "output_directory": str(out_dir_path.resolve()), "index_file": str(index_file.resolve()),
        "videos": results, "failed": failed,
    }

# =========================================================================
#  【模糊意图智能路由】模块：无需用户精确指定子命令，自动识别输入类型并分发
# =========================================================================

def classify_bili_target(target: str) -> str:
    """
    自动识别用户输入的 B 站目标类型，返回大写类型标识：
    - VIDEO   ：视频稿件（BV号 / video 链接 / av号 / b23.tv视频短链）
    - ARTICLE ：专栏文章（read / cv 链接）
    - DYNAMIC ：单条动态（t.bilibili.com / opus / 超长纯数字动态ID）
    - USER    ：UP主空间（space.bilibili.com / 中短纯数字UID）
    - KEYWORD ：其余文本一律视为搜索关键词（主题/方向）
    """
    t = str(target).strip()
    if not t:
        return 'KEYWORD'
    # 1. 视频：BV号 / /video/ 路径 / av号
    if re.search(r'(BV[a-zA-Z0-9]{10})', t, re.IGNORECASE):
        return 'VIDEO'
    if re.search(r'/video/', t):
        return 'VIDEO'
    if re.search(r'(?:^|[^a-z])av(\d{1,12})', t, re.IGNORECASE):
        return 'VIDEO'
    # 2. UP主空间：space.bilibili.com
    if 'space.bilibili.com' in t:
        return 'USER'
    # 3. 专栏文章：read / cv（需在动态之前判断，cv 专栏有独立 read 页可抓全文）
    if re.search(r'/read/cv\d+', t, re.IGNORECASE) or re.search(r'(?:^|\s)cv\d+', t, re.IGNORECASE):
        return 'ARTICLE'
    # 4. 动态：t.bilibili.com / opus / 纯数字长ID（B站动态ID通常为19位）
    if 't.bilibili.com' in t or '/opus/' in t:
        return 'DYNAMIC'
    if re.fullmatch(r'\d{15,25}', t):
        return 'DYNAMIC'
    # 5. 中短纯数字：更可能是 UID（UP主空间）
    if re.fullmatch(r'\d{5,14}', t):
        return 'USER'
    # 6. 其余（含中文、空格、英文词组）：视为搜索关键词
    return 'KEYWORD'

TYPE_LABEL = {
    'VIDEO': '🎬 B站视频',
    'ARTICLE': '📰 B站专栏文章',
    'DYNAMIC': '📢 B站单条动态',
    'USER': '👤 UP主空间动态合集',
    'KEYWORD': '🔍 关键词主题检索'
}

def run_auto(target: str, count: int = 3, comment_mode: str = "hot_60", max_comments: int = 20, include_replies: bool = True, include_subtitles: bool = True, order: str = "totalrank", output: str = None, cookie: str = "", with_ai: bool = True, with_danmaku: bool = False) -> dict:
    """
    【模糊意图智能路由器】接受任意 B 站输入（视频/动态/UP主/关键词），自动识别类型并分发到对应管线，
    无需用户精确指定子命令或链接格式。
    """
    target = str(target).strip()
    detected = classify_bili_target(target)
    route_note = f"🧠 模糊意图识别结果：{TYPE_LABEL.get(detected, detected)}（已自动路由）"

    if detected == 'VIDEO':
        res = run_digest(
            target=target,
            max_comments=max_comments,
            comment_mode=comment_mode,
            include_replies=include_replies,
            include_subtitles=include_subtitles,
            output_path=output,
            cookie=cookie,
            with_ai=with_ai,
            with_danmaku=with_danmaku,
        )
    elif detected == 'DYNAMIC':
        res = run_dynamic_digest(
            target=target,
            comment_mode=comment_mode,
            max_comments=max_comments,
            include_replies=include_replies,
            output_path=output,
            cookie=cookie
        )
    elif detected == 'ARTICLE':
        res = run_article_digest(
            target=target,
            comment_mode=comment_mode,
            max_comments=max_comments,
            include_replies=include_replies,
            output_path=output,
            cookie=cookie
        )
    elif detected == 'USER':
        res = run_space_dynamics(
            target=target,
            count=max(1, min(20, count if count else 6)),
            comment_mode=comment_mode,
            max_comments=max_comments,
            include_replies=include_replies,
            output_dir=output,
            cookie=cookie
        )
    else:  # KEYWORD
        res = run_search_and_digest(
            keyword=target,
            count=max(1, min(10, count if count else 3)),
            order=order,
            comment_mode=comment_mode,
            max_comments=max_comments,
            include_subtitles=include_subtitles,
            output_dir=output,
            cookie=cookie,
            with_ai=with_ai,
            with_danmaku=with_danmaku,
        )

    if isinstance(res, dict):
        res['detected_type'] = detected
        res['route_note'] = route_note
    return res

def main():
    import argparse
    parser = argparse.ArgumentParser(description="B站全功能视频知识与评论提取工具")
    subparsers = parser.add_subparsers(dest="subcommand")

    # 子命令: auto（模糊意图智能路由，无需指定格式）
    p_auto = subparsers.add_parser("auto", help="模糊意图智能路由：输入任意 B 站视频/动态/UP主/关键词，自动识别类型并提取")
    p_auto.add_argument("target", help="任意 B 站输入：视频链接/BV号、动态链接/ID、UP主主页/UID、或搜索关键词")
    p_auto.add_argument("--count", "-k", type=int, default=3, help="批量场景数量（关键词搜索视频数 / UP主动态条数），默认 3")
    p_auto.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="评论抓取模式")
    p_auto.add_argument("--max-comments", "-n", type=int, default=20, help="评论数量上限，默认 20")
    p_auto.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_auto.add_argument("--no-subtitles", action="store_true", help="不提取字幕全文")
    p_auto.add_argument("--no-ai", action="store_true", help="不抓取官方 AI 总结")
    p_auto.add_argument("--with-danmaku", action="store_true", help="抓取弹幕并统计高频 TOP10")
    p_auto.add_argument("--order", choices=["totalrank", "click", "pubdate", "dm"], default="totalrank", help="关键词搜索排序方式")
    p_auto.add_argument("--output", "-o", help="输出 Markdown 文件或保存目录路径")
    p_auto.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: digest
    p_digest = subparsers.add_parser("digest", help="提取单视频摘要、字幕与热门评论")
    p_digest.add_argument("target", help="B站视频链接、短链或 BV 号")
    p_digest.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式：hot_60 (只抓取前60%热门评论，默认) / all_100 (全量抓取100%) / custom (指定数量)")
    p_digest.add_argument("--max-comments", "-n", type=int, default=20, help="提取评论数量上限，默认 20")
    p_digest.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_digest.add_argument("--no-subtitles", action="store_true", help="不提取完整字幕")
    p_digest.add_argument("--no-ai", action="store_true", help="不抓取官方 AI 总结")
    p_digest.add_argument("--with-danmaku", action="store_true", help="抓取弹幕并统计高频 TOP10")
    p_digest.add_argument("--output", "-o", help="输出 Markdown 文件或保存目录路径")
    p_digest.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: search
    p_search = subparsers.add_parser("search", help="搜索关键词批量提取视频知识与笔记")
    p_search.add_argument("keyword", help="搜索关键词/主题，如 '大肥鱼'、'Python教程'")
    p_search.add_argument("--count", "-k", type=int, default=3, help="批量提取前几个视频，默认 3")
    p_search.add_argument("--order", choices=["totalrank", "click", "pubdate", "dm"], default="totalrank", help="排序方式")
    p_search.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式：hot_60 (只抓取前60%热门评论) / all_100 (全量抓取100%)")
    p_search.add_argument("--max-comments", "-n", type=int, default=15, help="每个视频提取的评论数上限")
    p_search.add_argument("--no-subtitles", action="store_true", help="不提取字幕全文")
    p_search.add_argument("--no-ai", action="store_true", help="不抓取官方 AI 总结")
    p_search.add_argument("--with-danmaku", action="store_true", help="抓取弹幕并统计高频 TOP10")
    p_search.add_argument("--output-dir", "-o", help="保存文件夹目录")
    p_search.add_argument("--cookie", "-c", help="临时指定 Cookie")

    # 子命令: find-user
    p_user = subparsers.add_parser("find-user", help="批量查询用户在相关视频下的评论记录")
    p_user.add_argument("target_user", help="目标用户昵称或 UID")
    p_user.add_argument("--scope", "-s", required=True, help="检索范围：关键词或多个BV号(逗号分隔)")
    p_user.add_argument("--max-videos", type=int, default=5, help="扫描视频数量上限，默认 5")
    p_user.add_argument("--pages", type=int, default=5, help="每个视频翻页扫描深度，默认 5 页(约100楼)")
    p_user.add_argument("--output", "-o", help="输出 Markdown 报告路径")
    p_user.add_argument("--cookie", "-c", help="临时指定 Cookie")

    # 子命令: dynamic
    p_dyn = subparsers.add_parser("dynamic", help="提取单条动态（正文/配图/转发/评论）")
    p_dyn.add_argument("target", help="B站动态链接 (t.bilibili.com/<id>)、b23.tv 短链或纯数字动态 ID")
    p_dyn.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式：hot_60 (前60%热门) / all_100 (全量) / custom")
    p_dyn.add_argument("--max-comments", "-n", type=int, default=20, help="提取评论数量上限，默认 20")
    p_dyn.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_dyn.add_argument("--output", "-o", help="输出 Markdown 文件或保存目录路径")
    p_dyn.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: space
    p_space = subparsers.add_parser("space", help="批量获取 UP 主最新动态并生成合集")
    p_space.add_argument("target", help="UP 主主页链接 (space.bilibili.com/<uid>) 或纯数字 UID")
    p_space.add_argument("--count", "-k", type=int, default=6, help="拉取最新动态条数，默认 6")
    p_space.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式")
    p_space.add_argument("--max-comments", "-n", type=int, default=15, help="每条动态提取的评论数上限")
    p_space.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_space.add_argument("--output-dir", "-o", help="保存文件夹目录")
    p_space.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: videos（UP主全部投稿视频清单）
    p_videos = subparsers.add_parser("videos", help="提取 UP 主全部投稿视频清单（标题+发布时间，可排序）")
    p_videos.add_argument("target", help="UP 主主页链接 (space.bilibili.com/<uid>) 或纯数字 UID")
    p_videos.add_argument("--sort", choices=["asc", "desc"], default="asc", help="按发布时间排序：asc 升序（最早在前，默认） / desc 降序")
    p_videos.add_argument("--order", choices=["pubdate", "click", "stow"], default="pubdate", help="接口分页顺序，默认 pubdate")
    p_videos.add_argument("--page-size", type=int, default=50, help="每页条数，默认 50")
    p_videos.add_argument("--output", "-o", help="输出 Markdown 文件或保存目录路径")
    p_videos.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: article
    p_art = subparsers.add_parser("article", help="提取专栏文章（正文/配图/评论）")
    p_art.add_argument("target", help="专栏链接 (bilibili.com/read/cv<id>)、cv 号或 opus 链接")
    p_art.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式")
    p_art.add_argument("--max-comments", "-n", type=int, default=20, help="提取评论数量上限，默认 20")
    p_art.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_art.add_argument("--content-mode", choices=["body", "both", "comments"], default="both", help="专栏抓取模式：body=仅正文 / both=正文+评论 / comments=仅评论")
    p_art.add_argument("--output", "-o", help="输出 Markdown 文件或保存目录路径")
    p_art.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: config
    p_config = subparsers.add_parser("config", help="配置持久化 B站 Cookie")
    p_config.add_argument("cookie", help="B站账号 Cookie 或 SESSDATA 字符串")

    # 子命令: articles（UP主全部专栏批量抓取）
    p_arts = subparsers.add_parser("articles", help="批量抓取 UP 主全部专栏（正文全文+配图+总览索引）")
    p_arts.add_argument("target", help="UP 主主页链接 (space.bilibili.com/<uid>) 或纯数字 UID")
    p_arts.add_argument("--with-comments", action="store_true", help="同时抓取每篇专栏的评论树（较慢，默认不抓）")
    p_arts.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60", help="抓取评论模式（配合 --with-comments）")
    p_arts.add_argument("--max-comments", "-n", type=int, default=15, help="每篇专栏评论数上限，默认 15")
    p_arts.add_argument("--no-replies", action="store_true", help="不包含二级楼中楼回复")
    p_arts.add_argument("--content-mode", choices=["body", "both", "comments"], default=None, help="专栏抓取模式（默认：未给时为 body；给了 --with-comments 时为 both）")
    p_arts.add_argument("--max", type=int, default=0, help="最多抓取前 N 篇，0=全部（默认）")
    p_arts.add_argument("--sort", choices=["asc", "desc"], default="desc", help="按发布时间排序：desc 降序（最新在前，默认） / asc 升序")
    p_arts.add_argument("--sleep", type=float, default=1.0, help="每篇专栏之间的请求间隔秒数（另加 0~0.4s 随机抖动防频控），默认 1.0")
    p_arts.add_argument("--output-dir", "-o", help="保存文件夹目录")
    p_arts.add_argument("--cookie", "-c", help="临时指定 B站 Cookie / SESSDATA")

    # 子命令: status
    p_status = subparsers.add_parser("status", help="检查当前配置的 B站凭据状态")

    # 子命令: account（扫码登录 / 状态 / 退出）
    p_account = subparsers.add_parser("account", help="B站账号扫码登录/登录状态/退出登录")
    p_account.add_argument("action", choices=["status", "qr-start", "qr-poll", "logout", "import"])
    p_account.add_argument("--key", help="qr-poll 的 qrcode_key")
    p_account.add_argument("--cookie", "-c", help="import 时手动传入 Cookie（也可从 stdin JSON/文本读）")

    # 子命令: footprint（账号足迹扫描）
    p_fp = subparsers.add_parser("footprint", help="账号足迹：在指定视频范围内扫描某账号的主楼/楼中楼发言")
    p_fp.add_argument("target_user", help="目标账号 UID 或昵称")
    p_fp.add_argument("--scope-kind", choices=["videos", "keyword", "up"], required=True)
    p_fp.add_argument("--scope-value", required=True, help="视频列表(BV/链接，换行或逗号分隔) / 关键词 / UP主主页链接或UID")
    p_fp.add_argument("--max-videos", type=int, default=10)
    p_fp.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100"], default="all_100")
    p_fp.add_argument("--output", "-o")
    p_fp.add_argument("--cookie", "-c")

    # 子命令: duplicates（跨视频雷同评论分析）
    p_dup = subparsers.add_parser("duplicates", help="跨视频雷同评论分析（归一化精确 + 可选近似）")
    p_dup.add_argument("--videos", default="", help="视频 BV/链接，换行或逗号分隔")
    p_dup.add_argument("--keyword", default="", help="或给定关键词，取搜索前 N 个视频")
    p_dup.add_argument("--count", type=int, default=5, help="关键词搜出的视频数量，默认 5")
    p_dup.add_argument("--min-len", type=int, default=6)
    p_dup.add_argument("--threshold", type=float, default=0.85)
    p_dup.add_argument("--no-near", action="store_true", help="只做归一化精确匹配，不做近似")
    p_dup.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100"], default="all_100")
    p_dup.add_argument("--output", "-o")
    p_dup.add_argument("--cookie", "-c")

    # 子命令: user-videos（UP主最新 N 个投稿视频逐个 digest）
    p_uv = subparsers.add_parser("user-videos", help="抓取 UP 主最新 N 个投稿视频并逐个生成完整笔记")
    p_uv.add_argument("target")
    p_uv.add_argument("--max-videos", type=int, default=5)
    p_uv.add_argument("--comment-mode", "-m", choices=["hot_60", "all_100", "custom"], default="hot_60")
    p_uv.add_argument("--max-comments", "-n", type=int, default=15)
    p_uv.add_argument("--no-subtitles", action="store_true")
    p_uv.add_argument("--no-ai", action="store_true")
    p_uv.add_argument("--with-danmaku", action="store_true")
    p_uv.add_argument("--output-dir", "-o")
    p_uv.add_argument("--cookie", "-c")

    # 子命令: classify（仅识别输入类型，不发请求）
    p_cls = subparsers.add_parser("classify", help="识别 B站输入类型（不发网络请求）")
    p_cls.add_argument("target")

    args = parser.parse_args()

    if args.subcommand == "config":
        ok = save_cookie(args.cookie)
        if ok:
            print(f"[OK] B站 Cookie 已成功保存至: {CREDENTIALS_FILE}")
        else:
            print("[Error] 保存 Cookie 失败", file=sys.stderr)
            sys.exit(1)

    elif args.subcommand == "status":
        ck = load_saved_cookie()
        has_sess = "SESSDATA" in ck
        print(f"[Status] 凭据状态: SESSDATA={has_sess}, 存储路径: {CREDENTIALS_FILE}")

    elif args.subcommand == "account":
        try:
            import bili_auth as ba
            action = args.action
            if action == "status":
                res = ba.account_status()
            elif action == "qr-start":
                res = ba.qr_start()
            elif action == "qr-poll":
                res = ba.qr_poll(args.key or "")
            elif action == "logout":
                res = ba.logout()
            elif action == "import":
                ck = args.cookie or ""
                if not ck:
                    raw = sys.stdin.read().strip()
                    if raw.startswith("{"):
                        ck = (json.loads(raw) or {}).get("cookie", "")
                    else:
                        ck = raw
                res = ba.import_cookie(ck)
            else:
                res = {"status": "error", "message": "unknown action"}
            print(json.dumps(res, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False))
            sys.exit(1)

    elif args.subcommand == "classify":
        try:
            t = classify_bili_target(args.target)
            print(json.dumps({"status": "success", "type": t, "label": TYPE_LABEL.get(t, t)}, ensure_ascii=False))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False))
            sys.exit(1)

    elif args.subcommand == "footprint":
        try:
            import bili_analysis as ba
            res = ba.run_account_footprint(
                target_user=args.target_user, scope_kind=args.scope_kind,
                scope_value=args.scope_value, max_videos=args.max_videos,
                output_path=args.output, comment_mode=args.comment_mode,
                cookie=args.cookie or "")
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "duplicates":
        try:
            import bili_analysis as ba
            res = ba.run_duplicate_analysis(
                video_list=args.videos, keyword=args.keyword, count=args.count,
                min_len=args.min_len, threshold=args.threshold,
                include_near=not args.no_near, output_path=args.output,
                comment_mode=args.comment_mode, cookie=args.cookie or "")
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "user-videos":
        try:
            res = run_user_videos_digest(
                target=args.target, max_videos=args.max_videos,
                comment_mode=args.comment_mode, max_comments=args.max_comments,
                include_subtitles=not args.no_subtitles, with_ai=not args.no_ai,
                with_danmaku=args.with_danmaku, output_dir=args.output_dir,
                cookie=args.cookie or "")
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "auto":
        try:
            res = run_auto(
                target=args.target,
                count=args.count,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_replies=not args.no_replies,
                include_subtitles=not args.no_subtitles,
                order=args.order,
                output=args.output,
                cookie=args.cookie or "",
                with_ai=not args.no_ai,
                with_danmaku=args.with_danmaku
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "digest":
        try:
            res = run_digest(
                target=args.target,
                max_comments=args.max_comments,
                comment_mode=args.comment_mode,
                include_replies=not args.no_replies,
                include_subtitles=not args.no_subtitles,
                output_path=args.output,
                cookie=args.cookie or "",
                with_ai=not args.no_ai,
                with_danmaku=args.with_danmaku
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "search":
        try:
            res = run_search_and_digest(
                keyword=args.keyword,
                count=args.count,
                order=args.order,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_subtitles=not args.no_subtitles,
                output_dir=args.output_dir,
                cookie=args.cookie or "",
                with_ai=not args.no_ai,
                with_danmaku=args.with_danmaku
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "find-user":
        try:
            res = run_find_user_comments(
                target_user=args.target_user,
                search_scope=args.scope,
                max_videos=args.max_videos,
                scan_pages=args.pages,
                output_path=args.output,
                cookie=args.cookie or ""
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "dynamic":
        try:
            res = run_dynamic_digest(
                target=args.target,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_replies=not args.no_replies,
                output_path=args.output,
                cookie=args.cookie or ""
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "videos":
        try:
            res = run_user_video_list(
                target=args.target,
                order=args.order,
                sort=args.sort,
                page_size=args.page_size,
                output_path=args.output,
                cookie=args.cookie or ""
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "article":
        try:
            res = run_article_digest(
                target=args.target,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_replies=not args.no_replies,
                output_path=args.output,
                cookie=args.cookie or "",
                content_mode=args.content_mode
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "articles":
        try:
            res = run_user_articles(
                target=args.target,
                output_dir=args.output_dir,
                cookie=args.cookie or "",
                with_comments=args.with_comments,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_replies=not args.no_replies,
                max_articles=args.max,
                sort=args.sort,
                sleep=args.sleep,
                content_mode=args.content_mode
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif args.subcommand == "space":
        try:
            res = run_space_dynamics(
                target=args.target,
                count=args.count,
                comment_mode=args.comment_mode,
                max_comments=args.max_comments,
                include_replies=not args.no_replies,
                output_dir=args.output_dir,
                cookie=args.cookie or ""
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
        except Exception as e:
            print(json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False, indent=2))
            sys.exit(1)

    elif not args.subcommand and len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        # 兼容简易直接调用 digest
        res = run_digest(target=sys.argv[1])
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        parser.print_help()

if __name__ == "__main__":
    main()
