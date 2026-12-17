// Blind pairwise review: pick the more useful answer, export picks as JSON.
(function () {
  // ?set=models loads blind-models.json; each set keeps its own picks
  var SET = (new URLSearchParams(location.search).get('set') || '').replace(/[^a-z0-9-]/g, '');
  var KEY = 'triz-lab-blind' + (SET ? '-' + SET : '');
  var DATA_URL = '/lab/blind' + (SET ? '-' + SET : '') + '.json';
  var PICKS = [
    { id: '1', label: 'Лучше ответ 1' },
    { id: '2', label: 'Лучше ответ 2' },
    { id: 'tie', label: 'Равноценны' },
    { id: 'bad', label: 'Оба бесполезны' },
  ];
  var FILTERS = [
    { id: 'all', label: 'Все' },
    { id: 'none', label: 'Без оценки' },
    { id: 'done', label: 'Оценённые' },
  ];
  var LANGS = [{ id: 'ru', label: 'Ситуация: RU' }, { id: 'en', label: 'EN' }];

  var pairs = [];
  var state = { filter: 'all', lang: 'ru' };
  var picks = load();

  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(picks)); } catch (e) {} }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  // Minimal markdown: bold only; the rest stays as plain text with line breaks.
  function md(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>'); }

  function chips(el, items, current, onPick) {
    el.innerHTML = items.map(function (it) {
      return '<button data-id="' + it.id + '"' + (it.id === current ? ' class="on"' : '') + '>' + it.label + '</button>';
    }).join('');
    el.querySelectorAll('button').forEach(function (b) {
      b.onclick = function () { onPick(b.getAttribute('data-id')); render(); };
    });
  }

  function card(p, n) {
    var v = picks[p.pid] || {};
    var ru = state.lang === 'ru';
    var text = ru ? p.text_ru : p.text;
    return '<article class="card" data-id="' + p.pid + '"' + (v.pick ? ' data-v="keep"' : '') + '>' +
      '<div class="card-meta"><span>#' + n + '</span><span>' + p.pid + '</span></div>' +
      '<h2>' + esc(ru ? p.title_ru : p.title) + '</h2>' +
      '<p class="text' + (text.length > 900 ? ' clamp' : '') + '">' + esc(text) + '</p>' +
      (text.length > 900 ? '<button class="more">Показать ситуацию целиком</button>' : '') +
      '<p class="src"><a href="' + esc(p.link) + '" target="_blank" rel="noopener">Оригинал на Stack Exchange</a> · ' +
      esc(p.author) + ' · ' + esc(p.license) + '</p>' +
      '<div class="answers">' +
      '<section class="answer"><h3>Ответ 1</h3><div class="text">' + md(p.a1) + '</div></section>' +
      '<section class="answer"><h3>Ответ 2</h3><div class="text">' + md(p.a2) + '</div></section>' +
      '</div>' +
      (p.criteria ? criteria(p, v) : '<div class="verdict">' + PICKS.map(function (x) {
        return '<button data-v="' + x.id + '"' + (v.pick === x.id ? ' class="on"' : '') + '>' + x.label + '</button>';
      }).join('')) +
      '<textarea placeholder="Почему (необязательно)">' + esc(v.comment) + '</textarea></div>' +
      '</article>';
  }

  // Several questions per pair (p.criteria): «1» / «2» / «равно» for each, plus «оба мимо».
  var CRIT_PICKS = [{ id: '1', label: 'Ответ 1' }, { id: '2', label: 'Ответ 2' }, { id: 'tie', label: 'Равно' }];
  function criteria(p, v) {
    var c = v.criteria || {};
    return p.criteria.map(function (cr) {
      return '<div class="verdict crit"><span class="crit-label">' + esc(cr.label) + ':</span>' + CRIT_PICKS.map(function (x) {
        return '<button data-c="' + cr.id + '" data-v="' + x.id + '"' + (c[cr.id] === x.id ? ' class="on"' : '') + '>' + x.label + '</button>';
      }).join('') + '</div>';
    }).join('') + '<div class="verdict"><button data-v="bad"' + (v.pick === 'bad' ? ' class="on"' : '') + '>Оба мимо</button>';
  }

  function render() {
    chips(document.getElementById('filters'), FILTERS, state.filter, function (id) { state.filter = id; });
    chips(document.getElementById('langs'), LANGS, state.lang, function (id) { state.lang = id; });
    var done = pairs.filter(function (p) { return (picks[p.pid] || {}).pick; }).length;
    document.getElementById('counts').textContent = 'Оценено ' + done + ' из ' + pairs.length;

    var shown = pairs.filter(function (p) {
      var has = !!(picks[p.pid] || {}).pick;
      return state.filter === 'all' || (state.filter === 'done' ? has : !has);
    });
    var box = document.getElementById('cards');
    box.innerHTML = shown.map(function (p) { return card(p, pairs.indexOf(p) + 1); }).join('') ||
      '<p class="lab-note">Нет пар под этот фильтр.</p>';

    box.querySelectorAll('.card').forEach(function (el) {
      var id = el.getAttribute('data-id');
      el.querySelectorAll('.verdict button').forEach(function (b) {
        b.onclick = function () {
          var v = picks[id] || {};
          var c = b.getAttribute('data-c'), val = b.getAttribute('data-v');
          if (c) {
            v.criteria = v.criteria || {};
            v.criteria[c] = v.criteria[c] === val ? undefined : val;
            if (v.pick !== 'bad') v.pick = v.criteria.overall;
          } else if (el.querySelector('.crit')) {
            v.pick = v.pick === 'bad' ? (v.criteria || {}).overall : 'bad';
          } else {
            v.pick = v.pick === val ? undefined : val;
          }
          picks[id] = v; save();
          var y = el.getBoundingClientRect().top;
          render();
          var again = document.querySelector('.card[data-id="' + id + '"]');
          if (again) window.scrollBy(0, again.getBoundingClientRect().top - y);
        };
      });
      el.querySelector('textarea').oninput = function (e) {
        var v = picks[id] || {}; v.comment = e.target.value; picks[id] = v; save();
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
    pairs.forEach(function (p) {
      var v = picks[p.pid];
      if (v && (v.pick || v.comment || v.criteria)) {
        out[p.pid] = { pick: v.pick || null, comment: v.comment || '' };
        if (v.criteria) out[p.pid].criteria = v.criteria;
      }
    });
    var text = JSON.stringify(out, null, 1);
    var done = function () {
      var el = document.getElementById('copied'); el.hidden = false;
      setTimeout(function () { el.hidden = true; }, 2000);
    };
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, function () { prompt('Скопируйте:', text); });
    else prompt('Скопируйте:', text);
  };

  fetch(DATA_URL, { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (data) { pairs = data; render(); })
    .catch(function () {
      document.getElementById('cards').innerHTML = '<p class="lab-note">Не удалось загрузить ' + DATA_URL + '.</p>';
    });
})();
