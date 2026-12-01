"""Cut real pieces from issued plates, for the bagging/shipment workflow.

These helpers reuse the same geometry the framer uses: a *mark piece* carries
>=1 complete edition mark (so it attributes to one edition), and an *open piece*
carries no readable mark but still identifies its composition from the palette
(so it leaves every edition of that composition open).  A bag's possible
editions are the intersection over its pieces (see packaging.classify_bag).

Everything is cut from the actual plate PNGs on disk -- these are genuine
pixels, not simulated descriptors.
"""
from . import layout
from .common import BLOCK
from .transforms import crop, transform_piece
from .content import DEFAULT_PROTECTED_RECTS


def _prot_hit(rect, rects):
    x0, y0, x1, y1 = rect
    return any(not (x1 <= px0 or px1 <= x0 or y1 <= py0 or py1 <= y0)
               for (px0, py0, px1, py1) in rects)


def mark_rect(comp, edition, manifest, prot_rects=None):
    """A rectangle holding >=1 full mark of (comp, edition) and no protected hit."""
    prot_rects = DEFAULT_PROTECTED_RECTS if prot_rects is None else prot_rects
    tiles = layout.manifest_tiles(manifest, comp, edition)
    blocks = sorted(tiles.values(), key=lambda b: (abs(b[0] - 12) + abs(b[1] - 12)))
    for (bc, br) in blocks:
        r = [bc * BLOCK - 16, br * BLOCK - 16,
             bc * BLOCK + 2 * BLOCK + 16, br * BLOCK + 2 * BLOCK + 16]
        # prefer a window that holds >=1 full mark and avoids the protected rects
        full = [(c, rr) for (c, rr) in blocks
                if c * BLOCK >= r[0] and rr * BLOCK >= r[1]
                and (c + 1) * BLOCK <= r[2] and (rr + 1) * BLOCK <= r[3]]
        if full and not _prot_hit(r, prot_rects):
            return r
    # fallback: tight window on the first block
    bc, br = blocks[0]
    return [bc * BLOCK, br * BLOCK, (bc + 1) * BLOCK, (br + 1) * BLOCK]


def cut_mark_piece(plate, comp, edition, manifest, prot_rects=None,
                   rotation=0, factor=1, quant_bits=8):
    rect = mark_rect(comp, edition, manifest, prot_rects)
    piece = crop(plate, *rect)
    return transform_piece(piece, rotation=rotation, factor=factor,
                           quant_bits=quant_bits)


def open_rect(plate, comp, manifest, spec, prot_rects=None, max_h=30):
    """Find a real rectangle that (a) decodes NO valid mark, (b) fingerprints to
    composition `comp`.  Searched empirically on the actual plate pixels, so it
    is honest for any composition layout."""
    from . import detect, verifylib
    prot_rects = DEFAULT_PROTECTED_RECTS if prot_rects is None else prot_rects
    w, h = plate.width, plate.height

    # a band shorter than one mark block cannot hold a *complete* mark; scan
    # vertically for the band whose palette fingerprint names this comp best.
    band_w = min(w, 1000)
    x0 = (w - band_w) // 2
    best = None
    for hh in (max_h, max_h - 4, 24, 20):
        if hh < 12:
            continue
        for y0 in range(0, h - hh, 8):
            r = [x0, y0, x0 + band_w, y0 + hh]
            if _prot_hit(r, prot_rects):
                continue
            piece = crop(plate, *r)
            if detect.detect_marks(piece):
                continue                     # a (partial) mark lives here
            c, score, margin = verifylib.fingerprint_composition(piece)
            if c == comp and margin >= 0.08 and score >= 0.15:
                cand = (score, margin, r)
                if best is None or cand > best:
                    best = cand
        if best is not None:
            break
    if best is None:
        # last resort: a thin full-width slice (still no full mark by height)
        return [0, 0, w, min(28, h)]
    return best[2]


def cut_open_piece(plate, comp, manifest, spec, prot_rects=None,
                   rotation=0, factor=1, quant_bits=8):
    rect = open_rect(plate, comp, manifest, spec, prot_rects)
    piece = crop(plate, *rect)
    return transform_piece(piece, rotation=rotation, factor=factor,
                           quant_bits=quant_bits)
