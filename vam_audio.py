# -*- coding: utf-8 -*-
"""VaM 音频管理:扫描 .var 包内音频,列表按大小排序,本地试听(只读,不删)"""
import os, sys, json, io, zipfile, time, threading, subprocess, tempfile
from urllib.parse import urlparse, parse_qs
from http.server import BaseHTTPRequestHandler

PKG_DIR = None   # server 初始化
CACHE = {"at": 0, "items": [], "busy": False}
AUD_EXT = (".ogg", ".wav", ".mp3", ".m4a", ".flac", ".aac", ".opus", ".mp2", ".aiff", ".wma")

def set_pkg(p):
    global PKG_DIR
    PKG_DIR = p

def scan_audio(force=False):
    """返回 [{var, name, size, ext}] 按 size 降序。缓存 600 秒。"""
    now = time.time()
    if not force and CACHE["items"] and now - CACHE["at"] < 600:
        return CACHE["items"]
    if not PKG_DIR or not os.path.isdir(PKG_DIR):
        return []
    items = []
    try:
        vs = [f for f in os.listdir(PKG_DIR) if f.lower().endswith(".var")]
    except Exception:
        return []
    for v in vs:
        try:
            with zipfile.ZipFile(os.path.join(PKG_DIR, v)) as z:
                for nm in z.namelist():
                    if nm.lower().endswith(AUD_EXT):
                        info = z.getinfo(nm)
                        items.append({"var": v[:-4], "name": nm, "size": info.file_size,
                                      "ext": os.path.splitext(nm)[1].lower()})
        except Exception:
            pass
    items.sort(key=lambda x: -x["size"])
    CACHE["at"] = now; CACHE["items"] = items
    return items

def handle_audio_GET(path, q):
    """返回 (ok, payload_json_str) 或 None 表示不处理"""
    if path == "/api/audio/list":
        force = (q.get("refresh", ["0"])[0] == "1")
        keyword = (q.get("q", [""])[0] or "").strip().lower()
        items = scan_audio(force)
        if keyword:
            items = [x for x in items if keyword in x["var"].lower() or keyword in x["name"].lower()]
        total_bytes = sum(x["size"] for x in items)
        try:
            page = max(1, int(q.get("page", ["1"])[0]))
            size = min(300, max(1, int(q.get("size", ["50"])[0])))
        except Exception:
            page, size = 1, 50
        seg = items[(page-1)*size:page*size]
        return (True, json.dumps({"total": len(items), "totalBytes": total_bytes, "items": seg,
                                  "cacheAt": CACHE["at"]}, ensure_ascii=False))
    return None

def play_audio(var, name):
    """解包一条音频到临时文件并用系统默认播放器打开。返回 (ok, msg)"""
    if ".." in name or name.startswith("/") or "\\" in name:
        return (False, "非法路径")
    vp = os.path.join(PKG_DIR, var + ".var")
    if not os.path.isfile(vp):
        return (False, "找不到包 " + var)
    try:
        with zipfile.ZipFile(vp) as z:
            if name not in z.namelist():
                return (False, "包内找不到 " + name)
            data = z.read(name)
    except Exception as e:
        return (False, "读取失败: " + str(e))
    ext = os.path.splitext(name)[1] or ".mp3"
    fd, tmp = tempfile.mkstemp(suffix=ext, prefix="vam_audio_")
    try:
        with os.fdopen(fd, "wb") as f: f.write(data)
        if sys.platform == "win32":
            os.startfile(tmp)
        else:
            subprocess.Popen(["xdg-open", tmp])
        return (True, "已用系统播放器打开: " + os.path.basename(name))
    except Exception as e:
        return (False, "打开失败: " + str(e))
