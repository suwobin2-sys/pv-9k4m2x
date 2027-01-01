/* ══════════════════════════════════════════════════════════════════
   지하철 노선도 공용 스크립트 1벌 — 2026-12-30 통합
   · owner-sample.html Ⅲ. 경매 사건 진행 과정 (소유자·채무자 화면, mode 'owner')
   · index.html 낙찰 후 3페이지 Ⅲ (#bid=, mode 'bid')
   · 같은 파일 1개를 두 화면이 나란히 불러 쓴다.
   · 화면 차이는 mode 옵션 하나로만 가른다: 폭 1,132px(owner) / 890px(bid),
     영상 버튼 ▶·미리보기 팝업·Q&A 바로가기·카드 멈춤·공탁금 반환 안내·강제집행 재연·
     7.2초 자동 전환(회생·파산 / 채무 변제·매매)은 owner 전용.
   · 날짜·공휴일: KDH 자동 계산식(음력·대체공휴일) 하나만 쓴다. 고정 날짜표 없음.
   · 막대 일수는 실제 날짜 차이로 자동 계산한다.
   ══════════════════════════════════════════════════════════════════ */
(function () {
  'use strict';
  var W = window;
  var DOW = '일월화수목금토';

var KDH = (function () {
  var D2R = Math.PI / 180;
  function sind(x) { return Math.sin(x * D2R); }

  function newMoonJDE(k) {
    var T = k / 1236.85, T2 = T * T, T3 = T2 * T, T4 = T3 * T;
    var jde = 2451550.09766 + 29.530588861 * k + 0.00015437 * T2
            - 0.000000150 * T3 + 0.00000000073 * T4;
    var E = 1 - 0.002516 * T - 0.0000074 * T2;
    var M = 2.5534 + 29.10535670 * k - 0.0000014 * T2 - 0.00000011 * T3;
    var Mp = 201.5643 + 385.81693528 * k + 0.0107582 * T2 + 0.00001238 * T3 - 0.000000058 * T4;
    var F = 160.7108 + 390.67050284 * k - 0.0016118 * T2 - 0.00000227 * T3 + 0.000000011 * T4;
    var Om = 124.7746 - 1.56375588 * k + 0.0020672 * T2 + 0.00000215 * T3;
    var c = -0.40720 * sind(Mp) + 0.17241 * E * sind(M) + 0.01608 * sind(2 * Mp)
      + 0.01039 * sind(2 * F) + 0.00739 * E * sind(Mp - M) - 0.00514 * E * sind(Mp + M)
      + 0.00208 * E * E * sind(2 * M) - 0.00111 * sind(Mp - 2 * F)
      - 0.00057 * sind(Mp + 2 * F) + 0.00056 * E * sind(2 * Mp + M)
      - 0.00042 * sind(3 * Mp) + 0.00042 * E * sind(M + 2 * F)
      + 0.00038 * E * sind(M - 2 * F) - 0.00024 * E * sind(2 * Mp - M)
      - 0.00017 * sind(Om) - 0.00007 * sind(Mp + 2 * M)
      + 0.00004 * sind(2 * Mp - 2 * F) + 0.00004 * sind(3 * M)
      + 0.00003 * sind(Mp + M - 2 * F) + 0.00003 * sind(2 * Mp + 2 * F)
      - 0.00003 * sind(Mp + M + 2 * F) + 0.00003 * sind(Mp - M + 2 * F)
      - 0.00002 * sind(Mp - M - 2 * F) - 0.00002 * sind(3 * Mp + M)
      + 0.00002 * sind(4 * Mp);
    var A = [299.77 + 0.107408 * k - 0.009173 * T2, 251.88 + 0.016321 * k,
      251.83 + 26.651886 * k, 349.42 + 36.412478 * k, 84.66 + 18.206239 * k,
      141.74 + 53.303771 * k, 207.14 + 2.453732 * k, 154.84 + 7.306860 * k,
      34.52 + 27.261239 * k, 207.19 + 0.121824 * k, 291.34 + 1.844379 * k,
      161.72 + 24.198154 * k, 239.56 + 25.513099 * k, 331.55 + 3.592518 * k];
    var AC = [0.000325, 0.000165, 0.000164, 0.000126, 0.000110, 0.000062, 0.000060,
      0.000056, 0.000047, 0.000042, 0.000040, 0.000037, 0.000035, 0.000023];
    for (var i = 0; i < 14; i++) c += AC[i] * sind(A[i]);
    return jde + c;
  }

  var L0 = [[175347046,0,0],[3341656,4.6692568,6283.07585],[34894,4.6261,12566.1517],
    [3497,2.7441,5753.3849],[3418,2.8289,3.5231],[3136,3.6277,77713.7715],
    [2676,4.4181,7860.4194],[2343,6.1352,3930.2097],[1324,0.7425,11506.7698],
    [1273,2.0371,529.691],[1199,1.1096,1577.3435],[990,5.233,5884.927],
    [902,2.045,26.298],[857,3.508,398.149],[780,1.179,5223.694],
    [753,2.533,5507.553],[505,4.583,18849.228],[492,4.205,775.523],
    [357,2.92,0.067],[317,5.849,11790.629],[284,1.899,796.298],
    [271,0.315,10977.079],[243,0.345,5486.778],[206,4.806,2544.314],
    [205,1.869,5573.143],[202,2.458,6069.777],[156,0.833,213.299],
    [132,3.411,2942.463],[126,1.083,20.775],[115,0.645,0.98],
    [103,0.636,4694.003],[102,0.976,15720.839],[102,4.267,7.114],
    [99,6.21,2146.17],[98,0.68,155.42],[86,5.98,161000.69],
    [85,1.30,6275.96],[85,3.67,71430.70],[80,1.81,17260.15],
    [79,3.04,12036.46],[75,1.76,5088.63],[74,3.50,3154.69],
    [74,4.68,801.82],[70,0.83,9437.76],[62,3.98,8827.39],
    [61,1.82,7084.90],[57,2.78,6286.60],[56,4.39,14143.50],
    [56,3.47,6279.55],[52,0.19,12139.55],[52,1.33,1748.02],
    [51,0.28,5856.48],[49,0.49,1194.45],[41,5.37,8429.24],
    [41,2.40,19651.05],[39,6.17,10447.39],[37,6.04,10213.29],
    [37,2.57,1059.38],[36,1.71,2352.87],[36,1.78,6812.77],
    [33,0.59,17789.85],[30,0.44,83996.85],[30,2.74,1349.87],
    [25,3.16,4690.48]];
  var L1 = [[628331966747,0,0],[206059,2.678235,6283.07585],[4303,2.6351,12566.1517],
    [425,1.59,3.523],[119,5.796,26.298],[109,2.966,1577.344],
    [93,2.59,18849.23],[72,1.14,529.69],[68,1.87,398.15],
    [67,4.41,5507.55],[59,2.89,5223.69],[56,2.17,155.42],
    [45,0.40,796.30],[36,0.47,775.52],[29,2.65,7.11],
    [21,5.34,0.98],[19,1.85,5486.78],[19,4.97,213.30],
    [17,2.99,6275.96],[16,0.03,2544.31],[16,1.43,2146.17],
    [15,1.21,10977.08],[12,2.83,1748.02],[12,3.26,5088.63],
    [12,5.27,1194.45],[12,2.08,4694.00],[11,0.77,553.57],
    [10,1.30,6286.60],[10,4.24,1349.87],[9,2.70,242.73],
    [9,5.64,951.72],[8,5.30,2352.87],[6,2.65,9437.76],[6,4.67,4690.48]];
  var L2 = [[52919,0,0],[8720,1.0721,6283.0758],[309,0.867,12566.152],
    [27,0.05,3.52],[16,5.19,26.30],[16,3.68,155.42],
    [10,0.76,18849.23],[9,2.06,77713.77],[7,0.83,775.52],
    [5,4.66,1577.34],[4,1.03,7.11],[4,3.44,5573.14],
    [3,5.14,796.30],[3,6.05,5507.55],[3,1.19,242.73],
    [3,6.12,529.69],[3,0.31,398.15],[3,2.28,553.57],
    [2,4.38,5223.69],[2,3.75,0.98]];
  var L3 = [[289,5.844,6283.076],[35,0,0],[17,5.49,12566.15],
    [3,5.20,155.42],[1,4.72,3.52],[1,5.30,18849.23],[1,5.97,242.73]];
  var L4 = [[114,3.142,0],[8,4.13,6283.08],[1,3.84,12566.15]];
  var L5 = [[1,3.14,0]];
  var LSER = [L0, L1, L2, L3, L4, L5];

  function sunGeo(jde) {
    var t = (jde - 2451545.0) / 365250.0, s = 0, tp = 1, i, j, ser, v;
    for (i = 0; i < LSER.length; i++) {
      ser = LSER[i]; v = 0;
      for (j = 0; j < ser.length; j++) v += ser[j][0] * Math.cos(ser[j][1] + ser[j][2] * t);
      s += v * tp; tp *= t;
    }
    return (s / 1e8 * 180 / Math.PI) % 360;
  }
  function nutDpsi(jde) {
    var T = (jde - 2451545.0) / 36525.0;
    var om = 125.04452 - 1934.136261 * T;
    var ls = 280.4665 + 36000.7698 * T;
    var lm = 218.3165 + 481267.8813 * T;
    return (-17.20 * sind(om) - 1.32 * sind(2 * ls) - 0.23 * sind(2 * lm)
      + 0.21 * sind(2 * om)) / 3600.0;
  }
  function sunApp(jde) {
    var theta = sunGeo(jde) + 180.0;
    var T = (jde - 2451545.0) / 36525.0;
    var r = 1.000001018 * (1 - 0.01671123 * Math.cos((357.52911 + 35999.05029 * T) * D2R));
    var v = (theta + nutDpsi(jde) - 20.4898 / (3600.0 * r)) % 360;
    return v < 0 ? v + 360 : v;
  }

  function deltaT(y) {
    var t, u;
    if (y < 1900) { u = (y - 1820) / 100.0; return -20 + 32 * u * u; }
    if (y < 1920) { t = y - 1900; return -2.79 + 1.494119 * t - 0.0598939 * t * t + 0.0061966 * t * t * t - 0.000197 * t * t * t * t; }
    if (y < 1941) { t = y - 1920; return 21.20 + 0.84493 * t - 0.076100 * t * t + 0.0020936 * t * t * t; }
    if (y < 1961) { t = y - 1950; return 29.07 + 0.407 * t - t * t / 233 + t * t * t / 2547; }
    if (y < 1986) { t = y - 1975; return 45.45 + 1.067 * t - t * t / 260 - t * t * t / 718; }
    if (y < 2005) { t = y - 2000; return 63.86 + 0.3345 * t - 0.060374 * t * t + 0.0017275 * t * t * t + 0.000651814 * t * t * t * t + 0.00002373599 * t * t * t * t * t; }
    if (y < 2050) { t = y - 2000; return 62.92 + 0.32217 * t + 0.005589 * t * t; }
    if (y < 2150) { u = (y - 1820) / 100.0; return -20 + 32 * u * u - 0.5628 * (2150 - y); }
    u = (y - 1820) / 100.0; return -20 + 32 * u * u;
  }

  function jdToYMD(jd) {
    var z = jd + 0.5, Z = Math.floor(z), F = z - Z;
    var alpha = Math.floor((Z - 1867216.25) / 36524.25);
    var A = Z + 1 + alpha - Math.floor(alpha / 4);
    var B = A + 1524, C = Math.floor((B - 122.1) / 365.25);
    var D = Math.floor(365.25 * C), E = Math.floor((B - D) / 30.6001);
    var day = B - D - Math.floor(30.6001 * E) + F;
    var month = E < 14 ? E - 1 : E - 13;
    var year = month > 2 ? C - 4716 : C - 4715;
    var di = Math.floor(day);
    return [year, month, di, day - di];
  }
  function ordOf(y, m, d) { return Math.floor(Date.UTC(y, m - 1, d) / 86400000); }
  function ymdOf(ord) {
    var t = new Date(ord * 86400000);
    return [t.getUTCFullYear(), t.getUTCMonth() + 1, t.getUTCDate()];
  }
  function doyOf(y, m, d) {
    return Math.floor((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 1)) / 86400000) + 1;
  }
  function jdeToOrd(jde) {
    var ymd = jdToYMD(jde);
    var y = ymd[0] + (doyOf(ymd[0], ymd[1], ymd[2]) - 1) / 365.25;
    var jdUT = jde - deltaT(y) / 86400.0 + 9.0 / 24.0;
    return Math.floor(jdUT + 0.5) - 2440588;
  }

  function solarTermJDE(deg, year) {
    var jan1 = 2451544.5 + (year - 2000) * 365.2422;
    var jde = jan1 + (((deg - 280.46) % 360 + 360) % 360) / 0.98565;
    var d = 0;
    for (var i = 0; i < 24; i++) {
      d = ((deg - sunApp(jde) + 180) % 360 + 360) % 360 - 180;
      if (Math.abs(d) < 1e-8) break;
      jde += d / 0.9856473;
    }
    return jde;
  }
  var TERM_CACHE = {};
  function termsOfYear(y) {
    if (TERM_CACHE[y]) return TERM_CACHE[y];
    var out = [];
    for (var deg = 0; deg < 360; deg += 30) out.push(jdeToOrd(solarTermJDE(deg, y)));
    out.sort(function (a, b) { return a - b; });
    TERM_CACHE[y] = out;
    return out;
  }
  function majorTermsBetween(a, b) {
    var out = [], ys = [a && 0], i, j, t, seen = {};
    var aa = ymdOf(a)[0], bb = ymdOf(b)[0];
    for (var y = aa - 1; y <= bb + 1; y++) {
      var ts = termsOfYear(y);
      for (j = 0; j < ts.length; j++) {
        t = ts[j];
        if (t > a && t <= b && !seen[t]) { seen[t] = 1; out.push(t); }
      }
    }
    out.sort(function (p, q) { return p - q; });
    return out;
  }

  var NM_CACHE = {}, CYCLE_CACHE = {};
  function newMoonOrd(k) {
    if (NM_CACHE[k] === undefined) NM_CACHE[k] = jdeToOrd(newMoonJDE(k));
    return NM_CACHE[k];
  }
  function kNear(ord) {
    return Math.round((ord - ordOf(2000, 1, 6)) / 29.530588861);
  }
  function newMoonOnOrBefore(ord) {
    var k = kNear(ord);
    while (newMoonOrd(k) > ord) k -= 1;
    while (newMoonOrd(k + 1) <= ord) k += 1;
    return newMoonOrd(k);
  }
  var WS_CACHE = {};
  function winterSolsticeOrd(y) {
    if (WS_CACHE[y] === undefined) WS_CACHE[y] = jdeToOrd(solarTermJDE(270, y));
    return WS_CACHE[y];
  }
  function cycle(ly) {
    if (CYCLE_CACHE[ly]) return CYCLE_CACHE[ly];
    var start = newMoonOnOrBefore(winterSolsticeOrd(ly - 1));
    var startNext = newMoonOnOrBefore(winterSolsticeOrd(ly));
    var starts = [start], k = kNear(start), s;
    while (true) {
      k += 1; s = newMoonOrd(k);
      if (s >= startNext) break;
      starts.push(s);
    }
    var n = starts.length, leapIdx = -1, i, b;
    if (n === 13) {
      for (i = 1; i < n; i++) {
        b = (i + 1 < n) ? starts[i + 1] : startNext;
        if (!majorTermsBetween(starts[i], b - 1).length) { leapIdx = i; break; }
      }
      if (leapIdx < 0) leapIdx = 12;
    }
    var out = [], num = 11;
    for (i = 0; i < n; i++) {
      if (i === leapIdx) out.push([starts[i], num - 1, true]);
      else { out.push([starts[i], num, false]); num += 1; if (num > 12) num = 1; }
    }
    CYCLE_CACHE[ly] = out;
    return out;
  }
  function monthsOfYear(ly) {
    var out = [], i, x, a = cycle(ly), b = cycle(ly + 1);
    for (i = 0; i < a.length; i++) if (a[i][1] <= 10) out.push(a[i]);
    for (i = 0; i < b.length; i++) if (b[i][1] === 11 || b[i][1] === 12) out.push(b[i]);
    out.sort(function (p, q) { return p[0] - q[0]; });
    return out;
  }
  function lunarMonthStart(ly, month) {
    var ms = monthsOfYear(ly), i;
    for (i = 0; i < ms.length; i++) if (ms[i][1] === month && !ms[i][2]) return ms[i][0];
    return null;
  }
  function lunarToOrd(ly, lm, ld) {
    var s = lunarMonthStart(ly, lm);
    return s === null ? null : s + ld - 1;
  }

  var EXTRA = {
    '1948-05-10': '제헌국회의원 선거일',
    '2020-04-15': '국회의원 선거일', '2020-08-17': '임시공휴일',
    '2022-03-09': '대통령 선거일', '2022-06-01': '지방선거일',
    '2024-04-10': '국회의원 선거일', '2024-10-01': '국군의 날(임시공휴일)',
    '2025-01-27': '임시공휴일', '2025-06-03': '대통령 선거일',
    '2026-06-03': '지방선거일', '2028-04-12': '국회의원 선거일'
  };
  var HOL_CACHE = {};

  function dow(ord) { return ((ord + 4) % 7 + 7) % 7; }

  function holidaysOfYear(year) {
    if (HOL_CACHE[year]) return HOL_CACHE[year];
    var E = [];

    function add(ord, name, ho) { if (ord !== null && ord !== undefined && !isNaN(ord)) E.push([ord, name, ho]); }
    function D(m, d) { return ordOf(year, m, d); }

    if (year < 1949) { HOL_CACHE[year] = {}; return HOL_CACHE[year]; }
    add(D(1, 1), '신정', 3);
    add(D(3, 1), '3·1절', 2);
    if ((year >= 1949 && year <= 2007) || year >= 2026) add(D(7, 17), '제헌절', 2);
    add(D(8, 15), '광복절', 2);
    add(D(10, 3), '개천절', 2);
    if (year <= 1990 || year >= 2013) add(D(10, 9), '한글날', 2);
    add(D(12, 25), '기독탄신일', 10);
    if (year >= 1975) {
      add(D(5, 5), '어린이날', 7);
      add(lunarToOrd(year, 4, 8), '부처님오신날', 5);
    }
    if (year >= 1956) add(D(6, 6), '현충일', 8);
    if (year >= 2026) add(D(5, 1), '노동절', 6);

    if (year >= 1989) {
      var lny = lunarToOrd(year, 1, 1);
      if (lny !== null) { add(lny - 1, '설날 연휴', 4); add(lny, '설날', 4); add(lny + 1, '설날 연휴', 4); }
      var tc = lunarToOrd(year, 8, 15);
      if (tc !== null) { add(tc - 1, '추석 연휴', 9); add(tc, '추석', 9); add(tc + 1, '추석 연휴', 9); }
    } else if (year >= 1985) {
      add(lunarToOrd(year, 1, 1), '설날', 4);
      add(lunarToOrd(year, 8, 15), '추석', 9);
    } else if (year >= 1949) {
      add(lunarToOrd(year, 8, 15), '추석', 9);
    }
    for (var k in EXTRA) {
      if (!EXTRA.hasOwnProperty(k)) continue;
      if (k.slice(0, 4) === String(year)) {
        var p = k.split('-');
        add(ordOf(+p[0], +p[1], +p[2]), EXTRA[k], 11);
      }
    }

    var byDay = {}, hol = {}, subs = [], ords = [], i, j, d, name, ho, w, x;
    for (i = 0; i < E.length; i++) {
      d = E[i][0];
      if (!byDay[d]) { byDay[d] = []; ords.push(d); }
      byDay[d].push([E[i][1], E[i][2]]);
    }
    ords.sort(function (a, b) { return a - b; });
    for (i = 0; i < ords.length; i++) {
      var nm = [];
      for (j = 0; j < byDay[ords[i]].length; j++) nm.push(byDay[ords[i]][j][0]);
      hol[ords[i]] = nm.join('+');
    }
    function isHol(o) { return dow(o) === 0 || byDay[o] !== undefined || subs.indexOf(o) >= 0; }
    function place(o, label) {
      var xx = o + 1;
      for (var n = 0; n < 60; n++) {
        if (!isHol(xx) && dow(xx) !== 6 && subs.indexOf(xx) < 0) {
          subs.push(xx); hol[xx] = '대체공휴일(' + label + ')';
          return xx;
        }
        xx += 1;
      }
      return null;
    }
    for (i = 0; i < ords.length; i++) {
      d = ords[i]; w = dow(d);
      var lst = byDay[d];
      for (j = 0; j < lst.length; j++) {
        name = lst[j][0]; ho = lst[j][1];
        var alt = false;
        if (ho === 2) { if (year >= 2021 && (w === 0 || (w === 6 && year >= 2023))) alt = true; }
        else if (ho === 4 || ho === 9) { if (year >= 2014 && w === 0) alt = true; }
        else if (ho === 5) { if (year >= 2023 && (w === 0 || w === 6)) alt = true; }
        else if (ho === 6) { if (year >= 2026 && (w === 0 || w === 6)) alt = true; }
        else if (ho === 7) { if (year >= 2014 && (w === 0 || w === 6)) alt = true; }
        else if (ho === 10) { if (year >= 2023 && (w === 0 || w === 6)) alt = true; }
        if (alt) { place(d, name); break; }
      }
    }

    for (i = 0; i < ords.length; i++) {
      d = ords[i]; w = dow(d);
      if (w === 0 || w === 6) continue;
      var l2 = byDay[d];
      if (l2.length < 2) continue;
      var tgt = false;
      for (j = 0; j < l2.length; j++) {
        var hh = l2[j][1];
        if (hh === 2 || (hh >= 4 && hh <= 7) || hh === 9 || hh === 10) { tgt = true; break; }
      }
      if (tgt) place(d, l2[0][0]);
    }
    HOL_CACHE[year] = hol;
    return hol;
  }

  return { jdToYMD: jdToYMD, ordOf: ordOf, ymdOf: ymdOf, dow: dow,
           newMoonJDE: newMoonJDE, sunApp: sunApp, solarTermJDE: solarTermJDE,
           jdeToOrd: jdeToOrd, winterSolsticeOrd: winterSolsticeOrd,
           lunarToOrd: lunarToOrd, monthsOfYear: monthsOfYear,
           holidaysOfYear: holidaysOfYear };
})();

var HOLIDAYS = {};
function kdHolOf(d) {
  var y = d.getFullYear();
  var h = KDH.holidaysOfYear(y);
  var ord = KDH.ordOf(y, d.getMonth() + 1, d.getDate());
  var n = h[ord];
  return n || null;
}
function pad2(n) { return (n < 10 ? '0' : '') + n; }
function isoOf(d) { return d.getFullYear() + '-' + pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()); }
function addDays(d, n) { var x = new Date(d.getTime()); x.setDate(x.getDate() + n); return x; }
function isOff(d) {
  var w = d.getDay();
  if (w === 0 || w === 6) return true;
  var n = kdHolOf(d);
  if (n) HOLIDAYS[isoOf(d)] = n;
  return !!n;
}
function offName(d) {
  var w = d.getDay();
  if (w === 6) return '토요일';
  if (w === 0) return '일요일';
  return kdHolOf(d) || '';
}
function backToWorkday(d) { var x = new Date(d.getTime()), n = 0; while (isOff(x) && n < 60) { x = addDays(x, -1); n++; } return x; }
function forwardToWorkday(d) { var x = new Date(d.getTime()), n = 0; while (isOff(x) && n < 60) { x = addDays(x, 1); n++; } return x; }
/* ────────────────────────────────────────────────────────────────
   날짜·금액 도우미
   ──────────────────────────────────────────────────────────────── */
function parseIso(s) {
  var m = String(s || '').match(/(\d{4})\D+(\d{1,2})\D+(\d{1,2})/);
  return m ? new Date(+m[1], +m[2] - 1, +m[3]) : null;
}
function money(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
function manText(n) {
  var man = Math.floor(n / 10000), rest = n % 10000;
  if (!rest) return money(man) + '만 원';
  var cheon = Math.floor(rest / 1000), baek = rest % 1000, out = money(man) + '만';
  if (cheon) out += ' ' + cheon + '천';
  if (baek) out += ' ' + baek;
  return out + ' 원';
}
function fs(d) { return d ? (d.getFullYear() + '. ' + pad2(d.getMonth() + 1) + '. ' + pad2(d.getDate())) : '확인 필요'; }
function fsp(d) { return d ? (d.getFullYear() + '. ' + pad2(d.getMonth() + 1) + '. ' + pad2(d.getDate()) + '.') : '확인 필요'; }
function dow(d) { return d ? DOW.charAt(d.getDay()) : ''; }
function fmtD(d) {
  return d ? (d.getFullYear() + '. ' + pad2(d.getMonth() + 1) + '. ' + pad2(d.getDate())) : '';
}
function period(a, b) {
  var s = a.getFullYear() + '. ' + pad2(a.getMonth() + 1) + '.';
  var e = (a.getFullYear() === b.getFullYear() ? pad2(b.getMonth() + 1) : b.getFullYear() + '. ' + pad2(b.getMonth() + 1)) + '.';
  return s + ' ~ ' + e;
}
function addMon(m, n) {
  if (!m) return null;
  var x = new Date(m.getTime());
  var day = x.getDate();
  x.setDate(1);
  x.setMonth(x.getMonth() + n);
  var last = new Date(x.getFullYear(), x.getMonth() + 1, 0).getDate();
  x.setDate(Math.min(day, last));
  return x;
}

/* Ⅰ. 물건기본 정보(낙찰 후)·다른 스크립트가 쓰는 날짜 도우미 — 공휴일은 KDH 자동 계산식 */
W.__v16Cal = { isoOf: isoOf, addDays: addDays, isOff: isOff, back: backToWorkday, fwd: forwardToWorkday, parse: parseIso, pad2: pad2 };
W.KDH = KDH;
W.kdHolOf = kdHolOf; W.offName = offName; W.isOff = isOff;
W.backToWorkday = backToWorkday; W.forwardToWorkday = forwardToWorkday;

/* ────────────────────────────────────────────────────────────────
   역 1~13 — 역 문구(소유자·채무자 시점, 사장님 확정)
   ──────────────────────────────────────────────────────────────── */
var ST = [
  { k: 1,  nm: '경매개시',        sub: '법원이 경매를 시작' },
  { k: 2,  nm: '배당요구종기',    sub: '배당요구를 해 두는 마지막 날' },
  { k: 3,  nm: '낙찰일',          sub: '새 주인이 정해짐' },
  { k: 4,  nm: '1차 이의신청',    sub: '공탁금 납부 없음(무료)' },
  { k: 5,  nm: '2차 이의신청',    sub: '공탁금 납부 있음(유료)' },
  { k: 6,  nm: '대금 납부 통보',  sub: '법원이 납부 안내' },
  { k: 7,  nm: '대금 납부',       sub: '낙찰자가 대금을 완납',
    items: ['대금납부기한', '대금납부', '소유권 이전', '인도명령 신청'] },
  { k: 8,  nm: '인도명령 결정',   sub: '집을 비워 달라는 결정' },
  { k: 9,  nm: '채무자 배당이의', sub: '배당표를 미리 확인' },
  { k: 10, nm: '배당기일·배당이의', sub: '배당기일에 다툼' },
  { k: 11, nm: '배당이의 소송',   sub: '기일 후 7일 안에' },
  { k: 12, nm: '강제집행 예고',   sub: '집행 예고문이 붙음' },
  { k: 13, nm: '강제집행',        sub: '실제로 집을 비움' }
];
var STC = { 4: 'var(--st-4)', 5: 'var(--st-5)', 12: 'var(--st-12)', 13: 'var(--st-13)' };
var CIRCLS = { 4: ' cir-red', 5: ' cir-pink' };
function stColor(k) { return STC[String(k)] || ''; }
function SN(k) {
  return '<span class="cir' + (CIRCLS[Number(k)] || '') + '">' + k + '</span>';
}
function ballCir(k, mode) {
  var n = Number(k);
  var cls = mode === 'green' ? ' cir-green'
    : mode === 'orange' ? ' cir-orange'
    : n === 4 ? ' cir-red'
    : n === 5 ? ' cir-pink'
    : (n === 12 || n === 13) ? ' cir-p'
    : '';
  return '<span class="cir' + cls + '">' + n + '</span>';
}
function CIRCH(k) {
  var n = Number(k);
  return (n >= 1 && n <= 20) ? String.fromCharCode(0x2460 + n - 1) : String(k);
}
function nstHtml(k) { return SN(k); }
function paintNums(html) {
  if (!html) return html;
  var out = String(html);
  out = out.replace(/(^|[^\d])(\d{1,2})([·~])(\d{1,2})번(?!\s*[길가지])/g,
    function (m, pre, a, sep, b) { return pre + SN(a) + sep + SN(b); });
  out = out.replace(/(^|[^\d])(\d{1,2})번(?!\s*[길가지])/g,
    function (m, pre, a) { return pre + SN(a); });
  return out;
}
W.paintNums = paintNums;

function bubbleLines(mode) {
  if (mode === 'green') {
    return (S.CUR <= 6)
      ? '<b>회생·파산으로 경매를 멈추고 빚을 정리할 수 있습니다</b>'
      : '<b>회생·파산으로 남은 채무를 정리할 수 있습니다</b><span class="bb-sub">경매·인도명령은 멈추지 않습니다</span>';
  }
  if (mode === 'orange') {
    return '<b>지금이라도 채무 변제 · 매매를 할 수 있습니다</b>';
  }
  return '<b>지금은 「' + ((ST[S.CUR - 1] && ST[S.CUR - 1].nm) || (S.CUR + '번째 역')) + '」 단계입니다</b>';
}
function ballBubbleHtml() {
  if (!BUB.on) return '';
  return '<span class="ballbub" id="ball-bub" role="status">' + bubbleLines(BUB.mode) +
    '<span class="bb-go">자세한 내용은 아래 카드를 확인하세요</span></span>';
}
function playIc(lg) { return '<span class="pl-tri' + (lg ? ' lg' : '') + '" aria-hidden="true">▶</span>'; }
W.playIc = playIc;

/* ────────────────────────────────────────────────────────────────
   사건 상태 계산 — 13역 날짜는 물건기본 정보 원본(CASE_BASIC.d13 → dates13) 정본,
   현재 역 CUR·1차 이의 마감(PASSED1)은 오늘 날짜와 비교해 정한다.
   ──────────────────────────────────────────────────────────────── */
function buildState(CASE) {
  CASE = CASE || {};
  var TODAY = new Date(); TODAY.setHours(0, 0, 0, 0);
  var DateU = { addDays: addDays, pad: pad2, money: money, period: period };
  var bidPrice = Number(CASE.bidPrice || 0);
  var firstPrice = Number(CASE.firstPrice || 0);
  var saleDate = CASE.bidDate || CASE.winDate || CASE.saleDate || null;
  var BASE = saleDate ? parseIso(saleDate) : (CASE.claimDate ? addMon(parseIso(CASE.claimDate), 3) : null);
  /* 2027-01-01 1단계 — 13역 날짜 정본(dates13 = 물건기본 정보 원본 CASE_BASIC.d13)만 쓴다. 옛 날짜 계산식(else 폴백)은 제거했다.
     dates13 이 없는 호출(방어)은 빈 D·빈 기간으로 두어 화면이 «확인 필요»로 표시된다. */
  var D13 = CASE.dates13 || null;
  /* 2027-01-02 — 대금납부일(paidDate): CASE_BASIC 레코드 또는 buildState 옵션으로 들어온 실제 완납일. 없으면 null(기존 D[7] 예상 표시 유지). */
  var paidRaw = CASE.paidDate || (CASE.basic && CASE.basic.paidDate) || null;
  var PAID = paidRaw ? parseIso(paidRaw) : null;
  var D = {}, PER = { 12: { from: null, to: null }, 13: { from: null, to: null } };
  if (D13) {
    for (var k13 = 1; k13 <= 11; k13++) D[k13] = parseIso(D13[String(k13)]);
    PER = {
      12: { from: (D13['12'] && D13['12'].from) ? parseIso(D13['12'].from) : null, to: (D13['12'] && D13['12'].to) ? parseIso(D13['12'].to) : null },
      13: { from: (D13['13'] && D13['13'].from) ? parseIso(D13['13'].from) : null, to: (D13['13'] && D13['13'].to) ? parseIso(D13['13'].to) : null }
    };
    BASE = D[3] || BASE;
  }
  PER[12].txt = (PER[12].from ? period(PER[12].from, PER[12].to) : '확인 필요');
  PER[13].txt = (PER[13].from ? period(PER[13].from, PER[13].to) : '확인 필요');

  var TM = CASE.decisionTime || null;
  var DEC_HHMM = TM ? (pad2(TM.h) + ':' + pad2(TM.m)) : '재판 시간 확인';
  var DEC_KO = TM ? (TM.m === 0 ? (TM.h + '시') : (TM.h + '시 ' + TM.m + '분')) : '재판 시간 확인';
  var MONEY10 = Math.round(bidPrice * 0.1);
  var BOND_WON = DateU.money(MONEY10) + '원';
  var BOND_MAN = manText(MONEY10);
  var NOWDT = new Date();
  var A_DEADLINE = D[4] ? new Date(D[4].getTime()) : null;
  if (A_DEADLINE) A_DEADLINE.setHours(TM ? TM.h : 23, TM ? TM.m : 59, 0, 0);
  var PASSED1 = A_DEADLINE ? (NOWDT > A_DEADLINE) : false;
  var PREBID = !(bidPrice > 0);
  var CUR = 4;
  (function () {
    if (PREBID) {
      /* 2027-01-02 (시트1 415행) — 낙찰 전도 «다가올 역» 기준: 오늘(포함) 이후 첫 13역 날짜가 «지금 내 자리».
         낙찰 후와 같은 for 문만 쓰고, 낙찰 후 전용 보정(PASSED1·CUR<4)은 쓰지 않는다. */
      for (var kp = 1; kp <= 11; kp++) { if (D[kp] && D[kp] >= TODAY) { CUR = kp; break; } }
      return;
    }
    for (var k = 1; k <= 11; k++) { if (D[k] && D[k] >= TODAY) { CUR = k; break; } }
    if (PER[12].from && TODAY > PER[12].from) CUR = 12;
    if (PER[13].from && TODAY >= PER[13].from) CUR = 13;
    if (PASSED1 && CUR < 5) CUR = 5;
    if (CUR < 4) CUR = 4;
  })();
  var STAGE2 = PASSED1 || CUR >= 5;
  /* 2027-01-02 (시트1 417행) — 낙찰 전에는 금액을 알 수 없으니 «낙찰금액의 10%»로 표시(0원 카운트업 금지). */
  var BOND_BIG = (bidPrice > 0) ? (STAGE2 ? BOND_MAN : BOND_WON) : '낙찰금액의 10%';
  var BOND_SMALL = (bidPrice > 0) ? (STAGE2 ? BOND_WON : BOND_MAN) : '';
  var S0 = {
    TODAY: TODAY, bidPrice: bidPrice, firstPrice: firstPrice, BASE: BASE,
    D: D, PER: PER, TM: TM, DEC_HHMM: DEC_HHMM, DEC_KO: DEC_KO,
    MONEY10: MONEY10, BOND_WON: BOND_WON, BOND_MAN: BOND_MAN,
    BOND_BIG: BOND_BIG, BOND_SMALL: BOND_SMALL,
    BOND_CH: Math.max(String(BOND_BIG).length, String(BOND_SMALL).length),
    PASSED1: PASSED1, PREBID: PREBID, CUR: CUR, STAGE2: STAGE2,
    PAID: PAID, paidDate: PAID,
    isPre: !!CASE.isPre, mode: 'owner', root: null, hooks: {},
    ANIM: { off: false }
  };
  S0.DATA = dataOf(S0);
  return S0;
}

/* ────────────────────────────────────────────────────────────────
   역별 안내 카드 문구 — owner-sample.html DATA 그대로
   ──────────────────────────────────────────────────────────────── */
function dataOf(x) {
  return {
    1: {
      no: '1', name: '경매개시',
      body: [
        '법원이 채권자의 신청으로 이 집의 경매를 시작한 날입니다. 이 날부터 등기부에 경매개시결정 기입등기가 되고 경매 절차가 진행됩니다.',
        '매각기일 전이라 <b>회생·파산, 채무 변제, 매매·임대차</b> 가운데 고를 수 있는 선택지가 가장 많은 단계입니다. 채권자와 조정할 시간도 남아 있습니다.'
      ],
      todo: '채권자와 변제·조정 협의 · 매각기일 전 선택지 확인',
      note: { k: '경매개시결정일', v: x.D[1] ? fs(x.D[1]) : '확인 필요 (법원 기록 확인)' }
    },
    2: {
      no: '2', name: '배당요구종기',
      body: [
        '배당을 받으려는 채권자가 법원에 배당요구를 해 두어야 하는 마지막 날입니다. 이 날이 지나면 뒤늦게 배당을 받을 수 없습니다(배당요구종기).',
        '경매개시결정일부터 두 달 안팎으로 정해지고, 매각기일보다 훨씬 앞섭니다. 이미 지난 날짜라도 내가 배당받을 돈이 있는지는 배당 절차에서 따져 볼 수 있습니다.'
      ],
      todo: '배당요구종기 지났는지 확인 · 내가 배당받을 돈 있는지 정리',
      note: { k: '배당요구종기', v: x.D[2] ? fs(x.D[2]) : '일정 확인중' }
    },
    3: {
      no: '3', name: '매각기일·낙찰',
      body: [
        '법원이 정한 매각기일(입찰기일)에 입찰이 이뤄지고 새 주인(낙찰자)이 정해지는 날입니다.',
        '낙찰 뒤에도 <b>대금 납부 전까지는 채무 변제·매매·임대차</b>로 정리할 수 있고, 낙찰일부터 7일 안에는 <b>공탁금 없이 1차 이의신청(4번)</b>이 가능합니다.'
      ],
      todo: '낙찰일부터 7일 안에 1차 이의신청(4번) 준비',
      note: (x.bidPrice > 0)
        ? { k: '낙찰대금', v: money(x.bidPrice) + '원' + ' (최초매각가의 ' +
            (x.bidPrice / x.firstPrice * 100).toFixed(2).replace(/\.?0+$/, '') + '%)' }
        : { k: '낙찰대금', v: '확인 필요 (낙찰 전)' }
    },
    4: { no: '4', name: '1차 이의신청', pdf: 4 },
    5: { no: '5', name: '2차 이의신청', pdf: 5 },
    6: {
      no: '6', name: '대금 납부 통보',
      body: ['법원이 낙찰자에게 대금 납부를 안내하는 단계입니다. 아직 정리할 시간이 남아 있습니다.'],
      todo: '대금납부기한 확인 · 채권자와 합의 확인',
      note: x.PAID
        ? { k: '대금납부일', v: fs(x.PAID) + ' (' + dow(x.PAID) + ')' }
        : { k: '대금납부기한', v: x.D[7] ? fs(x.D[7]) + ' (' + dow(x.D[7]) + ') · 예상' : '확인 필요' }
    },
    7: {
      no: '7', name: '대금 납부',
      body: ['낙찰자가 대금을 완납하고 소유권이 넘어가는 구간입니다.'],
      todo: '대금납부기한까지 납부 · 완납 전 취하·변제 정리 확인',
      pay: true
    },
    8: {
      no: '8', name: '인도명령 결정',
      body: ['법원이 “집을 비워 달라”는 결정을 내리는 단계입니다.'],
      todo: '기한 확인 · 낙찰자와 이사 시기·비용 협의',
      note: { k: '인도명령 신청', v: '날짜 미지정 (대금 완납 후 신청)' }
    },
    9: {
      no: '9', name: '채무자 배당이의',
      body: ['낙찰대금을 채권자에게 나누는 절차가 시작됩니다.'],
      todo: '3일 전부터 배당표 확인 · 잘못 계산 정리',
      note: { k: '기일 3일 전', v: x.D[9] ? fs(x.D[9]) + '부터 배당표 확인 가능 (예상)' : '확인 필요' }
    },
    10: {
      no: '10', name: '배당기일·배당이의',
      body: ['배당기일 당일에 배당표가 확정됩니다.'],
      todo: '기일이 끝나기 전까지 이의 · 직접 못 가면 서면 제출',
      note: { k: '배당기일', v: x.D[10] ? fs(x.D[10]) + ' (' + dow(x.D[10]) + ') · 예상' : '확인 필요' }
    },
    11: {
      no: '11', name: '배당이의 소송',
      body: ['다툼이 정리되지 않으면 기일 후 7일 안에 소를 내야 합니다.'],
      todo: '7일 안에 소 제기 · 그때까지 문제된 돈은 묶임',
      note: { k: '기일 후 7일', v: x.D[11] ? fs(x.D[11]) + '까지 (예상)' : '확인 필요' }
    },
    12: {
      no: '12', name: '강제집행 예고',
      period: 12,
      body: ['집행관이 예고문을 붙이고 실제 집행일을 잡는 구간입니다.'],
      todo: '예고문 확인 · 집행일 전 이사 시기·비용 협의',
      note: { k: '이 기간은', v: '사정에 따라 달라지는 예상 기간입니다' }
    },
    13: {
      no: '13', name: '강제집행',
      period: 13,
      body: ['집행관이 실제로 집을 비우게 하는 종착역입니다.'],
      todo: '집행일 확인 · 짐 반출 대비 · 지금 상담',
      video: true,
      note: { k: '이 기간은', v: '사정에 따라 달라지는 예상 기간입니다' }
    },
    orange: {
      no: '🟠', name: '채무 변제 · 매매', orange: true,
      body: [],
      note: { k: '적용 범위', v: '대금 납부(7번) 전까지만 · 세부 조건은 상담에서 확인' }
    },
    xfer: {
      no: '🔄', name: '회생·파산', xfer: true,
      body: [
        '경매를 멈추고 빚을 정리하는 방법입니다. <b>개인회생</b>은 법원이 정한 범위에서 빚을 갚아 나가면서 경매를 멈추는 절차이고, <b>파산</b>은 갚을 수 없는 빚을 정리하는 절차입니다.',
        '갈아타면 2차 이후 단계는 가지 않아도 됩니다. 어느 쪽이 맞는지는 소득·재산·빚의 종류에 따라 달라지므로 상담에서 확인하셔야 합니다.'
      ],
      note: { k: '적용 시점', v: '5~9 단계에서도 회생·파산으로 바꿀 수 있지만, 시간이 지날수록 선택지가 줄어듭니다' }
    }
  };
}

/* ────────────────────────────────────────────────────────────────
   상태 도우미
   ──────────────────────────────────────────────────────────────── */
var S = null;                        /* 지금 화면의 사건 상태 */
var MODE = 'owner';
var BSEL = 'red';
var BUB = { on: false, mode: 'red' };
var ANIM = { off: false };
var CARD_HOLD = false;
var CARD_FIX = 0;
var STABLE_H = {};
var C4 = { opened: false };
var MAP = { ready: false, token: 0 };
var MAP_TIMERS = [];
var AUTO = { t: null };
var CYCLE_MS = 7200;
var timers = { feeLoop: null, feeAltT: null, feeAltSeq: [], countToken: 0 };
var mtTimer = null;

function stateOf(k) { return k < S.CUR ? 'past' : (k === S.CUR ? 'now' : 'next'); }
function whenHtml(k) {
  if (S.PER[k]) return S.PER[k].from ? S.PER[k].txt : '<span class="chk-when">일정 확인중</span>';
  var d = (Number(k) === 7 && S.PAID) ? S.PAID : S.D[k];
  if (!d) return '<span class="chk-when">일정 확인중</span>';
  return fmtD(d);
}
function ddayOf(k) {
  var d = (Number(k) === 7 && S.PAID) ? S.PAID : S.D[k];
  if (!d) return null;
  var dd = Math.round((d - S.TODAY) / 86400000);
  return dd < 0 ? 0 : dd;
}
function DDAY(k) {
  var d = S.PER[k] ? S.PER[k].from : ((Number(k) === 7 && S.PAID) ? S.PAID : S.D[k]);
  return d ? Math.round((d - S.TODAY) / 86400000) : null;
}
function stationName(s) {
  if (s.k === 3 && S.PREBID) return '매각기일';
  return s.nm;
}
function isPreCase() { return !!(S && S.isPre); }
function ballsFor(k) { if (k >= 1 && k <= 5) return isPreCase() ? ['red', 'orange', 'green'] : ['red', 'orange']; return (k === 6) ? ['red', 'green', 'orange'] : ['red', 'green']; }
function togCapText() {
  if (BSEL === 'green') return '회생·파산';
  if (BSEL === 'orange') return '채무 변제 · 매매';
  return (ST[S.CUR - 1] && ST[S.CUR - 1].nm) || (S.CUR + '번째 역');
}
function bondBig(cls) { return '<span class="' + cls + '">' + S.BOND_BIG + '</span>'; }
function bondSmall(cls) { return S.BOND_SMALL ? '<span class="' + cls + '">(' + S.BOND_SMALL + ')</span>' : ''; }
/* 공탁금 큰 숫자 칸(상세 카드 5번) — 작은 괄호 금액이 없으면 빈 «()»를 만들지 않는다 */
function bondNowHtml() { return '<span class="cnow-main">' + S.BOND_BIG + '</span>' + (S.BOND_SMALL ? '<span class="cnow-sub">(' + S.BOND_SMALL + ')</span>' : ''); }

/* 막대·모바일 범례의 일수 — 실제 날짜 차이로 자동 계산 */
function daySpan(a, b) {
  if (!a || !b) return '';
  return Math.round((b.getTime() - a.getTime()) / 86400000) + '일';
}
function updateSpanDays() {
  if (!S || !S.root) return;
  var e1 = S.root.querySelector('#sp-a-day');
  var e2 = S.root.querySelector('#sp-b-day');
  if (e1) e1.textContent = daySpan(S.D[3], S.D[4]);
  if (e2) e2.textContent = daySpan(S.D[4], S.D[5]);
}

/* ────────────────────────────────────────────────────────────────
   역 하나 그리기
   ──────────────────────────────────────────────────────────────── */
function stationHtml(s) {
  var CUR = S.CUR;
  var isOwner = S.mode === 'owner';
  var st = stateOf(s.k);
  var extra = '';
  if (s.k === 1) extra += ' head';
  if (s.k === 13) extra += ' tail';
  if (s.k === CUR) extra += ' s4 cur' + (isOwner && BSEL === 'green' ? ' green' : (isOwner && BSEL === 'orange' ? ' orange' : ''));
  if (s.k === 5 && CUR === 4) extra += ' fee';
  if (s.k === 12 || s.k === 13) extra += ' exec';
  var cls = 'stn ' + st + extra;
  var c = stColor(s.k);
  var style = c ? ' style="--stc:' + c + '"' : '';

  var items = s.items ? '<span class="items">' + s.items.map(function (x) { return '<i>' + x + '</i>'; }).join('') + '</span>' : '';

  var cam = (isOwner && s.k === 12)
    ? '<span class="cam" data-cam="1" role="button" tabindex="0" aria-label="강제집행 현장 영상 보기">' + playIc() + '</span>'
    : '';
  var nm2 = '<span class="nm3">' + stationName(s) + ((s.k > CUR && !(s.k === 2 && isPreCase()) && !(s.k === 7 && S.PAID)) ? '<span class="plan">(예상)</span>' : '') + cam + '</span>';

  var camUnder = (isOwner && (s.k === 4 || s.k === 5))
    ? '<span class="cam" data-cam="' + s.k + '" role="button" tabindex="0" aria-label="관련 영상 미리보기">' + playIc() + '</span>'
    : '';

  var big = '';
  if (s.k === 4 && !S.STAGE2 && CUR === 4) big = '<span class="free-blue">공탁금납부 없음(무료)</span>';
  if (s.k === 5 && st !== 'past') big = '<span class="fee-blue fee-slot" id="fee-slot">' +
    '<span class="fee-on">공탁금납부 <span class="amt" id="fee-roll">' + S.BOND_BIG + '</span></span>' +
    '<a class="fee-alt" href="https://open.kakao.com/o/sQNhLb4h" target="_blank" rel="noopener" onclick="event.stopPropagation()"><span>공탁금이 없으신가요?</span><span><u>문의 바랍니다.</u></span></a>' +
    '</span>';

  var under = '';
  if (s.k === CUR) {
    under = '<span class="nmcap" id="tog-cap">' + togCapText() + '</span>' + camUnder;
  } else if (s.k === 4 || s.k === 5) {
    under = '<span class="nmcap">' + (s.k === 4 ? '1차 이의신청' : '2차 이의신청') + '</span>' + camUnder;
  }

  var sub45 = (s.k === 4 || s.k === 5)
    ? '<span class="sub45">' + (s.k === 4 ? '매각결정기일' : '매각결정 확정기일') + ((s.k > CUR) ? '<span class="plan">(예상)</span>' : '') + '</span>'
    : '';

  var dcap = '';
  var showDday = (s.k === CUR) || (CUR === 4 && s.k === 5);
  /* 2027-01-02 (시트1 418행) — 대금납부일(paidDate)이 있으면 7역 D-day도 그 날 기준(상세 카드 DDAY와 같은 날) */
  var ddDate = (Number(s.k) === 7 && S.PAID) ? S.PAID : S.D[s.k];
  if (showDday && ddDate && ddDate >= S.TODAY) {
    var ddLeft = Math.round((ddDate - S.TODAY) / 86400000);
    dcap = '<span class="doval">D-' + ddLeft + '일</span>';
  }

  var objp = (s.k === 4 || s.k === 5)
    ? '<span class="obj-paren">(' + (s.k === 4 ? '1차 이의신청' : '2차 이의신청') + ')</span>'
    : '';
  var head = '<span class="when-line' + ((s.k === CUR && (s.k === 4 || s.k === 5)) ? ' obj-blink' : '') + '">' + dcap + '<span class="when">' + whenHtml(s.k) + '</span>' + objp + '</span>';
  var lbl = head + nm2 + big + items;
  if (s.k === 4 || s.k === 5) lbl = head + sub45 + big + items;

  return '<div role="button" tabindex="0" class="' + cls + '" data-k="' + s.k + '" aria-pressed="false"' + style +
    ' aria-label="' + s.k + '번째 역 ' + s.nm + '" data-nm="' + s.nm + '">' +
    '<span class="lbl">' + lbl + '</span>' +
    '<span class="dw"><span class="dot"><span class="n">' + s.k + '</span></span></span>' +
    '<span class="under">' + under + '</span>' +
    '</div>';
}

function renderStations() {
  var root = S.root;
  if (!root) return;
  var bh = root.querySelector('#map-bub-host');
  if (bh) bh.innerHTML = '';
  var top = ST.filter(function (s) { return s.k <= 7; });
  var bot = ST.filter(function (s) { return s.k >= 8; }).reverse();
  var rt = root.querySelector('#rowTop'), rb = root.querySelector('#rowBot');
  if (rt) rt.innerHTML = top.map(stationHtml).join('');
  if (rb) rb.innerHTML = '<span class="rail-blank" aria-hidden="true"></span>' + bot.map(stationHtml).join('');
  updateBadge();
  updateSpanDays();
  startFeeLoop();
  startFeeAlt();
  if (S.mode === 'owner') bindCams();
}

/* ────────────────────────────────────────────────────────────────
   노선도(SVG 레일·화살표 흐름·전차)
   ──────────────────────────────────────────────────────────────── */
function buildMap() {
  if (!S || !S.root) return;
  var root = S.root;
  var srows = root.querySelector('#srows');
  var svg = root.querySelector('#rails');
  var bars = root.querySelector('#bars');
  if (!srows || !svg || !bars) return;
  var CUR = S.CUR;

  var wide = W.innerWidth >= 1100;
  svg.innerHTML = '';
  bars.innerHTML = '';
  if (!wide) { svg.style.display = 'none'; bars.style.display = 'none'; return; }
  svg.style.display = 'block';
  bars.style.display = 'block';

  var base = srows.getBoundingClientRect();
  var Wd = base.width, H = base.height;
  var c = {};
  root.querySelectorAll('.stn').forEach(function (el) {
    var d = el.querySelector('.dot').getBoundingClientRect();
    c[el.getAttribute('data-k')] = {
      x: d.left - base.left + d.width / 2,
      y: d.top - base.top + d.height / 2
    };
  });
  if (!c[1] || !c[13]) return;

  svg.setAttribute('viewBox', '0 0 ' + Wd + ' ' + H);
  svg.setAttribute('width', Wd);
  svg.setAttribute('height', H);
  bars.setAttribute('viewBox', '0 0 ' + Wd + ' ' + H);
  bars.setAttribute('width', Wd);
  bars.setAttribute('height', H);

  var NS = 'http://www.w3.org/2000/svg';
  function mk(tag, attrs, parent) {
    var el = document.createElementNS(NS, tag);
    for (var k in attrs) el.setAttribute(k, attrs[k]);
    (parent || svg).appendChild(el);
    return el;
  }
  function segCls(a, b) { return (b <= CUR) ? 'past' : 'future'; }

  for (var k = 1; k <= 6; k++) {
    mk('path', { 'class': 'rail ' + segCls(k, k + 1),
      d: 'M ' + c[k].x + ' ' + c[k].y + ' L ' + c[k + 1].x + ' ' + c[k + 1].y });
  }

  var xr = Wd - 20, rr = Math.min(34, Math.max(14, Math.abs(c[8].y - c[7].y) / 4));
  var dS = 'M ' + c[7].x + ' ' + c[7].y +
           ' H ' + (xr - rr) +
           ' Q ' + xr + ' ' + c[7].y + ' ' + xr + ' ' + (c[7].y + rr) +
           ' V ' + (c[8].y - rr) +
           ' Q ' + xr + ' ' + c[8].y + ' ' + (xr - rr) + ' ' + c[8].y +
           ' H ' + c[8].x;
  mk('path', { 'class': 'rail ' + segCls(7, 8), d: dS });

  for (var m = 8; m <= 12; m++) {
    mk('path', { 'class': 'rail ' + segCls(m, m + 1),
      d: 'M ' + c[m].x + ' ' + c[m].y + ' L ' + c[m + 1].x + ' ' + c[m + 1].y });
  }

  function routeD(from, to) {
    var d = 'M ' + c[from].x + ' ' + c[from].y;
    for (var k2 = from; k2 < to; k2++) {
      if (k2 === 7) d += ' ' + dS.replace(/^M\s*[\d.]+\s+[\d.]+/, '');
      else d += ' L ' + c[k2 + 1].x + ' ' + c[k2 + 1].y;
    }
    return d;
  }

  var reduced = W.matchMedia && W.matchMedia('(prefers-reduced-motion: reduce)').matches;

  if (CUR < 13) {
    var flowD = routeD(CUR, 13);
    mk('path', { 'class': 'flow', id: 'flowPath', d: flowD });
    if (!reduced) {
      for (var q = 0; q < 3; q++) {
        var g = mk('g', { 'class': 'chev' });
        g.appendChild(mk('polygon', { points: '0,-6.2 7,0 0,6.2' }, g));
        var am = mk('animateMotion', {
          dur: '6.2s', repeatCount: 'indefinite', rotate: 'auto', begin: (-2.05 * q) + 's'
        }, g);
        var mp = mk('mpath', {}, am);
        mp.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', '#flowPath');
        mp.setAttribute('href', '#flowPath');
      }
    }
  }

  var dotB = 0;
  [3, 4, 5].forEach(function (kk) {
    var dEl = root.querySelector('.stn[data-k="' + kk + '"] .dot');
    if (dEl) dotB = Math.max(dotB, dEl.getBoundingClientRect().bottom - base.top);
  });
  var yBar = dotB + 17;
  var GAP = 22;
  function spanBar(xa, xb, cls2, label) {
    var mid = (xa + xb) / 2;
    var g = mk('g', { 'class': 'bgrp ' + (cls2 || '') }, bars);
    mk('line', { 'class': 'bline', x1: xa, y1: yBar, x2: mid - GAP, y2: yBar }, g);
    mk('line', { 'class': 'bline', x1: mid + GAP, y1: yBar, x2: xb, y2: yBar }, g);
    mk('line', { 'class': 'btick', x1: xa, y1: yBar - 8, x2: xa, y2: yBar + 8 }, g);
    mk('line', { 'class': 'btick', x1: xb, y1: yBar - 8, x2: xb, y2: yBar + 8 }, g);
    mk('rect', { 'class': 'bhit', x: mid - GAP, y: yBar - 3, width: GAP * 2, height: 6 }, g);
    var t = mk('text', { 'class': 'bday', x: mid, y: yBar + 4.5, 'text-anchor': 'middle' }, g);
    t.textContent = label || '';
  }
  /* 일수는 실제 날짜 차이로 자동 계산 — 3→4 파란 선, 4→5 노란 선 */
  spanBar(c[3].x, c[4].x, 'bar-a', daySpan(S.D[3], S.D[4]));
  spanBar(c[4].x, c[5].x, 'bar-b', daySpan(S.D[4], S.D[5]));

  var trainG = mk('g', { 'class': 'train', id: 'train' });
  trainG.innerHTML =
    '<g class="tinner">' +
    '<path class="beam" d="M 18 -15 L 40 -11 L 40 -4 L 18 -8 Z" fill="#F2B441" />' +
    '<rect x="-21" y="-21" width="42" height="16" rx="5" fill="#C0392B" />' +
    '<rect x="-16" y="-18" width="11" height="7" rx="1.6" fill="#FFF4F1" />' +
    '<rect x="-1" y="-18" width="9" height="7" rx="1.6" fill="#FFF4F1" />' +
    '<rect class="head" x="11" y="-18" width="5" height="7" rx="1.4" fill="#FFD79A" />' +
    '<circle cx="-12" cy="-3.2" r="3" fill="#8C2F39" />' +
    '<circle cx="10" cy="-3.2" r="3" fill="#8C2F39" />' +
    '</g>';
  svg.appendChild(trainG);

  var TOKEN = ++MAP.token;
  var measure = mk('path', { d: routeD(1, CUR > 1 ? CUR : 2) });
  var L = measure.getTotalLength ? measure.getTotalLength() : 0;
  svg.removeChild(measure);

  var STOP_BACK = 34;   /* 기차가 역 당구공 중심보다 앞(진행 반대쪽)에 서는 거리 — 다른 역과 같은 기준 */
  var stopLen = Math.max(0, L - STOP_BACK);
  var START = Math.min(38, Math.max(0, stopLen * 0.2));
  function placeAt(len) {
    var cLen = Math.min(L, Math.max(0, len));
    var p = measure.getPointAtLength(cLen);
    var p2 = measure.getPointAtLength(Math.min(L, cLen + 1));
    var ang = Math.atan2(p2.y - p.y, p2.x - p.x);
    /* 2027-01-02 (시트1 417행) — 1역(첫 역)은 경로 앞쪽으로 돌아갈 자리가 없으니 진행 방향의 반대쪽으로 34px 물려 세운다.
       그러면 다른 역과 똑같이 «기차 끝(빔) = 지금 역 당구공»이 된다. */
    if (len < 0) { p = { x: p.x + Math.cos(ang) * len, y: p.y + Math.sin(ang) * len }; }
    trainG.setAttribute('transform', 'translate(' + p.x + ' ' + p.y + ') rotate(' + (ang * 180 / Math.PI).toFixed(1) + ')');
  }
  measure.setAttribute('fill', 'none'); measure.setAttribute('stroke', 'none');
  svg.appendChild(measure);

  MAP.ready = false;
  svg.classList.remove('go');
  trainG.classList.remove('arrived');

  if (reduced || !L || CUR <= 1) {
    /* 2027-01-02 (시트1 417행) — CUR=1이면 기차도 1역에(예전엔 경로 끝(2역)에 섰다) */
    placeAt(CUR <= 1 ? -STOP_BACK : stopLen);
    svg.classList.add('go');
    MAP.ready = true;
    return;
  }

  var D_LEAD = 420, D_RUN = 2600, D_STOP = 1800, D_FADE = 320, D_HOLD = 420;
  var T_ARRIVE = D_LEAD + D_RUN, T_FADE_OUT = T_ARRIVE + D_STOP, T_FADE_IN = T_FADE_OUT + D_FADE;
  var CYCLE = T_FADE_IN + D_FADE + D_HOLD;
  function easeRun(p) { return p < 0.5 ? 4 * p * p * p : 1 - Math.pow(-2 * p + 2, 3) / 2; }

  function frame(ts) {
    if (TOKEN !== MAP.token || !trainG.isConnected || !svg.isConnected) return;
    if (frame.t0 === undefined) frame.t0 = ts;
    var t = (ts - frame.t0) % CYCLE;
    if (t < D_LEAD) {
      placeAt(START); trainG.style.opacity = '1';
    } else if (t < T_ARRIVE) {
      if (trainG.classList.contains('arrived')) trainG.classList.remove('arrived');
      placeAt(START + (stopLen - START) * easeRun((t - D_LEAD) / D_RUN)); trainG.style.opacity = '1';
    } else if (t < T_FADE_OUT) {
      placeAt(stopLen);
      if (!trainG.classList.contains('arrived')) trainG.classList.add('arrived');
      if (!MAP.ready) {
        MAP.ready = true;
        setTimeout(function () { if (TOKEN === MAP.token && svg.isConnected) svg.classList.add('go'); }, 380);
      }
    } else if (t < T_FADE_IN) {
      placeAt(stopLen); trainG.style.opacity = String(Math.max(0, 1 - (t - T_FADE_OUT) / D_FADE));
    } else if (t < T_FADE_IN + D_FADE) {
      if (trainG.classList.contains('arrived')) trainG.classList.remove('arrived');
      placeAt(START); trainG.style.opacity = String(Math.min(1, (t - T_FADE_IN) / D_FADE));
    } else {
      placeAt(START); trainG.style.opacity = '1';
    }
    requestAnimationFrame(frame);
  }
  placeAt(0);
  requestAnimationFrame(frame);
}

/* ────────────────────────────────────────────────────────────────
   안내 카드(역을 누르면 아래에 나오는 설명)
   ──────────────────────────────────────────────────────────────── */
function curDateHtml() {
  var paidCur = (S.CUR === 7 && S.PAID);
  var d = paidCur ? S.PAID : S.D[S.CUR];
  if (!d) return '<span class="big" style="color:var(--red-deep)">일정 확인중</span>';
  return '<span class="big">' + fmtD(d) + ' <span class="mdate-dow">(' + dow(d) + ')</span></span>' +
    (paidCur ? '' : (d >= S.TODAY ? '<span class="dc-slot"><span class="warn">예상</span></span>' : ''));
}

function pdfCard4() {
  var when = S.D[4] ? fsp(S.D[4]) : '매각결정기일(확인 필요)';
  var trial = S.D[4]
    ? fsp(S.D[4]) + ' <b class="' + (S.TM ? '' : 'trial-when') + '">(' + (S.TM ? S.DEC_HHMM : '재판 시간 확인') + ')</b>'
    : '<span style="color:var(--red-deep);font-weight:900">확인 필요</span>';
  return '' +
    '<div class="pdfbox">' +
      '<p class="pdf-line">' + when + ' 이전까지 법원에 <b>공탁금 납부 없이 \'무료\'로</b> 1차 이의신청이 가능합니다.<br>' +
      '법원에 이의신청을 하면, 법원이 ' + trial + '에 재판을 하고' +
      '<span class="hr-join" aria-hidden="true"></span></p>' +
    '</div>' +
    '<div class="outcome ok blinkA">' +
      '<div class="oh"><b>[법원이 1차 이의신청을 인정해 주면]</b><span>(최고가매각불허가)</span></div>' +
      '<p>' + (S.D[3] ? fsp(S.D[3]) : '해당 낙찰일') + ' 낙찰된 것은 <b class="hl-red">무효 처리</b>가 되고 약 2~3개월 후에 매각이 다시 진행됩니다. ' +
      '그러므로 채무자가 아닌 소유자 등은 입찰에 참여도 할 수 있습니다.</p>' +
    '</div>' +
    '<div class="outcome no blinkB">' +
      '<div class="oh"><b>[법원이 1차 이의신청을 인정해 주지 않으면]</b><span>(최고가매각허가)</span></div>' +
      '<p>' + (S.D[5] ? fsp(S.D[5]) : '2차 마감일(확인 필요)') + '까지 <b>공탁금 ' + bondBig('hl-main') + bondSmall('hl-sub') + '</b>' + (S.PREBID ? '' : ' (낙찰대금의 10%)') + '과 <b>인지대·송달료</b>를 납부하고 ' +
      '마지막 2차 이의신청을 하면, 경매진행이 무조건 일정기간 동안 정지되는 효과가 있어 그동안 낙찰자는 낙찰대금을 납부하지 못하며, ' +
      '소유자·임차인 등은 계속 거주가 가능합니다.</p>' +
    '</div>';
}

function pdfCard5() {
  return '' +
    '<div class="pdfbox">' +
      '<p>' + (S.D[5] ? fsp(S.D[5]) : '2차 마감일(확인 필요)') + '까지 <span class="hl-money">공탁금 ' + bondBig('hl-main') + bondSmall('hl-sub') + '</span>' + (S.PREBID ? '' : ' (낙찰대금의 10%)') + '과 <b>인지대·송달료</b>를 납부하고 ' +
      '마지막 2차 이의신청이 가능합니다.<br>' +
      '마지막 2차 이의신청을 하면, 경매진행이 <b>\'무조건\' 일정기간 동안 정지</b>되는 효과가 있어 그동안 낙찰자는 낙찰대금을 납부하지 못하며, ' +
      '소유자·임차인 등은 계속 거주가 가능합니다.</p>' +
      '<p style="margin-top:6px;">특히 <b>회생신청이나 채무변제</b> 등을 위한 <b>시간을 확보</b>하기 위해서는 최상의 방법입니다.</p>' +
      '<p style="margin-top:6px;">공탁금(낙찰대금의 10%)은 <b>돌려주기도, 돌려주지 않기도</b> 하니, 자세한 내용은 아래를 클릭해 보시기 바랍니다.</p>' +
    '</div>' +
    (S.mode === 'owner'
      ? '<div class="qa-pair">' +
          '<button type="button" class="refund-link" onclick="goQA(\'refund2\')">☞ 공탁금 반환 안내 보기</button>' +
        '</div>'
      : '');
}

function orangeBody() {
  var pre = (S.CUR <= 3);
  return '' +
    '<div class="oc-sec">' +
      '<div class="oc-h"><span class="oc-n">①</span> 채무 변제 — 경매 취하·취소</div>' +
      (pre
        ? '<p>아직 낙찰 전(1~3번)이라 <b>채권자가 받을 돈을 모두 갚고 경매신청을 취하하면</b> 경매가 취소됩니다. 비용이 가장 적게 드는 방법입니다.</p>'
        : '<p>낙찰 뒤(4~6번)에는 <b>낙찰자의 동의를 받거나, 채무와 경매비용을 모두 변제</b>하면 취소를 신청할 수 있습니다. <b>대금 납부(7번) 전까지만</b> 가능합니다.</p>') +
      '<p>어느 경우든 채권자·낙찰자와의 합의가 먼저이고, 합의가 되지 않으면 소송으로 다투게 됩니다.</p>' +
    '</div>' +
    '<div class="oc-sec">' +
      '<div class="oc-h"><span class="oc-n">②</span> 매매 · 임대차</div>' +
      '<p>대금 납부 전(1~6번)에는 <b>소유권이 아직 소유자에게 남아 있어</b> 매매·임대차가 가능합니다. 낙찰가보다 유리한 조건을 찾을 수 있습니다.</p>' +
      '<p>매수인·임대인이 <b>경매가 진행 중이라는 사실을 알고 계약</b>해야 나중에 분쟁이 없습니다. 계약금·잔금 시기와 경매 취소 시점을 함께 맞춰야 합니다.</p>' +
    '</div>';
}

function xferBodyLate() {
  return '<p>대금 납부(7번) 이후에는 소유권이 이미 낙찰자에게 넘어가 <b>인도명령·강제집행·배당은 멈추지 않습니다.</b></p>' +
    '<p>다만 회생·파산으로 <b>남은 채무를 정리</b>할 수 있습니다. 갚아야 할 빚이 줄어드는 것이지, 집을 되찾는 것은 아닙니다.</p>' +
    '<p>어느 쪽이 맞는지는 소득·재산·빚의 종류에 따라 달라지므로 상담에서 확인하셔야 합니다.</p>';
}

function paySteps() {
  /* 2027-01-02 — paidDate(실제 완납일)가 있으면 기한(S.D[7])과 구분해 2~4단계 날짜를 실제 대금납부일로 표시한다. 없으면 기존 그대로. */
  var due = S.D[7] ? fs(S.D[7]) : '확인 필요';
  var paid = S.PAID ? fs(S.PAID) : null;
  var d = paid || due;
  var paidLabel = paid ? '대금납부일' : '대금납부';
  var paidDesc = paid
    ? '낙찰자가 대금을 완납한 날(실제 대금납부일)입니다. 이 날을 기준으로 취하·변제 정리와 소유권 이전이 이뤄집니다.'
    : '낙찰자가 대금을 완납하는 날입니다. 이 날까지가 취하·변제로 정리할 수 있는 마지막 한계선입니다.';
  return '<div class="steps">' +
    '<div class="step"><span class="sd">' + due + '<small>대금납부기한</small></span>' +
      '<span class="sl">대금납부기한</span><p>법원이 정한 이 날까지 낙찰자가 대금을 내야 합니다. 이 기한이 지나면 낙찰이 취소되고 다시 매각될 수 있습니다.</p></div>' +
    '<div class="step"><span class="sd">' + d + '<small>' + paidLabel + '</small></span>' +
      '<span class="sl">' + paidLabel + '</span><p>' + paidDesc + '</p></div>' +
    '<div class="step"><span class="sd">' + d + '<small>소유권 이전</small></span>' +
      '<span class="sl">소유권 이전</span><p>대금이 완납되면 소유권이 낙찰자에게 넘어갑니다. 이때부터 집을 되찾는 일은 사실상 어려워집니다.</p></div>' +
    '<div class="step"><span class="sd">' + d + '<small>인도명령 신청</small></span>' +
      '<span class="sl">인도명령 신청</span><p>낙찰자가 대금을 낸 뒤 법원에 “집을 비워 달라”고 신청하는 단계입니다. 다음 역(8번)에서 결정이 납니다.</p></div>' +
  '</div>';
}

function qaCountOwner(k) {
  try { if (typeof W.qaCountFor === 'function') return W.qaCountFor(k); } catch (e) { }
  return 1;
}

function card(k) {
  if (!S) return '';
  var d = S.DATA[k];
  if (!d) return '';
  var isOwner = S.mode === 'owner';
  var st = (k === 'xfer' || k === 'orange') ? k : stateOf(Number(k));
  var badgeCls = st === 'now' ? ' now' : (st === 'xfer' ? ' xfer' : (st === 'orange' ? ' orange' : (st === 'past' ? '' : (k === '5' || k === 5 ? ' fee' : ' next'))));
  var chipTxt = (st === 'xfer' || st === 'orange' || st === 'now')
    ? '지금 내리실 역'
    : (st === 'past' ? '이미 지난 단계' : '앞으로의 단계');
  var chipCls = ' now'
    + (st === 'xfer' ? ' xfer' : (st === 'orange' ? ' orange' : (Number(k) === 5 ? ' fee' : '')));

  var metaHtml = '';
  if (st === 'orange') {
    metaHtml = '<div class="dc-meta orange"><span class="lab">적용 구간</span>' +
      curDateHtml() +
      '<span class="dc-cur">대금 납부 전 (1~6단계) · 지금 ' + ballCir(S.CUR, 'orange') + '</span></div>';
  } else if (st === 'xfer') {
    metaHtml = '<div class="dc-meta xfer"><span class="lab">' + (S.CUR >= 7 ? '회생·파산을 하면' : '지금 단계') + '</span>' +
      curDateHtml() +
      '<span class="dc-cur">' + (S.CUR >= 7 ? '남은 채무 정리 (경매는 계속)' : '지금 ' + ballCir(S.CUR, 'green') + '에서 바로') + '</span></div>';
  } else if (d.period) {
    metaHtml = '<div class="dc-meta ' + (st === 'now' ? 'now' : (st === 'past' ? 'past' : '')) + '">' +
      '<span class="lab">예상 기간</span>' +
      '<span class="big">' + S.PER[d.period].txt + '</span>' +
      '<span class="dc-slot"><span class="warn">예상 · 변동 가능</span></span></div>';
  } else {
    var n = Number(k);
    var paidN = (n === 7 && S.PAID);
    var extra = '';
    if (n === S.CUR && DDAY(n) > 0) extra += '<span class="dd">D-' + DDAY(n) + '일</span>';
    if (paidN) extra += '<span class="dc-cur">실제 대금납부일</span>';
    else if (n >= 6) extra += '<span class="warn">예상일 · 변동 가능</span>';
    var cls = st === 'now' ? 'now' : (st === 'past' ? 'past' : (n === 5 ? 'fee' : ''));
    var bigDate = paidN ? S.PAID : S.D[n];
    var dateBig = !bigDate
      ? '<span style="color:var(--red-deep)">확인 필요</span>'
      : (n === 4)
        ? fsp(S.D[4]).replace(/\.$/, '') + ' <span class="mdate-hh' + (S.TM ? '' : ' trial-when') + '">' + S.DEC_HHMM + '</span>'
        : fsp(bigDate).replace(/\.$/, '') + ' <span class="mdate-dow">(' + dow(bigDate) + ')</span>';
    var counterBox = (n === 5)
      ? '<span class="counter-box" id="bond-count"><span class="cl">공탁금</span>' +
        '<span class="cnow" id="bond-now" style="display:inline-block;min-width:' + S.BOND_CH + 'ch">' + (S.PREBID ? bondNowHtml() : '0원') + '</span></span>'
      : '';
    metaHtml = '<div class="dc-meta ' + cls + '">' +
      '<span class="lab">' + (paidN ? '대금납부일' : (n === 1 ? '경매개시일' : (n === 2 ? '배당요구종기' : (n === 4 || n === 5 ? '마감일' : (n === 3 ? '낙찰일' : '예상일'))))) + '</span>' +
      '<span class="big">' + dateBig + '</span>' + counterBox +
      '<span class="dc-slot">' + extra + '</span></div>';
  }

  var body = '';
  if (k === 'orange') body = orangeBody();
  else if (k === 'xfer') body = (S.CUR >= 7) ? xferBodyLate() : d.body.map(function (p) { return '<p>' + p + '</p>'; }).join('');
  else if (d.pdf === 4) body = pdfCard4();
  else if (d.pdf === 5) body = pdfCard5();
  else body = d.body.map(function (p) { return '<p>' + p + '</p>'; }).join('');

  var steps = d.pay ? paySteps() : '';
  var noteObj = (k === 'xfer' && S.CUR >= 7)
    ? { k: '적용 범위', v: '대금 납부 후 — 경매·인도명령은 계속 진행됩니다' }
    : d.note;
  var note = noteObj
    ? '<div class="dc-note' + (d.video ? ' warn' : '') + '"><span class="k">' + noteObj.k + '</span><b>' + noteObj.v + '</b></div>'
    : '';
  var vid = (isOwner && d.video)
    ? '<button type="button" class="replay" onclick="vidOpen()">' + playIc() + ' 강제집행 현장 재연 보기 (예정)</button>'
    : '';

  var kk = Number(k);
  var nk = (st === 'xfer' || st === 'orange') ? (S.CUR < 13 ? S.CUR + 1 : null) : (kk < 13 ? kk + 1 : null);
  var next = '';
  if (nk !== null) {
    next = '<button type="button" class="next-stop" onclick="__subwayNext(' + (st === 'xfer' || st === 'orange' ? S.CUR : kk) + ')">' +
      '<span class="ns-l">다음 역 가기</span>' + ballCir(nk) +
      '<span class="ns-nm">' + ST[nk - 1].nm + '</span></button>';
  }
  var jump = '';
  if (isOwner) {
    if (k === 'xfer') {
      jump = '<button type="button" class="qa-jump" onclick="goQATab(\'r\')">' + ballCir(S.CUR, 'green') + ' 회생·파산 관련 질문으로 바로 가기</button>';
    } else if (k === 'orange') {
      jump = '<button type="button" class="qa-jump" onclick="goQASearch(\'변제\')">' + ballCir(S.CUR, 'orange') + ' 관련 질문으로 바로 가기</button>';
    } else {
      var qn = qaCountOwner(k);
      jump = (qn === 0)
        ? '<button type="button" class="qa-jump" disabled aria-disabled="true">' + ballCir(kk) + ' 관련 질문 준비 중</button>'
        : '<button type="button" class="qa-jump" onclick="goQATab(\'' + kk + '\')">' + ballCir(kk) + ' 관련 질문으로 바로 가기</button>';
    }
  }

  var hold = isOwner
    ? '<button type="button" class="card-hold' + (CARD_HOLD ? ' on' : '') + '" id="card-hold" aria-pressed="' +
      (CARD_HOLD ? 'true' : 'false') + '" onclick="toggleCardHold()" title="아래 카드만 멈춥니다. 위 당구공 색은 계속 바뀝니다.">' +
      (CARD_HOLD ? '▶ 애니메이션 켜기' : '⏸ 애니메이션 끄기') + '</button>'
    : '';

  var out = '' +
    '<div class="dc-head">' +
      '<span class="dc-badge' + badgeCls + '">' + ((st === 'orange' || st === 'xfer') ? S.CUR : d.no) + '</span>' +
      '<h3>' + d.name + '</h3>' +
      '<span class="dc-chip' + chipCls + '">' + chipTxt + '</span>' +
      hold +
    '</div>' +
    metaHtml +
    '<div class="dc-body">' + body + '</div>' +
    (d.todo ? '<div class="dc-todo"><span class="k">할 일</span><span>' + d.todo + '</span></div>' : '') +
    steps + note +
    '<div class="dc-foot">' + next + jump + vid + '</div>';
  return paintNums(out);
}

/* ────────────────────────────────────────────────────────────────
   카드 그리기·멈춤(pick)
   ──────────────────────────────────────────────────────────────── */
function stableHeight(k) {
  if (STABLE_H[k]) return STABLE_H[k];
  var root = S.root, detail = root.querySelector('#detail');
  if (!detail) return 0;
  var keys = [String(k)];
  if (Number(k) >= 1 && Number(k) <= 6) keys.push('xfer', 'orange'); else keys.push('xfer');
  var keep = detail.innerHTML, keepMin = detail.style.minHeight;
  detail.style.minHeight = '0px';
  var h = 0;
  keys.forEach(function (key) {
    if (!S.DATA[key]) return;
    detail.innerHTML = card(key);
    h = Math.max(h, detail.getBoundingClientRect().height);
  });
  detail.innerHTML = keep;
  detail.style.minHeight = keepMin;
  STABLE_H[k] = h;
  return h;
}

function pick(k, opts) {
  if (!S || !S.DATA[k]) return;
  var root = S.root;
  if (!root) return;
  var detail = root.querySelector('#detail');
  if (!detail) return;
  var animate = !!(opts && opts.animate);
  var stable = !!(opts && opts.stable);
  var reduce = W.matchMedia && W.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var oldH = detail.offsetHeight;
  timers.countToken++;
  detail.style.minHeight = '0px';
  detail.innerHTML = card(k);
  detail.setAttribute('data-card', (S.mode === 'owner' && String(k) === '4' && BSEL === 'red') ? '4_red' : String(k));
  C4.opened = false;
  if (k === '5') { fitCounter(); setTimeout(runCounter, 120); }
  root.querySelectorAll('.stn').forEach(function (b) {
    b.setAttribute('aria-pressed', b.getAttribute('data-k') === String(k) ? 'true' : 'false');
  });
  var xp = root.querySelector('.xpanel');
  if (xp) xp.setAttribute('aria-pressed', k === 'xfer' ? 'true' : 'false');
  updateBadge();

  if (stable) {
    detail.style.height = ''; detail.style.overflow = ''; detail.style.transition = '';
    detail.style.minHeight = CARD_FIX ? CARD_FIX + 'px' : '';
    var sh = stableHeight(String(k) === 'xfer' || String(k) === 'orange' ? S.CUR : Number(k));
    var gapEl = root.querySelector('#detail-gap');
    if (gapEl) gapEl.style.height = Math.max(0, (sh || 210) - detail.getBoundingClientRect().height).toFixed(2) + 'px';
    return;
  }
  var gapEl2 = root.querySelector('#detail-gap');
  if (gapEl2) gapEl2.style.height = '0px';
  var newH = Math.max(detail.offsetHeight, 210);
  if (animate && !reduce && !ANIM.off && oldH > 60 && Math.abs(newH - oldH) > 2) {
    detail.style.height = oldH + 'px';
    detail.style.overflow = 'hidden';
    detail.style.transition = 'height .26s ease';
    requestAnimationFrame(function () { detail.style.height = newH + 'px'; });
    setTimeout(function () {
      detail.style.height = ''; detail.style.overflow = ''; detail.style.transition = '';
      detail.style.minHeight = CARD_FIX ? CARD_FIX + 'px' : '';
    }, 300);
  } else {
    detail.style.height = ''; detail.style.overflow = ''; detail.style.transition = '';
    detail.style.minHeight = CARD_FIX ? CARD_FIX + 'px' : '';
  }
}
W.pick = pick;

function showCardOnPhone() {
  if (W.innerWidth >= 1100) return;
  setTimeout(function () {
    var root = S && S.root; if (!root) return;
    var d = root.querySelector('#detail');
    if (d && d.scrollIntoView) d.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }, 40);
}

/* ────────────────────────────────────────────────────────────────
   공탁금 숫자·문구 돌아가기
   ──────────────────────────────────────────────────────────────── */
function startFeeLoop() {
  if (timers.feeLoop) { clearInterval(timers.feeLoop); timers.feeLoop = null; }
  rollFee();
  timers.feeLoop = setInterval(function () {
    if (!S || S.ANIM.off || document.hidden) return;
    if (!S.root || !S.root.querySelector('#fee-roll')) return;
    rollFee();
  }, 7200);
}
function startFeeAlt() {
  if (timers.feeAltT) { clearInterval(timers.feeAltT); timers.feeAltT = null; }
  timers.feeAltSeq.forEach(clearTimeout); timers.feeAltSeq = [];
  var slot0 = S.root ? S.root.querySelector('#fee-slot') : null;
  if (!slot0) return;
  slot0.classList.remove('alt');
  function showAlt() { var s = S && S.root && S.root.querySelector('#fee-slot'); if (!s || document.hidden) return; if (!S || S.ANIM.off) return; s.classList.add('alt'); }
  function showFee() { var s = S && S.root && S.root.querySelector('#fee-slot'); if (s) s.classList.remove('alt'); }
  function cycle() {
    if (document.hidden) return;
    showFee();
    timers.feeAltSeq.push(setTimeout(showAlt, 4400));
    timers.feeAltSeq.push(setTimeout(showFee, 6700));
  }
  cycle();
  timers.feeAltT = setInterval(cycle, 7200);
}
function rollFee() {
  var el = S && S.root && S.root.querySelector('#fee-roll');
  if (!el || !S) return;
  el.style.display = 'inline-block';
  el.style.textAlign = 'left';
  el.style.minWidth = String(S.BOND_BIG).length + 'ch';
  /* 2027-01-02 (시트1 417행) — 낙찰 전에는 0원부터 세지 않고 «낙찰금액의 10%»를 그대로 보여 준다 */
  if (S.PREBID || S.ANIM.off || S.CUR > 5) { el.textContent = S.BOND_BIG; return; }
  var to = S.MONEY10, t0 = null, DUR = 3200, my = (W.__v16subFeeToken = (W.__v16subFeeToken || 0) + 1);
  function step(ts) {
    if (my !== W.__v16subFeeToken || !el.isConnected) return;
    if (!S || S.ANIM.off) { el.textContent = S.BOND_BIG; return; }
    if (t0 === null) t0 = ts;
    var p = Math.min(1, (ts - t0) / DUR);
    el.textContent = money(Math.round(to * (1 - Math.pow(1 - p, 3)))) + '원';
    if (p < 1) requestAnimationFrame(step);
    else el.textContent = S.BOND_BIG;
  }
  requestAnimationFrame(step);
}
function fitCounter() {
  var root = S && S.root; if (!root) return;
  var out = root.querySelector('#bond-now');
  if (!out || !S) return;
  var probe = document.createElement('span');
  probe.className = 'cnow';
  probe.style.cssText = 'position:absolute;left:-9999px;top:0;white-space:nowrap;';
  probe.innerHTML = bondNowHtml();
  out.appendChild(probe);
  var w = probe.getBoundingClientRect().width;
  out.removeChild(probe);
  if (w > 0) { out.style.display = 'inline-block'; out.style.minWidth = Math.ceil(w) + 'px'; }
}
function runCounter() {
  var root = S && S.root; if (!root) return;
  var box = root.querySelector('#bond-count');
  var out = root.querySelector('#bond-now');
  if (!box || !out || !S) return;
  var my = ++timers.countToken;
  var to = S.MONEY10, t0 = null, DUR = 3200;
  box.classList.remove('done');
  if (S.PREBID || S.ANIM.off) {
    /* 낙찰 전(금액 미정)·애니메이션 끔 → 0원 없이 바로 최종 글 */
    out.innerHTML = bondNowHtml();
    box.classList.add('done');
    return;
  }
  out.textContent = '0원';
  function step(ts) {
    if (my !== timers.countToken) return;
    if (t0 === null) t0 = ts;
    var p = Math.min(1, (ts - t0) / DUR);
    var e = 1 - Math.pow(1 - p, 3);
    var v = Math.round(to * e);
    out.textContent = money(v) + '원';
    if (p < 1) requestAnimationFrame(step);
    else {
      out.innerHTML = bondNowHtml();
      box.classList.add('done');
    }
  }
  requestAnimationFrame(step);
}

/* ────────────────────────────────────────────────────────────────
   owner 전용: 당구공 색(현재 단계·채무 변제/매매·회생/파산) 자동 전환
   ──────────────────────────────────────────────────────────────── */
function applyMapMode(mode) {
  if (!S) return;
  var root = S.root;
  var CUR = S.CUR;
  var cut = (mode !== 'red' && CUR <= 6) ? CUR + 1 : null;
  var srows = root.querySelector('#srows');
  MAP_TIMERS.forEach(clearTimeout); MAP_TIMERS = [];
  root.querySelectorAll('.stn.gone').forEach(function (el) { el.classList.remove('gone'); });
  if (srows) srows.classList.toggle('green-mode', !!cut);
  var mc0 = root.querySelector('.map-card');
  var routeEnd = (CUR > 1) ? CUR : 2;
  if (mc0) {
    mc0.classList.toggle('green-mode', !!cut);
    mc0.classList.toggle('train-off', !!cut && routeEnd > cut - 1);
  }
  if (!cut) { placeBallBubble(); return; }
  var step = ANIM.off ? 0 : 110;
  for (var k = cut; k <= 13; k++) {
    (function (kk, i) {
      var run = function () {
        var el = root.querySelector('.stn[data-k="' + kk + '"]');
        if (el) el.classList.add('gone');
      };
      if (step) MAP_TIMERS.push(setTimeout(run, i * step)); else run();
    })(k, k - cut);
  }
  placeBallBubble();
}

function resetMap() {
  if (!S) return;
  var root = S.root;
  MAP_TIMERS.forEach(clearTimeout); MAP_TIMERS = [];
  root.querySelectorAll('.stn.gone').forEach(function (el) { el.classList.remove('gone'); });
  var mcR = root.querySelector('.map-card');
  if (mcR) mcR.classList.remove('train-off');
  var srows = root.querySelector('#srows');
  if (srows) srows.classList.remove('green-mode');
}

function stopAutoBall() {
  if (AUTO.t) { clearInterval(AUTO.t); AUTO.t = null; }
  if (W.__AUTO_T) { clearInterval(W.__AUTO_T); W.__AUTO_T = null; }
}
function startAutoBall() {
  stopAutoBall();
  if (!S || S.mode !== 'owner' || ANIM.off) return;
  AUTO.t = W.__AUTO_T = setInterval(function () {
    if (!S || S.ANIM.off || document.hidden) return;
    var list = ballsFor(S.CUR);
    var i = list.indexOf(BSEL);
    selectBall(list[(i + 1) % list.length], { auto: true });
  }, CYCLE_MS);
}

function updateBadge() {
  if (!S || !S.root) return;
  var badge = S.root.querySelector('#map-badge');
  if (!badge) return;
  if (S.mode === 'owner') {
    badge.classList.toggle('xfer', BSEL === 'green');
    badge.classList.toggle('orange', BSEL === 'orange');
  }
  badge.innerHTML = '지금 내리실 역 <span class="mk' + (S.mode === 'owner' ? ' ' + BSEL : '') + '" id="map-mk">' + S.CUR + '</span>';
}

function placeBallBubble() {
  if (!S || S.mode !== 'owner') return;
  var root = S.root;
  var host = root.querySelector('#map-bub-host');
  var card = root.querySelector('.map-card');
  if (!host || !card) return;
  host.style.left = ''; host.style.top = ''; host.style.right = '';
  var bub = host.querySelector('.ballbub');
  if (!bub) return;
  if (W.innerWidth <= 1099) return;
  var cur = card.querySelector('.stn.cur');
  if (!cur) return;
  var lbl = cur.querySelector('.lbl'), dot = cur.querySelector('.dot'), und = cur.querySelector('.under');
  if (!lbl || !dot) return;
  var cr = card.getBoundingClientRect();
  var lr = lbl.getBoundingClientRect(), dr = dot.getBoundingClientRect();
  var ur = und ? und.getBoundingClientRect() : dr;
  var bw = bub.offsetWidth, bh = bub.offsetHeight, PAD = 10;
  var stTop = Math.min(lr.top, dr.top) - cr.top;
  var stLeft = Math.min(lr.left, dr.left) - cr.left;
  var stRight = Math.max(lr.right, dr.right) - cr.left;
  var stBottom = Math.max(lr.bottom, dr.bottom, ur.bottom) - cr.top;
  var cands = [
    { l: stRight + 12, t: stTop },
    { l: stRight + 12, t: dr.top - cr.top - 6 },
    { l: stLeft, t: stBottom + 10 },
    { l: stLeft - bw - 12, t: stTop },
    { l: cr.width - bw - 20, t: 6 }
  ];
  var cut = card.classList.contains('green-mode');
  var obs = [];
  card.querySelectorAll('.stn').forEach(function (el) {
    if (el === cur) return;
    var k = Number(el.getAttribute('data-k'));
    if (cut && k > S.CUR) return;
    if (el.classList.contains('gone')) return;
    ['.lbl', '.under', '.dot'].forEach(function (s) {
      var e = el.querySelector(s);
      if (!e) return;
      var b = e.getBoundingClientRect();
      if (b.width < 1 || b.height < 1) return;
      obs.push({ l: b.left - cr.left, t: b.top - cr.top, r: b.right - cr.left, b: b.bottom - cr.top });
    });
  });
  var mt = card.querySelector('.map-top');
  if (mt) { var mb = mt.getBoundingClientRect(); obs.push({ l: mb.left - cr.left, t: mb.top - cr.top, r: mb.right - cr.left, b: mb.bottom - cr.top }); }
  function cost(c) {
    var box = { l: c.l, t: c.t, r: c.l + bw, b: c.t + bh }, a = 0;
    if (box.l < PAD || box.t < PAD || box.r > cr.width - PAD || box.b > cr.height - PAD) a += 1e7;
    obs.forEach(function (o) {
      var w = Math.min(box.r, o.r) - Math.max(box.l, o.l);
      var h = Math.min(box.b, o.b) - Math.max(box.t, o.t);
      if (w > 0 && h > 0) a += w * h;
    });
    return a;
  }
  var best = cands[0], bc = cost(best);
  for (var i = 1; i < cands.length; i++) {
    var c2 = cost(cands[i]);
    if (c2 < bc - 1) { bc = c2; best = cands[i]; }
  }
  host.style.left = Math.round(Math.max(PAD, Math.min(best.l, cr.width - bw - PAD))) + 'px';
  host.style.top = Math.round(Math.max(PAD, Math.min(best.t, cr.height - bh - PAD))) + 'px';
  host.style.right = 'auto';
}

function selectBall(mode, opts) {
  if (!S || S.mode !== 'owner') return;
  if (ballsFor(S.CUR).indexOf(mode) < 0) return;
  var root = S.root;
  var auto = !!(opts && opts.auto);
  BSEL = mode;
  if (!auto) BUB.on = true;
  else BUB.on = false;
  var stn = root.querySelector('.stn[data-k="' + S.CUR + '"]');
  if (stn) {
    stn.classList.toggle('green', mode === 'green');
    stn.classList.toggle('orange', mode === 'orange');
    var cap = stn.querySelector('#tog-cap');
    if (cap) cap.innerHTML = togCapText();
    var dot = stn.querySelector('.dot');
    if (dot && !ANIM.off) {
      dot.classList.remove('pulse');
      void dot.offsetWidth;
      dot.classList.add('pulse');
    }
    var dw = stn.querySelector('.dw');
    var old = dw ? dw.querySelector('.ballbub') : null;
    if (old) old.remove();
    var bubHost = root.querySelector('#map-bub-host');
    if (bubHost) {
      bubHost.innerHTML = '';
      if (BUB.on) {
        BUB.mode = mode;
        bubHost.innerHTML = ballBubbleHtml();
      }
    }
  }
  BUB.mode = mode;
  if (!auto) { stopAutoBall(); applyMapMode(mode); }
  updateBadge();
  placeBallBubble();
  var key = (mode === 'red') ? String(S.CUR) : (mode === 'green' ? 'xfer' : 'orange');
  if (!(auto && CARD_HOLD)) pick(key, { animate: !auto, stable: true });
  if (W.__LOG) W.__LOG.push({ t: Math.round(performance.now()), src: auto ? 'auto' : 'ball', k: S.CUR, mode: mode });
  if (!auto && W.updateHoldBtn) W.updateHoldBtn();
}

function toggleBallFlow() {
  if (!S || S.mode !== 'owner') return;
  if (ANIM.off) {
    var l0 = ballsFor(S.CUR), i0 = l0.indexOf(BSEL);
    selectBall(l0[(i0 + 1) % l0.length], {});
    return;
  }
  if (AUTO.t) {
    selectBall(BSEL, {});
  } else {
    BUB.on = false;
    var bh0 = S.root.querySelector('#map-bub-host');
    if (bh0) bh0.innerHTML = '';
    applyMapMode('red');
    startAutoBall();
    if (W.updateHoldBtn) W.updateHoldBtn();
  }
}

/* ────────────────────────────────────────────────────────────────
   역 이동·애니메이션 켜기/끄기·카드 멈춤
   ──────────────────────────────────────────────────────────────── */
function gotoStation(k) {
  if (!S) return;
  k = Number(k);
  if (!(k >= 1 && k <= 13)) return;
  S.CUR = k;
  S.STAGE2 = S.PASSED1 || S.CUR >= 5;
  BSEL = 'red'; BUB.on = false;
  if (S.mode === 'owner') {
    stopAutoBall();
    resetMap();
    var mc = S.root.querySelector('.map-card'); if (mc) mc.classList.remove('green-mode');
    placeBallBubble();
  }
  renderStations();
  buildMap();
  updateBadge();
  pick(String(k), { animate: S.mode === 'owner' });
  if (S.mode === 'owner') startAutoBall();
}

function applyAnimOff(off) {
  if (!S) return;
  S.ANIM.off = !!off;
  ANIM.off = !!off;
  var root = S.root;
  if (root) root.classList.toggle('no-anim', S.ANIM.off);
  var b = root ? root.querySelector('#anim-toggle') : null;
  if (b) {
    b.setAttribute('aria-pressed', S.ANIM.off ? 'true' : 'false');
    var tx = b.querySelector('.at-tx');
    if (tx) tx.textContent = S.ANIM.off ? '애니메이션 켜기' : '애니메이션 끄기';
  }
  if (S.mode === 'owner') { if (S.ANIM.off) stopAutoBall(); else startAutoBall(); }
}

function updateHoldBtn() {
  if (!S || !S.root) return;
  var b = S.root.querySelector('#card-hold');
  if (!b) return;
  b.classList.toggle('on', CARD_HOLD);
  b.setAttribute('aria-pressed', CARD_HOLD ? 'true' : 'false');
  b.textContent = CARD_HOLD ? '▶ 애니메이션 켜기' : '⏸ 애니메이션 끄기';
}
W.updateHoldBtn = updateHoldBtn;

W.toggleCardHold = function () {
  if (!S || S.mode !== 'owner') return;
  CARD_HOLD = !CARD_HOLD;
  var key = (BSEL === 'red') ? String(S.CUR) : (BSEL === 'green' ? 'xfer' : 'orange');
  pick(key, { stable: true });
};

/* ────────────────────────────────────────────────────────────────
   역 클릭·키보드
   ──────────────────────────────────────────────────────────────── */
function bindSrows() {
  var root = S.root;
  var SR = root.querySelector('#srows');
  if (!SR) return;
  function closest(el, sel) {
    while (el && el !== SR) { if (el.matches && el.matches(sel)) return el; el = el.parentElement; }
    return null;
  }
  function onBall(el) { selectBall(el.getAttribute('data-ball')); if (S.mode === 'owner') showCardOnPhone(); }
  function onStation(el, target) {
    var k = Number(el.getAttribute('data-k'));
    if (!(k >= 1 && k <= 13)) return;
    if (S.mode === 'owner' && k === S.CUR && closest(target, '.dw')) { toggleBallFlow(); showCardOnPhone(); return; }
    gotoStation(k);
    if (S.mode === 'owner') showCardOnPhone();
  }
  SR.addEventListener('click', function (e) {
    if (closest(e.target, '.cam')) return;
    var pb = closest(e.target, '.pb');
    if (pb) { e.stopPropagation(); onBall(pb); return; }
    var st = closest(e.target, '.stn');
    if (st) onStation(st, e.target);
  });
  SR.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ' && e.key !== 'Spacebar') return;
    var pb = closest(e.target, '.pb');
    if (pb) { e.preventDefault(); onBall(pb); return; }
    var st = closest(e.target, '.stn');
    if (st) { e.preventDefault(); onStation(st, e.target); }
  });
}

/* 다음 역 가기 — 카드 안 단추(onclick)와 owner의 window.pickNext 둘 다 이 함수로 */
W.__subwayNext = function (k) {
  var n = Number(k);
  var to = (n >= 13) ? 1 : n + 1;
  gotoStation(to);
  if (W.__LOG) W.__LOG.push({ t: Math.round(performance.now()), src: 'next', from: n, to: to });
};
W.pickNext = function (k) { W.__subwayNext(k); };

/* ────────────────────────────────────────────────────────────────
   owner 전용: 역 영상 버튼 ▶ · 미리보기 팝업(#cam-pop)
   ──────────────────────────────────────────────────────────────── */
var CAMSET = {
  '12': { h: '강제집행 현장 — 미리 보기', items: ['exec1', 'exec2'], open: 'exec' },
  '4':  { h: '1차 이의신청 — 관련 영상', items: ['common', 'first'], open: 'first4' },
  '5':  { h: '2차 이의신청 — 관련 영상', items: ['common', 'second'], open: 'second5' }
};

function bindCams() {
  if (!S || S.mode !== 'owner') return;
  var root = S.root;
  var pop = root.querySelector('#cam-pop');
  var row = root.querySelector('#cam-pop-row');
  if (!pop || !row) return;
  var VIDS = W.VIDS || {};
  function fill(set) {
    row.innerHTML = set.items.map(function (key) {
      var v = VIDS[key];
      if (!v) return '';
      return '<a class="cp-item" href="' + v.u + '" target="_blank" rel="noopener" data-vid="' + key + '">' +
            '<img class="cp-thumb" src="https://i.ytimg.com/vi/' + v.id + '/hqdefault.jpg" alt="' + v.t + '" loading="lazy">' +
            '<span class="cp-t">' + v.t + '</span>' +
          '</a>';
    }).join('');
  }
  var CURCAM = null;
  function showFor(k) {
    var set = CAMSET[k];
    if (!set) return;
    CURCAM = set.open;
    var h = pop.querySelector('.cp-h');
    if (h) h.innerHTML = playIc() + ' ' + set.h;
    fill(set);
    var st = root.querySelector('.stn[data-k="' + k + '"]');
    if (!st) return;
    var r = st.getBoundingClientRect();
    pop.classList.add('on');
    var w = pop.offsetWidth || 300, hh = pop.offsetHeight || 150;
    var left = Math.min(W.innerWidth - w - 12, Math.max(12, r.left + r.width / 2 - w / 2));
    var mc = root.querySelector('.map-card');
    var top = mc ? (mc.getBoundingClientRect().top - hh - 8) : (r.bottom + 10);
    if (top < 8) top = Math.max(10, r.top - hh - 10);
    pop.style.left = left + 'px';
    pop.style.top = top + 'px';
  }
  function hide() { pop.classList.remove('on'); }
  var xb = pop.querySelector('#cam-pop-x');
  if (xb && !xb.__bound) {
    xb.__bound = true;
    xb.addEventListener('click', function (e) { e.preventDefault(); e.stopPropagation(); hide(); });
  }
  if (!W.__campopOutside) {
    W.__campopOutside = true;
    document.addEventListener('pointerdown', function (e) {
      var root2 = S && S.root;
      var pop2 = root2 ? root2.querySelector('#cam-pop') : null;
      if (!pop2 || !pop2.classList.contains('on')) return;
      if (pop2.contains(e.target)) return;
      if (e.target && e.target.closest && e.target.closest('.cam')) return;
      pop2.classList.remove('on');
    }, true);
  }
  [12, 4, 5].forEach(function (k) {
    var st = root.querySelector('.stn[data-k="' + k + '"]');
    if (!st) return;
    st.addEventListener('mouseenter', function () { showFor(String(k)); });
    st.addEventListener('mouseleave', function () { setTimeout(function () { if (!pop.matches(':hover')) hide(); }, 120); });
    st.querySelectorAll('.tip').forEach(function (t) {
      t.addEventListener('mouseenter', function () { hide(); });
    });
    var cam = st.querySelector('.cam');
    if (cam) {
      cam.addEventListener('click', function (e) { e.stopPropagation(); e.preventDefault(); hide(); if (W.vidOpen) W.vidOpen(CAMSET[String(k)].open); });
      cam.addEventListener('keydown', function (e) { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); e.stopPropagation(); if (W.vidOpen) W.vidOpen(CAMSET[String(k)].open); } });
    }
  });
  if (!pop.__bound) {
    pop.__bound = true;
    pop.addEventListener('mouseleave', hide);
    pop.addEventListener('click', function (e) {
      var a = e.target.closest ? e.target.closest('[data-vid]') : null;
      if (!a) return;
      e.preventDefault();
      hide();
      if (W.vidOpen) W.vidOpen(CURCAM || 'exec');
    });
  }
}

/* ────────────────────────────────────────────────────────────────
   껍데기(HTML) — owner-sample.html Ⅲ 과 index.html #bid= Ⅲ 이 함께 쓴다
   ──────────────────────────────────────────────────────────────── */
function shell(mode) {
  var isOwner = mode === 'owner';
  var head = isOwner
    ? '<h2 class="sec-t sec-t-map">Ⅲ. 경매 사건 진행 과정<span class="mk" aria-hidden="true">※</span><span class="mk-note">날짜·내용은 실제와 다를 수 있습니다</span></h2>'
    : '<div class="v16-sh"><span class="rn">Ⅲ.</span><span>경매 사건 진행 과정</span><span class="sub">날짜·내용은 실제와 다를 수 있습니다</span></div>';
  var bubHost = isOwner ? '<div id="map-bub-host" aria-live="polite"></div>' : '';
  var camPop = isOwner
    ? '<div class="cam-pop" id="cam-pop" role="dialog" aria-label="강제집행 영상 미리보기">' +
        '<div class="cp-h"><span class="pl-tri" aria-hidden="true">▶</span> 강제집행 현장 — 미리 보기</div>' +
        '<button type="button" class="cp-x" id="cam-pop-x" aria-label="닫기">✕</button>' +
        '<div class="cp-row" id="cam-pop-row"></div>' +
        '<div class="cp-n">누르면 큰 화면으로 재생됩니다.</div>' +
      '</div>'
    : '';
  return '' + head +
    '<div class="map-card navy" id="map-card">' +
      bubHost +
      '<div class="map-top">' +
        '<span class="map-badge" id="map-badge">지금 내리실 역 <span class="mk' + (isOwner ? ' red' : '') + '" id="map-mk">4</span></span>' +
        '<button type="button" class="anim-toggle" id="anim-toggle" aria-pressed="false">' +
          '<span aria-hidden="true">⏸</span><span class="at-tx">애니메이션 끄기</span>' +
        '</button>' +
        '<button type="button" class="anim-toggle" id="bg-toggle" aria-pressed="true" title="노선도 바탕색을 흰색과 진한 남색 사이에서 바꿉니다.">' +
          '<span aria-hidden="true">◐</span><span class="bg-tx">바탕색 흰색</span>' +
        '</button>' +
      '</div>' +
      '<div class="srows" id="srows">' +
        '<div class="srow top" id="rowTop"></div>' +
        '<div class="srow bot" id="rowBot"></div>' +
        '<svg class="rails" id="rails" aria-hidden="true"></svg>' +
        '<svg class="bars" id="bars" aria-hidden="true"></svg>' +
      '</div>' +
      '<div class="span-mobile" aria-hidden="true">' +
        '<div class="sp"><span class="sl">낙찰 → 1차</span><span class="sb"></span><b id="sp-a-day"></b><span class="sb"></span></div>' +
        '<div class="sp"><span class="sl">1차 → 2차</span><span class="sb"></span><b id="sp-b-day"></b><span class="sb"></span></div>' +
      '</div>' +
      camPop +
    '</div>' +
    '<section class="detail" id="detail" aria-live="polite"></section>' +
    '<div id="detail-gap" aria-hidden="true"></div>';
}

/* ────────────────────────────────────────────────────────────────
   붙이기(mount) — 화면별 옵션: mode 'owner' | 'bid'
   ──────────────────────────────────────────────────────────────── */
function teardown() {
  stopAutoBall();
  if (timers.feeLoop) { clearInterval(timers.feeLoop); timers.feeLoop = null; }
  if (timers.feeAltT) { clearInterval(timers.feeAltT); timers.feeAltT = null; }
  timers.feeAltSeq.forEach(clearTimeout); timers.feeAltSeq = [];
  MAP_TIMERS.forEach(clearTimeout); MAP_TIMERS = [];
  if (mtTimer) { clearTimeout(mtTimer); mtTimer = null; }
  MAP.token++;
}

function bindUI() {
  var root = S.root;
  var ab = root.querySelector('#anim-toggle');
  if (ab) ab.addEventListener('click', function () { applyAnimOff(!(S && S.ANIM.off)); });
  var bgB = root.querySelector('#bg-toggle');
  if (bgB) bgB.addEventListener('click', function () {
    var mc = root.querySelector('.map-card');
    if (!mc) return;
    var on = mc.classList.toggle('navy');
    bgB.setAttribute('aria-pressed', on ? 'true' : 'false');
    var tx = bgB.querySelector('.bg-tx');
    if (tx) tx.textContent = on ? '바탕색 흰색' : '바탕색 남색';
  });
  bindSrows();
}

function mount(opts) {
  opts = opts || {};
  var mode = opts.mode === 'bid' ? 'bid' : 'owner';
  var root = opts.root || document.getElementById('subway-root');
  if (!root) return null;
  teardown();
  MODE = mode;
  if (mode === 'owner' || !root.querySelector('#srows')) root.innerHTML = shell(mode);
  root.classList.toggle('sw-owner', mode === 'owner');
  root.classList.toggle('sw-bid', mode === 'bid');
  root.classList.remove('no-anim');

  S = buildState(opts.data || {});
  S.mode = mode;
  S.root = root;
  S.hooks = opts.hooks || {};
  S.ANIM = { off: false };
  ANIM.off = false;
  BSEL = 'red';
  BUB = { on: false, mode: 'red' };
  CARD_HOLD = false;
  CARD_FIX = 0;
  STABLE_H = {};
  MAP.ready = false;

  bindUI();
  renderStations();
  buildMap();
  pick(String(S.CUR), { stable: true });

  if (mode === 'owner') {
    /* 카드 높이 고정값(CARD_FIX) 재기 — owner-sample.html 처럼 */
    try {
      var detail = root.querySelector('#detail');
      var keepMin = detail.style.minHeight;
      detail.style.minHeight = '0px';
      var fh = 0;
      ['4', 'xfer', 'orange', '1', '2', '3', '5', '6', '7', '8', '9', '10', '11', '12', '13'].forEach(function (kk) {
        if (!S.DATA[kk]) return;
        detail.innerHTML = card(kk);
        fh = Math.max(fh, detail.getBoundingClientRect().height);
      });
      CARD_FIX = Math.round(fh) || 0;
      detail.style.minHeight = CARD_FIX ? CARD_FIX + 'px' : keepMin;
      pick(String(S.CUR), { stable: true });
    } catch (e) { CARD_FIX = 0; }
    C4.opened = true;
  }

  var reduce = W.matchMedia && W.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (reduce) applyAnimOff(true);
  else if (mode === 'owner') startAutoBall();

  if (mode === 'owner') {
    setTimeout(function () { if (S && S.mode === 'owner' && S.root === root) startAutoBall(); }, 250);
  }
  setTimeout(function () { if (S && S.root === root && root.isConnected) { try { buildMap(); } catch (e) { } } }, 60);
  setTimeout(function () { if (S && S.root === root && root.isConnected) { try { buildMap(); } catch (e) { } } }, 520);
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(function () { setTimeout(function () { if (S && S.root === root) { try { buildMap(); } catch (e) { } } }, 30); });
  }
  return S;
}

/* 창 크기 바뀜·불러오기 — 지금 붙어 있는 노선도 하나만 다시 잰다 */
W.addEventListener('resize', function () {
  if (!S || !S.root) return;
  clearTimeout(mtTimer);
  mtTimer = setTimeout(function () {
    if (!S || !S.root) return;
    buildMap();
    if (S.mode === 'owner') placeBallBubble();
  }, 120);
});
W.addEventListener('load', function () { if (S && S.root) { try { buildMap(); } catch (e) { } } });

/* ────────────────────────────────────────────────────────────────
   index.html(낙찰 후 3페이지) #bid= 이 부르는 이름 — 종전과 같은 세 가지
   ──────────────────────────────────────────────────────────────── */
W.__v16Subway = {
  html: function (c) {
    if (!c || !c.__bid3p) return '';
    return '<div class="v16-sec" id="v16-subway">' +
      '<div id="subway-root" class="sw-root sw-bid" data-shell="bid">' + shell('bid') + '</div>' +
    '</div>';
  },
  mount: function (c) {
    if (!c || !c.__bid3p) return false;
    var root = document.getElementById('subway-root');
    if (!root) return false;
    var cbr = null;
    try { cbr = (window.__cbOf && window.__cbOf(c)) || null; } catch (e) { cbr = null; }
    var data = {
      bidDate: c.bidDate || c.winDate,
      startDate: c.startDate,
      claimDate: c.endDate || c.claimDate || '',
      bidPrice: c.bid,
      firstPrice: c.appraisal,
      decisionTime: null,
      isPre: !(Number(c.bid || 0) > 0),
      paidDate: (cbr && cbr.paidDate) || c.paidDate || ''
    };
    /* 2027-01-01 2a — 13역 날짜는 물건기본 정보 원본(CASE_BASIC)의 d13 이 정본이다. 레코드가 없으면 종전 계산. */
    try { if (cbr && cbr.d13) data.dates13 = cbr.d13; } catch (e) { }
    mount({ mode: 'bid', root: root, data: data });
    return true;
  },
  next: function (k) { gotoStation(Number(k) + 1); }
};

/* owner-sample.html 이 부르는 이름 */
W.Subway = {
  mount: mount,
  shell: shell,
  calc: buildState,
  gotoStation: gotoStation,
  pick: pick,
  applyAnimOff: applyAnimOff
};

})();
