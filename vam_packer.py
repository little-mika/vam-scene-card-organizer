# -*- coding: utf-8 -*-
"""VaM 新包引擎: 把源 .var 重打成 AddonPackages/Edited.<新名>.1.var。

设计原则(用户拍板):
  - 永远不修改原包; 改名/换角色/提取 都是"生成新包"。
  - 新包 creatorName 固定 'Edited', 包名 Edited.<新名>.1。
  - 原包的 "SELF:/" 引用属于原包, 搬进新包必须改写成源包 uid, 否则资产丢失。
  - 依赖清单 = 原 meta 依赖 ∪ 新包文本里真实出现的包引用(不含源包自身)。
  - 场景同名 .jpg 复制到 ___PreviewPics___/scenes/<新uid>/ 供卡片墙出图。
"""
import io
import json
import os
import zipfile
import shutil
import datetime

import vam_refs

TEXT_SUFFIXES = ('.json', '.vap', '.txt', '.cs', '.cslist')
APPEARANCE_IDS = ('geometry', 'skin', 'irises', 'sclera')


def _decode(data):
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        try:
            return data.decode('utf-8-sig')
        except UnicodeDecodeError:
            return None


def _read_json(path):
    with io.open(path, encoding='utf-8-sig') as f:
        return json.load(f)


def default_storables(root):
    """VaM 出厂默认角色的 Person storables(来自 MeshedVR/default.json)。"""
    p = os.path.join(root, 'Saves', 'scene', 'MeshedVR', 'default.json')
    if not os.path.isfile(p):
        raise FileNotFoundError('找不到出厂默认场景: ' + p)
    d = _read_json(p)
    for a in d.get('atoms', []):
        if a.get('type') == 'Person':
            return a.get('storables') or []
    raise RuntimeError('default.json 里没有 Person atom')


def vap_storables(path):
    d = _read_json(path)
    if isinstance(d, list):
        return d
    return d.get('storables') or []


def apply_storables(person, storables, reset_unlisted=False):
    """按 storable id 把外观写进 Person atom; reset_unlisted 时清掉 vap 未提供的外观项。"""
    cur = person.get('storables')
    if not isinstance(cur, list):
        cur = []
        person['storables'] = cur
    by_id = {}
    for i, s in enumerate(cur):
        k = s.get('id') if isinstance(s, dict) else None
        if k is not None:
            by_id[k] = i
    for s in storables:
        if not isinstance(s, dict):
            continue
        k = s.get('id')
        if k in by_id:
            cur[by_id[k]] = s
        else:
            by_id[k] = len(cur)
            cur.append(s)
    if reset_unlisted:
        keep = set(s.get('id') for s in storables if isinstance(s, dict))
        person['storables'] = [s for s in cur
                               if not (isinstance(s, dict) and s.get('id') in APPEARANCE_IDS
                                       and s.get('id') not in keep)]
    return person


def _find_var_file(root, uid):
    for c in (os.path.join(root, 'AddonPackages', '___VarsLink___', uid + '.var'),
              os.path.join(root, 'AddonPackages', uid + '.var')):
        if os.path.isfile(c):
            return c
    return None

def _rewrite_obj(obj, uid):
    t = json.dumps(obj, ensure_ascii=False)
    t, _ = vam_refs.rewrite_self(t, uid)
    return json.loads(t)

def vap_entries(root, uid):
    """列出外观包里所有 .vap 预设(entry/name)。"""
    vp = _find_var_file(root, uid)
    if not vp:
        return []
    out = []
    with zipfile.ZipFile(vp) as z:
        for n in z.namelist():
            if n.lower().endswith('.vap') and not n.endswith('/'):
                out.append({'entry': n, 'name': os.path.basename(n)})
    return out

def vap_file_storables(path):
    """读取独立 .vap 文件的 storables (原单参数 vap_storables 被下面同名函数覆盖)。"""
    d = _read_json(path)
    if isinstance(d, list):
        return d
    return d.get('storables') or []


def vap_storables(root, uid, entry):
    """读外观包里一个 .vap 的 storables,并把 SELF 改写为外观包 uid。"""
    vp = _find_var_file(root, uid)
    if not vp:
        raise FileNotFoundError('找不到外观包: ' + str(uid))
    with zipfile.ZipFile(vp) as z:
        data = z.read(entry).decode('utf-8-sig')
    obj = json.loads(data)
    st = obj.get('storables') if isinstance(obj, dict) else obj
    return [_rewrite_obj(s, uid) for s in (st or []) if isinstance(s, dict)]

def make_vap(root, src_uid, scene_rel, idx, name, out_dir=None):
    """把场景里第 idx 个 Person 导出为独立 .vap (SELF 改写为源包 uid)。"""
    name = (name or '').strip()
    if not name:
        raise ValueError('vap 名字不能为空')
    for c in '\\/:*?"<>|':
        if c in name:
            raise ValueError('vap 名字含非法字符: ' + name)
    if not name.lower().endswith('.vap'):
        name += '.vap'
    vp = _find_var_file(root, src_uid)
    if not vp:
        raise FileNotFoundError('找不到源包: ' + str(src_uid))
    with zipfile.ZipFile(vp) as z:
        m = next((n for n in z.namelist() if n.lower() == (scene_rel or '').lower()), None)
        if m is None and scene_rel:
            tail = scene_rel.lower().split('/')[-1]
            m = next((n for n in z.namelist() if n.lower().endswith(tail)), None)
        if m is None:
            raise FileNotFoundError('场景不在包内: ' + str(scene_rel))
        obj = json.loads(z.read(m).decode('utf-8', 'ignore'))
    ps = [a for a in obj.get('atoms', []) if a.get('type') == 'Person']
    try:
        idx = int(idx)
    except Exception:
        idx = 0
    if idx < 0 or idx >= len(ps):
        raise ValueError('场景里没有第 ' + str(idx + 1) + ' 个角色')
    atom = ps[idx]
    storables = [_rewrite_obj(s, src_uid) for s in (atom.get('storables') or []) if isinstance(s, dict)]
    text = json.dumps(storables, ensure_ascii=False)
    text, self_fixed = vam_refs.rewrite_self(text, src_uid)
    deps = [d for d in vam_refs.collect_deps(text) if d != src_uid]
    out_dir = out_dir or os.path.join(root, 'AddonPackages')
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    out = os.path.join(out_dir, name)
    if os.path.exists(out):
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        out = os.path.join(out_dir, os.path.splitext(name)[0] + '_' + stamp + '.vap')
    payload = {'setUnlistedParamsToDefault': False, 'storables': json.loads(text)}
    with io.open(out, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    geom = next((s.get('character') for s in storables if s.get('id') in ('geometry', 'appearance') and s.get('character')), '')
    return {'ok': True, 'vap': out, 'name': os.path.basename(out), 'character': geom,
            'deps': len(deps), 'selfFixed': self_fixed, 'storables': len(storables)}

def _scene_name(name):
    return name.replace('\\', '/').lower()


def find_scene_entries(names, scene_rel=None):
    out = []
    for n in names:
        low = _scene_name(n)
        if not low.endswith('.json') or 'saves/scene/' not in low:
            continue
        if scene_rel and low != _scene_name(scene_rel):
            continue
        out.append(n)
    return out


def make_package(root, src_uid, new_name, scene_rel=None, mutate=None,
                 out_dir=None, preview_root=None, note='', backup_dir=None):
    """生成新包。mutate(scene_obj, entry_name) 可就地改场景; 返回结果信息 dict。"""
    new_name = (new_name or '').strip()
    if not new_name:
        raise ValueError('新包名不能为空')
    for c in '\\/:*?"<>|':
        if c in new_name:
            raise ValueError('新包名含非法字符: ' + new_name)
    dst_uid = 'Edited.' + new_name + '.1'
    src = _find_var_file(root, src_uid)
    if not src:
        raise FileNotFoundError('找不到源包: ' + src_uid)
    out_dir = out_dir or os.path.join(root, 'AddonPackages')
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    out = os.path.join(out_dir, dst_uid + '.var')
    backup = None
    if os.path.exists(out):
        if backup_dir:
            if not os.path.isdir(backup_dir):
                os.makedirs(backup_dir)
            stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
            backup = os.path.join(backup_dir, dst_uid + '.' + stamp + '.var.bak')
            shutil.move(out, backup)
        else:
            raise FileExistsError('目标包已存在, 请换个名字: ' + dst_uid)

    zf = zipfile.ZipFile(src)
    names = zf.namelist()
    lower_map = dict((_scene_name(n), n) for n in names)
    meta = json.loads(zf.read('meta.json').decode('utf-8-sig'))
    deps = set(meta.get('dependencies') or [])
    self_fixed = 0
    scenes_done = 0
    targets = find_scene_entries(names, scene_rel)
    preview_entry = lower_map.get(_scene_name(targets[0])[:-5] + '.jpg') if targets else None

    tmp = out + '.tmp'
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as wz:
        for n in names:
            if n.endswith('/'):
                continue
            low = _scene_name(n)
            if low == 'meta.json':
                continue
            data = zf.read(n)
            text = _decode(data) if low.endswith(TEXT_SUFFIXES) else None
            if text is not None and 'saves/scene/' in low and low.endswith('.json') and mutate is not None:
                if not scene_rel or low == _scene_name(scene_rel):
                    obj = json.loads(text)
                    mutate(obj, n)
                    text = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
                    if preview_entry is None and low.endswith('.json'):
                        preview_entry = lower_map.get(low[:-5] + '.jpg')
            if text is not None:
                text, cnt = vam_refs.rewrite_self(text, src_uid)
                self_fixed += cnt
                got = [d for d in vam_refs.collect_deps(text) if d != src_uid]
                deps.update(got)
                if low.endswith('.json') and 'saves/scene/' in low:
                    scenes_done += 1
                data = text.encode('utf-8')
            wz.writestr(n, data)
        nm = dict(meta)
        nm['creatorName'] = 'Edited'
        nm['packageName'] = new_name
        old_desc = (meta.get('description') or '').strip()
        tag = '[Edited] 由 %s 派生' % src_uid + (('; ' + note) if note else '')
        nm['description'] = (old_desc + ' | ' + tag) if old_desc else tag
        nm['dependencies'] = sorted(deps)
        wz.writestr('meta.json', json.dumps(nm, ensure_ascii=False, indent=2).encode('utf-8'))
    zf.close()
    os.replace(tmp, out)

    if preview_entry and preview_root:
        try:
            pb = zipfile.ZipFile(src).read(preview_entry)
            pdir = os.path.join(preview_root, dst_uid)
            if not os.path.isdir(pdir):
                os.makedirs(pdir)
            with open(os.path.join(pdir, os.path.basename(preview_entry)), 'wb') as f:
                f.write(pb)
        except Exception:
            pass
    return {'ok': True, 'uid': dst_uid, 'path': out, 'backup': backup, 'scenes': scenes_done,
            'selfFixed': self_fixed, 'deps': len(deps), 'entries': len(names) - 1}
