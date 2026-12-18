#!/usr/bin/env python3
"""Apple Raster (URF) for the Samsung C43x, plus the print preview.

The stream comes from Ghostscript's `urf` device, i.e. CUPS' gdevcups driving the
libcups Apple Raster writer: the encoder CUPS itself uses for driverless AirPrint.
The device must be configured. With its defaults (1 bpp, CUPS_CSPACE_K, written as
URF colour space 0) the printer prints "URF ERROR - Decoding Fail. LINE : 30".
We only produce the two formats every AirPrint printer must accept: SRGB24 (URF
colour space 1) and W8 (8 bpp luminance, URF colour space 4).

check_urf() decodes the stream with the libcups rules before anything is sent,
because a bad stream costs an error sheet. Each line is one line-repeat byte, then
opcodes until the line is full: 0..127 repeat the next pixel n+1 times, 129..255
copy 257-n literal pixels, 128 fills the rest of the line with white. There is no
end-of-line byte: a 0x80 written after a full line is read as the next line's
repeat count (129 lines) and the decoder loses sync.
"""
import glob
import os
import shutil
import struct
import subprocess
import tempfile

DPI = 300
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff")
CUPS_CSPACE_W = 0       # written as URF colour space 4
CUPS_CSPACE_SRGB = 19   # written as URF colour space 1
ACCEPTED_FORMATS = {(8, 4), (24, 1)}  # (bits per pixel, URF colour space)
PWG_PRINT_QUALITY = 8   # cupsInteger index that libcups copies into the URF header
QUALITY_NORMAL = 4      # the only print-quality the printer supports
FILE_HEADER = 12        # "UNIRAST\0" + page count
PAGE_HEADER = 32


def _gs():
    gs = shutil.which("gs")
    if not gs:
        raise RuntimeError("ghostscript (gs) non installato")
    return gs


def _run_gs(args, src, timeout):
    """Run Ghostscript on src. It reads neither PNG nor JPEG, so images are first
    put on a one-page PDF, over white (transparent pixels would print black)."""
    with tempfile.TemporaryDirectory() as work:
        if os.path.splitext(src)[1].lower() in IMAGE_EXT:
            from PIL import Image  # only needed for images
            pdf = os.path.join(work, "image.pdf")
            with Image.open(src) as img:
                rgba = img.convert("RGBA")
                page = Image.new("RGB", rgba.size, "white")
                page.paste(rgba, mask=rgba.getchannel("A"))
                page.save(pdf, "PDF", resolution=DPI)
            src = pdf
        return subprocess.run([_gs()] + args + [src], capture_output=True, text=True, timeout=timeout)


def build_urf(src, out_path, dpi=DPI, monochrome=False, first=None, last=None):
    """Render a document (PDF, PS, image) as A4 URF. Returns (pages, size in bytes)."""
    args = ["-q", "-dNOPAUSE", "-dBATCH", "-dSAFER",
           "-sDEVICE=urf", "-r%d" % int(dpi),
           # The printer is loaded with A4: fit every page to it.
           "-sPAPERSIZE=a4", "-dFIXEDMEDIA", "-dPDFFitPage",
           "-dcupsColorSpace=%d" % (CUPS_CSPACE_W if monochrome else CUPS_CSPACE_SRGB),
           "-dcupsBitsPerColor=8", "-dcupsColorOrder=0",
           "-dcupsInteger%d=%d" % (PWG_PRINT_QUALITY, QUALITY_NORMAL),
           "-sOutputFile=" + out_path]
    if first:
        args.append("-dFirstPage=%d" % int(first))
    if last:
        args.append("-dLastPage=%d" % int(last))
    p = _run_gs(args, src, timeout=600)
    if p.returncode != 0 or not os.path.isfile(out_path):
        raise RuntimeError("rasterizzazione fallita: %s" % ((p.stderr or p.stdout or "")[-400:] or "?"))
    pages = check_urf(out_path)
    # libcups writes 0 pages because it streams; the count is known only now.
    with open(out_path, "r+b") as f:
        f.seek(8)
        f.write(struct.pack(">I", pages))
    return pages, os.path.getsize(out_path)


def check_urf(path):
    """Decode a URF stream the way libcups does. Returns the page count,
    raises RuntimeError at the first byte the printer could not decode."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:8] != b"UNIRAST\x00":
        raise RuntimeError("non e' un flusso URF (manca UNIRAST)")
    pos, pages, end = FILE_HEADER, 0, len(data)
    while pos < end:
        if end - pos < PAGE_HEADER:
            raise RuntimeError("header della pagina %d troncato" % (pages + 1))
        bpp, colorspace = data[pos], data[pos + 1]
        width, height = struct.unpack(">II", data[pos + 12:pos + 20])
        pos += PAGE_HEADER
        pages += 1
        if (bpp, colorspace) not in ACCEPTED_FORMATS or not width or not height:
            raise RuntimeError("pagina %d: formato non accettato (bpp=%d, colorspace=%d, %dx%d)"
                               % (pages, bpp, colorspace, width, height))
        unit = bpp // 8
        y = 0
        while y < height:
            if pos >= end:
                raise RuntimeError("pagina %d: dati finiti alla riga %d di %d" % (pages, y, height))
            y += data[pos] + 1
            pos += 1
            if y > height:
                raise RuntimeError("pagina %d: ripetizione di riga oltre l'altezza" % pages)
            filled = 0
            while filled < width:
                if pos >= end:
                    raise RuntimeError("pagina %d: dati finiti dentro la riga %d" % (pages, y))
                op = data[pos]
                pos += 1
                if op < 128:
                    filled += op + 1
                    pos += unit
                elif op > 128:
                    filled += 257 - op
                    pos += (257 - op) * unit
                else:
                    filled = width
            if filled > width or pos > end:
                raise RuntimeError("pagina %d: riga %d piu' larga di %d pixel" % (pages, y, width))
    if not pages:
        raise RuntimeError("flusso URF senza pagine")
    return pages


def preview(src, outdir, max_pages=4, dpi=100, stem="anteprima"):
    """PNG delle prime `max_pages` pagine, per l'anteprima prima di stampare."""
    os.makedirs(outdir, exist_ok=True)
    for old in glob.glob(os.path.join(outdir, stem + "-p*.png")):
        try:
            os.remove(old)
        except OSError:
            pass
    pattern = os.path.join(outdir, "%s-p%%02d.png" % stem)
    p = _run_gs(["-q", "-dNOPAUSE", "-dBATCH", "-dSAFER",
                 "-sDEVICE=png16m", "-r%d" % int(dpi),
                 "-dTextAlphaBits=4", "-dGraphicsAlphaBits=4",
                 "-dFirstPage=1", "-dLastPage=%d" % int(max_pages),
                 "-sOutputFile=" + pattern], src, timeout=300)
    pngs = sorted(glob.glob(os.path.join(outdir, stem + "-p*.png")))
    if not pngs:
        raise RuntimeError("anteprima non generata: %s" % ((p.stderr or p.stdout or "")[-300:] or "?"))
    return pngs
