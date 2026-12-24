"""Improved instruction selection (code generator).

Chooses better MIPS instructions for the same computation instead of always
loading constants with `li`:

  * x + c, x - c          -> addi  (c fits in a signed 16-bit immediate)
  * operand 0             -> $zero (e.g. 0 - x -> sub $r, $zero, $x)
  * comparisons with 0    -> bltz / bgtz / blez / bgez / beq|bne ..., $zero
  * x < c, x >= c, x <= c, x > c -> slti + beq|bne $zero  (real instructions
    instead of the blt/bge/... pseudo-instructions, which MARS expands into two)
  * x = 0                 -> sw $zero, x
  * print(c), print(x)    -> li $a0, c   /  lw $a0, x   (no temporary + move)
  * a[c] (constant index) -> la + lw/sw with the offset 4*c folded in

Safety: each choice computes exactly the same value or takes exactly the same
branch as the baseline sequence it replaces.
"""

from ast_nodes import Const, Var
from optimizations.base import OptimizationPass

MIRROR = {"<": ">", ">": "<", "<=": ">=", ">=": "<=", "==": "==", "!=": "!="}
ZERO_BRANCH = {"<": "bltz", ">": "bgtz", "<=": "blez", ">=": "bgez"}


def imm16(v):
    return -32768 <= v <= 32767


class InstructionSelection(OptimizationPass):
    flag = "isel"
    title = "Improved instruction selection"
    stage = "codegen"

    def __init__(self):
        super().__init__()
        self.metrics = {"immediate_forms": 0, "zero_register_uses": 0,
                        "li_avoided": 0, "move_avoided": 0, "array_offsets_folded": 0}

    def run(self, cg):
        self.cg = cg
        for hook in ("gen_binop", "gen_cond", "gen_store_var", "gen_print",
                     "gen_array_access", "gen_array_assign"):
            original = getattr(cg, hook)
            new = getattr(self, hook)
            setattr(cg, hook, (lambda n, o: lambda *a: n(o, *a))(new, original))
        return cg

    def operand(self, e):
        """Register for `e`, using $zero for the constant 0."""
        if isinstance(e, Const) and e.value == 0:
            self.count("zero_register_uses")
            self.count("li_avoided")
            return "$zero", False
        return self.cg.gen_expr(e), True

    # ---------------------------------------------------------- arithmetic
    def gen_binop(self, original, e):
        cg = self.cg
        l, r = e.left, e.right
        if e.op == "+" and isinstance(l, Const) and not isinstance(r, Const):
            l, r = r, l                                         # c + x -> x + c
        if e.op in "+-" and isinstance(r, Const) and not isinstance(l, Const) and r.value != 0:
            imm = r.value if e.op == "+" else -r.value
            if imm16(imm):
                a = cg.gen_expr(l)
                d = cg.alloc(e.line)
                cg.emit("addi", d, a, str(imm))
                cg.release(a)
                self.count("immediate_forms")
                self.count("li_avoided")
                return d
        if any(isinstance(x, Const) and x.value == 0 for x in (e.left, e.right)):
            a, owned_a = self.operand(e.left)
            b, owned_b = self.operand(e.right)
            d = cg.alloc(e.line)
            cg.emit({"+": "add", "-": "sub", "*": "mul"}[e.op], d, a, b)
            cg.release(*[x for x, owned in ((a, owned_a), (b, owned_b)) if owned])
            return d
        return original(e)

    # ---------------------------------------------------------- conditions
    def gen_cond(self, original, cond, true_label, false_label):
        cg = self.cg
        op, l, r = cond.op, cond.left, cond.right
        if isinstance(l, Const) and not isinstance(r, Const):
            op, l, r = MIRROR[op], r, l                         # 5 < x -> x > 5
        if not isinstance(r, Const) or isinstance(l, Const):
            return original(cond, true_label, false_label)
        c = r.value
        if c == 0:
            a = cg.gen_expr(l)
            if op in ZERO_BRANCH:
                cg.emit(ZERO_BRANCH[op], a, true_label)
            else:
                cg.emit("beq" if op == "==" else "bne", a, "$zero", true_label)
                self.count("zero_register_uses")
            cg.release(a)
            cg.emit("j", false_label)
            self.count("li_avoided")
            return
        if op in ("<=", ">"):
            c += 1                                              # x <= c  <=>  x < c+1
        if op in ("<", ">=", "<=", ">") and imm16(c):
            a = cg.gen_expr(l)
            t = cg.alloc(cond.line)
            cg.emit("slti", t, a, str(c))
            # slti t = (x < c): "<" and "<=" are true when t != 0
            cg.emit("bne" if op in ("<", "<=") else "beq", t, "$zero", true_label)
            cg.release(a, t)
            cg.emit("j", false_label)
            self.count("immediate_forms")
            self.count("li_avoided")
            return
        return original(cond, true_label, false_label)

    # ---------------------------------------------------------- statements
    def gen_store_var(self, original, name, value):
        if isinstance(value, Const) and value.value == 0:
            self.cg.emit("sw", "$zero", self.cg.addr(name))
            self.count("zero_register_uses")
            self.count("li_avoided")
            return
        return original(name, value)

    def gen_print(self, original, s):
        cg = self.cg
        if isinstance(s.value, Const):
            cg.emit("li", "$a0", str(s.value.value))
        elif isinstance(s.value, Var):
            cg.emit("lw", "$a0", cg.addr(s.value.name))
        else:
            return original(s)
        self.count("move_avoided")
        cg.emit("li", "$v0", "1")
        cg.emit("syscall")
        cg.emit("li", "$a0", "10")
        cg.emit("li", "$v0", "11")
        cg.emit("syscall")

    # -------------------------------------------------------------- arrays
    def gen_array_access(self, original, e):
        cg = self.cg
        if not isinstance(e.index, Const):
            return original(e)
        base = cg.alloc(e.line)
        cg.emit("la", base, cg.addr(e.name))
        r = cg.alloc(e.line)
        cg.emit("lw", r, f"{4 * e.index.value}({base})")
        cg.release(base)
        self.count("array_offsets_folded")
        return r

    def gen_array_assign(self, original, s):
        cg = self.cg
        if not isinstance(s.index, Const):
            return original(s)
        base = cg.alloc(s.line)
        cg.emit("la", base, cg.addr(s.name))
        if isinstance(s.value, Const) and s.value.value == 0:
            value = "$zero"
            self.count("zero_register_uses")
            self.count("li_avoided")
        else:
            value = cg.gen_expr(s.value)
        cg.emit("sw", value, f"{4 * s.index.value}({base})")
        cg.release(base, value)
        self.count("array_offsets_folded")
