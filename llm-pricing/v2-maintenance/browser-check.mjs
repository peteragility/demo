#!/usr/bin/env node
/* Browser integration checks using the Chrome DevTools protocol, no packages. */
import assert from 'node:assert/strict';
import M from '../v2-math.js';
import {spawn} from 'node:child_process';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const artifacts = process.env.LLM_PRICING_BROWSER_ARTIFACTS || await fsp.mkdtemp(path.join(os.tmpdir(), 'llm-pricing-v2-browser-'));
await fsp.mkdir(artifacts, {recursive: true});
const profile = await fsp.mkdtemp(path.join(os.tmpdir(), 'llm-pricing-v2-chrome-'));
const chrome = process.env.CHROME_PATH || (process.platform === 'darwin' ? '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome' : 'google-chrome');
const mime = {'.html': 'text/html; charset=utf-8', '.json': 'application/json', '.js': 'text/javascript', '.css': 'text/css'};
const server = http.createServer(async (request, response) => {
  try {
    const pathname = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
    const file = path.resolve(root, '.' + (pathname.endsWith('/') ? pathname + 'index.html' : pathname));
    if (!file.startsWith(root + path.sep)) throw new Error('Invalid path');
    response.setHeader('Content-Type', mime[path.extname(file)] || 'text/plain');
    response.end(await fsp.readFile(file));
  } catch {response.writeHead(404); response.end('Not found');}
});
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
const origin = 'http://127.0.0.1:' + server.address().port;
const pageURL = process.env.LLM_PRICING_PAGE_URL || origin + '/';
const proc = spawn(chrome, ['--headless=new', '--disable-gpu', '--disable-dev-shm-usage', '--no-first-run', '--no-default-browser-check', '--disable-background-networking', '--remote-debugging-port=0', '--user-data-dir=' + profile, 'about:blank'], {stdio: ['ignore', 'ignore', 'pipe']});
let chromeLog = '', startupError;
proc.stderr.on('data', chunk => {chromeLog += chunk.toString();});
proc.on('error', error => {startupError = error;});
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
let socket, id = 0;
const pending = new Map(), exceptions = [];
try {
  const activePort = path.join(profile, 'DevToolsActivePort');
  for (let n = 0; n < 300 && !fs.existsSync(activePort); n++) {
    if (startupError) throw startupError;
    if (proc.exitCode != null) throw new Error('Chrome stopped: ' + chromeLog.slice(-1200));
    await pause(100);
  }
  if (!fs.existsSync(activePort)) throw new Error('Chrome did not start: ' + chromeLog.slice(-1200));
  const [port, wsPath] = (await fsp.readFile(activePort, 'utf8')).trim().split('\n');
  socket = new WebSocket('ws://127.0.0.1:' + port + wsPath);
  await new Promise((resolve, reject) => {socket.addEventListener('open', resolve, {once: true}); socket.addEventListener('error', reject, {once: true});});
  socket.addEventListener('message', event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const task = pending.get(message.id); pending.delete(message.id); clearTimeout(task.timer);
      message.error ? task.reject(new Error(JSON.stringify(message.error))) : task.resolve(message.result);
    }
    if (message.method === 'Runtime.exceptionThrown') exceptions.push(message.params.exceptionDetails);
  });
  const rpc = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const next = ++id;
    const timer = setTimeout(() => {pending.delete(next); reject(new Error('CDP timeout: ' + method));}, 12000);
    pending.set(next, {resolve, reject, timer});
    socket.send(JSON.stringify({id: next, method, params, ...(sessionId ? {sessionId} : {})}));
  });

  const viewports = [{name: 'desktop', width: 1440, height: 1050, mobile: false}, {name: 'mobile', width: 390, height: 844, mobile: true}, {name: 'narrow', width: 320, height: 740, mobile: true}, {name: 'tablet', width: 768, height: 1024, mobile: false}];
  const reports = [];
  for (const viewport of viewports) {
    const {browserContextId} = await rpc('Target.createBrowserContext');
    const {targetId} = await rpc('Target.createTarget', {url: 'about:blank', browserContextId});
    const {sessionId} = await rpc('Target.attachToTarget', {targetId, flatten: true});
    const call = (method, params) => rpc(method, params, sessionId);
    const evalJS = async expression => {
      const result = await call('Runtime.evaluate', {expression, awaitPromise: true, returnByValue: true});
      if (result.exceptionDetails) throw new Error('Browser evaluation failed: ' + JSON.stringify(result.exceptionDetails));
      return result.result.value;
    };
    const waitFor = async expression => {
      for (let n = 0; n < 100; n++) {
        try {if (await evalJS(expression)) return;}
        catch(error) {if (!/Cannot find context|Inspected target navigated or closed|Execution context was destroyed/.test(error.message)) throw error;}
        await pause(75);
      }
      throw new Error('Browser condition timed out: ' + expression);
    };
    await call('Page.enable'); await call('Runtime.enable');
    await call('Emulation.setDeviceMetricsOverride', {width: viewport.width, height: viewport.height, deviceScaleFactor: 1, mobile: viewport.mobile});
    await call('Emulation.setTouchEmulationEnabled', {enabled: viewport.mobile, maxTouchPoints: 1});
    // Phones report no hover and a coarse pointer, which picks the tap wording and touch-sized inputs.
    await call('Emulation.setEmulatedMedia', {features: viewport.mobile ? [{name: 'hover', value: 'none'}, {name: 'pointer', value: 'coarse'}] : []});
    const clockSource = date => `(() => {const NativeDate=Date;const reference=NativeDate.parse(${JSON.stringify(date+'T12:00:00Z')});window.Date=class extends NativeDate{constructor(...args){super(...(args.length?args:[reference]));}static now(){return reference;}};})();`;
    let clockId = (await call('Page.addScriptToEvaluateOnNewDocument', {source: clockSource('2026-10-02')})).identifier;
    const navigate = async date => {
      if (date) {
        await call('Page.removeScriptToEvaluateOnNewDocument', {identifier: clockId});
        clockId = (await call('Page.addScriptToEvaluateOnNewDocument', {source: clockSource(date)})).identifier;
      }
      await evalJS("if(document.body)delete document.body.dataset.ready");
      await call('Page.navigate', {url: pageURL});
      await waitFor("document.body?.dataset.ready === 'true'");
      await evalJS("document.documentElement.dataset.theme='light'");
      await evalJS('document.fonts.ready.then(()=>true)');
    };
    const saveScreenshot = async name => {
      const shot = await call('Page.captureScreenshot', {format: 'png', captureBeyondViewport: false});
      await fsp.writeFile(path.join(artifacts, name + '.png'), Buffer.from(shot.data, 'base64'));
    };
    const measure = `({rows:document.querySelectorAll('#mx tr.row').length,columns:document.querySelectorAll('#mx>thead th').length,width:document.documentElement.clientWidth,scrollWidth:document.documentElement.scrollWidth,priceFont:getComputedStyle(document.querySelector('td.c')).fontSize,fontFamily:getComputedStyle(document.body).fontFamily,headingSize:getComputedStyle(document.querySelector('h1')).fontSize,wrapWidth:document.querySelector('.wrap').getBoundingClientRect().width,rowHeight:document.querySelector('tr.row').getBoundingClientRect().height,visibleRows:[...document.querySelectorAll('#mx tr.row')].filter(r=>r.getBoundingClientRect().bottom<=innerHeight&&r.getBoundingClientRect().top>=0).length,summary:document.querySelector('#summary').innerText})`;
    await navigate();
    // Expected rows come from the page's own ranking: the priced models arena ranks, in rank order.
    const expected = await evalJS(`(async () => {
      const [d, r] = await Promise.all([fetch('v2-data.json').then(x => x.json()), fetch('v2-ranking.json').then(x => x.json())]);
      const hosted = k => Object.entries(d.models[k].platforms).some(([pl, c]) => pl !== 'official' && (c.status === 'priced' || c.status === 'dedicated' || (c.status === 'unverified' && c.available)));
      const keys = Object.keys(r.models).filter(k => d.models[k] && hosted(k)).sort((a, b) => r.models[a].rank - r.models[b].rank);
      const count = g => keys.filter(k => d.models[k].group === g).length;
      return {keys, all: keys.length, oss: count('oss'), anthropic: count('anthropic'), openai: count('openai'), google: count('google'), xai: count('xai'), other: count('other')};
    })()`);
    // Live display checks follow the reviewed dataset; fixed arithmetic cases live in unit fixtures.
    const data = await evalJS("fetch('v2-data.json').then(r=>r.json())");
    const cell = (key, platform='databricks') => data.models[key].platforms[platform];
    const chosen = (key, platform='databricks', asOf='2026-10-02') => M.cheapest(cell(key,platform),{asOf});
    const precise = value => value == null ? '—' : value.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:6});
    const checkMainRates = async (key, asOf='2026-10-02') => {
      const expected = chosen(key,'databricks',asOf);
      const actual = await evalJS(`[...document.querySelectorAll('tr[data-k="${key}"] td.c:first-of-type .io .i, tr[data-k="${key}"] td.c:first-of-type .io .o')].map(e=>Number(e.textContent))`);
      assert.equal(actual.length,2,key+' input and output cells');
      for(const [i, rate] of [expected.in,expected.out].entries())assert.ok(Math.abs(actual[i]-rate)<=Math.max(0.005,Math.abs(rate)*0.001),key+' displayed rate '+i);
    };
    const listed = key => expected.keys.includes(key);
    const toggle = key => evalJS(`document.querySelector('tr[data-k="${key}"] .mb').click()`);
    const rowCount = () => evalJS("document.querySelectorAll('#mx tr.row').length");
    const initial = await evalJS(measure);
    assert.equal(initial.rows, expected.all, viewport.name + ': All is the default view');
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#mx tr.row')].map(r=>r.dataset.k)"), expected.keys, viewport.name + ': arena rank order');
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#tabs .tab')].map(t=>t.dataset.g+(t.getAttribute('aria-pressed')==='true'?'*':''))"), ['all*', ...['oss','anthropic','openai','google','xai','other'].filter(g => expected[g])]);
    assert.match(await evalJS("document.querySelector('#rankSrc').textContent"), /ranked by arena\.ai Best \w+/);
    assert.doesNotMatch(await evalJS("document.querySelector('#rankSrc').textContent"), /\d{4}/, 'the verified date is the only header date');
    // The disclaimer shows at the top on every screen size, and in full in the footer.
    assert.equal(await evalJS("getComputedStyle(document.querySelector('.intref')).display !== 'none' && document.querySelector('.intref').textContent"), 'Public list prices · not an official quote');
    assert.match(await evalJS("document.querySelector('#disclaimer').textContent"), /Not an official Databricks publication, quote or offer/);
    assert.equal(await evalJS("document.querySelector('#builtby b').textContent + '|' + document.querySelector('#builtby').textContent"), 'Built by|Built by Peter Chan from Databricks in Sep 2026');
    assert.equal(initial.columns, 8, viewport.name + ': all seven providers stay visible');
    assert.ok(initial.scrollWidth <= initial.width, viewport.name + ': document overflow ' + JSON.stringify(initial));
    assert.ok(initial.visibleRows >= 14, viewport.name + ': compact information density ' + initial.visibleRows);
    // An Arena outage adds only a short marker, so it can never push rows off any screen and block the daily publish.
    const outage = (await call('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (...args) => {
        const response = await originalFetch(...args);
        if (!response.ok || !/v2-checks\\.json$/.test(String(args[0]).split('?')[0])) return response;
        const d = await response.json();
        d.ranking = {...d.ranking, last_successful_read:'2026-10-09', error:'Official dataset: HTTP Error 503: Service Temporarily Unavailable; Arena website: HTTP Error 403: Forbidden'};
        return new Response(JSON.stringify(d), {headers:{'Content-Type':'application/json'}});
      };
    })();`})).identifier;
    await navigate();
    const during = await evalJS(measure);
    assert.ok(during.visibleRows >= 14, viewport.name + ': compact information density during an Arena outage ' + during.visibleRows);
    assert.equal(await evalJS("document.querySelector('#rankSrc [role=status]').textContent"), 'saved order', viewport.name + ': outage marker');
    await call('Page.removeScriptToEvaluateOnNewDocument', {identifier: outage});
    await navigate();
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#mx>thead th .lg')].map(x=>x.textContent)"), ['Databricks','原廠 API','Fireworks','Azure Foundry','AWS Bedrock','Google Vertex','Alibaba']);
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#mx>thead th .sh')].map(x=>x.textContent)"), ['DBX','原廠','FW','Azure','AWS','GCP','Ali']);
    assert.deepEqual(await evalJS("[...document.querySelector('#sort').options].map(x=>x.textContent)"), ['Arena rank','Cheapest','Δ vs Databricks']);
    assert.match(await evalJS("document.querySelector('#rankNote').textContent"), /arena\.ai Best \w+/);
    // The expand instruction and controls remain visible without opening a panel by default.
    const hint = await evalJS("(()=>{const h=document.querySelector('#rowhint'),r=h.getBoundingClientRect(),t=document.querySelector('.tblwrap').getBoundingClientRect(),s=document.querySelector('#summary').getBoundingClientRect();return {text:h.innerText.replace(/\\s+/g,' ').trim(),position:getComputedStyle(h).position,gap:Math.round(t.top-r.bottom),belowSummary:r.top>=s.bottom-1,button:!!h.querySelector('button')};})()");
    assert.equal(hint.text, '+ '+(viewport.mobile ? 'Tap' : 'Click')+' any row to expand Cache · tiers · regions', viewport.name + ': hint wording');
    assert.ok(hint.position === 'static' && hint.belowSummary && hint.gap >= 0 && hint.gap <= 12 && !hint.button, viewport.name + ': hint sits above the table ' + JSON.stringify(hint));
    assert.equal(await evalJS("document.querySelectorAll('tr.detail').length"), 0, 'Start with the compact comparison');
    assert.equal(await evalJS("[...document.querySelectorAll('tr.row .mb')].every(b=>b.getAttribute('aria-expanded')==='false' && b.getAttribute('aria-label').startsWith('Show pricing details for ') && b.querySelector('.action-label').textContent==='Details' && b.querySelector('.action-icon').textContent==='+')"), true, 'Every model has a named expand control');
    assert.equal(await evalJS("[...document.querySelectorAll('tr.row .row-action')].every(a=>{const r=a.getBoundingClientRect(),c=a.closest('th').getBoundingClientRect();return r.width>=12 && r.height>=12 && r.left>=c.left && r.right<=c.right && r.top>=c.top && r.bottom<=c.bottom;})"), true, 'All disclosure controls fit inside their model column');
    assert.equal(await evalJS("(()=>{const tab=document.querySelector('[data-g=all]').getBoundingClientRect(),tabs=document.querySelector('#tabs').getBoundingClientRect();return tab.left>=tabs.left-1&&tab.right<=tabs.right+1;})()"), true, 'Selected family tab is visible');
    await saveScreenshot(viewport.name);

    // Search and family tabs; legacy hashes still select a family.
    if (listed('openai/gpt-6.1-sol')) {
      await evalJS("document.querySelector('#q').value='databricks-gpt-6-1-sol';document.querySelector('#q').dispatchEvent(new Event('input',{bubbles:true}));");
      assert.equal(await rowCount(), 1);
      assert.match(await evalJS("document.querySelector('#mx').innerText"), /GPT-6.1 Sol/);
      await checkMainRates('openai/gpt-6.1-sol');
    }
    await evalJS("document.querySelector('#q').value='';document.querySelector('#q').dispatchEvent(new Event('input',{bubbles:true}));location.hash='claude';");
    await waitFor("document.querySelector('[data-g=anthropic]').getAttribute('aria-pressed')==='true'");
    assert.equal(await rowCount(), expected.anthropic);
    if (listed('anthropic/claude-sonnet-5.5')) assert.match(await evalJS("document.querySelector('#mx').innerText"), /Sonnet 5.5/);
    for (const g of ['xai', 'google', 'oss', 'openai', 'other'].filter(g => expected[g])) {
      await evalJS(`document.querySelector('[data-g=${g}]').click()`);
      assert.equal(await rowCount(), expected[g], viewport.name + ': ' + g + ' rows');
    }
    await evalJS("document.querySelector('[data-g=all]').click()");

    if (listed('openai/gpt-6.1-sol')) {
      await toggle('openai/gpt-6.1-sol');
      const cache = await evalJS(`(()=>{const c=[...document.querySelectorAll('tr.detail .pcard')].find(c=>c.querySelector('h3>b').textContent==='原廠 API');return {headers:[...c.querySelectorAll('.pt thead th')].map(x=>x.innerText.trim()),base:[...c.querySelector('.pt tr.pick').querySelectorAll('td')].map(x=>x.textContent),overflow:document.documentElement.scrollWidth>innerWidth};})()`);
      assert.deepEqual(cache.headers.slice(-2), viewport.width <= 720 ? ['30m wr','12h wr'] : ['30m write','12h write']);
      const official = chosen('openai/gpt-6.1-sol','official');
      assert.deepEqual(cache.base, ['in','out','cache_read','cache_write','cache_write_12h'].map(k=>precise(official[k])));
      assert.equal(cache.overflow, false, viewport.name + ': expanded cache columns fit');
      await toggle('openai/gpt-6.1-sol');
    }

    // Discoverable controls support actual pointer/touch events and the keyboard, preserving focus.
    {
      const [first, second] = expected.keys.slice(0, 2);
      const activate = async selector => {
        await evalJS(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'})`);
        const point = await evalJS(`(()=>{const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2};})()`);
        if (viewport.mobile) {
          await call('Input.dispatchTouchEvent',{type:'touchStart',touchPoints:[point]});
          await call('Input.dispatchTouchEvent',{type:'touchEnd',touchPoints:[]});
        } else {
          await call('Input.dispatchMouseEvent',{type:'mousePressed',button:'left',clickCount:1,...point});
          await call('Input.dispatchMouseEvent',{type:'mouseReleased',button:'left',clickCount:1,...point});
        }
      };
      const control = key => `tr[data-k="${key}"] .mb`;
      const assertOpen = async key => {
        await waitFor(`document.querySelector(${JSON.stringify(control(key))}).getAttribute('aria-expanded')==='true'`);
        assert.equal(await evalJS(`document.querySelector(${JSON.stringify(control(key))}).querySelector('.action-icon').textContent`), '−');
        assert.equal(await evalJS(`document.querySelector(${JSON.stringify(control(key))}).querySelector('.action-label').textContent`), 'Close');
        assert.equal(await evalJS(`(()=>{const b=document.querySelector(${JSON.stringify(control(key))});return !!document.getElementById(b.getAttribute('aria-controls')) && b.getAttribute('aria-label').startsWith('Close pricing details for ');})()`), true);
      };
      await activate(control(first)+' .row-action');
      await assertOpen(first);
      await activate(control(second)+' .row-action');
      await assertOpen(second);
      assert.deepEqual(await evalJS("[...document.querySelectorAll('tr.detail')].map(d => d.previousElementSibling.dataset.k)"), [second], viewport.name + ': one row open');
      await activate(`tr[data-k="${second}"] td.c`);
      assert.equal(await evalJS("document.querySelectorAll('tr.detail').length"), 0);
      await evalJS(`document.querySelector(${JSON.stringify(control(first))}).focus()`);
      for (const key of ['Enter',' ']) {
        await call('Input.dispatchKeyEvent',{type:'keyDown',key,code:key==='Enter'?'Enter':'Space',windowsVirtualKeyCode:key==='Enter'?13:32,text:key==='Enter'?'\r':' '});
        await call('Input.dispatchKeyEvent',{type:'keyUp',key,code:key==='Enter'?'Enter':'Space',windowsVirtualKeyCode:key==='Enter'?13:32});
        if (key==='Enter') await assertOpen(first);
        else assert.equal(await evalJS("document.querySelectorAll('tr.detail').length"), 0, 'Space closes details');
        assert.equal(await evalJS(`document.activeElement===document.querySelector(${JSON.stringify(control(first))})`), true, 'Keyboard focus survives disclosure');
      }
      await evalJS('window.scrollTo(0,0)');
    }
    // Row details: one card per platform, in column order, each with a price table and where it runs.
    if (listed('deepseek/deepseek-v4-pro')) {
      await toggle('deepseek/deepseek-v4-pro');
      const detail = await evalJS(`({text:document.querySelector('#d-deepseek-deepseek-v4-pro').innerText,width:document.documentElement.clientWidth,scrollWidth:document.documentElement.scrollWidth,cards:[...document.querySelectorAll('#d-deepseek-deepseek-v4-pro .pcard h3>b')].map(x=>x.textContent),headers:[...document.querySelectorAll('#d-deepseek-deepseek-v4-pro .pcard:first-child .pt thead th')].map(x=>x.innerText.trim())})`);
      assert.match(detail.text, /Fireworks dedicated GPU deployment only/);
      assert.match(detail.text, /snapshot|checkpoint/);
      assert.match(detail.text, /verified 20\d\d-\d\d-\d\d/);
      assert.deepEqual(detail.cards, ['Databricks', '原廠 API', 'Azure Foundry', 'Alibaba'].filter(name => detail.text.includes(name)));
      assert.deepEqual(detail.headers.slice(1), viewport.width <= 720 ? ['Input','Output','Cache rd','Cache wr'] : ['Input','Output','Cache read','Cache write']);
      assert.match(detail.text, /HK/);
      assert.match(detail.text, /Taiwan/);
      assert.ok(detail.scrollWidth <= detail.width, viewport.name + ': expanded detail overflow');
      assert.equal(await evalJS("document.querySelector('tr[data-k=\"deepseek/deepseek-v4-pro\"] td.c:nth-of-type(4) .d')===null"), true);
      await toggle('deepseek/deepseek-v4-pro');
    }
    if (listed('moonshot/kimi-k3')) {
      await toggle('moonshot/kimi-k3');
      const kimi = await evalJS("document.querySelector('#d-moonshot-kimi-k3').innerText");
      assert.match(kimi, /Global CRIS/);
      for(const variant of cell('moonshot/kimi-k3','bedrock').variants.filter(v=>v.service_tier==='priority'))assert.ok(kimi.includes(precise(variant.cache_write)),'Priority cache-write rate rendered');
      assert.match(kimi, /Cross-geo/);
      assert.match(kimi, /Routed/);
      // The shaded row is the price the table compares: one per platform card.
      assert.equal(await evalJS("[...document.querySelectorAll('#d-moonshot-kimi-k3 .pcard')].every(c => c.querySelectorAll('tr.pick').length === 1)"), true);
      await toggle('moonshot/kimi-k3');
    }
    if (listed('google/gemini-3.1-pro')) {
      await toggle('google/gemini-3.1-pro');
      const storage=chosen('google/gemini-3.1-pro','official').cache_storage;
      assert.ok((await evalJS("document.querySelector('#d-google-gemini-3-1-pro').innerText")).includes('Cache storage $'+precise(storage)+' per 1M tokens per hour'));
      await toggle('google/gemini-3.1-pro');
    }
    if (listed('openai/gpt-6.1-sol')) {
      await toggle('openai/gpt-6.1-sol');
      const dbx=chosen('openai/gpt-6.1-sol');
      assert.deepEqual(await evalJS("[...document.querySelectorAll('#d-openai-gpt-6-1-sol .pcard.dbx tr.pick td')].map(e=>e.textContent)"),['in','out','cache_read','cache_write'].map(k=>precise(dbx[k])));
      assert.match(await evalJS("document.querySelector('#d-openai-gpt-6-1-sol').innerText"), /↳ >272K/);
      await evalJS("Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.copiedSummary=text;}}});document.querySelector('[data-copy=\"openai/gpt-6.1-sol\"]').click();");
      await waitFor("typeof window.copiedSummary==='string'");
      assert.ok((await evalJS('window.copiedSummary')).includes('Databricks: '+precise(dbx.in)+' / '+precise(dbx.out)));
      assert.match(await evalJS('window.copiedSummary'), /原廠 API: /);
      assert.match(await evalJS('window.copiedSummary'), /Price checked \d{4}-\d{2}-\d{2}/);
      assert.match(await evalJS('window.copiedSummary'), /arena\.ai Best \w+ #\d+/);
      assert.match(await evalJS('window.copiedSummary'), /Public list prices from official sources, via https?:\/\/\S+\/ on \d{4}-\d{2}-\d{2}\. Not an official quote\.$/);
      await toggle('openai/gpt-6.1-sol');
    }

    // Sorting / blend controls still work; private edits leave published counts intact.
    await evalJS("document.querySelector('#sort').value='price';document.querySelector('#sort').dispatchEvent(new Event('change',{bubbles:true}));document.querySelector('#sort').value='edge';document.querySelector('#sort').dispatchEvent(new Event('change',{bubbles:true}));document.querySelector('#sort').value='default';document.querySelector('#sort').dispatchEvent(new Event('change',{bubbles:true}));");
    assert.deepEqual(await evalJS("[...document.querySelectorAll('#mx tr.row')].map(r=>r.dataset.k)"), expected.keys, viewport.name + ': arena rank order restored');
    // The page is read-only: no price inputs or edit controls, and old personal prices are cleared.
    assert.equal(await evalJS("document.querySelectorAll('input:not(#q), #editBtn, #resetBtn, [data-e]').length"), 0, viewport.name + ': read-only');
    assert.equal(await evalJS("localStorage.getItem('llm-pricing-v2-overrides')"), null);
    await evalJS("document.querySelector('#blend').value='1';document.querySelector('#blend').dispatchEvent(new Event('change',{bubbles:true}));document.querySelector('#blend').value='3';document.querySelector('#blend').dispatchEvent(new Event('change',{bubbles:true}));document.documentElement.dataset.theme='dark';window.scrollTo(0,0);");
    await saveScreenshot(viewport.name + '-dark');
    const finalWidth = await evalJS('({width:document.documentElement.clientWidth,scrollWidth:document.documentElement.scrollWidth})');
    assert.ok(finalWidth.scrollWidth <= finalWidth.width, viewport.name + ': final document overflow');

    if (viewport.name === 'desktop') {
      await navigate('2026-10-30');
      // Fireworks removed Inkling's serverless offer, so no compared platform hosts it after the
      // Databricks retirement: the row is hidden. DeepSeek V4 Pro retires the same day but stays hosted.
      if (listed('tml/inkling')) assert.equal(await evalJS("document.querySelector('tr[data-k=\"tml/inkling\"]') === null"), true, 'inkling hidden once no compared platform hosts it');
      if (listed('deepseek/deepseek-v4-pro')) assert.equal(await evalJS("document.querySelector('tr[data-k=\"deepseek/deepseek-v4-pro\"] td.c').innerText.trim()"), '✕');
      await navigate('2027-02-01');
      for(const key of ['google/gemini-3.1-pro','google/gemini-3.8-flash','xai/grok-4.6'])if(listed(key))await checkMainRates(key,'2027-02-01');
      await call('Page.removeScriptToEvaluateOnNewDocument', {identifier: clockId});
      clockId = (await call('Page.addScriptToEvaluateOnNewDocument', {source: clockSource('2026-10-02')})).identifier;
    }
    if (viewport.name === 'desktop') {
      // Region updates cannot refresh price verification during a failed price read.
      const key = await evalJS(`(async () => {
        const d = await fetch('v2-data.json').then(r => r.json());
        return ${JSON.stringify(expected.keys)}.find(k => d.models[k].platforms.databricks.status === 'priced');
      })()`);
      assert.ok(key, 'a listed Databricks price is available for the verification test');
      const probe = (await call('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        window.fetch = async (...args) => {
          const response = await originalFetch(...args), file = String(args[0]).split('?')[0];
          if (!response.ok || !/v2-(data|checks)\\.json$/.test(file)) return response;
          const d = await response.json(), key = ${JSON.stringify(key)};
          if (file.endsWith('v2-data.json')) {
            d.models[key].platforms.databricks.pricing_checked_at = '2026-10-01';
            d.models[key].platforms.databricks.endpoints.checked_at = '2026-10-11';
          } else {
            d.cells[key + '|databricks'] = {verified:'2026-10-01', unchecked:['dbx-proprietary']};
            d.ranking = {last_successful_read:'2026-10-09', error:'HTTP 403 "><img src=x onerror=window.rankingInjection=true>'};
          }
          return new Response(JSON.stringify(d), {headers:{'Content-Type':'application/json'}});
        };
      })();`})).identifier;
      await navigate('2026-10-11');
      assert.equal(await evalJS("document.querySelector('#rankSrc [role=status]').textContent"), 'saved order');
      assert.match(await evalJS("document.querySelector('#rankNote').textContent"), /Ranking update unavailable: showing the saved order, last checked 9 Oct 2026\./);
      assert.match(await evalJS("document.querySelector('#rankSrc [role=status]').title"), /last checked 9 Oct 2026\. HTTP 403/);
      assert.equal(await evalJS("Boolean(window.rankingInjection) || !!document.querySelector('[role=status] img')"), false, 'ranking error text is escaped');
      await toggle(key);
      const checked = await evalJS("document.querySelector('tr.detail .pcard.dbx .chk').textContent");
      assert.match(checked, /verified 2026-10-01/);
      assert.match(checked, /regions checked 2026-10-11/);
      assert.doesNotMatch(checked, /verified 2026-10-11/);
      await call('Page.removeScriptToEvaluateOnNewDocument', {identifier: probe});
      const healthy = (await call('Page.addScriptToEvaluateOnNewDocument', {source: `(() => {
        const originalFetch = window.fetch.bind(window);
        window.fetch = async (...args) => {
          const response = await originalFetch(...args);
          if (!response.ok || !/v2-checks\\.json$/.test(String(args[0]).split('?')[0])) return response;
          const d = await response.json();
          d.ranking = {last_successful_read:'2026-10-16', published_at:'2026-10-13'};
          return new Response(JSON.stringify(d), {headers:{'Content-Type':'application/json'}});
        };
      })();`})).identifier;
      await navigate('2026-10-16');
      assert.match(await evalJS("document.querySelector('#rankNote').textContent"), /Ranking last checked 16 Oct 2026; Arena published 13 Oct 2026/);
      assert.equal(await evalJS("Boolean(document.querySelector('.rev[role=status]'))"), false, 'an older publication is available after a successful read');
      await call('Page.removeScriptToEvaluateOnNewDocument', {identifier: healthy});
      // Links to the earlier v2.html address land on the default page, keeping the family tab.
      await call('Page.navigate', {url: new URL('v2.html#oss', pageURL).href});
      await waitFor("document.body && document.body.dataset.ready === 'true' && !location.pathname.endsWith('v2.html')");
      assert.match(await evalJS('location.pathname + location.hash'), /\/#oss$/);
      assert.equal(await evalJS("document.querySelector('[data-g=oss]').getAttribute('aria-pressed')"), 'true');
    }
    reports.push({viewport, initial, expected: expected.all, integration: 'passed'});
    console.log(`${viewport.name}: ${initial.columns - 1} providers, ${initial.visibleRows} visible rows, no document overflow; details, filters and pricing checks passed.`);
    await rpc('Target.disposeBrowserContext', {browserContextId});
  }
  assert.equal(exceptions.length, 0, 'Uncaught browser exceptions: ' + JSON.stringify(exceptions));
  await fsp.writeFile(path.join(artifacts, 'browser-report.json'), JSON.stringify({reports, exceptions}, null, 2) + '\n');
  console.log('Browser artifacts: ' + artifacts);
} finally {
  if (socket) socket.close();
  for (const task of pending.values()) clearTimeout(task.timer);
  server.close();
  proc.kill('SIGTERM');
  const cleanupTimer = setTimeout(() => {if (proc.exitCode == null) proc.kill('SIGKILL');}, 1000);
  cleanupTimer.unref();
}
