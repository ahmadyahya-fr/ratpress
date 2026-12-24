# ratpress v1.5.4

[![CI](https://github.com/ahmadyahya-fr/ratpress/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmadyahya-fr/ratpress/actions/workflows/ci.yml)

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

ratpress ships as a static Linux x86_64 binary. On macOS (Intel or Apple Silicon) and Windows, run it in a tiny `FROM scratch` container (~3.7 MB). The image downloads the `v1.5.4` release zip and checks its SHA-256, so you don't need the Rattle compiler.

```bash
git clone https://github.com/ahmadyahya-fr/ratpress && cd ratpress
docker build --platform linux/amd64 -t ratpress:1.5.4 .
docker run --rm --platform linux/amd64 --user "$(id -u):$(id -g)" -v "$PWD:/work" ratpress:1.5.4 \
  render examples/invoice_template.ratpress --data examples/atelier_solis.json \
  --embed-font sans --verify-totals -o /work/out.pdf
```

`--platform linux/amd64` is needed on Apple Silicon (Docker Desktop runs it through Rosetta/QEMU). On Windows PowerShell, use `-v "${PWD}:/work"` and drop the `--user` option.

The container runs as the unprivileged user `65534:65534`, not root. `/work` (the working directory) and `/out` inside the image are writable by it, but a bind mount keeps the ownership of the host directory. On a Linux host, pass `--user "$(id -u):$(id -g)"` as above, or mount a directory writable by uid 65534; otherwise the render fails with `cannot write output file`.

## MCP server

```bash
ratpress mcp --root /path/to/workdir --embed-font sans
```

> **Breaking change in v1.5.2: `--root <dir>` is required.** `ratpress mcp` (also accepted as `ratpress --mcp`) without `--root` now prints an error to stderr and exits with status 2 instead of starting with access to the whole filesystem.
>
> **Migration:** add `--root /path/to/workdir` to the command in your MCP client configuration. Every path a client names (`output_path`, `attach_xml`, images, fonts, including those inside preset `data`) must be inside that directory. Relative paths are resolved against it, and absolute paths outside it are refused. The bundled `sans` font and a font given with `--embed-font` on the server command line are loaded at startup and may live elsewhere; fonts are not searched for again after that.

```json
{"mcpServers": {"ratpress": {"command": "/path/to/ratpress", "args": ["mcp", "--root", "/path/to/workdir"]}}}
```

## Supported characters

Text is rendered in Windows-1252: Western European letters (`François`, `é`, `à`, `ü`), `€`, `£`, dashes and curly quotes. Any other character, such as the `Ł` of `Łukasz`, is an `unsupported_char` error in every mode (`render`, `check`, presets, `batch`, MCP). The report has `"ok":false`, the CLI exits with status 1, and no PDF is written:

```json
{"type":"unsupported_char","line":0,"field":"client.name","codepoint":"U+0141","message":"unsupported character '\u0141' (U+0141) in 'client.name': only Windows-1252 characters can be rendered"}
```

`field` is the JSON path for preset data and the keyword (`p`, `h1`, `row`...) for `.ratpress` source, where `line` gives the line. Preset data is checked as a whole, including fields the preset does not print, except the top-level `logo`, `photo` and `qr`. Embedding a TrueType font does not extend the character set. Three characters have a fixed equivalent instead of an error: `→` becomes `->`, `−` (U+2212) becomes `-`, and the narrow no-break space becomes a no-break space.

## Font reporting

Reports for `render`, `check`, `batch` and the MCP tools carry a `font` field once the document has been laid out: the path of the regular TrueType file that was loaded (for example `"./fonts/OpenSauceSans-Regular.ttf"`), or `"base14"` when no font is embedded. Errors raised earlier, such as an unreadable input file, have no `font` field.

## Why ratpress

- **Standalone Static-PIE Binary:** Single Linux x86_64 executable (~1.7 MiB) with zero shared-library dependencies (verify with `readelf -d ./ratpress`: no `NEEDED` entries), no browser, and no runtime dependencies.
- **Atomic, Safe Output:** `ratpress render` runs all parsing, layout, font loading, and lint checks before writing. Output is written to a sibling temporary file and atomically renamed into place only on success — a failed render exits non-zero and never creates, truncates, or overwrites an existing valid PDF.
- **Bundled OFL Fonts & Pure-Rattle Subsetting:** `font sans` or `--embed-font sans` automatically searches `<binary-dir>/fonts/`, `./fonts/`, `<binary-dir>/../fonts/`, and standard Linux system font directories, then strips unused glyphs (with full composite-glyph closure, GID remapping, Format 4 `cmap`, and `ABCDEF+` subset tag) and compresses `/FontFile2` with pure-Rattle FlateDecode. You can also pass any custom TTF via `--embed-font /path/to/font.ttf`.
- **Document & Deck Modes:** Auto-paginating `doc A4` / `doc letter` and fixed-canvas `deck 16:9` slides (including `slide cover`).
- **Polished Layout Components:** Headings (`kicker`, `h1`–`h3`), paragraphs, bullets, rounded status `badge` pills, aligned `kv` metadata grids, accent-aware highlighted `kpi` cards, horizontal `bar` charts, multi-column layouts (`columns 2..4`), `callout` cards, absolute `box` positioning, `divider`, and `spacer`.
- **Smart Tables & Opt-In Subtotal/Total Checks (`--verify-totals`):** Header fill, `>` right-alignment hints, numeric auto-alignment, zebra striping, wrapped cells, repeated headers across page breaks, and `subtotal` / `subtotal auto` / `total` summary rows. Pass `--verify-totals` to verify explicit `subtotal` and `total` rows against preceding line items and adjustments The `invoice` preset always computes line totals (`qty * unit_price`), discounts, per-rate VAT and the Total TTC itself with a 0-cent tolerance.
- **Pure-Rattle JSON Templates (`--data`):** `{{key}}`, dotted paths (`{{client.name}}`), and repeating `{{#each items}}...{{/each}}` blocks with strict missing-key diagnostics.
- **Factur-X PDF/A-3b with Strict Cross-Validation:** `--attach-xml invoice.xml --facturx` embeds a UN/CEFACT CII XML as `factur-x.xml`. The XML must be a well-formed UTF-8 `CrossIndustryInvoice` whose amount due adds up (`GrandTotalAmount - TotalPrepaidAmount + RoundingAmount`), and its `GrandTotalAmount`, `ExchangedDocument/ID` and `InvoiceCurrencyCode` must agree with the invoice data — for `--preset invoice` and for custom templates rendered with `--data` (also through the MCP server). The invoice preset prints prepayment, rounding, amount due and currency from the XML, and `PAID` when nothing is due. Any mismatch exits non-zero and writes no PDF. ratpress checks well-formedness, namespace bindings, core mandatory fields, single-occurrence totals, the internal BR-CO-16 arithmetic, PDF/XML consistency and the PDF/A-3b structure it writes. Full XSD and Schematron validation is out of scope: run it in your CI. Without `--facturx`, the XML is attached under its own file name, which must be printable ASCII.
- **Deterministic Linter:** Reports `overflow`, `overlap`, `margin`, `contrast` (WCAG 2.1), `math_mismatch` (opt-in), `orphan`, `wrap_truncated`, and `syntax` issues as structured JSON with exact line numbers.

## Reproducible Benchmarks

Run the zero-dependency benchmark script on your own Linux machine:

```bash
python3 tools/bench.py --runs 15
# Optional: also compare against headless Chromium / WeasyPrint if installed
python3 tools/bench.py --runs 15 --compare
```

`tools/bench.py` times the custom template (`examples/invoice_template.ratpress`) in Base-14 and `--embed-font sans` modes, and `--preset invoice` in Base-14, `--embed-font sans`, and `--embed-font sans --fast` modes, all on `examples/atelier_solis.json`.

Reference measurements for v1.5.1 on Linux x86_64 (15 timed runs + 1 warmup, warm page cache):

| Mode | PDF Size | Median Wall Time | Peak RSS |
|---|---:|---:|---:|
| template (Base-14 Helvetica) | ~4.3 KB | ~7 ms | ~13.8 MiB |
| template (`--embed-font sans`, Open Sauce Sans) | ~18.4 KB | ~19 ms | ~13.8 MiB |
| `--preset invoice` (Base-14 Helvetica) | ~4.3 KB | ~7 ms | ~13.8 MiB |
| `--preset invoice` (`--embed-font sans`) | ~18.4 KB | ~19 ms | ~13.8 MiB |
| `--preset invoice` (`--embed-font sans --fast`) | ~26.0 KB | ~9 ms | ~13.8 MiB |

Performance and file-size ratios versus headless browser PDF engines depend on hardware, cold vs. warm startup, and document complexity; run `tools/bench.py --compare` on your target host to measure directly.

## Release Notes

- **v1.5.4**: MCP `serverInfo.version` now reports `1.5.4` (the v1.5.3 release binary reported `1.5.2`); no other changes.
- **v1.5.2**
  - **Breaking:** `ratpress mcp` refuses to start without `--root <dir>` (see [MCP server](#mcp-server) for the migration).
  - **Breaking:** characters outside Windows-1252 are an `unsupported_char` error and no PDF is written. They used to be printed as `?`.
  - JSON reports include the loaded `font`.
  - The Docker image runs as `65534:65534`.
- **v1.5.1 highlights** — Factur-X cross-validation now covers the invoice number (`ExchangedDocument/ID`) and currency (`InvoiceCurrencyCode`, with `€`/`$`/`£` mapped to `EUR`/`USD`/`GBP`) as well as the totals, and applies to custom templates rendered with `--data` (CLI and MCP), not only `--preset invoice`. Also: strict CII structure validation, 1-page invoice pagination, hardened PNG/JPEG decoding (fuzzed under `qpdf --check`), strict invoice math, a `NOTICE` file, and MCP `serverInfo.version` `1.5.1`.
- [v1.5 — `--root` sandbox, `/ToUnicode` CMap & Factur-X PDF/A-3b, Palette PNG, Vector QR V1–V40, wide `kv` polish](docs/v1.5.md)
- [v1.4 — General-purpose presets (`invoice`, `report`, `resume`, `letter`, `proposal`), JPEG/PNG images, vector QR, Factur-X PDF/A-3b, stdio MCP server](docs/v1.4.md)

## Building & Testing

```bash
# Build standalone binary -> bin/ratpress
./tools/build.sh

# Run unit & integration test suites (test_v15.py needs qpdf, poppler-utils and Pillow)
./tools/test.sh
python3 tools/test_v14.py
python3 tools/test_v15.py
python3 tools/test_v152.py

# Run multi-threaded randomized fuzzer (3,600 cases)
python3 tools/fuzz_ratpress.py
```

## License

- `ratpress` engine and tools: **Apache License 2.0** (`Apache-2.0`, see [`LICENSE`](LICENSE)).
- Bundled `fonts/OpenSauceSans-Regular.ttf` and `fonts/OpenSauceSans-Bold.ttf`: **SIL Open Font License 1.1** (see [`fonts/OFL.txt`](fonts/OFL.txt)).
- Attribution for ratpress, the Rattle compiler and standard library (Copyright 2026 Anthropic PBC, Apache License 2.0) and the bundled fonts is in [`NOTICE`](NOTICE).
