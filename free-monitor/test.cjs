const fs=require('node:fs'), assert=require('node:assert/strict');
const sample=JSON.parse(fs.readFileSync(process.argv[2] || 'reports/global/screen.000.json'));
const now=Date.parse(sample.published_at_utc)+60000;
const check=require('node:vm').runInNewContext(fs.readFileSync('Monitor.gs','utf8')+'\n;({stock,burst,scan,install,uninstall})',context());
function candle(time) {
 const end=Math.floor(time/300000)*300;
 return {error:[],result:{XXBTZUSD:Array.from({length:22},(_,i)=>[end-(21-i)*300,0,0,0,i===20?102:100,0,i===20?25:10])}};
}
const stamp=new Date(Date.now()-60000).toISOString();let alerts=[], store={}, timers=[], bad=false;
function context(){
 const resp=x=>({getResponseCode:()=>200,getContentText:()=>JSON.stringify(x)});
 return {console,Session:{getEffectiveUser:()=>({getEmail:()=>'owner'})},
 ScriptApp:{getProjectTriggers:()=>timers,deleteTrigger:()=>timers.pop(),newTrigger:name=>({timeBased:()=>({everyMinutes:n=>({create:()=>timers.push({getHandlerFunction:()=>name})})})})},
 MailApp:{getRemainingDailyQuota:()=>100,sendEmail:(to,subject,body)=>{assert.equal(to,'owner');alerts.push(subject)}},
 PropertiesService:{getUserProperties:()=>({getProperty:k=>store[k],setProperty:(k,v)=>store[k]=v,deleteProperty:k=>delete store[k]})},
 Utilities:{formatDate:()=> 'day'},LockService:{getUserLock:()=>({tryLock:()=>true,releaseLock(){}})},
 UrlFetchApp:{fetch:()=>resp({parts:['screen.000.json'],published_at_utc:stamp}),
 fetchAll:urls=>urls.map(o=>o.url.includes('kraken')?resp(candle(Date.now())):bad?{}:resp({...sample,rows:sample.rows.map(r=>({...r,buy_price:''})),published_at_utc:stamp}))}};
}
for(const r of sample.rows) check.stock(r,now);
let row={ticker:'TEST',quote:{price:98,currency:'USD',as_of_utc:sample.published_at_utc},buy_validation:'VALIDATED',buy_price:100,fair_value:110,valuation_method:'test',fair_value_date:sample.published_at_utc};
assert.ok(check.stock(row,now));
assert.ok(!check.stock({...row,fair_value:109.99},now));
assert.ok(!check.stock(row,now+86400000));
let b=candle(now);
assert.ok(check.burst(b,'XBTUSD',now));
assert.throws(()=>check.burst(b,'XBTUSD',now+1000000));
b.result.XXBTZUSD[20][4]=100;b.result.XXBTZUSD[21][4]=200;
assert.ok(!check.burst(b,'XBTUSD',now));
check.install();check.scan();check.scan();
assert.equal(alerts.length,2);assert.match(alerts[0],/TEST/);assert.match(alerts[1],/REVIEW/);
bad=true;check.scan();assert.match(alerts.at(-1),/DEGRADED/);
check.uninstall();assert.equal(timers.length,0);
console.log('PASS',sample.rows.length,alerts);
