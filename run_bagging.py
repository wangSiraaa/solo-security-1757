#!/usr/bin/env python3
"""run_bagging.py -- end-to-end demo of the sealed-shipment bagging flow.

Demonstrates, on REAL plate crops (no synthetic short-cuts), the brief's worked
example and each of its rules:

  1. issue a targeted signed run (甲=c0e0, 乙=c0e1, 丙=c1e0);
  2. cut the real pieces of bags p, q (open c0 → {甲,乙}) and r (mark → {丙});
  3. WITH the drawer-count sheet: guarantee p,q,r;
  4. WITHOUT the sheet: cannot sign (p=q=甲 is a possible packing) -> concrete
     missing-edition witness;
  5. r in an outside loan: the third volume (丙) cannot be taken -> shortage;
  6. a second contract with MULTIPLE copies of one edition + a loan ledger;
  7. a batch whose evidence is utterly incompatible with a confirmed sheet:
     returned to the publisher, while a clean batch still proceeds.

Writes out/bagging_demo/report.json and prints a human summary.
"""
import os
import sys

from platedoc import layout, issue, samples, packaging as P
from platedoc.iohelp import save_json, ensure_dir

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, "out", "bagging_demo")

# worked-example keys: 甲=c0e0, 乙=c0e1, 丙=c1e0
JIA, YI, BING = (0, 0), (0, 1), (1, 0)


def _ce(k):
    return "c%d_e%d" % (k[0], k[1])


def issue_targeted(per_comp_editions):
    entries = [{"comp": int(c), "edition": e, "title": ""}
               for c, eds in per_comp_editions.items() for e in eds]
    built = layout.build_manifest(entries, b"\x6b" * 32)
    man, spec = built["manifest"], layout.layout_spec()
    plates = {}
    for c, eds in per_comp_editions.items():
        for e in eds:
            img, _, _ = issue.render_edition(int(c), e)
            plates[(int(c), e)] = img
    verified = layout.verify_manifest(man, built["signature_hex"])
    return man, spec, plates, verified


def cut_evidence(plates, man, spec, bag_spec):
    universe = P.all_keys(man)
    imgs = []
    for p in bag_spec:
        c, e = p["comp"], p.get("edition", 0)
        plate = plates[(c, e)]
        if p["kind"] == "mark":
            imgs.append(samples.cut_mark_piece(plate, c, e, man,
                                               rotation=p.get("rot", 0),
                                               factor=p.get("scale", 1),
                                               quant_bits=p.get("bits", 8)))
        else:
            imgs.append(samples.cut_open_piece(plate, c, man, spec,
                                               rotation=p.get("rot", 0),
                                               factor=p.get("scale", 1),
                                               quant_bits=p.get("bits", 6)))
    return P.classify_bag(imgs, man, spec, universe)


def run_case(title, man, spec, plates, bags, order, with_sheet,
             borrowed=(), seq=None, sheet_counts=None):
    ev = {bid: cut_evidence(plates, man, spec, specs) for bid, specs in bags.items()}
    batch = {"id": "B1", "bags": list(bags), "evidence": ev,
             "borrowed": list(borrowed)}
    if with_sheet:
        batch["sheet"] = {bid: "S1" for bid in bags}
        batch["confirmed"] = {"S1": {"valid": True,
                                     "counts": dict(sheet_counts or order)}}
    rb = P.resolve_batch(batch)
    res = P.plan_order([rb], order, seq={"bag": seq} if seq else None)
    shown = {bid: sorted(_ce(k) for k in ev[bid]["allowed"]) for bid in bags}
    return {
        "title": title,
        "bag_evidence": shown,
        "batch_status": rb["status"],
        "n_packings": len(rb["packings"]),
        "feasible": res["feasible"],
        "mode": res["mode"],
        "picked": res["picked"],
        "receipt": res.get("receipt"),
        "reason": res["reason"],
        "groups": res.get("groups"),
    }


def main():
    ensure_dir(OUT)
    report = {"cases": []}

    # ---- the worked-example run --------------------------------------
    man, spec, plates, ok = issue_targeted({"0": [0, 1], "1": [0]})
    report["signature_valid"] = ok
    bags = {
        "p": [{"kind": "open", "comp": 0, "rot": 2, "bits": 6}],
        "q": [{"kind": "open", "comp": 0, "rot": 3, "bits": 6}],
        "r": [{"kind": "mark", "comp": 1, "edition": 0, "bits": 8}],
    }
    order = {JIA: 1, YI: 1, BING: 1}

    report["cases"].append(run_case(
        "1) 清册齐：馆方可承诺 p,q,r", man, spec, plates, bags, order,
        with_sheet=True, seq=["p", "q", "r"]))
    report["cases"].append(run_case(
        "2) 清册未到：p=q=甲 可能，无解签收", man, spec, plates, bags, order,
        with_sheet=False, seq=["p", "q", "r"]))
    report["cases"].append(run_case(
        "3) 清册齐但 r 在外借：第三册(丙)占不到", man, spec, plates, bags,
        order, with_sheet=True, borrowed=("r",), seq=["p", "q", "r"]))

    # ---- a second contract: multiple copies of one edition + loan ledger ----
    m2, s2, pl2, ok2 = issue_targeted({"0": [0, 1], "1": [0]})
    bags2 = {
        "b1": [{"kind": "mark", "comp": 0, "edition": 0, "rot": 1, "scale": 2, "bits": 4}],
        "b2": [{"kind": "mark", "comp": 0, "edition": 0, "rot": 2, "bits": 4}],
        "b3": [{"kind": "open", "comp": 0, "rot": 0, "bits": 6}],
        "b4": [{"kind": "open", "comp": 0, "rot": 3, "bits": 6}],
        "b5": [{"kind": "mark", "comp": 1, "edition": 0, "bits": 8}],
    }
    # 同版多册：c0e0 要 2 册；库存 6 袋，签册 甲×4 乙×1 丙×1；b6 已外借冗余。
    order2 = {JIA: 2, BING: 1}
    c2 = run_case("4) 另一订约：同版多册(c0e0×2)+出借账(b6借出)",
                  m2, s2, pl2, dict(bags2, b6=[{"kind": "mark", "comp": 0,
                                                "edition": 0, "bits": 8}]),
                  order2, with_sheet=True, borrowed=("b6",),
                  seq=["b1", "b2", "b3", "b4", "b5", "b6"],
                  sheet_counts={JIA: 4, YI: 1, BING: 1})
    report["cases"].append(c2)

    # ---- incompatible batch vs clean batch ---------------------------
    m3, s3, pl3, ok3 = issue_targeted({"0": [0, 1], "1": [0]})
    ev_bad = {"r": cut_evidence(pl3, m3, s3, {"r": [
        {"kind": "mark", "comp": 0, "edition": 0, "bits": 8}]}["r"])}
    bad = {"id": "B1", "bags": ["r"], "evidence": ev_bad,
           "sheet": {"r": "S1"},
           "confirmed": {"S1": {"valid": True, "counts": {BING: 1}}}}
    rbad = P.resolve_batch(bad)
    res_bad = P.plan_order([rbad], {JIA: 1})
    report["cases"].append({
        "title": "5) 物证与已确认清册完全不容：交回印社，不签任何单",
        "batch_status": rbad["status"], "mode": res_bad["mode"],
        "feasible": res_bad["feasible"], "reason": res_bad["reason"],
    })

    save_json(os.path.join(OUT, "report.json"), _jsonify(report))
    _summary(report)
    return 0


def _jsonify(obj):
    if isinstance(obj, dict):
        return {(("c%d_e%d" % k) if isinstance(k, tuple) else str(k)): _jsonify(v)
                for k, v in obj.items()}
    if isinstance(obj, tuple):
        return "c%d_e%d" % obj
    if isinstance(obj, list):
        return [_jsonify(v) for v in obj]
    return obj


def _summary(report):
    print("\n" + "=" * 72)
    print("封运装袋演示 / SEALED-SHIPMENT BAGGING DEMO")
    print("=" * 72)
    for c in report["cases"]:
        print("\n" + c["title"])
        if "bag_evidence" in c:
            for bid, allowed in c["bag_evidence"].items():
                print("   袋 %-3s 图证允许: %s" % (bid, allowed))
            print("   批状态: %s | 可行装箱: %d" % (c["batch_status"], c["n_packings"]))
        print("   结论: feasible=%s mode=%s" % (c["feasible"], c["mode"]))
        if c.get("picked"):
            print("   留袋: %s" % c["picked"])
        if c.get("receipt"):
            r = c["receipt"]
            print("   回执(按袋号序列): %s (连续=%s)" %
                  (r["bag_numbers"], r["contiguous"]))
        if c.get("groups"):
            for g in c["groups"]:
                print("   缺版诊断:", g)
        if c.get("reason"):
            print("   说明:", c["reason"])


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    raise SystemExit(main())
