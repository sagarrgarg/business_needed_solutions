"""Tests for invoice number control (overrides/invoice_number_control.py). Made-up data.

    bench --site <site> run-tests --app business_needed_solutions \
        --module business_needed_solutions.business_needed_solutions.tests.test_invoice_number_control
"""

from datetime import date
from unittest.mock import patch

import frappe
from frappe.model.naming import set_new_name
from frappe.tests import IntegrationTestCase
from frappe.tests.classes.context_managers import freeze_time

# Imported here, not inside a test: ERPNext's test helpers build their test
# data and commit the first time they are imported. Imported inside a test,
# that commit would keep the BNS Settings the test had just changed.
from erpnext.accounts.doctype.sales_invoice.test_sales_invoice import create_sales_invoice

from business_needed_solutions.business_needed_solutions.overrides import invoice_number_control as inc

AMENDED_ROWS = "Amended Document Naming Settings"


def save_settings(**values):
	doc = frappe.get_single("BNS Settings")
	doc.update(values)
	doc.save()
	return doc


def listed(*doctypes):
	return [{"document_type": dt} for dt in doctypes]


def frappe_rules() -> dict:
	return {
		r.document_type: r.action
		for r in frappe.get_all(
			AMENDED_ROWS,
			fields=["document_type", "action"],
			filters={"parenttype": "Document Naming Settings"},
		)
	}


def set_frappe_rule(doctype, action):
	"""A rule set directly in Frappe, as a person would on Document Naming Settings."""
	dns = frappe.get_doc("Document Naming Settings")
	for row in dns.amend_naming_override:
		if row.document_type == doctype:
			row.action = action
			break
	else:
		dns.append("amend_naming_override", {"document_type": doctype, "action": action})
	dns.update_amendment_rule()


class InvoiceNumberTestBase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.default_amend = frappe.db.get_single_value("Document Naming Settings", "default_amend_naming")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		super().tearDown()


class TestAmendedDocumentSettings(InvoiceNumberTestBase):
	def test_system_manager_can_add_and_remove(self):
		# Only System Manager changes BNS Settings; it is not Administrator,
		# and may not delete rows of Document Naming Settings itself.
		_user_with_roles("inc-sysmgr@example.com", ["System Manager", "Accounts Manager"])
		frappe.set_user("inc-sysmgr@example.com")
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice", "Journal Entry"))
		save_settings(amend_new_number_doctypes=listed("Sales Invoice"))
		self.assertNotIn("Journal Entry", frappe_rules())
		save_settings(amend_with_new_number=0)
		self.assertNotIn("Sales Invoice", frappe_rules())

	def test_switch_off_writes_nothing(self):
		before = frappe_rules()
		save_settings(amend_with_new_number=0, amend_new_number_doctypes=listed("Sales Invoice"))
		self.assertEqual(frappe_rules(), before)

	def test_listed_documents_get_default_naming(self):
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice", "Journal Entry"))
		rules = frappe_rules()
		self.assertEqual(rules.get("Sales Invoice"), "Default Naming")
		self.assertEqual(rules.get("Journal Entry"), "Default Naming")
		self.assertEqual(
			frappe.db.get_single_value("Document Naming Settings", "default_amend_naming"), self.default_amend
		)

	def test_removed_and_switched_off_rows_go(self):
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice", "Journal Entry"))
		save_settings(amend_new_number_doctypes=listed("Sales Invoice"))
		self.assertNotIn("Journal Entry", frappe_rules())
		self.assertEqual(frappe_rules().get("Sales Invoice"), "Default Naming")
		save_settings(amend_with_new_number=0)
		self.assertNotIn("Sales Invoice", frappe_rules())

	def test_row_set_in_frappe_for_another_document_survives(self):
		set_frappe_rule("Quotation", "Amend Counter")
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice"))
		save_settings(amend_with_new_number=0)
		self.assertEqual(frappe_rules().get("Quotation"), "Amend Counter")

	def test_document_without_running_number_refused(self):
		for doctype in ("BOM", "Salary Structure", "Customer"):
			if not frappe.db.exists("DocType", doctype):
				continue
			with self.assertRaises(frappe.ValidationError) as ctx:
				save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed(doctype))
			self.assertIn(doctype, str(ctx.exception))

	def test_list_required_when_on(self):
		with self.assertRaises(frappe.ValidationError):
			save_settings(amend_with_new_number=1, amend_new_number_doctypes=[])

	def test_major_documents_are_all_accepted(self):
		self.assertEqual(len(inc.MAJOR_DOCUMENTS), 11)
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed(*inc.MAJOR_DOCUMENTS))
		rules = frappe_rules()
		self.assertTrue(all(rules.get(dt) == "Default Naming" for dt in inc.MAJOR_DOCUMENTS))

	def test_status_marks_a_rule_changed_in_frappe(self):
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice", "Journal Entry"))
		set_frappe_rule("Journal Entry", "Amend Counter")
		status = {r["document_type"]: r for r in inc.get_amend_rule_status()}
		self.assertFalse(status["Sales Invoice"]["differs"])
		self.assertTrue(status["Journal Entry"]["differs"])
		self.assertEqual(status["Journal Entry"]["action"], "Amend Counter")

	def test_accounts_manager_cannot_change_the_fields(self):
		user = _user_with_roles("bns-inc-am@example.com", ["Accounts Manager"])
		frappe.set_user(user)
		doc = frappe.get_single("BNS Settings")
		doc.amend_with_new_number = 1
		doc.void_days_after_month_end = 7
		doc.save()
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_single_value("BNS Settings", "amend_with_new_number"), 0)
		self.assertNotEqual(frappe.db.get_single_value("BNS Settings", "void_days_after_month_end"), 7)


class TestAmendedNumbers(InvoiceNumberTestBase):
	def _amended_name(self, doctype):
		doc = frappe.new_doc(doctype)
		doc.amended_from = "ZZ-AMEND-TEST-00001"
		if doc.meta.has_field("company"):
			doc.company = frappe.db.get_single_value("Global Defaults", "default_company")
		set_new_name(doc)
		return doc.name

	def test_major_documents_take_the_next_number(self):
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed(*inc.MAJOR_DOCUMENTS))
		for doctype in inc.MAJOR_DOCUMENTS:
			name = self._amended_name(doctype)
			self.assertFalse(name.startswith("ZZ-AMEND-TEST"), f"{doctype}: {name}")

	def test_unlisted_document_keeps_the_counter(self):
		frappe.db.set_single_value("Document Naming Settings", "default_amend_naming", "Amend Counter")
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice"))
		self.assertEqual(self._amended_name("Journal Entry"), "ZZ-AMEND-TEST-00001-1")


class TestVoidSettings(InvoiceNumberTestBase):
	def _on(self, **values):
		base = {"void_unsubmitted_invoices": 1, "void_apply_from": "2026-11-01", "void_days_after_month_end": 3}
		base.update(values)
		return save_settings(**base)

	def test_days_accepted(self):
		for days in (0, 3, 10):
			self._on(void_days_after_month_end=days)
			self.assertEqual(frappe.db.get_single_value("BNS Settings", "void_days_after_month_end"), days)

	def test_days_refused(self):
		for days in (-1, 11, None, ""):
			with self.assertRaises(frappe.ValidationError, msg=repr(days)):
				self._on(void_days_after_month_end=days)

	def test_apply_from_must_be_first_of_month(self):
		with self.assertRaises(frappe.ValidationError):
			self._on(void_apply_from="2026-11-02")
		with self.assertRaises(frappe.ValidationError):
			self._on(void_apply_from=None)

	def test_refused_without_discard(self):
		with patch.object(inc, "discard_available", lambda: False):
			with self.assertRaises(frappe.ValidationError):
				self._on()

	def test_switch_off_needs_nothing(self):
		save_settings(void_unsubmitted_invoices=0, void_apply_from=None, void_days_after_month_end=None)


def _user_with_roles(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Test",
				"send_welcome_email": 0,
				"user_type": "System User",
			}
		).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	user.roles = []
	for role in roles:
		user.append("roles", {"role": role})
	user.save(ignore_permissions=True)
	return email


# ---------------------------------------------------------------------------
# Sales Invoice month rules (real invoices on the ERPNext test company)
# ---------------------------------------------------------------------------



def void_on(apply_from="2026-11-01", days=3, role="Accounts Manager"):
	save_settings(
		void_unsubmitted_invoices=1,
		void_apply_from=apply_from,
		void_days_after_month_end=days,
		void_notify_role=role,
	)


def make_invoice(on, posting_date=None, submit=False, **fields):
	"""A Sales Invoice made on day `on` (dated `posting_date` if given)."""

	with freeze_time(f"{on} 10:00:00"):
		si = create_sales_invoice(do_not_save=1)
		if posting_date:
			si.set_posting_time = 1
			si.posting_date = posting_date
			si.due_date = posting_date
		si.update(fields)
		si.insert()
		if submit:
			si.submit()
	return si


def stored(si, *fields):
	return frappe.db.get_value("Sales Invoice", si.name, list(fields) if len(fields) > 1 else fields[0])


class TestMonthHelpers(InvoiceNumberTestBase):
	def test_last_allowed_day(self):
		self.assertEqual(inc.last_allowed_day(date(2026, 11, 18), 3), date(2026, 12, 3))
		self.assertEqual(inc.last_allowed_day(date(2026, 12, 30), 3), date(2027, 1, 3))
		self.assertEqual(inc.last_allowed_day(date(2028, 2, 10), 3), date(2028, 3, 3))  # leap year
		self.assertEqual(inc.last_allowed_day(date(2027, 2, 10), 3), date(2027, 3, 3))
		self.assertEqual(inc.last_allowed_day(date(2026, 11, 18), 0), date(2026, 11, 30))

	def test_closed_through(self):
		self.assertEqual(inc.closed_through(date(2026, 12, 3), 3), date(2026, 10, 31))
		self.assertEqual(inc.closed_through(date(2026, 12, 4), 3), date(2026, 11, 30))
		self.assertEqual(inc.closed_through(date(2026, 12, 1), 0), date(2026, 11, 30))
		self.assertEqual(inc.closed_through(date(2027, 1, 4), 3), date(2026, 12, 31))
		self.assertEqual(inc.closed_through(date(2028, 3, 4), 3), date(2028, 2, 29))


class TestMonthRules(InvoiceNumberTestBase):
	def setUp(self):
		super().setUp()
		void_on()
		self.draft = make_invoice("2026-11-18")

	def test_submit_on_last_allowed_day_keeps_the_month(self):
		with freeze_time("2026-12-03 18:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			si.submit()
		self.assertEqual(stored(si, "docstatus"), 1)
		self.assertEqual(str(stored(si, "posting_date")), "2026-11-18")

	def test_refused_the_day_after(self):
		with freeze_time("2026-12-04 09:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			self.assertRaises(frappe.ValidationError, si.submit)
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			self.assertRaises(frappe.ValidationError, si.save)

	def test_zero_days_refused_on_the_first(self):
		void_on(days=0)
		with freeze_time("2026-12-01 09:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			self.assertRaises(frappe.ValidationError, si.submit)

	def test_save_in_next_month_keeps_the_date(self):
		with freeze_time("2026-12-02 11:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			si.remarks = "edited"
			si.save()
		self.assertEqual(str(stored(si, "posting_date")), "2026-11-18")

	def test_same_month_save_behaves_as_before(self):
		with freeze_time("2026-11-25 11:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			si.due_date = None  # ERPNext moves the date to today, as before
			si.payment_schedule = []
			si.save()
		self.assertEqual(str(stored(si, "posting_date")), "2026-11-25")

	def test_moving_to_another_month_refused(self):
		for target in ("2026-12-01", "2026-10-31"):
			with freeze_time("2026-11-20 11:00:00"):
				si = frappe.get_doc("Sales Invoice", self.draft.name)
				si.set_posting_time = 1
				si.posting_date = target
				si.due_date = target
				self.assertRaises(frappe.ValidationError, si.save)

	def test_new_invoice_must_be_dated_this_month(self):
		for target in ("2026-11-28", "2027-01-05"):
			with self.assertRaises(frappe.ValidationError, msg=target):
				make_invoice("2026-12-02", posting_date=target)

	def test_december_to_january(self):
		draft = make_invoice("2026-12-30")
		with freeze_time("2027-01-03 12:00:00"):
			frappe.get_doc("Sales Invoice", draft.name).submit()
		self.assertEqual(str(stored(draft, "posting_date")), "2026-12-30")
		late = make_invoice("2026-12-31")
		with freeze_time("2027-01-04 09:00:00"):
			self.assertRaises(frappe.ValidationError, frappe.get_doc("Sales Invoice", late.name).submit)

	def test_amended_from_earlier_month_is_dated_today(self):
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice"))
		si = make_invoice("2026-11-10", submit=True)
		with freeze_time("2026-12-05 10:00:00"):
			si = frappe.get_doc("Sales Invoice", si.name)
			si.cancel()
			amended = frappe.copy_doc(si)
			amended.amended_from = si.name
			amended.docstatus = 0
			amended.bns_void_reason = "copied by the browser"  # amending in the browser copies No Copy fields
			amended.insert()
		self.assertEqual(str(amended.posting_date), "2026-12-05")
		self.assertGreaterEqual(str(amended.due_date), "2026-12-05")
		self.assertFalse(amended.name.endswith("-1"))
		self.assertFalse(amended.bns_void_reason)

	def test_amended_in_same_month_keeps_its_date(self):
		si = make_invoice("2026-11-10", submit=True)
		with freeze_time("2026-11-20 10:00:00"):
			si = frappe.get_doc("Sales Invoice", si.name)
			si.cancel()
			amended = frappe.copy_doc(si)
			amended.amended_from = si.name
			amended.docstatus = 0
			amended.insert()
		self.assertEqual(str(amended.posting_date), "2026-11-10")

	def test_form_shows_when_a_draft_becomes_void(self):
		with freeze_time("2026-12-02 10:00:00"):
			si = frappe.get_doc("Sales Invoice", self.draft.name)
			si.run_method("onload")
			self.assertEqual(str(si.get_onload().get("bns_void_after")), "2026-12-03")


class TestSwitchedOff(InvoiceNumberTestBase):
	def test_everything_as_before(self):
		save_settings(void_unsubmitted_invoices=0)
		draft = make_invoice("2026-11-18")
		with freeze_time("2026-12-10 11:00:00"):
			si = frappe.get_doc("Sales Invoice", draft.name)
			si.due_date = None
			si.payment_schedule = []
			si.save()
			self.assertEqual(str(stored(si, "posting_date")), "2026-12-10")
			inc.run_daily()
		self.assertEqual(stored(si, "docstatus"), 0)
		frappe.delete_doc("Sales Invoice", si.name)
		self.assertFalse(frappe.db.exists("Sales Invoice", si.name))


class TestVoidJob(InvoiceNumberTestBase):
	def setUp(self):
		super().setUp()
		void_on()
		self.nov = make_invoice("2026-11-18")
		self.dec = make_invoice("2026-12-01")
		void_on(apply_from="2026-10-01")
		self.oct = make_invoice("2026-10-15")
		void_on()  # Apply From November: the October draft is older and never touched
		self.opening = make_invoice("2026-11-19", is_opening="Yes")

	def _status(self, si):
		return stored(si, "docstatus")

	def test_void_after_the_last_day(self):
		with freeze_time("2026-12-03 23:00:00"):
			inc.run_daily()
		self.assertEqual(self._status(self.nov), 0)
		with freeze_time("2026-12-04 01:00:00"):
			inc.run_daily()
		self.assertEqual(self._status(self.nov), 2)
		self.assertEqual(stored(self.nov, "status"), "Cancelled")
		self.assertIn("03-12-2026", stored(self.nov, "bns_void_reason"))
		self.assertTrue(
			frappe.db.exists("Comment", {"reference_doctype": "Sales Invoice", "reference_name": self.nov.name})
		)
		for other in (self.dec, self.oct, self.opening):
			self.assertEqual(self._status(other), 0, other.name)
		for ledger in ("GL Entry", "Stock Ledger Entry", "Payment Ledger Entry"):
			self.assertFalse(frappe.db.exists(ledger, {"voucher_no": self.nov.name}), ledger)

	def test_second_run_changes_nothing(self):
		with freeze_time("2026-12-05 01:00:00"):
			inc.run_daily()
			modified = stored(self.nov, "modified")
			inc.run_daily()
		self.assertEqual(stored(self.nov, "modified"), modified)

	def test_missed_nights_are_made_up(self):
		with freeze_time("2027-01-05 01:00:00"):
			inc.run_daily()
		self.assertEqual(self._status(self.nov), 2)
		self.assertEqual(self._status(self.dec), 2)

	def test_one_bad_invoice_does_not_stop_the_others(self):
		other = make_invoice("2026-11-20")
		real = frappe.model.document.Document.discard

		def flaky(doc):
			if doc.name == self.nov.name:
				raise frappe.ValidationError("boom")
			return real(doc)

		with patch.object(frappe.model.document.Document, "discard", flaky):
			with freeze_time("2026-12-04 01:00:00"):
				inc.run_daily()
		self.assertEqual(self._status(self.nov), 0)
		self.assertEqual(self._status(other), 2)

	def test_no_submit_code_runs(self):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import SalesInvoice

		with patch.object(SalesInvoice, "on_submit", side_effect=AssertionError("submit ran")):
			with freeze_time("2026-12-04 01:00:00"):
				inc.run_daily()
		self.assertEqual(self._status(self.nov), 2)

	def test_void_cannot_be_submitted_edited_or_deleted(self):
		with freeze_time("2026-12-04 01:00:00"):
			inc.run_daily()
		si = frappe.get_doc("Sales Invoice", self.nov.name)
		self.assertRaises(frappe.ValidationError, si.submit)
		si = frappe.get_doc("Sales Invoice", self.nov.name)
		si.remarks = "x"
		self.assertRaises(frappe.ValidationError, si.save)
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Sales Invoice", self.nov.name)
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Sales Invoice", self.nov.name, force=1)


class TestNoDeletion(InvoiceNumberTestBase):
	def setUp(self):
		super().setUp()
		void_on()

	def test_draft_and_cancelled_cannot_be_deleted(self):
		draft = make_invoice("2026-11-18")
		with self.assertRaises(frappe.ValidationError) as ctx:
			frappe.delete_doc("Sales Invoice", draft.name)
		self.assertIn("Discard", str(ctx.exception))
		si = make_invoice("2026-11-18", submit=True)
		with freeze_time("2026-11-20 10:00:00"):
			frappe.get_doc("Sales Invoice", si.name).cancel()
		self.assertRaises(frappe.ValidationError, frappe.delete_doc, "Sales Invoice", si.name)

	def test_older_draft_can_still_be_deleted(self):
		void_on(apply_from="2026-12-01")
		draft = make_invoice("2026-11-18")
		frappe.delete_doc("Sales Invoice", draft.name)
		self.assertFalse(frappe.db.exists("Sales Invoice", draft.name))

	def test_api_delete_refused(self):
		draft = make_invoice("2026-11-18")
		from frappe.client import delete

		self.assertRaises(frappe.ValidationError, delete, "Sales Invoice", draft.name)


class TestMarketplaceInvoices(InvoiceNumberTestBase):
	"""Invoices that carry another system's own number are not covered."""

	def setUp(self):
		super().setUp()
		void_on()

	def _own_number(self, on, posting_date, name):
	
		with freeze_time(f"{on} 10:00:00"):
			si = create_sales_invoice(do_not_save=1)
			si.set_posting_time = 1
			si.posting_date = posting_date
			si.due_date = posting_date
			si.name = name
			si.flags.name_set = True
			si.insert()
		return si

	def test_past_month_import_submit_and_cleanup(self):
		si = self._own_number("2027-01-20", "2026-11-15", "MKTTEST-00001")
		self.assertEqual(si.name, "MKTTEST-00001")
		self.assertEqual(stored(si, "bns_outside_series"), 1)
		with freeze_time("2027-01-21 10:00:00"):
			frappe.get_doc("Sales Invoice", si.name).submit()
		self.assertEqual(stored(si, "docstatus"), 1)
		stale = self._own_number("2027-01-20", "2026-11-16", "MKTTEST-00002")
		with freeze_time("2027-01-22 01:00:00"):
			inc.run_daily()
			self.assertEqual(stored(stale, "docstatus"), 0)
			frappe.delete_doc("Sales Invoice", stale.name, force=1)
		self.assertFalse(frappe.db.exists("Sales Invoice", stale.name))


class TestWarnings(InvoiceNumberTestBase):
	def setUp(self):
		super().setUp()
		self.user = _user_with_roles("bns-inc-warn@example.com", ["Accounts Manager", "Accounts User"])
		void_on()

	def _alerts(self):
		return frappe.get_all(
			"Notification Log", filters={"for_user": self.user, "document_type": "Sales Invoice"}, pluck="subject"
		)

	def _waiting(self, on):
		with freeze_time(f"{on} 20:00:00"):
			return frappe.db.count("Sales Invoice", inc._covered_draft_filters("2026-11-01", "2026-11-30"))

	def test_warned_on_month_end_and_last_day_only(self):
		make_invoice("2026-11-18")
		with freeze_time("2026-11-29 20:00:00"):
			inc.run_daily()
		self.assertEqual(self._alerts(), [])
		with freeze_time("2026-11-30 20:00:00"):
			inc.run_daily()
			inc.run_daily()
		self.assertEqual(len(self._alerts()), 1)
		self.assertTrue(self._alerts()[0].startswith(f"{self._waiting('2026-11-30')} "))
		with freeze_time("2026-12-02 20:00:00"):
			inc.run_daily()
		self.assertEqual(len(self._alerts()), 1)
		with freeze_time("2026-12-03 20:00:00"):
			inc.run_daily()
		self.assertEqual(len(self._alerts()), 2)

	def test_nothing_sent_without_drafts(self):
		void_on(apply_from="2031-05-01")  # a month with no invoices at all
		with freeze_time("2031-05-31 20:00:00"):
			inc.run_daily()
		self.assertEqual(self._alerts(), [])


class TestTable13(InvoiceNumberTestBase):
	"""GSTR-1 Table 13 counts a void invoice as cancelled, in one range."""

	def test_one_range_with_void_counted_cancelled(self):
		try:
			from india_compliance.gst_india.utils.gstr_1.gstr_1_data import GSTR1DocumentIssuedSummary
		except ImportError:
			self.skipTest("India Compliance is not installed")
		void_on()
		invoices = []
		for i in range(1, 6):
			si = make_invoice("2026-11-10", naming_series="T-SINV-")
			invoices.append(si)
		# Rename into one made-up, consecutive series so Table 13 can range them.
		names = [f"TBLTST-{i:05d}" for i in range(1, 6)]
		for si, name in zip(invoices, names):
			frappe.rename_doc("Sales Invoice", si.name, name, force=True)
			si.name = name
		with freeze_time("2026-11-10 12:00:00"):
			for name in names[:4]:
				frappe.get_doc("Sales Invoice", name).submit()
			frappe.get_doc("Sales Invoice", names[3]).cancel()
		with freeze_time("2026-12-04 01:00:00"):
			inc.run_daily()
		self.assertEqual(stored(invoices[4], "docstatus"), 2)
		company = invoices[0].company
		rows = GSTR1DocumentIssuedSummary(
			frappe._dict(company=company, from_date="2026-11-01", to_date="2026-11-30", company_gstin=None, company_address=None)
		).get_data()
		ours = [r for r in rows if str(r["from_serial_no"]).startswith("TBLTST")]
		self.assertEqual(len(ours), 1, rows)
		self.assertEqual(ours[0]["total_issued"], 5)
		self.assertEqual(ours[0]["cancelled"], 2)
		self.assertEqual(ours[0]["total_draft"], 0)

		# The cancelled invoice amended in the same month takes the next number
		# and stays inside the range.
		save_settings(amend_with_new_number=1, amend_new_number_doctypes=listed("Sales Invoice"))
		with freeze_time("2026-11-10 15:00:00"):
			cancelled = frappe.get_doc("Sales Invoice", names[3])
			amended = frappe.copy_doc(cancelled)
			amended.amended_from = cancelled.name
			amended.docstatus = 0
			amended.insert()
			self.assertFalse(amended.name.endswith("-1"))
			frappe.rename_doc("Sales Invoice", amended.name, "TBLTST-00006", force=True)
			frappe.get_doc("Sales Invoice", "TBLTST-00006").submit()
		rows = GSTR1DocumentIssuedSummary(
			frappe._dict(company=company, from_date="2026-11-01", to_date="2026-11-30", company_gstin=None, company_address=None)
		).get_data()
		ours = [r for r in rows if str(r["from_serial_no"]).startswith("TBLTST")]
		self.assertEqual(len(ours), 1, rows)
		self.assertEqual((ours[0]["to_serial_no"], ours[0]["total_issued"], ours[0]["cancelled"]), ("TBLTST-00006", 6, 2))


class TestKeepsItsNumber(InvoiceNumberTestBase):
	"""What POS Awesome and webshop ask before they delete a draft invoice."""

	def test_covered_draft_keeps_its_number(self):
		void_on()
		draft = make_invoice("2026-11-18")
		self.assertTrue(inc.keeps_its_number("Sales Invoice", draft.name))

	def test_not_covered(self):
		void_on(apply_from="2026-12-01")
		older = make_invoice("2026-11-18")
		self.assertFalse(inc.keeps_its_number("Sales Invoice", older.name))
		self.assertFalse(inc.keeps_its_number("POS Invoice", "anything"))
		self.assertFalse(inc.keeps_its_number("Sales Invoice", "no such invoice"))
		save_settings(void_unsubmitted_invoices=0)
		self.assertFalse(inc.keeps_its_number("Sales Invoice", older.name))
