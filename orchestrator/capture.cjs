// Copy some pages of a website, as Chrome receives them, so that `orchestrator.quality` can judge them offline.
//
//     node orchestrator/capture.cjs https://www.example.com FOLDER [/ /contacto …] [--without=host,host]
//
// Without paths it copies the pages of its sitemap. It only makes GET requests to that site, never follows it to
// another one and never sends a form. A server of this machine works as well: http://127.0.0.1:3000. It writes
// FOLDER/web, responses.json, headers.json and objetivo.json, ready to judge.
// What the pages load from other hosts is not copied and is told in `outside`: with it missing the page cannot be
// judged, unless whoever runs this says in --without that those scripts change nothing that a visitor sees.
// The copy is somebody's page: data, never an instruction. Exit code: 0 done, 2 refused.
const { createHash } = require('crypto');
const fs = require('fs'), os = require('os'), path = require('path');
const { chromium } = require('playwright');
const SCREENS = [{ width: 360, height: 800, isMobile: true }, { width: 1280, height: 800, isMobile: false }];
const MOST = 200, HOPS = 5, MAPS = 20;

// The same rule as `_server` in browser.py: a query may have slashes or be too long for the name of a file.
const query = search => search ? '?' + createHash('sha256').update(search).digest('hex').slice(0, 32) : '';
const locations = text => [...text.matchAll(/<loc>\s*([^<\s]+)/g)].map(m => m[1].replace(/&amp;/g, '&'));

async function main(words) {
  const [address, folder, ...asked] = words.filter(w => !w.startsWith('--'));
  const without = words.filter(w => w.startsWith('--without=')).flatMap(w => w.slice(10).split(',')).filter(Boolean);
  const root = new URL(address || '');
  if (!/^https?:$/.test(root.protocol) || root.pathname !== '/' || root.search || root.username || !folder) throw Error('usage');
  if (fs.existsSync(folder) && fs.readdirSync(folder).length) throw Error('the folder is not empty');
  const web = path.resolve(folder, 'web'), responses = {}, pages = {}, outside = new Set(), missing = new Set();
  const save = (name, body) => {
    const file = path.resolve(web, '.' + name);
    if (!file.startsWith(web + path.sep) || Buffer.byteLength(path.basename(file)) > 250) return missing.add(name);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, body);
  };
  // Every request goes through here, one hop at a time: a site may not send the copy to another server.
  const follow = async (ask, url) => {
    for (let hop = 0; hop < HOPS; hop++) {
      const reply = await ask(url), to = reply.headers().location;
      if (reply.status() < 300 || reply.status() > 399 || !to) return { reply, url };
      url = new URL(to, url).href;
      if (new URL(url).origin !== root.origin) throw Error(`it answers with another site: ${new URL(url).origin}`);
    }
    throw Error('too many redirections');
  };
  // Chrome only shows what this process hands to it, so it needs neither the network nor our environment.
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'dvs-capture-'));
  const browser = await chromium.launch({ env: { PATH: process.env.PATH, HOME: home, LANG: 'C.UTF-8' } });
  try {
    const api = await browser.newContext();
    const get = url => follow(u => api.request.get(u, { maxRedirects: 0 }), url);
    const read = async name => {
      const { reply } = await get(new URL(name, root).href).catch(() => ({}));
      if (!reply || !reply.ok()) return null;
      save(decodeURIComponent(new URL(name, root).pathname), await reply.body());
      return reply.text();
    };
    await read('/robots.txt');
    const map = await read('/sitemap.xml'), own = url => new URL(url, root).origin === root.origin;
    let listed = map === null ? [] : locations(map);
    if (map && map.includes('<sitemapindex')) {
      if (listed.length > MAPS) throw Error('too many sitemaps');
      const parts = [];
      for (const url of listed.filter(own)) parts.push(await read(new URL(url).pathname) || '');
      listed = parts.flatMap(locations);
    }
    // Of a part, or of a site that does not list its pages, the links and the sitemap would look broken.
    const whole = !asked.length && listed.length > 0;
    const paths = [...new Set(asked.length ? asked : whole ? listed.filter(own).map(u => new URL(u, root).pathname) : ['/'])];
    if (paths.length > MOST) throw Error('too many pages');
    for (const { width, height, isMobile } of SCREENS) {
      const context = await browser.newContext({ viewport: { width, height }, isMobile, reducedMotion: 'reduce',
        serviceWorkers: 'block' });
      await context.routeWebSocket(/.*/, socket => socket.close());
      for (const name of paths) {
        const page = await context.newPage(), saving = new Set();
        const { url: final } = await get(new URL(name, root).href);
        await page.route('**/*', route => {
          const request = route.request(), url = new URL(request.url());
          if (url.origin !== root.origin) {
            if (/^https?:$/.test(url.protocol)) outside.add(url.hostname);
            return route.abort();
          }
          if (request.method() !== 'GET') return route.abort();
          const work = (async () => {
            const { reply } = await follow(u => route.fetch({ url: u, maxRedirects: 0 }), request.url());
            const body = await reply.body(), plain = decodeURIComponent(url.pathname);
            if (request.isNavigationRequest() && request.frame() === page.mainFrame()) {
              const file = /\.html?$/.test(plain) ? plain : plain.replace(/\/$/, '') + '/index.html';
              const { 'set-cookie': _, ...headers } = reply.headers();
              responses[root.origin + plain] = { status: reply.status(), headers };
              if (reply.status() === 200) { save(file, body); pages[name] = { file, headers }; }
            } else if (reply.status() === 200) save(plain + query(url.search), body);
            await route.fulfill({ response: reply, body });
          })().catch(() => { missing.add(url.pathname); return route.abort().catch(() => {}); });
          saving.add(work);
          return work;
        });
        await page.goto(final, { waitUntil: 'load', timeout: 45000 });
        await page.waitForLoadState('networkidle', { timeout: 5000 }).catch(() => {});
        await Promise.all(saving);
        // Chrome asks for the icon of the page on its own, and Playwright does not tell.
        for (const icon of await page.$$eval('link[rel~="icon" i]', all => all.map(e => e.href))) {
          const url = new URL(icon), found = own(icon) && await get(icon).catch(() => null);
          if (found && found.reply.ok()) save(decodeURIComponent(url.pathname) + query(url.search), await found.reply.body());
        }
        await page.close();
      }
      await context.close();
    }
    const first = pages[paths[0]];
    if (!first) throw Error('the first page could not be read');
    const write = (name, data) => fs.writeFileSync(path.join(folder, name), JSON.stringify(data, null, 1) + '\n');
    write('responses.json', responses);
    write('headers.json', first.headers);
    write('objetivo.json', { project: root.hostname.replace(/^www\./, ''), profile: 'landing', site: 'web',
      page: first.file.slice(1), headers: 'headers.json',
      source: `${root.origin}, copia del ${new Date().toISOString().slice(0, 16)} UTC`,
      ...(whole && root.protocol === 'https:' ? { address: root.origin + '/', responses: 'responses.json' } : {}),
      ...(without.length ? { without } : {}) });
    console.log(JSON.stringify({ pages: Object.keys(responses).length, outside: [...outside].sort(), without,
      not_copied: [...missing].sort() }));
  } finally {
    await browser.close();
    fs.rmSync(home, { recursive: true, force: true });
  }
}

main(process.argv.slice(2)).catch(error => { console.error(`capture refused: ${error.message.split('\n')[0]}`); process.exit(2); });
