/* 2026-12-30 비밀번호 잠금 화면 공용 스크립트 1벌 — dm-bid.html · dm-pre.html · adm-9k4m2x-lock.html 이 함께 읽는다.
   화면마다 다른 값은 각 HTML 의 window.__LOCK_CFG__ 로 받는다:
   ITER(반복 횟수) · SALT(소금) · IV(초기값) · AAD(화면 구분표시) · STORE(기억하기 저장 이름) · POPOUT(관리자 «메모장 새 창» 허용) */
(function () {
  "use strict";
  var CFG = window.__LOCK_CFG__ || {};
  var ITER = CFG.ITER, SALT = CFG.SALT, IV = CFG.IV, AAD = CFG.AAD, STORE = CFG.STORE;
  var POPOUT = CFG.POPOUT === true;
  var $ = function (id) { return document.getElementById(id); };
  var enc = new TextEncoder();
  var busy = false;
  var ORIGIN = (location.origin && location.origin !== "null") ? location.origin : "*";
  var POP = false;
  try { POP = new URLSearchParams(location.search || "").get("popout") === "memo"; }
  catch (e) { POP = /[?&]popout=memo(?:&|$)/.test(location.search || ""); }
  if (!POPOUT) POP = false;
  var done = false, popOnce = false;

  function hexBytes(h) {
    var out = new Uint8Array(h.length / 2);
    for (var i = 0; i < out.length; i++) out[i] = parseInt(h.substr(i * 2, 2), 16);
    return out;
  }
  function b64Bytes(b64) {
    var s = atob(b64), out = new Uint8Array(s.length);
    for (var i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
    return out;
  }
  function say(text, isErr) {
    var e = $("err"), s = $("stat");
    if (isErr) { e.textContent = text; e.className = "err"; s.textContent = ""; }
    else { e.className = "err hide"; s.textContent = text || ""; }
  }
  function lockBusy(on) {
    busy = on;
    $("go").disabled = on;
    $("go").textContent = on ? "여는 중…" : "잠금 해제";
    $("pw").disabled = on;
  }

  async function open(pw) {
    if (!window.crypto || !window.crypto.subtle) {
      throw new Error("이 브라우저에서는 잠금을 풀 수 없습니다. 크롬·엣지 최신판으로 열어 주세요.");
    }
    var ct = b64Bytes($("ct").textContent.replace(/\s+/g, ""));
    var base = await crypto.subtle.importKey("raw", enc.encode(pw), "PBKDF2", false, ["deriveKey"]);
    var key = await crypto.subtle.deriveKey(
      { name: "PBKDF2", salt: hexBytes(SALT), iterations: ITER, hash: "SHA-256" },
      base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
    var buf = await crypto.subtle.decrypt(
      { name: "AES-GCM", iv: hexBytes(IV), additionalData: enc.encode(AAD) }, key, ct);
    return new TextDecoder("utf-8", { fatal: false }).decode(buf);
  }

  function draw(html) {
    document.open();
    document.write(html);
    document.close();
  }

  function remember(pw) {
    try {
      if ($("remember").checked) localStorage.setItem(STORE, pw);
      else localStorage.removeItem(STORE);
    } catch (e) {}
  }

  async function attempt(pw, fromStore, fromPop) {
    if (busy || done) return;
    if (!pw) { say("비밀번호를 넣어 주세요.", true); $("pw").focus(); return; }
    lockBusy(true);
    say(fromPop ? "잠금이 풀린 원래 창에서 새 창으로 여는 중입니다…" : (fromStore ? "저장된 비밀번호로 여는 중입니다…" : "여는 중입니다…"), false);
    try {
      var html = await open(pw);
      if (!fromPop) remember(pw);
      done = true;
      if (POPOUT) window.__pkhAdmPw = pw;
      draw(html);
      if (POPOUT && !POP) window.__pkhAdmPw = pw;
    } catch (e) {
      if (!fromPop) { try { localStorage.removeItem(STORE); } catch (e2) {} }
      lockBusy(false);
      $("pw").value = "";
      $("pw").focus();
      if (e && e.name === "OperationError") say("비밀번호가 맞지 않습니다. 다시 입력해 주세요.", true);
      else say((e && e.message) ? e.message : "잠금을 풀지 못했습니다. 다시 시도해 주세요.", true);
      if (POPOUT && fromStore && POP) askOpener();
    }
  }

  function askOpener() {
    if (!POP || !window.opener) return;
    try { window.opener.postMessage({ type: "pkh-adm-popout-hello" }, ORIGIN); } catch (e) {}
  }

  if (POP && window.opener) {
    window.addEventListener("message", function (ev) {
      if (done || busy || popOnce) return;
      if (!ev || ev.origin !== location.origin) return;
      if (ev.source !== window.opener) return;
      if (!ev.data || ev.data.type !== "pkh-adm-popout-auth" || typeof ev.data.pw !== "string") return;
      popOnce = true;
      attempt(ev.data.pw, false, true);
    });
  }

  $("lockCard").addEventListener("submit", function (ev) {
    ev.preventDefault();
    attempt($("pw").value, false);
  });

  (function start() {
    var saved = null;
    try { saved = localStorage.getItem(STORE); } catch (e) {}
    if (saved) { attempt(saved, true); return; }
    if (POPOUT && POP && window.opener) {
      say("잠금이 풀린 원래 창에서 새 창을 여는 중입니다… 자동으로 열리지 않으면 아래에 12자리 비밀번호를 넣어 주세요.", false);
      askOpener();
    }
    $("pw").focus();
  })();
})();
