#!/usr/bin/env python3
"""Reproducible benchmark for ratpress (zero third-party dependencies).

Measures median/min/p95 wall time (ms), output PDF size (bytes), and peak RSS
memory (KB via Linux os.wait4 ru_maxrss) on examples/atelier_solis.json for:
  - the custom template examples/invoice_template.ratpress (Base-14 and --embed-font sans)
  - the built-in --preset invoice (Base-14, --embed-font sans, and --embed-font sans --fast)

Optionally benchmarks headless Chromium or WeasyPrint on a minimal HTML
equivalent if installed on the machine.
"""

import argparse
import os
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def run_with_rusage(cmd):
    with tempfile.TemporaryFile() as errf:
        t0 = time.perf_counter()
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errf)
        _, status, rusage = os.wait4(p.pid, 0)
        dt_ms = (time.perf_counter() - t0) * 1000.0
        if status != 0:
            errf.seek(0)
            stderr = errf.read().decode("utf-8", "replace")
            raise RuntimeError(f"command failed (status={status}): {' '.join(cmd)}\n{stderr}")
    return dt_ms, rusage.ru_maxrss


def p95(values):
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round(0.95 * (len(s) - 1)))))
    return s[idx]


def bench_cmd(label, cmd, out_path, runs):
    # 1 warmup run
    run_with_rusage(cmd)
    times = []
    rss_kb = []
    for _ in range(runs):
        dt, rss = run_with_rusage(cmd)
        times.append(dt)
        rss_kb.append(rss)
    size = os.path.getsize(out_path)
    return {
        "label": label,
        "runs": runs,
        "pdf_bytes": size,
        "median_ms": statistics.median(times),
        "min_ms": min(times),
        "p95_ms": p95(times),
        "peak_rss_kb": int(statistics.median(rss_kb)),
        "peak_rss_max_kb": max(rss_kb),
    }


def detect_ratpress(root):
    for cand in (root / "ratpress", root / "bin" / "ratpress"):
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    found = shutil.which("ratpress")
    if found:
        return found
    sys.exit("error: could not find ratpress binary (tried ./ratpress, ./bin/ratpress, PATH)")


def main():
    ap = argparse.ArgumentParser(description="Reproducible ratpress benchmark")
    ap.add_argument("--bin", dest="ratpress_bin", help="Path to ratpress binary")
    ap.add_argument("--runs", type=int, default=15, help="Timed runs per mode (default: 15)")
    ap.add_argument("--compare", action="store_true", help="Also benchmark headless Chromium / WeasyPrint if installed")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    ratpress = args.ratpress_bin or detect_ratpress(root)
    tpl = str(root / "examples" / "invoice_template.ratpress")
    data = str(root / "examples" / "atelier_solis.json")

    if not os.path.isfile(tpl) or not os.path.isfile(data):
        sys.exit(f"error: expected {tpl} and {data}")

    print(f"ratpress benchmark — {platform.system()} {platform.machine()}, Python {platform.python_version()}")
    print(f"binary:   {ratpress} ({os.path.getsize(ratpress):,} bytes)")
    print(f"template: examples/invoice_template.ratpress + examples/atelier_solis.json")
    print(f"preset:   --preset invoice + examples/atelier_solis.json")
    print(f"runs:     {args.runs} timed runs (+1 warmup) per mode\n")

    results = []
    with tempfile.TemporaryDirectory(prefix="ratpress-bench-") as td:
        out_b14 = os.path.join(td, "invoice_base14.pdf")
        out_ttf = os.path.join(td, "invoice_embed_sans.pdf")
        out_p_b14 = os.path.join(td, "preset_invoice_base14.pdf")
        out_p_ttf = os.path.join(td, "preset_invoice_embed_sans.pdf")
        out_p_fast = os.path.join(td, "preset_invoice_embed_sans_fast.pdf")

        results.append(bench_cmd(
            "template (Base-14)",
            [ratpress, "render", tpl, "--data", data, out_b14],
            out_b14,
            args.runs,
        ))
        results.append(bench_cmd(
            "template (--embed-font sans)",
            [ratpress, "render", tpl, "--data", data, "--embed-font", "sans", "--verify-totals", out_ttf],
            out_ttf,
            args.runs,
        ))
        preset = [ratpress, "render", "--preset", "invoice", "--data", data]
        results.append(bench_cmd(
            "--preset invoice (Base-14)",
            preset + [out_p_b14],
            out_p_b14,
            args.runs,
        ))
        results.append(bench_cmd(
            "--preset invoice (--embed-font sans)",
            preset + ["--embed-font", "sans", out_p_ttf],
            out_p_ttf,
            args.runs,
        ))
        results.append(bench_cmd(
            "--preset invoice (--embed-font sans --fast)",
            preset + ["--embed-font", "sans", "--fast", out_p_fast],
            out_p_fast,
            args.runs,
        ))

        if args.compare:
            html_path = os.path.join(td, "invoice.html")
            with open(html_path, "w", encoding="utf-8") as f:
                f.write("<!doctype html><html><head><meta charset='utf-8'><style>body{font-family:sans-serif;margin:48px;color:#111}table{width:100%;border-collapse:collapse;margin-top:16px}th,td{border-bottom:1px solid #ddd;padding:8px;text-align:left}th.r,td.r{text-align:right}</style></head><body><h1>Atelier Solis — Commercial Invoice</h1><p>Invoice AS-2026-0418 · Client: Nordik Design Studio · Due: 2026-05-18</p><table><thead><tr><th>Description</th><th class='r'>Qty</th><th class='r'>Unit</th><th class='r'>Total</th></tr></thead><tbody><tr><td>Brand Identity System</td><td class='r'>1</td><td class='r'>€6,200.00</td><td class='r'>€6,200.00</td></tr><tr><td>Editorial Packaging Suite</td><td class='r'>1</td><td class='r'>€3,800.00</td><td class='r'>€3,800.00</td></tr><tr><td>Print Production Supervision</td><td class='r'>1</td><td class='r'>€1,400.00</td><td class='r'>€1,400.00</td></tr></tbody></table><p><strong>Subtotal: €11,400.00 · VAT (20%): €2,280.00 · Total Due: €13,680.00</strong></p></body></html>")
            chrome = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
            if chrome:
                out_ch = os.path.join(td, "chrome.pdf")
                try:
                    results.append(bench_cmd(
                        f"headless {Path(chrome).name}",
                        [chrome, "--headless", "--disable-gpu", "--no-sandbox", f"--print-to-pdf={out_ch}", f"file://{html_path}"],
                        out_ch,
                        min(args.runs, 5),
                    ))
                except Exception as e:
                    print(f"[skip] headless chromium failed: {e}")
            else:
                print("[skip] headless Chromium not installed")

            weasy = shutil.which("weasyprint")
            if weasy:
                out_wp = os.path.join(td, "weasy.pdf")
                try:
                    results.append(bench_cmd(
                        "weasyprint",
                        [weasy, html_path, out_wp],
                        out_wp,
                        min(args.runs, 5),
                    ))
                except Exception as e:
                    print(f"[skip] weasyprint failed: {e}")
            else:
                print("[skip] weasyprint not installed")

    hdr = f"{'Mode':<44} {'PDF (bytes)':>12} {'Median (ms)':>12} {'Min (ms)':>10} {'p95 (ms)':>10} {'Peak RSS':>12}"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        rss_mb = r["peak_rss_kb"] / 1024.0
        print(
            f"{r['label']:<44} {r['pdf_bytes']:>12,} {r['median_ms']:>12.2f} "
            f"{r['min_ms']:>10.2f} {r['p95_ms']:>10.2f} {r['peak_rss_kb']:>7,} KB ({rss_mb:.1f} MiB)"
        )


if __name__ == "__main__":
    main()
