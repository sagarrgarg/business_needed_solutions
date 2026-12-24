/**
 * BNS Customer form:
 *  - BNS Internal Customer: when on, turn off and hide standard Is Internal Customer.
 *  - New customer: Sales Person is mandatory and a Rs 1 credit limit is pre-filled
 *    (internal customers are exempt from both).
 */
const BNS_DEFAULT_CREDIT_LIMIT = 1;

frappe.ui.form.on("Customer", {
	refresh: function (frm) {
		_sync_standard_internal_visibility(frm);
		_apply_new_customer_defaults(frm);
	},
	is_bns_internal_customer: function (frm) {
		if (frm.doc.is_bns_internal_customer) {
			frm.set_value("is_internal_customer", 0);
		}
		_sync_standard_internal_visibility(frm);
		_apply_new_customer_defaults(frm);
	},
	is_internal_customer: function (frm) {
		_apply_new_customer_defaults(frm);
	},
});

function _sync_standard_internal_visibility(frm) {
	// When BNS internal is on, hide standard internal and keep it off
	if (frm.doc.is_bns_internal_customer) {
		frm.set_value("is_internal_customer", 0);
		frm.set_df_property("is_internal_customer", "hidden", 1);
	} else {
		frm.set_df_property("is_internal_customer", "hidden", 0);
	}
}

function _apply_new_customer_defaults(frm) {
	if (!frm.is_new()) return;

	// Only when BNS Settings > New Customer / Supplier Controls is ticked (cached per page load)
	if (frappe.boot.bns_new_party_rules === undefined) {
		frappe
			.xcall(
				"business_needed_solutions.business_needed_solutions.overrides.party_controls.get_new_party_rule_flags"
			)
			.then((flags) => {
				frappe.boot.bns_new_party_rules = flags || {};
				_apply_new_customer_defaults(frm);
			});
		return;
	}
	if (!frappe.boot.bns_new_party_rules.customer) return;

	const internal = frm.doc.is_bns_internal_customer || frm.doc.is_internal_customer;

	// Sales Person mandatory on a new customer
	frm.set_df_property("sales_team", "reqd", internal ? 0 : 1);

	// Rs 1 credit limit for the default company, unless a row is already there
	if (!internal && !(frm.doc.credit_limits || []).length) {
		const company = frappe.defaults.get_user_default("Company");
		if (company) {
			frm.add_child("credit_limits", {
				company: company,
				credit_limit: BNS_DEFAULT_CREDIT_LIMIT,
			});
			frm.refresh_field("credit_limits");
		}
	}
}
