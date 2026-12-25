# Skyrim Launch Queue — установка для Windows x64

Утилита показывает, кто сейчас тестирует Skyrim и кто ждёт запуска.
Для Skyrim SE и VR нужна одна установка на учётную запись Windows.
Все участники должны работать под этой записью. Очередь действует для
запусков через Autotest и для явно зарезервированных сеансов. Прямой
запуск игры из Steam или MO2 сам по себе в очередь не попадает.

**Постоянная папка** — `%LOCALAPPDATA%\Skyrim Launch Queue`.

**Запуск** — `%LOCALAPPDATA%\Skyrim Launch Queue\Dashboard.cmd`.

## Установка через Проводник

1. Нажмите Win+R, вставьте `%LOCALAPPDATA%\Skyrim Launch Queue` и нажмите Enter.
   Если там уже есть Dashboard.cmd, перейдите к проверке. Если папка не найдена,
   закройте сообщение. Установщик создаст папку сам.
2. Скачайте отдельный архив `Skyrim-Launch-Queue-<версия>.zip`. Сохраните его
   в «Загрузки». В Проводнике нажмите правой кнопкой по ZIP, выберите
   «Извлечь всё» и откройте распакованную папку. В ней рядом с Install.cmd
   должны лежать install.py, manifest.json и папка app.
3. Дважды щёлкните **Install.cmd**. Используйте обычную учётную запись,
   с которой запускаете MO2. Права администратора и отдельный Python не нужны.
   Не устанавливайте этот ZIP как мод в MO2, в Data или в папку игры.
4. Дождитесь строк `Queue:` и `Dashboard:`. Вторая показывает полный путь
   к установленному Dashboard.cmd. При ошибке сохраните текст сообщения.
   После успешной проверки можно удалить распакованную папку из «Загрузок».

## Проверка и ежедневный запуск

Нажмите Win+R и вставьте `%LOCALAPPDATA%\Skyrim Launch Queue\Dashboard.cmd`.
Откроется окно с очередью. `No open launch requests.` означает, что заявок нет.
При повторном запуске `Dashboard is already open.` означает, что просмотр
уже открыт. Ctrl+C закрывает просмотр и не отменяет заявки.
Для удобства создайте ярлык на установленный Dashboard.cmd.

## Установка агентом в PowerShell

Используйте обычный терминал текущего пользователя Windows. Перейдите
в распакованную папку с Install.cmd. Выполните блок целиком без изменения путей.

```powershell
$ErrorActionPreference = 'Stop'
$dashboard = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\Dashboard.cmd'
if (-not (Test-Path -LiteralPath $dashboard -PathType Leaf)) {
    & .\Install.cmd --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Installation failed' }
}
$board = & $dashboard list --json | ConvertFrom-Json
$expected = Join-Path $env:USERPROFILE '.skyrim-autotest\launch-board.sqlite3'
if ($LASTEXITCODE -ne 0 -or $board.database -ne $expected) { throw 'Check Windows account and queue path' }
$dashboard
$board
```

Если установлены игровые исполнители, в папке каждого Autotest.cmd выполните
`.\Autotest.cmd dashboard list --json`. Поле `database` у всех клиентов должно
совпадать с `$board.database`. При открытом просмотре проверьте `viewerOpen: true`.
При расхождении остановитесь и проверьте учётную запись. Не указывайте отдельную
базу для игры, профиля или агента. Для проверки не нужно запускать игру или MO2.

## Короткие команды для агента · версия 0.5.0

При запуске через Autotest используйте только `run --requester NAME`. Исполнитель
сам получает и освобождает слот. Проверьте `restored` и `launchNoticeClosed`.
Не резервируйте очередь дважды.

Для внешнего теста откройте PowerShell под общей учётной записью Windows
с доступом к системному списку процессов. Запускать просмотрщик не требуется.
Каждая команда ниже завершается сразу после ответа. Для SE и VR используйте
одну и ту же утилиту без `--db`.

### 1. Зарегистрировать один тест

Замените Player и smoke именем агента и названием сборки. Для VR укажите vr.
Сохраните путь к файлу ключа в записи своего задания до отправки заявки.
При возобновлении используйте этот файл, не создавайте второй ключ.

```powershell
$q = Join-Path $env:LOCALAPPDATA 'Skyrim Launch Queue\Dashboard.cmd'
& $q --version
$keyFile = Join-Path $env:LOCALAPPDATA "Skyrim-ticket-$([guid]::NewGuid()).txt"
[guid]::NewGuid().ToString('N') | Set-Content -LiteralPath $keyFile -Encoding ascii
$keyFile
$key = Get-Content -LiteralPath $keyFile
& $q request --token $key --edition se --requester Player --build smoke
```

В новой оболочке восстановите `$q` и прочитайте `$key` из сохранённого файла.
Ключ нужен до закрытия заявки. Не публикуйте его. При потере ответа на request
повторите команду с тем же ключом и параметрами. Дубликата не будет.

### 2. Дождаться права запуска

```powershell
& $q list --json
& $q status --token $key
$grant = & $q acquire --token $key | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $grant.canLaunch -ne $true) { throw 'Do not launch' }
```

Только успешный `acquire` с `canLaunch: true` разрешает начать один тест.
Позиция 0 и `ready` означают лишь первое место. При `queued` или непустом
`busy` подождите 10 секунд и повторите проверку с тем же ключом.
Ошибку, отсутствие JSON и неизвестный статус трактуйте как запрет запуска.
Если передумали до получения слота, выполните `& $q cancel --token $key`.

### 3. Освободить стенд

Закройте запущенные вами процессы и восстановите профиль и файлы. Только затем:

```powershell
$result = & $q release --token $key --restored | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $result.status -ne 'closed') { throw 'Slot not released' }
Remove-Item -LiteralPath $keyFile
```

При занятости стенда проверьте `busy` и повторите release после очистки.
Не закрывайте чужие процессы. После сбоя сначала вызовите status. При `acquired`
заявка остаётся за вами даже после выхода всех процессов. Повторный acquire
не выдаёт разрешение второй раз. Проверьте, что произошло, восстановите стенд
и подтвердите release. При потере ключа остановитесь и обратитесь к оператору.
Автоматического снятия брони по таймеру нет. Старые клиенты могут показывать
такую бронь как recovery. Не сбрасывайте её через close или удаление базы.

Ручной режим `hold` по-прежнему доступен в интерактивном терминале.
Используйте его отдельно от коротких команд и Autotest run.


## Обновление и удаление

Дождитесь пустой очереди и закройте просмотр. Откройте `%LOCALAPPDATA%`
через Win+R. Для обновления переименуйте папку `Skyrim Launch Queue` в
`Skyrim Launch Queue.backup` и повторите установку. Если новая версия не работает,
уберите её папку и верните резервной исходное имя. При сообщении `No overwrite`
проверьте содержимое папки и сохраните свои файлы перед обновлением.

Если раньше использовали `Skyrim Dashboard`, переведите ярлыки и команды агентов
на новый путь. После проверки можно убрать старую копию. Для удаления утилиты
удалите только её папку и ярлыки. База и история в `%USERPROFILE%\.skyrim-autotest`
используются также игровыми исполнителями. Не удаляйте и не перемещайте их.
