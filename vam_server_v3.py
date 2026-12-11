# -*- coding: utf-8 -*-
"""VaM 场景卡浏览器 v3 —— v2 全量场景卡 + Backstage 核心能力复刻(A档)"""
import os, sys, json, io, re, zipfile, datetime, sqlite3, collections, shutil
try:
    import vam_packer
except Exception:
    vam_packer = None
try:
    import vam_audio
except Exception:
    vam_audio = None
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote

# 便携版: 脚本所在目录=数据目录; 父目录=VaM游戏根目录(工具放游戏文件夹下一层即可)
# 也可用 config.json 里的 game_root 显式指定游戏根目录
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = HERE
_cfg = os.path.join(DATA, 'config.json')
ROOT = None
try:
    ROOT = json.load(io.open(_cfg, encoding='utf-8')).get('game_root')
except Exception:
    pass
if not ROOT:
    # 从脚本目录逐级向上找真正的游戏根目录(含 AddonPackages + ___VarTidied___)
    def _find_game_root(start):
        p = start
        for _ in range(6):
            if os.path.isdir(os.path.join(p, 'AddonPackages')) and os.path.isdir(os.path.join(p, '___VarTidied___')):
                return p
            parent = os.path.dirname(p)
            if parent == p:
                break
            p = parent
        return start
    ROOT = _find_game_root(DATA)
ROOT = os.environ.get('VAM_GAME_ROOT') or ROOT
if HERE not in sys.path:
    sys.path.insert(0, HERE)
DB = os.path.join(ROOT, 'AA tool', 'varManager-v2.0.3', 'data', 'varManager.db')
PKG_DIR = os.path.join(ROOT, 'AddonPackages', '___VarsLink___')
if vam_audio:
    vam_audio.set_pkg(PKG_DIR)
PREVIEW = os.path.join(ROOT, '___PreviewPics___', 'scenes')
EXPORT_DIR = DATA + '/exports'
PACK_OUT = os.environ.get('VAM_PACK_OUT') or os.path.join(ROOT, 'AddonPackages')
WL_FILE = DATA + '/whitelist.json'
HIDEOUT = DATA + '/hide_fav_plan'
os.makedirs(EXPORT_DIR, exist_ok=True)
os.makedirs(HIDEOUT, exist_ok=True)
QUAR = DATA + '/quarantine'
QUAR_MANIFEST = QUAR + '/manifest.json'
os.makedirs(QUAR, exist_ok=True)
SCENES_DIR = os.path.join(ROOT, 'Saves', 'scene')
LOCAL_DIR = DATA + '/local_scenes'
CHAR_DIR = DATA + '/characters'
BACKUP_DIR = DATA + '/backups'
for _d in (LOCAL_DIR, CHAR_DIR, BACKUP_DIR):
    os.makedirs(_d, exist_ok=True)
LOG_FILE = DATA + '/oplog.jsonl'

# ---- 索引与预览(不再依赖原版 varManager 数据库: 缺失时自动从 .var 包重建) ----
TIDIED = os.path.join(ROOT, '___VarTidied___')
PREVIEW_ROOT = os.path.join(ROOT, '___PreviewPics___')
INDEX_CACHE = os.path.join(DATA, 'index.json')
if not os.path.isfile(DB):
    DB = os.path.join(DATA, 'varManager.db')
try:
    import vam_previews
except Exception:
    vam_previews = None
try:
    import vam_build_db
except Exception:
    vam_build_db = None
try:
    import vam_asset_scan
except Exception:
    vam_asset_scan = None
try:
    import vam_edited
except Exception:
    vam_edited = None
BUILD_STATE = {'running': False, 'done': False, 'error': None, 'stats': None}

_ASSET_STATE = {'running': False, 'done': False, 'stats': None, 'error': None}

def _asset_rows():
    try:
        r = qdb('select count(*) from asset_scenes')
        return r[0][0] if r else 0
    except Exception:
        return 0

def _asset_worker():
    _ASSET_STATE['running'] = True
    try:
        pkg_dir = os.path.join(ROOT, 'AddonPackages', '___VarsLink___')
        if not os.path.isdir(pkg_dir):
            pkg_dir = None
        st = vam_asset_scan.scan(TIDIED, DB, pkg_dir,
                                 log=lambda s: print('[ref]', s, flush=True),
                                 progress=lambda i, t, sec: (print('[ref] %d/%d %.0fs' % (i, t, sec), flush=True) if i % 400 == 0 else None))
        _ASSET_STATE['stats'] = st
        _ASSET_STATE['done'] = True
    except Exception as e:
        _ASSET_STATE['error'] = str(e)[:300]
        print('[ref] FAILED', repr(e), flush=True)
    finally:
        _ASSET_STATE['running'] = False

def _ensure_asset_index():
    if vam_asset_scan is None or _ASSET_STATE['running']:
        return False
    if _asset_rows() > 0:
        _ASSET_STATE['done'] = True
        return False
    print('资产→场景引用索引缺失, 后台补建中(首次较慢, 期间「引用它的场景」为空)…', flush=True)
    import threading as _th
    _th.Thread(target=_asset_worker, daemon=True).start()
    return True

def replay_incremental(log=None):
    """增量: 只扫 TIDIED/PKG_DIR 中 DB 里不存在的 .var(主要是 Edited.*), 写入 vars/scenes/dependencies 与 index.json 缓存。返回统计或 None。"""
    log=log or (lambda s: None)
    try:
        have=set(r[0] for r in qdb('select varName from vars'))
        if not have: return None
        import vam_index
        dirs=[TIDIED]
        if os.path.isdir(PKG_DIR): dirs.append(PKG_DIR)
        if os.path.isdir(os.path.join(ROOT,'AddonPackages')): dirs.append(os.path.join(ROOT,'AddonPackages'))
        fresh=[]
        seen=set()
        for d in dirs:
            for f in os.listdir(d):
                if not f.lower().endswith('.var'): continue
                uid=f[:-4]
                if uid in have or uid in seen: continue
                seen.add(uid); fresh.append(os.path.join(d,f))
        if not fresh: return {'added':0,'skipped':len(have)}
        con=sqlite3.connect(DB,timeout=20)
        added=0
        idx=json.load(io.open(INDEX_CACHE,encoding='utf-8')) if os.path.isfile(INDEX_CACHE) else {'vars':{},'stats':{'total':0,'with_scene':0,'errors':0,'total_size':0}}
        for pth in fresh:
            meta=vam_index.read_var_meta(pth)
            uid=meta['uid']
            deps=meta.get('deps') or []
            con.execute('INSERT OR REPLACE INTO vars(varName,creatorName,fsize,dependencyCnt,installed) VALUES(?,?,?,?,1)',(uid,meta.get('creator') or '',int(meta.get('size') or 0),len(deps)))
            con.execute('delete from dependencies where varName=?',(uid,))
            for dd in deps: con.execute('INSERT INTO dependencies(varName,dependency) VALUES(?,?)',(uid,dd))
            con.execute('delete from scenes where varName=?',(uid,))
            pics=vam_build_db._pics_of(PREVIEW_ROOT,uid) if vam_build_db else []
            used=set()
            for sp in (meta.get('scenes') or []):
                pic=vam_build_db.pick_pic(pics,sp,used) if vam_build_db else None
                con.execute('INSERT INTO scenes(varName,atomType,previewPic,scenePath,isPreset,isLoadable) VALUES(?,?,?,?,0,1)',(uid,'scenes',pic,sp))
            idx['vars'][uid]={k:v for k,v in meta.items() if k!='uid'}
            idx['stats']['total']=idx['stats'].get('total',0)+1
            added+=1
        con.commit(); con.close()
        try:
            with io.open(INDEX_CACHE,'w',encoding='utf-8') as f: json.dump(idx,f,ensure_ascii=False)
        except Exception: pass
        log('增量回放: 新增 %d 个包(跳过已有 %d)'%(added,len(have)))
        return {'added':added,'skipped':len(have)}
    except Exception as ex:
        log('增量回放失败,需全量: '+str(ex)[:160])
        return None

def _build_worker():
    BUILD_STATE['running'] = True
    BUILD_STATE['done'] = False
    BUILD_STATE['error'] = None
    try:
        st = vam_build_db.build(TIDIED, DB, PREVIEW_ROOT, INDEX_CACHE,
                                log=lambda s: print('[idx]', s, flush=True),
                                force=os.environ.get('VAM_REBUILD') == '1')
        BUILD_STATE['stats'] = st
        BUILD_STATE['done'] = True
        try:
            _ensure_asset_index()
        except Exception:
            pass
    except Exception as e:
        BUILD_STATE['error'] = str(e)[:300]
        print('[idx] FAILED', repr(e), flush=True)
    finally:
        BUILD_STATE['running'] = False

def _replay_at_boot():
    try:
        r=replay_incremental(log=lambda s: print(s, flush=True))
        BUILD_STATE['replay']=r
        return r
    except Exception:
        return None

def start_build():
    if BUILD_STATE.get('running'):
        return False
    import threading
    threading.Thread(target=_build_worker, daemon=True).start()
    return True

def index_status():
    st = {'running': BUILD_STATE.get('running'), 'done': BUILD_STATE.get('done'),
          'error': BUILD_STATE.get('error'), 'stats': BUILD_STATE.get('stats'),
          'dbExists': os.path.isfile(DB), 'dbBytes': os.path.getsize(DB) if os.path.isfile(DB) else 0,
          'tidiedExists': os.path.isdir(TIDIED), 'gameRoot': ROOT}
    return st

def human_size(n):
    n = float(n or 0)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return ('%.1f %s' % (n, unit)) if unit != 'B' else ('%d B' % n)
        n /= 1024.0

def pkg_assets(var):
    vp = find_var(var)
    meta = {}
    size = 0
    contents = []
    err = None
    if vp:
        try:
            size = os.path.getsize(vp)
            with zipfile.ZipFile(vp) as z:
                meta = json.loads(z.read('meta.json').decode('utf-8-sig', 'ignore'))
                contents = z.namelist()
        except Exception as e:
            err = str(e)[:160]
    else:
        err = '找不到这个包(可能已在隔离区)'
    deps = meta.get('dependencies') if isinstance(meta.get('dependencies'), dict) else {}
    scenes = [n for n in contents if n.lower().startswith('saves/scene/') and n.lower().endswith('.json')]
    refs = qdb("select count(*) from dependencies where dependency=?", (var,))
    refs = refs[0][0] if refs else 0
    quar = any(i.get('pkg') == var for i in load_manifest())
    scene_items = []
    for sp in scenes:
        scene_items.append({'path': sp, 'name': os.path.splitext(os.path.basename(sp))[0],
                            'thumb': '/api/scene_zip_thumb?var=' + unquote(var) + '&path=' + unquote(sp)})
    cats = vam_previews.list_previews(PREVIEW_ROOT, var) if vam_previews else []
    _srefs = scene_refs(var)
    return {'ok': err is None, 'error': err, 'var': var,
            'meta': {'creator': meta.get('creatorName') or '', 'sizeText': human_size(size),
                     'typeText': ('含场景包' if scenes else '资产包'), 'depCount': len(deps),
                     'refScenes': len(_srefs), 'fileCount': len(contents), 'scenes': scene_items,
                     'quarantined': quar},
            'cats': cats,
            'sceneRefs': _srefs}


def scene_refs(pkg):
    try:
        row = qdb('select scenes from asset_scenes where ref=?', (pkg,))
    except Exception:
        return []
    if not row:
        return []
    try:
        lst = json.loads(row[0][0])
    except Exception:
        return []
    out = []
    for it in lst[:200]:
        v, p = it.get('var'), it.get('path')
        if not v or not p:
            continue
        out.append({'var': v, 'path': p, 'thumb': '/api/scene_zip_thumb?var=' + unquote(v) + '&path=' + unquote(p)})
    return out

def scene_zip_thumb(var, sp):
    vp = find_var(var)
    if not vp:
        return None
    want = sp.lower()
    cand = [want]
    if want.endswith('.json'):
        cand.append(want[:-5] + '.jpg')
        cand.append(want[:-5] + '.jpeg')
        cand.append(want[:-5] + '.png')
    try:
        with zipfile.ZipFile(vp) as z:
            names = z.namelist()
            low = dict((n.lower(), n) for n in names)
            for c in cand:
                if c in low:
                    return z.read(low[c])
    except Exception:
        return None
    return None

def log_op(action, detail, extra=None):
    rec = {'at': datetime.datetime.now().isoformat(timespec='seconds'), 'action': action, 'detail': detail}
    if extra: rec.update(extra)
    try:
        with io.open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:
        pass
    return rec

def load_manifest():
    try:
        return json.load(io.open(QUAR_MANIFEST, encoding='utf-8')).get('items', [])
    except Exception:
        return []

def save_manifest(items):
    io.open(QUAR_MANIFEST,'w',encoding='utf-8').write(json.dumps({'items':items},ensure_ascii=False,indent=2))

def real_of(pkg):
    lp = os.path.join(PKG_DIR, pkg + '.var')
    try:
        if os.path.islink(lp):
            t = os.readlink(lp)
            return t if os.path.isabs(t) else os.path.normpath(os.path.join(PKG_DIR, t))
    except Exception:
        pass
    return None

# 默认白名单: 场景里高频出现的全局插件/脚本基础件,作者故意不打包,不算缺失
DEFAULT_WL = [
 'AshAuryn.Pose_Tools.latest','Hunting-Succubus.Enhanced_Eyes.latest',
 'MacGruber.Life.13','paledriver.Eyes_reflection_and_shadow.latest',
 'AcidBubbles.Timeline.287','AshAuryn.Sexpressions.latest',
 'kemenate.Morphs.latest','ToumeiHitsuji.DiviningRod.4',
 'MacGruber.PostMagic.3','AshAuryn.Expressions.latest',
 'Spacedog.Import_Reloaded_Lite.latest','MacGruber.PostMagic.4',
 'hazmhox.vammoan.22','AcidBubbles.ColliderEditor.38',
 'kemenate.Male_Beard.latest','kemenate.Male_Body_Hair.latest',
 'WeebU.My_morphs.latest','MeshedVR.PresetsPack.latest',
 'NoStage3.UnityAssetVamifier.20','ClockwiseSilver.SilverExpressionTool.7',
 'AcidBubbles.Glance.23','AcidBubbles.ImprovedPoV.1',
 'Hunting-Succubus.EyeBall_Shadow.latest','NoStage3.Hair_Long_Upswept_Top_Bun.latest',
 'AcidBubbles.Glance.20','AcidBubbles.Timeline.283','kemenate.Male_Hairstyles.latest',
 'TiSeb.Colortone.latest','ICannotDie.LUT_Pack.latest','MacGruber.LogicBricks.14',
]

def load_wl():
    try:
        return set(json.load(io.open(WL_FILE, encoding='utf-8')).get('ignore', []))
    except Exception:
        return set(DEFAULT_WL)

def save_wl(items):
    io.open(WL_FILE, 'w', encoding='utf-8').write(json.dumps({'ignore': sorted(set(items))}, ensure_ascii=False, indent=2))

def qdb(sql, args=()):
    try:
        con = sqlite3.connect(DB, timeout=15)
        rows = con.execute(sql, args).fetchall()
        con.close()
        return rows
    except Exception as e:
        print('DBERR', repr(e)); return []

def find_var(pkg):
    p = os.path.join(PKG_DIR, (pkg or '') + '.var')
    return p if os.path.isfile(p) else None

def scene_of(pkg, path):
    vp = find_var(pkg)
    if not vp: return None
    try:
        with zipfile.ZipFile(vp) as z:
            names = z.namelist()
            m = next((n for n in names if n.lower() == path.lower()), None)
            if m is None:
                tail = path.lower().split('/')[-1]
                m = next((n for n in names if n.lower().endswith(tail)), None)
            if m is None: return None
            return json.loads(z.read(m).decode('utf-8', 'ignore'))
    except Exception:
        return None

def persons_of(data):
    out = []
    for a in (data or {}).get('atoms', []):
        if a.get('type') != 'Person': continue
        deps = {'clothing': [], 'hair': [], 'morphs': []}
        char = ''
        for st in a.get('storables', []):
            if st.get('id') in ('geometry', 'appearance') and st.get('character'):
                char = str(st.get('character'))
            for k in ('clothing', 'hair', 'morphs'):
                for item in (st.get(k) or []):
                    if isinstance(item, str): v = item
                    elif isinstance(item, dict): v = item.get('id') or item.get('uid') or ''
                    else: continue
                    if v and ':/' in v: deps[k].append(v)
        out.append({'id': a.get('id'), 'character': char, 'on': a.get('on'), 'deps': deps})
    return out

def send(fpath, ct='application/octet-stream'):
    if not fpath or not os.path.isfile(fpath): return 404, b'not found', ct
    with open(fpath, 'rb') as f: return 200, f.read(), ct

def ctype(p):
    e = os.path.splitext(p or '')[1].lower().lstrip('.')
    return {'jpg':'image/jpeg','jpeg':'image/jpeg','png':'image/png'}.get(e,'application/octet-stream')

_ASSET_CACHE = {'at': 0, 'items': []}

def all_assets(cat='', q=''):
    """扫描 ___PreviewPics___ 下 8 类资产目录: 每个 uid 目录当作一张资产卡(缓存2分钟)。"""
    from urllib.parse import quote as _q
    import time
    now = time.time()
    if not _ASSET_CACHE['items'] or now - _ASSET_CACHE['at'] > 120:
        items = []
        cats = vam_previews.PREVIEW_CATS if vam_previews else []
        for c in cats:
            cdir = os.path.join(PREVIEW_ROOT, c)
            if not os.path.isdir(cdir):
                continue
            try:
                entries = os.listdir(cdir)
            except OSError:
                continue
            for uid in entries:
                ud = os.path.join(cdir, uid)
                if not os.path.isdir(ud):
                    continue
                try:
                    pics = [f for f in os.listdir(ud) if f.lower().endswith(('.jpg', '.jpeg', '.png'))]
                except OSError:
                    pics = []
                pics.sort()
                first = pics[0] if pics else ''
                thumb = ('/api/asset_thumb?cat=' + _q(c) + '&var=' + _q(uid) + '&pic=' + _q(first)) if first else ''
                items.append({'uid': uid, 'cat': c, 'label': vam_previews.PREVIEW_LABELS.get(c, c),
                              'picCount': len(pics), 'thumb': thumb})
        _ASSET_CACHE['items'] = items
        _ASSET_CACHE['at'] = now
    items = _ASSET_CACHE['items']
    if cat:
        items = [x for x in items if x['cat'] == cat]
    if q:
        ql = q.lower()
        items = [x for x in items if ql in x['uid'].lower()]
    items.sort(key=lambda x: x['uid'].lower())
    return items

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, body, ct='application/json; charset=utf-8'):
        if isinstance(body, str): body = body.encode('utf-8')
        self.send_response(code)
        self.send_header('Access-Control-Allow-Origin','*')
        self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control','no-store, must-revalidate')
        self.send_header('Pragma','no-cache')
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query); path = u.path
        if path in ('/', '/index'):
            self.out(200, open(os.path.join(DATA, 'index.html'),'rb').read(), 'text/html; charset=utf-8')
        elif path == '/api/root':
            self.out(200, json.dumps({'root':ROOT}, ensure_ascii=False))
        elif path == '/api/oplog':
            try:
                lines = io.open(LOG_FILE, encoding='utf-8').read().splitlines()
            except Exception: lines = []
            recs = []
            for ln in lines[-200:]:
                try: recs.append(json.loads(ln))
                except Exception: pass
            self.out(200, json.dumps({'ok':True,'records':list(reversed(recs))},ensure_ascii=False)); return
        elif path == '/api/stats':
            r = qdb("select (select count(*) from scenes where atomType='scenes'),(select count(*) from vars),(select count(*) from dependencies),(select count(distinct varName) from scenes where atomType='scenes')")
            v = r[0] if r else (0,0,0,0)
            self.out(200, json.dumps({'cards':v[0],'vars':v[1],'deps':v[2],'cardVars':v[3]}, ensure_ascii=False))
        elif path == '/api/scenes':
            page = max(1, int(q.get('page',['1'])[0])); size = min(200, max(1, int(q.get('size',['60'])[0])))
            kw = (q.get('q',[''])[0] or '').strip()
            where = "atomType='scenes'"; args = []
            if kw:
                where += " and (varName like ? or scenePath like ?)"
                args = ['%'+kw+'%', '%'+kw+'%']
            total = qdb("select count(*) from scenes where "+where, args)
            total = total[0][0] if total else 0
            rows = qdb("select varName,previewPic,scenePath from scenes where "+where+" order by varName limit ? offset ?", args+[size,(page-1)*size])
            cards = []
            for var, pic, sp in rows:
                thumb = None
                if pic:
                    tp = os.path.join(PREVIEW, var, pic)
                    if os.path.isfile(tp): thumb = '/api/scenethumb?var='+unquote(var)+'&pic='+unquote(pic)
                cards.append({'var':var,'pic':pic,'path':sp,'thumb':thumb})
            self.out(200, json.dumps({'total':total,'page':page,'size':size,'cards':cards}, ensure_ascii=False))
        elif path == '/api/detail':
            var = q.get('var',[None])[0]; sp = q.get('path',[None])[0]
            data = scene_of(var, sp) if var and sp else None
            if data is None:
                self.out(404, '{"error":"scene json not found in var"}'); return
            self.out(200, json.dumps({'var':var,'path':sp,'atoms':len(data.get('atoms',[])),'persons':persons_of(data)}, ensure_ascii=False))
        elif path == '/api/backref':
            pkg = (q.get('pkg',[None])[0] or '').strip()
            if not pkg:
                self.out(200, json.dumps({'pkg':pkg,'hitVars':0,'hits':[]})); return
            rows = qdb("select varName,dependency from dependencies where dependency=? or dependency like ?", (pkg, pkg+'.%'))
            varset = {}
            for var, dep in rows: varset.setdefault(var, []).append(dep)
            hits = []
            if varset:
                keys = list(varset.keys()); ph = ','.join('?'*len(keys))
                srows = qdb("select varName,scenePath from scenes where atomType='scenes' and varName in ("+ph+")", keys)
                for var, sp in srows: hits.append({'var':var,'path':sp,'deps':varset.get(var,[])[:20]})
            self.out(200, json.dumps({'pkg':pkg,'hitVars':len(varset),'hits':hits[:200]}, ensure_ascii=False))
        elif path == '/api/scenethumb':
            var = q.get('var',[None])[0]; pic = q.get('pic',[None])[0]
            fp = os.path.join(PREVIEW, var or '', pic or '')
            code, body, ct = send(fp, ctype(fp)); self.out(code, body, ct)
        elif path == '/api/scene_zip_thumb':
            var = q.get('var',[None])[0]; sp = q.get('path',[None])[0]
            body = scene_zip_thumb(var, sp or '')
            if body is None:
                self.out(404, b'no thumb', 'image/jpeg')
            else:
                self.out(200, body, 'image/jpeg')
        elif path == '/api/asset_thumb':
            cat = q.get('cat',[None])[0]; var = q.get('var',[None])[0]; pic = q.get('pic',[None])[0]
            d = os.path.join(PREVIEW_ROOT, cat or '', var or '')
            fp = os.path.join(d, pic or '')
            ok = bool(cat and var and pic) and os.path.abspath(fp).lower().startswith(os.path.abspath(PREVIEW_ROOT).lower())
            if ok:
                code, body, ct = send(fp, ctype(fp))
            else:
                code, body, ct = 404, b'bad path', 'application/octet-stream'
            self.out(code, body, ct)
        elif path == '/api/index/status':
            self.out(200, json.dumps(index_status(), ensure_ascii=False))
        elif path == '/api/scene_refs':
            pkg = (q.get('pkg',[None])[0] or '').strip()
            self.out(200, json.dumps({'pkg':pkg,'scenes':scene_refs(pkg)}, ensure_ascii=False))
        elif path == '/api/pkg_assets':
            var = (q.get('var',[None])[0] or '').strip()
            if not var:
                self.out(400, '{"error":"need var"}'); return
            self.out(200, json.dumps(pkg_assets(var), ensure_ascii=False))
        elif path == '/api/thumb':
            fp = q.get('path',[None])[0]
            code, body, ct = send(fp, ctype(fp)); self.out(code, body, ct)
        elif path == '/api/whitelist':
            self.out(200, json.dumps({'ignore':sorted(load_wl()), 'default':DEFAULT_WL}, ensure_ascii=False))
        elif path == '/api/classify':
            # 区分直接安装 vs 被依赖带入
            scenes_vars = set(r[0] for r in qdb("select distinct varName from scenes"))
            vars_all = set(r[0] for r in qdb("select varName from vars"))
            depended = set(r[0] for r in qdb("select distinct dependency from dependencies"))
            subjects = scenes_vars | vars_all
            direct = sorted(subjects)
            indirect = sorted(depended - subjects)
            self.out(200, json.dumps({'directCount':len(direct),'indirectCount':len(indirect),'direct':direct[:5000],'indirect':indirect[:5000]}, ensure_ascii=False))
        elif path == '/api/uninstall_preview':
            pkg = (q.get('pkg',[None])[0] or '').strip()
            if not pkg: self.out(400,'{"error":"need pkg"}'); return
            rows = qdb("select varName,dependency from dependencies where dependency=? or dependency like ?", (pkg, pkg+'.%'))
            users = sorted(set(r[0] for r in rows))
            srows = qdb("select varName from scenes where atomType='scenes' and varName in ("+(','.join('?'*len(users)) if users else "''")+")", users) if users else []
            scene_users = sorted(set(r[0] for r in srows))
            self.out(200, json.dumps({'pkg':pkg,'userCount':len(users),'users':users[:500],'sceneUserCount':len(scene_users),'sceneUsers':scene_users[:500]}, ensure_ascii=False))
        elif path == '/api/missing':
            # 智能缺失扫描: 跳过白名单; 只报"被引用但本地无此包"
            wl = load_wl()
            rows = qdb("select distinct dependency from dependencies")
            allvars = set(r[0] for r in qdb("select varName from vars"))
            missing = []
            for (dep,) in rows:
                if dep in wl or dep in allvars: continue
                c = qdb("select count(*) from dependencies where dependency=?", (dep,))[0][0]
                missing.append({'dep':dep,'refs':c})
            missing.sort(key=lambda x:-x['refs'])
            self.out(200, json.dumps({'wlCount':len(wl),'missingCount':len(missing),'missing':missing[:1000]}, ensure_ascii=False))
        elif path == '/api/filter':
            kw=(q.get('q',[''])[0] or '').strip()
            cat=q.get('cat',['all'])[0]
            rows=qdb("select v.varName,v.creatorName,v.dependencyCnt,v.fsize,coalesce(sc.n,0),coalesce(dp.n,0) from vars v left join (select varName,count(*) n from scenes where atomType='scenes' group by varName) sc on sc.varName=v.varName left join (select dependency,count(*) n from dependencies group by dependency) dp on dp.dependency=v.varName")
            subjects=set(r[0] for r in qdb("select distinct varName from scenes")) | set(r[0] for r in qdb("select varName from vars"))
            indir=set(r[0] for r in qdb("select distinct dependency from dependencies")) - subjects
            quar=set(i['pkg'] for i in load_manifest())
            out=[]
            for var,creator,dcnt,fsz,scn,dep in rows:
                if kw and kw.lower() not in var.lower(): continue
                typ='indirect' if var in indir else 'direct'
                if cat=='direct' and typ!='direct': continue
                if cat=='indirect' and typ!='indirect': continue
                if cat=='noscene' and scn>0: continue
                if cat=='zero' and dep>0: continue
                out.append({'pkg':var,'creator':creator or '','deps':dcnt or 0,'size':fsz or 0,'sceneCount':scn,'dependedBy':dep,'type':typ,'inQuar':var in quar})
            out.sort(key=lambda x:-x['size'])
            self.out(200, json.dumps({'total':len(out),'items':out[:3000]},ensure_ascii=False))
        elif path == '/api/all_assets':
            cat = (q.get('cat', [''])[0] or '').strip()
            qq = (q.get('q', [''])[0] or '').strip()
            page = max(1, int(q.get('page', ['1'])[0]))
            size = min(300, max(1, int(q.get('size', ['60'])[0])))
            if vam_previews is None:
                self.out(200, json.dumps({'total':0,'items':[],'error':'no previews'},ensure_ascii=False)); return
            creator = (q.get('creator', [''])[0] or '').strip()
            all_items = all_assets('', qq)
            if creator:
                all_items = [x for x in all_items if ((x['uid'].split('.')[0] if '.' in x['uid'] else x['uid']) == creator)]
            cats = [{'cat':c,'label':vam_previews.PREVIEW_LABELS.get(c,c),
                     'count':sum(1 for x in _ASSET_CACHE['items'] if x['cat']==c)} for c in vam_previews.PREVIEW_CATS]
            if cat: all_items = [x for x in all_items if x['cat']==cat]
            total = len(all_items)
            seg = all_items[(page-1)*size:page*size]
            ccount = {}
            for x in _ASSET_CACHE['items']:
                nm = x['uid'].split('.')[0] if '.' in x['uid'] else x['uid']
                ccount[nm] = ccount.get(nm, 0) + 1
            creators = [{'name': k, 'count': v} for k, v in sorted(ccount.items(), key=lambda kv: -kv[1])[:800]]
            self.out(200, json.dumps({'total':total,'page':page,'size':size,'items':seg,'cats':cats,'creators':creators},ensure_ascii=False))
        elif path == '/api/audio/list':
            if not vam_audio: self.out(200, json.dumps({'total':0,'items':[],'error':'no audio module'},ensure_ascii=False)); return
            r = vam_audio.handle_audio_GET(path, q)
            self.out(200, r[1] if r else json.dumps({'total':0,'items':[]}))
        elif path == '/api/quarantine':
            items=load_manifest(); tot=0
            for i in items:
                try: tot+=os.path.getsize(i.get('stored','')) if os.path.isfile(i.get('stored','')) else (i.get('size') or 0)
                except Exception: pass
            groups=None
            if vam_edited:
                try: groups=vam_edited.group_quarantine(DB, items)
                except Exception: groups=None
            for it in items:
                try:
                    it['dependedBy']=qdb('select count(*) from dependencies where dependency=?',(it.get('pkg'),))[0][0]
                except Exception:
                    it['dependedBy']=0
            self.out(200, json.dumps({'count':len(items),'totalBytes':tot,'items':items,'groups':groups},ensure_ascii=False))
        elif path == '/api/index/replay':
            r=_replay_at_boot()
            self.out(200, json.dumps({'ok':True,'replay':r},ensure_ascii=False))
        elif path == '/api/edited/list':
            if not vam_edited: self.out(200, json.dumps({'ok':False,'error':'no edited module'},ensure_ascii=False)); return
            try:
                inc = q.get('all',['0'])[0] in ('1','true')
                items = vam_edited.list_entries(DB, include_dismissed=inc)
                self.out(200, json.dumps({'ok':True,'items':items,'stats':vam_edited.stats(DB)},ensure_ascii=False))
            except Exception as e:
                self.out(200, json.dumps({'ok':False,'error':str(e)[:200],'items':[]},ensure_ascii=False))
        else:
            self.out(404, 'no route')

    def do_POST(self):
        path = urlparse(self.path).path
        n = int(self.headers.get('Content-Length','0')); body = self.rfile.read(n)
        try: data = json.loads(body.decode('utf-8')) if body else {}
        except Exception: data = {}
        if path == '/api/audio/play':
            if not vam_audio: self.out(200, json.dumps({'ok':False,'error':'no audio module'},ensure_ascii=False)); return
            ok, msg = vam_audio.play_audio(data.get('var',''), data.get('name',''))
            self.out(200, json.dumps({'ok':ok,'msg':msg},ensure_ascii=False))
        elif path == '/api/export':
            var = data.get('var'); sp = data.get('path'); remove = set(data.get('remove') or [])
            scene = scene_of(var, sp) if var and sp else None
            if scene is None:
                self.out(400, json.dumps({'ok':False,'error':'scene not found'},ensure_ascii=False)); return
            removed = 0
            if remove:
                for a in scene.get('atoms',[]):
                    for st in a.get('storables',[]):
                        for k in ('clothing','hair','morphs'):
                            arr = st.get(k) or []
                            def keep(it):
                                nonlocal removed
                                v = it if isinstance(it,str) else (it.get('id') or it.get('uid') or '') if isinstance(it,dict) else ''
                                pk = v.split(':/')[0] if ':/' in v else ''
                                if pk in remove: removed += 1; return False
                                return True
                            st[k] = [it for it in arr if keep(it)]
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            base = os.path.splitext(os.path.basename(sp or 'scene'))[0]
            out = os.path.join(EXPORT_DIR, base+'_new_'+stamp+'.json')
            with io.open(out,'w',encoding='utf-8') as f: json.dump(scene,f,ensure_ascii=False,indent=2)
            log_op('export_scene', '导出场景 '+str(base)+' 剔除引用 '+str(removed)+' 处', {'var':var,'path':sp,'exported':out,'removed':sorted(remove),'removedRefs':removed})
            self.out(200, json.dumps({'ok':True,'exported':out,'removedRefs':removed},ensure_ascii=False))
        elif path == '/api/whitelist':
            items = data.get('ignore')
            if not isinstance(items, list): self.out(400,'{"error":"need ignore list"}'); return
            save_wl(items)
            self.out(200, json.dumps({'ok':True,'count':len(set(items))},ensure_ascii=False))
        elif path == '/api/hide_fav':
            # 生成 VaM 原生 sidecar 内容预览,保存到 D 盘 hide_fav_plan,不碰 E 盘真包
            plan = data.get('plan') or []
            if not plan: self.out(400,'{"error":"empty plan"}'); return
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            out = os.path.join(HIDEOUT, 'hide_fav_'+stamp+'.json')
            with io.open(out,'w',encoding='utf-8') as f: json.dump(plan,f,ensure_ascii=False,indent=2)
            lines = []
            for it in plan[:50]:
                lines.append(it.get('pkg','')+' -> '+it.get('file','')+'  hide='+str(it.get('hide',1))+' fav='+str(it.get('fav',0)))
            self.out(200, json.dumps({'ok':True,'saved':out,'lines':lines},ensure_ascii=False))
        elif path == '/api/quarantine/add':
            pkgs=data.get('pkgs') or []
            if not pkgs: self.out(400,'{"error":"empty pkgs"}'); return
            items=load_manifest(); exist=set(i['pkg'] for i in items); done=[]; fail=[]
            for pkg in pkgs:
                if pkg in exist: fail.append([pkg,'已在隔离区']); continue
                lp=os.path.join(PKG_DIR,pkg+'.var'); rp=real_of(pkg)
                if not os.path.isfile(lp) and not (rp and os.path.isfile(rp)):
                    fail.append([pkg,'找不到包']); continue
                try:
                    os.makedirs(QUAR,exist_ok=True)
                    size=os.path.getsize(rp) if rp and os.path.isfile(rp) else (os.path.getsize(lp) if os.path.isfile(lp) else 0)
                    stored=os.path.join(QUAR,pkg+'.var')
                    src=rp if rp and os.path.isfile(rp) else lp
                    shutil.move(src,stored)
                    if os.path.lexists(lp): os.unlink(lp)
                    items.append({'pkg':pkg,'stored':stored,'origLink':lp,'origReal':rp,'size':size,'movedAt':datetime.datetime.now().isoformat(timespec='seconds')})
                    done.append(pkg); exist.add(pkg)
                except Exception as ex:
                    fail.append([pkg,str(ex)[:120]])
            save_manifest(items)
            self.out(200, json.dumps({'ok':True,'moved':done,'failed':fail},ensure_ascii=False))
        elif path == '/api/quarantine/restore':
            ids=data.get('ids') or []
            items=load_manifest(); keep=[]; done=[]; fail=[]
            for it in items:
                if it['pkg'] not in ids: keep.append(it); continue
                try:
                    stored=it['stored']; rp=it.get('origReal'); lp=it.get('origLink')
                    if rp and os.path.isfile(stored):
                        os.makedirs(os.path.dirname(rp),exist_ok=True)
                        shutil.move(stored,rp)
                    if lp and not os.path.lexists(lp) and rp: os.symlink(rp,lp)
                    done.append(it['pkg'])
                except Exception as ex:
                    fail.append([it['pkg'],str(ex)[:120]]); keep.append(it)
            save_manifest(keep)
            self.out(200, json.dumps({'ok':True,'restored':done,'failed':fail},ensure_ascii=False))
        elif path == '/api/quarantine/purge':
            ids=data.get('ids') or []
            confirm=data.get('confirm')
            if not ids: self.out(400,'{"error":"empty ids"}'); return
            if confirm!='DELETE': self.out(400,'{"error":"need confirm DELETE"}'); return
            items=load_manifest(); keep=[]; done=[]; fail=[]
            for it in items:
                if it['pkg'] not in ids: keep.append(it); continue
                try:
                    stored=it['stored']
                    if os.path.isfile(stored): os.remove(stored)
                    done.append(it['pkg'])
                except Exception as ex:
                    fail.append([it['pkg'],str(ex)[:120]]); keep.append(it)
            save_manifest(keep)
            self.out(200, json.dumps({'ok':True,'purged':done,'failed':fail,'note':'永久删除,不可恢复'},ensure_ascii=False))
        elif path == '/api/scene/rename':
            var = data.get('var'); sp = data.get('path'); new = (data.get('name') or '').strip()
            if not var or not sp or not new: self.out(400,'{"error":"need var/path/name"}'); return
            if any(c in new for c in '\\/:*?"<>|'):
                self.out(400,'{"error":"name has invalid chars"}'); return
            scene = scene_of(var, sp)
            if scene is None: self.out(400,'{"error":"scene not found"}'); return
            base = os.path.splitext(os.path.basename(sp))[0]
            out = os.path.join(EXPORT_DIR, new if new.lower().endswith('.json') else new+'.json')
            if os.path.abspath(os.path.normpath(out)).lower().startswith(os.path.normpath(EXPORT_DIR).lower()) is False:
                self.out(400,'{"error":"bad path"}'); return
            if os.path.exists(out): self.out(400,'{"error":"name already exists in exports"}'); return
            with io.open(out,'w',encoding='utf-8') as f: json.dump(scene,f,ensure_ascii=False,indent=2)
            log_op('rename_scene', '重命名另存 '+str(base)+' -> '+str(new), {'var':var,'path':sp,'exported':out,'old':base,'new':os.path.basename(out)})
            self.out(200, json.dumps({'ok':True,'exported':out,'old':base,'new':os.path.basename(out)},ensure_ascii=False))
        elif path == '/api/scene/extract':
            var = data.get('var'); sp = data.get('path'); idx = data.get('idx')
            scene = scene_of(var, sp) if var and sp else None
            if scene is None: self.out(400,'{"error":"scene not found"}'); return
            pers = persons_of(scene)
            try: idx = int(idx)
            except Exception: idx = 0
            if idx < 0 or idx >= len(pers): self.out(400,'{"error":"bad person idx"}'); return
            p = pers[idx]; pid = p.get('id') or ('Person'+str(idx))
            atom = next((a for a in scene.get('atoms',[]) if a.get('id')==pid and a.get('type')=='Person'), None)
            if atom is None: self.out(400,'{"error":"person atom not found"}'); return
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            tag = re.sub(r'[^A-Za-z0-9_\-]', '_', str(pid))[:40]
            out = os.path.join(CHAR_DIR, tag+'_'+stamp+'.json')
            with io.open(out,'w',encoding='utf-8') as f: json.dump({'atoms':[atom]},f,ensure_ascii=False,indent=2)
            deps = p.get('deps') or {}
            log_op('extract_person', '提取角色 '+str(pid)+' 从 '+str(sp), {'var':var,'path':sp,'saved':out,'person':pid,'idx':idx})
            self.out(200, json.dumps({'ok':True,'saved':out,'person':pid,'character':p.get('character'),
                'deps':{k:len(v) for k,v in deps.items()}},ensure_ascii=False))
        elif path == '/api/scene/delete':
            var = data.get('var'); sp = data.get('path')
            if not var or not sp: self.out(400,'{"error":"need var/path"}'); return
            item = {'var':var,'path':sp,'at':datetime.datetime.now().isoformat(timespec='seconds'),'source':'scene-card'}
            mf = LOCAL_DIR + '/deleted.json'
            try:
                arr = json.load(io.open(mf,encoding='utf-8'))
                if not isinstance(arr,list): arr = []
            except Exception: arr = []
            if not any(x.get('var')==var and x.get('path')==sp for x in arr):
                arr.append(item)
                io.open(mf,'w',encoding='utf-8').write(json.dumps(arr,ensure_ascii=False,indent=2))
            log_op('delete_scene_mark', '标记删除场景 '+str(var)+' / '+str(sp), {'var':var,'path':sp})
            self.out(200, json.dumps({'ok':True,'marked':len(arr),
                'note':'已记录删除意图; 原var包未改动, 真要移除请用内容治理的隔离区'},ensure_ascii=False))
        elif path == '/api/pack/copy':
            var = data.get('var'); sp = data.get('path'); name = (data.get('name') or '').strip()
            if not var or not name:
                self.out(400,'{"error":"need var/name"}'); return
            if vam_packer is None:
                self.out(500,'{"error":"vam_packer not importable"}'); return
            try:
                outdir = PACK_OUT if data.get('writeBack') else EXPORT_DIR
                r = vam_packer.make_package(ROOT, var, name, scene_rel=sp, out_dir=outdir, preview_root=PREVIEW if data.get('writeBack') else None, backup_dir=BACKUP_DIR, note='改名另存')
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'error':str(ex)}, ensure_ascii=False)); return
            log_op('pack_copy', '另存新包 '+str(r.get('uid')), {'src':var,'path':sp,'newName':name,'out':r.get('path')})
            self.out(200, json.dumps(r, ensure_ascii=False))
        elif path == '/api/pack/replace':
            var = data.get('var'); sp = data.get('path'); name = (data.get('name') or '').strip()
            idx = data.get('idx') or 0; src = data.get('source') or 'default'; vap = data.get('vap')
            if not var or not name:
                self.out(400,'{"error":"need var/name"}'); return
            if vam_packer is None:
                self.out(500,'{"error":"vam_packer not importable"}'); return
            try:
                idx = int(idx)
                if src == 'vap':
                    vp_pkg = data.get('vapPkg'); vp_entry = data.get('vapEntry')
                    if vp_pkg and vp_entry:
                        st_list = vam_packer.vap_storables(ROOT, vp_pkg, vp_entry); note = '换外观(来自 '+str(vp_pkg)+')'
                    elif vap and os.path.isfile(vap):
                        st_list = vam_packer.vap_file_storables(vap); note = '换外观(来自 .vap 文件)'
                    else:
                        self.out(400,'{"error":"vap file not found"}'); return
                else:
                    st_list = vam_packer.default_storables(ROOT); note = '换出厂默认角色'
                def _mut(obj, nm):
                    ps = [a for a in obj.get('atoms',[]) if a.get('type')=='Person']
                    if idx < 0 or idx >= len(ps):
                        raise ValueError('场景里没有第 '+str(idx+1)+' 个角色')
                    vam_packer.apply_storables(ps[idx], st_list)
                outdir = PACK_OUT if data.get('writeBack') else EXPORT_DIR
                r = vam_packer.make_package(ROOT, var, name, scene_rel=sp, mutate=_mut, out_dir=outdir, preview_root=PREVIEW if data.get('writeBack') else None, backup_dir=BACKUP_DIR, note=note)
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'error':str(ex)}, ensure_ascii=False)); return
            log_op('pack_replace', '换角色另存 '+str(r.get('uid')), {'src':var,'path':sp,'idx':idx,'source':src})
            self.out(200, json.dumps(r, ensure_ascii=False))
        elif path == '/api/pack/extract':
            var = data.get('var'); sp = data.get('path'); name = (data.get('name') or '').strip()
            idx = data.get('idx') or 0
            if not var or not name:
                self.out(400,'{"error":"need var/name"}'); return
            if vam_packer is None:
                self.out(500,'{"error":"vam_packer not importable"}'); return
            try:
                idx = int(idx)
                def _mut(obj, nm):
                    ps = [a for a in obj.get('atoms',[]) if a.get('type')=='Person']
                    if idx < 0 or idx >= len(ps):
                        raise ValueError('场景里没有第 '+str(idx+1)+' 个角色')
                    keep = ps[idx]
                    obj['atoms'] = [keep] + [a for a in obj.get('atoms',[]) if a.get('type')!='Person']
                outdir = PACK_OUT if data.get('writeBack') else EXPORT_DIR
                r = vam_packer.make_package(ROOT, var, name, scene_rel=sp, mutate=_mut, out_dir=outdir, preview_root=PREVIEW if data.get('writeBack') else None, backup_dir=BACKUP_DIR, note='提取单个角色')
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'error':str(ex)}, ensure_ascii=False)); return
            log_op('pack_extract', '提取角色成包 '+str(r.get('uid')), {'src':var,'path':sp,'idx':idx})
            self.out(200, json.dumps(r, ensure_ascii=False))
        elif path == '/api/vap/presets':
            pkg = data.get('pkg')
            if not pkg: self.out(400,'{"error":"need pkg"}'); return
            if vam_packer is None: self.out(500,'{"error":"vam_packer not importable"}'); return
            try:
                ents = vam_packer.vap_entries(ROOT, pkg)
                self.out(200, json.dumps({'ok':True,'pkg':pkg,'presets':ents},ensure_ascii=False))
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'error':str(ex)},ensure_ascii=False))
        elif path == '/api/pack/vap':
            var = data.get('var'); sp = data.get('path'); name = (data.get('name') or '').strip(); idx = data.get('idx') or 0
            if not var or not name: self.out(400,'{"error":"need var/name"}'); return
            if vam_packer is None: self.out(500,'{"error":"vam_packer not importable"}'); return
            try:
                outdir = PACK_OUT if data.get('writeBack') else EXPORT_DIR
                r = vam_packer.make_vap(ROOT, var, sp, idx, name, out_dir=outdir)
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'error':str(ex)},ensure_ascii=False)); return
            log_op('pack_vap', '导出独立vap '+str(r.get('name')), {'src':var,'path':sp,'idx':idx,'out':r.get('vap')})
            self.out(200, json.dumps(r,ensure_ascii=False))
        elif path == '/api/scene/use_character':
            sv = data.get('srcVar'); sp = data.get('srcPath')
            tv = data.get('targetVar'); tp = data.get('targetPath')
            si = data.get('srcIdx') or 0; ti = data.get('targetIdx') or 0
            name = (data.get('name') or '').strip() or ('换角色_' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
            def _bad(s):
                if not isinstance(s, str) or not s.strip() or '..' in s or re.match(r'^[A-Za-z]:', s) or s.startswith('\\'):
                    return True
                return False
            if _bad(sv) or _bad(sp) or _bad(tv) or _bad(tp):
                self.out(400, json.dumps({'ok': False, 'msg': 'var/path 参数非法'}, ensure_ascii=False)); return
            if not name or '..' in name or re.match(r'^[A-Za-z]:', name) or '/' in name or '\\' in name:
                self.out(400, json.dumps({'ok': False, 'msg': 'name 参数非法'}, ensure_ascii=False)); return
            if vam_packer is None:
                self.out(500, json.dumps({'ok': False, 'msg': 'vam_packer not importable'}, ensure_ascii=False)); return
            try:
                si = int(si); ti = int(ti)
                if si < 0 or ti < 0: raise ValueError('角色序号不能为负')
                srcObj = scene_of(sv, sp)
                if srcObj is None: raise ValueError('源场景不存在: ' + str(sv) + ' / ' + str(sp))
                srcPs = [a for a in (srcObj.get('atoms') or []) if isinstance(a, dict) and a.get('type') == 'Person']
                if si >= len(srcPs): raise ValueError('源场景没有第 ' + str(si+1) + ' 个角色')
                srcPerson = vam_packer._rewrite_obj(srcPs[si], sv)
                st_list = srcPerson.get('storables') or []
                srcChar = persons_of(srcObj)[si].get('character') if si < len(persons_of(srcObj)) else ''
                def _mut(tObj, tName):
                    tPs = [a for a in (tObj.get('atoms') or []) if isinstance(a, dict) and a.get('type') == 'Person']
                    if ti >= len(tPs): raise ValueError('目标场景没有第 ' + str(ti+1) + ' 个角色')
                    tPerson = dict(tPs[ti])
                    vam_packer.apply_storables(tPerson, st_list, reset_unlisted=False)
                    tPs[ti] = tPerson
                    tObj['atoms'] = tPs + [a for a in (tObj.get('atoms') or []) if not (isinstance(a, dict) and a.get('type') == 'Person')]
                r = vam_packer.make_package(ROOT, tv, name, scene_rel=tp, mutate=_mut,
                                            out_dir=EXPORT_DIR, note='一键换角色:源=' + str(sv))
                tObj0 = scene_of(tv, tp)
                tPersons = persons_of(tObj0) if tObj0 is not None else []
                targetChar = tPersons[ti].get('character') if ti < len(tPersons) else ''
                r['srcChar'] = srcChar; r['targetChar'] = targetChar
                log_op('scene_use_character', '一键换角色 ' + str(sv) + ' -> ' + str(tv),
                       {'srcVar': sv, 'srcPath': sp, 'srcIdx': si, 'targetVar': tv, 'targetPath': tp, 'targetIdx': ti, 'out': r.get('path')})
                self.out(200, json.dumps(r, ensure_ascii=False))
            except Exception as ex:
                self.out(400, json.dumps({'ok': False, 'msg': str(ex)}, ensure_ascii=False))
        elif path == '/api/index/build':
            started = start_build()
            self.out(200, json.dumps({'ok': True, 'started': started, 'status': index_status()}, ensure_ascii=False))
        elif path == '/api/scene/install_appearance':
            var = str(data.get('var') or ''); sp = str(data.get('path') or '')
            name = str(data.get('name') or '').strip()
            if name.lower().endswith('.vap'): name = name[:-4]
            if not var or not sp:
                self.out(400, json.dumps({'ok':False,'msg':'need var/path'},ensure_ascii=False)); return
            if ('..' in var or '/' in var or '\\' in var or re.match(r'^[A-Za-z]:[\\/]', var)) \
               or ('..' in sp or '\\' in sp or re.match(r'^[A-Za-z]:[\\/]', sp) or sp.startswith('/')):
                self.out(400, json.dumps({'ok':False,'msg':'bad var/path'},ensure_ascii=False)); return
            try: idx = int(data.get('idx') or 0)
            except Exception: idx = 0
            if vam_packer is None:
                self.out(500, json.dumps({'ok':False,'msg':'vam_packer not importable'},ensure_ascii=False)); return
            try:
                obj = scene_of(var, sp)
                if obj is None: raise ValueError('scene not found')
                ps = [a for a in obj.get('atoms',[]) if a.get('type')=='Person']
                if idx < 0 or idx >= len(ps): raise ValueError('bad person idx: '+str(idx))
                person = ps[idx]
                base = name or os.path.splitext(os.path.basename(sp))[0]
                safe = re.sub(r'[\\/:*?"<>|]', '_', base).strip().strip('.')[:80] or 'appearance'
                self_fixed = json.dumps(person, ensure_ascii=False).count('"SELF:/')
                rewritten = vam_packer._rewrite_obj(person, var)
                storables = (rewritten.get('storables') or []) if isinstance(rewritten, dict) else []
                character = next((s.get('character') for s in storables if isinstance(s,dict) and s.get('id') in ('geometry','appearance') and s.get('character')), '')
                payload = {'setUnlistedParamsToDefault': False, 'storables': storables}
                preset_dir = os.path.join(ROOT, 'Custom', 'Atom', 'Person', 'Appearance')
                if not os.path.isdir(preset_dir): os.makedirs(preset_dir, exist_ok=True)
                stem = 'Preset_' + safe
                out = os.path.join(preset_dir, stem + '.vap')
                if os.path.exists(out):
                    stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
                    k = 0
                    while True:
                        cand = os.path.join(preset_dir, stem + ('_' + stamp if k == 0 else '_' + stamp + '_' + str(k)) + '.vap')
                        if not os.path.exists(cand): out = cand; break
                        k += 1
                with io.open(out, 'w', encoding='utf-8') as f: json.dump(payload, f, ensure_ascii=False, indent=2)
                self.out(200, json.dumps({'ok':True,'vap':os.path.abspath(out),'name':safe,'character':character,
                    'storables':len(storables),'selfFixed':self_fixed},ensure_ascii=False))
            except Exception as e:
                self.out(400, json.dumps({'ok':False,'msg':str(e)},ensure_ascii=False))
        elif path == '/api/edited/add':
            if not vam_edited: self.out(400, json.dumps({'ok':False,'msg':'no edited module'})); return
            var = str(data.get('var') or ''); sp = str(data.get('path') or '')
            if not var:
                self.out(400, json.dumps({'ok':False,'msg':'need var'},ensure_ascii=False)); return
            vp = find_var(var)
            uid = 'Src.' + var
            try:
                size = os.path.getsize(vp) if vp else 0
                vam_edited.add_entry(DB, {'uid':uid,'src_var':var,'look_var':str(data.get('look') or ''),'kind':'source',
                                          'created':datetime.datetime.now().isoformat(timespec='seconds'),
                                          'path':vp or '','size':size,'note':'从卡片墙加入','scene_path':sp})
                self.out(200, json.dumps({'ok':True,'uid':uid,'size':size},ensure_ascii=False))
            except Exception as e:
                self.out(400, json.dumps({'ok':False,'msg':str(e)[:200]},ensure_ascii=False))
        elif path == '/api/edited/status':
            if not vam_edited: self.out(400, json.dumps({'ok':False,'msg':'no edited module'})); return
            uid = str(data.get('uid') or ''); act = str(data.get('action') or '')
            if act not in ('dismiss','restore'): self.out(400, json.dumps({'ok':False,'msg':'bad action'})); return
            ok = vam_edited.set_status(DB, uid, 'active' if act=='restore' else 'dismissed')
            self.out(200, json.dumps({'ok':ok},ensure_ascii=False))
        elif path == '/api/edited/reveal':
            uid = str(data.get('uid') or '')
            row = qdb('select path from edited_packages where uid=?', (uid,))
            fp = row[0][0] if row and row[0][0] and os.path.isfile(row[0][0]) else ''
            if not fp: self.out(400, json.dumps({'ok':False,'msg':'文件不存在: '+uid},ensure_ascii=False)); return
            try:
                import subprocess
                subprocess.Popen(['explorer','/select,',fp])
                self.out(200, json.dumps({'ok':True}))
            except Exception as e:
                self.out(400, json.dumps({'ok':False,'msg':str(e)[:200]},ensure_ascii=False))
        elif path == '/api/audio/strip_preview':
            if not vam_edited or vam_packer is None: self.out(400, json.dumps({'ok':False,'msg':'module missing'},ensure_ascii=False)); return
            var = str(data.get('var') or ''); sp = str(data.get('path') or '')
            obj = scene_of(var, sp)
            if obj is None: self.out(400, json.dumps({'ok':False,'msg':'scene not found'},ensure_ascii=False)); return
            urls, names, _plugs = vam_edited.collect_audio_refs(obj)
            vp = find_var(var)
            total, files = vam_edited.audio_size_estimate(vp or '', urls, names)
            self.out(200, json.dumps({'ok':True,'clips':len(urls),'names':len(names),'bytes':total,
                                     'files':files[:20]},ensure_ascii=False))
        elif path == '/api/audio/strip':
            if not vam_edited or vam_packer is None: self.out(400, json.dumps({'ok':False,'msg':'module missing'},ensure_ascii=False)); return
            var = str(data.get('var') or ''); sp = str(data.get('path') or '')
            name = (data.get('name') or '').strip()
            if not var or not sp: self.out(400, json.dumps({'ok':False,'msg':'need var/path'},ensure_ascii=False)); return
            try:
                def _mut(obj, nm):
                    removed = vam_edited.strip_audio_from_obj(obj)
                    if sum(removed.values()) == 0: raise ValueError('这个场景没有可剥离的音频引用')
                base = os.path.splitext(os.path.basename(sp))[0]
                if not name: name = base + '_无音频'
                outdir = PACK_OUT if data.get('writeBack') else EXPORT_DIR
                r = vam_packer.make_package(ROOT, var, name, scene_rel=sp, mutate=_mut, out_dir=outdir,
                                            preview_root=PREVIEW if data.get('writeBack') else None, backup_dir=BACKUP_DIR,
                                            note='剥离音频:源='+var)
                log_op('audio_strip', '剥离音频 → '+str(r.get('uid')), {'src':var,'path':sp})
                if vam_edited:
                    try:
                        opath = r.get('path') or ''
                        vam_edited.add_entry(DB, {'uid':r.get('uid'),'src_var':var,'look_var':'','kind':'strip',
                                                  'created':datetime.datetime.now().isoformat(timespec='seconds'),
                                                  'path':opath,'size':os.path.getsize(opath) if opath and os.path.isfile(opath) else 0,
                                                  'note':'无音频版'})
                    except Exception:
                        pass
                self.out(200, json.dumps(r,ensure_ascii=False))
            except Exception as ex:
                self.out(400, json.dumps({'ok':False,'msg':str(ex)[:200]},ensure_ascii=False))
        else: self.out(404,'no route')

if __name__=='__main__':
    import socket
    port = None
    for _p in range(8771, 8786):
        s = socket.socket()
        try:
            s.bind(('127.0.0.1', _p))
            port = _p
        except OSError:
            port = None
        finally:
            s.close()
        if port:
            break
    if not port:
        print('8771-8785 全部被占用, 无法启动'); raise SystemExit(1)
    _srv = ThreadingHTTPServer(('127.0.0.1', port), H)
    try:
        import atexit
        _pt = os.path.join(DATA, 'port.txt')
        with open(_pt, 'w') as _pf:
            _pf.write(str(port))
        def _cleanup_port():
            try:
                if os.path.isfile(_pt):
                    os.remove(_pt)
            except Exception:
                pass
        atexit.register(_cleanup_port)
        import signal as _sig
        def _graceful(*a):
            try:
                _srv.shutdown()
            except Exception:
                pass
        _SRV_HOLDER = {}
        for _sn in ('SIGTERM', 'SIGINT', 'CTRL_C_EVENT', 'CTRL_BREAK_EVENT'):
            try:
                _sig.signal(getattr(_sig, _sn), _graceful)
            except Exception:
                pass
    except Exception:
        pass
    print('VAM scene card browser v3 on http://127.0.0.1:%d' % port)
    if vam_edited:
        try: vam_edited.ensure_tables(DB)
        except Exception: pass
    print('game root:', ROOT)
    _need_build = not os.path.isfile(DB)
    if not _need_build:
        try:
            import sqlite3 as _sq
            _c = _sq.connect('file:' + DB.replace('\\', '/') + '?mode=ro', uri=True)
            _n = _c.execute('select count(*) from vars').fetchone()[0]
            _c.close()
            _need_build = (_n < 100)
        except Exception:
            _need_build = True
    if _need_build:
        print('varManager 数据库缺失或为空, 强制重建索引中(约 10 秒)…')
        os.environ['VAM_REBUILD'] = '1'  # 忽略旧的空缓存, 强制全量扫描
        try:
            if os.path.isfile(INDEX_CACHE):
                os.remove(INDEX_CACHE)
        except Exception:
            pass
        start_build()
    else:
        st=_replay_at_boot()
        _ensure_asset_index()
    try:
        _srv.serve_forever()
    except SystemExit:
        pass