'use strict';
// Optional browser runner. Fulfil every request from the isolated EPUB copy.
const fs = require('node:fs');
const path = require('node:path');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const origin = 'https://intoepub.invalid/';
const types = {'.xhtml':'application/xhtml+xml', '.css':'text/css', '.jpg':'image/jpeg',
  '.jpeg':'image/jpeg', '.png':'image/png', '.webp':'image/webp', '.svg':'image/svg+xml',
  '.woff':'font/woff', '.woff2':'font/woff2', '.ttf':'font/ttf', '.otf':'font/otf'};
const urlFor = name => new URL(name.split('/').map(encodeURIComponent).join('/'), origin).href;

async function localOnly(route) {
  const url = new URL(route.request().url());
  if (url.origin + '/' !== origin) return route.abort();
  const name = decodeURIComponent(url.pathname.slice(1));
  const target = path.resolve(input.root, name);
  const mime = types[path.extname(name).toLowerCase()];
  if (!target.startsWith(input.root + path.sep) || !mime || !fs.existsSync(target)) return route.abort();
  await route.fulfill({path:target, contentType:mime, headers:{
    'Content-Security-Policy': "default-src 'none'; img-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'"
  }});
}

// This function runs in the document. CSS pixels avoid assumptions about the device scale.
async function measure({scale, theme}) {
  const body = document.body, root = document.documentElement;
  const dark = theme === 'dark';
  for (const el of [body, root]) {
    el.style.setProperty('color', dark?'#eee':'#111', 'important');
    el.style.setProperty('background-color', dark?'#171717':'#fff', 'important');
  }
  body.style.setProperty('font-size',scale+'%','important');
  await Promise.all(Array.from(document.images, img => img.decode().catch(()=>null)));
  await document.fonts.ready;
  const errors = [], width = root.clientWidth;
  if(root.scrollWidth > width + 1) errors.push('Document overflows by '+(root.scrollWidth-width)+' px');
  for (const el of document.querySelectorAll('table,pre,figure,img,math,ul,ol,figcaption')) {
    const rect = el.getBoundingClientRect();
    if(rect.right > width + 1 || rect.left < -1 || el.scrollWidth > el.clientWidth + 1)
      errors.push('Clipped or overflowing '+el.localName+' '+(el.id||''));
    if(el.localName==='img' && (!el.naturalWidth || !rect.width)) errors.push('Unreadable image '+el.getAttribute('src'));
  }
  const indents = {};
  for (const el of document.querySelectorAll('p.interview,p.verse,p.speech,p.stage,p.bibliography')) {
    const css = getComputedStyle(el);
    const role = ['interview','verse','speech','stage','bibliography'].find(name=>el.classList.contains(name));
    const em = parseFloat(css.textIndent)/parseFloat(css.fontSize);
    if (!(role in indents)) indents[role]=Number(em.toFixed(3));
    const chinese = /^zh/i.test(root.getAttribute('lang')||root.getAttribute('xml:lang')||'');
    if((role==='interview' && chinese && em < 0.1) || (role==='bibliography' && em>=0)
      || (['verse','speech','stage'].includes(role) && Math.abs(em) > .05)) {
      errors.push('Unexpected '+role+' indent '+em.toFixed(2)+'em');
    }
  }
  // Some paginating readers impose img {max-width: <column> !important}.
  // This can enlarge artwork without producing horizontal overflow. Compare
  // actual widths in one batch, then restore the author's inline styles.
  const images = Array.from(document.querySelectorAll('figure img'), img => ({
    img, style: img.getAttribute('style'), before: img.getBoundingClientRect().width
  })).filter(({before}) => before > 0 && before + 1 < width);
  const widthWarnings = [];
  try {
    for (const {img} of images) img.style.setProperty('max-width', width+'px', 'important');
    for (const {img, before} of images) {
      const after = img.getBoundingClientRect().width;
      if (after > before + 1) {
        widthWarnings.push({src:img.getAttribute('src'), before, after});
      }
    }
  } finally {
    for (const {img, style} of images) {
      if (style === null) img.removeAttribute('style');
      else img.setAttribute('style', style);
    }
  }
  return {errors:[...new Set(errors)], indents, widthWarnings};
}

function sample(items) {
  const n=input.limit;
  if(!n || n>=items.length)return items;
  return Array.from({length:n},(_,i)=>items[Math.round(i*(items.length-1)/Math.max(n-1,1))]);
}

async function follow(page, link, expected) {
  if (new URL(expected).origin+'/' !== origin) throw Error('External reading link');
  await link.click({timeout:5000});
  await page.waitForURL(expected,{timeout:5000});
  const id = decodeURIComponent(new URL(expected).hash.slice(1));
  if(id && !await page.evaluate(id=>!!document.getElementById(id),id))throw Error('Missing link target '+id);
}

async function checkLinks(page, report, notes) {
  const nav=urlFor(input.nav);
  await page.goto(nav);
  const entries=page.locator('nav:visible');
  const tocIndex=await entries.evaluateAll(nodes=>nodes.findIndex(e=>e.getAttribute('epub:type')?.split(/\s+/).includes('toc')));
  if(tocIndex<0) throw Error('No visible table of contents');
  const anchors=entries.nth(tocIndex).locator('a[href]');
  const urls=await anchors.evaluateAll(nodes=>nodes.map((a,i)=>({i,url:a.href})));
  if(!urls.length)throw Error('No clickable table of contents entries');
  for(const item of sample(urls)){
    await follow(page,anchors.nth(item.i),item.url);
    report.navigation_clicks++;
    await page.goto(nav);
  }
  for(const note of sample(notes)){
    await page.goto(note.doc);
    const ref=page.locator('a[href]').nth(note.i);
    await follow(page,ref,note.url);
    const dest=decodeURIComponent(new URL(note.url).hash.slice(1));
    const back=await page.evaluate(({dest,target})=>{
      const element=document.getElementById(dest);
      return [...document.querySelectorAll('a[href]')].findIndex(a=>element.contains(a)&&a.href===target);
    },{dest,target:note.target});
    if(back<0)throw Error('No usable return link for '+note.target);
    await follow(page,page.locator('a[href]').nth(back),note.target);
    report.note_round_trips++;
  }
}

async function main(){
  const modulePath = require.resolve('playwright',{paths:[process.cwd(),__dirname]});
  const launchOptions = {headless:true};
  const executable = process.env.INTOEPUB_CHROMIUM_EXECUTABLE;
  if (executable) {
    if (!path.isAbsolute(executable))
      throw Error('INTOEPUB_CHROMIUM_EXECUTABLE must be an absolute path to Chromium.');
    launchOptions.executablePath = executable;
  }
  const browser=await require(modulePath).chromium.launch(launchOptions);
  try {
    const ctx=await browser.newContext({javaScriptEnabled:false, serviceWorkers:'block'});
    await ctx.route('**/*',localOnly);
    const page=await ctx.newPage(), notes=[];
    const report={browser:'Chromium '+browser.version(),cases:[],failures:[],navigation_clicks:0,note_round_trips:0};
    for(const name of input.chapters){
      const doc=urlFor(name);
      await page.goto(doc);
      notes.push(...await page.evaluate(doc=>Array.from(document.querySelectorAll('a[href]'),(a,i)=>
        a.getAttribute('epub:type')?.split(/\s+/).includes('noteref')?
          {doc,i,url:a.href,target:doc+'#'+encodeURIComponent(a.id)}:null).filter(Boolean),doc));
      for(const width of [320,430]){
        await page.setViewportSize({width,height:760});
        for(const scale of [80,100,160])for(const theme of ['light','dark']){
          await page.emulateMedia({colorScheme:theme});
          const metrics=await page.evaluate(measure,{scale,theme});
          const result={document:name,width,scale,theme,...metrics};
          if(metrics.errors.length){
            report.failures.push(report.cases.length);
            if(report.failures.length<=8){
              fs.mkdirSync(input.output,{recursive:true});
              result.screenshot='failure-'+report.failures.length+'.png';
              await page.screenshot({path:path.join(input.output,result.screenshot)});
            }
          }
          report.cases.push(result);
        }
      }
    }
    try {
      await checkLinks(page,report,notes);
    } catch (error) {
      report.link_error = error.message;
      fs.mkdirSync(input.output,{recursive:true});
      await page.screenshot({path:path.join(input.output,'link-error.png')});
    }
    process.stdout.write(JSON.stringify(report));
  }finally{await browser.close();}
}

main().catch(err=>{
  console.error(err.code==='MODULE_NOT_FOUND'?'Install Playwright in the working directory and its Chromium browser for layout.':err.message);
  process.exitCode=1;
});
