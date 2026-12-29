"""Dead code elimination, limited form (AST).

Removes assignments whose value can never be used, without any analysis
across branches or loops. A variable counts as read when it appears in an
expression, a condition, an array index, a print or a return.

Case 1 - never read: a variable (or array) that is assigned but never read
anywhere in its scope loses all its assignments. Reads that only feed the
variable's own assignments (`t = t + 1;`) do not count, because that value
can still never escape (unless the right-hand side passes it to a call). A declaration nobody refers to any more is dropped.

Case 2 - overwritten: `x = e1;` followed later in the same straight-line run
of simple statements by `x = e2;`, with no read of x in between (including
inside e2), is removed.

Safety: an assignment whose right-hand side contains a function call is never
removed (the call may print).
"""

from ast_nodes import (ArrayAssign, ArrayDecl, Assign, ExprStmt, For, If, Print,
                       VarDecl, While, has_call)
from optimizations.ast_utils import expr_reads, stmt_reads
from optimizations.base import OptimizationPass

SIMPLE = (Assign, ArrayAssign, VarDecl, ArrayDecl, Print, ExprStmt)


def assigned_value(s):
    """(name, value) if `s` assigns a scalar, else (None, None)."""
    if isinstance(s, Assign):
        return s.name, s.value
    if isinstance(s, VarDecl) and s.init is not None:
        return s.name, s.init
    return None, None


class DeadCodeElimination(OptimizationPass):
    flag = "dce"
    title = "Dead code elimination (limited)"
    stage = "ast"

    def __init__(self):
        super().__init__()
        self.metrics = {"never_read_assignments_removed": 0,
                        "overwritten_assignments_removed": 0,
                        "declarations_removed": 0}

    # --------------------------------------------------------------- reads
    @staticmethod
    def reads_except_self(expr, name):
        """A read that only feeds the variable's own assignment does not make
        it live -- unless a call is involved (the value could escape)."""
        reads = expr_reads(expr)
        return reads if has_call(expr) else reads - {name}

    def collect(self, stmts, reads, writes):
        for s in stmts:
            if isinstance(s, (Assign, VarDecl)):
                name, value = assigned_value(s)
                if value is not None:
                    reads |= self.reads_except_self(value, s.name)
                    writes.add(s.name)
            elif isinstance(s, ArrayAssign):
                reads |= self.reads_except_self(s.index, s.name)
                reads |= self.reads_except_self(s.value, s.name)
                writes.add(s.name)
            elif isinstance(s, If):
                reads |= stmt_reads(s)
                self.collect(s.then_body, reads, writes)
                self.collect(s.else_body, reads, writes)
            elif isinstance(s, While):
                reads |= stmt_reads(s)
                self.collect(s.body, reads, writes)
            elif isinstance(s, For):
                reads |= stmt_reads(s)
                self.collect([x for x in (s.init, s.update) if x], reads, writes)
                self.collect(s.body, reads, writes)
            else:
                reads |= stmt_reads(s)

    # -------------------------------------------------------------- case 1
    def is_dead_write(self, s, reads):
        if isinstance(s, (Assign, VarDecl)):
            name, value = assigned_value(s)
            return value is not None and name not in reads and not has_call(value)
        if isinstance(s, ArrayAssign):
            return s.name not in reads and not has_call(s.index) and not has_call(s.value)
        return False

    def drop_unread(self, stmts, reads):
        out = []
        for s in stmts:
            if self.is_dead_write(s, reads):
                self.count("never_read_assignments_removed")
                if isinstance(s, VarDecl):
                    out.append(VarDecl(s.name, None, s.line))
                continue
            if isinstance(s, If):
                s.then_body = self.drop_unread(s.then_body, reads)
                s.else_body = self.drop_unread(s.else_body, reads)
            elif isinstance(s, While):
                s.body = self.drop_unread(s.body, reads)
            elif isinstance(s, For):
                if s.init is not None and self.is_dead_write(s.init, reads):
                    self.count("never_read_assignments_removed")
                    s.init = VarDecl(s.init.name, None, s.init.line) if isinstance(s.init, VarDecl) else None
                if s.update is not None and self.is_dead_write(s.update, reads):
                    self.count("never_read_assignments_removed")
                    s.update = None
                s.body = self.drop_unread(s.body, reads)
            out.append(s)
        return out

    def drop_unused_decls(self, stmts, used):
        out = []
        for s in stmts:
            if isinstance(s, (VarDecl, ArrayDecl)) and s.name not in used and \
                    not (isinstance(s, VarDecl) and s.init is not None):
                self.count("declarations_removed")
                continue
            if isinstance(s, If):
                s.then_body = self.drop_unused_decls(s.then_body, used)
                s.else_body = self.drop_unused_decls(s.else_body, used)
            elif isinstance(s, While):
                s.body = self.drop_unused_decls(s.body, used)
            elif isinstance(s, For):
                if isinstance(s.init, VarDecl) and s.init.init is None and s.init.name not in used:
                    self.count("declarations_removed")
                    s.init = None
                s.body = self.drop_unused_decls(s.body, used)
            out.append(s)
        return out

    # -------------------------------------------------------------- case 2
    def drop_overwritten(self, stmts):
        dead = set()
        for i, s in enumerate(stmts):
            name, value = assigned_value(s)
            if value is None or has_call(value):
                continue
            for t in stmts[i + 1:]:
                if not isinstance(t, SIMPLE) or name in stmt_reads(t):
                    break
                if assigned_value(t)[0] == name:
                    dead.add(i)
                    break
        out = []
        for i, s in enumerate(stmts):
            if i in dead:
                self.count("overwritten_assignments_removed")
                if isinstance(s, VarDecl):
                    out.append(VarDecl(s.name, None, s.line))
                continue
            if isinstance(s, If):
                s.then_body = self.drop_overwritten(s.then_body)
                s.else_body = self.drop_overwritten(s.else_body)
            elif isinstance(s, (While, For)):
                s.body = self.drop_overwritten(s.body)
            out.append(s)
        return out

    # ----------------------------------------------------------------- run
    def optimize_scope(self, body, params=()):
        while True:
            before = sum(self.metrics.values())
            reads, writes = set(), set()
            self.collect(body, reads, writes)
            body = self.drop_unread(body, reads)
            body = self.drop_overwritten(body)
            reads, writes = set(), set()
            self.collect(body, reads, writes)
            body = self.drop_unused_decls(body, reads | writes | set(params))
            if sum(self.metrics.values()) == before:
                return body

    def run(self, program):
        program.body = self.optimize_scope(program.body)
        for fn in program.functions:
            fn.body = self.optimize_scope(fn.body, fn.params)
        return program
