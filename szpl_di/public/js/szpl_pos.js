// SZPL: simpler Point of Sale screen (loaded on the point-of-sale page via hooks.page_js).
// Item list: Name | Price | Qty Available (UOM column hidden).
// Cart lines: No. | Item | Qty | Rate | Amount | Discount | Tax % | Sales Tax | Total | x; subtotal row below.
// Sales return: toolbar button "Sales Return" -> Recent Orders -> receipt -> Return (red banner, negative qty).
//   Rate      = price-list rate (excl. sales tax)
//   Discount  = price-list rate x qty - net amount (item + bill discount)
//   Sales Tax = Third Schedule: rate x price-list value (before discount); others: rate x net amount
//   Total     = net amount + sales tax (further tax / POS fee are shown in the totals)
(function () {
	const STYLE_ID = "szpl-pos-style";
	const CSS = `
	.point-of-sale-app .hide-item-image > .list-column > .column-uom,
	.point-of-sale-app .hide-item-image > .item-wrapper .item-detail > .item-uom { display: none !important; }
	.point-of-sale-app .hide-item-image > .list-column > .column-name,
	.point-of-sale-app .hide-item-image > .item-wrapper .item-detail > .item-name { width: 65% !important; }
	.point-of-sale-app .hide-item-image > .list-column > .column-price,
	.point-of-sale-app .hide-item-image > .item-wrapper .item-detail > .item-price { width: 17% !important; }
	.point-of-sale-app .hide-item-image > .list-column > .column-qty-available,
	.point-of-sale-app .hide-item-image > .item-wrapper .item-detail > .item-qty-available { width: 18% !important; }

	.point-of-sale-app .szpl-cart-grid { display: grid !important; width: 100%;
		grid-template-columns: 26px minmax(0, 2fr) 0.85fr 0.9fr 1fr 1fr 0.55fr 0.9fr 1fr 24px; gap: 6px; align-items: center; }
	.point-of-sale-app .cart-header.szpl-cart-grid { font-size: var(--text-sm); font-weight: 600; color: var(--text-muted); }
	.point-of-sale-app .cart-item-wrapper.szpl-cart-grid { font-size: var(--text-sm); }
	.point-of-sale-app .szpl-cart-grid > .szpl-num { text-align: right; white-space: nowrap; }
	.point-of-sale-app .szpl-cart-grid .szpl-item-name { font-weight: 700; white-space: normal; line-height: 1.2; }
	.point-of-sale-app .szpl-cart-grid .szpl-total { font-weight: 700; }
	.point-of-sale-app .szpl-qty { display: flex; align-items: center; justify-content: flex-end; gap: 4px; }
	.point-of-sale-app .szpl-qty-btn { width: 24px; height: 24px; line-height: 20px; padding: 0; border-radius: 6px;
		border: 1px solid var(--border-color); background: var(--control-bg); font-weight: 700; cursor: pointer; }
	.point-of-sale-app .szpl-qty-btn:hover { background: var(--gray-200); }
	.point-of-sale-app .szpl-del { width: 22px; height: 22px; padding: 0; border: none; background: none; color: var(--red-500, #e03636);
		font-size: 18px; line-height: 18px; cursor: pointer; border-radius: 6px; }
	.point-of-sale-app .szpl-del:hover { background: var(--red-50, #fff0f0); }
	/* compact cart: more rows, totals shown as a subtotal row under the lines */
	.point-of-sale-app .customer-cart-container .cart-label,
	.point-of-sale-app .customer-cart-container .add-discount-wrapper,
	.point-of-sale-app .customer-cart-container .item-qty-total-container,
	.point-of-sale-app .customer-cart-container .net-total-container,
	.point-of-sale-app .customer-cart-container .taxes-container,
	.point-of-sale-app .customer-cart-container .grand-total-container { display: none !important; }
	.point-of-sale-app .customer-cart-container .customer-section { padding-top: 6px !important; padding-bottom: 6px !important; min-height: 0 !important; }
	.point-of-sale-app .customer-cart-container .customer-section .customer-image { width: 32px !important; height: 32px !important; }
	.point-of-sale-app .customer-cart-container .cart-container { padding-top: 8px !important; }
	.point-of-sale-app .customer-cart-container .cart-header { margin-bottom: 4px !important; }
	.point-of-sale-app .customer-cart-container .cart-items-section { flex: 1 1 auto !important; max-height: none !important; }
	.point-of-sale-app .customer-cart-container .cart-item-wrapper { padding-top: 4px !important; padding-bottom: 4px !important; }
	.point-of-sale-app .szpl-subtotal { font-size: var(--text-sm); font-weight: 700; border-top: 2px solid var(--border-color);
		padding: 8px 0 4px; margin-top: 4px; }
	.point-of-sale-app .szpl-fbr-banner { font-weight: 700; border-radius: 6px; padding: 8px 12px; margin-bottom: 8px; }
	.point-of-sale-app .szpl-fbr-banner.ok { background: var(--green-50, #ebf9f0); color: var(--green-700, #1b7f3b); }
	.point-of-sale-app .szpl-fbr-banner.bad { background: var(--orange-50, #fff4e5); color: var(--orange-700, #b25e00); }
	.point-of-sale-app .szpl-actions { display: flex; gap: 8px; margin: 6px 0 8px; }
	.point-of-sale-app .szpl-actions .btn { flex: 1; font-weight: 600; }
	.point-of-sale-app .szpl-actions .szpl-wa { color: #128C7E; border-color: #25D366; }
	.point-of-sale-app .szpl-sr { color: var(--text-muted); font-size: var(--text-sm); }
	.point-of-sale-app .szpl-return-banner { background: var(--red-50, #fff0f0); color: var(--red-600, #c92a2a); font-weight: 700;
		font-size: var(--text-sm); border-radius: 6px; padding: 6px 10px; margin-bottom: 6px; }
	.point-of-sale-app .szpl-disc-box { display: flex; justify-content: flex-end; gap: 3px; }
	.point-of-sale-app .szpl-disc-mode { height: 26px; padding: 0 2px; border: 1px solid var(--border-color); border-radius: 6px;
		background: var(--control-bg); font-size: var(--text-sm); cursor: pointer; }
	.point-of-sale-app .szpl-disc { width: 100%; max-width: 90px; height: 26px; text-align: right; padding: 0 6px;
		border: 1px solid var(--border-color); border-radius: 6px; background: var(--control-bg); font-size: var(--text-sm); }
	`;

	function add_style() {
		if (!document.getElementById(STYLE_ID)) {
			const s = document.createElement("style");
			s.id = STYLE_ID;
			s.textContent = CSS;
			document.head.appendChild(s);
		}
	}

	function header_html() {
		return `<div>${__("No.")}</div>
			<div class="name-header">${__("Item")}</div>
			<div class="szpl-num">${__("Qty")}</div>
			<div class="szpl-num">${__("Rate")}</div>
			<div class="szpl-num">${__("Amount")}</div>
			<div class="szpl-num">${__("Discount")}</div>
			<div class="szpl-num">${__("Tax %")}</div>
			<div class="szpl-num">${__("Sales Tax")}</div>
			<div class="szpl-num">${__("Total")}</div>
			<div></div>`;
	}

	const THIRD = "3rd Schedule Goods";
	const THIRD_ADJ_DESC = "Sales Tax on discount - 3rd Schedule retail price (STA s.3(2)(a))";
	const sale_type_cache = {};
	const item_tax_cache = {};

	// The POS screen leaves the item tax template blank when the item's template has no tax
	// category (ERPNext then charges 0% on the line until the server fixes it on save). Set the
	// item's own template here so the till shows the tax that will be charged.
	async function ensure_item_tax(frm) {
		let changed = false;
		for (const row of frm.doc.items || []) {
			if (!row.item_code || row.item_tax_template) continue;
			if (item_tax_cache[row.item_code] === undefined) {
				item_tax_cache[row.item_code] = "";
				const r = await frappe
					.xcall("frappe.client.get_value", {
						doctype: "Item Tax", fieldname: "item_tax_template",
						filters: { parent: row.item_code, parenttype: "Item" }, parent: "Item",
					})
					.catch(() => null);
				item_tax_cache[row.item_code] = (r && r.item_tax_template) || "";
			}
			if (item_tax_cache[row.item_code]) {
				await frappe.model.set_value(row.doctype, row.name, "item_tax_template", item_tax_cache[row.item_code]);
				changed = true;
			}
		}
		if (changed) await new Promise((res) => setTimeout(res, 400)); // item_tax_rate is fetched by the template trigger
		return changed;
	}

	function sale_type_of(item) {
		return item.di_sale_type || sale_type_cache[item.item_code];
	}

	// Third Schedule: sales tax is on the retail (price-list) value before discount. The till only
	// shows it (lines + subtotal row); the extra tax row is added on the server when the sale is
	// saved (szpl_di.fbr_lines), so the payment screen and the FBR invoice carry the right total.
	// (Adding that row in the browser made ERPNext's item-wise tax check fail - 0.1.15.)
	function line_tax(doc, it) {
		const rate = sales_tax_rate(doc, it);
		const list_value = flt(it.price_list_rate || it.rate) * flt(it.qty);
		const base = sale_type_of(it) === THIRD ? list_value : flt(it.net_amount || it.amount);
		return flt((base * rate) / 100, 2);
	}

	function third_schedule_adjust(frm) {
		// remove a browser-added adjustment row left by 0.1.15
		const row = (frm.doc.taxes || []).find((t) => (t.description || "") === THIRD_ADJ_DESC && !t.__saved_by_server);
		if (row && frm.doc.__islocal) {
			frappe.model.clear_doc(row.doctype, row.name);
			frm.cscript.calculate_taxes_and_totals();
			return true;
		}
		return false;
	}

	let pos_fee = null; // Re 1 FBR POS service fee (S.R.O. 1279(I)/2021), added on the server when FBR integration is on
	function load_pos_fee(frm) {
		if (pos_fee !== null || !frm.doc.pos_profile) return;
		pos_fee = 0;
		frappe.db.get_value("POS Profile", frm.doc.pos_profile, "enable_fbr_integration").then((r) => {
			pos_fee = r && r.message && cint(r.message.enable_fbr_integration) ? 1 : 0;
		});
	}

	function sales_tax_rate(doc, item) {
		const st = (doc.taxes || []).find((t) => (t.di_tax_type || "") === "Sales Tax");
		if (!st) return 0;
		let rate = flt(st.rate);
		try {
			const map = JSON.parse(item.item_tax_rate || "{}");
			if (st.account_head in map) rate = flt(map[st.account_head]);
		} catch (e) {
			// keep the row rate
		}
		return rate;
	}

	function patch() {
		const Cart = window.erpnext && erpnext.PointOfSale && erpnext.PointOfSale.ItemCart;
		if (!Cart || Cart.prototype.__szpl_patched) return !!Cart;
		add_style();

		Cart.prototype.__szpl_header = function () {
			if (this.$cart_header && !this.$cart_header.hasClass("szpl-cart-grid")) {
				this.$cart_header.addClass("szpl-cart-grid").html(header_html());
			}
		};

		const orig_make_items = Cart.prototype.make_cart_items_section;
		Cart.prototype.make_cart_items_section = function () {
			orig_make_items.apply(this, arguments);
			this.__szpl_header();
			setTimeout(() => this.__szpl_action_bar(), 0);
		};

		Cart.prototype.render_cart_item = function (item_data, $item_to_update) {
			this.__szpl_header();
			const doc = this.events.get_frm().doc;
			const currency = doc.currency;
			if (!$item_to_update || !$item_to_update.length) {
				this.$cart_items_wrapper.append(
					`<div class="cart-item-wrapper" data-row-name="${frappe.utils.escape_html(item_data.name)}"></div>
					<div class="seperator"></div>`
				);
				$item_to_update = this.get_cart_item(item_data);
			}
			const qty = flt(item_data.qty);
			const list_rate = flt(item_data.price_list_rate || item_data.rate);
			const list_value = list_rate * qty;
			const net = flt(item_data.net_amount || item_data.amount);
			const discount = Math.max(Math.abs(list_value) - Math.abs(net), 0);
			const item_disc = Math.max((list_rate - flt(item_data.rate)) * Math.abs(qty), 0); // line discount (excl. bill discount)
			this.__szpl_mode = this.__szpl_mode || {};
			const mode = "Rs"; // cart shows the line discount in rupees only (no Rs / % selector)
			const pct = list_rate ? flt((100 * (list_rate - flt(item_data.rate))) / list_rate, 2) : 0;
			const disc_shown = mode === "%" ? (pct ? pct : "") : (item_disc ? Math.round(item_disc) : "");
			const rate = sales_tax_rate(doc, item_data);
			if (item_data.item_code && sale_type_of(item_data) === undefined) {
				sale_type_cache[item_data.item_code] = "";
				frappe.db.get_value("Item", item_data.item_code, "sale_type").then((r) => {
					sale_type_cache[item_data.item_code] = (r && r.message && r.message.sale_type) || "";
					this.__szpl_refresh();
				});
			}
			const tax = line_tax(doc, item_data);
			const fmt = (v) => format_currency(v, currency, 0);

			const me = this;
			$item_to_update.addClass("szpl-cart-grid").html(
				`<div class="szpl-sr">${(doc.items || []).filter((i) => i.item_code).findIndex((i) => i.name === item_data.name) + 1 || ""}</div>
				<div class="szpl-item-name">${frappe.utils.escape_html(item_data.item_name)}</div>
				<div class="szpl-num szpl-qty">
					<button type="button" class="szpl-qty-btn" data-d="-1" title="${__("Less")}">&minus;</button>
					<span>${qty}</span>
					<button type="button" class="szpl-qty-btn" data-d="1" title="${__("More")}">+</button>
				</div>
				<div class="szpl-num">${fmt(list_rate)}</div>
				<div class="szpl-num">${fmt(list_value)}</div>
				<div class="szpl-num szpl-disc-box" title="${discount > item_disc + 0.5 ? __("Incl. bill discount") + ": " + fmt(discount) : ""}">
					<input type="number" class="szpl-disc" min="0" step="${mode === "%" ? "0.01" : "1"}" inputmode="decimal"
						value="${disc_shown}" placeholder="0">
				</div>
				<div class="szpl-num">${rate ? flt(rate, 2) + "%" : ""}</div>
				<div class="szpl-num" title="${rate}%">${fmt(tax)}</div>
				<div class="szpl-num szpl-total">${fmt(net + tax)}</div>
				<div class="szpl-num"><button type="button" class="szpl-del" title="${__("Remove this item")}">&times;</button></div>`
			);
			$item_to_update.find(".szpl-del").on("click mousedown", (e) => e.stopPropagation());
			$item_to_update.find(".szpl-del").on("click", () => me.__szpl_remove(item_data));
			clearTimeout(this.__szpl_t);
			this.__szpl_t = setTimeout(() => this.__szpl_refresh(true), 300);
			// own controls: stop the click from opening ERPNext's item panel
			$item_to_update.find(".szpl-qty-btn, .szpl-disc, .szpl-disc-mode").on("click mousedown", (e) => e.stopPropagation());
			$item_to_update.find(".szpl-qty-btn").on("click", function () {
				const cur = flt(item_data.qty), sign = cur < 0 ? -1 : 1; // sales return lines are negative
				const q = sign * Math.max(Math.abs(cur) + cint($(this).attr("data-d")), 1);
				me.__szpl_set(item_data, "qty", q);
			});
			$item_to_update.find(".szpl-disc").on("change", function () {
				const v = Math.max(flt($(this).val()), 0);
				if (mode === "%") {
					if (v >= 100) {
						frappe.show_alert({ message: __("Discount must be less than 100%"), indicator: "red" });
						$(this).val(disc_shown);
						return;
					}
					me.__szpl_set(item_data, "discount_percentage", v);
					return;
				}
				const per_unit = qty ? flt(v / Math.abs(qty), 2) : 0;
				if (per_unit >= list_rate) {
					frappe.show_alert({ message: __("Discount cannot be more than the price"), indicator: "red" });
					$(this).val(disc_shown);
					return;
				}
				me.__szpl_set(item_data, "discount_amount", per_unit);
			}).on("keydown", function (e) {
				e.stopPropagation();
				if (e.key === "Enter") $(this).trigger("change").blur();
			});
		};

		Cart.prototype.__szpl_action_bar = function () {
			if (!this.$component || this.$component.find(".szpl-actions").length) return;
			const $co = this.$component.find(".checkout-btn").first();
			if (!$co.length) return;
			$co.before(`<div class="szpl-actions">
				<button type="button" class="btn btn-default btn-sm" data-a="ret">${__("Sales Return")}</button>
				<button type="button" class="btn btn-default btn-sm" data-a="print">${__("Print Invoice")}</button>
				<button type="button" class="btn btn-default btn-sm szpl-wa" data-a="wa">${__("WhatsApp Invoice")}</button>
			</div>`);
			this.$component.on("click", ".szpl-actions button", (e) => {
				e.stopPropagation();
				const a = $(e.currentTarget).attr("data-a");
				window.__szpl_actions && window.__szpl_actions[a] && window.__szpl_actions[a]();
			});
		};

		const orig_totals = Cart.prototype.update_totals_section;
		Cart.prototype.update_totals_section = function (frm) {
			orig_totals.apply(this, arguments);
			this.__szpl_action_bar();
			this.__szpl_subtotal(frm || this.events.get_frm());
		};

		// subtotal row under the cart lines: Qty, Amount, Discount, Tax %, Sales Tax, Total
		Cart.prototype.__szpl_subtotal = function (frm) {
			if (!frm || !frm.doc || !this.$cart_items_wrapper) return;
			const doc = frm.doc;
			let $sub = this.$component.find(".szpl-subtotal");
			if (!$sub.length) {
				$sub = $(`<div class="szpl-subtotal szpl-cart-grid"></div>`);
				this.$cart_items_wrapper.after($sub);
			}
			const items = (doc.items || []).filter((i) => i.item_code);
			if (!items.length) return $sub.hide();
			load_pos_fee(frm);
			let qty = 0, amount = 0, net = 0, sales_tax = 0;
			const rates = new Set();
			for (const it of items) {
				qty += flt(it.qty);
				amount += flt(it.price_list_rate || it.rate) * flt(it.qty);
				net += flt(it.net_amount || it.amount);
				sales_tax += line_tax(doc, it);
				rates.add(flt(sales_tax_rate(doc, it), 2));
			}
			// other taxes (e.g. further tax for unregistered buyers), excluding sales tax rows
			const other = (doc.taxes || [])
				.filter((t) => (t.di_tax_type || "") !== "Sales Tax" && (t.description || "") !== THIRD_ADJ_DESC)
				.reduce((a, t) => a + flt(t.tax_amount_after_discount_amount || t.tax_amount), 0);
			// the Re 1 POS fee row is already in "other" once the server has saved the invoice
			const fee_in_taxes = (doc.taxes || []).some((t) => (t.description || "").startsWith("POS Service Fee"));
			const total = Math.round(net + sales_tax + other + (doc.is_return || fee_in_taxes ? 0 : pos_fee || 0)); // no POS fee on a return
			this.__szpl_return_banner(doc);
			const fmt = (v) => format_currency(v, doc.currency, 0);
			const rate_txt = rates.size === 1 ? [...rates][0] + "%" : "";
			const disc_total = (amount < 0 ? -1 : 1) * Math.max(Math.abs(amount) - Math.abs(net), 0);
			$sub.show().html(`<div></div>
				<div>${doc.is_return ? __("Refund total") : __("Total")}</div>
				<div class="szpl-num">${qty}</div>
				<div class="szpl-num"></div>
				<div class="szpl-num">${fmt(amount)}</div>
				<div class="szpl-num">${fmt(disc_total)}</div>
				<div class="szpl-num">${rate_txt}</div>
				<div class="szpl-num">${fmt(sales_tax)}</div>
				<div class="szpl-num szpl-total">${fmt(total)}</div>
				<div></div>`);
		};

		// red banner while the cart holds a sales return (Recent Orders > invoice > Return)
		Cart.prototype.__szpl_return_banner = function (doc) {
			let $b = this.$component.find(".szpl-return-banner");
			if (!doc.is_return) return $b.remove();
			if (!$b.length) {
				$b = $(`<div class="szpl-return-banner"></div>`);
				this.$cart_header.before($b);
			}
			$b.html(__("SALES RETURN against {0} - quantities are negative; reported to FBR as a credit note", [
				frappe.utils.escape_html(doc.return_against || ""),
			]));
		};

		Cart.prototype.__szpl_refresh = async function (adjust_only) {
			const frm = this.events.get_frm();
			if (!frm || !frm.doc) return;
			const tax_set = await ensure_item_tax(frm);
			const changed = third_schedule_adjust(frm) || tax_set;
			if (changed || !adjust_only) {
				(frm.doc.items || []).forEach((i) => this.update_item_html(i));
				this.update_totals_section(frm);
			}
		};

		Cart.prototype.__szpl_remove = function (item_data) {
			const frm = this.events.get_frm();
			const row = (frm.doc.items || []).find((i) => i.name === item_data.name);
			if (!row) return;
			frappe.model.set_value(row.doctype, row.name, "qty", 0).then(() => {
				frappe.model.clear_doc(row.doctype, row.name);
				this.update_item_html(item_data, true);
				if (window.cur_pos && cur_pos.item_details && cur_pos.item_details.toggle_item_details_section) {
					cur_pos.item_details.toggle_item_details_section(null);
				}
				frm.cscript.calculate_taxes_and_totals();
				third_schedule_adjust(frm);
				(frm.doc.items || []).forEach((i) => this.update_item_html(i)); // renumber
				this.update_totals_section(frm);
			});
		};

		Cart.prototype.__szpl_set = function (item_data, field, value) {
			const frm = this.events.get_frm();
			const row = (frm.doc.items || []).find((i) => i.name === item_data.name);
			if (!row) return;
			const done = () => {
				third_schedule_adjust(frm);
				this.update_item_html(row);
				this.update_totals_section(frm);
			};
			const p = frappe.model.set_value(row.doctype, row.name, field, value);
			(p && p.then ? p : Promise.resolve()).then(() => setTimeout(done, 150));
		};

		Cart.prototype.__szpl_patched = true;
		// a cart already on screen: redraw header and lines
		if (window.cur_pos && cur_pos.cart) {
			cur_pos.cart.__szpl_header();
			cur_pos.cart.__szpl_action_bar();
			const frm = cur_pos.frm || (cur_pos.cart.events.get_frm && cur_pos.cart.events.get_frm());
			(frm && frm.doc.items ? frm.doc.items : []).forEach((i) => cur_pos.cart.update_item_html(i));
		}
		return true;
	}

	// ---- Print / WhatsApp an invoice -------------------------------------------------
	function print_invoice(name) {
		frappe.xcall("szpl_di.pos_share.invoice_share", { name }).then((r) =>
			frappe.utils.print("Sales Invoice", r.name, r.print_format, null, frappe.boot.lang)
		);
	}

	function whatsapp_invoice(name) {
		frappe.xcall("szpl_di.pos_share.invoice_share", { name }).then((r) => {
			const d = new frappe.ui.Dialog({
				title: __("WhatsApp invoice {0}", [r.name]),
				fields: [
					{ fieldname: "mobile", fieldtype: "Data", label: __("Customer WhatsApp number"), reqd: 1,
						default: r.mobile, description: __("e.g. 03001234567 or 923001234567") },
					{ fieldname: "message", fieldtype: "Small Text", label: __("Message"), default: r.message },
				],
				primary_action_label: __("Open WhatsApp"),
				primary_action(v) {
					let n = String(v.mobile || "").replace(/\D/g, "");
					if (n.startsWith("0") && n.length === 11) n = "92" + n.slice(1);
					if (n.length < 11) {
						frappe.msgprint(__("Enter a valid mobile number"));
						return;
					}
					window.open(`https://wa.me/${n}?text=${encodeURIComponent(v.message || r.message)}`, "_blank");
					d.hide();
				},
			});
			d.show();
		});
	}

	async function current_or_last_invoice() {
		const shown = window.cur_pos && cur_pos.order_summary && cur_pos.order_summary.doc;
		if (shown && shown.docstatus === 1 && shown.doctype === "Sales Invoice") return shown.name;
		const frm = window.cur_pos && cur_pos.frm;
		if (frm && frm.doc && frm.doc.docstatus === 1) return frm.doc.name;
		const last = await frappe.xcall("szpl_di.pos_share.last_invoice");
		if (!last) frappe.msgprint(__("No completed invoice yet"));
		return last;
	}

	function add_share_buttons() {
		if (!window.cur_pos || !cur_pos.page) return false;
		if (cur_pos.__szpl_share_btns) return true;
		// WhatsApp button next to "Print Receipt" on the receipt shown after a sale / in Recent Orders
		const Summary = erpnext.PointOfSale.PastOrderSummary;
		if (Summary && !Summary.prototype.__szpl_wa) {
			const orig = Summary.prototype.add_summary_btns;
			Summary.prototype.add_summary_btns = function (map) {
				orig.apply(this, arguments);
				if (this.$summary_btns.find(".print-btn").length && this.doc && this.doc.docstatus === 1) {
					this.$summary_btns.append(`<div class="summary-btn btn btn-default szpl-wa-btn">${__("WhatsApp")}</div>`);
				}
				if (!this.__szpl_wa_bound) {
					this.$summary_container.on("click", ".szpl-wa-btn", () => this.doc && whatsapp_invoice(this.doc.name));
					this.__szpl_wa_bound = true;
				}
			};
			// after "Complete Order": confirm the FBR result to the cashier
			const orig_summary_load = Summary.prototype.load_summary_of;
			Summary.prototype.load_summary_of = function (doc, after_submission) {
				orig_summary_load.apply(this, arguments);
				if (!after_submission || !doc || doc.doctype !== "Sales Invoice" || doc.docstatus !== 1) return;
				frappe.db.get_value("Sales Invoice", doc.name, ["di_integration_id", "pos_profile", "is_return"]).then((r) => {
					const v = (r && r.message) || {};
					const $s = this.$summary_wrapper || this.$component;
					$s.find(".szpl-fbr-banner").remove();
					if (v.di_integration_id) {
						const what = v.is_return ? __("Sales return (credit note)") : __("Invoice");
						frappe.show_alert({ message: __("{0} {1} successfully submitted to FBR", [what, doc.name]), indicator: "green" }, 8);
						frappe.msgprint({
							title: __("Submitted to FBR"),
							indicator: "green",
							message: __("{0} <b>{1}</b> was successfully submitted to FBR.<br>FBR POS Invoice No: <b>{2}</b>",
								[what, frappe.utils.escape_html(doc.name), frappe.utils.escape_html(v.di_integration_id)]),
						});
						$s.prepend(`<div class="szpl-fbr-banner ok">${__("FBR POS Invoice No")}: ${frappe.utils.escape_html(v.di_integration_id)}</div>`);
					} else if (v.pos_profile) {
						frappe.db.get_value("POS Profile", v.pos_profile, "enable_fbr_integration").then((p) => {
							if (!(p && p.message && cint(p.message.enable_fbr_integration))) return;
							frappe.msgprint({
								title: __("FBR number not received"),
								indicator: "orange",
								message: __("Invoice {0} was saved, but no FBR POS invoice number came back. Do not give the receipt yet - check Business Desk > DI Log or contact your adviser.",
									[frappe.utils.escape_html(doc.name)]),
							});
							$s.prepend(`<div class="szpl-fbr-banner bad">${__("Not confirmed by FBR")}</div>`);
						});
					}
				});
			};
			Summary.prototype.__szpl_wa = true;
		}
		cur_pos.__szpl_share_btns = true;
		return true;
	}
	if (!add_share_buttons()) {
		let m = 0;
		const t3 = setInterval(() => {
			if (add_share_buttons() || ++m > 120) clearInterval(t3);
		}, 500);
	}

	// "Sales Return" button in the till toolbar: opens Recent Orders, where the cashier picks the
	// original receipt and clicks Return.
	function add_return_button() {
		// the POS screen clears its toolbar, so these buttons live in the cart, above Checkout
		if (!window.cur_pos) return false;
		window.__szpl_actions = {
			ret: () => {
				cur_pos.toggle_recent_order();
				frappe.show_alert({ message: __("Pick the original receipt, then click Return"), indicator: "blue" }, 6);
			},
			print: async () => {
				const n = await current_or_last_invoice();
				n && print_invoice(n);
			},
			wa: async () => {
				const n = await current_or_last_invoice();
				n && whatsapp_invoice(n);
			},
		};
		return true;
	}
	if (!add_return_button()) {
		let n = 0;
		const t2 = setInterval(() => {
			if (add_return_button() || ++n > 120) clearInterval(t2);
		}, 500);
	}

	// The POS classes load asynchronously: try now, then until they exist.
	add_style();
	if (!patch()) {
		let tries = 0;
		const t = setInterval(() => {
			if (patch() || ++tries > 120) clearInterval(t);
		}, 250);
	}
	// refresh lines when totals change (bill discount, taxes recalculated on the server)
	$(document).on("click", ".point-of-sale-app", () => setTimeout(() => {
		if (window.cur_pos && cur_pos.cart && cur_pos.frm) {
			(cur_pos.frm.doc.items || []).forEach((i) => cur_pos.cart.update_item_html(i));
		}
	}, 600));
})();
