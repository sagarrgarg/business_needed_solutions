# Copyright (c) 2026, BNS and contributors
# For license information, please see license.txt

"""Profit and Loss ledger rows without a branch.

A row is unallocated when its cost centre is blank or the company's default
cost centre. Grouped by month, account and voucher type, so a site moving to
Cost Center branch mode can see what still needs a branch.
"""

import frappe
from frappe import _
from frappe.utils import add_months, flt, get_first_day, getdate, today


def execute(filters=None):
	filters = frappe._dict(filters or {})
	if not filters.get("company"):
		frappe.throw(_("Select a Company."))
	# The query below is raw SQL: check the user may see this company (role
	# and User Permissions) before reading its ledger.
	frappe.has_permission("Company", "read", doc=filters.company, throw=True)
	from_date = getdate(filters.get("from_date") or add_months(get_first_day(today()), -11))
	to_date = getdate(filters.get("to_date") or today())
	default_cc = frappe.get_cached_value("Company", filters.company, "cost_center") or ""

	rows = frappe.db.sql(
		"""
		SELECT
			DATE_FORMAT(gle.posting_date, '%%Y-%%m') AS month,
			gle.account,
			gle.voucher_type,
			COUNT(*) AS entries,
			SUM(gle.debit) AS debit,
			SUM(gle.credit) AS credit
		FROM `tabGL Entry` gle
		INNER JOIN `tabAccount` acc ON acc.name = gle.account
		WHERE gle.company = %(company)s
			AND gle.is_cancelled = 0
			AND gle.posting_date BETWEEN %(from_date)s AND %(to_date)s
			AND acc.report_type = 'Profit and Loss'
			AND (IFNULL(gle.cost_center, '') = '' OR gle.cost_center = %(default_cc)s)
		GROUP BY month, gle.account, gle.voucher_type
		ORDER BY month, gle.account, gle.voucher_type
		""",
		{"company": filters.company, "from_date": from_date, "to_date": to_date, "default_cc": default_cc},
		as_dict=True,
	)
	for r in rows:
		r.net = flt(r.debit) - flt(r.credit)

	columns = [
		{"fieldname": "month", "label": _("Month"), "fieldtype": "Data", "width": 90},
		{"fieldname": "account", "label": _("Account"), "fieldtype": "Link", "options": "Account", "width": 260},
		{"fieldname": "voucher_type", "label": _("Voucher Type"), "fieldtype": "Data", "width": 160},
		{"fieldname": "entries", "label": _("Ledger Rows"), "fieldtype": "Int", "width": 100},
		{"fieldname": "debit", "label": _("Debit"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "credit", "label": _("Credit"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "net", "label": _("Net (Dr - Cr)"), "fieldtype": "Currency", "width": 130},
	]
	return columns, rows
