#!/usr/bin/env python3
"""ratpress v1.5.2 test suite:
1. Characters outside Windows-1252 are rejected in every mode and no PDF is written
2. Windows-1252 text still renders, and round-trips through pdftotext
3. JSON reports name the loaded font
4. MCP mode requires --root, and --root confines every path a client can name
5. Non-root Dockerfile
6. Review regressions: attachment names, JSON-RPC ids, `font sans` under --root, diagnostics
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "ratpress")
FONT_REG = os.path.join(ROOT, "fonts", "OpenSauceSans-Regular.ttf")
XML = "<note>hi</note>"

passed = 0
failed = 0


def check(cond, msg, detail=""):
    global passed, failed
    if cond:
        passed += 1
        print(f"  \033[32mPASS\033[0m {msg}")
    else:
        failed += 1
        print(f"  \033[31mFAIL\033[0m {msg}" + (f"\n       {str(detail)[:600]}" if detail else ""))


def run(args, stdin=None, cwd=ROOT):
    if isinstance(stdin, str):
        stdin = stdin.encode("utf-8")
    return subprocess.run([BIN] + args, input=stdin if stdin is not None else b"", stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, cwd=cwd, timeout=30)


def write(path, content):
    with open(path, "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def batch(reqs, *args):
    r = run(["batch", *args], "\n".join(json.dumps(q, ensure_ascii=False) for q in reqs) + "\n")
    return r, [json.loads(ln) for ln in r.stdout.splitlines()]


def mcp(calls, root, *args, ascii_json=False):
    """Run (tool, arguments) calls in one server; return the decoded (isError, payload) pairs."""
    reqs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(calls)]
    r = run(["mcp", "--root", root, *args], "\n".join(json.dumps(q, ensure_ascii=ascii_json) for q in reqs) + "\n")
    out = [json.loads(ln) for ln in r.stdout.splitlines()]
    assert [o["id"] for o in out] == list(range(len(calls))), r
    return [(o["result"]["isError"], json.loads(o["result"]["content"][0]["text"])) for o in out]


def char_errs(rep):
    return [e for e in rep.get("errors", []) if e["type"] == "unsupported_char"]


def rejected(rep, char, field=None):
    cp = f"U+{ord(char):04X}"
    return rep["ok"] is False and any(
        e["codepoint"] == cp and cp in e["message"] and char in e["message"] and field in (None, e["field"])
        for e in char_errs(rep))


def invoice(name, desc="Conseil"):
    return {"number": "F-1", "currency": "EUR", "from": "Atelier", "client": {"name": name},
            "items": [{"description": desc, "qty": 1, "unit_price": "10.00"}]}


def preset_data(name):
    """For each preset, data with `name` in a nested field, and that field's JSON path."""
    return {
        "invoice": (invoice("ACME", name), "items[0].description"),
        "report": ({"title": "R", "sections": [{"heading": "S", "table": {"headers": ["A"], "rows": [[name]]}}]},
                   "sections[0].table.rows[0][0]"),
        "resume": ({"name": "N", "experience": [{"role": "R", "bullets": ["ok", name]}]}, "experience[0].bullets[1]"),
        "letter": ({"sender": {"name": "S"}, "recipient": {"name": name}, "paragraphs": ["Hi"]}, "recipient.name"),
        "proposal": ({"title": "T", "objectives": [name]}, "objectives[0]"),
    }


NAMES = {"Łukasz": "Ł", "Černý": "Č", "Çağrı": "ğ", "İpek": "İ"}
VALID = "François € £ é à ü — – ’ “ ”"

tmp = tempfile.mkdtemp(prefix="ratpress_v152_")
try:
    p = lambda n: os.path.join(tmp, n)
    pdf = p("out.pdf")

    print("== 1. Characters outside Windows-1252 are rejected, no PDF written")
    for name, bad in NAMES.items():
        src_text = f'doc A4\nh1 "Title"\np "Hello {name}"\n'
        src = write(p("bad.ratpress"), src_text)
        r = run(["render", src, pdf])
        rep = json.loads(r.stdout)
        check(r.returncode == 1 and rejected(rep, bad, "p") and char_errs(rep)[0]["line"] == 3 and not os.path.exists(pdf),
              f"CLI render rejects {name} (line 3, field p)", r.stdout)
        r = run(["check", src])
        check(r.returncode == 1 and rejected(json.loads(r.stdout), bad, "p"), f"CLI check rejects {name}", r.stdout)

        tpl = write(p("tpl.ratpress"), 'doc A4\np "{{client.name}}"\n')
        data = write(p("tpl.json"), json.dumps({"client": {"name": name}}, ensure_ascii=False))
        r = run(["render", tpl, "--data", data, pdf])
        check(r.returncode == 1 and rejected(json.loads(r.stdout), bad) and not os.path.exists(pdf),
              f"CLI render template + --data rejects {name}", r.stdout)

        for preset, (d, field) in preset_data(name).items():
            got = []
            for esc in (False, True):  # raw UTF-8 and \uXXXX escapes
                data = write(p("d.json"), json.dumps(d, ensure_ascii=esc))
                for args in (["render", "--preset", preset, "--data", data, pdf], ["check", "--preset", preset, "--data", data]):
                    r = run(args)
                    got.append(r.returncode == 1 and rejected(json.loads(r.stdout), bad, field))
            check(all(got) and not os.path.exists(pdf), f"CLI --preset {preset} rejects {name} at {field} (render, check)", r.stdout)

        good = p("good.pdf")
        r, reps = batch([
            {"id": name, "source": src_text, "output": pdf},
            {"id": "input", "input": src, "output": pdf},
            {"id": "preset", "preset": "invoice", "data": invoice(name), "output": pdf},
            {"id": "tpl", "source": 'doc\np "{{n}}"\n', "data": {"n": name}, "output": pdf},
            {"id": "ok", "source": f'doc\np "{VALID}"\n', "output": good},
        ])
        check(r.returncode == 0 and len(reps) == 5 and all(rejected(x, bad) for x in reps[:4]) and not os.path.exists(pdf)
              and reps[2]["errors"][0]["field"] == "client.name" and reps[0]["id"] == name
              and reps[4]["ok"] is True and os.path.exists(good),
              f"batch rejects each {name} item, keeps its id, and still renders the next item", r.stdout)
        os.remove(good)

        for esc in (False, True):
            res = mcp([
                ("render_document", {"source": src_text, "output_path": "out.pdf"}),
                ("render_document", {"source": 'doc\np "{{n}}"\n', "data": {"n": name}, "output_path": "out.pdf"}),
                ("render_preset", {"preset": "letter", "data": preset_data(name)["letter"][0], "output_path": "out.pdf"}),
                ("check_document", {"source": src_text}),
                ("validate_document", {"preset": "invoice", "data": invoice(name)}),
                ("render_document", {"source": 'doc\np "ok"\n', "output_path": "good.pdf"}),
            ], tmp, ascii_json=esc)
            check(all(e and rejected(rep, bad) for e, rep in res[:5]) and not os.path.exists(pdf)
                  and res[5][0] is False and os.path.exists(good),
                  f"MCP render_document, render_preset, check_document reject {name} (escaped={esc}), server continues", res)
            os.remove(good)

    write(pdf, "keep me")
    run(["render", src, pdf])
    check(open(pdf).read() == "keep me", "A rejected render leaves an existing output file untouched")
    os.remove(pdf)

    def errs_of(text):
        r = run(["render", write(p("x.ratpress"), text), pdf])
        return r, json.loads(r.stdout)

    for text, field in ((f"doc\np Łukasz\n", "p"), ('doc\ntable "A|B"\nrow "Ł|1"\n', "row"), ('doc\nfooter "Ł" "x"\np "a"\n', "footer"),
                        ('doc\nbadge "Ł"\n', "badge"), ('doc\nkpi "a" "b" "Ł"\n', "kpi"), ('doc\np "\\Ł"\n', "p")):
        r, rep = errs_of(text)
        check(r.returncode == 1 and rejected(rep, "Ł", field) and not os.path.exists(pdf), f"Rejected in {text.splitlines()[1]!r}", r.stdout)
    r, rep = errs_of('doc\np "ŁŁ Č Ł 日 😀"\n')
    check([e["codepoint"] for e in char_errs(rep)] == ["U+0141", "U+010C", "U+65E5", "U+1F600"],
          "Each distinct character is reported once, in order", rep)
    r = run(["check", "--preset", "letter", "--data", write(p("d.json"), '{"subject":"\\ud83d\\ude00","closing":"a\\ud83d"}')])
    check([(e["codepoint"], e["field"]) for e in char_errs(json.loads(r.stdout))] == [("U+1F600", "subject"), ("U+D83D", "closing")],
          "JSON surrogate pairs are combined and unpaired surrogates are reported", r.stdout)
    for raw in (b'doc\np "caf\xe9"\n', b'doc\np "\xc3"\n', b'doc\np "\xc0\xaf"\n'):
        r, rep = errs_of(raw)
        check(r.returncode == 1 and char_errs(rep) and char_errs(rep)[0]["byte"] == f"0x{raw[raw.index(b'p') + 3:].lstrip(b'caf')[0]:02X}"
              and not os.path.exists(pdf), f"Invalid UTF-8 {raw!r} is rejected with its byte", r.stdout)
    r = run(["check", "--preset", "invoice", "--data", write(p("d.json"), json.dumps({**invoice("A"), "currency": "zł"}))])
    check(r.returncode == 1 and rejected(json.loads(r.stdout), "ł", "currency"), "Currency 'zł' is rejected rather than read as EUR", r.stdout)
    many = {**invoice("A"), "items": [{"description": "Ł", "qty": 1, "unit_price": "1.00"}] * 5000}
    r = run(["check", "--preset", "invoice", "--data", write(p("d.json"), json.dumps(many))])
    check(r.returncode == 1 and len(char_errs(json.loads(r.stdout))) == 100, "The number of reported characters is capped", r.returncode)

    print("== 2. Windows-1252 text still renders")
    src = write(p("ok.ratpress"), f'doc A4\n# comment Łukasz\nh1 "Title"\np "{VALID}"\nbullet François\nqr "Łukasz 日本"\n')
    want = VALID.split()
    for extra in ([], ["--embed-font", "sans"]):
        r = run(["render", src, *extra, pdf])
        text = subprocess.run(["pdftotext", "-layout", pdf, "-"], stdout=subprocess.PIPE).stdout.decode() if r.returncode == 0 else ""
        check(r.returncode == 0 and json.loads(r.stdout)["ok"] is True and all(w in text for w in want) and text.count("François") == 2 and "?" not in text,
              f"CLI render {extra} keeps every character (pdftotext)", (r.stdout, text))
        os.path.exists(pdf) and os.remove(pdf)
    check(run(["check", src]).returncode == 0, "CLI check passes")
    cp1252 = "".join(bytes([b]).decode("cp1252") for b in range(0x80, 0x100) if b not in (0x81, 0x8D, 0x8F, 0x90, 0x9D))
    check(run(["check", write(p("all.ratpress"), f'doc\np "{cp1252}"\n')]).returncode == 0, f"All {len(cp1252)} non-ASCII Windows-1252 characters are accepted")
    for preset, (d, _) in preset_data(VALID).items():
        r = run(["render", "--preset", preset, "--data", write(p("d.json"), json.dumps({**d, "qr": "Łukasz"}, ensure_ascii=False)), pdf])
        check(r.returncode == 0 and os.path.exists(pdf), f"--preset {preset} accepts it (and a UTF-8 QR payload)", r.stdout)
        os.path.exists(pdf) and os.remove(pdf)
    res = mcp([("render_document", {"source": f'doc\np "{VALID}"\n', "output_path": "out.pdf"}),
               ("render_preset", {"preset": "invoice", "data": invoice(VALID), "output_path": "out2.pdf"}),
               ("check_document", {"source": f'doc\np "{VALID}"\n'})], tmp)
    check(all(not e and rep["ok"] for e, rep in res) and os.path.exists(pdf) and os.path.exists(p("out2.pdf")), "MCP accepts it", res)
    upath = p("Łukasz é.pdf")
    r = run(["render", src, upath])
    check(r.returncode == 0 and json.loads(r.stdout)["output"] == upath and os.path.exists(upath), "Non-Latin output paths work and are reported exactly", r.stdout)

    print("== 3. JSON reports name the loaded font")
    doc = 'doc\np "x"\n'
    src = write(p("f.ratpress"), doc)
    font = shutil.copy(FONT_REG, p("Fönt Ł.ttf"))
    fsrc_text = f'doc\nfont "{os.path.basename(font)}"\np "x"\n'
    fsrc = write(p("ff.ratpress"), fsrc_text)
    for cmd in (["check", src], ["render", src, pdf]):
        rep = json.loads(run(cmd).stdout)
        check(rep["ok"] and rep["font"] == "base14", f"{cmd[0]}: base14", rep)
        rep = json.loads(run(cmd + ["--embed-font", FONT_REG]).stdout)
        check(rep["ok"] and rep["font"] == FONT_REG, f"{cmd[0]} --embed-font <path>: that path", rep)
        rep = json.loads(run(cmd + ["--embed-font", "sans"]).stdout)
        check(rep["ok"] and rep["font"].endswith("/OpenSauceSans-Regular.ttf") and os.path.samefile(rep["font"], FONT_REG),
              f"{cmd[0]} --embed-font sans: the file found", rep)
        rep = json.loads(run([cmd[0], fsrc, *cmd[2:]], cwd=tmp).stdout)
        check(rep["ok"] and rep["font"] == os.path.basename(font), f"{cmd[0]} with a `font` line: its (UTF-8) path", rep)
    reqs = [{"source": doc, "output": pdf}, {"source": doc, "output": pdf, "embed_font": FONT_REG},
            {"source": doc, "output": pdf}, {"source": 'doc\np "Ł"\n', "output": pdf}]
    check([x.get("font") for x in batch(reqs)[1]] == ["base14", FONT_REG, "base14", "base14"], "batch reports the font per item, including failed items")
    check([x.get("font") for x in batch(reqs, "--embed-font", FONT_REG)[1]] == [FONT_REG] * 4, "batch reports a retained default font")
    calls = [("render_document", {"source": doc, "output_path": "out.pdf"}),
             ("render_document", {"source": fsrc_text, "output_path": "out.pdf"}),
             ("render_preset", {"preset": "invoice", "data": invoice("A"), "output_path": "out.pdf"}),
             ("check_document", {"source": doc}), ("check_document", {"source": 'doc\np "Ł"\n'})]
    res = mcp(calls, tmp, "--embed-font", FONT_REG)
    check([rep.get("font") for _, rep in res] == [FONT_REG, os.path.basename(font), FONT_REG, FONT_REG, FONT_REG]
          and [e for e, _ in res] == [False, False, False, False, True],
          "MCP reports the font for every tool, and a document `font` line works with a default font outside --root", res)

    reps = batch([{"source": fsrc_text, "output": "out.pdf"}, {"source": doc, "output": "out.pdf"}], "--root", tmp, "--embed-font", FONT_REG)[1]
    check([(x["ok"], x["font"]) for x in reps] == [(True, os.path.basename(font)), (True, FONT_REG)],
          "batch: same, and the retained default is intact for the next item", reps)

    print("== 4. MCP requires --root")
    init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n'
    for args in (["mcp"], ["--mcp"], ["mcp", "--embed-font", "sans"], ["mcp", "--root", ""]):
        r = run(args, init)
        err = r.stderr.decode()
        check(r.returncode != 0 and r.stdout == b"" and "requires --root <dir>" in err and "sandbox" in err, f"{args} refuses to start", r)
    for args in (["mcp", "--root", tmp], ["--mcp", "--root", tmp]):
        r = run(args, init)
        check(r.returncode == 0 and b"serverInfo" in r.stdout, f"{args[0]} --root <dir> starts", r)
    check(run(["mcp", "--root", p("missing")], init).returncode != 0, "mcp with a missing --root directory refuses to start")

    sand, outside = p("sand"), p("outside")
    os.mkdir(sand)
    os.mkdir(outside)
    esc_pdf = os.path.join(outside, "x.pdf")
    from PIL import Image
    paths = {"png": "i.png", "ttf": "f.ttf", "xml": "a.xml", "json": "d.json"}
    for d in (sand, outside):
        Image.new("RGB", (4, 4), (10, 20, 30)).save(os.path.join(d, "i.png"))
        shutil.copy(FONT_REG, os.path.join(d, "f.ttf"))
        write(os.path.join(d, "a.xml"), XML)
        write(os.path.join(d, "d.json"), json.dumps(invoice("SECRET")))

    def path_calls(d):
        q = {k: os.path.join(d, v) for k, v in paths.items()}
        o = {"output_path": "in.pdf"}
        return {
            "attach_xml": ("render_document", {"source": doc, "attach_xml": q["xml"], **o}),
            "preset attach_xml": ("render_preset", {"preset": "invoice", "data": invoice("A"), "attach_xml": q["xml"], **o}),
            "image": ("render_document", {"source": f'doc\nimage "{q["png"]}" 20\n', **o}),
            "preset data logo": ("render_preset", {"preset": "invoice", "data": {**invoice("A"), "logo": q["png"]}, **o}),
            "preset data photo": ("render_preset", {"preset": "resume", "data": {"name": "N", "photo": q["png"]}, **o}),
            "template data image": ("render_document", {"source": 'doc\nimage "{{i}}" 20\n', "data": {"i": q["png"]}, **o}),
            "embed_font": ("render_document", {"source": doc, "embed_font": q["ttf"], **o}),
            "font line": ("render_document", {"source": f'doc\nfont "{q["ttf"]}"\np "x"\n', **o}),
            "check_document image": ("check_document", {"source": f'doc\nimage "{q["png"]}" 20\n'}),
        }

    inside_pdf = os.path.join(sand, "in.pdf")
    # The same calls must succeed inside the root, so a failure outside is the sandbox at work.
    names = list(path_calls(sand))
    ok_res = mcp(list(path_calls(sand).values()), sand)
    check(all(not e for e, _ in ok_res), "Absolute paths inside --root work", [n for n, (e, _) in zip(names, ok_res) if e])
    os.path.exists(inside_pdf) and os.remove(inside_pdf)
    for name, (is_err, rep) in zip(names, mcp(list(path_calls(outside).values()), sand)):
        check(is_err and rep["ok"] is False and not os.path.exists(inside_pdf), f"Absolute path outside --root is blocked: {name}", rep)
    for args in ({"source": doc}, {"preset": "invoice", "data": invoice("A")}):
        tool = "render_preset" if "preset" in args else "render_document"
        [(is_err, rep)] = mcp([(tool, {**args, "output_path": esc_pdf})], sand)
        check(is_err and rep["ok"] is False and not os.path.exists(esc_pdf), f"Absolute path outside --root is blocked: {tool} output_path", rep)
    secret = os.path.join(outside, "d.json")
    res = mcp([("render_preset", {"preset": "invoice", "data": secret, "output_path": "in.pdf"}),
               ("render_document", {"source": 'doc\np "{{client.name}}"\n', "data": secret, "output_path": "in.pdf"})], sand)
    check(all(e and "SECRET" not in json.dumps(rep) for e, rep in res) and not os.path.exists(inside_pdf), "MCP `data` given as a path is never read", res)
    r = run(["render", "--preset", "invoice", "--data", secret, "--root", sand, "in.pdf"])
    check(r.returncode == 2 and not os.path.exists(inside_pdf), "CLI --root blocks an outside --data file", r.stdout)
    _, reps = batch([{"preset": "invoice", "data_path": secret, "output": "in.pdf"},
                     {"source": 'doc\np "{{client.name}}"\n', "data_path": secret, "output": "in.pdf"}], "--root", sand)
    check([x["ok"] for x in reps] == [False, False] and not os.path.exists(inside_pdf), "batch --root blocks an outside data_path", reps)

    print("== 5. Dockerfile and docs")
    lines = [ln.strip() for ln in open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8")]
    stage = max(i for i, ln in enumerate(lines) if ln.startswith("FROM "))
    fetch, final = "\n".join(lines[:stage]), lines[stage:]
    check(final[0] == "FROM scratch" and [ln for ln in final if ln.startswith("USER ")] == ["USER 65534:65534"]
          and final.index("USER 65534:65534") < next(i for i, ln in enumerate(final) if ln.startswith("ENTRYPOINT")),
          "The final stage runs as USER 65534:65534")
    for d in ("/work", "/out"):
        check(f"COPY --from=fetch --chown=65534:65534 {d} {d}" in final, f"{d} is copied with --chown=65534:65534")
    check(re.search(r"mkdir -p /work /out && chown 65534:65534 /work /out", fetch) is not None and "WORKDIR /work" in final,
          "The fetch stage creates /work and /out owned by 65534:65534; WORKDIR is /work")
    check("ARG RATPRESS_VERSION=1.5.1" in lines
          and "ARG RATPRESS_SHA256=63ff8bb4aa79513bd7aac1991d40a3fc80c627f2bf8dcda0b94e90a3150605aa" in lines,
          "The Dockerfile keeps the published v1.5.1 release and its SHA-256")
    for f in ("README.md", "SKILL.md"):
        t = open(os.path.join(ROOT, f), encoding="utf-8").read()
        check("mcp --root /path/to/workdir" in t and "Breaking change" in t and "unsupported_char" in t, f"{f} documents the --root migration and unsupported_char")
    print("== 6a. XML attachment names must be printable ASCII")
    for name in ("facture_é.xml", "Łukasz.xml", "tab\there.xml", "nl\nx.xml", "del\x7f.xml"):
        xml = write(os.path.join(sand, name), XML)
        out = os.path.join(sand, "att.pdf")
        r = run(["render", src, "--attach-xml", xml, out])
        rep = json.loads(r.stdout)
        check(r.returncode != 0 and rep["ok"] is False and "ASCII" in rep["errors"][0]["message"] and not os.path.exists(out),
              f"CLI rejects attachment {name!r}, no PDF", r.stdout)
        [(is_err, rep)] = mcp([("render_document", {"source": doc, "attach_xml": name, "output_path": "att.pdf"})], sand)
        check(is_err and rep["ok"] is False and "ASCII" in rep["error"] and not os.path.exists(out), f"MCP rejects attachment {name!r}, no PDF", rep)
    os.mkdir(p("dossier é"))
    xml = write(os.path.join(p("dossier é"), "a b.xml"), XML)
    r = run(["render", src, "--attach-xml", xml, pdf])
    check(r.returncode == 0 and b"/UF (a b.xml)" in open(pdf, "rb").read(), "An ASCII name in a non-ASCII directory is attached", r.stdout)
    os.remove(pdf)

    print("== 6b. MCP never emits invalid UTF-8 for a JSON-RPC id")
    for raw in (rb'"\ud800"', rb'"a\udc00b"', rb'"\ud800\ud800"', b'"\xff"', b'"\xed\xa0\x80"'):
        for method in (b"initialize", b"nope"):
            r = run(["mcp", "--root", sand], b'{"jsonrpc":"2.0","id":' + raw + b',"method":"' + method + b'"}\n' + init.encode())
            try:
                reps = [json.loads(ln) for ln in r.stdout.decode("utf-8").splitlines()]
            except ValueError as e:
                reps = [e]
            check(len(reps) == 2 and reps[0]["id"] is None and reps[0]["error"]["code"] == -32600 and reps[1]["id"] == 1,
                  f"id {raw!r} ({method.decode()}) is an Invalid Request with a null id, server continues", r.stdout)
    for good_id in ("é Ł 日 😀", 'q"\\\n\x7f', ""):
        for esc in (False, True):
            r = run(["mcp", "--root", sand], json.dumps({"jsonrpc": "2.0", "id": good_id, "method": "ping"}, ensure_ascii=esc) + "\n")
            check(json.loads(r.stdout.decode("utf-8")) == {"jsonrpc": "2.0", "id": good_id, "result": {}}, f"id {good_id!r} is echoed (escaped={esc})", r.stdout)

    print("== 6c. `font sans` under --root uses the font loaded at startup")
    sans_doc = 'doc\nfont sans\np "x"\n'
    ref_pdf = p("ref.pdf")
    ref = run(["render", write(p("sans.ratpress"), sans_doc), ref_pdf], cwd=outside)
    ref_font, ref_bytes = json.loads(ref.stdout)["font"], open(ref_pdf, "rb").read()
    check(os.path.samefile(ref_font, FONT_REG), "CLI without --root still finds the bundled font", ref.stdout)
    # `./fonts` is searched before the bundled directory, so a request-time search would pick these up.
    decoy = os.path.join(ROOT, "fonts", "OpenSauceSans-Bold.ttf")

    def plant(d, link):
        os.mkdir(os.path.join(d, "fonts"))
        for f in ("OpenSauceSans-Regular.ttf", "OpenSauceSans-Bold.ttf"):
            (os.symlink if link else shutil.copy)(decoy, os.path.join(d, "fonts", f))

    def late_fonts(args, first, reqs, cwd, link):
        """Start a server in `cwd`, wait until it answers `first`, plant ./fonts, then send `reqs`."""
        proc = subprocess.Popen([BIN, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=cwd)
        try:
            proc.stdin.write((json.dumps(first) + "\n").encode())
            proc.stdin.flush()
            assert json.loads(proc.stdout.readline())
            plant(cwd, link)
            out, _ = proc.communicate("".join(json.dumps(q) + "\n" for q in reqs).encode(), timeout=30)
            return [json.loads(ln) for ln in out.splitlines()]
        finally:
            proc.kill()
            proc.wait()
            shutil.rmtree(os.path.join(cwd, "fonts"), ignore_errors=True)

    outs = [os.path.join(sand, f"s{i}.pdf") for i in range(3)]
    for where, cwd in (("inside", sand), ("outside", outside)):
        for link in (True, False):
            for extra in ([], ["--embed-font", FONT_REG]):
                args = [{"source": sans_doc, "output_path": outs[0]},
                        {"source": doc, "embed_font": "sans", "output_path": outs[1]},
                        {"source": 'doc\nfont sans\nfont sans\np "x"\n', "output_path": outs[2]}]
                reqs = [{"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "render_document", "arguments": a}} for i, a in enumerate(args)]
                reps = [json.loads(o["result"]["content"][0]["text"]) for o in late_fonts(["mcp", "--root", sand, *extra], json.loads(init), reqs, cwd, link)]
                check([x.get("font") for x in reps] == [ref_font] * 3 and all(open(o, "rb").read() == ref_bytes for o in outs),
                      f"MCP {extra[:1]}: later ./fonts {where} root ({'symlinks' if link else 'files'}) is ignored", reps)
                [os.remove(o) for o in outs if os.path.exists(o)]
            reqs = [{"source": sans_doc, "output": outs[0]}, {"source": doc, "embed_font": "sans", "output": outs[1]}]
            reps = late_fonts(["batch", "--root", sand], {"source": doc, "output": outs[2]}, reqs, cwd, link)
            check([x.get("font") for x in reps] == [ref_font] * 2 and all(open(o, "rb").read() == ref_bytes for o in outs[:2]),
                  f"batch --root: later ./fonts {where} root ({'symlinks' if link else 'files'}) is ignored", reps)
            [os.remove(o) for o in outs if os.path.exists(o)]
    write(os.path.join(sand, "sans.ratpress"), sans_doc)
    write(os.path.join(sand, "plain.ratpress"), doc)
    for args in (["sans.ratpress"], ["plain.ratpress", "--embed-font", "sans"]):
        r = run(["render", "--root", sand, *args, "s0.pdf"], cwd=outside)
        check(r.returncode == 0 and json.loads(r.stdout)["font"] == ref_font and open(outs[0], "rb").read() == ref_bytes,
              f"CLI render --root {args}: same output as without --root", r.stdout)
        os.path.exists(outs[0]) and os.remove(outs[0])
    # A binary with no bundled fonts nearby: fails cleanly unless the host has system fonts.
    bare = p("bare")
    os.mkdir(bare)
    lone = shutil.copy(BIN, os.path.join(bare, "ratpress"))
    req = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "render_document", "arguments": {"source": sans_doc, "output_path": outs[0]}}}
    bundled, BIN = BIN, lone
    try:
        [o] = late_fonts(["mcp", "--root", sand], json.loads(init), [req], outside, True)
    finally:
        BIN = bundled
    rep = json.loads(o["result"]["content"][0]["text"])
    font = rep.get("font", "")
    check(font.startswith("/usr/share/fonts/") if rep["ok"] else
          "cannot find sans" in json.dumps(rep) and not os.path.exists(outs[0]),
          f"No startup sans from the bundle: {'system font' if rep['ok'] else 'clean error'}, never the later ./fonts", rep)

    print("== 6d. Diagnostics keep the characters of template keys and keywords")
    empty = write(p("empty.json"), "{}")
    for key in ("Ł", "client.日本", "😀", "é→"):
        for tpl_text in (f'doc\np "{{{{{key}}}}}"\n', f'doc\n{{{{#each {key}}}}}\np "a"\n{{{{/each}}}}\n'):
            tpl = write(p("k.ratpress"), tpl_text)
            want = f"missing template key '{key}'"
            r = run(["check", tpl, "--data", empty])
            [(is_err, rep)] = mcp([("check_document", {"source": tpl_text, "data": {}})], sand)
            check(r.returncode == 1 and is_err and all([e["message"] for e in x["errors"]] == [want] and x["errors"][0]["line"] == 2
                                                       for x in (json.loads(r.stdout), rep)), f"{want} ({tpl_text.split()[1][:7]})", (r.stdout, rep))
    for kw in ("Łh1", "日本", "é→"):
        r = run(["render", write(p("kw.ratpress"), f'doc\n{kw} "a"\n'), pdf])
        check(r.returncode == 1 and [e["message"] for e in json.loads(r.stdout)["errors"]] == [f"unknown keyword '{kw}' (run `ratpress spec`)"]
              and not os.path.exists(pdf), f"unknown keyword '{kw}'", r.stdout)
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print(f"\nv1.5.2 suite summary: passed={passed} failed={failed}")
sys.exit(0 if failed == 0 else 1)
