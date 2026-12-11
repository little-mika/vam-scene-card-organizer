# -*- coding: utf-8 -*-
"""VaM 引用改写工具: 把包内 "SELF:/" 引用改写成 "<源包uid>:/", 并收集外部依赖 uid。

纯标准库, 供新包引擎(Edited.<新名>.1.var)搬包时使用:
  - 原包里的 "SELF:/..." 只在本包名下有效, 一旦场景/外观被搬进新包, 必须改写成源包 uid,
    否则 VaM 会去新包里找资产, 找不到就是白模/丢贴图。
  - 已改写的文本再调用一次是幂等的(返回 0 次替换)。
"""
import re

_UID_DEP = re.compile(r'"([^"/\\]+\.\d+):/')
_UID_RULE = re.compile(r'^[^"/\\]+\.\d+$')


def rewrite_self(text, uid):
    """把 text 里所有 "SELF:/ 改写成 "<uid>:/, 返回 (新文本, 替换次数)。幂等。"""
    if not text or not uid:
        return text, 0
    return re.subn(r'"SELF:/', lambda m: '"' + uid + ':/', text)


def collect_deps(text):
    """收集 text 里出现的所有包引用 uid(排除 SELF), 去重后按字母序返回。"""
    if not text:
        return []
    found = set(_UID_DEP.findall(text))
    found.discard('SELF')
    return sorted(u for u in found if _UID_RULE.match(u))


def rewrite_and_deps(text, uid):
    """改写 SELF 并返回 (新文本, 外部依赖列表, 替换次数); 依赖列表不含 uid 自己。"""
    new_text, n = rewrite_self(text, uid)
    return new_text, [d for d in collect_deps(new_text) if d != uid], n


if __name__ == '__main__':
    U = 'A&Ms Playhouse.blue_shirt_guy.1'
    assert rewrite_self('"SELF:/Custom/Clothing/a.vam"', U) == ('"' + U + ':/Custom/Clothing/a.vam"', 1)
    assert rewrite_self('"SELF:/C/a.vam" and "SELF:/H/b.vam"', U) == ('"' + U + ':/C/a.vam" and "' + U + ':/H/b.vam"', 2)
    assert rewrite_self('SELF:/C/a.vam', U) == ('SELF:/C/a.vam', 0)
    once = rewrite_self('"SELF:/C/a.vam"', U)[0]
    assert rewrite_self(once, U) == (once, 0)
    assert collect_deps('"SELF:/C/a.vam" and "JXM.jxm0008.1:/H/b.vam"') == ['JXM.jxm0008.1']
    assert collect_deps('"MacGruber.Life.13:/A" and "JXM.jxm0008.1:/B" and "JXM.jxm0008.1:/C"') == ['JXM.jxm0008.1', 'MacGruber.Life.13']
    assert collect_deps('no refs here') == []
    t, deps, n = rewrite_and_deps('"SELF:/C/a.vam" and "X.y.2:/D"', U)
    assert n == 1 and deps == ['X.y.2'], (deps, n)
    assert U not in deps
    print('VAM_REFS_OK')
