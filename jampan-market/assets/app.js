/* 좌판장터 프론트엔드 (의존성 없음)
   ────────────────────────────────────────────
   · 비회원: 카테고리별 좌판 조회 · 검색 · 상점 입장(새 탭) · 신고
   · 사업자: 좌판 등록·수정·삭제 + 카테고리 자동 분류
   · 개인: 휴대폰 가입 후 좌판 둘러보기
   · 관리자: PIN 으로 신고 목록 확인 · 좌판 삭제/복구
*/
(function () {
  'use strict';

  const CFG = window.JAMPAN_CONFIG || {};
  const params = new URLSearchParams(location.search);

  const LS_TOKEN = 'jampan.token';
  const LS_API = 'jampan.apiBase';

  function resolveApiBase() {
    const fromQuery = params.get('api');
    if (fromQuery) {
      try { localStorage.setItem(LS_API, fromQuery); } catch (e) {}
      return fromQuery.replace(/\/+$/, '');
    }
    let stored = '';
    try { stored = localStorage.getItem(LS_API) || ''; } catch (e) {}
    return (stored || CFG.API_BASE || '').replace(/\/+$/, '');
  }

  const API_BASE = resolveApiBase();

  const state = {
    token: null,
    user: null,
    meta: null,
    stalls: [],
    total: 0,
    category: 'all',
    sort: 'new',
    q: '',
    offline: false,
    loading: false,
    adminPin: '',
    reportReason: 'scam',
  };

  // ── 작은 도우미 ──────────────────────────────
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(v) {
    return String(v == null ? '' : v)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function safeUrl(u) {
    const s = String(u || '').trim();
    return /^https?:\/\//i.test(s) ? s : '';
  }

  function hostOf(u) {
    try { return new URL(/^https?:\/\//i.test(u) ? u : 'https://' + u).hostname.toLowerCase(); }
    catch (e) { return ''; }
  }

  function allowedDomains() {
    return (state.meta && state.meta.allowed_domains) || [];
  }

  function domainAllowed(u) {
    const h = hostOf(u);
    if (!h) return false;
    return allowedDomains().some((d) => h === d || h.endsWith('.' + d));
  }

  function fmtWhen(iso) {
    const d = new Date(iso);
    if (isNaN(d.getTime())) return '';
    const diff = (Date.now() - d.getTime()) / 1000;
    if (diff < 60) return '방금 등록';
    if (diff < 3600) return Math.floor(diff / 60) + '분 전';
    if (diff < 86400) return Math.floor(diff / 3600) + '시간 전';
    if (diff < 86400 * 7) return Math.floor(diff / 86400) + '일 전';
    const kst = new Date(d.getTime() + 9 * 3600 * 1000);
    return (kst.getUTCMonth() + 1) + '월 ' + kst.getUTCDate() + '일';
  }

  function toast(msg, kind) {
    const wrap = $('#toastWrap');
    const el = document.createElement('div');
    el.className = 'toast ' + (kind || 'info');
    el.textContent = msg;
    wrap.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; el.style.transition = 'opacity .25s'; }, 2600);
    setTimeout(() => el.remove(), 2950);
  }

  // 카카오/네이버 등에서 흔한 키워드로 카테고리 추천 (서버와 같은 규칙의 축약판)
  const CAT_WORDS = [
    ['camping', ['캠핑', '차박', '화로', '그리들', '버너', '텐트', '랜턴', '코펠', '방풍', '가스', '워머', '낚시']],
    ['craft', ['공방', '수제', '가죽', '앞치마', '원목', '도자기', '핸드메이드', '각인', '자수']],
    ['living', ['방한', '커튼', '문풍지', '귀마개', '토시', '러그', '이불', '담요', '주방', '수납', '욕실']],
    ['sports', ['고글', '자전거', '등산', '헬스', '요가', '운동', '골프', '스포츠']],
    ['food', ['식품', '간식', '닭갈비', '과일', '커피', '김치', '정육', '수산']],
    ['fashion', ['의류', '원피스', '티셔츠', '바지', '패딩', '신발', '가방']],
    ['beauty', ['화장품', '스킨', '로션', '세럼', '쿠션', '향수', '뷰티']],
    ['digital', ['가전', '충전', '케이블', '이어폰', '키보드', '모니터']],
    ['kids', ['아동', '유아', '키즈', '백팩', '장난감', '기저귀']],
    ['pet', ['반려', '강아지', '고양이', '펫', '사료']],
    ['hobby', ['도서', '그림', '미술', '악기', '보드게임', '취미']],
  ];

  function suggestCategory(text) {
    const low = String(text || '').toLowerCase();
    for (const [cat, words] of CAT_WORDS) {
      if (words.some((w) => low.includes(w))) return cat;
    }
    return 'etc';
  }

  function categoryLabel(id) {
    const found = (state.meta && state.meta.categories || []).find((c) => c.id === id);
    return found ? found.label : '기타';
  }

  function categoryEmoji(id) {
    const found = (state.meta && state.meta.categories || []).find((c) => c.id === id);
    return found ? found.emoji : '📦';
  }

  // ── API ──────────────────────────────────────
  async function api(path, opts) {
    const o = opts || {};
    const method = o.method || 'GET';
    if (state.offline && method !== 'GET') {
      const err = new Error('서버 설치 전입니다. 오라클 서버에서 install.sh 를 먼저 실행해 주세요.');
      err.offline = true;
      throw err;
    }
    const headers = {};
    if (o.body !== undefined) headers['Content-Type'] = 'application/json';
    if (state.token) headers['Authorization'] = 'Bearer ' + state.token;
    if (o.adminPin) headers['X-Admin-Pin'] = o.adminPin;

    let res;
    try {
      res = await fetch(API_BASE + path, {
        method: method,
        headers,
        body: o.body !== undefined ? JSON.stringify(o.body) : undefined,
        cache: 'no-store',
      });
    } catch (e) {
      const err = new Error('서버에 연결하지 못했습니다.');
      err.network = true;
      throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (e) { /* empty body */ }
    if (!res.ok) {
      let msg = (data && (data.detail || data.message)) || ('요청에 실패했습니다. (' + res.status + ')');
      if (Array.isArray(msg)) msg = msg.map((m) => m.msg || JSON.stringify(m)).join(' / ');
      const err = new Error(msg);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  // ── 초기 데이터 ──────────────────────────────
  async function loadMeta() {
    try {
      state.meta = await api('/api/meta', {});
      state.offline = false;
    } catch (e) {
      state.offline = true;
      state.offlineReason = e.status ? ('HTTP ' + e.status) : '연결 실패';
      state.meta = {
        categories: [
          { id: 'camping', label: '캠핑/아웃도어', emoji: '⛺', count: 2 },
          { id: 'craft', label: '공방/수제', emoji: '🪵', count: 2 },
          { id: 'living', label: '생활/방한', emoji: '🧣', count: 1 },
          { id: 'sports', label: '스포츠/레저', emoji: '🎣', count: 1 },
          { id: 'food', label: '식품/간식', emoji: '🍱', count: 0 },
          { id: 'fashion', label: '패션/의류', emoji: '👕', count: 0 },
          { id: 'beauty', label: '뷰티/화장품', emoji: '💄', count: 0 },
          { id: 'digital', label: '디지털/가전', emoji: '🔌', count: 0 },
          { id: 'kids', label: '유아/아동', emoji: '🧸', count: 0 },
          { id: 'pet', label: '반려동물', emoji: '🐾', count: 0 },
          { id: 'hobby', label: '도서/취미', emoji: '🎨', count: 0 },
          { id: 'etc', label: '기타', emoji: '📦', count: 0 },
        ],
        allowed_domains: [
          'smartstore.naver.com', 'brand.naver.com', 'coupang.com', 'link.coupang.com',
          '11st.co.kr', 'gmarket.co.kr', 'auction.co.kr', 'ssg.com', 'idus.com', 'kakao.com',
        ],
        report_reasons: [
          { id: 'scam', label: '사기·먹튀 의심' },
          { id: 'spam', label: '스팸·광고 도배' },
          { id: 'illegal', label: '불법·부적절 링크' },
          { id: 'other', label: '기타' },
        ],
        report_hide_threshold: 3,
      };
    }
    renderCats();
  }

  async function loadStats() {
    try {
      const s = await api('/api/stats', {});
      $('#statStalls').textContent = s.stalls;
      $('#statShops').textContent = s.businesses;
      $('#statToday').textContent = s.new_today;
      $('#apiState').textContent = '서버 연결됨';
    } catch (e) {
      $('#statStalls').textContent = '6';
      $('#statShops').textContent = '1';
      $('#statToday').textContent = '-';
      $('#apiState').textContent = '서버 대기 중';
    }
  }

  async function loadStalls() {
    if (state.loading) return;
    state.loading = true;
    renderSkeleton();
    try {
      const qs = new URLSearchParams();
      if (state.category !== 'all') qs.set('category', state.category);
      if (state.q) qs.set('q', state.q);
      qs.set('sort', state.sort);
      const data = await api('/api/stalls?' + qs.toString(), {});
      state.stalls = data.items || [];
      state.total = data.total || 0;
      const wasOffline = state.offline;
      state.offline = false;
      hideNotice();
      renderStalls();
      if (wasOffline) loadMeta().then(renderCats);
    } catch (e) {
      const serverDown = e.network || [404, 502, 503, 504].includes(e.status);
      if (state.offline || serverDown) {
        state.offline = true;
        state.stalls = offlinePreview();
        state.total = state.stalls.length;
        showNotice(
          '<b>서버 연결 전 미리보기</b> — 지금 보이는 좌판은 예시입니다. ' +
          '회원가입·좌판 등록은 서버 설치(<code>install.sh</code>)가 끝나면 바로 사용할 수 있습니다.',
          'warn'
        );
        renderStalls();
      } else {
        toast(e.message, 'err');
        state.stalls = [];
        state.total = 0;
        renderStalls();
      }
    } finally {
      state.loading = false;
      $$('.skel').forEach((n) => n.remove());
    }
  }

  function offlinePreview() {
    const S = [
      ['craft', '충주 수제 캥거루 가죽 부탄가스 워머, 감성 캠핑 소품 13,900원', 'https://smartstore.naver.com/rubycherrypapa/products/13895626283'],
      ['camping', '뉴질랜드 리얼 양털 러그 90x90 — 겨울 캠핑 감성 49,000원', 'https://smartstore.naver.com/rubycherrypapa/products/13895614242'],
      ['craft', '충주 가죽공방 수제 소가죽 앞치마, 이니셜 각인 가능', 'https://smartstore.naver.com/rubycherrypapa/products/13895634018'],
      ['sports', '방한 자전거·러닝 스포츠 고글 1+1 특가 11,900원', 'https://smartstore.naver.com/rubycherrypapa/products/13762100339'],
      ['camping', '스텐 캠핑컵 4P 세트 + 파우치, 당일 출고', 'https://smartstore.naver.com/rubycherrypapa/products/13762083723'],
      ['living', '현관 자석 방풍커튼 90x210, 외풍 꽉 잡는 겨울 필수품', 'https://smartstore.naver.com/rubycherrypapa/products/13891490231'],
    ];
    return S.map((s, i) => ({
      id: -(i + 1), category: s[0], category_label: categoryLabel(s[0]),
      shout: s[1], url: s[2], platform: '스마트스토어', shop: 'RCJ 루체파파',
      shop_kind: 'system', biz_status: 'seed', clicks: 0, hidden: false,
      report_count: 0, created_at: new Date().toISOString(), mine: false, preview: true,
    })).filter((s) => state.category === 'all' || s.category === state.category)
      .filter((s) => !state.q || (s.shout + s.shop).includes(state.q));
  }

  // ── 렌더 ─────────────────────────────────────
  function renderCats() {
    const rail = $('#catRail');
    const cats = state.meta.categories || [];
    const total = cats.reduce((a, c) => a + (c.count || 0), 0);
    let html = '<button class="cat' + (state.category === 'all' ? ' is-on' : '') + '" data-cat="all">' +
      '🏷️ 전체 <span class="n">' + total + '</span></button>';
    html += cats.map((c) =>
      '<button class="cat' + (state.category === c.id ? ' is-on' : '') + '" data-cat="' + esc(c.id) + '">' +
      esc(c.emoji) + ' ' + esc(c.label) + ' <span class="n">' + (c.count || 0) + '</span></button>'
    ).join('');
    rail.innerHTML = html;
    $$('.cat', rail).forEach((b) => {
      b.onclick = () => {
        state.category = b.dataset.cat;
        renderCats();
        loadStalls();
        window.scrollTo({ top: Math.max(0, rail.offsetTop - 70), behavior: 'smooth' });
      };
    });
  }

  function renderSkeleton() {
    const grid = $('#stallGrid');
    if (state.stalls.length) return;
    grid.innerHTML = Array.from({ length: 6 }).map(() => '<div class="skel"></div>').join('');
    $('#emptyState').hidden = true;
  }

  function badgeHtml(s) {
    if (s.shop_kind === 'system') return '<span class="badge badge-seed">운영자 예시</span>';
    if (s.biz_status === 'verified') return '<span class="badge badge-ok">✔ 국세청 확인</span>';
    if (s.biz_status === 'format_ok') return '<span class="badge badge-wait">✔ 사업자번호 확인</span>';
    return '<span class="badge badge-wait">확인 대기</span>';
  }

  function stallCard(s) {
    const url = safeUrl(s.url);
    const cls = ['stall'];
    if (s.mine) cls.push('is-mine');
    if (s.hidden) cls.push('is-hidden');
    const rep = s.report_count > 0
      ? '<span class="flagreport">🚨 신고 ' + s.report_count + '</span><span>·</span>'
      : '';
    const hiddenTag = s.hidden ? '<span class="chip" style="color:#ffb3a6;border-color:#7a3a30">숨김</span>' : '';
    return (
      '<article class="' + cls.join(' ') + '" data-id="' + s.id + '">' +
        '<div class="stall-body">' +
          '<div class="stall-top">' +
            '<div>' +
              '<div class="shop-line"><span class="shop-name">' + esc(s.shop) + '</span>' + badgeHtml(s) + hiddenTag + '</div>' +
            '</div>' +
            '<span class="chip">' + esc(categoryEmoji(s.category)) + ' ' + esc(s.category_label || categoryLabel(s.category)) + '</span>' +
          '</div>' +
          '<p class="shout">' + esc(s.shout) + '</p>' +
          '<div class="stall-meta">' +
            '<span class="platform">' + esc(s.platform || hostOf(s.url)) + '</span><span>·</span>' +
            '<span>' + esc(fmtWhen(s.created_at)) + '</span><span>·</span>' +
            rep +
            '<span>👣 ' + (s.clicks || 0) + '</span>' +
          '</div>' +
        '</div>' +
        '<div class="stall-foot">' +
          '<button class="report-btn" data-report="' + s.id + '" title="신고하기">🚨 신고</button>' +
          (url
            ? '<a class="enter" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer" data-track="' + s.id + '">상점 입장 →</a>'
            : '<span class="enter" style="opacity:.5;cursor:not-allowed">링크 확인 필요</span>') +
        '</div>' +
      '</article>'
    );
  }

  function renderStalls() {
    const grid = $('#stallGrid');
    const items = state.stalls;
    $$('.skel', grid).forEach((n) => n.remove());
    grid.innerHTML = items.map(stallCard).join('');
    $('#emptyState').hidden = items.length > 0;
    $('#listTitle').textContent =
      (state.category === 'all' ? '전체 좌판' : categoryEmoji(state.category) + ' ' + categoryLabel(state.category)) +
      (state.q ? ' · "' + state.q + '"' : '');
    $('#listCount').textContent = items.length ? items.length + '개' : '';

    $$('[data-track]', grid).forEach((a) => {
      a.addEventListener('click', () => trackClick(a.dataset.track));
    });
    $$('[data-report]', grid).forEach((b) => {
      b.addEventListener('click', () => openReport(b.dataset.report));
    });
  }

  function trackClick(id) {
    if (!id || Number(id) < 0) return;
    try {
      if (navigator.sendBeacon) {
        navigator.sendBeacon(API_BASE + '/api/stalls/' + id + '/click');
      } else {
        fetch(API_BASE + '/api/stalls/' + id + '/click', { method: 'POST', keepalive: true }).catch(() => {});
      }
    } catch (e) { /* 집계 실패는 무시 */ }
  }

  function showNotice(html, kind) {
    const b = $('#noticeBanner');
    b.className = 'banner' + (kind ? ' is-' + kind : '');
    $('#noticeText').innerHTML = html;
    b.hidden = false;
  }
  function hideNotice() { $('#noticeBanner').hidden = true; }

  // ── 로그인 상태 ──────────────────────────────
  function renderAuthArea() {
    const u = state.user;
    const isBiz = !!(u && u.kind === 'business');
    $('#loginBtn').hidden = !!u;
    $('#whoBox').hidden = !u;
    $('#newStallBtn').hidden = !isBiz;
    $('#myStallsBtn').hidden = !isBiz;
    if (u) {
      $('#whoName').textContent = (isBiz ? '🏪 ' : '🙋 ') + u.name;
      $('#whoName').title = isBiz
        ? (u.biz_detail || '사업자 회원')
        : '개인 회원';
    }
    if (!isBiz) $('#myArea').hidden = true;
  }

  async function loadMe() {
    try {
      const t = localStorage.getItem(LS_TOKEN);
      if (!t) { state.token = null; state.user = null; return; }
      state.token = t;
      const data = await api('/api/auth/me', {});
      if (data.user) {
        state.user = data.user;
      } else {
        state.token = null; state.user = null;
        localStorage.removeItem(LS_TOKEN);
      }
    } catch (e) {
      if (e.status === 401) { state.token = null; state.user = null; localStorage.removeItem(LS_TOKEN); }
    }
  }

  async function loadMine() {
    if (!state.user || state.user.kind !== 'business') { $('#myArea').hidden = true; return; }
    try {
      const data = await api('/api/me/stalls', {});
      const items = data.items || [];
      $('#myArea').hidden = false;
      $('#myHint').innerHTML = '총 ' + items.length + '개 · 좌판은 계정당 ' +
        (state.meta ? state.meta.max_stalls_per_user || 30 : 30) + '개까지 올릴 수 있습니다. ' +
        '신고가 3건 쌓이면 자동으로 숨겨지고, 수정하면 다시 노출됩니다.';
      $('#myList').innerHTML = items.map(myRow).join('') ||
        '<p class="muted small">아직 올린 좌판이 없습니다. “＋ 새 좌판”으로 첫 좌판을 열어 보세요.</p>';
      $$('[data-edit]').forEach((b) => {
        b.onclick = () => openStallForm(items.find((s) => String(s.id) === b.dataset.edit));
      });
      $$('[data-del]').forEach((b) => {
        b.onclick = () => confirmDelete(items.find((s) => String(s.id) === b.dataset.del));
      });
    } catch (e) {
      $('#myArea').hidden = false;
      $('#myList').innerHTML = '<p class="muted small">' + esc(e.message) + '</p>';
    }
  }

  function myRow(s) {
    return (
      '<div class="my-row' + (s.hidden ? ' is-hidden' : '') + '">' +
        '<div class="info">' +
          '<div class="t">' + esc(s.shout) + '</div>' +
          '<div class="m">' + esc(s.category_label) + ' · ' + esc(s.platform || '') + ' · 👣 ' + s.clicks +
            (s.hidden ? ' · <b style="color:#ffb3a6">신고 누적으로 숨김</b>' : '') +
            (s.report_count ? ' · 신고 ' + s.report_count + '건' : '') +
          '</div>' +
          '<div class="m">' + esc(s.url) + '</div>' +
        '</div>' +
        '<div class="acts">' +
          '<a class="btn btn-ghost btn-sm" href="' + esc(safeUrl(s.url)) + '" target="_blank" rel="noopener noreferrer">보기</a>' +
          '<button class="btn btn-ghost btn-sm" data-edit="' + s.id + '">수정</button>' +
          '<button class="btn btn-danger btn-sm" data-del="' + s.id + '">삭제</button>' +
        '</div>' +
      '</div>'
    );
  }

  // ── 모달 ─────────────────────────────────────
  function openModal(title, bodyHtml, onMount) {
    $('#modalTitle').textContent = title;
    $('#modalBody').innerHTML = bodyHtml;
    $('#modalRoot').hidden = false;
    document.body.style.overflow = 'hidden';
    if (onMount) onMount($('#modalBody'));
  }

  function closeModal() {
    $('#modalRoot').hidden = true;
    document.body.style.overflow = '';
  }

  document.addEventListener('click', (e) => {
    if (e.target.dataset && e.target.dataset.close) closeModal();
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !$('#modalRoot').hidden) closeModal();
  });

  // ── 가입 / 로그인 ────────────────────────────
  function openAuth(kind, mode) {
    kind = kind || 'business';
    mode = mode || 'register';
    const body =
      '<div class="tabs" id="kindTabs">' +
        '<button class="tab' + (kind === 'business' ? ' is-on' : '') + '" data-kind="business">🏪 사업자</button>' +
        '<button class="tab' + (kind === 'personal' ? ' is-on' : '') + '" data-kind="personal">🙋 개인 고객</button>' +
      '</div>' +
      '<div class="tabs sub" id="modeTabs">' +
        '<button class="tab' + (mode === 'register' ? ' is-on' : '') + '" data-mode="register">가입</button>' +
        '<button class="tab' + (mode === 'login' ? ' is-on' : '') + '" data-mode="login">로그인</button>' +
      '</div>' +
      '<div id="authForm"></div>';

    openModal(mode === 'login' ? '로그인' : '좌판 열기', body, (root) => {
      const renderForm = () => {
        const isBiz = kind === 'business';
        const isReg = mode === 'register';
        let html = '<div id="authMsg"></div>';
        html += '<form id="authF" novalidate>';
        if (isBiz) {
          if (isReg) {
            html +=
              '<div class="field"><label for="fShop">상호명</label>' +
              '<input id="fShop" name="shop_name" maxlength="40" placeholder="예) RCJ 루체파파" autocomplete="organization"></div>' +
              '<div class="field"><label for="fBiz">사업자등록번호 (10자리)</label>' +
              '<input id="fBiz" name="biz_no" inputmode="numeric" maxlength="12" placeholder="123-45-67891" autocomplete="off">' +
              '<div class="hint" id="bizHint">국세청 사업자 상태조회로 확인합니다. 숫자만 넣어도 됩니다.</div></div>';
          } else {
            html +=
              '<div class="field"><label for="fBiz">사업자등록번호</label>' +
              '<input id="fBiz" name="biz_no" inputmode="numeric" maxlength="12" placeholder="123-45-67891" autocomplete="username"></div>';
          }
        } else {
          if (isReg) {
            html +=
              '<div class="field"><label for="fName">표시 이름 (선택)</label>' +
              '<input id="fName" name="shop_name" maxlength="20" placeholder="예) 캠핑러버" autocomplete="nickname"></div>';
          }
          html +=
            '<div class="field"><label for="fPhone">휴대폰 번호</label>' +
            '<input id="fPhone" name="phone" inputmode="tel" maxlength="18" placeholder="010-1234-5678" autocomplete="tel"></div>';
        }
        html +=
          '<div class="field"><label for="fPw">비밀번호 ' + (isReg ? '(6자 이상)' : '') + '</label>' +
          '<input id="fPw" name="password" type="password" maxlength="128" ' +
          (isReg ? 'autocomplete="new-password"' : 'autocomplete="current-password"') + ' placeholder="••••••"></div>';
        if (isReg) {
          html +=
            '<div class="field"><label for="fPw2">비밀번호 확인</label>' +
            '<input id="fPw2" name="password2" type="password" maxlength="128" autocomplete="new-password" placeholder="••••••"></div>';
        }
        html += '<button class="btn btn-primary btn-block" id="authSubmit" type="submit">' +
          (isReg ? (isBiz ? '사업자 인증하고 좌판 열기' : '가입하고 둘러보기') : '로그인') + '</button>';
        html += '</form>';
        html += '<p class="switcher">' + (isReg ? '이미 계정이 있으신가요? ' : '처음이신가요? ') +
          '<button type="button" id="switchMode">' + (isReg ? '로그인' : '가입하기') + '</button></p>';
        if (isBiz && isReg) {
          html += '<p class="switcher muted small">사업자 인증: 국세청 사업자 상태조회 + 사업자번호 체크섬 검증</p>';
        }

        root.querySelector('#authForm').innerHTML = html;

        root.querySelectorAll('#kindTabs .tab').forEach((t) => {
          t.onclick = () => { kind = t.dataset.kind; openAuth(kind, mode); };
        });
        root.querySelectorAll('#modeTabs .tab').forEach((t) => {
          t.onclick = () => { mode = t.dataset.mode; openAuth(kind, mode); };
        });
        root.querySelector('#switchMode').onclick = () => {
          mode = mode === 'register' ? 'login' : 'register';
          openAuth(kind, mode);
        };

        const form = root.querySelector('#authF');
        const msg = root.querySelector('#authMsg');
        const bizInput = root.querySelector('#fBiz');
        if (bizInput && mode === 'register') {
          let timer = null;
          bizInput.addEventListener('input', () => {
            const digits = bizInput.value.replace(/\D/g, '');
            const hint = root.querySelector('#bizHint');
            if (digits.length === 10) {
              clearTimeout(timer);
              timer = setTimeout(async () => {
                try {
                  const r = await api('/api/biz/check', { method: 'POST', body: { biz_no: digits } });
                  hint.innerHTML = r.ok
                    ? '✔ ' + esc(r.detail)
                    : '✖ ' + esc(r.detail);
                  hint.style.color = r.ok ? 'var(--green)' : 'var(--red)';
                } catch (e) { /* 무시 */ }
              }, 350);
            } else if (hint) {
              hint.textContent = '국세청 사업자 상태조회로 확인합니다. 숫자만 넣어도 됩니다.';
              hint.style.color = '';
            }
          });
        }

        form.onsubmit = async (ev) => {
          ev.preventDefault();
          msg.innerHTML = '';
          const fd = new FormData(form);
          const pw = String(fd.get('password') || '');
          if (mode === 'register' && pw !== String(fd.get('password2') || '')) {
            msg.innerHTML = '<div class="form-msg err">비밀번호 확인이 일치하지 않습니다.</div>';
            return;
          }
          const payload = { kind: kind, password: pw };
          if (kind === 'business') {
            payload.biz_no = String(fd.get('biz_no') || '');
            if (mode === 'register') payload.shop_name = String(fd.get('shop_name') || '');
          } else {
            payload.phone = String(fd.get('phone') || '');
            if (mode === 'register') payload.shop_name = String(fd.get('shop_name') || '');
          }
          const btn = root.querySelector('#authSubmit');
          btn.disabled = true;
          btn.textContent = '처리 중…';
          try {
            const path = mode === 'register' ? '/api/auth/register' : '/api/auth/login';
            const data = await api(path, { method: 'POST', body: payload });
            state.token = data.token;
            state.user = data.user;
            localStorage.setItem(LS_TOKEN, data.token);
            closeModal();
            renderAuthArea();
            toast(mode === 'register' ? '가입 완료! 좌판을 열어 보세요.' : '로그인했습니다.', 'ok');
            if (state.user.kind === 'business') {
              await loadMine();
              if (mode === 'register') openStallForm(null);
            }
            await loadStalls();
          } catch (e) {
            msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
            btn.disabled = false;
            btn.textContent = mode === 'register' ? '다시 시도' : '로그인';
          }
        };
      };
      renderForm();
    });
  }

  // ── 좌판 등록 / 수정 ─────────────────────────
  function openStallForm(stall) {
    if (!state.user || state.user.kind !== 'business') {
      openAuth('business', 'login');
      return;
    }
    const editing = !!stall;
    const cats = (state.meta && state.meta.categories) || [];
    const body =
      '<div id="stallMsg"></div>' +
      '<form id="stallF" novalidate>' +
        '<div class="field">' +
          '<label for="sCat">카테고리</label>' +
          '<select id="sCat">' +
            '<option value="">자동 분류 (문구·링크로 알아서)</option>' +
            cats.map((c) => '<option value="' + esc(c.id) + '"' +
              (stall && stall.category === c.id ? ' selected' : '') + '>' +
              esc(c.emoji) + ' ' + esc(c.label) + '</option>').join('') +
          '</select>' +
          '<div class="hint" id="sCatHint">고르지 않으면 홍보 문구와 링크를 보고 자동으로 분류합니다.</div>' +
        '</div>' +
        '<div class="field">' +
          '<label for="sShout">한 줄 홍보 문구 <span class="counter"><span id="shoutLen">0</span>/80</span></label>' +
          '<textarea id="sShout" maxlength="80" placeholder="예) 충주 수제 캥거루 가죽 워머, 겨울 캠핑 필수템 13,900원">' +
            (stall ? esc(stall.shout) : '') + '</textarea>' +
        '</div>' +
        '<div class="field">' +
          '<label for="sUrl">스토어 링크</label>' +
          '<input id="sUrl" placeholder="https://smartstore.naver.com/내스토어/products/123" ' +
            'value="' + (stall ? esc(stall.url) : '') + '" autocomplete="off">' +
          '<div class="hint" id="sUrlHint">검증된 주요 쇼핑몰 링크만 등록할 수 있습니다.</div>' +
          '<div class="domain-list">' +
            ['스마트스토어', '쿠팡', '11번가', 'G마켓', '옥션', 'SSG', 'IDUS', '카카오쇼핑'].map((n) => '<span>' + n + '</span>').join('') +
          '</div>' +
        '</div>' +
        '<button class="btn btn-primary btn-block" id="stallSubmit" type="submit">' +
          (editing ? '좌판 수정 저장' : '좌판 올리기') + '</button>' +
      '</form>';

    openModal(editing ? '좌판 수정' : '좌판 올리기', body, (root) => {
      const shout = root.querySelector('#sShout');
      const url = root.querySelector('#sUrl');
      const cat = root.querySelector('#sCat');
      const catHint = root.querySelector('#sCatHint');
      const urlHint = root.querySelector('#sUrlHint');
      const len = root.querySelector('#shoutLen');
      const msg = root.querySelector('#stallMsg');

      const syncLen = () => { len.textContent = shout.value.length; };
      syncLen();
      shout.addEventListener('input', () => { syncLen(); catHint.textContent = autoHint(); });
      url.addEventListener('input', () => {
        catHint.textContent = autoHint();
        const v = url.value.trim();
        if (!v) { urlHint.textContent = '검증된 주요 쇼핑몰 링크만 등록할 수 있습니다.'; urlHint.style.color = ''; return; }
        if (domainAllowed(v)) {
          urlHint.textContent = '✔ 등록 가능한 링크입니다.';
          urlHint.style.color = 'var(--green)';
        } else {
          urlHint.textContent = '✖ ' + (hostOf(v) || '이 주소') + ' 는 등록할 수 없습니다. 아래 쇼핑몰 링크만 허용됩니다.';
          urlHint.style.color = 'var(--red)';
        }
      });

      function autoHint() {
        if (cat.value) return '선택한 카테고리로 저장됩니다.';
        const guess = suggestCategory(shout.value + ' ' + url.value);
        return '자동 분류 예상: ' + categoryEmoji(guess) + ' ' + categoryLabel(guess);
      }
      catHint.textContent = autoHint();

      root.querySelector('#stallF').onsubmit = async (ev) => {
        ev.preventDefault();
        msg.innerHTML = '';
        const v = url.value.trim();
        if (!v) { msg.innerHTML = '<div class="form-msg err">스토어 링크를 입력해 주세요.</div>'; return; }
        if (!domainAllowed(v)) {
          msg.innerHTML = '<div class="form-msg err">허용되지 않은 도메인입니다. 스마트스토어·쿠팡·11번가 등 주요 쇼핑몰 링크만 등록할 수 있습니다.</div>';
          return;
        }
        if (shout.value.trim().length < 2) {
          msg.innerHTML = '<div class="form-msg err">홍보 문구를 2자 이상 적어 주세요.</div>';
          return;
        }
        const btn = root.querySelector('#stallSubmit');
        btn.disabled = true;
        btn.textContent = '저장 중…';
        try {
          const payload = { category: cat.value || null, shout: shout.value.trim(), url: v };
          if (editing) {
            await api('/api/stalls/' + stall.id, { method: 'PATCH', body: payload });
          } else {
            const res = await api('/api/stalls', { method: 'POST', body: payload });
            if (res.auto_category) {
              toast('카테고리 자동 분류: ' + categoryLabel(res.stall.category), 'info');
            }
          }
          closeModal();
          toast(editing ? '좌판을 수정했습니다.' : '좌판을 올렸습니다!', 'ok');
          await Promise.all([loadStalls(), loadMeta(), loadMine(), loadStats()]);
          renderCats();
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
          btn.disabled = false;
          btn.textContent = editing ? '좌판 수정 저장' : '좌판 올리기';
        }
      };
    });
  }

  function confirmDelete(stall) {
    if (!stall) return;
    openModal('좌판 삭제', (
      '<div class="form-msg info">“' + esc(stall.shout) + '” 좌판을 삭제할까요?<br>삭제하면 되돌릴 수 없습니다.</div>' +
      '<div style="display:flex;gap:8px;margin-top:14px">' +
        '<button class="btn btn-ghost btn-block" data-close="1">취소</button>' +
        '<button class="btn btn-danger btn-block" id="delOk">삭제</button>' +
      '</div>'
    ), (root) => {
      root.querySelector('#delOk').onclick = async () => {
        try {
          await api('/api/stalls/' + stall.id, { method: 'DELETE' });
          closeModal();
          toast('좌판을 삭제했습니다.', 'ok');
          await Promise.all([loadStalls(), loadMeta(), loadMine(), loadStats()]);
          renderCats();
        } catch (e) { toast(e.message, 'err'); }
      };
    });
  }

  // ── 신고 ─────────────────────────────────────
  function openReport(stallId) {
    const reasons = (state.meta && state.meta.report_reasons) || [
      { id: 'scam', label: '사기·먹튀 의심' }, { id: 'spam', label: '스팸·광고 도배' },
      { id: 'illegal', label: '불법·부적절 링크' }, { id: 'other', label: '기타' },
    ];
    state.reportReason = 'scam';
    const body =
      '<div id="repMsg"></div>' +
      '<p class="muted small" style="margin-bottom:10px">신고가 ' +
        ((state.meta && state.meta.report_hide_threshold) || 3) +
        '건 쌓이면 이 좌판은 자동으로 숨김 처리됩니다.</p>' +
      '<div class="reasons" id="reasonList">' +
        reasons.map((r) => '<button type="button" class="reason' + (r.id === 'scam' ? ' is-on' : '') +
          '" data-reason="' + esc(r.id) + '"><span class="dot"></span><span class="lbl">' + esc(r.label) + '</span></button>').join('') +
      '</div>' +
      '<div class="field" style="margin-top:13px"><label for="repDetail">자세한 내용 (선택)</label>' +
      '<textarea id="repDetail" maxlength="300" placeholder="예) 입금했는데 물건을 보내지 않고 연락이 끊겼습니다."></textarea></div>' +
      '<button class="btn btn-danger btn-block" id="repSubmit">신고 접수</button>';

    openModal('🚨 좌판 신고', body, (root) => {
      root.querySelectorAll('.reason').forEach((b) => {
        b.onclick = () => {
          state.reportReason = b.dataset.reason;
          root.querySelectorAll('.reason').forEach((x) => x.classList.toggle('is-on', x === b));
        };
      });
      root.querySelector('#repSubmit').onclick = async () => {
        const msg = root.querySelector('#repMsg');
        const btn = root.querySelector('#repSubmit');
        btn.disabled = true;
        btn.textContent = '접수 중…';
        try {
          const res = await api('/api/stalls/' + stallId + '/report', {
            method: 'POST',
            body: { reason: state.reportReason, detail: root.querySelector('#repDetail').value.trim() },
          });
          closeModal();
          toast(res.message || '신고가 접수되었습니다.', 'ok');
          await loadStalls();
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
          btn.disabled = false;
          btn.textContent = '신고 접수';
        }
      };
    });
  }

  // ── 관리자 ──────────────────────────────────
  function openAdmin() {
    if (state.adminPin) return renderAdmin();
    openModal('관리자 모드', (
      '<div class="form-msg info">서버에 설정된 <b>ADMIN_PIN</b> 을 입력해 주세요. 신고 목록 확인과 좌판 삭제·복구를 할 수 있습니다.</div>' +
      '<div class="field"><label for="pin">관리자 PIN</label>' +
      '<input id="pin" type="password" inputmode="numeric" autocomplete="off" placeholder="••••"></div>' +
      '<div id="adminMsg"></div>' +
      '<button class="btn btn-primary btn-block" id="pinOk">관리자로 들어가기</button>'
    ), (root) => {
      const go = async () => {
        const pin = root.querySelector('#pin').value.trim();
        const msg = root.querySelector('#adminMsg');
        if (!pin) { msg.innerHTML = '<div class="form-msg err">PIN 을 입력해 주세요.</div>'; return; }
        try {
          await api('/api/admin/login', { method: 'POST', adminPin: pin });
          state.adminPin = pin;
          renderAdmin();
        } catch (e) {
          msg.innerHTML = '<div class="form-msg err">' + esc(e.message) + '</div>';
        }
      };
      root.querySelector('#pinOk').onclick = go;
      root.querySelector('#pin').addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    });
  }

  async function renderAdmin() {
    openModal('관리자 모드', '<p class="muted small">신고 목록을 불러오는 중…</p>');
    try {
      const data = await api('/api/admin/reports?status=open', { adminPin: state.adminPin });
      const items = data.items || [];
      const head =
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;gap:8px;flex-wrap:wrap">' +
          '<span class="small muted">미처리 신고 <b style="color:var(--amber)">' + items.length + '</b>건</span>' +
          '<button class="btn btn-ghost btn-sm" id="adminOut">관리자 나가기</button>' +
        '</div>';
      const list = items.length ? items.map((r) => (
        '<div class="admin-report">' +
          '<div class="top">' +
            '<span class="r-reason">' + esc(reasonLabel(r.reason)) + '</span>' +
            '<span class="small muted">#' + r.stall_id + ' · ' + esc(fmtWhen(r.created_at)) + (r.stall.hidden ? ' · 숨김중' : '') + '</span>' +
          '</div>' +
          '<div class="r-shout"><b>' + esc(r.stall.shop || '') + '</b> — ' + esc(r.stall.shout) + '</div>' +
          '<div class="r-url">' + esc(r.stall.url) + '</div>' +
          (r.detail ? '<div class="small" style="margin-top:6px;color:#ffc5bb">“' + esc(r.detail) + '”</div>' : '') +
          '<div class="acts">' +
            '<button class="btn btn-danger btn-sm" data-adm-del="' + r.stall_id + '">좌판 삭제</button>' +
            (r.stall.hidden ? '<button class="btn btn-ghost btn-sm" data-adm-restore="' + r.stall_id + '">노출 복구</button>' : '') +
            '<button class="btn btn-ghost btn-sm" data-adm-resolve="' + r.id + '">신고 처리</button>' +
            '<a class="btn btn-ghost btn-sm" href="' + esc(safeUrl(r.stall.url)) + '" target="_blank" rel="noopener noreferrer">링크 확인</a>' +
          '</div>' +
        '</div>'
      )).join('') : '<p class="muted small">미처리 신고가 없습니다. 깨끗하네요.</p>';

      openModal('관리자 모드', head + list, (root) => {
        root.querySelector('#adminOut').onclick = () => { state.adminPin = ''; closeModal(); toast('관리자 모드에서 나왔습니다.', 'info'); };
        root.querySelectorAll('[data-adm-del]').forEach((b) => {
          b.onclick = async () => {
            if (!confirm('좌판 #' + b.dataset.admDel + ' 을(를) 삭제할까요?')) return;
            try {
              await api('/api/admin/stalls/' + b.dataset.admDel, { method: 'DELETE', adminPin: state.adminPin });
              toast('삭제했습니다.', 'ok');
              await Promise.all([loadStalls(), loadMeta(), renderAdmin()]);
              renderCats();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-adm-restore]').forEach((b) => {
          b.onclick = async () => {
            try {
              await api('/api/admin/stalls/' + b.dataset.admRestore + '/restore', { method: 'POST', adminPin: state.adminPin });
              toast('다시 노출했습니다.', 'ok');
              await Promise.all([loadStalls(), loadMeta(), renderAdmin()]);
              renderCats();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
        root.querySelectorAll('[data-adm-resolve]').forEach((b) => {
          b.onclick = async () => {
            try {
              await api('/api/admin/reports/' + b.dataset.admResolve + '/resolve', { method: 'POST', adminPin: state.adminPin });
              toast('신고를 처리했습니다.', 'ok');
              renderAdmin();
            } catch (e) { toast(e.message, 'err'); }
          };
        });
      });
    } catch (e) {
      openModal('관리자 모드', '<div class="form-msg err">' + esc(e.message) + '</div>');
    }
  }

  function reasonLabel(id) {
    const map = { scam: '사기·먹튀 의심', spam: '스팸·광고', illegal: '불법 링크', other: '기타' };
    return map[id] || id;
  }

  function openSafeLinks() {
    const domains = allowedDomains();
    openModal('등록 가능한 링크 안내', (
      '<p class="small" style="margin-bottom:10px">좌판에는 <b>검증된 주요 쇼핑몰</b> 링크만 등록할 수 있습니다. ' +
      '스팸·피싱·단축 URL 은 서버에서 자동으로 차단됩니다.</p>' +
      '<div class="domain-list">' + domains.map((d) => '<span>' + esc(d) + '</span>').join('') + '</div>' +
      '<p class="muted small" style="margin-top:12px">위 도메인의 서브주소도 허용됩니다. ' +
      '다른 쇼핑몰을 추가해야 한다면 관리자에게 요청해 주세요.</p>' +
      '<p class="muted small" style="margin-top:8px">신고가 ' +
        ((state.meta && state.meta.report_hide_threshold) || 3) +
        '건 쌓인 좌판은 자동으로 숨겨지고, 관리자가 확인합니다.</p>'
    ));
  }

  // ── 이벤트 연결 ──────────────────────────────
  function bind() {
    $('#loginBtn').onclick = () => openAuth('business', 'register');
    $('#heroJoinBtn').onclick = () => {
      if (state.user && state.user.kind === 'business') openStallForm(null);
      else openAuth('business', 'register');
    };
    $('#heroBrowseBtn').onclick = () => {
      $('#catRail').scrollIntoView({ behavior: 'smooth', block: 'start' });
    };
    $('#emptyJoinBtn').onclick = () => (state.user && state.user.kind === 'business' ? openStallForm(null) : openAuth('business', 'register'));
    $('#newStallBtn').onclick = () => openStallForm(null);
    $('#myAddBtn').onclick = () => openStallForm(null);
    $('#myStallsBtn').onclick = () => {
      $('#myArea').hidden = false;
      $('#myArea').scrollIntoView({ behavior: 'smooth', block: 'start' });
      loadMine();
    };
    $('#adminOpenBtn').onclick = openAdmin;
    $('#safeLinkBtn').onclick = openSafeLinks;
    $('#noticeClose').onclick = hideNotice;

    $('#logoutBtn').onclick = async () => {
      try { await api('/api/auth/logout', { method: 'POST' }); } catch (e) {}
      state.token = null; state.user = null;
      localStorage.removeItem(LS_TOKEN);
      renderAuthArea();
      $('#myArea').hidden = true;
      toast('로그아웃했습니다.', 'info');
      loadStalls();
    };

    let searchTimer = null;
    const input = $('#searchInput');
    input.addEventListener('input', () => {
      const v = input.value.trim();
      $('#searchClear').hidden = !v;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { state.q = v; loadStalls(); }, 320);
    });
    $('#searchClear').onclick = () => {
      input.value = '';
      $('#searchClear').hidden = true;
      state.q = '';
      loadStalls();
    };

    $$('.sort').forEach((b) => {
      b.onclick = () => {
        state.sort = b.dataset.sort;
        $$('.sort').forEach((x) => x.classList.toggle('is-on', x === b));
        loadStalls();
      };
    });
  }

  // ── 시작 ─────────────────────────────────────
  async function start() {
    bind();
    if (!API_BASE) {
      showNotice('API 주소가 설정되지 않았습니다. assets/config.js 의 <b>API_BASE</b> 를 확인해 주세요.', 'error');
    }
    await loadMeta();
    await loadMe();
    renderAuthArea();
    await Promise.all([loadStalls(), loadStats()]);
    if (state.user && state.user.kind === 'business') await loadMine();
  }

  document.addEventListener('DOMContentLoaded', start);
})();
