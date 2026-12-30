# Skyrim Launch Queue · Dashboard

[Установка для пользователей и агентов](launch-queue-install.md)

## Общая очередь для чатов и операторов

Dashboard устанавливается отдельно. Автотест определяет наличие Dashboard по файлам
без обращения к очереди. Заявка появляется только при запуске. Если Dashboard
не установлен, игра стартует напрямую после обычных проверок. При занятой
очереди уже поданная заявка ждёт своей очереди.

На общем стенде все участники работают под одной учётной записью Windows и используют стандартную базу
`%USERPROFILE%\.skyrim-autotest\launch-board.sqlite3`. Флаг `--db` для общей
очереди не нужен. Открывать просмотрщик для работы очереди необязательно.

```powershell
python -I -B -X utf8 .\run.py list
python -I -B -X utf8 .\run.py list --json
python -I -B -X utf8 .\run.py watch
```

Выход из просмотра
не освобождает стенд. Разрешение владельца на испытание требуется независимо
от состояния очереди. Используйте один из двух способов ниже.

### 1. Испытание через Autotest

Укажите абсолютные пути к своей конфигурации и сценарию, тестовый профиль
и имя чата. Запускайте из каталога Autotest нужной редакции (см. его START-HERE.md).

```powershell
python -I -B -X utf8 .\run.py --config $config config-check --scenario $scenario
python -I -B -X utf8 .\run.py --config $config run --profile $profile --scenario $scenario --requester 'CLAW' --launch-attempts 1 --json
```

При установленном Dashboard команда run сама ставит заявку в FIFO на срок ожидания до 30 минут,
берёт системную блокировку и удерживает очередь до восстановления. Отдельная
заявка через post или hold приведёт к ожиданию собственной очереди.
Проверьте `result`, `restored` и `launchNoticeClosed` в итоговом JSON.
Успех теста и освобождение стенда проверяются по отдельности. При ошибке
не повторяйте действия с неизвестным результатом.

### 2. Свой тест MO2, Bridge или игры вне Autotest

Для агентов используйте [короткие команды](launch-queue-install.md).
Только acquire с canLaunch: true разрешает запуск. Статус acquired сохраняется
до release --restored. Не запускайте hold или Autotest run в этой брони.

#### Два запуска подряд

В Launch Queue 0.6.0 передайте при `request` каталог `--mo2`, точный `--profile` и для VR режим `--vr-mode hardware` или `virtual`. Обе заявки должны попасть в очередь до освобождения первой. Команда `list --json` показывает план `target` и фактические процессы `running`. В `status` поля `handoff.mo2` и `handoff.steamVR` относятся только к следующему участнику.

После выхода игры и проверки восстановления оставьте совместимые приложения открытыми и вызовите `release --restored`. Следующий участник вызывает `acquire`. При `canLaunch=true` он использует уже работающие приложения из `reuse`. Если профиль отличается, очередь переключает его через Bridge. Отдельный `--owner-steamvr` при первом `acquire` предназначен для уже запущенного физического шлема с разрешения владельца. При отправленной команде закрытия MO2 передача запрещена, используйте `--closing-mo2` при освобождении.

Для автоматических запусков цель определяется из конфигурации. Повторное использование менеджера доступно для `reuse_test_profile`. Временный драйвер и режим с подготовкой Root Builder до загрузки MO2 требуют возврата исходных файлов при закрытых процессах. Заявки без указания экземпляра работают как раньше.

#### Альтернатива для ручного теста с открытым терминалом

В интерактивном терминале запустите следующую команду, подставив имя
проекта, затрагиваемую редакцию и идентификатор сборки. В Codex для
испытаний на реальном стенде и для hold используйте терминал хоста
(`require_escalated`). Изоляция может скрыть чужие процессы. Для hold
задайте `tty=true` и сохраните идентификатор сеанса для `write_stdin`.

```powershell
python -I -B -X utf8 .\run.py hold --requester 'MO2 API Bridge' --edition se --build 'bridge-smoke'
```

Дождитесь JSON со статусом **held** в поле `request.status` и оставьте
этот терминал открытым. Только тогда начинайте подготовку общего стенда
и разрешённое испытание в другом терминале. Не запускайте Autotest внутри hold.
Завершите свои процессы, восстановите профиль и файлы, проверьте результат.
Только после этого введите `restored` и Enter в первый терминал. Проверьте
ответ `closed`. Если остались процессы, приложение сохранит блокировку.
Не закрывайте чужие окна. Прямые вызовы программ без очереди требуют
соблюдения этого соглашения всеми участниками.

| Статус | Что делать |
| --- | --- |
| queued | Ждать своей очереди. Не занимать общий стенд. |
| ready | Заявка первая. Дождаться получения блокировки программой. |
| running | Autotest владеет стендом и сам отвечает за восстановление. |
| held | Внешний тест получил блокировку. Работает только владелец этой заявки. |
| recovery | Восстановить прерванный сеанс. Новые запуски ждут. |

Если оборвалась связь с держателем, найдите свою запись в `list --json`.
Для Autotest проверьте журнал и выполните `python -I -B -X utf8 .\run.py --config $config recover`
с исходной конфигурацией при наличии разрешения на восстановление. Внешний
тест восстанавливает свой стенд самостоятельно. После проверки закройте
только свою запись командой `python -I -B -X utf8 run.py close --id $id --requester $name --restored`.
Пустой список означает отсутствие заявок, а состояние реальных процессов
дополнительно проверяется перед работой. Локальная база не заменяет системную
блокировку и проверку принадлежности процессов.

## Installed editions and portable operator commands

From the optional Dashboard folder, use `python -I -B -X utf8 run.py watch` for the viewer.
With Dashboard installed, each managed run posts a ticket automatically. Use `--requester NAME` to label
it. Requests wait in arrival order across SE and VR for up to 30 minutes. Only
one run can own Skyrim at once. A ticket advances after restoration. An
interrupted run can keep the slot until recovery. Closing the viewer leaves
the queue and the running game alone. The legacy `queue next` command keeps
its order pending if another installed run is ahead.

## Developer and standalone commands

Use a single local database path for everyone sharing a test stand. The default
is `~/.skyrim-autotest/launch-board.sqlite3`. Keep an independent board for
each stand that can run a game independently.

```powershell
$board = 'D:/Autotest/launch-board.sqlite3'
python run.py dashboard --db $board post --id se-001 --requester 'CLAW' --build 'CLAW 0.13.0' --edition se
python run.py dashboard --db $board post --id vr-001 --requester 'Autotest' --build 'VR candidate' --edition vr
python run.py dashboard --db $board list
python run.py dashboard --db $board list --json
```

The board shows the requester, build, game edition and place in the queue.
`ready` at position 0 is the scheduling turn. `running` and `held` mark the
active executor or external operator. `recovery` keeps a lost or unrestored
session first until its owner has recovered it. `queued` means wait for the
older requests. SE and VR share the same queue. The Dashboard command exits
after reading or updating SQLite. A caller starts the executor separately.
Check the JSON state even when the Dashboard command returns exit code 0.
On a standalone shared stand, pass the same notice to the executor so it can
check the request and game edition before native preparation and again while
it holds the exclusive session lock.

```powershell
python run.py --config C:/Autotest/se/config.json run --json --profile 'TEST SE' --scenario C:/Autotest/se/test.json --board-db $board --board-id se-001 --board-requester 'CLAW'
```

If the notice is still queued, the command returns exit code 2 and a JSON
refusal with `admission.failure.code` set to `launch_queued` and the current
position. Wait for the notice to reach position 0 before trying again. Use the
same board path for every participating caller on that PC.

The standalone run command makes up to three attempts including the first.
Use `--launch-attempts 1` to disable retries or choose a limit from 1 to 5.
Only startup or readiness failures before subject checks qualify for another
attempt, and only after complete cleanup and restoration. Each attempt starts
from the original scenario and creates its own run directory. A failed assertion,
manual interruption or incomplete cleanup ends the series immediately.

An exit during startup belongs to that attempt. It cannot create a subject
verdict. A forced stop of virtual Skyrim VR permits another boot within the
requested limit only after the pre-connection deadline. Every candidate must
have been absent at lookup or older than the launch. The executor requires
the certified child to have been running before cleanup, a verified end
with its own forced-stop code 125, no matching Windows fault, complete
collection, a healthy heartbeat, unchanged original saves and verified
restoration including removal of rollback copies. No controller, log marker
or sampled wait grants permission to retry. A crash, an unknown exit or
evidence of an API connection rules out this path. The previous failed
attempt and its termination remain in `launchAttempts` even if the next
process later passes. Use `--launch-attempts 1` when measuring first-start
reliability.

### Waiting for DevBench

When the Bridge has certified the exact Skyrim process but the 150-second
admission window expires, read each entry's `devbenchStartupFailure` in
`launchAttempts`. The compact summary survives a later successful attempt.
The local result also has up to eight final path errors. Counts cover the
entire attempt. Each poll can read multiple candidate paths. Hard links can
share a single health request.

| Boundary | Interpretation and next check |
| --- | --- |
| `only-prelaunch-files` | All initial candidate reads predate this launch. No request was sent. Inspect SKSE startup and the winning DevBench plugin. |
| `no-coherent-runtime` | No candidate passed file checks. Check missing, changing, malformed or future-dated files. |
| `no-health-request` | A file passed but no request could be made. Check the live owner and remaining time. |
| `no-bound-health` | A request went out. Check the listener, edition, PID, port and file generation. |
| `no-advancing-pair` | At least one sample matched. Inspect stationary pairs, counter regression and generation changes. |

DevBench 1.43.0 logs its plugin load before it starts its server in SKSE
PostLoad. An unmatched plugin check in the collected SKSE log narrows the
interval to loading or querying that plugin, running its load callback or
logging the result. It cannot assign fault. Log markers come only from
bounded, verified copies in the current time window. Logs do not prove PID
ownership and omitted markers can mean unavailable evidence.

During a prolonged wait Windows can report the oldest visible thread's CPU
time and wait chain around 25 and 75 seconds. These are optional background
observations with the retained game and thread identities. A missing cycle
does not exclude a deadlock. Never force a process, reuse a stale port, label
a retry clean or skip startup checks on this evidence. Keep the compact findings
and clear run artifacts only after verified restoration and queue closure.

For an intermittent virtual VR stall, the optional
[`vr_startup_stacks` observation](vr-startup.md#optional-startup-call-sites)
can add the sampled thread's call sites to these two observations.

A caller that acquired its turn closes its own notice on completion, even
when no game started. The final JSON includes `launchAttempts` and
`launchNoticeClosed`. A waiting request stays queued. Closing a notice does
not bypass native process and recovery checks. For cancellation before launch,
close the notice explicitly:

```powershell
python run.py dashboard --db $board close --id se-001 --requester 'CLAW'
```

The next request advances. A replay with the original ID and identical fields
returns its current state, including `closed`. Use a new ID for a new attempt.
The same commands are available through the installed `skyrim-autotest` CLI.

Use the separate reset script only on a direct instruction from the owner.
Run it from the portable directory or from the environment with the wheel
installed.

```powershell
python -m skyrim_autotest.dashboard_reset --db $board --confirm
```

Reset closes all open notices in one transaction and prints their IDs. It
keeps notice history and refuses to run while a Skyrim Autotest run or recovery
holds the Windows session mutex. Use the executor's `recover` command to
restore an interrupted run before closing its notice.
