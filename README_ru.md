<p align="center">
  <a href="README.md">中文</a> · <a href="README_en.md">English</a> · <strong>Русский</strong>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/public/images/cover-ru-dark.webp">
  <img src="docs/public/images/cover-ru.webp" width="100%" alt="LivingMemory · Долговременная память для AstrBot">
</picture>

<p align="center">
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/"><strong>Документация · EN</strong></a> ·
  <a href="https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/webui"><strong>Панель управления</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases"><strong>Скачать</strong></a> ·
  <a href="https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/issues"><strong>Обратная связь</strong></a>
</p>

LivingMemory помогает AstrBot запоминать ваши предпочтения, планы и ход работы над проектами. Когда вы вернётесь к знакомой теме, бот сможет продолжить разговор.

> **Вы** В субботу в десять утра встречаемся в книжном магазине «Звезда».<br>
> **Через несколько дней** Во сколько мы встречаемся на выходных?<br>
> **Пример ответа** В субботу в 10 утра, в книжном магазине «Звезда».

## Первая настройка

1. Найдите `astrbot_plugin_livingmemory` в каталоге плагинов AstrBot и установите его. Для ручной установки скачайте [стабильную версию 2.17.0](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory/releases/tag/2.17.0).
2. Добавьте и проверьте в AstrBot **провайдера эмбеддингов**. Подойдёт, например, `BAAI/bge-m3` (1024 измерения). [Инструкция на английском](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/guide/embedding-model)
3. В настройках LivingMemory выберите модель эмбеддингов в поле `provider_settings.embedding_provider_id` (AstrBot 4.30.4 и новее). В предыдущих версиях введите **ID провайдера**. Оставьте поле модели для сводок пустым, чтобы использовать основную модель чата. Сохраните настройки и перезагрузите плагин.

## Проверка памяти

Войдите как администратор AstrBot. Обменяйтесь с ботом несколькими сообщениями в одном чате и упомяните встречу в книжном магазине. Отправляйте команды по одной. Дождитесь создания сводки перед поиском.

| Команда | Что проверить |
| --- | --- |
| `/lmem status` | Работает ли плагин |
| `/lmem summarize` | Сохраняется ли сводка новых сообщений |
| `/lmem search Звезда` | Есть ли в результатах место и время встречи |

Сводки создаются автоматически через заданное число реплик. В разделе «Тест поиска» попробуйте спросить «Во сколько мы встречаемся на выходных?».

## Управление памятью

Откройте **Плагины → LivingMemory → Представления → dashboard**. В старых версиях AstrBot раздел называется `Pages`.

![LivingMemory с выбранным режимом «Баланс»](docs/public/images/pink-settings-ru.png)

На снимке показана новая тема по умолчанию в версии для разработки. Если вы уже выбрали тему, она сохранится. В стабильной версии 2.17.0 оформление отличается.

| Задача | Где настроить |
| --- | --- |
| Реже создавать сводки | В частых настройках выберите режим «Экономно». |
| Разделить память разных чатов | В настройках доступа включите изоляцию по сеансам. |
| Исправить ошибку | Найдите запись в разделе «Память» и отредактируйте её. |
| Изучить связи между людьми и событиями | Переключайте режимы 2D/3D в графе знаний. |
| Разрешить другому плагину читать память | [Выдайте разрешение](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/plugin-service) в разделе диагностики. |

## Частые вопросы

**Зачем нужны эмбеддинги, если чат уже работает?** Модель чата составляет сводки, а модель эмбеддингов ищет записи по смыслу. В настройках плагина укажите ID провайдера AstrBot. Название модели `BAAI/bge-m3` задаётся отдельно у провайдера.

**Почему поиск не находит недавний разговор?** Проверьте, готова ли сводка, совпадают ли сеанс и персона. Если запись есть, но бот её не использует, посмотрите результаты поиска в разделе диагностики.

**Планируете обновление?** Сохраните резервную копию данных и настроек плагина и следуйте [инструкции](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/releases).

[Быстрый старт](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/guide/getting-started) · [Команды](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/commands) · [Настройки](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/configuration) · [История изменений](CHANGELOG.md)

При обновлении с v1.4.0–v1.4.2 сначала прочитайте [инструкцию по миграции · EN](https://lxfight-s-astrbot-plugins.github.io/astrbot_plugin_livingmemory/en/configuration#backup-migration-and-cleanup).

---

Сообщество: группа QQ 2: `1129994749` (новая) · [Группа QQ 1: 953245617](https://qm.qq.com/cgi-bin/qm/qr?k=WdyqoP-AOEXqGAN08lOFfVSguF2EmBeO&jump_from=webapi&authKey=tPyfv90TVYSGVhbAhsAZCcSBotJuTTLf03wnn7/lQZPUkWfoQ/J8e9nkAipkOzwh) (заполнена) · Пароль: `lxfight`<br>
Лицензия: [AGPL-3.0](LICENSE)
