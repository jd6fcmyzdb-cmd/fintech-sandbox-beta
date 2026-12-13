const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const html = fs.readFileSync(require.resolve('../app/index.html'), 'utf8');

// 1. Test stockDataStatus readiness classifier
(() => {
  const start = html.indexOf('function paperMoney(');
  const end = html.indexOf('function ruleInput()');
  assert(start !== -1 && end > start, 'stockDataStatus slice markers must exist');
  const ctx = vm.createContext({Number, Boolean, Date, Intl});
  vm.runInContext(html.slice(start, end), ctx);

  const ready = ctx.stockDataStatus('005930', {price: 75000, timestamp: 1700000000, indicators_ready: true, indicator_day: '2026-11-20', history_error: false}, {region: 'KR'});
  assert.equal(ready.key, 'ready');
  assert.equal(ready.badge, '시세·일봉 준비됨');
  assert.equal(ready.priceReady, true);
  assert.equal(ready.indicatorsReady, true);
  assert(ready.summary.includes('2026-11-20'));

  const partial = ctx.stockDataStatus('005930', {price: 75000, timestamp: 1700000000, indicators_ready: false, history_error: false}, {region: 'KR'});
  assert.equal(partial.key, 'partial');
  assert.equal(partial.badge, '일봉 준비 중');
  assert.equal(partial.priceReady, true);
  assert.equal(partial.indicatorsReady, false);

  const partialRetry = ctx.stockDataStatus('AAPL', {price: 210.5, timestamp: 1700000000, indicators_ready: false, history_error: true}, {region: 'US'});
  assert.equal(partialRetry.key, 'retrying');
  assert.equal(partialRetry.badge, '일봉 다시 확인 중');
  assert.equal(partialRetry.priceReady, true);

  const waiting = ctx.stockDataStatus('005930', null, {region: 'KR'});
  assert.equal(waiting.key, 'waiting');
  assert.equal(waiting.badge, '첫 시세 준비 중');
  assert.equal(waiting.priceReady, false);

  const retrying = ctx.stockDataStatus('005930', {price: null, status: 'error', error: 'timeout', indicators_ready: false}, {region: 'KR'});
  assert.equal(retrying.key, 'retrying');
  assert.equal(retrying.badge, '다시 불러오는 중');
  assert.equal(retrying.priceReady, false);

  const staleError = ctx.stockDataStatus('005930', {price: 74000, status: 'error', error: 'quote timeout', indicators_ready: true}, {region: 'KR'});
  assert.equal(staleError.key, 'retrying');
  assert.equal(staleError.badge, '시세 다시 확인 중');
  assert.equal(staleError.priceReady, true);
})();

// 2. Test openRuleSurvey sequential handoff, submittedSurveys dedupe, and account switch reset
(async () => {
  const start = html.indexOf('let pendingSurvey=null;');
  const end = html.indexOf('captureImage=CaptureImage.mount');
  assert(start !== -1 && end > start, 'openRuleSurvey block must exist');

  const elements = new Map();
  const makeEl = id => {
    const el = {
      id, open: false, textContent: '', value: '', onclick: null, listeners: {},
      resetCalls: 0, checkedRating: 'good',
      reset() { this.resetCalls++; },
      showModal() { this.open = true; },
      close() { this.open = false; },
      addEventListener(name, fn) { this.listeners[name] = fn; },
      querySelector(sel) {
        if (sel === 'input[name=rating]:checked') return this.checkedRating ? {value: this.checkedRating} : null;
        return null;
      }
    };
    elements.set(id, el);
    return el;
  };
  for (const id of ['rule-survey', 'rule-survey-form', 'rule-survey-error', 'rule-survey-context', 'rule-survey-skip', 'rule-survey-close', 'rule-survey-feature']) makeEl(id);
  elements.get('rule-survey-feature').value = '차트 확대 기능';

  const forms = {};
  const apiCalls = [];
  const ctx = vm.createContext({
    Set, Promise, Error, crypto: {randomUUID: () => 'uuid-' + apiCalls.length},
    currentUser: 'alice', state: {holdings: [{symbol: '005930'}]}, accountGeneration: 1,
    catalog: [{symbol: '005930', name: '삼성전자'}],
    byId: id => elements.get(id),
    form: (id, fn) => { forms[id] = fn; },
    api: async (path, payload) => { apiCalls.push({path, payload}); return {ok: true}; }
  });
  vm.runInContext(html.slice(start, end), ctx);

  let pickerOpened = 0;
  const openPicker = () => { pickerOpened++; };
  const opened1 = ctx.openRuleSurvey({strategy_id: 7, symbol: '005930'}, 'history', openPicker);
  assert.equal(opened1, true);
  assert.equal(elements.get('rule-survey').open, true);
  assert.equal(elements.get('rule-survey-skip').textContent, '건너뛰고 테스트로 이동');
  assert.equal(pickerOpened, 0, 'picker must not open while survey is open');

  ctx.dismissRuleSurvey();
  assert.equal(elements.get('rule-survey').open, false);
  assert.equal(pickerOpened, 1, 'picker must open after dismissing survey');

  const openedReg = ctx.openRuleSurvey({strategy_id: 8, symbol: '005930'}, 'registered');
  assert.equal(openedReg, true);
  assert.equal(elements.get('rule-survey-skip').textContent, '다음에 할게요');
  ctx.dismissRuleSurvey();

  const openedDraft = ctx.openRuleSurvey({draft: true, symbol: '005930'}, 'history', openPicker);
  assert.equal(openedDraft, true);
  await forms['rule-survey-form']();
  assert.equal(apiCalls.length, 1);
  assert.equal(apiCalls[0].path, 'rule-feedback');
  assert.equal(elements.get('rule-survey').open, false);
  assert.equal(pickerOpened, 2);

  // Repeat same draft/history survey within same account generation -> returns false so picker opens directly
  const repeatedDraft = ctx.openRuleSurvey({draft: true, symbol: '005930'}, 'history', openPicker);
  assert.equal(repeatedDraft, false);

  // Account switch resets submittedSurveys
  ctx.accountGeneration = 2;
  const newAccountDraft = ctx.openRuleSurvey({draft: true, symbol: '005930'}, 'history', openPicker);
  assert.equal(newAccountDraft, true);
  ctx.dismissRuleSurvey();

  // Ensure neither #wizard-preview nor openPresentationOptions opens picker before survey callback
  const previewLine = html.slice(html.indexOf("byId('wizard-preview').onclick="), html.indexOf("byId('replay-edit-return').onclick="));
  assert(previewLine.includes("openRuleSurvey({draft:true") && previewLine.includes(',openPicker))openPicker()'));
  const presLine = html.slice(html.indexOf('function openPresentationOptions('), html.indexOf("byId('presentation-push').onchange="));
  assert(presLine.includes("openRuleSurvey({strategy_id:id") && presLine.includes(',openPicker))openPicker()'));
})();

// 3. Test auth mode switcher, password toggle, and password confirmation guard
(async () => {
  assert(html.includes('id="auth-mode-tabs"'), 'auth mode tabs present');
  assert(html.includes('id="password-toggle"'), 'password visibility toggle present');
  assert(html.includes('id="password-confirm-wrap"'), 'password confirm field present');
  assert(html.includes('id="holdings-readiness"'), 'holdings readiness banner present');
  assert(html.includes('id="batch-readiness-note"'), 'batch readiness note present');
  assert(html.includes('id="auth-help"'), 'auth help id present');
  assert(html.includes('id="first-stock-next"'), 'first stock next callout present');
  assert(html.includes('id="push-recovery-guide"'), 'push recovery guide present');
  assert(html.includes('rule-live-comparison'), 'rule live comparison UI present');
  assert(html.includes("api('holdings/remove'"), 'holdings/remove API wiring present');

  const start = html.indexOf("let authMode='login';");
  const end = html.indexOf("byId('workspace-retry').onclick");
  assert(start !== -1 && end > start, 'auth UX JS slice must exist');

  const makeBtn = (value, cls = []) => ({
    value, type: value === 'login' ? 'submit' : 'button',
    disabled: false, dataset: {authMode: value, authPrimary: value === 'login' ? 'true' : 'false'},
    attrs: {}, listeners: {}, onclick: null,
    classList: {
      set: new Set(cls),
      toggle(name, on) { on ? this.set.add(name) : this.set.delete(name); }
    },
    setAttribute(k, v) { this.attrs[k] = v; },
    addEventListener(name, fn) { this.listeners[name] = fn; }
  });
  const elements = new Map([
    ['password', {type: 'password', value: '', autocomplete: 'current-password', listeners: {}, focusCalls: 0, addEventListener(n, fn) { this.listeners[n] = fn; }, focus() { this.focusCalls++; }}],
    ['password-confirm', {type: 'password', value: '', autocomplete: 'new-password', required: false, listeners: {}, focusCalls: 0, addEventListener(n, fn) { this.listeners[n] = fn; }, focus() { this.focusCalls++; }}],
    ['password-confirm-wrap', {hidden: true}],
    ['password-match-hint', {textContent: '', dataset: {state: ''}}],
    ['password-toggle', {textContent: '보기', attrs: {}, onclick: null, setAttribute(k, v) { this.attrs[k] = v; }}],
    ['auth-subtitle', {textContent: ''}],
    ['auth-help', {textContent: ''}],
    ['auth-login-btn', makeBtn('login')],
    ['auth-signup-btn', makeBtn('signup', ['secondary'])],
    ['username', {value: 'tester_p2', focus() {}}],
    ['account-form', {listeners: {}, resetCalls: 0, reset() { this.resetCalls++; }, addEventListener(n, fn) { this.listeners[n] = fn; }, querySelectorAll() { return [elements.get('auth-login-btn'), elements.get('auth-signup-btn')]; }}],
    ['logout', {onclick: null}]
  ]);
  const tabs = [makeBtn('login'), makeBtn('signup')];
  const statuses = [];
  const authCalls = [];
  const ctx = vm.createContext({
    document: {querySelectorAll: sel => sel === '[data-auth-mode]' ? tabs : []},
    byId: id => elements.get(id),
    status: (msg, isError) => statuses.push({msg, isError: !!isError}),
    authenticateWithRetry: async (action, payload) => { authCalls.push({action, payload}); return {username: payload.username}; },
    api: async () => ({}),
    showAccount: () => {},
    renewOnVisit: async () => true,
    loadCatalog: async () => {},
    refresh: async () => ({holdings: []}),
    setView: () => {},
    run: async (_, fn) => fn(),
    accountGeneration: 1, lastPushSync: 0, pushLocalIssue: '',
    pushRecoveryUserToggled: false, pushRecoveryAutoOpened: false
  });
  vm.runInContext(html.slice(start, end), ctx);

  ctx.setAuthMode('signup');
  assert.equal(elements.get('password-confirm-wrap').hidden, false);
  assert.equal(elements.get('password-confirm').required, true);
  assert.equal(elements.get('auth-signup-btn').dataset.authPrimary, 'true');
  assert.equal(elements.get('auth-login-btn').dataset.authPrimary, 'false');
  assert.equal(elements.get('auth-signup-btn').type, 'submit');
  assert.equal(elements.get('auth-login-btn').type, 'button');
  assert(elements.get('auth-help').textContent.includes('비밀번호 두 칸'));

  elements.get('password').value = 'secret1234';
  elements.get('password-confirm').value = 'secret9999';
  elements.get('password-confirm').listeners.input();
  assert.equal(elements.get('password-match-hint').dataset.state, 'mismatch');

  await elements.get('account-form').listeners.submit({
    preventDefault() {},
    currentTarget: elements.get('account-form'),
    submitter: elements.get('auth-signup-btn')
  });
  assert.equal(authCalls.length, 0, 'mismatch must block signup request');
  assert(statuses.some(s => s.isError && s.msg.includes('일치하지')));

  elements.get('password-confirm').value = 'secret1234';
  elements.get('password-confirm').listeners.input();
  assert.equal(elements.get('password-match-hint').dataset.state, 'match');

  elements.get('password-toggle').onclick();
  assert.equal(elements.get('password').type, 'text');
  assert.equal(elements.get('password-confirm').type, 'text');
  assert.equal(elements.get('password-toggle').textContent, '숨기기');

  ctx.resetAuthUi();
  assert.equal(elements.get('password-confirm-wrap').hidden, true);
  assert.equal(elements.get('password').type, 'password');
  assert.equal(elements.get('password-toggle').textContent, '보기');
  assert.equal(elements.get('auth-login-btn').type, 'submit');
  assert.equal(elements.get('auth-signup-btn').type, 'button');
  assert(elements.get('auth-help').textContent.includes('회원가입’ 탭'));
})();

console.log('Beginner P2 checks: auth UX, sequential survey/picker handoff, and stockDataStatus readiness passed');
