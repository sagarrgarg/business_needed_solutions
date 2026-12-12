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
