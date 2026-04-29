from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Sum, Count
from django.utils.translation import gettext_lazy as _

from .models import Income, Expense, CategoryLimit
from .domain_i18n import get_system_category_definition


# ═══════════════════════════════════════════════════════════
# СИСТЕМНЫЕ КОДЫ — исключаются из аналитики
# ═══════════════════════════════════════════════════════════

SAVINGS_CODES = {
    'system.savings.deposit',
    'system.savings.withdraw',
}

DEBT_CODES = {
    'system.debt.borrowed',
    'system.debt.repaid_to_me',
    'system.debt.lent',
    'system.debt.repaid',
}

LOAN_CODES = {
    'system.loan.payment',
    'system.loan.received',
}

TRANSFER_CODES = {
    'system.transfer.out',
    'system.transfer.in',
}

SYSTEM_TRANSFER_CODES = SAVINGS_CODES | DEBT_CODES | LOAN_CODES | TRANSFER_CODES


# ═══════════════════════════════════════════════════════════
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ═══════════════════════════════════════════════════════════

def _add_months(month_start, offset):
    year = month_start.year + ((month_start.month - 1 + offset) // 12)
    month = ((month_start.month - 1 + offset) % 12) + 1
    return month_start.replace(year=year, month=month, day=1)


def _months_until(start_date, end_date):
    if end_date <= start_date:
        return 1
    months = (end_date.year - start_date.year) * 12 + (end_date.month - start_date.month)
    if end_date.day > start_date.day:
        months += 1
    return max(1, months)


# ═══════════════════════════════════════════════════════════
# МЕСЯЧНАЯ СТАТИСТИКА
# ═══════════════════════════════════════════════════════════

def get_monthly_stats(user, months=3, completed_only=False):
    """
    Возвращает статистику по доходам и расходам за последние N месяцев.
    Возвращает список словарей [{month, income, expense, balance}].

    completed_only=True — брать только завершённые месяцы (не текущий).
    Savings и системные транзакции исключаются.
    """
    today = date.today()
    current_month = today.replace(day=1)
    start_offset = 1 if completed_only else 0
    result = []

    for i in range(months - 1, -1, -1):
        month_start = _add_months(current_month, -(i + start_offset))
        month_end = _add_months(month_start, 1)

        income = Income.objects.filter(
            owner=user,
            date__gte=month_start,
            date__lt=month_end,
        ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).aggregate(
            total=Sum('amount')
        )['total'] or Decimal('0.00')

        expense = Expense.objects.filter(
            owner=user,
            date__gte=month_start,
            date__lt=month_end,
        ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).aggregate(
            total=Sum('amount')
        )['total'] or Decimal('0.00')

        result.append({
            'month':   month_start,
            'income':  income,
            'expense': expense,
            'balance': income - expense,
        })

    return result


# ═══════════════════════════════════════════════════════════
# ПРОГНОЗИРОВАНИЕ
# ═══════════════════════════════════════════════════════════

PREDICTION_THRESHOLD_DAYS = 90


def is_prediction_ready(user):
    """
    Проверяет готов ли прогноз для данного пользователя.

    Условия: >= 90 дней с первой транзакции И >= 2 завершённых месяца с данными.

    Возвращает dict:
        ready, days_since_first, days_left, completed_months, progress_pct, has_any_data
    """
    first_income = Income.objects.filter(
        owner=user,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).order_by('date').values_list('date', flat=True).first()

    first_expense = Expense.objects.filter(
        owner=user,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).order_by('date').values_list('date', flat=True).first()

    if not first_income and not first_expense:
        return {
            'ready': False, 'days_since_first': 0,
            'days_left': PREDICTION_THRESHOLD_DAYS,
            'completed_months': 0, 'progress_pct': 0, 'has_any_data': False,
        }

    first_date = min(d for d in [first_income, first_expense] if d is not None)
    today = date.today()
    days_since_first = (today - first_date).days
    days_left = max(0, PREDICTION_THRESHOLD_DAYS - days_since_first)
    progress_pct = min(100, int(days_since_first / PREDICTION_THRESHOLD_DAYS * 100))

    stats = get_monthly_stats(user, months=6, completed_only=True)
    completed_months = sum(1 for s in stats if s['income'] > 0 or s['expense'] > 0)
    ready = (days_since_first >= PREDICTION_THRESHOLD_DAYS and completed_months >= 2)

    return {
        'ready': ready,
        'days_since_first': days_since_first,
        'days_left': days_left,
        'completed_months': completed_months,
        'progress_pct': progress_pct,
        'has_any_data': True,
    }


def predict_next_month(user):
    """
    Прогноз доходов и расходов на следующий месяц.

    Алгоритм: взвешенное среднее за 6 завершённых месяцев
    (свежие месяцы имеют больший вес) + ограниченный тренд (±20%).

    Возвращает dict:
        income, expense, savings, income_trend, expense_trend,
        trend_direction, has_data, confidence, months_analyzed
    """
    stats = get_monthly_stats(user, months=6, completed_only=True)
    non_empty = [s for s in stats if s['income'] > 0 or s['expense'] > 0]

    if not non_empty:
        return {
            'income': Decimal('0.00'), 'expense': Decimal('0.00'),
            'savings': Decimal('0.00'), 'income_trend': 0, 'expense_trend': 0,
            'trend_direction': 'stable', 'has_data': False,
            'confidence': 'low', 'months_analyzed': 0,
        }

    n = len(non_empty)
    confidence = 'high' if n >= 4 else ('medium' if n >= 2 else 'low')

    def _make_weights(count):
        if count == 1:   return [1]
        elif count == 2: return [1, 2]
        elif count == 3: return [1, 2, 3]
        else:
            w = [1] * count
            w[-1] = 3
            w[-2] = 2
            return w

    weights = _make_weights(n)
    total_weight = sum(weights)

    avg_income  = sum(non_empty[i]['income']  * weights[i] for i in range(n)) / total_weight
    avg_expense = sum(non_empty[i]['expense'] * weights[i] for i in range(n)) / total_weight

    if n >= 2:
        last_income  = non_empty[-1]['income']
        last_expense = non_empty[-1]['expense']
        prev_avg_income  = sum(s['income']  for s in non_empty[:-1]) / (n - 1)
        prev_avg_expense = sum(s['expense'] for s in non_empty[:-1]) / (n - 1)

        income_trend  = float(((last_income  - prev_avg_income)  / prev_avg_income  * 100) if prev_avg_income  > 0 else 0)
        expense_trend = float(((last_expense - prev_avg_expense) / prev_avg_expense * 100) if prev_avg_expense > 0 else 0)
    else:
        income_trend = expense_trend = 0.0

    income_trend_capped  = max(-20.0, min(20.0, income_trend))
    expense_trend_capped = max(-20.0, min(20.0, expense_trend))

    predicted_income  = max(avg_income  * Decimal(str(1 + income_trend_capped  / 300)), Decimal('0.00'))
    predicted_expense = max(avg_expense * Decimal(str(1 + expense_trend_capped / 300)), Decimal('0.00'))

    trend_direction = 'up' if expense_trend > 5 else ('down' if expense_trend < -5 else 'stable')

    return {
        'income':          round(predicted_income,  2),
        'expense':         round(predicted_expense, 2),
        'savings':         round(predicted_income - predicted_expense, 2),
        'income_trend':    round(income_trend,  1),
        'expense_trend':   round(expense_trend, 1),
        'trend_direction': trend_direction,
        'has_data':        True,
        'confidence':      confidence,
        'months_analyzed': n,
    }


# ═══════════════════════════════════════════════════════════
# АНАЛИЗ ЦЕЛИ НАКОПЛЕНИЯ
# ═══════════════════════════════════════════════════════════

def get_avg_monthly_free_balance(user, months=3):
    """Средний свободный остаток за N завершённых месяцев."""
    stats = get_monthly_stats(user, months=months, completed_only=True)
    balances = [s['balance'] for s in stats if s['income'] > 0]
    return sum(balances) / len(balances) if balances else Decimal('0.00')


def get_total_monthly_needed(user, exclude_goal_id=None):
    """Суммарная нагрузка всех активных целей в месяц."""
    from .models import SavingsGoal
    goals = SavingsGoal.objects.filter(owner=user, status='active')
    if exclude_goal_id:
        goals = goals.exclude(id=exclude_goal_id)

    total = Decimal('0.00')
    for goal in goals:
        total += goal.remaining_amount / max(1, goal.months_left)
    return total


def analyze_savings_goal(user, target_amount, deadline, exclude_goal_id=None):
    """
    Анализирует реалистичность цели накопления.

    Возвращает dict:
        realistic_level, is_realistic, avg_free_balance, monthly_needed,
        total_load, load_percent, predicted_months,
        message (ky), message_ky, message_ru, message_en
    """
    today = date.today()
    months_requested = _months_until(today, deadline)
    monthly_needed = target_amount / months_requested
    avg_free = get_avg_monthly_free_balance(user)
    other_goals_load = get_total_monthly_needed(user, exclude_goal_id)
    real_available = avg_free - other_goals_load

    if real_available > 0:
        predicted_months = int(target_amount / real_available) + 1
        load_percent = float(monthly_needed / real_available * 100)
    else:
        predicted_months = 999
        load_percent = 999

    if avg_free <= 0:
        stats = get_monthly_stats(user, months=3, completed_only=True)
        has_any_data = any(s['income'] > 0 or s['expense'] > 0 for s in stats)
        realistic_level, is_realistic = 'unrealistic', False
        if not has_any_data:
            msg_ky = "Болжол үчүн жетиштүү маалымат жок. Максатты кошуп, транзакцияларды жаза баштасаңыз болот."
            msg_ru = "Недостаточно данных для анализа. Можно добавить цель и начать записывать транзакции."
            msg_en = "Not enough data for analysis. You can add the goal and start tracking transactions."
        else:
            msg_ky = "Акыркы айларда эркин акча калбаган. Алгач чыгымдарды азайтуу керек."
            msg_ru = "В последние месяцы свободных средств не оставалось. Сначала стоит снизить расходы."
            msg_en = "No free balance left in recent months. Consider reducing expenses first."
    elif load_percent <= 50:
        realistic_level, is_realistic = 'good', True
        msg_ky = f"Сонун! Айына {monthly_needed:,.0f} сом топтосоңуз, максатка жетүү реалдуу. Баштайбызбы?"
        msg_ru = f"Отлично! Откладывая {monthly_needed:,.0f} сом в месяц, цель вполне реальна. Начнём?"
        msg_en = f"Great! Saving {monthly_needed:,.0f} som per month makes this goal very achievable. Let's start?"
    elif load_percent <= 80:
        realistic_level, is_realistic = 'warning', True
        msg_ky = (f"Болот, бирок кыйын болот. Айына {monthly_needed:,.0f} сом — "
                  f"бул эркин акчаңыздын {load_percent:.0f}%%. Мөөнөтүн {predicted_months} айга узартуу оңой болот.")
        msg_ru = (f"Возможно, но напряжённо. {monthly_needed:,.0f} сом в месяц — "
                  f"это {load_percent:.0f}%% вашего свободного остатка. Рассмотрите срок {predicted_months} мес.")
        msg_en = (f"Possible but tight. {monthly_needed:,.0f} som/month is "
                  f"{load_percent:.0f}%% of your free balance. Consider extending to {predicted_months} months.")
    else:
        realistic_level, is_realistic = 'unrealistic', False
        msg_ky = (f"Бир аз өтө катуу! 😅 Бул максат үчүн айына {monthly_needed:,.0f} сом керек, "
                  f"бирок реалдуу калдыгыңыз ~{real_available:,.0f} сом. "
                  f"Реалдуу мөөнөт: {predicted_months} ай. Мөөнөтүн узартып көрүңүз!")
        msg_ru = (f"Слишком напряжённо! 😅 Нужно {monthly_needed:,.0f} сом/мес, "
                  f"но реальный остаток ~{real_available:,.0f} сом. "
                  f"Реальный срок: {predicted_months} мес. Попробуйте увеличить срок.")
        msg_en = (f"Too tight! 😅 Need {monthly_needed:,.0f} som/month "
                  f"but free balance is ~{real_available:,.0f} som. "
                  f"Realistic timeline: {predicted_months} months. Try extending the deadline.")

    return {
        'realistic_level': realistic_level,
        'is_realistic':    is_realistic,
        'avg_free_balance': round(avg_free, 2),
        'monthly_needed':  round(monthly_needed, 2),
        'total_load':      round(other_goals_load + monthly_needed, 2),
        'load_percent':    round(load_percent, 1),
        'predicted_months': predicted_months,
        'message':    msg_ky,
        'message_ky': msg_ky,
        'message_ru': msg_ru,
        'message_en': msg_en,
    }


# ═══════════════════════════════════════════════════════════
# КРЕДИТНАЯ НАГРУЗКА И ДОЛГИ
# ═══════════════════════════════════════════════════════════

def get_debt_load(user):
    """Кредитная нагрузка: % среднего дохода уходящий на кредиты."""
    from .models import Loan
    loan_burden = (
        Loan.objects.filter(owner=user, status='active')
        .aggregate(s=Sum('monthly_payment'))['s'] or Decimal('0.00')
    )
    stats = get_monthly_stats(user, months=3, completed_only=True)
    incomes = [m['income'] for m in stats if m['income'] > 0]
    avg_income = sum(incomes) / len(incomes) if incomes else Decimal('0.00')

    pct = min(int(loan_burden / avg_income * 100), 100) if avg_income > 0 and loan_burden > 0 else 0
    level = 'danger' if pct > 50 else ('warning' if pct > 30 else 'success')

    return {'loan_burden': loan_burden, 'avg_income': avg_income, 'debt_load_pct': pct, 'level': level}


def get_debts_summary(user):
    """Сводка по долгам пользователя для дашборда."""
    from .models import Debt
    active_debts = Debt.objects.filter(owner=user, status='active')
    i_owe  = active_debts.filter(direction='i_owe')
    owe_me = active_debts.filter(direction='owe_me')

    return {
        'i_owe':         list(i_owe.order_by('due_date')),
        'owe_me':        list(owe_me.order_by('due_date')),
        'total_i_owe':   i_owe.aggregate(s=Sum('amount'))['s']  or Decimal('0.00'),
        'total_owe_me':  owe_me.aggregate(s=Sum('amount'))['s'] or Decimal('0.00'),
        'overdue_count': sum(1 for d in active_debts if d.is_overdue),
        'has_debts':     active_debts.exists(),
    }


# ═══════════════════════════════════════════════════════════
# ОСНОВНАЯ АНАЛИТИКА
# ═══════════════════════════════════════════════════════════

WEEKDAY_NAMES_KY = {0:'Дүйшөмбү',1:'Шейшемби',2:'Шаршемби',3:'Бейшемби',4:'Жума',5:'Ишемби',6:'Жекшемби'}
WEEKDAY_NAMES_RU = {0:'Понедельник',1:'Вторник',2:'Среда',3:'Четверг',4:'Пятница',5:'Суббота',6:'Воскресенье'}
WEEKDAY_NAMES_EN = {0:'Monday',1:'Tuesday',2:'Wednesday',3:'Thursday',4:'Friday',5:'Saturday',6:'Sunday'}


def get_analytics_data(user, start_date, end_date, period_days):
    """
    Собирает расширенные данные аналитики за период.

    Возвращает dict:
        total_income/expense, balance, avg_daily_*, active_days, savings_pct,
        prev_income/expense, *_delta_pct, expense/income_by_category,
        top_weekdays, insights, income/expense_count
    """
    def _delta_pct(current, previous):
        if previous == 0:
            return None
        return round(float((current - previous) / previous * 100), 1)

    # ── Текущий период ──────────────────────────────────────
    expenses_qs = Expense.objects.filter(
        owner=user, date__gte=start_date, date__lte=end_date,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES)

    incomes_qs = Income.objects.filter(
        owner=user, date__gte=start_date, date__lte=end_date,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES)

    total_expense = expenses_qs.aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    total_income  = incomes_qs.aggregate(s=Sum('amount'))['s']  or Decimal('0.00')

    active_days = max(len(
        set(expenses_qs.values_list('date', flat=True)) |
        set(incomes_qs.values_list('date',  flat=True))
    ), 1)

    avg_daily_expense = total_expense / active_days if total_expense > 0 else Decimal('0.00')
    avg_daily_income  = total_income  / active_days if total_income  > 0 else Decimal('0.00')

    # ── Предыдущий период ───────────────────────────────────
    delta = timedelta(days=period_days)
    prev_start = start_date - delta
    prev_end   = start_date - timedelta(days=1)

    prev_expense = Expense.objects.filter(
        owner=user, date__gte=prev_start, date__lte=prev_end,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')

    prev_income = Income.objects.filter(
        owner=user, date__gte=prev_start, date__lte=prev_end,
    ).exclude(category__code__in=SYSTEM_TRANSFER_CODES).aggregate(s=Sum('amount'))['s'] or Decimal('0.00')

    savings_pct = round(float((total_income - total_expense) / total_income * 100), 1) if total_income > 0 else None

    # ── Категории расходов ───────────────────────────────────
    prev_exp_by_cat = {
        row['category__id']: row['total']
        for row in Expense.objects.filter(
            owner=user, date__gte=prev_start, date__lte=prev_end,
        ).exclude(category__code__in=SYSTEM_TRANSFER_CODES)
        .values('category__id').annotate(total=Sum('amount'))
    }

    expense_by_category = []
    for row in (expenses_qs.values('category__name', 'category__id', 'category__code')
                            .annotate(total=Sum('amount'), count=Count('id'))
                            .order_by('-total')):
        definition   = get_system_category_definition(row.get('category__code', ''))
        display_name = str(definition.name) if definition else row['category__name']
        prev_total   = prev_exp_by_cat.get(row['category__id'], Decimal('0.00'))
        expense_by_category.append({
            'display_name': display_name,
            'total':     row['total'],
            'count':     row['count'],
            'share_pct': round(float(row['total'] / total_expense * 100), 1) if total_expense > 0 else 0,
            'trend_pct': _delta_pct(row['total'], prev_total),
        })

    # ── Категории доходов ────────────────────────────────────
    income_by_category = []
    for row in (incomes_qs.values('category__name', 'category__id', 'category__code')
                           .annotate(total=Sum('amount'), count=Count('id'))
                           .order_by('-total')):
        definition   = get_system_category_definition(row.get('category__code', ''))
        display_name = str(definition.name) if definition else row['category__name']
        income_by_category.append({
            'display_name': display_name,
            'total':     row['total'],
            'count':     row['count'],
            'share_pct': round(float(row['total'] / total_income * 100), 1) if total_income > 0 else 0,
        })

    # ── Топ-3 дня недели по расходам ─────────────────────────
    weekday_totals = defaultdict(Decimal)
    for exp in expenses_qs.values('date', 'amount'):
        weekday_totals[exp['date'].weekday()] += exp['amount']

    top_weekdays = []
    if weekday_totals:
        sorted_wd = sorted(weekday_totals.items(), key=lambda x: x[1], reverse=True)[:3]
        max_total = sorted_wd[0][1]
        for wd, total in sorted_wd:
            top_weekdays.append({
                'weekday':  wd,
                'name_ky':  WEEKDAY_NAMES_KY[wd],
                'name_ru':  WEEKDAY_NAMES_RU[wd],
                'name_en':  WEEKDAY_NAMES_EN[wd],
                'total':    total,
                'bar_pct':  int(total / max_total * 100),
            })

    # ── Инсайты ──────────────────────────────────────────────
    total_transactions = (
        Income.objects.filter(owner=user).count() +
        Expense.objects.filter(owner=user).count()
    )
    insights = _build_insights(
        total_income=total_income,
        total_expense=total_expense,
        savings_pct=savings_pct,
        expense_delta_pct=_delta_pct(total_expense, prev_expense),
        income_delta_pct=_delta_pct(total_income, prev_income),
        expense_by_category=expense_by_category,
        active_days=active_days,
        period_days=period_days,
        total_transactions=total_transactions,
        user=user,
    )

    return {
        'total_income':        total_income,
        'total_expense':       total_expense,
        'balance':             total_income - total_expense,
        'avg_daily_expense':   avg_daily_expense,
        'avg_daily_income':    avg_daily_income,
        'active_days':         active_days,
        'savings_pct':         savings_pct,
        'prev_income':         prev_income,
        'prev_expense':        prev_expense,
        'income_delta_pct':    _delta_pct(total_income,  prev_income),
        'expense_delta_pct':   _delta_pct(total_expense, prev_expense),
        'expense_by_category': expense_by_category,
        'income_by_category':  income_by_category,
        'top_weekdays':        top_weekdays,
        'insights':            insights,
        'income_count':        incomes_qs.count(),
        'expense_count':       expenses_qs.count(),
    }


def _build_insights(total_income, total_expense, savings_pct,
                    expense_delta_pct, income_delta_pct,
                    expense_by_category, active_days, period_days,
                    total_transactions=0, user=None):
    """
    Строит список умных инсайтов (максимум 3).
    Для новых юзеров (<10 транзакций) — советы по старту.
    Для опытных — аналитические инсайты.
    """
    insights = []

    # ── Холодный старт ───────────────────────────────────────
    if total_transactions < 10:
        if total_income == 0 and total_expense == 0:
            insights.append({
                'icon': 'play-circle-fill', 'level': 'info',
                'text_ky': str(_('Биринчи кирешеңизди же чыгымыңызды кошуп баштаңыз — аналитика ошол замат иштей баштайт.')),
                'text_ru': str(_('Добавьте первый доход или расход — аналитика сразу заработает.')),
                'text_en': str(_('Add your first income or expense — analytics will start working right away.')),
            })
            if user and not CategoryLimit.objects.filter(owner=user).exists():
                insights.append({
                    'icon': 'speedometer2', 'level': 'info',
                    'text_ky': str(_('Категорияларга лимит коюуну сунуштайбыз — чыгымдарыңызды контролдоо оңойлойт.')),
                    'text_ru': str(_('Рекомендуем установить лимиты по категориям — это поможет контролировать расходы.')),
                    'text_en': str(_('We recommend setting category limits — it will help you control your spending.')),
                })
        else:
            insights.append({
                'icon': 'graph-up', 'level': 'info',
                'text_ky': str(_('Жакшы башталыш! Дагы %(n)s транзакция кошуңуз — аналитика так болот.') % {'n': max(0, 10 - total_transactions)}),
                'text_ru': str(_('Хорошее начало! Добавьте ещё %(n)s транзакций — аналитика станет точнее.') % {'n': max(0, 10 - total_transactions)}),
                'text_en': str(_('Great start! Add %(n)s more transactions — analytics will become more accurate.') % {'n': max(0, 10 - total_transactions)}),
            })
            if total_income == 0:
                insights.append({
                    'icon': 'arrow-down-circle-fill', 'level': 'warning',
                    'text_ky': str(_('Кирешелериңизди да кошуңуз — ошондо толук сүрөт көрүнөт.')),
                    'text_ru': str(_('Добавьте также доходы — тогда будет видна полная картина.')),
                    'text_en': str(_('Also add your income — then you will see the full picture.')),
                })
            elif total_expense == 0:
                insights.append({
                    'icon': 'arrow-up-circle-fill', 'level': 'info',
                    'text_ky': str(_('Чыгымдарыңызды жазып баштаңыз — канча сарптаганыңызды байкап туруңуз.')),
                    'text_ru': str(_('Начните записывать расходы — следите за тем, сколько тратите.')),
                    'text_en': str(_('Start recording your expenses — track how much you spend.')),
                })
        return insights[:3]

    # ── Опытный пользователь ─────────────────────────────────

    if total_expense > total_income and total_income > 0:
        overspend = total_expense - total_income
        insights.append({
            'icon': 'exclamation-triangle-fill', 'level': 'danger',
            'text_ky': str(_('Бул мезгилде чыгымдар кирешеден %(amount)s сомго ашып кетти. Чыгымдарды кайра карап чыгуу жакшы болот.') % {'amount': f'{overspend:,.0f}'}),
            'text_ru': str(_('В этом периоде расходы превысили доходы на %(amount)s сом. Стоит пересмотреть траты.') % {'amount': f'{overspend:,.0f}'}),
            'text_en': str(_('This period expenses exceeded income by %(amount)s som. Consider reviewing your spending.') % {'amount': f'{overspend:,.0f}'}),
        })

    if expense_delta_pct is not None and expense_delta_pct > 20 and len(insights) < 3:
        insights.append({
            'icon': 'arrow-up-circle-fill', 'level': 'warning',
            'text_ky': str(_('Чыгымдар мурунку мезгилге салыштырганда %(pct)s%% өстү. Эмнеге мынча көп чыгым болду?') % {'pct': abs(expense_delta_pct)}),
            'text_ru': str(_('Расходы выросли на %(pct)s%% по сравнению с прошлым периодом. Что повлияло на рост?') % {'pct': abs(expense_delta_pct)}),
            'text_en': str(_('Expenses grew by %(pct)s%% compared to the previous period. What drove the increase?') % {'pct': abs(expense_delta_pct)}),
        })
    elif expense_delta_pct is not None and expense_delta_pct < -10 and len(insights) < 3:
        insights.append({
            'icon': 'arrow-down-circle-fill', 'level': 'success',
            'text_ky': str(_('Сонун! Чыгымдар мурунку мезгилге салыштырганда %(pct)s%% кемиди. Ушундай улантыңыз!') % {'pct': abs(expense_delta_pct)}),
            'text_ru': str(_('Отлично! Расходы снизились на %(pct)s%% по сравнению с прошлым периодом. Так держать!') % {'pct': abs(expense_delta_pct)}),
            'text_en': str(_('Great job! Expenses dropped by %(pct)s%% compared to the previous period. Keep it up!') % {'pct': abs(expense_delta_pct)}),
        })

    if savings_pct is not None and savings_pct >= 20 and len(insights) < 3:
        insights.append({
            'icon': 'piggy-bank-fill', 'level': 'success',
            'text_ky': str(_('Кирешенин %(pct)s%% үнөмдөлдү — бул абдан жакшы көрсөткүч!') % {'pct': savings_pct}),
            'text_ru': str(_('%(pct)s%% дохода сохранено — это отличный показатель!') % {'pct': savings_pct}),
            'text_en': str(_('%(pct)s%% of income saved — thats an excellent result!') % {'pct': savings_pct}),
        })

    if expense_by_category and len(insights) < 3:
        top_cat = expense_by_category[0]
        if top_cat['share_pct'] > 50:
            insights.append({
                'icon': 'pie-chart-fill', 'level': 'info',
                'text_ky': str(_('«%(cat)s» категориясы бардык чыгымдардын %(pct)s%%ин түзөт. Диверсификация жөнүндө ойлонуп көрүңүз.') % {'cat': top_cat['display_name'], 'pct': top_cat['share_pct']}),
                'text_ru': str(_('Категория «%(cat)s» составляет %(pct)s%% всех расходов. Стоит задуматься о диверсификации.') % {'cat': top_cat['display_name'], 'pct': top_cat['share_pct']}),
                'text_en': str(_('Category «%(cat)s» makes up %(pct)s%% of all expenses. Consider diversifying your spending.') % {'cat': top_cat['display_name'], 'pct': top_cat['share_pct']}),
            })

    if period_days >= 30 and active_days < period_days // 3 and len(insights) < 3:
        insights.append({
            'icon': 'calendar-x', 'level': 'info',
            'text_ky': str(_('Бул мезгилде маалымат %(days)s күн гана киргизилди. Күнүмдүк жазуу аналитиканы так кылат.') % {'days': active_days}),
            'text_ru': str(_('За этот период данные внесены только за %(days)s дней. Ежедневные записи сделают аналитику точнее.') % {'days': active_days}),
            'text_en': str(_('Data was entered for only %(days)s days this period. Daily tracking makes analytics more accurate.') % {'days': active_days}),
        })

    if total_income == 0 and total_expense > 0 and len(insights) < 3:
        insights.append({
            'icon': 'info-circle-fill', 'level': 'warning',
            'text_ky': str(_('Бул мезгилде киреше катталган эмес. Кирешелерди кошуп, толук сүрөттү көрүңүз.')),
            'text_ru': str(_('За этот период не зафиксировано доходов. Добавьте доходы, чтобы видеть полную картину.')),
            'text_en': str(_('No income recorded this period. Add income entries to see the full picture.')),
        })

    if len(insights) < 3 and user and total_expense > 0:
        today = date.today()
        month_start = today.replace(day=1)
        if not CategoryLimit.objects.filter(owner=user, month=month_start).exists():
            insights.append({
                'icon': 'speedometer2', 'level': 'info',
                'text_ky': str(_('Категорияларга лимит коюп, чыгымдарыңызды контролдой аласыз. Категориялар бетине өтүңүз.')),
                'text_ru': str(_('Установите лимиты по категориям — это поможет контролировать расходы. Перейдите в раздел Категории.')),
                'text_en': str(_('Set category limits to control your spending. Go to the Categories section.')),
            })

    return insights[:3]
