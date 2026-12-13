/*
 * Tónatíð – viderestilling fra spillekortets QR-kode til Spotify eller YouTube.
 * Ren JavaScript uden afhængigheder. Logikken øverst er ren (uden DOM), så den
 * kan testes med Node (tests/app.test.mjs); start() kører kun i browseren.
 */
(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.Tonatid = api;
  }
  if (typeof document !== 'undefined' && !(root && root.TONATID_NO_AUTOSTART)) {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', api.start);
    } else {
      api.start();
    }
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var DEFAULTS = {
    name: 'Tónatíð',
    subtitle: 'Føroyska tónleikaspælið',
    defaultService: 'spotify',
    autoOrder: ['spotify', 'youtube'],
    fallbackDelayMs: 1500,
    dataUrl: 'data/songs.json',
    idDigits: 4,
    fetchTimeoutMs: 12000
  };

  // Kun disse domæner må der viderestilles til.
  var SERVICES = {
    spotify: { label: 'Spotify', hosts: ['open.spotify.com'] },
    youtube: { label: 'YouTube', hosts: ['www.youtube.com', 'youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be'] }
  };
  var CHOICES = ['auto', 'spotify', 'youtube'];
  var STORAGE_KEY = 'tonatid.service';

  // ---------------------------------------------------------------- ren logik

  function getConfig(override) {
    var src = override || (typeof window !== 'undefined' && window.TONATID_CONFIG) || {};
    var cfg = {};
    var key;
    for (key in DEFAULTS) cfg[key] = DEFAULTS[key];
    for (key in src) if (Object.prototype.hasOwnProperty.call(src, key)) cfg[key] = src[key];
    var order = [];
    (Array.isArray(cfg.autoOrder) ? cfg.autoOrder : []).forEach(function (s) {
      if (SERVICES[s] && order.indexOf(s) === -1) order.push(s);
    });
    Object.keys(SERVICES).forEach(function (s) { if (order.indexOf(s) === -1) order.push(s); });
    cfg.autoOrder = order;
    if (CHOICES.indexOf(cfg.defaultService) === -1) cfg.defaultService = 'spotify';
    return cfg;
  }

  /** '235', ' 0235 ', '#235' og 'nr. 235' → '0235'. Ugyldigt → null. */
  function normalizeId(raw, digits) {
    if (raw === null || raw === undefined) return null;
    var s = String(raw).replace(/\s+/g, '').replace(/^(nr\.?|#)/i, '');
    if (!/^\d{1,8}$/.test(s)) return null;
    var n = parseInt(s, 10);
    if (!(n >= 1)) return null;
    s = String(n);
    while (s.length < (digits || DEFAULTS.idDigits)) s = '0' + s;
    return s;
  }

  function serviceOrder(choice, autoOrder) {
    if (choice === 'spotify') return ['spotify', 'youtube'];
    if (choice === 'youtube') return ['youtube', 'spotify'];
    return (autoOrder && autoOrder.length) ? autoOrder.slice() : DEFAULTS.autoOrder.slice();
  }

  function isAllowedUrl(url, service) {
    if (typeof url !== 'string' || !url) return false;
    var u;
    try { u = new URL(url); } catch (e) { return false; }
    if (u.protocol !== 'https:' || u.username || u.password || u.port) return false;
    var hosts = service ? (SERVICES[service] ? SERVICES[service].hosts : []) :
      SERVICES.spotify.hosts.concat(SERVICES.youtube.hosts);
    return hosts.indexOf(u.hostname.toLowerCase()) !== -1;
  }

  /**
   * Vælger link efter brugerens valg. Den alternative tjeneste bruges kun,
   * når den foretrukne ikke har et (gyldigt) link i databasen.
   */
  function resolveSong(song, choice, autoOrder) {
    if (!song || typeof song !== 'object') return { error: 'no-link' };
    var order = serviceOrder(choice, autoOrder);
    var sawBad = false;
    for (var i = 0; i < order.length; i++) {
      var service = order[i];
      var url = song[service];
      if (!url) continue;
      if (!isAllowedUrl(url, service)) { sawBad = true; continue; }
      return { service: service, url: url, fallback: i > 0, preferred: order[0] };
    }
    return { error: sawBad ? 'bad-link' : 'no-link' };
  }

  function hasSong(db, id) {
    return !!db && Object.prototype.hasOwnProperty.call(db, id);
  }

  function readChoice(cfg, storage) {
    try {
      var v = storage.getItem(STORAGE_KEY);
      if (CHOICES.indexOf(v) !== -1) return v;
    } catch (e) { /* privat tilstand o.l. */ }
    return cfg.defaultService;
  }

  function saveChoice(value, storage) {
    if (CHOICES.indexOf(value) === -1) return false;
    try { storage.setItem(STORAGE_KEY, value); return true; } catch (e) { return false; }
  }

  // Tekster (færøsk). {id} og {service} udskiftes.
  var TEXT = {
    loading: 'Opnar sangin…',
    errors: {
      invalid: ['Ógyldugt kortnummar', 'Kortnummarið skal bert vera tøl, t.d. 0235.'],
      unknown: ['Kortið finst ikki', 'Einki kort hevur nummarið {id}. Kanna nummarið á kortinum og royn aftur.'],
      'no-link': ['Ongin leinkja', 'Kort {id} hevur enn onga leinkju til Spotify ella YouTube.'],
      'bad-link': ['Leinkjan kann ikki opnast', 'Leinkjan til kort {id} er hvørki til Spotify ella YouTube og verður tí ikki opnað.'],
      'missing-json': ['Sangskráin manglar', 'Sangskráin (data/songs.json) finst ikki á heimasíðuni. Tann, ið umsitur spælið, má dagføra síðuna.'],
      'bad-json': ['Sangskráin er skadd', 'Sangskráin kundi ikki lesast. Royn aftur um eina løtu.'],
      server: ['Feilur á heimasíðuni', 'Sangskráin kundi ikki heintast (HTTP {status}). Royn aftur um eina løtu.'],
      network: ['Einki samband', 'Sangskráin kundi ikki heintast. Kanna netsambandið og royn aftur.'],
      offline: ['Einki netsamband', 'Telefonin hevur ikki samband við internetið. Kanna netsambandið og royn aftur.']
    },
    retryable: { network: true, offline: true, server: true, 'bad-json': true },
    fallbackNote: 'Kortið hevur onga leinkju til {preferred}, so {service} verður brúkt.',
    open: 'Opna í {service}',
    hint: {
      auto: 'Spælið velur: {first}, um leinkja er, annars {second}.',
      spotify: 'Spotify verður brúkt. Manglar leinkja til Spotify, verður YouTube brúkt.',
      youtube: 'YouTube verður brúkt. Manglar leinkja til YouTube, verður Spotify brúkt.'
    },
    manualInvalid: 'Skriva bert tøl, t.d. 0235.',
    manualUnknown: 'Einki kort hevur nummarið {id}.'
  };

  function fill(template, values) {
    return String(template).replace(/\{(\w+)\}/g, function (m, k) {
      return values && values[k] !== undefined ? String(values[k]) : m;
    });
  }

  function errorText(code, values) {
    var pair = TEXT.errors[code] || TEXT.errors.network;
    return { title: fill(pair[0], values), text: fill(pair[1], values), retry: !!TEXT.retryable[code] };
  }

  function makeError(code, status) {
    var e = new Error(code);
    e.code = code;
    e.status = status;
    return e;
  }

  /** Henter songs.json. Fejl får en kode: missing-json, server, bad-json, network, offline. */
  function fetchSongs(cfg, fetchFn, nav) {
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, cfg.fetchTimeoutMs) : null;
    var opts = { cache: 'no-cache', credentials: 'omit' };
    if (controller) opts.signal = controller.signal;
    return fetchFn(cfg.dataUrl, opts).then(function (res) {
      if (res.status === 404) throw makeError('missing-json', 404);
      if (!res.ok) throw makeError('server', res.status);
      return res.text().then(function (txt) {
        var data;
        try { data = JSON.parse(txt); } catch (e) { throw makeError('bad-json'); }
        if (!data || typeof data !== 'object' || Array.isArray(data)) throw makeError('bad-json');
        return data;
      });
    }, function () {
      throw makeError(nav && nav.onLine === false ? 'offline' : 'network');
    }).then(function (data) {
      if (timer) clearTimeout(timer);
      return data;
    }, function (err) {
      if (timer) clearTimeout(timer);
      throw err.code ? err : makeError('network');
    });
  }

  // ---------------------------------------------------------------- browser

  function start() {
    var cfg = getConfig();
    var doc = document;
    var $ = function (id) { return doc.getElementById(id); };
    var storage = window.localStorage;
    var songsPromise = null;

    function loadSongs() {
      if (!songsPromise) {
        songsPromise = fetchSongs(cfg, window.fetch.bind(window), window.navigator);
        songsPromise.catch(function () { songsPromise = null; }); // tillad nyt forsøg
      }
      return songsPromise;
    }

    // Navn og undertitel fra config.json (HTML'en har dem også som standard).
    Array.prototype.forEach.call(doc.querySelectorAll('[data-cfg]'), function (el) {
      var v = cfg[el.getAttribute('data-cfg')];
      if (v) el.textContent = v;
    });

    var params = new URLSearchParams(window.location.search);
    if (params.has('id')) {
      playMode(params.get('id'));
    } else {
      homeMode();
    }

    // ---- afspilning (QR-kode scannet eller nummer indtastet)
    function show(view) {
      ['play-loading', 'play-fallback', 'play-error'].forEach(function (id) {
        $(id).hidden = id !== view;
      });
    }

    function showError(code, values) {
      var t = errorText(code, values);
      $('error-title').textContent = t.title;
      $('error-text').textContent = t.text;
      $('retry').hidden = !t.retry;
      show('play-error');
      doc.title = t.title + ' – ' + cfg.name;
    }

    function playMode(rawId) {
      doc.documentElement.classList.add('play-mode');
      $('home').hidden = true;
      $('play').hidden = false;
      $('retry').addEventListener('click', function () { window.location.reload(); });
      var id = normalizeId(rawId, cfg.idDigits);
      if (!id) { showError('invalid'); return; }
      show('play-loading');
      loadSongs().then(function (db) {
        if (!hasSong(db, id)) { showError('unknown', { id: id }); return; }
        var r = resolveSong(db[id], readChoice(cfg, storage), cfg.autoOrder);
        if (r.error) { showError(r.error, { id: id }); return; }
        var label = SERVICES[r.service].label;
        var link = $('fallback-link');
        link.href = r.url;
        link.textContent = fill(TEXT.open, { service: label });
        $('fallback-note').textContent = r.fallback ?
          fill(TEXT.fallbackNote, { preferred: SERVICES[r.preferred].label, service: label }) : '';
        $('fallback-note').hidden = !r.fallback;
        // Viser den manuelle knap, hvis siden stadig er her efter et øjeblik
        // (fx hvis browseren blokerer viderestillingen, eller appen ikke åbnede).
        var timer = setTimeout(function () { show('play-fallback'); }, cfg.fallbackDelayMs);
        window.addEventListener('pageshow', function (ev) {
          if (ev.persisted) { clearTimeout(timer); show('play-fallback'); }
        });
        try {
          window.location.replace(r.url);
        } catch (e) {
          clearTimeout(timer);
          show('play-fallback');
        }
      }, function (err) {
        showError(err.code || 'network', { status: err.status });
      });
    }

    // ---- forside
    function homeMode() {
      $('home').hidden = false;
      $('play').hidden = true;
      var current = readChoice(cfg, storage);
      var radios = doc.querySelectorAll('input[name="service"]');
      function updateHint(value) {
        var o = cfg.autoOrder;
        $('service-hint').textContent = fill(TEXT.hint[value], {
          first: SERVICES[o[0]].label, second: SERVICES[o[1]].label
        });
      }
      Array.prototype.forEach.call(radios, function (radio) {
        radio.checked = radio.value === current;
        radio.addEventListener('change', function () {
          if (!radio.checked) return;
          saveChoice(radio.value, storage);
          updateHint(radio.value);
        });
      });
      updateHint(current);

      var form = $('manual');
      var input = $('card-id');
      var error = $('manual-error');
      function setError(msg) {
        error.textContent = msg || '';
        error.hidden = !msg;
        input.setAttribute('aria-invalid', msg ? 'true' : 'false');
      }
      input.addEventListener('input', function () { setError(''); });
      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        var id = normalizeId(input.value, cfg.idDigits);
        if (!id) { setError(TEXT.manualInvalid); input.focus(); return; }
        var button = form.querySelector('button');
        button.disabled = true;
        loadSongs().then(function (db) {
          button.disabled = false;
          if (!hasSong(db, id)) { setError(fill(TEXT.manualUnknown, { id: id })); input.focus(); return; }
          window.location.assign('?id=' + encodeURIComponent(id));
        }, function (err) {
          button.disabled = false;
          setError(errorText(err.code || 'network', { status: err.status }).text);
        });
      });

      // Hent sangskráin i baggrunden, så manuel indtastning går hurtigt.
      var idle = window.requestIdleCallback || function (fn) { return setTimeout(fn, 300); };
      idle(function () { loadSongs().catch(function () {}); });
    }
  }

  return {
    DEFAULTS: DEFAULTS,
    SERVICES: SERVICES,
    TEXT: TEXT,
    getConfig: getConfig,
    normalizeId: normalizeId,
    serviceOrder: serviceOrder,
    isAllowedUrl: isAllowedUrl,
    resolveSong: resolveSong,
    hasSong: hasSong,
    readChoice: readChoice,
    saveChoice: saveChoice,
    errorText: errorText,
    fetchSongs: fetchSongs,
    start: start
  };
});
