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


def both(tmp, jobs):
    """Render every job through the CLI and through one MCP server.

    A job is (xml bytes, JSON data or None, preset name or None for a custom document, extra
    CLI arguments, extra MCP arguments). Yields (job index, "CLI" or "MCP", ok, message, pdf);
    each target already exists with the content SENTINEL when the job starts.
    """
    work = tempfile.mkdtemp(dir=tmp)
    src = write(os.path.join(work, "doc.ratpress"), DOC)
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
        a = {**({"preset": preset} if preset else {"source": DOC}), **({} if data is None else {"data": data}), **mcp_extra,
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
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\nFactur-X fixes suite summary: passed={passed} failed={failed}")
    sys.exit(0 if failed == 0 else 1)
