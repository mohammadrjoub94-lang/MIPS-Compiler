"""Helpers shared by the MIPS-level passes (jump, peep, ldst).

The assembly is handled as a list of `Line` objects. Instruction operands are
kept as strings; only the register-level facts the passes need are modelled:
which registers an instruction reads (uses) and writes (defs), where control
can go next, and which registers are live after each instruction.
"""

import re

TEMPS = {f"$t{i}" for i in range(10)} | {f"$s{i}" for i in range(8)}
ARGS = ["$a0", "$a1", "$a2", "$a3"]

THREE_REG = {"add", "addu", "sub", "subu", "mul", "and", "or", "xor", "nor",
             "slt", "sltu", "sllv", "srlv", "srav"}
REG_IMM = {"addi", "addiu", "andi", "ori", "xori", "slti", "sltiu", "sll", "srl", "sra"}
BRANCH2 = {"beq", "bne", "blt", "bgt", "ble", "bge"}
BRANCH1 = {"bltz", "bgez", "blez", "bgtz", "beqz", "bnez"}
BRANCHES = BRANCH2 | BRANCH1
INVERSE = {"beq": "bne", "bne": "beq", "blt": "bge", "bge": "blt", "bgt": "ble",
           "ble": "bgt", "bltz": "bgez", "bgez": "bltz", "blez": "bgtz",
           "bgtz": "blez", "beqz": "bnez", "bnez": "beqz"}

MEM_RE = re.compile(r"^(-?\d*)\((\$\w+)\)$")


class Line:
    """One line of assembly: a label, an instruction, or anything else
    (directive, comment, blank line) which is passed through untouched."""

    def __init__(self, raw):
        self.raw = raw
        self.kind, self.op, self.args, self.name = "other", None, [], None
        text = raw.split("#", 1)[0].strip()
        if not text or text.startswith("."):
            return
        if ":" in text:                       # "L:" or a data line "x: .word 0"
            name, rest = text.split(":", 1)
            if not rest.strip():
                self.kind, self.name = "label", name.strip()
            return
        parts = text.split(None, 1)
        self.kind, self.op = "instr", parts[0]
        self.args = [a.strip() for a in parts[1].split(",")] if len(parts) > 1 else []

    @classmethod
    def make(cls, op, *args):
        return cls(f"    {op:<6}{', '.join(args)}".rstrip())

    def text(self):
        if self.kind == "instr":
            return f"    {self.op:<6}{', '.join(self.args)}".rstrip()
        return self.raw

    def __repr__(self):
        return self.text().strip()


def parse(asm_text):
    return [Line(l) for l in asm_text.splitlines()]


def render(lines):
    return "\n".join(l.text() for l in lines) + "\n"


def is_reg(s):
    return s.startswith("$")


def mem_base(operand):
    """Base register of `off($r)`, or None for a plain label address."""
    m = MEM_RE.match(operand)
    return m.group(2) if m else None


def is_label_addr(operand):
    return not is_reg(operand) and mem_base(operand) is None


# ------------------------------------------------------- uses and defs
def defs(ins):
    op, a = ins.op, ins.args
    if op in THREE_REG or op in REG_IMM or op in ("li", "la", "lw", "move"):
        return {a[0]}
    if op == "jal":
        return {"$v0", "$ra"} | TEMPS        # callee may clobber temporaries
    return set()


def use_slots(ins):
    """Indices of operands that are read as registers."""
    op = ins.op
    if op in THREE_REG:
        return [1, 2]
    if op in REG_IMM or op == "move":
        return [1]
    if op in BRANCH2:
        return [0, 1]
    if op in BRANCH1 or op == "jr":
        return [0]
    if op == "sw":
        return [0]
    return []


def uses(ins):
    regs = {ins.args[i] for i in use_slots(ins) if i < len(ins.args) and is_reg(ins.args[i])}
    if ins.op in ("lw", "sw") and len(ins.args) > 1 and mem_base(ins.args[1]):
        regs.add(mem_base(ins.args[1]))
    if ins.op == "jal":
        regs |= set(ARGS)
    elif ins.op == "jr":
        regs.add("$v0")
    elif ins.op == "syscall":
        regs |= {"$v0", "$a0"}
    return regs - {"$zero"}


def replace_use(ins, old, new):
    """Rewrite every read of register `old` in `ins` to `new`."""
    for i in use_slots(ins):
        if i < len(ins.args) and ins.args[i] == old:
            ins.args[i] = new
    if ins.op in ("lw", "sw") and len(ins.args) > 1 and mem_base(ins.args[1]) == old:
        ins.args[1] = ins.args[1].replace(f"({old})", f"({new})")


def branch_target(ins):
    if ins.op in BRANCHES or ins.op == "j":
        return ins.args[-1]
    return None


def ends_block(ins):
    return ins.op in BRANCHES or ins.op in ("j", "jr", "jal")


# ------------------------------------------------------------ liveness
def liveness(lines):
    """Return {line index: set of registers live AFTER that instruction}."""
    instr = [i for i, l in enumerate(lines) if l.kind == "instr"]
    label_next = {}
    pending = []
    for i, l in enumerate(lines):
        if l.kind == "label":
            pending.append(l.name)
        elif l.kind == "instr":
            for name in pending:
                label_next[name] = i
            pending = []
    nxt = {a: b for a, b in zip(instr, instr[1:])}

    succ = {}
    for i in instr:
        ins = lines[i]
        s = []
        if ins.op == "j":
            s = [label_next.get(ins.args[0])]
        elif ins.op == "jr":
            s = []
        elif ins.op in BRANCHES:
            s = [nxt.get(i), label_next.get(ins.args[-1])]
        else:
            s = [nxt.get(i)]
        succ[i] = [x for x in s if x is not None]

    live_in = {i: set() for i in instr}
    live_out = {i: set() for i in instr}
    changed = True
    while changed:
        changed = False
        for i in reversed(instr):
            out = set().union(*(live_in[s] for s in succ[i])) if succ[i] else set()
            inn = uses(lines[i]) | (out - defs(lines[i]))
            if out != live_out[i] or inn != live_in[i]:
                live_out[i], live_in[i] = out, inn
                changed = True
    return live_out


def text_section(lines):
    """Index of the first line after `.text` (passes never touch .data)."""
    for i, l in enumerate(lines):
        if l.raw.strip().startswith(".text"):
            return i + 1
    return 0


def next_instr(lines, i):
    """Index of the next instruction after i, or None. Labels in between are
    reported through the second return value."""
    labels = []
    j = i + 1
    while j < len(lines):
        if lines[j].kind == "instr":
            return j, labels
        if lines[j].kind == "label":
            labels.append(lines[j].name)
        j += 1
    return None, labels
