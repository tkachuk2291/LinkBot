# LinkBot — база знаний

Бот @link_parcer_bot: присылаешь ссылку на Instagram/TikTok/YouTube — скачивает видео (или фото с музыкой),
отправляет его и дописывает в подпись выжимку от Gemini. Для обычных ссылок на статьи — только выжимка.

## Устройство
- Один файл `main.py`, aiogram 3, yt-dlp, ffmpeg, Gemini (`google-genai`).
- `get_media` → `fetch` (yt-dlp) → `make_telegram_friendly` (H.264 + faststart, иначе Telegram играет только звук).
- Instagram: cookies из профиля Chromium контейнера `browser` (`BROWSER_PROFILE`), при ошибке повтор без cookies.
- Посты только с фото: картинка + музыка из Instagram API → `photo_with_music` склеивает видео. Ролик максимум 15 с (`PHOTO_MUSIC_MAX`, владелец 2026-12-21); `cut_audio` тянет с CDN только этот кусок через ffmpeg, при ошибке — весь трек.
- Лимит Telegram для ботов — 50 МБ; больше — только выжимка.
- `process_link` — общая логика для нового сообщения и для повтора из очереди.

## Протухшие cookies Instagram (с 2026-11-20)
- `cookies.py`: если скачивание с cookies упало не из-за сети, а без cookies прошло — cookies считаются мёртвыми (`mark_dead`).
- `cookies.watch` раз в минуту: шлёт владельцу (`SCAN_CHAT_ID`) «🔑 Instagram разлогинил бота…» со ссылкой на браузер (`BROWSER_URL`), напоминает раз в сутки.
- Когда меняется файл `Cookies` профиля (человек залогинился), не чаще раза в 5 мин проверяет cookies на упавшей ссылке
  (`instagram_cookies_work`); работают — пишет «✅ Вход в Instagram сохранён». Также оживляет любая удачная закачка с cookies.
- Cookies живут в профиле Chromium (`~/linkbot-browser`), бот читает их при каждой закачке — после входа сохранять ничего не надо.
- Браузер снаружи: `tailscale serve --bg --https=3443 http://127.0.0.1:3000` → https://server.tail637fbe.ts.net:3443/
  (только внутри tailnet: iPhone и MacBook владельца). Вход — BROWSER_USER/BROWSER_PASSWORD из stack.env.
- `SCAN_CHAT_ID` и `BROWSER_URL` заданы в `stack.env` (дефолт SCAN_CHAT_ID в compose — 0).

## Очередь при сбоях сети (с 2026-10-18)
- `is_network_error` смотрит всю цепочку исключений (таймауты, DNS, curl 6/7/28/35/56, TelegramNetworkError).
- Если ошибка сетевая или `internet_ok()` = False — ссылка пишется в `/data/pending.json` (том `~/linkbot-data`).
- `retry_pending` раз в минуту: есть сеть → `retry_one` докачивает и отвечает на исходное сообщение.
  Статус-сообщение переиспользуется. Через 24 ч без сети — сдаётся.
- Закрытые/удалённые посты в очередь не попадают.
- Медленная сеть (с 2026-11-03): закачка дольше `DOWNLOAD_TIMEOUT` (120 с) обрывается через progress hook
  (`SlowDownload`, «operation too slow») и ссылка уходит в очередь; `socket_timeout` 20 с.
  При сетевой ошибке повтор без cookies не делается. Очередь повторяется, только если `network_fast()`:
  1 МБ с speed.cloudflare.com качается со скоростью ≥ `MIN_SPEED` (200 КБ/с).

## Дочитка пропущенных постов (с 2026-11-19)
- `history.py`, состояние в `/data/channels.json`: по каждому каналу `last` (последний виденный id), `done` (обработанные), `sent` (что отправил сам бот; пишет request-middleware `RememberSent`).
- При старте через 30 с `catch_up` проходит каждый канал с `last-19` вперёд до 30 пропусков подряд.
  Bot API не умеет читать историю, поэтому пост пересылается в личку владельцу (`SCAN_CHAT_ID`, задаётся переменной окружения, без неё дочитка не работает) без звука и сразу удаляется.
- Отвеченность без состояния: после поста со ссылкой должен идти ответ бота («📝 Выжимка», «Не удалось», «📡»…), иначе ссылка обрабатывается (`_answered`).
- `claim`/`release` не дают живому обработчику и дочитке ответить на один пост дважды.
- Подключить канал, которого нет в `channels.json`: переслать боту в личку пост из канала (только из `SCAN_CHAT_ID`) — проверка пойдёт с этого поста.
  Новый канал также регистрируется сам по `my_chat_member` и первому посту.
- Обрабатываются все ссылки в сообщении и ссылки в подписях к фото/видео.

## Выжимки: Gemini → Claude
- Сначала Gemini (`gemini-flash-latest`, потом запасные). Если все упёрлись в 429/500/503 или 402 (кончились кредиты) — Claude.
- Claude идёт через хост: бот кладёт `job.json` + 8 кадров ролика в `/data/claude/<id>/` (на хосте `~/linkbot-data/claude`),
  systemd-сервис `linkbot-claude` (`claude_worker.py`, юнит в репо `linkbot-claude.service`) запускает `claude -p` под логином пользователя server и пишет `result.json`.
  Журнал: `journalctl -u linkbot-claude`. Таймаут ожидания в боте 420 с.

## Mini App настроек (с 2026-12-21)
- https://server.tail637fbe.ts.net:8443/link/ (Funnel `/link` → 127.0.0.1:8099). Открывается кнопкой меню «Настройки», кнопкой «⚙️ Настройки» в /start и /settings (только личка).
- Стек Django + DRF (`web/backend`, app `prefs`, SQLite `~/linkbot-data/web/db.sqlite3`) + React/Vite (`web/frontend`, nginx). Сервисы `api` и `web` в том же стеке `link_bot`.
- Настройки на чат (`ChatSettings`): send_media, summary, articles, music, instagram/tiktok/youtube, language (ru/uk/en), length (short=400 симв./full).
  Личка — сам пользователь; каналы из `channels.json` — владелец (ALLOWED_IDS) или админ канала (`getChatMember`, кэш 10 мин).
- Вход по Telegram initData (HMAC с BOT_TOKEN, 7 дней). Бот читает `GET /api/internal/settings/<chat_id>` с `X-Internal-Token` (`prefs.py`, кэш 20 с; API лежит — старые или дефолтные настройки). Снаружи `/api/internal/` закрыт в nginx.
- Swagger `/link/api/docs/`, Django admin `/link/admin/` (anton, пароль `DJANGO_SUPERUSER_PASSWORD` в stack.env compose/1). Тесты: `python manage.py test prefs` в `web/backend`.
- Chat id каналов отрицательные — в urls свой конвертер `<chat:...>` (`<int:>` минус не принимает).
- Деплой: скопировать в compose/1 `main.py prefs.py docker-compose.yaml .dockerignore` и `web/` (без node_modules/dist), `up -d --build bot api web`.

## Деплой
- Стек Portainer `link_bot`, файлы стека: `/var/lib/docker/volumes/portainer_data/_data/compose/1`, секреты в `stack.env`.
- Сервисы: `bot` (наш код) и `browser` (lscr.io/linuxserver/chromium, порт 127.0.0.1:3000, для входа в Instagram).
- Тома: `/home/server/linkbot-browser:/browser:ro`, `/home/server/linkbot-data:/data`.

## Логи
- Статистика для админ-бота: `stat(result, source)` пишет `event: "stat", stat: "links"` с `result` (video/photo/summary/failed/private/too_big/queued) и `source`.
- JSON в stdout (`logsetup.py`), поля: ts, level, bot=link-bot, logger, msg, where, update_id, chat_id, user_id, text, traceback.
- yt-dlp пишет через `YdlLogger` в root-логгер; ожидаемые предупреждения для фото-постов отфильтрованы.

## Инциденты
- **2026-10-18 07:25–07:28 UTC** — «Не удалось скачать видео». Причина: на сервере пропадали сеть/DNS
  (systemd-resolved, DNS Tailscale 100.100.100.100 в degraded-режиме), таймауты к Telegram, instagram.com, cdninstagram, tiktok.
  Код ни при чём. Решение: очередь повторов (см. выше). Упавшие до фикса ссылки не восстановить — chat_id не логировался.
- **2026-10-21 22:52–23:10 UTC** — `[download] Got error: Connection broken: BrokenPipeError` при повторе из очереди.
  Причина: снова деградация сети до Instagram (DNS-ошибки, read timeout к cdninstagram, curl 28; из контейнера instagram.com
  не отвечал). Очередь сработала: рилс DeW0nZUowzl из двух каналов в `pending.json`. Дыра: «broken pipe»/«connection broken»
  не входили в `NETWORK_MARKERS` — если бы это была последняя ошибка при живом `internet_ok()`, ссылка ушла бы в failed.
  Фикс: добавлены маркеры, коммит 0fcbc1d.
- **2026-11-03 ~20:40–21:20 UTC** — ссылки обрабатывались по 2.5–12 минут, два рилса ушли в очередь.
  Причина: на сервере почти не работает интернет — Wi-Fi (wlp3s0, сигнал −76 dBm), скорость ~16–20 КБ/с,
  IPv6 не качает вообще, DNS отвечает 0.5–1.5 с, временами `Could not resolve host`. Ping при этом нормальный.
  Код ни при чём: медленная закачка с cdninstagram → read timeout → повтор без cookies → DNS-ошибка → очередь.
  Фикс: обрыв медленной закачки и очередь (см. «Очередь»).
  Проверка: `curl -4 -so /dev/null -w "%{speed_download}\n" "https://speed.cloudflare.com/__down?bytes=10000000"`.

- **2026-11-05 23:04 → 2026-11-19 10:21 UTC** — сервер был выключен 2 недели. После включения бот не ответил на 7 ссылок:
  Telegram хранит неполученные апдейты только 24 ч. Также json-лог Docker испорчен нулями (`docker logs` молчал, ошибка
  «Error decoding log file \x00») — пересоздание контейнера даёт новый лог. Фикс: дочитка пропущенных постов (см. выше), 7 ссылок обработаны.
- **2026-11-20 10:47 UTC** — `[Instagram] Df8Z9NJtJ6P: Video info extraction failed: HTTP Error 400` (рилс из лички и канала).
  Причина: снова деградация сети — всю ночь таймауты к Telegram, из контейнера `yt-dlp -s` к instagram.com падает с curl 28
  (connect timeout 20 с). Попытка с cookies получила 400 от Instagram API, повтор без cookies упёрся в таймаут → ссылка ушла в очередь
  (`No network, queued`). Код отработал штатно, изменений нет. Если 400 с cookies повторится при живой сети — проверить вход в Instagram в `browser`.
  Дополнение: при живой сети 400 с cookies повторялся стабильно, без cookies рилс открывался — вход протух (cookies от 2026-10-01). Фикс: детектор протухших cookies (см. выше). Обновление yt-dlp до 2026.10.26 отложено: PyPI с сервера не качался.
- **2026-11-20 12:32 UTC** — снова `[Instagram] Df8Z9NJtJ6P: Video info extraction failed: HTTP Error 400` при повторе из очереди.
  Причина: cookies по-прежнему протухшие (с cookies 400, без них рилс находится и качается), но сеть медленная (~50 КБ/с):
  повтор без cookies обрывался по `DOWNLOAD_TIMEOUT` (`SlowDownload`) и молча возвращался в очередь. `mark_dead` вызывался
  только после удачной закачки, поэтому владелец не получал «🔑 Instagram разлогинил бота».
  Фикс: `SlowDownload` при повторе без cookies тоже помечает cookies мёртвыми, коммит 178d70e. Нужен вход в Instagram в `browser`.
- **2026-11-20 13:3x–14:05 UTC** — `[Instagram] Df8Z9NJtJ6P: Video info extraction failed: HTTP Error 400` при повторе из очереди.
  Причина: сеть сервера лежала ~30 мин (141 попытка `getUpdates`, DNS `Name or service not known` к api.telegram.org);
  после восстановления повтор с cookies снова получил 400 — cookies всё ещё протухшие. Код отработал штатно: повтор без cookies
  прошёл, `mark_dead` сработал, рилс отправлен (14:04:59). Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-20 17:15–19:05 UTC** — `[Instagram] <id>: Video info extraction failed: HTTP Error 400` на каждом новом рилсе
  (DfpWrUKt1r6, DftzWbaBB5w, De4JcibgPc-, Df9sJz-IBMg). Причина та же: вход в Instagram в `browser` так и не обновлён, cookies
  протухшие (`dead` с 14:04, уведомление владельцу ушло, повтор — раз в сутки). Повтор без cookies каждый раз успешен, все рилсы
  отправлены. Изменений кода нет. Ошибка будет повторяться на каждой ссылке Instagram, пока владелец не войдёт в `browser`.
- **2026-11-21 20:32 UTC** — `[Instagram] DZk8X3-RLJX: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram в `browser` протухшие, вход не обновлён. Повтор без cookies успешен через 4 с, рилс отправлен.
  Изменений кода нет. Ошибка будет повторяться на каждой ссылке Instagram, пока владелец не войдёт в `browser`.
- **2026-11-21 20:49 UTC** — `[Instagram] DerVgdqoCIn: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен. Изменений кода нет.
- **2026-11-22 09:21 UTC** — `[Instagram] Df_pRJmA37_: Video info extraction failed: HTTP Error 400` (фото-пост из канала).
  Причина 400 та же: cookies протухшие, повтор без cookies прошёл, фото отправлено. Но выжимка упала: `ValueError: Unknown mime type`
  — Instagram отдал картинку `image.webp`, а в slim-образе `mimetypes` не знает `.webp`, и `gemini.aio.files.upload` не смог определить тип.
  Фикс: `mimetypes.add_type("image/webp", ".webp")` в `main.py`, коммит 101936b. Вход в Instagram в `browser` всё ещё нужен.
- **2026-11-22 09:21 UTC** — инцидент #16 `ValueError: Unknown mime type` — та же запись, что выше (webp-фото Df_pRJmA37_), алерт пришёл после фикса.
  Проверено: в задеплоенном контейнере `mimetypes.guess_type('a.webp')` → `image/webp`, новых ошибок нет. Код не менялся.
- **2026-11-23 19:28 UTC** — инцидент #18 `[Instagram] DgDZ1vjOxSi: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 16 с, рилс отправлен (`result: video`).
  В 17:40–17:45 файл `Cookies` менялся, но проверка `_recheck` была пропущена из-за DNS-сбоя сети; в 19:28 cookies всё ещё дают 400.
  Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-22 09:23 UTC** — инцидент #17 `[Instagram] Df_pRJmA37_: Video info extraction failed: HTTP Error 400` (повторная отправка того же поста после деплоя).
  Причина та же: cookies Instagram протухшие. Повтор без cookies прошёл, фото отправлено, ошибки mime больше нет (фикс 101936b работает).
  Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-25 13:27 UTC** — инцидент #19 `[Instagram] Df5Rv1rI2nP: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен (`result: video`).
  Утренний DNS-сбой (08:5x) к инциденту не относится. Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-25 15:25 UTC** — инцидент #20 `[Instagram] DgKfDmvqj2b: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен (`result: video`).
  Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-25 23:55 UTC** — инцидент #21 `[Instagram] DgLPT-pscyi: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен (`Link video`).
  Сбой сети 23:26–23:29 (таймауты Telegram, DNS) к инциденту не относится. Изменений кода нет. Нужен вход в Instagram в `browser`.
- **2026-11-26 14:05 UTC** — инцидент #23 `[Instagram] DgM_3GYzE0g: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен (`Link video`).
  Сразу после этого `Summary failed`: Gemini `402 RESOURCE_EXHAUSTED` — закончились предоплаченные кредиты в AI Studio.
  Код обработал штатно (в подписи «Не удалось сделать выжимку»). Изменений кода нет. Нужно: вход в Instagram в `browser`
  и пополнение баланса Gemini API.
- **2026-11-26 14:05 UTC** — инцидент #24 `ClientError: 402 RESOURCE_EXHAUSTED` (prepayment credits depleted) — тот же рилс DgM_3GYzE0g.
  Причина: закончились предоплаченные кредиты Gemini, а `gemini_exhausted` переключал на Claude только при 429/500/503, поэтому выжимка падала.
  Фикс: 402 добавлен в `gemini_exhausted` — при пустом балансе выжимку делает Claude. Коммит 2af8d27. Баланс Gemini всё равно надо пополнить.
- **2026-11-27 16:12 UTC** — инцидент #28 `[Instagram] DgPej_tgGfg: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с, рилс отправлен (`Link video`), выжимку сделал
  Claude (Gemini 402, фолбэк 2af8d27 работает). Таймауты getUpdates днём к инциденту не относятся. Изменений кода нет.
  Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-11-28 19:09 UTC** — инцидент #31 `[Instagram] DfNdt84MVgZ: Video info extraction failed: HTTP Error 400` (рилс из канала),
  через 20 с то же для DgRuAhFxnbU. Причина та же: cookies Instagram протухшие. Оба повтора без cookies успешны (`Link video`),
  выжимку сделал Claude (Gemini 402). Таймауты getUpdates к инциденту не относятся. Изменений кода нет.
  Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-11-28 19:09 UTC** — инцидент #32 `[Instagram] DgRuAhFxnbU: Video info extraction failed: HTTP Error 400` — дубль #31
  (второй рилс того же события). Повтор без cookies успешен, выжимка Claude готова в 19:10:48, update обработан. Для DfNdt84MVgZ
  сообщение выжимки было удалено до правки (`message to edit not found`) — код отработал штатно. Изменений кода нет.
- **2026-11-29 16:51 UTC** — инцидент #35 `[Instagram] Df2zSw1NUVi: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 4 с (`Link video`), выжимку делает Claude
  (Gemini 402). Таймауты getUpdates к инциденту не относятся. Изменений кода нет.
  Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-05 19:56 UTC** — инцидент #50 `[Instagram] DgkXpTRobkG: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 5 с (`Link video`), выжимку делает Claude
  (Gemini 402). Таймауты getUpdates к инциденту не относятся. Изменений кода нет.
  Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-08 08:57 UTC** — инцидент #51 `[Instagram] DgBYdtWJ-Py: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 6 с (`Link video`). Таймауты getUpdates
  к инциденту не относятся. Изменений кода нет. Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-08 09:00 UTC** — инцидент #52 `[Instagram] DgqEwJ9ocVE: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 2 с (`Link video`), выжимку делает Claude
  (Gemini 402). Изменений кода нет. Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-08 11:27 UTC** — инцидент #53 `[Instagram] DgpuIN3BlzN: Video info extraction failed: HTTP Error 400` (рилс из канала).
  Причина та же: cookies Instagram протухшие. Повтор без cookies успешен через 3 с (`Link video`), выжимку делает Claude
  (Gemini 402). Таймауты getUpdates к инциденту не относятся. Изменений кода нет. Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-10 10:27 UTC** — инцидент #54 `[Instagram] DgnfEtAOXHY: Failed to parse JSON (JSONDecodeError ... char 0)` (рилс из канала).
  Новый вид той же ошибки: с протухшими cookies Instagram вернул пустой ответ вместо 400 (yt-dlp 2026.08.19). Повтор без cookies
  успешен через 6 с (`Link video`), выжимку делает Claude (Gemini 402). Таймауты getUpdates не относятся. Изменений кода нет.
  Нужно: вход в Instagram в `browser` и пополнение баланса Gemini.
- **2026-12-21 13:30 UTC** — фото-пост DhIdVtrt73S (из канала) пришёл картинкой без музыки, выжимка упала.
  Причина: музыку к фото Instagram отдаёт только залогиненному (`/api/v1/media/<pk>/info/`); cookies протухшие (с cookies
  `Failed to parse JSON`), а анонимно трека нет нигде: ни в GraphQL `PolarisLoggedOutDesktopWWWPostRootContentQuery`, ни в HTML/embed.
  Выжимка: Gemini 402 → Claude, а логин Claude на хосте истёк (`login reached its time limit`); владелец сделал `/login`, `claude -p` снова работает.
  Фикс: при мёртвых cookies в подписи фото из Instagram пишется «🔇 Если в посте была музыка, её нет…» (`cookies.is_dead`, `note` в `show_summary`),
  в напоминании о входе упомянуты фото без музыки. Чтобы звук вернулся — войти в Instagram в `browser`.
  Дополнение (13:5x): после входа фото всё равно шло без музыки — `get_instagram_music` ходил в `i.instagram.com/api/v1`, который теперь
  отвечает `{"status":"fail"}`. Фикс: `ie._API_BASE_URL` (`www.instagram.com/api/v1`) + impersonate, как у yt-dlp.

## Полезное
- Если `docker logs` пуст после аварийного выключения — читать файл напрямую: `sudo cat $(docker inspect -f {{.LogPath}} link_bot-bot-1) | tr -d '\000'`.
- Проверить скачивание вручную: `docker exec link_bot-bot-1 yt-dlp -s <url>`.
- `all bot.py` — пустой файл, лежит в репозитории исторически.

## Демо-лимиты (2026-12-16)
- `demo.py` + `demo_allows()` в main.py: только личка, 1 сообщение со ссылками = 1 запрос; каналы (`history.CHAT_TYPES`) не лимитируются. Владелец в `ALLOWED_IDS` (stack.env compose/1). `/access` смонтирован (`ACCESS_DIR` в stack.env). Управление: AdminBot → LinkBot → «🎟 Демо-лимиты».

## Группы и супергруппы (2026-12-25)
- `link_handler` слушает `message` в private, group и supergroup + `channel_post`. До этого сообщения из групп приходили, но были «not handled» —
  в супергруппе «Life together» (-1005925577031, добавила @aleksaa13) ссылки не обрабатывались.
- Privacy mode у бота включён (`can_read_all_group_messages=False`), поэтому в группе бот должен быть админом, иначе обычные сообщения не придут.
