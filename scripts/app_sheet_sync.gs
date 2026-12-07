// Add to the existing Apps Script project. Secret belongs in Script Properties,
// SHEETS_SYNC_SECRET (32+ random characters), never in this file or the browser.
// Only this dedicated tab is replaced. PostgreSQL remains authoritative.
const APP_SHEET_ID = '19vryxN5-Bv7_f-9WrFWY9WWl-2DDDaBG-mHITUzS6G8';
const APP_SHEET_NAME = '앱_이용현황';
const APP_SHEET_HEADERS = ['앱 아이디','앱 실행 횟수','최근 실행(KST)','평가 수','좋아요',
  '보통이에요','별로예요','최근 평가','최근 평가(KST)','실행 집계 시작(KST)','동기화(KST)'];

function appSheetJson_(value) {
  return ContentService.createTextOutput(JSON.stringify(value)).setMimeType(ContentService.MimeType.JSON);
}

function appSheetValidate_(snapshot) {
  if(!snapshot || snapshot.version!==1 || !Number.isFinite(snapshot.generated_at)
      || Math.abs(Date.now()/1000-snapshot.generated_at)>300
      || JSON.stringify(snapshot.headers)!==JSON.stringify(APP_SHEET_HEADERS)
      || !Array.isArray(snapshot.rows) || snapshot.rows.length>10000)throw Error('invalid');
  const seen=new Set(), date=/^(?:|\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})$/;
  for(const row of snapshot.rows){
    if(!Array.isArray(row)||row.length!==11||typeof row[0]!=='string'
        ||!/^[a-z0-9_]{3,24}$/.test(row[0])||seen.has(row[0]))throw Error('invalid');
    seen.add(row[0]);
    for(const i of [1,3,4,5,6])if(!Number.isSafeInteger(row[i])||row[i]<0)throw Error('invalid');
    if(row[3]!==row[4]+row[5]+row[6]||!['','좋아요','보통이에요','별로예요'].includes(row[7]))throw Error('invalid');
    for(const i of [2,8,9,10])if(typeof row[i]!=='string'||!date.test(row[i]))throw Error('invalid');
  }
}

function doPost(event) {
  try{
    const raw=event && event.postData && event.postData.contents;
    if(typeof raw!=='string'||raw.length>2500000)return appSheetJson_({ok:false});
    const properties=PropertiesService.getScriptProperties(),secret=properties.getProperty('SHEETS_SYNC_SECRET');
    if(!secret||secret.length<32)return appSheetJson_({ok:false});
    const envelope=JSON.parse(raw);
    if(typeof envelope.payload!=='string'||!/^[a-f0-9]{64}$/.test(envelope.signature||''))return appSheetJson_({ok:false});
    const expected=Utilities.computeHmacSha256Signature(envelope.payload,secret,Utilities.Charset.UTF_8)
      .map(b=>('0'+(b&255).toString(16)).slice(-2)).join('');
    let mismatch=0;
    for(let i=0;i<64;i++)mismatch|=expected.charCodeAt(i)^envelope.signature.charCodeAt(i);
    if(mismatch)return appSheetJson_({ok:false});
    const snapshot=JSON.parse(envelope.payload);appSheetValidate_(snapshot);
    const lock=LockService.getScriptLock();
    if(!lock.tryLock(10000))return appSheetJson_({ok:false});
    try{
      const previous=Number(properties.getProperty('APP_SHEET_SNAPSHOT')||0);
      if(snapshot.generated_at<=previous)return appSheetJson_({ok:true,stale:true});
      const book=SpreadsheetApp.openById(APP_SHEET_ID);
      const sheet=book.getSheetByName(APP_SHEET_NAME)||book.insertSheet(APP_SHEET_NAME);
      const oldLast=sheet.getLastRow(),values=[APP_SHEET_HEADERS,...snapshot.rows];
      if(sheet.getMaxRows()<values.length)sheet.insertRowsAfter(sheet.getMaxRows(),values.length-sheet.getMaxRows());
      sheet.getRange(1,1,values.length,11).setValues(values);
      if(oldLast>values.length)sheet.getRange(values.length+1,1,oldLast-values.length,11).clearContent();
      sheet.setFrozenRows(1);
      properties.setProperty('APP_SHEET_SNAPSHOT',String(snapshot.generated_at));
      return appSheetJson_({ok:true,accounts:snapshot.rows.length});
    }finally{lock.releaseLock();}
  }catch(error){return appSheetJson_({ok:false});}
}
