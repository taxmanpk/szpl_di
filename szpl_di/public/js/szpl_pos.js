// SZPL: simpler Point of Sale screen (loaded on the point-of-sale page via hooks.page_js).
// Item list: Name | Price | Qty Available (UOM column hidden).
// Cart lines: Item | Qty | Rate | Discount | Sales Tax | Total | x (remove the line).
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
		grid-template-columns: minmax(0, 2.2fr) 0.9fr 1fr 1.5fr 1fr 1.1fr 28px; gap: 6px; align-items: center; }
	.point-of-sale-app .cart-header.szpl-cart-grid { font-size: var(--text-sm); font-weight: 600; color: var(--text-muted); }
	.point-of-sale-app .cart-item-wrapper.szpl-cart-grid { font-size: var(--text-sm); }
	.point-of-sale-app .szpl-cart-grid > .szpl-num { text-align: right; white-space: nowrap; }
	.point-of-sale-app .szpl-cart-grid .szpl-item-name { font-weight: 700; white-space: normal; line-height: 1.2; }
	.point-of-sale-app .szpl-cart-grid .szpl-total { font-weight: 700; }
	.point-of-sale-app .szpl-qty { display: flex; align-items: center; justify-content: flex-end; gap: 4px; }
	.point-of-sale-app .szpl-qty-btn { width: 24px; height: 24px; line-height: 20px; padding: 0; border-radius: 6px;
		border: 1px solid var(--border-color); background: var(--control-bg); font-weight: 700; cursor: pointer; }
	.point-of-sale-app .szpl-qty-btn:hover { background: var(--gray-200); }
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
		return `<div class="name-header">${__("Item")}</div>
			<div class="szpl-num">${__("Qty")}</div>
			<div class="szpl-num">${__("Rate")}</div>
			<div class="szpl-num">${__("Discount")}</div>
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

	// Third Schedule: sales tax is on the retail (price-list) value before discount. ERPNext's
	// "On Net Total" row charges it on the value after discount, so the difference goes in an
	// "Actual" row - the same row szpl_di.fbr_lines adds on the server - and the till's grand
	// total equals the invoice that will be saved and reported.
	function third_schedule_adjust(frm) {
		const doc = frm.doc;
		const st = (doc.taxes || []).find((t) => (t.di_tax_type || "") === "Sales Tax");
		if (!st) return false;
		let extra = 0;
		for (const it of doc.items || []) {
			if (!it.item_code || sale_type_of(it) !== THIRD) continue;
			const rate = sales_tax_rate(doc, it);
			const list_value = flt(it.price_list_rate || it.rate) * flt(it.qty);
			extra += ((list_value - flt(it.net_amount || it.amount)) * rate) / 100;
		}
		extra = flt(extra, 2);
		const row = (doc.taxes || []).find((t) => (t.description || "") === THIRD_ADJ_DESC);
		if (row && Math.abs(flt(row.tax_amount) - extra) < 0.005) return false;
		if (!row && Math.abs(extra) < 0.005) return false;
		if (row && Math.abs(extra) < 0.005) {
			frappe.model.clear_doc(row.doctype, row.name);
		} else if (row) {
			row.tax_amount = extra;
		} else {
			const r = frappe.model.add_child(doc, "Sales Taxes and Charges", "taxes");
			Object.assign(r, { charge_type: "Actual", account_head: st.account_head, cost_center: st.cost_center,
				description: THIRD_ADJ_DESC, tax_amount: extra, included_in_print_rate: 0, di_tax_type: "" });
		}
		frm.cscript.calculate_taxes_and_totals();
		return true;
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
			const discount = Math.max(list_value - net, 0);
			const item_disc = Math.max((list_rate - flt(item_data.rate)) * qty, 0); // line discount (excl. bill discount)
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
			const third = sale_type_of(item_data) === THIRD;
			const tax = flt(((third ? list_value : net) * rate) / 100, 2);
			const fmt = (v) => format_currency(v, currency, 0);

			const me = this;
			$item_to_update.addClass("szpl-cart-grid").html(
				`<div class="szpl-item-name">${frappe.utils.escape_html(item_data.item_name)}</div>
				<div class="szpl-num szpl-qty">
					<button type="button" class="szpl-qty-btn" data-d="-1" title="${__("Less")}">&minus;</button>
					<span>${qty}</span>
					<button type="button" class="szpl-qty-btn" data-d="1" title="${__("More")}">+</button>
				</div>
				<div class="szpl-num">${fmt(list_rate)}</div>
				<div class="szpl-num szpl-disc-box" title="${discount > item_disc + 0.5 ? __("Incl. bill discount") + ": " + fmt(discount) : ""}">
					<input type="number" class="szpl-disc" min="0" step="${mode === "%" ? "0.01" : "1"}" inputmode="decimal"
						value="${disc_shown}" placeholder="0">
				</div>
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
				const q = Math.max(flt(item_data.qty) + cint($(this).attr("data-d")), 1);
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
				const per_unit = qty ? flt(v / qty, 2) : 0;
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
			const frm = cur_pos.frm || (cur_pos.cart.events.get_frm && cur_pos.cart.events.get_frm());
			(frm && frm.doc.items ? frm.doc.items : []).forEach((i) => cur_pos.cart.update_item_html(i));
		}
		return true;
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
