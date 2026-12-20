---
name: ratpress
description: Create polished PDF documents (A4/letter reports, invoices, briefs, memos) and 16:9 slide decks (pitch decks, board updates) from a compact declarative `.ratpress` text file, with opt-in embedded TrueType fonts, JSON template compilation (`--data`), and a deterministic layout linter that reports overflow, overlap, margin, contrast, orphan and truncation defects as JSON. Use whenever the user wants a PDF report, invoice, executive brief, one-pager, slide deck or presentation rendered to PDF.
---

# ratpress v1.2: agent-first PDF & slide deck engine

`ratpress` turns a small line-based `.ratpress` file into a self-contained PDF 1.4. It is a standalone single Linux x86_64 binary (`./ratpress` in release archives or `./bin/ratpress` when built from source — 100% pure Rattle, zero shared-library or browser/runtime dependencies). Default Base-14 Helvetica PDFs are ~10 KB (~5 ms); opt-in TrueType font embedding (`font sans` / `--embed-font sans`) uses the bundled OFL Open Sauce Sans fonts in `./fonts/` with pure-Rattle glyph subsetting + FlateDecode compression (~23 KB PDFs). `ratpress render` writes atomically and never creates or overwrites a PDF when validation fails.

## Workflow

1. Run `ratpress spec` once to get the full language reference (~950 tokens).
2. Write `name.ratpress` (or a reusable template with `{{key}}` and `{{#each items}}...{{/each}}`).
3. Run `ratpress check name.ratpress [--data data.json] [--embed-font sans] [--verify-totals]`. Fix every entry in `errors` at the `line` it names until `"ok":true`.
4. Run `ratpress render name.ratpress [--data data.json] [--embed-font sans] [--verify-totals] name.pdf`.
5. Optional: run `pdftoppm -png -r 150 name.pdf preview` and inspect the pages.

Exit codes are `0` when there are no errors, `1` when there are lint or syntax errors, and `2` for usage or I/O failures.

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
| `math_mismatch` | With `--verify-totals`, an explicit `subtotal` or `total` disagrees with the preceding line items/adjustments. |
| `syntax` | Unknown keyword, nested `columns`, missing `--data` key, bad color/number, or unterminated quote. |
