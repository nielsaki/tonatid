// Tests af hjemmesidens logik (docs/app.js). Kræver kun Node 18+:
//   node --test tests/
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const T = require('../docs/app.js');

const SP = 'https://open.spotify.com/track/TESTaaaaaaaaaaaaaaaaaa';
const YT = 'https://www.youtube.com/watch?v=TESTbbbbbbb';
const ORDER = ['spotify', 'youtube'];

function memoryStorage(initial = {}) {
  const data = { ...initial };
  return {
    getItem: (k) => (k in data ? data[k] : null),
    setItem: (k, v) => { data[k] = String(v); },
    data
  };
}

test('normalizeId: tal med og uden nuller, mellemrum og #', () => {
  assert.equal(T.normalizeId('235', 4), '0235');
  assert.equal(T.normalizeId(' 0235 ', 4), '0235');
  assert.equal(T.normalizeId('#7', 4), '0007');
  assert.equal(T.normalizeId('nr. 12', 4), '0012');
  assert.equal(T.normalizeId('12345', 4), '12345');
  for (const bad of ['', 'abc', '0', '-5', '12a', '1.5', null, undefined, '123456789']) {
    assert.equal(T.normalizeId(bad, 4), null, String(bad));
  }
});

test('serviceOrder: valg og automatisk rækkefølge', () => {
  assert.deepEqual(T.serviceOrder('spotify', ORDER), ['spotify', 'youtube']);
  assert.deepEqual(T.serviceOrder('youtube', ORDER), ['youtube', 'spotify']);
  assert.deepEqual(T.serviceOrder('auto', ['youtube', 'spotify']), ['youtube', 'spotify']);
});

test('isAllowedUrl: kun godkendte Spotify- og YouTube-domæner over https', () => {
  assert.ok(T.isAllowedUrl(SP, 'spotify'));
  assert.ok(T.isAllowedUrl(YT, 'youtube'));
  assert.ok(T.isAllowedUrl('https://music.youtube.com/watch?v=TESTbbbbbbb', 'youtube'));
  assert.ok(T.isAllowedUrl('https://youtu.be/TESTbbbbbbb', 'youtube'));
  const bad = [
    'http://open.spotify.com/track/x',              // ikke https
    'https://open.spotify.com.evil.example/track/x', // falsk underdomæne
    'https://evil.example/?u=open.spotify.com',
    'javascript:alert(1)',
    'https://user:pw@open.spotify.com/track/x',
    'https://open.spotify.com:8443/track/x',
    '', null, 42
  ];
  for (const url of bad) assert.equal(T.isAllowedUrl(url, 'spotify'), false, String(url));
  assert.equal(T.isAllowedUrl(YT, 'spotify'), false, 'YouTube-link som Spotify');
});

test('resolveSong: foretrukken tjeneste bruges, når linket findes', () => {
  const song = { spotify: SP, youtube: YT };
  assert.deepEqual(T.resolveSong(song, 'spotify', ORDER),
    { service: 'spotify', url: SP, fallback: false, preferred: 'spotify' });
  assert.equal(T.resolveSong(song, 'youtube', ORDER).url, YT);
  assert.equal(T.resolveSong(song, 'auto', ['youtube', 'spotify']).url, YT);
});

test('resolveSong: alternativ tjeneste KUN når det foretrukne link mangler', () => {
  const r = T.resolveSong({ spotify: null, youtube: YT }, 'spotify', ORDER);
  assert.equal(r.url, YT);
  assert.equal(r.fallback, true);
  assert.equal(r.preferred, 'spotify');
  assert.equal(T.resolveSong({ spotify: SP, youtube: null }, 'youtube', ORDER).url, SP);
});

test('resolveSong: manglende og ugyldige links giver fejlkoder', () => {
  assert.deepEqual(T.resolveSong({ spotify: null, youtube: null }, 'spotify', ORDER), { error: 'no-link' });
  assert.deepEqual(T.resolveSong({ spotify: 'https://evil.example/x' }, 'spotify', ORDER), { error: 'bad-link' });
  assert.equal(T.resolveSong({ spotify: 'https://evil.example/x', youtube: YT }, 'spotify', ORDER).url, YT);
  assert.deepEqual(T.resolveSong(null, 'spotify', ORDER), { error: 'no-link' });
});

test('readChoice/saveChoice: Spotify er standard, valget huskes', () => {
  const cfg = T.getConfig({});
  const store = memoryStorage();
  assert.equal(T.readChoice(cfg, store), 'spotify');
  assert.ok(T.saveChoice('youtube', store));
  assert.equal(store.data['tonatid.service'], 'youtube');
  assert.equal(T.readChoice(cfg, store), 'youtube');
  assert.equal(T.saveChoice('vimeo', store), false);
  assert.equal(T.readChoice(cfg, memoryStorage({ 'tonatid.service': 'nonsens' })), 'spotify');
  const broken = { getItem() { throw new Error('privat'); }, setItem() { throw new Error('privat'); } };
  assert.equal(T.readChoice(cfg, broken), 'spotify');
  assert.equal(T.saveChoice('auto', broken), false);
});

test('getConfig: rydder op i ugyldige værdier', () => {
  const cfg = T.getConfig({ defaultService: 'vimeo', autoOrder: ['youtube', 'vimeo'] });
  assert.equal(cfg.defaultService, 'spotify');
  assert.deepEqual(cfg.autoOrder, ['youtube', 'spotify']);
  assert.equal(T.getConfig({ defaultService: 'auto' }).defaultService, 'auto');
});

test('errorText: færøske fejltekster med kortnummer', () => {
  const t = T.errorText('unknown', { id: '0235' });
  assert.equal(t.title, 'Kortið finst ikki');
  assert.match(t.text, /0235/);
  assert.equal(t.retry, false);
  assert.equal(T.errorText('network').retry, true);
  assert.match(T.errorText('missing-json').title, /Sangskráin/);
});

function fakeFetch(response) {
  return () => (response instanceof Error ? Promise.reject(response) : Promise.resolve(response));
}
function res(status, body) {
  return { status, ok: status >= 200 && status < 300, text: () => Promise.resolve(body) };
}
const CFG = T.getConfig({ fetchTimeoutMs: 1000 });

test('fetchSongs: gyldig JSON', async () => {
  const db = await T.fetchSongs(CFG, fakeFetch(res(200, '{"0001":{"spotify":"x"}}')), { onLine: true });
  assert.deepEqual(db, { '0001': { spotify: 'x' } });
});

test('fetchSongs: fejlkoder for manglende fil, serverfejl, ødelagt JSON og netværk', async () => {
  const cases = [
    [res(404, ''), 'missing-json'],
    [res(500, ''), 'server'],
    [res(200, '{ikke json'), 'bad-json'],
    [res(200, '[1,2]'), 'bad-json'],
    [new TypeError('Failed to fetch'), 'network']
  ];
  for (const [response, code] of cases) {
    await assert.rejects(T.fetchSongs(CFG, fakeFetch(response), { onLine: true }), (e) => e.code === code, code);
  }
  await assert.rejects(T.fetchSongs(CFG, fakeFetch(new TypeError('x')), { onLine: false }),
    (e) => e.code === 'offline');
});

// ---- "Tak eitt kort" (spil uden kort)

// Samme testvektor som i tests/test_tools.py – så Python og browseren koder ens.
const VECTOR = ['0042', 'Uh5ktks7Rv6slfnnLVsOEXKndpAMp96YbF6snr9738/yCNurTAS8w3rAeUUZVZ80'];

test('decodeAnswer: afkoder svar kodet af tools/core.py', () => {
  assert.deepEqual(T.decodeAnswer(...VECTOR),
    { year: 1987, artist: 'TEST Ðóra á Ørindi', title: 'Sangur um ævi' });
});

test('decodeAnswer: forkert kortnummer eller ødelagt tekst giver null', () => {
  assert.equal(T.decodeAnswer('0043', VECTOR[1]), null);
  for (const bad of ['', 'ikke base64!', 'AAAA', null, undefined, 42]) {
    assert.equal(T.decodeAnswer('0042', bad), null, String(bad));
  }
});

test('playableIds: kun kort med svar og et brugbart link', () => {
  const db = {
    '0003': { spotify: SP, youtube: null },
    '0001': { spotify: null, youtube: YT },
    '0002': { spotify: 'https://evil.example/x', youtube: null },
    '0004': { spotify: SP, youtube: null }
  };
  const answers = { '0001': 'x', '0002': 'x', '0003': 'x' };
  assert.deepEqual(T.playableIds(db, answers, 'spotify', ORDER), ['0001', '0003']);
  assert.deepEqual(T.playableIds(db, null, 'spotify', ORDER), []);
  assert.deepEqual(T.playableIds(null, answers, 'spotify', ORDER), []);
});

test('pickCard: tilfældigt kort uden gentagelser, derefter forfra', () => {
  const ids = ['0001', '0002', '0003'];
  let drawn = [];
  const seen = new Set();
  for (let i = 0; i < ids.length; i++) {
    const p = T.pickCard(ids, drawn, Math.random);
    assert.equal(p.reset, false);
    assert.ok(!seen.has(p.id), 'samme kort to gange');
    seen.add(p.id);
    drawn = p.drawn;
  }
  assert.equal(seen.size, 3);
  const again = T.pickCard(ids, drawn, () => 0);
  assert.equal(again.reset, true);
  assert.notEqual(again.id, drawn[drawn.length - 1], 'samme kort lige efter hinanden');
  assert.deepEqual(again.drawn, [again.id]);
  assert.equal(T.pickCard(ids, [], () => 0.9999).id, '0003');      // random() tæt på 1
  assert.equal(T.pickCard(['0007'], ['0007'], () => 0).id, '0007'); // kun ét kort
  assert.equal(T.pickCard([], [], Math.random), null);
});

test('readDrawn/readCurrent: huskes i sessionStorage, tåler rod', () => {
  const store = memoryStorage();
  store.removeItem = (k) => { delete store.data[k]; };
  assert.deepEqual(T.readDrawn(store), []);
  T.saveDrawn(['0001', '0002'], store);
  assert.deepEqual(T.readDrawn(store), ['0001', '0002']);
  assert.deepEqual(T.readDrawn(memoryStorage({ 'tonatid.drawn': '{rod' })), []);
  assert.deepEqual(T.readDrawn(memoryStorage({ 'tonatid.drawn': '["0001",5]' })), ['0001']);
  assert.equal(T.readCurrent(store), null);
  T.saveCurrent({ id: '0002', shown: true }, store);
  assert.deepEqual(T.readCurrent(store), { id: '0002', shown: true });
  T.saveCurrent(null, store);
  assert.equal(T.readCurrent(store), null);
  assert.equal(T.readCurrent(memoryStorage({ 'tonatid.current': '{"id":7}' })), null);
});

test('fetchAnswers: manglende fil får sin egen fejlkode', async () => {
  await assert.rejects(T.fetchAnswers(CFG, fakeFetch(res(404, '')), { onLine: true }),
    (e) => e.code === 'missing-answers');
  assert.match(T.errorText('missing-answers').title, /Svarini/);
  assert.equal(T.getConfig({}).playWithoutCards, true);
  assert.equal(T.getConfig({ playWithoutCards: false }).playWithoutCards, false);
});
