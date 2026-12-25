"""
Business Needed Solutions - New Customer / New Supplier Controls

Both sets of rules are switched by their own checkbox in BNS Settings (off by default) and
apply ONLY when a user saves a brand-new Customer / Supplier from the Desk form. Anything
that creates parties in the background (Lead or Quotation conversion, POS Awesome, ecom
import, data import, API) is left alone, and so are existing parties and internal parties.

Customer  (BNS Settings > "Require Sales Person and Rs 1 Credit Limit on New Customers")
  - at least one Sales Person in the Sales Team;
  - a Rs 1 credit limit for the default company when no credit limit row was entered, so
    Sales Order, Delivery Note and Sales Invoice are blocked until the party has an advance /
    credit balance with us or the limit is raised.

Supplier  (BNS Settings > "Require Tax Withholding Category and Account Manager on New Suppliers")
  - Tax Withholding Category and Account Manager (bns_account_manager) are mandatory.
"""

import frappe
from frappe import _

DEFAULT_CREDIT_LIMIT = 1

# The Desk form's Save button posts to this method; quick entry, the REST API, imports and
# server-side conversions do not.
DESK_FORM_SAVE_CMD = "frappe.desk.form.save.savedocs"


def from_desk_form() -> bool:
	return frappe.form_dict.get("cmd") == DESK_FORM_SAVE_CMD


def _setting(fieldname: str) -> bool:
	return bool(frappe.db.get_single_value("BNS Settings", fieldname, cache=True))


def customer_rules_enabled() -> bool:
	return _setting("enable_new_customer_defaults")


def supplier_rules_enabled() -> bool:
	return _setting("enable_new_supplier_controls")


@frappe.whitelist()
def get_new_party_rule_flags() -> dict:
	"""For the Customer / Supplier forms: any desk user may ask, the settings need no read access."""
	return {"customer": int(customer_rules_enabled()), "supplier": int(supplier_rules_enabled())}


def _default_company():
	return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)


def _customer_rule_applies(doc) -> bool:
	if not doc.is_new() or not from_desk_form():
		return False
	if doc.get("is_bns_internal_customer") or doc.get("is_internal_customer"):
		return False
	return customer_rules_enabled()


def _supplier_rule_applies(doc) -> bool:
	if not doc.is_new() or not from_desk_form():
		return False
	if doc.get("is_bns_internal_supplier") or doc.get("is_internal_supplier"):
		return False
	return supplier_rules_enabled()


# ---------------------------------------------------------------- Customer


def set_default_credit_limit(doc, method=None):
	"""Customer before_validate: give a new customer the Rs 1 credit limit if none was set."""
	if doc.get("credit_limits") or not _customer_rule_applies(doc):
		return

	company = _default_company()
	if company:
		doc.append("credit_limits", {"company": company, "credit_limit": DEFAULT_CREDIT_LIMIT})


def validate_sales_person_on_new(doc, method=None):
	"""Customer validate: a new customer needs at least one sales person."""
	if not _customer_rule_applies(doc):
		return

	if not any(row.get("sales_person") for row in doc.get("sales_team") or []):
		frappe.throw(
			_("Add at least one Sales Person in the Sales Team table before saving a new Customer."),
			title=_("Sales Person Required"),
		)


# ---------------------------------------------------------------- Supplier


def validate_supplier_controls_on_new(doc, method=None):
	"""Supplier validate: a new supplier needs a Tax Withholding Category and an Account Manager."""
	if not _supplier_rule_applies(doc):
		return

	missing = []
	if not doc.get("tax_withholding_category"):
		missing.append(_("Tax Withholding Category"))
	if not doc.get("bns_account_manager"):
		missing.append(_("Account Manager"))

	if missing:
		frappe.throw(
			_("Set {0} before saving a new Supplier.").format(", ".join(missing)),
			title=_("Supplier Details Required"),
		)
