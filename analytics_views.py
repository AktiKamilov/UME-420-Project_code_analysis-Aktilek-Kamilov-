from collections import defaultdict
from datetime import date, timedelta

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render, redirect
from django.contrib import messages
from django.utils.translation import gettext_lazy as _

from .utils import (
    get_analytics_data,
    SAVINGS_CODES,
    predict_next_month,
    is_prediction_ready,
)
from .models import Income, Expense


# ─────────────────────────────────────────────────────────
# Конфиги периодов для аналитики
# ─────────────────────────────────────────────────────────

# dashboard chart periods: key -> (days, label)
CHART_PERIOD_CONFIG = {
    '1':   (1,   lambda: _("Бүгүн")),
    '7':   (7,   lambda: _("Жума")),
    '30':  (30,  lambda: _("Ай")),
    '90':  (90,  lambda: _("3 ай")),
    '180': (180, lambda: _("6 ай")),
}
CHART_PERIOD_DEFAULT = '180'

# analytics periods: key -> (days, label)
ANALYTICS_PERIOD_CONFIG = {
    '7':   (7,   lambda: _("7 күн")),
    '30':  (30,  lambda: _("30 күн")),
    '90':  (90,  lambda: _("90 күн")),
    '365': (365, lambda: _("1 жыл")),
}
ANALYTICS_PERIOD_DEFAULT = '30'


@login_required
def analytics(request):
    """Детальная аналитика с фильтрами по периодам"""
    today = date.today()

    period = request.GET.get('period', '30')
    period_days, _label_fn = ANALYTICS_PERIOD_CONFIG.get(
        period, ANALYTICS_PERIOD_CONFIG[ANALYTICS_PERIOD_DEFAULT]
    )
    period_name = _label_fn()
    start_date = today - timedelta(days=period_days)

    analytics_data = get_analytics_data(request.user, start_date, today, period_days)

    # Рекордные транзакции
    max_expense = Expense.objects.filter(
        owner=request.user,
        date__gte=start_date,
        date__lte=today,
    ).exclude(category__code__in=SAVINGS_CODES).order_by('-amount').first()

    max_income = Income.objects.filter(
        owner=request.user,
        date__gte=start_date,
        date__lte=today,
    ).exclude(category__code__in=SAVINGS_CODES).order_by('-amount').first()

    # Динамика по дням (для графика)
    expenses_qs = Expense.objects.filter(
        owner=request.user, date__gte=start_date, date__lte=today,
    ).exclude(category__code__in=SAVINGS_CODES)

    incomes_qs = Income.objects.filter(
        owner=request.user, date__gte=start_date, date__lte=today,
    ).exclude(category__code__in=SAVINGS_CODES)

    expense_by_date = defaultdict(float)
    income_by_date = defaultdict(float)

    for e in expenses_qs.values('date', 'amount'):
        expense_by_date[e['date']] += float(e['amount'])
    for i in incomes_qs.values('date', 'amount'):
        income_by_date[i['date']] += float(i['amount'])

    all_dates = sorted(set(expense_by_date.keys()) | set(income_by_date.keys()))
    daily_expenses = [{'day': dt, 'total': expense_by_date.get(dt, 0)} for dt in all_dates]
    daily_incomes  = [{'day': dt, 'total': income_by_date.get(dt, 0)} for dt in all_dates]

    context = {
        'period':              period,
        'period_name':         period_name,
        'start_date':          start_date,
        'today':               today,
        'total_income':        analytics_data['total_income'],
        'total_expense':       analytics_data['total_expense'],
        'balance':             analytics_data['balance'],
        'avg_daily_expense':   analytics_data['avg_daily_expense'],
        'avg_daily_income':    analytics_data['avg_daily_income'],
        'active_days':         analytics_data['active_days'],
        'savings_pct':         analytics_data['savings_pct'],
        'income_count':        analytics_data['income_count'],
        'expense_count':       analytics_data['expense_count'],
        'prev_income':         analytics_data['prev_income'],
        'prev_expense':        analytics_data['prev_expense'],
        'income_delta_pct':    analytics_data['income_delta_pct'],
        'expense_delta_pct':   analytics_data['expense_delta_pct'],
        'expense_by_category': analytics_data['expense_by_category'],
        'income_by_category':  analytics_data['income_by_category'],
        'top_weekdays':        analytics_data['top_weekdays'],
        'insights':            analytics_data['insights'],
        'max_expense':         max_expense,
        'max_income':          max_income,
        'daily_expenses':      daily_expenses,
        'daily_incomes':       daily_incomes,
    }

    return render(request, 'finance/analytics.html', context)


@login_required
def export_excel(request):
    """Экспорт данных пользователя в Excel."""
    from .excel_export import build_excel_response
    response = build_excel_response(request.user)
    if response is None:
        messages.error(request, _('Excel экспорт азырынча жеткиликтүү эмес.'))
        return redirect('finance:analytics')
    return response


@login_required
def chart_data_ajax(request):
    """AJAX endpoint для данных графика на дашборде"""
    if request.method != 'GET':
        return JsonResponse({'error': 'only_get'}, status=400)

    today = date.today()
    period = request.GET.get('period', CHART_PERIOD_DEFAULT)
    days, _label_fn = CHART_PERIOD_CONFIG.get(period, CHART_PERIOD_CONFIG[CHART_PERIOD_DEFAULT])
    period_name = _label_fn()
    start_date = today - timedelta(days=days)

    period_expenses = Expense.objects.filter(
        owner=request.user,
        date__gte=start_date,
        date__lte=today,
    ).values('date', 'amount')

    period_incomes = Income.objects.filter(
        owner=request.user,
        date__gte=start_date,
        date__lte=today,
    ).values('date', 'amount')

    expense_by_date = defaultdict(float)
    income_by_date = defaultdict(float)

    for exp in period_expenses:
        expense_by_date[exp['date']] += float(exp['amount'])
    for inc in period_incomes:
        income_by_date[inc['date']] += float(inc['amount'])

    all_dates = set(expense_by_date.keys()) | set(income_by_date.keys())
    chart_data = []

    if period in ['1', '7', '30']:
        for dt in sorted(all_dates):
            chart_data.append({
                'label':   dt.strftime('%d.%m'),
                'expense': expense_by_date.get(dt, 0),
                'income':  income_by_date.get(dt, 0),
            })
    else:
        month_names_ky = {
            1: str(_('Үчтүн')), 2: str(_('Бирдин')), 3: str(_('Жалган')), 4: str(_('Чындын')),
            5: str(_('Бугу')), 6: str(_('Кулжа')), 7: str(_('Теке')), 8: str(_('Баш оона')),
            9: str(_('Аяк оона')), 10: str(_('Тогуздун')), 11: str(_('Жетинин')), 12: str(_('Бештин')),
        }

        expense_by_month = defaultdict(float)
        income_by_month = defaultdict(float)

        for dt, amount in expense_by_date.items():
            expense_by_month[dt.replace(day=1)] += amount
        for dt, amount in income_by_date.items():
            income_by_month[dt.replace(day=1)] += amount

        all_months = set(expense_by_month.keys()) | set(income_by_month.keys())

        for month in sorted(all_months):
            chart_data.append({
                'label':   month_names_ky.get(month.month, month.strftime('%m')),
                'expense': expense_by_month.get(month, 0),
                'income':  income_by_month.get(month, 0),
            })

    return JsonResponse({
        'success':     True,
        'period_name': period_name,
        'data':        chart_data,
    })


@login_required
def savings_analyze_ajax(request):
    """
    AJAX endpoint для анализа цели накопления в реальном времени.
    Вызывается при вводе суммы/даты в форме создания.
    """
    from decimal import Decimal, InvalidOperation
    from .utils import analyze_savings_goal

    if request.method != 'GET':
        return JsonResponse({'error': 'only_get'}, status=400)

    amount_str = request.GET.get('amount', '0')
    deadline_str = request.GET.get('deadline', '')

    try:
        amount = Decimal(amount_str)
        if amount <= 0:
            return JsonResponse({'error': 'invalid_amount'})
    except InvalidOperation:
        return JsonResponse({'error': 'invalid_amount'})

    if not deadline_str:
        return JsonResponse({'error': 'no_deadline'})

    try:
        deadline = date.fromisoformat(deadline_str)
        if deadline <= date.today():
            return JsonResponse({'error': 'past_deadline'})
    except ValueError:
        return JsonResponse({'error': 'invalid_deadline'})

    analysis = analyze_savings_goal(request.user, amount, deadline)

    from django.utils.translation import get_language
    lang = (get_language() or 'ky').split('-')[0]
    if lang == 'ru':
        message = analysis.get('message_ru', analysis['message'])
    elif lang == 'en':
        message = analysis.get('message_en', analysis['message'])
    else:
        message = analysis.get('message_ky', analysis['message'])

    return JsonResponse({
        'realistic_level':  analysis['realistic_level'],
        'is_realistic':     analysis['is_realistic'],
        'monthly_needed':   float(analysis['monthly_needed']),
        'avg_free_balance': float(analysis['avg_free_balance']),
        'load_percent':     analysis['load_percent'],
        'predicted_months': analysis['predicted_months'],
        'message':          message,
        'confidence':       analysis.get('confidence', ''),
    })
