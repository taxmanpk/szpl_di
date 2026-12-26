"""Report each invoice to FBR at most once - POS (pos_fiscal) and Digital Invoicing (di_api).

kodlyft DI posts to FBR inside before_submit. If FBR accepts the invoice but the submit
then fails (stock, accounts, a lost connection, a timeout while FBR's reply is on its way),
ERPNext rolls everything back: the invoice stays a draft with no FBR number, and the next
"Complete Order" / Submit would report it a second time.

This module keeps a small record outside that rollback (committed at once, in the
Default Value table, keyed by the invoice name = POS USIN):

* szpl_fbr_done::<invoice>     FBR number of a reported invoice. A later submit of the same
                               invoice re-uses it and does NOT call FBR again.
* szpl_fbr_pending::<invoice>  set just before calling FBR; removed when FBR answers
                               (accepted or rejected). If the call ends with no clear answer
                               (timeout / connection dropped) it stays, and further attempts
                               are blocked until someone checks FBR (IRIS / POS portal) and
                               a System Manager records the result with mark_reported() or
                               clears it with clear_pending().

Duplicate Invoice Refs, re-submits of reported invoices and amendments are blocked
separately in szpl_di.duplicate_guard.
"""

import frappe
from frappe import _
from frappe.utils import cstr, now_datetime

DONE = "szpl_fbr_done::"
PENDING = "szpl_fbr_pending::"
LASTERR = "szpl_fbr_lasterr::"  # last FBR error text (kept even though the submit is rolled back)
UNCLEAR = (
	"timed out", "timeout", "connection aborted", "remotedisconnected", "connection reset",
	"max retries exceeded", "connection broken", "bad gateway", "gateway time", "service unavailable",
)


def _get(key):
	return cstr(frappe.db.get_global(key) or "").strip()


def _set(key, value):
	frappe.db.set_global(key, value)
	frappe.db.commit()  # survives a rollback of the submit


def _clear(key):
	# through the defaults API, so the cached value is cleared as well
	frappe.defaults.clear_default(key, parent="__global")
	frappe.db.commit()


def _apply_done(doc, fbr_no):
	doc.di_integration_id = fbr_no
	if doc.meta.has_field("is_di_posted"):
		doc.is_di_posted = 1
	if doc.meta.has_field("di_posting_datetime"):
		doc.di_posting_datetime = now_datetime()


def _guarded(original, doc, *args, **kwargs):
	if cstr(doc.get("di_integration_id")).strip():
		return original(doc, *args, **kwargs)  # kodlyft returns at once; nothing is sent
	name = doc.name
	done = _get(DONE + name)
	if done:
		_apply_done(doc, done)
		frappe.msgprint(
			_("Invoice {0} was already reported to FBR as {1}; it was not sent again.").format(name, done),
			indicator="green",
			alert=True,
		)
		return
	pending = _get(PENDING + name)
	if pending:
		frappe.throw(
			_(
				"An earlier attempt to report invoice {0} to FBR (at {1}) ended without a reply from FBR, "
				"so FBR may already have it. To avoid reporting it twice it cannot be sent again until "
				"this is checked on FBR's portal. Ask your System Manager / adviser."
			).format(name, pending),
			title=_("Possible duplicate - not sent to FBR"),
		)
	_set(PENDING + name, str(now_datetime()))
	try:
		result = original(doc, *args, **kwargs)
	except Exception as e:
		_set(LASTERR + name, "{0} | {1}: {2}".format(now_datetime(), type(e).__name__, cstr(e))[:900])
		if any(s in cstr(e).lower() for s in UNCLEAR):
			raise  # keep the pending marker: FBR may have received it
		_clear(PENDING + name)  # FBR answered with a rejection: safe to try again after fixing
		raise
	fbr_no = cstr(doc.get("di_integration_id")).strip()
	if fbr_no:
		_set(DONE + name, fbr_no)
	_clear(PENDING + name)
	return result


def apply_patch():
	try:
		from di.integrations import di_api, pos_fiscal
	except ImportError:
		return
	if not getattr(pos_fiscal, "_szpl_once", False):
		orig_pos = pos_fiscal.fiscalize_invoice
		pos_fiscal.fiscalize_invoice = lambda doc: _guarded(orig_pos, doc)
		pos_fiscal._szpl_once = True
	if not getattr(di_api, "_szpl_once", False):
		orig_di = di_api.post_invoice
		di_api.post_invoice = lambda doc, resync=False: _guarded(orig_di, doc, resync=resync)
		di_api._szpl_once = True


@frappe.whitelist()
def status(name):
	frappe.only_for(("System Manager", "DI Poster"))
	return {"done": _get(DONE + name), "pending": _get(PENDING + name), "last_error": _get(LASTERR + name)}


@frappe.whitelist()
def mark_reported(name, fbr_invoice_number):
	"""After checking FBR's portal: FBR has this invoice - record its number (next submit re-uses it)."""
	frappe.only_for("System Manager")
	fbr_invoice_number = cstr(fbr_invoice_number).strip()
	if not fbr_invoice_number:
		frappe.throw(_("FBR invoice number is required"))
	_set(DONE + name, fbr_invoice_number)
	_clear(PENDING + name)
	return fbr_invoice_number


@frappe.whitelist()
def clear_pending(name):
	"""After checking FBR's portal: FBR does NOT have this invoice - allow sending it again."""
	frappe.only_for("System Manager")
	_clear(PENDING + name)
	return True
