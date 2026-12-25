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

## Как занять очередь

- В установленном Autotest команда `run --requester NAME` сама получает очередь.
  Дождитесь окончания и проверьте `restored` и `launchNoticeClosed`.
- Для ручного испытания откройте PowerShell в папке установленной утилиты.
  Выполните `.\Dashboard.cmd hold --edition se --requester Player --build smoke`
  (для VR замените `se` на `vr`). Дождитесь `held`. Оставьте терминал открытым.
  После завершения игры, закрытия своего MO2 и восстановления настроек введите
  `restored` и нажмите Enter. Проверьте ответ `closed`.
- Не запускайте Autotest run внутри hold. Не закрывайте чужие заявки.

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
