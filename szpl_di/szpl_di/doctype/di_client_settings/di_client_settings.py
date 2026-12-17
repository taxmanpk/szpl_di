# Per-company szpl_di settings (see szpl_di/client_settings.py).
from frappe.model.document import Document

from szpl_di.client_settings import clear_cache


class DIClientSettings(Document):
	def on_update(self):
		clear_cache()
