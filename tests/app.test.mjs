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
