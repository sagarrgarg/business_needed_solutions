# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: GNU General Public License v3. See license.txt

import frappe

from business_needed_solutions.business_needed_solutions.report.pure_accounts_receivable_summary.pure_accounts_receivable_summary import (
	add_city_column,
	get_pure_side,
)


# def execute(filters=None):
# 	args = {
# 		"account_type": "Payable",
# 		"naming_by": ["Buying Settings", "supp_master_name"],
# 	}
# 	secondary_args = {
# 		"account_type": "Receivable",
# 		"naming_by": ["Selling Settings", "cust_master_name"],
# 	}
# 	return AccountsReceivablePayableSummary(filters).run(args,secondary_args)


def execute(filters=None):
	"""Payables, each Party Link group netted onto one row, on the same accounts, parties and groups
	as Pure Party Trial Balance — see `get_pure_side`, shared with Pure Accounts Receivable Summary."""
	filters = frappe._dict(filters or {})
	columns, data = get_pure_side(filters, "Payable")

	# Add city column if add_supplier_cities is checked
	if filters.get("add_supplier_cities"):
		add_city_column(columns, data, "Supplier")

	return columns, data
