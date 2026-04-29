# Finance Analytics Module

Аналитический модуль Django-приложения для личных финансов. Покрывает три слоя: утилиты (`analytics_utils.py`), вьюхи (`analytics_views.py`) и экспорт (`excel_export.py`).

---

## Архитектура

```
analytics_utils.py   — бизнес-логика и расчёты
analytics_views.py   — Django views + AJAX endpoints
excel_export.py      — генерация Excel-отчёта
```

---

## analytics_utils.py

### Системные коды

Набор кодов категорий, исключаемых из всех аналитических расчётов:

| Константа | Коды | Назначение |
|---|---|---|
| `SAVINGS_CODES` | `system.savings.*` | Переводы в/из целей накопления |
| `DEBT_CODES` | `system.debt.*` | Долги между людьми |
| `LOAN_CODES` | `system.loan.*` | Кредитные операции |
| `TRANSFER_CODES` | `system.transfer.*` | Переводы между счетами |
| `SYSTEM_TRANSFER_CODES` | все выше | Общий набор для фильтрации |

### Месячная статистика

**`get_monthly_stats(user, months=3, completed_only=False)`**

Возвращает список `[{month, income, expense, balance}]` за N месяцев.
- `completed_only=True` — берёт только завершённые месяцы (без текущего), чтобы незакрытый месяц не искажал средние значения при прогнозировании.
- Системные транзакции исключаются автоматически.

### Прогнозирование

**`is_prediction_ready(user)`**

Проверяет, достаточно ли данных для прогноза. Оба условия должны выполняться:
- Прошло ≥ 90 дней с первой транзакции
- Есть ≥ 2 завершённых месяца с данными

Возвращает `{ready, days_since_first, days_left, completed_months, progress_pct, has_any_data}`.

---

**`predict_next_month(user)`**

Прогноз доходов и расходов на следующий месяц.

Алгоритм:
1. Берёт данные за 6 завершённых месяцев
2. Применяет взвешенное среднее — более свежие месяцы имеют больший вес (схема весов: `[1, 1, ..., 2, 3]`)
3. Считает тренд: последний месяц vs среднее предыдущих
4. Ограничивает влияние тренда до ±20%, чтобы один аномальный месяц не ломал прогноз
5. Итоговый прогноз = взвешенное среднее + 1/3 тренда

Возвращает `{income, expense, savings, income_trend, expense_trend, trend_direction, confidence, months_analyzed, has_data}`.

`confidence`: `high` (≥4 мес.) / `medium` (≥2) / `low` (1 мес.).

### Анализ целей накопления

**`get_avg_monthly_free_balance(user, months=3)`**

Средний свободный остаток (доходы минус расходы) за N завершённых месяцев — реальная сумма, которую пользователь может откладывать.

**`get_total_monthly_needed(user, exclude_goal_id=None)`**

Суммарная ежемесячная нагрузка всех активных целей. Используется при создании новой цели, чтобы учесть уже взятые обязательства.

**`analyze_savings_goal(user, target_amount, deadline, exclude_goal_id=None)`**

Оценивает реалистичность цели накопления.

| `realistic_level` | Условие |
|---|---|
| `good` | Нагрузка ≤ 50% свободного остатка |
| `warning` | Нагрузка 51–80% |
| `unrealistic` | Нагрузка > 80% или нет свободных средств |

Возвращает `{realistic_level, is_realistic, avg_free_balance, monthly_needed, total_load, load_percent, predicted_months, message_ky, message_ru, message_en}`.

### Кредитная нагрузка и долги

**`get_debt_load(user)`**

Считает % среднего дохода, уходящий на погашение кредитов.
- `level`: `success` (<30%) / `warning` (30–50%) / `danger` (>50%)

**`get_debts_summary(user)`**

Сводка активных долгов для дашборда: разделение на «я должен» / «должны мне», суммы, количество просроченных.

### Основная аналитика

**`get_analytics_data(user, start_date, end_date, period_days)`**

Центральная функция аналитики. Собирает все метрики за период:

- Суммы доходов/расходов/баланс
- Активные дни (дни с хотя бы одной транзакцией) — используются для корректного `avg_daily`, а не просто деления на длину периода
- Сравнение с предыдущим периодом (`*_delta_pct`)
- Процент экономии
- Расходы/доходы по категориям с долей (%) и трендом vs предыдущий период
- Топ-3 дня недели по расходам с именами на трёх языках (KY/RU/EN)
- Умные инсайты (см. ниже)

**`_build_insights(...)`**

Строит до 3 текстовых инсайтов, адаптированных к ситуации пользователя:

- **Холодный старт** (<10 транзакций): советы по началу, подсказки добавить доходы или лимиты
- **Опытный пользователь**: предупреждения о перерасходе, рост/снижение расходов vs прошлый период, похвала за экономию, доминирование одной категории, редкость заполнения, отсутствие доходов, подсказка про лимиты

Каждый инсайт содержит `icon` (Bootstrap Icons), `level` (`info`/`warning`/`success`/`danger`), `text_ky`/`text_ru`/`text_en`.

---

## analytics_views.py

### Конфиги периодов

```python
CHART_PERIOD_CONFIG   # для графика дашборда: 1д / 7д / 30д / 90д / 180д
ANALYTICS_PERIOD_CONFIG  # для страницы аналитики: 7д / 30д / 90д / 365д
```

### Views

**`analytics(request)`** — `GET /analytics/`

Страница детальной аналитики. Принимает `?period=30` (7/30/90/365). Вызывает `get_analytics_data()` и дополнительно выбирает рекордные транзакции (`max_expense`, `max_income`) и данные для графика по дням.

**`export_excel(request)`** — `GET /export-excel/`

Запускает генерацию Excel-отчёта через `build_excel_response()`. При ошибке импорта `openpyxl` показывает сообщение и редиректит на аналитику.

**`chart_data_ajax(request)`** — `GET /chart-data/`

AJAX endpoint для обновления графика на дашборде без перезагрузки страницы. Принимает `?period=` (ключи из `CHART_PERIOD_CONFIG`). Агрегирует транзакции в Python (без `TruncDate` — совместимость с SQLite). Для коротких периодов (1/7/30 дней) группирует по дням, для длинных (90/180) — по месяцам с кыргызскими названиями.

Возвращает:
```json
{
  "success": true,
  "period_name": "Ай",
  "data": [{"label": "01.04", "expense": 1500.0, "income": 3000.0}]
}
```

**`savings_analyze_ajax(request)`** — `GET /savings-analyze/`

AJAX endpoint для real-time анализа цели накопления при вводе суммы и даты в форме. Принимает `?amount=` и `?deadline=`. Возвращает результат `analyze_savings_goal()` с локализованным сообщением по текущему языку сессии.

---

## excel_export.py

**`build_excel_response(user)`**

Генерирует `HttpResponse` с `.xlsx` файлом. Требует `openpyxl`; при отсутствии возвращает `None`.

Файл содержит 5 листов:

| Лист | Содержимое |
|---|---|
| **Чыгымдар** | Все расходы: дата, сумма, категория, счёт, комментарий. Итоговая строка. |
| **Кирешелер** | Все доходы: дата, сумма, категория, счёт, описание. Итоговая строка. |
| **Топтоо** | История транзакций по целям накопления: пополнения и снятия. Итоги отдельно по каждому типу. |
| **Категориялар** | Агрегация по категориям расходов и доходов: количество транзакций, сумма, доля (%). |
| **Жыйынтык** | Помесячная сводка за 12 месяцев: доход, расход, баланс, % экономии. Строки подсвечены зелёным (плюс) или красным (минус). |

Особенности:
- Системные категории (накопления и пр.) исключаются из расходов и доходов
- Имена системных категорий локализуются через `get_system_category_definition()`
- Имя файла: `budget_{username}_{YYYY_MM_DD}.xlsx`
- Цветовая кодировка заголовков: красный — расходы, зелёный — доходы, фиолетовый — накопления, синий — категории, тёмно-синий — сводка

---

## Зависимости

| Модуль | Зависит от |
|---|---|
| `analytics_utils.py` | `models.py`, `domain_i18n.py` |
| `analytics_views.py` | `analytics_utils.py`, `models.py` |
| `excel_export.py` | `analytics_utils.get_monthly_stats`, `models.py`, `domain_i18n.py`, `openpyxl` |

---

## Пример использования

```python
# В views.py
from .analytics_utils import get_analytics_data, predict_next_month, is_prediction_ready

# Аналитика за 30 дней
data = get_analytics_data(request.user, start_date, today, period_days=30)

# Прогноз (только если ready=True)
status = is_prediction_ready(request.user)
if status['ready']:
    prediction = predict_next_month(request.user)

# Excel
from .excel_export import build_excel_response
response = build_excel_response(request.user)
if response is None:
    # openpyxl не установлен
    ...
```
