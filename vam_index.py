import os
import json
import zipfile
import tempfile
import time
import shutil

def read_var_meta(path):
    try:
        with zipfile.ZipFile(path, 'r') as zf:
            meta_json = zf.read('meta.json').decode('utf-8-sig')
            meta = json.loads(meta_json)
            names = zf.namelist()
    except Exception as e:
        uid = os.path.basename(path)[:-4] if path.lower().endswith('.var') else os.path.basename(path)
        return {
            "uid": uid,
            "creator": "",
            "name": "",
            "size": os.path.getsize(path),
            "contents": [],
            "deps": [],
            "scenes": [],
            "has_scene": False,
            "error": str(e)
        }
    
    uid = os.path.basename(path)[:-4] if path.lower().endswith('.var') else os.path.basename(path)
    creator = meta.get("creatorName", "")
    name = meta.get("name", "")
    contents = meta.get("contentList") or []
    if not isinstance(contents, list):
        contents = []
    _d = meta.get("dependencies") or {}
    _acc = set()
    if isinstance(_d, dict):
        for _k, _v in _d.items():
            _acc.add(str(_k))
            if isinstance(_v, dict):
                _sub = _v.get("dependencies") or {}
                if isinstance(_sub, dict):
                    for _k2 in _sub.keys():
                        _acc.add(str(_k2))
    elif isinstance(_d, list):
        for _k in _d:
            _acc.add(str(_k))
    deps = sorted(_acc)
    def _sc(x):
        return isinstance(x, str) and x.lower().startswith("saves/scene/") and x.lower().endswith(".json")
    scenes = sorted(set([c for c in contents if _sc(c)] + [n for n in names if _sc(n)]))
    has_scene = bool(scenes)
    
    return {
        "uid": uid,
        "creator": creator,
        "name": name,
        "size": os.path.getsize(path),
        "contents": contents,
        "deps": deps,
        "scenes": scenes,
        "has_scene": has_scene,
        "error": None
    }

def iter_packages(tidied_dir):
    for root, _, files in os.walk(tidied_dir):
        for f in sorted(files):
            if f.lower().endswith('.var'):
                yield os.path.join(root, f)

def build_index(tidied_dir, log=None):
    if log is None:
        log = print
    idx = {"vars": {}, "built_at": time.time(), "stats": {"total": 0, "with_scene": 0, "errors": 0, "total_size": 0}}
    seen_uids = set()
    
    for i, path in enumerate(iter_packages(tidied_dir)):
        meta = read_var_meta(path)
        uid = meta["uid"]
        if uid in seen_uids:
            log(f"Warning: Duplicate UID '{uid}' found at {path}")
            continue
        seen_uids.add(uid)
        idx["vars"][uid] = {k: v for k, v in meta.items() if k != "uid"}
        idx["stats"]["total"] += 1
        idx["stats"]["total_size"] += meta["size"]
        if meta["has_scene"]:
            idx["stats"]["with_scene"] += 1
        if meta["error"]:
            idx["stats"]["errors"] += 1
        if i % 500 == 0:
            log(f"Processed {i} packages")
    
    return idx

def save_index(idx, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(idx, f, ensure_ascii=False, indent=2)

def load_index(path, max_age=None):
    try:
        stat = os.stat(path)
        if max_age is not None and time.time() - stat.st_mtime > max_age:
            return None
        with open(path, 'r', encoding='utf-8') as f:
            idx = json.load(f)
        if "vars" not in idx or "stats" not in idx:
            return None
        return idx
    except Exception:
        return None

if __name__ == '__main__':
    tmpdir = tempfile.mkdtemp()
    try:
        # 创建3个假的 .var 文件
        def create_var(path, meta_data):
            with zipfile.ZipFile(path, 'w') as zf:
                zf.writestr('meta.json', json.dumps(meta_data, ensure_ascii=False))
        
        # 正常 var
        create_var(os.path.join(tmpdir, "test1.var"), {
            "packageName": "!Test.Test1",
            "creatorName": "TestCreator",
            "contentList": [
                "Saves/scene/Test/Test.json",
                "Custom/Atom/Person/Textures/Test"
            ],
            "dependencies": {}
        })
        
        # 有依赖的 var
        create_var(os.path.join(tmpdir, "test2.var"), {
            "packageName": "!Test.Test2",
            "creatorName": "TestCreator",
            "contentList": [
                "Custom/Atom/Person/Textures/Test2"
            ],
            "dependencies": {"!Test.Test1": {}}
        })
        
        # 坏掉的 meta.json
        create_var(os.path.join(tmpdir, "test3.var"), {
            "packageName": "!Test.Test3",
            "creatorName": "TestCreator",
            "contentList": [
                "Custom/Atom/Person/Textures/Test3"
            ],
            "dependencies": {}
        })
        # 手动写入坏掉的 meta.json
        with zipfile.ZipFile(os.path.join(tmpdir, "test3.var"), 'a') as zf:
            zf.writestr('meta.json', '{"invalid": json}')
        
        idx = build_index(tmpdir)
        assert idx["stats"]["total"] == 3
        assert idx["stats"]["with_scene"] == 1
        assert idx["stats"]["errors"] == 1
        assert idx["vars"]["!Test.Test1"]["deps"] == []
        assert idx["vars"]["!Test.Test2"]["deps"] == ["!Test.Test1"]
        assert all(s.endswith(".json") for s in idx["vars"]["!Test.Test1"]["scenes"])
        print("VAM_INDEX_OK")
    finally:
        shutil.rmtree(tmpdir)
