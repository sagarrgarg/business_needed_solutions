/**
 * BNS Internal Supplier: when on, turn off and hide standard Is Internal Supplier.
 */
frappe.ui.form.on("Supplier", {
	refresh: function (frm) {
		_sync_standard_internal_visibility(frm);
	},
	is_bns_internal_supplier: function (frm) {
		if (frm.doc.is_bns_internal_supplier) {
			frm.set_value("is_internal_supplier", 0);
		}
		_sync_standard_internal_visibility(frm);
	},
});

function _sync_standard_internal_visibility(frm) {
	// When BNS internal is on, hide standard internal and keep it off
	if (frm.doc.is_bns_internal_supplier) {
		frm.set_value("is_internal_supplier", 0);
		frm.set_df_property("is_internal_supplier", "hidden", 1);
	} else {
		frm.set_df_property("is_internal_supplier", "hidden", 0);
	}
}

/**
 * New Supplier (BNS Settings > New Customer / Supplier Controls): Tax Withholding Category
 * and Account Manager are mandatory. Internal suppliers are exempt.
 */
frappe.ui.form.on("Supplier", {
	refresh: function (frm) {
		_apply_new_supplier_controls(frm);
	},
	is_bns_internal_supplier: function (frm) {
		_apply_new_supplier_controls(frm);
	},
	is_internal_supplier: function (frm) {
		_apply_new_supplier_controls(frm);
	},
});

function _apply_new_supplier_controls(frm) {
	if (!frm.is_new()) return;

	if (frappe.boot.bns_new_party_rules === undefined) {
		frappe
			.xcall(
				"business_needed_solutions.business_needed_solutions.overrides.party_controls.get_new_party_rule_flags"
			)
			.then((flags) => {
				frappe.boot.bns_new_party_rules = flags || {};
				_apply_new_supplier_controls(frm);
			});
		return;
	}
	if (!frappe.boot.bns_new_party_rules.supplier) return;

	const internal = frm.doc.is_bns_internal_supplier || frm.doc.is_internal_supplier;
	frm.set_df_property("tax_withholding_category", "reqd", internal ? 0 : 1);
	frm.set_df_property("bns_account_manager", "reqd", internal ? 0 : 1);
}

/**
 * MSME (ported from sigzen_msme): the "MSME Details" tab shows only when MSME Settings > MSME Detail Source
 * is Supplier (the rows are read from the Address otherwise).
 */
frappe.ui.form.on("Supplier", {
	refresh(frm) {
		if (!frm.fields_dict.custom_msme_details) return;
		frappe.db.get_single_value("MSME Settings", "msme_detail_source").then((source) => {
			const show = (source || "Supplier") === "Supplier";
			frm.toggle_display("custom_msme_details_tab", show);
			frm.toggle_display("custom_msme_details", show);
		});
	},
});
