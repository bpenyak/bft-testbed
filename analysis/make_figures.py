#!/usr/bin/env python3
"""Write figure data for paper 4 from processed campaign records.

The plotted points come from summary.json, unified.json and the published
macros in numbers.tex. The script checks that the geometric means and the
certified sizes match the macros before it writes a data file.
"""
import json
import math
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIG = ROOT / "figures"
NUM = (ROOT / "numbers.tex").read_text(encoding="utf-8")


def macro(name):
    m = re.search(r"\\newcommand\{\\%s\}\{([^}]*)\}" % name, NUM)
    if not m:
        raise SystemExit("missing macro " + name)
    return m.group(1).replace(r"\,", "").replace(r"\%", "").replace("{,}", "")


def macro_num(name):
    return float(macro(name).replace(",", ""))


def geo(xs):
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def write(name, header, rows):
    FIG.mkdir(exist_ok=True)
    path = FIG / name
    lines = [header]
    for row in rows:
        lines.append(" ".join(str(v) for v in row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main():
    summary = json.loads((ROOT / "data/processed/summary.json").read_text(encoding="utf-8"))
    runs = summary["e1"]["runs"]
    published = {
        4: "resTPSmaxNfour",
        5: "resTPSmaxNfive",
        6: "resTPSmaxNsix",
        8: "resTPSmaxNeight",
        10: "resTPSmaxNten",
    }
    run_rows = []
    mean_rows = []
    for n_s, xs in runs.items():
        n = int(n_s)
        g = geo(xs)
        if round(g) != int(macro_num(published[n])):
            raise SystemExit("E1 mean mismatch at n=%s: %s" % (n, g))
        mean_rows.append((n, "%.1f" % g))
        for x in xs:
            run_rows.append((n, "%.2f" % x))
    write("e1_runs.dat", "n tps", run_rows)
    write("e1_means.dat", "n tps", mean_rows)

    lr = float(summary["e1"]["fit_d2"]["L_r"])
    if round(lr) != int(macro_num("resLr")):
        raise SystemExit("L_r mismatch: %s" % lr)
    if round(summary["e1"]["fit_d1"]["B_lcb"]) != int(macro_num("resBoneLCB")):
        raise SystemExit("B1 mismatch")
    if round(summary["e1"]["fit_d2"]["B_lcb"]) != int(macro_num("resBtwoLCB")):
        raise SystemExit("B2 mismatch")

    write(
        "bounds.dat",
        "label value",
        [
            ("demand", int(macro_num("resUniLoadEl"))),
            ("Lr", int(macro_num("resLr"))),
            ("B1", int(macro_num("resBoneLCB"))),
            ("B2", int(macro_num("resBtwoLCB"))),
        ],
    )

    nr = 10
    lr_pub = macro_num("resLr")
    demands = [
        ("resUniLoadA", "resUniNcapADOne", "resUniNcapADTwo"),
        ("resUniLoadB", "resUniNcapBDOne", "resUniNcapBDTwo"),
        ("resUniLoadC", "resUniNcapCDOne", "resUniNcapCDTwo"),
        ("resUniLoadEl", "resUniNcapElDOne", "resUniNcapElDTwo"),
    ]
    ncap_rows = []
    for load, d1, d2 in demands:
        md = macro_num(load)
        for deg, key in ((1, d1), (2, d2)):
            ncap = math.floor(nr * (lr_pub / md) ** (1 / deg))
            if ncap != int(macro_num(key)):
                raise SystemExit("n_cap mismatch %s d=%s: %s" % (load, deg, ncap))
            ncap_rows.append((int(md), deg, ncap))
    write("ncap.dat", "demand deg ncap", ncap_rows)
    write("ncap_d1.dat", "demand ncap", [(d, n) for d, deg, n in ncap_rows if deg == 1])
    write("ncap_d2.dat", "demand ncap", [(d, n) for d, deg, n in ncap_rows if deg == 2])
    write("lr_line.dat", "n tps", [(3.4, int(macro_num("resLr"))), (10.6, int(macro_num("resLr")))])
    write("kappa_line.dat", "demand ncap", [(120, int(macro_num("resUniKappa"))), (2600, int(macro_num("resUniKappa")))])

    unified = json.loads((ROOT / "data/processed/unified.json").read_text(encoding="utf-8"))
    lat_rows = []
    for row in unified["latency_rows"]:
        lat_rows.append((row["pattern"], "%.3f" % row["pred"], "%.3f" % row["meas"]))
    if len(lat_rows) != int(macro_num("resUniLatRuns")):
        raise SystemExit("latency row count mismatch")
    write("latency.dat", "pattern pred meas", lat_rows)
    for pattern in ("plain", "fhf", "adj2", "adj3"):
        write(
            "latency_%s.dat" % pattern,
            "pred meas",
            [(pred, meas) for pat, pred, meas in lat_rows if pat == pattern],
        )

    write(
        "resilience.dat",
        "arm R p95",
        [
            ("static", int(macro_num("resUniRStatic")), macro_num("resSAStaticKOneP")),
            ("tau014", int(macro_num("resUniRTauFourteen")), macro_num("resSATauFourteenKOneP")),
            ("tau009", int(macro_num("resUniRTauNine")), macro_num("resSATauNineKOneP")),
        ],
    )
    write(
        "e10.dat",
        "idx R",
        [
            (1, int(macro_num("resAdvFlapTwentyStaticR"))),
            (2, int(macro_num("resAdvFlapTwentyR"))),
            (3, int(macro_num("resAdvFlapSixtyR"))),
            (4, int(macro_num("resAdvFlapLongR"))),
            (5, int(macro_num("resAdvAdjacentStaticR"))),
            (6, int(macro_num("resAdvAdjacentR"))),
            (7, int(macro_num("resAdvExhaustR"))),
        ],
    )
    print("figures written to", FIG)


if __name__ == "__main__":
    main()
