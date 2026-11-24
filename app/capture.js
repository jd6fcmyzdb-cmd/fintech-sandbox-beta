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
        if (match) row[field] = match[1].replaceAll(',', '');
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

  async function recognize(file, progress) {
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
      const result = await Promise.race([
        worker.recognize(canvas),
        new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error('인식 시간이 길어지고 있습니다. 종목 목록만 잘라 다시 시도해 주세요.')), 90_000); })
      ]);
      return result.data.text;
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
      for (const part of line.split(/\s{2,}|[|:=]/)) {
        const chunks = part.match(/[A-Za-z가-힣][A-Za-z가-힣0-9 ().&+-]{1,35}/g) || [];
        for (let fragment of chunks) {
          fragment = fragment.trim();
          if (possibleSymbols(fragment, catalog).length) found.add(fragment);
        }
      }
    }
    return [...found].slice(0,50);
  }

  const api = {candidates, recognize, nameFragments, possibleSymbols};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.PortfolioCapture = api;
})(typeof window === 'undefined' ? {} : window);
