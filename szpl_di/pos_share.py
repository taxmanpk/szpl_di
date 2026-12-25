"""Print / WhatsApp a POS invoice from the till.

invoice_share() returns a PDF link that opens without login (Frappe "Document Share
Key", valid 90 days by default - System Settings > Document Share Key Expiry) plus a
ready WhatsApp message. Only submitted invoices the user may read can be shared.
"""

import re
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import flt, fmt_money, get_url


@frappe.whitelist()
def last_invoice():
	"""The user's latest submitted POS invoice (for the till's Print / WhatsApp buttons)."""
	rows = frappe.get_all(
		"Sales Invoice",
		filters={"is_pos": 1, "docstatus": 1, "owner": frappe.session.user},
		fields=["name"],
		order_by="creation desc",
		limit=1,
	)
	return rows[0].name if rows else None


def _print_format(doc):
	if doc.get("pos_profile"):
		pf = frappe.db.get_value("POS Profile", doc.pos_profile, "print_format")
		if pf:
			return pf
	return frappe.get_meta("Sales Invoice").default_print_format or "Standard"


def _mobile(doc):
	m = doc.get("contact_mobile") or frappe.db.get_value("Customer", doc.customer, "mobile_no") or ""
	digits = re.sub(r"\D", "", m)
	if digits.startswith("0") and len(digits) == 11:  # 03xx xxxxxxx -> 923xx xxxxxxx
		digits = "92" + digits[1:]
	return digits


@frappe.whitelist()
def invoice_share(name):
	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("read")
	if doc.docstatus != 1:
		frappe.throw(_("Only a completed (submitted) invoice can be shared"))
	key = doc.get_document_share_key()
	pf = _print_format(doc)
	pdf = get_url(
		"/api/method/frappe.utils.print_format.download_pdf?"
		+ urlencode({"doctype": doc.doctype, "name": doc.name, "format": pf, "key": key})
	)
	total = fmt_money(abs(flt(doc.rounded_total or doc.grand_total)), currency=doc.currency)
	kind = _("Sales return / credit note") if doc.is_return else _("Invoice")
	lines = [
		_("{0}").format(doc.company),
		_("{0} No: {1}").format(kind, doc.name),
		_("Date: {0}").format(frappe.utils.formatdate(doc.posting_date)),
		_("Total: {0}").format(total),
	]
	if doc.get("di_integration_id"):
		lines.append(_("FBR Invoice No: {0}").format(doc.di_integration_id))
	lines += [_("Download: {0}").format(pdf), _("Thank you for your purchase.")]
	return {
		"name": doc.name,
		"print_format": pf,
		"pdf_url": pdf,
		"mobile": _mobile(doc),
		"message": "\n".join(lines),
	}
