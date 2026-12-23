# Copyright (c) 2026, Business Needed Solutions
# License: Commercial

"""
Proof of Delivery (POD) rules for Sales Invoice.

One place for the quantity logic, used by the POD Dashboard, the BNS Dashboard
POD cards and the Sales Invoice form hook, so they can never disagree.

Fields (Sales Invoice custom fields):
  bns_pod_invoice_qty     read-only copy of total_qty
  bns_pod_delivered_qty   entered by the user
  bns_pod_difference_qty  read-only, invoice qty - delivered qty
  bns_pod_status          derived from the quantities
  bns_pod_date, bns_pod_attachment, bns_pod_remarks

Status from quantities:
  delivered == invoice qty          -> Delivered
  0 < delivered < invoice qty       -> Partially Delivered
  delivered == 0 (entered)          -> Not Delivered
  delivered > invoice qty           -> refused

An invoice is complete when it has a status and a POD date, and, unless the
status is Not Delivered, an attachment and a delivered qty above zero.
"""

import frappe
from frappe import _
from frappe.utils import cint, flt

POD_STATUSES = ("Delivered", "Partially Delivered", "Not Delivered")

# SQL twins of is_pod_complete(); the Sales Invoice table must be aliased `si`.
POD_COMPLETE_SQL = """(
	si.bns_pod_status IN ('Delivered', 'Partially Delivered', 'Not Delivered')
	AND si.bns_pod_date IS NOT NULL
	AND (
		si.bns_pod_status = 'Not Delivered'
		OR (IFNULL(si.bns_pod_attachment, '') != '' AND IFNULL(si.bns_pod_delivered_qty, 0) > 0)
	)
)"""
POD_PENDING_SQL = f"(NOT IFNULL({POD_COMPLETE_SQL}, 0))"


# Nothing entered yet: no status, date, qty or attachment.
POD_ALL_MISSING_SQL = """(
	IFNULL(si.bns_pod_status, '') = ''
	AND si.bns_pod_date IS NULL
	AND IFNULL(si.bns_pod_delivered_qty, 0) = 0
	AND IFNULL(si.bns_pod_attachment, '') = ''
)"""

# Internal (inter-branch) customers carry no proof of delivery. A subquery keeps the
# filter in one round trip instead of fetching the customer list first.
INTERNAL_CUSTOMER_EXCLUSION_SQL = (
	"si.customer NOT IN (SELECT c.name FROM `tabCustomer` c "
	"WHERE c.is_internal_customer = 1 OR c.is_bns_internal_customer = 1)"
)


def get_pod_kpis(where_conds, params):
	"""
	All four dashboard cards plus the row total in ONE pass over Sales Invoice.

	Sales Invoice is a very wide table, so the cost is reading its rows, not the
	arithmetic: one query with conditional sums replaces five separate scans.
	"""
	row = frappe.db.sql(
		f"""
		SELECT
			COUNT(*) AS listed_all,
			SUM(CASE WHEN {POD_PENDING_SQL} THEN 1 ELSE 0 END) AS pending,
			SUM(CASE WHEN si.bns_pod_status = 'Delivered' AND {POD_COMPLETE_SQL} THEN 1 ELSE 0 END) AS done,
			SUM(CASE WHEN {POD_ALL_MISSING_SQL} THEN 1 ELSE 0 END) AS all_missing,
			SUM(CASE WHEN si.bns_pod_status = 'Partially Delivered' THEN 1 ELSE 0 END) AS partial
		FROM `tabSales Invoice` si
		WHERE {" AND ".join(where_conds)}
		""",
		params,
		as_dict=True,
	)[0]
	# SUM() over no rows is NULL
	return {key: cint(value) for key, value in row.items()}


def _qty_precision():
	return cint(frappe.get_system_settings("float_precision")) or 3


def is_pod_complete(status, delivered_qty, pod_date, attachment):
	"""Python twin of POD_COMPLETE_SQL."""
	if status not in POD_STATUSES or not pod_date:
		return False
	if status == "Not Delivered":
		return True
	return bool(attachment) and flt(delivered_qty) > 0


def apply_pod_rules(total_qty, delivered_qty, status, zero_means_not_delivered=False):
	"""
	Validate the delivered qty and work out the status.

	Returns (status, difference_qty). `zero_means_not_delivered` is for callers
	that know the qty was typed in (the dashboard); on the invoice form a 0 is
	also the untouched default, so there the status is left as the user set it.
	"""
	precision = _qty_precision()
	total = flt(total_qty, precision)
	qty = flt(delivered_qty, precision)

	if qty < 0:
		frappe.throw(_("Delivered Qty cannot be negative."))
	if qty > total:
		frappe.throw(
			_("Delivered Qty {0} cannot be more than the Invoice Qty {1}.").format(qty, total)
		)

	status = status or ""
	if qty > 0:
		status = "Delivered" if qty == total else "Partially Delivered"
	elif zero_means_not_delivered:
		status = "Not Delivered"
	elif status in ("Delivered", "Partially Delivered"):
		frappe.throw(_("Enter the Delivered Qty for a {0} invoice.").format(_(status)))

	return status, flt(total - qty, precision)


def sync_pod_fields(doc, method=None):
	"""Sales Invoice before_submit / before_update_after_submit: keep POD fields consistent."""
	# A return (credit note) carries no POD, and its qty is negative, so the rules below
	# would call a 0 delivered qty "more than" the invoice qty.
	if doc.get("is_return"):
		return

	status, difference = apply_pod_rules(
		doc.total_qty, doc.get("bns_pod_delivered_qty"), doc.get("bns_pod_status")
	)
	doc.bns_pod_invoice_qty = flt(doc.total_qty)
	doc.bns_pod_status = status
	doc.bns_pod_difference_qty = difference
