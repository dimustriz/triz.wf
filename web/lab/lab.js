// Review page for evaluation situations: filter, mark keep/doubt/drop, export.
(function () {
  var KEY = 'triz-lab-verdicts';
  var VERDICTS = [
    { id: 'keep', label: 'Оставить' },
    { id: 'doubt', label: 'Сомнительно' },
    { id: 'drop', label: 'Убрать' },
  ];
  var FILTERS = [
    { id: 'all', label: 'Все' },
    { id: 'none', label: 'Без решения' },
    { id: 'keep', label: 'Оставить' },
    { id: 'doubt', label: 'Сомнительно' },
    { id: 'drop', label: 'Убрать' },
  ];
  var LANGS = [
    { id: 'ru', label: 'RU' },
    { id: 'both', label: 'RU + EN' },
    { id: 'en', label: 'EN' },
  ];

  var sets = [];
  var state = { set: 0, site: 'all', filter: 'all', lang: 'ru' };
  var verdicts = load();

  function load() {
    try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; }
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(verdicts)); } catch (e) {}
  }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function chips(el, items, current, onPick) {
    el.innerHTML = items.map(function (it) {
      return '<button data-id="' + esc(it.id) + '"' + (it.id === current ? ' class="on"' : '') + '>' + esc(it.label) + '</button>';
    }).join('');
    el.querySelectorAll('button').forEach(function (b) {
      b.onclick = function () { onPick(b.getAttribute('data-id')); render(); };
    });
  }

  function current() { return sets[state.set] ? sets[state.set].situations : []; }

  function visible() {
    return current().filter(function (s) {
      var v = (verdicts[s.id] || {}).v;
      if (state.site !== 'all' && s.site !== state.site) return false;
      if (state.filter === 'none') return !v;
      if (state.filter !== 'all') return v === state.filter;
      return true;
    });
  }

  function card(s, n) {
    var v = verdicts[s.id] || {};
    var ru = state.lang !== 'en', en = state.lang !== 'ru';
    var long = (s.text_ru || s.text).length > 900;
    var title = ru ? esc(s.title_ru || s.title) + (en ? '<span class="orig">' + esc(s.title) + '</span>' : '') : esc(s.title);
    return '<article class="card" data-id="' + esc(s.id) + '"' + (v.v ? ' data-v="' + v.v + '"' : '') + '>' +
      '<div class="card-meta"><span>#' + n + '</span><span class="site">' + esc(s.site) + '</span><span>' + esc(s.created) + '</span><span>' + esc(s.mode) + '</span></div>' +
      '<h2>' + title + '</h2>' +
      '<p class="ue"><b>НЯ (по фильтру):</b> ' + esc(s.undesired_effect) + '</p>' +
      (ru ? '<p class="text' + (long ? ' clamp' : '') + '">' + esc(s.text_ru || s.text) + '</p>' : '') +
      (en ? '<p class="text' + (ru ? ' en' : '') + (long ? ' clamp' : '') + '">' + esc(s.text) + '</p>' : '') +
      (long ? '<button class="more">Показать целиком</button>' : '') +
      '<p class="src"><a href="' + esc(s.link) + '" target="_blank" rel="noopener">Оригинал на Stack Exchange</a> · ' + esc(s.author) + ' · ' + esc(s.license) + '</p>' +
      '<div class="verdict">' + VERDICTS.map(function (x) {
        return '<button data-v="' + x.id + '"' + (v.v === x.id ? ' class="on"' : '') + '>' + x.label + '</button>';
      }).join('') +
      '<textarea placeholder="Комментарий (необязательно)">' + esc(v.c) + '</textarea></div>' +
      '</article>';
  }

  function counts() {
    var all = current(), c = { keep: 0, doubt: 0, drop: 0 };
    all.forEach(function (s) { var v = (verdicts[s.id] || {}).v; if (v) c[v]++; });
    var left = all.length - c.keep - c.doubt - c.drop;
    document.getElementById('counts').textContent =
      'Всего ' + all.length + ' · оставить ' + c.keep + ' · сомнительно ' + c.doubt + ' · убрать ' + c.drop + ' · без решения ' + left;
  }

  function render() {
    if (sets.length > 1) {
      chips(document.getElementById('sets'), sets.map(function (st, i) { return { id: String(i), label: st.name }; }),
        String(state.set), function (id) { state.set = +id; state.site = 'all'; });
    }
    var sites = {};
    current().forEach(function (s) { sites[s.site] = (sites[s.site] || 0) + 1; });
    chips(document.getElementById('sites'),
      [{ id: 'all', label: 'Все сайты' }].concat(Object.keys(sites).sort().map(function (k) { return { id: k, label: k + ' ' + sites[k] }; })),
      state.site, function (id) { state.site = id; });
    chips(document.getElementById('filters'), FILTERS, state.filter, function (id) { state.filter = id; });
    chips(document.getElementById('langs'), LANGS, state.lang, function (id) { state.lang = id; });

    var all = current();
    var box = document.getElementById('cards');
    box.innerHTML = visible().map(function (s) { return card(s, all.indexOf(s) + 1); }).join('') ||
      '<p class="lab-note">Нет ситуаций под этот фильтр.</p>';
    counts();

    box.querySelectorAll('.card').forEach(function (el) {
      var id = el.getAttribute('data-id');
      el.querySelectorAll('.verdict button').forEach(function (b) {
        b.onclick = function () {
          var v = verdicts[id] || {};
          v.v = v.v === b.getAttribute('data-v') ? undefined : b.getAttribute('data-v');
          verdicts[id] = v; save(); render();
        };
      });
      el.querySelector('textarea').oninput = function (e) {
        var v = verdicts[id] || {}; v.c = e.target.value; verdicts[id] = v; save();
      };
      var more = el.querySelector('.more');
      if (more) more.onclick = function () {
        el.querySelectorAll('.clamp').forEach(function (t) { t.classList.remove('clamp'); });
        more.remove();
      };
    });
  }

  document.getElementById('copy').onclick = function () {
    var out = {};
    sets.forEach(function (st) {
      st.situations.forEach(function (s) {
        var v = verdicts[s.id];
        if (v && (v.v || v.c)) out[s.id] = { verdict: v.v || null, comment: v.c || '' };
      });
    });
    var text = JSON.stringify(out, null, 1);
    var done = function () {
      var el = document.getElementById('copied'); el.hidden = false;
      setTimeout(function () { el.hidden = true; }, 2000);
    };
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, function () { prompt('Скопируйте:', text); });
    else prompt('Скопируйте:', text);
  };

  fetch('/lab/situations.json', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (data) { sets = data; render(); })
    .catch(function () {
      document.getElementById('cards').innerHTML = '<p class="lab-note">Не удалось загрузить situations.json.</p>';
    });
})();
