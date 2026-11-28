# Проверенные сценарии

## 1. Успешное назначение и завершение

1. Диспетчер через Gateway создаёт происшествие (`incident-service`) и газовую бригаду (`resource-service`).
2. Через Gateway создаётся назначение (`dispatch-service`). Он синхронно резервирует бригаду в `resource-service`, затем синхронно создаёт предложение в `operation-service`.
3. Бригада принимает предложение. `operation-service` публикует `operation.accepted` в учебный in-memory broker; `dispatch-service` подтверждает резерв и публикует `dispatch.confirmed`.
4. Broker доставляет `dispatch.confirmed` в `operation-service` (работа становится ACTIVE) и `notification-service` (создаётся уведомление).
5. Бригада отправляет отчёт `COMPLETED`. Событие `operation.completed` приводит к освобождению резерва, `dispatch.completed`, закрытию происшествия и второму уведомлению.

Реальные взаимодействия: HTTP Gateway → сервисы; HTTP `dispatch-service` → `resource-service` и `operation-service`; доставка событий через отдельный контейнер broker. Моков внешней инфраструктуры нет: broker — намеренно минимальная учебная реализация вместо RabbitMQ, SMTP не вызывается, а `notification-service` сохраняет результат отправки как `SENT`.

## 2. Сбой и компенсация

При создании назначения добавляется заголовок `X-Demo-Fail-Operation: true`. Gateway передаёт его только в служебный вызов создания предложения; `operation-service` возвращает RFC 7807 с 503. `dispatch-service` уже успел создать резерв, поэтому запускает компенсацию: отменяет предложение (если оно успело появиться), освобождает резерв и публикует `dispatch.cancelled`. Итог назначения — `CANCELLED`, бригада снова `AVAILABLE`, в `notification-service` появляется отмена.

Это контролируемая демонстрационная имитация сетевого/зависимого сбоя; публичный контракт не расширяется этим параметром.
