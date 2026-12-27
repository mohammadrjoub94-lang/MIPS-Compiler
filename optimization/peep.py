"""Peephole optimization (MIPS).

Slides a small window (2 instructions, never across a label) over the final
code and rewrites wasteful patterns until none is left:

  self_move          move $t1, $t1                      -> (removed)
  jump_to_next       j L / beq ..., L  directly before L: -> (removed)
  unreachable        instructions after j / jr before the next label -> (removed)
  load_after_store   sw $t0, x ; lw $t0, x              -> sw $t0, x
                     sw $t0, x ; lw $t1, x              -> sw $t0, x ; move $t1, $t0
  store_overwritten  sw $t0, x ; sw $t1, x              -> sw $t1, x
  move_folded        <op> $t2, ... ; move $a0, $t2      -> <op> $a0, ...
                     (only when $t2 is dead afterwards, checked by liveness)

Safety: each rewrite leaves every register and memory word that is used
later with the same value, and never removes code that a label can reach.
"""

from optimizations.base import OptimizationPass
from optimizations.mips_utils import (BRANCHES, REG_IMM, TEMPS, THREE_REG, liveness,
                                      next_instr, text_section)

SINGLE_DEF = THREE_REG | REG_IMM | {"li", "la", "lw", "move"}


class PeepholeOptimization(OptimizationPass):
    flag = "peep"
    title = "Peephole optimization"
    stage = "mips"

    def __init__(self):
        super().__init__()
        self.metrics = {"self_move": 0, "jump_to_next": 0, "unreachable": 0,
                        "load_after_store": 0, "store_overwritten": 0, "move_folded": 0,
                        "instructions_removed": 0}

    def removed(self, kind):
        self.count(kind)
        self.count("instructions_removed")

    def step(self, lines, start):
        live = None
        for i in range(start, len(lines)):
            a = lines[i]
            if a.kind != "instr":
                continue
            if a.op == "move" and a.args[0] == a.args[1]:
                del lines[i]
                self.removed("self_move")
                return True
            j, labels = next_instr(lines, i)
            if (a.op == "j" or a.op in BRANCHES) and a.args[-1] in labels:
                del lines[i]
                self.removed("jump_to_next")
                return True
            if a.op in ("j", "jr"):
                for k in range(i + 1, len(lines)):
                    if lines[k].kind == "label":
                        break
                    if lines[k].kind == "instr":
                        del lines[k]
                        self.removed("unreachable")
                        return True
            if j is None or labels:
                continue
            b = lines[j]
            if a.op == "sw" and b.op == "lw" and a.args[1] == b.args[1]:
                if a.args[0] == b.args[0]:
                    del lines[j]
                    self.removed("load_after_store")
                else:
                    b.op, b.args = "move", [b.args[0], a.args[0]]
                    self.count("load_after_store")
                return True
            if a.op == "sw" and b.op == "sw" and a.args[1] == b.args[1]:
                del lines[i]
                self.removed("store_overwritten")
                return True
            if (b.op == "move" and a.op in SINGLE_DEF and a.args[0] in TEMPS
                    and b.args[1] == a.args[0] and b.args[0] != "$sp"):
                live = live if live is not None else liveness(lines)
                if a.args[0] not in live[j]:
                    a.args[0] = b.args[0]
                    del lines[j]
                    self.removed("move_folded")
                    return True
        return False

    def run(self, lines):
        start = text_section(lines)
        while self.step(lines, start):
            pass
        return lines
