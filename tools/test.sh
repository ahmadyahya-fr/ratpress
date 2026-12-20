#!/usr/bin/env bash
# folio v1 test suite: spec, check (clean + defect files), render + PDF
# validation (pdfinfo, pdftoppm @150dpi), binary size and render timing.
set -uo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
FOLIO="$ROOT/bin/folio"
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

[ -x "$FOLIO" ] || { echo "bin/folio missing; run ./tools/build.sh"; exit 1; }

echo "== folio spec"
"$FOLIO" spec > "$TMP/spec.txt"; rc=$?
chars=$(wc -c < "$TMP/spec.txt"); tokens=$((chars / 4))
check "spec exits 0" "[ $rc -eq 0 ]"
check "spec mentions every element" \
  "grep -q 'kpi' $TMP/spec.txt && grep -q 'callout' $TMP/spec.txt && grep -q 'endcolumns' $TMP/spec.txt && grep -q 'box x=' $TMP/spec.txt"
check "spec is compact (~$tokens tokens, want 700-1300)" "[ $tokens -ge 700 ] && [ $tokens -le 1300 ]"

echo "== folio check (clean examples)"
for f in pitch_deck financial_report; do
  "$FOLIO" check "$EX/$f.folio" > "$TMP/$f.json"; rc=$?
  check "$f: exit 0" "[ $rc -eq 0 ]" "$(cat "$TMP/$f.json")"
  check "$f: valid JSON, ok=true, no errors/warnings" \
    "[ \"\$(json_get $TMP/$f.json 'j[\"ok\"] and not j[\"errors\"] and not j[\"warnings\"]')\" = True ]" "$(cat "$TMP/$f.json")"
done
check "pitch_deck: deck mode, 5 slides" "[ \"\$(json_get $TMP/pitch_deck.json 'j[\"mode\"]+str(j[\"pages\"])')\" = deck5 ]"
check "financial_report: doc mode, 2 pages" "[ \"\$(json_get $TMP/financial_report.json 'j[\"mode\"]+str(j[\"pages\"])')\" = doc2 ]"

echo "== folio check (bad_layout.folio)"
"$FOLIO" check "$EX/bad_layout.folio" > "$TMP/bad.json"; rc=$?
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

echo "== folio check (synthetic defects)"
cat > "$TMP/misc.folio" <<'EOF'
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
"$FOLIO" check "$TMP/misc.folio" > "$TMP/misc.json"; rc=$?
M="$TMP/misc.json"
check "synthetic: exit 1" "[ $rc -eq 1 ]"
check "orphan warning for heading at slide bottom (line 6)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"warnings\"] if e[\"type\"]==\"orphan\"]')\" = '[6]' ]" "$(cat $M)"
check "margin error for box off canvas (line 7)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"errors\"] if e[\"type\"]==\"margin\"]')\" = '[7]' ]" "$(cat $M)"
check "syntax errors: unknown keyword (8) + unterminated string (9)" \
  "[ \"\$(json_get $M '[e[\"line\"] for e in j[\"errors\"] if e[\"type\"]==\"syntax\"]')\" = '[8, 9]' ]" "$(cat $M)"

cat > "$TMP/long.folio" <<'EOF'
doc letter
theme light
footer "Long doc" "{page}/{pages}"
EOF
for i in $(seq 1 60); do
  echo "p \"Paragraph $i. Folio flows long documents across pages automatically, keeping headings with their content and wrapping text with Helvetica metrics.\"" >> "$TMP/long.folio"
  [ $((i % 15)) -eq 0 ] && echo "h2 \"Section $i\"" >> "$TMP/long.folio"
done
"$FOLIO" render "$TMP/long.folio" "$TMP/long.pdf" > "$TMP/long.json"; rc=$?
check "long letter doc auto-paginates cleanly" \
  "[ $rc -eq 0 ] && [ \"\$(json_get $TMP/long.json 'j[\"pages\"]>=3 and j[\"ok\"]')\" = True ]" "$(cat $TMP/long.json)"
check "long doc: pdfinfo page count matches" \
  "[ \"\$(pdfinfo $TMP/long.pdf | awk '/^Pages:/{print \$2}')\" = \"\$(json_get $TMP/long.json 'j[\"pages\"]')\" ]"

echo "== folio render + PDF validation"
rm -f "$OUT"/*.png
for f in pitch_deck financial_report bad_layout; do
  t0=$(date +%s%N)
  "$FOLIO" render "$EX/$f.folio" "$OUT/$f.pdf" > "$TMP/r_$f.json"; rc=$?
  t1=$(date +%s%N)
  ms=$(( (t1 - t0) / 1000000 ))
  want=0; [ "$f" = bad_layout ] && want=1
  check "$f: render exit $want" "[ $rc -eq $want ]" "$(cat "$TMP/r_$f.json")"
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
check "deck text extracts (fonts + escaping)" \
  "pdftotext $OUT/pitch_deck.pdf - | grep -q 'Northwind AI' && pdftotext $OUT/financial_report.pdf - | grep -q '€248.6M'"

echo "== Stage 1: Codex hardening"
cat > "$TMP/nested_cols.folio" <<'EOF'
doc A4
theme light
columns 2
p "Outer col 1"
columns 2
table "A|B"
row "1|2"
endcolumns
EOF
"$FOLIO" check "$TMP/nested_cols.folio" > "$TMP/nested_cols.json"; rc=$?
check "nested columns: exit 1 (syntax error, no crash)" "[ $rc -eq 1 ]" "$(cat "$TMP/nested_cols.json")"
check "nested columns: reports syntax error on line 5"   "[ "$(json_get $TMP/nested_cols.json 'any(e["type"]=="syntax" and e["line"]==5 for e in j["errors"])')" = True ]" "$(cat "$TMP/nested_cols.json")"

python3 -c 'print("doc A4\ntheme light\np \"" + ("x\\n" * 2050) + "\"")' > "$TMP/wrap_trunc.folio"
"$FOLIO" check "$TMP/wrap_trunc.folio" > "$TMP/wrap_trunc.json"; rc=$?
check "wrap truncation: emits wrap_truncated warning"   "[ "$(json_get $TMP/wrap_trunc.json 'any(w["type"]=="wrap_truncated" for w in j["warnings"])')" = True ]" "$(cat "$TMP/wrap_trunc.json")"

echo "== Stage 2: Visual upgrades (opt-in)"
cat > "$TMP/v11_visual.folio" <<'EOF'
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
"$FOLIO" check "$TMP/v11_visual.folio" > "$TMP/v11_visual.json"; rc=$?
check "v1.1 visual features: check exit 0, no errors/warnings"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/v11_visual.json 'j["ok"] and not j["errors"] and not j["warnings"]')" = True ]" "$(cat "$TMP/v11_visual.json")"
"$FOLIO" render "$TMP/v11_visual.folio" "$TMP/v11_base14.pdf" > "$TMP/v11_b14.json"; rc=$?
check "v1.1 visual (Base-14): render exit 0, single page, <12KB"   "[ $rc -eq 0 ] && [ "$(stat -c %s $TMP/v11_base14.pdf)" -lt 12000 ]" "$(cat "$TMP/v11_b14.json")"
check "v1.1 visual (Base-14): auto-sum Subtotal €11,400.00 extracted"   "pdftotext $TMP/v11_base14.pdf - | grep -q '€11,400.00' && pdftotext $TMP/v11_base14.pdf - | grep -q 'UNPAID'"

"$FOLIO" render "$TMP/v11_visual.folio" --embed-font sans "$TMP/v11_embed.pdf" > "$TMP/v11_emb.json"; rc=$?
check "v1.1 visual (embedded TTF): render exit 0" "[ $rc -eq 0 ]" "$(cat "$TMP/v11_emb.json")"
check "v1.1 visual (embedded TTF): pdffonts confirms TrueType emb=yes"   "pdffonts $TMP/v11_embed.pdf | grep -q 'TrueType.*yes'" "$(pdffonts $TMP/v11_embed.pdf)"
pdftoppm -png -r 150 "$TMP/v11_embed.pdf" "$TMP/v11_emb_page" 2> "$TMP/v11_emb_ppm.err"; rrc=$?
check "v1.1 visual (embedded TTF): pdftoppm rasterizes cleanly"   "[ $rrc -eq 0 ] && [ ! -s $TMP/v11_emb_ppm.err ] && [ -f $TMP/v11_emb_page-1.png ]" "$(cat "$TMP/v11_emb_ppm.err")"
check "v1.1 visual (embedded TTF): pdftotext extracts € and UNPAID"   "pdftotext $TMP/v11_embed.pdf - | grep -q '€13,680' && pdftotext $TMP/v11_embed.pdf - | grep -q 'UNPAID'"

echo "== Stage 3: JSON template compilation (--data)"
"$FOLIO" check "$EX/invoice_template.folio" --data "$EX/atelier_solis.json" > "$TMP/tpl_check.json"; rc=$?
check "invoice_template + atelier_solis.json: check exit 0, clean"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/tpl_check.json 'j["ok"] and not j["errors"] and not j["warnings"]')" = True ]" "$(cat "$TMP/tpl_check.json")"

"$FOLIO" render "$EX/invoice_template.folio" --data "$EX/atelier_solis.json" "$TMP/atelier_b14.pdf" > "$TMP/tpl_b14.json"; rc=$?
check "invoice_template (Base-14): render exit 0, 1 page"   "[ $rc -eq 0 ] && [ "$(json_get $TMP/tpl_b14.json 'j["pages"]')" = 1 ]" "$(cat "$TMP/tpl_b14.json")"
check "invoice_template (Base-14): extracts Atelier Solis, €13,680.00, AS-2026-0418"   "pdftotext $TMP/atelier_b14.pdf - | grep -q 'Atelier Solis Studio' && pdftotext $TMP/atelier_b14.pdf - | grep -q '€13,680.00' && pdftotext $TMP/atelier_b14.pdf - | grep -q 'AS-2026-0418'"

"$FOLIO" render "$EX/invoice_template.folio" --data "$EX/atelier_solis.json" --embed-font sans "$TMP/atelier_emb.pdf" > "$TMP/tpl_emb.json"; rc=$?
check "invoice_template (embedded TTF): render exit 0, pdffonts emb=yes"   "[ $rc -eq 0 ] && pdffonts $TMP/atelier_emb.pdf | grep -q 'TrueType.*yes'" "$(cat "$TMP/tpl_emb.json")"

echo '{"issuer":{"name":"Test"}}' > "$TMP/incomplete.json"
"$FOLIO" check "$EX/invoice_template.folio" --data "$TMP/incomplete.json" > "$TMP/tpl_miss.json"; rc=$?
check "template missing keys: exit 1 with syntax error"   "[ $rc -eq 1 ] && [ "$(json_get $TMP/tpl_miss.json 'any("missing template key" in e["message"] for e in j["errors"])')" = True ]" "$(cat "$TMP/tpl_miss.json")"

echo '{bad json' > "$TMP/bad.json"
"$FOLIO" check "$EX/invoice_template.folio" --data "$TMP/bad.json" > "$TMP/tpl_badj.json"; rc=$?
check "invalid --data JSON: exit 2 with io error" "[ $rc -eq 2 ]" "$(cat "$TMP/tpl_badj.json")"

echo "== binary"
size=$(stat -c %s "$FOLIO")
check "bin/folio size $((size / 1024)) KiB (< 8 MiB)" "[ $size -lt 8388608 ]"
check "no std in src/ (pure Rattle core+alloc)" "! grep -rn 'std::' $ROOT/src"

echo
echo "passed: $PASS  failed: $FAIL"
[ $FAIL -eq 0 ]
