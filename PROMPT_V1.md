You are building v1 of `folio`, an agent-first PDF & 16:9 slide deck rendering engine written in **100% pure Anthropic Rattle (`.rt`)** in `/workspace/rattle-pdf`.

### CRITICAL RATTLE TOOLCHAIN RULES (READ CAREFULLY)
1. The project compiles with `FORGET_OS=1 ./tools/build.sh` (or `./tools/build.sh` when only `src/*.rt` changed).
2. Crates available: `core`, `global`, `alloc` (`alloc::vec::Vec`, `alloc::boxed::Box` — NO `alloc::string::String`, NO `std`!), `bump` (`bump::PerThread` as `#[global_allocator]`), and our tiny pure-Rattle `os` crate in `sys/src/lib.rt` (provides `open_read_cstr`, `open_write_cstr`, `read_chunk`, `write_all`, `write_stdout`, `write_stderr`, `close_fd`, `argv_count`, `argv_get`, `now_ns`).
3. Use `#![dialect(Rust)]` at the top of `src/main.rt`. Use `Vec<u8>` and `&[u8]` for all byte/string buffers. Use integer fixed-point math (e.g. `i32`/`i64` in centi-points where 100 = 1.00 pt, or integer pt) so there is zero floating-point formatting hassle.
4. **CRITICAL `stage0.sh` PERFORMANCE RULE**: In Rattle's `stage0.sh`, lowering time/memory grows with the **square** of a function's length, and functions with > 500 local variables are unchecked. Keep EVERY function short and modular (< 70 lines), split cleanly across submodules (`src/util.rt`, `src/metrics.rt`, `src/parser.rt`, `src/layout.rt`, `src/pdf.rt`, `src/spec.rt`, `src/main.rt`). Avoid huge match expressions or giant inline constant arrays inside generic functions (put lookup tables in small non-generic helper functions).
5. Do NOT use `std::*` anywhere. Every line of engine code must be 100% pure `.rt` Rattle.

### WHAT TO BUILD
1. **CLI (`bin/folio`):**
   - `folio spec` — prints the compact (~900-1,100 token) declarative `.folio` format spec for AI agents.
   - `folio check <input.folio>` — parses & lays out the file, runs the deterministic layout linter, prints compact JSON to stdout:
     `{"ok":true|false,"mode":"deck"|"doc","pages":N,"elements":M,"errors":[...],"warnings":[...],"time_ms":T}`
     Exits 0 if `errors` is empty, 1 if any error.
   - `folio render <input.folio> <output.pdf>` — parses, lays out, lints, writes a valid self-contained PDF 1.4 binary to `<output.pdf>`, and prints JSON stats including `bytes`, `pages`, `errors`, `warnings`, `time_ms`.

2. **Compact `.folio` Declarative Language:**
   - `doc A4` (595x842 pt) | `doc letter` (612x792 pt) | `deck 16:9` (960x540 pt)
   - `theme dark` | `theme light` | `theme slate` (curated, high-contrast executive color palettes: bg, fg, accent, muted, card, border)
   - Optional overrides: `bg #RRGGBB`, `fg #RRGGBB`, `accent #RRGGBB`, `muted #RRGGBB`, `card #RRGGBB`, `margin <pt>`
   - `header "Left" "Right"` and `footer "Left" "Right"` (supporting `{page}` and `{pages}` substitution)
   - `page` / `slide` / `slide cover` (starts a new page/slide; `slide cover` gives a bold executive hero layout with accent bar)
   - Elements:
     - `kicker "EYEBROW LABEL"` (small bold accent text)
     - `h1 "Title"`, `h2 "Subtitle"`, `h3 "Section"`
     - `p "Paragraph text..."` (word-wrapped using real Helvetica/Helvetica-Bold ASCII width metrics!)
     - `bullet "Item text..."` (colored bullet dot + hanging indent + word wrap)
     - `kpi "Label" "Value" "Subtext"` (consecutive `kpi` lines automatically flow horizontally into a crisp row of equal-width stat cards with top accent bar, muted label, large bold value, and subtext!)
     - `bar "Label" <int_value> "DisplayValue"` (consecutive `bar` lines automatically render a crisp horizontal bar chart with label column, subtle track, accent bar proportional to max value, and right-aligned value text!)
     - `table "H1|H2|H3"` + `row "c1|c2|c3"` (styled header row with accent/card fill, alternating row tint, borders, auto column widths, cell word-wrapping!)
     - `callout "Title" "Body text..."` (tinted card with thick left accent bar, bold title, wrapped body)
     - `columns` / `col` / `endcolumns` (clean 2-column layout with gutter, each column flowing its own elements)
     - `divider` and `spacer <pt>`
     - `box x=<pt> y=<pt> w=<pt> h=<pt> "Text"` (explicitly positioned box, useful for custom layouts and deterministic overlap/overflow tests)
     - Comments starting with `#` and blank lines ignored.

3. **Deterministic Layout Linter (Killer Feature):**
   Every placed element records its page/slide, source line, bounding box (x, y, w, h in pt), text color, and background color:
   - `overflow`: element extends past bottom content boundary or text exceeds fixed `box` height (reports exact `overflow_pt`, `page`, `line`, `message`).
   - `overlap`: two elements on the same page intersect by > 1 pt (reports exact `overlap_pt`, `page`, `line`, `other_line`, `message`).
   - `margin`: element extends outside canvas/margin bounds (reports `page`, `line`, `message`).
   - `contrast`: WCAG 2.1 contrast ratio < 4.5 (or < 3.0 for large text >= 18pt) computed via integer/lookup sRGB relative luminance (reports `ratio_x100`, `page`, `line`, `message`).
   - `orphan`: heading (`h1`/`h2`/`h3`) placed at the bottom of a page/slide with no content below it (warning).

4. **Direct PDF 1.4 Generator:**
   - Standard Type1 fonts (`/F1` Helvetica, `/F2` Helvetica-Bold, `/F3` Courier) with proper PDF string escaping (`(`, `)`, `\`) and WinAnsi/ASCII safety.
   - Crisp visual styling: full-bleed background fill, clean card fills & subtle 0.75pt borders, accent bars, chart bars, divider lines, header/footer rules, page/slide counters.
   - Valid PDF 1.4 structure with accurate byte-offset `xref`, `trailer`, `startxref`, `%%EOF`.

5. **Files to Create & Verify:**
   - `src/*.rt` (pure Rattle engine)
   - `SKILL.md` (drop-in AI agent skill for `folio`)
   - `examples/pitch_deck.folio` (5-slide dark executive investor pitch deck with cover, KPIs, bar chart, 2-column roadmap, and table)
   - `examples/financial_report.folio` (2-page light A4 executive financial brief with KPIs, table, callout, bar chart, and headers/footers)
   - `examples/bad_layout.folio` (intentional overlap, overflow, and low-contrast defects to test `folio check`)
   - `tools/test.sh` (automated test suite verifying: `folio spec`, `folio check` passes on clean examples, `folio check` fails with expected JSON defects on `bad_layout.folio`, `folio render` produces valid PDFs checked by `pdfinfo` and `pdftoppm -png -r 150` into `bench-renders/`, plus binary size & render timing).

### EXECUTION
Write all files, build with `./tools/build.sh` (use `FORGET_OS=1 ./tools/build.sh` on the first build since `sys/src/lib.rt` was updated), fix any Rattle compiler issues until `bin/folio` compiles cleanly with 0 stubs, and run `./tools/test.sh` until all tests pass!
