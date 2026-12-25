// Absolute review of single answers: is the real task understood, does the solution work.
(function () {
  var KEY = 'triz-lab-absolute';
  var QUESTIONS = [
    { id: 'task', label: 'Задача понята' },
    { id: 'solution', label: 'Решение годится' },
  ];
  var MARKS = [
    { id: 'yes', label: 'Да' },
    { id: 'partly', label: 'Отчасти' },
    { id: 'no', label: 'Нет' },
  ];
  var FILTERS = [
    { id: 'all', label: 'Все' },
    { id: 'none', label: 'Без оценки' },
    { id: 'done', label: 'Оценённые' },
  ];
  var LANGS = [{ id: 'ru', label: 'Ситуация: RU' }, { id: 'en', label: 'EN' }];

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
  function md(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>'); }
  function done(c) { var v = picks[c.cid] || {}; return !!(v.task && v.solution); }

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
    var ru = state.lang === 'ru';
    var text = ru ? c.text_ru : c.text;
    return '<article class="card" data-id="' + c.cid + '"' + (done(c) ? ' data-v="keep"' : '') + '>' +
      '<div class="card-meta"><span>#' + n + '</span><span>' + c.cid + '</span></div>' +
      '<h2>' + esc(ru ? c.title_ru : c.title) + '</h2>' +
      '<p class="text' + (text.length > 900 ? ' clamp' : '') + '">' + esc(text) + '</p>' +
      (text.length > 900 ? '<button class="more">Показать ситуацию целиком</button>' : '') +
      '<p class="src"><a href="' + esc(c.link) + '" target="_blank" rel="noopener">Оригинал на Stack Exchange</a> · ' +
      esc(c.author) + ' · ' + esc(c.license) + '</p>' +
      '<section class="answer"><h3>Ответ</h3><div class="text">' + md(c.answer) + '</div></section>' +
      QUESTIONS.map(function (q) {
        return '<div class="verdict crit"><span class="crit-label">' + q.label + ':</span>' + MARKS.map(function (x) {
          return '<button data-q="' + q.id + '" data-v="' + x.id + '"' + (v[q.id] === x.id ? ' class="on"' : '') + '>' + x.label + '</button>';
        }).join('') + '</div>';
      }).join('') +
      '<div class="verdict"><textarea placeholder="Что упущено или неверно (необязательно)">' + esc(v.comment) + '</textarea></div>' +
      '</article>';
  }

  function render() {
    chips(document.getElementById('filters'), FILTERS, state.filter, function (id) { state.filter = id; });
    chips(document.getElementById('langs'), LANGS, state.lang, function (id) { state.lang = id; });
    document.getElementById('counts').textContent = 'Оценено ' + cards.filter(done).length + ' из ' + cards.length;
    var shown = cards.filter(function (c) {
      return state.filter === 'all' || (state.filter === 'done' ? done(c) : !done(c));
    });
    var box = document.getElementById('cards');
    box.innerHTML = shown.map(function (c) { return card(c, cards.indexOf(c) + 1); }).join('') ||
      '<p class="lab-note">Нет ответов под этот фильтр.</p>';

    box.querySelectorAll('.card').forEach(function (el) {
      var id = el.getAttribute('data-id');
      el.querySelectorAll('.verdict button').forEach(function (b) {
        b.onclick = function () {
          var v = picks[id] || {};
          var q = b.getAttribute('data-q'), val = b.getAttribute('data-v');
          v[q] = v[q] === val ? undefined : val;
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
      if (v && (v.task || v.solution || v.comment)) {
        out[c.cid] = { task: v.task || null, solution: v.solution || null, comment: v.comment || '' };
      }
    });
    var text = JSON.stringify(out, null, 1);
    var ok = function () {
      var el = document.getElementById('copied'); el.hidden = false;
      setTimeout(function () { el.hidden = true; }, 2000);
    };
    if (navigator.clipboard) navigator.clipboard.writeText(text).then(ok, function () { prompt('Скопируйте:', text); });
    else prompt('Скопируйте:', text);
  };

  fetch('/lab/absolute.json', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (data) { cards = data; render(); })
    .catch(function () {
      document.getElementById('cards').innerHTML = '<p class="lab-note">Не удалось загрузить absolute.json.</p>';
    });
})();
