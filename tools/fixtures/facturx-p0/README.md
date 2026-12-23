# Factur-X P0 fixtures

Used by `tools/test_facturx_fixes.py`. All data is synthetic.

- `simple.json`: invoice data for `--preset invoice` (TEST-120, EUR, 120.00 including VAT).
- `control.xml`, `simple.xml`, `prepaid.xml`, `rounded.xml`: valid EN 16931 invoices for that
  data with 120.00, 100.00, 0.00 and 119.99 due.
- `bad-*.xml`, `good-numeric-entity.xml`: `control.xml` with one mutation each.

| File | Mutation |
| --- | --- |
| `bad-due-custom-no-data` | DuePayableAmount is 99.99 (rendered with no JSON data) |
| `bad-duplicate-attribute` | two `x` attributes on the root |
| `bad-raw-amp` | unescaped `&` in the item name |
| `bad-entity` | undefined entity `&bogus;` in the item name |
| `bad-wrong-root-ns` | `rsm` bound to `urn:wrong`, the expected URI in an unrelated attribute |
| `bad-rebound-ns` | `ram` rebound to `urn:wrong` on GrandTotalAmount |
| `bad-duplicate-due` | DuePayableAmount repeated with the same value |
| `bad-missing-currency`, `-number`, `-grand`, `-due` | that element removed |
| `good-numeric-entity` | first digit of the invoice number written as `&#49;` (valid) |
