// SZPL: "Upload DI Invoices (Excel)" button on the Sales Invoice list.
(function () {
	const s = (frappe.listview_settings["Sales Invoice"] = frappe.listview_settings["Sales Invoice"] || {});
	const prev_onload = s.onload;
	s.onload = function (listview) {
		if (prev_onload) prev_onload(listview);
		if (!frappe.model.can_create("Sales Invoice")) return;
		listview.page.add_inner_button(__("New Digital Invoice (single)"), () => frappe.set_route("di-invoice"), __("DI Excel"));
		listview.page.add_inner_button(__("Upload DI Invoices (Excel)"), () => szpl_upload_di(listview), __("DI Excel"));
		listview.page.add_inner_button(
			__("Download DI Upload Template"),
			() => window.open("/api/method/szpl_di.invoice_upload.download_template"),
			__("DI Excel")
		);
	};

	function szpl_upload_di(listview) {
		new frappe.ui.FileUploader({
			allow_multiple: false,
			restrictions: { allowed_file_types: [".xlsx"] },
			make_attachments_public: false,
			dialog_title: __("Upload DI invoice sheet (.xlsx)"),
			on_success(file) {
				frappe.call({
					method: "szpl_di.invoice_upload.import_invoices",
					args: { file_url: file.file_url, validate_fbr: 1 },
					freeze: true,
					freeze_message: __("Creating draft invoices and checking with FBR..."),
					callback(r) {
						if (r.message) show_results(r.message, listview);
					},
				});
			},
		});
	}

	function show_results(data, listview) {
		const esc = frappe.utils.escape_html;
		const rows = (data.results || [])
			.map((x) => {
				const color = x.status === "Ready" ? "green" : x.status === "Draft" ? "orange" : x.status === "Skipped" ? "gray" : "red";
				const link = x.invoice ? `<a href="/app/sales-invoice/${encodeURIComponent(x.invoice)}">${esc(x.invoice)}</a>` : "";
				return `<tr><td>${esc(x.ref)}</td><td>${link}</td><td>${esc(x.customer || "")}</td>
					<td style="text-align:right">${x.grand_total ? format_currency(x.grand_total) : ""}</td>
					<td><span class="indicator-pill ${color}">${esc(x.status)}</span></td><td>${esc(x.message || "")}</td></tr>`;
			})
			.join("");
		const errs = (data.row_errors || []).map((e) => `<li>${esc(e)}</li>`).join("");
		const made = (data.created || []).map((e) => `<li>${esc(e)}</li>`).join("");
		const html = `
			${data.note ? `<p class="text-warning">${esc(data.note)}</p>` : ""}
			${made ? `<ul class="text-success">${made}</ul>` : ""}
			${errs ? `<ul class="text-danger">${errs}</ul>` : ""}
			<table class="table table-bordered table-sm" style="font-size:12px">
			<thead><tr><th>Invoice Ref</th><th>Draft</th><th>Customer</th><th>Grand Total</th><th>Status</th><th>Message</th></tr></thead>
			<tbody>${rows}</tbody></table>
			<p class="text-muted small">${__("Ready = FBR accepted the check; open it and Submit to report it. Rejected = nothing was saved; fix the row in the sheet and upload again. Nothing is reported to FBR until you Submit.")}</p>`;
		const d = new frappe.ui.Dialog({ title: __("DI Excel upload - result"), size: "extra-large" });
		d.$body.html(html);
		d.show();
		listview.refresh();
	}
})();
