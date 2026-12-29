"""Semantic analysis.

Rules (documented in README.md):
  * every variable is declared before it is used, once per scope;
  * scopes are flat: the main program is one scope, each function is one scope
    (its parameters + every local it declares). Functions do not see the
    main program's variables;
  * scalars are used without an index, arrays always with one;
  * calls name a defined function with the right number of arguments
    (at most 4), and only the main program may call (one-level calls);
  * comparisons appear only as conditions of if / while / for / ?: ;
  * `return` appears only inside a function.
"""

from ast_nodes import (ARITH_OPS, ArrayAccess, ArrayAssign, ArrayDecl, Assign, BinOp,
                       Const, ExprStmt, For, FuncCall, If, Print, REL_OPS, Return,
                       Ternary, Var, VarDecl, While)
from errors import CompileError

MAX_PARAMS = 4


def err(message, line):
    raise CompileError("Semantic", message, line)


class Scope:
    def __init__(self, function=None):
        self.function = function   # FunctionDef or None for main
        self.symbols = {}          # name -> ("scalar", None) | ("array", size)

    def declare(self, name, kind, size, line):
        if name in self.symbols:
            err(f"'{name}' is already declared in this scope", line)
        self.symbols[name] = (kind, size)


class SemanticAnalyzer:
    def __init__(self, program):
        self.program = program
        self.functions = {}

    def check(self):
        for fn in self.program.functions:
            if fn.name in self.functions:
                err(f"function '{fn.name}' is already defined", fn.line)
            if fn.name == "main":
                err("'main' is reserved: top-level statements form the main program", fn.line)
            if len(fn.params) > MAX_PARAMS:
                err(f"function '{fn.name}' has {len(fn.params)} parameters; at most {MAX_PARAMS} are supported", fn.line)
            self.functions[fn.name] = fn
        for fn in self.program.functions:
            scope = Scope(fn)
            for p in fn.params:
                scope.declare(p, "scalar", None, fn.line)
            self.block(fn.body, scope)
        self.block(self.program.body, Scope())
        return self.program

    # ------------------------------------------------------------ statements
    def block(self, stmts, scope):
        for s in stmts:
            self.stmt(s, scope)

    def stmt(self, s, scope):
        if isinstance(s, VarDecl):
            if s.init is not None:
                self.expr(s.init, scope)
            scope.declare(s.name, "scalar", None, s.line)
        elif isinstance(s, ArrayDecl):
            if s.size <= 0:
                err(f"array '{s.name}' must have a positive size", s.line)
            scope.declare(s.name, "array", s.size, s.line)
        elif isinstance(s, Assign):
            self.lookup(s.name, "scalar", scope, s.line)
            self.expr(s.value, scope)
        elif isinstance(s, ArrayAssign):
            size = self.lookup(s.name, "array", scope, s.line)
            self.index(s.index, size, s.name, scope)
            self.expr(s.value, scope)
        elif isinstance(s, If):
            self.cond(s.cond, scope)
            self.block(s.then_body, scope)
            self.block(s.else_body, scope)
        elif isinstance(s, While):
            self.cond(s.cond, scope)
            self.block(s.body, scope)
        elif isinstance(s, For):
            if s.init is not None:
                self.stmt(s.init, scope)
            self.cond(s.cond, scope)
            if s.update is not None:
                self.stmt(s.update, scope)
            self.block(s.body, scope)
        elif isinstance(s, Return):
            if scope.function is None:
                err("'return' is only allowed inside a function", s.line)
            self.expr(s.value, scope)
        elif isinstance(s, Print):
            self.expr(s.value, scope)
        elif isinstance(s, ExprStmt):
            self.expr(s.expr, scope)
        else:  # pragma: no cover - parser never builds anything else
            err(f"unknown statement {type(s).__name__}", getattr(s, "line", 0))

    # ----------------------------------------------------------- expressions
    def lookup(self, name, wanted, scope, line):
        if name not in scope.symbols:
            where = f" in function '{scope.function.name}'" if scope.function else ""
            err(f"variable '{name}' is not declared{where}", line)
        kind, size = scope.symbols[name]
        if kind != wanted:
            if kind == "array":
                err(f"array '{name}' used without an index", line)
            err(f"'{name}' is not an array and cannot be indexed", line)
        return size

    def index(self, index, size, name, scope):
        self.expr(index, scope)
        if isinstance(index, Const) and not 0 <= index.value < size:
            err(f"index {index.value} is out of bounds for array '{name}' of size {size}", index.line)

    def cond(self, c, scope):
        if not (isinstance(c, BinOp) and c.op in REL_OPS):
            err("condition must be a comparison (<, >, <=, >=, ==, !=)", getattr(c, "line", 0))
        self.expr(c.left, scope)
        self.expr(c.right, scope)

    def expr(self, e, scope):
        if isinstance(e, Const):
            return
        if isinstance(e, Var):
            self.lookup(e.name, "scalar", scope, e.line)
        elif isinstance(e, ArrayAccess):
            size = self.lookup(e.name, "array", scope, e.line)
            self.index(e.index, size, e.name, scope)
        elif isinstance(e, BinOp):
            if e.op not in ARITH_OPS:
                err(f"comparison '{e.op}' can only be used as a condition", e.line)
            self.expr(e.left, scope)
            self.expr(e.right, scope)
        elif isinstance(e, Ternary):
            self.cond(e.cond, scope)
            self.expr(e.then_expr, scope)
            self.expr(e.else_expr, scope)
        elif isinstance(e, FuncCall):
            fn = self.functions.get(e.name)
            if fn is None:
                err(f"function '{e.name}' is not defined", e.line)
            if scope.function is not None:
                err(f"function '{scope.function.name}' cannot call '{e.name}': "
                    "only the main program may call functions (one-level calls)", e.line)
            if len(e.args) != len(fn.params):
                err(f"function '{e.name}' expects {len(fn.params)} argument(s) but got {len(e.args)}", e.line)
            for a in e.args:
                self.expr(a, scope)


def analyze(program):
    """Check `program`; return it unchanged or raise CompileError."""
    return SemanticAnalyzer(program).check()
