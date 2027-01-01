/* 2027-01-01 카카오톡 떠 있는 버튼 공용 스크립트 1벌 (사장님 지시 #130402) — pv-deploy/index.html · owner-sample.html 이 함께 읽는다.
     · index.html       : #v16-kfloat  «AI · 카톡 상담»       — 누르면 1차 AI·카톡 상담창(acOpen16)이 열린다
     · owner-sample.html: #kakao-float «카카오톡으로 문의하기» — 누르면 카카오톡 오픈채팅 새 창(href)
   전에는 두 파일에 따로 2벌로 있던 카카오톡 버튼의 CSS(접기·드래그·모바일 알약·인쇄 숨김) · 카카오 SVG ·
   접기 · 드래그 · 스크롤 따라오기 코드를 이 파일 하나로 모았다.
     · 공용 <style id="kf-shared-style"> 1회 주입(따로 CSS 파일 없음) — 아래 KF_CSS 의 «kf-shared-css-begin» ~ «kf-shared-css-end» 사이
     · 화면마다 다른 것(아이디·클래스·문구·aria-label·클릭 동작·href·z-index·top·검색창 겹침 숨김·저장 키)은
       각 HTML 안 window.KakaoFloat.mount({...}) 옵션으로만 준다.
     · 접힘·옮긴 자리는 두 화면이 전과 같은 localStorage 키(pkh_kakao_float_v1)에 {coll, moved, x, y} 로 저장한다. */
(function () {
  "use strict";
  var STORE_KEY = 'pkh_kakao_float_v1';   /* 접힘·옮긴 자리 저장 키(두 화면 공통, 기존 키 그대로) */
  var EDGE = 8;                           /* 화면 가장자리에 남기는 여백(px) — 버튼이 화면 밖으로 나가지 않게 */
  var GAP_END = 20;                       /* 바닥까지 내려왔을 때 창 아래에서 띄우는 높이(px) */
  /* 카카오톡 말풍선 아이콘 — 두 화면이 같은 SVG 1개를 쓴다(.kf-ic 안에 비어 있을 때 채운다) */
  var ICON_SVG = '<svg viewBox="0 0 24 24" width="18" height="18"><path fill="#FEE500" d="M12 3.2c-5.1 0-9.2 3.2-9.2 7.1 0 2.5 1.5 4.7 3.8 6.1l-.9 3.5c-.1.3.2.5.5.3l4.1-2.4c.6.1 1.1.2 1.7.2 5.1 0 9.2-3.2 9.2-7.1S17.1 3.2 12 3.2z"/></svg>';
  /* 공용 스타일 — 두 화면의 클래스(#v16-root .v16-kfloat · .kakao-float)를 함께 적는다.
     화면별로 다르던 값(좁은 화면 알약 모양·글꼴)만 클래스별 규칙으로 나눠 둔다.
     z-index 와 top 은 mount 옵션(z · top)에서 버튼 인라인 스타일로 준다. */
  var KF_CSS = `
/* kf-shared-css-begin */
#v16-root .v16-kfloat,
.kakao-float { position: fixed; right: 0; top: var(--kf-top, 120px); transition: top 0.12s ease-out; display: flex; flex-direction: column; align-items: center; gap: 5px; width: 66px; padding: 9px 4px 8px; background: #FEE500; color: #191600; text-decoration: none; border-radius: 14px 0 0 14px; box-shadow: 0 8px 22px rgba(0,0,0,.24); font-size: 10.4px; font-weight: 900; line-height: 1.2; letter-spacing: -.03em; text-align: center; touch-action: none; cursor: grab; -webkit-user-select: none; user-select: none; -webkit-user-drag: none; }
.kakao-float { font-family: var(--serif); }
#v16-root .v16-kfloat:hover,
.kakao-float:hover { background: #FFEB3B; }
#v16-root .v16-kfloat .kf-ic,
.kakao-float .kf-ic { display: flex; align-items: center; justify-content: center; width: 28px; height: 28px; border-radius: 50%; background: #191600; }
#v16-root .v16-kfloat .kf-ic svg,
.kakao-float .kf-ic svg { display: block; }
#v16-root .v16-kfloat .kf-tx,
.kakao-float .kf-tx { white-space: nowrap; }
#v16-root .v16-kfloat .kf-min,
.kakao-float .kf-min { position: absolute; top: -8px; left: -8px; width: 22px; height: 22px; padding: 0; margin: 0; border: 1px solid rgba(25,22,0,.3); border-radius: 50%; background: #FFFFFF; color: #191600; font: inherit; font-size: 14px; font-weight: 900; line-height: 1; display: flex; align-items: center; justify-content: center; cursor: pointer; box-shadow: 0 2px 6px rgba(0,0,0,.25); z-index: 2; touch-action: manipulation; }
#v16-root .v16-kfloat .kf-min:hover,
.kakao-float .kf-min:hover { background: #F2F2F2; }
#v16-root .v16-kfloat.kf-collapsed,
.kakao-float.kf-collapsed { width: 40px; height: 40px; padding: 6px; gap: 0; justify-content: center; border-radius: 50%; }
#v16-root .v16-kfloat.kf-collapsed .kf-tx,
.kakao-float.kf-collapsed .kf-tx { display: none; }
#v16-root .v16-kfloat.kf-drag,
.kakao-float.kf-drag { transition: none; cursor: grabbing; }
#v16-root .v16-kfloat.kf-hide,
.kakao-float.kf-hide { opacity: 0; visibility: hidden; pointer-events: none; transition: opacity .18s ease, top .12s ease-out; }
@media (max-width: 1099px) {
  #v16-root .v16-kfloat { right: 8px; flex-direction: row; border-radius: 999px; width: auto; padding: 7px 5px 7px 4px; font-size: 11.5px; letter-spacing: -.05em; gap: 2px; }
  #v16-root .v16-kfloat .kf-ic { width: 18px; height: 18px; }
  #v16-root .v16-kfloat .kf-ic svg { width: 12px; height: 12px; }
  #v16-root .v16-kfloat .kf-tx br { display: none; }
}
@media (max-width: 1099px) {
  .kakao-float { transform: none; flex-direction: row; border-radius: 999px; width: auto; padding: 8px 13px 8px 8px; font-size: 11.6px; gap: 6px; position: fixed; right: 8px; }
  .kakao-float .kf-tx br { display: none; }
}
@media print {
  #v16-root .v16-kfloat,
  .kakao-float { display: none !important; }
}
/* kf-shared-css-end */
`;
  var insts = {};        /* 아이디 → {el, opts} — 지금 화면에 살아 있는 버튼 */
  var listening = false;

  function ensureStyle() {
    /* 공용 <style id="kf-shared-style"> 은 한 번만 넣는다 */
    if (document.getElementById('kf-shared-style')) return;
    var st = document.createElement('style');
    st.id = 'kf-shared-style';
    st.textContent = KF_CSS;
    (document.head || document.documentElement).appendChild(st);
  }
  function storeKey(opts) { return (opts && opts.storeKey) || STORE_KEY; }
  function readState(opts) {
    try {
      var o = JSON.parse(localStorage.getItem(storeKey(opts)) || '{}');
      return o && typeof o === 'object' ? o : {};
    } catch (e) { return {}; }
  }
  function saveState(opts, o) {
    try { localStorage.setItem(storeKey(opts), JSON.stringify(o)); } catch (e) { }
  }
  function clamp(el, x, y) {
    /* 상하좌우 경계 안으로 가둔다 — 화면 밖 0 · 접기 단추 잘림 0 */
    var w = el.offsetWidth, h = el.offsetHeight;
    var vw = window.innerWidth, vh = window.innerHeight;
    var loX = vw - w - EDGE >= EDGE ? EDGE : 0;
    var hiX = Math.max(loX, vw - w);
    var loY = vh - h - EDGE >= EDGE ? EDGE : 0;
    var hiY = Math.max(loY, vh - h);
    return { x: Math.round(Math.min(hiX, Math.max(loX, x))), y: Math.round(Math.min(hiY, Math.max(loY, y))) };
  }
  function look(inst) {
    /* 저장된 접힘(coll)·옮긴 자리(moved)를 버튼에 반영한다 */
    var el = inst.el, opts = inst.opts;
    var st = readState(opts);
    var mini = el.querySelector('.kf-min');
    var on = !!st.coll;
    el.classList.toggle('kf-collapsed', on);
    if (mini) {
      mini.textContent = on ? '+' : '−';
      mini.setAttribute('aria-label', on ? '카카오톡 버튼 펼치기' : '카카오톡 버튼 접기');
      mini.setAttribute('aria-expanded', on ? 'false' : 'true');
      mini.setAttribute('title', on ? '펼치기' : '접기');
    }
    if (st.moved) {
      var c = clamp(el, Number(st.x) || 0, Number(st.y) || 0);
      el.style.right = 'auto';
      el.style.left = c.x + 'px';
      el.style.top = c.y + 'px';
    } else {
      el.style.left = '';
      el.style.right = '';
    }
  }
  function place(inst) {
    /* 옮긴 자리가 있으면 그 자리를 경계 안으로만 다듬고, 없으면 스크롤 진행률만큼 위(120/110) → 아래(창높이-버튼높이-20)로 조금씩 내린다 */
    var el = inst.el, opts = inst.opts;
    if (el.style.left) {
      var c = clamp(el, parseFloat(el.style.left) || 0, parseFloat(el.style.top) || 0);
      el.style.left = c.x + 'px';
      el.style.top = c.y + 'px';
      return;
    }
    var h = el.offsetHeight;
    if (!h) return;
    var de = document.documentElement;
    var max = de.scrollHeight - window.innerHeight;
    var p = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
    var s = window.innerWidth <= 1099 ? 110 : (opts.top || 120);
    var e = window.innerHeight - h - GAP_END;
    if (e < s) e = s;
    el.style.top = Math.round(s + (e - s) * p) + 'px';
  }
  function overlap(inst) {
    /* 좁은 화면(<=1099px)에서만: 따라오는 버튼이 검색창(#qa-search-wrap)과 겹치면 잠깐 숨긴다(kf-hide) */
    var el = inst.el, opts = inst.opts;
    if (!opts.hideWrap) return;
    var wrap = document.querySelector(opts.hideWrap);
    if (!wrap) return;
    if (window.innerWidth > 1099 || el.style.left) { el.classList.remove('kf-hide'); return; }
    var a = el.getBoundingClientRect(), b = wrap.getBoundingClientRect();
    var hit = !(a.right < b.left || a.left > b.right || a.bottom < b.top || a.top > b.bottom);
    el.classList.toggle('kf-hide', hit);
  }
  function update() {
    for (var id in insts) {
      if (!Object.prototype.hasOwnProperty.call(insts, id)) continue;
      var inst = insts[id];
      if (!inst || !inst.el || !document.documentElement.contains(inst.el)) continue;
      place(inst);
      overlap(inst);
    }
  }
  function bind(el, opts) {
    /* 접기 단추(−) — 여는 것은 아니고 접기/펼치기만 한다. 누를 때 상담창·카카오 창이 함께 열리지 않게 막는다 */
    var mini = el.querySelector('.kf-min');
    if (mini) {
      mini.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      mini.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var st = readState(opts);
        st.coll = st.coll ? 0 : 1;
        saveState(opts, st);
        var inst = insts[opts.id];
        if (inst) look(inst);
        update();
      });
    }
    el.addEventListener('dragstart', function (e) { e.preventDefault(); });
    var drag = null;
    function move(e) {
      if (!drag || e.pointerId !== drag.id) return;
      var dx = e.clientX - drag.sx, dy = e.clientY - drag.sy;
      if (!drag.on && Math.sqrt(dx*dx+dy*dy) < 6) return;   /* 6px 미만 흔들림은 클릭으로 본다 */
      if (!drag.on) {
        drag.on = true;
        el.classList.add('kf-drag');
        el.style.transition = 'none';
      }
      var c = clamp(el, drag.x + dx, drag.y + dy);
      el.style.right = 'auto';
      el.style.left = c.x + 'px';
      el.style.top = c.y + 'px';
      e.preventDefault();
    }
    function end(e) {
      if (!drag || e.pointerId !== drag.id) return;
      var d = drag;
      drag = null;
      try { el.releasePointerCapture(e.pointerId); } catch (x) { }
      if (!d.on) return;
      el.classList.remove('kf-drag');
      el.style.transition = '';
      var r = el.getBoundingClientRect();
      var st = readState(opts);
      st.moved = 1;
      st.x = Math.round(r.left);
      st.y = Math.round(r.top);
      saveState(opts, st);
      el.__kfSkip = 1;   /* 끌고 놓은 직후의 클릭 한 번은 «누르기»로 보지 않는다 */
      setTimeout(function () { el.__kfSkip = 0; }, 80);
      update();
    }
    el.addEventListener('pointerdown', function (e) {
      if (e.pointerType === 'mouse' && e.button !== 0) return;
      if (mini && (e.target === mini || (e.target.closest && e.target.closest('.kf-min')))) return;
      var r = el.getBoundingClientRect();
      drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, x: r.left, y: r.top, on: false };
      try { el.setPointerCapture(e.pointerId); } catch (x) { }
    });
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', end);
    el.addEventListener('pointercancel', end);
    el.addEventListener('click', function (e) {
      if (opts.href) {
        /* 링크 버튼(소유자 화면) — 끌고 놓은 직후의 클릭만 막고, 평소에는 앵커 기본 동작(새 창)에 맡긴다 */
        if (el.__kfSkip) { e.preventDefault(); e.stopPropagation(); el.__kfSkip = 0; }
        return;
      }
      if (mini && e.target && e.target.closest && e.target.closest('.kf-min')) return;
      e.preventDefault();
      if (el.__kfSkip) { e.stopPropagation(); el.__kfSkip = 0; return; }
      if (typeof opts.onClick === 'function') opts.onClick(e);
    }, true);
    if (!opts.href) {
      el.addEventListener('keydown', function (e) {
        if (e.target !== el) return;
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); if (typeof opts.onClick === 'function') opts.onClick(e); }
      });
    }
  }
  function fill(el, opts) {
    /* 화면별 차이(클래스·문구·aria-label·링크·z-index·top)를 옵션에서 버튼에 반영한다.
       HTML 마크업에도 같은 값이 적혀 있지만, 값의 정본은 이 옵션이다. */
    if (opts.cls) {
      var cs = String(opts.cls).split(/\s+/);
      for (var i = 0; i < cs.length; i++) if (cs[i]) el.classList.add(cs[i]);
    }
    var tx = el.querySelector('.kf-tx');
    if (opts.text && tx) tx.innerHTML = opts.text;
    if (opts.ariaLabel) el.setAttribute('aria-label', opts.ariaLabel);
    if (opts.href) {
      el.setAttribute('href', opts.href);
      el.setAttribute('target', opts.target || '_blank');
      el.setAttribute('rel', opts.rel || 'noopener');
      el.setAttribute('draggable', 'false');
    }
    if (opts.z) el.style.zIndex = String(opts.z);
    if (opts.top) el.style.setProperty('--kf-top', opts.top + 'px');
    var ic = el.querySelector('.kf-ic');
    if (ic && !ic.firstChild) ic.innerHTML = ICON_SVG;
    if (!el.querySelector('.kf-min')) {
      var mini = document.createElement('button');
      mini.type = 'button';
      mini.className = 'kf-min' + (opts.noPrint ? ' no-print' : '');
      if (opts.minId) mini.id = opts.minId;
      mini.setAttribute('aria-label', '카카오톡 버튼 접기');
      mini.setAttribute('aria-expanded', 'true');
      mini.setAttribute('title', '접기');
      mini.textContent = '−';
      el.appendChild(mini);
    }
  }
  function mount(opts) {
    /* 화면이 버튼을 붙일 때 부르는 유일한 함수. 옵션:
       id(버튼 아이디) · minId(접기 단추 아이디) · cls(클래스) · text(문구 HTML) · ariaLabel ·
       href·target·rel(링크 버튼) · onClick(누르면 할 일) · top(맨 위 시작 높이, 기본 120) · z(z-index) ·
       hideWrap(좁은 화면에서 겹치면 숨길 요소 선택자) · storeKey(저장 키) · noPrint */
    opts = opts || {};
    if (!opts.id) return null;
    ensureStyle();
    var el = document.getElementById(opts.id);
    if (!el) return null;
    fill(el, opts);
    insts[opts.id] = { el: el, opts: opts };
    if (!el.__kfInit) {
      el.__kfInit = 1;
      bind(el, opts);
    }
    if (!listening) {
      listening = true;
      window.addEventListener('scroll', update, { passive: true });
      window.addEventListener('resize', update);
    }
    look(insts[opts.id]);
    update();
    return el;
  }

  ensureStyle();
  window.KakaoFloat = { mount: mount, update: update };
})();
