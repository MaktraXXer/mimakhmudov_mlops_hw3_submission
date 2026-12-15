# Проверка агента NimbusDesk

После [запуска сервисов](README.md) и `make seed` выполните команды по порядку в том же терминале.

## 1. Ответ с источником

```bash
docker compose exec -T agent python -m agent_api.client --user alice --dialog limits stream "Какой максимальный размер одного файла на тарифе Team?"
```

В ответе должны быть **1024 МиБ** и ссылка `[upload_limits v2]`. [Пример проверки файла размером 1025 МиБ](reports/evaluation/traces/rag_answer.json).

## 2. Текущий тариф и статус сервиса

```bash
make demo
```

Агент вызывает `get_account` и `get_service_status`. У Alice тариф **Team**, в регионе **eu** загрузка файлов замедлена, инцидент **INC-17**. [Журнал ответов](reports/smoke-v1.5.log)

## 3. Память в новом диалоге

```bash
tag=$(date +%s)
docker compose exec -T agent python -m agent_api.client --user alice --dialog "first-$tag" remember "style-$tag" "краткие инструкции в три пункта"
docker compose exec -T agent python -m agent_api.client --user alice --dialog "second-$tag" stream "Какой формат инструкций я просил использовать?"
docker compose exec -T agent python -m agent_api.client --user alice --dialog "second-$tag" forget "style-$tag"
```

Во втором диалоге агент должен вспомнить просьбу о **кратких инструкциях в три пункта**. Последняя команда удаляет тестовое предпочтение. [Пример с перезапуском](reports/evaluation/baseline/eval-11.json)

## 4–5. Подтверждение обращения и повтор после сбоя

```bash
make smoke
```

Команда проверяет поиск и потоковые ответы, затем создаёт одно тестовое обращение. В конце проверяются два условия.

- **Подтверждение.** Обращение остаётся черновиком, пока его не подтвердит владелец. Сервис отклоняет подтверждение от другого пользователя.
- **Повтор.** Сервис сохраняет обращение и обрывает соединение. При повторе агент получает тот же `ticket_id`. В базе появляется ровно одно новое обращение.

Признак успеха в конце журнала — `PASS: explicit confirmation, controlled lost response, exactly one ticket` и идентификатор обращения. В [сохранённом прогоне](reports/evaluation/baseline/eval-17.json) число обращений менялось с 3 до 4 и осталось равным 4 после повтора. [Трасса восстановления](reports/evaluation/traces/ticket_recovery.json)

После проверки выполните `make down`. Сравнение версий и результаты нагрузки приведены в **[отчёте](reports/REPORT.md)**.
