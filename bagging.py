#!/usr/bin/env python3
"""bagging.py -- 封运装袋核算入口 (sealed-shipment bagging entry point).

Ties the EXISTING issuance + evidence machinery to the subscriber guarantee:

  1. reads the signed edition manifest + public layout spec of a run;
  2. for each bag of a scenario, cuts REAL pieces from the approved plates
     (a *mark piece* attributes to one edition; an *open piece* leaves every
     edition of its composition open) and intersects them into the bag's
     possible-edition set (``沿用库里的裁片检验，交集...``);
  3. resolves each shipment batch's admissible packings from image evidence
     and any CONFIRMED drawer-count sheet (unsigned estimates are ignored);
  4. plans ONE bag-number set completing the order under every packing, or
     reports a counterexample / stock shortage / batch to return.

    python3 bagging.py --run out/bagging_run --scenario bagging_scenario.json

If ``--run`` does not yet contain a signed manifest, it is issued there first
(``issued.py`` semantics), so the demo is self-contained yet uses real pixels.

Scenario JSON shape
-------------------
{
  "order":   {"c0e0": 1, "c0e1": 1, ...},
  "seq":     ["b1", "b2", ...],                # arranged bag-number sequence
  "batches": [
    {
      "id": "B1",
      "bags": [
        {"id": "b1",
         "volumes": ["c0e0", "c0e1"],          # which plates to cut from
         "pieces": [{"kind":"mark","comp":0,"edition":0,"rot":0,"scale":1,"bits":8},
                    {"kind":"open","comp":0,"rot":2,"scale":1,"bits":8}]},
        ...
      ],
      "sheet":     "S1",                        # optional sheet id for the batch
      "borrowed":  ["b2"],                      # optional loans/reservations
      "confirmed": {"S1": {"counts": {"c0e0":1, ...}, "valid": true}},
      "unsigned":  {"S9": {"counts": {...}}}    # present but unverified -> ignored
    }
  ]
}
"""
import argparse
import json
import os
import sys

from platedoc import issue, layout, packaging, samples
from platedoc.pngcodec import read_png
from platedoc.iohelp import save_json, ensure_dir, load_json
from platedoc.content import DEFAULT_PROTECTED_RECTS, DEFAULT_PROTECTED_COLOURS

PUBLISHER_SEED = bytes.fromhex(
    "5e11ad0000000000000000000000000000000000000000000000000000a11e5e")


def key_to_ce(key):
    """'c0e3' -> (0, 3)."""
    c, e = key[1:].split("e")
    return int(c), int(e)


def ce_to_key(k):
    return "c%d_e%d" % (k[0], k[1])


def issue_targeted(run_dir, per_comp_editions, prot_rects=None, prot_cols=None):
    """Issue a small signed run with EXACTLY the requested (comp, edition) set.

    Unlike ``issued.py`` (same edition list for every comp), this builds a
    manifest holding only the entries the scenario needs, so a composition's
    edition set can be e.g. {0,1} while another holds only {0}.  Plates are
    real PNGs written via the same ``issue`` path.  Returns (manifest, spec).
    """
    from platedoc.content import DEFAULT_PROTECTED_RECTS, DEFAULT_PROTECTED_COLOURS
    prot_rects = list(DEFAULT_PROTECTED_RECTS if prot_rects is None else prot_rects)
    prot_cols = list(DEFAULT_PROTECTED_COLOURS if prot_cols is None else prot_cols)
    ensure_dir(run_dir)
    ensure_dir(os.path.join(run_dir, "plates"))
    entries = [{"comp": int(c), "edition": int(e),
                "title": "comp%d-edition%d" % (int(c), int(e))}
               for c, eds in per_comp_editions.items() for e in eds]
    built = layout.build_manifest(entries, PUBLISHER_SEED,
                                  protected_rects=prot_rects)
    save_json(os.path.join(run_dir, "edition_manifest.json"), built["manifest"])
    with open(os.path.join(run_dir, "edition_manifest.sig"), "w") as f:
        f.write(built["signature_hex"] + "\n")
    with open(os.path.join(run_dir, "publisher_pubkey.hex"), "w") as f:
        f.write(built["public_key_hex"] + "\n")
    save_json(os.path.join(run_dir, "layout_spec.json"),
              layout.layout_spec(prot_rects, prot_cols))
    for e in entries:
        issue.issue(os.path.join(run_dir, "plates"), e["comp"], e["edition"],
                    protected_rects=prot_rects, protected_colours=prot_cols)
    return built["manifest"], layout.layout_spec(prot_rects, prot_cols)


def load_or_issue(run_dir, issue_spec=None):
    """Ensure run_dir holds a signed run; return (manifest, spec, verified).

    If ``issue_spec`` (``{comp: [editions]}``) is given, (re)issue a targeted
    run.  Otherwise reuse an existing signed run, or issue a default one large
    enough for typical scenarios.
    """
    man_path = os.path.join(run_dir, "edition_manifest.json")
    spec_path = os.path.join(run_dir, "layout_spec.json")
    if issue_spec:
        man, spec = issue_targeted(run_dir, issue_spec)
        sig = open(os.path.join(run_dir, "edition_manifest.sig")).read().strip()
        return man, spec, layout.verify_manifest(man, sig)

    if os.path.exists(man_path) and os.path.exists(spec_path):
        man = load_json(man_path)
        spec = load_json(spec_path)
        sig = open(os.path.join(run_dir, "edition_manifest.sig")).read().strip()
        return man, spec, layout.verify_manifest(man, sig)

    ensure_dir(run_dir)
    issue.main(["--out", run_dir, "--comps", "0,1,2", "--editions", "0,1,2,3,4,5"])
    man = load_json(man_path)
    spec = load_json(spec_path)
    sig = open(os.path.join(run_dir, "edition_manifest.sig")).read().strip()
    return man, spec, layout.verify_manifest(man, sig)


def cut_bag_pieces(run_dir, man, spec, bag):
    """Cut the real pieces for one bag; return classify_bag result."""
    plates = {}
    imgs = []
    prot = [tuple(r) for r in spec.get("protected_rects",
                                       DEFAULT_PROTECTED_RECTS)]
    for p in bag["pieces"]:
        comp = int(p.get("comp", 0))
        ed = int(p.get("edition", 0))
        pk = (comp, ed)
        if pk not in plates:
            plates[pk] = read_png(os.path.join(
                run_dir, "plates", "plate_c%d_e%d.png" % (comp, ed)))
        plate = plates[pk]
        rot = int(p.get("rot", 0))
        sc = int(p.get("scale", 1))
        bits = int(p.get("bits", 8))
        if p["kind"] == "mark":
            imgs.append(samples.cut_mark_piece(plate, comp, ed, man, prot,
                                               rotation=rot, factor=sc,
                                               quant_bits=bits))
        elif p["kind"] == "open":
            imgs.append(samples.cut_open_piece(plate, comp, man, spec, prot,
                                               rotation=rot, factor=sc,
                                               quant_bits=bits))
        else:
            raise ValueError("unknown piece kind %r" % p["kind"])
    universe = packaging.all_keys(man)
    return packaging.classify_bag(imgs, man, spec, universe)


def build_batch(run_dir, man, spec, sb):
    bags = []
    evidence = {}
    for bag in sb["bags"]:
        bid = bag["id"]
        bags.append(bid)
        evidence[bid] = cut_bag_pieces(run_dir, man, spec, bag)
    # assemble confirmed / unsigned sheets
    confirmed = {}
    for sid, conf in (sb.get("confirmed") or {}).items():
        confirmed[sid] = {
            "valid": bool(conf.get("valid", False)),
            "counts": {key_to_ce(k): int(n) for k, n in conf["counts"].items()},
        }
    # attach the sheet id to every bag if the batch names one
    sheet_map = {}
    sid = sb.get("sheet")
    if sid:
        for bid in bags:
            sheet_map[bid] = sid
    # unsigned sheets are kept only for the report (never used as fact)
    unsigned = {}
    for usid, uconf in (sb.get("unsigned") or {}).items():
        unsigned[usid] = {k: int(n) for k, n in uconf.get("counts", {}).items()}
    batch = {
        "id": sb["id"], "bags": bags, "evidence": evidence,
        "sheet": sheet_map, "confirmed": confirmed,
        "borrowed": list(sb.get("borrowed", [])),
        "unsigned": list(unsigned),
    }
    return batch, unsigned


def serialise_batch(batch, unsigned, resolved):
    out = {
        "id": batch["id"],
        "bags": batch["bags"],
        "borrowed": batch.get("borrowed", []),
        "unsigned_sheets_ignored": unsigned,
        "status": resolved["status"],
        "reason": resolved["reason"],
        "n_admissible_packings": len(resolved["packings"]),
        "bag_evidence": {
            bid: {
                "allowed": sorted(ce_to_key(k) for k in batch["evidence"][bid]["allowed"]),
                "readable": batch["evidence"][bid]["readable"],
                "needs_sample": batch["evidence"][bid]["needs_sample"],
                "verdicts": batch["evidence"][bid]["verdicts"],
                "contradiction": batch["evidence"][bid].get("contradiction", False),
            } for bid in batch["bags"]
        },
    }
    return out


def jsonify(obj):
    """Recursively make tuple keys/values JSON-safe (keys -> c{e} strings)."""
    if isinstance(obj, dict):
        return {(ce_to_key(k) if isinstance(k, tuple) else str(k)): jsonify(v)
                for k, v in obj.items()}
    if isinstance(obj, tuple):
        return ce_to_key(obj)
    if isinstance(obj, list):
        return [jsonify(v) for v in obj]
    return obj


def main(argv=None):
    ap = argparse.ArgumentParser(description="封运装袋核算入口")
    ap.add_argument("--run", default="out/bagging_run")
    ap.add_argument("--scenario", required=True)
    ap.add_argument("--out", default="out/bagging_review")
    args = ap.parse_args(argv)

    scen = load_json(args.scenario)
    issue_spec = scen.get("issue")
    if issue_spec:
        issue_spec = {str(c): [int(e) for e in eds]
                      for c, eds in issue_spec.items()}
    man, spec, verified = load_or_issue(args.run, issue_spec)
    if not verified:
        print("WARNING: edition manifest signature did NOT verify")
    order = {key_to_ce(k): int(v) for k, v in scen["order"].items()
             if int(v) > 0}
    seq = scen.get("seq")
    unavailable = scen.get("unavailable")

    resolved = []
    reported = []
    for sb in scen["batches"]:
        batch, unsigned = build_batch(args.run, man, spec, sb)
        rb = packaging.resolve_batch(batch)
        resolved.append(rb)
        reported.append(serialise_batch(batch, unsigned, rb))

    plan = packaging.plan_order(resolved, order,
                                seq={"bag": seq} if seq else None,
                                unavailable=unavailable)

    out = ensure_dir(args.out)
    report = {
        "format": "platedoc-bagging-report-v1",
        "run": args.run,
        "manifest_signature_valid": verified,
        "order": {ce_to_key(k): v for k, v in order.items()},
        "sequence": seq,
        "unavailable": unavailable,
        "batches": reported,
        "plan": plan,
    }
    report = jsonify(report)
    save_json(os.path.join(out, "bagging_report.json"), report)

    print("封运装袋核算完成 / bagging review complete")
    print("  batches:", len(reported), "| sig-valid:", verified)
    for rep, rb in zip(reported, resolved):
        evid = ", ".join("%s=%s" % (bid, rep["bag_evidence"][bid]["allowed"])
                         for bid in rep["bags"])
        print("  batch %s: %s (%d packings)  bags[%s]"
              % (rep["id"], rep["status"], rep["n_admissible_packings"], evid))
        if rep["unsigned_sheets_ignored"]:
            print("    unsigned sheets IGNORED as fact: %s"
                  % rep["unsigned_sheets_ignored"])
    print("  plan:", plan["mode"], "| feasible:", plan["feasible"])
    if plan["feasible"]:
        print("    pick bags:", plan["picked"])
        if plan.get("receipt"):
            print("    earliest receipt group:", plan["receipt"]["bag_numbers"])
    else:
        print("    reason:", plan["reason"])
        for g in plan["groups"]:
            print("    group:", g)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    raise SystemExit(main())
