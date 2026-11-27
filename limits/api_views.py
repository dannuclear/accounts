from datetime import datetime

from rest_framework import mixins, viewsets
from rest_framework.exceptions import ValidationError
from django.db.models import (
    Avg,
    Case,
    CharField,
    Count,
    DateField,
    DecimalField,
    Exists,
    ExpressionWrapper,
    F,
    Max,
    Min,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
)
from django.contrib.postgres.aggregates import StringAgg

from guide.filters import StatusFilter
from limits.filters import AcquisitionMethodFilter
from main.helpers import is_user_in_group
from .models import PurchaseJustification, PurchaseJustificationContractor, PurchaseLimit
from django.db.models.functions import TruncMonth, TruncQuarter, TruncYear
from django.db.models.functions import Coalesce
from django.db.models.functions import Concat

from limits.serializer import PurchaseJustificationSerializer, PurchaseLimitSerializer, PurchaseRegistryItemSerializer
from main.filters import EmployeeNumberDivisionFilter, UniversalPeriodFilter
from prepayment.models import AdvanceReportItem


class PurchaseJustificationViewSet(viewsets.ModelViewSet):
    queryset = PurchaseJustification.objects.select_related(
        'employee', 'status'
    ).annotate(
        contractor_names=StringAgg(
            'contractors__contractor__short_name',
            delimiter=', ',
            distinct=True,
        ),
        employee_name=Concat(
            Value('('), F('employee__empOrgNo'), Value(') '),
            F('employee__pfnSurname'), Value(' '),
            F('employee__pfnName'), Value(' '),
            F('employee__pfnPatronymic'),
            output_field=CharField()
        ),
        status_name=F('status__name'),
        div_num=F('employee__divNo'),
        total_amount=Sum('contractors__amount'),
        purchase_date_min=Min('contractors__purchase_date'),
        purchase_date_max=Max('contractors__purchase_date'),
        request_count=Count('request'),
    ).order_by('-created_at')

    emp_num_field = 'employee__empOrgNo'
    emp_div_field = 'employee__divNo'
    serializer_class = PurchaseJustificationSerializer
    filter_backends = [EmployeeNumberDivisionFilter, StatusFilter, UniversalPeriodFilter,
                       AcquisitionMethodFilter, *viewsets.ModelViewSet.filter_backends]

    def filter_queryset(self, queryset):
        if is_user_in_group(self.request.user, ['Администратор', 'Нормоконтроль']) or self.request.user.is_superuser:
            self.emp_num_bypass = True
        elif is_user_in_group(self.request.user, ['Руководитель']):
            self.emp_scope = 'division'
        elif self.request.user.has_perm('limits.view_075') or self.request.user.has_perm('limits.edit_075'):
            self.emp_num_bypass = True
            self.acquisition_method = 'through_075'
        elif self.request.user.has_perm('limits.view_own'):
            pass
        else:
            return queryset.none()

        return super().filter_queryset(queryset)


class PurchaseLimitViewSet(viewsets.ModelViewSet):
    serializer_class = PurchaseLimitSerializer

    def get_queryset(self):
        date_param = self.request.query_params.get('date')

        if not date_param:
            return PurchaseLimit.objects.all().order_by('-effective_date')

        target_date = datetime.strptime(date_param, '%d.%m.%Y').date()

        latest_per_group = (
            PurchaseLimit.objects
            .filter(
                method=OuterRef('method'),
                period=OuterRef('period'),
                effective_date__lte=target_date,
            )
            .order_by('-effective_date')
            .values('effective_date')[:1]
        )

        return (
            PurchaseLimit.objects
            .filter(effective_date=Subquery(latest_per_group))
            .order_by('method', 'period')
        )


GROUPING_TRUNC = {
    'month': TruncMonth,
    'quarter': TruncQuarter,
    'year': TruncYear,
}


def actual_purchase_amount_subquery(method=None):
    queryset = (
        AdvanceReportItem.objects
        .filter(
            prepayment__request__purchase_justification_id=OuterRef('justification_id'),
            contractor_id=OuterRef('contractor_id'),
            expenseSumRub__isnull=False,
        )
    )
    if method is not None:
        queryset = queryset.filter(purchase_method=method)

    return (
        queryset
        .order_by()
        .values('contractor_id')
        .annotate(amount=Sum('expenseSumRub'))
        .values('amount')[:1]
    )


def period_limit_aggregate(grouping, method):
    limit_period = (
        PurchaseLimit.Period.YEAR
        if grouping == 'year'
        else PurchaseLimit.Period.QUARTER
    )
    limit_subquery = (
        PurchaseLimit.objects
        .filter(
            method=method,
            period=limit_period,
            effective_date__lte=OuterRef('purchase_date'),
        )
        .order_by('-effective_date')
        .values('amount')[:1]
    )
    limit_for_purchase = Subquery(limit_subquery, output_field=DecimalField())
    if grouping == 'month':
        limit_for_purchase = ExpressionWrapper(
            limit_for_purchase / Value(3),
            output_field=DecimalField(max_digits=14, decimal_places=2),
        )
    return Avg(limit_for_purchase)


class PurchaseRegistryViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = PurchaseRegistryItemSerializer

    def get_queryset(self):
        request = self.request
        year = request.query_params.get('year')
        grouping = request.query_params.get('grouping', 'month')
        month_from = request.query_params.get('monthFrom')
        month_to = request.query_params.get('monthTo')
        limit_filter = request.query_params.get('limit')
        purchase_method = request.query_params.get('purchase_method') or PurchaseLimit.Method.ALL
        if purchase_method not in PurchaseLimit.Method.values:
            raise ValidationError({'purchase_method': 'Unsupported purchase method.'})

        queryset = PurchaseJustificationContractor.objects.exclude(purchase_date__isnull=True)

        if year:
            queryset = queryset.filter(purchase_date__year=year)
        if month_from:
            queryset = queryset.filter(purchase_date__month__gte=month_from)
        if month_to:
            queryset = queryset.filter(purchase_date__month__lte=month_to)

        trunc_func = GROUPING_TRUNC.get(grouping, TruncMonth)
        limit_period = (
            PurchaseLimit.Period.YEAR
            if grouping == 'year'
            else PurchaseLimit.Period.QUARTER
        )

        actual_method = None if purchase_method == PurchaseLimit.Method.ALL else purchase_method
        actual_amount = Subquery(
            actual_purchase_amount_subquery(actual_method),
            output_field=DecimalField(),
        )
        has_actual_expenses = AdvanceReportItem.objects.filter(
            prepayment__request__purchase_justification_id=OuterRef('justification_id'),
            contractor_id=OuterRef('contractor_id'),
            expenseSumRub__isnull=False,
        )
        
        plan_amount = Case(
            When(
                condition=~Exists(has_actual_expenses),
                then=F('amount'),
            ),
            default=Value(0, output_field=DecimalField()),
            output_field=DecimalField(),
        )

        queryset = (
            queryset
            .annotate(
                period=trunc_func(
                    'purchase_date',
                    output_field=DateField()
                ),
            )
            .annotate(
                actual_per_position=actual_amount,
                planned_per_position=plan_amount,
            )
            .values(
                'contractor_id',
                'contractor__short_name',
                'contractor__inn',
                'period',
            )
            .annotate(
                actual_amount=Sum('actual_per_position'),
                planned_amount=Sum('planned_per_position'),
                count=Count('id'),
                limit=period_limit_aggregate(grouping, purchase_method),
            )
            .annotate(
                amount=(
                    Coalesce(
                        'actual_amount',
                        Value(0, output_field=DecimalField()),
                        output_field=DecimalField(),
                    )
                    + Coalesce(
                        'planned_amount',
                        Value(0, output_field=DecimalField()),
                        output_field=DecimalField(),
                    )
                ),
            )
            .order_by(
                'contractor__short_name',
                'period'
            )
        )

        if limit_filter:
            exceeded = Q(
                limit__isnull=False,
                amount__gt=F('limit'),
            )
            if limit_filter == 'exceeded':
                queryset = queryset.filter(exceeded)

            elif limit_filter == 'not_exceeded':
                queryset = queryset.filter(
                    Q(limit__isnull=False) & ~exceeded
                )

        return queryset

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context['grouping'] = self.request.query_params.get('grouping', 'month')
        return context
