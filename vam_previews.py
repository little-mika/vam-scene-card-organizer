# -*- coding: utf-8 -*-
"""预览图目录查询(由本地千问起草, 修正文件名前缀解析)。"""
import os, re

PREVIEW_CATS = ["scenes", "clothing", "hairstyle", "morphs", "pose", "looks", "skin", "assets"]
PREVIEW_LABELS = {"scenes": "场景", "clothing": "服装", "hairstyle": "发型", "morphs": "变形",
                  "pose": "姿势", "looks": "外观", "skin": "皮肤", "assets": "资产"}
_PREFIX = re.compile(r'^(?:' + '|'.join(PREVIEW_CATS) + r')\d{3}_')
IMG_EXT = ('.jpg', '.jpeg', '.png')

def find_uid_dir(preview_root, cat, uid):
    cat_path = os.path.join(preview_root, cat)
    if not os.path.isdir(cat_path):
        return None
    hit = None
    try:
        for entry in os.listdir(cat_path):
            if entry == uid and os.path.isdir(os.path.join(cat_path, entry)):
                return os.path.join(cat_path, entry)
            if hit is None and entry.lower() == (uid or '').lower():
                ep = os.path.join(cat_path, entry)
                if os.path.isdir(ep):
                    hit = ep
    except OSError:
        return None
    return hit

def pretty_name(fname, cat):
    name = os.path.splitext(fname)[0]
    stripped = _PREFIX.sub('', name)
    return stripped if stripped and stripped != name else name

def list_cat(preview_root, cat, uid, max_pics=40):
    res = {"cat": cat, "label": PREVIEW_LABELS.get(cat, cat), "count": 0, "pics": []}
    uid_dir = find_uid_dir(preview_root, cat, uid)
    if not uid_dir:
        return res
    try:
        files = [f for f in os.listdir(uid_dir) if f.lower().endswith(IMG_EXT)]
    except OSError:
        return res
    files.sort()
    res["count"] = len(files)
    res["pics"] = [{"file": f, "name": pretty_name(f, cat)} for f in files[:max_pics]]
    return res

def list_previews(preview_root, uid, max_pics=40):
    return [list_cat(preview_root, cat, uid, max_pics) for cat in PREVIEW_CATS]

def summarize(preview_root, uid):
    cats = list_previews(preview_root, uid, 1)
    total = sum(c["count"] for c in cats)
    return {"total": total, "cats_with_pics": sum(1 for c in cats if c["count"] > 0)}

if __name__ == '__main__':
    import tempfile, shutil
    root = tempfile.mkdtemp()
    try:
        pr = os.path.join(root, '___PreviewPics___')
        for cat in PREVIEW_CATS:
            os.makedirs(os.path.join(pr, cat))
        d = os.path.join(pr, 'scenes', 'Test.Uid.1')
        os.makedirs(d)
        open(os.path.join(d, 'scenes001_a.jpg'), 'w').close()
        open(os.path.join(d, 'scenes002_b c.png'), 'w').close()
        open(os.path.join(d, 'notes.txt'), 'w').close()
        d2 = os.path.join(pr, 'clothing', 'test.uid.1')
        os.makedirs(d2)
        open(os.path.join(d2, 'clothing001_x.jpg'), 'w').close()
        res = list_previews(pr, 'TEST.UID.1')
        assert len(res) == 8, res
        assert res[0]['count'] == 2, res[0]
        assert res[0]['pics'][0]['name'] == 'a', res[0]['pics']
        assert res[1]['count'] == 1 and res[1]['pics'][0]['name'] == 'x', res[1]
        s = summarize(pr, 'Test.Uid.1')
        assert s == {'total': 3, 'cats_with_pics': 2}, s
        print('VAM_PREVIEWS_OK')
    finally:
        shutil.rmtree(root, ignore_errors=True)
