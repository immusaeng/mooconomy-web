/* ═══════════════════════════════════════════════════════════════
   Daily MOO:conomy — MOO:MARKETS 지표 터미널
   원천: 홈 Market Pulse / Market Snapshot과 동일 원천만 사용
     - data/home.json (publishDate, marketDateKr, marketDateUs, indicators[])
     - data/history/index.json + data/history/{YYYY-MM-DD}.json (indicators[])
   원칙:
     - 숫자 하드코딩, 데모 수치, 외부 API 호출 금지
     - 원천에 없는 지표는 '데이터 없음'으로 표기
     - 검증 보류(BLOCK) 상태 지표는 '검증 보류'만 표기하고 숫자를 노출하지 않음
   ═══════════════════════════════════════════════════════════════ */
(function () {
  'use strict';

  var TERMINAL_INDICATORS = [
    { id: 'kospi',  name: '코스피',   code: 'KS11',   market: '국내 증시',    decimals: 2, absUnit: '',   absPrefix: false, changeUnit: '%',  changeDecimals: 2 },
    { id: 'kosdaq', name: '코스닥',   code: 'KQ11',   market: '국내 증시',    decimals: 2, absUnit: '',   absPrefix: false, changeUnit: '%',  changeDecimals: 2 },
    { id: 'nasdaq', name: '나스닥',   code: 'IXIC',   market: '미국 증시',    decimals: 2, absUnit: '',   absPrefix: false, changeUnit: '%',  changeDecimals: 2 },
    { id: 'sp500',  name: 'S&P500',  code: 'SPX',    market: '미국 증시',    decimals: 2, absUnit: '',   absPrefix: false, changeUnit: '%',  changeDecimals: 2 },
    { id: 'usdkrw', name: '원/달러', code: 'USDKRW', market: '외환',         decimals: 1, absUnit: '원', absPrefix: false, changeUnit: '원', changeDecimals: 1 },
    { id: 'brent',  name: '브렌트',   code: 'BZ=F',   market: '원자재 · 유가', decimals: 2, absUnit: '$',  absPrefix: true,  changeUnit: '%',  changeDecimals: 2 }
  ];

  var BLOCK_STATUSES = {
    BLOCK: true,
    BLOCKED: true,
    HOLD: true,
    PENDING_VERIFICATION: true,
    VERIFICATION_HOLD: true,
    '검증 보류': true,
    '검증보류': true
  };

  var DEFAULT_TABLE_ROWS = 15;
  var state = {
    home: null,
    indexDates: null,
    historyCache: {},
    windowDays: 14,
    showAllRows: false
  };

  function $(id) { return document.getElementById(id); }

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  async function fetchJSON(url) {
    try {
      var res = await fetch(url + (url.indexOf('?') >= 0 ? '&' : '?') + 'v=' + Date.now(), { cache: 'no-cache' });
      if (!res.ok) return null;
      return await res.json();
    } catch (e) {
      return null;
    }
  }

  var KST_FMT = new Intl.DateTimeFormat('en-US', {
    timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit'
  });
  function kstParts(input) {
    if (input == null || input === '') return null;
    var d = input instanceof Date ? input
      : (typeof input === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(input))
        ? new Date(input + 'T00:00:00+09:00')
        : new Date(input);
    if (isNaN(d)) return null;
    var map = {};
    KST_FMT.formatToParts(d).forEach(function (pt) { map[pt.type] = pt.value; });
    return {
      y: parseInt(map.year, 10), m: parseInt(map.month, 10), d: parseInt(map.day, 10),
      ymd: map.year + '-' + map.month + '-' + map.day,
      md: map.month + '.' + map.day
    };
  }

  function dateToYMD(d) {
    var p = kstParts(d);
    return p ? p.ymd : '';
  }

  function ymdMinus(dateStr, days) {
    var p = kstParts(dateStr);
    if (!p) return dateStr;
    return new Date(Date.UTC(p.y, p.m - 1, p.d - days)).toISOString().slice(0, 10);
  }

  function fmtMD(dateStr) {
    if (!dateStr) return '—';
    var p = kstParts(dateStr);
    return p ? p.md : dateStr;
  }

  function fmtValue(value, meta) {
    if (typeof value !== 'number' || !isFinite(value)) return '데이터 없음';
    var decimals = meta.decimals != null ? meta.decimals : 2;
    var text = value.toLocaleString('en-US', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals
    });
    var unit = meta.absUnit || '';
    if (unit) text = meta.absPrefix ? unit + text : text + unit;
    return text;
  }

  function fmtAbsoluteDelta(delta, meta) {
    var decimals = meta.decimals != null ? meta.decimals : 2;
    var absText = Math.abs(delta).toLocaleString('en-US', {
      minimumFractionDigits: decimals,
      maximumFractionDigits: decimals
    });
    var unit = meta.absUnit || '';
    if (unit) absText = meta.absPrefix ? unit + absText : absText + unit;
    return absText;
  }

  /* ─── 상태 판별: BLOCK(검증 보류) 최우선, 수치 비노출 보장 ─── */
  function classifyRecord(item) {
    if (!item || typeof item !== 'object') return 'missing';
    if (item.blocked === true || item.isBlocked === true) return 'block';
    var statusUpper = String(item.status || '').trim().toUpperCase();
    var verUpper = String(item.verificationStatus || item.gateStatus || '').trim().toUpperCase();
    if (BLOCK_STATUSES[statusUpper] || BLOCK_STATUSES[verUpper] || BLOCK_STATUSES[String(item.status || '').trim()]) {
      return 'block';
    }
    if (statusUpper === 'MISSING' || statusUpper === 'UNAVAILABLE') return 'missing';
    if (typeof item.value !== 'number' || !isFinite(item.value)) return 'missing';
    if (statusUpper === 'STALE') return 'stale';
    return 'ok';
  }

  /* ─── 이력 인덱스 및 날짜별 스냅샷 로더 ─── */
  async function loadHistoryIndex() {
    if (state.indexDates !== null) return state.indexDates;
    var idx = await fetchJSON('data/history/index.json');
    if (idx && Array.isArray(idx.dates)) {
      state.indexDates = idx.dates.slice().sort();
    } else {
      state.indexDates = [];
    }
    return state.indexDates;
  }

  async function fetchHistoryDate(dateStr) {
    if (Object.prototype.hasOwnProperty.call(state.historyCache, dateStr)) {
      return state.historyCache[dateStr];
    }
    var data = await fetchJSON('data/history/' + dateStr + '.json');
    state.historyCache[dateStr] = data || null;
    return state.historyCache[dateStr];
  }

  async function findNearestOnOrBefore(dateStr, maxLookback) {
    var dates = await loadHistoryIndex();
    var dateSet = null;
    if (dates.length) {
      dateSet = {};
      dates.forEach(function (d) { dateSet[d] = true; });
    }
    for (var i = 0; i <= maxLookback; i++) {
      var ds = ymdMinus(dateStr, i);
      if (dateSet && !dateSet[ds]) continue;
      var data = await fetchHistoryDate(ds);
      if (data) return { date: ds, data: data };
    }
    return null;
  }

  async function loadHistoryWindow(publishDate, windowDays) {
    var dates = await loadHistoryIndex();
    if (!publishDate) {
      if (!dates.length) return { startDate: null, endDate: null, rows: [] };
      publishDate = dates[dates.length - 1];
    }

    var endObs = await findNearestOnOrBefore(publishDate, 7);
    var endTarget = endObs ? endObs.date : publishDate;
    var startTarget = ymdMinus(publishDate, windowDays);
    var startObs = await findNearestOnOrBefore(startTarget, 7);
    var fromDate = startObs ? startObs.date : startTarget;

    var candidates = [];
    if (dates.length) {
      candidates = dates.filter(function (d) { return d >= fromDate && d <= endTarget; });
    } else {
      var p0 = kstParts(fromDate), p1 = kstParts(endTarget);
      if (p0 && p1) {
        var cur = Date.UTC(p0.y, p0.m - 1, p0.d), end = Date.UTC(p1.y, p1.m - 1, p1.d);
        for (var t = cur; t <= end; t += 86400000) candidates.push(new Date(t).toISOString().slice(0, 10));
      }
    }

    var loaded = await Promise.all(candidates.map(function (ds) {
      return fetchHistoryDate(ds).then(function (data) {
        return data ? { date: ds, data: data } : null;
      });
    }));

    var rows = loaded.filter(Boolean).sort(function (a, b) {
      return a.date < b.date ? -1 : a.date > b.date ? 1 : 0;
    });

    return {
      startTarget: startTarget,
      endTarget: publishDate,
      startDate: rows.length ? rows[0].date : null,
      endDate: rows.length ? rows[rows.length - 1].date : null,
      rows: rows
    };
  }

  /* ─── 순수 SVG 차트 생성 ─── */
  function buildSvgChart(pointsData, dir) {
    if (!pointsData || pointsData.length < 2) return '';
    var values = pointsData.map(function (p) { return p.value; });
    var min = Math.min.apply(null, values);
    var max = Math.max.apply(null, values);
    var span = max - min || 1;
    var W = 280, H = 64, padX = 4, padY = 6;
    var innerW = W - padX * 2;
    var innerH = H - padY * 2;
    var n = pointsData.length;

    var coords = pointsData.map(function (p, i) {
      var x = padX + (i / (n - 1)) * innerW;
      var y = padY + innerH - ((p.value - min) / span) * innerH;
      return { x: x, y: y };
    });

    var linePts = coords.map(function (c) { return c.x.toFixed(1) + ',' + c.y.toFixed(1); }).join(' ');
    var areaPts = linePts + ' ' + coords[coords.length - 1].x.toFixed(1) + ',' + (H - 2) + ' ' + coords[0].x.toFixed(1) + ',' + (H - 2);
    var strokeColor = dir === 'up' ? 'var(--red)' : dir === 'dn' ? 'var(--blue)' : 'var(--ink)';
    var first = coords[0], last = coords[coords.length - 1];

    return '<svg class="tc-chart" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" aria-hidden="true">' +
      '<line x1="0" y1="' + (H - 2) + '" x2="' + W + '" y2="' + (H - 2) + '" stroke="var(--divider)" stroke-width="1"/>' +
      '<polygon points="' + areaPts + '" fill="var(--gold-tint)" opacity="0.4"/>' +
      '<polyline points="' + linePts + '" fill="none" stroke="' + strokeColor + '" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>' +
      '<circle cx="' + first.x.toFixed(1) + '" cy="' + first.y.toFixed(1) + '" r="2.3" fill="var(--meta)"/>' +
      '<circle cx="' + last.x.toFixed(1) + '" cy="' + last.y.toFixed(1) + '" r="3" fill="' + strokeColor + '" stroke="var(--sheet-bg)" stroke-width="1.2"/>' +
    '</svg>';
  }

  /* ─── 일간 등락 포맷 ─── */
  function formatDailyChange(ind, meta) {
    if (!ind || typeof ind.change !== 'number' || !isFinite(ind.change)) {
      return { dir: 'flat', text: '보합' };
    }
    var dir = ind.direction === 'up' ? 'up' : ind.direction === 'down' ? 'dn' : (ind.change > 0 ? 'up' : ind.change < 0 ? 'dn' : 'flat');
    var arrow = dir === 'up' ? '▲' : dir === 'dn' ? '▼' : '·';
    var unit = ind.changeUnit != null ? ind.changeUnit : (meta.changeUnit || '%');
    var dec = (unit === '원' || unit === '%p') ? 1 : 2;
    var sign = dir === 'up' ? '+' : dir === 'dn' ? '−' : '';
    return {
      dir: dir,
      text: arrow + ' ' + sign + Math.abs(ind.change).toFixed(dec) + unit
    };
  }

  /* ─── 메타 헤더 & 기준일·출처 렌더 ─── */
  function renderHeaderMeta(home, winResult) {
    var phMeta = $('phMeta');
    var rangeDatesEl = $('termRangeDates');
    var footSourcesEl = $('termSourceList');

    var homeMap = {};
    ((home && home.indicators) || []).forEach(function (item) {
      if (item && item.id) homeMap[item.id] = item;
    });

    var sources = [];
    var seenSrc = {};
    TERMINAL_INDICATORS.forEach(function (meta) {
      var item = homeMap[meta.id];
      if (item && item.source && classifyRecord(item) !== 'block' && !seenSrc[item.source]) {
        seenSrc[item.source] = true;
        sources.push(item.source);
      }
    });
    var sourceText = sources.length ? sources.join(' · ') : '데이터 원천 확인 중';

    if (phMeta) {
      var pub = (home && home.publishDate) ? home.publishDate : (winResult.endDate || '—');
      var marketKr = (home && home.marketDateKr) ? home.marketDateKr : '—';
      var marketUs = (home && home.marketDateUs) ? home.marketDateUs : '—';
      var dateLabel = marketKr === marketUs ? marketKr : ('KR ' + marketKr + ' / US ' + marketUs);
      phMeta.innerHTML =
        '<span>발행 기준일 <b>' + esc(pub) + '</b></span>' +
        '<span class="ph-meta-sep"></span>' +
        '<span>시장 마감일 <b>' + esc(dateLabel) + '</b></span>' +
        '<span class="ph-meta-sep"></span>' +
        '<span>출처 <b>' + esc(sourceText) + '</b></span>';
    }

    if (rangeDatesEl) {
      if (winResult.rows.length) {
        rangeDatesEl.textContent = '표시 기간 ' + winResult.startDate + ' → ' + winResult.endDate +
          ' · 실데이터 ' + winResult.rows.length + '거래일 관측';
      } else {
        rangeDatesEl.textContent = '이력 데이터를 불러오지 못했습니다.';
      }
    }

    if (footSourcesEl) {
      footSourcesEl.textContent = sourceText + ' (원천 파일: data/home.json · data/history/*.json indicators)';
    }
  }

  /* ─── 6개 지표 카드 렌더 ─── */
  function renderCards(home, winResult) {
    var grid = $('termGrid');
    if (!grid) return;

    var homeMap = {};
    ((home && home.indicators) || []).forEach(function (item) {
      if (item && item.id) homeMap[item.id] = item;
    });

    var cardsHtml = TERMINAL_INDICATORS.map(function (meta) {
      var homeInd = homeMap[meta.id] || null;
      var homeStatus = classifyRecord(homeInd);

      // 이력 내 해당 지표 추출 (BLOCK 우선 검사)
      var hasBlockedInSeries = false;
      var rawSeries = [];
      winResult.rows.forEach(function (r) {
        var ind = ((r.data && r.data.indicators) || []).find(function (x) { return x && x.id === meta.id; });
        if (!ind) return;
        var st = classifyRecord(ind);
        if (st === 'block') {
          hasBlockedInSeries = true;
          return;
        }
        if (st === 'ok' || st === 'stale') {
          rawSeries.push({ date: r.date, value: ind.value, status: st, change: ind.change, direction: ind.direction });
        }
      });

      // 최신 history 항목 상태 확인
      var latestHist = rawSeries.length ? rawSeries[rawSeries.length - 1] : null;
      var isBlocked = (homeStatus === 'block') || hasBlockedInSeries;

      // 1) 검증 보류(BLOCK): 숫자 절대 비노출
      if (isBlocked) {
        return '<article class="tcard is-block" data-id="' + esc(meta.id) + '" data-state="block">' +
          '<header class="tc-head">' +
            '<div class="tc-title-wrap">' +
              '<span class="tc-cat">' + esc(meta.market) + '</span>' +
              '<div class="tc-name-row"><h2 class="tc-name">' + esc(meta.name) + '</h2><span class="tc-code">' + esc(meta.code) + '</span></div>' +
            '</div>' +
            '<span class="tc-badge is-block">검증 보류</span>' +
          '</header>' +
          '<div class="tc-status-box">' +
            '<div class="tc-status-title">검증 보류</div>' +
            '<p class="tc-status-desc">데이터 검증이 보류된 지표로 수치를 노출하지 않습니다.</p>' +
          '</div>' +
          '<footer class="tc-foot">' +
            '<span>검증 게이트 대기</span>' +
            '<span class="tc-source">' + esc((homeInd && homeInd.source) || '원천 검증 중') + '</span>' +
          '</footer>' +
        '</article>';
      }

      // 2) 데이터 없음: 원천(home.json / history indicators)에 없는 경우
      var hasSnapshotVal = homeStatus === 'ok' || homeStatus === 'stale';
      if (!hasSnapshotVal && !latestHist) {
        return '<article class="tcard is-missing" data-id="' + esc(meta.id) + '" data-state="missing">' +
          '<header class="tc-head">' +
            '<div class="tc-title-wrap">' +
              '<span class="tc-cat">' + esc(meta.market) + '</span>' +
              '<div class="tc-name-row"><h2 class="tc-name">' + esc(meta.name) + '</h2><span class="tc-code">' + esc(meta.code) + '</span></div>' +
            '</div>' +
            '<span class="tc-badge is-missing">데이터 없음</span>' +
          '</header>' +
          '<div class="tc-status-box">' +
            '<div class="tc-status-title">데이터 없음</div>' +
            '<p class="tc-status-desc">Market Pulse 원천(home.json · history indicators)에 수록되지 않은 지표입니다.</p>' +
          '</div>' +
          '<footer class="tc-foot">' +
            '<span>임의 값 미생성</span>' +
            '<span class="tc-source">원천 미수록</span>' +
          '</footer>' +
        '</article>';
      }

      // 3) 정상 / 스냅샷 데이터 표시
      var displayVal = hasSnapshotVal
        ? (homeInd.displayValue || fmtValue(homeInd.value, meta))
        : fmtValue(latestHist.value, meta);
      var asOfDate = (homeInd && homeInd.asOf) || (latestHist && latestHist.date) || '—';
      var sourceName = (homeInd && homeInd.source) || 'data/history';
      var daily = hasSnapshotVal
        ? formatDailyChange(homeInd, meta)
        : formatDailyChange({ change: latestHist.change, direction: latestHist.direction, changeUnit: '%' }, meta);

      var badgeCls = homeStatus === 'stale' ? 'flat' : daily.dir;
      var badgeTxt = homeStatus === 'stale' ? '미갱신' : daily.text;

      // 기간 비교 계산 (홈 Market Pulse와 동일 계산식)
      var periodHtml = '';
      var chartHtml = '';
      var footLeft = '단일 스냅샷';

      if (rawSeries.length >= 2) {
        var startObs = rawSeries[0];
        var endObs = rawSeries[rawSeries.length - 1];
        var absDelta = endObs.value - startObs.value;
        var pctChange = startObs.value !== 0 ? ((endObs.value / startObs.value) - 1) * 100 : 0;
        var pDir = absDelta > 0 ? 'up' : absDelta < 0 ? 'dn' : 'flat';
        var pArrow = pDir === 'up' ? '▲' : pDir === 'dn' ? '▼' : '·';
        var pChgText = pArrow + ' ' + fmtAbsoluteDelta(absDelta, meta) + ' (' + (pctChange < 0 ? '−' : '+') + Math.abs(pctChange).toFixed(2) + '%)';

        var vals = rawSeries.map(function (s) { return s.value; });
        var minV = Math.min.apply(null, vals);
        var maxV = Math.max.apply(null, vals);
        footLeft = rawSeries.length + '일 저 ' + fmtValue(minV, meta) + ' · 고 ' + fmtValue(maxV, meta);

        periodHtml = '<div class="tc-period">' +
          '<span class="tc-period-flow">' + esc(fmtMD(startObs.date)) + ' ' + esc(fmtValue(startObs.value, meta)) + ' → <b>' + esc(fmtValue(endObs.value, meta)) + '</b></span>' +
          '<span class="tc-period-chg ' + pDir + '">' + esc(pChgText) + '</span>' +
        '</div>';

        chartHtml = '<div class="tc-chart-wrap">' + buildSvgChart(rawSeries, pDir) + '</div>';
      } else {
        periodHtml = '<div class="tc-period"><span class="tc-period-flow">기간 이력 부족 (최근 스냅샷만 표시)</span></div>';
      }

      return '<article class="tcard" data-id="' + esc(meta.id) + '" data-state="' + esc(homeStatus) + '">' +
        '<header class="tc-head">' +
          '<div class="tc-title-wrap">' +
            '<span class="tc-cat">' + esc(meta.market) + '</span>' +
            '<div class="tc-name-row"><h2 class="tc-name">' + esc(meta.name) + '</h2><span class="tc-code">' + esc(meta.code) + '</span></div>' +
          '</div>' +
          '<span class="tc-badge ' + badgeCls + '">' + esc(badgeTxt) + '</span>' +
        '</header>' +
        '<div class="tc-snapshot">' +
          '<div class="tc-val">' + esc(displayVal) + '</div>' +
          '<div class="tc-daily-meta"><strong>' + esc(asOfDate) + '</strong><span>장 마감 기준</span></div>' +
        '</div>' +
        periodHtml +
        chartHtml +
        '<footer class="tc-foot">' +
          '<span>' + esc(footLeft) + '</span>' +
          '<span class="tc-source">' + esc(sourceName) + '</span>' +
        '</footer>' +
      '</article>';
    });

    grid.innerHTML = cardsHtml.join('');
  }

  /* ─── 최근 추이 표 렌더 ─── */
  function renderHistoryTable(winResult) {
    var wrap = $('termTableSection');
    var tbody = $('termTableBody');
    var sub = $('termTableSub');
    var moreBtn = $('termTableMore');
    if (!wrap || !tbody) return;

    var rowsDesc = winResult.rows.slice().reverse();
    if (!rowsDesc.length) {
      wrap.hidden = true;
      return;
    }
    wrap.hidden = false;

    var limit = state.showAllRows ? rowsDesc.length : Math.min(DEFAULT_TABLE_ROWS, rowsDesc.length);
    var visibleRows = rowsDesc.slice(0, limit);

    if (sub) {
      sub.textContent = '총 ' + rowsDesc.length + '거래일 중 최근 ' + visibleRows.length + '거래일 표시 · 최신순';
    }

    tbody.innerHTML = visibleRows.map(function (r) {
      var indMap = {};
      ((r.data && r.data.indicators) || []).forEach(function (x) {
        if (x && x.id) indMap[x.id] = x;
      });

      var cells = TERMINAL_INDICATORS.map(function (meta) {
        var ind = indMap[meta.id] || null;
        var st = classifyRecord(ind);
        if (st === 'block') {
          return '<td><span class="tt-status is-block">검증 보류</span></td>';
        }
        if (st === 'missing') {
          return '<td><span class="tt-status is-missing">데이터 없음</span></td>';
        }
        if (st === 'stale') {
          return '<td><span class="tt-val">' + esc(fmtValue(ind.value, meta)) + '</span><span class="tt-chg flat">미갱신</span></td>';
        }
        var chg = formatDailyChange(ind, meta);
        return '<td><span class="tt-val">' + esc(fmtValue(ind.value, meta)) + '</span><span class="tt-chg ' + chg.dir + '">' + esc(chg.text) + '</span></td>';
      }).join('');

      return '<tr><td class="tt-date">' + esc(r.date) + '</td>' + cells + '</tr>';
    }).join('');

    if (moreBtn) {
      if (rowsDesc.length > DEFAULT_TABLE_ROWS) {
        moreBtn.hidden = false;
        moreBtn.textContent = state.showAllRows
          ? '최근 ' + DEFAULT_TABLE_ROWS + '일만 보기'
          : '기간 전체 ' + rowsDesc.length + '거래일 모두 보기';
      } else {
        moreBtn.hidden = true;
      }
    }
  }

  /* ─── 창 전환 & 초기화 ─── */
  async function refreshWindow(windowDays) {
    state.windowDays = windowDays;
    state.showAllRows = false;

    var btns = document.querySelectorAll('.term-win-btn');
    Array.prototype.forEach.call(btns, function (btn) {
      var active = Number(btn.getAttribute('data-days')) === windowDays;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    var publishDate = state.home && state.home.publishDate;
    var winResult = await loadHistoryWindow(publishDate, windowDays);
    renderHeaderMeta(state.home, winResult);
    renderCards(state.home, winResult);
    renderHistoryTable(winResult);
  }

  async function init() {
    var homeP = fetchJSON('data/home.json');
    var idxP = loadHistoryIndex();
    state.home = await homeP;
    await idxP;

    if (!state.home && (!state.indexDates || !state.indexDates.length)) {
      var emptyEl = $('termEmpty');
      if (emptyEl) {
        emptyEl.hidden = false;
        emptyEl.textContent = '시장 원천 데이터(data/home.json · data/history)를 불러오지 못했습니다.';
      }
      return;
    }

    var btns = document.querySelectorAll('.term-win-btn');
    Array.prototype.forEach.call(btns, function (btn) {
      btn.addEventListener('click', function () {
        var days = Number(btn.getAttribute('data-days')) || 14;
        if (days !== state.windowDays) refreshWindow(days);
      });
    });

    var moreBtn = $('termTableMore');
    if (moreBtn) {
      moreBtn.addEventListener('click', function () {
        state.showAllRows = !state.showAllRows;
        loadHistoryWindow(state.home && state.home.publishDate, state.windowDays).then(renderHistoryTable);
      });
    }

    await refreshWindow(14);
  }

  init();
})();
