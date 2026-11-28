// Blind review of problem statements: pick the best and the worst of three.
(function () {
  // ?set=stage1 loads statements-stage1.json; each set keeps its own picks
  var SET = (new URLSearchParams(location.search).get('set') || '').replace(/[^a-z0-9-]/g, '');
  var KEY = 'triz-lab-statements' + (SET ? '-' + SET : '');
  var DATA_URL = '/lab/statements' + (SET ? '-' + SET : '') + '.json';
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
  function md(s) { return esc(s).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>').replace(/\*(\S.*?)\*/g, '<i>$1</i>'); }
  function rated(v) { return v && (v.best != null || v.none); }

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
    return '<article class="card" data-id="' + c.cid + '"' + (rated(v) ? ' data-v="keep"' : '') + '>' +
      '<div class="card-meta"><span>#' + n + '</span><span>' + c.cid + '</span></div>' +
      '<h2>' + esc(ru ? c.title_ru : c.title) + '</h2>' +
      '<p class="text' + (text.length > 900 ? ' clamp' : '') + '">' + esc(text) + '</p>' +
      (text.length > 900 ? '<button class="more">Показать ситуацию целиком</button>' : '') +
      '<p class="src"><a href="' + esc(c.link) + '" target="_blank" rel="noopener">Оригинал на Stack Exchange</a> · ' +
      esc(c.author) + ' · ' + esc(c.license) + '</p>' +
      '<div class="answers three">' + c.options.map(function (o, i) {
        var cls = v.best === i ? ' best' : v.worst === i ? ' worst' : '';
        return '<section class="answer' + cls + '"><h3>' + (SET === 'questions' ? 'Вариант ' : 'Формулировка ') + (i + 1) + '</h3><div class="text">' + md(o) + '</div>' +
          '<div class="verdict"><button data-k="best" data-i="' + i + '"' + (v.best === i ? ' class="on"' : '') + '>Лучшая</button>' +
          '<button data-k="worst" data-i="' + i + '"' + (v.worst === i ? ' class="on"' : '') + '>Худшая</button></div></section>';
      }).join('') + '</div>' +
      '<div class="verdict"><button data-k="none"' + (v.none ? ' class="on"' : '') + '>Все три мимо</button>' +
      '<textarea placeholder="Почему (необязательно)">' + esc(v.comment) + '</textarea></div>' +
      '</article>';
  }

  function render() {
    chips(document.getElementById('filters'), FILTERS, state.filter, function (id) { state.filter = id; });
    chips(document.getElementById('langs'), LANGS, state.lang, function (id) { state.lang = id; });
    var done = cards.filter(function (c) { return rated(picks[c.cid]); }).length;
    document.getElementById('counts').textContent = 'Оценено ' + done + ' из ' + cards.length;

    var shown = cards.filter(function (c) {
      var has = rated(picks[c.cid]);
      return state.filter === 'all' || (state.filter === 'done' ? has : !has);
    });
    var box = document.getElementById('cards');
    box.innerHTML = shown.map(function (c) { return card(c, cards.indexOf(c) + 1); }).join('') ||
      '<p class="lab-note">Нет ситуаций под этот фильтр.</p>';

    box.querySelectorAll('.card').forEach(function (el) {
      var id = el.getAttribute('data-id');
      el.querySelectorAll('.verdict button').forEach(function (b) {
        b.onclick = function () {
          var v = picks[id] || {};
          var k = b.getAttribute('data-k');
          if (k === 'none') {
            v.none = !v.none;
          } else {
            var i = +b.getAttribute('data-i');
            var other = k === 'best' ? 'worst' : 'best';
            v[k] = v[k] === i ? undefined : i;
            if (v[other] === i) v[other] = undefined;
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
    cards.forEach(function (c) {
      var v = picks[c.cid];
      if (v && (rated(v) || v.comment || v.worst != null)) {
        out[c.cid] = { best: v.best == null ? null : v.best, worst: v.worst == null ? null : v.worst,
                       none: !!v.none, comment: v.comment || '' };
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
    .then(function (data) { cards = data; render(); })
    .catch(function () {
      document.getElementById('cards').innerHTML = '<p class="lab-note">Не удалось загрузить ' + DATA_URL + '.</p>';
    });
})();
