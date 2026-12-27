#!/usr/bin/env python3
"""Performance evaluation (Part 3).

For every test program it compiles the baseline (--opt none) and each
optimization alone, then reports:

  * instructions in the .asm  (instruction lines only: no labels, directives,
    comments or blank lines) and
        Reduction (%) = (Baseline_lines - Optimized_lines) / Baseline_lines * 100
  * correctness: the optimized program must print exactly what the baseline
    prints. Checked with MARS when --mars is given, otherwise with the bundled
    simulator (mips_sim.py);
  * dynamic counts from the simulator: executed instructions and executed
    lw/sw (gains a line count can miss, e.g. inside loops);
  * the owner's metrics reported by each pass.

    python evaluate.py                                  # all tests, all flags
    python evaluate.py --flags cf,peep,dce              # the group's flags only
    python evaluate.py --flags cp,cp+cf,copy+dce        # '+' combines passes in one row
    python evaluate.py --write                          # also save sampleN_output*.asm
    python evaluate.py --mars Mars.jar                  # verify with MARS too
    python evaluate.py --md results.md                  # save the tables as Markdown
"""

import argparse
import glob
import os
import re
import subprocess
import sys

from compiler import compile_source, count_instructions, parse_flags
from mips_sim import SimError, run
from optimizations import PASSES

ROOT = os.path.dirname(os.path.abspath(__file__))


def sample_key(path):
    m = re.search(r"(\d+)", os.path.basename(path))
    return int(m.group(1)) if m else 0


def run_mars(jar, asm_path):
    """Program output printed by MARS, or an error string."""
    try:
        p = subprocess.run(["java", "-jar", jar, "nc", asm_path],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return f"<MARS failed: {e}>"
    return p.stdout


def simulate(asm):
    try:
        return run(asm)
    except SimError as e:
        return str(e)


def evaluate_sample(path, flags, out_dir, mars):
    name = os.path.splitext(os.path.basename(path))[0]
    with open(path, encoding="utf-8") as f:
        source = f.read()
    rows = []
    base_lines = base_out = None
    for flag in ["none"] + flags:
        asm, passes = compile_source(source, [] if flag == "none" else flag.split("+"))
        lines = count_instructions(asm)
        asm_path = None
        if out_dir:
            suffix = "" if flag == "none" else "_" + flag.replace("+", "-")
            asm_path = os.path.join(out_dir, f"{name}_output{suffix}.asm")
            with open(asm_path, "w", encoding="utf-8") as f:
                f.write(asm)
        sim = simulate(asm)
        output = sim.output if not isinstance(sim, str) else f"<{sim}>"
        if mars:
            if asm_path is None:
                asm_path = os.path.join(out_dir or ROOT, f".eval_{name}_{flag}.asm")
                with open(asm_path, "w", encoding="utf-8") as f:
                    f.write(asm)
            output = run_mars(mars, asm_path)
        if flag == "none":
            base_lines, base_out = lines, output
        reduction = (base_lines - lines) / base_lines * 100 if base_lines else 0.0
        metrics = {}
        for p in passes:
            metrics.update({k: v for k, v in p.metrics.items() if v})
        rows.append({
            "config": "Baseline" if flag == "none" else flag,
            "lines": lines,
            "reduction": reduction,
            "correct": output == base_out and not output.startswith("<"),
            "executed": getattr(sim, "executed", None),
            "basic": getattr(sim, "basic", None),
            "memops": (sim.loads + sim.stores) if not isinstance(sim, str) else None,
            "metrics": metrics,
        })
    return name, rows


def table(rows):
    head = ["Configuration", "Instructions in .asm", "Reduction vs baseline (%)",
            "Same output", "Executed", "Basic (~MARS ic)", "lw+sw executed", "Owner's metrics"]
    body = []
    for r in rows:
        body.append([r["config"], str(r["lines"]), f"{r['reduction']:.2f}",
                     "yes" if r["correct"] else "NO",
                     str(r["executed"]), str(r["basic"]), str(r["memops"]),
                     ", ".join(f"{k}={v}" for k, v in r["metrics"].items()) or "-"])
    return head, body


def render_text(head, body):
    widths = [max(len(x) for x in col) for col in zip(head, *body)]
    fmt = lambda row: "  ".join(c.ljust(w) for c, w in zip(row, widths))
    return "\n".join([fmt(head), fmt(["-" * w for w in widths])] + [fmt(r) for r in body])


def render_md(head, body):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in body])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare the baseline with each optimization.")
    ap.add_argument("--tests", default=os.path.join(ROOT, "tests"), help="folder with sampleN.txt")
    ap.add_argument("--flags", default=",".join(PASSES), help="comma-separated flags to evaluate")
    ap.add_argument("--write", action="store_true",
                    help="save sampleN_output.asm and sampleN_output_<flag>.asm")
    ap.add_argument("--out", default=None, help="folder for --write (default: tests/outputs)")
    ap.add_argument("--mars", metavar="Mars.jar", help="also verify outputs with MARS (needs Java)")
    ap.add_argument("--md", metavar="FILE", help="write the tables as Markdown")
    args = ap.parse_args(argv)

    flags = [f for f in args.flags.split(",") if f.strip()]
    try:
        for f in flags:
            parse_flags(",".join(f.split("+")))    # validates every pass name
    except ValueError as e:
        ap.error(str(e))
    out_dir = None
    if args.write or args.mars:
        out_dir = args.out or os.path.join(args.tests, "outputs")
        os.makedirs(out_dir, exist_ok=True)

    samples = sorted(glob.glob(os.path.join(args.tests, "sample*.txt")), key=sample_key)
    if not samples:
        print(f"no sample*.txt found in {args.tests}", file=sys.stderr)
        return 1

    md, totals, all_ok = [], {}, True
    checker = "MARS" if args.mars else "bundled simulator"
    print(f"Correctness checked with: {checker}\n")
    for path in samples:
        name, rows = evaluate_sample(path, flags, out_dir, args.mars)
        head, body = table(rows)
        print(f"== {name}")
        print(render_text(head, body) + "\n")
        md.append(f"### {name}\n\n{render_md(head, body)}\n")
        for r in rows:
            t = totals.setdefault(r["config"], [0, 0, 0, True])
            t[0] += r["lines"]
            t[1] += r["executed"] or 0
            t[2] += r["memops"] or 0
            t[3] &= r["correct"]
            all_ok &= r["correct"]

    base_lines, base_exec, base_mem = totals["Baseline"][:3]
    pct = lambda base, v: f"{(base - v) / base * 100:.2f}" if base else "-"
    head = ["Configuration", "Total instructions", "Reduction (%)", "Total executed",
            "Executed reduction (%)", "Total lw+sw executed", "All outputs identical"]
    body = [[cfg, str(l), pct(base_lines, l), str(e), pct(base_exec, e), str(m),
             "yes" if ok else "NO"] for cfg, (l, e, m, ok) in totals.items()]
    print("== Summary over all test programs")
    print(render_text(head, body))
    md.append(f"### Summary over all test programs\n\n{render_md(head, body)}\n")

    if args.md:
        with open(args.md, "w", encoding="utf-8") as f:
            f.write(f"# Evaluation results\n\nCorrectness checked with: {checker}\n\n" + "\n".join(md))
        print(f"\nMarkdown written to {args.md}")
    if out_dir and args.write:
        print(f"Assembly files written to {out_dir}")
    if not all_ok:
        print("\nWARNING: some optimized programs do not print the same output as the baseline",
              file=sys.stderr)
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
