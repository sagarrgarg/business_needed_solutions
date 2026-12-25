"""Tests for the branch dimension helper (Location / Cost Center mode).

Made-up data only. Runs with or without Location Based Series installed.

    bench --site <site> run-tests --app business_needed_solutions \
        --module business_needed_solutions.bns_branch_accounting.test_branch_dimension
"""

from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from business_needed_solutions.bns_branch_accounting import branch
from business_needed_solutions.bns_branch_accounting.overrides import billing_location

COMPANY = "_Test Indian Registered Company"
ABBR = "_TIRC"
ROOT_CC = f"{COMPANY} - {ABBR}"
ADDR_A = f"{COMPANY}-Billing"
ADDR_B = "_Test ISD Recipient KA-Billing"
WH_PARENT = f"All Warehouses - {ABBR}"
WH_A = f"Stores - {ABBR}"
WH_B = f"Finished Goods - {ABBR}"

LOC_A = "BNS Branch Test Loc A"
LOC_B = "BNS Branch Test Loc B"
CODE_A = "BTA"
CODE_B = "BTB"


def has_lbs_fields():
	return frappe.get_meta("Location").has_field("lbs_location_code")


def set_mode(mode):
	frappe.db.set_single_value(branch.SETTINGS, "branch_dimension", mode)
	branch.clear_branch_cache()


def ensure_location(name, code, address, warehouse):
	if not frappe.db.exists("Location", name):
		frappe.get_doc({"doctype": "Location", "location_name": name}).insert(ignore_permissions=True)
	vals = {}
	meta = frappe.get_meta("Location")
	for field, value in (("lbs_location_code", code), ("linked_address", address), ("linked_warehouse", warehouse)):
		if meta.has_field(field):
			vals[field] = value
	if vals:
		frappe.db.set_value("Location", name, vals, update_modified=False)


def ensure_branch_cc(cc_name, code, mirror, address, warehouse):
	name = f"{cc_name} - {ABBR}"
	if not frappe.db.exists("Cost Center", name):
		frappe.get_doc(
			{
				"doctype": "Cost Center",
				"cost_center_name": cc_name,
				"parent_cost_center": ROOT_CC,
				"company": COMPANY,
				"is_group": 0,
			}
		).insert(ignore_permissions=True)
	frappe.db.set_value(
		"Cost Center",
		name,
		{"branch_code": code, "mirror_location": mirror, "linked_address": address, "linked_warehouse": warehouse},
		update_modified=False,
	)
	return name


class BranchTestBase(FrappeTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_location(LOC_A, CODE_A, ADDR_A, WH_A)
		ensure_location(LOC_B, CODE_B, ADDR_B, WH_B)
		cls.cc_a = ensure_branch_cc("BNS Branch Test A", CODE_A, LOC_A, ADDR_A, WH_A)
		cls.cc_b = ensure_branch_cc("BNS Branch Test B", CODE_B, LOC_B, ADDR_B, WH_B)
		cls.default_cc = frappe.get_cached_value("Company", COMPANY, "cost_center")
		frappe.db.commit()

	def setUp(self):
		set_mode("Location")

	def tearDown(self):
		frappe.db.rollback()
		branch.clear_branch_cache()


class TestMode(BranchTestBase):
	def test_default_and_blank_mean_location(self):
		set_mode("")
		self.assertEqual(branch.get_branch_mode(), "Location")
		self.assertEqual(branch.get_branch_field(), "location")
		set_mode("Location")
		self.assertEqual(branch.get_branch_mode(), "Location")

	def test_cost_center_mode(self):
		set_mode("Cost Center")
		self.assertTrue(branch.is_cost_center_mode())
		self.assertEqual(branch.get_branch_field(), "cost_center")
		self.assertEqual(branch.get_branch_doctype(), "Cost Center")

	def test_mode_is_cached_per_request(self):
		set_mode("Cost Center")
		self.assertEqual(branch.get_branch_mode(), "Cost Center")
		frappe.db.set_single_value(branch.SETTINGS, "branch_dimension", "Location")
		self.assertEqual(branch.get_branch_mode(), "Cost Center")  # still cached
		branch.clear_branch_cache()
		self.assertEqual(branch.get_branch_mode(), "Location")


class TestSetBranch(BranchTestBase):
	def _si(self, **kw):
		return frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": COMPANY,
				"items": [{"item_code": "_Test Trading Goods 1", "qty": 1, "rate": 1}],
				"taxes": [{"charge_type": "Actual", "account_head": "x", "description": "x"}],
				**kw,
			}
		)

	def test_location_mode_fills_empty_only(self):
		doc = self._si()
		branch.set_branch(doc, LOC_A)
		self.assertEqual(doc.location, LOC_A)
		self.assertEqual(doc.items[0].location, LOC_A)
		self.assertEqual(doc.taxes[0].get("location"), LOC_A)
		self.assertFalse(doc.get("cost_center"))

		branch.set_branch(doc, LOC_B)
		self.assertEqual(doc.location, LOC_A)
		branch.set_branch(doc, LOC_B, overwrite=True)
		self.assertEqual(doc.location, LOC_B)
		self.assertEqual(doc.items[0].location, LOC_B)

	def test_cost_center_mode_fills_unallocated_and_mirror(self):
		set_mode("Cost Center")
		doc = self._si(cost_center=self.default_cc)
		doc.items[0].cost_center = self.default_cc
		branch.set_branch(doc, self.cc_a)
		self.assertEqual(doc.cost_center, self.cc_a)
		self.assertEqual(doc.items[0].cost_center, self.cc_a)
		self.assertEqual(doc.taxes[0].cost_center, self.cc_a)
		self.assertEqual(doc.location, LOC_A)
		self.assertEqual(doc.items[0].location, LOC_A)

	def test_cost_center_mode_keeps_real_branch(self):
		set_mode("Cost Center")
		doc = self._si(cost_center=self.cc_b)
		branch.set_branch(doc, self.cc_a)
		self.assertEqual(doc.cost_center, self.cc_b)

	def test_row_keeping_another_branch_gets_no_mirror(self):
		set_mode("Cost Center")
		doc = self._si(cost_center=self.default_cc)
		doc.items[0].cost_center = self.cc_b
		branch.set_branch(doc, self.cc_a)
		self.assertEqual(doc.location, LOC_A)
		self.assertEqual(doc.items[0].cost_center, self.cc_b)
		self.assertFalse(doc.items[0].get("location"))

	def test_is_unallocated(self):
		self.assertTrue(branch.is_unallocated(None, COMPANY))
		self.assertTrue(branch.is_unallocated(self.default_cc, COMPANY))
		self.assertFalse(branch.is_unallocated(self.cc_a, COMPANY))

	def test_get_branch(self):
		doc = self._si(location=LOC_A, cost_center=self.cc_b)
		self.assertEqual(branch.get_branch(doc), LOC_A)
		set_mode("Cost Center")
		self.assertEqual(branch.get_branch(doc), self.cc_b)


class TestDetails(BranchTestBase):
	def test_cost_center_details(self):
		set_mode("Cost Center")
		d = branch.get_branch_details(self.cc_b)
		self.assertEqual(d.code, CODE_B)
		self.assertEqual(d.address, ADDR_B)
		self.assertEqual(d.gstin, frappe.db.get_value("Address", ADDR_B, "gstin"))
		self.assertEqual(d.warehouse, WH_B)
		self.assertEqual(d.mirror, LOC_B)

	def test_location_details(self):
		d = branch.get_branch_details(LOC_A)
		self.assertEqual(d.mirror, LOC_A)
		if has_lbs_fields():
			self.assertEqual(d.code, CODE_A)
			self.assertEqual(d.address, ADDR_A)

	def test_branch_for_location(self):
		self.assertEqual(branch.get_branch_for_location(LOC_A), self.cc_a)
		self.assertIsNone(branch.get_branch_for_location("No Such Location"))

	def test_branch_for_warehouse_cost_center_mode(self):
		set_mode("Cost Center")
		frappe.db.set_value("Warehouse", WH_PARENT, "cost_center", self.cc_a)
		frappe.db.set_value("Warehouse", WH_B, "cost_center", self.cc_b)
		frappe.db.set_value("Warehouse", WH_A, "cost_center", None)
		self.assertEqual(branch.get_branch_for_warehouse(WH_B), self.cc_b)
		self.assertEqual(branch.get_branch_for_warehouse(WH_A), self.cc_a)  # from parent

	def test_branch_for_warehouse_location_mode(self):
		if not has_lbs_fields():
			self.skipTest("Location.linked_warehouse needs Location Based Series")
		frappe.db.sql(
			"update `tabLocation` set linked_warehouse=NULL where linked_warehouse=%s and name!=%s", (WH_B, LOC_B)
		)
		self.assertEqual(branch.get_branch_for_warehouse(WH_B), LOC_B)


class TestCostCenterValidation(BranchTestBase):
	def test_branch_must_be_leaf(self):
		doc = frappe.get_doc("Cost Center", ROOT_CC)
		doc.branch_code = "XX"
		with self.assertRaises(frappe.ValidationError):
			branch.validate_cost_center_branch(doc)

	def test_code_must_equal_mirror_code(self):
		if not has_lbs_fields():
			self.skipTest("Location codes need Location Based Series")
		doc = frappe.get_doc("Cost Center", self.cc_a)
		doc.branch_code = "OTHER"
		with self.assertRaisesRegex(frappe.ValidationError, "must equal the Location Code"):
			doc.save()


	def test_a_location_has_one_mirror_at_most(self):
		# mirror_location is unique, so no second Cost Center (any company) can
		# mirror a Location and the migration's mirror join never matches two.
		self.assertTrue(frappe.get_meta("Cost Center").get_field("mirror_location").unique)
		twin = frappe.get_doc(
			{
				"doctype": "Cost Center",
				"cost_center_name": "BNS Branch Test A Twin",
				"parent_cost_center": ROOT_CC,
				"company": COMPANY,
				"is_group": 0,
			}
		).insert(ignore_permissions=True)
		with self.assertRaises(Exception) as caught:
			frappe.db.set_value("Cost Center", twin.name, "mirror_location", LOC_A, update_modified=False)
		self.assertTrue(frappe.db.is_unique_key_violation(caught.exception))


class TestSwitch(BranchTestBase):
	def _settings(self):
		return frappe.get_single(branch.SETTINGS)

	def test_switch_refused_until_verified(self):
		frappe.db.set_single_value(branch.SETTINGS, "branch_migration_verified_on", None)
		s = self._settings()
		s.branch_dimension = "Cost Center"
		with self.assertRaisesRegex(frappe.ValidationError, "cannot use Cost Center"):
			s.save()

	def test_switch_refused_when_location_has_no_mirror(self):
		if not has_lbs_fields():
			self.skipTest("Location codes need Location Based Series")
		ensure_location("BNS Branch Test Orphan", "BTO", ADDR_A, WH_A)
		problems = branch.get_switch_problems(check_verified=False)
		self.assertTrue(any("BNS Branch Test Orphan" in p for p in problems), problems)

	def test_switch_allowed_when_ready(self):
		with patch.object(branch, "get_switch_problems", return_value=[]):
			s = self._settings()
			s.branch_dimension = "Cost Center"
			s.save()
		self.assertEqual(branch.get_branch_mode(), "Cost Center")

	def test_switch_needs_system_manager(self):
		s = self._settings()
		s.branch_dimension = "Cost Center"
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				s._validate_branch_dimension()
		finally:
			frappe.set_user("Administrator")

	def test_back_to_location_warns(self):
		set_mode("Cost Center")
		s = self._settings()
		s.branch_dimension = "Location"
		frappe.clear_messages()
		s.save()
		messages = [str(m.get("message", "")) for m in frappe.get_message_log()]
		self.assertTrue(any("Location dimension again" in m for m in messages), messages)


class TestBillingBranch(BranchTestBase):
	def _dn(self, **kw):
		return frappe.get_doc(
			{"doctype": "Delivery Note", "company": COMPANY, "customer": "_Test Registered Customer", **kw}
		)

	def _run(self, doc, internal=True):
		with patch.object(billing_location, "is_bns_internal_customer", return_value=internal):
			billing_location.set_customer_address_from_billing_location(doc)

	def test_location_mode_unchanged(self):
		if not has_lbs_fields():
			self.skipTest("Location addresses need Location Based Series")
		doc = self._dn(billing_location=LOC_B)
		self._run(doc)
		self.assertEqual(doc.customer_address, ADDR_B)
		self.assertFalse(doc.get("billing_branch"))

	def test_cost_center_mode_requires_branch_on_internal_dn(self):
		set_mode("Cost Center")
		doc = self._dn()
		with self.assertRaisesRegex(frappe.ValidationError, "Billing Branch"):
			self._run(doc)

	def test_cost_center_mode_sets_mirror_and_address(self):
		set_mode("Cost Center")
		doc = self._dn(billing_branch=self.cc_b)
		self._run(doc)
		self.assertEqual(doc.billing_location, LOC_B)
		self.assertEqual(doc.customer_address, ADDR_B)

	def test_cost_center_mode_derives_branch_from_old_location(self):
		set_mode("Cost Center")
		doc = self._dn(billing_location=LOC_B)
		self._run(doc)
		self.assertEqual(doc.billing_branch, self.cc_b)

	def test_outside_customer_untouched(self):
		set_mode("Cost Center")
		doc = self._dn()
		self._run(doc, internal=False)
		self.assertFalse(doc.get("customer_address"))


class TestBillingFieldsShown(BranchTestBase):
	"""The form shows one billing field: Billing Location in Location mode,
	Billing Branch in Cost Center mode."""

	def test_one_billing_field_per_mode(self):
		from business_needed_solutions.bns_branch_accounting.migration import CC_MODE_JS

		for doctype in ("Delivery Note", "Sales Invoice", "Sales Order"):
			meta = frappe.get_meta(doctype)
			loc = meta.get_field("billing_location").depends_on or ""
			self.assertIn(f"!({CC_MODE_JS})", loc, doctype)
			self.assertIn("is_bns_internal_customer", loc, doctype)
			self.assertIn(CC_MODE_JS, meta.get_field("billing_branch").depends_on or "", doctype)
