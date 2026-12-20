// Single Digital Invoice form: one sale or one sales return, checked and posted to FBR.
frappe.pages["di-invoice"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Digital Invoice"), single_column: true });
	wrapper.di_form = new SZPLDIForm(page, wrapper);
};

frappe.pages["di-invoice"].on_page_show = function (wrapper) {
	const name = frappe.route_options && frappe.route_options.invoice;
	if (name && wrapper.di_form) {
		frappe.route_options = null;
		wrapper.di_form.open(name);
	}
};

const M = "szpl_di.di_entry.";
const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
const money = (v) => (v || v === 0 ? format_number(v, null, 2) : "");

class SZPLDIForm {
	constructor(page, wrapper) {
		this.page = page;
		this.$w = $(wrapper).find(".layout-main-section");
		this.css();
		this.$w.html(`
			<div class="szdi">
				<div class="szdi-top">
					<label class="szdi-ret"><input type="checkbox" class="szdi-isret"> ${__("Sales return (against a posted invoice)")}</label>
					<span class="szdi-status"></span>
				</div>
				<div class="szdi-grid">
					<div class="f-customer"></div><div class="f-reg"></div><div class="f-ref"></div><div class="f-date"></div>
					<div class="f-dest"></div><div class="f-against" style="display:none"></div><div class="f-remarks"></div>
				</div>
				<table class="szdi-lines"><thead></thead><tbody></tbody></table>
				<div class="szdi-add"><a>+ ${__("Add item")}</a></div>
				<div class="szdi-foot"><div class="szdi-msg"></div><table class="szdi-tot"></table></div>
			</div>`);
		this.make_controls();
		this.make_buttons();
		this.$w.find(".szdi-isret").on("change", (e) => this.set_return(e.target.checked));
		this.$w.find(".szdi-add a").on("click", () => this.add_line());
		this.reset();
	}

	css() {
		if (document.getElementById("szdi-css")) return;
		$(`<style id="szdi-css">
			.szdi{background:var(--card-bg);border:1px solid var(--border-color);border-radius:10px;padding:16px 18px}
			.szdi-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
			.szdi-ret{font-weight:500;cursor:pointer}.szdi-ret input{margin-right:6px}
			.szdi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:4px 14px}
			.szdi-grid .frappe-control{margin-bottom:6px}
			.szdi-lines{width:100%;table-layout:fixed;border-collapse:collapse;margin-top:8px;font-size:12.5px}
			.szdi-lines th{font-weight:400;color:var(--text-muted);text-align:left;padding:6px 4px;border-bottom:1px solid var(--border-color)}
			.szdi-lines td{padding:3px 4px;border-bottom:1px solid var(--border-color);vertical-align:middle}
			.szdi-lines td.n,.szdi-lines th.n{text-align:right}
			.szdi-lines td.auto{color:var(--text-muted)}
			.szdi-lines input.form-control{height:28px;padding:2px 6px;font-size:12.5px}
			.szdi-lines .frappe-control{margin:0}.szdi-lines .control-label{display:none}
			.szdi-lines .x{cursor:pointer;color:var(--text-muted);text-align:center}
			.szdi-add{margin:8px 4px}.szdi-add a{cursor:pointer}
			.szdi-foot{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;margin-top:10px}
			.szdi-msg{flex:1;font-size:12.5px}
			.szdi-tot td{padding:2px 10px;font-size:13px}.szdi-tot td:last-child{text-align:right}
			.szdi-tot tr.g td{font-weight:600;border-top:1px solid var(--border-color)}
		</style>`).appendTo("head");
	}

	ctl(sel, df) {
		const c = frappe.ui.form.make_control({ parent: this.$w.find(sel), df, render_input: true });
		c.refresh();
		return c;
	}

	make_controls() {
		this.c = {
			customer: this.ctl(".f-customer", { fieldtype: "Link", options: "Customer", label: __("Buyer (name or NTN/CNIC)"),
				change: () => this.on_customer() }),
			reg: this.ctl(".f-reg", { fieldtype: "Data", label: __("Registration"), read_only: 1 }),
			ref: this.ctl(".f-ref", { fieldtype: "Data", label: __("Invoice ref"), change: () => this.recalc() }),
			date: this.ctl(".f-date", { fieldtype: "Date", label: __("Date"), change: () => this.recalc() }),
			dest: this.ctl(".f-dest", { fieldtype: "Link", options: "Province", label: __("Destination province"),
				description: __("Blank = buyer's province"), change: () => this.recalc() }),
			against: this.ctl(".f-against", { fieldtype: "Link", options: "Sales Invoice", label: __("Original invoice"),
				get_query: () => ({ filters: { docstatus: 1, is_return: 0, is_pos: 0, di_integration_id: ["is", "set"] } }),
				change: () => this.on_against() }),
			remarks: this.ctl(".f-remarks", { fieldtype: "Data", label: __("Remarks") }),
		};
	}

	make_buttons() {
		this.page.set_secondary_action(__("Check with FBR"), () => this.act("check"));
		this.page.add_inner_button(__("Save draft"), () => this.act("save_draft"));
		this.page.add_inner_button(__("New"), () => this.reset());
		this.page.add_inner_button(__("Upload Excel"), () => this.upload(), __("Excel"));
		this.page.add_inner_button(__("Download template"),
			() => window.open("/api/method/szpl_di.invoice_upload.download_template"), __("Excel"));
	}

	async reset() {
		const d = (await frappe.xcall(M + "get_defaults")) || {};
		this.can_post = d.can_post;
		this.name = null;
		this.done = false;
		this.page.clear_primary_action();
		if (d.can_post) this.page.set_primary_action(__("Post to FBR"), () => this.confirm_post());
		this.$w.find(".szdi-isret").prop("checked", false);
		this.is_return = false;
		this._against = null;
		this.$w.find(".f-against").hide();
		this.$w.find(".f-customer").show();
		for (const k of ["customer", "reg", "dest", "against", "remarks"]) this.c[k].set_value("");
		this.c.ref.set_value(d.next_ref || "");
		this.c.date.set_value(d.date || frappe.datetime.get_today());
		this.lines = [];
		this.head();
		this.$w.find("tbody").empty();
		this.add_line();
		this.show_totals(null);
		this.status(__("New"), "orange");
		this.msg("");
	}

	set_return(on) {
		this.is_return = on;
		this._against = null;
		this.$w.find(".f-against").toggle(on);
		this.$w.find(".f-customer").toggle(!on);
		this.$w.find(".szdi-add").toggle(!on);
		this.lines = [];
		this.$w.find("tbody").empty();
		this.head();
		if (on) {
			this.c.ref.set_value("");
			this.c.against.set_value("");
		} else {
			this.add_line();
			frappe.xcall(M + "get_defaults").then((d) => this.c.ref.set_value(d.next_ref));
		}
		this.show_totals(null);
	}

	head() {
		const cols = this.is_return
			? [["Item", "24%"], ["HS code", "9%"], ["Sold", "6%", 1], ["Return qty", "8%", 1], ["Price", "", 1], ["Value excl. ST", "", 1],
				["Rate", "6%"], ["Sales tax", "", 1], ["Further tax", "", 1], ["Total", "", 1]]
			: [["Item", "24%"], ["HS code", "9%"], ["Qty", "6%", 1], ["Price", "", 1], ["Discount", "", 1], ["Value excl. ST", "", 1],
				["Rate", "6%"], ["Sales tax", "", 1], ["Further tax", "", 1], ["Total", "", 1], ["", "3%"]];
		this.$w.find("thead").html("<tr>" + cols.map(([l, w, n]) =>
			`<th class="${n ? "n" : ""}" style="${w ? "width:" + w : ""}">${__(l)}</th>`).join("") + "</tr>");
	}

	add_line(data) {
		const ln = Object.assign({ item_code: "", qty: 1, price: 0, discount: 0, price_locked: true, hs_code: "" }, data || {});
		const $tr = $(`<tr>
			<td class="it"></td><td class="auto hs"></td>
			<td class="n"><input class="form-control qty" type="number" min="0" step="any"></td>
			<td class="n"><input class="form-control price" type="number" min="0" step="any"></td>
			<td class="n"><input class="form-control disc" type="number" min="0" step="any"></td>
			<td class="n auto v"></td><td class="auto r"></td><td class="n auto st"></td><td class="n auto ft"></td><td class="n t"></td>
			<td class="x" title="${__("Remove")}">&times;</td></tr>`).appendTo(this.$w.find("tbody"));
		ln.$tr = $tr;
		ln.item = frappe.ui.form.make_control({
			parent: $tr.find(".it"),
			df: { fieldtype: "Link", options: "Item", placeholder: __("Search item"),
				get_query: () => ({ filters: { disabled: 0, is_sales_item: 1 } }),
				change: () => this.on_item(ln) },
			render_input: true,
		});
		ln.item.refresh();
		$tr.find(".qty").val(ln.qty).on("input", (e) => { ln.qty = flt(e.target.value); this.recalc(); });
		$tr.find(".price").on("input", (e) => { ln.price = flt(e.target.value); this.recalc(); });
		$tr.find(".disc").val(ln.discount || "").on("input", (e) => { ln.discount = flt(e.target.value); this.recalc(); });
		$tr.find(".x").on("click", () => { $tr.remove(); this.lines = this.lines.filter((l) => l !== ln); this.recalc(); });
		this.lines.push(ln);
		if (ln.item_code) {
			ln.loaded = true;
			ln.item.set_value(ln.item_code);
		}
		this.paint(ln);
		return ln;
	}

	paint(ln) {
		ln.$tr.find(".hs").text(ln.hs_code || "");
		ln.$tr.find(".price").val(ln.price || "").prop("readonly", !!ln.price_locked)
			.attr("title", ln.price_locked ? __("Third Schedule: printed retail price (from the price list)") : "");
	}

	async on_item(ln) {
		const code = ln.item.get_value();
		if (code === ln.item_code && ln.loaded) return;
		ln.item_code = code;
		if (!code) return this.recalc();
		const it = await frappe.xcall(M + "get_item", { item_code: code });
		ln.loaded = true;
		ln.hs_code = it.hs_code;
		ln.price_locked = it.price_locked;
		if (it.price_locked || !ln.price) ln.price = it.price;
		this.paint(ln);
		if (this.lines[this.lines.length - 1] === ln) this.add_line();
		this.recalc();
	}

	async on_customer() {
		const c = this.c.customer.get_value();
		if (!c) return this.c.reg.set_value("");
		const b = await frappe.xcall(M + "get_buyer", { customer: c });
		this.c.reg.set_value([b.registration_type || __("Registration missing"), b.ntn_cnic].filter(Boolean).join(" · "));
		this.recalc();
	}

	async on_against() {
		if (!this.is_return) return;
		const inv = this.c.against.get_value();
		if (inv === this._against) return;
		this._against = inv;
		this.lines = [];
		this.$w.find("tbody").empty();
		if (!inv) return this.show_totals(null);
		const r = await frappe.xcall(M + "get_return_lines", { invoice: inv });
		this.c.customer.set_value(r.customer);
		if (!this.c.ref.get_value()) this.c.ref.set_value("R-" + (r.ref || inv));
		for (const l of r.lines) {
			const $tr = $(`<tr><td>${esc(l.item_name)}</td><td class="auto">${esc(l.hs_code)}</td><td class="n auto">${l.left}</td>
				<td class="n"><input class="form-control qty" type="number" min="0" max="${l.left}" step="any" value="0"></td>
				<td class="n auto">${money(l.price)}</td><td class="n auto v"></td><td class="auto r"></td>
				<td class="n auto st"></td><td class="n auto ft"></td><td class="n t"></td></tr>`).appendTo(this.$w.find("tbody"));
			const ln = { row: l.row, item_code: l.item_code, qty: 0, left: l.left, $tr };
			$tr.find(".qty").on("input", (e) => { ln.qty = Math.min(flt(e.target.value), l.left); this.recalc(); });
			this.lines.push(ln);
		}
		this.msg(__("Original FBR No. {0}. Enter the quantity returned on each line.", [esc(r.fbr_no)]));
	}

	data() {
		const used = this.lines.filter((l) => l.item_code && flt(l.qty) > 0);
		return {
			used,
			payload: {
				name: this.name, ref: (this.c.ref.get_value() || "").trim(), date: this.c.date.get_value(),
				customer: this.c.customer.get_value(), destination: this.c.dest.get_value(), remarks: this.c.remarks.get_value(),
				is_return: this.is_return ? 1 : 0, return_against: this.c.against.get_value(),
				lines: used.map((l) => ({ item_code: l.item_code, qty: l.qty, price: l.price, discount: l.discount, row: l.row })),
			},
		};
	}

	recalc() {
		if (this.done) return;
		clearTimeout(this._t);
		this._t = setTimeout(() => this._recalc(), 600);
	}

	async _recalc() {
		const { used, payload } = this.data();
		if (!used.length || !payload.ref || (!payload.customer && !payload.is_return)) return this.show_totals(null, used);
		try {
			const r = await frappe.call({ method: M + "preview", args: { data: payload }, quiet: true });
			this.fill(r.message, used);
			this.msg("");
		} catch (e) {
			this.show_totals(null, used);
			this.msg(this.server_error(), "red");
		}
	}

	server_error() {
		try {
			const m = JSON.parse(frappe.last_response._server_messages || "[]").map((x) => JSON.parse(x).message);
			return m.join("<br>") || __("Could not calculate");
		} catch (e) {
			return __("Could not calculate");
		}
	}

	fill(r, used) {
		(r.lines || []).forEach((p, i) => {
			const ln = used[i];
			if (!ln) return;
			ln.$tr.find(".v").text(money(Math.abs(p.value) * (this.is_return ? -1 : 1)));
			ln.$tr.find(".r").text(p.rate || "");
			ln.$tr.find(".st").text(money(p.sales_tax));
			ln.$tr.find(".ft").text(p.further_tax ? money(p.further_tax) : "");
			ln.$tr.find(".t").text(money(p.total));
			if (!this.is_return && p.hs_code) ln.$tr.find(".hs").text(p.hs_code);
		});
		this.show_totals(r);
	}

	show_totals(r, used) {
		if (!r) {
			(used || this.lines).forEach((l) => l.$tr && l.$tr.find(".v,.r,.st,.ft,.t").text(""));
			this.$w.find(".szdi-tot").html("");
			return;
		}
		const rows = [[__("Value excl. sales tax"), r.net_total]].concat(r.taxes.map((t) => [t.description, t.amount]));
		this.$w.find(".szdi-tot").html(
			rows.map(([l, v]) => `<tr><td>${esc(l)}</td><td>${money(v)}</td></tr>`).join("") +
			`<tr class="g"><td>${__("Grand total")}</td><td>${money(r.rounded_total)}</td></tr>`);
	}

	status(text, color) {
		this.$w.find(".szdi-status").html(`<span class="indicator-pill ${color}">${esc(text)}</span>`);
	}

	msg(html, color) {
		this.$w.find(".szdi-msg").html(html ? `<div class="text-${color === "red" ? "danger" : color === "green" ? "success" : "muted"}">${html}</div>` : "");
	}

	confirm_post() {
		const { payload } = this.data();
		frappe.confirm(
			__("Report {0} {1} to FBR now? This cannot be undone - a mistake can only be corrected with a sales return.",
				[payload.is_return ? __("sales return") : __("invoice"), esc(payload.ref)]),
			() => this.act("post"));
	}

	async act(method) {
		if (this.done) return frappe.msgprint(__("This invoice is already posted. Click New for the next one."));
		const { used, payload } = this.data();
		if (!used.length) return frappe.msgprint(__("Add at least one item with a quantity"));
		const r = await frappe.call({
			method: M + method, args: { data: payload }, freeze: true,
			freeze_message: method === "post" ? __("Checking with FBR and posting...") : method === "check" ? __("Checking with FBR...") : __("Saving..."),
		});
		const m = r.message || {};
		if (m.name) this.name = m.name;
		if (m.lines) this.fill(m, used);
		const link = m.name ? ` <a href="/app/sales-invoice/${encodeURIComponent(m.name)}">${esc(m.name)}</a>` : "";
		if (method === "save_draft") {
			this.status(__("Draft"), "orange");
			this.msg(__("Draft saved") + link, "green");
		} else if (m.posted && m.ok) {
			this.done = true;
			this.status(__("Posted"), "green");
			this.msg(`${esc(m.message)}${link} · <a href="/printview?doctype=Sales%20Invoice&name=${encodeURIComponent(m.name)}" target="_blank">${__("Print")}</a> · ${__("Click New for the next invoice")}`, "green");
		} else if (m.ok) {
			this.status(__("Valid"), "green");
			this.msg(esc(m.message) + link, "green");
		} else {
			this.status(__("Rejected"), "red");
			this.msg(esc(m.message) + link, "red");
		}
	}

	async open(name) {
		const r = await frappe.xcall(M + "load", { name });
		this.name = r.name;
		this.$w.find(".szdi-isret").prop("checked", !!r.is_return);
		this.set_return(!!r.is_return);
		this.c.customer.set_value(r.customer);
		this.c.ref.set_value(r.ref);
		this.c.date.set_value(r.date);
		this.c.dest.set_value(r.destination);
		this.c.remarks.set_value(r.remarks);
		if (r.is_return) {
			this.c.against.set_value(r.return_against);
		} else {
			this.lines = [];
			this.$w.find("tbody").empty();
			for (const l of r.lines) {
				const ln = this.add_line({ item_code: l.item_code, qty: l.qty, price: l.price, discount: l.discount });
				frappe.xcall(M + "get_item", { item_code: l.item_code }).then((it) => {
					ln.hs_code = it.hs_code; ln.price_locked = it.price_locked; this.paint(ln);
				});
			}
			this.add_line();
		}
		this.done = r.docstatus === 1;
		this.status(r.docstatus === 1 ? __("Posted") : __("Draft"), r.docstatus === 1 ? "green" : "orange");
		this.fill(r, this.lines.filter((l) => l.item_code));
	}

	upload() {
		new frappe.ui.FileUploader({
			allow_multiple: false,
			restrictions: { allowed_file_types: [".xlsx"] },
			make_attachments_public: false,
			dialog_title: __("Upload DI invoice sheet (.xlsx)"),
			on_success: (file) => {
				frappe.call({
					method: "szpl_di.invoice_upload.import_invoices",
					args: { file_url: file.file_url, validate_fbr: 1 },
					freeze: true,
					freeze_message: __("Creating draft invoices and checking with FBR..."),
					callback: (r) => r.message && this.upload_result(r.message),
				});
			},
		});
	}

	upload_result(data) {
		const color = { Ready: "green", Draft: "orange", Skipped: "gray" };
		const rows = (data.results || []).map((x) => `<tr><td>${esc(x.ref)}</td>
			<td>${x.invoice ? `<a href="/app/di-invoice" data-inv="${esc(x.invoice)}" class="szdi-open">${esc(x.invoice)}</a>` : ""}</td>
			<td>${esc(x.customer)}</td><td style="text-align:right">${x.grand_total ? money(x.grand_total) : ""}</td>
			<td><span class="indicator-pill ${color[x.status] || "red"}">${esc(x.status)}</span></td><td>${esc(x.message)}</td></tr>`).join("");
		const errs = (data.row_errors || []).map((e) => `<li>${esc(e)}</li>`).join("");
		const d = new frappe.ui.Dialog({ title: __("DI Excel upload - result"), size: "extra-large" });
		d.$body.html(`${data.note ? `<p class="text-warning">${esc(data.note)}</p>` : ""}${errs ? `<ul class="text-danger">${errs}</ul>` : ""}
			<table class="table table-bordered table-sm" style="font-size:12px"><thead><tr><th>${__("Invoice Ref")}</th><th>${__("Draft")}</th>
			<th>${__("Customer")}</th><th>${__("Grand Total")}</th><th>${__("Status")}</th><th>${__("Message")}</th></tr></thead><tbody>${rows}</tbody></table>
			<p class="text-muted small">${__("Ready = FBR accepted the check. Click a draft to open it here and Post to FBR. Rejected = nothing was saved; fix the sheet and upload again.")}</p>`);
		d.$body.on("click", ".szdi-open", (e) => { e.preventDefault(); d.hide(); this.open($(e.currentTarget).data("inv")); });
		d.show();
	}
}
