// Invoice number control (BNS Settings > Document Numbering): tell the user
// when a draft of an earlier month becomes void. The date comes from the server.
frappe.ui.form.on('Sales Invoice', {
    refresh: function(frm) {
        var after = frm.doc.__onload && frm.doc.__onload.bns_void_after;
        if (frm.doc.docstatus === 0 && after) {
            frm.set_intro(
                __('This draft becomes void after {0}. Submit it by then, or discard it.', [frappe.datetime.str_to_user(after)]),
                'orange'
            );
        }
    }
});
