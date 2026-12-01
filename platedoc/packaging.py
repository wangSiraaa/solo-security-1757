"""封运装袋与订户保证核算 (sealed-shipment bagging + subscriber guarantee).

Built on the evidence engine (`verifylib`) and the signed edition manifest, this
layer answers the brief's question:

    封运单能替两袋未定版的展品证明什么
    (what can a sealed-shipment document prove for two undetermined editions?)

Vocabulary
---------
volume / 册 : one physical copy of an edition, keyed ``(comp, edition)``.
bag / 袋    : seals exactly ONE volume; may submit several pieces (cropped
              images) from that volume.  A bag's possible-edition set is the
              INTERSECTION of the possible editions left by each piece
              ("沿用库里的裁片检验，交集留下每袋尚可成立的版次").
batch / 批  : a sealed shipment.  A bag belongs to exactly ONE batch.
sheet / 清册: a publisher-signed (Ed25519) per-batch drawer-count sheet naming
              the sealed bag numbers and the actual per-edition volume counts.
              Unsigned estimates are NEVER used as packing fact.

Rules enforced here
-------------------
* a batch with no signed sheet is explained ONLY by image evidence;
* bags sharing one confirmed sheet must fit ONE coherent packing (装箱方式);
* an already-borrowed bag stays inside its original batch's constraint;
* if physical evidence and a confirmed sheet are UTTERLY incompatible (a bag
  proves a composition the sheet does not list at all, or the sheet's counts
  cannot be realised) the batch is returned to the publisher
  (``status='incompatible'``) and NO ORDER that depends on it may be signed;
  other batches proceed normally.

Guarantee
---------
The clerk, BEFORE opening bags, fixes ONE set S of bag numbers, |S| = order,
such that for EVERY admissible packing of the shipment the selected pieces
exactly complete the order ("同批任何符合全部证据的装箱方式都要让所选实物
正好配齐").  Because batch packings are independent, this holds iff, per
batch, the selected non-borrowed subset has an INVARIANT realised edition
multiset under every packing, and those multisets sum to the order.  When
feasible the earliest purchasable group in the arranged bag-number sequence is
taken as the receipt.

When infeasible: for the asked available equal-size bag group we give ONE
concrete packing in which an edition is missing; if even the available bag
count is insufficient we report a stock shortage.
"""
import itertools
from collections import Counter

from . import verifylib


_CAP = 200000          # hard cap on enumerated packings / combinations
_SUBSET_CAP = 16       # brute-force subset search is 2^n; refuse larger batches


# ---------------------------------------------------------------------------
# manifest key helpers
# ---------------------------------------------------------------------------
def all_keys(manifest):
    """Set of volume keys ``(comp, edition)`` present in a signed manifest."""
    out = set()
    for comp in manifest["compositions"].values():
        c = int(comp["composition"])
        for ekey in comp["editions"]:
            out.add((c, int(ekey)))
    return out


def editions_of(manifest, comp):
    return sorted(int(e) for e in manifest["compositions"][str(comp)]["editions"])


# ---------------------------------------------------------------------------
# evidence: one piece, then one bag (intersection across its pieces)
# ---------------------------------------------------------------------------
def piece_keys(img, manifest, spec, universe=None):
    """Possible volume keys a single piece leaves open.

    Returns (keys:set, readable:bool, needs_sample:bool).
      attributed          -> {key} (readable)
      ambiguous (>=2 eds) -> union of proved keys (readable; asks for a sample)
      undecidable + comp fixed -> all editions of that comp (palette names comp)
      undecidable + comp open  -> the whole universe (no restriction)
    """
    universe = set(universe or all_keys(manifest))
    r = verifylib.analyse_piece(img, manifest, spec)
    v = r["verdict"]

    if v == "attributed":
        a = r["attribution"][0]
        return {(a["comp"], a["edition"])}, True, False

    if v == "ambiguous_multiple_editions":
        keys = {(a["comp"], a["edition"]) for a in r["attribution"]}
        return (keys & universe) or set(universe), True, True

    cg = r.get("composition_guess")
    if cg is not None:
        return {(cg, e) for e in editions_of(manifest, cg)} & universe or set(universe), False, True
    return set(universe), False, True


def classify_bag(imgs, manifest, spec, universe=None):
    """Intersect a bag's pieces into its possible-edition set.

    Returns {'allowed': set(keys), 'readable': bool, 'needs_sample': bool,
             'verdicts': [str], 'contradiction': bool}.
    """
    universe = set(universe or all_keys(manifest))
    allowed = None
    readable = False
    needs = False
    verdicts = []
    for img in imgs:
        k, rd, ns = piece_keys(img, manifest, spec, universe)
        if rd and len(k) == 1:
            verdicts.append("attributed")
        elif len(k) < len(universe):
            verdicts.append("restricted")
        else:
            verdicts.append("open")
        allowed = set(k) if allowed is None else (allowed & set(k))
        readable = readable or rd
        needs = needs or ns
    if allowed is None:
        allowed = set(universe)
    if not allowed:
        # clean pieces contradict one another -> inconclusive, not a fabricated
        # name: treat as unrestricted and request another sample.
        return {"allowed": set(universe), "readable": False,
                "needs_sample": True, "verdicts": verdicts,
                "contradiction": True}
    return {"allowed": allowed, "readable": readable, "needs_sample": needs,
            "verdicts": verdicts, "contradiction": False}


# ---------------------------------------------------------------------------
# resolve one batch -> admissible packings
# ---------------------------------------------------------------------------
def resolve_batch(batch):
    """Enumerate admissible packings (bag -> volume key) of ONE batch.

    batch keys:
      id
      bags      : [bag_id, ...]
      sheet     : {bag_id: sheet_id}                                 (optional)
      confirmed : {sheet_id: {'counts': {key:int}, 'valid': bool}}  (optional)
      evidence  : {bag_id: classify_bag result}
      borrowed  : [bag_id]  (optional; reserved/loaned elsewhere)
      unsigned  : [sheet_id] (optional; present but unverified -> ignored)

    Returns {'id','status','reason','keys','packings','bags','borrowed'}.
    packings = list of {bag: key} over ALL bags (borrowed stay constrained).
    status ∈ {'ok','incompatible','need_sheet'}.
    """
    bid = batch["id"]
    bags = list(batch["bags"])
    ev = batch["evidence"]
    sheets = batch.get("sheet", {})
    confirmed = batch.get("confirmed", {})

    def allowed(b):
        return set(ev[b]["allowed"])

    # ---- confirmed sheet for this batch --------------------------------
    counts = None
    sheet_id = None
    for sid, conf in confirmed.items():
        if conf.get("valid") and (not sheets or sid in set(sheets.values())):
            counts = {tuple(k): int(n) for k, n in conf["counts"].items()}
            sheet_id = sid
            break

    # ---- 1. confirmed sheet vs evidence: utterly incompatible? ----------
    if counts is not None:
        sk = set(counts)
        for b in bags:
            if allowed(b) & sk == set():
                return {"id": bid, "status": "incompatible",
                        "keys": set(allowed(b)) | sk,
                        "packings": [], "bags": bags, "evidence": ev,
                        "borrowed": list(batch.get("borrowed", [])),
                        "reason": "bag %s evidence admits %s, none on the "
                                  "confirmed sheet %s" %
                                  (b, sorted(allowed(b)), sorted(sk))}
        if sum(counts.values()) != len(bags):
            return {"id": bid, "status": "incompatible", "keys": set(counts),
                    "packings": [], "bags": bags, "evidence": ev,
                    "borrowed": list(batch.get("borrowed", [])),
                    "reason": "confirmed sheet counts %d volumes != %d bags"
                              % (sum(counts.values()), len(bags))}

    # ---- 2. enumerating packings ---------------------------------------
    if counts is not None:
        packings = _match(bags, allowed, counts)
        keys = set(counts)
        if not packings:
            return {"id": bid, "status": "incompatible", "keys": keys,
                    "packings": [], "bags": bags, "evidence": ev,
                    "borrowed": list(batch.get("borrowed", [])),
                    "reason": "confirmed sheet counts cannot be realised by "
                              "the bags' evidence"}
        status = "ok"
        reason = None
    else:
        # no confirmed sheet: image evidence alone; counts unknown -> each bag
        # independently takes any allowed key.
        keys = set().union(*[allowed(b) for b in bags]) if bags else set()
        packings, too_many = _free_match(bags, allowed)
        if too_many:
            return {"id": bid, "status": "need_sheet", "keys": keys,
                    "packings": [], "bags": bags, "evidence": ev,
                    "borrowed": list(batch.get("borrowed", [])),
                    "reason": "no sheet and too many image-evidence packings "
                              "to certify; request the drawer-count sheet or "
                              "another sample"}
        status = "ok"
        reason = None
        if not packings:
            return {"id": bid, "status": "incompatible", "keys": keys,
                    "packings": [], "bags": bags, "evidence": ev,
                    "borrowed": list(batch.get("borrowed", [])),
                    "reason": "no coherent packing explains the batch"}

    return {"id": bid, "status": status, "keys": keys, "packings": packings,
            "reason": reason, "bags": bags, "evidence": ev,
            "borrowed": list(batch.get("borrowed", []))}


def _match(bags, allowed, counts):
    keys = sorted(counts)
    caps = dict(counts)
    out = []
    assign = {}

    def rec(i):
        if len(out) > _CAP:
            return
        if i == len(bags):
            out.append(dict(assign))
            return
        b = bags[i]
        for k in keys:
            if k in allowed(b) and caps[k] > 0:
                caps[k] -= 1
                assign[b] = k
                rec(i + 1)
                caps[k] += 1
                del assign[b]

    rec(0)
    return out


def _free_match(bags, allowed):
    prod = 1
    for b in bags:
        prod *= max(1, len(allowed(b)))
        if prod > _CAP:
            return [], True
    out = []
    for combo in itertools.product(*[sorted(allowed(b)) for b in bags]):
        out.append(dict(zip(bags, combo)))
    return out, False


# ---------------------------------------------------------------------------
# guarantee planner
# ---------------------------------------------------------------------------
def plan_order(batches, order, seq=None, unavailable=None):
    """Fix ONE bag set of size |order| completing the order under every packing.

    order : {(comp, edition): qty}
    batches: resolved batches (from resolve_batch).
    seq   : {'bag': [bag_id, ...]} arranged bag-number sequence.
    unavailable : extra ids reserved/loaned elsewhere (merged with 'borrowed').

    Returns {'feasible','mode','picked','receipt','groups','reason'}.
    mode ∈ {'guarantee','counterexample','shortage','return_batch','need_sheet'}.
    """
    order = Counter({tuple(k): int(v) for k, v in order.items() if v > 0})
    total = sum(order.values())
    borrowed = set(unavailable or [])
    for b in batches:
        borrowed |= set(b.get("borrowed", []))

    ok_batches = [b for b in batches if b["status"] == "ok"]
    bad_batches = [b for b in batches if b["status"] != "ok"]

    result = _plan_over(ok_batches, order, seq, borrowed)
    if result["feasible"]:
        return result

    # Could a sealed/incompatible batch be needed to satisfy the order?
    for b in bad_batches:
        reach = set(b.get("keys") or [])
        for bag in b["bags"]:
            if bag in borrowed:
                continue
            reach |= set(b["evidence"][bag]["allowed"])
        if reach & set(order):
            if b["status"] == "incompatible":
                return {"feasible": False, "mode": "return_batch", "picked": [],
                        "receipt": None, "groups": [], "reason":
                        "batch %s is incompatible with confirmed evidence: "
                        "return it to the publisher; no order depending on it "
                        "may be signed out (%s)" % (b["id"], b["reason"])}
            return {"feasible": False, "mode": "need_sheet", "picked": [],
                    "receipt": None, "groups": [], "reason":
                    "batch %s cannot be certified (%s); request the sheet or "
                    "another sample before signing this order"
                    % (b["id"], b["reason"])}
    # the order does not depend on any bad batch -> report the ok-only result
    return result


def _plan_over(batches, order, seq, borrowed):
    total = sum(order.values())

    for b in batches:
        if len(b["bags"]) > _SUBSET_CAP:
            return {"feasible": False, "mode": "sealed", "picked": [],
                    "receipt": None, "groups": [],
                    "reason": "batch %s holds %d bags; the exact guarantee "
                              "search is exponential and capped at %d -- split "
                              "the shipment or supply per-copy evidence"
                              % (b["id"], len(b["bags"]), _SUBSET_CAP)}

    options = [_invariant_subsets(b, borrowed) for b in batches]
    best = [None]

    def rec(i, acc, chosen, union):
        if any(acc[k] > order[k] for k in acc):
            return
        # cannot exceed bag count
        if len(union) > total:
            return
        if i == len(batches):
            if acc == order and len(union) == total:
                rk = _rank(union, seq)
                if best[0] is None or rk < best[0][0]:
                    best[0] = (rk, frozenset(union))
            return
        for S, vec in options[i]:
            if any(vec[k] > 0 and k not in order for k in vec):
                continue
            rec(i + 1, acc + vec, chosen, union | set(S))

    rec(0, Counter(), [], set())

    if best[0] is not None:
        picked = sorted(best[0][1])
        return {"feasible": True, "mode": "guarantee", "picked": picked,
                "receipt": _earliest_run(set(picked), seq), "groups": [],
                "reason": "every admissible packing completes exactly to the "
                          "order"}
    return _diagnose(batches, order, seq, borrowed)


def _invariant_subsets(batch, borrowed):
    """All (subset of non-borrowed bags, invariant realised edition-multiset).

    A subset is invariant iff under EVERY admissible packing of the batch its
    bags realise the SAME edition multiset.  (The empty subset is invariant.)
    """
    packings = batch["packings"]
    sellable = [b for b in batch["bags"] if b not in borrowed]
    out = []
    for r in range(len(sellable) + 1):
        for S in itertools.combinations(sellable, r):
            seen = None
            invariant = True
            for p in packings:
                vec = tuple(sorted(p[b] for b in S))
                if seen is None:
                    seen = vec
                elif vec != seen:
                    invariant = False
                    break
            if invariant:
                out.append((frozenset(S), Counter(seen)))
    return out


def _rank(union, seq):
    """Prefer the group that appears EARLIEST in the arranged bag sequence."""
    if seq and seq.get("bag"):
        pos = {bid: i for i, bid in enumerate(seq["bag"])}
        idx = sorted(pos.get(b, 1 << 30) for b in union)
        return (idx[0], idx[-1], idx[-1] - idx[0], tuple(sorted(union)))
    return (0, tuple(sorted(union)))


def _earliest_run(bags, seq):
    """The receipt: the picked bag group expressed in the arranged sequence
    order.  `contiguous` says whether the picked bags occupy consecutive slots."""
    if not seq or not seq.get("bag"):
        return None
    pos = {bid: i for i, bid in enumerate(seq["bag"])}
    if any(b not in pos for b in bags):
        return None
    idx = sorted(pos[b] for b in bags)
    return {"first": idx[0], "last": idx[-1],
            "run_len": idx[-1] - idx[0] + 1,
            "n_picked": len(idx),
            "contiguous": (idx[-1] - idx[0] + 1) == len(idx),
            "positions": idx,
            "bag_numbers": [seq["bag"][i] for i in idx]}


# ---------------------------------------------------------------------------
# diagnosis when no guarantee is possible
# ---------------------------------------------------------------------------
def _diagnose(batches, order, seq, borrowed):
    total = sum(order.values())
    sellable = [b for b in _all_bags(batches) if b not in borrowed]

    per_edition = []
    for k, need in order.items():
        can = sum(1 for b in sellable if k in _bag_allowed(batches, b))
        if can < need:
            per_edition.append({"edition": k, "need": need,
                                "can_serve": can, "shortage": need - can})

    # stock shortage: available bag count, or per-edition availability, too low
    if len(sellable) < total or per_edition:
        groups = []
        if len(sellable) < total:
            groups.append({"total_need": total, "sellable_bags": len(sellable),
                           "shortage": total - len(sellable)})
        if per_edition:
            groups.append({"per_edition": per_edition})
        return {"feasible": False, "mode": "shortage", "picked": [],
                "receipt": None, "groups": groups,
                "reason": "stock shortage: available bags cannot cover the "
                          "order"}

    # enough stock but no invariant set -> a concrete missing-edition packing
    group = _asked_group(batches, order, sellable)
    witness = _witness_packing(batches, order, group)
    if witness is not None:
        realized, missing_key, packing = witness
        return {"feasible": False, "mode": "counterexample", "picked": [],
                "receipt": None,
                "groups": [{"equal_size_group": sorted(group),
                            "size": len(group),
                            "missing_edition": missing_key,
                            "realized": dict(realized),
                            "witness_packing": dict(packing)}],
                "reason": "no bag set of size %d completes every packing; the "
                          "group %s can be packed so %s is missing"
                          % (total, sorted(group), missing_key)}
    return {"feasible": False, "mode": "shortage", "picked": [],
            "receipt": None,
            "groups": [{"total_need": total, "sellable_bags": len(sellable)}],
            "reason": "insufficient stock to guarantee the order"}


def _all_bags(batches):
    return [b for bt in batches for b in bt["bags"]]


def _bag_allowed(batches, bag):
    for bt in batches:
        if bag in bt.get("bags", []):
            return bt["evidence"][bag]["allowed"]
    return set()


def _asked_group(batches, order, sellable):
    """An available equal-size bag group (size == |order|), preferring bags
    pinned to the needed editions, then neutral bags."""
    total = sum(order.values())
    group = []
    for k, need in order.items():
        pinned = [b for b in sellable if _bag_allowed(batches, b) == {k}]
        neutral = [b for b in sellable
                   if b not in pinned and k in _bag_allowed(batches, b)]
        for b in pinned + neutral:
            if b not in group and len(group) < total:
                group.append(b)
                if len([x for x in group]) >= total:
                    break
        if len(group) >= total:
            break
    for b in sellable:
        if len(group) >= total:
            break
        if b not in group:
            group.append(b)
    return group[:total]


def _witness_packing(batches, order, group):
    """Find a combined packing where `group` realises != order.

    Returns (realized:Counter, missing_key, {bag:key}) or None if the group
    actually completes the order under every packing.
    """
    gset = set(group)
    per_batch = []
    for bt in batches:
        in_group = [b for b in bt["bags"] if b in gset]
        if not in_group:
            per_batch.append([{}])
            continue
        seen = []
        for p in bt["packings"]:
            sub = tuple(sorted((b, p[b]) for b in in_group))
            if sub not in seen:
                seen.append(sub)
        per_batch.append([dict(s) for s in seen])
    # bounded cartesian product
    combos = [{}]
    for cand in per_batch:
        nxt = []
        for base in combos:
            for d in cand:
                m = dict(base)
                m.update(d)
                nxt.append(m)
                if len(nxt) > _CAP:
                    break
            if len(nxt) > _CAP:
                break
        combos = nxt
        if len(combos) > _CAP:
            return None
    for merged in combos:
        realized = Counter(merged.get(b) for b in group if b in merged)
        if dict(realized) != {k: v for k, v in order.items()}:
            missing = order - realized
            mk = next((k for k in missing if missing[k] > 0), None)
            return realized, mk, merged
    return None


# ---------------------------------------------------------------------------
# convenience
# ---------------------------------------------------------------------------
def evaluate(batches, order, seq=None, unavailable=None):
    return plan_order(batches, order, seq=seq, unavailable=unavailable)
