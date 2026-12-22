# Политика конфиденциальности NETSOR

Редакция от 22 декабря 2026 года · [English](#english)

NETSOR создаёт архив сообщений Telegram Business на сервере владельца. Эта политика описывает стандартную установку. У каждого экземпляра свои настройки, пользователи и резервные копии. Проект экспериментальный. Используйте только вымышленные тестовые данные с согласия участников.

**Чтобы прекратить сбор**, откройте личный чат именно с тем ботом, который подключён к переписке. Выберите **/privacy → Остановить сбор** или отправьте **/stop**. Дождитесь подтверждения. **Чтобы удалить свои сообщения**, отдельно выберите **/privacy → Удалить мои сообщения** и подтвердите действие.

## 1. Кто управляет архивом

**За обработку данных отвечает администратор конкретного экземпляра NETSOR.** Он определяет, для чего ведётся архив, и отвечает за уведомление собеседников, получение согласия и обработку обращений. Бот не требует отдельного подтверждения от каждого собеседника.

Владелец подключённого аккаунта выбирает доступные боту чаты, сервер, режим записи, получателей и сроки хранения. Перед включением архива он подтверждает, что уведомил участников и получил их согласие. Это касается и будущих собеседников. По умолчанию новые доступные личные чаты могут подключаться автоматически. Бот сам не рассылает уведомления. Владелец может включить ручное подключение новых чатов.

## 2. Что получает бот и зачем

| Данные | Для чего нужны |
| --- | --- |
| Текст, подписи, форматирование, версии, доступные вложения, имена и типы файлов | Восстановление записей, просмотр правок, экспорт |
| Имена, идентификаторы Telegram пользователя, чата, сообщения и альбома, время, тип события | Связь сообщений с источником и автором, поиск версий и обработка удалений |
| Выбранный язык, права, статус подключения, отказ от сбора, проверочное значение PIN, попытки входа | Интерфейс, управление доступом, соблюдение отказа |
| Избранное, личные метки, необязательный индекс текста и имён файлов | Поиск и организация записей |
| Обновления Telegram, команды и нажатия кнопок, состояние задач, журнал действий | Повторная обработка после сбоев, доставка и контроль доступа |

Бот получает события, которые передаёт Telegram. Прошлая история чатов не импортируется. Бот пропускает контент с распознанными признаками защиты или исчезновения. Он видит не все настройки таймеров. Уведомление об удалении не устанавливает, кто удалил сообщение.

## 3. Когда сообщение остаётся в архиве

- В обычном режиме входящие хранятся в зашифрованном буфере до 24 часов с получения или последней правки. Исходящие по умолчанию не архивируются.
- При включённой обработке правок могут сохраняться предыдущая и новая версии. При удалении может сохраниться последняя доступная версия. Удаление в Telegram само по себе не стирает архив.
- В режиме **«Полные диалоги»** сохраняются обе стороны переписки и правки. Владелец может выгрузить диалог с вложениями. Отключение режима прекращает новые полные записи, уже сохранённые остаются до удаления или истечения срока.

## 4. Где находятся данные и кто имеет доступ

**Доступ разработчика.** Стандартная установка не передаёт разработчику архив, ключи или телеметрию об использовании бота. У разработчика нет встроенного доступа к чужим установкам. Проект не собирает переписку для аналитики, рекламы или обучения ИИ.

Содержимое архива хранится на сервере в зашифрованном виде. При получении и восстановлении сообщений бот обрабатывает их в открытом виде. В базе остаются доступные для чтения служебные поля, включая ID, время, права и состояние обработки. Оператор сервера и процессы с доступом к ключам входят в круг доверенных лиц. Экспериментальная схема архива не прошла подтверждённый независимый аудит. См. [модель безопасности](SECURITY.md).

Владелец и пользователи, которым он предоставил доступ к конкретному чату, могут читать его архив. Участники архивной группы видят зашифрованные файлы PGN, их размеры, время, ID записи и возможную шахматную диаграмму. Восстановленные сообщения и выгрузки передаются через Telegram в открытом для получателя виде. Действует также [политика Telegram](https://telegram.org/privacy).

Сервер, место хранения копий и внешнее хранилище, если оно подключено, выбирает владелец. Ссылка на этот документ открывает GitHub. Для отказа и удаления открывать сайт не требуется.

## 5. Сроки и резервные копии

- Срок архива по умолчанию составляет 30 дней. Владелец может изменить его для всей установки или отдельного чата. Журнал действий очищается по общему сроку. Очистка выполняется периодически.
- Обновления Telegram проходят через зашифрованную очередь. Записи, вышедшие из ожидания, подлежат очистке через 48 часов с момента создания. Необработанные события могут оставаться дольше.
- Запрос для перехода по страницам поиска хранится в памяти до двух минут. Само сообщение с запросом проходит через Telegram и очередь.
- У настроек, прав и записи об отказе отдельный жизненный цикл. Для соблюдения отказа сохраняются ID чата и время отказа.
- Стандартное расписание новых установок предусматривает семь сменяемых ежедневных снимков. У дополнительных копий свои сроки. Восстановление старого снимка может вернуть ранее удалённые данные и старые настройки согласия.

## 6. Отказ, удаление и обращения

Отказ вступает в силу после обработки запроса. При задержке очереди используйте **/stop** в личном чате с ботом. Эта команда имеет приоритет и доступна без PIN. Отказ не удаляет прежние записи.

Удаление своих сообщений охватывает записи вашего авторства в активном архиве, полных диалогах и буфере, а также ваши метки и избранное. Для удаления одной своей записи откройте её в **/archive**. Удаление не прекращает будущий сбор. Оно не стирает чужие сообщения с цитатами, служебный журнал, очередь, резервные копии или уже выданные файлы. Удаление публикаций в архивной группе может задержаться или оказаться недоступным.

По всем вопросам конфиденциальности и безопасности пишите на [rudolfzinovev@protonmail.com](mailto:rudolfzinovev@protonmail.com). Разработчик получит только те сведения, которые вы сами предоставите в обращении, и данные отправителя письма. Укажите имя бота и примерную дату. Не присылайте переписку, PIN, токены или ключи.

Запросы о доступе, исправлении или удалении данных на конкретном сервере выполняет администратор этой установки. Связаться с ним можно через владельца подключённого аккаунта Telegram Business. Разработчик не может открыть или изменить чужой архив по запросу на почту.

Актуальная редакция опубликована в основной ветке проекта. Перед изменением режима сбора владельцу следует сообщить участникам о новых условиях.

## English

**NETSOR privacy policy · 22 December 2026**

NETSOR is an experimental, self-hosted Telegram Business archive. Use synthetic test data with participants’ consent. This document describes the standard software. Settings and backups vary by installation.

**Stop collection** in a private chat with the connected bot using **/privacy → Stop collection** or **/stop**. Wait for confirmation. **Erase your messages** separately using **/privacy → Erase my messages** and confirm.

### 1. Responsibility

**The administrator of each NETSOR installation is responsible for data processing.** This includes deciding why to archive messages, notifying participants, obtaining consent and handling requests. The bot does not require each participant to confirm consent in the bot.

The connected account owner selects chats, storage, recording modes, readers and retention. On activation the owner confirms notice and consent for current and future contacts. New eligible private chats can be included automatically unless manual approval is enabled. The bot does not send notices or independently verify each participant’s consent.

### 2. Data and purposes

- Recovery, revision history and export use message text, formatting, captions, versions, available attachments, filenames and file types.
- Names, Telegram user, chat, message and album IDs, times and events identify authors, sources and revisions. A deletion event does not identify who deleted the message.
- Language, permissions, connection status, withdrawals, PIN verifiers and login attempts support preferences and access control.
- Favorites, private tags and optional text and filename indexes support search.
- Telegram updates, commands, button interactions, job states and audit records support delivery, recovery and access checks.

Only received events are available. Earlier chat history is not imported. Recognized protected and disappearing content is skipped. Some timer settings are invisible to the bot.

### 3. Recording

Incoming messages are buffered encrypted for up to 24 hours after receipt or the latest edit by default. Outgoing messages are excluded by default. Depending on settings, edits may preserve previous and new versions and deletions may preserve the latest available version. Deleting a Telegram message does not erase the archive. **Full dialogs** retains both sides and edits for owner export with attachments. Turning it off leaves existing records until erasure or expiry.

### 4. Storage and access

**Developer access.** The standard installation sends no archive, keys or usage telemetry to the developer. The developer has no built-in access to other installations. The project does not collect conversations for analytics, advertising or AI training.

Archive content is encrypted on the server. The bot processes plaintext when receiving and restoring messages. Metadata including IDs, times, permissions and processing state can be readable in the database. The server operator and processes with key access are trusted. The experimental archive format has no confirmed independent audit. See the [security model](SECURITY.md).

The owner and authorized readers can decrypt records for the relevant chat. Archive group members see encrypted PGN files, sizes, times, record IDs and optional chess diagrams. Restorations and exports pass through Telegram in readable form. See [Telegram’s policy](https://telegram.org/privacy). The owner chooses hosting and any remote backup provider. Opening this document visits GitHub. The in-bot controls work without visiting GitHub.

### 5. Retention

Archive retention defaults to 30 days with global and per-chat overrides. Audit events follow global retention. Cleanup is periodic. Encrypted queue entries become eligible for cleanup 48 hours after creation once no longer pending. Pending events may remain longer. Search pagination holds a query in memory for up to two minutes. The original request also passes through Telegram and the queue.

Preferences, grants and withdrawals have separate lifetimes. The chat ID and withdrawal time are retained to honor opt-outs. Fresh installations schedule seven rotating daily snapshots. Additional copies have independent lifetimes. Restoring an older snapshot can bring back erased records and earlier consent settings.

### 6. Controls and contact

Withdrawal applies once processed. Private **/stop** has priority during backlogs and works without a PIN. Withdrawal leaves earlier records intact. Erasure removes messages you authored from the active archive, dialogs and buffer along with your tags and favorites. Select an individual record in **/archive** to erase just that entry. Erasure alone allows future collection. Other people’s quotes, audit records, queued events, backups and delivered files can remain. Telegram group cleanup may be delayed or unavailable.

For all privacy and security questions, email [rudolfzinovev@protonmail.com](mailto:rudolfzinovev@protonmail.com). The developer receives the details you provide and email sender information. Identify the bot and approximate date. Do not send conversations, PINs, tokens or keys.

The installation administrator handles requests to access, correct or erase data on that server. Reach them through the connected Telegram Business account owner. The developer cannot open or change another installation’s archive in response to an email.

The main branch carries the current policy. Owners should notify participants before changing collection practices.
