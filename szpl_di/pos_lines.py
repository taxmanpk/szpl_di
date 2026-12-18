"""SZPL corrections to what kodlyft DI v-1.4.0 sends to FBR's POS service (IMS).

kodlyft's `di.integrations.pos_fiscal` posts each POS sale to FBR. As shipped it:

* reads the PCT code only from Item.customs_tariff_number (SZPL keeps it in Item.hs_code);
* decides Third Schedule from Item.fbr_third_schedule, a field that does not exist;
* takes the tax rate as the SUM of every rate in the item tax template, so the 4%
  further-tax account was added to sales tax (18% -> 22%);
* charges Third Schedule tax on the value after discount (STA s.3(2)(a) requires the
  retail price, i.e. before discount; SZPL price lists are exclusive of sales tax);
* reports TotalBillAmount as the grand total, which would include s.236H;
* adds the invoice-level discount on top of line discounts (counted twice);
* reads the buyer NTN/CNIC from Tax ID instead of the DI field Customer.ntn_cnic.

This module replaces those pieces. It also adds the POS service fee of Re 1 per
invoice (STA s.76, S.R.O. 1279(I)/2021) as an 'Actual' row on fiscalized POS sales,
when an account named "POS Service Fee Payable" exists for the company.
"""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

from szpl_di.fbr_lines import THIRD_SCHEDULE, _item_di_fields, _line_taxes

POS_SERVICE_FEE = 1.0
POS_SERVICE_FEE_ACCOUNT_NAME = "POS Service Fee Payable"
POS_SERVICE_FEE_DESC = "POS Service Fee (STA s.76, S.R.O. 1279(I)/2021)"

_PATCHED_FLAG = "_szpl_pos_patched"


def apply_patch():
	try:
		from di.events import sales_invoice as si_events
		from di.integrations import pos_fiscal
	except ImportError:
		return
	if getattr(pos_fiscal, _PATCHED_FLAG, False):
		return
	pos_fiscal._get_pct_code = get_pct_code
	pos_fiscal._resolve_item_invoice_type = resolve_item_invoice_type
	pos_fiscal._szpl_original_build_payload = pos_fiscal._build_payload
	pos_fiscal._build_payload = build_payload
	si_events._validate_pos_items = validate_pos_items
	setattr(pos_fiscal, _PATCHED_FLAG, True)


# ---------------------------------------------------------------------------
def _pct(item_code):
	if not item_code:
		return ""
	code = cstr(frappe.db.get_value("Item", item_code, "customs_tariff_number") or "").strip()
	return code or cstr(_item_di_fields(item_code).get("hs_code") or "").strip()


def get_pct_code(item_code):
	code = _pct(item_code)
	if not code:
		from di.integrations.pos_fiscal import POSFiscalError

		raise POSFiscalError(_("Item {0} has no HS Code (PCT Code).").format(item_code))
	return code


def validate_pos_items(doc):
	for line in doc.items:
		if line.get("item_code") and not _pct(line.item_code):
			frappe.throw(
				_("Row {0}: Item {1} has no HS Code (PCT Code), required for FBR POS.").format(
					line.idx, line.item_name
				)
			)


def _sale_type(line):
	return line.get("di_sale_type") or _item_di_fields(line.item_code).get("sale_type") or ""


def resolve_item_invoice_type(is_return, item_code):
	from di.constants import (
		POS_INVOICE_3RD_SCHEDULE_CREDIT,
		POS_INVOICE_3RD_SCHEDULE_NEW,
		POS_INVOICE_CREDIT,
		POS_INVOICE_NEW,
	)

	third = (_item_di_fields(item_code).get("sale_type") or "") == THIRD_SCHEDULE
	if third:
		return POS_INVOICE_3RD_SCHEDULE_CREDIT if is_return else POS_INVOICE_3RD_SCHEDULE_NEW
	return POS_INVOICE_CREDIT if is_return else POS_INVOICE_NEW


def _is_236h(tax):
	text = f"{tax.get('description') or ''} {tax.get('account_head') or ''}".upper()
	return "236H" in text or "236-H" in text


def _buyer_ids(doc):
	from di.integrations.pos_fiscal import _split_tax_identifier

	value = ""
	if doc.get("customer"):
		value = frappe.db.get_value("Customer", doc.customer, "ntn_cnic") or ""
	return _split_tax_identifier(value or doc.get("tax_id"))


def build_payload(doc, settings):
	"""SZPL version of di.integrations.pos_fiscal._build_payload."""
	from di.constants import POS_INVOICE_CREDIT, POS_INVOICE_NEW
	from di.integrations import pos_fiscal

	is_return = cint(doc.get("is_return")) == 1
	line_taxes = _line_taxes(doc)
	items = []
	tot_value = tot_tax = tot_further = tot_disc = tot_qty = 0.0

	for line in doc.get("items") or []:
		qty = abs(flt(line.get("qty")))
		if qty <= 0 or not line.get("item_code"):
			continue
		taxes = line_taxes.get(line.name) or line_taxes.get(line.get("idx")) or {}
		gst = taxes.get("Sales Tax", {"percentage": 0.0, "amount": 0.0})
		further = taxes.get("Further Tax", {"percentage": 0.0, "amount": 0.0})
		rate = flt(gst["percentage"])

		value = abs(flt(line.get("base_net_amount") or line.get("net_amount")))
		list_value = abs(flt(line.get("base_price_list_rate") or line.get("base_rate"))) * qty
		discount = max(list_value - value, 0.0)
		if _sale_type(line) == THIRD_SCHEDULE:
			tax = flt((list_value or value) * rate / 100, 2)
		else:
			tax = flt(value * rate / 100, 2)
		further_amt = flt(abs(flt(further["amount"])), 2)

		items.append({
			"ItemCode": line.item_code,
			"ItemName": pos_fiscal._sanitize(line.get("item_name") or line.item_code, 150),
			"Quantity": qty,
			"PCTCode": get_pct_code(line.item_code),
			"TaxRate": rate,
			"SaleValue": flt(value, 2),
			"TotalAmount": flt(value + tax + further_amt, 2),
			"TaxCharged": tax,
			"Discount": flt(discount, 2),
			"FurtherTax": further_amt,
			"InvoiceType": resolve_item_invoice_type(is_return, line.item_code),
			"RefUSIN": doc.get("return_against") if is_return else None,
		})
		tot_value += value
		tot_tax += tax
		tot_further += further_amt
		tot_disc += discount
		tot_qty += qty

	bill = abs(flt(doc.get("base_rounded_total") or doc.get("base_grand_total")))
	bill -= sum(abs(flt(t.get("base_tax_amount_after_discount_amount") or t.get("tax_amount")))
		for t in doc.get("taxes") or [] if _is_236h(t))

	buyer_ntn, buyer_cnic = _buyer_ids(doc)
	return {
		"InvoiceNumber": "",
		"POSID": int(settings.pos_id) if settings.pos_id.isdigit() else settings.pos_id,
		"USIN": pos_fiscal._sanitize(doc.name, 50),
		"DateTime": pos_fiscal._build_datetime(doc),
		"BuyerNTN": buyer_ntn,
		"BuyerCNIC": buyer_cnic,
		"BuyerName": pos_fiscal._sanitize(doc.get("customer_name") or "", 150),
		"BuyerPhoneNumber": pos_fiscal._sanitize(doc.get("contact_mobile") or doc.get("contact_phone") or "", 20),
		"TotalBillAmount": flt(bill, 2),
		"TotalQuantity": tot_qty,
		"TotalSaleValue": flt(tot_value, 2),
		"TotalTaxCharged": flt(tot_tax, 2),
		"Discount": flt(tot_disc, 2),
		"FurtherTax": flt(tot_further, 2),
		"PaymentMode": pos_fiscal._resolve_payment_mode(doc),
		"RefUSIN": doc.get("return_against") if is_return else None,
		"InvoiceType": POS_INVOICE_CREDIT if is_return else POS_INVOICE_NEW,
		"Items": items,
	}


# ---------------------------------------------------------------------------
def is_fbr_pos(doc):
	if not cint(doc.get("is_pos")) or not doc.get("pos_profile"):
		return False
	return bool(cint(frappe.db.get_value("POS Profile", doc.pos_profile, "enable_fbr_integration")))


def pos_service_fee(doc, method=None):
	"""before_validate: Re 1 POS service fee row on FBR-integrated POS sales."""
	taxes = doc.get("taxes") or []
	keep = [t for t in taxes if (t.get("description") or "") != POS_SERVICE_FEE_DESC]
	if len(keep) != len(taxes):
		doc.set("taxes", keep)
		for i, t in enumerate(doc.taxes, 1):
			t.idx = i
	if cint(doc.get("is_return")) or not is_fbr_pos(doc):
		return
	account = frappe.db.get_value(
		"Account", {"company": doc.company, "account_name": POS_SERVICE_FEE_ACCOUNT_NAME, "is_group": 0}
	)
	if not account:
		return
	doc.append("taxes", {
		"charge_type": "Actual",
		"account_head": account,
		"description": POS_SERVICE_FEE_DESC,
		"tax_amount": POS_SERVICE_FEE,
		"included_in_print_rate": 0,
		"di_tax_type": "",
	})


def fill_pos_item_tax(doc, method=None):
	"""before_validate (POS sales only): ERPNext's Point of Sale screen leaves the
	item tax template blank and sends item_tax_rate with every account at 0%, so the
	18% sales tax row came out as 0 (seen 18 Dec 2026 on the first counter drafts).
	Set each line's item tax template from the Item (matching the invoice's tax
	category, or the row without a category) and rebuild item_tax_rate from it,
	exactly as a desk Sales Invoice does."""
	import json

	if not cint(doc.get("is_pos")):
		return
	company = doc.get("company")
	cat = doc.get("tax_category") or ""
	cache = {}
	for line in doc.get("items") or []:
		if not line.get("item_code"):
			continue
		tpl = line.get("item_tax_template")
		if not tpl:
			rows = frappe.get_all(
				"Item Tax",
				filters={"parent": line.item_code, "parenttype": "Item"},
				fields=["item_tax_template", "tax_category"],
				order_by="idx asc",
			)
			exact = [r for r in rows if (r.tax_category or "") == cat and cat]
			blank = [r for r in rows if not r.tax_category]
			pick = (exact or blank or [None])[0]
			tpl = pick.item_tax_template if pick else None
			if not tpl:
				continue
			line.item_tax_template = tpl
		if tpl not in cache:
			t = frappe.get_cached_doc("Item Tax Template", tpl)
			if t.get("company") and company and t.company != company:
				cache[tpl] = None
			else:
				cache[tpl] = json.dumps({r.tax_type: flt(r.tax_rate) for r in t.taxes})
		if cache[tpl]:
			line.item_tax_rate = cache[tpl]
