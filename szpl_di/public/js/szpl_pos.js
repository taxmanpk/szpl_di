// SZPL: simpler Point of Sale screen (loaded on the point-of-sale page via hooks.page_js).
// Item list: Name | Price | Qty Available (UOM column hidden).
// Cart lines: Item | Qty | Rate | Discount | Sales Tax | Total.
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
		grid-template-columns: minmax(0, 2.2fr) 0.9fr 1fr 1.5fr 1fr 1.1fr; gap: 6px; align-items: center; }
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
			<div class="szpl-num">${__("Total")}</div>`;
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
			const third = (item_data.di_sale_type || "") === "3rd Schedule Goods";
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
				<div class="szpl-num szpl-total">${fmt(net + tax)}</div>`
			);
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

		Cart.prototype.__szpl_set = function (item_data, field, value) {
			const frm = this.events.get_frm();
			const row = (frm.doc.items || []).find((i) => i.name === item_data.name);
			if (!row) return;
			const done = () => {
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
