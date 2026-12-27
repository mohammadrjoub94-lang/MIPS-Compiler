"""Unreachable code elimination (AST).

Removes code that can never run:
  * `if` whose comparison has two constant operands: only the taken branch is
    kept (inlined), e.g. `if (3 > 5) { x = 1; }` disappears;
  * `while` / `for` whose condition is constantly false: the body is dropped
    (a `for` keeps its init, which still runs once);
  * statements after a `return`, or after an `if` whose both branches return.

Safety: only code that no execution can reach is removed. Scopes are flat, so
declarations inside removed code are kept (without initializer) in case later
code still names the variable.
"""

from ast_nodes import For, If, Return, While
from optimizations.ast_utils import count_stmts, declarations_in, eval_cond, is_const_cond
from optimizations.base import OptimizationPass


def terminates(stmts):
    """True if every path through `stmts` ends in a return."""
    if not stmts:
        return False
    last = stmts[-1]
    if isinstance(last, Return):
        return True
    return isinstance(last, If) and terminates(last.then_body) and terminates(last.else_body)


class UnreachableCodeElimination(OptimizationPass):
    flag = "uce"
    title = "Unreachable code elimination"
    stage = "ast"

    def __init__(self):
        super().__init__()
        self.metrics = {"branches_resolved": 0, "loops_removed": 0, "statements_removed": 0}

    def removed(self, stmts):
        self.count("statements_removed", count_stmts(stmts))
        return declarations_in(stmts)

    def block(self, stmts):
        out = []
        for i, s in enumerate(stmts):
            if isinstance(s, If):
                if is_const_cond(s.cond):
                    self.count("branches_resolved")
                    taken, dropped = (s.then_body, s.else_body) if eval_cond(s.cond) else (s.else_body, s.then_body)
                    out += self.removed(dropped)
                    self.count("statements_removed")           # the if itself
                    out += self.block(taken)
                else:
                    s.then_body = self.block(s.then_body)
                    s.else_body = self.block(s.else_body)
                    out.append(s)
            elif isinstance(s, While) and is_const_cond(s.cond) and not eval_cond(s.cond):
                self.count("loops_removed")
                out += self.removed([s])
            elif isinstance(s, For) and is_const_cond(s.cond) and not eval_cond(s.cond):
                self.count("loops_removed")
                self.count("statements_removed")               # the loop itself
                out += self.removed(s.body)
                if s.init is not None:
                    out.append(s.init)                         # init still runs once
            else:
                if isinstance(s, (While, For)):
                    s.body = self.block(s.body)
                out.append(s)
            if terminates(out):
                out += self.removed(stmts[i + 1:])
                break
        return out

    def run(self, program):
        program.body = self.block(program.body)
        for fn in program.functions:
            fn.body = self.block(fn.body)
        return program
