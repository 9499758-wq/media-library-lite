#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图库视频库：Windows 内网轻量版。仅 Python 标准库 + ffmpeg 缩略图。"""
import base64, hashlib, hmac, ipaddress, json, mimetypes, os, re, secrets, shutil, socket
import sqlite3, subprocess, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_NAME = "图库视频库"
VERSION = "2.6.1"
BASE = Path(os.environ.get("MEDIA_BASE", r"D:\media-library" if os.name == "nt" else "./media-library-data"))
ROOT = Path(os.environ.get("MEDIA_ROOT", str(BASE / "files")))
DATA = Path(os.environ.get("MEDIA_DATA", str(BASE / "data")))
CACHE = Path(os.environ.get("MEDIA_CACHE", str(BASE / "cache" / "thumbs")))
RECYCLE = Path(os.environ.get("MEDIA_RECYCLE", str(BASE / "recycle")))
PORT = int(os.environ.get("MEDIA_PORT", "8765"))
MAX_FILE = int(os.environ.get("MEDIA_MAX_FILE_GB", "8")) * 1024**3
MAX_LIBRARY = int(os.environ.get("MEDIA_MAX_LIBRARY_GB", "320")) * 1024**3
MIN_FREE = int(os.environ.get("MEDIA_MIN_FREE_GB", "25")) * 1024**3
CATEGORIES = ["图库", "视频库", "上传收件箱", "手卡库"]
AUTO_CATS = ["鲜花", "绿植盆栽", "虫草滋补", "人物出镜", "产品图", "直播场景", "航拍素材", "活动手卡", "其他素材"]
CAT_KEYWORDS = [
    ("活动手卡", ["手卡", "价格牌", "活动价", "促销", "秒杀", "福利价"]),
    ("虫草滋补", ["虫草", "燕窝", "花胶", "海参", "滋补", "那曲", "冬虫夏草", "羊肚菌", "松茸"]),
    ("鲜花", ["玫瑰", "百合", "向日葵", "郁金香", "康乃馨", "绣球", "菊花", "兰花", "牡丹", "芍药", "洋桔梗", "满天星", "花束", "鲜花", "花材", "无花果"]),
    ("绿植盆栽", ["绿植", "盆栽", "多肉", "发财树", "绿萝", "龟背竹", "琴叶榕", "吊兰", "虎皮兰", "盆景"]),
    ("人物出镜", ["主播", "人物", "手持", "出镜", "口播", "讲解", "副播", "助播"]),
    ("航拍素材", ["dji", "航拍", "无人机", "空拍", "aerial", "drone"]),
    ("直播场景", ["直播间", "背景", "场景", "场地", "仓库", "展厅"]),
    ("产品图", ["产品", "白底", "主图", "详情", "包装", "礼盒"]),
]
CAT_POINTS = {
    "鲜花": ["产地直发 · 新鲜现采", "花苞饱满 · 开放度好", "顺丰冷链 · 破损包赔"],
    "绿植盆栽": ["源头苗圃 · 精选好苗", "根系发达 · 好养易活", "带盆发货 · 到手即摆"],
    "虫草滋补": ["条形饱满 · 色泽金黄", "品质可靠 · 根根精选", "源头直供 · 假一赔十"],
    "人物出镜": ["主播实拍 · 真实呈现", "细节看得见 · 放心下单", "直播间专享价"],
    "产品图": ["品质严选 · 实物实拍", "规格齐全 · 现货速发", "售后无忧 · 放心购买"],
    "直播场景": ["源头仓储 · 现货充足", "每日直播 · 专享福利", "品质把控 · 严格筛选"],
    "航拍素材": ["高空实拍 · 基地全景", "源头直供 · 眼见为实", "每日直播 · 专享福利"],
    "活动手卡": ["直播间专享 · 限时福利", "数量有限 · 抢完恢复原价", "下单备注 · 优先发货"],
    "其他素材": ["精选素材", "现货速发 · 售后无忧", "直播间专享价"],
}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic", ".heif", ".avif"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v"}
MEDIA_EXT = IMAGE_EXT | VIDEO_EXT
CTYPE = {".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png",".gif":"image/gif",".webp":"image/webp",
         ".bmp":"image/bmp",".heic":"image/heic",".heif":"image/heif",".avif":"image/avif",
         ".mp4":"video/mp4",".m4v":"video/mp4",".mov":"video/quicktime",".webm":"video/webm",
         ".mkv":"video/x-matroska",".avi":"video/x-msvideo"}
RESERVED = {"CON","PRN","AUX","NUL"} | {f"COM{i}" for i in range(1,10)} | {f"LPT{i}" for i in range(1,10)}
DB_LOCK = threading.Lock()
INDEX_LOCK = threading.Lock()
THUMB_SEM = threading.Semaphore(1)
UPLOAD_SEM = threading.Semaphore(3)
_index = {"at": 0.0, "items": [], "folders": [], "total": 0}

def ensure_dirs():
    for p in [ROOT, DATA, CACHE, RECYCLE, DATA / "tmp"]:
        p.mkdir(parents=True, exist_ok=True)
    for c in CATEGORIES:
        (ROOT / c).mkdir(parents=True, exist_ok=True)

def db():
    con = sqlite3.connect(DATA / "library.db", timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA journal_mode=WAL")
    except sqlite3.OperationalError:
        pass
    con.execute("CREATE TABLE IF NOT EXISTS users(username TEXT PRIMARY KEY, role TEXT, pw TEXT, created INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, username TEXT, csrf TEXT, expires INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS attempts(ip TEXT, username TEXT, ts INTEGER, ok INTEGER)")
    return con

def pw_hash(password):
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240000)
    return "pbkdf2$240000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(dk).decode()

def pw_check(password, stored):
    try:
        _, rounds, salt, dk = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", password.encode(), base64.b64decode(salt), int(rounds))
        return hmac.compare_digest(got, base64.b64decode(dk))
    except Exception:
        return False

def audit(event, **kw):
    try:
        rec = {"ts": int(time.time()), "event": event, **kw}
        with open(DATA / "audit.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    try:
        with open(DATA / "server.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass
    print(line, flush=True)

def is_trusted_setup_ip(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_loopback or a in ipaddress.ip_network("<TAILSCALE_IP>/10")
    except Exception:
        return False

def clean_name(name, folder=False):
    name = urllib.parse.unquote(name or "")
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "_", name).strip().strip(".").strip()
    if not name or name in (".", ".."):
        raise ValueError("文件名无效")
    stem = name.split(".")[0].upper()
    if stem in RESERVED:
        name = "_" + name
    if len(name) > 180:
        p = Path(name)
        suffix = p.suffix if not folder else ""
        name = p.stem[:180-len(suffix)] + suffix
    return name

def safe_rel(rel, must_exist=False):
    rel = urllib.parse.unquote(rel or "").replace("\\", "/").strip("/")
    if not rel:
        return ROOT
    parts = []
    for part in rel.split("/"):
        if part in ("", ".", ".."):
            raise ValueError("路径无效")
        if ":" in part:
            raise ValueError("路径无效")
        parts.append(clean_name(part, folder=True) if "." not in part else part.strip().strip("."))
        if parts[-1] != part:
            # 文件名含非法字符时拒绝，避免映射到别的文件
            raise ValueError("路径无效")
    target = (ROOT.joinpath(*parts)).resolve()
    root = ROOT.resolve()
    if target != root and root not in target.parents:
        raise ValueError("路径越界")
    # 拒绝 junction/symlink 借道
    cur = ROOT
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError("不允许链接路径")
        try:
            if os.name == "nt" and cur.exists() and cur.lstat().st_file_attributes & 0x400:
                raise ValueError("不允许链接路径")
        except AttributeError:
            pass
    if must_exist and not target.exists():
        raise FileNotFoundError("文件不存在")
    return target

def rel_posix(path):
    return path.resolve().relative_to(ROOT.resolve()).as_posix()

def sniff_ok(ext, head):
    if ext in (".jpg", ".jpeg"):
        return head[:3] == b"\xff\xd8\xff"
    if ext == ".png":
        return head[:8] == b"\x89PNG\r\n\x1a\n"
    if ext == ".gif":
        return head[:6] in (b"GIF87a", b"GIF89a")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext == ".bmp":
        return head[:2] == b"BM"
    if ext == ".avi":
        return head[:4] == b"RIFF" and head[8:12] == b"AVI "
    if ext in (".webm", ".mkv"):
        return head[:4] == b"\x1a\x45\xdf\xa3"
    if ext in (".mp4", ".mov", ".m4v", ".heic", ".heif", ".avif"):
        return len(head) >= 12 and head[4:8] == b"ftyp"
    return False

def scan_index(force=False):
    now = time.time()
    with INDEX_LOCK:
        if not force and now - _index["at"] < 8:
            return _index
        items, folders, total = [], [], 0
        root = ROOT.resolve()
        for dirpath, dirnames, filenames in os.walk(root):
            d = Path(dirpath)
            # 不跟随链接目录，隐藏目录不展示
            dirnames[:] = [x for x in dirnames if not x.startswith(".") and not (d / x).is_symlink()]
            rel_dir = d.relative_to(root).as_posix() if d != root else ""
            if rel_dir and len(rel_dir.split("/")) <= 4:
                folders.append(rel_dir)
            for fn in filenames:
                p = d / fn
                ext = p.suffix.lower()
                if ext not in MEDIA_EXT or p.is_symlink():
                    continue
                try:
                    st = p.stat()
                except OSError:
                    continue
                rel = p.relative_to(root).as_posix()
                total += st.st_size
                items.append({"path": rel, "name": fn, "folder": rel_dir,
                              "type": "image" if ext in IMAGE_EXT else "video",
                              "ext": ext, "size": st.st_size, "mtime": int(st.st_mtime)})
        items.sort(key=lambda x: x["mtime"], reverse=True)
        _index.update({"at": now, "items": items, "folders": sorted(set(folders)), "total": total})
        return _index

def find_ffmpeg():
    p = os.environ.get("MEDIA_FFMPEG") or shutil.which("ffmpeg")
    if p:
        return p
    for cand in [r"C:\tools\ffmpeg\ffmpeg-9.1-essentials_build\bin\ffmpeg.exe",
                 r"C:\tools\ffmpeg\bin\ffmpeg.exe", r"C:\tools\ffmpeg\ffmpeg.exe"]:
        if Path(cand).exists():
            return cand
    return None

def make_thumb(src, rel):
    st = src.stat()
    key = hashlib.sha256(f"{rel}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    out = CACHE / (key + ".jpg")
    if out.exists() and out.stat().st_size > 0:
        return out
    ff = find_ffmpeg()
    if not ff:
        return None
    tmp = CACHE / (key + ".tmp.jpg")
    ext = src.suffix.lower()
    with THUMB_SEM:
        if out.exists():
            return out
        if ext in VIDEO_EXT:
            cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", "1", "-i", str(src),
                   "-frames:v", "1", "-vf", "scale='min(640,iw)':-1", "-q:v", "4", "-y", str(tmp)]
        else:
            cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(src),
                   "-frames:v", "1", "-vf", "scale='min(640,iw)':-1", "-q:v", "4", "-y", str(tmp)]
        try:
            r = subprocess.run(cmd, timeout=25, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                os.replace(tmp, out)
                return out
        except Exception:
            pass
        finally:
            try: tmp.unlink(missing_ok=True)
            except Exception: pass
    return None


def color_stats(src):
    """用 ffmpeg 把画面缩到 48x48 读 PPM，算颜色占比。失败返回 None。"""
    ff = find_ffmpeg()
    if not ff:
        return None
    ext = src.suffix.lower()
    cmd = [ff, "-nostdin", "-hide_banner", "-loglevel", "error"]
    if ext in VIDEO_EXT:
        cmd += ["-ss", "1"]
    cmd += ["-i", str(src), "-frames:v", "1", "-vf", "scale=48:48", "-f", "image2pipe", "-vcodec", "ppm", "-"]
    try:
        r = subprocess.run(cmd, timeout=25, capture_output=True)
        data = r.stdout
        # PPM 头: P6 <w> <h> <max>\n
        parts = data.split(b"\n", 3)
        if len(parts) < 4 or not parts[0].startswith(b"P6"):
            return None
        pix = parts[3]
        n = len(pix) // 3
        if n < 100:
            return None
        green = white = skin = colorful = brown = dark = 0
        for i in range(n):
            r_, g_, b_ = pix[i*3], pix[i*3+1], pix[i*3+2]
            mx, mn = max(r_, g_, b_), min(r_, g_, b_)
            if g_ > r_ + 18 and g_ > b_ + 12 and g_ > 60:
                green += 1
            if r_ > 225 and g_ > 225 and b_ > 215:
                white += 1
            if r_ > 140 and r_ > g_ + 18 and g_ > b_ + 8 and r_ - b_ > 45 and mx < 250:
                skin += 1
            if mx - mn > 85 and mx > 110:
                colorful += 1
            if r_ > g_ > b_ and 70 < r_ < 205 and r_ - b_ > 35:
                brown += 1
            if mx < 62:
                dark += 1
        return {"green": green/n, "white": white/n, "skin": skin/n,
                "colorful": colorful/n, "brown": brown/n, "dark": dark/n}
    except Exception:
        return None

def classify(src, filename):
    name = filename.lower()
    for cat, words in CAT_KEYWORDS:
        if any(w in name for w in words):
            return cat, "文件名"
    st = color_stats(src)
    if not st:
        return "其他素材", "默认"
    if st["white"] > 0.52:
        return "产品图", "画面白底"
    if st["green"] > 0.26:
        return "绿植盆栽", "画面绿色为主"
    if st["skin"] > 0.16:
        return "人物出镜", "画面肤色占比高"
    if st["colorful"] > 0.20:
        return "鲜花", "画面色彩鲜艳"
    if st["brown"] > 0.24:
        return "虫草滋补", "画面金棕色为主"
    if st["dark"] > 0.42:
        return "直播场景", "画面偏暗场景"
    return "其他素材", "画面未命中"

def find_font():
    for cand in [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
                 "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"]:
        if Path(cand).exists():
            return cand
    return None

def handcard_path(src, category):
    return ROOT / "手卡库" / category / (src.stem + "-手卡.jpg")

def make_handcard(src, category):
    """生成 1080x1440 手卡图：标题+分类+主图+卖点+价格位+胖熊猫。"""
    ff = find_ffmpeg()
    font = find_font()
    if not ff or not font:
        return None
    out = handcard_path(src, category)
    out.parent.mkdir(parents=True, exist_ok=True)
    title = re.sub(r"[-_]+", " ", src.stem).strip()
    title = re.sub(r"\s*\(\d+\)\s*$", "", title)[:22] or "精选好物"
    points = CAT_POINTS.get(category, CAT_POINTS["其他素材"])
    tmpdir = DATA / "tmp" / ("hc" + secrets.token_hex(6))
    tmpdir.mkdir(parents=True, exist_ok=True)
    try:
        texts = {"title": title, "cat": "· " + category + " ·", "price": "直播价 ￥____",
                 "p1": "✓ " + points[0], "p2": "✓ " + points[1], "p3": "✓ " + points[2],
                 "foot": "素材库"}
        for k, v in texts.items():
            (tmpdir / (k + ".txt")).write_text(v, encoding="utf-8")
        font_esc = font.replace("\\", "/").replace(":", "\\:")
        def dt(key, size, color, x, y):
            tf = str(tmpdir / (key + ".txt")).replace("\\", "/").replace(":", "\\:")
            return (f"drawtext=fontfile='{font_esc}':textfile='{tf}':fontsize={size}:"
                    f"fontcolor={color}:x={x}:y={y}")
        panda = BASE / "app" / "panda.jpg"
        ext = src.suffix.lower()
        inputs = [ff, "-nostdin", "-hide_banner", "-loglevel", "error",
                  "-f", "lavfi", "-i", "color=c=0xFFF6E5:s=1080x1440"]
        if ext in VIDEO_EXT:
            inputs += ["-ss", "1"]
        inputs += ["-i", str(src)]
        fc = ("[1:v]scale=960:720:force_original_aspect_ratio=increase,crop=960:720[img];"
              "[0:v][img]overlay=60:300[bg];"
              "[bg]drawbox=x=48:y=288:w=984:h=744:color=0xFF8A00:t=6,"
              + dt("cat", 40, "0xB26A00", "(w-text_w)/2", "70") + ","
              + dt("title", 72, "0x2B2118", "(w-text_w)/2", "140") + ","
              + dt("p1", 44, "0x4A3A28", "90", "1080") + ","
              + dt("p2", 44, "0x4A3A28", "90", "1150") + ","
              + dt("p3", 44, "0x4A3A28", "90", "1220") + ","
              + dt("price", 58, "0xE65100", "90", "1300") + ","
              + dt("foot", 32, "0x8A7358", "(w-text_w)/2", "1390"))
        if panda.exists():
            inputs += ["-i", str(panda)]
            fc += "[card];[2:v]scale=190:190[panda];[card][panda]overlay=845:1180"
        cmd = inputs + ["-filter_complex", fc, "-frames:v", "1", "-q:v", "3", "-y", str(out)]
        with THUMB_SEM:
            r = subprocess.run(cmd, timeout=40, capture_output=True)
        if r.returncode == 0 and out.exists() and out.stat().st_size > 0:
            return out
        log(f"handcard fail {src.name}: {r.stderr.decode(errors='ignore')[:300]}")
        return None
    except Exception as e:
        log(f"handcard error {src.name}: {e!r}")
        return None
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

def auto_place_and_card(dest, filename):
    """上传后自动分类落位 + 生成手卡。返回 (dest, category, handcard_rel)。"""
    category, why = classify(dest, filename)
    base = "图库" if dest.suffix.lower() in IMAGE_EXT else "视频库"
    target_dir = ROOT / base / "自动分类" / category
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / dest.name
    if target.resolve() != dest.resolve():
        if target.exists():
            stem, suffix = target.stem, target.suffix
            for i in range(1, 10000):
                cand = target_dir / f"{stem} ({i}){suffix}"
                if not cand.exists():
                    target = cand
                    break
        os.replace(dest, target)
        dest = target
    card = None  # 手卡不自动生成，老何选了才套
    return dest, category, why, (rel_posix(card) if card else None)


_GEO_LOCK = threading.Lock()
_GEO_SEARCHER = None
_GEO_FAILED = False

def _geo_searcher():
    global _GEO_SEARCHER, _GEO_FAILED
    if _GEO_SEARCHER is not None or _GEO_FAILED:
        return _GEO_SEARCHER
    with _GEO_LOCK:
        if _GEO_SEARCHER is not None or _GEO_FAILED:
            return _GEO_SEARCHER
        try:
            import sys as _sys
            app_dir = str(BASE / "app")
            if app_dir not in _sys.path:
                _sys.path.insert(0, app_dir)
            import ip2region_searcher as _s
            import ip2region_util as _u
            buff = (BASE / "app" / "ip2region_v4.xdb").read_bytes()
            v4 = _s.new_with_buffer(_u.version_from_name("IPv4"), buff)
            v6 = None
            v6_path = BASE / "app" / "ip2region_v6.xdb"
            if v6_path.is_file():
                v6 = _s.new_with_buffer(_u.version_from_name("IPv6"), v6_path.read_bytes())
            _GEO_SEARCHER = (v4, v6)
        except Exception as e:
            _GEO_FAILED = True
            log(f"geo xdb load failed, public entry closed: {e!r}")
    return _GEO_SEARCHER

def public_geo_ok(headers):
    """公网入口围栏：带 X-Forwarded-For 的公网来源只许本地区；内网直连不带此头，放行。"""
    xff = headers.get("CF-Connecting-IP") or headers.get("X-Real-IP") or headers.get("X-Forwarded-For") or ""
    if not xff:
        return True
    ip = xff.split(",")[0].strip()
    try:
        a = ipaddress.ip_address(ip)
    except Exception:
        return False
    if a.is_loopback or a.is_private or a in ipaddress.ip_network("<TAILSCALE_IP>/10"):
        return True
    searchers = _geo_searcher()
    if searchers is None:
        return False
    searcher = searchers[1] if a.version == 6 else searchers[0]
    if searcher is None:
        return False
    try:
        with _GEO_LOCK:
            region = searcher.search(ip) or ""
    except Exception:
        return False
    parts = region.split("|")
    province = parts[1].strip() if len(parts) > 1 else ""
    return province in ("本地区省", "本地区")

HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>图库视频库</title><link rel="icon" href="panda.jpg"><link rel="stylesheet" href="app.css?v=261"></head>
<body>
<div id="auth" class="auth hidden"><div class="auth-card">
<div class="logo"><img src="panda.jpg" alt="胖熊猫"></div><h1 id="authTitle">图库视频库</h1><p id="authTip">内网专用，登录后上传和查看。</p>
<label>账号</label><select id="username"><option value="staff">梦境同学 staff</option><option value="admin">管理员 admin</option></select>
<label id="pwLabel">密码</label><input id="password" type="password" autocomplete="current-password">
<div id="setupBox" class="hidden"><label>员工密码（至少8位）</label><input id="staffPassword" type="password" autocomplete="new-password">
<p class="hint">首次设置：上面填管理员密码（至少8位），这里填员工密码。两个不要相同。</p></div>
<button id="authBtn" class="primary big">登录</button><p id="authErr" class="err"></p></div></div>

<div id="app" class="hidden">
<header><div class="brand"><img src="panda.jpg" alt="">图库视频库</div>
<div class="head-actions"><span id="who"></span><button id="accountBtn">改密码</button><button id="logoutBtn">退出</button></div></header>
<main>
<aside>
<button class="nav active" data-folder="">全部素材</button>
<button class="nav" data-folder="图库">🖼 图库</button>
<button class="nav" data-folder="视频库">🎬 视频库</button>
<button class="nav" data-folder="上传收件箱">📥 上传收件箱</button>
<button class="nav" data-folder="手卡库">🪧 手卡库</button>
<div class="side-title">文件夹</div><div id="folderList"></div>
<button id="mkdirBtn" class="ghost">＋ 新建文件夹</button><button id="folderManageBtn" class="ghost">🗂 文件夹管理</button><button id="recycleBtn" class="ghost hidden">♻️ 回收站（管理员）</button>
<div class="side-note">只支持图片和视频。<br>梦境同学可上传、查看、下载，文件夹自己建、移动、删除。</div>
</aside>
<section>
<div class="hero"><div class="hero-text"><div class="hero-kicker">梦境鲜花供应链</div>
<h1>图库视频库</h1><p>鲜花 · 绿植 · 虫草 · 航拍，素材都在这里，自己上传、自己整理。</p></div></div>
<div class="toolbar">
<input id="search" placeholder="搜索文件名…">
<select id="typeSel"><option value="">图片+视频</option><option value="image">只看图片</option><option value="video">只看视频</option></select>
<span id="count"></span>
<button id="selAllBtn">全选本页</button><button id="selNoneBtn">取消选择</button>
<span id="selCount"></span>
<button id="batchHandcardBtn" class="hidden">批量生成手卡</button><button id="batchMoveBtn" class="primary hidden">批量移动</button>
<button id="batchDeleteBtn" class="danger hidden">批量删除</button></div>
<div id="drop" class="drop">
<div class="drop-title">把图片 / 视频拖到这里上传</div>
<div class="drop-sub">也可以点按钮选文件或整个文件夹，图视频混着传自动分开、自动查重。手卡勾选后点「批量生成手卡」。单文件最大 8GB，不覆盖同名文件。</div>
<div class="upload-row"><label>上传到</label><select id="uploadFolder"></select>
<button id="pickBtn" class="primary">选择文件上传</button>
<button id="pickFolderBtn">📁 选择文件夹上传</button>
<input id="fileInput" type="file" multiple accept="image/*,video/*" hidden>
<input id="folderInput" type="file" webkitdirectory hidden></div>
<div id="uploads"></div></div>
<div id="grid" class="grid"></div>
<div id="empty" class="empty hidden"><img src="empty.webp" alt=""><div>这里还没有素材，拖图片或视频进来就行。</div></div>
<button id="moreBtn" class="ghost hidden">加载更多</button>
</section></main></div>

<div id="preview" class="modal hidden"><div class="modal-card">
<div class="modal-head"><span id="previewName"></span><button id="closePreview">✕</button></div>
<div id="previewBody"></div>
<div class="modal-actions"><a id="downloadBtn" class="btn primary" href="#">下载原文件</a>
<button id="handcardBtn">🪧 生成手卡</button><a id="handcardView" class="btn hidden" href="#" target="_blank">查看手卡</a>
<button id="moveBtn">移动</button><button id="renameBtn">改名</button><button id="deleteBtn" class="danger">删除</button></div>
</div></div>

<div id="recycleModal" class="modal hidden"><div class="modal-card">
<div class="modal-head"><span>回收站 · 隐形备份</span><button id="closeRecycle">✕</button></div>
<p class="hint">梦境同学删除的文件都在这里，只有管理员看得见。可以恢复到原位置，或彻底删除。</p>
<div id="recycleList" style="display:flex;flex-direction:column;gap:6px;max-height:60vh;overflow:auto"></div>
</div></div>
<div id="folderManage" class="modal hidden"><div class="modal-card">
<div class="modal-head"><span>文件夹管理</span><button id="closeManage">✕</button></div>
<p class="hint">梦境同学自己建、移动、改名、删除文件夹。删除进回收站。</p>
<div id="manageList" style="display:flex;flex-direction:column;gap:6px;max-height:60vh;overflow:auto"></div>
</div></div>
<div id="folderPicker" class="modal hidden"><div class="modal-card small">
<div class="modal-head"><span id="pickerTitle">选择文件夹</span><button id="closePicker">✕</button></div>
<div id="pickerList" style="display:flex;flex-direction:column;gap:6px;max-height:55vh;overflow:auto"></div>
</div></div>
<div id="account" class="modal hidden"><div class="modal-card small">
<div class="modal-head"><span>账号密码</span><button id="closeAccount">✕</button></div>
<label>我的新密码</label><input id="myNewPw" type="password" autocomplete="new-password">
<button id="changeMyPw" class="primary big">修改我的密码</button>
<div id="adminReset" class="hidden"><hr><label>重置梦境同学 staff 密码</label>
<input id="staffNewPw" type="password" autocomplete="new-password">
<button id="resetStaffPw" class="big">重置员工密码</button></div>
<p id="accountMsg" class="hint"></p></div></div>
<script src="app.js?v=261"></script></body></html>"""

CSS = """
*{box-sizing:border-box}
:root{--ink:#1c1917;--muted:#78716c;--line:#e7e2da;--bg:#faf9f6;--panel:#fff;--accent:#c2410c;--accent-soft:#fff3ec;--radius:16px}
body{margin:0;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased}
.hidden{display:none!important}
button,.btn{border:1px solid var(--line);background:var(--panel);border-radius:999px;padding:8px 16px;cursor:pointer;font-size:14px;color:var(--ink);text-decoration:none;transition:all .15s}
button:hover{border-color:#d6cec2;background:#fdfcf9}
.primary{background:var(--ink);color:#fff;border-color:var(--ink);font-weight:600}
.primary:hover{background:#292524;border-color:#292524}
.big{width:100%;padding:13px;margin-top:16px;font-size:15px}
.danger{background:#b91c1c;color:#fff;border-color:#b91c1c}
.danger:hover{background:#991b1b;border-color:#991b1b}
.ghost{background:transparent}
input,select{width:100%;padding:11px 14px;border:1px solid var(--line);border-radius:12px;background:#fff;font-size:15px;color:var(--ink);outline:none}
input:focus,select:focus{border-color:#a8a29e}
label{display:block;margin:16px 0 7px;font-weight:600;font-size:14px}
.err{color:#b91c1c;min-height:20px}.hint{color:var(--muted);font-size:13px;line-height:1.7}
.auth{min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;background:linear-gradient(rgba(250,249,246,.55),rgba(250,249,246,.88)),url(hero.webp) center/cover no-repeat}
.auth-card{background:#fff;width:min(400px,100%);padding:40px 36px;border-radius:24px;border:1px solid var(--line);box-shadow:0 24px 60px rgba(28,25,23,.08)}
.logo{text-align:center}.logo img{width:150px;height:150px;object-fit:contain}
.brand{display:flex;align-items:center;gap:12px}.brand img{width:40px;height:40px;object-fit:contain}
.auth-card h1{text-align:center;margin:10px 0 4px;font-size:24px;letter-spacing:.02em}
.auth-card p{text-align:center;color:var(--muted);margin:0 0 8px}
header{height:64px;background:rgba(255,255,255,.86);backdrop-filter:blur(14px);border-bottom:1px solid var(--line);display:flex;align-items:center;justify-content:space-between;padding:0 24px;position:sticky;top:0;z-index:5}
.brand{font-size:18px;font-weight:700;letter-spacing:.02em}
.head-actions{display:flex;gap:8px;align-items:center;color:var(--muted);font-size:14px}
main{display:grid;grid-template-columns:248px 1fr;min-height:calc(100vh - 64px)}
aside{background:transparent;border-right:1px solid var(--line);padding:22px 16px;display:flex;flex-direction:column;gap:4px}
.nav{text-align:left;border:0;background:transparent;padding:10px 12px;border-radius:10px;font-size:15px;width:100%}
.nav:hover{background:#f1ede6}
.nav.active{background:var(--ink);color:#fff;font-weight:600}
.side-title{margin:22px 12px 8px;color:var(--muted);font-size:12px;letter-spacing:.14em}
.side-note{margin-top:auto;color:var(--muted);font-size:12.5px;line-height:1.8;padding:0 12px}
section{padding:28px 32px 48px;max-width:1560px;width:100%;margin:0 auto}
.toolbar{display:flex;gap:10px;align-items:center;margin-bottom:20px;flex-wrap:wrap}
.toolbar input{flex:1;min-width:200px;border-radius:999px;padding:11px 18px}
.toolbar select{width:150px;border-radius:999px}
#count{color:var(--muted);font-size:14px}
.drop{border:1.5px dashed #d8cfc0;background:#fff;border-radius:20px;padding:30px 24px;text-align:center;margin-bottom:28px;transition:all .15s}
.drop.drag{border-color:var(--accent);background:var(--accent-soft)}
.drop-title{font-size:19px;font-weight:700;letter-spacing:.01em}
.drop-sub{color:var(--muted);margin:8px 0 18px;font-size:14px}
.upload-row{display:flex;gap:10px;align-items:center;justify-content:center;flex-wrap:wrap}
.upload-row label{margin:0}.upload-row select{width:220px}
.upload-item{text-align:left;background:#fff;border:1px solid var(--line);border-radius:12px;padding:11px 14px;margin-top:10px;font-size:14px}
.bar{height:6px;background:#f0ebe3;border-radius:99px;overflow:hidden;margin-top:8px}
.bar i{display:block;height:100%;background:var(--accent);width:0;transition:width .2s}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:20px}
.card{background:#fff;border:1px solid var(--line);border-radius:var(--radius);overflow:hidden;cursor:pointer;transition:transform .15s,box-shadow .15s}
.card:hover{transform:translateY(-3px);box-shadow:0 14px 34px rgba(28,25,23,.10)}
.thumb{height:168px;background:#f3efe8;display:flex;align-items:center;justify-content:center;position:relative;overflow:hidden}
.thumb img{width:100%;height:100%;object-fit:cover}
.badge{position:absolute;left:10px;top:10px;background:rgba(28,25,23,.68);backdrop-filter:blur(6px);color:#fff;padding:3px 10px;border-radius:99px;font-size:11.5px;letter-spacing:.06em}
.meta{padding:13px 15px 15px}
.name{font-weight:600;font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.sub{color:var(--muted);font-size:12px;margin-top:5px;line-height:1.55}
.hero{border-radius:22px;overflow:hidden;margin-bottom:24px;background:url(hero.webp) center/cover no-repeat;min-height:210px;display:flex;align-items:center;border:1px solid var(--line)}
.hero-text{padding:34px 40px;max-width:520px}
.hero-kicker{color:var(--accent);font-size:12.5px;font-weight:700;letter-spacing:.22em;margin-bottom:10px}
.hero h1{margin:0 0 10px;font-size:34px;letter-spacing:.02em}
.hero p{margin:0;color:var(--muted);font-size:14.5px;line-height:1.7}
.empty{text-align:center;color:var(--muted);padding:46px 10px}
.empty img{width:min(300px,70vw);border-radius:20px;margin-bottom:16px}#moreBtn{display:block;margin:26px auto}
.modal{position:fixed;inset:0;background:rgba(28,25,23,.62);backdrop-filter:blur(6px);z-index:20;display:flex;align-items:center;justify-content:center;padding:20px}
.modal-card{background:#fff;border-radius:22px;width:min(980px,100%);max-height:94vh;overflow:auto;padding:24px;box-shadow:0 30px 80px rgba(0,0,0,.28)}
.modal-card.small{width:min(460px,100%)}
.modal-head{display:flex;justify-content:space-between;align-items:center;font-weight:700;font-size:17px;margin-bottom:16px;gap:12px}
#previewBody{text-align:center;background:#111;border-radius:16px;overflow:hidden}
#previewBody img,#previewBody video{max-width:100%;max-height:72vh;display:block;margin:auto}
.modal-actions{display:flex;gap:10px;margin-top:18px;flex-wrap:wrap}
@media(max-width:760px){main{grid-template-columns:1fr}aside{flex-direction:row;flex-wrap:wrap;border-right:0;border-bottom:1px solid var(--line);padding:14px}
.side-title,.side-note{display:none}section{padding:20px 16px 40px}
.grid{grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:14px}.thumb{height:118px}
header{padding:0 14px}.brand{font-size:16px}}
"""

JS = r"""
let me=null,csrf='',folder='',offset=0,total=0,current=null,setupNeeded=false,trustedSetup=false;
const $=id=>document.getElementById(id);
async function api(path,opt={}){opt.headers=Object.assign({'X-CSRF':csrf},opt.headers||{});
 if(opt.json){opt.method=opt.method||'POST';opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(opt.json);delete opt.json}
 const r=await fetch(path,opt);let d={};try{d=await r.json()}catch(e){}
 if(!r.ok||d.code!==200)throw new Error(d.message||('请求失败 '+r.status));return d.data}
function fmtSize(n){if(n<1024)return n+' B';if(n<1048576)return (n/1024).toFixed(1)+' KB';
 if(n<1073741824)return (n/1048576).toFixed(1)+' MB';return (n/1073741824).toFixed(2)+' GB'}
function fmtDate(t){return new Date(t*1000).toLocaleString('zh-CN',{hour12:false})}
async function boot(){const s=await api('api/status');setupNeeded=s.setup_needed;trustedSetup=s.trusted_setup;
 try{me=await api('api/me');csrf=me.csrf;showApp()}catch(e){showAuth()}}
function showAuth(){$('app').classList.add('hidden');$('auth').classList.remove('hidden');
 if(setupNeeded){$('authTitle').textContent='首次设置账号';
  if(trustedSetup){$('setupBox').classList.remove('hidden');$('username').value='admin';$('username').disabled=true;
   $('pwLabel').textContent='管理员密码（至少8位）';$('authBtn').textContent='设置并进入';
   $('authTip').textContent='只允许在这台 Windows 或你的 Tailscale 设备上首次设置，员工内网不能抢先设置。'}
  else{$('authBtn').disabled=true;$('authTip').textContent='还没设置账号。请在 Windows 身体桌面打开“图库账号设置”，或用你的 Tailscale 设备打开本页设置。'}}}
async function showApp(){$('auth').classList.add('hidden');$('app').classList.remove('hidden');
 $('who').textContent=(me.role==='admin'?'管理员 ':'员工 ')+me.username;$('recycleBtn').classList.toggle('hidden',me.role!=='admin');await loadFolders();await load(true)}
$('authBtn').onclick=async()=>{try{$('authErr').textContent='';
 if(setupNeeded){await api('api/setup',{json:{admin_password:$('password').value,staff_password:$('staffPassword').value}})}
 const d=await api('api/login',{json:{username:$('username').value,password:$('password').value}});
 me=d;csrf=d.csrf;setupNeeded=false;showApp()}catch(e){$('authErr').textContent=e.message}};
$('password').addEventListener('keydown',e=>{if(e.key==='Enter')$('authBtn').click()});
$('logoutBtn').onclick=async()=>{await api('api/logout',{json:{}});location.reload()};
async function loadFolders(){const d=await api('api/folders');const list=$('folderList');list.innerHTML='';
 const sel=$('uploadFolder');sel.innerHTML='';
 const all=['图库','视频库','上传收件箱','手卡库',...d.folders.filter(f=>!['图库','视频库','上传收件箱','手卡库'].includes(f))];
 [...new Set(all)].forEach(f=>{const o=document.createElement('option');o.value=f;o.textContent=f;sel.appendChild(o)});
 window._folders=d.folders;
 d.folders.forEach(f=>{const row=document.createElement('div');row.style.cssText='display:flex;gap:3px;align-items:center;margin:2px 0';
  const b=document.createElement('button');b.className='nav';b.style.cssText='flex:1;min-width:0;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding:7px 8px';b.title=f;b.textContent='📁 '+f.split('/').pop();row.style.paddingLeft=((f.split('/').length-1)*14)+'px';
  b.onclick=()=>setFolder(f,b);row.appendChild(b);

  list.appendChild(row)})}
function setFolder(f,btn){folder=f;document.querySelectorAll('.nav').forEach(x=>x.classList.remove('active'));
 if(btn)btn.classList.add('active');if(['图库','视频库','上传收件箱','手卡库'].includes(f))$('uploadFolder').value=f;load(true)}
document.querySelectorAll('aside>.nav').forEach(b=>b.onclick=()=>setFolder(b.dataset.folder,b));
let searchTimer;
function openManage(){const list=$('manageList');list.innerHTML='';
 const folders=[...new Set(['图库','视频库','上传收件箱','手卡库',...(window._folders||[])])];
 folders.forEach(f=>{const row=document.createElement('div');
  row.style.cssText='display:flex;gap:6px;align-items:center;padding:8px 10px;border:1px solid #f0dfc2;border-radius:12px;background:#fff';
  row.style.marginLeft=((f.split('/').length-1)*18)+'px';
  const name=document.createElement('div');name.textContent='📁 '+f;name.style.cssText='flex:1;min-width:0;font-size:15px;word-break:break-all';
  row.appendChild(name);
  const mk=(label,fn,cls)=>{const b=document.createElement('button');b.textContent=label;if(cls)b.className=cls;
   b.style.cssText='flex:none;padding:7px 12px;font-size:13px';b.onclick=fn;row.appendChild(b)};
  mk('新建子文件夹',async()=>{const n=prompt('在“'+f+'”下面新建文件夹，名称：');if(!n)return;
   try{await api('api/mkdir',{json:{folder:f,name:n}});await loadFolders();openManage()}catch(e){alert(e.message)}});
  if(!['图库','视频库','上传收件箱','手卡库'].includes(f)){
   mk('移动',()=>pickFolder('把“'+f+'”移动到',async dest=>{
    try{await api('api/move',{json:{path:f,dest_folder:dest}});await loadFolders();openManage();load(true)}catch(e){alert(e.message)}}));
   mk('改名',async()=>{const n=prompt('文件夹新名称',f.split('/').pop());if(!n)return;
    try{await api('api/rename',{json:{path:f,name:n}});await loadFolders();openManage();load(true)}catch(e){alert(e.message)}});
   mk('删除',async()=>{if(!confirm('删除文件夹“'+f+'”？里面文件一起移到回收站。'))return;
    try{await api('api/delete',{json:{path:f}});await loadFolders();openManage();load(true)}catch(e){alert(e.message)}},'danger')}
  list.appendChild(row)});
 $('folderManage').classList.remove('hidden')}
$('folderManageBtn').onclick=openManage;
async function openRecycle(){const d=await api('api/recycle');const list=$('recycleList');list.innerHTML='';
 if(!d.items.length){list.innerHTML='<p class="hint">回收站是空的。</p>'}
 d.items.forEach(it=>{const row=document.createElement('div');
  row.style.cssText='display:flex;gap:6px;align-items:center;padding:8px 10px;border:1px solid var(--line);border-radius:12px;background:#fff';
  const name=document.createElement('div');name.style.cssText='flex:1;min-width:0;font-size:14px;word-break:break-all';
  name.textContent='🗑 '+it.original_path+'（'+fmtSize(it.size)+' · '+it.deleted_date+' 删）';
  row.appendChild(name);
  const rs=document.createElement('button');rs.textContent='恢复';rs.style.cssText='flex:none;padding:7px 12px;font-size:13px';
  rs.onclick=async()=>{try{await api('api/recycle-restore',{json:{recycle_path:it.recycle_path}});openRecycle();await loadFolders();load(true)}catch(e){alert(e.message)}};
  const pg=document.createElement('button');pg.textContent='彻底删除';pg.className='danger';pg.style.cssText='flex:none;padding:7px 12px;font-size:13px';
  pg.onclick=async()=>{if(!confirm('彻底删除“'+it.name+'”？删了就找不回来了。'))return;
   try{await api('api/recycle-purge',{json:{recycle_path:it.recycle_path}});openRecycle()}catch(e){alert(e.message)}};
  row.append(rs,pg);list.appendChild(row)});
 $('recycleModal').classList.remove('hidden')}
$('recycleBtn').onclick=openRecycle;
$('closeRecycle').onclick=()=>$('recycleModal').classList.add('hidden');
$('recycleModal').onclick=e=>{if(e.target.id==='recycleModal')$('recycleModal').classList.add('hidden')};
$('closeManage').onclick=()=>$('folderManage').classList.add('hidden');
$('folderManage').onclick=e=>{if(e.target.id==='folderManage')$('folderManage').classList.add('hidden')};
function folderMenu(f){$('pickerTitle').textContent='📁 '+f;const list=$('pickerList');list.innerHTML='';
 const acts=[['移动文件夹',()=>pickFolder('把“'+f+'”移动到',async dest=>{
   try{await api('api/move',{json:{path:f,dest_folder:dest}});await loadFolders();load(true)}catch(e){alert(e.message)}})],
  ['改名',async()=>{const n=prompt('文件夹新名称',f.split('/').pop());if(!n)return;
   try{await api('api/rename',{json:{path:f,name:n}});await loadFolders();load(true)}catch(e){alert(e.message)}}],
  ['删除文件夹',async()=>{if(!confirm('删除文件夹“'+f+'”？里面文件一起移到回收站。'))return;
   try{await api('api/delete',{json:{path:f}});await loadFolders();load(true)}catch(e){alert(e.message)}}]];
 acts.forEach(([label,fn])=>{const b=document.createElement('button');b.textContent=label;
  if(label.startsWith('删除'))b.className='danger';
  b.style.cssText='text-align:left;padding:12px;font-size:15px';
  b.onclick=()=>{$('folderPicker').classList.add('hidden');fn()};list.appendChild(b)});
 $('folderPicker').classList.remove('hidden')}
function pickFolder(title,cb){$('pickerTitle').textContent=title;const list=$('pickerList');list.innerHTML='';
 const folders=[...new Set(['图库','视频库','上传收件箱','手卡库',...(window._folders||[])])];
 folders.forEach(f=>{const b=document.createElement('button');b.textContent='📁 '+f;
  b.style.cssText='text-align:left;padding:11px 12px;font-size:15px';
  b.onclick=()=>{$('folderPicker').classList.add('hidden');cb(f)};list.appendChild(b)});
 $('folderPicker').classList.remove('hidden')}
$('closePicker').onclick=()=>$('folderPicker').classList.add('hidden');
$('folderPicker').onclick=e=>{if(e.target.id==='folderPicker')$('folderPicker').classList.add('hidden')};const selected=new Set();
function updSel(){$('selCount').textContent=selected.size?('已选 '+selected.size+' 个'):'';$('batchMoveBtn').classList.toggle('hidden',!selected.size);$('batchHandcardBtn').classList.toggle('hidden',!selected.size);$('batchDeleteBtn').classList.toggle('hidden',!selected.size)}$('search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>load(true),300)};
$('typeSel').onchange=()=>load(true);$('moreBtn').onclick=()=>load(false);
async function load(reset){if(reset){offset=0;$('grid').innerHTML='';selected.clear();updSel()}
 const q=new URLSearchParams({folder,q:$('search').value,type:$('typeSel').value,offset,limit:120});
 const d=await api('api/list?'+q);total=d.total;offset+=d.items.length;
 $('count').textContent='共 '+total+' 个';$('empty').classList.toggle('hidden',total!==0);
 $('moreBtn').classList.toggle('hidden',offset>=total);
 d.items.forEach(it=>{const card=document.createElement('div');card.className='card';
  const th=document.createElement('div');th.className='thumb';
  const img=document.createElement('img');img.loading='lazy';img.alt='';img.src='thumb?path='+encodeURIComponent(it.path);
  img.onerror=()=>{img.remove();th.textContent=it.type==='video'?'🎬':'🖼';th.style.fontSize='54px'};
  const badge=document.createElement('span');badge.className='badge';badge.textContent=it.type==='video'?'视频':'图片';
  th.append(img,badge);
  const cb=document.createElement('input');cb.type='checkbox';cb.checked=selected.has(it.path);
  cb.style.cssText='position:absolute;top:6px;right:6px;width:26px;height:26px;padding:0;margin:0;appearance:auto;-webkit-appearance:checkbox;z-index:3;cursor:pointer;accent-color:#f97316;background:#fff;border-radius:6px;box-shadow:0 1px 4px rgba(0,0,0,.35)';
  cb.onclick=e=>{e.stopPropagation();cb.checked?selected.add(it.path):selected.delete(it.path);updSel()};
  th.style.position='relative';th.appendChild(cb);
  const meta=document.createElement('div');meta.className='meta';
  const name=document.createElement('div');name.className='name';name.textContent=it.name;name.title=it.name;
  const sub=document.createElement('div');sub.className='sub';sub.textContent=(it.category?it.category+' · ':'')+fmtSize(it.size)+' · '+fmtDate(it.mtime);
  meta.append(name,sub);card.append(th,meta);card.onclick=()=>preview(it);$('grid').appendChild(card)})}
function preview(it){current=it;$('previewName').textContent=it.name;$('previewBody').innerHTML='';
 const url='media?path='+encodeURIComponent(it.path);
 if(it.type==='video'){const v=document.createElement('video');v.controls=true;v.playsInline=true;v.src=url;$('previewBody').appendChild(v)}
 else{const img=document.createElement('img');img.src=url;img.onerror=()=>{img.src='thumb?path='+encodeURIComponent(it.path)};$('previewBody').appendChild(img)}
 $('downloadBtn').href='download?path='+encodeURIComponent(it.path);
 const hv=$('handcardView');if(it.handcard){hv.href='media?path='+encodeURIComponent(it.handcard);hv.classList.remove('hidden')}else hv.classList.add('hidden');
 $('preview').classList.remove('hidden')}
$('closePreview').onclick=()=>{$('previewBody').innerHTML='';$('preview').classList.add('hidden')};
$('preview').onclick=e=>{if(e.target.id==='preview')$('closePreview').click()};
$('handcardBtn').onclick=async()=>{try{$('handcardBtn').textContent='生成中…';
 const d=await api('api/handcard',{json:{path:current.path}});
 const hv=$('handcardView');hv.href='media?path='+encodeURIComponent(d.handcard);hv.classList.remove('hidden');
 $('handcardBtn').textContent='🪧 重新生成手卡';window.open(hv.href,'_blank')}catch(e){alert(e.message);$('handcardBtn').textContent='🪧 生成手卡'}};
$('deleteBtn').onclick=async()=>{if(!confirm('删除后会移到回收站，确定删除？'))return;
 await api('api/delete',{json:{path:current.path}});$('closePreview').click();await loadFolders();load(true)};
$('renameBtn').onclick=async()=>{const n=prompt('新文件名',current.name);if(!n)return;
 await api('api/rename',{json:{path:current.path,name:n}});$('closePreview').click();load(true)};
$('moveBtn').onclick=()=>{pickFolder('把这个文件移动到',async dest=>{
 try{await api('api/move',{json:{path:current.path,dest_folder:dest}});$('closePreview').click();await loadFolders();load(true)}catch(e){alert(e.message)}})};
$('selAllBtn').onclick=()=>{document.querySelectorAll('#grid .card input[type=checkbox]').forEach(cb=>{if(!cb.checked)cb.click()})};
$('selNoneBtn').onclick=()=>{selected.clear();document.querySelectorAll('#grid .card input[type=checkbox]').forEach(cb=>cb.checked=false);updSel()};
$('batchHandcardBtn').onclick=async()=>{if(!selected.size)return;
 let ok=0,fail=0;const btn=$('batchHandcardBtn');btn.disabled=true;
 for(const path of [...selected]){btn.textContent='生成手卡 '+ok+'/'+selected.size;
  try{await api('api/handcard',{json:{path}});ok++}catch(e){fail++}}
 btn.disabled=false;btn.textContent='批量生成手卡';
 alert('手卡生成完成：成功 '+ok+' 张'+(fail?('，失败 '+fail+' 张'):'')+'，在手卡库里');
 await loadFolders();load(true)};
$('batchDeleteBtn').onclick=async()=>{if(!selected.size)return;
 if(!confirm('删除选中的 '+selected.size+' 个文件？会移到回收站。'))return;
 let ok=0,fail=0;for(const path of [...selected]){try{await api('api/delete',{json:{path}});ok++}catch(e){fail++}}
 alert('批量删除完成：成功 '+ok+' 个'+(fail?('，失败 '+fail+' 个'):''));
 await loadFolders();load(true)};
$('batchMoveBtn').onclick=()=>{if(!selected.size)return;
 pickFolder('把选中的 '+selected.size+' 个文件移动到',async dest=>{
  let ok=0,fail=0,err='';
  for(const path of [...selected]){try{await api('api/move',{json:{path,dest_folder:dest}});ok++}catch(e){fail++;err=e.message}}
  alert('批量移动完成：成功 '+ok+' 个'+(fail?('，失败 '+fail+' 个（'+err+'）'):''));
  await loadFolders();load(true)})};
$('mkdirBtn').onclick=async()=>{const base=folder||'上传收件箱';const n=prompt('在“'+base+'”下面新建文件夹，名称：');if(!n)return;
 await api('api/mkdir',{json:{folder:base,name:n}});await loadFolders();load(true)};
$('pickBtn').onclick=()=>$('fileInput').click();
$('fileInput').onchange=e=>{uploadFiles([...e.target.files]);e.target.value=''};
$('pickFolderBtn').onclick=()=>$('folderInput').click();
$('folderInput').onchange=e=>{uploadFiles([...e.target.files]);e.target.value=''};
const drop=$('drop');['dragenter','dragover'].forEach(ev=>drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.add('drag')}));
['dragleave','drop'].forEach(ev=>drop.addEventListener(ev,e=>{e.preventDefault();drop.classList.remove('drag')}));
drop.addEventListener('drop',async e=>{
 const items=[...(e.dataTransfer.items||[])];
 const entries=items.map(i=>i.webkitGetAsEntry&&i.webkitGetAsEntry()).filter(Boolean);
 if(!entries.length){uploadFiles([...e.dataTransfer.files]);return}
 const files=[];
 async function walk(entry,path){
  if(entry.isFile){await new Promise(res=>entry.file(f=>{f._rel=path+f.name;files.push(f);res()},res))}
  else if(entry.isDirectory){const reader=entry.createReader();
   let batch;do{batch=await new Promise(res=>reader.readEntries(res,()=>res([])));
    for(const child of batch)await walk(child,path+entry.name+'/')}while(batch.length)}
 }
 for(const en of entries)await walk(en,'');
 uploadFiles(files)});
const MEDIA_RE=/\.(jpg|jpeg|png|gif|webp|bmp|heic|heif|avif|mp4|mov|webm|mkv|avi|m4v)$/i;
async function uploadFiles(files){
 const media=files.filter(f=>MEDIA_RE.test(f.name));
 const skipped=files.length-media.length;
 if(skipped){const box=document.createElement('div');box.className='upload-item';
  box.textContent='⏭ 已跳过 '+skipped+' 个非图片/视频文件';$('uploads').prepend(box)}
 if(!media.length)return;let queue=[...media];
 async function worker(){while(queue.length){await uploadOne(queue.shift(),media.length)}}
 await Promise.all([worker(),worker(),worker(),worker()]);await loadFolders();load(true)}
function fileKey(file){let h=5381;const str=file.name+'|'+file.size+'|'+file.lastModified;
 for(let i=0;i<str.length;i++)h=((h<<5)+h+str.charCodeAt(i))>>>0;
 return 'up2'+h.toString(36)+file.size.toString(36)}
async function uploadOne(file,fileCount){const box=document.createElement('div');box.className='upload-item';
 const label=document.createElement('div');label.textContent='上传中：'+file.name+'（'+fmtSize(file.size)+'）';
 const bar=document.createElement('div');bar.className='bar';const fill=document.createElement('i');bar.appendChild(fill);
 box.append(label,bar);$('uploads').prepend(box);
 let target=$('uploadFolder').value;
 const rel=file._rel||file.webkitRelativePath||'';
 if(rel&&rel.includes('/')){const dir=rel.split('/').slice(0,-1).join('/');
  target=(target==='上传收件箱'?'图库':target)+'/'+dir}
 const CHUNK=4*1024*1024,total=Math.max(1,Math.ceil(file.size/CHUNK)),id=fileKey(file);
 try{
  let received=new Set();
  try{const st=await api('api/upload-status?id='+encodeURIComponent(id));received=new Set(st.received||[])}catch(e){}
  let doneBytes=0;for(const i of received)doneBytes+=Math.min(CHUNK,file.size-i*CHUNK);
  if(received.size)label.textContent='断点续传：'+file.name+'（已传 '+received.size+'/'+total+' 片）';
  fill.style.width=(doneBytes/file.size*100)+'%';
  const todo=[];for(let i=0;i<total;i++)if(!received.has(i))todo.push(i);
  let doneChunks=received.size,failed=null;
  async function chunkWorker(){
   while(todo.length&&!failed){
    const i=todo.shift();
    const blob=file.slice(i*CHUNK,Math.min(file.size,(i+1)*CHUNK));
    let ok=false,lastErr='';
    for(let attempt=0;attempt<6&&!ok;attempt++){
     try{
      await new Promise((res,rej)=>{const xhr=new XMLHttpRequest();
       xhr.open('POST','api/upload-chunk?id='+id+'&index='+i+'&total='+total);
       xhr.setRequestHeader('X-CSRF',csrf);
       xhr.onload=()=>{let d={};try{d=JSON.parse(xhr.responseText)}catch(e){}
        if(xhr.status===200&&d.code===200)res();else rej(new Error(d.message||('HTTP '+xhr.status)))};
       xhr.onerror=()=>rej(new Error('网络中断'));xhr.send(blob)});
      ok=true;
     }catch(e){lastErr=e.message;await new Promise(r=>setTimeout(r,1500*(attempt+1)))}
    }
    if(!ok){failed='第 '+(i+1)+' 片传失败：'+lastErr+'（重新选这个文件可断点续传）';return}
    doneBytes+=blob.size;doneChunks++;
    fill.style.width=(doneBytes/file.size*100)+'%';
    label.textContent='上传中：'+file.name+'（'+doneChunks+'/'+total+' 片，'+Math.round(doneBytes/file.size*100)+'%）';
   }
  }
  const CW=(fileCount>1?8:16);await Promise.all(Array.from({length:CW},()=>chunkWorker()));
  if(failed)throw new Error(failed);
  const d=await api('api/upload-finish',{json:{id:id,folder:target,filename:file.name,total:total,size:file.size}});
  if(d.missing&&d.missing.length)throw new Error('还缺 '+d.missing.length+' 片，重新选这个文件续传');
  fill.style.width='100%';
  label.textContent=d.duplicate?('⏭ 重复跳过：'+d.name+'（已存在 '+d.path+'）'):('✅ 已上传：'+d.name+' → '+d.path+(d.category?'【'+d.category+'】':''));
 }catch(e){label.textContent='❌ '+file.name+'：'+e.message}}
$('accountBtn').onclick=()=>{$('account').classList.remove('hidden');
 $('adminReset').classList.toggle('hidden',me.role!=='admin')};
$('closeAccount').onclick=()=>$('account').classList.add('hidden');
$('changeMyPw').onclick=async()=>{try{await api('api/change-password',{json:{password:$('myNewPw').value}});
 $('accountMsg').textContent='密码已修改，请重新登录。';setTimeout(()=>location.reload(),900)}catch(e){$('accountMsg').textContent=e.message}};
$('resetStaffPw').onclick=async()=>{try{await api('api/reset-staff',{json:{password:$('staffNewPw').value}});
 $('accountMsg').textContent='员工密码已重置。'}catch(e){$('accountMsg').textContent=e.message}};
boot();
"""

def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

_HASH_CACHE = {}
def cached_sha256(path):
    st = path.stat()
    key = (str(path), st.st_size, int(st.st_mtime))
    if key not in _HASH_CACHE:
        _HASH_CACHE[key] = file_sha256(path)
    return _HASH_CACHE[key]

def find_duplicate(tmp, length):
    """同大小文件逐个比哈希，命中返回已存在的相对路径。"""
    digest = file_sha256(tmp)
    idx = scan_index()
    for item in idx["items"]:
        if item["size"] != length:
            continue
        cand = ROOT / item["path"]
        try:
            if cand.exists() and cached_sha256(cand) == digest:
                return item["path"]
        except OSError:
            continue
    return None

class Handler(BaseHTTPRequestHandler):
    server_version = "MediaLibrary"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 120

    def log_message(self, fmt, *args):
        pass

    def client_ip(self):
        xff = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For") or ""
        if xff:
            return xff.split(",")[0].strip()
        return self.client_address[0]

    def send_bytes(self, code, body, ctype="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
                         "media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def ok(self, data=None, code=200, extra=None):
        self.send_bytes(code, json.dumps({"code": 200, "message": "success", "data": data}, ensure_ascii=False), extra=extra)

    def fail(self, code, message):
        self.send_bytes(code, json.dumps({"code": code, "message": message, "data": None}, ensure_ascii=False))

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > 65536:
            raise ValueError("请求无效")
        return json.loads(self.rfile.read(n).decode("utf-8"))

    def session(self):
        cookie = self.headers.get("Cookie") or ""
        m = re.search(r"(?:^|;\s*)media_session=([A-Za-z0-9_-]+)", cookie)
        if not m:
            return None
        th = hashlib.sha256(m.group(1).encode()).hexdigest()
        with DB_LOCK, db() as con:
            row = con.execute("SELECT s.csrf,s.expires,u.username,u.role FROM sessions s JOIN users u ON u.username=s.username WHERE s.token_hash=?", (th,)).fetchone()
            if not row or row["expires"] < int(time.time()):
                if row:
                    con.execute("DELETE FROM sessions WHERE token_hash=?", (th,))
                return None
            return {"username": row["username"], "role": row["role"], "csrf": row["csrf"], "token_hash": th}

    def require(self, role=None, csrf=False):
        s = self.session()
        if not s:
            self.fail(401, "请先登录")
            return None
        if role and s["role"] != role:
            self.fail(403, "没有权限")
            return None
        if csrf and not hmac.compare_digest(self.headers.get("X-CSRF") or "", s["csrf"]):
            self.fail(403, "请求校验失败，请刷新页面")
            return None
        return s

    def do_GET(self):
        if not public_geo_ok(self.headers):
            return self.fail(403, "此入口只对本地区地区开放")
        try:
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            path = u.path
            if path == "/":
                return self.send_bytes(200, HTML, "text/html; charset=utf-8", extra={"Cache-Control": "no-store"})
            if path in ("/hero.webp", "/empty.webp"):
                img = BASE / "app" / path.lstrip("/")
                if img.exists():
                    return self.send_file(img, "image/webp", inline=True)
                return self.fail(404, "not found")
            if path == "/panda.jpg":
                panda = BASE / "app" / "panda.jpg"
                if panda.exists():
                    return self.send_file(panda, "image/jpeg", inline=True)
                return self.fail(404, "not found")
            if path == "/app.css":
                return self.send_bytes(200, CSS, "text/css; charset=utf-8")
            if path == "/app.js":
                return self.send_bytes(200, JS, "application/javascript; charset=utf-8")
            if path == "/health":
                if not is_trusted_setup_ip(self.client_ip()):
                    return self.fail(403, "禁止访问")
                return self.ok({"status": "ok", "version": VERSION})
            if path == "/api/upload-status":
                s = self.require()
                if not s: return
                uid = (q.get("id") or [""])[0]
                if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", uid):
                    return self.fail(400, "upload id 不合法")
                d = DATA / "chunks" / uid
                got = []
                if d.is_dir():
                    for f in d.iterdir():
                        if f.suffix == ".part" and f.stem.isdigit():
                            got.append(int(f.stem))
                return self.ok({"received": sorted(got)})
            if path == "/api/status":
                with DB_LOCK, db() as con:
                    n = con.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]
                return self.ok({"setup_needed": n == 0, "trusted_setup": is_trusted_setup_ip(self.client_ip())})
            if path == "/api/recycle":
                s = self.require(role="admin")
                if not s: return
                items = []
                if RECYCLE.exists():
                    for f in RECYCLE.rglob("*"):
                        if f.is_file():
                            rel = f.relative_to(RECYCLE).as_posix()
                            parts = rel.split("/", 1)
                            items.append({"recycle_path": rel,
                                          "original_path": parts[1] if len(parts) > 1 else rel,
                                          "deleted_date": parts[0],
                                          "name": f.name, "size": f.stat().st_size,
                                          "mtime": int(f.stat().st_mtime)})
                items.sort(key=lambda x: x["mtime"], reverse=True)
                return self.ok({"items": items[:500], "total": len(items)})
            if path == "/api/me":
                s = self.require()
                if s:
                    return self.ok({"username": s["username"], "role": s["role"], "csrf": s["csrf"]})
                return
            if path == "/api/folders":
                if not self.require():
                    return
                idx = scan_index()
                return self.ok({"folders": idx["folders"]})
            if path == "/api/list":
                if not self.require():
                    return
                folder = (q.get("folder") or [""])[0].strip("/")
                typ = (q.get("type") or [""])[0]
                keyword = (q.get("q") or [""])[0].strip().lower()
                offset = max(0, int((q.get("offset") or ["0"])[0] or 0))
                limit = min(200, max(1, int((q.get("limit") or ["120"])[0] or 120)))
                idx = scan_index()
                items = idx["items"]
                if folder:
                    items = [x for x in items if x["folder"] == folder or x["folder"].startswith(folder + "/")]
                if typ in ("image", "video"):
                    items = [x for x in items if x["type"] == typ]
                if keyword:
                    items = [x for x in items if keyword in x["name"].lower() or keyword in x["path"].lower()]
                page = []
                for x in items[offset:offset+limit]:
                    y = dict(x)
                    parts = x["path"].split("/")
                    y["category"] = parts[2] if len(parts) >= 4 and parts[1] == "自动分类" else None
                    if y["category"]:
                        card = handcard_path(ROOT / x["path"], y["category"])
                        y["handcard"] = rel_posix(card) if card.exists() else None
                    else:
                        y["handcard"] = None
                    page.append(y)
                return self.ok({"total": len(items), "items": page})
            if path in ("/media", "/download", "/thumb"):
                if not self.require():
                    return
                rel = (q.get("path") or [""])[0]
                src = safe_rel(rel, must_exist=True)
                if not src.is_file() or src.suffix.lower() not in MEDIA_EXT:
                    return self.fail(404, "文件不存在")
                if path == "/thumb":
                    thumb = make_thumb(src, rel_posix(src))
                    if not thumb:
                        return self.fail(404, "暂无缩略图")
                    return self.send_file(thumb, "image/jpeg", inline=True)
                return self.send_file(src, CTYPE.get(src.suffix.lower(), "application/octet-stream"),
                                      inline=(path == "/media"), download_name=src.name if path == "/download" else None)
            return self.fail(404, "页面不存在")
        except (ValueError, FileNotFoundError) as e:
            return self.fail(400, str(e))
        except BrokenPipeError:
            pass
        except Exception as e:
            log(f"GET error {self.path} {e!r}")
            try: self.fail(500, "服务器内部错误")
            except Exception: pass

    def send_file(self, path, ctype, inline=True, download_name=None):
        size = path.stat().st_size
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        if m and size:
            a, b = m.groups()
            if a == "" and b:
                start = max(0, size - int(b))
            else:
                start = int(a or 0)
                end = min(size - 1, int(b)) if b else size - 1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            code = 206
        length = max(0, end - start + 1) if size else 0
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "sandbox")
        self.send_header("Cache-Control", "private, max-age=3600")
        if download_name:
            fn = urllib.parse.quote(download_name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{fn}")
        elif inline:
            self.send_header("Content-Disposition", "inline")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD" or length == 0:
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left:
                chunk = f.read(min(1024 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_POST(self):
        if not public_geo_ok(self.headers):
            return self.fail(403, "此入口只对本地区地区开放")
        try:
            u = urllib.parse.urlparse(self.path)
            q = urllib.parse.parse_qs(u.query)
            path = u.path
            if path == "/api/setup":
                return self.handle_setup()
            if path == "/api/login":
                return self.handle_login()
            if path == "/api/upload":
                return self.handle_upload(q)
            if path == "/api/upload-chunk":
                return self.handle_chunk(q)
            if path == "/api/upload-finish":
                return self.handle_finish()
            # 以下均为 JSON + CSRF
            data = self.read_json()
            if path == "/api/logout":
                s = self.require(csrf=True)
                if not s: return
                with DB_LOCK, db() as con:
                    con.execute("DELETE FROM sessions WHERE token_hash=?", (s["token_hash"],))
                return self.ok({}, extra={"Set-Cookie": "media_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict"})
            if path == "/api/change-password":
                s = self.require(csrf=True)
                if not s: return
                pw = str(data.get("password") or "")
                if len(pw) < 8:
                    return self.fail(400, "密码太短")
                with DB_LOCK, db() as con:
                    con.execute("UPDATE users SET pw=? WHERE username=?", (pw_hash(pw), s["username"]))
                    con.execute("DELETE FROM sessions WHERE username=?", (s["username"],))
                audit("change_password", user=s["username"], ip=self.client_ip())
                return self.ok({})
            if path == "/api/reset-staff":
                s = self.require(role="admin", csrf=True)
                if not s: return
                pw = str(data.get("password") or "")
                if len(pw) < 8:
                    return self.fail(400, "员工密码至少8位")
                with DB_LOCK, db() as con:
                    con.execute("UPDATE users SET pw=? WHERE username='staff'", (pw_hash(pw),))
                    con.execute("DELETE FROM sessions WHERE username='staff'")
                audit("reset_staff", user=s["username"], ip=self.client_ip())
                return self.ok({})
            if path == "/api/handcard":
                s = self.require(csrf=True)
                if not s: return
                src = safe_rel(str(data.get("path") or ""), must_exist=True)
                if not src.is_file() or src.suffix.lower() not in MEDIA_EXT:
                    return self.fail(404, "文件不存在")
                parts = rel_posix(src).split("/")
                if len(parts) >= 4 and parts[1] == "自动分类" and parts[2] in AUTO_CATS:
                    category = parts[2]
                else:
                    category, _why = classify(src, src.name)
                card = make_handcard(src, category)
                if not card:
                    return self.fail(500, "手卡生成失败")
                scan_index(force=True)
                audit("handcard", user=s["username"], path=rel_posix(card), ip=self.client_ip())
                return self.ok({"handcard": rel_posix(card), "category": category})
            if path == "/api/reclassify":
                s = self.require(role="admin", csrf=True)
                if not s: return
                moved = 0
                for top in ("图库", "视频库", "上传收件箱"):
                    d = ROOT / top
                    if not d.exists():
                        continue
                    for f in list(d.iterdir()):
                        if f.is_file() and f.suffix.lower() in MEDIA_EXT and not f.is_symlink():
                            auto_place_and_card(f, f.name)
                            moved += 1
                scan_index(force=True)
                audit("reclassify", user=s["username"], moved=moved, ip=self.client_ip())
                return self.ok({"moved": moved})
            if path == "/api/move":
                s = self.require(csrf=True)
                if not s: return
                src = safe_rel(str(data.get("path") or ""), must_exist=True)
                rel0 = rel_posix(src)
                if rel0 in CATEGORIES or rel0 == "手卡库":
                    return self.fail(400, "顶层文件夹不能移动")
                dest_folder = str(data.get("dest_folder") or "").strip("/")
                if dest_folder.split("/")[0] not in CATEGORIES and dest_folder.split("/")[0] != "手卡库":
                    return self.fail(400, "只能移动到图库、视频库、上传收件箱或手卡库下面")
                dest_dir = safe_rel(dest_folder)
                dest_dir.mkdir(parents=True, exist_ok=True)
                if src.is_dir() and (dest_dir == src or src in dest_dir.parents):
                    return self.fail(400, "不能把文件夹移动到它自己里面")
                dest = dest_dir / src.name
                if dest.exists():
                    return self.fail(409, "目标位置已有同名文件或文件夹")
                shutil.move(str(src), str(dest))
                scan_index(force=True)
                audit("move", user=s["username"], path=rel_posix(dest), ip=self.client_ip())
                return self.ok({"path": rel_posix(dest)})
            if path == "/api/mkdir":
                s = self.require(csrf=True)
                if not s: return
                folder = str(data.get("folder") or "上传收件箱").strip("/")
                if folder.split("/")[0] not in CATEGORIES and folder.split("/")[0] != "手卡库":
                    return self.fail(400, "只能在图库、视频库、上传收件箱、手卡库里建文件夹")
                raw_name = str(data.get("name") or "")
                if "/" in raw_name or "\\" in raw_name or raw_name.strip() in (".", ".."):
                    return self.fail(400, "文件夹名称不能带路径")
                name = clean_name(raw_name, folder=True)
                target = safe_rel(folder + "/" + name)
                target.mkdir(parents=True, exist_ok=False)
                scan_index(force=True)
                audit("mkdir", user=s["username"], path=rel_posix(target), ip=self.client_ip())
                return self.ok({"path": rel_posix(target)})
            if path in ("/api/recycle-restore", "/api/recycle-purge"):
                s = self.require(role="admin", csrf=True)
                if not s: return
                rel = str(data.get("recycle_path") or "").replace("\\", "/").strip("/")
                src = (RECYCLE / rel).resolve()
                if RECYCLE.resolve() not in src.parents or not src.exists():
                    return self.fail(404, "回收站里没有这个文件")
                if path == "/api/recycle-purge":
                    if src.is_dir(): shutil.rmtree(src)
                    else: src.unlink()
                    audit("recycle_purge", user=s["username"], path=rel, ip=self.client_ip())
                    return self.ok({})
                parts = rel.split("/", 1)
                original = parts[1] if len(parts) > 1 else rel
                dest = safe_rel(original)
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = dest.with_name(dest.stem + "-恢复" + dest.suffix)
                shutil.move(str(src), str(dest))
                scan_index(force=True)
                audit("recycle_restore", user=s["username"], path=rel_posix(dest), ip=self.client_ip())
                return self.ok({"path": rel_posix(dest)})
            if path == "/api/delete":
                s = self.require(csrf=True)
                if not s: return
                src = safe_rel(str(data.get("path") or ""), must_exist=True)
                rel0 = rel_posix(src)
                if rel0 in CATEGORIES or rel0 == "手卡库":
                    return self.fail(400, "顶层文件夹不能删除")
                if src.is_file() and src.suffix.lower() not in MEDIA_EXT:
                    return self.fail(404, "文件不存在")
                if not src.is_file() and not src.is_dir():
                    return self.fail(404, "不存在")
                rel = rel_posix(src)
                dest = RECYCLE / time.strftime("%Y%m%d") / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists():
                    dest = dest.with_name(dest.stem + "-" + secrets.token_hex(3) + dest.suffix)
                shutil.move(str(src), str(dest))
                scan_index(force=True)
                audit("delete_to_recycle", user=s["username"], path=rel, ip=self.client_ip())
                return self.ok({})
            if path == "/api/rename":
                s = self.require(csrf=True)
                if not s: return
                src = safe_rel(str(data.get("path") or ""), must_exist=True)
                if rel_posix(src) in CATEGORIES or rel_posix(src) == "手卡库":
                    return self.fail(400, "顶层文件夹不能改名")
                raw_name = str(data.get("name") or "")
                if "/" in raw_name or "\\" in raw_name or raw_name.strip() in (".", ".."):
                    return self.fail(400, "名称不能带路径")
                name = clean_name(raw_name, folder=src.is_dir())
                if src.is_file() and Path(name).suffix.lower() not in MEDIA_EXT:
                    return self.fail(400, "只能改成图片或视频文件名")
                dest = src.with_name(name)
                if dest.exists():
                    return self.fail(409, "同名文件已存在")
                os.replace(src, dest)
                scan_index(force=True)
                audit("rename", user=s["username"], path=rel_posix(dest), ip=self.client_ip())
                return self.ok({"path": rel_posix(dest)})
            return self.fail(404, "接口不存在")
        except FileExistsError:
            return self.fail(409, "已经存在")
        except (ValueError, FileNotFoundError) as e:
            return self.fail(400, str(e))
        except BrokenPipeError:
            pass
        except Exception as e:
            log(f"POST error {self.path} {e!r}")
            try: self.fail(500, "服务器内部错误")
            except Exception: pass

    def handle_setup(self):
        if not is_trusted_setup_ip(self.client_ip()):
            return self.fail(403, "首次设置只能在这台 Windows 或你的 Tailscale 设备上完成")
        data = self.read_json()
        admin_pw = str(data.get("admin_password") or "")
        staff_pw = str(data.get("staff_password") or "")
        if len(admin_pw) < 8:
            return self.fail(400, "管理员密码至少8位")
        if len(staff_pw) < 8:
            return self.fail(400, "员工密码至少8位")
        if admin_pw == staff_pw:
            return self.fail(400, "管理员和员工密码不能相同")
        with DB_LOCK, db() as con:
            if con.execute("SELECT COUNT(*) c FROM users").fetchone()["c"]:
                return self.fail(409, "已经设置过账号")
            con.execute("INSERT INTO users VALUES('admin','admin',?,?)", (pw_hash(admin_pw), int(time.time())))
            con.execute("INSERT INTO users VALUES('staff','staff',?,?)", (pw_hash(staff_pw), int(time.time())))
        audit("setup", ip=self.client_ip())
        return self.ok({})

    def handle_login(self):
        data = self.read_json()
        username = str(data.get("username") or "").strip().lower()
        password = str(data.get("password") or "")
        ip = self.client_ip()
        now = int(time.time())
        with DB_LOCK, db() as con:
            con.execute("DELETE FROM attempts WHERE ts<?", (now - 3600,))
            fails = con.execute("SELECT COUNT(*) c FROM attempts WHERE ip=? AND username=? AND ok=0 AND ts>?", (ip, username, now - 900)).fetchone()["c"]
            if fails >= 5:
                return self.fail(429, "密码错太多次，15分钟后再试")
            row = con.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
            good = bool(row and pw_check(password, row["pw"]))
            con.execute("INSERT INTO attempts VALUES(?,?,?,?)", (ip, username, now, 1 if good else 0))
            if not good:
                audit("login_fail", user=username, ip=ip)
                return self.fail(401, "账号或密码不对")
            token = secrets.token_urlsafe(32)
            csrf = secrets.token_urlsafe(24)
            expires = now + (12 * 3600 if row["role"] == "admin" else 7 * 24 * 3600)
            con.execute("INSERT INTO sessions VALUES(?,?,?,?)",
                        (hashlib.sha256(token.encode()).hexdigest(), username, csrf, expires))
            role = row["role"]
        audit("login", user=username, ip=ip)
        cookie = f"media_session={token}; Path=/; Max-Age={expires-now}; HttpOnly; SameSite=Strict"
        return self.ok({"username": username, "role": role, "csrf": csrf}, extra={"Set-Cookie": cookie})


    def place_uploaded(self, tmp, folder, filename, length, username):
        dup = find_duplicate(tmp, length)
        if dup:
            tmp.unlink(missing_ok=True)
            audit("upload_duplicate", user=username, path=dup, size=length, ip=self.client_ip())
            return {"name": filename, "path": dup, "size": length, "duplicate": True,
                    "category": None, "why": "重复文件，已跳过", "handcard": None}
        dest_dir = safe_rel(folder)
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / filename
        if dest.exists():
            stem, suffix = dest.stem, dest.suffix
            for i in range(1, 10000):
                cand = dest_dir / f"{stem} ({i}){suffix}"
                if not cand.exists():
                    dest = cand
                    break
        os.replace(tmp, dest)
        category, why, card_rel = None, None, None
        top = folder.split("/")[0]
        ext = dest.suffix.lower()
        mismatch = (top == "图库" and ext in VIDEO_EXT) or (top == "视频库" and ext in IMAGE_EXT)
        if folder in CATEGORIES or mismatch:
            dest, category, why, card_rel = auto_place_and_card(dest, filename)
        scan_index(force=True)
        audit("upload", user=username, path=rel_posix(dest), size=length,
              category=category, handcard=card_rel, ip=self.client_ip())
        return {"name": dest.name, "path": rel_posix(dest), "size": length,
                "category": category, "why": why, "handcard": card_rel}

    def check_upload_meta(self, folder, filename, length):
        if folder.split("/")[0] not in CATEGORIES:
            return "只能上传到图库、视频库或上传收件箱"
        ext = Path(filename).suffix.lower()
        if ext not in MEDIA_EXT:
            return "只支持图片和视频文件"
        if length <= 0:
            return "文件是空的"
        if length > MAX_FILE:
            return "单文件超过 8GB"
        idx = scan_index()
        if idx["total"] + length > MAX_LIBRARY:
            return "图库容量已到上限，请联系管理员清理"
        if shutil.disk_usage(ROOT).free - length < MIN_FREE:
            return "硬盘剩余空间不足，请联系管理员"
        return None

    def handle_chunk(self, q):
        s = self.require(csrf=True)
        if not s:
            return
        uid = (q.get("id") or [""])[0]
        try:
            index = int((q.get("index") or ["-1"])[0])
            total = int((q.get("total") or ["0"])[0])
        except ValueError:
            return self.fail(400, "分片参数不合法")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", uid) or total <= 0 or total > 4096 or index < 0 or index >= total:
            return self.fail(400, "分片参数不合法")
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > 32 * 1024 * 1024:
            return self.fail(413, "分片太大")
        d = DATA / "chunks" / uid
        d.mkdir(parents=True, exist_ok=True)
        # 清理超过 3 天的残片
        try:
            cutoff = time.time() - 3 * 86400
            for old in (DATA / "chunks").iterdir():
                if old.is_dir() and old != d and old.stat().st_mtime < cutoff:
                    shutil.rmtree(old, ignore_errors=True)
        except Exception:
            pass
        part = d / f"{index}.part"
        # 唯一临时名：慢网下客户端重试同一片时，旧请求可能还在写，
        # 共用 tmp 名会在 Windows 上撞文件占用（2026-12-25 23:09 实证）。
        tmp = d / f"{index}.{secrets.token_hex(6)}.tmp"
        left = length
        try:
            with open(tmp, "wb") as out:
                while left:
                    chunk = self.rfile.read(min(1024 * 1024, left))
                    if not chunk:
                        tmp.unlink(missing_ok=True)
                        return self.fail(400, "分片上传中断")
                    out.write(chunk)
                    left -= len(chunk)
        except (ConnectionError, OSError):
            tmp.unlink(missing_ok=True)
            raise
        for attempt in range(10):
            try:
                os.replace(tmp, part)
                break
            except PermissionError:
                # 另一路重试正在落同一片，或杀毒在扫；片已完整落盘就认成功
                if part.is_file() and part.stat().st_size == length:
                    tmp.unlink(missing_ok=True)
                    break
                if attempt == 9:
                    tmp.unlink(missing_ok=True)
                    raise
                time.sleep(0.5)
        return self.ok({"index": index})

    def handle_finish(self):
        s = self.require(csrf=True)
        if not s:
            return
        data = self.read_json()
        uid = str(data.get("id") or "")
        folder = str(data.get("folder") or "上传收件箱").strip("/")
        filename = clean_name(str(data.get("filename") or ""))
        try:
            total = int(data.get("total") or 0)
            size = int(data.get("size") or 0)
        except (TypeError, ValueError):
            return self.fail(400, "参数不合法")
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", uid) or total <= 0 or total > 4096:
            return self.fail(400, "参数不合法")
        err = self.check_upload_meta(folder, filename, size)
        if err:
            return self.fail(413 if "超过" in err or "上限" in err or "不足" in err else 400, err)
        d = DATA / "chunks" / uid
        missing = [i for i in range(total) if not (d / f"{i}.part").is_file()]
        if missing:
            return self.ok({"missing": missing})
        tmp = DATA / "tmp" / (secrets.token_hex(12) + ".part")
        ext = Path(filename).suffix.lower()
        written = 0
        try:
            with open(tmp, "wb") as out:
                for i in range(total):
                    with open(d / f"{i}.part", "rb") as f:
                        first = f.read(64)
                        if i == 0 and not sniff_ok(ext, first):
                            raise ValueError("文件内容和扩展名对不上，已拒绝")
                        out.write(first)
                        written += len(first)
                        while True:
                            buf = f.read(1024 * 1024)
                            if not buf:
                                break
                            out.write(buf)
                            written += len(buf)
            if written != size:
                raise ValueError(f"文件大小对不上（{written} != {size}），请重新上传")
        except ValueError as e:
            tmp.unlink(missing_ok=True)
            return self.fail(400, str(e))
        result = self.place_uploaded(tmp, folder, filename, size, s["username"])
        shutil.rmtree(d, ignore_errors=True)
        return self.ok(result)

    def handle_upload(self, q):
        s = self.require(csrf=True)
        if not s:
            return
        if not UPLOAD_SEM.acquire(blocking=False):
            return self.fail(429, "同时上传的人太多，稍后再试")
        tmp = None
        try:
            folder = (q.get("folder") or ["上传收件箱"])[0].strip("/")
            if folder.split("/")[0] not in CATEGORIES:
                return self.fail(400, "只能上传到图库、视频库或上传收件箱")
            dest_dir = safe_rel(folder)
            dest_dir.mkdir(parents=True, exist_ok=True)
            filename = clean_name(self.headers.get("X-Filename") or "")
            ext = Path(filename).suffix.lower()
            if ext not in MEDIA_EXT:
                return self.fail(400, "只支持图片和视频文件")
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return self.fail(400, "文件是空的")
            if length > MAX_FILE:
                return self.fail(413, "单文件超过 8GB")
            idx = scan_index()
            if idx["total"] + length > MAX_LIBRARY:
                return self.fail(413, "图库容量已到上限，请联系管理员清理")
            free = shutil.disk_usage(ROOT).free
            if free - length < MIN_FREE:
                return self.fail(413, "硬盘剩余空间不足，请联系管理员")
            tmp = DATA / "tmp" / (secrets.token_hex(12) + ".part")
            left, first = length, True
            with open(tmp, "wb") as out:
                while left:
                    chunk = self.rfile.read(min(1024 * 1024, left))
                    if not chunk:
                        raise ValueError("上传中断")
                    if first:
                        if not sniff_ok(ext, chunk[:64]):
                            raise ValueError("文件内容和扩展名对不上，已拒绝")
                        first = False
                    out.write(chunk)
                    left -= len(chunk)
            dest = dest_dir / filename
            if dest.exists():
                stem, suffix = dest.stem, dest.suffix
                for i in range(1, 10000):
                    cand = dest_dir / f"{stem} ({i}){suffix}"
                    if not cand.exists():
                        dest = cand
                        break
            os.replace(tmp, dest)
            tmp = None
            category, why, card_rel = None, None, None
            if folder in CATEGORIES:
                dest, category, why, card_rel = auto_place_and_card(dest, filename)
            scan_index(force=True)
            audit("upload", user=s["username"], path=rel_posix(dest), size=length,
                  category=category, handcard=card_rel, ip=self.client_ip())
            return self.ok({"name": dest.name, "path": rel_posix(dest), "size": length,
                            "category": category, "why": why, "handcard": card_rel})
        finally:
            UPLOAD_SEM.release()
            if tmp:
                try: tmp.unlink(missing_ok=True)
                except Exception: pass

def bind_addresses():
    raw = os.environ.get("MEDIA_BIND", "auto").strip()
    if raw and raw != "auto":
        return [x.strip() for x in raw.split(",") if x.strip()]
    addrs = {"127.0.0.1"}
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        for info in infos:
            ip = info[4][0]
            try:
                a = ipaddress.ip_address(ip)
            except Exception:
                continue
            if a.is_private or a in ipaddress.ip_network("<TAILSCALE_IP>/10"):
                if not a.is_link_local:
                    addrs.add(ip)
    except Exception:
        pass
    # Tailscale 地址有时不在 hostname 解析里，补查常见网卡地址由部署脚本传 MEDIA_BIND
    return sorted(addrs)

def main():
    ensure_dirs()
    with DB_LOCK, db() as con:
        con.execute("DELETE FROM sessions WHERE expires<?", (int(time.time()),))
    servers = []
    for addr in bind_addresses():
        try:
            srv = ThreadingHTTPServer((addr, PORT), Handler)
            srv.daemon_threads = True
            servers.append(srv)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            log(f"{APP_NAME} v{VERSION} listening http://{addr}:{PORT} root={ROOT}")
        except Exception as e:
            log(f"bind failed {addr}:{PORT} {e!r}")
    if not servers:
        log("no listener, exit")
        return 1
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        pass
    return 0

if __name__ == "__main__":
    sys.exit(main())
