# ratpress v1.2

An agent-first PDF & 16:9 slide deck engine written in **100% pure Rattle** (`core` + `alloc`, zero `std`, zero browser or runtime dependencies).

Standalone single Linux x86_64 binary (~1.7 MiB, zero shared-library dependencies — static-PIE ELF with an empty dynamic section) that compiles declarative `.ratpress` documents and JSON-templated layouts into self-contained PDF 1.4 files in a few milliseconds, with built-in TrueType font subsetting + FlateDecode compression and a deterministic layout linter.

## Quick Start

```bash
# Print the compact language reference (~830 tokens)
./bin/ratpress spec

# Lint a document or JSON template (outputs structured JSON, exit 0 if clean)
./bin/ratpress check examples/invoice_template.ratpress --data examples/atelier_solis.json --verify-totals

# Render Base-14 Helvetica PDF (~10 KB, ~1.5 ms)
./bin/ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json invoice_base14.pdf

# Render with built-in subsetted & compressed TrueType fonts (~23 KB, ~15-20 ms)
./bin/ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json --embed-font sans --verify-totals invoice_embed.pdf
```

`ratpress lint` is also accepted as an alias for `ratpress check`.

## Features (v1.2)

- **Built-In Pure-Rattle TTF Font Subsetting & FlateDecode:** `font sans`, `font "/path/to/font.ttf"`, or `--embed-font <path|sans>` automatically strips unused glyphs (with full composite-glyph closure, GID remapping, Format 4 `cmap`, and `ABCDEF+` subset tag) and compresses `/FontFile2` with pure-Rattle zlib/FlateDecode — shrinking a 760 KB–1.48 MB system font down to **~23–35 KB** total PDF size.
- **Document & Deck Modes:** Auto-paginating `doc A4` / `doc letter` and fixed-canvas `deck 16:9` slides (including `slide cover`).
- **Polished Layout Components:** Headings (`kicker`, `h1`–`h3`), paragraphs, bullets, rounded status `badge` pills, aligned `kv` metadata grids, accent-aware highlighted `kpi` cards with subtle rounded corners and soft borders, horizontal `bar` charts, multi-column layouts (`columns 2..4`), `callout` cards, absolute `box` positioning, `divider`, and `spacer`.
- **Smart Tables & Opt-In Financial Validation (`--verify-totals`):** Header fill, `>` right-alignment hints, numeric auto-alignment, zebra striping, wrapped cells, repeated headers across page breaks, and `subtotal` / `subtotal auto` / `total` summary rows. Pass `--verify-totals` on invoices to catch mismatched subtotals or totals as structured `math_mismatch` lint errors.
- **Pure-Rattle JSON Templates (`--data`):** `{{key}}`, dotted paths (`{{client.name}}`), and repeating `{{#each items}}...{{/each}}` blocks with strict missing-key diagnostics.
- **Deterministic Linter:** Detects `overflow`, `overlap`, `margin` (off-canvas), `contrast` (WCAG 2.1), `math_mismatch` (opt-in), `orphan`, `wrap_truncated`, and `syntax` issues as structured JSON with exact line numbers.

## Building & Testing

```bash
# Build standalone binary -> bin/ratpress
./tools/build.sh

# Run unit & integration test suite
./tools/test.sh

# Run multi-threaded randomized fuzzer (3,600+ cases)
python3 tools/fuzz_ratpress.py
```
