#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3페이지 「판정 조견표」·「신호등 조견표」 주입 스크립트 (2026-12-22 · 2026-12-30 관리자 ② 탭·④ 탭 ① 드롭다운 검사까지)

쓰는 법:
  python3 tools/build_3p_rules.py
      items/3페이지_판정_조견표.json · items/신호등_조견표.json 을 읽어
      ① pv-deploy/index.html 의 지정 블록(/*:3P_RULES_INJECT_BEGIN:*/ … /*:3P_RULES_INJECT_END:*/,
         /*:3P_SIGNAL_INJECT_BEGIN:*/ … /*:3P_SIGNAL_INJECT_END:*/)만 갱신하고
         pv-deploy/items/ 에 같은 JSON 사본을 동기화한다.
      ② 관리자 원본 _소스_관리자페이지_261221/adm-9k4m2x-lock.html 의 ② 신호등 설정표에 박힌
         CONFIRMED · ITEMS · 라벨 4곳(탭 배지 «확정본 N줄» · «신호등_조견표.json 버전 · N줄 그대로 기본값 탑재» ·
         꼬리말 «사장님 확정본 N줄이 기본값입니다» · 설정 수 합계 «N줄»)을 같은 JSON 으로 다시 박는다.
         관리자 원본의 다른 내용(REF·ROWS·메모장 코드 등)은 건드리지 않는다 — 바뀌는 곳은 그 6가지뿐.

  python3 tools/build_3p_rules.py --check
      파일을 쓰지 않고 «주입 내용이 JSON과 같은지» index.html + 관리자 원본 둘 다 검사한다. 다르면 exit 1.
      관리자 원본은 ② 신호등 설정표 6곳과 ④ 탭 드롭다운(var OPTGROUPS) «① 입찰 전 꼭 확인» 그룹을 함께 본다 —
      신호등_조견표.json 이 항목 1 의 세부 번호(1-1 … 1-N, 대표 줄 1-0 제외)가 «① N) …» 줄로 하나도 빠짐없이
      있는지 대조해 누락·중복·번호 불일치가 있으면 exit 1 (gate.py adm_srcRulesSync 도 같은 함수로 차단한다).

  python3 tools/build_3p_rules.py --rules tmp/x.json --out tmp/x.html
      변이 시험용 — 다른 JSON/다른 HTML 사본에 같은 방식으로 주입한다(원본 불변).
      --admin tmp/x_adm.html --admin-out tmp/x_adm_out.html 을 함께 주면 관리자 사본도 변이 시험한다.
      --out 또는 --admin-out 이 하나라도 있으면 원본은 쓰지 않는다(사본 모드).

원칙:
  · 조견표 JSON 이 3페이지 판정·신호등과 관리자 ② 신호등 설정표의 유일한 입력이다 — 화면 파일에 기준을 손으로 박지 않는다.
  · 주입 블록은 JSON 을 json.dumps(indent=1, ensure_ascii=False) 그대로 심는다.
  · 블록이 아직 없으면 v16 스크립트 바로 앞에 <script id="3p-rules-inject"> 블록을 만든다.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEF_RULES = os.path.join(ROOT, "items", "3페이지_판정_조견표.json")
DEF_SIGNAL = os.path.join(ROOT, "items", "신호등_조견표.json")
DEF_HTML = os.path.join(ROOT, "pv-deploy", "index.html")
DEF_ADMIN = os.path.join(ROOT, "_소스_관리자페이지_261221", "adm-9k4m2x-lock.html")
DEPLOY_ITEMS = os.path.join(ROOT, "pv-deploy", "items")

B_RULES = "/*:3P_RULES_INJECT_BEGIN:*/"
E_RULES = "/*:3P_RULES_INJECT_END:*/"
B_SIGNAL = "/*:3P_SIGNAL_INJECT_BEGIN:*/"
E_SIGNAL = "/*:3P_SIGNAL_INJECT_END:*/"

ANCHOR = ("  var W = window;\n  var ESC = function (s) {\n"
          "    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\"/g, '&quot;');\n"
          "  };\n  var WON = function (n) { return Number(n || 0).toLocaleString('ko-KR') + '원'; };\n"
          "  var has = function (s, re) { return re.test(String(s || '')); };\n")

# 관리자 ② 신호등 설정표 — 조견표 JSON 에서 다시 박는 자리 6곳 (줄 끝까지 한 줄씩)
NO_LIST = ("①", "②", "③", "④", "⑤", "⑥", "⑦")
RE_ADM_CONFIRMED = re.compile(r"^(?P<pre>[ \t]*var CONFIRMED = )(?P<val>\{.*\});[ \t]*$", re.M)
RE_ADM_ITEMS = re.compile(r"^(?P<pre>[ \t]*var ITEMS = )(?P<val>\[.*\]);[ \t]*$", re.M)
RE_ADM_BADGE = re.compile(r'(?P<pre><button[^>]*\bdata-tab="signal"[^>]*>[^<]*<span class="tb">)(?P<val>[^<]*)(?P<post></span>)')
RE_ADM_CFT = re.compile(r'(?P<pre><div class="cft">[^<]*<span class="sm">)(?P<val>[^<]*)(?P<post></span>)')
RE_ADM_FOOT = re.compile(r"(?P<pre><div class=\"foot-note\">※ 사장님 확정본 )(?P<val>\d+줄)(?P<post>이 기본값입니다\.)")
RE_ADM_TOT = re.compile(r"(?P<pre>var h = '<span class=\"cc tot\">)(?P<val>[^<]*)(?P<post></span>';)")

# 관리자 ④ 탭 드롭다운(var OPTGROUPS) ① 그룹 — 조견표 JSON 항목 1 세부 번호와 대조 (2026-12-30)
RE_OPTGRP_START = re.compile(r"var\s+OPTGROUPS\s*=\s*\[")
RE_OPT_ITEM = re.compile(r"^\s*①\s*(\d+)\)\s*\S")

ADM_SPOTS = (
    (RE_ADM_CONFIRMED, "confirmed", "var CONFIRMED"),
    (RE_ADM_ITEMS, "items", "var ITEMS"),
    (RE_ADM_BADGE, "badge", "② 탭 배지 «확정본 N줄»"),
    (RE_ADM_CFT, "cft", ".cft .sm «신호등_조견표.json 버전 · N줄 그대로 기본값 탑재»"),
    (RE_ADM_FOOT, "foot", "꼬리말 «사장님 확정본 N줄이 기본값입니다»"),
    (RE_ADM_TOT, "tot", "설정 수 합계 «N줄»"),
)


def norm_json(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1)


def inject_text(html, rules_txt, signal_txt):
    rules_js = "window.__3P_RULES = " + rules_txt + ";"
    signal_js = "window.__3P_SIGNAL = " + signal_txt + ";"
    rules_block = B_RULES + "\n" + rules_js + "\n" + E_RULES
    signal_block = B_SIGNAL + "\n" + signal_js + "\n" + E_SIGNAL
    if B_RULES in html and E_RULES in html:
        a = html.index(B_RULES)
        b = html.index(E_RULES) + len(E_RULES)
        html = html[:a] + rules_block + html[b:]
    elif B_SIGNAL in html and E_SIGNAL in html:
        a = html.index(B_SIGNAL)
        html = html[:a] + rules_block + "\n" + html[a:]
    else:
        # 첫 주입 — v16 스크립트를 여는 <script> 바로 앞에 블록을 만든다.
        if ANCHOR not in html:
            raise SystemExit("주입 자리를 찾지 못했습니다: v16 스크립트 시작 표시가 없습니다.")
        pos = html.index(ANCHOR)
        tag = html.rfind("<script>", 0, pos)
        if tag < 0:
            raise SystemExit("v16 스크립트의 <script> 시작 태그를 찾지 못했습니다.")
        block = ('<script id="3p-rules-inject">\n' + rules_block + "\n" + signal_block + "\n</script>\n")
        html = html[:tag] + block + html[tag:]
    if B_SIGNAL in html and E_SIGNAL in html:
        a = html.index(B_SIGNAL)
        b = html.index(E_SIGNAL) + len(E_SIGNAL)
        html = html[:a] + signal_block + html[b:]
    else:
        raise SystemExit("신호등 주입 블록이 없습니다.")
    return html


def extract_block(html, begin, end, var):
    if begin not in html or end not in html:
        return None
    seg = html[html.index(begin) + len(begin): html.index(end)].strip()
    pre = "window." + var + " = "
    if not seg.startswith(pre):
        return None
    seg = seg[len(pre):]
    if seg.endswith(";"):
        seg = seg[:-1]
    return seg


# ── 관리자 ② 신호등 설정표 — 조견표 JSON → CONFIRMED·ITEMS·라벨 ──────────────────────
def validate_inputs(rules, signal):
    """관리자 표를 만들기 전에 조견표 JSON 모양을 확인한다 — 모양이 어긋나면 엉뚱한 값을 박지 않게 멈춘다."""
    conds = signal.get("조건")
    if not isinstance(conds, list) or not conds:
        raise SystemExit("신호등 조견표에 «조건» 목록이 없습니다.")
    seen = set()
    for c in conds:
        cid = str(c.get("id") or "")
        if not cid or cid in seen:
            raise SystemExit("신호등 조견표 조건 id 가 없거나 겹칩니다: %r" % (cid,))
        seen.add(cid)
        if c.get("색") not in ("g", "y", "r", "v"):
            raise SystemExit("신호등 조견표 %s 의 «색»이 g·y·r·v 가 아닙니다: %r" % (cid, c.get("색")))
        if not isinstance(c.get("켜짐"), bool):
            raise SystemExit("신호등 조견표 %s 의 «켜짐»이 참/거짓이 아닙니다: %r" % (cid, c.get("켜짐")))
        if str(c.get("항목")) not in ("1", "2", "3", "4", "5", "6", "7"):
            raise SystemExit("신호등 조견표 %s 의 «항목»이 1~7 밖입니다: %r" % (cid, c.get("항목")))
        if not cid.startswith(str(c.get("항목")) + "-"):
            raise SystemExit("신호등 조견표 %s 의 id 가 «항목»(%s)과 맞지 않습니다." % (cid, c.get("항목")))
        if not isinstance(c.get("줄"), str) or not c["줄"].strip():
            raise SystemExit("신호등 조견표 %s 의 «줄» 문구가 비어 있습니다." % cid)
    for i, no in enumerate(NO_LIST, 1):
        if not str(((rules.get(no) or {}).get("제목")) or "").strip():
            raise SystemExit("판정 조견표 %s 의 «제목»이 없습니다." % no)
        if not any(str(c.get("항목")) == str(i) and not str(c["id"]).endswith("-0") for c in conds):
            raise SystemExit("신호등 조견표에 %s 항목의 세부 줄이 하나도 없습니다." % no)


def admin_expected(rules, signal):
    """조견표 JSON → 관리자 ② 신호등 설정표에 박을 6가지 글(문자열 그대로)."""
    conds = signal.get("조건") or []
    n = len(conds)
    ver = str(signal.get("버전") or "")
    conf = {}
    for c in conds:
        conf[str(c["id"])] = {"c": c["색"], "on": c["켜짐"]}
    items = []
    for i, no in enumerate(NO_LIST, 1):
        title = str(((rules.get(no) or {}).get("제목")) or "")
        rows = [[str(c["id"]), c["줄"]] for c in conds
                if str(c.get("항목")) == str(i) and not str(c["id"]).endswith("-0")]
        items.append({"no": no, "title": title, "rows": rows})
    return {
        "confirmed": json.dumps(conf, ensure_ascii=False),
        "items": json.dumps(items, ensure_ascii=False),
        "badge": "확정본 %d줄" % n,
        "cft": "신호등_조견표.json %s · %d줄 그대로 기본값 탑재" % (ver, n),
        "foot": "%d줄" % n,
        "tot": "%d줄" % n,
    }


def _short(v, n=40):
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return s if len(s) <= n else s[:n - 1] + "…"


def _conf_diff(got_txt, exp_txt):
    try:
        got = json.loads(got_txt)
        exp = json.loads(exp_txt)
    except Exception as e:
        return "CONFIRMED 를 읽지 못했습니다(%s)" % str(e)[:60]
    if not isinstance(got, dict):
        return "CONFIRMED 가 객체가 아닙니다"
    miss = [k for k in exp if k not in got]
    extra = [k for k in got if k not in exp]
    chg = [k for k in exp if k in got and got[k] != exp[k]]
    parts = []
    if miss:
        parts.append("빠진 줄 %d개(%s%s)" % (len(miss), ", ".join(miss[:6]), " …" if len(miss) > 6 else ""))
    if extra:
        parts.append("JSON에 없는 줄 %d개(%s%s)" % (len(extra), ", ".join(extra[:6]), " …" if len(extra) > 6 else ""))
    for k in chg[:4]:
        parts.append("%s 색·켜짐이 다름(화면 %s ↔ JSON %s)" % (k, _short(got[k]), _short(exp[k])))
    if not parts:
        parts.append("키 순서가 JSON과 다름")
    return " · ".join(parts)


def _items_diff(got_txt, exp_txt):
    try:
        got = json.loads(got_txt)
        exp = json.loads(exp_txt)
    except Exception as e:
        return "ITEMS 를 읽지 못했습니다(%s)" % str(e)[:60]
    if not isinstance(got, list):
        return "ITEMS 가 목록이 아닙니다"
    parts = []
    if len(got) != len(exp):
        parts.append("항목 묶음 수 %d(JSON %d)" % (len(got), len(exp)))
    for g, e in zip(got, exp):
        if not isinstance(g, dict):
            parts.append("항목 묶음 모양이 다름")
            continue
        if g.get("no") != e["no"]:
            parts.append("번호 %r ↔ %r" % (g.get("no"), e["no"]))
        if g.get("title") != e["title"]:
            parts.append("%s 제목이 다름(화면 «%s» ↔ JSON «%s»)" % (e["no"], str(g.get("title"))[:30], e["title"][:30]))
        gro = g.get("rows") if isinstance(g.get("rows"), list) else []
        gr = {r[0]: r[1] for r in gro if isinstance(r, list) and len(r) == 2}
        er = {r[0]: r[1] for r in e["rows"]}
        miss = [k for k in er if k not in gr]
        extra = [k for k in gr if k not in er]
        chg = [k for k in er if k in gr and gr[k] != er[k]]
        if miss:
            parts.append("%s 빠진 줄 %d개(%s%s)" % (e["no"], len(miss), ", ".join(miss[:5]), " …" if len(miss) > 5 else ""))
        if extra:
            parts.append("%s JSON에 없는 줄 %d개(%s%s)" % (e["no"], len(extra), ", ".join(extra[:5]), " …" if len(extra) > 5 else ""))
        for k in chg[:3]:
            parts.append("%s 문구가 다름(화면 «%s» ↔ JSON «%s»)" % (k, str(gr[k])[:30], er[k][:30]))
        if not miss and not extra and not chg and [r[0] for r in gro if isinstance(r, list)] != [r[0] for r in e["rows"]]:
            parts.append("%s 줄 순서가 다름" % e["no"])
    return " · ".join(parts) if parts else "내용이 다름"


def _nos_text(nos):
    """번호 목록을 «1~15» 처럼 짧게 적는다 — 이어지지 않으면 쉼표로 나열한다."""
    if not nos:
        return "없음"
    xs = sorted(nos)
    if len(xs) > 1 and xs == list(range(xs[0], xs[-1] + 1)):
        return "%d~%d" % (xs[0], xs[-1])
    return ", ".join(str(x) for x in xs)


def optgroups_read(html):
    """관리자 원본 ④ 탭 드롭다운(var OPTGROUPS = [...])을 JSON 처럼 읽어 돌려준다 — 없거나 모양이 어긋나면 None."""
    m = RE_OPTGRP_START.search(html)
    if not m:
        return None
    i = m.end() - 1
    depth, in_str, esc, j, n = 0, False, False, i, len(html)
    while j < n:
        ch = html[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                break
        j += 1
    if j >= n:
        return None
    try:
        data = json.loads(html[i:j + 1])
    except Exception:
        return None
    return data if isinstance(data, list) else None


def optgroup1_items(groups):
    """OPTGROUPS 에서 «① …» 그룹의 항목 목록을 돌려준다 — 없으면 None."""
    for g in groups or []:
        if (isinstance(g, list) and len(g) == 2 and isinstance(g[0], str)
                and g[0].strip().startswith("①") and isinstance(g[1], list)):
            return g[1]
    return None


def signal_item1_numbers(signal):
    """신호등_조견표.json 항목 1 의 세부 번호(1-1, 1-2, … · 대표 줄 1-0 제외)를 오름차순으로 돌려준다."""
    nos = set()
    for c in (signal.get("조건") or []):
        if str(c.get("항목")) != "1":
            continue
        m = re.match(r"^1-(\d+)$", str(c.get("id") or ""))
        if m and int(m.group(1)) != 0:
            nos.add(int(m.group(1)))
    return sorted(nos)


def optgroups_problems(html, signal):
    """④ 탭 드롭다운 ① 그룹이 조견표 JSON 항목 1 의 세부 번호를 빠짐없이 담았는지 대조한다 — 어긋난 곳을 사람이 읽는 문장으로 돌려준다([] 이면 일치)."""
    exp = signal_item1_numbers(signal)
    groups = optgroups_read(html)
    if groups is None:
        return ["④ 탭 드롭다운(var OPTGROUPS)을 관리자 원본에서 읽지 못했습니다 — 목록 형식이 바뀌었는지 확인하십시오"]
    items = optgroup1_items(groups)
    if items is None:
        return ["④ 탭 드롭다운(var OPTGROUPS)에서 «① 입찰 전 꼭 확인» 그룹을 찾지 못했습니다"]
    out = []
    seen = {}
    for it in items:
        m = RE_OPT_ITEM.match(it) if isinstance(it, str) else None
        if not m:
            out.append("④ 탭 드롭다운 ① 그룹의 «%s» 줄이 «① N) …» 형식이 아니어서 번호를 읽지 못했습니다"
                       % _short(str(it), 30))
            continue
        seen.setdefault(int(m.group(1)), []).append(it)
    for no in sorted(seen):
        if len(seen[no]) > 1:
            out.append("④ 탭 드롭다운 ① 그룹에 «① %d)» 번호가 %d번 나옵니다 — 번호마다 한 줄이어야 합니다"
                       % (no, len(seen[no])))
    miss = [no for no in exp if no not in seen]
    if miss:
        out.append("④ 탭 드롭다운 ① 그룹에 «① %s)» 번호가 빠져 있습니다 — 신호등_조견표.json 항목 1 의 세부 줄 %d개(%s) 중 %d개만 있습니다 — «① N) …» 줄을 OPTGROUPS 에 넣으십시오"
                   % (", ① ".join(str(x) for x in miss), len(exp), _nos_text(exp), len(exp) - len(miss)))
    extra = [no for no in sorted(seen) if no not in exp]
    if extra:
        out.append("④ 탭 드롭다운 ① 그룹의 «① %s)» 번호는 신호등_조견표.json 항목 1 의 세부 번호(%s)에 없습니다 — 번호가 조견표 JSON 과 다릅니다"
                   % (", ① ".join(str(x) for x in extra), _nos_text(exp)))
    return out


def optgroups_summary(html, signal):
    """--check 가 보여 줄 한 줄 — «① 그룹 15줄(① 1)~① 15)) · 기대 15줄(1~15) · 전체 OPTGROUPS 30줄». 읽지 못하면 None."""
    groups = optgroups_read(html)
    items = optgroup1_items(groups) if groups is not None else None
    if items is None:
        return None
    nos = []
    for it in items:
        m = RE_OPT_ITEM.match(it) if isinstance(it, str) else None
        if m:
            nos.append(int(m.group(1)))
    total = sum(len(g[1]) for g in groups
                if isinstance(g, list) and len(g) == 2 and isinstance(g[1], list))
    exp = signal_item1_numbers(signal)
    got_txt = ("① %d)~① %d)" % (min(nos), max(nos))) if nos else "번호 없음"
    return "① 그룹 %d줄(%s) · 기대 %d줄(%s) · 전체 OPTGROUPS %d줄" % (len(items), got_txt, len(exp), _nos_text(exp), total)


def admin_problems(html, rules, signal):
    """관리자 원본 HTML 을 조견표 JSON 과 대조해 어긋난 곳을 사람이 읽을 수 있는 문장 목록으로 돌려준다 — [] 이면 일치."""
    out = []
    exp = admin_expected(rules, signal)
    m = RE_ADM_CONFIRMED.search(html)
    if not m:
        out.append("② 신호등 설정표의 var CONFIRMED 줄을 찾지 못했습니다")
    elif m.group("val") != exp["confirmed"]:
        out.append("CONFIRMED 가 신호등_조견표.json 과 다릅니다 — " + _conf_diff(m.group("val"), exp["confirmed"]))
    m = RE_ADM_ITEMS.search(html)
    if not m:
        out.append("② 신호등 설정표의 var ITEMS 줄을 찾지 못했습니다")
    elif m.group("val") != exp["items"]:
        out.append("ITEMS 가 판정·신호등 조견표 JSON 과 다릅니다 — " + _items_diff(m.group("val"), exp["items"]))
    for pat, key, what in ADM_SPOTS[2:]:
        mm = pat.search(html)
        if not mm:
            out.append("라벨 %s 자리를 찾지 못했습니다" % what)
        elif mm.group("val") != exp[key]:
            out.append("라벨 %s: 지금 «%s» — JSON 기준 «%s» 이어야 합니다"
                       % (what, mm.group("val")[:60], exp[key][:60]))
    out.extend(optgroups_problems(html, signal))
    return out


def _sub_val(pattern, new_val, html, what):
    ms = list(pattern.finditer(html))
    if len(ms) != 1:
        raise SystemExit("관리자 원본에서 «%s» 자리를 찾지 못했습니다(%d곳) — 형식이 바뀌었는지 확인하십시오."
                         % (what, len(ms)))
    m = ms[0]
    return html[:m.start("val")] + new_val + html[m.end("val"):]


def _admin_mask(html):
    """6곳의 값을 자리표시로 바꾼 뼈대 — 바뀐 뒤에도 나머지 글자가 그대로인지 대조하는 데 쓴다."""
    for pat, _key, what in ADM_SPOTS:
        m = pat.search(html)
        if not m:
            return None
        html = html[:m.start("val")] + "<VAL:%s>" % what + html[m.end("val"):]
    return html


def admin_inject(html, exp):
    before_mask = _admin_mask(html)
    if before_mask is None:
        raise SystemExit("관리자 원본에서 ② 신호등 설정표 자리 6곳을 모두 찾지 못했습니다 — 형식이 바뀌었는지 확인하십시오.")
    new = html
    for pat, key, what in ADM_SPOTS:
        new = _sub_val(pat, exp[key], new, what)
    if _admin_mask(new) != before_mask:
        raise SystemExit("관리자 원본의 6곳 밖 글자가 바뀔 뻔했습니다 — 쓰지 않고 멈춥니다.")
    return new


def admin_changed_spots(html, exp):
    """지금 관리자 원본에서 JSON 과 달라 바뀔 자리 이름 목록."""
    names = []
    for _pat, key, what in ADM_SPOTS:
        m = _pat.search(html)
        if not m or m.group("val") != exp[key]:
            names.append(what)
    return names


def _md5_text(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", default=DEF_RULES)
    ap.add_argument("--signal", default=DEF_SIGNAL)
    ap.add_argument("--html", default=DEF_HTML)
    ap.add_argument("--out", default=None)
    ap.add_argument("--admin", default=DEF_ADMIN)
    ap.add_argument("--admin-out", default=None)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    rules = json.load(open(a.rules, encoding="utf-8"))
    signal = json.load(open(a.signal, encoding="utf-8"))
    validate_inputs(rules, signal)
    rules_txt, signal_txt = norm_json(rules), norm_json(signal)
    # </script> 이 본문에 들어가면 HTML 파싱이 끊기므로 막는다.
    for nm, t in (("판정 조견표", rules_txt), ("신호등 조견표", signal_txt)):
        if "</script" in t.lower():
            raise SystemExit(nm + " 값에 </script> 가 들어 있습니다.")
    exp = admin_expected(rules, signal)
    for nm, t in (("CONFIRMED", exp["confirmed"]), ("ITEMS", exp["items"])):
        if "</script" in t.lower():
            raise SystemExit("관리자 설정표 " + nm + " 값에 </script> 가 들어 있습니다.")

    html = open(a.html, encoding="utf-8").read()
    got_rules = extract_block(html, B_RULES, E_RULES, "__3P_RULES")
    got_signal = extract_block(html, B_SIGNAL, E_SIGNAL, "__3P_SIGNAL")
    admin = open(a.admin, encoding="utf-8").read() if os.path.isfile(a.admin) else None

    if a.check:
        ok = True
        idx_ok = (got_rules == rules_txt and got_signal == signal_txt)
        print("주입 검사:", "일치" if idx_ok else "불일치")
        if got_rules != rules_txt:
            ok = False
            print("  - 판정 조견표 블록: %s" % ("없음" if got_rules is None else "JSON과 다름"))
        if got_signal != signal_txt:
            ok = False
            print("  - 신호등 조견표 블록: %s" % ("없음" if got_signal is None else "JSON과 다름"))
        for nm, p, d in (("판정 조견표", DEF_RULES, "3페이지_판정_조견표.json"), ("신호등 조견표", DEF_SIGNAL, "신호등_조견표.json")):
            dp = os.path.join(DEPLOY_ITEMS, d)
            if not os.path.exists(dp) or open(dp, encoding="utf-8").read() != open(p, encoding="utf-8").read():
                ok = False
                print("  - pv-deploy/items/%s 사본이 items/%s 와 다릅니다" % (d, d))
        if admin is None:
            ok = False
            print("관리자 원본 검사: 불일치 — 파일이 없습니다: %s" % a.admin)
        else:
            probs = admin_problems(admin, rules, signal)
            print("관리자 원본 검사(② 신호등 설정표·④ 탭 ① 드롭다운):", "일치" if not probs else "불일치 %d곳" % len(probs))
            info = optgroups_summary(admin, signal)
            if info:
                print("  · ④ 탭 ① 드롭다운: " + info)
            for p in probs:
                ok = False
                print("  - " + p)
        return 0 if ok else 1

    copy_mode = (a.out is not None) or (a.admin_out is not None)
    new_html = inject_text(html, rules_txt, signal_txt)

    if not copy_mode:
        if new_html != html:
            with open(a.html, "w", encoding="utf-8") as f:
                f.write(new_html)
            print("주입 완료:", os.path.relpath(a.html, ROOT),
                  "| 판정 md5", hashlib.md5(rules_txt.encode("utf-8")).hexdigest()[:12],
                  "| 신호등 md5", hashlib.md5(signal_txt.encode("utf-8")).hexdigest()[:12],
                  "| index.html md5", hashlib.md5(new_html.encode("utf-8")).hexdigest())
        else:
            print("index.html: 바뀐 곳 없음(이미 조견표 JSON 과 같음) — md5", _md5_text(html))
        # 사본 동기화 (루트 items → pv-deploy/items)
        for p, d in ((a.rules, "3페이지_판정_조견표.json"), (a.signal, "신호등_조견표.json")):
            os.makedirs(DEPLOY_ITEMS, exist_ok=True)
            if os.path.abspath(p) == os.path.abspath(os.path.join(ROOT, "items", d)):
                dst = os.path.join(DEPLOY_ITEMS, d)
                if not os.path.exists(dst) or open(p, "rb").read() != open(dst, "rb").read():
                    shutil.copyfile(p, dst)
                    print("사본 동기화: pv-deploy/items/" + d)
        if admin is None:
            raise SystemExit("관리자 원본 파일이 없습니다: %s" % a.admin)
        new_admin = admin_inject(admin, exp)
        if new_admin == admin:
            print("관리자 원본: 바뀐 곳 없음(이미 조견표 JSON 과 같음) — md5", _md5_text(admin))
        else:
            spots = admin_changed_spots(admin, exp)
            with open(a.admin, "w", encoding="utf-8") as f:
                f.write(new_admin)
            print("관리자 원본 주입 완료:", os.path.relpath(a.admin, ROOT),
                  "| 바뀐 자리 %d곳(%s)" % (len(spots), " / ".join(spots)),
                  "| md5", _md5_text(admin), "→", _md5_text(new_admin))
        return 0

    # 사본 모드 — --out / --admin-out 으로 준 사본만 쓴다(원본 불변)
    if a.out is not None:
        with open(a.out, "w", encoding="utf-8") as f:
            f.write(new_html)
        print("주입 완료(사본):", a.out, "| md5", hashlib.md5(new_html.encode("utf-8")).hexdigest())
    if a.admin_out is not None:
        if admin is None:
            raise SystemExit("관리자 원본 파일이 없습니다: %s" % a.admin)
        new_admin = admin_inject(admin, exp)
        with open(a.admin_out, "w", encoding="utf-8") as f:
            f.write(new_admin)
        print("관리자 사본 주입 완료:", a.admin_out, "| md5", _md5_text(new_admin),
              "| 바뀐 자리", len(admin_changed_spots(admin, exp)), "곳")
    return 0


if __name__ == "__main__":
    sys.exit(main())
