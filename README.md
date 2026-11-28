# City Response

[![CI/CD](https://github.com/NOTLer/city-response/actions/workflows/cicd.yml/badge.svg)](https://github.com/NOTLer/city-response/actions/workflows/cicd.yml)

Система диспетчеризации городских инцидентов: регистрация происшествий, учёт бригад, назначение работ, подтверждение и завершение задания, уведомления и компенсация при сбое.

## Запуск

Нужны Docker Engine и Docker Compose v2+.

```bash
git clone https://github.com/NOTLer/city-response.git
cd city-response
docker compose up --build -d --wait
```

Откройте **http://localhost:18080/**. Веб-панель позволяет создавать бригады и происшествия, отправлять запросы к API и смотреть ответы. Проверка доступности: `curl http://localhost:18080/health`.

Остановка: `docker compose down`. Для удаления сохранённых данных: `docker compose down -v`.

## Компоненты

| Компонент | Назначение |
|---|---|
| api-gateway | Веб-панель и единая публичная точка входа |
| incident-service | Происшествия и закрытие после выполнения работ |
| resource-service | Бригады, резервирование и освобождение ресурсов |
| dispatch-service | Сага назначения и компенсация при сбое |
| operation-service | Принятие задания и отчёты бригады |
| notification-service | История уведомлений |
| broker | Асинхронная доставка событий по HTTP |

Сервисы запускаются отдельными контейнерами из общего Python-кода с разными `ROLE`. У каждого бизнес-сервиса отдельная SQLite-база в Docker volume. Наружу открыт только Gateway. Внешних Python-зависимостей нет; используется Python 3.12.

Успешный сценарий: происшествие → резерв бригады → предложение → принятие → подтверждение → завершение → освобождение бригады и закрытие происшествия. При сбое создания предложения сага отменяет назначение и освобождает резерв.

## Проверка

Python 3.12+ нужен для запуска тестов вне контейнеров.

```bash
for service in incident resource dispatch operation notification; do
  TEST_SERVICE=$service python3 -m unittest discover -s tests -p 'test_unit.py' -v
done
python3 tests/integration.py
```

Интеграционный тест требует запущенный Compose и проверяет успешный сценарий и компенсацию. Он создаёт записи с уникальными идентификаторами и допускает повторный запуск. Другой адрес Gateway можно задать через `BASE_URL`.

[Ручные сценарии](docs/demo-scenarios.md) · [Коллекция Postman](postman/City-Response.postman_collection.json)

## CI/CD

[Работающий GitHub Actions workflow](https://github.com/NOTLer/city-response/actions/workflows/cicd.yml) запускается при push в `main`, Pull Request в `main` и вручную:

| Файл | Ответственность |
|---|---|
| [cicd.yml](.github/workflows/cicd.yml) | События push/PR, ручной запуск и порядок Tests → Build → Publish |
| [tests.yml](.github/workflows/tests.yml) | Компиляция Python, unit-тесты пяти сервисов, Compose и интеграционные тесты |
| [build.yml](.github/workflows/build.yml) | Сборка трёх Docker-образов и проверка роли каждого |
| [publish.yml](.github/workflows/publish.yml) | Публикация dispatch-service в GHCR с тегами SHA и latest |

`needs` связывает этапы: при ошибке тестов сборка и публикация пропускаются. Публикация разрешена только в `main` при push или ручном запуске. Файлы этапов вызываются через `workflow_call`; во вкладке Actions это один запуск с отдельными группами Tests, Build и Publish.

[Успешный прогон с публикацией](https://github.com/NOTLer/city-response/actions/runs/46121768031) · [Пример отказа CI при ошибке теста](https://github.com/NOTLer/city-response/actions/runs/46121783342).

Секреты не хранятся в коде: публикация использует автоматически выдаваемый `GITHUB_TOKEN`. [Описание этапов, локальный запуск и доказательства прогонов](docs/cicd.md).

## Структура

```text
.github/workflows/cicd.yml    — события запуска и порядок этапов
.github/workflows/tests.yml   — проверка кода и тесты
.github/workflows/build.yml   — сборка Docker-образов
.github/workflows/publish.yml — публикация в GHCR
app.py                       — серверы, бизнес-логика и брокер
ui.html                     — веб-панель Gateway
Dockerfile                  — сборка с аргументом SERVICE_ROLE
docker-compose.yml          — запуск всех компонентов и health checks
tests/                      — unit- и интеграционные проверки
postman/                    — запросы к API
docs/                       — сценарии, CI/CD и проверка требований
```

## Ограничения

Это учебная реализация: брокер хранит сообщения в памяти, не обеспечивает durable-доставку и повторную доставку; уведомления сохраняются как `SENT` без SMTP. Аутентификация и промышленная отказоустойчивость не реализованы. Идемпотентность предусмотрена для создания происшествий, бригад и назначений; дедупликация входящих событий выполняется по `eventId`. Автоматическое развёртывание на внешний сервер не настроено; CD завершает публикация образа в GHCR.
