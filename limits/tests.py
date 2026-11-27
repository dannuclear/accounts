from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from django.test import TestCase
from django.utils import timezone

from guide.models import Contractor, Document, ImprestAccount, Status
from integration.models import Employee
from limits.api_views import PurchaseRegistryViewSet
from limits.models import (
    AcquisitionMethod,
    PurchaseJustification,
    PurchaseJustificationContractor,
    PurchaseLimit,
)
from prepayment.models import AdvanceReportItem, Prepayment
from request.models import Request


class PurchaseRegistryAmountTests(TestCase):
    def setUp(self):
        self.status = Status.objects.create(id=1, name='test')
        self.employee = Employee.objects.create(
            persId=1,
            empOrgNo=1,
            divNo=1,
            pfnSurname='Test',
            pfnName='Employee',
            pfnPatronymic='',
            pqlfName='',
            profName='',
            empChangesDate=date(2020, 1, 1),
        )
        self.contractor = Contractor.objects.create(
            legal_form=Contractor.LegalForm.LEGAL_ENTITY,
            full_name='Test contractor',
            short_name='Test contractor',
        )
        self.document = Document.objects.create(name='test')
        self.imprest_account = ImprestAccount.objects.create(account=1)

    def create_justification(
        self, num, amount, with_report_items, contractor=None, purchase_date=None, purchase_method=None
    ):
        contractor = contractor or self.contractor
        justification = PurchaseJustification.objects.create(
            num=num,
            employee=self.employee,
            status=self.status,
            acquisition_method=AcquisitionMethod.THROUGH_075,
            created_by='test',
            updated_by='test',
        )
        PurchaseJustificationContractor.objects.create(
            justification=justification,
            contractor=contractor,
            name='Test purchase',
            amount=amount,
            purchase_date=purchase_date or date(2026, 3, 15),
        )

        if with_report_items is None:
            return

        request = Request.objects.create(
            num=num,
            createDate=date(2026, 3, 1),
            applicant=self.employee,
            issuedSum=amount,
            type=0,
            createdBy='test',
            createdAt=timezone.now(),
            status=self.status,
            imprestAccount=self.imprest_account,
            purchase_justification=justification,
        )
        prepayment = Prepayment.objects.create(
            document=self.document,
            empNum=self.employee.empOrgNo,
            empFullName='Test Employee',
            createdBy='test',
            createdAt=timezone.now(),
            request=request,
        )
        for expense_sum in with_report_items:
            AdvanceReportItem.objects.create(
                prepayment=prepayment,
                approveDocument=self.document,
                itemType=2,
                contractor=contractor,
                purchase_method=purchase_method,
                expenseSumRub=expense_sum,
            )

    def test_actual_amount_replaces_plan_per_justification_and_adds_other_plans(self):
        self.create_justification(10001, Decimal('1000.00'), [Decimal('600.00'), Decimal('100.00')])
        self.create_justification(10002, Decimal('200.00'), [None])
        self.create_justification(10003, Decimal('300.00'), None)
        PurchaseLimit.objects.create(
            name='Quarterly test limit',
            method=PurchaseLimit.Method.ALL,
            period=PurchaseLimit.Period.QUARTER,
            amount=Decimal('900.00'),
            effective_date=date(2026, 1, 1),
        )
        PurchaseLimit.objects.create(
            name='Updated quarterly test limit',
            method=PurchaseLimit.Method.ALL,
            period=PurchaseLimit.Period.QUARTER,
            amount=Decimal('1200.00'),
            effective_date=date(2026, 3, 10),
        )
        fallback_contractor = Contractor.objects.create(
            legal_form=Contractor.LegalForm.LEGAL_ENTITY,
            full_name='Fallback contractor',
            short_name='Fallback contractor',
            inn='123456789012',
        )
        self.create_justification(10004, Decimal('450.00'), None, contractor=fallback_contractor)

        view = PurchaseRegistryViewSet()
        view.request = SimpleNamespace(query_params={'grouping': 'month'})

        rows = {
            row['contractor_id']: row
            for row in view.get_queryset()
        }

        self.assertEqual(rows[self.contractor.pk]['amount'], Decimal('1200.00'))
        self.assertEqual(rows[self.contractor.pk]['limit'], Decimal('400.00'))
        self.assertEqual(rows[fallback_contractor.pk]['amount'], Decimal('450.00'))
        self.assertEqual(rows[fallback_contractor.pk]['limit'], Decimal('400.00'))

        exceeded_view = PurchaseRegistryViewSet()
        exceeded_view.request = SimpleNamespace(
            query_params={'grouping': 'month', 'limit': 'exceeded'}
        )
        exceeded_contractors = {
            row['contractor_id']
            for row in exceeded_view.get_queryset()
        }
        self.assertEqual(exceeded_contractors, {self.contractor.pk, fallback_contractor.pk})

    def test_year_grouping_returns_one_row_per_contractor_with_year_limit(self):
        self.create_justification(
            10011, Decimal('100.00'), None, purchase_date=date(2026, 3, 15)
        )
        self.create_justification(
            10012, Decimal('200.00'), None, purchase_date=date(2026, 10, 15)
        )
        PurchaseLimit.objects.create(
            name='Yearly test limit',
            method=PurchaseLimit.Method.ALL,
            period=PurchaseLimit.Period.YEAR,
            amount=Decimal('500.00'),
            effective_date=date(2026, 1, 1),
        )

        view = PurchaseRegistryViewSet()
        view.request = SimpleNamespace(
            query_params={'grouping': 'year', 'limit': 'not_exceeded'}
        )

        rows = list(view.get_queryset().filter(contractor_id=self.contractor.pk))

        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0]['period'], date(2026, 1, 1))
        self.assertEqual(rows[0]['amount'], Decimal('300.00'))
        self.assertEqual(rows[0]['limit'], Decimal('500.00'))

    def test_purchase_amounts_and_limits_are_separated_by_method(self):
        self.create_justification(
            10021, Decimal('900.00'), [Decimal('300.00')],
            purchase_method=PurchaseLimit.Method.CASH,
        )
        self.create_justification(
            10022, Decimal('200.00'), [Decimal('50.00')],
            purchase_method=PurchaseLimit.Method.CASHLESS,
        )
        self.create_justification(10023, Decimal('400.00'), None)
        for method, amount in (
            (PurchaseLimit.Method.CASH, Decimal('600.00')),
            (PurchaseLimit.Method.CASHLESS, Decimal('300.00')),
            (PurchaseLimit.Method.ALL, Decimal('3000.00')),
        ):
            PurchaseLimit.objects.create(
                name=f'{method} limit',
                method=method,
                period=PurchaseLimit.Period.QUARTER,
                amount=amount,
                effective_date=date(2026, 1, 1),
            )

        view = PurchaseRegistryViewSet()
        view.request = SimpleNamespace(
            query_params={
                'grouping': 'month',
                'limit': 'exceeded',
                'purchase_method': PurchaseLimit.Method.CASH,
            }
        )

        row = view.get_queryset().get(contractor_id=self.contractor.pk)

        self.assertEqual(row['amount'], Decimal('300.00'))
        self.assertEqual(row['limit'], Decimal('200.00'))

        cashless_view = PurchaseRegistryViewSet()
        cashless_view.request = SimpleNamespace(
            query_params={
                'grouping': 'month',
                'purchase_method': PurchaseLimit.Method.CASHLESS,
            }
        )
        cashless_row = cashless_view.get_queryset().get(contractor_id=self.contractor.pk)
        self.assertEqual(cashless_row['amount'], Decimal('50.00'))
        self.assertEqual(cashless_row['limit'], Decimal('100.00'))

        all_view = PurchaseRegistryViewSet()
        all_view.request = SimpleNamespace(
            query_params={
                'grouping': 'month',
                'purchase_method': PurchaseLimit.Method.ALL,
            }
        )
        all_row = all_view.get_queryset().get(contractor_id=self.contractor.pk)
        self.assertEqual(all_row['amount'], Decimal('750.00'))
        self.assertEqual(all_row['limit'], Decimal('1000.00'))

        cashless_exceeded_view = PurchaseRegistryViewSet()
        cashless_exceeded_view.request = SimpleNamespace(
            query_params={
                'grouping': 'month',
                'limit': 'exceeded',
                'purchase_method': PurchaseLimit.Method.CASHLESS,
            }
        )
        self.assertFalse(
            cashless_exceeded_view.get_queryset().filter(contractor_id=self.contractor.pk).exists()
        )
