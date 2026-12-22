# Copyright (c) 2026, Business Needed Solutions
# License: Commercial

"""
POD Dashboard API

Provides data and actions for the POD (Proof of Delivery) Dashboard page.
Shows submitted Sales Invoices whose POD is not complete, and allows updating the
delivered qty, POD date, attachment and remarks (the status is derived from the qty).

Performance notes (Sales Invoice is a very wide table, so cost = rows read):
  * the four cards and the row total come from ONE query (get_pod_kpis), not five
  * sales orders for the page are fetched with one grouped query, not one subquery per row
  * the Sales Order owner filter is resolved to invoice names first, so the main query
    reads those invoices by primary key instead of scanning the table
  * paging to another page can skip the counts entirely (skip_counts)
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

from business_needed_solutions.business_needed_solutions.overrides.pod_details import (
	INTERNAL_CUSTOMER_EXCLUSION_SQL,
	POD_PENDING_SQL,
	POD_STATUSES,
	apply_pod_rules,
	get_pod_kpis,
	is_pod_complete,
)

MAX_PAGE_LENGTH = 1000


# -------------------------------------------------------------------
# Permission gates — reuse same pattern as bns_dashboard.py
# -------------------------------------------------------------------


def _require_dashboard_access():
	"""Ensures the user has the required roles to access the POD Dashboard."""
	# Auto-create POD Dashboard User role if it doesn't exist
	if not frappe.db.exists("Role", "POD Dashboard User"):
		frappe.get_doc({"doctype": "Role", "role_name": "POD Dashboard User"}).insert(ignore_permissions=True)

	allowed_roles = ["POD Dashboard User", "Accounts User", "Accounts Manager", "System Manager", "Administrator"]
	user_roles = frappe.get_roles()
	if not any(r in user_roles for r in allowed_roles):
		frappe.throw(
			_(
				"You do not have permission to access the POD Dashboard. "
				"Please ask an administrator to assign the 'POD Dashboard User' role."
			),
			frappe.PermissionError,
		)


def _default_company():
	return frappe.defaults.get_user_default("Company") or frappe.defaults.get_global_default("company")


def _invoices_of_sales_order_owner(owner):
	"""
	Names of the Sales Invoices billed against Sales Orders created by `owner`.

	Two cheap indexed lookups (Sales Order by owner, then Sales Invoice Item by
	sales_order). Folding this into the main query as EXISTS / IN (subquery) makes
	MariaDB scan every wide Sales Invoice row once per count.
	"""
	sales_orders = frappe.db.sql_list("SELECT name FROM `tabSales Order` WHERE owner = %s", (owner,))
	if not sales_orders:
		return []
	return frappe.db.sql_list(
		"""
		SELECT DISTINCT parent FROM `tabSales Invoice Item`
		WHERE sales_order IN %(sales_orders)s AND parenttype = 'Sales Invoice'
		""",
		{"sales_orders": tuple(sales_orders)},
	)


def _sales_orders_by_invoice(invoice_names):
	"""{invoice: 'SO-1, SO-2'} for the invoices on the page, in a single query."""
	if not invoice_names:
		return {}
	rows = frappe.db.sql(
		"""
		SELECT parent, GROUP_CONCAT(DISTINCT sales_order ORDER BY sales_order SEPARATOR ', ')
		FROM `tabSales Invoice Item`
		WHERE parent IN %(names)s AND parenttype = 'Sales Invoice'
			AND sales_order IS NOT NULL AND sales_order != ''
		GROUP BY parent
		""",
		{"names": tuple(invoice_names)},
	)
	return dict(rows)


# -------------------------------------------------------------------
# Read API
# -------------------------------------------------------------------


@frappe.whitelist()
def get_pending_pod_invoices(
	company=None,
	fiscal_year=None,
	from_date=None,
	to_date=None,
	customer=None,
	pod_status=None,
	sales_order_owner=None,
	start=0,
	page_length=500,
	skip_counts=0,
	search_name=None,
	search_customer=None,
	search_posting_date=None,
	search_pod_status=None,
	search_pod_date=None,
	search_pod_attachment=None,
):
	"""
	Return submitted Sales Invoices whose POD is not complete, with the card counts.

	With a real POD status filter (Delivered / Partially Delivered / Not Delivered) the
	list is every invoice with that status, complete or not. `skip_counts` leaves the
	counts out (the page keeps the ones it has) for when the user only changes page.
	"""
	_require_dashboard_access()

	company = company or _default_company()
	start = max(cint(start), 0)
	page_length = min(cint(page_length) or 500, MAX_PAGE_LENGTH)
	skip_counts = cint(skip_counts)

	if fiscal_year and not (from_date and to_date):
		fy = frappe.db.get_value("Fiscal Year", fiscal_year, ["year_start_date", "year_end_date"])
		if fy and fy[0] and fy[1]:
			from_date, to_date = fy

	where_conds = [
		"si.docstatus = 1",
		"si.is_return = 0",  # credit notes carry no proof of delivery
		"si.gst_category != 'Unregistered'",
		INTERNAL_CUSTOMER_EXCLUSION_SQL,
	]
	params = {}

	if company:
		where_conds.append("si.company = %(company)s")
		params["company"] = company

	if from_date:
		where_conds.append("si.posting_date >= %(from_date)s")
		params["from_date"] = from_date
	if to_date:
		where_conds.append("si.posting_date <= %(to_date)s")
		params["to_date"] = to_date

	if customer:
		where_conds.append("si.customer = %(customer)s")
		params["customer"] = customer

	if pod_status:
		if pod_status == "Missing":
			where_conds.append("(si.bns_pod_status IS NULL OR si.bns_pod_status = '')")
		else:
			where_conds.append("si.bns_pod_status = %(pod_status)s")
			params["pod_status"] = pod_status

	# Only invoices billed against a Sales Order created by this user
	if sales_order_owner:
		owner_invoices = _invoices_of_sales_order_owner(sales_order_owner)
		if not owner_invoices:
			return _empty_result(skip_counts)
		where_conds.append("si.name IN %(owner_invoices)s")
		params["owner_invoices"] = tuple(owner_invoices)

	# Quick column searches
	if search_name:
		where_conds.append("si.name LIKE %(search_name)s")
		params["search_name"] = f"%{search_name}%"
	if search_customer:
		where_conds.append("si.customer_name LIKE %(search_customer)s")
		params["search_customer"] = f"%{search_customer}%"
	if search_posting_date:
		where_conds.append("si.posting_date LIKE %(search_posting_date)s")
		params["search_posting_date"] = f"%{search_posting_date}%"
	if search_pod_status:
		where_conds.append("si.bns_pod_status LIKE %(search_pod_status)s")
		params["search_pod_status"] = f"%{search_pod_status}%"
	if search_pod_date:
		where_conds.append("si.bns_pod_date LIKE %(search_pod_date)s")
		params["search_pod_date"] = f"%{search_pod_date}%"
	if search_pod_attachment:
		where_conds.append("si.bns_pod_attachment LIKE %(search_pod_attachment)s")
		params["search_pod_attachment"] = f"%{search_pod_attachment}%"

	# Default view is the pending worklist. When the user filters on a real POD
	# status they are asking "show me everything with this status", complete
	# or not, so the pending condition is dropped for the list.
	status_view = pod_status in POD_STATUSES
	list_where = list(where_conds) if status_view else [*where_conds, POD_PENDING_SQL]

	# Counts first: when nothing matches, the (wide-row) list query is skipped entirely
	counts = None
	if not skip_counts:
		kpis = get_pod_kpis(where_conds, params)
		counts = {
			# rows in the list (drives pagination)
			"total": kpis["listed_all"] if status_view else kpis["pending"],
			# the cards do not depend on which list is showing
			"total_pending": kpis["pending"],
			"total_done": kpis["done"],
			"total_pending_all_missing": kpis["all_missing"],
			"total_partial": kpis["partial"],
		}
		if not counts["total"]:
			return {"invoices": [], **counts}

	# Name is the tie-breaker: posting_date alone is not unique, and without a total
	# order LIMIT/OFFSET pages can repeat or skip invoices.
	invoices = frappe.db.sql(
		f"""
		SELECT
			si.name,
			si.customer,
			si.customer_name,
			si.posting_date,
			si.grand_total,
			si.currency,
			si.total_qty,
			si.bns_pod_status,
			si.bns_pod_delivered_qty,
			si.bns_pod_date,
			si.bns_pod_attachment,
			si.bns_pod_remarks,
			si.po_no,
			si.po_date,
			addr.city,
			addr.state
		FROM `tabSales Invoice` si
		LEFT JOIN `tabAddress` addr ON si.customer_address = addr.name
		WHERE {" AND ".join(list_where)}
		ORDER BY si.posting_date DESC, si.name DESC
		LIMIT {start}, {page_length}
		""",
		params,
		as_dict=True,
	)

	sales_orders = _sales_orders_by_invoice([inv.name for inv in invoices])
	for inv in invoices:
		inv["sales_orders"] = sales_orders.get(inv.name)

	return {"invoices": invoices, **(counts or {})}


def _empty_result(skip_counts):
	result = {"invoices": []}
	if not skip_counts:
		result.update(
			{
				"total": 0,
				"total_pending": 0,
				"total_done": 0,
				"total_pending_all_missing": 0,
				"total_partial": 0,
			}
		)
	return result


# -------------------------------------------------------------------
# Write API
# -------------------------------------------------------------------


@frappe.whitelist()
def save_pod_details(
	sales_invoice,
	delivered_qty=None,
	pod_date=None,
	pod_attachment=None,
	remarks=None,
	pod_status=None,  # ignored: the status is derived from the quantities
):
	"""
	Save POD fields on the given Sales Invoice using db.set_value.
	This works on submitted documents without triggering full document validation.

	The status is not taken from the caller. It is worked out from the delivered
	qty against the invoice qty (see overrides/pod_details.py). A blank
	delivered_qty leaves the stored qty and status untouched, so a row can be
	saved in parts.

	Args:
		sales_invoice (str): Name of the Sales Invoice
		delivered_qty (float|str): Delivered quantity, blank to leave unchanged
		pod_date (str): Date string YYYY-MM-DD (or blank)
		pod_attachment (str): URL/path of the attachment (or blank)
		remarks (str): Free text (or blank)

	Returns:
		dict: {success, all_filled, status, difference_qty}
	"""
	_require_dashboard_access()

	si = frappe.db.get_value(
		"Sales Invoice",
		sales_invoice,
		["docstatus", "total_qty", "bns_pod_status", "bns_pod_delivered_qty"],
		as_dict=True,
	)
	if not si:
		frappe.throw(_("Sales Invoice {0} not found.").format(sales_invoice))

	# Security guard: only submitted invoices
	if si.docstatus != 1:
		frappe.throw(_("POD details can only be updated for submitted Sales Invoices."))

	status = si.bns_pod_status or ""
	delivered = flt(si.bns_pod_delivered_qty)
	values = {
		"bns_pod_date": pod_date or None,
		"bns_pod_attachment": pod_attachment or "",
		"bns_pod_remarks": remarks or "",
		"bns_pod_invoice_qty": flt(si.total_qty),
	}

	if delivered_qty not in (None, ""):
		delivered = flt(delivered_qty)
		# A qty typed on the dashboard is deliberate, so 0 means Not Delivered
		status, __ = apply_pod_rules(si.total_qty, delivered, status, zero_means_not_delivered=True)
		values["bns_pod_status"] = status
		values["bns_pod_delivered_qty"] = delivered

	difference = flt(si.total_qty) - delivered
	values["bns_pod_difference_qty"] = difference

	# Use frappe.db.set_value to surgically update ONLY the POD fields.
	# DO NOT use doc.save() here — submitted Sales Invoices have many validate/
	# before_save hooks (internal customer checks, GST validations, etc.) that
	# modify unrelated fields, which then appear as dirty/"Not Saved" on next open.
	frappe.db.set_value("Sales Invoice", sales_invoice, values, update_modified=False)
	frappe.db.commit()

	# Programmatically link the file attachment if uploaded as unattached
	if pod_attachment:
		file_doc = frappe.db.get_value(
			"File",
			{"file_url": pod_attachment, "attached_to_name": ("in", ["", None])},
			"name",
		)
		if file_doc:
			frappe.db.set_value(
				"File",
				file_doc,
				{"attached_to_doctype": "Sales Invoice", "attached_to_name": sales_invoice},
				update_modified=False,
			)

	return {
		"success": True,
		"all_filled": is_pod_complete(status, delivered, pod_date, pod_attachment),
		"status": status,
		"difference_qty": difference,
	}
