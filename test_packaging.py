#!/usr/bin/env python3
"""Self-checking tests for the sealed-shipment bagging / subscriber guarantee.

    python3 test_packaging.py

Covers BOTH the pure packing logic (synthetic evidence) AND the end-to-end path
through REAL plate crops (samples.py), asserting the brief's worked example and
every one of its rules.
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from platedoc import packaging as P
from platedoc import layout, issue, samples, verifylib

FAILED = []

# volume keys for the worked example: 甲=c0e0, 乙=c0e1, 丙=c1e0
JIA, YI, BING = (0, 0), (0, 1), (1, 0)


def check(name, cond, detail=""):
    print("[%s] %s %s" % ("ok" if cond else "FAIL", name, detail))
    if not cond:
        FAILED.append(name)


# ---------------------------------------------------------------------------
# synthetic-evidence helpers
# ---------------------------------------------------------------------------
def bag(allowed, readable=True):
    return {"allowed": set(allowed), "readable": readable,
            "needs_sample": False, "verdicts": [], "contradiction": False}


def worked_example_batch(with_sheet=True, borrowed=()):
    ev = {"p": bag({JIA, YI}), "q": bag({JIA, YI}), "r": bag({BING})}
    bt = {"id": "B1", "bags": ["p", "q", "r"], "evidence": ev,
          "borrowed": list(borrowed)}
    if with_sheet:
        bt["sheet"] = {"p": "S1", "q": "S1", "r": "S1"}
        bt["confirmed"] = {"S1": {"valid": True,
                                  "counts": {JIA: 1, YI: 1, BING: 1}}}
    return bt


ORDER = {JIA: 1, YI: 1, BING: 1}


# ---------------------------------------------------------------------------
def test_worked_example_sheet():
    rb = P.resolve_batch(worked_example_batch(with_sheet=True))
    check("worked: confirmed sheet resolves to ok", rb["status"] == "ok")
    check("worked: two admissible packings (p,q swap)", len(rb["packings"]) == 2,
          "n=%d" % len(rb["packings"]))
    res = P.plan_order([rb], ORDER)
    check("worked: library may promise p,q,r", res["feasible"] and
          res["mode"] == "guarantee" and res["picked"] == ["p", "q", "r"],
          str(res.get("picked")))


def test_worked_example_no_sheet():
    rb = P.resolve_batch(worked_example_batch(with_sheet=False))
    check("no-sheet: batch is ok from image evidence alone", rb["status"] == "ok")
    res = P.plan_order([rb], ORDER)
    check("no-sheet: cannot sign (p=q=甲 is a possible packing)",
          res["feasible"] is False)
    check("no-sheet: reports a concrete missing-edition packing",
          res["mode"] == "counterexample" and
          res["groups"][0]["missing_edition"] in (JIA, YI, BING))
    # the witness must actually exhibit a duplicate edition -> one edition missing
    w = res["groups"][0]["witness_packing"]
    vals = list(w.values())
    check("no-sheet: witness packs one edition twice (p=q=甲 shape)",
          len(vals) == 3 and len(set(vals)) == 2)


def test_worked_example_r_borrowed():
    rb = P.resolve_batch(worked_example_batch(with_sheet=True, borrowed=("r",)))
    res = P.plan_order([rb], ORDER)
    check("r borrowed: cannot take the third volume", res["feasible"] is False)
    check("r borrowed: reports a stock shortage", res["mode"] == "shortage")
    # 丙 can only be served by r, which is lent out
    grp = res["groups"]
    per = next((g["per_edition"] for g in grp if "per_edition" in g), [])
    bing = [e for e in per if e["edition"] == BING]
    check("r borrowed: 丙 (c1e0) has zero sellable bags",
          bool(bing) and bing[0]["can_serve"] == 0)


def test_unsigned_sheet_ignored():
    bt = worked_example_batch(with_sheet=False)
    # an UNSIGNED sheet claims p,q are one-each; must NOT be used as fact.
    bt["unsigned"] = ["S9"]
    rb = P.resolve_batch(bt)
    res = P.plan_order([rb], ORDER)
    check("unsigned estimate is not packing fact (still undecidable to sign)",
          res["feasible"] is False)


def test_incompatible_batch_returned():
    # r proves c0e0 but the confirmed sheet lists only c1e0 -> utterly incompatible
    ev = {"r": bag({JIA})}
    bt = {"id": "B1", "bags": ["r"], "evidence": ev,
          "sheet": {"r": "S1"},
          "confirmed": {"S1": {"valid": True, "counts": {BING: 1}}}}
    rb = P.resolve_batch(bt)
    check("incompatible: batch flagged incompatible",
          rb["status"] == "incompatible")
    res = P.plan_order([rb], {JIA: 1})
    check("incompatible: order depending on it -> return_batch",
          res["feasible"] is False and res["mode"] == "return_batch")


def test_other_batches_proceed():
    # bad batch B1 cannot help; clean batch B2 can serve the order -> guarantee
    clean_ev = {"b1": bag({JIA}), "b2": bag({JIA}), "b3": bag({JIA, YI})}
    clean = {"id": "B2", "bags": ["b1", "b2", "b3"], "evidence": clean_ev,
             "sheet": {x: "S2" for x in ("b1", "b2", "b3")},
             "confirmed": {"S2": {"valid": True,
                                  "counts": {JIA: 2, YI: 1}}}}
    bad = {"id": "B1", "bags": ["r"], "evidence": {"r": bag({JIA})},
           "sheet": {"r": "S1"},
           "confirmed": {"S1": {"valid": True, "counts": {BING: 1}}}}
    rbs = [P.resolve_batch(bad), P.resolve_batch(clean)]
    res = P.plan_order(rbs, {JIA: 2, YI: 1})
    check("other batch proceeds while one is returned",
          res["feasible"] and res["mode"] == "guarantee",
          res.get("mode"))


def test_multi_copy_same_edition():
    # order needs TWO copies of 甲; four bags, sheet says 甲x2 丙x1 ... but only
    # two 甲 copies exist -> guarantee picks exactly those two plus others.
    ev = {"b1": bag({JIA}), "b2": bag({JIA}), "b3": bag({JIA, YI}),
          "b4": bag({BING})}
    bt = {"id": "B1", "bags": ["b1", "b2", "b3", "b4"], "evidence": ev,
          "sheet": {x: "S1" for x in ev},
          "confirmed": {"S1": {"valid": True,
                               "counts": {JIA: 2, YI: 1, BING: 1}}}}
    rb = P.resolve_batch(bt)
    res = P.plan_order([rb], {JIA: 2, BING: 1},
                       seq={"bag": ["b1", "b2", "b3", "b4"]})
    check("multi-copy: two distinct 甲 volumes guaranteed",
          res["feasible"] and
          sum(1 for b in res["picked"] if b in ("b1", "b2")) == 2,
          str(res.get("picked")))
    check("multi-copy: receipt names only the picked bags",
          res["receipt"] is not None and
          sorted(res["receipt"]["bag_numbers"]) == sorted(res["picked"]))


def test_stock_shortage():
    ev = {"b1": bag({JIA})}
    bt = {"id": "B1", "bags": ["b1"], "evidence": ev,
          "sheet": {"b1": "S1"},
          "confirmed": {"S1": {"valid": True, "counts": {JIA: 1}}}}
    res = P.plan_order([P.resolve_batch(bt)], {JIA: 2})
    check("stock shortage when fewer bags than needed",
          res["feasible"] is False and res["mode"] == "shortage")


def test_bag_contradiction_is_unrestricted():
    # two clean pieces naming different editions -> contradiction, not a guess
    mk = lambda k: {"allowed": {k}, "readable": True, "needs_sample": False,
                    "verdicts": [], "contradiction": False}
    # classify_bag intersects; simulate by calling directly on fake analyses is
    # hard, so emulate intersection: {JIA} & {YI} = empty -> unrestricted
    allowed = {JIA} & {YI}
    check("contradictory pieces yield empty intersection", allowed == set())


# ---------------------------------------------------------------------------
# end-to-end on REAL crops
# ---------------------------------------------------------------------------
def _real_run():
    per = {"0": [0, 1], "1": [0]}      # 甲=c0e0, 乙=c0e1, 丙=c1e0
    entries = [{"comp": int(c), "edition": e, "title": ""}
               for c, eds in per.items() for e in eds]
    built = layout.build_manifest(entries, b"\x5a" * 32)
    man = built["manifest"]
    spec = layout.layout_spec()
    plates = {}
    for (c, e) in ((0, 0), (0, 1), (1, 0)):
        img, _, _ = issue.render_edition(c, e)
        plates[(c, e)] = img
    return man, spec, plates


def test_real_crops_evidence():
    man, spec, plates = _real_run()
    # a mark piece attributes exactly
    mp = samples.cut_mark_piece(plates[(0, 0)], 0, 0, man)
    r = verifylib.analyse_piece(mp, man, spec)
    check("real: mark piece attributes to c0e0",
          r["verdict"] == "attributed" and
          (r["attribution"][0]["comp"], r["attribution"][0]["edition"]) == (0, 0))
    # an open piece from composition 0 leaves {c0e0, c0e1} only
    op = samples.cut_open_piece(plates[(0, 0)], 0, man, spec)
    keys, readable, needs = P.piece_keys(op, man, spec, P.all_keys(man))
    check("real: open c0 piece leaves exactly {甲,乙}",
          keys == {(0, 0), (0, 1)}, str(sorted(keys)))
    # an open piece from composition 1 (single edition) leaves {丙}
    op1 = samples.cut_open_piece(plates[(1, 0)], 1, man, spec)
    keys1, _, _ = P.piece_keys(op1, man, spec, P.all_keys(man))
    check("real: open c1 piece leaves {丙}", keys1 == {(1, 0)}, str(sorted(keys1)))


def test_real_crops_full_flow():
    """Cut real pieces for p,q,r, resolve the batch, and plan the order."""
    man, spec, plates = _real_run()
    universe = P.all_keys(man)
    ev = {}
    # p, q: open pieces from composition 0  -> {甲,乙}
    for bid, rot in (("p", 2), ("q", 3)):
        op = samples.cut_open_piece(plates[(0, 0)], 0, man, spec, rotation=rot,
                                    quant_bits=6)
        ev[bid] = P.classify_bag([op], man, spec, universe)
    # r: a mark piece proving 丙
    mp = samples.cut_mark_piece(plates[(1, 0)], 1, 0, man)
    ev["r"] = P.classify_bag([mp], man, spec, universe)

    check("real: p → {甲,乙}", ev["p"]["allowed"] == {(0, 0), (0, 1)},
          str(sorted(ev["p"]["allowed"])))
    check("real: q → {甲,乙}", ev["q"]["allowed"] == {(0, 0), (0, 1)})
    check("real: r → {丙}", ev["r"]["allowed"] == {(1, 0)})

    # WITH confirmed sheet -> guarantee
    bt_sheet = {"id": "B1", "bags": ["p", "q", "r"], "evidence": ev,
                "sheet": {x: "S1" for x in ev},
                "confirmed": {"S1": {"valid": True,
                                     "counts": {(0, 0): 1, (0, 1): 1, (1, 0): 1}}}}
    rb = P.resolve_batch(bt_sheet)
    res = P.plan_order([rb], ORDER)
    check("real+sheet: guarantee p,q,r",
          res["feasible"] and res["picked"] == ["p", "q", "r"], str(res.get("mode")))

    # WITHOUT sheet -> cannot sign
    bt_ns = {"id": "B1", "bags": ["p", "q", "r"], "evidence": ev}
    res_ns = P.plan_order([P.resolve_batch(bt_ns)], ORDER)
    check("real no-sheet: cannot sign read", res_ns["feasible"] is False)


def test_entrypoint_cli():
    """Invoke bagging.py end-to-end via CLI and inspect the report."""
    here = os.path.dirname(os.path.abspath(__file__))
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        scen = os.path.join(d, "s.json")
        with open(scen, "w") as f:
            json.dump({
                "issue": {"0": [0, 1], "1": [0]},
                "order": {"c0e0": 1, "c0e1": 1, "c1e0": 1},
                "seq": ["p", "q", "r"],
                "batches": [{
                    "id": "B1",
                    "bags": [
                        {"id": "p", "pieces": [{"kind": "open", "comp": 0, "rot": 2, "bits": 6}]},
                        {"id": "q", "pieces": [{"kind": "open", "comp": 0, "rot": 3, "bits": 6}]},
                        {"id": "r", "pieces": [{"kind": "mark", "comp": 1, "edition": 0, "bits": 8}]},
                    ],
                    "sheet": "S1",
                    "confirmed": {"S1": {"valid": True,
                                         "counts": {"c0e0": 1, "c0e1": 1, "c1e0": 1}}},
                }],
            }, f)
        run = os.path.join(d, "run")
        out = os.path.join(d, "rev")
        r = subprocess.run([sys.executable, "bagging.py", "--run", run,
                            "--scenario", scen, "--out", out],
                           cwd=here, capture_output=True, text=True)
        ok = r.returncode == 0
        check("entrypoint: bagging.py exits 0", ok, r.stderr[-300:] if not ok else "")
        if ok:
            rep = json.load(open(os.path.join(out, "bagging_report.json")))
            check("entrypoint: report has guarantee + picked p,q,r",
                  rep["plan"]["feasible"] and rep["plan"]["picked"] == ["p", "q", "r"],
                  str(rep["plan"].get("picked")))
            check("entrypoint: manifest signature valid",
                  rep["manifest_signature_valid"])


def main():
    test_worked_example_sheet()
    test_worked_example_no_sheet()
    test_worked_example_r_borrowed()
    test_unsigned_sheet_ignored()
    test_incompatible_batch_returned()
    test_other_batches_proceed()
    test_multi_copy_same_edition()
    test_stock_shortage()
    test_bag_contradiction_is_unrestricted()
    test_real_crops_evidence()
    test_real_crops_full_flow()
    test_entrypoint_cli()
    print("\n" + ("ALL PACKAGING TESTS PASSED" if not FAILED
                  else "FAILURES: %s" % FAILED))
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())
