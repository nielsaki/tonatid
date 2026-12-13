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
    fetchTimeoutMs: 12000,
    playWithoutCards: true,
    answersUrl: 'data/answers.json'
  };

  // Kun disse domæner må der viderestilles til.
  var SERVICES = {
    spotify: { label: 'Spotify', hosts: ['open.spotify.com'] },
    youtube: { label: 'YouTube', hosts: ['www.youtube.com', 'youtube.com', 'm.youtube.com', 'music.youtube.com', 'youtu.be'] }
  };
  var CHOICES = ['auto', 'spotify', 'youtube'];
  var STORAGE_KEY = 'tonatid.service';
  // "Tak eitt kort" (sessionStorage: gælder kun denne spilleaften/fane).
  var DRAWN_KEY = 'tonatid.drawn';
  var CURRENT_KEY = 'tonatid.current';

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
    cfg.playWithoutCards = cfg.playWithoutCards !== false;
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

  // ---- "Tak eitt kort": spil uden de fysiske kort

  /**
   * Svarene i data/answers.json er kodet med kortnummeret som nøgle. Det er IKKE kryptering –
   * kun så de ikke kan læses ved et kig. Skal svare nøjagtigt til encode_answer() i tools/core.py.
   */
  function answerKeystream(id, length) {
    var seed = new TextEncoder().encode('tonatid:' + id);
    var state = 0x811C9DC5;                               // FNV-1a
    for (var i = 0; i < seed.length; i++) state = Math.imul(state ^ seed[i], 0x01000193) >>> 0;
    var out = new Uint8Array(length);
    for (var j = 0; j < length; j++) {                    // LCG; den øverste byte bruges
      state = (Math.imul(state, 1103515245) + 12345) >>> 0;
      out[j] = state >>> 24;
    }
    return out;
  }

  /** → { year, artist, title } eller null, hvis svaret ikke kan læses. */
  function decodeAnswer(id, encoded) {
    try {
      var bin = atob(encoded);
      var key = answerKeystream(id, bin.length);
      var bytes = new Uint8Array(bin.length);
      for (var i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i) ^ key[i];
      var a = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
      if (!Array.isArray(a) || typeof a[0] !== 'number' || typeof a[1] !== 'string' || typeof a[2] !== 'string') {
        return null;
      }
      return { year: a[0], artist: a[1], title: a[2] };
    } catch (e) {
      return null;
    }
  }

  /** Kort, der kan trækkes: har et svar og et link til den valgte (eller den anden) tjeneste. */
  function playableIds(db, answers, choice, autoOrder) {
    if (!db || !answers) return [];
    return Object.keys(db).filter(function (id) {
      return typeof answers[id] === 'string' && !resolveSong(db[id], choice, autoOrder).error;
    }).sort();
  }

  /**
   * Trækker et tilfældigt kort, som ikke er trukket før. Er alle brugt, begyndes forfra
   * (reset: true) – dog ikke med det kort, der lige har været.
   * → { id, reset, drawn } eller null, hvis der ingen kort er.
   */
  function pickCard(ids, drawn, random) {
    if (!ids || !ids.length) return null;
    drawn = drawn || [];
    var seen = {};
    drawn.forEach(function (id) { seen[id] = true; });
    var left = ids.filter(function (id) { return !seen[id]; });
    var reset = !left.length;
    if (reset) {
      var last = drawn[drawn.length - 1];
      left = ids.length > 1 ? ids.filter(function (id) { return id !== last; }) : ids.slice();
    }
    var r = (random || Math.random)();
    var id = left[Math.min(left.length - 1, Math.floor(r * left.length))];
    return { id: id, reset: reset, drawn: (reset ? [] : drawn).concat([id]) };
  }

  function readDrawn(storage) {
    try {
      var v = JSON.parse(storage.getItem(DRAWN_KEY) || '[]');
      return Array.isArray(v) ? v.filter(function (x) { return typeof x === 'string'; }) : [];
    } catch (e) {
      return [];
    }
  }

  function saveDrawn(list, storage) {
    try { storage.setItem(DRAWN_KEY, JSON.stringify(list)); } catch (e) { /* privat tilstand o.l. */ }
  }

  /** Kortet, der er åbent i vinduet – så det ikke går tabt, hvis telefonen genindlæser fanen. */
  function readCurrent(storage) {
    try {
      var v = JSON.parse(storage.getItem(CURRENT_KEY) || 'null');
      return v && typeof v.id === 'string' ? { id: v.id, shown: v.shown === true } : null;
    } catch (e) {
      return null;
    }
  }

  function saveCurrent(current, storage) {
    try {
      if (current) storage.setItem(CURRENT_KEY, JSON.stringify(current));
      else storage.removeItem(CURRENT_KEY);
    } catch (e) { /* privat tilstand o.l. */ }
  }

  /** localStorage/sessionStorage, eller en midlertidig erstatning, hvis browseren nægter adgang. */
  function safeStorage(name) {
    try {
      var s = window[name];
      if (s) return s;
    } catch (e) { /* fx når cookies er blokeret */ }
    var data = {};
    return {
      getItem: function (k) { return Object.prototype.hasOwnProperty.call(data, k) ? data[k] : null; },
      setItem: function (k, v) { data[k] = String(v); },
      removeItem: function (k) { delete data[k]; }
    };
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
      'missing-answers': ['Svarini mangla', 'Svarini (data/answers.json) finnast ikki á heimasíðuni. Tann, ið umsitur spælið, má dagføra síðuna.'],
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
    manualUnknown: 'Einki kort hevur nummarið {id}.',
    manualOpened: 'Kort {id} varð opnað í {service}.',
    manualOpen: 'Opna kort {id} í {service}',
    draw: {
      title: 'Kort {id}',
      reshuffled: 'Øll kortini eru brúkt. Byrjað verður av nýggjum.',
      empty: 'Enn eru eingi kort at spæla við.',
      badAnswer: 'Svarið kundi ikki lesast.'
    }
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
    return fetchJson(cfg.dataUrl, 'missing-json', cfg, fetchFn, nav);
  }

  /** Henter de kodede svar (data/answers.json). Manglende fil → missing-answers. */
  function fetchAnswers(cfg, fetchFn, nav) {
    return fetchJson(cfg.answersUrl, 'missing-answers', cfg, fetchFn, nav);
  }

  function fetchJson(url, missingCode, cfg, fetchFn, nav) {
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = controller ? setTimeout(function () { controller.abort(); }, cfg.fetchTimeoutMs) : null;
    var opts = { cache: 'no-cache', credentials: 'omit' };
    if (controller) opts.signal = controller.signal;
    return fetchFn(url, opts).then(function (res) {
      if (res.status === 404) throw makeError(missingCode, 404);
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
    var storage = safeStorage('localStorage');
    var session = safeStorage('sessionStorage');
    var songsPromise = null;
    var answersPromise = null;

    function loadSongs() {
      if (!songsPromise) {
        songsPromise = fetchSongs(cfg, window.fetch.bind(window), window.navigator);
        songsPromise.catch(function () { songsPromise = null; }); // tillad nyt forsøg
      }
      return songsPromise;
    }

    function loadAnswers() {
      if (!answersPromise) {
        answersPromise = fetchAnswers(cfg, window.fetch.bind(window), window.navigator);
        answersPromise.catch(function () { answersPromise = null; });
      }
      return answersPromise;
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

    /** Åbner linket i en ny fane. null = browseren blokerede det. */
    function openTab(url) {
      var w = null;
      try { w = window.open(url, '_blank'); } catch (e) { w = null; }
      if (w) {
        try { w.opener = null; } catch (e) { /* den nye fane må ikke kunne styre forsiden */ }
      }
      return w;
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

      // Indtastet nummer: sangen åbnes i en NY FANE (forsiden bliver stående). Har telefonen
      // Spotify- eller YouTube-appen, er det telefonen, der afgør, om linket åbner appen.
      var form = $('manual');
      var input = $('card-id');
      var error = $('manual-error');
      var result = $('manual-result');
      var openLink = $('manual-open');
      var db = null;   // sangskráin, når den er hentet
      function keep(d) { db = d; return d; }
      function setError(msg) {
        error.textContent = msg || '';
        error.hidden = !msg;
        input.setAttribute('aria-invalid', msg ? 'true' : 'false');
      }
      function clearResult() {
        result.hidden = true;
        openLink.hidden = true;
      }
      input.addEventListener('input', function () { setError(''); clearResult(); });
      input.addEventListener('focus', function () { loadSongs().then(keep, function () {}); });

      /**
       * inGesture: kaldt direkte i trykket på "Spæl". Kun da må browseren åbne en ny fane;
       * ellers (eller hvis den nye fane blev blokeret) vises et rigtigt link, man kan trykke på.
       */
      function openCard(id, songs, inGesture) {
        if (!hasSong(songs, id)) { setError(fill(TEXT.manualUnknown, { id: id })); input.focus(); return; }
        var r = resolveSong(songs[id], readChoice(cfg, storage), cfg.autoOrder);
        if (r.error) { setError(errorText(r.error, { id: id }).text); return; }
        var label = SERVICES[r.service].label;
        var notes = r.fallback ?
          [fill(TEXT.fallbackNote, { preferred: SERVICES[r.preferred].label, service: label })] : [];
        if (inGesture && openTab(r.url)) {
          notes.unshift(fill(TEXT.manualOpened, { id: id, service: label }));
          input.value = '';
        } else {
          openLink.href = r.url;
          openLink.textContent = fill(TEXT.manualOpen, { id: id, service: label });
          openLink.hidden = false;
          openLink.focus();
        }
        result.textContent = notes.join(' ');
        result.hidden = !notes.length;
      }

      form.addEventListener('submit', function (ev) {
        ev.preventDefault();
        setError('');
        clearResult();
        var id = normalizeId(input.value, cfg.idDigits);
        if (!id) { setError(TEXT.manualInvalid); input.focus(); return; }
        if (db) { openCard(id, db, true); return; }
        var button = form.querySelector('button');
        button.disabled = true;
        loadSongs().then(function (d) {
          button.disabled = false;
          openCard(id, keep(d), false);
        }, function (err) {
          button.disabled = false;
          setError(errorText(err.code || 'network', { status: err.status }).text);
        });
      });

      if (cfg.playWithoutCards) {
        drawMode();
      } else {
        $('draw-panel').hidden = true;
      }

      // Hent sangskráin (og svarene) i baggrunden, så det går hurtigt bagefter.
      var idle = window.requestIdleCallback || function (fn) { return setTimeout(fn, 300); };
      idle(function () {
        loadSongs().then(keep, function () {});
        if (cfg.playWithoutCards) loadAnswers().catch(function () {});
      });
    }

    // ---- "Tak eitt kort": tilfældigt kort i et vindue, sangen åbnes i en ny fane
    function drawMode() {
      var dialog = $('draw-dialog');
      var drawButton = $('draw');
      var drawError = $('draw-error');
      var data = null;     // { db, answers }
      var current = null;  // { id, shown }

      function loadAll() {
        return Promise.all([loadSongs(), loadAnswers()]).then(function (r) {
          data = { db: r[0], answers: r[1] };
          return data;
        });
      }

      function setDrawError(msg) {
        drawError.textContent = msg || '';
        drawError.hidden = !msg;
      }

      function openDialog() {
        if (dialog.open) return;
        if (typeof dialog.showModal === 'function') dialog.showModal();
        else dialog.setAttribute('open', '');
      }

      function closeDialog() {
        onClosed();   // med det samme – 'close'-hændelsen kommer først lidt senere
        if (typeof dialog.close === 'function') dialog.close();
        else dialog.removeAttribute('open');
      }

      function onClosed() {
        current = null;
        saveCurrent(null, session);
      }

      function render(note) {
        var song = data.db[current.id];
        var r = resolveSong(song, readChoice(cfg, storage), cfg.autoOrder);
        var open = $('draw-open');
        var notes = note ? [note] : [];
        $('draw-card').textContent = fill(TEXT.draw.title, { id: current.id });
        if (r.error) {
          open.hidden = true;
          notes.push(errorText(r.error, { id: current.id }).text);
        } else {
          var label = SERVICES[r.service].label;
          open.hidden = false;
          open.href = r.url;
          open.textContent = fill(TEXT.open, { service: label });
          if (r.fallback) notes.push(fill(TEXT.fallbackNote, { preferred: SERVICES[r.preferred].label, service: label }));
        }
        $('draw-note').textContent = notes.join(' ');
        $('draw-note').hidden = !notes.length;

        var answer = current.shown ? decodeAnswer(current.id, data.answers[current.id]) : null;
        $('draw-answer').hidden = !current.shown;
        $('draw-reveal').hidden = current.shown;
        $('answer-year').textContent = answer ? String(answer.year) : '';
        $('answer-artist').textContent = answer ? answer.artist : (current.shown ? TEXT.draw.badAnswer : '');
        $('answer-title').textContent = answer ? answer.title : '';
        saveCurrent(current, session);
      }

      /** Trækker næste kort. false = der er ingen kort at trække. */
      function draw() {
        var ids = playableIds(data.db, data.answers, readChoice(cfg, storage), cfg.autoOrder);
        var pick = pickCard(ids, readDrawn(session));
        if (!pick) return false;
        saveDrawn(pick.drawn, session);
        current = { id: pick.id, shown: false };
        render(pick.reset ? TEXT.draw.reshuffled : '');
        return true;
      }

      drawButton.addEventListener('click', function () {
        setDrawError('');
        drawButton.disabled = true;
        loadAll().then(function () {
          drawButton.disabled = false;
          if (draw()) openDialog();
          else setDrawError(TEXT.draw.empty);
        }, function (err) {
          drawButton.disabled = false;
          setDrawError(errorText(err.code || 'network', { status: err.status }).text);
        });
      });

      $('draw-reveal').addEventListener('click', function () {
        current.shown = true;
        render('');
        $('draw-next').focus();
      });

      $('draw-next').addEventListener('click', function () {
        if (!draw()) { closeDialog(); setDrawError(TEXT.draw.empty); }
      });

      $('draw-close').addEventListener('click', closeDialog);
      dialog.addEventListener('close', onClosed);   // også Esc

      // Var et kort åbent, da fanen blev genindlæst (fx efter Spotify), vises det igen.
      var saved = readCurrent(session);
      if (saved) {
        loadAll().then(function () {
          if (hasSong(data.db, saved.id) && typeof data.answers[saved.id] === 'string') {
            current = saved;
            render('');
            openDialog();
          } else {
            saveCurrent(null, session);
          }
        }, function () {});
      }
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
    fetchAnswers: fetchAnswers,
    decodeAnswer: decodeAnswer,
    playableIds: playableIds,
    pickCard: pickCard,
    readDrawn: readDrawn,
    saveDrawn: saveDrawn,
    readCurrent: readCurrent,
    saveCurrent: saveCurrent,
    start: start
  };
});
