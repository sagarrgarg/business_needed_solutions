"""
BNS Branch Accounting - the branch dimension.

A "branch" is a site of the business: a factory, godown, store or ecommerce
warehouse. Each site chooses, in BNS Branch Accounting Settings, which
accounting dimension carries it:

- "Location" (default): the Location accounting dimension, as before.
- "Cost Center": a leaf Cost Center. Its `mirror_location` is still written to
  the Location dimension in the background, so reports built on Location keep
  working.

Every app that needs the branch calls this module, and only when BNS is
installed. Nothing here changes data on its own; it only reads the setting and
fills documents it is handed.

Never confuse this with ERPNext's `Branch` doctype, which is not used.
"""

from __future__ import annotations

import frappe
from frappe import _

SETTINGS = "BNS Branch Accounting Settings"
LOCATION = "Location"
COST_CENTER = "Cost Center"
MODES = (LOCATION, COST_CENTER)

# Child tables that carry the branch, per document. Anything not listed uses
# ("items", "taxes").
BRANCH_TABLES = {
	"Journal Entry": ("accounts",),
	"Payment Entry": ("deductions",),
	"Stock Entry": ("items",),
	"Landed Cost Voucher": ("items", "taxes"),
}
DEFAULT_TABLES = ("items", "taxes")

_CACHE_KEY = "bns_branch_mode"


# ---------------------------------------------------------------------------
# Mode
# ---------------------------------------------------------------------------


def get_branch_mode() -> str:
	"""Return "Location" or "Cost Center". Blank, missing or unknown means Location.

	Cached for the request (or job) on frappe.local; `clear_branch_cache()`
	resets it, and saving the settings calls that.
	"""
	cached = getattr(frappe.local, _CACHE_KEY, None)
	if cached:
		return cached

	mode = LOCATION
	try:
		if frappe.get_meta(SETTINGS).has_field("branch_dimension"):
			value = frappe.db.get_single_value(SETTINGS, "branch_dimension")
			if value in MODES:
				mode = value
	except Exception:
		# Settings doctype not synced yet (fresh install / mid-migrate).
		mode = LOCATION

	setattr(frappe.local, _CACHE_KEY, mode)
	return mode


def clear_branch_cache() -> None:
	if hasattr(frappe.local, _CACHE_KEY):
		delattr(frappe.local, _CACHE_KEY)


def is_cost_center_mode() -> bool:
	return get_branch_mode() == COST_CENTER


def get_branch_field() -> str:
	"""The document fieldname that carries the branch: "location" or "cost_center"."""
	return "cost_center" if is_cost_center_mode() else "location"


def get_branch_doctype() -> str:
	return COST_CENTER if is_cost_center_mode() else LOCATION


# ---------------------------------------------------------------------------
# Reading and writing the branch on a document
# ---------------------------------------------------------------------------


def get_branch(doc) -> str | None:
	"""The branch on a document header (Location or Cost Center name)."""
	if doc.doctype == "Journal Entry" and is_cost_center_mode():
		return doc.get("branch_cost_center") or None
	return doc.get(get_branch_field()) or None


def get_billing_branch(doc) -> str | None:
	"""Receiving branch of an internal DN/SI/SO (doc or dict).

	Cost Center mode: `billing_branch`, else the Cost Center mirroring
	`billing_location`. Location mode: `billing_location`.
	"""
	if is_cost_center_mode():
		return doc.get("billing_branch") or get_branch_for_location(doc.get("billing_location"))
	return doc.get("billing_location") or None


def _is_empty(value, company, field) -> bool:
	if field == "cost_center":
		return is_unallocated(value, company)
	return not value


def branch_tables(doc) -> tuple[str, ...]:
	return BRANCH_TABLES.get(doc.doctype, DEFAULT_TABLES)


def set_branch(doc, value, overwrite: bool = False, tables: tuple[str, ...] | None = None) -> None:
	"""Write `value` as the branch on the header and on item/tax rows.

	A field is only written when it is empty, unless `overwrite`. In Cost Center
	mode "empty" also covers the company default cost centre (it is what ERPNext,
	mint, warehousesuite and webshop fill by default), and the mirror Location is
	written alongside.
	"""
	if not value:
		return
	field = get_branch_field()
	company = doc.get("company")
	mirror = get_branch_details(value).mirror if field == "cost_center" else None

	def _apply(target):
		meta = target.meta
		if meta.has_field(field) and (overwrite or _is_empty(target.get(field), company, field)):
			target.set(field, value)
		# The mirror only goes where this branch is the row's branch: a row that
		# keeps another branch must not get this branch's Location.
		if (
			mirror
			and meta.has_field("location")
			and target.get(field) == value
			and (overwrite or not target.get("location"))
		):
			target.set("location", mirror)

	_apply(doc)
	for table in tables or branch_tables(doc):
		if not doc.meta.has_field(table):
			continue
		for row in doc.get(table) or []:
			_apply(row)


def is_unallocated(cost_center, company) -> bool:
	"""True when a cost centre is blank or the company's default cost centre."""
	if not cost_center:
		return True
	if not company:
		return False
	return cost_center == frappe.get_cached_value("Company", company, "cost_center")


# ---------------------------------------------------------------------------
# Branch master data
# ---------------------------------------------------------------------------


def _fields_present(doctype, fields):
	meta = frappe.get_meta(doctype)
	return [f for f in fields if meta.has_field(f)]


def get_branch_details(value, mode: str | None = None) -> frappe._dict:
	"""code, address, gstin, warehouse and mirror Location of a branch.

	In Location mode `value` is a Location (`mirror` is the Location itself); in
	Cost Center mode it is a Cost Center.
	"""
	out = frappe._dict(code=None, address=None, gstin=None, warehouse=None, mirror=None)
	if not value:
		return out
	mode = mode or get_branch_mode()

	if mode == COST_CENTER:
		wanted = {
			"branch_code": "code",
			"linked_address": "address",
			"linked_warehouse": "warehouse",
			"mirror_location": "mirror",
		}
		doctype = COST_CENTER
	else:
		wanted = {
			"lbs_location_code": "code",
			"linked_address": "address",
			"linked_warehouse": "warehouse",
		}
		doctype = LOCATION
		out.mirror = value

	present = _fields_present(doctype, list(wanted))
	if present:
		row = frappe.db.get_value(doctype, value, present, as_dict=True) or {}
		for src, dst in wanted.items():
			if src in row:
				out[dst] = row.get(src)

	if out.address:
		out.gstin = frappe.db.get_value("Address", out.address, "gstin")
	return out


def get_branch_for_location(location) -> str | None:
	"""The enabled leaf Cost Center whose mirror_location is `location`."""
	if not location or not frappe.get_meta(COST_CENTER).has_field("mirror_location"):
		return None
	return frappe.db.get_value(
		COST_CENTER, {"mirror_location": location, "is_group": 0, "disabled": 0}, "name"
	)


def get_branch_for_warehouse(warehouse) -> str | None:
	"""The branch of a warehouse: its own value, else its nearest parent's.

	Cost Center mode reads Warehouse.cost_center. Location mode returns the
	Location whose linked_warehouse is the warehouse (or its nearest parent).
	"""
	if not warehouse:
		return None
	cc_mode = is_cost_center_mode()
	if cc_mode and not frappe.get_meta("Warehouse").has_field("cost_center"):
		return None
	if not cc_mode and not frappe.get_meta(LOCATION).has_field("linked_warehouse"):
		return None

	seen = set()
	current = warehouse
	while current and current not in seen:
		seen.add(current)
		if cc_mode:
			value = frappe.db.get_value("Warehouse", current, "cost_center")
		else:
			value = frappe.db.get_value(LOCATION, {"linked_warehouse": current}, "name")
		if value:
			return value
		current = frappe.db.get_value("Warehouse", current, "parent_warehouse")
	return None


# ---------------------------------------------------------------------------
# Cost Center validation (doc_events)
# ---------------------------------------------------------------------------


def validate_cost_center_branch(doc, method=None) -> None:
	"""A Cost Center that is a branch must be a leaf, and its code must match
	its mirror Location's code, so document numbers continue the same series."""
	if not (doc.get("branch_code") or doc.get("mirror_location")):
		return
	if doc.get("is_group"):
		frappe.throw(_("A branch Cost Center must be a leaf (not a group)."), title=_("Branch Cost Center"))
	if doc.get("mirror_location") and frappe.get_meta(LOCATION).has_field("lbs_location_code"):
		loc_code = frappe.db.get_value(LOCATION, doc.mirror_location, "lbs_location_code")
		if loc_code and doc.get("branch_code") != loc_code:
			frappe.throw(
				_("Branch Code {0} must equal the Location Code {1} of its mirror Location {2}.").format(
					frappe.bold(doc.get("branch_code") or ""), frappe.bold(loc_code), frappe.bold(doc.mirror_location)
				),
				title=_("Branch Cost Center"),
			)


# ---------------------------------------------------------------------------
# Switching readiness (used by the settings form and the migrate command)
# ---------------------------------------------------------------------------


def get_migration_verified_on():
	"""`branch_migration_verified_on`, or None when unset.

	frappe.db.get_single_value casts an empty Datetime to datetime(1, 1, 1).
	"""
	try:
		value = frappe.db.get_single_value(SETTINGS, "branch_migration_verified_on")
	except Exception:
		return None
	if not value or getattr(value, "year", 2) <= 1:
		return None
	return value


def get_switch_problems(check_verified: bool = True) -> list[str]:
	"""Reasons the site cannot switch to Cost Center mode yet (empty = ready)."""
	problems = []
	if not frappe.get_meta(COST_CENTER).has_field("mirror_location"):
		return [_("Branch fields on Cost Center are missing. Run bench migrate first.")]

	if frappe.get_meta(LOCATION).has_field("lbs_location_code"):
		locations = frappe.get_all(
			LOCATION,
			filters={"lbs_location_code": ("is", "set")},
			fields=["name", "lbs_location_code"],
		)
		for loc in locations:
			mirrors = frappe.get_all(
				COST_CENTER,
				filters={"mirror_location": loc.name, "is_group": 0, "disabled": 0},
				fields=["name", "branch_code"],
			)
			if len(mirrors) != 1:
				problems.append(
					_("Location {0} needs exactly one enabled leaf Cost Center mirroring it (found {1}).").format(
						loc.name, len(mirrors)
					)
				)
			elif mirrors[0].branch_code != loc.lbs_location_code:
				problems.append(
					_("Cost Center {0}: Branch Code must equal Location Code {1}.").format(
						mirrors[0].name, loc.lbs_location_code
					)
				)

	if check_verified and not get_migration_verified_on():
		problems.append(_("Run Migrate: Commit in BNS Branch Accounting Settings > Branch first; it has not verified this site yet."))
	return problems


def boot_session(bootinfo) -> None:
	"""Expose the mode to desk forms (field visibility, labels, queries)."""
	try:
		bootinfo.bns_branch_mode = get_branch_mode()
	except Exception:
		bootinfo.bns_branch_mode = LOCATION
