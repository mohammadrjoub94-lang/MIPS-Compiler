# MiniC → MIPS32 compiler with optimizations

A compiler written in pure Python 3 for a small C-like integer language. It
produces MIPS32 assembly for the **MARS** simulator. The baseline compiler is
deliberately naive. Each of the 11 optimizations in the project pool is a
separate pass that can be turned on and off from the command line.

```
source.txt ─► lexer ─► parser ─► semantic ─► [AST passes] ─► codegen (+[codegen passes]) ─► [MIPS passes] ─► .asm
```

## Requirements

* Python **3.10 or later**. No third-party packages are needed.
* Optional: Java and `Mars.jar` (MARS 4.5). You need them only to check outputs
  with MARS itself. Without them the bundled simulator `mips_sim.py` is used.

## Project layout

| Path | Purpose |
|---|---|
| `compiler.py` | Command-line entry point and the pipeline (`compile_source`) |
| `lexer.py` | Tokenizer. Every token keeps its line number |
| `ast_nodes.py` | AST dataclasses (Program, FunctionDef, VarDecl, ArrayDecl, Assign, ArrayAssign, BinOp, Var, ArrayAccess, Const, If, Ternary, While, For, Return, FuncCall, Print, ExprStmt) |
| `parser.py` | Recursive-descent parser. Reports syntax errors |
| `semantic.py` | Semantic checks. Reports semantic errors |
| `codegen.py` | Naive baseline MIPS code generator |
| `errors.py` | `CompileError` (kind, message, line) |
| `optimizations/` | One file per optimization, plus shared helpers (`base.py`, `ast_utils.py`, `mips_utils.py`) |
| `evaluate.py` | Instruction counts, reduction %, correctness check, comparison tables |
| `mips_sim.py` | Small MIPS simulator for the subset the compiler emits (a stand-in for MARS) |
| `tests/sampleN.txt` | Test programs. `tests/outputs/` holds the generated `.asm` files |
| `tests/errors/` | Programs that must fail, and `expected.txt` with the expected errors |
| `tests/run_tests.py` | Correctness test suite |
| `gui.py` | Optional desktop window (`tkinter`): source, baseline and optimized assembly, program output and metrics |

## Usage

```bash
python compiler.py tests/sample1.txt -o sample1_output.asm                # baseline (--opt none)
python compiler.py tests/sample1.txt -o sample1_cf.asm --opt cf           # one optimization
python compiler.py tests/sample1.txt -o out.asm --opt cp,cf               # several, in the given order
python compiler.py tests/sample1.txt -o out.asm --opt ldst --metrics      # print what the pass did
python compiler.py tests/sample1.txt --opt cf --ast                       # print the (optimized) AST
python gui.py                                                             # optional desktop window
python mips_sim.py sample1_output.asm                                     # run without MARS
java -jar Mars.jar nc sample1_output.asm                                  # run in MARS
```

Example `--metrics` output:

```
== metrics: tests/sample12.txt  --opt ldst
[ldst] Redundant load/store elimination
    loads_removed                   9
    loads_to_move                   1
    stores_removed                  0
instructions: baseline 64, optimized 55, reduction 14.06%
```

If the source has an error, the compiler prints it with its line number and
exits with status 1:

```
$ python compiler.py tests/errors/array_no_index.txt -o x.asm
tests/errors/array_no_index.txt: Semantic error at line 3: array 'a' used without an index
```

## The language

### Program structure (design decision)

There is **no explicit `main()`**. The program is a list of top-level items:

* **function definitions**: `int name(int p, ...) { ... }`;
* **statements**. The top-level statements, in order, form the main program.
  The compiler wraps them in the `main:` label in MIPS and ends them with
  `syscall 10` (exit).

`main` is a reserved name and cannot be used for a function. This choice is
applied the same way everywhere.

### Rules

* Only `int` exists: 32-bit signed values, with `+ - *` and parentheses.
  Unary minus is allowed (`-x` means `0 - x`).
* `int x;` and `int x = expr;` declare scalars. `int a[N];` declares an array of
  `N` words. `N` must be a positive integer literal. Every variable lives in
  `.data` and starts at 0.
* **Scopes are flat.** The main program is one scope. Each function is one
  scope, made of its parameters and every local it declares (also inside
  blocks). A name must be declared before it is used, and only once per scope.
  Functions do **not** see the main program's variables.
* **Functions use one-level calls.** Only the main program may call a function,
  and a function cannot call another function. A function has at most 4 `int`
  parameters and returns an `int`. A function that ends without `return`
  returns 0. A call can be part of an expression (`y = f(2) + 1;`) or a
  statement of its own (`f(2);`). Function locals use static storage, so give
  them an initializer if their value matters.
* **Conditions** of `if`, `while`, `for` and `?:` must be a single comparison
  with one of `< > <= >= == !=`. A comparison is not a value: `x = a < b;` is
  an error.
* `print(expr);` prints the integer (syscall 1) and then a newline (syscall 11
  with `$a0 = 10`).
* Comments are `// ...` and `/* ... */`.
* Evaluation order: left operand before right, arguments left to right, and
  for `a[i] = v` the index before the value.
* Arithmetic overflow is undefined. In MARS the baseline traps on `add`/`sub`
  overflow, while constant folding wraps at compile time.

### Grammar (EBNF)

```ebnf
program      = { function_def | statement } EOF ;
function_def = "int" IDENT "(" [ "int" IDENT { "," "int" IDENT } ] ")" block ;
block        = "{" { statement } "}" ;

statement    = declaration ";"
             | assignment ";"
             | call ";"
             | if_stmt
             | "while" "(" expr ")" block
             | "for" "(" [ declaration | assignment ] ";" expr ";" [ assignment ] ")" block
             | "return" expr ";"
             | "print" "(" expr ")" ";" ;
if_stmt      = "if" "(" expr ")" block [ "else" ( block | if_stmt ) ] ;
declaration  = "int" IDENT [ "=" expr ]
             | "int" IDENT "[" INT "]" ;
assignment   = IDENT [ "[" expr "]" ] "=" expr ;
call         = IDENT "(" [ expr { "," expr } ] ")" ;

expr         = comparison [ "?" expr ":" expr ] ;          (* ternary, right-assoc *)
comparison   = sum [ relop sum ] ;
sum          = term { ( "+" | "-" ) term } ;               (* left-assoc *)
term         = unary { "*" unary } ;                       (* left-assoc *)
unary        = "-" unary | primary ;
primary      = INT | IDENT | IDENT "[" expr "]" | call | "(" expr ")" ;
relop        = "<" | ">" | "<=" | ">=" | "==" | "!=" ;

IDENT        = ( letter | "_" ) { letter | digit | "_" } ;  (* not a keyword *)
INT          = digit { digit } ;                            (* 0 .. 2147483647 *)
keywords     = "int" | "if" | "else" | "while" | "for" | "return" | "print" ;
```

Precedence, from lowest to highest: `?:`, comparison, `+ -`, `*`, unary `-`,
primary. The grammar is LL: a top-level `int IDENT (` starts a function, and
any other `int` starts a declaration. The semantic analyzer adds one rule: a
`comparison` that really compares (`relop` present) may appear only as a
whole condition (`if`, `while`, `for`, or before `?`, parentheses allowed).
Every condition must be such a comparison. This keeps `(a > b) ? a : b`
unambiguous.

### Errors

| Kind | Examples (all report the line) |
|---|---|
| Lexical | unexpected character, integer too large, unterminated comment |
| Syntax | `expected ';' but found 'print'`, missing `}`, statement cannot start with … |
| Semantic | undeclared variable, duplicate declaration, array used without an index, scalar indexed, undefined function, wrong number of arguments, a function calling a function, `return` outside a function, comparison used as a value, condition not a comparison, constant index out of bounds, more than 4 parameters |

## Baseline code generation (`--opt none`)

* **Every variable lives in memory.** Main-program `x` is stored at `g_x`. A
  local `x` of the k-th function is stored at `f<k>_x`. Arrays are reserved
  with `.space 4*N`.
* Each statement loads its operands (`lw`), computes in temporaries
  (`$t0-$t9`, then `$s0-$s7`, lowest free register first) and stores the result
  (`sw`). Constants always use `li`.
* `a[i]`: `sll i,2` + `la base` + `add` + `lw/sw 0(base)`.
* A condition is a branch to the "true" label followed by `j` to the "false"
  label. `if` always emits `then / j end / else / end`.
* Calls: the caller saves the temporaries it still needs on the stack. The
  arguments go in `$a0-$a3`, then `jal fn_name`, and the result comes back in
  `$v0`. The function stores its parameters in its static slots and returns
  with `jr $ra`.

```
# y = (x + 2) * 4;   (baseline)
    lw    $t0, g_x
    li    $t1, 2
    add   $t2, $t0, $t1
    li    $t0, 4
    mul   $t1, $t2, $t0
    sw    $t1, g_y
```

## Optimization flags

Every pass subclasses `OptimizationPass` (`optimizations/base.py`). Each pass
has a `flag`, a `stage` (`ast`, `codegen` or `mips`), a `run()` method and its
own `metrics` dictionary. All passes are registered in
`optimizations/__init__.py`.

| Flag | Optimization | Works on | File | What it does | Metrics |
|---|---|---|---|---|---|
| `cf` | Constant folding | AST | `cf.py` | `4*5+2` → `22`; a `?:` with a constant comparison picks its branch | expressions_folded, ternaries_resolved |
| `cp` | Local constant propagation | AST | `cp.py` | after `x = 10`, reads of `x` become `10` until x changes or an if/loop | uses_replaced, constants_tracked |
| `copy` | Copy propagation | AST | `copy.py` | after `b = a`, reads of `b` become `a` until a or b changes | uses_replaced, copies_found |
| `alg` | Algebraic simplification | AST | `alg.py` | `x+0`, `x-0`, `x*1` → `x`; `x*0`, `x-x` → `0` (no call inside) | count per identity |
| `sr` | Strength reduction | code generator | `sr.py` | `x*2` → `addu`; `x*2^k` → `sll` | mul_to_add, mul_to_sll |
| `isel` | Improved instruction selection | code generator | `isel.py` | `addi`, `slti`, `$zero`, zero-branches, `sw $zero`, `li/lw $a0` for print, constant array offsets | immediate_forms, zero_register_uses, li_avoided, move_avoided, array_offsets_folded |
| `dce` | Dead code elimination (limited) | AST | `dce.py` | removes assignments to never-read variables and assignments overwritten in straight-line code | never_read_assignments_removed, overwritten_assignments_removed, declarations_removed |
| `uce` | Unreachable code elimination | AST | `uce.py` | `if (3 > 5)`, `while (1 > 2)`, code after `return` | branches_resolved, loops_removed, statements_removed |
| `jump` | Jump threading | MIPS | `jump.py` | jump to a `j` → final target; `bcond L1; j L2; L1:` → inverted `bcond L2` | jumps_redirected, branches_inverted, jumps_removed |
| `peep` | Peephole optimization | MIPS | `peep.py` | load after store, `move r,r`, jump to the next line, dead code after `j`, store overwritten, `op t; move d,t` → `op d` | count per pattern, instructions_removed |
| `ldst` | Redundant load/store elimination | MIPS | `ldst.py` | in a basic block, reuses the register that already holds a variable and drops overwritten stores | loads_removed, loads_to_move, stores_removed |

Passes run in this order: AST passes → code generator (with the `sr`/`isel`
hooks) → MIPS passes. Within one stage they run in the order given in
`--opt`. Each module's docstring explains why its pass is safe.

Code that an AST pass removes keeps its declarations, because scopes are flat and later code may still use them.

## Test cases

| Test | Language features | Targets |
|---|---|---|
| sample1 | the example from the brief: arrays, `for`, arithmetic, parentheses | ldst, sr |
| sample2 | all six comparisons, if / else / else-if, nested ifs in a loop | jump, isel |
| sample3 | ternary operator, `while` | peep, jump |
| sample4 | functions, parameters, return values, a call as a statement, local array | uce, isel |
| sample5 | constant expressions, array index expressions | cf |
| sample6 | constants reused across statements | cp, copy |
| sample7 | copy chains | copy, cp |
| sample8 | identities and powers of two | alg, sr |
| sample9 | identities hidden in sub-expressions | alg, cf |
| sample10 | never-read and overwritten assignments | dce, ldst |
| sample11 | constant conditions, code after `return` | uce, cf |
| sample12 | values reused right after being stored | ldst, peep |
| `tests/errors/*` | 14 lexical, syntax and semantic error cases | error handling |

## Reproducing the measurements

```bash
python tests/run_tests.py          # 12 samples x 13 configurations + 14 error cases
python evaluate.py                 # tables for every sample + summary
python evaluate.py --write         # also writes tests/outputs/sampleN_output.asm and sampleN_output_<flag>.asm
python evaluate.py --md results.md # saves the tables as Markdown
python evaluate.py --flags cf,peep,dce,sr,ldst     # only your group's optimizations
python evaluate.py --flags cp,cp+cf,copy+dce       # '+' runs passes together in one row
python evaluate.py --write --mars Mars.jar         # check every output with MARS (java -jar Mars.jar nc file.asm)
```

* **Instructions in .asm** counts instruction lines only. Labels, directives
  (`.data`, `.text`, `.word`, …), comments and blank lines are not counted.
  `Reduction (%) = (Baseline_lines − Optimized_lines) / Baseline_lines × 100`.
* **Same output**: the optimized program must print exactly what the baseline
  prints. A row that says `NO` earns no performance credit.
* **Executed**, **Basic (~MARS ic)** and **lw+sw executed** come from
  `mips_sim.py`. "Basic" counts pseudo-instructions as MARS expands them (for
  example `blt` = 2 and `lw label` = 2), so it is close to `java -jar Mars.jar
  nc ic`. For exact numbers in the report, use MARS.

### Summary of the provided tests (bundled simulator)

| Configuration | Total instructions | Reduction (%) | Total executed | Total lw+sw executed |
|---|---|---|---|---|
| Baseline | 1142 | 0.00 | 1829 | 597 |
| cf | 1106 | 3.15 | 1785 | 597 |
| cp | 1142 | 0.00 | 1829 | 551 |
| copy | 1142 | 0.00 | 1829 | 597 |
| alg | 1114 | 2.45 | 1789 | 591 |
| sr | 1129 | 1.14 | 1814 | 597 |
| isel | 1016 | 11.03 | 1635 | 595 |
| dce | 1126 | 1.40 | 1813 | 587 |
| uce | 1080 | 5.43 | 1817 | 597 |
| jump | 1112 | 2.63 | 1796 | 597 |
| peep | 1027 | 10.07 | 1733 | 562 |
| ldst | 1095 | 4.12 | 1748 | 493 |

Points for the discussion section:

* `cp` and `copy` alone do not change the line count. They replace `lw x`
  with `li c` or `lw a`, which is still one line. Their gain shows up as fewer
  memory accesses (`cp`: 597 → 551 lw+sw) and as work they enable for the
  next pass: `cp+cf` gives −9.28 % and `copy+dce` gives −1.93 %.
* `uce` removes many lines but few executed instructions, because the code it
  removes never ran.
* `sr` only rewrites multiplications by powers of two. Other constants keep
  `mul`, because a shift-and-add sequence would be longer.

## Known limitations

* No division, no logical operators (`&&`, `||`, `!`), no nested calls inside
  functions, and no recursion (locals are static).
* `ldst` assumes that array accesses stay in bounds, so an array store never
  overwrites a scalar variable.
* `mips_sim.py` supports only the instructions this compiler emits. MARS
  remains the reference.
