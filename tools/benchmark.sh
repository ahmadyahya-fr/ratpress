#!/usr/bin/env bash
set -euo pipefail
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:$HOME/.bun/bin:$HOME/.cargo/bin:/usr/local/bin:$PATH"
unset ANTHROPIC_API_KEY

ROOT="/workspace/rattle-pdf"
OUT="$ROOT/bench-renders"
TMP="/tmp/ratpress-bench-$$"
mkdir -p "$OUT" "$TMP"
trap 'rm -rf "$TMP"' EXIT

MODELS="${MODELS:-claude codex agy}"
SPEC="$("$ROOT/bin/ratpress" spec)"

BRIEF=$(cat <<'EOF'
Create a 5-slide executive Series A pitch deck (16:9 dark theme) for "VoltGrid" raising €12M:
- Slide 1 (Cover): Kicker "SERIES A · 2027", title "VoltGrid", subtitle "Autonomous battery dispatch for European commercial microgrids", tagline "Raising €12M to scale real-time grid bidding across Europe."
- Slide 2 (Traction): Kicker "TRACTION", headline "Commercial storage under management is compounding", 4 KPI cards:
  1. "Capacity" / "420 MW" / "+185% YoY"
  2. "Active sites" / "64" / "+22 in Q4"
  3. "ARR" / "€5.8M" / "142% NRR"
  4. "Gross margin" / "78%" / "+5 pts YoY"
  Followed by a 1-sentence takeaway on multi-site fleet expansion.
- Slide 3 (Market): Kicker "MARKET", headline "Addressable commercial storage by country (MWh)", horizontal bar chart:
  - Germany: 1840 ("1,840 MWh")
  - France: 1290 ("1,290 MWh")
  - United Kingdom: 1120 ("1,120 MWh")
  - Spain: 760 ("760 MWh")
  - Italy: 540 ("540 MWh")
  Followed by a 1-sentence takeaway on grid volatility.
- Slide 4 (Roadmap): Kicker "ROADMAP", headline "From dispatch copilot to autonomous virtual power plant", two columns:
  - Left column "2027 · Scale": 3 bullets (DACH & France TSO integration, 48-hour hardware onboarding, 150 commercial sites live)
  - Right column "2028 · Autonomy": 3 bullets (Sub-second frequency response, Automated intraday arbitrage, Revenue-share pricing per MWh)
  Followed by a callout box titled "Why now" explaining negative power prices and peak tariff spreads.
- Slide 5 (Use of Funds): Kicker "THE ROUND", headline "Use of funds · €12M Series A", 4-row table (Area | Allocation | Share | Milestone):
  - Engineering & ML | €5.4M | 45% | Real-time bidding GA
  - Commercial expansion | €3.6M | 30% | 150 sites across DACH + FR
  - Grid compliance | €1.8M | 15% | 4 TSO certifications
  - Operations & buffer | €1.2M | 10% | 20 months runway
  Followed by a 1-sentence closing line.
Footer: "VoltGrid · Confidential" on left, "{page} / {pages}" on right.
EOF
)

cat > "$TMP/prompt_ratpress.txt" <<EOF
You are generating a .ratpress deck file. Follow this exact specification:

$SPEC

Task:
$BRIEF

Output ONLY the raw .ratpress file content. No explanations, no markdown code fences, no preamble, do not use any tools.
EOF

cat > "$TMP/prompt_py.txt" <<EOF
Write a complete, self-contained Python 3 script using python-pptx (already installed) that builds a polished 5-slide 16:9 dark-theme executive pitch deck and saves it to the file path passed as sys.argv[1].

Task:
$BRIEF

Requirements:
- Use 16:9 widescreen dimensions (13.333 x 7.5 inches), dark navy background (#0B1220), crisp accent (#38BDF8), white/slate typography, 4 styled KPI cards on Slide 2, a real horizontal bar visual on Slide 3, 2-column layout + callout box on Slide 4, and a styled table on Slide 5, with footers on slides 2-5.
- Must run cleanly with: python3 script.py <output.pptx>
- Output ONLY the raw Python code. No explanations, no markdown code fences, no preamble, do not use any tools.
EOF

run_model() {
  local model="$1"
  local prompt_file="$2"
  local raw_out="$3"
  local time_file="$4"
  local t0 t1
  t0=$(date +%s%3N)
  case "$model" in
    claude)
      (unset ANTHROPIC_API_KEY; claude -p --output-format text "$(cat "$prompt_file")" > "$raw_out" 2>"$raw_out.err") || true
      ;;
    codex)
      codex exec -s read-only --skip-git-repo-check -C "$TMP" -o "$raw_out" "$(cat "$prompt_file")" >/dev/null 2>"$raw_out.err" || true
      ;;
    agy)
      agy --output-format text -p "$(cat "$prompt_file")" > "$raw_out" 2>"$raw_out.err" || true
      ;;
  esac
  t1=$(date +%s%3N)
  echo $((t1 - t0)) > "$time_file"
}

echo "=== Running Track A (.ratpress) for: $MODELS ==="
for m in $MODELS; do
  run_model "$m" "$TMP/prompt_ratpress.txt" "$TMP/${m}_folio.raw" "$TMP/${m}_folio.ms" &
done
wait

echo "=== Running Track B (python-pptx) for: $MODELS ==="
for m in $MODELS; do
  run_model "$m" "$TMP/prompt_py.txt" "$TMP/${m}_py.raw" "$TMP/${m}_py.ms" &
done
wait

echo "=== Evaluating outputs and rendering PNGs ==="
python3 - "$ROOT" "$OUT" "$TMP" "$MODELS" <<'PY'
import json, os, subprocess, sys, time, re

root, out_dir, tmp, models_str = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
models = models_str.split()
folio_bin = os.path.join(root, "bin", "folio")
out_json = os.path.join(out_dir, "benchmark_results.json")

existing = {}
if os.path.exists(out_json):
    try:
        for row in json.load(open(out_json)):
            existing[(row["model"], row["track"])] = row
    except Exception:
        pass

def strip_fences(raw_path, clean_path):
    text = open(raw_path, 'r', encoding='utf-8', errors='replace').read().strip() if os.path.exists(raw_path) else ""
    fence = chr(96) * 3
    m = re.search(fence + r'(?:[a-zA-Z0-9_-]+)?\n(.*?)\n' + fence, text, re.S)
    if m:
        text = m.group(1).strip()
    else:
        lines = text.splitlines()
        if lines and lines[0].startswith(fence):
            lines = lines[1:]
        if lines and lines[-1].strip() == fence:
            lines = lines[:-1]
        text = '\n'.join(lines).strip()
    open(clean_path, 'w', encoding='utf-8').write(text + '\n')
    return text

def pdf_pages(pdf_path):
    if not os.path.exists(pdf_path) or os.path.getsize(pdf_path) == 0:
        return 0
    pi = subprocess.run(["pdfinfo", pdf_path], capture_output=True, text=True)
    pm = re.search(r"Pages:\s+(\d+)", pi.stdout)
    return int(pm.group(1)) if pm else 0

for m in models:
    # --- Track A: folio ---
    gen_ms = int(open(f"{tmp}/{m}_folio.ms").read().strip())
    clean_folio = os.path.join(out_dir, f"bench_{m}.ratpress")
    text = strip_fences(f"{tmp}/{m}_folio.raw", clean_folio)
    lines = len(text.splitlines()) if text else 0
    nbytes = len(text.encode('utf-8'))
    est_tokens = round(nbytes / 4)

    chk = subprocess.run([folio_bin, "check", clean_folio], capture_output=True, text=True)
    try:
        chk_json = json.loads(chk.stdout)
    except Exception:
        chk_json = {"ok": False, "errors": [{"msg": "invalid json"}], "warnings": []}

    pdf_path = os.path.join(out_dir, f"bench_{m}_ratpress.pdf")
    t0 = time.monotonic()
    rnd = subprocess.run([folio_bin, "render", clean_folio, pdf_path], capture_output=True, text=True)
    render_wall_ms = round((time.monotonic() - t0) * 1000, 1)
    try:
        rnd_json = json.loads(rnd.stdout)
    except Exception:
        rnd_json = {}

    pages = pdf_pages(pdf_path)
    pdf_bytes = os.path.getsize(pdf_path) if os.path.exists(pdf_path) else 0
    if pages > 0:
        subprocess.run(["pdftoppm", "-png", "-r", "150", pdf_path, os.path.join(out_dir, f"bench_{m}_folio")], capture_output=True)

    existing[(m, "folio")] = {
        "model": m,
        "track": "folio",
        "gen_s": round(gen_ms / 1000.0, 2),
        "lines": lines,
        "bytes": nbytes,
        "est_tokens": est_tokens,
        "check_ok": chk_json.get("ok", False),
        "errors": len(chk_json.get("errors", [])),
        "warnings": len(chk_json.get("warnings", [])),
        "error_details": chk_json.get("errors", []),
        "render_ms": rnd_json.get("time_ms", render_wall_ms),
        "render_wall_ms": render_wall_ms,
        "pdf_bytes": pdf_bytes,
        "pages": pages,
    }

    # --- Track B: python-pptx -> LibreOffice PDF ---
    gen_ms_py = int(open(f"{tmp}/{m}_py.ms").read().strip())
    clean_py = os.path.join(out_dir, f"bench_{m}_py.py")
    py_text = strip_fences(f"{tmp}/{m}_py.raw", clean_py)
    py_lines = len(py_text.splitlines()) if py_text else 0
    py_bytes = len(py_text.encode('utf-8'))
    py_tokens = round(py_bytes / 4)

    pptx_path = os.path.join(out_dir, f"bench_{m}_py.pptx")
    py_pdf_path = os.path.join(out_dir, f"bench_{m}_py.pdf")
    if os.path.exists(pptx_path): os.remove(pptx_path)
    if os.path.exists(py_pdf_path): os.remove(py_pdf_path)

    t0 = time.monotonic()
    py_run = subprocess.run(["python3", clean_py, pptx_path], capture_output=True, text=True)
    py_exec_ms = round((time.monotonic() - t0) * 1000, 1)

    lo_ms = 0.0
    py_pages = 0
    py_pdf_bytes = 0
    py_ok = (py_run.returncode == 0 and os.path.exists(pptx_path))
    if py_ok:
        t1 = time.monotonic()
        subprocess.run(
            ["libreoffice", "--headless", "--convert-to", "pdf", "--outdir", out_dir, pptx_path],
            capture_output=True, text=True
        )
        lo_ms = round((time.monotonic() - t1) * 1000, 1)
        if os.path.exists(py_pdf_path):
            py_pdf_bytes = os.path.getsize(py_pdf_path)
            py_pages = pdf_pages(py_pdf_path)
            if py_pages > 0:
                subprocess.run(["pdftoppm", "-png", "-r", "150", py_pdf_path, os.path.join(out_dir, f"bench_{m}_py")], capture_output=True)

    existing[(m, "python-pptx")] = {
        "model": m,
        "track": "python-pptx",
        "gen_s": round(gen_ms_py / 1000.0, 2),
        "lines": py_lines,
        "bytes": py_bytes,
        "est_tokens": py_tokens,
        "check_ok": py_ok,
        "errors": 0 if py_ok else 1,
        "warnings": 0,
        "error_details": [] if py_ok else [{"msg": (py_run.stderr or "python failed")[-300:]}],
        "render_ms": round(py_exec_ms + lo_ms, 1),
        "py_exec_ms": py_exec_ms,
        "lo_pdf_ms": lo_ms,
        "pdf_bytes": py_pdf_bytes,
        "pages": py_pages,
    }

# Fix codex page counts if cached from previous run
for track, fname in [("folio", "bench_codex_ratpress.pdf"), ("python-pptx", "bench_codex_py.pdf")]:
    if ("codex", track) in existing and existing[("codex", track)]["pages"] == 0:
        existing[("codex", track)]["pages"] = pdf_pages(os.path.join(out_dir, fname))

ordered = []
for m in ["claude", "codex", "agy"]:
    for t in ["folio", "python-pptx"]:
        if (m, t) in existing:
            ordered.append(existing[(m, t)])

with open(out_json, "w") as f:
    json.dump(ordered, f, indent=2)

print("| Model | Track | Gen (s) | Lines | ~Tokens | Valid/Check | Defects (E/W) | Render (ms) | PDF Bytes | Pages |")
print("|---|---|---:|---:|---:|---|---|---:|---:|---:|")
for r in ordered:
    status = "PASS" if r["check_ok"] else "FAIL"
    print(f"| {r['model']} | {r['track']} | {r['gen_s']} | {r['lines']} | {r['est_tokens']} | {status} | {r['errors']}E / {r['warnings']}W | {r['render_ms']} | {r['pdf_bytes']} | {r['pages']} |")
    if r["error_details"]:
        print(f"  -> {r['model']}/{r['track']} defects: {r['error_details'][:3]}")
PY
