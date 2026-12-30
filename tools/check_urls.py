# -*- coding: utf-8 -*-
"""웹 주소 검수 장치 — 정본. 이 파일 하나뿐이며, 워크스페이스 tools/check_urls.py 는 이 파일을 부르는 껍데기다.

  python3 tools/check_urls.py                        # 대장에 적힌 실제 주소(인터넷)로 검사
  python3 tools/check_urls.py --origin http://127.0.0.1:8971   # 주소의 호스트만 바꿔 로컬 시험
  python3 tools/check_urls.py --local                # 배포 전(인터넷 없이) 저장소 안 파일을 직접 검사
  python3 tools/check_urls.py --local --root ../pv-deploy
  python3 tools/check_urls.py --ledger 다른대장.json            # 다른 대장(정책자금 사이트 등)
  python3 tools/check_urls.py --only memo-index --verbose

규칙
 · 하나라도 어긋나면(필수 항목) 종료 코드 1. 어긋난 줄은 «FAIL» 로 한 줄씩 찍는다.
 · required=false 인 항목이 아직 없으면 «대기(⏳)» 로만 알리고 종료 코드에는 넣지 않는다.
 · 대장은 주소마다 ① 응답 코드 ② <title> ③ 버전 표기 ④ 필수 요소 개수 ⑤ 있으면 안 되는 것 을 적는다.
 · --local 은 네트워크를 쓰지 않는다. 그래서 pre-push 훅(푸시 직전)과 GitHub Actions 첫 단계에서도 돌 수 있다.
   검사 항목은 아래 LOCAL_DEF 이며, 대장의 "local" 칸으로 일부만 바꿀 수 있다.
"""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
DEF_LEDGER = os.path.join(HERE, 'url-ledger.json')
UA = 'Mozilla/5.0 (pickle url checker)'

# ---------- 배포 전(--local) 검사 규칙 ----------
#  사장님 지시(2026-12-10): «미리보기 iframe 안에 옛 화면을 srcdoc 로 복사해 두면 파일을 고쳐도 화면이 안 바뀐다.
#  그래서 배포 전에 ① srcdoc 0곳 ② 파일을 직접 부름 ③ 남색 v48 ④ 두 파일 버전 일치 ⑤ 부르는 파일이 실제로 있음 을 본다.»
#  사장님 결정(2026-12-10 ③): 이름표(«소유자·채무자 화면 v48»)에서 버전 숫자를 뻈다.
#  → ④ 의 대조값은 «사이트 전체 버전 표기(전체 통합 프로토타입 vNN)» 로 읽고, 이름표에 버전 숫자가 남아 있으면(⑤-b) 막는다.
#  사장님 지시(2026-12-10 v51): srcdoc 복사본을 «모든» iframe 에서 걷어낸다 — 소유자 화면뿐 아니라 «등기부등본 보기»(registry_sample_frame)까지.
#  → ② srcdoc 0곳은 index.html 안 모든 iframe 을 본다. ⑥ 등기부등본 틀은 registry-sample.html 을 직접 부르고, 그 파일이 저장소에 있으며
#     지금 화면의 내용(🟡 확인 필요 3대 경로 구역 = class="guide3")을 잃지 않았는지까지 본다(옛 33,272바이트 판본으로 되돌아가는 것을 막는 장치).
LOCAL_DEF = {
    'index': 'index.html',
    'owner': 'owner-sample.html',
    'frame_id': 'owner_sample_frame',
    'frame_src': 'owner-sample.html',
    'registry': 'registry-sample.html',
    'reg_frame_id': 'registry_sample_frame',
    'reg_frame_src': 'registry-sample.html',
    'registry_min_bytes': 20000,
    # 2026-12-10 밤: registry-sample.html 의 CSS·JS 주석을 0으로 지우면서 «v22 덧씌움» 글자(주석)가 사라졌다.
    #   그래서 같은 뜻을 «코드»로 본다 — v22 ③의 표 머리 상단 고정(position: -webkit-sticky).
    'registry_markers': ['class="guide3"', 'position: -webkit-sticky'],
    'navy': '#0F1B2D',
    # 2026-12-10 밤 주석 제거로 4번째이던 «주석 안 #0F1B2D» 가 사라져 코드 실측이 3곳이다(규칙의 뜻: 남색 바탕이 코드에 살아 있는가).
    'navy_min': 3,
    'require_version_match': True,
}


# ---------- 받아 오기 ----------
def fetch(url, timeout=60):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Cache-Control': 'no-cache'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            return r.status, body
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b''
        return e.code, body
    except Exception as e:                      # 연결 실패·시간 초과
        return None, str(e).encode('utf-8')


def decode(body):
    for enc in ('utf-8', 'cp949', 'euc-kr'):
        try:
            return body.decode(enc)
        except Exception:
            continue
    return body.decode('utf-8', 'replace')


# ---------- 대장 읽기 ----------
def load_ledger(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print('대장을 읽지 못했습니다 — %s: %s' % (path, e))
        return None


# =====================================================================
#  배포 전 검사 (--local) — 인터넷 없이 저장소 안 파일만 읽는다
# =====================================================================
WANT_TAGS = ('iframe', 'script', 'img', 'source', 'video', 'audio', 'embed', 'link', 'a')


class _TagScan(HTMLParser):
    """태그와 속성만 뽑는다. srcdoc 안의 글(또 다른 HTML)은 «글»이라 태그로 세지 않는다."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []                 # [(tag, [(attr, value), ...]), ...]

    def handle_starttag(self, tag, attrs):
        if tag.lower() in WANT_TAGS:
            self.tags.append((tag.lower(), [(k.lower(), '' if v is None else v) for k, v in attrs]))

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)


def _attrs(pairs):
    d = {}
    for k, v in pairs:
        d.setdefault(k, v)              # 같은 속성이 두 번이면 첫 값
    return d


def _has_attr(pairs, name):
    return any(k == name for k, _ in pairs)


OWNER_LABEL = r'소유자\s*[·ㆍ\.]?\s*채무자\s*화면'
# 이름표(화면 이름) 바로 뒤에 버전 숫자가 붙은 꼴 — «소유자·채무자 화면 v48», «소유자·채무자 화면 (v48 · …)»
LABEL_VERSION = OWNER_LABEL + r'\s*(?:\(\s*|\[\s*|[가-힣]{0,4}\s*)v(\d{1,3})'


def _strip_comments(text):
    """주석을 지운다 — 지난 이력에 남은 옛 이름표(«소유자·채무자 화면 v38»)는 검사 대상이 아니다.
    HTML 주석 <!-- --> 와 CSS/JS 덩어리 주석 /* */ 를 지운다."""
    text = re.sub(r'<!--.*?-->', '', text, flags=re.S)
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    return text


def _owner_own_version(text):
    """owner-sample.html 이 스스로 적은 최신 버전 번호 (v48 (2026-12-10) 같은 꼴).

    2026-12-10 밤 «CSS·JS 주석 0» 작업 뒤로는 버전을 <meta name="pv-version"> 로 적는다
    (예전에는 CSS 주석 안에 적었는데, 주석을 지우라는 지시 때문에 그 글자가 사라졌다).
    옛 방식(vNN (날짜) 글자)도 계속 읽는다 — 둘 중 큰 값.
    """
    hits = re.findall(r'\bv(\d{1,3})\s*\(\d{4}-\d{2}-\d{2}\)', text)
    nums = [int(h) for h in hits]
    m = re.search(r'<meta\s+name=["\']pv-version["\']\s+content=["\']v(\d{1,3})\s*\(\d{4}-\d{2}-\d{2}\)', text, re.I)
    if m:
        nums.append(int(m.group(1)))
    return max(nums) if nums else None


def _index_stated_version(index_text, frame_title):
    """index.html 이 적은 소유자 화면 버전 → (버전 또는 None, 어디서 읽었는지).
    ① 이름표에 버전이 남아 있으면 그 값(옛 방식)  ② 사장님 결정(2026-12-10 ③)으로 이름표에서 숫자를 뺐으므로
    사이트 전체 버전 표기(«전체 통합 프로토타입 vNN» · «현재 화면 버전 vNN»)로 대조한다."""
    bare = _strip_comments(index_text)
    if frame_title:
        m = re.search(LABEL_VERSION, frame_title)
        if m:
            return int(m.group(1)), '이름표(미리보기 틀 제목)'
    hits = [int(x) for x in re.findall(LABEL_VERSION, bare)]
    if hits:
        # 여러 값이 있으면 가장 많이 적힌 것 (같으면 큰 값)
        return max(set(hits), key=lambda v: (hits.count(v), v)), '이름표'
    for where, pat in (('사이트 버전 표기(제목의 «전체 통합 프로토타입»)',
                        r'전체\s*통합\s*프로토타입\s*v(\d{1,3})'),
                       ('사이트 버전 표기(«현재 화면 버전»)',
                        r'현재\s*화면\s*버전\s*v(\d{1,3})')):
        m = re.search(pat, bare)
        if m:
            return int(m.group(1)), where
    return None, None


def _local_refs(tags):
    """화면이 직접 불러오는 파일 목록. (tag, url, 차단여부)"""
    out = []
    for tag, pairs in tags:
        d = _attrs(pairs)
        if tag in ('link', 'a'):
            u = d.get('href')
        else:
            u = d.get('src')
        if not u:
            continue
        if tag in ('iframe', 'script', 'img', 'source', 'video', 'audio', 'embed', 'link'):
            out.append((tag, u, True))          # 화면이 뜨는 데 꼭 필요한 것 → 없으면 차단
        elif tag == 'a':
            out.append((tag, u, False))         # 눌러서 가는 곳 → 없으면 경고만
    return out


def _is_local(url):
    u = url.strip()
    if not u:
        return False
    if u.startswith(('http://', 'https://', '//', '#', 'data:', 'javascript:', 'mailto:', 'tel:')):
        return False
    if '${' in u or '{{' in u or '<%' in u:      # 화면이 그때그때 만드는 주소
        return False
    return True


def check_local(root, cfg=None):
    """(결과 목록, 참고값) 을 돌려준다. 결과는 dict(id, ok, block, msg)."""
    c = dict(LOCAL_DEF)
    c.update(cfg or {})
    res = []

    def add(cid, ok, msg, block=True):
        res.append({'id': cid, 'ok': ok, 'block': block, 'msg': msg})

    root = os.path.abspath(root)
    index_path = os.path.join(root, c['index'])
    owner_path = os.path.join(root, c['owner'])
    facts = {'root': root, 'index': c['index'], 'owner': c['owner']}

    # ① index.html 이 있는가
    if not os.path.isfile(index_path):
        add('index', False, '%s 이 없습니다 — 검사할 화면이 없습니다' % c['index'])
        return res, facts
    with open(index_path, encoding='utf-8', errors='replace') as f:
        index_text = f.read()
    facts['index_bytes'] = os.path.getsize(index_path)

    scan = _TagScan()
    try:
        scan.feed(index_text)
        scan.close()
    except Exception as e:
        add('index-parse', False, '%s 을 읽는 중 오류 — %s' % (c['index'], e))

    m = re.search(r'<title[^>]*>(.*?)</title>', index_text, re.S | re.I)
    facts['index_title'] = re.sub(r'\s+', ' ', m.group(1)).strip() if m else ''

    # ② 미리보기 틀(id=owner_sample_frame) 안 srcdoc 0곳
    frames = [pairs for tag, pairs in scan.tags if tag == 'iframe' and _attrs(pairs).get('id') == c['frame_id']]
    facts['frame_count'] = len(frames)
    if not frames:
        add('frame', False, '미리보기 틀(id="%s")을 %s 안에서 찾지 못했습니다' % (c['frame_id'], c['index']))
        frame_title = ''
        frame_srcs = []
        srcdoc_n = -1
    else:
        frame_title = _attrs(frames[0]).get('title', '')
        frame_srcs = [_attrs(p).get('src', '') for p in frames]
        srcdoc_n = sum(1 for p in frames if _has_attr(p, 'srcdoc'))
        # 이중 확인: 틀 구역의 원문을 그대로 잘라 srcdoc 글자 수를 센다
        i = index_text.find('id="%s"' % c['frame_id'])
        block_txt = ''
        if i >= 0:
            j = index_text.find('</iframe>', i)
            block_txt = index_text[i:(j + 9 if j >= 0 else i + 200000)]
        srcdoc_raw = block_txt.count('srcdoc')
        facts['srcdoc_raw'] = srcdoc_raw
        add('frame-srcdoc', srcdoc_n == 0 and srcdoc_raw == 0,
            '미리보기 틀 안 srcdoc — 0곳이어야 함, 실측 %d곳(틀 %d개 중 %d개·원문 %d곳)'
            % (max(srcdoc_n, srcdoc_raw), len(frames), srcdoc_n, srcdoc_raw))
        if len(frames) > 1:
            add('frame-dup', False, '미리보기 틀 id="%s" 가 %d개입니다 — 1개여야 함' % (c['frame_id'], len(frames)))
    facts['frame_title'] = frame_title

    # ③ 미리보기 틀이 owner-sample.html 을 직접 부르는가
    want_src = c['frame_src']
    def _norm(u):
        return u.strip().split('?')[0].split('#')[0].lstrip('./')
    src_ok = sum(1 for u in frame_srcs if _norm(u) == want_src)
    add('frame-src', src_ok >= 1,
        '미리보기 틀이 «src="%s"» 로 파일을 직접 부름 — 1곳 이상이어야 함, 실측 %d곳%s'
        % (want_src, src_ok, ('' if not frame_srcs else ' (src=%r)' % frame_srcs)))

    # ②-b index.html 안 «모든» iframe 에 srcdoc 0곳 (2026-12-10 v51 — 등기부등본 복사본까지 포함)
    all_frames = [pairs for tag, pairs in scan.tags if tag == 'iframe']
    srcdoc_any = sum(1 for p in all_frames if _has_attr(p, 'srcdoc'))
    srcdoc_attr = len(re.findall(r'\ssrcdoc\s*=', _strip_comments(index_text), re.I))
    facts['iframe_count'] = len(all_frames)
    facts['iframe_srcdoc'] = max(srcdoc_any, srcdoc_attr)
    add('any-srcdoc', srcdoc_any == 0 and srcdoc_attr == 0,
        'index.html 안 모든 iframe 의 srcdoc — 0곳이어야 함, 실측 %d곳(iframe %d개 중 %d개·원문 %d곳)'
        % (max(srcdoc_any, srcdoc_attr), len(all_frames), srcdoc_any, srcdoc_attr))

    # ③-b 등기부등본 틀(id=registry_sample_frame) — 파일 직접 호출 + 그 파일이 저장소에 있음 + 화면 내용 보존
    reg_id = c.get('reg_frame_id') or 'registry_sample_frame'
    reg_frames = [pairs for pairs in all_frames if _attrs(pairs).get('id') == reg_id]
    facts['registry_frame_count'] = len(reg_frames)
    if not reg_frames:
        add('reg-frame', False, '등기부등본 틀(id="%s")을 %s 안에서 찾지 못했습니다' % (reg_id, c['index']))
    else:
        reg_want = c.get('reg_frame_src') or 'registry-sample.html'
        reg_srcs = [_attrs(p).get('src', '') for p in reg_frames]
        reg_ok = sum(1 for u in reg_srcs if _norm(u) == reg_want)
        add('reg-frame-src', reg_ok >= 1,
            '등기부등본 틀이 «src="%s"» 로 파일을 직접 부름 — 1곳 이상이어야 함, 실측 %d곳%s'
            % (reg_want, reg_ok, ('' if not reg_srcs else ' (src=%r)' % reg_srcs)))
        if len(reg_frames) > 1:
            add('reg-frame-dup', False, '등기부등본 틀 id="%s" 가 %d개입니다 — 1개여야 함' % (reg_id, len(reg_frames)))
        i2 = index_text.find('id="%s"' % reg_id)
        if i2 >= 0:
            j2 = index_text.find('</iframe>', i2)
            reg_block = index_text[i2:(j2 + 9 if j2 >= 0 else i2 + 200000)]
            reg_raw = reg_block.count('srcdoc')
            add('reg-frame-srcdoc', reg_raw == 0,
                '등기부등본 틀 구역 안 srcdoc — 0곳이어야 함, 실측 %d곳' % reg_raw)

    reg_name = c.get('registry') or 'registry-sample.html'
    facts['registry'] = reg_name
    reg_path = os.path.join(root, reg_name)
    if not os.path.isfile(reg_path):
        add('registry', False, '%s 이 없습니다 — 등기부등본 틀이 이 파일을 부르므로 화면이 비어 버립니다' % reg_name)
    else:
        reg_min = int(c.get('registry_min_bytes', 20000))
        reg_bytes = os.path.getsize(reg_path)
        facts['registry_bytes'] = reg_bytes
        add('registry-size', reg_bytes >= reg_min,
            '%s 이 실제로 있음 — %s바이트 이상이어야 함, 실측 %s바이트'
            % (reg_name, format(reg_min, ','), format(reg_bytes, ',')))
        with open(reg_path, encoding='utf-8', errors='replace') as f:
            reg_text = f.read()
        mr = re.search(r'<title[^>]*>(.*?)</title>', reg_text, re.S | re.I)
        facts['registry_title'] = re.sub(r'\s+', ' ', mr.group(1)).strip() if mr else ''
        miss = [m for m in (c.get('registry_markers') or []) if m not in reg_text]
        facts['registry_missing'] = miss
        add('registry-content', not miss,
            '%s 이 지금 화면의 내용을 지녔는가(옛 판본으로 되돌아가지 않았는가) — 없는 표시 %d개%s'
            % (reg_name, len(miss), (': ' + ', '.join(miss)) if miss else ''))

    # ④ owner-sample.html 이 있는가 · 남색 v48 표기 4곳 이상
    if not os.path.isfile(owner_path):
        add('owner', False, '%s 이 없습니다' % c['owner'])
        owner_text = ''
    else:
        with open(owner_path, encoding='utf-8', errors='replace') as f:
            owner_text = f.read()
        facts['owner_bytes'] = os.path.getsize(owner_path)
        # 2026-12-30 노선도 공용 파일 통합 — 남색이 owner-sample.html 에서 assets/subway.css 로 옮겨졌다.
        #   화면이 직접 부르는 같은 폴더 CSS(assets/subway.css)와 합쳐서 센다.
        n_navy = owner_text.count(c['navy'])
        subway_css = os.path.join(root, 'assets', 'subway.css')
        if 'assets/subway.css' in owner_text and os.path.isfile(subway_css):
            with open(subway_css, encoding='utf-8', errors='replace') as f:
                n_navy += f.read().count(c['navy'])
        facts['navy'] = n_navy
        add('owner-navy', n_navy >= int(c['navy_min']),
            '%s + assets/subway.css 안 «%s»(진한 남색) — %d곳 이상이어야 함, 실측 %d곳'
            % (c['owner'], c['navy'], int(c['navy_min']), n_navy))
        mo = re.search(r'<title[^>]*>(.*?)</title>', owner_text, re.S | re.I)
        facts['owner_title'] = re.sub(r'\s+', ' ', mo.group(1)).strip() if mo else ''

    # ⑤ 두 파일 버전 표기가 어긋나지 않는가
    if owner_text:
        own = _owner_own_version(owner_text)
        stated, where = _index_stated_version(index_text, frame_title)
        facts['owner_version'] = own
        facts['index_stated_owner_version'] = stated
        facts['index_stated_where'] = where
        if c.get('require_version_match', True):
            if own is None:
                add('version', False, '%s 안에서 스스로 적은 버전(vNN (날짜))을 찾지 못했습니다' % c['owner'])
            elif stated is None:
                add('version', False, '%s 안에서 버전 표기(«전체 통합 프로토타입 vNN» 또는 «소유자·채무자 화면 vNN»)를 찾지 못했습니다' % c['index'])
            else:
                add('version', own == stated,
                    '버전 표기 — %s 는 v%d, %s 가 적은 버전은 %s(%s), %s'
                    % (c['owner'], own, c['index'], ('v%d' % stated), where,
                       '일치' if own == stated else '어긋남'))

    # ⑤-b 이름표(화면 이름)에 버전 숫자가 붙어 있지 않은가 — 사장님 결정 2026-12-10 ③
    label_hits = re.findall(LABEL_VERSION, _strip_comments(index_text))
    facts['label_version'] = len(label_hits)
    sample = ''
    if label_hits:
        bare = _strip_comments(index_text)
        for m in re.finditer(LABEL_VERSION, bare):
            sample = bare[max(0, m.start() - 12):m.end() + 12].replace('\n', ' ')
            break
        sample = ' (예: %s…)' % sample
    add('label-version', len(label_hits) == 0,
        '이름표에 버전 숫자 — 0곳이어야 함, 실측 %d곳%s' % (len(label_hits), sample))

    # ⑥ index.html 이 부르는 파일이 실제로 있는가
    missing_block, missing_warn = [], []
    for tag, url, block in _local_refs(scan.tags):
        if not _is_local(url):
            continue
        rel = _norm(url)
        if not rel:
            continue
        if rel.startswith('..'):
            missing_warn.append('<%s> %s (폴더 밖 주소)' % (tag, url))
            continue
        p = os.path.join(root, rel)
        if not os.path.exists(p):
            (missing_block if block else missing_warn).append('<%s> %s' % (tag, url))
    facts['missing_block'] = missing_block
    facts['missing_warn'] = missing_warn
    add('refs', not missing_block,
        '화면이 직접 부르는 파일 — 모두 있어야 함, 없는 것 %d개%s'
        % (len(missing_block), (': ' + ', '.join(missing_block)) if missing_block else ''))
    if missing_warn:
        res.append({'id': 'refs-warn', 'ok': True, 'block': False,
                    'msg': '눌러서 가는 곳(링크) 중 파일이 없는 것 %d개: %s — 차단하지 않음'
                           % (len(missing_warn), ', '.join(missing_warn))})
    return res, facts


def run_local(a):
    ledger = load_ledger(a.ledger) if os.path.isfile(a.ledger) else {}
    cfg = (ledger or {}).get('local') or {}
    root = a.root
    if not root:
        parent = os.path.dirname(HERE)
        root = parent if os.path.isfile(os.path.join(parent, LOCAL_DEF['index'])) else os.getcwd()

    print('배포 전(저장소) 검사 — 뿌리 %s' % os.path.abspath(root))
    print('=' * 78)
    res, facts = check_local(root, cfg)
    fails = []
    for r in res:
        if not r['block']:
            print('경고 ⚠ %s' % r['msg'])          # 차단하지 않는 알림
        elif r['ok']:
            print('PASS %s' % r['msg'])
        else:
            fails.append(r)
            print('FAIL ✗ %s' % r['msg'])
    print('-' * 78)
    print('본 파일: %s — 제목 「%s」' % (facts.get('index'), (facts.get('index_title') or '')[:100]))
    if facts.get('owner_title') is not None:
        print('         %s — 제목 「%s」' % (facts.get('owner'), (facts.get('owner_title') or '')[:100]))
    print('         버전 — %s 는 v%s, %s 가 적은 버전은 v%s (%s)'
          % (facts.get('owner'), facts.get('owner_version'), facts.get('index'),
             facts.get('index_stated_owner_version'), facts.get('index_stated_where')))
    print('         이름표에 버전 숫자 — %s곳' % facts.get('label_version'))
    print('         모든 iframe 의 srcdoc — %s곳 (iframe %s개)'
          % (facts.get('iframe_srcdoc'), facts.get('iframe_count')))
    if facts.get('registry_bytes') is not None:
        print('         %s — %s바이트 · 제목 「%s」'
              % (facts.get('registry') or 'registry-sample.html', format(facts['registry_bytes'], ','),
                 (facts.get('registry_title') or '')[:80]))
    checks = [r for r in res if r['block']]
    print('=' * 78)
    print('결과: 차단 조건 %d개 중 통과 %d개 · 실패 %d개 → %s'
          % (len(checks), len(checks) - len(fails), len(fails), 'FAIL' if fails else 'PASS'))
    return 1 if fails else 0


# =====================================================================
#  배포 뒤 검사 (인터넷 주소)
# =====================================================================
def check_entry(entry, origin=None, verbose=False):
    url = entry['url']
    if origin:
        url = re.sub(r'^https?://[^/]+', origin.rstrip('/'), url)
    exp = entry.get('expect') or {}
    required = entry.get('required', True)
    results = []                     # (ok, 짧은설명)
    facts = {}

    status, body = fetch(url)
    facts['status'] = status
    if status is None:
        results.append((False, '응답 없음 — %s' % decode(body)[:120]))
        return results, facts, url

    want_status = exp.get('status')
    if want_status is not None:
        results.append((status == want_status, '응답 코드 기대 %s, 실측 %s' % (want_status, status)))
    if status != 200:
        # 200 이 아니면 본문 검사는 의미가 없다 (404 안내문이 «통과» 하는 일을 막는다)
        if want_status is None or status != want_status:
            pass
        return results, facts, url

    text = decode(body)
    facts['bytes'] = len(body)

    # ② <title>
    m = re.search(r'<title[^>]*>(.*?)</title>', text, re.S | re.I)
    title = re.sub(r'\s+', ' ', m.group(1)).strip() if m else ''
    facts['title'] = title
    for want in exp.get('title_contains', []):
        results.append((want in title, '<title> 에 «%s» (실측 「%s」)' % (want, title[:90])))

    # ③ 화면 버전 표기
    vr = exp.get('version_regex')
    if vr:
        n = len(re.findall(vr, text))
        want_n = exp.get('version_min', 1)
        facts['version_hits'] = n
        results.append((n >= want_n, '버전 표기 /%s/ 기대 %d곳 이상, 실측 %d곳' % (vr, want_n, n)))

    # ④ 필수 요소 개수
    for c in exp.get('contains', []):
        t = c['text']
        n = text.count(t)
        lo = c.get('min', 1)
        hi = c.get('max')
        label = c.get('label') or t
        ok = n >= lo and (hi is None or n <= hi)
        if hi is None:
            results.append((ok, '%s — «%s» 기대 %d곳 이상, 실측 %d곳' % (label, t[:40], lo, n)))
        else:
            results.append((ok, '%s — «%s» 기대 %d~%d곳, 실측 %d곳' % (label, t[:40], lo, hi, n)))

    # ⑤ 있으면 안 되는 것 (글 전체 / 특정 구역 안)
    for a in exp.get('absent', []):
        n = text.count(a['text'])
        results.append((n == 0, '%s — «%s» 0곳이어야 함, 실측 %d곳' % (a.get('label') or a['text'], a['text'][:40], n)))
    for a in exp.get('absent_in', []):
        start, end, t = a['start'], a['end'], a['text']
        i = text.find(start)
        block = ''
        if i >= 0:
            j = text.find(end, i)
            block = text[i:(j if j >= 0 else i + 200000)]
        found = block.count(t)
        label = a.get('label') or t
        if i < 0:
            results.append((False, '%s — «%s» 구역을 찾지 못했습니다(기준 «%s» 없음)' % (label, start, start)))
        else:
            results.append((found == 0, '%s — «%s» 구역 안 «%s» 0곳이어야 함, 실측 %d곳' % (label, start[:30], t, found)))
    return results, facts, url


def run_live(a):
    ledger = load_ledger(a.ledger)
    if ledger is None:
        return 2
    entries = ledger.get('entries') or ledger.get('urls') or []
    if a.only:
        entries = [e for e in entries if e.get('id') == a.only]
    if not entries:
        print('대장에 검사할 주소가 없습니다 — %s' % a.ledger)
        return 2

    print('웹 주소 검수 — 대장 %s · 주소 %d개%s' % (a.ledger, len(entries), (' · 호스트 %s' % a.origin) if a.origin else ''))
    print('=' * 78)
    fails, pends, passes = [], [], 0
    for k, e in enumerate(entries, 1):
        results, facts, url = check_entry(e, a.origin, a.verbose)
        required = e.get('required', True)
        bad = [msg for ok, msg in results if not ok]
        head = '[%d] %s  %s' % (k, e.get('name') or e.get('id'), url)
        if not bad:
            passes += 1
            extra = []
            if facts.get('bytes') is not None:
                extra.append('%s bytes' % format(facts['bytes'], ','))
            if facts.get('title'):
                extra.append('title 「%s」' % facts['title'][:70])
            if facts.get('version_hits') is not None:
                extra.append('버전 표기 %d곳' % facts['version_hits'])
            print('PASS %s' % head)
            print('     %s' % (' · '.join(extra) if extra else '검사 %d개 통과' % len(results)))
            if a.verbose:
                for ok, msg in results:
                    print('       %s %s' % ('O' if ok else 'X', msg))
        elif not required:
            pends.append((k, e, bad))
            print('대기 ⏳ %s' % head)
            print('     아직 배포 전이라 통과하지 못했습니다 (필수 아님) — %s' % (e.get('pending_note') or ''))
            for msg in bad:
                print('       · %s' % msg)
        else:
            fails.append((k, e, bad))
            print('FAIL ✗ %s' % head)
            for msg in bad:
                print('       · %s' % msg)
            if a.verbose:
                for ok, msg in results:
                    if ok:
                        print('       O %s' % msg)

    req_total = len([e for e in entries if e.get('required', True)])
    print('=' * 78)
    print('결과: 필수 %d개 중 통과 %d개 · 실패 %d개 · 대기 %d개 → %s'
          % (req_total, req_total - len(fails), len(fails), len(pends), 'FAIL' if fails else 'PASS'))
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ledger', default=DEF_LEDGER)
    ap.add_argument('--origin', default=None, help='주소의 호스트만 바꿔 검사 (예: http://127.0.0.1:8971)')
    ap.add_argument('--only', default=None, help='이 id 하나만 검사')
    ap.add_argument('--verbose', action='store_true')
    ap.add_argument('--local', action='store_true', help='배포 전 검사 — 인터넷 없이 저장소 안 파일을 직접 읽는다')
    ap.add_argument('--root', default=None, help='--local 검사할 폴더 (기본: 이 파일이 든 저장소 뿌리)')
    a = ap.parse_args()
    if a.local:
        return run_local(a)
    return run_live(a)


if __name__ == '__main__':
    sys.exit(main())
