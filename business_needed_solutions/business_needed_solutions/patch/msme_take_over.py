"""MSME (ported from sigzen_msme, same names): make the missing Supplier / Address MSME fields, then bring older
sigzen_msme data forward — idempotent, and it never drops a column or deletes a field (one another app also
defines stays as it is):

- MSME Registration Detail rows of an older sigzen_msme kept from_date / to_date / contract_done: copied into
  effective_from / effective_to / msme_contract_done where those are empty.
- Suppliers with the old flat fields (custom_msme_registered, custom_msme_registration_no, custom_msme_type,
  custom_contract_done) and no MSME row get one, effective from the start of the current fiscal year.
"""

import frappe
from frappe.utils import getdate, nowdate

from business_needed_solutions.business_needed_solutions import msme

TABLE = "tabMSME Registration Detail"
OLD_TO_NEW = {"from_date": "effective_from", "to_date": "effective_to", "contract_done": "msme_contract_done"}
FLAT_TO_ROW = {
	"custom_msme_registered": "msme_registered",
	"custom_msme_registration_no": "msme_registration_no",
	"custom_msme_type": "msme_type",
	"custom_contract_done": "msme_contract_done",
}


def execute():
	frappe.reload_doc("business_needed_solutions", "doctype", "msme_registration_detail")
	frappe.reload_doc("business_needed_solutions", "doctype", "msme_settings")
	msme.ensure_custom_fields()
	copy_renamed_columns()
	backfill_flat_fields()


def copy_renamed_columns():
	"""Old column -> new column where the new one is empty; the old column is left (never dropped)."""
	columns = frappe.db.get_table_columns(msme.CHILD_DOCTYPE)
	for old, new in OLD_TO_NEW.items():
		if old in columns and new in columns:
			frappe.db.sql(f"UPDATE `{TABLE}` SET `{new}` = `{old}` WHERE `{new}` IS NULL AND `{old}` IS NOT NULL")


def backfill_flat_fields() -> int:
	"""One MSME row per supplier from its flat fields (those of them on this site), for a supplier with no row.
	Returns how many suppliers got one."""
	fields = {old: new for old, new in FLAT_TO_ROW.items() if frappe.db.has_column("Supplier", old)}
	if not fields:
		return 0
	suppliers = frappe.get_all(
		"Supplier", or_filters=[["Supplier", old, "is", "set"] for old in fields], fields=["name", *fields]
	)
	start, made = None, 0
	for supplier in suppliers:
		values = {new: supplier.get(old) for old, new in fields.items() if supplier.get(old)}
		doc = frappe.get_doc("Supplier", supplier.name)
		if doc.get(msme.CHILD_FIELD):
			continue
		start = start or _fiscal_year_start()
		doc.append(msme.CHILD_FIELD, {"effective_from": start, **values})
		doc.flags.ignore_validate = True
		doc.flags.ignore_mandatory = True
		doc.save(ignore_permissions=True)
		made += 1
	return made


def _fiscal_year_start():
	try:
		from erpnext.accounts.utils import get_fiscal_year

		return getdate(get_fiscal_year(nowdate())[1])
	except Exception:
		today = getdate(nowdate())
		return getdate(f"{today.year if today.month >= 4 else today.year - 1}-04-01")
