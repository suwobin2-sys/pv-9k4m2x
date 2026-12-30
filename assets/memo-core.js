/* 2026-12-30 메모장·핀·음성·사진 공용 스크립트 1벌 — index.html · adm-9k4m2x-lock.html(관리자 원본) · assets/memo-panel.js 가 함께 읽는다.
   MEMO_URL · 시트 통신(post·v29Ready) · 사진 압축(readImageFile·fitImage·encodeAt) · 음성입력 · 화면 핀 · 저장·수정·삭제를
   여기 한 곳에서만 고친다. 화면마다 다른 것은 PVMemoCore.make({...}) 설정으로 넘긴다:
   prefix(v22|memo) · state(S) · pageName · render · stateId · pinLayerId · pinBarId · pinModeClass · pinBadgeClass · lb · fbAttr */
(function () {
  'use strict';

  var URL = 'https://script.google.com/macros/s/AKfycbz_GiJwaZUziPh2M8viNBR-SWnsxwH6jZFHeOgVAo4YjplXQNmncVfEzT4oQxXPIOp7tQ/exec';
  var V29_OK = null;

  function byId(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function two(n) { return ('0' + n).slice(-2); }
  function charsT(n) { return String(Number(n) || 0).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  function pageKey(p) {
    var raw = String(p == null ? '' : p).trim();
    var s = raw.replace(/\s+/g, '');
    if (!s || /^(공통|공통메모|공통메모장|common|all|전체)$/i.test(s)) return '공통';
    s = s.replace(/페이지$/, '');
    if (/^[1-5]$/.test(s)) return s + '페이지';
    if (/^3-?4$/.test(s)) return '3페이지';
    if (/^등기부등본(보기|분석표|요약)?$/.test(s)) return '등기부등본 보기';
    if (/^소유자(노선도|·채무자화면|채무자화면)(샘플)?(v[0-9]{0,2})?$/.test(s)) return '소유자·채무자 화면';
    return raw;
  }

  function norm(it) {
    if (it == null) return null;
    if (typeof it === 'string') return { page: '공통', memo: it, time: '', image: '', row: 0, photo: false };
    if (Object.prototype.toString.call(it) === '[object Array]') {
      return { page: String(it[0] || ''), memo: String(it[1] || ''), time: String(it[2] || ''), image: String(it[3] || ''), row: 0, photo: false };
    }
    var page = it.page != null ? it.page : (it['페이지'] != null ? it['페이지'] : '');
    var memo = it.memo != null ? it.memo
      : (it['메모'] != null ? it['메모']
        : (it.content != null ? it.content : (it.text != null ? it.text : (it['내용'] != null ? it['내용'] : ''))));
    var time = it.time != null ? it.time
      : (it['시간'] != null ? it['시간']
        : (it.date != null ? it.date : (it.at != null ? it.at : (it.timestamp != null ? it.timestamp : ''))));
    var image = it.image != null ? it.image
      : (it['이미지'] != null ? it['이미지']
        : (it.imageUrl != null ? it.imageUrl : (it['사진'] != null ? it['사진'] : '')));
    var row = it.row != null ? (parseInt(it.row, 10) || 0) : 0;
    var photo = !!it.photo || (it.hasImage != null ? !!it.hasImage : false);
    return { page: String(page), memo: String(memo), time: String(time), image: String(image), row: row, photo: photo };
  }

  function timeText(t) {
    var s = String(t || '').trim();
    if (!s) return '';
    var d = new Date(s);
    if (!isNaN(d.getTime())) return two(d.getMonth() + 1) + '-' + two(d.getDate()) + ' ' + two(d.getHours()) + ':' + two(d.getMinutes());
    return s.length > 20 ? s.slice(0, 20) : s;
  }

  function thumbUrl(u) {
    var s = String(u || '');
    var m = s.match(/[?&]id=([A-Za-z0-9_-]+)/) || s.match(/\/d\/([A-Za-z0-9_-]+)/);
    return m ? 'https://drive.google.com/thumbnail?id=' + m[1] + '&sz=1600' : '';
  }

  function post(payload) {
    var body = JSON.stringify(payload);
    function resendNoCors() {
      return fetch(URL, {
        method: 'POST',
        mode: 'no-cors',
        headers: { 'Content-Type': 'text/plain;charset=utf-8' },
        body: body
      }).then(function () { return { ok: null, unverified: true }; });
    }
    return fetch(URL, {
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
        try { console.warn('[메모장] 시트 저장 응답 전문:', String(o.text || '').slice(0, 600)); } catch (e2) { }
        throw new Error(msg);
      }
      if (j.ok === false) throw new Error(j.error ? ('시트: ' + j.error) : '시트가 저장을 거부했습니다');
      return j;
    });
  }

  function v29Ready() {
    if (V29_OK !== null) return Promise.resolve(V29_OK);
    return fetch(URL + '?ping=v29', { method: 'GET', cache: 'no-store' })
      .then(function (r) { return r.json(); })
      .then(function (j) { V29_OK = !!(j && Number(j.v) >= 29); return V29_OK; })
      .catch(function () { V29_OK = false; return false; });
  }

  var IMG_MAX_W = 1400, IMG_MAX_H = 1400;
  var IMG_MAX_CHARS = 40000;
  var IMG_SAFE_CHARS = 38000;
  var IMG_KEEP_CHARS = 20000;
  var IMG_TYPE = (function () {
    try {
      var c = document.createElement('canvas'); c.width = 1; c.height = 1;
      return /^data:image\/webp/.test(c.toDataURL('image/webp')) ? 'image/webp' : 'image/jpeg';
    } catch (e) { return 'image/jpeg'; }
  })();

  function encodeAt(img, w0, h0, scale, q) {
    var cw = Math.max(1, Math.round(w0 * scale));
    var ch = Math.max(1, Math.round(h0 * scale));
    var cv = document.createElement('canvas');
    cv.width = cw; cv.height = ch;
    var ctx = cv.getContext('2d');
    if (!ctx) return null;
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, cw, ch);
    ctx.drawImage(img, 0, 0, cw, ch);
    var data = '';
    try { data = cv.toDataURL(IMG_TYPE, q); } catch (e) { data = ''; }
    if (!data) return null;
    return { dataUrl: data, mime: IMG_TYPE, w: cw, h: ch, chars: data.length, resized: true };
  }

  function fitImage(img, w0, h0, safeChars) {
    var fit = Math.min(IMG_MAX_W / w0, IMG_MAX_H / h0, 1);
    var best = encodeAt(img, w0, h0, fit, 0.78);
    if (best && best.chars <= safeChars) return best;
    var lo = 0.12, hi = 1.0, okBest = null, mid, i, cur;
    for (i = 0; i < 6; i++) {
      mid = (lo + hi) / 2;
      cur = encodeAt(img, w0, h0, fit * mid, 0.62);
      if (cur && cur.chars <= safeChars) { okBest = cur; lo = mid; } else { hi = mid; }
    }
    if (!okBest) return best || encodeAt(img, w0, h0, fit * 0.12, 0.5);
    var up = encodeAt(img, w0, h0, okBest.w / w0, 0.78);
    if (up && up.chars <= safeChars) return up;
    return okBest;
  }

  function readImageFile(file) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onerror = function () { reject(new Error('사진을 읽지 못했습니다')); };
      fr.onload = function () {
        var raw = String(fr.result || '');
        var img = new Image();
        img.onerror = function () { reject(new Error('사진 형식을 읽지 못했습니다')); };
        img.onload = function () {
          var w0 = img.naturalWidth || img.width || 0;
          var h0 = img.naturalHeight || img.height || 0;
          var mime0 = file.type || 'image/png';
          if (!w0 || !h0) { reject(new Error('사진 크기를 읽지 못했습니다')); return; }
          if (raw.length <= IMG_KEEP_CHARS && (mime0 === 'image/png' || mime0 === 'image/jpeg')) {
            resolve({ dataUrl: raw, mime: mime0, w: w0, h: h0, chars: raw.length, resized: false });
            return;
          }
          var o = fitImage(img, w0, h0, IMG_SAFE_CHARS);
          if (!o) { resolve({ dataUrl: raw, mime: mime0, w: w0, h: h0, chars: raw.length, resized: false }); return; }
          if (o.chars > IMG_MAX_CHARS) o.tooBig = true;
          resolve(o);
        };
        img.src = raw;
      };
      fr.readAsDataURL(file);
    });
  }

  var SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;
  var AUTO_RESTART_MS = 200;
  var SILENCE_LIMIT_MS = 300000;
  var FATAL_SR = { 'not-allowed': 1, 'service-not-allowed': 1, 'audio-capture': 1 };

  function make(cfg) {
    var S = cfg.state;
    var P = cfg.prefix || 'v22';
    function pageName() { return cfg.pageName ? String(cfg.pageName() || '') : ''; }

    function hintEl(w) { return byId(P + '-hint-' + w); }
    function taEl(w) { return byId(P + '-ta-' + w); }
    function setHint(w, t) { var el = hintEl(w); if (el) el.textContent = t || ''; }
    function saveBtn(w) { return byId(P + '-save-' + w); }
    function setState(t) { var el = byId(cfg.stateId); if (el) el.textContent = t; }
    function imgKey(w) { return w === 'common' ? 'common' : 'page'; }
    function imgsOf(k) { if (!S.imgs[k]) S.imgs[k] = []; return S.imgs[k]; }

    function showEdit(w) {
      var k = imgKey(w), e = S.edit[k];
      var chip = byId(P + '-edit-chip-' + k), tx = byId(P + '-edit-txt-' + k), btn = saveBtn(w);
      if (chip) chip.hidden = !e;
      if (tx && e) tx.textContent = (timeText(e.time) || '저장된 메모') + ' · ' + (e.page || pageName());
      if (btn) btn.textContent = e ? '수정 저장' : '저장';
    }

    function memoEdit(w, i) {
      var x = (S.cards[w] || [])[i];
      if (!x) return;
      var k = imgKey(w);
      S.edit[k] = { row: parseInt(x.row, 10) || 0, time: x.time || '', page: x.page || '', memo: x.memo || '' };
      var ta = taEl(w);
      if (ta) { ta.value = x.memo || ''; ta.focus(); }
      showEdit(w);
      setHint(w, '✏️ 수정 모드 — 글을 고친 뒤 [수정 저장]을 누르면 시트의 같은 줄이 바뀝니다. (사진은 그대로 둡니다)');
    }

    function memoCancelEdit(w) {
      var k = imgKey(w);
      if (!S.edit[k]) return;
      S.edit[k] = null;
      showEdit(w);
      setHint(w, '수정을 취소했습니다 — 입력칸에 적은 글은 그대로 두었습니다.');
    }

    function memoDelete(w, i) {
      var x = (S.cards[w] || [])[i];
      if (!x) return;
      var who = (x.page || pageName()) + ' · ' + (timeText(x.time) || '저장된 메모');
      if (!confirm('이 메모를 삭제할까요?\n\n[' + who + ']\n' + String(x.memo || '').slice(0, 120) +
        '\n\n구글 시트에서도 지워지며 되돌릴 수 없습니다.')) return;
      setHint(w, '삭제하는 중…');
      v29Ready().then(function (ok) {
        if (!ok) {
          setHint(w, '⚠️ 시트 프로그램(Code.gs)이 v29가 아닙니다 — v29 코드를 붙여넣고 새 버전으로 배포한 뒤 다시 눌러 주세요. (아무것도 보내지 않았습니다)');
          return;
        }
        post({ action: 'delete', row: parseInt(x.row, 10) || 0, timestamp: x.time || '', page: x.page || '', memo: x.memo || '' })
          .then(function () {
            return load().then(function (list) {
              var still = (list || []).some(function (y) {
                return String(y.time || '') === String(x.time || '') && String(y.memo || '') === String(x.memo || '');
              });
              if (still) { setHint(w, '⚠️ 시트에서 삭제가 확인되지 않았습니다 — 잠시 뒤 [↻ 새로고침]으로 확인해 주세요.'); return; }
              setHint(w, '🗑️ 삭제했습니다. (' + (x.page || pageName()) + ')');
            });
          }, function () {
            setHint(w, '삭제 요청은 보냈지만 목록을 확인하지 못했습니다 — 잠시 뒤 [↻ 새로고침]으로 확인해 주세요.');
          })
          .catch(function (e) {
            setHint(w, '⚠️ 삭제하지 못했습니다 — ' + ((e && e.message) || '연결 오류'));
          });
      });
    }

    function load() {
      return fetch(URL, { method: 'GET', cache: 'no-store' })
        .then(function (r) {
          if (!r.ok) throw new Error('HTTP ' + r.status);
          return r.text();
        })
        .then(function (t) {
          var j = null;
          try { j = JSON.parse(t); } catch (e) { throw new Error('시트 응답을 읽지 못했습니다'); }
          if (!j || j.ok === false) throw new Error('시트 응답 오류');
          var arr = j.items || j.list || j.rows || [];
          var all = (arr || []).map(norm).filter(function (x) { return x && x.memo; });
          S.tags = [];
          S.items = all.filter(function (x) {
            if (/^\[🏷️\s*딱지\s*\|/.test(String(x.memo))) { S.tags.push(x); return false; }
            return true;
          });
          S.err = '';
          var d = new Date();
          S.last = two(d.getHours()) + ':' + two(d.getMinutes());
          S.lastAt = Date.now();
          cfg.render();
          setState('불러옴 ' + S.last + ' · ' + S.items.length + '건');
          return S.items;
        })
        .catch(function (e) {
          S.err = (e && e.message) ? e.message : '연결 실패';
          setState('시트 연결 실패 — ' + S.err);
          cfg.render();
          throw e;
        });
    }

    function setVoiceBtn(w, on) {
      var b = byId(w === 'common' ? P + '-voice-common' : P + '-voice-page');
      if (!b) return;
      b.classList.toggle('on', !!on);
      b.setAttribute('aria-pressed', on ? 'true' : 'false');
      b.textContent = on ? '⏹ 음성입력 중지' : '🎙️ 음성입력';
    }

    function clearVoiceTimers() {
      if (S.restartTimer) { clearTimeout(S.restartTimer); S.restartTimer = null; }
      if (S.idleTimer) { clearInterval(S.idleTimer); S.idleTimer = null; }
      if (S.watchdog) { clearTimeout(S.watchdog); S.watchdog = null; }
    }

    function stopVoice() {
      S.userStopped = true;
      clearVoiceTimers();
      var rec = S.rec;
      S.rec = null;
      if (rec) { try { rec.onend = null; rec.stop(); } catch (e) { } }
      if (S.which) setVoiceBtn(S.which, false);
      S.which = null; S.base = '';
    }

    function checkSilence() {
      if (!S.which) {
        if (S.idleTimer) { clearInterval(S.idleTimer); S.idleTimer = null; }
        return;
      }
      if (Date.now() - (S.lastSpeech || 0) < SILENCE_LIMIT_MS) return;
      var w = S.which;
      stopVoice();
      setHint(w, '5분 동안 말소리가 없어 음성입력을 안전하게 멈췄습니다. 다시 누르면 이어서 받아 적습니다.');
    }

    function startVoice(w, seed) {
      var ta = taEl(w);
      var rec = new SR();
      rec.lang = 'ko-KR';
      rec.continuous = true;
      rec.interimResults = true;
      S.rec = rec;
      S.which = w;
      S.base = seed || '';
      S.userStopped = false;
      S.lastSpeech = Date.now();
      if (S.idleTimer) clearInterval(S.idleTimer);
      S.idleTimer = setInterval(checkSilence, 1000);

      var started = false;
      rec.onstart = function () {
        started = true;
        if (S.watchdog) { clearTimeout(S.watchdog); S.watchdog = null; }
        setVoiceBtn(w, true);
        setHint(w, '듣고 있습니다. 말씀하세요. (다시 누르면 멈춥니다 · 끊겨도 자동으로 다시 연결합니다)');
      };
      rec.onresult = function (ev) {
        var fin = '', itm = '';
        for (var i = ev.resultIndex; i < ev.results.length; i++) {
          var r = ev.results[i];
          if (r.isFinal) fin += r[0].transcript; else itm += r[0].transcript;
        }
        if (fin) S.base += fin;
        S.lastSpeech = Date.now();
        if (ta) { ta.value = S.base + itm; ta.scrollTop = ta.scrollHeight; }
      };
      rec.onerror = function (ev) {
        var code = ev.error || '';
        var m = {
          'not-allowed': '마이크 권한이 막혀 있습니다. 주소창 왼쪽 자물쇠 → 마이크 → 허용으로 바꿔 주세요.',
          'service-not-allowed': '마이크 권한이 막혀 있습니다. 크롬 설정에서 이 사이트의 마이크를 허용해 주세요.',
          'no-speech': '말소리가 들리지 않았습니다. 마이크 가까이에서 다시 말해 주세요.',
          'audio-capture': '마이크를 찾지 못했습니다. 마이크 연결을 확인해 주세요.',
          'network': '음성인식 서버에 연결하지 못했습니다. 잠시 뒤 자동으로 다시 연결합니다.'
        }[code] || ('음성인식 오류: ' + code);
        setHint(w, m);
        if (FATAL_SR[code]) {
          stopVoice();
          setHint(w, m + ' (자동 재연결을 멈췄습니다)');
        }
      };
      rec.onend = function () {
        if (S.watchdog) { clearTimeout(S.watchdog); S.watchdog = null; }
        if (S.rec !== rec) return;
        S.rec = null;
        if (S.userStopped || S.which !== w) {
          if (S.which === w) { setVoiceBtn(w, false); S.which = null; }
          return;
        }
        if (S.restartTimer) clearTimeout(S.restartTimer);
        setHint(w, '음성인식이 잠시 끊겨 다시 연결합니다…');
        S.restartTimer = setTimeout(function () {
          S.restartTimer = null;
          if (S.userStopped || S.which !== w) return;
          var t = taEl(w);
          startVoice(w, t ? t.value : S.base);
        }, AUTO_RESTART_MS);
      };
      try {
        rec.start();
      } catch (e) {
        S.restartTimer = setTimeout(function () {
          S.restartTimer = null;
          if (S.userStopped || S.which !== w) return;
          try {
            rec.start();
          } catch (e2) {
            stopVoice();
            setHint(w, '음성인식을 시작하지 못했습니다. 잠시 뒤 다시 눌러 주세요.');
          }
        }, AUTO_RESTART_MS);
      }
      S.watchdog = setTimeout(function () {
        S.watchdog = null;
        if (started || S.which !== w) return;
        setHint(w, '음성인식이 시작되지 않았습니다. 주소창 왼쪽 자물쇠 → 마이크 → 허용을 확인하고 다시 눌러 주세요.');
        try { rec.stop(); } catch (e) { }
      }, 5000);
    }

    function voiceToggle(w) {
      if (!SR) {
        setHint(w, '이 브라우저는 음성인식을 지원하지 않습니다. PC 크롬에서 열면 마이크로 말해 적을 수 있고, 지금은 타자로 적어 주세요.');
        return;
      }
      if (S.which === w) { stopVoice(); setHint(w, '음성입력을 멈췄습니다.'); return; }
      stopVoice();
      var ta = taEl(w);
      var seed = '';
      if (ta && ta.value) {
        seed = ta.value;
        if (!/\s$/.test(seed)) seed += ' ';
      }
      startVoice(w, seed);
      setVoiceBtn(w, true);
    }

    function showThumb(k) {
      var box = byId(P + '-thumb-' + k);
      var list = byId(P + '-thumb-list-' + k);
      var tx = byId(P + '-thumb-txt-' + k);
      var arr = imgsOf(k);
      if (!box) return;
      if (!arr.length) {
        box.hidden = true;
        if (list) list.innerHTML = '';
        if (tx) tx.textContent = '';
        return;
      }
      if (list) {
        list.innerHTML = arr.map(function (o, i) {
          var btn = cfg.photoRemoveGlobal
            ? '<button type="button" class="' + P + '-thumb-del" onclick="' + cfg.photoRemoveGlobal + '(\'' + k + '\',' + i + ')" title="이 사진 빼기" aria-label="' + (i + 1) + '번째 사진 빼기">✕</button>'
            : '<button type="button" class="' + P + '-thumb-del" data-k="' + k + '" data-i="' + i + '" title="이 사진 빼기" aria-label="' + (i + 1) + '번째 사진 빼기">✕</button>';
          return '<span class="' + P + '-thumb-card"><img src="' + o.dataUrl + '" alt="첨부 사진 ' + (i + 1) + '">' + btn +
            '<i>' + (i + 1) + '</i></span>';
        }).join('');
        if (!cfg.photoRemoveGlobal) {
          Array.prototype.forEach.call(list.querySelectorAll('.' + P + '-thumb-del'), function (b) {
            b.addEventListener('click', function () { removeImage(b.getAttribute('data-k'), parseInt(b.getAttribute('data-i'), 10) || 0); });
          });
        }
      }
      if (tx) tx.textContent = '📷 ' + arr.length + '장 (장당 ' + arr.map(function (o) { return charsT(o.chars); }).join(' / ') + '자)' +
        (arr.some(function (o) { return o.resized; }) ? ' · 자동 압축' : '');
      box.hidden = false;
    }

    function removeImage(k, i) {
      var arr = imgsOf(k);
      if (i >= 0 && i < arr.length) arr.splice(i, 1);
      showThumb(k);
      setHint(k, '📷 사진을 뺐습니다 — ' + arr.length + '장 남았습니다.');
    }

    function clearImage(k, quiet) {
      S.imgs[k] = [];
      showThumb(k);
      if (!quiet) setHint(k, '첨부한 사진을 모두 취소했습니다.');
    }

    function attachImage(w, file, name, quiet) {
      var k = imgKey(w);
      if (!file || !/^image\//.test(file.type || '')) {
        setHint(w, '사진 파일만 붙일 수 있습니다 (화면 캡처·PNG·JPG 등).');
        return Promise.resolve(false);
      }
      if (!quiet) setHint(w, '사진을 준비하는 중…');
      return readImageFile(file).then(function (o) {
        if (o && o.tooBig) {
          setHint(w, '⚠️ 이 사진은 아무리 줄여도 시트 한 칸(5만 자)에 들어가지 않습니다. 화면에서 필요한 부분만 잘라 캡처해 주시거나, 더 작은 사진으로 다시 붙여 주세요.');
          return false;
        }
        o.name = String(name || file.name || '사진').slice(0, 120);
        imgsOf(k).push(o);
        showThumb(k);
        setHint(w, '📷 사진 ' + imgsOf(k).length + '장이 첨부되었습니다 (' + o.w + '×' + o.h + ' · ' + charsT(o.chars) + '자' +
          (o.resized ? ' · 자동 압축' : '') + ') — [저장]을 누르면 메모와 함께 저장됩니다.');
        return true;
      }).catch(function (e) {
        setHint(w, '사진을 붙이지 못했습니다 — ' + ((e && e.message) || '읽기 오류'));
        return false;
      });
    }

    function save(w) {
      if (S.busy) return;
      if (!S.edit[imgKey(w)]) { saveNow(w); return; }
      v29Ready().then(function (ok) {
        if (!ok) {
          setHint(w, '⚠️ 시트 프로그램(Code.gs)이 v29가 아닙니다 — 구글 메모장 Apps Script에 v29 코드를 붙여넣고 새 버전으로 배포한 뒤 다시 눌러 주세요. (아무것도 보내지 않았습니다)');
          return;
        }
        saveNow(w);
      });
    }

    function saveNow(w) {
      if (S.busy) return;
      var k = imgKey(w);
      var page = (w === 'common') ? '공통' : pageName();
      var ta = taEl(w);
      var memo = (ta && ta.value ? ta.value : '').trim();
      var ed = S.edit[k];
      if (ed && ed.page) page = ed.page;
      var ims = imgsOf(k).slice();
      if (!memo && !ims.length) {
        setHint(w, '적은 내용이 없습니다. 한 줄이라도 적거나 [📷 사진]으로 사진을 붙여 주세요.');
        if (ta) ta.focus();
        return;
      }
      if (!memo && ims.length) memo = '📷 사진';
      if (ed && !memo) {
        setHint(w, '수정할 내용을 적어 주세요. (지우려면 카드의 [🗑️ 삭제]를 누르세요)');
        if (ta) ta.focus();
        return;
      }
      if (ed && ims.length && cfg.editWithImagesBlocked) {
        setHint(w, '수정 저장에는 사진을 함께 보낼 수 없습니다 — 사진을 빼거나 [취소] 뒤 새로 저장해 주세요.');
        return;
      }
      var beforeRow = 0;
      (S.items || []).forEach(function (x) { var r = parseInt(x.row, 10) || 0; if (r > beforeRow) beforeRow = r; });
      var payloads = [];
      if (ed) {
        payloads.push({ action: 'update', row: parseInt(ed.row, 10) || 0, timestamp: ed.time || '', page: page, memo: memo, oldMemo: ed.memo || '' });
      } else {
        var first = { page: page, memo: memo };
        if (ims.length) {
          first.imageBase64 = String(ims[0].dataUrl).split(',')[1] || '';
          first.imageMime = ims[0].mime || 'image/jpeg';
          first.imageName = ims[0].name || '사진';
        }
        payloads.push(first);
        for (var n = 1; n < ims.length; n++) {
          payloads.push({
            page: page,
            memo: '📷 사진 ' + (n + 1) + '/' + ims.length + (memo !== '📷 사진' ? ' · ' + memo : ''),
            imageBase64: String(ims[n].dataUrl).split(',')[1] || '',
            imageMime: ims[n].mime || 'image/jpeg',
            imageName: ims[n].name || '사진'
          });
        }
      }
      S.busy = true;
      var btn = saveBtn(w);
      if (btn) { btn.disabled = true; btn.textContent = ed ? '수정 중…' : '저장 중…'; }
      setHint(w, ed ? '수정 저장 중…' : (ims.length ? '사진 1/' + payloads.length + '장 저장 중…' : '저장 중…'));
      var done = 0;
      function step() {
        if (done >= payloads.length) return Promise.resolve();
        done++;
        if (!ed && ims.length) setHint(w, '사진 ' + done + '/' + payloads.length + '장 저장 중…');
        return post(payloads[done - 1]).then(step);
      }
      step().then(function () {
        return load().then(function (list) {
          if (ed) {
            var hit = null;
            (list || []).forEach(function (y) { if ((parseInt(y.row, 10) || 0) === ed.row) hit = y; });
            if (!hit || String(hit.memo).trim() !== memo) {
              setHint(w, '⚠️ 수정이 시트에서 확인되지 않았습니다 — 적은 내용은 그대로 두었습니다. [↻ 새로고침] 뒤 다시 눌러 주세요.');
              return;
            }
            if (ta) ta.value = '';
            S.edit[k] = null;
            showEdit(w);
            stopVoice();
            setHint(w, '✏️ 수정했습니다. (' + (hit.page || page) + ')');
            return;
          }
          var fresh = (list || []).filter(function (y) {
            var r = parseInt(y.row, 10) || 0;
            return r > beforeRow && pageKey(y.page) === pageKey(page);
          });
          var textHit = fresh.some(function (y) { return String(y.memo).trim() === memo; });
          var imgRows = fresh.filter(function (y) { return !!(String(y.image || '').trim() || y.photo); });
          if (!ims.length && !textHit) {
            setHint(w, '⚠️ 저장하지 못했습니다 — 시트 목록에서 확인되지 않습니다. 적은 내용과 사진은 그대로 두었습니다. 내용을 복사해 두시고 잠시 뒤 [저장]을 다시 눌러 주세요.');
            return;
          }
          if (ims.length && (!textHit || imgRows.length < ims.length)) {
            setHint(w, '⚠️ ' + ims.length + '장 중 ' + imgRows.length + '장만 시트에 들어갔습니다 — 사진과 글은 그대로 두었습니다. 잠시 뒤 [저장]을 다시 눌러 주세요.');
            return;
          }
          if (ta) ta.value = '';
          if (ims.length) clearImage(k, true);
          stopVoice();
          setHint(w, '저장했습니다. (' + page + (ims.length ? ' · 사진 ' + ims.length + '장' : '') + ')');
        }, function () {
          setHint(w, '저장 요청은 보냈지만 목록을 확인하지 못했습니다 — 잠시 뒤 [↻ 새로고침]으로 확인해 주세요. 적은 내용은 그대로 두었습니다.');
        });
      }).catch(function (e) {
        setHint(w, '⚠️ 저장하지 못했습니다 — ' + ((e && e.message) || '연결 오류') + ' · 적은 내용과 사진은 그대로 두었습니다. 잠시 뒤 [저장]을 다시 눌러 주세요.');
      }).then(function () {
        S.busy = false;
        if (btn) { btn.disabled = false; showEdit(w); if (!S.edit[k]) btn.textContent = '저장'; }
      });
    }

    function pinLayer() { return byId(cfg.pinLayerId); }
    function pinBtn(w) { return byId(P + '-pin-' + w); }
    function pinBar() {
      var bar = byId(cfg.pinBarId);
      if (!bar) {
        bar = document.createElement('div');
        bar.id = cfg.pinBarId;
        document.body.appendChild(bar);
      }
      var stopId = cfg.pinStopId || (cfg.pinBarId + '-stop');
      var clearId = cfg.pinClearId || (cfg.pinBarId + '-clear');
      bar.innerHTML = '📍 핀 모드 — 화면에서 짚을 곳을 클릭하세요' +
        '<button type="button" id="' + stopId + '">끝내기</button>' +
        (S.pins.length ? '<button type="button" id="' + clearId + '">핀 지우기(' + S.pins.length + ')</button>' : '');
      var sb = byId(stopId);
      if (sb) sb.addEventListener('click', function () { pinOff(false); });
      var cb = byId(clearId);
      if (cb) cb.addEventListener('click', function () { clearPins(); if (S.pinMode) pinBar(); });
      return bar;
    }

    function pinToggle(w) {
      if (S.pinMode) { pinOff(false); return; }
      S.pinMode = (w === 'common') ? 'common' : 'page';
      document.body.classList.add(cfg.pinModeClass);
      var b = pinBtn(S.pinMode);
      if (b) { b.classList.add('on'); b.setAttribute('aria-pressed', 'true'); }
      pinBar();
      setHint(S.pinMode, '📍 화면 짚기 — 웹사이트에서 짚을 곳을 클릭하세요. (ESC·[끝내기]로 끝 · 지금 핀 ' + S.pins.length + '개)');
    }

    function pinOff(clear) {
      S.pinMode = null;
      S.pinReply = null;
      document.body.classList.remove(cfg.pinModeClass);
      ['common', 'page'].forEach(function (w) {
        var b = pinBtn(w);
        if (b) { b.classList.remove('on'); b.setAttribute('aria-pressed', 'false'); }
      });
      var bar = byId(cfg.pinBarId);
      if (bar) bar.remove();
      if (clear) clearPins();
    }

    function clearPins() {
      (S.pins || []).forEach(function (p) { try { if (p.badge) p.badge.remove(); } catch (e) { } });
      S.pins = [];
    }

    function describeEl(el) {
      var name = '';
      try {
        var lab = (el && el.getAttribute) ? (el.getAttribute('aria-label') || el.getAttribute('title') || '') : '';
        var txt = String((el && (el.innerText || el.textContent)) || '').replace(/\s+/g, ' ').trim();
        name = (lab || txt || (el && el.tagName ? el.tagName.toLowerCase() : '')).slice(0, 36);
      } catch (e) { name = ''; }
      return name || '요소';
    }

    function placePin(el, cx, cy) {
      var n = S.pins.length + 1;
      var line = '[📍' + n + ' ' + describeEl(el) + ' / x=' + Math.round(cx) + ' y=' + Math.round(cy) + ']';
      var ta = taEl(S.pinMode);
      if (ta) {
        ta.value = (ta.value ? ta.value.replace(/\s*$/, '') + '\n' : '') + line;
        ta.scrollTop = ta.scrollHeight;
      }
      var b = document.createElement('div');
      b.className = cfg.pinBadgeClass;
      b.textContent = '📍' + n;
      b.style.left = Math.round(cx) + 'px';
      b.style.top = Math.round(cy) + 'px';
      b.title = line;
      if (pinLayer()) pinLayer().appendChild(b);
      S.pins.push({ n: n, line: line, badge: b });
      if (S.pinReply) {
        try { S.pinReply.postMessage({ type: 'pickle-memo-pin', which: S.pinMode, text: line }, '*'); } catch (e) { }
      }
      if (S.pinMode) pinBar();
      if (ta) setHint(S.pinMode, '📍 핀 ' + n + '을 꽂았습니다 — 계속 짚으려면 화면을 더 클릭하세요. (ESC·[끝내기])');
    }

    function picFallback(im) {
      if (!im || im.getAttribute(cfg.fbAttr) === '1') return;
      im.setAttribute(cfg.fbAttr, '1');
      var u = im.getAttribute('src') || '';
      var alt = thumbUrl(u);
      if (alt && alt !== u) im.src = alt;
    }

    function openLb(url, nm) {
      var lb = byId(cfg.lb.box);
      var im = byId(cfg.lb.img);
      var ne = byId(cfg.lb.name);
      if (!lb || !im || !url) return;
      im.setAttribute(cfg.fbAttr, '');
      im.onerror = function () { picFallback(im); };
      im.src = url;
      if (ne) ne.textContent = '📷 ' + (nm || '첨부 사진');
      lb.hidden = false;
    }

    function closeLb() {
      var lb = byId(cfg.lb.box);
      var im = byId(cfg.lb.img);
      if (lb) lb.hidden = true;
      if (im) { im.onerror = null; im.removeAttribute('src'); }
    }

    function loadRow(btn) {
      if (!btn || btn.disabled) return;
      var row = btn.getAttribute('data-row') || '';
      var tx = btn.querySelector('.' + P + '-pic-load-tx');
      var old = tx ? tx.textContent : '';
      if (!row) { if (tx) tx.textContent = '⚠️ 사진 정보가 없습니다'; return; }
      btn.disabled = true;
      if (tx) tx.textContent = '사진 불러오는 중…';
      fetch(URL + '?image=' + encodeURIComponent(row), { method: 'GET', cache: 'no-store' })
        .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
        .then(function (j) {
          var u = String((j && j.image) || '').trim();
          if (!u || !/^(https?:|data:image\/)/i.test(u)) throw new Error('사진이 비어 있습니다');
          btn.setAttribute('data-img', u);
          btn.disabled = false;
          if (tx) tx.textContent = old;
          openLb(u, btn.getAttribute('data-name') || '');
        })
        .catch(function () {
          btn.disabled = false;
          if (tx) tx.textContent = '⚠️ 사진을 불러오지 못했습니다 — 다시 눌러 주세요';
        });
    }

    return {
      hintEl: hintEl, taEl: taEl, setHint: setHint, saveBtn: saveBtn, setState: setState, imgKey: imgKey, imgsOf: imgsOf,
      showEdit: showEdit, memoEdit: memoEdit, memoCancelEdit: memoCancelEdit, memoDelete: memoDelete,
      load: load, save: save, saveNow: saveNow,
      setVoiceBtn: setVoiceBtn, clearVoiceTimers: clearVoiceTimers, stopVoice: stopVoice, checkSilence: checkSilence,
      startVoice: startVoice, voiceToggle: voiceToggle,
      showThumb: showThumb, removeImage: removeImage, clearImage: clearImage, attachImage: attachImage,
      pinLayer: pinLayer, pinBtn: pinBtn, pinBar: pinBar, pinToggle: pinToggle, pinOff: pinOff, clearPins: clearPins,
      describeEl: describeEl, placePin: placePin,
      picFallback: picFallback, openLb: openLb, closeLb: closeLb, loadRow: loadRow
    };
  }

  window.PVMemoCore = {
    URL: URL,
    byId: byId, esc: esc, two: two, charsT: charsT, pageKey: pageKey, norm: norm, timeText: timeText, thumbUrl: thumbUrl,
    post: post, v29Ready: v29Ready, readImageFile: readImageFile, fitImage: fitImage, encodeAt: encodeAt,
    make: make
  };
})();
