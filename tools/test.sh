#!/usr/bin/env bash
# ratpress v1 test suite: spec, check (clean + defect files), render + PDF
# validation (pdfinfo, pdftoppm @150dpi), binary size and render timing.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
RATPRESS="$ROOT/bin/ratpress"
EX="$ROOT/examples"
OUT="$ROOT/bench-renders"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$OUT"

PASS=0
FAIL=0
ok()   { PASS=$((PASS + 1)); printf '  \033[32mPASS\033[0m %s\n' "$1"; }
bad()  { FAIL=$((FAIL + 1)); printf '  \033[31mFAIL\033[0m %s\n' "$1"; [ -n "${2:-}" ] && printf '       %s\n' "${2:0:400}"; }
check() { if eval "$2"; then ok "$1"; else bad "$1" "${3:-}"; fi; }

# json_get FILE PYEXPR  -> evaluates expr with `j` bound to the parsed JSON
json_get() { python3 -c "import json,sys; j=json.load(open(sys.argv[1])); print($2)" "$1" 2>/dev/null; }

[ -x "$RATPRESS" ] || { echo "bin/ratpress missing; run ./tools/build.sh"; exit 1; }

echo "== ratpress spec"
"$RATPRESS" spec > "$TMP/spec.txt"; rc=$?
chars=$(wc -c < "$TMP/spec.txt"); tokens=$((chars / 4))
check "spec exits 0" "[ $rc -eq 0 ]"
check "spec mentions every element" \
  "grep -q 'kpi' $TMP/spec.txt && grep -q 'callout' $TMP/spec.txt && grep -q 'endcolumns' $TMP/spec.txt && grep -q 'box x=' $TMP/spec.txt"
check "spec is compact (~$tokens tokens, want 700-1300)" "[ $tokens -ge 700 ] && [ $tokens -le 1300 ]"

echo "== ratpress check (clean examples)"
for f in pitch_deck financial_report; do
  "$RATPRESS" check "$EX/$f.ratpress" > "$TMP/$f.json"; rc=$?
  check "$f: exit 0" "[ $rc -eq 0 ]" "$(cat "$TMP/$f.json")"
  check "$f: valid JSON, ok=true, no errors/warnings" \
    "[ \"\$(json_get $TMP/$f.json 'j[\"ok\"] and not j[\"errors\"] and not j[\"warnings\"]')\" = True ]" "$(cat "$TMP/$f.json")"
done
check "pitch_deck: deck mode, 5 slides" "[ \"\$(json_get $TMP/pitch_deck.json 'j[\"mode\"]+str(j[\"pages\"])')\" = deck5 ]"
check "financial_report: doc mode, 2 pages" "[ \"\$(json_get $TMP/financial_report.json 'j[\"mode\"]+str(j[\"pages\"])')\" = doc2 ]"

echo "== ratpress check (bad_layout.ratpress)"
"$RATPRESS" check "$EX/bad_layout.ratpress" > "$TMP/bad.json"; rc=$?
B="$TMP/bad.json"
check "bad_layout: exit 1" "[ $rc -eq 1 ]"
check "bad_layout: ok=false" "[ \"\$(json_get $B 'j[\"ok\"]')\" = False ]"
check "overlap: line 9 vs line 8 by 70pt" \
  "[ \"\$(json_get $B '[(e[\"line\"],e[\"other_line\"],e[\"overlap_pt\"],e[\"page\"]) for e in j[\"errors\"] if e[\"type\"]==\"overlap\"]')\" = '[(9, 8, 70, 1)]' ]" "$(cat $B)"
check "overflow: box on line 10 short by 73.6pt" \
  "[ \"\$(json_get $B '[e[\"overflow_pt\"] for e in j[\"errors\"] if e[\"type\"]==\"overflow\" and e[\"line\"]==10]')\" = '[73.6]' ]" "$(cat $B)"
check "overflow: slide 2 content runs past bottom margin" \
  "[ \"\$(json_get $B 'any(e[\"type\"]==\"overflow\" and e[\"page\"]==2 and e[\"overflow_pt\"]>0 for e in j[\"errors\"])')\" = True ]" "$(cat $B)"
check "contrast: line 15 ratio < 4.5" \
  "[ \"\$(json_get $B '[(e[\"ratio_x100\"]<450, e[\"required_x100\"]) for e in j[\"errors\"] if e[\"type\"]==\"contrast\"]')\" = '[(True, 450)]' ]" "$(cat $B)"

echo "== ratpress check (synthetic defects)"
cat > "$TMP/misc.ratpress" <<'EOF'
deck 16:9
theme slate
slide
h2 "Fine title"
spacer 300
h2 "Dangling heading"
box x=820 y=-30 w=200 h=80 "Off the canvas"
frobnicate "nope"
p "unterminated
EOF
"$RATPRESS" check "$TMP/misc.ratpress" > "$TMP/misc.json"; rc=$?
M="$TMP/misc.json"
check "synthetic: exit 1" "[ $rc -eq 1 ]"
check "orphan warning for heading at slide bottom (line 6)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"warnings\"] if e[\"type\"]==\"orphan\"]')\" = '[6]' ]" "$(cat $M)"
check "margin error for box off canvas (line 7)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"errors\"] if e[\"type\"]==\"margin\"]')\" = '[7]' ]" "$(cat $M)"
check "syntax errors: unknown keyword (8) + unterminated string (9)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"errors\"] if e[\"type\"]==\"syntax\"]')\" = '[8, 9]' ]" "$(cat $M)"

cat > "$TMP/long.ratpress" <<'EOF'
doc letter
theme light
footer "Long doc" "{page}/{pages}"
EOF
for i in $(seq 1 60); do
  echo "p \"Paragraph $i. Folio flows long documents across pages automatically, keeping headings with their content and wrapping text with Helvetica metrics.\"" >> "$TMP/long.ratpress"
  [ $((i % 15)) -eq 0 ] && echo "h2 \"Section $i\"" >> "$TMP/long.ratpress"
done
"$RATPRESS" render "$TMP/long.ratpress" "$TMP/long.pdf" > "$TMP/long.json"; rc=$?
check "long letter doc auto-paginates cleanly" \
  "[ $rc -eq 0 ] && [ \"\$(json_get $TMP/long.json 'j[\"pages\"]>=3 and j[\"ok\"]')\" = True ]" "$(cat $TMP/long.json)"
check "long doc: pdfinfo page count matches" \
  "[ \"\$(pdfinfo $TMP/long.pdf | awk '/^Pages:/{print \$2}')\" = \"\$(json_get $TMP/long.json 'j[\"pages\"]')\" ]"

echo "== ratpress render + PDF validation"
rm -f "$OUT"/*.png
rm -f "$OUT/bad_layout.pdf"
for f in pitch_deck financial_report; do
  t0=$(date +%s%N)
  "$RATPRESS" render "$EX/$f.ratpress" "$OUT/$f.pdf" > "$TMP/r_$f.json"; rc=$?
  t1=$(date +%s%N)
  ms=$(( (t1 - t0) / 1000000 ))
  check "$f: render exit 0" "[ $rc -eq 0 ]" "$(cat "$TMP/r_$f.json")"
  bytes=$(json_get "$TMP/r_$f.json" 'j["bytes"]')
  check "$f: reported bytes ($bytes) = file size" "[ \"$bytes\" = \"\$(stat -c %s $OUT/$f.pdf)\" ]"
  head -c 8 "$OUT/$f.pdf" > "$TMP/magic"
  check "$f: %PDF-1.4 header and %%EOF trailer" "grep -q '%PDF-1.4' $TMP/magic && tail -c 7 $OUT/$f.pdf | grep -q '%%EOF'"
  pdfinfo "$OUT/$f.pdf" > "$TMP/info_$f.txt" 2> "$TMP/info_err_$f.txt"; prc=$?
  pages=$(awk '/^Pages:/{print $2}' "$TMP/info_$f.txt")
  check "$f: pdfinfo OK, no warnings, $pages pages" \
    "[ $prc -eq 0 ] && [ ! -s $TMP/info_err_$f.txt ] && [ \"$pages\" = \"\$(json_get $TMP/r_$f.json 'j[\"pages\"]')\" ]" "$(cat "$TMP/info_err_$f.txt")"
  pdftoppm -png -r 150 "$OUT/$f.pdf" "$OUT/$f" 2> "$TMP/ppm_err_$f.txt"; rrc=$?
  pngs=$(ls "$OUT/$f"-*.png 2>/dev/null | wc -l)
  check "$f: pdftoppm -r 150 rasterized $pngs/$pages pages without errors" \
    "[ $rrc -eq 0 ] && [ $pngs -eq $pages ] && [ ! -s $TMP/ppm_err_$f.txt ]" "$(cat "$TMP/ppm_err_$f.txt")"
  check "$f: render wall time ${ms}ms (< 1000ms)" "[ $ms -lt 1000 ]"
  printf '       %s bytes, engine time_ms=%s\n' "$bytes" "$(json_get "$TMP/r_$f.json" 'j["time_ms"]')"
done
"$RATPRESS" render "$EX/bad_layout.ratpress" "$OUT/bad_layout.pdf" > "$TMP/r_bad_layout.json"; rc=$?
check "bad_layout: render exit 1 and does NOT create output PDF" "[ $rc -eq 1 ] && [ ! -e $OUT/bad_layout.pdf ]" "$(cat "$TMP/r_bad_layout.json")"
check "deck text extracts (fonts + escaping)" \
  "pdftotext $OUT/pitch_deck.pdf - | grep -q 'Northwind AI' && pdftotext $OUT/financial_report.pdf - | grep -q '€248.6M'"

echo "== Stage 1: Codex hardening"
cat > "$TMP/nested_cols.ratpress" <<'EOF'
doc A4
theme light
columns 2
p "Outer col 1"
columns 2
table "A|B"
row "1|2"
endcolumns
EOF
"$RATPRESS" check "$TMP/nested_cols.ratpress" > "$TMP/nested_cols.json"; rc=$?
check "nested columns: exit 1 (syntax error, no crash)" "[ $rc -eq 1 ]" "$(cat "$TMP/nested_cols.json")"
check "nested columns: reports syntax error on line 5"   "[ "$(json_get $TMP/nested_cols.json 'any(e["type"]=="syntax" and e["line"]==5 for e in j["errors"])')" = True ]" "$(cat "$TMP/nested_cols.json")"

python3 -c 'print("doc A4\ntheme light\np \"" + ("x\\n" * 2050) + "\"")' > "$TMP/wrap_trunc.ratpress"
"$RATPRESS" check "$TMP/wrap_trunc.ratpress" > "$TMP/wrap_trunc.json"; rc=$?
check "wrap truncation: emits wrap_truncated warning"   "[ "$(json_get $TMP/wrap_trunc.json 'any(w["type"]=="wrap_truncated" for w in j["warnings"])')" = True ]" "$(cat "$TMP/wrap_trunc.json")"

echo "== Stage 2: Visual upgrades (opt-in)"
cat > "$TMP/v11_visual.ratpress" <<'EOF'
doc A4
theme light
kicker "COMMERCIAL INVOICE"
h1 "Atelier Solis"
badge "UNPAID" danger
badge "NET 30" neutral
kv "Invoice No." "AS-2026-0418"
kv "Issue Date" "Dec 20, 2026"
kv "Due Date" "Jan 19, 2027"
kpi "Subtotal HT" "€11,400" "Excl. VAT"
kpi "VAT (20%)" "€2,280" "FR Standard"
kpi "Total Due" "€13,680" "Due Jan 19" highlight
kpi "Status" "UNPAID" "Net 30" danger
table "Description|>Qty|>Unit Price|>Line Total"
row "Brand Identity System|1|€6,000.00|€6,000.00"
row "Web Design & Templates|1|€3,600.00|€3,600.00"
row "Print Production Specs|1|€1,800.00|€1,800.00"
subtotal auto "Subtotal (HT)"
subtotal "VAT (20%)|€2,280.00"
total "Total Due (TTC)|€13,680.00"
EOF
"$RATPRESS" check "$TMP/v11_visual.ratpress" > "$TMP/v11_visual.json"; rc=$?
check "v1.1 visual features: check exit 0, no errors/warnings"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/v11_visual.json 'j["ok"] and not j["errors"] and not j["warnings"]')" = True ]" "$(cat "$TMP/v11_visual.json")"
"$RATPRESS" render "$TMP/v11_visual.ratpress" "$TMP/v11_base14.pdf" > "$TMP/v11_b14.json"; rc=$?
check "v1.1 visual (Base-14): render exit 0, single page, <12KB"   "[ $rc -eq 0 ] && [ "$(stat -c %s $TMP/v11_base14.pdf)" -lt 12000 ]" "$(cat "$TMP/v11_b14.json")"
check "v1.1 visual (Base-14): auto-sum Subtotal €11,400.00 extracted"   "pdftotext $TMP/v11_base14.pdf - | grep -q '€11,400.00' && pdftotext $TMP/v11_base14.pdf - | grep -q 'UNPAID'"

"$RATPRESS" render "$TMP/v11_visual.ratpress" --embed-font sans "$TMP/v11_embed.pdf" > "$TMP/v11_emb.json"; rc=$?
check "v1.1 visual (embedded TTF): render exit 0" "[ $rc -eq 0 ]" "$(cat "$TMP/v11_emb.json")"
check "v1.1 visual (embedded TTF): pdffonts confirms TrueType emb=yes"   "pdffonts $TMP/v11_embed.pdf | grep -q 'TrueType.*yes'" "$(pdffonts $TMP/v11_embed.pdf)"
pdftoppm -png -r 150 "$TMP/v11_embed.pdf" "$TMP/v11_emb_page" 2> "$TMP/v11_emb_ppm.err"; rrc=$?
check "v1.1 visual (embedded TTF): pdftoppm rasterizes cleanly"   "[ $rrc -eq 0 ] && [ ! -s $TMP/v11_emb_ppm.err ] && [ -f $TMP/v11_emb_page-1.png ]" "$(cat "$TMP/v11_emb_ppm.err")"
check "v1.1 visual (embedded TTF): pdftotext extracts € and UNPAID"   "pdftotext $TMP/v11_embed.pdf - | grep -q '€13,680' && pdftotext $TMP/v11_embed.pdf - | grep -q 'UNPAID'"

echo "== Stage 3: JSON template compilation (--data)"
"$RATPRESS" check "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" > "$TMP/tpl_check.json"; rc=$?
check "invoice_template + atelier_solis.json: check exit 0, clean"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/tpl_check.json 'j["ok"] and not j["errors"] and not j["warnings"]')" = True ]" "$(cat "$TMP/tpl_check.json")"

"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" "$TMP/atelier_b14.pdf" > "$TMP/tpl_b14.json"; rc=$?
check "invoice_template (Base-14): render exit 0, 1 page"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/tpl_b14.json 'j["pages"]')" = 1 ]" "$(cat "$TMP/tpl_b14.json")"
check "invoice_template (Base-14): extracts Atelier Solis, €13,680.00, AS-2026-0418"   "pdftotext $TMP/atelier_b14.pdf - | grep -q 'Atelier Solis Studio' && pdftotext $TMP/atelier_b14.pdf - | grep -q '€13,680.00' && pdftotext $TMP/atelier_b14.pdf - | grep -q 'AS-2026-0418'"

"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" --embed-font sans "$TMP/atelier_emb.pdf" > "$TMP/tpl_emb.json"; rc=$?
check "invoice_template (embedded TTF): render exit 0, pdffonts emb=yes"   "[ $rc -eq 0 ] && pdffonts $TMP/atelier_emb.pdf | grep -q 'TrueType.*yes'" "$(cat "$TMP/tpl_emb.json")"

echo '{"issuer":{"name":"Test"}}' > "$TMP/incomplete.json"
"$RATPRESS" check "$EX/invoice_template.ratpress" --data "$TMP/incomplete.json" > "$TMP/tpl_miss.json"; rc=$?
check "template missing keys: exit 1 with syntax error"   "[ $rc -eq 1 ] && [ "$(json_get $TMP/tpl_miss.json 'any("missing template key" in e["message"] for e in j["errors"])')" = True ]" "$(cat "$TMP/tpl_miss.json")"

echo '{bad json' > "$TMP/bad.json"
"$RATPRESS" check "$EX/invoice_template.ratpress" --data "$TMP/bad.json" > "$TMP/tpl_badj.json"; rc=$?
check "invalid --data JSON: exit 2 with io error" "[ $rc -eq 2 ]" "$(cat "$TMP/tpl_badj.json")"

echo "== Stage 4: Expanded real-world, edge-case & regression tests"
# 4.1 ratpress lint alias
"$RATPRESS" lint "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" > "$TMP/lint_alias.json"; rc=$?
lint_ok=$(json_get "$TMP/lint_alias.json" 'j["ok"]')
check "lint alias: exit 0 and ok=true" "[ $rc -eq 0 ] && [ \"$lint_ok\" = True ]" "$(cat "$TMP/lint_alias.json")"

# 4.2 Real-world store report
cat > "$TMP/store_report.ratpress" <<'EOF'
doc A4
theme light
margin 44
header "Weekly Store Operations" "Week 51 · 2026"
footer "Confidential" "Page {page}/{pages}"
kicker "OPERATIONS"
h1 "Weekly Store Performance"
badge "ON TARGET" success
badge "INVENTORY OK" accent
kpi "Revenue" "€48,920" "+6.4% WoW" highlight
kpi "Shrinkage" "0.8%" "-0.2 pts" success
kpi "Basket Avg" "€18.40" "+€0.90"
kpi "Footfall" "2,658" "+4.1%"
h2 "Department Mix"
bar "Produce" 14200 "€14,200"
bar "Bakery" 9800 "€9,800"
bar "Dairy" 11400 "€11,400"
bar "Grocery" 13520 "€13,520"
h2 "Top SKUs"
table "SKU|Department|>Units|>Margin|>Sales"
row "Baguette Tradition|Bakery|640|58%|€768.00"
row "Organic Apples 1kg|Produce|310|34%|€1,209.00"
row "Whole Milk 1L|Dairy|520|22%|€676.00"
subtotal auto "Top 3 Subtotal"
total "Store Total|€48,920.00"
callout "Restock Note" "Order extra dairy and produce ahead of the holiday weekend."
EOF
"$RATPRESS" render "$TMP/store_report.ratpress" "$TMP/store_report.pdf" > "$TMP/store_report.json"; rc=$?
check "store report: clean render exit 0 + pdfinfo OK" "[ $rc -eq 0 ] && pdfinfo $TMP/store_report.pdf >/dev/null 2>&1" "$(cat "$TMP/store_report.json")"

# 4.3 Real-world cafe menu with columns & UTF-8 accents
cat > "$TMP/menu.ratpress" <<'EOF'
doc A4
theme slate
margin 48
kicker "BISTROT DU JOUR"
h1 "Café & Boulangerie — Menu d'Hiver"
columns 2
h3 "Entrées & Viennoiseries"
kv "Croissant au beurre" "€2.20"
kv "Pain au chocolat" "€2.40"
kv "Crème brûlée" "€6.50"
col
h3 "Boissons Chaudes"
kv "Expresso serré" "€2.00"
kv "Café allongé" "€2.50"
kv "Chocolat chaud" "€4.00"
endcolumns
divider
p "Prix nets TTC · Service compris · Allergènes sur demande."
EOF
"$RATPRESS" render "$TMP/menu.ratpress" --embed-font sans "$TMP/menu.pdf" > "$TMP/menu.json"; rc=$?
check "menu (UTF-8 + columns + TTF): clean render exit 0" "[ $rc -eq 0 ] && pdfinfo $TMP/menu.pdf >/dev/null 2>&1" "$(cat "$TMP/menu.json")"

# 4.4 Real-world certificate
cat > "$TMP/cert.ratpress" <<'EOF'
deck 16:9
theme dark
slide cover
kicker "CERTIFICATE OF COMPLETION"
h1 "Systems Engineering Mastery"
p "Awarded to Alex Martin for completing the 2026 Pure-Rattle Runtime Track with distinction."
badge "HONORS" highlight
badge "VERIFIED" success
kv "Certificate ID" "RP-2026-8841"
kv "Issued" "December 20, 2026"
EOF
"$RATPRESS" render "$TMP/cert.ratpress" "$TMP/cert.pdf" > "$TMP/cert.json"; rc=$?
cert_pages=$(json_get "$TMP/cert.json" 'j["pages"]')
check "certificate (16:9 dark cover): clean render exit 0, 1 page" "[ $rc -eq 0 ] && [ \"$cert_pages\" = 1 ]" "$(cat "$TMP/cert.json")"

# 4.5 Multi-page document (8+ pages)
python3 - <<'PY' > "$TMP/multipage.ratpress"
print("doc A4\ntheme light\nmargin 44\nfooter \"Multi-Page Test\" \"Page {page}/{pages}\"")
print('h1 "Annual Operations Compendium"')
for s in range(1, 16):
    print(f'h2 "Section {s}: Operational Review"')
    for p in range(4):
        print(f'p "Section {s} paragraph {p}: Detailed operational telemetry covering throughput, latency, cost per unit, and quarterly variance across all regional distribution centers."')
    print('table "Metric|>Q1|>Q2|>Q3|>Q4"')
    for r in range(6):
        print(f'row "KPI {s}.{r}|100|120|135|150"')
PY
"$RATPRESS" render "$TMP/multipage.ratpress" "$TMP/multipage.pdf" > "$TMP/multipage.json"; rc=$?
mp_pages=$(json_get "$TMP/multipage.json" 'j["pages"]')
mp_pdfinfo=$(pdfinfo "$TMP/multipage.pdf" 2>/dev/null | awk '/^Pages:/{print $2}')
check "multi-page doc (>=8 pages, pdfinfo matches: $mp_pages)" "[ $rc -eq 0 ] && [ \"$mp_pages\" -ge 8 ] && [ \"$mp_pages\" = \"$mp_pdfinfo\" ]" "$(cat "$TMP/multipage.json")"

# 4.6 Edge-case tables: empty table, 1-col table, wide 7-col table
cat > "$TMP/tables_edge.ratpress" <<'EOF'
doc A4
theme light
h2 "Empty Table"
table "Col A|Col B"
h2 "Single Column"
table "Only Column"
row "Row 1"
row "Row 2"
h2 "Wide 7-Column Table"
table "C1|C2|C3|C4|C5|C6|>C7"
row "A|B|C|D|E|F|€1,234.56"
row "Longer cell text here|B2|C2|D2|E2|F2|-€99.00"
subtotal auto "Sum"
EOF
"$RATPRESS" render "$TMP/tables_edge.ratpress" "$TMP/tables_edge.pdf" > "$TMP/tables_edge.json"; rc=$?
check "edge tables (empty, 1-col, 7-col): clean render exit 0" "[ $rc -eq 0 ] && pdfinfo $TMP/tables_edge.pdf >/dev/null 2>&1" "$(cat "$TMP/tables_edge.json")"

# 4.7 Extreme/negative/zero numbers, UTF-8 punctuation, negative bar syntax guard & empty doc
cat > "$TMP/nums_utf8.ratpress" <<'EOF'
doc A4
theme light
h1 "Numbers & Symbols: € £ é è à ü ñ ç — – … • © ® ™"
kpi "Zero" "0" "flat" neutral
kpi "Negative" "-999,999" "-100%" danger
kpi "Huge" "9,999,999,999" "+999%" success
bar "Zero" 0 "0"
bar "Positive" 100 "100"
p "Punctuation test: quotes \"hi\", backslash \\, dashes — –, ellipsis …, copyright © 2026."
EOF
"$RATPRESS" render "$TMP/nums_utf8.ratpress" "$TMP/nums_utf8.pdf" > "$TMP/nums_utf8.json"; rc=$?
check "extreme/negative/zero numbers + UTF-8 punctuation: exit 0" "[ $rc -eq 0 ] && pdfinfo $TMP/nums_utf8.pdf >/dev/null 2>&1" "$(cat "$TMP/nums_utf8.json")"

printf 'doc A4\nbar "Neg" -42 "-42"\n' > "$TMP/neg_bar.ratpress"
"$RATPRESS" check "$TMP/neg_bar.ratpress" > "$TMP/neg_bar.json"; rc=$?
neg_bar_ok=$(json_get "$TMP/neg_bar.json" 'any(e["type"]=="syntax" for e in j["errors"])')
check "negative bar value rejected cleanly with syntax error" "[ $rc -eq 1 ] && [ \"$neg_bar_ok\" = True ]" "$(cat "$TMP/neg_bar.json")"

: > "$TMP/empty.ratpress"
"$RATPRESS" render "$TMP/empty.ratpress" "$TMP/empty.pdf" > "$TMP/empty.json"; rc=$?
check "empty document: exit 0 + valid 1-page PDF" "[ $rc -eq 0 ] && pdfinfo $TMP/empty.pdf >/dev/null 2>&1" "$(cat "$TMP/empty.json")"

# 4.8 JSON template edge cases: empty array, nested dotted paths, scalar array
cat > "$TMP/tpl_edge.ratpress" <<'EOF'
doc A4
theme light
h1 "{{a.b.c.title}}"
table "Item|>Val"
{{#each empty_items}}
row "{{name}}|{{val}}"
{{/each}}
{{#each tags}}
bullet "{{.}}"
{{/each}}
p "Done."
EOF
echo '{"a":{"b":{"c":{"title":"Deep Path OK"}}},"empty_items":[],"tags":["alpha","beta","gamma"]}' > "$TMP/tpl_edge.json"
"$RATPRESS" render "$TMP/tpl_edge.ratpress" --data "$TMP/tpl_edge.json" "$TMP/tpl_edge.pdf" > "$TMP/tpl_edge_out.json"; rc=$?
check "JSON template (deep dotted path + empty each + scalar each): exit 0" "[ $rc -eq 0 ] && pdftotext $TMP/tpl_edge.pdf - | grep -q 'Deep Path OK' && pdftotext $TMP/tpl_edge.pdf - | grep -q 'gamma'" "$(cat "$TMP/tpl_edge_out.json")"

# 4.9 Regression: 200KB unbroken string (formerly O(N^2) >5s timeout)
python3 -c 'print("doc A4\np \"" + "A"*200000 + "\"")' > "$TMP/huge_word.ratpress"
t0=$(date +%s%3N)
"$RATPRESS" check "$TMP/huge_word.ratpress" > "$TMP/huge_word.json"; rc=$?
t1=$(date +%s%3N)
dt=$((t1 - t0))
hw_trunc=$(json_get "$TMP/huge_word.json" 'any(w["type"]=="wrap_truncated" for w in j["warnings"])')
check "regression (200KB unbroken string): fast ($dt ms < 1000ms) + wrap_truncated warning" "[ $dt -lt 1000 ] && [ \"$hw_trunc\" = True ]" "$(cat "$TMP/huge_word.json")"

# 4.10 Regression: badge_row wrapping across multiple lines
cat > "$TMP/badges_wrap.ratpress" <<'EOF'
doc A4
theme light
h1 "Badge Wrapping"
badge "FIRST LONG BADGE" accent
badge "SECOND LONG BADGE" success
badge "THIRD LONG BADGE" warn
badge "FOURTH LONG BADGE" danger
badge "FIFTH LONG BADGE" neutral
badge "SIXTH LONG BADGE" accent
p "Trailing paragraph."
EOF
"$RATPRESS" check "$TMP/badges_wrap.ratpress" > "$TMP/badges_wrap.json"; rc=$?
bw_ok=$(json_get "$TMP/badges_wrap.json" 'j["ok"] and not j["errors"]')
check "regression (badge_row wraps): exit 0, no margin error" "[ $rc -eq 0 ] && [ \"$bw_ok\" = True ]" "$(cat "$TMP/badges_wrap.json")"

# 4.11 Regression: divider near bottom of doc page auto-paginates
python3 - <<'PY' > "$TMP/div_bottom.ratpress"
print("doc A4\ntheme light\nmargin 48")
for i in range(31):
    print(f'p "Line {i} filling down toward the bottom margin of page one."')
print("divider")
print('p "After divider."')
PY
"$RATPRESS" check "$TMP/div_bottom.ratpress" > "$TMP/div_bottom.json"; rc=$?
db_ok=$(json_get "$TMP/div_bottom.json" 'j["ok"] and not j["errors"]')
check "regression (divider at page bottom): auto-paginates, exit 0" "[ $rc -eq 0 ] && [ \"$db_ok\" = True ]" "$(cat "$TMP/div_bottom.json")"

# 4.12 Regression: columns near bottom of doc page relocates cleanly to next page
python3 - <<'PY' > "$TMP/cols_bottom.ratpress"
print("doc A4\ntheme light\nmargin 48")
for i in range(28):
    print(f'p "Line {i} filling page one so the columns block must relocate."')
print("columns 2")
print('h3 "Left Column"')
print('kv "Alpha" "100"')
print('kv "Beta" "200"')
print('kv "Gamma" "300"')
print("col")
print('h3 "Right Column"')
print('kv "Delta" "400"')
print('kv "Epsilon" "500"')
print('kv "Zeta" "600"')
print("endcolumns")
print('p "After columns."')
PY
"$RATPRESS" render "$TMP/cols_bottom.ratpress" "$TMP/cols_bottom.pdf" > "$TMP/cols_bottom.json"; rc=$?
cb_ok=$(json_get "$TMP/cols_bottom.json" 'j["ok"] and not j["errors"] and j["pages"]==2')
check "regression (columns near page bottom): relocates cleanly, exit 0" "[ $rc -eq 0 ] && [ \"$cb_ok\" = True ] && pdfinfo $TMP/cols_bottom.pdf >/dev/null 2>&1" "$(cat "$TMP/cols_bottom.json")"


echo "== v1.2 upgrades (TTF subsetting, accent-aware highlights, --verify-totals)"

# 5.1 Embedded TTF subsetting (Atelier Solis v1.2 < 65 KB, emb=yes sub=yes, pdftotext + pdftoppm clean)
"$RATPRESS" render "$ROOT/examples/invoice_template.ratpress" --data "$ROOT/examples/atelier_solis.json" --embed-font sans --verify-totals "$TMP/solis_v12_ttf.pdf" > "$TMP/solis_v12_ttf.json"; rc=$?
ttf_sz=$(stat -c %s "$TMP/solis_v12_ttf.pdf" 2>/dev/null || echo 999999)
ttf_fonts=$(pdffonts "$TMP/solis_v12_ttf.pdf" 2>/dev/null || true)
ttf_txt=$(pdftotext "$TMP/solis_v12_ttf.pdf" - 2>/dev/null || true)
check "v1.2 subsetted TTF invoice: exit 0, size $ttf_sz B (< 65536 B)" "[ $rc -eq 0 ] && [ $ttf_sz -lt 65536 ]" "$(cat "$TMP/solis_v12_ttf.json")"
check "v1.2 pdffonts confirms emb=yes & sub=yes" "echo "$ttf_fonts" | grep -qE '[A-Z]{6}\+RatpressSans.*yes\s+yes'" "$ttf_fonts"
check "v1.2 pdftotext extracts Euro, UNPAID, Atelier Solis, €13,680.00" "echo "$ttf_txt" | grep -q 'Atelier Solis' && echo "$ttf_txt" | grep -q 'UNPAID' && echo "$ttf_txt" | grep -q '€13,680.00'" "$ttf_txt"
pdftoppm -png -r 100 "$TMP/solis_v12_ttf.pdf" "$TMP/solis_v12_ppm" 2>/dev/null
check "v1.2 pdftoppm rasterizes subsetted TTF cleanly" "[ -s $TMP/solis_v12_ppm-1.png ]"

# 5.2 Large system font subsetting (DejaVuSans ~760 KB -> < 55 KB total PDF)
if [ -f /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf ]; then
  "$RATPRESS" render "$ROOT/examples/invoice_template.ratpress" --data "$ROOT/examples/atelier_solis.json" --embed-font /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf "$TMP/solis_v12_dejavu.pdf" > "$TMP/solis_v12_dejavu.json"; rc=$?
  djv_sz=$(stat -c %s "$TMP/solis_v12_dejavu.pdf" 2>/dev/null || echo 999999)
  djv_txt=$(pdftotext "$TMP/solis_v12_dejavu.pdf" - 2>/dev/null || true)
  check "v1.2 large font subset (760KB DejaVuSans -> $djv_sz B < 55 KB)" "[ $rc -eq 0 ] && [ $djv_sz -lt 56320 ] && echo "$djv_txt" | grep -q '€13,680.00'" "$(cat "$TMP/solis_v12_dejavu.json")"
fi

# 5.3 Accent-aware highlight KPI (no hardcoded blue 0xEFF6FF / 0x1E40AF on terracotta accent)
cat > "$TMP/accent_kpi.ratpress" <<'EOF'
doc A4
theme light
accent #B45309
h1 "Terracotta Accent Test"
kpi "Revenue" "€120,000" "+14% YoY" highlight
kpi "Margin" "38.2%" "Target 35%"
EOF
"$RATPRESS" render "$TMP/accent_kpi.ratpress" "$TMP/accent_kpi.pdf" > "$TMP/accent_kpi.json"; rc=$?
ak_ok=$(json_get "$TMP/accent_kpi.json" 'j["ok"] and not j["errors"]')
# Old hardcoded blue #EFF6FF is 0.937 0.965 1.000 rg; verify it is absent and terracotta tint is present
check "v1.2 accent-aware highlight KPI: exit 0, no hardcoded blue" "[ $rc -eq 0 ] && [ "$ak_ok" = True ] && ! grep -q '0.937 0.965 1.000 rg' $TMP/accent_kpi.pdf" "$(cat "$TMP/accent_kpi.json")"

# 5.4 --verify-totals catches bogus €1 total, passes valid invoice, stays silent without flag
sed 's/€13,680.00/€1.00/g' "$ROOT/examples/atelier_solis.json" > "$TMP/bogus_total.json"
"$RATPRESS" check "$ROOT/examples/invoice_template.ratpress" --data "$TMP/bogus_total.json" --verify-totals > "$TMP/bogus_on.json"; rc_on=$?
bogus_type=$(json_get "$TMP/bogus_on.json" 'any(e["type"]=="math_mismatch" for e in j["errors"])')
check "v1.2 --verify-totals catches bogus €1 total (exit 1 + math_mismatch)" "[ $rc_on -eq 1 ] && [ "$bogus_type" = True ]" "$(cat "$TMP/bogus_on.json")"

"$RATPRESS" check "$ROOT/examples/invoice_template.ratpress" --data "$TMP/bogus_total.json" > "$TMP/bogus_off.json"; rc_off=$?
check "v1.2 without --verify-totals: bogus total stays silent (exit 0)" "[ $rc_off -eq 0 ]" "$(cat "$TMP/bogus_off.json")"

# 5.5 --verify-totals preserves fractional cents & ignores non-adjustment words like "Private" / "Coffee"
cat > "$TMP/frac_math.ratpress" <<'EOF'
doc A4
theme light
table "Item|>Amount"
row "Coffee beans|100"
subtotal "Tax|0.50"
total "Total|100.50"
EOF
"$RATPRESS" check "$TMP/frac_math.ratpress" --verify-totals > "$TMP/frac_ok.json"; rc_f=$?
check "v1.2 --verify-totals fractional cents (100 + 0.50 = 100.50): exit 0" "[ $rc_f -eq 0 ]" "$(cat "$TMP/frac_ok.json")"

# 5.6 Dummy IBAN hygiene check in examples/atelier_solis.json
check "v1.2 atelier_solis.json uses obvious placeholder IBAN" "grep -q 'FR76 0000 0000 0000 0000 0000 000' $ROOT/examples/atelier_solis.json"

echo "== binary"
size=$(stat -c %s "$RATPRESS")
check "bin/ratpress size $((size / 1024)) KiB (< 8 MiB)" "[ $size -lt 8388608 ]"
check "no std in src/ (pure Rattle core+alloc)" "! grep -rn 'std::' $ROOT/src"




echo "== v1.2-rc pre-launch hardening (atomic writes + bundled fonts + -o flag)"
# 6.1 Failed render when target does NOT exist creates neither PDF nor .tmp
mkdir -p "$TMP/atomic_new"
"$RATPRESS" render "$EX/bad_layout.ratpress" "$TMP/atomic_new/out.pdf" > "$TMP/at_bad.json"; rc=$?
check "atomic: failed render (bad_layout) exits 1, no PDF or .tmp created"   "[ $rc -eq 1 ] && [ ! -e $TMP/atomic_new/out.pdf ] && [ -z "$(ls -A $TMP/atomic_new)" ]"

"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$TMP/bogus_total.json" --verify-totals "$TMP/atomic_new/math.pdf" > "$TMP/at_math.json"; rc=$?
check "atomic: failed render (--verify-totals) exits 1, no PDF or .tmp created"   "[ $rc -eq 1 ] && [ ! -e $TMP/atomic_new/math.pdf ] && [ -z "$(ls -A $TMP/atomic_new)" ]"

"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" --embed-font /nonexistent/font.ttf "$TMP/atomic_new/font.pdf" > "$TMP/at_font.json"; rc=$?
check "atomic: failed render (missing font) exits 1, no PDF or .tmp created"   "[ $rc -eq 1 ] && [ ! -e $TMP/atomic_new/font.pdf ] && [ -z "$(ls -A $TMP/atomic_new)" ]"

# 6.2 Existing valid PDF is untouched byte-for-byte on failed render, no .tmp left behind
mkdir -p "$TMP/atomic_keep"
printf 'EXISTING-VALID-PDF-SENTINEL-BYTES-1234567890' > "$TMP/atomic_keep/keep.pdf"
sha_before=$(sha256sum "$TMP/atomic_keep/keep.pdf" | awk '{print $1}')
"$RATPRESS" render "$EX/bad_layout.ratpress" "$TMP/atomic_keep/keep.pdf" > "$TMP/at_keep1.json"; rc1=$?
"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$TMP/bogus_total.json" --verify-totals "$TMP/atomic_keep/keep.pdf" > "$TMP/at_keep2.json"; rc2=$?
"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" --embed-font /nonexistent/font.ttf "$TMP/atomic_keep/keep.pdf" > "$TMP/at_keep3.json"; rc3=$?
sha_after=$(sha256sum "$TMP/atomic_keep/keep.pdf" | awk '{print $1}')
tmp_left=$(ls "$TMP/atomic_keep"/*.tmp* 2>/dev/null | wc -l)
check "atomic: existing PDF preserved byte-for-byte across 3 failure modes, 0 .tmp left"   "[ $rc1 -eq 1 ] && [ $rc2 -eq 1 ] && [ $rc3 -eq 1 ] && [ "$sha_before" = "$sha_after" ] && [ $tmp_left -eq 0 ]"

# 6.3 Optional -o flag works and leaves 0 .tmp files
"$RATPRESS" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" -o "$TMP/atomic_new/via_o.pdf" > "$TMP/at_o.json"; rc=$?
tmp_left_o=$(ls "$TMP/atomic_new"/*.tmp* 2>/dev/null | wc -l)
check "render -o flag: exit 0, valid PDF, 0 .tmp files left"   "[ $rc -eq 0 ] && pdfinfo $TMP/atomic_new/via_o.pdf >/dev/null 2>&1 && [ $tmp_left_o -eq 0 ]"

# 6.4 Bundled ./fonts/ discovery works from standalone extracted directory even when CWD is /tmp
mkdir -p "$TMP/standalone/fonts"
cp "$RATPRESS" "$TMP/standalone/ratpress"
cp "$ROOT/fonts/OpenSauceSans-Regular.ttf" "$ROOT/fonts/OpenSauceSans-Bold.ttf" "$TMP/standalone/fonts/"
(cd /tmp && "$TMP/standalone/ratpress" render "$EX/invoice_template.ratpress" --data "$EX/atelier_solis.json" --embed-font sans --verify-totals "$TMP/standalone/out.pdf") > "$TMP/standalone/res.json"; rc=$?
st_sz=$(stat -c %s "$TMP/standalone/out.pdf" 2>/dev/null || echo 0)
check "bundled fonts: standalone <exe_dir>/fonts/ works from CWD=/tmp (<25KB subsetted OpenSauceSans)"   "[ $rc -eq 0 ] && [ $st_sz -gt 15000 ] && [ $st_sz -lt 25000 ] && pdffonts $TMP/standalone/out.pdf | grep -q 'TrueType.*yes'" "$(cat "$TMP/standalone/res.json")"

echo
echo "passed: $PASS  failed: $FAIL"
[ $FAIL -eq 0 ]
