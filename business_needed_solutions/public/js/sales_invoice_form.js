frappe.ui.form.on('Sales Invoice', {
    validate: function(frm) {
        if (frm.doc.is_return || !frm.doc.is_bns_internal_customer) {
            return;
        }
        const company_gstin = (frm.doc.company_gstin || '').trim();
        const billing_gstin = (frm.doc.billing_address_gstin || '').trim();
        if (!company_gstin || !billing_gstin || company_gstin === billing_gstin) {
            return;
        }
        const dn_names = Array.from(
            new Set((frm.doc.items || []).map(d => (d.delivery_note || '').trim()).filter(Boolean))
        );
        if (!dn_names.length) {
            return;
        }

        frappe.call({
            method: 'business_needed_solutions.bns_branch_accounting.utils.check_existing_internal_si_for_dn',
            args: {
                delivery_notes: dn_names,
                current_si: frm.doc.name || null
            },
            async: false,
            callback: function(r) {
                const result = r && r.message;
                if (!result || !result.exists) return;
                frappe.validated = false;
                frappe.msgprint({
                    title: __('Duplicate Internal Sales Invoice Not Allowed'),
                    indicator: 'red',
                    message: __(
                        'Delivery Note {0} is already linked to Sales Invoice {1} ({2}). You cannot create another internal Sales Invoice for the same Delivery Note.',
                        [result.delivery_note, result.sales_invoice, result.docstatus_label || __('Draft')]
                    )
                });
            }
        });
    },

    bns_is_invoice_discount_credit_note: function(frm) {
        if (!frm.doc.is_return || !frm.doc.bns_is_invoice_discount_credit_note) return;
        if (frm.doc.docstatus !== 0) return;
        let changed = false;
        (frm.doc.items || []).forEach(function (row) {
            ['delivery_note', 'dn_detail', 'sales_order', 'so_detail'].forEach(function (fld) {
                if (row[fld]) {
                    frappe.model.set_value(row.doctype, row.name, fld, null);
                    changed = true;
                }
            });
        });
        if (frm.doc.update_stock) frm.set_value('update_stock', 0);
        if (changed) frm.refresh_field('items');
    },

    is_return: function(frm) {
        if (!frm.doc.is_return && frm.doc.bns_is_invoice_discount_credit_note) {
            frm.set_value('bns_is_invoice_discount_credit_note', 0);
        }
    },

    // POD: preview what the server will set when the delivered qty is saved
    bns_pod_delivered_qty: function(frm) {
        if (frm.doc.is_return) return;  // returns carry no POD
        const total = flt(frm.doc.total_qty);
        const qty = flt(frm.doc.bns_pod_delivered_qty);
        if (qty > total) {
            frappe.show_alert({
                message: __('Delivered Qty cannot be more than the Invoice Qty ({0}).', [total]),
                indicator: 'red'
            });
            return;
        }
        frm.set_value('bns_pod_difference_qty', flt(total - qty));
        if (qty > 0) {
            frm.set_value('bns_pod_status', qty >= total ? 'Delivered' : 'Partially Delivered');
        }
    },

    refresh: function(frm) {
        // BNS asset-transfer picker: scope the item-row Asset field to units that
        // are actually eligible to dispatch (right item + company, transferable
        // status, not already in transit).
        frm.set_query('asset', 'items', function(doc, cdt, cdn) {
            const row = locals[cdt][cdn];
            return {
                query: 'business_needed_solutions.bns_branch_accounting.utils.bns_transferable_asset_query',
                filters: { item_code: row.item_code, company: doc.company }
            };
        });

        // Keep the read-only POD quantities in step with the invoice (display only, not marked dirty)
        if (frm.doc.docstatus === 1 && !frm.doc.is_return) {
            const pod_total = flt(frm.doc.total_qty);
            const pod_diff = flt(pod_total - flt(frm.doc.bns_pod_delivered_qty));
            if (flt(frm.doc.bns_pod_invoice_qty) !== pod_total) {
                frm.doc.bns_pod_invoice_qty = pod_total;
                frm.refresh_field('bns_pod_invoice_qty');
            }
            if (flt(frm.doc.bns_pod_difference_qty) !== pod_diff) {
                frm.doc.bns_pod_difference_qty = pod_diff;
                frm.refresh_field('bns_pod_difference_qty');
            }
        }

        // Show missing POD warning banner if document is submitted and has incomplete POD fields
        // (same rule as the POD Dashboard: a status and date, plus attachment and delivered qty
        // unless the invoice is Not Delivered; returns carry no POD)
        if (frm.doc.docstatus === 1 && !frm.doc.is_return && frm.doc.gst_category !== 'Unregistered' && frm.doc.is_bns_internal_customer !== 1) {
            const pod_status = frm.doc.bns_pod_status;
            const pod_incomplete = !pod_status || !frm.doc.bns_pod_date ||
                (pod_status !== 'Not Delivered' &&
                    (!frm.doc.bns_pod_attachment || flt(frm.doc.bns_pod_delivered_qty) <= 0));
            if (pod_incomplete) {
                frm.dashboard.set_headline(
                    __("<strong>Alert:</strong> Proof of Delivery (POD) details are incomplete. Please complete them in the <strong>POD Details</strong> section in the Details tab."),
                    "orange"
                );
            }
        }

        // Value-only Credit Note shortcut: shown on draft return SIs. Flips
        // update_stock off and zeroes every item qty so the SI matches the
        // zero-qty-return shape detected by the BNS Settings opt-in bypass
        // (allow_zero_qty_return_si_bypass) — used for marketplace cashback
        // / promo refunds where money is refunded but no stock comes back.
        if (frm.doc.docstatus === 0 && frm.doc.is_return) {
            frm.add_custom_button(__('Zero Qty Refund'), function () {
                frappe.confirm(
                    __('Set Update Stock = off and qty = 0 on every line? Use this only for value-only return invoices (no stock physically returned).'),
                    function () {
                        frm.set_value('update_stock', 0);
                        (frm.doc.items || []).forEach(function (row) {
                            frappe.model.set_value(row.doctype, row.name, 'qty', 0);
                        });
                        frm.refresh_field('items');
                        frappe.show_alert({ message: __('Zero-qty refund applied. Save to recompute totals.'), indicator: 'orange' });
                    }
                );
            }, __('Actions'));
        }

        // Show button to convert to BNS Internal if customer is BNS internal but SI is not marked
        // OR if SI is marked but status is not "BNS Internally Transferred"
        if (frm.doc.docstatus == 1) {
            frappe.db.get_value("Customer", frm.doc.customer, "is_bns_internal_customer", (r) => {
                if (r && r.is_bns_internal_customer) {
                    // Check if SI needs conversion: either flag not set OR flag set but status not updated
                    const needs_conversion = !frm.doc.is_bns_internal_customer || 
                                           (frm.doc.is_bns_internal_customer && frm.doc.status !== "BNS Internally Transferred");
                    
                    if (needs_conversion) {
                    frm.add_custom_button(__('Convert to BNS Internal'), function() {
                        // Check if PI exists with supplier_invoice_number matching SI name
                        frappe.call({
                            method: 'business_needed_solutions.bns_branch_accounting.utils.get_purchase_invoice_by_supplier_invoice',
                            args: {
                                sales_invoice: frm.doc.name
                            },
                            callback: function(pi_result) {
                                let pi_details = null;
                                let default_pi = null;
                                
                                if (pi_result.message && pi_result.message.found) {
                                    pi_details = pi_result.message;
                                    default_pi = pi_details.name;
                                }
                                
                                const fields = [
                                    {
                                        label: __('Purchase Invoice'),
                                        fieldname: 'purchase_invoice',
                                        fieldtype: 'Link',
                                        options: 'Purchase Invoice',
                                        reqd: 0,
                                        default: default_pi,
                                        description: __('Optional: Link existing Purchase Invoice')
                                    }
                                ];
                                
                                // Add details section if PI found
                                if (pi_details) {
                                    fields.push({
                                        fieldtype: 'Section Break',
                                        label: __('Purchase Invoice Details')
                                    });
                                    fields.push({
                                        fieldtype: 'HTML',
                                        options: `
                                            <div style="padding: 10px; background: #f0f0f0; border-radius: 4px;">
                                                <strong>${__('Found Purchase Invoice')}:</strong> ${pi_details.name}<br>
                                                <strong>${__('Supplier')}:</strong> ${pi_details.supplier || '-'}<br>
                                                <strong>${__('Posting Date')}:</strong> ${pi_details.posting_date || '-'}<br>
                                                <strong>${__('Grand Total')}:</strong> ${frappe.format(pi_details.grand_total || 0, {fieldtype: 'Currency'})}<br>
                                                <strong>${__('Status')}:</strong> ${pi_details.status || '-'}
                                            </div>
                                        `
                                    });
                                }
                                
                                const d = new frappe.ui.Dialog({
                                    title: __('Convert to BNS Internally Transferred'),
                                    fields: fields,
                                    primary_action_label: __('Convert'),
                                    primary_action(values) {
                                        if (values.purchase_invoice) {
                                            // Validate items match before converting
                                            frappe.call({
                                                method: 'business_needed_solutions.bns_branch_accounting.utils.validate_si_pi_items_match',
                                                args: {
                                                    sales_invoice: frm.doc.name,
                                                    purchase_invoice: values.purchase_invoice
                                                },
                                                callback: function(validation_result) {
                                                    if (validation_result.message && !validation_result.message.match) {
                                                        frappe.msgprint({
                                                            title: __('Validation Failed'),
                                                            message: validation_result.message.message || __('Items and quantities do not match'),
                                                            indicator: 'red'
                                                        });
                                                        return;
                                                    }
                                                    
                                                    // Proceed with conversion
                                                    frappe.call({
                                                        method: 'business_needed_solutions.bns_branch_accounting.utils.convert_sales_invoice_to_bns_internal',
                                                        args: {
                                                            sales_invoice: frm.doc.name,
                                                            purchase_invoice: values.purchase_invoice
                                                        },
                                                        freeze: true,
                                                        freeze_message: __('Converting...'),
                                                        callback: function(r) {
                                                            if (!r.exc) {
                                                                frappe.show_alert({
                                                                    message: r.message.message || __('Converted successfully'),
                                                                    indicator: 'green'
                                                                });
                                                                frm.reload_doc();
                                                                d.hide();
                                                            }
                                                        }
                                                    });
                                                }
                                            });
                                        } else {
                                            // No PI provided, just convert SI
                                            frappe.call({
                                                method: 'business_needed_solutions.bns_branch_accounting.utils.convert_sales_invoice_to_bns_internal',
                                                args: {
                                                    sales_invoice: frm.doc.name,
                                                    purchase_invoice: null
                                                },
                                                freeze: true,
                                                freeze_message: __('Converting...'),
                                                callback: function(r) {
                                                    if (!r.exc) {
                                                        frappe.show_alert({
                                                            message: r.message.message || __('Converted successfully'),
                                                            indicator: 'green'
                                                        });
                                                        frm.reload_doc();
                                                        d.hide();
                                                    }
                                                }
                                            });
                                        }
                                    }
                                });
                                d.show();
                            }
                        });
                    }, __('Actions'));
                    }
                }
            });
        }
        
        // Link/Unlink with Purchase Invoice buttons
        if (frm.doc.docstatus == 1) {
            if (!frm.doc.bns_inter_company_reference) {
                // Check if there's a PI with bill_no matching SI name
                frappe.call({
                    method: 'business_needed_solutions.bns_branch_accounting.utils.get_purchase_invoice_by_supplier_invoice',
                    args: {
                        sales_invoice: frm.doc.name
                    },
                    callback: function(pi_result) {
                        // Only show link button if PI found with matching bill_no
                        if (pi_result.message && pi_result.message.found) {
                            frm.add_custom_button(__('Link Purchase Invoice'), function() {
                                const fields = [
                                    {
                                        label: __('Purchase Invoice'),
                                        fieldname: 'purchase_invoice',
                                        fieldtype: 'Link',
                                        options: 'Purchase Invoice',
                                        reqd: 1,
                                        default: pi_result.message.name,
                                        get_filters: function() {
                                            const filters = {
                                                'docstatus': 1
                                            };
                                            // Filter by company match
                                            if (frm.doc.company) {
                                                filters['company'] = frm.doc.company;
                                            }
                                            // Filter by date: PI posting_date should be >= SI posting_date
                                            if (frm.doc.posting_date) {
                                                filters['posting_date'] = ['>=', frm.doc.posting_date];
                                            }
                                            // Filter by bill_no matching SI name
                                            if (frm.doc.name) {
                                                filters['bill_no'] = frm.doc.name;
                                            }
                                            return filters;
                                        },
                                        description: __('Purchase Invoice with matching supplier invoice number')
                                    }
                                ];
                                
                                const d = new frappe.ui.Dialog({
                                    title: __('Link Purchase Invoice'),
                                    fields: fields,
                                    primary_action_label: __('Link'),
                                    primary_action(values) {
                                        if (!values.purchase_invoice) {
                                            frappe.msgprint({
                                                title: __('Validation Error'),
                                                message: __('Purchase Invoice is required'),
                                                indicator: 'red'
                                            });
                                            return;
                                        }
                                        
                                        frappe.call({
                                            method: 'business_needed_solutions.bns_branch_accounting.utils.link_si_pi',
                                            args: {
                                                sales_invoice: frm.doc.name,
                                                purchase_invoice: values.purchase_invoice
                                            },
                                            freeze: true,
                                            freeze_message: __('Linking...'),
                                            callback: function(r) {
                                                if (!r.exc) {
                                                    frappe.show_alert({
                                                        message: r.message.message || __('Linked successfully'),
                                                        indicator: 'green'
                                                    });
                                                    frm.reload_doc();
                                                    d.hide();
                                                }
                                            }
                                        });
                                    }
                                });
                                d.show();
                            }, __('Actions'));
                        }
                    }
                });
            }
        }
        
        // Only show button if the e-Waybill status is 'Pending' or 'Not Applicable'
        if (["Pending", "Not Applicable"].includes(frm.doc.e_waybill_status)) {
            frm.add_custom_button(__('Update Vehicle/Transporter Info'), function() {
                // Open a dialog to take input from the user
                const d = new frappe.ui.Dialog({
                    title: __('Update Vehicle or Transporter Details'),
                    fields: [
                        {
                            label: 'Vehicle No',
                            fieldname: 'vehicle_no',
                            fieldtype: 'Data',
                            default: frm.doc.vehicle_no,  // Set default value from form
                            reqd: 0
                        },
                        {
                            label: 'Transporter',
                            fieldname: 'transporter',
                            fieldtype: 'Link',
                            options: 'Supplier',
                            default: frm.doc.transporter,
                            reqd: 0,
                            get_query: () => {
                                return {
                                    filters: {
                                        is_transporter: 1
                                    }
                                };
                            }
                        }
                    ],
                    primary_action_label: __('Update'),
                    primary_action(values) {
                        // Call the server-side method to update vehicle/transporter info
                        frappe.call({
                            method: 'business_needed_solutions.update_vehicle.update_vehicle_or_transporter',
                            args: {
                                doctype: frm.doctype,
                                docname: frm.doc.name,
                                vehicle_no: values.vehicle_no,
                                transporter: values.transporter
                            },
                            callback: function(r) {
                                if (!r.exc) {
                                    frm.reload_doc();
                                    d.hide();
                                }
                            }
                        });
                    }
                });

                d.show();
            }, __('e-Waybill'));
        }
        
        // BNS Internal Purchase Invoice/Receipt buttons
        // Show if: status is "BNS Internally Transferred" and docstatus == 1
        if (
            frm.doc.status === "BNS Internally Transferred" &&
            frm.doc.docstatus == 1
        ) {
            // Show Purchase Invoice button only if no PR exists for this SI (PR takes precedence)
            frappe.db.get_value("Purchase Receipt", {
                supplier_delivery_note: frm.doc.name,
                docstatus: 1
            }, "name").then(function(r) {
                var pr_exists = !!(r && r.message && r.message.name);
                if (!pr_exists) {
                    frm.add_custom_button(
                        __("BNS Internal Purchase Invoice"),
                        function() {
                            frappe.model.open_mapped_doc({
                                method: "business_needed_solutions.bns_branch_accounting.utils.make_bns_internal_purchase_invoice",
                                frm: frm,
                            });
                        },
                        __("Create")
                    );
                }
            });
            
            // Purchase Receipt button (only for non-return SIs)
            if (!frm.doc.is_return && frm.doc.items && frm.doc.items.length > 0) {
                // Check if SI is made from Delivery Note (items have delivery_note reference)
                let has_dn_reference = frm.doc.items.some(item => item.delivery_note);
                
                if (has_dn_reference) {
                    // Show PR button immediately if DN reference exists
                    frm.add_custom_button(
                        __("BNS Internal Purchase Receipt"),
                        function() {
                            frappe.model.open_mapped_doc({
                                method: "business_needed_solutions.bns_branch_accounting.utils.make_bns_internal_purchase_receipt_from_si",
                                frm: frm,
                            });
                        },
                        __("Create")
                    );
                    frm.page.set_inner_btn_group_as_primary(__("Create"));
                } else {
                    // Check if any item maintains stock by fetching from Item doctype
                    let item_codes = frm.doc.items
                        .filter(item => item.item_code)
                        .map(item => item.item_code);
                    
                    if (item_codes.length > 0) {
                        frappe.db.get_list("Item", {
                            filters: {
                                name: ["in", item_codes],
                                is_stock_item: 1
                            },
                            fields: ["name"],
                            limit: 1
                        }).then(r => {
                            if (r && r.length > 0) {
                                frm.add_custom_button(
                                    __("BNS Internal Purchase Receipt"),
                                    function() {
                                        frappe.model.open_mapped_doc({
                                            method: "business_needed_solutions.bns_branch_accounting.utils.make_bns_internal_purchase_receipt_from_si",
                                            frm: frm,
                                        });
                                    },
                                    __("Create")
                                );
                                frm.page.set_inner_btn_group_as_primary(__("Create"));
                            }
                        });
                    }
                }
            }
        }

        if (
            frm.doc.is_return &&
            frm.doc.is_bns_internal_customer &&
            frm.doc.docstatus == 1
        ) {
            frappe.db.get_value("Purchase Invoice", {
                bns_inter_company_reference: frm.doc.name,
                docstatus: ["!=", 2]
            }, "name").then(function(r) {
                var pi_exists = !!(r && r.message && r.message.name);
                if (!pi_exists) {
                    frm.add_custom_button(
                        __("BNS Internal Debit Note"),
                        function() {
                            frappe.model.open_mapped_doc({
                                method: "business_needed_solutions.bns_branch_accounting.utils.make_bns_internal_purchase_invoice",
                                frm: frm,
                            });
                        },
                        __("Create")
                    );
                    frm.page.set_inner_btn_group_as_primary(__("Create"));
                }
            });
        }
    }
});