/* OCR runs on the user's device. Only confirmed portfolio rows reach the API. */
(function (root) {
  'use strict';
  const base = '/assets/ocr/6.0.1/';
  let library;
  const compact = value => value.normalize('NFKC').replace(/\s+/g, '').toUpperCase();
  const escape = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

  function candidates(text, catalog) {
    const rows = new Map();
    const aliases = catalog.flatMap(stock => [stock.name, stock.symbol, ...(stock.aliases || [])]
      .map(alias => ({alias: compact(alias), symbol: stock.symbol})))
      .sort((left, right) => right.alias.length - left.alias.length);
    const lines = text.normalize('NFKC').split(/\r?\n/);
    let current = [];
    let remaining = 0;
    for (const line of lines) {
      let normalized = compact(line);
      const matches = new Set();
      for (const {alias, symbol} of aliases) {
        if (!normalized.includes(alias)) continue;
        // Short Latin names/tickers must be separate tokens, not fragments of
        // TOTAL, NAVER or another stock name. Longer Korean names win overlaps.
        if (/^[A-Z0-9.-]+$/.test(alias)) {
          const expression = new RegExp('(^|[^A-Z0-9])' + escape(alias) + '(?=$|[^A-Z0-9])', 'i');
          if (!expression.test(line.toUpperCase())) continue;
        }
        matches.add(symbol);
        normalized = normalized.replaceAll(alias, ' ');
      }
      if (matches.size) {
        current = [...matches];
        remaining = 3;
        for (const symbol of current) {
          if (!rows.has(symbol)) rows.set(symbol, {symbol, average: '', quantity: ''});
        }
      } else if (remaining-- <= 0) {
        current = [];
      }
      if (current.length !== 1) continue;
      const row = rows.get(current[0]);
      for (const [field, pattern] of [
        ['average', /(?:평균\s*(?:매수\s*)?(?:가|단가)|평단가|매입단가)\s*[:：]?\s*[₩$]?\s*(\d[\d,]*(?:\.\d+)?)/],
        ['quantity', /(?:보유\s*수량|수량)\s*[:：]?\s*(\d[\d,]*(?:\.\d+)?)/]
      ]) {
        const match = line.match(pattern);
        // Original OCR wins; an optional enlarged pass only fills empty fields.
        if (match && !row[field]) row[field] = match[1].replaceAll(',', '');
      }
    }
    return [...rows.values()];
  }

  function loadLibrary() {
    if (root.Tesseract) return Promise.resolve(root.Tesseract);
    if (!library) library = new Promise((resolve, reject) => {
      const script = document.createElement('script');
      script.src = base + 'tesseract.min.js';
      script.onload = () => resolve(root.Tesseract);
      script.onerror = () => { library = null; reject(new Error('캡처 인식 기능을 준비하지 못했습니다. 연결을 확인하고 다시 시도해 주세요.')); };
      document.head.append(script);
    });
    return library;
  }

  async function recognize(file, progress, catalog = []) {
    if (!file || file.size > 8_000_000 || !['image/png', 'image/jpeg'].includes(file.type)) {
      throw new Error('8MB 이하 PNG 또는 JPG 캡처를 선택해 주세요.');
    }
    const url = URL.createObjectURL(file);
    let worker;
    let canvas;
    let timeout;
    try {
      const image = new Image();
      image.src = url;
      try { await image.decode(); }
      catch { throw new Error('이미지를 읽지 못했습니다. PNG 또는 JPG 캡처로 다시 선택해 주세요.'); }
      if (!image.width || image.width * image.height > 20_000_000) {
        throw new Error('이미지가 너무 큽니다. 종목 목록 부분만 잘라 다시 선택해 주세요.');
      }
      const ratio = Math.min(1, 2000 / Math.max(image.width, image.height));
      canvas = document.createElement('canvas');
      canvas.width = Math.round(image.width * ratio);
      canvas.height = Math.round(image.height * ratio);
      const context = canvas.getContext('2d');
      context.fillStyle = 'white';
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, 0, 0, canvas.width, canvas.height);
      progress('인식 엔진을 준비합니다. 첫 사용은 다운로드에 시간이 걸릴 수 있습니다.');
      const engine = await loadLibrary();
      worker = await engine.createWorker('kor+eng', 1, {
        workerPath: base + 'worker.min.js', corePath: base.slice(0, -1),
        langPath: base + 'lang', workerBlobURL: false,
        logger: event => {
          if (event.status === 'recognizing text') progress('캡처에서 종목을 읽고 있습니다. ' + Math.round(event.progress * 100) + '%');
        }
      });
      const deadline = new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error('인식 시간이 길어지고 있습니다. 종목 목록만 잘라 다시 시도해 주세요.')), 90_000); });
      const result = await Promise.race([worker.recognize(canvas), deadline]);
      const text = result.data.text;
      const enlargedRatio = Math.min(2, 2000 / Math.max(image.width, image.height));
      if (enlargedRatio > ratio && candidates(text, catalog).some(row => !row.average || !row.quantity)) {
        progress('작은 글자를 한 번 더 읽고 있어요. 기존 인식값은 유지합니다.');
        canvas.width = Math.round(image.width * enlargedRatio);
        canvas.height = Math.round(image.height * enlargedRatio);
        context.fillStyle = 'white'; context.fillRect(0, 0, canvas.width, canvas.height);
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        // A failed optional pass must not discard the usable original result.
        try {
          const enlarged = await Promise.race([worker.recognize(canvas), deadline]);
          return text + '\n\n[작은 글자 보조 인식 · 기존 인식값 우선]\n' + enlarged.data.text;
        } catch { return text; }
      }
      return text;
    } finally {
      clearTimeout(timeout);
      if (worker) await worker.terminate();
      if (canvas) { canvas.width = 0; canvas.height = 0; }
      URL.revokeObjectURL(url);
    }
  }

  function distance(left, right) {
    let previous = Array.from({length: right.length + 1}, (_, index) => index);
    for (let i = 1; i <= left.length; i++) {
      const current = [i];
      for (let j = 1; j <= right.length; j++) current.push(Math.min(current[j-1]+1, previous[j]+1, previous[j-1]+(left[i-1] === right[j-1] ? 0 : 1)));
      previous = current;
    }
    return previous[right.length];
  }

  function possibleSymbols(fragment, catalog) {
    const normalized = compact(fragment);
    if (fragment.length < 2 || fragment.length > 36 || !/^[A-Z가-힣0-9.()&+-]+$/.test(normalized)
      || /\d{3}|계좌|잔액|평가|수량|수익|비밀번호|로그인|보유|[0-9]주/.test(normalized)) return [];
    return catalog.filter(stock => [stock.name, stock.symbol, ...(stock.aliases || [])].some(alias => {
      const target = compact(alias);
      if (normalized === target) return true;
      if (Math.min(normalized.length, target.length) < 4) return false;
      let threshold = /[가-힣]/.test(normalized+target) ? 2 : 1;
      if (/[가-힣]/.test(target) && /[A-Z]/.test(target) && normalized.slice(0,2) === target.slice(0,2)) threshold = 3;
      return distance(normalized, target) <= threshold;
    })).map(stock => stock.symbol);
  }

  function nameFragments(text, catalog) {
    const found = new Set();
    for (const line of text.normalize('NFKC').split(/\r?\n/)) {
      // A single OCR space between name and amount is common. Stop before
      // monetary/quantity tokens rather than including digits in name fragments.
      const heading=line.split(/(?:US\$|\$|₩)|(?<![A-Za-z가-힣])[+-]?\d[\d,.]*\s*(?:원|KRW|USD|주|%)|\s+[+-]?\d{1,3}(?:[,.]\d{3})+/i)[0];
      for (const part of heading.split(/\s{2,}|[|:=]/)) {
        const chunks = part.match(/[A-Za-z가-힣][A-Za-z가-힣0-9 ().&+-]{1,35}/g) || [];
        for (let fragment of chunks) {
          fragment = fragment.trim();
          if (possibleSymbols(fragment, catalog).length) found.add(fragment);
        }
      }
    }
    return [...found].slice(0,50);
  }

  function estimateAverage({valuation, profit, rate, quantity, currency, nativeCurrency, exchangeRate}) {
    const read = value => value === '' || value === undefined || value === null ? null : Number(String(value).replaceAll(',', ''));
    const value = read(valuation), shares = read(quantity), gain = read(profit), percent = read(rate), fx = read(exchangeRate);
    if (!['KRW','USD'].includes(currency) || !['KRW','USD'].includes(nativeCurrency)) throw new Error('금액 통화를 확인하세요.');
    if (!Number.isFinite(value) || value <= 0 || value > 1e12 || !Number.isFinite(shares) || shares <= 0 || shares > 1e12) throw new Error('평가금액과 보유 수량을 입력해 주세요.');
    if (gain === null && percent === null) throw new Error('평가손익 금액 또는 수익률을 입력해 주세요.');
    if (gain !== null && (!Number.isFinite(gain) || Math.abs(gain) > 1e12)) throw new Error('평가손익 금액을 확인하세요.');
    if (percent !== null && (!Number.isFinite(percent) || percent <= -100 || Math.abs(percent) > 1e6)) throw new Error('수익률은 -100%보다 커야 합니다.');
    const cost = gain !== null ? value - gain : value / (1 + percent / 100);
    if (!Number.isFinite(cost) || cost <= 0 || cost > 1e12) throw new Error('평가금액과 손익으로 계산한 매입금액이 올바르지 않습니다.');
    if (gain !== null && percent !== null && Math.abs(gain / cost * 100 - percent) > .15) throw new Error('평가손익과 수익률이 서로 맞지 않습니다. 사진과 비교해 수정해 주세요.');
    const perShare = cost / shares;
    const needsExchange = currency !== nativeCurrency;
    if (needsExchange && fx !== null && (!Number.isFinite(fx) || fx <= 0 || fx > 100000)) throw new Error('환율은 1달러당 원화 금액으로 입력하세요.');
    const nativeAverage = !needsExchange ? perShare : fx === null ? null : currency === 'KRW' ? perShare / fx : perShare * fx;
    if (nativeAverage !== null && (!Number.isFinite(nativeAverage) || nativeAverage <= 0 || nativeAverage > 1e12)) throw new Error('환산한 평균 매수가를 확인하세요.');
    return {cost, perShare, currency, nativeCurrency, nativeAverage, needsExchange};
  }

  function financialHint(text, aliases) {
    // Hints only: strict currency marks + grouped amounts, no inferred missing digits.
    const lines = text.normalize('NFKC').split(/\r?\n/);
    const amount = line => {
      const won = line.match(/(?<![\d.,])([+-]?(?:\d{1,3}(?:[,.]\d{3})+|\d+))\s*(?:원|KRW)/i);
      if (won) return {value: won[1].replace(/[,.]/g,''), currency: 'KRW'};
      const dollar = line.match(/(?:US\$|\$)\s*([+-]?\d[\d,]*(?:\.\d+)?)/);
      return dollar ? {value:dollar[1].replaceAll(',',''),currency:'USD'} : null;
    };
    const index = lines.findIndex(line => amount(line) && !/%/.test(line) && aliases.some(alias => {
      if (!alias) return false;
      return /^[A-Z0-9.-]+$/i.test(alias)
        ? new RegExp('(^|[^A-Z0-9])'+escape(alias)+'(?=$|[^A-Z0-9])','i').test(line)
        : compact(line).includes(compact(alias));
    }));
    if (index < 0) return {};
    const value = amount(lines[index]);
    const hint = {valuation:value.value,currency:value.currency};
    for (const line of lines.slice(index+1,index+4)) {
      // Stop at the next holding, including unsupported or misspelled company names.
      const beforeAmount = line.split(/[+-]?\d{1,3}(?:[,.]\d{3})+/)[0];
      if (amount(line) && !/%/.test(line) && /[가-힣A-Za-z]{2,}/.test(beforeAmount)) break;
      const shares = line.match(/(?:^|[^\d])([\d,]+(?:\.\d+)?)\s*주(?=\s|$)/);
      if (shares) hint.quantity = shares[1].replaceAll(',','');
      const rate = line.match(/\(([+-]?\d+(?:\.\d+)?)\s*%\)/);
      const gain = amount(line);
      if (rate && gain && gain.currency === value.currency) {
        hint.profit = gain.value; hint.rate = rate[1]; break;
      }
    }
    return hint;
  }

  function mergeDraft(values, registered, hint = {}) {
    const draft = {...values};
    const retained = [];
    if ((draft.quantity === '' || draft.quantity == null) && hint.quantity) draft.quantity = hint.quantity;
    if (registered && registered.symbol === draft.symbol) {
      for (const field of ['average', 'quantity']) {
        if ((draft[field] === '' || draft[field] == null) && registered[field] != null && registered[field] !== '') {
          draft[field] = registered[field]; retained.push(field);
        }
      }
      if(retained.includes('average')){
        if(registered.average_currency)draft.average_currency=registered.average_currency;
        if(registered.average_estimated!==undefined)draft.average_estimated=registered.average_estimated;
      }
    }
    return {draft, retained};
  }

  function displayEstimate(input){
    const result=estimateAverage({...input,nativeCurrency:input.currency,exchangeRate:''});
    return {average:String(Number(result.perShare.toFixed(6))),average_currency:result.currency,average_estimated:true};
  }

  // Product registration is a symbol list. Never carry captured financial values
  // into drafts or API payloads, even if OCR happened to read them.
  function stockNames(text, catalog) {
    return candidates(text, catalog).map(row => ({symbol:row.symbol}));
  }

  async function autoCorrect({text, catalog, quota, consent, correct, isCurrent=()=>true}) {
    const rows=stockNames(text,catalog),fragments=nameFragments(text,catalog);
    const fallback=(reason,error='')=>({mode:'ocr',rows,fragments,reason,error,uncertain:[]});
    if(!isCurrent())return {stale:true};
    if(!quota?.enabled)return fallback('unavailable');
    if(!quota.capacity_available)return fallback('capacity');
    if(!quota.daily_exempt && !quota.remaining)return fallback('limit');
    if(!consent)return fallback('consent');
    if(!fragments.length)return fallback('empty');
    try {
      // Only filtered stock-name strings cross the network; never the image,
      // full OCR text, financial values, account identifier or API key.
      const result=await correct(fragments);
      if(!isCurrent())return {stale:true};
      if(!Array.isArray(result.rows))throw new Error('AI 응답을 확인하지 못했습니다.');
      const allowed=new Set(catalog.map(stock=>stock.symbol)),combined=new Map(rows.map(row=>[row.symbol,row]));
      for(const row of result.rows)if(allowed.has(row.symbol))combined.set(row.symbol,{symbol:row.symbol});
      return {mode:'ai',rows:[...combined.values()],fragments,uncertain:result.uncertain || [],quota:result.quota};
    } catch(error) {
      return isCurrent()?fallback('failed',error.message):{stale:true};
    }
  }

  const api = {candidates, stockNames, autoCorrect, recognize, nameFragments, possibleSymbols, estimateAverage, displayEstimate, financialHint, mergeDraft};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PortfolioCapture = api;
})(typeof window === 'undefined' ? {} : window);
