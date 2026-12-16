# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors and contributors
# For license information, please see license.txt


import frappe
from frappe import _, scrub
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt, getdate
from urllib.parse import quote
from erpnext.accounts.party import get_partywise_advanced_payment_amount
from erpnext.accounts.report.accounts_receivable.accounts_receivable import ReceivablePayableReport
from erpnext.accounts.utils import get_currency_precision, get_party_types_from_account_type
from erpnext.accounts.doctype.process_statement_of_accounts.process_statement_of_accounts import get_customers_based_on_sales_person

from business_needed_solutions.business_needed_solutions.pure_party import (
	SIDE_PARTY_TYPE,
	get_internal_branch_accounts,
	get_pure_accounts,
	link_groups,
)

def get_fiscal_year_dates(report_date, company):
	report_date = frappe.utils.getdate(report_date)

	# First, try to get Fiscal Year where the company is linked in the child table
	fiscal_years = frappe.get_all(
		"Fiscal Year",
		fields=["name", "year_start_date", "year_end_date"],
		filters={
			"disabled": 0,
			"year_start_date": ("<=", report_date),
			"year_end_date": (">=", report_date),
		},
		order_by="year_start_date desc"
	)

	for fy in fiscal_years:
		linked_companies = frappe.get_all(
			"Fiscal Year Company",
			filters={"parent": fy.name, "company": company},
			pluck="company"
		)
		if linked_companies:
			return fy.year_start_date, fy.year_end_date

	# Fallback to any Fiscal Year (system default)
	if fiscal_years:
		fy = fiscal_years[0]
		return fy.year_start_date, fy.year_end_date

	# Absolute fallback
	return "2023-04-01", "2024-03-31"


def get_supplier_invoice_and_received_amounts(parties, company, report_date, show_future_payments=0, from_date=None):
	"""
	Get supplier invoice amounts (including debit notes) for parties that are linked to suppliers.
	Uses Purchase Invoice directly like Purchase Register does.
	Returns dict: {party: {"received_invoice_amount": x}}
	"""
	from frappe.query_builder.functions import Sum, Abs
	
	result = {}
	if not parties:
		return result
	
	# Get payable account types
	payable_accounts = frappe.get_all(
		"Account",
		filters={"account_type": "Payable", "company": company},
		pluck="name"
	)
	
	if not payable_accounts:
		return result
	
	# Query Purchase Invoices directly (like Purchase Register does)
	pi = frappe.qb.DocType("Purchase Invoice")
	
	# Build query for supplier invoices (Purchase Invoices) including debit notes
	# Sum absolute values of base_grand_total to get total invoice amount including debit notes
	supplier_invoices_query = (
		frappe.qb.from_(pi)
		.select(pi.supplier, Sum(Abs(pi.base_grand_total)).as_("amount"))
		.where(
			(pi.supplier.isin(parties))
			& (pi.docstatus == 1)
			& (pi.credit_to.isin(payable_accounts))
			& (pi.posting_date <= report_date)
		)
	)
	
	# Add from_date filter if provided
	if from_date:
		supplier_invoices_query = supplier_invoices_query.where(pi.posting_date >= from_date)
	
	supplier_invoices_query = supplier_invoices_query.groupby(pi.supplier)
	
	invoice_data = supplier_invoices_query.run(as_dict=True)
	
	# Combine invoice amounts
	for row in invoice_data:
		party = row["supplier"]
		if party not in result:
			result[party] = {"received_invoice_amount": 0.0}
		result[party]["received_invoice_amount"] = flt(row["amount"])
	
	return result


def get_customer_invoice_and_paid_amounts(parties, company, report_date, show_future_payments=0, from_date=None):
	"""
	Get customer invoice amounts (Sales Invoices including Credit Notes) for customer parties.
	Uses Sales Invoice directly like Sales Register does.
	Returns dict: {party: {"invoiced_amount": x}}
	"""
	from frappe.query_builder.functions import Sum, Abs
	
	result = {}
	if not parties:
		return result
	
	# Get receivable account types
	receivable_accounts = frappe.get_all(
		"Account",
		filters={"account_type": "Receivable", "company": company},
		pluck="name"
	)
	
	if not receivable_accounts:
		return result
	
	# Query Sales Invoices directly (like Sales Register does)
	si = frappe.qb.DocType("Sales Invoice")
	
	# Build query for customer invoices (Sales Invoices) including credit notes
	# Sum absolute values of base_grand_total to get total invoice amount including credit notes
	customer_invoices_query = (
		frappe.qb.from_(si)
		.select(si.customer, Sum(Abs(si.base_grand_total)).as_("amount"))
		.where(
			(si.customer.isin(parties))
			& (si.docstatus == 1)
			& (si.debit_to.isin(receivable_accounts))
			& (si.posting_date <= report_date)
		)
	)
	
	# Add from_date filter if provided
	if from_date:
		customer_invoices_query = customer_invoices_query.where(si.posting_date >= from_date)
	
	customer_invoices_query = customer_invoices_query.groupby(si.customer)
	
	invoice_data = customer_invoices_query.run(as_dict=True)
	
	# Combine invoice amounts
	for row in invoice_data:
		party = row["customer"]
		if party not in result:
			result[party] = {"invoiced_amount": 0.0}
		result[party]["invoiced_amount"] = flt(row["amount"])
	
	return result





def redistribute_negative_ageing_buckets(row, ageing_bucket_fields):
	"""
	Bring a row's ageing buckets to one sign, the sign of their sum, oldest first, keeping the sum.

	After AR/AP netting, or on a running account, a row mixes positive buckets (dues) and negative ones
	(payments, advances). On a row that owes (sum >= 0) the negatives are excess payment applied FIFO against the
	oldest positive buckets. On a row in advance (sum < 0) the dues are applied FIFO against the oldest advances,
	and what is left of the advance keeps its age: it is not wiped to nothing.
	"""
	sign = -1 if sum(flt(row.get(f, 0.0)) for f in ageing_bucket_fields) < 0 else 1

	against = 0.0
	for field in ageing_bucket_fields:
		val = sign * flt(row.get(field, 0.0))
		if val < 0:
			against -= val
			row[field] = 0.0

	for field in reversed(ageing_bucket_fields):
		if against <= 0:
			break
		val = sign * flt(row.get(field, 0.0))
		if val > 0:
			reduction = min(against, val)
			row[field] = sign * (val - reduction)
			against -= reduction

	row["total_due"] = sum(flt(row.get(f, 0.0)) for f in ageing_bucket_fields)


SIDE_ARGS = {
	"Receivable": {"account_type": "Receivable", "naming_by": ["Selling Settings", "cust_master_name"]},
	"Payable": {"account_type": "Payable", "naming_by": ["Buying Settings", "supp_master_name"]},
}
OTHER_SIDE = {"Receivable": "Payable", "Payable": "Receivable"}

# Amount fields a Party Link group sums onto one row (ageing buckets are added from the columns).
NETTED_FIELDS = ["invoiced", "paid", "credit_note", "outstanding", "total_due", "future_amount", "opening"]

# Below this a netted outstanding is nothing left to show.
ZERO = 0.009


def execute(filters=None):
	filters = frappe._dict(filters or {})

	# Get customers based on sales person if filter is applied
	customers = None
	if filters.get("sales_person"):
		customers = {d.name for d in get_customers_based_on_sales_person(filters.get("sales_person"))}
		if not customers:
			return [], []

	columns, data = get_pure_side(filters, "Receivable", restrict_to=customers)

	# Add city column if add_customer_cities is checked
	if filters.get("add_customer_cities"):
		add_city_column(columns, data, "Customer")

	# Add sales person column if add_sales_person is checked.
	# Source is the Customer's own Sales Team child table (not the transaction-level
	# sales person), so the column reflects the customer master's current mapping.
	if filters.get("add_sales_person"):
		# Place it just before the Party / Customer Name columns
		party_index = next(
			(i for i, col in enumerate(columns) if col.get("fieldname") == "party"),
			len(columns),
		)
		columns.insert(party_index, {
			"label": _("Sales Person"),
			"fieldname": "customer_sales_person",
			"fieldtype": "Data",
			"width": 160,
		})

		customer_list = [d.get("party") for d in data if d.get("party_type") == "Customer"]
		sales_person_map = {}
		if customer_list:
			sales_team_rows = frappe.get_all(
				"Sales Team",
				fields=["parent", "sales_person"],
				filters={"parenttype": "Customer", "parent": ["in", customer_list]},
				order_by="parent asc, idx asc",
			)
			for r in sales_team_rows:
				if not r.sales_person:
					continue
				# Dedupe while preserving child table order
				persons = sales_person_map.setdefault(r.parent, [])
				if r.sales_person not in persons:
					persons.append(r.sales_person)

		for row in data:
			if row.get("party_type") == "Customer":
				row["customer_sales_person"] = ", ".join(sales_person_map.get(row.get("party"), []))

	return columns, data


def get_pure_side(filters, account_type, restrict_to=None):
	"""One pure summary: the parties of its side, each Party Link group netted onto one row.

	Together the Receivable and the Payable summary print Pure Party Trial Balance line for line,
	because all three read the same accounts (BNS internal branch pair left out), the same parties
	(Customers on this side, Suppliers on that one) and the same Party Link groups from `pure_party`.
	A group with parties on both sides is shown once, on the side its net lands on. A group with
	parties on one side only stays on that side, a negative row being an advance.

	`restrict_to` keeps only these parties of this side (the Sales Person filter).
	"""
	company = filters.get("company") or frappe.defaults.get_global_default("company")
	own_type = filters.get("party_type") or SIDE_PARTY_TYPE[account_type]
	other_side = OTHER_SIDE[account_type]
	other_type = SIDE_PARTY_TYPE[other_side]

	columns, own_data = AccountsReceivablePayableSummary(frappe._dict(filters, party_type=own_type)).run(
		SIDE_ARGS[account_type]
	)
	own_rows = {
		(own_type, row.party): row
		for row in own_data
		if row.get("party") and (restrict_to is None or row.party in restrict_to)
	}

	# Party Links join Customers and Suppliers only; an Employee run has no other side.
	other_rows = {}
	if own_type == SIDE_PARTY_TYPE[account_type]:
		other_parties = None
		if filters.get("party"):
			selected = [(own_type, party) for party in filters.party]
			graph = link_groups(selected)
			roots = {graph[key] for key in selected}
			other_parties = [key[1] for key, root in graph.items() if root in roots and key[0] == other_type]

		if other_parties is None or other_parties:
			other_filters = frappe._dict(filters, party_type=other_type, party=other_parties or [])
			_columns, other_data = AccountsReceivablePayableSummary(other_filters).run(SIDE_ARGS[other_side])
			other_rows = {(other_type, row.party): row for row in other_data if row.get("party")}

	groups = link_groups(set(own_rows) | set(other_rows))

	fields = list(NETTED_FIELDS)
	if filters.get("show_gl_balance"):
		fields += ["gl_balance", "diff"]
	if filters.get("show_future_payments"):
		fields.append("remaining_balance")
	ageing_fields = [c["fieldname"] for c in columns if (c.get("fieldname") or "").startswith("range")]
	precision = get_currency_precision() or 2

	sides = {}
	for key in own_rows:
		sides.setdefault(groups.get(key, key), ([], []))[0].append(key)
	for key in other_rows:
		sides.setdefault(groups.get(key, key), ([], []))[1].append(key)

	data, roots = [], []
	for root, (own_keys, other_keys) in sides.items():
		if not own_keys:
			continue  # only the other side carries this group: the other summary shows it

		row = _net_group(own_keys, other_keys, own_rows, other_rows, fields + ageing_fields, precision)
		outstanding = flt(row.get("outstanding"))
		if other_keys and outstanding < -ZERO:
			continue  # the group nets onto the other side: the other summary shows it
		if abs(outstanding) <= ZERO:
			continue

		redistribute_negative_ageing_buckets(row, ageing_fields)  # always on: no switch
		data.append(row)
		roots.append(root)

	_add_invoice_amounts(data, roots, groups, company, filters)
	_add_party_gl_links(data, account_type, company, filters)
	return _with_pure_columns(columns), data


def _net_group(own_keys, other_keys, own_rows, other_rows, fields, precision):
	"""The group's row: its lead party's row, plus its other parties on this side, less its parties
	on the other side."""
	lead = min(own_keys, key=lambda key: key[1])
	row = frappe._dict(own_rows[lead])

	partners = [(own_rows[key], 1) for key in own_keys if key != lead]
	partners += [(other_rows[key], -1) for key in other_keys]
	for partner, sign in partners:
		for field in fields:
			row[field] = flt(row.get(field)) + sign * flt(partner.get(field))
	for field in fields:
		row[field] = flt(row.get(field), precision)

	others = sorted(key for key in own_keys + other_keys if key != lead)
	if others:
		row.secondary_party = ", ".join(key[1] for key in others)
		row.secondary_party_type = ", ".join(dict.fromkeys(key[0] for key in others))
	return row


def _add_invoice_amounts(data, roots, groups, company, filters):
	"""Invoiced Amount (Sales Invoices, incl. credit notes) and Received Invoice Amount (Purchase
	Invoices, incl. debit notes) of every party in the row's Party Link group — linked parties with
	nothing outstanding included."""
	members = {}
	for key, root in groups.items():
		members.setdefault(root, []).append(key)

	row_members = [members.get(root, []) for root in roots]
	customers = {key[1] for keys in row_members for key in keys if key[0] == "Customer"}
	suppliers = {key[1] for keys in row_members for key in keys if key[0] == "Supplier"}

	report_date = filters.get("report_date") or frappe.utils.today()
	sold = get_customer_invoice_and_paid_amounts(
		list(customers), company, report_date, filters.get("show_future_payments", 0), filters.get("from_date")
	)
	bought = get_supplier_invoice_and_received_amounts(
		list(suppliers), company, report_date, filters.get("show_future_payments", 0), filters.get("from_date")
	)

	for row, keys in zip(data, row_members):
		row["invoiced_amount"] = flt(
			sum(sold.get(key[1], {}).get("invoiced_amount", 0.0) for key in keys if key[0] == "Customer")
		)
		row["received_invoice_amount"] = flt(
			sum(bought.get(key[1], {}).get("received_invoice_amount", 0.0) for key in keys if key[0] == "Supplier")
		)


def _add_party_gl_links(data, account_type, company, filters):
	"""A button per row opening Party GL for the row's party on this side's pure accounts."""
	report_date = filters.get("report_date") or frappe.utils.today()
	from_date, to_date = get_fiscal_year_dates(report_date, company)
	accounts = get_pure_accounts(
		company, (account_type,), include_internal=filters.get("include_internal_accounts")
	)
	account_filter = quote(",".join(accounts)) if accounts else "undefined"

	for row in data:
		party = row.get("party")
		party_name = row.get("party_name") or party
		gl_url = f"/app/query-report/Party%20GL?company={quote(company)}&from_date={quote(str(from_date))}&to_date={quote(str(to_date))}&account={account_filter}&party=%5B%22{quote(party)}%22%5D&party_name={quote(party_name)}&group_by=Group+by+Voucher+%28Consolidated%29&project=undefined&include_dimensions=1&include_default_book_entries=1"
		row["party_gl_link"] = f'<a href="{gl_url}" target="_blank" class="btn btn-xs btn-default">GL: {party_name}</a>'


def _with_pure_columns(columns):
	"""Party GL, Secondary Party and Secondary Party Type at the end; the two invoice amounts right
	after Opening Balance."""
	columns.append({"label": "Party GL", "fieldname": "party_gl_link", "fieldtype": "HTML", "width": 200})
	columns.append({"label": "Secondary Party", "fieldname": "secondary_party", "fieldtype": "Data", "width": 140})
	columns.append({
		"label": "Secondary Party Type",
		"fieldname": "secondary_party_type",
		"fieldtype": "Data",
		"width": 120,
	})

	amount_columns = [
		{"label": _("Received Invoice Amount"), "fieldname": "received_invoice_amount", "fieldtype": "Currency", "width": 150},
		{"label": _("Invoiced Amount"), "fieldname": "invoiced_amount", "fieldtype": "Currency", "width": 150},
	]
	opening_index = next((i for i, col in enumerate(columns) if col.get("fieldname") == "opening"), None)
	if opening_index is None:
		# Fallback: add at the end if opening balance not found
		columns.extend(amount_columns)
	else:
		columns[opening_index + 1 : opening_index + 1] = amount_columns
	return columns


def add_city_column(columns, data, party_type):
	"""City of each row party's primary address, just before the Party GL column."""
	gl_index = next((i for i, col in enumerate(columns) if col.get("fieldname") == "party_gl_link"), len(columns))
	columns.insert(gl_index, {"label": _("City"), "fieldname": "city", "fieldtype": "Data", "width": 120})

	address_field = "customer_primary_address" if party_type == "Customer" else "supplier_primary_address"
	parties = [row.get("party") for row in data if row.get("party_type") == party_type]
	party_address = {}
	if parties:
		party_address = {
			d.name: d.get(address_field)
			for d in frappe.get_all(party_type, fields=["name", address_field], filters={"name": ["in", parties]})
		}

	address_city = {}
	addresses = [address for address in party_address.values() if address]
	if addresses:
		address_city = {
			d.name: d.city for d in frappe.get_all("Address", fields=["name", "city"], filters={"name": ["in", addresses]})
		}

	for row in data:
		if row.get("party_type") == party_type:
			row["city"] = address_city.get(party_address.get(row.get("party")), "") or ""


class PureReceivablePayableReport(ReceivablePayableReport):
	"""ERPNext's AR/AP engine on the pure accounts only.

	ERPNext reads every account of the type. This leaves the BNS internal branch debtor/creditor
	pair out (unless `include_internal_accounts`), so the summaries add up to Pure Party Trial
	Balance, and takes `pure_party_accounts` to narrow the run to chosen accounts. ERPNext's own
	`party_account` filter is not used for that: it switches every amount to the account's currency.
	"""

	def add_common_filters(self):
		super().add_common_filters()
		if self.filters.get("pure_party_accounts"):
			self.qb_selection_filter.append(self.ple.account.isin(self.filters.pure_party_accounts))
		if not self.filters.get("include_internal_accounts"):
			internal = get_internal_branch_accounts()
			if internal:
				self.qb_selection_filter.append(self.ple.account.notin(internal))


class AccountsReceivablePayableSummary(ReceivablePayableReport):
	def __init__(self, filters=None):
		# The pure reports age as at their report date (ERPNext's own default, "Age as on: Report Date"):
		# without the filter ERPNext ages as at today, whatever date the report is struck at.
		super().__init__(frappe._dict(filters or {}, age_as_on="Report Date"))

	def run(self, args):
		self.account_type = args.get("account_type")
		# Pure: Customers on the receivable side, Suppliers on the payable side, unless the caller
		# asked for another party type. ERPNext's default (every party type of the account type)
		# would put Employee and Shareholder balances on a payable account into a supplier report.
		if not self.filters.get("party_type"):
			self.filters.party_type = SIDE_PARTY_TYPE.get(self.account_type)
		self.party_type = (
			[self.filters.party_type]
			if self.filters.get("party_type")
			else get_party_types_from_account_type(self.account_type)
		)
		self.party_naming_by = frappe.db.get_value(args.get("naming_by")[0], None, args.get("naming_by")[1])
		self.get_columns()
		self.get_data(args)
		return self.columns, self.data

	def get_data(self, args):
		self.data = []
		self.accounting_entries = PureReceivablePayableReport(self.filters).run(args)[1]
		self.currency_precision = get_currency_precision() or 2

		self.get_party_total(args)

		self.adjust_ageing_fifo()  # running accounts age FIFO, always: no switch

		if self.filters.show_gl_balance:
			gl_balance_map = get_gl_balance(
				self.filters.report_date,
				self.filters.company,
				self.account_type,
				party_type=self.party_type,
				include_internal=self.filters.get("include_internal_accounts"),
			)

		# Calculate opening balances
		# For Receivable (Asset): debit - credit (positive = customer owes us)
		# For Payable (Liability): credit - debit (positive = we owe supplier)
		opening_balances = {}
		if self.filters.get("from_date"):
			# The same accounts the outstanding is read from: internal branch pair left out.
			accounts = get_pure_accounts(
				self.filters.company,
				(self.account_type,),
				chosen=self.filters.get("pure_party_accounts"),
				include_internal=self.filters.get("include_internal_accounts"),
			)
			for party_type in self.party_type:
				if not accounts:
					continue

				# Use different formula based on account type
				# Compute net = debit - credit in SQL, then flip sign in Python
				# when the account is Payable. Avoids an f-string formula in the
				# query body (SQL injection hygiene).
				opening_entries = frappe.db.sql(
					"""
					SELECT party, SUM(debit) - SUM(credit) AS balance
					FROM `tabGL Entry`
					WHERE posting_date < %s
					  AND party_type = %s
					  AND account in %s
					  AND company = %s
					  AND is_cancelled = 0
					GROUP BY party
					""",
					(self.filters.from_date, party_type, tuple(accounts), self.filters.company),
					as_dict=1,
				)

				sign = -1 if self.account_type == "Payable" else 1
				for entry in opening_entries:
					if entry.party:
						opening_balances[entry.party] = sign * flt(entry.balance)

		exclude_groups = self.filters.get(
			"exclude_customer_group" if self.account_type == "Receivable" else "exclude_supplier_group"
		) or []
		
		for party, party_dict in self.party_total.items():
			if flt(party_dict.outstanding, self.currency_precision) == 0:
				continue

			# Dynamically exclude based on account type
			group_field = "customer_group" if self.account_type == "Receivable" else "supplier_group"
			if party_dict.get(group_field) in exclude_groups:
				continue

			row = frappe._dict()

			row.party = party
			if self.party_naming_by == "Naming Series":
				if self.account_type == "Payable":
					doctype = "Supplier"
					fieldname = "supplier_name"
				else:
					doctype = "Customer"
					fieldname = "customer_name"
				row.party_name = frappe.get_cached_value(doctype, party, fieldname)

			row.update(party_dict)

			# Add opening balance
			row.opening = opening_balances.get(party, 0.0)

			if self.filters.show_gl_balance:
				row.gl_balance = gl_balance_map.get(party)
				row.diff = flt(row.outstanding) - flt(row.gl_balance)

			if self.filters.show_future_payments:
				row.remaining_balance = flt(row.outstanding) - flt(row.future_amount)

			self.data.append(row)

	def get_party_total(self, args):
		self.party_total = frappe._dict()

		for d in self.accounting_entries:
			self.init_party_total(d)

			# Add all amount columns
			for k in list(self.party_total[d.party]):
				if isinstance(self.party_total[d.party][k], float):
					self.party_total[d.party][k] += d.get(k) or 0.0

			# set territory, customer_group, sales person etc
			self.set_party_details(d)

	def init_party_total(self, row):
		default_dict = {
			"invoiced": 0.0,
			"paid": 0.0,
			"credit_note": 0.0,
			"outstanding": 0.0,
			"total_due": 0.0,
			"future_amount": 0.0,
			"sales_person": [],
			"party_type": row.party_type,
		}
		for i in self.range_numbers:
			range_key = f"range{i}"
			default_dict[range_key] = 0.0

		self.party_total.setdefault(
			row.party,
			frappe._dict(default_dict),
		)

	def set_party_details(self, row):
		self.party_total[row.party].currency = row.currency

		for key in ("territory", "customer_group", "supplier_group"):
			if row.get(key):
				self.party_total[row.party][key] = row.get(key, "")
		if row.sales_person:
			self.party_total[row.party].sales_person.append(row.get("sales_person", ""))

		if self.filters.sales_partner:
			self.party_total[row.party]["default_sales_partner"] = row.get("default_sales_partner", "")

	def adjust_ageing_fifo(self):
		"""
		Virtually apply unallocated payments (negative outstanding) to the oldest
		invoices (positive outstanding) on a per-party FIFO basis.

		Only ageing bucket distribution (range1..rangeN) and total_due are
		recalculated. Outstanding, invoiced, paid, credit_note, opening remain
		untouched so totals stay correct.
		"""
		party_entries = {}
		for entry in self.accounting_entries:
			party_entries.setdefault(entry.get("party"), []).append(entry)

		if self.filters.get("ageing_based_on") == "Due Date":
			date_field = "due_date"
		else:
			date_field = "posting_date"

		for party, entries in party_entries.items():
			if party not in self.party_total:
				continue

			# Skip parties with non-positive outstanding — advances exceed invoices
			# so FIFO would zero out all buckets. Leave original buckets for
			# redistribute_negative_ageing_buckets to handle after netting.
			if flt(self.party_total[party].outstanding) <= 0:
				continue

			invoices = [e for e in entries if flt(e.get("outstanding")) > 0]
			advances = [e for e in entries if flt(e.get("outstanding")) < 0]

			if not advances:
				continue

			advance_to_apply = abs(sum(flt(e.get("outstanding")) for e in advances))
			if advance_to_apply <= 0:
				continue

			invoices.sort(
				key=lambda x: getdate(x.get(date_field) or x.get("posting_date"))
			)

			for range_key in [f"range{i}" for i in self.range_numbers]:
				self.party_total[party][range_key] = 0.0

			for inv in invoices:
				inv_outstanding = flt(inv.get("outstanding"))

				if advance_to_apply > 0:
					reduction = min(advance_to_apply, inv_outstanding)
					inv_outstanding -= reduction
					advance_to_apply -= reduction

				if inv_outstanding > 0:
					entry_date = getdate(
						inv.get(date_field) or inv.get("posting_date")
					)
					if not entry_date:
						continue

					age = (getdate(self.age_as_on) - entry_date).days or 0

					if entry_date > getdate(self.age_as_on):
						continue

					bucket_index = next(
						(i for i, days in enumerate(self.ranges)
						 if cint(age) <= cint(days)),
						len(self.ranges),
					)
					range_key = f"range{bucket_index + 1}"
					self.party_total[party][range_key] += inv_outstanding

			self.party_total[party]["total_due"] = sum(
				self.party_total[party][f"range{i}"]
				for i in self.range_numbers
			)

	def get_columns(self):
		self.columns = []
		self.add_column(
			label=_("Party Type"),
			fieldname="party_type",
			fieldtype="Data",
			width=100,
		)
		self.add_column(
			label=_("Party"),
			fieldname="party",
			fieldtype="Dynamic Link",
			options="party_type",
			width=180,
		)

		if self.party_naming_by == "Naming Series":
			self.add_column(
				label=_("Supplier Name") if self.account_type == "Payable" else _("Customer Name"),
				fieldname="party_name",
				fieldtype="Data",
			)
			self.add_column(_("Opening Balance"), fieldname="opening")
			self.add_column(_("Outstanding Amount"), fieldname="outstanding")

		if self.filters.show_gl_balance:
			self.add_column(_("GL Balance"), fieldname="gl_balance")
			self.add_column(_("Difference"), fieldname="diff")

		self.setup_ageing_columns()
		self.add_column(label="Total Amount Due", fieldname="total_due")

		if self.filters.show_future_payments:
			self.add_column(label=_("Future Payment Amount"), fieldname="future_amount")
			self.add_column(label=_("Remaining Balance"), fieldname="remaining_balance")

		if self.account_type == "Receivable":
			
			self.add_column(
				label=_("Customer Group"),
				fieldname="customer_group",
				fieldtype="Link",
				options="Customer Group",
			)
			if self.filters.show_sales_person:
				self.add_column(label=_("Sales Person"), fieldname="sales_person", fieldtype="Data")

			if self.filters.sales_partner:
				self.add_column(label=_("Sales Partner"), fieldname="default_sales_partner", fieldtype="Data")

		else:
			self.add_column(
				label=_("Supplier Group"),
				fieldname="supplier_group",
				fieldtype="Link",
				options="Supplier Group",
			)


def get_gl_balance(report_date, company, account_type, party_type=None, include_internal=False):
	"""
	Get GL balance for parties filtered by account_type.
	For Receivable (Asset): debit - credit (positive = customer owes us)
	For Payable (Liability): credit - debit (positive = we owe supplier)

	Read from the same accounts and party types as the outstanding beside it (BNS internal branch
	pair left out), so Difference shows only Payment Ledger against General Ledger, and GL Balance
	is the Pure Party Trial Balance closing of the party.
	"""
	accounts = get_pure_accounts(company, (account_type,), include_internal=include_internal)

	if not accounts:
		return frappe._dict()

	party_types = list(party_type) if isinstance(party_type, (list, tuple)) else [party_type] if party_type else []

	# Compute net via a single (debit - credit) formula, flip sign in Python
	# for Payable accounts. Keeps the SQL free of f-string interpolation.
	gle = frappe.qb.DocType("GL Entry")
	query = (
		frappe.qb.from_(gle)
		.select(gle.party, (Sum(gle.debit) - Sum(gle.credit)).as_("balance"))
		.where(
			(gle.posting_date <= report_date)
			& (gle.account.isin(accounts))
			& (gle.company == company)
			& (gle.is_cancelled == 0)
		)
		.groupby(gle.party)
	)
	if party_types:
		query = query.where(gle.party_type.isin(party_types))
	balance_data = query.run(as_dict=True)

	sign = -1 if account_type == "Payable" else 1
	return frappe._dict([(d.party, sign * flt(d.balance)) for d in balance_data if d.party])
