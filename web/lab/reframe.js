// Does each model's reframing match the expert's real task?
(function () {
  var KEY = 'triz-lab-reframe';
  var MARKS = [
    { id: 'yes', label: 'Совпадает' },
    { id: 'partly', label: 'Частично' },
    { id: 'no', label: 'Нет' },
  ];
  var FILTERS = [
    { id: 'all', label: 'Все' },
    { id: 'none', label: 'Не закончены' },
    { id: 'done', label: 'Закончены' },
  ];
  var LANGS = [{ id: 'ru', label: 'RU' }, { id: 'en', label: 'EN' }];

  var cards = [];
  var state = { filter: 'all', lang: 'ru' };
  var picks = load();

  function load() { try { return JSON.parse(localStorage.getItem(KEY)) || {}; } catch (e) { return {}; } }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(picks)); } catch (e) {} }
  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }
  function done(c) {
    var m = (picks[c.cid] || {}).marks || {};
    return c.options.every(function (_, i) { return m[i]; });
  }

  function chips(el, items, current, onPick) {
    el.innerHTML = items.map(function (it) {
      return '<button data-id="' + it.id + '"' + (it.id === current ? ' class="on"' : '') + '>' + it.label + '</button>';
    }).join('');
    el.querySelectorAll('button').forEach(function (b) {
      b.onclick = function () { onPick(b.getAttribute('data-id')); render(); };
    });
  }

  function card(c, n) {
    var v = picks[c.cid] || {};
    var m = v.marks || {};
    var ru = state.lang === 'ru';
    var text = ru ? c.text_ru : c.text;
    return '<article class="card" data-id="' + c.cid + '"' + (done(c) ? ' data-v="keep"' : '') + '>' +
      '<div class="card-meta"><span>#' + n + '</span><span>' + c.cid + '</span></div>' +
      '<h2>' + esc(ru ? c.title_ru : c.title) + '</h2>' +
      '<p class="text' + (text.length > 900 ? ' clamp' : '') + '">' + esc(text) + '</p>' +
      (text.length > 900 ? '<button class="more">Показать ситуацию целиком</button>' : '') +
      '<p class="src"><a href="' + esc(c.link) + '" target="_blank" rel="noopener">Оригинал на Stack Exchange</a> · ' +
      esc(c.author) + ' · ' + esc(c.license) + '</p>' +
      '<section class="answer reference"><h3>Ваша формулировка</h3><div class="text">' + esc(c.reference) + '</div></section>' +
      '<div class="answers">' + c.options.map(function (p, i) {
        return '<section class="answer patent' + (m[i] ? ' mark-' + m[i] : '') + '"><h3>Модель ' + (i + 1) + '</h3>' +
          '<div class="text">' + esc(p) + '</div><div class="verdict">' + MARKS.map(function (x) {
            return '<button data-i="' + i + '" data-v="' + x.id + '"' + (m[i] === x.id ? ' class="on"' : '') + '>' + x.label + '</button>';
          }).join('') + '</div></section>';
      }).join('') + '</div>' +
      '<div class="verdict"><textarea placeholder="Комментарий (необязательно)">' + esc(v.comment) + '</textarea></div>' +
      '</article>';
  }

  function render() {
    chips(document.getElementById('filters'), FILTERS, state.filter, function (id) { state.filter = id; });
    chips(document.getElementById('langs'), LANGS, state.lang, function (id) { state.lang = id; });
    var n = cards.filter(done).length;
    document.getElementById('counts').textContent = 'Закончено ситуаций: ' + n + ' из ' + cards.length;
    var shown = cards.filter(function (c) {
      return state.filter === 'all' || (state.filter === 'done' ? done(c) : !done(c));
    });
    var box = document.getElementById('cards');
    box.innerHTML = shown.map(function (c) { return card(c, cards.indexOf(c) + 1); }).join('') ||
      '<p class="lab-note">Нет ситуаций под этот фильтр.</p>';

    box.querySelectorAll('.card').forEach(function (el) {
      var id = el.getAttribute('data-id');
      el.querySelectorAll('.patent button').forEach(function (b) {
        b.onclick = function () {
          var v = picks[id] || {};
          v.marks = v.marks || {};
          var i = b.getAttribute('data-i'), val = b.getAttribute('data-v');
          v.marks[i] = v.marks[i] === val ? undefined : val;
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
    cards.forEach(function (c) {
      var v = picks[c.cid];
      if (v && (v.marks || v.comment)) out[c.cid] = { marks: v.marks || {}, comment: v.comment || '' };
    });
    var text = JSON.stringify(out, null, 1);
    var ok = function () {
      var el = document.getElementById('copied'); el.hidden = false;
      setTimeout(function () { el.hidden = true; }, 2000);
    };
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(ok, function () { prompt('Скопируйте:', text); });
    else prompt('Скопируйте:', text);
  };

  fetch('/lab/reframe.json', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (data) { cards = data; render(); })
    .catch(function () {
      document.getElementById('cards').innerHTML = '<p class="lab-note">Не удалось загрузить reframe.json.</p>';
    });
})();
