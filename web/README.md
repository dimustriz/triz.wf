# web/ — оболочка triz.wf на Cloudflare Pages (Фаза 3)

Сверхлёгкий пошаговый wizard (State Machine), который ведёт пользователя по
жёсткому алгоритму ТРИЗ. Собран без фреймворков — чистые HTML/CSS/JS.

## Структура

```
web/
├── index.html            # каркас страницы
├── style.css             # стили
├── app.js                # state machine мастера
├── lab/                  # технический раздел /lab/ (noindex): ручной отбор ситуаций,
│                         #   данные — ml/eval/make_lab.py → lab/situations.json
├── functions/api/solve.js # Pages Function: POST /api/solve
└── wrangler.toml         # конфиг Pages
```

## Локальный запуск

```bash
cd web
npx wrangler pages dev . --port 4321
```

Откройте http://localhost:4321 — мастер пройдёт все шаги и на финале вызовет
`POST /api/solve` (сейчас вернёт заглушку 501, пока не настроен бэкенд).

## Деплой

```bash
cd web
python3 stamp.py   # версии ?v=<хеш> у JS/CSS: иначе браузеры до 4 ч держат старые файлы
npx wrangler pages deploy . --project-name=triz-wf --branch=production
```

На домене triz.wf Cloudflare ставит статике кэш браузера на 4 часа поверх правил
`_headers`, поэтому изменённый JS/CSS доходит только с новым адресом — его и даёт
`stamp.py`.

Перед релизом подключите бэкенд через переменную окружения:

```bash
npx wrangler pages secret put TRIZ_SOLVER_API --project-name=triz-wf
```

## Контракт `/api/solve`

Фронтенд шлёт `POST /api/solve` с телом:

```json
{ "mode": "engineering", "problem": "...", "context": "..." }
```

Ожидаемый ответ (200):

```json
{
  "cleaned_problem": "...",
  "contradiction": "...",
  "physical_contradiction": "...",
  "ideal_final_result": "...",
  "analogies": ["..."],
  "critique": "...",
  "solution": "..."
}
```

> Стриминг (SSE) и приём платежей (Paddle) добавляются на Фазе 3 чек-листа.
