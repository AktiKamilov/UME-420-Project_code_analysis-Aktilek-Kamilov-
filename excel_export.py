"""
finance/excel_export.py

Генерация Excel-отчёта с данными пользователя.
5 листов: Чыгымдар, Кирешелер, Топтоо, Категориялар, Жыйынтык.

Использование в views.py:
    from .excel_export import build_excel_response
    return build_excel_response(request.user)
"""

from datetime import date
from decimal import Decimal

from django.http import HttpResponse
from django.utils.translation import gettext_lazy as _

from .domain_i18n import get_system_category_definition
from .models import Income, Expense, SavingsTransaction
from .utils import SAVINGS_CODES, get_monthly_stats


def build_excel_response(user):
    """
    Строит HttpResponse с Excel-файлом для данного пользователя.
    Вызывается из export_excel view.
    """
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        return None  # caller проверяет None и показывает ошибку

    from django.db.models import Sum, Count

    today = date.today()

    # ── Стили ───────────────────────────────────────────────
    hdr_font      = Font(bold=True, color="FFFFFF", size=10)
    bold_font     = Font(bold=True)
    bold_lg_font  = Font(bold=True, size=12)  # noqa: F841
    total_font    = Font(bold=True, size=11)
    center        = Alignment(horizontal='center', vertical='center', wrap_text=True)
    left          = Alignment(horizontal='left',   vertical='center')
    right_align   = Alignment(horizontal='right',  vertical='center')

    fill_expense  = PatternFill(start_color="DC3545", end_color="DC3545", fill_type="solid")
    fill_income   = PatternFill(start_color="198754", end_color="198754", fill_type="solid")
    fill_savings  = PatternFill(start_color="6F42C1", end_color="6F42C1", fill_type="solid")
    fill_cat      = PatternFill(start_color="0D6EFD", end_color="0D6EFD", fill_type="solid")
    fill_summary  = PatternFill(start_color="1A237E", end_color="1A237E", fill_type="solid")
    fill_total    = PatternFill(start_color="F8F9FA", end_color="F8F9FA", fill_type="solid")
    fill_pos      = PatternFill(start_color="D1E7DD", end_color="D1E7DD", fill_type="solid")
    fill_neg      = PatternFill(start_color="F8D7DA", end_color="F8D7DA", fill_type="solid")

    def _style_header_row(ws, fill, col_count):
        for col in range(1, col_count + 1):
            cell = ws.cell(row=1, column=col)
            cell.font      = hdr_font
            cell.fill      = fill
            cell.alignment = center
        ws.row_dimensions[1].height = 22

    def _set_col_widths(ws, widths):
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w

    def _append_total_row(ws, label, amount, col_count=4, amount_col=2):
        ws.append([])
        row_data = [''] * col_count
        row_data[0] = label
        row_data[amount_col - 1] = float(amount)
        ws.append(row_data)
        r = ws.max_row
        for c in range(1, col_count + 1):
            ws.cell(r, c).fill = fill_total
        ws.cell(r, 1).font = total_font
        ws.cell(r, amount_col).font = total_font

    def _cat_display(category):
        defn = get_system_category_definition(getattr(category, 'code', '') or '')
        return str(defn.name) if defn else category.name

    wb = Workbook()

    # ════════════════════════════════════════════════════════
    # ЛИСТ 1: ЧЫГЫМДАР
    # ════════════════════════════════════════════════════════
    ws_exp = wb.active
    ws_exp.title = str(_('Чыгымдар'))
    headers_exp = [
        str(_('Күнү')), str(_('Сумма (KGS)')), str(_('Категория')),
        str(_('Эсеп')), str(_('Комментарий')),
    ]
    ws_exp.append(headers_exp)
    _style_header_row(ws_exp, fill_expense, len(headers_exp))

    all_expenses = Expense.objects.filter(
        owner=user,
    ).exclude(
        category__code__in=SAVINGS_CODES,
    ).select_related('category', 'account').order_by('-date', '-created_at')

    total_expense = Decimal('0.00')
    for exp in all_expenses:
        ws_exp.append([
            exp.date.strftime('%d.%m.%Y'),
            float(exp.amount),
            _cat_display(exp.category),
            exp.account.name if exp.account else '—',
            exp.comment or '',
        ])
        total_expense += exp.amount
        r = ws_exp.max_row
        ws_exp.cell(r, 1).alignment = center
        ws_exp.cell(r, 2).alignment = right_align
        ws_exp.cell(r, 2).number_format = '#,##0.00'

    _append_total_row(ws_exp, str(_('ЖАЛПЫ:')), total_expense, col_count=5, amount_col=2)
    _set_col_widths(ws_exp, [12, 15, 22, 18, 40])

    # ════════════════════════════════════════════════════════
    # ЛИСТ 2: КИРЕШЕЛЕР
    # ════════════════════════════════════════════════════════
    ws_inc = wb.create_sheet(str(_('Кирешелер')))
    headers_inc = [
        str(_('Күнү')), str(_('Сумма (KGS)')), str(_('Категория')),
        str(_('Эсеп')), str(_('Түшүндүрмө')),
    ]
    ws_inc.append(headers_inc)
    _style_header_row(ws_inc, fill_income, len(headers_inc))

    all_incomes = Income.objects.filter(
        owner=user,
    ).exclude(
        category__code__in=SAVINGS_CODES,
    ).select_related('category', 'account').order_by('-date', '-created_at')

    total_income = Decimal('0.00')
    for inc in all_incomes:
        ws_inc.append([
            inc.date.strftime('%d.%m.%Y'),
            float(inc.amount),
            _cat_display(inc.category),
            inc.account.name if inc.account else '—',
            inc.description or '',
        ])
        total_income += inc.amount
        r = ws_inc.max_row
        ws_inc.cell(r, 1).alignment = center
        ws_inc.cell(r, 2).alignment = right_align
        ws_inc.cell(r, 2).number_format = '#,##0.00'

    _append_total_row(ws_inc, str(_('ЖАЛПЫ:')), total_income, col_count=5, amount_col=2)
    _set_col_widths(ws_inc, [12, 15, 22, 18, 40])

    # ════════════════════════════════════════════════════════
    # ЛИСТ 3: ТОПТОО
    # ════════════════════════════════════════════════════════
    ws_sav = wb.create_sheet(str(_('Топтоо')))
    headers_sav = [
        str(_('Күнү')), str(_('Максат')), str(_('Түрү')),
        str(_('Сумма (KGS)')), str(_('Эсеп')), str(_('Комментарий')),
    ]
    ws_sav.append(headers_sav)
    _style_header_row(ws_sav, fill_savings, len(headers_sav))

    all_savings_tx = SavingsTransaction.objects.filter(
        goal__owner=user,
    ).select_related('goal', 'expense__account', 'income__account').order_by('-created_at')

    total_deposited = Decimal('0.00')
    total_withdrawn = Decimal('0.00')

    for stx in all_savings_tx:
        kind_label = str(_('Толтуруу')) if stx.kind == 'deposit' else str(_('Чыгаруу'))
        account_obj = None
        if stx.kind == 'deposit' and stx.expense:
            account_obj = stx.expense.account
        elif stx.kind == 'withdraw' and stx.income:
            account_obj = stx.income.account
        ws_sav.append([
            stx.created_at.strftime('%d.%m.%Y'),
            stx.goal.name,
            kind_label,
            float(stx.amount),
            account_obj.name if account_obj else '—',
            stx.comment or '',
        ])
        r = ws_sav.max_row
        ws_sav.cell(r, 1).alignment = center
        ws_sav.cell(r, 4).alignment = right_align
        ws_sav.cell(r, 4).number_format = '#,##0.00'
        if stx.kind == 'deposit':
            total_deposited += stx.amount
        else:
            total_withdrawn += stx.amount

    ws_sav.append([])
    ws_sav.append([str(_('Жалпы толтуруу:')), '', '', float(total_deposited), '', ''])
    ws_sav.append([str(_('Жалпы чыгаруу:')),  '', '', float(total_withdrawn), '', ''])
    for r_offset in [0, 1]:
        r = ws_sav.max_row - r_offset
        ws_sav.cell(r, 1).font = bold_font
        ws_sav.cell(r, 4).font = bold_font
        for c in range(1, 7):
            ws_sav.cell(r, c).fill = fill_total
    _set_col_widths(ws_sav, [12, 25, 14, 15, 18, 35])

    # ════════════════════════════════════════════════════════
    # ЛИСТ 4: КАТЕГОРИЯЛАР
    # ════════════════════════════════════════════════════════
    ws_cat = wb.create_sheet(str(_('Категориялар')))
    headers_cat = [
        str(_('Категория')), str(_('Транзакциялар')),
        str(_('Жалпы (KGS)')), str(_('Үлүшү (%)')),
    ]
    ws_cat.append(headers_cat)
    _style_header_row(ws_cat, fill_cat, len(headers_cat))

    cat_summary = (
        Expense.objects.filter(owner=user)
        .exclude(category__code__in=SAVINGS_CODES)
        .values('category__name', 'category__code', 'category__id')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')
    )
    grand_total = (
        Expense.objects.filter(owner=user)
        .exclude(category__code__in=SAVINGS_CODES)
        .aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    )

    for row in cat_summary:
        defn = get_system_category_definition(row.get('category__code', '') or '')
        display = str(defn.name) if defn else row['category__name']
        share = round(float(row['total'] / grand_total * 100), 1) if grand_total > 0 else 0
        ws_cat.append([display, row['count'], float(row['total']), share])
        r = ws_cat.max_row
        ws_cat.cell(r, 3).number_format = '#,##0.00'
        ws_cat.cell(r, 4).number_format = '0.0"%"'
        ws_cat.cell(r, 3).alignment = right_align
        ws_cat.cell(r, 4).alignment = right_align

    ws_cat.append([])
    ws_cat.append([str(_('── Кирешелер боюнча ──')), '', '', ''])
    ws_cat.cell(ws_cat.max_row, 1).font = bold_font

    income_cat_summary = (
        Income.objects.filter(owner=user)
        .exclude(category__code__in=SAVINGS_CODES)
        .values('category__name', 'category__code', 'category__id')
        .annotate(total=Sum('amount'), count=Count('id'))
        .order_by('-total')
    )
    grand_income = (
        Income.objects.filter(owner=user)
        .exclude(category__code__in=SAVINGS_CODES)
        .aggregate(s=Sum('amount'))['s'] or Decimal('0.00')
    )

    for row in income_cat_summary:
        defn = get_system_category_definition(row.get('category__code', '') or '')
        display = str(defn.name) if defn else row['category__name']
        share = round(float(row['total'] / grand_income * 100), 1) if grand_income > 0 else 0
        ws_cat.append([display, row['count'], float(row['total']), share])
        r = ws_cat.max_row
        ws_cat.cell(r, 3).number_format = '#,##0.00'
        ws_cat.cell(r, 4).number_format = '0.0"%"'
        ws_cat.cell(r, 3).alignment = right_align
        ws_cat.cell(r, 4).alignment = right_align
    _set_col_widths(ws_cat, [25, 16, 18, 14])

    # ════════════════════════════════════════════════════════
    # ЛИСТ 5: ЖЫЙЫНТЫК
    # ════════════════════════════════════════════════════════
    ws_sum = wb.create_sheet(str(_('Жыйынтык')))
    ws_sum.merge_cells('A1:E1')
    ws_sum['A1'] = str(_('ЖЫЛДЫК ОТЧЁТ'))
    ws_sum['A1'].font = Font(bold=True, size=14, color='FFFFFF')
    ws_sum['A1'].fill = fill_summary
    ws_sum['A1'].alignment = center
    ws_sum.row_dimensions[1].height = 28
    ws_sum.append([])

    headers_sum = [
        str(_('Ай')), str(_('Киреше (KGS)')), str(_('Чыгым (KGS)')),
        str(_('Калдык (KGS)')), str(_('Үнөм (%)')),
    ]
    ws_sum.append(headers_sum)
    for col in range(1, 6):
        ws_sum.cell(3, col).font = hdr_font
        ws_sum.cell(3, col).fill = fill_summary
        ws_sum.cell(3, col).alignment = center
    ws_sum.row_dimensions[3].height = 22

    monthly_stats = get_monthly_stats(user, months=12, completed_only=False)

    MONTH_NAMES_KY = {
        1:'Январь', 2:'Февраль', 3:'Март', 4:'Апрель',
        5:'Май', 6:'Июнь', 7:'Июль', 8:'Август',
        9:'Сентябрь', 10:'Октябрь', 11:'Ноябрь', 12:'Декабрь'
    }

    grand_inc = Decimal('0.00')
    grand_exp = Decimal('0.00')

    for s in monthly_stats:
        month_label = f"{MONTH_NAMES_KY[s['month'].month]} {s['month'].year}"
        inc = s['income']
        exp = s['expense']
        bal = inc - exp
        sav_pct = round(float(bal / inc * 100), 1) if inc > 0 else 0
        grand_inc += inc
        grand_exp += exp
        ws_sum.append([month_label, float(inc), float(exp), float(bal), sav_pct])
        r = ws_sum.max_row
        ws_sum.cell(r, 1).alignment = left
        for c in range(2, 5):
            ws_sum.cell(r, c).number_format = '#,##0.00'
            ws_sum.cell(r, c).alignment = right_align
        ws_sum.cell(r, 5).number_format = '0.0"%"'
        ws_sum.cell(r, 5).alignment = right_align
        row_fill = fill_pos if bal >= 0 else fill_neg
        for c in range(1, 6):
            ws_sum.cell(r, c).fill = row_fill

    ws_sum.append([])
    grand_bal = grand_inc - grand_exp
    grand_pct = round(float(grand_bal / grand_inc * 100), 1) if grand_inc > 0 else 0
    ws_sum.append([
        str(_('ЖАЛПЫ:')), float(grand_inc), float(grand_exp), float(grand_bal), grand_pct,
    ])
    r = ws_sum.max_row
    for c in range(1, 6):
        ws_sum.cell(r, c).fill = fill_total
        ws_sum.cell(r, c).font = total_font
    for c in range(2, 5):
        ws_sum.cell(r, c).number_format = '#,##0.00'
    ws_sum.cell(r, 5).number_format = '0.0"%"'
    _set_col_widths(ws_sum, [18, 18, 18, 18, 12])

    # ── Отдаём файл ─────────────────────────────────────────
    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    filename = f"budget_{user.username}_{today.strftime('%Y_%m_%d')}.xlsx"
    response['Content-Disposition'] = f'attachment; filename={filename}'
    wb.save(response)
    return response