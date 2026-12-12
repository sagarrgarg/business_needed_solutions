"""
Tests for MSME (ported from sigzen_msme with the same doctype and field names): the registration rows' checks,
the MSME Non-Compliance report, field creation only when missing, and the hand-over of the shared doctypes,
report and fields between BNS and sigzen_msme on either app's uninstall (Frappe deletes an app's records by
module, so whoever is uninstalled must not take the other's records or the rows with it).
"""

import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_days, getdate, nowdate

from business_needed_solutions.business_needed_solutions import msme
from business_needed_solutions.business_needed_solutions.patch import msme_take_over
from business_needed_solutions.business_needed_solutions.report.msme_non_compliance import (
	msme_non_compliance as report,
)


def _row(idx, **values):
	base = {
		"idx": idx, "effective_from": "2026-04-01", "effective_to": None, "msme_registered": "Yes",
		"msme_registration_no": "UDYAM-XX-00-0000001", "msme_type": "Micro", "msme_contract_done": "No",
	}  # fmt: skip
	base.update(values)
	return frappe._dict(base)


class _Doc:
	def __init__(self, doctype, rows):
		self.doctype = doctype
		self._rows = rows

	def get(self, key, default=None):
		return self._rows if key == msme.CHILD_FIELD else default


class TestValidation(unittest.TestCase):
	def check(self, rows, doctype="Supplier", source="Supplier"):
		with patch.object(msme, "detail_source", return_value=source):
			msme.validate_msme_details(_Doc(doctype, rows))

	def test_effective_to_before_from_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "Effective To cannot be before Effective From"):
			self.check([_row(1, effective_from="2026-05-01", effective_to="2026-04-01")])

	def test_the_same_entry_twice_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "duplicate MSME entry"):
			self.check([_row(1), _row(2)])

	def test_two_types_over_overlapping_dates_are_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "conflicting MSME Types"):
			self.check([_row(1, effective_to="2026-12-31"), _row(2, msme_type="Small", effective_from="2026-10-01")])

	def test_an_open_ended_row_overlaps_a_later_one(self):
		with self.assertRaisesRegex(frappe.ValidationError, "conflicting MSME Types"):
			self.check([_row(1), _row(2, msme_type="Small", effective_from="2027-04-01")])

	def test_a_reclassification_after_the_old_period_ends_is_allowed(self):
		self.check([_row(1, effective_to="2027-03-31"), _row(2, msme_type="Small", effective_from="2027-04-01")])

	def test_only_the_configured_source_is_checked(self):
		bad = [_row(1, effective_from="2026-05-01", effective_to="2026-04-01")]
		self.check(bad, doctype="Address", source="Supplier")
		with self.assertRaises(frappe.ValidationError):
			self.check(bad, doctype="Address", source="Address")


class TestReport(unittest.TestCase):
	def test_the_row_effective_on_the_invoice_date_latest_start_wins(self):
		rows = [
			_row(1, effective_from="2025-04-01", effective_to="2026-03-31", msme_type="Micro"),
			_row(2, effective_from="2026-04-01", msme_type="Small"),
			_row(3, effective_from="2026-06-01", msme_type="Micro"),
		]
		self.assertEqual(report.pick_effective_row(rows, getdate("2026-05-15")).msme_type, "Small")
		self.assertEqual(report.pick_effective_row(rows, getdate("2026-07-01")).idx, 3)
		self.assertEqual(report.pick_effective_row(rows, getdate("2025-06-01")).idx, 1)
		self.assertIsNone(report.pick_effective_row(rows, getdate("2025-01-01")))

	def test_payable_days_default_to_the_statutory_45_and_15(self):
		with patch("frappe.db.get_single_value", return_value=None):
			self.assertEqual(report.payable_days(), (45, 15))
		with patch("frappe.db.get_single_value", side_effect=lambda dt, f: {"yes": 30, "no": 10}.get(f)):
			self.assertEqual(report.payable_days(), (30, 10))

	def test_due_date_from_the_base_date(self):
		inv = frappe._dict(posting_date=getdate("2026-05-01"), bill_date=getdate("2026-04-20"))
		self.assertEqual(report.calculate_due_date(inv, frappe._dict(ageing_based_on="Posting Date"), "Yes", 45, 15),
						 getdate("2026-06-14"))  # fmt: skip
		self.assertEqual(report.calculate_due_date(inv, frappe._dict(ageing_based_on="Supplier Invoice Date"), "No",
												   45, 15), getdate("2026-05-04"))  # fmt: skip

	def run_report(self, invoices, rows, payments=(0.0, 0.0, 0.0)):
		with (
			patch.object(report, "_invoices", return_value=invoices),
			patch.object(report, "get_registration_rows", return_value=rows),
			patch.object(report, "calculate_payments", return_value=payments),
			patch.object(report, "payable_days", return_value=(45, 15)),
			patch("frappe.db.get_single_value", side_effect=lambda dt, f: {"interest": 10}.get(f)),
		):
			return report.get_data(frappe._dict(from_date="2026-04-01", to_date="2027-03-31",
												ageing_based_on="Posting Date"))  # fmt: skip

	def invoice(self, **values):
		base = {
			"name": "PI-1", "supplier": "Sup", "supplier_address": None, "posting_date": add_days(nowdate(), -100),
			"bill_date": None, "bill_no": "B1", "base_rounded_total": 1180.0, "base_grand_total": 1180.0,
			"outstanding_amount": 1180.0, "status": "Overdue",
		}  # fmt: skip
		base.update(values)
		return frappe._dict(base)

	def test_an_unpaid_micro_bill_past_due_is_disallowed_with_interest(self):
		data = self.run_report([self.invoice()], [_row(1, effective_from="2020-04-01")])
		self.assertEqual(len(data), 1)
		self.assertEqual((data[0]["disallowed_amount"], data[0]["interest"]), (1180.0, 118.0))
		self.assertEqual(data[0]["contract_yes_no"], "No")

	def test_medium_and_unregistered_suppliers_are_out_of_scope(self):
		self.assertEqual(self.run_report([self.invoice()], [_row(1, effective_from="2020-04-01", msme_type="Medium")]), [])
		self.assertEqual(self.run_report([self.invoice()], [_row(1, effective_from="2020-04-01", msme_registered="No")]), [])
		self.assertEqual(self.run_report([self.invoice()], []), [])

	def test_rounding_off_uses_the_grand_total(self):
		data = self.run_report([self.invoice(base_rounded_total=0, base_grand_total=1179.6)],
							   [_row(1, effective_from="2020-04-01")])  # fmt: skip
		self.assertEqual(data[0]["invoice_amount"], 1179.6)

	def test_paid_in_full_before_the_due_date_is_not_listed(self):
		inv = self.invoice(outstanding_amount=0)
		self.assertEqual(self.run_report([inv], [_row(1, effective_from="2020-04-01")], payments=(1180.0, 0.0, 0.0)), [])


class TestTakeOverPatch(unittest.TestCase):
	def test_no_flat_fields_no_backfill(self):
		with patch("frappe.db.has_column", return_value=False), patch("frappe.get_all") as get_all:
			self.assertEqual(msme_take_over.backfill_flat_fields(), 0)
		get_all.assert_not_called()

	def test_flat_fields_become_a_row_once(self):
		doc = MagicMock()
		doc.get.return_value = []
		suppliers = [frappe._dict(name="S1", custom_msme_registered="Yes", custom_msme_registration_no="U1",
								  custom_msme_type="Small", custom_contract_done="Yes")]  # fmt: skip
		with (
			patch("frappe.db.has_column", return_value=True),
			patch("frappe.get_all", return_value=suppliers),
			patch("frappe.get_doc", return_value=doc),
			patch.object(msme_take_over, "_fiscal_year_start", return_value=getdate("2026-04-01")),
		):
			self.assertEqual(msme_take_over.backfill_flat_fields(), 1)
		doc.append.assert_called_once_with(msme.CHILD_FIELD, {
			"effective_from": getdate("2026-04-01"), "msme_registered": "Yes", "msme_registration_no": "U1",
			"msme_type": "Small", "msme_contract_done": "Yes",
		})  # fmt: skip
		doc.save.assert_called_once()
		doc.get.return_value = [{"msme_type": "Small"}]  # already has a row: left alone
		with (
			patch("frappe.db.has_column", return_value=True),
			patch("frappe.get_all", return_value=suppliers),
			patch("frappe.get_doc", return_value=doc),
		):
			self.assertEqual(msme_take_over.backfill_flat_fields(), 0)

	def test_old_column_names_are_copied_never_dropped(self):
		with (
			patch("frappe.db.get_table_columns", return_value=["name", "from_date", "effective_from", "contract_done",
															   "msme_contract_done"]),
			patch("frappe.db.sql") as sql,
		):  # fmt: skip
			msme_take_over.copy_renamed_columns()
		statements = " ".join(str(c.args[0]) for c in sql.call_args_list)
		self.assertIn("`effective_from` = `from_date`", statements)
		self.assertIn("`msme_contract_done` = `contract_done`", statements)
		self.assertNotIn("DROP", statements.upper())


class TestOwnership(FrappeTestCase):
	"""The MSME doctypes, report and custom fields are BNS's after migrate on a site without sigzen_msme."""

	def setUp(self):
		frappe.db.savepoint("bns_msme_test")

	def tearDown(self):
		frappe.db.rollback(save_point="bns_msme_test")
		frappe.clear_cache()

	def module(self, doctype, name):
		return frappe.db.get_value(doctype, name, "module")

	def test_bns_has_the_same_names(self):
		self.assertTrue(frappe.db.exists("DocType", msme.CHILD_DOCTYPE))
		self.assertTrue(frappe.db.exists("DocType", msme.SETTINGS))
		self.assertTrue(frappe.db.exists("Report", "MSME Non-Compliance"))
		for dt, fields in msme.CUSTOM_FIELDS.items():
			for f in fields:
				self.assertTrue(frappe.get_meta(dt).has_field(f["fieldname"]), f"{dt}.{f['fieldname']}")
		meta = frappe.get_meta(msme.CHILD_DOCTYPE)
		for fieldname in ("effective_from", "effective_to", "msme_registered", "msme_registration_no", "msme_type",
						  "msme_contract_done"):  # fmt: skip
			self.assertTrue(meta.has_field(fieldname), fieldname)
		for fieldname in ("yes", "no", "interest", "msme_detail_source"):
			self.assertTrue(frappe.get_meta(msme.SETTINGS).has_field(fieldname), fieldname)

	def test_a_field_is_made_only_when_missing_and_one_of_another_app_is_left(self):
		name = "Supplier-custom_msme_details"
		frappe.db.set_value("Custom Field", name, "module", msme.SIGZEN_MODULE)
		frappe.db.delete("Custom Field", {"name": "Address-custom_license_details_tab"})
		with patch.object(msme, "create_custom_fields") as create:
			msme.ensure_custom_fields()
		made = create.call_args.args[0]
		self.assertEqual({dt: [f["fieldname"] for f in fs] for dt, fs in made.items()},
						 {"Address": ["custom_license_details_tab"]})  # fmt: skip
		self.assertEqual(self.module("Custom Field", name), msme.SIGZEN_MODULE)

	def test_sigzen_uninstall_hands_its_records_to_bns(self):
		for dt in msme.DOCTYPES:
			frappe.db.set_value("DocType", dt, "module", msme.SIGZEN_MODULE, update_modified=False)
		frappe.db.set_value("Report", "MSME Non-Compliance", "module", msme.SIGZEN_MODULE, update_modified=False)
		with patch.object(msme, "create_custom_fields"):
			msme.claim_from_sigzen("some_other_app")
			self.assertEqual(self.module("DocType", msme.CHILD_DOCTYPE), msme.SIGZEN_MODULE)
			msme.claim_from_sigzen(msme.SIGZEN_APP)
		for dt in msme.DOCTYPES:
			self.assertEqual(self.module("DocType", dt), msme.MODULE)
		self.assertEqual(self.module("Report", "MSME Non-Compliance"), msme.MODULE)

	def test_bns_uninstall_leaves_sigzens_records_when_sigzen_stays(self):
		msme._move(msme.SIGZEN_MODULE, msme.MODULE, custom_fields=True)  # BNS synced last: the records are its
		with patch.object(msme, "sigzen_installed", return_value=False):
			msme.release_to_sigzen()
		self.assertEqual(self.module("DocType", msme.CHILD_DOCTYPE), msme.MODULE)
		with patch.object(msme, "sigzen_installed", return_value=True):
			msme.release_to_sigzen()
		for dt in msme.DOCTYPES:
			self.assertEqual(self.module("DocType", dt), msme.SIGZEN_MODULE)
		self.assertEqual(self.module("Report", "MSME Non-Compliance"), msme.SIGZEN_MODULE)
		for dt, fields in msme.CUSTOM_FIELDS.items():
			for f in fields:
				self.assertEqual(self.module("Custom Field", f"{dt}-{f['fieldname']}"), msme.SIGZEN_MODULE)
		# what Frappe's uninstall of BNS deletes (by module) no longer holds them
		owned = frappe.get_all("DocType", filters={"module": msme.MODULE}, pluck="name")
		self.assertFalse(set(msme.DOCTYPES) & set(owned))

	def test_hooks(self):
		from business_needed_solutions import hooks

		self.assertIn("business_needed_solutions.business_needed_solutions.msme.claim_from_sigzen",
					  hooks.before_app_uninstall)  # fmt: skip
		self.assertIn("business_needed_solutions.business_needed_solutions.msme.release_to_sigzen", hooks.before_uninstall)
		for dt in ("Supplier", "Address"):
			self.assertIn("business_needed_solutions.business_needed_solutions.msme.validate_msme_details",
						  hooks.doc_events[dt]["validate"])  # fmt: skip
