# ratpress v1.1

An agent-first PDF & 16:9 slide deck engine written in **100% pure Rattle** (`core` + `alloc`, zero `std`, zero browser/runtime dependencies).

Single static Linux x86_64 binary (~1.4 MB) that compiles declarative `.ratpress` documents and JSON-templated layouts into self-contained PDF 1.4 files in a few milliseconds, with a built-in deterministic layout linter.

## Quick Start

```bash
# Print the compact language reference (~800 tokens)
./bin/ratpress spec

# Lint a document or JSON template (outputs structured JSON, exit 0 if clean)
./bin/ratpress check examples/invoice_template.ratpress --data examples/atelier_solis.json

# Render Base-14 Helvetica PDF (~8 KB, ~2-3 ms)
./bin/ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json invoice_base14.pdf

# Render with embedded TrueType fonts (~85 KB, ~5 ms)
./bin/ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json --embed-font sans invoice_embed.pdf
```

`ratpress lint` is also accepted as an alias for `ratpress check`.

## Features (v1.1)

- **Document & Deck Modes:** Auto-paginating `doc A4` / `doc letter` and fixed-canvas `deck 16:9` slides (including `slide cover`).
- **Layout Components:** Headings (`kicker`, `h1`–`h3`), paragraphs, bullets, status `badge` pills, aligned `kv` metadata grids, highlighted `kpi` cards, horizontal `bar` charts, multi-column layouts (`columns 2..4`), `callout` cards, absolute `box` positioning, `divider`, and `spacer`.
- **Smart Tables:** Header fill, `>` right-alignment hints, numeric auto-alignment, zebra striping, wrapped cells, repeated headers across page breaks, and `subtotal` / `subtotal auto` / `total` summary rows.
- **Opt-In Embedded TrueType Fonts:** `font sans`, `font "/path/to/font.ttf"`, or `--embed-font <path|sans>` (embeds `RatpressSans` / `RatpressSans-Bold`).
- **Pure-Rattle JSON Templates (`--data`):** `{{key}}`, dotted paths (`{{client.name}}`), and repeating `{{#each items}}...{{/each}}` blocks with strict missing-key diagnostics.
- **Deterministic Linter:** Detects `overflow`, `overlap`, `margin` (off-canvas), `contrast` (WCAG 2.1), `orphan`, `wrap_truncated`, and `syntax` issues as structured JSON with exact line numbers.

## Building & Testing

```bash
# Build static binary -> bin/ratpress
./tools/build.sh

# Run unit & integration test suite
./tools/test.sh

# Run multi-threaded randomized fuzzer (3,000+ cases)
python3 tools/fuzz_ratpress.py
```
