/* 2026-12-30 메모장 패널 공용 스크립트 1벌 — 4p-sample.html · registry-sample.html · owner-sample.html 이 함께 읽는다.
   화면 차이는 <script> 속성 4개로만 가른다: data-page(저장 페이지 이름) · data-variant(bar|inline|fixed) ·
   data-admin(pkh|off) · data-owner-link(admin 이면 «작업중» 메뉴의 소유자 화면 칸에 ?admin=1) */
(function () {
  'use strict';
  var CS = document.currentScript || (function () { var a = document.getElementsByTagName('script'); return a[a.length - 1]; })();
  function cfg(name, dflt) { try { var v = CS && CS.getAttribute(name); return (v === null || v === undefined || v === '') ? dflt : v; } catch (e) { return dflt; } }
  var PAGE = cfg('data-page', '');
  var VARIANT = cfg('data-variant', 'fixed');
  var ADMIN = (cfg('data-admin', 'pkh') === 'off') ? false : !!window.PKH_ADMIN;
  var OWNER_LINK = cfg('data-owner-link', '') === 'admin' ? 'owner-sample.html?admin=1' : 'owner-sample.html';
  var MEMO_URL = 'https://script.google.com/macros/s/AKfycbz_GiJwaZUziPh2M8viNBR-SWnsxwH6jZFHeOgVAo4YjplXQNmncVfEzT4oQxXPIOp7tQ/exec';
  var ALWAYS = false;
  var EMBED = true;
  try { EMBED = window.self !== window.top; } catch (e) { EMBED = true; }
  var S = { items: [], busy: false, timer: null, err: '' };

  var TOOLBAR_HTML = `<div class="pv-tools ${VARIANT}" id="pv-tools" hidden>
<button type="button" class="pv-memo-btn" id="pv-memo-btn" aria-haspopup="dialog" aria-controls="pv-memo-bg" onclick="pvMemoOpen()">📝 메모장</button>
<div class="pv-work" id="pv-work">
<button type="button" class="pv-work-btn" id="pv-work-btn" aria-expanded="false" aria-controls="pv-work-panel" onclick="pvWork()">작업중</button>
<div class="pv-panel" id="pv-work-panel" role="dialog" aria-label="작업중 메뉴" hidden>
<div class="pv-p-head"><b>작업중</b><span>화면 이동</span><button type="button" class="pv-p-close" onclick="pvWork(false)" aria-label="닫기">✕</button></div>
<div class="pv-p-sec">화면 이동</div>
<div class="pv-p-tabs">
<a class="pv-p-tab" href="index.html">1. 사건검색</a>
<a class="pv-p-tab" href="${OWNER_LINK}">🚇 소유자·채무자</a>
<a class="pv-p-tab" href="registry-sample.html">📑 등기부등본</a>
<a class="pv-p-tab" href="4p-sample.html">📄 4페이지 리포트</a>
</div>
<div class="pv-p-foot">이 화면: ${PAGE}</div>
</div>
</div>
</div>`;
  var DIALOG_HTML = `<div class="pv-memo-bg" id="pv-memo-bg" hidden>
<div class="pv-memo" role="dialog" aria-modal="true" aria-labelledby="pv-memo-title">
<div class="pv-memo-head">
<div class="pv-memo-ttl"><b id="pv-memo-title">📝 메모장</b><span id="pv-memo-sub">저장 페이지: ${PAGE} · 저장하면 구글 메모장에 바로 기록됩니다</span></div>
<div class="pv-memo-hr"><button type="button" class="pv-memo-x" onclick="pvMemoClose()" aria-label="닫기">✕</button></div>
</div>
<div class="pv-memo-grid">
<section class="pv-pane">
<div class="pv-pane-h"><b>① 공통 메모장</b><span>모든 화면에서 함께 봅니다</span></div>
<div class="pv-list" id="pv-list-common"><div class="pv-empty">불러오는 중…</div></div>
<label class="pv-lbl" for="pv-ta-common">공통으로 고칠 내용</label>
<textarea class="pv-ta" id="pv-ta-common" rows="4" placeholder="예) 모든 화면에서 표의 상하 여백을 조금 더 줄여 주세요"></textarea>
<div class="pv-row"><span class="pv-hint" id="pv-hint-common"></span><button type="button" class="pv-save" id="pv-save-common" onclick="pvMemoSave('common')">저장</button></div>
</section>
<section class="pv-pane">
<div class="pv-pane-h"><b>② 이 페이지 메모장</b><span id="pv-page-name">저장 페이지: ${PAGE}</span></div>
<div class="pv-list" id="pv-list-page"><div class="pv-empty">불러오는 중…</div></div>
<label class="pv-lbl" for="pv-ta-page">이 화면만 고칠 내용</label>
<textarea class="pv-ta" id="pv-ta-page" rows="4" placeholder="예) 이 표의 «확인 필요» 칸을 두 줄로 줄여 주세요"></textarea>
<div class="pv-row"><span class="pv-hint" id="pv-hint-page"></span><button type="button" class="pv-save" id="pv-save-page" onclick="pvMemoSave('page')">저장</button></div>
</section>
</div>
<div class="pv-memo-foot"><span>저장하면 구글 메모장에 바로 기록됩니다 · 열어 둔 동안 20초마다 최신 목록을 다시 불러옵니다</span><button type="button" class="pv-refresh" onclick="pvMemoLoad()">↻ 새로고침</button></div>
</div>
</div>`;
  var mount = document.getElementById('pv-tools-mount');
  if (mount) { mount.insertAdjacentHTML('beforebegin', TOOLBAR_HTML); mount.parentNode.removeChild(mount); }
  else { document.body.insertAdjacentHTML('afterbegin', TOOLBAR_HTML); }
  document.body.insertAdjacentHTML('beforeend', DIALOG_HTML);

  function byId(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }
  function two(n) { return ('0' + n).slice(-2); }

  function pageKey(p) {
    var raw = String(p == null ? '' : p).trim();
    var s = raw.replace(/\s+/g, '');
    if (!s || /^(공통|공통메모|공통메모장|common|all|전체)$/i.test(s)) return '공통';
    s = s.replace(/페이지$/, '');
    if (/^[1-5]$/.test(s)) return s + '페이지';
    if (/^등기부등본(보기|분석표|요약)?$/.test(s)) return '등기부등본 보기';
    if (/^소유자(노선도|·채무자화면|채무자화면)(샘플)?(v[0-9]{0,2})?$/.test(s)) return '소유자·채무자 화면';
    return raw;
  }

  function norm(it) {
    if (it == null) return null;
    if (typeof it === 'string') return { page: '공통', memo: it, time: '', row: 0 };
    if (Object.prototype.toString.call(it) === '[object Array]') {
      return { page: String(it[0] || ''), memo: String(it[1] || ''), time: String(it[2] || ''), row: 0 };
    }
    var page = it.page != null ? it.page : (it['페이지'] != null ? it['페이지'] : '');
    var memo = it.memo != null ? it.memo
      : (it['메모'] != null ? it['메모']
        : (it.content != null ? it.content : (it.text != null ? it.text : (it['내용'] != null ? it['내용'] : ''))));
    var time = it.time != null ? it.time
      : (it['시간'] != null ? it['시간']
        : (it.date != null ? it.date : (it.at != null ? it.at : (it.timestamp != null ? it.timestamp : ''))));
    return { page: String(page), memo: String(memo), time: String(time), row: parseInt(it.row, 10) || 0 };
  }

  function timeText(t) {
    var s = String(t || '').trim();
    if (!s) return '';
    var d = new Date(s);
    if (!isNaN(d.getTime())) return two(d.getMonth() + 1) + '-' + two(d.getDate()) + ' ' + two(d.getHours()) + ':' + two(d.getMinutes());
    return s.length > 20 ? s.slice(0, 20) : s;
  }

  function drawList(id, list, limit) {
    var box = byId(id);
    if (!box) return;
    if (!list.length) {
      box.innerHTML = '<div class="pv-empty">' + (S.err ? '아직 불러오지 못했습니다. [↻ 새로고침]을 눌러 주세요.' : '저장된 메모가 없습니다.') + '</div>';
      return;
    }
    var arr = list.slice().reverse();
    var more = '';
    if (arr.length > limit) {
      more = '<div class="pv-more">최근 ' + limit + '건만 보입니다 (전체 ' + arr.length + '건)</div>';
      arr = arr.slice(0, limit);
    }
    box.innerHTML = arr.map(function (x) {
      var t = timeText(x.time);
      return '<div class="pv-item">' + (t ? '<span class="t">' + esc(t) + '</span>' : '') +
        '<div class="m">' + esc(x.memo) + '</div></div>';
    }).join('') + more;
  }

  function render() {
    var pn = byId('pv-page-name');
    if (pn) pn.textContent = '저장 페이지: ' + PAGE;
    var common = [], mine = [];
    (S.items || []).forEach(function (x) {
      var k = pageKey(x.page);
      if (k === '공통') common.push(x);
      else if (k === PAGE) mine.push(x);
    });
    drawList('pv-list-common', common, 30);
    drawList('pv-list-page', mine, 30);
  }

  function load() {
    return fetch(MEMO_URL, { method: 'GET', cache: 'no-store' })
      .then(function (r) {
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.text();
      })
      .then(function (t) {
        var j = null;
        try { j = JSON.parse(t); } catch (e) { throw new Error('시트 응답을 읽지 못했습니다'); }
        if (!j || j.ok === false) throw new Error('시트 응답 오류');
        var arr = j.items || j.list || j.rows || [];
        S.items = (arr || []).map(norm).filter(function (x) { return x && x.memo; });
        S.err = '';
        render();
        return S.items;
      })
      .catch(function (e) {
        S.err = (e && e.message) ? e.message : '연결 실패';
        render();
        throw e;
      });
  }

  function post(payload) {
    var body = JSON.stringify(payload);
    function resendNoCors() {
      return fetch(MEMO_URL, {
        method: 'POST',
        mode: 'no-cors',
        headers: { 'Content-Type': 'text/plain;charset=utf-8' },
        body: body
      }).then(function () { return { ok: null, unverified: true }; });
    }
    return fetch(MEMO_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain;charset=utf-8' },
      body: body,
      redirect: 'follow'
    }).then(function (r) {
      return r.text().then(function (t) { return { status: r.status, text: t }; });
    }, function () {
      return null;
    }).then(function (o) {
      if (!o) return resendNoCors();
      if (!o.status || o.status >= 400) throw new Error('시트 응답 HTTP ' + o.status);
      var j = null;
      try { j = JSON.parse(o.text); } catch (e) { }
      if (!j) {
        var m = String(o.text || '').match(/Exception:[^<]{0,300}/);
        var msg = m ? m[0].replace(/\s+/g, ' ').split('Required permissions')[0].trim() : '시트가 저장을 받지 못했습니다(응답 형식 오류)';
        if (msg.length > 120) msg = msg.slice(0, 120) + '…';
        throw new Error(msg);
      }
      if (j.ok === false) throw new Error(j.error ? ('시트: ' + j.error) : '시트가 저장을 거부했습니다');
      return j;
    });
  }

  function taEl(w) { return byId(w === 'common' ? 'pv-ta-common' : 'pv-ta-page'); }
  function hintEl(w) { return byId(w === 'common' ? 'pv-hint-common' : 'pv-hint-page'); }
  function saveBtn(w) { return byId(w === 'common' ? 'pv-save-common' : 'pv-save-page'); }
  function setHint(w, t) { var el = hintEl(w); if (el) el.textContent = t || ''; }

  function save(w) {
    if (S.busy) return;
    var page = (w === 'common') ? '공통' : PAGE;
    var ta = taEl(w);
    var memo = (ta && ta.value ? ta.value : '').trim();
    if (!memo) {
      setHint(w, '적은 내용이 없습니다. 한 줄이라도 적어 주세요.');
      if (ta) ta.focus();
      return;
    }
    var beforeRow = 0;
    (S.items || []).forEach(function (x) { var r = parseInt(x.row, 10) || 0; if (r > beforeRow) beforeRow = r; });
    S.busy = true;
    var btn = saveBtn(w);
    if (btn) { btn.disabled = true; btn.textContent = '저장 중…'; }
    setHint(w, '저장 중…');
    post({ page: page, memo: memo }).then(function () {
      return load().then(function (list) {
        var hit = null;
        (list || []).forEach(function (x) {
          if (String(x.memo).trim() !== memo) return;
          if (pageKey(x.page) !== pageKey(page)) return;
          var r = parseInt(x.row, 10) || 0;
          if (r && r <= beforeRow) return;
          hit = x;
        });
        if (!hit) {
          setHint(w, '⚠️ 저장하지 못했습니다 — 시트 목록에서 확인되지 않습니다. 적은 내용은 그대로 두었습니다. 잠시 뒤 [저장]을 다시 눌러 주세요.');
          return;
        }
        if (ta) ta.value = '';
        setHint(w, '저장했습니다. (' + page + ')');
      }, function () {
        setHint(w, '저장 요청은 보냈지만 목록을 확인하지 못했습니다 — 잠시 뒤 [↻ 새로고침]으로 확인해 주세요. 적은 내용은 그대로 두었습니다.');
      });
    }).catch(function (e) {
      setHint(w, '⚠️ 저장하지 못했습니다 — ' + ((e && e.message) || '연결 오류') + ' · 적은 내용은 그대로 두었습니다.');
    }).then(function () {
      S.busy = false;
      if (btn) { btn.disabled = false; btn.textContent = '저장'; }
    });
  }

  function stopTimer() { if (S.timer) { clearInterval(S.timer); S.timer = null; } }

  function openMemo() {
    var bg = byId('pv-memo-bg');
    if (!bg) return;
    bg.hidden = false;
    var sub = byId('pv-memo-sub');
    if (sub) sub.textContent = '저장 페이지: ' + PAGE + ' · 저장하면 구글 메모장에 바로 기록됩니다';
    load().catch(function () { });
    stopTimer();
    S.timer = setInterval(function () { load().catch(function () { }); }, 20000);
  }

  function closeMemo() {
    var bg = byId('pv-memo-bg');
    if (!bg) return;
    bg.hidden = true;
    stopTimer();
  }

  function work(force) {
    var p = byId('pv-work-panel'), b = byId('pv-work-btn');
    if (!p) return;
    var open = (typeof force === 'boolean') ? force : p.hidden;
    p.hidden = !open;
    if (b) b.setAttribute('aria-expanded', open ? 'true' : 'false');
  }

  window.pvMemoOpen = openMemo;
  window.pvMemoClose = closeMemo;
  window.pvMemoLoad = function () { load().catch(function () { }); };
  window.pvMemoSave = save;
  window.pvWork = work;

  var bgEl = byId('pv-memo-bg');
  if (bgEl) bgEl.addEventListener('click', function (e) { if (e.target === bgEl) closeMemo(); });

  document.addEventListener('click', function (e) {
    var p = byId('pv-work-panel');
    if (!p || p.hidden) return;
    var w = byId('pv-work');
    if (w && e.target && w.contains(e.target)) return;
    work(false);
  });

  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    var bg = byId('pv-memo-bg');
    if (bg && !bg.hidden) { closeMemo(); return; }
    work(false);
  });

  var tools = byId('pv-tools');
  if (tools && !EMBED && (ALWAYS || ADMIN)) tools.hidden = false;
})();
