---
name: folio
description: Create polished PDF documents (A4/letter reports, briefs, memos) and 16:9 slide decks (pitch decks, board updates) from a compact declarative `.folio` text file, with a deterministic layout linter that reports overflow, overlap, margin, contrast and orphan defects as JSON. Use whenever the user wants a PDF report, executive brief, one-pager, slide deck or presentation rendered to PDF.
---

# folio: agent-first PDF & slide deck engine

`folio` turns a small line-based `.folio` file into a self-contained PDF 1.4. It is a single static binary (`bin/folio`, written in pure Rattle) with no dependencies, fonts or network access. Renders take a few milliseconds, so check and re-render as often as you like.

## Workflow

1. Run `folio spec` once to get the full language reference (~800 tokens).
2. Write `name.folio`.
3. Run `folio check name.folio`. Fix every entry in `errors` at the `line` it names. Re-run until `"ok":true`.
4. Run `folio render name.folio name.pdf`.
5. Optional: run `pdftoppm -png -r 80 name.pdf preview` and look at the pages.

Exit codes are `0` when there are no errors, `1` when there are lint or syntax errors, and `2` for usage or I/O failures. `render` still writes the PDF when lint errors exist, so you can inspect the defect visually.

## Minimal deck

```
deck 16:9
theme dark
footer "Acme · Confidential" "{page} / {pages}"

slide cover
kicker "SERIES A"
h1 "Acme Robotics"
h2 "Autonomous warehouses, 10x cheaper"

slide
kicker "TRACTION"
h2 "Revenue is compounding"
kpi "ARR" "$4.2M" "+180% YoY"
kpi "Customers" "38" "+12 this quarter"
kpi "NRR" "142%" "Top quartile"
bar "Q1" 1.1 "$1.1M"
bar "Q2" 2.0 "$2.0M"
bar "Q3" 4.2 "$4.2M"
```

## Minimal report

```
doc A4
theme light
header "Meridian · Q4 Brief" "Board confidential"
footer "Group Finance" "Page {page} of {pages}"
kicker "QUARTERLY REPORT"
h1 "Q4 Executive Brief"
p "Revenue grew 14% on strong Services demand..."
table "Division|Revenue|Growth"
row "Services|€112.4M|+21.8%"
row "Manufacturing|€86.1M|+6.4%"
callout "Highlight" "Services crossed €100M for the first time."
```

## Elements at a glance

| Line | Result |
|---|---|
| `doc A4` · `doc letter` · `deck 16:9` | Page format. Docs paginate automatically. Decks never paginate on their own. |
| `theme dark\|light\|slate` | Curated high-contrast palette. Override with `bg/fg/accent/muted/card/border #RRGGBB`. |
| `margin 48` · `header "L" "R"` · `footer "L" "R"` | `{page}` and `{pages}` are substituted. |
| `page` · `slide` · `slide cover` | New page. `cover` gives a hero layout with an accent bar. |
| `kicker` `h1` `h2` `h3` `p` `bullet` | Text, word-wrapped with real Helvetica metrics. |
| `kpi "Label" "Value" "Sub"` ×N | One row of equal stat cards. A subtext starting with `+` or `-` is colored green or red. |
| `bar "Label" 42 "42%"` ×N | Horizontal bar chart scaled to the max value. |
| `table "A\|B\|C"` + `row "a\|b\|c"` | Header fill, zebra rows, wrapped cells, numeric columns right-aligned, header repeated on page breaks. |
| `callout "Title" "Body"` | Tinted card with a left accent bar. |
| `columns [2-4]` / `col` / `endcolumns` | Side-by-side flows. |
| `divider` · `spacer 24` | A rule, or vertical space in pt. |
| `box x= y= w= h= "Text"` | Absolutely positioned card (pt from top-left). It does not move the flow cursor. |

## Linter JSON

```json
{"ok":false,"mode":"deck","pages":2,"elements":11,
 "errors":[
  {"type":"overlap","page":1,"line":9,"other_line":8,"overlap_pt":70,"message":"..."},
  {"type":"overflow","page":1,"line":10,"overflow_pt":73.6,"message":"..."},
  {"type":"contrast","page":2,"line":15,"ratio_x100":167,"required_x100":450,"message":"..."}],
 "warnings":[{"type":"orphan","page":1,"line":6,"message":"..."}],
 "time_ms":0.93}
```

`render` adds `"output"` and `"bytes"` to this object. `time_ms` is the engine's CPU time, read from `/proc/self/schedstat`.

## Fixing defects

| Defect | Fix |
|---|---|
| `overflow` in a deck | The slide has too much content. Move items onto a new `slide`, shorten bullets, or use fewer KPI/bar lines. `overflow_pt` tells you how much space to free. |
| `overflow` on a box | Increase `h=` by at least `overflow_pt`, or shorten the text. |
| `overlap` | Two `box`es, or a box and flowed content, intersect. Move one by more than `overlap_pt`, or put flowed content after a `spacer`. |
| `margin` | Keep `x >= margin` and `x + w <= page width - margin`. Off-canvas placement is an error. |
| `contrast` | Restore the theme colors or pick a darker or lighter `fg`/`muted`. Body text needs a ratio of 4.5:1, and text of 18pt or more needs 3:1. |
| `orphan` (warning) | A heading sits at the bottom with nothing below it. Move it to the next page or slide, or add content after it. |
| `syntax` | Unknown keyword, a bad number or color, or a missing closing quote. Run `folio spec`. |

## Style guidance

- Decks: one idea per slide. Use a kicker, then an `h2` title, then a single visual (a KPI row, a bar chart, a table or two columns), then at most one sentence of `p`.
- Use at most 4 KPIs per row and about 6 bars per chart. Keep table rows short and put numbers in their own columns.
- Text is WinAnsi (Latin-1 plus `€ – — ‘ ’ “ ” • …`). Other Unicode characters render as `?`.
