// Valgfri ende-til-ende-test af hjemmesiden i en rigtig browser (Google Chrome).
//
//   npm install --no-save playwright-core
//   node tests/browser.e2e.mjs [mappe-til-skærmbilleder]
//
// Hjemmesiden i docs/ serveres lokalt. songs.json erstattes af SYNTETISKE testdata,
// og Spotify/YouTube erstattes af stub-sider, så testen ikke kræver internet.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

let chromium;
try {
  ({ chromium } = await import('playwright-core'));
} catch {
  console.log('SPRUNGET OVER: playwright-core er ikke installeret (npm install --no-save playwright-core).');
  process.exit(0);
}

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'docs');
const SHOTS = process.argv[2] || null;
const CHROME = process.env.CHROME_PATH || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const SP = (n) => `https://open.spotify.com/track/TEST${String(n).padStart(18, '0')}`;
const YT = (n) => `https://www.youtube.com/watch?v=TEST${String(n).padStart(7, '0')}`;
const TEST_DB = {
  '0001': { spotify: SP(1), youtube: YT(1) },
  '0002': { spotify: SP(2), youtube: null },
  '0003': { spotify: null, youtube: YT(3) },
  '0004': { spotify: 'https://evil.example/track/1', youtube: null }
};

// Kodede svar som i data/answers.json (samme kode som tools/core.py → encode_answer).
function encodeAnswer(id, year, artist, title) {
  const plain = Buffer.from(JSON.stringify([year, artist, title]), 'utf8');
  let state = 0x811C9DC5;
  for (const b of Buffer.from('tonatid:' + id, 'utf8')) state = Math.imul(state ^ b, 0x01000193) >>> 0;
  const out = Buffer.alloc(plain.length);
  for (let i = 0; i < plain.length; i++) {
    state = (Math.imul(state, 1103515245) + 12345) >>> 0;
    out[i] = plain[i] ^ (state >>> 24);
  }
  return out.toString('base64');
}
const ANSWERS = {
  '0001': [1971, 'TEST Listafólk 1', 'Testsangur 1'],
  '0002': [1985, 'TEST Ðóra á Ørindi', 'Testsangur um ævi'],
  '0003': [2003, 'TEST Listafólk 3', 'Testsangur 3'],
  '0004': [1999, 'TEST Listafólk 4', 'Testsangur 4']
};
const TEST_ANSWERS = Object.fromEntries(Object.entries(ANSWERS).map(([id, a]) => [id, encodeAnswer(id, ...a)]));
const LINKS = { '0001': SP(1), '0002': SP(2), '0003': YT(3) };  // med Spotify som valg

// ---- lille statisk server til docs/
const TYPES = { '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript',
  '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.woff2': 'font/woff2' };
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x');
  let file = path.join(ROOT, decodeURIComponent(url.pathname));
  if (!file.startsWith(ROOT)) { res.writeHead(403).end(); return; }
  if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, 'index.html');
  fs.readFile(file, (err, data) => {
    if (err) { res.writeHead(404).end('not found'); return; }
    res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }).end(data);
  });
});
await new Promise((r) => server.listen(0, '127.0.0.1', r));
const BASE = `http://127.0.0.1:${server.address().port}/`;

const browser = await chromium.launch({ executablePath: CHROME, headless: true });
const results = [];

async function scenario(name, fn, { db = TEST_DB, answers = TEST_ANSWERS, mobile = true } = {}) {
  const context = await browser.newContext(mobile
    ? { viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, locale: 'fo-FO' }
    : { viewport: { width: 1280, height: 900 } });
  // Stub for musiktjenesterne – ingen rigtige netværkskald.
  await context.route(/^https:\/\/(open\.spotify\.com|www\.youtube\.com|music\.youtube\.com)\//, (route) =>
    route.fulfill({ contentType: 'text/html', body: '<title>STUB</title>STUB' }));
  if (db === 'missing') {
    await context.route('**/data/songs.json', (route) => route.fulfill({ status: 404, body: 'nope' }));
  } else if (db === 'offline') {
    await context.route('**/data/songs.json', (route) => route.abort('internetdisconnected'));
  } else {
    await context.route('**/data/songs.json', (route) => route.fulfill({ json: db }));
  }
  await context.route('**/data/answers.json', (route) => (answers === 'missing'
    ? route.fulfill({ status: 404, body: 'nope' })
    : route.fulfill({ json: answers })));
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  try {
    await fn(page, context);
    if (errors.length) throw new Error('JavaScript-fejl: ' + errors.join('; '));
    results.push([true, name]);
    console.log(`  ✔ ${name}`);
  } catch (e) {
    results.push([false, name]);
    console.log(`  ✖ ${name}\n      ${e.message.split('\n')[0]}`);
  } finally {
    await context.close();
  }
}

function expect(cond, msg) { if (!cond) throw new Error(msg); }
const visibleText = (page, sel) => page.locator(sel).innerText();

console.log(`Browsertest af ${ROOT} (${BASE})`);

await scenario('Gyldigt id viderestiller automatisk til Spotify (standard)', async (page) => {
  await page.goto(BASE + '?id=1');
  await page.waitForURL(SP(1), { timeout: 5000 });
});

await scenario('Valg af YouTube huskes og bruges', async (page) => {
  await page.goto(BASE);
  await page.locator('label.choice:has-text("YouTube")').click();
  expect(await page.evaluate(() => localStorage.getItem('tonatid.service')) === 'youtube', 'gemmes ikke');
  await page.reload();
  expect(await page.locator('input[value="youtube"]').isChecked(), 'valget huskes ikke efter genindlæsning');
  await page.goto(BASE + '?id=0001');
  await page.waitForURL(YT(1), { timeout: 5000 });
});

await scenario('Valg af Spotify og "Sjálvvirkið"', async (page) => {
  await page.goto(BASE);
  expect(await page.locator('input[value="spotify"]').isChecked(), 'Spotify er ikke standard');
  await page.locator('label.choice:has-text("Sjálvvirkið")').click();
  expect((await visibleText(page, '#service-hint')).includes('Spælið velur'), 'forklaring mangler');
  await page.goto(BASE + '?id=0001');
  await page.waitForURL(SP(1), { timeout: 5000 });
});

await scenario('Alternativt link, når det foretrukne mangler (Spotify → YouTube)', async (page) => {
  await page.goto(BASE + '?id=0003');
  await page.waitForURL(YT(3), { timeout: 5000 });
});

await scenario('Alternativt link, når det foretrukne mangler (YouTube → Spotify)', async (page) => {
  await page.addInitScript(() => localStorage.setItem('tonatid.service', 'youtube'));
  await page.goto(BASE + '?id=0002');
  await page.waitForURL(SP(2), { timeout: 5000 });
});

await scenario('Ugyldigt id viser fejl', async (page) => {
  await page.goto(BASE + '?id=abc');
  expect((await visibleText(page, '#error-title')) === 'Ógyldugt kortnummar', 'forkert fejltekst');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'mobil-fejl.png') });
});

await scenario('Ukendt kortnummer viser fejl og ingen sanginfo', async (page) => {
  await page.goto(BASE + '?id=9999');
  expect((await visibleText(page, '#error-title')) === 'Kortið finst ikki', 'forkert fejltekst');
  expect((await visibleText(page, '#error-text')).includes('9999'), 'nummeret vises ikke');
});

await scenario('Link til ikke-godkendt domæne afvises', async (page) => {
  await page.goto(BASE + '?id=0004');
  expect((await visibleText(page, '#error-title')) === 'Leinkjan kann ikki opnast', 'forkert fejltekst');
  expect(page.url().startsWith(BASE), 'siden forlod domænet');
});

await scenario('Manglende songs.json', async (page) => {
  await page.goto(BASE + '?id=0001');
  expect((await visibleText(page, '#error-title')) === 'Sangskráin manglar', 'forkert fejltekst');
}, { db: 'missing' });

await scenario('Netværksfejl viser "Royn aftur"', async (page) => {
  await page.goto(BASE + '?id=0001');
  await page.locator('#play-error').waitFor({ state: 'visible' });
  expect(/samband/i.test(await visibleText(page, '#error-title')), 'forkert fejltekst');
  expect(await page.locator('#retry').isVisible(), 'knappen mangler');
}, { db: 'offline' });

await scenario('Viderestilling, der ikke gennemføres, viser manuel knap', async (page, context) => {
  await context.unroute(/^https:\/\/(open\.spotify\.com|www\.youtube\.com|music\.youtube\.com)\//);
  // 204 = intet indhold: browseren bliver på siden, som når viderestillingen ikke gennemføres.
  await context.route(/^https:\/\/open\.spotify\.com\//, (route) => route.fulfill({ status: 204 }));
  await page.goto(BASE + '?id=0002');
  await page.locator('#play-fallback').waitFor({ state: 'visible', timeout: 5000 });
  const link = page.locator('#fallback-link');
  expect((await link.getAttribute('href')) === SP(2), 'knappen peger forkert');
  expect((await link.innerText()) === 'Opna í Spotify', 'forkert knaptekst');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'mobil-knap.png') });
});

await scenario('Manuel indtastning: fejl, og gyldigt nummer åbner sangen i ny fane', async (page, context) => {
  await page.goto(BASE);
  const input = page.locator('#card-id');
  await input.fill('abc');
  await page.locator('#manual button').click();
  expect((await visibleText(page, '#manual-error')).includes('bert tøl'), 'ingen fejl for bogstaver');
  await input.fill('9999');
  await page.locator('#manual button').click();
  await page.locator('#manual-error:has-text("9999")').waitFor();
  await input.fill('3');   // kun YouTube-link → alternativ tjeneste
  const [tab] = await Promise.all([context.waitForEvent('page'), page.locator('#manual button').click()]);
  await tab.waitForLoadState();
  expect(tab.url() === YT(3), `ny fane har forkert adresse: ${tab.url()}`);
  expect(page.url() === BASE, 'forsiden blev ikke stående');
  const note = await visibleText(page, '#manual-result');
  expect(note.includes('0003') && note.includes('YouTube') && note.includes('onga leinkju til Spotify'),
    `forkert besked: ${note}`);
  expect((await input.inputValue()) === '', 'nummeret blev ikke ryddet');
  expect(!(await page.locator('#manual-open').isVisible()), 'reserveknappen vises, selvom fanen åbnede');
  await tab.close();
  await input.fill('1');
  const [tab2] = await Promise.all([context.waitForEvent('page'), input.press('Enter')]);
  await tab2.waitForLoadState();
  expect(tab2.url() === SP(1), `Enter åbnede forkert: ${tab2.url()}`);
});

await scenario('Manuel indtastning: sangskráin kommer for sent → knap, der åbner i ny fane', async (page, context) => {
  await page.route('**/data/songs.json', async (route) => {
    await new Promise((r) => setTimeout(r, 1500));
    await route.fulfill({ json: TEST_DB });
  });
  await page.goto(BASE);
  await page.locator('#card-id').fill('2');
  await page.locator('#manual button').click();
  const open = page.locator('#manual-open');
  await open.waitFor({ state: 'visible' });
  expect((await open.innerText()) === 'Opna kort 0002 í Spotify', `forkert knaptekst: ${await open.innerText()}`);
  expect((await open.getAttribute('href')) === SP(2) && (await open.getAttribute('target')) === '_blank',
    'knappen peger forkert eller åbner ikke i ny fane');
  const [tab] = await Promise.all([context.waitForEvent('page'), open.click()]);
  await tab.waitForLoadState();
  expect(tab.url() === SP(2), `ny fane har forkert adresse: ${tab.url()}`);
  expect(page.url() === BASE, 'forsiden blev ikke stående');
});

const cardId = async (page) => (await visibleText(page, '#draw-card')).replace(/^Kort\s+/, '');

await scenario('Tak eitt kort: vindue, sangen i ny fane, svar og næste kort', async (page, context) => {
  await page.goto(BASE);
  await page.locator('#draw').click();
  await page.locator('#draw-dialog').waitFor({ state: 'visible' });
  const id = await cardId(page);
  expect(id in LINKS, `uventet kort ${id}`);
  const open = page.locator('#draw-open');
  expect((await open.getAttribute('href')) === LINKS[id], 'linket peger forkert');
  expect((await open.getAttribute('target')) === '_blank', 'linket åbner ikke i ny fane');
  expect(!(await page.locator('#draw-answer').isVisible()), 'svaret vises, før man beder om det');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'mobil-kort.png') });

  const [tab] = await Promise.all([context.waitForEvent('page'), open.click()]);
  await tab.waitForLoadState();
  expect(tab.url() === LINKS[id], `ny fane har forkert adresse: ${tab.url()}`);
  expect(page.url().startsWith(BASE) && await page.locator('#draw-dialog').isVisible(), 'vinduet forsvandt');
  await tab.close();

  await page.locator('#draw-reveal').click();
  const [year, artist, title] = ANSWERS[id];
  expect((await visibleText(page, '#answer-year')) === String(year), 'forkert årstal');
  expect((await visibleText(page, '#answer-artist')) === artist, 'forkert kunstner');
  expect((await visibleText(page, '#answer-title')) === title, 'forkert titel');
  expect(!(await page.locator('#draw-reveal').isVisible()), '"Vís svarið" vises stadig');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'mobil-svar.png') });

  await page.locator('#draw-next').click();
  expect((await cardId(page)) !== id, 'samme kort igen');
  expect(!(await page.locator('#draw-answer').isVisible()), 'svaret fra forrige kort vises');
});

await scenario('Tak eitt kort: alle kort én gang, så forfra; aldrig kort uden svar/gyldigt link', async (page) => {
  await page.goto(BASE);
  await page.locator('#draw').click();
  const seen = [await cardId(page)];
  for (let i = 0; i < 2; i++) {
    await page.locator('#draw-next').click();
    seen.push(await cardId(page));
  }
  expect(new Set(seen).size === 3 && seen.every((id) => id in LINKS), `trukket: ${seen.join(', ')}`);
  await page.locator('#draw-next').click();
  expect((await visibleText(page, '#draw-note')).includes('av nýggjum'), 'ingen besked om, at der begyndes forfra');
  expect((await cardId(page)) !== seen[2], 'samme kort lige efter hinanden');
});

await scenario('Tak eitt kort: genindlæsning viser samme kort; × og Esc lukker', async (page) => {
  await page.goto(BASE);
  await page.locator('#draw').click();
  const id = await cardId(page);
  await page.locator('#draw-reveal').click();
  await page.reload();
  await page.locator('#draw-dialog').waitFor({ state: 'visible' });
  expect((await cardId(page)) === id, 'et andet kort efter genindlæsning');
  expect(await page.locator('#draw-answer').isVisible(), 'svaret er væk efter genindlæsning');
  await page.locator('#draw-close').click();
  expect(!(await page.locator('#draw-dialog').isVisible()), '× lukker ikke');
  await page.reload();
  await page.waitForTimeout(300);
  expect(!(await page.locator('#draw-dialog').isVisible()), 'lukket kort kom igen');
  await page.locator('#draw').click();
  await page.keyboard.press('Escape');
  expect(!(await page.locator('#draw-dialog').isVisible()), 'Esc lukker ikke');
});

await scenario('Tak eitt kort: manglende answers.json viser fejl', async (page) => {
  await page.goto(BASE);
  await page.locator('#draw').click();
  await page.locator('#draw-error').waitFor({ state: 'visible' });
  expect((await visibleText(page, '#draw-error')).includes('answers.json'), 'forkert fejltekst');
  expect(!(await page.locator('#draw-dialog').isVisible()), 'vinduet åbnede alligevel');
}, { answers: 'missing' });

await scenario('Tak eitt kort på computer', async (page) => {
  await page.goto(BASE);
  await page.locator('#draw').click();
  await page.locator('#draw-reveal').click();
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'computer-svar.png') });
}, { mobile: false });

await scenario('Mobil: forside og regler uden vandret scroll', async (page) => {
  for (const [url, shot] of [[BASE, 'mobil-forside.png'], [BASE + 'rules.html', 'mobil-regler.png']]) {
    await page.goto(url);
    await page.evaluate(() => document.fonts.ready);
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    expect(overflow <= 0, `${url} har vandret scroll (${overflow}px)`);
    if (SHOTS) await page.screenshot({ path: path.join(SHOTS, shot), fullPage: true });
  }
  expect((await page.title()).includes('Spælireglur'), 'regelsiden mangler titel');
});

await scenario('Forside på computer', async (page) => {
  await page.goto(BASE);
  expect(await page.locator('#home').isVisible(), 'forsiden vises ikke');
  if (SHOTS) await page.screenshot({ path: path.join(SHOTS, 'computer-forside.png') });
}, { mobile: false });

await browser.close();
server.close();
const failed = results.filter(([ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} scenarier bestået`);
process.exit(failed ? 1 : 0);
