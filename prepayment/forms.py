from collections import defaultdict

from django import forms
from django.db import transaction
from django.forms.models import ALL_FIELDS, BaseInlineFormSet, inlineformset_factory

from limits.models import PurchaseJustificationContractor, PurchaseLimit
from main.forms.mixins import BootstrapFormMixin, NestedFormsMixin, TypedInlineFormSet
from .models import Prepayment, PrepaymentPurpose, ExpenseCode, PrepaymentItem, AdvanceReportItem, Attachment, AdvanceReportItemEntity, AdvanceReportInventoryItem, PrepaymentEmpNum
from guide.models import Contractor, ObtainMethod
from guide.models import Status, ImprestAccount, Document, PrepaidDest, ExpenseCategory, ExpenseItem
from integration.models import Employee, WC07POrder
from request.models import Request
from main.helpers import is_user_in_group
from main.fields import CachedModelChoiceField


class PreloadedModelChoiceField(forms.ModelChoiceField):
    """ModelChoiceField, работающий по готовому списку объектов, без запросов."""

    def set_objects(self, objects):
        objects = list(objects)
        self._objects = {str(o.pk): o for o in objects}
        choices = [(str(o.pk), self.label_from_instance(o)) for o in objects]
        if self.empty_label is not None:
            choices.insert(0, ("", self.empty_label))
        self.choices = choices

    def to_python(self, value):
        if value in self.empty_values:
            return None
        try:
            return self._objects[str(value)]
        except KeyError:
            raise forms.ValidationError(self.error_messages['invalid_choice'], code='invalid_choice')
        
        
class DocumentChoiceField(forms.ModelChoiceField): 

    def __init__(self, *args, **kwargs):
        kwargs['empty_label'] = None
        super().__init__(*args, **kwargs)

    def label_from_instance(self, obj):
        return obj.name

class CachedDocumentChoiceField(PreloadedModelChoiceField): 
    def __init__(self, *args, **kwargs):
        kwargs['empty_label'] = None
        super().__init__(*args, **kwargs)

    def label_from_instance(self, obj):
        return obj.name


class WC07POrderChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class PrepaidDestChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name


class ExpenseCodeChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.code


class ExpenseCategoryChoiceField(PreloadedModelChoiceField):
    def label_from_instance(self, obj):
        return obj.name

class ContractorChoiceField(PreloadedModelChoiceField):
    def label_from_instance(self, obj):
        return obj.short_name

class PrepaymentEmpNumForm (forms.ModelForm):
    # empNum = forms.ChoiceField(label='Табельный', required=True)

    class Meta:
        model = PrepaymentEmpNum
        fields = ALL_FIELDS

class ZeroPaddedTextInput(forms.TextInput):
    def __init__(self, width, *args, **kwargs):
        self.width = width
        super().__init__(*args, **kwargs)

    def format_value(self, value):
        if value in (None, ''):
            return ''
        return str(value).zfill(self.width)
    
# Элементы аванса по выданому авансу
class PrepaymentItemForm(forms.ModelForm):

    obtainMethod = forms.ModelChoiceField(queryset=ObtainMethod.objects.order_by('id'), label='Способ получения', required=False, empty_label='Не установлен')

    date = forms.DateField(label='Дата', localize=True, required=False)

    value = forms.DecimalField(label='Сумма', localize=True, required=False)

    request = forms.IntegerField(label="Заявление", required=False, widget=forms.Select())

    class Meta:
        model = PrepaymentItem
        fields = ('obtainMethod', 'date', 'value', 'request')

    def clean_request(self):
        request_id = self.cleaned_data.get('request')

        if not request_id:
            return None

        try:
            return Request.objects.get(pk=request_id)
        except Request.DoesNotExist:
            raise forms.ValidationError("Заявление не найдено")
        
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        choices = [('', '')]
        req = getattr(self.instance, 'request', None)
        if req:
            choices.append((req.pk, f'{req.num} - {req.createDate:%d.%m.%y}'))
            self.initial['request'] = req.pk
        self.fields['request'].widget.choices = choices

        if self.instance.id is not None:
            count = self.instance.paymentprepayment_set.filter(payment__isnull=False).count()
            if count > 0:
                for field_name in self.fields:
                    self.fields[field_name].disabled = True

PrepaymentItemFormSet = inlineformset_factory(
    Prepayment,
    PrepaymentItem,
    form=PrepaymentItemForm,
    extra=0,
    min_num=1,
    can_delete=True,
)

class PrepaymentPurposeForm(forms.ModelForm):
    # id = forms.IntegerField(widget = forms.HiddenInput(), required = False)

    prepaidDest = WC07POrderChoiceField(queryset=PrepaidDest.objects.order_by('id'), label='Назначение аванса', required=False, empty_label=None)

    expenseCode = ExpenseCodeChoiceField(queryset=ExpenseCode.objects.order_by('code'), label='Коды расхода', required=False, empty_label=None)

    missionFromDate = forms.DateField(label='Командировка с', localize=True, required=False)

    missionToDate = forms.DateField(label='Командировка по', localize=True, required=False)

    reportDeadline = forms.DateField(label='Предельный срок предоставления АО (дата)', localize=True, required=False)

    missionDest = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=False)
    # Цель командировки
    missionPurpose = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), required=False)

    deptExpenditure = forms.IntegerField(widget=ZeroPaddedTextInput(width=3))

    extra = forms.CharField(widget=ZeroPaddedTextInput(width=5))

    class Meta:
        model = PrepaymentPurpose
        fields = ALL_FIELDS
        exclude = ['prepayment']

PrepaymentPurposeFormSet = inlineformset_factory(
    Prepayment,
    PrepaymentPurpose,
    form=PrepaymentPurposeForm,
    extra=0,
    min_num=0,
    can_delete=True,
)

class PrepaymentForm (NestedFormsMixin, forms.ModelForm):
    nested_formsets = [
            {
                'formset_class': PrepaymentItemFormSet,
                'suffix': 'item',
            },
            {
                'formset_class': PrepaymentPurposeFormSet,
                'suffix': 'purpose',
            },
        ]
    
    id = forms.IntegerField(label='id', disabled=True, required=False)

    docNum = forms.CharField(label='Номер', required=False)
    docDate = forms.DateField(label='Дата', localize=True, required=False)

    # «приказ», «заявление», «авансовый отчет», «электронный документ» справочника «Список документов»
    document = DocumentChoiceField(queryset=Document.objects.filter(pk__in=[5, 14, 15, 16]).order_by('id'), label='Наименование', required=False)
    # Итоговая сумма
    totalSum = forms.DecimalField(label='Подотчетная сумма', localize=True, required=True)

    carryOverSum = forms.DecimalField(label='Сумма, руб.', localize=True, required=False)

    status = forms.ModelChoiceField(queryset=Status.objects.none(), label='Статус', required=True, empty_label=None)

    imprestAccount = forms.ModelChoiceField(queryset=ImprestAccount.objects.order_by('account'), label='Код учета', required=True, empty_label='Не указан')

    comment = forms.CharField(label='Приложения', required=False)

    carryOverAdvanceReportDate = forms.DateField(label='Дата', localize=True, required=False)
    
    request = forms.IntegerField(label="Заявление", required=False, disabled=True, widget=forms.Select())
    
    class Meta:
        model = Prepayment
        fields = ['id', 'document', 'docNum', 'docDate', 'empNum', 'empSurname', 'empName', 'empPatronymic', 'empFullName', 'empProfName', 'empDivNum', 'phone', 'totalSum', 'carryOverSum', 'carryOverAdvanceReportNum', 'carryOverAdvanceReportDate', 'imprestAccount', 'status', 'orderChanges', 'orderChangeNum', 'orderChangeDate', 'request']

    def __init__(self, user = None, *args, **kwargs):
        #self.user = kwargs.pop('user', None)
        self.read_only = False
        super().__init__(*args, **kwargs)
        self.fields['empDivNum'].widget = ZeroPaddedTextInput(width=3)

        choices = [('', '')]
        req = getattr(self.instance, 'request', None)
        if req:
            choices.append((req.pk, f'{req.num} - {req.createDate:%d.%m.%y}'))
            self.initial['request'] = req.pk
        self.fields['request'].widget.choices = choices

        if not is_user_in_group(user, ['Администратор']) and (self.instance.wc07pOrder is not None or self.instance.request is not None or self.instance.iPrepayment is not None):
            self.fields['document'].disabled = True
            self.fields['docNum'].disabled = True
            self.fields['docDate'].disabled = True

        if is_user_in_group(user, ['Администратор']):
            self.fields['status'].queryset = Status.objects.filter(pk__in=[1, 3, 5]).order_by('id')
            self.fields['request'].disabled = False
        elif is_user_in_group(user, ['Подотчетное лицо', 'Подотчетное лицо с расширенным функционалом', 'Руководитель']):
            self.fields['status'].queryset = Status.objects.filter(pk__in=[1]).order_by('id')
        elif is_user_in_group(user, ['Бухгалтер']):
            self.fields['status'].queryset = Status.objects.filter(pk__in=[3, 5]).order_by('id')
            if self.instance.request is None:
                self.fields['request'].disabled = False
        else:
            self.fields['status'].queryset = Status.objects.filter(pk__in=[1]).order_by('id')

    def clean(self):
        data = super().clean()
        req = data.get('request')
        if req and Prepayment.objects.filter(request=req).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Выданный под отчет аванс уже существует')
        return data
    
    def clean_request(self):
        request_id = self.cleaned_data.get('request')

        if not request_id:
            return None

        try:
            return Request.objects.get(pk=request_id)
        except Request.DoesNotExist:
            raise forms.ValidationError("Заявление не найдено")

    def save(self, commit=True):
        with transaction.atomic():
            if self.read_only:
                pass
            return super().save(commit=commit)


class RowsInlineFormSet(BaseInlineFormSet):
    """Inline-формсет, которому строки передают готовым списком."""

    def __init__(self, *args, rows=None, **kwargs):
        self._rows = rows
        if rows is not None:
            kwargs['queryset'] = self.model._default_manager.none()
        super().__init__(*args, **kwargs)

    def get_queryset(self):
        if self._rows is not None:
            return self._rows
        return super().get_queryset()

class AdvanceReportForm (NestedFormsMixin, forms.ModelForm):
    id = forms.IntegerField(label='id', disabled=True, required=False)

    reportNum = forms.IntegerField(label='Номер', required=False, disabled=True)
    reportDate = forms.DateField(label='Дата утв. АО', localize=True, required=False, disabled=True)

    reportStatus = forms.ModelChoiceField(queryset=Status.objects.none(), label='Статус', required=False, empty_label='Не установлен')

    comment = forms.CharField(label='Приложения', required=False)

    spendedSum = forms.DecimalField(localize=True, required=False)

    reportAccountingSum = forms.DecimalField(localize=True, required=False)

    # Распределение остатка. Массив удержаний из зарплаты
    distribSalary = forms.DecimalField(localize=True, required=False)

    # Распределение остатка. На карту банка
    distribBank = forms.DecimalField(localize=True, required=False)
    # Распределение остатка. На карту банка. Способ получения
    distribBankMethod = forms.ModelChoiceField(queryset=ObtainMethod.objects.order_by('id'), label='Способ получения', required=False, empty_label="Не установлен")

    # Распределение остатка. Переходящий остаток
    distribCarryover = forms.DecimalField(localize=True, required=False)
    # Распределение остатка. Внесен в кассу по ПКО
    distribPKO = forms.DecimalField(localize=True, required=False)
    # Распределение остатка. Внесен на расч.счет комбината по документу
    distribCombinat = forms.DecimalField(localize=True, required=False)
    # Распределение остатка. (перерасход) выдан в кассе по РКО
    distribRKO = forms.DecimalField(localize=True, required=False)

    factDate = forms.DateField(label='Месяц, год фактов', localize=True, required=False)

    def __init__(self, *args, user = None, accounting = False, lock_level = 0, **kwargs):
        self.user = user
        self.accounting = accounting
        instance = kwargs.get('instance')
        imprest_account_id = instance.imprestAccount_id if instance else None

        files = kwargs.get('files', args[1] if len(args) > 1 else None)

        has_pk = instance is not None and instance.pk is not None

        # Все позиции одним запросом, затем раскладываем по типам
        rows_by_type = defaultdict(list)
        if has_pk:
            for item in AdvanceReportItem.objects.filter(prepayment=instance).order_by('pk'):
                rows_by_type[item.itemType].append(item)

        # Проводки одним запросом (формсет проводок есть только у бухгалтера)
        entities_by_item = defaultdict(list)
        if accounting and has_pk:
            for entity in (AdvanceReportItemEntity.objects
                        .filter(advanceReportItem__prepayment=instance)
                        .order_by('pk')):
                entities_by_item[entity.advanceReportItem_id].append(entity)

        # Категории расходов одним запросом: {expenseType: [категории по id]}
        categories_by_type = {0: [], 1: []}
        if imprest_account_id is not None:
            seen = {0: {}, 1: {}}
            for ei in (ExpenseItem.objects
                    .filter(itemType=imprest_account_id, expenseType__in=(0, 1))
                    .select_related('category')):
                if ei.category_id is not None:
                    seen[ei.expenseType][ei.category_id] = ei.category
            for t in (0, 1):
                categories_by_type[t] = sorted(seen[t].values(), key=lambda c: c.pk)

        documents = list(Document.objects.order_by('id'))
        contractors = Contractor.objects.filter(
            purchasejustificationcontractor__justification=instance.request.purchase_justification
        ) if instance.request and instance.request.purchase_justification else Contractor.objects.none()
        
        def items(suffix, item_type, title):
            return {
                'formset_class': ItemsFormSet,
                'suffix': suffix,
                'queryset': AdvanceReportItem.objects.filter(itemType=item_type),
                'title': title,
                'extra_kwargs': {
                    'rows': rows_by_type.get(item_type, []),
                    'itemType': item_type,
                    'form_kwargs': {
                        'accounting': accounting,
                        'itemType': item_type,
                        'expenseItemType': imprest_account_id,
                        'lockLevel': lock_level,
                        'entitiesByItem': entities_by_item,
                        'expenseCategories': categories_by_type[0 if item_type in (0, 1) else 1],
                        'documents': documents,
                        'contractors': contractors
                    },
                },
            }

        self.nested_formsets = []
        if imprest_account_id not in [7104, 7106]:
            self.nested_formsets += [
                items('travel_expense', 0, 'Командировочные расходы'),
                items('org_service', 1, 'Расходы, оплаченные организацией за услуги проезда,<br>проживания подотчетного лица и пр.услуги'),
            ]
        self.nested_formsets += [
            items('inventory', 2, 'Приобретение ТМЦ'),
            items('service', 3, 'Оплата работ, услуг'),
            items('presentation', 4, 'Представительские расходы'),
            items('purchase_order', 5, 'Оплата заказ-наряда'),
            {
                'formset_class': AttachmentFormSet,
                'suffix': 'attachment',
                'title': 'Приложения',
                'extra_kwargs': {'files': files},
            },
        ]

        super().__init__(*args, **kwargs)
        if is_user_in_group(self.user, ['Администратор', 'Подотчетное лицо с расширенным функционалом', 'Руководитель']):
            self.fields['reportStatus'].queryset = Status.objects.order_by('id')
        elif is_user_in_group(self.user, ['Подотчетное лицо']):
            self.fields['reportStatus'].queryset = Status.objects.filter(pk__in=[1, 2]).order_by('id')
        elif is_user_in_group(self.user, ['Бухгалтер']):
            self.fields['reportStatus'].queryset = Status.objects.filter(pk__in=[3, 4, 5]).order_by('id')

    class Meta:
        model = Prepayment
        fields = ['reportNum', 'reportDate', 'reportStatus', 'empDivName', 'reportAccountingNum', 'spendedSum', 
                  'reportAccountingSum', 'reportComment', 'phone', 'distribSalary',
                  'distribSalaryDate', 'distribBank', 'distribBankMethod', 'distribCarryover', 
                  'distribCarryoverReportNum', 'approveDate', 'factDate', 'approveActionDate', 
                  'contractIdentifier', 'distribBankDate', 'distribPKO', 'distribPKODate', 
                  'distribPKONum', 'distribCombinat', 'distribCombinatDate', 'distribCombinatNum', 
                  'distribRKO', 'distribRKODate', 'distribRKONum']
        exclude = ['createdByFullName', 'updatedByAccountant', 'wc07p_id']


class AdvanceReportItemFormSet(TypedInlineFormSet):
    type_field = 'itemType'
    type_kwarg = 'itemType'
    

class AdvanceReportItemForm(NestedFormsMixin, forms.ModelForm):

    approveDocument = CachedDocumentChoiceField(queryset=Document.objects.order_by('id'), required=False)

    expenseCategory = ExpenseCategoryChoiceField(queryset=ExpenseCategory.objects.order_by('id'), required=False, empty_label=None)

    invoiceCode = forms.CharField(widget=ZeroPaddedTextInput(width=5), required=False)

    # contractor = forms.ModelChoiceField(
    #     queryset=Contractor.objects.none(), 
    #     required=False, 
    #     empty_label="Не выбрано")
    contractor = ContractorChoiceField(queryset=Contractor.objects.none(), required=False, empty_label="Не выбрано")

    purchase_method = forms.ChoiceField(
            choices=[("", "НЕТ")] + [
                (v, l) for v, l in PurchaseLimit.Method.choices if v != PurchaseLimit.Method.ALL
            ],
            required=False,
            label="Способ выплаты")

        
    def __init__(self, *args, accounting=False, itemType = None, expenseItemType = None, lockLevel = 0, entitiesByItem=None, expenseCategories=None, documents=None, contractors=None, **kwargs):
        self.accounting = accounting
        self.itemType = itemType
        self.expenseItemType = expenseItemType
        self.lockLevel = lockLevel

        # instance формсет передаёт в kwargs; у новой строки pk нет
        instance = kwargs.get('instance')
        pk = instance.pk if instance is not None else None
        entity_rows = None if entitiesByItem is None else entitiesByItem.get(pk, [])

        self.nested_formsets = []
        if accounting and itemType != 1:
            self.nested_formsets.append({
                'formset_class': AdvanceReportItemEntityFormset,
                'suffix': 'entity',
                'extra_kwargs': {
                    'rows': entity_rows,
                    'form_kwargs': {'accounting': accounting, 'lockLevel': lockLevel},
                },
            })
        if itemType == 2:
            self.nested_formsets.append({
                'formset_class': AdvanceReportInventoryItemFormset,
                'suffix': 'item',
                'extra_kwargs': {
                    'form_kwargs': {'accounting': accounting, 'lockLevel': lockLevel},
                },
            })
        super().__init__(*args, **kwargs)
        if self.lockLevel:
            for name, field in self.fields.items():
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['disabled'] = True
                else:
                    field.widget.attrs['readonly'] = True

        if expenseCategories is not None:
            self.fields['expenseCategory'].set_objects(expenseCategories)
        else:
            self.fields['expenseCategory'].queryset = ExpenseCategory.objects.filter(
                id__in=ExpenseItem.objects.values_list('category_id').filter(
                    itemType=expenseItemType,
                    expenseType=(0 if itemType in [0, 1] else 1))
            ).order_by('id')

        if documents is None:
            documents = Document.objects.order_by('id')
        self.fields['approveDocument'].set_objects(documents)

        if contractors is not None:
            self.fields['contractor'].set_objects(contractors)

    class Meta:
        model = AdvanceReportItem
        fields = ALL_FIELDS
        exclude = ['prepayment']
        localized_fields = ALL_FIELDS

ItemsFormSet = forms.inlineformset_factory(Prepayment, AdvanceReportItem, formset=AdvanceReportItemFormSet, form=AdvanceReportItemForm, can_delete=True, extra=0, min_num=0)

class AdvanceReportInventoryItemForm(forms.ModelForm):

    whOrderDate = forms.DateField(localize=True, required=False)

    def __init__(self, *args, accounting = False, lockLevel=0, **kwargs):
        super().__init__(*args, **kwargs)
        self.accounting = accounting
        self.lockLevel = lockLevel

    class Meta:
        model = AdvanceReportInventoryItem
        fields = ALL_FIELDS
        exclude = ['advanceReportItem']
        localized_fields = ALL_FIELDS

AdvanceReportInventoryItemFormset = forms.inlineformset_factory(AdvanceReportItem, AdvanceReportInventoryItem, formset=RowsInlineFormSet, extra=0, form=AdvanceReportInventoryItemForm, min_num=1)

class AdvanceReportItemEntityForm(BootstrapFormMixin, forms.ModelForm):

    expenseCode = ExpenseCodeChoiceField(queryset=ExpenseCode.objects.order_by('code'), required=False, empty_label='')

    def __init__(self, *args, lockLevel = 0, accounting=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.lockLevel = lockLevel
        self.fields['deptExpense'].widget = ZeroPaddedTextInput(width=3)
        self.fields['debitKAU1'].widget = ZeroPaddedTextInput(width=3)
        self.fields['debitKAU2'].widget = ZeroPaddedTextInput(width=3)
        self.fields['debitExpenseItem'].widget = ZeroPaddedTextInput(width=3)
        self.fields['debitExpenseWorkshop'].widget = ZeroPaddedTextInput(width=3)
        self.fields['creditKAU1'].widget = ZeroPaddedTextInput(width=3)
        self.fields['creditKAU2'].widget = ZeroPaddedTextInput(width=3)
        self.fields['creditExpenseItem'].widget = ZeroPaddedTextInput(width=3)
        self.fields['creditDept'].widget = ZeroPaddedTextInput(width=3)

        if self.lockLevel and not self.instance.isStorno == 1:
            for name, field in self.fields.items():
                if isinstance(field.widget, forms.Select):
                    field.widget.attrs['disabled'] = True
                else:
                    field.widget.attrs['readonly'] = True

    class Meta:
        model = AdvanceReportItemEntity
        fields = ALL_FIELDS
        exclude = ['advanceReportItem']
        localized_fields = ALL_FIELDS

AdvanceReportItemEntityFormset = forms.inlineformset_factory(AdvanceReportItem, AdvanceReportItemEntity, formset=RowsInlineFormSet, extra=0, form=AdvanceReportItemEntityForm)

class AttachmentForm(forms.ModelForm):
    name = forms.CharField(max_length=50)
    file = forms.FileField()
    date = forms.DateField(localize=True, required=True)

    class Meta:
        model = Attachment
        fields = ALL_FIELDS
        exclude = ['prepayment']

AttachmentFormSet = forms.inlineformset_factory(Prepayment, Attachment, form=AttachmentForm, can_delete=True, extra=5)