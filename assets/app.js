/* ─────────────────────────────────────────────
   RCJ 루체파파 주문현황판 v2 — app.js
   · 숫자는 PIN 으로 잠근 data.enc.json(로컬 백업)과
     내 서버(네이버 실시간) 두 곳에서 옵니다.
   · 서버가 없거나 꺼져 있어도 로컬 데이터로 화면이 유지됩니다.
   · 이 파일에는 매출·원가·재고 수치가 들어 있지 않습니다.
   ───────────────────────────────────────────── */
(() => {
  'use strict';

  const DATA_URL = 'data.enc.json';
  const LS_TASKS = 'rcj.tasks.v1';
  const LS_API = 'rcj.api.v2';
  const LS_MANUAL = 'rcj.manual.v1';
  const AUTO_LOCK_MS = 5 * 60 * 1000;
  const DEFAULT_API = 'https://129-203-181-176.sslip.io';

  const $ = (sel) => document.querySelector(sel);
  const won = (n) => Number(n || 0).toLocaleString('ko-KR') + '원';
  const minusWon = (n) => (Number(n || 0) ? '-' + won(n) : won(0));
  const num = (n) => Number(n || 0).toLocaleString('ko-KR');
  const digits = (v) => String(v || '').replace(/[^\d]/g, '');
  const KST = 'Asia/Seoul';

  const state = {
    pin: '',
    busy: false,
    data: null,
    tab: 'today',
    group: '전체',
    hiddenAt: 0,
    month: null,
    live: { byMonth: {}, loading: {}, error: null, at: null, stockError: null }
  };

  /* ── 유틸 ─────────────────────────────── */
  function asDate(value) {
    if (value instanceof Date) return value;
    if (value === null || value === undefined || value === '') return null;
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function todayKey(value = new Date()) {
    const d = asDate(value) || new Date();
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: KST, year: 'numeric', month: '2-digit', day: '2-digit'
    }).format(d);
  }

  function monthKey(d = new Date()) {
    return todayKey(d).slice(0, 7);
  }

  function koreanDate(d = new Date()) {
    return new Intl.DateTimeFormat('ko-KR', {
      timeZone: KST, month: 'long', day: 'numeric', weekday: 'short'
    }).format(d);
  }

  function hhmm(iso) {
    const d = asDate(iso);
    if (!d) return '';
    return new Intl.DateTimeFormat('ko-KR', {
      timeZone: KST, hour: '2-digit', minute: '2-digit', hour12: false
    }).format(d);
  }

  function stampText(value) {
    const d = asDate(value);
    if (!d) return '—';
    const same = todayKey(d) === todayKey();
    return (same ? '' : new Intl.DateTimeFormat('ko-KR', { timeZone: KST, month: 'numeric', day: 'numeric' }).format(d) + ' ') + hhmm(d);
  }

  function dayDiff(iso) {
    if (!iso) return null;
    const target = todayKey(new Date(iso));
    const now = todayKey();
    const t = Date.parse(target + 'T00:00:00+09:00');
    const n = Date.parse(now + 'T00:00:00+09:00');
    return Math.round((t - n) / 86400000);
  }

  function dday(iso) {
    const d = dayDiff(iso);
    if (d === null) return '';
    if (d === 0) return 'D-DAY';
    if (d > 0) return 'D-' + d;
    return 'D+' + Math.abs(d);
  }

  let toastTimer = 0;
  function toast(msg) {
    const el = $('#toast');
    el.textContent = msg;
    el.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('is-on'), 2200);
  }

  function readLS(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
  }
  function writeLS(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* 저장 불가 시 무시 */ }
  }

  /* ── 서버 설정 ─────────────────────────── */
  function apiSettings() {
    const saved = readLS(LS_API, {});
    return {
      base: String(saved.base || DEFAULT_API).replace(/\/+$/, ''),
      pin: String(saved.pin || '')
    };
  }

  function apiPin() {
    return apiSettings().pin || state.pin;
  }

  async function apiFetch(path, { method = 'GET', body = null, timeout = 90000 } = {}) {
    const { base } = apiSettings();
    if (!base) throw new Error('서버 주소가 설정되지 않았어요');
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeout);
    try {
      const res = await fetch(base + path, {
        method,
        headers: {
          'X-Dashboard-Pin': apiPin(),
          ...(body ? { 'Content-Type': 'application/json' } : {})
        },
        body: body ? JSON.stringify(body) : undefined,
        signal: ctrl.signal,
        cache: 'no-store'
      });
      let payload = null;
      try { payload = await res.json(); } catch { /* 본문 없음 */ }
      return { status: res.status, ok: res.ok, payload };
    } finally {
      clearTimeout(timer);
    }
  }

  function describeApiError(err) {
    if (err && err.name === 'AbortError') return '서버 응답이 너무 늦어요 (30초 넘음)';
    if (err && /Failed to fetch|NetworkError|Load failed/i.test(String(err.message))) {
      return '서버에 닿지 않았어요 · 주소·인증서 확인 (https)';
    }
    return (err && err.message) || '알 수 없는 오류';
  }

  /* ── 잠금 화면 ─────────────────────────── */
  function paintDots() {
    document.querySelectorAll('.pindot').forEach((dot, i) => {
      dot.classList.toggle('is-on', i < state.pin.length);
    });
  }

  function setLockMessage(msg, isHint = false) {
    const el = $('#pinError');
    el.textContent = msg || '';
    el.classList.toggle('is-hint', isHint);
  }

  function shake() {
    const lock = $('#lock');
    lock.classList.remove('is-shaking');
    void lock.offsetWidth;
    lock.classList.add('is-shaking');
  }

  function addDigit(d) {
    if (state.busy || state.pin.length >= 4) return;
    state.pin += d;
    paintDots();
    setLockMessage('');
    if (state.pin.length === 4) unlock();
  }

  function deleteDigit() {
    if (state.busy) return;
    state.pin = state.pin.slice(0, -1);
    paintDots();
    setLockMessage('');
  }

  function b64bytes(s) {
    const bin = atob(s);
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  }

  async function decryptData(pin) {
    const res = await fetch(DATA_URL, { cache: 'no-store' });
    if (!res.ok) throw new Error('데이터 파일을 불러오지 못했어요 (' + res.status + ')');
    const env = await res.json();

    const enc = new TextEncoder();
    const baseKey = await crypto.subtle.importKey('raw', enc.encode(pin), 'PBKDF2', false, ['deriveKey']);
    const key = await crypto.subtle.deriveKey(
      { name: 'PBKDF2', salt: b64bytes(env.kdf.salt), iterations: env.kdf.iterations, hash: env.kdf.hash },
      baseKey,
      { name: 'AES-GCM', length: 256 },
      false,
      ['decrypt']
    );
    const plain = await crypto.subtle.decrypt(
      { name: 'AES-GCM', iv: b64bytes(env.iv), additionalData: env.aad ? enc.encode(env.aad) : new Uint8Array() },
      key,
      b64bytes(env.ct)
    );
    return JSON.parse(new TextDecoder().decode(plain));
  }

  async function unlock() {
    if (state.busy) return;
    state.busy = true;
    $('#lockSub').textContent = '잠금을 푸는 중…';
    try {
      const data = await decryptData(state.pin);
      state.data = data;
      state.month = monthKey();
      buildMonthOptions();
      renderAll();
      openApp();
      setLockMessage('');
      $('#lockSub').textContent = 'PIN 4자리를 입력해 주세요';
      loadSummary(monthKey(), { silent: true });
    } catch (err) {
      const wrong = err && (err.name === 'OperationError' || err.name === 'DataError');
      state.pin = '';
      paintDots();
      shake();
      if (navigator.vibrate) navigator.vibrate(60);
      setLockMessage(wrong ? 'PIN이 맞지 않아요. 다시 입력해 주세요.' : (err.message || '잠금을 풀지 못했어요.'));
      $('#lockSub').textContent = 'PIN 4자리를 입력해 주세요';
    } finally {
      state.busy = false;
    }
  }

  function openApp() {
    $('#lock').hidden = true;
    $('#app').hidden = false;
    document.body.style.background = '';
    window.scrollTo(0, 0);
  }

  function lockApp() {
    state.pin = '';
    state.data = null;
    state.live = { byMonth: {}, loading: {}, error: null, at: null, stockError: null };
    paintDots();
    setLockMessage('');
    $('#app').hidden = true;
    $('#lock').hidden = false;
    window.scrollTo(0, 0);
  }

  /* ── 로컬(암호화 백업) 렌더 ─────────────── */
  function renderAll() {
    const d = state.data;
    if (!d) return;
    $('#brandName').textContent = d.meta.brand;
    $('#brandSub').textContent = d.meta.tagline || '네이버 스마트스토어 현황판';
    const foot = $('#appFoot');
    if (foot) foot.textContent = '마지막 백업 ' + d.meta.updatedAt + ' · 서버가 연결되면 이 화면은 실시간 값으로 바뀝니다.';

    renderTasks(d);
    renderDeadlines(d);
    renderStockLocal(d);
    renderProducts(d);
    renderTodayFromLocal(d);
    renderCalcFromLocal(d);
  }

  function renderTodayFromLocal(d) {
    const h = d.hero || {};
    $('#heroCount').textContent = (h.pendingCount ?? '—') + '건';
    $('#heroAmount').textContent = h.headlineAmount || won(h.pendingAmount);
    $('#heroSub').textContent = h.sub || '서버 연결 전 마지막 실측값';
    const box = $('#todayStats');
    box.textContent = '';
    const stock = d.stock?.urgent?.items || [];
    const urgent = stock.filter((i) => Number(i.qty) === 0 || i.state === '품절').length;
    [
      ['오늘 신규', '—'],
      ['미출고', (h.pendingCount ?? '—') + '건'],
      ['배송중', '—'],
      ['품절', urgent + '건']
    ].forEach(([label, value]) => box.appendChild(statCell(label, value)));
    const alert = $('#oosAlert');
    if (urgent > 0) {
      const names = stock.filter((i) => Number(i.qty) === 0 || i.state === '품절').map((i) => i.name);
      alert.hidden = false;
      $('#oosTitle').textContent = '품절 ' + urgent + '개 — 채워야 해요';
      $('#oosSub').textContent = names.slice(0, 4).join(' · ');
    } else {
      alert.hidden = true;
    }
    $('#recentNote').textContent = '서버 연결 전';
    const list = $('#recentList');
    list.textContent = '';
    const empty = document.createElement('li');
    empty.className = 'orders__empty';
    empty.textContent = '실시간 새로고침을 누르면 최근 주문이 나와요.';
    list.appendChild(empty);
  }

  /* ── 실시간(서버) 렌더 ─────────────────── */
  function liveFor(month) {
    return state.live.byMonth[month] || null;
  }

  function currentLive() {
    return liveFor(monthKey());
  }

  async function loadSummary(month, { silent = false, force = false } = {}) {
    if (!month || state.live.loading[month]) return;
    state.live.loading[month] = true;
    setLiveState('loading', month);
    try {
      const q = '/api/summary?month=' + encodeURIComponent(month) + (force ? '&force=1' : '');
      const res = await apiFetch(q);
      if (res.status === 401) throw new Error('PIN_MISMATCH');
      if (res.status === 503) throw new Error((res.payload?.error?.message) || '서버에 네이버 키가 없어요');
      if (!res.ok || !res.payload) throw new Error('서버 오류 (HTTP ' + res.status + ')');
      state.live.byMonth[month] = res.payload;
      state.live.at = new Date();
      state.live.error = null;
      setLiveState('ok', month);
      renderLive();
      if (!silent && month === state.month) toast('실시간 데이터를 받았어요');
    } catch (err) {
      const msg = err.message === 'PIN_MISMATCH'
        ? '서버 PIN이 잠금 PIN과 달라요 · 설정에서 확인'
        : describeApiError(err);
      state.live.error = { month, message: msg };
      setLiveState('error', month, msg);
      if (month === monthKey()) renderTodayFromLocal(state.data);
      if (month === state.month) renderCalcOffline();
      if (!silent) toast('실시간 연결 실패: ' + msg);
    } finally {
      state.live.loading[month] = false;
    }
  }

  function setLiveState(kind, month, message) {
    const dot = $('#liveDot');
    const text = $('#liveText');
    dot.className = 'livebar__dot' + (kind === 'ok' ? ' is-ok' : kind === 'error' ? ' is-error' : ' is-loading');
    if (kind === 'loading') {
      text.textContent = (month === monthKey() ? '네이버에서 불러오는 중…' : month + ' 불러오는 중…');
    } else if (kind === 'ok') {
      const live = liveFor(month);
      text.textContent = live?.naver?.connected
        ? '네이버 실시간 연결됨'
        : (live?.naver?.error ? '네이버 오류 · 백업 데이터 표시' : '연결됨');
    } else {
      text.textContent = '서버 연결 안 됨 · 백업 데이터';
      text.title = message || '';
    }
    $('#refreshBtn').classList.toggle('is-busy', kind === 'loading');
    $('#liveStamp').textContent = '마지막 업데이트 ' + (state.live.at ? stampText(state.live.at) : '—');
  }

  function renderLive() {
    renderTodayLive();
    renderCalc();
    renderStockLive();
  }

  function renderTodayLive() {
    const live = currentLive();
    if (!live || !live.naver) return;
    const nav = live.naver;
    const today = nav.today;
    const month = nav.month;

    if (today) {
      $('#heroCount').textContent = today.unshipped + '건';
      $('#heroAmount').textContent = won(today.pendingAmount);
      $('#heroSub').textContent = '오늘 신규 ' + today.newOrders + '건 · 배송중 ' + today.shipping + '건' +
        (today.canceled ? ' · 취소 ' + today.canceled + '건' : '');
    }

    const box = $('#todayStats');
    box.textContent = '';
    const cells = today
      ? [
          ['오늘 신규', today.newOrders + '건', today.newRevenue ? won(today.newRevenue) : ''],
          ['미출고', today.unshipped + '건', '발송 대기'],
          ['배송중', today.shipping + '건', ''],
          ['취소·반품', today.canceled + '건', '']
        ]
      : [
          ['이번 달 주문', (month?.orderCount ?? 0) + '건', ''],
          ['이번 달 매출', won(month?.revenue || 0), ''],
          ['품절', (nav.stock?.outOfStock?.length || 0) + '건', ''],
          ['최근 갱신', hhmm(live.generatedAt) || '—', '']
        ];
    cells.forEach(([label, value, sub]) => box.appendChild(statCell(label, value, sub)));

    // 품절 알림
    const oos = nav.stock?.outOfStock || [];
    const alert = $('#oosAlert');
    if (oos.length) {
      alert.hidden = false;
      $('#oosTitle').textContent = '품절 ' + oos.length + '개 — 채워야 해요';
      $('#oosSub').textContent = oos.slice(0, 4).map((p) => p.productName).join(' · ');
    } else if (nav.stock) {
      alert.hidden = true;
    }

    // 최근 주문
    const list = $('#recentList');
    list.textContent = '';
    const recent = nav.recentOrders || [];
    $('#recentNote').textContent = nav.cache?.fetchedAt ? hhmm(nav.cache.fetchedAt) + ' 기준' : '';
    if (!recent.length) {
      const li = document.createElement('li');
      li.className = 'orders__empty';
      li.textContent = nav.connected ? '이번 달 주문이 아직 없어요.' : '주문 데이터를 못 받았어요.';
      list.appendChild(li);
    }
    recent.slice(0, 6).forEach((o) => {
      const li = document.createElement('li');
      const canceled = ['CANCELED', 'RETURNED', 'EXCHANGED'].includes(o.status);
      li.className = 'order' + (canceled ? ' order--cancel' : '');
      const body = document.createElement('div');
      body.className = 'order__body';
      const name = document.createElement('p');
      name.className = 'order__name';
      name.textContent = o.productName + (Number(o.quantity) > 1 ? ' × ' + o.quantity : '');
      const meta = document.createElement('p');
      meta.className = 'order__meta';
      meta.textContent = (hhmm(o.paymentDate) || '') + ' · ' + (o.orderId ? '주문 ' + o.orderId : '');
      body.append(name, meta);
      const right = document.createElement('div');
      right.className = 'order__right';
      const amount = document.createElement('b');
      amount.className = 'order__amount';
      amount.textContent = won(o.amount);
      const pill = document.createElement('span');
      pill.className = 'order__status status--' + statusTone(o.status);
      pill.textContent = o.statusLabel || o.status || '';
      right.append(amount, pill);
      li.append(body, right);
      list.appendChild(li);
    });
  }

  function statusTone(status) {
    if (['PAYMENT_WAIT', 'PAYED', 'PREPARING', 'ACCEPT'].includes(status)) return 'wait';
    if (['DISPATCHED', 'DELIVERING'].includes(status)) return 'ship';
    if (['DELIVERED', 'PURCHASE_DECIDED'].includes(status)) return 'done';
    if (['CANCELED', 'RETURNED', 'EXCHANGED'].includes(status)) return 'cancel';
    return 'etc';
  }

  function statCell(label, value, sub) {
    const cell = document.createElement('div');
    cell.className = 'stat';
    const l = document.createElement('span');
    l.className = 'stat__label';
    l.textContent = label;
    const v = document.createElement('b');
    v.className = 'stat__value';
    v.textContent = value;
    cell.append(l, v);
    if (sub) {
      const s = document.createElement('span');
      s.className = 'stat__sub';
      s.textContent = sub;
      cell.appendChild(s);
    }
    return cell;
  }

  /* ── 정산 ─────────────────────────────── */
  function buildMonthOptions() {
    const sel = $('#monthSelect');
    if (!sel) return;
    const now = new Date();
    sel.textContent = '';
    for (let i = 0; i < 12; i += 1) {
      const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
      const key = monthKey(d);
      const opt = document.createElement('option');
      opt.value = key;
      opt.textContent = d.getFullYear() + '년 ' + (d.getMonth() + 1) + '월' + (i === 0 ? ' (이번 달)' : '');
      sel.appendChild(opt);
    }
    sel.value = state.month || monthKey();
    sel.onchange = () => {
      state.month = sel.value;
      const cached = liveFor(state.month);
      if (cached) {
        renderCalc();
        setLiveState(cached.naver?.connected ? 'ok' : 'error', state.month);
        $('#liveStamp').textContent = '마지막 업데이트 ' + (state.live.at ? stampText(state.live.at) : '—');
      } else {
        renderCalcOffline();
        loadSummary(state.month, { silent: true });
      }
    };
  }

  function renderCalcFromLocal(d) {
    const cfg = d.calculator || {};
    const boxFee = cfg.boxFee || 3000;
    $('#monthConn').textContent = '서버 연결 전';
    $('#monthNet').textContent = '—';
    $('#monthNetSub').textContent = '실시간 새로고침을 누르면 이번 달 순수익이 계산됩니다';
    const ledger = $('#ledger');
    ledger.textContent = '';
    [['네이버 매출', '—'], ['판매 수수료 5.6%', '—'], ['택배비 ' + num(boxFee) + '원/건', '—'], ['광고비', '—'], ['기타 지출', '—']]
      .forEach(([label, value]) => ledger.appendChild(ledgerRow(label, value)));
    $('#monthNote').textContent = '수수료·택배비 기준은 서버 .env 에서 바꿀 수 있어요.';
    setManualInputs({ adCost: 0, otherCost: 0 });
    $('#manualStatus').textContent = '—';
    $('#topProductBlock').hidden = true;
  }

  function renderCalcOffline() {
    $('#monthConn').textContent = '서버 연결 안 됨';
    const prev = state.data?.calculator || {};
    $('#monthNet').textContent = '—';
    $('#monthNetSub').textContent = (state.live.error?.message || '서버에 연결되면 계산됩니다.');
    const ledger = $('#ledger');
    ledger.textContent = '';
    [['네이버 매출', '—'], ['판매 수수료 5.6%', '—'], ['택배비 ' + num(prev.boxFee || 3000) + '원/건', '—'], ['광고비', '—'], ['기타 지출', '—']]
      .forEach(([label, value]) => ledger.appendChild(ledgerRow(label, value)));
  }

  function renderCalc() {
    const live = liveFor(state.month);
    if (!live || !live.naver) { renderCalcOffline(); return; }
    const nav = live.naver;
    const m = nav.month;
    const stock = state.data?.calculator || {};
    const boxFee = live.params?.boxFee ?? stock.boxFee ?? 3000;
    const feeRate = live.params?.feeRate ?? 0.056;

    $('#monthConn').textContent = nav.connected
      ? (nav.cache?.stale ? '이전 값 · ' : '') + (hhmm(nav.cache?.fetchedAt) || '—') + ' 기준'
      : '네이버 오류';

    if (!m) {
      renderCalcOffline();
      return;
    }

    const net = m.netProfit;
    const netEl = $('#monthNet');
    netEl.textContent = won(net);
    netEl.classList.toggle('is-negative', net < 0);
    $('#monthNetSub').textContent = '주문 ' + m.orderCount + '건 · 매출 ' + won(m.revenue) +
      (m.canceledCount ? ' · 취소 ' + m.canceledCount + '건 제외' : '');

    const ledger = $('#ledger');
    ledger.textContent = '';
    ledger.appendChild(ledgerRow('네이버 매출', won(m.revenue), m.orderCount + '건', 'plus'));
    ledger.appendChild(ledgerRow('판매 수수료 ' + (feeRate * 100).toFixed(1) + '%', minusWon(m.fee), '', 'minus'));
    ledger.appendChild(ledgerRow('택배비 ' + num(boxFee) + '원 × ' + m.boxCount, minusWon(m.boxFee), '', 'minus'));
    ledger.appendChild(ledgerRow('광고비', minusWon(m.adCost), m.adCost ? '직접 입력' : '입력 전', 'minus'));
    ledger.appendChild(ledgerRow('기타 지출', minusWon(m.otherCost), '', 'minus'));
    if (m.costOfGoods !== null && m.costOfGoods !== undefined) {
      ledger.appendChild(ledgerRow('상품 원가', minusWon(m.costOfGoods), 'costs.json 기준', 'minus'));
    }
    ledger.appendChild(ledgerRow('실제 순수익', won(net), '', 'total'));

    const notes = [];
    notes.push('정산예정액(수수료 차감 후) ' + won(m.settleEstimate));
    notes.push('건당 평균 ' + won(m.averageOrderValue));
    if (m.unmatchedProducts?.length) {
      notes.push('원가 미등록: ' + m.unmatchedProducts.slice(0, 3).map((p) => p.name).join(', '));
    }
    if (nav.cache?.stale) notes.push('네이버 응답이 없어 이전에 받은 값이에요');
    (nav.cache?.warnings || []).slice(0, 2).forEach((w) => notes.push(w));
    $('#monthNote').textContent = notes.join(' · ');

    setManualInputs(live.manual || { adCost: m.adCost, otherCost: m.otherCost });
    const upd = live.manual?.updatedAt ? stampText(live.manual.updatedAt) : null;
    $('#manualStatus').textContent = upd ? '서버에 저장됨 · ' + upd : '입력하면 서버에 저장돼요';

    const tops = (m.byProduct || []).filter((p) => p.revenue > 0).slice(0, 5);
    const block = $('#topProductBlock');
    block.hidden = tops.length === 0;
    const ul = $('#topProducts');
    ul.textContent = '';
    tops.forEach((p, i) => {
      const li = document.createElement('li');
      li.className = 'rank__item';
      const rank = document.createElement('span');
      rank.className = 'rank__no';
      rank.textContent = String(i + 1);
      const name = document.createElement('span');
      name.className = 'rank__name';
      name.textContent = p.name;
      const qty = document.createElement('span');
      qty.className = 'rank__qty';
      qty.textContent = p.quantity + '개';
      const money = document.createElement('b');
      money.className = 'rank__money';
      money.textContent = won(p.revenue);
      li.append(rank, name, qty, money);
      ul.appendChild(li);
    });
  }

  function ledgerRow(label, value, sub, tone) {
    const row = document.createElement('li');
    row.className = 'ledger__row' + (tone ? ' ledger__row--' + tone : '');
    const l = document.createElement('span');
    l.className = 'ledger__label';
    l.textContent = label;
    const v = document.createElement('b');
    v.className = 'ledger__value';
    v.textContent = value;
    row.append(l, v);
    if (sub) {
      const s = document.createElement('span');
      s.className = 'ledger__sub';
      s.textContent = sub;
      row.appendChild(s);
    }
    return row;
  }

  function setManualInputs(manual) {
    const ad = $('#adCost');
    const other = $('#otherCost');
    ad.value = manual.adCost ? num(manual.adCost) : '';
    other.value = manual.otherCost ? num(manual.otherCost) : '';
  }

  function bindManualInputs() {
    ['adCost', 'otherCost'].forEach((id) => {
      const el = $('#' + id);
      el.addEventListener('input', () => {
        const raw = digits(el.value);
        const atEnd = el.selectionStart === el.value.length;
        el.value = raw ? num(raw) : '';
        if (atEnd) { try { el.setSelectionRange(el.value.length, el.value.length); } catch { /* noop */ } }
        $('#manualStatus').textContent = '저장 전';
      });
    });
  }

  async function saveManual() {
    const month = state.month || monthKey();
    const adCost = Number(digits($('#adCost').value) || 0);
    const otherCost = Number(digits($('#otherCost').value) || 0);
    const btn = $('#manualSave');
    btn.disabled = true;
    $('#manualStatus').textContent = '저장 중…';
    const local = readLS(LS_MANUAL, {});
    local[month] = { adCost, otherCost, savedAt: new Date().toISOString(), server: false };
    writeLS(LS_MANUAL, local);

    const applyLocal = () => {
      const live = liveFor(month);
      if (live?.naver?.month) {
        const m = live.naver.month;
        m.adCost = adCost;
        m.otherCost = otherCost;
        m.netProfit = m.revenue - m.fee - m.boxFee - adCost - otherCost - (m.costOfGoods || 0);
        live.manual = { ...(live.manual || {}), adCost, otherCost, month };
        renderCalc();
      }
    };

    try {
      const res = await apiFetch('/api/manual', { method: 'POST', body: { month, adCost, otherCost, memo: '' }, timeout: 20000 });
      if (res.status === 401) throw new Error('PIN_MISMATCH');
      if (!res.ok) throw new Error('서버 오류 (HTTP ' + res.status + ')');
      const saved = readLS(LS_MANUAL, {});
      saved[month] = { adCost, otherCost, savedAt: new Date().toISOString(), server: true };
      writeLS(LS_MANUAL, saved);
      applyLocal();
      $('#manualStatus').textContent = '서버에 저장됨 · ' + stampText(new Date());
      toast('광고비·기타 지출을 서버에 저장했어요');
    } catch (err) {
      applyLocal();
      const msg = err.message === 'PIN_MISMATCH' ? '서버 PIN 불일치' : describeApiError(err);
      $('#manualStatus').textContent = '폰에만 저장됨 (' + msg + ')';
      toast('서버 저장 실패 · 폰에 저장했어요');
    } finally {
      btn.disabled = false;
    }
  }

  /* ── 재고 ─────────────────────────────── */
  function renderStockLive() {
    const live = currentLive();
    const box = $('#stockList');
    if (!live?.naver?.stock) { return; }
    const stock = live.naver.stock;
    const items = [...(stock.items || [])].sort((a, b) => {
      const rank = (p) => (p.status === 'OUTOFSTOCK' ? 0 : (typeof p.stock === 'number' && p.stock <= 3 ? 1 : 2));
      const d = rank(a) - rank(b);
      if (d !== 0) return d;
      return String(a.productName).localeCompare(String(b.productName), 'ko');
    });

    box.textContent = '';
    const head = document.createElement('div');
    head.className = 'stockHead';
    const title = document.createElement('h2');
    title.className = 'stockHead__title';
    title.textContent = '네이버 실시간 재고';
    const meta = document.createElement('p');
    meta.className = 'stockHead__meta';
    const selling = items.filter((p) => p.status === 'SALE').length;
    const oos = items.filter((p) => p.status === 'OUTOFSTOCK' || p.stock === 0).length;
    meta.textContent = '판매중 ' + selling + ' · 품절 ' + oos + ' · 전체 ' + items.length +
      (stock.checkedAt ? ' · ' + hhmm(stock.checkedAt) + ' 확인' : '');
    head.append(title, meta);

    const list = document.createElement('div');
    list.className = 'stockItems';
    items.forEach((p) => {
      const row = document.createElement('div');
      row.className = 'stockItem' + (p.status === 'OUTOFSTOCK' || p.stock === 0 ? ' is-oos' : '');
      const qty = document.createElement('div');
      qty.className = 'stockItem__qty';
      const n = document.createElement('span');
      n.className = 'stockItem__num';
      n.textContent = p.stock === null || p.stock === undefined ? '?' : String(p.stock);
      const u = document.createElement('span');
      u.className = 'stockItem__unit';
      u.textContent = '개';
      qty.append(n, u);

      const body = document.createElement('div');
      body.className = 'stockItem__body';
      const top = document.createElement('div');
      top.className = 'stockItem__top';
      const name = document.createElement('span');
      name.className = 'stockItem__name';
      name.textContent = p.productName;
      const st = document.createElement('span');
      st.className = 'stockItem__state' + (p.status === 'OUTOFSTOCK' ? ' is-oos' : '');
      st.textContent = p.statusLabel;
      top.append(name, st);
      const note = document.createElement('p');
      note.className = 'stockItem__note';
      note.textContent = [p.salePrice ? num(p.salePrice) + '원' : '', p.stock !== null && p.stock <= 3 && p.stock > 0 ? '재고 적음' : '']
        .filter(Boolean).join(' · ');
      body.append(top, note);
      row.append(qty, body);
      if (p.originProductNo) {
        const edit = document.createElement('button');
        edit.type = 'button';
        edit.className = 'stockItem__edit';
        edit.dataset.edit = p.originProductNo;
        edit.setAttribute('aria-label', p.productName + ' 수정');
        edit.textContent = '수정';
        row.append(edit);
      }
      list.appendChild(row);
    });

    box.append(head, list);
  }

  function renderStockLocal(d) {
    const box = $('#stockList');
    box.textContent = '';
    const groups = [['urgent', '🔴'], ['holding', '🟡'], ['made', '🟢']];
    groups.forEach(([key, icon]) => {
      const g = d.stock?.[key];
      if (!g) return;
      const wrap = document.createElement('section');
      wrap.className = 'stockGroup stockGroup--' + key;
      const head = document.createElement('div');
      head.className = 'stockGroup__head';
      const badge = document.createElement('span');
      badge.className = 'stockGroup__badge';
      badge.textContent = icon;
      const title = document.createElement('h2');
      title.className = 'stockGroup__title';
      title.textContent = g.title;
      const count = document.createElement('span');
      count.className = 'stockGroup__count';
      count.textContent = g.items.length + '개 항목';
      head.append(badge, title, count);

      const items = document.createElement('div');
      items.className = 'stockItems';
      g.items.forEach((it) => {
        const row = document.createElement('div');
        row.className = 'stockItem';
        const qty = document.createElement('div');
        qty.className = 'stockItem__qty';
        const n = document.createElement('span');
        n.className = 'stockItem__num';
        n.textContent = it.qty;
        qty.appendChild(n);
        if (it.unit) {
          const u = document.createElement('span');
          u.className = 'stockItem__unit';
          u.textContent = it.unit;
          qty.appendChild(u);
        }
        const body = document.createElement('div');
        body.className = 'stockItem__body';
        const top = document.createElement('div');
        top.className = 'stockItem__top';
        const name = document.createElement('span');
        name.className = 'stockItem__name';
        name.textContent = it.name;
        const chan = document.createElement('span');
        chan.className = 'chanPill chanPill--' + channelKey(it.channel);
        chan.textContent = it.channel;
        const st = document.createElement('span');
        st.className = 'stockItem__state';
        st.textContent = it.state;
        top.append(name, chan, st);
        const note = document.createElement('p');
        note.className = 'stockItem__note';
        note.textContent = it.note;
        body.append(top, note);
        row.append(qty, body);
        items.appendChild(row);
      });
      wrap.append(head, items);
      box.appendChild(wrap);
    });
  }

  function channelKey(name) {
    return ({ '네이버': 'naver', '쿠팡': 'coupang', '공방': 'craft', '위탁': 'consign' })[name] || 'etc';
  }

  /* ── 할 일 / 기한 ─────────────────────── */
  function renderTasks(d) {
    const list = $('#taskList');
    const done = readLS(LS_TASKS, {});
    list.textContent = '';
    (d.tasks || []).forEach((t) => {
      const li = document.createElement('li');
      li.className = 'task task--' + (t.tone || 'normal');
      if (done[t.id]) li.classList.add('is-done');

      const label = document.createElement('label');
      label.className = 'task__label';

      const input = document.createElement('input');
      input.type = 'checkbox';
      input.className = 'sr-only';
      input.checked = !!done[t.id];
      input.setAttribute('aria-label', t.title);
      input.addEventListener('change', () => {
        const cur = readLS(LS_TASKS, {});
        if (input.checked) cur[t.id] = true; else delete cur[t.id];
        writeLS(LS_TASKS, cur);
        li.classList.toggle('is-done', input.checked);
        updateTaskProgress(d);
        if (input.checked) toast('완료로 표시했어요');
      });

      const box = document.createElement('span');
      box.className = 'task__check';
      box.innerHTML = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path d="m5 12.5 4.2 4.2L19 7.5" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

      const body = document.createElement('div');
      body.className = 'task__body';
      const title = document.createElement('p');
      title.className = 'task__title';
      title.textContent = t.title;
      const meta = document.createElement('p');
      meta.className = 'task__meta';
      meta.textContent = t.meta;
      body.append(title, meta);
      if (t.memo) {
        const memo = document.createElement('p');
        memo.className = 'task__memo';
        memo.textContent = t.memo;
        body.appendChild(memo);
      }

      const due = document.createElement('span');
      due.className = 'task__due';
      due.textContent = t.dueLabel || '';

      label.append(input, box, body, due);
      li.appendChild(label);
      list.appendChild(li);
    });
    updateTaskProgress(d);
  }

  function updateTaskProgress(d) {
    const done = readLS(LS_TASKS, {});
    const total = (d.tasks || []).length;
    const count = (d.tasks || []).filter((t) => done[t.id]).length;
    $('#taskProgress').textContent = count + ' / ' + total + ' 완료';
  }

  function renderDeadlines(d) {
    const box = $('#deadlineList');
    box.textContent = '';
    (d.deadlines || []).forEach((item) => {
      const diff = dayDiff(item.date);
      const card = document.createElement('div');
      card.className = 'deadline';
      if (diff !== null && diff <= 2) card.classList.add('is-soon');
      if (diff === 0) card.classList.add('is-today');
      const dd = document.createElement('span');
      dd.className = 'deadline__dday';
      dd.textContent = dday(item.date);
      const lb = document.createElement('span');
      lb.className = 'deadline__label';
      lb.textContent = item.label;
      card.append(dd, lb);
      box.appendChild(card);
    });
  }

  /* ── 마진 ─────────────────────────────── */
  function renderProducts(d) {
    const chips = $('#marginChips');
    if (!chips.dataset.ready) {
      ['전체', '본품', '위탁', '공방', '기타'].forEach((g) => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'chip' + (g === state.group ? ' is-active' : '');
        b.textContent = g;
        b.onclick = () => {
          state.group = g;
          chips.querySelectorAll('.chip').forEach((c) => c.classList.toggle('is-active', c.textContent === g));
          renderProducts(state.data);
        };
        chips.appendChild(b);
      });
      chips.dataset.ready = '1';
    }

    const list = $('#productList');
    list.textContent = '';
    (d.products || [])
      .filter((p) => state.group === '전체' || p.group === state.group)
      .forEach((p) => {
        const card = document.createElement('article');
        card.className = 'product';
        const head = document.createElement('div');
        head.className = 'product__head';
        const name = document.createElement('h3');
        name.className = 'product__name';
        name.textContent = p.name;
        const chan = document.createElement('span');
        chan.className = 'chanPill chanPill--' + (p.channel.includes('쿠팡') && !p.channel.includes('네이버') ? 'coupang' : p.channel.includes('네이버') && !p.channel.includes('쿠팡') ? 'naver' : 'etc');
        chan.textContent = p.channel;
        head.append(name, chan);

        const grid = document.createElement('div');
        grid.className = 'product__grid';
        grid.append(
          cell('판매가', p.price, '원', false),
          cell('원가', p.cost, p.cost === '미확인' ? '' : '원', false),
          cell('예상 순마진', p.margin, p.margin.includes('%') || p.margin === '미확인' ? '' : '원', true, p.margin === '미확인')
        );
        const notes = [p.priceNote, p.costNote, p.marginNote].filter(Boolean);
        const note = document.createElement('p');
        note.className = 'product__note';
        note.textContent = notes.join(' · ');
        card.append(head, grid, note);
        list.appendChild(card);
      });
  }

  function cell(label, value, unit, isMargin, unknown) {
    const box = document.createElement('div');
    box.className = 'product__cell' + (isMargin ? ' product__cell--margin' : '') + (unknown ? ' is-unknown' : '');
    const l = document.createElement('span');
    l.className = 'product__cellLabel';
    l.textContent = label;
    const v = document.createElement('span');
    v.className = 'product__cellValue';
    v.textContent = value;
    const alreadyUnit = String(value).includes('원') || String(value).includes('%');
    if (unit && !alreadyUnit) {
      const u = document.createElement('small');
      u.textContent = unit;
      v.appendChild(u);
    }
    box.append(l, v);
    return box;
  }

  /* ── 탭 ───────────────────────────────── */
  function switchTab(tab) {
    state.tab = tab;
    document.querySelectorAll('.tabpanel').forEach((p) => { p.hidden = p.id !== 'tab-' + tab; });
    document.querySelectorAll('.tabbar__btn').forEach((b) => b.classList.toggle('is-active', b.dataset.tab === tab));
    window.scrollTo({ top: 0, behavior: 'smooth' });
    if (tab === 'calc' && state.month) {
      const cached = liveFor(state.month);
      if (cached) renderCalc();
      else loadSummary(state.month, { silent: true });
    }
  }

  /* ── 설정 시트 ─────────────────────────── */
  function openSettings() {
    const s = apiSettings();
    $('#apiBase').value = s.base;
    $('#apiPin').value = s.pin;
    $('#apiTestResult').textContent = '연결 테스트를 눌러 확인해 보세요.';
    $('#settingsSheet').hidden = false;
  }

  function closeSettings() {
    $('#settingsSheet').hidden = true;
  }

  async function testApi() {
    const base = ($('#apiBase').value || '').trim().replace(/\/+$/, '');
    const pin = ($('#apiPin').value || '').trim() || state.pin;
    const out = $('#apiTestResult');
    if (!/^https?:\/\//.test(base)) { out.textContent = '주소는 https:// 로 시작해야 해요.'; return; }
    out.textContent = '확인 중…';
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 12000);
    try {
      const health = await fetch(base + '/api/health', { signal: ctrl.signal, cache: 'no-store' });
      const h = await health.json();
      if (!health.ok) throw new Error('health HTTP ' + health.status);
      const res = await fetch(base + '/api/verify-pin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pin }),
        signal: ctrl.signal
      });
      if (res.status === 401) { out.textContent = '서버는 살아 있는데 PIN이 달라요.'; return; }
      if (!res.ok) throw new Error('verify HTTP ' + res.status);
      const keys = h.naver?.configured ? '네이버 키 설정됨' : '네이버 키 없음';
      out.textContent = '연결 성공 · v' + (h.version || '?') + ' · ' + keys;
    } catch (err) {
      out.textContent = '연결 실패 · ' + describeApiError(err);
    } finally {
      clearTimeout(timer);
    }
  }

  function saveApi() {
    const base = ($('#apiBase').value || '').trim().replace(/\/+$/, '');
    const pin = ($('#apiPin').value || '').trim();
    if (base && !/^https?:\/\//.test(base)) { toast('주소는 https:// 로 시작해야 해요'); return; }
    writeLS(LS_API, { base: base || DEFAULT_API, pin });
    closeSettings();
    state.live = { byMonth: {}, loading: {}, error: null, at: null, stockError: null };
    toast('서버 설정을 저장했어요');
    if (state.pin) loadSummary(state.month || monthKey(), { silent: false });
  }

  /* ── 상품 수정 시트 ─────────────────────────── */
  const pf = { no: null, product: null };

  function closeProductSheet() {
    $('#productSheet').hidden = true;
    pf.no = null;
    pf.product = null;
  }

  function patchLocalStock(no, product) {
    Object.values(state.live.byMonth).forEach((live) => {
      const items = live?.naver?.stock?.items;
      if (!Array.isArray(items)) return;
      items.forEach((it) => {
        if (String(it.originProductNo) !== String(no)) return;
        if (product.name) it.productName = product.name;
        if (typeof product.salePrice === 'number') it.salePrice = product.salePrice;
        if (product.stockQuantity !== null && product.stockQuantity !== undefined) it.stock = product.stockQuantity;
        if (product.statusType) {
          it.status = product.statusType;
          it.statusLabel = product.statusLabel;
        }
      });
    });
    renderStockLive();
  }

  async function openProductSheet(no) {
    pf.no = String(no);
    pf.product = null;
    $('#productSheetTitle').textContent = '상품 수정';
    $('#productSheetDesc').textContent = '상품 정보를 불러오는 중…';
    $('#pfName').value = '';
    $('#pfPrice').value = '';
    $('#pfStock').value = '';
    $('#pfDiscount').value = '';
    $('#pfStatus').value = 'SALE';
    $('#pfDisplay').value = 'ON';
    $('#pfResult').textContent = '—';
    $('#pfSave').disabled = true;
    $('#productSheet').hidden = false;

    try {
      const res = await apiFetch('/api/products/' + encodeURIComponent(no) + '?fresh=1', { timeout: 30000 });
      if (res.status === 401) throw new Error('PIN_MISMATCH');
      if (!res.ok || !res.payload) {
        const msg = res.payload?.error?.message || res.payload?.detail || ('상품을 불러오지 못했어요 (HTTP ' + res.status + ')');
        throw new Error(msg);
      }
      const p = res.payload.product || {};
      pf.product = p;
      $('#productSheetDesc').textContent = '원상품 ' + (p.originProductNo || no) +
        ' · ' + (p.statusLabel || '상태미확인') + ' / ' + (p.displayLabel || '전시상태 미확인');
      $('#pfName').value = p.name || '';
      $('#pfPrice').value = digits(p.salePrice);
      $('#pfStock').value = p.stockQuantity === null || p.stockQuantity === undefined ? '' : digits(p.stockQuantity);
      $('#pfDiscount').value = p.immediateDiscount && p.immediateDiscount.unitType === 'WON'
        ? digits(p.immediateDiscount.value) : '';
      $('#pfStatus').value = ['SALE', 'SUSPENSION', 'OUTOFSTOCK'].includes(p.statusType) ? p.statusType : 'SALE';
      $('#pfDisplay').value = ['ON', 'SUSPENSION', 'WAIT'].includes(p.displayStatusType) ? p.displayStatusType : 'ON';
      $('#pfResult').textContent = [
        p.hasOptions ? '옵션 상품 · 재고는 상품 전체 기준' : '',
        p.immediateDiscount ? '즉시할인 ' + won(p.immediateDiscount.value) : '',
        p.effectivePrice && p.effectivePrice !== p.salePrice ? '실판매가 ' + won(p.effectivePrice) : ''
      ].filter(Boolean).join(' · ') || '—';
      $('#pfSave').disabled = false;
    } catch (err) {
      $('#productSheetDesc').textContent = '불러오기 실패';
      $('#pfResult').textContent = err.message === 'PIN_MISMATCH'
        ? '서버 PIN이 잠금 PIN과 달라요 · 설정에서 확인'
        : describeApiError(err);
    }
  }

  async function saveProduct() {
    if (!pf.product || !pf.no) return;
    const p = pf.product;
    const patch = {};

    const name = ($('#pfName').value || '').trim();
    if (name && name !== p.name) patch.name = name;
    const price = digits($('#pfPrice').value);
    if (price && Number(price) !== p.salePrice) patch.salePrice = Number(price);
    const stockRaw = digits($('#pfStock').value);
    if (stockRaw !== '' && Number(stockRaw) !== p.stockQuantity) patch.stockQuantity = Number(stockRaw);

    const currentDiscount = p.immediateDiscount && p.immediateDiscount.unitType === 'WON' ? p.immediateDiscount.value : 0;
    const discountRaw = digits($('#pfDiscount').value);
    if (discountRaw !== '' && Number(discountRaw) !== currentDiscount) {
      patch.immediateDiscount = { value: Number(discountRaw), unitType: 'WON' };
    } else if (discountRaw === '' && currentDiscount) {
      patch.clearImmediateDiscount = true;
    }

    if ($('#pfStatus').value !== p.statusType) patch.statusType = $('#pfStatus').value;
    if ($('#pfDisplay').value !== p.displayStatusType) patch.displayStatusType = $('#pfDisplay').value;

    if (!Object.keys(patch).length) {
      $('#pfResult').textContent = '바뀐 값이 없습니다.';
      return;
    }

    const btn = $('#pfSave');
    btn.disabled = true;
    $('#pfResult').textContent = '저장 중…';
    try {
      const res = await apiFetch('/api/products/' + encodeURIComponent(pf.no), {
        method: 'PATCH', body: patch, timeout: 60000
      });
      const payload = res.payload || {};
      if (res.status === 401) throw new Error('PIN_MISMATCH');
      if (!res.ok) {
        throw new Error(payload?.error?.message || payload?.detail || ('저장 실패 (HTTP ' + res.status + ')'));
      }
      const after = payload.product || null;
      if (after) {
        pf.product = after;
        patchLocalStock(pf.no, after);
      }
      const warns = payload.warnings || [];
      if (payload.changed === false) {
        $('#pfResult').textContent = '이미 같은 값이었어요.';
        toast('바뀐 값이 없었어요');
      } else {
        $('#pfResult').textContent = '저장했어요' +
          (after ? ' · ' + after.statusLabel + ' / ' + after.displayLabel : '') +
          (warns.length ? '\n' + warns[0] : '');
        toast('상품을 저장했어요');
        setTimeout(closeProductSheet, 1100);
      }
    } catch (err) {
      $('#pfResult').textContent = err.message === 'PIN_MISMATCH'
        ? '서버 PIN이 잠금 PIN과 달라요 · 설정에서 확인'
        : ((err && err.message) || describeApiError(err));
      toast('저장 실패');
    } finally {
      btn.disabled = false;
    }
  }

  /* ── 이벤트 ───────────────────────────── */
  function bind() {
    $('#keypad').addEventListener('click', (e) => {
      const btn = e.target.closest('.key');
      if (!btn) return;
      const k = btn.dataset.key;
      if (k === 'del') deleteDigit();
      else if (k === 'hint') setLockMessage('힌트: 생일 4자리 (MMDD)', true);
      else if (/^\d$/.test(k)) addDigit(k);
    });

    document.addEventListener('keydown', (e) => {
      if ($('#lock').hidden) return;
      if (/^\d$/.test(e.key)) addDigit(e.key);
      else if (e.key === 'Backspace') deleteDigit();
      else if (e.key === 'Enter' && state.pin.length === 4) unlock();
    });

    $('#lockBtn').addEventListener('click', () => {
      lockApp();
      toast('잠갔어요');
    });

    $('#refreshBtn').addEventListener('click', async () => {
      const months = new Set([state.month || monthKey(), monthKey()]);
      for (const m of months) {
        await loadSummary(m, { silent: true, force: true });
      }
      const ok = !state.live.error;
      toast(ok ? '실시간 새로고침 완료 · ' + stampText(new Date()) : '새로고침 실패: ' + (state.live.error?.message || ''));
    });

    document.querySelectorAll('.tabbar__btn').forEach((b) => {
      b.addEventListener('click', () => switchTab(b.dataset.tab));
    });

    document.querySelectorAll('[data-goto]').forEach((b) => {
      b.addEventListener('click', () => switchTab(b.dataset.goto));
    });

    $('#settingsBtn').addEventListener('click', openSettings);
    $('#useDefault').addEventListener('click', () => {
      $('#apiBase').value = DEFAULT_API;
      $('#apiTestResult').textContent = '주소를 넣었어요. 연결 테스트를 눌러 보세요.';
    });
    $('#liveBar').addEventListener('click', (e) => {
      if (e.target.closest('#refreshBtn')) return;
      if (state.live.error) openSettings();
    });
    document.querySelectorAll('[data-close]').forEach((el) => el.addEventListener('click', closeSettings));
    $('#apiTest').addEventListener('click', testApi);
    $('#apiSave').addEventListener('click', saveApi);

    // 상품 수정 시트
    document.addEventListener('click', (e) => {
      const edit = e.target.closest('[data-edit]');
      if (edit) openProductSheet(edit.dataset.edit);
    });
    document.querySelectorAll('[data-close-product]').forEach((el) => el.addEventListener('click', closeProductSheet));
    $('#pfClose').addEventListener('click', closeProductSheet);
    $('#pfSave').addEventListener('click', saveProduct);
    $('#pfStatus').addEventListener('change', () => {
      if ($('#pfStatus').value === 'OUTOFSTOCK') $('#pfStock').value = '0';
    });
    $('#pfStock').addEventListener('input', () => {
      const v = digits($('#pfStock').value);
      if (v !== '' && Number(v) > 0 && $('#pfStatus').value === 'OUTOFSTOCK') $('#pfStatus').value = 'SALE';
    });
    $('#manualSave').addEventListener('click', saveManual);
    bindManualInputs();

    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        state.hiddenAt = Date.now();
      } else if (state.data && state.hiddenAt && Date.now() - state.hiddenAt > AUTO_LOCK_MS) {
        lockApp();
      }
    });

    if ('serviceWorker' in navigator && location.protocol === 'https:') {
      window.addEventListener('load', () => {
        navigator.serviceWorker.register('sw.js').catch(() => {});
      });
    }
  }

  bind();
  paintDots();
  $('#tab-today').hidden = false;

  if (!window.isSecureContext || !window.crypto?.subtle) {
    $('#lockSub').textContent = '보안 연결(https)에서만 열 수 있어요';
    setLockMessage('이 주소는 암호화를 풀 수 없어요. GitHub Pages 같은 https 주소로 열어 주세요.');
    document.querySelectorAll('.key').forEach((b) => { b.disabled = true; });
  }
})();
