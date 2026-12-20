# ratpress v1.5

**PDF generation built for AI agents.**
One standalone Linux x86_64 binary. No browser. No JavaScript runtime. Zero shared-library dependencies. Compact declarative templates, built-in layout validation, atomic PDF output, and embedded TrueType font compression — written in **100% pure Rattle** (`core` + `alloc`, zero `std`).

## Quick Start

### From the release ZIP

Extract the archive and run `./ratpress` directly (bundled OFL sans fonts live in `./fonts/` right beside the binary):

```bash
# Print the compact language reference (~950 tokens)
./ratpress spec

# Lint a document or JSON template (outputs structured JSON, exit 0 if clean)
./ratpress check examples/invoice_template.ratpress --data examples/atelier_solis.json --verify-totals

# Render a Base-14 Helvetica PDF
./ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json invoice_base14.pdf

# Render with bundled subsetted & compressed TrueType fonts (Open Sauce Sans, OFL 1.1)
./ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json --embed-font sans --verify-totals invoice_embed.pdf
```

### From source

If you build from source with `./tools/build.sh`, the binary is placed at `./bin/ratpress`:

```bash
./bin/ratpress render examples/invoice_template.ratpress --data examples/atelier_solis.json --embed-font sans --verify-totals invoice_embed.pdf
```

`ratpress lint` is accepted as an alias for `ratpress check`, and `-o <out.pdf>` is accepted as an optional alias for the positional output path in `ratpress render`.

## Docker (macOS / Windows / Linux)

ratpress ships as a static Linux x86_64 binary. On macOS (Intel or Apple Silicon) and Windows, run it in a tiny `FROM scratch` container (~3.7 MB). The image downloads the `v1.5.0` release zip and checks its SHA-256, so you don't need the Rattle compiler.

```bash
git clone https://github.com/RNGLILO02/ratpress && cd ratpress
docker build --platform linux/amd64 -t ratpress:1.5.0 .
docker run --rm --platform linux/amd64 -v "$PWD:/work" ratpress:1.5.0 \
  render examples/invoice_template.ratpress --data examples/atelier_solis.json \
  --embed-font sans --verify-totals -o /work/out.pdf
```

`--platform linux/amd64` is needed on Apple Silicon (Docker Desktop runs it through Rosetta/QEMU). On Windows PowerShell, use `-v "${PWD}:/work"`.

## Why ratpress

- **Standalone Static-PIE Binary:** Single Linux x86_64 executable (~1.7 MiB) with zero shared-library dependencies (verify with `ldd ./ratpress` / `readelf -d ./ratpress`), no browser, and no runtime dependencies.
- **Atomic, Safe Output:** `ratpress render` runs all parsing, layout, font loading, and lint checks before writing. Output is written to a sibling temporary file and atomically renamed into place only on success — a failed render exits non-zero and never creates, truncates, or overwrites an existing valid PDF.
- **Bundled OFL Fonts & Pure-Rattle Subsetting:** `font sans` or `--embed-font sans` automatically searches `<binary-dir>/fonts/`, `./fonts/`, `<binary-dir>/../fonts/`, and standard Linux system font directories, then strips unused glyphs (with full composite-glyph closure, GID remapping, Format 4 `cmap`, and `ABCDEF+` subset tag) and compresses `/FontFile2` with pure-Rattle FlateDecode. You can also pass any custom TTF via `--embed-font /path/to/font.ttf`.
- **Document & Deck Modes:** Auto-paginating `doc A4` / `doc letter` and fixed-canvas `deck 16:9` slides (including `slide cover`).
- **Polished Layout Components:** Headings (`kicker`, `h1`–`h3`), paragraphs, bullets, rounded status `badge` pills, aligned `kv` metadata grids, accent-aware highlighted `kpi` cards, horizontal `bar` charts, multi-column layouts (`columns 2..4`), `callout` cards, absolute `box` positioning, `divider`, and `spacer`.
- **Smart Tables & Opt-In Subtotal/Total Checks (`--verify-totals`):** Header fill, `>` right-alignment hints, numeric auto-alignment, zebra striping, wrapped cells, repeated headers across page breaks, and `subtotal` / `subtotal auto` / `total` summary rows. Pass `--verify-totals` to verify explicit `subtotal` and `total` rows against preceding line items and adjustments (full line-item `qty * unit_price` validation is planned for v1.3).
- **Pure-Rattle JSON Templates (`--data`):** `{{key}}`, dotted paths (`{{client.name}}`), and repeating `{{#each items}}...{{/each}}` blocks with strict missing-key diagnostics.
- **Deterministic Linter:** Reports `overflow`, `overlap`, `margin`, `contrast` (WCAG 2.1), `math_mismatch` (opt-in), `orphan`, `wrap_truncated`, and `syntax` issues as structured JSON with exact line numbers.

## Reproducible Benchmarks

Run the zero-dependency benchmark script on your own Linux machine:

```bash
python3 tools/bench.py --runs 15
# Optional: also compare against headless Chromium / WeasyPrint if installed
python3 tools/bench.py --runs 15 --compare
```

Reference measurements on Linux x86_64 (15 timed runs + 1 warmup, `examples/invoice_template.ratpress` + `examples/atelier_solis.json`, warm page cache):

| Mode | PDF Size | Median Wall Time | Peak RSS |
|---|---:|---:|---:|
| `ratpress` (Base-14 Helvetica) | ~10.4 KB | ~5 ms | ~12.6 MiB |
| `ratpress` (`--embed-font sans`, Open Sauce Sans) | ~23.1 KB | ~25 ms | ~12.6 MiB |

Performance and file-size ratios versus headless browser PDF engines depend on hardware, cold vs. warm startup, and document complexity; run `tools/bench.py --compare` on your target host to measure directly.

## Release Notes

- [v1.5 — `--root` sandbox, `/ToUnicode` CMap & Factur-X PDF/A-3b, Palette PNG, Vector QR V1–V40, wide `kv` polish](docs/v1.5.md)
- [v1.4 — General-purpose presets (`invoice`, `report`, `resume`, `letter`, `proposal`), JPEG/PNG images, vector QR, Factur-X PDF/A-3b, stdio MCP server](docs/v1.4.md)

## Building & Testing

```bash
# Build standalone binary -> bin/ratpress
./tools/build.sh

# Run unit & integration test suite
./tools/test.sh

# Run multi-threaded randomized fuzzer (3,600 cases)
python3 tools/fuzz_ratpress.py
```

## License

- `ratpress` engine and tools: **Apache License 2.0** (`Apache-2.0`, see [`LICENSE`](LICENSE)).
- Bundled `fonts/OpenSauceSans-Regular.ttf` and `fonts/OpenSauceSans-Bold.ttf`: **SIL Open Font License 1.1** (see [`fonts/OFL.txt`](fonts/OFL.txt)).
