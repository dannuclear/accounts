ADD_FACTS = '''INSERT INTO public.fact(xv26ei_id, pd_id, pd_source, prepayment_id, sum_delta, sum_fact)
SELECT * FROM (SELECT 
		COALESCE(int_p.xv26ei_id, wc07p_order.estimate_id) as xv26ei_id,
		p.integration_prepayment_id,
		COALESCE(int_p.pd_source, 0),
		p.id,
		coalesce(distrib_carryover, 0),
		coalesce(accounting_sum, 0)
	FROM prepayment p
	LEFT JOIN integration_prepayment int_p ON int_p.pd_id = p.integration_prepayment_id
	LEFT JOIN wc07p_order ON wc07p_order.order_id  = p.order_id
	INNER JOIN advance_report_item item ON (item.prepayment_id = p.id AND item.item_type = 0)
	INNER JOIN advance_report_item_entity entity ON entity.advance_report_item_id = item.id 
	WHERE p.id = %s AND --p.approve_date IS NOT NULL AND
		entity.debit_account IN (2300, 2551, 2553, 2600, 2908, 2909, 4403, 4410) AND 
		entity.debit_expense_item IN (465, 466, 467, 468, 470, 471, 472, 473, 474, 475, 476, 477, 478, 479, 480, 481)
    UNION ALL
    SELECT 
		COALESCE(int_p.xv26ei_id, wc07p_order.estimate_id) as xv26ei_id,
		p.integration_prepayment_id,
		COALESCE(int_p.pd_source, 0),
		p.id,
		coalesce(distrib_carryover, 0),
		coalesce(item.expense_sum_rub - item.expense_sum_vat, 0)
	FROM prepayment p
	LEFT JOIN integration_prepayment int_p ON int_p.pd_id = p.integration_prepayment_id
	LEFT JOIN wc07p_order ON wc07p_order.order_id  = p.order_id
	INNER JOIN advance_report_item item ON (item.prepayment_id = p.id AND item.item_type = 1)
	WHERE p.id = %s --AND p.approve_date IS NOT NULL
) t1 WHERE xv26ei_id IS NOT NULL'''

ADD_ACCOUNTING_ENTRIES = '''
INSERT INTO public.accounting_entry(ae_period, ae_no, acpl_account_debit, acpl_subaccount_debit, acpl_code_analitic_debit, acpl_code_analitic_debit_1, acpl_code_analitic_debit_2, acpl_add_sign_debit,  
					acpl_account_credit, acpl_subaccount_credit, acpl_code_analitic_credit, acpl_code_analitic_credit_1, acpl_code_analitic_credit_2, acpl_add_sign_credit, ae_sum, prepayment_id, advance_report_item_entity_id)
SELECT 
	CASE WHEN entity.is_storno = 1 THEN entity.approve_date ELSE p.approve_date END as ae_period,
	p.report_accounting_num::integer as ae_no, -- Номер бухгалтерской справки

	SUBSTRING(LPAD(entity.debit_account::text, 4, '0'), 0, 3)::integer as acpl_account_debit, -- Дебет/счет
	SUBSTRING(LPAD(entity.debit_account::text, 4, '0'), 3, 3)::integer as acpl_subaccount_debit, -- Дебет/субсчет
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_item::text ELSE entity.debit_kau_1::text END, ''), 3, '0') || LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_workshop::text ELSE entity.debit_kau_2::text END, ''), 3, '0') as acpl_code_analitic_debit, -- Дебет/КАУ
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_item::text ELSE entity.debit_kau_1::text END, ''), 3, '0') as acpl_code_analitic_debit_1, -- Дебет/КАУ1
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_workshop::text ELSE entity.debit_kau_2::text END, ''), 3, '0') as acpl_code_analitic_debit_2, -- Дебет/КАУ2
	LPAD(coalesce(entity.debit_extra, ''), 8, '0') as acpl_add_sign_debit, -- Дебет/счет/ДП

	SUBSTRING(LPAD(entity.credit_account::text, 4, '0'), 0, 3)::integer as acpl_account_credit, -- Кредит/счет
	SUBSTRING(LPAD(entity.credit_account::text, 4, '0'), 3, 3)::integer as acpl_subaccount_credit, -- Кредит/субсчет
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.credit_expense_item::text ELSE entity.credit_kau_1::text END, ''), 3, '0') || LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.credit_dept::text ELSE entity.credit_kau_2::text END, ''), 3, '0') as acpl_code_analitic_credit, -- Кредит/КАУ
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.credit_expense_item::text ELSE entity.credit_kau_1::text END, ''), 3, '0') as acpl_code_analitic_credit_1, -- Кредит/КАУ1
	LPAD(coalesce(CASE WHEN item.item_type IN (0, 5) THEN entity.credit_dept::text ELSE entity.credit_kau_2::text END, ''), 3, '0') as acpl_code_analitic_credit_2, -- Кредит/КАУ2
	LPAD(coalesce(entity.credit_extra, ''), 8, '0') as acpl_add_sign_credit, -- Кредит/счет/ДП
	entity.accounting_sum as ae_sum, -- Сумма
	p.id,
	entity.id
FROM prepayment p
INNER JOIN advance_report_item item ON item.prepayment_id = p.id
INNER JOIN advance_report_item_entity entity ON entity.advance_report_item_id = item.id 
LEFT JOIN accounting_entry ON accounting_entry.advance_report_item_entity_id = entity.id
WHERE 	p.approve_date IS NOT NULL AND accounting_entry.id is NULL
	AND p.report_accounting_num IS NOT NULL 
	AND CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_item::text ELSE entity.debit_kau_1::text END IS NOT NULL 
	AND CASE WHEN item.item_type IN (0, 5) THEN entity.debit_expense_workshop::text ELSE entity.debit_kau_2::text END IS NOT NULL 
	AND CASE WHEN item.item_type IN (0, 5) THEN entity.credit_expense_item::text ELSE entity.credit_kau_1::text END IS NOT NULL 
	AND CASE WHEN item.item_type IN (0, 5) THEN entity.credit_dept::text ELSE entity.credit_kau_2::text END IS NOT NULL 
	--AND entity.credit_extra IS NOT NULL 
	--AND entity.debit_extra IS NOT NULL
	--AND entity.accounting_sum > 0
	AND p.id = %s'''

GET_ADVANCE_REPORT_ITEMS_FOR_REPORT = '''
	SELECT 
		item.id, 
		approve_doc_num, 
		approve_doc_date,
		expense_sum_currency,
		expense_sum_rub,
		expense_sum_vat,
		coalesce(document.name, '') ||
		CASE item.item_type
			WHEN 0 THEN
				' ' || coalesce(item.nomenclature, '')
		ELSE '' END || ' ' || coalesce(expense_category.print_name, '') as expense_doc_name
	FROM advance_report_item item 
	LEFT JOIN document ON item.approve_document_id = document.id
	LEFT JOIN expense_category ON item.expense_category_id = expense_category.id
	WHERE item.prepayment_id = %s and item.item_type = ANY(%s) ORDER BY item.id'''
	
# 26 сентября на встрече в МИФИ сказали что в бух справке должны быть и отрицательные суммы
GET_ACCOUNTING_CERT_ROW = '''
	SELECT debit_account, debit_extra, credit_account, credit_extra, sum (accounting_sum) FROM (
	SELECT
		LPAD(coalesce(entity.debit_account::text, ''), 4, '0') || ' ' ||
		CASE item.item_type
			WHEN 0 THEN
				LPAD(coalesce(debit_expense_item::text, ''), 3, '0') || ' ' || LPAD(coalesce(debit_expense_workshop::text, ''), 3, '0')
			WHEN 5 THEN
				LPAD(coalesce(debit_expense_item::text, ''), 3, '0') || ' ' || LPAD(coalesce(debit_expense_workshop::text, ''), 3, '0')
		ELSE LPAD(coalesce(debit_kau_1::text, ''), 3, '0') || ' ' || LPAD(coalesce(debit_kau_2::text, ''), 3, '0') END as debit_account,
		entity.debit_extra as debit_extra,
		LPAD(coalesce(entity.credit_account::text, ''), 4, '0') || ' ' ||
		CASE item.item_type
			WHEN 0 THEN
				LPAD(coalesce(credit_expense_item::text, ''), 3, '0') || ' ' || LPAD(coalesce(credit_dept::text, ''), 3, '0')
			WHEN 5 THEN
				LPAD(coalesce(credit_expense_item::text, ''), 3, '0') || ' ' || LPAD(coalesce(credit_dept::text, ''), 3, '0')
		ELSE LPAD(coalesce(credit_kau_1::text, ''), 3, '0') || ' ' || LPAD(coalesce(credit_kau_2::text, ''), 3, '0') END as credit_account,
		entity.credit_extra as credit_extra,
		entity.accounting_sum as accounting_sum,
		item.item_type as item_type,
		item.id as item_id,
		entity.id as entity_id
	FROM advance_report_item_entity entity
	INNER JOIN advance_report_item item ON item.id = entity.advance_report_item_id
	WHERE item.prepayment_id = %s AND entity.accounting_sum <> 0) t1 GROUP BY debit_account, debit_extra, credit_account, credit_extra ORDER BY MIN(entity_id) asc'''

ADD_ACCOUNTING_ENTRIES_FROM_INVENTORY = '''
INSERT INTO public.accounting_entry(ae_period, ae_no, acpl_account_debit, acpl_subaccount_debit, acpl_code_analitic_debit, acpl_code_analitic_debit_1, acpl_code_analitic_debit_2, acpl_add_sign_debit,  
					acpl_account_credit, acpl_subaccount_credit, acpl_code_analitic_credit, acpl_code_analitic_credit_1, acpl_code_analitic_credit_2, acpl_add_sign_credit, ae_sum, prepayment_id, advance_report_item_entity_id)
SELECT 
	distrib_salary_date as ae_period,
	p.report_accounting_num::integer as ae_no, -- Номер бухгалтерской справки

	70 as acpl_account_debit, -- Дебет/счет
	01 as acpl_subaccount_debit, -- Дебет/субсчет
	'000' || LPAD(coalesce(p.emp_div_num::text, ''), 3, '0') as acpl_code_analitic_debit, -- Дебет/КАУ
	'000' as acpl_code_analitic_debit_1, -- Дебет/КАУ1
	LPAD(coalesce(p.emp_div_num::text, ''), 3, '0') as acpl_code_analitic_debit_2, -- Дебет/КАУ2
	'8120' as acpl_add_sign_debit, -- Дебет/счет/ДП

	SUBSTRING(LPAD(p.imprest_account_id::text, 4, '0'), 0, 3)::integer as acpl_account_credit, -- Кредит/счет
	SUBSTRING(LPAD(p.imprest_account_id::text, 4, '0'), 3, 3)::integer as acpl_subaccount_credit, -- Кредит/субсчет
	'000' || LPAD(coalesce(p.emp_div_num::text, ''), 3, '0') as acpl_code_analitic_credit, -- Кредит/КАУ
	'000' as acpl_code_analitic_credit_1, -- Кредит/КАУ1
	LPAD(coalesce(p.emp_div_num::text, ''), 3, '0') as acpl_code_analitic_credit_2, -- Кредит/КАУ2
	LPAD(coalesce(p.emp_num::text, ''), 8, '0') as acpl_add_sign_credit, -- Кредит/счет/ДП
	p.distrib_salary as ae_sum, -- Сумма
	p.id,
	null
FROM prepayment p
LEFT JOIN accounting_entry ON (accounting_entry.prepayment_id = p.id AND advance_report_item_entity_id IS NULL AND acpl_account_debit = 70)
WHERE 	p.distrib_salary_date IS NOT NULL 
	AND accounting_entry.id IS NULL
	AND p.report_accounting_num is NOT NULL
	AND p.emp_div_num IS NOT NULL 
	AND p.emp_num IS NOT NULL
	AND p.id in (%s)'''

# Для AdvanceReport
UPDATE_SUMS_SQL = """
    UPDATE prepayment SET
        spended_sum = (
            SELECT SUM(item.expense_sum_rub)
            FROM advance_report_item item
            WHERE item.prepayment_id = prepayment.id AND item.item_type != 1
        ),
        report_accounting_sum = (
            SELECT SUM(entity.accounting_sum)
            FROM advance_report_item_entity entity
            INNER JOIN advance_report_item item ON item.id = entity.advance_report_item_id
            WHERE item.prepayment_id = prepayment.id
        ),
        account_codes = (
            SELECT STRING_AGG(DISTINCT arie.credit_account::text, ',')
            FROM advance_report_item_entity arie
            INNER JOIN advance_report_item ari ON ari.id = arie.advance_report_item_id
            WHERE arie.credit_account::text LIKE '71%%' AND ari.prepayment_id = prepayment.id
        )
    WHERE id = %s
"""

DELETE_FACTS_SQL = """
    DELETE FROM fact USING prepayment p
    WHERE fact.prepayment_id = p.id AND p.id = %s AND p.lock_level < 2
"""

DELETE_ENTRIES_SQL = """
    DELETE FROM accounting_entry ae USING prepayment p
    WHERE ae.prepayment_id = p.id AND p.id = %s AND p.lock_level < 2
"""

# Для сторно: удаляем проводки, пока отчёт не заблокирован, либо уже сторнированные
DELETE_STORNO_ENTRIES_SQL = """
    DELETE FROM accounting_entry ae USING prepayment p, advance_report_item_entity aeie
    WHERE ae.prepayment_id = p.id
      AND ae.advance_report_item_entity_id = aeie.id
      AND p.id = %s
      AND (p.lock_level < 2 OR aeie.is_storno = 1)
"""