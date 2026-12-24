# -*- coding: utf-8 -*-
"""bili_auth.py —— B站扫码登录 / 账号状态 / 退出登录（从原 BiliFetch 桌面版 port）。

特点：
  * 只用 B站官方 passport 网页扫码接口（generate + poll）
  * 登录成功从响应 Set-Cookie 头收齐 SESSDATA / bili_jct / DedeUserID / ...
  * 写前用 x/web-interface/nav 验证登录态
  * 凭据写入 bili_digest 同一份 ~/.dsh/bilibili_credentials.json（CLI / 旧桌面版共享）

注意：二维码图片使用 qrcode 库；本插件从 _vendor 目录内置（DSH 运行时 Python 未装）。
"""
from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import bili_digest as bd  # noqa: E402


PASSPORT = "https://passport.bilibili.com"
NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
QR_GENERATE_URL = PASSPORT + "/x/passport-login/web/qrcode/generate"
QR_POLL_URL = PASSPORT + "/x/passport-login/web/qrcode/poll"
LOGOUT_URL = PASSPORT + "/login/exit/v2"

# 官方网页扫码状态码（参考 bilibiliDownloader BiliQrCodeData 注释）：
#   0     登录成功
#   86101 未扫码
#   86090 已扫码，待手机确认
#   86038 二维码已失效
QR_STATUS = {
    0: "success",
    86101: "waiting",
    86090: "scanned",
    86038: "expired",
}


def _passport_get(url: str, timeout: int = 15):
    """GET passport 接口，返回 (json_body, [Set-Cookie, ...])。

    这里不能用 bd.http_get_json（它只返回 body），登录成功的 Cookie 在响应头里。
    """
    headers = dict(bd.DEFAULT_HEADERS)
    headers.update({
        "Referer": "https://www.bilibili.com/",
        "Origin": "https://www.bilibili.com",
        "Accept": "application/json, text/plain, */*",
    })
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, context=bd.SSL_CTX, timeout=timeout) as resp:
        raw = resp.read()
        try:
            cookies = resp.headers.get_all("Set-Cookie") or []
        except Exception:
            cookies = []
    try:
        body = json.loads(raw.decode("utf-8", errors="ignore"))
    except Exception as exc:
        raise RuntimeError("passport 接口返回非 JSON: " + str(exc))
    return body, cookies


def _assemble_cookie(set_cookies) -> str:
    """从 Set-Cookie 头集合提取登录关键 Cookie（SESSDATA/bili_jct/…）。"""
    pairs = {}
    for item in set_cookies or []:
        first = str(item).split(";", 1)[0].strip()
        if "=" in first:
            k, v = first.split("=", 1)
            k, v = k.strip(), v.strip()
            if k:
                pairs[k] = v
    if "SESSDATA" not in pairs:
        return ""
    order = ["SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid", "SESSDATA_id"]
    parts = [f"{k}={pairs[k]}" for k in order if k in pairs]
    for k, v in pairs.items():
        if k not in order:
            parts.append(f"{k}={v}")
    return "; ".join(parts)


def _qrcode_png(url: str) -> str:
    """生成二维码 PNG 的 base64；失败返回空串（调用方降级为复制链接）。"""
    try:
        vendor = str(_HERE / "_vendor")
        if vendor not in sys.path:
            sys.path.insert(0, vendor)
        import qrcode  # noqa: WPS433

        img = qrcode.make(url, box_size=8, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return ""


def qr_start() -> dict:
    """拉取登录二维码。返回 {status:'success', qr_key, url, png_base64, expires_in:180}。"""
    body, _ = _passport_get(QR_GENERATE_URL)
    if body.get("code") != 0:
        return {"status": "error", "code": body.get("code"),
                "message": str(body.get("message") or "获取二维码失败")}
    data = body.get("data") or {}
    url = data.get("url") or ""
    key = data.get("qrcode_key") or ""
    if not url or not key:
        return {"status": "error", "message": "获取二维码失败：响应缺少 url/qrcode_key"}
    return {
        "status": "success",
        "qr_key": key,
        "url": url,
        "png_base64": _qrcode_png(url),
        "expires_in": 180,
    }


def nav_identity(cookie: str = "") -> dict:
    """nav 接口验证 Cookie 并返回身份。错误时 {is_login:false,error:...}。"""
    try:
        data = bd.http_get_json(NAV_URL, cookie=cookie or bd.load_saved_cookie())
    except Exception as exc:
        return {"is_login": False, "uname": "", "mid": 0, "face": "",
                "error": str(exc)[:300]}
    d = data.get("data") or {}
    mid = d.get("mid") or 0
    is_login = bool(d.get("isLogin")) or (bool(mid) and str(mid) != "0")
    out = {"is_login": bool(is_login), "uname": "", "mid": 0, "face": "",
           "level": 0, "vipStatus": 0}
    if is_login:
        out.update({
            "uname": d.get("uname") or "",
            "mid": mid,
            "face": d.get("face") or "",
            "level": (d.get("level_info") or {}).get("current_level") or 0,
            "vipStatus": d.get("vipStatus") or 0,
        })
    elif data.get("code") not in (0, -101):
        out["error"] = f"[{data.get('code')}] {data.get('message')}"
    return out


def account_status() -> dict:
    """查询当前本地凭据的登录态。不返回 Cookie 本体。"""
    cookie = bd.load_saved_cookie()
    has_cookie = "SESSDATA" in (cookie or "")
    ident = nav_identity(cookie)
    out = {"status": "success", "has_cookie": has_cookie, **ident}
    return out


def qr_poll(qr_key: str) -> dict:
    """轮询扫码状态。成功时验证并写凭据，返回身份（不返回 Cookie）。"""
    qr_key = (qr_key or "").strip()
    if not qr_key:
        return {"status": "error", "message": "qr_key 不能为空"}
    try:
        body, set_cookies = _passport_get(
            QR_POLL_URL + "?qrcode_key=" + urllib.parse.quote(qr_key))
    except Exception as exc:
        return {"status": "error", "message": str(exc)[:300]}
    if body.get("code") != 0:
        return {"status": "error", "code": body.get("code"),
                "message": str(body.get("message") or "轮询失败")}
    data = body.get("data") or {}
    try:
        inner = int(data.get("code", -1))
    except Exception:
        inner = -1
    state = QR_STATUS.get(inner, "error")
    out = {"status": state, "code": inner, "message": str(data.get("message") or "")}
    if state != "success":
        return out
    cookie = _assemble_cookie(set_cookies)
    if not cookie:
        out.update({"status": "error", "message": "登录成功但未从响应头取到 SESSDATA"})
        return out
    ident = nav_identity(cookie)
    if not ident.get("is_login"):
        out.update({"status": "error", "is_login": False,
                    "message": ident.get("error") or "nav 未确认登录"})
        return out
    ok = bd.save_cookie(cookie)
    out.update({
        "is_login": True,
        "uname": ident.get("uname", ""),
        "mid": ident.get("mid", 0),
        "face": ident.get("face", ""),
        "level": ident.get("level", 0),
        "vipStatus": ident.get("vipStatus", 0),
        "saved": bool(ok),
    })
    if not ok:
        out["message"] = "登录已确认但写入凭据文件失败"
    return out


def import_cookie(cookie_str: str) -> dict:
    """手动粘贴 Cookie 兜底：验证后保存。"""
    cookie = (cookie_str or "").strip()
    if not cookie:
        return {"status": "error", "is_login": False, "message": "cookie 不能为空"}
    if "SESSDATA" not in cookie:
        if "=" not in cookie and len(cookie) > 20:
            cookie = f"SESSDATA={cookie}"
        else:
            return {"status": "error", "is_login": False,
                    "message": "Cookie 中缺少 SESSDATA 字段"}
    if "buvid3=" not in cookie:
        cookie = f"buvid3={bd.make_buvid()}; {cookie}"
    ident = nav_identity(cookie)
    if not ident.get("is_login"):
        return {"status": "error", "is_login": False,
                "message": ident.get("error") or "Cookie 无效或已过期（nav 未确认登录）"}
    ok = bd.save_cookie(cookie)
    return {"status": "success" if ok else "error", **ident, "saved": bool(ok),
            **({} if ok else {"message": "验证通过但写入凭据文件失败"})}


def logout() -> dict:
    """退出登录：尽量调官方 logout，然后清空共享凭据。"""
    cookie = bd.load_saved_cookie()
    server_ok = False
    if cookie and "SESSDATA" in cookie:
        try:
            csrf = ""
            for seg in cookie.split(";"):
                if "=" in seg:
                    k, v = seg.strip().split("=", 1)
                    if k.strip() == "bili_jct":
                        csrf = v.strip()
                        break
            if csrf:
                data = urllib.parse.urlencode({"biliCSRF": csrf}).encode("utf-8")
                req = urllib.request.Request(LOGOUT_URL, data=data, headers={
                    **bd.DEFAULT_HEADERS,
                    "Cookie": cookie,
                    "Referer": "https://www.bilibili.com/",
                    "Content-Type": "application/x-www-form-urlencoded",
                })
                with urllib.request.urlopen(req, context=bd.SSL_CTX, timeout=12) as resp:
                    body = json.loads(resp.read().decode("utf-8", errors="ignore"))
                    server_ok = body.get("code") == 0
        except Exception:
            server_ok = False
    saved = bd.save_cookie("")
    return {"status": "success" if saved else "error",
            "logged_out": bool(saved), "server_logout": bool(server_ok)}
