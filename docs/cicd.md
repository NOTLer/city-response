# CI/CD

Выбран GitHub Actions: репозиторий, журналы проверок и Container Registry доступны в одной платформе, отдельный CI-сервер не нужен. Публикация настроена по [официальной документации GitHub](https://docs.github.com/en/actions/tutorials/publish-packages/publish-docker-images).

[Конфигурация](../.github/workflows/cicd.yml) · [Прогоны](https://github.com/NOTLer/city-response/actions/workflows/cicd.yml)

## Триггеры и этапы

Входной файл `cicd.yml` содержит три задания, вызывающих отдельные workflow:

```text
push / pull_request / Run workflow
                ↓
         Tests (tests.yml)
                ↓ needs: tests
         Build (build.yml)
                ↓ needs: build
         Publish (publish.yml)
```

| Файл | Задания внутри | Условие |
|---|---|---|
| [tests.yml](../.github/workflows/tests.yml) | syntax → unit (пять сервисов) → integration (семь контейнеров) | Push в main/demo/ci-failure, PR в main, ручной запуск |
| [build.yml](../.github/workflows/build.yml) | image: матрица incident, resource, dispatch; проверка ROLE | После успешного Tests |
| [publish.yml](../.github/workflows/publish.yml) | publish-dispatch: GHCR с тегами SHA и latest | После успешного Build, только main при push или ручном запуске |

`workflow_call` делает файлы этапов вызываемыми из основного workflow. Используется [официальный механизм reusable workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows). Ссылки `./.github/workflows/...` выбирают файлы из того же коммита; checkout и теги образов тоже относятся к этому запуску. Отдельные этапы не запускаются независимо при каждом push, поэтому обход зависимости через случайный ручной запуск публикации исключён. Во вкладке Actions остаётся один прогон с группами Tests, Build и Publish.

Если syntax или unit завершается ошибкой, integration пропускается, весь Tests считается неуспешным, а Build и Publish не запускаются. Ошибка сборки также блокирует Publish. При Pull Request тесты и сборка выполняются, публикация пропускается.

Docker-слои кэшируются через GitHub Actions cache. Зависимости Python не кэшируются, поскольку программа использует только стандартную библиотеку. Журнал Compose сохраняется как артефакт `compose-logs` даже при ошибке тестов, окружение удаляется в `always()`.

У образов один Dockerfile, но роль задаётся аргументом сборки и сохраняется в ENV. Поэтому опубликованный dispatch-образ запускает именно dispatch-service без дополнительной настройки ROLE. Для подключения к остальным компонентам ему нужна внутренняя сеть Compose.

## Безопасность

По умолчанию workflow получает `contents: read`; только job публикации получает `packages: write`. Аутентификация в GHCR: `${{ secrets.GITHUB_TOKEN }}`; личный токен не требуется. Имена GHCR приводятся к нижнему регистру. Публикация из PR и демонстрационной ветки исключена.

Публичность Git-репозитория и доступность GHCR-пакета без авторизации — отдельные настройки GitHub; авторизованное скачивание возможно с правом `read:packages`. Настройка самого CD не требует отдельного PAT.

## Локальное воспроизведение

В корне проекта:

```bash
python3 -m compileall -q app.py tests
for service in incident resource dispatch operation notification; do
  TEST_SERVICE=$service python3 -m unittest discover -s tests -p 'test_unit.py' -v
done
docker compose up --build -d --wait --wait-timeout 120
python3 tests/integration.py
for service in incident resource dispatch; do
  docker build --build-arg SERVICE_ROLE=$service -t city-response/$service-service:local .
  docker run --rm city-response/$service-service:local python -c 'import os; print(os.environ["ROLE"])'
done
docker compose down
```

## Демонстрация остановки после падения теста

В отдельной ветке `demo/ci-failure` один unit-тест намеренно получает неверное ожидаемое значение. Для этой ветки также включён push-триггер. `Tests / Compile Python` проходит, `Tests / Test …` завершается ошибкой; интеграция, Build и Publish пропускаются из-за зависимостей. Код основной ветки остаётся исправным. Ветку не следует объединять с main.

Фактические ссылки и результаты проверок зафиксированы в [verification.md](verification.md).
