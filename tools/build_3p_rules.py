#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""3페이지 「판정 조견표」·「신호등 조견표」 주입 스크립트 (2026-12-22).

쓰는 법:
  python3 tools/build_3p_rules.py
      items/3페이지_판정_조견표.json · items/신호등_조견표.json 을 읽어
      pv-deploy/index.html 의 지정 블록(/*:3P_RULES_INJECT_BEGIN:*/ … /*:3P_RULES_INJECT_END:*/,
      /*:3P_SIGNAL_INJECT_BEGIN:*/ … /*:3P_SIGNAL_INJECT_END:*/)만 갱신하고
      pv-deploy/items/ 에 같은 JSON 사본을 동기화한다.

  python3 tools/build_3p_rules.py --check
      파일을 쓰지 않고 «주입 내용이 JSON과 같은지»만 검사한다. 다르면 exit 1.

  python3 tools/build_3p_rules.py --rules tmp/x.json --out tmp/x.html
      변이 시험용 — 다른 JSON/다른 HTML 사본에 같은 방식으로 주입한다(원본 불변).

원칙:
  · 조견표 JSON 이 3페이지 판정·신호등의 유일한 입력이다 — 페이지 본문에 기준을 박지 않는다.
  · 주입 블록은 JSON 을 json.dumps(indent=1, ensure_ascii=False) 그대로 심는다.
  · 블록이 아직 없으면 v16 스크립트 바로 앞에 <script id="3p-rules-inject"> 블록을 만든다.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEF_RULES = os.path.join(ROOT, "items", "3페이지_판정_조견표.json")
DEF_SIGNAL = os.path.join(ROOT, "items", "신호등_조견표.json")
DEF_HTML = os.path.join(ROOT, "pv-deploy", "index.html")
DEPLOY_ITEMS = os.path.join(ROOT, "pv-deploy", "items")

B_RULES = "/*:3P_RULES_INJECT_BEGIN:*/"
E_RULES = "/*:3P_RULES_INJECT_END:*/"
B_SIGNAL = "/*:3P_SIGNAL_INJECT_BEGIN:*/"
E_SIGNAL = "/*:3P_SIGNAL_INJECT_END:*/"

ANCHOR = ("  var W = window;\n  var ESC = function (s) {\n"
          "    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/\"/g, '&quot;');\n"
          "  };\n  var WON = function (n) { return Number(n || 0).toLocaleString('ko-KR') + '원'; };\n"
          "  var has = function (s, re) { return re.test(String(s || '')); };\n")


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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", default=DEF_RULES)
    ap.add_argument("--signal", default=DEF_SIGNAL)
    ap.add_argument("--html", default=DEF_HTML)
    ap.add_argument("--out", default=None)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    rules = json.load(open(a.rules, encoding="utf-8"))
    signal = json.load(open(a.signal, encoding="utf-8"))
    rules_txt, signal_txt = norm_json(rules), norm_json(signal)
    # </script> 이 본문에 들어가면 HTML 파싱이 끊기므로 막는다.
    for nm, t in (("판정 조견표", rules_txt), ("신호등 조견표", signal_txt)):
        if "</script" in t.lower():
            raise SystemExit(nm + " 값에 </script> 가 들어 있습니다.")

    html = open(a.html, encoding="utf-8").read()
    got_rules = extract_block(html, B_RULES, E_RULES, "__3P_RULES")
    got_signal = extract_block(html, B_SIGNAL, E_SIGNAL, "__3P_SIGNAL")

    if a.check:
        ok = (got_rules == rules_txt and got_signal == signal_txt)
        print("주입 검사:", "일치" if ok else "불일치")
        if got_rules != rules_txt:
            print("  - 판정 조견표 블록: %s" % ("없음" if got_rules is None else "JSON과 다름"))
        if got_signal != signal_txt:
            print("  - 신호등 조견표 블록: %s" % ("없음" if got_signal is None else "JSON과 다름"))
        for nm, p, d in (("판정 조견표", a.rules, "3페이지_판정_조견표.json"), ("신호등 조견표", a.signal, "신호등_조견표.json")):
            dp = os.path.join(DEPLOY_ITEMS, d)
            if not os.path.exists(dp) or open(dp, encoding="utf-8").read() != open(p, encoding="utf-8").read():
                print("  - pv-deploy/items/%s 사본이 %s 와 다릅니다" % (d, os.path.basename(p)))
                ok = False
        return 0 if ok else 1

    new_html = inject_text(html, rules_txt, signal_txt)
    out_html = a.out or a.html
    if out_html == a.html and a.out is None:
        with open(a.html, "w", encoding="utf-8") as f:
            f.write(new_html)
        # 사본 동기화 (루트 items → pv-deploy/items)
        for p, d in ((a.rules, "3페이지_판정_조견표.json"), (a.signal, "신호등_조견표.json")):
            os.makedirs(DEPLOY_ITEMS, exist_ok=True)
            if os.path.abspath(p) == os.path.abspath(os.path.join(ROOT, "items", d)):
                shutil.copyfile(p, os.path.join(DEPLOY_ITEMS, d))
        print("주입 완료:", os.path.relpath(a.html, ROOT),
              "| 판정 md5", hashlib.md5(rules_txt.encode("utf-8")).hexdigest()[:12],
              "| 신호등 md5", hashlib.md5(signal_txt.encode("utf-8")).hexdigest()[:12],
              "| index.html md5", hashlib.md5(new_html.encode("utf-8")).hexdigest())
    else:
        with open(out_html, "w", encoding="utf-8") as f:
            f.write(new_html)
        print("주입 완료(사본):", out_html, "| md5", hashlib.md5(new_html.encode("utf-8")).hexdigest())
    return 0


if __name__ == "__main__":
    sys.exit(main())
