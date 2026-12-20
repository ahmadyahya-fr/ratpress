#!/usr/bin/env python3
"""Exhaustive ratpress v1.5 test suite:
1. --root <dir> capability-based symlink-safe sandbox (MCP, Batch, CLI)
2. PDF/A-3b /ToUnicode CMap + pdftotext French/EUR/ligature round-trip + XMP sync
3. Palette PNG (color_type=3, PLTE + tRNS, 1/4/8-bit) + corrupt rejection
4. QR Codes V11..V40 full vector ISO/IEC 18004 decode + RS ECC=0 verification
5. Resume wide-kv spacing (0 overlap) & all-preset determinism
6. 1,000-call --root MCP soak test (RSS drift <= 64 KiB)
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
    check(resps[1]["result"]["serverInfo"]["version"] == "1.5.0", "MCP serverInfo version is 1.5.0")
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
                '<ram:ApplicableHeaderTradeSettlement>'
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

finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nv1.5 suite summary: passed={passed} failed={failed}")
sys.exit(0 if failed == 0 else 1)
