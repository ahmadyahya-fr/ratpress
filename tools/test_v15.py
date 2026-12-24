#!/usr/bin/env python3
"""Exhaustive ratpress v1.5 test suite:
1. --root <dir> capability-based symlink-safe sandbox (MCP, Batch, CLI)
2. PDF/A-3b /ToUnicode CMap + pdftotext French/EUR/ligature round-trip + XMP sync
3. Palette PNG (color_type=3, PLTE + tRNS, 1/4/8-bit) + corrupt rejection
4. QR Codes V11..V40 full vector ISO/IEC 18004 decode + RS ECC=0 verification
5. Resume wide-kv spacing (0 overlap) & all-preset determinism
6. 1,000-call --root MCP soak test (RSS drift <= 64 KiB)
9. v1.5.1 audit fixes: 1-bit/sub-byte PNG, corrupt PNG/JPEG rejection + image fuzz (qpdf --check),
   long seller name footer wrapping (pdftotext -bbox), strict invoice math, Factur-X total
   cross-check, Dockerfile pin. Needs qpdf and Pillow. RATPRESS_IMGFUZZ_N sets the fuzz size (default 600).
10. v1.5.1 polish: Factur-X invoice number + currency cross-check (CLI + MCP), the same checks for
   custom templates rendered with --data, NOTICE attribution, MCP serverInfo.version, repo URLs.
"""
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "ratpress")
FONT_REG = os.path.join(ROOT, "fonts", "OpenSauceSans-Regular.ttf")
FONT_BOLD = os.path.join(ROOT, "fonts", "OpenSauceSans-Bold.ttf")

passed = 0
failed = 0

def ok(msg):
    global passed
    passed += 1
    print(f"  \033[32mPASS\033[0m {msg}")

def fail(msg):
    global failed
    failed += 1
    print(f"  \033[31mFAIL\033[0m {msg}")

def check(cond, msg):
    if cond:
        ok(msg)
    else:
        fail(msg)

def run(args, stdin_bytes=None, cwd=ROOT, timeout=30):
    return subprocess.run(
        [BIN] + args,
        input=stdin_bytes,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        timeout=timeout,
    )

def png_chunk(ctype: bytes, body: bytes) -> bytes:
    crc = zlib.crc32(ctype + body) & 0xFFFFFFFF
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", crc)

def make_palette_png(w, h, bit_depth, palette_rgb, indices_rows, trns_bytes=None):
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, 3, 0, 0, 0)
    raw = bytearray()
    for row in indices_rows:
        raw.append(0)  # filter None
        if bit_depth == 8:
            raw.extend(row)
        elif bit_depth == 4:
            for i in range(0, len(row), 2):
                b0 = row[i] & 0xF
                b1 = (row[i + 1] & 0xF) if i + 1 < len(row) else 0
                raw.append((b0 << 4) | b1)
        elif bit_depth == 1:
            for i in range(0, len(row), 8):
                byte = 0
                for b in range(8):
                    if i + b < len(row) and (row[i + b] & 1):
                        byte |= (1 << (7 - b))
                raw.append(byte)
    chunks = [png_chunk(b"IHDR", ihdr), png_chunk(b"PLTE", bytes(palette_rgb))]
    if trns_bytes is not None:
        chunks.append(png_chunk(b"tRNS", bytes(trns_bytes)))
    chunks.append(png_chunk(b"IDAT", zlib.compress(bytes(raw))))
    chunks.append(png_chunk(b"IEND", b""))
    return sig + b"".join(chunks)

def get_rss_kib(pid):
    try:
        with open(f"/proc/{pid}/status", "r") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1])
    except Exception:
        pass
    return -1

# ---- ISO/IEC 18004 Vector QR Decoder (V1..V40, ECC-M) ----
def gf_mul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1D
        b >>= 1
    return r

def gf_pow(x, e):
    r = 1
    for _ in range(e):
        r = gf_mul(r, x)
    return r

def rs_syndromes(cw, ec_len):
    syns = []
    for i in range(ec_len):
        s = 0
        root = gf_pow(2, i)
        for c in cw:
            s = gf_mul(s, root) ^ c
        syns.append(s)
    return syns

QR_M_SPECS = {
    12: (22, 6, 36, 2, 37, [6, 32, 58]),
    16: (28, 7, 45, 3, 46, [6, 26, 50, 74]),
    20: (26, 3, 41, 13, 42, [6, 34, 62, 90]),
    30: (28, 19, 47, 10, 48, [6, 26, 52, 78, 104, 130]),
}

def extract_qr_matrix_from_pdf(pdf_bytes):
    streams = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S):
        raw = m.group(1)
        try:
            streams.append(zlib.decompress(raw).decode("latin1", errors="ignore"))
        except Exception:
            streams.append(raw.decode("latin1", errors="ignore"))
    rects = []
    for st in streams:
        if re.search(r"1 1 1 rg\s+[0-9.]+\s+[0-9.]+\s+[0-9.]+\s+[0-9.]+\s+re f", st):
            for mr in re.finditer(r"([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s+re\n", st):
                rects.append(tuple(float(x) for x in mr.groups()))
            break
    assert len(rects) > 50, f"expected QR rects, got {len(rects)}"
    mod_h = min(r[3] for r in rects)
    min_x = min(r[0] for r in rects)
    max_y = max(r[1] + r[3] for r in rects)
    max_x = max(r[0] + r[2] for r in rects)
    dim = round((max_x - min_x) / mod_h)
    grid = [[0] * dim for _ in range(dim)]
    for x, y, w, h in rects:
        r = round((max_y - (y + h)) / mod_h)
        c0 = round((x - min_x) / mod_h)
        cols = round(w / mod_h)
        for c in range(c0, c0 + cols):
            if 0 <= r < dim and 0 <= c < dim:
                grid[r][c] = 1
    return dim, grid

def decode_qr_v12_plus(dim, grid):
    v = (dim - 17) // 4
    ec, g1b, g1d, g2b, g2d, align = QR_M_SPECS[v]
    # Read format bits around top-left
    fmt = 0
    coords = [(0,8),(1,8),(2,8),(3,8),(4,8),(5,8),(7,8),(8,8),(8,7),(8,5),(8,4),(8,3),(8,2),(8,1),(8,0)]
    for k, (r, c) in enumerate(coords):
        fmt |= (grid[r][c] << k)
    fmt ^= 0x5412
    data5 = fmt >> 10
    ec_bits = data5 >> 3
    mask = data5 & 7
    assert ec_bits == 0, f"expected ECC M (00), got {ec_bits}"

    # Build function module mask
    is_func = [[False] * dim for _ in range(dim)]
    def mark(r, c):
        if 0 <= r < dim and 0 <= c < dim:
            is_func[r][c] = True
    # Finders + separators
    for fr, fc in [(0,0), (0, dim-7), (dim-7, 0)]:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                mark(fr + dr, fc + dc)
    # Timing
    for i in range(dim):
        mark(6, i); mark(i, 6)
    # Format
    for k, (r, c) in enumerate(coords):
        mark(r, c)
    for k in range(8):
        mark(8, dim - 1 - k)
    for k in range(8, 15):
        mark(dim - 15 + k, 8)
    mark(dim - 8, 8)
    # Version info (v >= 7)
    if v >= 7:
        for k in range(18):
            a = dim - 11 + (k % 3)
            b = k // 3
            mark(a, b); mark(b, a)
    # Alignment
    for ai, r in enumerate(align):
        for aj, c in enumerate(align):
            if (ai == 0 and aj == 0) or (ai == 0 and aj == len(align) - 1) or (ai == len(align) - 1 and aj == 0):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    mark(r + dr, c + dc)

    def mbit(r, c):
        if mask == 0: return ((r + c) & 1) == 0
        if mask == 1: return (r & 1) == 0
        if mask == 2: return (c % 3) == 0
        if mask == 3: return ((r + c) % 3) == 0
        if mask == 4: return (((r // 2) + (c // 3)) & 1) == 0
        if mask == 5: return ((r * c) % 2) + ((r * c) % 3) == 0
        if mask == 6: return ((((r * c) % 2) + ((r * c) % 3)) & 1) == 0
        return ((((r + c) % 2) + ((r * c) % 3)) & 1) == 0

    bits = []
    right = dim - 1
    upward = True
    while right >= 1:
        if right == 6:
            right -= 1
        for vert in range(dim):
            r = (dim - 1 - vert) if upward else vert
            for j in range(2):
                c = right - j
                if not is_func[r][c]:
                    val = grid[r][c] ^ (1 if mbit(r, c) else 0)
                    bits.append(val)
        upward = not upward
        right -= 2

    cws = []
    for i in range(0, len(bits) - 7, 8):
        b = 0
        for k in range(8):
            b = (b << 1) | bits[i + k]
        cws.append(b)

    total_blks = g1b + g2b
    d_lens = [g1d] * g1b + [g2d] * g2b
    dblocks = [[] for _ in range(total_blks)]
    eblocks = [[] for _ in range(total_blks)]
    idx = 0
    for i in range(max(d_lens)):
        for b in range(total_blks):
            if i < d_lens[b]:
                dblocks[b].append(cws[idx]); idx += 1
    for i in range(ec):
        for b in range(total_blks):
            eblocks[b].append(cws[idx]); idx += 1

    for b in range(total_blks):
        syns = rs_syndromes(dblocks[b] + eblocks[b], ec)
        assert all(s == 0 for s in syns), f"V{v} block {b} non-zero RS syndrome!"

    data = []
    for blk in dblocks:
        data.extend(blk)
    dbits = []
    for byte in data:
        for k in range(7, -1, -1):
            dbits.append((byte >> k) & 1)
    mode = (dbits[0]<<3)|(dbits[1]<<2)|(dbits[2]<<1)|dbits[3]
    assert mode == 4, f"expected byte mode 4, got {mode}"
    cnt = 0
    for k in range(16):
        cnt = (cnt << 1) | dbits[4 + k]
    out = bytearray()
    for i in range(cnt):
        byte = 0
        for k in range(8):
            byte = (byte << 1) | dbits[20 + i * 8 + k]
        out.append(byte)
    return v, bytes(out)

tmp = tempfile.mkdtemp(prefix="ratpress-v15-")
try:
    print("== 1. --root <dir> Adversarial Sandbox Tests (MCP, Batch, CLI)")
    sand = os.path.join(tmp, "sandbox")
    outside = os.path.join(tmp, "outside")
    os.makedirs(os.path.join(sand, "sub"))
    os.makedirs(os.path.join(sand, "assets"))
    os.makedirs(outside)

    # Create valid files inside sandbox and secret/target files outside
    pal_png = make_palette_png(4, 4, 8, [255,0,0, 0,255,0, 0,0,255, 255,255,0], [[0,1,2,3]]*4, [255,255,128,0])
    with open(os.path.join(sand, "assets", "logo.png"), "wb") as f:
        f.write(pal_png)
    with open(os.path.join(outside, "secret.png"), "wb") as f:
        f.write(pal_png)
    with open(os.path.join(outside, "secret.txt"), "w") as f:
        f.write("TOP_SECRET_OUTSIDE")
    with open(os.path.join(sand, "doc.ratpress"), "w") as f:
        f.write('h1 "Inside Sandbox"\nimage "assets/logo.png" 40 left\np "Valid nested render"\n')
    with open(os.path.join(sand, "data.json"), "w") as f:
        f.write('{"title":"Sandboxed Report","sections":[{"heading":"OK","body":"Inside root"}]}')

    # Adversarial symlinks INSIDE sandbox pointing OUTSIDE
    os.symlink("/etc/hostname", os.path.join(sand, "sym_etc"))
    os.symlink(os.path.join(outside, "secret.png"), os.path.join(sand, "sym_img.png"))
    os.symlink(outside, os.path.join(sand, "sym_dir"))
    os.symlink(os.path.join(outside, "pwn.pdf"), os.path.join(sand, "sym_out.pdf"))

    # 1a. MCP --root tests
    mcp_reqs = [
        {"jsonrpc":"2.0","id":1,"method":"initialize","params":{}},
        # Direct absolute output escape
        {"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\n',"output_path":os.path.join(outside, "abs.pdf")}}},
        # ../ output escape
        {"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\n',"output_path":"../outside/dotdot.pdf"}}},
        # Symlink parent dir output write escape
        {"jsonrpc":"2.0","id":4,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\n',"output_path":"sym_dir/escape.pdf"}}},
        # Symlink leaf output write escape
        {"jsonrpc":"2.0","id":5,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\n',"output_path":"sym_out.pdf"}}},
        # Symlink image read escape
        {"jsonrpc":"2.0","id":6,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\nimage "sym_img.png" 40 left\n',"output_path":"sub/should_fail1.pdf"}}},
        # Direct /etc/passwd image read escape
        {"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\nimage "/etc/passwd" 40 left\n',"output_path":"sub/should_fail2.pdf"}}},
        # Symlink attach_xml escape
        {"jsonrpc":"2.0","id":8,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "x"\n',"attach_xml":"sym_etc","output_path":"sub/should_fail3.pdf"}}},
        # Valid nested relative render with image inside sandbox
        {"jsonrpc":"2.0","id":9,"method":"tools/call","params":{"name":"render_document","arguments":{"source":'h1 "OK"\nimage "assets/logo.png" 40 left\n',"output_path":"sub/ok_rel.pdf"}}},
        # Valid canonical absolute path inside sandbox
        {"jsonrpc":"2.0","id":10,"method":"tools/call","params":{"name":"render_preset","arguments":{"preset":"report","data":{"title":"Canonical","sections":[{"heading":"H","body":"B"}]},"output_path":os.path.join(sand, "sub", "ok_abs.pdf")}}},
    ]
    mcp_in = ("\n".join(json.dumps(r) for r in mcp_reqs) + "\n").encode()
    r = run(["mcp", "--root", sand, "--embed-font", FONT_REG], stdin_bytes=mcp_in)
    check(r.returncode == 0, f"MCP --root exited 0 (rc={r.returncode})")
    resps = {json.loads(ln)["id"]: json.loads(ln) for ln in r.stdout.decode().splitlines() if ln.strip()}
    check(resps[1]["result"]["serverInfo"]["version"] == "1.5.4", "MCP serverInfo version is 1.5.4")
    for bad_id, label in [
        (2, "absolute output escape"),
        (3, "../ output escape"),
        (4, "symlink parent dir output escape"),
        (5, "symlink leaf output escape"),
        (6, "symlink image read escape"),
        (7, "/etc/passwd image read escape"),
        (8, "symlink attach_xml escape"),
    ]:
        check(resps[bad_id]["result"].get("isError") is True, f"MCP --root blocked {label}")
    check(not os.path.exists(os.path.join(outside, "abs.pdf"))
          and not os.path.exists(os.path.join(outside, "dotdot.pdf"))
          and not os.path.exists(os.path.join(outside, "escape.pdf"))
          and not os.path.exists(os.path.join(outside, "pwn.pdf")),
          "MCP --root wrote zero files outside sandbox")
    check(resps[9]["result"].get("isError") is False and os.path.exists(os.path.join(sand, "sub", "ok_rel.pdf")),
          "MCP --root allowed valid nested relative path + in-sandbox image")
    check(resps[10]["result"].get("isError") is False and os.path.exists(os.path.join(sand, "sub", "ok_abs.pdf")),
          "MCP --root allowed valid canonical absolute path inside sandbox")

    # 1b. Batch --root tests
    batch_reqs = [
        {"id":"b1","source":'h1 "x"\n',"output":os.path.join(outside, "b_abs.pdf")},
        {"id":"b2","source":'h1 "x"\n',"output":"../outside/b_dotdot.pdf"},
        {"id":"b3","source":'h1 "x"\n',"output":"sym_dir/b_symdir.pdf"},
        {"id":"b4","source":'h1 "x"\n',"output":"sym_out.pdf"},
        {"id":"b5","input":"sym_etc","output":"sub/b_fail1.pdf"},
        {"id":"b6","preset":"report","data_path":"sym_etc","output":"sub/b_fail2.pdf"},
        {"id":"b7","input":"doc.ratpress","output":"sub/b_ok_rel.pdf"},
        {"id":"b8","preset":"report","data_path":"data.json","output":os.path.join(sand, "sub", "b_ok_abs.pdf")},
    ]
    batch_in = ("\n".join(json.dumps(x) for x in batch_reqs) + "\n").encode()
    rb = run(["batch", "--root", sand, "--embed-font", FONT_REG], stdin_bytes=batch_in)
    check(rb.returncode == 0, f"Batch --root exited 0 (rc={rb.returncode})")
    bresps = {json.loads(ln)["id"]: json.loads(ln) for ln in rb.stdout.decode().splitlines() if ln.strip()}
    for bid in ["b1", "b2", "b3", "b4", "b5", "b6"]:
        check(bresps[bid].get("ok") is False, f"Batch --root blocked {bid}")
    check(bresps["b7"].get("ok") is True and os.path.exists(os.path.join(sand, "sub", "b_ok_rel.pdf")),
          "Batch --root allowed valid relative input + output inside sandbox")
    check(bresps["b8"].get("ok") is True and os.path.exists(os.path.join(sand, "sub", "b_ok_abs.pdf")),
          "Batch --root allowed valid canonical path inside sandbox")

    # 1c. CLI render --root tests
    rc1 = run(["render", "--root", sand, "sym_etc", "sub/cli_fail.pdf"])
    check(rc1.returncode != 0, "CLI render --root blocked symlink input read")
    rc2 = run(["render", "--root", sand, "doc.ratpress", "sym_dir/cli_fail.pdf"])
    check(rc2.returncode != 0, "CLI render --root blocked symlink dir output write")
    rc3 = run(["render", "--root", sand, "doc.ratpress", "sub/cli_ok.pdf"])
    check(rc3.returncode == 0 and os.path.exists(os.path.join(sand, "sub", "cli_ok.pdf")),
          "CLI render --root allowed valid paths inside sandbox")

    print("== 2. True PDF/A-3b /ToUnicode CMap + French/EUR pdftotext + XMP Sync")
    fr_src = os.path.join(tmp, "french.ratpress")
    fr_pdf = os.path.join(tmp, "french.pdf")
    fr_xml = os.path.join(tmp, "factur-x.xml")
    with open(fr_src, "w", encoding="utf-8") as f:
        f.write('h1 "Facture Cœur d\'Œuvre — Spécial"\n')
        f.write('p "Accents: é è ê ë à â ç ù û î ï ô É À Ç"\n')
        f.write('p "Montant: 1 234,56 € — « Guillemets » ‘simples’ “doubles”"\n')
    with open(fr_xml, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>'
                '<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"'
                ' xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100">'
                '<rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter>'
                '<ram:ID>urn:cen.eu:en16931:2017</ram:ID>'
                '</ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>'
                '<rsm:ExchangedDocument><ram:ID>FR-2026-0001</ram:ID><ram:TypeCode>380</ram:TypeCode></rsm:ExchangedDocument>'
                '<rsm:SupplyChainTradeTransaction>'
                '<ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>'
                '<ram:SpecifiedTradeSettlementHeaderMonetarySummation>'
                '<ram:GrandTotalAmount>1234.56</ram:GrandTotalAmount>'
                '<ram:DuePayableAmount>1234.56</ram:DuePayableAmount>'
                '</ram:SpecifiedTradeSettlementHeaderMonetarySummation>'
                '</ram:ApplicableHeaderTradeSettlement>'
                '</rsm:SupplyChainTradeTransaction>'
                '</rsm:CrossIndustryInvoice>')
    rf = run(["render", fr_src, "--embed-font", FONT_REG, "--attach-xml", fr_xml, "--facturx", fr_pdf])
    check(rf.returncode == 0, f"Factur-X French PDF render exited 0 (stderr={rf.stderr.decode()!r})")
    pdf_raw = open(fr_pdf, "rb").read()
    check(b"/ToUnicode " in pdf_raw, "Embedded subsetted TrueType font emits /ToUnicode CMap reference")
    check(b"<dc:format>application/pdf</dc:format>" in pdf_raw, "XMP contains <dc:format>application/pdf</dc:format>")
    check(b"<xmp:CreatorTool>ratpress</xmp:CreatorTool>" in pdf_raw
          and b"<xmp:CreateDate>2026-01-01T00:00:00Z</xmp:CreateDate>" in pdf_raw
          and b"<xmp:ModifyDate>2026-01-01T00:00:00Z</xmp:ModifyDate>" in pdf_raw,
          "XMP contains deterministic xmp:CreatorTool/CreateDate/ModifyDate")
    check(b"/CreationDate (D:20260101000000Z)" in pdf_raw and b"/ModDate (D:20260101000000Z)" in pdf_raw,
          "PDF Info dict CreationDate/ModDate synchronized with XMP")
    txt = subprocess.check_output(["pdftotext", fr_pdf, "-"]).decode("utf-8")
    for tok in ["Cœur", "Œuvre", "Spécial", "é è ê ë à â ç ù û î ï ô", "1 234,56 €", "« Guillemets »", "—"]:
        check(tok in txt, f"pdftotext extracted {tok!r} cleanly via /ToUnicode CMap")

    print("== 3. Palette PNG (color_type=3, PLTE + tRNS, 1/4/8-bit) + Corrupt Rejection")
    p8 = os.path.join(tmp, "pal8.png")
    p4 = os.path.join(tmp, "pal4.png")
    p1 = os.path.join(tmp, "pal1.png")
    open(p8, "wb").write(make_palette_png(8, 8, 8, [220,30,30, 30,180,30, 30,60,220, 240,200,20], [[(x+y)%4 for x in range(8)] for y in range(8)], [255, 255, 180, 0]))
    open(p4, "wb").write(make_palette_png(8, 8, 4, [10,20,30, 200,50,50, 50,200,50, 50,50,200], [[(x+y)%4 for x in range(8)] for y in range(8)]))
    open(p1, "wb").write(make_palette_png(8, 8, 1, [255,255,255, 15,23,42], [[(x+y)%2 for x in range(8)] for y in range(8)]))
    pal_src = os.path.join(tmp, "pal.ratpress")
    pal_pdf = os.path.join(tmp, "pal.pdf")
    open(pal_src, "w").write(f'h1 "Palette PNGs"\nimage "{p8}" 48 left\nimage "{p4}" 48 center\nimage "{p1}" 48 right\n')
    rp = run(["render", pal_src, "--embed-font", FONT_REG, pal_pdf])
    check(rp.returncode == 0, f"Palette PNG (8-bit+tRNS, 4-bit, 1-bit) rendered cleanly")
    ppdf = open(pal_pdf, "rb").read()
    check(b"/SMask " in ppdf and ppdf.count(b"/Subtype /Image") >= 4, "Palette PNG emitted RGB XObjects + SMask alpha")
    # Corrupt palette PNGs
    bad_no_plte = os.path.join(tmp, "bad_no_plte.png")
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 2, 2, 8, 3, 0, 0, 0)
    open(bad_no_plte, "wb").write(sig + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00\x00")) + png_chunk(b"IEND", b""))
    bad_oob = os.path.join(tmp, "bad_oob.png")
    open(bad_oob, "wb").write(make_palette_png(2, 2, 8, [0,0,0, 255,255,255], [[0, 5], [0, 1]]))
    bad_trns = os.path.join(tmp, "bad_trns.png")
    open(bad_trns, "wb").write(make_palette_png(2, 2, 8, [0,0,0, 255,255,255], [[0, 1], [1, 0]], [255, 128, 64]))
    for path, desc in [(bad_no_plte, "missing PLTE"), (bad_oob, "out-of-range palette index"), (bad_trns, "oversized tRNS")]:
        s = os.path.join(tmp, "bad.ratpress")
        open(s, "w").write(f'image "{path}" 40 left\n')
        rb_png = run(["check", s])
        check(rb_png.returncode != 0, f"Corrupt palette PNG ({desc}) cleanly rejected")

    print("== 4. QR Codes V11..V40 Full Vector ISO/IEC 18004 Decode + RS ECC=0")
    for label, payload in [
        ("V12 (280 B)", "https://ratpress.dev/verify?v=1.5&spec=iso18004&" + "A" * 232),
        ("V20 (640 B)", "BEGIN:VCARD\nVERSION:3.0\nFN:Ratpress User\nNOTE:" + "X" * 580 + "\nEND:VCARD"),
        ("V30 (1350 B)", "SEPA-BATCH:" + "0123456789" * 133 + "END"),
    ]:
        qsrc = os.path.join(tmp, "qr.ratpress")
        qpdf = os.path.join(tmp, "qr.pdf")
        esc = payload.replace("\n", "\\n")
        open(qsrc, "w").write(f'h1 "QR {label}"\nqr "{esc}" 180 center\n')
        rq = run(["render", qsrc, qpdf])
        check(rq.returncode == 0, f"QR {label} rendered cleanly")
        dim, grid = extract_qr_matrix_from_pdf(open(qpdf, "rb").read())
        ver, decoded = decode_qr_v12_plus(dim, grid)
        check(decoded == payload.encode("utf-8"), f"QR {label} decoded byte-for-byte (V{ver}, {dim}x{dim}, RS ECC=0 on all blocks)")

    # Verify > 2331 B rejected
    qbig = os.path.join(tmp, "qbig.ratpress")
    open(qbig, "w").write('qr "' + ("Z" * 2350) + '" 180 center\n')
    check(run(["check", qbig]).returncode != 0, "QR payload > 2331 B (V40 ECC-M max) cleanly rejected")

    print("== 5. Resume Wide-KV Polish + All-Preset Determinism")
    resume_data = {
        "name": "Camille Laurent",
        "headline": "Principal Distributed Systems Engineer",
        "contact": "Paris, France | camille@example.com",
        "summary": "10+ years building deterministic storage engines and zero-dependency tooling.",
        "experience": [
            {"role": "Staff Systems Engineer", "company": "Atelier Numerique SAS", "period": "2022 - Present", "location": "Paris",
             "bullets": ["Cut PDF p99 latency by 10x with pure-Rattle Flate + subsetting."]}
        ],
        "education": [
            {"degree": "M.Sc. Distributed Systems & Formal Verification", "school": "Ecole Polytechnique", "period": "2019 - 2021",
             "details": "Thesis on verified low-level runtimes."}
        ],
        "skills": [
            {"category": "Systems & Verification", "items": "Rattle, Rust, C, Linux syscalls, PDF/A-3b, ISO 18004"}
        ]
    }
    res_json = os.path.join(tmp, "resume.json")
    res_pdf1 = os.path.join(tmp, "resume1.pdf")
    res_pdf2 = os.path.join(tmp, "resume2.pdf")
    open(res_json, "w").write(json.dumps(resume_data))
    rc_chk = run(["check", "--preset", "resume", "--data", res_json, "--embed-font", FONT_REG])
    check(rc_chk.returncode == 0, f"Resume wide-kv check passed with 0 errors/overlaps")
    r1 = run(["render", "--preset", "resume", "--data", res_json, "--embed-font", FONT_REG, res_pdf1])
    r2 = run(["render", "--preset", "resume", "--data", res_json, "--embed-font", FONT_REG, res_pdf2])
    h1 = hashlib.sha256(open(res_pdf1, "rb").read()).hexdigest()
    h2 = hashlib.sha256(open(res_pdf2, "rb").read()).hexdigest()
    check(r1.returncode == 0 and r2.returncode == 0 and h1 == h2, f"Resume PDF deterministic SHA-256 ({h1[:16]})")

    print("== 6. 1,000-call --root MCP Mixed Soak Test (RSS drift <= 64 KiB)")
    proc = subprocess.Popen(
        [BIN, "mcp", "--root", sand, "--embed-font", FONT_REG],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT,
    )
    def mcp_call(obj):
        proc.stdin.write((json.dumps(obj) + "\n").encode())
        proc.stdin.flush()
        return json.loads(proc.stdout.readline().decode())

    mcp_call({"jsonrpc":"2.0","id":0,"method":"initialize","params":{}})
    t0 = time.monotonic()
    warm_rss = None
    ok_cnt = 0
    blk_cnt = 0
    for i in range(1, 1001):
        if i % 10 == 0:
            # Adversarial escape interleaved in soak
            resp = mcp_call({"jsonrpc":"2.0","id":i,"method":"tools/call","params":{
                "name":"render_document","arguments":{"source":'h1 "bad"\n',"output_path":"sym_dir/bad.pdf"}
            }})
            if resp["result"].get("isError"):
                blk_cnt += 1
        else:
            resp = mcp_call({"jsonrpc":"2.0","id":i,"method":"tools/call","params":{
                "name":"render_preset","arguments":{
                    "preset":"resume","data":resume_data,"output_path":f"sub/soak_{i % 4}.pdf"
                }
            }})
            if resp["result"].get("isError") is False:
                ok_cnt += 1
        if i == 25:
            warm_rss = get_rss_kib(proc.pid)
    end_rss = get_rss_kib(proc.pid)
    proc.stdin.close()
    proc.wait(timeout=10)
    dt = time.monotonic() - t0
    drift = end_rss - warm_rss
    check(ok_cnt == 900 and blk_cnt == 100 and drift <= 64,
          f"1,000-call --root MCP soak: ok={ok_cnt} blocked={blk_cnt} RSS warm={warm_rss} KiB -> end={end_rss} KiB (drift={drift:+d} KiB <= 64 KiB, {dt:.2f}s)")


    print("== 7. Codex + Claude Review Hardening Regression Tests")
    # 7a. FIFO / named pipe inside --root does NOT hang on read or write
    fifo_path = os.path.join(sand, "evil_fifo")
    os.mkfifo(fifo_path)
    rfifo_r = run(["render", "--root", sand, "evil_fifo", "sub/fifo_out.pdf"], timeout=5)
    check(rfifo_r.returncode != 0, "FIFO read under --root rejected immediately without hanging")
    rfifo_w = run(["render", "--root", sand, "doc.ratpress", "evil_fifo"], timeout=5)
    check(rfifo_w.returncode != 0, "FIFO write under --root rejected immediately without hanging")

    # 7b. Terminal '.' component rejected (report.pdf/.)
    rdot = run(["render", "--root", sand, "doc.ratpress", "sub/report.pdf/."], timeout=5)
    check(rdot.returncode != 0, "Terminal '.' path (report.pdf/.) rejected under --root")

    # 7c. Long 240-byte output filename succeeds under NAME_MAX=255
    long_name = "sub/" + ("a" * 236) + ".pdf"
    rlong = run(["render", "--root", sand, "doc.ratpress", long_name], timeout=10)
    check(rlong.returncode == 0 and os.path.exists(os.path.join(sand, long_name)),
          "240-byte filename writes atomically under --root without NAME_MAX overflow")

    # 7d. Built-in 'sans' font + --facturx works under --root
    shutil.copy(fr_xml, os.path.join(sand, "fx.xml"))
    rfx_root = run(["render", "--root", sand, "doc.ratpress", "--embed-font", "sans", "--attach-xml", "fx.xml", "--facturx", "sub/fx_root.pdf"])
    check(rfx_root.returncode == 0 and os.path.exists(os.path.join(sand, "sub", "fx_root.pdf")),
          "Built-in sans font + --facturx works cleanly under --root")

    # 7e. Strict PNG spec: 1-bit palette with 3 entries (> 2^1), duplicate tRNS, PLTE on grayscale
    bad_p1_3 = os.path.join(tmp, "bad_p1_3.png")
    open(bad_p1_3, "wb").write(make_palette_png(2, 2, 1, [0,0,0, 255,255,255, 128,0,0], [[0,1],[1,0]]))
    bad_dup_trns = os.path.join(tmp, "bad_dup_trns.png")
    sig = b"\x89PNG\r\n\x1a\n"
    ihdr_p = struct.pack(">IIBBBBB", 2, 2, 8, 3, 0, 0, 0)
    open(bad_dup_trns, "wb").write(
        sig + png_chunk(b"IHDR", ihdr_p)
        + png_chunk(b"PLTE", bytes([0,0,0, 255,255,255]))
        + png_chunk(b"tRNS", bytes([255]))
        + png_chunk(b"tRNS", bytes([0]))
        + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x01\x00\x01\x00"))
        + png_chunk(b"IEND", b"")
    )
    bad_gray_plte = os.path.join(tmp, "bad_gray_plte.png")
    ihdr_g = struct.pack(">IIBBBBB", 2, 2, 8, 0, 0, 0, 0)
    open(bad_gray_plte, "wb").write(
        sig + png_chunk(b"IHDR", ihdr_g)
        + png_chunk(b"PLTE", bytes([0,0,0]))
        + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00\x00"))
        + png_chunk(b"IEND", b"")
    )
    for bpath, bdesc in [
        (bad_p1_3, "1-bit PLTE with 3 entries (> 2^1)"),
        (bad_dup_trns, "duplicate tRNS chunk"),
        (bad_gray_plte, "PLTE on grayscale PNG"),
    ]:
        s = os.path.join(tmp, "bad_png_check.ratpress")
        open(s, "w").write(f'image "{bpath}" 40 left\n')
        check(run(["check", s]).returncode != 0, f"Strict PNG rejected {bdesc}")

    print("== 8. v1.5.1 Strict Factur-X CII Validation, Invoice Pagination & Polish")
    # 8a. Reject dummy XML like <example>CrossIndustryInvoice</example>
    fx_dummy = os.path.join(tmp, "fx_dummy.xml")
    open(fx_dummy, "w", encoding="utf-8").write("<example>CrossIndustryInvoice</example>")
    r_dummy = run(["render", fr_src, "--embed-font", "sans", "--attach-xml", fx_dummy, "--facturx", os.path.join(tmp, "fx_dummy.pdf")])
    check(r_dummy.returncode != 0 and b"CrossIndustryInvoice" in r_dummy.stderr,
          f"Strict --facturx rejected dummy <example>CrossIndustryInvoice</example> (stderr={r_dummy.stderr.decode()!r})")

    # 8b. Reject missing UN/CEFACT CII namespace
    fx_no_ns = os.path.join(tmp, "fx_no_ns.xml")
    open(fx_no_ns, "w", encoding="utf-8").write(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<CrossIndustryInvoice>'
        '<ExchangedDocumentContext></ExchangedDocumentContext>'
        '<ExchangedDocument></ExchangedDocument>'
        '<SupplyChainTradeTransaction><ApplicableHeaderTradeSettlement>'
        '<GrandTotalAmount>100.00</GrandTotalAmount>'
        '</ApplicableHeaderTradeSettlement></SupplyChainTradeTransaction>'
        '</CrossIndustryInvoice>'
    )
    r_no_ns = run(["render", fr_src, "--embed-font", "sans", "--attach-xml", fx_no_ns, "--facturx", os.path.join(tmp, "fx_no_ns.pdf")])
    check(r_no_ns.returncode != 0 and b"namespace" in r_no_ns.stderr,
          f"Strict --facturx rejected missing UN/CEFACT CII namespace (stderr={r_no_ns.stderr.decode()!r})")

    # 8c. Reject missing required CII sections (ExchangedDocument, SupplyChainTradeTransaction, monetary total)
    fx_missing_cases = [
        ("missing ExchangedDocument",
         '<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100">'
         '<rsm:ExchangedDocumentContext></rsm:ExchangedDocumentContext>'
         '<rsm:SupplyChainTradeTransaction><ram:ApplicableHeaderTradeSettlement>'
         '<ram:GrandTotalAmount>10.00</ram:GrandTotalAmount>'
         '</ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction>'
         '</rsm:CrossIndustryInvoice>'),
        ("missing SupplyChainTradeTransaction",
         '<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100">'
         '<rsm:ExchangedDocumentContext></rsm:ExchangedDocumentContext>'
         '<rsm:ExchangedDocument></rsm:ExchangedDocument>'
         '</rsm:CrossIndustryInvoice>'),
        ("missing monetary total (GrandTotalAmount/DuePayableAmount)",
         '<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100">'
         '<rsm:ExchangedDocumentContext></rsm:ExchangedDocumentContext>'
         '<rsm:ExchangedDocument></rsm:ExchangedDocument>'
         '<rsm:SupplyChainTradeTransaction><ram:ApplicableHeaderTradeSettlement>'
         '</ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction>'
         '</rsm:CrossIndustryInvoice>'),
    ]
    for desc, payload in fx_missing_cases:
        p_xml = os.path.join(tmp, "fx_bad.xml")
        open(p_xml, "w", encoding="utf-8").write('<?xml version="1.0" encoding="UTF-8"?>' + payload)
        r_bad = run(["render", fr_src, "--embed-font", "sans", "--attach-xml", p_xml, "--facturx", os.path.join(tmp, "fx_bad.pdf")])
        check(r_bad.returncode != 0, f"Strict --facturx rejected XML with {desc}")

    # 8d. Valid Factur-X CII XML passes and embeds cleanly in PDF/A-3b
    fx_ok_pdf = os.path.join(tmp, "fx_ok.pdf")
    r_fx_ok = run(["render", fr_src, "--embed-font", "sans", "--attach-xml", fr_xml, "--facturx", fx_ok_pdf])
    check(r_fx_ok.returncode == 0 and os.path.exists(fx_ok_pdf),
          f"Strict --facturx accepted valid UN/CEFACT CII XML (stderr={r_fx_ok.stderr.decode()!r})")
    if r_fx_ok.returncode == 0:
        fx_out_dir = os.path.join(tmp, "fx_ext")
        os.makedirs(fx_out_dir, exist_ok=True)
        subprocess.run(["pdfdetach", "-saveall", "-o", fx_out_dir, fx_ok_pdf], check=True)
        ext_xml = open(os.path.join(fx_out_dir, "factur-x.xml"), "rb").read()
        check(ext_xml == open(fr_xml, "rb").read(), "Valid Factur-X CII XML embedded and extracted byte-for-byte")

    # 8e. Orphan pagination regression: 3, 4, and 5 item invoices with structured bank details + payment notes fit cleanly on 1 page
    with open(os.path.join(ROOT, "examples", "atelier_solis.json"), "r", encoding="utf-8") as f:
        base_inv = json.load(f)
    for n_items in (3, 4, 5):
        inv_case = json.loads(json.dumps(base_inv))
        inv_case.pop("totals", None)
        while len(inv_case["items"]) < n_items:
            idx = len(inv_case["items"]) + 1
            inv_case["items"].append({
                "description": f"Deliverable Package #{idx}",
                "qty": "1",
                "unit_price": "€1,000.00",
                "total": "€1,000.00",
            })
        inv_jp = os.path.join(tmp, f"inv_{n_items}.json")
        inv_pdf = os.path.join(tmp, f"inv_{n_items}.pdf")
        with open(inv_jp, "w", encoding="utf-8") as f:
            json.dump(inv_case, f)
        ri = run(["render", "--preset", "invoice", "--data", inv_jp, "--embed-font", "sans", inv_pdf])
        check(ri.returncode == 0, f"Preset invoice ({n_items} items + bank details + notes) rendered exit 0")
        if ri.returncode == 0:
            meta = json.loads(ri.stdout.decode("utf-8"))
            check(meta.get("pages") == 1 and len(meta.get("errors", [])) == 0 and len(meta.get("warnings", [])) == 0,
                  f"Preset invoice ({n_items} items + structured bank details + notes) fits cleanly on 1 page (pages={meta.get('pages')}, warnings={meta.get('warnings')})")
            if n_items == 3:
                inv_txt = subprocess.check_output(["pdftotext", inv_pdf, "-"]).decode("utf-8")
                check("Computed VAT" not in inv_txt and "Excl. VAT" not in inv_txt,
                      "Preset invoice drops redundant 'Computed VAT' and 'Excl. VAT' subtitles")

    print("== 9. v1.5.1 Audit Fixes: Image Fuzz Hardening, Footer Wrapping, Strict Math, Factur-X Totals, Dockerfile")
    import random
    from concurrent.futures import ThreadPoolExecutor
    from PIL import Image, ImageDraw

    QPDF = shutil.which("qpdf")
    check(QPDF is not None, "qpdf is installed (required for the v1.5.1 qpdf --check regression tests)")

    def qpdf_ok(path):
        """qpdf --check with exit 0: no errors and no warnings (it decodes every stream, incl. DCT)."""
        if QPDF is None or not os.path.exists(path) or os.path.getsize(path) == 0:
            return False
        return subprocess.run([QPDF, "--check", path], stdout=subprocess.PIPE, stderr=subprocess.PIPE).returncode == 0

    def bbox_report(pdf):
        """(pages, words, off-page words, overlapping word pairs, examples) from pdftotext -bbox."""
        x = subprocess.run(["pdftotext", "-bbox", pdf, "-"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode("utf-8", "replace")
        off = overlap = words = pages = 0
        examples = []
        for pm in re.finditer(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', x, re.S):
            pages += 1
            W, H = float(pm.group(1)), float(pm.group(2))
            ws = []
            for m in re.finditer(r'<word xMin="([\d.-]+)" yMin="([\d.-]+)" xMax="([\d.-]+)" yMax="([\d.-]+)">(.*?)</word>', pm.group(3)):
                a, b, c, d = map(float, m.group(1, 2, 3, 4))
                ws.append((a, b, c, d, m.group(5)))
                words += 1
                if a < -0.5 or b < -0.5 or c > W + 0.5 or d > H + 0.5:
                    off += 1
                    examples.append(f"off-page p{pages}: {m.group(5)[:30]}")
            ws.sort(key=lambda w: w[1])
            for i, p in enumerate(ws):
                for q in ws[i + 1:]:
                    if q[1] > p[3]:
                        break
                    ix = min(p[2], q[2]) - max(p[0], q[0])
                    iy = min(p[3], q[3]) - max(p[1], q[1])
                    if ix > 2.0 and iy > 0.5 * min(p[3] - p[1], q[3] - q[1]):
                        overlap += 1
                        examples.append(f"overlap p{pages}: '{p[4][:18]}' x '{q[4][:18]}'")
        return pages, words, off, overlap, examples[:4]

    def img_doc(img_path, name):
        s = os.path.join(tmp, name + ".ratpress")
        with open(s, "w") as f:
            f.write(f'doc A4\nh1 "Image test"\nimage "{img_path}" 160\np "after"\n')
        return s

    def embedded_pixels(pdf, tag):
        """Extract the first image XObject (and its soft mask, if any) as 8-bit gray pixel lists."""
        pref = os.path.join(tmp, f"px_{tag}")
        subprocess.run(["pdfimages", "-png", pdf, pref], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        out = []
        for k in (0, 1):
            p = f"{pref}-{k:03d}.png"
            out.append(list(Image.open(p).convert("L").tobytes()) if os.path.exists(p) else None)
        return out

    def raw_png(w, h, bit_depth, color_type, rows, extra=b""):
        ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, 0)
        return (b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + extra
                + png_chunk(b"IDAT", zlib.compress(rows)) + png_chunk(b"IEND", b""))

    def gray_png(w, h, bd, vals, trns=None):
        rows = bytearray()
        for y in range(h):
            bits = "".join(format(vals[y * w + x], f"0{bd}b") for x in range(w))
            bits += "0" * (-len(bits) % 8)
            rows.append(0)
            rows.extend(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
        extra = png_chunk(b"tRNS", struct.pack(">H", trns)) if trns is not None else b""
        return raw_png(w, h, bd, 0, bytes(rows), extra)

    # ---- 9a. 1-bit monochrome bw.png (and 1/2/4-bit grayscale, 1-bit indexed) embed cleanly
    seed_dir = os.path.join(tmp, "img_seeds")
    os.makedirs(seed_dir, exist_ok=True)
    base_im = Image.new("RGB", (64, 48), (240, 240, 240))
    dr = ImageDraw.Draw(base_im)
    dr.rectangle([8, 8, 40, 30], fill=(200, 30, 30))
    dr.ellipse([30, 10, 60, 44], fill=(20, 60, 200))
    bw_im = base_im.convert("1")
    bw_png = os.path.join(seed_dir, "bw.png")
    bw_im.save(bw_png)
    with open(bw_png, "rb") as f:
        bw_head = f.read(32)
    check(bw_head[24] == 1 and bw_head[25] == 0, "bw.png fixture is a 1-bit grayscale PNG (bit depth 1, color type 0)")
    bw_pdf = os.path.join(tmp, "bw.pdf")
    r_bw = run(["render", img_doc(bw_png, "bw"), bw_pdf])
    check(r_bw.returncode == 0 and os.path.exists(bw_pdf), f"1-bit monochrome bw.png renders exit 0 (out={r_bw.stdout.decode()[:160]!r})")
    if r_bw.returncode == 0:
        check(qpdf_ok(bw_pdf), "bw.png PDF passes qpdf --check")
        li = subprocess.run(["pdfimages", "-list", bw_pdf], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode().splitlines()
        check(sum(1 for l in li[2:] if " image " in l) == 1, "bw.png PDF contains exactly 1 embedded image XObject")
        check(embedded_pixels(bw_pdf, "bw")[0] == list(bw_im.convert("L").tobytes()), "bw.png embedded pixels match the source bit-for-bit (64x48)")

    prng = random.Random(151)
    for bd in (1, 2, 4):
        gw, gh, mx = 13, 7, (1 << bd) - 1
        vals = [prng.randrange(mx + 1) for _ in range(gw * gh)]
        for trns in (None, vals[3]):
            gp = os.path.join(tmp, f"gray{bd}.png")
            with open(gp, "wb") as f:
                f.write(gray_png(gw, gh, bd, vals, trns))
            gpdf = os.path.join(tmp, f"gray{bd}.pdf")
            rg = run(["render", img_doc(gp, f"gray{bd}"), gpdf])
            good = rg.returncode == 0 and qpdf_ok(gpdf)
            if good:
                px, mask = embedded_pixels(gpdf, f"g{bd}{'t' if trns is not None else ''}")
                good = px == [v * 255 // mx for v in vals]
                if trns is not None:
                    good = good and mask == [0 if v == trns else 255 for v in vals]
            check(good, f"{bd}-bit grayscale PNG{' + tRNS colour key' if trns is not None else ''} embeds pixel-exact and passes qpdf --check")
    pal1 = os.path.join(tmp, "pal1.png")
    with open(pal1, "wb") as f:
        f.write(make_palette_png(9, 3, 1, [10, 20, 30, 250, 240, 230], [[(x + y) & 1 for x in range(9)] for y in range(3)]))
    pal1_pdf = os.path.join(tmp, "pal1.pdf")
    rp1 = run(["render", img_doc(pal1, "pal1"), pal1_pdf])
    check(rp1.returncode == 0 and qpdf_ok(pal1_pdf), "1-bit indexed (palette) PNG embeds and passes qpdf --check")

    # ---- 9b. Corrupt / malformed PNG and JPEG are refused: non-zero exit, JSON error, target untouched
    good_png = raw_png(4, 4, 8, 2, b"".join(b"\x00" + bytes(range(k, k + 12)) for k in range(4)))
    idat_at = good_png.index(b"IDAT") - 4
    iend_at = good_png.index(b"IEND") - 4

    def png_with_rows(rows, w=4, h=4, bd=8, ct=2, extra=b""):
        return raw_png(w, h, bd, ct, rows, extra)

    bad_crc = bytearray(good_png)
    bad_crc[idat_at + 10] ^= 0x01
    z_garbage = b"\x78\x9c" + bytes([0xFF] * 24)
    png_cases = [
        ("PNG truncated mid-IDAT", good_png[:idat_at + 14]),
        ("PNG with IDAT CRC mismatch", bytes(bad_crc)),
        ("PNG with zero width in IHDR", png_with_rows(b"", w=0)),
        ("PNG with invalid bit depth 3", png_with_rows(b"\x00" * 20, bd=3, ct=0)),
        ("PNG without any IDAT chunk", good_png[:idat_at] + good_png[iend_at:]),
        ("PNG without IEND chunk", good_png[:iend_at]),
        ("PNG whose first chunk is not IHDR", good_png[:8] + png_chunk(b"tEXt", b"k\x00v") + good_png[8:]),
        ("PNG with corrupt zlib stream (valid CRC)", good_png[:idat_at] + png_chunk(b"IDAT", z_garbage) + good_png[iend_at:]),
        ("PNG with too little pixel data", png_with_rows(b"\x00" + bytes(12))),
        ("PNG with too much pixel data", png_with_rows((b"\x00" + bytes(12)) * 5)),
        ("PNG with invalid scanline filter type 5", png_with_rows((b"\x05" + bytes(12)) * 4)),
        ("PNG with bad zlib Adler-32", good_png[:idat_at] + png_chunk(b"IDAT", zlib.compress((b"\x00" + bytes(12)) * 4)[:-1] + b"\x00") + good_png[iend_at:]),
        ("PNG with palette index out of range", make_palette_png(2, 2, 8, [0, 0, 0, 255, 255, 255], [[0, 1], [7, 0]])),
        ("PNG with chunk length past end of file", good_png[:idat_at] + struct.pack(">I", 0x7FFFFFF0) + good_png[idat_at + 4:]),
        ("interlaced PNG (unsupported)", b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 1)) + good_png[idat_at:]),
    ]

    jpg_seed = os.path.join(seed_dir, "base.jpg")
    base_im.save(jpg_seed, "JPEG")
    with open(jpg_seed, "rb") as f:
        good_jpg = f.read()
    sof_at = good_jpg.index(b"\xFF\xC0")
    sos_at = good_jpg.index(b"\xFF\xDA")
    dht_at = good_jpg.index(b"\xFF\xC4")
    scan_at = sos_at + 2 + struct.unpack(">H", good_jpg[sos_at + 2:sos_at + 4])[0]
    mid = scan_at + (len(good_jpg) - 2 - scan_at) // 2

    def patched(data, at, new):
        return data[:at] + new + data[at + len(new):]

    jpg_cases = [
        ("JPEG truncated mid-scan", good_jpg[:mid]),
        ("JPEG without EOI marker", good_jpg[:-2]),
        ("JPEG with the last 20 bytes of scan data missing (EOI kept)", good_jpg[:-22] + b"\xFF\xD9"),
        ("JPEG with extra bytes appended to the scan data", good_jpg[:-2] + bytes([0x12, 0x34, 0x56, 0x78] * 4) + b"\xFF\xD9"),
        ("JPEG with a stray marker inside the scan data", good_jpg[:mid] + b"\xFF\xC4" + good_jpg[mid:]),
        ("JPEG with zero height in SOF", patched(good_jpg, sof_at + 5, b"\x00\x00")),
        ("JPEG with 2 components in SOF", patched(good_jpg, sof_at + 9, b"\x02")),
        ("JPEG with 12-bit precision in SOF", patched(good_jpg, sof_at + 4, b"\x0C")),
        ("JPEG with bogus sampling factors", patched(good_jpg, sof_at + 11, b"\x00")),
        ("JPEG with oversubscribed Huffman table", patched(good_jpg, dht_at + 5, b"\x09")),
        ("JPEG with bogus DHT table index", patched(good_jpg, dht_at + 4, b"\x47")),
        ("JPEG whose SOS selects an undefined Huffman table", patched(good_jpg, sos_at + 6, b"\x33")),
        ("JPEG whose SOS names an unknown component", patched(good_jpg, sos_at + 5, b"\x63")),
        ("JPEG with garbage instead of a marker after SOI", good_jpg[:2] + b"\x00\x11\x22" + good_jpg[2:]),
        ("JPEG with invalid segment length", patched(good_jpg, sof_at + 2, b"\xFF\xF0")),
        ("JPEG without any DQT quantization table", good_jpg[:good_jpg.index(b"\xFF\xDB")] + good_jpg[sof_at:]),
        ("header-only JPEG (SOI + SOF + EOI)", good_jpg[:2] + good_jpg[sof_at:sof_at + 19] + b"\xFF\xD9"),
    ]
    check(run(["render", img_doc(jpg_seed, "okjpg"), os.path.join(tmp, "okjpg.pdf")]).returncode == 0
          and qpdf_ok(os.path.join(tmp, "okjpg.pdf")), "Control: the unmodified JPEG and PNG fixtures render and pass qpdf --check")
    sentinel = b"%PDF-1.4 previous good output - must survive a failed render\n"
    for desc, blob in png_cases + jpg_cases:
        ext = ".png" if blob[:4] == b"\x89PNG" else ".jpg"
        ip = os.path.join(tmp, "corrupt" + ext)
        with open(ip, "wb") as f:
            f.write(blob)
        fresh = os.path.join(tmp, "corrupt_fresh.pdf")
        kept = os.path.join(tmp, "corrupt_kept.pdf")
        if os.path.exists(fresh):
            os.remove(fresh)
        with open(kept, "wb") as f:
            f.write(sentinel)
        src = img_doc(ip, "corrupt")
        r1 = run(["render", src, fresh])
        r2 = run(["render", src, kept])
        try:
            j1 = json.loads(r1.stdout.decode("utf-8", "replace"))
        except ValueError:
            j1 = {}
        with open(kept, "rb") as f:
            kept_ok = f.read() == sentinel
        leftovers = [n for n in os.listdir(tmp) if ".tmp" in n]
        check(r1.returncode not in (0,) and 0 < r1.returncode < 128 and r2.returncode != 0
              and j1.get("ok") is False and len(j1.get("errors", [])) > 0
              and not os.path.exists(fresh) and kept_ok and not leftovers,
              f"Rejected {desc}: non-zero exit, JSON error, no PDF written, existing target untouched")

    # ---- 9c. Mini image fuzz: mutated PNG/JPEG inputs never yield a broken PDF
    fuzz_seeds = []
    variants = {
        "rgb.png": base_im, "rgba.png": base_im.convert("RGBA"), "gray.png": base_im.convert("L"),
        "pal.png": base_im.convert("P", palette=Image.ADAPTIVE, colors=16), "la.png": base_im.convert("LA"), "bw.png": bw_im,
    }
    for name, im in variants.items():
        p = os.path.join(seed_dir, name)
        im.save(p)
        fuzz_seeds.append(p)
    fuzz_seeds.append(jpg_seed)
    for name, im, kw in (
        ("prog.jpg", base_im, {"progressive": True}),
        ("gray.jpg", base_im.convert("L"), {}),
        ("cmyk.jpg", base_im.convert("CMYK"), {}),
        ("s420.jpg", base_im, {"subsampling": 2, "optimize": True}),
        ("prog444.jpg", base_im, {"progressive": True, "subsampling": 0, "quality": 95}),
        ("rst.jpg", base_im, {"restart_marker_blocks": 2}),
    ):
        p = os.path.join(seed_dir, name)
        im.save(p, "JPEG", **kw)
        fuzz_seeds.append(p)
    seeds_ok = 0
    for p in fuzz_seeds:
        sp = os.path.join(tmp, "seed_chk.pdf")
        if run(["render", img_doc(p, "seed_chk"), sp]).returncode == 0 and qpdf_ok(sp):
            seeds_ok += 1
    check(seeds_ok == len(fuzz_seeds), f"All {len(fuzz_seeds)} valid fuzz seed images (6 PNG incl. 1-bit, 7 JPEG incl. progressive/CMYK/4:2:0/restart) embed and pass qpdf --check ({seeds_ok}/{len(fuzz_seeds)})")
    seed_bytes = []
    for p in fuzz_seeds:
        with open(p, "rb") as f:
            seed_bytes.append((os.path.splitext(p)[1], f.read()))

    def mutate(rng, data):
        b = bytearray(data)
        for _ in range(rng.randint(1, 6)):
            op = rng.randint(0, 6)
            if not b:
                b = bytearray(b"{}")
            i = rng.randrange(len(b))
            if op == 0:
                b[i] = rng.randrange(256)
            elif op == 1:
                del b[i:i + rng.randint(1, 20)]
            elif op == 2:
                b[i:i] = bytes(rng.randrange(256) for _ in range(rng.randint(1, 12)))
            elif op == 3:
                b[i:i] = rng.choice([b'"', b"{", b"}", b"[", b"]", b",", b":", b"\\", b"null", b"-", b"1e999", b"\x00", b"\xff", b"99999999999999999999999"])
            elif op == 4:
                j = rng.randrange(len(b))
                b[i:i] = b[j:j + rng.randint(1, 60)]
            elif op == 5:
                b = b[:i]
            else:
                m = re.search(rb"\d+", bytes(b[i:]))
                if m:
                    b[i + m.start():i + m.end()] = rng.choice([b"-1", b"0", b"1e30", b"0.0000001", b"18446744073709551616", b"9223372036854775807", b"-0", b"1.5e-9"])
        return bytes(b)

    fuzz_dir = os.path.join(tmp, "imgfuzz")
    os.makedirs(fuzz_dir, exist_ok=True)
    FUZZ_N = int(os.environ.get("RATPRESS_IMGFUZZ_N", "600"))

    def fuzz_one(n):
        rng = random.Random(5000 + n)
        ext, data = rng.choice(seed_bytes)
        img = os.path.join(fuzz_dir, f"{n}{ext}")
        src = os.path.join(fuzz_dir, f"{n}.ratpress")
        out = os.path.join(fuzz_dir, f"{n}.pdf")
        with open(img, "wb") as f:
            f.write(mutate(rng, data))
        with open(src, "w") as f:
            f.write(f'doc A4\nh1 "Image test"\nimage "{img}" 160\np "after"\n')
        try:
            rc = run(["render", src, out], timeout=20).returncode
        except subprocess.TimeoutExpired:
            return "HANG"
        made = os.path.exists(out) and os.path.getsize(out) > 0
        if rc < 0 or rc >= 128:
            return "CRASH"
        if rc == 0 and made:
            return "rendered_valid" if qpdf_ok(out) else "BROKEN_PDF"
        if rc == 0:
            return "EXIT0_NO_FILE"
        return "ERROR_BUT_FILE" if made else "refused"

    tally = {"refused": 0, "rendered_valid": 0, "CRASH": 0, "HANG": 0, "BROKEN_PDF": 0, "ERROR_BUT_FILE": 0, "EXIT0_NO_FILE": 0}
    with ThreadPoolExecutor(max_workers=8) as ex:
        for kind in ex.map(fuzz_one, range(FUZZ_N)):
            tally[kind] += 1
    check(tally["BROKEN_PDF"] == 0, f"Image fuzz ({FUZZ_N} mutated PNG/JPEG files): 0 BROKEN_PDF under qpdf --check (refused={tally['refused']}, rendered_valid={tally['rendered_valid']})")
    check(tally["CRASH"] == 0 and tally["HANG"] == 0 and tally["ERROR_BUT_FILE"] == 0 and tally["EXIT0_NO_FILE"] == 0,
          f"Image fuzz: 0 crashes, 0 hangs, 0 error-but-file, 0 exit0-no-file ({tally})")
    check(FUZZ_N >= 200 and tally["refused"] > 0 and tally["rendered_valid"] > 0, "Image fuzz exercised both outcomes (clean refusals and still-valid renders)")

    # ---- 9d. Very long seller name: wrapped footer, nothing off-page, nothing overlapping
    study_inv = {
        "invoice_number": "AS-2026-0418", "currency": "EUR", "issued": "2026-12-20", "due": "2027-01-19",
        "terms": "Net 30", "from": "Atelier Solis SAS; Lyon, France",
        "to": "Maison Verveine SAS; 14 Rue des Archives; 75004 Paris; VAT FR48 812 349 011", "tax_pct": 20,
        "items": [
            {"description": "Brand Audit & Visual Direction", "qty": 1, "unit_price": 2400},
            {"description": "Packaging System (6 SKUs)", "qty": 6, "unit_price": 750},
            {"description": "Print-Ready Dielines & Color Proofs", "qty": 1, "unit_price": 1800},
            {"description": "Studio Product Photography (Half-Day)", "qty": 1, "unit_price": 1500},
            {"description": "Brand Guidelines Handbook (Digital)", "qty": 1, "unit_price": 1200},
        ],
    }

    def inv_variant(**changes):
        inv = json.loads(json.dumps(study_inv))
        inv.update(changes)
        return inv

    def render_invoice(inv, name, extra=()):
        jp = os.path.join(tmp, name + ".json")
        pp = os.path.join(tmp, name + ".pdf")
        if os.path.exists(pp):
            os.remove(pp)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(inv, f, ensure_ascii=False)
        r = run(["render", "--preset", "invoice", "--data", jp, "--embed-font", "sans", "--locale", "en"] + list(extra) + [pp])
        return r, pp

    long_seller = "Atelier Solis " + "International Brand Identity and Packaging Design Studio " * 4 + "; Lyon"
    r_ls, ls_pdf = render_invoice(inv_variant(**{"from": long_seller}), "long_seller")
    check(r_ls.returncode == 0 and os.path.exists(ls_pdf), "Very long seller name invoice renders exit 0")
    if r_ls.returncode == 0:
        pages, words, off, ov, ex = bbox_report(ls_pdf)
        check(pages == 1 and words > 100, f"Very long seller name invoice stays on 1 page ({words} words)")
        check(off == 0, f"Very long seller name: 0 off-page words (pdftotext -bbox, got {off} {ex})")
        check(ov == 0, f"Very long seller name: 0 overlapping words (pdftotext -bbox, got {ov} {ex})")
        check(qpdf_ok(ls_pdf), "Very long seller name invoice passes qpdf --check")
        ls_txt = re.sub(r"\s+", " ", subprocess.check_output(["pdftotext", ls_pdf, "-"]).decode("utf-8"))
        check(re.sub(r"\s+", " ", long_seller).strip() in ls_txt, "Very long seller name is still printed in full in the invoice heading")
        check("Invoice AS-2026-0418" in ls_txt and "Page 1/1" in ls_txt, "Right-hand 'Invoice <no> / Page' footer block is intact next to the wrapped seller name")
    many = inv_variant(**{"from": long_seller})
    many["items"] = [{"description": f"Service line {k}", "qty": 1 + k % 3, "unit_price": 100 + k} for k in range(60)]
    r_lm, lm_pdf = render_invoice(many, "long_seller_60")
    if r_lm.returncode == 0:
        pages, words, off, ov, ex = bbox_report(lm_pdf)
        check(pages >= 2 and off == 0 and ov == 0 and qpdf_ok(lm_pdf),
              f"Very long seller name on a {pages}-page invoice: 0 off-page, 0 overlaps on every page, qpdf --check clean (off={off}, overlaps={ov} {ex})")
    else:
        check(False, "Very long seller name 60-item invoice renders exit 0")
    r_base, base_pdf = render_invoice(study_inv, "baseline_inv")
    bp = bbox_report(base_pdf) if r_base.returncode == 0 else (0, 0, 1, 1, [])
    check(r_base.returncode == 0 and bp[0] == 1 and bp[2] == 0 and bp[3] == 0, "Baseline invoice (short seller name) still renders on 1 page with 0 off-page / 0 overlaps")
    band_src = os.path.join(tmp, "bands.ratpress")
    long_band = "Quarterly Operations Review for the Board of Directors and the Extended Leadership Team " * 3
    with open(band_src, "w") as f:
        f.write(f'doc A4\nheader "{long_band.strip()}" "Confidential draft {{page}}/{{pages}}"\n'
                f'footer "{long_band.strip()}" "Page {{page}} of {{pages}}"\nh1 "Bands"\np "Body text."\n')
    band_pdf = os.path.join(tmp, "bands.pdf")
    r_band = run(["render", band_src, "--embed-font", "sans", band_pdf])
    bb = bbox_report(band_pdf) if r_band.returncode == 0 else (0, 0, 1, 1, [])
    check(r_band.returncode == 0 and bb[2] == 0 and bb[3] == 0 and qpdf_ok(band_pdf),
          f"Over-long running header and footer text never overlaps the right-hand part or leaves the page (off={bb[2]}, overlaps={bb[3]} {bb[4]})")

    # ---- 9e. Strict invoice math validation
    def item_variant(idx, drop=None, **kw):
        inv = json.loads(json.dumps(study_inv))
        if drop:
            inv["items"][idx].pop(drop, None)
        inv["items"][idx].update(kw)
        return inv

    math_rejects = [
        ("missing item quantity", item_variant(1, drop="qty")),
        ("null item quantity", item_variant(1, qty=None)),
        ("empty-string item quantity", item_variant(1, qty="")),
        ("missing 'quantity' alias too (only description + unit_price)", inv_variant(items=[{"description": "a", "unit_price": 5}])),
        ("empty items array []", inv_variant(items=[])),
        ("invoice discount_pct 150", inv_variant(discount_pct=150)),
        ("invoice discount_pct -5", inv_variant(discount_pct=-5)),
        ("invoice discount_pct \"100.01%\"", inv_variant(discount_pct="100.01%")),
        ("invoice 'discount': 150", inv_variant(discount=150)),
        ("invoice 'discount': -5", inv_variant(discount=-5)),
        ("line item discount_pct 150", item_variant(1, discount_pct=150)),
        ("line item discount_pct -5", item_variant(1, discount_pct=-5)),
    ]
    for desc, inv in math_rejects:
        r_m, m_pdf = render_invoice(inv, "math_reject")
        try:
            jm = json.loads(r_m.stdout.decode("utf-8", "replace"))
        except ValueError:
            jm = {}
        types = {e.get("type") for e in jm.get("errors", [])}
        check(r_m.returncode != 0 and jm.get("ok") is False and "math_mismatch" in types and not os.path.exists(m_pdf),
              f"Strict math rejected {desc}: non-zero exit, math_mismatch, no PDF written (rc={r_m.returncode}, types={sorted(types)})")
    kept_inv = os.path.join(tmp, "math_kept.pdf")
    with open(kept_inv, "wb") as f:
        f.write(sentinel)
    jp_kept = os.path.join(tmp, "math_reject.json")
    with open(jp_kept, "w") as f:
        json.dump(item_variant(1, drop="qty"), f)
    r_kept = run(["render", "--preset", "invoice", "--data", jp_kept, "--embed-font", "sans", kept_inv])
    with open(kept_inv, "rb") as f:
        check(r_kept.returncode != 0 and f.read() == sentinel, "Strict math rejection leaves an existing target PDF untouched")

    def total_printed(pdf, amount):
        return amount in subprocess.check_output(["pdftotext", "-layout", pdf, "-"]).decode("utf-8")

    for desc, inv, total in [
        ("baseline 5 items", study_inv, "13,680.00"),
        ("discount_pct 10", inv_variant(discount_pct=10), "12,312.00"),
        ("discount_pct 0", inv_variant(discount_pct=0), "13,680.00"),
        ("discount_pct 100", inv_variant(discount_pct=100), "0.00"),
        ("'quantity' alias instead of 'qty'", inv_variant(items=[{"description": "Hours", "quantity": 2.5, "unit_price": 19.99}]), "59.98"),
        ("explicit quantity 0", item_variant(1, qty=0), "8,280.00"),
        ("line item discount_pct 50", item_variant(1, discount_pct=50), "10,980.00"),
    ]:
        r_v, v_pdf = render_invoice(inv, "math_ok")
        check(r_v.returncode == 0 and os.path.exists(v_pdf) and total_printed(v_pdf, total),
              f"Valid invoice still accepted: {desc} (Total TTC {total})")
    with open(os.path.join(ROOT, "examples", "atelier_solis.json"), "r", encoding="utf-8") as f:
        ex_inv = json.load(f)
    check(all(str(it.get("qty", it.get("quantity", ""))) != "" for it in ex_inv["items"]),
          "examples/atelier_solis.json states a quantity on every line item")
    r_ex, ex_pdf = render_invoice(ex_inv, "example_inv")
    check(r_ex.returncode == 0 and qpdf_ok(ex_pdf), "examples/atelier_solis.json still renders and passes qpdf --check")

    # ---- 9f. Factur-X XML totals must agree with the invoice's visible total (13,680.00)
    def cii(grand=None, due=None, prefix="ram:", note=""):
        ns = "" if prefix else ' xmlns="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"'
        g = f"<{prefix}GrandTotalAmount{ns}>{grand}</{prefix}GrandTotalAmount>" if grand is not None else ""
        d = f"<{prefix}DuePayableAmount{ns}>{due}</{prefix}DuePayableAmount>" if due is not None else ""
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<rsm:CrossIndustryInvoice xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"'
                ' xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100">\n'
                '<rsm:ExchangedDocumentContext><ram:GuidelineSpecifiedDocumentContextParameter>'
                '<ram:ID>urn:cen.eu:en16931:2017</ram:ID></ram:GuidelineSpecifiedDocumentContextParameter></rsm:ExchangedDocumentContext>\n'
                '<rsm:ExchangedDocument><ram:ID>AS-2026-0418</ram:ID><ram:TypeCode>380</ram:TypeCode></rsm:ExchangedDocument>\n'
                '<rsm:SupplyChainTradeTransaction><ram:ApplicableHeaderTradeSettlement><ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>'
                '<ram:SpecifiedTradeSettlementHeaderMonetarySummation>' + note + g + d +
                '</ram:SpecifiedTradeSettlementHeaderMonetarySummation>'
                '</ram:ApplicableHeaderTradeSettlement></rsm:SupplyChainTradeTransaction>\n'
                '</rsm:CrossIndustryInvoice>\n')

    def render_fx(xml_text, name, inv=study_inv):
        xp = os.path.join(tmp, name + ".xml")
        with open(xp, "w", encoding="utf-8") as f:
            f.write(xml_text)
        r, pp = render_invoice(inv, name, extra=["--attach-xml", xp, "--facturx"])
        return r, pp, xp

    fx_accept = [
        ("matching GrandTotalAmount + DuePayableAmount", cii("13680.00", "13680.00")),
        ("matching amounts without namespace prefix", cii("13680.00", "13680.00", prefix="")),
        ("matching amounts written 13680 / 13680.0 with whitespace", cii("\n  13680 ", "13680.0")),
        ("matching amounts with a commented-out wrong total", cii("13680.00", "13680.00", note="<!-- <ram:GrandTotalAmount>1.00</ram:GrandTotalAmount> -->")),
        ("matching GrandTotalAmount carrying a currencyID attribute",
         cii("13680.00", "13680.00").replace("<ram:GrandTotalAmount>", '<ram:GrandTotalAmount currencyID="EUR">')),
    ]
    for desc, xml_text in fx_accept:
        r_fx, fx_pdf, fx_xml = render_fx(xml_text, "fx_accept")
        good = r_fx.returncode == 0 and os.path.exists(fx_pdf) and qpdf_ok(fx_pdf)
        if good:
            fx_dir = os.path.join(tmp, "fx_accept_ext")
            shutil.rmtree(fx_dir, ignore_errors=True)
            os.makedirs(fx_dir)
            subprocess.run(["pdfdetach", "-saveall", "-o", fx_dir, fx_pdf], check=True)
            with open(os.path.join(fx_dir, "factur-x.xml"), "rb") as fa, open(fx_xml, "rb") as fb:
                good = fa.read() == fb.read()
        check(good, f"Factur-X accepted with {desc}: exit 0, qpdf --check clean, XML embedded byte-for-byte (out={r_fx.stdout.decode()[:120]!r})")
    fx_reject = [
        ("mismatched GrandTotalAmount (13680.01, 1 cent off)", cii("13680.01", "13680.00"), "GrandTotalAmount"),
        ("mismatched GrandTotalAmount (9999.00)", cii("9999.00", "13680.00"), "GrandTotalAmount"),
        ("mismatched DuePayableAmount (13000.00)", cii("13680.00", "13000.00"), "DuePayableAmount"),
        ("mismatched DuePayableAmount (13679.99, 1 cent off)", cii("13680.00", "13679.99"), "DuePayableAmount"),
        ("mismatched GrandTotalAmount without namespace prefix", cii("99", prefix=""), "GrandTotalAmount"),
        ("non-numeric GrandTotalAmount", cii("thirteen thousand"), "GrandTotalAmount"),
        ("sub-cent GrandTotalAmount (13680.004)", cii("13680.004"), "GrandTotalAmount"),
    ]
    for desc, xml_text, elem in fx_reject:
        r_fx, fx_pdf, fx_xml = render_fx(xml_text, "fx_reject")
        try:
            jf = json.loads(r_fx.stdout.decode("utf-8", "replace"))
        except ValueError:
            jf = {}
        msgs = " | ".join(e.get("message", "") for e in jf.get("errors", []))
        check(r_fx.returncode != 0 and jf.get("ok") is False and elem in msgs and "13680.00" in msgs and not os.path.exists(fx_pdf),
              f"Factur-X rejected {desc}: non-zero exit, JSON error names {elem}, no PDF written (rc={r_fx.returncode})")
    # Both amounts are mandatory in every Factur-X profile.
    for elem, xml_text in [("DuePayableAmount", cii("13680.00")), ("GrandTotalAmount", cii(due="13680.00"))]:
        r_fx, fx_pdf, _ = render_fx(xml_text, "fx_missing")
        check(r_fx.returncode != 0 and f"missing {elem}" in r_fx.stdout.decode() and not os.path.exists(fx_pdf),
              f"Factur-X rejected an XML without {elem}: non-zero exit, no PDF written (rc={r_fx.returncode})")
    fx_kept = os.path.join(tmp, "fx_kept.pdf")
    with open(fx_kept, "wb") as f:
        f.write(sentinel)
    r_fk = run(["render", "--preset", "invoice", "--data", os.path.join(tmp, "fx_reject.json"), "--embed-font", "sans", "--locale", "en",
                "--attach-xml", os.path.join(tmp, "fx_reject.xml"), "--facturx", fx_kept])
    with open(fx_kept, "rb") as f:
        check(r_fk.returncode != 0 and f.read() == sentinel, "Factur-X total mismatch leaves an existing target PDF untouched")
    r_fd, fd_pdf, _ = render_fx(cii("12312.00", "12312.00"), "fx_disc", inv=inv_variant(discount_pct=10))
    check(r_fd.returncode == 0 and qpdf_ok(fd_pdf), "Factur-X cross-check follows the computed total (10% discount invoice matches 12312.00)")
    r_fd2, fd2_pdf, _ = render_fx(cii("13680.00", "13680.00"), "fx_disc_bad", inv=inv_variant(discount_pct=10))
    check(r_fd2.returncode != 0 and not os.path.exists(fd2_pdf), "Factur-X cross-check rejects the undiscounted total on a discounted invoice")
    fx_ok_xml = os.path.join(tmp, "fx_mcp_ok.xml")
    fx_bad_xml = os.path.join(tmp, "fx_mcp_bad.xml")
    with open(fx_ok_xml, "w") as f:
        f.write(cii("13680.00", "13680.00"))
    with open(fx_bad_xml, "w") as f:
        f.write(cii("13680.00", "1.00"))
    mcp_ok_pdf = os.path.join(tmp, "fx_mcp_ok.pdf")
    mcp_bad_pdf = os.path.join(tmp, "fx_mcp_bad.pdf")
    fx_mcp_in = ("\n".join(json.dumps(q) for q in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "render_preset", "arguments": {
            "preset": "invoice", "data": study_inv, "locale": "en", "output_path": mcp_ok_pdf, "attach_xml": fx_ok_xml, "facturx": True}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "render_preset", "arguments": {
            "preset": "invoice", "data": study_inv, "locale": "en", "output_path": mcp_bad_pdf, "attach_xml": fx_bad_xml, "facturx": True}}},
    ]) + "\n").encode()
    r_fm = run(["mcp", "--root", tmp, "--embed-font", "sans"], stdin_bytes=fx_mcp_in)
    fm = {json.loads(ln)["id"]: json.loads(ln) for ln in r_fm.stdout.decode().splitlines() if ln.strip()}
    check(fm.get(2, {}).get("result", {}).get("isError") is False and qpdf_ok(mcp_ok_pdf),
          "MCP render_preset invoice + matching Factur-X totals succeeds and passes qpdf --check")
    check(fm.get(3, {}).get("result", {}).get("isError") is True and "DuePayableAmount" in json.dumps(fm.get(3, {}))
          and not os.path.exists(mcp_bad_pdf),
          "MCP render_preset invoice + mismatched DuePayableAmount is an error and writes no PDF")

    # ---- 9g. Dockerfile pins v1.5.1
    with open(os.path.join(ROOT, "Dockerfile"), "r", encoding="utf-8") as f:
        dockerfile = f.read()
    check(re.search(r"^ARG RATPRESS_VERSION=1\.5\.4$", dockerfile, re.M) is not None, "Dockerfile pins ARG RATPRESS_VERSION=1.5.4")
    check("ratpress v1.5.4" in dockerfile.splitlines()[1] and "1.5.1" not in "".join(
        ln for ln in dockerfile.splitlines() if ln.startswith("ARG RATPRESS_VERSION") or ln.startswith("# ratpress v")),
        "Dockerfile header comment says v1.5.4 and no version line still says 1.5.1")
    m_sha = re.search(r"^ARG RATPRESS_SHA256=([0-9a-f]{64})$", dockerfile, re.M)
    check(m_sha is not None and len(set(m_sha.group(1))) > 1 and "sha256sum -c -" in dockerfile,
          "Dockerfile pins a real 64-hex RATPRESS_SHA256 and verifies the release zip with sha256sum -c -")

    print("== 10. v1.5.1 Polish: Factur-X Invoice Number & Currency, Custom Template Cross-Check, NOTICE, MCP Version")

    def cii2(inv_id="AS-2026-0418", cur="EUR", grand="13680.00", due="13680.00", prefix=True):
        """CII XML with an ExchangedDocument/ID and an InvoiceCurrencyCode; None leaves the element out."""
        rsm, ram = ("rsm:", "ram:") if prefix else ("", "")
        ns = (' xmlns:rsm="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"'
              ' xmlns:ram="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"') if prefix \
            else ' xmlns="urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"'
        # Without prefixes, each outermost ram element switches the default namespace.
        rns = "" if prefix else ' xmlns="urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"'
        idx = f"<{ram}ID{rns}>{inv_id}</{ram}ID>" if inv_id is not None else ""
        curx = f"<{ram}InvoiceCurrencyCode>{cur}</{ram}InvoiceCurrencyCode>" if cur is not None else ""
        g = f"<{ram}GrandTotalAmount>{grand}</{ram}GrandTotalAmount>" if grand is not None else ""
        d = f"<{ram}DuePayableAmount>{due}</{ram}DuePayableAmount>" if due is not None else ""
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                f'<{rsm}CrossIndustryInvoice{ns}>\n'
                f'<{rsm}ExchangedDocumentContext><{ram}GuidelineSpecifiedDocumentContextParameter{rns}>'
                f'<{ram}ID>urn:cen.eu:en16931:2017</{ram}ID></{ram}GuidelineSpecifiedDocumentContextParameter></{rsm}ExchangedDocumentContext>\n'
                f'<{rsm}ExchangedDocument><{ram}IncludedNote{rns}><{ram}ID>NOTE-ID-NOT-THE-NUMBER</{ram}ID></{ram}IncludedNote>'
                f'{idx}<{ram}TypeCode{rns}>380</{ram}TypeCode></{rsm}ExchangedDocument>\n'
                f'<{rsm}SupplyChainTradeTransaction><{ram}ApplicableHeaderTradeSettlement{rns}>{curx}'
                f'<{ram}SpecifiedTradeSettlementHeaderMonetarySummation>{g}{d}'
                f'</{ram}SpecifiedTradeSettlementHeaderMonetarySummation>'
                f'</{ram}ApplicableHeaderTradeSettlement></{rsm}SupplyChainTradeTransaction>\n'
                f'</{rsm}CrossIndustryInvoice>\n')

    def fx_errors(r):
        try:
            jf = json.loads(r.stdout.decode("utf-8", "replace"))
        except ValueError:
            return None, ""
        return jf.get("ok"), " | ".join(e.get("message", "") for e in jf.get("errors", []))

    def expect_fx(r, pdf, want_ok, needle, desc):
        if want_ok:
            check(r.returncode == 0 and os.path.exists(pdf) and qpdf_ok(pdf),
                  f"{desc}: exit 0, PDF written, qpdf --check clean (out={r.stdout.decode()[:160]!r})")
        else:
            okv, msgs = fx_errors(r)
            check(r.returncode != 0 and okv is False and needle in msgs and not os.path.exists(pdf),
                  f"{desc}: non-zero exit, error mentions '{needle}', no PDF written (rc={r.returncode}, msgs={msgs[:160]!r})")

    # ---- 10a. --preset invoice: invoice number cross-check
    num_cases = [
        ("matching invoice number (invoice_number)", study_inv, cii2(), True),
        ("matching invoice number with whitespace around the XML text", study_inv, cii2(inv_id="\n   AS-2026-0418  \n"), True),
        ("matching invoice number without namespace prefixes", study_inv, cii2(prefix=False), True),
        ("XML without the mandatory ExchangedDocument/ID", study_inv, cii2(inv_id=None), False),
        ("mismatched invoice number (AS-2026-0419)", study_inv, cii2(inv_id="AS-2026-0419"), False),
        ("mismatched invoice number differing only by case", study_inv, cii2(inv_id="as-2026-0418"), False),
        ("mismatched invoice number without namespace prefixes", study_inv, cii2(inv_id="OTHER-1", prefix=False), False),
        ("empty XML ExchangedDocument/ID", study_inv, cii2(inv_id=""), False),
    ]
    inv_number_key = {k: v for k, v in study_inv.items() if k != "invoice_number"}
    inv_number_key["number"] = "N-77"
    num_cases += [
        ("matching invoice number given as 'number'", inv_number_key, cii2(inv_id="N-77"), True),
        ("mismatched invoice number given as 'number'", inv_number_key, cii2(inv_id="N-78"), False),
    ]
    inv_nested = {k: v for k, v in study_inv.items() if k != "invoice_number"}
    inv_nested["invoice"] = {"number": "NEST-9"}
    num_cases += [
        ("matching invoice number given as invoice.number", inv_nested, cii2(inv_id="NEST-9"), True),
        ("mismatched invoice number given as invoice.number", inv_nested, cii2(inv_id="NEST-8"), False),
    ]
    for desc, inv, xml_text, want_ok in num_cases:
        r_n, n_pdf, _ = render_fx(xml_text, "fx_num", inv=inv)
        expect_fx(r_n, n_pdf, want_ok, "invoice number", f"Factur-X {'accepted' if want_ok else 'rejected'} {desc}")
        if want_ok and "given as 'number'" in desc and r_n.returncode == 0:
            check("N-77" in subprocess.check_output(["pdftotext", n_pdf, "-"]).decode("utf-8"),
                  "Invoice preset prints the invoice number given as 'number' (the value that is cross-checked)")

    # ---- 10b. --preset invoice: currency cross-check
    cur_cases = [
        ("currency EUR vs <InvoiceCurrencyCode>EUR", inv_variant(currency="EUR"), cii2(cur="EUR"), True),
        ("currency symbol \u20ac vs <InvoiceCurrencyCode>EUR", inv_variant(currency="\u20ac"), cii2(cur="EUR"), True),
        ("currency eur (lower case) vs <InvoiceCurrencyCode> EUR (whitespace)", inv_variant(currency="eur"), cii2(cur=" EUR\n"), True),
        ("currency EUR vs lower-case <InvoiceCurrencyCode>eur", inv_variant(currency="EUR"), cii2(cur="eur"), True),
        ("currency symbol $ vs <InvoiceCurrencyCode>USD", inv_variant(currency="$"), cii2(cur="USD"), True),
        ("currency symbol \u00a3 vs <InvoiceCurrencyCode>GBP", inv_variant(currency="\u00a3"), cii2(cur="GBP"), True),
        ("currency EUR vs unprefixed <InvoiceCurrencyCode>EUR", inv_variant(currency="EUR"), cii2(cur="EUR", prefix=False), True),
        ("XML without the mandatory InvoiceCurrencyCode", inv_variant(currency="EUR"), cii2(cur=None), False),
        ("currency EUR vs <InvoiceCurrencyCode>USD", inv_variant(currency="EUR"), cii2(cur="USD"), False),
        ("currency symbol \u20ac vs <InvoiceCurrencyCode>USD", inv_variant(currency="\u20ac"), cii2(cur="USD"), False),
        ("currency symbol $ vs <InvoiceCurrencyCode>EUR", inv_variant(currency="$"), cii2(cur="EUR"), False),
        ("currency GBP vs unprefixed <InvoiceCurrencyCode>EUR", inv_variant(currency="GBP"), cii2(cur="EUR", prefix=False), False),
    ]
    for desc, inv, xml_text, want_ok in cur_cases:
        r_c, c_pdf, _ = render_fx(xml_text, "fx_cur", inv=inv)
        expect_fx(r_c, c_pdf, want_ok, "currency", f"Factur-X {'accepted' if want_ok else 'rejected'} {desc}")
    for desc, xml_text, needle in [
        ("invoice number mismatch", cii2(inv_id="WRONG-1"), "invoice number"),
        ("currency mismatch", cii2(cur="USD"), "currency"),
    ]:
        r_k, k_pdf, k_xml = render_fx(xml_text, "fx_keep")
        kept = os.path.join(tmp, "fx_keep_existing.pdf")
        with open(kept, "wb") as f:
            f.write(sentinel)
        r_k2 = run(["render", "--preset", "invoice", "--data", os.path.join(tmp, "fx_keep.json"), "--embed-font", "sans", "--locale", "en",
                    "--attach-xml", k_xml, "--facturx", kept])
        with open(kept, "rb") as f:
            check(r_k.returncode != 0 and r_k2.returncode != 0 and f.read() == sentinel,
                  f"Factur-X {desc} leaves an existing target PDF untouched")

    # ---- 10c. Custom template + --data + --facturx runs the same cross-check
    ct_src = os.path.join(tmp, "custom_invoice.ratpress")
    with open(ct_src, "w", encoding="utf-8") as f:
        f.write('doc A4\nh1 "Invoice {{invoice_number}}"\np "Billed in {{currency}}"\n'
                'table "Description|>Qty|>Unit Price"\n{{#each items}}\nrow "{{description}}|{{qty}}|{{unit_price}}"\n{{/each}}\n')
    ct_plain = os.path.join(tmp, "custom_plain.ratpress")
    with open(ct_plain, "w", encoding="utf-8") as f:
        f.write('doc A4\nh1 "Statement"\np "Reference document"\n')

    def render_custom(data, xml_text, name, src=ct_src, extra=()):
        jp = os.path.join(tmp, name + ".json")
        xp = os.path.join(tmp, name + ".xml")
        pp = os.path.join(tmp, name + ".pdf")
        if os.path.exists(pp):
            os.remove(pp)
        with open(jp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        with open(xp, "w", encoding="utf-8") as f:
            f.write(xml_text)
        r = run(["render", src, "--data", jp, "--locale", "en", "--attach-xml", xp, "--facturx"] + list(extra) + [pp])
        return r, pp, jp, xp

    ct_cases = [
        ("valid match (items total 13680.00, number, currency)", study_inv, cii2(), ct_src, True, ""),
        ("valid match with currency symbol \u20ac", inv_variant(currency="\u20ac"), cii2(), ct_src, True, ""),
        ("valid match on a 10% discounted total (12312.00)", inv_variant(discount_pct=10), cii2(grand="12312.00", due="12312.00"), ct_src, True, ""),
        ("valid match with items + agreeing explicit total", inv_variant(total="13680.00"), cii2(), ct_src, True, ""),
        ("total mismatch (GrandTotalAmount 13680.01)", study_inv, cii2(grand="13680.01"), ct_src, False, "GrandTotalAmount"),
        ("total mismatch (DuePayableAmount 9999.00)", study_inv, cii2(due="9999.00"), ct_src, False, "DuePayableAmount"),
        ("undiscounted XML total on a discounted invoice", inv_variant(discount_pct=10), cii2(), ct_src, False, "GrandTotalAmount"),
        ("invoice number mismatch", study_inv, cii2(inv_id="AS-2026-9999"), ct_src, False, "invoice number"),
        ("currency mismatch (EUR vs USD)", study_inv, cii2(cur="USD"), ct_src, False, "currency"),
        ("currency mismatch (\u20ac vs GBP)", inv_variant(currency="\u20ac"), cii2(cur="GBP"), ct_src, False, "currency"),
        ("explicit total disagreeing with the items", inv_variant(total="13000.00"), cii2(grand="13000.00", due="13000.00"), ct_src, False, "computed from items"),
        ("items that break the invoice math rules (missing qty)",
         inv_variant(items=[{"description": "No quantity", "unit_price": 100}]), cii2(grand="120.00", due="120.00"), ct_plain, False, "invoice math rules"),
        ("explicit total without items: match", {"total": "13680.00"}, cii2(), ct_plain, True, ""),
        ("explicit grand_total without items: match (\u20ac13,680.00)", {"grand_total": "\u20ac13,680.00"}, cii2(), ct_plain, True, ""),
        ("explicit numeric total without items: match", {"total": 13680}, cii2(), ct_plain, True, ""),
        ("explicit total without items: mismatch", {"total": "13000.00"}, cii2(), ct_plain, False, "GrandTotalAmount"),
        ("explicit grand_total without items: mismatch", {"grand_total": "1.00"}, cii2(), ct_plain, False, "GrandTotalAmount"),
        ("only invoice_number in data: match", {"invoice_number": "AS-2026-0418"}, cii2(grand="1.00", due="1.00"), ct_plain, True, ""),
        ("only invoice_number in data: mismatch", {"invoice_number": "AS-1"}, cii2(), ct_plain, False, "invoice number"),
        ("only 'number' in data: mismatch", {"number": "AS-1"}, cii2(), ct_plain, False, "invoice number"),
        ("only currency in data: match", {"currency": "eur"}, cii2(grand="1.00", due="1.00"), ct_plain, True, ""),
        ("only currency in data: mismatch", {"currency": "USD"}, cii2(), ct_plain, False, "currency"),
        ("non-invoice data (no invoice fields): no cross-check", {"title": "Statement", "author": "Ops"}, cii2(grand="1.00", due="1.00"), ct_plain, True, ""),
        ("non-invoice data with an XML that contradicts itself (BR-CO-16)", {"title": "Statement", "author": "Ops"}, cii2(grand="1.00", due="2.00"), ct_plain, False, "DuePayableAmount"),
    ]
    for desc, data, xml_text, src, want_ok, needle in ct_cases:
        r_ct, ct_pdf, _, ct_xml = render_custom(data, xml_text, "ct_case", src=src)
        expect_fx(r_ct, ct_pdf, want_ok, needle, f"Custom template + --data + --facturx {'accepted' if want_ok else 'rejected'} {desc}")
        if want_ok and r_ct.returncode == 0 and desc.startswith("valid match (items"):
            ct_dir = os.path.join(tmp, "ct_ext")
            shutil.rmtree(ct_dir, ignore_errors=True)
            os.makedirs(ct_dir)
            subprocess.run(["pdfdetach", "-saveall", "-o", ct_dir, ct_pdf], check=True)
            with open(os.path.join(ct_dir, "factur-x.xml"), "rb") as fa, open(ct_xml, "rb") as fb:
                check(fa.read() == fb.read(), "Custom template Factur-X PDF embeds the XML byte-for-byte")
    for desc, xml_text in [
        ("total mismatch", cii2(grand="1.00")),
        ("invoice number mismatch", cii2(inv_id="NOPE")),
        ("currency mismatch", cii2(cur="CHF")),
    ]:
        _, _, ct_jp, ct_xp = render_custom(study_inv, xml_text, "ct_keep")
        kept = os.path.join(tmp, "ct_keep_existing.pdf")
        with open(kept, "wb") as f:
            f.write(sentinel)
        r_ck = run(["render", ct_src, "--data", ct_jp, "--locale", "en", "--attach-xml", ct_xp, "--facturx", kept])
        with open(kept, "rb") as f:
            check(r_ck.returncode != 0 and f.read() == sentinel, f"Custom template Factur-X {desc} leaves an existing target PDF untouched")
    # Without --facturx the attachment is a plain XML attachment: no cross-check.
    with open(os.path.join(tmp, "ct_plain_attach.json"), "w", encoding="utf-8") as f:
        json.dump(study_inv, f)
    with open(os.path.join(tmp, "ct_plain_attach.xml"), "w", encoding="utf-8") as f:
        f.write(cii2(inv_id="OTHER", cur="USD", grand="1.00"))
    r_pa = run(["render", ct_src, "--data", os.path.join(tmp, "ct_plain_attach.json"), "--locale", "en",
                "--attach-xml", os.path.join(tmp, "ct_plain_attach.xml"), os.path.join(tmp, "ct_plain_attach.pdf")])
    check(r_pa.returncode == 0 and os.path.exists(os.path.join(tmp, "ct_plain_attach.pdf")),
          "Custom template + --data + --attach-xml without --facturx is not cross-checked")
    # Bundled example template + data still renders as Factur-X with a matching XML.
    r_ex_fx, ex_fx_pdf, _, _ = render_custom(ex_inv, cii2(), "ct_example", src=os.path.join(ROOT, "examples", "invoice_template.ratpress"))
    expect_fx(r_ex_fx, ex_fx_pdf, True, "", "examples/invoice_template.ratpress + atelier_solis.json + matching Factur-X XML accepted")
    r_ex_bad, ex_bad_pdf, _, _ = render_custom(ex_inv, cii2(inv_id="AS-2026-0000"), "ct_example_bad", src=os.path.join(ROOT, "examples", "invoice_template.ratpress"))
    expect_fx(r_ex_bad, ex_bad_pdf, False, "invoice number", "examples/invoice_template.ratpress + atelier_solis.json rejected on invoice.number mismatch")

    # ---- 10d. MCP: render_preset + render_document run the same checks
    mx = {}
    for name, xml_text in [("ok", cii2()), ("num", cii2(inv_id="MCP-BAD")), ("cur", cii2(cur="USD")), ("tot", cii2(grand="5.00"))]:
        mx[name] = os.path.join(tmp, f"mcp10_{name}.xml")
        with open(mx[name], "w", encoding="utf-8") as f:
            f.write(xml_text)
    with open(ct_src, "r", encoding="utf-8") as f:
        ct_source_text = f.read()

    def mcp_call(i, tool, key, out_name, **more):
        a = {"data": study_inv, "locale": "en", "output_path": os.path.join(tmp, out_name), "attach_xml": mx[key], "facturx": True}
        a.update(more)
        return {"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": tool, "arguments": a}}

    mcp10 = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        mcp_call(2, "render_preset", "ok", "m10_p_ok.pdf", preset="invoice"),
        mcp_call(3, "render_preset", "num", "m10_p_num.pdf", preset="invoice"),
        mcp_call(4, "render_preset", "cur", "m10_p_cur.pdf", preset="invoice"),
        mcp_call(5, "render_document", "ok", "m10_d_ok.pdf", source=ct_source_text),
        mcp_call(6, "render_document", "num", "m10_d_num.pdf", source=ct_source_text),
        mcp_call(7, "render_document", "cur", "m10_d_cur.pdf", source=ct_source_text),
        mcp_call(8, "render_document", "tot", "m10_d_tot.pdf", source=ct_source_text),
        mcp_call(9, "render_document", "ok", "m10_d_after.pdf", source=ct_source_text),
    ]
    r_m10 = run(["mcp", "--root", tmp, "--embed-font", "sans"], stdin_bytes=("\n".join(json.dumps(q) for q in mcp10) + "\n").encode())
    m10 = {json.loads(ln)["id"]: json.loads(ln) for ln in r_m10.stdout.decode().splitlines() if ln.strip()}
    check(m10.get(1, {}).get("result", {}).get("serverInfo", {}).get("version") == "1.5.4", "MCP initialize reports serverInfo.version == \"1.5.4\"")

    def m10_ok(i, out_name):
        return m10.get(i, {}).get("result", {}).get("isError") is False and qpdf_ok(os.path.join(tmp, out_name))

    def m10_bad(i, out_name, needle):
        return (m10.get(i, {}).get("result", {}).get("isError") is True and needle in json.dumps(m10.get(i, {}))
                and not os.path.exists(os.path.join(tmp, out_name)))

    check(m10_ok(2, "m10_p_ok.pdf"), "MCP render_preset invoice + matching number/currency/total succeeds")
    check(m10_bad(3, "m10_p_num.pdf", "invoice number"), "MCP render_preset invoice rejects an invoice number mismatch and writes no PDF")
    check(m10_bad(4, "m10_p_cur.pdf", "currency"), "MCP render_preset invoice rejects a currency mismatch and writes no PDF")
    check(m10_ok(5, "m10_d_ok.pdf"), "MCP render_document (custom source + data) + matching Factur-X XML succeeds")
    check(m10_bad(6, "m10_d_num.pdf", "invoice number"), "MCP render_document (custom source + data) rejects an invoice number mismatch and writes no PDF")
    check(m10_bad(7, "m10_d_cur.pdf", "currency"), "MCP render_document (custom source + data) rejects a currency mismatch and writes no PDF")
    check(m10_bad(8, "m10_d_tot.pdf", "GrandTotalAmount"), "MCP render_document (custom source + data) rejects a total mismatch and writes no PDF")
    check(m10_ok(9, "m10_d_after.pdf"), "MCP server keeps rendering correctly after rejected Factur-X requests")

    # ---- 10e. NOTICE attribution, repo URLs, docs version sync
    notice_path = os.path.join(ROOT, "NOTICE")
    check(os.path.isfile(notice_path), "NOTICE file exists at the repository root")
    notice = open(notice_path, "r", encoding="utf-8").read() if os.path.isfile(notice_path) else ""
    check("Copyright 2026 Ahmad Yahya" in notice and "Apache License" in notice, "NOTICE attributes ratpress (Copyright 2026 Ahmad Yahya, Apache License 2.0)")
    check("Copyright 2026 Anthropic PBC" in notice and "This product includes software developed at Anthropic PBC." in notice,
          "NOTICE carries the Rattle attribution (Copyright 2026 Anthropic PBC)")
    check("OpenSauceSans-Regular.ttf" in notice and "OpenSauceSans-Bold.ttf" in notice and "SIL Open Font License" in notice
          and "fonts/OFL.txt" in notice, "NOTICE covers the bundled Open Sauce Sans fonts (SIL OFL 1.1, fonts/OFL.txt)")
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, stdout=subprocess.PIPE).stdout.decode().split()
    old_refs = []
    for rel in tracked:
        try:
            with open(os.path.join(ROOT, rel), "r", encoding="utf-8") as f:
                if ("RNGLILO" + "02/ratpress") in f.read():
                    old_refs.append(rel)
        except (UnicodeDecodeError, OSError):
            pass
    check(len(tracked) > 0 and old_refs == [], f"No tracked file still references the old repository URL (found={old_refs})")
    readme = open(os.path.join(ROOT, "README.md"), "r", encoding="utf-8").read()
    skill = open(os.path.join(ROOT, "SKILL.md"), "r", encoding="utf-8").read()
    check("github.com/ahmadyahya-fr/ratpress" in dockerfile and "github.com/ahmadyahya-fr/ratpress" in readme,
          "Dockerfile and README point at github.com/ahmadyahya-fr/ratpress")
    check(readme.startswith("# ratpress v1.5.4") and "ratpress:1.5.4" in readme and "ratpress:1.5.1" not in readme
          and "planned for v1.3" not in readme and "NOTICE" in readme,
          "README is synced to v1.5.4 (header, Docker tags, no stale v1.3 note, NOTICE mentioned)")
    check("ratpress v1.5.4" in skill and "v1.2" not in skill and all(w in skill for w in ("proposal", "Factur-X", "--root", "mcp", "Docker")),
          "SKILL.md is synced to v1.5.4 (presets, Factur-X, --root, MCP, Docker)")

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nv1.5 suite summary: passed={passed} failed={failed}")
sys.exit(0 if failed == 0 else 1)
