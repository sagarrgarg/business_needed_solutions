function _show_backfill_result(result) {
    const status_lines = Object.entries(result.by_status || {})
        .map(([k, v]) => `<li><b>${frappe.utils.escape_html(k)}</b>: ${v}</li>`)
        .join('');
    const summary_header = result.dry_run
        ? __('<b>Dry run</b> — no Payment Entries were created or cancelled.')
        : __('<b>Live run</b> — changes were applied.');
    const rows_json = frappe.utils.escape_html(JSON.stringify(result.rows || [], null, 2));
    const html = `
        <p>${summary_header}</p>
        <p>${__('Total Purchase Invoices in scope')}: <b>${result.total || 0}</b></p>
        <ul>${status_lines || '<li>(none)</li>'}</ul>
        <details>
            <summary>${__('Detailed report')} (${(result.rows || []).length})</summary>
            <pre style="max-height: 400px; overflow: auto; font-size: 11px;">${rows_json}</pre>
        </details>
    `;
    frappe.msgprint({ title: __('Backfill Result'), message: html, wide: true });
}

// Module-level realtime listener: stays registered for the session, so a
// background backfill result lands in front of the user even if they've
// navigated away from BNS Settings. Idempotent — guarded by a flag.
if (!window._bns_auto_paid_backfill_listener) {
    window._bns_auto_paid_backfill_listener = true;
    frappe.realtime.on('bns_auto_paid_backfill_done', function(data) {
        _show_backfill_result(data);
    });
}

frappe.ui.form.on('BNS Settings', {
    refresh: function(frm) {
        // Apply List View Settings button
        frm.add_custom_button(__('Apply List View Settings'), function() {
            frm.call({
                doc: frm.doc,
                method: 'apply_settings',
                freeze: true,
                freeze_message: __('Applying Settings...'),
                callback: function(r) {
                    if (r.message) {
                        frappe.show_alert({
                            message: __('Settings Applied Successfully'),
                            indicator: 'green'
                        });
                    }
                }
            });
        }, __('Actions'));

        // GL/SLE Audit — open the audit report (cutoff set there)
        frm.add_custom_button(__('Run GL/SLE Audit'), function() {
            const route = ['query-report', 'GL SLE Audit'];
            const today = frappe.datetime.get_today();
            const default_cutoff = frappe.datetime.add_months(today, -3);
            frappe.route_options = {
                cutoff_date: default_cutoff,
                company: frappe.defaults.get_user_default('Company') || undefined,
            };
            frappe.set_route(route);
        }, __('Actions'));

        // Backfill auto-paid supplier PIs (cancel + recreate wrong-account PEs,
        // pay residuals against the supplier's configured MOP account)
        frm.add_custom_button(__('Backfill Auto-Paid Supplier PIs'), function() {
            const d = new frappe.ui.Dialog({
                title: __('Backfill Auto-Paid Supplier PIs'),
                fields: [
                    {
                        label: __('Supplier (optional)'),
                        fieldname: 'supplier',
                        fieldtype: 'Link',
                        options: 'Supplier',
                        get_query: function() {
                            return { filters: { bns_auto_paid_supplier: 1 } };
                        },
                        description: __('Leave blank to process every auto-paid supplier.'),
                    },
                    {
                        label: __('From Posting Date'),
                        fieldname: 'from_date',
                        fieldtype: 'Date',
                    },
                    {
                        label: __('To Posting Date'),
                        fieldname: 'to_date',
                        fieldtype: 'Date',
                    },
                    {
                        label: __('Dry Run (recommended first)'),
                        fieldname: 'dry_run',
                        fieldtype: 'Check',
                        default: 1,
                        description: __('When checked: plan without writing. Uncheck to actually cancel + recreate Payment Entries and pay residuals.'),
                    },
                ],
                primary_action_label: __('Run'),
                primary_action: function(values) {
                    frappe.call({
                        method: 'business_needed_solutions.business_needed_solutions.overrides.auto_paid_supplier.backfill_auto_paid_supplier',
                        args: values,
                        freeze: true,
                        freeze_message: __('Running backfill…'),
                        callback: function(r) {
                            if (!r.message) return;
                            d.hide();
                            if (r.message.enqueued) {
                                frappe.show_alert({
                                    message: __('Backfill enqueued for {0} Purchase Invoices. You will be notified when it completes.', [r.message.total || 0]),
                                    indicator: 'blue',
                                }, 10);
                            } else {
                                _show_backfill_result(r.message);
                            }
                        },
                    });
                },
            });
            d.show();
        }, __('Actions'));

        // Backdate: Clear existing address preferred flags
        frm.add_custom_button(__('Clear Existing Address Flags (Backdate)'), function() {
            frappe.confirm(
                __('This will set is_primary_address and is_shipping_address to 0 on all Address records. Use this when you have enabled "Suppress Preferred Billing & Shipping Address" and need to clear existing flags. Continue?'),
                function() {
                    frappe.call({
                        method: 'business_needed_solutions.business_needed_solutions.overrides.address_preferred_flags.clear_existing_address_flags',
                        freeze: true,
                        freeze_message: __('Clearing address flags...'),
                        callback: function(r) {
                            if (!r.exc && r.message) {
                                frappe.show_alert({
                                    message: __('Cleared flags on {0} address(es)', [r.message.updated || 0]),
                                    indicator: 'green'
                                });
                            }
                        }
                    });
                }
            );
        }, __('Actions'));
    }
});

// Document Numbering tab (overrides/invoice_number_control.py).
frappe.ui.form.on('BNS Settings', {
    setup: function(frm) {
        frm.set_query('amend_new_number_doctypes', function() {
            return {filters: {is_submittable: 1, istable: 0, issingle: 0}};
        });
    },
    refresh: function(frm) {
        bns_render_amend_rule_status(frm);
    },
    void_unsubmitted_invoices: function(frm) {
        if (!frm.doc.void_unsubmitted_invoices) return;
        if (!frm.doc.void_days_after_month_end) frm.set_value('void_days_after_month_end', 3);
        if (!frm.doc.void_notify_role) frm.set_value('void_notify_role', 'Accounts Manager');
    },
    show_drafts_to_void: function(frm) {
        bns_open_draft_list(frm, 'void');
    },
    show_older_drafts: function(frm) {
        bns_open_draft_list(frm, 'older');
    },
    add_major_documents: function(frm) {
        frappe.xcall('business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.get_major_documents')
            .then(function(doctypes) {
                var have = (frm.doc.amend_new_number_doctypes || []).map(function(r) { return r.document_type; });
                doctypes.forEach(function(dt) {
                    if (have.indexOf(dt) === -1) frm.add_child('amend_new_number_doctypes', {document_type: dt});
                });
                frm.refresh_field('amend_new_number_doctypes');
                frm.dirty();
                frappe.show_alert({message: __('Major documents added. Save to apply.'), indicator: 'blue'});
            });
    },
    amend_with_new_number: function(frm) {
        bns_render_amend_rule_status(frm);
    }
});

function bns_open_draft_list(frm, kind) {
    if (frm.is_dirty()) {
        frappe.msgprint(__('Save the settings first.'));
        return;
    }
    frappe.xcall('business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.get_draft_list_filters', {kind: kind})
        .then(function(filters) {
            frappe.route_options = filters;
            frappe.set_route('List', 'Sales Invoice');
        });
}

function bns_render_amend_rule_status(frm) {
    var field = frm.get_field('amend_rule_status');
    if (!field) return;
    if (!frm.doc.amend_with_new_number || !(frm.doc.amend_new_number_doctypes || []).length) {
        field.$wrapper.empty();
        return;
    }
    frappe.xcall('business_needed_solutions.business_needed_solutions.overrides.invoice_number_control.get_amend_rule_status')
        .then(function(rows) {
            if (!rows.length) {
                field.$wrapper.empty();
                return;
            }
            var body = rows.map(function(r) {
                var note = r.differs
                    ? '<span class="indicator-pill red">' + __('Changed in Frappe: amended documents get {0}', [__(r.action)]) + '</span>'
                    : '<span class="indicator-pill green">' + __('New number') + '</span>';
                return '<tr><td>' + frappe.utils.escape_html(__(r.document_type)) + '</td><td>' + note + '</td></tr>';
            }).join('');
            field.$wrapper.html(
                '<div class="text-muted small" style="margin-bottom:6px">' +
                __('Rule Frappe holds now (Document Naming Settings > Amended Documents). Save again to restore a changed rule.') +
                '</div><table class="table table-bordered table-sm"><tbody>' + body + '</tbody></table>'
            );
        });
}
