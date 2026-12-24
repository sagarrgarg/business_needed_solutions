frappe.ui.form.on('BNS Branch Accounting Settings', {
  refresh: function(frm) {
    frm.add_custom_button(__('Repair Internal Reference Glitches'), function() {
      const d = new frappe.ui.Dialog({
        title: __('Repair Internal Reference Glitches'),
        size: 'extra-large',
        fields: [
          {
            fieldtype: 'HTML',
            fieldname: 'info',
            options:
              '<div style="padding:8px 10px;background:#fff8e6;border:1px solid #f0d98c;border-radius:4px;margin-bottom:8px;font-size:12px">' +
              __('Clears legacy <b>bns_inter_company_reference</b> glitches: refs on non-internal-party documents (pre-no_copy Duplicate/Amend artifacts), duplicate claimants on one DN/SI (keeps the one the source back-references), and conflicting claims. Only the reference fields are touched — no status, GL or stock changes. Ambiguous rows are skipped with a reason. Run Preview first.') +
              '</div>'
          },
          { fieldtype: 'HTML', fieldname: 'results' }
        ],
        primary_action_label: __('Apply Repair'),
        primary_action: function() {
          frappe.confirm(
            __('Clear the planned references? Each change is logged as a Comment on the document.'),
            function() { run_repair(0); }
          );
        },
        secondary_action_label: __('Preview (Dry Run)'),
        secondary_action: function() { run_repair(1); }
      });

      function render_results(m) {
        const esc = frappe.utils.escape_html;
        let html =
          '<p><b>' + (m.dry_run ? __('Preview') : __('Applied')) + '</b> · ' +
          __('Planned') + ': <b>' + m.total_planned + '</b> · ' +
          __('Skipped') + ': <b>' + m.total_skipped + '</b></p>';

        if ((m.actions || []).length) {
          html += '<p style="margin-bottom:4px"><b>' + __('Actions') + '</b></p>' +
            '<div style="max-height:260px;overflow:auto"><table class="table table-condensed" style="font-size:11px">' +
            '<thead><tr><th>' + __('Doctype') + '</th><th>' + __('Document') + '</th><th>' + __('Action') + '</th><th>' + __('Reason') + '</th></tr></thead><tbody>';
          m.actions.forEach(function(a) {
            html += '<tr><td>' + esc(a.doctype) + '</td><td>' + esc(a.name) + '</td><td>' +
              esc(a.action) + '</td><td>' + esc(a.reason) + '</td></tr>';
          });
          html += '</tbody></table></div>';
        }
        if ((m.skipped || []).length) {
          html += '<p style="margin:8px 0 4px"><b>' + __('Skipped (manual decision needed)') + '</b></p>' +
            '<div style="max-height:200px;overflow:auto"><table class="table table-condensed" style="font-size:11px"><tbody>';
          m.skipped.forEach(function(s) {
            html += '<tr><td>' + esc(s.doctype) + '</td><td>' + esc(s.name) + '</td>' +
              '<td style="color:#b45309">' + esc(s.reason) + '</td></tr>';
          });
          html += '</tbody></table></div>';
        }
        if (!(m.actions || []).length && !(m.skipped || []).length) {
          html += '<p style="color:#16a34a">' + __('Nothing to repair — no glitch rows found.') + '</p>';
        }
        d.fields_dict.results.$wrapper.html(html);
      }

      function run_repair(dry_run) {
        frappe.call({
          method: 'business_needed_solutions.bns_branch_accounting.utils.repair_internal_reference_glitches',
          args: { dry_run: dry_run },
          freeze: true,
          freeze_message: dry_run ? __('Scanning for glitches...') : __('Repairing references...'),
          callback: function(r) {
            if (!r.message) return;
            render_results(r.message);
            if (!dry_run && r.message.total_planned) {
              frappe.show_alert({
                message: __('Cleared {0} reference(s). Re-run the Internal Transfer Receive Mismatch report to verify.', [r.message.total_planned]),
                indicator: 'green'
              }, 8);
            }
          }
        });
      }

      d.show();
    }, __('Repair'));

    frm.add_custom_button(__('Bulk Convert to BNS Internal'), function() {
      let previewData = null;

      const fields = [
        {
          label: __('From Date'),
          fieldname: 'from_date',
          fieldtype: 'Date',
          reqd: 1,
          default: frappe.datetime.add_months(frappe.datetime.get_today(), -1)
        },
        {
          fieldtype: 'Column Break'
        },
        {
          label: __('Force Update'),
          fieldname: 'force',
          fieldtype: 'Check',
          default: 0,
          description: __('Update even if is_bns_internal_customer/supplier is already ticked')
        },
        {
          fieldtype: 'Section Break',
          label: __('Preview')
        },
        {
          fieldtype: 'HTML',
          fieldname: 'preview_html',
          options: '<div id="preview-content" style="padding: 10px; background: #f0f0f0; border-radius: 4px; min-height: 100px;">' +
                   '<p style="text-align: center; color: #666;">Click "Preview" to see counts</p></div>'
        }
      ];

      const updatePreview = function(dialog) {
        const values = dialog.get_values();
        if (!values.from_date) {
          return;
        }

        frappe.call({
          method: 'business_needed_solutions.bns_branch_accounting.utils.get_bulk_conversion_preview',
          args: {
            from_date: values.from_date,
            force: values.force ? 1 : 0
          },
          freeze: true,
          freeze_message: __('Getting preview...'),
          callback: function(r) {
            if (!r.exc && r.message) {
              previewData = r.message;
              const preview = r.message;
              const previewHtml = `
                <div style="padding: 15px; background: #fff; border-radius: 4px;">
                  <h4 style="margin-top: 0;">${__('Documents to be converted:')}</h4>
                  <table style="width: 100%; border-collapse: collapse;">
                    <tr>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd;"><strong>${__('Sales Invoice')}:</strong></td>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd; text-align: right;">${preview.sales_invoice_count || 0}</td>
                    </tr>
                    <tr>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd;"><strong>${__('Purchase Invoice')}:</strong></td>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd; text-align: right;">${preview.purchase_invoice_count || 0}</td>
                    </tr>
                    <tr>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd;"><strong>${__('Delivery Note')}:</strong></td>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd; text-align: right;">${preview.delivery_note_count || 0}</td>
                    </tr>
                    <tr>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd;"><strong>${__('Purchase Receipt')}:</strong></td>
                      <td style="padding: 8px; border-bottom: 1px solid #ddd; text-align: right;">${preview.purchase_receipt_count || 0}</td>
                    </tr>
                    <tr style="background: #f9f9f9;">
                      <td style="padding: 8px;"><strong>${__('Total')}:</strong></td>
                      <td style="padding: 8px; text-align: right;"><strong>${preview.total_count || 0}</strong></td>
                    </tr>
                  </table>
                </div>
              `;

              dialog.fields_dict.preview_html.$wrapper.html(previewHtml);

              if (preview.total_count === 0) {
                frappe.show_alert({
                  message: __('No documents found to convert'),
                  indicator: 'orange'
                });
              } else {
                frappe.show_alert({
                  message: __('Preview updated. Found {0} document(s) to convert', preview.total_count),
                  indicator: 'blue'
                });
              }
            }
          }
        });
      };

      const d = new frappe.ui.Dialog({
        title: __('Bulk Convert to BNS Internal'),
        fields: fields,
        primary_action_label: __('Convert'),
        primary_action(values) {
          if (!values.from_date) {
            frappe.msgprint({
              title: __('Validation Error'),
              message: __('From Date is required'),
              indicator: 'red'
            });
            return;
          }

          if (!previewData || !previewData.total_count || previewData.total_count === 0) {
            frappe.msgprint({
              title: __('No Documents'),
              message: __('Please preview first. No documents found to convert.'),
              indicator: 'orange'
            });
            return;
          }

          const totalCount = previewData.total_count || 0;

          frappe.confirm(
            __('Are you sure you want to convert {0} document(s) to BNS Internally Transferred?', totalCount),
            function() {
              frappe.call({
                method: 'business_needed_solutions.bns_branch_accounting.utils.bulk_convert_to_bns_internal',
                args: {
                  from_date: values.from_date,
                  force: values.force ? 1 : 0
                },
                freeze: true,
                freeze_message: __('Converting documents...'),
                callback: function(r) {
                  if (!r.exc) {
                    frappe.show_alert({
                      message: r.message.message || __('Conversion completed successfully'),
                      indicator: 'green'
                    });
                    d.hide();
                  }
                }
              });
            }
          );
        },
        secondary_action_label: __('Preview'),
        secondary_action(values) {
          updatePreview(d);
        }
      });

      d.onhide = function() {
        previewData = null;
      };

      d.show();

      setTimeout(function() {
        if (d.fields_dict.from_date) {
          d.fields_dict.from_date.$input.on('change', function() {
            if (d.fields_dict.from_date.get_value()) {
              updatePreview(d);
            }
          });
        }

        if (d.fields_dict.force) {
          d.fields_dict.force.$input.on('change', function() {
            if (d.fields_dict.from_date && d.fields_dict.from_date.get_value()) {
              updatePreview(d);
            }
          });
        }
      }, 100);
    }, __('Actions'));

    frm.add_custom_button(__('Verify & Repost Internal Transfers'), async function() {
      let cutoffDate = null;
      const cutoffFy = frm.doc.internal_transfer_cutoff_fy;
      if (cutoffFy) {
        const r = await frappe.db.get_value("Fiscal Year", cutoffFy, "year_start_date");
        cutoffDate = (r && r.message && r.message.year_start_date) || null;
      }
      let lastVerifyData = null;

      const escapeCsvField = function(val) {
        if (val == null) return '';
        const str = String(val);
        if (str.includes(',') || str.includes('"') || str.includes('\n')) {
          return '"' + str.replace(/"/g, '""') + '"';
        }
        return str;
      };

      const downloadReport = function() {
        if (!lastVerifyData) {
          frappe.msgprint(__('No verification data available. Run Verify first.'));
          return;
        }
        const rows = [];
        rows.push(['Category', 'Chain Type', 'Delivery Note', 'Sales Invoice',
          'Purchase Receipt', 'Purchase Invoice', 'Issues / Reason'].join(','));

        for (const c of (lastVerifyData.partially_linked || [])) {
          rows.push([
            escapeCsvField('Partially Linked'),
            escapeCsvField(c.chain_type),
            escapeCsvField(c.docs.dn || ''),
            escapeCsvField(c.docs.si || ''),
            escapeCsvField(c.docs.pr || ''),
            escapeCsvField(c.docs.pi || ''),
            escapeCsvField((c.issues || []).join('; '))
          ].join(','));
        }

        for (const c of (lastVerifyData.unlinked || [])) {
          rows.push([
            escapeCsvField('Unlinked'),
            escapeCsvField(c.chain_type),
            escapeCsvField(c.docs.dn || ''),
            escapeCsvField(c.docs.si || ''),
            escapeCsvField(c.docs.pr || ''),
            escapeCsvField(c.docs.pi || ''),
            escapeCsvField((c.issues || []).join('; '))
          ].join(','));
        }

        for (const f of (lastVerifyData.fix_results || [])) {
          let category = 'Fix: ' + (f.action || 'unknown');
          if (f.action === 'fixed') category = 'DN→PR Fixed';
          else if (f.action === 'skipped') category = 'DN→PR Skipped';
          else if (f.action === 'error') category = 'DN→PR Error';
          rows.push([
            escapeCsvField(category),
            escapeCsvField('DN->PR'),
            escapeCsvField(f.dn || ''),
            escapeCsvField(''),
            escapeCsvField(f.pr || ''),
            escapeCsvField(''),
            escapeCsvField(f.reason || '')
          ].join(','));
        }

        const csvContent = '\uFEFF' + rows.join('\n');
        const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        const cutoff = (lastVerifyData.summary && lastVerifyData.summary.cutoff_date) || 'report';
        a.href = url;
        a.download = 'internal_transfer_verify_' + cutoff + '.csv';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
      };

      const fields = [
        {
          label: __('Cutoff Date'),
          fieldname: 'cutoff_date',
          fieldtype: 'Date',
          reqd: 1,
          default: cutoffDate || frappe.datetime.add_months(frappe.datetime.get_today(), -3),
          description: __('Verify and repost all internal transfers on or after this date')
        },
        {
          fieldtype: 'Column Break'
        },
        {
          label: __('Repost Fully Linked'),
          fieldname: 'repost',
          fieldtype: 'Check',
          default: 1,
          description: __('Create Repost Item Valuation entries for all fully-linked chains')
        },
        {
          fieldtype: 'Section Break',
          label: __('Fix Options')
        },
        {
          label: __('Fix Partial DN→PR'),
          fieldname: 'fix_partial_dn_pr',
          fieldtype: 'Check',
          default: 0,
          description: __('Attempt to fix partially linked DN→PR chains. Skips if item, rate, taxable amount, or warehouse mismatch is detected.')
        },
        {
          fieldtype: 'Section Break',
          label: __('Results')
        },
        {
          fieldtype: 'HTML',
          fieldname: 'results_html',
          options: '<div id="verify-results" style="padding: 10px; background: #f0f0f0; border-radius: 4px; min-height: 80px;">' +
                   '<p style="text-align: center; color: #666;">' + __('Click "Verify" to check linkage or "Run" to verify and repost') + '</p></div>'
        }
      ];

      const renderResults = function(dialog, data) {
        if (!data || !data.summary) return;
        lastVerifyData = data;
        const s = data.summary;
        let chainRows = '';
        for (const [chainType, counts] of Object.entries(s.chains_by_type || {})) {
          chainRows += `<tr>
            <td style="padding: 6px; border-bottom: 1px solid #ddd;">${chainType}</td>
            <td style="padding: 6px; border-bottom: 1px solid #ddd; text-align: right; color: green;">${counts.fully_linked || 0}</td>
            <td style="padding: 6px; border-bottom: 1px solid #ddd; text-align: right; color: orange;">${counts.partially_linked || 0}</td>
            <td style="padding: 6px; border-bottom: 1px solid #ddd; text-align: right; color: red;">${counts.unlinked || 0}</td>
          </tr>`;
        }

        let issuesList = '';
        if (data.partially_linked && data.partially_linked.length) {
          issuesList = '<h5 style="margin-top: 12px;">' + __('Partially Linked (needs attention):') + '</h5><ul style="max-height: 200px; overflow-y: auto;">';
          for (const c of data.partially_linked.slice(0, 20)) {
            const docLinks = Object.entries(c.docs).map(([k, v]) => `${k.toUpperCase()}: ${v}`).join(', ');
            const issueText = (c.issues || []).slice(0, 2).join('; ');
            issuesList += `<li><strong>${c.chain_type}</strong> (${docLinks}): ${issueText}</li>`;
          }
          if (data.partially_linked.length > 20) {
            issuesList += `<li>... and ${data.partially_linked.length - 20} more</li>`;
          }
          issuesList += '</ul>';
        }

        let fixSection = '';
        if (s.fix_partial_dn_pr && data.fix_results && data.fix_results.length) {
          const fixed = data.fix_results.filter(f => f.action === 'fixed');
          const skipped = data.fix_results.filter(f => f.action === 'skipped');
          const errored = data.fix_results.filter(f => f.action === 'error');

          fixSection = `<h5 style="margin-top: 12px;">${__('DN→PR Fix Results')}:
            <span style="color: green;">${fixed.length} ${__('fixed')}</span>,
            <span style="color: orange;">${skipped.length} ${__('skipped')}</span>,
            <span style="color: red;">${errored.length} ${__('errors')}</span>
          </h5>`;

          if (skipped.length) {
            fixSection += `<details style="margin-bottom: 8px;"><summary style="cursor: pointer; color: orange;">${__('Skipped')} (${skipped.length})</summary>`;
            fixSection += '<ul style="max-height: 200px; overflow-y: auto;">';
            for (const f of skipped.slice(0, 30)) {
              fixSection += `<li>DN: ${f.dn}, PR: ${f.pr} — ${f.reason}</li>`;
            }
            if (skipped.length > 30) {
              fixSection += `<li>... and ${skipped.length - 30} more</li>`;
            }
            fixSection += '</ul></details>';
          }

          if (fixed.length) {
            fixSection += `<details style="margin-bottom: 8px;"><summary style="cursor: pointer; color: green;">${__('Fixed')} (${fixed.length})</summary>`;
            fixSection += '<ul style="max-height: 150px; overflow-y: auto;">';
            for (const f of fixed.slice(0, 30)) {
              fixSection += `<li>DN: ${f.dn} ↔ PR: ${f.pr}</li>`;
            }
            if (fixed.length > 30) {
              fixSection += `<li>... and ${fixed.length - 30} more</li>`;
            }
            fixSection += '</ul></details>';
          }

          if (errored.length) {
            fixSection += `<details style="margin-bottom: 8px;"><summary style="cursor: pointer; color: red;">${__('Errors')} (${errored.length})</summary>`;
            fixSection += '<ul style="max-height: 150px; overflow-y: auto;">';
            for (const f of errored.slice(0, 20)) {
              fixSection += `<li>DN: ${f.dn}, PR: ${f.pr} — ${f.reason}</li>`;
            }
            fixSection += '</ul></details>';
          }
        }

        const html = `
          <div style="padding: 10px; background: #fff; border-radius: 4px;">
            <h4 style="margin-top: 0;">${__('Verification Summary')} (${__('Cutoff')}: ${s.cutoff_date})</h4>
            <table style="width: 100%; border-collapse: collapse; margin-bottom: 10px;">
              <thead><tr>
                <th style="padding: 6px; border-bottom: 2px solid #ddd; text-align: left;">${__('Chain Type')}</th>
                <th style="padding: 6px; border-bottom: 2px solid #ddd; text-align: right;">${__('Linked')}</th>
                <th style="padding: 6px; border-bottom: 2px solid #ddd; text-align: right;">${__('Partial')}</th>
                <th style="padding: 6px; border-bottom: 2px solid #ddd; text-align: right;">${__('Unlinked')}</th>
              </tr></thead>
              <tbody>${chainRows}</tbody>
              <tfoot><tr style="background: #f9f9f9; font-weight: bold;">
                <td style="padding: 6px;">${__('Total')}</td>
                <td style="padding: 6px; text-align: right; color: green;">${s.fully_linked}</td>
                <td style="padding: 6px; text-align: right; color: orange;">${s.partially_linked}</td>
                <td style="padding: 6px; text-align: right; color: red;">${s.unlinked}</td>
              </tr></tfoot>
            </table>
            ${s.repost_enabled ? '<p><strong>' + __('Reposted') + ':</strong> ' + s.reposted_count + ' ' + __('documents') +
              (s.repost_error_count ? ' (' + s.repost_error_count + ' ' + __('errors') + ')' : '') + '</p>' : ''}
            ${(s.partially_linked || s.unlinked || (data.fix_results && data.fix_results.length))
              ? '<div style="margin: 10px 0;"><button class="btn btn-xs btn-default btn-download-report">' +
                '<svg style="width:14px;height:14px;margin-right:4px;vertical-align:text-bottom;" viewBox="0 0 24 24"><path fill="currentColor" d="M5,20H19V18H5M19,9H15V3H9V9H5L12,16L19,9Z"/></svg>' +
                __('Download Report') + '</button></div>'
              : ''}
            ${fixSection}
            ${issuesList}
          </div>`;
        dialog.fields_dict.results_html.$wrapper.html(html);
        dialog.fields_dict.results_html.$wrapper.find('.btn-download-report').on('click', function() {
          downloadReport();
        });
      };

      const d = new frappe.ui.Dialog({
        title: __('Verify & Repost Internal Transfers'),
        fields: fields,
        size: 'large',
        primary_action_label: __('Run'),
        primary_action(values) {
          if (!values.cutoff_date) {
            frappe.msgprint(__('Cutoff Date is required'));
            return;
          }
          const actionParts = [values.cutoff_date];
          const actionDescs = [];
          if (values.repost) actionDescs.push(__('repost fully-linked ones'));
          if (values.fix_partial_dn_pr) actionDescs.push(__('fix partial DN→PR'));
          if (!actionDescs.length) actionDescs.push(__('report only'));

          frappe.confirm(
            __('This will verify all internal transfer chains from {0} and {1}. Continue?',
              [values.cutoff_date, actionDescs.join(', ')]),
            function() {
              frappe.call({
                method: 'business_needed_solutions.bns_branch_accounting.utils.enqueue_verify_and_repost_internal_transfers',
                args: {
                  cutoff_date: values.cutoff_date,
                  repost: values.repost ? 1 : 0,
                  fix_partial_dn_pr: values.fix_partial_dn_pr ? 1 : 0
                },
                freeze: true,
                freeze_message: __('Enqueuing background job...'),
                callback: function(r) {
                  if (!r.exc && r.message) {
                    frappe.show_alert({
                      message: r.message.message || __('Job enqueued successfully'),
                      indicator: 'green'
                    });
                    d.hide();
                  }
                }
              });
            }
          );
        },
        secondary_action_label: __('Verify'),
        secondary_action() {
          const values = d.get_values(true);
          if (!values || !values.cutoff_date) {
            frappe.msgprint(__('Cutoff Date is required'));
            return;
          }
          frappe.call({
            method: 'business_needed_solutions.bns_branch_accounting.utils.verify_and_repost_internal_transfers',
            args: {
              cutoff_date: values.cutoff_date,
              repost: 0,
              fix_partial_dn_pr: values.fix_partial_dn_pr ? 1 : 0
            },
            freeze: true,
            freeze_message: __('Verifying linkage...'),
            callback: function(r) {
              if (!r.exc && r.message) {
                renderResults(d, r.message);
                frappe.show_alert({
                  message: r.message.message || __('Verification complete'),
                  indicator: 'blue'
                });
              }
            }
          });
        }
      });

      d.show();
    }, __('Actions'));
  }
});

// Branch Migration (Branch tab): runs branch_migrate.py as one background job
// at a time; the server is authoritative for every refusal.
// hooks.py doctype_js also includes this file, so the form script holds it
// twice: only var/function declarations here, and handlers registered once.
var BNS_BRANCH_API = 'business_needed_solutions.bns_branch_accounting.branch_migrate.';
var BNS_BRANCH_EVENT = 'bns_branch_migration';
var bns_branch_migration_registered;

if (!bns_branch_migration_registered) {
bns_branch_migration_registered = true;
frappe.ui.form.on('BNS Branch Accounting Settings', {
  setup: function(frm) {
    frappe.realtime.on(BNS_BRANCH_EVENT, function(data) {
      if (!frm.bns_branch_pending) return;
      if (data.progress) {
        frappe.show_progress(__('Branch Migration'), data.progress[0], data.progress[1], data.label || '');
        return;
      }
      if (data.done) {
        frappe.hide_progress();
        const after = frm.bns_branch_pending;
        frm.bns_branch_pending = null;
        frm.reload_doc().then(function() { after(data); });
      }
    });
  },

  refresh: function(frm) {
    if (!frappe.user.has_role('System Manager')) return;
    bns_branch_show_from_date(frm);

    var group = __('Branch Migration');
    var cost_center_mode = frm.doc.branch_dimension === 'Cost Center';
    var blocked_msg = __('Branch Dimension is Cost Center. Set it back to Location and save first.');

    frm.add_custom_button(__('Create Branch Cost Centers'), function() {
      bns_branch_run(frm, 'create_cost_centers', 0, function(data) {
        bns_branch_report_dialog(frm, data, __('Commit'), function() {
          frappe.confirm(__('Create and update these branch Cost Centers?'), function() {
            bns_branch_run(frm, 'create_cost_centers', 1, function(res) { bns_branch_report_dialog(frm, res); });
          });
        });
      });
    }, group);

    frm.add_custom_button(__('Migrate: Dry Run'), function() {
      bns_branch_run(frm, 'migrate', 0, function(data) { bns_branch_report_dialog(frm, data); });
    }, group);

    const commit_btn = frm.add_custom_button(__('Migrate: Commit'), function() {
      if (cost_center_mode) return frappe.msgprint(blocked_msg);
      frappe.confirm(
        __('This writes the branch Cost Center onto every document row, ledger entry and asset from the From Date shown under Migrate From Date. Every changed value is backed up and can be undone. Run it when nobody is posting: postings made while it runs make the checks fail and the site stays unverified. Continue?'),
        function() {
          bns_branch_run(frm, 'migrate', 1, function(data) { bns_branch_report_dialog(frm, data); });
        }
      );
    }, group);

    const undo_btn = frm.add_custom_button(__('Undo Last Migration'), function() {
      if (cost_center_mode) return frappe.msgprint(blocked_msg);
      bns_branch_run(frm, 'undo', 0, function(data) {
        bns_branch_report_dialog(frm, data, __('Undo (Commit)'), function() {
          frappe.confirm(
            __('Restore the old cost centres of the last migration run and clear Branch Migration Verified On?'),
            function() {
              bns_branch_run(frm, 'undo', 1, function(res) { bns_branch_report_dialog(frm, res); });
            }
          );
        });
      });
    }, group);

    if (cost_center_mode) {
      [commit_btn, undo_btn].forEach(function($btn) {
        $btn.addClass('disabled').attr('title', blocked_msg);
      });
    }
  },

  branch_migrate_from_date: function(frm) {
    bns_branch_show_from_date(frm);
  }
});
}

function bns_branch_show_from_date(frm) {
  frappe.call({
    method: BNS_BRANCH_API + 'get_migration_status',
    args: { from_date: frm.doc.branch_migrate_from_date || null },
    callback: function(r) {
      const s = r.message || {};
      const esc = frappe.utils.escape_html;
      let html;
      if (s.error) {
        html = '<span style="color:var(--red-600)">' + esc(s.error) + '</span>';
      } else {
        html = s.from_date
          ? __('From Date: {0}. {1}.', [frappe.datetime.str_to_user(s.from_date), esc(s.reason)])
          : esc(s.reason || '');
        (s.companies || []).forEach(function(c) {
          html += '<br>' + esc(c.company) + ': ' +
            (c.date ? frappe.datetime.str_to_user(c.date) : '-') + ' (' + esc(c.reason) + ')';
        });
      }
      if (s.running) html += '<br><b>' + __('A branch migration job is running.') + '</b>';
      frm.set_df_property('branch_migrate_from_date', 'description', html);
    }
  });
}

function bns_branch_run(frm, operation, commit, after) {
  if (frm.is_dirty()) {
    frappe.msgprint(__('Save the form first: the migration reads the saved settings.'));
    return;
  }
  frappe.call({
    method: BNS_BRANCH_API + 'start',
    args: { operation: operation, commit: commit },
    freeze: true,
    freeze_message: __('Starting...'),
    callback: function(r) {
      if (r.exc || !r.message) return;
      frm.bns_branch_pending = after;
      frappe.show_progress(__('Branch Migration'), 0, 1, __('Queued'));
      frappe.show_alert({ message: __('Branch migration job started. You can keep working; the report will open here.'), indicator: 'blue' });
    }
  });
}

function bns_branch_report_dialog(frm, data, action_label, action) {
  const ok = data.ok;
  const d = new frappe.ui.Dialog({
    title: ok ? __('Branch Migration Report') : __('Branch Migration Report: needs attention'),
    size: 'extra-large',
    fields: [{ fieldtype: 'HTML', fieldname: 'report' }],
    primary_action_label: action && ok ? action_label : __('Close'),
    primary_action: function() {
      d.hide();
      if (action && ok) action();
    }
  });
  d.fields_dict.report.$wrapper.html(
    '<pre style="max-height:60vh;overflow:auto;white-space:pre-wrap;font-size:12px">' +
    frappe.utils.escape_html(data.report || '') + '</pre>'
  );
  d.show();
}
