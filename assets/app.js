/* ─────────────────────────────────────────────
   RCJ 루체파파 주문현황판 — app.js
   · 모든 숫자는 PIN으로 잠근 data.enc.json 에서만 옵니다.
   · 이 파일에는 매출·원가·재고 수치가 들어 있지 않습니다.
   ───────────────────────────────────────────── */
(() => {
  'use strict';

  const DATA_URL = 'data.enc.json';
  const LS_TASKS = 'rcj.tasks.v1';
  const LS_CALC = 'rcj.calc.v1';
  const AUTO_LOCK_MS = 5 * 60 * 1000;

  const $ = (sel) => document.querySelector(sel);
  const won = (n) => Number(n || 0).toLocaleString('ko-KR') + '원';
  const num = (n) => Number(n || 0).toLocaleString('ko-KR');
  const digits = (v) => String(v || '').replace(/[^\d]/g, '');

  const state = {
    pin: '',
    busy: false,
    data: null,
    tab: 'today',
    group: '전체',
    calc: null,
    hiddenAt: 0,
    resetArm: 0
  };

  /* ── 유틸 ─────────────────────────────── */
  const KST = 'Asia/Seoul';

  function todayKey(d = new Date()) {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: KST, year: 'numeric', month: '2-digit', day: '2-digit'
    }).format(d);
    return parts; // YYYY-MM-DD
  }

  function koreanDate(d = new Date()) {
    return new Intl.DateTimeFormat('ko-KR', {
      timeZone: KST, month: 'long', day: 'numeric', weekday: 'short'
    }).format(d);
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
    toastTimer = setTimeout(() => el.classList.remove('is-on'), 1800);
  }

  function readLS(key, fallback) {
    try { return JSON.parse(localStorage.getItem(key)) ?? fallback; }
    catch { return fallback; }
  }
  function writeLS(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch { /* 저장 불가 시 무시 */ }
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
      renderAll();
      openApp();
      setLockMessage('');
      $('#lockSub').textContent = 'PIN 4자리를 입력해 주세요';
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
    paintDots();
    setLockMessage('');
    $('#app').hidden = true;
    $('#lock').hidden = false;
    window.scrollTo(0, 0);
  }

  /* ── 렌더 ─────────────────────────────── */
  function renderAll() {
    const d = state.data;
    $('#brandName').textContent = d.meta.brand;
    $('#brandSub').textContent = d.meta.tagline;
    $('#asOf').textContent = d.meta.asOf;
    $('#dataBasis').textContent = d.meta.dataBasis;
    $('#syncBadge').textContent = d.meta.syncBadge;
    const foot = $('#appFoot');
    if (foot) foot.textContent = '마지막 갱신 ' + d.meta.updatedAt + ' · 매출·재고는 마지막 실측값이에요. 갱신은 루체파파에게 “현황판 업데이트해줘”라고 말하면 돼요.';

    renderHero(d);
    renderPromo(d);
    renderTasks(d);
    renderDeadlines(d);
    renderPerf(d);
    initCalc(d);
    renderStock(d);
    renderProducts(d);
  }

  function renderHero(d) {
    const h = d.hero;
    $('#heroCount').textContent = h.pendingCount + '건';
    $('#heroAmount').textContent = h.headlineAmount || won(h.pendingAmount);
    $('#heroSub').textContent = h.sub;

    const hero = $('#heroAmount').closest('.hero');
    let stats = hero.querySelector('.hero__stats');
    if (!stats) {
      stats = document.createElement('div');
      stats.className = 'hero__stats';
      hero.appendChild(stats);
    }
    stats.textContent = '';
    const urgent = (d.stock?.urgent?.items || []).filter((i) => Number(i.qty) === 0 || i.state === '품절').length;
    const urgentShip = (d.tasks || []).filter((t) => t.tone === 'urgent').length;
    [
      ['받을 금액', won(h.pendingAmount)],
      ['발송 임박', urgentShip + '건'],
      ['발주 급함', urgent + '건']
    ].forEach(([label, value]) => {
      const box = document.createElement('div');
      box.className = 'hero__stat';
      const s = document.createElement('span');
      s.textContent = label;
      const b = document.createElement('b');
      b.textContent = value;
      box.append(s, b);
      stats.appendChild(box);
    });
  }

  function renderPromo(d) {
    const c = d.clearance;
    const card = $('#promoCard');
    if (!c || !c.active) { card.hidden = true; return; }
    card.hidden = false;
    $('#promoKicker').textContent = c.channel + ' · 진행 중';
    $('#promoTitle').textContent = c.title;
    $('#promoWowTag').textContent = '와우';
    $('#promoWowPrice').textContent = num(c.wowPrice) + '원';
    $('#promoWowNote').textContent = c.wowNote;
    $('#promoNormalTag').textContent = '일반';
    $('#promoNormalPrice').textContent = num(c.normalPrice) + '원';
    $('#promoNormalNote').textContent = c.normalNote;
    $('#promoNote').textContent = c.note + ' · 총 ' + c.totalQty + '개';

    const box = $('#promoOptions');
    box.textContent = '';
    (c.options || []).forEach((o) => {
      const chip = document.createElement('span');
      chip.className = 'optChip';
      const b = document.createElement('b');
      b.textContent = o.qty;
      chip.append(o.name + ' ', b, '개');
      box.appendChild(chip);
    });
    tickPromo();
  }

  function tickPromo() {
    const c = state.data?.clearance;
    if (!c) return;
    const el = $('#promoTimer');
    const left = Date.parse(c.end) - Date.now();
    if (left <= 0) { el.textContent = '종료'; return; }
    const totalMin = Math.floor(left / 60000);
    const days = Math.floor(totalMin / 1440);
    const hours = Math.floor((totalMin % 1440) / 60);
    const mins = totalMin % 60;
    el.textContent = days > 0 ? days + '일 ' + hours + '시간' : hours + '시간 ' + mins + '분';
  }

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

  function renderPerf(d) {
    const p = d.performance;
    $('#perfNote').textContent = p.note;
    const box = $('#perfList');
    box.textContent = '';
    ['naver', 'coupang'].forEach((key) => {
      const ch = p[key];
      if (!ch) return;
      const row = document.createElement('div');
      row.className = 'perf__row';
      const title = document.createElement('p');
      title.className = 'perf__title';
      title.textContent = ch.title;
      const table = document.createElement('div');
      table.className = 'perf__table';
      ch.rows.forEach((r) => {
        const line = document.createElement('div');
        line.className = 'perf__line';
        const l = document.createElement('span');
        l.textContent = r.label;
        const v = document.createElement('b');
        v.textContent = r.value;
        line.append(l, v);
        table.appendChild(line);
      });
      row.append(title, table);
      box.appendChild(row);
    });
    if (p.today) {
      const t = document.createElement('p');
      t.className = 'perf__today';
      t.textContent = p.today;
      box.appendChild(t);
    }
  }

  /* ── 계산기 ───────────────────────────── */
  function initCalc(d) {
    const cfg = d.calculator;
    const store = readLS(LS_CALC, {});
    const today = todayKey();
    const saved = store[today] || {};
    state.calc = {
      naverCount: saved.naverCount || '',
      naverAmount: saved.naverAmount || '',
      coupangCount: saved.coupangCount || '',
      coupangAmount: saved.coupangAmount || '',
      boxCount: saved.boxCount || ''
    };
    state.boxFee = cfg.boxFee;

    const naver = cfg.channels.find((c) => c.id === 'naver');
    const coupang = cfg.channels.find((c) => c.id === 'coupang');

    $('#calcNaverName').textContent = naver.name;
    $('#calcNaverFee').textContent = '수수료 ' + naver.feeLabel;
    $('#calcCoupangName').textContent = coupang.name;
    $('#calcCoupangFee').textContent = '수수료 ' + coupang.feeLabel;
    $('#calcBoxFee').textContent = '박스당 ' + num(cfg.boxFee) + '원';
    $('#boxFeeNote').textContent = cfg.boxFeeNote;
    $('#costNote').textContent = cfg.costNote;
    $('#calcDate').textContent = koreanDate() + ' 기록';

    const fields = [
      ['naverCount', 'count'],
      ['naverAmount', 'amount'],
      ['coupangCount', 'count'],
      ['coupangAmount', 'amount'],
      ['boxCount', 'count']
    ];
    fields.forEach(([id, kind]) => {
      const el = document.getElementById(id);
      el.value = state.calc[id] ? (kind === 'amount' ? num(state.calc[id]) : state.calc[id]) : '';
      el.oninput = () => {
        const raw = digits(el.value);
        state.calc[id] = raw;
        if (kind === 'amount') {
          const atEnd = el.selectionStart === el.value.length;
          el.value = raw ? num(raw) : '';
          if (atEnd) moveCaretToEnd(el);
        }
        persistCalc();
        computeCalc();
      };
      el.onfocus = () => setTimeout(() => moveCaretToEnd(el), 0);
    });

    const resetBtn = $('#calcReset');
    resetBtn.onclick = () => {
      const now = Date.now();
      if (now - state.resetArm > 3500) {
        state.resetArm = now;
        resetBtn.textContent = '한 번 더 누르면 지워요';
        setTimeout(() => { resetBtn.textContent = '오늘 기록 지우기'; }, 3500);
        return;
      }
      state.resetArm = 0;
      state.calc = { naverCount: '', naverAmount: '', coupangCount: '', coupangAmount: '', boxCount: '' };
      fields.forEach(([id, kind]) => {
        const el = document.getElementById(id);
        el.value = '';
        el.dataset.kind = kind;
      });
      const all = readLS(LS_CALC, {});
      delete all[today];
      writeLS(LS_CALC, all);
      resetBtn.textContent = '오늘 기록 지우기';
      computeCalc();
      toast('오늘 기록을 지웠어요');
    };

    computeCalc();
    $('#calcSaved').textContent = Object.values(state.calc).some(Boolean) ? '자동 저장됨 · ' + koreanDate() : '입력하면 자동 저장';
  }

  let persistTimer = 0;
  function moveCaretToEnd(el) {
    try { el.setSelectionRange(el.value.length, el.value.length); } catch { /* number 입력은 지원 안 함 */ }
  }
  function persistCalc() {
    $('#calcSaved').textContent = '저장 중…';
    clearTimeout(persistTimer);
    persistTimer = setTimeout(() => {
      const all = readLS(LS_CALC, {});
      all[todayKey()] = state.calc;
      // 오래된 기록은 35일치만 남깁니다.
      const cutoff = new Date(Date.now() - 35 * 86400000);
      const cutoffKey = new Intl.DateTimeFormat('en-CA', { timeZone: KST, year: 'numeric', month: '2-digit', day: '2-digit' }).format(cutoff);
      Object.keys(all).forEach((k) => { if (k < cutoffKey) delete all[k]; });
      writeLS(LS_CALC, all);
      $('#calcSaved').textContent = '자동 저장됨 · ' + koreanDate();
    }, 220);
  }

  function computeCalc() {
    const c = state.calc || {};
    const cfg = state.data?.calculator;
    if (!cfg) return;
    const naverRate = cfg.channels.find((x) => x.id === 'naver').feeRate;
    const coupangRate = cfg.channels.find((x) => x.id === 'coupang').feeRate;

    const revenue = Number(c.naverAmount || 0) + Number(c.coupangAmount || 0);
    const fee = Number(c.naverAmount || 0) * naverRate + Number(c.coupangAmount || 0) * coupangRate;
    const box = Number(c.boxCount || 0) * cfg.boxFee;
    const net = revenue - fee - box;

    $('#sumRevenue').textContent = won(Math.round(revenue));
    $('#sumFee').textContent = '-' + won(Math.round(fee));
    $('#sumBox').textContent = '-' + won(Math.round(box));
    const netEl = $('#sumNet');
    if (netEl) {
      netEl.textContent = won(Math.round(net));
      netEl.style.color = net < 0 ? '#ffb4ab' : '';
    }
    const mini = $('#calcMiniNet');
    if (mini) {
      mini.textContent = won(Math.round(net));
      mini.style.color = net < 0 ? '#ffb4ab' : '';
    }
  }

  /* ── 재고 ─────────────────────────────── */
  function renderStock(d) {
    const box = $('#stockList');
    box.textContent = '';
    const groups = [
      ['urgent', '🔴'],
      ['holding', '🟡'],
      ['made', '🟢']
    ];
    groups.forEach(([key, icon]) => {
      const g = d.stock[key];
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

        const notes = [p.priceNote, p.costNote, p.marginNote].filter(Boolean);        const note = document.createElement('p');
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
    $('#calcMini').hidden = tab !== 'calc';
    window.scrollTo({ top: 0, behavior: 'smooth' });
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

    document.querySelectorAll('.tabbar__btn').forEach((b) => {
      b.addEventListener('click', () => switchTab(b.dataset.tab));
    });

    document.addEventListener('visibilitychange', () => {
      if (document.hidden) {
        state.hiddenAt = Date.now();
      } else if (state.data && state.hiddenAt && Date.now() - state.hiddenAt > AUTO_LOCK_MS) {
        lockApp();
      }
    });

    setInterval(() => { if (state.data) tickPromo(); }, 30000);

    if ('serviceWorker' in navigator && location.protocol === 'https:') {
      window.addEventListener('load', () => {
        navigator.serviceWorker.register('sw.js').catch(() => {});
      });
    }
  }

  bind();
  paintDots();
  $('#tab-today').hidden = false;

  // file:// 이나 http:// 에서는 Web Crypto 가 막힙니다.
  if (!window.isSecureContext || !window.crypto?.subtle) {
    $('#lockSub').textContent = '보안 연결(https)에서만 열 수 있어요';
    setLockMessage('이 주소는 암호화를 풀 수 없어요. GitHub Pages 같은 https 주소로 열어 주세요.');
    document.querySelectorAll('.key').forEach((b) => { b.disabled = true; });
  }
})();
