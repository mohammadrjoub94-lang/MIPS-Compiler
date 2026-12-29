"""Redundant load/store elimination (MIPS).

The baseline reloads every variable from memory. Inside each basic block
(straight-line code: no label, branch, jump or call in between) this pass
remembers which register currently holds which variable:

  * redundant load  `lw $t2, x` while $t0 still holds x: the load is deleted
    and the following reads of $t2 are renamed to $t0;
        lw  $t0, x              lw   $t0, x
        addi $t1, $t0, 1        addi $t1, $t0, 1
        sw  $t1, y        ->    sw   $t1, y
        lw  $t2, x              add  $t4, $t0, $t1
        lw  $t3, y
        add $t4, $t2, $t3
    When renaming is not safe (the value of $t2 is still needed after the
    block, or $t0 changes before the last read), the load becomes
    `move $t2, $t0` instead: same length, one memory access less.
  * dead store  `sw $t0, x` followed in the same block by another `sw ..., x`
    with no load of x in between: the first store is deleted.

Only plain variables (label addresses) are tracked; array elements and stack
slots (`off($r)` addresses) are left alone. Safety relies on the fact that a
label's memory word changes only through `sw ..., label`, and that a block
is entered only at its top.
"""

from optimizations.base import OptimizationPass
from optimizations.mips_utils import (TEMPS, defs, ends_block, is_label_addr, liveness,
                                      replace_use, text_section, uses, Line)


class RedundantLoadStoreElimination(OptimizationPass):
    flag = "ldst"
    title = "Redundant load/store elimination"
    stage = "mips"

    def __init__(self):
        super().__init__()
        self.metrics = {"loads_removed": 0, "loads_to_move": 0, "stores_removed": 0}

    def blocks(self, lines, start):
        """Lists of instruction indices, one list per basic block."""
        out, cur = [], []
        for i in range(start, len(lines)):
            l = lines[i]
            if l.kind == "label":
                if cur:
                    out.append(cur)
                cur = []
            elif l.kind == "instr":
                cur.append(i)
                if ends_block(l):
                    out.append(cur)
                    cur = []
        if cur:
            out.append(cur)
        return out

    def try_rename(self, lines, block, pos, src, live_out):
        """Delete the load at block[pos] (dest rD) by renaming its later reads
        to `src`. Returns True on success."""
        rd = lines[block[pos]].args[0]
        if rd not in TEMPS or src not in TEMPS:
            return False
        use_pos, redefined = [], False
        for p in range(pos + 1, len(block)):
            ins = lines[block[p]]
            if ins is None:
                continue
            if rd in uses(ins):
                use_pos.append(p)
            if rd in defs(ins):
                redefined = True
                break
        if not redefined and rd in live_out[block[-1]]:
            return False                        # value needed after the block
        last = use_pos[-1] if use_pos else pos
        for p in range(pos + 1, last):
            ins = lines[block[p]]
            if ins is not None and src in defs(ins):
                return False                    # src changes before last read
        for p in use_pos:
            replace_use(lines[block[p]], rd, src)
        return True

    def dead_store(self, lines, block, pos, addr):
        for p in range(pos + 1, len(block)):
            ins = lines[block[p]]
            if ins is None:
                continue
            if ins.op == "lw" and ins.args[1] == addr:
                return False
            if ins.op == "sw" and ins.args[1] == addr:
                return True
        return False

    def run(self, lines):
        start = text_section(lines)
        live_out = liveness(lines)
        for block in self.blocks(lines, start):
            holds = {}                          # variable label -> register
            for pos, idx in enumerate(block):
                ins = lines[idx]
                if ins is None:
                    continue
                if ins.op == "lw" and is_label_addr(ins.args[1]):
                    addr, rd = ins.args[1], ins.args[0]
                    src = holds.get(addr)
                    if src == rd:
                        lines[idx] = None
                        self.count("loads_removed")
                        continue
                    if src is not None:
                        if self.try_rename(lines, block, pos, src, live_out):
                            lines[idx] = None
                            self.count("loads_removed")
                            continue
                        lines[idx] = ins = Line.make("move", rd, src)
                        self.count("loads_to_move")
                    for k in [k for k, v in holds.items() if v == rd]:
                        del holds[k]
                    holds[addr] = rd
                    continue
                if ins.op == "sw" and is_label_addr(ins.args[1]):
                    addr = ins.args[1]
                    if self.dead_store(lines, block, pos, addr):
                        lines[idx] = None
                        self.count("stores_removed")
                    if ins.args[0] in TEMPS:
                        holds[addr] = ins.args[0]
                    else:
                        holds.pop(addr, None)
                    continue
                for r in defs(ins):
                    for k in [k for k, v in holds.items() if v == r]:
                        del holds[k]
        return [l for l in lines if l is not None]
