// Free read-only monitor. In a NEW standalone Google Apps Script project,
// run install once. Run uninstall to stop. No broker credentials or orders.
// The only email destination is the account that installs the timer.
function install() {
  const owner = Session.getEffectiveUser().getEmail();
  if (!owner) throw Error('Cannot identify installer');
  uninstall();
  PropertiesService.getUserProperties().setProperty('owner', owner);
  ScriptApp.newTrigger('scan').timeBased().everyMinutes(5).create();
  scan(true);
}
function uninstall() {
  ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'scan')
    .forEach(t => ScriptApp.deleteTrigger(t));
  PropertiesService.getUserProperties().deleteProperty('owner');
}
const ROOT = 'https://raw.githubusercontent.com/markwarda1984-beep/global-championship/main/reports/global/';
const PAIRS = ['XBTUSD','ETHUSD','SOLUSD'];
const BATCH = 15;
const MIN = 60000;
function recent(t, now, minutes) {
  const age = now - Date.parse(t);
  return age >= 0 && age <= minutes * MIN;
}
function stock(row, now) {
  const q = row.quote || {}, p = Number(q.price), fv = Number(row.fair_value);
  const limit = Number(row.buy_price);
  if (!/^[A-Z0-9.^-]{1,18}$/.test(row.ticker || '') ||
      !/^[A-Z]{3}$/.test(q.currency || '') || !(p>0) ||
      !recent(q.as_of_utc,now,1440)) return;
  const label = row.ticker+' '+q.currency+' '+p+' at '+q.as_of_utc;
  if (row.buy_validation === 'VALIDATED' && limit>0 && p<=limit &&
      fv>=limit*1.10-1e-9 && row.valuation_method &&
      recent(row.fair_value_date,now,90*1440))
    return {id:'value:'+row.ticker, text:label+' | review limit '+limit+
      ', reported fair value '+fv+' (verify currency, assumptions and catalyst)'};
  if (row.buy_validation === 'PROVISIONAL' && limit>0 && p<=limit)
    return {id:'watch:'+row.ticker,text:label+' | provisional level '+limit+' reached, valuation required'};
}
// Kraken returns the in-progress candle last. Only score finished five-minute candles.
function burst(data, pair, now) {
  if (!data || !Array.isArray(data.error) || data.error.length) throw Error('Kraken error');
  const key = Object.keys(data.result).find(k=>k!=='last');
  const bars = data.result[key].slice(-22,-1);
  if (bars.length!==21) throw Error('Missing candles');
  const end = (+bars[20][0]+300)*1000;
  if (!(now>=end && now-end<10*MIN)) throw Error('Stale candle');
  bars.forEach((b,i)=>{
    if (!(+b[4]>0 && +b[6]>=0) || +b[0]!==end/1000-(21-i)*300)
      throw Error('Invalid candles');
  });
  const avg = bars.slice(0,20).reduce((s,b)=>s+Number(b[6]),0)/20;
  const move = 100*(bars[20][4]/bars[19][4]-1);
  if (avg>0 && bars[20][6]>=2*avg && move>=1)
    return {id:'burst:'+pair,text:pair+' closed '+bars[20][4]+' at '+
      new Date(end).toISOString()+' | +'+move.toFixed(2)+'% in 5m, '+
      (bars[20][6]/avg).toFixed(1)+'x average volume. Check catalyst and spread.'};
}
function readResponse(r) {
  if (r.getResponseCode()!==200) throw Error('HTTP '+r.getResponseCode());
  return JSON.parse(r.getContentText());
}
function request(url) { return {url:url,muteHttpExceptions:true}; }
function scan(test) {
  const lock=LockService.getUserLock();
  if (!lock.tryLock(1000)) return;
  try {
    const props=PropertiesService.getUserProperties(), owner=props.getProperty('owner');
    if (!owner || owner!==Session.getEffectiveUser().getEmail()) throw Error('Run install');
    const now=Date.now(), day=Utilities.formatDate(new Date(now),'Australia/Sydney','yyyy-MM-dd');
    const state=JSON.parse(props.getProperty('state')||'{}');
    if (state.day!==day) Object.assign(state,{day:day,sent:0,checks:0,errors:0});
    state.seen=(state.seen||[]).filter(a=>now-a[1]<12*60*MIN);
    let hits=[], errors=[], checked=0, healthy=0, total=0;
    try {
      const urls=PAIRS.map(p=>request('https://api.kraken.com/0/public/OHLC?pair='+p+
        '&interval=5&since='+(Math.floor(now/1000)-7500)));
      UrlFetchApp.fetchAll(urls).forEach((r,i)=>{
        try {
          const hit=burst(readResponse(r),PAIRS[i],now);
          healthy++;
          if (hit) hits.push(hit);
        } catch(e) { errors.push(PAIRS[i]+' '+e.message); }
      });
    } catch(e) {errors.push('Kraken unavailable');}
    try {
      const m=readResponse(UrlFetchApp.fetch(ROOT+'screen.json',{muteHttpExceptions:true}));
      if (!recent(m.published_at_utc,now,1440) || !Array.isArray(m.parts) ||
          !m.parts.length || !m.parts.every(x=>/^screen\.\d+\.json$/.test(x)))
        throw Error('Old or invalid stock index');
      total=m.parts.length;
      const start=(state.next||0)%total;
      const batch=m.parts.slice(start,start+BATCH);
      let failed=-1;
      UrlFetchApp.fetchAll(batch.map(f=>request(ROOT+f))).forEach((r,i)=>{
        try {
          const part=readResponse(r);
          if (!Array.isArray(part.rows) || part.published_at_utc!==m.published_at_utc)
            throw Error('Snapshot mismatch');
          for (const row of part.rows) {
            const hit=stock(row,now);
            if (hit) hits.push(hit);
            if (row.quote && Number(row.quote.price)>0 && recent(row.quote.as_of_utc,now,1440)) checked++;
          }
        } catch(e) {if(failed<0) failed=i; errors.push(batch[i]+' unavailable');}
      });
      if (failed>=0 && !state.retry) {state.next=start+failed; state.retry=true;}
      else {state.next=(start+batch.length)%total; state.retry=false;}
    } catch(e) {errors.push('Stock index unavailable or stale');}
    state.checks++;
    if(errors.length) state.errors++;
    const fresh=hits.filter(h=>!state.seen.some(a=>a[0]===h.id));
    const status='UTC '+new Date(now).toISOString()+' | Kraken pairs '+healthy+'/'+PAIRS.length+
      ' | recent stock quotes in batch '+checked+' | next file index '+(state.next||0)+' of '+total+
      ' | scans today '+state.checks+', degraded '+state.errors+
      (errors.length?' | '+errors.slice(0,4).join(', '):'');
    console.log(status);
    const warn=errors.length && now-(state.warn||0)>360*MIN;
    const daily=state.report!==day;
    if ((test===true || fresh.length || warn || daily) &&
        state.sent<24 && MailApp.getRemainingDailyQuota()>0) {
      const kind=test===true?'TEST':fresh.length?'REVIEW':warn?'DEGRADED':'STATUS';
      const selected=test===true?[]:fresh.slice(0,8);
      MailApp.sendEmail(owner,'Championship10 | Scanner | '+kind,
        ['Research only. No order. Stock quotes are snapshots. A price move is not a valuation.',
         ...selected.map(h=>h.text),status].join('\n'));
      state.sent++;
      state.report=day;
      if(warn) state.warn=now;
      selected.forEach(h=>state.seen.push([h.id,now]));
      state.seen=state.seen.slice(-120);
    }
    props.setProperty('state',JSON.stringify(state));
  } finally {lock.releaseLock();}
}
