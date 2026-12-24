"""
BNS Branch Accounting - branch fill hooks (Cost Center mode only).

In Cost Center mode every ledger row should carry a branch cost centre. These
doc_events fill it where the document itself knows the branch, and warn or
refuse where it cannot be one branch. A row counts as empty when its cost
centre is blank or the company default (`is_unallocated`), because ERPNext,
mint, warehousesuite and webshop fill the company default themselves.

In Location mode every function returns at once.
"""

from __future__ import annotations

import frappe
from frappe import _

from business_needed_solutions.bns_branch_accounting.branch import (
	get_branch_details,
	get_branch_for_warehouse,
	is_cost_center_mode,
	is_unallocated,
	set_branch,
)

SETTINGS = "BNS Branch Accounting Settings"

# Journal Entry voucher types a person posts by hand. Depreciation, exchange
# revaluation, exchange gain/loss, deferred revenue/expense, opening and
# inter-company entries are system or tool generated and never blocked.
MANUAL_JE_VOUCHER_TYPES = {
	"Journal Entry",
	"Bank Entry",
	"Cash Entry",
	"Credit Card Entry",
	"Debit Note",
	"Credit Note",
	"Contra Entry",
	"Write Off Entry",
}
# Desk requests that save or submit a document typed by a person.
MANUAL_REQUEST_CMDS = {
	"frappe.desk.form.save.savedocs",
	"frappe.desk.form.save.submit",
	"frappe.client.save",
	"frappe.client.submit",
	"frappe.client.insert",
}


def _set_row_branch(row, branch, company):
	if not branch or not is_unallocated(row.get("cost_center"), company):
		return
	row.cost_center = branch
	mirror = get_branch_details(branch).mirror
	if mirror and row.meta.has_field("location") and not row.get("location"):
		row.location = mirror


# ---------------------------------------------------------------------------
# Stock Entry
# ---------------------------------------------------------------------------


def fill_stock_entry(doc, method=None):
	"""Row cost centre from its warehouse. ERPNext posts both sides of a row to
	one cost centre, so a row moving stock between branches is refused."""
	if not is_cost_center_mode():
		return
	for row in doc.get("items") or []:
		source = get_branch_for_warehouse(row.get("s_warehouse"))
		target = get_branch_for_warehouse(row.get("t_warehouse"))
		if source and target and source != target:
			frappe.throw(
				_(
					"Row {0}: warehouse {1} belongs to branch {2} and warehouse {3} to branch {4}. "
					"A Stock Entry posts both sides of a row to one cost centre; move stock between "
					"branches with an internal Delivery Note instead."
				).format(row.idx, row.s_warehouse, source, row.t_warehouse, target),
				title=_("Stock Entry Across Branches"),
			)
		_set_row_branch(row, source or target, doc.company)


# ---------------------------------------------------------------------------
# Stock Reconciliation
# ---------------------------------------------------------------------------


def fill_stock_reconciliation(doc, method=None):
	"""ERPNext has only a header cost centre here: set it from the warehouses."""
	if not is_cost_center_mode():
		return
	branches = {b for b in (get_branch_for_warehouse(r.get("warehouse")) for r in doc.get("items") or []) if b}
	if len(branches) > 1:
		frappe.throw(
			_(
				"The warehouses in this Stock Reconciliation belong to different branches ({0}). "
				"Split it into one Stock Reconciliation per branch."
			).format(", ".join(sorted(branches))),
			title=_("Stock Reconciliation Across Branches"),
		)
	if branches and is_unallocated(doc.get("cost_center"), doc.company):
		_set_row_branch(doc, branches.pop(), doc.company)


# ---------------------------------------------------------------------------
# Landed Cost Voucher
# ---------------------------------------------------------------------------

_RECEIPT_ITEM_DOCTYPE = {
	"Purchase Receipt": "Purchase Receipt Item",
	"Purchase Invoice": "Purchase Invoice Item",
	"Stock Entry": "Stock Entry Detail",
	"Subcontracting Receipt": "Subcontracting Receipt Item",
}


def fill_landed_cost_voucher(doc, method=None):
	"""Row cost centre from the receipt row it lands on."""
	if not is_cost_center_mode():
		return
	for row in doc.get("items") or []:
		item_dt = _RECEIPT_ITEM_DOCTYPE.get(row.get("receipt_document_type"))
		if not item_dt or not row.get("purchase_receipt_item"):
			continue
		branch = frappe.db.get_value(item_dt, row.purchase_receipt_item, "cost_center")
		if branch and not is_unallocated(branch, doc.company):
			_set_row_branch(row, branch, doc.company)


# ---------------------------------------------------------------------------
# Payment Entry
# ---------------------------------------------------------------------------

_PE_REFERENCE_DOCTYPES = ("Sales Invoice", "Purchase Invoice", "Sales Order", "Purchase Order")


def fill_payment_entry(doc, method=None):
	"""One branch across the referenced invoices: use it. Several: warn and
	suggest one entry per branch. None: leave it to the user."""
	if not is_cost_center_mode():
		return
	branches = set()
	for ref in doc.get("references") or []:
		if ref.get("reference_doctype") not in _PE_REFERENCE_DOCTYPES or not ref.get("reference_name"):
			continue
		cc = frappe.db.get_value(ref.reference_doctype, ref.reference_name, "cost_center")
		if not is_unallocated(cc, doc.company):
			branches.add(cc)
	if len(branches) == 1:
		if is_unallocated(doc.get("cost_center"), doc.company):
			set_branch(doc, next(iter(branches)))
	elif len(branches) > 1:
		frappe.msgprint(
			_(
				"This payment settles documents of several branches ({0}). Its cost centre stays {1}; "
				"for branch-wise accounts, make one Payment Entry per branch."
			).format(", ".join(sorted(branches)), doc.get("cost_center") or _("blank")),
			title=_("Payment Across Branches"),
			indicator="orange",
		)


# ---------------------------------------------------------------------------
# Journal Entry
# ---------------------------------------------------------------------------


def fill_journal_entry(doc, method=None):
	"""Empty rows take the entry's Branch, then the account's default branch."""
	if not is_cost_center_mode():
		return
	header = doc.get("branch_cost_center")
	for row in doc.get("accounts") or []:
		if not is_unallocated(row.get("cost_center"), doc.company):
			continue
		branch = header or frappe.get_cached_value("Account", row.account, "default_branch_cost_center")
		if branch:
			_set_row_branch(row, branch, doc.company)


def is_manual_entry(doc) -> bool:
	"""True only for an entry a person typed and saved or submitted in the desk.

	Never true in a background job, scheduler, import, patch, migrate or install,
	for a REST/API call, for system-generated entries, or for voucher types that
	the system or a tool posts (depreciation, revaluation, exchange gain/loss,
	deferred revenue/expense, opening, inter-company).
	"""
	flags = frappe.flags
	if flags.in_import or flags.in_patch or flags.in_migrate or flags.in_install:
		return False
	if doc.get("is_system_generated") or doc.flags.get("ignore_branch_block"):
		return False
	if doc.get("voucher_type") not in MANUAL_JE_VOUCHER_TYPES:
		return False
	if getattr(frappe.local, "job", None):
		return False
	request = getattr(frappe.local, "request", None)
	if not request:
		return False
	cmd = (getattr(frappe.local, "form_dict", None) or {}).get("cmd")
	return cmd in MANUAL_REQUEST_CMDS


def block_unallocated_manual_journal_entry(doc, method=None):
	"""before_submit: with the setting on, refuse a hand-made entry whose Profit
	and Loss rows have no branch."""
	if not is_cost_center_mode():
		return
	if not frappe.db.get_single_value(SETTINGS, "block_unallocated_manual_je"):
		return
	if not is_manual_entry(doc):
		return
	missing = [
		row.idx
		for row in doc.get("accounts") or []
		if frappe.get_cached_value("Account", row.account, "report_type") == "Profit and Loss"
		and is_unallocated(row.get("cost_center"), doc.company)
	]
	if missing:
		frappe.throw(
			_(
				"Rows {0} post to Profit and Loss accounts without a branch. Set the entry's Branch or "
				"each row's cost centre."
			).format(", ".join(str(i) for i in missing)),
			title=_("Branch Required"),
		)
