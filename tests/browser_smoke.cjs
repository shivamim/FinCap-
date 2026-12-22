const {chromium}=require('playwright');
const path=require('path');
(async()=>{
 const browser=await chromium.launch({headless:true});
 try {
  const p=await browser.newPage({viewport:{width:1440,height:900}});
  const errors=[];p.on('pageerror',e=>errors.push(e.message));
  await p.goto('http://127.0.0.1:8000');
  await p.click('#toggleauth');await p.fill('#email','ui-'+Date.now()+'@test.example');
  await p.fill('#password','test-password-123');await p.click('#authsubmit');
  await p.waitForSelector('#openresearch');
  await p.click('[data-page=portfolio]');await p.fill('#hs','DEMO-UI');
  await p.fill('#hq','2');await p.fill('#ha','100');await p.fill('#hm','120');await p.fill('#hd','2020-01-01');
  await p.click('#holdingform button');await p.getByText('Holding saved').waitFor();
  await p.click('[data-page=data]');await p.fill('#ds','DEMO');await p.fill('#dsource','Synthetic demo');
  await p.setInputFiles('#dcsv',path.join(__dirname,'../examples/synthetic_daily_candles.csv'));
  await p.click('#dataform button');await p.getByText('680 validated candles imported').waitFor();
  await p.click('[data-page=research]');await p.click('#run');
  await p.getByText('DEMO ONLY / NOT TRADEABLE',{exact:false}).waitFor();
  await p.click('[data-page=assistant]');await p.click('[data-q="Review my portfolio"]');
  await p.getByText('You have 1 positions.',{exact:false}).waitFor();
  await p.click('[data-page=operations]');
  await p.getByText('Daily historical data refresh',{exact:true}).waitFor();
  await p.check('#strenable');await p.check('#strconfirm');await p.click('#strategypolicy button');
  await p.getByText('Paper policy saved').waitFor();
  await p.getByText('Enabled',{exact:true}).first().waitFor();
  await p.uncheck('#strenable');await p.click('#strategypolicy button');
  await p.getByText('Paused',{exact:true}).waitFor();
  await p.click('[data-page=catalog]');
  await p.getByText('Exchange instrument catalog',{exact:true}).waitFor();
  await p.fill('#catalogq','DEMO');await p.click('#catalogsearch button');
  await p.getByText('0 matches', {exact:false}).first().waitFor();
  await p.click('[data-page=agents]');
  await p.getByText('Agent stages',{exact:true}).waitFor();
  await p.getByText('14',{exact:true}).first().waitFor();
  if(errors.length)throw Error(errors.join('; '));
  console.log('Browser smoke test passed');
 } finally {await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
