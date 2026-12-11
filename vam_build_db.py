# -*- coding: utf-8 -*-
"""从 .var 包重建 varManager 兼容的 sqlite 索引。

不需要原版 varManager: 直接读 ___VarTidied___ 下每个 .var 的 meta.json, 生成
vars / scenes / dependencies 三张表, 写到工具目录的 varManager.db。
"""
import os, io, json, sqlite3, datetime, zipfile

try:
    import vam_index
except Exception:
    vam_index = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS vars (
  varName TEXT PRIMARY KEY, creatorName TEXT, fsize INTEGER,
  dependencyCnt INTEGER, installed INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS scenes (
  ID INTEGER PRIMARY KEY AUTOINCREMENT, varName TEXT, atomType TEXT,
  previewPic TEXT, scenePath TEXT, isPreset INTEGER DEFAULT 0, isLoadable INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS dependencies (
  varName TEXT, dependency TEXT
);
CREATE INDEX IF NOT EXISTS ix_scenes_var ON scenes(varName);
CREATE INDEX IF NOT EXISTS ix_scenes_type ON scenes(atomType);
CREATE INDEX IF NOT EXISTS ix_dep_dep ON dependencies(dependency);
"""

def _pics_of(preview_root, uid):
    d = os.path.join(preview_root, 'scenes', uid)
    if not os.path.isdir(d):
        return []
    return sorted(f for f in os.listdir(d)
                  if f.lower().endswith(('.jpg', '.jpeg', '.png')))

def _norm(s):
    return ''.join(ch for ch in (s or '').lower() if ch.isalnum())

def pick_pic(pics, scene_path, used):
    if not pics:
        return None
    if len(pics) == 1:
        return pics[0]
    want = _norm(os.path.splitext(os.path.basename(scene_path or ''))[0])
    for p in pics:
        if p in used:
            continue
        if want and want in _norm(p):
            used.add(p)
            return p
    for p in pics:
        if p not in used:
            used.add(p)
            return p
    return pics[0]

def build(tidied_dir, db_path, preview_root, cache_path=None, log=None, force=False):
    """扫描包并写库。返回统计 dict。"""
    log = log or (lambda s: None)
    idx = None
    if cache_path and not force:
        idx = vam_index.load_index(cache_path) if vam_index else None
    if idx is None:
        if not vam_index:
            raise RuntimeError('vam_index 模块不可用')
        log('开始扫描包…')
        idx = vam_index.build_index(tidied_dir, log=log)
        if cache_path:
            vam_index.save_index(idx, cache_path)
    vars_map = idx.get('vars') or {}
    tmp = db_path + '.tmp'
    if os.path.exists(tmp):
        try: os.remove(tmp)
        except Exception: pass
    con = sqlite3.connect(tmp)
    con.executescript(SCHEMA)
    nv = ns = nd = 0
    for uid, rec in vars_map.items():
        if not uid:
            continue
        deps = rec.get('deps') or []
        con.execute('INSERT OR REPLACE INTO vars(varName,creatorName,fsize,dependencyCnt,installed) VALUES(?,?,?,?,1)',
                    (uid, rec.get('creator') or '', int(rec.get('size') or 0), len(deps)))
        nv += 1
        for d in deps:
            con.execute('INSERT INTO dependencies(varName,dependency) VALUES(?,?)', (uid, d))
            nd += 1
        scenes = rec.get('scenes') or []
        pics = _pics_of(preview_root, uid)
        used = set()
        for sp in scenes:
            pic = pick_pic(pics, sp, used)
            con.execute('INSERT INTO scenes(varName,atomType,previewPic,scenePath,isPreset,isLoadable) VALUES(?,?,?,?,0,1)',
                        (uid, 'scenes', pic, sp))
            ns += 1
    con.commit()
    con.execute('VACUUM')
    con.commit()
    con.close()
    if os.path.exists(db_path):
        try: os.remove(db_path)
        except Exception: pass
    os.replace(tmp, db_path)
    stats = {'vars': nv, 'scenes': ns, 'deps': nd, 'db': db_path,
             'builtAt': datetime.datetime.now().isoformat(timespec='seconds')}
    log('索引完成: ' + json.dumps(stats, ensure_ascii=False))
    return stats

if __name__ == '__main__':
    ROOT = r'E:\vamjxm12203'
    here = os.path.dirname(os.path.abspath(__file__))
    st = build(os.path.join(ROOT, '___VarTidied___'), os.path.join(here, 'varManager.db'),
               os.path.join(ROOT, '___PreviewPics___'), os.path.join(here, 'index.json'),
               log=print)
    print('BUILD_DB_OK', json.dumps(st, ensure_ascii=False))
