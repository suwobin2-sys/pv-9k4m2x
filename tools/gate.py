#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""검사기 뼈대 — 검사 코드는 하나, 항목표(JSON)만 작업별로 다르다.

사용:
    python3 tools/gate.py items/bid.json <검사할 파일>
    python3 tools/gate.py items/pre.json <검사할 파일> --quick          # 평소 — 무거운 전수 검사는 표본/1회 재로딩(빠름)
    python3 tools/gate.py items/pre.json <검사할 파일> --full           # 전수(기본값과 같음 — 기존 호출 그대로)
    python3 tools/gate.py items/pre.json <검사할 파일> --from 1 --to 25 # 항목표 번호 N~M(양끝 포함)만 실행
    python3 tools/gate.py --auto <검사할 파일> [--quick|--full]
    python3 tools/gate.py --holiday-check          # 공휴일 대체 표 ↔ 정본 계산식(dm_holidays.py) 자가 시험

항목표 형식:
{
  "작업": "낙찰 DM",
  "대상": "dm_html",
  "항목": [
    {"번호": 1, "이름": "매각 아닌 건", "검사": "dm_notSold", "차단": true},
    ...
  ]
}

종료 코드: 0 = 통과 / 1 = 차단 있음 / 2 = 파일·항목표 없음
"""
import base64
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import tempfile

import cv2
import numpy as np
import qrcode

CHROME = "/workspace/.local/pw-browsers/chromium-1255/chrome-linux64/chrome"
LIBS = [
    "/workspace/tmp/chromedeps/usr/lib/x86_64-linux-gnu",
    "/workspace/tmp/liberoot/root/usr/lib/x86_64-linux-gnu",
    "/workspace/.chromium-libs",
]
for _p in LIBS:
    if os.path.isdir(_p):
        os.environ["LD_LIBRARY_PATH"] = _p + ":" + os.environ.get("LD_LIBRARY_PATH", "")


def _launch(pw):
    """크로미움을 띄운다.

    2026-12-18: 이 작업 상자 밖(깃허브 액션 ubuntu-latest)에는 위 CHROME 파일이 없다.
    그때는 실행 파일을 강제하지 않고 playwright 가 받아 둔 크로미움을 그대로 쓴다.
    이 상자 안에서는 지금까지처럼 CHROME 을 쓴다(동작 그대로).
    """
    if os.path.exists(CHROME):
        return pw.chromium.launch(executable_path=CHROME, args=["--no-sandbox"])
    return pw.chromium.launch(args=["--no-sandbox"])


def _shot_path(name):
    """검사 중 찍는 화면 파일 자리 — 이 상자 밖이면 임시 폴더에 찍는다."""
    d = "/workspace/tmp/pf"
    if not os.path.isdir(d):
        d = tempfile.gettempdir()
    return os.path.join(d, name)

# 2026-12-15: 이 컨테이너에는 /etc/fonts 가 없어 크로미움이 한글을 비트맵 글꼴로 찍었다.
# 그러면 견본·검사가 실제 인쇄면(윈도우 바탕)과 다른 글자 폭으로 재어진다.
# tools/fonts.conf 로 설치된 글꼴 폴더를 알려 주어 명조/고딕이 제대로 찍히게 한다.
_FONTS_CONF = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts.conf")
if os.path.exists(_FONTS_CONF):
    os.environ.setdefault("FONTCONFIG_FILE", _FONTS_CONF)

# 이미 발송한 날 — 차단 대신 경고 (2026-12-14 사장님 지시)
PAST = {"2026-12-04", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"}

# 2026-12-28 R5 — 실행 모드. --quick 이면 무거운 전수 검사(전수 인쇄면·다중 재로딩)를 표본·1회로 줄인다.
#   기본값 False = 전수(--full 과 같다) — 기존 호출 명령은 아무 변화 없이 그대로 돈다.
QUICK = False
ZIP_RE = re.compile(r"^\d{5}$")
URL_RE = re.compile(
    r"^https://suwobin2-sys\.github\.io/pv-9k4m2x/owner-sample\.html"
    r"\?court=(\d{6})&case=([^&]+)&item=([^&]+)&code=([^&]+)$"
)


_PW = None
_BROWSER = None
_PAGES = {}

def _get_page(path):
    global _PW, _BROWSER
    from playwright.sync_api import sync_playwright
    if _PW is None:
        _PW = sync_playwright().start()
        _BROWSER = _launch(_PW)
    abs_p = os.path.abspath(path)
    if abs_p not in _PAGES:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(150)
        _PAGES[abs_p] = pg
    return _PAGES[abs_p]


def _open_dm_eval(path, js, arg=None):
    pg = _get_page(path)
    return pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)


def _close_eval_cache():
    global _PW, _BROWSER
    for pg in _PAGES.values():
        try: pg.close()
        except Exception: pass
    _PAGES.clear()
    if _BROWSER is not None:
        try: _BROWSER.close()
        except Exception: pass
        _BROWSER = None
    if _PW is not None:
        try: _PW.stop()
        except Exception: pass
        _PW = None


def _drop_page(path):
    """캐시된 창 하나만 닫는다 (2026-12-28 R5) — 8MB DM 창 하나가 약 2GB 메모리를 쓰므로,
    대조를 위해 잠깐 열어 본 다른 종류의 DM 창은 읽은 뒤 바로 닫아 메모리를 되돌린다."""
    pg = _PAGES.pop(os.path.abspath(path), None)
    if pg is not None:
        try: pg.close()
        except Exception: pass


# ── 자료 읽기 ──────────────────────────────────────────────
def load_dm(path):
    js = """
    () => {
      const g = (n) => (typeof window[n] !== 'undefined') ? window[n] : null;
      const out = {};
      ['RAW','RAW_D1','RAW_DAYS','QR_BY_CODE','V36_NOTICE','V36_TEL','ARCHIVE_SEARCH'].forEach(n => {
        try { out[n] = g(n); } catch(e) { out[n] = null; }
      });
      out._body = document.body.innerText.slice(0, 20000);
      return out;
    }
    """
    d = _open_dm_eval(path, js)
    groups = {}
    for it in (d.get("RAW") or []):
        groups.setdefault(str(it.get("sellDate") or ""), []).append(it)
    for it in (d.get("RAW_D1") or []):
        groups.setdefault(str(it.get("sellDate") or ""), []).append(it)
    for k, arr in (d.get("RAW_DAYS") or {}).items():
        groups.setdefault(k, []).extend(arr or [])
    return {"groups": groups, "qr": d.get("QR_BY_CODE") or {}, "body": d.get("_body") or "",
            "tel": d.get("V36_TEL"), "notice": d.get("V36_NOTICE"), "path": path,
            "arch": d.get("ARCHIVE_SEARCH") or {},
            "items": (d.get("RAW") or []) + (d.get("RAW_D1") or []), "mode": "bid"}


def load_pre(path):
    js = """
    () => {
      const g = (n) => (typeof window[n] !== 'undefined') ? window[n] : null;
      return {
        PRE_RAW: g('PRE_RAW') || [],
        PRE_META: g('PRE_META') || {},
        RAW: g('RAW') || [],
        RAW_D1: g('RAW_D1') || [],
        QR_BY_CODE: g('QR_BY_CODE') || {},
        QR_BY_ITEM: g('QR_BY_ITEM') || {},
        _body: document.body.innerText.slice(0, 20000),
      };
    }
    """
    d = _open_dm_eval(path, js)
    groups = {}
    for it in (d.get("PRE_RAW") or []):
        dt = str(it.get("open") or "").replace(".", "-")
        groups.setdefault(dt, []).append(it)
    return {
        "items": d.get("PRE_RAW") or [],
        "groups": groups,
        "meta": d.get("PRE_META") or {},
        "bid_raw": (d.get("RAW") or []) + (d.get("RAW_D1") or []),
        "qr": d.get("QR_BY_CODE") or {},
        "qr_item": d.get("QR_BY_ITEM") or {},
        "body": d.get("_body") or "",
        "path": path,
        "mode": "pre",
    }


# ── 검사 함수들 (항목표의 "검사" 값) ───────────────────────
def dm_notSold(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = []
        for it in items:
            sv = str(it.get("sv") or "")
            if "인수" in sv or "납부" in sv or it.get("bid") in (0, None, ""):
                bad.append(it.get("key"))
        if bad:
            out.append((d, "매각 아닌 건·낙찰가 0 %d건: %s" % (len(set(bad)), ", ".join(map(str, list(set(bad))[:4])))))
    return out


def dm_tenantName(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = [it.get("key") for it in items
               if any(not str(t.get("name") or "").strip() for t in (it.get("ten") or []))]
        if bad:
            out.append((d, "임차인 이름 빈칸 %d건" % len(set(bad))))
    return out


def dm_addr(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = [it.get("key") for it in items if not str(it.get("addr") or "").strip()]
        if bad:
            out.append((d, "지번주소 빈칸 %d건" % len(bad)))
    return out


def dm_zip(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = [it.get("key") for it in items if not ZIP_RE.match(str(it.get("zip") or "").strip())]
        if bad:
            out.append((d, "우편번호 형식오류 %d건: %s" % (len(bad), ", ".join(map(str, bad[:4])))))
    return out


def dm_qr(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = [it.get("key") for it in items if str(it.get("code") or "") not in ctx["qr"]]
        if bad:
            out.append((d, "QR 그림 없음 %d건" % len(bad)))
    return out


def dm_url(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = []
        for it in items:
            u = str(it.get("qrUrl") or "").strip()
            m = URL_RE.match(u)
            if not m or m.group(4) != str(it.get("code") or ""):
                bad.append(it.get("key"))
        if bad:
            out.append((d, "URL 없음·불일치 %d건: %s" % (len(bad), ", ".join(map(str, bad[:4])))))
    return out


def dm_dupCode(ctx):
    seen = {}
    for d, items in ctx["groups"].items():
        for it in items:
            c = str(it.get("code") or "").strip()
            if c:
                seen.setdefault(c, []).append((it.get("court"), it.get("case"), d))
    dup = {c: v for c, v in seen.items() if len({(a, b) for a, b, _ in v}) > 1}
    if not dup:
        return []
    dates = {d for v in dup.values() for _, _, d in v}
    msg = "고유번호 중복 %d개: %s" % (len(dup), list(dup.items())[:2])
    return [(sorted(dates)[0], msg)]


def dm_keyUnique(ctx):
    """[27] 사건 열쇠(key) 중복·빈칸 0 — 같은 사건번호라도 법원이 다르면 다른 사건이다.

    key 는 '<연도>-<사건번호>-<물건번호>' 꼴이고, 같은 번호가 다른 법원에 있으면
    '<연도>-<사건번호>-<물건번호>@<법원>' 으로 나눈다(예 2026-22-1@북부8계 / 2026-22-1@순천7계).
    key 가 겹치면 byKey() 가 첫 건만 돌려주어 같은 건이 두 번 인쇄되고 다른 건이 빠진다.
    """
    seen = {}
    blank = 0
    for items in ctx["groups"].values():
        for x in items:
            k = str(x.get("key") or "").strip()
            if not k:
                blank += 1
                continue
            seen.setdefault(k, []).append((str(x.get("court") or ""),
                                           str(x.get("date") or x.get("sellDate") or "")))
    out = []
    if blank:
        out.append(("전체", "사건 열쇠(key) 빈칸 %d건 — 인쇄면을 찾지 못합니다" % blank))
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    if dup:
        ex = []
        for k, v in list(dup.items())[:4]:
            ex.append("%s(%s)" % (k, "·".join("%s %s" % (c, d[-5:]) for c, d in v)))
        out.append(("전체", "사건 열쇠(key) 중복 %d개 — 같은 열쇠가 여러 건을 가리켜 첫 건만 되풀이 인쇄됩니다: %s"
                    % (len(dup), ", ".join(ex))))
    return out


def dm_road(ctx):
    out = []
    for d, items in ctx["groups"].items():
        bad = [it for it in items if not str(it.get("road") or "").strip()]
        if bad:
            out.append((d, "도로명 빈칸 %d건 (원본에 없을 수 있음)" % len(bad)))
    return out


def dm_print(ctx):
    """인쇄면을 실제로 만들어 겹침·3줄·우편번호·본문 날짜/금액을 잰다"""
    js = """
    () => {
      const out = {overlap: [], three: [], nozip: [], badBody: [], checked: 0};
      const items = (typeof RAW !== 'undefined' && Array.isArray(RAW)) ? RAW : [];
      if (!items.length || typeof v36MakePage !== 'function') return out;
      const host = document.createElement('div');
      host.style.cssText = 'position:absolute;left:-9999px;top:0;';
      document.body.appendChild(host);
      items.forEach((it, i) => {
        const el = v36MakePage(it, i + 1, items.length);
        host.appendChild(el);
        const a = el.querySelector('.p36-raddr');
        const n = el.querySelector('.p36-rname');
        const z = el.querySelector('.p36-rzip');
        if (a && n) {
          const ra = a.getBoundingClientRect(), rn = n.getBoundingClientRect();
          const lh = parseFloat(getComputedStyle(a).lineHeight) || 14.38;
          if (Math.round(ra.height / lh) >= 3) out.three.push(it.key);
          if (rn.top < ra.bottom - 0.5) out.overlap.push(it.key);
        }
        if (z && !String(z.textContent || '').trim()) out.nozip.push(it.key);
        const txt = el.innerText || '';
        const caseStr = String(it.case || '').replace(/\\s+/g, '');
        if (caseStr && !txt.replace(/\\s+/g, '').includes(caseStr)) {
          out.badBody.push(it.key + '(사건번호 누락)');
        }
        if (typeof DT !== 'undefined' && DT && DT.d1Txt && !txt.includes(DT.d1Txt.replace(/\\.$/, ''))) {
          out.badBody.push(it.key + '(1차기일 누락)');
        }
        out.checked++;
      });
      host.remove();
      return out;
    }
    """
    r = _open_dm_eval(ctx["path"], js)
    out = []
    if r["overlap"]:
        out.append(("전체", "인쇄 주소-이름 겹침 %d건: %s" % (len(r["overlap"]), ", ".join(r["overlap"][:3]))))
    # 2026-12-15: 주소 3줄 넘침은 «빨간색 경고»로 사용자가 직접 고치게 바뀌었다.
    # 3줄인데 빨간 표시가 없는지는 dm_recvAddr2LineOrRed 가 본다.
    if r["nozip"]:
        out.append(("전체", "인쇄 우편번호 빈칸 %d건" % len(r["nozip"])))
    if r["badBody"]:
        out.append(("전체", "인쇄 본문 누락 %d건: %s" % (len(r["badBody"]), ", ".join(r["badBody"][:3]))))
    return out


MARTIAL_WORD = "비상계엄"
MARTIAL_CHUNK = 60   # 인쇄면을 한 번에 다 그리면 메모리가 모자라 화면이 죽는다 — 60장씩 나눠 그려서 센다(2026-12-18)


def _quick_print_sample(ctx, limit=120):
    """--quick 인쇄면 표본 키(2026-12-28 R5) — 최신 날짜 전체(최대 60건) + 나머지 날짜에서 고르게.

    전수 인쇄면(948장)을 다 그리면 수십 초~수 분이 걸리므로, --quick 에서는 최신 날짜와
    전체 기간을 고르게 덮는 표본만 그린다. None 이면 «전수 그대로»(표본 없음).
    """
    its = ctx.get("items") or []
    if not its:
        return None
    if ctx.get("mode") == "pre":
        keys = ["PRE-" + str(it.get("case") or "") for it in its]
        dates = [str(it.get("open") or "").replace(".", "-") for it in its]
    else:
        keys = [str(it.get("key") or "") for it in its]
        dates = [str(it.get("sellDate") or "") for it in its]
    keys = [k for k in keys if k]
    if len(keys) <= limit:
        return None
    newest = max(dates) if dates else ""
    top = [k for k, d in zip(keys, dates) if d == newest][:60]
    rest = [k for k in keys if k not in set(top)]
    need = limit - len(top)
    picked = list(top)
    if need > 0 and rest:
        if len(rest) <= need:
            picked += rest
        else:
            step = (len(rest) - 1) / float(need - 1) if need > 1 else 0
            for i in range(need):
                picked.append(rest[int(round(i * step))])
    seen, out = set(), []
    for k in picked:
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


def dm_noMartialLaw(ctx):
    """«비상계엄» 글자 0건 — ① HTML 원문 전체 ② 인쇄면(60장씩 실제로 그려서) 글자.

    --quick(R5): 원문은 전수 그대로, 인쇄면은 표본 120장(최신 날짜 전체 + 고른 표본)만 그린다."""
    out = []
    try:
        raw = open(ctx["path"], encoding="utf-8", errors="replace").read()
    except Exception as e:
        return [("전체", "파일을 읽지 못해 확인하지 못했습니다: %s" % e)]
    n_raw = raw.count(MARTIAL_WORD)
    if n_raw:
        out.append(("전체", "HTML 원문에 «%s» %d곳이 남아 있습니다" % (MARTIAL_WORD, n_raw)))
    sample = _quick_print_sample(ctx) if QUICK else None
    js = """
    (opt) => {
      const chunk = opt.chunk;
      const W = "비상계엄";
      const allKeys = (typeof ITEMS !== 'undefined' && Array.isArray(ITEMS) && ITEMS.length)
        ? ITEMS.map(x => x.key)
        : ((typeof RAW !== 'undefined' && Array.isArray(RAW)) ? RAW.map(x => x.key) : []);
      const keys = (opt.keys && opt.keys.length) ? opt.keys : allKeys;
      const pa = document.getElementById('printArea');
      if (!pa || !keys.length || typeof buildPages !== 'function') return {err: '인쇄면 또는 목록을 찾지 못했습니다'};
      let hits = 0, pages = 0, len = 0;
      for (let i = 0; i < keys.length; i += chunk) {
        buildPages(keys.slice(i, i + chunk));
        pages += pa.querySelectorAll('.page').length;
        const t = pa.textContent || '';
        len += t.length;
        hits += t.split(W).length - 1;
      }
      return {keys: keys.length, totalKeys: allKeys.length, pages: pages, printHits: hits, printLen: len};
    }
    """
    try:
        r = _dom_check(ctx["path"], js, {"chunk": MARTIAL_CHUNK, "keys": sample}) or {}
    except Exception as e:
        return out + [("전체", "인쇄면 글자를 확인하지 못했습니다: %s" % str(e)[:200])]
    if r.get("err"):
        return out + [("전체", "인쇄면 글자를 확인하지 못했습니다: %s" % r["err"])]
    if r.get("keys") and r.get("pages", 0) != r.get("keys"):
        out.append(("전체", "인쇄면 장수(%s장)가 목록 건수(%s건)와 달라 일부를 확인하지 못했습니다"
                    % (format(r.get("pages", 0), ","), format(r.get("keys", 0), ","))))
    if r.get("printHits"):
        out.append(("전체", "인쇄면 글자에 «%s» %d곳이 남아 있습니다 (인쇄 %d장)"
                    % (MARTIAL_WORD, r["printHits"], r.get("pages", 0))))
    if sample:
        _note(ctx, "비상계엄 검사(--quick 표본): HTML 원문 %d곳 · 인쇄면 %d곳(표본 %d장·글자 %s자 / 전체 %d장 중·%d장씩 나눠 셈)"
              % (n_raw, r.get("printHits", 0), r.get("pages", 0),
                 format(r.get("printLen", 0), ","), r.get("totalKeys", 0), MARTIAL_CHUNK))
    else:
        _note(ctx, "비상계엄 검사: HTML 원문 %d곳 · 인쇄면 %d곳(인쇄 %d장·글자 %s자·%d장씩 나눠 셈)"
              % (n_raw, r.get("printHits", 0), r.get("pages", 0),
                 format(r.get("printLen", 0), ","), MARTIAL_CHUNK))
    return out


# ── 한국 공휴일 — 정본 계산식(tools/dm_holidays.py) 우선, 없으면 대체 표 KR_HOLIDAYS ──────────────
#   정본: tools/dm_holidays.py 의 holidays(year) — 「관공서의 공휴일에 관한 규정」(대통령령 제36290호)을
#         계산식으로 푼 것(2025 19일 · 2026 22일 · 2027 24일 · 2028 18일).
#   대체 표 KR_HOLIDAYS: 2025~2028. 정본 계산식 결과와 한 날짜도 다르지 않게 맞춘 표다(2026-12-29).
#     · tools/gate.py 처럼 같은 폴더에 dm_holidays.py 가 있으면 언제나 계산식 결과를 쓴다.
#     · pv-deploy/tools/ (GitHub Actions Gate Check)에는 dm_holidays.py 가 없어 이 표로 떨어진다.
#     · 표가 계산식과 어긋나거나 해가 지나 올해·내년을 못 덮으면 _holidayTableIssues() 가 잡는다.
KR_HOLIDAYS = {
    "2025-01-01", "2025-01-27", "2025-01-28", "2025-01-29", "2025-01-30", "2025-03-01",
    "2025-03-03", "2025-05-05", "2025-05-06", "2025-06-03", "2025-06-06", "2025-08-15",
    "2025-10-03", "2025-10-05", "2025-10-06", "2025-10-07", "2025-10-08", "2025-10-09",
    "2025-12-25",
    # ↑ 2025년 19일 (2025-06-03 대통령 선거일 더함)
    "2026-01-01", "2026-02-16", "2026-02-17", "2026-02-18", "2026-03-01", "2026-03-02",
    "2026-05-01", "2026-05-05", "2026-05-24", "2026-05-25", "2026-06-03", "2026-06-06",
    "2026-07-17", "2026-08-15", "2026-08-17", "2026-09-24", "2026-09-25", "2026-09-26",
    "2026-10-03", "2026-10-05", "2026-10-09", "2026-12-25",
    # ↑ 2026년 22일 (2026-05-01 노동절 · 2026-07-17 제헌절 더함)
    "2027-01-01", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-03-01",
    "2027-05-01", "2027-05-03", "2027-05-05", "2027-05-13", "2027-06-06", "2027-07-17",
    "2027-07-19", "2027-08-15", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16",
    "2027-10-03", "2027-10-04", "2027-10-09", "2027-10-11", "2027-12-25", "2027-12-27",
    # ↑ 2027년 24일 (2027-05-01·05-03·07-17·07-19 더함 / 대체공휴일 대상 아님인 2027-06-07 뺌)
    "2028-01-01", "2028-01-26", "2028-01-27", "2028-01-28", "2028-03-01", "2028-04-12",
    "2028-05-01", "2028-05-02", "2028-05-05", "2028-06-06", "2028-07-17", "2028-08-15",
    "2028-10-02", "2028-10-03", "2028-10-04", "2028-10-05", "2028-10-09", "2028-12-25",
    # ↑ 2028년 18일 (전에 0일)
}
KR_HOLIDAY_YEARS = (2025, 2026, 2027, 2028)        # 대체 표가 담은 해

_DM_HOLIDAYS_STATE = {"tried": False, "mod": None}
_HOLIDAY_YEAR_SETS = {}


def _dm_holidays_module():
    """정본 공휴일 계산식 — gate.py 와 같은 폴더의 dm_holidays.py 를 불러온다(없으면 None)."""
    if _DM_HOLIDAYS_STATE["tried"]:
        return _DM_HOLIDAYS_STATE["mod"]
    _DM_HOLIDAYS_STATE["tried"] = True
    f = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dm_holidays.py")
    mod = None
    if os.path.exists(f):
        try:
            import importlib.util
            spec = importlib.util.spec_from_file_location("dm_holidays", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
        except Exception:
            mod = None
    _DM_HOLIDAYS_STATE["mod"] = mod
    return mod


def _holiday_set_for_year(year):
    """그 해 공휴일(ISO 날짜) 집합 — 계산식 dm_holidays.holidays(year) 우선, 없으면 대체 표."""
    if year in _HOLIDAY_YEAR_SETS:
        return _HOLIDAY_YEAR_SETS[year]
    s = None
    H = _dm_holidays_module()
    if H is not None:
        try:
            s = {d.isoformat() for d in H.holidays(year)}
        except Exception:
            s = None
    if s is None:
        pre = "%04d-" % year
        s = {x for x in KR_HOLIDAYS if x.startswith(pre)}
    _HOLIDAY_YEAR_SETS[year] = s
    return s


def _is_offday(iso_str):
    y, m, d = map(int, iso_str.split("-"))
    wd = datetime.date(y, m, d).weekday()
    return wd >= 5 or iso_str in _holiday_set_for_year(y)


def _holidayTableIssues(today=None):
    """공휴일 대체 표 재발 방지 검사 — 문제 설명 글 목록(없으면 []).

    ① 대체 표가 담은 해(2025~2028)마다 정본 계산식 dm_holidays.holidays(year) 와 한 날짜씩 대조한다
       (계산식을 부를 수 없는 pv-deploy/tools/ 에서는 이 대조를 건너뛴다).
    ② 대체 표가 «올해»와 «내년»을 덮는지 본다 — 해가 지나 표에 그 해가 없으면 알린다.
    """
    out = []
    H = _dm_holidays_module()
    if H is not None:
        for y in KR_HOLIDAY_YEARS:
            try:
                calc = {d.isoformat() for d in H.holidays(y)}
            except Exception as e:
                out.append("%d년 — 정본 계산식 dm_holidays.holidays(%d)를 계산하지 못함: %s" % (y, y, str(e)[:80]))
                continue
            table = {x for x in KR_HOLIDAYS if x.startswith("%04d-" % y)}
            miss = sorted(calc - table)
            extra = sorted(table - calc)
            if miss or extra:
                out.append("%d년 대체 표가 계산식(dm_holidays)과 다름 — 빠짐 %d일(%s) · 잘못 들어 있음 %d일(%s)"
                           % (y, len(miss), ", ".join(miss[:4]) or "없음",
                              len(extra), ", ".join(extra[:4]) or "없음"))
    today = today or datetime.date.today()
    for y in (today.year, today.year + 1):
        if not any(x.startswith("%04d-" % y) for x in KR_HOLIDAYS):
            out.append("대체 표 KR_HOLIDAYS 에 %d년이 없음 — tools/dm_holidays.py holidays(%d) 결과로 표를 채워야 함"
                       % (y, y))
    return out


def holidayTableSelfcheck(verbose=True):
    """공휴일 대체 표 자가 시험 — python3 tools/gate.py --holiday-check (0 = 통과 / 1 = 문제)."""
    H = _dm_holidays_module()
    issues = _holidayTableIssues()
    if verbose:
        print("=" * 70)
        print("공휴일 대체 표 점검 | 정본 계산식 dm_holidays.py: %s"
              % ("있음 — 같은 폴더" if H is not None else "없음 — 대체 표 KR_HOLIDAYS 만 씀"))
        for y in KR_HOLIDAY_YEARS:
            tbl = sorted(x for x in KR_HOLIDAYS if x.startswith("%04d-" % y))
            line = "  %d년 대체 표 %d일" % (y, len(tbl))
            if H is not None:
                try:
                    c = {d.isoformat() for d in H.holidays(y)}
                    line += " · 계산식 %d일 — %s" % (len(c), "일치" if c == set(tbl) else "불일치")
                except Exception as e:
                    line += " · 계산식 오류 %s" % str(e)[:60]
            print(line)
        print("  오늘 %s · 대체 표가 담은 해: %s" % (datetime.date.today().isoformat(),
                                                ", ".join(str(y) for y in KR_HOLIDAY_YEARS)))
        if issues:
            print("문제 %d건:" % len(issues))
            for x in issues:
                print("  ✗ " + x)
        else:
            print("통과 — 문제 0건")
        print("=" * 70)
    return 1 if issues else 0


def dm_holidayDate(ctx):
    """각 날짜의 1차·2차·대금납부일이 주말·공휴일에 걸리지 않는지 검증"""
    tbl_bad = _holidayTableIssues()
    if tbl_bad:
        return [("공휴일표", "공휴일 대체 표 점검 실패 — " + " / ".join(tbl_bad))]
    dates = sorted(d for d in ctx["groups"].keys() if re.match(r"^\d{4}-\d{2}-\d{2}$", d))
    if not dates:
        return []
    js = """
    (dates) => {
      if (typeof calcDates !== 'function') return {err: 'no calcDates'};
      return dates.map(d => {
        const r = calcDates(d);
        return {
          bid: d,
          d1: r.d1 ? r.d1.toISOString().slice(0, 10) : '',
          d2: r.d2 ? r.d2.toISOString().slice(0, 10) : '',
          d3: r.d3 ? r.d3.toISOString().slice(0, 10) : '',
          d1Local: r.d1 ? (r.d1.getFullYear() + '-' + String(r.d1.getMonth()+1).padStart(2,'0') + '-' + String(r.d1.getDate()).padStart(2,'0')) : '',
          d2Local: r.d2 ? (r.d2.getFullYear() + '-' + String(r.d2.getMonth()+1).padStart(2,'0') + '-' + String(r.d2.getDate()).padStart(2,'0')) : '',
          d3Local: r.d3 ? (r.d3.getFullYear() + '-' + String(r.d3.getMonth()+1).padStart(2,'0') + '-' + String(r.d3.getDate()).padStart(2,'0')) : ''
        };
      });
    }
    """
    res = _open_dm_eval(ctx["path"], js, dates)
    if isinstance(res, dict) and res.get("err"):
        return [("전체", "공휴일 계산기(calcDates) 없음")]
    out = []
    for row in res:
        for lbl, key in [("1차기일", "d1Local"), ("2차기일", "d2Local"), ("대금납부", "d3Local")]:
            val = row.get(key) or ""
            if val and _is_offday(val):
                out.append((row["bid"], "%s(%s)이 주말·공휴일에 걸림" % (lbl, val)))
    return out


def dm_qrScan(ctx):
    """QR 그림을 실제로 스캔(cv2 + 비트맵 1:1 대조)해 URL과 일치하는지 검증"""
    det = cv2.QRCodeDetector()
    out = []
    for d, items in ctx["groups"].items():
        bad = []
        for it in items:
            code = str(it.get("code") or "")
            expected = str(it.get("qrUrl") or "").strip()
            b64 = ctx["qr"].get(code)
            if not b64 or not expected:
                continue
            arr = np.frombuffer(base64.b64decode(b64.split(",", 1)[1]), np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
            val, _, _ = det.detectAndDecode(img)
            if val:
                if val != expected:
                    bad.append("%s(스캔값 불일치)" % it.get("key"))
            else:
                matched = False
                for ec in (qrcode.constants.ERROR_CORRECT_M, qrcode.constants.ERROR_CORRECT_L):
                    for bs in (13, 12, 10):
                        qr = qrcode.QRCode(border=4, box_size=bs, error_correction=ec)
                        qr.add_data(expected)
                        qr.make(fit=True)
                        gen = np.array(qr.make_image(fill_color="black", back_color="white").convert("L"))
                        if gen.shape == img.shape and np.array_equal(gen, img):
                            matched = True
                            break
                    if matched:
                        break
                if not matched:
                    bad.append("%s(QR 변조·불일치)" % it.get("key"))
        if bad:
            out.append((d, "QR 실제 스캔 불일치 %d건: %s" % (len(bad), ", ".join(bad[:3]))))
    return out


def dm_routeCheck(ctx):
    """로컬 소유자 화면(owner-sample.html)에서 QR URL을 열어 노선도 화면이 열리는지 검증"""
    owner_html = os.path.abspath("pv-deploy/owner-sample.html")
    if not os.path.exists(owner_html):
        return [("전체", "로컬 소유자 화면 파일 없음")]
    # 각 날짜에서 1건씩 샘플 추출
    samples = []
    for d, items in sorted(ctx["groups"].items()):
        if items:
            samples.append((d, items[0]))
    _get_page(ctx["path"])
    pg = _BROWSER.new_page()
    out = []
    try:
        for d, it in samples:
            u = str(it.get("qrUrl") or "")
            m = URL_RE.match(u)
            if not m:
                continue
            qs = u.split("?", 1)[1]
            pg.goto("file://" + owner_html + "?" + qs, wait_until="load")
            pg.wait_for_timeout(60)
            info = pg.evaluate("""() => {
                const qcase = document.getElementById('q-case');
                const loginVisible = qcase ? (qcase.offsetParent !== null) : false;
                return {loginVisible, txt: (document.body.innerText || '').slice(0, 1500)};
            }""")
            case_no = str(it.get("case") or "").replace(" ", "")
            if info["loginVisible"]:
                out.append((d, "미배포 또는 코드 불일치(조회 입력화면 뜸)"))
            elif case_no and case_no not in info["txt"].replace(" ", ""):
                out.append((d, "노선도 화면에 사건번호(%s) 미표시" % it.get("case")))
    finally:
        pg.close()
    return out


def dm_sortOrder(ctx):
    """임차인 2명 이상 구간이 단건 맨 위부터 내림차순으로 정렬됐는지 확인"""
    js = """
    () => {
      const ord = (typeof ORDER !== 'undefined' && Array.isArray(ORDER)) ? ORDER : [];
      if (!ord.length) return {err: 'ORDER 없음'};
      // D-1(d1add) 제외, 복수 물건(같은 사건번호 2건 이상) 제외 후 단건에서 임차인 2명 이상 내림차순 검사
      const caseCnt = {};
      ord.forEach(it => {
        const k = String(it.case || '').replace(/\\[\\d+\\]$/, '');
        caseCnt[k] = (caseCnt[k] || 0) + 1;
      });
      const single = ord.filter(it => {
        if (it.d1 || it.d1flag || it.d1add) return false;
        const k = String(it.case || '').replace(/\\[\\d+\\]$/, '');
        return (caseCnt[k] || 0) === 1;
      });
      const counts = single.map(it => (it.ten || []).length);
      let seenLessThan2 = false;
      let prevGe2 = 9999;
      for (let i = 0; i < counts.length; i++) {
        const c = counts[i];
        if (c >= 2) {
          if (seenLessThan2) return {bad: true, msg: '임차인 2명 이상 건이 1명 이하 뒤에 나옴(단건 위치 ' + i + ')'};
          if (c > prevGe2) return {bad: true, msg: '임차인 내림차순 위반(' + prevGe2 + ' -> ' + c + ')'};
          prevGe2 = c;
        } else {
          seenLessThan2 = true;
        }
      }
      return {ok: true, len: ord.length, singleLen: single.length, topTen: counts[0] || 0};
    }
    """
    r = _open_dm_eval(ctx["path"], js)
    if r.get("bad"):
        return [("전체", r["msg"])]
    return []


def _check_search_no_dup(path, mode_label):
    js = """
    () => {
      const ord = (typeof ORDER !== 'undefined' && Array.isArray(ORDER)) ? ORDER : [];
      if (!ord.length) return {ok: true};
      const cnt = {};
      ord.forEach(it => { const c = String(it.case || ''); cnt[c] = (cnt[c] || 0) + 1; });
      const postD = (typeof POST_DATE !== 'undefined') ? POST_DATE : '';
      const cand = ord.find(it => cnt[String(it.case || '')] === 1 && String(it.sellDate || '') !== postD) || ord.find(it => cnt[String(it.case || '')] === 1);
      if (!cand) return {ok: true};
      const kw = String(cand.case || '').replace(/^\\d{4}\\s*타경\\s*/, '').trim();
      const q = document.getElementById('q');
      if (!q) return {bad: true, msg: '검색창(#q) 없음'};
      q.classList.remove('hid');
      q.value = kw;
      q.dispatchEvent(new Event('input', {bubbles: true}));
      if (typeof renderTable === 'function') renderTable();
      const trs = [...document.querySelectorAll('table tbody tr')];
      const exact = trs.filter(tr => tr.innerText.includes(cand.case));
      if (exact.length > 1) {
        return {bad: true, msg: '검색 시 동일 사건 2줄 이상 중복(' + cand.case + ' -> ' + exact.length + '줄)'};
      }
      return {ok: true, checked: cand.case, rows: exact.length};
    }
    """
    r = _open_dm_eval(path, js)
    if r.get("bad"):
        return [(mode_label, r["msg"])]
    return []


def dm_searchOpen(ctx):
    """PC·휴대폰 모두 검색란이 미리 열려 있고 인쇄번호 조회 옆에서 화면 안에 들어오는지 검사"""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    errs = []
    for label, vp in [("PC", {"width": 1280, "height": 800}), ("휴대폰", {"width": 390, "height": 844})]:
        pg = _BROWSER.new_page(viewport=vp)
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(100)
        info = pg.evaluate("""() => {
          const q = document.getElementById('q');
          const b = document.getElementById('btnSearch');
          if (!q || !b) return {ok: false, reason: '검색 요소 없음'};
          const qr = q.getBoundingClientRect(), br = b.getBoundingClientRect();
          const qVis = qr.width > 50 && qr.height > 15 && getComputedStyle(q).display !== 'none';
          const inVp = qr.right <= window.innerWidth && br.right <= window.innerWidth;
          const qLeft = qr.right <= br.left + 2;
          return {ok: qVis && inVp && qLeft, qVis, inVp, qLeft};
        }""")
        pg.close()
        if not info.get("ok"):
            errs.append(("검색란", f"{label} 화면 검색란 이상: {info}"))
    return errs


def dm_searchNoDup(ctx):
    """6일치 전체 상태에서 검색 시 같은 사건이 2줄로 중복 표시되지 않는지 확인"""
    return _check_search_no_dup(ctx["path"], "검색")


def pre_singleBody(ctx):
    """단독 소유자용(A종) 속지 가운데 본문, 개시일 치환 및 3단 비겹침 검사"""
    _get_page(ctx["path"])
    pg = _BROWSER.new_page(viewport={"width": 1200, "height": 1400})
    pg.goto("file://" + os.path.abspath(ctx["path"]), wait_until="load")
    pg.wait_for_timeout(120)
    res = pg.evaluate("""() => {
      const it = ITEMS.find(x => (typeof isBType === 'function') ? !isBType(x) : (!x.share && !x.shareOwn));
      if (!it) return {ok: false, reason: '단독 소유자 건 없음'};
      buildPages([it.key]);
      const pa = document.getElementById('printArea');
      pa.style.position = 'static';
      pa.style.display = 'block';
      const page = pa.querySelector('.page');
      const body = page ? page.querySelector('.p36-pre-a') : null;
      const prof = page ? page.querySelector('.p36-box') : null;
      if (!body || !prof) return {ok: false, reason: '단독 속지 또는 하단 표 없음'};
      const txt = body.innerText || '';
      const hasMain = txt.includes('경매부동산을 살릴 수 있는 시간은 충분합니다.');
      /* v8(2026-12-15): «막을 필요가 없습니다» → «막을 필요 없습니다» 로 고쳤는지, */
      const hasHomi = txt.includes('굳이 ‘가래’로 막을 필요 없습니다.');
      const noJosa = !txt.includes('막을 필요가 없습니다');
      /* 3번 제목 글자를 14→13 비율(×13/14)로 살짜 줄였는지 */
      const sh = body.querySelectorAll('.pa-sh');
      let sizeOk = false, s1 = 0, s3 = 0;
      if (sh.length >= 3) {
        s1 = parseFloat(getComputedStyle(sh[0]).fontSize);
        s3 = parseFloat(getComputedStyle(sh[2]).fontSize);
        sizeOk = s3 < s1 && Math.abs((s3 / s1) - (13 / 14)) < 0.02;
      }
      const hasEmptyDt = txt.includes('2026. ○○. ○○.');
      const overlap = body.getBoundingClientRect().bottom >= prof.getBoundingClientRect().top;
      return {ok: hasMain && hasHomi && noJosa && sizeOk && !hasEmptyDt && !overlap,
              hasMain, hasHomi, noJosa, sizeOk, s1, s3, hasEmptyDt, overlap};
    }""")
    pg.close()
    if not res.get("ok"):
        return [("단독속지", f"단독 소유자용 속지 이상: {res}")]
    return []


# ── v8 (2026-12-15) 견본·인쇄면 검사 4개 ─────────────────────────────
def _dm_scan(ctx):
    """인쇄면 전수 계측 — 한 번만 만들어 여러 검사가 함께 쓴다.

    모든 장을 실제로 만들고 받는 주소의 줄수·첫줄 채움률·숫자 갈라짐·바코드·본문 간격을 잰다.
    """
    if "__scan" in ctx:
        return ctx["__scan"]
    mode = ctx.get("mode", "bid")
    js = """
    (mode) => {
      const keys = (mode === 'pre')
        ? ITEMS.map(x => x.key)
        : ((typeof RAW !== 'undefined' ? RAW : []).map(x => x.key));
      buildPages(keys);
      const out = [];
      for (const p of document.querySelectorAll('#printArea .page.p36')) {
        const a = p.querySelector('.p36-raddr');
        const rn = p.querySelector('.p36-rname');
        const bar = p.querySelector('.p36-barcode');
        const cod = p.querySelector('.p36-code');
        const bd = p.querySelector('.p36-pre') || p.querySelector('.p36-items');
        const bx = p.querySelector('.p36-box');
        const lh = a ? (parseFloat(getComputedStyle(a).lineHeight) || 19.17) : 19.17;
        const ar = a ? a.getBoundingClientRect() : null;
        let fill = null, lines = 0, split = false;
        if (a) {
          lines = Math.round(ar.height / lh);
          /* 줄마다 [왼끝, 오른끝] 을 모아 첫 줄 채움률을 낸다(글자 덩어리가 여러 개라 rect 도 여러 개) */
          const rg = document.createRange(); rg.selectNodeContents(a);
          const rc = [...rg.getClientRects()].filter(x => x.width > 0.5);
          /* 같은 줄의 조각들은 top 이 1px 안팎씩 다르다 — 3px 안은 한 줄로 묶는다 */
          const sorted = rc.slice().sort((x, y) => x.top - y.top);
          const cl = [];
          for (const r of sorted) {
            const last = cl[cl.length - 1];
            if (last && Math.abs(r.top - last.top) <= 3) {
              last.l = Math.min(last.l, r.left); last.r = Math.max(last.r, r.right);
            } else cl.push({top: r.top, l: r.left, r: r.right});
          }
          lines = cl.length || lines;
          if (cl.length === 2) fill = +((cl[0].r - cl[0].l) / ar.width).toFixed(3);
          /* 줄이 바뀌는 자리에서 숫자·단위가 갈라졌는지 (예 1902호 → 19 / 02호) */
          const wk = document.createTreeWalker(a, NodeFilter.SHOW_TEXT);
          const rg2 = document.createRange();
          let prevLine = null, prevCh = '', n2, sawSpace = false;
          while ((n2 = wk.nextNode())) {
            const t = n2.textContent || '';
            for (let i = 0; i < t.length; i++) {
              rg2.setStart(n2, i); rg2.setEnd(n2, i + 1);
              const r = rg2.getBoundingClientRect();
              /* 줄 끝에서 사라진 공백은 «띄어서 줄이 바뀐 것»이라 갈라짐이 아니다 */
                            if (!r.width) { if (t[i].trim() === '') sawSpace = true; continue; }
              const ln = Math.round(r.top);
              if (prevLine !== null && ln !== prevLine) {
                const c = t[i];
                if (!sawSpace && ((/[0-9]/.test(prevCh) && /[0-9]/.test(c)) ||
                    (/[0-9]/.test(prevCh) && /[동호층길로가지리번]/.test(c)))) split = true;
                sawSpace = false;
              } else if (prevLine !== null && ln === prevLine) {
                sawSpace = false;
              }
              prevLine = ln; prevCh = t[i];
            }
          }
        }
        const br = bar ? bar.getBoundingClientRect() : null;
        const cr = cod ? cod.getBoundingClientRect() : null;
        out.push({
          key: p.getAttribute('data-key'), lines: lines, fill: fill, split: split,
          over: a ? a.classList.contains('p36-over') : false,
          barW: br ? +br.width.toFixed(1) : 0, barH: br ? +br.height.toFixed(1) : 0,
          barN: bar ? bar.querySelectorAll('rect').length : 0,
          barGap: (br && cr) ? +(br.top - cr.bottom).toFixed(1) : null,
          bodyBot: (bd && bx) ? +bd.getBoundingClientRect().bottom.toFixed(1) : null,
          boxTop: bx ? +bx.getBoundingClientRect().top.toFixed(1) : null,
          bodyCls: bd ? String(bd.className) : '',
          /* 2026-12-16 — 인쇄면 받는 주소·받는 사람 이름의 실제 글자 (시·도·끝 숫자 검사용) */
          raddr: a ? (a.textContent || '').replace(/\\s+/g, ' ').trim() : '',
          rname: rn ? (rn.textContent || '').replace(/\\s+/g, ' ').trim() : '',
        });
      }
      return {pages: out.length, rows: out};
    }
    """
    ctx["__scan"] = _open_dm_eval(ctx["path"], js, mode)
    return ctx["__scan"]


def dm_senderBarcode(ctx):
    """보내는 주소(고유번호) 바로 아래 상징 바코드가 모든 장에 찍히는지"""
    sc = _dm_scan(ctx)
    bad = []
    for r in sc["rows"]:
        if r["barN"] < 2 or r["barW"] < 120 or r["barH"] < 20:
            bad.append(r["key"])
        elif r["barGap"] is not None and (r["barGap"] < -1 or r["barGap"] > 12):
            bad.append("%s(위치 %.1f)" % (r["key"], r["barGap"]))
    if bad:
        return [("전체", "보내는 주소 아래 바코드 없음·위치 이상 %d장: %s" % (len(bad), ", ".join(map(str, bad[:4]))))]
    return []


PROVINCE_START_RE = re.compile(
    r"^(?:서울|부산|대구|인천|광주|대전|울산|세종|경기|강원|충북|충남|전북|전남광주|전남|경북|경남|제주)(?:\s|$)"
    r"|^(?:서울특별시|부산광역시|대구광역시|인천광역시|광주광역시|대전광역시|울산광역시|세종특별자치시"
    r"|경기도|강원특별자치도|강원도|충청북도|충청남도|전북특별자치도|전라북도|전남광주통합특별시|전라남도|경상북도|경상남도"
    r"|제주특별자치도|제주도)(?:\s|$)"
)
# 2026-12-17 — «전남광주»(전남광주통합특별시)는 광주 5구와 전남 22개 시·군을 모두 쓴다
JEONNAM_GU = ("동구", "서구", "남구", "북구", "광산구")
JEONNAM_CITIES = (
    "목포시", "여수시", "순천시", "나주시", "광양시",
    "담양군", "곡성군", "구례군", "고흥군", "보성군", "화순군", "장흥군", "강진군", "해남군",
    "영암군", "무안군", "함평군", "영광군", "장성군", "완도군", "진도군", "신안군",
)
PRINT_NAME_TAIL_RE = re.compile(r"(?:외\s*\d+|\d+)$")
# 2026-12-17 — 시·도 바로 뒤에 와야 하는 시·군·구 (도로명주소 «서울 테헤란로» 같은 앞머리 빠짐을 잡는다)
DISTRICT_TAIL_RE = re.compile(r"(?:시|군|구)$")


def addr_district_ok(addr):
    """주소 앞머리에 «시·도 + 시·군·구»가 있는지 잰다.

    - «세종»으로 시작하면 시·군·구가 없는 것이 정상이라 통과.
    - «전남광주»처럼 묶여 적힌 표기는 광주 5구(동구·서구·남구·북구·광산구)와
      전남 22개 시·군(목포·여수·순천·나주·광양시, 17개 군) 기준으로 본다.
    반환: (통과?, 앞머리 두 낱말)"""
    toks = str(addr or "").split()
    if not toks:
        return False, ""
    prov = toks[0]
    if prov.startswith("세종"):
        return True, prov
    if len(toks) < 2:
        return False, prov
    head = prov + " " + toks[1]
    if not DISTRICT_TAIL_RE.search(toks[1]):
        return False, head
    if prov.startswith("전남광주") and toks[1] not in JEONNAM_GU + JEONNAM_CITIES:
        return False, head
    return True, head


def _pre_case_by_key(ctx):
    return {("PRE-" + str(it.get("case") or "")): it.get("case") for it in ctx["items"]}


def pre_addrProvinceRequired(ctx):
    """IF (받는 주소 앞머리에 «시·도 + 시·군·구»가 없음) → 차단.

    2026-12-17 강화 — 종전에는 시·도만 보았는데, «경기 풍산로89번길 31»처럼
    시·도만 있고 시·군·구가 빠진 주소가 그대로 나갔다. 이제 데이터의 road와
    실제 인쇄면(.p36-raddr) 글자 모두 «시·도 바로 뒤에 ~시/~군/~구»를 잰다.
    - «세종»은 시·군·구가 없는 것이 정상이라 통과.
    - «전남광주» 묶음 표기는 광주 5구(동구·서구·남구·북구·광산구)와 전남 22개 시·군 기준으로 본다.
    - road가 비어 인쇄면이 지번주소로 대신 찍힌 건은 지번주소 앞머리로 잰다.
    «울산역로 274»처럼 도로 이름이 시·도 글자로 시작해도 뒤에 공백이 없으면 시·도가 아니다."""
    sc = _dm_scan(ctx)
    if not sc["rows"] or (ctx["items"] and len(sc["rows"]) != len(ctx["items"])):
        return [("전체", "인쇄면 %d장이 데이터 %d건과 맞지 않아 확인하지 못했습니다" % (len(sc["rows"]), len(ctx["items"])))]
    cases = _pre_case_by_key(ctx)
    bad, bad_dist, bad_road = [], [], []
    for r in sc["rows"]:
        addr = str(r.get("raddr") or "").strip()
        if not PROVINCE_START_RE.match(addr):
            bad.append("%s «%s»" % (cases.get(r.get("key"), r.get("key")), addr[:28]))
            continue
        ok_d, head = addr_district_ok(addr)
        if not ok_d:
            bad_dist.append("%s «%s»" % (cases.get(r.get("key"), r.get("key")), head[:28]))
    # 데이터 road 앞머리도 같은 기준으로 (인쇄면은 지번으로 대신 찍혔을 수 있다)
    for it in ctx["items"]:
        road = str(it.get("road") or "").strip()
        if not road:
            continue
        ok_d, head = addr_district_ok(road)
        if not ok_d:
            bad_road.append("%s «%s»" % (it.get("case"), head[:28]))
    out = []
    if bad:
        out.append(("전체", "받는 주소 맨 앞에 시·도 없음 %d장: %s" % (len(bad), ", ".join(bad[:4]))))
    if bad_dist:
        out.append(("전체", "인쇄면 받는 주소에 시·도 뒤 시·군·구 없음 %d장: %s" % (len(bad_dist), ", ".join(bad_dist[:4]))))
    if bad_road:
        out.append(("전체", "데이터 road에 시·도 뒤 시·군·구 없음 %d건: %s" % (len(bad_road), ", ".join(bad_road[:4]))))
    if not out:
        _note(ctx, "받는 주소 시·도+시·군·구 확인: 인쇄면 %d장 · road %d건 모두 갖춤"
              % (len(sc["rows"]), sum(1 for it in ctx["items"] if str(it.get("road") or "").strip())))
    return out


def pre_zipRequiredAfter20261214(ctx):
    """IF (개시일 2026.12.14 이후인데 우편번호 5자리가 비어 있음) → 차단.

    2026-12-14 사장님 확정 — 그날 이후 물건은 상세화면에서 우편번호를 직접 받아 오므로
    빈 우편번호가 있으면 수집이 빠진 것이다. 종전(2026.12.11 이하) 빈 우편번호는
    화면 직접 입력 대상으로 두고 경고만 한다(19번 항목)."""
    bad = []
    for it in ctx["items"]:
        dt = str(it.get("open") or "").strip().replace("-", ".")
        if not dt or dt < "2026.12.14":
            continue
        z = str(it.get("zip") or "").strip()
        if not ZIP_RE.match(z):
            bad.append("%s(%s·%s)" % (it.get("case"), it.get("open"), z or "빈칸"))
    if bad:
        return [("전체", "개시일 2026.12.14 이후인데 우편번호 빈칸 %d건: %s" % (len(bad), ", ".join(bad[:4])))]
    n = sum(1 for it in ctx["items"] if str(it.get("open") or "").replace("-", ".") >= "2026.12.14")
    _note(ctx, "우편번호 필수(개시일 2026.12.14 이후): %d건 모두 5자리" % n)
    return []


def pre_nameNoTrailingDigits(ctx):
    """IF (인쇄면 받는 사람 이름에 끝 숫자 또는 '외N'이 남아 있음) → 차단.

    실제 인쇄면(.p36-rname) 글자에서 «귀하»를 뗀 이름의 끝을 잰다."""
    sc = _dm_scan(ctx)
    if not sc["rows"] or (ctx["items"] and len(sc["rows"]) != len(ctx["items"])):
        return [("전체", "인쇄면 %d장이 데이터 %d건과 맞지 않아 확인하지 못했습니다" % (len(sc["rows"]), len(ctx["items"])))]
    cases = _pre_case_by_key(ctx)
    bad = []
    for r in sc["rows"]:
        nm = str(r.get("rname") or "").strip()
        base = re.sub(r"\s*귀하\s*$", "", nm).strip()
        if PRINT_NAME_TAIL_RE.search(base):
            bad.append("%s «%s»" % (cases.get(r.get("key"), r.get("key")), nm[:24]))
    if bad:
        return [("전체", "인쇄면 받는 사람 이름에 끝 숫자·외N 남음 %d장: %s" % (len(bad), ", ".join(bad[:4])))]
    _note(ctx, "인쇄면 받는 사람 이름 끝 숫자·외N 확인: %d장 모두 없음" % len(sc["rows"]))
    return []


def dm_recvAddr2LineOrRed(ctx):
    """받는 주소 2줄 채움 · 숫자+단위 안 갈라짐 · 3줄이면 빨간색 표시"""
    sc = _dm_scan(ctx)
    no_red = [r["key"] for r in sc["rows"] if r["lines"] >= 3 and not r["over"]]
    split = [r["key"] for r in sc["rows"] if r["split"]]
    big_gap = ["%s %.0f%%" % (r["key"], (r["fill"] or 0) * 100)
               for r in sc["rows"] if r["lines"] == 2 and r["fill"] is not None and r["fill"] < 0.80]
    out = []
    if no_red:
        out.append(("전체", "주소가 3줄인데 빨간색(주소 초과) 표시가 없는 장 %d: %s"
                    % (len(no_red), ", ".join(map(str, no_red[:4])))))
    if split:
        out.append(("전체", "줄이 바뀔 때 숫자·동·호가 갈라진 주소 %d장: %s"
                    % (len(split), ", ".join(map(str, split[:4])))))
    if big_gap:
        out.append(("전체", "2줄인데 첫 줄 오른쪽이 크게 빈 주소 %d장: %s" % (len(big_gap), ", ".join(big_gap[:4]))))
    return out



def pre_coownerBody(ctx):
    """공유자용(B종) 속지 — 공유자 건에만 나오고, 개시일이 박히고, 아랫단 표와 겹치지 않는지"""
    js = """
    () => {
      const B = (x) => (typeof isBType === 'function') ? isBType(x) : (x.share || x.shareOwn);
      const sh = ITEMS.filter(B);
      const one = ITEMS.filter(x => !B(x));
      if (!sh.length) return {ok: false, reason: '공유자 건이 없음'};
      if (!one.length) return {ok: false, reason: '단독 소유자 건이 없음'};
      const o = {nShare: sh.length};
      buildPages([sh[0].key]);
      const p = document.querySelector('#printArea .page.p36');
      const b = p ? p.querySelector('.p36-pre-b') : null;
      const bx = p ? p.querySelector('.p36-box') : null;
      const txt = b ? (b.innerText || '') : '';
      o.missing = ['다른 공유지분만이', '경매가 시작되었습니다.', '그러나 나와 상관없는,', '다른 공유지분만의 경매',
        '방치하면, 결국 부동산', '경매될 수 있습니다.', '굳이 ‘가래’로 막을 필요 없습니다.',
        '내 빚도 아니고', '낯선 사람이 다른 공유지분을 낙찰받아', '공유지분 낙찰자가 내 부동산에',
        '불안하신가요?', '입찰 전에 내 공유지분과 부동산을 지킬 방법', '연금 생활자라 회생·파산이 안될까봐',
        '불가피한 소송', '다른 공유지분 살리기'
      ].filter(t => txt.indexOf(t) < 0);
      /* v4(2026-12-16) — 경매개시일 속지 3번 제목은 «다른 공유지분 정리»(견본 v4 확정).
         낙찰용 속지는 종전 «다른 공유자지분 정리» 그대로라 모드별로 기대 문구를 나눈다. */
      const bTitle = (typeof MODE !== 'undefined' && MODE === 'pre')
        ? '낙찰대금납부 전, 다른 공유지분 정리' : '낙찰대금납부 전, 다른 공유자지분 정리';
      if (txt.indexOf(bTitle) < 0) o.missing.push(bTitle);
      o.emptyDate = txt.indexOf('○○') >= 0;
      o.hasDate = /\\d{4}\\.\\s*\\d{2}\\.\\s*\\d{2}\\./.test(txt);
      o.overlap = (b && bx) ? (b.getBoundingClientRect().bottom >= bx.getBoundingClientRect().top) : true;
      o.sections = b ? b.querySelectorAll('.pa-sec').length : 0;
      o.mint = b ? b.querySelectorAll('.pa-mint div').length : 0;
      o.aBody = b ? txt.indexOf('귀하 소유의 부동산은') >= 0 : false;
      buildPages([one[0].key]);
      const p2 = document.querySelector('#printArea .page.p36');
      o.aOk = !!p2 && !!p2.querySelector('.p36-pre-a') && !p2.querySelector('.p36-pre-b');
      o.ok = o.missing.length === 0 && !o.emptyDate && o.hasDate && !o.overlap && !o.aBody
             && o.sections === 3 && o.mint === 5 && o.aOk;
      return o;
    }
    """
    r = _open_dm_eval(ctx["path"], js)
    if not r.get("ok"):
        return [("공유자속지", "B종(공유자용) 속지 이상: %s" % str({k: v for k, v in r.items() if k != "ok"}))]
    return []


def pre_batangFont(ctx):
    """A종·B종 속지 본문이 함초롬바탕(세리프)으로 찍히는지 — 지정한 글꼴 순서 + 실제 글자 모양"""
    js = """
    () => {
      const need = ['HCR Batang', '함초롬바탕', 'UnBatang', 'Batang', 'NanumMyeongjo'];
      const draw = (font) => {
        const c = document.createElement('canvas'); c.width = 400; c.height = 80;
        const x = c.getContext('2d');
        x.fillStyle = '#fff'; x.fillRect(0, 0, 400, 80);
        x.fillStyle = '#000'; x.font = '44px ' + font;
        x.fillText('경매부동산 가나다', 4, 56);
        return c.toDataURL();
      };
      const serif = draw("'Noto Serif CJK KR'");
      const sans = draw("'Noto Sans CJK KR'");
      const out = {};
      const one = (sel, tag) => {
        buildPages([ITEMS.filter(x => { const B = (typeof isBType === 'function') ? isBType(x) : (x.share || x.shareOwn); return tag ? B : !B; })[0].key]);
        const el = document.querySelector('#printArea .page .p36-pre');
        if (!el) return {sel: sel, err: '속지 본문 없음'};
        const fam = getComputedStyle(el).fontFamily;
        const flat = fam.split(',').map(s => s.trim().replace(/^['"]|['"]$/g, ''));
        const orderOk = need.every((f, i) => flat.indexOf(f) >= 0 && (i === 0 || flat.indexOf(f) > flat.indexOf(need[i - 1])));
        const pix = draw(fam);
        return {sel: sel, fam: fam, orderOk: orderOk, eqSerif: pix === serif, eqSans: pix === sans};
      };
      out.a = one('.p36-pre-a', false);
      out.b = one('.p36-pre-b', true);
      const bad = [];
      ['a', 'b'].forEach(k => {
        const r = out[k];
        if (r.err) bad.push(k + ':' + r.err);
        else if (!r.orderOk) bad.push(k + ':글꼴 순서 아님(' + r.fam + ')');
        else if (r.eqSans) bad.push(k + ':고딕으로 찍힘');
      });
      return {ok: bad.length === 0, bad: bad, a: out.a, b: out.b};
    }
    """
    r = _open_dm_eval(ctx["path"], js)
    if not r.get("ok"):
        return [("속지글꼴", "함초롬바탕(세리프) 적용 이상: %s" % ", ".join(r.get("bad") or []))]
    return []


def pre_searchNoDup(ctx):
    """개시일 DM에서 검색 시 같은 사건이 2줄로 중복 표시되지 않고 V46.on 방어가 있는지 확인"""
    raw_txt = ctx.get("raw_text") or open(ctx["path"], encoding="utf-8", errors="ignore").read()
    if "V46.on) || d === V9_CUR.post" not in raw_txt:
        return [("검색", "xdayRows에 V46.on 중복 차단 조건 누락")]
    return _check_search_no_dup(ctx["path"], "검색")


def dm_rawCount(ctx):
    """가용한 원본 덤프 건수(12-11, 12-10, 12-09 등)와 DM 파일 건수 1:1 대조"""
    # R4(261228): 원본 덤프는 downloads 정리 때 지워질 수 있다 → 고정 자리(_기준자료/, 바이트 그대로 사본)를 먼저 본다.
    #   고정 자리에 없으면 예전 downloads 경로로 떨어지고, 둘 다 없으면 지금처럼 차단 문구를 낸다.
    _fixed = os.path.join(_ROOT, "_기준자료", "dm_rawCount_dump_bid_20261211.json")
    _legacy = "downloads/1a26f77257a8cd61_ANGjdJ9r_dump_bid_20261211 (2).json"
    checks = [
        ("2026-12-11", _fixed if os.path.exists(_fixed) else _legacy),
    ]
    out = []
    for dt, path in checks:
        if not os.path.exists(path):
            out.append((dt, "원본 덤프 파일 없음: %s" % path))
            continue
        raw = json.load(open(path, encoding="utf-8"))
        raw_cnt = len(raw) if isinstance(raw, list) else len(raw.get("items") or [])
        dm_cnt = len(ctx["groups"].get(dt) or [])
        if dm_cnt == 0:
            # 6일 창 밖으로 밀려 영구 검색 색인(ARCHIVE_SEARCH)에만 남은 날짜도 대조한다.
            dm_cnt = len((ctx.get("arch") or {}).get(dt) or [])
        if dm_cnt != raw_cnt:
            out.append((dt, "원본 덤프 %d건 vs DM %d건 불일치" % (raw_cnt, dm_cnt)))
    return out


def dm_crossCode(ctx):
    """낙찰용 고유번호와 경매개시일용 고유번호 교차 중복 확인"""
    pre_files = sorted(glob.glob("downloads/DM발송_경매개시일용_*.html"))
    if not pre_files:
        return []
    # O6(261228): encrypt_dm.pick_source 와 같은 규칙 — 이름에 백업·before·.bak 이 든 사본은 빼고 mtime 최신을 고른다.
    #   (예전엔 알파벳순 마지막 = «…_최종_백업_…» 낡은 판과 비교했다.) 사본뿐이면 예전처럼 정렬 마지막으로 폴백.
    pre_cands = [p for p in pre_files
                 if not any(k in os.path.basename(p) for k in ("백업", "before", ".bak"))]
    pre_pick = max(pre_cands, key=lambda p: os.path.getmtime(p)) if pre_cands else pre_files[-1]
    _note(ctx, "개시일용 DM 비교 파일: %s (사본 제외 mtime 최신%s)"
          % (os.path.basename(pre_pick), "" if pre_cands else " · 후보 없어 정렬 마지막 폴백"))
    pre_ctx = load_pre(pre_pick)
    pre_codes = {str(it.get("code") or "") for it in pre_ctx["items"] if it.get("code")}
    _drop_page(pre_pick)           # 2026-12-28 R5 — 대조만 하고 개시일 7MB 창은 닫는다(메모리 회수)
    bid_codes = {str(it.get("code") or "") for items in ctx["groups"].values() for it in items if it.get("code")}
    overlap = sorted(pre_codes & bid_codes)
    if overlap:
        return [("전체", "개시일용과 고유번호 %d건 겹침(예: %s)" % (len(overlap), ", ".join(overlap[:5])))]
    return []


# ── 경매개시일 DM 검사 함수들 ───────────────────────────────
DATE_DOT_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")


def pre_hasData(ctx):
    out = []
    if not ctx["items"]:
        return [("전체", "PRE_RAW 데이터 0건")]
    meta_dates = set(ctx["meta"].get("dates") or [])
    raw_dates = {d for d in ctx["groups"].keys() if d}
    missing = sorted(raw_dates - meta_dates)
    if missing:
        out.append((missing[0], "PRE_META.dates에 날짜 누락: %s" % ", ".join(missing)))
    return out


def pre_countMatch(ctx):
    out = []
    total = len(ctx["items"])
    meta_cnt = ctx["meta"].get("count")
    if meta_cnt is not None and total != meta_cnt:
        out.append(("전체", "건수 불일치: 실제 %d건 vs PRE_META %d건" % (total, meta_cnt)))
    by_date = ctx["meta"].get("byDate") or {}
    for d, items in ctx["groups"].items():
        if d in by_date and len(items) != by_date[d]:
            out.append((d, "날짜별 건수 불일치: 실제 %d건 vs %d건" % (len(items), by_date[d])))
    return out


def pre_openDate(ctx):
    bad = [it.get("case") for it in ctx["items"] if not DATE_DOT_RE.match(str(it.get("open") or "").strip())]
    return [("전체", "개시결정일 빈칸·형식오류 %d건" % len(bad))] if bad else []


def pre_caseInfo(ctx):
    bad = [it.get("open") for it in ctx["items"]
           if not (str(it.get("courtFull") or "").strip() or str(it.get("court") or "").strip())
           or not (str(it.get("caseNo") or "").strip() or str(it.get("caseDisp") or "").strip())]
    return [("전체", "법원·사건번호 빈칸 %d건" % len(bad))] if bad else []


def pre_owner(ctx):
    bad = [it.get("case") for it in ctx["items"] if not str(it.get("owner") or "").strip()]
    return [("전체", "소유자 빈칸 %d건" % len(bad))] if bad else []


def pre_noTrust(ctx):
    bad = [it.get("case") for it in ctx["items"] if "신탁" in str(it.get("owner") or "")]
    return [("전체", "신탁 소유자 포함 %d건: %s" % (len(bad), ", ".join(map(str, bad[:3]))))] if bad else []


def pre_usage(ctx):
    out = []
    bad = [it.get("case") for it in ctx["items"] if not str(it.get("usage") or "").strip()]
    if bad:
        out.append(("전체", "용도 빈칸 %d건" % len(bad)))
    bldg = sum(1 for it in ctx["items"] if str(it.get("usage") or "").strip() == "건물")
    if bldg == 0:
        out.append(("전체", "용도 '건물' 0건 (220행 포함 규칙 확인 필요)"))
    return out


EXCLUDED_LAND_USAGES = {
    "전", "답", "임야", "대지", "잡종지", "도로", "과수원", "주차장용지", "공장용지",
    "기타토지", "하천", "구거", "유지", "제방", "염전", "묘지", "공원", "유원지",
    "철도용지", "학교용지", "체육용지", "종교용지", "목장용지", "창고용지",
    "주유소용지", "양어장용지", "광천지", "사적지", "수도용지", "토지",
}


def pre_noLand(ctx):
    bad = [
        f"{it.get('case', '')}({it.get('usage', '')})"
        for it in ctx["items"]
        if str(it.get("usage") or "").strip() in EXCLUDED_LAND_USAGES
    ]
    return [("전체", f"제외 용도(토지 등) 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


SHARE_CANDIDATE_RE = re.compile(r"(?:외\s*\d+|등\s*\d*명?|[\/·,]|(?<!\d)\d)$|등\s+\d+|[/·,]")


def _is_share_reg_unverified(r):
    is_shared = bool(r.get("share") or r.get("shareOwn"))
    if not is_shared:
        return False
    checked = r.get("shareRegChecked")
    if checked is False:
        return True
    if checked:
        return False
    dt = str(r.get("open") or r.get("openDate") or "").strip()
    if dt and dt <= "2026.12.09":
        return False
    return True


def pre_shareRegVerified(ctx):
    bad = [
        f"{it.get('case', '')}({it.get('owner', '')})"
        for it in ctx["items"]
        if _is_share_reg_unverified(it)
    ]
    return [("전체", f"등기부(요약표·갑구) 미확인 공유자 표시 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def pre_shareUnknownAsSingle(ctx):
    """등기부등본이 없어 확인하지 못한 건(shareRegChecked === false)은
    «소유자 단독»으로 처리해 A종으로 보낸다(2026-12-16 사장님 확정).
    미확인인데 B종(공유)으로 표시되면 차단한다."""
    bad = []
    for it in ctx["items"]:
        if it.get("shareRegChecked") is not False:
            continue
        if it.get("shareOwn") is True or it.get("share") is True:
            bad.append(f"{it.get('case', '')}({it.get('owner', '')})")
    if not bad:
        return []
    return [("전체", "등기부 없음(미확인)인데 공유(B종)로 표시 %d건: %s" % (len(bad), ", ".join(bad[:5])))]


def pre_addr(ctx):
    bad = [it.get("case") for it in ctx["items"] if not str(it.get("addr") or "").strip()]
    return [("전체", "지번주소 빈칸 %d건" % len(bad))] if bad else []


def pre_zipValid(ctx):
    bad = []
    for it in ctx["items"]:
        z = str(it.get("zip") or "").strip()
        if z and (not ZIP_RE.match(z) or z == "00000"):
            bad.append(it.get("case"))
    return [("전체", "우편번호 형식오류 %d건: %s" % (len(bad), ", ".join(map(str, bad[:3]))))] if bad else []


def pre_zipMissing(ctx):
    miss = [it.get("case") for it in ctx["items"] if not str(it.get("zip") or "").strip()]
    return [("전체", "우편번호 미확보 빈칸 %d건 (화면 직접 입력 대상)" % len(miss))] if miss else []


def pre_code(ctx):
    out = []
    no_code = [it.get("case") for it in ctx["items"] if not str(it.get("code") or "").strip()]
    if no_code:
        out.append(("전체", "고유번호 빈칸 %d건" % len(no_code)))
    seen = {}
    for it in ctx["items"]:
        c = str(it.get("code") or "").strip()
        if c:
            seen.setdefault(c, []).append((it.get("court"), it.get("caseNo")))
    dup = {c: v for c, v in seen.items() if len(set(v)) > 1}
    if dup:
        out.append(("전체", "고유번호 중복 %d개: %s" % (len(dup), list(dup.items())[:2])))
    return out


def pre_url(ctx):
    bad = []
    for it in ctx["items"]:
        u = str(it.get("qrUrl") or "").strip()
        m = URL_RE.match(u)
        if not m or m.group(4) != str(it.get("code") or ""):
            bad.append(it.get("case"))
    return [("전체", "URL 없음·불일치 %d건: %s" % (len(bad), ", ".join(map(str, bad[:3]))))] if bad else []


def pre_noBid(ctx):
    bad = [it.get("case") for it in ctx["items"] if it.get("bid") not in (None, "", 0) or it.get("sellPrice") not in (None, "", 0)]
    return [("전체", "낙찰가 섞임(새지 않음 위반) %d건" % len(bad))] if bad else []


def pre_noSv(ctx):
    bad = [it.get("case") for it in ctx["items"] if str(it.get("sv") or "").strip()]
    return [("전체", "송달이의 섞임(새지 않음 위반) %d건" % len(bad))] if bad else []


def pre_noTen(ctx):
    bad = [it.get("case") for it in ctx["items"] if it.get("ten")]
    return [("전체", "임차인 섞임(새지 않음 위반) %d건" % len(bad))] if bad else []


def pre_noSellDate(ctx):
    bad = [it.get("case") for it in ctx["items"] if str(it.get("sellDate") or "").strip()]
    return [("전체", "매각기일 섞임(새지 않음 위반) %d건" % len(bad))] if bad else []


def pre_noMixedBid(ctx):
    if ctx["bid_raw"]:
        return [("전체", "2종 분리 위반: 개시일 파일에 낙찰 RAW %d건 섞임" % len(ctx["bid_raw"]))]
    return []


def pre_road(ctx):
    miss = [it.get("case") for it in ctx["items"] if not str(it.get("road") or "").strip()]
    return [("전체", "도로명 빈칸 %d건 (원본에 없을 수 있음)" % len(miss))] if miss else []


def pre_qr(ctx):
    # v4(2026-12-16) — 인쇄면 QR 은 사건 열쇠별 QR_BY_ITEM 을 먼저 찾는다(종전에는 QR_BY_CODE 만 보아 전건 미생성으로 나왔다)
    qi = ctx.get("qr_item") or {}
    if qi and len(qi) >= len(ctx["items"]):
        return []
    miss = [it.get("case") for it in ctx["items"] if str(it.get("code") or "") not in ctx["qr"]]
    return [("전체", "개시일 QR 그림 미생성 %d건 (사건별 QR 없음)" % len(miss))] if miss else []


def pre_noAppraisalLeak(ctx):
    """개시일 화면 테이블 전체(thead+tbody) 및 본문에 감정가(appraisal)가 새지 않는지 검증"""
    js = """
    () => {
      const tbl = document.querySelector('table');
      const txt = tbl ? (tbl.innerText || '') : '';
      return {hasLabel: txt.includes('감정가')};
    }
    """
    r = _open_dm_eval(ctx["path"], js)
    if r.get("hasLabel"):
        return [("전체", "개시일 화면 테이블에 '감정가' 노출 발견(새지 않음 위반)")]
    return []


def pre_crossCode(ctx):
    """개시일용 고유번호와 낙찰용 고유번호 교차 중복 확인"""
    bid_files = sorted(glob.glob("downloads/DM발송_낙찰용_*.html"))
    if not bid_files:
        return []
    bid_ctx = load_dm(bid_files[-1])
    bid_codes = {str(it.get("code") or "") for items in bid_ctx["groups"].values() for it in items if it.get("code")}
    _drop_page(bid_files[-1])      # 2026-12-28 R5 — 대조만 하고 낙찰용 8MB 창은 닫는다(메모리 약 2GB 회수)
    pre_codes = {str(it.get("code") or "") for it in ctx["items"] if it.get("code")}
    overlap = sorted(pre_codes & bid_codes)
    if overlap:
        return [("전체", "낙찰용과 고유번호 %d건 겹침(예: %s)" % (len(overlap), ", ".join(overlap[:5])))]
    return []


# ── 2026-12-18 사장님 확정 — 경매개시일 신규 건 자동 인쇄 제외 4기준 ─────────────
PRE_EXCL_FROM = "2026-12-15"      # 이 개시결정일 이상(2026-12-18 밤 작업분, 개시일 12-15)부터 적용 — 기존 12-14 이하 846건은 그대로
PRE_EXCL_CLAIM = 30000000         # 강제경매이면서 청구금액이 0원 초과 이 금액 미만이면 제외
PRE_EXCL_ORG_RE = re.compile(r"\(주\)|㈜|주식회사|유한회사|유한책임회사|합자회사|합명회사|조합|재단|사단|공사|법인|협회")


def _pre_excl_norm(s):
    return re.sub(r"\s+", "", str(s or ""))


def _pre_excl_d8(v):
    s = re.sub(r"[^0-9]", "", str(v or ""))
    return "%s-%s-%s" % (s[:4], s[4:6], s[6:8]) if len(s) >= 8 else ""


def _pre_excl_case_text(case_text, case_no):
    k = re.sub(r"\[.*?\]$", "", _pre_excl_norm(case_text))
    if not k:
        m = re.match(r"^(\d{4})-(\d+)$", str(case_no or "").strip())
        if m:
            k = m.group(1) + "타경" + m.group(2)
    return k


def _pre_excl_names(parties):
    out = []
    for x in re.split(r"[,·]", str(parties or "")):
        x = re.sub(r"\s+", "", x)
        if x:
            out.append(x)
    return out


def _js_literal_value(path, marker, open_ch, close_ch):
    """HTML 안의 JSON 모양 자료(V49_PAST·V49_DAYS_LIGHT·V49_CONTACT)를 읽는다."""
    txt = open(path, encoding="utf-8", errors="ignore").read()
    i = txt.find(marker)
    if i < 0:
        return None
    k = txt.find(open_ch, i)
    if k < 0:
        return None
    depth, instr, esc = 0, False, False
    for pos in range(k, len(txt)):
        ch = txt[pos]
        if instr:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                instr = False
        else:
            if ch == '"':
                instr = True
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(txt[k:pos + 1])
                    except Exception:
                        return None
    return None


def _pre_excl_prior_index(path):
    """대조 자료 — (이름+우편번호별 날짜 목록, 법원+사건번호별 날짜 목록, 기존 상담 이름 집합)."""
    name_zip, cases = {}, {}
    past = _js_literal_value(path, "var V49_PAST = ", "[", "]") or []
    for x in past:
        if not isinstance(x, list) or len(x) < 6:
            continue
        d = str(x[0] or "")
        court = _pre_excl_norm(x[1])
        case = re.sub(r"\[.*?\]$", "", _pre_excl_norm(x[2]))
        zipc = str(x[4] or "").strip()
        names = [n for n in str(x[5] or "").split("|") if n]
        if names:
            key = " ".join(sorted(re.sub(r"[\s,]", "", n) for n in names)) + "|" + zipc
            name_zip.setdefault(key, []).append(d)
        if court and case:
            cases.setdefault(court + " " + case, []).append(d)
    light = _js_literal_value(path, "var V49_DAYS_LIGHT = ", "{", "}") or {}
    for d, arr in light.items():
        for x in (arr or []):
            if not isinstance(x, list) or len(x) < 4:
                continue
            parts = [p for p in str(x[3] or "").split() if p]
            if len(parts) >= 2:
                court = _pre_excl_norm(parts[0])
                case = re.sub(r"\[.*?\]$", "", _pre_excl_norm(" ".join(parts[1:])))
                if court and case:
                    cases.setdefault(court + " " + case, []).append(str(d))
            pn = _pre_excl_names(x[2])
            zipc = str(x[1] or "").strip()
            if pn:
                key = " ".join(sorted(re.sub(r"[\s,]", "", n) for n in pn)) + "|" + zipc
                name_zip.setdefault(key, []).append(str(d))
    contacts = _js_literal_value(path, "var V49_CONTACT = ", "{", "}") or {}
    return name_zip, cases, set(contacts.keys())


def _pre_excl_expected(it, prior_items, name_zip, cases, contacts):
    """확정 4기준으로 이 건이 자동 인쇄 제외인지 — 프로그램 판정과 대조할 기댓값(순서 동일)."""
    d = _pre_excl_d8(it.get("open") or it.get("openDate"))
    if not d or d < PRE_EXCL_FROM:
        return []
    out = []
    owner = str(it.get("owner") or "")
    share = _is_b_type(it)
    if not share and PRE_EXCL_ORG_RE.search(owner):
        out.append("법인·조합")
    try:
        claim = int(float(it.get("claim") or 0))
    except Exception:
        claim = 0
    if str(it.get("type") or "").strip() == "강제경매" and 0 < claim < PRE_EXCL_CLAIM:
        out.append("강제경매 3천만 미만")
    if "콘도" in str(it.get("usage") or ""):
        out.append("콘도")
    court = _pre_excl_norm(it.get("court"))
    ctext = _pre_excl_case_text(it.get("caseDisp") or it.get("case"), it.get("caseNo"))
    names = sorted(re.sub(r"[\s,]", "", x) for x in _pre_excl_names(it.get("owner")))
    zipc = str(it.get("zip") or "").strip()
    dup = False
    if any(n in contacts for n in names):
        dup = True
    if not dup and names and zipc and any(rd < d for rd in name_zip.get(" ".join(names) + "|" + zipc, [])):
        dup = True
    if not dup and court and ctext and any(rd < d for rd in cases.get(court + " " + ctext, [])):
        dup = True
    if not dup:
        for p in prior_items:
            if p is it:
                continue
            pd = _pre_excl_d8(p.get("open"))
            if not pd or pd >= d:
                continue
            pc = _pre_excl_norm(p.get("court"))
            pk = _pre_excl_case_text(p.get("caseDisp") or p.get("case"), p.get("caseNo"))
            if court and ctext and pc == court and pk == ctext:
                dup = True
                break
            if zipc and str(p.get("zip") or "").strip() == zipc:
                pn = sorted(re.sub(r"[\s,]", "", x) for x in _pre_excl_names(p.get("owner")))
                if pn and pn == names:
                    dup = True
                    break
    if dup:
        out.append("이전 DM·기존 상담")
    return out


def _is_b_type(it):
    """속지 B종인가 — 지분매각(share) + 등기부 확인(shareRegChecked===true) + 매각 범위가 전체매각·미확인이 아님.

    2026-12-22 사장님 확정. 매각 범위 칸이 빈 건은 개시일 2026-12-22 이전이면 종전처럼 B종(기존 935건 현행 유지),
    그 이후 신규 건이면 미확정이라 보수적으로 A종이다.
    """
    if not it or it.get("share") is not True:
        return False
    if it.get("shareRegChecked") is not True:
        return False
    st = str(it.get("saleType") or "").strip()
    if st in ("전체매각", "미확인"):
        return False
    if st == "지분매각":
        return True
    d = re.sub(r"[^0-9]", "", str(it.get("open") or it.get("openDate") or ""))
    if len(d) >= 8:
        return d < "20261222"
    return True


def pre_shareNamesRequired(ctx):
    """[50] 등기부로 공유가 확인된 건은 공유자 전원 이름을 담는다 (개시일 2026-12-22 이후 신규 건부터).

    IF (신규 건인데 shareOwn===true && shareRegChecked===true 이고 owner에 이름이 1명뿐(쉼표 없음)) → 차단.
    기존 935건(개시일 2026-12-17 이하)에는 소급하지 않는다.
    """
    new_n, shared_n, bad = 0, 0, []
    for it in ctx["items"]:
        d = _pre_excl_d8(it.get("open") or it.get("openDate"))
        if not d or d < PRE_ISBTYPE_FROM:
            continue
        new_n += 1
        if it.get("shareOwn") is True and it.get("shareRegChecked") is True:
            shared_n += 1
            if "," not in str(it.get("owner") or ""):
                bad.append("%s(%s)" % (it.get("case") or "", it.get("owner") or ""))
    out = []
    if bad:
        out.append(("전체", "등기부 공유 확인 건인데 공유자 이름이 1명뿐 %d건: %s" % (len(bad), ", ".join(bad[:5]))))
    if not out:
        _note(ctx, "공유자 전원 이름 — 개시일 %s 이후 신규 %d건 중 등기부 공유 확인 %d건 모두 이름 여럿(기존 935건 소급 없음)"
              % (PRE_ISBTYPE_FROM, new_n, shared_n))
    return out


def pre_saleTypeMatchesShare(ctx):
    """[51] 매각 범위(saleType)와 지분매각 표시가 어긋나지 않는가 — 개시일 2026-12-22 이후 신규 건부터.

    IF (① saleType='전체매각'인데 share=true(B종) ② share=true인데 saleType이 없거나 '미확인'
        ③ saleType이 «전체매각·지분매각·미확인» 밖의 값 ④ 프로그램에 A/B종 판정 함수(isBType)가 없거나
        A/B종 판정이 «it.share || it.shareOwn» 으로 되돌아감) → 차단. 기존 935건에는 소급하지 않는다.
    """
    out = []
    try:
        src = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception:
        src = ""
    if "function isBType(it){" not in src:
        out.append(("전체", "속지 A/B종 판정 함수(isBType)가 없음 — 지분매각 기준 미반영"))
    merged = src.count("it.share || it.shareOwn")
    if merged:
        out.append(("전체", "A/B종 판정이 «it.share || it.shareOwn»으로 되돌아간 곳 %d곳 — 공유만으로 B종이 됨" % merged))
    new_n, bad = 0, []
    for it in ctx["items"]:
        d = _pre_excl_d8(it.get("open") or it.get("openDate"))
        if not d or d < PRE_ISBTYPE_FROM:
            continue
        new_n += 1
        st = str(it.get("saleType") or "").strip()
        sh = it.get("share") is True
        tag = "%s(%s)" % (it.get("case") or "", it.get("owner") or "")
        if st and st not in ("전체매각", "지분매각", "미확인"):
            bad.append("%s 매각 범위 «%s»" % (tag, st))
        elif st == "전체매각" and sh:
            bad.append("%s 전체매각인데 지분매각(share=true)" % tag)
        elif sh and st in ("", "미확인"):
            bad.append("%s 지분매각인데 매각 범위 «%s»" % (tag, st or "없음"))
    if bad:
        out.append(("전체", "매각 범위와 지분매각 표시가 어긋남 %d건: %s" % (len(bad), ", ".join(bad[:5]))))
    if not out:
        js = """() => {
          const B = (x) => (typeof isBType === 'function') ? isBType(x) : null;
          if (typeof isBType !== 'function') return {ok: false, why: 'isBType 없음'};
          const T = [
            ['지분매각(share+등기 확인)', {share: true, shareRegChecked: true, saleType: '지분매각'}],
            ['전체매각(share)', {share: true, shareRegChecked: true, saleType: '전체매각'}],
            ['미확인(share)', {share: true, shareRegChecked: true, saleType: '미확인'}],
            ['등기 미확인(share)', {share: true, shareRegChecked: false, saleType: '지분매각'}],
            ['공유만(shareOwn)', {share: false, shareOwn: true, shareRegChecked: true}],
            ['기존 데이터(saleType 없음)', {share: true, shareRegChecked: true, openDate: '2026.12.17'}],
            ['신규인데 매각 범위 없음', {share: true, shareRegChecked: true, openDate: '2026.12.22'}]
          ].map(t => {
            const it = Object.assign({}, ITEMS[0] || {}, t[1]);
            return {name: t[0], b: B(it)};
          });
          const real = ITEMS.map(x => ({key: x.key, b: B(x), share: !!x.share, own: !!x.shareOwn, st: String(x.saleType || '')}));
          return {ok: true, T: T, realN: real.length, realB: real.filter(r => r.b).length,
                  badReal: real.filter(r => r.b && (r.st === '전체매각' || r.st === '미확인')).map(r => r.key)};
        }"""
        r = {}
        try:
            r = _dom_check(ctx["path"], js) or {}
        except Exception as e:
            out.append(("전체", "A/B종 판정을 화면에서 시험하지 못함: %s" % e))
            r = None
        if r is not None:
            if not r.get("ok"):
                out.append(("전체", "A/B종 판정 시험 실패: %s" % r.get("why")))
            else:
                want = {"지분매각(share+등기 확인)": True, "전체매각(share)": False, "미확인(share)": False,
                        "등기 미확인(share)": False, "공유만(shareOwn)": False, "기존 데이터(saleType 없음)": True,
                        "신규인데 매각 범위 없음": False}
                wrongt = [t["name"] for t in r.get("T") or [] if t.get("b") is not want.get(t["name"])]
                if wrongt:
                    out.append(("전체", "A/B종 판정 시험 실패 — %s" % ", ".join(
                        "%s→%s" % (t["name"], t.get("b")) for t in r.get("T") or [] if t["name"] in wrongt)))
                if r.get("badReal"):
                    out.append(("전체", "전체매각·미확인인데 B종으로 판정된 건 %d건: %s"
                                % (len(r["badReal"]), ", ".join(r["badReal"][:4]))))
    if not out:
        _note(ctx, "매각 범위 대조 — 개시일 %s 이후 신규 %d건(소급 없음) · A/B종 판정 시험 7건 통과 · 이 파일 목록 %d건 중 B종(지분매각) %d건"
              % (PRE_ISBTYPE_FROM, new_n, r.get("realN") or 0, r.get("realB") or 0))
    return out


def pre_autoExclude4(ctx):
    """IF (개시일 2026-12-15 이후 신규 건 자동 인쇄 제외 4기준이 프로그램 코드·인쇄 체크 해제에 없거나 어긋남) → 차단.

    2026-12-18 사장님 확정 — 2026-12-18 밤 21:30 작업분(개시일 2026-12-15)부터 새로 들어오는 건에만 적용한다.
      ① 소유자가 법인·조합인 건(단, 지분매각 B종 사건만 발송 포함 — 2026-12-22 기준)
      ② 강제경매이면서 청구금액이 0원 초과 3천만 원 미만인 건(임의경매·청구금액 0/미확인은 제외 안 함)
      ③ 용도가 «콘도»인 건
      ④ 이미 우편을 보낸 이전 DM·기존 상담 중복(소유자 이름+우편번호 또는 법원+사건번호)
    기존 건(개시일 PRE_EXCL_FROM 미만)은 소급해 바꾸지 않는다.
    """
    js = r"""
    () => {
      const R = {};
      R.hasFn = (typeof preExclReasons === 'function');
      R.hasBadgeFn = (typeof preExclBadge === 'function');
      R.from = (typeof PRE_EXCL_FROM !== 'undefined') ? String(PRE_EXCL_FROM) : '';
      R.claim = (typeof PRE_EXCL_CLAIM !== 'undefined') ? +PRE_EXCL_CLAIM : 0;
      if (!R.hasFn) return R;
      const all = (typeof ITEMS !== 'undefined' && ITEMS && ITEMS.length) ? ITEMS : [];
      R.total = all.length;
      R.oldHit = [];
      for (const it of all){
        if (preExclDate(it) < PRE_EXCL_FROM){
          const rs = preExclReasons(it);
          if (rs.length) R.oldHit.push((it.case || '') + '[' + rs.join('/') + ']');
        }
      }
      R.real = all.filter(it => preExclDate(it) >= PRE_EXCL_FROM)
                   .map(it => ({key: it.key, case: it.case, reasons: preExclReasons(it)}));
      R.newCount = R.real.length;
      R.newExcl = R.real.filter(x => x.reasons.length).length;
      const base = JSON.parse(JSON.stringify(all[0] || {}));
      let seq = 0;
      const mk = (o) => {
        seq++;
        const x = JSON.parse(JSON.stringify(base));
        Object.assign(x, {
          key: 'PRE-TEST-' + seq, openDate: String(PRE_EXCL_FROM).replace(/-/g, '.'), court: '테스트1계', caseNo: '2026-9900' + seq,
          case: '2026 타경 9900' + seq, parties: '가나다라마바', owner: '가나다라마바',
          usage: '아파트', typeFlag: '임의경매', claim: 200000000, zip: '99999', share: false, shareOwn: false,
          addr: '테스트시 테스트구 테스트로 1', road: '테스트시 테스트구 테스트로 1', sel: false, shade: false
        }, o || {});
        return x;
      };
      const T = [];
      const tt = (name, obj, want) => {
        const got = preExclReasons(obj);
        T.push({name: name, ok: JSON.stringify(got) === JSON.stringify(want), got: got.join('/'), want: want.join('/')});
      };
      const prevOf = (s) => { const p = String(s).split('-'); const d = new Date(+p[0], +p[1] - 1, +p[2]); d.setDate(d.getDate() - 1);
        return d.getFullYear() + '.' + String(d.getMonth() + 1).padStart(2, '0') + '.' + String(d.getDate()).padStart(2, '0'); };
      tt('기존 날짜(' + prevOf(PRE_EXCL_FROM) + ') 법인 — 소급 제외 안 함', mk({openDate: prevOf(PRE_EXCL_FROM), owner: '(주)테스트', parties: '(주)테스트'}), []);
      tt('법인 단독', mk({owner: '(주)테스트', parties: '(주)테스트'}), ['법인·조합']);
      tt('법인 지분매각(B종) — 발송 포함', mk({owner: '(주)테스트', parties: '(주)테스트', share: true, shareOwn: true, shareRegChecked: true, saleType: '지분매각'}), []);
      tt('법인 공유·전체매각(A종) — 제외', mk({owner: '(주)테스트', parties: '(주)테스트', share: true, shareOwn: true, shareRegChecked: true, saleType: '전체매각'}), ['법인·조합']);
      tt('법인 공유·매각 범위 미확인(A종) — 제외', mk({owner: '(주)테스트', parties: '(주)테스트', share: true, shareOwn: true, shareRegChecked: true, saleType: '미확인'}), ['법인·조합']);
      tt('조합', mk({owner: '테스트재건축정비사업조합', parties: '테스트재건축정비사업조합'}), ['법인·조합']);
      tt('강제경매 25,000,000', mk({typeFlag: '강제경매', claim: 25000000}), ['강제경매 3천만 미만']);
      tt('강제경매 30,000,000 — 포함', mk({typeFlag: '강제경매', claim: 30000000}), []);
      tt('강제경매 청구금액 0 — 제외 안 함', mk({typeFlag: '강제경매', claim: 0}), []);
      tt('임의경매 5,000,000 — 제외 안 함', mk({typeFlag: '임의경매', claim: 5000000}), []);
      tt('콘도', mk({usage: '콘도'}), ['콘도']);
      tt('축사 — 포함', mk({usage: '축사'}), []);
      tt('상가 — 포함', mk({usage: '상가'}), []);
      tt('건물 — 포함', mk({usage: '건물'}), []);
      const oldPick = all.find(it => it.owner && !/\(주\)|㈜|주식회사|유한회사|유한책임회사|합자회사|합명회사|조합|재단|사단|공사|법인|협회/.test(it.owner) && it.usage !== '콘도') || all[0];
      if (oldPick){
        tt('이전 DM 중복(소유자 이름+우편번호)', mk({owner: oldPick.owner, parties: oldPick.parties, zip: oldPick.zip}), ['이전 DM·기존 상담']);
        tt('이전 DM 중복(법원+사건번호)', mk({court: oldPick.court, case: oldPick.case, caseNo: oldPick.caseNo}), ['이전 DM·기존 상담']);
        tt('재경매(같은 주소)만으로는 제외 안 함', mk({addr: oldPick.addr, road: oldPick.road}), []);
      }
      const past = (typeof V49_PAST !== 'undefined') ? V49_PAST.find(x => x[1] && x[2]) : null;
      if (past) tt('낙찰 대조표 사건번호 중복(법원+사건번호)', mk({court: past[1], case: past[2], caseNo: ''}), ['이전 DM·기존 상담']);
      R.synth = T;
      let sel = {ok: false, why: ''};
      try {
        const fake = mk({key: 'PRE-TEST-EXCL', owner: '(주)테스트자동제외', parties: '(주)테스트자동제외',
                         case: '2026 타경 99999', caseNo: '2026-99999', court: '테스트9계'});
        ITEMS.push(fake); PRE_ALL.push(fake); rebuildOrder(); renderTable();
        selAll();
        const fakeSel = fake.sel;
        const oldSel = ITEMS.filter(x => x !== fake && preExclDate(x) < PRE_EXCL_FROM).every(x => x.sel === true);
        const cycleRet = v10Cycle(fake);
        renderTable();
        const html = preRowHTML(fake);
        const badgeOk = html.indexOf('badge ex4') >= 0 && html.indexOf('자동 제외') >= 0 && html.indexOf('법인·조합') >= 0;
        const uncheckedOk = !/data-key="PRE-TEST-EXCL"[^>]* checked/.test(html);
        const ok = (fakeSel === false && oldSel === true && cycleRet === false && fake.sel === false && badgeOk && uncheckedOk);
        sel = {ok: ok, why: '전체 선택 뒤 체크=' + fakeSel + ' · 기존 선택=' + oldSel + ' · 다시 체크 막음=' + (cycleRet === false)
               + ' · 체크박스 해제=' + uncheckedOk + ' · 사유 배지=' + badgeOk};
      } catch(e) { sel = {ok: false, why: String(e)}; }
      R.sel = sel;
      return R;
    }
    """
    try:
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        return [("전체", "자동 인쇄 제외 4기준을 확인하지 못했습니다: %s" % e)]
    out = []
    if not r.get("hasFn") or not r.get("hasBadgeFn"):
        out.append(("전체", "자동 인쇄 제외 4기준 함수(preExclReasons·preExclBadge) 없음 — 2026-12-18 확정 기준 미반영"))
        return out
    if r.get("from") != PRE_EXCL_FROM:
        out.append(("전체", "자동 인쇄 제외 시작 개시일(PRE_EXCL_FROM)이 %s가 아님(현재 «%s»)" % (PRE_EXCL_FROM, r.get("from"))))
    if r.get("claim") != PRE_EXCL_CLAIM:
        out.append(("전체", "강제경매 제외 기준선(PRE_EXCL_CLAIM)이 30,000,000이 아님(현재 %s)" % r.get("claim")))
    bad_syn = [x for x in (r.get("synth") or []) if not x.get("ok")]
    if bad_syn:
        out.append(("전체", "자동 제외 4기준 판정 시험 %d건 실패: %s"
                    % (len(bad_syn), " / ".join("%s → %s(기대 %s)"
                                                % (x.get("name"), x.get("got") or "없음", x.get("want") or "없음")
                                                for x in bad_syn[:4]))))
    old_hit = r.get("oldHit") or []
    if old_hit:
        out.append(("전체", "기존 %d건(개시일 %s 미만) 중 자동 제외가 걸린 건 %d건 — 소급 적용 금지: %s"
                    % (r.get("total", 0) - len(r.get("real") or []), PRE_EXCL_FROM, len(old_hit), ", ".join(old_hit[:4]))))
    items = ctx.get("items") or []
    by_key = {"PRE-" + str(it.get("case") or ""): it for it in items}
    name_zip, cases, contacts = _pre_excl_prior_index(ctx["path"])
    new_count, bad_real = 0, []
    for row in (r.get("real") or []):
        new_count += 1
        it = by_key.get(row.get("key"))
        if it is None:
            bad_real.append("%s(원자료 연결 안 됨)" % row.get("case"))
            continue
        want = _pre_excl_expected(it, items, name_zip, cases, contacts)
        got = list(row.get("reasons") or [])
        if want != got:
            bad_real.append("%s → 프로그램 [%s] vs 기준 [%s]"
                            % (row.get("case"), "·".join(got) or "없음", "·".join(want) or "없음"))
    if bad_real:
        out.append(("전체", "개시일 %s 이후 건 자동 제외 판정 불일치 %d건: %s"
                    % (PRE_EXCL_FROM, len(bad_real), ", ".join(bad_real[:4]))))
    sel = r.get("sel") or {}
    if not sel.get("ok"):
        out.append(("전체", "전체 선택 시 자동 제외 건 체크 해제·사유 배지 실패: %s" % sel.get("why")))
    if not out:
        _note(ctx, "자동 인쇄 제외 4기준 확인 — 판정 시험 %d건 통과 · 기존 %d건(%s 미만) 제외 0건 · 신규(%s 이상) %d건 중 제외 %d건 · 전체 선택 시 체크 해제·사유 배지 정상"
              % (len(r.get("synth") or []), r.get("total", 0) - new_count, PRE_EXCL_FROM, PRE_EXCL_FROM, new_count, r.get("newExcl", 0)))
    return out


def pre_dateSwitchClean(ctx):
    """사장님 신고(2026-12-18) — «보기» 필터를 고른 뒤 날짜를 바꾸면 전체 건이 나오거나 0건이 되는 오류.

    ① 초기 전체 → ② 날짜A → ③ «보기» 필터 선택 → ④ 날짜B(보기 필터 초기화)
    → ⑤ 다시 날짜A → ⑥ 전체 보기 → ⑦ 다시 날짜A → ⑧⑨ 전체 초기화 뒤 날짜B를 거쳐 다시 날짜A(전체 건 섞임 차단).
    실제 헤드리스 크롬에서 날짜 전환 함수를 그대로 불러 잰다.
    2026-12-28 O4 — 시험 날짜(옛 12-11·12-14)와 건수(67·79·846) 하드코딩을 없앴다.
    날짜A·B 는 PRE_META.dates 의 최신 날짜 둘(기준일 PRE_BASE 제외)에서 고르고, 기대 건수는
    buildPreItems() 로 센 실제 counts[d] 와 PRE_META.byDate[d] 를 함께 대조한다.
    """
    js = r"""
    () => {
      const out = {steps: [], fails: []};
      const st = (tag) => {
        const v = {
          tag: tag,
          n: (typeof ITEMS !== 'undefined' && ITEMS) ? ITEMS.length : -1,
          order: (typeof ORDER !== 'undefined' && ORDER) ? ORDER.length : -1,
          rows: document.querySelectorAll('#tbody tr[data-key]').length,
          cur: (typeof V9_CUR !== 'undefined') ? String(V9_CUR.pre) : '',
          all: (typeof V49_PRE !== 'undefined') ? !!V49_PRE.on : null,
          view: (document.getElementById('fView') || {}).value || '',
          v45: (typeof V45 !== 'undefined') ? String(V45.view || '') : '',
          cache: (typeof V9_STATE !== 'undefined' && V9_STATE.pre) ? Object.keys(V9_STATE.pre).length : 0
        };
        out.steps.push(v);
        return v;
      };
      const need = (cond, msg) => { if (!cond) out.fails.push(msg); };
      try {
        const expect = (typeof buildPreItems === 'function') ? buildPreItems() : [];
        const counts = {};
        expect.forEach(it => { const d = v49NormD(it.openDate || it.gaesi || PRE_BASE); counts[d] = (counts[d] || 0) + 1; });
        out.total = expect.length;
        /* O4(2026-12-28) — 날짜·건수 동적: PRE_META.dates 최신 둘(기준일 PRE_BASE 제외) + 실제 counts·byDate 대조 */
        const meta = (typeof PRE_META !== 'undefined' && PRE_META) ? PRE_META : {};
        const byDate = meta.byDate || {};
        const base = (typeof PRE_BASE !== 'undefined') ? String(PRE_BASE) : '';
        const pickDates = (Array.isArray(meta.dates) && meta.dates.length ? meta.dates.slice() : Object.keys(counts))
          .filter(d => counts[d] > 0 && String(d) !== base).sort().reverse();
        const dA = pickDates[0] || '', dB = pickDates[1] || '';
        out.dA = dA; out.dB = dB;
        out.cA = counts[dA] || 0;
        out.cB = counts[dB] || 0;
        need(!!dA && !!dB && dA !== dB, '시험할 날짜 둘(PRE_META.dates 최신 둘 · 기준일 ' + base + ' 제외)을 고르지 못했습니다: ' + JSON.stringify(meta.dates || []));
        need(out.cA > 0 && out.cB > 0, '시험 날짜 건수가 0입니다: ' + dA + '=' + out.cA + ' · ' + dB + '=' + out.cB);
        if (dA && typeof byDate[dA] !== 'undefined') need(byDate[dA] === out.cA, 'PRE_META.byDate[' + dA + '](' + byDate[dA] + ') 와 실제 목록(' + out.cA + ') 건수가 다릅니다');
        if (dB && typeof byDate[dB] !== 'undefined') need(byDate[dB] === out.cB, 'PRE_META.byDate[' + dB + '](' + byDate[dB] + ') 와 실제 목록(' + out.cB + ') 건수가 다릅니다');
        const byKeys = Object.keys(byDate);
        let bySum = 0; byKeys.forEach(k => { bySum += byDate[k]; });
        if (byKeys.length) need(bySum === out.total, 'PRE_META.byDate 합(' + bySum + ')과 실제 목록 전체(' + out.total + ')가 다릅니다');
        let s = st('① 초기');
        need(s.n === out.total && (typeof PRE_META === 'undefined' || out.total === PRE_META.count), '① 처음 열었을 때 전체 목록이 전체 건수(' + out.total + '건)와 다릅니다: ' + s.n + '건');
        need(s.all === true, '① 처음 열었을 때 전체 보기(' + out.total + '건) 상태가 아닙니다');
        v9ApplyDate(dA);
        s = st('② ' + dA);
        need(s.n === out.cA, '② ' + dA + ' 목록이 ' + out.cA + '건이 아닙니다: ' + s.n + '건');
        need(s.cur === dA, '② 기준 날짜가 ' + dA + '이 아닙니다: ' + s.cur);
        need(s.rows === s.n, '② 화면 줄 수(' + s.rows + ')가 목록 건수(' + s.n + ')와 다릅니다');
        const sel = document.getElementById('fView');
        let filterVal = '';
        if (sel){
          const opt = Array.from(sel.options).find(o => /notsent|usage:/.test(o.value));
          filterVal = opt ? opt.value : 'notsent';
          sel.value = filterVal;
          sel.dispatchEvent(new Event('change', {bubbles: true}));
        }
        out.filterSet = filterVal;
        s = st('③ 보기 필터');
        need(!!filterVal && s.view === filterVal && s.v45 === filterVal, '③ «보기» 필터가 고른 값으로 바뀌지 않았습니다: ' + s.view);
        v9ApplyDate(dB);
        s = st('④ ' + dB);
        need(s.n === out.cB, '④ ' + dB + ' 목록이 ' + out.cB + '건이 아닙니다: ' + s.n + '건');
        need(s.view === '' && s.v45 === '', '④ 날짜를 바꿨는데 «보기» 필터가 남아 있습니다: ' + s.view + ' / ' + s.v45);
        need(s.rows === s.n, '④ 화면 줄 수(' + s.rows + ')가 목록 건수(' + s.n + ')와 다릅니다');
        v9ApplyDate(dA);
        s = st('⑤ ' + dA);
        need(s.n === out.cA, '⑤ 다시 ' + dA + ' 목록이 ' + out.cA + '건이 아닙니다: ' + s.n + '건');
        need(s.rows === s.n, '⑤ 화면 줄 수(' + s.rows + ')가 목록 건수(' + s.n + ')와 다릅니다');
        if (typeof v49EnterPreAll === 'function') v49EnterPreAll(true);
        s = st('⑥ 전체');
        need(s.n === out.total && (typeof PRE_META === 'undefined' || s.n === PRE_META.count), '⑥ 전체 보기 목록이 전체 건수(' + out.total + '건)와 다릅니다: ' + s.n + '건');
        need(s.all === true, '⑥ 전체 보기 표시가 켜지지 않았습니다');
        v9ApplyDate(dA);
        s = st('⑦ ' + dA);
        need(s.n === out.cA, '⑦ 전체 보기 뒤 ' + dA + ' 목록이 ' + out.cA + '건이 아닙니다: ' + s.n + '건');
        need(s.rows === s.n, '⑦ 화면 줄 수(' + s.rows + ')가 목록 건수(' + s.n + ')와 다릅니다');
        need(s.cache === 0, 'V9_STATE.pre 캐시에 ' + s.cache + '개 날짜 목록이 남았습니다');
        if (typeof resetAll === 'function'){
          v9ApplyDate(dA);
          resetAll();
          s = st('⑧ 초기화 직후 ' + dA);
          need(s.n === out.cA, '⑧ 전체 초기화 직후 ' + dA + ' 목록이 ' + out.cA + '건이 아닙니다: ' + s.n + '건');
          v9ApplyDate(dB);
          v9ApplyDate(dA);
          s = st('⑨ 초기화 뒤 ' + dB + ' → ' + dA);
          need(s.n === out.cA, '⑨ 전체 초기화 뒤 ' + dB + '를 거쳐 다시 ' + dA + ' 목록이 ' + out.cA + '건이 아닙니다(전체 ' + out.total + '건 섞임): ' + s.n + '건');
          need(s.cache === 0, '⑨ 전체 초기화가 V9_STATE.pre 캐시에 ' + s.cache + '개를 남겼습니다');
        }
      } catch(e){ out.fails.push('검사 중 오류: ' + (e && e.message ? e.message : e)); }
      return out;
    }
    """
    try:
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        return [("전체", "날짜 전환 동작을 확인하지 못했습니다: %s" % e)]
    out = []
    for msg in (r.get("fails") or []):
        out.append(("전체", msg))
    seq = " → ".join("%s %s건" % (s.get("tag"), s.get("n")) for s in (r.get("steps") or []))
    if not out:
        _note(ctx, "날짜 전환 확인 — %s (동적 시험 날짜 %s·%s · PRE_META.byDate 대조 · 보기 필터 %r 선택 → 날짜 바꾸면 필터 초기화 · V9_STATE.pre 캐시 0)"
              % (seq, r.get("dA"), r.get("dB"), r.get("filterSet")))
    return out


def pre_printDone(ctx):
    """① 인쇄 완료 기록·🖨 인쇄/미인쇄 배지·「미인쇄건만 보기」 — 경매개시일(pre)에서도 인쇄하면
    그 건의 개시일 칸에 기록되고, 목록 배지·필터·건수가 실제 인쇄 상태와 맞는지 본다.
    인쇄 기록 저장 칸은 낙찰용과 따로 쓴다(낙찰용 칸을 건드리지 않는다)."""
    js = r"""
    async () => {
      const out = {fails: [], notes: []};
      const need = (c, m) => { if (!c) out.fails.push(m); };
      const wait = ms => new Promise(r => setTimeout(r, ms));
      /* 2026-12-28 — 고정 대기(2600ms)를 «조건이 될 때까지 기다리기»로: 느린 CPU(부하)에서도 덜 실패하고 빠를 때는 더 빨리 끝난다 */
      const until = async (fn, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch(e){} await wait(120); } try { return !!fn(); } catch(e) { return false; } };
      try {
        window.print = function(){};
        /* 행이 전부 그려질 때까지(목록이 나눠 그려지는 느린 환경 대비) — PRE_META.count 와 같아지면 멈춘다 */
        await until(() => { const n = document.querySelectorAll('#tbody tr[data-key]').length; const m = (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : n; return n > 0 && n === m; }, 30000);
        await wait(200);
        const lsKey = (typeof V33_PRINT_KEY !== 'undefined') ? V33_PRINT_KEY : '';
        const rows0 = document.querySelectorAll('#tbody tr[data-key]').length;
        const pm0 = document.querySelectorAll('#tbody .pmark').length;
        const todo0 = document.querySelectorAll('#tbody .pmark.todo').length;
        const metaCount0 = (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : rows0;
        need(rows0 === metaCount0, '처음 목록 줄 수(' + rows0 + ')가 전체 건수(' + metaCount0 + ')와 다릅니다');
        need(pm0 === rows0 && todo0 === rows0, '처음 목록의 인쇄 배지(🖨 인쇄/미인쇄)가 모든 줄(' + rows0 + ')에 붙지 않았습니다: 배지 ' + pm0 + ' · 미인쇄 ' + todo0);
        need(!!lsKey && lsKey !== 'DM_20261204_PRINTED', '인쇄 기록 저장 칸이 낙찰용과 분리되지 않았습니다: ' + lsKey);
        const d8 = (typeof preD8 === 'function') ? preD8 : (s => String(s || '').replace(/\./g, '-'));
        /* O4(2026-12-28) — 시험 날짜·건수 동적: 옛 12-15·11-18 하드코딩을 없앴다. 최신 날짜·가장 오래된 날짜에서 고르고 PRE_META.byDate 와 대조 */
        const allDates = [...new Set(ITEMS.map(it => d8(it.openDate)))].filter(Boolean).sort();
        const dB = allDates[0] || '';
        const dA = allDates[allDates.length - 1] || '';
        const a = ITEMS.filter(it => d8(it.openDate) === dA)[0];
        const b = ITEMS.filter(it => d8(it.openDate) === dB)[0];
        const metaP = (typeof PRE_META !== 'undefined' && PRE_META) ? PRE_META : {};
        const bdP = metaP.byDate || {};
        if (!a || !b || dA === dB){ out.fails.push('시험할 날짜 둘(최신·가장 오래된 날짜) 건을 찾지 못했습니다: ' + dA + ' / ' + dB); return out; }
        need(typeof bdP[dA] === 'undefined' || bdP[dA] === ITEMS.filter(it => d8(it.openDate) === dA).length, 'PRE_META.byDate[' + dA + '](' + bdP[dA] + ') 와 실제 목록 건수가 다릅니다');
        need(typeof bdP[dB] === 'undefined' || bdP[dB] === ITEMS.filter(it => d8(it.openDate) === dB).length, 'PRE_META.byDate[' + dB + '](' + bdP[dB] + ') 와 실제 목록 건수가 다릅니다');
        const sharedBefore = JSON.stringify({[dA]: {'2025-0001-1': {at: 'x'}}});
        localStorage.setItem('DM_20261204_PRINTED', sharedBefore);
        const before = v33Count('notprinted');
        printKeys([a.key, b.key]);
        await until(() => document.querySelectorAll('#tbody .pmark.done').length >= 2
                          && document.querySelectorAll('#tbody .pmark.todo').length === rows0 - 2, 30000);
        const stored = JSON.parse(localStorage.getItem(lsKey) || '{}');
        need(!!(stored[dA] && stored[dA][a.key]), dA + ' 건이 그 개시일(' + dA + ') 인쇄 기록으로 남지 않았습니다');
        need(!!(stored[dB] && stored[dB][b.key]), dB + ' 건이 그 개시일(' + dB + ') 인쇄 기록으로 남지 않았습니다');
        need(localStorage.getItem('DM_20261204_PRINTED') === sharedBefore, '낙찰용 인쇄 기록 저장 칸을 건드렸습니다');
        const done = document.querySelectorAll('#tbody .pmark.done').length;
        const after = v33Count('notprinted');
        need(done === 2, '인쇄한 2줄의 배지가 🖨 인쇄로 바뀌지 않았습니다: ' + done + '줄');
        need(before - after === 2, '「미인쇄건만 보기」 건수가 2 줄지 않았습니다: ' + before + ' → ' + after);
        const trA = document.querySelector('#tbody tr[data-key="' + CSS.escape(a.key) + '"]');
        const pmA = trA ? trA.querySelector('.pmark') : null;
        need(!!pmA && pmA.textContent.indexOf('인쇄') >= 0 && pmA.textContent.indexOf('미인쇄') < 0, '인쇄한 줄의 배지 글씨가 🖨 인쇄가 아닙니다: ' + (pmA ? pmA.textContent : '없음'));
        const sel = document.getElementById('fView');
        sel.value = 'printed'; sel.dispatchEvent(new Event('change', {bubbles: true}));
        await until(() => document.querySelectorAll('#tbody tr[data-key]').length === 2, 20000);
        const nPr = document.querySelectorAll('#tbody tr[data-key]').length;
        sel.value = 'notprinted'; sel.dispatchEvent(new Event('change', {bubbles: true}));
        await until(() => document.querySelectorAll('#tbody tr[data-key]').length === rows0 - 2, 30000);
        const nNot = document.querySelectorAll('#tbody tr[data-key]').length;
        need(nPr === 2, '「인쇄 완료한 건만」 필터 줄 수가 2가 아닙니다: ' + nPr);
        need(nNot === rows0 - 2, '「미인쇄건만 보기」 필터 줄 수가 ' + (rows0 - 2) + '이 아닙니다: ' + nNot);
        sel.value = ''; sel.dispatchEvent(new Event('change', {bubbles: true}));
        await until(() => document.querySelectorAll('#tbody tr[data-key]').length === rows0, 30000);
        out.notes.push('인쇄 기록 — 저장 칸 ' + lsKey + ' · ' + dA + '·' + dB + ' 칸에 따로 기록 · 배지 2줄 🖨 인쇄 · 미인쇄 ' + rows0 + '→'
                       + after + ' · 「인쇄 완료한 건만」 ' + nPr + '줄 / 「미인쇄건만 보기」 ' + nNot + '줄 · 낙찰용 기록 칸 그대로');
      } catch(e){ out.fails.push('검사 중 오류: ' + (e && e.message ? e.message : e)); }
      return out;
    }
    """
    try:
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        return [("전체", "인쇄 완료 기록 동작을 확인하지 못했습니다: %s" % e)]
    out = [("전체", m) for m in (r.get("fails") or [])]
    if not out:
        for m in (r.get("notes") or []):
            _note(ctx, m)
    return out


def pre_sentBadge(ctx):
    """③ 지난 날짜 목록의 「발송 / 미발송」 글씨 — 최신 날짜(기준일 PRE_BASE) 줄에는 안 붙고
    지난 날짜 줄에는 붙으며, 인쇄하면 그 건이 발송으로 바뀌는지 본다.
    (2026-12-28 O4 — 시험 날짜는 지난 날짜 중 가장 오래된 날·기대 건수는 실제 목록과 PRE_META.byDate 로 동적 대조)"""
    js = r"""
    async () => {
      const out = {fails: [], notes: []};
      const need = (c, m) => { if (!c) out.fails.push(m); };
      const wait = ms => new Promise(r => setTimeout(r, ms));
      /* 2026-12-28 — 고정 대기(1800·1300ms)를 «조건이 될 때까지 기다리기»로 */
      const until = async (fn, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch(e){} await wait(120); } try { return !!fn(); } catch(e) { return false; } };
      try {
        window.print = function(){};
        await until(() => { const n = document.querySelectorAll('#tbody tr[data-key]').length; const m = (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : n; return n > 0 && n === m; }, 30000);
        await wait(200);
        const d8 = (typeof preD8 === 'function') ? preD8 : (s => String(s || '').replace(/\./g, '-'));
        const rows = [...document.querySelectorAll('#tbody tr[data-key]')];
        const sm = document.querySelectorAll('#tbody .sentmark');
        const latestN = ITEMS.filter(it => String(d8(it.openDate || it.gaesi || PRE_BASE)) === String(PRE_BASE)).length;
        need(sm.length === rows.length - latestN, '지난 날짜 줄의 발송/미발송 글씨 수(' + sm.length + ')가 최신 날짜(' + PRE_BASE + ') ' + latestN + '줄을 뺀 ' + (rows.length - latestN) + '와 다릅니다');
        const bad = [];
        rows.forEach(tr => {
          const it = byKey(tr.getAttribute('data-key'));
          if (!it) return;
          const d = d8(it.openDate || it.gaesi || PRE_BASE);
          const has = !!tr.querySelector('.sentmark');
          if (String(d) === String(PRE_BASE) && has) bad.push(d + ' 있음');
          if (String(d) !== String(PRE_BASE) && !has) bad.push(d + ' 없음');
        });
        need(!bad.length, '최신 날짜(' + PRE_BASE + ')·지난 날짜의 발송/미발송 글씨가 잘못 붙었습니다: ' + bad.slice(0, 4).join(', '));
        const texts = [...document.querySelectorAll('#tbody .sentmark')].map(e => e.textContent.trim());
        need(texts.length > 0 && texts.every(t => t === '발송' || t === '미발송'), '발송/미발송 글씨가 아닌 다른 글이 있습니다');
        const a = ITEMS.filter(it => { const d = d8(it.openDate || it.gaesi || PRE_BASE); return d && String(d) !== String(PRE_BASE); });
        const dB = a.length ? [...new Set(a.map(it => d8(it.openDate || it.gaesi || PRE_BASE)))].sort()[0] : '';
        const aItem = a.filter(it => d8(it.openDate || it.gaesi || PRE_BASE) === dB)[0];
        const expectB = a.filter(it => d8(it.openDate || it.gaesi || PRE_BASE) === dB).length;
        const metaB = (typeof PRE_META !== 'undefined' && PRE_META) ? (PRE_META.byDate || {}) : {};
        if (!aItem){ out.fails.push('시험할 지난 날짜 건을 찾지 못했습니다(기준일 ' + PRE_BASE + ')'); return out; }
        need(typeof metaB[dB] === 'undefined' || metaB[dB] === expectB, 'PRE_META.byDate[' + dB + '](' + metaB[dB] + ') 와 실제 목록(' + expectB + ') 건수가 다릅니다');
        printOne(aItem.key);
        await until(() => { const tr = document.querySelector('#tbody tr[data-key="' + CSS.escape(aItem.key) + '"] .sentmark'); return tr && tr.textContent.trim() === '발송'; }, 30000);
        const trA = document.querySelector('#tbody tr[data-key="' + CSS.escape(aItem.key) + '"]');
        const txt = trA && trA.querySelector('.sentmark') ? trA.querySelector('.sentmark').textContent.trim() : '';
        need(txt === '발송', '인쇄한 ' + dB + ' 건의 글씨가 발송으로 바뀌지 않았습니다: ' + (txt || '글씨 없음'));
        const yes = document.querySelectorAll('#tbody .sentmark:not(.no)').length;
        need(yes === 1, '발송 글씨가 1줄이 아닙니다: ' + yes + '줄');
        v9ApplyDate(dB);
        await until(() => document.querySelectorAll('#tbody tr[data-key]').length === expectB, 20000);
        const rB = document.querySelectorAll('#tbody tr[data-key]').length;
        const sB = document.querySelectorAll('#tbody .sentmark').length;
        need(rB === expectB && sB === expectB, dB + ' 한 날짜 목록(' + rB + '줄)에 발송/미발송 글씨가 ' + sB + '개입니다(기대 ' + expectB + ')');
        v9ApplyDate(String(PRE_BASE));
        await until(() => document.querySelectorAll('#tbody tr[data-key]').length === latestN
                          && document.querySelectorAll('#tbody .sentmark').length === 0, 20000);
        const s16 = document.querySelectorAll('#tbody .sentmark').length;
        need(s16 === 0, '최신 날짜(' + PRE_BASE + ') 목록에 발송/미발송 글씨가 ' + s16 + '개 붙었습니다');
        out.notes.push('발송/미발송 글씨 — 전체 ' + rows.length + '줄 중 지난 날짜 ' + (rows.length - latestN) + '줄 표시 · 최신 ' + PRE_BASE + ' ' + latestN + '줄 없음 · 인쇄한 ' + dB + ' 1줄 「발송」 · ' + dB + ' 목록 ' + expectB + '줄 표시 · ' + PRE_BASE + ' 목록 0개');
      } catch(e){ out.fails.push('검사 중 오류: ' + (e && e.message ? e.message : e)); }
      return out;
    }
    """
    try:
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        return [("전체", "발송/미발송 글씨 동작을 확인하지 못했습니다: %s" % e)]
    out = [("전체", m) for m in (r.get("fails") or [])]
    if not out:
        for m in (r.get("notes") or []):
            _note(ctx, m)
    return out


def pre_addrOverBadge(ctx):
    """④ 목록에서 주소 3줄 초과 빨간 경고 — 인쇄·미리보기를 하지 않아도
    주소를 길게 고치면 그 줄에 바로 빨간 표시와 경고 배지가 붙고 인쇄면 줄 수와 맞는지 본다."""
    js = r"""
    async () => {
      const out = {fails: [], notes: []};
      const need = (c, m) => { if (!c) out.fails.push(m); };
      const wait = ms => new Promise(r => setTimeout(r, ms));
      const until = async (fn, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (fn()) return true; } catch(e){} await wait(120); } try { return !!fn(); } catch(e) { return false; } };
      try {
        await until(() => { const n = document.querySelectorAll('#tbody tr[data-key]').length; const m = (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : n; return n > 0 && n === m; }, 30000);
        await wait(200);
        const it = ITEMS[0], k = it.key;
        openEdit(k);
        document.getElementById('f_road').value = '서울특별시 강북구 도봉로123길 45-67 삼성아트빌 제2단지 에이동 101동 지하2층 상가 301호 앞 관리사무소 옆 근린생활시설 뒤편 주차장 입구 옆 별관 2층 사무실';
        document.getElementById('f_bldg').value = '';
        saveEdit();
        await until(() => { const tr0 = document.querySelector('#tbody tr[data-key="' + CSS.escape(k) + '"]'); return !!(tr0 && tr0.querySelector('td.acell .txt.addrover') && tr0.querySelector('td.acell .badge.warn')); }, 20000);
        const tr = document.querySelector('#tbody tr[data-key="' + CSS.escape(k) + '"]');
        const hasTxt = !!tr && !!tr.querySelector('td.acell .txt.addrover');
        const badge = tr ? tr.querySelector('td.acell .badge.warn') : null;
        need(hasTxt, '주소를 길게 고친 줄의 주소 글씨가 빨간 표시(주소 초과)로 바뀌지 않았습니다');
        need(!!badge && /주소 초과 \d+줄/.test(badge.textContent), '목록에서 주소 3줄 초과 빨간 경고 배지가 보이지 않습니다: ' + (badge ? badge.textContent : '없음'));
        const af = it.addrFit;
        const arpt = (af.pt && af.pt < 11.99 && linesAt(af.t, 11.99) > 2) ? af.pt : 11.99;
        const al = addrPrintLines(af.t, arpt);
        need(al > 2, '시험용으로 길게 바꾼 주소가 인쇄면에서 3줄이 아닙니다: ' + al + '줄');
        need(!!badge && badge.textContent.indexOf(al + '줄') >= 0, '목록 경고 줄 수(' + (badge ? badge.textContent : '없음') + ')가 인쇄면 계산(' + al + '줄)과 다릅니다');
        let calc = 0;
        ITEMS.forEach(function(x){
          const f = x.addrFit || fitAddr(x);
          const p = (f.pt && f.pt < 11.99 && linesAt(f.t, 11.99) > 2) ? f.pt : 11.99;
          if (addrPrintLines(f.t, p) > 2) calc++;
        });
        const shown = document.querySelectorAll('#tbody td.acell .addrover').length;
        need(shown === calc, '목록의 빨간 주소 표시 수(' + shown + ')가 인쇄면 계산(' + calc + ')과 다릅니다');
        out.notes.push('주소 3줄 초과 경고 — 주소를 길게 고친 1줄에 인쇄 전 바로 빨간 표시 「' + (badge ? badge.textContent : '') + '」 · 인쇄면 계산 ' + al + '줄과 일치 · 목록 빨간 표시 ' + shown + '줄 = 계산 ' + calc + '줄');
      } catch(e){ out.fails.push('검사 중 오류: ' + (e && e.message ? e.message : e)); }
      return out;
    }
    """
    try:
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        return [("전체", "주소 3줄 초과 경고 동작을 확인하지 못했습니다: %s" % e)]
    out = [("전체", m) for m in (r.get("fails") or [])]
    if not out:
        for m in (r.get("notes") or []):
            _note(ctx, m)
    return out


def pre_tempRestore(ctx):
    """⑤ 임시 저장 자동 복원 — 저장한 뒤 페이지를 새로 열면 체크·고친 주소·음영이 그대로 돌아오고,
    다른 조회 기준(낙찰용)이 저장한 내역은 거절하며, 전체 초기화가 임시저장 칸을 지우는지 본다."""
    out = []
    pg = None
    errs = []
    try:
        pg = _own_page(ctx["path"])
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.wait_for_timeout(1200)
        pg.evaluate("""() => {
          window.print = function(){};
          const its = ITEMS;
          its[0].sel = true; its[5].sel = true; its[10].sel = true;
          openEdit(its[1].key);
          document.getElementById('f_road').value = '서울특별시 강북구 도봉로123길 45-67 삼성아트빌 제2단지 에이동 101동 지하2층 상가 301호 앞 관리사무소 옆 근린생활시설 뒤편 주차장 입구 옆 별관 2층 사무실';
          document.getElementById('f_bldg').value = '';
          saveEdit();
        }""")
        pg.wait_for_timeout(800)
        r = pg.evaluate("""() => {
          saveTemp();
          const o = JSON.parse(localStorage.getItem('DM_20261213_V49_TEMP') || '{}');
          return {mode: o.mode, n: o.items ? o.items.length : 0, sel: o.items ? o.items.filter(x => x.sel).length : 0,
                  total: (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : ITEMS.length,
                  shadeLS: localStorage.getItem('DM_20261204_SHADE')};
        }""")
        if not (r.get("mode") == "pre" and r.get("sel") == 3):
            return [("전체", "임시 저장본이 제대로 만들어지지 않았습니다: %s" % r)]
        pg.reload(wait_until="domcontentloaded", timeout=120000)
        r2rows = 0
        for _ in range(60 if QUICK else 40):
            pg.wait_for_timeout(500)
            r2rows = pg.evaluate("() => document.querySelectorAll('#tbody tr[data-key]').length")
            if r2rows == r.get("total"):
                break
        if r2rows != r.get("total"):
            pg.wait_for_timeout(2000)
        else:
            pg.wait_for_timeout(1200)
        r2 = pg.evaluate("""() => ({
          items: ITEMS.length, sel: ITEMS.filter(x => x.sel).length,
          checked: document.querySelectorAll('#tbody input.cb:checked').length,
          rows: document.querySelectorAll('#tbody tr[data-key]').length,
          over: document.querySelectorAll('#tbody td.acell .addrover').length,
          shadeRows: document.querySelectorAll('#tbody tr.shade').length,
          shade: ITEMS.filter(x => x.shade).length,
          all: (typeof V49_PRE !== 'undefined') ? !!V49_PRE.on : null,
          metaCount: (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : null,
          dateTxt: document.getElementById('bidDateTxt').textContent
        })""")
        if not (r2.get("rows") == (r2.get("metaCount") or 920) and r2.get("sel") == 3 and r2.get("checked") >= 3):
            out.append(("전체", "새로 열었을 때 체크한 3건이 되살아나지 않았습니다: 선택 %s · 체크칸 %s · 줄 %s"
                        % (r2.get("sel"), r2.get("checked"), r2.get("rows"))))
        if r2.get("over") != 1 or r2.get("shadeRows", 0) < 1:
            out.append(("전체", "새로 열었을 때 고친 주소(%s줄 빨간 표시)·노란 음영(%s줄)이 되살아나지 않았습니다"
                        % (r2.get("over"), r2.get("shadeRows"))))
        if errs:
            out.append(("전체", "새로 여는 동안 오류가 났습니다: %s" % " / ".join(errs[:2])))
        pg.evaluate("""() => { const o = JSON.parse(localStorage.getItem('DM_20261213_V49_TEMP') || '{}'); o.mode = 'post'; localStorage.setItem('DM_20261213_V49_TEMP', JSON.stringify(o)); }""")
        errs.clear()
        quick_direct = False
        if QUICK:
            # R5 --quick: 두 번째 전체 재로딩(수 초~수십 초)을 줄인다 — 새로 열 때 부르는 같은 함수(loadTempSilently)를
            #   직접 불러 «낙찰용 저장본 거절»과 «상태가 그대로» 를 확인한다(--full 은 새로 열어 확인).
            r3 = pg.evaluate("""() => {
              const b = {items: ITEMS.length, sel: ITEMS.filter(x => x.sel).length,
                         over: document.querySelectorAll('#tbody td.acell .addrover').length};
              const ret = (typeof loadTempSilently === 'function') ? loadTempSilently() : 'no-fn';
              return {items: ITEMS.length, sel: ITEMS.filter(x => x.sel).length,
                      over: document.querySelectorAll('#tbody td.acell .addrover').length, ret: ret, before: b};
            }""")
            ok3 = (r3.get("ret") is False and r3.get("items") == (r3.get("before") or {}).get("items")
                   and r3.get("sel") == (r3.get("before") or {}).get("sel")
                   and r3.get("over") == (r3.get("before") or {}).get("over"))
            if not ok3:
                out.append(("전체", "다른 조회 기준(낙찰용)이 저장한 내역을 되살렸습니다(--quick 직접 호출): 반환 %s · 선택 %s→%s · 빨간 표시 %s→%s · 줄 %s→%s"
                            % (r3.get("ret"), (r3.get("before") or {}).get("sel"), r3.get("sel"),
                               (r3.get("before") or {}).get("over"), r3.get("over"),
                               (r3.get("before") or {}).get("items"), r3.get("items"))))
            quick_direct = True
        else:
            pg.reload(wait_until="domcontentloaded", timeout=120000)
            pg.wait_for_timeout(3500)
            r3 = pg.evaluate("""() => ({items: ITEMS.length, sel: ITEMS.filter(x => x.sel).length,
              over: document.querySelectorAll('#tbody td.acell .addrover').length,
              metaCount: (typeof PRE_META !== 'undefined' && PRE_META.count) ? PRE_META.count : null,
              road0: String((ITEMS[0] || {}).road || '').length})""")
            if not (r3.get("items") == (r3.get("metaCount") or 920) and r3.get("sel") == 0 and r3.get("over") == 0):
                out.append(("전체", "다른 조회 기준(낙찰용)이 저장한 내역을 되살렸습니다: 선택 %s · 빨간 표시 %s · 줄 %s"
                            % (r3.get("sel"), r3.get("over"), r3.get("items"))))
            if errs:
                out.append(("전체", "낙찰용 저장본을 거절하는 동안 오류가 났습니다: %s" % " / ".join(errs[:2])))
        if quick_direct and errs:
            out.append(("전체", "낙찰용 저장본을 거절하는 동안 오류가 났습니다: %s" % " / ".join(errs[:2])))
        r4 = pg.evaluate("""() => {
          saveTemp();
          const has1 = localStorage.getItem('DM_20261213_V49_TEMP') !== null;
          resetAll();
          const has2 = localStorage.getItem('DM_20261213_V49_TEMP') !== null;
          return {has1, has2};
        }""")
        if not r4.get("has1") or r4.get("has2"):
            out.append(("전체", "전체 초기화가 임시저장 칸을 지우지 않았습니다: 저장됨 %s · 남음 %s" % (r4.get("has1"), r4.get("has2"))))
        if not out:
            _note(ctx, "임시 저장 자동 복원 — 새로 열면 선택 3건·체크칸 %s·고친 주소 빨간 표시 1줄·노란 음영 %s줄 복원 · 낙찰용 저장본 거절%s · 전체 초기화가 임시저장 칸 삭제"
                  % (r2.get("checked"), r2.get("shadeRows"),
                     "(--quick: 새로 열기 대신 loadTempSilently() 직접 호출로 확인)" if quick_direct else ""))
    except Exception as e:
        out.append(("전체", "임시 저장 자동 복원을 확인하지 못했습니다: %s" % e))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


def load_owner(path):
    txt = open(path, encoding="utf-8").read()
    m = re.search(r'<script id="case-db" type="application/json">([\s\S]*?)</script>', txt)
    db = json.loads(m.group(1)) if m else {"courts": [], "cases": []}
    ma = re.search(r'<script id="case-area" type="application/json">([\s\S]*?)</script>', txt)
    area = json.loads(ma.group(1)) if ma else {}
    return {"db": db, "cases": db.get("cases") or [], "courts": db.get("courts") or [],
            "area": area, "groups": {"owner-db": db.get("cases") or []}, "path": path}


def owner_hasCases(ctx):
    cnt = len(ctx["cases"])
    if cnt < 3000:
        return [("전체", "사건 수 부족: %d건 (최소 3,000건 이상 필요)" % cnt)]
    return []



# ── 물건번호 (N) 전수 통일 (2026-12-21) — 원문에 [N]이 있을 때만 (N), 있으면 물건 1건이어도 (N) ──
_ITEMNO_TRUTH = None
_ITEMNO_IDX = {}


def _itemno_truth():
    """원문 대괄호 truth — dump JSON(top.caseInfo.caseNoString) + 11-20·11-23 원자료.

    반환: (truth, tcase, tcs, t20, t23)
      truth[(courtBubCd, year, int(사건번호), 물건번호)] = True/False  (원문에 [N] 있음)
      tcase[(courtBubCd, year, int(사건번호))] = True/False  (사건 단위 — 같은 사건은 [N] 유무가 같다)
      tcs[(courtString, year, int(사건번호), 물건번호)] — 영구 검색 색인(법원계 표기) 대조용
      t20[(year, int(사건번호), 물건번호)] — auction_20261120/items_final.json label (예 2025-508801[2])
      t23[(year, int(사건번호), 물건번호)] — auction_20261123/ggi_items.json key (예 2023-58401[1])
    """
    global _ITEMNO_TRUTH
    if _ITEMNO_TRUTH is not None:
        return _ITEMNO_TRUTH
    here = os.path.dirname(os.path.abspath(__file__))
    host = os.path.dirname(here)                           # tools/gate.py → 작업 뿌리, pv-deploy/tools → pv-deploy
    roots, files = [], []
    for cand in (os.getcwd(), host, os.path.dirname(host)):  # 명령을 돌린 자리 + 뿌리와 그 위(원문 dump 가 있는 곳)
        if cand and os.path.isdir(cand) and cand not in roots:
            roots.append(cand)
    truth, tcase, tcs, t20, t23 = {}, {}, {}, {}, {}
    _ITEMNO_IDX.clear()
    seen_f = set()
    for root in roots:
        try:
            out = subprocess.check_output(
                ["find", root, "-type", "f", "-name", "*.json", "-iname", "*dump*"],
                text=True, stderr=subprocess.DEVNULL)
        except Exception:
            continue
        for f in out.splitlines():
            if f in seen_f or "/handoffs/" in f or "/node_modules/" in f:
                continue
            seen_f.add(f)
            files.append(f)
    root = host if os.path.isdir(os.path.join(host, "auction_20261120")) else os.path.dirname(host)
    for f in files:
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(d, list):
            continue
        for rec in d:
            if not isinstance(rec, dict):
                continue
            ci = (rec.get("top") or {}).get("caseInfo") or {}
            cns = str(ci.get("caseNoString") or "")
            if not cns:
                continue
            cn = str(ci.get("caseNo") or "")
            if len(cn) < 5:
                continue
            bub = str(ci.get("courtBubCd") or "")
            mul = int(ci.get("mulNo") or 1)
            br = "[" in cns
            truth[(bub, cn[:4], int(cn[4:] or 0), mul)] = br
            tcase[(bub, cn[:4], int(cn[4:] or 0))] = br
            tcs[(str(ci.get("courtString") or ""), cn[:4], int(cn[4:] or 0), mul)] = br
            try:
                _ap = int(re.sub(r"[^0-9]", "", str(ci.get("appraisalAmtValue") or ci.get("appraisalAmt") or "")) or 0)
            except Exception:
                _ap = 0
            _ITEMNO_IDX.setdefault((cn[:4], int(cn[4:] or 0)), []).append({
                "mul": mul, "br": br, "bub": bub,
                "courtName": str(ci.get("courtName") or ""),
                "courtString": str(ci.get("courtString") or ""),
                "addr": str(ci.get("address") or ""),
                "appraisal": _ap,
                "debtor": str(ci.get("debtor") or ""),
            })
    try:
        p20 = os.path.join(root, "auction_20261120", "items_final.json")
        if os.path.exists(p20):
            for x in json.load(open(p20, encoding="utf-8")):
                m = re.match(r"^(\d{4})-(\d+)(?:\[(\d+)\])?$", str(x.get("label", "")))
                if m:
                    y, num, it = m.groups()
                    t20[(y, int(num), int(it) if it else int(x.get("mul") or 1))] = bool(it)
        psel = os.path.join(root, "auction_20261123", "sel_final.json")
        pggi = os.path.join(root, "auction_20261123", "ggi_items.json")
        if os.path.exists(psel) and os.path.exists(pggi):
            ggi = json.load(open(pggi, encoding="utf-8"))
            for x in json.load(open(psel, encoding="utf-8")):
                base = "%d-%d" % (x["year"], x["case"])
                k = "%s[%d]" % (base, x["mul"])
                t23[(str(x["year"]), int(x["case"]), int(x["mul"]))] = (base not in ggi and k in ggi)
    except Exception:
        pass
    _ITEMNO_TRUTH = (truth, tcase, tcs, t20, t23)
    return _ITEMNO_TRUTH


_ITEMNO_KEY_RE = re.compile(r"^(\d{4})-(\d+)-(\d+)(?:@([^@|]+))?(?:\|[^|]+)?$")


def owner_itemNoRule(ctx):
    """[36] 물건번호 (N) 규칙 (2026-12-21) — 소유자·채무자 화면.

    IF (원문 caseNoString 에 [N]이 있는데 (N)을 안 붙임 / 원문에 없는데 (N)을 붙임 / case_disp·제목에 빠짐 /
        (N) 입력 검색이 안 됨 / 다른 법원 같은 사건번호가 섞임) → 차단.
    원문에 [N]이 있으면 색인 안에 다른 물건이 있든 없든(ITEMCOUNT=1이어도) 반드시 (N)을 붙인다.
    경매개시일 920건은 예정검색 원자료에 대괄호 표기가 없어 «미대조»로 둔다(괄호 없이 표시).
    """
    out = []
    cases = ctx.get("cases") or []
    courts = ctx.get("courts") or []
    truth, tcase, _tcs, t20, t23 = _itemno_truth()
    if not truth:
        _note(ctx, "원문 덤프 파일이 없어 물건번호 원문 대조를 건너뜁니다")
        return []
    cnt = {}
    for r in cases:
        k = (r[0], r[1])
        cnt[k] = cnt.get(k, 0) + 1
    miss, fake, unknown = [], [], 0
    for r in cases:
        if r[0] >= len(courts):
            continue
        c = courts[r[0]]
        bub = str(c[2])
        yr, _, num = str(r[1]).partition("-")
        try:
            n, it = int(num), int(r[2])
        except Exception:
            continue
        br = truth.get((bub, yr, n, it))
        if br is None and r[13] == "2026-11-20":
            br = t20.get((yr, n, it))
        if br is None and r[13] == "2026-11-23":
            br = t23.get((yr, n, it))
        if br is None:
            br = tcase.get((bub, yr, n))
        if br is None:
            unknown += 1
            continue
        brv = r[16] if len(r) > 16 else None
        multi = it and cnt.get((r[0], r[1]), 0) > 1
        shown = (brv is True or brv == 1) or (brv is None and multi)
        if br and not shown:
            miss.append("%s %s타경%s(%s)" % (c[1], yr, num, it))
        if (not br) and shown:
            fake.append("%s %s타경%s(%s)" % (c[1], yr, num, it))
    if miss:
        out.append(("전체", "물건번호 (N) 괄호 누락 %d건 — 원문에 [N]이 있는데 표시 안 됨: %s"
                    % (len(miss), ", ".join(miss[:5]))))
    if fake:
        out.append(("전체", "거짓 괄호 %d건 — 원문에 [N]이 없는데 (N)을 붙임: %s"
                    % (len(fake), ", ".join(fake[:5]))))
    if out:
        return out
    _note(ctx, "물건번호 원문 대조 — 대조 %d건(원문 [N] 있음 %d건 전부 표시) · 미대조 %d건(경매개시일) · 누락 0 · 거짓 0"
          % (len(cases) - unknown, sum(1 for r in cases if len(r) > 16 and r[16] == 1), unknown))

    # ── 실제 화면(JS) 확인: 대표 사건 열기 · (N) 입력 검색 · case_disp · 법원 구분
    try:
        reps = []
        for r in cases:
            if r[0] >= len(courts):
                continue
            bub = str(courts[r[0]][2])
            yr, _, num = str(r[1]).partition("-")
            try:
                n, it = int(num), int(r[2])
            except Exception:
                continue
            if truth.get((bub, yr, n, it)) is True and cnt.get((r[0], r[1]), 0) == 1:
                reps.append(("miss", r, courts[r[0]]))
                if len([x for x in reps if x[0] == "miss"]) >= 3:
                    break
        for r in cases:
            if r[0] >= len(courts):
                continue
            bub = str(courts[r[0]][2])
            yr, _, num = str(r[1]).partition("-")
            try:
                n, it = int(num), int(r[2])
            except Exception:
                continue
            if truth.get((bub, yr, n, it)) is False and r[15]:
                reps.append(("single", r, courts[r[0]]))
                break
        seen_pair = {}
        for r in cases:
            if r[0] >= len(courts):
                continue
            bub = str(courts[r[0]][2])
            yr, _, num = str(r[1]).partition("-")
            try:
                n, it = int(num), int(r[2])
            except Exception:
                continue
            if cnt.get((r[0], r[1]), 0) > 1 and truth.get((bub, yr, n, it)) is True:
                seen_pair.setdefault((r[0], r[1]), []).append(r)
        pair_case = None
        for k, arr in seen_pair.items():
            iset = [int(x[2]) for x in arr]
            if 1 in iset and 2 in iset and all(x[15] for x in arr if int(x[2]) in (1, 2)):
                pair_case = (arr, courts[arr[0][0]])
                break
        by_no = {}
        for r in cases:
            by_no.setdefault(r[1], set()).add(r[0])
        cross = next(((no, sorted(idx)) for no, idx in by_no.items() if len(idx) > 1), None)
        path = os.path.abspath(ctx["path"])
        _get_page(ctx["path"])
        pg = _BROWSER.new_page()
        try:
            for tag, r, c in reps:
                qs = "court=%s&case=%s&item=%s" % (str(c[2]), r[1], r[2])
                if r[15]:
                    qs += "&code=%s" % r[15]
                pg.goto("file://" + path + "?" + qs, wait_until="load")
                pg.wait_for_timeout(60)
                info = pg.evaluate("""() => ({
                    title: document.title,
                    cno: (document.querySelector('#case-line .cno') || {}).textContent || '',
                    hidden: document.getElementById('screen-case').hidden })""")
                if tag == "miss":
                    want = "(%s)" % r[2]
                    if info["hidden"] or want not in info["cno"] or want not in info["title"]:
                        out.append(("전체", "물건번호 (N) 화면 표시 누락 — %s %s 물건 %s (제목 %s / 사건번호줄 %s)"
                                    % (c[1], r[1], r[2], info["title"], info["cno"])))
                else:
                    if info["hidden"] or "(" in info["cno"]:
                        out.append(("전체", "괄호 없는 단독 사건에 (N)이 붙음 — %s %s 물건 %s (사건번호줄 %s)"
                                    % (c[1], r[1], r[2], info["cno"])))
            if pair_case:
                arr, c = pair_case
                got = {}
                for r in arr:
                    if int(r[2]) not in (1, 2):
                        continue
                    qs = "court=%s&case=%s&item=%s&code=%s" % (str(c[2]), r[1], r[2], r[15])
                    pg.goto("file://" + path + "?" + qs, wait_until="load")
                    pg.wait_for_timeout(60)
                    got[int(r[2])] = pg.evaluate("() => (document.querySelector('#case-line .cno') || {}).textContent || ''")
                if "(1)" not in got.get(1, "") or "(2)" not in got.get(2, "") or got.get(1) == got.get(2):
                    out.append(("전체", "같은 사건 물건 1·2가 (1)/(2)로 구분되지 않음: %s" % (got,)))
            r0 = reps[0][1] if reps else None
            if r0 is not None:
                yr, _, num = str(r0[1]).partition("-")
                got = pg.evaluate("""(a) => {
                    const p = parseCaseNo(a.y + '타경' + a.n + '(' + a.i + ')');
                    const f = p ? findCases(p) : [];
                    const rec = RECS.find(x => x.case_no === a.case && String(x.item_no) === a.i);
                    return { p: p, n: f.length,
                             ok: f.length === 1 && String(f[0].item_no) === String(a.i) && (f[0].case_disp || '').indexOf('(' + a.i + ')') >= 0,
                             disp: rec ? rec.case_disp : '' };
                }""", {"y": yr, "n": num, "i": str(r0[2]), "case": r0[1]})
                if not got.get("ok"):
                    out.append(("전체", "«%s타경%s(%s)» 입력 검색 실패 — parseCaseNo=%s / 결과 %s / case_disp «%s»"
                                % (yr, num, r0[2], got.get("p"), got.get("n"), got.get("disp"))))
            if cross:
                no, idxs = cross
                got = pg.evaluate("""(a) => {
                    const p = parseCaseNo(a.no.replace('-', '타경'));
                    const f = p ? findCases(p) : [];
                    return { n: f.length, courts: Array.from(new Set(f.map(x => x.court_code))).length,
                             all: f.every(x => x.case_no === a.no) };
                }""", {"no": no})
                if got.get("courts", 0) < 2 or not got.get("all"):
                    out.append(("전체", "다른 법원 같은 사건번호가 섞이거나 빠짐 — %s: %s" % (no, got)))
        finally:
            pg.close()
    except Exception as e:
        out.append(("전체", "물건번호 (N) 화면 동작을 확인하지 못했습니다: %s" % e))
    return out


def dm_itemNoRule(ctx):
    """[29] 물건번호 (N) 규칙 (2026-12-21) — 낙찰용 DM 962건.

    IF (원문에 [N]이 있는데 caseLabel(목록·속지 인쇄)에 (N)이 없음 / 원문에 없는데 (N)을 붙임 /
        (N) 입력 검색(matchQ)이 안 됨 / 열쇠(key)가 법원+연도타경+일련번호+물건번호를 구분하지 못함 /
        영구 검색 색인(ARCHIVE_SEARCH)에 [N]이 남거나 (N)이 빠짐) → 차단.
    """
    out = []
    truth, _tcase, tcs, _t20, _t23 = _itemno_truth()
    groups = ctx.get("groups") or {}
    items = [x for arr in groups.values() for x in (arr or [])]
    if not truth or not items:
        return []
    miss, fake, nomatch, badkey = [], [], 0, []
    seen_keys, heard = {}, {}
    court_of_num = {}
    for it in items:
        k = str(it.get("key") or "")
        m = _ITEMNO_KEY_RE.match(k)
        if not m:
            badkey.append(k)
            continue
        yr, num, n = m.group(1), int(m.group(2)), int(m.group(3))
        bub = str(it.get("courtBubCd") or "")
        t = truth.get((bub, yr, num, n))
        if t is None:
            nomatch += 1
            continue
        c = str(it.get("case") or "")
        br = it.get("br")
        shown = False
        if re.search(r"\(\s*%d\s*\)\s*$" % n, c) or re.search(r"\[\s*%d\s*\]\s*$" % n, c):
            shown = True
        elif br == 1 or br is True:
            shown = True
        elif br is None and n > 1:
            shown = True
        if t and not shown:
            miss.append(k)
        if (not t) and shown:
            fake.append(k)
        if k in seen_keys:
            badkey.append("중복열쇠 " + k)
        seen_keys[k] = 1
        ident = (str(it.get("court") or ""), yr, num, n)
        if ident in heard:
            badkey.append("같은 법원·사건·물건 중복 " + k)
        heard[ident] = 1
        court_of_num.setdefault((yr, num, n), set()).add(str(it.get("court") or ""))
    if badkey:
        out.append(("전체", "열쇠(key) 형식·중복 문제 %d건: %s" % (len(badkey), ", ".join(badkey[:5]))))
    if miss:
        out.append(("전체", "물건번호 (N) 괄호 누락 %d건 — 원문에 [N]이 있는데 목록·인쇄에 없음: %s"
                    % (len(miss), ", ".join(miss[:5]))))
    if fake:
        out.append(("전체", "거짓 괄호 %d건 — 원문에 [N]이 없는데 (N)을 붙임: %s"
                    % (len(fake), ", ".join(fake[:5]))))
    if out:
        return out
    multi_court = sum(1 for v in court_of_num.values() if len(v) > 1)
    _note(ctx, "물건번호 원문 대조 %d건(미대조 %d) — 누락 0 · 거짓 0 · 열쇠 %d개 모두 다름(다른 법원 같은 번호 %d묶음은 @법원·물건번호로 구분)"
          % (len(items) - nomatch, nomatch, len(seen_keys), multi_court))

    # ── 실제 JS(caseLabel·caseBoxText·matchQ) 확인 + 영구 검색 색인 확인
    try:
        pg = _get_page(ctx["path"])
        js = """() => {
            const all = [];
            if (typeof RAW !== 'undefined') RAW.forEach(x => all.push(x));
            if (typeof RAW_D1 !== 'undefined') RAW_D1.forEach(x => all.push(x));
            if (typeof RAW_DAYS !== 'undefined') Object.keys(RAW_DAYS).forEach(d => (RAW_DAYS[d] || []).forEach(x => all.push(x)));
            const out = {};
            all.forEach(x => { out[x.key] = { l: caseLabel(x), b: caseBoxText(x), c: x.case, br: x.br }; });
            const pick = (pred) => all.find(pred);
            /* 2026-12-29 ⑬ — 시험 사건 고정 «2025-2902-1» 제거. 6일 창이 매일 밀려 그 사건이 창 밖으로
               나가면 «(N)» 입력 검색 검사가 오차단(12-28)했다. 지금 파일에 실린 «물건번호 (N)» 붙은 첫 건
               (창 안 → 없으면 영구 검색 색인)을 그때그때 골라 그 사건 번호로 검사한다. */
            const _parenN = (s) => { s = String(s || '').trim(); if (s.slice(-1) !== ')') return null; const k = s.lastIndexOf('('); if (k < 0) return null; const inside = s.slice(k + 1, -1); if (!inside) return null; for (let i = 0; i < inside.length; i++) { if (inside[i] < '0' || inside[i] > '9') return null; } return inside; };
            const _stripN = (s) => { s = String(s || '').trim(); return _parenN(s) ? s.slice(0, s.lastIndexOf('(')).trim() : s; };
            const a = pick(x => !!_parenN(caseLabel(x))) || (() => { let f = null; Object.keys(typeof ARCHIVE_SEARCH !== 'undefined' ? ARCHIVE_SEARCH : {}).forEach(d => ((typeof ARCHIVE_SEARCH !== 'undefined' ? ARCHIVE_SEARCH[d] : null) || []).forEach(x => { if (!f && _parenN(x.cs)) f = { key: x.k, case: _stripN(x.cs), br: 1, court: x.crt, parties: x.pt, addr: x.ad, road: x.rd, zip: x.zp, usage: x.us }; })); return f; })();
            const n = pick(x => x.br === 0 && !/\\(\\d+\\)/.test(x.case));
            const arch = [];
            Object.keys(ARCHIVE_SEARCH || {}).forEach(d => (ARCHIVE_SEARCH[d] || []).forEach(x =>
                arch.push({k: x.k, cs: x.cs, crt: x.crt, d: d})));
            return {
              labels: out, arch: arch,
              mq: a ? (() => {
                const _n = itemNoOf(a);
                const _num = (String(a.case || '').match(/([0-9]+)[ ]*$/) || [])[1] || '';
                return {
                  q1: matchQ(a, _num + '(' + _n + ')'),
                  q2: matchQ(a, a.case + '(' + _n + ')'),
                  q3: matchQ(a, String(a.case).replace(/ /g, '') + '(' + _n + ')'),
                  q4: matchQ(a, _num),
                  l: caseLabel(a), b: caseBoxText(a), key: a.key, n: _n };
              })() : null,
              single: n ? caseLabel(n) : null
            };
        }"""
        r = pg.evaluate(js)
        labs = r.get("labels") or {}
        bad = []
        for it in items:
            k = str(it.get("key") or "")
            m = _ITEMNO_KEY_RE.match(k)
            if not m:
                continue
            yr, num, n = m.group(1), int(m.group(2)), int(m.group(3))
            bub = str(it.get("courtBubCd") or "")
            t = truth.get((bub, yr, num, n))
            if t is None:
                continue
            want = str(it.get("case") or "") + (("(%d)" % n) if t else "")
            got = (labs.get(k) or {}).get("l")
            if got != want:
                bad.append("%s: %s (기대 %s)" % (k, got, want))
        if bad:
            out.append(("전체", "caseLabel(목록·속지 인쇄) 원문 대조 불일치 %d건: %s" % (len(bad), "; ".join(bad[:4]))))
        mq = r.get("mq") or {}
        if not (mq.get("q1") and mq.get("q2") and mq.get("q3") and mq.get("q4")):
            out.append(("전체", "«(N)» 입력 검색(matchQ) 실패: %s" % (mq,)))
        if mq:
            _mm = re.search(r"\((\d+)\)\s*$", str(mq.get("l", "")))
            if (not _mm) or int(_mm.group(1)) != int(mq.get("n") or 0) or not mq.get("key"):
                out.append(("전체", "«%s» 물건번호 (N) caseLabel 누락: %s" % (mq.get("key"), mq.get("l"))))
        if r.get("single") and "(" in str(r.get("single")):
            out.append(("전체", "괄호 없는 단독 사건에 (N)이 붙음: %s" % r.get("single")))
        # 영구 검색 색인(ARCHIVE_SEARCH) — [N] 금지, 원문 대조 (N) 일치
        abad, amiss, aunk = [], [], 0
        for x in (r.get("arch") or []):
            cs = str(x.get("cs") or "")
            if re.search(r"\[\d+\]", cs):
                abad.append("%s %s" % (x.get("k"), cs))
                continue
            m = re.match(r"^(\d{4})-(\d+)-(\d+)", str(x.get("k") or ""))
            if not m:
                aunk += 1
                continue
            t = tcs.get((str(x.get("crt") or ""), m.group(1), int(m.group(2)), int(m.group(3))))
            if t is None:
                aunk += 1
                continue
            core = re.sub(r"\s*\([^()]*계\)\s*$", "", cs)
            shown = bool(re.search(r"\(\s*%s\s*\)\s*$" % m.group(3), core))
            if t and not shown:
                amiss.append("%s %s (%s)" % (x.get("k"), cs, x.get("d")))
        if abad:
            out.append(("전체", "영구 검색 색인(ARCHIVE_SEARCH)에 대괄호 [N] 남음 %d건: %s" % (len(abad), ", ".join(abad[:4]))))
        if amiss:
            out.append(("전체", "영구 검색 색인(ARCHIVE_SEARCH)에 (N) 누락 %d건: %s" % (len(amiss), ", ".join(amiss[:4]))))
        if not out:
            _note(ctx, "영구 검색 색인 %d건 대조 — 대괄호 0 · (N) 누락 0 (미대조 %d)" % (len(r.get("arch") or []), aunk))
    except Exception as e:
        out.append(("전체", "물건번호 (N) 화면 동작을 확인하지 못했습니다: %s" % e))
    return out


# ── 물건번호 (N) 규칙 2단계 (2026-12-21) — 권리분석 사이트 · 4p · 등기부 샘플 ──
def _itemno_court_match(icourt, dname):
    """index.html 법원 이름과 덤프 courtName 이 같은 법원인지 (지원 줄임·통합 표기 허용)."""
    a = re.sub(r"\s+", "", str(icourt or ""))
    b = re.sub(r"\s+", "", str(dname or ""))
    if not a or not b:
        return False
    if a == b or a.endswith(b) or b.endswith(a):
        return True
    if "지방법원" in a:
        head, _, tail = a.partition("지방법원")
        if tail and b.endswith(tail):
            return True
        if not tail and b.startswith(head) and b.endswith("지원"):
            return True
    return False


def _itemno_idx_rows(yr, ser, court=None):
    rows = _ITEMNO_IDX.get((str(yr), int(ser))) or []
    if not rows:
        return []
    hit = [r for r in rows if _itemno_court_match(court, r.get("courtName"))]
    return hit or rows


def _itemno_guess_item(case, rows):
    """사건번호에 (N)이 없을 때 원문 덤프 행과 주소·감정가로 그 표본의 물건번호를 찾는다."""
    def norm(x):
        return re.sub(r"\s+", "", re.sub(r"\([^)]*\)\s*$", "", str(x or "")))
    addr = norm((case or {}).get("addr"))
    got = []
    if addr:
        for r in rows:
            ra = norm(r.get("addr"))
            if ra and (ra == addr or ra in addr or addr in ra):
                got.append(r["mul"])
    if not got:
        try:
            ap = int((case or {}).get("appraisal") or 0)
        except Exception:
            ap = 0
        if ap:
            for r in rows:
                if r.get("appraisal") and int(r["appraisal"]) == ap:
                    got.append(r["mul"])
    got = sorted(set(got))
    return got[0] if len(got) == 1 else None


def _itemno_judge(shown, court, case_info=None):
    """«사건번호 표시 문자열»(법원+연도타경 일련번호+(N))이 원문 규칙에 맞는지.

    반환: ("ok"|"missing"|"fake"|"bad", 설명)
      ok      — 원문 [N] 있으면 (N) 붙음 / 없으면 괄호 없음
      missing — 원문에 [N]이 있는데 괄호가 없음
      fake    — 원문에 [N]이 없는데 괄호를 붙임 (합성 표본에 임의 괄호 포함)
      bad     — 사건번호 꼴이 아님
    """
    t = re.sub(r"\s+", "", str(shown or ""))
    m = re.match(r"^(\d{4})타경(\d+)(?:\((\d+)\))?$", t)
    if not m:
        return "bad", t
    yr, ser, it = m.group(1), int(m.group(2)), (int(m.group(3)) if m.group(3) else None)
    rows = _itemno_idx_rows(yr, ser, court)
    if rows:
        bymul = {}
        for r in rows:
            bymul.setdefault(r["mul"], r["br"])
        if it is None:
            if any(bymul.values()):
                g = _itemno_guess_item(case_info, rows) if case_info else None
                if g is not None and bymul.get(g):
                    return "missing", "(%d)" % g
                if g is None and all(bymul.values()):
                    return "missing", "(N)"
            return "ok", ""
        br = bymul.get(it)
        if br is None:
            return ("fake", "(원문에 없는 물건번호)") if not any(bymul.values()) else ("ok", "")
        if br:
            return "ok", ""
        return "fake", "(원문 [N] 없음)"
    _truth, _tc, _tcs, t20, t23 = _itemno_truth()
    tmul = set()
    for src in (t20, t23):
        for k, v in src.items():
            if str(k[0]) == yr and int(k[1]) == ser and v:
                tmul.add(int(k[2]))
    if it is not None:
        if it in tmul:
            return "ok", ""
        return "fake", "(원문 대조 자료 없는 (N))"
    return "ok", ""


def _itemno_raw_block(raw, name):
    """«var NAME = { ... };» 블록 본문을 중괄호 짝으로 잘라 낸다."""
    m = re.search(r"(?:var|const|let)\s+" + re.escape(name) + r"\s*=\s*\{", raw)
    if not m:
        return None
    i = m.end() - 1
    depth = 0
    for j in range(i, len(raw)):
        ch = raw[j]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return raw[i:j + 1]
    return None


def search_itemNoRule(ctx):
    """[24] 물건번호 (N) 규칙 2단계 (2026-12-21) — 권리분석 사이트(pv-deploy/index.html).

    IF (CASES 41건 중 원문 [N]이 있는데 사건번호에 (N)이 빠짐 / 원문에 없는데 (N)을 붙임 /
        V6_META·META·M8·META15·OWNER 표의 itemNo·no 가 사건번호 (N) 규칙과 다름 /
        사건번호 대괄호 [N] 표기 / (N) 입력 검색·뒷자리 검색이 안 됨 / 괄호 없는 사건에 «물건 (N)» 배지) → 차단.
    원문 = 모든 dump JSON 의 top.caseInfo.caseNoString ([N] 유무) + 11-20·11-23 원자료.
    합성 샘플(원문 없음)은 괄호 없음이 정본 — 임의 (N)을 붙이면 거짓 괄호로 차단.
    """
    out = []
    path = os.path.abspath(ctx["path"])
    raw = open(path, encoding="utf-8").read()
    truth, _tcase, _tcs, t20, t23 = _itemno_truth()
    cases = (ctx.get("info") or {}).get("cases") or []
    if not truth or not cases:
        _note(ctx, "원문 덤프 파일이 없어 물건번호 원문 대조를 건너뜁니다")
        return []

    brhits = [re.sub(r"\s+", "", x.group(0)) for x in re.finditer(r"\d{4}\s*타\s*경\s*\d+\s*\[[^\]]*\]", raw)]
    if brhits:
        out.append(("전체", "사건번호 대괄호 [N] 표기 %d곳 — (N)으로 정정 필요: %s"
                    % (len(brhits), ", ".join(brhits[:4]))))

    missing, fake, bad, unknown, matched, shown_ok, shown_none = [], [], [], 0, 0, 0, 0
    for c in cases:
        cid = str(c.get("id") or "")
        court = str(c.get("court") or "")
        m = re.match(r"^(\d{4})타경(\d+)(?:\((\d+)\))?$", cid)
        if not m:
            bad.append(cid)
            continue
        yr, ser = m.group(1), int(m.group(2))
        rows = _itemno_idx_rows(yr, ser, court)
        st, note = _itemno_judge(cid, court, c)
        if st == "missing":
            missing.append("%s %s %s" % (court, cid, note))
        elif st == "fake":
            fake.append("%s %s %s" % (court, cid, note))
        elif st == "bad":
            bad.append(cid)
        elif rows:
            matched += 1
            if "(" in cid:
                shown_ok += 1
            else:
                shown_none += 1
        else:
            unknown += 1
    if bad:
        out.append(("전체", "사건번호 꼴이 아님 %d건: %s" % (len(bad), ", ".join(bad[:5]))))
    if missing:
        out.append(("전체", "물건번호 (N) 괄호 누락 %d건 — 원문에 [N]이 있는데 사건번호에 없음: %s"
                    % (len(missing), ", ".join(missing[:5]))))
    if fake:
        out.append(("전체", "거짓 괄호 %d건 — 원문에 [N]이 없는데 (N)을 붙임: %s"
                    % (len(fake), ", ".join(fake[:5]))))

    # ── 화면 표에 따로 적어 둔 itemNo·no (V6_META·META·M8·META15) + OWNER
    by_uid, tbl_n, tbl_bad = {}, 0, []
    for c in cases:
        by_uid[str(c.get("court")) + "|" + str(c.get("id"))] = c
    for tname, flds in (("V6_META", ("itemNo",)), ("META", ("itemNo",)), ("M8", ("itemNo",)), ("META15", ("no",))):
        blk = _itemno_raw_block(raw, tname)
        if blk is None:
            tbl_bad.append("%s 표를 찾지 못함" % tname)
            continue
        for em in re.finditer(r"'([^'|]+)\|([^'|]+)'\s*:\s*\{([^{}]*)\}", blk):
            court, cid, body = em.group(1), em.group(2), em.group(3)
            val, fld_hit = None, None
            for fld in flds:
                fm = re.search(r"(?:^|[,\s{])[\"']?" + fld + r"[\"']?\s*:\s*['\"]([^'\"]*)['\"]", body)
                if fm:
                    val, fld_hit = fm.group(1), fld
                    break
            if fld_hit is None:
                continue
            tbl_n += 1
            if "[" in val:
                tbl_bad.append("%s %s|%s %s=«%s» 대괄호" % (tname, court, cid, fld_hit, val))
                continue
            c0 = by_uid.get(court + "|" + cid)
            st, note = _itemno_judge(cid + (val or ""), court, c0)
            if st in ("missing", "fake", "bad"):
                tbl_bad.append("%s %s|%s %s=«%s» → %s%s"
                               % (tname, court, cid, fld_hit, val,
                                  {"missing": "누락", "fake": "거짓 괄호", "bad": "표기 이상"}[st], note))
    ob = _itemno_raw_block(raw, "OWNER")
    if ob is None:
        tbl_bad.append("OWNER 객체를 찾지 못함")
    else:
        om = re.search(r"\bno\s*:\s*'([^']*)'", ob)
        oi = re.search(r"\bitemNo\s*:\s*'([^']*)'", ob)
        oc = re.search(r"\bcourt\s*:\s*'([^']*)'", ob)
        if om:
            tbl_n += 1
            ov = oi.group(1) if oi else ""
            if "[" in ov or "[" in om.group(1):
                tbl_bad.append("OWNER %s 대괄호" % om.group(1))
            st, note = _itemno_judge(om.group(1) + ov, oc.group(1) if oc else "", None)
            if st in ("missing", "fake", "bad"):
                tbl_bad.append("OWNER %s itemNo=«%s» → %s%s"
                               % (om.group(1), ov,
                                  {"missing": "누락", "fake": "거짓 괄호", "bad": "표기 이상"}[st], note))
    if tbl_bad:
        out.append(("전체", "화면 표 itemNo·no 불일치 %d곳: %s" % (len(tbl_bad), "; ".join(tbl_bad[:5]))))
    if out:
        return out
    _note(ctx, "물건번호 원문 대조 — CASES %d건 중 대조 %d건(원문 [N] 있음 %d건 모두 (N) 표시 · [N] 없음 %d건 모두 괄호 없음) · 합성/미대조 %d건 · 표 5종 %d항목 대조 · 대괄호 [N] 0 · 누락 0 · 거짓 0"
          % (len(cases), matched, shown_ok, shown_none, unknown, tbl_n))

    # ── 실제 화면: (N) 입력 검색 · 뒷자리 검색 · 표시 · OWNER
    try:
        pg = _get_page(ctx["path"])
        errs = []
        on_c = lambda m: errs.append("console: " + str(m.text)[:120]) if m.type == "error" else None
        on_e = lambda e: errs.append("pageerror: " + str(e)[:120])
        pg.on("console", on_c)
        pg.on("pageerror", on_e)
        try:
            pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(m => { m.style.display = 'none'; }); }")

            def _search(q):
                pg.fill("#s-query", q)
                pg.click("#v19-search-btn")
                pg.wait_for_timeout(80)
                r = pg.evaluate("""() => ({
                    n: document.querySelectorAll('#sr-list .sr-row').length,
                    ids: Array.from(document.querySelectorAll('#sr-list .sr-row .sr-no')).map(e => (e.textContent || '').trim()) })""")
                pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(m => { m.style.display = 'none'; }); }")
                return r

            ex = pg.evaluate("""() => ['2025타경5912(1)','2025타경65030(1)','2025타경65030','2025 타경 65030[1]','2025타경22180'].map(q => extractCaseInfo(q).caseNo)""")
            want_ex = ["2025타경5912(1)", "2025타경65030(1)", "2025타경65030", "2025타경65030(1)", "2025타경22180"]
            if ex != want_ex:
                out.append(("전체", "extractCaseInfo 가 사건번호의 (N)을 읽지 못함: %s (기대 %s)" % (ex, want_ex)))
            paren_ids = [str(c.get("id")) for c in cases if re.search(r"\(\d+\)$", str(c.get("id") or ""))]
            for pid in paren_ids:
                r = _search(pid)
                if r.get("ids") != [pid]:
                    out.append(("전체", "«%s» 입력 검색 실패 — 결과 %s %s" % (pid, r.get("n"), r.get("ids"))))
            for q in ("2025타경65030", "65030"):
                r = _search(q)
                if "2025타경65030(1)" not in (r.get("ids") or []):
                    out.append(("전체", "«%s» 검색에 «2025타경65030(1)»가 나오지 않음: %s" % (q, r.get("ids"))))
            for q in ("2025타경22180(2)", "2025타경1970(1)", "2024타경1234(1)"):
                r = _search(q)
                if r.get("n"):
                    out.append(("전체", "거짓 괄호 «%s» 검색 결과가 %d건 나옴: %s" % (q, r.get("n"), r.get("ids"))))
            # 사건 열기 — 괄호 없는 1970 · (1) 복원 65030(1)
            pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
            pg.wait_for_timeout(30)
            for cid, want_in, ban in (("2025타경1970", "2025타경1970", ("2025타경1970(", "물건 (1)")),
                                      ("2025타경65030(1)", "2025타경65030(1)", ())):
                op = pg.evaluate("""(cid) => { try {
                    const c = CASES.find(x => x.id === cid); if (!c) return 'case_not_found';
                    state.v13SkipStage = true; proceedOpenCase(c.uid); state.v13SkipStage = false;
                    document.querySelectorAll('.modal-bg').forEach(m => { m.style.display = 'none'; });
                    return 'ok'; } catch (e) { return 'err:' + String(e).slice(0, 100); } }""", cid)
                if op != "ok":
                    out.append(("전체", "«%s» 화면을 열지 못했습니다(%s)" % (cid, op)))
                    continue
                pg.wait_for_timeout(60)
                r = pg.evaluate("""() => ({
                    bfull: Array.from(document.querySelectorAll('#r-basic-body .b-full')).map(e => (e.textContent || '').trim()),
                    itemno: Array.from(document.querySelectorAll('#r-basic-body .item-no')).map(e => (e.textContent || '').trim()),
                    cur: (typeof state !== 'undefined' && state.curCase) ? state.curCase.id : '' })""")
                txt = " | ".join(r.get("bfull") or []) + " " + " ".join(r.get("itemno") or [])
                if want_in not in txt or r.get("cur") != cid:
                    out.append(("전체", "«%s» 화면 사건번호 표시가 틀림: %s" % (cid, txt[:120])))
                for b in ban:
                    if b in txt:
                        out.append(("전체", "«%s» 화면에 거짓 표기 «%s»가 남음: %s" % (cid, b, txt[:120])))
            # OWNER
            ow = pg.evaluate("""() => {
                const o = (window.v12 && window.v12.owner) || null;
                const r = { o: o ? { no: o.no || '', itemNo: o.itemNo || '', court: o.court || '' } : null, txt: '' };
                try { if (window.v12OpenOwner) { window.v12OpenOwner(); const b = document.getElementById('ow-case'); r.txt = b ? b.innerText : ''; } }
                catch (e) { r.err = String(e).slice(0, 100); }
                try { if (typeof goScreen === 'function') goScreen('search_screen'); } catch (e) {}
                return r; }""")
            o = ow.get("o") or {}
            if not o or o.get("no") != "2023타경113343" or o.get("itemNo") != "":
                out.append(("전체", "OWNER 사건번호·물건번호가 원문과 다름: %s" % (o,)))
            if "113343(" in ow.get("txt", "") or "113343 (" in ow.get("txt", "") or "2023타경113343" not in ow.get("txt", ""):
                out.append(("전체", "OWNER 화면에 사건번호 표시가 틀림: %s" % (ow.get("txt", "")[:100],)))
            if errs:
                out.append(("전체", "(N) 검색·화면 확인 중 브라우저 오류 %d건: %s" % (len(errs), errs[:2])))
            if not out:
                _note(ctx, "(N) 입력 검색 — %s 모두 1줄 히트 · 65030(1) 은 «2025타경65030»·뒷자리 «65030» 으로도 히트 · 거짓 괄호 3종 0건 · 1970 괄호 없음 · OWNER 2023타경113343 괄호 없음"
                      % ", ".join(paren_ids))
        finally:
            try:
                pg.remove_listener("console", on_c)
                pg.remove_listener("pageerror", on_e)
            except Exception:
                pass
    except Exception as e:
        out.append(("전체", "물건번호 (N) 화면 동작을 확인하지 못했습니다: %s" % e))
    return out


def r4p_itemNoRule(ctx):
    """[5] 물건번호 (N) 규칙 2단계 (2026-12-21) — 4페이지 리포트 표본(4p-sample.html).

    IF (사건번호에 대괄호 [N] 표기 / 원문에 없는 (N) 거짓 괄호 / title·본문 표기가 다름) → 차단.
    4p-sample 은 2025타경22180(창원지방법원 통영지원) 합성 표본 — 원문 덤프에 없으므로 괄호 없는 «2025타경22180» 이 정본.
    """
    out = []
    path = os.path.abspath(ctx["path"])
    raw = open(path, encoding="utf-8").read()
    court = "창원지방법원 통영지원"
    hint = {"addr": "경상남도 거제시 양정동 79-5", "appraisal": 320510000}
    toks = []
    for m in re.finditer(r"\d{4}\s*타\s*경\s*\d+\s*(?:\([^)]*\)|\[[^\]]*\])?", raw):
        toks.append(re.sub(r"\s+", "", m.group(0)))
    badt = []
    for t in sorted(set(toks)):
        st, note = _itemno_judge(t, court, hint)
        if st != "ok":
            badt.append("%s→%s%s" % (t, {"missing": "누락", "fake": "거짓 괄호", "bad": "표기 이상"}.get(st, st), note))
    if badt:
        out.append(("전체", "4p-sample 사건번호 표기가 원문 규칙과 다름: %s" % ", ".join(badt[:5])))
    if not toks:
        out.append(("전체", "4p-sample 에서 사건번호를 찾지 못했습니다"))
    # 화면(title · .case-line .no) 확인
    try:
        pg = _get_page(path)
        r = pg.evaluate("""() => ({ title: document.title,
            no: (document.querySelector('.case-line .no') || {}).textContent || '' })""")
        for nm, v in (("title", r.get("title") or ""), (".case-line .no", r.get("no") or "")):
            vv = re.sub(r"\s+", "", str(v))
            if "타경" not in vv:
                out.append(("전체", "4p-sample %s 에 사건번호가 없음: «%s»" % (nm, v)))
                continue
        if "2025타경22180" not in str(r.get("title") or ""):
            out.append(("전체", "4p-sample title 사건번호가 다름: %s" % r.get("title")))
        if re.sub(r"\s+", "", str(r.get("no") or "")) != "2025타경22180":
            out.append(("전체", "4p-sample 본문 첫 사건번호 표시가 다름: «%s» (기대 «2025타경22180»)" % r.get("no")))
    except Exception as e:
        out.append(("전체", "4p-sample 화면 표시를 확인하지 못했습니다: %s" % e))
    if not out:
        _note(ctx, "물건번호 (N) 규칙 — 4p-sample 사건번호 %d곳 모두 «2025타경22180» (원문 대괄호 없는 합성 표본 → 괄호 없음) · 대괄호 [N] 0곳" % len(toks))
    return out


def reg_itemNoRule(ctx):
    """[5] 물건번호 (N) 규칙 2단계 (2026-12-21) — 등기부 요약 표본(registry-sample.html).

    IF (사건번호 대괄호 [N] 표기 / 표본 정본 «2025타경1008(1)» 과 다름 / title·meta·h1 표기가 서로 다름) → 차단.
    이 표본은 원래 지지옥션 원문 표기 «2025타경1008[1]» 으로 적혀 있던 것을 대괄호만 (1) 로 바꾼 것 — 원문 덤프 파일은 없다.
    """
    out = []
    path = os.path.abspath(ctx["path"])
    raw = open(path, encoding="utf-8").read()
    want = "2025타경1008(1)"
    brhits = [re.sub(r"\s+", "", x.group(0)) for x in re.finditer(r"\d{4}\s*타\s*경\s*\d+\s*\[[^\]]*\]", raw)]
    if brhits:
        out.append(("전체", "registry-sample 사건번호 대괄호 [N] 표기 %d곳: %s" % (len(brhits), ", ".join(brhits[:4]))))
    toks = []
    for m in re.finditer(r"\d{4}\s*타\s*경\s*\d+\s*(?:\([^)]*\)|\[[^\]]*\])?", raw):
        toks.append(re.sub(r"\s+", "", m.group(0)))
    bad = [t for t in sorted(set(toks)) if t != want]
    if bad:
        out.append(("전체", "registry-sample 사건번호 표기가 정본 «%s» 과 다름: %s" % (want, ", ".join(bad[:5]))))
    if not toks:
        out.append(("전체", "registry-sample 에서 사건번호를 찾지 못했습니다"))
    try:
        pg = _get_page(path)
        r = pg.evaluate("""() => ({ title: document.title,
            h1: (document.querySelector('h1.title .case') || {}).textContent || '',
            desc: (document.querySelector('meta[name=description]') || {}).content || '' })""")
        for nm, v in (("title", r.get("title")), ("h1", r.get("h1")), ("meta description", r.get("desc"))):
            vv = re.sub(r"\s+", "", str(v or ""))
            if want not in vv:
                out.append(("전체", "registry-sample %s 표시가 «%s» 가 아님: «%s»" % (nm, want, v)))
            if "[" in vv or "]" in vv:
                out.append(("전체", "registry-sample %s 에 대괄호가 남음: «%s»" % (nm, v)))
    except Exception as e:
        out.append(("전체", "registry-sample 화면 표시를 확인하지 못했습니다: %s" % e))
    if not out:
        _note(ctx, "물건번호 (N) 규칙 — registry-sample 사건번호 %d곳 모두 «%s» (원문 표기 [1] → (1)) · 대괄호 [N] 0곳 · title·meta·h1 일치" % (len(toks), want))
    return out

_OWNER_CORP_RE = re.compile(r'(주식회사|유한회사|합자회사|합명회사|㈜|\(주\)|\(유\)|조합|신협|새마을금고|은행|공사|재단|법인|학교|교회|사단|위원회|관리단|농협|수협|축협|산림조합|캐피탈|저축|대부|인베스트|자산|신탁|홀딩스|개발|건설|산업|엔지니어링|테크|코리아)')


def owner_noRealName(ctx):
    """소유자·채무자에 마스킹(|h:) 없는 개인 실명 평문이 남아있는지 검사"""
    bad = []
    for r in ctx["cases"]:
        for idx in (8, 9):
            val = str(r[idx] or "").strip()
            if not val or val == "확인 필요" or "|h:" in val or "○" in val:
                continue
            if _OWNER_CORP_RE.search(val):
                continue
            if re.match(r'^[가-힣]{2,5}(\s*외\s*\d+명?)?$', val):
                bad.append("%s(%s)" % (r[1], val))
    if bad:
        return [("전체", "개인 실명 평문 노출 %d건: %s" % (len(bad), ", ".join(bad[:5])))]
    return []


def owner_noDetailAddr(ctx):
    """주소에 동·호수·층·번지 상세주소가 남아있거나 도로명이 남아있는지 검사"""
    bad = []
    for r in ctx["cases"]:
        addr = str(r[5] or "")
        road = str(r[6] or "")
        if road:
            bad.append("%s(도로명 미삭제)" % r[1])
            continue
        if re.search(r'((?<![가-힣])\d+동|\d+호|\d+층|\d+-\d+)', addr):
            bad.append("%s(%s)" % (r[1], addr))
    if bad:
        return [("전체", "상세주소·동호수 노출 %d건: %s" % (len(bad), ", ".join(bad[:5])))]
    return []


_OWNER_LEGACY_PROV = ("광주광역시 ", "광주 ", "전라남도 ", "전남 ", "전광 ", "전남광주통합특별시 ")
_OWNER_KEEP_GG = ("경기 광주시", "경기도 광주시")


def owner_jeonnamGwangju(ctx):
    """IF (소유자 화면 사건 주소에 «전남광주»로 통일하지 않은 옛 표기(광주·광주광역시·전라남도·전남·전광)가 남음) → 차단.

    2026-12-17 사장님 확정 — 광주 5구와 전남 22개 시·군의 주소는 «전남광주» 하나로 통일한다.
    주소 칸(지번 5번 · 도로명 6번)의 맨 앞머리만 잰다.
    «경기 광주시»·«경기도 광주시»는 경기도 광주라서 그대로 두는 것이 맞으므로 잡지 않는다.
    법원명 «광주지방법원»·지도 좌표(case-geo)·채권자 이름 «광주은행»은 주소 칸이 아니므로 보지 않는다.
    """
    out, ok, keep = [], 0, 0
    for r in ctx["cases"]:
        for idx in (5, 6):
            a = str(r[idx] or "").strip()
            if not a:
                continue
            if a.startswith("전남광주 "):
                ok += 1
                continue
            if a.startswith(_OWNER_KEEP_GG):
                keep += 1
                continue
            if any(a.startswith(p) for p in _OWNER_LEGACY_PROV):
                out.append("%s(«%s»)" % (r[1], a[:24]))
    if out:
        return [("전체", "«전남광주»로 통일하지 않은 옛 주소 표기 %d건: %s"
                 % (len(out), ", ".join(out[:5])))]
    _note(ctx, "«전남광주» 주소 통일 확인 — 전남광주 %d곳 · 경기 광주시 %d곳 그대로 · 옛 표기 0건" % (ok, keep))
    return []


def owner_bid1211(ctx):
    """12-11 낙찰 사건이 DB에 있고 QR URL로 노선도가 실제 열리는지 검사"""
    c1211 = [r for r in ctx["cases"] if r[13] == "2026-12-11"]
    if len(c1211) < 120:
        return [("전체", "12-11 낙찰 건수 부족: %d/120건" % len(c1211))]
    sample = next((r for r in c1211 if r[1] == "2023-542003"), c1211[0])
    court_bub = ctx["courts"][sample[0]][2]
    qs = "court=%s&case=%s&item=%s&code=%s" % (court_bub, sample[1], sample[2], sample[15])
    _get_page(ctx["path"])
    pg = _BROWSER.new_page()
    try:
        pg.goto("file://" + os.path.abspath(ctx["path"]) + "?" + qs, wait_until="load")
        pg.wait_for_timeout(80)
        info = pg.evaluate("""() => ({
            entryHidden: document.getElementById('screen-entry').hidden,
            caseHidden: document.getElementById('screen-case').hidden,
            txt: (document.getElementById('screen-case').innerText || '').slice(0, 600)
        })""")
    finally:
        pg.close()
    if not info["entryHidden"] or info["caseHidden"]:
        return [("전체", "12-11 QR URL로 노선도 열기 실패(조회 화면 뜸)")]
    if "구영란" in info["txt"]:
        return [("전체", "화면 노선도에 실명(구영란) 노출됨")]
    return []


def owner_pre546(ctx):
    """경매개시일 사건이 DB에 있고 QR URL로 1~3역 노선도가 실제 열리는지 검사"""
    cpre = [r for r in ctx["cases"] if (r[13] == "" and (r[12] or 0) == 0)]
    if len(cpre) < 500:
        return [("전체", "경매개시일 건수 부족: %d건" % len(cpre))]
    sample = next((r for r in cpre if r[1] == "2026-308"), cpre[0])
    court_bub = ctx["courts"][sample[0]][2]
    qs = "court=%s&case=%s&item=%s&code=%s" % (court_bub, sample[1], sample[2], sample[15])
    _get_page(ctx["path"])
    pg = _BROWSER.new_page()
    try:
        pg.goto("file://" + os.path.abspath(ctx["path"]) + "?" + qs, wait_until="load")
        pg.wait_for_timeout(80)
        info = pg.evaluate("""() => ({
            entryHidden: document.getElementById('screen-entry').hidden,
            caseHidden: document.getElementById('screen-case').hidden,
            txt: (document.getElementById('screen-case').innerText || '').slice(0, 600)
        })""")
    finally:
        pg.close()
    if not info["entryHidden"] or info["caseHidden"]:
        return [("전체", "경매개시일 QR URL로 노선도 열기 실패")]
    if "null원" in info["txt"] or "NaN" in info["txt"] or "undefined" in info["txt"]:
        return [("전체", "경매개시일 노선도 화면에 null원/NaN/undefined 노출 발견")]
    return []


_OWNER_HOL_FALLBACK = {
    "2026-01-01", "2026-02-16", "2026-02-17", "2026-02-18", "2026-03-01", "2026-03-02", "2026-05-01",
    "2026-05-05", "2026-05-24", "2026-05-25", "2026-06-03", "2026-06-06", "2026-07-17", "2026-08-15",
    "2026-08-17", "2026-09-24", "2026-09-25", "2026-09-26", "2026-10-03", "2026-10-05", "2026-10-09",
    "2026-12-25", "2027-01-01", "2027-02-06", "2027-02-07", "2027-02-08", "2027-02-09", "2027-03-01",
    "2027-05-01", "2027-05-03", "2027-05-05", "2027-05-13", "2027-06-06", "2027-07-17", "2027-07-19",
    "2027-08-15", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16", "2027-10-03", "2027-10-04",
    "2027-10-09", "2027-10-11", "2027-12-25", "2027-12-27",
}


def _owner_is_off(d):
    return d.weekday() >= 5 or d.isoformat() in _OWNER_HOL_FALLBACK


def _owner_back_to_workday(d):
    while _owner_is_off(d):
        d = d - datetime.timedelta(days=1)
    return d


def _owner_forward_to_workday(d):
    while _owner_is_off(d):
        d = d + datetime.timedelta(days=1)
    return d


def owner_soldHoliday(ctx):
    """낙찰 건 4~6번 역이 주말·공휴일을 건너뛰는지(12-17 낙찰 → 6번 역 2027. 01. 04) 실제 화면으로 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    need = [
        ("공휴일 조회 함수 없음(kdHolOf)", "function kdHolOf(d)"),
        ("공휴일 판정 함수 없음(isOff)", "function isOff(d)"),
        ("직전 평일 보정 함수 없음(backToWorkday)", "function backToWorkday(d)"),
        ("다음 평일 보정 함수 없음(forwardToWorkday)", "function forwardToWorkday(d)"),
        ("낙찰 건 조건 없음", "if (CASE.bidPrice > 0 && BASE) {"),
        ("4번 역 직전 평일 보정 없음", "D[4] = backToWorkday(addA(7));"),
        ("5번 역 4번 역 기준 +7일·다음 평일 보정 없음", "D[5] = forwardToWorkday(DateU.addDays(D[4], 7));"),
        ("6번 역 5번 역 기준 +1일·다음 평일 보정 없음", "D[6] = forwardToWorkday(DateU.addDays(D[5], 1));"),
    ]
    miss = [lbl for lbl, s in need if s not in txt]
    if miss:
        return [("노선도", "공휴일 보정: " + ", ".join(miss))]
    try:
        import dm_holidays as H
    except Exception:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import dm_holidays as H
        except Exception:
            H = None
    c1217 = [r for r in ctx["cases"] if r[13] == "2026-12-17" and (r[12] or 0) > 0]
    if not c1217:
        return [("노선도", "12-17 낙찰 사건이 DB에 없어 공휴일 보정을 확인할 수 없음")]
    samples = [c1217[0]]
    c1210 = [r for r in ctx["cases"] if r[13] == "2026-12-10" and (r[12] or 0) > 0]
    if c1210:
        samples.append(c1210[0])
    _get_page(ctx["path"])
    out = []
    for r in samples:
        y, m, d = map(int, r[13].split("-"))
        bid = datetime.date(y, m, d)
        if H is not None:
            d1 = H.back_to_workday(bid + datetime.timedelta(days=7))
            d2 = H.forward_to_workday(d1 + datetime.timedelta(days=7))
            d3 = H.forward_to_workday(d2 + datetime.timedelta(days=1))
        else:
            d1 = _owner_back_to_workday(bid + datetime.timedelta(days=7))
            d2 = _owner_forward_to_workday(d1 + datetime.timedelta(days=7))
            d3 = _owner_forward_to_workday(d2 + datetime.timedelta(days=1))
        want = ["%d. %02d. %02d" % (x.year, x.month, x.day) for x in (d1, d2, d3)]
        court_bub = ctx["courts"][r[0]][2]
        qs = "court=%s&case=%s&item=%s&code=%s" % (court_bub, r[1], r[2], r[15])
        pg = _BROWSER.new_page()
        try:
            pg.goto("file://" + os.path.abspath(ctx["path"]) + "?" + qs, wait_until="load")
            pg.wait_for_timeout(80)
            got = pg.evaluate("""() => [4, 5, 6].map(k => {
                const w = document.querySelector('.stn[data-k="' + k + '"] .when');
                return w ? w.textContent.trim() : '';
            })""")
        finally:
            pg.close()
        for i, k in enumerate((4, 5, 6)):
            g = got[i] if i < len(got) else ""
            if g != want[i]:
                out.append(("노선도", "%s 낙찰 %d번 역 날짜가 %s인데 화면에는 %s로 나옴" % (r[13], k, want[i], g or "없음")))
    if not out:
        _note(ctx, "낙찰 건 4~6번 역 공휴일 보정: 12-17 낙찰 4=2026. 12. 24 · 5=2026. 12. 31 · 6=2027. 01. 04 / 12-10 낙찰까지 DM 계산부와 일치")
    return out


def owner_objectionBlink(ctx):
    """4번 역 «(1차 이의신청)»·5번 역 «(2차 이의신청)»이 그 역일 때만 빨갛게 깜빡이는지 실제 화면으로 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    for lbl, s in [
        ("괄호 글씨 틀(obj-paren) 없음", "class=\"obj-paren\""),
        ("(1차 이의신청) 글씨 없음", "'1차 이의신청'"),
        ("(2차 이의신청) 글씨 없음", "'2차 이의신청'"),
        ("빨간 깜빡임 규칙 없음(obj-blink)", ".stn .when-line.obj-blink .when"),
        ("깜빡임 조건 클래스 없음", "s.k === CUR && (s.k === 4 || s.k === 5)) ? ' obj-blink'"),
        ("빨간 글씨 규칙 없음", "color:#FF5A4F"),
    ]:
        if s not in txt:
            miss.append(lbl)
    if miss:
        return [("노선도", "이의신청 괄호 깜빡임: " + ", ".join(miss))]

    probe_js = """() => {
      const out = {};
      for (const k of [4, 5]) {
        const el = document.querySelector('.stn[data-k="' + k + '"]');
        if (!el) { out[k] = null; continue; }
        const wl = el.querySelector('.when-line');
        const when = el.querySelector('.when-line .when');
        const paren = el.querySelector('.when-line .obj-paren');
        const sub = el.querySelector('.sub45');
        const pb = paren ? paren.getBoundingClientRect() : null;
        const wb = when ? when.getBoundingClientRect() : null;
        const sb = sub ? sub.getBoundingClientRect() : null;
        const eb = el.getBoundingClientRect();
        out[k] = {
          blink: !!(wl && wl.classList.contains('obj-blink')),
          paren: paren ? paren.textContent.trim() : '',
          whenAnim: when ? getComputedStyle(when).animationName : '',
          whenColor: when ? getComputedStyle(when).color : '',
          parenAnim: paren ? getComputedStyle(paren).animationName : '',
          parenColor: paren ? getComputedStyle(paren).color : '',
          sameLine: (pb && wb) ? Math.abs((pb.top + pb.height / 2) - (wb.top + wb.height / 2)) <= 4 : false,
          gapSub: (pb && sb) ? +(sb.top - pb.bottom).toFixed(1) : null,
          overRight: pb ? +(pb.right - eb.right).toFixed(1) : null
        };
      }
      out.scrollW = document.documentElement.scrollWidth;
      out.clientW = document.documentElement.clientWidth;
      out.cur = (function () { var e = document.querySelector('.stn.cur'); var v = e ? parseInt(e.getAttribute('data-k'), 10) : NaN; return (v >= 1) ? v : null; })();
      return out;
    }"""

    def _red(c):
        m = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", c or "")
        if not m:
            return False
        r_, g_, b_ = map(int, m.groups())
        return r_ > 180 and g_ < 140 and b_ < 140

    def _cur_of(pg):
        # 현재 역은 페이지 안의 «cur» 표시(지금 단계인 역)에서 읽는다 — 스크립트 안의 CUR 변수는 전역이 아니다.
        try:
            v = pg.evaluate("() => { var e = document.querySelector('.stn.cur'); var v = e ? parseInt(e.getAttribute('data-k'), 10) : NaN; return (v >= 1) ? v : null; }")
            return v if isinstance(v, int) else None
        except Exception:
            return None

    pre = None
    for r in ctx["cases"]:
        if not r[13]:
            pre = r
            break
    out = []
    seen = []
    abs_p = os.path.abspath(ctx["path"])
    _get_page(ctx["path"])

    def _open(r):
        bub = ctx["courts"][r[0]][2]
        qs = "court=%s&case=%s&item=%s" % (bub, r[1], r[2])
        if r[15]:
            qs += "&code=%s" % r[15]
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        pg.goto("file://" + abs_p + "?" + qs, wait_until="load")
        pg.wait_for_timeout(160)
        return pg

    # 표본 고르기 — «4번 역·5번 역»은 날짜가 넘어가면 바뀐다.
    #   (2026-12-24에는 12-17 낙찰이 4번 역·12-10 낙찰이 5번 역이었으나, 12-25 0시를 넘기자 12-10 낙찰은 6번 역이 됐다.
    #    날짜를 박아 두면 매일 0시마다 이 검사가 거짓으로 막힌다.)
    #   그래서 오늘 날짜로 페이지가 스스로 계산하는 현재 역(cur 표시)을 화면에서 직접 읽어, 4번 역·5번 역에
    #   걸리는 낙찰 사건을 오늘의 DB에서 고른다.
    samples = []
    seen_dates = set()
    want_cur = {4: None, 5: None}
    pool = []
    for r in sorted(ctx["cases"], key=lambda r: (r[13] or ""), reverse=True):
        if r[13] and (r[12] or 0) > 0 and r[13] not in seen_dates:
            seen_dates.add(r[13])
            pool.append(r)
            if len(pool) >= 14:
                break
    if not pool:
        return [("노선도", "낙찰 사건이 DB에 없어 이의신청 괄호 깜빡임을 확인할 수 없음")]
    for r in pool:
        if want_cur[4] is not None and want_cur[5] is not None:
            break
        try:
            pg0 = _open(r)
            try:
                c0 = _cur_of(pg0)
            finally:
                pg0.close()
        except Exception:
            c0 = None
        if c0 in (4, 5) and want_cur[c0] is None:
            want_cur[c0] = r
    for c in (4, 5):
        if want_cur[c] is not None:
            samples.append(("%s 낙찰(%d번 역)" % (want_cur[c][13], c), want_cur[c], c))
        else:
            _note(ctx, "이의신청 괄호 깜빡임: 오늘 %d번 역에 걸리는 낙찰 사건이 DB에 없어 %d번 역 깜빡임은 못 봄" % (c, c))
    if pre is not None:
        samples.append(("경매개시(4·5번 역 아님)", pre, 0))
    if not samples:
        return [("노선도", "표본 사건이 없어 이의신청 괄호 깜빡임을 확인할 수 없음")]
    for name, r, cur_k in samples:
        bub = ctx["courts"][r[0]][2]
        qs = "court=%s&case=%s&item=%s" % (bub, r[1], r[2])
        if r[15]:
            qs += "&code=%s" % r[15]
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        try:
            pg.goto("file://" + abs_p + "?" + qs, wait_until="load")
            pg.wait_for_timeout(160)
            for w in (1400, 390):
                pg.set_viewport_size({"width": w, "height": 1000})
                pg.wait_for_timeout(60)
                got = pg.evaluate(probe_js)
                if got.get("scrollW", 0) > got.get("clientW", 0):
                    out.append(("노선도", "%s %dpx에서 가로 넘침" % (name, w)))
                if cur_k and got.get("cur") is not None and got["cur"] != cur_k:
                    out.append(("노선도", "%s %dpx 페이지가 계산한 현재 역(%s)이 기대(%d)와 다름" % (name, w, got["cur"], cur_k)))
                for k in (4, 5):
                    g = got.get(str(k))
                    if not g:
                        out.append(("노선도", "%s %dpx에서 %d번 역 없음" % (name, w, k)))
                        continue
                    want_paren = "(1차 이의신청)" if k == 4 else "(2차 이의신청)"
                    if g["paren"] != want_paren:
                        out.append(("노선도", "%s %dpx %d번 역 괄호 글씨가 «%s»인데 화면에는 «%s»" % (name, w, k, want_paren, g["paren"] or "없음")))
                    want_blink = (k == cur_k)
                    if g["blink"] != want_blink:
                        out.append(("노선도", "%s %dpx %d번 역 깜빡임=%s (기대=%s)" % (name, w, k, g["blink"], want_blink)))
                    anims = (g["whenAnim"], g["parenAnim"])
                    if want_blink:
                        if "blink" not in anims[0] or "blink" not in anims[1]:
                            out.append(("노선도", "%s %dpx %d번 역 날짜·괄호에 깜빡임 애니메이션 없음(%s, %s)" % (name, w, k, anims[0], anims[1])))
                        if not _red(g["whenColor"]) or not _red(g["parenColor"]):
                            out.append(("노선도", "%s %dpx %d번 역이 빨간 글씨가 아님(%s, %s)" % (name, w, k, g["whenColor"], g["parenColor"])))
                    else:
                        if "blink" in anims[0] or "blink" in anims[1]:
                            out.append(("노선도", "%s %dpx %d번 역이 해당 역이 아닌데도 깜빡임(%s, %s)" % (name, w, k, anims[0], anims[1])))
                        if k != cur_k and (k == 4 and g["blink"] or k == 5 and g["blink"]):
                            out.append(("노선도", "%s %dpx %d번 역 깜빡임이 남음" % (name, w, k)))
                    if not g["sameLine"]:
                        out.append(("노선도", "%s %dpx %d번 역 괄호 글씨가 날짜와 한 줄이 아님" % (name, w, k)))
                    if g["gapSub"] is not None and g["gapSub"] < -0.5:
                        out.append(("노선도", "%s %dpx %d번 역 괄호 글씨가 아래 글씨와 겹침(%.1fpx)" % (name, w, k, g["gapSub"])))
                    if g["overRight"] is not None and g["overRight"] > 0.5:
                        out.append(("노선도", "%s %dpx %d번 역 괄호 글씨가 역 칸을 넘침(%.1fpx)" % (name, w, k, g["overRight"])))
                if w == 1400 and cur_k in (4, 5):
                    seen.append("%s 깜빡임 %d번 역「%s」" % (name, cur_k, got[str(cur_k)]["paren"]))
        finally:
            pg.close()
    if not out:
        _note(ctx, "이의신청 괄호 깜빡임: " + " · ".join(seen) + " · 경매개시(1번 역)는 4·5번 역 깜빡임 없음 · 1400·390px 겹침·넘침 0")
    return out


def owner_zipLookup(ctx):
    """해시 마스킹된 상태에서 우편번호+실명 입력 조회가 동작하고 틀린 이름은 막히는지 검사"""
    _get_page(ctx["path"])
    pg = _BROWSER.new_page()
    try:
        pg.goto("file://" + os.path.abspath(ctx["path"]), wait_until="load")
        pg.wait_for_timeout(80)
        pg.click("#q-alt")
        pg.fill("#q-case", "2023타경542003")
        pg.fill("#q-code", "21510 홍길동")
        pg.click("#q-go")
        pg.wait_for_timeout(40)
        wrong_ok = not pg.evaluate("() => document.getElementById('screen-case').hidden")
        if wrong_ok:
            return [("전체", "틀린 성명(홍길동)으로 조회가 열려버림")]
        pg.fill("#q-code", "21510 구영란")
        pg.click("#q-go")
        pg.wait_for_timeout(60)
        right_ok = not pg.evaluate("() => document.getElementById('screen-case').hidden")
        if not right_ok:
            return [("전체", "우편번호+실명(21510 구영란) 해시 조회 실패")]
    finally:
        pg.close()
    return []


def owner_bidFields(ctx):
    """11-25 이후 낙찰 건의 최저매각가와 건물·토지면적 누락이 없는지 검사"""
    area = ctx.get("area") or {}
    no_min, no_area = [], []
    for r in ctx["cases"]:
        dt = r[13] or ""
        if dt < "2026-11-25":
            continue
        if r[11] is None or r[11] == 0:
            no_min.append(r[1])
        if (f"{r[1]}|{r[2]}" not in area) and (r[1] not in area):
            no_area.append(r[1])
    if no_min or no_area:
        ex = ", ".join((no_min + no_area)[:5])
        return [("전체", "11-25 이후 낙찰 건 누락: 최저매각가 %d건, 면적 %d건 (예: %s)" % (len(no_min), len(no_area), ex))]
    return []


def owner_preGreen(ctx):
    """경매개시일(낙찰 전) 사건은 1~5번 역에서도 회생·파산 공을 주는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    if "function isPreCase()" not in txt or "['red', 'orange', 'green']" not in txt:
        return [("전체", "개시일 사건 1~5번 역 회생·파산 공 미제공")]
    return []


def owner_preNoPlan2(ctx):
    """경매개시 건일 때 2번 역(배당요구종기)에 (예상)·(예정) 표기가 붙지 않는지 검사"""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page(viewport={"width": 1280, "height": 900})
    pg.goto("file://" + abs_p + "?case=2026-102239", wait_until="load")
    pg.wait_for_timeout(90)
    txt = pg.evaluate("""() => { const s2 = document.querySelector('.stn[data-k="2"]'); return s2 ? s2.innerText : ''; }""")
    pg.close()
    if "(예정)" in txt or "(예상)" in txt:
        return [("2번 역", "경매개시 건 배당요구종기 옆에 (예상)/(예정)이 남아 있음")]
    return []


def owner_printPop(ctx):
    """인쇄할 때 5초 안내 창·개인정보 안내문 창을 숨기는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    m = re.search(r"@media print\{([^}]*)\}", txt)
    if not m:
        return [("전체", "인쇄용 숨김 규칙(@media print) 없음")]
    rule = m.group(1)
    miss = [n for n in (".pvb-bg", ".pvn-bg") if n not in rule]
    if miss:
        return [("전체", "인쇄할 때 숨기지 않는 창: " + ", ".join(miss))]
    return []


def owner_deliveryName(ctx):
    """인도명령 칸 이름이 «인도명령사건»이 아니라 «인도명령 신청»인지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    if "인도명령사건" in txt:
        return [("기본정보", "«인도명령사건» 표기가 남아 있음")]
    if "인도명령 신청" not in txt:
        return [("기본정보", "«인도명령 신청» 이름을 찾지 못함")]
    return []


def owner_srcSplit(ctx):
    """자주 묻는 질문 출처를 회생법원·경매법원·생활법률로 나눴는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    for k in ("rehab", "court", "living"):
        if "'%s'" % k not in txt and '"%s"' % k not in txt:
            miss.append(k)
    if "SRC_LABEL" not in txt:
        miss.append("SRC_LABEL")
    if miss:
        return [("Ⅴ 자주 묻는 질문", "출처 구분 빠짐: " + ", ".join(miss))]
    ok = {"pickle", "boss", "rehab", "court", "living"}
    _i0 = txt.find("QA = [")
    _i1 = txt.find("var QA_PAGE")
    _seg = txt[_i0:_i1] if (_i0 >= 0 and _i1 > _i0) else ""
    used = set(re.findall(r"src:\s*['\"]([a-z]+)['\"]", _seg))
    if not used:
        _faqjs = os.path.join(os.path.dirname(os.path.abspath(ctx["path"])), "faq-data.js")
        if os.path.exists(_faqjs):
            used = set(re.findall(r'"src":\s*"([a-z]+)"', open(_faqjs, encoding="utf-8").read()))
    bad = used - ok
    if bad:
        return [("Ⅴ 자주 묻는 질문", "모르는 출처 값: " + ", ".join(sorted(bad)))]
    return []


def owner_expectLabel(ctx):
    """노선도·기본정보의 «(예정)»을 «(예상)»으로 통일했는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    if re.search(r'class="plan">\(예정\)', txt):
        miss.append("역 이름에 (예정) 남음")
    if "class=\"plan\">(예상)" not in txt and 'class="plan">(예상)' not in txt:
        miss.append("역 이름 (예상) 표기 없음")
    if "D[5] >= TODAY" not in txt:
        miss.append("매각결정확정 (예상) 조건 없음")
    if miss:
        return [("노선도·기본정보", "(예상) 표기: " + ", ".join(miss))]
    return []


def owner_mapBotPad(ctx):
    """노선도 남색 박스 아래 여백이 위 여백과 균형을 이루게 줄었는지 검사"""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page(viewport={"width": 1280, "height": 900})
    pg.goto("file://" + abs_p + "?case=2026-102239", wait_until="load")
    pg.wait_for_timeout(90)
    gap = pg.evaluate("""() => {
      const card = document.querySelector('.map-card');
      const dot13 = document.querySelector('.stn[data-k="13"] .dot');
      if (!card || !dot13) return null;
      return card.getBoundingClientRect().bottom - dot13.getBoundingClientRect().bottom;
    }""")
    pg.close()
    if gap is None or gap > 30:
        return [("노선도", f"남색 박스 아래 여백이 너무 큼 ({gap}px > 30px)")]
    return []


def owner_preCourtKey(ctx):
    """다른 법원과 사건번호가 겹치는 사건은 경매개시일 기본정보도 법원 열쇠로 갈려 있는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    bad = []
    for m in re.finditer(r'PRE\[\s*CASE\.rawCaseNo\s*\]', txt):
        line = txt.count("\n", 0, m.start()) + 1
        bad.append("코드 %d행이 법원 열쇠 없이 경매개시일 기본정보를 사건번호로만 읽음" % line)
    if "function preInfoFor(" not in txt:
        bad.append("법원 열쇠 조회 함수(preInfoFor)가 없음")
    else:
        i = txt.index("function preInfoFor(")
        body = txt[i:i + 800]
        if "hasOwnProperty" not in body or "courtBubCd" not in body:
            bad.append("preInfoFor에 법원 열쇠 우선 확인(hasOwnProperty·courtBubCd)이 없음")
        elif "preInfoFor()" not in txt[i + 20:]:
            bad.append("preInfoFor를 화면에서 쓰는 곳이 없음")
    pre = {}
    dates = {}
    for name in ("case-pre", "case-dates"):
        m = re.search(r'<script id="%s" type="application/json">([\s\S]*?)</script>' % name, txt)
        if not m:
            bad.append("%s 표가 없음" % name)
            continue
        try:
            if name == "case-pre":
                pre.update(json.loads(m.group(1)))
            else:
                dates.update(json.loads(m.group(1)))
        except Exception:
            bad.append("%s 표를 읽지 못함" % name)
    rows = {}
    for r in ctx["cases"]:
        bub = ctx["courts"][r[0]][2]
        rows.setdefault(r[1], {}).setdefault(bub, []).append(r)
    groups = sorted(k for k, v in rows.items() if len(v) > 1 and k in pre)
    if not groups:
        bad.append("다른 법원과 겹치는 사건번호 그룹을 찾지 못함")
    for no in groups:
        for bub, rs in sorted(rows[no].items()):
            key = bub + "|" + no
            if key not in pre:
                bad.append("%s %s 법원 열쇠 없음" % (no, bub))
                continue
            v = pre[key]
            sold = any((r[12] or 0) > 0 for r in rs)
            if v is None:
                if not sold and key not in dates:
                    bad.append("%s %s 경매개시 건인데 법원별 개시일이 없어 다른 법원 날짜로 보임" % (no, bub))
                continue
            if sold:
                bad.append("%s %s 낙찰 건인데 경매개시일 값이 붙음" % (no, bub))
                continue
            start = (dates.get(key) or {}).get("s") or (dates.get(no) or {}).get("s")
            if not start:
                bad.append("%s %s 법원별 개시일이 없어 대조 불가" % (no, bub))
            elif v.get("o") != start:
                bad.append("%s %s 경매개시일 %s ≠ 법원별 개시일 %s" % (no, bub, v.get("o"), start))
    if bad:
        head = "; ".join(bad[:6])
        more = "" if len(bad) <= 6 else " …외 %d건" % (len(bad) - 6)
        return [("전체", "다른 법원 같은 사건번호 — %s%s" % (head, more))]
    return []


# ── 경매개시(낙찰 전) 「Ⅰ. 물건기본 정보」 — 2026-12-18 사장님 지시 ──────────────
#  · 12월 14일 확정 그림대로 4줄만: ① 소재지 ② 경매개시일·배당요구종기일 ③ 경매종류·지분 여부 ④ 채권자·청구금액
#  · case-dates에 개시일이 있는 사건은 case-pre에도 경매종류·지분·채권자·청구금액이 다 차 있어야 한다
PRE_NO_CRED_DATE = "2026-12-10"      # 이 날 원자료(지지옥션 콘솔 수집분)에 «채권자» 칸이 없어 빈 것이 맞다
PRE_NO_CRED_CASE = {"2026-101589"}   # 11-25 원자료에도 채권자가 없던 1건
PRE_NO_CLAIM = {                     # 원자료 청구액이 0 또는 «-» 라서 채울 값이 없는 사건
    "2026-10986", "2026-55337", "2026-509558", "2026-180", "2026-1158", "2026-8111",
}


def _pre_tables(txt):
    out = []
    for name in ("case-pre", "case-dates"):
        m = re.search(r'<script id="%s" type="application/json">([\s\S]*?)</script>' % name, txt)
        try:
            out.append(json.loads(m.group(1)) if m else {})
        except Exception:
            out.append({})
    return out


def _known(v):
    return v not in (None, "", "확인 필요")


def owner_preHasDetail(ctx):
    """개시일 사건마다 case-pre에 경매종류·지분·채권자·청구금액이 다 차 있는지 검사 (누락·빈칸이면 차단)"""
    txt = open(ctx["path"], encoding="utf-8").read()
    pre, dates = _pre_tables(txt)
    if not pre:
        return [("Ⅰ 물건기본 정보", "case-pre 표가 없음")]
    if not dates:
        return [("Ⅰ 물건기본 정보", "case-dates 표가 없음")]
    bad, no_date, no_cred, no_claim = [], [], 0, 0
    for r in ctx["cases"]:
        if not (r[13] == "" and (r[12] or 0) == 0):
            continue
        bub = ctx["courts"][r[0]][2]
        key = bub + "|" + r[1]
        d = dates.get(key) or dates.get(r[1]) or {}
        if not d.get("s"):
            no_date.append(r[1])
        v = pre.get(key, pre.get(r[1]))
        miss = [k for k in ("o", "d", "t", "sh", "cr") if not _known((v or {}).get(k))]
        if not ((v or {}).get("cl") or 0):
            miss.append("cl")
        real = []
        for k in miss:
            if k == "cr" and ((v or {}).get("o") == PRE_NO_CRED_DATE or r[1] in PRE_NO_CRED_CASE):
                no_cred += 1
            elif k == "cl" and r[1] in PRE_NO_CLAIM:
                no_claim += 1
            else:
                real.append(k)
        if real:
            bad.append("%s %s %s" % (ctx["courts"][r[0]][1], r[1], "/".join(real)))
    if bad or no_date:
        head = "; ".join((bad + ["%s 개시일 없음" % x for x in no_date])[:6])
        more = "" if len(bad) + len(no_date) <= 6 else " …외 %d건" % (len(bad) + len(no_date) - 6)
        return [("Ⅰ 물건기본 정보", "개시 건 상세 누락 %d건 — %s%s" % (len(bad) + len(no_date), head, more))]
    return []


def owner_preNoExtraRows(ctx):
    """개시일 사건 화면에 «확인 중»·«미결정 중»·«매각기일»·중복 «청구금액» 줄이 보이지 않는지 검사"""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page(viewport={"width": 1280, "height": 1000})
    try:
        pg.goto("file://" + abs_p + "?case=2026-55780", wait_until="load")
        pg.wait_for_timeout(140)
        info = pg.evaluate("""() => {
          const vis = el => { if (!el) return false; const s = getComputedStyle(el);
            return s.display !== 'none' && s.visibility !== 'hidden' && el.getClientRects().length > 0; };
          const pin = document.getElementById('info-pin');
          const rows = [1, 2, 3, 4].map(k => vis(document.querySelector('[data-pin="' + k + '"]')));
          const t = pin ? pin.innerText : '';
          return {rows: rows, txt: t, cnt: (t.match(/청구금액/g) || []).length};
        }""")
    finally:
        pg.close()
    bad = []
    if not info["rows"][0]:
        bad.append("소재지 줄이 안 보임")
    if info["rows"][1]:
        bad.append("건물면적·토지면적(«확인 중») 줄이 남아 있음")
    if info["rows"][2]:
        bad.append("최초매각가·최저매각가(«미결정 중») 줄이 남아 있음")
    if info["rows"][3]:
        bad.append("«매각기일»·중복 «청구금액» 줄이 남아 있음")
    for w in ("확인 중", "미결정 중", "매각기일"):
        if w in info["txt"]:
            bad.append("«%s»가 화면에 보임" % w)
    if info["cnt"] != 1:
        bad.append("«청구금액»이 %d번 보임(1번이어야 함)" % info["cnt"])
    for w in ("경매개시일", "배당요구종기일", "경매종류", "지분 여부", "채권자"):
        if w not in info["txt"]:
            bad.append("«%s» 줄이 없음" % w)
    if bad:
        return [("Ⅰ 물건기본 정보", "개시 화면 4줄 복원 안 됨 — " + "; ".join(bad))]
    return []


def owner_preNoDebtorChk(ctx):
    """경매개시(낙찰 전) 건 제목 줄에 «채무자 확인 필요»가 보이면 차단 — 낙찰 건은 그대로 둔다 (2026-12-18)"""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    cnt = {}
    for r in ctx["cases"]:
        k = (r[0], r[1])
        cnt[k] = cnt.get(k, 0) + 1
    one = lambda r: cnt.get((r[0], r[1]), 0) == 1
    pre = [r for r in ctx["cases"] if r[13] == "" and (r[12] or 0) == 0 and one(r)]
    sold = [r for r in ctx["cases"] if r[13] and str(r[9] or "").strip() == "확인 필요" and one(r)]
    if not pre:
        return [("제목 줄", "경매개시 건이 한 건도 없어 확인할 수 없음")]
    picks = pre[:5] + pre[-2:]
    js = "() => { var e = document.getElementById('case-line'); return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; }"
    bad = []
    pg = _BROWSER.new_page(viewport={"width": 1280, "height": 900})
    try:
        for r in picks:
            bub = ctx["courts"][r[0]][2]
            pg.goto("file://" + abs_p + "?court=%s&case=%s" % (bub, r[1]), wait_until="load")
            pg.wait_for_timeout(50)
            t = pg.evaluate(js)
            if "채무자" in t:
                bad.append("%s %s «…%s»" % (ctx["courts"][r[0]][1], r[1], t[-30:]))
            elif "소유자" not in t:
                bad.append("%s %s 제목 줄이 비어 있음" % (ctx["courts"][r[0]][1], r[1]))
        if sold:
            r = sold[0]
            pg.goto("file://" + abs_p + "?court=%s&case=%s" % (ctx["courts"][r[0]][2], r[1]), wait_until="load")
            pg.wait_for_timeout(50)
            if "채무자" not in pg.evaluate(js):
                bad.append("낙찰 건 %s 제목 줄에서 «채무자»가 사라짐(낙찰 건은 그대로 두어야 함)" % r[1])
    finally:
        pg.close()
    if bad:
        return [("제목 줄", "개시 건 제목 줄 «채무자 확인 필요» 노출 %d곳 — %s" % (len(bad), "; ".join(bad[:4])))]
    return []


_PRE_SURNAME = set("김이박최정강조윤장임한오서신권황안송류전홍고문양손배백허유남심노하곽성차주우구민진나지엄채원천방공현함변염여추도석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예경봉사부가복태목형계피두감빈동온호범좌팽승간상시갈")
_PRE_BIZ_RE = re.compile(r'(주식회사|유한회사|합자회사|㈜|\(주\)|조합|신협|금고|은행|공사|재단|법인|학교|교회|사단|위원회|관리단|농협|수협|축협|캐피탈|저축|대부|인베스트|자산|신탁|홀딩스|개발|건설|산업|엔지니어링|테크|코리아|유동화|보험|카드|증권|기금|공단|마트|상사|물산|기업|전문|뱅크|파트너스|인터내셔널|웰푸드|시장|스페이스|플러스|아스콘|레미콘|공원|피에프브이|푸드|통상|종합|상회|센터|클럽|호텔|리조트|건재|철강|시멘트|중공업|전자|통신|소프트|시스템|솔루션|주유소|가스|에너지|전력|수산|축산|원예|청과|농산|유통|물류|운수|택시|버스|여객|화물)')


def owner_preNoRealName(ctx):
    """경매개시 case-pre «채권자» 칸에 개인 실명이 가려지지 않고 남았는지 검사 (성 1글자 + 나머지 ○) — 2026-12-18"""
    txt = open(ctx["path"], encoding="utf-8").read()
    pre, _dates = _pre_tables(txt)
    if not pre:
        return [("채권자", "case-pre 표가 없음")]
    bad = []
    for key, v in pre.items():
        if not isinstance(v, dict):
            continue
        cr = str(v.get("cr") or "")
        if not cr or "○" in cr:
            continue
        why = ""
        if re.match(r'^[가-힣]{2,4}\d$', cr) and not _PRE_BIZ_RE.search(cr):
            why = "이름 뒤에 숫자가 붙은 실명"
        elif "관재인" in cr:
            why = "파산관재인 이름이 그대로"
        elif re.fullmatch(r'[가-힣]{2,3}', cr) and cr[0] in _PRE_SURNAME and not _PRE_BIZ_RE.search(cr):
            why = "성씨로 시작하는 개인 이름"
        if why:
            bad.append("%s(«%s» %s)" % (key, cr, why))
    if bad:
        return [("채권자", "개시 건 채권자 실명 미가림 %d곳 — %s" % (len(bad), ", ".join(bad[:5])))]
    return []


_DM_PRE_COUNT_RE = re.compile(r'경매개시일\s*(\d+)일치\s*(\d+)건\s*\(([^)]*)\)')


def _pre_sync_read_dm():
    """로컬 downloads 의 경매개시일 DM 원본(PRE_RAW)을 읽는다. 없으면 (None, None).
    GitHub Actions 처럼 원본이 없는 곳에서는 부르지 않고 meta 로만 대조한다."""
    cands = [f for f in glob.glob(os.path.join(_ROOT, "downloads", "DM발송_경매개시일용_*.html"))
             if "백업" not in os.path.basename(f)]
    for f in sorted(cands, key=lambda p: os.path.getmtime(p), reverse=True):
        try:
            s = open(f, encoding="utf-8").read()
        except Exception:
            continue
        i = s.find("var PRE_RAW = ")
        if i < 0:
            continue
        try:
            arr, _ = json.JSONDecoder().raw_decode(s, s.index("[", i))
        except Exception:
            continue
        if isinstance(arr, list) and arr:
            return f, arr
    return None, None


def _ownerMetaDate(t, own_mmdd):
    """meta(case-db.source)의 날짜 토큰 하나를 YYYY-MM-DD 로 푼다 (R1, 261228).
    · 연도가 있으면 그대로.
    · 없으면(예 01-04) case-pre 실제 날짜(own) 중 같은 MM-DD 의 연도를 쓴다.
      같은 MM-DD 가 여럿이면 2026 에 가까운(작은) 연도 하나만 결정론적으로 고른다.
    · own 에서 못 찾으면 예전처럼 «2026-» 를 붙인다."""
    if re.match(r"^\d{4}-\d{2}-\d{2}$", t):
        return t
    cands = own_mmdd.get(t) or []
    if cands:
        return min(cands, key=lambda d: (abs(int(d[:4]) - 2026), d))
    return "2026-" + t


def owner_preSyncWithDm(ctx):
    """IF (경매개시일 우편물(DM)에 들어간 날짜·건수가 owner-sample.html case-pre 색인에 빠짐) → 차단.

    원자료(DM발송_경매개시일용_…html PRE_RAW)의 개시결정일(open) 날짜별 건수와 사건이
    owner-sample.html 의 case-pre 에 하나도 빠짐없이 들어 있는지 잰다.
    · 로컬: downloads 의 DM 원본 PRE_RAW 와 날짜별 건수·사건 집합을 그대로 대조
    · GitHub Actions 처럼 원본 파일이 없는 곳: owner-sample.html 자체 meta(case-db.source)의
      «경매개시일 N일치 M건(날짜…)» 와 case-pre 의 날짜·건수를 대조 (DM_URL_PASSWORD 없이도 안전)
    """
    txt = open(ctx["path"], encoding="utf-8").read()
    pre, _dates = _pre_tables(txt)
    if not pre:
        return [("전체", "case-pre 표가 없음")]
    own, own_raw = {}, {}
    no_date = []
    for r in ctx["cases"]:
        if not (r[13] == "" and (r[12] or 0) == 0):
            continue
        bub = ctx["courts"][r[0]][2]
        no = r[1]
        ck = bub + "|" + no
        v = pre[ck] if ck in pre else pre.get(no)
        o = str(v.get("o") or "") if isinstance(v, dict) else ""
        if not o:
            no_date.append("%s %s" % (ctx["courts"][r[0]][1], no))
            continue
        own.setdefault(o, set()).add((bub, no, str(r[2])))
        own_raw[o] = own_raw.get(o, 0) + 1
    total_own = sum(own_raw.values())
    out = []
    if no_date:
        out.append(("전체", "개시 건 case-pre 날짜 없음 %d건 — %s" % (len(no_date), ", ".join(no_date[:5]))))

    # ① owner-sample 자체 meta(case-db.source) 와 case-pre 날짜·건수 대조
    meta = str((ctx.get("db") or {}).get("source") or "")
    m = _DM_PRE_COUNT_RE.search(meta)
    if not m:
        out.append(("meta", "경매개시일 날짜·건수 meta(case-db.source)가 없거나 형식이 다름"))
    else:
        mdays, mtotal, mdate_txt = int(m.group(1)), int(m.group(2)), m.group(3)
        mtokens = [t.strip() for t in mdate_txt.replace("·", " ").split() if t.strip()]
        # R1(261228): 연도 없는 토큰(예 01-04)은 case-pre 실제 날짜(own)에서 같은 MM-DD 의 연도를 빌린다.
        #   같은 MM-DD 가 여럿이면 2026 에 가까운(작은) 연도 하나를 결정론적으로 고르고, 못 찾으면 예전처럼 2026- 로 떨어뜨린다.
        own_mmdd = {}
        for _d in own:
            if re.match(r"^\d{4}-\d{2}-\d{2}$", _d):
                own_mmdd.setdefault(_d[5:], []).append(_d)
        mdates = set(_ownerMetaDate(t, own_mmdd) for t in mtokens)
        if len(mtokens) != mdays or len(mdates) != mdays:
            out.append(("meta", "meta 날짜 개수 불일치 — %d일치라는데 날짜 %d개" % (mdays, len(mdates))))
        if mtotal != total_own:
            out.append(("meta", "meta 건수 %d건 ≠ case-pre 개시 건수 %d건" % (mtotal, total_own)))
        miss_d = sorted(mdates - set(own))
        extra_d = sorted(set(own) - mdates)
        if miss_d:
            out.append(("meta", "meta 에는 있으나 case-pre 에 없는 날짜: %s" % ", ".join(miss_d)))
        if extra_d:
            out.append(("meta", "case-pre 에는 있으나 meta 에 없는 날짜: %s" % ", ".join(extra_d)))

    # ② DM 원본과 날짜별 건수·사건 집합 대조 (로컬에 원본이 있을 때)
    dmfile, arr = _pre_sync_read_dm()
    if arr:
        dm = {}
        for x in arr:
            d = str(x.get("open") or "").replace(".", "-")
            key = (str(x.get("courtCode") or ""), str(x.get("caseNo") or ""), str(x.get("item") or 1))
            dm.setdefault(d, set()).add(key)
        dm_total = sum(len(v) for v in dm.values())
        diff = []
        for d in sorted(set(dm) | set(own)):
            a, b = dm.get(d, set()), own.get(d, set())
            lack = a - b
            if lack:
                ex = ", ".join("%s %s" % (k[0], k[1]) for k in sorted(lack)[:3])
                diff.append("%s %d건 빠짐(예: %s)" % (d, len(lack), ex))
            elif len(b) > len(a):
                diff.append("%s case-pre에 %d건 더 있음(DM %d건)" % (d, len(b) - len(a), len(a)))
        if dm_total != total_own and not diff:
            diff.append("전체 DM %d건 ≠ case-pre %d건" % (dm_total, total_own))
        if diff:
            out.append(("전체", "DM 개시 날짜·건수가 case-pre 와 어긋남 — " + "; ".join(diff[:5])))
        if not out:
            _note(ctx, "경매개시일 DM 대조 — DM 원본 %d건(%d일치) = case-pre %d건(%d일치) · 날짜별 %s"
                  % (dm_total, len(dm), total_own, len(own),
                     " · ".join("%s %d" % (d[5:], len(own[d])) for d in sorted(own))))
        return out

    # 원본이 없는 곳(GitHub Actions) — 자체 meta 대조만 하고 어떻게 확인했는지 밝힌다
    if not out:
        _note(ctx, "경매개시일 DM 원본 없음 — owner-sample 자체 meta(case-db.source)와 case-pre 대조 통과: "
                   "%d일치 %d건(%s)"
              % (len(own), total_own, " · ".join("%s %d" % (d[5:], len(own[d])) for d in sorted(own))))
    return out


_KF_MEASURE_JS = r"""async (sel) => {
  const el = document.querySelector(sel);
  if (!el) return {err: '버튼 없음'};
  const de = document.documentElement;
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const snap = () => {
    const r = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    return {top: Math.round(r.top * 10) / 10, left: Math.round(r.left * 10) / 10, right: Math.round(r.right * 10) / 10,
            w: Math.round(r.width * 10) / 10, h: Math.round(r.height * 10) / 10, oh: el.offsetHeight,
            pos: cs.position, trans: cs.transitionProperty || '', dur: cs.transitionDuration || '',
            radius: cs.borderRadius || '', dir: cs.flexDirection || '', sy: Math.round(window.scrollY)};
  };
  const max = Math.max(0, de.scrollHeight - window.innerHeight);
  const out = {max: max, innerH: window.innerHeight, innerW: window.innerWidth, docSW: de.scrollWidth, docCW: de.clientWidth};
  window.scrollTo(0, 0); window.dispatchEvent(new Event('scroll')); await wait(240); out.top = snap();
  window.scrollTo(0, Math.round(max / 2)); window.dispatchEvent(new Event('scroll')); await wait(240); out.mid = snap();
  window.scrollTo(0, max); window.dispatchEvent(new Event('scroll')); await wait(240); out.end = snap();
  window.scrollTo(0, 0); window.dispatchEvent(new Event('scroll')); await wait(240); out.back = snap();
  return out;
}"""


def _kf_static_probs(txt, kind):
    out = []
    if kind == "owner":
        m = re.search(r'(?:^|\n)\.kakao-float\s*\{([^}]*)\}', txt)
        mm = re.search(r'@media\s*\(max-width:\s*1099px\)\s*\{\s*\.kakao-float\s*\{([^}]*)\}', txt)
        nm = "카카오톡 버튼(.kakao-float)"
        jsok = ("kb.style.top =" in txt) and ("qa-search-wrap" in txt) and ("classList.toggle('kf-hide'" in txt)
        jsmsg = "스크롤 때 카카오톡 버튼 top 을 바꾸는 코드·검색창 겹침 숨김(kf-hide) 연결이 없습니다"
    else:
        m = re.search(r'#v16-root\s+\.v16-kfloat\s*\{([^}]*)\}', txt)
        mm = re.search(r'@media\s*\(max-width:\s*1099px\)\s*\{[^{}]*?#v16-root\s+\.v16-kfloat\s*\{([^}]*)\}', txt)
        nm = "카카오톡 버튼(#v16-kfloat)"
        jsok = ("function placeKfloat16()" in txt) and ("el.style.top =" in txt) and (txt.count("placeKfloat16") >= 3)
        jsmsg = "스크롤 때 카카오톡 버튼 top 을 바꾸는 코드(placeKfloat16)가 없습니다"
    if not m:
        return [("전체", "%s 기본 규칙을 찾을 수 없음" % nm)]
    base = m.group(1)
    if "position:fixed" not in base.replace(" ", "") and "position: fixed" not in base:
        out.append(("전체", "%s 기본 규칙이 position:fixed 가 아닙니다" % nm))
    if "bottom" in base:
        out.append(("전체", "%s 에 바닥 고정(bottom)이 다시 들어갔습니다" % nm))
    if not re.search(r'transition\s*:[^;]*\btop\b', base):
        out.append(("전체", "%s 이동이 부드럽지 않습니다(top transition 없음)" % nm))
    if not mm:
        out.append(("전체", "%s 휴대폰·태블릿@media (max-width:1099px) 규칙이 없습니다" % nm))
    else:
        mob = mm.group(1)
        if "bottom" in mob:
            out.append(("전체", "%s 휴대폰·태블릿 규칙에 바닥 고정(bottom:14px)이 다시 들어갔습니다" % nm))
        if "top:auto" in mob.replace(" ", "") or "top: auto" in mob:
            out.append(("전체", "%s 휴대폰·태블릿 규칙에 top:auto 고정이 다시 들어갔습니다" % nm))
    if not jsok:
        out.append(("전체", jsmsg))
    return out


def _kf_probs(tag, m, pill=False):
    out = []
    if not m or m.get("err"):
        return [(tag, "카카오톡 버튼을 재지 못했습니다: %s" % ((m or {}).get("err") or "값 없음"))]
    a, mid, e, back = m.get("top") or {}, m.get("mid") or {}, m.get("end") or {}, m.get("back") or {}
    ih = float(m.get("innerH") or 0)
    if m.get("max", 0) < 200:
        out.append((tag, "스크롤할 내용이 너무 짧아 이동을 확인하지 못했습니다(최대 스크롤 %spx)" % m.get("max")))
    if m.get("docSW", 0) > m.get("docCW", 0) + 1:
        out.append((tag, "화면에서 가로로 넘칩니다(문서 %s > 창 %s)" % (m.get("docSW"), m.get("docCW"))))
    for k, nm in (("top", "처음"), ("mid", "중간"), ("end", "바닥"), ("back", "되돌림")):
        s = m.get(k) or {}
        if s.get("pos") != "fixed":
            out.append((tag, "%s 위치일 때 카카오톡 버튼이 position: fixed 가 아닙니다(%s)" % (nm, s.get("pos"))))
    t0 = float(a.get("top", 0))
    if not (100 <= t0 <= 130):
        out.append((tag, "처음(맨 위) 카카오톡 버튼 top 이 110~120px 범위가 아닙니다(%spx)" % a.get("top")))
    eo = float(e.get("oh") or e.get("h") or 0)
    want_end = ih - eo - 20
    if abs(float(e.get("top", 0)) - want_end) > 4:
        out.append((tag, "바닥까지 내리면 카카오톡 버튼이 아래(창 높이 - 버튼 높이 - 20px = %.1fpx)에 오지 않습니다(%spx)" % (want_end, e.get("top"))))
    tm = float(mid.get("top", 0))
    te = float(e.get("top", 0))
    if tm <= t0 + 30:
        out.append((tag, "스크롤 중간에서 카카오톡 버튼이 아래로 이동하지 않았습니다(처음 %s → 중간 %s)" % (a.get("top"), mid.get("top"))))
    want_mid = (t0 + te) / 2
    if abs(tm - want_mid) > 15:
        out.append((tag, "스크롤 중간의 카카오톡 버튼 top 이 진행률에 맞지 않습니다(중간 %s · 기대 %.1f)" % (mid.get("top"), want_mid)))
    if te <= tm + 30:
        out.append((tag, "바닥에서 카카오톡 버튼이 더 아래로 이동하지 않았습니다(중간 %s → 바닥 %s)" % (mid.get("top"), e.get("top"))))
    if abs(float(back.get("top", 0)) - t0) > 2:
        out.append((tag, "맨 위로 되돌리면 카카오톡 버튼이 처음 자리로 돌아오지 않습니다(처음 %s → 되돌림 %s)" % (a.get("top"), back.get("top"))))
    if abs(float(e.get("left", 0)) - float(a.get("left", 0))) > 1 or abs(float(mid.get("left", 0)) - float(a.get("left", 0))) > 1:
        out.append((tag, "스크롤할 때 카카오톡 버튼이 좌우로 움직입니다(처음 %s · 중간 %s · 바닥 %s)" % (a.get("left"), mid.get("left"), e.get("left"))))
    if m.get("innerW") and float(e.get("right", 0)) > float(m.get("innerW")) + 1:
        out.append((tag, "카카오톡 버튼이 화면 오른쪽 밖으로 넘칩니다(오른쪽 %s > 창 %s)" % (e.get("right"), m.get("innerW"))))
    if "top" not in (a.get("trans") or "") or not any(x.strip() not in ("0s", "0ms", "") for x in (a.get("dur") or "").split(",")):
        out.append((tag, "카카오톡 버튼 이동이 부드럽지 않습니다(top transition 없음: %s · %s)" % (a.get("trans"), a.get("dur"))))
    if pill:
        if float(a.get("h", 0)) > 54 or float(a.get("w", 0)) > 200:
            out.append((tag, "휴대폰·태블릿에서 카카오톡 버튼이 작은 알약 크기를 넘습니다(%.1f×%.1fpx)" % (float(a.get("w", 0)), float(a.get("h", 0)))))
        if a.get("dir") != "row":
            out.append((tag, "휴대폰·태블릿에서 카카오톡 버튼이 가로 알약 모양이 아닙니다(%s)" % a.get("dir")))
    return out


def _kf_note(ctx, label, tag, m):
    if not m or m.get("err"):
        return
    a, mid, e, back = m.get("top") or {}, m.get("mid") or {}, m.get("end") or {}, m.get("back") or {}
    _note(ctx, "%s 카카오톡 버튼 스크롤 이동(%s): top %s → 중간 %s → 바닥 %s → 되돌림 %s · 창높이 %s · 버튼높이 %s · 최대 스크롤 %s · 가로 %s/%s"
          % (label, tag, a.get("top"), mid.get("top"), e.get("top"), back.get("top"), m.get("innerH"), a.get("h"), m.get("max"), m.get("docSW"), m.get("docCW")))


def owner_kakaoScroll(ctx):
    """소유자 화면 카카오톡 버튼이 PC·태블릿·휴대폰에서 스크롤 진행률에 따라 위→아래로 부드럽게 이동하는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    out = _kf_static_probs(txt, "owner")
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        _get_page(path)
    except Exception as e:
        return out + [("전체", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    for tag, w, h, pill in (("PC 1400", 1400, 900, False), ("태블릿·폴드 800", 800, 1000, True), ("모바일 390", 390, 844, True)):
        pg = None
        try:
            pg = _BROWSER.new_page(viewport={"width": w, "height": h}, is_mobile=pill, has_touch=pill)
            errs = []
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(100)
            op = pg.evaluate("""() => { var r = RECS.find(function (x) { return x.code && x.code.length > 2; }); if (!r) r = RECS[0]; if (!r) return 'none'; openCase(r); return r.case_no; }""")
            if op == "none":
                out.append((tag, "소유자 화면에서 사건을 열지 못했습니다(사례 없음)"))
                continue
            pg.wait_for_timeout(60)
            m = pg.evaluate(_KF_MEASURE_JS, "#kakao-float")
            out.extend(_kf_probs(tag, m, pill=pill))
            _kf_note(ctx, "소유자 화면", tag, m)
            pg.emulate_media(media="print")
            pd = pg.evaluate("() => { const e = document.getElementById('kakao-float'); return e ? getComputedStyle(e).display : null; }")
            pg.emulate_media(media="screen")
            if pd != "none":
                out.append((tag, "@media print 인쇄에서 카카오톡 버튼이 숨겨지지 않았습니다(display %s)" % pd))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
        except Exception as e:
            out.append((tag, "소유자 화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
        finally:
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
    return out


def search_kakaoScroll(ctx):
    """권리분석 3페이지 카카오톡 버튼이 PC·태블릿·휴대폰에서 스크롤 진행률에 따라 위→아래로 부드럽게 이동하는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    out = _kf_static_probs(txt, "search")
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        _get_page(path)
    except Exception as e:
        return out + [("전체", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    for tag, w, h, pill in (("PC 1400", 1400, 900, False), ("태블릿·폴드 800", 800, 1000, True), ("모바일 390", 390, 844, True)):
        pg = None
        try:
            pg = _BROWSER.new_page(viewport={"width": w, "height": h}, is_mobile=pill, has_touch=pill)
            errs = []
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(220)
            op = pg.evaluate(_LED_OPEN_JS)
            if op != "ok":
                out.append((tag, "2025타경22180 화면을 열지 못했습니다(%s)" % op))
                continue
            pg.wait_for_timeout(120)
            m = pg.evaluate(_KF_MEASURE_JS, "#v16-kfloat")
            out.extend(_kf_probs(tag, m, pill=pill))
            _kf_note(ctx, "권리분석 화면", tag, m)
            pg.emulate_media(media="print")
            pd = pg.evaluate("() => { const e = document.getElementById('v16-kfloat'); return e ? getComputedStyle(e).display : null; }")
            pg.emulate_media(media="screen")
            if pd != "none":
                out.append((tag, "@media print 인쇄에서 «카카오톡 상담하기» 버튼이 숨겨지지 않았습니다(display %s)" % pd))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
        except Exception as e:
            out.append((tag, "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
        finally:
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
    return out


_KF_DF_OWNER_OPEN_JS = """() => {
  try {
    var r = RECS.find(function (x) { return x.code && x.code.length > 2; });
    if (!r) r = RECS[0];
    if (!r) return 'none';
    openCase(r);
    return r.case_no;
  } catch (e) { return 'err:' + String(e).slice(0, 120); }
}"""

_KF_DF_RECT_JS = """(sel) => {
  var e = document.querySelector(sel);
  if (!e) return null;
  var r = e.getBoundingClientRect();
  var cs = getComputedStyle(e);
  return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height,
    vis: e.getClientRects().length > 0, disp: cs.display, cls: String(e.className || ''),
    pe: cs.pointerEvents};
}"""

_KF_DF_STATE_JS = """() => {
  try { return JSON.parse(localStorage.getItem('pkh_kakao_float_v1') || 'null'); } catch (e) { return 'err'; }
}"""

_KF_DF_TXT_JS = """(sel) => {
  var e = document.querySelector(sel + ' .kf-tx');
  if (!e) return null;
  var c = getComputedStyle(e);
  var r = e.getBoundingClientRect();
  return {disp: c.display, w: r.width, h: r.height};
}"""

_KF_DF_PRINT_JS = """(a) => {
  var f = function (e) { if (!e) return null; return {d: getComputedStyle(e).display, n: e.getClientRects().length, w: e.getBoundingClientRect().width}; };
  return {e: f(document.querySelector(a[0])), m: f(document.querySelector(a[1]))};
}"""


def _kf_df_static_probs(txt, kind):
    """카카오톡 버튼 드래그 이동·접기(펼치기) 구현의 정적 확인 — 권리분석·소유자 두 화면."""
    out = []
    flat = txt.replace(" ", "")
    if kind == "owner":
        nm = "카카오톡 버튼(.kakao-float)"
        need = {
            "접기 단추(.kf-min)와 이름(kakao-float-min)": ('class="kf-min" id="kakao-float-min"' in txt),
            "접힘 규칙(.kakao-float.kf-collapsed)": (".kakao-float.kf-collapsed" in txt),
            "드래그 중 규칙(.kakao-float.kf-drag)": (".kakao-float.kf-drag" in txt),
            "접기 단추 규칙(.kf-min)": (".kakao-float .kf-min" in txt),
        }
    else:
        nm = "카카오톡 버튼(#v16-kfloat)"
        need = {
            "접기 단추(.kf-min)와 이름(v16-kfloat-min)": ('class="kf-min no-print" id="v16-kfloat-min"' in txt),
            "접힘 규칙(.v16-kfloat.kf-collapsed)": (".v16-kfloat.kf-collapsed" in txt),
            "드래그 중 규칙(.v16-kfloat.kf-drag)": (".v16-kfloat.kf-drag" in txt),
            "접기 단추 규칙(.kf-min)": (".v16-kfloat .kf-min" in txt),
        }
    need.update({
        "접힘 때 글씨 숨김(.kf-collapsed .kf-tx)": ("kf-collapsed .kf-tx" in txt),
        "접기·펼치기 이름(aria-label·aria-expanded)": (('aria-label="카카오톡 버튼 접기"' in txt) and ("aria-expanded" in txt)),
        "저장소 키(pkh_kakao_float_v1)와 읽기·쓰기": (("pkh_kakao_float_v1" in txt) and ("localStorage.getItem" in txt) and ("localStorage.setItem" in txt)),
        "포인터 끌기(pointerdown·pointermove·pointerup)": all(x in txt for x in ("pointerdown", "pointermove", "pointerup")),
        "포인터 붙잡기(setPointerCapture)": ("setPointerCapture" in txt),
        "이동 거리 임계값(6px)": ("Math.sqrt(dx*dx+dy*dy)<6" in flat),
        "터치에서 끌기(touch-action:none)": ("touch-action:none" in flat),
        "글자 선택 막기(user-select:none)": ("user-select:none" in flat),
        "링크 기본 끌기 막기(draggable=false)": ('draggable="false"' in txt),
        "링크 기본 동작 막기(dragstart)": ("dragstart" in txt),
        "클릭 오작동 막기(preventDefault)": ("preventDefault" in txt),
    })
    for k, ok in need.items():
        if not ok:
            out.append(("전체", "%s 드래그·접기 구현이 빠졌습니다 — %s" % (nm, k)))
    return out


def _kf_df_check(ctx, kind):
    """카카오톡 버튼 — 드래그 이동·접기(펼치기)·상태 유지·클릭(권리분석 3페이지는 1차 AI 상담창, 소유자 화면은 카카오 상담 창)을 PC·모바일에서 실측."""
    txt = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    out = _kf_df_static_probs(txt, kind)
    label = "권리분석 화면" if kind == "search" else "소유자 화면"
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    sel = "#v16-kfloat" if kind == "search" else "#kakao-float"
    msel = "#v16-kfloat-min" if kind == "search" else "#kakao-float-min"
    kakao_open_url = "https://open.kakao.com/o/sQNhLb4h"   # 2026-12-29: 팝업 최종 주소를 이 값과 정확히 대조
    try:
        _get_page(path)
    except Exception as e:
        return out + [("전체", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    for tag, w, h, mob in (("PC 1400", 1400, 900, False), ("모바일 390", 390, 844, True)):
        pg = None
        try:
            pg = _BROWSER.new_page(viewport={"width": w, "height": h}, is_mobile=mob, has_touch=mob)
            errs = []
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
            # 2026-12-29: 팝업 새 탭은 페이지 라우트(pg.route)에 걸리지 않는다 — 문맥(context) 라우트로
            #   open.kakao.com 요청을 가로채 외부 카카오 서버 응답에 기대지 않게 한다(팝업 URL 검증은 그대로).
            pg.context.route("https://open.kakao.com/**", lambda route: route.fulfill(status=200, content_type="text/html", body="<html><body>ok</body></html>"))

            def bad(msg):
                out.append((tag, "[%s] %s" % (label, msg)))

            def rect(s):
                return pg.evaluate(_KF_DF_RECT_JS, s)

            def state():
                return pg.evaluate(_KF_DF_STATE_JS)

            def close_extra():
                extra = pg.context.pages[1:]
                for p in extra:
                    try:
                        p.close()
                    except Exception:
                        pass
                return len(extra)

            def modal_open():
                return pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }")

            def close_modal():
                pg.evaluate("() => { try { if (window.v16 && window.v16.acClose) window.v16.acClose(); } catch (e) { } }")

            def wait_popup_url(pop):
                # 팝업 새 탭의 최종 주소 — 문맥 라우트가 응답을 채워 URL 이 정해질 때까지 기다린다.
                try:
                    pop.wait_for_url(lambda u: u.split("?")[0].split("#")[0] == kakao_open_url, timeout=2500)
                except Exception:
                    pass
                try:
                    return pop.url
                except Exception:
                    return None

            def popup_is_target(u):
                return bool(u) and u.split("?")[0].split("#")[0] == kakao_open_url

            def open_screen(reload=False):
                if reload:
                    pg.reload(wait_until="load")
                    pg.wait_for_timeout(360)
                else:
                    pg.goto(url, wait_until="load")
                    pg.wait_for_timeout(400)
                if kind == "search":
                    op = pg.evaluate(_LED_OPEN_JS)
                else:
                    op = pg.evaluate(_KF_DF_OWNER_OPEN_JS)
                    pg.wait_for_timeout(140)
                    try:
                        if pg.evaluate("() => { var b = document.getElementById('pv-brief'); return !!b && !b.hidden; }"):
                            pg.click("#pv-brief-ok", timeout=2500)
                    except Exception:
                        pass
                pg.wait_for_timeout(250)
                return op

            op = open_screen(False)
            if op in (None, "none", "case_not_found") or str(op).startswith("err"):
                bad("사건 화면을 열지 못했습니다(%s)" % op)
                continue
            r0 = rect(sel)
            m0 = rect(msel)
            if not r0 or not r0["vis"]:
                bad("처음에 카카오톡 버튼이 보이지 않습니다")
                continue
            if not (100 <= r0["t"] <= 130):
                bad("처음 카카오톡 버튼 top 이 110~120px 범위가 아닙니다(%.1fpx)" % r0["t"])
            if not m0 or not m0["vis"] or m0["w"] < 14 or m0["h"] < 14:
                bad("접기 단추(−)가 버튼 모서리에 보이지 않습니다(%s)" % (m0,))
                continue
            if m0["w"] > 34 or m0["h"] > 34:
                bad("접기 단추가 너무 큽니다(%.1fx%.1fpx · 34px 이하 기대)" % (m0["w"], m0["h"]))
            if m0 and (m0["l"] < -0.5 or m0["t"] < -0.5 or m0["r"] > w + 0.5 or m0["b"] > h + 0.5):
                bad("접기 단추가 화면 밖으로 벗어납니다(%s)" % (m0,))
            if state() is not None:
                bad("처음 열었는데 저장소에 이전 위치·접기 상태가 남아 있습니다(%s)" % (state(),))

            cx = r0["l"] + r0["w"] * 0.55
            cy = r0["t"] + r0["h"] * 0.62
            pop_url = None
            if kind == "search":
                pg.mouse.move(cx, cy)
                pg.mouse.down()
                pg.mouse.move(cx + 3, cy + 2, steps=2)
                pg.mouse.up()
                pg.wait_for_timeout(120)
                if not modal_open():
                    bad("작은 흔들림(3px)은 클릭으로 봐야 하는데 «AI · 카톡 상담» 상담창(1차 AI 상담창)이 열리지 않았습니다")
                if close_extra():
                    bad("«AI · 카톡 상담» 버튼을 누르자 카카오톡 새 창이 바로 열렸습니다(1차 AI 상담창이 열려야 함)")
                close_modal()
                pg.wait_for_timeout(60)
            else:
                try:
                    with pg.context.expect_page(timeout=2500) as pi:
                        pg.mouse.move(cx, cy)
                        pg.mouse.down()
                        pg.mouse.move(cx + 3, cy + 2, steps=2)
                        pg.mouse.up()
                    pop = pi.value
                    pop_url = wait_popup_url(pop)
                    pop.close()
                except Exception:
                    pop_url = None
                    close_extra()
                pg.wait_for_timeout(70)
                if not popup_is_target(pop_url):
                    bad("작은 흔들림(3px)은 클릭으로 봐야 하는데 카카오 상담 창이 열리지 않았습니다(주소 %s · 기대 %s)" % (pop_url or "없음", kakao_open_url))
            r1 = rect(sel)
            if state() is not None:
                bad("작은 흔들림(3px)에 위치가 저장되었습니다(임계값 6px 밖)")
            if r1 and (abs(r1["l"] - r0["l"]) > 1 or abs(r1["t"] - r0["t"]) > 1):
                bad("작은 흔들림(3px)에 버튼이 움직였습니다(%.1f,%.1f → %.1f,%.1f)" % (r0["l"], r0["t"], r1["l"], r1["t"]))

            dx, dy = -120, 60
            pg.mouse.move(cx, cy)
            pg.mouse.down()
            pg.mouse.move(cx + dx, cy + dy, steps=8)
            pg.mouse.up()
            pg.wait_for_timeout(110)
            if close_extra():
                bad("드래그로 놓았을 때 카카오 상담 창이 함께 열렸습니다(오작동)")
            if kind == "search" and modal_open():
                bad("드래그로 놓았을 때 «AI · 카톡 상담» 상담창이 함께 열렸습니다(오작동)")
                close_modal()
            rd = rect(sel)
            st = state()
            if abs((rd["l"] - r0["l"]) - dx) > 4 or abs((rd["t"] - r0["t"]) - dy) > 4:
                bad("마우스로 끌어 옮긴 거리만큼 버튼이 이동하지 않았습니다(끌기 %d,%d · 실제 %.1f,%.1f → %.1f,%.1f)" % (dx, dy, r0["l"], r0["t"], rd["l"], rd["t"]))
            if not isinstance(st, dict) or st.get("moved") != 1:
                bad("드래그한 위치가 저장소(localStorage)에 저장되지 않았습니다(%s)" % (st,))
            elif abs(float(st.get("x") or 0) - rd["l"]) > 1.5 or abs(float(st.get("y") or 0) - rd["t"]) > 1.5:
                bad("저장소의 위치(%s,%s)가 실제 버튼 자리(%.1f,%.1f)와 다릅니다" % (st.get("x"), st.get("y"), rd["l"], rd["t"]))

            pg.evaluate("() => { window.scrollTo(0, document.documentElement.scrollHeight); window.dispatchEvent(new Event('scroll')); }")
            pg.wait_for_timeout(140)
            rsc = rect(sel)
            if abs(rsc["t"] - rd["t"]) > 1.5 or abs(rsc["l"] - rd["l"]) > 1.5:
                bad("위치를 옮긴 뒤 스크롤하니 고객이 정한 자리를 벗어났습니다(%.1f,%.1f → %.1f,%.1f)" % (rd["l"], rd["t"], rsc["l"], rsc["t"]))
            pg.evaluate("() => { window.scrollTo(0, 0); window.dispatchEvent(new Event('scroll')); }")
            pg.wait_for_timeout(110)

            rc = rect(sel)
            ccx = rc["l"] + rc["w"] * 0.55
            ccy = rc["t"] + rc["h"] * 0.62
            pg.mouse.move(ccx, ccy)
            pg.mouse.down()
            pg.mouse.move(w + 400, h + 400, steps=8)
            pg.mouse.up()
            pg.wait_for_timeout(110)
            close_extra()
            if kind == "search" and modal_open():
                bad("오른쪽 아래로 끌 때 «AI · 카톡 상담» 상담창이 함께 열렸습니다(오작동)")
                close_modal()
            rbr = rect(sel)
            if rbr["r"] > w + 0.6 or rbr["b"] > h + 0.6 or rbr["l"] < 0 or rbr["t"] < 0:
                bad("오른쪽 아래로 아무리 끌어도 화면 밖으로 나갔습니다(오른쪽 %.1f>%d · 아래 %.1f>%d)" % (rbr["r"], w, rbr["b"], h))
            if rbr["r"] < w - 2 or rbr["b"] < h - 2:
                bad("오른쪽 아래 끝까지 끌면 화면 경계에 붙어야 하는데 덜 갔습니다(오른쪽 %.1f · 아래 %.1f · 창 %dx%d)" % (rbr["r"], rbr["b"], w, h))

            gcx = rbr["l"] + rbr["w"] * 0.55
            gcy = rbr["t"] + rbr["h"] * 0.62
            pg.mouse.move(gcx, gcy)
            pg.mouse.down()
            pg.mouse.move(-300, -300, steps=8)
            pg.mouse.up()
            pg.wait_for_timeout(110)
            close_extra()
            if kind == "search" and modal_open():
                bad("왼쪽 위로 끌 때 «AI · 카톡 상담» 상담창이 함께 열렸습니다(오작동)")
                close_modal()
            rtl = rect(sel)
            mtl = rect(msel)
            if rtl["l"] < 0 or rtl["t"] < 0:
                bad("왼쪽 위로 아무리 끌어도 화면 밖으로 나갔습니다(왼쪽 %.1f · 위 %.1f)" % (rtl["l"], rtl["t"]))
            if rtl["l"] > 12 or rtl["t"] > 12:
                bad("왼쪽 위 끝까지 끌면 화면 경계에 붙어야 하는데 덜 갔습니다(왼쪽 %.1f · 위 %.1f)" % (rtl["l"], rtl["t"]))
            if mtl and (mtl["l"] < -0.5 or mtl["t"] < -0.5):
                bad("왼쪽 위 구석에 두면 접기 단추가 화면 밖으로 잘립니다(단추 왼쪽 %.1f · 위 %.1f)" % (mtl["l"], mtl["t"]))
            st2 = state()
            if isinstance(st2, dict) and (abs(float(st2.get("x") or 0) - rtl["l"]) > 1.5 or abs(float(st2.get("y") or 0) - rtl["t"]) > 1.5):
                bad("화면 경계에 맞춘 자리가 저장소와 다릅니다(%s,%s vs %.1f,%.1f)" % (st2.get("x"), st2.get("y"), rtl["l"], rtl["t"]))

            open_screen(True)
            rr = rect(sel)
            if not rr or abs(rr["l"] - rtl["l"]) > 2 or abs(rr["t"] - rtl["t"]) > 2:
                bad("새로고침 뒤에 저장한 위치로 돌아오지 않았습니다(저장 %.1f,%.1f → 새로고침 %.1f,%.1f)" % (rtl["l"], rtl["t"], rr["l"] if rr else -1, rr["t"] if rr else -1))

            m1 = rect(msel)
            pg.mouse.click(m1["l"] + m1["w"] / 2, m1["t"] + m1["h"] / 2)
            pg.wait_for_timeout(140)
            if close_extra():
                bad("접기 단추를 눌렀을 때 카카오 상담 창이 함께 열렸습니다(오작동)")
            rcol = rect(sel)
            mcol = rect(msel)
            stc = state()
            if "kf-collapsed" not in rcol["cls"]:
                bad("접기 단추(−)를 눌러도 작게 접히지 않았습니다(분류 %s)" % rcol["cls"])
            if not (rcol["w"] <= 45 and rcol["h"] <= 45):
                bad("접힌 버튼이 작은 아이콘 크기가 아닙니다(%.1fx%.1fpx · 45px 이하 기대)" % (rcol["w"], rcol["h"]))
            if not (rcol["w"] >= 28 and rcol["h"] >= 28):
                bad("접힌 버튼이 너무 작아 눌러 펼치기 어렵습니다(%.1fx%.1fpx)" % (rcol["w"], rcol["h"]))
            tx = pg.evaluate(_KF_DF_TXT_JS, sel)
            if tx and tx["disp"] != "none" and tx["w"] > 1:
                bad("접힌 상태에서도 «카카오톡 상담하기» 글씨가 보입니다(%.1fx%.1fpx)" % (tx["w"], tx["h"]))
            if not isinstance(stc, dict) or not stc.get("coll"):
                bad("접힌 상태가 저장소에 저장되지 않았습니다(%s)" % (stc,))
            if not mcol or not mcol["vis"] or mcol["w"] < 14:
                bad("접힌 뒤 다시 펼칠 손잡이(접기 단추)가 사라졌습니다")
            elif mcol["l"] < -0.5 or mcol["t"] < -0.5 or mcol["r"] > w + 0.5 or mcol["b"] > h + 0.5:
                bad("접힌 뒤 다시 펼칠 손잡이가 화면 밖으로 나갔습니다(%.1f,%.1f)" % (mcol["l"], mcol["t"]))

            open_screen(True)
            rrc = rect(sel)
            if "kf-collapsed" not in rrc["cls"] or rrc["w"] > 45:
                bad("새로고침 뒤에 접힌 상태가 풀렸습니다(분류 %s · %.1fx%.1fpx)" % (rrc["cls"], rrc["w"], rrc["h"]))
            mrc = rect(msel)
            pg.mouse.click(mrc["l"] + mrc["w"] / 2, mrc["t"] + mrc["h"] / 2)
            pg.wait_for_timeout(140)
            if close_extra():
                bad("다시 펼치기를 눌렀을 때 카카오 상담 창이 함께 열렸습니다(오작동)")
            rex = rect(sel)
            ste = state()
            if "kf-collapsed" in rex["cls"] or rex["w"] < r0["w"] - 1 or rex["h"] < r0["h"] - 1:
                bad("접힌 손잡이를 다시 눌러도 펼쳐지지 않았습니다(%.1fx%.1fpx · 처음 %.1fx%.1fpx)" % (rex["w"], rex["h"], r0["w"], r0["h"]))
            tx2 = pg.evaluate(_KF_DF_TXT_JS, sel)
            if tx2 and (tx2["disp"] == "none" or tx2["w"] < 1):
                bad("다시 펼친 뒤에도 «카카오톡 상담하기» 글씨가 보이지 않습니다")
            if isinstance(ste, dict) and ste.get("coll"):
                bad("다시 펼친 상태가 저장소에 반영되지 않았습니다(%s)" % (ste,))

            if kind == "search":
                pg.mouse.click(rex["l"] + rex["w"] * 0.55, rex["t"] + rex["h"] * 0.62)
                pg.wait_for_timeout(120)
                if not modal_open():
                    bad("드래그·접기 뒤에도 버튼을 누르면 «AI · 카톡 상담» 상담창이 열려야 하는데 열리지 않았습니다")
                if close_extra():
                    bad("드래그·접기 뒤 버튼을 누르자 카카오톡 새 창이 바로 열렸습니다(1차 AI 상담창이 열려야 함)")
                kh = pg.evaluate("() => { var a = document.getElementById('v16-ac-kakao'); return a ? {href: a.getAttribute('href') || '', target: a.getAttribute('target') || ''} : null; }")
                if not kh or "open.kakao.com" not in kh.get("href") or kh.get("target") != "_blank":
                    bad("상담창의 카카오톡 버튼이 카카오 오픈채팅 새 창으로 연결되지 않았습니다(%s)" % (kh,))
                close_modal()
                pg.wait_for_timeout(60)
            else:
                pop_url2 = None
                try:
                    with pg.context.expect_page(timeout=2500) as pi2:
                        pg.mouse.click(rex["l"] + rex["w"] * 0.55, rex["t"] + rex["h"] * 0.62)
                    p2 = pi2.value
                    pop_url2 = wait_popup_url(p2)
                    p2.close()
                except Exception:
                    pop_url2 = None
                    close_extra()
                if not popup_is_target(pop_url2):
                    bad("드래그·접기 뒤에도 버튼을 누르면 카카오 상담 창이 열려야 하는데 열리지 않았습니다(주소 %s · 기대 %s)" % (pop_url2 or "없음", kakao_open_url))
                pg.wait_for_timeout(70)

            pg.emulate_media(media="print")
            pd = pg.evaluate(_KF_DF_PRINT_JS, [sel, msel])
            pg.emulate_media(media="screen")
            pe, pm = pd.get("e") or {}, pd.get("m") or {}
            if pe.get("d") != "none" and pe.get("n"):
                bad("@media print 인쇄에서 카카오톡 버튼이 숨겨지지 않았습니다(display %s)" % pe.get("d"))
            if pm.get("d") != "none" and pm.get("n"):
                bad("@media print 인쇄에서 접기 단추가 숨겨지지 않았습니다(display %s)" % pm.get("d"))

            sw = pg.evaluate("() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]")
            if sw[0] > sw[1] + 1:
                bad("화면에서 가로로 넘칩니다(문서 %s > 창 %s)" % (sw[0], sw[1]))
            if errs:
                bad("브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:100]))
            _note(ctx, "카톡 드래그·접기(%s %s): 처음 top %.0f·단추 %.0fx%.0fpx · 끌기 %.0f,%.0f→%.0f,%.0f · 경계 오른쪽 %.0f·아래 %.0f / 왼쪽 %.0f·위 %.0f · 접힘 %.0fx%.0fpx · 펼침 %.0fx%.0fpx · 새로고침 유지 · 클릭 열림 · 인쇄 숨김 · 콘솔 오류 %d건 · 가로 %s/%s"
                  % (label, tag, r0["t"], m0["w"] if m0 else 0, m0["h"] if m0 else 0,
                     r0["l"], r0["t"], rd["l"], rd["t"], rbr["r"], rbr["b"], rtl["l"], rtl["t"],
                     rcol["w"], rcol["h"], rex["w"], rex["h"], len(errs), sw[0], sw[1]))
        except Exception as e:
            out.append((tag, "[%s] 드래그·접기를 재지 못했습니다: %s" % (label, str(e).splitlines()[0][:160])))
        finally:
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
    return out


def owner_kakaoDragFold(ctx):
    """소유자 화면 카카오톡 버튼 — 드래그 이동·접기(펼치기)·저장 유지·클릭 상담 열기를 PC·모바일에서 실측."""
    return _kf_df_check(ctx, "owner")


def search_kakaoDragFold(ctx):
    """권리분석 3페이지 «AI · 카톡 상담» 버튼 — 드래그 이동·접기(펼치기)·저장 유지·클릭 시 1차 AI 상담창 열기(새 창 아님)를 PC·모바일에서 실측."""
    return _kf_df_check(ctx, "search")



_RESULT3P272_OPEN_JS = """(cid) => {
  try {
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return 'case_not_found';
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_RESULT3P272_READ_JS = r"""() => {
  var B = function (e) { var r = e.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; };
  var inter = function (a, b) { return !(a.r <= b.l + 0.5 || b.r <= a.l + 0.5 || a.b <= b.t + 0.5 || b.b <= a.t + 0.5); };
  var ST = function (e) { if (!e) return null; var c = getComputedStyle(e); return {ff: c.fontFamily, fs: c.fontSize, fw: c.fontWeight, col: c.color, lh: c.lineHeight, td: c.textShadow}; };
  var hdr = document.querySelector('#v16-tbl-pin .v16-hdr');
  var lineRects = function (el) {
    var lines = [];
    var walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    var n, rg = document.createRange(), rs = [];
    while ((n = walk.nextNode())) { if (!String(n.nodeValue || '').trim()) continue; rg.selectNodeContents(n); rs = rs.concat(Array.prototype.slice.call(rg.getClientRects())); }
    rs.sort(function (a, b) { return a.top - b.top || a.left - b.left; });
    rs.forEach(function (r) { var last = lines[lines.length - 1]; if (last && Math.abs(last.t - r.top) < 6) { last.l = Math.min(last.l, r.left); last.r = Math.max(last.r, r.right); last.b = Math.max(last.b, r.bottom); } else { lines.push({l: r.left, r: r.right, t: r.top, b: r.bottom}); } });
    return lines;
  };
  var items = Array.prototype.slice.call(document.querySelectorAll('#v16-zone .v16-item')).map(function (it) {
    var h = it.querySelector('.v16-item-h');
    var cn = it.querySelector('.v16-cn'), tt = it.querySelector('.v16-tt'), gv = it.querySelector('.v16-gv'), ch = it.querySelector('.v16-chev');
    var lines = lineRects(tt);
    var last = lines.length ? lines[lines.length - 1] : B(tt);
    var q = {id: it.id, g: it.getAttribute('data-g'),
      item: B(it), head: B(h), cn: B(cn), tt: B(tt), gv: B(gv), ch: B(ch), ttLines: lines.length, ttLast: last,
      blItem: parseFloat(getComputedStyle(it).borderLeftWidth) || 0,
      blHead: parseFloat(getComputedStyle(h).borderLeftWidth) || 0,
      blKids: Array.prototype.map.call(h.children, function (e) { return parseFloat(getComputedStyle(e).borderLeftWidth) || 0; }),
      footN: it.querySelectorAll('.v16-foot, .v16-cta, .vk-cta-btn').length,
      kakaoN: (String(it.textContent || '').match(/카카오톡/g) || []).length,
      warnN: (String(it.textContent || '').match(/항목입니다/g) || []).length,
      open: it.classList.contains('open'), flat: it.classList.contains('v16-flat'),
      sw: it.scrollWidth, cw: it.clientWidth
    };
    q.overTTGV = lines.some(function (L) { return inter(L, q.gv); });
    q.overTTCH = lines.some(function (L) { return inter(L, q.ch); });
    q.overGVCH = inter(q.gv, q.ch);
    q.gvGap = q.gv.l - last.r; q.chGap = q.ch.l - q.gv.r;
    q.sameRow = Math.abs((q.gv.t + q.gv.b) / 2 - (last.t + last.b) / 2) < 12;
    q.chSameRow = Math.abs((q.ch.t + q.ch.b) / 2 - (q.gv.t + q.gv.b) / 2) < 10;
    q.rightGap = q.head.r - q.gv.r;
    q.wrapBelow = q.gv.t >= last.b - 2;
    return q;
  });
  var s2 = document.getElementById('v16-s2');
  var sw = document.querySelector('#v16-s2 .v16-sumbar');
  return {
    bandN: document.querySelectorAll('#v16-kakao-band, #v16-root .vk-band').length,
    kfloatN: document.querySelectorAll('#v16-root #v16-kfloat').length,
    s2KakaoN: s2 ? (String(s2.innerText || '').match(/카카오톡/g) || []).length : -1,
    s2WarnN: s2 ? (String(s2.innerText || '').match(/항목입니다/g) || []).length : -1,
    s2ItemN: items.length,
    lampsN: s2 ? s2.querySelectorAll('.v16-lamps').length : 0,
    toggleAll: !!(s2 && s2.querySelector('.v16-sumbar button')),
    sumbarKakaoN: sw ? (String(sw.innerText || '').match(/카카오톡/g) || []).length : -1,
    items: items,
    hdr: hdr ? {txt: String(hdr.innerText || '').replace(/\s+/g, ' ').trim(), ow: String((hdr.querySelector('.ow') || {}).innerText || '').replace(/\s+/g, ' ').trim(), box: B(hdr), sw: hdr.scrollWidth, cw: hdr.clientWidth, hdr: ST(hdr), no: ST(hdr.querySelector('.no')), ct: ST(hdr.querySelector('.ct')), kd: ST(hdr.querySelector('.kd')), owCS: ST(hdr.querySelector('.ow'))} : null,
    docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth
  };
}"""


def _r3p272_masked(s):
    s = str(s or "").strip()
    if not s:
        return False
    if s in ("미확인", "확인 필요"):
        return True
    if re.search(r"주식회사|유한회사|㈜|\(주\)", s):
        return True
    return bool(re.search(r"^[가-힣A-Za-z]○+(\s*외\s*\d+명)?$", s))


def _r3p272_style(st, fs, fw, col, lh=None, td=False):
    if not st:
        return False
    if st.get("fs") != fs or st.get("fw") != fw or st.get("col") != col:
        return False
    if lh and st.get("lh") != lh:
        return False
    if td and st.get("td") == "none":
        return False
    return True


def _r3p272_probs(tag, cid, r, mobile):
    out = []
    if r.get("err"):
        return [(tag, "화면을 읽지 못했습니다(%s)" % r.get("err"))]
    if r.get("bandN"):
        out.append((tag, "Ⅰ. 물건기본 정보 위 경고 배너가 남아 있습니다(%d개)" % r.get("bandN")))
    if r.get("kfloatN") != 1:
        out.append((tag, "따라오는 «카카오톡 상담하기» 버튼이 3페이지에 1개가 아닙니다(%s개)" % r.get("kfloatN")))
    if r.get("s2KakaoN") or r.get("sumbarKakaoN"):
        out.append((tag, "Ⅱ 항목 안에 «카카오톡» 글씨가 남아 있습니다(항목 %s개)" % r.get("s2KakaoN")))
    if r.get("s2WarnN"):
        out.append((tag, "Ⅱ 항목 안에 «항목입니다» 안내 줄이 남아 있습니다(%d개)" % r.get("s2WarnN")))
    if r.get("s2ItemN") != 7:
        out.append((tag, "Ⅱ 항목이 7개가 아닙니다(%s개)" % r.get("s2ItemN")))
    if r.get("lampsN") != 1 or not r.get("toggleAll"):
        out.append((tag, "Ⅱ 제목 줄의 신호등/전체 펼치기 단추가 없습니다(신호등 %s · 단추 %s)" % (r.get("lampsN"), r.get("toggleAll"))))
    sw, cw = r.get("docSW") or 0, r.get("docCW") or 0
    if sw > cw + 1:
        out.append((tag, "가로로 넘칩니다(문서 %s > 창 %s)" % (sw, cw)))
    for q in r.get("items") or []:
        nm = q.get("id")
        if q.get("footN"):
            out.append((tag, "%s 아래 주의·위험 카톡 상담 줄이 남아 있습니다(%s개)" % (nm, q.get("footN"))))
        if q.get("kakaoN") or q.get("warnN"):
            out.append((tag, "%s 안에 «카카오톡»·«항목입니다» 글이 남아 있습니다" % nm))
        if q.get("blItem") >= 2.5 or q.get("blHead") >= 2.5 or any(x >= 2.5 for x in (q.get("blKids") or [])):
            out.append((tag, "%s 왼쪽 세로 색깔 막대가 남아 있습니다" % nm))
        if not q.get("flat") and not q.get("open") and q.get("item", {}).get("h", 0) > q.get("head", {}).get("h", 0) + 2:
            out.append((tag, "%s 아래 빈 줄·여백이 남아 있습니다(항목 %s > 머리 %s)" % (nm, round(q["item"]["h"]), round(q["head"]["h"]))))
        if q.get("overTTGV") or q.get("overGVCH") or q.get("overTTCH"):
            out.append((tag, "%s 제목·배지·화살표가 겹칩니다" % nm))
        if q.get("gvGap", -1) < -0.5 and q.get("sameRow"):
            out.append((tag, "%s 배지가 제목 왼쪽에 있습니다" % nm))
        if q.get("chGap") is None or q.get("chGap") < -0.5 or q.get("chGap") > 20:
            out.append((tag, "%s 화살표가 배지 오른쪽 바로 뒤가 아닙니다(간격 %spx)" % (nm, q.get("chGap"))))
        if not q.get("chSameRow"):
            out.append((tag, "%s 화살표가 배지와 다른 줄에 있습니다" % nm))
        if q.get("rightGap", 0) < 40:
            out.append((tag, "%s 배지가 오른쪽 끝에 붙어 있습니다(오른쪽 여백 %.0fpx)" % (nm, q.get("rightGap") or 0)))
        if q.get("sw", 0) > q.get("cw", 0) + 1:
            out.append((tag, "%s 줄이 가로로 넘칩니다(%s > %s)" % (nm, q.get("sw"), q.get("cw"))))
        for k in ("gv", "ch", "tt"):
            if q.get(k, {}).get("r", 0) > q.get("head", {}).get("r", 0) + 1:
                out.append((tag, "%s %s 칸이 줄 오른쪽 밖으로 넘칩니다" % (nm, k)))
                break
        if not mobile:
            if not q.get("sameRow"):
                out.append((tag, "%s 배지가 제목과 다른 줄로 내려갔습니다" % nm))
            elif q.get("gvGap", 99) > 20:
                out.append((tag, "%s 배지가 제목 바로 옆이 아닙니다(간격 %.0fpx)" % (nm, q.get("gvGap"))))
        else:
            if q.get("sameRow") and q.get("gvGap", 99) > 20:
                out.append((tag, "%s 배지가 제목 바로 옆이 아닙니다(간격 %.0fpx)" % (nm, q.get("gvGap"))))
            if not q.get("sameRow"):
                if not q.get("wrapBelow"):
                    out.append((tag, "%s 배지가 제목 아래 줄에 있지 않습니다" % nm))
                if q.get("gv", {}).get("l", 999) - q.get("head", {}).get("l", 0) > 26:
                    out.append((tag, "%s 줄바꿈된 배지가 왼쪽에 붙어 있지 않습니다" % nm))
    h = r.get("hdr")
    if not h:
        out.append((tag, "%s Ⅰ. 물건기본 정보 머리줄이 없습니다" % cid))
        return out
    ow = h.get("ow") or ""
    mm = re.match(r"^소유자\s+(.+?)\s+·\s+채무자\s+(.+)$", ow)
    if not mm:
        out.append((tag, "%s 머리줄에 «소유자 … · 채무자 …»가 없습니다: «%s»" % (cid, ow)))
    else:
        if not _r3p272_masked(mm.group(1)):
            out.append((tag, "%s 소유자 이름이 마스킹되지 않았습니다: «%s»" % (cid, mm.group(1))))
        if not _r3p272_masked(mm.group(2)):
            out.append((tag, "%s 채무자 이름이 마스킹되지 않았습니다: «%s»" % (cid, mm.group(2))))
    for raw in ("서윤희", "김우진", "김관후", "이철수", "정해성", "한지우", "박선영", "서동민", "최영호", "김상식"):
        if raw in h.get("txt", ""):
            out.append((tag, "%s 머리줄에 실명이 그대로 보입니다: %s" % (cid, raw)))
    exp = _R3P272_OW.get(cid)
    if exp and ow != exp:
        out.append((tag, "%s 머리줄 소유자·채무자 글씨가 «%s»입니다(«%s» 기대)" % (cid, ow, exp)))
    hc = h.get("hdr") or {}
    if not str(hc.get("ff") or "").startswith('"Noto Serif KR"'):
        out.append((tag, "%s 머리줄 글꼴이 소유자·채무자 화면과 다릅니다(%s)" % (cid, str(hc.get("ff"))[:48])))
    if mobile:
        checks = ((h.get("no"), "15.6px", "900", "rgb(11, 20, 32)", "사건번호", False),
                  (h.get("ct"), "10.6px", "700", "rgb(62, 70, 83)", "법원", False),
                  (h.get("kd"), "14.6px", "900", "rgb(31, 79, 163)", "용도", True),
                  (h.get("owCS"), "10.6px", "700", "rgb(28, 38, 52)", "소유자·채무자", False))
        if not _r3p272_style(hc, "11.8px", "400", "rgb(11, 20, 32)", lh="15.34px"):
            out.append((tag, "%s 머리줄 글씨 크기·색이 소유자·채무자 화면(휴대폰)과 다릅니다(%s %s %s %s)" % (cid, hc.get("fs"), hc.get("fw"), hc.get("col"), hc.get("lh"))))
    else:
        checks = ((h.get("no"), "17.4px", "900", "rgb(11, 20, 32)", "사건번호", False),
                  (h.get("ct"), "10.8px", "700", "rgb(62, 70, 83)", "법원", False),
                  (h.get("kd"), "14.6px", "900", "rgb(31, 79, 163)", "용도", True),
                  (h.get("owCS"), "12.8px", "700", "rgb(28, 38, 52)", "소유자·채무자", False))
        if not _r3p272_style(hc, "15.5px", "400", "rgb(11, 20, 32)", lh="22.475px"):
            out.append((tag, "%s 머리줄 글씨 크기·색이 소유자·채무자 화면과 다릅니다(%s %s %s %s)" % (cid, hc.get("fs"), hc.get("fw"), hc.get("col"), hc.get("lh"))))
    for st, fs, fw, col, nm, td in checks:
        if not _r3p272_style(st, fs, fw, col, td=td):
            out.append((tag, "%s 머리줄 «%s» 글꼴·크기·색이 소유자·채무자 화면과 다릅니다(%s %s %s%s)" % (cid, nm, (st or {}).get("fs"), (st or {}).get("fw"), (st or {}).get("col"), " · 그림자 없음" if td and (st or {}).get("td") == "none" else "")))
    if (h.get("sw") or 0) > (h.get("cw") or 0) + 1:
        out.append((tag, "%s 머리줄 안에서 가로로 잘립니다(%s > %s)" % (cid, h.get("sw"), h.get("cw"))))
    if (h.get("box") or {}).get("r", 0) > cw + 1:
        out.append((tag, "%s 머리줄이 화면 오른쪽 밖으로 넘칩니다" % cid))
    return out


_R3P272_OW = {
    "2025타경22180": "소유자 신○○ · 채무자 신○○",
    "2025타경510016": "소유자 서○○ · 채무자 서○○",
    "2025타경5912(1)": "소유자 미확인 · 채무자 미확인",
    "2025타경54777": "소유자 이○○ · 채무자 이○○",
}


def search_result3p272(ctx):
    """3페이지 272~275행 정리 — 상단 경고 배너 0 · Ⅱ 왼쪽 막대·하단 카톡 상담 줄 0 · 배지·화살표를 제목 바로 옆 · Ⅰ 머리줄 소유자·채무자 마스킹과 소유자·채무자 화면 글꼴·색 일치 — PC 1400·태블릿 800·모바일 390 실측."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    if "v16-kakao-band" in raw or "kakaoBand16" in raw:
        out.append(("파일", "삭제한 상단 경고 배너(v16-kakao-band·kakaoBand16) 코드가 남아 있습니다"))
    if "applyItemCta16" in raw or "mountCta16" in raw or "vk-cta-btn" in raw:
        out.append(("파일", "삭제한 Ⅱ 항목 하단 카톡 상담 줄(applyItemCta16·mountCta16·vk-cta-btn) 코드가 남아 있습니다"))
    if re.search(r"v16-foot(?![-a-z])", raw):
        out.append(("파일", "삭제한 Ⅱ 항목 하단 줄(.v16-foot) 코드가 남아 있습니다"))
    m = re.search(r"#v16-root\s+\.v16-gv\s*\{[^}]*margin-left\s*:\s*auto", raw)
    if m:
        out.append(("파일", "신호등 딱지(.v16-gv)에 오른쪽 끝으로 미는 margin-left:auto 가 남아 있습니다"))
    if "debtorTxt" not in raw or "· 채무자 " not in raw:
        out.append(("파일", "Ⅰ 머리줄에 채무자 표시(· 채무자)가 없습니다"))
    url = "file://" + os.path.abspath(path)
    try:
        _get_page(path)
    except Exception as e:
        return out + [("전체", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    cases = ("2025타경22180", "2025타경5912(1)", "2025타경510016", "2025타경54777")
    for tag, w, h, pill in (("PC 1400", 1400, 1000, False), ("태블릿 800", 800, 1000, True), ("모바일 390", 390, 844, True)):
        pg = None
        try:
            pg = _BROWSER.new_page(viewport={"width": w, "height": h}, is_mobile=pill, has_touch=pill)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(110)
            pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
            pg.wait_for_timeout(30)
            notes = []
            for cid in cases:
                ok = pg.evaluate(_RESULT3P272_OPEN_JS, cid)
                if ok != "ok":
                    out.append((tag, "%s 화면을 열지 못했습니다(%s)" % (cid, ok)))
                    continue
                pg.wait_for_timeout(60)
                r = pg.evaluate(_RESULT3P272_READ_JS)
                out.extend(_r3p272_probs(tag, cid, r, w <= 640))
                notes.append("%s: 배지 간격 %s·%s·%s·%s · 배너 %s · 머리줄 %s" % (cid, r["items"][0]["gvGap"] if r.get("items") else "-", r["items"][1]["sameRow"] if len(r.get("items") or []) > 1 else "-", r["items"][2]["sameRow"] if len(r.get("items") or []) > 2 else "-", r["items"][3]["gvGap"] if len(r.get("items") or []) > 3 else "-", r.get("bandN"), (r.get("hdr") or {}).get("ow")))
            _note(ctx, "3페이지 272~275행(%s): %s · 콘솔 오류 %d건" % (tag, " / ".join(notes), len(errs)))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
        except Exception as e:
            out.append((tag, "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
        finally:
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
    return out

def owner_qaGoBtn(ctx):
    """자주 묻는 질문 검색칸에 «검색» 단추가 있고, 휴대폰에서 칸이 커지지 않는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    if 'id="qa-go"' not in txt:
        miss.append("«검색» 단추 없음")
    if "getElementById('qa-go').addEventListener" not in txt:
        miss.append("«검색» 단추 누를 때 처리 없음")
    if not re.search(r'\.qa-search \.go\{', txt):
        miss.append("«검색» 단추 모양 규칙 없음")
    if not re.search(r'\.qa-search\{flex:0 0 auto', txt):
        miss.append("휴대폰 검색칸 높이 고정 없음")
    if miss:
        return [("전체", "자주 묻는 질문 검색칸: " + ", ".join(miss))]
    return []


def owner_trainBub(ctx):
    """경매개시 건 주황·녹색 공에서 기차를 지우고, 말풍선을 그 역 옆에 펼치는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    if ".map-card.train-off #rails .train{display:none;}" not in txt:
        miss.append("기차 숨김 규칙 없음")
    if "classList.toggle('train-off'" not in txt:
        miss.append("공 모드에서 기차 숨김 연결 없음")
    if not re.search(r'function placeBallBubble\(', txt):
        miss.append("말풍선 역 옆 자리 계산 없음")
    if len(re.findall(r'placeBallBubble\(\);', txt)) < 2:
        miss.append("말풍선 자리 계산 호출 없음")
    if miss:
        return [("전체", "주황·녹색 공 기차·말풍선: " + ", ".join(miss))]
    return []


def owner_stn8Gap(ctx):
    """8번 역 «(예정)»이 오른쪽 빨간 점선에 닿지 않게 왼쪽으로 물렸는지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    m = re.search(r'\.stn\[data-k="8"\] \.lbl\{padding-right:(\d+)px;\}', txt)
    if not m:
        return [("전체", "8번 역 «(예정)» 왼쪽으로 물리는 규칙 없음")]
    if int(m.group(1)) < 30:
        return [("전체", "8번 역 «(예정)» 왼쪽 이동 폭이 %spx로 모자람(30px 이상)" % m.group(1))]
    return []


def owner_decisionBlink(ctx):
    """매각결정기일(4번 역)·매각결정확정(5번 역)이 지나기 전 빨간 깜빡임인지 검사"""
    txt = open(ctx["path"], encoding="utf-8").read()
    miss = []
    if ".info .v.due-now{" not in txt:
        miss.append("빨간 깜빡임 모양 규칙 없음")
    if "classList.toggle('due-now', CUR === 4)" not in txt:
        miss.append("4번 역일 때 매각결정기일 강조 없음")
    if "classList.toggle('due-now', CUR === 5)" not in txt:
        miss.append("5번 역일 때 매각결정확정 강조 없음")
    if miss:
        return [("전체", "매각결정일 깜빡임: " + ", ".join(miss))]
    return []


def owner_vidClose(ctx):
    """역 영상 안내 창(#cam-pop)에 닫기 단추와 ‘바깥 누르면 닫힘’ 처리가 있는지 검사"""
    try:
        txt = open(ctx["path"], encoding="utf-8").read()
    except Exception as e:
        return [("전체", "화면 읽기 실패: %s" % e)]
    miss = []
    if 'id="cam-pop-x"' not in txt:
        miss.append("닫기 단추 없음")
    if "__campopOutside" not in txt:
        miss.append("바깥 누르면 닫힘 없음")
    if "pointerdown" not in txt:
        miss.append("손가락 누름 처리 없음")
    if miss:
        return [("전체", "영상 안내 창 닫힘 처리 누락: " + ", ".join(miss))]
    return []


def load_search(path):
    """권리분석 검색 화면(index.html) 읽기"""
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const cases = (typeof CASES !== 'undefined' && Array.isArray(CASES)) ? CASES : [];
        const workBtn = document.getElementById('v19-work-btn');
        const memoBtn = document.getElementById('v22-memo-btn');
        return {
            cases: cases.map(c => ({
                id: c.id || '', court: c.court || '', addr: c.addr || '',
                appraisal: c.appraisal || 0, minPrice: c.minPrice || 0
            })),
            workVis: workBtn ? (workBtn.offsetParent !== null) : false,
            memoVis: memoBtn ? (memoBtn.offsetParent !== null) : false,
            body: document.body.innerText || ''
        };
    }""")
    return {"groups": {"전체": info["cases"]}, "info": info, "path": path}



def search_3pPinFrozen_261225(ctx):
    """3페이지 Ⅰ. 물건기본 정보 구역(pinRows·restRows)이 지시 없이 바뀌지 않았는지 지문으로 잰다.
    2026-12-25 사장님 지시: «물건 기본 정보는 손대지 말라 — 프로그램이 막게 넣어라».
    구역(index.html function pinRows(c) { ~ function warnSum16 앞)의 해시가 items/3p_물건기본정보_지문.json 의
    «해시»와 다르면 차단. 허락을 받아 바꿀 때만 그 «해시»를 새 값으로 갱신한다."""
    import hashlib
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception as e:
        return [("파일", "파일을 읽지 못했습니다: %s" % str(e)[:80])]
    a = raw.find("function pinRows(c) {")
    b = raw.find("function warnSum16(c, n) {", a + 1) if a >= 0 else -1
    if a < 0 or b < 0:
        return [("파일", "Ⅰ. 물건기본 정보 구역(pinRows·restRows)을 찾지 못했습니다 — 구역 표시가 사라졌습니다")]
    seg = raw[a:b].replace("\r\n", "\n").strip("\n")
    cur = hashlib.sha256(seg.encode("utf-8")).hexdigest()[:16]
    cands = [os.path.join(os.path.dirname(os.path.abspath(path)), "items", "3p_물건기본정보_지문.json"),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "items", "3p_물건기본정보_지문.json")]
    fp = None
    for f in cands:
        if os.path.exists(f):
            try:
                fp = json.load(open(f, encoding="utf-8"))
            except Exception:
                fp = None
            break
    if not fp or not fp.get("해시"):
        return [("파일", "Ⅰ. 물건기본 정보 지문 파일(items/3p_물건기본정보_지문.json)이 없습니다")]
    if fp.get("해시") == cur:
        return []
    return [("파일", "Ⅰ. 물건기본 정보 그리는 코드가 바뀌었습니다 (기준 %s → 지금 %s) — 사장님 허락 없이 이 구역은 수정 금지. 허락을 받았으면 items/3p_물건기본정보_지문.json 의 «해시»를 새 값으로 갱신하세요." % (fp.get("해시"), cur))]


def search_hasCases(ctx):
    cases = ctx["info"]["cases"]
    if not cases:
        return [("전체", "권리분석 검색 CASES 데이터가 비어 있음")]
    bad = [c.get("id") or "(번호없음)" for c in cases
           if not c.get("id") or not c.get("court") or not c.get("addr") or not c.get("minPrice")]
    if bad:
        return [("전체", "필수 칸(사건번호·법원·소재지·최저가) 누락 %d건: %s" % (len(bad), ", ".join(bad[:5])))]
    return []


def search_hideAdmin(ctx):
    if ctx["info"]["workVis"] or ctx["info"]["memoVis"]:
        return [("전체", "손님 화면에서 관리자 단추(작업중/메모장)가 노출됨")]
    return []


def search_noBrokenText(ctx):
    txt = ctx["info"]["body"]
    for tok in ("null원", "NaN", "undefined"):
        if tok in txt:
            return [("전체", "화면에 깨진 값(%s) 노출" % tok)]
    return []


def search_works(ctx):
    cases = ctx["info"]["cases"]
    if not cases:
        return []
    q = cases[0]["id"]
    pg = _get_page(ctx["path"])
    try:
        pg.fill("#s-query", q)
        pg.click("#v19-search-btn")
        pg.wait_for_timeout(60)
        txt = pg.evaluate("() => document.body.innerText || ''")
    except Exception as e:
        return [("전체", "검색 입력·클릭 실패: %s" % e)]
    if q not in txt or "검색 결과" not in txt:
        return [("전체", "사건번호(%s) 검색 결과가 화면에 나타나지 않음" % q)]
    if "최저매각가" not in txt:
        return [("전체", "검색 결과에 최저매각가가 표시되지 않음")]
    return []


_LED_OPEN_JS = """() => {
    try {
        if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
        var c = (typeof CASES !== 'undefined') ? CASES.find(function (x) { return x.id === '2025타경22180'; }) : null;
        if (!c && typeof CASES !== 'undefined') c = CASES[0];
        if (!c) return 'case_not_found';
        state.v13SkipStage = true;
        proceedOpenCase(c.uid || c.id);
        state.v13SkipStage = false;
        document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
        return 'ok';
    } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_LED_GEO_JS = """() => {
    const root = document.getElementById('v16-root');
    if (!root) return {err: 'v16_root 없음'};
    const led = document.getElementById('v16led');
    const rest = document.getElementById('v16-tbl-rest');
    const warn = document.getElementById('v16-warn');
    if (!led) return {err: 'v16led 없음'};
    if (!rest || !warn) return {err: '기본정보 표·주의사항 박스 없음'};
    const box = el => { const r = el.getBoundingClientRect(); return {top: r.top + window.scrollY, bottom: r.bottom + window.scrollY, left: r.left, right: r.right, w: r.width, h: r.height}; };
    const cv = document.getElementById('v16led-canvas');
    const card = document.getElementById('v16led-card');
    return {
      rest: box(rest), led: box(led), warn: box(warn), card: card ? box(card) : null, cv: cv ? box(cv) : null,
      order: !!(rest.compareDocumentPosition(led) & Node.DOCUMENT_POSITION_FOLLOWING) && !!(led.compareDocumentPosition(warn) & Node.DOCUMENT_POSITION_FOLLOWING),
      inRoot: !!led.closest('#v16-root'),
      scrollW: document.documentElement.scrollWidth, clientW: document.documentElement.clientWidth,
      canvasPx: cv ? {w: cv.width, h: cv.height} : null,
      zname: document.getElementById('v16led-zname') ? document.getElementById('v16led-zname').textContent : null,
      hasApi: typeof window.__v16led === 'object' && !!window.__v16led
    };
}"""


def _led_geo_probs(tag, geo):
    """계기판 자리·겹침·넘침을 잰 결과를 문제 목록으로. (검색 화면 · PC/모바일 공통)"""
    out = []
    L, R, W = geo["led"], geo["rest"], geo["warn"]
    if not geo.get("order") or not geo.get("inRoot"):
        out.append(("배치", "[%s] LED 계기판이 기본정보 표와 [주의사항] 박스 «사이»가 아닙니다" % tag))
    if L["top"] < R["bottom"] - 1.0:
        out.append(("겹침", "[%s] LED 계기판 윗변(%.0f)이 기본정보 표 아랫변(%.0f)보다 위에 있습니다" % (tag, L["top"], R["bottom"])))
    if L["bottom"] > W["top"] + 1.0:
        out.append(("겹침", "[%s] LED 계기판 아랫변(%.0f)이 [주의사항] 박스 윗변(%.0f)보다 아래에 있습니다" % (tag, L["bottom"], W["top"])))
    if abs(L["left"] - R["left"]) > 2 or abs(L["right"] - R["right"]) > 2:
        out.append(("정렬", "[%s] LED 계기판 좌우(%.0f~%.0f)가 기본정보 표(%.0f~%.0f)와 어긋납니다" % (tag, L["left"], L["right"], R["left"], R["right"])))
    if L["h"] < 110:
        out.append(("배치", "[%s] LED 계기판 높이가 %.0fpx로 너무 작습니다" % (tag, L["h"])))
    if geo.get("scrollW", 0) > geo.get("clientW", 0) + 1:
        out.append(("넘침", "[%s] 화면에서 가로로 넘칩니다(문서 %d > 창 %d)" % (tag, geo["scrollW"], geo["clientW"])))
    c = geo.get("cv") or {}
    if c.get("w", 0) < 100 or c.get("h", 0) < 100 or (geo.get("canvasPx") or {}).get("w", 0) < 100:
        out.append(("캔버스", "[%s] 계기판 캔버스가 그려지지 않았습니다" % tag))
    elif abs(c.get("w", 0) - L["w"]) > 4 or abs(c.get("h", 0) - L["h"]) > 4:
        out.append(("캔버스", "[%s] 캔버스가 계기판 칸을 채우지 못했습니다(%.0f×%.0f / 칸 %.0f×%.0f)" % (tag, c.get("w", 0), c.get("h", 0), L["w"], L["h"])))
    return out


def search_ledDash(ctx):
    """LED 자동차 계기판이 Ⅰ 물건기본정보 표와 [주의사항] 박스 사이에 겹침 없이 붙고, 사건 화면을 열면 저절로 출렁이다 안착하는지 PC·모바일로 잰다."""
    import time as _t
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        _get_page(path)
    except Exception as e:
        return [("계기판", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        # PC 1400×1000 — 자리 확인 뒤 바늘 움직임을 바로 잰다
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(500)
        ok = pg.evaluate(_LED_OPEN_JS)
        if ok != "ok":
            return [("배치", "2025타경22180 화면을 열지 못했습니다(%s)" % ok)]
        exp = pg.evaluate("() => { try { var c = CASES.find(function (x) { return x.id === '2025타경22180'; }) || CASES[0]; var r = window.v16.risk ? window.v16.risk(c) : null; var led = document.getElementById('v16led'); return { grade: r ? r.grade : null, pct: r ? r.pct : null, name: r ? r.name : null, zone: r ? r.zone : null, dg: led ? led.getAttribute('data-grade') : null, dp: led ? led.getAttribute('data-pct') : null }; } catch (e) { return { err: String(e).slice(0, 100) }; } }")
        if exp.get("err") or exp.get("pct") is None:
            return [("안착", "계기판 목표 점수를 읽지 못했습니다(%s)" % (exp.get("err") or "v16.risk 없음"))]
        exp_deg = 150 + exp["pct"] * 2.4
        zfrom = {0: 150, 1: 210, 2: 270, 3: 330}.get(exp["zone"], 150)
        zto = zfrom + 60
        if exp.get("dg") != exp["grade"] or str(exp.get("dp")) != str(exp["pct"]):
            out.append(("연동", "계기판 data-grade/data-pct(«%s»·«%s»)가 ①~⑦ 판정(«%s»·%s%%)과 다릅니다" % (exp.get("dg"), exp.get("dp"), exp["grade"], exp["pct"])))
        vals = []
        t_end = _t.time() + 3.8
        while _t.time() < t_end:
            v = pg.evaluate("window.__v16led ? window.__v16led.theta() : null")
            if v is not None:
                vals.append(v)
            pg.wait_for_timeout(16)
        geo = pg.evaluate(_LED_GEO_JS)
        if geo.get("err"):
            out.append(("배치", geo["err"]))
        else:
            out.extend(_led_geo_probs("PC", geo))
        turns = _led_turns(vals)
        span = round(max(vals) - min(vals), 1) if vals else 0
        final = round(vals[-1], 1) if vals else 0
        mode = pg.evaluate("window.__v16led ? window.__v16led.mode() : null")
        zone_name = pg.evaluate("window.__v16led ? window.__v16led.zoneName() : null")
        amp = 0
        if len(vals) < 50:
            out.append(("작동", "계기판 바늘 값을 읽지 못했습니다(표본 %d개)" % len(vals)))
        else:
            if turns < 5:
                out.append(("바늘", "좌우 왕복이 %d회뿐입니다(왕복 3회 이상이어야 함)" % turns))
            if span < 100:
                out.append(("바늘", "출렁인 폭이 %s도뿐입니다(100도 이상이어야 함)" % span))
            if zone_name != exp["name"]:
                out.append(("안착", "상태창 글씨가 «%s»인데 «%s»이어야 합니다" % (zone_name, exp["name"])))
            if abs(final - exp_deg) > 20:
                out.append(("안착", "«%s» 목표(%.1f도·%s%%)가 아니라 %.1f도에 멈췄습니다" % (exp["name"], exp_deg, exp["pct"], final)))
            ztxt = pg.evaluate("() => [document.getElementById('v16led-zval') ? document.getElementById('v16led-zval').textContent : '', (window.__v16led && window.__v16led.pct) ? String(window.__v16led.pct()) : '', (document.getElementById('v16led-mark') || {style:{}}).style.left || '']")
            lo_p = int(round((zfrom - 150) / 2.4))
            hi_p = lo_p + 25
            try:
                zv_now = int(float(str(ztxt[0]).strip()))
            except Exception:
                zv_now = None
            if zv_now is None or not (lo_p + 1 <= zv_now <= hi_p - 1):
                out.append(("안착", "퍼센트 글씨가 «%s»인데 %d~%d%% 구간 안(등급 유지)이어야 합니다" % (ztxt[0], lo_p, hi_p)))
            if ztxt[1] != str(exp["pct"]):
                out.append(("안착", "계기판 계산 점수가 «%s»인데 «%s»여야 합니다" % (ztxt[1], exp["pct"])))
            try:
                mk_now = float(str(ztxt[2]).replace("%", "").strip())
            except Exception:
                mk_now = None
            if mk_now is None or not (lo_p + 1 <= mk_now <= hi_p - 1):
                out.append(("안착", "눈금 표시가 «%s»인데 %d~%d%% 구간 안이어야 합니다" % (ztxt[2], lo_p, hi_p)))
            if mode != "idle":
                out.append(("안착", "3.8초가 지나도 자리를 잡지 못했습니다(상태 %s)" % mode))
            idle = []
            idle_z = []
            for _i in range(50):
                idle.append(pg.evaluate("window.__v16led.theta()"))
                try:
                    idle_z.append(int(pg.evaluate("document.getElementById('v16led-zval').textContent")))
                except Exception:
                    pass
                pg.wait_for_timeout(16)
            amp = round(max(idle) - min(idle), 2)
            if not idle_z or (max(idle_z) - min(idle_z)) < 3:
                out.append(("미세 흔들림", "안착 뒤 퍼센트 숫자가 오르락내리락하지 않습니다(%s)" % (sorted(set(idle_z))[:8],)))
            if amp < 0.2:
                out.append(("미세 흔들림", "안착 뒤 바늘이 움직이지 않습니다(폭 %s도)" % amp))
            if not all((zfrom + 7) <= v <= (zto - 7) for v in idle):
                out.append(("미세 흔들림", "안착 뒤 바늘이 «%s» 구간 밖으로 나갑니다" % exp["name"]))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        if not geo.get("err"):
            _note(ctx, "LED 계기판(PC 1400): 표 아래~주의사항 위 높이 %.0fpx · 좌우 왕복 %d회 · 출렁 %s도 · 안착 %.1f도(목표 %s%%·%s) · 미세 흔들림 %s도 · 콘솔 오류 %d건" % (geo["led"]["h"], turns, span, final, exp["pct"], exp["name"], amp, len(errs)))
        pg.close()
        pg = None

        # 모바일 390×844 — 자리·겹침·가로 넘침
        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m: merrs.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda e: merrs.append("pageerror: " + str(e)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(500)
        okm = mp.evaluate(_LED_OPEN_JS)
        if okm != "ok":
            out.append(("모바일", "2025타경22180 화면을 열지 못했습니다(%s)" % okm))
        else:
            mp.wait_for_timeout(1400)
            mg = mp.evaluate(_LED_GEO_JS)
            if mg.get("err"):
                out.append(("배치", mg["err"]))
            else:
                out.extend(_led_geo_probs("모바일", mg))
                _note(ctx, "LED 계기판(모바일 390): %.0f×%.0f · 표 아래~주의사항 위 · 가로 넘침 %d · 콘솔 오류 %d건" % (mg["led"]["w"], mg["led"]["h"], max(0, mg["scrollW"] - mg["clientW"]), len(merrs)))
        if merrs:
            out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
    except Exception as e:
        out.append(("계기판", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


_SIM_READ_JS = r"""() => {
  const q = id => document.getElementById(id);
  const v = id => { const e = q(id); return e ? e.value : null; };
  const t = id => { const e = q(id); return e ? e.textContent.replace(/\s+/g, ' ').trim() : null; };
  const sec = document.getElementById('v16-s3');
  if (!sec) return {err: 'v16-s3 없음'};
  const sim = document.getElementById('v16sim');
  if (!sim) return {err: 'v16sim 없음'};
  const sh = sec.querySelector('.v16-sh');
  const norm = s => (s || '').replace(/\s+/g, ' ').trim();
  const colOf = sel => { const e = sim.querySelector(sel); return e ? getComputedStyle(e).color : null; };
  const cs = el => el ? getComputedStyle(el) : null;
  const reds = [], redsOk = [];
  Array.prototype.forEach.call(sim.querySelectorAll('*'), el => {
    const c = getComputedStyle(el).color || '';
    const m = c.match(/\d+/g);
    if (!m || m.length < 3) return;
    const r = +m[0], g = +m[1], b = +m[2];
    if (r >= 120 && r - Math.max(g, b) >= 60) {
      const nm = (el.className || el.tagName) + ' ' + c + ' «' + (el.textContent || '').trim().slice(0, 14) + '»';
      if (el.closest('.v16sim-warn') || el.closest('.v16sim-warnbtn') || el.closest('.v16sim-def.v16sim-red')) redsOk.push(nm);
      else reds.push(nm);
    }
  });
  const R = el => { const r = el.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; };
  const left = document.getElementById('v16sim-left'), right = document.querySelector('.v16sim-right');
  const taxBtn = sim.querySelector('.v16sim-row[data-f="tax"] .v16sim-warnbtn');
  const taxBadge = sim.querySelector('.v16sim-row[data-f="tax"] .v16sim-def.v16sim-red');
  const warnBtn = sim.querySelector('#v16sim-warn .v16sim-warnbtn');
  return {
    head: norm(sh ? sh.innerText : ''),
    secText: norm(sec.innerText),
    rows: Array.prototype.map.call(sim.querySelectorAll('#v16sim-left .v16sim-row'), r => r.getAttribute('data-f') || ''),
    labels: Array.prototype.map.call(sim.querySelectorAll('#v16sim-left .v16sim-row .v16sim-kl'), e => norm(e.textContent)),
    oldSim: !!document.getElementById('v15-sim'),
    sale: v('sim-sale'), bid: v('sim-bid'), bidPh: q('sim-bid') ? q('sim-bid').placeholder : null,
    bidp: v('sim-bid-p'), tax: v('sim-tax'), taxp: v('sim-tax-p'),
    deliv: v('sim-deliv'), delivp: v('sim-deliv-p'), repair: v('sim-repair'), repairp: v('sim-repair-p'),
    comm: v('sim-comm'), commp: v('sim-comm-p'), take: v('sim-take'), takep: v('sim-take-p'),
    other: v('sim-other'), otherp: v('sim-other-p'),
    int: t('sim-int'), intp: t('sim-int-p'), total: t('sim-total'), totalp: t('sim-total-p'),
    profit: t('sim-profit'), profitp: t('sim-profit-p'), loan: v('sim-loan'), loanp: v('sim-loan-p'),
    rate: v('sim-rate'), yearint: t('sim-yearint'), equity: t('sim-equity'), profit2: t('sim-profit2'),
    roi: t('sim-roi'), cap: t('sim-profcap'), roi3: t('sim-roi-3'), roi6: t('sim-roi-6'), roi12: t('sim-roi-12'),
    on: [3, 6, 12].filter(function (p) { const b = q('sim-b' + p); return b && b.classList.contains('is-on'); }),
    colorInt: colOf('#v16sim-left .v16sim-row[data-f="int"] .v16sim-k'),
    colorBid: colOf('#v16sim-left .v16sim-row[data-f="bid"] .v16sim-k'),
    colorLoanTitle: colOf('#sim-loan-title'),
    colorRoiTitle: colOf('#sim-roi-title'),
    loanTitle: norm(t('sim-loan-title') || ''),
    roiTitle: norm((q('sim-roi-title') ? q('sim-roi-title').textContent : '') + ' ' + (sim.querySelector('#v16sim-roi .v16sim-pre') ? sim.querySelector('#v16sim-roi .v16sim-pre').textContent : '')),
    reds: reds, redsOk: redsOk,
    taxDefCls: q('sim-tax') ? q('sim-tax').className : null,
    saleDefCls: q('sim-sale') ? q('sim-sale').className : null,
    blinkTax: cs(taxBtn) ? cs(taxBtn).animationName : null,
    blinkWarn: cs(warnBtn) ? cs(warnBtn).animationName : null,
    blinkBadge: cs(taxBadge) ? cs(taxBadge).animationName : null,
    taxBlinkColor: cs(taxBtn) ? cs(taxBtn).color : null,
    warnText: norm((document.getElementById('v16sim-warn') || {}).innerText || ''),
    warnBtnColor: cs(warnBtn) ? cs(warnBtn).color : null,
    taxBubKey: taxBtn ? taxBtn.getAttribute('data-bub') : null,
    warnBubKey: warnBtn ? warnBtn.getAttribute('data-bub') : null,
    taxBadgeVis: (function () { const e = document.getElementById('sim-badge-tax'); return e ? (getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0) : null; })(),
    taxBtnVis: (function () { const e = taxBtn; return e ? (getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0) : null; })(),
    taxPh: q('sim-tax') ? q('sim-tax').placeholder : null,
    taxpPh: q('sim-tax-p') ? q('sim-tax-p').placeholder : null,
    note1: norm((sim.querySelector('#v16sim-left .v16sim-note') || {}).innerText || ''),
    pctExists: {
      bid: !!sim.querySelector('.v16sim-row[data-f="bid"] .v16sim-pct input'),
      tax: !!sim.querySelector('.v16sim-row[data-f="tax"] .v16sim-pct input'),
      comm: !!sim.querySelector('.v16sim-row[data-f="comm"] .v16sim-pct input'),
      deliv: !!sim.querySelector('.v16sim-row[data-f="deliv"] .v16sim-pct'),
      repair: !!sim.querySelector('.v16sim-row[data-f="repair"] .v16sim-pct'),
      int: !!sim.querySelector('.v16sim-row[data-f="int"] .v16sim-pct'),
      take: !!sim.querySelector('.v16sim-row[data-f="take"] .v16sim-pct'),
      other: !!sim.querySelector('.v16sim-row[data-f="other"] .v16sim-pct'),
      total: !!sim.querySelector('#v16sim-totalrow .v16sim-pct'),
      profit: !!sim.querySelector('#v16sim-profitrow .v16sim-pct')
    },
    leftH: left ? R(left).h : null, rightH: right ? R(right).h : null
  };
}
"""

_SIM_FLOW_JS = r"""() => {
  const q = id => document.getElementById(id);
  const set = (id, val) => { const e = q(id); e.value = val; e.dispatchEvent(new Event('input', {bubbles: true})); };
  const blur = id => { const e = q(id); e.dispatchEvent(new Event('change', {bubbles: true})); };
  const t = id => { const e = q(id); return e ? e.textContent.replace(/\s+/g, ' ').trim() : null; };
  const v = id => { const e = q(id); return e ? e.value : null; };
  const cls = id => { const e = q(id); return e ? e.className : null; };
  const snap = () => ({
    bid: v('sim-bid'), bidp: v('sim-bid-p'), tax: v('sim-tax'), taxp: v('sim-tax-p'),
    deliv: v('sim-deliv'), delivp: v('sim-deliv-p'), repair: v('sim-repair'), repairp: v('sim-repair-p'), comm: v('sim-comm'),
    take: v('sim-take'), takep: v('sim-take-p'), other: v('sim-other'), otherp: v('sim-other-p'),
    loan: v('sim-loan'), loanp: v('sim-loan-p'), rate: v('sim-rate'),
    yearint: t('sim-yearint'), int: t('sim-int'), intp: t('sim-int-p'),
    total: t('sim-total'), totalp: t('sim-total-p'), profit: t('sim-profit'), profitp: t('sim-profit-p'),
    equity: t('sim-equity'), profit2: t('sim-profit2'), roi: t('sim-roi'),
    roi3: t('sim-roi-3'), roi6: t('sim-roi-6'), roi12: t('sim-roi-12'), cap: t('sim-profcap'),
    on: [3, 6, 12].filter(function (p) { const b = q('sim-b' + p); return b && b.classList.contains('is-on'); }),
    taxDef: cls('sim-tax'), saleDef: cls('sim-sale'),
    taxBadge: (function () { const e = document.getElementById('sim-badge-tax'); return e ? (getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0) : null; })(),
    taxBtnVis: (function () { const e = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-warnbtn'); return e ? (getComputedStyle(e).display !== 'none' && e.getClientRects().length > 0) : null; })(),
    blinkTax: (function () { const e = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-warnbtn'); return e ? getComputedStyle(e).animationName : null; })(),
    blinkBadge: (function () { const e = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-def'); return e ? getComputedStyle(e).animationName : null; })(),
    taxBtnColor: (function () { const e = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-warnbtn'); return e ? getComputedStyle(e).color : null; })(),
    nan: (function () { const sq = document.getElementById('v16sim'); if (!sq) return false; const tx = (sq.innerText || '') + ' ' + Array.prototype.map.call(sq.querySelectorAll('input'), function (i) { return i.value; }).join(' '); return /NaN|Infinity|undefined/.test(tx); })()
  });
  const o = {};
  o.init = snap();
  q('sim-b3').click(); o.m3 = snap();
  q('sim-b12').click(); o.m12 = snap();
  q('sim-b6').click(); o.back6 = snap();

  set('sim-bid', '80000000'); o.b80 = snap();
  set('sim-bid', '700000000'); o.b7 = snap();
  set('sim-bid', '1000000000'); o.b10 = snap();
  set('sim-bid', ''); o.bBlank = snap();
  blur('sim-bid'); o.bBlankBlur = snap();
  o.bBlankPh = q('sim-bid') ? q('sim-bid').placeholder : '';

  // 입찰가 공란 상태에서 취득세 칸을 직접 고쳐도 오류(NaN 등) 없이 안전하게 동작하는지
  set('sim-tax', '1000000'); o.taxAmtBlank = snap();
  set('sim-tax', ''); o.taxAmtBlankClear = snap();
  set('sim-tax-p', '8.4'); o.taxPctBlank = snap();
  q('sim-b3').click(); o.taxPctBlankRender = snap(); q('sim-b6').click();
  set('sim-bid', '80000000'); o.bidAfterBlankEdit = snap();
  set('sim-bid', ''); o.blankAfterBidEdit = snap();

  set('sim-bid', '80000000');
  set('sim-tax', '1000000'); o.taxEdit = snap();
  set('sim-deliv', '1000000'); o.taxEditDeliv = snap();
  set('sim-bid', '700000000'); o.b7AfterEdit = snap();

  set('sim-bid', '80000000'); set('sim-deliv', ''); o.re80 = snap();
  set('sim-loan', '50000000'); o.loan50 = snap();
  set('sim-loan-p', '75'); o.loanPct75 = snap();
  set('sim-rate', '4.5'); o.rate45 = snap();
  q('sim-b3').click(); o.rate45m3 = snap();
  q('sim-b6').click(); o.rate45m6 = snap();

  set('sim-tax-p', '10'); o.taxPct10 = snap();
  set('sim-tax-p', '8.4'); o.taxPct84 = snap();
  set('sim-bid', '700000000'); o.b7Reset = snap();
  set('sim-tax-p', '12.4'); o.taxPct124 = snap();
  set('sim-bid', '80000000'); o.back80AfterPct = snap();
  set('sim-tax', '2000000'); o.taxAmt2 = snap();
  set('sim-sale', '200000000'); o.sale200 = snap();
  set('sim-deliv', '500000'); o.delivSet = snap();
  set('sim-deliv', ''); o.delivBlank = snap();
  set('sim-tax', ''); o.taxBlank = snap();
  set('sim-bid', ''); o.allBlank = snap();
  blur('sim-bid'); o.allBlankBlur = snap();

  set('sim-bid', '80000000');
  const tb = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-warnbtn');
  if (tb) tb.click();
  const bub = document.getElementById('v16-bub');
  o.bubTax = bub ? bub.innerText.replace(/\s+/g, ' ').trim() : null;
  o.bubKey = bub ? bub.getAttribute('data-k') : null;
  if (bub) { const x = bub.querySelector('.x'); if (x) x.click(); }
  const wb = document.querySelector('#v16sim-warn .v16sim-warnbtn');
  if (wb) wb.click();
  const bub2 = document.getElementById('v16-bub');
  o.bubWarn = bub2 ? bub2.innerText.replace(/\s+/g, ' ').trim() : null;
  if (bub2) { const x2 = bub2.querySelector('.x'); if (x2) x2.click(); }

  o.hLeftBid = Math.round(q('v16sim-left').getBoundingClientRect().height * 10) / 10;
  o.hRightBid = Math.round(document.querySelector('.v16sim-right').getBoundingClientRect().height * 10) / 10;
  return o;
}
"""

_SIM_H1024_JS = r"""() => {
  const L = document.getElementById('v16sim-left'), R = document.querySelector('.v16sim-right');
  if (!L || !R) return {err: '없음'};
  return {leftH: Math.round(L.getBoundingClientRect().height * 10) / 10, rightH: Math.round(R.getBoundingClientRect().height * 10) / 10};
}
"""

_SIM_NONHOUSE_JS = r"""() => {
  const q = id => document.getElementById(id);
  const t = id => { const e = q(id); return e ? e.textContent.replace(/\s+/g, ' ').trim() : null; };
  const o = {};
  o.sale = q('sim-sale') ? q('sim-sale').value : null;
  o.tax = q('sim-tax') ? q('sim-tax').value : null;
  o.taxp = q('sim-tax-p') ? q('sim-tax-p').value : null;
  o.take = q('sim-take') ? q('sim-take').value : null;
  o.badge = (function () { const b = document.getElementById('sim-badge-tax'); return b ? (getComputedStyle(b).display !== 'none' && b.getClientRects().length > 0) : null; })();
  const e = q('sim-bid'); e.value = '500000000'; e.dispatchEvent(new Event('input', {bubbles: true}));
  o.taxAfterBid = q('sim-tax') ? q('sim-tax').value : null;
  o.taxpAfterBid = q('sim-tax-p') ? q('sim-tax-p').value : null;
  o.badgeAfterBid = (function () { const b = document.getElementById('sim-badge-tax'); return b ? (getComputedStyle(b).display !== 'none' && b.getClientRects().length > 0) : null; })();
  o.pct5 = ['deliv', 'repair', 'int', 'take', 'other'].filter(function (f) { return !!document.querySelector('#v16sim-left .v16sim-row[data-f="' + f + '"] .v16sim-pct'); }).length;
  const btn = document.querySelector('#v16sim .v16sim-row[data-f="tax"] .v16sim-warnbtn');
  if (btn) btn.click();
  const bub = document.getElementById('v16-bub');
  o.bubTax = bub ? bub.innerText.replace(/\s+/g, ' ').trim() : null;
  if (bub) { const x = bub.querySelector('.x'); if (x) x.click(); }
  o.int = t('sim-int'); o.total = t('sim-total'); o.profit = t('sim-profit');
  return o;
}
"""

_SIM_GEO_JS = r"""() => {
  const root = document.getElementById('v16sim');
  if (!root) return {err: 'v16sim 없음'};
  const R = el => { const r = el.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; };
  const ov = (a, b) => (Math.min(a.r, b.r) - Math.max(a.l, b.l) > 1) && (Math.min(a.b, b.b) - Math.max(a.t, b.t) > 1);
  const out = {docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth, overlaps: [], outside: [], clip: []};
  const left = document.getElementById('v16sim-left'), loan = document.getElementById('v16sim-loan'), roi = document.getElementById('v16sim-roi');
  const right = document.querySelector('.v16sim-right');
  const sec = document.getElementById('v16-s3');
  const sh = sec.querySelector('.v16-sh');
  const sim = document.getElementById('v16sim');
  const s2 = document.getElementById('v16-s2'), s4 = document.getElementById('v16-s4');
  const LB = R(left), QB = R(loan), RB = R(roi), SB = R(sh), MB = R(sim);
  if (ov(LB, QB)) out.overlaps.push('left-loan');
  if (ov(LB, RB)) out.overlaps.push('left-roi');
  if (ov(QB, RB)) out.overlaps.push('loan-roi');
  if (ov(SB, MB)) out.overlaps.push('head-sim');
  if (s2 && ov(R(s2), R(sec))) out.overlaps.push('s2-s3');
  if (s4 && ov(R(sec), R(s4))) out.overlaps.push('s3-s4');
  out.layout = {left: LB, loan: QB, roi: RB, right: right ? R(right) : null, sh: SB, sim: MB, sec: R(sec), s2: s2 ? R(s2) : null, s4: s4 ? R(s4) : null};
  Array.prototype.forEach.call(root.querySelectorAll('.v16sim-row, .v16sim-sum, .v16sim-lrow, .v16sim-rrow, .v16sim-res, .v16sim-pbtns, .v16sim-ph, .v16sim-warn'), row => {
    const ch = Array.prototype.slice.call(row.children).filter(el => el.getBoundingClientRect().width > 0);
    const rb = R(row);
    ch.forEach((c, i) => {
      const cb = R(c);
      if (cb.l < rb.l - 1 || cb.r > rb.r + 1) out.outside.push((row.className.split(' ').pop()) + ':' + i + ' x ' + cb.l.toFixed(0) + '~' + cb.r.toFixed(0) + ' / row ' + rb.l.toFixed(0) + '~' + rb.r.toFixed(0));
      ch.slice(i + 1).forEach(d => { if (ov(cb, R(d))) out.overlaps.push(row.className.split(' ').pop() + ' ch' + i + '/' + ch.indexOf(d)); });
    });
  });
  [['left', left], ['loan', loan], ['roi', roi]].forEach(pair => {
    const nm = pair[0], card = pair[1];
    const cb = R(card);
    Array.prototype.forEach.call(card.querySelectorAll('*'), el => {
      const r = R(el);
      if (r.w === 0 || r.h === 0) return;
      if (r.l < cb.l - 1 || r.r > cb.r + 1 || r.t < cb.t - 1 || r.b > cb.b + 1) out.outside.push(nm + ' child out: ' + el.tagName + '.' + (el.className || '') + ' ' + r.l.toFixed(0) + '~' + r.r.toFixed(0) + ' / card ' + cb.l.toFixed(0) + '~' + cb.r.toFixed(0));
    });
  });
  Array.prototype.forEach.call(root.querySelectorAll('span, b, button, p'), el => {
    if (el.children.length > 0) return;
    if (el.getClientRects().length === 0) return;
    if (el.scrollWidth > el.clientWidth + 1) out.clip.push((el.className || el.tagName) + ' «' + (el.textContent || '').trim().slice(0, 20) + '» ' + el.scrollWidth + '>' + el.clientWidth);
  });
  Array.prototype.forEach.call(root.querySelectorAll('input'), el => {
    if (el.scrollWidth > el.clientWidth + 1) out.clip.push('input#' + el.id + ' ' + el.scrollWidth + '>' + el.clientWidth);
  });
  return out;
}
"""

_SIM_EXPECT_HEAD = "Ⅲ. 예상수익 분석"
_SIM_BAD_LABEL = "취·등록세"
_SIM_EXPECT_ROWS = ["sale", "bid", "tax", "deliv", "repair", "int", "comm", "take", "other"]
_SIM_EXPECT_LABELS = ["예상 매도가(최초매각가)", "입찰가(낙찰가)", "취득세 등", "인도비용", "수리비(인테리어)",
                      "대출이자(12개월)", "부동산중개수수료", "인수금(임차보증금 등)", "기타(미납관리비 등)"]


def _sim_rgb(col):
    m = re.findall(r"\d+", col or "")
    return tuple(int(x) for x in m[:3]) if len(m) >= 3 else None


def _sim_reddish(col):
    rgb = _sim_rgb(col)
    if not rgb:
        return False
    r, g, b = rgb
    return r >= 120 and r - max(g, b) >= 60


def _sim_blink_on(name):
    """깜빡임이 실제로 걸려 있는지 — animation-name 이 none/빈값이면 안 됨."""
    return bool(name) and str(name).strip().lower() not in ("none", "initial", "unset", "")


def _sim_default_probs(r):
    """기본 상태 — 입찰가 공란·디폴트 ①③④⑤·나머지 공란·'—' 표시·빨간 깜빡임 경고·박스 높이."""
    out = []
    if r.get("err"):
        return [("전체", r["err"])]
    if _SIM_EXPECT_HEAD.replace(" ", "") not in (r.get("head") or "").replace(" ", ""):
        out.append(("제목", "Ⅲ 구역 제목이 «Ⅲ. 예상수익 분석»이 아닙니다: %s" % (r.get("head") or "")[:60]))
    if r.get("oldSim"):
        out.append(("계기판", "옛 자동차 계기판(#v15-sim)이 아직 화면에 남아 있습니다"))
    for tok in ("슬라이더를 움직이면", "시뮬레이션 · 추천가 아님", "🏎️"):
        if tok in (r.get("secText") or ""):
            out.append(("계기판", "옛 자동차 계기판 글씨(«%s»)가 Ⅲ 구역에 남아 있습니다" % tok))
    sec_txt = r.get("secText") or ""
    for tok in ("없으면 최저매각가", "최저매각가 기준"):
        if tok in sec_txt:
            out.append(("최저매각가 기준 제거", "Ⅲ 구역에 «%s» 표현이 남아 있습니다" % tok))
    for tok in ("NaN", "Infinity", "undefined"):
        if tok in sec_txt:
            out.append(("깨진 값", "Ⅲ 구역 화면 글씨에 «%s»가 보입니다" % tok))
    note1 = r.get("note1") or ""
    if "입력한 입찰가" not in note1:
        out.append(("주석", "표 아래 주석에 «입력한 입찰가 기준» 표현이 없습니다: %s" % note1[:80]))
    if "최저매각가" in note1:
        out.append(("주석", "표 아래 주석에 «최저매각가» 표현이 남아 있습니다: %s" % note1[:80]))
    rows = r.get("rows") or []
    if rows != _SIM_EXPECT_ROWS:
        out.append(("지출 8개", "왼쪽 표 줄이 예상과 다릅니다: %s" % (" → ".join(rows) or "(없음)")))
    labels = r.get("labels") or []
    for want in _SIM_EXPECT_LABELS:
        if not any(want == lb or lb.endswith(want) for lb in labels):
            out.append(("지출 8개", "왼쪽 표에 «%s» 항목이 없습니다" % want))
    if any(_SIM_BAD_LABEL in lb for lb in labels):
        out.append(("명칭", "«취·등록세» 이름이 남아 있습니다 — «취득세 등»이어야 합니다"))
    # % 칸 정리 — 5곳 + 예상수익은 % 칸이 없고(금액만), 입찰가·취득세 등·부동산중개수수료·지출 계 4곳은 % 칸이 있어야 한다
    px = r.get("pctExists") or {}
    for k in ("deliv", "repair", "int", "take", "other"):
        if px.get(k):
            out.append(("5곳 % 없음", "«%s» 줄에 오른쪽 %% 칸이 아직 있습니다 — 금액만 표시해야 합니다" % k))
    if px.get("profit"):
        out.append(("예상수익 % 삭제", "«profit» 줄(③ 예상수익)에 오른쪽 % 칸이 남아 있습니다 — 예상 수익 금액만 표시해야 합니다"))
    for k in ("bid", "tax", "comm", "total"):
        if not px.get(k):
            out.append(("4곳 % 유지", "«%s» 줄의 오른쪽 %% 칸이 없습니다" % k))
    for k in ("delivp", "repairp", "takep", "otherp", "intp"):
        if r.get(k) is not None:
            out.append(("5곳 % 없음", "%s 칸이 아직 있습니다(«%s»)" % (k, r.get(k))))
    # 기본 상태 — 2025타경22180 (단독주택 · 감정가 320,510,000 · 최저매각가 224,360,000)
    # 입찰가가 공란일 때는 취득세 등 금액·% 모두 공란(placeholder «금액»/«%»), 기본값 딱지·⚠ 숨김
    exp = {
        "sale": "320,510,000", "bid": "", "bidp": "", "tax": "", "taxp": "",
        "deliv": "", "repair": "", "comm": "", "commp": "",
        "take": "0", "other": "0",
        "int": "—", "total": "—", "totalp": "—", "profit": "—", "profitp": None,
        "loan": "", "loanp": "", "rate": "", "yearint": "—", "equity": "—", "profit2": "—",
        "roi": "—", "roi3": "—", "roi6": "—", "roi12": "—",
        "cap": "② 예상수익 (1년 이자 반영)",
    }
    for k, want in exp.items():
        got = r.get(k)
        if got != want:
            out.append(("기본값", "%s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, got)))
    if r.get("taxBadgeVis") is not False:
        out.append(("입찰가 공란", "입찰가가 공란일 때 취득세 등 «기본값» 딱지·⚠ 가 숨겨져 있어야 하는데 보입니다(%s)" % r.get("taxBadgeVis")))
    if r.get("taxBtnVis") is not False:
        out.append(("입찰가 공란", "입찰가가 공란일 때 취득세 등 ⚠ 단추가 숨겨져 있어야 하는데 보입니다(%s)" % r.get("taxBtnVis")))
    if r.get("on") != [12]:
        out.append(("기본값", "처음 선택된 투자 기간 버튼이 1년이 아닙니다(%s)" % r.get("on")))
    if "금액" not in (r.get("bidPh") or ""):
        out.append(("입찰가 공란", "입찰가 칸에 placeholder(«금액»)가 없습니다: %s" % r.get("bidPh")))
    if "is-def" in (r.get("taxDefCls") or ""):
        out.append(("입찰가 공란", "입찰가가 공란일 때 취득세 등 칸이 «기본값(회색 is-def)»으로 표시됐습니다: %s" % r.get("taxDefCls")))
    for k, want in {"taxPh": "금액", "taxpPh": ""}.items():
        if r.get(k) != want:
            out.append(("입찰가 공란", "입찰가가 공란일 때 %s placeholder 가 «%s»이어야 하는데 «%s»입니다" % (k, want, r.get(k))))
    if "is-def" not in (r.get("saleDefCls") or ""):
        out.append(("기본값 표시", "처음 예상매도가 칸이 «기본값(회색 is-def)»으로 표시되지 않았습니다: %s" % r.get("saleDefCls")))
    if "대출이자" not in (r.get("loanTitle") or ""):
        out.append(("대출이자", "오른쪽 위 박스 제목이 «[대출이자]»가 아닙니다: %s" % r.get("loanTitle")))
    if "투자 수익률" not in (r.get("roiTitle") or "") or "세전 기준" not in (r.get("roiTitle") or ""):
        out.append(("투자 수익률", "오른쪽 아래 박스 제목이 «[투자 수익률] (세전 기준)»가 아닙니다: %s" % r.get("roiTitle")))
    # 대출이자 — 다른 항목과 같은 일반 글자색(빨간색 금지)
    ci, cb = r.get("colorInt"), r.get("colorBid")
    if not ci or ci != cb:
        out.append(("색깔", "왼쪽 «대출이자» 글자색(%s)이 다른 항목 «입찰가»(%s)와 다릅니다" % (ci, cb)))
    if _sim_reddish(ci) or _sim_reddish(r.get("colorLoanTitle")):
        out.append(("색깔", "«대출이자»(왼쪽 %s / 오른쪽 제목 %s)에 빨간 글자가 남아 있습니다" % (ci, r.get("colorLoanTitle"))))
    if _sim_reddish(r.get("colorLoanTitle")) or (r.get("colorLoanTitle") and r.get("colorRoiTitle") and r.get("colorLoanTitle") != r.get("colorRoiTitle")):
        out.append(("색깔", "오른쪽 «[대출이자]» 제목 색(%s)이 «[투자 수익률]» 제목(%s)과 다릅니다" % (r.get("colorLoanTitle"), r.get("colorRoiTitle"))))
    for red in (r.get("reds") or [])[:3]:
        out.append(("색깔", "Ⅲ 구역 빨간 글자가 경고 밖에 %d곳: %s" % (len(r.get("reds") or []), red)))
    # 빨간 깜빡임 경고 — 입찰가 공란 상태에서는 취득세 등 경고(⚠·기본값 딱지)는 숨김, 왼쪽 카드 전체 경고만 보임
    if not _sim_blink_on(r.get("blinkWarn")):
        out.append(("깜빡임", "왼쪽 카드 전체 경고(⚠)에 깜빡임이 없습니다(animation-name=%s)" % r.get("blinkWarn")))
    if not _sim_reddish(r.get("warnBtnColor")):
        out.append(("경고 색", "전체 경고 ⚠ 가 빨간색이 아닙니다(%s)" % r.get("warnBtnColor")))
    if not (r.get("redsOk") or []):
        out.append(("경고 색", "Ⅲ 구역에 빨간 경고 표시가 하나도 없습니다"))
    if r.get("taxBubKey") != "sim_tax":
        out.append(("말풍선", "취득세 등 경고 ⚠ 에 말풍선 연결(data-bub)이 없습니다(%s)" % r.get("taxBubKey")))
    if r.get("warnBubKey") != "sim_warn":
        out.append(("말풍선", "전체 경고 ⚠ 에 말풍선 연결(data-bub)이 없습니다(%s)" % r.get("warnBubKey")))
    wt = r.get("warnText") or ""
    for tok in ("기본값", "실제와 다를 수", "확인 후 고쳐"):
        if tok not in wt:
            out.append(("전체 경고", "왼쪽 카드 전체 경고 글씨에 «%s»가 없습니다: %s" % (tok, wt[:60])))
    # 왼쪽·오른쪽 박스 높이
    lh, rh = r.get("leftH"), r.get("rightH")
    if lh is None or rh is None:
        out.append(("높이", "왼쪽·오른쪽 박스 높이를 재지 못했습니다(%s / %s)" % (lh, rh)))
    elif abs(lh - rh) > 1.5:
        out.append(("높이", "왼쪽 박스 높이 %.1fpx 가 오른쪽 박스 %.1fpx 와 %+.1fpx 어긋납니다(1400)" % (lh, rh, lh - rh)))
    return out


def _sim_flow_probs(f):
    """입찰가 입력 → 취득세 재계산 · 3/6/12개월 · 금액↔% 쌍방향 · 공란 처리 — 문제 목록."""
    out = []
    def chk(tag, got, want, key):
        if got != want:
            out.append((tag, "%s 가 «%s»이어야 하는데 «%s»입니다" % (key, want, got)))
    def has(tag, got, needle, key):
        if needle not in (got or ""):
            out.append((tag, "%s 에 «%s»가 없습니다: %s" % (key, needle, (got or "")[:80])))

    for k, v in f.items():
        if isinstance(v, dict) and v.get("nan"):
            out.append(("깨진 값", "%s 상태에서 화면에 NaN·Infinity·undefined 가 보입니다" % k))

    m3 = f.get("m3") or {}
    for k, want in {"on": [3], "int": "—", "roi": "—", "roi3": "—", "cap": "② 예상수익 (3개월 이자 반영)"}.items():
        chk("3개월 클릭", m3.get(k), want, k)
    chk("3개월 클릭", (m3.get("tax")), "", "입찰가 공란 시 취득세 등 공란 유지")
    m12 = f.get("m12") or {}
    for k, want in {"on": [12], "roi": "—", "cap": "② 예상수익 (1년 이자 반영)"}.items():
        chk("1년 클릭", m12.get(k), want, k)
    b6 = f.get("back6") or {}
    for k, want in {"on": [6], "cap": "② 예상수익 (6개월 이자 반영)"}.items():
        chk("6개월 클릭", b6.get(k), want, k)

    # 입찰가 80,000,000 — 6억 이하 1% → 취득세 800,000 + 지방교육세 80,000 = 880,000
    d = f.get("b80") or {}
    for k, want in {"bidp": "25.0", "tax": "880,000", "taxp": "1.1", "total": "80,880,000", "totalp": "25.2",
                    "profit": "239,630,000", "profitp": None, "equity": "80,880,000", "profit2": "239,630,000",
                    "roi": "296.3", "roi3": "296.3%", "roi6": "296.3%", "roi12": "296.3%"}.items():
        chk("입찰가 8천만", d.get(k), want, k)
    has("입찰가 8천만", d.get("taxDef"), "is-def", "입찰가에 따른 취득세 등은 기본값(회색)")
    chk("입찰가 8천만", d.get("taxBadge"), True, "입찰가 8천만 뒤 취득세 등 기본값 딱지")
    chk("입찰가 8천만", d.get("taxBtnVis"), True, "입찰가 입력 뒤 취득세 등 ⚠ 단추(보임)")
    if not _sim_blink_on(d.get("blinkTax")):
        out.append(("깜빡임", "입찰가 입력 뒤 취득세 등 ⚠ 표시에 깜빡임이 없습니다(animation-name=%s)" % d.get("blinkTax")))
    if not _sim_blink_on(d.get("blinkBadge")):
        out.append(("깜빡임", "입찰가 입력 뒤 취득세 등 «기본값» 딱지에 깜빡임이 없습니다(animation-name=%s)" % d.get("blinkBadge")))
    if not _sim_reddish(d.get("taxBtnColor")):
        out.append(("경고 색", "입찰가 입력 뒤 취득세 등 경고 ⚠ 가 빨간색이 아닙니다(%s)" % d.get("taxBtnColor")))

    # 입찰가 700,000,000 — 6억 초과~9억 이하 누진세율 1.6667% → 11,666,667 + 1,166,667 = 12,833,334
    # 오른쪽 % 는 입찰가 기준 실제 세율 12,833,334 ÷ 700,000,000 = 1.83% → «1.8»
    d = f.get("b7") or {}
    for k, want in {"bidp": "218.4", "tax": "12,833,334", "taxp": "1.8", "total": "712,833,334",
                    "profit": "-392,323,334", "equity": "712,833,334", "roi": "-55.0"}.items():
        chk("입찰가 7억(누진세율)", d.get(k), want, k)
    has("입찰가 7억", d.get("taxDef"), "is-def", "취득세 등 기본값(회색)")

    # 입찰가 1,000,000,000 — 9억 초과 3% → 30,000,000 + 3,000,000 = 33,000,000 · 세율 3.3%
    d = f.get("b10") or {}
    for k, want in {"bidp": "312.0", "tax": "33,000,000", "taxp": "3.3", "total": "1,033,000,000",
                    "profit": "-712,490,000"}.items():
        chk("입찰가 10억(3%%)", d.get(k), want, k)

    # 입찰가 지우면 취득세 등 금액·% 도 다시 공란으로 돌아가고(기본값 딱지·⚠ 숨김), 값은 '—'
    d = f.get("bBlank") or {}
    for k, want in {"bid": "", "bidp": "", "tax": "", "taxp": "", "total": "—", "totalp": "—",
                    "profit": "—", "profitp": None, "equity": "—", "profit2": "—", "roi": "—",
                    "roi3": "—", "roi6": "—", "roi12": "—"}.items():
        chk("입찰가 공란", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("입찰가 공란", "입찰가를 지운 뒤 취득세 등 칸에 기본값(회색 is-def) 표시가 남아 있습니다: %s" % d.get("taxDef")))
    chk("입찰가 공란", d.get("taxBadge"), False, "입찰가를 지우면 취득세 등 «기본값» 딱지(숨김)")
    chk("입찰가 공란", d.get("taxBtnVis"), False, "입찰가를 지우면 취득세 등 ⚠ 단추(숨김)")
    d = f.get("bBlankBlur") or {}
    chk("입찰가 공란", d.get("bid"), "", "blur 뒤에도 빈칸 유지")
    if not (f.get("bBlankPh") or ""):
        out.append(("입찰가 공란", "입찰가 칸 placeholder 가 없습니다"))

    # 입찰가 공란 상태에서 취득세 칸을 직접 고쳐도 NaN·Infinity 없이 안전
    d = f.get("taxAmtBlank") or {}
    for k, want in {"bid": "", "tax": "1000000", "taxp": "", "total": "—", "profit": "—"}.items():
        chk("입찰가 공란 + 취득세 금액 직접", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("입찰가 공란 + 취득세 금액 직접", "입찰가 공란 중 직접 넣은 취득세에 기본값(회색 is-def) 표시가 붙었습니다: %s" % d.get("taxDef")))
    chk("입찰가 공란 + 취득세 금액 직접", d.get("taxBadge"), False, "입찰가 공란 중 직접 넣은 취득세 «기본값» 딱지(숨김)")
    d = f.get("taxAmtBlankClear") or {}
    for k, want in {"tax": "", "taxp": ""}.items():
        chk("입찰가 공란 + 취득세 금액 지움", d.get(k), want, k)
    d = f.get("taxPctBlank") or {}
    for k, want in {"bid": "", "tax": "", "taxp": "8.4", "total": "—"}.items():
        chk("입찰가 공란 + 취득세 % 직접", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("입찰가 공란 + 취득세 % 직접", "입찰가 공란 중 직접 넣은 %에 기본값(회색 is-def) 표시가 붙었습니다: %s" % d.get("taxDef")))
    chk("입찰가 공란 + 취득세 % 직접", d.get("taxBadge"), False, "입찰가 공란 중 직접 넣은 % «기본값» 딱지(숨김)")
    d = f.get("taxPctBlankRender") or {}
    chk("입찰가 공란 + 취득세 % 직접", d.get("tax"), "", "입찰가 공란 중 % 직접 입력 뒤 다시 그려도 취득세 금액은 공란")
    chk("입찰가 공란 + 취득세 % 직접", d.get("nan"), False, "취득세 % 직접 입력 뒤 NaN 없음")
    # 그 뒤 입찰가를 입력하면 새 입찰가 기준 기본 세율·금액으로 다시 계산되고 딱지·⚠ 표시
    d = f.get("bidAfterBlankEdit") or {}
    for k, want in {"bid": "80000000", "tax": "880,000", "taxp": "1.1", "total": "80,880,000"}.items():
        chk("공란 중 직접 고친 뒤 입찰가 입력", d.get(k), want, k)
    has("공란 중 직접 고친 뒤 입찰가 입력", d.get("taxDef"), "is-def", "새 입찰가 기준 기본값(회색)")
    chk("공란 중 직접 고친 뒤 입찰가 입력", d.get("taxBadge"), True, "다시 계산된 «기본값» 딱지(보임)")
    d = f.get("blankAfterBidEdit") or {}
    for k, want in {"bid": "", "tax": "", "taxp": ""}.items():
        chk("입찰가 다시 지움", d.get(k), want, k)
    chk("입찰가 다시 지움", d.get("taxBadge"), False, "입찰가를 다시 지우면 «기본값» 딱지(숨김)")

    # 취득세 등 직접 고침 → 다른 칸을 고쳐도 유지, 입찰가를 바꾸면 다시 계산
    # 오른쪽 % 는 입찰가 80,000,000 기준 1,000,000 ÷ 80,000,000 = 1.25% → «1.3»
    d = f.get("taxEdit") or {}
    for k, want in {"bid": "80,000,000", "tax": "1000000", "taxp": "1.3", "total": "81,000,000", "profit": "239,510,000"}.items():
        chk("취득세 직접 고침", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("취득세 직접 고침", "손으로 고친 취득세에 기본값(회색 is-def) 표시가 남아 있습니다"))
    chk("취득세 직접 고침", d.get("taxBadge"), False, "손으로 고친 취득세 등 «기본값» 딱지(숨김)")
    d = f.get("taxEditDeliv") or {}
    for k, want in {"tax": "1,000,000", "taxp": "1.3", "deliv": "1000000", "total": "82,000,000", "profit": "238,510,000"}.items():
        chk("다른 칸 고침", d.get(k), want, k)
    chk("다른 칸 고침", d.get("taxBadge"), False, "다른 칸을 고쳐도 취득세 등 딱지(숨김 유지)")
    d = f.get("b7AfterEdit") or {}
    for k, want in {"tax": "12,833,334", "taxp": "1.8", "total": "713,833,334"}.items():
        chk("직접 고친 뒤 입찰가 변경", d.get(k), want, k)
    has("직접 고친 뒤 입찰가 변경", d.get("taxDef"), "is-def", "다시 계산된 취득세 등 기본값(회색)")
    chk("직접 고친 뒤 입찰가 변경", d.get("taxBadge"), True, "입찰가를 바꾸면 돌아오는 «기본값» 딱지")

    d = f.get("re80") or {}
    for k, want in {"bid": "80,000,000", "tax": "880,000", "taxp": "1.1", "deliv": "", "total": "80,880,000"}.items():
        chk("다시 입찰가 8천만", d.get(k), want, k)

    # 대출금액 · 연이율 · 기간
    d = f.get("loan50") or {}
    for k, want in {"loan": "50000000", "loanp": "62.5", "yearint": "—", "int": "—", "equity": "30,880,000", "roi": "776.0"}.items():
        chk("대출금액 5천만", d.get(k), want, k)
    d = f.get("loanPct75") or {}
    for k, want in {"loan": "60,000,000", "loanp": "75", "equity": "20,880,000", "roi": "1147.7"}.items():
        chk("대출 % 75", d.get(k), want, k)
    d = f.get("rate45") or {}
    for k, want in {"rate": "4.5", "yearint": "2,700,000", "int": "1,350,000",
                    "total": "82,230,000", "totalp": "25.7", "profit": "238,280,000", "profitp": None,
                    "equity": "22,230,000", "roi": "1071.9"}.items():
        chk("연이율 4.5", d.get(k), want, k)
    chk("연이율 4.5", d.get("intp"), None, "대출이자 줄 오른쪽 % 없음")
    d = f.get("rate45m3") or {}
    for k, want in {"on": [3], "int": "675,000", "total": "81,555,000", "profit": "238,955,000",
                    "equity": "21,555,000", "roi": "1108.6"}.items():
        chk("연이율 4.5 · 3개월", d.get(k), want, k)
    d = f.get("rate45m6") or {}
    for k, want in {"on": [6], "int": "1,350,000", "roi": "1071.9"}.items():
        chk("연이율 4.5 · 6개월", d.get(k), want, k)

    # 금액↔% 쌍방향 — 취득세 등 % 는 과세표준(입찰가 80,000,000) 기준 세율
    # 10% → 80,000,000 × 10% = 8,000,000
    d = f.get("taxPct10") or {}
    for k, want in {"bid": "80,000,000", "tax": "8,000,000", "taxp": "10", "total": "89,350,000", "totalp": "27.9",
                    "profit": "231,160,000", "profitp": None, "equity": "29,350,000", "roi": "787.6"}.items():
        chk("취득세 %→금액(10%)", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("취득세 %→금액(10%)", "손으로 %를 넣은 취득세에 기본값(회색) 표시가 남아 있습니다"))
    chk("취득세 %→금액(10%)", d.get("taxBadge"), False, "손으로 %를 넣으면 «기본값» 딱지(숨김)")
    # 8.4% (다주택·법인 예시) → 80,000,000 × 8.4% = 6,720,000
    d = f.get("taxPct84") or {}
    for k, want in {"bid": "80,000,000", "tax": "6,720,000", "taxp": "8.4", "total": "88,070,000", "totalp": "27.5",
                    "profit": "232,440,000", "profitp": None, "equity": "28,070,000", "roi": "828.1"}.items():
        chk("취득세 %→금액(8.4%)", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("취득세 %→금액(8.4%)", "손으로 8.4%를 넣은 취득세에 기본값(회색) 표시가 남아 있습니다"))
    chk("취득세 %→금액(8.4%)", d.get("taxBadge"), False, "8.4% 입력 뒤 «기본값» 딱지(숨김)")
    # 입찰가를 바꾸면 손으로 넣은 세율을 버리고 새 입찰가 기준 기본 세율로 다시 계산
    d = f.get("b7Reset") or {}
    for k, want in {"bid": "700000000", "tax": "12,833,334", "taxp": "1.8", "total": "714,183,334"}.items():
        chk("입찰가 변경 후 기본 세율 복귀", d.get(k), want, k)
    has("입찰가 변경 후 기본 세율 복귀", d.get("taxDef"), "is-def", "입찰가 변경 뒤 기본값(회색)")
    chk("입찰가 변경 후 기본 세율 복귀", d.get("taxBadge"), True, "입찰가 변경 뒤 «기본값» 딱지(다시 보임)")
    # 12.4% (법인 중과 예시) → 700,000,000 × 12.4% = 86,800,000
    d = f.get("taxPct124") or {}
    for k, want in {"bid": "700,000,000", "tax": "86,800,000", "taxp": "12.4", "total": "788,150,000",
                    "profit": "-467,640,000", "equity": "728,150,000", "roi": "-64.2"}.items():
        chk("취득세 %→금액(12.4%)", d.get(k), want, k)
    chk("취득세 %→금액(12.4%)", d.get("taxBadge"), False, "12.4% 입력 뒤 «기본값» 딱지(숨김)")
    d = f.get("back80AfterPct") or {}
    for k, want in {"bid": "80000000", "tax": "880,000", "taxp": "1.1", "total": "82,230,000"}.items():
        chk("입찰가 8천만으로 복귀", d.get(k), want, k)
    has("입찰가 8천만으로 복귀", d.get("taxDef"), "is-def", "입찰가 복귀 뒤 기본값(회색)")
    d = f.get("taxAmt2") or {}
    for k, want in {"tax": "2000000", "taxp": "2.5", "total": "83,350,000", "profit": "237,160,000", "roi": "1015.7"}.items():
        chk("취득세 금액→%", d.get(k), want, k)
    chk("취득세 금액→%", d.get("taxBadge"), False, "금액을 직접 고치면 «기본값» 딱지(숨김)")
    d = f.get("sale200") or {}
    for k, want in {"bidp": "40.0", "taxp": "2.5", "loanp": "75.0", "total": "83,350,000",
                    "totalp": "41.7", "profit": "116,650,000", "profitp": None, "roi": "499.6"}.items():
        chk("예상매도가 2억", d.get(k), want, k)
    chk("예상매도가 2억", d.get("intp"), None, "예상매도가를 바꿔도 대출이자 줄 오른쪽 % 없음")
    d = f.get("delivSet") or {}
    for k, want in {"deliv": "500000", "total": "83,850,000", "profit": "116,150,000"}.items():
        chk("인도비용 입력", d.get(k), want, k)
    chk("인도비용 입력", d.get("delivp"), None, "인도비용 오른쪽 % 없음")
    d = f.get("delivBlank") or {}
    for k, want in {"deliv": "", "total": "83,350,000", "profit": "116,650,000"}.items():
        chk("인도비용 공란", d.get(k), want, k)
    chk("인도비용 공란", d.get("delivp"), None, "인도비용 오른쪽 % 없음")
    d = f.get("taxBlank") or {}
    for k, want in {"tax": "", "taxp": "", "total": "81,350,000", "profit": "118,650,000"}.items():
        chk("취득세 공란", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("취득세 공란", "손으로 지운 취득세에 기본값(회색) 표시가 남아 있습니다"))
    d = f.get("allBlank") or {}
    for k, want in {"bid": "", "bidp": "", "tax": "", "taxp": "", "total": "—", "profit": "—",
                    "roi": "—", "equity": "—", "yearint": "2,700,000", "int": "—"}.items():
        chk("입찰가 공란 복귀", d.get(k), want, k)
    if "is-def" in (d.get("taxDef") or ""):
        out.append(("입찰가 공란 복귀", "입찰가를 지운 뒤 취득세 등 칸에 기본값(회색 is-def) 표시가 남아 있습니다: %s" % d.get("taxDef")))
    chk("입찰가 공란 복귀", d.get("taxBadge"), False, "입찰가를 지우면 «기본값» 딱지(숨김)")
    chk("입찰가 공란 복귀", d.get("taxBtnVis"), False, "입찰가를 지우면 취득세 등 ⚠ 단추(숨김)")
    chk("입찰가 공란 복귀", (f.get("allBlankBlur") or {}).get("bid"), "", "blur 뒤 빈칸 유지")

    # 말풍선
    chk("말풍선", f.get("bubKey"), "sim_tax", "취득세 등 말풍선 열림")
    bt = f.get("bubTax") or ""
    for tok in ("취득세 등", "기본값", "다주택", "법인", "특별감면", "입력한 입찰가 80,000,000원", "85㎡", "0.2%", "합계 1.1%", "직접 넣어", "확정된 금액이 아니고"):
        if tok not in bt:
            out.append(("말풍선", "취득세 등 말풍선 글씨에 «%s»가 없습니다: %s" % (tok, bt[:100])))
    if "최저매각가" in bt:
        out.append(("말풍선", "취득세 등 말풍선에 «최저매각가» 표현이 남아 있습니다: %s" % bt[:100]))
    wt = f.get("bubWarn") or ""
    for tok in ("기본값", "회색 숫자", "확인 후 고쳐"):
        if tok not in wt:
            out.append(("말풍선", "전체 경고 말풍선 글씨에 «%s»가 없습니다: %s" % (tok, wt[:100])))

    # 입찰가를 넣은 뒤에도 왼쪽·오른쪽 높이 일치
    lh, rh = f.get("hLeftBid"), f.get("hRightBid")
    if lh is not None and rh is not None and abs(lh - rh) > 1.5:
        out.append(("높이", "입찰가 입력 뒤 왼쪽 박스 %.1fpx 와 오른쪽 박스 %.1fpx 가 %+.1fpx 어긋납니다" % (lh, rh, lh - rh)))
    return out


def _sim_geo_probs(tag, g):
    """겹침·넘침·글자 잘림 — 문제 목록."""
    out = []
    if g.get("err"):
        return [("배치", "[%s] %s" % (tag, g["err"]))]
    if g.get("docSW", 0) > g.get("docCW", 0) + 1:
        out.append(("넘침", "[%s] 화면에서 가로로 넘칩니다(문서 %d > 창 %d)" % (tag, g["docSW"], g["docCW"])))
    for o in (g.get("overlaps") or [])[:5]:
        out.append(("겹침", "[%s] 칸끼리 겹칩니다: %s" % (tag, o)))
    for o in (g.get("outside") or [])[:5]:
        out.append(("넘침", "[%s] 칸 밖으로 넘칩니다: %s" % (tag, o)))
    for c in (g.get("clip") or [])[:5]:
        out.append(("잘림", "[%s] 글자가 칸에 잘립니다: %s" % (tag, c)))
    L = g.get("layout") or {}
    if L.get("sh") and L.get("sim") and L["sh"]["b"] > L["sim"]["t"] + 1:
        out.append(("겹침", "[%s] 제목과 계산기 윗변이 겹칩니다" % tag))
    if tag == "PC":
        if not (L.get("left") and L.get("loan") and L["loan"]["l"] >= L["left"]["r"] - 1):
            out.append(("배치", "[%s] 왼쪽 표와 오른쪽 [대출이자] 박스가 나란히 있지 않습니다" % tag))
        if L.get("left") and L.get("right") and abs(L["left"]["h"] - L["right"]["h"]) > 1.5:
            out.append(("높이", "[%s] 왼쪽 박스 높이 %.1fpx 가 오른쪽 박스 %.1fpx 와 %+.1fpx 어긋납니다" % (tag, L["left"]["h"], L["right"]["h"], L["left"]["h"] - L["right"]["h"])))
    else:
        if not (L.get("left") and L.get("loan") and L["loan"]["t"] >= L["left"]["b"] - 1):
            out.append(("배치", "[%s] 왼쪽 표 아래에 [대출이자] 박스가 이어지지 않습니다" % tag))
        if not (L.get("loan") and L.get("roi") and L["roi"]["t"] >= L["loan"]["b"] - 1):
            out.append(("배치", "[%s] [대출이자] 아래에 [투자 수익률] 박스가 이어지지 않습니다" % tag))
    return out


def search_incomeCalc(ctx):
    """Ⅲ. 예상수익 분석 — 제목·「취득세 등」·% 칸 정리(5곳 없음·4곳 유지)·입찰가 공란 시 취득세 등 금액·% 공란(딱지·⚠ 숨김)·입찰가 입력 시 입력한 입찰가 기준 자동 계산(기본값 회색·빨간 깜빡임 딱지)·% 직접 입력 시 입찰가×세율 재계산·직접 고치면 기본값 딱지 해제·입찰가 변경 시 기본 세율 복귀·지우면 다시 공란·박스 높이·3/6/12개월·겹침 0을 잰다."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    if _SIM_BAD_LABEL in raw:
        out.append(("명칭", "«취·등록세»가 파일에 %d곳 남아 있습니다 — «취득세 등»으로 바꿔야 합니다" % raw.count(_SIM_BAD_LABEL)))
    if "없으면 최저매각가" in raw:
        out.append(("최저매각가 기준 제거", "«없으면 최저매각가» 표현이 파일에 %d곳 남아 있습니다 — «입력한 입찰가 기준»으로 바꿔야 합니다" % raw.count("없으면 최저매각가")))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("계산기", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    sp = None
    hp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        ok = pg.evaluate(_LED_OPEN_JS)
        if ok != "ok":
            return out + [("계산기", "2025타경22180 화면을 열지 못했습니다(%s)" % ok)]
        pg.wait_for_timeout(60)
        r = pg.evaluate(_SIM_READ_JS)
        out.extend(_sim_default_probs(r))
        if not r.get("err"):
            f = pg.evaluate(_SIM_FLOW_JS)
            out.extend(_sim_flow_probs(f))
            g = pg.evaluate(_SIM_GEO_JS)
            out.extend(_sim_geo_probs("PC", g))
            if not g.get("err"):
                _note(ctx, "Ⅲ. 예상수익 분석(PC 1400): 기본 — 예상매도가 320,510,000(감정가) · 입찰가 공란 · 취득세 등 공란(금액·%% 빈칸, placeholder 금액·%%, ⚠·기본값 딱지 숨김) · 5곳 %% 칸 없음 · 4곳 %% 칸 유지 · 인수금 0 · 지출 계/예상수익 '—' · 빨간 깜빡임 경고(전체) · 왼쪽 %.1fpx = 오른쪽 %.1fpx · 겹침 %d · 넘침 %d · 잘림 %d · 가로넘침 %d"
                      % (r.get("leftH") or 0, r.get("rightH") or 0, len(g.get("overlaps") or []), len(g.get("outside") or []), len(g.get("clip") or []), max(0, g.get("docSW", 0) - g.get("docCW", 0))))
            if errs:
                out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        pg.close()
        pg = None

        # 1024px — 왼쪽·오른쪽 박스 높이 확인
        hp = _BROWSER.new_page(viewport={"width": 1024, "height": 900})
        hp.goto(url, wait_until="load")
        hp.wait_for_timeout(100)
        okh = hp.evaluate(_LED_OPEN_JS)
        if okh == "ok":
            hp.wait_for_timeout(50)
            h = hp.evaluate(_SIM_H1024_JS)
            if h.get("err"):
                out.append(("높이", "[1024] %s" % h["err"]))
            else:
                if abs(h["leftH"] - h["rightH"]) > 1.5:
                    out.append(("높이", "[1024] 왼쪽 박스 높이 %.1fpx 가 오른쪽 박스 %.1fpx 와 %+.1fpx 어긋납니다" % (h["leftH"], h["rightH"], h["leftH"] - h["rightH"])))
                _note(ctx, "Ⅲ. 예상수익 분석(PC 1024): 왼쪽 박스 %.1fpx · 오른쪽 박스 %.1fpx · 차이 %+.1fpx" % (h["leftH"], h["rightH"], h["leftH"] - h["rightH"]))
        hp.close()
        hp = None

        # 비주택(인천 2025타경1422 · 근린상가) — 주택 외 4% + 지방교육세 0.4%
        sp = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        serrs = []
        sp.on("console", lambda m: serrs.append(m.text) if m.type == "error" else None)
        sp.on("pageerror", lambda e: serrs.append("pageerror: " + str(e)))
        sp.goto(url, wait_until="load")
        sp.wait_for_timeout(100)
        oks = sp.evaluate("""() => {
            try {
                if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
                var c = CASES.find(function (x) { return x.id === '2025타경1422' && x.court === '인천지방법원'; });
                if (!c) return 'case_not_found';
                state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
                document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
                return 'ok';
            } catch (e) { return 'err:' + String(e).slice(0, 120); }
        }""")
        if oks == "ok":
            sp.wait_for_timeout(60)
            nh = sp.evaluate(_SIM_NONHOUSE_JS)
            for k, want in {"sale": "280,000,000", "tax": "", "taxp": "", "take": "0", "badge": False,
                            "taxAfterBid": "22,000,000", "taxpAfterBid": "4.4", "badgeAfterBid": True, "pct5": 0, "int": "—",
                            "total": "522,000,000", "profit": "-242,000,000"}.items():
                if nh.get(k) != want:
                    out.append(("비주택(근린상가)", "%s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, nh.get(k))))
            bt = nh.get("bubTax") or ""
            for tok in ("주택 아님", "4%", "0.4%", "합계 4.4%", "기본값", "입력한 입찰가 500,000,000원"):
                if tok not in bt:
                    out.append(("비주택(근린상가)", "말풍선 글씨에 «%s»가 없습니다: %s" % (tok, bt[:100])))
            if "최저매각가" in bt:
                out.append(("비주택(근린상가)", "말풍선에 «최저매각가» 표현이 남아 있습니다: %s" % bt[:100]))
            if serrs:
                out.append(("콘솔", "비주택 화면 브라우저 오류 %d건 — %s" % (len(serrs), str(serrs[0])[:80])))
            _note(ctx, "Ⅲ. 예상수익 분석(비주택 2025타경1422 근린상가): 기본 — 예상매도가 280,000,000 · 입찰가 공란 → 취득세 등 공란(⚠·기본값 딱지 숨김) · 인수금 0(임차인 0명 — 법원 원본) · 입찰가 5억 → 취득세 등 22,000,000(입력한 입찰가 기준 세율 4.4%, 딱지 보임) · 5곳 % 칸 없음")
        else:
            out.append(("비주택(근린상가)", "2025타경1422 사건을 열지 못했습니다(%s)" % oks))
        sp.close()
        sp = None

        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m: merrs.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda e: merrs.append("pageerror: " + str(e)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(110)
        okm = mp.evaluate(_LED_OPEN_JS)
        if okm != "ok":
            out.append(("모바일", "2025타경22180 화면을 열지 못했습니다(%s)" % okm))
        else:
            mp.wait_for_timeout(60)
            mr = mp.evaluate(_SIM_READ_JS)
            if mr.get("err"):
                out.append(("모바일", mr["err"]))
            else:
                if mr.get("bid") != "" or mr.get("tax") != "" or mr.get("taxp") != "" or mr.get("roi") != "—":
                    out.append(("모바일", "모바일 기본 상태가 다릅니다(입찰가 «%s» · 취득세 «%s» · 세율 «%s» · 수익률 «%s»)" % (mr.get("bid"), mr.get("tax"), mr.get("taxp"), mr.get("roi"))))
                mg = mp.evaluate(_SIM_GEO_JS)
                out.extend(_sim_geo_probs("모바일", mg))
                if not mg.get("err"):
                    _note(ctx, "Ⅲ. 예상수익 분석(모바일 390): 폭 %.0fpx · 세로 배치(왼쪽 표→[대출이자]→[투자 수익률]) · 겹침 %d · 넘침 %d · 잘림 %d · 가로넘침 %d"
                          % (mg["layout"]["sec"]["r"] - mg["layout"]["sec"]["l"], len(mg.get("overlaps") or []), len(mg.get("outside") or []), len(mg.get("clip") or []), max(0, mg.get("docSW", 0) - mg.get("docCW", 0))))
            if merrs:
                out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
    except Exception as e:
        out.append(("계산기", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp, sp, hp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out



_RESULT3P6_JS = r"""() => {
  const q = id => document.getElementById(id);
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const txt = el => el ? norm(el.innerText || el.textContent) : null;
  const out = {};
  try {
    const root = document.getElementById('v16-root');
    if (!root) return {err: 'v16-root 없음'};
    const sim = document.getElementById('v16sim');
    if (!sim) return {err: 'v16sim 없음'};
    const set = (id, val) => { const e = q(id); if (!e) throw new Error(id + ' 없음'); e.value = val; e.dispatchEvent(new Event('input', {bubbles: true})); };
    const t = id => { const e = q(id); return e ? norm(e.textContent) : null; };
    const v = id => { const e = q(id); return e ? e.value : null; };
    const onNow = () => [3, 6, 12].filter(p => { const b = q('sim-b' + p); return b && b.classList.contains('is-on'); });
    out.intLabel = norm((document.querySelector('#v16sim-left .v16sim-row[data-f="int"] .v16sim-kl') || {}).textContent);
    out.pb1 = Array.from(document.querySelectorAll('#v16sim .v16sim-pb1')).map(e => norm(e.textContent));
    out.on0 = onNow();
    out.cap0 = t('sim-profcap');
    out.profitPctExists = !!document.getElementById('sim-profit-p');
    out.profitRowPct = !!document.querySelector('#v16sim-profitrow .v16sim-pct');
    out.totalPctExists = !!document.querySelector('#v16sim-totalrow .v16sim-pct');
    out.simText = norm(sim.innerText);
    const cres = document.getElementById('v16sim-cres');
    out.cresText = txt(cres);
    out.custom = !!q('sim-custom');
    out.customPh = q('sim-custom') ? q('sim-custom').placeholder : null;
    set('sim-bid', '256408000'); set('sim-loan-p', '100'); set('sim-rate', '5');
    out.d1 = {int: t('sim-int'), yearint: t('sim-yearint'), roi: t('sim-roi'), cap: t('sim-profcap'), on: onNow(), profit: t('sim-profit'), totalp: t('sim-total-p'), profitPct: t('sim-profit-p')};
    q('sim-b3').click(); out.m3 = {int: t('sim-int'), roi: t('sim-roi'), cap: t('sim-profcap'), on: onNow()};
    q('sim-b6').click(); out.m6 = {int: t('sim-int'), roi: t('sim-roi'), cap: t('sim-profcap')};
    q('sim-b12').click(); out.m12 = {int: t('sim-int'), roi: t('sim-roi'), cap: t('sim-profcap')};
    set('sim-custom', '4'); out.c4 = {int: t('sim-int'), roi: t('sim-roi'), profit: t('sim-profit'), cap: t('sim-profcap'), on: onNow()};
    set('sim-custom', '15개월'); out.c15 = {int: t('sim-int'), roi: t('sim-roi'), cap: t('sim-profcap')};
    set('sim-custom', '2년'); out.c24 = {int: t('sim-int'), roi: t('sim-roi'), cap: t('sim-profcap')};
    set('sim-custom', ''); out.cEmpty = {int: t('sim-int'), cap: t('sim-profcap'), on: onNow()};
    set('sim-custom', '7'); q('sim-b6').click(); out.cResetVal = v('sim-custom'); out.cResetCap = t('sim-profcap');
    const pinEl = q('v16-tbl-pin'), restEl = q('v16-tbl-rest');
    out.pinKeys = pinEl ? Array.from(pinEl.querySelectorAll('.v16-k')).map(e => norm(e.textContent)) : null;
    out.restKeys = restEl ? Array.from(restEl.querySelectorAll('.v16-k')).map(e => norm(e.textContent)) : null;
    const pinWrap = q('v16-pin');
    out.pinPos = pinWrap ? getComputedStyle(pinWrap).position : null;
    const bars = document.getElementById('v15-bars');
    out.barsSummary = bars ? Array.from(bars.querySelectorAll('.b16-srow')).map(e => norm(e.innerText)) : null;
    out.barsSummaryVis = bars ? Array.from(bars.querySelectorAll('.b16-srow')).filter(e => e.getClientRects().length > 0).length : 0;
    const sumBar = e => { const f = e.querySelector('.fill'), tr = e.querySelector('.tr'), p = e.querySelector('.pct'); const fr = f ? f.getBoundingClientRect() : null, trr = tr ? tr.getBoundingClientRect() : null; return {k: e.getAttribute('data-k'), v: Number(e.getAttribute('data-v')), hasFill: !!f, hasTr: !!tr, fillW: fr ? Math.round(fr.width * 10) / 10 : 0, trW: trr ? Math.round(trr.width * 10) / 10 : 0, bg: f ? getComputedStyle(f).backgroundImage : '', pct: p ? norm(p.textContent) : ''}; };
    out.sumBars = bars ? Array.from(bars.querySelectorAll('.b16-srow')).map(sumBar) : null;
    const list = document.getElementById('b16-list');
    const visBars = () => Array.from(document.querySelectorAll('#v16-root .b16-list .v15-bar')).filter(e => e.getClientRects().length > 0).length;
    out.barsClosedVis = visBars();
    out.listOpen0 = list ? list.classList.contains('open') : null;
    out.togExp0 = q('b16-tog') ? q('b16-tog').getAttribute('aria-expanded') : null;
    out.monthBars = bars ? Array.from(bars.querySelectorAll('#b16-list .v15-bar[data-m]')).map(e => ({m: e.getAttribute('data-m'), v: e.getAttribute('data-v'), bg: e.querySelector('.fill') ? getComputedStyle(e.querySelector('.fill')).backgroundImage : '', pct: norm(e.querySelector('.pct').textContent)})) : [];
    const avgRow = bars ? bars.querySelector('#b16-list .v15-bar.b16-avg') : null;
    out.avgRowTxt = avgRow ? norm(avgRow.innerText) : null;
    if (q('b16-tog')) q('b16-tog').click();
    out.barsOpenVis = visBars();
    const avgBar = bars ? bars.querySelector('#b16-list .v15-bar.b16-avg') : null;
    out.avgRowBar = avgBar ? sumBar(avgBar) : null;
    out.barsOpenAll = Array.from(document.querySelectorAll('#v16-root .b16-list .v15-bar')).map(e => norm(e.innerText));
    out.listOpen1 = list ? list.classList.contains('open') : null;
    out.togExp1 = q('b16-tog') ? q('b16-tog').getAttribute('aria-expanded') : null;
    out.togTxt1 = q('b16-tog') ? norm(q('b16-tog').textContent) : null;
    const memo = document.getElementById('v16memo');
    out.memoTxt = txt(memo);
    out.memoBtns = memo ? Array.from(memo.querySelectorAll('button')).map(e => norm(e.textContent)) : [];
    out.memoH = memo ? Math.round(memo.getBoundingClientRect().height * 10) / 10 : null;
    out.memoBtnMaxH = memo ? Math.max(0, ...Array.from(memo.querySelectorAll('button')).map(e => e.getBoundingClientRect().height)) : null;
    out.memoW = memo ? Math.round(memo.getBoundingClientRect().width * 10) / 10 : null;
    out.hasOldAddon = /부가서비스/.test(norm(root.innerText));
    out.hasOldConsult = Array.from(root.querySelectorAll('button')).some(e => norm(e.textContent).includes('상담신청'));
    out.hasOldActbar = !!document.querySelector('#v16-root .v15-actbar');
    out.secV = Array.from(root.querySelectorAll('.v16-sh')).map(e => Array.from(e.children).filter(c => c.tagName === 'SPAN' && !c.classList.contains('sub')).map(c => norm(c.textContent)).join(' '));
    const s4 = q('v16-s4'), s5 = q('v16-s5');
    const sh4 = s4 ? s4.querySelector('.v16-sh') : null;
    const togEl = q('b16-tog');
    out.togInHead = !!(togEl && sh4 && togEl.parentNode === sh4);
    out.togInBars = !!(togEl && bars && bars.contains(togEl));
    out.s4SubTxt = sh4 ? norm((sh4.querySelector('.sub') || {}).textContent || '') : null;
    out.oldSubInRoot = /같은 지역\s*·\s*비슷한 물건\s*·\s*가로 막대/.test(norm(root.innerText));
    out.togTitleGap = (function () { if (!togEl || !sh4) return null; const sp = Array.from(sh4.children).filter(c => c.tagName === 'SPAN' && !c.classList.contains('sub')); if (!sp.length) return null; const r = sp[sp.length - 1].getBoundingClientRect(), tr = togEl.getBoundingClientRect(); return Math.round((tr.left - r.right) * 10) / 10; })();
    out.togSameRow = (function () { if (!togEl || !sh4) return null; const r = sh4.getBoundingClientRect(), tr = togEl.getBoundingClientRect(); return tr.top >= r.top - 1 && tr.bottom <= r.bottom + 2; })();
    out.s5HasHead = !!(s5 && s5.querySelector('.v16-sh'));
    out.s5Text = s5 ? norm(s5.innerText) : null;
    out.s5HasSend = /보내기/.test(s5 ? norm(s5.innerText) : '');
    out.memoBorder = memo ? [getComputedStyle(memo).borderTopWidth, getComputedStyle(memo).borderRightWidth, getComputedStyle(memo).borderBottomWidth, getComputedStyle(memo).borderLeftWidth].join(',') : null;
    out.memoPad = memo ? getComputedStyle(memo).paddingTop : null;
    out.memoBg = memo ? getComputedStyle(memo).backgroundColor : null;
    out.barsChildren = bars ? Array.from(bars.children).map(e => e.id || e.className) : null;
    const foot = s4 ? s4.querySelector('.v15-barfoot') : null;
    out.footText = foot ? norm(foot.innerText) : null;
    const kf = document.getElementById('v16-kfloat');
    out.kf = kf ? {inRoot: !!kf.closest('#v16-root'), txt: norm(kf.innerText), aria: kf.getAttribute('aria-label') || '', pos: getComputedStyle(kf).position, href: kf.getAttribute('href') || '', target: kf.getAttribute('target') || '', top0: Math.round(kf.getBoundingClientRect().top * 10) / 10, right0: Math.round(kf.getBoundingClientRect().right * 10) / 10, left0: Math.round(kf.getBoundingClientRect().left * 10) / 10, w0: Math.round(kf.getBoundingClientRect().width * 10) / 10, h0: Math.round(kf.getBoundingClientRect().height * 10) / 10, fs: getComputedStyle(kf).fontSize} : null;
    out.acN = document.querySelectorAll('#v16-root #v16-ac').length;
    window.scrollTo(0, 700);
    window.dispatchEvent(new Event('scroll'));
    if (kf) {
      out.kfTopScroll = Math.round(kf.getBoundingClientRect().top * 10) / 10;
      out.kfLeftScroll = Math.round(kf.getBoundingClientRect().left * 10) / 10;
      out.kfPosScroll = getComputedStyle(kf).position;
      window.scrollTo(0, 200);
      window.dispatchEvent(new Event('scroll'));
      out.kfTopUp = Math.round(kf.getBoundingClientRect().top * 10) / 10;
      out.kfLeftUp = Math.round(kf.getBoundingClientRect().left * 10) / 10;
      out.kfPosUp = getComputedStyle(kf).position;
      window.scrollTo(0, 700);
    }
    const pinR = q('v16-pin') ? q('v16-pin').getBoundingClientRect() : null;
    out.pinTopScroll = pinR ? Math.round(pinR.top * 10) / 10 : null;
    out.pinCssTop = pinWrap ? (parseFloat(getComputedStyle(pinWrap).top) || 0) : null;
    out.pinIsPin = q('v16-pin') ? q('v16-pin').classList.contains('is-pin') : null;
    window.scrollTo(0, 0);
  } catch (e) { out.err = String(e).slice(0, 200); }
  return out;
}
"""

_RESULT3P6_MOB_JS = r"""() => {
  const q = id => document.getElementById(id);
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const R = e => { const r = e.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; };
  const out = {docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth};
  try {
    const root = document.getElementById('v16-root');
    if (!root) return {err: 'v16-root 없음'};
    const memo = q('v16memo');
    if (memo) {
      const mr = R(memo);
      out.memoH = Math.round(mr.h * 10) / 10;
      out.memoBtns = Array.from(memo.querySelectorAll('button')).map(e => norm(e.textContent));
      out.memoBtnMaxH = Math.max(0, ...Array.from(memo.querySelectorAll('button')).map(e => e.getBoundingClientRect().height));
      out.memoOut = Array.from(memo.querySelectorAll('button')).filter(e => { const r = e.getBoundingClientRect(); return r.right > mr.r + 1 || r.left < mr.l - 1; }).length;
      out.memoSw = memo.scrollWidth; out.memoCw = memo.clientWidth;
    } else out.memoMissing = true;
    const sumBar = e => { const f = e.querySelector('.fill'), tr = e.querySelector('.tr'), p = e.querySelector('.pct'); const fr = f ? f.getBoundingClientRect() : null, trr = tr ? tr.getBoundingClientRect() : null; return {k: e.getAttribute('data-k'), v: Number(e.getAttribute('data-v')), hasFill: !!f, hasTr: !!tr, fillW: fr ? Math.round(fr.width * 10) / 10 : 0, trW: trr ? Math.round(trr.width * 10) / 10 : 0, bg: f ? getComputedStyle(f).backgroundImage : '', pct: p ? norm(p.textContent) : ''}; };
    const sum = q('b16-sum');
    if (sum) { const r = R(sum); out.sumOut = Array.from(sum.querySelectorAll('.b16-srow')).filter(e => { const b = e.getBoundingClientRect(); return b.right > r.r + 1; }).length; out.sumSw = sum.scrollWidth; out.sumCw = sum.clientWidth; out.sumBars = Array.from(sum.querySelectorAll('.b16-srow')).map(sumBar); }
    out.barsClosedVis = Array.from(document.querySelectorAll('#v16-root .b16-list .v15-bar')).filter(e => e.getClientRects().length > 0).length;
    if (q('b16-tog')) q('b16-tog').click();
    out.barsOpenVis = Array.from(document.querySelectorAll('#v16-root .b16-list .v15-bar')).filter(e => e.getClientRects().length > 0).length;
    const avg = document.querySelector('#b16-list .b16-avg');
    if (avg) { out.avgOut = Math.max(0, avg.scrollWidth - avg.clientWidth); out.avgRowBar = sumBar(avg); }
    const cres = q('v16sim-cres');
    if (cres) {
      const cr = R(cres);
      out.cresOut = Array.from(cres.children).filter(e => { const b = e.getBoundingClientRect(); return b.right > cr.r + 1 || b.left < cr.l - 1 || b.bottom > cr.b + 1 || b.top < cr.t - 1; }).length;
      const ci = q('sim-custom');
      out.custom = !!ci; out.customW = ci ? Math.round(ci.getBoundingClientRect().width) : 0;
    }
    const kf = q('v16-kfloat');
    if (kf) {
      const K = () => { const kr = kf.getBoundingClientRect(); const ic = kf.querySelector('.kf-ic'); const ir = ic ? ic.getBoundingClientRect() : null; return {vis: kf.getClientRects().length, l: Math.round(kr.left * 10) / 10, r: Math.round(kr.right * 10) / 10, t: Math.round(kr.top * 10) / 10, b: Math.round(kr.bottom * 10) / 10, w: Math.round(kr.width * 10) / 10, h: Math.round(kr.height * 10) / 10, ih: window.innerHeight, iw: window.innerWidth, pos: getComputedStyle(kf).position, fs: getComputedStyle(kf).fontSize, icW: ir ? Math.round(ir.width * 10) / 10 : 0}; };
      out.kf = K();
      window.scrollTo(0, 600); window.dispatchEvent(new Event('scroll'));
      out.kfScroll = K();
      window.scrollTo(0, 1600); window.dispatchEvent(new Event('scroll'));
      out.kfScroll2 = K();
      window.scrollTo(0, 200); window.dispatchEvent(new Event('scroll'));
      out.kfScrollUp = K();
      window.scrollTo(0, 0); window.dispatchEvent(new Event('scroll'));
    }
    else out.kfMissing = true;
    out.on0 = [3, 6, 12].filter(p => { const b = q('sim-b' + p); return b && b.classList.contains('is-on'); });
    out.pb1 = Array.from(document.querySelectorAll('#v16sim .v16sim-pb1')).map(e => norm(e.textContent));
    out.pinKeys = Array.from(document.querySelectorAll('#v16-tbl-pin .v16-k')).map(e => norm(e.textContent)).slice(-2);
  } catch (e) { out.err = String(e).slice(0, 200); }
  return out;
}
"""


def _bar_stops(style):
    """computed backgroundImage 에서 rgb(...) 색 정지점을 꺼낸다."""
    return [(int(r), int(g), int(b)) for r, g, b in re.findall(r"rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)", style or "")]


def _bar_red(st):
    return bool(st) and max(r - b for r, g, b in st) >= 40


def _bar_blue(st):
    return bool(st) and all(b > g > r for r, g, b in st)


def _bar_purple(st):
    return bool(st) and all(b > r > g for r, g, b in st)


def _bars3p6_probs(tag, sumbars, avgbar):
    """낙찰가율 요약 3줄(최저·최고·평균)의 가로 막대가 값에 비례해 서로 다른지, 색(최저 파랑·최고 빨강·평균 보라)이 맞는지, 아코디언 13번째 평균 칸도 같은 막대·색인지 본다."""
    out = []

    def bad(msg):
        out.append(("3페이지 6건", "[%s] %s" % (tag, msg)))

    if not sumbars or len(sumbars) != 3:
        bad("최저·최고·평균 요약 3줄의 가로 막대 정보가 3줄이 아닙니다(%s)" % (len(sumbars) if sumbars else 0))
        return out
    keys = [b.get("k") for b in sumbars]
    if keys != ["min", "max", "avg"]:
        bad("요약 막대 3줄의 순서가 최저 → 최고 → 평균이 아닙니다(%s)" % keys)
        return out
    for b in sumbars:
        if not b.get("hasFill") or not b.get("hasTr"):
            bad("«%s» 줄에 가로 막대(.tr·.fill)가 없습니다" % b.get("k"))
            continue
        if (b.get("trW") or 0) <= 0 or (b.get("fillW") or 0) <= 0:
            bad("«%s» 줄 가로 막대가 그려지지 않았습니다(트랙 %s · 채움 %s)" % (b.get("k"), b.get("trW"), b.get("fillW")))
        if b.get("pct") != "%s%%" % int(b.get("v") or 0):
            bad("«%s» 줄 %% 숫자가 값과 다릅니다(%s)" % (b.get("k"), b.get("pct")))
    byk = {b.get("k"): b for b in sumbars}
    cols = {k: _bar_stops(byk.get(k, {}).get("bg")) for k in ("min", "max", "avg")}
    if not cols["max"]:
        bad("«최고 낙찰가율» 요약 막대의 색을 읽지 못했습니다")
    elif not _bar_red(cols["max"]):
        bad("요약 3줄 중 «최고 낙찰가율» 막대가 빨간색 계열로 그려지지 않았습니다(R > B 아님 · %s)" % (byk["max"].get("bg") or ""))
    if not cols["min"]:
        bad("«최저 낙찰가율» 요약 막대의 색을 읽지 못했습니다")
    elif not _bar_blue(cols["min"]):
        bad("요약 3줄 중 «최저 낙찰가율» 막대가 파란색 계열로 그려지지 않았습니다(%s)" % (byk["min"].get("bg") or ""))
    if not cols["avg"]:
        bad("«평균 낙찰가율» 요약 막대의 색을 읽지 못했습니다")
    elif not _bar_purple(cols["avg"]):
        bad("요약 3줄 중 «평균 낙찰가율» 막대가 보라색 계열로 그려지지 않았습니다(%s)" % (byk["avg"].get("bg") or ""))
    if cols["max"] and cols["min"] and cols["max"] == cols["min"]:
        bad("«최고 낙찰가율» 막대 색이 «최저 낙찰가율» 막대와 같습니다")
    ok = [b for b in sumbars if (b.get("trW") or 0) > 0 and (b.get("fillW") or 0) > 0]
    if len(ok) == 3:
        ratios = {b["k"]: b["fillW"] / float(b["trW"]) for b in ok}
        mxv = max(b["v"] for b in ok) or 1
        for b in ok:
            exp = b["v"] / float(mxv)
            if abs(ratios[b["k"]] - exp) > 0.02:
                bad("«%s» 막대 너비(%.1f%%)가 값 %d의 비례(%.1f%%)와 어긋납니다" % (b["k"], ratios[b["k"]] * 100, b["v"], exp * 100))
        if not (ratios["min"] < ratios["avg"] < ratios["max"]):
            bad("요약 3줄 막대 너비가 값 순서(최저 < 평균 < 최고)대로 서로 다르지 않습니다(최저 %.1f%% · 평균 %.1f%% · 최고 %.1f%%)" % (ratios["min"] * 100, ratios["avg"] * 100, ratios["max"] * 100))
        if ratios["max"] - ratios["min"] < 0.05:
            bad("요약 3줄 막대 너비 차이가 너무 작아 값에 비례한 막대로 보이지 않습니다(%.1f%% ~ %.1f%%)" % (ratios["min"] * 100, ratios["max"] * 100))
        ab = avgbar or {}
        if not ab.get("hasFill") or not ab.get("hasTr") or (ab.get("trW") or 0) <= 0 or (ab.get("fillW") or 0) <= 0:
            bad("아코디언 맨 아래 «평균 낙찰가율» 13번째 칸에 가로 막대가 그려지지 않았습니다")
        else:
            ra = (ab.get("fillW") or 0) / float(ab.get("trW") or 1)
            if abs(ra - ratios["avg"]) > 0.015:
                bad("아코디언 13번째 «평균 낙찰가율» 막대(%.1f%%)가 요약 3줄의 평균 막대(%.1f%%)와 다른 모양입니다" % (ra * 100, ratios["avg"] * 100))
        abg = _bar_stops(ab.get("bg"))
        if not abg:
            bad("아코디언 13번째 «평균 낙찰가율» 칸 막대의 색을 읽지 못했습니다")
        elif not _bar_purple(abg):
            bad("아코디언 13번째 «평균 낙찰가율» 칸 막대가 보라색 계열이 아닙니다(%s)" % (ab.get("bg") or ""))
        elif cols["avg"] and abg != cols["avg"]:
            bad("아코디언 13번째 «평균 낙찰가율» 칸 막대 색이 요약 3줄의 평균 막대 색과 다릅니다(%s ≠ %s)" % (ab.get("bg"), byk["avg"].get("bg")))
    return out


def _result3p6_probs(r, ctx=None):
    """PC 1400 — 3페이지 6건 수정 결과를 재어 문제 목록으로."""
    out = []

    def bad(msg):
        out.append(("3페이지 6건", msg))

    if r.get("err"):
        return [("3페이지 6건", r["err"])]
    if r.get("intLabel") != "대출이자(12개월)":
        bad("왼쪽 대출이자 라벨이 «대출이자(12개월)»이어야 하는데 «%s»입니다" % r.get("intLabel"))
    pb = r.get("pb1") or []
    for want in ("투자 기간 3개월", "투자 기간 6개월", "투자 기간 1년"):
        if not any(want in x for x in pb):
            bad("투자 기간 카드에 «%s»가 없습니다: %s" % (want, pb))
    if any("보유" in x for x in pb):
        bad("투자 기간 카드에 «보유» 표현이 남아 있습니다: %s" % pb)
    st = r.get("simText") or ""
    if "보유" in st:
        bad("Ⅲ 구역 글씨에 «보유» 표현이 남아 있습니다")
    if "선택 기간" in st:
        bad("Ⅲ 구역 글씨에 «선택 기간» 표현이 남아 있습니다")
    if r.get("on0") != [12]:
        bad("처음 선택된 투자 기간이 1년이 아닙니다(%s)" % r.get("on0"))
    if r.get("cap0") != "② 예상수익 (1년 이자 반영)":
        bad("기본 ② 예상수익 제목이 «② 예상수익 (1년 이자 반영)»이 아닙니다: %s" % r.get("cap0"))
    if r.get("profitPctExists") or r.get("profitRowPct"):
        bad("왼쪽 ③ 예상수익 줄에 %% 표시가 남아 있습니다 — 예상 수익 금액만 표시해야 합니다")
    if not r.get("totalPctExists"):
        bad("왼쪽 ② 지출 계 줄의 %% 칸이 없어졌습니다")
    if not r.get("custom"):
        bad("투자 기간 직접 입력 칸(#sim-custom)이 없습니다")
    if not r.get("cresText") or ("③" in (r.get("cresText") or "")) or ("선택 기간" in (r.get("cresText") or "")):
        bad("투자 기간 입력 줄에 «③» 번호나 «선택 기간» 문구가 남아 있습니다: %s" % r.get("cresText"))
    if "개월" not in (r.get("customPh") or "") or "년" not in (r.get("customPh") or ""):
        bad("투자 기간 입력 칸 안내문(placeholder)에 개월·년 예시가 없습니다: %s" % r.get("customPh"))

    d1 = r.get("d1") or {}
    for k, want in {"int": "12,820,400", "yearint": "12,820,400", "roi": "309.8", "profit": "48,461,112",
                    "totalp": "84.9", "cap": "② 예상수익 (1년 이자 반영)", "profitPct": None}.items():
        if d1.get(k) != want:
            bad("기본 1년 기준 값: %s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, d1.get(k)))
    if d1.get("on") != [12]:
        bad("입찰가·대출 입력 뒤 선택된 투자 기간이 1년이 아닙니다(%s)" % d1.get("on"))
    for tag, got, want in (
        ("3개월 클릭", r.get("m3"), {"int": "3,205,100", "roi": "963.8", "cap": "② 예상수익 (3개월 이자 반영)", "on": [3]}),
        ("6개월 클릭", r.get("m6"), {"int": "6,410,200", "roi": "594.4", "cap": "② 예상수익 (6개월 이자 반영)"}),
        ("1년 클릭", r.get("m12"), {"int": "12,820,400", "roi": "309.8", "cap": "② 예상수익 (1년 이자 반영)"}),
    ):
        got = got or {}
        for k, wantv in want.items():
            if got.get(k) != wantv:
                bad("%s: %s 가 «%s»이어야 하는데 «%s»입니다" % (tag, k, wantv, got.get(k)))
    c4 = r.get("c4") or {}
    for k, want in {"int": "4,273,467", "roi": "803.6", "profit": "57,008,045", "cap": "② 예상수익 (4개월 이자 반영)", "on": []}.items():
        if c4.get(k) != want:
            bad("투자 기간 4 직접 입력: %s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, c4.get(k)))
    c15 = r.get("c15") or {}
    for k, want in {"int": "16,025,500", "roi": "240.1", "cap": "② 예상수익 (15개월 이자 반영)"}.items():
        if c15.get(k) != want:
            bad("투자 기간 15개월 직접 입력: %s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, c15.get(k)))
    c24 = r.get("c24") or {}
    for k, want in {"int": "25,640,800", "roi": "125.2", "cap": "② 예상수익 (2년 이자 반영)"}.items():
        if c24.get(k) != want:
            bad("투자 기간 2년 직접 입력: %s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, c24.get(k)))
    ce = r.get("cEmpty") or {}
    for k, want in {"int": "12,820,400", "cap": "② 예상수익 (1년 이자 반영)", "on": [12]}.items():
        if ce.get(k) != want:
            bad("직접 입력을 지우면: %s 가 «%s»이어야 하는데 «%s»입니다" % (k, want, ce.get(k)))
    if r.get("cResetVal") != "":
        bad("카드(6개월)를 누르면 직접 입력 칸이 비워져야 하는데 «%s»가 남아 있습니다" % r.get("cResetVal"))
    if r.get("cResetCap") != "② 예상수익 (6개월 이자 반영)":
        bad("카드(6개월) 클릭 뒤 ② 예상수익 제목이 «6개월»로 돌아오지 않았습니다: %s" % r.get("cResetCap"))

    pk = r.get("pinKeys") or []
    if not pk or pk[-1] != "입찰보증금":
        bad("화면 고정(스티키) 표의 마지막 칸이 «입찰보증금»이어야 하는데 «%s»입니다" % (pk[-1] if pk else None))
    for k in ("다음입찰일", "다음최저매각가", "청구금액", "매각결정기일"):
        if k in pk:
            bad("«%s» 칸이 아직 고정(스티키) 표 안에 있습니다" % k)
    rk = r.get("restKeys") or []
    if rk[:4] != ["다음입찰일", "다음최저매각가", "청구금액", "매각결정기일"]:
        bad("고정 아래 표의 첫 네 칸이 다음입찰일·다음최저매각가·청구금액·매각결정기일이 아닙니다: %s" % rk[:5])
    if r.get("pinPos") != "sticky":
        bad("물건 기본 정보 고정 표의 position 이 sticky 가 아닙니다(%s)" % r.get("pinPos"))
    if not r.get("pinIsPin"):
        bad("스크롤을 내려도 물건 기본 정보 표가 고정(is-pin)되지 않았습니다")
    pt, pc = r.get("pinTopScroll"), r.get("pinCssTop")
    if pt is None or pc is None or abs(float(pt) - float(pc)) > 2.0:
        bad("스크롤 뒤 고정 표 윗변(%.1f)이 고정 위치(%.1f)에 붙어 있지 않습니다" % (float(pt or 0), float(pc or 0)))

    sums = r.get("barsSummary") or []
    if len(sums) != 3 or r.get("barsSummaryVis") != 3:
        bad("닫힌 상태에서 낙찰가율 요약이 딱 3줄(최저·최고·평균)이 아닙니다: %d줄 %s" % (len(sums), sums))
    else:
        if "최저 낙찰가율" not in sums[0] or "최고 낙찰가율" not in sums[1] or "평균 낙찰가율" not in sums[2]:
            bad("낙찰가율 요약 3줄 순서가 최저 → 최고 → 평균이 아닙니다: %s" % sums)
    mb = r.get("monthBars") or []
    if len(mb) != 12:
        bad("아코디언 안 월별 낙찰가율 칸이 12개가 아닙니다(%d)" % len(mb))
    else:
        vals = [int(x.get("v")) for x in mb]
        mn, mx = min(vals), max(vals)
        av = int(round(sum(vals) / len(vals)))
        lo = [x for x in mb if int(x.get("v")) == mn][-1]
        hi = [x for x in mb if int(x.get("v")) == mx][-1]
        s0 = sums[0] if len(sums) > 0 else ""
        s1 = sums[1] if len(sums) > 1 else ""
        s2 = sums[2] if len(sums) > 2 else ""
        if ("%d%%" % mn) not in s0 or lo.get("m") not in s0:
            bad("최저 낙찰가율 줄이 «%d%% · %s(가장 최근 동률)»이 아닙니다: %s" % (mn, lo.get("m"), s0))
        if ("%d%%" % mx) not in s1 or hi.get("m") not in s1:
            bad("최고 낙찰가율 줄이 «%d%% · %s(가장 최근 동률)»이 아닙니다: %s" % (mx, hi.get("m"), s1))
        if ("%d%%" % av) not in s2:
            bad("평균 낙찰가율 줄이 «%d%%»가 아닙니다: %s" % (av, s2))
        ties = [x.get("m") for x in mb if int(x.get("v")) == mx]
        if len(ties) > 1 and hi.get("m") != ties[-1]:
            bad("최고 낙찰가율 동률(%s) 가운데 가장 최근 월(%s)이 아니라 %s를 보여 줍니다" % (ties, ties[-1], hi.get("m")))
        ties2 = [x.get("m") for x in mb if int(x.get("v")) == mn]
        if len(ties2) > 1 and lo.get("m") != ties2[-1]:
            bad("최저 낙찰가율 동률(%s) 가운데 가장 최근 월(%s)이 아니라 %s를 보여 줍니다" % (ties2, ties2[-1], lo.get("m")))
        for x in mb:
            st = _bar_stops(x.get("bg"))
            is_hi = int(x.get("v")) >= av + 6
            if not st:
                bad("아코디언 %s 월별 막대의 색을 읽지 못했습니다" % x.get("m"))
            elif is_hi and not _bar_red(st):
                bad("아코디언 %s 월별 막대(기준 %d%% 이상)가 빨간색 계열이 아닙니다(%s)" % (x.get("m"), av + 6, x.get("bg") or ""))
            elif (not is_hi) and not _bar_blue(st):
                bad("아코디언 %s 월별 막대가 파란색 계열이 아닙니다(%s)" % (x.get("m"), x.get("bg") or ""))
        if ctx is not None:
            sb = r.get("sumBars") or []
            bw = ""
            if len(sb) == 3 and all((x.get("trW") or 0) > 0 for x in sb):
                bw = " · 요약 가로 막대 " + "/".join("%.1f%%" % ((x.get("fillW") or 0) / float(x.get("trW") or 1) * 100) for x in sb)
                mxbg = [x.get("bg") for x in sb if x.get("k") == "max"]
                if mxbg and mxbg[0]:
                    bw += " · 최고 막대 배경 " + mxbg[0]
            _note(ctx, "낙찰가율: 최저 %d%%(%s) · 최고 %d%%(%s, 동률 %d개월) · 평균 %d%%%s" % (mn, lo.get("m"), mx, hi.get("m"), len(ties), av, bw))
    out.extend(_bars3p6_probs("PC 1400", r.get("sumBars"), r.get("avgRowBar")))
    if r.get("barsClosedVis") != 0 or r.get("listOpen0") is not False or r.get("togExp0") != "false":
        bad("기본(닫힘) 상태에서 월별 막대가 보이거나 아코디언 상태가 닫힘이 아닙니다(보임 %s · open %s · aria %s)" % (r.get("barsClosedVis"), r.get("listOpen0"), r.get("togExp0")))
    if r.get("barsOpenVis") != 13:
        bad("아코디언을 열면 12개월 + 맨 아래 평균까지 13칸이어야 하는데 %s칸입니다" % r.get("barsOpenVis"))
    if r.get("listOpen1") is not True or r.get("togExp1") != "true":
        bad("아코디언을 눌렀는데 열림 상태가 아닙니다(open %s · aria %s)" % (r.get("listOpen1"), r.get("togExp1")))
    avgt = r.get("avgRowTxt") or ""
    if "평균 낙찰가율" not in avgt or "81%" not in avgt:
        bad("아코디언 맨 아래 13번째 칸이 «평균 낙찰가율 81%»가 아닙니다: %s" % avgt)
    allo = r.get("barsOpenAll") or []
    if len(allo) != 13 or "평균 낙찰가율" not in (allo[-1] if allo else ""):
        bad("아코디언 13칸의 맨 아래 칸이 평균 낙찰가율이 아닙니다(%d칸)" % len(allo))

    bts = r.get("memoBtns") or []
    if len(bts) != 5:
        bad("5번 자리 버튼이 인쇄·PDF·이메일·팩스·문자 5개가 아닙니다(%d개: %s)" % (len(bts), bts))
    else:
        for want in ("인쇄", "PDF", "이메일", "팩스", "문자"):
            if not any(want in x for x in bts):
                bad("5번 자리 버튼에 «%s»가 없습니다: %s" % (want, bts))
    if r.get("hasOldAddon"):
        bad("부가서비스 구역 글씨가 아직 화면에 남아 있습니다")
    if r.get("hasOldConsult"):
        bad("«상담신청» 버튼이 아직 남아 있습니다")
    if r.get("hasOldActbar"):
        bad("옛 큰 아이콘 버튼 줄(.v15-actbar)이 아직 화면에 있습니다")
    secs = r.get("secV") or []
    if not any(x.startswith("Ⅳ.") and "최근 1년간 낙찰가율" in x for x in secs):
        bad("Ⅳ. 최근 1년간 낙찰가율 제목 줄이 없습니다: %s" % secs)
    if any(x.startswith("Ⅴ.") or "인쇄 · PDF" in x for x in secs):
        bad("Ⅴ. 인쇄·PDF·이메일·팩스·문자 제목 줄이 아직 남아 있습니다: %s" % secs)
    if any("Ⅵ" in x for x in secs):
        bad("Ⅵ번 구역이 아직 남아 있습니다: %s" % secs)
    if r.get("oldSubInRoot"):
        bad("옛 부제 «같은 지역 · 비슷한 물건 · 가로 막대»가 아직 화면에 있습니다")
    if (r.get("s4SubTxt") or ""):
        bad("Ⅳ 제목 줄에 부제(.sub)가 남아 있습니다: %s" % r.get("s4SubTxt"))
    if not r.get("togInHead"):
        bad("«월별 낙찰가율 12개월 모두 보기» 버튼이 Ⅳ 제목 줄로 옮겨지지 않았습니다")
    if r.get("togInBars"):
        bad("«월별 낙찰가율 12개월 모두 보기» 버튼이 아래 자리(#v15-bars)에 아직 있습니다")
    tg = r.get("togTitleGap")
    if tg is None or tg < 2 or tg > 60:
        bad("«월별 낙찰가율» 버튼이 제목 바로 오른쪽(%s px)이 아닙니다(2~60px 기대)" % tg)
    if not r.get("togSameRow"):
        bad("«월별 낙찰가율» 버튼이 Ⅳ 제목 줄과 같은 줄이 아닙니다")
    bc = r.get("barsChildren") or []
    if any("b16-tog" in str(x) for x in bc):
        bad("막대 상자(#v15-bars) 안에 낱개 버튼이 남아 있습니다: %s" % bc)
    want_foot = "이 자료는 해당 경매사건과 같은 지역 그리고 비슷한 물건의 최근 1년의 통계치로, 고객님의 입찰가를 추천하는 것이 아니니 참고용으로만 사용하시기 바랍니다."
    if (r.get("footText") or "") != want_foot:
        bad("Ⅳ 낙찰가율 하단 안내 문구가 %s" % ("없습니다" if not r.get("footText") else "«%s»입니다" % (r.get("footText") or "")[:120]))
    if r.get("s5HasHead"):
        bad("Ⅴ. 인쇄·PDF·이메일·팩스·문자 제목 줄이 아직 있습니다")
    if r.get("s5HasSend"):
        bad("«보내기» 글씨가 아직 남아 있습니다")
    mb = r.get("memoBorder") or ""
    if mb and mb != "0px,0px,0px,0px":
        bad("5개 버튼 바깥 사각 테두리 박스가 아직 남아 있습니다(테두리 %s)" % mb)
    if (r.get("memoPad") or "0px") != "0px":
        bad("5개 버튼을 감싸는 박스 안쪽 여백이 남아 있습니다(%s)" % r.get("memoPad"))
    mgb = r.get("memoBg") or ""
    if mgb and mgb not in ("rgba(0, 0, 0, 0)", "transparent"):
        bad("5개 버튼 바깥 박스 바탕색이 남아 있습니다(%s)" % mgb)
    mh = r.get("memoH")
    mbh = r.get("memoBtnMaxH")
    if mh is None or mh > 90:
        bad("5번 자리 메모 박스가 작게 축소되지 않았습니다(높이 %spx)" % mh)
    if mbh is None or mbh > 42:
        bad("5번 자리 버튼 높이가 작은 메모 박스 스타일이 아닙니다(최대 %.0fpx)" % float(mbh or 0))

    kf = r.get("kf")
    if not kf:
        bad("따라오는 «AI · 카톡 상담» 버튼(#v16-kfloat)이 없습니다")
    else:
        if not kf.get("inRoot"):
            bad("«AI · 카톡 상담» 버튼이 3페이지(#v16-root) 안에 있지 않습니다")
        if "AI · 카톡" not in (kf.get("txt") or "") or "상담" not in (kf.get("txt") or ""):
            bad("따라오는 버튼 글씨가 «AI · 카톡 상담»이 아닙니다: %s" % kf.get("txt"))
        if kf.get("aria") != "AI · 카톡 상담":
            bad("«AI · 카톡 상담» 버튼의 aria-label 이 «AI · 카톡 상담»이 아닙니다(%s)" % kf.get("aria"))
        if kf.get("pos") != "fixed":
            bad("따라오는 «AI · 카톡 상담» 버튼이 fixed 가 아닙니다(%s)" % kf.get("pos"))
        if kf.get("href"):
            bad("«AI · 카톡 상담» 버튼이 카카오톡 링크로 바로 연결되어 있습니다(누르면 1차 AI 상담창이 열려야 함: %s)" % kf.get("href"))
    if r.get("acN") != 1:
        bad("1차 AI 상담창(#v16-ac)이 3페이지 안에 1개가 아닙니다(%s개)" % r.get("acN"))
    return out


def search_result3p6(ctx):
    """3페이지 6건 수정 — 대출이자 (1년 기준) 기본·투자 기간 명칭/직접 입력·왼쪽 ％ 삭제·입찰보증금 스티키·낙찰가율 3줄+아코디언 13칸·5번 자리 작은 메모 박스(인쇄·PDF·이메일·팩스·문자)·따라오는 카톡 버튼을 PC 1400·모바일 390에서 잰다."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        _get_page(path)
    except Exception as e:
        return [("3페이지 6건", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        ok = pg.evaluate(_LED_OPEN_JS)
        if ok != "ok":
            return out + [("3페이지 6건", "2025타경22180 화면을 열지 못했습니다(%s)" % ok)]
        pg.wait_for_timeout(60)
        r = pg.evaluate(_RESULT3P6_JS)
        out.extend(_result3p6_probs(r, ctx))
        kfr = r.get("kf") or {}
        _note(ctx, "3페이지 6건(PC 1400): 카톡 버튼 %s×%spx · position %s · 처음 top %s · 글씨 %s (스크롤 이동은 항목 14에서 잼)" % (kfr.get("w0"), kfr.get("h0"), kfr.get("pos"), kfr.get("top0"), kfr.get("fs")))
        pg.emulate_media(media="print")
        pdisp = pg.evaluate("() => { const e = document.getElementById('v16-kfloat'); return e ? getComputedStyle(e).display : null; }")
        pg.emulate_media(media="screen")
        if pdisp != "none":
            out.append(("3페이지 6건", "@media print 인쇄에서 «카카오톡 상담하기» 버튼이 숨겨지지 않았습니다(display %s)" % pdisp))
        sv = pg.evaluate("() => { try { goScreen('search_screen'); } catch (e) { return -9; } const k = document.getElementById('v16-kfloat'); return k ? k.getClientRects().length : -1; }")
        if sv != 0:
            out.append(("3페이지 6건", "1·2페이지(검색 화면)로 가면 따라오는 카톡 버튼이 아직 보입니다(사각형 %s개)" % sv))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        pg.close()
        pg = None

        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m: merrs.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda e: merrs.append("pageerror: " + str(e)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(110)
        okm = mp.evaluate(_LED_OPEN_JS)
        if okm != "ok":
            out.append(("모바일", "2025타경22180 화면을 열지 못했습니다(%s)" % okm))
        else:
            mp.wait_for_timeout(60)
            m = mp.evaluate(_RESULT3P6_MOB_JS)
            if m.get("err"):
                out.append(("모바일", m["err"]))
            else:
                if m.get("docSW", 0) > m.get("docCW", 0) + 1:
                    out.append(("모바일", "화면에서 가로로 넘칩니다(문서 %s > 창 %s)" % (m.get("docSW"), m.get("docCW"))))
                if m.get("memoMissing"):
                    out.append(("모바일", "5번 자리 메모 박스가 없습니다"))
                else:
                    if (m.get("memoH") or 0) > 150:
                        out.append(("모바일", "5번 자리 메모 박스가 너무 큽니다(%.0fpx)" % m.get("memoH")))
                    if m.get("memoOut"):
                        out.append(("모바일", "5번 자리 메모 박스 버튼이 밖으로 넘칩니다(%s개)" % m.get("memoOut")))
                    if (m.get("memoSw") or 0) > (m.get("memoCw") or 0) + 1:
                        out.append(("모바일", "5번 자리 메모 박스 안에서 가로 넘침"))
                if m.get("sumOut") or (m.get("sumSw") or 0) > (m.get("sumCw") or 0) + 1:
                    out.append(("모바일", "낙찰가율 요약 3줄이 화면 밖으로 넘칩니다"))
                out.extend(_bars3p6_probs("모바일 390", m.get("sumBars"), m.get("avgRowBar")))
                if m.get("barsClosedVis") != 0 or m.get("barsOpenVis") != 13:
                    out.append(("모바일", "낙찰가율 아코디언 칸 수가 다릅니다(닫힘 %s · 열림 %s)" % (m.get("barsClosedVis"), m.get("barsOpenVis"))))
                if m.get("cresOut"):
                    out.append(("모바일", "투자 기간 입력 줄 칸이 밖으로 넘칩니다(%s개)" % m.get("cresOut")))
                if not m.get("custom"):
                    out.append(("모바일", "투자 기간 직접 입력 칸이 없습니다"))
                kfm = m.get("kf")
                if m.get("kfMissing") or not kfm or not kfm.get("vis"):
                    out.append(("모바일", "따라오는 «카카오톡 상담하기» 버튼이 모바일에서 안 보입니다"))
                else:
                    if kfm.get("r", 0) > kfm.get("iw", 0) + 1 or kfm.get("b", 0) > kfm.get("ih", 0) + 1 or kfm.get("l", 0) < -1:
                        out.append(("모바일", "«카카오톡 상담하기» 버튼이 화면 밖으로 벗어납니다(%s)" % kfm))
                    if kfm.get("pos") != "fixed":
                        out.append(("모바일", "«카카오톡 상담하기» 버튼이 모바일에서 position: fixed 가 아닙니다(%s)" % kfm.get("pos")))
                    if float(kfm.get("w") or 0) > 122 or float(kfm.get("h") or 0) > 36:
                        out.append(("모바일", "«카카오톡 상담하기» 버튼이 축소 기준을 넘습니다(%.1f×%.1fpx · 너비 122px·높이 36px 이하)" % (float(kfm.get("w") or 0), float(kfm.get("h") or 0))))
                    if float(kfm.get("w") or 0) < 60 or float(kfm.get("h") or 0) < 28:
                        out.append(("모바일", "«카카오톡 상담하기» 버튼이 너무 작아졌습니다(%.1f×%.1fpx)" % (float(kfm.get("w") or 0), float(kfm.get("h") or 0))))
                    try:
                        fsz = float(str(kfm.get("fs") or "0").replace("px", ""))
                    except Exception:
                        fsz = 0.0
                    if not (11.4 <= fsz <= 12.6):
                        out.append(("모바일", "«카카오톡 상담하기» 버튼 글씨 크기가 11.5~12px 범위가 아닙니다(%spx)" % kfm.get("fs")))
                    if not (kfm.get("icW") or 0) or float(kfm.get("icW") or 0) > 20:
                        out.append(("모바일", "«카카오톡 상담하기» 아이콘이 비례 축소되지 않았습니다(%.1fpx)" % float(kfm.get("icW") or 0)))
                    for sname, skey in (("스크롤 내림 600", "kfScroll"), ("더 내림 1600", "kfScroll2"), ("스크롤 올림 200", "kfScrollUp")):
                        sk = m.get(skey) or {}
                        if sk.get("pos") != "fixed":
                            out.append(("모바일", "%s 때 «카카오톡 상담하기» 버튼이 fixed 가 아닙니다(%s)" % (sname, sk.get("pos"))))
                if m.get("on0") != [12]:
                    out.append(("모바일", "처음 선택된 투자 기간이 1년이 아닙니다(%s)" % m.get("on0")))
                if m.get("pinKeys") != ["입찰일", "입찰보증금"]:
                    out.append(("모바일", "고정 표 마지막 칸이 입찰일·입찰보증금이 아닙니다(%s)" % m.get("pinKeys")))
                _note(ctx, "3페이지 6건(모바일 390): 5번 자리 메모 박스 %.0fpx · 낙찰가율 아코디언 0/13칸 · 카톡 버튼 %s · %.1f×%.1fpx(글씨 %s · 아이콘 %.0fpx · position %s) · 콘솔 오류 %d건" % (float(m.get("memoH") or 0), ("보임" if (kfm and kfm.get("vis")) else "안 보임"), float((kfm or {}).get("w") or 0), float((kfm or {}).get("h") or 0), (kfm or {}).get("fs"), float((kfm or {}).get("icW") or 0), (kfm or {}).get("pos"), len(merrs)))
            mp.emulate_media(media="print")
            mpdisp = mp.evaluate("() => { const e = document.getElementById('v16-kfloat'); return e ? getComputedStyle(e).display : null; }")
            mp.emulate_media(media="screen")
            if mpdisp != "none":
                out.append(("모바일", "@media print 인쇄에서 «카카오톡 상담하기» 버튼이 숨겨지지 않았습니다(display %s)" % mpdisp))
            msv = mp.evaluate("() => { try { goScreen('search_screen'); } catch (e) { return -9; } const k = document.getElementById('v16-kfloat'); return k ? k.getClientRects().length : -1; }")
            if msv != 0:
                out.append(("모바일", "1·2페이지(검색 화면)로 가면 따라오는 카톡 버튼이 모바일에서 아직 보입니다(사각형 %s개)" % msv))
            if merrs:
                out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
    except Exception as e:
        out.append(("3페이지 6건", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


_R3P7_PROBE_JS = """(cid) => {
  try {
    if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return 'case_not_found';
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_R3P7_EXPAND_JS = """() => {
  try {
    ['q3', 'ten'].forEach(function (k) { var it = document.getElementById('v16-item-' + k); if (it && !it.classList.contains('open')) it.querySelector('.v16-item-h').click(); });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_R3P7_READ_JS = r"""() => {
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const R = e => { const r = e.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, b: r.bottom, w: r.width, h: r.height}; };
  const out = {};
  try {
    const root = document.getElementById('v16-root');
    if (!root) return {err: 'no_root'};
    const pin = document.getElementById('v16-tbl-pin');
    const rb = pin ? pin.querySelector('.v16-rebidline') : null;
    out.rebid = rb ? norm(rb.textContent) : null;
    out.rebidColor = rb ? getComputedStyle(rb).color : null;
    out.rebidInCell = !!(rb && rb.closest('.v16-v.v16-rebidcell'));
    out.rebidCellH = pin && pin.querySelector('.v16-v.v16-rebidcell') ? Math.round(R(pin.querySelector('.v16-v.v16-rebidcell')).h * 10) / 10 : null;
    out.pinVH = pin ? Array.from(pin.querySelectorAll(':scope > .v16-v')).map(e => Math.round(R(e).h * 10) / 10) : [];
    out.pinTxt = pin ? norm(pin.innerText) : '';
    const lg = q('#v16-item-q3 .v18-lgwarn');
    out.lg = lg ? norm(lg.textContent) : null;
    out.lgCount = qa('#v16-root .v18-lgwarn').length;
    out.lgIn2 = !!(lg && lg.closest('li') && lg.closest('li').getAttribute('data-n') === '2');
    out.lgColor = lg ? getComputedStyle(lg).color : null;
    out.lgAfterQ = !!(lg && lg.previousElementSibling && (lg.previousElementSibling.classList.contains('v18-q3sub') || lg.previousElementSibling.classList.contains('qt')));
    const tw = q('#v16-root .v16-tenwrap .v16-taxwarn');
    out.tax = tw ? norm(tw.textContent) : null;
    out.taxCount = qa('#v16-root .v16-taxwarn').length;
    out.taxColor = tw ? getComputedStyle(tw).color : null;
    const tn = q('#v16-root .v16-tenwrap .v16-tennote');
    out.taxAfterNote = !!(tw && tn && tn.nextElementSibling === tw);
    const crit = q('#v16-root .v16-tenwrap .v16-tencrit');
    const ctbl = crit ? crit.querySelector('.v16-crit') : null;
    out.critTitle = crit ? norm((crit.querySelector('.v16-cgt') || {}).textContent) : null;
    out.critH = ctbl ? Array.from(ctbl.querySelectorAll('thead th')).map(t => String(t.textContent || '').replace(/\s+/g, '').trim()) : [];
    out.critRows = ctbl ? Array.from(ctbl.querySelectorAll('tbody tr')).map(tr => Array.from(tr.children).map(td => norm(td.textContent))) : [];
    out.cnote = ctbl ? norm((ctbl.querySelector('td.cc-note') || {}).textContent) : null;
    out.cnoteColor = ctbl && ctbl.querySelector('td.cc-note') ? getComputedStyle(ctbl.querySelector('td.cc-note')).color : null;
    out.cnoteRowSpan = ctbl && ctbl.querySelector('td.cc-note') ? ctbl.querySelector('td.cc-note').rowSpan : 0;
    const dates = q('#v16-root .v16-tenwrap .v16-tendates');
    out.critToDates = (crit && dates) ? Math.round((R(dates).t - R(crit).b) * 10) / 10 : null;
    out.critClipped = [];
    if (crit) Array.from(crit.querySelectorAll('*')).forEach(e => { if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) out.critClipped.push(e.tagName + ':' + norm(e.textContent).slice(0, 16)); });
    const s4 = document.getElementById('v16-s4'), s5 = document.getElementById('v16-s5');
    const sh4 = s4 ? s4.querySelector('.v16-sh') : null;
    const tog = document.getElementById('b16-tog');
    const bars = document.getElementById('v15-bars');
    out.s4Title = sh4 ? Array.from(sh4.children).filter(c => c.tagName === 'SPAN' && !c.classList.contains('sub')).map(c => norm(c.textContent)).join(' ') : null;
    out.s4Sub = sh4 && sh4.querySelector('.sub') ? norm(sh4.querySelector('.sub').textContent) : null;
    out.togInHead = !!(tog && sh4 && tog.parentNode === sh4);
    out.togInBars = !!(tog && bars && bars.contains(tog));
    out.togTxt = tog ? norm(tog.textContent) : null;
    out.togW = tog ? Math.round(R(tog).w) : 0;
    out.togGap = (function () { if (!tog || !sh4) return null; const sp = Array.from(sh4.children).filter(c => c.tagName === 'SPAN' && !c.classList.contains('sub')); if (!sp.length) return null; return Math.round((R(tog).l - R(sp[sp.length - 1]).r) * 10) / 10; })();
    out.togSameRow = (function () { if (!tog || !sh4) return null; const r = R(sh4), tr = R(tog); return tr.t >= r.t - 1 && tr.b <= r.b + 2; })();
    out.oldSub = /같은 지역\s*·\s*비슷한 물건\s*·\s*가로 막대/.test(norm(root.innerText));
    out.barsKids = bars ? Array.from(bars.children).map(e => e.id || e.className) : null;
    const foot = s4 ? s4.querySelector('.v15-barfoot') : null;
    out.footText = foot ? norm(foot.textContent) : null;
    out.footAfterList = !!(foot && bars && foot.parentNode === bars && Array.from(bars.children).indexOf(foot) === Array.from(bars.children).length - 1 && bars.querySelector('#b16-list'));
    out.togGoneFromBars = !!(!bars || !bars.querySelector('.b16-tog'));
    out.s5HasHead = !!(s5 && s5.querySelector('.v16-sh'));
    out.s5HasSend = /보내기/.test(s5 ? norm(s5.innerText) : '');
    const memo = document.getElementById('v16memo');
    out.memoBtns = memo ? Array.from(memo.querySelectorAll('button')).map(e => norm(e.textContent)) : [];
    out.memoBorder = memo ? [getComputedStyle(memo).borderTopWidth, getComputedStyle(memo).borderRightWidth, getComputedStyle(memo).borderBottomWidth, getComputedStyle(memo).borderLeftWidth].join(',') : null;
    out.memoBg = memo ? getComputedStyle(memo).backgroundColor : null;
    out.memoPad = memo ? getComputedStyle(memo).paddingTop + ' ' + getComputedStyle(memo).paddingLeft : null;
    out.memoW = memo ? Math.round(R(memo).w) : null;
    out.memoH = memo ? Math.round(R(memo).h * 10) / 10 : null;
    out.s5FirstIsMemo = !!(s5 && s5.firstElementChild === memo);
    out.s5FootAfter = !!(s5 && memo && s5.querySelector('.v16-foot-note') && Array.from(s5.children).indexOf(s5.querySelector('.v16-foot-note')) === Array.from(s5.children).indexOf(memo) + 1);
    const kf = document.getElementById('v16-kfloat');
    out.kf = kf ? {vis: kf.getClientRects().length > 0, pos: getComputedStyle(kf).position, inRoot: !!kf.closest('#v16-root')} : null;
    out.sw = document.documentElement.scrollWidth; out.cw = document.documentElement.clientWidth;
    out.bad = /undefined|NaN|null/.test(root.innerText || '');
    const clips = [];
    [s4, s5, pin].forEach(sc => { if (!sc) return; const b = R(sc); Array.from(sc.querySelectorAll('*')).forEach(e => { const r = R(e); if (r.w > 0 && (r.r > b.r + 1.5 || r.l < b.l - 1.5)) clips.push((e.id || e.className || e.tagName) + ':' + norm(e.textContent).slice(0, 16)); }); });
    out.outClips = clips.slice(0, 6); out.outClipN = clips.length;
  } catch (e) { out.err = String(e).slice(0, 200); }
  return out;
}"""

_R3P7_SYNTH_JS = r"""() => {
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const out = {};
  const base = () => JSON.parse(JSON.stringify(CASES.find(x => x.id === '2025타경1422' && x.court === '인천지방법원')));
  const mk = (id, patch) => {
    const c = base();
    c.id = id; c.uid = '테스트법원|' + id; c.court = '테스트법원'; c.v15test = false;
    Object.assign(c, patch);
    const box = document.createElement('div');
    box.style.cssText = 'width:890px;margin:0 auto;background:#fff;';
    box.innerHTML = window.v17.page(c, false);
    document.body.appendChild(box);
    return box;
  };
  const W = '재매각 사건으로 입찰보증금이 최저매각가의 20%(또는 30%)일 수 있습니다';
  const TW = '*세금 압류로 임차인에 대한 배당금이 전부 지급되지 않으면, 낙찰자가 임차인의 보증금 전부 또는 일부를 인수할 수 있습니다.';
  const c0 = base();
  const A = mk('T-REBID', {checks: Object.assign({}, c0.checks, {cond: '재매각 사건 · 농취증 해당없음'})});
  const rl = A.querySelector('.v16-rebidline');
  out.rebidShown = rl ? (norm(rl.textContent) === W) : false;
  out.rebidColor = rl ? getComputedStyle(rl).color : null;
  out.rebidInCell = !!(rl && rl.closest('.v16-v.v16-rebidcell'));
  const rc = A.querySelector('.v16-v.v16-rebidcell');
  out.rebidCellH = rc ? Math.round(rc.getBoundingClientRect().height * 10) / 10 : null;
  out.rebidKHs = Array.from(A.querySelectorAll('#v16-tbl-pin .v16-k.v16-rebidrow')).map(e => Math.round(e.getBoundingClientRect().height * 10) / 10);
  out.rebidVHs = Array.from(A.querySelectorAll('#v16-tbl-pin .v16-v.v16-rebidrow')).map(e => Math.round(e.getBoundingClientRect().height * 10) / 10);
  out.rebidPinTail = norm(A.querySelector('#v16-tbl-pin').innerText).slice(-140);
  out.rebidDep = calcBidDeposit(Object.assign({}, c0, {checks: Object.assign({}, c0.checks, {cond: '재매각 사건 · 농취증 해당없음'})})).pct;
  const B = mk('T-NOTREBID', {checks: Object.assign({}, c0.checks, {cond: '재매각 사건 아님 · 농취증 해당없음'})});
  out.notRebidShown = !!B.querySelector('.v16-rebidline');
  out.notRebidCellHs = Array.from(B.querySelectorAll('#v16-tbl-pin .v16-v')).map(e => Math.round(e.getBoundingClientRect().height * 10) / 10);
  out.c1422Dep = calcBidDeposit(c0).pct;
  const tb = base(); tb.endDate = '2026-01-21';
  const okT = [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-10', judge: '대항력 있음 · 일부 인수 (소액최우선 2,500만)'}];
  let n = 0;
  const taxPage = (extra, checkPatch) => {
    const p = Object.assign({}, tb, extra);
    if (checkPatch) p.checks = Object.assign({}, tb.checks, checkPatch);
    return mk('T-TAX-' + (++n), p);
  };
  const C = taxPage({taxSeizure: true, tenants: okT});
  const tw = C.querySelector('.v16-taxwarn');
  out.taxShown = tw ? (norm(tw.textContent) === TW) : false;
  out.taxColor = tw ? getComputedStyle(tw).color : null;
  out.taxAfterNote = !!(tw && tw.previousElementSibling && tw.previousElementSibling.classList.contains('v16-tennote'));
  out.taxInsideWrap = !!(tw && tw.closest('.v16-tenwrap'));
  const neg = [];
  neg.push(['세금압류 없음', taxPage({tenants: okT})]);
  neg.push(['대항력 없음', taxPage({taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-10', judge: '대항력 없음 · 소멸'}]})]);
  neg.push(['확정일자 없음', taxPage({taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '-', div: '2026-01-10', judge: '대항력 있음 · 일부 인수'}]})]);
  neg.push(['종기일 뒤 신청', taxPage({taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-22', judge: '대항력 있음 · 일부 인수'}]})]);
  neg.push(['배당요구 미신청', taxPage({taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '미신청', judge: '대항력 있음 · 일부 인수'}]})]);
  out.taxNeg = {};
  neg.forEach(pair => { out.taxNeg[pair[0]] = pair[1].querySelectorAll('.v16-taxwarn').length; });
  out.taxTxt = !!taxPage({tenants: okT}, {reg: '미소멸 등기 권리 없음 · 국세 압류 2021.05.01 접수'}).querySelector('.v16-taxwarn');
  out.taxTxtNo = !!taxPage({tenants: okT}, {reg: '국세 압류 없음 · 미소멸 등기 권리 없음'}).querySelector('.v16-taxwarn');
  return out;
}"""


def search_result3p7(ctx):
    """3페이지 7건 수정 — ① 재매각 입찰보증금 빨간 줄(해당 사건만·빈 공간 없음) ② 법정지상권 빨간 줄(③ 2)·해당만) ③ 세금 압류 4조건 AND 경고문(임차인 표 아래·해당만) ④ [소액임차인 최우선변제 기준] 5칸 표(월세·세로 간격) ⑤ Ⅳ 제목 줄 정리(부제 삭제·토글 옮김) ⑥ 하단 안내 문구 교체 ⑦ Ⅴ 제목·보내기·박스 삭제 — PC 1400·모바일 390 실측."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    REB = "재매각 사건으로 입찰보증금이 최저매각가의 20%(또는 30%)일 수 있습니다"
    LG = "※ 법정지상권이 성립하지 않으면 건물 철거·토지 사용료 청구 위험이 있습니다"
    TW = "*세금 압류로 임차인에 대한 배당금이 전부 지급되지 않으면, 낙찰자가 임차인의 보증금 전부 또는 일부를 인수할 수 있습니다."
    FOOT = "이 자료는 해당 경매사건과 같은 지역 그리고 비슷한 물건의 최근 1년의 통계치로, 고객님의 입찰가를 추천하는 것이 아니니 참고용으로만 사용하시기 바랍니다."
    for tok, nm in [
        ("[소액임차인 최우선변제 기준]", "새 기준표 제목"),
        ("상가 적용범위 =<br> 보증금 + (월세 × 100)", "기준표 비고(월세)"),
        (REB, "재매각 빨간 줄"),
        (LG, "법정지상권 빨간 줄"),
        (TW, "세금 압류 경고문"),
        (FOOT, "낙찰가율 하단 안내 문구"),
    ]:
        if tok not in raw:
            out.append(("파일", "%s가 파일에 없습니다: «%s»" % (nm, tok[:40])))
    for badtok, nm in [
        ("[주택 최우선]", "옛 [주택 최우선] 표"),
        ("[상가 최우선]", "옛 [상가 최우선] 표"),
        ("주) 상가 환산보증금", "옛 상가 환산보증금 주석"),
        ("월새", "«월새» 오타"),
        ("가로 막대 = 월별 낙찰가율", "옛 낙찰가율 안내 문구"),
        ('<span class="v16memo-t">보내기</span>', "옛 «보내기» 글씨"),
        ("secH('Ⅴ'", "옛 Ⅴ 제목 줄"),
    ]:
        if badtok in raw:
            out.append(("파일", "%s가 파일에 남아 있습니다" % nm))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("7건 수정", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
            kw = {"viewport": {"width": w, "height": h}}
            if is_mob:
                kw.update(device_scale_factor=2, is_mobile=True, has_touch=True)
            pg = _BROWSER.new_page(**kw)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(110)
            notes = []
            for cid, kind in (("2024타경1234", "normal"), ("2025타경22180", "normal"), ("2025타경8528", "legal"), ("2025타경1187", "legal"), ("2025타경1422", "empty")):
                ok = pg.evaluate(_R3P7_PROBE_JS, cid)
                if ok != "ok":
                    out.append((tag, "%s 화면을 열지 못했습니다(%s)" % (cid, ok)))
                    continue
                pg.wait_for_timeout(80)
                ex = pg.evaluate(_R3P7_EXPAND_JS)
                if ex != "ok":
                    out.append((tag + " " + cid, "질문 항목을 펼치지 못했습니다(%s)" % ex))
                    continue
                pg.wait_for_timeout(50)
                r = pg.evaluate(_R3P7_READ_JS)
                if r.get("err"):
                    out.append((tag + " " + cid, "화면을 읽지 못했습니다(%s)" % r.get("err")))
                    continue
                def bad(msg, _t=tag, _c=cid):
                    out.append(("%s %s" % (_t, _c), msg))
                if kind == "normal":
                    if r.get("rebid"):
                        bad("일반 사건인데 재매각 빨간 줄이 보입니다: «%s»" % r.get("rebid")[:60])
                    if r.get("rebidCellH") is not None:
                        bad("일반 사건인데 입찰보증금 칸이 재매각 칸으로 바뀌었습니다(높이 %s)" % r.get("rebidCellH"))
                    vh = r.get("pinVH") or []
                    if len(vh) < 5 or (max(vh) - min(vh)) > 1.5:
                        bad("일반 사건인데 물건기본 정보 칸 높이가 달라 빈 공간이 생겼습니다: %s" % vh)
                    if r.get("lgCount"):
                        bad("법정지상권 해당 없는 사건인데 빨간 줄이 %d개 보입니다: «%s»" % (r.get("lgCount"), (r.get("lg") or "")[:60]))
                    if r.get("taxCount"):
                        bad("세금 압류 4조건 해당 없는 사건인데 경고문이 %d개 보입니다: «%s»" % (r.get("taxCount"), (r.get("tax") or "")[:60]))
                elif kind == "legal":
                    if r.get("lgCount") != 1 or r.get("lg") != LG:
                        bad("법정지상권 빨간 줄이 정확히 1개(«%s»)가 아닙니다: 개수 %s · «%s»" % (LG[:30], r.get("lgCount"), (r.get("lg") or "")[:60]))
                    if not r.get("lgIn2"):
                        bad("법정지상권 빨간 줄이 ③번 2) 아래가 아닙니다")
                    if not r.get("lgAfterQ"):
                        bad("법정지상권 빨간 줄이 2) 선택지 바로 밑 줄이 아닙니다")
                    if not _ten_red_ok(r.get("lgColor")):
                        bad("법정지상권 빨간 줄이 빨간 글씨가 아닙니다(%s)" % (r.get("lgColor") or ""))
                    if r.get("rebid"):
                        bad("재매각 해당 없는 사건인데 재매각 빨간 줄이 보입니다")
                    if r.get("taxCount"):
                        bad("세금 압류 해당 없는 사건인데 경고문이 보입니다")
                if r.get("critTitle"):
                    if r.get("critTitle") != "[소액임차인 최우선변제 기준]":
                        bad("기준표 제목이 «%s»입니다" % (r.get("critTitle") or ""))
                    if r.get("critH") != ["구분", "적용범위", "보증금", "보증금중일정액", "비고"]:
                        bad("기준표 열 머리글이 %s입니다" % (r.get("critH"),))
                    cr = r.get("critRows") or []
                    w1, w2 = _TEN_CRIT_EXPECT.get(cid, ([], []))
                    if len(cr) != 2 or (cr[0] or []) != w1 or (cr[1] or []) != w2:
                        bad("기준표 5칸 내용이 다릅니다: %s / %s" % (cr[0] if len(cr) > 0 else None, cr[1] if len(cr) > 1 else None))
                    if r.get("cnoteRowSpan") != 2:
                        bad("비고 칸이 두 줄 병합이 아닙니다(%s)" % r.get("cnoteRowSpan"))
                    if not _ten_red_ok(r.get("cnoteColor")):
                        bad("비고가 빨간 글씨가 아닙니다(%s)" % (r.get("cnoteColor") or ""))
                    if (r.get("critToDates") is None) or (r.get("critToDates") or 0) < 30:
                        bad("기준표와 아래 임차인 표 사이 세로 간격이 %spx입니다(30px 이상 기대)" % (r.get("critToDates") or 0))
                    if r.get("critClipped"):
                        bad("기준표 안에 잘린 칸이 있습니다: %s" % (r.get("critClipped")[:3],))
                elif kind == "normal":
                    bad("임차인 현황 기준표가 없습니다")
                if cid == "2025타경1422" and "최저매각가의 10%" not in (r.get("pinTxt") or ""):
                    bad("«재매각 사건 아님» 사건의 입찰보증금이 최저매각가의 10%%로 계산되지 않았습니다: «%s»" % (r.get("pinTxt") or "")[-60:])
                if cid == "2025타경22180":
                    if not (r.get("s4Title") or "").startswith("Ⅳ. 최근 1년간 낙찰가율"):
                        bad("Ⅳ 제목 줄이 «%s»입니다" % (r.get("s4Title") or ""))
                    if r.get("s4Sub"):
                        bad("Ⅳ 제목 줄에 부제가 남아 있습니다: «%s»" % r.get("s4Sub"))
                    if r.get("oldSub"):
                        bad("옛 «같은 지역 · 비슷한 물건 · 가로 막대» 부제가 아직 보입니다")
                    if not r.get("togInHead"):
                        bad("«월별 낙찰가율 12개월 모두 보기» 버튼이 Ⅳ 제목 줄로 옮겨지지 않았습니다")
                    if r.get("togInBars") or not r.get("togGoneFromBars"):
                        bad("«월별 낙찰가율» 버튼이 막대 상자(#v15-bars) 안에 아직 남아 있습니다")
                    if not (r.get("togTxt") or "").startswith("월별 낙찰가율 12개월 모두 보기") or not r.get("togW"):
                        bad("«월별 낙찰가율 12개월 모두 보기» 버튼 글씨/크기가 다릅니다: «%s» · 폭 %s" % (r.get("togTxt"), r.get("togW")))
                    if not is_mob:
                        if not r.get("togSameRow"):
                            bad("«월별 낙찰가율» 버튼이 Ⅳ 제목 줄과 같은 줄이 아닙니다")
                        tg = r.get("togGap")
                        if tg is None or tg < 2 or tg > 60:
                            bad("«월별 낙찰가율» 버튼이 Ⅳ 제목 바로 오른쪽(%s px)이 아닙니다(2~60px 기대)" % tg)
                    if (r.get("footText") or "") != FOOT:
                        bad("낙찰가율 하단 안내 문구가 다릅니다: «%s»" % ((r.get("footText") or "")[:100]))
                    if not r.get("footAfterList"):
                        bad("낙찰가율 안내 문구가 막대·12개월 목록 아래가 아닙니다")
                    if r.get("s5HasHead"):
                        bad("Ⅴ. 인쇄·PDF·이메일·팩스·문자 제목 줄이 아직 있습니다")
                    if r.get("s5HasSend"):
                        bad("«보내기» 글씨가 아직 남아 있습니다")
                    if r.get("memoBorder") != "0px,0px,0px,0px":
                        bad("5개 버튼 바깥 사각 테두리 박스가 남아 있습니다(%s)" % r.get("memoBorder"))
                    if r.get("memoBg") not in ("rgba(0, 0, 0, 0)", "transparent"):
                        bad("5개 버튼 감싸는 박스 바탕색이 남아 있습니다(%s)" % r.get("memoBg"))
                    if r.get("memoPad") != "0px 0px":
                        bad("5개 버튼 감싸는 박스 안쪽 여백이 남아 있습니다(%s)" % r.get("memoPad"))
                    mb = r.get("memoBtns") or []
                    if len(mb) != 5 or not all(any(x in b for b in mb) for x in ("인쇄", "PDF", "이메일", "팩스", "문자")):
                        bad("5개 버튼이 인쇄·PDF·이메일·팩스·문자 5개가 아닙니다: %s" % (mb,))
                    if not r.get("s5FirstIsMemo"):
                        bad("Ⅴ 구역 맨 위가 5개 버튼 줄이 아닙니다(제목 줄이 아직 맨 위)")
                    if not r.get("s5FootAfter"):
                        bad("5개 버튼 아래 안내·기준일 문구 순서가 다릅니다")
                    kf = r.get("kf") or {}
                    if not kf.get("vis") or kf.get("pos") != "fixed" or not kf.get("inRoot"):
                        bad("따라오는 «카카오톡 상담하기» 버튼이 정상이 아닙니다: %s" % (kf,))
                    if r.get("outClipN"):
                        bad("Ⅳ·Ⅴ·Ⅰ 구역에서 칸 밖으로 넘친 글씨 %d곳: %s" % (r.get("outClipN"), (r.get("outClips") or [""])[0]))
                    if r.get("bad"):
                        bad("화면에 깨진 값(undefined·NaN·null)이 보입니다")
                    notes.append("%s: 재매각줄 %s · 법정지상권줄 %s · 세금경고 %s · 기준표 %s(간격 %spx) · 토글머리 %s(간격 %s) · 5버튼 %s" % (
                        cid, "없음" if not r.get("rebid") else "있음", "없음" if not r.get("lg") else "있음", "없음" if not r.get("tax") else "있음",
                        "OK" if r.get("critTitle") else "-", r.get("critToDates"), r.get("togInHead"), r.get("togGap"), len(mb)))
                if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
                    bad("가로로 넘칩니다(문서 %s > 창 %s)" % (r.get("sw"), r.get("cw")))
            if not is_mob:
                syn = pg.evaluate(_R3P7_SYNTH_JS)
                def sbad(msg):
                    out.append(("PC 1400 테스트 사건", msg))
                if syn.get("err"):
                    sbad("테스트 사건을 만들지 못했습니다: %s" % str(syn.get("err"))[:120])
                else:
                    if not syn.get("rebidShown"):
                        sbad("재매각 테스트 사건에 빨간 줄(«%s»)이 없습니다" % REB[:24])
                    if not _ten_red_ok(syn.get("rebidColor")):
                        sbad("재매각 빨간 줄이 빨간 글씨가 아닙니다(%s)" % (syn.get("rebidColor") or ""))
                    if not syn.get("rebidInCell"):
                        sbad("재매각 빨간 줄이 Ⅰ. 입찰보증금 칸 안에 있지 않습니다")
                    rch = syn.get("rebidCellH")
                    nh = syn.get("notRebidCellHs") or []
                    base_h = max(nh) if nh else None
                    if rch is None or base_h is None or rch < base_h + 6:
                        sbad("재매각 입찰보증금 칸이 두 줄로 늘어나지 않았습니다(높이 %s · 한 줄 기준 %s)" % (rch, base_h))
                    for kh in (syn.get("rebidKHs") or []) + (syn.get("rebidVHs") or []):
                        if rch is None or abs(float(kh) - float(rch)) > 1.2:
                            sbad("재매각 줄의 다른 칸 높이(%s)가 입찰보증금 칸(%s)과 달라 칸이 어긋납니다" % (kh, rch))
                            break
                    if syn.get("rebidDep") != "20%·재매각":
                        sbad("재매각 사건 입찰보증금 비율이 «%s»입니다(«20%·재매각» 기대)" % syn.get("rebidDep"))
                    if syn.get("notRebidShown"):
                        sbad("«재매각 사건 아님» 테스트 사건에 빨간 줄이 보입니다")
                    if len(nh) < 5 or (max(nh) - min(nh)) > 1.2 or max(nh) > 38:
                        sbad("«재매각 사건 아님» 테스트 사건에 빈 공간이 생겼습니다: 칸 높이 %s" % (nh,))
                    if syn.get("c1422Dep") != "10%":
                        sbad("«재매각 사건 아님»(2025타경1422 인천) 보증금 비율이 «%s»입니다(«10%» 기대)" % syn.get("c1422Dep"))
                    if not syn.get("taxShown"):
                        sbad("세금 압류 4조건 테스트 사건에 경고문이 없습니다")
                    if not _ten_red_ok(syn.get("taxColor")):
                        sbad("세금 압류 경고문이 빨간 글씨가 아닙니다(%s)" % (syn.get("taxColor") or ""))
                    if not syn.get("taxAfterNote"):
                        sbad("세금 압류 경고문이 «* 빨간색 날짜는…» 바로 밑 줄이 아닙니다")
                    if not syn.get("taxInsideWrap"):
                        sbad("세금 압류 경고문이 임차인 현황 표(.v16-tenwrap) 안에 있지 않습니다")
                    for k, v in (syn.get("taxNeg") or {}).items():
                        if v != 0:
                            sbad("세금 압류 4조건 중 «%s»인데 경고문이 %s개 보입니다(0개 기대)" % (k, v))
                    if not syn.get("taxTxt"):
                        sbad("등기 요약 글에 «국세 압류 … 접수»가 있으면 경고문이 보여야 하는데 없습니다")
                    if syn.get("taxTxtNo"):
                        sbad("«국세 압류 없음»인데 경고문이 보입니다")
                _note(ctx, "3페이지 7건 수정(PC 1400 테스트 사건): 재매각 칸 높이 %s · 재매각줄 %s · 세금 경고 %s · 4조건 미충족 5가지 모두 0개" % (
                    syn.get("rebidCellH"), syn.get("rebidShown"), syn.get("taxShown")))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
            _note(ctx, "3페이지 7건 수정(%s): %s" % (tag, " / ".join(notes)))
            pg.close()
            pg = None
    except Exception as e:
        out.append(("7건 수정", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


_Q3_QTEXT = [
    '낙찰 후라도 등기부등본에 남는 위험한 권리가 있나요?',
    '건물과 토지를 모두 낙찰받지 못하나요?',
    '낙찰받은 건물이 철거될 위험 등이 있나요?',
    '부동산의 전체가 아닌 일부 지분만 낙찰받나요?',
    '경매부동산이 농지인 경우, 농지를 낙찰받을 자격이 안 되나요?',
    '농지취득자격증명원이 필요한가요?',
    '경매부동산 모텔인데, 영업권 승계가 안 되나요?',
    '경매부동산은 아파트형 공장인데, 실제 입주가 불가능한가요?',
    '낙찰을 받을 수 없는 부동산이 있나요?'
]
_Q3_OLD_QTEXT = [
    '건물과 토지 모두 낙찰받나요?',
    '낙찰받은 건물이 철거될 위험 등이 없나요?',
    '부동산의 일부 지분이 아닌 전체를 낙찰받나요?',
    '경매부동산이 농지인 경우, 농지를 낙찰받을 자격이 되나요?',
    '농지취득자격증명원 필요한가요?',
    '경매부동산 모텔인데, 영업권 승계가 되나요?',
    '경매부동산은 아파트형 공장인데, 실제 입주가 가능한가요?'
]
_Q3_R9 = [
    '행정재산(국공립학교, 관공서 청사, 도로, 공원)',
    '사립학교 재산 사립학교 교지(토지), 교사(학교 건물)',
    '복지·의료법인 요양원, 보육원, 병원 등 법인 기본재산',
    '집합건물 공용부분(복도, 계단, 옥상, 관리실, 경비실 등)',
    '불법전용 농지(불법 건축물이 들어선 전·답·과수원)'
]
_Q3_R1 = ['가등기', '가처분', '전세권', '지상권', '환매등기', '예고등기', '철거가처분', '구분지상권', '토지별도등기', '임차권등기', '전소유자 가압류']
_Q3_OPTS_EXP = [
    ['예', '아니요'],
    ['예', '아니요', '건물', '토지', '대지권', '기타'],
    ['예', '아니요', '건물', '기타'],
    ['예', '아니요', '전체', '공유지분'],
    ['예', '아니요'], ['예', '아니요'], ['예', '아니요'], ['예', '아니요'],
    ['예', '아니요']
]
_Q3_SUB_EXP = {1: _Q3_R1, 9: _Q3_R9}
_Q3_GRADE_LABEL = {'g': '안전', 'y': '주의', 'r': '위험', 'v': '매우위험'}
_Q3_EXP = {
    '2025타경22180': ('xoox-oxxx', 'r', {2: ['기타'], 3: ['기타']}, {2: ['기타'], 3: ['기타']}),
    '2025타경514170': ('-oxxxxxxx', 'r', {2: ['대지권']}, {2: ['대지권']}),
    '2025타경5912(1)': ('xoxoxxxxx', 'r', {2: ['대지권']}, {2: ['대지권'], 4: ['공유지분']}),  # 2026-12-27 매각지분(③ 4) 적용
    '2025타경4212': ('-oxxxxxxx', 'r', {2: ['대지권']}, {2: ['대지권']}),
    '2024타경41234': ('oooo-oxxx', 'r', {2: ['대지권'], 3: ['건물']}, {4: ['공유지분'], 2: ['대지권'], 3: ['건물']}),
    '2025타경41795': ('oxxxxxxxx', 'r', {}, {}),
    '2025타경12296': ('o--xxxxxx', 'r', {}, {}),
    '2025타경13083': ('oxxxxxxxx', 'r', {}, {}),
    '2025타경1970': ('xooxxxxxx', 'r', {2: ['기타'], 3: ['기타']}, {2: ['기타'], 3: ['기타']}),
    '2025타경102711': ('xxxxxxxxx', 'g', {}, {}),
    '2025타경1422': ('xoxxxxxxx', 'r', {2: ['대지권']}, {2: ['대지권']}),
    '2025타경22080': ('xxxxxxxxx', 'g', {}, {}),
    '2025타경8528': ('ooxxxxxxx', 'r', {2: ['토지']}, {2: ['토지']}),
    '2025타경65139': ('oxxxxxxxx', 'r', {}, {}),
    '2025타경54777': ('oxxxxxxxx', 'r', {}, {}),
    '2025타경65030(1)': ('oxxxxxxxx', 'r', {}, {}),
    '2025타경38412': ('xxxoxxxxx', 'r', {}, {4: ['공유지분']}),
    '2025타경649': ('xxxoxxxxx', 'r', {}, {4: ['공유지분']}),
    '2025타경1724': ('---xxxxxx', 'y', {}, {}),
    '2025타경1187': ('-oox-oxxx', 'r', {2: ['기타'], 3: ['기타']}, {2: ['기타'], 3: ['기타']}),
    '2025타경524': ('-o-xxxxxx', 'r', {2: ['기타']}, {2: ['기타']}),
    '2025타경52833': ('-o-xxxxxx', 'r', {2: ['토지']}, {2: ['토지']}),
    '2025타경30576': ('---x-oxxx', 'r', {}, {}),
    '2025타경101970(1)': ('-ooxxxxxx', 'r', {2: ['기타'], 3: ['기타']}, {2: ['기타'], 3: ['기타']}),
    '2025타경510016': ('xoooxxxxx', 'r', {2: ['기타'], 3: ['기타']}, {4: ['공유지분'], 2: ['기타'], 3: ['기타']}),
    '2025타경10334': ('---xxxxxx', 'y', {}, {}),
}
_Q3_SUBPICKS = {
    '2025타경41795': ['임차권등기'],
    '2025타경12296': ['임차권등기'],
    '2025타경13083': ['임차권등기'],
    '2025타경65139': ['임차권등기'],
    '2024타경41234': ['전소유자 가압류'],
    '2025타경8528': ['지상권', '전소유자 가압류'],
    '2025타경54777': ['토지별도등기'],
    '2025타경65030(1)': ['토지별도등기'],
    '2025타경8582': ['임차권등기'],
}

_Q3_OPEN_JS = """(cid) => {
  try {
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return 'case_not_found';
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_Q3_READ_JS = r"""() => {
  try {
    var it = document.getElementById('v16-item-q3');
    if (!it) return {err: 'no_item'};
    if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var rgb = function (c) { var m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
    var opt = function (lb) {
      var inp = lb.querySelector('input');
      return {t: txt(lb), cls: lb.className || '', col: rgb(getComputedStyle(lb).color), ck: !!(inp && inp.checked)};
    };
    var head = it.querySelector('.v16-item-h');
    var lis = Array.prototype.slice.call(it.querySelectorAll('.v18-q3 > li'));
    var rows = lis.map(function (li) {
      var q = li.querySelector('.qt');
      var qtext = '';
      Array.prototype.forEach.call(q.childNodes, function (nd) { if (nd.nodeType === 3) qtext += nd.textContent; });
      var pre = li.querySelector('.v18-q3sub .v18-pre');
      return {
        n: li.getAttribute('data-n'), st: (String(li.className).match(/st-(o|x|na)/) || [])[1] || '',
        no: txt(li.querySelector('.no')), noCol: rgb(getComputedStyle(li.querySelector('.no')).color),
        qt: qtext.replace(/\s+/g, ' ').trim(), qtCol: rgb(getComputedStyle(q).color),
        opts: Array.prototype.slice.call(li.querySelectorAll('.qt .v18-opt')).map(opt),
        subopts: Array.prototype.slice.call(li.querySelectorAll('.v18-q3sub .v18-opt')).map(opt),
        dots: Array.prototype.slice.call(li.querySelectorAll('.v18-ot')).map(function (e) { return {t: txt(e), col: rgb(getComputedStyle(e).color)}; }),
        preCol: pre ? rgb(getComputedStyle(pre).color) : null
      };
    });
    var cnt = it.querySelector('.v18-q3cnt');
    var cntO = cnt ? cnt.querySelector('b.o') : null, cntX = cnt ? cnt.querySelector('b.x') : null;
    var gv = it.querySelector('.v16-gv');
    var body = it.querySelector('.v16-body');
    var clips = [];
    if (body) {
      Array.prototype.forEach.call(body.querySelectorAll('*'), function (e) {
        if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clips.push((e.className || e.tagName) + ':' + txt(e).slice(0, 16));
      });
    }
    var lamps = Array.prototype.slice.call(document.querySelectorAll('#v16-root .v16-lamps')).map(txt);
    var items = Array.prototype.slice.call(document.querySelectorAll('#v16-zone .v16-item')).map(function (x) {
      return {k: x.id || '', g: x.getAttribute('data-g')};
    });
    return {
      err: '', dataG: it.getAttribute('data-g'),
      cn: txt(head.querySelector('.v16-cn')), cnCol: rgb(getComputedStyle(head.querySelector('.v16-cn')).color),
      tt: txt(head.querySelector('.v16-tt')), ttCol: rgb(getComputedStyle(head.querySelector('.v16-tt')).color),
      gv: txt(gv), gvCol: rgb(getComputedStyle(gv).color),
      cnt: txt(cnt), cntColO: cntO ? rgb(getComputedStyle(cntO).color) : null, cntColX: cntX ? rgb(getComputedStyle(cntX).color) : null,
      leg: txt(it.querySelector('.v18-q3leg')),
      rows: rows, selN: it.querySelectorAll('select').length, q3selN: it.querySelectorAll('.v18-q3sel').length,
      docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth,
      bodySW: body ? body.scrollWidth : 0, bodyCW: body ? body.clientWidth : 0,
      liOut: (function () { if (!body) return 0; var br = body.getBoundingClientRect(), n = 0; Array.prototype.forEach.call(it.querySelectorAll('.v18-q3 > li'), function (li) { var rr = li.getBoundingClientRect(); if (rr.right > br.right + 1 || li.scrollWidth > li.clientWidth + 1) n++; }); return n; })(),
      clip: clips.slice(0, 4), clipN: clips.length,
      lamps: lamps, items: items,
      led: !!document.getElementById('v16led-canvas'), ledApi: typeof window.__v16led === 'object' && !!window.__v16led
    };
  } catch (e) { return {err: 'err:' + String(e).slice(0, 140)}; }
}"""

_Q3_CLICK_JS = r"""({idx, label}) => {
  try {
    var it = document.getElementById('v16-item-q3');
    if (!it) return {err: 'no_item'};
    var li = it.querySelectorAll('.v18-q3 > li')[idx];
    if (!li) return {err: 'no_li'};
    var lb = Array.prototype.slice.call(li.querySelectorAll('.v18-opt')).filter(function (x) { return String(x.textContent || '').trim() === label; })[0];
    if (!lb) return {err: 'no_label'};
    var inp = lb.querySelector('input');
    if (!inp) return {err: 'no_input'};
    inp.click();
    var col = getComputedStyle(lb).color;
    var m = String(col).match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/);
    var kind = 'other';
    if (m) { var r = +m[1], g = +m[2], b = +m[3]; if (r >= 150 && g <= 90 && b <= 90) kind = 'red'; else if (r <= 90 && g <= 90 && b <= 90) kind = 'black'; }
    return {err: '', ck: !!inp.checked, on: /(^|\s)on(\s|$)/.test(lb.className), col: kind, cls: lb.className};
  } catch (e) { return {err: 'err:' + String(e).slice(0, 120)}; }
}"""


def _q3_grade_col(c, g):
    """항목 등급 색(333: 안전=초록 #1A6B42, 주의=#A87800, 위험/매우위험은 빨강 검사로 따로 본다)."""
    if not c or len(c) < 3:
        return False
    r, gg, b = c[0], c[1], c[2]
    if g == "g":
        return abs(r - 26) <= 28 and abs(gg - 107) <= 28 and abs(b - 66) <= 28
    if g == "y":
        return abs(r - 168) <= 28 and abs(gg - 120) <= 28 and b <= 28
    return _q3_dark(c)


def _q3_red(c):
    return bool(c) and c[0] >= 150 and c[1] <= 90 and c[2] <= 90 and (c[0] - max(c[1], c[2])) >= 80


def _q3_dark(c):
    return bool(c) and c[0] <= 90 and c[1] <= 90 and c[2] <= 90 and (max(c) - min(c)) <= 60


def _q3_probs(say, r, stexp, grade, hotexp, pickexp, subpicks=None):
    """③번 한 사건 실측 결과 — 상태·질문·선택지·빨강/검정·hot·선택 세부 항목·③ 제목/번호/배지·신호등·LED."""
    out = []
    if r.get("err"):
        return [(say, "③번 화면을 읽지 못했습니다(%s)" % r.get("err"))]
    if r.get("selN") or r.get("q3selN"):
        out.append((say, "오른쪽 O/X/— 콤보박스(select)가 %d개 남아 있습니다(0개 기대)" % (r.get("selN") or r.get("q3selN"))))
    rows = r.get("rows") or []
    if len(rows) != 9:
        return out + [(say, "질문이 9개가 아닙니다(%d개)" % len(rows))]
    got = "".join("-" if x["st"] == "na" else x["st"] for x in rows)
    if got != stexp:
        out.append((say, "1)~9) 판정이 «%s»입니다(«%s» 기대)" % (got, stexp)))
        return out
    if r.get("cnt"):
        out.append((say, "③번 상단 개수(«%s»)가 남아 있습니다 — 삭제 대상입니다" % r.get("cnt")))
    leg = r.get("leg") or ""
    for tok in ("예 = 해당 있음(위험)", "아니요 = 해당 없음(안전)", "가로줄 = 서류로 판단 불가"):
        if tok not in leg:
            out.append((say, "③번 범례에 «%s»가 없습니다(«%s»)" % (tok, leg[:90])))
    sp = list(subpicks or [])
    for i, x in enumerate(rows):
        n = i + 1
        if x.get("qt") != _Q3_QTEXT[i]:
            out.append((say, "%d) 질문 문구가 «%s»입니다(«%s» 기대)" % (n, x.get("qt"), _Q3_QTEXT[i])))
        gotopts = [o["t"] for o in (x.get("opts") or [])]
        if gotopts != _Q3_OPTS_EXP[i]:
            out.append((say, "%d) 선택지가 %s 입니다(%s 기대)" % (n, gotopts, _Q3_OPTS_EXP[i])))
            continue
        gotsub = [o["t"] for o in (x.get("subopts") or [])]
        expsub = list(_Q3_SUB_EXP.get(n, []))
        if gotsub != expsub:
            out.append((say, "%d) 아래 세부 항목 선택지가 %s 입니다(%s 기대)" % (n, gotsub, expsub)))
            continue
        st = x["st"]
        optmap = {o["t"]: o for o in x["opts"]}
        hot_exp = list((hotexp or {}).get(n, []))
        pick_exp = list((pickexp or {}).get(n, []))
        yes = optmap.get("예"); no = optmap.get("아니요")
        if st == "o":
            if not _q3_red(x["noCol"]) or not _q3_red(x["qtCol"]):
                out.append((say, "%d) O인데 번호·질문 글씨가 빨간색이 아닙니다(번호 %s · 질문 %s)" % (n, x["noCol"], x["qtCol"])))
            if yes and (not yes["ck"] or not _q3_red(yes["col"])):
                out.append((say, "%d) O인데 «예»가 체크된 빨간 글씨가 아닙니다(%s · %s)" % (n, yes["ck"], yes["col"])))
            if no and (no["ck"] or not _q3_dark(no["col"])):
                out.append((say, "%d) O인데 «아니요»가 검정 미체크가 아닙니다(%s · %s)" % (n, no["ck"], no["col"])))
            for o in x["opts"]:
                if o["t"] in ("예", "아니요"):
                    continue
                cl = (o["cls"] or "").split()
                is_hot = "hot" in cl; is_on = "on" in cl
                if o["t"] in hot_exp:
                    if not is_hot or not _q3_red(o["col"]):
                        out.append((say, "%d) «%s»가 빨간색(hot)이 아닙니다(색 %s · 클래스 %s)" % (n, o["t"], o["col"], o["cls"])))
                elif is_hot:
                    out.append((say, "%d) «%s»가 빨간 강조(hot)면 안 되는데 강조되어 있습니다" % (n, o["t"])))
                if o["t"] in pick_exp:
                    if not (is_on and o["ck"] and _q3_red(o["col"])):
                        out.append((say, "%d) «%s»가 선택된 빨간 글씨가 아닙니다(on %s · 체크 %s · 색 %s)" % (n, o["t"], is_on, o["ck"], o["col"])))
                elif is_on:
                    out.append((say, "%d) «%s»가 선택되어 있으면 안 되는데 선택되어 있습니다" % (n, o["t"])))
                if not is_on and not is_hot and not _q3_dark(o["col"]):
                    out.append((say, "%d) O인데 선택 안 된 «%s»가 검정이 아닙니다(%s)" % (n, o["t"], o["col"])))
        else:
            if not _q3_dark(x["noCol"]) or not _q3_dark(x["qtCol"]):
                out.append((say, "%d) %s인데 번호·질문 글씨가 검정이 아닙니다(번호 %s · 질문 %s)" % (n, st, x["noCol"], x["qtCol"])))
            if yes and (yes["ck"] or not _q3_dark(yes["col"])):
                out.append((say, "%d) %s인데 «예»가 검정 미체크가 아닙니다(%s · %s)" % (n, st, yes["ck"], yes["col"])))
            if no and (no["ck"] != (st == "x") or not _q3_dark(no["col"])):
                out.append((say, "%d) %s인데 «아니요» 표시가 다릅니다(체크 %s · 색 %s)" % (n, st, no["ck"], no["col"])))
            for o in x["opts"]:
                if o["t"] in ("예", "아니요"):
                    continue
                if "hot" in (o["cls"] or "").split():
                    out.append((say, "%d) %s인데 «%s»가 빨간 강조(hot)입니다" % (n, st, o["t"])))
                if o["ck"]:
                    out.append((say, "%d) %s인데 «%s»가 선택되어 있습니다" % (n, st, o["t"])))
                if not _q3_dark(o["col"]):
                    out.append((say, "%d) %s인데 «%s»가 검정이 아닙니다(%s)" % (n, st, o["t"], o["col"])))
        for d in x.get("dots") or []:
            if not _q3_dark(d.get("col")):
                out.append((say, "%d) 예·아니요 괄호가 검정이 아닙니다(«%s» %s)" % (n, d.get("t"), d.get("col"))))
        if x.get("preCol") and not _q3_dark(x["preCol"]):
            out.append((say, "%d) «선순위(» 글씨가 검정이 아닙니다(%s)" % (n, x["preCol"])))
        for o in x.get("subopts") or []:
            cl = (o["cls"] or "").split()
            is_on = "on" in cl
            if st == "o" and o["t"] in sp:
                if not (is_on and o["ck"] and _q3_red(o["col"])):
                    out.append((say, "%d) 세부 항목 «%s»가 선택된 빨간 글씨가 아닙니다(on %s · 체크 %s · 색 %s)" % (n, o["t"], is_on, o["ck"], o["col"])))
            else:
                if is_on or o["ck"]:
                    out.append((say, "%d) 세부 항목 «%s»가 선택되어 있으면 안 됩니다" % (n, o["t"])))
                if not _q3_dark(o["col"]):
                    out.append((say, "%d) 세부 항목 «%s»가 검정이 아닙니다(%s)" % (n, o["t"], o["col"])))
    if r.get("dataG") != grade:
        out.append((say, "③번 항목 등급이 «%s»입니다(«%s» 기대)" % (r.get("dataG"), grade)))
    if r.get("gv") != _Q3_GRADE_LABEL.get(grade):
        out.append((say, "③번 배지 글씨가 «%s»입니다(«%s» 기대)" % (r.get("gv"), _Q3_GRADE_LABEL.get(grade))))
    red_grade = grade in ("r", "v")
    for nm, col in (("③ 제목", r.get("ttCol")), ("③ 번호", r.get("cnCol")), ("③ 배지", r.get("gvCol"))):
        if red_grade and not _q3_red(col):
            out.append((say, "%s 색이 빨간색이 아닙니다(%s)" % (nm, col)))
        if (not red_grade) and not _q3_grade_col(col, grade):
            out.append((say, "%s 색이 «%s» 항목 색(초록·주의)이 아닙니다(%s)" % (nm, _Q3_GRADE_LABEL.get(grade), col)))
    items = r.get("items") or []
    cnt = {"g": 0, "y": 0, "r": 0, "v": 0}
    for itx in items:
        g = itx.get("g")
        if g in cnt:
            cnt[g] += 1
    exp_lamp = "●안전(%d)/●주의(%d)/●위험(%d)/●매우위험(%d)" % (cnt["g"], cnt["y"], cnt["r"], cnt["v"])
    lamps = r.get("lamps") or []
    if len(lamps) < 2:
        out.append((say, "상단·Ⅱ 한눈 요약 신호등이 2곳에서 보이지 않습니다(%d곳)" % len(lamps)))
    for lp in lamps:
        if lp != exp_lamp:
            out.append((say, "신호등 «%s»가 항목 등급 합계(«%s»)와 다릅니다" % (lp, exp_lamp)))
    q3i = next((x for x in items if x.get("k") == "v16-item-q3"), None)
    if not q3i or q3i.get("g") != grade:
        out.append((say, "Ⅱ. 항목별 한눈 요약 ③번 등급이 «%s»입니다(«%s» 기대)" % ((q3i or {}).get("g"), grade)))
    if not r.get("led") or not r.get("ledApi"):
        out.append((say, "LED 계기판이 없거나 동작하지 않습니다(canvas %s · API %s)" % (r.get("led"), r.get("ledApi"))))
    if r.get("clipN"):
        out.append((say, "③번 안에 잘린 글씨 %d곳: %s" % (r.get("clipN"), " / ".join(r.get("clip") or []))))
    if (r.get("bodySW") or 0) > (r.get("bodyCW") or 0) + 1:
        out.append((say, "③번 본문이 가로로 넘칩니다(본문 %s > 칸 %s)" % (r.get("bodySW"), r.get("bodyCW"))))
    if r.get("liOut"):
        out.append((say, "③번 질문 줄 %d개가 본문 오른쪽 밖으로 넘칩니다" % r.get("liOut")))
    return out


def search_result3pQ3(ctx):
    """③번 1)~9) 부정문 통일·2)·3) 기타 빨간색 연동·오른쪽 O/X/— 콤보박스 9개 삭제 — 질문·선택지·색·상태·⑤⑥ 샘플 연동·신호등·LED·인쇄·모바일."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    a0 = raw.find("var Q3 = R16['③']")
    a1 = raw.find("function items16(c)", a0 if a0 > 0 else 0)
    q3raw = raw[a0:a1] if (a0 > 0 and a1 > a0) else raw
    rules = _inj_json(raw, _INJ_RB, _INJ_RE, "__3P_RULES")
    q3obj = (rules or {}).get("③") or {}
    q3q = [str(x.get("질문") or "") for x in (q3obj.get("문항") or [])]
    for t in _Q3_QTEXT:
        if t not in q3q:
            out.append(("파일", "새 질문 문구가 ③번 조견표(판정 조견표 JSON)에 없습니다: «%s»" % t))
    for t in _Q3_OLD_QTEXT:
        if t in q3q:
            out.append(("파일", "옛 질문 문구가 ③번 조견표에 남아 있습니다: «%s»" % t))
    for t in _Q3_QTEXT:
        if t in q3raw:
            out.append(("파일", "질문 문구가 조견표 밖 ③번 코드에 또 박혀 있습니다(중복 기준): «%s»" % t))
    if "v18-q3sel" in raw:
        out.append(("파일", "삭제한 오른쪽 콤보박스 클래스(v18-q3sel)가 파일에 남아 있습니다"))
    if "q3Combo" in raw:
        out.append(("파일", "삭제한 콤보박스 함수(q3Combo)가 파일에 남아 있습니다"))
    q3opts = q3obj.get("선택항목") or {}
    if q3opts.get("r3") != ['건물', '기타']:
        out.append(("파일", "③ 조견표 r3 = ['건물', '기타'] 선택지가 없습니다"))
    if list(q3opts.get("r2") or []) != ['건물', '토지', '대지권', '기타']:
        out.append(("파일", "③ 조견표 r2 = ['건물', '토지', '대지권', '기타'] 선택지가 없습니다"))
    if '임차권등기' not in (q3opts.get('r1b') or []):
        out.append(("파일", "③ 조견표 1) 선택 항목에 «임차권등기»가 없습니다(2026-12-22 이름표 통일)"))
    for badlit in ("'가처분', '가등기', '전세권', '지상권', '환매등기'", "'무단\\s*증축', '불법\\s*증축'"):
        if badlit in q3raw:
            out.append(("파일", "③번 옛 기준 배열이 본문 코드에 남아 있습니다: %s" % badlit))
    if ".v18-opt.hot" not in raw:
        out.append(("파일", "«기타» 빨간색 규칙(.v18-opt.hot)이 파일에 없습니다"))
    if "v18Chip" not in raw:
        out.append(("파일", "세부 항목 선택 표시(v18Chip)가 파일에 없습니다"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("③번", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        pg.wait_for_timeout(30)
        for cid, (stexp, grade, hotexp, pickexp) in _Q3_EXP.items():
            ok = pg.evaluate(_Q3_OPEN_JS, cid)
            if ok != "ok":
                out.append(("③번 %s" % cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            pg.wait_for_timeout(60)
            r = pg.evaluate(_Q3_READ_JS)
            out.extend(_q3_probs("③번 " + cid, r, stexp, grade, hotexp, pickexp, _Q3_SUBPICKS.get(cid)))
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경22180")
        if ok == "ok":
            pg.wait_for_timeout(60)
            pg.evaluate("() => { var it=document.getElementById('v16-item-q3'); if (it && !it.classList.contains('open')) it.querySelector('.v16-item-h').click(); }")
            cl = pg.evaluate(_Q3_CLICK_JS, {"idx": 3, "label": "공유지분"})
            if cl.get("err") or not cl.get("on") or cl.get("col") != "black":
                out.append(("클릭", "X(안전) 줄의 세부 항목을 선택했을 때 검정 글씨로 남지 않았습니다: %s" % (cl,)))
            cl = pg.evaluate(_Q3_CLICK_JS, {"idx": 1, "label": "토지"})
            if cl.get("err") or not cl.get("on") or cl.get("col") != "red":
                out.append(("클릭", "O(위험) 줄의 세부 항목을 선택했을 때 빨간 글씨가 되지 않았습니다: %s" % (cl,)))
            cl = pg.evaluate(_Q3_CLICK_JS, {"idx": 1, "label": "토지"})
            if cl.get("err") or cl.get("on") or cl.get("col") != "black":
                out.append(("클릭", "O 줄의 세부 항목을 다시 눌러 해제했을 때 검정으로 돌아오지 않았습니다: %s" % (cl,)))
            cl = pg.evaluate(_Q3_CLICK_JS, {"idx": 1, "label": "예"})
            if cl.get("err") or not cl.get("ck") or cl.get("col") != "red":
                out.append(("클릭", "«예» 표시를 눌렀을 때 체크·빨강이 유지되지 않았습니다: %s" % (cl,)))
            pg.emulate_media(media="print")
            pr = pg.evaluate("() => { var it=document.getElementById('v16-item-q3'); var b=it?it.querySelector('.v16-body'):null; return {disp:it?getComputedStyle(it).display:'', body:b?getComputedStyle(b).display:'', h:b?Math.round(b.getBoundingClientRect().height):0, selN:it?it.querySelectorAll('select').length:-1, txtLen:it?String(it.innerText||'').length:0}; }")
            pg.emulate_media(media="screen")
            if not pr.get("disp") or pr.get("disp") == "none" or pr.get("h", 0) < 200 or not pr.get("txtLen"):
                out.append(("인쇄", "인쇄 화면에서 ③번 본문이 보이지 않습니다: %s" % (pr,)))
            if pr.get("selN"):
                out.append(("인쇄", "인쇄 화면에 콤보박스가 남아 있습니다: %s개" % pr.get("selN")))
            _note(ctx, "③번 부정문·기타 연동: PC 1400에서 %d개 사건 실측 — 콤보박스 0개 · 질문 9개(부정문) · ⑤ 대지권미등기 3건+checks 1건→2) O·기타 빨강 · ⑥ 매각제외 8건→2)·3) O·기타 빨강 · 토지만 매각 1건→3) O·기타 빨강 · 위반건축물 «등재 없음» 오탐 0 · 선택 세부 항목 O만 빨강 · 신호등·Ⅱ 요약·LED·인쇄 연동" % len(_Q3_EXP))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        pg.close()
        pg = None

        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m, e=merrs: e.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda ex, e=merrs: e.append("pageerror: " + str(ex)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(110)
        mp.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        mp.wait_for_timeout(30)
        for cid in ("2025타경22180", "2025타경514170", "2024타경41234"):
            stexp, grade, hotexp, pickexp = _Q3_EXP[cid]
            ok = mp.evaluate(_Q3_OPEN_JS, cid)
            if ok != "ok":
                out.append(("모바일 " + cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            mp.wait_for_timeout(60)
            r = mp.evaluate(_Q3_READ_JS)
            out.extend(_q3_probs("모바일 " + cid, r, stexp, grade, hotexp, pickexp, _Q3_SUBPICKS.get(cid)))
        if merrs:
            out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
    except Exception as e:
        out.append(("③번", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


_Q1_QTEXT = [
    '전입세대열람의 이름과 실제 점유자가 일치하지 않나요?',
    '외국인체류확인서에, 외국인 점유자가 있나요?',
    '상가건물 임대차 현황서의 이름과 실제 점유자가 일치하지 않나요?',
    '체납 관리비가 있나요?',
    '유치권이 있나요?',
    '산소나 묘지가 있나요(분묘기지권)?',
    '주변도로를 제한없이 사용할 수 없나요?',
    '폐기물, 쓰레기 등이 있나요?',
    '토지가 오염되었나요?',
    '건물은 위반(불법)건축물이 있나요?',
    '건물에 누전, 누수, 동파되어 수리할 곳이 있나요?',
    '낙찰자 소유가 되지 않는, 수목, 농작물, 컨테이너 등이 있나요?',
    '경매신청금액이 작아 채무를 변제하여 경매가 취소될 가능성이 있나요?',
    '경매신청채권자가 받을 배당금이 없어 경매가 취소될 가능성이 있나요?',
    '공유자 등이 우선매수신청한 사실이 있나요?'
]
_Q1_OLD_QTEXT = [
    '체납 관리비(공용부분)가 있는지',
    '경매부동산에 유치권이 있는지',
    '경매부동산에 산소나 묘지가 있는지',
    '경매부동산의 주변도로를 제한없이 사용이 가능한지',
    '경매부동산에 폐기물, 쓰레기 등이 있는지',
    '경매부동산 토지가 오염되었는지',
    '경매부동산 건물에 누전이나 누수 등 수리할 곳이 있는지',
    '낙찰자 소유가 되지 않는, 수목, 농작물, 컨테이너 등이 있는지'
]
_Q1_LEAD = '※ 법원 등에서 제공하는 내용과 실제는 다를 수 있으니, 별도 경매부동산을 꼭 현장실사하여 직접 확인해보셔야 할 사항입니다.'
_Q1_OLD_LEAD = '☞ 경매부동산 현장실사를 직접 확인해보셔야 할 사항입니다.'
_Q1_CHK = {
    'o': '(☑예  □아니오)',
    'x': '(□예  ☑아니오)',
    'na': '(□예  □아니오)',
}
_Q1_FIXED_NA = (0, 1, 2, 8, 13)
# 2026-12-27 ① 15) 공유자 등 우선매수신청 — 예여도 주의(노랑 y). 이 자리의 «예» 줄은 빨강이 아니라 주의(노랑 #A87800).
_Q1_YELLOW_O = (14,)
_Q1_EXP = {
    '2024타경41234': '---xoo---o-x---',
    '2025타경514170': '---o-----x-xx--',
    '2025타경8582': '---o--------x--',
    '2025타경65139': '---------o--o--',
    '2025타경1187': '------o--x-oo--',
    '2025타경54777': '---------------',
    '2025타경1422': '---------------',
    '2025타경102711': '---------------',
    '2025타경649': '----x-o-----x--',
    '2025타경10837': '----xx------o--',
    '2025타경1724': '----o----x-ox--',
    '2026타경17': '------------o--',
}
_Q1_MOBILE = ('2024타경41234', '2025타경514170', '2025타경65139', '2025타경54777', '2026타경17')
_Q1_OPEN_JS = """(cid) => {
  try {
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return 'case_not_found';
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""
_Q1_READ_JS = r"""() => {
  try {
    var it = document.getElementById('v16-item-q1');
    if (!it) return {err: 'no_item'};
    if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var rawtx = function (e) { return e ? String(e.textContent || '') : ''; };
    var rgb = function (c) { var m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
    var head = it.querySelector('.v16-item-h');
    var lis = Array.prototype.slice.call(it.querySelectorAll('.v16-q1 > li'));
    var rows = lis.map(function (li) {
      var q = li.querySelector('.qt'), chk = li.querySelector('.v16-q1chk');
      var qtext = '';
      Array.prototype.forEach.call(q.childNodes, function (nd) { if (nd.nodeType === 3) qtext += nd.textContent; });
      var cs = chk ? getComputedStyle(chk) : null;
      var yesEl = chk ? chk.querySelector('.v16-q1yes') : null;
      var desc = chk ? Array.prototype.slice.call(chk.querySelectorAll('*')).map(function (e) {
        return {cls: String(e.className || ''), txt: rawtx(e), col: rgb(getComputedStyle(e).color)};
      }) : [];
      return {
        n: li.getAttribute('data-n'), st: (String(li.className).match(/st-(o|x|na)/) || [])[1] || '',
        no: txt(li.querySelector('.no')), noCol: rgb(getComputedStyle(li.querySelector('.no')).color),
        qt: qtext.replace(/\s+/g, ' ').trim(), qtCol: rgb(getComputedStyle(q).color),
        chk: chk ? rawtx(chk) : null, chkCol: cs ? rgb(cs.color) : null,
        chkDesc: desc, yesTxt: yesEl ? rawtx(yesEl) : null, yesCol: yesEl ? rgb(getComputedStyle(yesEl).color) : null,
        chkDeco: cs ? String(cs.textDecorationLine || cs.textDecoration || '') : '',
        chkN: li.querySelectorAll('.v16-q1chk').length,
        oldRes: li.querySelector('.v16-q1r') ? txt(li.querySelector('.v16-q1r')) : null
      };
    });
    var gv = it.querySelector('.v16-gv');
    var body = it.querySelector('.v16-body');
    var lead = it.querySelector('.v16-lead');
    var clips = [];
    if (body) {
      Array.prototype.forEach.call(body.querySelectorAll('*'), function (e) {
        if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clips.push((e.className || e.tagName) + ':' + txt(e).slice(0, 16));
      });
    }
    var lamps = Array.prototype.slice.call(document.querySelectorAll('#v16-root .v16-lamps')).map(txt);
    var items = Array.prototype.slice.call(document.querySelectorAll('#v16-zone .v16-item')).map(function (x) {
      return {k: x.id || '', g: x.getAttribute('data-g'), t: txt(x.querySelector('.v16-tt'))};
    });
    return {
      err: '', dataG: it.getAttribute('data-g'),
      cnCol: rgb(getComputedStyle(head.querySelector('.v16-cn')).color),
      ttCol: rgb(getComputedStyle(head.querySelector('.v16-tt')).color),
      gv: txt(gv), gvCol: rgb(getComputedStyle(gv).color),
      lead: lead ? txt(lead) : null, leadCol: lead ? rgb(getComputedStyle(lead).color) : null,
      rows: rows, selN: it.querySelectorAll('select').length, inpN: it.querySelectorAll('input').length,
      docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth,
      bodySW: body ? body.scrollWidth : 0, bodyCW: body ? body.clientWidth : 0,
      clip: clips.slice(0, 4), clipN: clips.length,
      lamps: lamps, items: items,
      kfloat: !!document.getElementById('v16-kfloat'), kmin: !!document.getElementById('v16-kfloat-min')
    };
  } catch (e) { return {err: 'err:' + String(e).slice(0, 140)}; }
}"""

_Q1_GRADE_LABEL = {'g': '안전', 'y': '주의', 'r': '위험', 'v': '매우위험'}


def _q1_probs(say, r, stexp):
    out = []
    if r.get("err"):
        return [(say, "①번 화면을 읽지 못했습니다(%s)" % r.get("err"))]
    if r.get("selN") or r.get("inpN"):
        out.append((say, "①번에 콤보박스·선택칸이 남아 있습니다(select %d · input %d)" % (r.get("selN"), r.get("inpN"))))
    if r.get("lead") != _Q1_LEAD:
        out.append((say, "①번 안내 문구가 «%s»입니다(«%s» 기대)" % (r.get("lead"), _Q1_LEAD)))
    if not _q3_dark(r.get("leadCol")) and not _q3_red(r.get("leadCol")):
        out.append((say, "①번 안내 문구 색이 검정·빨강이 아닙니다(%s)" % (r.get("leadCol"),)))
    rows = r.get("rows") or []
    if len(rows) != len(_Q1_QTEXT):
        return out + [(say, "①번 질문이 %d개가 아닙니다(%d개)" % (len(_Q1_QTEXT), len(rows)))]
    got = "".join("-" if x["st"] == "na" else x["st"] for x in rows)
    if got != stexp:
        out.append((say, "1)~15) 판정이 «%s»입니다(«%s» 기대)" % (got, stexp)))
        return out
    for i, x in enumerate(rows):
        n = i + 1
        if str(x.get("n")) != str(n):
            out.append((say, "%d) 줄 번호(data-n)가 %s입니다" % (n, x.get("n"))))
        if x.get("qt") != _Q1_QTEXT[i]:
            out.append((say, "%d) 질문 문구가 «%s»입니다(«%s» 기대)" % (n, x.get("qt"), _Q1_QTEXT[i])))
        if x.get("oldRes") is not None:
            out.append((say, "%d) 옛 판정 글씨(.v16-q1r)가 남아 있습니다(«%s»)" % (n, x.get("oldRes"))))
        if x.get("chkN") != 1:
            out.append((say, "%d) 두 칸 체크 표기(.v16-q1chk)가 1개가 아닙니다(%s개)" % (n, x.get("chkN"))))
        want = _Q1_CHK.get(x["st"], "")
        if x.get("chk") != want:
            out.append((say, "%d) 줄 끝 체크 표기가 «%s»입니다(«%s» 기대)" % (n, x.get("chk"), want)))
        deco = "line-through" in (x.get("chkDeco") or "")
        if x["st"] == "na" and not deco:
            out.append((say, "%d) 문서 표시 없음(가로선)인데 취소선이 없습니다(«%s»)" % (n, x.get("chk"))))
        if x["st"] != "na" and deco:
            out.append((say, "%d) %s인데 체크 표기에 취소선이 그어져 있습니다" % (n, "예" if x["st"] == "o" else "아니오")))
        if x["st"] == "o":
            yel = i in _Q1_YELLOW_O
            okc = (lambda c: _q3_grade_col(c, "y")) if yel else _q3_red
            gname = "주의(노랑) 글씨" if yel else "빨간 글씨"
            if not okc(x.get("noCol")) or not okc(x.get("qtCol")):
                out.append((say, "%d) 예인데 번호·문장이 %s가 아닙니다(번호 %s · 질문 %s)" % (n, gname, x.get("noCol"), x.get("qtCol"))))
            if not _q3_dark(x.get("chkCol")):
                out.append((say, "%d) 예 줄의 체크 표기 바탕(괄호·□아니오)이 검정이 아닙니다(%s)" % (n, x.get("chkCol"))))
            desc = x.get("chkDesc") or []
            if len(desc) != 1 or "v16-q1yes" not in (desc[0].get("cls") or "") or desc[0].get("txt") != "☑예" or not okc(desc[0].get("col")):
                out.append((say, "%d) 예 줄에서 «☑예» 한 부분만 %s 요소로 감싸지지 않았습니다(자식 %s)" % (n, gname, desc)))
            if x.get("yesTxt") != "☑예" or not okc(x.get("yesCol")):
                out.append((say, "%d) 예 줄의 «☑예»가 %s가 아닙니다(«%s» · %s)" % (n, gname, x.get("yesTxt"), x.get("yesCol"))))
        else:
            if not _q3_dark(x.get("chkCol")) or not _q3_dark(x.get("noCol")) or not _q3_dark(x.get("qtCol")):
                out.append((say, "%d) %s인데 검정 글씨가 아닙니다(번호 %s · 질문 %s · 체크 %s)" % (n, "아니오" if x["st"] == "x" else "가로선", x.get("noCol"), x.get("qtCol"), x.get("chkCol"))))
            if x.get("chkDesc") or x.get("yesTxt") is not None:
                out.append((say, "%d) %s인데 체크 표기 안에 빨간 «☑예» 요소가 남아 있습니다(%s)" % (n, "아니오" if x["st"] == "x" else "가로선", x.get("chkDesc"))))
    for idx in _Q1_FIXED_NA:
        rr = rows[idx]
        if rr["st"] != "na" or not ("line-through" in (rr.get("chkDeco") or "")) or rr.get("chk") != _Q1_CHK["na"]:
            out.append((say, "%d) 판단 불가 고정 항목이 «(□예  □아니오)» 가로선이 아닙니다(st-%s · %s · %s)" % (idx + 1, rr["st"], rr.get("chk"), rr.get("chkDeco"))))
    grade = "r" if any(ch == "o" and i not in _Q1_YELLOW_O for i, ch in enumerate(got)) else "y"
    if r.get("dataG") != grade:
        out.append((say, "①번 항목 등급이 «%s»입니다(«%s» 기대)" % (r.get("dataG"), grade)))
    if r.get("gv") != _Q1_GRADE_LABEL.get(grade):
        out.append((say, "①번 배지 글씨가 «%s»입니다(«%s» 기대)" % (r.get("gv"), _Q1_GRADE_LABEL.get(grade))))
    red_grade = grade in ("r", "v")
    for nm, col in (("① 번호", r.get("cnCol")), ("① 제목", r.get("ttCol")), ("① 배지", r.get("gvCol"))):
        if red_grade and not _q3_red(col):
            out.append((say, "%s 색이 빨간색이 아닙니다(%s)" % (nm, col)))
        if (not red_grade) and not _q3_grade_col(col, grade):
            out.append((say, "%s 색이 «%s» 항목 색(초록·주의)이 아닙니다(%s)" % (nm, _Q1_GRADE_LABEL.get(grade), col)))
    items = r.get("items") or []
    if len(items) != 7:
        out.append((say, "Ⅱ. 한눈 요약 항목이 7개가 아닙니다(%d개)" % len(items)))
    cnt = {"g": 0, "y": 0, "r": 0, "v": 0}
    for itx in items:
        g = itx.get("g")
        if g in cnt:
            cnt[g] += 1
    exp_lamp = "●안전(%d)/●주의(%d)/●위험(%d)/●매우위험(%d)" % (cnt["g"], cnt["y"], cnt["r"], cnt["v"])
    lamps = r.get("lamps") or []
    if len(lamps) < 2:
        out.append((say, "상단·Ⅱ 한눈 요약 신호등이 2곳에서 보이지 않습니다(%d곳)" % len(lamps)))
    for lp in lamps:
        if lp != exp_lamp:
            out.append((say, "신호등 «%s»가 항목 등급 합계(«%s»)와 다릅니다" % (lp, exp_lamp)))
    q1i = next((x for x in items if x.get("k") == "v16-item-q1"), None)
    if not q1i or q1i.get("g") != grade:
        out.append((say, "Ⅱ. 항목별 한눈 요약 ①번 등급이 «%s»입니다(«%s» 기대)" % ((q1i or {}).get("g"), grade)))
    vi = next((x for x in items if x.get("k") == "v16-item-viol"), None)
    if not vi or "위반건축물" not in (vi.get("t") or ""):
        out.append((say, "Ⅱ. 한눈 요약 ⑦번(불법증축 등 위반건축물) 항목이 사라졌습니다"))
    else:
        exp7 = "r" if got[9] == "o" else "g"
        if vi.get("g") != exp7:
            out.append((say, "⑦번 등급(«%s»)이 ①번 10) 판정(«%s»)과 다릅니다" % (vi.get("g"), got[9])))
    if r.get("clipN"):
        out.append((say, "①번 안에 잘린 글씨 %d곳: %s" % (r.get("clipN"), " / ".join(r.get("clip") or []))))
    if (r.get("bodySW") or 0) > (r.get("bodyCW") or 0) + 1:
        out.append((say, "①번 본문이 가로로 넘칩니다(본문 %s > 칸 %s)" % (r.get("bodySW"), r.get("bodyCW"))))
    if (r.get("docSW") or 0) > (r.get("docCW") or 0) + 1:
        out.append((say, "화면에서 가로로 넘칩니다(문서 %s > 창 %s)" % (r.get("docSW"), r.get("docCW"))))
    if not r.get("kfloat") or not r.get("kmin"):
        out.append((say, "카카오톡 상담하기 버튼·접기 단추가 사라졌습니다(kfloat %s · min %s)" % (r.get("kfloat"), r.get("kmin"))))
    return out


def _strip_inj(raw):
    """조견표 주입 블록 두 개를 지운 본문 — 옛 중복 기준 상수 잔존 검사용."""
    out = raw
    for b, e in (("/*:3P_RULES_INJECT_BEGIN:*/", "/*:3P_RULES_INJECT_END:*/"), ("/*:3P_SIGNAL_INJECT_BEGIN:*/", "/*:3P_SIGNAL_INJECT_END:*/")):
        while b in out and e in out and out.index(b) < out.index(e):
            i0 = out.index(b); i1 = out.index(e) + len(e)
            out = out[:i0] + "/*injected*/" + out[i1:]
    return out


def _inj_json(raw, begin, end, var):
    """pv-deploy/index.html 안의 조견표 주입 블록(window.__3P_RULES / window.__3P_SIGNAL)을 JSON으로 읽는다."""
    if begin not in raw or end not in raw:
        return None
    try:
        seg = raw[raw.index(begin) + len(begin): raw.index(end)].strip()
        pre = "window." + var + " = "
        if not seg.startswith(pre) or not seg.endswith(";"):
            return None
        return json.loads(seg[len(pre):-1])
    except Exception:
        return None


_INJ_RB = "/*:3P_RULES_INJECT_BEGIN:*/"
_INJ_RE = "/*:3P_RULES_INJECT_END:*/"
_INJ_SB = "/*:3P_SIGNAL_INJECT_BEGIN:*/"
_INJ_SE = "/*:3P_SIGNAL_INJECT_END:*/"


def search_result3pQ1(ctx):
    """3페이지 ①번 워드 원안 1)~15) 두 칸 체크·가로선 — 문구·예(빨강)/아니오(검정)/가로선 취소선·원자료 판정·새 안내 문구·① 헤더·Ⅱ 요약·⑦ 연동·PC 1400·모바일 390 실측."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    a0 = raw.find("var Q1_NEU")
    a1 = raw.find("function q3Flags", a0 if a0 > 0 else 0)
    q1raw = raw[a0:a1] if (a0 > 0 and a1 > a0) else raw
    if a0 < 0:
        out.append(("파일", "①번 새 판정 코드(Q1_NEU·q1Judge·q1Set)가 파일에 없습니다"))
    rules = _inj_json(raw, _INJ_RB, _INJ_RE, "__3P_RULES")
    if rules is None:
        out.append(("파일", "판정 조견표 주입 블록(/*:3P_RULES_INJECT_BEGIN:*/ … window.__3P_RULES = JSON)이 없습니다"))
    q1obj = (rules or {}).get("①") or {}
    q1q = [str(x.get("질문") or "") for x in (q1obj.get("문항") or [])]
    for t in _Q1_QTEXT:
        if t not in q1q:
            out.append(("파일", "새 질문 문구가 ①번 조견표(판정 조견표 JSON)에 없습니다: «%s»" % t))
    for t in _Q1_OLD_QTEXT:
        if t in q1q:
            out.append(("파일", "옛 질문 문구가 ①번 조견표에 남아 있습니다: «%s»" % t))
    for t in _Q1_QTEXT:
        if t in q1raw:
            out.append(("파일", "질문 문구가 조견표 밖 ①번 코드에 또 박혀 있습니다(중복 기준): «%s»" % t))
    for badtok in ("o: ['체납관리비']", "o: ['유치권']", "o: ['분묘기지권']", "'맹지', '주변도로 유무'", "function q1Fee("):
        if badtok in q1raw or badtok in raw:
            out.append(("파일", "①번 옛 판정 코드가 남아 있습니다: %s" % badtok))
    q1keys = json.dumps(q1obj.get("기준") or {}, ensure_ascii=False)
    for key in ("관리비", "유치권", "분묘", "맹지", "폐기물", "위반", "누전", "수목"):
        if key not in q1keys:
            out.append(("파일", "①번 판정 기준어(«%s»)가 ①번 조견표에 없습니다" % key))
        if key in q1raw:
            out.append(("파일", "①번 판정 기준어(«%s»)가 조견표 밖 ①번 코드에 다시 박혀 있습니다" % key))
    fixedn = len([x for x in (q1obj.get("문항") or []) if x.get("자동") == "가로줄고정"])
    if fixedn != len(_Q1_FIXED_NA):
        out.append(("파일", "①번 무조건 판단 불가(가로줄 고정)가 %d개입니다(%d개 기대)" % (fixedn, len(_Q1_FIXED_NA))))
    if "st: 'na'" in q1raw:
        out.append(("파일", "①번 코드에 옛 «st: 'na'» 고정 문구가 남아 있습니다"))
    if "q1[9].st === 'o'" not in raw:
        out.append(("파일", "⑦번 등급을 ①번 10) 판정과 묶는 코드(q1[9].st === 'o')가 파일에 없습니다"))
    if _Q1_LEAD not in raw:
        out.append(("파일", "①번 새 안내 문구가 파일에 없습니다"))
    if _Q1_OLD_LEAD in raw:
        out.append(("파일", "①번 옛 안내 문구가 파일에 남아 있습니다"))
    if "v16-q1chk" not in raw:
        out.append(("파일", "①번 두 칸 체크 클래스(v16-q1chk)가 파일에 없습니다"))
    if "v16-q1r" in raw:
        out.append(("파일", "①번 옛 판정 글씨 클래스(v16-q1r)가 파일에 남아 있습니다"))
    for st_key in ("o", "x", "na"):
        if _Q1_CHK[st_key] not in raw:
            out.append(("파일", "①번 두 칸 체크 표기 «%s»가 파일에 없습니다" % _Q1_CHK[st_key]))
    if ".v16-q1 > li.st-na .v16-q1chk" not in raw or "text-decoration: line-through" not in raw:
        out.append(("파일", "①번 판단 불가 줄(li.st-na)에만 가로선을 긋는 규칙이 파일에 없습니다"))
    if ".v16-q1 > li.st-o .v16-q1yes" not in raw or "chkHtml" not in raw:
        out.append(("파일", "①번 «☑예»만 빨간 규칙(.v16-q1yes)이 파일에 없습니다"))
    if ".v16-q1 > li.st-o .v16-q1chk" in raw:
        out.append(("파일", "①번 예 줄의 체크 표기 전체를 빨간색으로 칠하는 옛 규칙이 남아 있습니다"))
    if '\'<li class="st-\' + x.st' not in raw:
        out.append(("파일", "①번 판정 상태 클래스(st-o/x/na) 출력이 파일에 없습니다"))
    if "불법증축 등 위반건축물이 있나요?" not in raw:
        out.append(("파일", "Ⅱ. 한눈 요약 ⑦번(불법증축 등 위반건축물) 항목이 파일에서 사라졌습니다"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("①번", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        pg.wait_for_timeout(30)
        for cid, stexp in _Q1_EXP.items():
            ok = pg.evaluate(_Q1_OPEN_JS, cid)
            if ok != "ok":
                out.append(("①번 %s" % cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            pg.wait_for_timeout(60)
            r = pg.evaluate(_Q1_READ_JS)
            out.extend(_q1_probs("①번 " + cid, r, stexp))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        pg.close()
        pg = None

        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m, e=merrs: e.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda ex, e=merrs: e.append("pageerror: " + str(ex)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(110)
        mp.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        mp.wait_for_timeout(30)
        for cid in _Q1_MOBILE:
            stexp = _Q1_EXP[cid]
            ok = mp.evaluate(_Q1_OPEN_JS, cid)
            if ok != "ok":
                out.append(("모바일 " + cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            mp.wait_for_timeout(60)
            r = mp.evaluate(_Q1_READ_JS)
            out.extend(_q1_probs("모바일 " + cid, r, stexp))
        if merrs:
            out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
        _note(ctx, "①번 1)~15): PC 1400에서 %d개 사건 실측 — 두 칸 체크(☑예 빨강/☑아니오 검정/□예 □아니오 가로선 취소선) · 1)·2)·3)·9) 가로선 고정 · 원자료 미기재→가로선 · 새 안내 문구 · ① 헤더·Ⅱ 요약·⑦ 연동" % len(_Q1_EXP))
    except Exception as e:
        out.append(("①번", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


_PYRED_CASES_PC = ("2024타경41234", "2025타경514170", "2025타경54777")
_PYRED_CASES_MOB = ("2024타경41234", "2025타경54777")
_PYRED_READ_JS = r"""() => {
  try {
    var rgb = function (c) { var m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var rawtx = function (e) { return e ? String(e.textContent || '') : ''; };
    ['q1', 'ten', 'q3', 'occ', 'unreg', 'noown', 'viol'].forEach(function (k) {
      var it = document.getElementById('v16-item-' + k);
      if (it && !it.classList.contains('open')) it.querySelector('.v16-item-h').click();
    });
    var q1it = document.getElementById('v16-item-q1');
    if (!q1it) return {err: 'no_q1'};
    var q1 = Array.prototype.slice.call(q1it.querySelectorAll('.v16-q1 > li')).map(function (li) {
      var sp = li.querySelector('.v16-q1chk'), q = li.querySelector('.qt');
      var kids = sp ? Array.prototype.slice.call(sp.querySelectorAll('*')).map(function (e) {
        return {cls: String(e.className || ''), txt: rawtx(e), col: rgb(getComputedStyle(e).color)};
      }) : [];
      var cs = sp ? getComputedStyle(sp) : null;
      return {
        n: li.getAttribute('data-n'), st: (String(li.className).match(/st-(o|x|na)/) || [])[1] || '',
        chk: sp ? rawtx(sp) : '', spCol: cs ? rgb(cs.color) : null,
        deco: cs ? String(cs.textDecorationLine || cs.textDecoration || '') : '',
        kids: kids, qtCol: q ? rgb(getComputedStyle(q).color) : null
      };
    });
    var q3it = document.getElementById('v16-item-q3');
    if (!q3it) return {err: 'no_q3'};
    var q3 = Array.prototype.slice.call(q3it.querySelectorAll('.v18-q3 > li')).map(function (li) {
      var q = li.querySelector('.qt');
      var opts = Array.prototype.slice.call(li.querySelectorAll('.qt .v18-opt')).map(function (o) {
        var inp = o.querySelector('input');
        return {t: txt(o), cls: String(o.className || ''), ck: !!(inp && inp.checked), col: rgb(getComputedStyle(o).color)};
      });
      var dots = Array.prototype.slice.call(li.querySelectorAll('.v18-ot')).map(function (e) {
        return {t: txt(e), col: rgb(getComputedStyle(e).color)};
      });
      return {
        n: li.getAttribute('data-n'), st: (String(li.className).match(/st-(o|x|na)/) || [])[1] || '',
        opts: opts, dots: dots, qtCol: q ? rgb(getComputedStyle(q).color) : null
      };
    });
    var other = [];
    ['ten', 'occ', 'unreg', 'noown', 'viol'].forEach(function (k) {
      var it = document.getElementById('v16-item-' + k);
      if (!it) { other.push({k: k, err: 'missing'}); return; }
      var checkables = it.querySelectorAll('.v16-q1chk, .v18-opt.yn-yes, .v18-opt.yn-no, input[type=checkbox]').length;
      var badEls = Array.prototype.slice.call(it.querySelectorAll('*')).filter(function (e) {
        if (e.children.length) return false;
        var t = String(e.textContent || '').trim();
        return /아니[오요]|☑|□/.test(t);
      }).map(function (e) { return {cls: String(e.className || e.tagName), txt: txt(e).slice(0, 40), col: rgb(getComputedStyle(e).color)}; });
      other.push({k: k, checkables: checkables, badEls: badEls, hasTokens: /아니[오요]|☑|□/.test(String(it.innerText || ''))});
    });
    return {err: '', q1: q1, q3: q3, other: other,
      sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth};
  } catch (e) { return {err: 'err:' + String(e).slice(0, 140)}; }
}"""


def _pyred_probs(say, r, q1exp, q3exp):
    out = []
    if r.get("err"):
        return [(say, "화면을 읽지 못했습니다(%s)" % r.get("err"))]
    q1 = r.get("q1") or []
    if len(q1) != len(_Q1_QTEXT):
        out.append((say, "①번 질문 줄이 %d개가 아닙니다(%d개)" % (len(_Q1_QTEXT), len(q1))))
    else:
        got = "".join("-" if x["st"] == "na" else x["st"] for x in q1)
        if got != q1exp:
            out.append((say, "①번 판정이 «%s»입니다(«%s» 기대)" % (got, q1exp)))
        for i, x in enumerate(q1):
            n = i + 1
            st = x["st"]
            want = _Q1_CHK.get(st, "")
            if x.get("chk") != want:
                out.append((say, "①번 %d) 체크 표기가 «%s»입니다(«%s» 기대)" % (n, x.get("chk"), want)))
            kids = x.get("kids") or []
            if st == "o":
                if not _q3_dark(x.get("spCol")):
                    out.append((say, "①번 %d) 예 줄의 괄호·«□아니오»가 검정이 아닙니다(%s)" % (n, x.get("spCol"))))
                if len(kids) != 1 or "v16-q1yes" not in (kids[0].get("cls") or "") or kids[0].get("txt") != "☑예" or not _q3_red(kids[0].get("col")):
                    out.append((say, "①번 %d) 예 줄에서 «☑예» 한 부분만 빨간 요소가 아닙니다(%s)" % (n, kids)))
                if not _q3_red(x.get("qtCol")):
                    out.append((say, "①번 %d) 예 줄의 문장이 빨간 글씨가 아닙니다(%s)" % (n, x.get("qtCol"))))
            else:
                if not _q3_dark(x.get("spCol")):
                    out.append((say, "①번 %d) %s 줄의 체크 표기가 검정이 아닙니다(%s)" % (n, "아니오" if st == "x" else "가로선", x.get("spCol"))))
                if kids:
                    out.append((say, "①번 %d) %s 줄 체크 표기 안에 다른 색 요소가 있습니다(%s)" % (n, "아니오" if st == "x" else "가로선", kids)))
                if not _q3_dark(x.get("qtCol")):
                    out.append((say, "①번 %d) %s 줄의 문장이 검정이 아닙니다(%s)" % (n, "아니오" if st == "x" else "가로선", x.get("qtCol"))))
                if st == "na" and "line-through" not in (x.get("deco") or ""):
                    out.append((say, "①번 %d) 가로선 줄에 취소선이 없습니다" % n))
    q3 = r.get("q3") or []
    if len(q3) != 9:
        out.append((say, "③번 질문 줄이 9개가 아닙니다(%d개)" % len(q3)))
    else:
        got3 = "".join("-" if x["st"] == "na" else x["st"] for x in q3)
        if got3 != q3exp:
            out.append((say, "③번 판정이 «%s»입니다(«%s» 기대)" % (got3, q3exp)))
        for i, x in enumerate(q3):
            n = i + 1
            st = x["st"]
            optmap = {o.get("t"): o for o in (x.get("opts") or [])}
            yes = optmap.get("예")
            no = optmap.get("아니요")
            if not yes or not no:
                out.append((say, "③번 %d) «예»·«아니요» 선택지가 없습니다" % n))
                continue
            if st == "o":
                if not yes.get("ck") or not _q3_red(yes.get("col")):
                    out.append((say, "③번 %d) 예 줄에서 «예»가 체크된 빨강이 아닙니다(%s · %s)" % (n, yes.get("ck"), yes.get("col"))))
                if no.get("ck") or not _q3_dark(no.get("col")):
                    out.append((say, "③번 %d) 예 줄에서 «아니요»가 검정 미체크가 아닙니다(%s · %s)" % (n, no.get("ck"), no.get("col"))))
                if not _q3_red(x.get("qtCol")):
                    out.append((say, "③번 %d) 예 줄의 문장이 빨간 글씨가 아닙니다(%s)" % (n, x.get("qtCol"))))
            else:
                if yes.get("ck") or not _q3_dark(yes.get("col")):
                    out.append((say, "③번 %d) %s 줄에서 «예»가 검정 미체크가 아닙니다(%s · %s)" % (n, st, yes.get("ck"), yes.get("col"))))
                if no.get("ck") != (st == "x") or not _q3_dark(no.get("col")):
                    out.append((say, "③번 %d) %s 줄에서 «아니요»가 검정 표시가 아닙니다(%s · %s)" % (n, st, no.get("ck"), no.get("col"))))
                if not _q3_dark(x.get("qtCol")):
                    out.append((say, "③번 %d) %s 줄의 문장이 검정이 아닙니다(%s)" % (n, st, x.get("qtCol"))))
            for d in x.get("dots") or []:
                if not _q3_dark(d.get("col")):
                    out.append((say, "③번 %d) 예·아니요 괄호 «%s»가 검정이 아닙니다(%s)" % (n, d.get("t"), d.get("col"))))
    for o in r.get("other") or []:
        if o.get("err"):
            out.append((say, "%s번 항목을 찾지 못했습니다" % o.get("k")))
            continue
        if o.get("checkables"):
            out.append((say, "%s번 안에 예/아니오 선택 칸이 %d개 있습니다" % (o.get("k"), o.get("checkables"))))
        if o.get("hasTokens") or o.get("badEls"):
            out.append((say, "%s번 안에 «아니오/☑/□» 표시가 남아 있습니다: %s" % (o.get("k"), (o.get("badEls") or [])[:2])))
    if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
        out.append((say, "가로로 넘칩니다(문서 %s > 창 %s)" % (r.get("sw"), r.get("cw"))))
    return out


def search_result3pYesRed(ctx):
    """3페이지 ①~⑦ 체크된 «예»만 빨간색 — ①·③ 체크 표기는 ☑예만 빨강 #dc2626, 괄호·□아니오·☑아니오·가로선은 검정 #1e293b, ②·④~⑦에는 예/아니오 표시 0을 PC 1400·모바일 390 실측."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    if ".v16-q1 > li.st-o .v16-q1yes" not in raw or "v16-q1yes" not in raw:
        out.append(("파일", "①번 «☑예»만 빨간 규칙(.v16-q1yes)이 파일에 없습니다"))
    if ".v16-q1 > li.st-o .v16-q1chk" in raw:
        out.append(("파일", "①번 예 줄의 체크 표기 전체를 빨간색으로 칠하는 옛 규칙이 남아 있습니다"))
    if ".v18-q3 > li.st-o .v18-ot" in raw:
        out.append(("파일", "③번 예 줄의 괄호까지 빨간색으로 칠하는 옛 규칙이 남아 있습니다"))
    if ".v18-ot { font-weight: 700; color: #1e293b; }" not in raw:
        out.append(("파일", "③번 괄호(.v18-ot)를 검정 #1e293b로 고정하는 규칙이 파일에 없습니다"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("예빨강", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        pg.wait_for_timeout(30)
        for cid in _PYRED_CASES_PC:
            ok = pg.evaluate(_Q1_OPEN_JS, cid)
            if ok != "ok":
                out.append(("PC " + cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            pg.wait_for_timeout(60)
            r = pg.evaluate(_PYRED_READ_JS)
            out.extend(_pyred_probs("PC " + cid, r, _Q1_EXP[cid], _Q3_EXP[cid][0]))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        pg.close()
        pg = None

        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m, e=merrs: e.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda ex, e=merrs: e.append("pageerror: " + str(ex)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(110)
        mp.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        mp.wait_for_timeout(30)
        for cid in _PYRED_CASES_MOB:
            ok = mp.evaluate(_Q1_OPEN_JS, cid)
            if ok != "ok":
                out.append(("모바일 " + cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            mp.wait_for_timeout(60)
            r = mp.evaluate(_PYRED_READ_JS)
            out.extend(_pyred_probs("모바일 " + cid, r, _Q1_EXP[cid], _Q3_EXP[cid][0]))
        if merrs:
            out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))
        _note(ctx, "①~⑦ 예빨강 실측: PC 1400 %d사건 + 모바일 390 %d사건 — ①·③ ☑예만 빨강 · 괄호·□아니오·☑아니오·가로선 검정 · ②·④~⑦ 예/아니오 표시 0" % (len(_PYRED_CASES_PC), len(_PYRED_CASES_MOB)))
    except Exception as e:
        out.append(("예빨강", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


_AICHAT_READ_JS = r"""() => {
  try {
    var q = function (s) { return document.querySelector(s); };
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var rgb = function (c) { var m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
    var R = function (e) { if (!e) return null; var r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
    var LN = function (e) {
      if (!e) return null;
      var rg = document.createRange(); rg.selectNodeContents(e);
      var rs = Array.prototype.slice.call(rg.getClientRects()).filter(function (x) { return x.width > 0 && x.height > 0; });
      var tops = []; rs.forEach(function (x) { var t = Math.round(x.top * 10) / 10; if (!tops.some(function (v) { return Math.abs(v - t) < 3; })) tops.push(t); });
      var s = getComputedStyle(e), mw = 0;
      rs.forEach(function (x) { if (x.width > mw) mw = x.width; });
      var iw = e.clientWidth - parseFloat(s.paddingLeft || '0') - parseFloat(s.paddingRight || '0');
      return {n: tops.length, tw: Math.round(mw * 100) / 100, iw: Math.round(iw * 100) / 100, sw: e.scrollWidth, cw: e.clientWidth};
    };
    var GR = function (e) {
      if (!e) return null;
      var s = getComputedStyle(e);
      return {cls: String(e.className || ''), disp: s.display, gtc: s.gridTemplateColumns, gap: s.columnGap};
    };
    var kf = document.getElementById('v16-kfloat');
    var veil = document.getElementById('v16-ac');
    var win = q('#v16-ac .ac-win');
    var cta = document.getElementById('v16-ac-cta');
    var kak = document.getElementById('v16-ac-kakao'), tel = document.getElementById('v16-ac-tel');
    var qna = (window.v16 && window.v16.acQna) ? window.v16.acQna : null;
    return {
      iw: window.innerWidth, ih: window.innerHeight,
      sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth,
      kfN: document.querySelectorAll('#v16-root #v16-kfloat').length,
      kf: kf ? {txt: txt(kf), aria: kf.getAttribute('aria-label') || '', href: kf.getAttribute('href') || '', pos: getComputedStyle(kf).position, r: R(kf), inRoot: !!kf.closest('#v16-root')} : null,
      veil: veil ? {disp: getComputedStyle(veil).display, on: veil.classList.contains('on'), aria: veil.getAttribute('aria-hidden'), inRoot: !!veil.closest('#v16-root')} : null,
      win: R(win), winOv: win ? [win.scrollWidth, win.clientWidth] : null,
      title: txt(q('#v16-ac .ac-title')), note: txt(q('#v16-ac .ac-note')),
      hint: txt(q('#v16-ac-hint')),
      chips: Array.prototype.map.call(document.querySelectorAll('#v16-ac-chips .ac-chip'), function (c) { return {t: txt(c), on: c.classList.contains('on')}; }),
      inpPh: q('#v16-ac-q') ? q('#v16-ac-q').getAttribute('placeholder') : null,
      inpVal: q('#v16-ac-q') ? q('#v16-ac-q').value : null,
      send: txt(q('#v16-ac-send')),
      ctaHidden: cta ? cta.hidden : null,
      ctaDisp: cta ? getComputedStyle(cta).display : null,
      ctaT: txt(q('#v16-ac .ac-cta-t')), ctaS: txt(q('#v16-ac .ac-cta-s')),
      kak: kak ? {txt: txt(kak), href: kak.getAttribute('href') || '', target: kak.getAttribute('target') || '', bg: rgb(getComputedStyle(kak).backgroundColor), col: rgb(getComputedStyle(kak).color), r: R(kak), ln: LN(kak), par: GR(kak.parentElement)} : null,
      tel: tel ? {txt: txt(tel), href: tel.getAttribute('href') || '', bg: rgb(getComputedStyle(tel).backgroundColor), col: rgb(getComputedStyle(tel).color), r: R(tel), ln: LN(tel), par: GR(tel.parentElement)} : null,
      msgs: Array.prototype.map.call(document.querySelectorAll('#v16-ac-msgs .ac-msg'), function (m) {
        var b = m.querySelector('.ac-bub');
        var hits = Array.prototype.map.call(m.querySelectorAll('.ac-hit'), function (h) {
          return {q: txt(h.querySelector('.ac-hit-q')), a: txt(h.querySelector('.ac-hit-a'))};
        });
        return {cls: String(m.className || ''), txt: txt(b), hits: hits, nohit: txt(m.querySelector('.ac-nohit')), src: txt(m.querySelector('.ac-src'))};
      }),
      qnaN: qna ? qna.length : -1,
      qnaBad: qna ? qna.filter(function (x) { return !x || !x[0] || !x[1] || !x[2]; }).length : -1
    };
  } catch (e) { return {err: String(e).slice(0, 200)}; }
}"""

_AICHAT_CHIP_EXP = (
    ("공탁금 얼마인가요?", "공탁금은 얼마인가요?", "낙찰대금의 10%"),
    ("선순위 임차인 보증금", None, None),
    ("1차 이의신청 절차", None, None),
    ("상담·수임 비용", None, None),
)


def _aichat_in_qna(h, qna):
    q = re.sub(r"\s+", "", h.get("q", ""))
    a = re.sub(r"\s+", "", h.get("a", ""))
    for x in qna or []:
        if q.startswith("Q." + re.sub(r"\s+", "", str(x[0]))) and a == re.sub(r"\s+", "", str(x[1])):
            return True
    return False


def search_result3pAiChat(ctx):
    """3페이지 «AI · 카톡 1차 상담창 (1안)» — 버튼 1개(라벨 AI · 카톡 상담) 클릭 시 상담창 열림 · 내장 Q&A 154건 검색(최대 3건·출처 표시·없으면 안내) · 빠른 질문 칩 4개 · 답변 아래 카톡·전화 버튼 · 닫기(✕·ESC·바깥) · 인쇄 숨김을 PC 1400·모바일 390에서 실측."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for need, why in (
        (">AI · 카톡 <br>상담</span>", "떠 있는 버튼 라벨 «AI · 카톡 상담»이 파일에 없습니다"),
        ('id="v16-kfloat" role="button" tabindex="0" aria-label="AI · 카톡 상담"', "«AI · 카톡 상담» 버튼이 role=button·aria-label 로 바뀌지 않았습니다"),
        ("법률사무소 문곡 · AI 빠른 상담", "상담창 제목 «법률사무소 문곡 · AI 빠른 상담»이 없습니다"),
        ("참고용 1차 안내입니다 · 최종 판단은 변호사 상담을 권합니다", "상담창 고지 1줄이 없습니다"),
        ("자주 묻는 질문 ' + QNA16.length + '건에서 답을 찾아 드려요", "상담창 안내 문구가 내장 Q&A 건수(QNA16.length)로 표시되지 않습니다"),
        ("'자주 묻는 질문 ' + QNA16.length + '건 중 ' + hits.length + '건에서 찾은 답'", "답의 출처 «자주 묻는 질문 N건 중 M건에서 찾은 답» 표시가 없습니다"),
        ("일치하는 자주 묻는 질문이 없습니다. 아래 카카오톡이나 전화로 직접 문의해 주세요.", "일치하는 질문이 없을 때의 안내 문구가 없습니다"),
        ("id=\"v16-ac-kakao\" href=\"' + KAKAO_URL + '\" target=\"_blank\"", "상담창 카카오톡 버튼이 기존 오픈채팅 URL 새 창으로 연결되지 않습니다"),
        ('id="v16-ac-tel" href="tel:010-9414-9265"', "상담창 전화 버튼이 사무실 전화(tel:010-9414-9265)로 연결되지 않았습니다"),
        ("#v16-root .ac-veil { display: none !important; }", "@media print 상담창 숨김 규칙이 없습니다"),
        ("acSearch16", "Q&A 검색 엔진(acSearch16)이 없습니다"),
        ("더 자세한 상담이 필요하신가요?", "답변 아래 2차 상담 안내 «더 자세한 상담이 필요하신가요?»가 없습니다"),
        ("💬 카톡 오픈채팅 상담", "카카오톡 오픈채팅 버튼 글씨 «💬 카톡 오픈채팅 상담»이 없습니다"),
        ("📞 전화 상담", "전화 상담 버튼 글씨 «📞 전화 상담»이 없습니다"),
        ("#v16-root .ac-cta-btns { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }", "⑦·⑧ 버튼을 2열 한 줄로 놓는 격자 규칙(.ac-cta-btns)이 없습니다"),
        ("궁금한 내용을 입력해 주세요", "입력창 안내 문구가 없습니다"),
    ):
        if need not in raw:
            out.append(("파일", why))
    if 'id="v16-kfloat" href=' in raw:
        out.append(("파일", "떠 있는 버튼에 외부로 바로 가는 href 가 남아 있습니다"))
    for c in ("공탁금 얼마인가요?", "선순위 임차인 보증금", "1차 이의신청 절차", "상담·수임 비용"):
        if ("'" + c + "'") not in raw:
            out.append(("파일", "빠른 질문 칩 «%s»가 파일에 없습니다" % c))
    qna_ref = 0
    for cand in (
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(path)))), "tools", "qna_final.json"),
        "/workspace/tools/qna_final.json",
    ):
        if os.path.isfile(cand):
            try:
                qna_ref = len(json.load(open(cand, encoding="utf-8")))
            except Exception:
                qna_ref = -1
            break
    try:
        _get_page(path)
    except Exception as e:
        return out + [("AI 상담창", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    for tag, w, h, mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
        pg = None
        try:
            pg = _BROWSER.new_page(viewport={"width": w, "height": h}, is_mobile=mob, has_touch=mob)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e, errs=errs: errs.append("pageerror: " + str(e)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(110)
            pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
            pg.wait_for_timeout(30)
            for cid in (("2024타경41234", "2025타경54777") if not mob else ("2024타경41234",)):
                def bad(msg):
                    out.append((tag + " " + cid, msg))

                ok = pg.evaluate(_Q1_OPEN_JS, cid)
                if ok != "ok":
                    out.append((tag, "%s 사건을 열지 못했습니다(%s)" % (cid, ok)))
                    continue
                pg.wait_for_timeout(70)
                a0 = pg.evaluate(_AICHAT_READ_JS)
                if a0.get("err"):
                    bad("화면을 읽지 못했습니다(%s)" % a0.get("err")); continue
                if a0.get("sw", 0) > a0.get("cw", 0) + 1:
                    bad("화면이 가로로 넘칩니다(문서 %s > 창 %s)" % (a0.get("sw"), a0.get("cw")))
                kf = a0.get("kf") or {}
                if not kf or a0.get("kfN") != 1:
                    bad("떠 있는 «AI · 카톡 상담» 버튼(#v16-kfloat)이 1개가 아닙니다(%s)" % a0.get("kfN")); continue
                if kf.get("aria") != "AI · 카톡 상담" or "AI · 카톡 상담" not in (kf.get("txt") or ""):
                    bad("떠 있는 버튼 라벨이 «AI · 카톡 상담»이 아닙니다(글씨 «%s» · aria «%s»)" % (kf.get("txt"), kf.get("aria")))
                if kf.get("href"):
                    bad("떠 있는 버튼에 외부 링크(href)가 남아 있습니다(%s)" % kf.get("href"))
                if kf.get("pos") != "fixed" or not kf.get("inRoot"):
                    bad("떠 있는 버튼이 3페이지 안 position:fixed 가 아닙니다(%s · %s)" % (kf.get("pos"), kf.get("inRoot")))
                if a0.get("veil") and a0["veil"].get("on"):
                    bad("사건을 열자마자 상담창이 열려 있습니다")
                r = kf["r"]
                cx = r["l"] + r["w"] * 0.55
                cy = r["t"] + r["h"] * 0.62
                if mob:
                    pg.touchscreen.tap(cx, cy)
                else:
                    pg.mouse.click(cx, cy)
                pg.wait_for_timeout(70)
                a1 = pg.evaluate(_AICHAT_READ_JS)
                if len(pg.context.pages) > 1:
                    bad("«AI · 카톡 상담» 버튼을 누르자 카카오톡 새 창이 바로 열렸습니다(1차 AI 상담창이 먼저 열려야 함)")
                    for p in pg.context.pages[1:]:
                        try:
                            p.close()
                        except Exception:
                            pass
                v = a1.get("veil") or {}
                if not v.get("on") or v.get("disp") != "block":
                    bad("«AI · 카톡 상담» 버튼을 눌러도 1차 AI 상담창이 열리지 않습니다(%s)" % (v,)); continue
                if not v.get("inRoot"):
                    bad("상담창(#v16-ac)이 3페이지(#v16-root) 안에 없습니다")
                if v.get("aria") != "false":
                    bad("상담창이 열렸는데 aria-hidden 이 false 가 아닙니다(%s)" % v.get("aria"))
                win = a1.get("win") or {}
                if mob:
                    exp = {"l": 8, "r": w - 8, "t": 26, "b": h - 8}
                else:
                    exp = {"r": w - 14, "t": 14, "b": h - 14}
                    if abs(float(win.get("w", 0)) - 520) > 1.5:
                        bad("PC 상담창 너비가 520px 가 아닙니다(%.1fpx)" % float(win.get("w", 0)))
                for k, ev in exp.items():
                    if abs(float(win.get(k, -999)) - ev) > 1.5:
                        bad("상담창 %s 위치가 %.0fpx 가 아닙니다(%.1fpx)" % (k, ev, float(win.get(k, -999))))
                if win.get("l", 0) < -0.5 or win.get("t", 0) < -0.5 or win.get("r", 0) > w + 0.5 or win.get("b", 0) > h + 0.5:
                    bad("상담창이 화면 밖으로 벗어납니다(%s)" % win)
                if a1.get("winOv") and a1["winOv"][0] > a1["winOv"][1] + 1:
                    bad("상담창 안에서 가로로 넘칩니다(%s > %s)" % tuple(a1["winOv"]))
                if a1.get("sw", 0) > a1.get("cw", 0) + 1:
                    bad("상담창을 연 뒤 화면이 가로로 넘칩니다(문서 %s > 창 %s)" % (a1.get("sw"), a1.get("cw")))
                if a1.get("title") != "법률사무소 문곡 · AI 빠른 상담":
                    bad("상담창 제목이 «법률사무소 문곡 · AI 빠른 상담»이 아닙니다(«%s»)" % a1.get("title"))
                if a1.get("note") != "참고용 1차 안내입니다 · 최종 판단은 변호사 상담을 권합니다":
                    bad("상담창 고지 1줄이 다릅니다(«%s»)" % a1.get("note"))
                nq = int(a1.get("qnaN") or -1)
                if nq < 100 or a1.get("qnaBad") != 0:
                    bad("내장 Q&A 데이터가 부족하거나 빈칸이 있습니다(건수 %s · 빈칸 %s)" % (nq, a1.get("qnaBad")))
                if qna_ref > 0 and nq != qna_ref:
                    bad("내장 Q&A 건수(%d)가 정본 qna_final.json(%d)과 다릅니다" % (nq, qna_ref))
                if a1.get("hint") != "자주 묻는 질문 %d건에서 답을 찾아 드려요" % nq:
                    bad("안내 문구가 내장 건수와 다릅니다(«%s» · 내장 %d건)" % (a1.get("hint"), nq))
                ch = a1.get("chips") or []
                if [c.get("t") for c in ch] != ["공탁금 얼마인가요?", "선순위 임차인 보증금", "1차 이의신청 절차", "상담·수임 비용"]:
                    bad("빠른 질문 칩 4개가 정해진 질문과 다릅니다(%s)" % [c.get("t") for c in ch])
                if any(c.get("on") for c in ch):
                    bad("질문하기 전에 눌림(선택) 표시된 칩이 있습니다")
                if a1.get("ctaHidden") is not True or a1.get("ctaDisp") != "none":
                    bad("질문하기 전에 2차 상담 버튼 영역이 보입니다")
                if a1.get("inpPh") != "궁금한 내용을 입력해 주세요" or a1.get("send") != "↑":
                    bad("입력창 안내 문구·전송 단추가 다릅니다(«%s» · «%s»)" % (a1.get("inpPh"), a1.get("send")))
                kak, tel = a1.get("kak") or {}, a1.get("tel") or {}
                if kak.get("href") != "https://open.kakao.com/o/sQNhLb4h" or kak.get("target") != "_blank" or (kak.get("txt") or "") != "💬 카톡 오픈채팅 상담":
                    bad("카카오톡 버튼 링크·글씨가 다릅니다(%s · %s · %s)" % (kak.get("href"), kak.get("target"), kak.get("txt")))
                if kak.get("bg") != [254, 229, 0] or kak.get("col") != [25, 22, 0]:
                    bad("카카오톡 버튼 색이 노랑(#fee500)·검정 글씨가 아닙니다(%s · %s)" % (kak.get("bg"), kak.get("col")))
                if tel.get("href") != "tel:010-9414-9265" or (tel.get("txt") or "") != "📞 전화 상담":
                    bad("전화 버튼 링크·글씨가 다릅니다(%s · %s)" % (tel.get("href"), tel.get("txt")))
                if tel.get("bg") != [30, 41, 59] or tel.get("col") != [255, 255, 255]:
                    bad("전화 버튼 색이 남색(#1e293b)·흰 글씨가 아닙니다(%s · %s)" % (tel.get("bg"), tel.get("col")))

                qna = pg.evaluate("() => (window.v16 && window.v16.acQna) ? window.v16.acQna : []")
                for ci, (ctext, want_q, want_a) in enumerate(_AICHAT_CHIP_EXP):
                    if mob:
                        pg.click("#v16-ac-chips .ac-chip:nth-child(%d)" % (ci + 1))
                    else:
                        pg.click("#v16-ac-chips .ac-chip:nth-child(%d)" % (ci + 1))
                    pg.wait_for_timeout(50)
                    a = pg.evaluate(_AICHAT_READ_JS)
                    ms = a.get("msgs") or []
                    if len(ms) < 2:
                        bad("빠른 질문 칩 «%s»을 누르면 질문·답변 말풍선이 보여야 하는데 %d개만 있습니다" % (ctext, len(ms))); continue
                    me, ai = ms[-2], ms[-1]
                    if "ac-me" not in me.get("cls", "") or me.get("txt") != ctext:
                        bad("빠른 질문 칩 «%s»을 누르면 고객 질문 말풍선이 그 질문으로 뜨지 않습니다(«%s»)" % (ctext, me.get("txt")))
                    if "ac-ai" not in ai.get("cls", ""):
                        bad("빠른 질문 칩 «%s»에 AI 답변 말풍선이 없습니다" % ctext); continue
                    chs = a.get("chips") or []
                    if ci < len(chs) and not chs[ci].get("on"):
                        bad("빠른 질문 칩 «%s»이 눌림 표시되지 않습니다" % ctext)
                    if any(chs[k].get("on") for k in range(len(chs)) if k != ci):
                        bad("빠른 질문 칩 «%s»을 눌렀을 때 다른 칩도 함께 눌림 표시됩니다" % ctext)
                    hits = ai.get("hits") or []
                    if hits:
                        if not (1 <= len(hits) <= 3):
                            bad("빠른 질문 칩 «%s»의 답이 최대 3건을 넘습니다(%d건)" % (ctext, len(hits)))
                        for hh in hits:
                            if not _aichat_in_qna(hh, qna):
                                bad("빠른 질문 칩 «%s»의 답이 내장 Q&A 원문과 다릅니다(지어낸 답 의심: «%s»)" % (ctext, (hh.get("q") or "")[:40]))
                        if ai.get("src") != "자주 묻는 질문 %d건 중 %d건에서 찾은 답" % (nq, len(hits)):
                            bad("빠른 질문 칩 «%s»의 출처 표시가 «자주 묻는 질문 %d건 중 %d건에서 찾은 답»이 아닙니다(«%s»)" % (ctext, nq, len(hits), ai.get("src")))
                        if want_q and want_q not in (hits[0].get("q") or ""):
                            bad("빠른 질문 칩 «%s»의 첫 답이 «%s»가 아닙니다(«%s»)" % (ctext, want_q, (hits[0].get("q") or "")[:46]))
                        if want_a and want_a not in (hits[0].get("a") or ""):
                            bad("빠른 질문 칩 «%s»의 첫 답 내용에 «%s»가 없습니다" % (ctext, want_a))
                    else:
                        if ai.get("nohit") != "일치하는 자주 묻는 질문이 없습니다. 아래 카카오톡이나 전화로 직접 문의해 주세요.":
                            bad("빠른 질문 칩 «%s»에 «일치하는 자주 묻는 질문이 없습니다…» 안내가 없습니다(«%s»)" % (ctext, (ai.get("nohit") or ai.get("txt") or "")[:60]))
                        if ctext in ("공탁금 얼마인가요?", "1차 이의신청 절차"):
                            bad("빠른 질문 칩 «%s»는 맞는 Q&A가 있는데 답을 찾지 못했습니다" % ctext)
                    if a.get("ctaHidden") or a.get("ctaDisp") == "none":
                        bad("빠른 질문 칩 «%s» 답변 아래 2차 상담 버튼 영역이 보이지 않습니다" % ctext)

                a2 = pg.evaluate(_AICHAT_READ_JS)
                kak2, tel2 = a2.get("kak") or {}, a2.get("tel") or {}
                kr, tr = kak2.get("r") or {}, tel2.get("r") or {}
                if not kr or kr.get("w", 0) < 100 or kr.get("h", 0) < 30:
                    bad("카카오톡 오픈채팅 버튼이 보이지 않습니다(%s)" % (kr,))
                if not tr or tr.get("w", 0) < 100 or tr.get("h", 0) < 30:
                    bad("사무실 전화 버튼이 보이지 않습니다(%s)" % (tr,))
                if kr and tr:
                    kt, tt = float(kr.get("t", 0)), float(tr.get("t", 0))
                    kh, th = float(kr.get("h", 0)), float(tr.get("h", 0))
                    kl, tl_ = float(kr.get("l", 0)), float(tr.get("l", 0))
                    kright = float(kr.get("r", 0))
                    kw, tw_ = float(kr.get("w", 0)), float(tr.get("w", 0))
                    same_row = abs(kt - tt) <= 2 and abs(kh - th) <= 2
                    if not same_row:
                        bad("⑦ 카톡 버튼과 ⑧ 전화 버튼이 PC·모바일 한 줄 나란히가 아닙니다(위 %.1f vs %.1f · 높이 %.1f vs %.1f)" % (kt, tt, kh, th))
                    if kl > tl_:
                        bad("⑦ 카톡 버튼이 ⑧ 전화 버튼의 왼쪽이 아닙니다(카톡 왼쪽 %.1f · 전화 왼쪽 %.1f)" % (kl, tl_))
                    elif same_row and tl_ < kright - 0.5:
                        bad("⑦ 카톡 버튼과 ⑧ 전화 버튼이 가로로 겹칩니다(카톡 오른쪽 %.1f · 전화 왼쪽 %.1f)" % (kright, tl_))
                    if same_row:
                        gapx = tl_ - kright
                        if not (-0.5 <= gapx <= 16):
                            bad("⑦ 카톡 버튼·⑧ 전화 버튼 사이 간격이 8px 근처가 아닙니다(%.1fpx)" % gapx)
                    if min(kw, tw_) <= 0 or max(kw, tw_) <= 0 or min(kw, tw_) / max(kw, tw_) < 0.95:
                        bad("⑦ 카톡 버튼·⑧ 전화 버튼 폭이 약 1:1(반반)이 아닙니다(%.1fpx vs %.1fpx)" % (kw, tw_))
                    for nm, bt in (("⑦ 카톡", kak2), ("⑧ 전화", tel2)):
                        ln = bt.get("ln") or {}
                        if ln.get("n") != 1:
                            bad("%s 버튼 글씨가 한 줄로 들어가지 않고 %s줄로 깨졌습니다(«%s»)" % (nm, ln.get("n"), bt.get("txt")))
                        elif float(ln.get("tw", 0)) > float(ln.get("iw", 0)) + 0.5 or float(ln.get("sw", 0)) > float(ln.get("cw", 0)) + 1:
                            bad("%s 버튼 글씨가 버튼 안쪽 폭을 넘칩니다(글씨 %.1fpx > 안쪽 %.1fpx)" % (nm, float(ln.get("tw", 0)), float(ln.get("iw", 0))))
                        pgr = bt.get("par") or {}
                        if pgr.get("disp") != "grid" or len(str(pgr.get("gtc") or "").split()) != 2:
                            bad("%s 버튼을 감싼 칸이 2열 한 줄(grid)이 아닙니다(%s · %s)" % (nm, pgr.get("disp"), pgr.get("gtc")))
                if kr.get("l", 0) < 0 or kr.get("r", 0) > w + 0.5 or tr.get("l", 0) < 0 or tr.get("r", 0) > w + 0.5:
                    bad("2차 상담 버튼이 화면 좌우 밖으로 벗어납니다(카톡 %s · 전화 %s)" % (kr, tr))
                if a2.get("ctaT") != "더 자세한 상담이 필요하신가요?":
                    bad("2차 상담 안내 문구가 «더 자세한 상담이 필요하신가요?»가 아닙니다(«%s»)" % a2.get("ctaT"))

                n_before = len(a2.get("msgs") or [])
                pg.click("#v16-ac-send")
                pg.wait_for_timeout(40)
                a3 = pg.evaluate(_AICHAT_READ_JS)
                if len(a3.get("msgs") or []) != n_before:
                    bad("빈 입력에서 전송(↑)을 눌렀는데 말풍선이 늘어났습니다")

                typed = "경매정지 기간은 얼마나 되나요?"
                pg.fill("#v16-ac-q", typed)
                if mob:
                    pg.press("#v16-ac-q", "Enter")
                else:
                    pg.press("#v16-ac-q", "Enter")
                pg.wait_for_timeout(60)
                a4 = pg.evaluate(_AICHAT_READ_JS)
                ms4 = a4.get("msgs") or []
                if len(ms4) < n_before + 2 or ms4[-2].get("txt") != typed:
                    bad("입력창에 적고 Enter 를 눌러도 질문 말풍선이 뜨지 않습니다")
                else:
                    ai4 = ms4[-1]
                    h4 = ai4.get("hits") or []
                    if not (1 <= len(h4) <= 3):
                        bad("직접 입력한 질문 «%s»의 답이 1~3건이 아닙니다(%d건)" % (typed, len(h4)))
                    else:
                        if "경매정지" not in (h4[0].get("q") or ""):
                            bad("직접 입력한 질문 «%s»의 첫 답이 경매정지 질문이 아닙니다(«%s»)" % (typed, (h4[0].get("q") or "")[:46]))
                        for hh in h4:
                            if not _aichat_in_qna(hh, qna):
                                bad("직접 입력한 질문의 답이 내장 Q&A 원문과 다릅니다(«%s»)" % (hh.get("q") or "")[:40])
                        if ai4.get("src") != "자주 묻는 질문 %d건 중 %d건에서 찾은 답" % (nq, len(h4)):
                            bad("직접 입력한 질문의 출처 표시가 다릅니다(«%s»)" % ai4.get("src"))
                if a4.get("inpVal"):
                    bad("전송 뒤 입력창 글씨가 지워지지 않았습니다(«%s»)" % a4.get("inpVal"))

                pg.fill("#v16-ac-q", "공탁금 돌려받을 수 있나요")
                pg.click("#v16-ac-send")
                pg.wait_for_timeout(60)
                a5 = pg.evaluate(_AICHAT_READ_JS)
                ms5 = a5.get("msgs") or []
                if len(ms5) < n_before + 4 or "돌려받" not in (ms5[-2].get("txt") or ""):
                    bad("입력창에 적고 전송(↑)을 눌러도 질문 말풍선이 뜨지 않습니다")
                else:
                    h5 = ms5[-1].get("hits") or []
                    if not (1 <= len(h5) <= 3) or "돌려받" not in (h5[0].get("q") or ""):
                        bad("«공탁금 돌려받을 수 있나요»의 첫 답이 돌려받기 질문이 아닙니다(%d건 · «%s»)" % (len(h5), (h5[0].get("q") or "")[:46] if h5 else ""))
                body_ov = pg.evaluate("() => { var b = document.getElementById('v16-ac-body'); return b ? [b.scrollHeight, b.clientHeight, b.scrollTop] : null; }")
                if body_ov and body_ov[0] > body_ov[1] + 2 and body_ov[2] < 1:
                    bad("답변이 길어졌는데 상담창 내용이 맨 아래로 따라 내려가지 않았습니다(scrollTop %s)" % body_ov[2])

                pg.keyboard.press("Escape")
                pg.wait_for_timeout(40)
                if pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }"):
                    bad("ESC 를 눌러도 상담창이 닫히지 않습니다")
                pg.wait_for_timeout(30)
                r2 = pg.evaluate(_AICHAT_READ_JS)["kf"]["r"]
                if mob:
                    pg.touchscreen.tap(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                else:
                    pg.mouse.click(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                pg.wait_for_timeout(60)
                if not pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }"):
                    bad("닫은 뒤 «AI · 카톡 상담» 버튼을 다시 눌러도 상담창이 열리지 않습니다"); continue
                pg.click("#v16-ac-x")
                pg.wait_for_timeout(40)
                if pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }"):
                    bad("상담창 닫기(✕)를 눌러도 닫히지 않습니다")
                pg.wait_for_timeout(30)
                if mob:
                    pg.touchscreen.tap(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                else:
                    pg.mouse.click(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                pg.wait_for_timeout(60)
                pg.mouse.click(2, int(h / 2))
                pg.wait_for_timeout(40)
                if pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }"):
                    bad("상담창 바깥(어두운 배경)을 눌러도 닫히지 않습니다")
                pg.wait_for_timeout(30)
                if mob:
                    pg.touchscreen.tap(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                else:
                    pg.mouse.click(r2["l"] + r2["w"] * 0.55, r2["t"] + r2["h"] * 0.62)
                pg.wait_for_timeout(60)
                tp = pg.evaluate("() => { var t = document.querySelector('#v16-ac .ac-title'); if (!t) return null; var r = t.getBoundingClientRect(); return {x: r.left + 12, y: r.top + 8}; }")
                if tp:
                    pg.mouse.click(tp["x"], tp["y"])
                    pg.wait_for_timeout(40)
                if not pg.evaluate("() => { var v = document.getElementById('v16-ac'); return !!(v && v.classList.contains('on')); }"):
                    bad("상담창 안쪽을 눌렀는데 상담창이 닫혔습니다")
                pg.emulate_media(media="print")
                pd = pg.evaluate("() => [getComputedStyle(document.getElementById('v16-ac')).display, getComputedStyle(document.getElementById('v16-kfloat')).display]")
                pg.emulate_media(media="screen")
                if pd[0] != "none":
                    bad("인쇄(@media print)에서 AI 상담창이 숨겨지지 않습니다(display %s)" % pd[0])
                if pd[1] != "none":
                    bad("인쇄(@media print)에서 «AI · 카톡 상담» 버튼이 숨겨지지 않습니다(display %s)" % pd[1])
                pg.evaluate("() => { try { window.v16.acClose(); } catch (e) { } }")
                pg.wait_for_timeout(30)
                if len(pg.context.pages) > 1:
                    bad("상담창을 여닫는 동안 새 창(카카오톡 등)이 열렸습니다(%d개)" % len(pg.context.pages))
            if errs:
                out.append((tag + " 콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:100])))
            _note(ctx, "AI · 카톡 상담창 실측(%s): 버튼 라벨 «AI · 카톡 상담» · 클릭 시 상담창 · 내장 Q&A %s건 · 칩 4개 · 직접 질문 2건 · ⑦ 카톡(왼쪽)·⑧ 전화(오른쪽) 버튼 한 줄 나란히(위·높이 같음·폭 반반·글씨 한 줄) · 닫기(✕·ESC·바깥) · 인쇄 숨김 · 콘솔 오류 %d건" % (tag, qna_ref if qna_ref > 0 else "?", len(errs)))
        except Exception as e:
            out.append((tag, "AI 상담창을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
        finally:
            if pg is not None:
                try:
                    pg.close()
                except Exception:
                    pass
    return out


_TEN_OPEN_JS = """(cid) => {
    try {
        if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
        var c = CASES.find(function (x) { return x.id === cid; });
        if (!c) return 'case_not_found';
        state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
        document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
        return 'ok';
    } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_TEN_EXPAND_JS = """() => {
    var it = document.getElementById('v16-item-ten');
    if (!it) return 'no_item';
    if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
    var w = it.querySelector('.v16-tenwrap');
    return w ? 'ok' : 'no_wrap';
}"""

_TEN_ZERO_JS = """() => {
    var it = document.getElementById('v16-item-ten');
    if (!it) return {body: '', wrap: false};
    var b = it.querySelector('.v16-body');
    return {body: b ? (b.innerText || '') : '', wrap: !!(it.querySelector('.v16-tenwrap')), crit: !!(it.querySelector('.v16-tencrit'))};
}"""

_TEN_READ_JS = r"""() => {
  const it = document.getElementById('v16-item-ten');
  const wrap = it ? it.querySelector('.v16-tenwrap') : null;
  const out = {hasWrap: !!wrap};
  if (!wrap) return out;
  const R = e => { const r = e.getBoundingClientRect(); return {l:r.left, t:r.top, r:r.right, b:r.bottom, w:r.width, h:r.height}; };
  const cx = r => (r.l + r.r) / 2;
  const txt = e => e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const crit = wrap.querySelector('.v16-tencrit');
  out.crit = !!crit;
  out.critTitle = txt(wrap.querySelector('.v16-tencrit .v16-cgt'));
  const ctbl = wrap.querySelector('.v16-tencrit .v16-crit');
  out.critTable = !!ctbl;
  const cth = ctbl ? [...ctbl.querySelectorAll('thead th')] : [];
  out.critHeaders = cth.map(t => String(t.textContent || '').replace(/\s+/g, '').trim());
  out.critHeadAlign = cth[0] ? getComputedStyle(cth[0]).textAlign : '';
  out.critHeadBg = cth[0] ? getComputedStyle(cth[0]).backgroundColor : '';
  const ctr = ctbl ? [...ctbl.querySelectorAll('tbody tr')] : [];
  out.critRows = ctr.map(tr => [...tr.children].map(td => txt(td)));
  const cnote = ctbl ? ctbl.querySelector('td.cc-note') : null;
  out.cnote = txt(cnote);
  out.cnoteColor = cnote ? getComputedStyle(cnote).color : '';
  out.cnoteRowSpan = cnote ? cnote.rowSpan : 0;
  const hr = wrap.querySelector('.v16-tenhr');
  const dates = wrap.querySelector('.v16-tendates');
  const tbl = wrap.querySelector('.v16-ten');
  if (hr) {
    out.hrW = Math.round(R(hr).w * 10) / 10;
    out.wrapW = Math.round(R(wrap).w * 10) / 10;
    out.hrGapTop = crit ? Math.round((R(hr).t - R(crit).b) * 10) / 10 : null;
    out.hrGapBottom = dates ? Math.round((R(dates).t - R(hr).b) * 10) / 10 : null;
    out.critToDates = (crit && dates) ? Math.round((R(dates).t - R(crit).b) * 10) / 10 : null;
    out.hrBorder = getComputedStyle(hr).borderTopWidth;
    out.orderOk = !!(crit && ctbl && dates && tbl && (crit.compareDocumentPosition(hr) & Node.DOCUMENT_POSITION_FOLLOWING) && (hr.compareDocumentPosition(dates) & Node.DOCUMENT_POSITION_FOLLOWING) && (dates.compareDocumentPosition(tbl) & Node.DOCUMENT_POSITION_FOLLOWING));
  }
  out.unit = txt(dates ? dates.querySelector('.unit') : null);
  out.dks = dates ? [...dates.querySelectorAll('.v16-dk')].map(txt) : [];
  out.dvs = dates ? [...dates.querySelectorAll('.v16-dv')].map(txt) : [];
  out.table = !!tbl;
  if (tbl) {
    const ths = [...tbl.querySelectorAll('thead th')];
    out.headers = ths.map(t => String(t.textContent || '').replace(/\s+/g, '').trim());
    const thR = ths.map(R);
    const dcs = ['.v16-dc.d4', '.v16-dc.d5', '.v16-dc.d6'].map(s => wrap.querySelector(s)).filter(Boolean).map(R);
    out.pairDiff = (dcs.length === 3 && thR.length === 7 && thR[0].w > 0) ? Math.round(Math.max(...dcs.map((r, i) => Math.abs(cx(r) - cx(thR[i + 3])))) * 100) / 100 : null;
    out.rows = [...tbl.querySelectorAll('tbody tr.data')].length;
    out.etc = txt(tbl.querySelector('tr.etc td.who'));
    out.tot = txt(tbl.querySelector('tr.tot td.who'));
    out.totCells = tbl.querySelector('tr.tot') ? [...tbl.querySelectorAll('tr.tot td')].map(txt) : [];
    out.wrapText = wrap.innerText || '';
    const td0 = tbl.querySelector('tbody td'), th0 = tbl.querySelector('thead th');
    out.tdBorder = td0 ? [getComputedStyle(td0).borderLeftWidth, getComputedStyle(td0).borderRightWidth].join(',') : '';
    out.thBorder = th0 ? [getComputedStyle(th0).borderLeftWidth, getComputedStyle(th0).borderRightWidth].join(',') : '';
    out.tdAlign = td0 ? getComputedStyle(td0).textAlign : '';
    out.thAlign = th0 ? getComputedStyle(th0).textAlign : '';
    out.reds = [...tbl.querySelectorAll('tbody td .mv.red')].map(txt);
    out.thBg = th0 ? getComputedStyle(th0).backgroundColor : '';
    const trs = [...tbl.querySelectorAll('tbody tr')].map(R);
    out.rowOverlap = 0;
    for (let i = 1; i < trs.length; i++) if (trs[i].t < trs[i - 1].b - 0.5) out.rowOverlap++;
    out.critHrOverlap = !!(crit && hr && R(crit).b > R(hr).t + 0.5);
    out.hrDatesOverlap = !!(hr && dates && R(hr).b > R(dates).t + 0.5);
    out.datesHeadOverlap = !!(dates && thR[0].w > 0 && R(dates).b > thR[0].t + 0.5);
    const w = R(wrap);
    const clips = [];
    [...wrap.querySelectorAll('*')].forEach(e => {
      if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clips.push((e.className || e.tagName) + ':' + (e.textContent || '').trim().slice(0, 20));
      const r = e.getBoundingClientRect();
      if (r.width > 0 && (r.right > w.r + 1.5 || r.left < w.l - 1.5)) clips.push('out:' + (e.className || e.tagName) + ':' + (e.textContent || '').trim().slice(0, 20));
    });
    out.clips = clips.slice(0, 6);
    out.clipCount = clips.length;
  }
  out.btn = !!it.querySelector('.v16-tenbtn button');
  /* 2026-12-29 (시트1 325~328행 B안 v4): 중복 출처 딱지(.src) 삭제 · 값 옆 출처 꼬리표(.ms.tg) */
  out.srcBadge = !!(tbl && tbl.querySelector('td.who .src'));
  out.tags = tbl ? [...tbl.querySelectorAll('tbody td .ms.tg')].map(txt) : [];
  out.sw = document.documentElement.scrollWidth;
  out.cw = document.documentElement.clientWidth;
  return out;
}"""

_TEN_MODAL_JS = r"""() => {
  const m = document.getElementById('v17-tenmodal');
  if (!m || getComputedStyle(m).display === 'none') return {open: false};
  const box = m.querySelector('.v17-tenmodal-in');
  const txt = e => e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const crit = box.querySelector('.v16-tencrit');
  const ctbl = box.querySelector('.v16-tencrit .v16-crit');
  const cnote = box.querySelector('.v16-crit td.cc-note');
  const hr = box.querySelector('.v16-tenhr');
  const tbl = box.querySelector('.v16-ten');
  return {
    open: true,
    title: txt(box.querySelector('#v17-tenmodal-t')),
    crit: !!crit,
    critTitle: txt(box.querySelector('.v16-tencrit .v16-cgt')),
    critHeaders: ctbl ? [...ctbl.querySelectorAll('thead th')].map(t => String(t.textContent || '').replace(/\s+/g, '').trim()) : [],
    critRows: ctbl ? [...ctbl.querySelectorAll('tbody tr')].map(tr => [...tr.children].map(td => txt(td))) : [],
    cnote: txt(cnote),
    cnoteColor: cnote ? getComputedStyle(cnote).color : '',
    hasHr: !!hr,
    unit: txt(box.querySelector('.v16-tendates .unit')),
    dks: [...box.querySelectorAll('.v16-tendates .v16-dk')].map(txt),
    headers: tbl ? [...tbl.querySelectorAll('thead th')].map(t => String(t.textContent || '').replace(/\s+/g, '').trim()) : [],
    rows: tbl ? [...tbl.querySelectorAll('tbody tr.data')].length : 0,
    tot: txt(box.querySelector('tr.tot td.who')),
    note: txt(box.querySelector('.v16-tennote')),
    wrapText: box.innerText || '',
    boxSW: box.scrollWidth, boxCW: box.clientWidth,
    tblW: tbl ? Math.round(tbl.getBoundingClientRect().width * 10) / 10 : 0
  };
}"""

_TEN_SYNTH_JS = r"""() => {
  const c = JSON.parse(JSON.stringify(CASES.find(x => x.id === '2025타경22180')));
  c.tenants = [
    { name: '홍길동', room: '401호', usage: '주거', src: '등기/현황', dep: '3,000만', dep2: '5,000만', depSrc: '목록', dep2Src: '등기', rent: '50만', move: '2020-01-05', fix: '2020-01-06', fix2: '2020-02-07', fixSrc: '목록', fix2Src: '등기', div: '2026-03-01', div2: '2026-02-01', divSrc: '목록', div2Src: '현황' },
    { name: '김철수', area: '1층 101호', usage: '점포', tags: ['등기', '권리'], dep: '10,000만', rent: '200만', move: '2019-06-01', fix: '-', div: '미신청' },
    { name: '이영희', dep: '미상', rent: '-', move: '미상', fix: '-', div: '미신청' }
  ];
  const info = window.v17.ten(c);
  const box = document.createElement('div');
  box.innerHTML = window.v17.tenTable(c, info, false);
  const rows = [...box.querySelectorAll('tbody tr.data')];
  const byName = nm => rows.find(r => (r.querySelector('.who .nm') || {}).textContent === nm);
  const r1 = byName('홍길동'), r2 = byName('김철수'), r3 = byName('이영희');
  const cellLines = (r, i) => r ? [...r.querySelectorAll('td')[i].querySelectorAll('.ml')].map(e => e.textContent.replace(/\s+/g, ' ').trim()) : [];
  const cellRed = (r, i) => r ? [...r.querySelectorAll('td')[i].querySelectorAll('.mv.red')].map(e => e.textContent.trim()) : [];
  const totCells = [...box.querySelectorAll('tr.tot td')].map(td => td.textContent.replace(/\s+/g, ' ').trim());
  return {
    rowCount: rows.length,
    who1: r1 ? r1.querySelector('.who').textContent : '',
    sub1: r1 && r1.querySelector('.who .sub') ? r1.querySelector('.who .sub').textContent : '',
    src1: r1 && r1.querySelector('.who .src') ? r1.querySelector('.who .src').textContent : '',
    badge1: !!(r1 && r1.querySelector('.who .src')), badge2: !!(r2 && r2.querySelector('.who .src')),
    tags1: r1 ? [...r1.querySelectorAll('.ms.tg')].map(e => e.textContent) : [],
    tags2: r2 ? [...r2.querySelectorAll('.ms.tg')].map(e => e.textContent) : [],
    dep1: cellLines(r1, 1), depRed1: cellRed(r1, 1),
    fix1: cellLines(r1, 4), div1: cellLines(r1, 5), divRed1: cellRed(r1, 5),
    sub2: r2 && r2.querySelector('.who .sub') ? r2.querySelector('.who .sub').textContent : '',
    src2: r2 && r2.querySelector('.who .src') ? r2.querySelector('.who .src').textContent : '',
    dep3: cellLines(r3, 1), move3: cellLines(r3, 3), fix3: cellLines(r3, 4), div3: cellLines(r3, 5),
    totCells: totCells,
    text: box.innerText || ''
  };
}"""


def _ten_red_ok(col):
    m = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", col or "")
    return bool(m) and (int(m.group(1)) - int(m.group(2)) > 60)


def _ten_light_blue(col):
    m = re.match(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", col or "")
    if not m:
        return False
    r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return b >= 225 and b > r + 8 and b >= g


_TENCRIT_NOTE = "상가 적용범위 = 보증금 + (월세 × 100)"
_TENCRIT_DIFF = (["주택 · 건물 기준 (토지 상이 — 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 · 건물 기준 (토지 상이 — 확인 필요)", "-", "-", "-"])

_TEN_CRIT_EXPECT = {
    "2024타경1234": (["주택 (21.05.11.~)", "-", "15,000만원 이하", "5,000만원까지", _TENCRIT_NOTE],
                     ["상가 (14.01.01.~)", "90,000만원", "6,500만원 이하", "2,200만원까지"]),
    "2025타경22180": (["주택 (10.07.26.~)", "-", "4,000만원 이하", "1,400만원까지", _TENCRIT_NOTE],
                      ["상가 (10.07.26.~)", "15,000만원", "2,500만원 이하", "750만원까지"]),
    "2025타경8582": (["주택 (23.02.21.~)", "-", "8,500만원 이하", "2,800만원까지", _TENCRIT_NOTE],
                     ["상가 (14.01.01.~)", "54,000만원", "3,800만원 이하", "1,300만원까지"]),
    "2024타경7054": _TENCRIT_DIFF,
    "2025타경8528": (["주택 (23.02.21.~)", "-", "7,500만원 이하", "2,500만원까지", _TENCRIT_NOTE],
                     ["상가 (14.01.01.~)", "37,000만원", "3,000만원 이하", "1,000만원까지"]),
    "2025타경1422": (["주택 (21.05.11.~)", "-", "13,000만원 이하", "4,300만원까지", _TENCRIT_NOTE],
                     ["상가 (14.01.01.~)", "69,000만원", "5,500만원 이하", "1,900만원까지"]),
    "2025타경54777": (["주택 (18.09.18.~)", "-", "5,000만원 이하", "1,700만원까지", _TENCRIT_NOTE],
                      ["상가 (14.01.01.~)", "37,000만원", "3,000만원 이하", "1,000만원까지"]),
    "2026타경100298": (["주택 (14.01.01.~)", "-", "4,500만원 이하", "1,500만원까지", _TENCRIT_NOTE],
                       ["상가 (14.01.01.~)", "18,000만원", "3,000만원 이하", "1,000만원까지"]),
    "2025타경5339": (["주택 (21.05.11.~)", "-", "15,000만원 이하", "5,000만원까지", _TENCRIT_NOTE],
                     ["상가 (14.01.01.~)", "90,000만원", "6,500만원 이하", "2,200만원까지"]),
    "2025타경13083": (["주택 (23.02.21.~)", "-", "16,500만원 이하", "5,500만원까지", _TENCRIT_NOTE],
                      ["상가 (14.01.01.~)", "90,000만원", "6,500만원 이하", "2,200만원까지"]),
    "2025타경12296": _TENCRIT_DIFF,
    "2025타경102711": (["주택 (01.09.15.~)", "-", "4,000만원 이하", "1,600만원까지", _TENCRIT_NOTE],
                       ["상가 (02.11.01.~)", "24,000만원", "4,500만원 이하", "1,350만원까지"]),
}

_TENC_H_REF = [
    ("1984.06.14", {"특별시·직할시": (300, 300), "그 밖": (200, 200)}, {}),
    ("1987.12.01", {"특별시·직할시": (500, 500), "그 밖": (400, 400)}, {}),
    ("1990.02.19", {"특별시·직할시": (2000, 700), "그 밖": (1500, 500)}, {}),
    ("1995.10.19", {"특별시·광역시": (3000, 1200), "그 밖": (2000, 800)}, {}),
    ("2001.09.15", {"과밀": (4000, 1600), "광역시": (3500, 1400), "그 밖": (3000, 1200)}, {}),
    ("2008.08.21", {"과밀": (6000, 2000), "광역시": (5000, 1700), "그 밖": (4000, 1400)}, {}),
    ("2010.07.26", {"서울": (7500, 2500), "과밀": (6500, 2200), "광역시등": (5500, 1900), "그 밖": (4000, 1400)}, {"mid": ["안산", "용인", "김포", "광주"]}),
    ("2014.01.01", {"서울": (9500, 3200), "과밀": (8000, 2700), "광역시등": (6000, 2000), "그 밖": (4500, 1500)}, {"mid": ["안산", "용인", "김포", "광주"]}),
    ("2016.03.31", {"서울": (10000, 3400), "과밀": (8000, 2700), "광역시등": (6000, 2000), "그 밖": (5000, 1700)}, {"mid": ["세종", "안산", "용인", "김포", "광주"]}),
    ("2018.09.18", {"서울": (11000, 3700), "과밀": (10000, 3400), "광역시등": (6000, 2000), "그 밖": (5000, 1700)}, {"high": ["세종", "용인", "화성"], "mid": ["안산", "김포", "광주", "파주"]}),
    ("2021.05.11", {"서울": (15000, 5000), "과밀": (13000, 4300), "광역시등": (7000, 2300), "그 밖": (6000, 2000)}, {"high": ["세종", "용인", "화성", "김포"], "mid": ["안산", "광주", "파주", "이천", "평택"]}),
    ("2023.02.21", {"서울": (16500, 5500), "과밀": (14500, 4800), "광역시등": (8500, 2800), "그 밖": (7500, 2500)}, {"high": ["세종", "용인", "화성", "김포"], "mid": ["안산", "광주", "파주", "이천", "평택"]}),
]
_TENC_S_REF = [
    ("2002.11.01", {"서울": (4500, 1350), "과밀": (3900, 1170), "광역시등": (3000, 900), "그 밖": (2500, 750)}, {}),
    ("2010.07.26", {"서울": (5000, 1500), "과밀": (4500, 1350), "광역시등": (3000, 900), "그 밖": (2500, 750)}, {"mid": ["안산", "용인", "김포", "광주"]}),
    ("2014.01.01", {"서울": (6500, 2200), "과밀": (5500, 1900), "광역시등": (3800, 1300), "그 밖": (3000, 1000)}, {"mid": ["안산", "용인", "김포", "광주"]}),
]
_TENC_A_REF = [
    ("2002.11.01", {"서울": 24000, "과밀": 19000, "광역시등": 15000, "그 밖": 14000}),
    ("2008.08.21", {"서울": 26000, "과밀": 21000, "광역시등": 16000, "그 밖": 15000}),
    ("2010.07.26", {"서울": 30000, "과밀": 25000, "광역시등": 18000, "그 밖": 15000}),
    ("2014.01.01", {"서울": 40000, "과밀": 30000, "광역시등": 24000, "그 밖": 18000}),
    ("2018.01.26", {"서울": 61000, "과밀": 50000, "광역시등": 39000, "그 밖": 27000}),
    ("2019.04.02", {"서울": 90000, "과밀": 69000, "광역시등": 54000, "그 밖": 37000}),
]


def _tencrit_num(s):
    m = re.match(r"(\d{4})\D+(\d{1,2})\D+(\d{1,2})", str(s or ""))
    return int(m.group(1)) * 10000 + int(m.group(2)) * 100 + int(m.group(3)) if m else 0


def _tencrit_base(addr):
    s = str(addr or "").strip()
    if s.startswith("세종"):
        return "세종"
    t = re.sub(r"특별시|광역시|특별자치시|특별자치도", " ", s).split()
    return t[1] if len(t) > 1 else ""


def _tencrit_gun(addr):
    return _tencrit_base(addr).endswith("군")


def _tencrit_gwang(addr):
    return any(addr.startswith(g) for g in ("부산", "대구", "광주", "대전", "울산"))


def _tencrit_incheon_over(addr):
    out = ("강화군", "옹진군", "청라동", "송도동", "영종동", "영종구", "운서동", "중산동", "운북동", "을왕동", "남북동", "덕교동", "마유동", "마전동", "대곡동", "불로동", "금곡동", "오류동", "왕길동", "당하동", "원당동")
    return addr.startswith("인천") and not any(x in addr for x in out)


def _tencrit_over(addr):
    if addr.startswith("서울"):
        return True
    if addr.startswith("인천"):
        return _tencrit_incheon_over(addr)
    return _tencrit_base(addr).replace("시", "") in ("고양", "구리", "하남", "수원", "성남", "안양", "부천", "광명", "과천", "의왕", "군포", "시흥", "의정부", "남양주")


def _tencrit_pick(tb, n):
    v = None
    for it in tb:
        if _tencrit_num(it[0]) <= n:
            v = it
    return v


def _tencrit_band(addr, since, extra, kind):
    if since < "2010.07.26":
        if kind == "상가":
            if addr.startswith("서울"):
                return "서울"
            if _tencrit_over(addr):
                return "과밀"
            if addr.startswith("인천"):
                return "그 밖"
            if _tencrit_gwang(addr) and not _tencrit_gun(addr):
                return "광역시등"
            return "그 밖"
        if since >= "2001.09.15":
            if _tencrit_over(addr):
                return "과밀"
            if _tencrit_gwang(addr) and not _tencrit_gun(addr):
                return "광역시"
            return "그 밖"
        if since >= "1995.10.19":
            return "특별시·광역시" if ((addr.startswith("서울") or _tencrit_gwang(addr) or addr.startswith("인천")) and not _tencrit_gun(addr)) else "그 밖"
        return "특별시·직할시" if re.match(r"^(서울|부산|대구|인천|광주|대전)", addr) else "그 밖"
    if addr.startswith("서울"):
        return "서울"
    if addr.startswith("인천"):
        return "과밀" if _tencrit_incheon_over(addr) else "광역시등"
    b = _tencrit_base(addr).replace("시", "")
    if b in ("고양", "구리", "하남", "수원", "성남", "안양", "부천", "광명", "과천", "의왕", "군포", "시흥", "의정부", "남양주"):
        return "과밀"
    if b in (extra.get("high") or []):
        return "과밀"
    if b in (extra.get("mid") or []):
        return "광역시등"
    if _tencrit_gwang(addr) and not _tencrit_gun(addr):
        return "광역시등"
    return "그 밖"


def _tencrit_apply_band(addr, since):
    if addr.startswith("서울"):
        return "서울"
    if since >= "2018.01.26" and addr.startswith("부산"):
        return "과밀"
    if _tencrit_over(addr):
        return "과밀"
    b = _tencrit_base(addr).replace("시", "")
    cities = {
        "2010.07.26": ["안산", "용인", "김포", "광주"],
        "2014.01.01": ["안산", "용인", "김포", "광주"],
        "2018.01.26": ["세종", "파주", "화성", "안산", "용인", "김포", "광주"],
        "2019.04.02": ["세종", "파주", "화성", "안산", "용인", "김포", "광주"],
    }.get(since, [])
    if b in cities:
        return "광역시등"
    if _tencrit_gwang(addr) and not _tencrit_gun(addr):
        return "광역시등"
    return "그 밖"


def _tencrit_ref(addr, first):
    """법령 원문 표(주택임대차보호법 시행령 제10·11조 · 상가건물 임대차보호법 시행령 제2·6·7조)로 기대 기준표를 만든다."""
    n = _tencrit_num(first)
    if not n:
        return (["주택 (기준일 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (기준일 확인 필요)", "-", "-", "-"])
    addr = str(addr or "")
    if not addr.strip():
        return (["주택 (지역 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (지역 확인 필요)", "-", "-", "-"])
    hv = _tencrit_pick(_TENC_H_REF, n)
    sh = _tencrit_pick(_TENC_S_REF, n)
    ap = _tencrit_pick(_TENC_A_REF, n)
    if hv:
        hc, ha = hv[1][_tencrit_band(addr, hv[0], hv[2], "주택")]
        h1 = ["주택 (%s.~)" % hv[0][2:], "-", "{:,}만원 이하".format(hc), ("보증금 전액" if hc == ha else "{:,}만원까지".format(ha)), _TENCRIT_NOTE]
    else:
        h1 = ["주택 (84.06.14. 이전)", "-", "-", "-", _TENCRIT_NOTE]
    if sh:
        sc, sa = sh[1][_tencrit_band(addr, sh[0], sh[2], "상가")]
        s2 = ["상가 (%s.~)" % sh[0][2:], ("{:,}만원".format(ap[1][_tencrit_apply_band(addr, ap[0])]) if ap else "-"), "{:,}만원 이하".format(sc), ("보증금 전액" if sc == sa else "{:,}만원까지".format(sa))]
    else:
        s2 = ["상가 (02.11.01. 이전)", "-", "-", "-"]
    return (h1, s2)


_TENCRIT_READ_JS = r"""() => {
  const it = document.getElementById('v16-item-ten');
  if (!it) return {err: 'no_item'};
  if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
  const cur = state.curCase || {};
  const w = it.querySelector('.v16-tenwrap');
  if (!w) return {noWrap: true, cur: cur.id || '', fr: cur.firstRight || '', ad: cur.addr || ''};
  const t = w.querySelector('.v16-crit');
  if (!t) return {err: 'no_crit'};
  const rows = [...t.querySelectorAll('tbody tr')].map(tr => [...tr.children].map(td => String(td.textContent || '').replace(/\s+/g, ' ').trim()));
  const wr = w.getBoundingClientRect();
  const clips = [];
  [...w.querySelectorAll('*')].forEach(e => {
    if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clips.push((e.className || e.tagName) + ':' + String(e.textContent || '').trim().slice(0, 20));
    const r = e.getBoundingClientRect();
    if (r.width > 0 && (r.right > wr.right + 1.5 || r.left < wr.left - 1.5)) clips.push('out:' + (e.className || e.tagName));
  });
  return {rows: rows, clips: clips.slice(0, 4), cur: cur.id || '', fr: cur.firstRight || '', ad: cur.addr || '',
          fl: cur.firstRightLand || '', fb: cur.firstRightBuild || '',
          sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth};
}"""

_TENCRIT_SYNTH_JS = """(a) => {
  try {
    var base = CASES.find(function (x) { return x.id === '2025타경22180'; });
    if (!base) return {err: 'base_nf'};
    var c = JSON.parse(JSON.stringify(base));
    c.id = 'SYNTH-TENCRIT'; c.uid = 'SYNTH-TENCRIT'; c.firstRight = a.fr; c.addr = a.addr;
    CASES.push(c);
    state.v13SkipStage = true; proceedOpenCase(c.uid); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    var it = document.getElementById('v16-item-ten');
    var rows = [];
    if (it) {
      if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
      var w = it.querySelector('.v16-tenwrap');
      var t = w ? w.querySelector('.v16-crit') : null;
      if (t) rows = [...t.querySelectorAll('tbody tr')].map(function (tr) { return [...tr.children].map(function (td) { return String(td.textContent || '').replace(/\\s+/g, ' ').trim(); }); });
    }
    CASES.pop();
    return {rows: rows};
  } catch (e) { try { CASES.pop(); } catch (x) { } return {err: String(e).slice(0, 140)}; }
}"""

_TENCRIT_SYNTH_CASES = [
    ("확인 필요", "경남 거제시 양정동 79-5", [["주택 (기준일 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (기준일 확인 필요)", "-", "-", "-"]]),
    ("", "경남 거제시 양정동 79-5", [["주택 (기준일 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (기준일 확인 필요)", "-", "-", "-"]]),
    ("1980-01-01", "서울특별시 서초구 서초동 1", [["주택 (84.06.14. 이전)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (02.11.01. 이전)", "-", "-", "-"]]),
    ("1998-05-05", "서울특별시 서초구 서초동 1", [["주택 (95.10.19.~)", "-", "3,000만원 이하", "1,200만원까지", _TENCRIT_NOTE], ["상가 (02.11.01. 이전)", "-", "-", "-"]]),
    ("2005-03-01", "서울특별시 서초구 서초동 1", [["주택 (01.09.15.~)", "-", "4,000만원 이하", "1,600만원까지", _TENCRIT_NOTE], ["상가 (02.11.01.~)", "24,000만원", "4,500만원 이하", "1,350만원까지"]]),
    ("2010-07-25", "서울특별시 서초구 서초동 1", [["주택 (08.08.21.~)", "-", "6,000만원 이하", "2,000만원까지", _TENCRIT_NOTE], ["상가 (02.11.01.~)", "26,000만원", "4,500만원 이하", "1,350만원까지"]]),
    ("2010-07-26", "서울특별시 서초구 서초동 1", [["주택 (10.07.26.~)", "-", "7,500만원 이하", "2,500만원까지", _TENCRIT_NOTE], ["상가 (10.07.26.~)", "30,000만원", "5,000만원 이하", "1,500만원까지"]]),
    ("2018-06-01", "부산광역시 해운대구 우동 1", [["주택 (16.03.31.~)", "-", "6,000만원 이하", "2,000만원까지", _TENCRIT_NOTE], ["상가 (14.01.01.~)", "50,000만원", "3,800만원 이하", "1,300만원까지"]]),
    ("2022-01-01", "세종특별자치시 한솔동 1", [["주택 (21.05.11.~)", "-", "13,000만원 이하", "4,300만원까지", _TENCRIT_NOTE], ["상가 (14.01.01.~)", "54,000만원", "3,000만원 이하", "1,000만원까지"]]),
    ("2024-01-01", "", [["주택 (지역 확인 필요)", "-", "-", "-", _TENCRIT_NOTE], ["상가 (지역 확인 필요)", "-", "-", "-"]]),
]


def search_tenCritDynamic(ctx):
    """②번 [소액임차인 최우선변제 기준] 표 최선순위설정일·소재지 자동 연동 — ① 고정 글씨 «주택/상가 (21.02.21.~)» 0 · tenCritHtml(c)가 c.firstRight·c.addr·tenRlLookup·tenRlShopApply를 씀 ② 41건 전수에서 기준표 날짜·금액이 법령 표(주택임대차보호법 시행령 제10·11조 · 상가건물 임대차보호법 시행령 제2·6·7조)와 100% 일치하고 사건마다 갈림(5가지 이상) ③ 대표 3사건(2025타경22180·2025타경8582·2024타경7054) PC 1400·모바일 390 실측 — 표가 서로 다르고 콘솔 오류 0·가로 넘침 0·칸 잘림 0 ④ 경계 시험(기준일 «확인 필요»·빈 날짜·1980년 이전·1998년 서울·2005년 서울·2010.07.25/26 경계·부산 2018년·세종 2022년·지역 빈칸) 안전 표시."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    if "21.02.21" in raw:
        out.append(("고정값", "파일에 고정 글씨 «21.02.21»이 남아 있습니다"))
    mt = re.search(r"function tenCritHtml\(c\)\s*\{(.*?)\n  \}", raw, re.S)
    tbody = mt.group(1) if mt else ""
    if not tbody:
        out.append(("연동", "tenCritHtml(c) 함수를 찾지 못했습니다"))
    else:
        for tok, nm in (("c.firstRight", "최선순위설정일(c.firstRight)"), ("c.addr", "소재지(c.addr)"),
                        ("tenRlLookup", "주택·상가 기준(tenRlLookup)"), ("tenRlShopApply", "상가 적용범위(tenRlShopApply)")):
            if tok not in tbody:
                out.append(("연동", "tenCritHtml(c)가 %s를 쓰지 않습니다" % nm))
    if raw.count("function tenCritHtml(") != 1:
        out.append(("연동", "tenCritHtml 함수가 %d곳입니다(1곳 기대)" % raw.count("function tenCritHtml(")))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("기준표", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
            kw = {"viewport": {"width": w, "height": h}}
            if is_mob:
                kw.update(device_scale_factor=2, is_mobile=True, has_touch=True)
            pg = _BROWSER.new_page(**kw)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(220)
            pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
            pg.wait_for_timeout(40)
            reps = {}
            for cid in ("2025타경22180", "2025타경8582", "2024타경7054"):
                ok = pg.evaluate(_TEN_OPEN_JS, cid)
                if ok != "ok":
                    out.append(("%s %s" % (tag, cid), "사건 화면을 열지 못했습니다(%s)" % ok))
                    continue
                pg.wait_for_timeout(80)
                r = pg.evaluate(_TENCRIT_READ_JS)
                if r.get("err") or not r.get("rows"):
                    out.append(("%s %s" % (tag, cid), "기준표를 읽지 못했습니다(%s)" % (r.get("err") or "기준표 없음")))
                    continue
                reps[cid] = (tuple(tuple(x) for x in r["rows"]), r)
                w1, w2 = _TEN_CRIT_EXPECT.get(cid, ([], []))
                if r["rows"] != [w1, w2]:
                    out.append(("%s %s" % (tag, cid), "기준표가 법령 기준과 다릅니다: %s / %s" % (r["rows"][0] if r.get("rows") else None, r["rows"][1] if len(r.get("rows") or []) > 1 else None)))
                if r.get("clips"):
                    out.append(("%s %s" % (tag, cid), "기준표 칸 넘침·잘림: %s" % r["clips"][:2]))
                if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
                    out.append(("%s %s" % (tag, cid), "가로 넘침 %spx" % ((r.get("sw") or 0) - (r.get("cw") or 0))))
            if len(reps) == 3:
                if len({v[0] for v in reps.values()}) != 3:
                    out.append((tag, "대표 3사건의 기준표가 서로 달라야 하는데 %d가지만 나옵니다" % len({v[0] for v in reps.values()})))
                if not is_mob:
                    r80, r85, r70 = reps["2025타경22180"][1], reps["2025타경8582"][1], reps["2024타경7054"][1]
                    _note(ctx, "최우선변제 기준표(PC 1400): 2025타경22180 → %s · %s | 2025타경8582 → %s · %s | 2024타경7054 → %s · %s"
                          % (" ".join(r80["rows"][0][:4]), " ".join(r80["rows"][1][:4]), " ".join(r85["rows"][0][:4]), " ".join(r85["rows"][1][:4]), " ".join(r70["rows"][0][:4]), " ".join(r70["rows"][1][:4])))
            if not is_mob:
                ids = pg.evaluate("() => CASES.map(function (c) { return c.id; })") or []
                seen = {}
                ncrit = 0
                nwrap = 0
                for cid in ids:
                    ok = pg.evaluate(_TEN_OPEN_JS, cid)
                    if ok != "ok":
                        out.append(("41건 전수", "%s 화면을 열지 못했습니다(%s)" % (cid, ok)))
                        continue
                    pg.wait_for_timeout(50)
                    r = pg.evaluate(_TENCRIT_READ_JS)
                    if r.get("err"):
                        out.append(("41건 전수", "%s: %s" % (cid, r["err"])))
                        continue
                    if r.get("noWrap"):
                        nwrap += 1
                        continue
                    ncrit += 1
                    rowsm = r.get("rows") or []
                    if (r.get("fl") or "") and (r.get("fb") or "") and r.get("fl") != r.get("fb"):
                        w1, w2 = _TENCRIT_DIFF
                    else:
                        w1, w2 = _tencrit_ref(r.get("ad") or "", r.get("fr") or "")
                    if rowsm != [w1, w2]:
                        out.append(("41건 전수", "%s(설정일 %s · %s) 기준표가 법령 표와 다릅니다: 표시 %s / %s · 법령 %s / %s"
                                    % (cid, r.get("fr"), (r.get("ad") or "")[:14], rowsm[0] if rowsm else None, rowsm[1] if len(rowsm) > 1 else None, w1, w2)))
                    if clips_m := r.get("clips"):
                        out.append(("41건 전수", "%s 기준표 칸 넘침·잘림: %s" % (cid, clips_m[:2])))
                    if len(rowsm) >= 2:
                        k = rowsm[0][0] + " / " + rowsm[1][0]
                        seen[k] = seen.get(k, 0) + 1
                if ncrit < 15:
                    out.append(("41건 전수", "기준표가 그려진 사건이 %d건뿐입니다(임차인 있는 사건은 기준표가 나와야 합니다)" % ncrit))
                if len(seen) < 5:
                    out.append(("41건 전수", "41건의 기준표 날짜가 %d가지(%s)뿐입니다 — 사건별로 갈려야 합니다" % (len(seen), list(seen)[:5])))
                if not out:
                    _note(ctx, "41건 전수: 기준표 %d건 · 기준표 없는 0명 사건 %d건 · 날짜 조합 %d가지(%s) — 법령 표와 100%% 일치"
                          % (ncrit, nwrap, len(seen), " · ".join("%s×%d" % (k, v) for k, v in sorted(seen.items(), key=lambda x: -x[1])[:6])))
                for fr, ad, want in _TENCRIT_SYNTH_CASES:
                    r = pg.evaluate(_TENCRIT_SYNTH_JS, {"fr": fr, "addr": ad})
                    if r.get("err"):
                        out.append(("경계 시험", "«%s»·«%s» 오류: %s" % (fr, ad, r["err"])))
                        continue
                    if r.get("rows") != want:
                        out.append(("경계 시험", "«%s»·«%s» → %s (기대 %s)" % (fr, ad, r.get("rows"), want)))
                    pg.wait_for_timeout(40)
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
            pg.close()
            pg = None
    except Exception as e:
        out.append(("기준표", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:
                pass
    return out


def _ten_probs(tag, cid, n, exp_reds, r, is_mobile=False):
    out = []
    def bad(msg):
        out.append(("%s %s" % (tag, cid), msg))
    if not r.get("crit") or not r.get("critTable"):
        return [("%s %s" % (tag, cid), "기준 블록(.v16-tencrit .v16-crit)이 없습니다")]
    if (r.get("critTitle") or "") != "[소액임차인 최우선변제 기준]":
        bad("기준표 제목이 «%s»입니다(«[소액임차인 최우선변제 기준]» 기대)" % (r.get("critTitle") or ""))
    ch = r.get("critHeaders") or []
    if ch != ["구분", "적용범위", "보증금", "보증금중일정액", "비고"]:
        bad("기준표 열 머리글이 %s 입니다(«구분·적용범위·보증금·보증금 중 일정액·비고» 5칸 기대)" % (ch,))
    if (r.get("critHeadAlign") or "") != "center":
        bad("기준표 열 머리글 정렬이 가운데가 아닙니다(%s)" % (r.get("critHeadAlign") or ""))
    if not _ten_light_blue(r.get("critHeadBg")):
        bad("기준표 열 머리글 바탕이 옅은 파랑이 아닙니다(%s)" % (r.get("critHeadBg") or ""))
    cr = r.get("critRows") or []
    w1, w2 = _TEN_CRIT_EXPECT.get(cid, ([], []))
    if len(cr) != 2 or (cr[0] or []) != w1 or (cr[1] or []) != w2:
        bad("기준표 5칸 표 내용이 사건 기준(최선순위설정일·소재지)과 다릅니다: %s / %s" % (cr[0] if len(cr) > 0 else None, cr[1] if len(cr) > 1 else None))
    if (r.get("cnote") or "") != "상가 적용범위 = 보증금 + (월세 × 100)":
        bad("비고 «상가 적용범위 = 보증금 + (월세 × 100)»가 «%s»입니다" % (r.get("cnote") or ""))
    if "월새" in (r.get("wrapText") or ""):
        bad("비고에 «월새» 오타가 남아 있습니다")
    if not _ten_red_ok(r.get("cnoteColor")):
        bad("비고가 빨간 글씨가 아닙니다(%s)" % (r.get("cnoteColor") or ""))
    if r.get("cnoteRowSpan") != 2:
        bad("비고 칸이 두 줄 병합(rowspan 2)이 아닙니다(%s)" % r.get("cnoteRowSpan"))
    if (r.get("hrW") is None) or abs(float(r.get("hrW") or 0) - float(r.get("wrapW") or 0)) > 1.0:
        bad("전체 가로 구분선 너비(%s)가 구역 너비(%s)와 다릅니다" % (r.get("hrW"), r.get("wrapW")))
    if (r.get("hrGapTop") or 0) < 12:
        bad("구분선 위 여백이 %spx로 좁습니다(12px 이상)" % (r.get("hrGapTop")))
    if (r.get("hrGapBottom") or 0) < 6:
        bad("구분선 아래 여백이 %spx로 좁습니다" % (r.get("hrGapBottom")))
    if (r.get("critToDates") is None) or (r.get("critToDates") or 0) < 30:
        bad("기준표와 아래 임차인 현황(단위:만원) 사이 세로 간격이 %spx입니다(30px 이상 기대)" % (r.get("critToDates") or 0))
    if (r.get("hrBorder") or "0px") == "0px":
        bad("구분선이 그려지지 않았습니다")
    if not r.get("orderOk"):
        bad("순서가 «최우선 기준 → 가로 구분선 → 기준일 → 표»가 아닙니다")
    if (r.get("unit") or "") != "(단위:천원)":
        bad("«(단위:천원)»이 «%s»로 다릅니다" % (r.get("unit") or ""))
    if r.get("srcBadge"):
        bad("이름 칸에 옛 중복 출처 딱지(.src)가 남아 있습니다(2026-12-29 B안 v4 삭제)")
    if r.get("dks") != ["*최선순위설정일", "*경매개시일", "*배당요구종기일"]:
        bad("기준일 3칸 이름이 다릅니다: %s" % (r.get("dks"),))
    dvs = r.get("dvs") or []
    if len(dvs) != 3 or any(not str(x or "").strip() for x in dvs):
        bad("기준일 3칸 값이 비었습니다: %s" % (dvs,))
    exp_h = ["점유자(임차인)", "보증금", "월세", "전입일/사업자등록일", "확정일자", "배당요구신청일", "임차권등기일"]
    if r.get("headers") != exp_h:
        bad("표 헤더 7칸이 %s입니다" % (r.get("headers"),))
    if not is_mobile:
        pdv = r.get("pairDiff")
        if pdv is None:
            bad("기준일 3칸과 표 열의 중심을 재지 못했습니다")
        elif pdv > 2.0:
            bad("기준일 3칸이 표 열(전입일·확정일자·배당요구신청일) 중심에서 %.2fpx 어긋납니다" % pdv)
    if r.get("rows") != min(n, 3):
        bad("본표 사람 줄이 %s줄입니다(%d명 사건 → %d줄 기대)" % (r.get("rows"), n, min(n, 3)))
    if (r.get("tot") or "") != "계 %d명" % n:
        bad("합계 줄이 «%s»입니다(«계 %d명» 기대)" % (r.get("tot") or "", n))
    if n >= 4 and (r.get("etc") or "") != "기타 %d명" % (n - 3):
        bad("기타 줄이 «%s»입니다(«기타 %d명» 기대)" % (r.get("etc") or "", n - 3))
    if n >= 4 and not r.get("btn"):
        bad("«전체 임차인 보기» 버튼이 없습니다")
    if n < 4 and (r.get("etc") or ""):
        bad("%d명 사건에 기타 줄이 있습니다" % n)
    wt = r.get("wrapText") or ""
    for w in ("미상", "출처 미확인"):
        if w in wt:
            bad("표 안에 «%s» 글씨가 있습니다 — 원본 공란은 공란 그대로 둬야 합니다" % w)
    if (r.get("tdBorder") or "") != "0px,0px" or (r.get("thBorder") or "") != "0px,0px":
        bad("표에 세로줄이 있습니다(td %s · th %s)" % (r.get("tdBorder"), r.get("thBorder")))
    if (r.get("tdAlign") or "") != "center" or (r.get("thAlign") or "") != "center":
        bad("표 칸 정렬이 가운데가 아닙니다(td %s · th %s)" % (r.get("tdAlign"), r.get("thAlign")))
    got = sorted(r.get("reds") or [])
    if got != sorted(exp_reds):
        bad("빨간 날짜가 %s입니다(기대 %s — 기준일보다 앞선 전입일·종기일 이후 배당요구일만)" % (got, sorted(exp_reds)))
    if r.get("clips"):
        bad("칸 넘침·잘림 %d건 — %s" % (r.get("clipCount") or len(r.get("clips")), (r.get("clips") or [""])[0]))
    if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
        bad("가로 넘침(문서 %s > 창 %s)" % (r.get("sw"), r.get("cw")))
    if r.get("rowOverlap"):
        bad("표 줄 겹침 %d건" % r.get("rowOverlap"))
    for k, nm in (("critHrOverlap", "최우선 기준/구분선"), ("hrDatesOverlap", "구분선/기준일"), ("datesHeadOverlap", "기준일/표")):
        if r.get(k):
            bad("%s 겹침" % nm)
    return out


def _ten_modal_probs(tag, cid, n, m):
    if not m.get("open"):
        return [("%s %s" % (tag, cid), "«전체 임차인 보기»를 눌렀는데 팝업이 열리지 않았습니다")]
    out = []
    def bad(msg):
        out.append(("%s %s 팝업" % (tag, cid), msg))
    if not m.get("crit") or not m.get("hasHr"):
        bad("팝업에 최우선 기준 블록·가로 구분선이 없습니다")
    if (m.get("critTitle") or "") != "[소액임차인 최우선변제 기준]":
        bad("팝업의 기준표 제목이 «%s»입니다" % (m.get("critTitle") or ""))
    if m.get("critHeaders") != ["구분", "적용범위", "보증금", "보증금중일정액", "비고"]:
        bad("팝업의 기준표 열 머리글이 %s입니다" % (m.get("critHeaders"),))
    mcr = m.get("critRows") or []
    mw1, mw2 = _TEN_CRIT_EXPECT.get(cid, ([], []))
    if len(mcr) != 2 or (mcr[0] or []) != mw1 or (mcr[1] or []) != mw2:
        bad("팝업의 기준표 5칸 내용이 사건 기준(최선순위설정일·소재지)과 다릅니다: %s" % (mcr,))
    if (m.get("cnote") or "") != "상가 적용범위 = 보증금 + (월세 × 100)":
        bad("팝업의 비고가 «%s»입니다" % (m.get("cnote") or ""))
    if not _ten_red_ok(m.get("cnoteColor")):
        bad("팝업의 비고가 빨간 글씨가 아닙니다(%s)" % (m.get("cnoteColor") or ""))
    if (m.get("unit") or "") != "(단위:천원)":
        bad("팝업의 단위가 «%s»입니다" % (m.get("unit") or ""))
    if m.get("dks") != ["*최선순위설정일", "*경매개시일", "*배당요구종기일"]:
        bad("팝업의 기준일 3칸 이름이 다릅니다: %s" % (m.get("dks"),))
    exp_h = ["점유자(임차인)", "보증금", "월세", "전입일/사업자등록일", "확정일자", "배당요구신청일", "임차권등기일"]
    if m.get("headers") != exp_h:
        bad("팝업 표 헤더가 %s입니다" % (m.get("headers"),))
    if m.get("rows") != n:
        bad("팝업 사람 줄이 %s줄입니다(%d명 기대)" % (m.get("rows"), n))
    if (m.get("tot") or "") != "계 %d명" % n:
        bad("팝업 합계 줄이 «%s»입니다(«계 %d명» 기대)" % (m.get("tot") or "", n))
    if "빨간색 날짜는 기준일보다 앞선 날이며" not in (m.get("note") or ""):
        bad("팝업에 빨간 날짜 공통 주석이 없습니다")
    wt = m.get("wrapText") or ""
    for w in ("미상", "출처 미확인"):
        if w in wt:
            bad("팝업 표 안에 «%s» 글씨가 있습니다" % w)
    if (m.get("boxSW") or 0) > (m.get("boxCW") or 0) + 1:
        bad("팝업 안에서 가로로 넘칩니다(%s > %s)" % (m.get("boxSW"), m.get("boxCW")))
    if (m.get("tblW") or 0) <= 0:
        bad("팝업에 표가 그려지지 않았습니다")
    return out


def search_tenantNewForm(ctx):
    """Ⅱ. 점유자(임차인) 현황 새 양식 — [주택 최우선]·[상가 최우선] 나란히·적용범위·빨간 주석·여백+전체 가로 구분선·표 헤더 7칸(맨 끝 임차권등기일)·(단위:만원)·기준일 3칸 열 중심·원본 공란 그대로(미상·출처 미확인 0)·1명도 계 1명·4명 이상 기타+계+팝업(새 양식)·세로줄 0·가운데 정렬·빨간 날짜·겹침/넘침/잘림/가로넘침 0(PC 1400·1024·모바일 390)을 잰다."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in [
        ("[소액임차인 최우선변제 기준]", "최우선변제 기준표 제목"),
        ("상가 적용범위 =<br> 보증금 + (월세 × 100)", "비고 빨간 글씨"),
        ("* 빨간색 날짜는 기준일보다 앞선 날이며, 실제 대항력은 점유 여부 등에 따라 달라질 수 있습니다.", "빨간 날짜 공통 주석"),
    ]:
        if tok not in raw:
            out.append(("새 양식", "«%s»가 파일에 없습니다" % nm))
    for badtok, nm in (("[주택 최우선]", "옛 [주택 최우선] 표"), ("[상가 최우선]", "옛 [상가 최우선] 표"), ("월새", "«월새» 오타")):
        if badtok in raw:
            out.append(("새 양식", "«%s»가 파일에 남아 있습니다" % nm))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("새 양식", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    CASES = [("2025타경1422", 0, []), ("2025타경22180", 1, []), ("2025타경102711", 2, ["1999.02.01"]),
             ("2024타경1234", 7, ["2022.01.10", "2021.11.02"]),
             ("2025타경54777", 1, [])]
    pg = None
    mp = None
    try:
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("PC 1024", 1024, 900, False), ("모바일 390", 390, 844, True)):
            kw = {"viewport": {"width": w, "height": h}}
            if is_mob:
                kw.update(device_scale_factor=2, is_mobile=True, has_touch=True)
            pg = _BROWSER.new_page(**kw)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(100)
            for cid, n, exp_reds in CASES:
                pg.evaluate("() => { try { if (window.v17TenAllClose) window.v17TenAllClose(); } catch (e) { } }")
                ok = pg.evaluate(_TEN_OPEN_JS, cid)
                if ok != "ok":
                    out.append(("%s %s" % (tag, cid), "사건 화면을 열지 못했습니다(%s)" % ok))
                    continue
                pg.wait_for_timeout(80)
                if n == 0:
                    pg.wait_for_timeout(30)
                    z = pg.evaluate(_TEN_ZERO_JS)
                    if z.get("wrap") or z.get("crit"):
                        out.append(("%s %s" % (tag, cid), "0명 사건에 새 양식 표·최우선 블록이 그려졌습니다(기존 안내만 있어야 함)"))
                    if "0원" not in (z.get("body") or "") or "임차인 자체가 없습니다" not in (z.get("body") or ""):
                        out.append(("%s %s" % (tag, cid), "0명 사건의 기존 안내(«0원입니다. 임차인 자체가 없습니다.»)가 없습니다"))
                    continue
                ex = pg.evaluate(_TEN_EXPAND_JS)
                if ex != "ok":
                    out.append(("%s %s" % (tag, cid), "점유자(임차인) 현황을 펼치지 못했습니다(%s)" % ex))
                    continue
                pg.wait_for_timeout(40)
                r = pg.evaluate(_TEN_READ_JS)
                out.extend(_ten_probs(tag, cid, n, exp_reds, r, is_mobile=is_mob))
                if (tag == "PC 1400" and n in (1, 2, 7, 16)) or (tag == "모바일 390" and n in (1, 7, 16)):
                    if r.get("crit"):
                        _note(ctx, "Ⅱ. 점유자(임차인) 현황(%s · %s · %d명): %s · 기준표 5칸(%s) · 기준표~기준일 %.0fpx · 구분선 위 %.0fpx·아래 %.0fpx·너비 %.0fpx/%.0fpx · 헤더 %d칸 · 줄 %s(기타 %s · %s) · 빨간 날짜 %d · 클립 %d · 가로넘침 %d"
                              % (tag, cid, n, r.get("critTitle") or "", " / ".join(" ".join(x) for x in (r.get("critRows") or [])),
                                 r.get("critToDates") or 0, r.get("hrGapTop") or 0, r.get("hrGapBottom") or 0, r.get("hrW") or 0, r.get("wrapW") or 0,
                                 len(r.get("headers") or []), r.get("rows"), r.get("etc") or "-", r.get("tot"),
                                 len(r.get("reds") or []), r.get("clipCount") or 0, max(0, (r.get("sw") or 0) - (r.get("cw") or 0))))
                if n >= 4 and ((tag == "PC 1400") or (tag == "모바일 390" and cid == "2024타경1234")):
                    btn = pg.query_selector("#v16-item-ten .v16-tenbtn button")
                    if not btn:
                        out.append(("%s %s" % (tag, cid), "«전체 임차인 보기» 단추를 찾지 못했습니다"))
                    else:
                        btn.click()
                        pg.wait_for_timeout(40)
                        mm = pg.evaluate(_TEN_MODAL_JS)
                        out.extend(_ten_modal_probs(tag, cid, n, mm))
                        pg.evaluate("() => { try { if (window.v17TenAllClose) window.v17TenAllClose(); } catch (e) { } }")
                        pg.wait_for_timeout(30)
                        closed = pg.evaluate("() => { const m = document.getElementById('v17-tenmodal'); return !m || getComputedStyle(m).display === 'none'; }")
                        if not closed:
                            out.append(("%s %s 팝업" % (tag, cid), "«닫기» 뒤에도 팝업이 닫히지 않았습니다"))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
            if tag == "PC 1400":
                syn = pg.evaluate(_TEN_SYNTH_JS)
                if "미상" in (syn.get("text") or "") or "출처 미확인" in (syn.get("text") or ""):
                    out.append(("공란 원칙", "원본이 공란인 칸에 «미상»·«출처 미확인»이 나옵니다: %s" % (syn.get("text") or "")[:80]))
                if syn.get("rowCount") != 3:
                    out.append(("2줄·합계", "시험용 3명 표의 사람 줄이 %s줄입니다" % syn.get("rowCount")))
                if syn.get("sub1") != "401호/주거임차인":
                    out.append(("호실·권원", "«%s»가 «401호/주거임차인»이 아닙니다" % (syn.get("sub1"),)))
                if syn.get("sub2") != "1층 101호/점포임차인":
                    out.append(("호실·권원", "«%s»가 «1층 101호/점포임차인»이 아닙니다" % (syn.get("sub2"),)))
                # 2026-12-29 (시트1 325~328행 B안 v4): 이름 칸 중복 딱지(.src) 삭제 · 값 옆 출처 꼬리표(.ms.tg)
                if syn.get("badge1") or syn.get("badge2"):
                    out.append(("출처 딱지 삭제", "이름 칸에 옛 중복 출처 딱지(.src)가 남아 있습니다"))
                if "(등기)" not in (syn.get("tags1") or []) or "(목록)" not in (syn.get("tags1") or []):
                    out.append(("값 옆 출처 꼬리표", "홍길동 값 옆 출처 꼬리표에 «(등기)»·«(목록)»가 없습니다: %s" % (syn.get("tags1"),)))
                if "(등기/권리)" not in (syn.get("tags2") or []):
                    out.append(("값 옆 출처 꼬리표", "김철수 값 옆 출처 꼬리표가 «(등기/권리)»가 아닙니다: %s" % (syn.get("tags2"),)))
                dep1 = syn.get("dep1") or []
                if len(dep1) != 2 or "50,000" not in dep1[0] or "30,000" not in dep1[1]:
                    out.append(("출처 간 불일치 2줄", "보증금 불일치가 «큰 금액 50,000 / 작은 금액 30,000» 두 줄이 아닙니다: %s" % (dep1,)))
                if syn.get("depRed1"):
                    out.append(("출처 간 불일치 2줄", "다른 쪽 금액에 빨간 글씨가 붙었습니다: %s" % (syn.get("depRed1"),)))
                fix1 = syn.get("fix1") or []
                if len(fix1) != 2 or "2020.02.07" not in fix1[0] or "2020.01.06" not in fix1[1]:
                    out.append(("출처 간 불일치 2줄", "확정일자 불일치가 두 줄이 아닙니다: %s" % (fix1,)))
                div1 = syn.get("div1") or []
                if len(div1) != 2 or "2026.03.01" not in div1[0] or "2026.02.01" not in div1[1]:
                    out.append(("출처 간 불일치 2줄", "배당요구신청일 불일치가 두 줄이 아닙니다: %s" % (div1,)))
                if len(syn.get("divRed1") or []) != 2:
                    out.append(("빨간 날짜", "종기일(2026.01.21) 이후 배당요구일이 빨간 글씨가 아닙니다: %s" % (syn.get("divRed1"),)))
                tc = syn.get("totCells") or []
                if len(tc) < 2 or tc[0] != "계 3명" or "150,000" not in tc[1] or "공란 1명 제외" not in tc[1]:
                    out.append(("합계(큰 금액 기준)", "합계가 «계 3명 · 150,000(공란 1명 제외)»가 아닙니다: %s" % (tc[:3],)))
                if (syn.get("dep3") or [""])[0] or (syn.get("move3") or [""])[0]:
                    out.append(("공란 원칙", "원본 공란(보증금·전입일)에 글씨가 들어갔습니다: %s / %s" % (syn.get("dep3"), syn.get("move3"))))
                if (syn.get("fix3") or [""])[0] != "-" or (syn.get("div3") or [""])[0] != "-":
                    out.append(("공란 원칙", "원본 공란(확정일자·배당요구신청일)이 «-»가 아닙니다: %s / %s" % (syn.get("fix3"), syn.get("div3"))))
                # 시험용 표의 기하 검사는 실제 화면과 별개라 생략
            pg.close()
        _note(ctx, "Ⅱ. 점유자(임차인) 현황 새 양식: PC 1400·1024·모바일 390 — 0·1·2·7·16명 5사건 + 팝업(7·16명) + 시험용 원자료(2줄 불일치·큰 금액 합계· 호실/권원/출처·빨간 날짜·공란) 통과")
    except Exception as e:
        out.append(("새 양식", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


def search_cartTenantExamples(ctx):
    """마이페이지 장바구니 임차인 예시 7건(0·1·2·3·4·10·17명) — 기본 예시 목록 포함·사건번호 옆 «임차인 N명» 배지·클릭 시 Ⅱ. 점유자(임차인) 현황 오류 없이 열림(PC 1400·모바일 390)·기존 localStorage 장바구니에 7건 자동 합류·1페이지 검색 목록 배지."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("tencnt-badge", "«임차인 N명» 배지 CSS"), ("ra_cart_seed_v2", "장바구니 시드 버전 플래그")):
        if tok not in raw:
            out.append(("배지·시드", "파일에 %s(«%s»)가 없습니다" % (tok, nm)))
    CASES7 = [
        ("2025타경1197", "대구지방법원", 0, []),
        ("2025타경8582", "대구지방법원", 1, ["2019.08.26"]),
        ("2026타경100298", "대구지방법원", 2, []),
        ("2025타경5339", "서울북부지방법원", 2, ["2022.08.08"]),
        ("2025타경13083", "서울남부지방법원", 4, ["2020.11.23", "2020.11.23", "2022.04.22"]),
        ("2025타경12296", "서울북부지방법원", 10, []),
        ("2024타경7054", "수원지방법원", 9, []),
    ]
    try:
        _get_page(path)
    except Exception as e:
        return out + [("장바구니 예시", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
            kw = {"viewport": {"width": w, "height": h}}
            if is_mob:
                kw.update(device_scale_factor=2, is_mobile=True, has_touch=True)
            pg = _BROWSER.new_page(**kw)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(100)
            # ① 기본 예시 목록 — 새 브라우저(localStorage 비어 있음)에서도 테스트 7건 포함
            base = pg.evaluate("() => ({ids: batchSavedIds.slice(), flag: (function () { try { return localStorage.getItem('ra_cart_seed_v2'); } catch (e) { return null; } })()})")
            if not is_mob:
                # ② 기존 사용자 — localStorage에 옛 장바구니가 저장돼 있고 시드 v2 플래그가 없을 때 7건 자동 합류
                pg.evaluate("""
                    () => {
                      try {
                        localStorage.removeItem('ra_cart_seed_v2');
                        localStorage.setItem('ra_cart_cases', JSON.stringify(['수원지방법원|2025타경54777', '제주지방법원|2025타경1970', '인천지방법원|2025타경1422']));
                      } catch (e) { }
                    }""")
                pg.reload(wait_until="load")
                pg.wait_for_timeout(100)
                mg = pg.evaluate("() => ({ids: batchSavedIds.slice(), flag: (function () { try { return localStorage.getItem('ra_cart_seed_v2'); } catch (e) { return null; } })(), saved: (function () { try { return JSON.parse(localStorage.getItem('ra_cart_cases') || '[]'); } catch (e) { return []; } })()})")
                ids = mg.get("ids") or []
                for cid, court, n, _r in CASES7:
                    u = court + "|" + cid
                    if u not in ids:
                        out.append((tag + " 기존 장바구니 합류", "«%s»가 기존 장바구니(localStorage ra_cart_cases)에 합류되지 않았습니다" % u))
                    if u not in (mg.get("saved") or []):
                        out.append((tag + " 기존 장바구니 합류", "«%s»가 localStorage ra_cart_cases에 저장되지 않았습니다" % u))
                if mg.get("flag") != "1":
                    out.append((tag + " 기존 장바구니 합류", "시드 버전 플래그(ra_cart_seed_v2)가 «%s»입니다(«1» 기대)" % mg.get("flag")))
                if len(ids) != 10:
                    out.append((tag + " 기존 장바구니 합류", "기존 3건 + 테스트 7건 = 10건이어야 하는데 %d건입니다" % len(ids)))
            else:
                for cid, court, n, _r in CASES7:
                    u = court + "|" + cid
                    if u not in (base.get("ids") or []):
                        out.append((tag + " 기본 예시", "«%s»가 기본 장바구니에 없습니다" % u))
            # ③ 마이페이지 장바구니 목록 — 각 행 사건번호 옆 «임차인 N명» 배지
            pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
            pg.wait_for_timeout(30)
            pg.evaluate("() => { if (typeof openMyPage === 'function') openMyPage(); }")
            pg.wait_for_timeout(70)
            rows = pg.evaluate("""
                () => Array.from(document.querySelectorAll('#v4-list-b2b .v4-caserow')).map(r => {
                  const cb = r.querySelector('input.cbx');
                  const b = r.querySelector('.tencnt-badge');
                  return { uid: cb ? (cb.getAttribute('data-uid') || '') : '',
                           badge: b ? String(b.textContent || '').replace(/\\s+/g, ' ').trim() : '',
                           txt: String(r.innerText || '') };
                })""")
            rmap = {}
            for r in (rows or []):
                rmap[r.get("uid") or ""] = r
            for cid, court, n, _r in CASES7:
                u = court + "|" + cid
                r = rmap.get(u)
                if not r:
                    out.append((tag + " 장바구니", "«%s» 행이 마이페이지 장바구니에 없습니다" % u))
                    continue
                want = "임차인 %d명" % n
                if r.get("badge") != want:
                    out.append((tag + " 배지", "«%s» 사건번호 옆 배지가 «%s»입니다(«%s» 기대)" % (cid, r.get("badge") or "(없음)", want)))
            if is_mob:
                ov = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
                if (ov or 0) > 1:
                    out.append((tag + " 장바구니", "마이페이지에서 가로로 넘칩니다(문서 %spx 초과)" % ov))
            # ④ 각 사건 클릭 → Ⅱ. 점유자(임차인) 현황 + Ⅲ. 예상수익 분석 오류 없이 열림
            for cid, court, n, exp_reds in CASES7:
                u = court + "|" + cid
                ck = pg.evaluate("""
                    (u) => {
                      try {
                        state.mode = 'bidder';
                        state.v13SkipStage = true;
                        const rows = Array.from(document.querySelectorAll('#v4-list-b2b .v4-caserow'));
                        const row = rows.find(r => { const cb = r.querySelector('input.cbx'); return cb && cb.getAttribute('data-uid') === u; });
                        if (!row) return 'norow';
                        const btn = row.querySelector('.v4-actions button.primary') || row.querySelector('.v4-actions button') || row.querySelector('button');
                        if (!btn) return 'nobtn';
                        btn.click();
                        state.v13SkipStage = false;
                        document.querySelectorAll('.modal-bg').forEach(m => { m.style.display = 'none'; });
                        return 'ok';
                      } catch (e) { return 'err:' + String(e).slice(0, 120); }
                    }""", u)
                if ck != "ok":
                    out.append((tag + " " + cid, "마이페이지 행의 «권리분석» 단추를 누르지 못했습니다(%s)" % ck))
                    continue
                pg.wait_for_timeout(70)
                cur = pg.evaluate("() => ((typeof state !== 'undefined' && state.curCase) ? state.curCase.id : '')")
                if cur != cid:
                    out.append((tag + " " + cid, "«권리분석» 단추를 눌렀는데 열린 사건이 «%s»입니다" % cur))
                    continue
                if n == 0:
                    z = pg.evaluate(_TEN_ZERO_JS)
                    if z.get("wrap") or z.get("crit"):
                        out.append((tag + " " + cid, "0명 사건에 새 양식 표·최우선 블록이 그려졌습니다(기존 안내만 있어야 함)"))
                    if "0원" not in (z.get("body") or "") or "임차인 자체가 없습니다" not in (z.get("body") or ""):
                        out.append((tag + " " + cid, "0명 사건의 기존 안내(«0원입니다. 임차인 자체가 없습니다.»)가 없습니다"))
                else:
                    ex = pg.evaluate(_TEN_EXPAND_JS)
                    if ex != "ok":
                        out.append((tag + " " + cid, "점유자(임차인) 현황을 펼치지 못했습니다(%s)" % ex))
                        continue
                    pg.wait_for_timeout(40)
                    r = pg.evaluate(_TEN_READ_JS)
                    if not r.get("hasWrap"):
                        out.append((tag + " " + cid, "새 양식 점유자(임차인) 현황(.v16-tenwrap)이 없습니다"))
                    else:
                        out.extend(_ten_probs(tag, cid, n, exp_reds, r, is_mobile=is_mob))
                # Ⅲ. 예상수익 분석
                sim = pg.evaluate("""() => {
                    const s = document.getElementById('v16sim');
                    const sal = document.getElementById('sim-sale');
                    const root = document.getElementById('v16-root');
                    return {sim: !!s, sale: sal ? String(sal.value || '') : '',
                            bad: root ? /undefined|NaN|null/.test(root.innerText || '') : true};
                }""")
                if not sim.get("sim"):
                    out.append((tag + " " + cid, "Ⅲ. 예상수익 분석(#v16sim)이 그려지지 않았습니다"))
                if sim.get("bad"):
                    out.append((tag + " " + cid, "결과 화면에 깨진 값(undefined·NaN·null)이 보입니다"))
                if n != 0:
                    if not (sim.get("sale") or "").strip() or sim.get("sale") == "0":
                        out.append((tag + " " + cid, "Ⅲ. 예상수익 분석 «예상매도가»가 비어 있습니다(«%s»)" % sim.get("sale")))
                if n >= 4:
                    hasbtn = pg.evaluate("!!document.querySelector('#v16-item-ten .v16-tenbtn button')")
                    if not hasbtn:
                        out.append((tag + " " + cid, "«전체 임차인 보기» 단추를 찾지 못했습니다"))
                    else:
                        pg.evaluate("() => document.querySelector('#v16-item-ten .v16-tenbtn button').click()")
                        pg.wait_for_timeout(40)
                        mm = pg.evaluate(_TEN_MODAL_JS)
                        out.extend(_ten_modal_probs(tag, cid, n, mm))
                        pg.evaluate("() => { if (window.v17TenAllClose) window.v17TenAllClose(); }")
                        pg.wait_for_timeout(30)
                        closed = pg.evaluate("() => { const m = document.getElementById('v17-tenmodal'); return !m || getComputedStyle(m).display === 'none'; }")
                        if not closed:
                            out.append((tag + " " + cid + " 팝업", "«닫기» 뒤에도 팝업이 닫히지 않았습니다"))
                pg.evaluate("() => { if (typeof openMyPage === 'function' && state.user) openMyPage(); }")
                pg.wait_for_timeout(50)
            # ⑤ 1페이지 검색 목록 — 사건번호 옆 «임차인 N명» 배지
            if not is_mob:
                for cid, court, n, _r in (CASES7[0], CASES7[2], CASES7[4], CASES7[6]):
                    pg.evaluate("(q) => { const el = document.getElementById('s-query'); if (el) el.value = q; if (typeof renderSearchList === 'function') renderSearchList(); }", cid)
                    pg.wait_for_timeout(50)
                    sr = pg.evaluate("""() => { const r = document.querySelector('#sr-list .sr-row'); if (!r) return null; const b = r.querySelector('.tencnt-badge'); return {uid: r.getAttribute('data-uid') || '', badge: b ? String(b.textContent || '').replace(/\\s+/g, ' ').trim() : ''}; }""")
                    want_uid = court + "|" + cid
                    if not sr:
                        out.append((tag + " 검색 목록", "«%s» 검색 결과 줄이 없습니다" % cid))
                    elif sr.get("uid") != want_uid:
                        out.append((tag + " 검색 목록", "«%s» 검색 결과 줄의 사건이 «%s»입니다" % (cid, sr.get("uid"))))
                    elif sr.get("badge") != "임차인 %d명" % n:
                        out.append((tag + " 검색 목록 배지", "«%s» 사건번호 옆 배지가 «%s»입니다(«임차인 %d명» 기대)" % (cid, sr.get("badge") or "(없음)", n)))
                    pg.evaluate("() => { if (typeof closeModal === 'function') closeModal('modal-search-results'); }")
                    pg.wait_for_timeout(30)
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:80])))
            pg.close()
            pg = None
        _note(ctx, "마이페이지 장바구니 임차인 예시 7건(0·1·2·3·4·10·17명): PC 1400·모바일 390 — 기본 예시·기존 장바구니 자동 합류·«임차인 N명» 배지·클릭 시 Ⅱ. 점유자(임차인) 현황(0명 안내 포함)·Ⅲ. 예상수익 분석·팝업(4·10·17명)·1페이지 검색 목록 배지 통과")
    except Exception as e:
        out.append(("장바구니 예시", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


_O56_READ_JS = r"""({cid, kind}) => {
  try {
    if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return {err: 'case_not_found'};
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    var it = document.getElementById('v16-item-' + kind);
    if (!it) return {err: 'no_item'};
    if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
    var body = it.querySelector('.v16-body');
    var tbl = body.querySelector('.uc52-t');
    if (!tbl) return {err: 'no_table', txt: (body.innerText || '').slice(0, 120)};
    var R = function (e) { var r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var trs = Array.prototype.slice.call(tbl.querySelectorAll('tbody tr'));
    var data = [], etc = null, tot = null;
    trs.forEach(function (tr) {
      var tds = Array.prototype.slice.call(tr.children);
      if (tr.classList.contains('tot')) { var tn = tr.querySelector('.tot-n'), tcs = tn ? getComputedStyle(tn) : null; tot = {text: txt(tr), cells: tds.length, colspan: tds.length ? tds[0].colSpan : 0, align: tds.length ? getComputedStyle(tds[0]).textAlign : '', ncol: tcs ? tcs.color : '', nfw: tcs ? tcs.fontWeight : ''}; }
      else if (tr.classList.contains('etc')) etc = {text: txt(tr), cells: tds.length, colspan: tds.length ? tds[0].colSpan : 0, align: tds.length ? getComputedStyle(tds[0]).textAlign : ''};
      else data.push({item: (function () { var s = ''; Array.prototype.forEach.call(tds[0].childNodes, function (nd) { if (nd.nodeType === 3) s += nd.textContent; }); return s.replace(/\s+/g, ' ').trim(); })(), sub: txt(tds[0].querySelector('.sm')), cells: tds.map(function (td) { return {t: txt(td), al: getComputedStyle(td).textAlign}; })});
    });
    var reds = [];
    trs.forEach(function (tr) {
      if (tr.classList.contains('tot') || tr.classList.contains('etc')) return;
      Array.prototype.forEach.call(tr.querySelectorAll('td'), function (td) {
        var t = txt(td);
        if (/가능|불가/.test(t)) reds.push({t: t, col: getComputedStyle(td).color, fw: getComputedStyle(td).fontWeight});
      });
    });
    var th = tbl.querySelector('thead th');
    var btns = Array.prototype.slice.call(body.querySelectorAll('.uc52-btns button')).map(function (b) { var r = R(b); return {t: txt(b), l: Math.round(r.l * 10) / 10, r: Math.round(r.r * 10) / 10, tp: Math.round(r.t * 10) / 10, b: Math.round(r.b * 10) / 10}; });
    var sumEl = body.querySelector('.uc52-sum'), sumN = body.querySelectorAll('.uc52-sum').length;
    var clip = [], outside = [];
    body.querySelectorAll('*').forEach(function (e) {
      if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clip.push((e.className || e.tagName) + ':' + txt(e).slice(0, 18));
      var rr = e.getBoundingClientRect();
      if (rr.width > 0 && (rr.right > window.innerWidth + 1 || rr.left < -1)) outside.push((e.className || e.tagName) + ':' + txt(e).slice(0, 18));
    });
    var rowOverlap = 0, rects = trs.map(R);
    for (var i = 1; i < rects.length; i++) if (rects[i].t < rects[i - 1].b - 0.5) rowOverlap++;
    var tblR = R(tbl), sumR = sumEl ? R(sumEl) : null, btnsEl = body.querySelector('.uc52-btns'), btnR = btnsEl ? R(btnsEl) : null;
    var gap = btnR ? Math.round((btnR.t - tblR.b) * 10) / 10 : null, btnNext = !!(btnsEl && tbl.nextElementSibling === btnsEl);
    var overlap = rowOverlap + ((sumR && sumR.t < tblR.b - 0.5) ? 1 : 0) + ((btnR && sumR && btnR.t < sumR.b - 0.5) ? 1 : 0) + ((btnR && btnR.t < tblR.b - 0.5) ? 1 : 0);
    var arr = kind === 'unreg' ? (c.unregItems || []) : (c.exclItems || []);
    return {err: '', g: it.getAttribute('data-g'), headers: Array.prototype.slice.call(tbl.querySelectorAll('thead th')).map(txt), data: data, etc: etc, tot: tot, sum: txt(sumEl), sumN: sumN, gap: gap, btnNext: btnNext,
      btns: btns, hasAll: !!body.querySelector('.uc52-allbtn'), hasDoc: !!body.querySelector('.uc52-docbtn'), reds: reds,
      thBg: getComputedStyle(th).backgroundColor, thAlign: getComputedStyle(th).textAlign,
      tdBorder: [getComputedStyle(tbl.querySelector('tbody td')).borderLeftWidth, getComputedStyle(tbl.querySelector('tbody td')).borderRightWidth].join(','),
      docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth,
      clip: clip.slice(0, 4), clipN: clip.length, outside: outside.slice(0, 4), outsideN: outside.length, overlap: overlap,
      bodyText: txt(body), areas: arr.map(function (x) { return x && x.area != null ? Number(x.area) : null; })};
  } catch (e) { return {err: 'err:' + String(e).slice(0, 140)}; }
}"""

_O56_MODAL_JS = r"""({cid, kind}) => {
  try {
    var it = document.getElementById('v16-item-' + (kind || 'noown'));
    var ab = it ? it.querySelector('.uc52-allbtn') : null;
    if (!ab) return {err: 'no_allbtn'};
    ab.click();
    var m = document.getElementById('uc52-modal');
    if (!m || !m.classList.contains('open')) return {err: 'modal_not_open'};
    var box = m.querySelector('.uc52-mbox');
    var txt = function (e) { return e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var R = function (e) { var r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
    var tbl = box.querySelector('.uc52-t');
    var trs = Array.prototype.slice.call(tbl.querySelectorAll('tbody tr'));
    var data = [], etc = null, tot = null;
    trs.forEach(function (tr) {
      var tds = Array.prototype.slice.call(tr.children);
      if (tr.classList.contains('tot')) { var tn = tr.querySelector('.tot-n'), tcs = tn ? getComputedStyle(tn) : null; tot = {text: txt(tr), cells: tds.length, colspan: tds.length ? tds[0].colSpan : 0, align: tds.length ? getComputedStyle(tds[0]).textAlign : '', ncol: tcs ? tcs.color : '', nfw: tcs ? tcs.fontWeight : ''}; }
      else if (tr.classList.contains('etc')) etc = txt(tr);
      else { var s0 = ''; Array.prototype.forEach.call(tds[0].childNodes, function (nd) { if (nd.nodeType === 3) s0 += nd.textContent; }); data.push({item: s0.replace(/\s+/g, ' ').trim(), cells: tds.length}); }
    });
    var pdf = box.querySelector('.uc52-pdfbtn'), close = box.querySelector('.uc52-mbtn'), x = box.querySelector('.uc52-mclose');
    var boxR = R(box), pdfR = pdf ? R(pdf) : null, closeR = close ? R(close) : null, tblR = R(tbl), ft = box.querySelector('.uc52-mft'), ftR = ft ? R(ft) : null;
    var clip = [], outside = [];
    box.querySelectorAll('*').forEach(function (e) {
      if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clip.push((e.className || e.tagName) + ':' + txt(e).slice(0, 18));
      var rr = e.getBoundingClientRect();
      if (rr.width > 0 && (rr.right > boxR.r + 1.5 || rr.left < boxR.l - 1.5)) outside.push((e.className || e.tagName) + ':' + txt(e).slice(0, 18));
    });
    var rowOverlap = 0, rects = trs.map(R);
    for (var i = 1; i < rects.length; i++) if (rects[i].t < rects[i - 1].b - 0.5) rowOverlap++;
    var bodyText = txt(box);
    return {err: '', open: m.classList.contains('open'), title: txt(box.querySelector('#uc52-mtitle')), meta: txt(box.querySelector('.uc52-mmeta')), sub: txt(box.querySelector('.uc52-msub')),
      data: data, etc: etc, tot: tot, sumN: box.querySelectorAll('.uc52-sum').length, headers: Array.prototype.slice.call(tbl.querySelectorAll('thead th')).map(txt),
      pdf: pdf ? txt(pdf) : '', pdfR: pdfR, closeR: closeR, ftR: ftR, tblR: tblR, boxR: boxR,
      pdfLeft: !!(pdfR && closeR && pdfR.l < closeR.l && Math.abs(pdfR.t - closeR.t) <= 2 && pdfR.l < boxR.l + boxR.w / 2),
      footBelow: !!(ftR && ftR.t >= tblR.b - 0.5),
      xExists: !!x, boxSW: box.scrollWidth, boxCW: box.clientWidth, docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth,
      clip: clip.slice(0, 4), clipN: clip.length, outside: outside.slice(0, 4), outsideN: outside.length, rowOverlap: rowOverlap, bodyText: bodyText,
      bodyPrintClass: document.body.classList.contains('uc52-print')};
  } catch (e) { return {err: 'err:' + String(e).slice(0, 140)}; }
}"""


def search_unregExclForm(ctx):
    """⑤·⑥ 미등기·매각 제외 새 양식 — 12 샘플·배지·건수 자르기·«계) 등기안됨 N건»/«계) 소유권취득 불가 N건» 한 칸 빨간 굵은 글씨·중복 요약 줄 0·버튼 줄 «계» 줄 바로 밑·면적 내림차순·«합계» 0·팝업+인쇄 PDF·버튼 한 줄·장바구니 시드 v3·PC 1400/모바일 390 넘침/겹침/오류 0."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("ra_cart_seed_v3", "새 장바구니 시드 플래그"), ("uc52-badge", "⑤·⑥ 배지 클래스"),
                    ("인쇄 PDF", "팝업 «인쇄 PDF» 버튼"), ("uc52-print", "인쇄 전용 클래스"),
                    ("body.uc52-print > *:not(#uc52-modal)", "팝업만 인쇄하는 @media print 규칙"),
                    ("unregItems", "미등기 자료 칸 unregItems"), ("계) 등기안됨", "⑤ 새 «계» 문구"),
                    ("계) 소유권취득 불가", "⑥ 새 «계» 문구")):
        if tok not in raw:
            out.append(("파일", "%s(«%s»)가 파일에 없습니다" % (nm, tok)))
    if "uc52-sum" in raw:
        out.append(("파일", "표 아래 중복 요약 줄(.uc52-sum)이 파일에 남아 있습니다"))
    for oldtok in ("계 등기 안 됨 ", "계 매각 제외 "):
        if oldtok in raw:
            out.append(("파일", "옛 «계» 문구(«%s…»)가 파일에 남아 있습니다" % oldtok))
    UNC = "제시외 건물 · 미등기/제시외(매각 포함 여부 명세서 확인 필요)"
    INC = "제시외 건물 · 매각 포함 (등기 안 됨)"
    SAMP = [
        ("2025타경514170", "5", ["대지권"], ["대지권 면적 미상 (원자료 공란)"], "계) 등기안됨 1건"),
        ("2025타경5912(1)", "5", ["대지권"], ["대지권 면적 45.3㎡ (13.7평)"], "계) 등기안됨 1건"),
        ("2025타경4212", "5", ["대지권"], ["대지권 면적 55.0㎡ (16.6평)"], "계) 등기안됨 1건"),
        ("2025타경41795", "5", ["4층 다락 85.86㎡"], ["미등기 · 건축물대장 등재 · 대장상 연면적 미포함"], "계) 등기안됨 1건"),
        ("2025타경1724", "5", ["다용도실 25.8㎡"], [UNC], "계) 등기안됨 1건"),
        ("2025타경1187", "5", ["주택일부 26.2㎡", "창고 8.8㎡"], [UNC, UNC], "계) 등기안됨 2건"),
        ("2025타경1187", "6", ["근린시설 148.7㎡ (입찰외제시외)", "차양 9.3㎡ (입찰외제시외)"], [], "계) 소유권취득 불가 2건"),
        # 342행 — 제시외(미등기)를 ⑤ 미등기로 옮기고 ⑥ 매각 제외에서 뺀 6건
        ("2025타경524", "5", ["차양 18㎡", "창고 10.2㎡", "보일러실 3㎡"], [UNC, UNC, UNC], "계) 등기안됨 3건"),
        ("2025타경52833", "5", ["출입구,다용도실등 65.5㎡", "차양 12㎡", "마루등 12㎡", "차양 3.6㎡"], [UNC, UNC, UNC, UNC], "계) 등기안됨 4건"),
        ("2025타경30576", "5", ["원두막등 24㎡", "차양 12㎡", "보일러실 10㎡", "차양 7㎡", "차양 6㎡", "다용도실 4.5㎡"], [UNC, UNC, UNC, UNC, UNC, UNC], "계) 등기안됨 6건"),
        ("2025타경101970(1)", "5", ["창고 11.6㎡", "보일러실 7.6㎡", "다용도실 6㎡", "화장실 2.7㎡", "소각장 1㎡", "가스보관소 0.6㎡"], [UNC, UNC, UNC, UNC, UNC, UNC], "계) 등기안됨 6건"),
        ("2025타경510016", "5", ["제시외 2-8 계단실 8.36㎡", "제시외 2-7 다용도실 7.2㎡", "제시외 2-2 거실 6.75㎡", "제시외 2-3 다용도실 5.4㎡", "제시외 2-5 침실 5.25㎡", "제시외 2-6 침실 4.95㎡", "제시외 2-4 침실 4.5㎡", "제시외 2-1 현관 3.24㎡"], [INC, INC, INC, INC, INC, INC, INC, INC], "계) 등기안됨 8건"),
        ("2025타경10334", "5", ["2층 창고 98㎡", "가추 70㎡", "창고 32㎡", "2층 창고 17.5㎡", "다용도실 10.5㎡", "창고 9㎡", "포도나무지지대 7.5㎡", "닭장 7.5㎡", "창고 6.25㎡", "다용도실 6.25㎡", "다용도실 6㎡"], [UNC, UNC, UNC, UNC, UNC, UNC, UNC, UNC, UNC, UNC, UNC], "계) 등기안됨 11건"),
        ("2025타경510016", "6", ["조립식창고 2㎡ (입찰외)"], [], "계) 소유권취득 불가 1건"),
        ("2025타경101970(1)", "6", ["주택,창고 33.4㎡ (입찰외제시외)"], [], "계) 소유권취득 불가 1건"),
        # 344행 — 면적상세 원자료 descs «멸실» 3건은 ⑥ 표(매각여부 «멸실»·소유권취득 «취득 불가(없음)»·대책 «멸실등기 정리 여부 확인»)
        ("2025타경10334", "6", ["부속창고 39㎡ (멸실)", "부속창고 36.15㎡ (멸실)", "부속화장실 3.5㎡ (멸실)"], [], "계) 소유권취득 불가 3건"),
    ]
    try:
        _get_page(path)
    except Exception as e:
        return out + [("⑤·⑥", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    mp = None
    try:
        # ① 12 샘플 존재·괄호 2건뿐 (PC 1400)
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(110)
        meta = pg.evaluate("""() => {
            const ids = %s;
            const found = ids.map(id => { const c = CASES.find(x => x.id === id); if (!c) return null;
                let dx = 0, dareas = [];
                (c.areaDetails || []).forEach(function (cat) { ((cat && cat.detailUsages) || []).forEach(function (u) { if (((u && u.descs) || []).some(function (d) { return /멸실/.test(String(d || '')); })) { dx++; const a = Number(u.area); if (!isNaN(a)) dareas.push(a); } }); });
                return {id: c.id, court: c.court, u: (c.unregItems||[]).length, x: (c.exclItems||[]).length, dx: dx, areas: (c.exclItems||[]).map(r => r.area), dareas: dareas, uareas: (c.unregItems||[]).map(r => r.area)}; });
            const paren = CASES.filter(c => /\\(\\d+\\)/.test(c.id)).map(c => c.id);
            return {found, paren, flag: (function(){try{return localStorage.getItem('ra_cart_seed_v3');}catch(e){return null;}})(), saved: batchSavedIds.slice()};
        }""" % json.dumps([s[0] for s in SAMP], ensure_ascii=False))
        for (cid, kind, items, subs, tot_txt), f in zip(SAMP, meta["found"]):
            if not f:
                out.append(("12 샘플", "«%s»가 CASES에 없습니다" % cid))
                continue
            if kind == "5" and f.get("u") not in (0, 1):
                out.append(("12 샘플", "«%s» unregItems가 %s건입니다(0~1건 기대)" % (cid, f.get("u"))))
            if kind == "6" and ((f.get("x") or 0) + (f.get("dx") or 0)) != len(items):
                out.append(("12 샘플", "«%s» ⑥ 물건 수가 %s건입니다(%d건 기대 — 매각 제외 + 면적상세 «멸실»)" % (cid, (f.get("x") or 0) + (f.get("dx") or 0), len(items))))
            if kind == "6":
                aa = [a for a in ((f.get("areas") or []) + (f.get("dareas") or [])) if a is not None]
                if aa != sorted(aa, reverse=True):
                    out.append(("면적 내림차순(자료)", "«%s» exclItems area가 내림차순이 아닙니다: %s" % (cid, aa)))
        want_paren = ["2025타경5912(1)", "2025타경65030(1)", "2025타경101970(1)"]
        if sorted(meta["paren"]) != sorted(want_paren):
            out.append(("괄호 3건뿐", "CASES에서 괄호가 붙은 사건번호가 %s 입니다(원문 [N] 있는 5912(1)·65030(1)·101970(1) 세 건만 기대)" % (meta["paren"],)))
        if meta["flag"] != "1":
            out.append(("장바구니 시드 v3", "새 브라우저에서 ra_cart_seed_v3가 «%s»입니다(«1» 기대)" % meta["flag"]))
        for cid, kind, items, subs, tot_txt in SAMP:
            c = next((f for f in meta["found"] if f and f["id"] == cid), None)
            if not c:
                continue
            u = c["court"] + "|" + cid
            if u not in meta["saved"]:
                out.append(("장바구니 시드 v3", "«%s»가 기본 장바구니(batchSavedIds)에 없습니다" % u))

        # ② 12 사건 ⑤·⑥ 본화면 (PC 1400 · 모바일 390)
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
            if is_mob:
                mp = _BROWSER.new_page(viewport={"width": w, "height": h}, device_scale_factor=2, is_mobile=True, has_touch=True)
                merrs = []
                mp.on("console", lambda m, e=merrs: e.append(m.text) if m.type == "error" else None)
                mp.on("pageerror", lambda ex, e=merrs: e.append("pageerror: " + str(ex)))
                mp.goto(url, wait_until="load")
                mp.wait_for_timeout(110)
                cur = mp
                cur_errs = merrs
            else:
                cur = pg
                cur_errs = errs
            for cid, kind, items, subs, tot_txt in SAMP:
                k = "unreg" if kind == "5" else "noown"
                r = cur.evaluate(_O56_READ_JS, {"cid": cid, "kind": k})
                if r.get("err"):
                    out.append(("%s %s" % (tag, cid), "⑤·⑥ 화면을 읽지 못했습니다(%s %s)" % (r.get("err"), r.get("txt") or "")))
                    continue
                n = len(items)
                say = (tag + " " + cid)
                exp_head = ["물건", "등기여부" if kind == "5" else "매각여부", "소유권취득", "대책"]
                if r.get("headers") != exp_head:
                    out.append((say, "표 머리글이 %s 입니다(%s 기대)" % (r.get("headers"), exp_head)))
                exp_g = "y" if kind == "5" else "v"
                if r.get("g") != exp_g:
                    out.append((say, "⑤·⑥ 항목 색이 «%s»입니다(«%s» 기대)" % (r.get("g"), exp_g)))
                shown = n if n <= 3 else 3
                got_items = [d.get("item") for d in r.get("data") or []]
                if got_items != items[:shown]:
                    out.append((say, "표에 보이는 물건이 %s 입니다(면적 내림차순 %s 기대)" % (got_items, items[:shown])))
                if kind == "5":
                    subs_got = [d.get("sub") for d in r.get("data") or []]
                    if subs_got != subs[:shown]:
                        out.append((say, "물건 칸 작은 글씨가 %s 입니다(%s 기대)" % (subs_got, subs[:shown])))
                if n > 3:
                    if not r.get("etc") or r["etc"].get("text") != "기타 %d건" % (n - 3):
                        out.append((say, "«기타 %d건» 줄이 없거나 다릅니다: %s" % (n - 3, r.get("etc"))))
                    elif r["etc"].get("cells") != 1 or r["etc"].get("colspan") != 4:
                        out.append((say, "«기타» 줄이 왼쪽 한 칸(colspan=4)이 아닙니다: %s" % (r.get("etc"),)))
                else:
                    if r.get("etc"):
                        out.append((say, "%d건 표에 «기타» 줄이 있으면 안 됩니다" % n))
                tot = r.get("tot") or {}
                if tot.get("text") != tot_txt:
                    out.append((say, "«계» 줄 글씨가 «%s»입니다(«%s» 기대)" % (tot.get("text"), tot_txt)))
                if tot.get("cells") != 1 or tot.get("colspan") != 4 or tot.get("align") != "left":
                    out.append((say, "«계» 줄이 왼쪽 한 칸이 아닙니다(칸 %s·colspan %s·정렬 %s)" % (tot.get("cells"), tot.get("colspan"), tot.get("align"))))
                mtc = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", tot.get("ncol") or "")
                if not mtc or not (int(mtc.group(1)) > 140 and int(mtc.group(2)) < 80 and int(mtc.group(3)) < 80) or int(tot.get("nfw") or 400) < 700:
                    out.append((say, "«계» 줄 글씨가 빨간 굵은 글씨가 아닙니다(색 %s·굵기 %s)" % (tot.get("ncol"), tot.get("nfw"))))
                if r.get("sumN"):
                    out.append((say, "표 아래 중복 요약 문구 줄이 %s개 남아 있습니다: «%s»" % (r.get("sumN"), r.get("sum"))))
                old_phrase = ("등기 안 됨 %d건" % n) if kind == "5" else ("매각 제외 %d건" % n)
                if old_phrase in (r.get("bodyText") or ""):
                    out.append((say, "표 아래 중복 요약 문구 «%s»가 화면에 남아 있습니다" % old_phrase))
                if not r.get("btnNext"):
                    out.append((say, "버튼 줄이 «계» 줄 바로 밑(표 바로 다음)이 아닙니다"))
                gap = r.get("gap")
                if gap is None or gap < 0 or gap > 16:
                    out.append((say, "«계» 줄과 버튼 줄 사이 간격이 %s px 입니다(«계» 줄 바로 밑 0~16px 기대)" % gap))
                # 버튼 — 1~3건은 원본문서만, 4건 이상은 한 줄 원본문서(왼) + 전체보기(오)
                bt = r.get("btns") or []
                if n <= 3:
                    if len(bt) != 1 or bt[0].get("t") != "원본문서 확인하기":
                        out.append((say, "1~3건은 «원본문서 확인하기»만 있어야 하는데 %s 입니다" % ([b.get("t") for b in bt],)))
                else:
                    exp = ["원본문서 확인하기", "전체 보기 (%d건)" % n]
                    if [b.get("t") for b in bt] != exp:
                        out.append((say, "버튼이 %s 입니다(%s 기대)" % ([b.get("t") for b in bt], exp)))
                    else:
                        if not (bt[0]["r"] <= bt[1]["l"] + 1 and abs(bt[0]["tp"] - bt[1]["tp"]) <= 1.5):
                            out.append((say, "«원본문서 확인하기»와 «전체 보기»가 한 줄에서 왼쪽·오른쪽 순서가 아닙니다: %s / %s" % (bt[0], bt[1])))
                # 글씨·색·줄
                if r.get("thBg") != "rgb(220, 230, 247)":
                    out.append((say, "표 머리글 배경이 옅은 파랑이 아닙니다(%s)" % r.get("thBg")))
                if r.get("thAlign") != "center":
                    out.append((say, "머리글이 가운데 정렬이 아닙니다(%s)" % r.get("thAlign")))
                if r.get("tdBorder") != "0px,0px":
                    out.append((say, "표 칸에 세로줄이 있습니다(%s)" % r.get("tdBorder")))
                for d in r.get("data") or []:
                    cs = d.get("cells") or []
                    if len(cs) != 4 or cs[0].get("al") != "left" or any(x.get("al") != "center" for x in cs[1:]):
                        out.append((say, "칸 정렬이 머리글·가운데 규칙과 다릅니다: %s" % (cs,)))
                        break
                reds = r.get("reds") or []
                if kind == "5" and cid == "2025타경41795":
                    if not any(x.get("t") == "가능" for x in reds):
                        out.append((say, "«가능»이 빨간 굵은 글씨가 아닙니다: %s" % reds))
                elif kind == "6":
                    if len(reds) != shown or any("불가" not in x.get("t") for x in reds):
                        out.append((say, "«불가» 칸이 줄 수(%d)만큼 빨간 글씨가 아닙니다: %s" % (shown, reds)))
                for x in reds:
                    mcol = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", x.get("col") or "")
                    if not mcol or not (int(mcol.group(1)) > 140 and int(mcol.group(2)) < 80 and int(mcol.group(3)) < 80) or int(x.get("fw") or 400) < 700:
                        out.append((say, "«%s»이 빨간 굵은 글씨가 아닙니다(색 %s·굵기 %s)" % (x.get("t"), x.get("col"), x.get("fw"))))
                        break
                # 합계 글씨 0
                bt_txt = r.get("bodyText") or ""
                for badtok in ("합계", "NaN", "undefined", "null원"):
                    if badtok in bt_txt:
                        out.append((say, "⑤·⑥ 화면에 «%s» 글씨가 있습니다" % badtok))
                # 넘침·겹침·잘림
                if r.get("docSW", 0) - r.get("docCW", 0) > 1:
                    out.append((say, "[%s] 가로로 넘칩니다(문서 %spx 초과)" % (tag, r.get("docSW", 0) - r.get("docCW", 0))))
                if r.get("clipN"):
                    out.append((say, "[%s] 잘린 글씨 %d곳: %s" % (tag, r.get("clipN"), " / ".join(r.get("clip") or []))))
                if r.get("outsideN"):
                    out.append((say, "[%s] 화면 밖으로 나간 곳 %d곳: %s" % (tag, r.get("outsideN"), " / ".join(r.get("outside") or []))))
                if r.get("overlap"):
                    out.append((say, "[%s] 표·요약·버튼이 겹칩니다(%d곳)" % (tag, r.get("overlap"))))
                # 4건 이상 팝업
                if n >= 4:
                    mm = cur.evaluate(_O56_MODAL_JS, {"cid": cid, "kind": k})
                    if mm.get("err"):
                        out.append((say + " 팝업", "«전체 보기» 팝업을 열지 못했습니다(%s)" % mm.get("err")))
                    else:
                        wt = ("⑤ 등기 안 됨 — 전체 %d건" % n) if kind == "5" else ("⑥ 매각 제외 — 전체 %d건" % n)
                        if mm.get("title") != wt:
                            out.append((say + " 팝업", "팝업 제목이 «%s»입니다(«%s» 기대)" % (mm.get("title"), wt)))
                        if cid not in (mm.get("meta") or ""):
                            out.append((say + " 팝업", "팝업 사건 정보에 사건번호가 없습니다: %s" % mm.get("meta")))
                        full = [d.get("item") for d in mm.get("data") or []]
                        if full != items:
                            out.append((say + " 팝업", "팝업 전체 목록 순서가 다릅니다: %s" % full))
                        if mm.get("etc"):
                            out.append((say + " 팝업", "팝업 전체 목록에 «기타» 줄이 남아 있습니다"))
                        mt = mm.get("tot") or {}
                        if mt.get("text") != tot_txt or mt.get("cells") != 1 or mt.get("colspan") != 4:
                            out.append((say + " 팝업", "팝업 «계» 줄이 한 칸이 아니거나 글씨가 다릅니다: %s" % mt))
                        mtc2 = re.match(r"rgb\((\d+),\s*(\d+),\s*(\d+)\)", mt.get("ncol") or "")
                        if not mtc2 or not (int(mtc2.group(1)) > 140 and int(mtc2.group(2)) < 80 and int(mtc2.group(3)) < 80) or int(mt.get("nfw") or 400) < 700:
                            out.append((say + " 팝업", "팝업 «계» 줄 글씨가 빨간 굵은 글씨가 아닙니다(색 %s·굵기 %s)" % (mt.get("ncol"), mt.get("nfw"))))
                        if mm.get("sumN"):
                            out.append((say + " 팝업", "팝업에 표 아래 중복 요약 줄이 %s개 남아 있습니다" % mm.get("sumN")))
                        if mm.get("pdf") != "인쇄 PDF":
                            out.append((say + " 팝업", "팝업 왼쪽 아래 «인쇄 PDF» 버튼이 없습니다(«%s»)" % mm.get("pdf")))
                        if not mm.get("pdfLeft"):
                            out.append((say + " 팝업", "«인쇄 PDF» 버튼이 왼쪽 아래(닫기 왼쪽)가 아닙니다"))
                        if not mm.get("footBelow"):
                            out.append((say + " 팝업", "팝업 버튼 줄이 표 아래가 아닙니다"))
                        if mm.get("boxSW", 0) - mm.get("boxCW", 0) > 1 or mm.get("docSW", 0) - mm.get("docCW", 0) > 1:
                            out.append((say + " 팝업", "[%s] 팝업이 가로로 넘칩니다" % tag))
                        if mm.get("clipN") or mm.get("outsideN"):
                            out.append((say + " 팝업", "[%s] 팝업 글씨 잘림·넘침 %d/%d: %s %s" % (tag, mm.get("clipN", 0), mm.get("outsideN", 0), mm.get("clip"), mm.get("outside"))))
                        if mm.get("rowOverlap"):
                            out.append((say + " 팝업", "[%s] 팝업 표 줄이 겹칩니다(%d)" % (tag, mm.get("rowOverlap"))))
                        for badtok in ("합계", "NaN", "undefined"):
                            if badtok in (mm.get("bodyText") or ""):
                                out.append((say + " 팝업", "팝업에 «%s» 글씨가 있습니다" % badtok))
                        # 인쇄 미리보기(PC 52833 한 번)
                        if tag == "PC 1400" and cid == "2025타경52833":
                            cur.emulate_media(media="print")
                            pr = cur.evaluate("""() => {
                                const vis = e => { if (!e) return false; const s = getComputedStyle(e), r = e.getBoundingClientRect(); return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 0 && r.height > 0; };
                                const m = document.getElementById('uc52-modal'), box = document.getElementById('uc52-mbox');
                                const app = Array.from(document.body.children).filter(e => e.id !== 'uc52-modal');
                                return {visModal: vis(m), visTable: vis(box.querySelector('.uc52-t')), appVis: app.filter(vis).length,
                                  pdfVis: vis(box.querySelector('.uc52-pdfbtn')), closeVis: vis(box.querySelector('.uc52-mbtn')), xVis: vis(box.querySelector('.uc52-mclose')),
                                  pos: getComputedStyle(m).position, boxW: Math.round(box.getBoundingClientRect().width), vw: window.innerWidth};
                            }""")
                            cur.emulate_media(media="screen")
                            if not pr.get("visModal") or not pr.get("visTable"):
                                out.append((say + " 인쇄", "인쇄 화면에서 팝업 내용이 보이지 않습니다: %s" % pr))
                            if pr.get("appVis", 0) != 0:
                                out.append((say + " 인쇄", "인쇄 화면에 팝업 밖 화면 %d개가 그대로 보입니다" % pr.get("appVis", 0)))
                            if pr.get("pdfVis") or pr.get("closeVis") or pr.get("xVis"):
                                out.append((say + " 인쇄", "인쇄 화면에 버튼(인쇄 PDF·닫기·✕)이 찍힙니다: %s" % pr))
                            if pr.get("pos") != "static":
                                out.append((say + " 인쇄", "인쇄 화면 팝업 위치가 static이 아닙니다(%s)" % pr.get("pos")))
                        # 닫기
                        cur.evaluate("() => { try { document.querySelector('#uc52-modal .uc52-mclose').click(); } catch (e) { } }")
                        cur.wait_for_timeout(30)
                        closed = cur.evaluate("() => { const m = document.getElementById('uc52-modal'); return !m || (!m.classList.contains('open') && getComputedStyle(m).display === 'none' && !document.body.classList.contains('uc52-print')); }")
                        if not closed:
                            out.append((say + " 팝업", "«✕»를 눌러도 팝업이 닫히지 않습니다"))
                # 원본문서 확인하기 안내(PC 514170 한 번)
                if tag == "PC 1400" and cid == "2025타경514170":
                    cur.evaluate("() => { const b = document.querySelector('#v16-item-unreg .uc52-docbtn'); if (b) b.click(); }")
                    cur.wait_for_timeout(30)
                    nt = cur.evaluate("() => document.body.innerText || ''")
                    if "준비 중" not in nt:
                        out.append((say, "«원본문서 확인하기»를 눌렀을 때 «준비 중» 안내가 보이지 않습니다"))
                    cur.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(m => { m.style.display = 'none'; }); document.querySelectorAll('.modal.show,.modal.open').forEach(m => m.classList.remove('show','open')); }")
            if cur_errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(cur_errs), str(cur_errs[0])[:80])))
            if is_mob:
                mp.close()
                mp = None

        # ③ 배지 — 마이페이지 장바구니 + 1페이지 검색 목록 (PC 1400)
        pg.evaluate("() => { if (typeof quickLogin === 'function' && !state.user) quickLogin('b2b'); }")
        pg.wait_for_timeout(30)
        pg.evaluate("() => { if (typeof openMyPage === 'function') openMyPage(); }")
        pg.wait_for_timeout(80)
        my = pg.evaluate("""() => Array.from(document.querySelectorAll('#v4-list-b2b .v4-caserow')).map(r => {
            const cb = r.querySelector('input.cbx'); const b = r.querySelector('.uc52-badge');
            const tb = r.querySelector('.tencnt-badge');
            const cs = b ? getComputedStyle(b) : null, ts = tb ? getComputedStyle(tb) : null;
            return {uid: cb ? (cb.getAttribute('data-uid') || '') : '', uc: Array.from(r.querySelectorAll('.uc52-badge')).map(x => String(x.textContent || '').replace(/\\s+/g, ' ').trim()),
                    pill: cs ? {br: cs.borderRadius, bg: cs.backgroundColor, fw: cs.fontWeight, pad: cs.paddingTop + ' ' + cs.paddingLeft, disp: cs.display} : null,
                    tenPill: ts ? {br: ts.borderRadius, bg: ts.backgroundColor, fw: ts.fontWeight, pad: ts.paddingTop + ' ' + ts.paddingLeft, disp: ts.display} : null};
        })""")
        mymap = {r["uid"]: r for r in my}
        meta2 = pg.evaluate("() => { const m = {}; %s.forEach(id => { const c = CASES.find(x => x.id === id); if (c) m[id] = c.court; }); return m; }" %
                            json.dumps([s[0] for s in SAMP], ensure_ascii=False))
        fmeta = {f["id"]: f for f in (meta.get("found") or []) if f}
        for cid, kind, items, subs, tot_txt in SAMP:
            u = meta2.get(cid, "") + "|" + cid
            r = mymap.get(u)
            if not r:
                out.append(("마이페이지 장바구니", "«%s» 행이 없습니다" % u))
                continue
            ff0 = fmeta.get(cid) or {}
            wantL = []
            if ff0.get("u"): wantL.append("미등기 %d건" % ff0["u"])
            if ff0.get("x"): wantL.append("매각 제외 %d건" % ff0["x"])
            if r.get("uc") != wantL:
                out.append(("마이페이지 배지", "«%s» 배지가 %s 입니다(%s 기대)" % (cid, r.get("uc"), wantL)))
            if r.get("pill") and r.get("tenPill"):
                if r["pill"]["br"] != r["tenPill"]["br"] or r["pill"]["bg"] != r["tenPill"]["bg"] or r["pill"]["fw"] != r["tenPill"]["fw"] or r["pill"]["disp"] != r["tenPill"]["disp"]:
                    out.append(("배지 모양", "«%s» 새 배지 모양이 임차인 배지와 다릅니다: %s / %s" % (cid, r.get("pill"), r.get("tenPill"))))
        for old, want in (("제주지방법원|2025타경1970", []), ("창원지방법원 통영지원|2025타경22180", ["매각 제외 1건"])):
            r = mymap.get(old)
            if not r:
                out.append(("마이페이지 배지", "기존 «%s» 행이 없습니다" % old))
            elif r.get("uc") != want:
                out.append(("마이페이지 배지", "기존 «%s» 배지가 %s 입니다(%s 기대)" % (old, r.get("uc"), want)))
        # 검색 목록
        for cid, kind, items, subs, tot_txt in SAMP:
            sr = pg.evaluate("""(cid) => { const el = document.getElementById('s-query'); if (el) el.value = cid; if (typeof renderSearchList === 'function') renderSearchList(); const r = document.querySelector('#sr-list .sr-row'); if (!r) return null; return {uid: r.getAttribute('data-uid'), uc: Array.from(r.querySelectorAll('.uc52-badge')).map(x => String(x.textContent || '').replace(/\\s+/g, ' ').trim()), inL1: !!r.querySelector('.sr-l1 .uc52-badge'), ten: !!r.querySelector('.tencnt-badge')}; }""", cid)
            pg.evaluate("() => { if (typeof closeModal === 'function') closeModal('modal-search-results'); }")
            ff1 = fmeta.get(cid) or {}
            wantL = []
            if ff1.get("u"): wantL.append("미등기 %d건" % ff1["u"])
            if ff1.get("x"): wantL.append("매각 제외 %d건" % ff1["x"])
            if not sr:
                out.append(("검색 목록 배지", "«%s» 검색 결과 줄이 없습니다" % cid))
            elif sr.get("uc") != wantL:
                out.append(("검색 목록 배지", "«%s» 사건번호 옆 배지가 %s 입니다(%s 기대)" % (cid, sr.get("uc"), wantL)))
            elif (wantL and not sr.get("inL1")) or not sr.get("ten"):
                out.append(("검색 목록 배지", "«%s» 배지가 사건번호 옆 임차인 배지 자리에 없습니다" % cid))

        # ④ 장바구니 시드 v3 — 기존 장바구니 합류 & v2만 지웠을 때 12건이 다시 안 붙음
        pg.evaluate("""() => { try {
            localStorage.setItem('ra_cart_cases', JSON.stringify(['수원지방법원|2025타경54777', '제주지방법원|2025타경1970', '인천지방법원|2025타경1422']));
            localStorage.removeItem('ra_cart_seed_v2'); localStorage.removeItem('ra_cart_seed_v3');
        } catch (e) { } }""")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(110)
        mig = pg.evaluate("""() => ({ids: batchSavedIds.slice(), v2: (function(){try{return localStorage.getItem('ra_cart_seed_v2');}catch(e){return null;}})(), v3: (function(){try{return localStorage.getItem('ra_cart_seed_v3');}catch(e){return null;}})()})""")
        for cid, kind, items, subs, tot_txt in SAMP:
            u = meta2.get(cid, "") + "|" + cid
            if u not in (mig.get("ids") or []):
                out.append(("기존 장바구니 합류", "«%s»가 기존 localStorage 장바구니에 합류되지 않았습니다" % u))
        if mig.get("v3") != "1" or mig.get("v2") != "1":
            out.append(("기존 장바구니 합류", "시드 플래그가 v2=«%s» v3=«%s» 입니다" % (mig.get("v2"), mig.get("v3"))))
        if len(mig.get("ids") or []) != 22:
            out.append(("기존 장바구니 합류", "기존 3건 + 예시 7건 + 새 12건 = 22건이어야 하는데 %d건입니다" % len(mig.get("ids") or [])))
        pg.evaluate("""() => { try {
            localStorage.setItem('ra_cart_cases', JSON.stringify(['수원지방법원|2025타경54777', '제주지방법원|2025타경1970', '인천지방법원|2025타경1422']));
            localStorage.removeItem('ra_cart_seed_v2');
        } catch (e) { } }""")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(110)
        mig2 = pg.evaluate("""() => ({ids: batchSavedIds.slice(), v2: (function(){try{return localStorage.getItem('ra_cart_seed_v2');}catch(e){return null;}})(), v3: (function(){try{return localStorage.getItem('ra_cart_seed_v3');}catch(e){return null;}})()})""")
        if len(mig2.get("ids") or []) != 10:
            out.append(("시드 v3 재가입 방지", "v3 플래그가 이미 있는데 v2만 지웠을 때 10건이어야 하는데 %d건입니다" % len(mig2.get("ids") or [])))
        for cid, kind, items, subs, tot_txt in SAMP:
            u = meta2.get(cid, "") + "|" + cid
            if u in (mig2.get("ids") or []):
                out.append(("시드 v3 재가입 방지", "v3 플래그가 이미 있는데 «%s»가 다시 붙었습니다" % u))
        if mig2.get("v2") != "1" or mig2.get("v3") != "1":
            out.append(("시드 v3 재가입 방지", "플래그가 v2=«%s» v3=«%s» 입니다" % (mig2.get("v2"), mig2.get("v3"))))

        _note(ctx, "⑤·⑥ 새 양식: 12 샘플(괄호 3건뿐 — 원문 [1] 복원 65030(1) 포함) · PC 1400·모바일 390 — 표 머리글·«계) 등기안됨 N건»/«계) 소유권취득 불가 N건» 한 칸 빨간 굵은 글씨·표 아래 중복 요약 줄 0·버튼 줄 «계» 줄 바로 밑(원본문서 왼쪽·전체 보기 오른쪽 한 줄·간격 0~16px)·«기타»·면적 내림차순·«가능/불가» 빨간 굵은 글씨·«합계» 0·넘침/겹침/오류 0 · 팝업 4·6·7·9·11건(«계» 빨간 굵은 글씨·인쇄 PDF 왼쪽 아래·팝업만 인쇄·닫기) · 마이페이지/검색 «미등기 N건»·«매각 제외 N건» 배지 · 시드 v3 자동 합류(22건)·v2만 지웠을 때 재가입 없음(10건) 통과")
    except Exception as e:
        out.append(("⑤·⑥", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out


def load_registry(path):
    """등기부 열람 화면(registry-sample.html) 읽기"""
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const workBtn = document.getElementById('pv-work-btn');
        const memoBtn = document.getElementById('pv-memo-btn');
        return {
            owner: document.getElementById('card-owner')?.innerText || '',
            auction: document.getElementById('card-auction')?.innerText || '',
            verdict: document.getElementById('card-verdict')?.innerText || '',
            rowCount: document.querySelectorAll('#tbody > *, #tbl tbody > *').length,
            workVis: workBtn ? (workBtn.offsetParent !== null) : false,
            memoVis: memoBtn ? (memoBtn.offsetParent !== null) : false,
            body: document.body.innerText || ''
        };
    }""")
    return {"groups": {"전체": [1] * max(info["rowCount"], 1)}, "info": info, "path": path}


def reg_hasCards(ctx):
    info = ctx["info"]
    missing = []
    if len(info["owner"].strip()) < 10:
        missing.append("소유권 현황")
    if len(info["auction"].strip()) < 10:
        missing.append("경매신청/기준권리")
    if len(info["verdict"].strip()) < 10:
        missing.append("등기 권리 판정")
    if missing:
        return [("전체", "필수 요약 카드 누락: %s" % ", ".join(missing))]
    return []


def reg_hasRows(ctx):
    info = ctx["info"]
    if info["rowCount"] < 1:
        return [("전체", "등기 권리 표(#tbody) 행이 0건임")]
    if "갑구" not in info["body"] or "을구" not in info["body"]:
        return [("전체", "갑구/을구 등기 구분이 화면에 없음")]
    return []


def reg_verdictMatch(ctx):
    info = ctx["info"]
    v = info["verdict"]
    if "인수" not in v or "소멸" not in v:
        return [("전체", "등기 판정 카드에 인수/소멸 요약이 없음")]
    for tok in ("null", "NaN", "undefined"):
        if tok in info["body"]:
            return [("전체", "화면에 깨진 값(%s) 노출" % tok)]
    return []


def reg_hideAdmin(ctx):
    if ctx["info"]["workVis"] or ctx["info"]["memoVis"]:
        return [("전체", "손님 화면에서 관리자 단추(작업중/메모장)가 노출됨")]
    return []


def load_report4p(path):
    """4페이지 리포트(4p-sample.html) 읽기"""
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const sheet = document.getElementById('sheet');
        const workBtn = document.getElementById('pv-work-btn');
        const memoBtn = document.getElementById('pv-memo-btn');
        return {
            hasSheet: !!sheet,
            hasMast: !!document.querySelector('#sheet .mast'),
            hasTitle: !!document.querySelector('#sheet .titleblock'),
            hasBasic: !!document.querySelector('#sheet .basic'),
            secCount: document.querySelectorAll('#sheet .sec, #sheet .duo').length,
            hasAttach: !!document.querySelector('#sheet .attach'),
            hasFoot: !!document.querySelector('#sheet .foot'),
            workVis: workBtn ? (workBtn.offsetParent !== null) : false,
            memoVis: memoBtn ? (memoBtn.offsetParent !== null) : false,
            body: document.body.innerText || ''
        };
    }""")
    return {"groups": {"전체": [1] * max(info["secCount"], 1)}, "info": info, "path": path}


def r4p_sections(ctx):
    info = ctx["info"]
    if not info["hasSheet"]:
        return [("전체", "리포트 본문(#sheet)이 없음")]
    miss = []
    if not info["hasMast"] or not info["hasTitle"]:
        miss.append("표지/발행정보")
    if not info["hasBasic"]:
        miss.append("물건 기본 정보")
    if info["secCount"] < 4:
        miss.append("분석 본문(현재 %d구역)" % info["secCount"])
    if not info["hasAttach"]:
        miss.append("붙임 목록")
    if not info["hasFoot"]:
        miss.append("면책 조항")
    if miss:
        return [("전체", "리포트 필수 구역 누락: %s" % ", ".join(miss))]
    return []


def r4p_keyValues(ctx):
    txt = ctx["info"]["body"]
    miss = [k for k in ("최저매각가", "타경", "법원", "원") if k not in txt]
    if miss:
        return [("전체", "리포트 핵심 항목 누락: %s" % ", ".join(miss))]
    return []


def r4p_noBrokenText(ctx):
    txt = ctx["info"]["body"]
    for tok in ("null", "NaN", "undefined"):
        if tok in txt:
            return [("전체", "리포트에 깨진 값(%s) 노출" % tok)]
    return []


def r4p_hideAdmin(ctx):
    if ctx["info"]["workVis"] or ctx["info"]["memoVis"]:
        return [("전체", "손님 화면에서 관리자 단추(작업중/메모장)가 노출됨")]
    return []


def load_word(path):
    """낙찰목록 워드(.docx) 23줄 세로형 읽기"""
    import docx
    doc = docx.Document(path)
    lines = [p.text.strip() for p in doc.paragraphs]
    blocks, cur = [], []
    summary_count = None
    for ln in lines:
        if ln.startswith("---"):
            if cur:
                blocks.append(cur)
                cur = []
        else:
            m = re.match(r"^총\s*(\d+)\s*건$", ln)
            if m and not cur:
                summary_count = int(m.group(1))
            elif ln or cur:
                cur.append(ln)
    if cur:
        blocks.append(cur)
    return {"groups": {"전체": blocks}, "blocks": blocks, "summary_count": summary_count, "lines": lines, "path": path}


def word_hasRecords(ctx):
    if not ctx["blocks"]:
        return [("전체", "낙찰목록 워드에 사건 블록이 0건임")]
    sc = ctx.get("summary_count")
    if sc is not None and sc != len(ctx["blocks"]):
        return [("전체", "문서 끝 총 건수(%d건)와 실제 사건 블록(%d건) 불일치" % (sc, len(ctx["blocks"])))]
    return []


def word_blockFormat(ctx):
    bad_len, bad_label = [], []
    for idx, blk in enumerate(ctx["blocks"], 1):
        if len(blk) < 18:
            bad_len.append("#%d(%d줄)" % (idx, len(blk)))
        joined = "\n".join(blk)
        for lbl in ("경매사건번호:", "매각대상물건:", "최초매각금액:", "낙찰금액:"):
            if lbl not in joined:
                bad_label.append("#%d(%s)" % (idx, lbl))
                break
    out = []
    if bad_len:
        out.append(("전체", "23줄 세로형 규격 미달 %d건: %s" % (len(bad_len), ", ".join(bad_len[:5]))))
    if bad_label:
        out.append(("전체", "필수 항목 라벨 누락 %d건: %s" % (len(bad_label), ", ".join(bad_label[:5]))))
    return out


def word_amountsAndBroken(ctx):
    bad_amt, bad_tok = [], []
    for idx, blk in enumerate(ctx["blocks"], 1):
        joined = "\n".join(blk)
        for tok in ("null", "undefined", "NaN"):
            if tok in joined:
                bad_tok.append("#%d(%s)" % (idx, tok))
                break
        m_min = re.search(r"최초매각금액:\s*([^\n]+)", joined)
        m_bid = re.search(r"낙찰금액:\s*([^\n]+)", joined)
        if not m_min or "원" not in m_min.group(1) or m_min.group(1).strip().startswith("0원"):
            bad_amt.append("#%d(최초매각가)" % idx)
        elif not m_bid or "원" not in m_bid.group(1) or m_bid.group(1).strip().startswith("0원"):
            bad_amt.append("#%d(낙찰금액)" % idx)
    out = []
    if bad_amt:
        out.append(("전체", "금액 누락·0원 %d건: %s" % (len(bad_amt), ", ".join(bad_amt[:5]))))
    if bad_tok:
        out.append(("전체", "깨진 값(null·NaN·undefined) %d건: %s" % (len(bad_tok), ", ".join(bad_tok[:5]))))
    return out


def word_zipValid(ctx):
    bad = []
    for idx, blk in enumerate(ctx["blocks"], 1):
        # 23줄 규격에서 우편번호(5자리)가 블록 내 1개 이상 있는지 확인
        if not any(ZIP_RE.match(x.strip()) for x in blk):
            bad.append("#%d" % idx)
    if bad and len(bad) == len(ctx["blocks"]):
        return [("전체", "모든 블록(%d건)에 5자리 우편번호가 없음" % len(bad))]
    return []


_WORD_CASE_LABEL = re.compile(
    r"^경매사건번호:\s*(?:(.*?)\s+)?(\d{4})\s*타경\s*(\d+)\s*(?:\((\d+)\)|\[([^\]]*)\])?\s*(?:\(\s*([^\s()]+계)\s*\))?\s*$")
_WORD_CASE_PLAIN = re.compile(
    r"^(?:(.*?)\s+)?(\d{4})\s*타경\s*(\d+)\s*(?:\((\d+)\)|\[([^\]]*)\])?\s*(?:\(\s*([^\s()]+계)\s*\))?\s*$")


def word_itemNoRule(ctx):
    """[5] 물건번호 (N) 규칙 (2026-12-21) — 낙찰목록 워드(.docx).

    IF (사건번호에 대괄호 [N]이 남아 있음 / 원문 caseNoString 에 [N]이 있는데 (N)을 안 붙임 /
        원문에 [N]이 없는데 (N)을 붙임 / 같은 사건의 두 줄 표기가 서로 다름) → 차단.
    원문에 [N]이 있으면 물건 1건이어도 (N)을 붙이고, 없으면 괄호를 붙이지 않는다.
    원문 대조 기준: dump JSON 의 top.caseInfo.caseNoString ([N] 유무).
      · 「경매사건번호: 법원계 연도 타경 번호」(법원계가 붙은 문서) → 법원계까지 맞춰 대조
      · 2026-11-20·11-23 문서(그날 원자료 t20/t23) → 연도·번호·물건번호로 대조
      · 그 밖의 옛 문서(법원계 표기 없음) → 연도·번호가 원문에서 한 법원뿐인 것만 대조
      · 대조할 원문이 없는 사건은 «미대조»로 센다.
    """
    out = []
    lines = ctx.get("lines") or []
    # 1) 사건번호 대괄호 [N] 금지 — [물건 1] 같은 다른 대괄호는 잡지 않는다
    br_hits = []
    for ln in lines:
        for m in re.finditer(r"타경\s*\d+\s*\[[^\]]*\]", ln):
            br_hits.append(m.group(0).strip())
    _truth, _tcase, tcs, t20, t23 = _itemno_truth()
    tcs_idx, yn_idx = {}, {}
    for (cs, yr, n, mul), br in tcs.items():
        tcs_idx.setdefault((cs, yr, n), {})[mul] = br
    for (cs, yr, n), d in tcs_idx.items():
        yn_idx.setdefault((yr, n), {})[cs] = d
    t20_idx, t23_idx = {}, {}
    for (yr, n, mul), br in t20.items():
        t20_idx.setdefault((yr, n), {})[mul] = br
    for (yr, n, mul), br in t23.items():
        t23_idx.setdefault((yr, n), {})[mul] = br
    mdate = re.search(r"_(\d{8})_", os.path.basename(ctx.get("path") or ""))
    doc_date = mdate.group(1) if mdate else ""
    date_truth = t23_idx if doc_date == "20261123" else (t20_idx if doc_date == "20261120" else None)

    missing, fake, mism = [], [], []
    checked, unknown = set(), set()
    shown_cases = set()
    shown_occ = occ = 0
    for blk in (ctx.get("blocks") or []):
        occs = []
        for ln in blk:
            s = ln.strip()
            is_label = s.startswith("경매사건번호:")
            m = (_WORD_CASE_LABEL if is_label else _WORD_CASE_PLAIN).match(s)
            if not m:
                continue
            court = (m.group(1) or m.group(6) or "").strip()
            occs.append((court, m.group(2), int(m.group(3)), m.group(4), m.group(5)))
        if not occs:
            continue
        blk_court = next((o[0] for o in occs if o[0]), "")
        # 같은 사건의 두 줄(경매사건번호 줄·단독 줄) 표기가 서로 같은지 — «경매사건번호:» 줄이 있는 블록만
        if any(ln.strip().startswith("경매사건번호:") for ln in blk):
            by_case = {}
            for court, yr, num, pnum, bnum in occs:
                if bnum is None:
                    by_case.setdefault((yr, num), set()).add(int(pnum) if pnum else None)
            for k, vals in by_case.items():
                if len(vals) > 1:
                    mism.append("%s타경%s" % k)
        for court, yr, num, pnum, bnum in occs:
            occ += 1
            shown = int(pnum) if pnum else None
            if shown is not None:
                shown_occ += 1
                shown_cases.add((yr, num, shown))
            court = court or blk_court
            d = None
            if court and (court, yr, num) in tcs_idx:
                d = tcs_idx[(court, yr, num)]
            elif not court and date_truth is not None and (yr, num) in date_truth:
                d = date_truth[(yr, num)]
            elif not court and doc_date >= "20261124":
                # 덤프가 있는 11-24 이후 문서만 — 그 전(11-18·11-19)은 원문 덤프가 없어 미대조로 둔다
                yn = yn_idx.get((yr, num))
                if yn and len(yn) == 1:
                    d = next(iter(yn.values()))
            if d is None:
                unknown.add((yr, num))
                continue
            checked.add((yr, num))
            if shown is None:
                if any(d.values()) and (yr, num, None) not in missing:
                    missing.append((yr, num, None))
            elif shown in d:
                if not d[shown] and (yr, num, shown) not in fake:
                    fake.append((yr, num, shown))
            # shown 이 원문 대조표에 없는 물건이면 거짓이라 단정하지 않고 넘긴다(부분 덤프)
    if br_hits:
        out.append(("전체", "사건번호 대괄호 [N] 표기 %d곳 — 원문 [N]은 (N)으로 적어야 함: %s"
                    % (len(br_hits), ", ".join(br_hits[:5]))))
    if missing:
        out.append(("전체", "물건번호 (N) 괄호 누락 %d건 — 원문에 [N]이 있는데 (N)을 안 붙임: %s"
                    % (len(missing), ", ".join("%s타경%s" % (y, n) for y, n, _ in missing[:5]))))
    if fake:
        out.append(("전체", "거짓 괄호 %d건 — 원문에 [N]이 없는데 (N)을 붙임: %s"
                    % (len(fake), ", ".join("%s타경%s(%s)" % (y, n, i) for y, n, i in fake[:5]))))
    if mism:
        out.append(("전체", "같은 사건의 두 줄 사건번호 표기가 서로 다름 %d건: %s"
                    % (len(mism), ", ".join(mism[:5]))))
    if out:
        return out
    _note(ctx, "물건번호 규칙 — 사건번호 줄 %d곳(고유 사건 %d건) · 대괄호 [N] 0곳 · (N) 표기 %d줄(고유 %d건) · 원문 대조 %d건(누락 0·거짓 0) · 미대조 %d건"
          % (occ, len({(y, n) for y, n, _ in shown_cases} | checked | unknown), shown_occ,
             len(shown_cases), len(checked), len(unknown - checked)))
    return []


def load_objection(path):
    """이의신청서·공탁서(.hwp/.hwpx) 읽기 (rhwp export-text)"""
    import subprocess
    res = subprocess.run(
        ["rhwp", "export-text", path, "--json"],
        capture_output=True, text=True, timeout=60
    )
    if res.returncode != 0:
        return {"groups": {"전체": []}, "ok": False, "err": res.stderr or res.stdout, "text": "", "pages": 0, "path": path}
    try:
        data = json.loads(res.stdout)
    except Exception as e:
        return {"groups": {"전체": []}, "ok": False, "err": str(e), "text": "", "pages": 0, "path": path}
    pages = data.get("pages") or []
    txt = "\n".join(p.get("text") or "" for p in pages)
    return {"groups": {"전체": pages}, "ok": True, "err": "", "text": txt, "pages": len(pages), "path": path}


def obj_readable(ctx):
    if not ctx["ok"]:
        return [("전체", "문서 열기 실패(rhwp): %s" % ctx["err"][:120])]
    if ctx["pages"] < 1 or len(ctx["text"].strip()) < 100:
        return [("전체", "문서 본문이 비어 있거나 너무 짧음(%d쪽, %d자)" % (ctx["pages"], len(ctx["text"].strip())))]
    return []


def obj_docFormat(ctx):
    if not ctx["ok"]:
        return []
    txt = re.sub(r"\s+", "", ctx["text"])
    head = txt[:150]
    if "매각불허가신청서" in head:
        miss = [k for k in ("신청취지", "신청이유") if k not in txt]
        if miss:
            return [("전체", "1차 이의신청서 필수 구역 누락: %s" % ", ".join(miss))]
    elif "즉시항고장" in head:
        miss = [k for k in ("항고취지", "항고이유") if k not in txt and "신청취지" not in txt]
        if miss:
            return [("전체", "2차 즉시항고장 필수 구역 누락: %s" % ", ".join(miss))]
    elif "공탁서" in head:
        miss = [k for k in ("공탁금액", "공탁원인사실") if k not in txt]
        if miss:
            return [("전체", "공탁서 필수 구역 누락: %s" % ", ".join(miss))]
    else:
        return [("전체", "공식 서식 제목(매각불허가신청서·즉시항고장·공탁서) 미확인")]
    return []


def obj_caseAndParty(ctx):
    if not ctx["ok"]:
        return []
    txt = re.sub(r"\s+", "", ctx["text"])
    miss = []
    if not re.search(r"\d{4}타경\d+", txt):
        miss.append("사건번호(타경)")
    if not any(k in txt for k in ("신청인", "항고인", "공탁자")):
        miss.append("당사자(신청인/항고인/공탁자)")
    if not any(k in txt for k in ("법원", "귀원", "귀하")):
        miss.append("법원")
    if miss:
        return [("전체", "핵심 기재 항목 누락: %s" % ", ".join(miss))]
    return []


def obj_noPlaceholders(ctx):
    if not ctx["ok"]:
        return []
    txt = ctx["text"]
    bad = []
    for pat, label in (
        (r"\{\{[^}]*\}\}", "{{자리표시자}}"),
        (r"\bnull\b|\bundefined\b|\bNaN\b", "깨진값(null/undefined/NaN)"),
        (r"\[입력[^\]]*\]", "[입력] 미치환"),
    ):
        if re.search(pat, txt):
            bad.append(label)
    if bad:
        return [("전체", "미치환·깨진 값 발견: %s" % ", ".join(bad))]
    return []


def obj_itemNoRule(ctx):
    """[5] 물건번호 (N) 규칙 (2026-12-21) — 1차 이의신청서·2차 즉시항고장·금전공탁서(.hwp/.hwpx).

    IF (사건번호 뒤에 대괄호 [N]이 붙어 있음 / 같은 사건번호의 물건번호 표기가 문서 안에서 서로 다름) → 차단.
    「YYYY타경번호」 뒤에 괄호가 없으면 물건번호가 없는 단독 사건이므로 정상.
    """
    if not ctx.get("ok"):
        return []
    flat = re.sub(r"\s+", "", ctx.get("text") or "")
    out = []
    br = re.findall(r"\d{4}타경\d+\[\d+\]", flat)
    if br:
        out.append(("전체", "사건번호 대괄호 [N] 표기 %d곳 — 원문 [N]은 (N)으로 적어야 함: %s"
                    % (len(br), ", ".join(br[:5]))))
    occ = {}
    flat_occ = {}
    for m in re.finditer(r"((?:19|20)\d{2})타경(\d+)(?:\((\d+)\)|\[(\d+)\])?", flat):
        key = m.group(1) + "타경" + m.group(2)
        item = m.group(3) or m.group(4)
        occ.setdefault(key, []).append(int(item) if item else None)
        flat_occ[key] = flat_occ.get(key, 0) + 1
    bad = []
    for key, vals in occ.items():
        uniq = set(vals)
        if len(uniq) > 1:
            bad.append("%s → %s" % (key, "/".join(("(%s)" % v) if v else "괄호없음" for v in sorted(uniq, key=lambda x: -1 if x is None else x))))
    if bad:
        out.append(("전체", "같은 사건번호의 물건번호 표기가 문서 안에서 서로 다름 %d건: %s" % (len(bad), ", ".join(bad[:5]))))
    if out:
        return out
    withp = sum(1 for v in occ.values() if any(x is not None for x in v))
    shown_places = sum(1 for v in occ.values() for x in v if x is not None)
    _note(ctx, "물건번호 규칙 — 사건번호 %d개(물건번호 (N) 표시 %d개 · 괄호 없는 단독 사건 %d개) · (N) 표기 %d곳 · 대괄호 [N] 0곳 · 표기 불일치 0건"
          % (len(occ), withp, len(occ) - withp, shown_places))
    return []


def load_pf(path):
    """정책자금 B2B 화면 읽기 (검색 화면 + 마이페이지)"""
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const D = window.__PB_DATA__ || [];
        const recs = Array.from(document.querySelectorAll('#rows-s .rec'));
        const acts = recs.map(r => Array.from(r.querySelectorAll('[data-act]')).map(b => b.getAttribute('data-act')));
        const bulk = Array.from(document.querySelectorAll('#bulk-s [data-act]')).map(b => b.getAttribute('data-act'));
        const cells = {};
        ['c-all','c-mine','c-take','c-hand','c-pre','c-sent','c-sum','c-qr','c-tel'].forEach(id => {
            const el = document.getElementById(id);
            cells[id] = el ? el.textContent.trim() : null;
        });
        return {
            n: D.length,
            rows: recs.length,
            missing: D.filter(r => !r.nm || !r.biz || !r.rep || !r.gid || !r.op || !r.emp || !r.hf).length,
            badBiz: D.filter(r => !/^\\d{3}-\\d{2}-\\d{5}$/.test(String(r.biz))).length,
            badReg: D.filter(r => !/^[\\uAC00-\\uD7A3]+ [\\uAC00-\\uD7A3]+(?:[\\uAC00-\\uD7A3]+)?$/.test(String(r.ad || '').replace(/\\s*\\([^)]*\\)\\s*$/, '').split(/\\s+/).slice(0,2).join(' '))).length,
            rowActs: acts,
            legend: !!document.querySelector('#legend'),
            bulk: bulk,
            envBtn: !!document.querySelector('[data-act="envopen"]'),
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            body: document.body.innerText || '',
            cells: cells
        };
    }""")
    return {"groups": {"전체": [1] * info["n"]}, "info": info, "path": path}


def pf_hasData(ctx):
    i = ctx["info"]
    if i["n"] < 1 or i["rows"] < 1:
        return [("전체", "업체 자료가 비어 있음 (자료 %d · 줄 %d)" % (i["n"], i["rows"]))]
    if i["rows"] != i["n"]:
        return [("전체", "자료 %d건인데 화면에 %d줄만 그려짐" % (i["n"], i["rows"]))]
    return []


def pf_fields(ctx):
    i = ctx["info"]
    out = []
    if i["missing"]:
        out.append(("전체", "필수 칸(상호·사업자번호·대표자·고유번호·개업일·직원수·휴폐업) 빈칸 %d건" % i["missing"]))
    if i["badBiz"]:
        out.append(("전체", "사업자번호 형식(000-00-00000)이 아닌 줄 %d건" % i["badBiz"]))
    if i["badReg"]:
        out.append(("지역", "지역이 «시·도 + 시·군·구» 형식이 아닌 줄 %d건" % i["badReg"]))
    return out


def pf_rowButtons(ctx):
    bad_add = [n for n, a in enumerate(ctx["info"]["rowActs"], 1) if "add" not in a]
    bad_rej = [n for n, a in enumerate(ctx["info"]["rowActs"], 1) if "rej" not in a]
    bad_dm = [n for n, a in enumerate(ctx["info"]["rowActs"], 1) if "dm" not in a]
    out = []
    if bad_add:
        out.append(("전체", "«담기» 단추가 없는 줄 %d개 (첫 줄 %s)" % (len(bad_add), bad_add[0])))
    if bad_rej:
        out.append(("전체", "«다시 안 보기» 단추가 없는 줄 %d개 (첫 줄 %s)" % (len(bad_rej), bad_rej[0])))
    if bad_dm:
        out.append(("전체", "DM 단추가 없는 줄 %d개 (첫 줄 %s)" % (len(bad_dm), bad_dm[0])))
    return out


def pf_bulk(ctx):
    b = ctx["info"]["bulk"]
    out = []
    if "bulk-mov" not in b:
        out.append(("전체", "일괄 메뉴에 «선택 건 마이페이지 이동»이 없음"))
    if "bulk-hide" not in b:
        out.append(("전체", "일괄 메뉴에 «선택 건 다시 안 보기»가 없음"))
    return out


def pf_screenBits(ctx):
    i = ctx["info"]
    out = []
    if not i["legend"]:
        out.append(("전체", "표 맨 위 색깔 안내 1줄이 없음"))
    if not i["envBtn"]:
        out.append(("마이페이지", "«봉투·속지» 메뉴가 없음"))
    for k, nm in (("c-all", "전체"), ("c-mine", "내 고객"), ("c-pre", "발송 전")):
        if i["cells"].get(k) in (None, ""):
            out.append(("마이페이지", "«%s» 숫자가 비어 있음" % nm))
    return out


def pf_noBroken(ctx):
    body = ctx["info"]["body"]
    for tok in ("undefined", "NaN", "null원", "[object Object]"):
        if tok in body:
            return [("전체", "화면에 깨진 값(%s)이 보임" % tok)]
    return []


def pf_privacy(ctx):
    body = ctx["info"]["body"]
    leaks = []
    if re.search(r"\b\d{6}-\d{7}\b", body):
        leaks.append("주민등록번호 형태")
    if re.search(r"\b\d{3}-\d{2}-\d{6}\b", body):
        leaks.append("계좌번호 형태")
    if leaks:
        return [("전체", "개인정보 노출 의심: " + ", ".join(leaks))]
    return []


def pf_overflow(ctx):
    o = ctx["info"]["overflow"]
    if o > 2:
        return [("전체", "화면이 가로로 %dpx 넘침" % o)]
    return []


def pf_works(ctx):
    pg = _get_page(ctx["path"])
    out = []
    try:
        pg.fill("#f-q", "테크")
        pg.wait_for_timeout(50)
        n = pg.evaluate("() => document.querySelectorAll('#rows-s .rec').length")
        if n < 1:
            out.append(("검색", "«테크»로 검색했는데 결과가 0줄"))
        hit = pg.evaluate("() => document.querySelectorAll('#rows-s .hit').length")
        if hit < 1:
            out.append(("검색", "검색어가 빨간 글씨로 표시되지 않음"))
        pg.fill("#f-q", "")
        pg.wait_for_timeout(50)
        pg.click('[data-tab="my"]')
        pg.wait_for_timeout(50)
        pg.fill("#m-q", "테크")
        pg.wait_for_timeout(50)
        m = pg.evaluate("() => document.querySelectorAll('#rows-m .rec').length")
        if m < 1:
            out.append(("마이페이지", "마이페이지 «테크» 검색이 결과를 못 냄"))
        pg.fill("#m-q", "")
        pg.wait_for_timeout(30)
        pg.screenshot(path=_shot_path("gate_my.png"))
        pg.click('[data-act="envopen"]')
        pg.wait_for_timeout(50)
        menus = pg.evaluate("() => Array.from(document.querySelectorAll('.envg button b')).map(b => b.textContent)")
        if len(menus) != 6:
            out.append(("마이페이지", "봉투·속지 팝업 항목이 6개가 아님 (%d개)" % len(menus)))
        pg.keyboard.press("Escape")
    except Exception as e:
        out.append(("전체", "화면 조작 실패: %s" % e))
    return out


def load_env(path):
    """표준 봉투·속지 화면 읽기"""
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const q = s => document.querySelector(s);
        const q2 = q('#qrImg2');
        return {
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            senderQr: !!(q2 && q2.querySelector('svg')),
            bottomQrToggle: !!q('#tgQr'),
            senderInputs: ['fName','fAddr','fTel','fFax','fMail','fKakao'].filter(id => !!q('#' + id)),
            recvName: (q('#rName') || {}).textContent || '',
            recvCeo: (q('#rCeo') || {}).textContent || '',
            dims: (q('.dim') ? q('.dim').innerText : ''),
            body: document.body.innerText || ''
        };
    }""")
    return {"groups": {"전체": [1]}, "info": info, "path": path}


def env_dims(ctx):
    d = ctx["info"]["dims"]
    out = []
    for tok in ("21.9 × 10.5", "9.9 × 2.5", "13.5 × 4.0"):
        if tok.replace(" × ", " x ") not in d.replace(" × ", " x "):
            out.append(("전체", "치수표에 %s가 없음" % tok))
    return out


def env_qr(ctx):
    i = ctx["info"]
    out = []
    if not i["senderQr"]:
        out.append(("보내는 사람", "주소 오른쪽 고정 QR이 없음"))
    if not i["bottomQrToggle"]:
        out.append(("아래쪽", "아래쪽 QR 넣기/빼기 단추가 없음"))
    return out


def env_senderFields(ctx):
    have = set(ctx["info"]["senderInputs"])
    need = {"fName", "fAddr", "fTel", "fFax", "fMail", "fKakao"}
    miss = need - have
    if miss:
        return [("보내는 사람", "입력칸 누락: " + ", ".join(sorted(miss)))]
    return []


def env_receiver(ctx):
    i = ctx["info"]
    if "한빛테크" not in i["recvName"]:
        return [("받는 사람", "표본 상호가 «한빛테크»가 아님 (%s)" % i["recvName"])]
    return []


def env_noBroken(ctx):
    body = ctx["info"]["body"]
    for tok in ("undefined", "NaN", "null원"):
        if tok in body:
            return [("전체", "화면에 깨진 값(%s)" % tok)]
    return []


def env_overflow(ctx):
    o = ctx["info"]["overflow"]
    if o > 2:
        return [("전체", "화면이 가로로 %dpx 넘침" % o)]
    return []




def env_menus(ctx):
    pg = _get_page(ctx["path"])
    out = []
    if not pg.evaluate("() => !!document.querySelector('[data-tab=\"mine\"]')"):
        return [("전체", "③ 내 봉투·속지 탭이 없음")]
    pg.click('[data-tab="mine"]')
    pg.wait_for_timeout(40)
    for key, title in (("mybag", "내 봉투 규격"), ("mysheet", "내 속지 규격"),
                       ("order", "표준봉투 주문하기"), ("orders", "주문 내역")):
        try:
            pg.click('[data-mine="%s"]' % key)
            pg.wait_for_timeout(30)
            h = pg.evaluate("() => (document.querySelector('#mineBody h3') || {}).textContent || ''")
            if title not in h:
                out.append(("전체", "«%s» 화면이 열리지 않음 (지금 화면: %s)" % (title, h or "빈 화면")))
        except Exception as e:
            out.append(("전체", "«%s» 누르기 실패: %s" % (title, e)))
    return out



def pf_envLinks(ctx):
    s = open(ctx["path"], encoding="utf-8").read()
    out = []
    if "policy-fund-envelope_v3.html" not in s:
        out.append(("마이페이지", "봉투·속지 메뉴가 새 화면(v3)으로 연결되지 않음"))
    for k in ("env:mybag", "env:mysheet", "env:order", "env:orders"):
        if k not in s:
            out.append(("마이페이지", "메뉴 연결 누락: %s" % k))
    return out

# ── 2026-12-15 : 메모장 211·280·283 — 봉투·속지 그림 위 입력, 로고 조건 검사 ──
def env_visualInputs(ctx):
    """내 봉투 — 봉투 그림 위 숫자 칸, 창 1개/2개 선택, 넣는 대로 그림이 바뀐다"""
    pg = _get_page(ctx["path"])
    out = []
    try:
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(90)
        pg.click('[data-tab="mine"]')
        pg.wait_for_timeout(50)
        pg.click('[data-mine="mybag"]')
        pg.wait_for_timeout(60)
        d = pg.evaluate("""() => {
            const draw = document.getElementById('mbDraw');
            if (!draw) return null;
            const ins = Array.from(draw.querySelectorAll('input[type=number]'))
                .filter(function (i) { return i.offsetParent !== null; });
            const dr = draw.getBoundingClientRect();
            const outside = ins.filter(function (i) {
                const r = i.getBoundingClientRect();
                return r.left < dr.left - 2 || r.top < dr.top - 2 ||
                       r.right > dr.right + 2 || r.bottom > dr.bottom + 2;
            }).map(function (i) { return i.id; });
            const segs = Array.from(document.querySelectorAll('#mbSeg button')).map(function (b) { return b.dataset.win; });
            return { n: ins.length, ids: ins.map(function (i) { return i.id; }), outside: outside, segs: segs };
        }""")
        if not d:
            return [("내 봉투", "봉투 그림(도면)이 없음 — 글자 입력 폼만 있음")]
        if d["n"] < 6:
            out.append(("내 봉투", "그림 위 숫자 칸이 %d개뿐임 (6개 이상이어야 함)" % d["n"]))
        if d["segs"] != ["1", "2"]:
            out.append(("내 봉투", "«창 1개 / 창 2개» 선택이 없음"))
        if d["outside"]:
            out.append(("내 봉투", "그림 밖으로 밀려난 숫자 칸: %s" % ", ".join(d["outside"])))
        w0 = pg.evaluate("() => document.getElementById('mbPap').style.width")
        pg.fill("#mbW", "18.5")
        pg.wait_for_timeout(50)
        w1 = pg.evaluate("() => document.getElementById('mbPap').style.width")
        if w0 == w1:
            out.append(("내 봉투", "«봉투 가로» 숫자를 바꿔도 그림이 그대로임"))
        pg.click('#mbSeg button[data-win="1"]')
        pg.wait_for_timeout(50)
        one = pg.evaluate("() => getComputedStyle(document.getElementById('mbWinS')).display")
        pg.click('#mbSeg button[data-win="2"]')
        pg.wait_for_timeout(50)
        two = pg.evaluate("() => getComputedStyle(document.getElementById('mbWinS')).display")
        if one != "none":
            out.append(("내 봉투", "«창 1개»를 골라도 위창이 그대로 보임"))
        if two == "none":
            out.append(("내 봉투", "«창 2개»를 골라도 위창이 안 나타남"))
    except Exception as e:
        out.append(("내 봉투", "그림 위 입력 조작 실패: %s" % e))
    return out


def env_a4Margins(ctx):
    """내 속지 — A4 종이 그림 위 위·아래·왼쪽·오른쪽 여백 네 칸, 넣는 대로 본문이 바뀐다"""
    pg = _get_page(ctx["path"])
    out = []
    try:
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(90)
        pg.click('[data-tab="mine"]')
        pg.wait_for_timeout(50)
        pg.click('[data-mine="mysheet"]')
        pg.wait_for_timeout(60)
        d = pg.evaluate("""() => {
            const draw = document.getElementById('msDraw');
            if (!draw) return null;
            const need = ['msTop', 'msBottom', 'msLeft', 'msRight'];
            const have = need.filter(function (id) {
                const e = document.getElementById(id);
                return e && e.offsetParent !== null;
            });
            const dr = draw.getBoundingClientRect();
            const outside = need.filter(function (id) {
                const e = document.getElementById(id);
                if (!e || e.offsetParent === null) return false;
                const r = e.getBoundingClientRect();
                return r.left < dr.left - 2 || r.top < dr.top - 2 ||
                       r.right > dr.right + 2 || r.bottom > dr.bottom + 2;
            });
            const paper = document.getElementById('msPap');
            return { have: have, outside: outside, paper: paper ? paper.style.width : '',
                     inner: document.getElementById('msIn') ? document.getElementById('msIn').style.width : '' };
        }""")
        if not d:
            return [("내 속지", "A4 종이 그림(도면)이 없음 — 글자 입력 폼만 있음")]
        if len(d["have"]) != 4:
            out.append(("내 속지", "그림 위 여백 칸이 %d개 (위·아래·왼쪽·오른쪽 네 개여야 함)" % len(d["have"])))
        if d["outside"]:
            out.append(("내 속지", "그림 밖으로 밀려난 여백 칸: %s" % ", ".join(d["outside"])))
        pg.fill("#msLeft", "4.5")
        pg.wait_for_timeout(50)
        after = pg.evaluate("() => document.getElementById('msIn').style.width")
        if after == d["inner"]:
            out.append(("내 속지", "«왼쪽 여백» 숫자를 바꿔도 본문 영역이 그대로임"))
        cap = pg.evaluate("() => (document.getElementById('msInT') || {}).textContent || ''")
        if "본문" not in cap:
            out.append(("내 속지", "본문 영역 크기 표시가 없음"))
    except Exception as e:
        out.append(("내 속지", "그림 위 여백 조작 실패: %s" % e))
    return out


def env_logoWarn(ctx):
    """로고 파일 조건 안내 — 조건 미달이면 «인쇄 시 흐릴 수 있습니다»"""
    pg = _get_page(ctx["path"])
    out = []
    try:
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(90)
        pg.click('[data-tab="sheet"]')
        pg.wait_for_timeout(50)
        txt = pg.evaluate("""() => { const d = document.querySelector('.logocond');
            return d ? d.textContent : ''; }""")
        for k in ("PNG", "SVG", "600", "200", "5MB"):
            if k not in txt:
                out.append(("표준 속지", "로고 조건 안내에 «%s» 가 없음" % k))
        if not pg.evaluate("() => !!document.querySelector('#logoFile')"):
            out.append(("표준 속지", "로고 파일 올리는 칸이 없음"))
        r = pg.evaluate("""() => {
            const L = window.__ENV_LOGO;
            if (!L) return null;
            const bad = L.check({ name: 'x.png', type: 'image/png', size: 120000, w: 120, h: 60 });
            const shown = L.show(bad, { name: 'x.png', type: 'image/png', size: 120000, w: 120, h: 60 });
            const w = document.getElementById('logoWarn');
            const vis = w && getComputedStyle(w).display !== 'none';
            const t = w ? w.textContent : '';
            L.show([], { name: 'ok.png', type: 'image/png', size: 90000, w: 900, h: 300 });
            const vis2 = w && getComputedStyle(w).display !== 'none';
            return { bad: bad, shown: shown, vis: vis, text: t, vis2: vis2 };
        }""")
        if not r:
            out.append(("표준 속지", "로고 조건 검사 기능이 없음"))
        else:
            if not r["vis"]:
                out.append(("표준 속지", "조건에 못 미치는 로고를 골라도 경고가 안 뜸"))
            if "인쇄 시 흐릴 수 있습니다" not in r["text"]:
                out.append(("표준 속지", "경고 문구가 «인쇄 시 흐릴 수 있습니다»가 아님 (%s)" % r["text"][:40]))
            if r["vis2"]:
                out.append(("표준 속지", "조건을 채운 로고 뒤에도 경고가 그대로 남음"))
    except Exception as e:
        out.append(("표준 속지", "로고 조건 확인 실패: %s" % e))
    return out


# ── 2026-12-15 : 메모장 179·194·195·200·201·202·206·210·224·225·276 정리 검사 ──
def _norm(t):
    return re.sub(r"\s+", " ", str(t or "")).strip()


def pf_redBoxPos(ctx):
    """마이페이지 칸 순서 — 전체·발송 전·반송·수신거부·이번 주 변경·폐업 다음에 요약(전체 발송) 칸"""
    pg = _get_page(ctx["path"])
    d = pg.evaluate("""() => Array.prototype.map.call(
        document.querySelectorAll('#v-my .cells > .cell'), function (e) {
            const r = e.getBoundingClientRect();
            return { c3: e.classList.contains('c3'),
                     label: ((e.querySelector('.cl') || {}).textContent || '').trim(),
                     left: Math.round(r.left) };
        })""")
    out = []
    if len(d) != 5:
        return [("마이페이지", "요약 칸이 5개가 아님 (%d개)" % len(d))]
    if not d[-1]["c3"]:
        out.append(("마이페이지", "«전체 발송·응답률» 요약 칸이 맨 오른쪽(이번 주 변경·폐업 다음)이 아님"))
    labs = [_norm(x["label"]) for x in d if not x["c3"]]
    want = ["전체", "발송 전", "반송 · 수신거부", "이번 주 변경 · 폐업"]
    if labs != want:
        out.append(("마이페이지", "앞 네 칸 순서가 «%s» (기대 «%s»)" % (" · ".join(labs), " · ".join(want))))
    lefts = [x["left"] for x in d]
    if lefts != sorted(lefts):
        out.append(("마이페이지", "칸이 왼쪽부터 차례로 놓이지 않음 %s" % lefts))
    return out


def pf_viewFilter(ctx):
    """검색 «보기» 다섯 칸이 있고 누르면 실제로 걸러진다"""
    pg = _get_page(ctx["path"])
    _pf_modal_off(pg)
    out = []
    try:
        pg.click('[data-tab="search"]')
        pg.wait_for_timeout(40)
        keys = pg.evaluate("""() => Array.prototype.map.call(document.querySelectorAll('#vseg button'),
            function (b) { return b.getAttribute('data-view'); })""")
        if keys != ["all", "w", "g", "y", "p"]:
            out.append(("검색", "«보기» 칸이 전체·안 본 것·본 것·담은 것·거부한 것 다섯이 아님 (%s)" % keys))
        n_all = None
        for k in ("all", "w", "g", "y", "p"):
            pg.click('[data-view="%s"]' % k)
            pg.wait_for_timeout(40)
            n = pg.evaluate("() => document.querySelectorAll('#rows-s .rec').length")
            if k == "all":
                n_all = n
            elif n_all and n >= n_all:
                out.append(("검색", "«보기» %s 를 눌러도 줄이 걸러지지 않음 (%d/%d)" % (k, n, n_all)))
            if n < 1:
                out.append(("검색", "«보기» %s 결과가 0줄" % k))
        pg.click('[data-view="all"]')
        pg.wait_for_timeout(30)
    except Exception as e:
        out.append(("검색", "«보기» 조작 실패: %s" % e))
    return out


def pf_twoLine(ctx):
    """두 줄 레코드 — 윗줄·아랫줄 글자 크기·굵기 같고, 사이 가로선·칩 테두리 없음"""
    pg = _get_page(ctx["path"])
    d = pg.evaluate("""() => {
        const rec = document.querySelector('#rows-s .rec');
        if (!rec) return null;
        const vals = Array.from(rec.querySelectorAll('.v, .r2v'));
        const sz = {}, wt = {};
        vals.forEach(function (e) { const s = getComputedStyle(e); sz[s.fontSize] = 1; wt[s.fontWeight] = 1; });
        const cells = Array.from(rec.querySelectorAll(':scope > .c'));
        const cellBorders = cells.map(function (c) { const s = getComputedStyle(c);
            return [s.borderTopWidth, s.borderBottomWidth]; });
        const chip = rec.querySelector('.chs i');
        const chipS = chip ? getComputedStyle(chip) : null;
        return { sizes: Object.keys(sz), weights: Object.keys(wt), cellBorders: cellBorders,
                 chipBorder: chipS ? chipS.borderTopWidth : null,
                 chipBg: chipS ? chipS.backgroundColor : null };
    }""")
    if not d:
        return [("검색", "레코드가 그려지지 않음")]
    out = []
    if len(d["sizes"]) > 1:
        out.append(("검색", "윗줄·아랫줄 글자 크기가 다름 (%s)" % ", ".join(d["sizes"])))
    if len(d["weights"]) > 1:
        out.append(("검색", "윗줄·아랫줄 글자 굵기가 다름 (%s)" % ", ".join(d["weights"])))
    bad = [b for b in d["cellBorders"] if b[0] != "0px" or b[1] != "0px"]
    if bad:
        out.append(("검색", "레코드 안 칸에 가로선이 남아 있음 (%d곳)" % len(bad)))
    if d["chipBorder"] not in (None, "0px"):
        out.append(("검색", "사업자번호 옆 연락수단 칸에 테두리(답답한 박스)가 남음"))
    if d["chipBg"] not in (None, "rgba(0, 0, 0, 0)"):
        out.append(("검색", "연락수단 칸에 바탕색이 남음"))
    return out


def pf_memoBox(ctx):
    """상담 메모 입력칸이 아래·오른쪽으로 넓음"""
    pg = _get_page(ctx["path"])
    _pf_modal_off(pg)
    out = []
    try:
        pg.click('[data-tab="search"]')
        pg.wait_for_timeout(40)
        pg.click('#rows-s .rec:nth-child(2) .nm')
        pg.wait_for_timeout(60)
        b = pg.evaluate("""() => { const t = document.querySelector('.cardx textarea');
            if (!t) return null; const r = t.getBoundingClientRect();
            return { w: Math.round(r.width), h: Math.round(r.height) }; }""")
        if not b:
            out.append(("검색", "업체를 눌러도 상담 메모 칸이 안 열림"))
        else:
            if b["w"] < 600:
                out.append(("검색", "상담 메모 칸이 %dpx밖에 안 넓음 (600px 이상이어야 함)" % b["w"]))
            if b["h"] < 240:
                out.append(("검색", "상담 메모 칸 높이가 %dpx (240px 이상이어야 함)" % b["h"]))
        pg.click('#rows-s .rec:nth-child(2) .nm')
        pg.wait_for_timeout(30)
    except Exception as e:
        out.append(("검색", "메모 칸 재기 실패: %s" % e))
    return out


def _pf_modal_off(pg):
    """앞 검사에서 열어 둔 팝업이 남아 있으면 닫는다 — 다음 검사가 막히지 않게"""
    try:
        pg.evaluate("() => { const m = document.getElementById('modal'); if (m) { m.hidden = true; m.innerHTML = ''; } }")
    except Exception:
        pass


def pf_uploadBtn(ctx):
    """«내 자료 올리기» 단추 + 네 가지 방법 팝업"""
    pg = _get_page(ctx["path"])
    _pf_modal_off(pg)
    out = []
    try:
        pg.click('[data-tab="my"]')
        pg.wait_for_timeout(50)
        if not pg.evaluate("() => !!document.querySelector('[data-act=\"uploadopen\"]')"):
            return [("마이페이지", "제목 옆 «내 자료 올리기» 단추가 없음")]
        pg.click('[data-act="uploadopen"]')
        pg.wait_for_timeout(50)
        n = pg.evaluate("() => document.querySelectorAll('#modal .picklist button').length")
        if n != 4:
            out.append(("마이페이지", "«내 자료 올리기» 팝업에 방법이 4개가 아님 (%d개)" % n))
        pg.evaluate("() => { const c = document.querySelector('#modal [data-act=\"close\"]'); if (c) c.click(); }")
        pg.wait_for_timeout(30)
    except Exception as e:
        out.append(("마이페이지", "«내 자료 올리기» 조작 실패: %s" % e))
    return out


def pf_rowActs(ctx):
    """마이페이지 줄 단추 — DM·메모·삭제·완료·연락·실행, 실행을 누르면 팩스·이메일·카톡"""
    pg = _get_page(ctx["path"])
    _pf_modal_off(pg)
    out = []
    try:
        pg.click('[data-tab="my"]')
        pg.wait_for_timeout(50)
        acts = pg.evaluate("""() => Array.prototype.map.call(
            document.querySelectorAll('#rows-m .rec .actrow [data-act]'),
            function (b) { return b.getAttribute('data-act'); })""")
        need = ["m-dm", "memo", "m-del", "m-done", "m-contact", "m-exec"]
        miss = [k for k in need if k not in acts]
        if miss:
            out.append(("마이페이지", "줄 단추 누락: %s" % ", ".join(miss)))
        names = [_norm(t) for t in pg.evaluate("""() => {
            const rec = document.querySelector('#rows-m .rec');
            if (!rec) return [];
            return Array.prototype.map.call(rec.querySelectorAll('.actrow .rb'),
                function (b) { return b.textContent; });
        }""")]
        if len(names) != len(set(names)):
            out.append(("마이페이지", "줄 단추에 같은 글씨가 두 번 나옴 (%s)" % " / ".join(names)))
        pg.click('#rows-m .rec .actrow [data-act="m-exec"]')
        pg.wait_for_timeout(50)
        items = [_norm(t) for t in pg.evaluate("""() => Array.prototype.map.call(
            document.querySelectorAll('#modal .picklist button span'), function (b) { return b.textContent; })""")]
        for k in ("팩스", "이메일", "카카오톡"):
            if not any(k in i for i in items):
                out.append(("마이페이지", "«실행» 팝업에 %s 이 없음 (%s)" % (k, " · ".join(items))))
        pg.evaluate("() => { const c = document.querySelector('#modal [data-act=\"close\"]'); if (c) c.click(); }")
        pg.wait_for_timeout(30)
    except Exception as e:
        out.append(("마이페이지", "줄 단추 조작 실패: %s" % e))
    return out


def pf_addPopup(ctx):
    """검색 «담기» — DM처럼 팝업이 뜨고, 확인하면 안내가 뜬다"""
    pg = _get_page(ctx["path"])
    out = []
    try:
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(90)
        pg.click('[data-tab="search"]')
        pg.wait_for_timeout(40)
        pg.click('#rows-s .rec:nth-child(1) [data-act="add"]')
        pg.wait_for_timeout(50)
        shown = pg.evaluate("""() => { const m = document.querySelector('#modal');
            return m && !m.hidden ? ((m.querySelector('.mh .t') || {}).textContent || '') : ''; }""")
        if not shown:
            out.append(("검색", "«담기»를 눌러도 팝업이 뜨지 않음 (DM·팩스처럼 팝업이 떠야 함)"))
            return out
        pg.click('[data-act="movok"]')
        pg.wait_for_timeout(50)
        toast = pg.evaluate("""() => { const t = document.querySelector('.toast');
            return t && !t.hidden ? t.textContent : ''; }""")
        if "이동" not in toast:
            out.append(("검색", "«담기» 확인 뒤 «마이페이지로 이동했습니다» 안내가 뜨지 않음"))
        yellow = pg.evaluate("() => !!document.querySelector('#rows-s .rec.y')")
        if not yellow:
            out.append(("검색", "담은 업체 줄이 노란 줄로 바뀌지 않음"))
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(80)
    except Exception as e:
        out.append(("검색", "«담기» 조작 실패: %s" % e))
    return out


def pf_lockRow(ctx):
    """폐업(발송 금지) 줄 — 번호부터 오른쪽 끝까지 빨간 표시 + «발송 금지» 표시"""
    pg = _get_page(ctx["path"])
    _pf_modal_off(pg)
    out = []
    try:
        pg.click('[data-tab="my"]')
        pg.wait_for_timeout(50)
        d = pg.evaluate("""() => {
            const recs = Array.from(document.querySelectorAll('#rows-m .rec'));
            const hit = recs.filter(function (r) { return r.classList.contains('lockrow'); })[0];
            if (!hit) return null;
            const bg = getComputedStyle(hit).backgroundColor;
            const num = hit.querySelector('.num');
            const numColor = num ? getComputedStyle(num).color : '';
            const nameEl = hit.querySelector('.nm');
            const nameColor = nameEl ? getComputedStyle(nameEl).color : '';
            const last = hit.querySelector('.actrow');
            const rr = hit.getBoundingClientRect(), lr = last ? last.getBoundingClientRect() : null;
            return { bg: bg, numColor: numColor, nameColor: nameColor,
                     width: Math.round(rr.width),
                     span: lr ? Math.round(lr.right - rr.left) : 0,
                     badge: (hit.textContent || '').indexOf('발송 금지') >= 0 };
        }""")
        if not d:
            return [("마이페이지", "발송 금지(폐업) 줄을 찾지 못함 — 빨간 표시 확인 불가")]
        if "253, 241, 239" not in d["bg"]:
            out.append(("마이페이지", "폐업 줄 바탕이 빨간 표시가 아님 (%s)" % d["bg"]))
        if "191, 35, 24" not in d["numColor"]:
            out.append(("마이페이지", "폐업 줄 번호가 빨간 글씨가 아님 (%s)" % d["numColor"]))
        if "191, 35, 24" not in d["nameColor"]:
            out.append(("마이페이지", "폐업 줄 상호가 빨간 글씨가 아님 (%s)" % d["nameColor"]))
        if not d["badge"]:
            out.append(("마이페이지", "폐업 줄에 «발송 금지» 표시가 없음"))
        if d["span"] and d["span"] < d["width"] * 0.85:
            out.append(("마이페이지", "빨간 표시가 오른쪽 끝까지 이어지지 않음 (%d/%dpx)" % (d["span"], d["width"])))
    except Exception as e:
        out.append(("마이페이지", "폐업 줄 확인 실패: %s" % e))
    return out


def pf_otherTalk(ctx):
    """타사 «상담 진행 중» 표시가 표본에 보인다"""
    pg = _get_page(ctx["path"])
    n = pg.evaluate("""() => {
        const a = document.querySelectorAll('#rows-s .rec .b.hold');
        let k = 0;
        Array.prototype.forEach.call(a, function (b) {
            if ((b.textContent || '').indexOf('상담 진행 중') >= 0) k++;
        });
        return k;
    }""")
    if n < 1:
        return [("검색", "타사 «상담 진행 중» 표시가 한 줄도 안 보임")]
    return []


def load_bid_raw(path):
    """낙찰 자료 수집 원본 JSON 읽기 (③)"""
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict):
        for k in ("items", "rows", "data", "list"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    rows = data if isinstance(data, list) else []
    return {"groups": {"수집": rows}, "rows": rows, "path": path}


def raw_bid_nonempty(ctx):
    if not ctx["rows"]:
        return [("수집", "낙찰 자료가 0건입니다")]
    return []


def raw_bid_required(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        cs = r.get("cs") or r.get("caseNo") or r.get("case") or ""
        day = r.get("day") or r.get("bid") or r.get("bidDate") or ""
        has_body = bool(r.get("top") or r.get("addr") or r.get("items") or r.get("bot"))
        if not cs or not day or not has_body:
            bad.append(f"{i}행({cs or '사건없음'})")
    return [("수집", f"필수칸 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_bid_casefmt(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        cs = str(r.get("cs") or r.get("caseNo") or r.get("case") or "")
        if "타경" not in cs and not re.search(r"20\d{2}-\d+", cs):
            bad.append(f"{i}행({cs})")
    return [("수집", f"사건번호 형식 이상 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_bid_zip(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        zv = r.get("zip")
        z = str(zv.get("zipNo", "") if isinstance(zv, dict) else (zv or "")).strip()
        if not re.match(r"^\d{5}$", z):
            bad.append(f"{i}행({r.get('cs','')}:'{z}')")
    return [("수집", f"우편번호 미확보/형식 이상 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_bid_noDup(ctx):
    seen, dups = set(), []
    for r in ctx["rows"]:
        key = str(r.get("id") or (str(r.get("ggi", "")) + "|" + str(r.get("cs", ""))))
        if key in seen:
            dups.append(key)
        seen.add(key)
    return [("수집", f"동일 사건 중복 {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


ALLOWED_BID_USAGES = {
    "단독주택", "다가구주택", "근린주택", "주택", "아파트", "주상복합(아파트)",
    "연립", "다세대", "아파트(생활주택)", "연립(생활주택)", "다세대(생활주택)",
    "기숙사(고시원)", "오피스텔", "오피스텔(주거용)", "오피스텔(업무용)", "오피스텔(상가)",
}


def raw_bid_allowedUsage(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        ci = (r.get("top") or {}).get("caseInfo") if isinstance(r.get("top"), dict) else None
        u = str((ci.get("usage") if isinstance(ci, dict) else None) or r.get("usage") or r.get("용도") or "").strip()
        if (not u) or u not in ALLOWED_BID_USAGES:
            bad.append(f"{i}행({r.get('cs') or r.get('caseNo') or ''}:{u or '용도 빈칸'})")
    return [("수집", f"허용 용도 외 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_bid_nightStatusSync(ctx):
    status_path = os.path.join(_ROOT, "scheduled-actions", "📋-새벽-4시-5분-경매-db-보충-추출", "state", "night_extract_status.json")
    check_path = os.path.join(_ROOT, "scheduled-actions", "📋-새벽-4시-5분-경매-db-보충-추출", "check.sh")
    night_action = os.path.join(_ROOT, "scheduled-actions", "📋-평일-전국-경매-낙찰목록-추출", "action.md")
    errs = []
    for p, label in ((status_path, "상태 파일"), (check_path, "04:05 조건검사"), (night_action, "23:30 지시파일")):
        if not os.path.exists(p):
            errs.append(f"{label} 없음")
    if not errs:
        try:
            st = json.load(open(status_path, encoding="utf-8"))
            if not isinstance(st, dict):
                errs.append("상태 파일 JSON 객체 아님")
            else:
                for k, v in st.items():
                    if isinstance(v, dict) and v.get("status") not in ("done", "quota_exhausted", "stopped"):
                        errs.append(f"{k} 알 수 없는 상태({v.get('status')})")
        except Exception as e:
            errs.append(f"상태 파일 파싱 오류({e})")
        if "night_extract_status.json" not in open(check_path, encoding="utf-8").read():
            errs.append("check.sh 상태 파일 미연결")
        if "night_extract_status.json" not in open(night_action, encoding="utf-8").read():
            errs.append("23:30 지시파일 상태 기록 조항 누락")
    return [("예약연계", ", ".join(errs))] if errs else []


# 1단계 선별 목록(worklist) 용도 검사 — 「모르면 제외」 (2026-12-15 사고: 선박·어업권이 (미분류-부동산)으로 통과)
EXCLUDED_WL_USAGES = (
    "선박", "어업권", "차량", "광업권", "기타", "토지", "전답", "임야", "대지", "잡종지", "도로",
)


def load_worklist(path):
    """낙찰·경매개시일 1단계 선별 목록 JSON 읽기 (구조 2종 지원)"""
    data = json.load(open(path, encoding="utf-8"))
    rows = []
    if isinstance(data, dict):
        if isinstance(data.get("days"), dict):
            for day in data["days"].values():
                if isinstance(day, dict) and isinstance(day.get("items"), list):
                    rows.extend(day["items"])
        if not rows:
            for k in ("items", "rows", "data", "list"):
                if isinstance(data.get(k), list):
                    rows = data[k]
                    break
    elif isinstance(data, list):
        rows = data
    return {"groups": {"선별": rows}, "rows": rows, "path": path}


def wl_nonempty(ctx):
    if not ctx["rows"]:
        return [("선별", "선별 목록이 0건입니다")]
    return []


# 2026-12-16 사장님 확정 — «용도 미확인은 무조건 제외»를 «미확인이어도 면적 칸에 건물이 있으면 포함»으로 고침.
#   usageUnknown : 용도가 «(미분류-부동산)»·빈칸이면 true, 확정 용도면 false
#   hasBuilding  : 면적(area) 칸에 «건물»이 있으면 true, 없으면 false
#   → 미확인 + 건물 없음(false) = 차단(선박·어업권·토지만 경매 등)
#     미확인 + 건물 있음(true)  = 통과
#     미확인인데 hasBuilding 값이 아예 없으면 = 예전처럼 차단
#     확정 용도는 이 검사에서 통과(제외 용도는 wl_noExcludedUsage가 따로 막는다)
#   표시한 값이 실제 자료와 어긋나도 차단한다 — 손으로 true만 적어 넘기는 길을 막는다.
def _wl_is_unknown_usage(u):
    return (not u) or ("미분류" in u)


def _wl_has_building(area):
    return "건물" in area


def wl_noUnclassified(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        case = r.get("case") or r.get("case_no") or ""
        u = str(r.get("usage") or r.get("용도") or "").strip()
        area = str(r.get("area") or r.get("면적") or "")
        unknown_real = _wl_is_unknown_usage(u)
        building_real = _wl_has_building(area)
        uu = r.get("usageUnknown")
        hb = r.get("hasBuilding")
        tag = f"{i}행({case}:{u or '빈칸'})"
        # ① 표시값과 실제 자료가 어긋나면 차단
        if isinstance(uu, bool) and uu != unknown_real:
            bad.append(tag + f" usageUnknown={str(uu).lower()}인데 용도는 {'미확인' if unknown_real else '확정'}")
            continue
        if isinstance(hb, bool) and hb != building_real:
            bad.append(tag + f" hasBuilding={str(hb).lower()}인데 면적에 건물 {'있음' if building_real else '없음'}")
            continue
        if not unknown_real:
            continue                      # 확정 용도 — 이 검사 대상 아님
        if hb is True:
            continue                      # 미확인이지만 건물이 있음 → 포함
        if hb is False:
            bad.append(tag + " 건물 없음(hasBuilding=false) — 제외 대상인데 목록에 있음")
        else:
            bad.append(tag + " hasBuilding 값 없음 — 미확인 건은 건물 유무를 표시해야 함")
    if not bad:
        return []
    return [("선별", f"용도 미확인·건물 없음 {len(bad)}건: {', '.join(bad[:5])}")]


def wl_noExcludedUsage(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        u = str(r.get("usage") or r.get("용도") or "").strip()
        if any(w in u for w in EXCLUDED_WL_USAGES):
            bad.append(f"{i}행({r.get('case') or r.get('case_no') or ''}:{u})")
    return [("선별", f"제외 용도 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def load_pre_raw(path):
    """경매개시일 자료 수집 원본 JSON 읽기 (④)"""
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict):
        for k in ("items", "rows", "data", "list"):
            if isinstance(data.get(k), list):
                data = data[k]
                break
    rows = data if isinstance(data, list) else []
    return {"groups": {"수집": rows}, "rows": rows, "path": path}


def raw_pre_nonempty(ctx):
    if not ctx["rows"]:
        return [("수집", "경매개시일 자료가 0건입니다")]
    return []


def raw_pre_required(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        cs = r.get("case") or r.get("caseNo") or r.get("caseDisp") or ""
        court = r.get("court") or ""
        addr = r.get("addr") or r.get("road") or ""
        dt = r.get("open") or r.get("bidDue") or r.get("openDate") or ""
        if not cs or not court or not addr or not dt:
            bad.append(f"{i}행({cs or '사건없음'})")
    return [("수집", f"필수칸 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_pre_noTrust(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        txt = " ".join(str(r.get(k) or "") for k in ("owner", "debtor", "creditor", "type"))
        if "신탁" in txt:
            bad.append(f"{i}행({r.get('caseDisp') or r.get('case') or ''})")
    return [("수집", f"신탁 사건 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_pre_noAppraisal(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        for k in ("minPrice", "firstPrice", "bidPrice", "낙찰가"):
            v = r.get(k)
            if v not in (None, "", 0, "0"):
                bad.append(f"{i}행({k}={v})")
                break
    return [("수집", f"감정가 노출 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_pre_noDup(ctx):
    seen, dups = set(), []
    for r in ctx["rows"]:
        key = (str(r.get("court", "")), str(r.get("caseNo") or r.get("case", "")), str(r.get("item", "1")))
        if key in seen:
            dups.append("-".join(key))
        seen.add(key)
    return [("수집", f"동일 사건 중복 {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


def raw_pre_noLand(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        u = str(r.get("usage") or r.get("용도") or "").strip()
        if u in EXCLUDED_LAND_USAGES:
            bad.append(f"{i}행({r.get('caseDisp') or r.get('case') or ''}:{u})")
    return [("수집", f"제외 용도(토지 등) 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def raw_pre_shareRegVerified(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        if _is_share_reg_unverified(r):
            bad.append(f"{i}행({r.get('caseDisp') or r.get('case') or ''}:{r.get('owner', '')})")
    return [("수집", f"등기부(요약표·갑구) 미확인 공유자 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def load_pf_list(path):
    """정책자금 DM 발송 명단 읽기 (⑬) — JSON / CSV 지원"""
    import csv as _csv
    rows = []
    if path.lower().endswith(".csv"):
        with open(path, newline="", encoding="utf-8-sig") as f:
            rows = list(_csv.DictReader(f))
    else:
        data = json.load(open(path, encoding="utf-8"))
        if isinstance(data, dict):
            for k in ("items", "rows", "data", "list"):
                if isinstance(data.get(k), list):
                    data = data[k]
                    break
        rows = data if isinstance(data, list) else []
    return {"groups": {"명단": rows}, "rows": rows, "path": path}


def pf_list_nonempty(ctx):
    if not ctx["rows"]:
        return [("명단", "발송 명단이 0건입니다")]
    return []


def pf_list_required(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        nm = r.get("nm") or r.get("상호") or r.get("name") or ""
        biz = r.get("biz") or r.get("사업자번호") or ""
        rep = r.get("rep") or r.get("대표자") or ""
        ad = r.get("ad") or r.get("지역") or r.get("addr") or ""
        if not nm or not biz or not rep or not ad:
            bad.append(f"{i}행({nm or '상호없음'})")
    return [("명단", f"필수칸 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def pf_list_bizfmt(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        biz = str(r.get("biz") or r.get("사업자번호") or "").strip()
        if not re.match(r"^\d{3}-\d{2}-\d{5}$", biz):
            bad.append(f"{i}행({biz})")
    return [("명단", f"사업자번호 형식 이상 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def pf_list_noDeny(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        hf = str(r.get("hf") or r.get("휴폐업") or "")
        memo = str(r.get("memo") or r.get("비고") or r.get("최근메모") or "")
        deny = r.get("deny") or r.get("optout") or r.get("수신거부")
        if deny in (True, "Y", "y", "1", 1) or any(w in hf for w in ("휴업", "폐업")) or any(w in memo for w in ("수신거부", "발송 금지", "발송금지")):
            bad.append(f"{i}행({r.get('nm') or r.get('상호') or ''})")
    return [("명단", f"발송 금지 대상 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def pf_list_noDup(ctx):
    seen, dups = set(), []
    for r in ctx["rows"]:
        biz = str(r.get("biz") or r.get("사업자번호") or "").strip()
        if biz in seen:
            dups.append(biz)
        seen.add(biz)
    return [("명단", f"사업자번호 중복 {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


def load_contact_list(path):
    """고객 연락처 추출 명단 읽기 (⑭)"""
    with open(path, encoding="utf-8") as f:
        lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    return {"groups": {"연락처": lines}, "lines": lines, "path": path}


def ct_nonempty(ctx):
    if not ctx["lines"]:
        return [("연락처", "연락처 명단이 0건입니다")]
    return []


def ct_phonefmt(ctx):
    bad = []
    for i, ln in enumerate(ctx["lines"], 1):
        if not re.search(r"010-\d{4}-\d{4}", ln):
            bad.append(f"{i}행({ln[:20]})")
    return [("연락처", f"전화번호 하이픈 형식 이상 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def ct_noExcluded(ctx):
    bad = []
    for i, ln in enumerate(ctx["lines"], 1):
        name_part = re.sub(r"010-\d{4}-\d{4}", "", ln).strip()
        if "@" in name_part or re.search(r"(^|\s)[Xx×](\s|$)", name_part):
            bad.append(f"{i}행({name_part[:20]})")
    return [("연락처", f"제외 대상 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def ct_hasCase(ctx):
    bad = []
    for i, ln in enumerate(ctx["lines"], 1):
        if not re.search(r"M\d+-\d+\.\d+", ln):
            bad.append(f"{i}행({ln[:20]})")
    return [("연락처", f"M사건 표기 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def ct_noDup(ctx):
    seen, dups = set(), []
    for ln in ctx["lines"]:
        m = re.search(r"010-\d{4}-\d{4}", ln)
        ph = m.group(0) if m else ln
        if ph in seen:
            dups.append(ph)
        seen.add(ph)
    return [("연락처", f"전화번호 중복 {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


def _extract_js_literal(html, var_name):
    import re as _re
    m = _re.search(rf'(?:var|let|const)\s+{_re.escape(var_name)}\s*=\s*([\[\{{])', html)
    if not m:
        return None
    s = m.start(1)
    open_ch = html[s]
    close_ch = ']' if open_ch == '[' else '}'
    depth, in_str, esc = 0, None, False
    for i in range(s, len(html)):
        c = html[i]
        if in_str:
            if esc:
                esc = False
            elif c == '\\\\':
                esc = True
            elif c == in_str:
                in_str = None
        else:
            if c in ('"', "'", '`'):
                in_str = c
            elif c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    return html[s:i+1]
    return None


def _eval_js_var(pg, html, var_name):
    lit = _extract_js_literal(html, var_name)
    if not lit:
        return None
    return pg.evaluate('(s) => JSON.parse(JSON.stringify((new Function("M", "CASE", "return (" + s + ")"))((x) => String(x == null ? "" : x), {bidPrice:100000000,appraisal:100000000,minPrice:80000000,firstPrice:80000000})))', lit)


def load_qna(path):
    """질의응답 문항 읽기 (⑮) — owner-sample.html 또는 Q&A JSON"""
    if path.lower().endswith(".json"):
        arr = json.load(open(path, encoding="utf-8"))
        items = arr if isinstance(arr, list) else []
    else:
        html = open(path, encoding="utf-8").read()
        pg = _get_page(path)
        items = []
        for k in ("QA", "QNA", "QNA1", "QNA2", "QNA3", "FAQ"):
            val = _eval_js_var(pg, html, k)
            if isinstance(val, list):
                items.extend(val)
        if not items:
            # 2026-12-24 faq-data.js 공통 통합 — 화면이 실제로 읽어 쓴 질문 목록으로 잰다
            try:
                val = pg.evaluate("() => (window.FAQ_DATA && Array.isArray(window.FAQ_DATA.items)) ? window.FAQ_DATA.items : null")
                if isinstance(val, list):
                    items.extend(val)
            except Exception:
                pass
    return {"groups": {"질의응답": items}, "items": items, "path": path}


def qna_hasItems(ctx):
    n = len(ctx["items"])
    if n < 200:
        return [("질의응답", f"Q&A 문항이 200개 미만입니다 ({n}개)")]
    return []


def qna_noBlank(ctx):
    bad = []
    for i, r in enumerate(ctx["items"], 1):
        a = r.get("a")
        a_ok = bool(a) if isinstance(a, list) else bool(str(a or "").strip())
        if not str(r.get("q") or "").strip() or not a_ok:
            bad.append(str(r.get("id") or f"{i}번"))
    return [("질의응답", f"질문·답변 빈칸 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def qna_hasSrc(ctx):
    bad = []
    for i, r in enumerate(ctx["items"], 1):
        if "sec" in r and not str(r.get("src") or "").strip():
            bad.append(str(r.get("id") or f"{i}번"))
    return [("질의응답", f"출처(src) 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def qna_noDup(ctx):
    seen, dups = set(), []
    for r in ctx["items"]:
        k = str(r.get("id") or r.get("q") or "")
        if k in seen:
            dups.append(k)
        seen.add(k)
    return [("질의응답", f"중복 문항 ID {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


def qna_noBroken(ctx):
    bad = []
    for i, r in enumerate(ctx["items"], 1):
        txt = f"{r.get('q','')} {r.get('a','')} {r.get('sec','')}"
        if any(w in txt for w in ("undefined", "NaN", "[object Object]")):
            bad.append(str(r.get("id") or f"{i}번"))
    return [("질의응답", f"깨진 값 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def load_reauction(path):
    """재경매·상담 대조 색인 읽기 (⑯)"""
    html = open(path, encoding="utf-8").read()
    pg = _get_page(path)
    rows = []
    for k in ("RAW", "RAW_D1", "PRE_RAW", "DATA"):
        d = _eval_js_var(pg, html, k)
        if isinstance(d, list):
            for r in d:
                rows.append({"dt": str(r.get("sellDate") or r.get("dt") or ""), "crt": r.get("crt") or r.get("court") or "", "cs": r.get("cs") or r.get("case") or r.get("caseNo") or "", "ggi": r.get("ggi") or "", "code": r.get("code") or "", "memo": r.get("memo") or ""})
        elif isinstance(d, dict):
            for dt, arr in d.items():
                if isinstance(arr, list):
                    for r in arr:
                        rows.append({"dt": dt, "crt": r.get("crt") or r.get("court") or "", "cs": r.get("cs") or r.get("case") or r.get("caseNo") or "", "ggi": r.get("ggi") or "", "code": r.get("code") or "", "memo": r.get("memo") or ""})
    return {"groups": {"색인": rows}, "rows": rows, "path": path}


def re_hasData(ctx):
    if not ctx["rows"]:
        return [("색인", "대조할 DM 사건 목록이 0건입니다")]
    return []


def re_keyValid(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        if not str(r.get("crt") or "").strip() or not str(r.get("cs") or "").strip():
            bad.append(f"{i}행({r.get('dt','')})")
    return [("색인", f"법원·사건번호 키 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def re_noBroken(ctx):
    bad = []
    for i, r in enumerate(ctx["rows"], 1):
        txt = f"{r.get('crt','')} {r.get('cs','')} {r.get('memo','')}"
        if any(w in txt for w in ("undefined", "NaN", "null")):
            bad.append(f"{i}행({r.get('cs','')})")
    return [("색인", f"깨진 값 포함 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def load_print_archive(path):
    """인쇄 기록·영구 색인 읽기 (⑰)"""
    html = open(path, encoding="utf-8").read()
    pg = _get_page(path)
    arch = _eval_js_var(pg, html, "ARCHIVE_SEARCH") or {}
    items = []
    if isinstance(arch, dict):
        for dt, arr in arch.items():
            if isinstance(arr, list):
                for x in arr:
                    items.append({"dt": dt, "k": x.get("k", ""), "crt": x.get("crt", ""), "cs": x.get("cs", ""), "code": x.get("code", "")})
    info = {
        "dates": list(arch.keys()) if isinstance(arch, dict) else [],
        "items": items,
        "hasPrintKey": "V33_PRINT_KEY" in html or "PRINTED" in html,
        "hasPrintFn": "printSelected" in html or "v33SavePrint" in html or "V33_PRINT_KEY" in html,
    }
    return {"groups": {"영구색인": items}, "info": info, "path": path}


def pa_hasArchive(ctx):
    if not ctx["info"]["items"]:
        return [("영구색인", "5일 밖 영구 색인(ARCHIVE_SEARCH)이 비어 있습니다")]
    return []


def pa_fields(ctx):
    bad = []
    for i, x in enumerate(ctx["info"]["items"], 1):
        if not x["crt"] or not x["cs"] or not x["code"]:
            bad.append(f"{i}행({x['dt']}:{x['cs']})")
    return [("영구색인", f"필수 칸 누락 {len(bad)}건: {', '.join(bad[:5])}")] if bad else []


def pa_noDupCode(ctx):
    seen, dups = set(), []
    for x in ctx["info"]["items"]:
        c = str(x["code"])
        if c in seen:
            dups.append(c)
        seen.add(c)
    return [("영구색인", f"고유번호(code) 중복 {len(dups)}건: {', '.join(dups[:5])}")] if dups else []


def pa_printHook(ctx):
    if not ctx["info"]["hasPrintKey"] and not ctx["info"]["hasPrintFn"]:
        return [("영구색인", "인쇄 기록 저장소(V33_PRINT_KEY/PRINTED)가 없습니다")]
    return []


def proof_pdf(ctx):
    """견본 PDF — 1장, 글꼴이 모두 바탕(세리프), 한글 본문이 들어 있는지.

    2026-12-15: 견본 PDF·PNG 는 «나가는 파일»이라 보내기 전에 검사한다.
    크로미움에 한글 글꼴 설정이 없으면 비트맵 글꼴(Type3)로 찍혀 글꼴 이름이 사라지므로
    그 경우도 여기서 막는다.
    """
    path = ctx["path"]
    if not path.lower().endswith(".pdf"):
        return []
    try:
        import fitz
    except Exception:
        try:
            import pymupdf as fitz
        except Exception:
            return [("전체", "PDF를 읽을 도구(PyMuPDF)가 없습니다")]
    try:
        d = fitz.open(path)
    except Exception as e:
        return [("전체", "PDF를 열지 못함: %s" % e)]
    out = []
    if len(d) != 1:
        out.append(("전체", "장수가 1장이 아님(%d장)" % len(d)))
    fonts = [f[3] or "" for f in d[0].get_fonts()]
    named = sorted({f.split("+")[-1] for f in fonts if f})
    # Type3 는 크로미움이 글자에 테두리(-webkit-text-stroke)를 줄 때 쓰는 «글자 모양 그리기»라
    # 정상이다(모양은 같은 글꼴의 윤곽선). 다만 이름 있는 글꼴이 하나도 없으면
    # 한글 글꼴을 못 찾아 비트맵으로 떨어진 것이므로 막는다.
    if not named:
        out.append(("전체", "이름 있는 글꼴이 하나도 없음 — 한글 글꼴이 안 잡혀 비트맵으로 찍힘"))
    gothic = [f for f in named if ("Sans" in f or "Gothic" in f or "Gulim" in f or "Dotum" in f)]
    if gothic:
        out.append(("전체", "고딕 글꼴로 찍힘: %s" % ", ".join(gothic)))
    if not any(("Serif" in f or "Batang" in f or "Myeongjo" in f or "BatangChe" in f) for f in named):
        out.append(("전체", "바탕(세리프) 글꼴이 없음 — 글꼴: %s" % (", ".join(named[:5]) or "없음")))
    txt = d[0].get_text()
    for need in ("경매", "대법원경매정보"):
        if need not in txt:
            out.append(("전체", "본문에 «%s» 없음" % need))
    return out


# ── 2026-12-16 2단계 — 구글 메모장 «고정» 규칙 14건을 실제 차단 검사로 ──────────
#  3행 말풍선·4행 박스줄·5행 가운데 정렬·11행 첫 칸 체크박스+번호·17행 원자료 발췌값
#  25행 코드 주석 0자·39행 고유번호 체계·44행 송달이의 표기·45행 «수정 중» 딱지
#  47행 신호등→자금→서류→작성 4단계·49행 검수 이미지 A4 가로·52행 정책자금 메뉴 연결
#  (21행 보관함·22행 반영 승인은 tools/rule_gate.py·memo_report_guard.py 에서 막는다)

RULE_TEMP_TEXT = ("임시 설명", "임시설명", "개발용", "안내 문구", "테스트용 문구",
                  "샘플 문구", "임시 문구", "임시로 넣", "개발 메모", "TODO", "FIXME")
RULE_DIRECTIVE = re.compile(r"(\bTODO\b|\bFIXME\b|\bXXX\b|\bHACK\b|@todo)", re.I)
CODE_RE = re.compile(r"^\d{5}(?:-\d{5}(?:-\d{3})?)?$")
#  고유번호 13자리 통일 (2026-12-16 사장님 확정 — 오늘 밤 23:30 작업분부터)
#  모양: [월2][DB고유번호3]-[날짜2][전체페이지3]-[해당페이지3]  예) 12003-11150-003 =숫자 13자리
#  신규 날짜 기준 — 경매개시일 open 2026-12-11 이후 · 낙찰 sellDate 2026-12-16 이후
#  그 이전에 이미 만든 건(경매개시일 12-10까지 700건·낙찰 12-15까지)은 소급해 막지 않는다.
CODE13_FROM = {"pre": "2026-12-11", "bid": "2026-12-16"}
CODE10_RE = re.compile(r"^\d{5}-\d{5}$")        # 데이터 칸 — 앞 10자리(월2+DB고유번호3-날짜2+전체페이지3)
CODE13_RE = re.compile(r"^\d{5}-\d{5}-\d{3}$")  # 인쇄면 — 13자리(끝에 해당페이지3)


def _own_page(path):
    """검사 전용 새 창 — 앞 검사가 만든 인쇄면(수백 장)이 쌓인 창을 쓰지 않는다."""
    _get_page(path)
    pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
    pg.goto("file://" + os.path.abspath(path), wait_until="load")
    pg.wait_for_timeout(150)
    return pg


def _dom_check(path, js, arg=None, tries=2):
    """새 창에서 재고 닫는다. 창이 죽으면 한 번 더 — 두 번 다 죽으면 None."""
    last = None
    for _ in range(tries):
        pg = None
        try:
            pg = _own_page(path)
            return pg.evaluate(js, arg) if arg is not None else pg.evaluate(js)
        except Exception as e:
            last = e
        finally:
            try:
                if pg is not None:
                    pg.close()
            except Exception:
                pass
    raise RuntimeError("화면을 띄우지 못함: %s" % last)


def _note(ctx, text):
    """검사가 «무엇을 몇 개 봤는지» 를 결과 위에 남긴다(0건 통과를 숨기지 않으려고)"""
    ctx.setdefault("_notes", []).append(text)


def ui_noTempText(ctx):
    """규칙 3 — 화면 본문에 사용법·설명 글씨를 박지 않고 말풍선(ⓘ·?)으로만 띄운다."""
    js = """(marks) => {
      const bad = [];
      const tips = document.querySelectorAll('[data-tip],[title]').length;
      const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      let n;
      while ((n = walk.nextNode())) {
        const t = (n.textContent || '').trim();
        if (t.length < 2) continue;
        const p = n.parentElement;
        if (!p || p.closest('script,style,noscript,template')) continue;
        if (p.closest('[data-tip],[title],.tip,.tip2,.tooltip,.pop,.bubble,[role=tooltip]')) continue;
        if (p.getClientRects().length === 0) continue;
        for (const m of marks) {
          if (t.includes(m)) { bad.push(t.slice(0, 50)); break; }
        }
      }
      return {n: bad.length, bad: bad.slice(0, 4), tips: tips};
    }"""
    r = _dom_check(ctx["path"], js, list(RULE_TEMP_TEXT))
    _note(ctx, "본문 설명 글씨 %d곳 · 말풍선(ⓘ·?) 요소 %d개" % (r["n"], r["tips"]))
    out = []
    if r["n"]:
        out.append(("전체", "본문에 설명 글씨 %d곳(말풍선 아님): %s" % (r["n"], " / ".join(r["bad"]))))
    return out


def ui_noBoxLines(ctx):
    """규칙 4 — 표의 맨 왼쪽·오른쪽 세로줄과 레코드 사이 가로줄을 긋지 않는다."""
    js = """() => {
      const o = {tables: 0, rows: 0, grid: 0, trline: 0, firstLeft: 0, recCell: 0, recs: 0, eg: []};
      document.querySelectorAll('table').forEach(t => {
        if (t.offsetParent === null) return;
        o.tables++;
        t.querySelectorAll('tr').forEach(tr => {
          const cs = Array.prototype.slice.call(tr.children);
          if (!cs.length) return;
          o.rows++;
          const s = getComputedStyle(tr);
          if (parseFloat(s.borderTopWidth) > 0 || parseFloat(s.borderBottomWidth) > 0) o.trline++;
          if (parseFloat(getComputedStyle(cs[0]).borderLeftWidth) > 0) o.firstLeft++;
          cs.forEach(c => {
            const g = getComputedStyle(c);
            if (parseFloat(g.borderLeftWidth) > 0 && parseFloat(g.borderRightWidth) > 0) {
              o.grid++;
              if (o.eg.length < 3) o.eg.push((c.className || c.tagName) + ' ' + g.borderLeftWidth + '/' + g.borderRightWidth);
            }
          });
        });
      });
      document.querySelectorAll('.rec').forEach(rec => {
        o.recs++;
        Array.prototype.forEach.call(rec.children, c => {
          if (!c.classList.contains('c')) return;
          const s = getComputedStyle(c);
          if (parseFloat(s.borderLeftWidth) > 0 || parseFloat(s.borderRightWidth) > 0) o.recCell++;
        });
      });
      return o;
    }"""
    r = _dom_check(ctx["path"], js)
    _note(ctx, "표 %d개 %d줄 · 레코드 %d줄 검사" % (r["tables"], r["rows"], r["recs"]))
    out = []
    if r["grid"]:
        out.append(("전체", "표 안에 좌우 세로줄을 함께 그은 칸 %d곳(칸이 상자로 갇힘): %s"
                    % (r["grid"], ", ".join(r["eg"]))))
    if r["trline"]:
        out.append(("전체", "레코드 사이 가로줄이 남은 줄 %d개" % r["trline"]))
    if r["firstLeft"]:
        out.append(("전체", "표 맨 왼쪽 세로줄이 남은 줄 %d개" % r["firstLeft"]))
    if r["recCell"]:
        out.append(("전체", "레코드 칸에 세로 테두리가 남은 칸 %d개" % r["recCell"]))
    return out


def ui_centerAlign(ctx):
    """규칙 5 — 표 머리글·칸 글자를 가로·세로 가운데. 왼쪽이어야 하는 칸은 이름표(lft·rgt)로 밝힌다."""
    js = """() => {
      const o = {tables: 0, cells: 0, axes: 0, th: 0, num: 0, vaMix: 0, cell: 0, eg: []};
      const NAMED = ['lft', 'rgt', 'lf', 'rs', 'txcell'];   /* txcell = 상담 메모 칸(왼쪽 정렬이 규격) */
      document.querySelectorAll('table').forEach(t => {
        if (t.offsetParent === null) return;
        o.tables++;
        const va = new Set();
        t.querySelectorAll('th').forEach(th => {
          o.axes++;
          if (getComputedStyle(th).textAlign !== 'center') {
            o.th++;
            if (o.eg.length < 3) o.eg.push('머리글 «' + (th.innerText || '').slice(0, 8) + '»');
          }
        });
        t.querySelectorAll('td,th').forEach(c => {
          o.cells++;
          va.add(getComputedStyle(c).verticalAlign);
          if (c.classList.contains('cbno') || c.classList.contains('num') || c.querySelector(':scope > .no')) {
            if (getComputedStyle(c).textAlign !== 'center') o.num++;
          }
        });
        if (va.size > 1) {
          o.vaMix++;
          if (o.eg.length < 3) o.eg.push('세로 정렬 섞임 ' + Array.from(va).join('/'));
        }
      });
      document.querySelectorAll('.rec').forEach(rec => {
        Array.prototype.forEach.call(rec.children, c => {
          if (!c.classList.contains('c')) return;
          o.axes++;
          const s = getComputedStyle(c);
          const named = NAMED.some(k => c.classList.contains(k));
          if (s.alignItems !== 'center') o.cell++;
          if (!named && s.justifyContent !== 'center') {
            o.cell++;
            if (o.eg.length < 3) o.eg.push((c.className || '칸') + ' ' + s.justifyContent);
          }
        });
      });
      return o;
    }"""
    r = _dom_check(ctx["path"], js)
    _note(ctx, "정렬 검사 — 표 %d개 %d칸 · 레코드 칸 포함 %d곳" % (r["tables"], r["cells"], r["axes"]))
    out = []
    if r["th"]:
        out.append(("전체", "가운데가 아닌 표 머리글 %d개: %s" % (r["th"], ", ".join(r["eg"]))))
    if r["num"]:
        out.append(("전체", "번호 칸이 가운데가 아님 %d개" % r["num"]))
    if r["vaMix"]:
        out.append(("전체", "한 표 안에서 세로 정렬이 섞인 표 %d개" % r["vaMix"]))
    if r["cell"]:
        out.append(("전체", "가운데가 아니면서 이름표(lft·rgt)도 없는 칸 %d곳: %s"
                    % (r["cell"], ", ".join(r["eg"]))))
    return out


def ui_firstCellCheckNum(ctx):
    """규칙 11 — 목록 표 첫 칸은 «체크박스+번호»(번호 없는 화면은 체크박스)로 둔다."""
    js = """() => {
      const o = {tables: 0, rows: 0, recs: 0, missCb: 0, missNo: 0, recMiss: 0, eg: []};
      document.querySelectorAll('table').forEach(t => {
        if (t.offsetParent === null) return;
        o.tables++;
        t.querySelectorAll('tbody tr').forEach(tr => {
          const cs = Array.prototype.slice.call(tr.children);
          if (!cs.length) return;
          const c0 = cs[0];
          const txt = (c0.innerText || '').trim();
          if (!txt || c0.classList.contains('blank')) return;
          o.rows++;
          const cb = c0.querySelector('input[type=checkbox], .chk, [role=checkbox]');
          const no = c0.querySelector('.no, .num');
          if (!cb) { o.missCb++; if (o.eg.length < 3) o.eg.push('«' + txt.slice(0, 12) + '»'); }
          if (!no || !/[0-9]/.test(no.textContent || '')) o.missNo++;
        });
      });
      document.querySelectorAll('.rec').forEach(rec => {
        const c0 = rec.firstElementChild;
        if (!c0 || !c0.classList.contains('c')) return;
        o.recs++;
        const cb = c0.querySelector('input[type=checkbox], .chk, [role=checkbox]');
        const no = c0.querySelector('.num, .no');
        if (!cb || !no || !/[0-9]/.test(no.textContent || '')) {
          o.recMiss++;
          if (o.eg.length < 3) o.eg.push('«' + (c0.innerText || '').slice(0, 12) + '»');
        }
      });
      return o;
    }"""
    r = _dom_check(ctx["path"], js)
    _note(ctx, "첫 칸 검사 — 표 %d개 %d줄 · 레코드 %d줄" % (r["tables"], r["rows"], r["recs"]))
    out = []
    if r["missCb"]:
        out.append(("전체", "첫 칸에 체크박스가 없는 줄 %d개: %s" % (r["missCb"], ", ".join(r["eg"]))))
    if r["missNo"]:
        out.append(("전체", "첫 칸에 번호가 없는 줄 %d개" % r["missNo"]))
    if r["recMiss"]:
        out.append(("전체", "레코드 첫 칸에 «체크박스+번호»가 없는 줄 %d개: %s"
                    % (r["recMiss"], ", ".join(r["eg"]))))
    return out


def raw_bid_excerpts(ctx):
    """규칙 17 — 무거운 원문은 지우되 발췌값 4종(송달 판정·면적·청구금액·용도지역)은 살린다."""
    rows = ctx["rows"]
    no_use, no_amt, no_area, no_zone, no_sent, heavy = [], [], [], [], [], []
    SKIP = ("선박", "어업권", "차량", "광업권")

    def _zone_kept(r):
        for b in (r.get("bot") or {}).get("detailBoard") or []:
            if isinstance(b, dict) and "zoneDescs" in b:
                return True
        return False

    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            continue
        tag = "%d행(%s)" % (i, r.get("cs") or r.get("id") or "")
        ext = r.get("ext") if isinstance(r.get("ext"), dict) else {}
        u = str(ext.get("usage") or "").strip()
        if "usage" not in ext or not u:
            no_use.append(tag)
        if not str(ext.get("claimAmt") or "").strip():
            no_amt.append(tag)
        if u not in SKIP:
            if "landArea" not in ext and "buildingArea" not in ext:
                no_area.append(tag)
            elif not _zone_kept(r):
                no_zone.append(tag)
        if "sentInfos" not in ((r.get("ship") or {}) if isinstance(r.get("ship"), dict) else {}):
            no_sent.append(tag)
        for k, v in r.items():
            if isinstance(v, str) and len(v) > 2000 and "<" in v and ">" in v:
                heavy.append(tag + ":" + k)
                break
    _note(ctx, "원자료 %d건 — 발췌값 4종(용도·청구금액·면적·용도지역)과 송달 판정 근거를 봄" % len(rows))
    out = []
    if no_use:
        out.append(("수집", "발췌값 «용도» 빠짐 %d건: %s" % (len(no_use), ", ".join(no_use[:5]))))
    if no_amt:
        out.append(("수집", "발췌값 «청구금액» 빠짐 %d건: %s" % (len(no_amt), ", ".join(no_amt[:5]))))
    if no_area:
        out.append(("수집", "발췌값 «건물·토지 면적» 빠짐 %d건: %s" % (len(no_area), ", ".join(no_area[:5]))))
    if no_zone:
        out.append(("수집", "발췌값 «용도지역(zoneDescs)» 빠짐 %d건: %s" % (len(no_zone), ", ".join(no_zone[:5]))))
    if no_sent:
        out.append(("수집", "송달이의 판정 근거(sentInfos) 빠짐 %d건: %s"
                    % (len(no_sent), ", ".join(no_sent[:5]))))
    if heavy:
        out.append(("수집", "무거운 원문(HTML 덩어리)이 남음 %d건: %s" % (len(heavy), ", ".join(heavy[:5]))))
    return out


def pf_fourSteps(ctx):
    """규칙 47 — 신호등 → 정책자금 종류 → 필요 서류 → 서류 작성 4단계가 실제로 이어지는지."""
    pg = _own_page(ctx["path"])
    out = []

    def _set_f(key, val):
        """검색 조건을 바꾼다 — 화면에서 직접 고르는 것과 같은 change 를 보낸다."""
        pg.evaluate("""(a) => {
          const s = document.getElementById('f-' + a[0]);
          if (!s) return;
          s.value = a[1];
          s.dispatchEvent(new Event('change', {bubbles: true}));
        }""", [key, val])
        pg.wait_for_timeout(50)

    try:
        pg.evaluate("() => { const m = document.getElementById('modal'); if (m) { m.hidden = true; m.innerHTML = ''; } }")
        pg.click('[data-tab="search"]')
        pg.wait_for_timeout(40)
    except Exception:
        pass
    opts = pg.evaluate("""() => {
      const g = (id) => { const s = document.getElementById(id);
        return s ? Array.prototype.map.call(s.options, function (o) { return o.value + '|' + o.textContent; }) : null; };
      return {sig: g('f-sig'), fund: g('f-fund')};
    }""")
    sig = opts.get("sig") or []
    fund = opts.get("fund") or []
    if [x.split("|")[0] for x in sig] != ["", "ok", "hold", "no"]:
        out.append(("①신호등", "신호등 조건(가능·애매·불가)이 없음: %s" % (sig or "없음")))
    if len(fund) < 8:
        out.append(("②자금", "가능자금 종류 조건이 %d개뿐 (8개여야 함)" % len(fund)))
    # ① → 목록: 신호등을 «불가»로 걸면 불가 줄만 남는지
    if sig:
        try:
            _set_f("sig", "no")
            d = pg.evaluate("""() => {
              const rs = Array.prototype.slice.call(document.querySelectorAll('#rows-s .rec'));
              const kinds = {};
              rs.forEach(function (r) {
                const dot = r.querySelector('.dot');
                const k = dot ? dot.className.replace('dot', '').trim() : 'none';
                kinds[k] = (kinds[k] || 0) + 1;
              });
              return {n: rs.length, kinds: kinds};
            }""")
            if d["n"] < 1:
                out.append(("①신호등", "«불가»로 걸었더니 남는 줄이 0개 — 신호등이 목록에 연결되지 않음"))
            elif list(d["kinds"].keys()) != ["no"] or d["kinds"].get("no", 0) != d["n"]:
                out.append(("①신호등", "«불가»로 걸었는데 다른 신호등 줄이 섞임: %s" % d["kinds"]))
        finally:
            _set_f("sig", "")
    # ② → 목록: 가능자금을 «노란우산»으로 걸면 그 줄만 남는지
    if len(fund) >= 8:
        try:
            _set_f("fund", "노란우산")
            d = pg.evaluate("""() => {
              const rs = Array.prototype.slice.call(document.querySelectorAll('#rows-s .rec'));
              let bad = 0;
              rs.forEach(function (r) {
                const cs = Array.prototype.slice.call(r.children).filter(function (c) { return c.classList.contains('c'); });
                const txt = (cs[4] ? cs[4].textContent : '').trim();
                if (txt.indexOf('노란우산') !== 0) bad++;
              });
              return {n: rs.length, bad: bad};
            }""")
            if d["n"] < 1:
                out.append(("②자금", "«노란우산»으로 걸었더니 남는 줄이 0개 — 자금 종류가 목록에 연결되지 않음"))
            elif d["bad"]:
                out.append(("②자금", "«노란우산»으로 걸었는데 다른 자금 줄이 %d개 섞임" % d["bad"]))
        finally:
            _set_f("fund", "")
    # ③ 필요 서류 — 업체를 눌러 펼친 카드에 «제출 서류 현황» 세 줄이 있어야 한다
    try:
        pg.click("#rows-s .rec:nth-child(2) .nm")
        pg.wait_for_timeout(60)
        card = pg.evaluate("""() => {
          const c = document.querySelector('#rows-s .rec.open .cardx') || document.querySelector('.cardx');
          if (!c) return null;
          const docs = Array.prototype.map.call(c.querySelectorAll('.cxdocs .xrow2'),
            function (e) { return (e.querySelector('b') || {}).textContent || ''; });
          return {docs: docs, hasHeading: (c.innerText || '').indexOf('제출 서류') >= 0};
        }""")
        if not card:
            out.append(("③서류", "업체를 눌러도 카드가 안 열려 제출 서류 단계가 없음"))
        else:
            need = ["재무제표", "사업자등록증", "납세증명서"]
            miss = [n for n in need if n not in card["docs"]]
            if miss or not card["hasHeading"]:
                out.append(("③서류", "카드의 «제출 서류 현황»이 빠짐: %s"
                            % (", ".join(miss) or card["docs"])))
        pg.click("#rows-s .rec:nth-child(2) .nm")
        pg.wait_for_timeout(30)
    except Exception as e:
        out.append(("③서류", "업체 카드를 여는 데 실패: %s" % e))
    # ④ 서류 작성 — 화면에 있으면 눌러서 실제로 이어져야 한다(아직 없으면 pf_planStage 가 경고로 알린다)
    st = pg.evaluate("""() => {
      const els = Array.prototype.slice.call(document.querySelectorAll('[data-act="plan"],#doc-write,.docwrite,[data-act="write"]'));
      const dead = els.filter(function (e) {
        const h = e.getAttribute('href');
        return h === '#' || (e.tagName === 'A' && !h);
      });
      return {n: els.length, dead: dead.length};
    }""")
    if st["n"] and st["dead"]:
        out.append(("④작성", "서류 작성 단추가 죽은 링크(#)임 %d개" % st["dead"]))
    try:
        pg.close()
    except Exception:
        pass
    return out


def pf_planStage(ctx):
    """규칙 47의 4단계(서류 자동 작성)가 아직 화면에 없으면 «경고»로 계속 알린다."""
    n = _dom_check(ctx["path"], """() => document.querySelectorAll('[data-act="plan"],#doc-write,.docwrite').length""")
    if n:
        return []
    return [("④작성", "서류 자동 작성(사업계획서) 단계가 아직 화면에 없습니다 — 4단계 중 3단계까지만 이어져 있음")]


def pf_menuLive(ctx):
    """규칙 52 — «작업중» 메뉴의 정책자금 칸이 죽은 링크가 아니라 실제 화면으로 가는지."""
    #  2026-12-18: 이 상자에서는 사이트가 pv-deploy/ 안에 있고, 깃허브 액션(저장소 뿌리)에서는
    #  파일이 곷바로 뿌리에 있다. 두 가지 다 찾아보게 한다(이 상자 동작은 그대로).
    _site_dir = os.path.join(_ROOT, "pv-deploy")
    if not os.path.isdir(_site_dir):
        _site_dir = _ROOT
    site = os.path.join(_site_dir, "index.html")
    target = os.path.join(_site_dir, "policy-fund-b2b.html")
    out = []
    if not os.path.exists(site):
        return [("메뉴", "사이트 화면(index.html)이 없어 메뉴 연결을 확인할 수 없음")]
    if not os.path.exists(target):
        return [("메뉴", "정책자금 화면 파일이 없음: %s" % os.path.basename(target))]
    _get_page(site)
    pg = _BROWSER.new_page()
    try:
        pg.goto("file://" + site, wait_until="load")
        pg.wait_for_timeout(110)
        d = pg.evaluate("""() => {
          const b = document.getElementById('v25-policy-open');
          if (!b) return {btn: false};
          const oc = b.getAttribute('onclick') || '';
          try { b.click(); } catch (e) { }
          const scr = document.getElementById('policy_fund_screen');
          const fr = document.getElementById('policy_fund_frame');
          return {btn: true, onclick: oc,
                  shown: scr ? getComputedStyle(scr).display !== 'none' : false,
                  src: fr ? (fr.getAttribute('src') || '') : '',
                  srcdoc: fr ? !!fr.getAttribute('srcdoc') : false,
                  fn: typeof window.v25PolicyOpen};
        }""")
        if not d.get("btn"):
            return [("메뉴", "«작업중» 메뉴에 정책자금 칸(#v25-policy-open)이 없음")]
        if d["onclick"].strip() in ("", "#") or d["fn"] != "function":
            out.append(("메뉴", "정책자금 칸이 죽은 링크(onclick=%r)" % d["onclick"]))
        if not d["shown"]:
            out.append(("메뉴", "정책자금 칸을 눌러도 화면이 열리지 않음"))
        if os.path.basename(d["src"]) != "policy-fund-b2b.html":
            out.append(("메뉴", "칸이 실제 화면이 아닌 곳을 가리킴(src=%r)" % d["src"]))
        if d["srcdoc"]:
            out.append(("메뉴", "미리보기 복사본(srcdoc)으로 띄움 — 파일 직접 불러오기가 아님"))
    finally:
        pg.close()
    return out


def _comments_in(html):
    """주석만 뽑는다 — accept="image/*" 같은 «/*» 를 주석으로 잘못 읽지 않게
    <!-- --> 는 본문에서, /* */ 와 // 는 script·style 안에서만 본다.
    블록 주석은 «앞 글자가 따옴표·글자면» 주석이 아니라 문자열 속 기호로 본다."""
    found = []

    def _take(m):
        found.append(("html", m.group(1)))
        return ""

    body = re.sub(r"<!--([\s\S]*?)-->", _take, html)
    for m in re.finditer(r"<(script|style)\b[^>]*>([\s\S]*?)</\1>", body, re.I):
        inner = m.group(2)
        i = 0
        while True:
            k = inner.find("/*", i)
            if k < 0:
                break
            j = k - 1
            while j >= 0 and inner[j] in " \t\r\n":
                j -= 1
            ok = j < 0 or inner[j] in ";{})(=,+:"
            if not ok:
                i = k + 2
                continue
            e = inner.find("*/", k + 2)
            if e < 0:
                break
            found.append(("js", inner[k + 2:e]))
            i = e + 2
        for c in re.finditer(r"(?m)^\s*//(.*)$", inner):
            found.append(("js", c.group(1)))
    return found


def dm_commentZero(ctx):
    """규칙 25 — 코드 주석에 지시·할 일을 넣지 않는다(글자 수·개수를 숫자로 남긴다)."""
    try:
        txt = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception as e:
        return [("전체", "파일을 읽지 못함: %s" % e)]
    cms = _comments_in(txt)
    chars = sum(len(re.sub(r"\s", "", c)) for _, c in cms)
    bad = [(k, re.sub(r"\s+", " ", c).strip()[:60]) for k, c in cms if RULE_DIRECTIVE.search(c)]
    _note(ctx, "코드 주석: %d개 / %d자 — 지시·할 일 주석 %d건" % (len(cms), chars, len(bad)))
    out = []
    if bad:
        out.append(("전체", "지시·할 일 주석(TODO·FIXME·XXX·HACK)이 %d개 남음: %s"
                    % (len(bad), " / ".join(b[1] for b in bad[:3]))))
    return out


def _code_date(it, keys):
    for k in keys:
        v = str(it.get(k) or "").strip()
        m = re.match(r"^(\d{4})[.\-](\d{2})[.\-](\d{2})$", v)
        if m:
            return m.group(2), m.group(3)
    return None, None


def _d8(v):
    """2026.12.11 · 2026-12-11 · 20261211 → 2026-12-11 (못 읽으면 빈 값)"""
    s = re.sub(r"[^0-9]", "", str(v or ""))
    return "%s-%s-%s" % (s[0:4], s[4:6], s[6:8]) if len(s) >= 8 else ""


def _printed_codes(ctx):
    """인쇄면에 실제로 찍히는 고유번호 — 화면이 쓰는 함수(v50Stamp)로 그대로 계산한다.

    데이터에 적힌 값이 아니라 «찍혀 나가는 값»을 재기 위한 것이라, 화면 함수를 부른다.
    돌려주는 것: [{"code": 적힌 값, "date": 그 건의 기준날짜, "printed": 인쇄면에 찍히는 값}] — 중복은 뺀다.
    """
    if ctx.get("mode") == "bid":
        js = """() => {
          const a = (typeof RAW !== 'undefined' && Array.isArray(RAW)) ? RAW : [];
          const b = (typeof RAW_D1 !== 'undefined' && Array.isArray(RAW_D1)) ? RAW_D1 : [];
          const c = [];
          try {
            if (typeof RAW_DAYS !== 'undefined' && RAW_DAYS) {
              Object.keys(RAW_DAYS).forEach(function(k){ (RAW_DAYS[k] || []).forEach(function(it){ c.push(it); }); });
            }
          } catch (e) { }
          const all = [], seen = {};
          a.concat(b).concat(c).forEach(function(it){
            const id = String(it.court || '') + '|' + String(it.case || '') + '|' + String(it.code || '');
            if (seen[id]) return;
            seen[id] = 1; all.push(it);
          });
          const total = all.length;
          return all.map(function(it, i){
            const k = (typeof v50Kind === 'function') ? v50Kind(it) : 'post';
            const pv = (typeof v50Stamp === 'function') ? v50Stamp(it, k, i + 1, total) : String(it.code || '');
            return {code: String(it.code || ''), date: String(it.sellDate || ''), printed: String(pv),
                    case: String(it.case || it.caseDisp || '')};
          });
        }"""
    else:
        js = """() => {
          const list = (typeof PRE_ITEMS !== 'undefined' && PRE_ITEMS && PRE_ITEMS.length)
            ? PRE_ITEMS : (typeof buildPreItems === 'function' ? buildPreItems() : []);
          const total = list.length;
          return list.map(function(it, i){
            const k = (typeof v50Kind === 'function') ? v50Kind(it) : 'pre';
            const pv = (typeof v50Stamp === 'function') ? v50Stamp(it, k, i + 1, total) : String(it.code || '');
            return {code: String(it.code || ''), date: String(it.openDate || it.open || ''), printed: String(pv),
                    case: String(it.case || it.caseDisp || '')};
          });
        }"""
    try:
        # 앞 검사가 수백 장의 인쇄면을 만든 창은 무거워 죽을 수 있어, 이 검사만의 새 창에서 잰다
        r = _dom_check(ctx["path"], js)
    except Exception as e:
        _note(ctx, "인쇄면 고유번호를 읽지 못했습니다: %s" % e)
        return []
    return [x for x in (r or []) if isinstance(x, dict)]


def codeScheme(ctx):
    """규칙 39 — 고유번호 13자리 통일 (2026-12-16 사장님 확정 — A안).

    번호 두 칸을 따로 잰다.
      · 데이터 칸(code) — 신규 날짜 건은 «앞 10자리» [월2][DB고유번호3]-[날짜2][전체페이지3] 이어야 한다.
        IF (숫자 자릿수 != 10) → 차단.  5자리·8자리·13자리·빈칸 모두 같은 IF 하나로 막는다.
      · 인쇄면(v50Stamp가 찍는 값) — «13자리» [앞10자리]-[해당페이지3] 이어야 한다.
        IF (숫자 자릿수 != 13) → 차단.
    신규 날짜: 경매개시일 open 2026-12-11 이후 · 낙찰 sellDate 2026-12-16 이후(=오늘 밤 23:30 작업분부터)
    신규 날짜 이전 건(경매개시일 12-10까지 700건·낙찰 12-15까지)은 예전 규칙 그대로 둔다.
    """
    items = ctx.get("items") or []
    mode = "bid" if ctx.get("mode") == "bid" else "pre"
    keys = ("sellDate",) if mode == "bid" else ("open", "openDate", "sellDate")
    from_day = CODE13_FROM[mode]
    printed = _printed_codes(ctx)
    blank, shape, datebad, dup = [], [], [], {}
    n5 = n10 = n13 = nother = 0
    #  ① 적힌 값 자체 검사 (빈칸·모양·날짜자리·중복)
    for it in items:
        c = str(it.get("code") or "").strip()
        if not c:
            blank.append(it.get("case") or "(사건번호 없음)")
            continue
        if not CODE_RE.match(c):
            shape.append(c)
            continue
        d8 = ""
        for k in keys:
            if str(it.get(k) or "").strip():
                d8 = _d8(it.get(k))
                break
        if d8 and len(c) > 5 and (c[0:2] != d8[5:7] or c[6:8] != d8[8:10]):
            datebad.append("%s(기일 %s)" % (c, d8))
        dup[c] = dup.get(c, 0) + 1
    #  ② IF 13자리 — 신규 날짜 건은 숫자가 13자리가 아니면 차단.
    #     적힌 값과 인쇄면에 찍히는 값을 같이 재고, 그 건은 사건번호로 보여 준다(보기와 같은 말로).
    newday = p13 = 0
    databad, prbad = [], []
    rows = printed or [{"code": str(it.get("code") or ""),
                        "date": next((str(it.get(k) or "") for k in keys if str(it.get(k) or "").strip()), ""),
                        "case": it.get("case") or ""} for it in items]
    for r in rows:
        c = str(r.get("code") or "").strip()
        dg = re.sub(r"[^0-9]", "", c)
        if len(dg) == 5:
            n5 += 1
        elif len(dg) == 10:
            n10 += 1
        elif len(dg) == 13:
            n13 += 1
        else:
            nother += 1
        d8 = _d8(r.get("date"))
        if not d8 or d8 < from_day:
            continue
        newday += 1
        #  데이터 칸 — 앞 10자리(월2+DB고유번호3-날짜2+전체페이지3)만 통과
        if len(dg) == 10 and CODE10_RE.match(c):
            p13 += 1
        else:
            databad.append("%s %s(%s · %d자리)"
                           % (r.get("case") or "", c, d8, len(dg)))
        #  인쇄면 — 13자리(끝 -해당페이지3 포함)만 통과
        pv = str(r.get("printed") or "")
        if pv:
            pd = re.sub(r"[^0-9]", "", pv)
            if not (len(pd) == 13 and CODE13_RE.match(pv)):
                prbad.append("%s → 인쇄면 %s(%d자리)"
                             % (r.get("case") or "", pv, len(pd)))
    dupn = {c: n for c, n in dup.items() if n > 1}
    _note(ctx, "고유번호 %d건 — 5자리 %d · 10자리 %d · 13자리 %d · 그 밖 %d"
          % (len(rows), n5, n10, n13, nother))
    _note(ctx, "IF 앞 10자리 — 신규 날짜(%s %s 이후) %d건 중 10자리 %d건 · 인쇄면 실측 %s"
          % ("낙찰일" if mode == "bid" else "개시일", from_day, newday, p13,
             ("%d건 모두 13자리" % len(printed)) if printed and not prbad
             else ("%d건이 13자리 아님" % len(prbad) if prbad else "재지 못함")))
    out = []
    if blank:
        out.append(("전체", "고유번호 빈칸 %d건: %s" % (len(blank), ", ".join(map(str, blank[:5])))))
    if shape:
        out.append(("전체", "고유번호 체계와 다른 값 %d건: %s" % (len(shape), ", ".join(shape[:5]))))
    if databad:
        out.append(("전체", "IF 앞 10자리 아님(데이터 칸) — 신규 날짜 %d건 중 %d건: %s"
                    % (newday, len(databad), ", ".join(databad[:4]))))
    if prbad:
        out.append(("전체", "IF 13자리 아님(인쇄면) — 신규 날짜 %d건 중 %d건: %s"
                    % (newday, len(prbad), ", ".join(prbad[:4]))))
    if datebad:
        out.append(("전체", "고유번호의 월·일이 실제 기일과 다름 %d건: %s"
                    % (len(datebad), ", ".join(datebad[:5]))))
    if dupn:
        out.append(("전체", "고유번호 중복 %d개: %s" % (len(dupn), ", ".join(list(dupn)[:5]))))
    return out


def dm_svBadge(ctx):
    """규칙 44 — 법원명과 우편번호 사이에 빨간 «[송달이의 ○/△/✕]»를 붙인다."""
    js = """() => {
      const f = (v) => (typeof v42SvBadge === 'function') ? v42SvBadge({sv: v}) : 'NOFN';
      const want = {O: '○', D: '△', X: '✕'};
      const map = {};
      Object.keys(want).forEach(function (k) {
        const s = f(k);
        map[k] = s.indexOf('[송달이의 ' + want[k] + ']') >= 0;
      });
      const empty = (f('') === '');
      const o = {map: map, empty: empty, rows: 0, badge: 0, format: 0, order: 0, color: 0, eg: []};
      document.querySelectorAll('table.tbl tbody tr').forEach(function (tr) {
        const row = tr.querySelector('.cc-row');
        if (!row) return;
        const court = row.querySelector('.cc-court');
        if (!court || !(court.textContent || '').trim()) return;
        o.rows++;
        const b = row.querySelector('.svb');
        if (!b) { if (o.eg.length < 3) o.eg.push('배지없음'); return; }
        o.badge++;
        const txt = (b.textContent || '').trim();
        if (!/^\\[송달이의 [○△✕]\\]$/.test(txt)) {
          o.format++;
          if (o.eg.length < 3) o.eg.push(txt.slice(0, 16));
        }
        const all = row.textContent || '';
        const iz = all.indexOf(txt);
        const zip = row.querySelector('.cc-zip');
        const zt = zip ? (zip.textContent || '').trim() : '';
        const izz = zt ? all.indexOf(zt) : -1;
        const ic = all.indexOf((court.textContent || '').trim());
        if (iz >= 0 && ((ic >= 0 && ic > iz) || (izz >= 0 && izz < iz))) o.order++;
        const col = getComputedStyle(b).color || '';
        const m = col.match(/rgb\\((\\d+), (\\d+), (\\d+)\\)/);
        if (!m || !(+m[1] > 150 && +m[2] < 120 && +m[3] < 120)) o.color++;
      });
      return o;
    }"""
    r = _dom_check(ctx["path"], js)
    _note(ctx, "송달이의 표기 — 목록 %d줄 중 배지 %d줄 · O/△/✕ 변환 %s"
          % (r["rows"], r["badge"], "/".join(k for k, v in r["map"].items() if v) or "없음"))
    out = []
    bad = [k for k, v in r["map"].items() if not v]
    if bad or not r["empty"]:
        out.append(("전체", "«[송달이의 ○/△/✕]» 변환 또는 빈 값 처리 이상 (%s)"
                    % (", ".join(bad) or "빈 값에 배지가 붙음")))
    if r["rows"] and not r["badge"]:
        out.append(("전체", "목록 %d줄 어디에도 송달이의 배지가 없음" % r["rows"]))
    if r["format"]:
        out.append(("전체", "규격 밖 송달이의 표기 %d줄: %s" % (r["format"], ", ".join(r["eg"]))))
    if r["order"]:
        out.append(("전체", "법원명과 우편번호 사이가 아닌 곳에 붙은 배지 %d줄" % r["order"]))
    if r["color"]:
        out.append(("전체", "빨간 글씨가 아닌 송달이의 배지 %d줄" % r["color"]))
    return out


def owner_fixingBadge(ctx):
    """규칙 45 — Ⅴ. 자주 묻는 질문 제목 옆 «수정 중» 딱지를 임의로 떼지 않는다."""
    js = """() => {
      const heads = Array.prototype.slice.call(document.querySelectorAll('h2,.sec-t'));
      const faq = heads.filter(function (h) { return (h.textContent || '').indexOf('자주 묻는 질문') >= 0; });
      if (!faq.length) return {faq: 0};
      const h = faq[0];
      const badge = h.querySelector('.fixing');
      return {faq: faq.length, badge: !!badge,
              text: badge ? (badge.textContent || '').trim() : '',
              head: (h.textContent || '').trim().slice(0, 40)};
    }"""
    r = _dom_check(ctx["path"], js)
    if not r.get("faq"):
        return [("자주 묻는 질문", "Ⅴ. 자주 묻는 질문 제목이 화면에 없음")]
    if not r["badge"] or "수정 중" not in r["text"]:
        return [("자주 묻는 질문", "제목 옆 «수정 중» 딱지가 없음 (지금 제목: %s)" % r["head"])]
    _note(ctx, "«수정 중» 딱지 확인: %s" % r["head"])
    return []


def proof_a4Landscape(ctx):
    """규칙 49 — 검수 이미지 묶음은 A4 가로(1.414:1)로 나누고 한 장에 12~14건씩 담는다.

    세로 A4 한 장짜리 견본(봉투·속지·인쇄면)은 이 규칙 대상이 아니므로 건너뛴다.
    """
    path = ctx["path"]
    if not path.lower().endswith(".pdf"):
        return []
    try:
        import fitz
    except Exception:
        try:
            import pymupdf as fitz
        except Exception:
            return []
    try:
        d = fitz.open(path)
    except Exception as e:
        return [("전체", "PDF를 열지 못함: %s" % e)]
    ratios = []
    for i in range(len(d)):
        r = d[i].rect
        ratios.append(r.width / r.height if r.height else 0)
    land = [x for x in ratios if x > 1.05]
    if not land:
        _note(ctx, "A4 가로 검사: %d장 모두 세로(견본·인쇄면) — 규칙 49 대상 아님" % len(ratios))
        return []
    out = []
    if len(land) != len(ratios):
        out.append(("전체", "가로·세로 페이지가 섞임 (%d장 중 가로 %d장)" % (len(ratios), len(land))))
    bad_ratio = [i + 1 for i, x in enumerate(ratios) if x > 1.05 and not (1.30 <= x <= 1.60)]
    if bad_ratio:
        out.append(("전체", "A4 가로 비율(1.414:1)이 아닌 장 %d개: %s"
                    % (len(bad_ratio), ", ".join("%d장 %.2f" % (i, ratios[i - 1]) for i in bad_ratio[:4]))))
    counts = []
    for i in range(len(d)):
        t = d[i].get_text()
        counts.append(len(re.findall(r"\d{4}\s*타경\s*\d+", t)))
    over = [(i + 1, n) for i, n in enumerate(counts) if n > 14]
    under = [(i + 1, n) for i, n in enumerate(counts[:-1]) if n < 12]
    if over:
        out.append(("전체", "한 장에 14건을 넘긴 장: %s" % ", ".join("%d장 %d건" % x for x in over[:4])))
    if under:
        out.append(("전체", "12건에 못 미친 장: %s" % ", ".join("%d장 %d건" % x for x in under[:4])))
    _note(ctx, "A4 가로 검사: %d장 · 장당 사건 수 %s" % (len(ratios), counts[:8]))
    return out


# ── 우편물 고정 URL(암호 잠금 화면) 검사 — 2026-12-17 사장님 허락 ─────────────
#  나가는 파일: pv-deploy/dm-bid.html(낙찰용) · pv-deploy/dm-pre.html(경매개시일용)
#  잠금 파일에는 «암호 글자»만 있어야 한다. 이름·주소는 비밀번호를 넣어야 브라우저 안에서 풀린다.
#  비밀번호(DM_URL_PASSWORD)는 이 검사에서 쓰지 않는다 — 틀린 비밀번호만 넣어 막히는지 본다.
#  그래서 인터넷도, 비밀번호도 없이 push 직전 «창고 전체 검사»에서도 그대로 돌 수 있다.
#  맞는 비밀번호로 1,110건·767건이 실제로 열리는지는 배포 뒤 라이브 검수에서 따로 잰다.
FX_KINDS = {
    "bid": {"aad": "pv-dm-bid|v1", "store": "pv.dm.bid.pw.v1", "title": "낙찰용"},
    "pre": {"aad": "pv-dm-pre|v1", "store": "pv.dm.pre.pw.v1", "title": "경매개시일용"},
}

#  잠금 파일에 한 글자도 남으면 안 되는 표시 (브리프 2026-12-17 ②)
FX_PLAIN_MARKERS = [
    "RAW_DAYS", "PRE_RAW", "PRE_META", "PRE_BASE", "QR_BY_ITEM", "buildPages",
    "김태훈", "이유리", "이동규", "답십리로", "테헤란로",
    "사건번호", "소유자", "우편번호", "임차인", "타경",
]
#  풀린 우편물 본문이 그대로 붙어 있는지 보는 흔적(원본 화면에만 있는 것)
FX_BODY_TRACES = ['id="tbody"', 'id="printArea"', "data-key="]


def fx_kind(path):
    name = os.path.basename(path).lower()
    if "dm-pre" in name:
        return "pre"
    if "dm-bid" in name:
        return "bid"
    return None


def load_fixed_dm(path):
    """잠금 화면 파일은 글자 그대로 한 번만 읽어 두고 검사 5가지가 나눠 쓴다."""
    with open(path, encoding="utf-8", errors="replace") as f:
        html = f.read()
    return {"path": path, "html": html, "kind": fx_kind(path), "items": [], "groups": {}}


def fx_lockUI(ctx):
    """① 잠금 화면이 제대로 서 있는가 — 제목·비밀번호칸·[잠금 해제]·기억하기 체크박스."""
    s = ctx["html"]
    k = ctx.get("kind")
    out = []
    m = re.search(r"<title>(.*?)</title>", s, re.S)
    title = (m.group(1) if m else "").strip()
    if "우편물 고정 화면" not in title:
        out.append(("전체", "제목에 «우편물 고정 화면»이 없습니다: %r" % title[:40]))
    if k and FX_KINDS[k]["title"] not in title:
        out.append(("전체", "제목에 «%s» 표시가 없습니다: %r" % (FX_KINDS[k]["title"], title[:40])))
    has_pw = bool(re.search(r'<input[^>]*type="password"', s)) and 'id="pw"' in s
    has_go = bool(re.search(r"<button[^>]*>\s*잠금 해제\s*</button>", s))
    has_mem = 'id="remember"' in s and "기억하기" in s
    if not has_pw:
        out.append(("전체", "비밀번호 입력칸(type=password id=pw)이 없습니다"))
    if not has_go:
        out.append(("전체", "[잠금 해제] 단추가 없습니다"))
    if not has_mem:
        out.append(("전체", "«이 기기(브라우저)에 비밀번호 기억하기» 체크박스가 없습니다"))
    _note(ctx, "잠금 화면: 제목 %r · 비밀번호칸 %s · 잠금 해제 %s · 기억하기 %s"
          % (title, has_pw, has_go, has_mem))
    return out


def fx_noPlain(ctx):
    """② 이름·주소 같은 개인정보가 «평문»으로 한 글자도 남지 않았는가."""
    s = ctx["html"]
    out = []
    hits = []
    for tok in FX_PLAIN_MARKERS:
        n = s.count(tok)
        if n:
            hits.append("%s %d곳" % (tok, n))
    if hits:
        out.append(("전체", "평문 표시가 남아 있습니다: %s" % ", ".join(hits[:6])))
    traces = [t for t in FX_BODY_TRACES if t in s]
    if traces:
        out.append(("전체", "풀린 우편물 본문 흔적이 그대로 붙어 있습니다: %s" % ", ".join(traces)))
    _note(ctx, "평문 검사: 표시 %d가지·본문 흔적 %d가지 — 잠금 파일 %s자"
          % (len(FX_PLAIN_MARKERS), len(FX_BODY_TRACES), format(len(s), ",")))
    return out


def fx_noCdn(ctx):
    """③ 바깥(CDN)에서 불러오는 것이 하나도 없어야 한다 — 인터넷 없이도 열려야 한다."""
    s = ctx["html"]
    out = []
    ext_script = re.findall(r"<script[^>]*\bsrc\s*=", s, re.I)
    if ext_script:
        out.append(("전체", "바깥 스크립트를 불러옵니다(<script src=>) %d곳" % len(ext_script)))
    ext_link = re.findall(r"(?:src|href)\s*=\s*[\"']?https?://", s, re.I)
    if ext_link:
        out.append(("전체", "바깥 주소를 불러옵니다(src·href=http) %d곳" % len(ext_link)))
    plain = s.count("http://") + s.count("https://")
    if plain:
        i = s.find("http://")
        j = s.find("https://")
        pos = min(x for x in (i, j) if x >= 0)
        out.append(("전체", "바깥 주소 글씨(http://·https://) %d곳 — 예: %r" % (plain, s[pos:pos + 40])))
    _note(ctx, "외부 불러오기: <script src=> %d곳 · http 주소 %d곳" % (len(ext_script), plain))
    return out


def fx_crypto(ctx):
    """④ 암호 규격이 약속대로인가 — PBKDF2 200,000회 → AES-256-GCM, 화면별 AAD, 암호문 길이."""
    s = ctx["html"]
    k = ctx.get("kind")
    out = []
    if "PBKDF2" not in s:
        out.append(("전체", "PBKDF2(비밀번호→열쇠)가 없습니다"))
    if not re.search(r"ITER\s*=\s*200000\b", s):
        out.append(("전체", "PBKDF2 반복 횟수가 200,000회가 아닙니다"))
    if "AES-GCM" not in s:
        out.append(("전체", "AES-GCM(암호 방식)이 없습니다"))
    if not re.search(r"length:\s*256", s):
        out.append(("전체", "AES-256(열쇠 길이 256)이 아닙니다"))
    salt = re.search(r'SALT\s*=\s*"([0-9a-fA-F]+)"', s)
    iv = re.search(r'IV\s*=\s*"([0-9a-fA-F]+)"', s)
    if not salt or len(salt.group(1)) != 32:
        out.append(("전체", "소금(SALT)이 16바이트(32자리)가 아닙니다"))
    if not iv or len(iv.group(1)) != 24:
        out.append(("전체", "초기값(IV)이 12바이트(24자리)가 아닙니다"))
    if k:
        cfg = FX_KINDS[k]
        if ('AAD = "%s"' % cfg["aad"]) not in s and ("AAD = '%s'" % cfg["aad"]) not in s:
            out.append(("전체", "화면 구분표시(AAD)가 %s 가 아닙니다" % cfg["aad"]))
        if cfg["store"] not in s:
            out.append(("전체", "기억하기 저장 이름(%s)이 없습니다" % cfg["store"]))
    ct = re.search(r'<script type="text/plain" id="ct">(.*?)</script>', s, re.S)
    size = 0
    if not ct:
        out.append(("전체", "암호문(ct)이 없습니다"))
    else:
        body = re.sub(r"\s+", "", ct.group(1))
        if not body:
            out.append(("전체", "암호문이 비어 있습니다"))
        else:
            try:
                if len(body) % 4 or not re.fullmatch(r"[A-Za-z0-9+/]+=*", body):
                    raise ValueError("base64 형식이 아님")
                size = len(base64.b64decode(body, validate=True))
            except Exception as e:
                out.append(("전체", "암호문이 손상되었습니다(base64): %s" % e))
            else:
                if size < 1000000:
                    out.append(("전체", "암호문이 너무 짧습니다(풀린 바이트 %s) — 본문이 덜 들어갔을 수 있습니다"
                                % format(size, ",")))
    _note(ctx, "암호 규격: PBKDF2 200,000회 → AES-256-GCM · AAD %s · 암호문 %s바이트(base64 %s자)"
          % ((FX_KINDS[k]["aad"] if k else "?"), format(size, ","),
             format(len(re.sub(r'\s+', '', ct.group(1))) if ct else 0, ",")))
    return out


def fx_wrongPw(ctx):
    """⑤ 틀린 비밀번호로는 절대 열리지 않는가 — 실제 브라우저로 넣어 보고 막히는지 잰다."""
    path = ctx["path"]
    out = []
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return [("전체", "화면을 띄울 수 없어 확인하지 못했습니다(Playwright 없음): %s" % e)]
    pw = br = None
    try:
        pw = sync_playwright().start()
        br = _launch(pw)
        c = br.new_context(viewport={"width": 1280, "height": 900})
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:160]))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_selector("#pw", timeout=30000)
        pg.fill("#pw", "wrong-password-000")
        pg.click("#go")
        msg = ""
        shown = False
        try:
            pg.wait_for_function(
                "() => { var e = document.getElementById('err');"
                " return !!(e && e.className.indexOf('hide') < 0 && e.textContent.trim()); }",
                timeout=30000)
            shown = True
        except Exception:
            pass
        msg = pg.evaluate(
            "() => { var e = document.getElementById('err');"
            " return e ? e.textContent.trim() : '(안내문 칸 없음)'; }")
        locked = pg.evaluate("() => !!document.getElementById('lockCard') && !!document.getElementById('pw')")
        title_after = pg.title()
        if not shown:
            out.append(("전체", "틀린 비밀번호에 안내문이 뜨지 않았습니다: %r" % (msg or "")[:60]))
        elif "맞지 않" not in msg:
            out.append(("전체", "틀린 비밀번호 안내문이 다릅니다: %r" % msg[:60]))
        if not locked:
            out.append(("전체", "틀린 비밀번호인데 잠금 화면이 사라졌습니다(본문이 열림)"))
        if "우편물 고정 화면" not in (title_after or ""):
            out.append(("전체", "틀린 비밀번호인데 화면 제목이 바뀌었습니다: %r" % (title_after or "")[:40]))
        if errs:
            out.append(("전체", "잠금 화면 콘솔 오류 %d건: %s" % (len(errs), errs[0])))
        _note(ctx, "틀린 비밀번호 시험: 안내문 %r · 잠금 유지 %s · 콘솔 오류 %d건"
              % ((msg or "")[:30], locked, len(errs)))
    except Exception as e:
        out.append(("전체", "잠금 화면을 띄우지 못해 확인하지 못했습니다: %s" % str(e)[:120]))
    finally:
        try:
            if br is not None:
                br.close()
        except Exception:
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:
            pass
    return out


# ── 사장님 전용 암호 잠금 관리자 페이지 검사 — 2026-12-21 ──────────────────
#  나가는 파일: pv-deploy/adm-9k4m2x-lock.html
#  잠금 파일에는 잠금 화면과 암호문만 있어야 한다. 관리자 메뉴·신호등 설정표 글씨는
#  비밀번호(DM_URL_PASSWORD)를 넣어야 브라우저 안에서 풀린다.
#  비밀번호는 이 검사에서 쓰지 않는다 — 틀린 비밀번호만 넣어 막히는지 본다.
#  그래서 인터넷도 비밀번호도 없이 push 직전 «창고 전체 검사»에서 그대로 돌 수 있다.
#  맞는 비밀번호로 3개 탭이 실제로 열리는지는 배포 뒤 라이브 검수에서 따로 잰다.
ADM_AAD = "pv-adm-lock|v1"
ADM_STORE = "pv.adm.lock.pw.v1"
ADM_PLAIN_MARKERS = [
    "작업중", "신호등", "설정표", "구글 메모장", "위험 계기판", "매우위험",
    "권리분석", "소유자", "정책자금", "낙찰", "경매개시일", "체납 관리비",
    "임차보증금", "유치권", "대항력", "법정지상권", "미등기", "위반건축물",
    "발생 체크", "기본값으로", "내보내기", "계기판", "admApp", "CONFIRMED",
]
ADM_BODY_TRACES = ['id="admApp"', "var CONFIRMED", 'data-tab="signal"', 'id="tab-work"']


def load_adm_lock(path):
    """잠금 파일은 글자 그대로 한 번만 읽어 두고 검사 6가지가 나눠 쓴다."""
    with open(path, encoding="utf-8", errors="replace") as f:
        html = f.read()
    return {"path": path, "html": html, "groups": {}}


def adm_lockUI(ctx):
    """① 잠금 화면이 제대로 서 있는가 — 제목·비밀번호칸·[잠금 해제]·기억하기 체크박스."""
    s = ctx["html"]
    out = []
    m = re.search(r"<title>(.*?)</title>", s, re.S)
    title = (m.group(1) if m else "").strip()
    if "사장님 전용 페이지" not in title or "암호 잠금" not in title:
        out.append(("전체", "제목에 «사장님 전용 페이지 — 암호 잠금»이 없습니다: %r" % title[:50]))
    has_pw = bool(re.search(r'<input[^>]*type="password"', s)) and 'id="pw"' in s
    has_go = bool(re.search(r"<button[^>]*>\s*잠금 해제\s*</button>", s))
    has_mem = 'id="remember"' in s and "기억하기" in s
    has_robots = bool(re.search(r'<meta\s+name="robots"[^>]*noindex', s, re.I))
    if not has_pw:
        out.append(("전체", "비밀번호 입력칸(type=password id=pw)이 없습니다"))
    if not has_go:
        out.append(("전체", "[잠금 해제] 단추가 없습니다"))
    if not has_mem:
        out.append(("전체", "«이 PC(브라우저)에 비밀번호 기억하기» 체크박스가 없습니다"))
    if not has_robots:
        out.append(("전체", "검색 로봇 막기(meta robots noindex)가 없습니다"))
    _note(ctx, "잠금 화면: 제목 %r · 비밀번호칸 %s · 잠금 해제 %s · 기억하기 %s · noindex %s"
          % (title, has_pw, has_go, has_mem, has_robots))
    return out


def adm_noPlain(ctx):
    """② 관리자 내용이 «평문»으로 한 글자도 남지 않았는가 — 잠금 파일에는 암호문만."""
    s = ctx["html"]
    out = []
    hits = []
    for tok in ADM_PLAIN_MARKERS:
        n = s.count(tok)
        if n:
            hits.append("%s %d곳" % (tok, n))
    if hits:
        out.append(("전체", "관리자 내용 평문 표시가 남아 있습니다: %s" % ", ".join(hits[:6])))
    traces = [t for t in ADM_BODY_TRACES if t in s]
    if traces:
        out.append(("전체", "풀린 관리자 화면 흔적이 그대로 붙어 있습니다: %s" % ", ".join(traces)))
    _note(ctx, "평문 검사: 표시 %d가지·본문 흔적 %d가지 — 잠금 파일 %s자"
          % (len(ADM_PLAIN_MARKERS), len(ADM_BODY_TRACES), format(len(s), ",")))
    return out


def adm_noCdn(ctx):
    """③ 바깥(CDN)에서 불러오는 것이 하나도 없어야 한다 — 인터넷 없이도 열려야 한다."""
    s = ctx["html"]
    out = []
    ext_script = re.findall(r"<script[^>]*\bsrc\s*=", s, re.I)
    if ext_script:
        out.append(("전체", "바깥 스크립트를 불러옵니다(<script src=>) %d곳" % len(ext_script)))
    ext_link = re.findall(r"(?:src|href)\s*=\s*[\"']?https?://", s, re.I)
    if ext_link:
        out.append(("전체", "바깥 주소를 불러옵니다(src·href=http) %d곳" % len(ext_link)))
    plain = s.count("http://") + s.count("https://")
    if plain:
        out.append(("전체", "바깥 주소 글씨(http://·https://) %d곳" % plain))
    _note(ctx, "외부 불러오기: <script src=> %d곳 · http 주소 %d곳" % (len(ext_script), plain))
    return out


def adm_crypto(ctx):
    """④ 암호 규격이 약속대로인가 — PBKDF2 200,000회 → AES-256-GCM, AAD, 암호문 길이."""
    s = ctx["html"]
    out = []
    if "PBKDF2" not in s:
        out.append(("전체", "PBKDF2(비밀번호→열쇠)가 없습니다"))
    if not re.search(r"ITER\s*=\s*200000\b", s):
        out.append(("전체", "PBKDF2 반복 횟수가 200,000회가 아닙니다"))
    if "AES-GCM" not in s:
        out.append(("전체", "AES-GCM(암호 방식)이 없습니다"))
    if not re.search(r"length:\s*256", s):
        out.append(("전체", "AES-256(열쇠 길이 256)이 아닙니다"))
    salt = re.search(r'SALT\s*=\s*"([0-9a-fA-F]+)"', s)
    iv = re.search(r'IV\s*=\s*"([0-9a-fA-F]+)"', s)
    if not salt or len(salt.group(1)) != 32:
        out.append(("전체", "소금(SALT)이 16바이트(32자리)가 아닙니다"))
    if not iv or len(iv.group(1)) != 24:
        out.append(("전체", "초기값(IV)이 12바이트(24자리)가 아닙니다"))
    if ('AAD = "%s"' % ADM_AAD) not in s and ("AAD = '%s'" % ADM_AAD) not in s:
        out.append(("전체", "화면 구분표시(AAD)가 %s 가 아닙니다" % ADM_AAD))
    if ADM_STORE not in s:
        out.append(("전체", "기억하기 저장 이름(%s)이 없습니다" % ADM_STORE))
    ct = re.search(r'<script type="text/plain" id="ct">(.*?)</script>', s, re.S)
    size = 0
    if not ct:
        out.append(("전체", "암호문(ct)이 없습니다"))
    else:
        body = re.sub(r"\s+", "", ct.group(1))
        if not body:
            out.append(("전체", "암호문이 비어 있습니다"))
        else:
            try:
                if len(body) % 4 or not re.fullmatch(r"[A-Za-z0-9+/]+=*", body):
                    raise ValueError("base64 형식이 아님")
                size = len(base64.b64decode(body, validate=True))
            except Exception as e:
                out.append(("전체", "암호문이 손상되었습니다(base64): %s" % e))
            else:
                if size < 40000:
                    out.append(("전체", "암호문이 너무 짧습니다(풀린 바이트 %s) — 본문이 덜 들어갔을 수 있습니다"
                                % format(size, ",")))
    _note(ctx, "암호 규격: PBKDF2 200,000회 → AES-256-GCM · AAD %s · 암호문 %s바이트(base64 %s자)"
          % (ADM_AAD, format(size, ","), format(len(re.sub(r'\s+', '', ct.group(1))) if ct else 0, ",")))
    return out


def adm_wrongPw(ctx):
    """⑤ 틀린 비밀번호로는 절대 열리지 않는가 — 실제 브라우저로 넣어 보고 막히는지 잰다."""
    path = ctx["path"]
    out = []
    try:
        from playwright.sync_api import sync_playwright
    except Exception as e:
        return [("전체", "화면을 띄울 수 없어 확인하지 못했습니다(Playwright 없음): %s" % e)]
    pw = br = None
    try:
        pw = sync_playwright().start()
        br = _launch(pw)
        c = br.new_context(viewport={"width": 1280, "height": 900})
        pg = c.new_page()
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)[:160]))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_selector("#pw", timeout=30000)
        pg.fill("#pw", "wrong-password-000")
        pg.click("#go")
        shown = False
        try:
            pg.wait_for_function(
                "() => { var e = document.getElementById('err');"
                " return !!(e && e.className.indexOf('hide') < 0 && e.textContent.trim()); }",
                timeout=30000)
            shown = True
        except Exception:
            pass
        msg = pg.evaluate(
            "() => { var e = document.getElementById('err');"
            " return e ? e.textContent.trim() : '(안내문 칸 없음)'; }")
        locked = pg.evaluate("() => !!document.getElementById('lockCard') && !!document.getElementById('pw')")
        adm_app = pg.evaluate("() => !!document.querySelector('#admApp') || document.body.innerText.indexOf('작업중') >= 0 || document.body.innerText.indexOf('신호등') >= 0")
        pw_val = pg.evaluate("() => { var p = document.getElementById('pw'); return p ? p.value : '(칸 없음)'; }")
        title_after = pg.title()
        if not shown:
            out.append(("전체", "틀린 비밀번호에 안내문이 뜨지 않았습니다: %r" % (msg or "")[:60]))
        elif "맞지 않" not in msg:
            out.append(("전체", "틀린 비밀번호 안내문이 다릅니다: %r" % msg[:60]))
        if not locked:
            out.append(("전체", "틀린 비밀번호인데 잠금 화면이 사라졌습니다(본문이 열림)"))
        if adm_app:
            out.append(("전체", "틀린 비밀번호인데 관리자 화면(#admApp·작업중·신호등)이 열렸습니다"))
        if pw_val != "":
            out.append(("전체", "틀린 비밀번호 뒤 입력칸이 비워지지 않았습니다: %r" % str(pw_val)[:20]))
        if "사장님 전용 페이지" not in (title_after or ""):
            out.append(("전체", "틀린 비밀번호인데 화면 제목이 바뀌었습니다: %r" % (title_after or "")[:40]))
        if errs:
            out.append(("전체", "잠금 화면 콘솔 오류 %d건: %s" % (len(errs), errs[0])))
        _note(ctx, "틀린 비밀번호 시험: 안내문 %r · 잠금 유지 %s · 관리자 화면 열림 %s · 입력칸 비움 %s · 콘솔 오류 %d건"
              % ((msg or "")[:30], locked, adm_app, pw_val == "", len(errs)))
    except Exception as e:
        out.append(("전체", "잠금 화면을 띄우지 못해 확인하지 못했습니다: %s" % str(e)[:120]))
    finally:
        try:
            if br is not None:
                br.close()
        except Exception:
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:
            pass
    return out


def adm_commentZero(ctx):
    """⑥ 코드 주석이 0개인가 — HTML 주석(<!-- -->)과 CSS·JS 덩어리 주석(/* */)."""
    s = ctx["html"]
    out = []
    n_html = s.count("<!--")
    n_css = s.count("/*") + s.count("*/")
    if n_html:
        out.append(("전체", "HTML 주석(<!--)이 %d곳 남아 있습니다" % n_html))
    if n_css:
        out.append(("전체", "덩어리 주석(/* */)이 %d곳 남아 있습니다" % n_css))
    _note(ctx, "코드 주석: HTML 주석 %d곳 · 덩어리 주석 %d곳" % (n_html, n_css))
    return out


# ── LED 자동차 계기판 샘플 (2026-12-18) ────────────────────────────────────────
# 사장님 지시 «계기판 샘플 하나 작업 시작해»로 나간 별도 시험용 화면.
# 파일 글씨(색값·애니메이션 코드)와 실제 화면(브라우저로 열어 바늘 각도·버튼·넘침)을 함께 잰다.
LED_COLORS = [("안전", "#00FF88"), ("주의", "#FFD600"), ("위험", "#FF2A4B"), ("매우위험", "#D946EF")]
LED_STEPS = [("안전", 180), ("주의", 240), ("위험", 300), ("매우위험", 360)]
LED_VIEWPORTS = [(1400, 1000), (1024, 768), (390, 844)]


def _led_turns(vals):
    turns, prev = 0, None
    for a, b in zip(vals, vals[1:]):
        d = b - a
        if abs(d) < 0.02:
            continue
        s = 1 if d > 0 else -1
        if prev is not None and s != prev:
            turns += 1
        prev = s
    return turns


def load_led(path):
    """계기판 샘플을 브라우저로 열어 바늘 움직임·버튼·넘침을 잰다."""
    import time as _t
    ctx = {"path": path, "items": [], "groups": {"계기판": [1]}, "led": {"err": None}}
    r = ctx["led"]
    try:
        txt = open(path, encoding="utf-8").read()
    except Exception as e:
        r["err"] = "파일을 읽지 못했습니다: %s" % str(e)[:120]
        return ctx
    r["colors"] = [n for n, c in LED_COLORS if c in txt]
    r["raf"] = "requestAnimationFrame" in txt
    r["spring"] = ("cdamp" in txt) and ("theta" in txt)

    pw = br = None
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        br = _launch(pw)
        url = "file://" + os.path.abspath(path)

        pg = br.new_page(viewport={"width": 1400, "height": 1000})
        errs, perrs = [], []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: perrs.append(str(e)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(150)

        vals = []
        t_end = _t.time() + 3.8
        while _t.time() < t_end:
            vals.append(pg.evaluate("window.__led.theta()"))
            pg.wait_for_timeout(16)
        r["turns"] = _led_turns(vals)
        r["span"] = round(max(vals) - min(vals), 1)
        r["final"] = round(vals[-1], 1)
        r["mode"] = pg.evaluate("window.__led.mode()")
        r["zone_name"] = pg.evaluate("window.__led.zoneName()")
        r["zone_idx"] = pg.evaluate("window.__led.zone()")

        idle = []
        for _i in range(50):
            idle.append(pg.evaluate("window.__led.theta()"))
            pg.wait_for_timeout(16)
        r["idle_amp"] = round(max(idle) - min(idle), 2)
        r["idle_in"] = bool(all(270 + 6 <= v <= 330 - 6 for v in idle))
        r["btn_count"] = pg.evaluate("document.querySelectorAll('#pads .pad').length")

        steps = []
        for idx in range(len(LED_STEPS)):
            sel = '.pad[data-zone="%d"]' % idx
            if not pg.query_selector(sel):
                continue
            pg.click(sel, timeout=4000)
            seq = []
            t_end = _t.time() + 2.9
            while _t.time() < t_end:
                seq.append(pg.evaluate("window.__led.theta()"))
                pg.wait_for_timeout(20)
            steps.append({"idx": idx, "name": pg.evaluate("window.__led.zoneName()"),
                          "final": round(seq[-1], 1),
                          "min": round(min(seq), 1), "max": round(max(seq), 1)})
        r["steps"] = steps
        r["console"] = list(errs) + list(perrs)
        pg.close()

        ov = []
        for w, h in LED_VIEWPORTS:
            p = br.new_page(viewport={"width": w, "height": h})
            p.goto(url, wait_until="load")
            p.wait_for_timeout(600)
            s = p.evaluate("({sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth, bsw: document.body.scrollWidth})")
            ov.append((w, s["sw"], s["cw"], s["bsw"]))
            p.close()
        r["overflow"] = ov
    except Exception as e:
        r["err"] = "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]
    finally:
        try:
            if br is not None:
                br.close()
        except Exception:
            pass
        try:
            if pw is not None:
                pw.stop()
        except Exception:
            pass
    return ctx


def led_colors(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    missing = [n for n, _c in LED_COLORS if n not in r.get("colors", [])]
    return [("색값", "구간 색값이 없습니다: " + ", ".join(missing))] if missing else []


def led_anim(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    out = []
    if not r.get("raf"):
        out.append(("애니메이션", "requestAnimationFrame 이 없습니다"))
    if not r.get("spring"):
        out.append(("애니메이션", "감쇠 진동(스프링) 계산이 없습니다"))
    return out


def led_console(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    e = r.get("console") or []
    return [("콘솔", "브라우저 오류 %d건 — %s" % (len(e), str(e[0])[:80]))] if e else []


def led_overflow(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    out = []
    for w, sw, cw, bsw in r.get("overflow") or []:
        if sw > cw + 1 or bsw > cw + 1:
            out.append(("넘침", "화면 %dpx에서 가로로 넘칩니다(문서 %d · 몸통 %d · 창 %d)" % (w, sw, bsw, cw)))
    return out


def led_swing(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    out = []
    if r.get("turns", 0) < 5:
        out.append(("바늘", "좌우 왕복이 %d회뿐입니다(3회 이상이어야 함)" % r.get("turns", 0)))
    if r.get("span", 0) < 100:
        out.append(("바늘", "출렁인 폭이 %s도뿐입니다(100도 이상이어야 함)" % r.get("span")))
    idx = r.get("zone_idx")
    if isinstance(idx, int) and 0 <= idx < len(LED_STEPS):
        name, ctr = LED_STEPS[idx]
        if r.get("zone_name") != name:
            out.append(("안착", "상태창 글씨가 «%s»인데 바늘은 %s 구간입니다" % (r.get("zone_name"), name)))
        if abs(r.get("final", 0) - ctr) > 20:
            out.append(("안착", "%s 구간 가운데(%.0f도)가 아니라 %.1f도에 멈췄습니다" % (name, ctr, r.get("final", 0))))
        if r.get("mode") != "idle":
            out.append(("안착", "3.8초가 지나도 자리를 잡지 못했습니다(상태 %s)" % r.get("mode")))
    return out


def led_buttons(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    out = []
    if r.get("btn_count") != 5:
        out.append(("단계 버튼", "버튼이 %s개입니다(안전·주의·위험·매우위험·다시 시동 = 5개)" % r.get("btn_count")))
    for s in r.get("steps") or []:
        name, ctr = LED_STEPS[s["idx"]]
        if s["name"] != name:
            out.append(("단계 버튼", "«%s»를 눌렀는데 상태창이 «%s»" % (name, s["name"])))
        if abs(s["final"] - ctr) > 20:
            out.append(("단계 버튼", "«%s»를 눌렀는데 바늘이 %.1f도(가운데 %.0f도)에 멈췄습니다" % (name, s["final"], ctr)))
        if (s["max"] - s["min"]) < 30:
            out.append(("단계 버튼", "«%s»를 눌렀을 때 바늘이 %s도밖에 움직이지 않았습니다" % (name, round(s["max"] - s["min"], 1))))
    return out


def led_idle(ctx):
    r = ctx["led"]
    if r.get("err"):
        return [("계기판", r["err"])]
    out = []
    amp = r.get("idle_amp", 0)
    if amp < 0.1:
        out.append(("미세 움직임", "안착 뒤 바늘이 완전히 멈춰 있습니다(움직임 %s도)" % amp))
    if amp > 3:
        out.append(("미세 움직임", "안착 뒤에도 %s도씩 흔들려 구간을 벗어납니다" % amp))
    if not r.get("idle_in"):
        out.append(("미세 움직임", "안착한 구간 밖으로 바늘이 나갑니다"))
    return out



def o56_preview_required(ctx):
    """⑤·⑥ 미리보기 HTML — 필수 문구·사건번호 8건·외부 연결 없음."""
    try:
        s = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception as e:
        return [("전체", "파일을 읽지 못함: %s" % e)]
    need = [
        "미리보기 — 실제 프로그램", "손대지 않음",
        "⑤ 낙찰물건 중 아직 등기가 안 된 물건이 있나요?",
        "⑥ 낙찰을 받아도 낙찰자 소유가 안 되는 물건이 있나요?",
        "등기여부", "소유권취득", "매각여부", "원본문서 확인하기",
        "2025타경 514170(1) 인천지방법원",
        "2025타경 5912(1) 부산지방법원 동부지원",
        "2025타경 4212(1) 부산지방법원",
        "2025타경 41795(1) 수원지방법원 평택지원",
        "2025타경 10334(1) 창원지방법원 거창지원",
        "2025타경 510016(1) 인천지방법원",
        "2025타경 30576(1) 춘천지방법원 영월지원",
        "2025타경 101970(1) 부산지방법원 서부지원",
    ]
    miss = [x for x in need if x not in s]
    out = []
    if miss:
        out.append(("전체", "필수 문구·사건번호가 빠졌습니다: %s" % " / ".join(miss[:5])))
    if "http://" in s or "https://" in s:
        out.append(("전체", "외부 인터넷 주소(http)가 들어 있습니다"))
    _note(ctx, "⑤·⑥ 미리보기 — 필수 문구·사건번호 %d개 / 빠진 것 %d" % (len(need), len(miss)))
    return out


def o56_preview_rows(ctx):
    """⑤·⑥ 미리보기 HTML — 표 행·면적 수가 원자료와 맞는지."""
    try:
        s = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception as e:
        return [("전체", "파일을 읽지 못함: %s" % e)]
    need = ["270.5㎡", "47.65㎡", "63.5㎡", "62.9㎡", "85.86㎡", "45.3㎡", "55.0㎡",
            "대지권 미등기", "미등기 건물"]
    miss = [x for x in need if x not in s]
    out = []
    if miss:
        out.append(("전체", "면적·구분 문구가 빠졌습니다: %s" % " / ".join(miss)))
    return out


_ADMIN_UI_JS = """() => {
  const vis = e => { if (!e) return false; const r = e.getBoundingClientRect(); const c = getComputedStyle(e); return r.width > 0 && r.height > 0 && c.display !== 'none' && c.visibility !== 'hidden'; };
  const el = id => document.getElementById(id);
  return {
    pkhTrue: window.PKH_ADMIN === true,
    pkhFalse: window.PKH_ADMIN === false,
    pkhClass: document.documentElement.classList.contains('pkh-admin'),
    admClass: document.documentElement.classList.contains('adm'),
    adminMode: !!(document.body && document.body.classList.contains('admin-mode')),
    adminVar: (typeof window.ADMIN !== 'undefined') ? (window.ADMIN === true) : false,
    workVis: vis(el('v19-work')),
    memoVis: vis(el('v22-memo-btn')),
    protoVis: vis(el('proto-bar')),
    btaExists: !!el('btn-top-admin'),
    tlAdminExists: !!el('v20-tl-admin'),
    toolsVis: vis(el('pv-tools')),
    adminViewVis: vis(el('mp-view-admin'))
  };
}"""


def _admin_ui_probs(tag, d, owner=False):
    """관리자 구멍 검사 결과 값을 문제 목록으로."""
    out = []
    if d.get("pkhTrue") or not d.get("pkhFalse"):
        out.append((tag, "PKH_ADMIN이 false로 고정되지 않음(PKH_ADMIN=%s)" % ("true" if d.get("pkhTrue") else "false 아님")))
    if d.get("pkhClass"):
        out.append((tag, "html에 관리자 표시(pkh-admin) 클래스가 붙음"))
    if d.get("adminMode"):
        out.append((tag, "body에 관리자 모드(admin-mode) 클래스가 붙음"))
    if d.get("admClass") or d.get("adminVar"):
        out.append((tag, "소유자 화면 관리자 표시(adm/ADMIN)가 켜짐"))
    if d.get("workVis"):
        out.append((tag, "관리자 «작업중» 메뉴(#v19-work)가 고객 화면에 보임"))
    if d.get("memoVis"):
        out.append((tag, "관리자 «메모장» 단추(#v22-memo-btn)가 고객 화면에 보임"))
    if d.get("protoVis"):
        out.append((tag, "관리자 임시 이동 바(#proto-bar)가 고객 화면에 보임"))
    if d.get("btaExists"):
        out.append((tag, "관리자 모드 단추(#btn-top-admin)가 고객 화면에 남아 있음"))
    if d.get("tlAdminExists"):
        out.append((tag, "관리자 간편 로그인 단추(#v20-tl-admin)가 고객 화면에 남아 있음"))
    if d.get("toolsVis"):
        out.append((tag, "관리자 도구 막대(#pv-tools)가 고객 화면에 보임"))
    if d.get("adminViewVis"):
        out.append((tag, "관리자 화면(#mp-view-admin)이 보임"))
    return out


def _admin_vectors(path, owner=False):
    """?admin=1 · #admin · localStorage pkh_admin · 실행 중 #admin 이동 — 네 길로 관리자 모드가 켜지는지 실제로 열어 본다."""
    _get_page(path)
    base = "file://" + os.path.abspath(path)
    out, seen = [], []
    vectors = [("?admin=1", base + "?admin=1", None),
               ("#admin", base + "#admin", None),
               ("로컬 저장소 pkh_admin=1", base, "ls")]
    for tag, url, how in vectors:
        pg = _BROWSER.new_page()
        try:
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(90)
            if how == "ls":
                try:
                    pg.evaluate("() => { try { localStorage.setItem('pkh_admin','1'); } catch(e){} }")
                    pg.reload(wait_until="load")
                    pg.wait_for_timeout(90)
                except Exception as e:
                    out.append((tag, "로컬 저장소 시험 실패: %s" % e))
            d = pg.evaluate(_ADMIN_UI_JS)
            probs = _admin_ui_probs(tag, d, owner)
            out.extend(probs)
            seen.append("%s %s" % (tag, "차단" if probs else "OK"))
        finally:
            pg.close()
    pg = _BROWSER.new_page()
    try:
        pg.goto(base, wait_until="load")
        pg.wait_for_timeout(80)
        pg.evaluate("() => { location.hash = '#admin'; }")
        pg.wait_for_timeout(110)
        d = pg.evaluate(_ADMIN_UI_JS)
        probs = _admin_ui_probs("실행 중 #admin", d, owner)
        out.extend(probs)
        seen.append("실행 중 #admin %s" % ("차단" if probs else "OK"))
    finally:
        pg.close()
    return out, seen


def search_adminBlocked(ctx):
    """권리분석 화면 — ?admin=1 · #admin · localStorage pkh_admin 어느 길로도 PKH_ADMIN=true·관리자 화면이 열리지 않는지."""
    txt = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    out = []
    for bad, why in (
        ('placeholder="b2c · b2b · admin"', "로그인 아이디 안내 문구에 admin이 남음"),
        ('id="v20-tl-admin"', "관리자 간편 로그인 단추가 남음"),
        ('id="btn-top-admin"', "관리자 모드 단추가 남음"),
        ("테스트 비밀번호는 1234입니다", "테스트 비밀번호 안내 문구가 남음"),
        ("role:'admin'", "관리자 세션을 만드는 코드가 남음"),
        ("role: 'admin'", "관리자 세션을 만드는 코드가 남음"),
        ('localStorage.setItem(K,"1")', "주소로 관리자 표시를 저장하는 코드가 남음"),
    ):
        if bad in txt:
            out.append(("문서", why))
    vp, seen = _admin_vectors(ctx["path"])
    out.extend(vp)
    _note(ctx, "관리자 구멍 막기(권리분석): " + " · ".join(seen) + (" · 문서 구멍 %d건" % len(out) if out else " · 문서 구멍 0건"))
    return out


def search_adminLoginBlocked(ctx):
    """권리분석 화면 — admin/1234 로그인·v20TestLogin('admin')·quickLogin('admin')·openMyPage('admin') 모두 관리자 화면으로 못 가는지 실제로 눌러 본다."""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page()
    out, errs = [], []
    try:
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(100)
        pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); goScreen('login_screen'); }")
        pg.wait_for_timeout(40)
        pg.fill("#li-id", "admin")
        pg.fill("#li-pw", "1234")
        pg.click("#auth-login button.btn.primary", timeout=8000)
        pg.wait_for_timeout(50)
        r = pg.evaluate("""() => {
          const err = document.getElementById('li-err');
          const ev = err ? (()=>{ const b=err.getBoundingClientRect(); return b.width>0 && b.height>0 && getComputedStyle(err).display!=='none' && (err.textContent||'').trim().length>0; })() : false;
          const av = document.getElementById('mp-view-admin');
          return { role: (typeof state!=='undefined' && state.user) ? state.user.role : null, errText: err ? (err.textContent||'').trim() : '', errVis: ev, adminDisp: av ? (getComputedStyle(av).display !== 'none' && av.offsetParent !== null) : false };
        }""")
        if r["role"]:
            out.append(("admin/1234 로그인", "로그인이 통과되어 %s 세션이 열림" % r["role"]))
        if not r["errVis"]:
            out.append(("admin/1234 로그인", "차단 안내 문구가 보이지 않음"))
        if r["adminDisp"]:
            out.append(("admin/1234 로그인", "관리자 화면(#mp-view-admin)이 보임"))
        v20 = pg.evaluate("""() => { try { window.v20TestLogin('admin'); } catch(e) { return 'err:'+e; } return { role: (state.user ? state.user.role : null), mp: state.mpView || null }; }""")
        if isinstance(v20, dict) and v20.get("role"):
            out.append(("v20TestLogin('admin')", "관리자 간편 로그인으로 %s 세션이 열림" % v20.get("role")))
        quick = pg.evaluate("""() => { try { quickLogin('admin'); } catch(e) { return 'err:'+e; } return (state.user ? state.user.role : null); }""")
        if quick:
            out.append(("quickLogin('admin')", "관리자 간편 로그인으로 %s 세션이 열림" % quick))
        pg.evaluate("""() => { try { quickLogin('b2c'); } catch(e) {} try { openMyPage('admin'); } catch(e) {} }""")
        pg.wait_for_timeout(40)
        omp = pg.evaluate("""() => { const av = document.getElementById('mp-view-admin'); return { view: state.mpView || null, disp: av ? (getComputedStyle(av).display !== 'none' && av.offsetParent !== null) : false, title: (document.getElementById('mp-title')||{}).textContent || '' }; }""")
        if omp["view"] == "admin" or omp["disp"]:
            out.append(("openMyPage('admin')", "b2c 회원인데 관리자 화면으로 이동함"))
        if "총괄 관리자" in (omp.get("title") or ""):
            out.append(("openMyPage('admin')", "제목이 «총괄 관리자»로 바뀜"))
        pg.evaluate("() => { logout(); document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); goScreen('login_screen'); }")
        pg.wait_for_timeout(30)
        pg.fill("#li-id", "b2c")
        pg.fill("#li-pw", "9999")
        pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); }")
        pg.click("#auth-login button.btn.primary", timeout=8000)
        pg.wait_for_timeout(50)
        hint = pg.evaluate("() => { const e=document.getElementById('li-err'); return e ? (e.textContent||'') : ''; }")
        if "1234" in hint:
            out.append(("비밀번호 안내", "오류 안내에 테스트 비밀번호(1234)가 적혀 있음: %s" % hint))
        if errs:
            out.append(("콘솔", "오류 %d건: %s" % (len(errs), errs[0][:100])))
        _note(ctx, "관리자 로그인 차단: admin/1234 → %s · v20TestLogin('admin') → %s · quickLogin('admin') → %s · openMyPage('admin') → %s" % (
            r["errText"] or "(안내 없음)", (v20.get("role") if isinstance(v20, dict) else v20) or "세션 없음", quick or "세션 없음", omp.get("view")))
    finally:
        pg.close()
    return out


def search_customerFlowOK(ctx):
    """기존 고객 기능 정상 — b2c·b2b 로그인 → 사건번호 검색 → 3페이지 권리분석 결과·카카오톡 단추까지 콘솔 오류·가로 넘침 0으로 열리는지."""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page()
    out, errs = [], []
    try:
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(100)
        pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); goScreen('login_screen'); }")
        pg.wait_for_timeout(40)
        pg.fill("#li-id", "b2c")
        pg.fill("#li-pw", "1234")
        pg.click("#auth-login button.btn.primary", timeout=8000)
        pg.wait_for_timeout(50)
        pg.evaluate("() => { document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); }")
        pg.wait_for_timeout(30)
        r = pg.evaluate("() => ({ role: state.user ? state.user.role : null, credits: state.user ? state.user.credits : null })")
        if r["role"] != "b2c":
            out.append(("b2c 로그인", "로그인 후 역할이 b2c가 아님(%s)" % r["role"]))
        pg.fill("#s-query", "2025타경22180")
        pg.click("#v19-search-btn", timeout=8000)
        pg.wait_for_timeout(60)
        sr = pg.evaluate("() => document.body.innerText || ''")
        if "2025타경22180" not in sr or "검색 결과" not in sr or "최저매각가" not in sr:
            out.append(("사건 검색", "사건번호 검색 결과(2025타경22180·검색 결과·최저매각가)가 화면에 없음"))
        op = pg.evaluate("""() => { try { var c = (typeof CASES !== 'undefined') ? (CASES.find(function(x){ return x.id === '2025타경22180'; }) || CASES[0]) : null; if (!c) return 'case_nf'; state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false; document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); return 'ok'; } catch(e) { return 'err:' + String(e).slice(0,120); } }""")
        pg.wait_for_timeout(80)
        v = pg.evaluate("""() => {
          const vis = e => { if (!e) return false; const r = e.getBoundingClientRect(); const c = getComputedStyle(e); return r.width > 0 && r.height > 0 && c.display !== 'none' && c.visibility !== 'hidden'; };
          const kf = document.getElementById('v16-kfloat');
          return { root: vis(document.getElementById('v16-root')), s1: vis(document.getElementById('v16-s1')), s2: vis(document.getElementById('v16-s2')), kf: !!kf, kfVis: vis(kf), sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth };
        }""")
        if op != "ok":
            out.append(("3페이지 열기", "사건 열기 실패: %s" % op))
        for k, nm in (("root", "3페이지 권리분석 영역(#v16-root)"), ("s1", "Ⅰ 물건기본 정보"), ("s2", "Ⅱ 항목별 한눈 요약")):
            if not v.get(k):
                out.append(("3페이지", "%s가 보이지 않음" % nm))
        if not v.get("kf") or not v.get("kfVis"):
            out.append(("카카오톡 단추", "3페이지에 따라오는 카카오톡 상담 단추가 없거나 보이지 않음"))
        if v.get("sw", 0) > v.get("cw", 0) + 1:
            out.append(("가로 넘침", "3페이지 PC 1400에서 가로로 넘침(문서 %d > 창 %d)" % (v.get("sw", 0), v.get("cw", 0))))
        pg.evaluate("() => { logout(); document.querySelectorAll('.modal-bg').forEach(function(m){ m.style.display='none'; }); goScreen('login_screen'); }")
        pg.wait_for_timeout(40)
        pg.fill("#li-id", "b2b")
        pg.fill("#li-pw", "1234")
        pg.click("#auth-login button.btn.primary", timeout=8000)
        pg.wait_for_timeout(50)
        r2 = pg.evaluate("() => ({ role: state.user ? state.user.role : null })")
        if r2["role"] != "b2b":
            out.append(("b2b 로그인", "로그인 후 역할이 b2b가 아님(%s)" % r2["role"]))
        if errs:
            out.append(("콘솔", "오류 %d건: %s" % (len(errs), errs[0][:120])))
        _note(ctx, "기존 고객 기능: b2c 로그인(%s · %s회) · 2025타경22180 검색 · 3페이지(Ⅰ·Ⅱ·카톡 단추) · b2b 로그인 → %s · 가로 %d/%d" % (r.get("role"), r.get("credits"), r2.get("role"), v.get("sw", 0), v.get("cw", 0)))
    finally:
        pg.close()
    return out


def owner_adminBlocked(ctx):
    """소유자·채무자 화면 — ?admin=1 · #admin · localStorage pkh_admin 어느 길로도 관리자 도구 막대(#pv-tools)가 켜지지 않고, 화면 안에 ?admin=1 링크가 없는지."""
    txt = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    out = []
    if "?admin=1" in txt:
        out.append(("문서", "화면 안에 ?admin=1로 관리자 모드를 여는 링크·글씨가 남음"))
    if "var ADMIN = !!window.PKH_ADMIN" in txt:
        out.append(("문서", "관리자 표시를 주소·저장소에서 읽어 켜는 코드가 남음"))
    vp, seen = _admin_vectors(ctx["path"], owner=True)
    out.extend(vp)
    _note(ctx, "관리자 구멍 막기(소유자): " + " · ".join(seen) + (" · 문서 구멍 %d건" % len(out) if out else " · 문서 구멍 0건"))
    return out


def owner_caseOpenOK(ctx):
    """기존 소유자 기능 정상 — ?court=0601&case=2026-70439&item=1 주소로 노선도·카카오톡 단추가 콘솔 오류·가로 넘침 없이 열리는지."""
    _get_page(ctx["path"])
    abs_p = os.path.abspath(ctx["path"])
    pg = _BROWSER.new_page()
    out, errs = [], []
    try:
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + abs_p + "?court=0601&case=2026-70439&item=1", wait_until="load")
        pg.wait_for_timeout(100)
        v = pg.evaluate("""() => {
          const vis = e => { if (!e) return false; const r = e.getBoundingClientRect(); const c = getComputedStyle(e); return r.width > 0 && r.height > 0 && c.display !== 'none' && c.visibility !== 'hidden'; };
          const kf = document.querySelector('.kakao-float');
          const cs = document.getElementById('screen-case'), en = document.getElementById('screen-entry');
          return { entryHidden: en ? !!en.hidden : null, caseHidden: cs ? !!cs.hidden : null, vis: vis(cs), txt: cs ? (cs.innerText || '').slice(0, 800) : '', kf: !!kf, kfVis: vis(kf), sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth };
        }""")
        if v["entryHidden"] is not True or v["caseHidden"] is not False or not v["vis"]:
            out.append(("사건 열람", "?court=0601&case=2026-70439&item=1 주소로 노선도 사건 화면이 열리지 않음"))
        if "2026타경 70439" not in v["txt"] and "2026타경70439" not in v["txt"]:
            out.append(("사건 열람", "화면에 사건번호 «2026타경 70439»가 보이지 않음"))
        for tok in ("null원", "NaN", "undefined"):
            if tok in v["txt"]:
                out.append(("사건 열람", "화면에 깨진 값(%s) 노출" % tok))
        if not v["kf"] or not v["kfVis"]:
            out.append(("카카오톡 단추", "소유자 화면에 따라오는 카카오톡 상담 단추가 없거나 보이지 않음"))
        if v["sw"] > v["cw"] + 1:
            out.append(("가로 넘침", "소유자 화면 PC 1400에서 가로로 넘침(문서 %d > 창 %d)" % (v["sw"], v["cw"])))
        if errs:
            out.append(("콘솔", "오류 %d건: %s" % (len(errs), errs[0][:120])))
        _note(ctx, "기존 소유자 기능: 2026-70439 노선도 열림 · 카카오톡 단추 %s · 가로 %d/%d" % ("있음" if v["kfVis"] else "없음", v["sw"], v["cw"]))
    finally:
        pg.close()
    return out


_PARTY_TRUTH = None
_PARTY_ENT_RE = re.compile(r'법인|단체|주식회사|\(주\)|㈜|유한회사|합자회사|합명회사|조합|재단|사단|의료|병원|학교|종교|교회|성당|사찰|금고|은행|공사|공단|협회|협의회|건설|개발|부동산|신탁|산업|투자|상사|종합|물산|공업|기업|자산|운영|관리|센터|카페|마트')


def _party_clean(n):
    n = (n or "").strip()
    n = re.sub(r"^(?:파산자\s*)?(.+?)의\s*파산관재인\s*.+$", r"\1", n)
    n = n.replace("파산관재인", "").strip()
    n = re.sub(r"\s*외\s*\d+\s*명?$", "", n).strip()
    n = re.sub(r"[.,;:/\s]+$", "", n).strip()
    return n


def _party_names_ci(ci):
    src = list(ci.get("debtors") or []) + list(ci.get("owners") or [])
    if not src:
        for k in ("debtor", "owner"):
            v = ci.get(k) or ""
            for n in re.split(r"\s*(?:,|，|·)\s*", v):
                if n:
                    src.append(n)
    names = []
    for n in src:
        n = _party_clean(n)
        if n and n not in names:
            names.append(n)
    return names


def _party_truth():
    """원문 dump(top.caseInfo.debtors·owners)의 당사자 전체 이름 목록."""
    global _PARTY_TRUTH
    if _PARTY_TRUTH is not None:
        return _PARTY_TRUTH
    here = os.path.dirname(os.path.abspath(__file__))
    host = os.path.dirname(here)
    roots = []
    for cand in (os.getcwd(), host, os.path.dirname(host)):
        if cand and os.path.isdir(cand) and cand not in roots:
            roots.append(cand)
    truth = {}
    seen_f = set()
    for root in roots:
        try:
            outp = subprocess.check_output(
                ["find", root, "-type", "f", "-name", "*.json", "-iname", "*dump*"],
                text=True, stderr=subprocess.DEVNULL)
        except Exception:
            continue
        for f in outp.splitlines():
            if f in seen_f or "/handoffs/" in f or "/node_modules/" in f:
                continue
            seen_f.add(f)
            try:
                d = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(d, list):
                continue
            for rec in d:
                if not isinstance(rec, dict):
                    continue
                ci = (rec.get("top") or {}).get("caseInfo") or {}
                cns = str(ci.get("caseNoString") or "")
                cn = str(ci.get("caseNo") or "")
                if not cns or len(cn) < 5:
                    continue
                try:
                    truth[(str(ci.get("courtString") or ""), cn[:4], int(cn[4:] or 0),
                           int(ci.get("mulNo") or 1))] = _party_names_ci(ci)
                except Exception:
                    continue
    _PARTY_TRUTH = truth
    return truth


# 2026-12-22 사장님 확정 — 이름 3명 규칙(사건번호 고정·3글자 개인 우선) 검사용 파이썬 기준
_NAME_ENT_RE = re.compile(r'법인|단체|주식회사|\(주\)|㈜|유한회사|합자회사|합명회사|조합|재단|사단|의료|병원|학교|종교|교회|성당|사찰|금고|은행|공사|공단|협회|협의회|건설|개발|부동산|신탁|산업|투자|상사|종합|물산|공업|기업|자산|운영|관리|센터|카페|마트')
_NAME_TAIL_RE = re.compile(r'(?:외\s*\d+|\d+)$')
_NAME_3_RE = re.compile(r'^[가-힣]{3}$')


def _name_seed(s):
    """화면의 nameSeed()와 같은 32비트 해시 — 사건번호 글자로 늘 같은 순서를 만든다."""
    h = 2166136261
    for ch in str('' if s is None else s):
        h ^= ord(ch)
        h = (h + (h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24)) & 0xFFFFFFFF
    return h & 0xFFFFFFFF


def _name_shuffle(arr, seed):
    a = list(arr)
    h = _name_seed(seed)
    for k in range(len(a) - 1, 0, -1):
        h = (h * 1664525 + 1013904223) & 0xFFFFFFFF
        j = int((h / 4294967296.0) * (k + 1))
        a[k], a[j] = a[j], a[k]
    return a


def _name_parts(parties, clean=False):
    out = []
    for s in str(parties or "").split(","):
        v = s.strip()
        if clean and v and not _NAME_ENT_RE.search(v):
            c = _NAME_TAIL_RE.sub("", v).strip()
            if c:
                v = c
        if v:
            out.append(v)
    return out


def _name_line_ref(parties, seed="", clean=False):
    """화면 nameLine(parties, seed)의 기댓값 — 3명 이하 그대로, 4명 이상은 3글자 개인 → 그 외 개인 → 법인 순 3명."""
    names = _name_parts(parties, clean)
    if not names:
        return "- 귀하"
    if len(names) == 1 and re.match(r"^[가-힣]{2,4}$", names[0]) and not _NAME_ENT_RE.search(names[0]):
        return " ".join(list(names[0])) + " 귀하"
    if len(names) >= 4:
        three = [n for n in names if not _NAME_ENT_RE.search(n) and _NAME_3_RE.match(n)]
        persons = [n for n in names if not _NAME_ENT_RE.search(n) and not _NAME_3_RE.match(n)]
        ents = [n for n in names if _NAME_ENT_RE.search(n)]
        ordered = _name_shuffle(three, seed) + _name_shuffle(persons, seed) + _name_shuffle(ents, seed)
        head = ", ".join(ordered[:3]) + ((" 외 %d명" % (len(ordered) - 3)) if len(ordered) > 3 else "")
    else:
        head = ", ".join(names)
    return head + " 귀하"


# ⑫ 이름표 호출부 — «호출부가 몇 곳인지»를 상수로 박지 않고(전에는 10곳 고정) 실제 소스에서 센다(2026-12-29).
#   nameLine(parties, seed) 를 부르는 자리가 하나 늘어도 seed만 넘기면 통과, seed 없이 부르는 자리가
#   하나라도 있으면 차단, 호출부가 0곳이면 확인할 수 없어 차단한다. 주석·문자열 안의 nameLine( 은 호출부가 아니다.
_NAME_HIDE_RE = re.compile(
    r"<!--.*?-->|/\*.*?\*/|//[^\n]*|'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|`(?:\\.|[^`\\])*`", re.S)
_NAME_CALL_RE = re.compile(r"(?<![A-Za-z0-9_$.])nameLine\s*\(")
PRE_ISBTYPE_FROM = "2026-12-22"      # 매각 범위·공유자 전원 이름 규칙은 이 개시일 이후 신규 건부터 (기존 935건 소급 없음)


def _nameLine_calls(src):
    """화면 소스에서 «실제로 불리는» nameLine( 호출부를 찾는다 — 주석(HTML <!-- -->·JS /* */·//)과
    문자열('…' "…" `…`) 안의 nameLine( 은 호출부에서 뺀다.

    돌려줌: [{"pos": 위치, "line": 줄 번호, "args": [인자…], "seed": bool, "text": "nameLine(…)"}]
      · 함수 선언 «function nameLine(parties, seed){» 은 호출부에서 뺀다.
      · seed 는 둘째 인자(사건번호). 둘째 인자가 없거나 빈 글자('' "" ``) · null · undefined 면 seed=False.
    """
    import bisect
    spans = []
    for m in _NAME_HIDE_RE.finditer(src):
        g = m.group(0)
        if g.startswith("//") and len(g) > 4000:
            continue      # 줄바꿈 없이 이어진 긴 // — 주석으로 보기 어려워 숨기지 않는다
        spans.append((m.start(), m.end()))
    starts = [s[0] for s in spans]

    def _hidden(p):
        i = bisect.bisect_right(starts, p) - 1
        return i >= 0 and spans[i][0] <= p < spans[i][1]

    calls = []
    n = len(src)
    for m in _NAME_CALL_RE.finditer(src):
        pos = m.start()
        if _hidden(pos):
            continue
        if re.search(r"function\s+$", src[max(0, pos - 40):pos]):
            continue                                   # 함수 선언
        k = m.end() - 1                                # 여는 괄호 자리
        depth, q = 0, None
        while k < n:
            ch = src[k]
            if q:
                if ch == "\\":
                    k += 2
                    continue
                if ch == q:
                    q = None
            else:
                if ch in "'\"`":
                    q = ch
                elif ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                    if depth == 0:
                        break
            k += 1
        inner = src[m.end():k] if k < n else ""
        args, buf, d2, q2 = [], [], 0, None
        i2 = 0
        while i2 < len(inner):
            ch = inner[i2]
            if q2:
                buf.append(ch)
                if ch == "\\" and i2 + 1 < len(inner):
                    buf.append(inner[i2 + 1])
                    i2 += 2
                    continue
                if ch == q2:
                    q2 = None
            elif ch in "'\"`":
                q2 = ch
                buf.append(ch)
            elif ch in "([{":
                d2 += 1
                buf.append(ch)
            elif ch in ")]}":
                d2 -= 1
                buf.append(ch)
            elif ch == "," and d2 == 0:
                args.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
            i2 += 1
        if buf or args:
            args.append("".join(buf).strip())
        seed_arg = args[1].strip() if len(args) >= 2 else ""
        seed_ok = bool(seed_arg) and seed_arg not in ("''", '""', "``", "null", "undefined")
        calls.append({"pos": pos, "line": src.count("\n", 0, pos) + 1, "args": args,
                      "seed": seed_ok, "text": "nameLine(%s)" % inner[:70].replace("\n", " ")})
    return calls


def dm_partyRule(ctx):
    """[49·31] 당사자 이름표 — 3명 이하 그대로, 4명 이상은 사건번호(seed) 기준 고정 + 3글자 개인 우선 (2026-12-22).

    IF (3명 이하를 바꿈 / 4명 이상에서 3글자 개인 이름이 남의 자리를 밀림 / 법인이 3명 자리를 차지함 /
        같은 사건번호로 두 번 인쇄했을 때 다른 3명이 나옴 / seed 없이 부르면 오류 / 인쇄면 이름표가 규칙과 다름 /
        이름표 호출부가 0곳이거나 사건번호를 seed로 넘기지 않음 / 실데이터 표시가 규칙과 다름) → 차단.
    """
    out = []
    src = ""
    try:
        src = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception:
        pass
    i = src.find("function nameLine(parties, seed){")
    blk = src[i:src.find("\n}\n", i) + 3] if i >= 0 else ""
    if not blk:
        return [("전체", "받는 사람 이름표가 nameLine(parties, seed) 형태가 아님 — 사건번호 고정 규칙 미반영")]
    for need, why in (("seededShuffle", "사건번호 기준 섞기(seededShuffle) 없음"),
                      ("/^[가-힣]{3}$/", "3글자 한글 개인 이름 우선 규칙 없음"),
                      ("ordered.slice(0,3)", "3명 자르기(ordered.slice(0,3)) 없음")):
        if need not in blk:
            out.append(("전체", "받는 사람 이름표에 %s" % why))
    # 이름표 호출부 — 개수를 상수로 박지 않는다(⑫ 2026-12-29). 실제 호출부 수로 세고, seed 누락·0곳이면 차단.
    nl_calls = _nameLine_calls(src)
    nl_no_seed = [c for c in nl_calls if not c["seed"]]
    if not nl_calls:
        out.append(("전체", "이름표 호출부(nameLine(…))가 0곳 — 화면에서 nameLine 호출을 찾지 못해 확인할 수 없음"))
    elif nl_no_seed:
        out.append(("전체", "이름표 호출부 %d곳 가운데 사건번호를 seed로 넘기지 않는 자리 %d곳(줄 %s): %s"
                    % (len(nl_calls), len(nl_no_seed),
                       ", ".join(str(c["line"]) for c in nl_no_seed[:6]),
                       " / ".join(c["text"] for c in nl_no_seed[:3]))))
    if out:
        return out
    _note(ctx, "이름표 호출부 %d곳 모두 사건번호(it.case || it.caseNo || it.key || '')를 seed로 넘김" % len(nl_calls))

    tests = [
        ("3명 이하 그대로", "김철수, (주)대한건설, 이영희"),
        ("개인3+법인2(5명)", "김철수, 이영희, 박민수, (주)대한건설, 주식회사 한빛"),
        ("2·4글자 개인+3글자 개인(5명)", "김철, 선우민수, 박영희, 최수진, 이도현"),
        ("개인1+법인3(4명)", "김철수, (주)대한건설, 주식회사 한빛, 유한회사 미래"),
        ("법인만 4명", "(주)가나, (주)다라, 주식회사 마바, 유한회사 사아"),
        ("단일 개인", "김철수"),
    ]
    js = """(arg) => {
      const T = arg.tests, S = arg.seed;
      const res = T.map(t => {
        let a = '', b = '', e = '';
        try { a = nameLine(t[1], S); b = nameLine(t[1], S); } catch(err) { e = String(err); }
        return {name: t[0], parties: t[1], got: a, twice: b, err: e};
      });
      let noSeed = '', noSeedErr = '';
      try { noSeed = nameLine('김철수, 이영희, 박민수, 최우진'); } catch(err) { noSeedErr = String(err); }
      /* 인쇄면까지 — 4명 이상 가짜 건을 실제 인쇄면(.p36-rname)으로 만들어 두 번 찍어 본다 */
      const base = JSON.parse(JSON.stringify(ITEMS[0] || {}));
      const mk = (seq, parties, seedCase) => {
        const x = JSON.parse(JSON.stringify(base));
        Object.assign(x, {key: 'PRE-TEST-NAME-' + seq, court: '테스트1계', case: seedCase, caseNo: seedCase,
                          parties: parties, owner: parties, ten: [], sel: false, shade: false});
        return x;
      };
      const fakes = [
        mk(1, '김철수, 이영희, 박민수, (주)대한건설, 주식회사 한빛', '2026 타경 88001'),
        mk(2, '김철, 선우민수, 박영희, 최수진, 이도현', '2026 타경 88002'),
        mk(3, '김철수, (주)대한건설, 주식회사 한빛, 유한회사 미래', '2026 타경 88003')
      ];
      const pr = [];
      try {
        fakes.forEach(f => { ITEMS.push(f); });
        if (typeof PRE_ALL !== 'undefined' && Array.isArray(PRE_ALL)) fakes.forEach(f => PRE_ALL.push(f));
        rebuildOrder(); renderTable();
        const read = (keys) => {
          buildPages(keys);
          return keys.map(k => {
            const el = document.querySelector('#printArea .page[data-key="' + k + '"] .p36-rname');
            return el ? (el.innerText || '').trim() : '';
          });
        };
        const keys = fakes.map(f => f.key);
        const once = read(keys), twice = read(keys);
        fakes.forEach((f, n) => pr.push({key: f.key, parties: f.parties, once: once[n], twice: twice[n]}));
      } catch(err) {
        pr.push({err: String(err)});
      }
      return {res: res, noSeed: noSeed, noSeedErr: noSeedErr, printed: pr};
    }"""
    try:
        r = _dom_check(ctx["path"], js, {"tests": tests, "seed": "2026 타경 7777"})
    except Exception as e:
        return [("전체", "이름표 규칙 검사를 실행하지 못함: %s" % e)]
    out2 = []
    for t in (r.get("res") or []):
        exp = _name_line_ref(t.get("parties") or "", "2026 타경 7777")
        if t.get("err") or t.get("got") != exp or t.get("twice") != exp:
            out2.append("%s → «%s»(기대 «%s»%s)" % (t.get("name"), t.get("got"), exp,
                                                    "" if t.get("twice") == exp else " · 두 번째 «%s»" % t.get("twice")))
    # 3명 이하·3글자 우선·법인 뒤로 를 이름 자체로도 확인
    checks = {t.get("name"): t.get("got") for t in (r.get("res") or [])}
    if checks.get("3명 이하 그대로") not in (None, "김철수, (주)대한건설, 이영희 귀하"):
        out2.append("3명 이하를 바꿈 «%s»" % checks.get("3명 이하 그대로"))
    g5 = checks.get("개인3+법인2(5명)") or ""
    if g5 and any(_NAME_ENT_RE.search(p.strip()) for p in g5.replace("귀하", "").split(",")):
        out2.append("개인3+법인2(5명)에 법인이 남음 «%s»" % g5)
    g2 = checks.get("2·4글자 개인+3글자 개인(5명)") or ""
    first3 = [p.strip() for p in re.sub(r"\s*외\s*\d+\s*명", "", g2.replace("귀하", "")).split(",")[:3]]
    if g2 and not all(_NAME_3_RE.match(p or "") for p in first3):
        out2.append("3글자 개인 이름이 우선하지 않음 «%s»" % g2)
    g1 = checks.get("개인1+법인3(4명)") or ""
    if g1 and "김철수" not in g1:
        out2.append("개인1+법인3(4명)에서 개인이 빠짐 «%s»" % g1)
    if g1 and len([p for p in g1.replace("귀하", "").replace("외 1명", "").split(",") if p.strip()]) < 3:
        out2.append("개인1+법인3(4명)에서 자리가 남는데 법인을 못 채움 «%s»" % g1)
    ga = checks.get("법인만 4명") or ""
    if ga and "외 1명" not in ga:
        out2.append("법인만 4명에서 «외 1명»이 없음 «%s»" % ga)
    if r.get("noSeedErr"):
        out2.append("seed 없이 부르면 오류: %s" % r.get("noSeedErr"))
    elif not r.get("noSeed"):
        out2.append("seed 없이 부르면 빈 값")
    for p in (r.get("printed") or []):
        if p.get("err"):
            out2.append("인쇄면 시험 실패: %s" % p.get("err"))
            continue
        # 인쇄면은 그 건 사건번호를 seed로 쓴다 — 같은 사건번호로 두 번 찍으면 같아야 한다
        seedp = (p.get("key") or "").replace("PRE-TEST-NAME-", "")
        exp = _name_line_ref(p.get("parties") or "", "2026 타경 8800" + seedp)
        if p.get("once") != p.get("twice"):
            out2.append("같은 사건을 두 번 인쇄했는데 이름표가 다름 «%s» vs «%s»" % (p.get("once"), p.get("twice")))
        if not p.get("once"):
            out2.append("인쇄면 이름표가 비어 있음: %s" % p.get("key"))
        elif p.get("once") != exp:
            out2.append("인쇄면 이름표가 규칙과 다름 «%s»(기대 «%s»)" % (p.get("once"), exp))
    if out2:
        out.append(("전체", "이름표 규칙 시험 %d건 실패: %s" % (len(out2), " / ".join(out2[:4]))))

    # 실데이터 — 화면 nameLine 결과를 같은 규칙으로 다시 계산한 값과 맞춘다(두 구현 대조)
    mode = ctx.get("mode", "bid")
    js2 = """() => {
      const list = [];
      if (typeof RAW !== 'undefined' && Array.isArray(RAW)) RAW.forEach(x => list.push(x));
      if (typeof RAW_D1 !== 'undefined' && Array.isArray(RAW_D1)) RAW_D1.forEach(x => list.push(x));
      if (typeof RAW_DAYS !== 'undefined' && RAW_DAYS) Object.keys(RAW_DAYS).forEach(d => (RAW_DAYS[d] || []).forEach(x => list.push(x)));
      if (typeof PRE_RAW !== 'undefined' && Array.isArray(PRE_RAW)) PRE_RAW.forEach(x => list.push({key: 'PRE-' + x.case, court: x.court, case: String(x.caseDisp || x.case || ''), caseNo: String(x.caseNo || ''), parties: String(x.owner || ''), owner: String(x.owner || '')}));
      const seen = {}, rows = [];
      list.forEach(x => {
        const k = String(x.key || '') || ((x.court || '') + '|' + (x.case || ''));
        if (seen[k]) return;
        seen[k] = 1;
        const p = String(x.parties || x.owner || '');
        const seed = String(x.case || x.caseNo || x.key || '');
        let line = '', err = '';
        try { line = nameLine(p, seed); } catch(e) { err = String(e); }
        rows.push({key: k, case: String(x.case || ''), parties: p, line: line, err: err, n: nameParts(p).length});
      });
      return rows;
    }"""
    try:
        rows = _dom_check(ctx["path"], js2) or []
    except Exception as e:
        out.append(("전체", "실데이터 이름표를 읽지 못함: %s" % e))
        return out
    bad, n4, with_comma = [], 0, 0
    for x in rows:
        if x.get("err"):
            bad.append("%s 오류 «%s»" % (x.get("case"), x.get("err")))
            continue
        if x.get("n", 0) >= 4:
            n4 += 1
        if "," in (x.get("parties") or ""):
            with_comma += 1
        exp = _name_line_ref(x.get("parties") or "", x.get("case") or "", clean=(mode != "bid"))
        if x.get("line") != exp:
            bad.append("%s «%s»(기대 «%s»)" % (x.get("case"), (x.get("line") or "")[:32], exp[:32]))
    if bad:
        out.append(("전체", "이름표 실데이터 불일치 %d건: %s" % (len(bad), " / ".join(bad[:4]))))
    elif not out:
        _note(ctx, "당사자 이름표 — 가상 시험 %d건·인쇄면 3건 통과 · 실데이터 %d건(4명 이상 %d건·이름 여럿 %d건) 두 구현 대조 일치 · 사건번호 고정(같은 사건 2회 동일)"
              % (len(tests), len(rows), n4, with_comma))
    return out


def dm_fitAddrOrder(ctx):
    """[31] 인쇄 주소 축약 순서 — 원본(full) 12→8pt 글씨 크기 먼저, 8pt에도 2줄 초과일 때만 층(nf)·다중번지(cl) 생략 (2026-12-21).

    IF (12pt에서 2줄을 넘으면 글씨를 줄이기 전에 층·번지를 먼저 지움 / 8pt에도 들어가는데 원본을 지움 /
        축약 단계가 8pt 가 아니거나 규칙 문구가 어긋남) → 차단.
    """
    out = []
    src = ""
    try:
        src = open(ctx["path"], encoding="utf-8", errors="ignore").read()
    except Exception:
        pass
    i = src.find("function fitAddr(it){")
    blk = src[i:src.find("\n}", i) + 2] if i >= 0 else ""
    if not blk:
        return [("전체", "fitAddr 함수를 찾지 못함")]
    ls = blk.find("for (var i=0;i<levels.length;i++){")
    nf_i = blk.find("if (nf !== full) steps.push")
    if ls < 0 or nf_i < 0:
        out.append(("전체", "fitAddr 축약 순서를 확인할 수 없음(levels 반복·층 생략 자리 없음)"))
    else:
        depth, j = 0, ls
        while j < len(blk):
            if blk[j] == "{":
                depth += 1
            elif blk[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if nf_i < j:
            out.append(("전체", "fitAddr 순서 이상 — 글씨 크기를 줄이기 전(12pt)에 층 표기 생략을 먼저 시도함"))
        elif "steps.push({t:nf, pt:8" not in blk or "steps.push({t:cl, pt:8" not in blk:
            out.append(("전체", "fitAddr 축약 단계가 8pt 가 아님 — 층·다중번지 생략은 8pt 에서만"))
    js = """(mode) => {
      let arr = [];
      if (mode === 'bid') {
        const mk = (d, x) => { const c = JSON.parse(JSON.stringify(x)); const n = norm(c); arr.push([d, n]); };
        if (typeof RAW !== 'undefined') RAW.forEach(x => mk('RAW', x));
        if (typeof RAW_D1 !== 'undefined') RAW_D1.forEach(x => mk('RAW_D1', x));
        if (typeof RAW_DAYS !== 'undefined') Object.keys(RAW_DAYS).forEach(d => (RAW_DAYS[d] || []).forEach(x => mk(d, x)));
      } else {
        const list = (typeof PRE_ITEMS !== 'undefined' && PRE_ITEMS && PRE_ITEMS.length) ? PRE_ITEMS : buildPreItems();
        list.forEach(x => arr.push(['PRE', x]));
      }
      return arr.map(([d, it]) => {
        const f = fitAddr(it);
        return {d: d, key: String(it.key || ''), court: String(it.court || ''), case: String(it.case || it.caseDisp || ''),
                full: f.full, t: f.t, pt: f.pt, out: !!f.out, rule: f.rule, lines: f.lines,
                L12: linesAt(f.full, 12), L8: linesAt(f.full, 8)};
      });
    }"""
    try:
        rows = _dom_check(ctx["path"], js, ctx.get("mode", "bid")) or []
    except Exception as e:
        out.append(("전체", "fitAddr 검사를 실행하지 못함: %s" % e))
        return out
    bad_big, bad_keep, bad_recover, bad_rule = [], [], [], []
    n12 = n_recover = 0
    for r in rows:
        L12, L8 = r.get("L12"), r.get("L8")
        tag = "%s %s %s" % (r.get("d"), r.get("court"), r.get("case"))
        if L12 is not None and L12 <= 2:
            n12 += 1
            if r.get("out") or r.get("pt") != 12 or r.get("t") != r.get("full"):
                bad_keep.append(tag)
            continue
        if r.get("out") and r.get("pt") != 8:
            bad_big.append("%s(층·번지 생략 %spt)" % (tag, r.get("pt")))
        if L8 is not None and L8 <= 2:
            n_recover += 1
            if r.get("out") or not (r.get("pt") and r.get("pt") < 12):
                bad_recover.append("%s(pt %s)" % (tag, r.get("pt")))
        if r.get("out"):
            if r.get("pt") != 8 or "8pt" not in str(r.get("rule") or ""):
                bad_rule.append("%s(«%s»)" % (tag, r.get("rule")))
        elif r.get("pt") and r.get("pt") < 12:
            if str(r.get("rule") or "") != "%spt 축소" % r.get("pt"):
                bad_rule.append("%s(«%s»)" % (tag, r.get("rule")))
    if bad_big:
        out.append(("전체", "글씨를 줄이기 전에 층·번지를 지운 주소 %d건: %s" % (len(bad_big), ", ".join(bad_big[:4]))))
    if bad_keep:
        out.append(("전체", "12pt에 2줄로 들어가는데 주소를 바꾼 건 %d건: %s" % (len(bad_keep), ", ".join(bad_keep[:4]))))
    if bad_recover:
        out.append(("전체", "8pt 면 2줄에 들어가 원본 주소를 살릴 수 있는데 지운 건 %d건: %s" % (len(bad_recover), ", ".join(bad_recover[:4]))))
    if bad_rule:
        out.append(("전체", "축약 단계·규칙 문구가 어긋난 주소 %d건: %s" % (len(bad_rule), ", ".join(bad_rule[:4]))))
    if not out:
        _note(ctx, "주소 축약 순서 — %d건 중 12pt 원본 2줄 이내 %d건 · 12pt 초과→글씨 축소로 원본 보존 %d건 · 8pt 생략 0건 · 규칙 문구 일치"
              % (len(rows), n12, n_recover))
    return out

_TEN_SAFE_JS = r"""() => {
  const res = {syn: [], c22180: null, sweep: [], err: null};
  try {
    const base = CASES.find(function (x) { return x.id === '2025타경22180'; }) || CASES[0];
    const run = function (name, list, wantG, wantCase) {
      const c = Object.assign({}, base, {tenants: list});
      let T = null, it = null;
      try { T = window.v17.ten(c); it = window.v16.items(c); } catch (e) { res.syn.push({name: name, err: String(e).slice(0, 80)}); return; }
      const g2 = it && it[1] ? it[1].g : null;
      res.syn.push({name: name, caseNo: T.caseNo, g: T.g, g2: g2, unk: (T.unk || []).map(function (x) { return x.name; }), wantG: wantG, wantCase: wantCase});
    };
    run('미전입·대항력 없음', [{name: 'T1', dep: '미상', rent: '-', move: '미전입', fix: '-', div: '미신청', judge: '대항력 없음'}], 'g', 2);
    run('무상 이용·대항력 없음', [{name: 'T2', dep: '미상', rent: '-', move: '미상', fix: '-', div: '미신청', judge: '대항력 없음 · 무상 이용 (소유자 직원)'}], 'g', 2);
    run('무상거주 확인', [{name: 'T3', dep: '미상', rent: '-', move: '미상', fix: '-', div: '미신청', judge: '무상거주 확인'}], 'g', 2);
    run('무상임대(보증금·전입일 공란)', [{name: 'T4', dep: '', rent: '-', move: '', fix: '-', div: '미신청', judge: '무상임대'}], 'g', 2);
    run('임대차 없이 무상 사용', [{name: 'T5', dep: '미상', rent: '-', move: '미상', fix: '-', div: '미신청', judge: '임대차 없이 무상 사용'}], 'g', 2);
    run('대항력 있음 + 무상거주', [{name: 'T6', dep: '미상', rent: '-', move: '2020-01-01', fix: '2020-01-02', div: '미신청', judge: '대항력 있음 · 무상거주'}], 'v', 5);
    run('유상·보증금 미상·대항력 미상', [{name: 'T7', dep: '미상', rent: '-', move: '2020-01-01', fix: '2020-01-02', div: '미신청', judge: '대항력 미상'}], 'v', 5);
    run('전입일 있음·대항력 없음·보증금 빈칸(표시 안 함)', [{name: 'T7b', dep: '', rent: '-', move: '2020-01-01', fix: '-', div: '미신청', judge: '대항력 없음'}], 'g', 2);
    run('전입일 있음·대항력 미상·보증금 빈칸', [{name: 'T7c', dep: '', rent: '-', move: '2020-01-01', fix: '-', div: '미신청', judge: ''}], 'v', 5);
    run('전입일 없음·대항력 없음·보증금 있음', [{name: 'T7d', dep: '10000만', rent: '-', move: '', fix: '-', div: '미신청', judge: '대항력 없음'}], 'r', 7);
    run('전입일 없음·대항력 있음·확정일자·배당요구 있음', [{name: 'T7e', dep: '3000만', rent: '-', move: '', fix: '2020-01-02', div: '2025-01-01', judge: '대항력 있음'}], 'r', 6);
    run('대항력 있음·보증금 미상', [{name: 'T8', dep: '미상', rent: '-', move: '2020-01-01', fix: '2020-01-02', div: '미신청', judge: '대항력 있음'}], 'v', 5);
    run('대항력 있음·보증금 빈칸', [{name: 'T8b', dep: '', rent: '-', move: '2020-01-01', fix: '2020-01-02', div: '미신청', judge: '대항력 있음'}], 'v', 5);
    run('미전입 + 대항력 있음(확정일자·배당요구 누락 → 매우위험 유지)', [{name: 'T9', dep: '1000만', rent: '-', move: '미전입', fix: '-', div: '미신청', judge: '대항력 있음'}], 'v', 3);
    run('임차인 없음', [], 'g', 1);
    run('무상 면제 + 대항력 있음(유상)', [{name: 'A', dep: '미상', move: '미상', judge: '대항력 없음 · 무상 이용'}, {name: 'B', dep: '3000만', move: '2021-01-01', fix: '2021-01-02', div: '2025-01-01', judge: '대항력 있음'}], 'v', 4);
    const T0 = window.v17.ten(base);
    const it0 = window.v16.items(base);
    const t0 = (base.tenants || [])[0] || {};
    res.c22180 = {id: base.id, court: base.court, caseNo: T0.caseNo, g: T0.g, g2: it0[1].g, unk: T0.unk.map(function (x) { return x.name; }),
      sub: t0.sub || '', src: t0.src || '', move: t0.move || '', judge: t0.judge || ''};
    const rule = function (t) {
      const j = String((t && (t.judge || t.resist)) || '');
      if (/대항력\s*있음/.test(j)) return false;
      const mv = String((t && t.move) || '') + ' ' + String((t && t.work) || '');
      if (/미전입/.test(mv)) return true;
      const s = j + ' ' + String((t && (t.note || t.memo || t.remark)) || '');
      return /무상|임대차\s*없/.test(s);
    };
    CASES.forEach(function (c) {
      let T = null;
      try { T = window.v17.ten(c); } catch (e) { return; }
      (c.tenants || []).forEach(function (t) {
        if (rule(t)) res.sweep.push({id: c.id, name: t.name || '', inUnk: (T.unk || []).indexOf(t) >= 0, g: T.g, caseNo: T.caseNo});
      });
    });
  } catch (e) { res.err = String(e).slice(0, 160); }
  return res;
}"""

_TEN_SAFE_OPEN_JS = """(cid) => {
  try {
    if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
    var c = CASES.find(function (x) { return x.id === cid; }) || CASES[0];
    state.v13SkipStage = true;
    proceedOpenCase(c.uid || c.id);
    state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    var h = document.querySelector('#v16-item-ten .v16-item-h');
    if (h) h.click();
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_TEN_SAFE_DOM_JS = r"""() => {
  const it = document.getElementById('v16-item-ten');
  if (!it) return {err: 'v16-item-ten 없음'};
  const body = it.querySelector('.v16-body');
  const rows = Array.from(it.querySelectorAll('table.v16-ten tbody tr.data')).map(function (tr) {
    return Array.from(tr.children).map(function (td) { return td.textContent.replace(/\s+/g, ' ').trim(); });
  });
  return {
    g: it.getAttribute('data-g'),
    gv: (it.querySelector('.v16-gv') || {}).textContent || '',
    head: (it.querySelector('.v16-item-h') || {}).textContent || '',
    bodyText: body ? body.textContent : '',
    whoSub: Array.from(it.querySelectorAll('td.who .sub')).map(function (e) { return e.textContent; }),
    whoSrc: Array.from(it.querySelectorAll('td.who .src')).map(function (e) { return e.textContent; }),
    /* 2026-12-29 (시트1 325~328행 B안 v4): 값 옆 출처 꼬리표(.ms.tg)로 정보출처를 보여준다 */
    tags: Array.from(it.querySelectorAll('table.v16-ten tbody td .ms.tg')).map(function (e) { return e.textContent; }),
    srcBadge: it.querySelectorAll('td.who .src').length,
    moves: Array.from(it.querySelectorAll('tbody tr.data td.dt')).map(function (e) { return e.textContent.replace(/\s+/g, ' ').trim(); }),
    rows: rows
  };
}"""


def search_tenNoDepSafe(ctx):
    """②번 미전입·무상 → 안전(녹색) + 2026-12-29(시트1 319~320행) 확정 규칙 — ① 판정 함수 실측(미전입·무상 5종 → 안전 g · 대항력 있음·대항력 미상 보증금 미상 → 위험 v 유지 · 전입일 있음+대항력없음+보증금 빈칸 → 표시 안 함 g · 전입일 없음+대항력없음 → 위험 r · 전입일 없음+대항력 있음(확정일자·배당요구 있음) → r · 미전입+대항력 있음(확정일자 누락) → v 유지 · 임차인 없음 g) ② 2025타경22180 ②번 안전(g)·점포임차인·-현황·미전입 표시 ③ 41건 전수에서 미전입·무상 임차인이 unk(매우위험)로 잡히지 않음."""
    out = []
    path = ctx["path"]
    try:
        _get_page(path)
    except Exception as e:
        return [("②", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    r = None
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_timeout(220)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        pg.wait_for_timeout(40)
        r = pg.evaluate(_TEN_SAFE_JS)
        if r.get("err"):
            out.append(("②", "판정 함수를 재지 못했습니다: %s" % r["err"]))
        for s in r.get("syn") or []:
            nm = s.get("name") or "?"
            if s.get("err"):
                out.append(("미전입·무상 판정", "«%s» 시험 중 오류: %s" % (nm, s["err"])))
                continue
            wg = s.get("wantG")
            if s.get("g") != wg or s.get("g2") != wg:
                out.append(("② 판정", "«%s» 임차인은 «%s»이어야 하는데 ②=%s(사례 %s)입니다(unk %s)" % (nm, wg, s.get("g2"), s.get("caseNo"), s.get("unk"))))
            elif s.get("wantCase") is not None and s.get("caseNo") != s.get("wantCase"):
                out.append(("② 판정", "«%s» 판정 사례번호가 %s인데 %s여야 합니다" % (nm, s.get("caseNo"), s.get("wantCase"))))
        c0 = r.get("c22180") or {}
        if c0.get("g") != "g" or c0.get("g2") != "g":
            out.append(("2025타경22180", "②번 등급이 «%s»(사례 %s)인데 «안전(g)»이어야 합니다" % (c0.get("g2"), c0.get("caseNo"))))
        if c0.get("caseNo") != 2:
            out.append(("2025타경22180", "②번 판정 사례번호가 %s인데 2(대항력 있는 임차인 없음)여야 합니다" % c0.get("caseNo")))
        if c0.get("unk"):
            out.append(("2025타경22180", "②번 미상(unk)에 «%s»가 남아 있습니다" % ", ".join(c0.get("unk") or [])))
        if c0.get("sub") != "점포임차인":
            out.append(("2025타경22180 원문", "tenants[0].sub가 «%s»인데 «점포임차인»이어야 합니다" % c0.get("sub")))
        if c0.get("src") != "-현황":
            out.append(("2025타경22180 원문", "tenants[0].src가 «%s»인데 «-현황»이어야 합니다" % c0.get("src")))
        if c0.get("move") != "미전입":
            out.append(("2025타경22180 원문", "tenants[0].move가 «%s»인데 «미전입»이어야 합니다" % c0.get("move")))
        if "대항력 없음" not in (c0.get("judge") or "") or "무상" not in (c0.get("judge") or ""):
            out.append(("2025타경22180 원문", "tenants[0].judge가 «%s»인데 «대항력 없음 · 무상 이용»이어야 합니다" % c0.get("judge")))
        sweep = r.get("sweep") or []
        bad_sweep = [x for x in sweep if x.get("inUnk")]
        if not sweep:
            out.append(("41건 전수", "41건에서 미전입·무상 임차인 사례를 찾지 못했습니다"))
        if bad_sweep:
            out.append(("41건 전수", "미전입·무상 임차인이 unk(매우위험)로 잡힌 사건 %d건: %s" % (len(bad_sweep), ", ".join("%s(%s)" % (x.get("id"), x.get("name")) for x in bad_sweep[:5]))))
        ok = pg.evaluate(_TEN_SAFE_OPEN_JS, "2025타경22180")
        if ok != "ok":
            out.append(("2025타경22180 화면", "화면을 열지 못했습니다(%s)" % ok))
        else:
            pg.wait_for_timeout(100)
            dom = pg.evaluate(_TEN_SAFE_DOM_JS)
            if dom.get("err"):
                out.append(("2025타경22180 화면", dom["err"]))
            else:
                if dom.get("g") != "g" or (dom.get("gv") or "").strip() != "안전":
                    out.append(("2025타경22180 화면", "②번 머리줄이 «%s»(«%s»)인데 «안전»(g)이어야 합니다" % (dom.get("gv"), dom.get("g"))))
                if "②" not in (dom.get("head") or ""):
                    out.append(("2025타경22180 화면", "②번 항목 머리줄을 찾지 못했습니다"))
                if "점포임차인" not in (dom.get("whoSub") or []):
                    out.append(("2025타경22180 화면", "점유자 칸에 «점포임차인»이 표시되지 않았습니다(%s)" % (dom.get("whoSub"),)))
                if not any("현황조사" in x for x in (dom.get("tags") or [])):
                    out.append(("2025타경22180 화면", "값 옆 정보출처 꼬리표에 «(현황조사)»가 없습니다(%s)" % (dom.get("tags"),)))
                if dom.get("srcBadge"):
                    out.append(("2025타경22180 화면", "이름 칸에 옛 중복 출처 딱지(.src)가 남아 있습니다(2026-12-29 B안 v4 삭제)"))
                if not any("미전입" in m for m in (dom.get("moves") or [])):
                    out.append(("2025타경22180 화면", "전입일/사업자등록일 칸에 «미전입»이 표시되지 않았습니다(%s)" % (dom.get("moves"),)))
        if errs:
            out.append(("콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        if not out:
            _nsyn = r.get("syn") or []
            _note(ctx, "②번 미전입·무상 → 안전(녹색) + 2026-12-29 확정 규칙: 판정 시험 %d종(안전 g %d·위험 r %d·매우위험 v %d)·41건 미전입·무상 %d건 unk 0 · 2025타경22180 ② 안전(g)·점포임차인·현황조사·미전입 표시 통과" % (len(_nsyn), sum(1 for x in _nsyn if x.get("wantG") == "g"), sum(1 for x in _nsyn if x.get("wantG") == "r"), sum(1 for x in _nsyn if x.get("wantG") == "v"), len(sweep)))
    except Exception as e:
        out.append(("②", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:
                pass
    return out


_RISK_LIVE_EXP_JS = """() => {
  const P = {g: 10, y: 35, r: 70, v: 95};
  const K = ['g', 'y', 'r', 'v'];
  return CASES.map(function (c) {
    let it = null, rs = null, err = null;
    try { it = window.v16.items(c); rs = window.v16.risk ? window.v16.risk(c) : null; } catch (e) { err = String(e).slice(0, 100); }
    let top = 0;
    (it || []).forEach(function (x) { const k = K.indexOf(x.g); if (k > top) top = k; });
    const grade = K[top];
    return {id: c.id, uid: c.uid || c.id, court: c.court, gs: (it || []).map(function (x) { return x.g; }).join(''), g2: it && it[1] ? it[1].g : null,
      grade: grade, pct: P[grade], zone: top, name: {g: '안전', y: '주의', r: '위험', v: '매우위험'}[grade],
      risk: rs ? {grade: rs.grade, pct: rs.pct, zone: rs.zone, name: rs.name} : null,
      counts: it ? window.v16.counts(it) : null, err: err};
  });
}"""

_RISK_LIVE_OPEN_JS = """(uid) => {
  try {
    var c = CASES.find(function (x) { return (x.uid || x.id) === uid; }) || CASES.find(function (x) { return x.id === uid; });
    if (!c) return 'case_nf';
    state.v13SkipStage = true;
    proceedOpenCase(c.uid || c.id);
    state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_RISK_LIVE_READ_JS = r"""() => {
  const led = document.getElementById('v16led');
  if (!led) return {err: 'v16led 없음'};
  const api = window.__v16led || {};
  const items = Array.from(document.querySelectorAll('#v16-zone .v16-item')).map(function (x) { return x.getAttribute('data-g'); }).join('');
  const lamps = Array.from(document.querySelectorAll('#v16-root .v16-lamps')).map(function (x) { return x.innerText.replace(/\s+/g, ' ').trim(); });
  const zoneOf = function (sel) { return Array.from(document.querySelectorAll(sel)).map(function (x) { return x.getAttribute('data-z'); }).join(','); };
  return {id: (state.curCase || {}).id || '', grade: led.getAttribute('data-grade'), pct: led.getAttribute('data-pct'),
    items: items, lamps: lamps, tenG: (document.getElementById('v16-item-ten') || {getAttribute: function () { return null; }}).getAttribute('data-g'),
    target: api.target ? api.target() : null, pctApi: api.pct ? api.pct() : null, gradeApi: api.grade ? api.grade() : null, mode: api.mode ? api.mode() : null,
    zval: (document.getElementById('v16led-zval') || {}).textContent || '', zname: (document.getElementById('v16led-zname') || {}).textContent || '',
    lgr: (document.getElementById('v16led-lgr') || {}).textContent || '', mark: (document.getElementById('v16led-mark') || {style: {}}).style.left || '',
    segOn: zoneOf('#v16led-bar .v16led-seg.on'), lglOn: zoneOf('#v16led .v16led-lgl span.on')};
}"""

_RISK_LIVE_G10_JS = """() => {
  try {
    const led = document.getElementById('v16led');
    if (!led) return {err: 'v16led 없음'};
    const og = led.getAttribute('data-grade'), op = led.getAttribute('data-pct');
    led.setAttribute('data-grade', 'g'); led.setAttribute('data-pct', '10');
    const inst = window.__v16ledMount ? window.__v16ledMount() : null;
    const out = inst ? {target: inst.target(), pct: inst.pct ? inst.pct() : null, grade: inst.grade ? inst.grade() : null, zoneName: inst.zoneName()} : {err: 'mount 실패'};
    out.zname = (document.getElementById('v16led-zname') || {}).textContent || '';
    out.lgr = (document.getElementById('v16led-lgr') || {}).textContent || '';
    out.segOn = Array.from(document.querySelectorAll('#v16led-bar .v16led-seg.on')).map(function (x) { return x.getAttribute('data-z'); }).join(',');
    led.setAttribute('data-grade', og); led.setAttribute('data-pct', op);
    return out;
  } catch (e) { return {err: String(e).slice(0, 120)}; }
}"""


def search_riskGaugeLive(ctx):
    """위험 계기판·신호등 실연동 — ① ①~⑦ 판정(items16)의 가장 높은 등급 1개로 고정 점수(g 10·y 35·r 70·v 95%)를 계산해 계기판 data-grade/data-pct·바늘 목표각·상태 문구·눈금에 반영 ② 41건 전수에서 사건마다 다른 %가 나오고(수동 고정값 0건) ②번 등급·4색 신호등 개수 2곳이 ①~⑦ 판정과 100% 일치 ③ 2025타경22180 안착 실측 + 안전(g) 10% 경로 실측."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for bad, nm in (("target = zoneCenter(2)", "계기판 목표각이 «위험» 구간 가운데(62.5%)로 고정된 옛 코드"),
                    ("ignite(zoneCenter(2))", "계기판 시작 목표가 «위험» 구간 가운데로 고정된 옛 코드")):
        if bad in raw:
            out.append(("고정값 제거", "파일에 %s가 남아 있습니다" % nm))
    sig = _inj_json(raw, _INJ_SB, _INJ_SE, "__3P_SIGNAL")
    if sig is None:
        out.append(("점수표", "신호등 조견표 주입 블록(/*:3P_SIGNAL_INJECT_BEGIN:*/ … window.__3P_SIGNAL = JSON)이 없습니다"))
    sp = {k: ((sig or {}).get("등급") or {}).get(k, {}).get("계기판") for k in ("g", "y", "r", "v")}
    if sp != {"g": 10, "y": 35, "r": 70, "v": 95}:
        out.append(("점수표", "신호등 조견표 계기판 점수(안전 g 10 · 주의 y 35 · 위험 r 70 · 매우위험 v 95)가 다릅니다: %s" % sp))
    raw_wo = _strip_inj(raw)
    if "RISK16_SCORE" in raw_wo:
        out.append(("점수표", "옛 계기판 점수 상수(RISK16_SCORE)가 본문에 남아 있습니다 — 신호등 조견표가 유일한 입력이어야 합니다"))
    if "SCORES = [10, 35, 70, 95]" in raw_wo:
        out.append(("점수표", "옛 계기판 점수 배열(v16led SCORES = [10, 35, 70, 95])이 본문에 남아 있습니다"))
    if "ledDash16(c)" not in raw:
        out.append(("연동", "ledDash16(c) 호출이 없습니다(사건을 넘기지 않음)"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("계기판", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_timeout(450)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        pg.wait_for_timeout(60)
        exp = pg.evaluate(_RISK_LIVE_EXP_JS) or []
        if len(exp) != 41:
            out.append(("41건 전수", "사건이 %d건인데 41건이어야 합니다" % len(exp)))
        for e in exp:
            if e.get("err"):
                out.append((e.get("id") or "?", "①~⑦ 판정 실패: %s" % e["err"]))
            if not e.get("risk"):
                out.append((e.get("id") or "?", "계기판 점수 함수(v16.risk)가 없습니다"))
            elif e["risk"].get("grade") != e["grade"] or e["risk"].get("pct") != e["pct"] or e["risk"].get("zone") != e["zone"]:
                out.append((e.get("id") or "?", "점수 함수 결과(«%s»·%s%%)가 ①~⑦ 최고 등급(«%s»·%s%%)과 다릅니다" % (e["risk"].get("grade"), e["risk"].get("pct"), e["grade"], e["pct"])))
        seen = {}
        for e in exp:
            if e.get("err") or not e.get("risk"):
                continue
            uid = e.get("uid") or e.get("id")
            ok = pg.evaluate(_RISK_LIVE_OPEN_JS, uid)
            if ok != "ok":
                out.append((e.get("id") or "?", "사건 화면을 열지 못했습니다(%s)" % ok))
                continue
            pg.wait_for_timeout(80)
            d = pg.evaluate(_RISK_LIVE_READ_JS)
            if d.get("err"):
                out.append((e.get("id") or "?", d["err"]))
                continue
            tag = e.get("id") or "?"
            seen[str(d.get("pct"))] = seen.get(str(d.get("pct")), 0) + 1
            if d.get("grade") != e["grade"] or str(d.get("pct")) != str(e["pct"]):
                out.append((tag, "계기판 표시(«%s»·%s%%)가 ①~⑦ 판정(«%s»·%s%%)과 다릅니다" % (d.get("grade"), d.get("pct"), e["grade"], e["pct"])))
            if d.get("gradeApi") != e["grade"] or str(d.get("pctApi")) != str(e["pct"]) or abs((d.get("target") or 0) - (150 + e["pct"] * 2.4)) > 0.01:
                out.append((tag, "계기판 바늘 목표(각 %s·점수 %s·등급 %s)가 ①~⑦ 판정(%s%%·%s)과 다릅니다" % (d.get("target"), d.get("pctApi"), d.get("gradeApi"), e["pct"], e["grade"])))
            if d.get("items") != e["gs"]:
                out.append((tag, "화면 ①~⑦ 등급(«%s»)이 판정 함수(«%s»)와 다릅니다" % (d.get("items"), e["gs"])))
            if d.get("tenG") != e.get("g2"):
                out.append((tag, "화면 ②번 등급(«%s»)이 판정 함수(«%s»)와 다릅니다" % (d.get("tenG"), e.get("g2"))))
            cn = e.get("counts") or {}
            want = "●안전(%s) / ●주의(%s) / ●위험(%s) / ●매우위험(%s)" % (cn.get("g"), cn.get("y"), cn.get("r"), cn.get("v"))
            lamps = d.get("lamps") or []
            if len(lamps) != 2:
                out.append((tag, "4색 신호등 요약 줄이 2곳이어야 하는데 %d곳입니다" % len(lamps)))
            for l in lamps:
                if l != want:
                    out.append((tag, "4색 신호등 개수(«%s»)가 ①~⑦ 판정(«%s»)과 다릅니다" % (l, want)))
        if len(seen) < 3:
            out.append(("전수 분포", "41건의 계기판 %%가 %d가지(%s)뿐입니다 — 사건별로 갈려야 합니다" % (len(seen), seen)))
        allowed = {"10", "35", "70", "95"}
        if any(k not in allowed for k in seen):
            out.append(("전수 분포", "계기판 %%에 고정값(62~63%% 등)이 섞여 있습니다: %s" % sorted(seen)))
        if "62" in seen or "63" in seen:
            out.append(("전수 분포", "옛 고정값 62~63%%가 남아 있습니다"))
        ok = pg.evaluate(_RISK_LIVE_OPEN_JS, "2025타경22180")
        e80 = next((x for x in exp if x.get("id") == "2025타경22180"), None)
        if ok != "ok" or e80 is None:
            out.append(("2025타경22180 안착", "화면을 열지 못했습니다(%s)" % ok))
        else:
            pg.wait_for_timeout(4300)
            d = pg.evaluate(_RISK_LIVE_READ_JS)
            if d.get("mode") != "idle":
                out.append(("2025타경22180 안착", "4.3초 뒤에도 바늘이 자리를 잡지 못했습니다(상태 %s)" % d.get("mode")))
            zlo = int(round(e80["zone"] * 25))
            zhi = zlo + 25
            try:
                zv80 = int(float(str(d.get("zval")).strip()))
            except Exception:
                zv80 = None
            if zv80 is None or not (zlo + 1 <= zv80 <= zhi - 1):
                out.append(("2025타경22180 안착", "퍼센트 글씨(«%s»)가 %d~%d%% 구간 안이 아닙니다" % (d.get("zval"), zlo, zhi)))
            if str(d.get("pctApi")) != str(e80["pct"]):
                out.append(("2025타경22180 안착", "계기판 계산 점수(«%s»)가 %s%%가 아닙니다" % (d.get("pctApi"), e80["pct"])))
            if (d.get("zname") or "").strip() != e80["name"]:
                out.append(("2025타경22180 안착", "상태 문구가 «%s»인데 «%s»여야 합니다" % (d.get("zname"), e80["name"])))
            try:
                mk80 = float(str(d.get("mark") or "").replace("%", "").strip())
            except Exception:
                mk80 = None
            if mk80 is None or not (zlo + 1 <= mk80 <= zhi - 1):
                out.append(("2025타경22180 안착", "눈금 표시(«%s»)가 %d~%d%% 구간 안이 아닙니다" % (d.get("mark"), zlo, zhi)))
            if str(d.get("segOn")) != str(e80["zone"]) or str(d.get("lglOn")) != str(e80["zone"]):
                out.append(("2025타경22180 안착", "위험 단계 막대·글씨 표시가 %s구간이어야 하는데 막대 %s·글씨 %s입니다" % (e80["zone"], d.get("segOn"), d.get("lglOn"))))
            _note(ctx, "위험 계기판 실연동(2025타경22180): ①~⑦ %s → 최고 «%s» → 목표 %s%% · 안착 %s%%(«%s») · 바늘 %.0f도 · 막대·눈금 %s구간"
                  % (e80["gs"], e80["grade"], e80["pct"], d.get("zval"), d.get("zname"), d.get("target") or 0, d.get("segOn")))
        g10 = pg.evaluate(_RISK_LIVE_G10_JS)
        if g10.get("err"):
            out.append(("안전(g) 10% 경로", g10["err"]))
        else:
            if abs((g10.get("target") or 0) - 174) > 0.01 or str(g10.get("pct")) != "10" or g10.get("grade") != "g":
                out.append(("안전(g) 10% 경로", "안전 데이터를 넣었을 때 바늘 목표(%.1f도)와 점수(%s%%)가 174도·10%%가 아닙니다" % (g10.get("target") or 0, g10.get("pct"))))
            if (g10.get("zname") or "").strip() != "안전" or (g10.get("lgr") or "").strip() != "0 ~ 25%":
                out.append(("안전(g) 10% 경로", "상태 문구·범위가 «%s»·«%s»인데 «안전»·«0 ~ 25%%»여야 합니다" % (g10.get("zname"), g10.get("lgr"))))
        if errs:
            out.append(("콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        if not out:
            dist = ", ".join("%s%%×%d건" % (k, seen[k]) for k in sorted(seen, key=lambda x: -int(x)))
            _note(ctx, "위험 계기판·신호등 실연동: 41건 전수 — 계기판 %% 분포 %s(고정값 0건) · ①~⑦ 등급·②번 등급·4색 신호등 요약 2곳 100%% 일치 · 안전(g) 10%% 경로 174도 통과" % dist)
    except Exception as e:
        out.append(("계기판", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:
                pass
    return out


_BATCH_READ_JS = r"""() => {
  const qa = s => Array.from(document.querySelectorAll(s));
  const txt = e => e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const rgb = c => { const m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
  const R = e => { if (!e) return null; const r = e.getBoundingClientRect(); return {l: r.left, t: r.top, r: r.right, b: r.bottom, w: r.width, h: r.height}; };
  const out = { err: '' };
  try {
    const root = document.getElementById('v16-root');
    if (!root) return { err: 'v16-root 없음' };
    const pin = document.getElementById('v16-tbl-pin');
    const ks = Array.from(pin.querySelectorAll('.v16-k')), vs = Array.from(pin.querySelectorAll('.v16-v'));
    const iBid = ks.findIndex(e => txt(e) === '입찰일');
    const kEl = ks[iBid], vEl = vs[iBid], kDep = ks[iBid + 1], vDep = vs[iBid + 1];
    out.bid = {
      kCls: kEl ? kEl.className : '', vCls: vEl ? vEl.className : '', depKCls: kDep ? kDep.className : '', depVCls: vDep ? vDep.className : '',
      kCol: rgb(kEl ? getComputedStyle(kEl).color : ''), vCol: rgb(vEl ? getComputedStyle(vEl).color : ''),
      depKCol: rgb(kDep ? getComputedStyle(kDep).color : ''), depVCol: rgb(vDep ? getComputedStyle(vDep).color : ''),
      depSmCol: rgb(vDep && vDep.querySelector('.sm') ? getComputedStyle(vDep.querySelector('.sm')).color : ''),
      time: (function () { const t = vEl ? vEl.querySelector('.v16-bidtime') : null; if (!t) return null; const sp = Array.from(t.children).map(function (c) { return { txt: txt(c), top: Math.round(c.getBoundingClientRect().top * 10) / 10, fs: parseFloat(getComputedStyle(c).fontSize), col: rgb(getComputedStyle(c).color) }; }); return { txt: txt(t), sp: sp, fs: parseFloat(getComputedStyle(t).fontSize), col: rgb(getComputedStyle(t).color), inCell: !!(t.closest('.v16-v') === vEl), rowH: Math.round(vEl.getBoundingClientRect().height * 10) / 10 }; })()
    };
    const q1 = document.getElementById('v16-item-q1');
    const q1lead = q1.querySelector('.v16-lead');
    const q1tt = q1.querySelector('.v16-item-h');
    out.q1 = { lead: txt(q1lead), leadCol: rgb(getComputedStyle(q1lead).color), gap: Math.round((q1lead.getBoundingClientRect().top - q1tt.getBoundingClientRect().bottom) * 10) / 10 };
    const q3 = document.getElementById('v16-item-q3');
    out.q3 = {
      cnt: q3.querySelectorAll('.v18-q3cnt').length,
      leg: txt(q3.querySelector('.v18-q3leg')),
      legR: R(q3.querySelector('.v18-q3leg')), listR: R(q3.querySelector('.v18-q3')),
      legML: q3.querySelector('.v18-q3leg') ? getComputedStyle(q3.querySelector('.v18-q3leg')).marginLeft : null
    };
    out.q3items = Array.from(q3.querySelectorAll('.v18-q3 > li')).map(function (li) {
      return {
        n: li.getAttribute('data-n'), st: (String(li.className).match(/st-(o|x|na)/) || [])[1] || '',
        opts: Array.from(li.querySelectorAll('.qt .v18-opt')).map(function (o) { return { t: txt(o), ck: !!(o.querySelector('input') || {}).checked, deco: getComputedStyle(o).textDecorationLine, col: rgb(getComputedStyle(o).color), cls: o.className }; }),
        sub: Array.from(li.querySelectorAll('.v18-q3sub .v18-opt')).map(function (o) { return { t: txt(o), ck: !!(o.querySelector('input') || {}).checked, col: rgb(getComputedStyle(o).color), cls: o.className }; })
      };
    });
    const ten = document.getElementById('v16-item-ten');
    const who = ten.querySelector('.v16-ten td.who');
    out.ten = {
      whoTxt: txt(who),
      subBefore: who && who.querySelector('.sub') ? getComputedStyle(who.querySelector('.sub'), '::before').content : null,
      srcBefore: who && who.querySelector('.src') ? getComputedStyle(who.querySelector('.src'), '::before').content : null,
      srcTxt: txt(who && who.querySelector('.src')), subTxt: txt(who && who.querySelector('.sub')),
      /* 2026-12-29 (시트1 325~328행 B안 v4): 이름 칸 중복 딱지(.src) 삭제 → 값 옆 출처 꼬리표(.ms.tg) */
      tags: Array.from(ten.querySelectorAll('.v16-ten tbody td .ms.tg')).map(txt),
      srcBadge: !!(who && who.querySelector('.src')),
      moveTxt: txt(ten.querySelector('.v16-ten tbody tr.data td.dt')),
      dates: Array.from(ten.querySelectorAll('.v16-tendates .v16-dv')).map(txt),
      dsub: txt(ten.querySelector('.v16-tendates .v16-dsub')),
      critRows: Array.from(ten.querySelectorAll('.v16-crit tbody tr')).map(function (tr) { return Array.from(tr.children).map(txt); }),
      ccNoteBB: (function () { const c = ten.querySelector('.v16-crit td.cc-note'); if (!c) return null; const s = getComputedStyle(c); return { w: s.borderBottomWidth, col: rgb(s.borderBottomColor) }; })(),
      cellBB: (function () { const c = ten.querySelector('.v16-crit tbody tr:last-child td'); if (!c) return null; const s = getComputedStyle(c); return { w: s.borderBottomWidth, col: rgb(s.borderBottomColor) }; })(),
      srcMT: who && who.querySelector('.src') ? getComputedStyle(who.querySelector('.src')).marginTop : null,
      srcTop: who && who.querySelector('.src') ? Math.round(who.querySelector('.src').getBoundingClientRect().top) : null,
      subBot: who && who.querySelector('.sub') ? Math.round(who.querySelector('.sub').getBoundingClientRect().bottom) : null
    };
    const occ = document.getElementById('v16-item-occ');
    out.occ = Array.from(occ.querySelectorAll('.v16-lead')).map(function (p) { return { t: txt(p), col: rgb(getComputedStyle(p).color), fs: parseFloat(getComputedStyle(p).fontSize), fw: getComputedStyle(p.querySelector('b') || p).fontWeight, top: Math.round(p.getBoundingClientRect().top) }; });
    out.occNote = occ.querySelectorAll('.v16-note').length;
    out.unreg = txt(document.getElementById('v16-item-unreg').querySelector('.v16-body'));
    out.noown = txt(document.getElementById('v16-item-noown').querySelector('.v16-body'));
    const viol = document.getElementById('v16-item-viol');
    const vtail = viol.querySelector('.v16-violtail');
    out.viol = { txt: txt(viol.querySelector('.v16-body')), tail: txt(vtail), tailCol: vtail ? rgb(getComputedStyle(vtail).color) : null, tailTop: vtail ? Math.round(vtail.getBoundingClientRect().top) : null,
      btnTop: viol.querySelector('.v22-bldg-btn') ? Math.round(viol.querySelector('.v22-bldg-btn').getBoundingClientRect().top) : null, leadBot: Math.round(viol.querySelector('.v16-lead').getBoundingClientRect().bottom) };
    const sim = document.getElementById('v16sim');
    out.sim = {
      ph: qa('#v16sim .v16sim-pct input').map(function (i) { return { id: i.id, ph: i.placeholder, val: i.value }; }),
      intLabel: txt(document.getElementById('sim-int-label')),
      yearLabel: txt(Array.from(document.querySelectorAll('#v16sim-loan .v16sim-lk')).filter(function (e) { return /연이자/.test(txt(e)); })[0]),
      pctCells: Array.from(sim.querySelectorAll('.v16sim-pct')).map(function (e) { return { txt: txt(e), units: e.querySelectorAll('.v16sim-u').length }; }),
      simTxt: txt(sim)
    };
    const cs = getComputedStyle(root);
    out.pal = {
      vars: ['--v16-gsafe', '--v16-gwarn', '--v16-grisk', '--v16-gvdanger'].map(function (k) { return cs.getPropertyValue(k).trim(); }),
      ld: ['--ld-safe', '--ld-warn', '--ld-risk', '--ld-danger'].map(function (k) { return getComputedStyle(document.getElementById('v16led') || root).getPropertyValue(k).trim(); }),
      lamp: Array.from(document.querySelectorAll('#v16-root .v16-warn .v16-lamps .lp')).map(function (e) { return { cls: e.className, col: rgb(getComputedStyle(e).color), dot: rgb(getComputedStyle(e).color) }; }),
      seg: Array.from(document.querySelectorAll('#v16led .v16led-seg')).map(function (e) { return rgb(getComputedStyle(e).backgroundColor); })
    };
    try { if (typeof window.v16.acOpen === 'function') window.v16.acOpen(); } catch (e) { }
    out.tel = txt(document.getElementById('v16-ac-tel'));
    out.telHref = document.getElementById('v16-ac-tel') ? document.getElementById('v16-ac-tel').getAttribute('href') : '';
    try { if (typeof window.v16.acClose === 'function') window.v16.acClose(); } catch (e) { }
    out.synth9 = (function () { try { const c = JSON.parse(JSON.stringify(CASES.find(function (x) { return x.id === '2025타경22180'; }))); c.checks.cond = String(c.checks.cond || '') + ' · 행정재산(국유) 해당'; const q = window.v18.q3(c); return { st9: q[8].st, picks9: q[8].picks || [] }; } catch (e) { return { err: String(e).slice(0, 100) }; } })();
    const c80 = CASES.find(function (x) { return x.id === '2025타경22180'; });
    out.g22180 = { q3: window.v18.q3(c80).map(function (x) { return x.st; }).join(''), grade: window.v18.q3Grade(window.v18.q3(c80)) };
    return out;
  } catch (e) { out.err = String(e).slice(0, 200); return out; }
}"""

_LED_SAMPLE_JS = r"""(async () => {
  const sl = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  const api = window.__v16led || {};
  const out = { z: [], t: [], mode: '' };
  for (let i = 0; i < 45; i++) {
    out.z.push(Number((document.getElementById('v16led-zval') || {}).textContent || 0));
    out.t.push(api.theta ? api.theta() : null);
    await sl(32);
  }
  out.mode = api.mode ? api.mode() : '';
  try {
    const cv = document.getElementById('v16led-canvas');
    const g = api.geom ? api.geom() : null;
    const c = cv.getContext('2d');
    const dpr = cv.width / Math.max(1, g.w);
    const bw = Math.round(g.r * 0.86), bh = Math.round(g.r * 0.5);
    const bx = Math.round((g.cx - bw / 2) * dpr), by = Math.round((g.cy - g.r * 0.30 - bh / 2) * dpr);
    const im = c.getImageData(bx, by, Math.round(bw * dpr), Math.round(bh * dpr)).data;
    let white = 0;
    for (let k = 0; k < im.length; k += 4) { if (im[k] > 200 && im[k + 1] > 200 && im[k + 2] > 200) white++; }
    out.bigWhite = white;
    const nx = g.cx + Math.cos(api.theta() * Math.PI / 180) * g.r * 0.45, ny = g.cy + Math.sin(api.theta() * Math.PI / 180) * g.r * 0.45;
    const nw = Math.round(g.r * 0.16);
    const im2 = c.getImageData(Math.round((nx - nw) * dpr), Math.round((ny - nw) * dpr), Math.round(nw * 2 * dpr), Math.round(nw * 2 * dpr)).data;
    let bright = 0;
    for (let k = 0; k < im2.length; k += 4) { if (im2[k] > 190 || im2[k + 1] > 190 || im2[k + 2] > 190) bright++; }
    out.needlePx = bright;
  } catch (e) { out.pxErr = String(e).slice(0, 80); }
  return out;
})()"""

_LED_SWING_JS = r"""(async () => {
  const sl = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  const api = window.__v16led || {};
  try { api.replay(); } catch (e) { }
  const out = { t: [], mode: '' };
  for (let i = 0; i < 82; i++) { out.t.push(api.theta()); await sl(40); }
  out.mode = api.mode();
  return out;
})()"""

_Q1_LI7_JS = r"""() => {
  const li = document.querySelectorAll('#v16-item-q1 .v16-q1 > li')[6];
  if (!li) return null;
  const m = String(li.className).match(/st-(o|x|na)/);
  const chk = li.querySelector('.v16-q1chk');
  return { st: m ? m[1] : '', deco: chk ? getComputedStyle(chk).textDecorationLine : '', txt: (li.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 90) };
}"""

_Q1_ROAD_SYNTH_JS = r"""(cfg) => {
  try {
    const base = CASES.find(function (x) { return x.id === '2025타경22180'; });
    const c = JSON.parse(JSON.stringify(base));
    c.id = 'SYNTH-ROAD'; c.uid = 'SYNTH-ROAD';
    c.checks = c.checks || {};
    c.checks.offReg = cfg; c.checks.cond = ''; c.violation = ''; c.rawNote = ''; c.rawSurvey = ''; c.survey = ''; c.shareNote = '';
    CASES.push(c);
    state.v13SkipStage = true; proceedOpenCase(c.uid); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    const li = document.querySelectorAll('#v16-item-q1 .v16-q1 > li')[6];
    const m = li ? String(li.className).match(/st-(o|x|na)/) : null;
    const res = m ? m[1] : '?';
    CASES.pop();
    return res;
  } catch (e) { try { CASES.pop(); } catch (x) { } return 'err:' + String(e).slice(0, 100); }
}"""

_ITEMS_UNREG_JS = r"""() => {
  document.querySelectorAll('#v16-zone .v16-item').forEach(function (it) { it.classList.add('open'); });
  const its = Array.from(document.querySelectorAll('#v16-zone .v16-item')).map(function (it) { return it.getAttribute('data-no') + ':' + it.getAttribute('data-g'); });
  const g = function (k) { const e = document.getElementById('v16-item-' + k); return e ? (e.textContent || '') : ''; };
  const txt = function (s) { return String(s || '').replace(/\s+/g, ' ').trim(); };
  return { its: its, unreg: txt(g('unreg')), noown: txt(g('noown')) };
}"""

_OCC_LINES_JS = r"""() => {
  const occ = document.getElementById('v16-item-occ');
  if (!occ) return null;
  const txt = e => e ? String(e.textContent || '').replace(/\s+/g, ' ').trim() : '';
  return Array.from(occ.querySelectorAll('.v16-lead')).map(txt);
}"""


def search_3pBatch261221(ctx):
    """3페이지 2026-12-21 대기 건 일괄(300~332행) — ① 입찰일·입찰보증금 빨간 글씨+시작·마감 시간 두 줄 · ① 안내 빨간 글씨·제목 밑 바짝 · ② 정보출처·권원·미전입 표시 · 최선순위설정일 두 날짜 나란히+앞선 날짜 기준 · ③ 개수 삭제·상자 범례 왼쪽·기타 체크·5) 가로선·9) 다섯 항목만 예 · ④ 점유 안내 4가지 · ⑤ 안내 한 줄 삭제 · ⑦ 빨간 안내 밑 줄+버튼 아래 · Ⅲ %% 중복 0·투자 기간 기준 문구 연동 · 신호등·계기판·막대 색 통일 · 전화 상담 문구."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok in ("placeholder=\"%\"", "사무실 바로 전화", "충분히 있을 수 있습니다", "※ 건물만 매각·대지권 미등기·토지 별도등기는 등기부등본으로 최종 확인이 필요합니다", "건축물대장 열람으로 최종 확인해 보시고", "명도 비용·기간은 점유 형태에 따라 달라지므로"):
        if tok in raw:
            out.append(("파일", "«%s»가 파일에 남아 있습니다" % tok))
    for tok, nm in (("sim-int-label", "대출이자 기간 기준 라벨"), ("v16-bidtime", "입찰 시간 두 줄"), ("firstRightList16", "최선순위설정일 목록"), ("v16-violtail", "⑦ 빨간 안내 줄"), ("v18-cbx", "③ 상자 범례"), ("📞 전화 상담", "전화 상담 버튼"), ("v16-bidred", "입찰일 빨간 글씨"), ("occLines16", "④ 점유 안내 규칙")):
        if tok not in raw:
            out.append(("파일", "«%s»(%s)가 파일에 없습니다" % (tok, nm)))
    for hx in ("0FA35C", "C99200", "EF2B4B", "BF2BD6"):
        if raw.count("#" + hx) < 3:
            out.append(("색 통일", "색값 #%s 가 신호등·계기판·막대에 모두 들어 있지 않습니다(%d곳)" % (hx, raw.count("#" + hx))))
    if "21.02.21" in raw:
        out.append(("기준표", "고정 글씨 «21.02.21»이 남아 있습니다"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("일괄", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(220)
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경22180")
        if ok != "ok":
            return out + [("일괄", "2025타경22180 화면을 열지 못했습니다(%s)" % ok)]
        pg.wait_for_timeout(130)
        pg.evaluate("() => { document.querySelectorAll('#v16-zone .v16-item').forEach(function (it) { it.classList.add('open'); }); }")
        pg.wait_for_timeout(80)
        r = pg.evaluate(_BATCH_READ_JS)
        if r.get("err"):
            return out + [("일괄", "화면을 읽지 못했습니다: %s" % r.get("err"))]
        red = lambda c: bool(c) and c[0] >= 150 and c[1] <= 90 and c[2] <= 90 and (c[0] - max(c[1], c[2])) >= 60
        b = r.get("bid") or {}
        for nm, col in (("입찰일 이름", b.get("kCol")), ("입찰일 값", b.get("vCol")), ("입찰보증금 이름", b.get("depKCol")), ("입찰보증금 값", b.get("depVCol")), ("입찰보증금 괄호", b.get("depSmCol")), ("입찰 시간", (b.get("time") or {}).get("col"))):
            if not red(col):
                out.append(("입찰일 빨강", "%s가 빨간 글씨가 아닙니다(%s)" % (nm, col)))
        for nm, cl in (("입찰일", b.get("kCls")), ("입찰일 값", b.get("vCls")), ("입찰보증금", b.get("depKCls")), ("입찰보증금 값", b.get("depVCls"))):
            if "v16-bidred" not in (cl or ""):
                out.append(("입찰일 빨강", "%s 칸에 빨간 글씨 표시가 없습니다(%s)" % (nm, cl)))
        t = b.get("time") or {}
        if not t:
            out.append(("입찰 시간", "입찰일 옆 시작·종료 시간이 없습니다"))
        else:
            sp = t.get("sp") or []
            if len(sp) != 2 or sp[0].get("txt") != "10:00 시작" or sp[1].get("txt") != "11:10 마감":
                out.append(("입찰 시간", "시작·종료 시간 두 줄이 «10:00 시작»·«11:10 마감»이 아닙니다(%s)" % (sp,)))
            elif not (sp[0]["top"] < sp[1]["top"] and sp[1]["top"] - sp[0]["top"] < 16):
                out.append(("입찰 시간", "시작·종료 시간이 한 줄 안 위·아래 두 줄로 놓이지 않았습니다(%s / %s)" % (sp[0]["top"], sp[1]["top"])))
            if (t.get("fs") or 99) > 12:
                out.append(("입찰 시간", "입찰 시간 글씨가 작지 않습니다(%.1fpx)" % t.get("fs")))
            if not t.get("inCell"):
                out.append(("입찰 시간", "입찰 시간이 입찰일 칸 밖에 있습니다"))
            if not red(t.get("col")):
                out.append(("입찰 시간", "입찰 시간이 빨간 글씨가 아닙니다(%s)" % (t.get("col"),)))
            if (t.get("rowH") or 0) > 40:
                out.append(("입찰 시간", "입찰일 줄 높이가 %.1fpx로 커졌습니다(36.4 유지)" % t.get("rowH")))
        q1 = r.get("q1") or {}
        if not red(q1.get("leadCol")):
            out.append(("① 안내", "①번 안내 문구가 빨간 글씨가 아닙니다(%s)" % (q1.get("leadCol"),)))
        if (q1.get("gap") or 0) > 4:
            out.append(("① 안내", "①번 제목과 안내 문구 사이가 %.1fpx로 떨어져 있습니다(4px 이하)" % q1.get("gap")))
        q3 = r.get("q3") or {}
        if q3.get("cnt"):
            out.append(("③ 범례", "③번 상단 개수 상자(.v18-q3cnt)가 %d개 남아 있습니다" % q3.get("cnt")))
        for tok in ("예 = 해당 있음(위험)", "아니요 = 해당 없음(안전)", "가로줄 = 서류로 판단 불가"):
            if tok not in (q3.get("leg") or ""):
                out.append(("③ 범례", "범례에 «%s»가 없습니다(%s)" % (tok, q3.get("leg"))))
        lr, nr = q3.get("legR") or {}, q3.get("listR") or {}
        if abs((lr.get("l") or 0) - (nr.get("l") or 0)) > 3:
            out.append(("③ 범례", "범례가 왼쪽으로 오지 않았습니다(범례 %.0f · 목록 %.0f)" % (lr.get("l") or 0, nr.get("l") or 0)))
        it = r.get("q3items") or []
        if len(it) != 9:
            out.append(("③ 판정", "③번 질문이 9개가 아닙니다(%d)" % len(it)))
        else:
            for i5 in (it[4],):
                for o in (i5.get("opts") or []):
                    if "line-through" not in (o.get("deco") or ""):
                        out.append(("5) 가로선", "5) 판정 불가 줄 «%s»에 가로선(취소선)이 없습니다(%s)" % (o.get("t"), o.get("deco"))))
            i9 = it[8]
            if i9.get("st") != "x":
                out.append(("9) 판정", "2025타경22180 9)번이 «%s»입니다(매각제외 견사만 있어 «x» 기대)" % i9.get("st")))
            o9 = {o["t"]: o for o in (i9.get("opts") or [])}
            if not (o9.get("아니요") or {}).get("ck"):
                out.append(("9) 판정", "9)번 «아니요»가 체크되지 않았습니다"))
            if any(o.get("ck") for o in (i9.get("sub") or [])):
                out.append(("9) 판정", "9)번 아래 다섯 항목이 체크되어 있습니다"))
            for idx in (1, 2):
                om = {o["t"]: o for o in (it[idx].get("opts") or [])}
                g = om.get("기타")
                if not g or not g.get("ck") or "on" not in (g.get("cls") or "") or "hot" not in (g.get("cls") or ""):
                    out.append(("기타 체크", "%d)번 «기타»가 체크된 빨간 상자(on)가 아닙니다(%s)" % (idx + 1, g)))
        tn = r.get("ten") or {}
        for tok in ("점포임차인", "현황조사", "점포임차인", "미전입"):
            if tok not in ((tn.get("whoTxt") or "") + " " + (tn.get("moveTxt") or "")):
                out.append(("② 표시", "②번 임차인 칸에 «%s»가 없습니다(«%s» / «%s»)" % (tok, tn.get("whoTxt"), tn.get("moveTxt"))))
        if "권원" not in (tn.get("subBefore") or ""):
            out.append(("② 표시", "점유의 권원 이름표가 없습니다(%s)" % tn.get("subBefore")))
        if tn.get("srcBadge"):
            out.append(("② 표시", "이름 칸에 옛 중복 출처 딱지(.src)가 남아 있습니다(2026-12-29 B안 v4 삭제)"))
        if not any("현황조사" in x for x in (tn.get("tags") or [])):
            out.append(("② 표시", "값 옆 정보출처 꼬리표에 «(현황조사)»가 없습니다(%s)" % (tn.get("tags"),)))
        dv = tn.get("dates") or []
        if not dv or " ".join(str(dv[0] or "").split()) != "2011.09.28. 근저당권 등":
            out.append(("최선순위 두 날짜", "최선순위설정일이 2개 이상일 때 빨간 깜빡임 «날짜 + 권리 + 등»(2011.09.28. 근저당권 등)이 아닙니다(%s)" % (dv[:1],)))
        if "2011.09.28 · 2015.05.19" not in (tn.get("dsub") or ""):
            out.append(("최선순위 두 날짜", "«2011.09.28 · 2015.05.19» 두 날짜가 나란히 표시되지 않았습니다(%s)" % tn.get("dsub")))
        if "앞선 날짜" not in (tn.get("dsub") or ""):
            out.append(("최선순위 두 날짜", "분류 없는 복수에 «앞선 날짜 기준» 표시가 없습니다(%s)" % tn.get("dsub")))
        cr = tn.get("critRows") or []
        if not cr or "10.07.26" not in (cr[0][0] if cr else "") or "10.07.26" not in (cr[1][0] if len(cr) > 1 else ""):
            out.append(("최선순위 두 날짜", "기준표가 앞선 날짜(2011) 기준 2010.07.26 법령이 아닙니다(%s)" % (cr,)))
        cb, kb = tn.get("ccNoteBB") or {}, tn.get("cellBB") or {}
        if not cb or not kb or cb.get("w") != kb.get("w") or cb.get("col") != kb.get("col"):
            out.append(("기준표 가로줄", "비고 칸 아랫줄이 다른 칸과 두께·색이 다릅니다(비고 %s · 다른 칸 %s)" % (cb, kb)))
        if tn.get("srcMT") not in ("0px", None) and float(str(tn.get("srcMT")).replace("px", "")) > 0.5:
            out.append(("현황 줄", "«현황» 줄이 «점포임차인» 밑에 바로 붙지 않았습니다(위 여백 %s)" % tn.get("srcMT")))
        oc = r.get("occ") or []
        if not oc:
            out.append(("④ 점유", "④번 점유 안내 줄이 없습니다"))
        else:
            if oc[0].get("t") != "점유: 소유자(채무자) 통화 진술 — 뉴스앤거제가 임대차 없이 무상으로 사무실 이용(소유자는 직원이라고 진술)":
                out.append(("④ 점유", "④번 첫 줄이 현황조사서의 소유자 통화 진술(임대차 없이 무상으로 사무실 이용)이 아닙니다(«%s»)" % oc[0].get("t")))
            if len(oc) < 2 or oc[1].get("t") != "임차인 1명 (②번 참조)":
                out.append(("④ 점유", "④번 둘째 줄이 «임차인 1명 (②번 참조)»가 아닙니다(%s)" % [x.get("t") for x in oc]))
            elif (oc[0].get("col") != oc[1].get("col") or oc[0].get("fs") != oc[1].get("fs") or oc[0].get("fw") != oc[1].get("fw")):
                out.append(("④ 점유", "④번 두 줄의 색·크기·두께가 다릅니다(%s/%s/%s · %s/%s/%s)" % (oc[0].get("col"), oc[0].get("fs"), oc[0].get("fw"), oc[1].get("col"), oc[1].get("fs"), oc[1].get("fw"))))
        if r.get("occNote"):
            out.append(("④ 점유", "④번 현장 조사 안내(빨간 박스)가 %d개 남아 있습니다" % r.get("occNote")))
        u = r.get("unreg") or ""
        if "제시외 건물 ㄱ" not in u or "매각 포함 (등기 안 됨)" not in u or "계) 등기안됨 2건" not in u or "건물만 매각" in u or "확인되지 않았습니다" in u:
            out.append(("⑤ 안내", "⑤번에 매각 포함 제시외 미등기 건물(제시외 건물 ㄱ·ㄴ)이 표로 나오지 않습니다(«%s»)" % u[:140]))
        na = r.get("noown") or ""
        if "목록[5] 지상 이설 및 해체가 용이한 견사" not in na or "계) 소유권취득 불가 1건" not in na:
            out.append(("⑥ 안내", "⑥번에 매각 제외 1건(목록[5] 견사) 표가 나오지 않습니다(«%s»)" % na[:140]))
        v = r.get("viol") or {}
        if "※ 단, 건축물대장 등재 전" not in (v.get("tail") or ""):
            out.append(("⑦ 안내", "⑦번 빨간 안내 줄이 없습니다(«%s»)" % (v.get("tail") or "")))
        if not red(v.get("tailCol")):
            out.append(("⑦ 안내", "⑦번 «단, …» 안내가 빨간 글씨가 아닙니다(%s)" % (v.get("tailCol"),)))
        if (v.get("tailTop") or 0) <= (v.get("leadBot") or 0) - 1:
            out.append(("⑦ 안내", "⑦번 빨간 안내가 첫 줄 밑 줄로 옮겨지지 않았습니다(위 %s · 첫 줄 아래 %s)" % (v.get("tailTop"), v.get("leadBot"))))
        if (v.get("btnTop") or 0) <= (v.get("tailTop") or 0):
            out.append(("⑦ 안내", "⑦번 건축물대장 보기 버튼이 아래 줄로 내려가지 않았습니다(버튼 %s · 안내 %s)" % (v.get("btnTop"), v.get("tailTop"))))
        if "열람으로 최종 확인" in (v.get("txt") or ""):
            out.append(("⑦ 안내", "⑦번 옛 «건축물대장 열람으로 최종 확인» 줄이 남아 있습니다"))
        sm = r.get("sim") or {}
        for p in sm.get("ph") or []:
            if (p.get("ph") or "") == "%":
                out.append(("Ⅲ %%", "%s 칸 placeholder가 «%»라 옆 단위 %%와 겹쳐 «%%»로 보입니다" % p.get("id")))
        for c in sm.get("pctCells") or []:
            if "%%" in (c.get("txt") or "") or (c.get("units") or 0) != 1:
                out.append(("Ⅲ %%", "%% 칸에 %%가 두 개 보입니다(«%s» · 단위 %d)" % (c.get("txt"), c.get("units"))))
        if "%%" in (sm.get("simTxt") or ""):
            out.append(("Ⅲ %%", "Ⅲ 구역 글씨에 «%%»가 보입니다"))
        if sm.get("intLabel") != "대출이자(12개월)":
            out.append(("기간 기준 문구", "처음 대출이자 라벨이 «대출이자(12개월)»이 아닙니다(«%s»)" % sm.get("intLabel")))
        if "1년 기준" not in (sm.get("yearLabel") or ""):
            out.append(("기간 기준 문구", "③ 연이자 라벨이 «1년 기준»이 아닙니다(«%s»)" % sm.get("yearLabel")))
        for per, want in ((3, "대출이자(3개월)"), (6, "대출이자(6개월)")):
            pg.evaluate("(p) => { const b = document.getElementById('sim-b' + p); if (b) b.click(); }", per)
            pg.wait_for_timeout(60)
            got = pg.evaluate("() => (document.getElementById('sim-int-label') || {}).textContent || ''")
            if got != want:
                out.append(("기간 기준 문구", "투자 기간 %d개월일 때 «%s»이어야 하는데 «%s»입니다" % (per, want, got)))
        pg.evaluate("() => { const e = document.getElementById('sim-custom'); e.value = '2년'; e.dispatchEvent(new Event('input', {bubbles:true})); }")
        pg.wait_for_timeout(60)
        got = pg.evaluate("() => (document.getElementById('sim-int-label') || {}).textContent || ''")
        if got != "대출이자(24개월)":
            out.append(("기간 기준 문구", "투자 기간 2년 직접 입력일 때 «대출이자(24개월)»이어야 하는데 «%s»입니다" % got))
        s9 = r.get("synth9") or {}
        if s9.get("st9") != "o" or not (s9.get("picks9") or []):
            out.append(("9) 판정", "행정재산이 있는 시험 사건에서 9)번이 예·체크가 되지 않습니다(%s)" % (s9,)))
        g = r.get("g22180") or {}
        gotq3 = str(g.get("q3") or "").replace("na", "-")
        if gotq3 != "xoox-oxxx" or g.get("grade") != "r":
            out.append(("③ 판정", "2025타경22180 ③ 판정이 «%s»·등급 «%s»가 아닙니다(«xoox-oxxx»·«r»)" % (gotq3, g.get("grade"))))
        pl = r.get("pal") or {}
        vs, ld = pl.get("vars") or [], pl.get("ld") or []
        if len(vs) != 4 or [x.upper() for x in vs] != [x.upper() for x in ld] or len(set(x.upper() for x in vs)) != 4:
            out.append(("색 통일", "신호등 색값(%s)과 계기판·막대 색값(%s)이 다릅니다" % (vs, ld)))
        lamp = pl.get("lamp") or []
        seg = pl.get("seg") or []
        lcols = [x.get("col") for x in lamp]
        ldots = [x.get("dot") for x in lamp]
        if len(lcols) != 4 or lcols != seg or lcols != ldots:
            out.append(("색 통일", "신호등 색(%s)과 막대 색(%s)이 서로 다릅니다" % (lcols, seg)))
        if (r.get("tel") or "") != "📞 전화 상담" or r.get("telHref") != "tel:010-9414-9265":
            out.append(("전화 상담", "AI 상담창 전화 버튼이 «📞 전화 상담»·tel:010-9414-9265가 아닙니다(«%s» · «%s»)" % (r.get("tel"), r.get("telHref"))))
        # ④ 다른 갈래 (소유자만 · 임차인만 · 조사서 그대로)
        occ_cases = []
        for cid, want in (("2025타경102711", ["점유: 김미숙 · 주거 임차인 · 1999.02.01. / 김지오 · 점포 임차인 · 2023.01.06. (보증금·확정일자·배당요구 기재 없음 · 현황조사서 원문 미확보)", "임차인 2명 (②번 참조)"]),
                          ("2025타경54777", ["점유: 주택도시보증공사(양도인: 배승진) · 전유부분의 전부 · 주거 임차인 · 전입 2024.7.25. · 보증금 140,000,000원 · 확정 2024.6.25. · 배당요구 2025.5.8. (현황조사서 원문 미확보)", "임차인 1명 (②번 참조)"]),
                          ("2025타경1970", None)):
            ok2 = pg.evaluate(_Q3_OPEN_JS, cid)
            if ok2 != "ok":
                out.append(("④ 점유", "%s 화면을 열지 못했습니다(%s)" % (cid, ok2)))
                continue
            pg.wait_for_timeout(100)
            lines = pg.evaluate(_OCC_LINES_JS) or []
            occ_cases.append((cid, lines))
            if want is not None and lines != want:
                out.append(("④ 점유", "%s ④번 줄이 %s 이어야 하는데 %s 입니다" % (cid, want, lines)))
        for cid, lines in occ_cases:
            if cid == "2025타경1970" and (not lines or "폐문" not in lines[0]):
                out.append(("④ 점유", "폐문 사건 ④번에 조사서 내용 그대로가 보이지 않습니다(%s)" % (lines,)))
            if cid == "2025타경1970" and len(lines) > 1:
                out.append(("④ 점유", "폐문 사건 ④번에 두 줄이 나옵니다(%s)" % (lines,)))
        # ① 7) 주변도로 — 실제 도로·통행 제한 문구만 예, 경계·측량·침범·현황 도로는 가로줄(na)
        q1road = {}
        for cid in ("2025타경22180", "2025타경1970", "2025타경1187", "2025타경649", "2024타경41234"):
            okr = pg.evaluate(_Q3_OPEN_JS, cid)
            if okr != "ok":
                out.append(("① 7) 도로", "%s 화면을 열지 못했습니다(%s)" % (cid, okr)))
                continue
            pg.wait_for_timeout(70)
            q1road[cid] = pg.evaluate(_Q1_LI7_JS) or {}
        for cid, want in (("2025타경22180", "na"), ("2025타경1970", "na"), ("2024타경41234", "na"), ("2025타경1187", "o"), ("2025타경649", "o")):
            got = (q1road.get(cid) or {}).get("st")
            if got != want:
                out.append(("① 7) 도로", "%s 7)번이 «%s»입니다(«%s» 기대 · %s)" % (cid, got, want, (q1road.get(cid) or {}).get("txt"))))
            if want == "na" and "line-through" not in ((q1road.get(cid) or {}).get("deco") or ""):
                out.append(("① 7) 도로", "%s 7)번 가로줄에 취소선이 없습니다" % cid))
        for txt_syn, want_syn in (("맹지 (도로에 접하지 않음)", "o"), ("인접지 경계 정밀 측량 필요 · 건물 일부 침범", "na"), ("주위토지통행권 분쟁 있음 · 진입 불가", "o"), ("도로 2필지 공유지분만 매각", "o"), ("현황이 도로임", "na")):
            got_syn = pg.evaluate(_Q1_ROAD_SYNTH_JS, txt_syn)
            if got_syn != want_syn:
                out.append(("① 7) 도로", "시험 문구 «%s»에서 7)번이 «%s»입니다(«%s» 기대)" % (txt_syn, got_syn, want_syn)))
        # 2025타경1970 — ⑤·⑥ 전수 판정(제시외 물건: 매각 포함 1건 → ⑤ 주의 · 매각 제외 4건 → ⑥ 매우위험)
        ok70 = pg.evaluate(_Q3_OPEN_JS, "2025타경1970")
        if ok70 != "ok":
            out.append(("1970 ⑤⑥", "화면을 열지 못했습니다(%s)" % ok70))
        else:
            pg.wait_for_timeout(100)
            r70 = pg.evaluate(_ITEMS_UNREG_JS) or {}
            its70 = r70.get("its") or []
            if "⑤:y" not in its70:
                out.append(("1970 ⑤", "⑤번이 «주의»가 아닙니다(%s)" % its70))
            if "⑥:v" not in its70:
                out.append(("1970 ⑥", "⑥번이 «매우위험»이 아닙니다(%s)" % its70))
            u70 = r70.get("unreg") or ""
            for tok in ("2-1. 주방 및 보일러실", "제시외 건물 · 매각 포함 (등기 안 됨)", "계) 등기안됨 1건"):
                if tok not in u70:
                    out.append(("1970 ⑤", "⑤번 표에 «%s»가 없습니다(«%s»)" % (tok, u70[:160])))
            n70 = r70.get("noown") or ""
            for tok in ("창고 7.59㎡", "주택 22.45㎡", "주방 및 창고 5.69㎡", "기타 1건", "계) 소유권취득 불가 4건", "매각 제외", "취득 불가"):
                if tok not in n70:
                    out.append(("1970 ⑥", "⑥번 표에 «%s»가 없습니다(«%s»)" % (tok, n70[:200])))
            if "2-1. 주방" in n70:
                out.append(("1970 ⑥", "⑥번 표에 매각 포함 물건(2-1. 주방 및 보일러실)이 섞여 있습니다"))
        # 위험 계기판: 중앙 큰 % · 굵은 바늘 · 안착 후 큰 흔들림(등급 유지) · 처음 0↔100 왕복
        okled = pg.evaluate(_Q3_OPEN_JS, "2025타경22180")
        if okled == "ok":
            pg.wait_for_timeout(4300)
            ls = pg.evaluate(_LED_SAMPLE_JS) or {}
            zt = ls.get("z") or []
            th = ls.get("t") or []
            if ls.get("mode") != "idle":
                out.append(("LED 계기판", "안착 뒤 상태가 «%s»입니다(«idle» 기대)" % ls.get("mode")))
            if not zt or (max(zt) - min(zt)) < 4 or len(set(zt)) < 3:
                out.append(("LED 계기판", "안착 뒤 퍼센트 숫자 흔들림이 작습니다(%s)" % (sorted(set(zt)),)))
            if th and (max(th) - min(th)) < 14:
                out.append(("LED 계기판", "안착 뒤 바늘 흔들림 폭이 %.1f도뿐입니다(14도 이상 기대)" % (max(th) - min(th))))
            if th and (min(th) < 337 or max(th) > 383):
                out.append(("LED 계기판", "안착 뒤 바늘이 매우위험 구간(337~383도) 밖으로 나갑니다(%.1f~%.1f)" % (min(th), max(th))))
            if (ls.get("bigWhite") or 0) < 120:
                out.append(("LED 계기판", "계기판 가운데 큰 퍼센트 글씨가 보이지 않습니다(흰 픽셀 %s개)" % ls.get("bigWhite")))
            if (ls.get("needlePx") or 0) < 25:
                out.append(("LED 계기판", "바늘 부분 밝은 픽셀이 %s개뿐입니다(굵고 선명한 바늘 기대)" % ls.get("needlePx")))
            sw = pg.evaluate(_LED_SWING_JS) or {}
            st = sw.get("t") or []
            flips = 0
            for i in range(2, len(st)):
                if (st[i] - st[i - 1]) * (st[i - 1] - st[i - 2]) < 0:
                    flips += 1
            if flips < 6 or (st and (max(st) - min(st)) < 200):
                out.append(("LED 계기판", "처음 왕복이 약합니다(방향 전환 %d회 · 폭 %.0f도 · 0↔100 왕복 3회 이상 기대)" % (flips, (max(st) - min(st)) if st else 0)))
            if sw.get("mode") != "idle":
                out.append(("LED 계기판", "처음 왕복 뒤 %.1f초 안에 안착하지 못했습니다(상태 %s)" % (3.28, sw.get("mode"))))
        else:
            out.append(("LED 계기판", "2025타경22180 화면을 다시 열지 못했습니다(%s)" % okled))
        if errs:
            out.append(("콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        _note(ctx, "3페이지 12-21 일괄(300~332행): 입찰일·입찰보증금 빨강+10:00 시작/11:10 마감 두 줄 · ① 안내 빨강·제목 밑 %.1fpx · ③ 개수 삭제·상자 범례 왼쪽·기타 체크·5) 가로선·9) 아니오 · ② 권원·정보출처(현황조사)·미전입·최선순위설정일 두 날짜(앞선 기준) · ④ 4갈래(22180·102711·54777·1970) · ① 7) 도로(22180·1970·41234 가로줄, 1187·649 예, 시험 5문구) · ⑤⑥ 전수(22180 ⑤ 주의 2건·⑥ 1건, 1970 ⑤ 주의 1건·⑥ 매우위험 4건) · ⑦ 안내 정리 · Ⅲ %% 0·기간 기준 문구(3개월·6개월·2년) · 색 통일(%s) · 전화 상담 · 계기판 중앙 큰 %%·굵은 바늘·안착 뒤 큰 흔들림·0↔100 왕복" % (q1.get("gap") or 0, "·".join(vs)))
    except Exception as e:
        out.append(("일괄", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


def search_3pBatch261222(ctx):
    """3페이지 2026-12-22 일괄(333·334·335·340·341 대기 + 342 비교 오류 5건) — 333 ③·① 안전 초록·주의 색 통일 · 334 ② 아코디언 열기/닫기 · 335 ①~⑥ «매각물건명세서 원문 보기»(①·④ «현황조사서 원문 보기» 동반)·팝업 · 340~341 Ⅲ 예상수익 분석 새 양식(① 수입·② 지출·③ 예상 투자수익·지출.계·«대출이자(N개월)»·세로줄 맞춤) · 342 매각 포함/제외(510016 ⑤8·⑥1, 1970 ③2) 예·위험, 524·52833·30576·101970·10334 미등기/제시외 확인 필요) · 344 면적상세 «멸실» 3건 ⑥ 표 자동 표시(10334) · ②·④ 실제 현황조사 연동 · Ⅰ 기타 긴 문구 줄바꿈(PC 1400·1500·모바일 390)."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("v16sim-grp", "① 수입/② 지출 라벨 칸"), ("v16sim-expgrp", "② 지출 묶음"),
                    ("예상 투자수익(①-②)", "③ 예상 투자수익 라벨"), ("지출.계", "지출.계 라벨"),
                    ("v16-etck", "Ⅰ 기타 줄바꿈 칸"), ("surveyLine16", "현황조사서 문장 해석"),
                    ("unconfirmedExtra16", "매각 포함 여부 확인 필요 제시외"), ("v22-note-btn", "매각물건명세서 원문 보기 버튼"),
                    ("modal-v22-note", "매각물건명세서 원문 팝업"), ("v22NoteOpen", "매각물건명세서 원문 열기 함수")):
        if tok not in raw:
            out.append(("파일", "%s(«%s»)가 파일에 없습니다" % (nm, tok)))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("일괄", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]

    pg = None
    pg2 = None
    mp = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(150)
        pg.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        pg.wait_for_timeout(50)

        # ── 333: ③·① 안전(g) 초록 · 주의(y) 주의색 통일 ──
        r = pg.evaluate(r"""() => {
  try {
    var rgb = function (c) { var m = String(c || '').match(/rgb\((\d+),\s*(\d+),\s*(\d+)\)/); return m ? [+m[1], +m[2], +m[3]] : null; };
    var res = {};
    ['2025타경54777', '2025타경65030(1)', '2025타경1422'].forEach(function (cid) {
      var c = CASES.find(function (x) { return x.id === cid; });
      state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
      document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
      var g = function (k) {
        var it = document.getElementById('v16-item-' + k), h = it.querySelector('.v16-item-h');
        return { gr: it.getAttribute('data-g'), tt: rgb(getComputedStyle(h.querySelector('.v16-tt')).color), cn: rgb(getComputedStyle(h.querySelector('.v16-cn')).color), gv: rgb(getComputedStyle(it.querySelector('.v16-gv')).color) };
      };
      res[cid] = { q3: g('q3'), q1: g('q1') };
    });
    return res;
  } catch (e) { return { err: String(e) }; }
}""")
        if r.get("err"):
            out.append(("333 색", "색을 읽지 못했습니다: %s" % r["err"]))
        else:
            for cid, key, grade, col in (("2025타경54777", "q3", "r", [239, 43, 75]), ("2025타경65030(1)", "q3", "r", [239, 43, 75]), ("2025타경1422", "q1", "y", [168, 120, 0])):
                d = (r.get(cid) or {}).get(key) or {}
                if d.get("gr") != grade:
                    out.append(("333 색", "%s %s 등급이 «%s»가 아닙니다(%s)" % (cid, key, grade, d.get("gr"))))
                for nm in ("tt", "cn", "gv"):
                    got = d.get(nm)
                    if not got or max(abs(got[0] - col[0]), abs(got[1] - col[1]), abs(got[2] - col[2])) > 22:
                        out.append(("333 색", "%s %s %s 색이 «%s» 항목 색이 아닙니다(%s)" % (cid, key, nm, grade, got)))

        # ── 334: ② 아코디언 열기·닫기 (1970 · caseNo 1 이전 flat) ──
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경1970")
        pg.wait_for_timeout(80)
        r = pg.evaluate(r"""() => {
  try {
    var it = document.getElementById('v16-item-ten');
    var h = it.querySelector('.v16-item-h'), ch = it.querySelector('.v16-chev');
    var body = it.querySelector('.v16-body');
    var vis = function () { if (!body) return false; var r = body.getBoundingClientRect(); return r.height > 0 && getComputedStyle(body).display !== 'none'; };
    var b0 = { flat: it.classList.contains('v16-flat'), open: it.classList.contains('open'), chev: ch ? String(ch.textContent || '').trim() : '', vis: vis() };
    h.click();
    var a1 = { open: it.classList.contains('open'), vis: vis() };
    h.click();
    var a2 = { open: it.classList.contains('open'), vis: vis() };
    return { b0: b0, a1: a1, a2: a2, txt: String(body ? body.innerText : '').replace(/\s+/g, ' ').trim().slice(0, 40) };
  } catch (e) { return { err: String(e) }; }
}""")
        if r.get("err"):
            out.append(("334 아코디언", "읽지 못했습니다: %s" % r["err"]))
        else:
            b0 = r.get("b0") or {}
            if b0.get("flat"):
                out.append(("334 아코디언", "②번이 아직 v16-flat(접힘 고정)입니다"))
            if b0.get("chev") != "▼":
                out.append(("334 아코디언", "②번 머리에 ▼ 표시가 없습니다(«%s»)" % b0.get("chev")))
            if b0.get("open") or b0.get("vis"):
                out.append(("334 아코디언", "②번이 처음부터 열려 있습니다(%s)" % b0))
            if not (r.get("a1") or {}).get("open") or not (r.get("a1") or {}).get("vis"):
                out.append(("334 아코디언", "②번 머리를 눌러도 열리지 않습니다(%s)" % r.get("a1")))
            if (r.get("a2") or {}).get("open") or (r.get("a2") or {}).get("vis"):
                out.append(("334 아코디언", "②번 머리를 한 번 더 눌러도 닫히지 않습니다(%s)" % r.get("a2")))
            if "0원" not in (r.get("txt") or ""):
                out.append(("334 아코디언", "②번을 열었을 때 «0원» 안내가 아닙니다(«%s»)" % r.get("txt")))

        # ── 335: ①~⑥ «매각물건명세서 원문 보기» 버튼·팝업 (22180) ──
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경22180")
        pg.wait_for_timeout(80)
        r = pg.evaluate(r"""() => {
  try {
    var res = {};
    ['q1', 'ten', 'q3', 'occ', 'unreg', 'noown'].forEach(function (k) {
      var it = document.getElementById('v16-item-' + k);
      if (!it) { res[k] = null; return; }
      if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
      var body = it.querySelector('.v16-body');
      var acts = body.querySelectorAll('.v22-act-row');
      var last = acts.length ? acts[acts.length - 1] : null;
      var btns = last ? Array.prototype.map.call(last.querySelectorAll('button'), function (b) { return String(b.textContent || '').replace(/\s+/g, ' ').trim(); }) : [];
      res[k] = { btns: btns, lastIsEnd: !!(last && last === body.lastElementChild), note: !!body.querySelector('.v22-note-btn'), surv: !!body.querySelector('.v22-survey-btn') };
    });
    var nb = document.querySelector('#v16-item-q3 .v22-note-btn');
    if (nb) nb.click();
    var m = document.getElementById('modal-v22-note');
    var op = { open: !!(m && !m.hidden && m.classList.contains('on')), title: m ? String((m.querySelector('#v22-note-title') || {}).textContent || '').trim() : '', body: m ? String((m.querySelector('#v22-note-body') || {}).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 80) : '' };
    window.v22NoteClose();
    var cl = !!(m && (m.hidden || !m.classList.contains('on')));
    var sb = document.querySelector('#v16-item-q1 .v22-survey-btn');
    if (sb) sb.click();
    var s = document.getElementById('modal-v22-survey');
    var so = { open: !!(s && !s.hidden && s.classList.contains('on')), body: s ? String((s.querySelector('#v22-survey-body') || {}).innerText || '').trim().length : 0 };
    window.v22SurveyClose();
    return { res: res, noteOp: op, noteClosed: cl, survOpen: so };
  } catch (e) { return { err: String(e) }; }
}""")
        NB = "📄 매각물건명세서 원문 보기"
        SB = "📄 현황조사서 원문 보기"
        if r.get("err"):
            out.append(("335 버튼", "읽지 못했습니다: %s" % r["err"]))
        else:
            res = r.get("res") or {}
            for k, want in (("q1", [NB, SB]), ("ten", [NB]), ("q3", [NB]), ("occ", [NB, SB]), ("unreg", [NB]), ("noown", [NB])):
                d = res.get(k) or {}
                if d.get("btns") != want:
                    out.append(("335 버튼", "%s번 맨 아래 버튼이 %s 입니다(%s 기대)" % (k, d.get("btns"), want)))
                if not d.get("lastIsEnd"):
                    out.append(("335 버튼", "%s번 버튼 줄이 본문 맨 아래가 아닙니다" % k))
            op = r.get("noteOp") or {}
            if not op.get("open"):
                out.append(("335 팝업", "«매각물건명세서 원문 보기»를 눌러도 팝업이 열리지 않습니다"))
            elif op.get("title") != "📄 매각물건명세서 원문" or len(op.get("body") or "") < 10:
                out.append(("335 팝업", "매각물건명세서 원문 팝업 제목·본문이 비었습니다(«%s» / %s자)" % (op.get("title"), len(op.get("body") or ""))))
            if not r.get("noteClosed"):
                out.append(("335 팝업", "매각물건명세서 원문 팝업이 닫히지 않습니다"))
            so = r.get("survOpen") or {}
            if not so.get("open") or (so.get("body") or 0) < 10:
                out.append(("335 팝업", "① «현황조사서 원문 보기» 팝업이 열리지 않거나 비었습니다(%s)" % so))

        # ── 340·341: Ⅲ 예상수익 분석 새 양식 — 라벨·세로줄 맞춤 ──
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경22180")
        pg.wait_for_timeout(100)
        r = pg.evaluate(r"""() => {
  try {
    var R = function (e) { var r = e.getBoundingClientRect(); return { l: Math.round(r.left * 10) / 10, r: Math.round(r.right * 10) / 10 }; };
    var left = document.getElementById('v16sim-left');
    var sale = left.querySelector('.v16sim-row.v16sim-sale');
    var gl = left.querySelector('.v16sim-gl');
    var grp = sale.querySelector('.v16sim-grp');
    var rows = Array.prototype.slice.call(left.querySelectorAll('.v16sim-row, .v16sim-sum'));
    var info = rows.map(function (e) {
      var k = e.querySelector('.v16sim-k'), a = e.querySelector('.v16sim-amt'), p = e.querySelector('.v16sim-pct');
      return { f: e.getAttribute('data-f') || (e.id === 'v16sim-totalrow' ? 'total' : 'profit'), kl: k ? R(k).l : null, ar: a ? R(a).r : null, pr: p ? R(p).r : null };
    });
    var labels = Array.prototype.map.call(left.querySelectorAll('.v16sim-kl'), function (e) { return e.textContent.replace(/\s+/g, ' ').trim(); });
    return { grpL: R(grp).l, glL: R(gl).l, grpText: grp.textContent.replace(/\s+/g, ' ').trim(), glText: gl.textContent.replace(/\s+/g, ' ').trim(), info: info, labels: labels, intLabel: String((document.getElementById('sim-int-label') || {}).textContent || '') };
  } catch (e) { return { err: String(e) }; }
}""")
        if r.get("err"):
            out.append(("340 양식", "Ⅲ 계산기를 읽지 못했습니다: %s" % r["err"]))
        else:
            if r.get("grpText") != "① 수입":
                out.append(("340 양식", "① 라벨 칸이 «① 수입»이 아닙니다(«%s»)" % r.get("grpText")))
            if r.get("glText") != "② 지출":
                out.append(("340 양식", "② 라벨 칸이 «② 지출»이 아닙니다(«%s»)" % r.get("glText")))
            want_labels = ["예상 매도가(최초매각가)", "입찰가(낙찰가)", "취득세 등", "인도비용", "수리비(인테리어)", "대출이자(12개월)", "부동산중개수수료", "인수금(임차보증금 등)", "기타(미납관리비 등)", "지출.계", "③ 예상 투자수익(①-②)"]
            if r.get("labels") != want_labels:
                out.append(("340 양식", "왼쪽 표 라벨 순서가 다릅니다: %s" % r.get("labels")))
            if abs((r.get("grpL") or 0) - (r.get("glL") or 0)) > 1:
                out.append(("340 세로줄", "①·② 라벨 왼쪽 줄이 어긋납니다(%.1f / %.1f)" % (r.get("grpL") or 0, r.get("glL") or 0)))
            inf = r.get("info") or []
            kls = [x.get("kl") for x in inf if x.get("kl") is not None and x.get("f") != "profit"]
            prof = next((x for x in inf if x.get("f") == "profit"), {})
            ars = [x.get("ar") for x in inf if x.get("ar") is not None]
            prs = [x.get("pr") for x in inf if x.get("pr") is not None]
            if kls and (max(kls) - min(kls)) > 1.2:
                out.append(("340 세로줄", "항목 이름 왼쪽 줄이 어긋납니다(%s)" % kls))
            if prof.get("kl") is not None and abs(prof.get("kl") - (r.get("grpL") or 0)) > 1.2:
                out.append(("340 세로줄", "③ 라벨 왼쪽(%.1f)이 ①·② 라벨 왼쪽(%.1f)과 어긋납니다" % (prof.get("kl"), r.get("grpL") or 0)))
            if ars and (max(ars) - min(ars)) > 1.2:
                out.append(("340 세로줄", "금액 오른쪽 끝 줄이 어긋납니다(%s)" % ars))
            if prs and (max(prs) - min(prs)) > 1.2:
                out.append(("340 세로줄", "%% 오른쪽 끝 줄이 어긋납니다(%s)" % prs))
            t = pg.evaluate(r"""() => {
  var g = function () { return String((document.getElementById('sim-int-label') || {}).textContent || ''); };
  var o = { d0: g() };
  document.getElementById('sim-b3').click(); o.m3 = g();
  document.getElementById('sim-b6').click(); o.m6 = g();
  var e = document.getElementById('sim-custom'); e.value = '2년'; e.dispatchEvent(new Event('input', { bubbles: true })); o.y2 = g();
  document.getElementById('sim-b12').click(); o.d12 = g();
  return o;
}""")
            for k, want in (("d0", "대출이자(12개월)"), ("m3", "대출이자(3개월)"), ("m6", "대출이자(6개월)"), ("y2", "대출이자(24개월)"), ("d12", "대출이자(12개월)")):
                if t.get(k) != want:
                    out.append(("340 라벨", "대출이자 라벨이 «%s»여야 하는데 «%s»입니다" % (want, t.get(k))))
        gg = pg.evaluate(_SIM_GEO_JS)
        out.extend(_sim_geo_probs("PC", gg))

        # ── 342: 매각 포함/제외 · 현황조사 연동 · ⑤⑥ · ③2) (PC 1400) ──
        BIDS = ["2025타경524", "2025타경52833", "2025타경30576", "2025타경101970(1)", "2025타경510016", "2025타경10334", "2025타경1970"]
        B = pg.evaluate(r"""(cids) => {
  var out = {};
  cids.forEach(function (cid) {
    var c = CASES.find(function (x) { return x.id === cid; });
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    Array.prototype.forEach.call(document.querySelectorAll('#v16-zone .v16-item'), function (it) { if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click(); });
    var T = function (id) { var e = document.getElementById(id); return e ? String(e.innerText || '').replace(/\s+/g, ' ').trim() : ''; };
    var gmap = {};
    Array.prototype.forEach.call(document.querySelectorAll('#v16-zone .v16-item'), function (it) { gmap[it.id.replace('v16-item-', '')] = it.getAttribute('data-g'); });
    var q3 = Array.prototype.slice.call(document.querySelectorAll('#v16-item-q3 .v18-q3 > li')).map(function (li) {
      var st = (String(li.className).match(/st-(o|x|na)/) || [])[1] || '';
      var picks = Array.prototype.slice.call(li.querySelectorAll('.qt .v18-opt.on, .v18-q3sub .v18-opt.on')).map(function (o) { return String(o.textContent || '').replace(/\s+/g, ' ').trim(); });
      return st + (picks.length ? '[' + picks.join(',') + ']' : '');
    });
    var q1 = Array.prototype.slice.call(document.querySelectorAll('#v16-item-q1 .v16-q1 > li')).map(function (li) { return (String(li.className).match(/st-(o|x|na)/) || [])[1] || ''; });
    var lgw = document.querySelector('#v16-item-q3 .v18-lgwarn');
    out[cid] = { g: gmap, q3: q3, q1: q1, q3gv: String((document.querySelector('#v16-item-q3 .v16-gv') || {}).textContent || '').trim(), lgw: lgw ? String(lgw.textContent || '').replace(/\s+/g, ' ').trim() : '',
      ten: T('v16-item-ten'), occ: T('v16-item-occ'), unreg: T('v16-item-unreg'), noown: T('v16-item-noown') };
  });
  return out;
}""", BIDS)
        UNC = "미등기/제시외(매각 포함 여부 명세서 확인 필요)"

        def has(say, txt, toks, want=True):
            for tk in toks:
                okk = tk in (txt or "")
                if okk != want:
                    out.append((say, "「%s」가 %s합니다(«%s»)" % (tk, "없습니다" if want else "남아 있습니다", (txt or "")[:160])))

        if isinstance(B, dict) and B.get("err"):
            out.append(("342", "자료를 읽지 못했습니다: %s" % B.get("err")))
        elif isinstance(B, dict):
            d = B.get("2025타경510016") or {}
            g = d.get("g") or {}
            for k, want in (("unreg", "y"), ("noown", "v"), ("ten", "v"), ("occ", "r"), ("q3", "r")):
                if g.get(k) != want:
                    out.append(("510016", "%s 등급이 «%s»가 아닙니다(%s)" % (k, want, g.get(k))))
            has("510016 ⑤", d.get("unreg"), ["제시외 2-8 계단실 8.36㎡", "제시외 건물 · 매각 포함 (등기 안 됨)", "계) 등기안됨 8건"])
            has("510016 ⑥", d.get("noown"), ["조립식창고 2㎡ (입찰외)", "계) 소유권취득 불가 1건"])
            has("510016 ②", d.get("ten"), ["박소린"])
            has("510016 ④", d.get("occ"), ["폐문부재", "친척을 임차인으로 봄"])
            q3 = d.get("q3") or []
            if len(q3) < 9 or not q3[1].startswith("o") or not q3[2].startswith("o") or not q3[3].startswith("o") or "공유지분" not in q3[3]:
                out.append(("510016 ③", "③ 판정이 기대와 다릅니다: %s" % q3))
            if len(d.get("q1") or []) >= 12 and d["q1"][11] != "o":
                out.append(("510016 ①", "① 12)가 «예»가 아닙니다(%s)" % d["q1"][11]))

            d = B.get("2025타경1970") or {}
            g = d.get("g") or {}
            q3 = d.get("q3") or []
            if g.get("q3") != "r":
                out.append(("1970 ③", "③ 등급이 «위험»이 아닙니다(%s)" % g.get("q3")))
            if len(q3) < 9 or not q3[1].startswith("o") or "기타" not in q3[1] or not q3[2].startswith("o") or "기타" not in q3[2]:
                out.append(("1970 ③", "③ 2)·3)이 «예·기타»가 아닙니다: %s" % q3))
            if d.get("q3gv") != "위험":
                out.append(("1970 ③", "③ 배지 글씨가 «위험»이 아닙니다(«%s»)" % d.get("q3gv")))
            has("1970 ③", d.get("lgw"), ["법정지상권"])
            has("1970 ⑤", d.get("unreg"), ["매각 포함", "계) 등기안됨 1건"])
            has("1970 ⑥", d.get("noown"), ["계) 소유권취득 불가 4건"])

            d = B.get("2025타경524") or {}
            g = d.get("g") or {}
            has("524 ⑤", d.get("unreg"), ["차양 18㎡", "제시외 건물 · " + UNC, "확인 필요", "계) 등기안됨 3건"])
            has("524 ⑥", d.get("noown"), ["매각물건명세서 비고란 확인이 필요합니다"], True)
            has("524 ⑥", d.get("noown"), ["소유권취득 불가"], False)
            if g.get("noown") != "y":
                out.append(("524 ⑥", "⑥ 등급이 «주의»가 아닙니다(%s)" % g.get("noown")))
            has("524 ②", d.get("ten"), ["이점례"])
            has("524 ④", d.get("occ"), ["등재사유 미상"])

            d = B.get("2025타경52833") or {}
            g = d.get("g") or {}
            has("52833 ⑤", d.get("unreg"), ["출입구,다용도실등 65.5㎡", "계) 등기안됨 4건"])
            has("52833 ②", d.get("ten"), ["이재곤", "조혜진", "송후범", "기타 1명", "전체 임차인 보기 (4명)"])
            has("52833 ④", d.get("occ"), ["소유자점유"])
            if g.get("noown") != "y":
                out.append(("52833 ⑥", "⑥ 등급이 «주의»가 아닙니다(%s)" % g.get("noown")))
            q3 = d.get("q3") or []
            if len(q3) < 9 or not q3[1].startswith("o"):
                out.append(("52833 ③", "③ 2)가 «예»가 아닙니다: %s" % q3))

            d = B.get("2025타경30576") or {}
            g = d.get("g") or {}
            has("30576 ④", d.get("occ"), ["이해관계인을 만나지 못해", "점유관계 불명"])
            if g.get("occ") != "y":
                out.append(("30576 ④", "④ 등급이 «주의»가 아닙니다(%s)" % g.get("occ")))
            has("30576 ⑤", d.get("unreg"), ["원두막등 24㎡", "계) 등기안됨 6건"])
            has("30576 ②", d.get("ten"), ["임차인 자체가 없습니다"])
            if g.get("noown") != "y":
                out.append(("30576 ⑥", "⑥ 등급이 «주의»가 아닙니다(%s)" % g.get("noown")))

            d = B.get("2025타경101970(1)") or {}
            g = d.get("g") or {}
            has("101970 ⑤", d.get("unreg"), ["창고 11.6㎡", "계) 등기안됨 6건"])
            has("101970 ⑥", d.get("noown"), ["주택,창고 33.4㎡ (입찰외제시외)", "계) 소유권취득 불가 1건", "미등기 제시외 6건"])
            has("101970 ②", d.get("ten"), ["윤상연"])
            has("101970 ④", d.get("occ"), ["윤상현 세대"])
            for k, want in (("noown", "v"), ("ten", "v"), ("occ", "y")):
                if g.get(k) != want:
                    out.append(("101970", "%s 등급이 «%s»가 아닙니다(%s)" % (k, want, g.get(k))))

            d = B.get("2025타경10334") or {}
            g = d.get("g") or {}
            has("10334 ④", d.get("occ"), ["동생 정원영"])
            has("10334 ②", d.get("ten"), ["임차인 자체가 없습니다"])
            has("10334 ⑤", d.get("unreg"), ["2층 창고 98㎡", "계) 등기안됨 11건"])
            has("10334 ⑥", d.get("noown"), ["미등기 제시외 11건"])
            has("10334 ⑥ 멸실", d.get("noown"), ["부속창고 39㎡ (멸실)", "부속창고 36.15㎡ (멸실)", "부속화장실 3.5㎡ (멸실)", "취득 불가(없음)", "멸실등기 정리 여부 확인", "계) 소유권취득 불가 3건"])
            if g.get("noown") != "v" or g.get("q3") != "y":
                out.append(("10334", "⑥ 매우위험·③ 주의가 아닙니다(⑥ %s · ③ %s)" % (g.get("noown"), g.get("q3"))))

        # ── 342-5/기타: Ⅰ 물건기본정보 «기타» 긴 문구 줄바꿈 (PC 1400) ──
        ETC_JS = r"""() => {
  try {
    var e = document.querySelector('#v16-tbl-rest .v16-v.v16-etc');
    if (!e) return { err: 'no_etc' };
    var r = e.getBoundingClientRect(), c = document.getElementById('v16-tbl-rest').getBoundingClientRect();
    // 2026-12-22: 글꼴 높이 차이(작업소 한글 글꼴 vs GitHub Actions 기본 글꼴)에 속지 않게
    //   «줄이 2줄 이상인가»를 글자 줄 상자(Range.getClientRects 의 top) 개수로 잰다. 옛 기준 h<40은 글꼴에 따라 거짓 차단.
    var lines = 0;
    try {
      var rg = document.createRange(); rg.selectNodeContents(e);
      var tops = [];
      Array.prototype.forEach.call(rg.getClientRects(), function (q) {
        if (!(q.width > 0 && q.height > 0)) return;
        for (var i = 0; i < tops.length; i++) { if (Math.abs(tops[i] - q.top) < 2) return; }
        tops.push(q.top);
      });
      lines = tops.length;
    } catch (ex) { lines = 0; }
    // 2026-12-22 2차: GitHub Actions 러너에는 한글 글꼴이 없어 한글이 한 줄 폭으로 재어진다(krw 0~).
    //   같은 글꼴로 한글 10자 «가나다라마바사아자차»의 폭을 재어, 글꼴이 없으면 줄 수 대신
    //   white-space:normal·가로 넘침 0·문서 넘침 0 으로만 잰다(글꼴 있는 작업소에서는 2줄 이상을 그대로 강제).
    var cs = getComputedStyle(e), krW = 0;
    try {
      var sp = document.createElement('span');
      sp.textContent = '가나다라마바사아자차';
      sp.style.cssText = 'position:absolute;visibility:hidden;white-space:nowrap;font-family:' + cs.fontFamily + ';font-size:' + cs.fontSize + ';font-weight:' + cs.fontWeight;
      document.body.appendChild(sp); krW = sp.getBoundingClientRect().width; document.body.removeChild(sp);
    } catch (ex2) { krW = 0; }
    return { ws: cs.whiteSpace, sw: e.scrollWidth, cw: e.clientWidth, right: r.right, cRight: c.right, h: r.height, lines: lines, krW: Math.round(krW), fontMissing: krW < 50, docSW: document.documentElement.scrollWidth, docCW: document.documentElement.clientWidth, txt: String(e.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 40) };
  } catch (e) { return { err: String(e) }; }
}"""
        ok = pg.evaluate(_Q3_OPEN_JS, "2025타경1970")
        pg.wait_for_timeout(80)
        e = pg.evaluate(ETC_JS)
        if e.get("err"):
            out.append(("기타 줄바꿈", "PC 1400 기타 칸을 읽지 못했습니다(%s)" % e.get("err")))
        elif e.get("ws") != "normal" or (e.get("sw") or 0) > (e.get("cw") or 0) + 1 or (e.get("right") or 0) > (e.get("cRight") or 1) + 1 or (e.get("docSW") or 0) > (e.get("docCW") or 0) + 1 or ((e.get("lines") or 0) < 2 and not e.get("fontMissing")):
            out.append(("기타 줄바꿈", "PC 1400에서 «기타» 긴 문구가 줄바꿈되지 않고 넘칩니다(%s)" % e))
        if errs:
            out.append(("콘솔", "PC 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))

        # ── PC 1500: 기타 줄바꿈 한 번 더 ──
        pg2 = _BROWSER.new_page(viewport={"width": 1500, "height": 1000})
        e2 = []
        pg2.on("pageerror", lambda ex: e2.append(str(ex)))
        pg2.goto(url, wait_until="load")
        pg2.wait_for_timeout(150)
        pg2.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        pg2.wait_for_timeout(50)
        pg2.evaluate(_Q3_OPEN_JS, "2025타경1970")
        pg2.wait_for_timeout(80)
        e = pg2.evaluate(ETC_JS)
        if e.get("err") or e.get("ws") != "normal" or (e.get("sw") or 0) > (e.get("cw") or 0) + 1 or (e.get("right") or 0) > (e.get("cRight") or 1) + 1 or (e.get("docSW") or 0) > (e.get("docCW") or 0) + 1:
            out.append(("기타 줄바꿈", "PC 1500에서 «기타» 긴 문구가 넘칩니다(%s)" % e))
        if e2:
            out.append(("콘솔", "PC 1500 브라우저 오류 %d건 — %s" % (len(e2), str(e2[0])[:80])))
        pg2.close()
        pg2 = None

        # ── 모바일 390: 334 아코디언 · Ⅲ 지오 · 기타 줄바꿈 · 버튼 ──
        mp = _BROWSER.new_page(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        merrs = []
        mp.on("console", lambda m, e=merrs: e.append(m.text) if m.type == "error" else None)
        mp.on("pageerror", lambda ex, e=merrs: e.append("pageerror: " + str(ex)))
        mp.goto(url, wait_until="load")
        mp.wait_for_timeout(150)
        mp.evaluate("() => { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); }")
        mp.wait_for_timeout(50)
        mp.evaluate(_Q3_OPEN_JS, "2025타경1970")
        mp.wait_for_timeout(80)
        rm = mp.evaluate(r"""() => {
  try {
    var it = document.getElementById('v16-item-ten');
    var h = it.querySelector('.v16-item-h');
    var body = it.querySelector('.v16-body');
    var vis = function () { if (!body) return false; var r = body.getBoundingClientRect(); return r.height > 0 && getComputedStyle(body).display !== 'none'; };
    h.click(); var a1 = { open: it.classList.contains('open'), vis: vis() };
    h.click(); var a2 = { open: it.classList.contains('open'), vis: vis() };
    return { a1: a1, a2: a2 };
  } catch (e) { return { err: String(e) }; }
}""")
        if rm.get("err") or not (rm.get("a1") or {}).get("open") or (rm.get("a2") or {}).get("open"):
            out.append(("모바일 334", "모바일에서 ② 아코디언이 열고 닫히지 않습니다(%s)" % rm))
        e = mp.evaluate(ETC_JS)
        if e.get("err") or e.get("ws") != "normal" or (e.get("sw") or 0) > (e.get("cw") or 0) + 1 or (e.get("right") or 0) > (e.get("cRight") or 1) + 1 or (e.get("docSW") or 0) > (e.get("docCW") or 0) + 1:
            out.append(("기타 줄바꿈", "모바일 390에서 «기타» 긴 문구가 넘칩니다(%s)" % e))
        gg = mp.evaluate(_SIM_GEO_JS)
        out.extend(_sim_geo_probs("모바일", gg))
        ok = mp.evaluate(_Q3_OPEN_JS, "2025타경22180")
        mp.wait_for_timeout(80)
        rb = mp.evaluate(r"""() => {
  try {
    var n = 0, bad = [];
    ['q1', 'ten', 'q3', 'occ', 'unreg', 'noown'].forEach(function (k) {
      var it = document.getElementById('v16-item-' + k);
      if (!it) return;
      if (!it.classList.contains('open')) it.querySelector('.v16-item-h').click();
      var b = it.querySelector('.v16-body .v22-note-btn');
      if (b) n++; else bad.push(k);
    });
    return { n: n, bad: bad };
  } catch (e) { return { err: String(e) }; }
}""")
        if rb.get("err") or rb.get("n") != 6:
            out.append(("모바일 335", "모바일에서 매각물건명세서 원문 보기 버튼이 6곳에 없습니다(%s)" % rb))
        if merrs:
            out.append(("콘솔", "모바일 브라우저 오류 %d건 — %s" % (len(merrs), str(merrs[0])[:80])))

        _note(ctx, "3페이지 12-22 일괄(333~335·340~341 대기 + 342 비교 오류 5건): 333 ③·① 안전 초록(#1A6B42)·주의(#A87800) 확인 · 334 ② 아코디언 ▼ 열기/닫기(PC·모바일) · 335 ①~⑥ 매각물건명세서 원문 보기(+①·④ 현황조사서 원문 보기) 맨 아래 버튼·팝업 · 340~341 새 양식(① 수입·② 지출·③ 예상 투자수익(①-②)·지출.계·대출이자(N개월)) 세로줄 맞춤 · 342 510016 ⑤8·⑥1 · 1970 ③2) 예·기타·위험 · 524·52833·30576·101970·10334 미등기/제시외 확인 필요·⑥ 주의 · 344 10334 면적상세 «멸실» 3건 ⑥ «매각여부 멸실·취득 불가(없음)·멸실등기 정리 여부 확인»·⑥ 매우위험 · ②·④ 현황조사 연동 · Ⅰ 기타 줄바꿈(1400·1500·390)")
    except Exception as e:
        out.append(("일괄", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        for p in (pg, pg2, mp):
            try:
                if p is not None:
                    p.close()
            except Exception:
                pass
    return out



_PM_OPEN_JS = r"""() => {
  try {
    var out = {};
    var txt = function (e) { return e ? String(e.innerText || e.textContent || '').replace(/\s+/g, ' ').trim() : ''; };
    var ids = CASES.map(function (x) { return x.id; });
    var read = function (cid) {
      var c = CASES.find(function (x) { return x.id === cid; });
      if (!c) return { missing: true };
      state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
      document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
      ['q1', 'ten', 'q3', 'occ', 'unreg', 'noown', 'viol'].forEach(function (k) {
        var it = document.getElementById('v16-item-' + k);
        if (it && !it.classList.contains('open')) { var h = it.querySelector('.v16-item-h'); if (h) h.click(); }
      });
      var ten = document.getElementById('v16-item-ten');
      var q3el = document.getElementById('v16-item-q3');
      var v = document.getElementById('v16-item-viol');
      var q3 = Array.from(q3el.querySelectorAll('.v18-q3 > li')).map(function (li) { return (String(li.className).match(/st-(o|x|na)/) || [])[1] || ''; }).join('');
      var q3picks = Array.from(q3el.querySelectorAll('.v18-q3 > li')).map(function (li) {
        var me = li.querySelector('.qt .v18-opt.on');
        return me ? txt(me) : '';
      }).join(',');
      var blink = document.querySelectorAll('#v16-root .v16-frblink').length;
      var anim = '';
      var be = document.querySelector('#v16-root .v16-frblink');
      if (be) anim = getComputedStyle(be).animationName || '';
      var dv = ten.querySelector('.v16-tendates .v16-dv');
      var dsub = ten.querySelector('.v16-tendates .v16-dsub');
      var crit = Array.from(ten.querySelectorAll('.v16-crit tbody tr')).map(function (tr) { return Array.from(tr.children).map(txt).join('|'); });
      var q1 = document.getElementById('v16-item-q1');
      var q1n = q1.querySelector('.v1-q1note, .v16-q1note');
      var rootEl = document.getElementById('v16-root');
      var body = (rootEl ? (rootEl.textContent || rootEl.innerText) : '') || '';
      return {
        fr: c.firstRight || '', dates: txt(dv), dsub: txt(dsub), blink: blink, anim: anim, q3: q3, q3picks: q3picks,
        crit: crit, q1note: q1n ? txt(q1n) : '', body: String(body).replace(/\s+/g, ' ').trim(),
        occ: txt(document.getElementById('v16-item-occ')), unreg: txt(document.getElementById('v16-item-unreg')),
        noown: txt(document.getElementById('v16-item-noown')), ten: txt(ten), q1: txt(q1),
        sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth
      };
    };
    ['2025타경1724', '2025타경12296', '2025타경65139', '2025타경510016', '2025타경41795', '2025타경22180', '2025타경1187', '2025타경1197', '2026타경100298', '2025타경4212', '2025타경514170', '2025타경13083', '2025타경52833', '2025타경1970'].forEach(function (cid) { out[cid] = read(cid); });
    // 합성 시험 — 건물 최선순위설정일 복수(가장 앞선 날짜 기준 + 빨간 깜빡임)
    var bc = JSON.parse(JSON.stringify(CASES.find(function (x) { return x.id === '2025타경22180'; })));
    bc.id = 'SYNTH-BUILD-MULTI'; bc.uid = 'SYNTH-BUILD-MULTI'; bc.firstRight = '2019-03-02';
    bc.firstRightBuilds = ['2019-03-02', '2021-07-15']; bc.firstRightLand = '2019-03-02';
    CASES.push(bc);
    out.synth = read('SYNTH-BUILD-MULTI');
    CASES.pop();
    // 합성 시험 — 토지·건물 같음(대부분) → 경고 없음
    var sc = JSON.parse(JSON.stringify(CASES.find(function (x) { return x.id === '2025타경1197'; })));
    sc.id = 'SYNTH-SAME'; sc.uid = 'SYNTH-SAME'; sc.firstRight = '2016-04-21'; sc.firstRightLand = '2016-04-21'; sc.firstRightBuild = '2016-04-21';
    CASES.push(sc);
    out.synth_same = read('SYNTH-SAME');
    CASES.pop();
    return out;
  } catch (e) { return { err: String(e).slice(0, 200) }; }
}"""


def search_3pPriorityMulti261222(ctx):
    """3페이지 최선순위설정일 복수 규칙 + 19건 원자료 연동 오류 일괄 수정(2026-12-22) — ① 토지·건물 최선순위설정일이 다르면 빨간 깜빡임 «목록별 최선순위 상이»·«각 목록의 최선순위 설정 확인 필요»·«주의·위험»·기준표 «건물 기준 (토지 상이 — 확인 필요)»(금액 -) ② 같은 목록에 여러 개면 가장 앞선 날짜 기준 + «최선순위 설정 확인 필요» 빨간 깜빡임(510016=법원 매각물건명세서 2023.05.26 기준, 41795·22180=앞선 날짜) ③ 같으면 경고 없음(합성 시험) ④ 원자료 연동(65139 임차인 12명·대항력 0·기준 2014.05.01, 41795 임차인 5명, 1724 제시외 확인 필요, 1187 입찰외제시외, 1197 제시외 5건, 12296 옥탑, 100298 가압류 소멸·현황조사 공란, 4212·514170·1187·13083 ④ 현황조사 원문, 22180 비고란 추가 확인, 52833 ③2) «토지», 1970 농취증 해당없음) ⑤ PC 1400·모바일 390 콘솔 오류 0·가로 넘침 0."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("frInfo16", "최선순위설정일 목록 분류 함수"), ("frWarnBlock16", "0명 사건 경고 상자"),
                    ("firstRightLand", "토지 최선순위설정일 필드"), ("firstRightBuild", "건물 최선순위설정일 필드"),
                    ("firstRightBasis", "법원 최선순위설정일 기준일 필드"), ("firstRightLands", "토지 최선순위설정일 목록"),
                    ("목록별 최선순위 상이", "상이 빨간 깜빡임 글씨"), ("최선순위 설정 확인 필요", "복수 빨간 깜빡임 글씨"),
                    ("각 목록의 최선순위 설정 확인 필요", "상이 안내 문구"), ("건물 기준 (토지 상이 — 확인 필요)", "기준표 대체 문구"),
                    ("v16-frblink", "빨간 깜빡임 CSS 클래스"), ("q1Remark16", "① 비고란 추가 확인 함수"),
                    ("households", "현황조사 공란 사건 전입세대")):
        if tok not in raw:
            out.append(("파일", "%s(«%s»)가 파일에 없습니다" % (nm, tok)))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("복수 규칙", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        for tag, w, h, is_mob in (("PC 1400", 1400, 1000, False), ("모바일 390", 390, 844, True)):
            kw = {"viewport": {"width": w, "height": h}}
            if is_mob:
                kw.update(device_scale_factor=2, is_mobile=True, has_touch=True)
            pg = _BROWSER.new_page(**kw)
            errs = []
            pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
            pg.goto(url, wait_until="load")
            pg.wait_for_timeout(180)
            pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
            pg.wait_for_timeout(50)
            r = pg.evaluate(_PM_OPEN_JS)
            if r.get("err"):
                out.append((tag, "화면을 읽지 못했습니다: %s" % r["err"]))
                pg.close(); pg = None
                continue
            def has(say, d, toks, want=True):
                body = (d or {}).get("body") or ""
                miss = [t for t in toks if (t in body) != want]
                if miss:
                    out.append((say, "%s: %s" % ("없음" if want else "있음", ", ".join(miss[:6]))))
            # ── ① 토지·건물 상이 ──
            FR_WANT = {"2025타경1724": "2018.06.25. 근저당권 등", "2025타경12296": "2022.09.30. 근저당권 등", "2025타경65139": "2014.05.01. 근저당권 등"}
            for cid in ("2025타경1724", "2025타경12296", "2025타경65139"):
                d = r.get(cid) or {}
                want = FR_WANT[cid]
                if cid == "2025타경1724":
                    if want not in (d.get("body") or ""):
                        out.append((cid + " 빨간 깜빡임", "0명 사건 ②에 «%s»가 없습니다" % want))
                elif (d.get("dates") or "") != want:
                    out.append((cid + " 빨간 깜빡임", "최선순위설정일 칸이 «%s»가 아닙니다(«%s»)" % (want, d.get("dates") or "")))
                if not d.get("blink") or d.get("anim") in ("", "none", None):
                    out.append((cid + " 빨간 깜빡임", "빨간 깜빡임(.v16-frblink)이 없거나 움직이지 않습니다(개수 %s · 애니 %s)" % (d.get("blink"), d.get("anim"))))
                has(cid + " 상이 안내", d, ["각 목록의 최선순위 설정 확인 필요", "주의·위험"])
            if "토지 2018.01.19 / 건물 2018.06.25" not in ((r.get("2025타경1724") or {}).get("body") or ""):
                out.append(("1724 날짜", "토지 2018.01.19 / 건물 2018.06.25가 나란히 표시되지 않았습니다"))
            if (r.get("2025타경12296") or {}).get("dsub", "").find("토지 2021.07.16") < 0 or (r.get("2025타경12296") or {}).get("dsub", "").find("건물 2022.09.30") < 0:
                out.append(("12296 날짜", "토지 2021.07.16 / 건물 2022.09.30가 나란히 표시되지 않았습니다(«%s»)" % (r.get("2025타경12296") or {}).get("dsub")))
            if (r.get("2025타경65139") or {}).get("dsub", "").find("토지 2013.08.28") < 0 or (r.get("2025타경65139") or {}).get("dsub", "").find("건물 2014.05.01") < 0:
                out.append(("65139 날짜", "토지 2013.08.28 / 건물 2014.05.01가 나란히 표시되지 않았습니다(«%s»)" % (r.get("2025타경65139") or {}).get("dsub")))
            for cid in ("2025타경1724", "2025타경12296", "2025타경65139"):
                d = r.get(cid) or {}
                body = d.get("body") or ""
                if "건물 기준 (토지 상이 — 확인 필요)" not in body:
                    out.append((cid + " 기준표", "«건물 기준 (토지 상이 — 확인 필요)»가 화면에 없습니다"))
                if cid != "2025타경1724":
                    cr = d.get("crit") or []
                    if len(cr) < 2 or "건물 기준 (토지 상이 — 확인 필요)" not in cr[0] or "건물 기준 (토지 상이 — 확인 필요)" not in cr[1]:
                        out.append((cid + " 기준표", "기준표 두 줄이 «…건물 기준 (토지 상이 — 확인 필요)»가 아닙니다(%s)" % (cr[:2],)))
                    if "만원" in " ".join(cr) or ("|" + "-|" + "-|" + "-") not in ("|" + "|".join(cr[0].split("|")[1:]) if cr else ""):
                        pass
                    for row in cr[:2]:
                        cells = row.split("|")
                        if len(cells) >= 4 and any(("%s만원" % "") in c for c in cells[1:4]) and any(c.strip() not in ("-", "") for c in cells[2:4]):
                            out.append((cid + " 기준표", "상이 기준표 금액 칸이 비워지지 않았습니다(%s)" % (cells[:4],)))
                        break
            # 1724 0명 사건 — ②에 경고 상자 + ⑥는 매각 제외 단정 없음
            d = r.get("2025타경1724") or {}
            body = d.get("body") or ""
            for tok in ("다용도실 25.8㎡", "미등기/제시외(매각 포함 여부 명세서 확인 필요)", "확인 필요"):
                if tok not in body:
                    out.append(("1724 ⑤", "⑤에 «%s»가 없습니다" % tok))
            if "원자료에서 매각 제외로 확인된 물건은 없습니다" not in (d.get("noown") or ""):
                out.append(("1724 ⑥", "⑥가 매각 제외 «다용도실»로 단정돼 있습니다(«%s»)" % (d.get("noown") or "")[:90]))
            if "폐문 상태로 점유자 불명" not in (d.get("occ") or ""):
                out.append(("1724 ④", "④가 현황조사(폐문·전입세대 없음)와 다릅니다(«%s»)" % (d.get("occ") or "")[:90]))
            # ── ② 같은 목록 복수 ──
            for cid, dd, basis, want in (("2025타경510016", "2020.01.03 · 2023.05.26", "23.02.21", "2023.5.26. 근저당권 등"), ("2025타경41795", "2022.09.02 · 2024.02.07", "21.05.11", "2022.09.02. 근저당권 등"), ("2025타경22180", "2011.09.28 · 2015.05.19", "10.07.26", "2011.09.28. 근저당권 등")):
                d = r.get(cid) or {}
                if (d.get("dates") or "") != want:
                    out.append((cid + " 복수", "최선순위설정일 칸이 «%s»(빨간 글씨 + 등)가 아닙니다(«%s»)" % (want, d.get("dates") or "")))
                if not d.get("blink") or d.get("anim") in ("", "none", None):
                    out.append((cid + " 복수", "빨간 깜빡임이 없거나 움직이지 않습니다(개수 %s · 애니 %s)" % (d.get("blink"), d.get("anim"))))
                if dd not in (d.get("dsub") or ""):
                    out.append((cid + " 복수", "«%s» 두 날짜가 나란히 없습니다(«%s»)" % (dd, d.get("dsub"))))
                if basis not in " ".join(d.get("crit") or []):
                    out.append((cid + " 복수", "기준표가 기준일(%s) 법령이 아닙니다(%s)" % (basis, (d.get("crit") or [])[:1])))
            if "2023.05.26" not in ((r.get("2025타경510016") or {}).get("dsub") or "") or "2023.5.26. 근저당권 등" not in ((r.get("2025타경510016") or {}).get("dates") or ""):
                out.append(("510016 기준일", "법원 매각물건명세서 최선순위설정일(2023.5.26. 근저당권 등) 표시가 아닙니다(«%s» · «%s»)" % ((r.get("2025타경510016") or {}).get("dates"), (r.get("2025타경510016") or {}).get("dsub"))))
            # 합성 — 건물 복수는 가장 앞선 날짜(2019.03.02) 기준 + 빨간 깜빡임
            s = r.get("synth") or {}
            if (s.get("dates") or "") != "2019.03.02 등":
                out.append(("건물 복수 시험", "«2019.03.02 등»(건물 가장 빠른 날 + 등)이 아닙니다(«%s»)" % (s.get("dates") or "")))
            if "토지 2019.03.02 / 건물 2019.03.02 · 2021.07.15" not in (s.get("dsub") or ""):
                out.append(("건물 복수 시험", "토지·건물 날짜 나란히 표시가 아닙니다(«%s»)" % (s.get("dsub") or "")))
            if "2018.09.18" not in " ".join(s.get("crit") or []) and "18.09.18" not in " ".join(s.get("crit") or []):
                out.append(("건물 복수 시험", "기준표가 앞선 날짜(2019.03.02 → 2018.09.18 법령)가 아닙니다(%s)" % ((s.get("crit") or [])[:1],)))
            if not s.get("blink"):
                out.append(("건물 복수 시험", "빨간 깜빡임이 없습니다"))
            # 합성 — 같음은 경고 없음
            ss = r.get("synth_same") or {}
            if ss.get("blink"):
                out.append(("같음 시험", "토지·건물 설정일이 같은데 빨간 깜빡임이 %s개 나옵니다" % ss.get("blink")))
            # ── ④ 원자료 연동 ──
            for cid, tok in (("2025타경1724", "폐문 상태로 점유자 불명 — 등록된 전입세대 없음"),
                             ("2025타경1187", "폐문부재로 점유자 조사 불가 — 소유자 김동완 전입(2025.05.23), 실제 점유 확인 필요"),
                             ("2025타경4212", "개문거부·폐문부재 — 신원미상 점유자(여성)가 개문 거부, 전입세대 없음"),
                             ("2025타경514170", "폐문부재 — 소유자(채무자)와 그 가족 외 전입세대 없음"),
                             ("2025타경13083", "폐문부재 — 외국인체류확인서 등재자를 일응 임차인으로 기재(점유 확인 필요)"),
                             ("2025타경22180", "소유자(채무자) 통화 진술 — 뉴스앤거제가 임대차 없이 무상으로 사무실 이용"),
                             ("2026타경100298", "현황조사서 공란(현황조사 없음) — 전입세대 1명(김○○ 2023.08.21) 등재"),
                             ("2025타경41795", "현장 면담 결과 일부 호실 임차인 거주·202호는 폐문으로 점유 불명 — 전입세대 4세대 등재")):
                d = r.get(cid) or {}
                if tok not in (d.get("occ") or ""):
                    out.append((cid + " ④", "④가 원자료 현황조사 문구와 다릅니다(«%s»)" % (d.get("occ") or "")[:100]))
            # ── 원자료 값 반영 ──
            d = r.get("2025타경65139") or {}
            b65139 = d.get("body") or ""
            for tok in ("김영혜", "박승수", "임은혜", "기타 9명", "계 12명", "870,000,000원", "위반건축물"):
                if tok not in b65139:
                    out.append(("65139 ②", "«%s»가 화면에 없습니다" % tok))
            if "대항력 있음" in (d.get("ten") or ""):
                out.append(("65139 ②", "2014.05.01 기준인데 «대항력 있음»으로 표시됩니다"))
            if d.get("q3") != "oxxxxxxxx":
                out.append(("65139 ③", "③ 판정이 «%s» 입니다(«oxxxxxxxx» 기대 — 1) 임차권등기 예, 3) 철거 위험은 «아니요»)" % d.get("q3")))
            d = r.get("2026타경100298") or {}
            if d.get("q3") != "xxxxxxxxx":
                out.append(("100298 ③", "③ 1) «전소유자 가압류» 오탐이 남아 있습니다(«%s»)" % d.get("q3")))
            if "2014.09.05" not in (d.get("body") or ""):
                out.append(("100298 최선순위", "최선순위설정일 2014.09.05가 없습니다"))
            if (d.get("dates") or "") != "2014.09.05":
                out.append(("100298 최선순위", "최선순위설정일 칸이 «2014.09.05»가 아닙니다(«%s»)" % d.get("dates")))
            d = r.get("2025타경52833") or {}
            if "토지" not in (d.get("q3picks") or ""):
                out.append(("52833 ③2)", "2) 선택 항목에 «토지»가 체크되지 않았습니다(«%s»)" % d.get("q3picks")))
            d = r.get("2025타경1187") or {}
            for tok in ("주택일부 26.2㎡", "창고 8.8㎡", "근린시설 148.7㎡ (입찰외제시외)", "차양 9.3㎡ (입찰외제시외)", "계) 등기안됨 2건", "계) 소유권취득 불가 2건"):
                if tok not in (d.get("body") or ""):
                    out.append(("1187 ⑤⑥", "«%s»가 화면에 없습니다" % tok))
            d = r.get("2025타경1197") or {}
            for tok in ("창고 26.5㎡", "창고 6.3㎡", "거실,출입구 6.2㎡", "기타 2건", "계) 등기안됨 5건"):
                if tok not in (d.get("body") or ""):
                    out.append(("1197 ⑤", "«%s»가 화면에 없습니다" % tok))
            d = r.get("2025타경12296") or {}
            for tok in ("옥탑 12.4㎡", "계) 등기안됨 1건"):
                if tok not in (d.get("body") or ""):
                    out.append(("12296 ⑤", "«%s»가 화면에 없습니다" % tok))
            d = r.get("2025타경22180") or {}
            qn = d.get("q1note") or ""
            for tok in ("현황은 '도로'", "면적", "상이", "인접지", "81-4"):
                if tok not in qn:
                    out.append(("22180 ① 비고", "① 비고란 추가 확인에 «%s»가 없습니다(«%s»)" % (tok, qn[:100])))
            d = r.get("2025타경1970") or {}
            if "농취증 필요" in (d.get("body") or ""):
                out.append(("1970 Ⅰ 기타", "«농취증 해당없음»인데 Ⅰ 기타에 «농취증 필요»가 남아 있습니다"))
            d = r.get("2025타경4212") or {}
            if "최선순위설정일 2024.04.25" not in (d.get("ten") or ""):
                out.append(("4212 최선순위", "0명 사건 ②에 «최선순위설정일 2024.04.25»가 없습니다"))
            d = r.get("2025타경514170") or {}
            if "최선순위설정일 2022.08.08" not in (d.get("ten") or ""):
                out.append(("514170 최선순위", "0명 사건 ②에 «최선순위설정일 2022.08.08»이 없습니다"))
            d = r.get("2025타경41795") or {}
            for tok in ("김근우", "권영훈", "전재곤", "기타 2명", "계 5명", "전체 임차인 보기 (5명)"):
                if tok not in (d.get("ten") or ""):
                    out.append(("41795 ②", "임차인 «%s»가 없습니다" % tok))
            # 넘침·콘솔
            for cid, d in r.items():
                if isinstance(d, dict) and (d.get("sw") or 0) > (d.get("cw") or 0) + 1:
                    out.append((tag + " 넘침", "%s 화면이 가로로 넘칩니다(%spx)" % (cid, (d.get("sw") or 0) - (d.get("cw") or 0))))
            if errs:
                out.append(("콘솔", "%s 브라우저 오류 %d건 — %s" % (tag, len(errs), str(errs[0])[:100])))
            pg.close(); pg = None
    except Exception as e:
        out.append(("복수 규칙", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try: pg.close()
            except Exception: pass
    if not out:
        _note(ctx, "3페이지 최선순위설정일 복수 규칙·19건 원자료 연동(2026-12-22): 토지·건물 상이 1724·12296·65139 «목록별 최선순위 상이» 빨간 깜빡임·기준표 «건물 기준 (토지 상이 — 확인 필요)» · 같은 목록 복수 510016(기준 2023.05.26)·41795·22180 «최선순위 설정 확인 필요»(앞선 날짜 기준) · 건물 복수 합성 시험 · 같음 경고 0 · 원자료 연동(65139 임차인 12명·합계 8억 7,000만·대항력 0·③3) x, 41795 임차인 5명, 1724 제시외 확인 필요, 1187 입찰외제시외 2건, 1197 제시외 5건, 12296 옥탑, 100298 ③1) x·현황조사 공란, 4212·514170·1187·13083·22180 ④ 현황조사, 52833 ③2) 토지, 1970 농취증, 22180 ① 비고란 3건) — PC 1400·모바일 390 콘솔 오류 0·가로 넘침 0")
    return out


# ── 2026-12-22 「3페이지 판정 조견표」·「신호등 조견표」 분리 — 새 검사 2개 ──────────────────
def _rules_paths(path):
    """조견표 JSON 자리를 찾는다 (2026-12-22 수정).

    · 작업소: 화면은 /workspace/pv-deploy/index.html — 화면 폴더(D)/items 와 한 단계 위(W)/items 두 벌을 모두 잰다.
    · 저장소·GitHub Actions·pre-push 검사 폴더: 화면이 저장소 루트에 바로 있고 items 사본이 한 벌뿐이다.
      → 화면 파일이 있는 폴더(D)를 기준으로 찾는다(옛 코드는 «두 단계 위»를 루트로 보아
        저장소·Actions에서 items 를 못 찾고 거짓 차단을 냈다).
    """
    d = os.path.dirname(os.path.abspath(path))   # 화면 폴더
    w = os.path.dirname(d)                        # 작업소 루트(저장소 체크아웃이면 저장소 바깥)
    nm1, nm2 = "3페이지_판정_조견표.json", "신호등_조견표.json"
    fi_d, fi_w = os.path.join(d, "items", nm1), os.path.join(w, "items", nm1)
    si_d, si_w = os.path.join(d, "items", nm2), os.path.join(w, "items", nm2)
    if os.path.isfile(fi_d) and os.path.isfile(fi_w):
        # 작업소: W/items(정본) → f_, D/items(pv-deploy 사본) → d_
        return (d, fi_w, si_w, fi_d, si_d)
    if os.path.isfile(fi_d):
        # 저장소·Actions·검사 폴더: 한 벌뿐 — 같은 파일을 두 번 잰다
        return (d, fi_d, si_d, fi_d, si_d)
    # 화면 폴더에 없으면 옛처럼 W 기준(파일 없음 오류를 그대로 보여 준다)
    return (d, fi_w, si_w, os.path.join(d, "pv-deploy", "items", nm1), os.path.join(d, "pv-deploy", "items", nm2))


_RULES_BAN = (
    ("var Q3_OPTS = {", "옛 ③ 선택지 상수 Q3_OPTS"),
    ("var RISK16_SCORE", "옛 계기판 점수표 RISK16_SCORE"),
    ("var RISK16_NAME", "옛 등급 이름표 RISK16_NAME"),
    ("var RISK16_RANGE", "옛 등급 범위표 RISK16_RANGE"),
    ("var RISK16_ZONE", "옛 계기판 구간표 RISK16_ZONE"),
    ("var G_LABEL", "옛 등급 이름표 G_LABEL"),
    ("var GRADE_RANK", "옛 등급 순위 GRADE_RANK"),
    ("SCORES = [10, 35, 70, 95]", "옛 계기판 점수 배열 SCORES"),
    ("'가처분', '가등기', '전세권'", "옛 ③ 1) 위험 권리 키워드 목록"),
    ("'예고등기', '철거가처분', '구분지상권'", "옛 ③ 1) 추가 위험 권리 목록"),
    ("'무단\\s*증축', '불법\\s*증축'", "옛 ③ 3) 철거 표현 정규식"),
    ("'정상매각', '건물만 매각', '토지만 매각'", "옛 ③ 2) 매각 제한 표현 목록"),
    ("'권리 없음'", "옛 ③ 1) 권리없음 표현 리터럴"),
)


def search_3pRulesNoDup261222(ctx):
    """「3페이지 판정 조견표」·「신호등 조견표」 분리 — ① 조견표 밖 본문 코드에 옛 중복 판정 기준(상수·목록·질문 문구) 0 ② 조견표 JSON 안에 질문 14+9개 모두 있음 ③ 주입 블록은 규칙·신호등 각 1곳 ④ 본문이 window.__3P_RULES·window.__3P_SIGNAL 을 읽음 ⑤ 조견표 파일 4개 존재."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    w = _strip_inj(raw)
    if w == raw:
        out.append(("주입 블록", "조견표 주입 블록(/*:3P_RULES_INJECT_BEGIN:*/ … __3P_SIGNAL)이 없어 본문 잔존 검사를 할 수 없습니다"))
    for tok, nm in _RULES_BAN:
        if tok in w:
            out.append(("중복 기준 잔존", "본문 코드(조견표 밖)에 %s 가 남아 있습니다: %s" % (nm, tok)))
    qts = list(_Q1_QTEXT) + list(_Q3_QTEXT)
    for t in qts:
        if t in w:
            out.append(("질문 문구 중복", "질문 문구가 조견표 밖 본문에 또 있습니다: «%s»" % t))
    rules = _inj_json(raw, _INJ_RB, _INJ_RE, "__3P_RULES")
    if rules is None:
        out.append(("주입 블록", "window.__3P_RULES 주입 블록이 없습니다"))
    else:
        q1q = [str(x.get("질문") or "") for x in ((rules.get("①") or {}).get("문항") or [])]
        q3q = [str(x.get("질문") or "") for x in ((rules.get("③") or {}).get("문항") or [])]
        for t in _Q1_QTEXT:
            if t not in q1q:
                out.append(("조견표 질문", "① 질문이 조견표에 없습니다: «%s»" % t))
        for t in _Q3_QTEXT:
            if t not in q3q:
                out.append(("조견표 질문", "③ 질문이 조견표에 없습니다: «%s»" % t))
    if raw.count(_INJ_RB) != 1 or raw.count(_INJ_SB) != 1:
        out.append(("주입 블록", "조견표 주입 블록이 1곳이 아닙니다(규칙 %d · 신호등 %d)" % (raw.count(_INJ_RB), raw.count(_INJ_SB))))
    for tok in ("window.__3P_RULES", "window.__3P_SIGNAL"):
        if w.count(tok) < 2:
            out.append(("주입 연동", "본문 코드가 %s 를 읽지 않습니다(%d곳)" % (tok, w.count(tok))))
    for p in _rules_paths(path)[1:]:
        if not os.path.isfile(p):
            out.append(("조견표 파일", "%s 가 없습니다" % os.path.relpath(p, os.path.dirname(os.path.dirname(os.path.abspath(path))))))
    _note(ctx, "판정 조견표 단일 출처: 조견표 밖 옛 기준 상수·목록·질문 문구 잔존 0 · 주입 블록 규칙 1곳·신호등 1곳 · 질문 ① 15 + ③ 9 조견표 안 · 조견표 파일 4개(items·pv-deploy/items)")
    return out


_R3P_RULES_MUT_JS = r"""() => {
  try {
    var out = {};
    var cA = CASES.find(function (x) { return x.id === '2025타경65139'; });
    var cB = CASES.find(function (x) { return x.id === '2025타경1422' && x.court === '인천지방법원'; });
    if (!cA || !cB) return {err: 'case_not_found'};
    var S = window.__3P_SIGNAL, R = window.__3P_RULES;
    out.sigBase = window.v16.risk(cA).pct;
    var oldS = S['등급']['r']['계기판']; S['등급']['r']['계기판'] = 77;
    out.sigMut = window.v16.risk(cA).pct;
    S['등급']['r']['계기판'] = oldS;
    out.sigRest = window.v16.risk(cA).pct;
    out.q3Base = window.v18.q3(cB)[0].st;
    var kw = R['③']['규칙']['1']['권리키워드'];
    kw.push('대지권');
    out.q3Mut = window.v18.q3(cB)[0].st;
    kw.pop();
    out.q3Rest = window.v18.q3(cB)[0].st;
    out.qBase = window.v18.q3(cB)[0].q;
    var Q = R['③']['문항'][0]; var qOld = Q['질문']; Q['질문'] = '시험 질문 가나다';
    out.qMut = window.v18.q3(cB)[0].q;
    Q['질문'] = qOld;
    out.qRest = window.v18.q3(cB)[0].q;
    return out;
  } catch (e) { return {err: String(e).slice(0, 140)}; }
}"""


def search_3pRulesInject261222(ctx):
    """「3페이지 판정 조견표」·「신호등 조견표」 JSON 주입 일치 — ① index.html 안 window.__3P_RULES·window.__3P_SIGNAL 내용 == items/*.json == pv-deploy/items/*.json ② 조견표 모양(①~⑦·최선순위·특별매각조건·공통 · ③ 문항 9 · 신호등 등급 g·y·r·v) ③ tools/build_3p_rules.py 존재 ④ 브라우저 변이 시험 — 신호등 점수(v 95→r 70→77)·③ 권리키워드(대지권 추가)·③ 질문 문구를 바꾸면 화면 판정·문구가 즉시 따라 바뀌고 되돌리면 원래대로 ⑤ 조견표 주입 블록이 없는 사본에서는 읽기 실패(음성)."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    root, f_rules, f_sig, d_rules, d_sig = _rules_paths(path)
    rules = _inj_json(raw, _INJ_RB, _INJ_RE, "__3P_RULES")
    sig = _inj_json(raw, _INJ_SB, _INJ_SE, "__3P_SIGNAL")
    if rules is None:
        out.append(("주입 일치", "index.html 안 window.__3P_RULES 주입을 읽지 못했습니다"))
    if sig is None:
        out.append(("주입 일치", "index.html 안 window.__3P_SIGNAL 주입을 읽지 못했습니다"))
    for fp, obj, nm in ((f_rules, rules, "items/3페이지_판정_조견표.json"), (f_sig, sig, "items/신호등_조견표.json"),
                        (d_rules, rules, "pv-deploy/items/3페이지_판정_조견표.json"), (d_sig, sig, "pv-deploy/items/신호등_조견표.json")):
        try:
            fj = json.load(open(fp, encoding="utf-8"))
        except Exception as e:
            out.append(("주입 일치", "%s 파일을 읽지 못했습니다: %s" % (nm, str(e)[:80])))
            continue
        if obj is not None and fj != obj:
            out.append(("주입 일치", "%s 내용이 index.html 주입 내용과 다릅니다 — tools/build_3p_rules.py 를 다시 돌리세요" % nm))
    try:
        if json.load(open(f_rules, encoding="utf-8")) != json.load(open(d_rules, encoding="utf-8")):
            out.append(("사본", "items 와 pv-deploy/items 의 판정 조견표가 다릅니다"))
        if json.load(open(f_sig, encoding="utf-8")) != json.load(open(d_sig, encoding="utf-8")):
            out.append(("사본", "items 와 pv-deploy/items 의 신호등 조견표가 다릅니다"))
    except Exception:
        pass
    if rules is not None:
        for k in ("①", "②", "③", "④", "⑤", "⑥", "⑦", "최선순위", "특별매각조건", "공통"):
            if k not in rules:
                out.append(("조견표", "판정 조견표에 «%s» 칸이 없습니다" % k))
        r3 = (rules.get("③") or {})
        if len(r3.get("문항") or []) != 9:
            out.append(("조견표", "③ 문항이 9개가 아닙니다(%d)" % len(r3.get("문항") or [])))
        if len((rules.get("①") or {}).get("문항") or []) != 15:
            out.append(("조견표", "① 문항이 15개가 아닙니다(%d)" % len((rules.get("①") or {}).get("문항") or [])))
    if sig is not None:
        for k in ("g", "y", "r", "v"):
            if k not in (sig.get("등급") or {}):
                out.append(("신호등 조견표", "등급 «%s»가 없습니다" % k))
    if not any(os.path.isfile(os.path.join(r, "tools", "build_3p_rules.py")) for r in (root, os.path.dirname(root))):
        out.append(("빌드 스크립트", "tools/build_3p_rules.py 가 없습니다"))
    # 음성 시험(오프라인) — 주입 블록을 지운 본문에서는 읽기 실패여야 한다
    if _inj_json(_strip_inj(raw), _INJ_RB, _INJ_RE, "__3P_RULES") is not None:
        out.append(("음성 시험", "주입 블록을 지운 본문에서도 조견표를 읽었습니다"))
    # 변이 시험(브라우저)
    try:
        _get_page(path)
    except Exception as e:
        return out + [("변이 시험", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: errs.append("pageerror: " + str(e)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_timeout(450)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        pg.wait_for_timeout(60)
        mt = pg.evaluate(_R3P_RULES_MUT_JS) or {}
        if mt.get("err"):
            out.append(("변이 시험", "변이 시험을 돌리지 못했습니다: %s" % mt.get("err")))
        else:
            if not (mt.get("sigBase") == 70 and mt.get("sigMut") == 77 and mt.get("sigRest") == 70):
                out.append(("변이 시험", "신호등 조견표 계기판 점수를 70→77 로 바꿨을 때 계기판 %%가 따라오지 않았습니다: %s → %s → %s(되돌림)" % (mt.get("sigBase"), mt.get("sigMut"), mt.get("sigRest"))))
            if not (mt.get("q3Base") == "x" and mt.get("q3Mut") == "o" and mt.get("q3Rest") == "x"):
                out.append(("변이 시험", "판정 조견표 ③ 1) 권리키워드에 «대지권»을 넣었을 때 1) 판정이 x→o 로 바뀌지 않았습니다: %s → %s → %s(되돌림)" % (mt.get("q3Base"), mt.get("q3Mut"), mt.get("q3Rest"))))
            if not (mt.get("qBase") and mt.get("qMut") == "시험 질문 가나다" and mt.get("qRest") == mt.get("qBase")):
                out.append(("변이 시험", "판정 조견표 ③ 1) 질문 문구를 바꿨을 때 화면 질문이 따라 바뀌지 않았습니다: %s → %s → %s(되돌림)" % (mt.get("qBase"), mt.get("qMut"), mt.get("qRest"))))
        if errs:
            out.append(("콘솔", "변이 시험 중 브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:80])))
        _note(ctx, "조견표 JSON 주입 일치: index.html 주입 == items/*.json == pv-deploy/items/*.json (작업소 4파일 · 저장소 한 벌이면 그 파일) · 변이 시험 — 신호등 점수 70→77→70 · ③ 1) 판정 x→o→x · ③ 질문 문구 교체/복원 확인 · 음성(블록 제거) 실패 확인")
    except Exception as e:
        out.append(("변이 시험", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:
                pass
    return out



_R3P_RT_OPEN_JS = """(cid) => {
  try {
    if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
    var c = CASES.find(function (x) { return x.id === cid; });
    if (!c) return 'case_not_found';
    state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
    document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
    return 'ok';
  } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""

_R3P_RT_READ_JS = r"""() => {
  const qa = s => Array.from(document.querySelectorAll(s));
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const out = {};
  try {
    const q3 = document.getElementById('v16-item-q3');
    const ten = document.getElementById('v16-item-ten');
    if (!q3 || !ten) return {err: 'no_items'};
    if (!q3.classList.contains('open')) q3.querySelector('.v16-item-h').click();
    if (!ten.classList.contains('open')) ten.querySelector('.v16-item-h').click();
    const whyEls = Array.from(q3.querySelectorAll('.v18-q3 > li .v18-q3why'));
    out.whyCount = whyEls.length;
    out.why = whyEls[0] ? norm(whyEls[0].textContent) : '';
    out.whyIn1 = !!(whyEls[0] && whyEls[0].closest('li') && whyEls[0].closest('li').getAttribute('data-n') === '1');
    const li2 = q3.querySelectorAll('.v18-q3 > li')[1];
    out.opt2 = li2 ? Array.from(li2.querySelectorAll('.qt .v18-opt')).map(function (lb) {
      const inp = lb.querySelector('input');
      return {t: norm(lb.textContent), ck: !!(inp && inp.checked), on: /(^|\s)on(\s|$)/.test(lb.className)};
    }) : [];
    out.tenG = ten.getAttribute('data-g');
    out.regwarn = qa('#v16-root .v16-tenwrap .v16-regwarn').map(e => norm(e.textContent));
    out.reglead = qa('#v16-root .v16-reglead').map(e => norm(e.textContent));
    out.regflag = qa('#v16-root .v16-tenwrap td.who .regflag').map(e => norm(e.textContent));
    out.taxwarn = qa('#v16-root .v16-tenwrap .v16-taxwarn').map(e => norm(e.textContent));
    out.taxnote = qa('#v16-root .v16-tenwrap .v16-taxnote').map(e => norm(e.textContent));
    out.tenTxt = norm(ten.querySelector('.v16-body') ? ten.querySelector('.v16-body').innerText : '');
    const un = document.getElementById('v16-item-unreg');
    if (un) {
      if (!un.classList.contains('open')) un.querySelector('.v16-item-h').click();
      out.unregG = un.getAttribute('data-g');
      out.unregTxt = norm(un.querySelector('.v16-body') ? un.querySelector('.v16-body').innerText : '');
    }
    out.sw = document.documentElement.scrollWidth; out.cw = document.documentElement.clientWidth;
  } catch (e) { out.err = String(e).slice(0, 200); }
  return out;
}"""

_R3P_RT_SWEEP_JS = r"""() => {
  const out = {why: [], dae: [], otherGita: [], anyDaeWithGita: false, anyOtherDae: []};
  try {
    out.n = CASES.length;
    CASES.forEach(function (c) {
      let q = null, it = null;
      try { q = window.v18.q3(c); it = window.v16.items(c); } catch (e) { return; }
      if (q && q[0] && q[0].why) out.why.push({id: c.id, why: q[0].why});
      const picks = (q && q[1] && q[1].picks) || [];
      const isDae = picks.indexOf('대지권') >= 0;
      if (isDae) {
        out.dae.push(c.id);
        if (picks.indexOf('기타') >= 0) out.anyDaeWithGita = true;
        out['g5_' + c.id] = it && it[4] ? it[4].g : null;
      } else {
        if (picks.indexOf('기타') >= 0) out.otherGita.push(c.id);
        if ((c.unregItems || []).some(function (x) { return /대지권/.test(String((x && x.item) || '') + ' ' + String((x && x.sub) || '')); })) out.anyOtherDae.push(c.id);
      }
    });
    return out;
  } catch (e) { return {err: String(e).slice(0, 200)}; }
}"""

_R3P_RT_SYNTH_JS = r"""() => {
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const out = {};
  const base = () => JSON.parse(JSON.stringify(CASES.find(x => x.id === '2025타경1422' && x.court === '인천지방법원')));
  const mk = (id, patch) => {
    const c = base();
    c.id = id; c.uid = '테스트법원|' + id; c.court = '테스트법원'; c.v15test = false;
    c.endDate = '2026-01-21';
    Object.assign(c, patch);
    const box = document.createElement('div');
    box.style.cssText = 'width:890px;margin:0 auto;background:#fff;';
    box.innerHTML = window.v17.page(c, false);
    document.body.appendChild(box);
    const ten = box.querySelector('#v16-item-ten');
    return {
      tenG: ten ? ten.getAttribute('data-g') : null,
      taxwarn: Array.from(box.querySelectorAll('.v16-taxwarn')).map(e => norm(e.textContent)),
      taxnote: Array.from(box.querySelectorAll('.v16-taxnote')).map(e => norm(e.textContent)),
      regwarn: Array.from(box.querySelectorAll('.v16-regwarn')).map(e => norm(e.textContent)),
      regflag: Array.from(box.querySelectorAll('.regflag')).map(e => norm(e.textContent))
    };
  };
  const okT = [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-10', judge: '대항력 있음 · 일부 인수'}];
  const A = mk('T-TAX-UNK', {taxSeizure: true, tenants: okT});
  out.unkWarn = A.taxwarn; out.unkNote = A.taxnote; out.unkG = A.tenG; out.unkRegWarn = A.regwarn;
  const B = mk('T-TAX-KNOWN', {taxSeizure: true, tenants: okT, taxAmt: 10000000, taxLegalDate: '2026-01-05'});
  out.knownNote = B.taxnote; out.knownWarn = B.taxwarn; out.knownG = B.tenG;
  const C = mk('T-TAX-FULL', {taxSeizure: true, tenants: okT, taxAmt: 40000000, taxLegalDate: '2026-01-05'});
  out.fullNote = C.taxnote; out.fullG = C.tenG;
  const D = mk('T-TAX-NONE', {tenants: okT});
  out.noneN = D.taxwarn.length + D.taxnote.length; out.noneG = D.tenG;
  const E = mk('T-TAX-NODAE', {taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-10', judge: '대항력 없음 · 소멸'}]});
  out.noDaeN = E.taxwarn.length + E.taxnote.length;
  const F = mk('T-TAX-NOFIX', {taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '-', div: '2026-01-10', judge: '대항력 있음'}]});
  out.noFixN = F.taxwarn.length + F.taxnote.length;
  const G = mk('T-TAX-LATE', {taxSeizure: true, tenants: [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-22', judge: '대항력 있음'}]});
  out.lateN = G.taxwarn.length + G.taxnote.length;
  return out;
}"""

_R3P_RT_MUT_JS = r"""() => {
  const out = {};
  try {
    const R = window.__3P_RULES;
    const c5339 = CASES.find(x => x.id === '2025타경5339' && x.court === '서울북부지방법원');
    const c1422 = CASES.find(x => x.id === '2025타경1422' && x.court === '인천지방법원');
    const rc = R['③']['규칙']['1']['임차권등기말소'];
    const old = rc['말소사유문구'];
    out.base = window.v18.q3(c5339)[0].why || '';
    rc['말소사유문구'] = '시험 사유 문구';
    out.mut = window.v18.q3(c5339)[0].why || '';
    rc['말소사유문구'] = old;
    out.rest = window.v18.q3(c5339)[0].why || '';
    const r2 = R['③']['규칙']['2'];
    const osel = r2['대지권선택'];
    out.pickBase = (window.v18.q3(c1422)[1].picks || []).join(',');
    r2['대지권선택'] = '기타';
    out.pickMut = (window.v18.q3(c1422)[1].picks || []).join(',');
    r2['대지권선택'] = osel;
    out.pickRest = (window.v18.q3(c1422)[1].picks || []).join(',');
    const tc = R['②']['조세조건'];
    const omsg = tc['확인필요문구'];
    tc['확인필요문구'] = '시험 세금 문구';
    const c = JSON.parse(JSON.stringify(c1422));
    c.id = 'T-MUT'; c.uid = '테스트법원|T-MUT'; c.court = '테스트법원'; c.endDate = '2026-01-21';
    c.taxSeizure = true;
    c.tenants = [{name: '김임차', dep: '3,000만', rent: '-', move: '2020-01-01', fix: '2020-01-05', div: '2026-01-10', judge: '대항력 있음'}];
    const box = document.createElement('div'); box.innerHTML = window.v17.page(c, false);
    out.taxMut = ((box.querySelector('.v16-taxnote') || {}).textContent || '').replace(/\s+/g, ' ').trim();
    tc['확인필요문구'] = omsg;
    const box2 = document.createElement('div'); box2.innerHTML = window.v17.page(c, false);
    out.taxRest = ((box2.querySelector('.v16-taxnote') || {}).textContent || '').replace(/\s+/g, ' ').trim();
    return out;
  } catch (e) { return {err: String(e).slice(0, 200)}; }
}"""


def search_3pRulesLeaseTax261222(ctx):
    """3페이지 판정 조견표 2026.12.29.1 — #102221(③ 1) 임차권등기 «말소 안 됨» 사유 한 줄·② 연동, ② 조세 4대 조건, ② 조건 7) 전입일 없음 → 위험 r·대항력없음 보증금 빈칸 표시 안 함) · #102251(③ 2) «대지권 미등기» → «대지권» 체크. ① 조견표 JSON 버전·조세조건·임차권등기말소·대지권미등기표현/대지권선택 · ② 실제 3건(5339 구서연·8582 김상향·13083 중국인남미란) ③1 사유·② 경고·표식 + 126956(전액 배당 예상) 표시 없음·② 0원 유지 + 65139·12296·41795 표시 없음 · ③ 41건 전수 대지권 5건만 «대지권» 체크(«기타» 아님)·⑤ 주의 유지 · ④ 합성 조세 시험(미확인 경고·금액·법정기일 확인 시 미배당 잔액·전액 배당·4조건 미충족 0) · ⑤ 변이 시험(말소사유문구·대지권선택·확인필요문구 바꾸면 화면이 따라 바뀌고 복원) · 콘솔 오류 0."""
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    rules = _inj_json(raw, _INJ_RB, _INJ_RE, "__3P_RULES") or {}
    REASON = "선순위·미배당 → 말소 안 됨, 인수 확인 필요"
    TAXMSG = "조세(당해세 등) 우선 배당으로 미배당 잔액 인수 가능성 — 확인 필요"
    TW = "*세금 압류로 임차인에 대한 배당금이 전부 지급되지 않으면, 낙찰자가 임차인의 보증금 전부 또는 일부를 인수할 수 있습니다."
    if str(rules.get("버전")) != "2026.12.29.1":
        out.append(("조견표", "판정 조견표 버전이 «%s»입니다(«2026.12.29.1» 기대)" % rules.get("버전")))
    if "#102221" not in str(rules.get("출처") or "") or "#102251" not in str(rules.get("출처") or ""):
        out.append(("조견표", "출처에 #102221·#102251 이력이 없습니다"))
    tc = (rules.get("②") or {}).get("조세조건") or {}
    if not tc:
        out.append(("조건", "② 조세조건 항목이 없습니다"))
    else:
        if str(tc.get("확인필요문구")) != TAXMSG:
            out.append(("조건", "조세조건 확인필요문구가 «%s»입니다" % (tc.get("확인필요문구") or "")[:60]))
        if str(tc.get("경고문구")) != TW:
            out.append(("조건", "조세조건 경고문구가 2026-12-21 승인 문구와 다릅니다"))
        for k in ("조세있음표현", "금액필드", "법정기일필드", "미배당잔액문구", "전액배당문구"):
            if not tc.get(k):
                out.append(("조건", "조세조건에 «%s»가 없습니다" % k))
        if len(tc.get("조건") or []) != 4:
            out.append(("조건", "조세조건 4대 조건이 %d개입니다(4개 기대)" % len(tc.get("조건") or [])))
        gd = tc.get("등급") or {}
        if gd.get("확인") != "r" or gd.get("미확인") != "v":
            out.append(("조건", "조세조건 등급이 확인 r·미확인 v가 아닙니다(%s)" % (gd,)))
    rl = (((rules.get("③") or {}).get("규칙") or {}).get("1") or {}).get("임차권등기말소") or {}
    if not rl:
        out.append(("조건", "③ 1) 임차권등기말소 규칙이 없습니다"))
    elif str(rl.get("말소사유문구")) != REASON:
        out.append(("조건", "임차권등기말소 말소사유문구가 «%s»입니다" % (rl.get("말소사유문구") or "")[:60]))
    r2 = ((rules.get("③") or {}).get("규칙") or {}).get("2") or {}
    if not r2.get("대지권미등기표현") or r2.get("대지권선택") != "대지권":
        out.append(("조건", "③ 규칙 2에 대지권미등기표현·대지권선택(대지권)이 없습니다"))
    for tok in ("regLeaseHit16", "taxHit16", "v18-q3why", "v16-regwarn", "v16-taxnote", "regflag"):
        if tok not in raw:
            out.append(("파일", "«%s»가 파일에 없습니다" % tok))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("임차권등기말소·조세", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(150)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        pg.wait_for_timeout(50)
        # ② 실제 사건: 임차권등기 «말소 안 됨» 표시 3건 + 전액 배당 예상 1건 + 대항력 없음 3건
        for cid, nm, want in (("2025타경5339", "구서연", True), ("2025타경8582", "김상향", True), ("2025타경13083", "중국인남미란", True),
                             ("2023타경126956", "박미라", False), ("2025타경65139", "", False), ("2025타경12296", "", False), ("2025타경41795", "", False)):
            ok = pg.evaluate(_R3P_RT_OPEN_JS, cid)
            if ok != "ok":
                out.append((cid, "사건을 열지 못했습니다(%s)" % ok))
                continue
            pg.wait_for_timeout(80)
            r = pg.evaluate(_R3P_RT_READ_JS)
            if r.get("err"):
                out.append((cid, "화면을 읽지 못했습니다(%s)" % r.get("err")))
                continue
            say = "③·② " + cid
            if want:
                if r.get("whyCount") != 1 or r.get("why") != ("임차권등기 — " + REASON):
                    out.append((say, "③ 1) 임차권등기 말소 사유 한 줄이 «%s»(개수 %s)입니다(«임차권등기 — %s» 1개 기대)" % (r.get("why"), r.get("whyCount"), REASON)))
                if not r.get("whyIn1"):
                    out.append((say, "③ 1) 말소 사유가 1) 줄이 아닙니다"))
                wantw = "※ 임차권등기(" + nm + ") — " + REASON
                if r.get("regwarn") != [wantw]:
                    out.append((say, "② 임차권등기 경고가 «%s»입니다(«%s» 기대)" % (r.get("regwarn"), wantw)))
                if r.get("reglead") != [wantw]:
                    out.append((say, "② 요약 줄(lead)이 «%s»입니다(«%s» 기대)" % (r.get("reglead"), wantw)))
                if r.get("regflag") != ["임차권등기 · 인수 확인"]:
                    out.append((say, "② 임차인 표 표식이 «%s»입니다(«임차권등기 · 인수 확인» 1개 기대)" % (r.get("regflag"),)))
                if r.get("tenG") != "v":
                    out.append((say, "② 등급이 «%s»입니다(«v» 기대)" % r.get("tenG")))
            else:
                if r.get("whyCount"):
                    out.append((say, "임차권등기 말소 사유가 없어야 하는데 %s개 보입니다(«%s»)" % (r.get("whyCount"), r.get("why"))))
                if r.get("regwarn") or r.get("reglead") or r.get("regflag"):
                    out.append((say, "② 임차권등기 경고·표식이 없어야 하는데 보입니다(%s / %s / %s)" % (r.get("regwarn"), r.get("reglead"), r.get("regflag"))))
                if cid == "2023타경126956":
                    if r.get("tenG") != "r":
                        out.append((say, "전액 배당 예상 사건의 ② 등급이 «%s»입니다(«r» 기대)" % r.get("tenG")))
                    if "배당받을 것으로 예상" not in (r.get("tenTxt") or ""):
                        out.append((say, "전액 배당 예상(② 0원) 기존 안내가 사라졌습니다"))
            # ③ 2) 대지권 미등기 → «대지권» 체크 (1422가 대표, 나머지 4건은 전수 시험)
            if cid == "2025타경1422":
                m = {o["t"]: o for o in (r.get("opt2") or [])}
                dz = m.get("대지권"); gt = m.get("기타")
                if not (dz and dz.get("ck") and dz.get("on")):
                    out.append((cid, "③ 2) «대지권»이 체크된 빨간 글씨가 아닙니다(%s)" % (dz,)))
                if gt and (gt.get("ck") or gt.get("on")):
                    out.append((cid, "③ 2) «기타»가 아직 체크되어 있습니다(%s)" % (gt,)))
                if r.get("unregG") != "y" or "대지권" not in (r.get("unregTxt") or ""):
                    out.append((cid, "⑤ «대지권 미등기» 주의 표시가 사라졌습니다(등급 %s)" % r.get("unregG")))
            if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
                out.append((cid, "가로로 넘칩니다(문서 %s > 창 %s)" % (r.get("sw"), r.get("cw"))))
        # 41건 전수: why 3건 · 대지권 5건
        sw = pg.evaluate(_R3P_RT_SWEEP_JS)
        if sw.get("err"):
            out.append(("전수", "읽지 못했습니다(%s)" % sw.get("err")))
        else:
            wid = sorted(x.get("id") for x in (sw.get("why") or []))
            if wid != sorted(["2025타경5339", "2025타경8582", "2025타경13083"]):
                out.append(("전수", "③1) 말소 사유가 붙은 사건이 %s입니다(5339·8582·13083 3건 기대)" % (wid,)))
            dae = sorted(sw.get("dae") or [])
            wantd = sorted(["2025타경1422", "2024타경41234", "2025타경514170", "2025타경5912(1)", "2025타경4212"])
            if dae != wantd:
                out.append(("전수", "③2) «대지권» 체크 사건이 %s입니다(%s 기대)" % (dae, wantd)))
            if sw.get("anyDaeWithGita"):
                out.append(("전수", "«대지권» 체크와 «기타»가 함께 켜진 사건이 있습니다"))
            if sw.get("anyOtherDae"):
                out.append(("전수", "대지권 미등기인데 «대지권»이 체크되지 않은 사건: %s" % (sw.get("anyOtherDae"),)))
            for k, v in sw.items():
                if k.startswith("g5_") and v != "y":
                    out.append(("전수", "%s ⑤ 등급이 «%s»입니다(«y» 주의 유지 기대)" % (k[3:], v)))
            og = sorted(sw.get("otherGita") or [])
            if len(og) != 6 or "2025타경22180" not in og or "2025타경1970" not in og:
                out.append(("전수", "대지권 미등기 외 «기타» 체크 사건이 %s입니다(기존 6건 유지 기대)" % (og,)))
            _note(ctx, "전수 41건: ③1) 임차권등기 말소 사유 3건(5339·8582·13083) · ③2) 대지권 미등기 5건 «대지권» 체크(기타 0·⑤ 주의 y 유지) · 기타 6건 유지")
        # 합성 조세 시험
        syn = pg.evaluate(_R3P_RT_SYNTH_JS)
        if syn.get("err"):
            out.append(("조세 합성", "시험 사건을 만들지 못했습니다: %s" % syn.get("err")))
        else:
            ua = syn.get("unkWarn") or []
            un = syn.get("unkNote") or []
            if ua != [TW]:
                out.append(("조세 합성", "4대 조건 미확인 경고문(«%s»)이 기존 문구와 다릅니다(%s)" % (TW[:24], ua)))
            if un != [TAXMSG]:
                out.append(("조세 합성", "미확인 확인 필요 줄이 «%s»입니다(«%s» 기대)" % (un[:1], TAXMSG)))
            if syn.get("unkG") != "v":
                out.append(("조세 합성", "미확인 조세 조건의 ② 등급이 «%s»입니다(«v» 기대)" % syn.get("unkG")))
            if syn.get("unkRegWarn"):
                out.append(("조세 합성", "임차권등기 없는 사건에 ② 임차권등기 경고가 보입니다"))
            kn = (syn.get("knownNote") or [""])[0]
            for tok in ("예상 미배당 잔액", "20,000,000원", "10,000,000원", "2026.01.05"):
                if tok not in kn:
                    out.append(("조세 합성", "금액·법정기일 확인 시 «%s»가 없습니다(«%s»)" % (tok, kn[:120])))
            if syn.get("knownG") != "r":
                out.append(("조세 합성", "확인된 조세 조건의 ② 등급이 «%s»입니다(«r» 기대)" % syn.get("knownG")))
            fn = (syn.get("fullNote") or [""])[0]
            if "전액 배당 예상" not in fn or "인수 0원" not in fn:
                out.append(("조세 합성", "조세가 보증금보다 클 때 «전액 배당 예상 — 인수 0원» 줄이 없습니다(«%s»)" % fn[:120]))
            if syn.get("noneN") or syn.get("noDaeN") or syn.get("noFixN") or syn.get("lateN"):
                out.append(("조세 합성", "4대 조건 미충족인데 경고가 보입니다(세금 없음 %s · 대항력 없음 %s · 확정일자 없음 %s · 종기일 뒤 %s)" % (
                    syn.get("noneN"), syn.get("noDaeN"), syn.get("noFixN"), syn.get("lateN"))))
            if syn.get("noneG") != "r":
                out.append(("조세 합성", "세금 없는 4대 조건 충족 사건의 ② 등급이 «%s»입니다(«r» 기대)" % syn.get("noneG")))
            _note(ctx, "조세 합성: 미확인 — «%s»·② v · 확인 — «%s»·② r · 전액 배당 — «%s»" % (TAXMSG[:20], kn[:48], fn[:40]))
        # 변이 시험
        mt = pg.evaluate(_R3P_RT_MUT_JS)
        if mt.get("err"):
            out.append(("변이 시험", "돌리지 못했습니다: %s" % mt.get("err")))
        else:
            base_why = "임차권등기 — " + REASON
            if not (mt.get("base") == base_why and mt.get("mut") == "임차권등기 — 시험 사유 문구" and mt.get("rest") == base_why):
                out.append(("변이 시험", "말소사유문구를 바꾸면 ③1) 사유가 따라 바뀌지 않았습니다: %s → %s → %s" % (mt.get("base"), mt.get("mut"), mt.get("rest"))))
            if not (mt.get("pickBase") == "대지권" and mt.get("pickMut") == "기타" and mt.get("pickRest") == "대지권"):
                out.append(("변이 시험", "대지권선택을 바꾸면 ③2) 체크가 따라 바뀌지 않았습니다: %s → %s → %s" % (mt.get("pickBase"), mt.get("pickMut"), mt.get("pickRest"))))
            if not (mt.get("taxMut") == "시험 세금 문구" and mt.get("taxRest") == TAXMSG):
                out.append(("변이 시험", "확인필요문구를 바꾸면 ② 조세 경고가 따라 바뀌지 않았습니다: «%s» → «%s»" % (mt.get("taxMut"), mt.get("taxRest"))))
            _note(ctx, "변이 시험: 말소사유문구·대지권선택·확인필요문구 교체 시 화면 즉시 반영·복원 확인")
        if errs:
            out.append(("콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:100])))
    except Exception as e:
        out.append(("임차권등기말소·조세", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        if pg is not None:
            try:
                pg.close()
            except Exception:
                pass
    return out


# ── 2026-12-22 낙찰 [3페이지+명세서] 단추 · 3페이지 [사건번호 복사 + 메모장] 단추 · 낙찰 데이터 브리지 ──
def dm_bid3pBtn261222(ctx):
    """낙찰 [3페이지+명세서] 단추(2026-12-22) — 2026-12-22 낙찰 건부터 전건(오늘 232건)·URL 복사 칸(usg) 아래·옆 · 화면 전용(인쇄면 0·print 숨김) · 지난 날짜 0 · 클릭 1번에 3페이지(해시 낙찰 데이터)·지지옥션 매각물건명세서 2창 · «항상 허용» 안내."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok in ("v54-bid3p-btn", "v54Btn", "3페이지+명세서", "항상 허용", "suwobin2-sys.github.io/pv-9k4m2x/index.html", "#bid=", "detail/km/viewer?tab="):
        if tok not in raw:
            out.append(("파일", "«%s»가 파일에 없습니다" % tok))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("단추", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        # 2026-12-24 조상길 님 승인 — 이 검사(낙찰 [3페이지+명세서] 단추)의 고정 대기만 750ms→1500ms로 되돌림
        #   (6ea1f5a «고정 대기 단축» 전 값). 화면이 목록을 20줄+160줄씩 나눠 그려서 750ms에는 앞 340줄까지만 그려진다.
        pg.wait_for_timeout(1500)
        info = pg.evaluate("""() => {
          const btns = Array.from(document.querySelectorAll('tbody .rb.p3'));
          const keys = new Set(btns.map(b => b.getAttribute('data-key')));
          const missing = [], extra = [];
          (typeof ORDER !== 'undefined' ? ORDER : []).forEach(it => {
            const want = String(it.sellDate || '') >= '2026-12-22';
            const has = keys.has(it.key);
            if (want && !has) missing.push(it.key);
            if (!want && has) extra.push(it.key);
          });
          const badLoc = btns.filter(b => !(b.parentElement && b.parentElement.classList.contains('usg') && b.closest('td') && b.closest('td').classList.contains('moneycell'))).length;
          const afterCopy = btns.filter(b => { const p = b.previousElementSibling; return !(p && p.classList.contains('u')); }).length;
          const b0 = btns[0];
          return { n: btns.length,
                   today: (typeof ORDER !== 'undefined' ? ORDER.filter(it => String(it.sellDate || '') >= '2026-12-22').length : -1),
                   missing: missing.slice(0, 4), missingN: missing.length, extra: extra.slice(0, 4), extraN: extra.length,
                   badLoc, afterCopy,
                   text: b0 ? (b0.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                   title: b0 ? (b0.getAttribute('title') || '') : '',
                   tip: b0 ? (b0.getAttribute('data-tip') || '') : '',
                   printAreaN: document.querySelectorAll('#printArea .rb.p3').length };
        }""")
        if info["n"] != info["today"] or info["missingN"] or info["extraN"]:
            out.append(("단추 수", "2026-12-22 낙찰 %d건 중 단추 %d개 (빠짐 %d·지난 날짜 %d): %s"
                        % (info["today"], info["n"], info["missingN"], info["extraN"], (info["missing"] + info["extra"])[:4])))
        if info["badLoc"] or info["afterCopy"]:
            out.append(("자리", "URL 복사 칸(usg) 안·URL 복사 단추 바로 뒤가 아닌 단추 %d개·%d개" % (info["badLoc"], info["afterCopy"])))
        if "3페이지+명세서" not in info["text"]:
            out.append(("이름", "단추 글씨가 «%s»입니다" % info["text"][:40]))
        if "항상 허용" not in ((info["title"] or "") + (info["tip"] or "")):
            out.append(("안내", "«항상 허용» 안내가 말풍선·title에 없습니다"))
        if info["printAreaN"]:
            out.append(("인쇄면", "인쇄면(#printArea)에 단추가 %d개 들어 있습니다" % info["printAreaN"]))
        try:
            pg.emulate_media(media="print")
            pg.wait_for_timeout(50)
            hid = pg.evaluate("""() => { const b = document.querySelector('tbody .rb.p3'); return b ? getComputedStyle(b).display : 'none'; }""")
            pg.emulate_media(media="screen")
            if hid != "none":
                out.append(("인쇄면", "인쇄(print) 화면에서 단추가 숨지 않습니다(display %s)" % hid))
        except Exception as e:
            out.append(("인쇄면", "인쇄 화면 시험 실패: %s" % str(e)[:100]))
        got = pg.evaluate("""() => {
          window.__v54opens = [];
          window.open = function (u, n) { window.__v54opens.push([String(u), String(n)]); return null; };
          const b = document.querySelector('tbody .rb.p3');
          if (!b) return { err: 'no button' };
          const key = b.getAttribute('data-key');
          b.click();
          return { opens: window.__v54opens, key: key, idcode: (typeof byKey === 'function' && byKey(key)) ? (byKey(key).idcode || '') : '' };
        }""")
        ops = got.get("opens") or []
        if len(ops) != 2:
            out.append(("클릭", "단추를 눌렀을 때 창이 %d개 열립니다(2개 기대)" % len(ops)))
        else:
            u1, n1 = ops[0]
            u2, n2 = ops[1]
            if not u1.startswith("https://suwobin2-sys.github.io/pv-9k4m2x/index.html#bid="):
                out.append(("클릭", "3페이지 주소가 다릅니다: %s" % u1[:90]))
            if not u2.startswith("https://www.ggi.co.kr/detail/km/viewer?") or ("idcode=" + str(got.get("idcode") or "@@")) not in u2:
                out.append(("클릭", "지지옥션 매각물건명세서 주소가 다릅니다: %s" % u2[:110]))
            if n1 != "pv3p_case" or n2 != "ggi_viewer":
                out.append(("클릭", "창 이름이 «%s»·«%s»입니다" % (n1, n2)))
            try:
                import base64 as _b64
                frag = u1.split("#bid=")[1]
                pad = frag + "=" * (-len(frag) % 4)
                obj = json.loads(_b64.urlsafe_b64decode(pad.replace("-", "+").replace("_", "/")).decode("utf-8"))
                if not obj.get("case") or obj.get("key") != got.get("key"):
                    out.append(("클릭", "해시에 담긴 낙찰 데이터가 이 건과 다릅니다(key %s)" % obj.get("key")))
            except Exception as e:
                out.append(("클릭", "해시의 낙찰 데이터를 읽지 못했습니다: %s" % str(e)[:90]))
        if errs:
            out.append(("콘솔", "콘솔 오류 %d건: %s" % (len(errs), " / ".join(errs[:2])[:160])))
        _note(ctx, "낙찰 [3페이지+명세서] 단추: 2026-12-22 %d건 전건 · URL 복사 칸(usg) 바로 아래 · 인쇄면 0 · print 숨김 · 클릭 1번에 2창(3페이지 해시 + 지지옥션 viewer) · 콘솔 오류 0" % info["n"])
    except Exception as e:
        out.append(("검사", "검사를 마치지 못했습니다: %s" % str(e)[:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


_V54_SYNTH_BID = {
    "key": "2025-10570-1", "case": "2025 타경 10570", "court": "경주4계", "courtBubCd": "000312", "courtName": "경주지원",
    "br": 1, "first": 290000000, "bid": 12129000,
    "addr": "경북 경주시 현곡면 하구리 1285 테스트아파트 110동 4층 403호", "road": "경북 경주시 현곡면 용담로 548",
    "zip": "38048", "parties": "홍길동", "occ": "", "survey": "본건 현장 방문하였으나 점유자를 만나지 못함",
    "usage": "아파트", "usageRaw": "아파트", "choi": "2025. 06. 18", "choiAmt": 320000000, "choiAmtKind": "청구금액",
    "choiKind": "강제", "gaesi": "2025. 06. 18", "sellDate": "2026-12-22", "code": "12001-22232",
    "idcode": "A140433D413E3D40423D3E3E3F41463D3E3E3C6", "totDep": 320000000, "totRent": 0,
    "ten": [{"name": "김임차", "move": "2022. 05. 20", "dep": "320,000,000", "rent": "", "fix": "2022. 04. 19",
             "div": "", "usage": "주거", "daeHang": "有", "insu": "일부인수", "law": "주택", "cap": 75000000,
             "amt": 25000000, "resist": "대항력있음", "suspTxt": ["배당요구 없음"], "star": False, "sameName": False}],
}


def _v54_bid_hash(item):
    import base64 as _b64
    s = json.dumps(item, ensure_ascii=False, separators=(",", ":"))
    return _b64.urlsafe_b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def search_3pMemoBtn261222(ctx):
    """3페이지 상단 [사건번호 복사 + 메모장] 단추(2026-12-22) · 낙찰 데이터(#bid=…) 브리지 — 단추 1개가 사건번호(법원 + 연도타경 + 원문 (N))를 복사하고 구글 메모장을 pickle_memo 고정 창으로 열기 · 토스트 · 낙찰 데이터로 3페이지 자동 열기(기존 41건 무변경)."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok in ("v54-memobar-bridge", "사건번호 복사 + 메모장", "pickle_memo",
                "docs.google.com/spreadsheets/d/1z7Ge9aqD1otz-SxxJiqPAvGedm2gN9JObrNEc8vNAUE/edit",
                "사건번호 복사 완료 — 구글 메모장에 Ctrl+V 하세요", "#bid=", "v54-memobar"):
        if tok not in raw:
            out.append(("파일", "«%s»가 파일에 없습니다" % tok))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("단추", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    abs_p = os.path.abspath(path)
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(180)
        base = pg.evaluate("""() => ({ n: (typeof CASES !== 'undefined') ? CASES.length : -1,
            bar: !!document.getElementById('v54-memobar'),
            bidCases: (typeof CASES !== 'undefined') ? CASES.filter(c => c.__bid3p).length : -1 })""")
        if base.get("n") != 41:
            out.append(("기존 41건", "해시 없는 첫 화면의 CASES가 %s건입니다(41건 기대)" % base.get("n")))
        if base.get("bar"):
            out.append(("첫 화면", "검색 화면인데 상단 단추(#v54-memobar)가 보입니다"))
        if base.get("bidCases") not in (0, -1):
            out.append(("첫 화면", "해시 없이 낙찰 브리지 사건이 섞여 있습니다(%s건)" % base.get("bidCases")))
        pg.evaluate("""() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }""")
        pg.wait_for_timeout(60)
        for cid, want in (("2025타경5339", "서울북부지방법원 2025타경5339"),
                          ("2025타경5912(1)", "부산지방법원 동부지원 2025타경5912(1)")):
            opened = pg.evaluate("""(cid) => {
              try {
                document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
                var c = CASES.find(function (x) { return x.id === cid; });
                if (!c) return 'case_not_found';
                state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
                return 'ok';
              } catch (e) { return 'err:' + String(e).slice(0, 120); }
            }""", cid)
            if opened != "ok":
                out.append((cid, "사건을 열지 못했습니다(%s)" % opened))
                continue
            pg.wait_for_timeout(250)
            r = pg.evaluate("""() => {
              const root = document.getElementById('v16-root');
              const bar = document.getElementById('v54-memobar');
              const btn = document.getElementById('v54-memo-btn');
              return { root: !!root, bar: !!bar, first: !!(root && bar && root.firstChild === bar),
                       inRoot: !!(bar && root && root.contains(bar)),
                       btn: btn ? (btn.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                       caseNo: (document.getElementById('v54-memo-case') || {}).textContent || '',
                       badge: !!document.getElementById('v54-bidbadge'),
                       printArea: !!bar ? (getComputedStyle(bar).display) : 'none' };
            }""")
            if not (r.get("root") and r.get("bar") and r.get("inRoot") and r.get("first")):
                out.append((cid, "3페이지 상단에 [사건번호 복사 + 메모장] 단추가 없습니다(%s)" % r))
                continue
            if "사건번호 복사" not in r.get("btn", "") or "메모장" not in r.get("btn", ""):
                out.append((cid, "단추 글씨가 «%s»입니다" % r.get("btn")))
            if r.get("caseNo") != want:
                out.append((cid, "단추 옆 사건번호가 «%s»입니다(«%s» 기대)" % (r.get("caseNo"), want)))
            if r.get("badge"):
                out.append((cid, "41건 사건인데 «낙찰 데이터 기준» 딱지가 붙습니다"))
            clk = pg.evaluate("""() => {
              window.__v54opens = []; window.__v54copied = '';
              window.open = function (u, n) { window.__v54opens.push([String(u), String(n)]); return null; };
              try { Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: function (t) { window.__v54copied = String(t); return Promise.resolve(); } } }); }
              catch (e) { try { navigator.clipboard.writeText = function (t) { window.__v54copied = String(t); return Promise.resolve(); }; } catch (e2) { } }
              const b = document.getElementById('v54-memo-btn');
              if (!b) return { err: 'no button' };
              b.click();
              return { ok: true };
            }""")
            if clk.get("err"):
                out.append((cid, "단추를 누르지 못했습니다"))
                continue
            pg.wait_for_timeout(90)
            after = pg.evaluate("""() => ({ copied: window.__v54copied, opens: window.__v54opens,
                toast: (document.getElementById('v5-toast') || {}).textContent || '',
                toastShow: (document.getElementById('v5-toast') || {}).style ? document.getElementById('v5-toast').style.display : '' })""")
            if after.get("copied") != want:
                out.append((cid, "복사된 사건번호가 «%s»입니다(«%s» 기대)" % (after.get("copied"), want)))
            ops = after.get("opens") or []
            if len(ops) != 1 or ops[0][0] != "https://docs.google.com/spreadsheets/d/1z7Ge9aqD1otz-SxxJiqPAvGedm2gN9JObrNEc8vNAUE/edit" or ops[0][1] != "pickle_memo":
                out.append((cid, "구글 메모장 창 호출이 «%s»입니다(«…/edit» · 창 이름 pickle_memo 1개 기대)" % (ops[:2],)))
            if after.get("toast") != "사건번호 복사 완료 — 구글 메모장에 Ctrl+V 하세요":
                out.append((cid, "토스트가 «%s»입니다" % after.get("toast")[:60]))
            if cid == "2025타경5339":
                try:
                    pg.emulate_media(media="print")
                    pg.wait_for_timeout(50)
                    d = pg.evaluate("""() => { const b = document.getElementById('v54-memobar'); return b ? getComputedStyle(b).display : 'none'; }""")
                    pg.emulate_media(media="screen")
                    if d != "none":
                        out.append((cid, "인쇄(print) 화면에서 상단 단추가 숨지 않습니다(%s)" % d))
                except Exception as e:
                    out.append((cid, "인쇄 화면 시험 실패: %s" % str(e)[:80]))
        if errs:
            out.append(("콘솔", "41건 화면 콘솔 오류 %d건: %s" % (len(errs), " / ".join(errs[:2])[:160])))
        pg.close()
        pg = None

        # ---- 낙찰 데이터 브리지: #bid=… 로 새 낙찰 건 3페이지 자동 열기 ----
        hash_url = "file://" + abs_p + "#bid=" + _v54_bid_hash(_V54_SYNTH_BID)
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs2 = []
        pg.on("console", lambda m, e=errs2: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs2: e.append("pageerror: " + str(ex)))
        pg.goto(hash_url, wait_until="load")
        pg.wait_for_timeout(400)
        b = pg.evaluate("""() => {
          const g = (id) => { const e = document.getElementById('v16-item-' + id); return e ? e.getAttribute('data-g') : null; };
          const root = document.getElementById('v16-root');
          const pin = (document.getElementById('v16-tbl-pin') || {}).innerText || '';
          const hdr = (document.querySelector('#v16-root .v16-hdr') || {}).innerText || '';
          const bar = document.getElementById('v54-memobar');
          return { n: (typeof CASES !== 'undefined') ? CASES.length : -1,
                   bidN: (typeof CASES !== 'undefined') ? CASES.filter(c => c.__bid3p).length : -1,
                   root: !!root, hdr: hdr.replace(/\\s+/g, ' ').trim(),
                   caseNo: (document.getElementById('v54-memo-case') || {}).textContent || '',
                   badge: (document.getElementById('v54-bidbadge') || {}).textContent || '',
                   first: !!(root && bar && root.firstChild === bar),
                   grades: { q1: g('q1'), ten: g('ten'), q3: g('q3'), occ: g('occ') },
                   pin: pin.replace(/\\s+/g, ' '),
                   zero: /(^|[^0-9,])0원/.test(pin) };
        }""")
        if b.get("n") != 42 or b.get("bidN") != 1:
            out.append(("브리지", "낙찰 데이터로 연 화면의 CASES가 %s건(낙찰 사건 %s건)입니다(41+1 기대)" % (b.get("n"), b.get("bidN"))))
        if not b.get("root"):
            out.append(("브리지", "낙찰 데이터로 3페이지가 열리지 않았습니다"))
        else:
            if "2025타경10570(1)" not in b.get("hdr", "") or "대구지방법원 경주지원" not in b.get("hdr", "") or "4계" not in b.get("hdr", ""):
                out.append(("브리지", "머리줄이 «%s»입니다(«2025타경10570(1) · 대구지방법원 경주지원 경매 4계» 기대)" % b.get("hdr")[:80]))
            if b.get("caseNo") != "대구지방법원 경주지원 2025타경10570(1)":
                out.append(("브리지", "복사될 사건번호가 «%s»입니다" % b.get("caseNo")))
            if b.get("badge") != "낙찰 데이터 기준":
                out.append(("브리지", "«낙찰 데이터 기준» 딱지가 없습니다(«%s»)" % b.get("badge")))
            gr = b.get("grades") or {}
            if gr.get("ten") != "v":
                out.append(("브리지", "② 등급이 «%s»입니다(대항력 있음·배당요구 없음 → v 기대)" % gr.get("ten")))
            if gr.get("occ") != "r":
                out.append(("브리지", "④ 등급이 «%s»입니다(대항력 있는 임차인 → r 기대)" % gr.get("occ")))
            if "290,000,000원" not in b.get("pin", "") or "12,129,000원" not in b.get("pin", ""):
                out.append(("브리지", "기본정보에 최초매각가·낙찰가가 없습니다"))
            if b.get("zero"):
                out.append(("브리지", "기본정보에 «0원»이 남아 있습니다"))
            if not b.get("first"):
                out.append(("브리지", "낙찰 데이터 화면에서도 상단 단추가 맨 위가 아닙니다"))
        # 해시가 바뀌면 그 사건으로 갈아탄다
        second = dict(_V54_SYNTH_BID)
        second = {k: v for k, v in second.items()}
        second["key"] = "2025-10570-2"; second["case"] = "2025 타경 10570"; second["br"] = 1
        second["ten"] = []
        try:
            pg.evaluate("""(u) => { location.hash = '#bid=' + u; }""", _v54_bid_hash(second))
            pg.wait_for_timeout(250)
            h2 = pg.evaluate("""() => ({ n: CASES.length, hdr: (document.querySelector('#v16-root .v16-hdr') || {}).innerText } )""")
            if "2025타경10570(2)" not in (h2.get("hdr") or ""):
                out.append(("브리지", "해시를 바꿔도 3페이지가 새 사건으로 바뀌지 않습니다(«%s»)" % (h2.get("hdr") or "").replace("\\n", " ")[:60]))
            if h2.get("n") != 43:
                out.append(("브리지", "해시를 바꾼 뒤 CASES가 %s건입니다(42+1 기대)" % h2.get("n")))
        except Exception as e:
            out.append(("브리지", "해시 변경 시험 실패: %s" % str(e)[:90]))
        if errs2:
            out.append(("콘솔", "낙찰 데이터 화면 콘솔 오류 %d건: %s" % (len(errs2), " / ".join(errs2[:2])[:160])))
        _note(ctx, "3페이지 상단 [사건번호 복사 + 메모장]: 단추 1개·사건번호(법원+연도타경+(N)) 복사·구글 메모장 pickle_memo 고정 창·토스트 · 낙찰 데이터(#bid=…) 브리지 자동 3페이지(2025타경10570(1) → ② v·④ r) · 기존 41건 무변경 · 콘솔 오류 0")
    except Exception as e:
        out.append(("검사", "검사를 마치지 못했습니다: %s" % str(e)[:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


# ── 2026-12-23 1차 5건 수정 회귀 검사 (시트1 367·370·374·376·378행) ──────────────
_FIX4_SYNTH_BID = {
    "key": "2026-99887-1", "case": "2026 타경 99887", "court": "서부8계", "courtBubCd": "000215",
    "courtName": "서울서부지방법원", "br": 0, "first": 1943384800, "bid": 1210000000,
    "addr": "서울 은평구 구산동 191-4", "road": "서울 은평구 갈현로11길 26-4", "zip": "03428",
    "parties": "블루그라운드", "occ": "", "survey": "현황조사",
    "usage": "주택", "usageRaw": "근린주택", "choi": "2022. 01. 01", "choiAmt": 825600000,
    "choiAmtKind": "설정금액", "choiKind": "근저당", "gaesi": "2025. 03. 06", "sellDate": "2026-12-22",
    "code": "12076-22232", "idcode": "A13F413D3F3E3D40423D3E42403D3F433E3E3C6",
    "totDep": 500000000, "totRent": 0,
    "ten": [
        {"name": "가후순위", "move": "2023. 01. 01", "dep": "200,000,000", "rent": "", "fix": "", "div": "",
         "usage": "주거", "daeHang": "", "insu": "", "law": "주택", "cap": 110000000, "amt": 37000000,
         "resist": "대항력없음", "suspTxt": [], "star": False, "sameName": False},
        {"name": "나대항", "move": "2023. 03. 03", "dep": "50,000,000", "rent": "", "fix": "", "div": "",
         "usage": "주거", "daeHang": "有", "insu": "", "law": "주택", "cap": 110000000, "amt": 37000000,
         "resist": "대항력있음", "suspTxt": [], "star": False, "sameName": False},
        {"name": "다보증금", "move": "2023. 02. 02", "dep": "200,000,000", "rent": "", "fix": "", "div": "",
         "usage": "주거", "daeHang": "", "insu": "", "law": "주택", "cap": 110000000, "amt": 37000000,
         "resist": "대항력없음", "suspTxt": [], "star": False, "sameName": False},
        {"name": "라대항", "move": "2024. 04. 04", "dep": "50,000,000", "rent": "", "fix": "", "div": "",
         "usage": "주거", "daeHang": "有", "insu": "", "law": "주택", "cap": 110000000, "amt": 37000000,
         "resist": "대항력있음", "suspTxt": [], "star": False, "sameName": False},
    ],
}

_FIX4_OPEN_JS = """(cid) => {
    try {
        if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b');
        var c = CASES.find(function (x) { return x.id === cid; });
        if (!c) return 'case_not_found';
        state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
        document.querySelectorAll('.modal-bg').forEach(function (m) { m.style.display = 'none'; });
        return 'ok';
    } catch (e) { return 'err:' + String(e).slice(0, 140); }
}"""


def search_3pFix4_261223(ctx):
    """3페이지 1차 4건(시트1 367·370·374·376행) 회귀 검사.
    ① 다수 임차인 정렬(대항력 우선 → 보증금 내림차순, 같으면 원래 순서) + 대항력 있는 임차인 전입일 빨간색
    ② 별도 임차인 팝업 일련번호 1..N + 맨 아래 왼쪽 «인쇄 PDF» 버튼(팝업만 인쇄)
    ③ 매각물건명세서 «비고» 본문을 Ⅱ. 항목별 한눈 요약 위 [주의사항] 박스에 표시(비고 없는 사건은 안 나옴)
    ④ 4페이지 입찰보증금 «특별매각조건 20%» 를 «재매각»으로 쓰지 않고, 10% 초과는 빨간색 강조."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (
        ("return A[1] - B[1];", "임차인 안정 정렬"),
        ("!!(fr && mv2.n < fr.n);", "빨간 기준 ① — 건물 최선순위설정일보다 엄격히 빠른 전입일만(같은 날 검정)"),
        ("!!(fr && mv.n < fr.n)", "빨간 기준 ① — 출처별 줄 전입일"),
        ("'<span class=\"seq\">'", "팝업 일련번호"),
        ("v17-tenpdf", "팝업 «인쇄 PDF» 단추"),
        ("v17-tenprint", "팝업만 인쇄 @media print"),
        ("function noteBigo16(c)", "매각물건명세서 비고 추출"),
        ("v16-warn-bigo", "주의사항 비고 상자"),
        ("매각물건명세서 비고", "비고 라벨"),
        ("rp-depwarn", "4페이지 입찰보증금 빨간 강조"),
    ):
        if tok not in raw:
            out.append(("파일", "«%s»가 파일에 없습니다" % nm))
    if "|| isDae(t);" in raw:
        out.append(("파일", "옛 «대항력 있으면 전입일 빨강(|| isDae(t))» 규칙이 남아 있습니다 — 2026-12-29 B안 v4 빨간 기준 3가지에 없습니다"))
    if "dep.pct === '10%' ? '최저매각가의 10%' : '최저매각가의 20% · 재매각'" in raw:
        out.append(("파일", "4페이지 입찰보증금 «20% · 재매각» 고정 표기가 남아 있습니다"))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("검사", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    abs_p = os.path.abspath(path)
    pg = None
    try:
        # ---------- ① ② (낙찰 데이터 #bid= 합성 사건: 임차인 4명) ----------
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto("file://" + abs_p + "#bid=" + _v54_bid_hash(_FIX4_SYNTH_BID), wait_until="load")
        pg.wait_for_timeout(450)
        r1 = pg.evaluate("""() => {
          const rows = Array.from(document.querySelectorAll('#v16-root table.v16-ten tbody tr.data'));
          const out = rows.map(tr => {
            const nm = tr.querySelector('td.who .nm');
            const mv = tr.querySelector('td.dt .mv');
            return { name: nm ? nm.innerText : '', seq: !!tr.querySelector('.seq'),
                     mv: mv ? mv.textContent : '', red: mv ? mv.classList.contains('red') : false,
                     col: mv ? getComputedStyle(mv).color : '' };
          });
          const etc = document.querySelector('#v16-root table.v16-ten tr.etc td.who');
          return { rows: out, etc: etc ? etc.innerText : '', hdr: (document.querySelector('#v16-root .v16-hdr') || {}).innerText || '',
                   tags: Array.from(document.querySelectorAll('#v16-root table.v16-ten tbody td .ms.tg')).map(e => e.textContent),
                   badge: !!document.querySelector('#v16-root table.v16-ten td.who .src') };
        }""")
        names = [x["name"] for x in (r1.get("rows") or [])]
        if "2026타경99887" not in r1.get("hdr", ""):
            out.append(("① 정렬", "합성 낙찰 사건이 3페이지에 열리지 않았습니다(«%s»)" % r1.get("hdr", "")[:50]))
        else:
            # 대항력(나대항·라대항) 먼저 → 보증금 내림차순 → 같으면 원래 순서
            exp = ["나대항", "라대항", "가후순위"]
            if names != exp:
                out.append(("① 정렬", "다수 임차인 순서가 %s입니다(대항력 우선→보증금 내림차순→같으면 원래 순서: %s 기대 — 기타 «%s»)" % (names, exp, r1.get("etc"))))
            for x in (r1.get("rows") or []):
                # 2026-12-29 B안 v4: 빨간 기준 ①은 건물 최선순위설정일보다 «엄격히 빠른» 전입일만.
                # 이 합성 사건은 최선순위설정일 2022.01.01보다 전입일(2023·2024)이 모두 뒤라 전부 검정이어야 한다.
                if x["red"]:
                    out.append(("① 빨간 전입일", "«%s» 전입일(%s)이 빨간색입니다 — 최선순위설정일(2022.01.01)보다 뒤라 B안 v4 기준 ①이면 검정이어야 합니다(cls red %s · 색 %s)" % (x["name"], x["mv"], x["red"], x["col"])))
                if x["seq"]:
                    out.append(("② 일련번호", "본문 ② 표에 일련번호(.seq)가 붙었습니다 — 별도 팝업에만 붙어야 합니다"))
            if r1.get("badge"):
                out.append(("출처 딱지 삭제", "이름 칸에 옛 중복 출처 딱지(.src)가 남아 있습니다(2026-12-29 B안 v4 삭제)"))
            if "(현황조사)" not in (r1.get("tags") or []):
                out.append(("값 옆 출처 꼬리표", "값 옆 출처 꼬리표에 «(현황조사)»가 없습니다: %s" % ((r1.get("tags") or [])[:6],)))
            if r1.get("etc") != "기타 1명":
                out.append(("① 정렬", "4명 사건의 «기타» 줄이 «%s»입니다(«기타 1명» 기대)" % r1.get("etc")))
            _nt = pg.evaluate("() => (document.querySelector('#v16-root .v16-tennote') || {}).innerText || ''")
            if "최선순위설정일보다 빠른 전입일·사업자등록일" not in _nt or "배당요구종기일보다 늦은 배당요구신청일" not in _nt or "최선순위설정일이 2개 이상" not in _nt:
                out.append(("① 빨간 기준 각주", "빨간 날짜 각주가 B안 v4 기준 3가지 문구가 아닙니다(«%s»)" % _nt[:120]))
            if "대항력 있는 임차인의 전입일" in _nt:
                out.append(("① 빨간 기준 각주", "옛 «대항력 있는 임차인의 전입일도 빨간색» 문구가 남아 있습니다"))
        # 별도 팝업
        pg.evaluate("""() => { const b = document.querySelector('#v16-item-ten .v16-tenbtn button'); if (b) b.click(); }""")
        pg.wait_for_timeout(180)
        m = pg.evaluate("""() => {
          const el = document.getElementById('v17-tenmodal');
          if (!el || el.style.display === 'none') return null;
          const rows = Array.from(el.querySelectorAll('table.v16-ten tbody tr.data'));
          const box = el.querySelector('.v17-tenmodal-in').getBoundingClientRect();
          const pdf = el.querySelector('#v17-tenpdf');
          const closeB = el.querySelector('.v17-tenmodal-foot .v17-xbtn');
          const pr = pdf ? pdf.getBoundingClientRect() : null;
          const cr = closeB ? closeB.getBoundingClientRect() : null;
          const foot = el.querySelector('.v17-tenmodal-foot');
          return {
            n: rows.length,
            names: rows.map(r => { const n = r.querySelector('td.who .nm'); return n ? n.innerText.replace(/^[0-9]+/, '') : ''; }),
            seqs: rows.map(r => { const s = r.querySelector('.seq'); return s ? s.textContent : null; }),
            seqGap: rows.length ? (rows[0].querySelector('.seq') || {}).offsetParent !== null : false,
            pdf: pr ? { x: pr.x, y: pr.y, w: pr.width, h: pr.height, text: (pdf.innerText || '').trim() } : null,
            close: cr ? { x: cr.x, y: cr.y, w: cr.width, h: cr.height } : null,
            box: { x: box.x, y: box.y, w: box.width, h: box.height },
            footLast: !!(foot && foot === el.querySelector('.v17-tenmodal-in').lastElementChild),
            tblBottom: (() => { const t = el.querySelector('table.v16-ten'); if (!t) return 0; return t.getBoundingClientRect().bottom; })()
          };
        }""")
        if not m:
            out.append(("② 팝업", "4명 사건에서 «전체 임차인 보기» 팝업이 열리지 않았습니다"))
        else:
            if m["n"] != 4:
                out.append(("② 팝업", "팝업 사람 줄이 %d줄입니다(4명 기대)" % m["n"]))
            if m["seqs"] != ["1", "2", "3", "4"]:
                out.append(("② 일련번호", "팝업 일련번호가 %s입니다(1~4 기대)" % (m["seqs"],)))
            if m["names"] != ["나대항", "라대항", "가후순위", "다보증금"]:
                out.append(("② 일련번호", "팝업 순서가 %s입니다(대항력 우선 → 보증금 내림차순 → 같으면 원래 순서 기대)" % (m["names"],)))
            p = m.get("pdf")
            if not p:
                out.append(("② 인쇄 PDF", "팝업에 «인쇄 PDF» 단추(#v17-tenpdf)가 없습니다"))
            else:
                if "인쇄 PDF" not in p["text"]:
                    out.append(("② 인쇄 PDF", "단추 글씨가 «%s»입니다" % p["text"][:30]))
                center = m["box"]["x"] + m["box"]["w"] / 2
                if p["x"] + p["w"] / 2 >= center:
                    out.append(("② 인쇄 PDF", "«인쇄 PDF» 단추가 팝업 왼쪽이 아닙니다(x %.0f · 가운데 %.0f)" % (p["x"], center)))
                if m.get("close") and p["x"] >= m["close"]["x"]:
                    out.append(("② 인쇄 PDF", "«인쇄 PDF» 단추가 닫기 단추보다 오른쪽입니다"))
                if m["pdf"]["y"] < m["tblBottom"] - 4:
                    out.append(("② 인쇄 PDF", "«인쇄 PDF» 단추가 명단 표보다 위에 있습니다"))
            if not m.get("footLast"):
                out.append(("② 인쇄 PDF", "팝업 맨 아래 줄(.v17-tenmodal-foot)이 내용의 마지막이 아닙니다"))
        # 인쇄 PDF: 이 팝업만 인쇄되는지
        pr = pg.evaluate("""() => {
          window.__fix4print = 0; window.__fix4cls = '';
          window.print = function () { window.__fix4print++; window.__fix4cls = document.body.className; };
          const b = document.getElementById('v17-tenpdf');
          if (!b) return { err: 'no button' };
          b.click();
          return { printed: window.__fix4print, cls: window.__fix4cls };
        }""")
        if pr.get("err"):
            out.append(("② 인쇄 PDF", "«인쇄 PDF» 단추를 누르지 못했습니다"))
        else:
            if pr.get("printed") != 1 or "v17-tenprint" not in (pr.get("cls") or ""):
                out.append(("② 인쇄 PDF", "«인쇄 PDF»를 눌렀을 때 인쇄 준비(body.v17-tenprint)가 되지 않았습니다(printed %s · class «%s»)" % (pr.get("printed"), (pr.get("cls") or "")[:60])))
            try:
                pg.emulate_media(media="print")
                pg.wait_for_timeout(60)
                pv = pg.evaluate("""() => {
                  const el = document.getElementById('v17-tenmodal');
                  if (!el) return null;
                  const vis = (e) => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden'; };
                  const others = Array.from(document.body.children).filter(x => x !== el && vis(x)).map(x => x.id || x.tagName);
                  const box = el.querySelector('.v17-tenmodal-in').getBoundingClientRect();
                  const foot = el.querySelector('.v17-tenmodal-foot');
                  return { display: getComputedStyle(el).display, others: others.slice(0, 6), w: box.width,
                           foot: foot ? getComputedStyle(foot).display : 'none',
                           sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth };
                }""")
                pg.emulate_media(media="screen")
                if not pv:
                    out.append(("② 인쇄 PDF", "인쇄 화면에서 팝업을 찾지 못했습니다"))
                else:
                    if pv.get("display") == "none":
                        out.append(("② 인쇄 PDF", "인쇄(print) 화면에서 임차인 팝업이 숨겨집니다"))
                    if pv.get("others"):
                        out.append(("② 인쇄 PDF", "인쇄(print) 화면에 팝업 말고 다른 화면이 함께 나옵니다: %s" % pv["others"]))
                    if pv.get("foot") != "none":
                        out.append(("② 인쇄 PDF", "인쇄 화면에 «인쇄 PDF»·닫기 단추 줄이 그대로 나옵니다"))
                    if (pv.get("sw") or 0) > (pv.get("cw") or 0) + 1:
                        out.append(("② 인쇄 PDF", "인쇄 화면 가로 넘침 %spx" % ((pv.get("sw") or 0) - (pv.get("cw") or 0))))
            except Exception as e:
                out.append(("② 인쇄 PDF", "인쇄 화면 시험 실패: %s" % str(e)[:100]))
            pg.wait_for_timeout(1000)
            if "v17-tenprint" in (pg.evaluate("() => document.body.className") or ""):
                out.append(("② 인쇄 PDF", "인쇄가 끝난 뒤에도 body.v17-tenprint가 남아 있습니다"))
        if errs:
            out.append(("콘솔", "①② 화면 콘솔 오류 %d건: %s" % (len(errs), " / ".join(errs[:2])[:160])))
        pg.close()
        pg = None

        # ---------- ③ ④ (기존 41건 사건 화면 + 4페이지) ----------
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs2 = []
        pg.on("console", lambda m, e=errs2: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs2: e.append("pageerror: " + str(ex)))
        pg.goto("file://" + abs_p, wait_until="load")
        pg.wait_for_timeout(200)
        for cid, want in (("2023타경126956", ["박미라:경매신청채권자", "특별매각조건 매수신청보증금 최저매각가격의 20%"]),
                          ("2025타경102711", ["매수신청보증금은 최저매각가격의 20%", "일괄매각"]),
                          ("2025타경22180", ["일괄매각", "농지취득자격증명"])):
            ok = pg.evaluate(_FIX4_OPEN_JS, cid)
            if ok != "ok":
                out.append(("③ 비고", "%s 사건을 열지 못했습니다(%s)" % (cid, ok)))
                continue
            pg.wait_for_timeout(220)
            b = pg.evaluate("""() => {
              const el = document.getElementById('v16-warn-bigo');
              const w = document.getElementById('v16-warn');
              const s2 = document.getElementById('v16-s2');
              let before = false;
              try { before = !!(w && s2 && (w.compareDocumentPosition(s2) & Node.DOCUMENT_POSITION_FOLLOWING)); } catch (e) { }
              return { txt: el ? el.innerText : null, before: before,
                       label: el ? ((el.querySelector('.lb') || {}).innerText || '') : '',
                       lines: el ? el.querySelectorAll('.bl').length : 0 };
            }""")
            if not b.get("txt"):
                out.append(("③ 비고", "%s [주의사항] 박스에 매각물건명세서 비고가 없습니다" % cid))
                continue
            if b.get("label") != "매각물건명세서 비고":
                out.append(("③ 비고", "%s 비고 라벨이 «%s»입니다" % (cid, b.get("label"))))
            if not b.get("before"):
                out.append(("③ 비고", "%s 비고가 Ⅱ. 항목별 한눈 요약(#v16-s2) 위에 있지 않습니다" % cid))
            for w in want:
                if w not in b["txt"]:
                    out.append(("③ 비고", "%s 비고에 «%s»가 없습니다" % (cid, w)))
            for junk in ("[사건]", "[최선순위 설정]", "[등기된 부동산에 관한 권리]"):
                if junk in b["txt"]:
                    out.append(("③ 비고", "%s 비고에 원문 덩어리 «%s»가 함께 나옵니다" % (cid, junk)))
        # 비고 없는 사건: 빈 줄·라벨 없음
        ok = pg.evaluate(_FIX4_OPEN_JS, "2024타경41234")
        pg.wait_for_timeout(200)
        if ok == "ok":
            z = pg.evaluate("""() => ({ bigo: !!document.getElementById('v16-warn-bigo'),
                warn: !!document.getElementById('v16-warn'),
                warnTxt: ((document.getElementById('v16-warn') || {}).innerText || '') })""")
            if z.get("bigo"):
                out.append(("③ 비고", "비고란 없는 사건(2024타경41234)에 비고 상자가 나옵니다"))
            if "매각물건명세서 비고" in (z.get("warnTxt") or ""):
                out.append(("③ 비고", "비고란 없는 사건에 «매각물건명세서 비고» 라벨이 나옵니다"))
        # ③-2 (2026-12-27 · #117376) [주의사항] 박스 «등기된 부동산에 관한 권리 또는 가처분으로 매각으로 그 효력이 소멸되지 아니하는 것» 원문 상자 — 있는 사건만
        ok = pg.evaluate(_FIX4_OPEN_JS, "2023타경126956")
        pg.wait_for_timeout(160)
        if ok == "ok":
            rg = pg.evaluate("""() => {
              const el = document.getElementById('v16-warn-reg');
              return { has: !!el, label: el ? ((el.querySelector('.lb') || {}).innerText || '') : '',
                       txt: el ? ((el.querySelector('.bl') || {}).innerText || '') : '',
                       inWarn: !!(el && document.getElementById('v16-warn') && document.getElementById('v16-warn').contains(el)) };
            }""")
            if not rg.get("has") or not rg.get("inWarn"):
                out.append(("③ 주의사항 권리", "2023타경126956 [주의사항] 박스에 «등기된 부동산에 관한 권리» 원문 상자(#v16-warn-reg)가 없습니다"))
            else:
                if rg.get("label") != "등기된 부동산에 관한 권리 또는 가처분으로 매각으로 그 효력이 소멸되지 아니하는 것":
                    out.append(("③ 주의사항 권리", "상자 제목이 «%s»입니다" % (rg.get("label") or "")[:70]))
                if "매수인에게 대항할 수 있는 임차인이 있음(임대차보증금 135,000,000원" not in (rg.get("txt") or ""):
                    out.append(("③ 주의사항 권리", "원문(courtRightsNote)이 그대로 있지 않습니다(«%s»)" % (rg.get("txt") or "")[:70]))
        ok = pg.evaluate(_FIX4_OPEN_JS, "2024타경41234")
        pg.wait_for_timeout(160)
        if ok == "ok":
            if pg.evaluate("() => !!document.getElementById('v16-warn-reg')"):
                out.append(("③ 주의사항 권리", "등기된 부동산 권리 원문이 없는 사건(2024타경41234)에 상자가 나옵니다"))
            wtx = pg.evaluate("() => ((document.getElementById('v16-warn') || {}).innerText || '')")
            if "등기된 부동산에 관한 권리 또는 가처분으로" in wtx:
                out.append(("③ 주의사항 권리", "원문 없는 사건의 [주의사항]에 «등기된 부동산에 관한 권리 또는 가처분으로» 제목이 나옵니다"))
        # ④ 4페이지
        r4 = pg.evaluate("""() => {
          const pb = document.getElementById('p-body') || document.body;
          const mk = (c) => {
            const h = window.buildPrintFull(c);
            const d = document.createElement('div');
            d.innerHTML = h;
            pb.appendChild(d);
            const cell = d.querySelectorAll('.rp-kfig .rp-cell')[1];
            const v = cell ? cell.querySelector('.rp-v') : null;
            const dd = cell ? cell.querySelector('.d') : null;
            const out = cell ? { txt: cell.innerText.replace(/\\n/g, ' | '),
                                 vcls: v ? v.className : '', vcol: v ? getComputedStyle(v).color : '',
                                 dcol: dd ? getComputedStyle(dd).color : '' } : null;
            pb.removeChild(d);
            return out;
          };
          const g = (id) => CASES.find(x => x.id === id);
          const base = { id: '2024타경87584(1)', court: '의정부지방법원 남양주지원', addr: '경기 남양주시 조안면 삼봉리 55-14',
                         owner: '정희심', appraisal: 743560280, minPrice: 520000000, bidDate: '2026-12-22', winDate: '미정',
                         endDate: '', firstRight: '2012-05-11', tenants: [], oneLine: '' };
          const syn = (cond) => mk(Object.assign({}, base, { checks: { cond: cond } }));
          return {
            special: mk(g('2023타경126956')),
            special2: mk(g('2025타경102711')),
            normal: mk(g('2025타경22180')),
            rebid: syn('재매각 · 농취증 해당없음'),
            rebid30: syn('재매각 · 매수신청보증금 최저매각가격의 30%'),
            synSpecial: syn('특별매각조건 매수신청보증금 최저매각가격의 20%')
          };
        }""")
        def _cell(tag, got, want_txt, want_warn):
            if not got:
                out.append(("④ 4페이지", "%s 입찰보증금 칸을 읽지 못했습니다" % tag))
                return
            if want_txt not in got["txt"]:
                out.append(("④ 4페이지", "%s 입찰보증금 표시가 «%s»입니다(«%s» 포함 기대)" % (tag, got["txt"][:70], want_txt)))
            if want_warn:
                if "rp-depwarn" not in got["vcls"] or got["vcol"] != "rgb(192, 57, 43)" or got["dcol"] != "rgb(192, 57, 43)":
                    out.append(("④ 4페이지", "%s 입찰보증금 빨간 강조가 아닙니다(%s · %s · %s)" % (tag, got["vcls"], got["vcol"], got["dcol"])))
            else:
                if "rp-depwarn" in got["vcls"]:
                    out.append(("④ 4페이지", "%s(10%%) 입찰보증금에 빨간 강조가 붙었습니다" % tag))
        _cell("2023타경126956(특별매각조건 20%)", r4.get("special"), "최저매각가의 20% · 특별매각조건", True)
        _cell("2025타경102711(특별매각조건 20%)", r4.get("special2"), "최저매각가의 20% · 특별매각조건", True)
        _cell("2025타경22180(10%)", r4.get("normal"), "최저매각가의 10%", False)
        _cell("합성 재매각 20%", r4.get("rebid"), "최저매각가의 20% · 재매각", True)
        _cell("합성 재매각 30%", r4.get("rebid30"), "최저매각가의 30% · 재매각", True)
        _cell("합성 특별매각조건 20%", r4.get("synSpecial"), "최저매각가의 20% · 특별매각조건", True)
        s = r4.get("special") or {}
        if "재매각" in (s.get("txt") or ""):
            out.append(("④ 4페이지", "특별매각조건 20%% 입찰보증금에 «재매각»이 남아 있습니다(«%s»)" % s.get("txt", "")[:60]))
        if errs2:
            out.append(("콘솔", "③④ 화면 콘솔 오류 %d건: %s" % (len(errs2), " / ".join(errs2[:2])[:160])))
        if not out:
            _note(ctx, "1차 4건(367·370·374·376행): ① 대항력 우선→보증금 내림차순→같으면 원래 순서(합성 4명: 나대항·라대항·가후순위) + 대항력 임차인 전입일 빨강 rgb(210,43,30) · ② 별도 팝업 일련번호 1~4 · 맨 아래 왼쪽 «인쇄 PDF» · 팝업만 인쇄 · ③ 126956·102711·22180 비고 본문(라벨 «매각물건명세서 비고»·Ⅱ 위) · 비고 없는 사건 0 · ④ 4페이지 126956·102711 «최저매각가의 20% · 특별매각조건» 빨강(rgb(192,57,43)) · 10%는 검정 · 합성 재매각 20/30% 정확 · 콘솔 오류 0")
    except Exception as e:
        out.append(("검사", "검사를 마치지 못했습니다: %s" % str(e)[:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


def dm_bid3pTip261223(ctx):
    """낙찰 DM [3페이지+명세서] 단추 말풍선을 단추 위로 (시트1 378행).
    data-tip-pos="up" · 기본 title 툴팁 없음 · 실제 hover 시 #tip rect bottom <= 단추 rect top · 인쇄면 0 유지."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("data-tip-pos=\"up\"", "말풍선 위쪽 지정"), ("pos === 'up'", "tipShow 위쪽 계산"),
                    ("if (pos === 'up') return;", "위쪽 말풍선은 메뉴 아래로 내리지 않음")):
        if tok not in raw:
            out.append(("파일", "«%s»가 파일에 없습니다" % nm))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("말풍선", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1500, "height": 900})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_timeout(650)
        st = pg.evaluate("""() => {
          const bs = Array.from(document.querySelectorAll('.rb.p3'));
          return { n: bs.length,
                   titleN: bs.filter(b => b.hasAttribute('title')).length,
                   upN: bs.filter(b => b.getAttribute('data-tip-pos') === 'up').length,
                   printN: document.querySelectorAll('#printArea .rb.p3').length };
        }""")
        if st.get("n", 0) < 1:
            out.append(("말풍선", "«[3페이지+명세서]» 단추를 찾지 못했습니다"))
        if st.get("titleN"):
            out.append(("말풍선", "단추 %d개에 브라우저 기본 title 툴팁이 남아 있습니다(단추를 가림)" % st.get("titleN")))
        if st.get("upN") != st.get("n"):
            out.append(("말풍선", "data-tip-pos=\"up\"가 붙은 단추가 %d/%d개뿐입니다" % (st.get("upN"), st.get("n"))))
        if st.get("printN"):
            out.append(("인쇄면", "인쇄면(#printArea)에 단추가 %d개 들어 있습니다" % st.get("printN")))
        # hover 실측 — 첫 단추와 단추를 화면 맨 위(머리줄 바로 아래)까지 스크롤한 경우
        for idx, mode in ((0, "첫 단추"), (1, "둘째 단추")):
            btn = pg.locator(".rb.p3").nth(idx)
            if btn.count() == 0:
                continue
            btn.scroll_into_view_if_needed()
            pg.wait_for_timeout(100)
            btn.hover()
            pg.wait_for_timeout(150)
            r = pg.evaluate("""(idx) => {
              const b = document.querySelectorAll('.rb.p3')[idx];
              const t = document.getElementById('tip');
              const br = b.getBoundingClientRect(), tr = t.getBoundingClientRect();
              return { bs: getComputedStyle(t).display, b: { x: br.x, y: br.y, w: br.width, h: br.height },
                       t: { x: tr.x, y: tr.y, w: tr.width, h: tr.height },
                       txt: (t.innerText || '').slice(0, 40) };
            }""", idx)
            if r["bs"] == "none":
                out.append(("말풍선", "%s에 마우스를 올렸는데 말풍선이 뜨지 않습니다" % mode))
                continue
            if "3페이지" not in r["txt"]:
                out.append(("말풍선", "%s 말풍선 내용이 다릅니다(«%s»)" % (mode, r["txt"])))
            bottom = r["t"]["y"] + r["t"]["h"]
            if bottom > r["b"]["y"] + 0.5:
                out.append(("말풍선", "%s: 말풍선 아래(%0.1f)가 단추 위(%0.1f)보다 아래라 단추를 가립니다" % (mode, bottom, r["b"]["y"])))
            elif r["b"]["y"] - bottom < 8:
                out.append(("말풍선", "%s: 말풍선과 단추 사이 간격이 %.1fpx로 좁습니다(8px 이상 기대)" % (mode, r["b"]["y"] - bottom)))
        # 머리줄 바로 아래까지 스크롤한 단추
        pg.evaluate("""() => {
          const btn = document.querySelector('.rb.p3');
          if (!btn) return;
          const y0 = btn.getBoundingClientRect().top + window.scrollY;
          window.scrollTo(0, Math.max(0, y0 - 160));
        }""")
        pg.wait_for_timeout(150)
        pg.locator(".rb.p3").first.hover()
        pg.wait_for_timeout(150)
        r2 = pg.evaluate("""() => {
          const b = document.querySelector('.rb.p3');
          const t = document.getElementById('tip');
          const br = b.getBoundingClientRect(), tr = t.getBoundingClientRect();
          return { b: br.y, bottom: tr.y + tr.height, top: tr.y, disp: getComputedStyle(t).display };
        }""")
        if r2.get("disp") != "none" and r2.get("bottom", 0) > r2.get("b", 0) + 0.5:
            out.append(("말풍선", "위로 스크롤한 단추: 말풍선 아래(%.1f)가 단추 위(%.1f)보다 아래입니다(메뉴 아래로 내려감)" % (r2.get("bottom"), r2.get("b"))))
        # 인쇄면 숨김
        try:
            pg.emulate_media(media="print")
            pg.wait_for_timeout(50)
            hid = pg.evaluate("() => { const b = document.querySelector('.rb.p3'); return b ? getComputedStyle(b).display : 'none'; }")
            pg.emulate_media(media="screen")
            if hid != "none":
                out.append(("인쇄면", "인쇄(print) 화면에서 단추가 숨지 않습니다(display %s)" % hid))
        except Exception as e:
            out.append(("인쇄면", "인쇄 화면 시험 실패: %s" % str(e)[:100]))
        if errs:
            out.append(("콘솔", "콘솔 오류 %d건: %s" % (len(errs), " / ".join(errs[:2])[:160])))
        if not out:
            _note(ctx, "낙찰 DM [3페이지+명세서] 말풍선 위로: 단추 %d개 모두 data-tip-pos=\"up\" · title 툴팁 0 · hover 실측 말풍선 아래 <= 단추 위(간격 14px, 첫·둘째·머리줄 바로 아래 스크롤 모두) · 인쇄면 0·print 숨김 · 콘솔 오류 0" % st.get("n", 0))
    except Exception as e:
        out.append(("검사", "검사를 마치지 못했습니다: %s" % str(e)[:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


# ── 2026-12-23 「피클 채점기」 자동 연결 — 매각물건명세서 PDF 6항목 ↔ 3페이지 화면 1:1 대조 ──
#  사장님 #103872 «자동 연결 작업 시작해» — tools/pickle_grader.py(별도 파일, 비용 0원)를 문지기에 붙인다.
#  · 작업소(로컬): PDF 원본(tmp/court_probe_261222)·채점기(tools/pickle_grader.py)가 둘 다 있으면 무조건 실제 실행.
#    불일치 > 0 또는 미확인 > 0 또는 실행 실패 → 차단(exit 1), 사건번호·항목명을 fail 줄로 짚는다.
#  · 저장소·GitHub Actions: 채점기는 내부 작업공간에만 있어 없다 → «SKIP: 로컬 PDF 원본 없음» 안내만 남기고 안전 통과([]).
_PICKLE_GRADER_PDF_DIR = ("tmp", "court_probe_261222")
_PICKLE_GRADER_TIMEOUT = 240          # 초 — 로컬 실측 20초(Chromium 1대 + 12건). 넘기면 실행 실패로 막는다


def _pickle_grader_env(html_path):
    """피클 채점기·PDF 폴더가 둘 다 있는 뿌리를 찾는다 — 작업소(/workspace)에만 있다.

    · 작업소: tools/gate.py → 뿌리 /workspace — tools/pickle_grader.py + tmp/court_probe_261222 둘 다 있음 → 실행.
    · 저장소·GitHub Actions(pv-deploy/tools/gate.py 또는 저장소 체크아웃): 채점기가 없음 → None(SKIP).
    """
    cands = [_ROOT]
    d = os.path.dirname(os.path.abspath(html_path))
    if d not in cands:
        cands.append(d)
    for r in cands:
        grader = os.path.join(r, "tools", "pickle_grader.py")
        pdf_dir = os.path.join(r, *_PICKLE_GRADER_PDF_DIR)
        if os.path.isfile(grader) and os.path.isdir(pdf_dir):
            return r, grader, pdf_dir
    return None


def search_pickleGrader(ctx):
    """「피클 채점기」 자동 대조(2026-12-23) — 법원 매각물건명세서 전자 PDF 6항목 ↔ 3페이지 화면 1:1.

    작업소에서 PDF 원본·채점기가 있으면 subprocess 로
    `tools/pickle_grader.py --pdf-dir tmp/court_probe_261222 --html <검사 중인 파일> --json-out <임시> --rules items/피클_채점기_규칙.json`
    을 돌려 결과 JSON 을 읽는다. 판정 «불일치»·«미확인» 이 1건이라도 있거나 실행 실패(종료 코드·JSON 없음·시간 초과)
    이면 사건번호·항목명을 fail 줄로 돌려 차단한다. PDF 폴더나 채점기가 없는 환경(GitHub Actions 등)은
    «SKIP: 로컬 PDF 원본 없음» 안내만 남기고 [] 로 안전 통과한다.
    """
    out = []
    path = os.path.abspath(ctx["path"])
    envp = _pickle_grader_env(path)
    if envp is None:
        _note(ctx, "SKIP: 로컬 PDF 원본 없음 — 피클 채점기 자동 대조를 건너뜀(tools/pickle_grader.py·tmp/court_probe_261222 가 없는 환경 — GitHub Actions 등)")
        return out
    root, grader, pdf_dir = envp
    #  게이트의 크로미움을 먼저 닫아 메모리를 비운다(2026-12-23 실측: 이 작업 상자는 4GB — 크로미움 2대가 겹치면
    #  채점기 쪽 새 창이 «Target crashed»로 죽거나 멈춘다). 이 검사는 search.json 맨 끝(36번)이라 뒤에 게이트 브라우저를
    #  다시 쓰는 검사가 없다. 혹시 뒤에 브라우저 검사가 오면 _get_page 가 _PW 가 None 인 것을 보고 새로 띄운다.
    try:
        _close_eval_cache()
    except Exception:
        pass
    rules = os.path.join(root, "items", "피클_채점기_규칙.json")
    fd, out_json = tempfile.mkstemp(prefix="pickle_grader_gate_", suffix=".json")
    os.close(fd)
    try:
        cmd = [sys.executable, grader, "--pdf-dir", pdf_dir, "--html", path, "--json-out", out_json]
        if os.path.isfile(rules):
            cmd += ["--rules", rules]
        try:
            pr = subprocess.run(cmd, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, timeout=_PICKLE_GRADER_TIMEOUT)
        except subprocess.TimeoutExpired:
            out.append(("실행 실패", "피클 채점기가 %d초 안에 끝나지 않았습니다 — 대조 미완료로 막음" % _PICKLE_GRADER_TIMEOUT))
            _note(ctx, "피클 채점기 자동 대조: 실행 실패(시간 초과) → 차단 1건")
            return out
        except Exception as e:
            out.append(("실행 실패", "피클 채점기를 띄우지 못했습니다: %s" % str(e)[:140]))
            _note(ctx, "피클 채점기 자동 대조: 실행 실패 → 차단 1건")
            return out
        if pr.returncode != 0:
            tail = (pr.stderr or pr.stdout or "").strip().splitlines()[-3:]
            out.append(("실행 실패", "피클 채점기 종료 코드 %d — %s" % (pr.returncode, " / ".join(tail)[:200])))
            _note(ctx, "피클 채점기 자동 대조: 실행 실패(종료 코드 %d) → 차단 1건" % pr.returncode)
            return out
        try:
            res = json.load(open(out_json, encoding="utf-8"))
        except Exception as e:
            out.append(("실행 실패", "피클 채점기 결과 JSON을 읽지 못했습니다: %s" % str(e)[:140]))
            _note(ctx, "피클 채점기 자동 대조: 실행 실패(결과 JSON 없음) → 차단 1건")
            return out
        summ = res.get("집계") or {}
        tally = summ.get("판정_집계") or {}
        n_ok, n_bad, n_unk = int(tally.get("일치", 0)), int(tally.get("불일치", 0)), int(tally.get("미확인", 0))
        for r in (res.get("사건별_결과") or []):
            if r.get("판정") not in ("불일치", "미확인"):
                continue
            who = r.get("화면") or ("%s %s" % (r.get("court") or "", r.get("case_no") or "")).strip() or r.get("file") or "(사건번호 없음)"
            for k, v in (r.get("항목") or {}).items():
                if v.get("status") not in ("불일치", "미확인"):
                    continue
                det = [str(x) for x in (v.get("detail") or [])][:3]
                out.append((who, "피클 채점기 %s — %s: %s" % (v.get("status"), k, (" / ".join(det) if det else v.get("status")))[:400]))
        if not out and (n_bad > 0 or n_unk > 0):
            out.append(("집계", "피클 채점기 판정 — 불일치 %d · 미확인 %d" % (n_bad, n_unk)))
        if out:
            _note(ctx, "피클 채점기 자동 대조: 일치 %d · 불일치 %d · 미확인 %d (PDF %s · 화면 매칭 %s) → 차단 %d건" % (
                n_ok, n_bad, n_unk, summ.get("PDF_전체", "?"), summ.get("화면_매칭_PDF", "?"), len(out)))
            return out
        _note(ctx, "피클 채점기 자동 대조: %d/%s 일치 · 불일치 0 · 미확인 0 (PDF %s개 · 화면 매칭 %s · 자동 판독 불가 %s · 화면 미등록 %s)" % (
            n_ok, summ.get("화면_매칭_PDF", n_ok), summ.get("PDF_전체", "?"), summ.get("화면_매칭_PDF", "?"),
            summ.get("자동_판독_불가", "?"), summ.get("화면_미등록_PDF", "?")))
        return out
    finally:
        try:
            os.unlink(out_json)
        except Exception:
            pass


# ── 2026-12-23 (시트1 393행) 3페이지 ② 점유자(임차인) 현황 표 맨 오른쪽 «임차권등기일» 열 ──
#  사장님 «작업 시작해»(2026-12-23 14:29) — 표 맨 오른쪽(배당요구신청일 다음)에 «임차권등기일» 열 하나.
#  · 임차권등기 있는 임차인 행에 등기일을, 없으면 «-». 날짜는 오직 사건 원문 글(checks.reg·cond·rawNote·rawSurvey·
#    opinion·oneLine 등)에서만 읽는다(지어내지 않음 · «전입일자·확정일자»만 있는 문구는 날짜 아님).
#  · 4페이지 인쇄용([붙임] 임차인 전체 목록·본문 3번 표)도 같은 규칙으로 같은 열을 붙였다.
_TEN_REGCOL_HEAD = ["점유자(임차인)", "보증금", "월세", "전입일/사업자등록일", "확정일자", "배당요구신청일", "임차권등기일"]

#  실제 사건 — 이름(앞부분)과 맨 끝 «임차권등기일» 칸 값(원문에서 읽은 날짜 / «-»)
_TEN_REGCOL_EXPECT = [
    ("2025타경5339", [("구서연", "2024.02.14"), ("이종수", "-")], "계 2명", "-"),
    ("2025타경8582", [("김상향", "2023.09.08")], "계 1명", "-"),
    ("2025타경13083", [("중국인남미란", "2024.12.18"), ("JINSHENGEN", "-"), ("GUOZHENLIAN", "-")], "계 4명", "-"),
    ("2023타경126956", [("박미라", "2023.11.07")], "계 1명", "-"),
    ("2025타경65139", [("김영혜", "-"), ("박승수", "2025.06.04"), ("임은혜", "2025.04.25")], "계 12명", "-"),
    ("2025타경41795", [("김근우", "2026.04.02"), ("권영훈", "2026.06.16"), ("전재곤", "-")], "계 5명", "-"),
    ("2025타경12296", [("이선민", "-"), ("오희연", "-"), ("배광훈", "-")], "계 10명", "-"),
]

#  «다른 열이 한 칸씩 밀리지 않았음» 값 대조 — 앞 6칸(이름·보증금·월세·전입일·확정일자·배당요구신청일) 기대값
#  2026-12-29 (시트1 325~328행 B안 v4): (단위:천원) + 값 옆 출처 꼬리표(예: 52,680(등기/현황/권리))
_TEN_REGCOL_COLS = [
    ("2025타경5339", 0, ["52,680(등기/현황/권리)", "360(등기/현황/권리)", "2022.08.08(등기/현황/권리)", "2022.07.06(등기)", "2026.04.16(등기/현황/권리)"]),
    ("2025타경5339", 1, ["1,000(현황조사)", "440(현황조사)", "2026.02.10(현황조사)", "-", "-"]),
    ("2025타경8582", 0, ["160,000(등기/현황)", "-", "2019.08.26(등기/현황)", "2021.08.30(등기)2019.08.09(등기/현황)", "-"]),
    ("2023타경126956", 0, ["135,000(등기/권리)", "-", "2021.10.29(등기/권리)", "2021.10.06(등기/권리)", "2023.12.13(등기/권리)"]),
    ("2025타경65139", 1, ["70,000(현황조사)", "-", "2015.02.27(현황조사)", "2015.02.27(현황조사)", "2026.03.12(현황조사)"]),
    ("2025타경65139", 2, ["70,000(현황조사)", "-", "2023.02.27(현황조사)", "2023.02.27(현황조사)", "2026.02.20(현황조사)"]),
    ("2025타경41795", 0, ["150,000(현황조사)", "-", "2024.05.17(현황조사)", "2024.05.13(현황조사)", "2025.06.10(현황조사)"]),
    ("2025타경12296", 2, ["130,000(등기/현황/권리)", "-", "2023.09.18(등기/현황/권리)", "2023.07.27(등기)", "2025.04.24(등기/현황/권리)"]),
]

#  별도 팝업(«전체 임차인 보기», all=true) — 이름과 맨 끝 칸 값
_TEN_REGCOL_MODAL = [
    ("2025타경65139", {"김영혜": "-", "박승수": "2025.06.04", "임은혜": "2025.04.25", "최현철": "2025.03.20",
                       "이호찬": "2025.01.16", "안중원": "-", "이정용": "-", "안준형": "-", "이진우": "2025.08.18",
                       "김보겸": "-", "이수진": "-", "김나라": "2026.03.03"}),
    ("2025타경12296", {"이선민": "-", "오희연": "-", "배광훈": "-", "장하은": "-", "이두리": "-", "이은정": "-",
                       "박근태": "-", "ULZIISAIKHANSOLONGO": "-", "한제승": "-", "김예슬": "-"}),
    ("2025타경41795", {"전재곤": "-", "김근우": "2026.04.02", "최창규": "-", "권영훈": "2026.06.16", "송현철": "-"}),
    ("2025타경13083", {"중국인남미란": "2024.12.18", "JINSHENGEN": "-", "GUOZHENLIAN": "-", "NANXIJING": "-"}),
]

_TEN_REGCOL_READ_JS = r"""() => {
  const it = document.getElementById('v16-item-ten');
  const w = it ? it.querySelector('.v16-tenwrap') : null;
  if (!w) return {err: 'no wrap'};
  const t = w.querySelector('table.v16-ten');
  if (!t) return {err: 'no table'};
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const heads = [...t.querySelectorAll('thead th')].map(e => norm(e.textContent).replace(/\s+/g, ''));
  const rows = sel => [...t.querySelectorAll(sel)].map(tr => [...tr.children].map(td => norm(td.textContent)));
  const one = sel => { const a = rows(sel); return a.length ? a[0] : null; };
  const clips = [];
  const wr = w.getBoundingClientRect();
  [...w.querySelectorAll('*')].forEach(e => {
    if (e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1) clips.push((e.className || e.tagName) + ':' + norm(e.textContent).slice(0, 20));
    const r = e.getBoundingClientRect();
    if (r.width > 0 && (r.right > wr.right + 1.5 || r.left < wr.left - 1.5)) clips.push('out:' + (e.className || e.tagName) + ':' + norm(e.textContent).slice(0, 20));
  });
  const thR = [...t.querySelectorAll('thead th')].map(e => e.getBoundingClientRect());
  const dR = [...w.querySelectorAll('.v16-tendates .v16-dc')].map(e => e.getBoundingClientRect());
  const cx = r => (r.left + r.right) / 2;
  const pairDiff = (dR.length === 3 && thR.length === 7) ? Math.round(Math.max(...dR.map((r, i) => Math.abs(cx(r) - cx(thR[i + 3])))) * 100) / 100 : null;
  return {heads: heads, data: rows('tbody tr.data'), etc: one('tbody tr.etc'), tot: one('tbody tr.tot'),
          clips: clips.slice(0, 5), clipCount: clips.length, pairDiff: pairDiff,
          sw: document.documentElement.scrollWidth, cw: document.documentElement.clientWidth};
}"""

_TEN_REGCOL_MODAL_JS = r"""() => {
  const m = document.getElementById('v17-tenmodal');
  if (!m || getComputedStyle(m).display === 'none') return {open: false};
  const box = m.querySelector('.v17-tenmodal-in');
  const t = box.querySelector('table.v16-ten');
  if (!t) return {open: true, noTable: true};
  const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
  const heads = [...t.querySelectorAll('thead th')].map(e => norm(e.textContent).replace(/\s+/g, ''));
  const rows = [...t.querySelectorAll('tbody tr.data')].map(tr => {
    const c = [...tr.children];
    const nm = c[0].querySelector('.nm');
    return {nm: norm(nm ? nm.textContent : '').replace(/^[0-9]+/, '').trim(), reg: norm(c[c.length - 1].textContent)};
  });
  const clips = [...box.querySelectorAll('table.v16-ten *')].filter(e => e.children.length === 0 && e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1).map(e => (e.className || e.tagName) + ':' + norm(e.textContent).slice(0, 20)).slice(0, 5);
  return {open: true, heads: heads, rows: rows, clips: clips, boxSW: box.scrollWidth, boxCW: box.clientWidth};
}"""

_TEN_REGCOL_SYNTH_JS = r"""() => {
  const out = {};
  const base = () => JSON.parse(JSON.stringify(CASES.find(x => x.id === '2025타경1422' && x.court === '인천지방법원')));
  const mk = (id, patch) => {
    const c = base();
    c.id = id; c.uid = '테스트법원|' + id; c.court = '테스트법원'; c.v15test = false;
    Object.assign(c, patch);
    const box = document.createElement('div');
    box.innerHTML = window.v17.tenTable(c, window.v17.ten(c), false);
    const rows = [...box.querySelectorAll('tbody tr.data')].map(tr => {
      const c2 = [...tr.children];
      return {nm: (c2[0].querySelector('.who .nm') || {}).textContent || '', reg: (c2[c2.length - 1].textContent || '').trim(), cells: c2.length};
    });
    return rows;
  };
  // ① 2025타경103290 매각물건명세서 문구 그대로 — «임차권등기(임대차보증금 180,000,000원, 전입일자 2022.11.11. 확정일자 2022.10.04.)»
  //    괄호 안 전입일자·확정일자를 임차권등기일로 잘못 읽으면 안 된다 → 모두 «-»
  out.noDate = mk('T-REG-NODATE', {
    checks: { reg: '등기된 부동산에 관한 권리란: 매수인에게 대항할 수 있는 을구 11번 임차권등기(임대차보증금 180,000,000원, 전입일자 2022.11.11. 확정일자 2022.10.04.)가 있으므로 배당에서 전액 변제되지 아니하면 잔액은 매수인에게 인수될 수 있음.' },
    tenants: [{ name: '이승민', dep: '180000000', rent: '', move: '2022-11-11', fix: '2022-10-04', div: '2025-07-29', judge: '대항력 있음' },
              { name: '이상숙', dep: '', rent: '', move: '2025-07-10', fix: '', div: '', judge: '대항력 없음' }]
  });
  // ② 임차인 두 명이 각자 자기 임차권등기일을 가진 문장 → 그 사람 행에만
  out.two = mk('T-REG-TWO', {
    checks: { reg: '김가:주택임차권등기일은 2024.03.05.임. 나나:주택임차권등기일은 2023.07.08.임.' },
    tenants: [{ name: '김가', dep: '30000000', rent: '', move: '2021-01-01', fix: '2021-01-05', div: '2025-01-10', judge: '대항력 있음' },
              { name: '나나', dep: '20000000', rent: '', move: '2022-01-01', fix: '2022-01-05', div: '2025-01-10', judge: '대항력 없음' }]
  });
  // ③ «임차권 등기 없음» → 모두 «-»
  out.none = mk('T-REG-NONE', {
    checks: { reg: '등기 원자료상 임차권 등기 없음 (근저당·강제경매 기재, 상세 순위는 등기부등본 확인 필요)' },
    tenants: [{ name: '김가', dep: '30000000', rent: '', move: '2021-01-01', fix: '2021-01-05', div: '2025-01-10', judge: '대항력 있음' }]
  });
  // ④ 등기 원자료 목록(이름·금액·날짜) → 각 사람 행에
  out.list = mk('T-REG-LIST', {
    checks: { reg: '등기 원자료상 임차권 2명(김가 3,000만 원 2025.01.16 · 나나 2,000만 원 2025.03.20) 있음' },
    tenants: [{ name: '김가', dep: '30000000', rent: '', move: '2021-01-01', fix: '2021-01-05', div: '2025-01-10', judge: '대항력 있음' },
              { name: '나나', dep: '20000000', rent: '', move: '2022-01-01', fix: '2022-01-05', div: '2025-01-10', judge: '대항력 없음' }]
  });
  return out;
}"""


def search_3pLeaseRegCol261223(ctx):
    """3페이지 ② 점유자(임차인) 현황 표 맨 오른쪽 «임차권등기일» 열(2026-12-23 · 시트1 393행).

    ① ② 표 헤더 7칸(맨 끝 «임차권등기일»)·colgroup c7·CSS(열 폭·기준일 3칸 격자 7열) — 본표·팝업·4페이지([붙임] 전체 목록·본문 3번)
    ② 날짜 있는 사건(5339 구서연 2024.02.14 · 8582 김상향 2023.09.08 · 13083 중국인남미란 2024.12.18 · 126956 박미라 2023.11.07 ·
       65139 6명 · 41795 2명) 그 행에 그 날짜
    ③ 날짜 없는 사건(12296 — 임차권 2명 있으나 원문에 날짜 없음 · 103290 같은 «전입일자·확정일자»만 있는 문구 합성)은 모두 «-»
    ④ 다른 열(전입일·확정일자·배당요구신청일·보증금·월세)이 한 칸씩 밀리지 않았음(값 대조) · 겹침/잘림/가로넘침 0 · 기준일 3칸 열 중심
    ⑤ 합성 시험(날짜 문장 두 명·«임차권 등기 없음»·등기 원자료 목록) · 콘솔 오류 0.
    """
    out = []
    path = ctx["path"]
    url = "file://" + os.path.abspath(path)
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("<col class=\"c7\">", "colgroup c7"), (".v16-ten col.c7 { width: 10.50%; }", "CSS col.c7"),
                    (".v16-tendates { display: grid; grid-template-columns: 15.80% 14.00% 11.00% 16.10% 16.50% 16.10% 10.50%;", "CSS 기준일 격자 7열"),
                    ("data-ten-form=\"2026-12-29.v4\"", "확정 양식 표식 data-ten-form v4"),
                    ("function regLeaseDates16(c)", "regLeaseDates16"),
                    ("<th class=\"dt\">임차권등기일</th>", "② 표 헤더 임차권등기일"),
                    ("tenLinesCell([{ t: p.regdate || '-' }], '임차권등기일', 'dt')", "② 표 행 칸"),
                    ("<th>임차권등기일</th>", "4페이지 헤더")):
        if tok not in raw:
            out.append(("새 열", "«%s»가 파일에 없습니다" % nm))
    try:
        _get_page(path)
    except Exception as e:
        return out + [("새 열", "브라우저를 열지 못했습니다: %s" % str(e)[:120])]
    pg = None
    try:
        pg = _BROWSER.new_page(viewport={"width": 1400, "height": 1000})
        errs = []
        pg.on("console", lambda m, e=errs: e.append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda ex, e=errs: e.append("pageerror: " + str(ex)))
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(150)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        pg.wait_for_timeout(50)

        def open_ten(cid):
            ok = pg.evaluate(_TEN_OPEN_JS, cid)
            if ok != "ok":
                out.append(("새 열", "%s 사건을 열지 못했습니다(%s)" % (cid, ok)))
                return None
            pg.wait_for_timeout(80)
            ex = pg.evaluate(_TEN_EXPAND_JS)
            if ex != "ok":
                out.append(("새 열", "%s 점유자(임차인) 현황을 펼치지 못했습니다(%s)" % (cid, ex)))
                return None
            pg.wait_for_timeout(40)
            r = pg.evaluate(_TEN_REGCOL_READ_JS)
            if r.get("err"):
                out.append(("새 열", "%s 표를 읽지 못했습니다(%s)" % (cid, r.get("err"))))
                return None
            return r

        results = {}
        for cid, exp_rows, exp_tot, exp_tot_reg in _TEN_REGCOL_EXPECT:
            r = open_ten(cid)
            if r is None:
                continue
            results[cid] = r
            if r.get("heads") != _TEN_REGCOL_HEAD:
                out.append(("① 헤더", "%s 표 머리글이 %s입니다(맨 끝 «임차권등기일» 7칸 기대)" % (cid, r.get("heads"))))
            data = r.get("data") or []
            if len(data) != len(exp_rows):
                out.append(("② 날짜", "%s 본표 사람 줄이 %d줄입니다(%d줄 기대)" % (cid, len(data), len(exp_rows))))
            for i, (nm, dreg) in enumerate(exp_rows):
                if i >= len(data):
                    break
                row = data[i]
                if len(row) != 7:
                    out.append(("② 날짜", "%s %s 행의 칸이 %d칸입니다(7칸 기대)" % (cid, nm, len(row))))
                    continue
                if not row[0].startswith(nm):
                    out.append(("② 날짜", "%s %d번째 줄 이름이 «%s»입니다(«%s» 기대)" % (cid, i + 1, row[0][:24], nm)))
                if row[6] != dreg:
                    out.append(("② 날짜", "%s %s «임차권등기일» 칸이 «%s»입니다(«%s» 기대)" % (cid, nm, row[6], dreg)))
            tot = r.get("tot") or []
            if len(tot) != 7:
                out.append(("② 날짜", "%s 합계 줄이 %d칸입니다(7칸 기대)" % (cid, len(tot))))
            else:
                if not (tot[0] or "").startswith(exp_tot):
                    out.append(("② 날짜", "%s 합계 줄이 «%s»입니다(«%s» 기대)" % (cid, tot[0][:20], exp_tot)))
                if tot[6] != exp_tot_reg:
                    out.append(("② 날짜", "%s 합계 줄 «임차권등기일» 칸이 «%s»입니다(«%s» 기대)" % (cid, tot[6], exp_tot_reg)))
            if r.get("clipCount"):
                out.append(("겹침·잘림", "%s 표 칸 잘림·넘침 %d건 — %s" % (cid, r.get("clipCount"), (r.get("clips") or [""])[0])))
            if r.get("pairDiff") is None or r.get("pairDiff") > 2.0:
                out.append(("기준일 중심", "%s 기준일 3칸이 표 열(전입일·확정일자·배당요구신청일) 중심에서 %s px 어긋납니다" % (cid, r.get("pairDiff"))))
            if (r.get("sw") or 0) > (r.get("cw") or 0) + 1:
                out.append(("가로 넘침", "%s 문서 %s > 창 %s" % (cid, r.get("sw"), r.get("cw"))))

        # ④ 다른 열 밀림 없음 — 앞 6칸 값 대조
        for cid, idx, exp_cols in _TEN_REGCOL_COLS:
            r = results.get(cid)
            if not r:
                continue
            data = r.get("data") or []
            if idx >= len(data):
                out.append(("④ 열 밀림", "%s %d번째 줄이 없습니다" % (cid, idx + 1)))
                continue
            row = data[idx]
            got = row[1:6] if len(row) == 7 else row
            if got != exp_cols:
                out.append(("④ 열 밀림", "%s %d번째 줄 앞 6칸이 %s입니다(%s 기대 — 보증금·월세·전입일·확정일자·배당요구신청일)" % (cid, idx + 1, got, exp_cols)))

        # 팝업(«전체 임차인 보기», all=true) — 헤더 7칸 + 이름별 «임차권등기일»
        for cid, exp_map in _TEN_REGCOL_MODAL:
            r = open_ten(cid)
            if r is None:
                continue
            btn = pg.query_selector("#v16-item-ten .v16-tenbtn button")
            if not btn:
                out.append(("팝업", "%s «전체 임차인 보기» 단추가 없습니다" % cid))
                continue
            btn.click()
            pg.wait_for_timeout(100)
            m = pg.evaluate(_TEN_REGCOL_MODAL_JS)
            if not m.get("open"):
                out.append(("팝업", "%s «전체 임차인 보기» 팝업이 열리지 않았습니다" % cid))
                continue
            if m.get("heads") != _TEN_REGCOL_HEAD:
                out.append(("팝업", "%s 팝업 표 머리글이 %s입니다(7칸 기대)" % (cid, m.get("heads"))))
            got = {x["nm"]: x["reg"] for x in (m.get("rows") or [])}
            if got != exp_map:
                diff = [(k, got.get(k), v) for k, v in exp_map.items() if got.get(k) != v]
                out.append(("팝업", "%s 팝업 «임차권등기일» 칸이 다릅니다: %s" % (cid, diff[:4] or (sorted(got)[:4],))))
            if m.get("clips"):
                out.append(("팝업", "%s 팝업 표 칸 잘림 %d건 — %s" % (cid, len(m.get("clips")), (m.get("clips") or [""])[0])))
            if (m.get("boxSW") or 0) > (m.get("boxCW") or 0) + 1:
                out.append(("팝업", "%s 팝업 안에서 가로로 넘칩니다(%s > %s)" % (cid, m.get("boxSW"), m.get("boxCW"))))
            pg.evaluate("() => { try { if (window.v17TenAllClose) window.v17TenAllClose(); } catch (e) { } }")
            pg.wait_for_timeout(40)

        # 4페이지 인쇄용 — [붙임] 임차인 전체 목록(65139·5339) + 본문 3번 표(126956)
        def open_print(cid):
            ok = pg.evaluate("""(cid) => { try {
                const c = CASES.find(x => x.id === cid); if (!c) return 'case_not_found';
                const dw = document.querySelectorAll('.modal-bg'); dw.forEach(x => x.style.display = 'none');
                state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false;
                if (typeof goScreen === 'function') goScreen('print_screen');
                return 'ok'; } catch (e) { return 'err:' + String(e).slice(0, 120); } }""", cid)
            if ok != "ok":
                out.append(("4페이지", "%s 인쇄 화면을 열지 못했습니다(%s)" % (cid, ok)))
                return None
            pg.wait_for_timeout(220)
            return pg.evaluate(r"""() => {
              const norm = s => String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
              const grab = t => t ? {h: [...t.querySelectorAll('thead th')].map(e => norm(e.textContent)),
                                     rows: [...t.querySelectorAll('tbody tr')].map(tr => [...tr.children].map(td => norm(td.textContent))),
                                     clips: [...t.querySelectorAll('td,th')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => norm(e.textContent).slice(0, 20)).slice(0, 4)} : null;
              return {annex: grab(document.querySelector('#p11annex table.rp-annex-table')),
                      body: grab(document.querySelector('#p-body table.rp-open'))};
            }""")

        pr = open_print("2025타경65139")
        if pr and pr.get("annex"):
            a = pr["annex"]
            if a["h"][-2:] != ["임차권등기일", "낙찰자 예상 부담 금액"]:
                out.append(("4페이지", "65139 [붙임] 머리글이 %s입니다(…«임차권등기일»·«낙찰자 예상 부담 금액» 기대)" % (a["h"],)))
            got = {r[1]: r[-2] for r in a["rows"] if len(r) == 9}
            exp = dict(_TEN_REGCOL_MODAL[0][1])
            if got != exp:
                diff = [(k, got.get(k), v) for k, v in exp.items() if got.get(k) != v]
                out.append(("4페이지", "65139 [붙임] «임차권등기일» 칸이 다릅니다: %s" % (diff[:4],)))
            if a.get("clips"):
                out.append(("4페이지", "65139 [붙임] 칸 잘림 — %s" % (a["clips"][0],)))
        else:
            out.append(("4페이지", "65139 [붙임] 임차인 전체 목록 표가 없습니다"))
        pr = open_print("2023타경126956")
        if pr and pr.get("body"):
            b = pr["body"]
            if b["h"][-2:] != ["임차권등기일", "낙찰자 예상 부담 금액"]:
                out.append(("4페이지", "126956 본문 3번 표 머리글이 %s입니다" % (b["h"],)))
            if not b["rows"] or len(b["rows"][0]) != 8 or b["rows"][0][-2] != "2023.11.07":
                out.append(("4페이지", "126956 본문 3번 표 «임차권등기일» 칸이 %s입니다(«2023.11.07» 기대)" % ((b["rows"][0] if b["rows"] else None),)))
            if b.get("clips"):
                out.append(("4페이지", "126956 본문 표 칸 잘림 — %s" % (b["clips"][0],)))
        else:
            out.append(("4페이지", "126956 본문 3번 표가 없습니다"))
        pr = open_print("2025타경5339")
        if pr and pr.get("annex"):
            got = {r[1]: r[-2] for r in pr["annex"]["rows"] if len(r) == 9}
            if got.get("구서연") != "2024.02.14" or got.get("신한은행") != "-" or got.get("이종수") != "-":
                out.append(("4페이지", "5339 [붙임] «임차권등기일» 칸이 %s입니다(구서연 2024.02.14 · 신한은행 - · 이종수 - 기대)" % (got,)))
        else:
            out.append(("4페이지", "5339 [붙임] 임차인 전체 목록 표가 없습니다"))

        # ⑤ 합성 시험 — 원문 문장 모양별 날짜 읽기
        syn = pg.evaluate(_TEN_REGCOL_SYNTH_JS)
        nd = syn.get("noDate") or []
        if len(nd) != 2 or any(x["reg"] != "-" for x in nd):
            out.append(("⑤ 합성", "103290 같은 «임차권등기(… 전입일자 … 확정일자 …)» 문구에서 날짜를 잘못 읽었습니다: %s" % (nd,)))
        tw = syn.get("two") or []
        if len(tw) != 2 or tw[0]["reg"] != "2024.03.05" or tw[1]["reg"] != "2023.07.08":
            out.append(("⑤ 합성", "이름 두 명 문장의 날짜가 그 행에 붙지 않았습니다: %s" % (tw,)))
        nn = syn.get("none") or []
        if len(nn) != 1 or nn[0]["reg"] != "-":
            out.append(("⑤ 합성", "«임차권 등기 없음» 문장에 날짜가 붙었습니다: %s" % (nn,)))
        ls = syn.get("list") or []
        if len(ls) != 2 or ls[0]["reg"] != "2025.01.16" or ls[1]["reg"] != "2025.03.20":
            out.append(("⑤ 합성", "등기 원자료 목록의 날짜가 각 행에 붙지 않았습니다: %s" % (ls,)))
        if errs:
            out.append(("콘솔", "브라우저 오류 %d건 — %s" % (len(errs), str(errs[0])[:100])))
        if not out:
            _note(ctx, "② 표 «임차권등기일» 열(맨 끝): 헤더 7칸·열 폭 재배치(PC 1400) · 본표 5339 구서연 2024.02.14 · 8582 김상향 2023.09.08 · "
                       "13083 중국인남미란 2024.12.18 · 126956 박미라 2023.11.07 · 65139 6명(최현철 2025.03.20 등) · 41795 2명 · 12296·합성 103290 문구는 «-» · "
                       "팝업·4페이지([붙임] 전체 목록·본문 3번) 같은 열 · 앞 6칸 값 대조 일치 · 잘림 0 · 콘솔 오류 0")
    except Exception as e:
        out.append(("새 열", "검사를 마치지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        try:
            if pg is not None:
                pg.close()
        except Exception:
            pass
    return out


FUNCS = {
    "search_tenCritDynamic": (search_tenCritDynamic, True),
    "o56_preview_required": (o56_preview_required, True),
    "search_adminBlocked": (search_adminBlocked, True),
    "search_adminLoginBlocked": (search_adminLoginBlocked, True),
    "search_customerFlowOK": (search_customerFlowOK, True),
    "owner_adminBlocked": (owner_adminBlocked, True),
    "owner_caseOpenOK": (owner_caseOpenOK, True),
    "o56_preview_rows": (o56_preview_rows, True),
    "led_colors": (led_colors, True),
    "led_anim": (led_anim, True),
    "led_console": (led_console, True),
    "led_overflow": (led_overflow, True),
    "led_swing": (led_swing, True),
    "led_buttons": (led_buttons, True),
    "led_idle": (led_idle, True),
    "fx_lockUI": (fx_lockUI, True),
    "fx_noPlain": (fx_noPlain, True),
    "fx_noCdn": (fx_noCdn, True),
    "fx_crypto": (fx_crypto, True),
    "fx_wrongPw": (fx_wrongPw, True),
    "adm_lockUI": (adm_lockUI, True),
    "adm_noPlain": (adm_noPlain, True),
    "adm_noCdn": (adm_noCdn, True),
    "adm_crypto": (adm_crypto, True),
    "adm_wrongPw": (adm_wrongPw, True),
    "adm_commentZero": (adm_commentZero, True),
    "ui_noTempText": (ui_noTempText, True),
    "ui_noBoxLines": (ui_noBoxLines, True),
    "ui_centerAlign": (ui_centerAlign, True),
    "ui_firstCellCheckNum": (ui_firstCellCheckNum, True),
    "raw_bid_excerpts": (raw_bid_excerpts, True),
    "pf_fourSteps": (pf_fourSteps, True),
    "pf_planStage": (pf_planStage, False),
    "pf_menuLive": (pf_menuLive, True),
    "dm_commentZero": (dm_commentZero, True),
    "codeScheme": (codeScheme, True),
    "dm_svBadge": (dm_svBadge, True),
    "owner_fixingBadge": (owner_fixingBadge, True),
    "proof_a4Landscape": (proof_a4Landscape, True),
    "proof_pdf": (proof_pdf, True),
    "pf_redBoxPos": (pf_redBoxPos, True),
    "pf_viewFilter": (pf_viewFilter, True),
    "pf_twoLine": (pf_twoLine, True),
    "pf_memoBox": (pf_memoBox, True),
    "pf_uploadBtn": (pf_uploadBtn, True),
    "pf_rowActs": (pf_rowActs, True),
    "pf_addPopup": (pf_addPopup, True),
    "pf_lockRow": (pf_lockRow, True),
    "pf_otherTalk": (pf_otherTalk, True),
    "env_visualInputs": (env_visualInputs, True),
    "env_a4Margins": (env_a4Margins, True),
    "env_logoWarn": (env_logoWarn, True),
    "dm_notSold": (dm_notSold, True),
    "dm_tenantName": (dm_tenantName, True),
    "dm_addr": (dm_addr, True),
    "dm_zip": (dm_zip, True),
    "dm_qr": (dm_qr, True),
    "dm_url": (dm_url, True),
    "dm_dupCode": (dm_dupCode, True),
    "dm_keyUnique": (dm_keyUnique, True),
    "dm_itemNoRule": (dm_itemNoRule, True),
    "dm_partyRule": (dm_partyRule, True),
    "dm_fitAddrOrder": (dm_fitAddrOrder, True),
    "dm_road": (dm_road, False),
    "dm_qrScan": (dm_qrScan, True),
    "dm_routeCheck": (dm_routeCheck, False),
    "dm_holidayDate": (dm_holidayDate, True),
    "dm_print": (dm_print, True),
    "bid_noMartialLaw": (dm_noMartialLaw, True),
    "pre_noMartialLaw": (dm_noMartialLaw, True),
    "dm_sortOrder": (dm_sortOrder, True),
    "dm_searchNoDup": (dm_searchNoDup, True),
    "dm_searchOpen": (dm_searchOpen, True),
    "pre_searchNoDup": (pre_searchNoDup, True),
    "pre_singleBody": (pre_singleBody, True),
    "pre_coownerBody": (pre_coownerBody, True),
    "pre_batangFont": (pre_batangFont, True),
    "dm_senderBarcode": (dm_senderBarcode, True),
    "dm_recvAddr2LineOrRed": (dm_recvAddr2LineOrRed, True),
    "dm_rawCount": (dm_rawCount, True),
    "dm_crossCode": (dm_crossCode, False),
    "pre_hasData": (pre_hasData, True),
    "pre_countMatch": (pre_countMatch, True),
    "pre_openDate": (pre_openDate, True),
    "pre_caseInfo": (pre_caseInfo, True),
    "pre_owner": (pre_owner, True),
    "pre_noTrust": (pre_noTrust, True),
    "pre_usage": (pre_usage, True),
    "pre_noLand": (pre_noLand, True),
    "pre_shareRegVerified": (pre_shareRegVerified, True),
    "pre_shareUnknownAsSingle": (pre_shareUnknownAsSingle, True),
    "pre_addr": (pre_addr, True),
    "pre_zipValid": (pre_zipValid, True),
    "pre_zipMissing": (pre_zipMissing, False),
    "pre_code": (pre_code, True),
    "pre_url": (pre_url, True),
    "pre_noBid": (pre_noBid, True),
    "pre_noSv": (pre_noSv, True),
    "pre_noTen": (pre_noTen, True),
    "pre_noSellDate": (pre_noSellDate, True),
    "pre_noMixedBid": (pre_noMixedBid, True),
    "pre_road": (pre_road, False),
    "pre_addrProvinceRequired": (pre_addrProvinceRequired, True),
    "pre_zipRequiredAfter20261214": (pre_zipRequiredAfter20261214, True),
    "pre_nameNoTrailingDigits": (pre_nameNoTrailingDigits, True),
    "pre_qr": (pre_qr, False),
    "pre_noAppraisalLeak": (pre_noAppraisalLeak, True),
    "pre_crossCode": (pre_crossCode, False),
    "pre_autoExclude4": (pre_autoExclude4, True),
    "pre_shareNamesRequired": (pre_shareNamesRequired, True),
    "pre_saleTypeMatchesShare": (pre_saleTypeMatchesShare, True),
    "pre_dateSwitchClean": (pre_dateSwitchClean, True),
    "pre_printDone": (pre_printDone, True),
    "pre_sentBadge": (pre_sentBadge, True),
    "pre_addrOverBadge": (pre_addrOverBadge, True),
    "pre_tempRestore": (pre_tempRestore, True),
    "owner_hasCases": (owner_hasCases, True),
    "owner_itemNoRule": (owner_itemNoRule, True),
    "owner_noRealName": (owner_noRealName, True),
    "owner_noDetailAddr": (owner_noDetailAddr, True),
    "owner_bid1211": (owner_bid1211, True),
    "owner_pre546": (owner_pre546, True),
    "owner_zipLookup": (owner_zipLookup, True),
    "owner_bidFields": (owner_bidFields, True),
    "owner_vidClose": (owner_vidClose, True),
    "owner_qaGoBtn": (owner_qaGoBtn, True),
    "owner_trainBub": (owner_trainBub, True),
    "owner_stn8Gap": (owner_stn8Gap, True),
    "owner_decisionBlink": (owner_decisionBlink, True),
    "owner_preGreen": (owner_preGreen, True),
    "owner_kakaoScroll": (owner_kakaoScroll, True),
    "search_kakaoScroll": (search_kakaoScroll, True),
    "owner_kakaoDragFold": (owner_kakaoDragFold, True),
    "search_kakaoDragFold": (search_kakaoDragFold, True),
    "search_result3p272": (search_result3p272, True),
    "owner_preNoPlan2": (owner_preNoPlan2, True),
    "owner_printPop": (owner_printPop, True),
    "owner_deliveryName": (owner_deliveryName, True),
    "owner_srcSplit": (owner_srcSplit, True),
    "owner_expectLabel": (owner_expectLabel, True),
    "owner_preCourtKey": (owner_preCourtKey, True),
    "owner_preHasDetail": (owner_preHasDetail, True),
    "owner_preNoExtraRows": (owner_preNoExtraRows, True),
    "owner_preNoDebtorChk": (owner_preNoDebtorChk, True),
    "owner_preNoRealName": (owner_preNoRealName, True),
    "owner_preSyncWithDm": (owner_preSyncWithDm, True),
    "owner_mapBotPad": (owner_mapBotPad, True),
    "owner_soldHoliday": (owner_soldHoliday, True),
    "owner_objectionBlink": (owner_objectionBlink, True),
    "owner_jeonnamGwangju": (owner_jeonnamGwangju, True),
    "search_hasCases": (search_hasCases, True),
    "search_3pPinFrozen_261225": (search_3pPinFrozen_261225, True),
    "search_hideAdmin": (search_hideAdmin, True),
    "search_noBrokenText": (search_noBrokenText, True),
    "search_works": (search_works, True),
    "search_ledDash": (search_ledDash, True),
    "search_incomeCalc": (search_incomeCalc, True),
    "search_result3p6": (search_result3p6, True),
    "search_result3p7": (search_result3p7, True),
    "search_result3pQ3": (search_result3pQ3, True),
    "search_result3pQ1": (search_result3pQ1, True),
    "search_result3pYesRed": (search_result3pYesRed, True),
    "search_result3pAiChat": (search_result3pAiChat, True),
    "search_tenantNewForm": (search_tenantNewForm, True),
    "search_cartTenantExamples": (search_cartTenantExamples, True),
    "search_unregExclForm": (search_unregExclForm, True),
    "search_itemNoRule": (search_itemNoRule, True),
    "search_tenNoDepSafe": (search_tenNoDepSafe, True),
    "search_riskGaugeLive": (search_riskGaugeLive, True),
    "search_3pBatch261221": (search_3pBatch261221, True),
    "search_3pBatch261222": (search_3pBatch261222, True),
    "search_3pPriorityMulti261222": (search_3pPriorityMulti261222, True),
    "search_3pRulesNoDup261222": (search_3pRulesNoDup261222, True),
    "search_3pRulesInject261222": (search_3pRulesInject261222, True),
    "search_3pRulesLeaseTax261222": (search_3pRulesLeaseTax261222, True),
    "reg_hasCards": (reg_hasCards, True),
    "reg_hasRows": (reg_hasRows, True),
    "reg_verdictMatch": (reg_verdictMatch, True),
    "reg_hideAdmin": (reg_hideAdmin, True),
    "reg_itemNoRule": (reg_itemNoRule, True),
    "r4p_sections": (r4p_sections, True),
    "r4p_keyValues": (r4p_keyValues, True),
    "r4p_noBrokenText": (r4p_noBrokenText, True),
    "r4p_hideAdmin": (r4p_hideAdmin, True),
    "r4p_itemNoRule": (r4p_itemNoRule, True),
    "word_hasRecords": (word_hasRecords, True),
    "word_blockFormat": (word_blockFormat, True),
    "word_amountsAndBroken": (word_amountsAndBroken, True),
    "word_zipValid": (word_zipValid, True),
    "word_itemNoRule": (word_itemNoRule, True),
    "obj_readable": (obj_readable, True),
    "obj_docFormat": (obj_docFormat, True),
    "obj_caseAndParty": (obj_caseAndParty, True),
    "obj_noPlaceholders": (obj_noPlaceholders, True),
    "obj_itemNoRule": (obj_itemNoRule, True),
    "pf_hasData": (pf_hasData, True),
    "pf_fields": (pf_fields, True),
    "pf_rowButtons": (pf_rowButtons, True),
    "pf_bulk": (pf_bulk, True),
    "pf_screenBits": (pf_screenBits, True),
    "pf_noBroken": (pf_noBroken, True),
    "pf_privacy": (pf_privacy, True),
    "pf_overflow": (pf_overflow, True),
    "pf_works": (pf_works, True),
    "pf_envLinks": (pf_envLinks, True),
    "env_dims": (env_dims, True),
    "env_qr": (env_qr, True),
    "env_senderFields": (env_senderFields, True),
    "env_receiver": (env_receiver, False),
    "env_noBroken": (env_noBroken, True),
    "env_overflow": (env_overflow, True),
    "env_menus": (env_menus, True),
    "raw_bid_nonempty": (raw_bid_nonempty, True),
    "raw_bid_required": (raw_bid_required, True),
    "raw_bid_casefmt": (raw_bid_casefmt, True),
    "raw_bid_zip": (raw_bid_zip, False),
    "raw_bid_noDup": (raw_bid_noDup, True),
    "raw_bid_allowedUsage": (raw_bid_allowedUsage, True),
    "raw_bid_nightStatusSync": (raw_bid_nightStatusSync, True),
    "wl_nonempty": (wl_nonempty, True),
    "wl_noUnclassified": (wl_noUnclassified, True),
    "wl_noExcludedUsage": (wl_noExcludedUsage, True),
    "raw_pre_nonempty": (raw_pre_nonempty, True),
    "raw_pre_required": (raw_pre_required, True),
    "raw_pre_noTrust": (raw_pre_noTrust, True),
    "raw_pre_noAppraisal": (raw_pre_noAppraisal, True),
    "raw_pre_noDup": (raw_pre_noDup, True),
    "raw_pre_noLand": (raw_pre_noLand, True),
    "raw_pre_shareRegVerified": (raw_pre_shareRegVerified, True),
    "pf_list_nonempty": (pf_list_nonempty, True),
    "pf_list_required": (pf_list_required, True),
    "pf_list_bizfmt": (pf_list_bizfmt, True),
    "pf_list_noDeny": (pf_list_noDeny, True),
    "pf_list_noDup": (pf_list_noDup, True),
    "ct_nonempty": (ct_nonempty, True),
    "ct_phonefmt": (ct_phonefmt, True),
    "ct_noExcluded": (ct_noExcluded, True),
    "ct_hasCase": (ct_hasCase, True),
    "ct_noDup": (ct_noDup, True),
    "qna_hasItems": (qna_hasItems, True),
    "qna_noBlank": (qna_noBlank, True),
    "qna_hasSrc": (qna_hasSrc, True),
    "qna_noDup": (qna_noDup, True),
    "qna_noBroken": (qna_noBroken, True),
    "re_hasData": (re_hasData, True),
    "re_keyValid": (re_keyValid, True),
    "re_noBroken": (re_noBroken, True),
    "pa_hasArchive": (pa_hasArchive, True),
    "pa_fields": (pa_fields, True),
    "pa_noDupCode": (pa_noDupCode, True),
    "pa_printHook": (pa_printHook, True),
    "dm_bid3pBtn261222": (dm_bid3pBtn261222, True),
    "search_3pMemoBtn261222": (search_3pMemoBtn261222, True),
    "search_3pFix4_261223": (search_3pFix4_261223, True),
    "dm_bid3pTip261223": (dm_bid3pTip261223, True),
    "search_pickleGrader": (search_pickleGrader, True),
    "search_3pLeaseRegCol261223": (search_3pLeaseRegCol261223, True),
}


def load_faq(path):
    """자주 묻는 질문 공개 페이지(faq.html) 읽기 — 2026-12-24 신설 (사장님 #107140·#107164)."""
    html = open(path, encoding="utf-8").read()
    pg = _get_page(path)
    info = pg.evaluate("""() => {
        const cards = Array.from(document.querySelectorAll('.qa-item'));
        const tabs = {};
        document.querySelectorAll('.tab').forEach(b => { tabs[b.getAttribute('data-tab')] = ((b.querySelector('.cnt') || {}).textContent || '').trim(); });
        const subs = {};
        document.querySelectorAll('.sub [data-sub]').forEach(b => { subs[b.getAttribute('data-sub')] = ((b.querySelector('.c') || {}).textContent || '').trim(); });
        return {
            cards: cards.length,
            ids: cards.map(c => c.id),
            nums: cards.map(c => Number(c.getAttribute('data-num'))),
            tags: cards.map(c => [c.getAttribute('data-t'), c.getAttribute('data-sub') || '']),
            tabs: tabs,
            subs: subs,
            title: document.title || '',
            h1: (document.querySelector('h1') || {}).textContent || '',
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            body: document.body.innerText || ''
        };
    }""")
    return {"groups": {"질문": [1] * info["cards"]}, "info": info, "html": html, "path": path}


def faq_has246(ctx):
    i = ctx["info"]
    out = []
    if i["cards"] != 246:
        out.append(("질문", "질문 카드가 246개가 아님 (%d개)" % i["cards"]))
    want = ["Q%d" % k for k in range(1, 247)]
    if i["ids"] != want:
        first = next((k + 1 for k, (a, b) in enumerate(zip(i["ids"], want)) if a != b), -1)
        out.append(("질문", "질문 번호(Q1~Q246)가 순서대로 있지 않음 — 처음 어긋난 자리 %s" % (("Q%d" % first) if first > 0 else "개수")))
    if i["nums"] != list(range(1, 247)):
        out.append(("질문", "data-num 이 1~246 연속이 아님"))
    if ("자주 묻는 질문" not in i["title"]) or ("법률사무소 문곡" not in i["title"]):
        out.append(("머리", "제목에 «자주 묻는 질문»·«법률사무소 문곡»이 없음: %s" % i["title"][:60]))
    return out


def _faq_counts(tags):
    c = {"all": len(tags), "1": 0, "2": 0, "r": 0, "C": 0, "P": 0, "N": 0}
    for t, sub in tags:
        if t in ("1", "f"):
            c["1"] += 1
        if t in ("2", "f"):
            c["2"] += 1
        if t == "r":
            c["r"] += 1
        if t == "2":
            c[sub or "C"] = c.get(sub or "C", 0) + 1
        if t == "f":
            c["C"] += 1
    return c


def faq_tabs(ctx):
    i = ctx["info"]
    c = _faq_counts(i["tags"])
    out = []
    want = {"all": c["all"], "1": c["1"], "2": c["2"], "r": c["r"]}
    for k, v in want.items():
        got = i["tabs"].get(k)
        if got != str(v):
            out.append(("탭", "탭 %s 개수 표시가 %s인데 실제 %d개" % (k, got, v)))
    for k in ("C", "P", "N"):
        got = i["subs"].get(k)
        if got != str(c[k]):
            out.append(("2차 하위 탭", "하위 탭 %s 개수 표시가 %s인데 실제 %d개" % (k, got, c[k])))
    return out


def faq_works(ctx):
    pg = _get_page(ctx["path"])
    out = []
    try:
        def shown():
            return pg.evaluate("() => Array.from(document.querySelectorAll('.qa-item')).filter(c => !c.hidden).length")

        pg.fill("#q", "Q217")
        pg.wait_for_timeout(120)
        n = shown()
        one = pg.evaluate("() => Array.from(document.querySelectorAll('.qa-item')).filter(c => !c.hidden).map(c => c.id)")
        if n != 1 or one[:1] != ["Q217"]:
            out.append(("검색", "«Q217» 검색 결과가 Q217 1건이 아님 (%d건 %s)" % (n, one[:3])))
        pg.fill("#q", "즉시항고")
        pg.wait_for_timeout(120)
        if shown() < 1:
            out.append(("검색", "«즉시항고» 낱말 검색 결과가 0건"))
        pg.fill("#q", "")
        pg.wait_for_timeout(120)
        if shown() != 246:
            out.append(("검색", "검색어를 지우면 246개가 보여야 하는데 %d개" % shown()))

        exp = [("all", None, 246), ("1", None, 15), ("2", "C", 119), ("2", "P", 20), ("2", "N", 27), ("r", None, 27), ("all", None, 246)]
        for tab, sub, want in exp:
            pg.click('.tab[data-tab="%s"]' % tab)
            pg.wait_for_timeout(90)
            if sub:
                pg.click('.sub [data-sub="%s"]' % sub)
                pg.wait_for_timeout(90)
            got = shown()
            if got != want:
                out.append(("탭", "탭 %s/%s 를 눌렀을 때 %d개가 보여야 하는데 %d개" % (tab, sub or "-", want, got)))
        subwrap = pg.evaluate("() => !document.getElementById('subwrap').hidden")
        if subwrap:
            out.append(("탭", "«전체» 탭으로 돌아왔는데 2차 하위 탭 줄이 남아 있음"))
    except Exception as e:
        out.append(("전체", "화면 조작 실패: %s" % e))
    return out


def faq_hash(ctx):
    pg = _get_page(ctx["path"])
    out = []
    try:
        url = "file://" + os.path.abspath(ctx["path"]) + "#Q217"
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(500)
        try:
            pg.wait_for_function("() => { const im = Array.from(document.querySelectorAll('#Q217 .qa-fig img')); return im.length === 2 && im.every(i => i.complete && i.naturalWidth > 0); }", timeout=8000)
        except Exception:
            pass
        r = pg.evaluate("""() => {
            const c = document.getElementById('Q217');
            if (!c) return { missing: true };
            const rect = c.getBoundingClientRect();
            const bar = document.getElementById('bar').getBoundingClientRect();
            const btn = c.querySelector('.qa-q');
            const im = Array.from(c.querySelectorAll('.qa-fig img')).map(i => ({ src: i.getAttribute('src'), nw: i.naturalWidth, ok: i.complete }));
            return { missing: false, open: c.classList.contains('open'), target: c.classList.contains('target'),
                     expanded: btn ? btn.getAttribute('aria-expanded') : null,
                     top: Math.round(rect.top), barBottom: Math.round(bar.bottom),
                     scrollY: Math.round(window.scrollY), imgs: im };
        }""")
        if r.get("missing"):
            out.append(("Q217", "#Q217 질문 카드가 없음"))
            return out
        if not r["open"] or r["expanded"] != "true":
            out.append(("Q217", "#Q217 로 열었는데 질문이 자동으로 펼쳐지지 않음 (open=%s aria=%s)" % (r["open"], r["expanded"])))
        if not r["target"]:
            out.append(("Q217", "#Q217 로 열었는데 강조 테두리(.target)가 없음"))
        if r["scrollY"] <= 0 or r["top"] < r["barBottom"] - 2:
            out.append(("Q217", "#Q217 로 열었을 때 화면 위쪽으로 스크롤되지 않았거나 고정 머리에 가림 (top=%s bar=%s scrollY=%s)" % (r["top"], r["barBottom"], r["scrollY"])))
        imgs = r["imgs"]
        want_src = ["assets/faq/faq_appeal_step1_casenumber.png", "assets/faq/faq_appeal_step2_mycase_progress.png"]
        if len(imgs) != 2:
            out.append(("Q217", "안내 이미지가 2장이 아님 (%d장)" % len(imgs)))
        else:
            if [g["src"] for g in imgs] != want_src:
                out.append(("Q217", "안내 이미지 경로가 다름: %s" % ", ".join(str(g["src"]) for g in imgs)))
            #  푸시 전 «창고 전체 검사»는 커밋에서 html 한 장만 꺼내 임시 폴더에서 잰다(그림 파일 없음).
            #  그림 파일이 이 html 옆에 실제로 있을 때만 naturalWidth 1440 까지 잰다.
            base = os.path.dirname(os.path.abspath(ctx["path"]))
            for g in imgs:
                if not g["ok"]:
                    out.append(("Q217", "이미지 %s 가 로드되지 않음" % g["src"]))
                elif os.path.isfile(os.path.join(base, g["src"])) and g["nw"] != 1440:
                    out.append(("Q217", "이미지 %s 가 정상 로드되지 않음 (naturalWidth=%s)" % (g["src"], g["nw"])))
        # 해시 변경(hashchange)으로도 이동하는가
        pg.evaluate("() => { location.hash = '#Q29'; }")
        pg.wait_for_timeout(500)
        r2 = pg.evaluate("() => { const c = document.getElementById('Q29'); return { open: c.classList.contains('open'), target: c.classList.contains('target') }; }")
        if not (r2["open"] and r2["target"]):
            out.append(("해시 이동", "주소의 해시를 #Q29 로 바꿨을 때 Q29 가 펼쳐지고 강조되지 않음"))
        pg.evaluate("() => { location.hash = '#q29'; }")
        pg.wait_for_timeout(400)
        r3 = pg.evaluate("() => document.getElementById('Q29').classList.contains('open')")
        if not r3:
            out.append(("해시 이동", "소문자 #q29 로는 열리지 않음"))
    except Exception as e:
        out.append(("전체", "해시 이동 검사 실패: %s" % e))
    return out


def faq_copy(ctx):
    pg = _get_page(ctx["path"])
    out = []
    try:
        url = "file://" + os.path.abspath(ctx["path"]) + "#Q217"
        pg.goto(url, wait_until="load")
        pg.wait_for_timeout(450)
        base_ok = "https://suwobin2-sys.github.io/pv-9k4m2x/faq.html" in ctx["html"]
        if not base_ok:
            out.append(("주소 복사", "복사할 공개 주소(https://suwobin2-sys.github.io/pv-9k4m2x/faq.html)가 코드에 없음"))
        dcopy = pg.evaluate("() => { const b = document.querySelector('#Q217 .copy-btn'); return b ? b.getAttribute('data-copy') : null; }")
        if dcopy != "217":
            out.append(("주소 복사", "Q217 의 [주소 복사] 버튼이 없거나 data-copy 가 217 이 아님 (%s)" % dcopy))
        pg.click("#Q217 .copy-btn")
        pg.wait_for_timeout(350)
        r = pg.evaluate("""() => {
            const b = document.querySelector('#Q217 .copy-btn');
            const c = document.getElementById('Q217');
            const t = document.getElementById('toast');
            return { btn: b ? b.textContent : '', toast: t ? t.textContent : '',
                     open: c.classList.contains('open') };
        }""")
        good = ("복사됨" in r["btn"]) or ("#Q217" in r["toast"] and "faq.html" in r["toast"])
        if not good:
            out.append(("주소 복사", "[주소 복사] 를 눌렀는데 «복사됨» 표시가 없음 (btn=%s toast=%s)" % (r["btn"], r["toast"][:60])))
        if not r["open"]:
            out.append(("주소 복사", "[주소 복사] 클릭이 펼침 상태를 바꿔 버림(이벤트 분리 안 됨)"))
    except Exception as e:
        out.append(("전체", "주소 복사 검사 실패: %s" % e))
    return out


def faq_privacy(ctx):
    body = ctx["info"]["body"]
    out = []
    if re.search(r"\d{4}\s*타경\s*\d+", body):
        out.append(("개인정보", "실제 사건번호(연도+타경+번호) 형태가 들어 있음"))
    if re.search(r"\b\d{6}-\d{7}\b", body):
        out.append(("개인정보", "주민등록번호 형태가 들어 있음"))
    if re.search(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", body):
        out.append(("개인정보", "이메일 주소가 들어 있음"))
    if re.search(r"\b\d{4,5}-\d{4,6}-\d{3}\b", body):
        out.append(("개인정보", "우편물 고유번호 형태가 들어 있음"))
    phones = re.findall(r"0\d{1,2}-\d{3,4}-\d{4}", body)
    allow = "010-3480-5723"
    extra = [p for p in phones if p != allow]
    if extra:
        out.append(("개인정보", "허용되지 않은 전화번호 형태 %d건: %s" % (len(extra), ", ".join(sorted(set(extra))[:3]))))
    if phones.count(allow) > 2:
        out.append(("개인정보", "사무실 직원 안내 번호가 원문 2곳을 넘어 %d곳" % phones.count(allow)))
    return out


def faq_noBroken(ctx):
    body = ctx["info"]["body"]
    html = ctx["html"]
    bad = []
    for w in ("undefined", "NaN", "[object Object]", "X0X", "__N_ALL__", "__CARDS__"):
        if w in body or w in html:
            bad.append(w)
    return [("전체", "깨진 값·치환 실패 글씨가 남음: " + ", ".join(bad))] if bad else []


def faq_noExternal(ctx):
    html = ctx["html"]
    out = []
    # 2026-12-24 faq-data.js 공통 통합: 같은 폴더에 함께 배포하는 우리 데이터 파일 1개(상대 주소)만 허용.
    #  바깥 주소(http/https//)나 다른 파일을 부르는 script src 는 지금처럼 차단한다.
    _same = re.sub(r"<script\b[^>]*\bsrc\s*=\s*[\"']faq-data\.js[\"'][^>]*>", "", html, flags=re.I)
    if re.search(r"<script[^>]+\bsrc\s*=", _same, re.I):
        out.append(("전체", "바깥 스크립트를 불러옴(script src)"))
    if re.search(r"<iframe\b", html, re.I):
        out.append(("전체", "iframe 이 들어 있음"))
    if re.search(r"<link[^>]+\bhref\s*=\s*[\"']https?://", html, re.I):
        out.append(("전체", "바깥 CSS/글꼴을 불러옴(link href http)"))
    if re.search(r"<img[^>]+\bsrc\s*=\s*[\"']https?://", html, re.I):
        out.append(("전체", "바깥 이미지를 불러옴(img src http)"))
    if "@import" in html:
        out.append(("전체", "CSS @import 가 있음"))
    return out


def faq_linksSafe(ctx):
    html = ctx["html"]
    bad = [a for a in re.findall(r"<a\b[^>]*>", html) if "target=\"_blank\"" in a and "rel=\"noopener noreferrer\"" not in a]
    return [("링크", "새 창 링크에 rel=\"noopener noreferrer\" 가 빠진 곳 %d개" % len(bad))] if bad else []


def faq_overflow(ctx):
    out = []
    o = ctx["info"]["overflow"]
    if o > 2:
        out.append(("PC 1400", "화면이 가로로 %dpx 넘침" % o))
    pg = _get_page(ctx["path"])
    try:
        pg.set_viewport_size({"width": 390, "height": 844})
        pg.goto("file://" + os.path.abspath(ctx["path"]), wait_until="load")
        pg.wait_for_timeout(300)
        m = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        if m > 2:
            out.append(("모바일 390", "화면이 가로로 %dpx 넘침" % m))
    except Exception as e:
        out.append(("모바일 390", "모바일 폭 검사 실패: %s" % e))
    finally:
        try:
            pg.set_viewport_size({"width": 1400, "height": 1000})
            pg.goto("file://" + os.path.abspath(ctx["path"]), wait_until="load")
        except Exception:
            pass
    return out


def faq_notice(ctx):
    body = ctx["info"]["body"]
    want = "우편물의 사건번호·고유번호로 조회한 내 사건 화면에서 노선도를 보실 수 있습니다"
    if want not in body:
        return [("머리", "노선도 한 줄 안내가 화면 위에 없음: «%s»" % want)]
    return []


_CLAIM_READ_JS = r"""() => {
  try {
    var pairs = function (sel) {
      return Array.from(document.querySelectorAll(sel + ' .v16-k')).map(function (k) {
        var v = k.nextElementSibling;
        var r = k.getBoundingClientRect();
        return {k: String(k.textContent || '').trim(), v: v ? String(v.textContent || '').replace(/\s+/g, ' ').trim() : '', top: Math.round(r.top + window.scrollY)};
      });
    };
    var q1 = Array.from(document.querySelectorAll('#v16-item-q1 li')).map(function (li) {
      return {n: li.getAttribute('data-n') || '', cls: String(li.className || ''), txt: String(li.textContent || '').replace(/\s+/g, ' ').trim()};
    });
    var lampEls = Array.from(document.querySelectorAll('.v16-lamps')).map(function (e) { return String(e.textContent || '').replace(/\s+/g, ''); });
    var led = document.getElementById('v16led');
    return {pin: pairs('#v16-tbl-pin'), rest: pairs('#v16-tbl-rest'), q1: q1,
            q1g: document.getElementById('v16-item-q1') ? document.getElementById('v16-item-q1').getAttribute('data-g') : '',
            lamps: lampEls, led: led ? {pct: led.getAttribute('data-pct'), grade: led.getAttribute('data-grade')} : null};
  } catch (e) { return {err: String(e).slice(0, 140)}; }
}"""


def search_3pClaim261226(ctx):
    """2026-12-26(시트1 411·412·413행) — 3페이지 Ⅰ. 물건기본 정보 «청구금액» · Ⅱ ① 13)·14).
    411 낙찰 전(#pre=): Ⅰ에 «낙찰일» 칸 없이 «청구금액» — 2024타경28005 → 27,000,000원 · 청구금액 원자료 없는 2025타경54777 → «확인 중».
    412 낙찰 후(#bid=): 한 줄 왼쪽 «청구금액» · 오른쪽 «인도명령 신청» — 2025타경63957 → 152,436,766원.
    413 Ⅱ ① 13) 청구금액<최저매각가 → ☑예(위험) · 같거나 크면 ☑아니오 · 모르면 가로줄 / 14) 가로줄 고정 → 주의(노랑)."""
    out = []
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception:
        raw = ""
    for tok, nm in (("function claimAmt16(c)", "청구금액 읽기(claimAmt16)"),
                    ("function claimTxt16(c)", "청구금액 글씨(claimTxt16)"),
                    ("function minPrice16(c)", "최저매각가 읽기(minPrice16)"),
                    ("q.자동 === '금액비교'", "①번 13) 금액비교 판정")):
        if tok not in raw:
            out.append(("파일", "%s 코드가 없습니다: %s" % (nm, tok)))
    hbid = ""
    try:
        data = open(os.path.join(os.path.dirname(os.path.abspath(path)), "assets", "home", "data.js"), encoding="utf-8").read()
        m = re.search(r'"k":"2025-63957-1".*?"h":"(#bid=[^"]+)"', data)
        hbid = m.group(1).replace("\\/", "/") if m else ""
    except Exception:
        hbid = ""
    if not hbid:
        out.append(("파일", "data.js 에서 2025-63957-1 #bid= 주소를 찾지 못했습니다"))
    pg = None
    try:
        pg = _get_page(path)
        base = "file://" + os.path.abspath(path)
        # ── 411 낙찰 전 (알면 금액, 모르면 확인 중) ──
        pg.goto(base + "#pre=2024-28005-1", wait_until="load")
        pg.wait_for_timeout(900)
        r = pg.evaluate(_CLAIM_READ_JS)
        if r.get("err"):
            out.append(("411", r["err"]))
        else:
            allk = [x["k"] for x in r["pin"]] + [x["k"] for x in r["rest"]]
            if "낙찰일" in allk:
                out.append(("411 낙찰 전", "Ⅰ에 «낙찰일» 칸이 아직 있습니다"))
            i13 = next((i for i, x in enumerate(r["rest"]) if x["k"] == "청구금액"), -1)
            if i13 < 0:
                out.append(("411 낙찰 전", "Ⅰ에 «청구금액» 칸이 없습니다"))
            else:
                if r["rest"][i13]["v"] != "27,000,000원":
                    out.append(("411 낙찰 전", "2024타경28005 청구금액이 «%s»입니다(«27,000,000원» 기대)" % r["rest"][i13]["v"]))
                if i13 + 1 >= len(r["rest"]) or r["rest"][i13 + 1]["k"] != "매각결정기일":
                    out.append(("411 낙찰 전", "청구금액 바로 다음 칸이 «매각결정기일»(같은 줄 오른쪽)이 아닙니다"))
            q = {x["n"]: x for x in r["q1"]}
            if len(r["q1"]) != len(_Q1_QTEXT):
                out.append(("413", "①번 질문이 %d개입니다(%d개 기대)" % (len(r["q1"]), len(_Q1_QTEXT))))
            a13, a14 = q.get("13"), q.get("14")
            if not a13 or "st-o" not in a13["cls"] or "☑예" not in a13["txt"]:
                out.append(("413 13)", "2024타경28005(청구금액 27,000,000 < 최저 89,509,000) 13)이 ☑예가 아닙니다(%s)" % (a13 or {}).get("cls")))
            if not a14 or "st-na" not in a14["cls"] or "□예 □아니오" not in a14["txt"]:
                out.append(("413 14)", "14)이 가로줄 고정(□예 □아니오)이 아닙니다(%s)" % (a14 or {}).get("cls")))
        # ── 411 확인 중 (2025타경54777) ──
        pg.goto(base, wait_until="load")
        pg.wait_for_timeout(150)
        pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
        ok = pg.evaluate("""(cid) => { try { var c = CASES.find(function (x) { return x.id === cid; }); if (!c) return 'no'; state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false; return 'ok'; } catch (e) { return 'err:' + e; } }""", "2025타경54777")
        pg.wait_for_timeout(200)
        r = pg.evaluate(_CLAIM_READ_JS)
        if ok != "ok" or r.get("err"):
            out.append(("411 확인 중", "2025타경54777 화면을 읽지 못했습니다(%s)" % (r.get("err") or ok)))
        else:
            i13 = next((i for i, x in enumerate(r["rest"]) if x["k"] == "청구금액"), -1)
            if i13 < 0 or r["rest"][i13]["v"] != "확인 중":
                out.append(("411 확인 중", "청구금액 원자료가 없는 2025타경54777 이 «%s»입니다(«확인 중» 기대)" % (r["rest"][i13]["v"] if i13 >= 0 else "없음")))
            a13 = next((x for x in r["q1"] if x["n"] == "13"), None)
            if not a13 or "st-na" not in a13["cls"]:
                out.append(("413 13)", "청구금액을 모르는 2025타경54777 의 13)이 가로줄(st-na)이 아닙니다(%s)" % (a13 or {}).get("cls")))
        # ── 412 낙찰 후 (#bid=) ──
        if hbid:
            pg.goto(base + hbid, wait_until="load")
            pg.wait_for_timeout(1400)
            r = pg.evaluate(_CLAIM_READ_JS)
            if r.get("err"):
                out.append(("412", r["err"]))
            else:
                i13 = next((i for i, x in enumerate(r["rest"]) if x["k"] == "청구금액"), -1)
                i14 = next((i for i, x in enumerate(r["rest"]) if x["k"] == "인도명령 신청"), -1)
                if i13 < 0:
                    out.append(("412 낙찰 후", "Ⅰ에 «청구금액» 칸이 없습니다"))
                elif r["rest"][i13]["v"] != "152,436,766원":
                    out.append(("412 낙찰 후", "2025타경63957 청구금액이 «%s»입니다(«152,436,766원» 기대)" % r["rest"][i13]["v"]))
                if i14 < 0:
                    out.append(("412 낙찰 후", "Ⅰ에 «인도명령 신청» 칸이 없습니다"))
                if i13 >= 0 and i14 >= 0:
                    if i14 != i13 + 1:
                        out.append(("412 낙찰 후", "«청구금액»과 «인도명령 신청»이 한 줄 두 칸이 아닙니다(차례 %d → %d)" % (i13, i14)))
                    elif r["rest"][i13]["top"] != r["rest"][i14]["top"]:
                        out.append(("412 낙찰 후", "«청구금액»(top %s)과 «인도명령 신청»(top %s)이 같은 줄이 아닙니다" % (r["rest"][i13]["top"], r["rest"][i14]["top"])))
            # 413 — 65139(청구금액<최저 → 13 예 · ① 위험) / 514170(청구금액>최저 → 13 아니오)
            for cid, want13, wantg in (("2025타경65139", "st-o", "r"), ("2025타경514170", "st-x", "r")):
                pg.goto(base, wait_until="load")
                pg.wait_for_timeout(150)
                pg.evaluate("() => { try { if (typeof quickLogin === 'function' && typeof state !== 'undefined' && !state.user) quickLogin('b2b'); } catch (e) { } }")
                ok = pg.evaluate("""(cid) => { try { var c = CASES.find(function (x) { return x.id === cid; }); if (!c) return 'no'; state.v13SkipStage = true; proceedOpenCase(c.uid || c.id); state.v13SkipStage = false; return 'ok'; } catch (e) { return 'err:' + e; } }""", cid)
                pg.wait_for_timeout(200)
                r = pg.evaluate(_CLAIM_READ_JS)
                if ok != "ok" or r.get("err"):
                    out.append(("413 " + cid, "화면을 읽지 못했습니다(%s)" % (r.get("err") or ok)))
                    continue
                a13 = next((x for x in r["q1"] if x["n"] == "13"), None)
                a14 = next((x for x in r["q1"] if x["n"] == "14"), None)
                if not a13 or want13 not in a13["cls"]:
                    out.append(("413 " + cid, "13) 판정이 %s 가 아닙니다(%s)" % (want13, (a13 or {}).get("cls"))))
                if not a14 or "st-na" not in a14["cls"]:
                    out.append(("413 " + cid, "14) 이 가로줄 고정이 아닙니다(%s)" % (a14 or {}).get("cls")))
                if wantg and r.get("q1g") != wantg:
                    out.append(("413 " + cid, "① 등급이 «%s»입니다(«%s» 기대)" % (r.get("q1g"), wantg)))
                if not r.get("lamps") or len(r["lamps"]) != 2 or r["lamps"][0] != r["lamps"][1]:
                    out.append(("413 " + cid, "4색 신호등 요약 2곳이 서로 다릅니다: %s" % r.get("lamps")))
        if out:
            pass
        else:
            _note(ctx, "청구금액(411·412)·① 13)14)(413): 낙찰 전 Ⅰ «청구금액»(27,000,000원 · 모르면 확인 중 · 낙찰일 없음) · 낙찰 후 Ⅰ 한 줄 왼쪽 청구금액 152,436,766원/오른쪽 인도명령 신청 · 13) 65139 ☑예(① 위험)·514170 ☑아니오·54777 가로줄 · 14) 가로줄 고정(주의)")
    except Exception as e:
        out.append(("청구금액", "화면을 열어 재지 못했습니다: %s" % str(e).splitlines()[0][:160]))
    finally:
        try:
            if pg is not None:
                pg.goto("file://" + os.path.abspath(path), wait_until="load")
        except Exception:
            pass
    return out


FUNCS.update({
    "faq_has246": (faq_has246, True),
    "faq_tabs": (faq_tabs, True),
    "faq_works": (faq_works, True),
    "faq_hash": (faq_hash, True),
    "faq_copy": (faq_copy, True),
    "faq_privacy": (faq_privacy, True),
    "faq_noBroken": (faq_noBroken, True),
    "faq_noExternal": (faq_noExternal, True),
    "faq_linksSafe": (faq_linksSafe, True),
    "faq_overflow": (faq_overflow, True),
    "faq_notice": (faq_notice, True),
})


# ── 홈페이지 31장 HTML 16장 (2026-12-24 pv-deploy/ 맨 위 배치 · 사장님 #108653 «올려» 승인) ──
#   파일 하나하나를 같은 표(items/home.json)로 잰다.
#   창고 전체 검사(pre-push)는 커밋에서 html만 꺼내 임시 폴더에서 재므로 그곳에 assets/home/ 이 없으면
#   브라우저 항목(콘솔·넘침·실데이터·검색 연결)은 건너뛴다 — 실제 자리(pv-deploy/)에서 gate --auto 로 잰다.
HOME_PAGES = ["home.html", "search-result.html", "login.html", "signup.html", "terms-agree.html",
              "signup-complete.html", "find-id.html", "find-pw.html", "reset-pw.html",
              "reset-pw-complete.html", "legal.html", "checkout.html", "checkout-complete.html",
              "mypage-b2c.html", "mypage-b2b.html", "leave-complete.html"]
HOME_LINK_OK = set(HOME_PAGES) | {"index.html", "owner-sample.html"}
HOME_BADGE_RE = re.compile(r"^\s*\d{2}\s*·\s", re.M)
HOME_BAD_WORDS = ("undefined", "NaN", "[object Object]", "X0X")


def load_home(path):
    """홈페이지 31장 HTML 한 장 읽기 — 2026-12-24 신설 (사장님 #108653 «올려»)."""
    html = open(path, encoding="utf-8").read()
    d = os.path.dirname(os.path.abspath(path))
    has_assets = os.path.exists(os.path.join(d, "assets", "home", "app.js"))
    info = {
        "html": html, "name": os.path.basename(path), "assets": has_assets,
        "title": "", "dataPage": "", "body": "", "txtlen": 0, "badges": 0, "overflow": None,
        "console": [], "pageerror": [], "cases": None, "casesH": None, "casesPre": None,
    }
    m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
    info["title"] = (m.group(1).strip() if m else "")
    m = re.search(r"<body\b[^>]*\bdata-page\s*=\s*[\"']([^\"']+)[\"']", html, re.I)
    info["dataPage"] = (m.group(1).strip() if m else "")
    plain = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S | re.I)
    plain = re.sub(r"<[^>]+>", " ", plain)
    info["txtlen"] = len(re.sub(r"\s+", " ", plain).strip())
    if has_assets:
        pg = _get_page(path)
        pg.on("console", lambda m: info["console"].append(m.text) if m.type == "error" else None)
        pg.on("pageerror", lambda e: info["pageerror"].append(str(e)))
        pg.goto("file://" + os.path.abspath(path), wait_until="load")
        pg.wait_for_timeout(300)
        dom = pg.evaluate("""() => ({
            title: document.title || '', dataPage: document.body.getAttribute('data-page') || '',
            body: document.body.innerText || '',
            badges: document.querySelectorAll('[data-badge], .badge').length,
            overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            cases: Array.isArray(window.PKH_CASES) ? window.PKH_CASES.length : -1,
            casesH: Array.isArray(window.PKH_CASES) ? window.PKH_CASES.filter(function (c) { return c && String(c.h || '').indexOf('#bid=') === 0; }).length : -1,
            casesPre: Array.isArray(window.PKH_CASES) ? window.PKH_CASES.filter(function (c) { return c && String(c.h || '').indexOf('#pre=') === 0; }).length : -1
        })""")
        info.update(dom)
        info["txtlen"] = len(re.sub(r"\s+", " ", info["body"]).strip())
    return {"groups": {"화면": [1]}, "info": info, "html": html, "path": path}


def home_doc(ctx):
    i = ctx["info"]
    html = ctx["html"]
    out = []
    if "법률사무소 문곡" not in i["title"]:
        out.append(("머리", "제목에 «법률사무소 문곡»이 없음: %s" % (i["title"] or "(빈 제목)")[:60]))
    if not i["dataPage"]:
        out.append(("뼈대", "body 에 data-page 속성이 없음"))
    if i["txtlen"] < 40:
        out.append(("본문", "본문 글씨가 너무 적음 (%d자)" % i["txtlen"]))
    for need in ("assets/home/home.css", "assets/home/data.js", "assets/home/app.js"):
        if need not in html:
            out.append(("공통 파일", "%s 를 불러오지 않음" % need))
    if i["assets"]:
        bad = [w for w in HOME_BAD_WORDS if w in i["body"]]
        if bad:
            out.append(("본문", "깨진 값 글씨가 보임: " + ", ".join(bad)))
    return out


def home_noBadge(ctx):
    i = ctx["info"]
    html = ctx["html"]
    out = []
    if "data-badge" in html:
        out.append(("배지", "HTML 에 data-badge 가 남아 있음"))
    if re.search(r"class\s*=\s*[\"'][^\"']*\bbadge\b", html):
        out.append(("배지", "HTML 에 class=\"badge\" 가 남아 있음"))
    if i["assets"]:
        if i["badges"] > 0:
            out.append(("배지", "화면에 배지 요소가 %d개 있음" % i["badges"]))
        m = HOME_BADGE_RE.search(i["body"])
        if m:
            out.append(("배지", "본문에 시안 번호 표식이 보임: %s" % m.group(0).strip()))
    return out


def home_links(ctx):
    i = ctx["info"]
    html = ctx["html"]
    out = []
    if "../" in html or "pv-deploy/" in html or "home_v2_staging" in html:
        out.append(("링크", "HTML 에 ../ 또는 pv-deploy/·home_v2_staging 주소가 남아 있음"))
    bad = []
    for href in re.findall(r"<a\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"']", html, re.I):
        h = href.strip()
        if (not h) or h.startswith("#") or h.startswith("http://") or h.startswith("https://") \
                or h.startswith("mailto:") or h.startswith("javascript:"):
            continue
        p = h.split("#")[0].split("?")[0]
        if p not in HOME_LINK_OK:
            bad.append(href)
    if bad:
        out.append(("링크", "허용 목록 밖의 상대 링크 %d개: %s" % (len(bad), ", ".join(bad[:5]))))
    if i["assets"]:
        aj = os.path.join(os.path.dirname(os.path.abspath(ctx["path"])), "assets", "home", "app.js")
        try:
            js = open(aj, encoding="utf-8").read()
        except Exception as e:
            out.append(("3페이지 연결", "app.js 를 읽지 못함: %s" % e))
            return out
        if "home_v2_staging" in js:
            out.append(("3페이지 연결", "app.js 에 home_v2_staging 경로가 남아 있음"))
        if "'index.html' + (c && c.h" not in js:
            out.append(("3페이지 연결", "app.js 의 threePageHref 가 같은 폴더 index.html 을 열지 않음"))
        if "'owner-sample.html" not in js:
            out.append(("3페이지 연결", "app.js 의 ownerPageHref 가 owner-sample.html 을 열지 않음"))
    return out


def home_noExternal(ctx):
    html = ctx["html"]
    out = []
    for src in re.findall(r"<script\b[^>]*\bsrc\s*=\s*[\"']([^\"']+)[\"']", html, re.I):
        if not src.startswith("assets/home/"):
            out.append(("스크립트", "우리 공통 파일 밖의 스크립트를 불러옴: %s" % src[:80]))
    for href in re.findall(r"<link\b[^>]*\bhref\s*=\s*[\"']([^\"']+)[\"']", html, re.I):
        if href.startswith("http://") or href.startswith("https://") or href.startswith("//"):
            out.append(("CSS·글꼴", "바깥 CSS·글꼴을 불러옴: %s" % href[:80]))
        elif not href.startswith("assets/home/"):
            out.append(("CSS", "우리 공통 CSS 밖의 파일을 불러옴: %s" % href[:80]))
    if re.search(r"<iframe\b", html, re.I):
        out.append(("전체", "iframe 이 들어 있음"))
    if re.search(r"<img\b[^>]*\bsrc\s*=\s*[\"']https?://", html, re.I):
        out.append(("이미지", "바깥 이미지를 불러옴"))
    if "@import" in html:
        out.append(("전체", "CSS @import 가 있음"))
    return out


def home_console(ctx):
    i = ctx["info"]
    if not i["assets"]:
        return []
    out = []
    if i["console"]:
        out.append(("콘솔", "콘솔 오류 %d건: %s" % (len(i["console"]), i["console"][0][:120])))
    if i["pageerror"]:
        out.append(("페이지 오류", "pageerror %d건: %s" % (len(i["pageerror"]), i["pageerror"][0][:120])))
    return out


def home_overflow(ctx):
    i = ctx["info"]
    if (not i["assets"]) or i["overflow"] is None:
        return []
    if i["overflow"] > 2:
        return [("PC 1400", "화면이 가로로 %dpx 넘침" % i["overflow"])]
    return []


def home_data86(ctx):
    """2026-12-25 — 낙찰 86건(#bid= 86) + 낙찰 전 5건(#pre= 5) = 91건."""
    i = ctx["info"]
    if not i["assets"]:
        return []
    out = []
    if i["cases"] != 91:
        out.append(("실데이터", "낙찰 86건 + 낙찰 전 5건 = 91건이 아님 (%s건)" % i["cases"]))
    if i["casesH"] != 86:
        out.append(("3페이지 해시", "#bid= 해시가 붙은 건수가 86건이 아님 (%s건)" % i["casesH"]))
    if i.get("casesPre") != 5:
        out.append(("낙찰 전 연결", "#pre= 해시가 붙은 건수가 5건이 아님 (%s건)" % i.get("casesPre")))
    return out


def home_search(ctx):
    i = ctx["info"]
    if i["name"] != "home.html":
        return []
    out = []
    if 'href="search-result.html?sample=1"' not in ctx["html"]:
        out.append(("샘플 보기", "«샘플 보기» 링크가 search-result.html?sample=1 이 아님"))
    if not i["assets"]:
        return out
    pg = _get_page(ctx["path"])
    base = "file://" + os.path.abspath(ctx["path"])
    try:
        pg.goto(base, wait_until="load")
        pg.wait_for_timeout(200)
        with pg.expect_navigation(timeout=10000):
            pg.click("#btnSearch")
        url = pg.url
        if "search-result.html?q=" not in url:
            out.append(("검색", "«검색»을 누르면 search-result.html?q=… 로 가지 않음: %s" % url[-80:]))
    except Exception as e:
        out.append(("검색", "검색 동작을 확인하지 못함: %s" % str(e)[:120]))
    finally:
        try:
            pg.goto(base, wait_until="load")
        except Exception:
            pass
    return out


def home_result3p(ctx):
    """2026-12-25 사장님 지시(샘플 결제 시드 제거 + 분기 팝업 두 단추 깜빡임) 반영. 2026-12-25 낙찰 전 5건 추가 — 샘플 8건.
    로그인 직후 «샘플 보기» 8건은 모두 결제 전(«장바구니»·«결제하기» 8/8 · «분석 보기» 0건 · pkh_paid·pkh_saved 빈 목록) →
    «결제하기» → 32번 분기 팝업(#purposeModal.on) → «닫기» → 다시 열고 «입찰자·낙찰자» → checkout.html?k=… →
    테스트 결제 → checkout-complete.html → «바로 권리분석 3페이지 보기» → index.html#bid=… 도착 →
    검색 결과로 돌아오면 결제한 1건만 «분석 보기» 로 바뀜.
    (2026-12-24 이전 검사는 «로그인 직후 분석 보기»를 기대했는데, 그건 샘플 결제 시드 때문이었다 — 사장님 지시로 바꿈)"""
    i = ctx["info"]
    if i["name"] != "search-result.html":
        return []
    if not i["assets"]:
        return []
    out = []
    pg = _get_page(ctx["path"])
    base = "file://" + os.path.abspath(ctx["path"])
    try:
        pg.goto(base + "?sample=1", wait_until="load")
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(200)
        pg.evaluate("window.PKH && window.PKH.login && window.PKH.login('b2c')")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(300)
        st = pg.evaluate("""() => ({
            rows: document.querySelectorAll('.res-row').length,
            open: document.querySelectorAll('[data-open]').length,
            pay: document.querySelectorAll('[data-pay]').length,
            cart: document.querySelectorAll('[data-cart]').length,
            paid: (function () { try { return JSON.parse(localStorage.getItem('pkh_paid') || 'null'); } catch (e) { return 'err'; } })(),
            saved: (function () { try { return JSON.parse(localStorage.getItem('pkh_saved') || 'null'); } catch (e) { return 'err'; } })()
        })""")
        if st["rows"] != 8:
            out.append(("샘플 8건", "«샘플 보기» 결과가 8건이 아님 (%d건)" % st["rows"]))
        if st["open"] != 0:
            out.append(("결제 전", "로그인 직후 «분석 보기» 단추가 %d개 — 샘플이 이미 결제된 것으로 보임" % st["open"]))
        if st["pay"] != 8 or st["cart"] != 8:
            out.append(("결제하기", "«결제하기» %d개 · «장바구니» %d개 — 8건 모두 결제 전 단추여야 함" % (st["pay"], st["cart"])))
        if st["paid"]:
            out.append(("결제 시드", "로그인 직후 pkh_paid 가 빈 목록이 아님: %s" % (st["paid"],)))
        if st["saved"]:
            out.append(("저장 시드", "로그인 직후 pkh_saved 가 빈 목록이 아님: %s" % (st["saved"],)))
        # ① 결제하기 → 32번 분기 팝업
        pg.click("[data-pay]")
        pg.wait_for_timeout(150)
        if not pg.evaluate("document.getElementById('purposeModal').classList.contains('on')"):
            out.append(("분기 팝업", "«결제하기»를 눌러도 32번 분기 팝업(#purposeModal.on)이 뜨지 않음"))
        else:
            first_pay = pg.evaluate("document.querySelector('[data-pay]').getAttribute('data-pay')")
            # ② 닫기 동작
            pg.locator("#purposeModal [data-close-modal]").first.click()
            pg.wait_for_timeout(120)
            if pg.evaluate("document.getElementById('purposeModal').classList.contains('on')"):
                out.append(("닫기", "분기 팝업의 «닫기»가 팝업을 닫지 못함"))
            # ③ 다시 열고 «입찰자·낙찰자» → checkout.html?k=…
            pg.click("[data-pay]")
            pg.wait_for_timeout(120)
            if not pg.evaluate("document.getElementById('purposeModal').classList.contains('on')"):
                out.append(("분기 팝업", "닫은 뒤 «결제하기»를 다시 눌러도 분기 팝업이 뜨지 않음"))
            else:
                with pg.expect_navigation(timeout=15000):
                    pg.click("#purposeModal [data-go-bid]")
                if ("checkout.html?k=" + first_pay) not in pg.url:
                    out.append(("결제 화면", "«입찰자·낙찰자»가 checkout.html?k=%s 로 가지 않음: %s" % (first_pay, pg.url[-80:])))
                # ④ 테스트 결제 → 결제 완료 → 3페이지(index.html#bid=…)
                with pg.expect_navigation(timeout=15000):
                    pg.locator("[data-paydone]").first.click()
                if "checkout-complete.html?k=" not in pg.url:
                    out.append(("결제 완료", "«단건 결제하기» 뒤 checkout-complete.html 이 아님: %s" % pg.url[-80:]))
                with pg.expect_navigation(timeout=20000):
                    pg.click("#go3p")
                if "/index.html#bid=" not in pg.url:
                    out.append(("3페이지 연결", "결제 뒤 3페이지가 index.html#bid=… 가 아님: %s" % pg.url[-80:]))
        # ⑤ 검색 결과로 돌아오면 결제한 1건만 «분석 보기»
        pg.goto(base + "?sample=1", wait_until="load")
        pg.wait_for_timeout(300)
        st2 = pg.evaluate("""() => ({
            open: document.querySelectorAll('[data-open]').length,
            pay: document.querySelectorAll('[data-pay]').length
        })""")
        if st2["open"] != 1 or st2["pay"] != 7:
            out.append(("결제 후", "결제한 1건만 «분석 보기»여야 하는데 분석 보기 %d개 · 결제하기 %d개" % (st2["open"], st2["pay"])))
    except Exception as e:
        out.append(("결제·분기 흐름", "흐름을 확인하지 못함: %s" % str(e)[:120]))
    finally:
        try:
            pg.goto(base, wait_until="load")
        except Exception:
            pass
    return out


def home_purposeChoice(ctx):
    """2026-12-26(시트1 326·327행) 분기 팝업 두 단추 · «소유자·채무자» 길.
    326 — 두 단추가 깜빡이지 않는다: home.css 에 purposeBlink/@keyframes 0 · 브라우저에서 animationName == none · 0.4초 뒤에도 opacity 1 그대로.
    327 — «소유자·채무자입니다» 는 지하철 노선도로 바로 가지 않고 사건번호·고유번호 입력 화면(owner-sample.html?entry=1)으로 간다:
          href == owner-sample.html?entry=1 · 새 탭에서 #screen-entry 보임 · #screen-case 숨김 · urlopen 클래스 없음 · #q-case·#q-code 입력칸 있음."""
    i = ctx["info"]
    if i["name"] != "search-result.html":
        return []
    if not i["assets"]:
        return []
    out = []
    css_path = os.path.join(os.path.dirname(os.path.abspath(ctx["path"])), "assets", "home", "home.css")
    try:
        css = open(css_path, encoding="utf-8").read()
    except Exception as e:
        return [("분기 팝업", "home.css 를 읽지 못함: %s" % str(e)[:80])]
    if "@keyframes purposeBlink" in css or re.search(r"#purposeModal\s+\.ops\s+\.btn\s*\{[^}]*animation", css):
        out.append(("깜빡임", "home.css 에 분기 팝업 깜빡임 규칙(purposeBlink/animation)이 남아 있습니다"))
    if "@keyframes" in css:
        out.append(("깜빡임", "home.css 에 @keyframes 가 남아 있습니다"))
    pg = _get_page(ctx["path"])
    base = "file://" + os.path.abspath(ctx["path"])
    try:
        pg.emulate_media(reduced_motion="no-preference")
        pg.goto(base + "?sample=1", wait_until="load")
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(200)
        pg.evaluate("window.PKH && window.PKH.login && window.PKH.login('b2c')")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(250)
        pg.click("[data-pay]")
        pg.wait_for_timeout(150)
        if not pg.evaluate("document.getElementById('purposeModal').classList.contains('on')"):
            out.append(("분기 팝업", "분기 팝업이 열리지 않아 단추를 재지 못함"))
        else:
            a1 = pg.evaluate("""() => {
                var q = function (sel) { var el = document.querySelector(sel); if (!el) return null;
                    var s = getComputedStyle(el); return {name: s.animationName, dur: s.animationDuration, op: s.opacity}; };
                var o = document.querySelector('#purposeModal [data-ownerpage]');
                return {bid: q('#purposeModal [data-go-bid]'), owner: q('#purposeModal [data-ownerpage]'),
                        ownerHref: o ? o.getAttribute('href') : null, ownerTarget: o ? o.getAttribute('target') : null};
            }""")
            pg.wait_for_timeout(420)
            a2 = pg.evaluate("""() => {
                var g = function (sel) { var el = document.querySelector(sel); return el ? getComputedStyle(el).opacity : null; };
                return {bid: g('#purposeModal [data-go-bid]'), owner: g('#purposeModal [data-ownerpage]')};
            }""")
            for tag, key in (("입찰자·낙찰자", "bid"), ("소유자·채무자", "owner")):
                a = a1.get(key)
                if not a or a["name"] != "none":
                    out.append((tag, "분기 팝업 단추에 깜빡임이 남아 있음(animationName %s)" % (a or {}).get("name")))
                if a and (a.get("op") != "1" or a2.get(key) != "1"):
                    out.append((tag, "분기 팝업 단추가 가만히 있지 않음(opacity %s → %s)" % (a.get("op"), a2.get(key))))
            if a1.get("ownerHref") != "owner-sample.html?entry=1":
                out.append(("소유자 연결", "«소유자·채무자» 단추 href 가 owner-sample.html?entry=1 이 아님: %s" % a1.get("ownerHref")))
            try:
                with pg.expect_popup(timeout=15000) as pi:
                    pg.click("#purposeModal [data-ownerpage]")
                pop = pi.value
                pop.wait_for_load_state("load", timeout=20000)
                pop.wait_for_timeout(300)
                st = pop.evaluate(r"""() => {
                    var e = document.getElementById('screen-entry'), c = document.getElementById('screen-case');
                    return {url: location.href, cls: document.documentElement.className,
                            entryHidden: e ? e.hidden : null, caseHidden: c ? c.hidden : null,
                            hasCase: !!document.getElementById('q-case'), hasCode: !!document.getElementById('q-code'),
                            entryTxt: e ? String(e.innerText || '').replace(/\s+/g, ' ').slice(0, 120) : ''};
                }""")
                try: pop.close()
                except Exception: pass
                if "/owner-sample.html" not in st.get("url", ""):
                    out.append(("소유자 연결", "«소유자·채무자»가 owner-sample.html 을 열지 않음: %s" % st.get("url", "")[-80:]))
                if st.get("entryHidden") is not False or st.get("caseHidden") is not True:
                    out.append(("소유자 입력 화면", "«소유자·채무자»가 사건번호·고유번호 입력 화면(#screen-entry)이 아니라 다른 화면을 열었습니다(entry hidden=%s · case hidden=%s)" % (st.get("entryHidden"), st.get("caseHidden"))))
                if "urlopen" in (st.get("cls") or ""):
                    out.append(("소유자 입력 화면", "«소유자·채무자» 화면이 urlopen(사건 자동 열림) 상태로 열렸습니다"))
                if not (st.get("hasCase") and st.get("hasCode")):
                    out.append(("소유자 입력 화면", "사건번호·고유번호 입력칸(#q-case·#q-code)이 없습니다"))
                if "사건번호" not in (st.get("entryTxt") or "") or "고유번호" not in (st.get("entryTxt") or ""):
                    out.append(("소유자 입력 화면", "입력 화면 안내에 사건번호·고유번호가 보이지 않습니다: %s" % st.get("entryTxt")))
            except Exception as e:
                out.append(("소유자 연결", "«소유자·채무자» 새 탭을 확인하지 못함: %s" % str(e)[:100]))
            try:
                pg.keyboard.press("Escape")
            except Exception:
                pass
    except Exception as e:
        out.append(("분기 팝업", "확인하지 못함: %s" % str(e)[:120]))
    finally:
        try:
            pg.goto(base, wait_until="load")
        except Exception:
            pass
    return out


def home_topbarRight(ctx):
    """2026-12-26(시트1 328행) 로그인 뒤 상단 바 «홍길동 님 | 마이페이지 | 로그아웃»이 왼쪽 끝이 아니라 오른쪽 끝에 붙는다
    (.topbar justify-content flex-end · .toplinks 오른쪽 끝 == 화면너비-26 ±6 · 왼쪽 절반보다 오른쪽)."""
    i = ctx["info"]
    if i["name"] != "home.html":
        return []
    if not i["assets"]:
        return []
    out = []
    pg = _get_page(ctx["path"])
    base = "file://" + os.path.abspath(ctx["path"])
    try:
        pg.goto(base, wait_until="load")
        pg.evaluate("() => { try { localStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(150)
        pg.evaluate("window.PKH && window.PKH.login && window.PKH.login('b2c')")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(250)
        r = pg.evaluate(r"""() => {
            var t = document.querySelector('.toplinks'), tb = document.querySelector('.topbar');
            if (!t || !tb) return null;
            var b = t.getBoundingClientRect();
            return {txt: String(t.innerText || '').replace(/\s+/g, ' ').trim(), left: b.left, right: b.right,
                    vw: window.innerWidth, jc: getComputedStyle(tb).justifyContent};
        }""")
        if not r:
            out.append(("위 막대", "홈 첫 화면에 상단 바(.toplinks)가 없습니다"))
        else:
            if "홍길동" not in r["txt"] or "마이페이지" not in r["txt"] or "로그아웃" not in r["txt"]:
                out.append(("위 막대", "로그인 상단 바 글씨가 «홍길동 님 | 마이페이지 | 로그아웃»이 아닙니다: «%s»" % r["txt"][:60]))
            if not (r["left"] > r["vw"] * 0.5) or abs(r["right"] - (r["vw"] - 26)) > 6:
                out.append(("오른쪽 끝", "로그인 상단 바가 오른쪽 끝이 아닙니다(왼쪽 %.0f · 오른쪽 %.0f · 화면 %d · justify %s)" % (r["left"], r["right"], r["vw"], r["jc"])))
    except Exception as e:
        out.append(("위 막대", "확인하지 못함: %s" % str(e)[:120]))
    finally:
        try:
            pg.goto(base, wait_until="load")
        except Exception:
            pass
    return out


def home_signupReturn(ctx):
    """2026-12-26(시트1 409행) — 비회원이 검색 결과에서 «결제하기» → 로그인 → 회원가입 → 약관 동의 → 가입 완료 뒤
    «사건번호 검색하기»(#goAfterSignup)가 홈이 아니라 원래 검색 결과 화면으로 돌아간다(직전 목적지 sessionStorage pkh_next).
    저장값이 없으면 home.html."""
    i = ctx["info"]
    if i["name"] != "search-result.html":
        return []
    if not i["assets"]:
        return []
    out = []
    pg = _get_page(ctx["path"])
    base = "file://" + os.path.abspath(ctx["path"])
    q = "수원지방법원 2025타경58652"
    try:
        pg.goto(base + "?q=" + q, wait_until="load")
        pg.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(250)
        if pg.evaluate("document.querySelectorAll('.res-row').length") != 1:
            return [("검색 결과", "비회원 검색 결과가 1건이 아님")]
        with pg.expect_navigation(timeout=15000):
            pg.click("[data-pay]")
        if "login.html?next=" not in pg.url:
            out.append(("로그인 이동", "비회원 «결제하기»가 login.html?next=… 로 가지 않음: %s" % pg.url[-80:]))
        nx = pg.evaluate("() => { try { return sessionStorage.getItem('pkh_next') || ''; } catch (e) { return ''; } }")
        if "search-result.html?q=" not in nx:
            out.append(("목적지 저장", "직전 목적지가 sessionStorage(pkh_next)에 저장되지 않았습니다: «%s»" % nx))
        href = pg.evaluate("() => { var a = Array.from(document.querySelectorAll('a')).find(function (x) { return (x.getAttribute('href') || '').indexOf('signup.html') === 0; }); return a ? a.getAttribute('href') : ''; }")
        if "signup.html?next=" not in href:
            out.append(("회원가입 링크", "로그인 화면의 «회원가입» 링크가 next 를 이어 나르지 않음: %s" % href))
        with pg.expect_navigation(timeout=15000):
            pg.click("a[href^='signup.html']")
        if "signup.html?next=" not in pg.url:
            out.append(("회원가입", "회원가입 화면으로 이동하지 못함: %s" % pg.url[-80:]))
        with pg.expect_navigation(timeout=15000):
            pg.click("#signupForm button[type=submit]")
        if "terms-agree.html?next=" not in pg.url:
            out.append(("약관 동의", "약관 동의 화면으로 next 가 이어지지 않음: %s" % pg.url[-80:]))
        with pg.expect_navigation(timeout=15000):
            pg.click("#termsForm button[type=submit]")
        if "signup-complete.html" not in pg.url:
            out.append(("가입 완료", "가입 완료 화면이 아님: %s" % pg.url[-80:]))
        pg.wait_for_timeout(200)
        go = pg.evaluate("() => { var a = document.getElementById('goAfterSignup'); return a ? a.getAttribute('href') : null; }")
        if go is None:
            out.append(("가입 완료", "«사건번호 검색하기» 단추(#goAfterSignup)가 없습니다"))
        elif "search-result.html?q=" not in go:
            out.append(("가입 완료", "«사건번호 검색하기»가 원래 검색 결과가 아니라 «%s» 로 갑니다" % go))
        else:
            with pg.expect_navigation(timeout=15000):
                pg.click("#goAfterSignup")
            if "search-result.html?q=" not in pg.url:
                out.append(("돌아가기", "«사건번호 검색하기»가 검색 결과로 돌아가지 못함: %s" % pg.url[-80:]))
            elif pg.evaluate("document.querySelectorAll('.res-row').length") != 1:
                out.append(("돌아가기", "돌아간 검색 결과 화면에 사건이 1건 보이지 않음"))
            if pg.evaluate("(window.PKH && window.PKH.user && window.PKH.user()) ? 1 : 0") != 1:
                out.append(("로그인 유지", "회원가입 뒤 로그인 상태가 아닙니다"))
        pg.goto("file://" + os.path.abspath(os.path.join(os.path.dirname(ctx["path"]), "signup-complete.html")), wait_until="load")
        pg.evaluate("() => { try { sessionStorage.clear(); } catch (e) {} }")
        pg.reload(wait_until="load")
        pg.wait_for_timeout(200)
        go2 = pg.evaluate("() => { var a = document.getElementById('goAfterSignup'); return a ? a.getAttribute('href') : null; }")
        if go2 != "home.html":
            out.append(("저장값 없음", "직전 목적지가 없을 때 «사건번호 검색하기»가 home.html 이 아님: %s" % go2))
    except Exception as e:
        out.append(("회원가입 복귀", "흐름을 확인하지 못함: %s" % str(e)[:120]))
    finally:
        try:
            pg.evaluate("() => { try { localStorage.clear(); sessionStorage.clear(); } catch (e) {} }")
            pg.goto(base, wait_until="load")
        except Exception:
            pass
    return out


# ── 2026-12-29 문지기 3종 잠금장치 ③ — 점유자(임차인) 현황 표 «확정 양식 버전 자물쇠» ──
#   사장님 지시 #120459 · 시트1 324행 · 대장 items/점유자표_확정.json
#   index.html 의 표식(data-ten-form="…")이 대장의 «확정버전»과 다르면 차단한다.
#   · 지금은 «반영상태: 대기»(12-25 v2 확정 양식이 아직 본화면에 안 들어감)라서
#     표식이 없어도 경고만 남기고 통과시킨다 — 지금 «무조건 차단»으로 넣으면 index.html 을
#     건드리는 모든 push 와 GitHub Actions «Gate Check»(ci_full_sweep)가 즉시 실패한다.
#   · «반영상태»가 «반영»이 되거나 화면 표식이 «확정버전»과 다르면 그때부터 차단(exit 1).
def search_tenFormLock_261229(ctx):
    """점유자(임차인) 현황 표 확정 양식 버전 자물쇠 (2026-12-29 사장님 지시 #120459).

    대장: items/점유자표_확정.json (확정버전·반영상태·현재본화면버전)
    표식: index.html 의 data-ten-form="…"
      ⓐ 표식 == 확정버전 → 통과
      ⓑ 표식 없음 + 반영상태 == «대기» → 경고만(통과) — v2 미반영 동안 기존 운영·CI 보호
      ⓒ 표식 != 확정버전, 또는 반영상태 != «대기» 인데 표식 없음 → 차단
      ⓓ 대장 파일이 없거나 깨짐 → 차단(확인할 수 없으면 안 올린다)
    """
    import re as _re
    path = ctx["path"]
    try:
        raw = open(path, encoding="utf-8", errors="ignore").read()
    except Exception as e:
        return [("표식", "index.html 을 읽지 못해 확정 양식 버전을 확인하지 못했습니다: %s" % str(e)[:80])]
    cands = [os.path.join(os.path.dirname(os.path.abspath(path)), "items", "점유자표_확정.json"),
             os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "items", "점유자표_확정.json")]
    led = None
    for f in cands:
        if os.path.exists(f):
            try:
                led = json.load(open(f, encoding="utf-8"))
            except Exception:
                led = None
            break
    if not isinstance(led, dict) or not led.get("확정버전"):
        return [("대장", "확정 양식 대장(items/점유자표_확정.json)이 없거나 «확정버전»이 비어 있습니다 — 버전 자물쇠를 확인할 수 없어 차단합니다")]
    want = str(led.get("확정버전")).strip()
    state = str(led.get("반영상태") or "").strip()
    cur = str(led.get("현재본화면버전") or "").strip() or "?"
    m = _re.search(r'data-ten-form\s*=\s*["\']([^"\']+)["\']', raw)
    got = m.group(1).strip() if m else None
    if got == want:
        _note(ctx, "확정 양식 버전 자물쇠: 확정 %s == index.html 표식 data-ten-form=\"%s\" — 일치" % (want, got))
        return []
    if got is None and state == "대기":
        _note(ctx, "확정 양식 버전 자물쇠: 확정 %s · index.html 표식 data-ten-form 없음(현재본화면버전 %s) · 반영상태 대기 → 경고만(차단 아님). 12-25 v2 본화면 반영 뒤 표식을 넣고 대장의 반영상태를 «반영»으로 바꾸면 그때부터 다르면 차단" % (want, cur))
        return []
    if got is None:
        return [("표식 없음", "확정 양식 버전 자물쇠 차단 — 대장 확정버전 %s 인데 index.html 에 data-ten-form 표식이 없습니다(반영상태 %s · 현재본화면버전 %s). 확정 양식을 본화면에 반영하고 표식을 넣거나, 대장의 반영상태를 «대기»로 맞추십시오" % (want, state or "?", cur))]
    return [("표식 불일치", "확정 양식 버전 자물쇠 차단 — 대장 확정버전 %s · index.html 표식 data-ten-form=\"%s\" (반영상태 %s) — 확정 양식과 다릅니다" % (want, got, state or "?"))]


FUNCS.update({
    "home_doc": (home_doc, True),
    "home_noBadge": (home_noBadge, True),
    "home_links": (home_links, True),
    "home_noExternal": (home_noExternal, True),
    "home_console": (home_console, True),
    "home_overflow": (home_overflow, True),
    "home_data86": (home_data86, True),
    "home_search": (home_search, True),
    "home_result3p": (home_result3p, True),
    "home_purposeChoice": (home_purposeChoice, True),
    "home_topbarRight": (home_topbarRight, True),
    "home_signupReturn": (home_signupReturn, True),
    "search_3pClaim261226": (search_3pClaim261226, True),
    "search_tenFormLock_261229": (search_tenFormLock_261229, True),
})


def run(items_path, target, only_from=None, only_to=None):
    spec = json.load(open(items_path, encoding="utf-8"))
    if not os.path.exists(target):
        print("파일 없음:", target)
        return 2
    # 공휴일 대체 표 점검 — 어긋나거나 해가 지났으면 이 검사에서 알린다(dm_holidayDate 는 차단).
    for _msg in _holidayTableIssues():
        print("  ⚠ 공휴일 대체 표: " + _msg)
    if spec.get("대상") == "proof_pdf":
        ctx = {"path": target, "items": [], "groups": {}}
    elif spec.get("대상") == "dm_fixed_html":
        ctx = load_fixed_dm(target)
    elif spec.get("대상") == "adm_lock_html":
        ctx = load_adm_lock(target)
    elif spec.get("대상") == "dm_pre_html":
        ctx = load_pre(target)
    elif spec.get("대상") == "owner_html":
        ctx = load_owner(target)
    elif spec.get("대상") == "search_html":
        ctx = load_search(target)
    elif spec.get("대상") == "registry_html":
        ctx = load_registry(target)
    elif spec.get("대상") == "report4p_html":
        ctx = load_report4p(target)
    elif spec.get("대상") == "word_docx":
        ctx = load_word(target)
    elif spec.get("대상") == "pf_html":
        ctx = load_pf(target)
    elif spec.get("대상") == "env_html":
        ctx = load_env(target)
    elif spec.get("대상") == "objection_hwp":
        ctx = load_objection(target)
    elif spec.get("대상") == "bid_raw_json":
        ctx = load_bid_raw(target)
    elif spec.get("대상") == "pre_raw_json":
        ctx = load_pre_raw(target)
    elif spec.get("대상") == "worklist_json":
        ctx = load_worklist(target)
    elif spec.get("대상") == "pf_dm_list":
        ctx = load_pf_list(target)
    elif spec.get("대상") == "contact_list_txt":
        ctx = load_contact_list(target)
    elif spec.get("대상") == "qna_html":
        ctx = load_qna(target)
    elif spec.get("대상") == "faq_html":
        ctx = load_faq(target)
    elif spec.get("대상") == "home_html":
        ctx = load_home(target)
    elif spec.get("대상") == "reauction_index":
        ctx = load_reauction(target)
    elif spec.get("대상") == "led_dash_html":
        ctx = load_led(target)
    elif spec.get("대상") == "print_archive":
        ctx = load_print_archive(target)
    else:
        ctx = load_dm(target)
    blocked, warned = [], []
    all_items = spec["항목"]
    picked = [it for it in all_items
              if (only_from is None or it["번호"] >= only_from)
              and (only_to is None or it["번호"] <= only_to)]
    if (only_from is not None or only_to is not None) and not picked:
        print("구간에 해당하는 항목이 없습니다: --from %s --to %s (전체 번호 %s~%s)"
              % (only_from, only_to, all_items[0]["번호"], all_items[-1]["번호"]))
        return 2
    try:
        for it in picked:
            name = it["검사"]
            fn, is_block = FUNCS.get(name, (None, it.get("차단", True)))
            if fn is None:
                continue
            for date, msg in fn(ctx):
                line = "%s %s" % (date, msg)
                if it.get("차단", is_block) and date not in PAST:
                    blocked.append((it["번호"], it["이름"], line))
                else:
                    warned.append((it["번호"], it["이름"], line))
    finally:
        _close_eval_cache()
    print("=" * 70)
    print("검사:", spec.get("작업", items_path), "|", os.path.basename(target),
          "| 날짜", len(ctx["groups"]), "| 건수", sum(len(v) for v in ctx["groups"].values()))
    if len(picked) != len(all_items) or QUICK:
        print("  검사 항목: %d개 / 전체 %d개 (번호 %s~%s) | 모드 %s"
              % (len(picked), len(all_items), picked[0]["번호"], picked[-1]["번호"],
                 "quick" if QUICK else "full"))
    print("=" * 70)
    for _n in (ctx.get("_notes") or []):
        print("  · " + _n)
    for no, nm, line in warned:
        print("  · 경고 [%s] %s" % (nm, line))
    if blocked:
        print("\n차단 %d가지:" % len(blocked))
        for no, nm, line in blocked:
            print("  ✗ [%s] %s" % (nm, line))
        print("  (검사 항목 %d/%d · 번호 %s~%s · 모드 %s)"
              % (len(picked), len(all_items), picked[0]["번호"], picked[-1]["번호"],
                 "quick" if QUICK else "full"))
        return 1
    print("통과 — 차단 0건")
    print("  검사 항목 %d/%d · 번호 %s~%s · 모드 %s"
          % (len(picked), len(all_items), picked[0]["번호"], picked[-1]["번호"],
             "quick" if QUICK else "full"))
    return 0




def log_result(path, spec, rc):
    """검사를 돌린 사실을 남긴다 — 나중에 «검사 없이 나간 파일»을 가려내기 위해"""
    import hashlib
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        h = hashlib.md5(open(path, "rb").read()).hexdigest()[:12]
        rec = {
            "time": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "file": os.path.basename(path),
            "md5": h,
            "spec": os.path.basename(spec) if spec else "",
            "rc": rc,
        }
        with open(os.path.join(LOG_DIR, "gate_log.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass


# ── 파일 이름 → 검사 표 (2026-12-14) ───────────────────────────────────────────
#  «무엇이 나가나»를 파일 이름만 보고 가려낸다. 새 종류가 생겼는데 표가 없으면 막는다.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ITEMS_DIR = os.path.join(_ROOT, "items")
LOG_DIR = os.path.join(_ROOT, "work_gate")

TABLES = [
    ("등기미등기_매각제외_미리보기", "items/preview_o56.json"),
    ("견본_", "items/proof.json"),
    ("DM발송_낙찰용_", "items/bid.json"),
    ("DM발송_경매개시일용_", "items/pre.json"),
    ("DM발송_", "items/bid.json"),
    ("owner-sample", "items/owner.json"),
    ("registry-sample", "items/registry.json"),
    ("4p-sample", "items/report4p.json"),
    #  우편물 고정 URL — 암호로 잠근 화면 (2026-12-17 사장님 허락)
    ("dm-bid", "items/dm_fixed.json"),
    ("dm-pre", "items/dm_fixed.json"),
    #  사장님 전용 암호 잠금 관리자 페이지 — 암호로 잠근 화면 (2026-12-21)
    ("adm-9k4m2x", "items/adm_lock.json"),
    ("policy-fund-envelope", "items/envelope.json"),
    ("policy-fund-b2b", "items/policy.json"),
    #  LED 자동차 계기판 샘플 (2026-12-18 사장님 «계기판 샘플 하나 작업 시작해»)
    ("LED_자동차_계기판", "items/led_dash.json"),
    ("index", "items/search.json"),
    ("낙찰목록", "items/word_list.json"),
    ("이의신청", "items/objection.json"),
    ("공탁서", "items/objection.json"),
    ("즉시항고", "items/objection.json"),
    ("worklist_bid_", "items/usage_guard.json"),
    ("worklist_open_", "items/usage_guard.json"),
    ("dump_bid_", "items/bid_raw.json"),
    ("dump_2026", "items/bid_raw.json"),
    ("pre_raw", "items/pre_raw.json"),
    ("정책자금_DM명단", "items/pf_dm_list.json"),
    ("pf_dm_list", "items/pf_dm_list.json"),
    ("연락처추출_20", "items/contact_list.json"),
    ("연락처추출_6-", "items/contact_list.json"),
    ("질의응답", "items/qna.json"),
    ("faq.html", "items/faq.json"),
    #  홈페이지 31장 HTML 16장 (2026-12-24 pv-deploy/ 맨 위 배치 · 사장님 #108653 «올려» 승인)
    ("home.html", "items/home.json"),
    ("search-result.html", "items/home.json"),
    ("login.html", "items/home.json"),
    ("signup.html", "items/home.json"),
    ("terms-agree.html", "items/home.json"),
    ("signup-complete.html", "items/home.json"),
    ("find-id.html", "items/home.json"),
    ("find-pw.html", "items/home.json"),
    ("reset-pw.html", "items/home.json"),
    ("reset-pw-complete.html", "items/home.json"),
    ("legal.html", "items/home.json"),
    ("checkout.html", "items/home.json"),
    ("checkout-complete.html", "items/home.json"),
    ("mypage-b2c.html", "items/home.json"),
    ("mypage-b2b.html", "items/home.json"),
    ("leave-complete.html", "items/home.json"),
    ("재경매색인", "items/reauction_index.json"),
    ("영구색인", "items/print_archive.json"),
]

#  검사 대상으로 보는 확장자 — 이것이면 반드시 표가 있어야 한다(표 없으면 금지)
DELIVER_EXT = (".html", ".docx", ".hwpx", ".hwp", ".pdf")


def pick_table(path):
    name = os.path.basename(path)
    for key, spec in TABLES:
        if key in name:
            # 계기판 표는 HTML 화면만 잰다 — 같은 이름이 붙은 검수 그림(PNG)까지 HTML로 읽으면 막힌다
            if spec.endswith("led_dash.json") and not path.lower().endswith((".html", ".htm")):
                return None
            return spec
    return None


def auto_check(path):
    """파일 이름으로 표를 골라 검사. 표가 없으면 차단(3)."""
    spec = pick_table(path)
    if spec is not None:
        spec = os.path.join(ITEMS_DIR, os.path.basename(spec))
    if spec is None:
        if path.lower().endswith(DELIVER_EXT):
            print("=" * 70)
            print("차단 — «%s» 에 맞는 검사 표가 없습니다." % os.path.basename(path))
            print("  나가는 파일인데 표가 없으면 통과시킬 수 없습니다.")
            print("  items/ 에 표를 만들고 TABLES 에 이름 규칙을 넣은 뒤 다시 돌리십시오.")
            print("=" * 70)
            log_result(path, None, 3)
            return 3
        print("건너뜀 — %s (나가는 파일 종류가 아님)" % os.path.basename(path))
        return 0
    if not os.path.exists(spec):
        print("차단 — 표 파일이 없습니다: %s" % spec)
        log_result(path, spec, 3)
        return 3
    rc = run(spec, path)
    log_result(path, spec, rc)
    return rc


def sweep(paths):
    """폴더·파일 여러 개를 한 번에. 하나라도 막히면 1."""
    bad = []
    n = 0
    for root in paths:
        if os.path.isfile(root):
            files = [root]
        else:
            files = []
            for base, dirs, fs in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("node_modules", "__pycache__", "tmp")]
                for f in fs:
                    if f.lower().endswith(DELIVER_EXT):
                        files.append(os.path.join(base, f))
        #  예전 판·백업은 건너뛴다 — 지금 나갈 한 벌만 잰다
        def _ver(f):
            m = re.search(r"_v(\d+)", os.path.basename(f))
            return int(m.group(1)) if m else -1
        keep = {}
        for f in files:
            b = os.path.basename(f)
            if "-before-" in b or re.search(r"-v\d+\.html$", b):
                continue
            stem = re.sub(r"_v\d+", "", b)
            if stem not in keep or _ver(f) > _ver(keep[stem]):
                keep[stem] = f
        for f in sorted(keep.values()):
            n += 1
            rc = auto_check(f)
            if rc != 0:
                bad.append((f, rc))
    print("\n" + "=" * 70)
    print("전체 %d개 중 막힘 %d개" % (n, len(bad)))
    for f, rc in bad:
        print("  ✗ %s (종료 %d)" % (f, rc))
    return 1 if bad else 0


def ci_full_sweep(skip=None):
    """GitHub Actions «창고 전체 검사» (사장님 결정 2026-12-24 23:49).

    pre-push 는 이제 «바뀐 파일+연결 파일»만 잰다. 화면·문서가 26개가 되면서 전부 순차 검사는
    300초를 넘어 push 자체가 끝나지 않았기 때문이다. 그래서 전체 26개 검사는 GitHub 서버에서
    도는 gate-check.yml 이 맡는다 — 그 워크플로는 7개 화면만 부르므로, GITHUB_ACTIONS 안에서
    gate.py 가 돌 때 첫 화면(index.html) 차례에 나가는 화면·문서 전부를 이어서 잰다.
    거르는 규칙은 pre-push 와 똑같다: tools·.github 와 옛 판(-before-, -vNN.html)만 뺀다.
    """
    names = []
    try:
        out = subprocess.check_output(["git", "ls-tree", "-r", "--name-only", "HEAD"], text=True)
        names = [x for x in out.splitlines() if x.strip()]
    except Exception as e:
        print("ci_full_sweep: git 목록을 읽지 못했습니다 — %s" % e)
    files = []
    for f in names:
        if not f.lower().endswith(DELIVER_EXT):
            continue
        if f.startswith("tools/") or f.startswith(".github/"):
            continue
        b = os.path.basename(f)
        if "-before-" in b or re.search(r"-v\d+\.html$", b):
            continue
        files.append(f)
    if not files:
        print("ci_full_sweep: 검사할 화면·문서가 없습니다 — 차단")
        return 1
    bad = []
    n = 0
    for f in sorted(files):
        if skip and f == skip:
            continue
        n += 1
        if not os.path.exists(f):
            print("🔴 없음: %s" % f)
            bad.append((f, 2))
            continue
        rc = auto_check(f)
        if rc != 0:
            bad.append((f, rc))
    print("\n" + "=" * 70)
    print("GitHub 창고 전체 검사 — %d개 중 막힘 %d개 (전체 목록 %d개 · 앞 화면 %s 는 워크플로가 직접 잼)" % (n, len(bad), len(files), skip or "-"))
    for f, rc in bad:
        print("  ✗ %s (종료 %d)" % (f, rc))
    return 1 if bad else 0


def _parse_flags(args):
    """옵션을 떼어 낸다 — (남은 인자, quick, from, to). 2026-12-28 R5.

    --quick 평소(무거운 전수 검사는 표본·1회) / --full 전수(기본값과 같음)
    --from N --to M  항목표 번호 N~M(양끝 포함)만 실행 — 종전 tmp/pre1223/gate_chunk.py 를 대신한다.
    """
    rest, quick, only_from, only_to = [], False, None, None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--quick":
            quick = True
        elif a == "--full":
            quick = False
        elif a in ("--from", "--to"):
            if i + 1 >= len(args):
                print("%s 뒤에 번호가 필요합니다." % a)
                sys.exit(2)
            try:
                v = int(args[i + 1])
            except ValueError:
                print("%s 값은 숫자여야 합니다: %r" % (a, args[i + 1]))
                sys.exit(2)
            if v < 1:
                print("%s 값은 1 이상이어야 합니다: %d" % (a, v))
                sys.exit(2)
            if a == "--from":
                only_from = v
            else:
                only_to = v
            i += 1
        elif a.startswith("--") and a not in ("--auto", "--sweep", "--help"):
            print("알 수 없는 옵션: %s" % a)
            sys.exit(2)
        else:
            rest.append(a)
        i += 1
    if only_from is not None and only_to is not None and only_from > only_to:
        print("--from %d 가 --to %d 보다 큽니다." % (only_from, only_to))
        sys.exit(2)
    return rest, quick, only_from, only_to


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--holiday-check":
        sys.exit(holidayTableSelfcheck())
    if not args or args[0] in ("-h", "--help"):
        print(__doc__)
        sys.exit(2)
    rest, quick, only_from, only_to = _parse_flags(args)
    QUICK = quick
    if not rest:
        print(__doc__)
        sys.exit(2)
    if rest[0] == "--auto":
        if len(rest) < 2:
            print(__doc__)
            sys.exit(2)
        rc = auto_check(rest[1])
        if rc != 0:
            sys.exit(rc)
        # GitHub Actions — 워크플로(gate-check.yml)가 7개 화면만 부르므로, 첫 화면 차례에 전체 26개를 잇달아 잰다.
        if os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GATE_CI_SWEEP") != "1":
            marker = os.path.join(tempfile.gettempdir(), "pv_gate_ci_sweep_done")
            first = ["index.html", "owner-sample.html", "policy-fund-b2b.html", "registry-sample.html", "4p-sample.html", "dm-bid.html", "dm-pre.html"]
            me = os.path.basename(rest[1])
            if os.path.exists(marker):
                sys.exit(0)
            if me == first[0]:
                os.environ["GATE_CI_SWEEP"] = "1"
                rc2 = ci_full_sweep(skip=me)
                if rc2 != 0:
                    sys.exit(rc2)
                try:
                    open(marker, "w").write("done")
                except Exception:
                    pass
        sys.exit(0)
    if rest[0] == "--sweep":
        sys.exit(sweep(rest[1:]))
    if len(rest) < 2:
        print(__doc__)
        sys.exit(2)
    sys.exit(run(rest[0], rest[1], only_from, only_to))
