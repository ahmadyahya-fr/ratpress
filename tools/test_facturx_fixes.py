#!/usr/bin/env python3
"""ratpress Factur-X regression tests:
1. Totals follow EN 16931 BR-CO-16: DuePayable = GrandTotal - TotalPrepaid + Rounding
2. The profile is the exact guideline URN; anything missing, unknown or ambiguous is rejected
3. Totals, invoice number and currency are read from their exact place in the document
4. Malformed XML is rejected, element names may hold non-ASCII characters, overflow is reported
5. The MCP server applies the same rules
6. The invoice preset prints the settlement of the XML (paid, rounding, amount due, status)
7. The XML probes of the independent review (tools/fixtures/facturx-p0), CLI and MCP
8. Namespace scoping, references, mandatory and single-occurrence fields
9. Status spelling, displayed currency and number, wide amounts, XML declaration, characters, encoding
10. Letter-spaced statuses, currency of the data amounts, number aliases, literal number in the footer, internal KPI flag
11. Qualified and negated statuses, dollar signs of other countries, codes that are words, second currencies in the data
12. Zero balances, full, partial and missing payments in statuses, codes next to amounts, dollar suffixes, nested amounts
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.environ.get("RATPRESS_BIN") or os.path.join(ROOT, "bin", "ratpress")
EN = "urn:cen.eu:en16931:2017"
NS = "urn:un:unece:uncefact:data:standard:"
FIXTURES = os.path.join(ROOT, "tools", "fixtures", "facturx-p0")
PROFILES = [  # guideline URN, XMP ConformanceLevel, /AFRelationship
    ("urn:factur-x.eu:1p0:minimum", "MINIMUM", "/Data"),
    ("urn:factur-x.eu:1p0:basicwl", "BASIC WL", "/Data"),
    (EN + "#compliant#urn:factur-x.eu:1p0:basic", "BASIC", "/Alternative"),
    (EN, "EN 16931", "/Alternative"),
    (EN + "#conformant#urn:factur-x.eu:1p0:extended", "EXTENDED", "/Alternative"),
]
INVOICE = {"number": "F-1", "currency": "EUR", "from": "Atelier", "client": {"name": "ACME"},
           "items": [{"description": "Conseil", "qty": 1, "unit_price": "100.00"}], "vat_rate": 20}
SENTINEL = b"SENTINEL"
DOC = 'doc a4\nh1 "Test"\np "Body"\n'
ELEMS = {"grand": "GrandTotalAmount", "prepaid": "TotalPrepaidAmount", "rounding": "RoundingAmount", "due": "DuePayableAmount"}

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


def run(args, stdin=b""):
    return subprocess.run([BIN] + args, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ROOT, timeout=30)


def write(path, content):
    with open(path, "wb") as f:
        f.write(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def local_ns(p):
    """Without a prefix, an outermost ram element has to switch the default namespace."""
    return "" if p else f' xmlns="{NS}ReusableAggregateBusinessInformationEntity:100"'


def guide(urn, p="ram:"):
    return (f"<{p}GuidelineSpecifiedDocumentContextParameter{local_ns(p)}><{p}ID>{urn}</{p}ID>"
            f"</{p}GuidelineSpecifiedDocumentContextParameter>")


def cii(ctx=None, amounts="", p="ram:", r="rsm:", extra="", doc_id="F-1", decl=""):
    """CII XML; `ctx` is the ExchangedDocumentContext content, `p` and `r` the namespace prefixes, `decl` extra root attributes."""
    rx, px = (":" + r[:-1] if r else ""), (":" + p[:-1] if p else "")
    decl += f' xmlns{rx}="{NS}CrossIndustryInvoice:100"'
    if p:
        decl += f' xmlns{px}="{NS}ReusableAggregateBusinessInformationEntity:100"'
    return (f'<?xml version="1.0" encoding="UTF-8"?>\n<{r}CrossIndustryInvoice{decl}>\n{extra}'
            f"<{r}ExchangedDocumentContext>{guide(EN, p) if ctx is None else ctx}</{r}ExchangedDocumentContext>\n"
            f"<{r}ExchangedDocument><{p}ID{local_ns(p)}>{doc_id}</{p}ID></{r}ExchangedDocument>\n"
            f"<{r}SupplyChainTradeTransaction><{p}ApplicableHeaderTradeSettlement{local_ns(p)}>"
            f"<{p}InvoiceCurrencyCode>EUR</{p}InvoiceCurrencyCode>"
            f"<{p}SpecifiedTradeSettlementHeaderMonetarySummation>{amounts or sums(p, grand='120.00', due='120.00')}"
            f"</{p}SpecifiedTradeSettlementHeaderMonetarySummation></{p}ApplicableHeaderTradeSettlement>"
            f"</{r}SupplyChainTradeTransaction>\n</{r}CrossIndustryInvoice>\n")


def sums(p="ram:", attr="", **kw):
    return "".join(f"<{p}{ELEMS[k]}{attr}>{v}</{p}{ELEMS[k]}>" for k, v in kw.items())


def once(text, old, new):
    """Replace the only occurrence of `old`, so that a case cannot silently test nothing."""
    assert text.count(old) == 1, (old, text.count(old))
    return text.replace(old, new)


def read(path):
    with open(path, "rb") as f:
        return f.read()


def pdf_lines(pdf):
    """Visible text of the PDF, one entry per line, runs of spaces collapsed."""
    text = subprocess.run(["pdftotext", "-layout", pdf, "-"], stdout=subprocess.PIPE, check=True).stdout.decode("utf-8")
    return [" ".join(ln.split()) for ln in text.splitlines() if ln.strip()]


def attached_xml(pdf):
    out = pdf + ".xml"
    subprocess.run(["pdfdetach", "-save", "1", "-o", out, pdf], check=True)
    return read(out)


def both(tmp, jobs, source=DOC):
    """Render every job through the CLI and through one MCP server.

    A job is (xml bytes, JSON data or None, preset name or None for a custom document, extra
    CLI arguments, extra MCP arguments). Yields (job index, "CLI" or "MCP", ok, message, pdf);
    each target already exists with the content SENTINEL when the job starts. Custom documents use `source`.
    """
    work = tempfile.mkdtemp(dir=tmp)
    src = write(os.path.join(work, "doc.ratpress"), source)
    reqs, results = [], []
    for i, (xml_bytes, data, preset, cli_extra, mcp_extra) in enumerate(jobs):
        xml = write(os.path.join(work, f"{i}.xml"), xml_bytes)
        pdf = write(os.path.join(work, f"{i}-cli.pdf"), SENTINEL)
        args = ["render"] + (["--preset", preset] if preset else [src])
        if data is not None:
            args += ["--data", write(os.path.join(work, f"{i}.json"), json.dumps(data))]
        r = run(args + cli_extra + ["--attach-xml", xml, "--facturx", pdf])
        try:
            rep = json.loads(r.stdout)
        except ValueError:
            rep = {}
        msgs = " | ".join(e.get("message", "") for e in rep.get("errors", []))
        results.append((i, "CLI", r.returncode == 0 and rep.get("ok") is True, msgs, pdf))
        write(os.path.join(work, f"{i}-mcp.pdf"), SENTINEL)
        a = {**({"preset": preset} if preset else {"source": source}), **({} if data is None else {"data": data}), **mcp_extra,
             "output_path": f"{i}-mcp.pdf", "attach_xml": f"{i}.xml", "facturx": True}
        reqs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                     "params": {"name": "render_preset" if preset else "render_document", "arguments": a}})
    r = run(["mcp", "--root", work, "--embed-font", "sans"], "".join(json.dumps(q) + "\n" for q in reqs).encode())
    for o in map(json.loads, r.stdout.splitlines()):
        res = o["result"]
        results.append((o["id"], "MCP", res["isError"] is False, res["content"][0]["text"], os.path.join(work, f"{o['id']}-mcp.pdf")))
    assert len(results) == 2 * len(jobs), r.stdout
    left = [f for f in os.listdir(work) if ".tmp." in f]
    check(not left, "no temporary output file is left behind", left)
    return results


def check_refused(desc, ok, msg, pdf, *needles):
    check(not ok and all(n in msg for n in needles) and read(pdf) == SENTINEL,
          f"rejected, existing file untouched: {desc}", (ok, msg))


def settlement_tests(tmp):
    print("== 6a. Visible settlement of the four payment scenarios")
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    names = ["control", "simple", "prepaid", "rounded"]
    xmls = {n: read(os.path.join(FIXTURES, n + ".xml")) for n in names}
    due_date = "Due 2026-12-31"
    # KPI labels and values, rows after the VAT row, status; every other amount line is an error.
    want = {
        "control": ("Subtotal (HT) VAT (20%) Total Due (TTC)", "\u20ac100.00 \u20ac20.00 \u20ac120.00", ["Total Due (TTC) \u20ac120.00"], "UNPAID", True),
        "simple": ("Subtotal (HT) VAT (20%) Total (TTC) Amount Due", "\u20ac100.00 \u20ac20.00 \u20ac120.00 \u20ac100.00",
                   ["Total (TTC) \u20ac120.00", "Already Paid -\u20ac20.00", "Amount Due \u20ac100.00"], "UNPAID", True),
        "prepaid": ("Subtotal (HT) VAT (20%) Total (TTC) Amount Due", "\u20ac100.00 \u20ac20.00 \u20ac120.00 \u20ac0.00",
                    ["Total (TTC) \u20ac120.00", "Already Paid -\u20ac120.00", "Amount Due \u20ac0.00"], "PAID", False),
        "rounded": ("Subtotal (HT) VAT (20%) Total (TTC) Amount Due", "\u20ac100.00 \u20ac20.00 \u20ac120.00 \u20ac119.99",
                    ["Total (TTC) \u20ac120.00", "Rounding -\u20ac0.01", "Amount Due \u20ac119.99"], "UNPAID", True),
    }
    for i, via, ok, msg, pdf in both(tmp, [(xmls[n], data, "invoice", [], {}) for n in names]):
        n = names[i]
        check(ok, f"{via} {n}: rendered", msg)
        if not ok:
            continue
        labels, values, rows, status, has_due_date = want[n]
        lines = pdf_lines(pdf)
        check(labels in lines and lines[lines.index(labels) + 1] == values, f"{via} {n}: KPI strip shows {values}", lines)
        after_vat = lines[lines.index("VAT (20%) \u20ac20.00") + 1:]
        check(after_vat[:len(rows)] == rows and "\u20ac" not in "".join(after_vat[len(rows):]), f"{via} {n}: summary shows {rows}", lines)
        check(f"{status} NET 30" in lines, f"{via} {n}: status {status}", lines)
        check((due_date in lines) == has_due_date, f"{via} {n}: payment deadline {'shown' if has_due_date else 'not shown'}", lines)
        check(attached_xml(pdf) == xmls[n], f"{via} {n}: XML attached byte for byte")
        check(subprocess.run(["qpdf", "--check", pdf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0, f"{via} {n}: qpdf --check")

    print("== 6b. Explicit status")
    nested = {**data, "invoice": {"status": "paid"}}
    jobs = [  # description, fixture, data, displayed status or None when it must be refused
        ("UNPAID, nothing due", "prepaid", {**data, "status": "UNPAID"}, None),
        ("Impay\u00e9e, nothing due", "prepaid", {**data, "status": "Impay\u00e9e"}, None),
        ("PAID, 100.00 due", "simple", {**data, "status": "PAID"}, None),
        ("PAID, 120.00 due", "control", {**data, "status": "PAID"}, None),
        ("invoice.status paid, 119.99 due", "rounded", nested, None),
        ("Pay\u00e9e, 100.00 due", "simple", {**data, "status": "Pay\u00e9e"}, None),
        ("PAID, nothing due", "prepaid", {**data, "status": "PAID"}, "PAID"),
        ("invoice.status paid, nothing due", "prepaid", nested, "paid"),
        ("Pay\u00e9e, nothing due", "prepaid", {**data, "status": "Pay\u00e9e"}, "Pay\u00e9e"),
        ("UNPAID, 100.00 due", "simple", {**data, "status": "UNPAID"}, "UNPAID"),
        ("PARTIALLY PAID, 100.00 due", "simple", {**data, "status": "PARTIALLY PAID"}, "PARTIALLY PAID"),
        ("DRAFT makes no payment claim", "prepaid", {**data, "status": "DRAFT"}, "DRAFT"),
    ]
    for i, via, ok, msg, pdf in both(tmp, [(xmls[x], d, "invoice", [], {}) for _, x, d, _ in jobs]):
        desc, _, d, shown = jobs[i]
        if shown is None:
            check_refused(f"{via} status {desc}", ok, msg, pdf, "conflicts with the Factur-X XML DuePayableAmount")
        else:
            check(ok and f"{shown} NET 30" in pdf_lines(pdf), f"{via} status {desc}: accepted", msg)

    print("== 6c. Locale, credit note, overpayment, combined terms")
    simple = xmls["simple"].decode("utf-8")
    fr = {**data, "items": [{"description": "Conseil", "qty": 1, "unit_price": "100,00"}]}
    combined = once(once(simple, "<ram:GrandTotalAmount>", "<ram:RoundingAmount>0.05</ram:RoundingAmount><ram:GrandTotalAmount>"),
                    ">100.00</ram:DuePayableAmount>", ">100.05</ram:DuePayableAmount>")
    over = once(once(simple, ">20.00</ram:TotalPrepaidAmount>", ">150.00</ram:TotalPrepaidAmount>"), ">100.00</ram:DuePayableAmount>", ">-30.00</ram:DuePayableAmount>")
    credit = {**data, "kind": "credit_note"}
    jobs = [
        ("French locale", simple, fr, (["--locale", "fr"], {"locale": "fr"}),
         ["Total (TTC) 120,00 \u20ac", "Already Paid -20,00 \u20ac", "Amount Due 100,00 \u20ac", "UNPAID NET 30"]),
        ("prepaid and rounding", combined, data, ([], {}),
         ["Total (TTC) \u20ac120.00", "Already Paid -\u20ac20.00", "Rounding \u20ac0.05", "Amount Due \u20ac100.05", "UNPAID NET 30"]),
        ("overpaid", over, data, ([], {}), ["Already Paid -\u20ac150.00", "Amount Due -\u20ac30.00", "PAID NET 30"]),
        ("credit note, normal", xmls["control"].decode(), credit, ([], {}), ["Credit Total (TTC) \u20ac120.00", "CREDIT NOTE NET 30"]),
        ("credit note, partly refunded", simple, credit, ([], {}),
         ["Credit Total (TTC) \u20ac120.00", "Already Paid -\u20ac20.00", "Remaining Credit \u20ac100.00", "CREDIT NOTE NET 30"]),
    ]
    for i, via, ok, msg, pdf in both(tmp, [(x.encode(), d, "invoice", *extra) for _, x, d, extra, _ in jobs]):
        lines = pdf_lines(pdf) if ok else []
        check(ok and all(w in lines for w in jobs[i][4]), f"{via} {jobs[i][0]}: {jobs[i][4]}", (msg, lines))


def probe_tests(tmp):
    print("== 7. XML probes of the independent review")
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    probes = [
        ("bad-due-custom-no-data", "DuePayableAmount (99.99)"),
        ("bad-duplicate-attribute", "duplicate attribute"),
        ("bad-raw-amp", "'&' does not start a reference"),
        ("bad-entity", "undefined entity"),
        ("bad-wrong-root-ns", "missing UN/CEFACT CII namespace"),
        ("bad-rebound-ns", "wrong XML namespace"),
        ("bad-duplicate-due", "DuePayableAmount (repeated element"),
        ("bad-missing-currency", "currency <InvoiceCurrencyCode> is missing"),
        ("bad-missing-number", "invoice number <ExchangedDocument/ID> is missing"),
        ("bad-missing-grand", "missing GrandTotalAmount"),
        ("bad-missing-due", "missing DuePayableAmount"),
        ("good-numeric-entity", None),
    ]
    jobs, desc = [], []
    for name, needle in probes:
        xml = read(os.path.join(FIXTURES, name + ".xml"))
        for how, d, preset in [("invoice preset", data, "invoice"), ("custom document with data", data, None), ("custom document, no data", None, None)]:
            jobs.append((xml, d, preset, [], {}))
            desc.append((f"{name} ({how})", needle, xml))
    for i, via, ok, msg, pdf in both(tmp, jobs):
        d, needle, xml = desc[i]
        if needle is None:
            check(ok and attached_xml(pdf) == xml, f"accepted: {via} {d}", msg)
        else:
            check_refused(f"{via} {d}", ok, msg, pdf, needle)


def xml_rule_tests(tmp):
    print("== 8. Namespaces, references, mandatory and single-occurrence fields")
    ram, rsm = NS + "ReusableAggregateBusinessInformationEntity:100", NS + "CrossIndustryInvoice:100"
    ok_xml = cii()
    root, root_end = "<rsm:CrossIndustryInvoice ", "</rsm:CrossIndustryInvoice>"
    grand, due = "<ram:GrandTotalAmount>120.00</ram:GrandTotalAmount>", "<ram:DuePayableAmount>120.00</ram:DuePayableAmount>"
    number, currency = "<ram:ID>F-1</ram:ID>", "<ram:InvoiceCurrencyCode>EUR</ram:InvoiceCurrencyCode>"
    note = lambda x: once(ok_xml, number, number + f"<ram:Name>{x}</ram:Name>")
    minimum = guide(PROFILES[0][0])
    cases = [
        # Namespaces
        ("prefix rebound to the same URI", once(ok_xml, grand, grand.replace("Amount>", f"Amount xmlns:ram='{ram}'>", 1)), None),
        ("ram elements under another prefix, ram bound to rsm inside",
         once(ok_xml, grand, f"<z:GrandTotalAmount xmlns:z='{ram}' xmlns:ram='{rsm}'>120.00</z:GrandTotalAmount>"), None),
        ("a rebinding ends with its element", once(ok_xml, number, f"<ram:Name xmlns:rsm='urn:x'>n</ram:Name>{number}"), None),
        ("namespace URI written with a reference", once(ok_xml, f'xmlns:ram="{ram}"', f'xmlns:ram="&#117;{ram[1:]}"'), None),
        ("xml:lang needs no declaration", note("x").replace("<ram:Name>", "<ram:Name xml:lang='fr'>"), None),
        ("undeclared element prefix", once(ok_xml, f' xmlns:ram="{ram}"', ""), "undeclared namespace prefix"),
        ("undeclared attribute prefix", once(ok_xml, due, due.replace("Amount>", "Amount q:x='1'>", 1)), "undeclared namespace prefix"),
        ("prefix used outside its scope", once(ok_xml, grand, f"<z:X xmlns:z='{ram}'/><z:Y/>{grand}"), "undeclared namespace prefix"),
        ("GrandTotalAmount in the rsm namespace", once(ok_xml, grand, grand.replace("ram:", "rsm:")), "wrong XML namespace"),
        ("ram bound to a wrong URI on the root", ok_xml.replace(ram, "urn:wrong"), "wrong XML namespace"),
        ("an unread element in a foreign namespace", once(ok_xml, number, number + "<ram:Name xmlns:ram='urn:wrong'>n</ram:Name>"), "wrong XML namespace"),
        ("unprefixed element in no namespace", once(ok_xml, grand, "<GrandTotalAmount>120.00</GrandTotalAmount>"), "wrong XML namespace"),
        ("default namespace undeclared", once(cii(p="", r=""), "<GrandTotalAmount>", "<GrandTotalAmount xmlns=''>"), "wrong XML namespace"),
        ("root without namespace", once(once(ok_xml, root, "<CrossIndustryInvoice "), root_end, "</CrossIndustryInvoice>"), "missing UN/CEFACT CII namespace"),
        ("prefix undeclared with an empty URI", once(ok_xml, root, root + "xmlns:q='' "), "invalid namespace declaration"),
        ("two prefixes, one expanded attribute name", once(ok_xml, root, root + "xmlns:a='urn:a' xmlns:b='urn:a' a:x='1' b:x='2' "), "duplicate attribute"),
        ("same local name in two namespaces", once(ok_xml, root, root + "xmlns:a='urn:a' xmlns:b='urn:b' a:x='1' b:x='2' x='3' "), None),
        ("name with two colons", once(ok_xml, grand, grand.replace("ram:Grand", "ram:x:Grand")), "invalid namespace prefix"),
        # References
        ("predefined entities", note("&lt;a&gt; &amp; &quot;b&quot; &apos;"), None),
        ("references in an attribute", note("x").replace("<ram:Name>", "<ram:Name a='&#x20AC; &amp; &#8364;'>"), None),
        ("'&' inside CDATA, a comment and a processing instruction", note("<![CDATA[a & b &x;]]><!-- & --><?x & ?>"), None),
        ("hexadecimal references in the number", once(ok_xml, number, "<ram:ID>&#x46;&#x2d;&#x00031;</ram:ID>"), None),
        ("references in the currency, amounts and guideline",
         once(once(once(ok_xml, currency, currency.replace("EUR", "&#69;UR")), due, due.replace("120.00", "&#49;20&#46;00")), f">{EN}<", f">&#117;{EN[1:]}<"), None),
        ("double-escaped reference is literal text", once(ok_xml, number, "<ram:ID>F-&amp;#49;</ram:ID>"), "(F-&#49;)"),
        ("reference to another digit", once(ok_xml, number, "<ram:ID>F-&#50;</ram:ID>"), "(F-2)"),
        ("raw '&' in an attribute", once(ok_xml, root, root + "x='a & b' "), "'&' does not start a reference"),
        ("entity without ';'", note("a &amp b"), "'&' does not start a reference"),
        ("undefined entity in an attribute", once(ok_xml, root, root + "x='&nbsp;' "), "undefined entity"),
        ("entity names are case-sensitive", note("&AMP;"), "undefined entity"),
        *[(f"character reference {ref}", note(ref), "invalid numeric character reference")
          for ref in ("&#0;", "&#31;", "&#x1F;", "&#xD800;", "&#xFFFE;", "&#x110000;", "&#99999999999999999999;", "&#;", "&#x;", "&#X31;", "&#4a;", "&#xg;")],
        ("DTD declaring an entity", once(ok_xml, "\n" + root, "\n<!DOCTYPE x [<!ENTITY bogus 'y'>]>" + root), "XML"),
        ("raw control character", note("\x01"), "control character"),
        ("XML declaration not at the start", " " + ok_xml, "XML declaration not at the start"),
        # Mandatory and single-occurrence fields
        ("empty invoice number", once(ok_xml, number, "<ram:ID> </ram:ID>"), "ExchangedDocument/ID> is empty"),
        ("empty currency", once(ok_xml, currency, "<ram:InvoiceCurrencyCode/>"), "InvoiceCurrencyCode> is empty"),
        ("repeated invoice number", once(ok_xml, number, number * 2), "ExchangedDocument/ID> appears more than once"),
        ("repeated currency", once(ok_xml, currency, currency * 2), "InvoiceCurrencyCode> appears more than once"),
        ("repeated GrandTotalAmount", once(ok_xml, grand, grand * 2), "GrandTotalAmount (repeated element"),
        ("repeated TotalPrepaidAmount", cii(amounts=sums(grand="120.00", due="120.00") + sums(prepaid="0.00") * 2), "TotalPrepaidAmount (repeated element"),
        ("repeated RoundingAmount", cii(amounts=sums(grand="120.00", due="120.00") + sums(rounding="0.00") * 2), "RoundingAmount (repeated element"),
        *[(f"{level}: {elem} is mandatory", once(cii(guide(urn)), x, ""), elem) for urn, level, _ in PROFILES
          for elem, x in [("ExchangedDocument/ID> is missing", number), ("InvoiceCurrencyCode> is missing", currency),
                          ("missing GrandTotalAmount", grand), ("missing DuePayableAmount", due)]],
        ("MINIMUM cannot explain a lower amount due", cii(minimum, amounts=sums(grand="120.00", due="100.00")), "MINIMUM profile has no prepaid"),
    ]
    jobs = [(x.encode("utf-8"), INVOICE, "invoice", [], {}) for _, x, _ in cases]
    report = {"title": "Report", "sections": []}
    bad_due = cii(amounts=sums(grand="120.00", due="99.99"))
    cases += [("inconsistent XML on the report preset", bad_due, "DuePayableAmount (99.99)"), ("consistent XML on the report preset", ok_xml, None)]
    jobs += [(bad_due.encode(), report, "report", [], {}), (ok_xml.encode(), report, "report", [], {})]
    for i, via, ok, msg, pdf in both(tmp, jobs):
        desc, x, needle = cases[i]
        if needle is None:
            check(ok and attached_xml(pdf) == x.encode("utf-8"), f"accepted: {via} {desc}", msg)
        else:
            check_refused(f"{via} {desc}", ok, msg, pdf, needle)


def amount_inside_card(pdf, amount):
    """Whether the raster of page 1 shows `amount` inside the dark card, with the card going on past its last digit."""
    page = subprocess.run(["pdftotext", "-bbox", "-l", "1", pdf, "-"], stdout=subprocess.PIPE, check=True).stdout.decode("utf-8")
    ppm = subprocess.run(["pdftoppm", "-r", "144", "-singlefile", pdf], stdout=subprocess.PIPE, check=True).stdout
    head = re.match(rb"P6\s(\d+)\s(\d+)\s255\s", ppm)
    width = int(head[1])

    def navy(x_pt, y_pt):
        at = head.end() + 3 * (int(y_pt * 2) * width + int(x_pt * 2))
        return all(abs(a - b) < 6 for a, b in zip(ppm[at:at + 3], (0x14, 0x21, 0x3D)))

    for m in re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', page):
        x0, y0, x1, y1 = (float(v) for v in m.groups()[:4])
        if m[5] == amount and navy(x0 - 1, (y0 + y1) / 2):
            return all(navy(x1 + d, (y0 + y1) / 2) for d in (1, 3, 6, 9))
    return False


def review2_tests(tmp):
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    xmls = {n: read(os.path.join(FIXTURES, n + ".xml")).decode("utf-8") for n in ("simple", "prepaid", "control")}
    simple, prepaid = xmls["simple"], xmls["prepaid"]
    without = lambda key: {k: v for k, v in data.items() if k != key}
    conflict = "conflicts with the Factur-X XML DuePayableAmount"

    def table(cases):
        """(description, XML, data, None and lines that must / must not be visible, or the error, extra arguments)."""
        jobs = [(x if isinstance(x, bytes) else x.encode("utf-8"), d, preset, *extra) for _, x, d, preset, _, _, _, extra in cases]
        for i, via, ok, msg, pdf in both(tmp, jobs):
            desc, _, _, _, needle, shown, hidden, _ = cases[i]
            if needle is not None:
                check_refused(f"{via} {desc}", ok, msg, pdf, needle)
                continue
            lines = pdf_lines(pdf) if ok else []
            text = "\n".join(lines)
            check(ok and all(s in lines for s in shown) and not any(h in text for h in hidden) and attached_xml(pdf) == jobs[i][0],
                  f"accepted: {via} {desc}", (msg, lines))

    plain = ([], {})
    good = lambda desc, x, d, shown=(), hidden=(), extra=plain, preset="invoice": (desc, x, d, preset, None, shown, hidden, extra)
    bad = lambda desc, x, d, needle, preset="invoice": (desc, x, d, preset, needle, (), (), plain)

    print("== 9a. Whitespace, case and punctuation do not hide a payment status")
    cases = []
    for name, pad in [("LF", "\n"), ("CR", "\r"), ("CRLF", "\r\n"), ("tab", "\t"), ("NBSP", "\u00a0"), ("narrow NBSP", "\u202f"),
                      ("vertical tab", "\x0b"), ("form feed", "\x0c"), ("mixed", " \n\u00a0\t")]:
        for where, wrap in [("after", "{0}" + pad), ("before", pad + "{0}")]:
            cases.append(bad(f"{name} {where} PAID, 100.00 due", simple, {**data, "status": wrap.format("PAID")}, conflict))
            cases.append(bad(f"{name} {where} unpaid, nothing due", prepaid, {**data, "invoice": {"status": wrap.format("unpaid")}}, conflict))
    # No WinAnsi form: refused as every other unsupported character.
    cases += [bad(f"U+{ord(c):04X} after PAID", simple, {**data, "status": "PAID" + c}, "unsupported") for c in "\u2003\u2028\u3000\u200b\ufeff\u0085"]
    cases += [
        bad("mixed case", simple, {**data, "status": "pAiD\n"}, conflict),
        bad("inner line break", simple, {**data, "status": "Paid\n in\u00a0full"}, conflict),
        bad("punctuation", simple, {**data, "status": "(PAID!)"}, conflict),
        bad("soft hyphen", simple, {**data, "status": "PA\u00adID"}, conflict),
        bad("blank invoice.status, then PAID", simple, {**data, "invoice": {"status": " "}, "status": "PAID"}, conflict),
        good("padded PAID, nothing due", prepaid, {**data, "status": "\nPAID\u00a0"}, ["PAID NET 30"]),
        good("padded UNPAID, 100.00 due", simple, {**data, "status": "UNPAID\n"}, ["UNPAID NET 30"]),
    ]
    for name, blank in [("empty", ""), ("space", " "), ("LF", "\n"), ("NBSP", "\u00a0"), ("mixed", "\t \r\n\u00a0")]:
        cases.append(good(f"{name} status is absent, nothing due", prepaid, {**data, "status": blank}, ["PAID NET 30"]))
        cases.append(good(f"{name} status is absent, 100.00 due", simple, {**data, "invoice": {"status": blank}}, ["UNPAID NET 30"]))
    table(cases)

    print("== 9b. The currency of the XML is displayed")
    euro = ["\u20ac"]
    symbols = lambda c: ["Total (TTC) " + c + "120.00", "Already Paid -" + c + "20.00", "Amount Due " + c + "100.00", f"Conseil 1 {c}100.00 {c}100.00"]
    cases = []
    for iso, mark in [("USD", "$"), ("GBP", "\u00a3"), ("CHF", "CHF "), ("CAD", "CAD "), ("JPY", "JPY ")]:
        x = simple.replace("EUR", iso)
        for cur in (iso, iso.capitalize(), iso.lower(), f" {iso}\t"):
            cases.append(good(f"JSON {cur!r}, XML {iso}", x, {**data, "currency": cur}, symbols(mark), euro))
        cases.append(good(f"no JSON currency, XML {iso}", x, without("currency"), symbols(mark), euro))
        cases.append(good(f"JSON {iso}, XML {iso.lower()}", simple.replace(">EUR<", f">{iso.lower()}<"), {**data, "currency": iso}, symbols(mark), euro))
    cad, usd = simple.replace("EUR", "CAD"), simple.replace("EUR", "USD")
    price = lambda p, d=data: {**d, "items": [{**data["items"][0], "unit_price": p}]}
    cases += [
        good("JSON Eur, XML EUR", simple, {**data, "currency": "Eur"}, symbols("\u20ac")),
        good("JSON $, XML USD", usd, {**data, "currency": "$"}, symbols("$"), euro),
        good("CAD, French locale", cad, price("100,00", {**data, "currency": "CAD"}),
             ["Total (TTC) 120,00 CAD", "Already Paid -20,00 CAD", "Amount Due 100,00 CAD"], euro, (["--locale", "fr"], {"locale": "fr"})),
        good("CAD, nothing prepaid", xmls["control"].replace("EUR", "CAD"), {**data, "currency": "CAD"}, ["Total Due (TTC) CAD 120.00"], euro),
        bad("JSON EUR, XML CAD", cad, data, "currency <InvoiceCurrencyCode> (CAD) does not match"),
        bad("JSON CAD, XML USD", usd, {**data, "currency": "CAD"}, "currency <InvoiceCurrencyCode> (USD) does not match"),
        bad("no JSON currency, prices in euros, XML USD", usd, price("\u20ac100.00", without("currency")), "mixed currency"),
        bad("prices in dollars, XML CAD", cad, price("$100.00", without("currency")), "mixed currency"),
        bad("XML currency that is not an ISO code", simple.replace(">EUR<", ">EURO<"), without("currency"), "(EURO) is not a three-letter ISO 4217 code"),
        bad("XML currency symbol, custom document", simple.replace(">EUR<", ">\u20ac<"), None, "is not a three-letter ISO 4217 code", None),
    ]
    table(cases)

    print("== 9c. The invoice number of the XML is displayed when the data has none")
    shown = ["Client Test Client Invoice No. TEST-120"]
    fallback = ["INV-0001"]
    cases = [
        good("no number", simple, without("number"), shown, fallback),
        good("empty number", simple, {**data, "number": ""}, shown, fallback),
        good("blank number", simple, {**data, "number": " "}, shown, fallback),
        good("null invoice.number", simple, {**without("number"), "invoice": {"number": None}}, shown, fallback),
        good("accented XML number", simple.replace("TEST-120", "\u00c9-120"), without("number"), ["Client Test Client Invoice No. \u00c9-120"], fallback),
        good("credit note", simple, {**without("number"), "kind": "credit_note"}, ["Client Test Client Credit Note No. TEST-120"], fallback),
        bad("XML number that cannot be printed", simple.replace("TEST-120", "\u0141-120"), without("number"), "unsupported character"),
        bad("different number", simple, {**data, "number": "TEST-121"}, "invoice number <ExchangedDocument/ID> (TEST-120) does not match"),
    ]
    table(cases)
    for i, via, ok, msg, pdf in both(tmp, [(simple.encode(), without("number"), "invoice", [], {})]):
        check(ok and any("Invoice TEST-120 \u00b7 Page 1/1" in ln for ln in pdf_lines(pdf)), f"{via} footer shows the XML number", msg)

    print("== 9d. Wide amounts stay inside their cards (raster)")
    cents = lambda c: f"{c // 100}.{c % 100:02d}"
    group = lambda c: f"{c // 100:,}.{c % 100:02d}"
    cases, dues = [], []
    for cur, net, paid in [("CHF", 1000000000, 2001), ("CHF", 1000000000, 0), ("CAD", 37500000000000000, 2001), ("CAD", 37500000000000000, 0), ("EUR", 10000, 2000)]:
        vat, due = net // 5, net + net // 5 - paid
        x = once(simple.replace("EUR", cur), ">120.00<", f">{cents(net + vat)}<")
        x = once(once(x, ">20.00</ram:TotalPrepaidAmount>", f">{cents(paid)}</ram:TotalPrepaidAmount>"), ">100.00</ram:DuePayableAmount>", f">{cents(due)}</ram:DuePayableAmount>")
        cases.append((x.encode(), price(cents(net), {**data, "currency": cur}), "invoice", [], {}))
        dues.append(("\u20ac" if cur == "EUR" else "") + group(due))
    for i, via, ok, msg, pdf in both(tmp, cases):
        check(ok and "overflow" not in msg and amount_inside_card(pdf, dues[i]), f"{via} {dues[i]} is complete inside the dark card", msg)

    print("== 9e. XML declaration, processing instructions, characters, encoding")
    decl = '<?xml version="1.0" encoding="UTF-8"?>'
    declared = lambda d: once(simple, decl, d)
    malformed, version, encoding = "malformed XML declaration", "unsupported XML version", "unsupported encoding"
    pi = "invalid processing instruction name"
    name = "<ram:Name>Conseil</ram:Name>"
    text = lambda t: once(simple, name, f"<ram:Name>{t}</ram:Name>")
    raw = lambda b: once(simple.encode(), b"Conseil", b)
    rows = [
        ("no declaration", declared(""), None),
        ("version only", declared("<?xml version='1.0'?>"), None),
        ("lower-case encoding, standalone, spaces", declared("<?xml\n version = '1.0'\tencoding = \"utf-8\" standalone='yes' ?>"), None),
        ("standalone without encoding", declared('<?xml version="1.0" standalone="no"?>'), None),
        ("byte order mark", "\ufeff" + simple, None),
        ("duplicate version", declared('<?xml version="1.0" version="1.0"?>'), malformed),
        ("duplicate encoding", declared('<?xml version="1.0" encoding="UTF-8" encoding="UTF-8"?>'), malformed),
        ("character reference as encoding", declared('<?xml version="1.0" encoding="&#x0;"?>'), malformed),
        ("entity as encoding", declared('<?xml version="1.0" encoding="&bogus;"?>'), malformed),
        ("encoding before version", declared('<?xml encoding="UTF-8" version="1.0"?>'), malformed),
        ("standalone before encoding", declared('<?xml version="1.0" standalone="yes" encoding="UTF-8"?>'), malformed),
        ("no version", declared('<?xml encoding="UTF-8"?>'), malformed),
        ("empty declaration", declared("<?xml?>"), malformed),
        ("unquoted version", declared("<?xml version=1.0?>"), malformed),
        ("mismatched quotes", declared("<?xml version=\"1.0'?>"), malformed),
        ("no space between fields", declared('<?xml version="1.0"encoding="UTF-8"?>'), malformed),
        ("bad standalone", declared('<?xml version="1.0" standalone="maybe"?>'), malformed),
        ("unknown field", declared('<?xml version="1.0" lang="fr"?>'), malformed),
        ("empty encoding", declared('<?xml version="1.0" encoding=""?>'), malformed),
        ("trailing text", declared('<?xml version="1.0" x?>'), malformed),
        ("version 2.0", declared('<?xml version="2.0"?>'), version),
        ("upper-case XML target", declared('<?XML version="1.0"?>'), pi),
        *[(f"processing instruction <?{p}?>", once(simple, ">100.00</ram:DuePayableAmount>", f">1<?{p}?>00.00</ram:DuePayableAmount>"), pi)
          for p in ("x!", "x/y z", "x:y", "x\u00d7", "x=1")],
        ("illegal name start in a processing instruction", text("<?\u00d7 y?>"), pi),
        ("processing instruction before the root", once(simple, decl, decl + "<?x!?>"), pi),
        ("valid processing instructions", text("<?x?><?x-1.y z?><?\u00e9t\u00e9 ! ?><?xml-stylesheet a?>Conseil"), None),
        ("illegal character in an element name", text("<ram:X\u00d7/>"), "character not allowed in an element or attribute name"),
        ("illegal character in an attribute name", text("<ram:X a\u2014='1'/>"), "character not allowed in an element or attribute name"),
        ("valid UTF-8 text, two to four bytes", text("\u00c9t\u00e9 \u20ac \u4e2d \U0001f600 \ufffd \ud7ff \ue000 \x7f"), None),
        *[(f"invalid UTF-8 {b.hex()}", raw(b), "invalid UTF-8") for b in
          (b"\xff", b"\x80", b"\xe9 ", b"\xc0\xaf", b"\xe2\x82", b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"\xf8\x88\x80\x80\x80")],
        ("invalid UTF-8 in a comment", once(simple.encode(), b"Conseil", b"Conseil<!-- \xff -->"), "invalid UTF-8"),
        ("invalid UTF-8 after the root", simple.encode() + b"<!-- \xff -->", "invalid UTF-8"),
        ("UTF-16 file", simple.encode("utf-16"), "invalid UTF-8"),
        ("literal U+FFFE", text("\ufffe"), "character not allowed in XML"),
        ("literal U+FFFF in an attribute", text("<ram:X a='\uffff'/>"), "character not allowed in XML"),
        ("reference to U+FFFF", text("&#xFFFF;"), "invalid numeric character reference"),
        ("NUL", text("\x00"), "control character"),
        *[(f"declared {e}", declared(f'<?xml version="1.0" encoding="{e}"?>'), encoding) for e in ("ISO-8859-1", "windows-1252", "UTF-16", "US-ASCII")],
        ("ISO-8859-1 file", declared('<?xml version="1.0" encoding="ISO-8859-1"?>').replace("Conseil", "\u00c9t\u00e9").encode("latin-1"), "invalid UTF-8"),
    ]
    cases = []
    for desc, x, needle in rows:
        for how, d, preset in [("invoice preset", data, "invoice"), ("custom document, no data", None, None)]:
            cases.append(good(f"{desc} ({how})", x, d, preset=preset) if needle is None else bad(f"{desc} ({how})", x, d, needle, preset))
    table(cases)
    latin = declared('<?xml version="1.0" encoding="ISO-8859-1"?>').replace("TEST-120", "\u00c9-120")
    table([bad("UTF-8 number in a file declared ISO-8859-1", latin, {**data, "number": "\u00c9-120"}, encoding),
           good("the same declared UTF-8", simple.replace("TEST-120", "\u00c9-120"), {**data, "number": "\u00c9-120"}, ["Client Test Client Invoice No. \u00c9-120"])])

    print("== 9f. MINIMUM, as documented")
    minimum = once(simple, f">{EN}<", f">{PROFILES[0][0]}<")
    paid = "    <ram:TotalPrepaidAmount>20.00</ram:TotalPrepaidAmount>\n"
    table([good("MINIMUM with a prepaid amount that adds up", minimum, data, ["Amount Due \u20ac100.00"]),
           bad("MINIMUM with an unexplained amount due", once(minimum, paid, ""), data, "MINIMUM profile has no prepaid")])

    print("== 9g. Without --facturx nothing changes")
    out = os.path.join(tmp, "plain.pdf")
    for desc, d, want in [("Usd", {**data, "currency": "Usd"}, "Total Due (TTC) \u20ac120.00"), ("no number", without("number"), "Client Test Client Invoice No. INV-0001")]:
        r = run(["render", "--preset", "invoice", "--data", write(os.path.join(tmp, "plain.json"), json.dumps(d)), out])
        check(r.returncode == 0 and want in pdf_lines(out), f"plain invoice, {desc}: {want}", r.stdout)


def review3_tests(tmp):
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    simple, prepaid, control = (read(os.path.join(FIXTURES, n + ".xml")).decode("utf-8") for n in ("simple", "prepaid", "control"))
    unnumbered = {k: v for k, v in data.items() if k != "number"}
    no_currency = {k: v for k, v in data.items() if k != "currency"}

    # pdftotext may join letter-spaced words again, so spaces do not count here.
    visible = lambda want, lines: want.replace(" ", "") in "\n".join(lines).replace(" ", "")

    def table(cases, source=None):
        """(description, XML, data, error or None, lines that must be visible); `source` makes it a custom document."""
        jobs = [(x.encode("utf-8"), d, None if source else "invoice", [], {}) for _, x, d, _, _ in cases]
        for i, via, ok, msg, pdf in both(tmp, jobs, source or DOC):
            desc, _, _, needle, shown = cases[i]
            if needle is not None:
                check_refused(f"{via} {desc}", ok, msg, pdf, needle)
                continue
            lines = pdf_lines(pdf) if ok else []
            check(ok and all(visible(w, lines) for w in shown) and attached_xml(pdf) == jobs[i][0], f"accepted: {via} {desc}", (msg, lines))

    print("== 10a. Letter-spaced payment statuses")
    conflict = "conflicts with the Factur-X XML DuePayableAmount"
    spaced = lambda word, sep=" ": sep.join(word)
    cases = []
    for name, sep in [("space", " "), ("two spaces", "  "), ("tab", "\t"), ("LF", "\n"), ("NBSP", "\u00a0"), ("soft hyphen", "\u00ad"), ("narrow NBSP", "\u202f"),
                      ("full stop", "."), ("hyphen", "-"), ("middle dot", "\u00b7"), ("underscore", "_"), ("mixed", " \u00a0-")]:
        cases.append((f"PAID split by {name}, 100.00 due", simple, {**data, "status": spaced("PAID", sep)}, conflict, ()))
        cases.append((f"unpaid split by {name}, nothing due", prepaid, {**data, "invoice": {"status": spaced("unpaid", sep)}}, conflict, ()))
    cases += [(f"{spaced(w)!r}, 100.00 due", simple, {**data, "status": spaced(w)}, conflict, ()) for w in ("PAY\u00c9E", "PAY\u00c9", "acquitt\u00e9e", "SETTLED", "PAID IN FULL")]
    cases += [(f"{w!r}, nothing due", prepaid, {**data, "status": w}, conflict, ())
              for w in ("UN PAID", "un-paid", "O V E R D U E", "I M P A Y \u00c9 E", "N O T  P A I D", "\u00c0 P A Y E R", "PART IALLY PAID")]
    cases += [(f"U+{ord(c):04X} inside PAID", simple, {**data, "status": spaced("PAID", c)}, "unsupported", ()) for c in "\u2009\u2003\u200b"]
    cases += [
        ("P A I D, nothing due", prepaid, {**data, "status": "P A I D"}, None, ["P A I D NET 30"]),
        ("U N P A I D, 100.00 due", simple, {**data, "status": "U N P A I D"}, None, ["U N P A I D NET 30"]),
        ("UNPAID is not PAID", simple, {**data, "status": "UNPAID"}, None, ["\nUNPAID NET 30"]),
        ("NOT PAID is not PAID", simple, {**data, "status": "NOT PAID"}, None, ["NOT PAID NET 30"]),
    ]
    for word in ("DRAFT", "PENDING", "CREDIT NOTE", "NET 30", "D R A F T", "SENT", "PREPAID CARD", "PAYMENT PENDING"):
        for how, x in [("100.00 due", simple), ("nothing due", prepaid)]:
            cases.append((f"{word!r} is no payment claim, {how}", x, {**data, "status": word}, None, [f"{word} NET 30"]))
    table(cases)

    print("== 10b. Amounts in the data are in the currency of the XML")
    in_xml = lambda iso, x=simple: x.replace("EUR", iso)
    foreign = "is not in the Factur-X XML currency <InvoiceCurrencyCode>"
    item = lambda **kw: {"items": [{**data["items"][0], **kw}]}
    usd = {**data, "currency": "USD"}
    cases = []
    for key, amount in [("ht", "100.00"), ("vat", "20.00"), ("ttc", "120.00")]:
        for text in (f"\u20ac{amount}", f"{amount} \u20ac", f"EUR {amount}", f"\u00a3{amount}", f"{amount} chf"):
            cases.append((f"totals.{key} {text!r}, XML USD", in_xml("USD"), {**usd, "totals": {key: text}}, f"totals.{key} (", ()))
        for text in (f"${amount}", f"USD {amount}", f"{amount} usd", amount, float(amount)):
            cases.append((f"totals.{key} {text!r}, XML USD", in_xml("USD"), {**usd, "totals": {key: text}}, None, ["Amount Due $100.00"]))
    cases += [
        ("totals.ttc in dollars, XML EUR", simple, {**data, "totals": {"ttc": "$120.00"}}, foreign, ()),
        ("totals.ttc in dollars, no JSON currency, XML EUR", simple, {**no_currency, "totals": {"ttc": "$120.00"}}, foreign, ()),
        ("totals.ttc in dollars, XML CAD", in_xml("CAD"), {**data, "currency": "CAD", "totals": {"ttc": "$120.00"}}, foreign, ()),
        ("totals.ttc in euros, XML EUR", simple, {**data, "totals": {"ttc": "120,00 \u20ac"}}, None, ["Amount Due"]),
        ("plain totals, XML CAD", in_xml("CAD"), {**data, "currency": "CAD", "totals": {"ttc": "120.00"}}, None, ["Amount Due CAD 100.00"]),
        ("totals.ttc in francs, XML CHF", in_xml("CHF"), {**data, "currency": "CHF", "totals": {"ttc": "CHF 120.00"}}, None, ["Amount Due CHF 100.00"]),
        ("unit_price in euros, XML USD", in_xml("USD"), {**usd, **item(unit_price="\u20ac100.00")}, "mixed currency", ()),
        ("item total in euros, XML USD", in_xml("USD"), {**usd, **item(total="\u20ac100.00")}, "mixed currency", ()),
        ("unit_price in dollars, XML USD", in_xml("USD"), {**usd, **item(unit_price="$100.00", total="$100.00")}, None, ["Amount Due $100.00"]),
        ("another currency in free text", simple, {**data, "notes": "About $130.00", **item(description="Gift card $100")}, None, ["Gift card $100"]),
    ]
    table(cases)
    # Custom documents: the amounts printed are those of the data.
    show = 'doc a4\nh1 "Invoice"\np "Total {{%s}}"\n'
    dollars = in_xml("USD", control)
    for key in ("total", "grand_total"):
        table([
            (f"custom {key} in euros, XML USD", dollars, {"currency": "USD", key: "\u20ac120.00"}, foreign, ()),
            (f"custom {key} in euros, no JSON currency, XML USD", dollars, {key: "120.00 EUR"}, foreign, ()),
            (f"custom {key} in dollars, XML USD", dollars, {"currency": "USD", key: "$120.00"}, None, ["Total $120.00"]),
            (f"custom {key} as a plain number, XML USD", dollars, {"currency": "USD", key: 120.5 - 0.5}, None, ["Total 120.0"]),
        ], show % key)
    table([(f"custom totals.ttc {text!r}, XML {iso}", in_xml(iso, control), {"totals": {"ttc": text}}, needle, [] if needle else [f"Total {text}"])
           for text, iso, needle in [
               ("\u20ac120.00", "USD", foreign), ("120.00 \u20ac TTC", "EUR", None), ("CAD 120.00", "USD", foreign), ("CAD 120.00", "CAD", None),
               ("$120.00 CAD", "CAD", None), ("$120.00 CAD", "USD", foreign), ("$120.00", "CAD", foreign), ("US$120.00", "USD", None),
               ("US$120.00", "CAD", foreign), ("C$120.00", "CAD", None), ("C$120.00", "USD", foreign), ("C$120.00", "EUR", foreign),
               ("\u00a5120.00", "JPY", None), ("\u00a5120.00", "EUR", foreign), ("120.00", "SEK", None)]], show % "totals.ttc")
    table([("custom item price in euros, XML USD", dollars, {"lines": [{"price": "$1.00"}, {"price": "\u20ac119.00"}]}, "lines[1].price (", ()),
           ("custom second currency under its own key", dollars, {"total": "$120.00", "vat_eur": "\u20ac18.00"}, None, ["Invoice"])],
          'doc a4\nh1 "Invoice"\n')

    print("== 10c. The displayed number is the validated one")
    shown = ["Invoice No. TEST-120", "Invoice TEST-120 \u00b7 Page 1/1"]
    cases = []
    for name, junk in [("empty", ""), ("space", " "), ("tab", "\t"), ("LF", "\n"), ("NBSP", "\u00a0"), ("false", False), ("true", True), ("null", None), ("array", ["X"]), ("object", {"a": "X"})]:
        cases += [
            (f"{name} invoice.number, then number", simple, {**data, "invoice": {"number": junk}}, None, shown),
            (f"{name} invoice.number, then invoice_number", simple, {**unnumbered, "invoice": {"number": junk}, "invoice_number": "TEST-120"}, None, shown),
            (f"{name} invoice_number, then number", simple, {**data, "invoice_number": junk}, None, shown),
            (f"{name} everywhere, then the XML", simple, {**data, "invoice": {"number": junk}, "invoice_number": junk, "number": junk}, None, shown),
        ]
    cases += [
        ("padded number", simple, {**data, "number": " TEST-120\n"}, None, shown),
        ("numeric number", simple.replace("TEST-120", "120"), {**data, "number": 120}, None, ["Invoice No. 120", "Invoice 120 \u00b7 Page 1/1"]),
        ("false invoice.number, then a different number", simple, {**data, "invoice": {"number": False}, "number": "TEST-121"}, "(TEST-120) does not match", ()),
        ("the first usable alias is compared", simple, {**data, "invoice": {"number": "TEST-121"}}, "(TEST-120) does not match", ()),
    ]
    table(cases)

    print("== 10d. The number is literal text in the footer")
    many = {"items": [{**data["items"][0], "unit_price": "1.00"}] * 100}
    jobs, numbers = [], []
    for number in ("TEST-{page}", "{pages}", "{page}/{pages}", "{{page}}", "{page", "a{b}c"):
        x = simple.replace("TEST-120", number)
        for d in ({**unnumbered, **many}, {**data, **many, "number": number}):
            jobs.append((x.encode(), d, "invoice", [], {}))
            numbers.append(number)
    for i, via, ok, msg, pdf in both(tmp, jobs):
        text = "\n".join(pdf_lines(pdf)) if ok else ""
        pages = text.count("\u00b7 Page ")
        check(ok and pages > 1 and all(f"Invoice {numbers[i]} \u00b7 Page {n}/{pages}" in text for n in range(1, pages + 1)) and f"Invoice No. {numbers[i]}" in text,
              f"{via} {numbers[i]!r} from the {'data' if i % 2 else 'XML'}, on every page", (msg, text[-300:]))

    print("== 10e. The KPI reflow flag cannot be set from markup")
    strip = 'doc a4\nkpi "One" "CHF 11,999,979.99" ""{}\nkpi "Two" "123"\nkpi "Three" "456"\nkpi "Four" "789"\n'
    variants = [" neutral", " neutral reflow", ' "neutral" "reflow"', " neutral reflow=true", " neutral reflow reflow"]
    work = tempfile.mkdtemp(dir=tmp)
    reqs = []
    for i, v in enumerate(variants):
        r = run(["render", write(os.path.join(work, f"{i}.ratpress"), strip.format(v)), "--embed-font", "sans", os.path.join(work, f"{i}-CLI.pdf")])
        check(r.returncode == 0 and b"kpi value is" in r.stdout, f"CLI kpi{v}: one row, overflow warning kept", r.stdout)
        reqs.append({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "render_document", "arguments": {"source": strip.format(v), "output_path": f"{i}-MCP.pdf"}}})
    r = run(["mcp", "--root", work, "--embed-font", "sans"], "".join(json.dumps(q) + "\n" for q in reqs).encode())
    for o in map(json.loads, r.stdout.splitlines()):
        check("kpi value is" in o["result"]["content"][0]["text"], f"MCP kpi{variants[o['id']]}: one row, overflow warning kept", o)
    for via in ("CLI", "MCP"):
        base = read(os.path.join(work, f"0-{via}.pdf"))
        for i, v in enumerate(variants[1:], 1):
            check(read(os.path.join(work, f"{i}-{via}.pdf")) == base, f"{via} kpi{v}: same bytes as without the extra words")

    print("== 10f. Without --facturx nothing changes")
    out = os.path.join(tmp, "plain3.pdf")
    for desc, d, want in [
        ("P A I D", {**data, "status": "P A I D"}, "P A I D NET 30"),
        ("totals.ttc in dollars", {**data, "totals": {"ttc": "$120.00"}}, "Total Due (TTC) \u20ac120.00"),
        ("false invoice.number", {**data, "invoice": {"number": False}}, "Client Test Client Invoice No. false"),
    ]:
        r = run(["render", "--preset", "invoice", "--data", write(os.path.join(tmp, "plain3.json"), json.dumps(d)), out])
        check(r.returncode == 0 and visible(want, pdf_lines(out)), f"plain invoice, {desc}: {want}", r.stdout)


def review4_tests(tmp):
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    simple, prepaid, control = (read(os.path.join(FIXTURES, n + ".xml")).decode("utf-8") for n in ("simple", "prepaid", "control"))
    in_xml = lambda iso, x=control: x.replace("EUR", iso)

    def table(cases, source=None):
        """(description, XML, data, error or None, visible line or None); `source` makes it a custom document."""
        jobs = [(x.encode("utf-8"), d, None if source else "invoice", [], {}) for _, x, d, _, _ in cases]
        for i, via, ok, msg, pdf in both(tmp, jobs, source or DOC):
            desc, _, _, needle, shown = cases[i]
            if needle is not None:
                check_refused(f"{via} {desc}", ok, msg, pdf, needle)
                continue
            lines = pdf_lines(pdf) if ok else []
            check(ok and (shown is None or shown in " ".join(lines)) and attached_xml(pdf) == jobs[i][0], f"accepted: {via} {desc}", (msg, lines))

    print("== 11a. Qualified, negated and French payment statuses")
    conflict = "conflicts with the Factur-X XML DuePayableAmount"
    paid = ["100% PAID", "PAID IN FULL (100%)", "PAID IN FULL - THANK YOU", "Paid 24/12/2026", "PAID100%", "PAID - 100,00 %", "1 0 0 % P A I D",
            "ACQUITTE", "Acquitt\u00e9e", "SOLDE", "Sold\u00e9e", "SOLD\u00c9", "R\u00c9GL\u00c9E", "REGLE", "R\u00e9gl\u00e9 le 12/12", "PAYEE - MERCI", "Facture pay\u00e9e",
            "DELIVERED / PAID", "NOT SHIPPED, PAID", "PAID - NOT YET SHIPPED", "PAID - PARTIALLY SHIPPED", "PAID (2% DISCOUNT APPLIED)", "VAT 20% - PAID",
            "SETTLED, THANK YOU", "NOTHING DUE", "R E G L E E", "Pay\u00e9e\u00a0int\u00e9gralement", "Paid \u2013 visa"]
    unpaid = ["UNPAID (OVERDUE)", "UNPAID - DUE NOW", "NON PAYEE", "NON PAYE", "Non pay\u00e9e", "NON-PAY\u00c9", "Impay\u00e9e !", "IMPAYE", "NOT YET PAID", "HAS NOT BEEN PAID",
              "Pas encore pay\u00e9e", "NON REGLEE", "Non r\u00e9gl\u00e9e", "NON ACQUITTEE", "Non sold\u00e9e", "UNSETTLED", "NEVER PAID", "TO BE PAID", "\u00c0 payer", "A PAYER AVANT LE 31/12",
              "Reste \u00e0 payer", "\u00c0 r\u00e9gler", "SOLDE A PAYER", "SOLDE NON REGLE", "Solde d\u00fb", "DUE NOW", "BALANCE DUE", "PAYMENT OVERDUE", "OVERDUE - 30 DAYS", "\u00c9chue",
              "PARTIALLY PAID", "PARTLY PAID", "Partiellement pay\u00e9e", "R\u00e9gl\u00e9e partiellement", "PAID IN PART", "50% PAID", "PAID (50%)", "Pay\u00e9e \u00e0 50 %", "PAID: NO", "N O N  P A Y E E",
              "NOT PAID IN FULL"]
    neutral = ["DRAFT", "CREDIT NOTE", "PROFORMA", "PRO FORMA", "ESTIMATE", "PENDING", "NET 30", "PAYMENT PENDING", "PREPAID CARD", "PRE-PAID CARD", "PREPAID", "EN ATTENTE DE PAIEMENT",
               "En attente de r\u00e8glement", "SOLDE EN ATTENTE", "AWAITING PAYMENT", "DEPOSIT PAID", "Acompte pay\u00e9", "DUE DATE 31/12", "NOT OVERDUE", "SENT", "BROUILLON", "DEVIS", "SOLDER", "PAYROLL",
               "UNDERPAID", "DUES", "PARTIAL DELIVERY"]
    cases = []
    for w in paid:
        cases += [(f"{w!r}, 100.00 due", simple, {**data, "status": w}, conflict, None), (f"{w!r}, nothing due", prepaid, {**data, "status": w}, None, None)]
    for w in unpaid:
        cases += [(f"{w!r}, nothing due", prepaid, {**data, "invoice": {"status": w}}, conflict, None), (f"{w!r}, 100.00 due", simple, {**data, "invoice": {"status": w}}, None, None)]
    for w in neutral:
        cases += [(f"{w!r} is no payment claim, {how}", x, {**data, "status": w}, None, None) for how, x in (("100.00 due", simple), ("nothing due", prepaid))]
    for w in ("PAID / UNPAID", "SOLDEE (UNPAID)"):  # contradicts itself, so it never fits
        cases += [(f"{w!r}, {how}", x, {**data, "status": w}, conflict, None) for how, x in (("100.00 due", simple), ("nothing due", prepaid))]
    table(cases)

    print("== 11b. Dollar signs of other countries")
    foreign = "is not in the Factur-X XML currency <InvoiceCurrencyCode>"
    show = 'doc a4\nh1 "Invoice"\np "Total {{totals.ttc}}"\n'
    amount = lambda text, iso, needle: (f"totals.ttc {text!r}, XML {iso}", in_xml(iso), {"currency": iso, "totals": {"ttc": text}}, needle, None if needle else f"Total {text}")
    signs = {"US$": "USD", "C$": "CAD", "CA$": "CAD", "A$": "AUD", "AU$": "AUD", "NZ$": "NZD", "HK$": "HKD", "S$": "SGD", "SG$": "SGD", "MX$": "MXN", "NT$": "TWD", "R$": "BRL"}
    cases = [amount(f"{sign}120.00", iso, None if iso == own else foreign)
             for sign, own in signs.items() for iso in dict.fromkeys(("CAD", "AUD", "JPY", "USD", "EUR", own))]
    cases += [amount(t, "CAD", foreign) for t in ("hk$120.00", "HK$ 120.00", "HK $120.00", "120.00 HK$", "$HK 120.00", "120.00 $ US", "$120.00", "X$120.00", "C$120.00 (HK$700.00)")]
    cases += [amount(t, "USD", foreign) for t in ("120.00 $CA", "120.00 $ CA", "CA $120.00", "R $120.00", "X$120.00")]
    cases += [amount(t, "CAD", None) for t in ("c$120.00", "120.00 $CA", "120.00 $ CA", "CA $120.00", "$120.00 CAD", "CAD $120.00", "C$120.00 TTC")]
    cases += [amount(t, "USD", None) for t in ("$120.00", "us$120.00", "U.S.$120.00", "120.00 $ US", "120.00 $ TTC", "$120.00 USD", "Total $120.00")]
    table(cases, show)
    table([("preset totals.ttc 'HK$120.00', XML CAD", in_xml("CAD"), {**data, "currency": "CAD", "totals": {"ttc": "HK$120.00"}}, "", None)])

    print("== 11c. ISO codes that are ordinary words")
    cases = [amount(t, "USD", None) for t in ("USD 120.00 (all taxes included)", "USD 120.00 (ALL TAXES INCLUDED)", "$120.00 all inclusive", "$120.00 all-inclusive", "$120.00 top tier",
                                               "$120.00 per cup", "All in: $120.00", "120.00 usd")]
    cases += [amount(f"$120.00 (we {w} it)", "USD", None) for w in ("all", "try", "top", "cup", "pen", "bob", "mad", "cad", "bam", "gel", "lak", "sos")]
    cases += [amount(t, "EUR", None) for t in ("120.00 EUR all taxes included", "120.00 EUR (try promo)", "\u20ac120.00 ALL TAXES INCLUDED")]
    cases += [amount(t, "USD", foreign) for t in ("120.00 CAD", "120.00 cad", "120.00 chf TTC", "chf 120.00", "mad 120.00", "ALL 120.00", "120.00 TRY", "$120.00 (CAD)", "120.00 (cad)", "120.00 cad TTC",
                                                  "USD 120.00 all taxes included, or EUR 110.00")]
    table(cases, show)
    usd = {**data, "currency": "USD"}
    table([("client.discount '10% on all orders'", in_xml("USD"), {**usd, "client": {**data.get("client", {}), "name": "ACME", "discount": "10% on all orders"}}, None, "ACME")])

    print("== 11d. Other currencies outside the amounts of the invoice")
    other = [("accounting_eur.vat", {"accounting_eur": {"currency": "EUR", "vat": "\u20ac18.00"}}),
             ("eur_equivalent.amount", {"eur_equivalent": {"amount": "\u20ac110.00"}}),
             ("capital_eur.amount", {"capital_eur": {"amount": "10 000 \u20ac"}}),
             ("previous_invoices[0].total", {"previous_invoices": [{"currency": "EUR", "total": "\u20ac85.00"}]}),
             ("issuer.capital.amount", {"issuer": {"name": "Atelier", "capital": {"amount": "\u20ac10,000"}}})]
    table([(name, in_xml("USD"), {**usd, **extra}, None, "Total Due (TTC) $120.00") for name, extra in other])
    table([(f"{name}, custom document", in_xml("USD"), {"currency": "USD", "total": "$120.00", **extra}, None, "Total $120.00") for name, extra in other],
          'doc a4\nh1 "Invoice"\np "Total {{total}}"\n')
    table([("accounting_eur.vat is shown", in_xml("USD"), {"currency": "USD", "total": "$120.00", **other[0][1]}, None, "VAT in EUR \u20ac18.00")],
          'doc a4\nh1 "Invoice"\np "VAT in EUR {{accounting_eur.vat}}"\n')
    inside = [("total", {"total": "\u20ac120.00"}), ("amount", {"amount": "\u20ac120.00"}), ("amount_due", {"amount_due": "120.00 EUR"}), ("totals.ttc", {"totals": {"ttc": "\u20ac120.00"}}),
              ("totals.ht", {"totals": {"ht": "\u20ac100.00"}}), ("totals.vat", {"totals": {"vat": "\u20ac20.00"}}), ("totals.currency", {"totals": {"currency": "EUR", "ttc": "120.00"}}),
              ("invoice.total", {"invoice": {"total": "\u20ac120.00"}}), ("invoice.currency", {"invoice": {"currency": "\u20ac"}}), ("total.amount", {"total": {"amount": "\u20ac120.00"}}),
              ("lines[0].unit_price", {"lines": [{"unit_price": "\u20ac100.00"}]}), ("taxes[0].amount", {"taxes": [{"rate": 20, "amount": "\u20ac20.00"}]})]
    table([(f"{name} in euros, XML USD, custom document", in_xml("USD"), {"currency": "USD", **d}, f"invoice data amount {name} (", None) for name, d in inside], DOC)
    table([(f"{name} in euros, XML USD", in_xml("USD"), {**usd, **d}, f"invoice data amount {name} (", None) for name, d in inside if name.startswith(("totals", "invoice", "amount"))])
    table([("currency EUR, XML USD", in_xml("USD"), data, "(USD) does not match", None),
           ("unit_price in euros, XML USD", in_xml("USD"), {**usd, "items": [{**data["items"][0], "unit_price": "\u20ac100.00"}]}, "mixed currency", None)])

    print("== 11e. A refused render creates no file")
    for i, (x, d) in enumerate([(simple, {**data, "status": "PAID IN FULL (100%)"}), (prepaid, {**data, "status": "UNPAID (OVERDUE)"}),
                                (in_xml("CAD"), {**data, "currency": "CAD", "notes": "x", "amount": "HK$120.00"}), (in_xml("USD"), {**usd, "amount": "\u20ac120.00"})]):
        work = tempfile.mkdtemp(dir=tmp)
        xml, js = write(os.path.join(work, "x.xml"), x), write(os.path.join(work, "d.json"), json.dumps(d))
        r = run(["render", "--preset", "invoice", "--data", js, "--attach-xml", xml, "--facturx", os.path.join(work, "out.pdf")])
        check(r.returncode != 0 and sorted(os.listdir(work)) == ["d.json", "x.xml"], f"CLI refusal {i}: nothing written", r.stdout)
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "render_preset", "arguments": {
            "preset": "invoice", "data": d, "output_path": "out.pdf", "attach_xml": "x.xml", "facturx": True}}}
        r = run(["mcp", "--root", work, "--embed-font", "sans"], (json.dumps(req) + "\n").encode())
        check(json.loads(r.stdout)["result"]["isError"] is True and sorted(os.listdir(work)) == ["d.json", "x.xml"], f"MCP refusal {i}: nothing written", r.stdout)


def review5_tests(tmp):
    data = json.loads(read(os.path.join(FIXTURES, "simple.json")))
    simple, prepaid, control = (read(os.path.join(FIXTURES, n + ".xml")).decode("utf-8") for n in ("simple", "prepaid", "control"))
    in_xml = lambda iso: control.replace("EUR", iso)
    half = once(once(simple, ">20.00</ram:TotalPrepaidAmount>", ">60.00</ram:TotalPrepaidAmount>"),
                ">100.00</ram:DuePayableAmount>", ">60.00</ram:DuePayableAmount>")
    conflict = "conflicts with the Factur-X XML DuePayableAmount"
    foreign = "is not in the Factur-X XML currency <InvoiceCurrencyCode>"

    def table(cases, source=None):
        """(description, XML, data, error or None, visible line or None); `source` makes it a custom document."""
        jobs = [(x.encode("utf-8"), d, None if source else "invoice", [], {}) for _, x, d, _, _ in cases]
        for i, via, ok, msg, pdf in both(tmp, jobs, source or DOC):
            desc, _, _, needle, shown = cases[i]
            if needle is not None:
                check_refused(f"{via} {desc}", ok, msg, pdf, needle)
                continue
            lines = pdf_lines(pdf) if ok else []
            check(ok and (shown is None or shown in " ".join(lines)) and attached_xml(pdf) == jobs[i][0], f"accepted: {via} {desc}", (msg, lines))

    def statuses(words, due_error, settled_error):
        table([(f"{w!r}, {how}", x, {**data, "status": w}, err, None)
               for w in words for how, x, err in (("100.00 due", simple, due_error), ("nothing due", prepaid, settled_error))])

    print("== 12a. Zero balances and full payments are paid claims")
    statuses(["BALANCE DUE: \u20ac0.00", "NO OUTSTANDING BALANCE", "RESTE \u00c0 PAYER : 0,00 \u20ac", "PAYMENT RECEIVED IN FULL", "FULL PAYMENT RECEIVED",
              "RIEN \u00c0 R\u00c9GLER", "ZERO DUE", "PAID - 0.00 DUE", "PAIEMENT RE\u00c7U EN TOTALIT\u00c9", "PAIEMENT INT\u00c9GRAL RE\u00c7U", "PAYMENT RECEIVED (100%)",
              "FULL PAYMENT OF \u20ac120.00 RECEIVED", "\u20ac0.00 DUE", "0,00 \u20ac \u00c0 PAYER", "BALANCE DUE: 0", "AMOUNT DUE (EUR): 0.00", "UNPAID BALANCE: \u20ac0.00",
              "AUCUN MONTANT D\u00db", "RIEN N'EST D\u00db", "SOLDE RESTANT D\u00db : 0,00 \u20ac", "RESTE \u00c0 PAYER : N\u00c9ANT", "NOTHING OWED", "NOTHING LEFT TO PAY",
              "NOTHING TO BE PAID", "NO BALANCE DUE", "PAID IN FULL - NO OUTSTANDING BALANCE", "PAID IN FULL - BALANCE DUE: \u20ac0.00", "BALANCE: \u20ac0.00",
              "PAID (0% REMAINING)", "Paid 24/12/2026 - 0.00 due"], conflict, None)

    print("== 12b. Payments that were not received, and amounts that are not zero")
    statuses(["NO PAYMENT RECEIVED", "AUCUN PAIEMENT RE\u00c7U", "AUCUN R\u00c8GLEMENT RE\u00c7U", "PAYMENT NOT RECEIVED", "PAIEMENT NON RE\u00c7U", "NO PAYMENT HAS BEEN RECEIVED YET",
              "FULL PAYMENT NOT RECEIVED", "PARTIAL PAYMENT RECEIVED", "NOTHING PAID", "AMOUNT PAID: \u20ac0.00", "\u20ac0.00 PAID", "BALANCE DUE: \u20ac0.50", "BALANCE DUE: \u20ac100.00",
              "BALANCE DUE: 1 000,00", "DUE 01/01/2027", "UNPAID - 0.00 RECEIVED", "DISCOUNT 0.00 - DUE NOW", "VAT 0% - DUE", "DUE: NO LATER THAN 31/12"], None, conflict)

    print("== 12c. Partial payments, whatever follows")
    partial = ["PAID (50% OF TOTAL)", "PAID 50% OF TOTAL", "PAID (50% REMAINING)", "PAID 50% ONLY", "PAID IN PART ONLY", "PAY\u00c9E \u00c0 50 % SEULEMENT", "PAY\u00c9E EN PARTIE SEULEMENT",
               "PAID ONLY 50%", "PAID 50% SO FAR", "PAID IN PART BY CARD", "PAID PARTIALLY BY CARD", "PAID: 0% OF TOTAL", "PAID 50 PERCENT", "50% OF TOTAL PAID", "50%-PAID",
               "50% PAID", "PARTIALLY PAID", "PAID 50%", "PAID: FALSE"]
    statuses(partial, None, conflict)
    table([(f"{w!r}, 60.00 of 120.00 due", half, {**data, "status": w}, None, "Amount Due \u20ac60.00") for w in partial])
    whole = ["100% PAID", "PAID IN FULL (100%)", "PAID IN FULL (50% BY CARD, 50% BY TRANSFER)", "PAID (2% DISCOUNT APPLIED)", "PAID (2% EARLY PAYMENT DISCOUNT)", "PAID (20% VAT)",
             "PAY\u00c9E - EN PARTIE LIVR\u00c9E", "PAID - NO. 123", "PAID"]
    statuses(whole, conflict, None)
    table([(f"{w!r}, 60.00 of 120.00 due", half, {**data, "status": w}, conflict, None) for w in whole])

    print("== 12d. Statuses without a claim, and plain ones")
    statuses(["DRAFT", "PENDING", "CREDIT NOTE", "PROFORMA", "ESTIMATE", "NET 30", "PAYMENT PENDING", "PAYMENT RECEIVED", "PAIEMENT RE\u00c7U", "GOODS RECEIVED IN FULL",
              "NOTHING OVERDUE", "NOT DUE", "30% DEPOSIT - PAID", "DEPOSIT PAYMENT RECEIVED"], None, None)
    statuses(["UNPAID", "UN-PAID", "U N P A I D", "NOT PAID"], None, conflict)

    print("== 12e. Currency codes next to the amount, dollar signs and prose")
    show = 'doc a4\nh1 "Invoice"\np "Total {{totals.ttc}}"\n'
    amount = lambda text, iso, needle: (f"totals.ttc {text!r}, XML {iso}", in_xml(iso), {"currency": iso, "totals": {"ttc": text}}, needle, None if needle else f"Total {text}")
    cases = [amount(t, "USD", foreign) for t in (
        "120.00 cad incl. tax", "120.00 Cad including VAT", "120.00 cad taxes included", "120.00 cad", "120.00 CAD incl. tax", "120.00 $ca", "120.00 $hk", "120.00 $au", "120.00 $Ca",
        "120.00 $CA", "120.00 $ CA TTC", "120.00 $ AU", "$ AU 120.00", "HK $120.00", "R $120.00", "TOTAL C $120.00", "USD 120.00 (CAN $165.00)")]
    cases += [amount(t, "USD", None) for t in (
        "120,00 $ AU TOTAL", "Plan B $120.00", "PLAN B $120.00", "120.00 $ CAN BE PAID ONLINE", "120,00 $ AU 31/12/2026", "120,00 $ au total", "USD 120.00 (all taxes included)",
        "USD 120.00 (we cad it)", "A $120.00", "US $120.00", "120.00 $us", "120.00 usd incl. tax")]
    cases += [amount(t, iso, None) for iso, t in (("CAD", "120.00 $ca"), ("CAD", "CAD $120.00"), ("CAD", "120.00 cad incl. GST"), ("HKD", "120.00 $hk"), ("AUD", "120.00 $au"), ("AUD", "AUD $120.00"))]
    cases += [amount(t, iso, foreign) for iso in ("EUR", "JPY", "CHF") for t in (f"{iso} $120.00", f"120.00 $ {iso}", f"{iso} 120.00 ($130.00)")]
    cases += [amount(f"{iso} 120.00", iso, None) for iso in ("EUR", "JPY", "CHF")]
    table(cases, show)

    print("== 12f. Nested amounts of the invoice")

    def nest(path, value):
        for key in reversed(path.split(".")):
            value = {key: value}
        return value

    usd = {**data, "currency": "USD"}
    inside = ["invoice.settlement.amount_due", "invoice.payment_details.amount_due", "invoice.totals.tax_breakdown.vat", "totals.breakdown.total", "invoice.totals.payable.amount",
              "invoice.payment.amount_due", "invoice.totals.payable_amount", "invoice.paymentDetails.amountDue", "invoice.charges.other.total", "settlement.amount_due"]
    inside += [f"invoice.settlement.{key}" for key in ("due", "total", "ttc", "ht", "vat", "payable", "paid", "prepaid", "rounding")]
    outside = ["accounting_eur.vat", "eur_equivalent.amount", "capital_eur.amount", "issuer.capital.amount", "invoice.accounting_eur.vat", "invoice.totals.eur_equivalent.amount",
               "invoice.previous_invoices.total", "invoice.issuer.capital.amount"]
    for path in inside + outside:
        text = f"Due {{{{{path}}}}}"
        custom = {"currency": "USD", "total": "$120.00"}
        table([(f"{path} in euros, custom document", in_xml("USD"), {**custom, **nest(path, "\u20ac120.00")}, f"invoice data amount {path} (" if path in inside else None, "Due \u20ac120.00"),
               (f"{path} in dollars, custom document", in_xml("USD"), {**custom, **nest(path, "$120.00")}, None, "Due $120.00")], f'doc a4\nh1 "Invoice"\np "{text}"\n')
    table([(f"{path} in euros, XML USD", in_xml("USD"), {**usd, **nest(path, "\u20ac120.00")}, f"invoice data amount {path} (" if path in inside else None, "Total Due (TTC) $120.00")
           for path in inside + outside if not path.startswith("issuer")])
    table([("previous_invoices[0].total in euros", in_xml("USD"), {**usd, "previous_invoices": [{"total": "\u20ac85.00"}]}, None, "Total Due (TTC) $120.00")])

    print("== 12g. The settlement of the independent fixtures")
    rounded = read(os.path.join(FIXTURES, "rounded.xml")).decode("utf-8")
    table([("control", control, data, None, "Total Due (TTC) \u20ac120.00"), ("simple", simple, data, None, "Total (TTC) \u20ac120.00 Already Paid -\u20ac20.00 Amount Due \u20ac100.00"),
           ("prepaid", prepaid, data, None, "Total (TTC) \u20ac120.00 Already Paid -\u20ac120.00 Amount Due \u20ac0.00"),
           ("rounded", rounded, data, None, "Total (TTC) \u20ac120.00 Rounding -\u20ac0.01 Amount Due \u20ac119.99")])
    table([(f"{name}, status badge", x, data, None, f"{badge} NET 30") for name, x, badge in (("control", control, "UNPAID"), ("simple", simple, "UNPAID"), ("prepaid", prepaid, "PAID"), ("rounded", rounded, "UNPAID"))])

    print("== 12h. Zero rates and payments after an unpaid claim are not zero balances")
    statuses(["UNPAID (0% VAT)", "UNPAID - 0% TVA", "UNPAID (0% PAID)", "IMPAYEE (0% PAYE)", "IMPAY\u00c9E (0% PAY\u00c9)", "UNPAID - 0% RECEIVED", "OVERDUE (0% PAID)",
              "UNPAID (0.00 VAT)", "DUE (0% VAT)", "DUE (0% PAID)", "UNPAID - 0.00 DISCOUNT", "DUE - 0.00 VAT", "UNPAID (0,00 % TVA)", "UNPAID - 0% DISCOUNT", "OVERDUE - 0.00 VAT",
              "UNPAID: 0% DE TVA", "UNPAID (\u20ac0.00 VAT)", "UNPAID (0.00 EUR TVA)", "UNPAID (0% REVERSE CHARGE)", "OVERDUE - 0.00 LATE FEES", "UNPAID (0% OF TOTAL PAID)",
              "UNPAID - 0% PAYMENT RECEIVED", "UNPAID - 0.00 ALREADY PAID", "UNPAID - US$0.00 PAID", "BALANCE DUE (0% VAT)", "TO BE PAID (0% VAT)", "\u00c0 PAYER (TVA 0%)",
              "u n p a i d (0 % v a t)", "UNPAID (0.00 OF 120.00 PAID)", "UNPAID (\u20ac0.00 OF \u20ac120.00 PAID)", "UNPAID (0% OF 120.00 EUR PAID)", "50% OF \u20ac120.00 PAID"], None, conflict)
    statuses(["BALANCE DUE: 0.00 EUR", "BALANCE DUE: 0%", "DUE: 0% OF TOTAL", "DUE: 0% OF 120.00", "BALANCE DUE: 0.00 OF 120.00", "PAID (0% REVERSE CHARGE)", "100% OF \u20ac120.00 PAID", "UNPAID: 0.00", "BALANCE DUE: \u20ac0.00 (0% VAT)", "BALANCE DUE: \u20ac0.00 VAT INCLUDED",
              "RESTE \u00c0 PAYER : 0,00 \u20ac TVA INCLUSE", "PAID (0% VAT)", "PAID (0% TAX)", "PAID - 0.00 VAT"], conflict, None)

    print("== 12i. Zero balances with a dollar sign of a country")
    signs = ["$", "USD ", "US$", "C$", "A$", "HK$", "CA$", "NZ$", "us$", "US$ ", "US $", "HK $", "U.S.$"]
    statuses([f"BALANCE DUE: {s}0.00" for s in signs] + ["US$0.00 DUE", "PAID - US$0.00 DUE", "BALANCE DUE US$0.00", "UNPAID BALANCE: HK$0.00"], conflict, None)
    statuses([f"BALANCE DUE: {s}100.00" for s in signs] + ["PAID: US$0.00", "US$0.00 PAID"], None, conflict)


def main(tmp):
    src = write(os.path.join(tmp, "doc.ratpress"), DOC)
    data = write(os.path.join(tmp, "inv.json"), json.dumps(INVOICE))
    pdf = os.path.join(tmp, "out.pdf")

    def render(xml_text, args):
        if os.path.exists(pdf):
            os.remove(pdf)
        xml = write(os.path.join(tmp, "in.xml"), xml_text)
        r = run(["render", *args, "--attach-xml", xml, "--facturx", pdf])
        try:
            rep = json.loads(r.stdout)
        except ValueError:
            rep = {}
        return r, rep, " | ".join(e.get("message", "") for e in rep.get("errors", []))

    preset = ["--preset", "invoice", "--data", data]
    custom = [src, "--data", data]

    def accepts(desc, xml_text, args=preset):
        r, rep, _ = render(xml_text, args)
        good = r.returncode == 0 and rep.get("ok") is True and os.path.exists(pdf)
        if good:
            out = os.path.join(tmp, "xml_out")
            subprocess.run(["pdfdetach", "-save", "1", "-o", out, pdf], check=True)
            with open(out, "rb") as f:
                good = f.read() == xml_text.encode("utf-8")
            good = good and subprocess.run(["qpdf", "--check", pdf], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        check(good, f"accepted: {desc}", (r.returncode, r.stdout))

    def rejects(desc, xml_text, *needles, args=preset):
        r, rep, msgs = render(xml_text, args)
        check(r.returncode != 0 and rep.get("ok") is False and all(n in msgs for n in needles) and not os.path.exists(pdf),
              f"rejected, no PDF: {desc}", (r.returncode, r.stdout))

    print("== 1a. Consistent totals")
    for desc, kw in [
        ("standard invoice", dict(grand="120.00", due="120.00")),
        ("deposit 20.00", dict(grand="120.00", prepaid="20.00", due="100.00")),
        ("fully prepaid", dict(grand="120.00", prepaid="120.00", due="0.00")),
        ("rounding +0.02", dict(grand="120.00", rounding="0.02", due="120.02")),
        ("rounding -0.01", dict(grand="120.00", rounding="-0.01", due="119.99")),
        ("deposit and rounding -0.01", dict(grand="120.00", prepaid="20.00", rounding="-0.01", due="99.99")),
    ]:
        accepts(desc, cii(amounts=sums(**kw)))
        accepts(desc + " (custom template)", cii(amounts=sums(**kw)), args=custom)
    dep = dict(grand="120.00", prepaid="20.00", due="100.00")
    accepts("deposit without prefix", cii(amounts=sums("", **dep), p="", r=""))
    accepts("deposit with another prefix", cii(amounts=sums("a:", **dep), p="a:", r="b:"))
    accepts("currencyID attributes and whitespace", cii(amounts=sums(attr=' currencyID="EUR"', **{k: f"\n {v} " for k, v in dep.items()})))
    accepts("'>' inside an attribute value", cii(amounts=sums(attr=' note="a>b"', **dep)))
    accepts("commented-out amounts", cii(amounts="<!-- " + sums(prepaid="7.00", due="1.00") + " -->" + sums(**dep)))
    accepts("comment inside an amount", cii(amounts=sums(**{**dep, "prepaid": "<!-- paid -->20.00"})))
    accepts("amounts inside CDATA and a processing instruction are text",
            cii(amounts="<ram:Note><![CDATA[" + sums(prepaid="7.00") + "]]></ram:Note><?x " + sums(due="1.00") + "?>" + sums(**dep)))
    accepts("longer and shorter element names are not confused", cii(amounts="<ram:XTotalPrepaidAmount>7</ram:XTotalPrepaidAmount>"
            "<ram:TotalPrepaidAmountX>7</ram:TotalPrepaidAmountX><ram:PrepaidAmount>7</ram:PrepaidAmount>" + sums(**dep)))

    print("== 1b. Inconsistent totals")
    for desc, kw, needles in [
        ("GrandTotal 1 cent off", dict(grand="120.01", due="120.01"), ["GrandTotalAmount (120.01)", "Total TTC (120.00)"]),
        ("GrandTotal wrong, deposit consistent", dict(grand="130.00", prepaid="20.00", due="110.00"), ["GrandTotalAmount (130.00)", "120.00"]),
        ("due ignores the deposit", dict(grand="120.00", prepaid="20.00", due="120.00"), ["DuePayableAmount (120.00)", "= 100.00"]),
        ("deposit not declared", dict(grand="120.00", due="100.00"), ["DuePayableAmount (100.00)", "= 120.00"]),
        ("due 1 cent off", dict(grand="120.00", prepaid="20.00", due="100.01"), ["DuePayableAmount (100.01)", "= 100.00"]),
        ("rounding with the wrong sign", dict(grand="120.00", rounding="0.02", due="119.98"), ["DuePayableAmount (119.98)", "= 120.02"]),
        ("due only, deposit ignored", dict(prepaid="20.00", due="120.00"), ["DuePayableAmount (120.00)", "Total TTC", "= 100.00"]),
        ("invalid prepaid", dict(grand="120.00", prepaid="twenty", due="100.00"), ["TotalPrepaidAmount (twenty)"]),
        ("invalid prepaid without due", dict(grand="120.00", prepaid="twenty"), ["TotalPrepaidAmount (twenty)"]),
        ("invalid rounding", dict(grand="120.00", rounding="0.001", due="120.00"), ["RoundingAmount (0.001)"]),
        ("empty prepaid", dict(grand="120.00", prepaid="", due="120.00"), ["TotalPrepaidAmount (empty element)"]),
        ("invalid due", dict(grand="120.00", due="soon"), ["DuePayableAmount (soon)"]),
    ]:
        rejects(desc, cii(amounts=sums(**kw)), *needles)
        rejects(desc + " (custom template)", cii(amounts=sums(**kw)), *needles, args=custom)
    # GrandTotalAmount and DuePayableAmount are mandatory in every profile.
    for desc, kw, needle in [
        ("due only", dict(due="120.00"), "missing GrandTotalAmount"),
        ("due only with deposit", dict(prepaid="20.00", due="100.00"), "missing GrandTotalAmount"),
        ("due only with deposit and rounding", dict(prepaid="20.00", rounding="0.05", due="100.05"), "missing GrandTotalAmount"),
        ("deposit without due", dict(grand="120.00", prepaid="20.00"), "missing DuePayableAmount"),
    ]:
        rejects(desc, cii(amounts=sums(**kw)), needle)
        rejects(desc + " (custom template)", cii(amounts=sums(**kw)), needle, args=custom)
    rejects("repeated identical amounts", cii(amounts=sums(**dep) + sums(prepaid="20", due="100.0")),
            "TotalPrepaidAmount (repeated element", "DuePayableAmount (repeated element")
    for key, other in [("grand", "110.00"), ("prepaid", "30.00"), ("due", "90.00")]:
        for desc, first, last in [("last", dep, {key: other}), ("first", {key: other}, dep)]:
            rejects(f"conflicting {ELEMS[key]}, odd one {desc}", cii(amounts=sums(**first) + sums(**last)), ELEMS[key], "conflicting values")
    rejects("conflicting RoundingAmount", cii(amounts=sums(grand="120.00", rounding="0.00", due="120.00") + sums(rounding="0.01")),
            "RoundingAmount", "conflicting values")
    rejects("totals present only in CDATA", cii(amounts="<ram:Note><![CDATA[" + sums(**dep) + "]]></ram:Note>"), "GrandTotalAmount")
    rejects("totals present only in an attribute", cii(amounts="<ram:Note x='" + sums(**dep).replace("<", "&lt;") + "'/>"), "GrandTotalAmount")

    print("== 2a. Profile detection")

    def profile(desc, xml_text, level, rel):
        r, _, _ = render(xml_text, [src])
        raw = b""
        if os.path.exists(pdf):
            with open(pdf, "rb") as f:
                raw = f.read()
        got = (re.findall(rb"<fx:ConformanceLevel>(.*?)</fx:ConformanceLevel>", raw), re.findall(rb"/AFRelationship (/\w+)", raw))
        check(r.returncode == 0 and got == ([level.encode()], [rel.encode()]), f"{desc} -> {level}, {rel}", (r.returncode, got, r.stdout))

    for urn, level, rel in PROFILES:
        for p, r in [("ram:", "rsm:"), ("", ""), ("a:", "b:")]:
            profile(f"{level} URN, prefix {p!r}", cii(guide(urn, p), p=p, r=r), level, rel)
    basic = PROFILES[2][0]
    en = ("EN 16931", "/Alternative")
    for decoy in [":basic", PROFILES[0][0], guide(PROFILES[0][0])]:
        for desc, x in [("comment", f"<!-- {decoy} -->"), ("CDATA", f"<ram:Note><![CDATA[{decoy}]]></ram:Note>"), ("processing instruction", f"<?x {decoy} ?>")]:
            profile(f"EN 16931 with {decoy[:40]!r} in a {desc}", cii(x + guide(EN) + x, extra=x), *en)
    profile("EN 16931 with a profile name in an attribute", cii(guide(EN).replace("<ram:ID>", f'<ram:ID schemeID="x>{basic}">')), *en)
    profile("whitespace around the URN", cii(guide(f"\n   {EN}\t")), *en)
    profile("comment inside the ID", cii(guide(f"<!-- :basic -->{EN}")), *en)
    profile("URN in CDATA", cii(guide(f"<![CDATA[{basic}]]>")), "BASIC", "/Alternative")
    profile("identical guideline IDs", cii(guide(EN) * 2), *en)
    profile("other IDs are not the guideline", cii(
        "<ram:BusinessProcessSpecifiedDocumentContextParameter><ram:ID>urn:factur-x.eu:1p0:minimum</ram:ID>"
        "</ram:BusinessProcessSpecifiedDocumentContextParameter>" + guide(EN), doc_id="urn:factur-x.eu:1p0:minimum"), *en)
    profile("guideline outside ExchangedDocumentContext is ignored", cii(extra=f"<ram:X>{guide(basic)}</ram:X>"), *en)

    print("== 2b. Missing, unknown and ambiguous profiles fail closed")
    no_id = guide("").replace("<ram:ID></ram:ID>", "")
    for desc, xml_text, needle in [
        ("unknown URN", cii(guide("urn:example:unknown-profile")), "unknown Factur-X guideline ID"),
        ("official URN in another case", cii(guide(EN.upper())), "unknown Factur-X guideline ID"),
        ("official URN with a suffix", cii(guide(EN + "#x")), "unknown Factur-X guideline ID"),
        ("bare Factur-X BASIC URN", cii(guide("urn:factur-x.eu:1p0:basic")), "unknown Factur-X guideline ID"),
        ("XRechnung URN", cii(guide(EN + "#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0")), "unknown Factur-X guideline ID"),
        ("empty ID", cii(guide("")), "unknown Factur-X guideline ID"),
        ("no guideline parameter", cii("<ram:Note>x</ram:Note>"), "no Factur-X guideline ID"),
        ("guideline parameter without ID", cii(no_id), "no Factur-X guideline ID"),
        ("guideline only in a comment", cii(f"<!-- {guide(EN)} -->"), "no Factur-X guideline ID"),
        ("guideline only outside ExchangedDocumentContext", cii("<ram:Note>x</ram:Note>", extra=guide(EN)), "no Factur-X guideline ID"),
        ("ID holding an element", cii(guide(f"<ram:X>{EN}</ram:X>")), "malformed Factur-X guideline ID"),
        ("conflicting IDs, EN 16931 first", cii(guide(EN) + guide(PROFILES[0][0])), "conflicting Factur-X guideline IDs"),
        ("conflicting IDs, MINIMUM first", cii(guide(PROFILES[0][0]) + guide(EN)), "conflicting Factur-X guideline IDs"),
        ("conflicting IDs in one parameter", cii(guide(f"{EN}</ram:ID><ram:ID>{basic}")), "conflicting Factur-X guideline IDs"),
    ]:
        rejects(desc, xml_text, needle, args=[src])
    kept = write(os.path.join(tmp, "kept.pdf"), b"SENTINEL")
    r = run(["render", src, "--attach-xml", write(os.path.join(tmp, "in.xml"), cii(guide("urn:x"))), "--facturx", kept])
    with open(kept, "rb") as f:
        check(r.returncode != 0 and f.read() == b"SENTINEL", "an unknown profile leaves an existing PDF untouched", r.stdout)
    r = run(["render", src, "--attach-xml", os.path.join(tmp, "in.xml"), pdf])
    check(r.returncode == 0, "without --facturx the guideline is not checked", r.stdout)

    print("== 3a. Amounts are read only from the header monetary summation")
    std = dict(grand="120.00", due="120.00")
    settle, summ = "<ram:ApplicableHeaderTradeSettlement>", "SpecifiedTradeSettlementHeaderMonetarySummation"
    trade = "<rsm:SupplyChainTradeTransaction>"
    ok, okdep = cii(amounts=sums(**std)), cii(amounts=sums(**dep))
    line = ("<ram:IncludedSupplyChainTradeLineItem><ram:SpecifiedLineTradeSettlement><ram:SpecifiedTradeSettlementLineMonetarySummation>"
            + sums(grand="60.00", prepaid="5.00", rounding="0.50", due="1.00") +
            "</ram:SpecifiedTradeSettlementLineMonetarySummation></ram:SpecifiedLineTradeSettlement></ram:IncludedSupplyChainTradeLineItem>")
    extended = cii(guide(PROFILES[4][0]), amounts=sums(**dep))
    for desc, x in [
        ("EXTENDED with line-level totals", once(extended, trade, trade + line * 2)),
        ("EXTENDED with a trade tax grand total", once(extended, settle, settle + "<ram:ApplicableTradeTax>" + sums(grand="24.00") + "</ram:ApplicableTradeTax>")),
        ("prepaid and rounding outside the summation are ignored", once(ok, settle, settle + sums(prepaid="20.00", rounding="0.05"))),
        ("amounts nested deeper in the summation are ignored", cii(amounts="<ram:X>" + sums(grand="1.00", prepaid="20.00") + "</ram:X>" + sums(**std))),
        ("header summation element outside the settlement is ignored", once(ok, trade, trade + f"<ram:{summ}>{sums(grand='1.00')}</ram:{summ}>")),
        ("a second header summation in a comment", once(okdep, settle, settle + f"<!-- <ram:{summ}>{sums(grand='1.00')}</ram:{summ}> -->")),
    ]:
        accepts(desc, x)
        accepts(desc + " (custom template)", x, args=custom)
    outside = once(cii(amounts=sums(grand="120.00", due="100.00")), settle, settle + sums(prepaid="20.00"))
    rejects("prepaid outside the summation does not justify the due amount", outside, "DuePayableAmount (100.00)", "= 120.00")
    rejects("the same (custom template)", outside, "DuePayableAmount (100.00)", "= 120.00", args=custom)
    rejects("wrong header grand total next to a correct line total", once(cii(amounts=sums(grand="130.00")), trade, trade + line.replace("60.00", "120.00")),
            "GrandTotalAmount (130.00)")
    rejects("grand total only outside the summation", once(cii(amounts="<ram:X/>"), settle, settle + sums(**std)), "missing GrandTotalAmount")
    rejects("no header summation", once(ok, f"<ram:{summ}>{sums(**std)}</ram:{summ}>", sums(**std)), "missing " + summ)
    second = f"<ram:{summ}>{sums(**std)}</ram:{summ}>"
    for desc, x in [
        ("two header summations", once(ok, settle, settle + second)),
        ("an empty second header summation", once(ok, settle, settle + f"<ram:{summ}/>")),
        ("two header settlements", once(ok, settle, settle + second + "</ram:ApplicableHeaderTradeSettlement>" + settle)),
    ]:
        rejects(desc, x, "more than one " + summ)
        rejects(desc + " (no invoice data)", x, "more than one " + summ, args=[src])

    print("== 3b. Invoice number and currency scope")
    exd, exd_end = "<rsm:ExchangedDocument>", "</rsm:ExchangedDocument>"
    bad_id, fake = once(ok, "<ram:ID>F-1</ram:ID>", "<ram:ID>BAD</ram:ID>"), f"{exd}<ram:ID>F-1</ram:ID>{exd_end}"
    number = "invoice number <ExchangedDocument/ID> (BAD)"
    for desc, x in [
        ("PI holding an end tag", once(bad_id, exd, exd + f"<?decoy {exd_end} ?>")),
        ("CDATA holding an end tag", once(bad_id, exd, exd + f"<ram:Name><![CDATA[{exd_end}]]></ram:Name>")),
        ("comment holding an end tag", once(bad_id, exd, exd + f"<!-- {exd_end} -->")),
        ("fake ExchangedDocument in earlier CDATA", once(bad_id, exd, f"<ram:X><![CDATA[{fake}]]></ram:X>{exd}")),
        ("fake ExchangedDocument in an earlier PI", once(bad_id, exd, f"<?x {fake} ?>{exd}")),
        ("fake ExchangedDocument nested in another element", once(bad_id, exd, f"<ram:X>{fake}</ram:X>{exd}")),
        ("a second, different ID", once(ok, "<ram:ID>F-1</ram:ID>", "<ram:ID>F-1</ram:ID><ram:ID>BAD</ram:ID>")),
    ]:
        rejects("invoice number decoy: " + desc, x, number)
    for desc, x in [
        ("PI", once(ok, exd, exd + f"<?decoy {exd_end} ?>")),
        ("CDATA", once(ok, exd, f"<ram:X><![CDATA[{fake.replace('F-1', 'BAD')}]]></ram:X>{exd}")),
        ("nested element", once(ok, exd, f"<ram:X>{fake.replace('F-1', 'BAD')}</ram:X>{exd}")),
    ]:
        accepts(f"right invoice number, wrong one in a {desc}", x)
    cur = "<ram:InvoiceCurrencyCode>{}</ram:InvoiceCurrencyCode>".format
    accepts("header currency, another one outside the header settlement", once(ok, trade, trade + f"<ram:X>{cur('USD')}</ram:X>"))
    rejects("wrong header currency, right one outside the header settlement",
            once(once(ok, cur("EUR"), cur("USD")), trade, trade + f"<ram:X>{cur('EUR')}</ram:X>"), "currency", "(USD)")

    print("== 4a. Malformed XML fails closed")
    gid, root_end = f"<ram:ID>{EN}</ram:ID>", "</rsm:CrossIndustryInvoice>"
    prepaid, due = "</ram:TotalPrepaidAmount>", "<ram:DuePayableAmount>"
    for desc, x, needle in [
        ("guideline ID closed by another name", once(okdep, gid, f"<ram:ID>{EN}</ram:Wrong>"), "end tag does not match"),
        ("guideline ID closed by another prefix", once(okdep, gid, f"<ram:ID>{EN}</rsm:ID>"), "end tag does not match"),
        ("guideline ID without end tag", once(okdep, gid, f"<ram:ID>{EN}"), "end tag does not match"),
        ("prepaid closed by another name", once(okdep, prepaid, "</ram:TotalPrepaidd>"), "end tag does not match"),
        ("prepaid closed by a longer name", once(okdep, prepaid, "</ram:TotalPrepaidAmount\u00e9>"), "end tag does not match"),
        ("end tag without '>'", once(okdep, prepaid, "</ram:TotalPrepaidAmount"), "malformed end tag"),
        ("end tag with an attribute", once(okdep, prepaid, "</ram:TotalPrepaidAmount x='1'>"), "malformed end tag"),
        ("unterminated attribute up to the end", once(ok, due, '<ram:DuePayableAmount x="'), "unterminated attribute value"),
        ("unterminated attribute closed by a later quote", once(okdep, due + "100.00</ram:DuePayableAmount>",
            '<ram:DuePayableAmount x="><ram:Note y="">'), "unterminated attribute value"),
        ("'<' in an attribute value", cii(amounts=sums(**dep) + "<ram:Note x='<ram:X>'/>"), "'<' inside one"),
        ("unquoted attribute", once(okdep, due, "<ram:DuePayableAmount x=1>"), "not quoted"),
        ("attribute without value", once(okdep, due, "<ram:DuePayableAmount x>"), "without a value"),
        ("attributes not separated", once(okdep, due, "<ram:DuePayableAmount x='1'y='2'>"), "malformed start tag"),
        ("unterminated comment before the root end tag", once(okdep, root_end, "<!-- x" + root_end), "unterminated comment"),
        ("unterminated comment after the root", okdep + "<!-- x", "unterminated comment"),
        ("'<!-->' is not a complete comment", once(okdep, root_end, "<!-->" + root_end), "unterminated comment"),
        ("nested comment in the guideline ID", once(okdep, gid, f"<ram:ID><!--<!--x-->{EN}</ram:ID>"), "malformed comment"),
        ("nested comment in an amount", once(okdep, prepaid, "<!--<!--x-->" + prepaid), "malformed comment"),
        ("'--' in a comment before the root", once(okdep, "\n<rsm:Cross", "\n<!-- a -- b --><rsm:Cross"), "malformed comment"),
        ("unterminated CDATA", once(okdep, root_end, "<![CDATA[ x" + root_end), "unterminated CDATA"),
        ("unterminated processing instruction", once(okdep, root_end, "<?x " + root_end), "unterminated processing instruction"),
        ("processing instruction without a name", once(okdep, root_end, "<? x ?>" + root_end), "without a name"),
        ("attribute name starting with '-'", once(okdep, due, "<ram:DuePayableAmount -x='1'>"), "malformed start tag"),
        ("']]>' in text", once(okdep, prepaid, "]]>" + prepaid), "outside a CDATA section"),
        ("'<' in text", once(okdep, root_end, "1 < 2" + root_end), "does not start a valid tag"),
        ("root closed by another prefix", once(okdep, root_end, "</ram:CrossIndustryInvoice>"), "end tag does not match"),
        ("root without end tag", once(okdep, root_end, ""), "has no end tag"),
        ("two root elements", okdep + "<x/>", "content after the root"),
        ("text after the root", okdep + "x", "content after the root"),
        ("CDATA after the root", okdep + "<![CDATA[x]]>", "content after the root"),
    ]:
        rejects(desc, x, "XML", needle)
        rejects(desc + " (no invoice data)", x, "XML", needle, args=[src])

    print("== 4b. Well-formed constructs are accepted")
    for desc, x in [
        ("comment with '<', '>' and single '-'", once(okdep, prepaid, "<!-- <a> - </b x=\" -> -->" + prepaid)),
        ("empty comment", once(okdep, prepaid, "<!---->" + prepaid)),
        ("CDATA with markup", once(okdep, root_end, "<ram:X><![CDATA[<!-- </a> <? -- ]] > ]]></ram:X>" + root_end)),
        ("CDATA amount", cii(amounts=sums(**{**dep, "prepaid": "<![CDATA[20.00]]>"}))),
        ("processing instruction with markup", once(okdep, root_end, "<?x <!-- </a> \" ?>" + root_end)),
        ("'/>' in an attribute value", cii(amounts=sums(attr=" note='a/>b \"'", **dep))),
        ("'>' in a root attribute before the namespace", once(okdep, "<rsm:CrossIndustryInvoice ", "<rsm:CrossIndustryInvoice note='a>b' ")),
        ("whitespace in tags", once(once(okdep, prepaid, "</ram:TotalPrepaidAmount \n>"), due, "<ram:DuePayableAmount\n x = '1'\t>")),
        ("whitespace in the root end tag", once(okdep, root_end, "</rsm:CrossIndustryInvoice >")),
        ("comment and processing instruction around the root", once(okdep, "\n<rsm:Cross", "\n<!-- a --><?x y?>\n<rsm:Cross") + "<!-- b --><?x y?>\n"),
        ("self-closing elements", once(okdep, settle, settle + "<ram:X/><ram:Y a='1' />")),
        ("UTF-8 byte order mark", "\ufeff" + okdep),
    ]:
        accepts(desc, x)

    print("== 4c. Non-ASCII element names")
    uni = "\u00e9:"
    uni_decl = f' xmlns:\u00e9="{NS}ReusableAggregateBusinessInformationEntity:100"'
    accepts("consistent invoice with a non-ASCII prefix", cii(amounts=sums(uni, **dep), p=uni))
    accepts("a longer non-ASCII name is another element", cii(amounts="<ram:DuePayableAmount\u00e9>999.00</ram:DuePayableAmount\u00e9>" + sums(**dep)))
    rejects("conflicting due amount with a non-ASCII prefix", cii(amounts=sums(**std) + sums(uni, due="999.00"), decl=uni_decl), "DuePayableAmount", "conflicting values")
    rejects("wrong due amount with a non-ASCII prefix", cii(amounts=sums(grand="120.00") + sums(uni, due="999.00"), decl=uni_decl), "DuePayableAmount (999.00)")
    rejects("conflicting guideline with a non-ASCII prefix", cii(guide(EN) + guide(PROFILES[0][0], uni), decl=uni_decl), "conflicting Factur-X guideline IDs", args=[src])
    rejects("<ram:ID\u00e9> is not the guideline ID", cii(once(guide(EN), gid, f"<ram:ID\u00e9>{EN}</ram:ID\u00e9>")), "no Factur-X guideline ID", args=[src])

    print("== 4d. Overflow in the due amount")
    big = write(os.path.join(tmp, "big.json"), json.dumps({**INVOICE, "vat_rate": 0, "items": [
        {"description": "Conseil", "qty": 10000, "unit_price": "9200000000000.00"}]}))
    for name, args in [("preset", ["--preset", "invoice", "--data", big]), ("custom template", [src, "--data", big])]:
        for rounding in ("500000000000000.00", "233720368547758.08"):
            x = cii(amounts=sums(rounding=rounding, due="0"))
            rejects(f"rounding {rounding} overflows ({name})", x, "DuePayableAmount (0.00)", "overflows", rounding, args=args)
            check("= -" not in render(x, args)[2], f"no wrapped amount in the diagnostic ({rounding}, {name})")

    print("== 5. MCP")
    cases = [
        ("deposit", cii(amounts=sums(**dep)), None),
        ("unknown profile", cii(guide("urn:example:unknown-profile"), amounts=sums(**dep)), "unknown Factur-X guideline ID"),
        ("missing profile", cii("<ram:Note>x</ram:Note>", amounts=sums(**dep)), "no Factur-X guideline ID"),
        ("due ignores the deposit", cii(amounts=sums(**{**dep, "due": "120.00"})), "DuePayableAmount (120.00)"),
        ("EXTENDED with line-level totals", once(extended, trade, trade + line), None),
        ("two header summations", once(ok, settle, settle + second), "more than one " + summ),
        ("mismatched end tag", once(okdep, prepaid, "</ram:TotalPrepaidd>"), "end tag does not match"),
    ]
    tools = [("render_preset", {"preset": "invoice"}), ("render_document", {"source": DOC})]
    reqs, want = [], []
    for i, (desc, xml_text, needle) in enumerate(cases):
        write(os.path.join(tmp, f"m{i}.xml"), xml_text)
        for name, args in tools:
            out = f"m{i}_{name}.pdf"
            reqs.append({"jsonrpc": "2.0", "id": len(reqs), "method": "tools/call", "params": {"name": name, "arguments": {
                **args, "data": INVOICE, "output_path": out, "attach_xml": f"m{i}.xml", "facturx": True}}})
            want.append((f"{name}: {desc}", os.path.join(tmp, out), needle))
    r = run(["mcp", "--root", tmp, "--embed-font", "sans"], "".join(json.dumps(q) + "\n" for q in reqs).encode())
    replies = {o["id"]: o["result"] for o in map(json.loads, r.stdout.splitlines())}
    for i, (desc, out, needle) in enumerate(want):
        res = replies.get(i, {})
        text = json.dumps(res)
        if needle is None:
            check(res.get("isError") is False and os.path.exists(out), f"accepted: {desc}", text)
        else:
            check(res.get("isError") is True and needle in text and not os.path.exists(out), f"rejected, no PDF: {desc}", text)


if __name__ == "__main__":
    work = tempfile.mkdtemp(prefix="ratpress_fx_")
    try:
        main(work)
        settlement_tests(work)
        probe_tests(work)
        xml_rule_tests(work)
        review2_tests(work)
        review3_tests(work)
        review4_tests(work)
        review5_tests(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\nFactur-X fixes suite summary: passed={passed} failed={failed}")
    sys.exit(0 if failed == 0 else 1)
