# Skyrim Dashboard · единая очередь SE и VR

1. Найдите имеющуюся общую установку. Для первой установки сравните Get-FileHash
   архива Skyrim-Dashboard с SHA256SUMS.txt, распакуйте ZIP во временную папку.
   Встроенный Python входит в комплект. Игровые исполнители устанавливаются отдельно.
2. Под общей учётной записью Windows запустите Install.cmd вне MO2 и игр.
   По умолчанию используется %LOCALAPPDATA%\Skyrim Dashboard. Для общего стенда
   укажите постоянный путь, например
   `.\Install.cmd "D:\Skyrim Modding\Tools\Skyrim Dashboard"`.
   Установщик проверит файлы и доступ к очереди. Повторная установка той же версии
   безопасна. Для обновления дождитесь пустой очереди, закройте просмотр,
   переименуйте старую папку и установите новую по прежнему пути. Для отката
   верните прежнюю папку. Базу и файлы блокировок не трогайте.
3. Запустите Dashboard.cmd watch в общей папке. Второй просмотр покажет снимок
   и выйдет. Сравните database в Dashboard.cmd list --json и Autotest.cmd dashboard
   list --json каждой редакции. При открытом просмотре везде должно быть
   viewerOpen: true. При расхождении проверьте учётную запись и параметры команд
   до запуска игры. После проверки временную распаковку можно удалить.

## Общая очередь для чатов и операторов

Все участники
работают под одной учётной записью Windows и используют стандартную базу
`%USERPROFILE%\.skyrim-autotest\launch-board.sqlite3`. Флаг `--db` для общей
очереди не нужен. Открывать просмотрщик для работы очереди необязательно.

```powershell
.\Dashboard.cmd list
.\Dashboard.cmd list --json
.\Dashboard.cmd watch
```

Двойной щелчок по Dashboard.cmd тоже открывает просмотр. Выход из просмотра
не освобождает стенд. Разрешение владельца на испытание требуется независимо
от состояния очереди. Используйте один из двух способов ниже.

### 1. Испытание через Autotest

Укажите абсолютные пути к своей конфигурации и сценарию, тестовый профиль
и имя чата. Запускайте из каталога Autotest нужной редакции (см. его START-HERE.md).

```powershell
.\Autotest.cmd --config $config config-check --scenario $scenario
.\Autotest.cmd --config $config run --profile $profile --scenario $scenario --requester 'CLAW' --launch-attempts 1 --json
```

Команда run сама ставит заявку в FIFO на срок ожидания до 30 минут,
берёт системную блокировку и удерживает очередь до восстановления. Отдельная
заявка через post или hold приведёт к ожиданию собственной очереди.
Проверьте `result`, `restored` и `launchNoticeClosed` в итоговом JSON.
Успех теста и освобождение стенда проверяются по отдельности. При ошибке
не повторяйте действия с неизвестным результатом.

### 2. Свой тест MO2, Bridge или игры вне Autotest

В интерактивном терминале запустите следующую команду, подставив имя
проекта, затрагиваемую редакцию и идентификатор сборки. В Codex для
испытаний на реальном стенде и для hold используйте терминал хоста
(`require_escalated`). Изоляция может скрыть чужие процессы. Для hold
задайте `tty=true` и сохраните идентификатор сеанса для `write_stdin`.

```powershell
.\Dashboard.cmd hold --requester 'MO2 API Bridge' --edition se --build 'bridge-smoke'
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
Для Autotest проверьте журнал и выполните `Autotest.cmd --config $config recover`
с исходной конфигурацией при наличии разрешения на восстановление. Внешний
тест восстанавливает свой стенд самостоятельно. После проверки закройте
только свою запись командой `Dashboard.cmd close --id $id --requester $name --restored`.
Пустой список означает отсутствие заявок, а состояние реальных процессов
дополнительно проверяется перед работой. Локальная база не заменяет системную
блокировку и проверку принадлежности процессов.

## Installed editions and portable operator commands

Open `Dashboard.cmd` for the separate Windows queue viewer. Each installed
`Autotest.cmd run` posts a ticket automatically. Use `--requester NAME` to label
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
