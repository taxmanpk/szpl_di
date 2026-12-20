"""Zero-tolerance guard against reporting the same invoice to FBR twice.

Checked (1) when the Excel upload creates drafts and (2) on every submit of a
Sales Invoice - before kodlyft DI posts it to FBR (validate runs before
before_submit):

* Invoice Ref (field po_no, compared trimmed and case-insensitive) already on
  another Sales Invoice of the company that is submitted, or that was reported
  to FBR and later cancelled  -> blocked.
* Invoice Ref listed in "DI Reported Invoice" (invoices reported outside this
  ERPNext, e.g. Pak Digital Zone)                                    -> blocked.
* The invoice itself already carries an FBR invoice number, or is an amendment
  of an invoice that was reported to FBR                             -> blocked
  (correct a reported invoice with a credit / debit note instead).
* Another submitted invoice to the same customer on the same date with the
  same grand total and the same items/quantities                    -> blocked,
  unless the Remarks contain "REPEAT OK" (a genuine repeat sale).
* Same customer, same month, same grand total                        -> warning.
Returns (credit notes) are not checked by Invoice Ref (ERPNext copies the
original's reference onto the return).
"""

import frappe
from frappe import _
from frappe.utils import flt, get_first_day, get_last_day, getdate

REPEAT_OK = "REPEAT OK"


def _norm(ref):
	return (str(ref or "")).strip().upper()


def ref_conflict(ref, company, exclude=None, include_drafts=False):
	"""Return a message if Invoice Ref `ref` must not be reported again, else None."""
	key = _norm(ref)
	if not key:
		return None
	rows = frappe.db.sql(
		"""
		select name, docstatus, di_integration_id, posting_date, is_return
		from `tabSales Invoice`
		where company = %s and upper(trim(po_no)) = %s and name != %s
		order by docstatus desc, creation
		""",
		(company, key, exclude or ""),
		as_dict=True,
	)
	for r in rows:
		if r.is_return:
			continue
		if r.docstatus == 1:
			return _("Invoice Ref {0} is already on submitted invoice {1}{2}").format(
				ref, r.name, _(" (FBR No. {0})").format(r.di_integration_id) if r.di_integration_id else ""
			)
		if r.docstatus == 2 and r.di_integration_id:
			return _(
				"Invoice Ref {0} was reported to FBR as {1} on invoice {2} (cancelled in ERPNext). "
				"It cannot be reported again - use a credit / debit note."
			).format(ref, r.di_integration_id, r.name)
		if include_drafts and r.docstatus == 0:
			return _("Invoice Ref {0} is already uploaded as draft {1}").format(ref, r.name)

	ext = frappe.db.sql(
		"""select invoice_ref, fbr_invoice_number, source, invoice_date
		from `tabDI Reported Invoice` where upper(trim(invoice_ref)) = %s limit 1""",
		(key,),
		as_dict=True,
	) if frappe.db.table_exists("DI Reported Invoice") else []
	if ext:
		e = ext[0]
		return _("Invoice Ref {0} was already reported to FBR through {1}{2}").format(
			ref, e.source or _("another system"), _(" (FBR No. {0})").format(e.fbr_invoice_number) if e.fbr_invoice_number else ""
		)
	return None


def _item_signature(doc):
	return sorted((d.item_code, round(flt(d.qty), 3), round(flt(d.net_amount), 2)) for d in doc.get("items") or [])


def same_sale_conflict(doc):
	"""Another submitted invoice: same customer, same date, same grand total, same items."""
	cands = frappe.get_all(
		"Sales Invoice",
		filters={
			"company": doc.company,
			"customer": doc.customer,
			"posting_date": doc.posting_date,
			"docstatus": 1,
			"is_return": 0,
			"name": ["!=", doc.name or ""],
		},
		fields=["name", "grand_total", "po_no", "di_integration_id"],
	)
	sig = _item_signature(doc)
	for c in cands:
		if abs(flt(c.grand_total) - flt(doc.grand_total)) > 0.5:
			continue
		other = frappe.get_doc("Sales Invoice", c.name)
		if _item_signature(other) == sig:
			return c
	return None


def same_month_warning(doc):
	d = getdate(doc.posting_date)
	rows = frappe.get_all(
		"Sales Invoice",
		filters={
			"company": doc.company,
			"customer": doc.customer,
			"posting_date": ["between", [get_first_day(d), get_last_day(d)]],
			"docstatus": 1,
			"is_return": 0,
			"name": ["!=", doc.name or ""],
		},
		fields=["name", "grand_total", "posting_date", "po_no"],
	)
	return [r for r in rows if abs(flt(r.grand_total) - flt(doc.grand_total)) <= 0.5]


def validate_before_submit(doc, method=None):
	"""Sales Invoice validate hook; acts only when the invoice is being submitted."""
	if doc.docstatus != 1 or doc.get("_action") != "submit":
		return

	if not doc.get("is_pos") and not set(("DI Poster", "System Manager")) & set(frappe.get_roles()):
		try:
			from di.integrations.di_api import _get_settings

			settings = _get_settings(doc.company)
		except Exception:
			settings = None
		if settings and settings.auto_post_on_submit:
			frappe.throw(
				_("Submitting this invoice reports it to FBR. Only users with the DI Poster role may do this - save it as a draft and ask them to post it."),
				title=_("Not permitted to post to FBR"),
			)

	if doc.get("di_integration_id"):
		frappe.throw(_("This invoice already has FBR invoice number {0}; it cannot be reported again.").format(doc.di_integration_id))

	if doc.get("amended_from"):
		orig = frappe.db.get_value("Sales Invoice", doc.amended_from, ["di_integration_id"], as_dict=True)
		if orig and orig.di_integration_id:
			frappe.throw(
				_(
					"{0} was already reported to FBR as {1}. An amended copy would report the sale twice - "
					"issue a credit note / debit note instead."
				).format(doc.amended_from, orig.di_integration_id)
			)

	if not doc.get("is_return"):
		msg = ref_conflict(doc.get("po_no"), doc.company, exclude=doc.name)
		if msg:
			frappe.throw(msg, title=_("Duplicate invoice - not reported to FBR"))

		# Counter (POS) sales: walk-in customers often buy the same item twice a day.
		if not doc.get("is_pos") and REPEAT_OK not in (doc.get("remarks") or "").upper():
			c = same_sale_conflict(doc)
			if c:
				frappe.throw(
					_(
						"Invoice {0} to the same customer, same date, same items and same total is already submitted "
						"(Ref {1}{2}). If this really is a separate sale, add the words REPEAT OK in Remarks."
					).format(c.name, c.po_no or "-", _(", FBR No. {0}").format(c.di_integration_id) if c.di_integration_id else ""),
					title=_("Possible duplicate - not reported to FBR"),
				)

		similar = None if doc.get("is_pos") else same_month_warning(doc)
		if similar:
			frappe.msgprint(
				_("Note: same customer and same total this month on {0}. Check it is not the same sale.").format(
					", ".join(f"{r.name} ({r.posting_date})" for r in similar[:5])
				),
				indicator="orange",
				alert=True,
			)
