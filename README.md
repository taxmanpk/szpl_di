# szpl_di

Add-on for the kodlyft **Digital Invoicing** app (`di`, v-1.4.0) on ERPNext 16.
Written for Solergy Zone (Private) Limited and, from 0.2.0, usable for any client:
one ERPNext site per client, settings per company.

It corrects how invoice lines are sent to FBR (PRAL DI API v1.12):

1. **ERPNext 16 tax details** – reads per-line tax from the `item_wise_tax_details`
   table (ERPNext 16) instead of the old `item_wise_tax_detail` JSON field, so the
   sales-tax rate, sales tax and further tax are no longer sent as 0.
2. **HS code / UoM / sale type** – filled on every invoice line from the Item when
   blank (server side, so API-created invoices are covered too).
3. **3rd Schedule goods** – sends the printed retail price and works out sales tax
   on it (STA s.3(2)(a)); other sale types send retail price 0.
4. **Discount** – tax-inclusive price-list differences are no longer sent as a
   discount (the line value already reflects the selling price).
5. **Returns** – debit-note lines are sent with positive values.
6. **Rate text** – 10%, 20% and 100% were sent as "1%", "2%" and "1%" by kodlyft's
   formatter; fixed (0.1.1).
7. **SRO lookup** – `szpl_di.sro_lookup.sro_lookup(rate=10)` (System Manager, read only)
   returns the FBR schedules and serial numbers for a reduced/special rate, using
   PRAL's documented parameters (kodlyft's SRO schedule sync gets HTTP 400).

## Per-client settings (0.2.0)

Open **DI Client Settings** and create one record per company. A company without a
record behaves exactly like SZPL (0.1.x).

| Setting | SZPL default | Use for |
|---|---|---|
| Price Lists Include Sales Tax | off | Retailers whose price list is the tax-inclusive printed price. Tax is taken out (price x 100 / (100 + rate)) before retail price and discount are reported. |
| 3rd Schedule Retail Price Sent As | Line total | Switch to Unit retail price if FBR sandbox scenario SN008 expects it. |
| Retail Price Field for Other Goods | Value excluding sales tax | Set to Zero if the client reports 0 for non-Third-Schedule lines. |
| Book 3rd Schedule Sales Tax on Retail Price | on | Turn off for clients with no Third Schedule goods. |
| Item Tax Template / Item Group by sale type | SZPL names (filled by the 0.2.0 patch where they exist) | Excel upload: defaults for new items. |

**Safety check:** szpl_di replaces kodlyft functions at runtime. If an installed
kodlyft version lacks any function szpl_di needs, submitting a Sales Invoice is
blocked (nothing is posted to FBR) until szpl_di is updated. A kodlyft version
other than 1.4.0 that still has them is patched, with a one-time entry in the
Error Log asking for a sandbox check.

## New client site

```bash
bench new-site client.example.com
bench --site client.example.com install-app erpnext
bench --site client.example.com install-app di
bench --site client.example.com install-app szpl_di
```
Then: kodlyft DI Settings (FBR token, sandbox first), DI Client Settings, HS code /
sale type on items, and one sandbox invoice per sale type before going live.

## Tests

`python -m pytest tests` runs the line-building logic without a bench (Frappe and
kodlyft are stubbed in `tests/conftest.py`).

The kodlyft app is not modified; this app replaces two functions of
`di.integrations.di_api` at the start of every request and background job.

## 0.2.0 (17 Dec 2026)
- Multi-client: new DocType DI Client Settings (per company); SZPL rules moved there.
- Tax-inclusive price lists supported.
- Kodlyft compatibility check blocks FBR posting if required functions are missing.
- Unit tests.

## 0.1.4 (16 Dec 2026)
- SZPL price lists are EXCLUSIVE of sales tax.
- 3rd Schedule goods: retail price = price-list price x qty; sales tax = retail price x rate,
  charged before any discount; valueSalesExcludingST = line value after discount;
  discount = price-list value - line value.
- New `before_validate` hook: adds an 'Actual' row on the Sales Tax account so ERPNext's
  books carry the same 3rd Schedule sales tax as reported to FBR.
