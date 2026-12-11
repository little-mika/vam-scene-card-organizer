# -*- coding: utf-8 -*-
"""asset -> scenes full-text backref index (asset_scenes table).

场景 json 里资产引用写作 "UID:/路径"（含 .latest 等别名，且 VaM 保存的 json 是 pretty-print，
冒号前后可能带空格），meta.dependencies 不记这个。所以全量扫描每个场景卡 json 原文收集引用，
写进 varManager.db 的 asset_scenes 表：(ref TEXT PRIMARY KEY, cnt INTEGER, scenes TEXT)。
scenes 存 [{"var","path"}] JSON。.latest 别名若链接目录能唯一匹配到真实版本包，额外记一份真实名键。
"""
import os, re, json, time, zipfile, sqlite3

REF_RE = re.compile(r'"([^"]{3,150}?)\s*:\s*/')

def extract_refs(text):
    out = set()
    for seg in REF_RE.findall(text):
        if seg == 'SELF':
            continue
        if '.' in seg and '/' not in seg and chr(92) not in seg:
            out.add(seg)
    return out

def scan(tidied_dir, db_path, pkg_dir=None, log=None, progress=None, limit=None):
    log = log or (lambda s: None)
    t0 = time.time()
    con = sqlite3.connect(db_path, timeout=60)
    con.executescript('CREATE TABLE IF NOT EXISTS asset_scenes(ref TEXT PRIMARY KEY, cnt INTEGER DEFAULT 0, scenes TEXT);')
    rows = con.execute("select varName,scenePath from scenes where atomType='scenes'").fetchall()
    if limit:
        rows = rows[:limit]
    con.execute('delete from asset_scenes')
    con.commit()
    agg = {}
    done = miss = 0
    # 一次 walk 建立 uid -> 路径 全表(链接目录优先,tidied 兜底)
    path_of = {}
    for base_dir in ([pkg_dir, tidied_dir] if pkg_dir else [tidied_dir]):
        if not base_dir or not os.path.isdir(base_dir):
            continue
        for root, _, files in os.walk(base_dir):
            for f in files:
                if f.lower().endswith('.var'):
                    u = f[:-4]
                    if u not in path_of:
                        path_of[u] = os.path.join(root, f)
    latest_map = {}
    for u in list(path_of):
        dot = u.rfind('.')
        if dot > 0 and u[dot+1:].isdigit():
            latest_map.setdefault(u[:dot], []).append(u)
    for i, (var, sp) in enumerate(rows):
        pp = path_of.get(var)
        if not pp or not os.path.isfile(pp):
            miss += 1
            continue
        try:
            with zipfile.ZipFile(pp) as z:
                data = z.read(sp).decode('utf-8', 'ignore')
        except Exception:
            miss += 1
            continue
        done += 1
        for uid in extract_refs(data):
            agg.setdefault(uid, set()).add((var, sp))
            if uid.endswith('.latest'):
                cands = latest_map.get(uid[:-7]) or []
                if len(cands) == 1:
                    agg.setdefault(cands[0], set()).add((var, sp))
        if progress and i % 200 == 0:
            progress(i, len(rows), round(time.time() - t0, 1))
    n = 0
    for ref, sset in agg.items():
        payload = [{'var': v, 'path': p} for v, p in sorted(sset)]
        con.execute('INSERT OR REPLACE INTO asset_scenes(ref,cnt,scenes) VALUES(?,?,?)',
                    (ref, len(payload), json.dumps(payload, ensure_ascii=False)))
        n += 1
    con.commit()
    con.close()
    st = {'scanned': done, 'missing': miss, 'refs': n, 'secs': round(time.time() - t0, 1)}
    log('asset_scenes done: ' + json.dumps(st, ensure_ascii=False))
    return st

if __name__ == '__main__':
    sample = '"SupaRioAmateur.Anaconda_Outfit.latest:/x" "SELF :/y" "MacGruber.Life.13 : /z" "no_dot:/w" "has slash/inside.1:/v"'
    t = extract_refs(sample)
    assert t == set(['SupaRioAmateur.Anaconda_Outfit.latest', 'MacGruber.Life.13']), t
    print('EXTRACT_OK')
