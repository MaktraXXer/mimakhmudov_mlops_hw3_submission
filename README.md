# NimbusDesk — ДЗ 3 по MLOps

Марк Махмудов

В VS Code выберите **Git: Clone** и вставьте URL репозитория из **Code → HTTPS**. Можно также скачать **Code → Download ZIP** и распаковать архив. Откройте папку с `Makefile` и `compose.yaml`, затем **Terminal → New Terminal**.

1. **README.md** — запуск и тесты.
2. **[DEMO.md](DEMO.md)** — пять проверок агента с ожидаемыми результатами.
3. **[reports/REPORT.md](reports/REPORT.md)** — сравнение версий, нагрузка и две трассы.

[Результаты по сценариям](reports/evaluation/comparison.csv) и [замеры нагрузки](reports/load/load_results.csv) можно посмотреть без запуска.

## 1. Тесты без моделей

Запустите Docker Desktop. Нужны Docker Compose v2 с поддержкой `--wait`, Make, Python 3 и свободный порт 8001. Зависимости приложения устанавливаются в контейнерах.

```bash
make init && make test
```

После первых 8 тестов ожидается `OK`, затем [пять групп проверок](reports/regression-20261215-152911/regression.json) должны завершиться со статусом `PASS`. Docker автоматически удалит временные контейнеры и тестовую БД.

## 2. Запуск агента с Ollama

Для демонстрации нужны Ollama и около 19 ГБ на диске для моделей. Стенд проверен на MacBook Pro M1 Max с 64 ГБ памяти.

Если `ollama list` работает, пропустите этот блок. Иначе запустите Ollama **в отдельном терминале** и оставьте его открытым.

```bash
OLLAMA_NO_CLOUD=1 OLLAMA_NUM_PARALLEL=4 OLLAMA_CONTEXT_LENGTH=8192 \
OLLAMA_MAX_LOADED_MODELS=2 OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 \
ollama serve
```

В терминале проекта загрузите только отсутствующие модели.

```bash
ollama pull qwen3:30b-a3b-instruct-2507-q4_K_M
ollama pull bge-m3
```

Запустите сервисы и загрузите данные. Для каждой новой копии проекта используйте отдельное имя Docker Compose, чтобы у неё была своя база. Порт 8013 должен быть свободен.

```bash
export COMPOSE_PROJECT_NAME="hw3-$(date +%Y%m%d%H%M%S)" AGENT_PORT=8013
make up && make models && make seed
```

Файл `.env` создаётся автоматически. После загрузки в индексе должно быть 19 документов и 19 фрагментов. Размерность векторов — 1024. [Документация API](http://127.0.0.1:8013/docs).

Дальше откройте **[DEMO.md](DEMO.md)** и продолжайте в том же терминале. Команда `make down` остановит сервисы и сохранит базу. Для повторного запуска с той же базой используйте прежнее имя проекта (`echo "$COMPOSE_PROJECT_NAME"`) и тот же `.env`.
