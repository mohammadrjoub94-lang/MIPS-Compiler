#!/usr/bin/env python3
"""Correctness tests.

For every tests/sampleN.txt and every configuration (baseline, each flag
alone, and all flags together) the generated .asm is run in the bundled
simulator and its output compared with a reference interpreter that executes
the AST directly. Then every program in tests/errors/ must fail with the
expected error kind, line and message.

    python tests/run_tests.py
"""

import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from ast_nodes import (ArrayAccess, ArrayAssign, ArrayDecl, Assign, BinOp, Const,  # noqa: E402
                       ExprStmt, For, FuncCall, If, Print, Return, Ternary, Var,
                       VarDecl, While)
from compiler import compile_source  # noqa: E402
from errors import CompileError  # noqa: E402
from mips_sim import run  # noqa: E402
from optimizations import PASSES  # noqa: E402
from optimizations.ast_utils import wrap32  # noqa: E402
from parser import parse  # noqa: E402
from semantic import analyze  # noqa: E402

ALL = "cp,copy,cf,alg,uce,dce,sr,isel,ldst,jump,peep"


# ------------------------------------------------------ reference interpreter
class Returned(Exception):
    def __init__(self, value):
        self.value = value


class Interpreter:
    """Executes the AST directly. Function locals are static, like the
    generated code (each function keeps one storage area)."""

    def __init__(self, program):
        self.functions = {f.name: f for f in program.functions}
        self.storage = {f.name: {} for f in program.functions}
        self.program = program
        self.out = []

    def run(self):
        self.block(self.program.body, {})
        return "".join(self.out)

    def block(self, stmts, env):
        for s in stmts:
            self.stmt(s, env)

    def stmt(self, s, env):
        if isinstance(s, VarDecl):
            env.setdefault(s.name, 0)
            if s.init is not None:
                env[s.name] = self.expr(s.init, env)
        elif isinstance(s, ArrayDecl):
            env.setdefault(s.name, [0] * s.size)
        elif isinstance(s, Assign):
            env[s.name] = self.expr(s.value, env)
        elif isinstance(s, ArrayAssign):
            i = self.expr(s.index, env)
            env[s.name][i] = self.expr(s.value, env)
        elif isinstance(s, Print):
            self.out.append(f"{self.expr(s.value, env)}\n")
        elif isinstance(s, ExprStmt):
            self.expr(s.expr, env)
        elif isinstance(s, Return):
            raise Returned(self.expr(s.value, env))
        elif isinstance(s, If):
            self.block(s.then_body if self.cond(s.cond, env) else s.else_body, env)
        elif isinstance(s, While):
            while self.cond(s.cond, env):
                self.block(s.body, env)
        elif isinstance(s, For):
            if s.init:
                self.stmt(s.init, env)
            while self.cond(s.cond, env):
                self.block(s.body, env)
                if s.update:
                    self.stmt(s.update, env)

    def cond(self, c, env):
        a, b = self.expr(c.left, env), self.expr(c.right, env)
        return {"<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b,
                "==": a == b, "!=": a != b}[c.op]

    def expr(self, e, env):
        if isinstance(e, Const):
            return e.value
        if isinstance(e, Var):
            return env.get(e.name, 0)
        if isinstance(e, ArrayAccess):
            return env[e.name][self.expr(e.index, env)]
        if isinstance(e, BinOp):
            a, b = self.expr(e.left, env), self.expr(e.right, env)
            return wrap32(a + b if e.op == "+" else a - b if e.op == "-" else a * b)
        if isinstance(e, Ternary):
            return self.expr(e.then_expr if self.cond(e.cond, env) else e.else_expr, env)
        if isinstance(e, FuncCall):
            fn = self.functions[e.name]
            args = [self.expr(a, env) for a in e.args]
            local = self.storage[fn.name]
            local.update(zip(fn.params, args))
            try:
                self.block(fn.body, local)
            except Returned as r:
                return r.value
            return 0
        raise TypeError(e)


def reference_output(source):
    return Interpreter(analyze(parse(source))).run()


# ----------------------------------------------------------------- the tests
def check_samples():
    failures = 0
    configs = ["none"] + list(PASSES) + [ALL]
    for path in sorted(glob.glob(os.path.join(ROOT, "tests", "sample*.txt")),
                       key=lambda p: int("".join(c for c in os.path.basename(p) if c.isdigit()))):
        name = os.path.basename(path)
        with open(path, encoding="utf-8") as f:
            source = f.read()
        expected = reference_output(source)
        bad = []
        for cfg in configs:
            flags = [] if cfg == "none" else cfg.split(",")
            try:
                asm, _ = compile_source(source, flags)
                got = run(asm).output
            except Exception as e:  # report and keep going
                got = f"<{type(e).__name__}: {e}>"
            if got != expected:
                bad.append((cfg, got))
        status = "ok" if not bad else "FAIL"
        print(f"{status:4} {name:<14} {len(configs)} configurations")
        for cfg, got in bad:
            failures += 1
            print(f"     --opt {cfg}: expected {expected!r} got {got!r}")
    return failures


def check_errors():
    failures = 0
    folder = os.path.join(ROOT, "tests", "errors")
    with open(os.path.join(folder, "expected.txt"), encoding="utf-8") as f:
        rows = [l.split(None, 3) for l in f if l.strip() and not l.startswith("#")]
    for fname, line, kind, fragment in rows:
        fragment = fragment.strip()
        with open(os.path.join(folder, fname), encoding="utf-8") as f:
            source = f.read()
        try:
            compile_source(source)
            problem = "compiled without error"
        except CompileError as e:
            problem = None
            if e.line != int(line) or e.kind != kind or fragment not in e.message:
                problem = f"got {e}"
        print(f"{'ok' if not problem else 'FAIL':4} errors/{fname}"
              + (f": expected {kind} line {line} '{fragment}', {problem}" if problem else ""))
        failures += bool(problem)
    return failures


if __name__ == "__main__":
    total = check_samples() + check_errors()
    print("\nall tests passed" if not total else f"\n{total} failure(s)")
    sys.exit(1 if total else 0)
