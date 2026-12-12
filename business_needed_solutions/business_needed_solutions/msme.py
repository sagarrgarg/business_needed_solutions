"""MSME (MSMED Act) supplier registration, ported from sigzen_msme with the same doctype and field names.

What it gives:
- "MSME Registration Detail" rows on Supplier (tab "MSME Details") or on Address (tab "License Details"),
  whichever MSME Settings > MSME Detail Source names: registered or not, Udyam / MSME number, type (Micro /
  Small / Medium), contract done, effective from / to. Checked on the parent's save (validate_msme_details).
- MSME Settings: payable days with / without a written contract, interest percent, detail source.
- The "MSME Non-Compliance" report (Purchase Invoices of Micro / Small suppliers paid late or still unpaid
  after the due date).

Field names are sigzen_msme's, so a site that ran sigzen_msme keeps its data. Both apps may be installed
together (the last to sync owns the doctypes' module; the custom fields stay sigzen_msme's: this app makes one only
when it is missing and never changes or deletes one); the validation then runs twice to the same result. Frappe
deletes an uninstalled app's records by module, so each uninstall hands the shared records to the app that stays
first: claim_from_sigzen (before_app_uninstall, sigzen_msme removed) and release_to_sigzen (before_uninstall, this
app removed while sigzen_msme stays). No table, field or row is lost either way.
"""

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import getdate

MODULE = "Business Needed Solutions"
SIGZEN_APP = "sigzen_msme"
SIGZEN_MODULE = "Sigzen Msme"
CHILD_DOCTYPE = "MSME Registration Detail"
SETTINGS = "MSME Settings"
CHILD_FIELD = "custom_msme_details"
DOCTYPES = (CHILD_DOCTYPE, SETTINGS)
REPORTS = ("MSME Non-Compliance",)

CUSTOM_FIELDS = {
	"Supplier": [
		{
			"fieldname": "custom_msme_details_tab",
			"fieldtype": "Tab Break",
			"label": "MSME Details",
			"insert_after": "customer_numbers",
			"module": MODULE,
		},
		{
			"fieldname": CHILD_FIELD,
			"fieldtype": "Table",
			"options": CHILD_DOCTYPE,
			"label": "MSME Registration Details",
			"insert_after": "custom_msme_details_tab",
			"module": MODULE,
		},
	],
	"Address": [
		{
			"fieldname": "custom_license_details_tab",
			"fieldtype": "Tab Break",
			"label": "License Details",
			"insert_after": "links",
			"module": MODULE,
		},
		{
			"fieldname": CHILD_FIELD,
			"fieldtype": "Table",
			"options": CHILD_DOCTYPE,
			"label": "MSME Registration Details",
			"insert_after": "custom_license_details_tab",
			"module": MODULE,
		},
	],
}


def detail_source() -> str:
	"""Where MSME registration is read from: "Supplier" (default) or "Address"."""
	return frappe.db.get_single_value(SETTINGS, "msme_detail_source") or "Supplier"


# ── validation ──────────────────────────────────────────────────────────────


def validate_msme_details(doc, method=None):
	"""Supplier / Address validate: the MSME Registration Detail rows of the configured source.

	A child DocType's own validate() does not run when the parent is saved, so the rows are checked here:
	Effective To not before Effective From; the same registration number not entered twice with the same type
	and dates; and not classified as two MSME types over overlapping dates."""
	if doc.doctype != detail_source():
		return
	rows = doc.get(CHILD_FIELD)
	if not rows:
		return

	for row in rows:
		if row.effective_from and row.effective_to and getdate(row.effective_to) < getdate(row.effective_from):
			frappe.throw(_("Row {0}: Effective To cannot be before Effective From").format(row.idx))

	by_reg = {}
	for row in rows:
		reg = (row.msme_registration_no or "").strip()
		if reg:
			by_reg.setdefault(reg, []).append(row)

	for reg, group in by_reg.items():
		for i in range(len(group)):
			for j in range(i + 1, len(group)):
				a, b = group[i], group[j]
				if (a.msme_type or "") == (b.msme_type or "") and _same_period(a, b):
					frappe.throw(
						_(
							"Row {0}: duplicate MSME entry -- MSME Registration No {1} with the same MSME Type and the "
							"same effective dates already exists in row {2}."
						).format(b.idx, frappe.bold(reg), a.idx)
					)
				if a.msme_type and b.msme_type and a.msme_type != b.msme_type and _ranges_overlap(a, b):
					frappe.throw(
						_(
							"MSME Registration No {0}: conflicting MSME Types over the same period ({1} in row {2} vs "
							"{3} in row {4}). The same registration number cannot be classified under two MSME Types "
							"for overlapping effective dates."
						).format(frappe.bold(reg), a.msme_type, a.idx, b.msme_type, b.idx)
					)


def _date(value):
	return getdate(value) if value else None


def _same_period(a, b) -> bool:
	return _date(a.effective_from) == _date(b.effective_from) and _date(a.effective_to) == _date(b.effective_to)


def _ranges_overlap(a, b) -> bool:
	"""[effective_from, effective_to] of a and b overlap; a missing Effective To is open-ended."""
	a_from, a_to, b_from, b_to = (_date(a.effective_from), _date(a.effective_to), _date(b.effective_from),
								  _date(b.effective_to))  # fmt: skip
	start_ok = a_from is None or b_to is None or a_from <= b_to
	end_ok = b_from is None or a_to is None or b_from <= a_to
	return start_ok and end_ok


# ── setup and the hand-over from sigzen_msme ────────────────────────────────


def sigzen_installed() -> bool:
	return SIGZEN_APP in frappe.get_installed_apps()


def _missing_fields() -> dict:
	"""The MSME custom fields not on the site (by doctype and fieldname)."""
	missing = {}
	for dt, fields in CUSTOM_FIELDS.items():
		for field in fields:
			if not frappe.db.exists("Custom Field", {"dt": dt, "fieldname": field["fieldname"]}):
				missing.setdefault(dt, []).append(field)
	return missing


def ensure_custom_fields():
	"""Patch, after_install, after_migrate: the Supplier and Address MSME fields that are missing, made as this
	app's. One that exists is never changed or deleted: while sigzen_msme is installed the fields are its."""
	missing = _missing_fields()
	if missing:
		create_custom_fields(missing)


def _move(module_from: str, module_to: str, custom_fields: bool):
	for doctype in DOCTYPES:
		if frappe.db.get_value("DocType", doctype, "module") == module_from:
			frappe.db.set_value("DocType", doctype, "module", module_to, update_modified=False)
	for report in REPORTS:
		if frappe.db.get_value("Report", report, "module") == module_from:
			frappe.db.set_value("Report", report, "module", module_to, update_modified=False)
	if custom_fields:
		for dt, fields in CUSTOM_FIELDS.items():
			for field in fields:
				name = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": field["fieldname"]})
				if name and frappe.db.get_value("Custom Field", name, "module") == module_from:
					frappe.db.set_value("Custom Field", name, "module", module_to, update_modified=False)


def claim_from_sigzen(app_name: str):
	"""before_app_uninstall: when sigzen_msme is removed, take its MSME doctypes and report over first — Frappe then
	deletes everything still in the Sigzen Msme module and drops those tables — and make the custom fields again
	(sigzen_msme's own before_uninstall, run just before, deleted them; a Table field has no column, so the rows
	are intact)."""
	if app_name != SIGZEN_APP:
		return
	_move(SIGZEN_MODULE, MODULE, custom_fields=True)
	ensure_custom_fields()
	frappe.clear_cache()


def release_to_sigzen():
	"""before_uninstall of this app: while sigzen_msme stays installed, the MSME doctypes, report and custom fields
	this app owns go to its module first, so removing this app deletes none of them nor a row."""
	if not sigzen_installed():
		return
	_move(MODULE, SIGZEN_MODULE, custom_fields=True)
	frappe.clear_cache()
