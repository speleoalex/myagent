#!/usr/bin/env python3
"""Print on a Samsung C43x (or a similar AirPrint printer) over IPP with Apple Raster (URF).

MyAgent tool: JSON arguments on stdin, the answer on stdout. The printer is checked
before anything is sent: if it needs paper or does not accept jobs, nothing is printed.
Documents travel as image/urf, built and verified by urf_encoder.
"""
import json, os, re, struct, subprocess, sys, tempfile, time, urllib.request, shutil

import urf_encoder

# ---------------- discovery ----------------
def _unesc(t):
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m.group(1))), t)

def discover(timeout=6):
    found = []
    exe = shutil.which("avahi-browse")
    if not exe:
        return found
    try:
        out = subprocess.run([exe, "-rtp", "_ipp._tcp"], capture_output=True, text=True,
                             timeout=timeout).stdout
    except Exception:
        return found
    for line in out.splitlines():
        if not line.startswith("="):
            continue
        f = line.split(";")
        if len(f) < 10:
            continue
        name, host, addr, port, txt = _unesc(f[3]), f[6], f[7], f[8], _unesc(f[9])
        kv = dict(x.split("=", 1) for x in txt.split('" "') if "=" in x)
        kv = {k.strip('"'): v.strip('"') for k, v in kv.items()}
        found.append({
            "name": name, "host": host, "ip": addr, "port": int(port or 631),
            "rp": kv.get("rp", "ipp/print"), "make": kv.get("usb_MFG") or kv.get("MFG", ""),
            "model": kv.get("usb_MDL") or kv.get("MDL") or kv.get("ty", ""),
            "uuid": kv.get("UUID", ""),
        })
    return found

def pick_printer(ip=None, timeout=6):
    ip = ip or os.environ.get("TOOL_PRINTER_IP", "").strip()
    if ip:
        return {"ip": ip, "port": 631, "rp": "ipp/print", "name": ip, "model": "?", "make": ""}
    plist = discover(timeout)
    if not plist:
        raise RuntimeError("nessuna stampante AirPrint/IPP trovata in rete (mDNS)")
    for p in plist:
        blob = (p["make"] + " " + p["model"] + " " + p["name"]).lower()
        if "samsung" in blob:
            return p
    return plist[0]

# ---------------- IPP ----------------
def _attr(tag, name, value):
    n = name.encode()
    if isinstance(value, str):
        b = value.encode()
        return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(b)) + b
    if tag in (0x21, 0x23):
        return struct.pack(">BH", tag, len(n)) + n + struct.pack(">i", value)
    if tag == 0x22:
        return struct.pack(">BH", tag, len(n)) + n + struct.pack(">B", 1 if value else 0)
    raise ValueError("tipo non gestito")

def ipp_request(printer, operation, op_attrs, job_attrs=None, document=None, timeout=60):
    body = struct.pack(">BBHI", 2, 0, operation, 1)
    body += b"\x01" + b"".join(op_attrs)
    if job_attrs:
        body += b"\x02" + b"".join(job_attrs)
    body += b"\x03"
    if document:
        body += document
    url = "http://%s:%d/%s" % (printer["ip"], printer["port"], printer["rp"].lstrip("/"))
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": "application/ipp"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def parse_ipp(data):
    status = struct.unpack(">H", data[2:4])[0]
    i, cur, res = 8, None, {}
    while i < len(data):
        tag = data[i]; i += 1
        if tag == 0x03:
            break
        if tag < 0x10:
            continue
        nlen = struct.unpack(">H", data[i:i + 2])[0]; i += 2
        name = data[i:i + nlen].decode(errors="replace"); i += nlen
        vlen = struct.unpack(">H", data[i:i + 2])[0]; i += 2
        val = data[i:i + vlen]; i += vlen
        if nlen:
            cur = name; res.setdefault(cur, [])
        if cur:
            if tag in (0x21, 0x23):
                res[cur].append(struct.unpack(">i", val.rjust(4, b"\0"))[0])
            elif tag == 0x22:
                res[cur].append(bool(val and val[0]))
            else:
                res[cur].append(val.decode(errors="replace"))
    return status, res

IPP_ERR = {0x0400: "bad-request", 0x0401: "accesso negato", 0x0403: "proibito",
           0x0404: "job non trovato", 0x0405: "documento non valido",
           0x0406: "formato non supportato", 0x0408: "job-id non esistente",
           0x040A: "attributi non validi", 0x0500: "errore interno stampante",
           0x0501: "operazione non supportata", 0x0502: "stampante occupata",
           0x0504: "stampante in errore", 0x0507: "stampante offline"}
JOB_STATE = {3: "pending (in coda)", 4: "processing (in stampa)", 5: "stopped (fermo)",
             6: "canceled (annullato)", 7: "aborted (interrotto)",
             8: "completed (stampato)", 9: "completed (stampato)"}
STATE_NAME = {3: "pronto", 4: "in stampa", 5: "ferma / spenta"}

def printer_uri(printer):
    return "ipp://%s:%d/%s" % (printer["ip"], printer["port"], printer["rp"].lstrip("/"))

def base_attrs(printer, user=None):
    a = [_attr(0x47, "attributes-charset", "utf-8"),
         _attr(0x48, "attributes-natural-language", "it"),
         _attr(0x45, "printer-uri", printer_uri(printer))]
    if user:
        # A name (0x42): sent as a keyword (0x44) the printer answers 0x400.
        a.append(_attr(0x42, "requesting-user-name", user))
    return a

def list_jobs(printer, which):
    """(job-id, job-state) pairs; which = not-completed, completed or all.
    Get-Jobs, because this printer answers 0x400 to every Get-Job-Attributes.
    parse_ipp merges the job groups: the two lists stay aligned because every
    job carries both single-valued attributes."""
    st, res = parse_ipp(ipp_request(printer, 0x000A, base_attrs(printer, "myagent") + [
        _attr(0x44, "which-jobs", which),
        _attr(0x44, "requested-attributes", "job-id"), _attr(0x44, "", "job-state")], timeout=10))
    if st > 0x00ff:
        raise RuntimeError("Get-Jobs: %s" % IPP_ERR.get(st, hex(st)))
    return list(zip(res.get("job-id", []), res.get("job-state", [])))

def cancel_all(printer):
    """Cancel-Job on every job not completed: the one printing and the queue.
    The printer has no Cancel-Jobs or Purge-Jobs."""
    active = [job for job, _ in list_jobs(printer, "not-completed")]
    if not active:
        return "OK: nessun job in coda, niente da annullare."
    refused = []
    for job in active:
        st, _ = parse_ipp(ipp_request(printer, 0x0008, base_attrs(printer, "myagent")
                                      + [_attr(0x21, "job-id", job)], timeout=10))
        if st > 0x00ff:
            refused.append("%s (%s)" % (job, IPP_ERR.get(st, hex(st))))
    # a job being printed stops at the end of its sheet, not at once
    left, deadline = active, time.time() + 15
    while left and time.time() < deadline:
        time.sleep(1.0)
        left = [job for job, _ in list_jobs(printer, "not-completed")]
    if left:
        raise RuntimeError("in coda restano i job %s%s" % (
            ", ".join(map(str, left)), "; rifiutati: " + ", ".join(refused) if refused else ""))
    return "OK: annullati %d job (%s), coda vuota." % (len(active), ", ".join(map(str, active)))

def read_printer(printer):
    st, res = parse_ipp(ipp_request(printer, 0x000B, base_attrs(printer), timeout=20))
    if st > 0x00ff and not res:
        raise RuntimeError("Get-Printer-Attributes: %s" % IPP_ERR.get(st, hex(st)))
    return res

def one(res, key, default=None):
    v = res.get(key)
    return v[0] if v else default

def preflight(res):
    """Problems that would lose the job or print error sheets."""
    problems, notes = [], []
    state = one(res, "printer-state", 0)
    if state not in (3, 4):
        problems.append("stampante in stato '%s' (%s)" % (STATE_NAME.get(state, state), state))
    reasons = [r for r in (res.get("printer-state-reasons") or []) if r and r != "none"]
    if reasons:
        blocking = [r for r in reasons if r in (
            "media-needed", "media-empty", "media-jam", "door-open", "cover-open",
            "offline-report", "shutdown", "input-tray-missing", "marker-supply-empty")]
        if blocking:
            problems.append("stampante non pronta: %s (manca carta o sportello aperto)"
                            % ", ".join(blocking))
        else:
            problems.append("stampante segnala: %s" % ", ".join(reasons))
    if one(res, "printer-is-accepting-jobs", True) is False:
        problems.append("la stampante non accetta job in questo momento")
    msg = (one(res, "printer-state-message") or "").strip()
    if msg and "not able to print" in msg.lower():
        problems.append("messaggio stampante: %s" % msg)
    paper = one(res, "media-ready") or one(res, "media-default")
    if paper:
        notes.append("carta pronta: %s" % paper)
    return problems, notes

# ---------------- conversion ----------------
def text_to_ps(text, font_size=11, margin=45):
    esc = lambda s: s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")
    cpl = max(20, int((595 - 2 * margin) / (font_size * 0.60)))
    lines = []
    for raw in text.replace("\t", "    ").splitlines():
        raw = raw.rstrip("\r")
        if not raw.strip():
            lines.append("")
            continue
        while len(raw) > cpl:
            cut = raw.rfind(" ", 0, cpl)
            cut = cut if cut > 20 else cpl
            lines.append(raw[:cut]); raw = raw[cut:].lstrip()
        lines.append(raw)
    ps = ["%!PS-Adobe-3.0", "%%BoundingBox: 0 0 595 842",
          "/Courier findfont %d scalefont setfont" % font_size,
          "%d %d moveto" % (margin, 842 - margin - font_size)]
    lead = font_size * 1.45
    y = 842 - margin - font_size
    for ln in lines:
        if y < margin:
            ps.append("showpage"); ps.append("%d %d moveto" % (margin, 842 - margin - font_size))
            y = 842 - margin - font_size
        ps.append("(%s) show" % esc(ln))
        ps.append("0 -%0.1f rmoveto" % lead)
        y -= lead
    ps.append("showpage")
    return "\n".join(ps) + "\n"

TEST_PS = """%!PS-Adobe-3.0
%%BoundingBox: 0 0 595 842
/Helvetica-Bold findfont 28 scalefont setfont
72 720 moveto (MyAgent) show
/Helvetica findfont 16 scalefont setfont
72 680 moveto (Pagina di prova stampante) show
/Times-Roman findfont 12 scalefont setfont
72 640 moveto (Se leggi questo foglio, la stampa IPP + Apple Raster funziona.) show
72 620 moveto (Sorgente: MyAgent - tool print_samsung) show
0 0 0 setrgbcolor 72 600 moveto 451 0 rlineto stroke
showpage
"""

def renderable(src_path, kind, workdir):
    """The file Ghostscript renders for a document: text and the test page become PostScript."""
    if kind == "urf":
        raise RuntimeError("un file .urf e' gia' pronto per la stampante: niente anteprima")
    if kind == "text":
        with open(src_path, "r", encoding="utf-8", errors="replace") as f:
            ps = text_to_ps(f.read())
    elif kind == "test":
        ps = TEST_PS
    else:
        return src_path
    out = os.path.join(workdir, "doc.ps")
    with open(out, "w", encoding="utf-8") as f:
        f.write(ps)
    return out


def to_urf(src_path, out_path, kind, monochrome=False, first=None, last=None):
    """Convert a document to URF. urf_encoder checks the stream before it can be sent:
    error sheets ("URF ERROR - Decoding Fail") come from a bad stream, not from the source file."""
    with tempfile.TemporaryDirectory() as work:
        npages, _ = urf_encoder.build_urf(renderable(src_path, kind, work), out_path,
                                          monochrome=monochrome, first=first, last=last)
    return npages

TEXT_EXT = (".txt", ".md", ".csv", ".log", ".json", ".py", ".sh", ".ini", ".yaml", ".yml",
            ".html", ".htm", ".xml", ".tex", ".rst")
PRINT_EXT = (".pdf", ".ps", ".eps", ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")

def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in TEXT_EXT:
        return "text"
    if ext in PRINT_EXT:
        return "print"
    if ext == ".urf":
        return "urf"
    raise RuntimeError("formato non supportato: %s (usa PDF, PS, immagini, testo o .urf)" % (ext or "?"))

def source_file(args, purpose):
    """The document named by 'file' (or its alias 'path'), resolved and checked."""
    src = args.get("file") or args.get("path")
    if not src:
        raise RuntimeError("serve 'file' (percorso del documento %s)" % purpose)
    src = os.path.expanduser(src)
    if not os.path.isabs(src):
        src = os.path.join(os.getcwd(), src)
    if not os.path.isfile(src):
        raise RuntimeError("file non trovato: %s" % src)
    return src

# ---------------- counters and supplies (SyncThru Web Service, JSON) ----------------
def sws_json(ip, path, timeout=8):
    url = "http://%s:631%s" % (ip, path)
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")

def sws_counters(ip):
    t = sws_json(ip, "/sws/app/information/counters/counters.json")
    d = dict((k, v.strip().strip('"')) for k, v in
             re.findall(r'(GXI_[A-Z0-9_]+)\s*:\s*("?[^,\n}]+"?)', t))
    out = {}
    for label, key in (("impressioni_stampate", "GXI_BILLING_PRINT_TOTAL_IMP_CNT"),
                       ("impressioni_totali", "GXI_BILLING_TOTAL_IMP_CNT"),
                       ("colore", "GXI_BILLING_TOTAL_COLOR_PRINT_CNT"),
                       ("bianco_nero", "GXI_BILLING_TOTAL_BW_PRINT_CNT"),
                       ("rapporti_bn", "GXI_BILLING_TOTAL_BW_REPORT_CNT"),
                       ("rapporti_colore", "GXI_BILLING_TOTAL_COLOR_REPORT_CNT")):
        v = d.get(key)
        out[label] = int(v) if v and v.lstrip("-").isdigit() else None
    return out

def sws_supplies(ip):
    s = sws_json(ip, "/sws/app/information/supplies/supplies.json")
    out = {}
    for name in ("toner_black", "toner_cyan", "toner_magenta", "toner_yellow",
                 "drum_black", "drum_color"):
        m = re.search(name + r":\s*\{(.*?)\}", s, re.S)
        if not m:
            continue
        b = m.group(1)
        rem = re.search(r"remaining:\s*(-?\d+)", b)
        cnt = re.search(r"cnt:\s*(-?\d+)", b)
        cid = re.search(r'id:\s*"([^"]*)"', b)
        out[name] = {"percentuale": int(rem.group(1)) if rem else None,
                     "pagine": int(cnt.group(1)) if cnt else None,
                     "codice": (cid.group(1) if cid else "") or None}
    return out

def main():
    raw = sys.stdin.read()
    try:
        args = json.loads(raw) if raw.strip() else {}
    except Exception as e:
        sys.stderr.write("argomenti non validi: %s\n" % e); sys.exit(2)

    action = (args.get("action") or "print").strip().lower()
    monochrome = bool(args.get("monochrome", False))

    if action == "list":
        found = discover()
        if not found:
            print("Nessuna stampante IPP/AirPrint trovata in rete.")
        else:
            lines = ["Stampanti trovate:"]
            for p in found:
                lines.append("  - %s | %s %s | %s:%d/%s" %
                             (p["name"], p["make"], p["model"], p["ip"], p["port"], p["rp"]))
            print("\n".join(lines))
        return

    # preview: PNGs of the first pages, nothing is sent and the printer is not needed
    if action == "preview":
        src = source_file(args, "di cui fare l'anteprima")
        maxp = max(1, min(int(args.get("max_pages") or 4), 4))
        dpi = max(40, min(int(args.get("dpi") or 100), 200))
        outdir = args.get("outdir") or os.environ.get("MYAGENT_WORKSPACE") or "~/Pictures"
        with tempfile.TemporaryDirectory() as work:
            pngs = urf_encoder.preview(renderable(src, kind_of(src), work), os.path.expanduser(outdir),
                                       max_pages=maxp, dpi=dpi, stem="anteprima-stampa")
        lines = ["Anteprima di %s: %d pagina/e (max %d), %d dpi. Nessun job inviato."
                 % (os.path.basename(src), len(pngs), maxp, dpi)]
        lines += ["  " + p for p in pngs]
        lines.append("Se l'anteprima va bene, richiama il tool senza action=preview per stampare.")
        print("\n".join(lines))
        return

    printer = pick_printer(args.get("printer_ip"))
    res = read_printer(printer)
    state = one(res, "printer-state", 0)
    reasons = [r for r in (res.get("printer-state-reasons") or []) if r and r != "none"]
    queued = one(res, "queued-job-count", 0)
    label = "%s (%s) su %s" % (printer.get("name", "?"), printer.get("model", "?"), printer["ip"])

    # before the preflight: a jammed printer is when stopping matters most
    if action == "cancel":
        print(cancel_all(printer))
        return

    if action == "status":
        out = ["Stampante %s: %s" % (label, STATE_NAME.get(state, "stato %s" % state)),
               "reasons: %s | job in coda: %s" % (", ".join(reasons) or "nessuno", queued)]
        paper = one(res, "media-ready") or one(res, "media-default")
        if paper:
            out.append("carta: %s" % paper)
        print("\n".join(out))
        return

    if action == "counters":
        ip = printer["ip"]
        try:
            c = sws_counters(ip)
            supply = sws_supplies(ip)
        except Exception as e:
            sys.stderr.write("contatori non leggibili via SyncThru: %s\n" % e)
            sys.exit(4)
        print("Contatori %s:" % ip)
        for k, v in c.items():
            print("  %-22s %s" % (k, v))
        print("Consumabili:")
        for k, v in supply.items():
            print("  %-14s %3s%%  pagine=%s  %s" %
                  (k, v["percentuale"], v["pagine"], v["codice"] or ""))
        return

    # preflight: never send a job to a printer that will ask for paper
    problems, notes = preflight(res)
    if problems and not args.get("force", False):
        sys.stderr.write("Stampa NON inviata, la stampante non e' pronta:\n  - "
                         + "\n  - ".join(problems)
                         + "\nRimetti la carta / chiudi lo sportello e riprova"
                           " (oppure passa force=true per inviare comunque).\n")
        sys.exit(3)

    tmpdir = tempfile.mkdtemp()
    try:
        if action == "test":
            local = os.path.join(tmpdir, "test.urf")
            pages = to_urf(None, local, "test", monochrome)
            job_name = "MyAgent - pagina di prova"
            ncopies = 1
        else:
            src = source_file(args, "da stampare")
            job_name = os.path.basename(src)
            kind = kind_of(src)
            if kind == "text" and os.path.getsize(src) > 5 * 1024 * 1024:
                raise RuntimeError("file di testo troppo grande (>5 MB)")
            if kind == "urf":
                local, pages = src, urf_encoder.check_urf(src)
            else:
                local = os.path.join(tmpdir, "doc.urf")
                fp = args.get("first_page")
                lp = args.get("last_page")
                pages = to_urf(src, local, kind, monochrome,
                               first=int(fp) if fp else None,
                               last=int(lp) if lp else None)
            ncopies = max(1, min(int(args.get("copies") or 1), 99))

        with open(local, "rb") as f:
            doc = f.read()

        # image/urf is the only raster the printer takes besides Samsung's own SPL
        job_attrs = [_attr(0x42, "job-name", job_name[:80]),
                     _attr(0x49, "document-format", "image/urf"),
                     _attr(0x44, "print-color-mode", "monochrome" if monochrome else "color")]
        st, attrs = parse_ipp(ipp_request(printer, 0x0002, base_attrs(printer), job_attrs,
                                          doc, timeout=150))
        if st == 0x040A or st == 0x0400:
            # the printer is picky about attributes: retry with the bare minimum
            retry = [_attr(0x42, "job-name", job_name[:80]),
                     _attr(0x49, "document-format", "image/urf")]
            st, attrs = parse_ipp(ipp_request(printer, 0x0002, base_attrs(printer), retry,
                                              doc, timeout=150))
        if st > 0x00ff:
            raise RuntimeError("Print-Job rifiutato: %s" % IPP_ERR.get(st, hex(st)))
        job_id = one(attrs, "job-id", 0)

        out = ["Inviato a %s." % label,
               "job-id %s | %s%s | copie %d | %s | %d KB" %
               (job_id, job_name, (" (%d pagine)" % pages) if pages else "",
                ncopies, "bianco e nero" if monochrome else "colore", max(1, len(doc) // 1024))]
        if notes:
            out.append("; ".join(notes))

        # the printer ignores or rejects 'copies': the document is sent again
        for i in range(1, ncopies):
            st2, a2 = parse_ipp(ipp_request(printer, 0x0002, base_attrs(printer), job_attrs,
                                            doc, timeout=150))
            if st2 > 0x00ff:
                out.append("copia %d/%d rifiutata (%s)" % (i + 1, ncopies,
                                                           IPP_ERR.get(st2, hex(st2))))
                break

        # short wait only: the job stays queued on the printer anyway
        wait_s = max(0, min(int(args.get("wait_seconds", 10)), 25))
        final, deadline = None, time.time() + wait_s
        while job_id and time.time() < deadline:
            time.sleep(1.0)
            try:
                js = dict(list_jobs(printer, "all")).get(job_id)
            except Exception:
                js = None
            if js in (5, 6, 7, 8, 9):
                final = js
                break

        if final is None:
            out.append("Stato: ancora in coda/in stampa (job %s, non atteso oltre %ds)."
                       % (job_id, wait_s))
        else:
            out.append("Stato finale: %s" % JOB_STATE.get(final, str(final)))

        # did the printer go into an error state during the job?
        try:
            res2 = read_printer(printer)
            r2 = [r for r in (res2.get("printer-state-reasons") or []) if r and r != "none"]
            if r2:
                out.append("ATTENZIONE, la stampante ora segnala: %s" % ", ".join(r2))
        except Exception:
            pass

        print("\n".join(out))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        sys.stderr.write("errore: %s\n" % e)
        sys.exit(1)
