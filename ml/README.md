# ml/ — Пайплайн ML-инженерии (Фаза 1)

> Новичку в теме: сначала прочитайте [GUIDE.md](GUIDE.md) — что такое SFT/DPO/RAG
> и что именно мы делаем с текстами на каждом шаге.

Здесь живёт всё, что относится к подготовке данных и обучению модели:
ETL теоретического архива ТРИЗ, генерация синтетических датасетов (SFT/DPO),
тонкая настройка (QLoRA) и оценка качества.

## Этап 1. Data Engineering & ETL

- Парсинг неструктурированного архива статей по ТРИЗ (`beautifulsoup4`, `trafilatura`).
- Нормализация старых кодировок (`CP1251` → `UTF-8`).
- Смысловая сегментация и извлечение атомарных правил/эвристик/примеров критики
  в строгие JSON-схемы (`pydantic`).

## ETL (реализовано)

Источник — **живой сайт** `triz.org.ua`. Git-репозиторий
`dimustriz/triz.org.ua` не обновлялся с 2019-07 (последний коммит — С145):
в нём нет справочника 13–16-й редакций и работ С146–С149, зато лежат
устаревшие `.htm`-дубли, которые сайт больше не отдаёт.

```bash
cd ml
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# скачать страницы и документы (без картинок); --seeds-from добавляет
# страницы, на которые нет ссылок (упомянуты только текстом в библиографии)
python etl/crawl.py data/site --docs-only --seeds-from ~/repos/triz.org.ua
python etl/extract.py data/site -o data/articles.jsonl --min-chars 200
```

`extract.py` декодирует Windows-1251 → UTF-8, вычищает навигацию и служебные
страницы, читает вложения `.pdf`/`.pptx` (заголовок — текст ссылки на них) и
пишет по одной JSON-записи на документ: `{file, section, title, meta, text, chars}`.

## Извлечение методологии (пилот)

Корпус — в основном теория (аксиоматика ТРИЗ, СПМ, полемика), а не задачи с
ответами. Поэтому из статей извлекаются не пары «задача → решение», а
**атомарные элементы методологии автора** с дословными цитатами:

```bash
cp .env.example .env                  # вписать DEEPSEEK_API_KEY (или другой провайдер)
python etl/rules.py --title "С108." --title "16-е" --dry-run
python etl/rules.py --title "С108." --title "16-е" -o data/rules/pilot.jsonl
python etl/review.py data/rules/pilot.jsonl -o data/rules/pilot.md     # читаемый отчёт
python etl/annotate.py sample data/rules/pilot.jsonl -o data/rules/eval_sheet.md
python etl/annotate.py score data/rules/eval_sheet.md                  # после ручной оценки
pytest tests
```

Типы элементов: `concept`, `principle`, `rule`, `diagnostic`, `procedure`.
Позиция автора (`stance`): `endorses` — утверждает сам, `criticizes` —
опровергает (материал для агента-критика), `reports` — пересказывает чужое.

Две проверки:
1. каждая цитата сверяется с исходным текстом (с нормализацией регистра, ё/е,
   кавычек, тире и разрывов строк из HTML);
2. **другая** модель (`CHECK_MODEL`, по умолчанию `deepseek-flash`) проверяет,
   что цитаты подтверждают формулировку и что позиция автора указана верно.

Не прошедшие элементы помечаются `verified=false` и не идут в синтез. Точность
проверенных измеряется ручной оценкой выборки (`annotate.py`). Фрагменты
обрабатываются параллельно (`--workers`); запуск возобновляемый.

## Этап 2. Синтез, привязанный к методологии

Задача — не дать модели-учителю подменить методологию автора своими
«усреднёнными» представлениями.

1. **Граф методологии** (`etl/dates.py` + `etl/graph.py`, реализовано на пилоте).
   Повторы одной мысли из разных статей и редакций сводятся в узел, все версии
   сохраняются в хронологическом порядке. **Постулат: более позднее утверждение
   автора вернее** (автор сам это фиксирует: «Предыдущие версии Аксиоматики …
   утрачивают свою силу», С145). Действующая версия узла — самая поздняя, в
   формулировке автора; у каждой версии указано, что изменилось: повтор,
   уточнение, существенное изменение, смена позиции. Смены позиции проверяет
   человек. Ни один источник не считается каноном сам по себе — включая
   справочник: решает дата.

   ```bash
   python etl/dates.py -o data/dates.json --report data/dates.md
   python etl/graph.py data/rules/pilot.jsonl -o data/graph/pilot.jsonl --report data/graph/pilot.md
   ```

   Даты: подпись в конце текста → библиография автора → оглавление справочника →
   по соседям в серии С или по номеру файла (имена файлов инкрементальны). Ручные
   поправки — `etl/dates_overrides.csv`. Похожие элементы находятся локальными
   эмбеддингами (`fastembed`), разбиение на «одну мысль» и тип изменения
   определяет модель.
2. **Реальные разборы автора.** Из отзывов и полемических статей извлекаются
   тройки `ситуация → анализ → вывод` — примеры применения метода самим автором.
3. **Синтез с обязательными ссылками на правила.** Учитель генерирует задачи
   (инженерия и бизнес); каждый шаг решения ссылается на ID элементов графа.
   Верификатор с текстами правил в контексте проверяет корректность применения.
4. **DPO-пары** возникают из верификации: `chosen` — разбор, прошедший проверку;
   `rejected` — компромиссный или противоречащий правилам ответ.
5. **Eval без ручной разметки:** на отложенных разборах автора модель получает
   исходную ситуацию, её вывод сравнивается с выводом автора.
6. **Инженерный режим** дополнительно опирается на патенты (BigQuery): background
   → противоречие → решение по формуле, с фильтром инкрементальных патентов.
7. Человек — выборочная проверка 30–50 примеров на итерацию, а не написание
   эталонов с нуля.

## Этап 3. Обучение и оценка

- SFT/DPO — по отдельным шагам state machine, а не монолитной цепочкой, и только
  там, где eval показывает разрыв с baseline (frontier-модель + RAG).
- База (лицензия Apache 2.0, выбор — по eval, а не заранее):
  - **Qwen3.5-9B** — первая модель: дешёвое обучение и инференс, быстрый холодный старт;
  - **Qwen3.8-27B** — основной кандидат: сильнее в рассуждениях и языках (RU/UK);
  - запасной — **Qwen3.5-35B-A3B** (MoE, 3B активных параметров: быстрая генерация).

  Обе основные модели учатся на одних данных и сравниваются на eval; 9B берём,
  если она почти не уступает 27B. Модели с лицензией `other` не используем.
- Данные — мультиязычные: ~70–80 % английский, остальное RU/UK/DE/ES/IT/PT;
  eval — минимум на EN/RU/UK/PT.
- Стек: `Unsloth` + `Hugging Face TRL`, **bf16 LoRA** (для Qwen3.5 Unsloth не
  рекомендует 4-битный QLoRA), генерация — `vLLM`; всё на Modal (L40S).
- Оценка: слепое попарное сравнение судьёй другой семьи моделей (Claude), каждая
  пара в обоих порядках; нейтральные критерии отдельно от авторских.
- Мониторинг: `Langfuse`.

> **Результат первого эксперимента (2026-11-23):** дообучение Qwen3.5-9B на 380
> разборах учителя не улучшило ответы, а для метода автора ухудшило; на 9B метод в
> промпте не лучше ответа без метода. Подробности — [eval/RESULTS.md](eval/RESULTS.md).

## Эксперимент: дообучение × метод

Сравниваются пять условий на одной базе (Qwen3.5-9B): без метода; классическая ТРИЗ (Б)
и метод автора (В) в промпте; Б и В в промпте + LoRA, обученная на разборах по этому
методу. Промпты методов — [eval/prompts.py](eval/prompts.py), шаги метода В с
цитатами — [eval/method_v.md](eval/method_v.md).

```bash
# 1. реальные ситуации со Stack Exchange: проверочные (последние 90 дней) и обучающие (раньше)
python eval/collect_situations.py -o data/eval/test.jsonl --days 90 -n 50 --pages 2
python eval/collect_situations.py -o data/eval/train.jsonl --days 1100 --skip-days 120 -n 400 \
    --pages 4 --exclude data/eval/test.jsonl
# творческие ситуации (текст, дизайн, музыка, фото) — отдельный класс, ветка eval/method_v_creative.md
python eval/collect_situations.py --creative -o data/eval/test_creative.jsonl --days 365 -n 20 --pages 2
# перевод на русский и выкладка на triz.wf/lab/ для ручного отбора
python eval/make_lab.py data/eval/test_creative.jsonl
# решения с /lab/ → data/eval/creative_review.json; «оставить» → test_creative_final.jsonl (тест),
# «сомнительно» → explore_creative.jsonl (разведка, без выводов о методе)
# перекрёстный эксперимент: 5 семейств моделей × 3 способа, судьи чужих семейств
python eval/cross.py prepare
python eval/cross.py gen   data/eval/cross/situations.jsonl -o data/eval/cross/answers.jsonl
python eval/cross.py judge data/eval/cross/answers.jsonl -o data/eval/cross/verdicts.jsonl
python eval/cross.py report data/eval/cross/answers.jsonl data/eval/cross/verdicts.jsonl -o data/eval/cross/report.md
# слепая ручная оценка на triz.wf/lab/blind.html; ключ — data/eval/cross/blind_key.json (не публикуется)
python eval/make_blind.py make
python eval/make_blind.py score picks.json
# второй набор: дешёвая модель против дорогой (без метода) и 9B без метода против дообученной;
# страница triz.wf/lab/blind?set=models
python eval/make_blind.py make2
python eval/make_blind.py score2 picks.json
# слепая оценка постановки задачи (первый пункт ИТОГа) на triz.wf/lab/statements.html
python eval/statements.py make
python eval/statements.py score picks.json
# двухэтапный протокол, этап 1: только постановка (НЯ → «Если — то — но» ×2 → задача), без решений;
# страница triz.wf/lab/statements?set=stage1
python eval/cross.py gen data/eval/cross/stage1_situations.jsonl -o data/eval/cross/stage1.jsonl \
    --stage statement --models deepseek gpt qwen
python eval/statements.py make1
python eval/statements.py score --stage1 picks.json
# формат постановки v2 (проверки эксперта, без метода) против v1; страница triz.wf/lab/blind?set=v2
python eval/cross.py gen data/eval/cross/stage1_situations.jsonl -o data/eval/cross/stage1.jsonl \
    --stage statement --methods A2 --models deepseek gpt qwen
python eval/make_blind.py make3
python eval/make_blind.py score3 picks.json
# «система спрашивает»: черновик постановки + 2–3 вопроса спрашивающему; triz.wf/lab/statements?set=questions
python eval/cross.py gen data/eval/cross/stage1_situations.jsonl -o data/eval/cross/stage1.jsonl \
    --stage statement --methods Q --models deepseek gpt qwen   # --via-openrouter, если прямой счёт пуст
python eval/statements.py make-q
python eval/statements.py score-q picks.json
# решающая проверка: повороты сюжета (просто / ожидаемое запрещено + конкурирующие структуры);
# страница triz.wf/lab/blind?set=plot2 (отбор: только вопросы «что дальше в моём сюжете»)
python eval/plot.py collect && python eval/plot.py gen && python eval/plot.py page
python eval/plot.py score picks.json
# постановка сюжетных задач (без решений, три способа); triz.wf/lab/statements?set=plot
python eval/cross.py gen data/eval/plot/situations2.jsonl -o data/eval/plot/statements.jsonl --stage statement --methods A Б В --models deepseek
python eval/plot.py statements && python eval/plot.py statements-score picks.json
# абсолютная оценка свободных ответов сильной модели (без метода): triz.wf/lab/absolute
python eval/absolute.py make && python eval/absolute.py score picks.json
# нашла ли модель настоящую задачу эксперта, если её нацелить только на это: triz.wf/lab/reframe
python eval/reframe.py gen && python eval/reframe.py page && python eval/reframe.py score picks.json
# решающая проверка: патенты по противоречию против поиска по смыслу (BIG-PATENT, CC BY 4.0);
# страница triz.wf/lab/patents
python eval/patents.py label-situations && python eval/patents.py label-patents
python eval/patents.py search && python eval/patents.py page
python eval/patents.py score picks.json
# 2. учитель пишет разборы по Б и В; из них — SFT-наборы на одних и тех же ситуациях
python eval/run_methods.py run data/eval/train.jsonl -o data/eval/train_answers.jsonl --methods Б В --workers 5
python eval/make_sft.py data/eval/train_answers.jsonl --situations data/eval/train.jsonl -o data/sft
# 3. обучение и генерация на Modal (окружение .venv-modal на Python 3.12)
modal volume put -f triz-wf data/sft /sft
modal run train/modal_app.py::train --method Б
modal run train/modal_app.py::train --method В
modal run train/modal_app.py::generate --situations data/eval/test.jsonl --output data/eval/test_answers.jsonl
# 4. слепое сравнение и статистика
python eval/run_methods.py judge data/eval/test_answers.jsonl -o data/eval/test_neutral.jsonl \
    --situations data/eval/test.jsonl --model anthropic/claude-sonnet-4-6 --rubric neutral \
    --pairs Б-ft,Б-prompt В-ft,В-prompt Б-ft,В-ft Б-prompt,В-prompt 0,Б-prompt 0,В-prompt
python eval/analyze.py data/eval/test_neutral.jsonl -o data/eval/results.md
```

## Целевая структура

```
ml/
├── etl/            # скачивание, очистка, извлечение методологии, датировка, граф
├── eval/           # ситуации, способы разбора, судья, SFT-наборы, статистика
├── train/          # Modal: Unsloth bf16 LoRA + генерация vLLM
├── tests/          # pytest
└── data/           # исходники и артефакты (gitignored)
```
