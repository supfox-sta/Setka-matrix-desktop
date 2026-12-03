# Changelog

## 0.1.10

- matrix-nio: свой sync-loop вместо `sync_forever` — авто-refresh MAS token, backoff при ошибках
- Исправлен tight loop `next_batch is a required property` (блокировал getUpdates и бота)

## 0.1.9

- SDK готов к распространению: `py.typed`, `MANIFEST.in`, `docs/API.md`, тесты
- State по умолчанию: `~/.setka-bot` (вместо `/var/lib/setka-bot`)
- E2EE: стабильный `device_id`, `restore_login`, retry Megolm после `RoomKeyEvent`
- Экспорт `extract_command_source`, `__version__`
- Документация: pip install, env vars, пример группового бота

## 0.1.8

- `request_room_key` + буфер Megolm, пропуск старой истории при рестарте
- Персистентный `matrix_device_id` для MAS login

## 0.1.7

- `parse_bot_command`, `prepare_incoming_text`, mention/pill normalization
- getUpdates + dedup + offset persistence
