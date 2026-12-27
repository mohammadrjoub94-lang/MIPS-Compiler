"""Copy propagation (AST).

After a copy `b = a;`, later reads of `b` are replaced by `a` until either `a`
or `b` is reassigned. The copy itself is left in place (dce may remove it):

    b = a;             b = a;
    c = b + 1;   ->    c = a + 1;

Uses the same straight-line region rules as local constant propagation (cp):
facts do not flow into branch bodies, into loops, or past an if/loop.
"""

from ast_nodes import Assign, For, If, Var, VarDecl, While
from optimizations.ast_utils import map_expr, map_stmt_exprs, scopes
from optimizations.base import OptimizationPass


class CopyPropagation(OptimizationPass):
    flag = "copy"
    title = "Copy propagation"
    stage = "ast"

    def __init__(self):
        super().__init__()
        self.metrics = {"uses_replaced": 0, "copies_found": 0}

    def substitute(self, env):
        def replace(e):
            if isinstance(e, Var) and e.name in env:
                self.count("uses_replaced")
                return Var(env[e.name], e.line)
            return e
        return lambda e: map_expr(e, replace)

    def region(self, stmts):
        env = {}                                   # copy -> original
        for s in stmts:
            if isinstance(s, If):
                map_stmt_exprs(s, self.substitute(env))
                self.region(s.then_body)
                self.region(s.else_body)
                env.clear()
            elif isinstance(s, While):
                self.region(s.body)
                env.clear()
            elif isinstance(s, For):
                if s.init is not None:
                    self.simple(s.init, env)
                env.clear()
                self.region(s.body + ([s.update] if s.update else []))
            else:
                self.simple(s, env)

    def simple(self, s, env):
        map_stmt_exprs(s, self.substitute(env))
        if isinstance(s, (Assign, VarDecl)):
            target = s.name
            value = s.value if isinstance(s, Assign) else s.init
            for k in [k for k, v in env.items() if k == target or v == target]:
                del env[k]                         # target changed: kill facts
            if isinstance(value, Var) and value.name != target:
                env[target] = value.name
                self.count("copies_found")

    def run(self, program):
        for body in scopes(program):
            self.region(body)
        return program
