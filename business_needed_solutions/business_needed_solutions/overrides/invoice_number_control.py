"""Invoice number control (BNS Settings > Document Numbering).

A number belongs to the month in which it was taken. GSTR-1 Table 13 reports,
per series and month, the from and to number, the total and the cancelled
count, so a number must not move to another month and must not disappear.

Two switches, both off by default:

1. Amended Documents. Listed document types get a "Default Naming" row in
   Frappe's Amended Document Naming Settings, so an amendment takes the next
   normal number instead of "<old>-1". Only rows for documents BNS listed are
   ever added or removed; Frappe's global default is never changed.

2. Unsubmitted Invoices. For covered documents (Sales Invoice, including
   credit and debit notes) dated on or after Apply From:
   - a draft keeps the date of its month; moving it to another month is
     refused;
   - after the month end plus the days allowed (the month is "closed"),
     saving or submitting it is refused, and a nightly job discards it
     (Frappe's Document.discard: docstatus 2, no ledger, no e-invoice);
   - a new, copied or amended invoice is dated in the current month;
   - a covered invoice can never be deleted (draft, void or cancelled).
   Opening invoices and marketplace invoices that carry the marketplace's own
   number are not covered.
"""

from __future__ import annotations

import calendar
from datetime import date

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, formatdate, get_last_day, getdate, nowdate

SETTINGS = "BNS Settings"
NAMING_SETTINGS = "Document Naming Settings"
AMENDED_ROWS = "Amended Document Naming Settings"
DEFAULT_NAMING = "Default Naming"
MAX_DAYS = 10

# "Add Major Documents" in BNS Settings.
MAJOR_DOCUMENTS = (
	"Sales Invoice",
	"Purchase Invoice",
	"Sales Order",
	"Purchase Order",
	"Delivery Note",
	"Purchase Receipt",
	"Quotation",
	"Material Request",
	"Journal Entry",
	"Payment Entry",
	"Stock Entry",
)

# Documents the month rules cover. Self-invoices for reverse charge purchases
# and job work challans, which Table 13 also counts, can be added here later.
COVERED_DOCTYPES = ("Sales Invoice",)


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def discard_available() -> bool:
	return callable(getattr(Document, "discard", None))


def validate_settings(doc) -> None:
	"""BNS Settings.validate: refuse a Document Numbering setup that cannot work."""
	_validate_void_settings(doc)
	_validate_amend_settings(doc)


def _validate_void_settings(doc) -> None:
	if not cint(doc.get("void_unsubmitted_invoices")):
		return
	title = _("Unsubmitted Invoices")
	if not discard_available():
		frappe.throw(
			_("This Frappe version cannot discard a draft, so drafts cannot become void. Update Frappe first."),
			title=title,
		)
	apply_from = doc.get("void_apply_from")
	if not apply_from:
		frappe.throw(_("Set Apply From to the first day of a month."), title=title)
	if getdate(apply_from).day != 1:
		frappe.throw(_("Apply From must be the first day of a month."), title=title)
	days = doc.get("void_days_after_month_end")
	if days is None or (isinstance(days, str) and not days.strip()):
		frappe.throw(_("Set Days Allowed After Month End (0 to {0}).").format(MAX_DAYS), title=title)
	try:
		days = int(str(days).strip())
	except ValueError:
		days = -1
	if not 0 <= days <= MAX_DAYS:
		frappe.throw(
			_("Days Allowed After Month End must be 0 to {0}: the monthly GSTR-1 is due on the 11th.").format(
				MAX_DAYS
			),
			title=title,
		)


def _listed(doc) -> list[str]:
	out = []
	for row in (doc.get("amend_new_number_doctypes") or []) if doc else []:
		dt = row.get("document_type")
		if dt and dt not in out:
			out.append(dt)
	return out


def running_number_problem(doctype: str) -> str | None:
	"""Why `doctype` cannot take the next number on amendment, or None."""
	if not frappe.db.exists("DocType", doctype):
		return _("{0} does not exist.").format(doctype)
	meta = frappe.get_meta(doctype)
	if not meta.is_submittable:
		return _("{0} cannot be amended: it is not submitted and cancelled.").format(doctype)
	autoname = (meta.autoname or "").strip().lower()
	if not (autoname.startswith("naming_series:") or autoname.startswith("format:")):
		return _("{0} has no running number of its own (it is named by hand, by a field or by its own code).").format(
			doctype
		)
	from frappe.model.base_document import get_controller

	if "autoname" in vars(get_controller(doctype)):
		return _("{0} is named by its own code, so it keeps its amendment naming.").format(doctype)
	return None


def _validate_amend_settings(doc) -> None:
	if not cint(doc.get("amend_with_new_number")):
		return
	title = _("Amended Documents")
	listed = _listed(doc)
	if not listed:
		frappe.throw(_("Add the documents that should take a new number, or switch this off."), title=title)
	for doctype in listed:
		problem = running_number_problem(doctype)
		if problem:
			frappe.throw(_("Remove {0} from the list. {1}").format(frappe.bold(doctype), problem), title=title)


def on_settings_update(doc) -> None:
	"""BNS Settings.on_update: write the amendment rules into Frappe."""
	before = doc.get_doc_before_save()
	sync_amended_naming(
		old=_listed(before) if before and cint(before.get("amend_with_new_number")) else [],
		new=_listed(doc) if cint(doc.get("amend_with_new_number")) else [],
	)


def sync_amended_naming(old: list[str], new: list[str]) -> None:
	"""Make Frappe's amendment rules match the BNS list.

	Adds or sets "Default Naming" for every document in `new`; removes the rows
	of documents that were in `old` (BNS's previous list) but not in `new`, and
	only while they still hold BNS's "Default Naming". Rows for any other
	document and Frappe's default are left alone.
	"""
	if not old and not new:
		return
	dns = frappe.get_doc(NAMING_SETTINGS)
	rows = {row.document_type: row for row in dns.amend_naming_override}
	changed = False
	for doctype in new:
		row = rows.get(doctype)
		if row is None:
			dns.append("amend_naming_override", {"document_type": doctype, "action": DEFAULT_NAMING})
			changed = True
		elif row.action != DEFAULT_NAMING:
			row.action = DEFAULT_NAMING
			changed = True
	drop = {dt for dt in old if dt not in new and dt in rows and rows[dt].action == DEFAULT_NAMING}
	if drop:
		# Frappe's method below deletes such rows with a delete-permission check
		# that only Administrator passes; System Manager owns these settings, so
		# BNS deletes the rows it added itself.
		for row in dns.amend_naming_override:
			if row.document_type in drop:
				frappe.delete_doc(AMENDED_ROWS, row.name, ignore_permissions=True)
		dns.amend_naming_override = [r for r in dns.amend_naming_override if r.document_type not in drop]
		changed = True
	if not changed:
		return
	# Frappe's own method: it stores the table (and the default it already has).
	dns.update_amendment_rule()
	stored = {
		r.document_type: r.action
		for r in frappe.get_all(
			AMENDED_ROWS, filters={"parenttype": NAMING_SETTINGS}, fields=["document_type", "action"]
		)
	}
	missing = [dt for dt in new if stored.get(dt) != DEFAULT_NAMING]
	left = [dt for dt in drop if dt in stored]
	if missing or left:
		frappe.throw(
			_("Document Naming Settings did not store the amendment rule for {0}. Try again.").format(
				", ".join(missing + left)
			)
		)


@frappe.whitelist()
def get_amend_rule_status() -> list[dict]:
	"""For each listed document: the rule Frappe holds now, and whether it differs."""
	frappe.has_permission(SETTINGS, "read", throw=True)
	settings = frappe.get_cached_doc(SETTINGS)
	held = {
		r.document_type: r.action
		for r in frappe.get_all(AMENDED_ROWS, filters={"parenttype": NAMING_SETTINGS}, fields=["document_type", "action"])
	}
	default = frappe.db.get_single_value(NAMING_SETTINGS, "default_amend_naming") or "Amend Counter"
	out = []
	for doctype in _listed(settings):
		action = held.get(doctype) or default
		out.append(
			{
				"document_type": doctype,
				"action": action,
				"from_default": doctype not in held,
				"differs": bool(cint(settings.amend_with_new_number)) and action != DEFAULT_NAMING,
			}
		)
	return out


@frappe.whitelist()
def get_major_documents() -> list[str]:
	return [dt for dt in MAJOR_DOCUMENTS if frappe.db.exists("DocType", dt)]


# ---------------------------------------------------------------------------
# Month rules for covered invoices
# ---------------------------------------------------------------------------

DRAFT, CANCELLED = 0, 2
BATCH_SIZE = 10
QUEUE_ABOVE = 50


def _void_settings():
	"""(apply_from, days) when the void rule is on, else None."""
	s = frappe.get_cached_doc(SETTINGS)
	if not cint(s.get("void_unsubmitted_invoices")) or not s.get("void_apply_from"):
		return None
	if s.get("void_days_after_month_end") in (None, ""):
		return None
	return getdate(s.void_apply_from), cint(s.void_days_after_month_end)


def _today() -> date:
	"""The site's date (not the browser's)."""
	return getdate(nowdate())


def _month(d) -> tuple[int, int]:
	d = getdate(d)
	return d.year, d.month


def _first_of_month(d) -> date:
	d = getdate(d)
	return date(d.year, d.month, 1)


def last_allowed_day(posting_date, days: int) -> date:
	"""Last day of the posting date's month plus the days allowed."""
	return getdate(add_days(get_last_day(posting_date), cint(days)))


def is_closed(posting_date, days: int, today=None) -> bool:
	return (today or _today()) > last_allowed_day(posting_date, days)


def closed_through(today, days: int) -> date:
	"""Last day of the latest closed month on `today`."""
	prev_end = getdate(add_days(_first_of_month(today), -1))
	if getdate(today) > last_allowed_day(prev_end, days):
		return prev_end
	return getdate(add_days(_first_of_month(prev_end), -1))


def _covered(doc, posting_date, rule=None) -> bool:
	"""True when the month rules apply to this invoice dated `posting_date`."""
	if doc.doctype not in COVERED_DOCTYPES:
		return False
	rule = rule or _void_settings()
	if not rule or not posting_date:
		return False
	if doc.get("is_opening") == "Yes" or cint(doc.get("bns_outside_series")):
		return False
	return getdate(posting_date) >= rule[0]


def _void_date_text(posting_date, days) -> str:
	return formatdate(last_allowed_day(posting_date, days), "dd-MM-yyyy")


def before_insert(doc, method=None):
	"""Sales Invoice before_insert: runs before the number is taken."""
	# A number given from outside (for example a marketplace's own invoice
	# number, pinned by ecom_import_tool) is not one of our running numbers.
	doc.bns_outside_series = 1 if (doc.flags.get("name_set") and doc.name) else 0
	doc.bns_void_reason = None  # amending copies it
	if not doc.get("amended_from"):
		return
	rule = _void_settings()
	if not _covered(doc, doc.posting_date, rule):
		return
	today = _today()
	if _month(doc.posting_date) == _month(today):
		return
	old = formatdate(doc.posting_date)
	now = frappe.utils.now_datetime()
	doc.set_posting_time = 1
	doc.posting_date = today
	doc.posting_time = now.strftime("%H:%M:%S")
	# Recalculated from the new date by ERPNext; an old due date would fail.
	doc.due_date = None
	doc.payment_schedule = []
	frappe.msgprint(
		_("This amendment is dated today ({0}), not {1}: a new number belongs to the month it is taken in.").format(
			formatdate(today), old
		),
		alert=True,
	)


def before_validate(doc, method=None):
	"""Sales Invoice before_validate: keep a draft in its month; refuse closed months."""
	rule = _void_settings()
	if not rule:
		return
	today = _today()
	if doc.is_new():
		target = doc.posting_date if cint(doc.get("set_posting_time")) else today
		if _covered(doc, target, rule) and _month(target) != _month(today):
			frappe.throw(
				_("A new invoice must be dated in the current month ({0}). Change the date to this month.").format(
					formatdate(today, "MMMM yyyy")
				),
				title=_("Date Not Allowed"),
			)
		return
	saved = frappe.db.get_value(
		doc.doctype, doc.name, ["posting_date", "posting_time", "docstatus"], as_dict=True
	)
	if not saved or saved.docstatus != DRAFT or not _covered(doc, saved.posting_date, rule):
		return
	old = getdate(saved.posting_date)
	if not cint(doc.get("set_posting_time")):
		if _month(today) == _month(old):
			return_date = today  # ERPNext resets the date to today, still this month
		else:
			# ERPNext would move it to today: keep it in its own month.
			doc.posting_date = old
			doc.posting_time = saved.posting_time
			doc.set_posting_time = 1
			return_date = old
	else:
		return_date = getdate(doc.posting_date)
	if _month(return_date) != _month(old):
		frappe.throw(
			_("This draft belongs to {0}. It cannot be moved to another month: make a new invoice instead.").format(
				formatdate(old, "MMMM yyyy")
			),
			title=_("Date Not Allowed"),
		)
	if is_closed(old, rule[1], today):
		frappe.throw(
			_("{0} is closed for invoices since {1}. This draft becomes void: make a new invoice instead.").format(
				formatdate(old, "MMMM yyyy"), _void_date_text(old, rule[1])
			),
			title=_("Month Closed"),
		)


def on_trash(doc, method=None):
	"""Sales Invoice on_trash: a covered invoice keeps its number for GSTR-1."""
	if not _covered(doc, frappe.db.get_value(doc.doctype, doc.name, "posting_date") or doc.posting_date):
		return
	if doc.docstatus == DRAFT:
		message = _("Sales Invoice {0} keeps its number for GSTR-1 and cannot be deleted. Use Discard to void it.")
	else:
		message = _("Sales Invoice {0} keeps its number for GSTR-1 and cannot be deleted.")
	frappe.throw(message.format(frappe.bold(doc.name)), title=_("Cannot Delete"))


def keeps_its_number(doctype: str, name: str) -> bool:
	"""True when this invoice may not be deleted because it keeps its number.

	For other apps (POS Awesome, webshop) that delete a draft invoice: when
	this is True, discard the draft instead (Document.discard). Without BNS,
	or with the rule off, they delete as before."""
	if doctype not in COVERED_DOCTYPES or not frappe.db.exists(doctype, name):
		return False
	doc = frappe.get_doc(doctype, name)
	return _covered(doc, doc.posting_date)


def onload(doc, method=None):
	"""Sales Invoice onload: tell the user when a draft of an earlier month becomes void."""
	if doc.docstatus != DRAFT or doc.is_new():
		return
	rule = _void_settings()
	if not _covered(doc, doc.posting_date, rule):
		return
	if _month(doc.posting_date) < _month(_today()):
		doc.set_onload("bns_void_after", last_allowed_day(doc.posting_date, rule[1]))


# ---------------------------------------------------------------------------
# Nightly job and warnings
# ---------------------------------------------------------------------------


def _covered_draft_filters(start, end) -> dict:
	filters = {
		"docstatus": DRAFT,
		"posting_date": ["between", [start, end]],
		"is_opening": ["!=", "Yes"],
	}
	if frappe.get_meta("Sales Invoice").has_field("bns_outside_series"):
		filters["bns_outside_series"] = ["!=", 1]
	return filters


def run_daily():
	"""Scheduler (daily): warn about drafts close to their last day, then void
	drafts of closed months. Does nothing while the rule is off."""
	rule = _void_settings()
	if not rule:
		return
	warn_open_drafts(rule)
	void_overdue_drafts(rule)


def void_overdue_drafts(rule=None):
	rule = rule or _void_settings()
	if not rule:
		return
	apply_from, days = rule
	end = closed_through(_today(), days)
	if end < apply_from:
		return
	names = frappe.get_all(
		"Sales Invoice", filters=_covered_draft_filters(apply_from, end), pluck="name", order_by="posting_date asc, name asc"
	)
	if len(names) > QUEUE_ABOVE and not frappe.flags.in_test:
		for i in range(0, len(names), BATCH_SIZE):
			batch = names[i : i + BATCH_SIZE]
			frappe.enqueue(
				"business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.void_invoices",
				queue="long",
				names=batch,
				job_id=f"bns_void_invoices::{batch[0]}",
				deduplicate=True,
			)
		return
	void_invoices(names)


def void_invoices(names):
	"""Discard each draft on its own: one failure is logged and does not stop the others."""
	rule = _void_settings()
	if not rule:
		return
	today = _today()
	for name in names:
		savepoint = "bns_void_invoice"
		frappe.db.savepoint(savepoint)
		try:
			doc = frappe.get_doc("Sales Invoice", name)
			if doc.docstatus != DRAFT or not _covered(doc, doc.posting_date, rule):
				continue
			if not is_closed(doc.posting_date, rule[1], today):
				continue
			reason = _("Not submitted by {0}").format(_void_date_text(doc.posting_date, rule[1]))
			doc.flags.ignore_permissions = True
			doc.discard()
			doc.db_set("bns_void_reason", reason, update_modified=False)
			doc.add_comment(
				"Comment",
				_("Void: {0}. The number stays used and counts as cancelled in GSTR-1.").format(reason),
			)
		except frappe.DocumentLockedError:
			frappe.db.rollback(save_point=savepoint)
			continue  # tried again next night
		except Exception:
			frappe.db.rollback(save_point=savepoint)
			frappe.log_error(title=_("Could not void Sales Invoice {0}").format(name))
			continue
		if not frappe.flags.in_test:
			frappe.db.commit()  # each invoice stands on its own


def warn_open_drafts(rule=None):
	"""On the last day of a month and on its last allowed day, tell the chosen
	role how many covered drafts of that month are still waiting."""
	rule = rule or _void_settings()
	if not rule:
		return
	apply_from, days = rule
	role = frappe.db.get_single_value(SETTINGS, "void_notify_role")
	if not role:
		return
	today = _today()
	total, deadline = 0, None
	this_month = _first_of_month(today)
	for start in (this_month, _first_of_month(add_days(this_month, -1))):
		end = getdate(get_last_day(start))
		last = last_allowed_day(start, days)
		if today not in (end, last) or today > last:
			continue
		count = frappe.db.count(
			"Sales Invoice", _covered_draft_filters(max(start, apply_from), end)
		) if end >= apply_from else 0
		if count:
			total += count
			deadline = min(deadline, last) if deadline else last
	if not total:
		return
	subject = _("{0} unsubmitted Sales Invoice(s) become void after {1}. Submit or discard them.").format(
		total, formatdate(deadline, "dd-MM-yyyy")
	)
	for user in _users_with_role(role):
		if frappe.db.exists(
			"Notification Log",
			{"for_user": user, "subject": subject, "creation": [">=", str(today)]},
		):
			continue
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"type": "Alert",
				"subject": subject,
				"document_type": "Sales Invoice",
				"link": "/app/sales-invoice?docstatus=0",
			}
		).insert(ignore_permissions=True)


def _users_with_role(role) -> list[str]:
	users = frappe.get_all("Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent")
	return frappe.get_all(
		"User",
		filters={"name": ["in", users or [""]], "enabled": 1, "user_type": "System User", "name": ["not in", ["Guest"]]},
		pluck="name",
	)


# ---------------------------------------------------------------------------
# Lists for BNS Settings
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_draft_list_filters(kind: str) -> dict:
	"""Route options for the Sales Invoice list: drafts that would become void
	(dated from Apply From up to the end of last month) or older drafts."""
	frappe.has_permission(SETTINGS, "read", throw=True)
	apply_from = frappe.db.get_single_value(SETTINGS, "void_apply_from")
	if not apply_from:
		frappe.throw(_("Set Apply From first."))
	apply_from = getdate(apply_from)
	if kind == "older":
		return {"docstatus": DRAFT, "posting_date": ["<", str(apply_from)]}
	end = getdate(add_days(_first_of_month(_today()), -1))
	return {
		"docstatus": DRAFT,
		"posting_date": ["between", [str(apply_from), str(max(end, apply_from))]],
		"is_opening": "No",
	}
