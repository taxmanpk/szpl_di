# Invoices already reported to FBR outside this ERPNext (e.g. Pak Digital Zone).
# szpl_di.duplicate_guard refuses to report the same Invoice Ref again.
import frappe
from frappe.model.document import Document


class DIReportedInvoice(Document):
	def validate(self):
		self.invoice_ref = (self.invoice_ref or "").strip()
