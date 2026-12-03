# Ручной деплой (без папки synapse на сервере)

Скопируйте файлы с ПК в `/opt/setka-botcreator/` (или любую временную папку), затем разложите по местам.

## Куда что класть

| Файл с ПК | Путь на сервере |
|-----------|-----------------|
| `synapse/handlers/setka_bots.py` | `$(SYNAPSE_ROOT)/handlers/setka_bots.py` |
| `synapse/rest/client/setka_bots.py` | `$(SYNAPSE_ROOT)/rest/client/setka_bots.py` |
| `botcreator.py` | `/opt/setka-botcreator/botcreator.py` |
| `sdk/` (вся папка) | `/opt/setka-botcreator/sdk/` |
| `requirements.txt` | `/opt/setka-botcreator/requirements.txt` |

Найти `SYNAPSE_ROOT`:

```bash
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"
echo "$SYNAPSE_ROOT"
# часто: /opt/venvs/matrix-synapse/lib/python3.11/site-packages/synapse
```

## 1. Synapse (два файла)

Предположим, вы положили обновления в `/opt/setka-botcreator/`:

```bash
SYNAPSE_ROOT="$(python3 -c 'import synapse, pathlib; print(pathlib.Path(synapse.__file__).parent)')"

# если файлы лежат рядом с botcreator.py — создайте подпапки один раз:
# mkdir -p /opt/setka-botcreator/synapse/handlers /opt/setka-botcreator/synapse/rest/client
# и скопируйте туда setka_bots.py с ПК

sudo cp /opt/setka-botcreator/synapse/handlers/setka_bots.py "$SYNAPSE_ROOT/handlers/"
sudo cp /opt/setka-botcreator/synapse/rest/client/setka_bots.py "$SYNAPSE_ROOT/rest/client/"
```

### server.py (обязательно)

```bash
grep setka_bots "$SYNAPSE_ROOT/server.py"
```

Если пусто — откройте `$SYNAPSE_ROOT/server.py`, найдите `REQUIRED_ON_BACKGROUND_TASK_STARTUP = [` и добавьте строку `"setka_bots",` (рядом с `"setka_sydent",` если есть).

```bash
sudo systemctl restart matrix-synapse
sudo journalctl -u matrix-synapse --since "2 min ago" | grep -i "Setka bots"
```

Ожидается:

- `on_new_event hook and invite reconcile registered`
- `spam-checker m.text hook registered`

## 2. Python-бот `/opt/setka-botcreator`

```bash
sudo cp /opt/setka-botcreator/botcreator.py /opt/setka-botcreator/
sudo cp -r /opt/setka-botcreator/sdk /opt/setka-botcreator/
sudo chown -R setka-botcreator:setka-botcreator /opt/setka-botcreator

sudo -u setka-botcreator /opt/setka-botcreator/venv/bin/pip install -r /opt/setka-botcreator/requirements.txt

sudo systemctl restart setka-botcreator
sudo journalctl -u setka-botcreator -f
```

Ожидается в логе:

```
Matrix /sync task starting (m.text listener)
Matrix /sync listening for m.text as @bottool_bot:...
```

Если есть только `access token minted`, но нет `sync task starting` — на сервере **старый** `botcreator.py` или **старый** `sdk` (переустановите pip).

## 3. Проверка `/help`

```bash
# после сообщения боту
sudo journalctl -u setka-botcreator --since "1 min ago" | grep -E "m.text|Received"
sudo journalctl -u matrix-synapse --since "1 min ago" | grep "queued m.text"
```

## Структура на сервере (пример)

```text
/opt/setka-botcreator/
  botcreator.py
  requirements.txt
  venv/
  sdk/
    setka_bot/
      matrix_sync.py    ← должен быть!
  synapse/              ← только хранилище перед копированием в site-packages
    handlers/setka_bots.py
    rest/client/setka_bots.py
```

Файлы из `synapse/` **не** подхватываются автоматически — их нужно копировать в `site-packages/synapse/` как выше.
