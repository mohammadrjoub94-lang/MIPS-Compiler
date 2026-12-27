"""Recursive-descent parser: tokens -> AST. Grammar is documented in README.md."""

from ast_nodes import (ArrayAccess, ArrayAssign, ArrayDecl, Assign, BinOp, Const,
                       ExprStmt, For, FuncCall, FunctionDef, If, Print, Program,
                       REL_OPS, Return, Ternary, Var, VarDecl, While)
from errors import CompileError
from lexer import tokenize


class Parser:
    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    # ------------------------------------------------------------ utilities
    @property
    def tok(self):
        return self.tokens[self.pos]

    def peek(self, offset=1):
        return self.tokens[min(self.pos + offset, len(self.tokens) - 1)]

    def at(self, value, offset=0):
        t = self.peek(offset) if offset else self.tok
        return t.kind in ("OP", "KEYWORD") and t.value == value

    def error(self, message, tok=None):
        tok = tok or self.tok
        if tok.kind == "EOF" and len(self.tokens) > 1:
            tok = self.tokens[-2]                 # report the last real line
        raise CompileError("Syntax", message, tok.line)

    def describe(self, tok):
        return "end of file" if tok.kind == "EOF" else f"'{tok.value}'"

    def expect(self, value):
        if not self.at(value):
            self.error(f"expected '{value}' but found {self.describe(self.tok)}")
        tok = self.tok
        self.pos += 1
        return tok

    def expect_ident(self, what="identifier"):
        if self.tok.kind != "IDENT":
            self.error(f"expected {what} but found {self.describe(self.tok)}")
        tok = self.tok
        self.pos += 1
        return tok

    # ------------------------------------------------------------ top level
    def parse_program(self):
        functions, body = [], []
        while self.tok.kind != "EOF":
            # int NAME ( ...  -> function definition
            if self.at("int") and self.peek().kind == "IDENT" and self.at("(", 2):
                functions.append(self.parse_function())
            else:
                body.append(self.parse_statement())
        return Program(functions, body)

    def parse_function(self):
        line = self.expect("int").line
        name = self.expect_ident("function name").value
        self.expect("(")
        params = []
        if not self.at(")"):
            while True:
                self.expect("int")
                params.append(self.expect_ident("parameter name"))
                if not self.at(","):
                    break
                self.pos += 1
        self.expect(")")
        body = self.parse_block(in_function=True)
        # keep parameter tokens' names only; semantic checks duplicates by name
        return FunctionDef(name, [p.value for p in params], body, line)

    def parse_block(self, in_function=False):
        self.expect("{")
        stmts = []
        while not self.at("}"):
            if self.tok.kind == "EOF":
                self.error("missing '}' before end of file")
            if self.at("int") and self.peek().kind == "IDENT" and self.at("(", 2):
                self.error("functions can only be defined at the top level")
            stmts.append(self.parse_statement())
        self.expect("}")
        return stmts

    # ------------------------------------------------------------ statements
    def parse_statement(self):
        tok = self.tok
        if self.at("int"):
            stmt = self.parse_declaration()
            self.expect(";")
            return stmt
        if self.at("if"):
            return self.parse_if()
        if self.at("while"):
            self.pos += 1
            self.expect("(")
            cond = self.parse_expr()
            self.expect(")")
            return While(cond, self.parse_block(), tok.line)
        if self.at("for"):
            return self.parse_for()
        if self.at("return"):
            self.pos += 1
            value = self.parse_expr()
            self.expect(";")
            return Return(value, tok.line)
        if self.at("print"):
            self.pos += 1
            self.expect("(")
            value = self.parse_expr()
            self.expect(")")
            self.expect(";")
            return Print(value, tok.line)
        if tok.kind == "IDENT":
            if self.at("(", 1):
                call = self.parse_primary()
                self.expect(";")
                return ExprStmt(call, tok.line)
            stmt = self.parse_assignment()
            self.expect(";")
            return stmt
        self.error(f"unexpected {self.describe(tok)} at start of statement")

    def parse_declaration(self):
        line = self.expect("int").line
        name = self.expect_ident("variable name").value
        if self.at("["):
            self.pos += 1
            if self.tok.kind != "INT":
                self.error("array size must be an integer literal")
            size = self.tok.value
            self.pos += 1
            self.expect("]")
            return ArrayDecl(name, size, line)
        init = None
        if self.at("="):
            self.pos += 1
            init = self.parse_expr()
        return VarDecl(name, init, line)

    def parse_assignment(self):
        tok = self.expect_ident()
        if self.at("["):
            self.pos += 1
            index = self.parse_expr()
            self.expect("]")
            self.expect("=")
            return ArrayAssign(tok.value, index, self.parse_expr(), tok.line)
        if not self.at("="):
            self.error(f"expected '=' after '{tok.value}' but found {self.describe(self.tok)}")
        self.pos += 1
        return Assign(tok.value, self.parse_expr(), tok.line)

    def parse_if(self):
        line = self.expect("if").line
        self.expect("(")
        cond = self.parse_expr()
        self.expect(")")
        then_body = self.parse_block()
        else_body = []
        if self.at("else"):
            self.pos += 1
            else_body = [self.parse_if()] if self.at("if") else self.parse_block()
        return If(cond, then_body, else_body, line)

    def parse_for(self):
        line = self.expect("for").line
        self.expect("(")
        init = None
        if not self.at(";"):
            init = self.parse_declaration() if self.at("int") else self.parse_assignment()
        self.expect(";")
        cond = self.parse_expr()
        self.expect(";")
        update = None if self.at(")") else self.parse_assignment()
        self.expect(")")
        return For(init, cond, update, self.parse_block(), line)

    # ----------------------------------------------------------- expressions
    # expr  := cmp [ '?' expr ':' expr ]
    # cmp   := add [ relop add ]
    # add   := mul { ('+'|'-') mul }
    # mul   := unary { '*' unary }
    # unary := '-' unary | primary
    def parse_expr(self):
        cond = self.parse_comparison()
        if self.at("?"):
            line = self.tok.line
            self.pos += 1
            then_expr = self.parse_expr()
            self.expect(":")
            else_expr = self.parse_expr()
            return Ternary(cond, then_expr, else_expr, line)
        return cond

    def parse_comparison(self):
        left = self.parse_additive()
        if self.tok.kind == "OP" and self.tok.value in REL_OPS:
            op = self.tok
            self.pos += 1
            right = self.parse_additive()
            if self.tok.kind == "OP" and self.tok.value in REL_OPS:
                self.error("comparisons cannot be chained")
            return BinOp(op.value, left, right, op.line)
        return left

    def parse_additive(self):
        left = self.parse_multiplicative()
        while self.at("+") or self.at("-"):
            op = self.tok
            self.pos += 1
            left = BinOp(op.value, left, self.parse_multiplicative(), op.line)
        return left

    def parse_multiplicative(self):
        left = self.parse_unary()
        while self.at("*"):
            op = self.tok
            self.pos += 1
            left = BinOp("*", left, self.parse_unary(), op.line)
        return left

    def parse_unary(self):
        if self.at("-"):
            line = self.tok.line
            self.pos += 1
            operand = self.parse_unary()
            if isinstance(operand, Const):          # -5 is a literal
                return Const(-operand.value, line)
            return BinOp("-", Const(0, line), operand, line)
        return self.parse_primary()

    def parse_primary(self):
        tok = self.tok
        if tok.kind == "INT":
            self.pos += 1
            return Const(tok.value, tok.line)
        if tok.kind == "IDENT":
            self.pos += 1
            if self.at("["):
                self.pos += 1
                index = self.parse_expr()
                self.expect("]")
                return ArrayAccess(tok.value, index, tok.line)
            if self.at("("):
                self.pos += 1
                args = []
                if not self.at(")"):
                    args.append(self.parse_expr())
                    while self.at(","):
                        self.pos += 1
                        args.append(self.parse_expr())
                self.expect(")")
                return FuncCall(tok.value, args, tok.line)
            return Var(tok.value, tok.line)
        if self.at("("):
            self.pos += 1
            expr = self.parse_expr()
            self.expect(")")
            return expr
        self.error(f"expected an expression but found {self.describe(tok)}")


def parse(source):
    """Source text -> Program AST."""
    return Parser(tokenize(source)).parse_program()
