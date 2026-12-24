---
name: ratpress
description: Create polished PDF documents (invoices, reports, resumes, letters, proposals, briefs, memos) and 16:9 slide decks from structured JSON presets or a compact declarative `.ratpress` text file. Supports Factur-X / PDF/A-3b e-invoices with strict XML cross-validation, embedded TrueType fonts, JPEG/PNG images, vector QR codes, JSON templates (`--data`), a `--root` filesystem sandbox, a stdio MCP server, and a deterministic layout linter that reports overflow, overlap, margin, contrast, orphan and truncation defects as JSON. Use whenever the user wants a PDF invoice, Factur-X e-invoice, report, resume, letter, proposal, one-pager, slide deck or presentation rendered to PDF.
---

# ratpress v1.5.4: agent-first PDF & slide deck engine

`ratpress` turns structured JSON (built-in presets) or a small line-based `.ratpress` file into a self-contained PDF. It is a single static Linux x86_64 binary (`./ratpress` in release archives, `./bin/ratpress` when built from source — 100% pure Rattle, static-PIE, zero shared-library, browser or runtime dependencies). On macOS and Windows, run the same binary through the `FROM scratch` Docker image (see "Install & run"). Default Base-14 Helvetica PDFs are ~10 KB (~5 ms); `font sans` / `--embed-font sans` embeds a subset of the bundled OFL Open Sauce Sans fonts in `./fonts/` (~23 KB PDFs). `ratpress render` validates everything first, writes atomically, and never creates or overwrites a PDF when validation fails.

## Pick a path

| Goal | Command |
|---|---|
| Standard business document from JSON | `ratpress render --preset invoice\|report\|resume\|letter\|proposal --data data.json --embed-font sans out.pdf` |
| Custom layout or slide deck | Write `name.ratpress`, then `ratpress check` and `ratpress render` (workflow below) |
| Recurring document from one template | `ratpress render template.ratpress --data data.json out.pdf` |
| Factur-X e-invoice (PDF/A-3b) | Add `--attach-xml invoice.xml --facturx` to an invoice render |
| Many documents in one process | `ratpress batch` (NDJSON requests on stdin) or `ratpress mcp` |

## Presets (`--preset <name> --data data.json`)

No markup needed: pass JSON and get a finished document. `ratpress mcp` → `list_presets` returns the catalog.

| Preset | Use for | Main JSON fields |
|---|---|---|
| `invoice` | Invoices and credit notes | `invoice_number` (or `invoice.number` / `number`), `currency`, `issued`, `due`, `terms`, `from` / `issuer.{name,legal}`, `to` / `client.{name,contact,address,tax_id}`, `items[].{description,qty,unit_price,vat_rate,discount_pct,total}`, `vat_rate` / `tax_pct`, `discount_pct`, `payment.{bank,iban,bic,reference,note}`, `logo`, `qr`, `kind: "credit_note"` |
| `report` | Executive / technical reports | `title`, `subtitle`, `author`, `date`, `summary`, `kpis[]`, `sections[].{heading,body,bullets[],callout,table}`, `logo`, `qr` |
| `resume` | CVs | `name`, `role`, `contact.{...}`, `summary`, `experience[]`, `projects[]`, `education[]`, `skills[]`, `photo`, `qr` |
| `letter` | Formal letters | `sender`, `recipient`, `place`, `date`, `subject`, `reference`, `salutation`, `paragraphs[]`, `closing`, `signature_name` |
| `proposal` | Client proposals / SOWs | `title`, `client`, `prepared_by`, `executive_summary`, `objectives[]`, `deliverables[]`, `timeline[]`, `investment_summary`, `next_steps[]` |

### Strict invoice math

The `invoice` preset computes every amount itself in integer cents (half-away-from-zero rounding, 0-cent tolerance): line totals (`qty * unit_price`), line and invoice `discount_pct`, VAT per rate, and the Total TTC. It refuses to render (exit 1, `math_mismatch`) when:

- an item has no `qty`, or an invalid / ambiguous `qty` or `unit_price` (pass `--locale fr` or `--locale en` for amounts like `1.234`);
- a supplied `items[].total`, `totals.ht`, `totals.vat` or `totals.ttc` disagrees with the computed value;
- `items` is empty, currencies are mixed, a `discount_pct` is outside 0–100, or the ambiguous `discount` field is used.

If no VAT rate is given (`vat_rate` / `tax_pct`, or per item), 20% is applied; pass `"vat_rate": "0"` for no VAT.

## Factur-X / PDF/A-3b (`--attach-xml <file> --facturx`)

```bash
ratpress render --preset invoice --data invoice.json --attach-xml factur-x.xml --facturx invoice.pdf
```

Embeds the XML as `factur-x.xml` in a PDF/A-3b file (embedded fonts with `/ToUnicode`, XMP metadata, output intent). `--facturx` turns on `--embed-font sans` when no font is given. Before anything is written, ratpress checks:

1. **XML** — UTF-8 (valid bytes, and no other `encoding` declared) and well-formed XML 1.0 (including the XML declaration, allowed characters, names, unique attributes, defined entities and valid character references; no DTD), every namespace prefix declared, the root and `rsm:` sections in the CII namespace and the `ram:` elements in theirs. Any prefix, or none, works as long as it is bound to the right URI.
2. **CII structure** — `ExchangedDocumentContext` with a known Factur-X guideline ID, `ExchangedDocument`, `SupplyChainTradeTransaction`, `ApplicableHeaderTradeSettlement` and one header monetary summation.
3. **Core fields** — `ExchangedDocument/ID`, `InvoiceCurrencyCode`, `GrandTotalAmount` and `DuePayableAmount` appear exactly once (they are mandatory in all five profiles, MINIMUM included); `TotalPrepaidAmount` and `RoundingAmount` at most once.
4. **Amount due** — `DuePayableAmount` = `GrandTotalAmount` - `TotalPrepaidAmount` + `RoundingAmount` (BR-CO-16; absent terms count as 0). Checked on every `--facturx` render, with or without `--data`.
5. **Total** — `GrandTotalAmount` equals the invoice's Total TTC to the cent.
6. **Invoice number** — `ExchangedDocument/ID` equals the data's `invoice.number` / `invoice_number` / `number` exactly (after trimming).
7. **Currency** — `InvoiceCurrencyCode` is a three-letter code and equals the data's `currency` as an ISO code, case-insensitively (`€` → `EUR`, `$` → `USD`, `£` → `GBP`). Amounts of the invoice in the data (`total`, `amount`, `subtotal`, `amount_due`, ... at the root and in `invoice`, `totals`, `summary`, `amounts`, `payment`, `items`, `lines`, `taxes` and similar parts of the invoice, at any depth, plus a `currency` in those parts) may be plain numbers or name that same currency; `"€120.00"` with a USD XML is an error, and so is `"HK$120.00"` with a CAD XML (`US$`, `C$`, `A$`, `NZ$`, `HK$`, `S$`, `MX$`, `R$`, ... mean their own currency; an unknown sign before `$` is refused). Other objects are not checked, nor are those inside the invoice whose key names another currency, invoice or party, so put amounts in a second currency or of other invoices under a key of their own, such as `vat_eur`, `accounting_eur` or `previous_invoices`. ISO codes count in upper case, or next to the number in any case; `"USD 120.00 (all taxes included)"` is fine.

The comparisons in 6 and 7 run only when the data has the value; blank values, booleans and `null` count as absent, and the next alias is used. On a failure the command exits non-zero (2 for an unreadable, malformed or structurally invalid XML, 1 for checks 3–7) with the reason in `errors`, writes no PDF, and leaves an existing output file untouched.

**Shown from the XML (`--preset invoice`).** Amounts are printed in the XML's `InvoiceCurrencyCode`: with `€`, `$` or `£`, otherwise with the ISO code (`CAD 120.00`). When the data has no invoice number, the PDF shows `ExchangedDocument/ID`. A price written with another currency's symbol is an error.

**Payments (`--preset invoice`).** Prepayment, rounding and amount due are read from the XML, not from the JSON. When they make the amount due differ from the total, the PDF shows `Total (TTC)` and `Amount Due` separately, with `Already Paid` and `Rounding` rows. The status defaults to `PAID` when nothing is due; a blank `status` counts as absent. An explicit `status` that contradicts the XML (`UNPAID` with nothing due, `PAID` with an amount due) is an error, whatever its case, accents, whitespace or punctuation, also between letters (`P A I D`). English and French claims are recognised inside longer texts (`PAID IN FULL (100%)`, `Réglée le 12/12`, `UNPAID (OVERDUE)`, `Reste à payer`); negated and partial ones (`NOT YET PAID`, `Non réglée`, `PARTIALLY PAID`, `PAID (50% OF TOTAL)`, `NO PAYMENT RECEIVED`) mean that an amount is due, a zero balance or full receipt (`BALANCE DUE: €0.00`, `Rien à régler`, `PAYMENT RECEIVED IN FULL`) means that nothing is, and a status that claims both is refused. `DRAFT`, `PENDING`, `PAYMENT PENDING`, `EN ATTENTE DE PAIEMENT`, `PAYMENT RECEIVED` (possibly a partial one) or `DEPOSIT PAID` claim nothing about the amount due.

**Limits.** ratpress checks well-formedness, namespace bindings, core mandatory fields, single-occurrence totals, the internal BR-CO-16 arithmetic, PDF/XML consistency and the PDF/A-3b structure it writes. Full XSD and Schematron validation is out of scope: run it in your CI. In particular, elements are not checked against the declared profile. The MINIMUM schema has no prepaid or rounding element, so a valid MINIMUM XML whose amount due differs from its total is refused by check 4 (use BASIC WL or higher); one that carries `TotalPrepaidAmount` anyway is accepted when the amounts add up, although it is not schema-valid. An EXTENDED XML whose amount due includes third-party charges (`SpecifiedFinancialAdjustment`) is refused too. The text of a custom template is not read back, so make sure it shows the right amount due.

**Custom templates are checked too.** With `ratpress render template.ratpress --data data.json --attach-xml x.xml --facturx` (or MCP `render_document` with `data`), checks 5–7 also run when the data has an `items` array, `total` / `grand_total`, an invoice number, or `currency`. With `items`, the expected total is computed by the invoice math rules above (so the items must follow the invoice item shape, and an explicit `total` must agree with them); with `total` / `grand_total` and no `items`, that value is compared directly. Data without any of these fields is not compared, except for the currency of its amounts (check 7); checks 1–4 always run.

## `.ratpress` workflow

1. Run `ratpress spec` once to get the language reference (~950 tokens).
2. Write `name.ratpress` (or a reusable template with `{{key}}` and `{{#each items}}...{{/each}}`).
3. Run `ratpress check name.ratpress [--data data.json] [--embed-font sans] [--verify-totals]`. Fix every entry in `errors` at the `line` it names until `"ok":true`.
4. Run `ratpress render name.ratpress [--data data.json] [--embed-font sans] [--verify-totals] name.pdf` (`-o name.pdf` also works).
5. Optional: run `pdftoppm -png -r 150 name.pdf preview` and inspect the pages.

Exit codes are `0` when there are no errors, `1` when there are lint, syntax, math or Factur-X cross-check errors, and `2` for usage or I/O failures (including an invalid Factur-X XML file). Size/speed modes: `--auto` (default), `--compact`, `--fast`.

Reports include `font`: the path of the TrueType file that was loaded, or `"base14"`.

## Characters

Text must fit Windows-1252 (Western European letters, `€`, `£`, dashes, curly quotes). Anything else (`Łukasz`, `Černý`, Cyrillic, CJK, emoji) is an `unsupported_char` error with its `codepoint`, `field` and `line`, and no PDF is written. Embedding a font does not change this. Do not silently transliterate names: ask the user which spelling to use. QR payloads and file paths may contain any character.

## Sandbox (`--root <dir>`)

`--root <dir>` (on `render`, `check`, `batch`, `mcp`) confines every path a document or request names — input, `--data`, images, `--attach-xml`, output — to that directory. Absolute paths outside it, `..`, symlinks, FIFOs and devices are refused. It is **required** for `mcp`; pass it as well whenever you render untrusted input.

## MCP server & batch mode

`ratpress mcp --root <dir> [--embed-font sans]` is a stdio JSON-RPC 2.0 MCP server (`serverInfo.version` `1.5.4`) with four tools:

| Tool | Purpose |
|---|---|
| `render_document` | `.ratpress` `source` (+ optional `data`) → PDF at `output_path`. |
| `render_preset` | `preset` + `data` → PDF at `output_path`. |
| `validate_document` | Dry-run lint of `source` or `preset` + `data`; writes nothing. `check_document` is accepted as an alias. |
| `list_presets` | Preset catalog. |

**Breaking change in v1.5.2:** `ratpress mcp` (or `ratpress --mcp`) without `--root <dir>` prints an error to stderr and exits 2. Migration: start it with `ratpress mcp --root /path/to/workdir`. All client paths must be inside that directory; relative paths are resolved against it.

Render tools accept `embed_font`, `locale`, `verify_totals`, `mode`, `attach_xml` and `facturx`, and apply the same Factur-X checks as the CLI. Without `facturx`, the `attach_xml` file name must be printable ASCII. `ratpress batch` reads one JSON request per line (`preset` + `data`, or `input` / `source`, plus `output`) and prints one JSON result per line.

## Images & QR codes

- `image "logo.png" [width_pt] [left|center|right]` — PNG (grayscale, RGB, RGBA, palette; 1–8 bit) and JPEG (baseline and progressive, gray / YCbCr / CMYK). Files are fully validated (signatures, chunk CRCs, sizes, decoded-size budget); a corrupt or truncated image is an error and no PDF is written.
- `qr "payload" [size_pt] [left|center|right]` — vector QR code, versions 1–40, ECC level M (up to 2,331 bytes).

## Install & run

- **Linux x86_64:** unzip the release from `https://github.com/ahmadyahya-fr/ratpress/releases` and run `./ratpress`. Check it is static with `readelf -d ./ratpress` (no `NEEDED` entries).
- **macOS / Windows / other:** `git clone https://github.com/ahmadyahya-fr/ratpress && cd ratpress && docker build --platform linux/amd64 -t ratpress:1.5.4 .`, then `docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" -v "$PWD:/work" ratpress:1.5.4 render ... -o /work/out.pdf`. The image runs as uid 65534 by default, so on Linux keep `--user` (or mount a directory that uid can write).

## Elements at a glance

| Line | Result |
|---|---|
| `doc A4` · `doc letter` · `deck 16:9` | Page format. Docs paginate automatically. Decks never auto-break. |
| `theme dark\|light\|slate` | Curated high-contrast palette. Override with `bg/fg/accent/muted/card/border #RRGGBB`. |
| `font sans` · `font "/path/f.ttf"` | Opt-in embedded TrueType font (also via CLI `--embed-font <path\|sans>`). |
| `margin 48` · `header "L" "R"` · `footer "L" "R"` | `{page}` and `{pages}` are substituted. |
| `page` · `slide` · `slide cover` | New page. `cover` gives a hero layout with an accent bar. |
| `kicker` `h1` `h2` `h3` `p` `bullet` | Text, word-wrapped with real font metrics. |
| `badge "UNPAID" [tone]` | Semantic status pill (`danger\|success\|warn\|accent\|neutral`). Consecutive badges form a row. |
| `kv "Label" "Value"` | Consecutive `kv` lines render as an aligned 2-column metadata grid with hairlines. |
| `kpi "L" "V" "Sub" [tone]` ×N | Equal stat cards. Optional 4th tone (`accent\|highlight\|danger\|success\|warn\|neutral`) highlights key metrics. |
| `bar "Label" 42 "42%"` ×N | Horizontal bar chart scaled to the max value. |
| `table "A\|>B"` + `row "a\|b"` | Header fill (`>` forces right-align), zebra rows, wrapped cells, numeric right-alignment, repeated headers. |
| `subtotal` / `total` | Summary rows under a table: `subtotal "VAT|€2,280"`, `subtotal auto "Subtotal"`, `total "Total Due|€13,680"`. |
| `callout "Title" "Body"` | Tinted card with a left accent bar. |
| `image "f.png" [w] [align]` · `qr "payload" [size] [align]` | Embedded PNG/JPEG image, or a vector QR code. |
| `columns [2-4]` / `col` / `endcolumns` | Side-by-side flows (nesting disallowed). |
| `divider` · `spacer 24` | Thin rule, or vertical space in pt. |
| `box x= y= w= h= "Text"` | Absolutely positioned card (pt from top-left). |

## JSON Templates (`--data`)

Reuse one `.ratpress` template across recurring invoices or reports with zero AI tokens:

```bash
ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json --embed-font sans invoice.pdf
```

- Scalar & nested lookup: `{{invoice.number}}`, `{{client.name}}`, `{{totals.ttc}}`
- Repeating blocks: `{{#each items}} ... {{description}} ... {{/each}}` (use `{{.}}` for scalar arrays)
- Missing keys report a structured `syntax` error instead of emitting raw `{{...}}` text.

## Linter & Defect Fixes

| Defect | Fix |
|---|---|
| `overflow` | Deck slide exceeds bottom margin or `box` text exceeds `h=`. Split slide, shorten text, or grow `h=`. |
| `overlap` | Two elements intersect by >1pt. Move or resize one by more than `overlap_pt`. |
| `margin` | Keep `x >= margin` and `x + w <= page width - margin`. Off-canvas is an error. |
| `contrast` | WCAG 2.1 ratio < 4.5:1 (or < 3:1 for >=18pt). Darken/lighten fg or bg. |
| `orphan` (warning) | Heading sits at page bottom with nothing below it. |
| `wrap_truncated` (warning) | A single text block exceeded 2,001 wrapped lines. Split into paragraphs. |
| `math_mismatch` | With `--verify-totals`, an explicit `subtotal` or `total` disagrees with the preceding line items/adjustments. Also: invoice preset arithmetic errors, and Factur-X XML amounts that are missing, repeated, inconsistent, or different from the invoice total. |
| `unsupported_char` | A character outside Windows-1252, or input that is not valid UTF-8. Replace the character named by `codepoint` in `field` / at `line`. |
| `syntax` | Unknown keyword, nested `columns`, missing `--data` key, bad color/number, unterminated quote, an unreadable or corrupt image, a Factur-X invoice number / currency that is missing, repeated or different from the invoice data, or an invoice status that contradicts the XML amount due. |
