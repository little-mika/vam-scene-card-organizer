# -*- coding: utf-8 -*-
"""Edited 台后端：操作台账 + 增量索引回放 + 音频剥离（只读原包，产物走 make_package）"""
import os, io, json, re, sqlite3, zipfile, datetime, collections

AUDIO_EXT = ('.mp3', '.wav', '.ogg', '.m4a', '.flac')
AUDIO_PLUGIN_HINTS = ('audioclip', 'audiosource', 'urlaudio', 'soundmanager', 'musicplayer', 'audiomanager', 'vrcaudio')

def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')

def ensure_tables(db_path):
    con = sqlite3.connect(db_path)
    con.execute("create table if not exists edited_packages(uid text primary key, src_var text, look_var text, kind text, created text, path text, size int, status text default 'active', note text, scene_path text)")
    con.execute("create table if not exists edit_events(at text, action text, uid text, detail text)")
    con.execute('create index if not exists ix_edited_src on edited_packages(src_var)')
    try:
        con.execute('alter table edited_packages add column scene_path text')
    except Exception:
        pass
    con.commit(); con.close()

def record_event(db_path, action, uid, detail=''):
    try:
        con = sqlite3.connect(db_path)
        con.execute('insert into edit_events values(?,?,?,?)', (_now(), action, uid, detail))
        con.commit(); con.close()
    except Exception:
        pass

def add_entry(db_path, entry):
    """entry: dict with uid/src_var/look_var/kind/path/size/note; upsert as active."""
    con = sqlite3.connect(db_path)
    con.execute('insert or replace into edited_packages(uid,src_var,look_var,kind,created,path,size,status,note,scene_path) values(?,?,?,?,?,?,?,?,?,?)',
                (entry['uid'], entry.get('src_var',''), entry.get('look_var',''), entry.get('kind','pack'),
                 entry.get('created') or _now(), entry.get('path',''), int(entry.get('size') or 0), 'active', entry.get('note',''), entry.get('scene_path','')))
    con.commit(); con.close()
    record_event(db_path, 'add', entry['uid'], entry.get('kind','pack'))

def set_status(db_path, uid, status):
    con = sqlite3.connect(db_path)
    cur = con.execute('update edited_packages set status=? where uid=?', (status, uid))
    con.commit(); n = cur.rowcount; con.close()
    record_event(db_path, status, uid, 'rows=%d' % n)
    return n > 0

def list_entries(db_path, include_dismissed=False):
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    sql = 'select * from edited_packages'
    if not include_dismissed:
        sql += " where status!='dismissed'"
    sql += ' order by created desc'
    rows = [dict(r) for r in con.execute(sql)]
    con.close()
    return rows

def stats(db_path):
    con = sqlite3.connect(db_path)
    act = con.execute("select count(*), coalesce(sum(size),0) from edited_packages where status='active'").fetchone()
    dis = con.execute("select count(*) from edited_packages where status='dismissed'").fetchone()
    ev = con.execute('select count(*) from edit_events').fetchone()
    con.close()
    return {'active': act[0], 'bytes': act[1], 'dismissed': dis[0], 'events': ev[0]}

# ---------- audio strip ----------

def _is_audio_plugin_id(pid):
    p = str(pid or '').lower()
    return any(h in p for h in AUDIO_PLUGIN_HINTS)

def collect_audio_refs(obj):
    """返回 (clip_urls:set, trigger_names:set, plugin_nodes:[(parent_list,index)])。纯遍历,不改对象。"""
    urls = set(); names = set(); plugs = []
    def walk(o, parent=None, key=None):
        if isinstance(o, dict):
            t = o.get('type')
            if isinstance(t, str) and _is_audio_plugin_id(t) and t.lower() != 'person':
                if parent is not None and key is not None:
                    plugs.append((parent, key, t))
            tn = o.get('transformNodeName')
            if isinstance(tn, str) and _is_audio_plugin_id(tn):
                if parent is not None and key is not None:
                    plugs.append((parent, key, tn))
            for k, v in list(o.items()):
                if k in ('url', 'audioClip') and isinstance(v, str) and v.lower().endswith(AUDIO_EXT):
                    urls.add(v)
                if k == 'displayName' and isinstance(v, str) and ':' in v and v.lower().endswith(AUDIO_EXT):
                    names.add(v)
                if k == 'name' and isinstance(v, str) and v.lower().endswith(AUDIO_EXT):
                    names.add(v)
                walk(v, o, k)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, o, i)
    walk(obj)
    return urls, names, plugs

def strip_audio_from_obj(obj):
    """就地删除音频引用与音频插件节点, 返回移除统计。"""
    removed = {'urls': 0, 'names': 0, 'plugins': 0, 'clips': 0, 'sounds': 0}
    def clean_scalars(o):
        if isinstance(o, dict):
            for k in list(o.keys()):
                v = o[k]
                if k in ('url', 'audioClip') and isinstance(v, str) and v.lower().endswith(AUDIO_EXT):
                    o[k] = ''; removed['urls'] += 1
                elif k == 'audioClips' and isinstance(v, list):
                    nv = [x for x in v if not (isinstance(x, str) and x.lower().endswith(AUDIO_EXT))]
                    removed['clips'] += len(v) - len(nv); o[k] = nv
                elif k == 'Sounds' and isinstance(v, list):
                    nv = [x for x in v if not (isinstance(x, str) and x.lower().endswith(AUDIO_EXT))]
                    removed['sounds'] += len(v) - len(nv); o[k] = nv
                else:
                    clean_scalars(v)
        elif isinstance(o, list):
            for x in o: clean_scalars(x)
    clean_scalars(obj)
    def drop_plugins(o):
        if isinstance(o, dict):
            for k, v in list(o.items()):
                if isinstance(v, list):
                    keep = []
                    for x in v:
                        if isinstance(x, dict) and (
                                _is_audio_plugin_id(x.get('type')) and x.get('type') not in (None, 'Person')
                            ):
                            removed['plugins'] += 1; continue
                        drop_plugins(x); keep.append(x)
                    o[k] = keep
        elif isinstance(o, list):
            for x in o: drop_plugins(x)
    if isinstance(obj, dict) and isinstance(obj.get('atoms'), list):
        keep = []
        for a in obj['atoms']:
            if isinstance(a, dict) and _is_audio_plugin_id(a.get('type')):
                removed['plugins'] += 1; continue
            drop_plugins(a); keep.append(a)
        obj['atoms'] = keep
    else:
        drop_plugins(obj)
    return removed

def scan_scene_bytes(data_bytes):
    """data_bytes: scene json bytes. 返回 (obj, urls, names)."""
    obj = json.loads(data_bytes.decode('utf-8-sig', 'ignore'))
    urls, names, _ = collect_audio_refs(obj)
    return obj, urls, names

def audio_size_estimate(var_path, urls, names):
    """按 zip 内实际条目大小估算可省字节。urls 可能是 SELF:/Custom/Sounds/x.mp3 或裸文件名。"""
    total = 0; found = []
    try:
        with zipfile.ZipFile(var_path) as z:
            infos = {i.filename.replace(chr(92), '/'): i.file_size for i in z.infolist()}
            lower_map = {}
            for fn, sz in infos.items():
                low = fn.lower()
                if low.endswith(AUDIO_EXT):
                    lower_map.setdefault(os.path.basename(low), []).append((fn, sz))
                    lower_map.setdefault(low, []).append((fn, sz))
            seen = set()
            for u in list(urls) + list(names):
                s = str(u).replace(chr(92), '/')
                if s.upper().startswith('SELF:/'): s = s[6:]
                if ':' in s and '/' not in s and not s.lower().endswith(AUDIO_EXT):
                    s = s.split(':', 1)[1]
                cands = [s, os.path.basename(s)]
                for c in cands:
                    for hit in lower_map.get(c.lower(), []) or []:
                        if hit[0] not in seen:
                            seen.add(hit[0]); total += hit[1]; found.append(hit[0])
    except Exception:
        pass
    return total, found

# ---------- 隔离区类型分区 ----------

CAT_LABELS=[('scene','场景包'),('looks','角色外观'),('clothing','服装'),('hair','发型'),('morphs','Morph'),
            ('audio','音频/插件'),('edited','自制(Edited)'),('other','其他')] 

def classify_pkg(db_path, pkg):
    try:
        import sqlite3
        con=sqlite3.connect('file:'+db_path.replace(chr(92),'/')+'?mode=ro',uri=True)
        r=con.execute('select atomType from scenes where varName=? limit 1',(pkg,)).fetchone()
        row=con.execute('select varName from vars where varName=?',(pkg,)).fetchone()
        arow=con.execute('select cat from asset_scenes where ref=? limit 1',(pkg,)).fetchone() if True else None
        con.close()
    except Exception:
        r=None; row=None; arow=None
    low=pkg.lower()
    if low.startswith('edited.'): return 'edited'
    if r: return 'scene'
    # asset_scenes has no cat column; use preview dirs naming heuristics instead
    if any(k in low for k in ('_vap','appearance','preset')) or '.looks.' in low: return 'looks'
    if 'cloth' in low or 'outfit' in low or 'dress' in low: return 'clothing'
    if 'hair' in low: return 'hair'
    if 'morph' in low: return 'morphs'
    if any(k in low for k in ('audio','sound','music','plugin')): return 'audio'
    return 'other'

def group_quarantine(db_path, items):
    groups={}
    for it in items:
        c=it.get('cat') or classify_pkg(db_path, it.get('pkg',''))
        groups.setdefault(c,[]).append(it)
    order=[k for k,_ in CAT_LABELS if k in groups]
    out=[{'cat':k,'label':dict(CAT_LABELS)[k],'items':groups[k],
          'bytes':sum(int(x.get('size') or 0) for x in groups[k])} for k in order]
    return out
