"""Single Digital Invoice form (page "di-invoice"): one sale or one sales return.

Uses the same invoice builder, tax rules and FBR check as the Excel upload
(szpl_di.invoice_upload), so a single invoice and an uploaded invoice are
reported identically. Posting = submitting the draft, which kodlyft DI posts to
FBR (Auto Post on Submit). Only users with the "DI Poster" role (or System
Manager) may post; others can save drafts and check them with FBR.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from szpl_di.duplicate_guard import ref_conflict
from szpl_di.invoice_upload import (
	_build_invoice, _clean, _company, _fbr_check, _fix_hint, _st_account, _template_st_rate,
)

POSTER_ROLES = ("DI Poster", "System Manager")
FIRST_REF = "101"


def can_post(user=None):
	return bool(set(POSTER_ROLES) & set(frappe.get_roles(user)))


def _need(ptype="create"):
	if not frappe.has_permission("Sales Invoice", ptype):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist()
def get_defaults():
	_need("read")
	company = _company()
	return {
		"company": company,
		"date": nowdate(),
		"next_ref": next_ref(company),
		"can_post": can_post(),
	}


def next_ref(company):
	"""Last Invoice Ref used (non-POS, non-return) + 1, keeping its prefix and zero padding."""
	rows = frappe.db.sql(
		"""select po_no from `tabSales Invoice`
		where company=%s and is_pos=0 and is_return=0 and ifnull(po_no,'')!='' and docstatus<2
		order by creation desc limit 20""",
		company,
	)
	for (ref,) in rows:
		m = re.match(r"^(.*?)(\d+)$", ref.strip())
		if m:
			prefix, num = m.groups()
			nxt = f"{prefix}{str(int(num) + 1).zfill(len(num))}"
			while ref_conflict(nxt, company, include_drafts=True):
				num = str(int(nxt[len(prefix):]) + 1).zfill(len(num))
				nxt = f"{prefix}{num}"
			return nxt
	return FIRST_REF


@frappe.whitelist()
def get_item(item_code):
	_need("read")
	it = frappe.db.get_value(
		"Item", item_code, ["item_name", "hs_code", "sale_type", "stock_uom", "disabled"], as_dict=True
	)
	if not it or it.disabled:
		frappe.throw(_("Item {0} not found or disabled").format(item_code))
	pl = frappe.db.get_single_value("Selling Settings", "selling_price_list")
	price = flt(frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": pl, "selling": 1}, "price_list_rate"))
	third = it.sale_type == "3rd Schedule Goods"
	return {
		"item_code": item_code,
		"item_name": it.item_name,
		"hs_code": it.hs_code or "",
		"price": price,
		"price_locked": third,  # Third Schedule: tax is on the printed retail price
		"third_schedule": third,
	}


@frappe.whitelist()
def get_buyer(customer):
	_need("read")
	c = frappe.db.get_value(
		"Customer", customer, ["customer_name", "ntn_cnic", "registration_type", "province", "tax_category"], as_dict=True
	)
	if not c:
		frappe.throw(_("Customer {0} not found").format(customer))
	return c


@frappe.whitelist()
def get_return_lines(invoice):
	"""Lines of a posted invoice still available for return."""
	_need("read")
	si = frappe.get_doc("Sales Invoice", invoice)
	if si.docstatus != 1 or si.is_return or si.is_pos:
		frappe.throw(_("{0} is not a submitted digital (non-POS) sale").format(invoice))
	returned = {}
	for r in frappe.db.sql(
		"""select sii.sales_invoice_item, sum(-sii.qty) from `tabSales Invoice Item` sii
		join `tabSales Invoice` s on s.name=sii.parent
		where s.return_against=%s and s.docstatus=1 group by sii.sales_invoice_item""",
		invoice,
	):
		returned[r[0]] = flt(r[1])
	lines = []
	for d in si.items:
		left = flt(d.qty) - returned.get(d.name, 0)
		if left > 0:
			lines.append({
				"row": d.name, "item_code": d.item_code, "item_name": d.item_name,
				"hs_code": d.get("di_hs_code") or "", "sold": flt(d.qty), "left": left,
				"price": flt(d.price_list_rate), "rate": flt(d.rate),
			})
	return {
		"customer": si.customer, "fbr_no": si.get("di_integration_id") or "", "ref": si.po_no or "",
		"date": str(si.posting_date), "lines": lines,
	}


def _build(data):
	data = frappe._dict(json.loads(data) if isinstance(data, str) else data)
	company = _company()
	ref = (data.ref or "").strip()
	if not ref:
		frappe.throw(_("Invoice Ref is required"))
	if cint(data.is_return):
		return _build_return(data, company, ref)
	if not data.customer:
		frappe.throw(_("Select the buyer"))
	msg = ref_conflict(ref, company, exclude=data.name, include_drafts=True)
	if msg:
		frappe.throw(msg, title=_("Invoice Ref already used"))
	lines, codes = [], []
	for i, ln in enumerate(data.lines or [], start=1):
		ln = frappe._dict(ln)
		if not ln.item_code:
			continue
		if flt(ln.qty) <= 0:
			frappe.throw(_("Line {0}: Qty must be more than zero").format(i))
		info = get_item(ln.item_code)
		price = info["price"] if info["price_locked"] else flt(ln.price)
		if not price:
			frappe.throw(_("Line {0}: no price for {1}").format(i, ln.item_code))
		disc = flt(ln.discount)
		if disc < 0 or disc >= price * flt(ln.qty):
			frappe.throw(_("Line {0}: discount must be less than the line amount").format(i))
		# sales tax rate from the item's own tax template: ERPNext picks no item
		# template when the template's tax category differs from the buyer's
		own = frappe.db.get_value("Item Tax", {"parent": ln.item_code, "parenttype": "Item"}, "item_tax_template")
		st_rate = _template_st_rate(own, _st_account(company)) if own else None
		lines.append({
			"row": i, "qty": flt(ln.qty), "price": price, "disc_rs": disc, "rate": st_rate,
			"date": data.date, "province": data.destination or "", "remarks": data.remarks or "",
		})
		codes.append(ln.item_code)
	if not lines:
		frappe.throw(_("Add at least one item"))
	si = _build_invoice(company, ref, data.customer, lines, codes)
	if not data.remarks:
		si.remarks = _("Digital invoice {0}").format(ref)
	return si


def _build_return(data, company, ref):
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	if not data.return_against:
		frappe.throw(_("Select the original invoice for the sales return"))
	orig = frappe.db.get_value("Sales Invoice", data.return_against, ["docstatus", "di_integration_id", "is_pos"], as_dict=True)
	if not orig or orig.docstatus != 1 or orig.is_pos:
		frappe.throw(_("{0} is not a submitted digital sale").format(data.return_against))
	if not orig.di_integration_id:
		frappe.throw(_("{0} has no FBR invoice number, so a return cannot be reported against it").format(data.return_against))
	want = {frappe._dict(l).row: flt(frappe._dict(l).qty) for l in (data.lines or [])}
	ret = make_sales_return(data.return_against)
	ret.set("items", [d for d in ret.items if want.get(d.sales_invoice_item, 0) > 0])
	if not ret.items:
		frappe.throw(_("Enter the quantity returned on at least one line"))
	for d in ret.items:
		d.qty = -abs(want[d.sales_invoice_item])
	ret.posting_date = getdate(data.date or nowdate())
	ret.set_posting_time = 1
	ret.due_date = ret.posting_date
	ret.po_no = ref
	ret.remarks = data.remarks or _("Sales return against {0} (FBR {1})").format(data.return_against, orig.di_integration_id)
	ret.calculate_taxes_and_totals()
	return ret


def _summary(si):
	from di.integrations.di_api import build_di_payload

	try:
		items = build_di_payload(si).get("items") or []
	except Exception:
		items = []
	lines = []
	for d, p in zip(si.items, items + [{}] * len(si.items)):
		lines.append({
			"item_code": d.item_code, "item_name": d.item_name, "hs_code": p.get("hsCode") or d.get("di_hs_code") or "",
			"qty": flt(d.qty), "price": flt(d.price_list_rate), "discount": flt(p.get("discount")),
			"value": flt(p.get("valueSalesExcludingST", d.net_amount)), "rate": p.get("rate") or "",
			"sales_tax": flt(p.get("salesTaxApplicable")), "further_tax": flt(p.get("furtherTax")),
			"extra_tax": flt(p.get("extraTax")), "total": flt(p.get("totalValues")),
		})
	return {
		"lines": lines,
		"net_total": flt(si.net_total),
		"taxes": [{"description": t.description, "amount": flt(t.tax_amount)} for t in si.taxes if flt(t.tax_amount)],
		"grand_total": flt(si.grand_total),
		"rounded_total": flt(si.rounded_total or si.grand_total),
	}


@frappe.whitelist()
def preview(data):
	"""Totals exactly as they will be reported. Nothing is saved."""
	_need()
	try:
		si = _build(data)
		si.insert()
		out = _summary(si)
	finally:
		frappe.db.rollback()
	return out


def _save(data):
	d = frappe._dict(json.loads(data) if isinstance(data, str) else data)
	si = _build(d)
	if d.name:
		doc = frappe.get_doc("Sales Invoice", d.name)
		if doc.docstatus != 0:
			frappe.throw(_("{0} is already submitted").format(d.name))
		keep = {"name", "parent", "parentfield", "parenttype", "idx", "creation", "modified", "owner", "modified_by", "docstatus"}
		for f in ("customer", "posting_date", "set_posting_time", "due_date", "po_no", "remarks", "di_destination_province",
				"taxes_and_charges", "is_return", "return_against", "selling_price_list"):
			doc.set(f, si.get(f))
		for table in ("items", "taxes"):
			doc.set(table, [])
			for row in si.get(table):
				doc.append(table, {k: v for k, v in row.as_dict().items() if k not in keep})
		doc.save()
		return doc
	si.insert()
	return si


@frappe.whitelist()
def save_draft(data):
	_need()
	si = _save(data)
	frappe.db.commit()
	return {"name": si.name, **_summary(si)}


@frappe.whitelist()
def check(data):
	_need()
	si = _save(data)
	frappe.db.commit()
	ok, msg = _fbr_check(si)
	return {"name": si.name, "ok": ok, "message": msg if ok else f"{msg} {_fix_hint(msg)}".strip(), **_summary(si)}


@frappe.whitelist()
def post(data):
	_need("submit")
	if not can_post():
		frappe.throw(_("Only users with the DI Poster role can post invoices to FBR. Save the draft and ask them to post it."))
	from di.integrations.di_api import _get_settings

	si = _save(data)
	frappe.db.commit()
	settings = _get_settings(si.company)
	if not settings or not settings.auto_post_on_submit:
		frappe.throw(_("Digital Invoicing is off or 'Auto Post on Submit' is off in DI Settings - nothing was posted. Draft {0} is saved.").format(si.name))
	ok, msg = _fbr_check(si)
	if not ok:
		return {"name": si.name, "ok": False, "message": f"{msg} {_fix_hint(msg)}".strip(), **_summary(si)}
	try:
		si.submit()
		frappe.db.commit()
	except Exception as e:
		frappe.db.rollback()
		return {"name": si.name, "ok": False, "message": _("Not posted: {0}").format(_clean(e)), **_summary(si)}
	si.reload()
	return {
		"name": si.name, "ok": bool(si.get("di_integration_id")), "posted": 1,
		"fbr_no": si.get("di_integration_id") or "",
		"message": _("Posted to FBR: {0}").format(si.get("di_integration_id")) if si.get("di_integration_id") else _("Submitted, but no FBR number came back - check DI Log"),
		"next_ref": next_ref(si.company),
		**_summary(si),
	}


@frappe.whitelist()
def load(name):
	"""Re-open a draft in the form."""
	_need("read")
	si = frappe.get_doc("Sales Invoice", name)
	return {
		"name": si.name, "docstatus": si.docstatus, "customer": si.customer, "ref": si.po_no, "date": str(si.posting_date),
		"destination": si.get("di_destination_province") or "", "remarks": si.remarks or "",
		"is_return": si.is_return, "return_against": si.return_against or "", "fbr_no": si.get("di_integration_id") or "",
		"lines": [{"item_code": d.item_code, "qty": abs(flt(d.qty)), "price": flt(d.price_list_rate),
				"discount": flt(d.discount_amount) * abs(flt(d.qty)), "row": d.get("sales_invoice_item")} for d in si.items],
		**_summary(si),
	}
