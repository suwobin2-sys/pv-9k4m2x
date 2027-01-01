/* 2026-12-24 홈페이지 31장 공통 동작 — 로그인 상태(localStorage)·검색·3페이지(#bid=) 연결
   데이터: assets/home/data.js (2026-12-23 낙찰 86건 실데이터 + 3페이지 #bid= 해시 그대로)
   결제는 «테스트 결제»(실제 청구·실제 PG 없음). */
(function () {
  'use strict';
  /* 2027-01-01 4단계 — 물건기본정보 정본(case-basic.js → window.CASE_BASIC) 연결.
     목록 카드에 보이는 물건기본정보(종류 u·소재지 a·도로명 road·최초매각가 ap·최저매각가 mn·낙찰가 w·유찰 횟수 f·입찰일 d·법원 court)는
     CASE_BASIC 레코드가 정본이다. 스크립트가 없거나(다른 화면) 레코드가 없거나 값이 비면 data.js(PKH_CASES) 값 그대로.
     CASE_BASIC 키 = <법원 bub 코드>|<사건번호>|<물건번호> — PKH_CASES 에는 bub 코드가 없어 «법원명|사건번호|물건번호» 색인으로
     찾는다(index.html __cbOf 와 같은 규칙 · 2027-01-01 기준 180/180 매칭).
     k·no·item·multi·tn·r·h(data.js 3페이지 해시)는 data.js 그대로 — CASE_BASIC 에 없는 항목이다(검색 해시 h·SAMPLE_KEYS 유지). */
  var BASIC = null;
  function basicIndex() {
    if (BASIC) return BASIC;
    BASIC = {};
    var CB = window.CASE_BASIC || {};
    for (var key in CB) {
      if (!Object.prototype.hasOwnProperty.call(CB, key)) continue;
      var r = CB[key];
      BASIC[key] = r;
      BASIC[r.court + '|' + r.caseNo + '|' + r.item] = r;
    }
    return BASIC;
  }
  function basicOf(c) {
    if (!c || !window.CASE_BASIC) return null;
    var m = /^(\d{4})타경(\d+)$/.exec(String(c.no || ''));
    if (!m) return null;
    return basicIndex()[c.court + '|' + m[1] + '-' + m[2] + '|' + Number(c.item)] || null;
  }
  function keeps(v, fallback) { return (v === undefined || v === null || v === '') ? fallback : v; }
  /* 표시용 필드만 정본 값으로 바꾼 사본을 돌려준다 — data.js 원본 개체(PKH_CASES)는 건드리지 않는다. */
  function canonCase(c) {
    var b = basicOf(c);
    if (!b) return c;
    var x = {};
    for (var key in c) if (Object.prototype.hasOwnProperty.call(c, key)) x[key] = c[key];
    x.court = keeps(b.court, c.court);
    x.u = keeps(b.kind, c.u);
    x.a = keeps(b.jibun || b.addr, c.a);
    x.road = keeps(b.road, c.road);
    x.ap = keeps(b.first, c.ap);
    x.mn = keeps(b.lowest, c.mn);
    if (b.bid !== undefined && b.bid !== null) x.w = (b.bid > 0) ? b.bid : null;
    x.f = keeps(b.fail, c.f);
    x.d = keeps(b.saleDate, c.d);
    return x;
  }
  var CASES = (window.PKH_CASES || []).map(canonCase);
  var LS = {
    get: function (k, d) { try { var v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return (MEM[k] !== undefined ? MEM[k] : d); } },
    set: function (k, v) { MEM[k] = v; try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) { } },
    del: function (k) { delete MEM[k]; try { localStorage.removeItem(k); } catch (e) { } }
  };
  var MEM = {};
  var DEFAULT_Q = '대전지방법원 2024타경11092';
  /* 3페이지·소유자 화면 연결 — 2026-12-24 저녁 pv-deploy/ 맨 위에 배치되어
     같은 폴더의 index.html(3페이지)·owner-sample.html(소유자·채무자 화면)을 연다. */
  function threePageHref(c) { return 'index.html' + (c && c.h ? c.h : ''); }
  /* 2026-12-26(시트1 327행) — 분기 팝업의 «소유자·채무자입니다»는 지하철 노선도(사건 화면)로 바로 가지 않고
     늘 «사건번호·고유번호 입력 화면»(owner-sample.html?entry=1)으로 간다. entry=1 이면 사건 쿼리가 붙어 있어도 입력 화면을 먼저 보여 준다. */
  function ownerPageHref() { return 'owner-sample.html?entry=1'; }
  /* 2026-12-26(시트1 409행) — 비회원이 검색 결과에서 장바구니·결제하기를 누르면 로그인·회원가입 뒤
     원래 보던 검색 결과 화면으로 돌아가도록 직전 목적지를 sessionStorage(pkh_next)에 적어 둔다. */
  function saveNext(n) { try { if (n) sessionStorage.setItem('pkh_next', n); } catch (e) { } }
  function readNext() { try { return sessionStorage.getItem('pkh_next') || ''; } catch (e) { return ''; } }
  function clearNext() { try { sessionStorage.removeItem('pkh_next'); } catch (e) { } }
  var PUBLIC_3P = 'https://suwobin2-sys.github.io/pv-9k4m2x/index.html';
  var SAMPLE_KEYS = ['2024-11092-1', '2026-600689-1', '2026-600689-2', '2024-28005-1', '2026-30754-1', '2026-74-1', '2026-30034-1', '2026-30702-1', '2024-54460-1', '2025-104332-1', '2026-600076-1', '2026-50019-1', '2024-112019-1', '2025-103674-1', '2023-53772-1', '2025-725-1', '2025-103511-1', '2025-100730-1'];

  /* ── 사용자·상태 ─────────────────────────────────────────── */
  function user() { var u = LS.get('pkh_user', null); return (u && u.loggedIn) ? u : null; }
  function doLogin(type) {
    var u = { loggedIn: true, name: '홍길동', email: 'honggildong@naver.com', phone: '010-1234-5678', join: '2026-12-05', type: type || 'b2c' };
    LS.set('pkh_user', u);
    clearOldSampleSeed();
    if (!LS.get('pkh_seeded', false)) {
      /* 2026-12-25 사장님 지시 — 샘플을 «이미 결제된 것»으로 처리하지 않는다.
         결제됨(pkh_paid)·저장(pkh_saved)은 빈 목록으로 시작한다 → 로그인 후 샘플 3건은 모두
         «장바구니 / 결제하기»로 보이고, 결제하기를 누르면 32번 분기 팝업을 거친다.
         장바구니(pkh_cart) 시드만 결제 전 상태(마이페이지 15 시안) 재현용으로 남긴다 — 결제됨 표시가 아니다. */
      LS.set('pkh_paid', []);
      LS.set('pkh_saved', []);
      LS.set('pkh_cart', ['2025-58652-1', '2025-63957-1']);
      LS.set('pkh_seeded', true);
    }
    return u;
  }
  /* 2026-12-25 이전 시드(로그인만 해도 샘플을 결제됨·저장으로 넣던 것)가 남은 브라우저는 한 번만 정리한다.
     바뀐 값이 예전 시드 그대로이고 실제 테스트 결제 기록(pkh_lastpay)이 없을 때만 비운다. */
  function clearOldSampleSeed() {
    if (LS.get('pkh_seeded_v2', false)) return;
    LS.set('pkh_seeded_v2', true);
    if (!LS.get('pkh_seeded', false) || LS.get('pkh_lastpay', null)) return;
    var paid = LS.get('pkh_paid', []);
    if (Array.isArray(paid) && paid.length === 1 && paid[0] === '2024-11092-1') LS.set('pkh_paid', []);
    var saved = LS.get('pkh_saved', []);
    if (Array.isArray(saved) && saved.length === 2 && saved[0] === '2024-11092-1' && saved[1] === '2026-600689-1') LS.set('pkh_saved', []);
  }
  function doLogout() { var u = LS.get('pkh_user', null); if (u) { u.loggedIn = false; LS.set('pkh_user', u); } }

  /* ── 값 표기 ─────────────────────────────────────────────── */
  function won(v) {
    v = Number(v) || 0;
    if (!v) return '0원';
    if (v >= 100000000) {
      var e = Math.floor(v / 100000000), m = Math.round((v % 100000000) / 10000);
      return e + '억' + (m ? ' ' + m.toLocaleString('ko-KR') + '만' : '');
    }
    if (v >= 10000) return Math.round(v / 10000).toLocaleString('ko-KR') + '만';
    return v.toLocaleString('ko-KR');
  }
  function money(v) { return (Number(v) || 0).toLocaleString('ko-KR') + '원'; }
  function pct(mn, ap) { return (ap && mn) ? Math.round(mn / ap * 100) : 0; }
  function shortCourt(c) { return String(c || '').replace('지방법원', '지법'); }
  function caseTitle(c) { return c.court + ' ' + c.no + (c.multi ? '(' + c.item + ')' : ''); }
  function dateDot(s) { var m = String(s || '').match(/^(\d{4})-(\d{2})-(\d{2})$/); return m ? m[1] + '.' + m[2] + '.' + m[3] : (s || ''); }
  /* 2026-12-25 낙찰 전 «신건»(f 0 · r 신건)은 «0회 유찰» 대신 «신건»으로 적는다 — 기존 낙찰 후(매각) 3건 표시는 그대로 */
  function failLabel(c) { return (c.f === 0 && c.r === '신건') ? '신건' : ((c.f || 0) + '회 유찰'); }
  function findCase(k) { for (var i = 0; i < CASES.length; i++) if (CASES[i].k === k) return CASES[i]; return null; }
  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, function (m) { return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[m]; }); }

  /* ── 검색(요청어 토큰 AND — 법원명·사건번호·주소) ───────── */
  function norm(s) { return String(s || '').replace(/\s+/g, ''); }
  function search(q) {
    var toks = String(q || '').trim().split(/\s+/).filter(Boolean);
    if (!toks.length) return [];
    var out = [];
    for (var i = 0; i < CASES.length; i++) {
      var c = CASES[i];
      var hay = norm(c.court + ' ' + caseTitle(c) + ' ' + c.no + ' ' + c.a + ' ' + (c.road || ''));
      var ok = true;
      for (var j = 0; j < toks.length; j++) if (hay.indexOf(norm(toks[j])) < 0) { ok = false; break; }
      if (ok) out.push(c);
    }
    return out;
  }

  /* ── 위 막대·푸터 ───────────────────────────────────────── */
  function headerHtml(mode) {
    var u = user();
    var home = '<a href="home.html">← 첫 화면으로</a>';
    var login = '<a href="login.html">로그인</a>';
    var me = '<b>' + (u ? esc(u.name) : '홍길동') + ' 님</b><span class="sep">|</span><a href="mypage-b2c.html?tab=info">마이페이지</a><span class="sep">|</span><a href="#" data-logout>로그아웃</a>';
    var right = '';
    if (mode === 'home' || mode === 'result') right = u ? me : login;
    else if (mode === 'auth-home') right = home;
    else if (mode === 'auth-login') right = '<a href="login.html">← 로그인으로</a>';
    else if (mode === 'auth-signup') right = '<a href="signup.html">← 회원가입으로</a>';
    else if (mode === 'mypage') right = home + '<span class="sep">|</span><a href="#" data-logout>로그아웃</a>';
    else if (mode === 'checkout') right = '<a href="search-result.html">← 검색 결과로</a><span class="sep">|</span><a href="mypage-b2c.html?tab=info">마이페이지</a>';
    else right = home;
    /* 시안 번호 배지(<span class="badge" data-badge>«01 · 첫 화면»</span>)는 2026-12-24 «지우고 올린다» 지시로 뺐다. */
    return '<div class="topbar"><div class="toplinks">' + right + '</div></div>';
  }
  function footerHtml() {
    return '<div class="wrap">법률사무소 문곡<span class="sep">|</span>대표 변호사: 박근하<span class="sep">|</span>주소: (추후 입력 예정 · 서울 ○○구 ○○로 000, 0층)<br>' +
      '<a href="legal.html#privacy">개인정보처리방침</a><span class="sep">|</span>개인정보보호책임자: (추후 지정)<span class="sep">|</span>' +
      '<a href="legal.html#terms">이용약관</a><span class="sep">|</span>© 법률사무소 문곡</div>';
  }
  function mountOwners() {
    document.querySelectorAll('[data-ownerpage]').forEach(function (a) { a.setAttribute('href', ownerPageHref()); });
  }
  function mountChrome() {
    var t = document.querySelector('[data-topbar]');
    if (t) t.outerHTML = headerHtml(t.getAttribute('data-topbar'));
    var f = document.querySelector('[data-footer]');
    if (f) f.innerHTML = footerHtml();
    document.addEventListener('click', function (e) {
      var a = e.target.closest ? e.target.closest('[data-logout]') : null;
      if (a) { e.preventDefault(); doLogout(); location.href = 'home.html'; }
    });
    if (!document.querySelector('.toast')) {
      var d = document.createElement('div'); d.className = 'toast'; d.id = 'pkh-toast'; document.body.appendChild(d);
    }
  }
  function toast(msg) {
    var t = document.getElementById('pkh-toast'); if (!t) return;
    t.textContent = msg; t.classList.add('on');
    clearTimeout(toast._t); toast._t = setTimeout(function () { t.classList.remove('on'); }, 1900);
  }

  /* ── 결과 행 HTML ───────────────────────────────────────── */
  function paidList() { return LS.get('pkh_paid', []); }
  function isPaid(k) { return paidList().indexOf(k) >= 0; }

  function rowHtml(c, opts) {
    opts = opts || {};
    var paid = isPaid(c.k);
    var side;
    if (paid) {
      side = '<button class="btn btn-navy btn-sm" data-open="' + esc(c.k) + '">분석 보기</button>';
    } else {
      side = '<div class="row2"><button class="btn btn-outline btn-sm" data-cart="' + esc(c.k) + '">장바구니</button>' +
        '<button class="btn btn-navy btn-sm" data-pay="' + esc(c.k) + '">결제하기</button></div>';
    }
    return '<div class="res-row" data-key="' + esc(c.k) + '">' +
      '<div class="res-main">' +
      '<div class="res-line1"><span class="pill-court">' + esc(shortCourt(c.court)) + '</span>' +
      '<span class="case-no">' + esc(c.no + (c.multi ? '(' + c.item + ')' : '')) + '</span>' +
      '<span class="pill-kind">' + esc(c.u || '-') + '</span>' +
      '<span class="addr">' + esc(c.a) + '</span>' +
      (paid ? '<span class="pill-open"><i></i>열람 가능</span>' : '') + '</div>' +
      '<div class="res-line3">최초 ' + won(c.ap) + ' → 최저 ' + won(c.mn) + ' (' + pct(c.mn, c.ap) + '%)' +
      '<span class="bar">|</span>임찰 ' + dateDot(c.d) + ' · ' + failLabel(c) +
      (c.tn ? '<span class="bar">|</span>임차인 ' + c.tn + '명' : '') + '</div>' +
      '</div><div class="res-side">' + side + '</div></div>';
  }

  /* ── 32 이용 목적 분기 팝업 ─────────────────────────────── */
  function openPurpose(key) {
    var c = findCase(key); if (!c) return;
    LS.set('pkh_case', key);
    var bg = document.getElementById('purposeModal');
    if (!bg) { location.href = 'checkout.html?k=' + encodeURIComponent(key); return; }
    bg.querySelector('[data-selcase]').textContent = caseTitle(c);
    bg.querySelector('[data-seltag]').textContent = c.u || '물건';
    bg.querySelector('[data-go-bid]').setAttribute('data-key', key);
    bg.classList.add('on');
    document.body.style.overflow = 'hidden';
  }
  function closePurpose() {
    var bg = document.getElementById('purposeModal'); if (!bg) return;
    bg.classList.remove('on'); document.body.style.overflow = '';
  }

  /* ── 페이지별 초기화 ────────────────────────────────────── */
  function setBadge(t) { var b = document.querySelector('[data-badge]'); if (b) b.textContent = t; }
  function initHome() {
    var box = document.querySelector('.searchbox');
    var input = document.getElementById('q');
    var form = document.getElementById('searchForm');
    if (!input) return;
    var miss = new URLSearchParams(location.search).get('miss');
    if (miss) { input.value = miss; box.classList.add('error'); document.getElementById('searchErr').style.display = 'block'; setBadge('12 · 검색 결과 0건'); var hn = document.querySelector('.hint'); if (hn) hn.style.display = 'none'; }
    else { input.value = DEFAULT_Q; setBadge(user() ? '03 · 첫 화면 (로그인)' : '01 · 첫 화면 (로그아웃)'); }
    var pristine = true;
    input.addEventListener('focus', function () { if (pristine) { input.value = ''; pristine = false; } });
    input.addEventListener('input', function () { pristine = false; });
    form.addEventListener('submit', function (e) {
      e.preventDefault();
      var q = input.value.trim() || DEFAULT_Q;
      location.href = 'search-result.html?q=' + encodeURIComponent(q);
    });
    var ex = document.getElementById('exCase');
    if (ex) ex.addEventListener('click', function (e) {
      e.preventDefault();
      input.value = ex.getAttribute('data-q');
      pristine = false;
      location.href = 'search-result.html?q=' + encodeURIComponent(input.value);
    });
    var sample = document.getElementById('btnSample');
    if (sample) sample.addEventListener('click', function (e) { e.preventDefault(); location.href = 'search-result.html?sample=1'; });
  }

  function initResult() {
    var sp = new URLSearchParams(location.search);
    var input = document.getElementById('q');
    var form = document.getElementById('searchForm');
    var panel = document.getElementById('resPanel');
    var list = document.getElementById('resList');
    var head = document.getElementById('resHead');
    var q = sp.get('q') || '';
    var rows;
    if (sp.get('sample')) {
      rows = SAMPLE_KEYS.map(findCase).filter(Boolean);
      q = '';
    } else {
      rows = search(q);
    }
    if (input) input.value = q;
    if (form) form.addEventListener('submit', function (e) {
      e.preventDefault();
      var v = input.value.trim();
      location.href = 'search-result.html?q=' + encodeURIComponent(v || DEFAULT_Q);
    });
    if (!rows.length) { location.replace('home.html?miss=' + encodeURIComponent(q)); return; }
    /* 2026-12-26(시트1 409행) — 로그인·회원가입 뒤에 돌아올 «이 검색 결과 화면» 주소(예시 보기면 sample=1) */
    var backUrl = sp.get('sample') ? 'search-result.html?sample=1' : ('search-result.html?q=' + q);
    var sameNo = rows.every(function (r) { return r.no === rows[0].no && r.court === rows[0].court; });
    var headTxt = sp.get('sample')
      ? '<b>예시</b> <span class="cnt">' + rows.length + '건</span><span class="note">— 낙찰 후 3건 + 낙찰 전 15건, 실제 사건 18건 (사건번호를 직접 검색해 보세요)</span>'
      : '<b>' + (sameNo && rows.length > 1 ? '동일 사건번호' : '검색 결과') + '</b> <span class="cnt">' + rows.length + '건</span>' +
      (sameNo && rows.length > 1 ? ' <span class="note">(물건 ' + rows.length + '곳)</span>' : '') +
      '<span class="note">— 원하시는 법원·물건을 선택해 주세요</span>';
    head.innerHTML = headTxt + '<span class="esc">ESC 닫기</span>';
    var u = user();
    setBadge(u ? '11 · 검색 결과 (로그인)' : '10 · 검색 결과 (로그아웃)');
    list.innerHTML = rows.map(function (c) { return rowHtml(c, { loggedIn: !!u }); }).join('');
    panel.style.display = '';
    document.getElementById('resNote').innerHTML = u
      ? '※ 이미 결제한 물건은 «분석 보기»로 바로 열람됩니다. 중복 결제되지 않습니다.<br>권리분석 위험도는 결제·열람 후 확인하실 수 있습니다.'
      : '※ 결제·열람 전에 로그인이 필요합니다. 로그인 후 결제한 물건은 «분석 보기»로 바로 열람됩니다.<br>권리분석 위험도는 결제·열람 후 확인하실 수 있습니다.';
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { closePurpose(); } });
    document.addEventListener('click', function (e) {
      var t = e.target.closest ? e.target : null; if (!t) return;
      var cart = t.closest('[data-cart]'), pay = t.closest('[data-pay]'), open = t.closest('[data-open]');
      if (cart) {
        var k = cart.getAttribute('data-cart');
        if (!user()) { saveNext(backUrl); location.href = 'login.html?next=' + encodeURIComponent(backUrl); return; }
        var c1 = LS.get('pkh_cart', []); if (c1.indexOf(k) < 0) c1.push(k); LS.set('pkh_cart', c1);
        toast('장바구니에 담았습니다 — 마이페이지 > 장바구니');
        return;
      }
      if (pay) {
        var k2 = pay.getAttribute('data-pay');
        if (!user()) { saveNext(backUrl); location.href = 'login.html?next=' + encodeURIComponent(backUrl); return; }
        userRef = k2;
        openPurpose(k2);
        return;
      }
      if (open) { var c2 = findCase(open.getAttribute('data-open')); if (c2) location.href = threePageHref(c2); }
      var close = t.closest('[data-close-modal]');
      if (close) closePurpose();
      var goBid = t.closest('[data-go-bid]');
      if (goBid) location.href = 'checkout.html?k=' + encodeURIComponent(goBid.getAttribute('data-key') || LS.get('pkh_case', '2024-11092-1'));
    });
  }
  var userRef = '';

  function initRadios() {
    document.querySelectorAll('.radio-row').forEach(function (r) {
      r.addEventListener('click', function () {
        var box = r.parentNode;
        box.querySelectorAll('.radio-row').forEach(function (x) {
          x.classList.remove('on');
          var rt = x.querySelector('.right'); if (rt) rt.textContent = '';
        });
        r.classList.add('on');
        var rt2 = r.querySelector('.right'); if (rt2) rt2.textContent = '선택됨';
        var pr = document.getElementById('ticketPrice'); if (pr) pr.textContent = r.getAttribute('data-price') || '추후 확정';
      });
    });
  }

  function initCheckout() {
    var sp = new URLSearchParams(location.search);
    var key = sp.get('k') || LS.get('pkh_case', '2024-11092-1');
    var c = findCase(key) || findCase('2024-11092-1');
    LS.set('pkh_case', c.k);
    document.querySelectorAll('[data-selcase]').forEach(function (el) { el.textContent = caseTitle(c); });
    document.querySelectorAll('[data-selkind]').forEach(function (el) { el.textContent = c.u || '물건'; });
    document.querySelectorAll('[data-paydone]').forEach(function (b) {
      b.addEventListener('click', function () {
        var paid = LS.get('pkh_paid', []); if (paid.indexOf(c.k) < 0) paid.push(c.k); LS.set('pkh_paid', paid);
        var saved = LS.get('pkh_saved', []); if (saved.indexOf(c.k) < 0) saved.push(c.k); LS.set('pkh_saved', saved);
        LS.set('pkh_lastpay', { k: c.k, at: new Date().toISOString() });
        location.href = 'checkout-complete.html?k=' + encodeURIComponent(c.k);
      });
    });
  }

  function initComplete() {
    var sp = new URLSearchParams(location.search);
    var key = sp.get('k') || LS.get('pkh_case', '2024-11092-1');
    var c = findCase(key) || findCase('2024-11092-1');
    var lp = LS.get('pkh_lastpay', null);
    var btn = document.getElementById('go3p');
    if (btn) btn.setAttribute('href', threePageHref(c));
    var dn = document.getElementById('doneCase'); if (dn) dn.textContent = caseTitle(c);
    var kw = document.getElementById('completedFor'); if (kw) kw.textContent = caseTitle(c);
    var t = document.getElementById('paidAt');
    if (t) {
      var d = (lp && lp.at) ? new Date(lp.at) : new Date();
      t.textContent = d.getFullYear() + '-' + ('0' + (d.getMonth() + 1)).slice(-2) + '-' + ('0' + d.getDate()).slice(-2) + ' ' +
        ('0' + d.getHours()).slice(-2) + ':' + ('0' + d.getMinutes()).slice(-2);
    }
  }

  function initAuth() {
    var step = new URLSearchParams(location.search).get('step');
    /* 2026-12-26(시트1 409행) — 회원가입 길(로그인 → 회원가입 → 약관 → 가입 완료)에서 «다음» 목적지를 이어 나른다 */
    var nextParam = new URLSearchParams(location.search).get('next');
    if (nextParam) saveNext(nextParam);
    var nextGo = nextParam || readNext();
    if (nextGo) {
      document.querySelectorAll('a[href="signup.html"], a[href="login.html"]').forEach(function (a) {
        var h = a.getAttribute('href');
        a.setAttribute('href', h + '?next=' + encodeURIComponent(nextGo));
      });
    }
    var goAfter = document.getElementById('goAfterSignup');
    if (goAfter) {
      goAfter.setAttribute('href', nextGo || 'home.html');
      goAfter.addEventListener('click', function () { clearNext(); });
    }
    document.querySelectorAll('[data-step]').forEach(function (el) {
      var want = el.getAttribute('data-step');
      el.style.display = (step ? (want === step) : (want === 'form')) ? '' : 'none';
      if (step && want === step && el.getAttribute('data-badge-for')) setBadge(el.getAttribute('data-badge-for'));
    });
    document.querySelectorAll('[data-social]').forEach(function (b) {
      b.addEventListener('click', function () {
        doLogin('b2c');
        var next = new URLSearchParams(location.search).get('next');
        location.href = next || 'home.html';
      });
    });
    var lf = document.getElementById('loginForm');
    if (lf) lf.addEventListener('submit', function (e) {
      e.preventDefault(); doLogin('b2c');
      var next = new URLSearchParams(location.search).get('next');
      location.href = next || 'home.html';
    });
    var sf = document.getElementById('signupForm');
    if (sf) sf.addEventListener('submit', function (e) {
      e.preventDefault();
      var n = document.getElementById('suName'); if (n && n.value.trim()) LS.set('pkh_name_draft', n.value.trim());
      location.href = 'terms-agree.html' + (nextGo ? '?next=' + encodeURIComponent(nextGo) : '');
    });
    var tf = document.getElementById('termsForm');
    if (tf) tf.addEventListener('submit', function (e) { e.preventDefault(); doLogin('b2c'); location.href = 'signup-complete.html' + (nextGo ? '?next=' + encodeURIComponent(nextGo) : ''); });
    var f1 = document.getElementById('findIdForm');
    if (f1) f1.addEventListener('submit', function (e) { e.preventDefault(); location.href = 'find-id.html?step=result'; });
    var f2 = document.getElementById('findPwForm');
    if (f2) f2.addEventListener('submit', function (e) { e.preventDefault(); location.href = 'find-pw.html?step=result'; });
    var r1 = document.getElementById('resetPwForm');
    if (r1) r1.addEventListener('submit', function (e) { e.preventDefault(); location.href = 'reset-pw-complete.html'; });
    document.querySelectorAll('[data-code-send]').forEach(function (b) {
      b.addEventListener('click', function () { toast('인증번호를 보냈습니다 (테스트 — 실제 문자 없음)'); });
    });
    document.querySelectorAll('[data-account-change]').forEach(function (b) {
      b.addEventListener('click', function () { toast('테스트 화면입니다 — 실제 변경은 저장되지 않습니다'); });
    });
  }

  function initLegal() {
    document.querySelectorAll('[data-tab]').forEach(function (t) {
      t.addEventListener('click', function () {
        document.querySelectorAll('[data-tab]').forEach(function (x) { x.classList.remove('on'); });
        t.classList.add('on');
      });
    });
  }

  /* ── 마이페이지 ─────────────────────────────────────────── */
  var MENU = [
    { id: 'info', label: '내 정보' },
    { id: 'saved', label: '내 저장 사건' },
    { id: 'cart', label: '장바구니' },
    { id: 'invite', label: '내 초대 현황' },
    { id: 'ledger', label: '결제 · 이용 내역' },
    { id: 'pw', label: '비밀번호 변경' }
  ];
  var MENU_B2B6 = [
    { id: 'office', label: '사무실 출력 정보' },
    { id: 'info', label: '내 정보' },
    { id: 'saved', label: '내 저장 사건' },
    { id: 'cart', label: '장바구니' },
    { id: 'ledger', label: '결제 · 이용 내역' },
    { id: 'pw', label: '비밀번호 변경' }
  ];
  var MENU_B2B7 = [
    { id: 'office', label: '사무실 출력 정보' },
    { id: 'info', label: '내 정보' },
    { id: 'saved', label: '내 저장 사건' },
    { id: 'cart', label: '장바구니' },
    { id: 'invite', label: '내 초대 현황' },
    { id: 'ledger', label: '결제 · 이용 내역' },
    { id: 'pw', label: '비밀번호 변경' }
  ];
  function hrefFor(id) {
    if (id === 'office') return 'mypage-b2b.html?tab=office';
    if (id === 'invite') return (document.body.getAttribute('data-b2b') === '1' ? 'mypage-b2b.html?tab=invite' : 'mypage-b2c.html?tab=invite');
    return 'mypage-b2c.html?tab=' + id;
  }
  function mountSide() {
    var side = document.getElementById('side');
    if (!side) return;
    var b2b = document.body.getAttribute('data-b2b') === '1';
    var menu = b2b ? (document.body.getAttribute('data-menu') === 'b2b7' ? MENU_B2B7 : MENU_B2B6) : MENU;
    var active = side.getAttribute('data-active') || '';
    var html = menu.map(function (m) {
      return '<a href="' + hrefFor(m.id) + '"' + (m.id === active ? ' class="on"' : '') + '>' + m.label + '</a>';
    }).join('');
    html += '<hr><a href="mypage-b2c.html?tab=leave" class="muted"' + (active === 'leave' ? ' style="color:#2B3440"' : '') + '>회원 탈퇴</a>';
    side.innerHTML = html;
  }
  function initMypage() {
    var sp = new URLSearchParams(location.search);
    var b2b = document.body.getAttribute('data-b2b') === '1';
    var tab = sp.get('tab') || (b2b ? 'office' : 'info');
    document.querySelectorAll('[data-panel]').forEach(function (p) {
      p.style.display = (p.getAttribute('data-panel') === tab) ? '' : 'none';
    });
    var activeMap = { charge: 'ledger', phone: 'info' };
    if (b2b) document.body.setAttribute('data-menu', tab === 'invite' ? 'b2b7' : 'b2b6');
    document.getElementById('side').setAttribute('data-active', activeMap[tab] || tab);
    mountSide();
    var BADGE = {
      cart: '15 · 마이페이지 · 장바구니', saved: '16 · 마이페이지 · 내 저장 사건',
      invite: b2b ? '20 · 마이페이지 (B2B) · 내 초대 현황' : '17 · 마이페이지 · 내 초대 현황',
      ledger: '18 · 마이페이지 · 결제 · 이용 내역', info: '22 · 마이페이지 · 내 정보',
      pw: '23 · 마이페이지 · 비밀번호 변경', leave: '24 · 마이페이지 · 회원 탈퇴',
      charge: '29 · 마이페이지 · 이용권 충전', phone: '30 · 마이페이지 · 휴대폰 번호 변경',
      office: '19 · 마이페이지 (B2B) · 사무실 출력 정보'
    };
    if (BADGE[tab]) setBadge(BADGE[tab]);
    var pill = document.querySelector('[data-pill]');
    if (pill && b2b) pill.textContent = (tab === 'invite') ? '비즈니스 회원 (B2B)' : 'B2B 사무실 전용';
    var u = user() || doLogin('b2c');
    document.querySelectorAll('[data-user-name]').forEach(function (e) { e.textContent = u.name; });
    document.querySelectorAll('[data-user-email]').forEach(function (e) { e.textContent = u.email; });
    document.querySelectorAll('[data-user-phone]').forEach(function (e) { e.textContent = u.phone; });
    document.querySelectorAll('[data-user-join]').forEach(function (e) { e.textContent = u.join; });

    /* 장바구니 */
    var cart = LS.get('pkh_cart', []).map(findCase).filter(Boolean);
    var cartList = document.getElementById('cartList');
    if (cartList) {
      if (!cart.length) cartList.innerHTML = '<div class="mnote" style="margin:22px 0">장바구니에 담아 둔 사건이 없습니다.</div>';
      else cartList.innerHTML = cart.map(function (c) {
        return '<div class="item-row"><div class="item-main">' +
          '<div class="res-line1"><span class="pill-court">결제 전</span><span class="case-no">' + esc(caseTitle(c)) + '</span>' +
          '<span class="addr">· ' + esc(c.u) + ' · 임찰 ' + dateDot(c.d) + '</span></div>' +
          '<div class="res-line3"><span class="addr">' + esc(c.a) + '</span><span class="bar">·</span>최초 ' + won(c.ap) + ' → 최저 ' + won(c.mn) + ' (' + pct(c.mn, c.ap) + '%)<span class="bar">|</span>' + failLabel(c) + '</div>' +
          '</div><div class="item-side"><div class="row2">' +
          '<button class="btn btn-navy btn-sm" data-cart-pay="' + esc(c.k) + '">결제하기</button></div>' +
          '<button class="btn btn-line-red btn-xs" data-cart-del="' + esc(c.k) + '">삭제</button></div></div>';
      }).join('');
      var cc = document.getElementById('cartCount'); if (cc) cc.textContent = cart.length + '건';
      var cs = document.getElementById('cartSumCount'); if (cs) cs.textContent = cart.length + '건';
    }
    /* 내 저장 사건 */
    var saved = LS.get('pkh_saved', []).map(findCase).filter(Boolean);
    var savedList = document.getElementById('savedList');
    if (savedList) {
      if (!saved.length) savedList.innerHTML = '<div class="mnote" style="margin:22px 0">결제한 사건이 없습니다.</div>';
      else savedList.innerHTML = saved.map(function (c) {
        return '<div class="item-row"><div class="item-main">' +
          '<div class="res-line1"><span class="pill-open"><i></i>열람 가능</span><span class="case-no">' + esc(caseTitle(c)) + '</span>' +
          '<span class="addr">· ' + esc(c.u) + ' · 임찰 ' + dateDot(c.d) + '</span></div>' +
          '<div class="res-line3"><span class="addr">' + esc(c.a) + '</span><span class="bar">·</span>최초 ' + won(c.ap) + ' → 최저 ' + won(c.mn) + ' (' + pct(c.mn, c.ap) + '%)' +
          (c.tn ? '<span class="bar">|</span>임차인 ' + c.tn + '명' : '') + '</div>' +
          '</div><div class="item-side"><button class="btn btn-navy btn-sm" data-open="' + esc(c.k) + '">분석 보기</button>' +
          '<div class="row2"><button class="btn btn-line btn-xs" data-pdf>인쇄 PDF</button>' +
          '<button class="btn btn-line btn-xs" data-copy="' + esc(c.k) + '">URL 복사</button></div>' +
          '<button class="btn btn-line-red btn-xs" data-saved-del="' + esc(c.k) + '">삭제</button></div></div>';
      }).join('');
      var sc = document.getElementById('savedCount'); if (sc) sc.textContent = saved.length + '건';
      var sc2 = document.getElementById('savedSumCount'); if (sc2) sc2.textContent = saved.length + '건';
    }
    document.addEventListener('click', function (e) {
      var t = e.target.closest ? e.target : null; if (!t) return;
      var del = t.closest('[data-cart-del]');
      if (del) { var k = del.getAttribute('data-cart-del'); LS.set('pkh_cart', LS.get('pkh_cart', []).filter(function (x) { return x !== k; })); location.reload(); return; }
      var sdel = t.closest('[data-saved-del]');
      if (sdel) { var k2 = sdel.getAttribute('data-saved-del'); LS.set('pkh_saved', LS.get('pkh_saved', []).filter(function (x) { return x !== k2; })); location.reload(); return; }
      var pay = t.closest('[data-cart-pay]');
      if (pay) { var c = findCase(pay.getAttribute('data-cart-pay')); if (c) location.href = 'checkout.html?k=' + encodeURIComponent(c.k); return; }
      var open = t.closest('[data-open]');
      if (open) { var c2 = findCase(open.getAttribute('data-open')); if (c2) location.href = threePageHref(c2); return; }
      var cp = t.closest('[data-copy]');
      if (cp) {
        var c3 = findCase(cp.getAttribute('data-copy'));
        try { navigator.clipboard.writeText(PUBLIC_3P + c3.h); } catch (err) { }
        toast('3페이지 주소를 복사했습니다'); return;
      }
      if (t.closest('[data-pdf]')) { toast('인쇄 PDF — 3페이지에서 인쇄로 저장합니다'); return; }
      if (t.closest('[data-receipt]')) { toast('영수증 — 테스트 결제라 실제 영수증이 없습니다'); return; }
      if (t.closest('[data-copy-code]')) { try { navigator.clipboard.writeText(document.querySelector('[data-code-val]').textContent.trim()); } catch (err) { } toast('추천인 코드를 복사했습니다'); return; }
      if (t.closest('[data-copy-link]')) { toast('초대 링크를 복사했습니다 (테스트)'); return; }
      var f = t.closest('[data-filter]');
      if (f) {
        document.querySelectorAll('[data-filter]').forEach(function (x) { x.classList.remove('on'); });
        f.classList.add('on');
        var kind = f.getAttribute('data-filter');
        document.querySelectorAll('[data-ledger-row]').forEach(function (r) {
          r.style.display = (kind === 'all' || r.getAttribute('data-kind') === kind) ? '' : 'none';
        });
        return;
      }
      if (t.closest('[data-leave]')) {
        doLogout(); LS.set('pkh_paid', []); LS.set('pkh_saved', []); LS.set('pkh_cart', []);
        location.href = 'leave-complete.html'; return;
      }
      if (t.closest('[data-phone-change]')) { location.href = 'mypage-b2c.html?tab=info'; return; }
      if (t.closest('[data-save-office]')) { toast('저장했습니다 (테스트 — 실제 저장 안 됨)'); return; }
      if (t.closest('[data-reset-office]')) {
        document.querySelectorAll('.form-grid .field[contenteditable],.form-grid input').forEach(function (i) { i.value = ''; });
        toast('기본값(법률사무소 문곡)으로 되돌렸습니다'); return;
      }
      if (t.closest('[data-pick-file]')) { toast('로고 이미지 선택 — 테스트 화면입니다'); return; }
    });
  }

  /* ── 시작 ───────────────────────────────────────────────── */
  function boot() {
    window.PKH_BADGE = document.body.getAttribute('data-screen') || '';
    mountChrome();
    mountOwners();
    var page = document.body.getAttribute('data-page');
    initRadios();
    if (page === 'home') initHome();
    else if (page === 'result') initResult();
    else if (page === 'checkout') initCheckout();
    else if (page === 'complete') initComplete();
    else if (page === 'auth') initAuth();
    else if (page === 'legal') initLegal();
    else if (page === 'mypage') initMypage();
  }
  window.PKH = {
    won: won, money: money, caseTitle: caseTitle, findCase: findCase, cases: CASES,
    login: doLogin, logout: doLogout, user: user, toast: toast, search: search
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
