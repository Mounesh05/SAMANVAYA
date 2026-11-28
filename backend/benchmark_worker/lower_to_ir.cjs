'use strict';
// Lower a JavaScript/TypeScript function into the shared semantic IR consumed by
// the one canonical cost engine (backend/intelligence/algorithms/discovery/complexity.py).
//
// The IR is the supported Python-AST subset that engine analyses. Lowering is a
// syntax translation only: no semantics are inferred from names, nothing is
// executed, and any construct outside the supported subset makes the whole
// function `unsupported` with the reason and line, so no bound is ever claimed
// for code the engine cannot see. Source lines are preserved through `line_map`.
//
// Semantic choices (documented; each keeps the unit-cost model of the engine):
// - `a.length` -> len(a); `push` -> append; `shift()` -> pop(0) (shifts the rest,
//   O(n) like CPython list.pop(0)); `unshift(v)` -> insert(0, v); `includes`/`has`
//   -> `in`; `indexOf` -> index (same linear scan); `slice` -> slicing (copy).
// - `new Set(xs)` -> set(xs); `new Set()`/`new Map()` -> set() / {}; `[...xs]` -> list(xs).
// - Map get/set/has -> dict get / keyed store / `in`.
// - `Math.floor(a / k)` and `a >> k` -> floor division / shift; bare `/` stays true
//   division, which the engine never treats as integer progress.
// - A classic `for (let i = 0; i < B; i++)` becomes `for i in range(B)` only when the
//   body never writes `i` or any name in `B` (JavaScript re-evaluates the bound on
//   every iteration, Python's range does not); otherwise the function is unsupported.
// - `sort(cmp)` is lowered only when the comparator is an arrow function whose body
//   is a fixed-size arithmetic/comparison expression; the comparator cost is then
//   constant. Any other comparator is unsupported.
const VERSION = 'samanvaya-ir-lowering-v1';

class Unsupported extends Error {
  constructor(reason, node, source) {
    super(reason);
    this.line = node && source ? source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1 : null;
  }
}

const PY_KEYWORDS = new Set(['False', 'None', 'True', 'and', 'as', 'assert', 'async', 'await', 'break', 'class',
  'continue', 'def', 'del', 'elif', 'else', 'except', 'finally', 'for', 'from', 'global', 'if', 'import', 'in',
  'is', 'lambda', 'nonlocal', 'not', 'or', 'pass', 'raise', 'return', 'try', 'while', 'with', 'yield',
  'len', 'range', 'list', 'set', 'dict', 'sorted', 'max', 'min', 'int', 'abs', 'print', 'type', 'object',
  'heapq', 'math', 'reversed', 'enumerate', 'zip', 'sum', 'any', 'all', 'iter', 'next', 'str', 'tuple']);

function annotationOf(ts, typeNode, source) {
  if (!typeNode) return '';
  const text = typeNode.getText(source).replace(/\s+/g, '');
  if (/^(readonly)?[A-Za-z_$][\w$]*(\[\])+$/.test(text) || /^(ReadonlyArray|Array)</.test(text)) return 'list';
  if (/^(ReadonlySet|Set)</.test(text)) return 'set';
  if (/^(ReadonlyMap|Map|Record)</.test(text)) return 'dict';
  if (text === 'string') return 'str';
  if (text === 'number' || text === 'bigint') return 'int';
  if (text === 'boolean') return 'bool';
  return '';
}

function lower(ts, fn, source) {
  const out = [];          // [indent, text, tsLine]
  const lineOf = n => source.getLineAndCharacterOfPosition(n.getStart(source)).line + 1;
  const fail = (reason, n) => { throw new Unsupported(reason, n, source); };
  let statements = 0;
  const name = id => {
    if (!id || !ts.isIdentifier(id)) fail('Only simple identifier bindings are supported', id);
    const text = id.text;
    if (PY_KEYWORDS.has(text) || text.startsWith('__') || !/^[A-Za-z_$][\w$]*$/.test(text)) fail(`Identifier '${text}' cannot be lowered safely`, id);
    return text.replace(/\$/g, '_S_');
  };
  const unwrap = n => {
    while (n && (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n)
      || (ts.isTypeAssertionExpression && ts.isTypeAssertionExpression(n)) || (ts.isSatisfiesExpression && ts.isSatisfiesExpression(n)))) n = n.expression;
    return n;
  };
  const isIncrement = n => (ts.isPostfixUnaryExpression(n) || ts.isPrefixUnaryExpression(n))
    && [ts.SyntaxKind.PlusPlusToken, ts.SyntaxKind.MinusMinusToken].includes(n.operator);

  // Hoist `a[i++]`-style increments out of a statement: legal only when the
  // incremented name occurs once in that statement, so evaluation order is fixed.
  function hoist(n, before, after) {
    const found = [];
    (function visit(x) {
      if (ts.isFunctionLike(x)) return;
      if (isIncrement(x) && x !== n) found.push(x);
      ts.forEachChild(x, visit);
    })(n);
    for (const inc of found) {
      const target = unwrap(inc.operand);
      if (!ts.isIdentifier(target)) fail('Increment of a non-identifier', inc);
      let uses = 0;
      (function count(x) { if (ts.isIdentifier(x) && x.text === target.text) uses++; ts.forEachChild(x, count); })(n);
      if (uses !== 1) fail('An incremented name is used more than once in one statement', inc);
      const step = `${name(target)} ${inc.operator === ts.SyntaxKind.PlusPlusToken ? '+' : '-'}= 1`;
      (ts.isPrefixUnaryExpression(inc) ? before : after).push(step);
    }
    return found;
  }

  function expr(n, hoisted) {
    n = unwrap(n);
    if (!n) fail('Missing expression', n);
    const e = x => expr(x, hoisted);
    if (hoisted && hoisted.includes(n)) return name(unwrap(n.operand));
    if (ts.isNumericLiteral(n)) { if (!/^\d+(\.\d+)?$/.test(n.text)) fail('Unsupported numeric literal', n); return n.text; }
    if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n) || ts.isTemplateExpression(n)) fail('String values require a length and allocation model', n);
    if (n.kind === ts.SyntaxKind.TrueKeyword) return 'True';
    if (n.kind === ts.SyntaxKind.FalseKeyword) return 'False';
    if (n.kind === ts.SyntaxKind.NullKeyword) return 'None';
    if (ts.isIdentifier(n)) { if (n.text === 'undefined') return 'None'; return name(n); }
    if (ts.isArrayLiteralExpression(n)) {
      if (n.elements.length === 1 && ts.isSpreadElement(n.elements[0])) return `list(${e(n.elements[0].expression)})`;
      if (n.elements.some(x => ts.isSpreadElement(x) || ts.isOmittedExpression(x))) fail('Unsupported array spread', n);
      return '[' + n.elements.map(e).join(', ') + ']';
    }
    if (ts.isPropertyAccessExpression(n)) {
      if (n.name.text === 'length') return `len(${e(n.expression)})`;
      if (n.questionDotToken) fail('Optional chaining is not supported', n);
      return `${e(n.expression)}.${name(n.name)}`;
    }
    if (ts.isElementAccessExpression(n)) {
      if (n.questionDotToken) fail('Optional chaining is not supported', n);
      return `${e(n.expression)}[${e(n.argumentExpression)}]`;
    }
    if (ts.isPrefixUnaryExpression(n)) {
      if (n.operator === ts.SyntaxKind.ExclamationToken) return `(not ${e(n.operand)})`;
      if (n.operator === ts.SyntaxKind.MinusToken) return `(-${e(n.operand)})`;
      if (n.operator === ts.SyntaxKind.PlusToken) return e(n.operand);
      fail('Unsupported prefix operator', n);
    }
    if (ts.isConditionalExpression(n)) return `(${e(n.whenTrue)} if ${e(n.condition)} else ${e(n.whenFalse)})`;
    if (ts.isBinaryExpression(n)) {
      const k = n.operatorToken.kind, S = ts.SyntaxKind;
      const ops = {[S.PlusToken]: '+', [S.MinusToken]: '-', [S.AsteriskToken]: '*', [S.SlashToken]: '/', [S.PercentToken]: '%',
        [S.LessThanToken]: '<', [S.LessThanEqualsToken]: '<=', [S.GreaterThanToken]: '>', [S.GreaterThanEqualsToken]: '>=',
        [S.EqualsEqualsEqualsToken]: '==', [S.ExclamationEqualsEqualsToken]: '!=', [S.AmpersandAmpersandToken]: 'and',
        [S.BarBarToken]: 'or', [S.GreaterThanGreaterThanToken]: '>>', [S.LessThanLessThanToken]: '<<',
        [S.AmpersandToken]: '&', [S.BarToken]: '|', [S.CaretToken]: '^', [S.AsteriskAsteriskToken]: '**'};
      if (!(k in ops)) fail('Unsupported binary operator ' + n.operatorToken.getText(source), n);
      return `(${e(n.left)} ${ops[k]} ${e(n.right)})`;
    }
    if (ts.isArrowFunction(n) || ts.isFunctionExpression(n)) {
      if (!ts.isBlock(n.body) && n.parameters.every(p => ts.isIdentifier(p.name) && !p.initializer && !p.dotDotDotToken))
        return `(lambda ${n.parameters.map(p => name(p.name)).join(', ')}: ${e(n.body)})`;
      fail('Nested function bodies are not lowered', n);
    }
    if (ts.isNewExpression(n)) {
      const ctor = ts.isIdentifier(n.expression) ? n.expression.text : '';
      const args = n.arguments || [];
      if (ctor === 'Set') return args.length ? `set(${e(args[0])})` : 'set()';
      if (ctor === 'Map' && !args.length) return '{}';
      if (ctor === 'Array' && args.length === 1) return `([0] * ${e(args[0])})`;
      fail(`Constructor '${ctor || 'expression'}' has no documented cost`, n);
    }
    if (ts.isCallExpression(n)) return call(n, hoisted);
    fail('Unsupported expression: ' + ts.SyntaxKind[n.kind], n);
  }

  function constantComparator(n) {
    const f = unwrap(n);
    if (!(ts.isArrowFunction(f) && !ts.isBlock(f.body))) return false;
    let ok = true;
    (function visit(x) {
      if (ts.isCallExpression(x) || ts.isNewExpression(x) || ts.isFunctionLike(x) && x !== f) ok = false;
      ts.forEachChild(x, visit);
    })(f.body);
    return ok;
  }

  function call(n, hoisted) {
    const e = x => expr(x, hoisted);
    const args = n.arguments;
    if (n.questionDotToken || args.some(a => ts.isSpreadElement(a))) fail('Unsupported call form', n);
    const callee = unwrap(n.expression);
    if (ts.isPropertyAccessExpression(callee)) {
      const receiver = unwrap(callee.expression), method = callee.name.text;
      if (ts.isIdentifier(receiver) && receiver.text === 'Math') {
        if (method === 'floor' && args.length === 1) {
          const inner = unwrap(args[0]);
          if (ts.isBinaryExpression(inner) && inner.operatorToken.kind === ts.SyntaxKind.SlashToken) return `(${e(inner.left)} // ${e(inner.right)})`;
          return `int(${e(args[0])})`;
        }
        if (['max', 'min'].includes(method) && args.length >= 2) return `${method}(${args.map(e).join(', ')})`;
        if (method === 'abs' && args.length === 1) return `abs(${e(args[0])})`;
        fail(`Math.${method} is not lowered`, n);
      }
      const r = e(receiver);
      switch (method) {
        case 'push': if (args.length === 1) return `${r}.append(${e(args[0])})`; break;
        case 'pop': if (!args.length) return `${r}.pop()`; break;
        case 'shift': if (!args.length) return `${r}.pop(0)`; break;
        case 'unshift': if (args.length === 1) return `${r}.insert(0, ${e(args[0])})`; break;
        case 'includes': if (args.length === 1) return `(${e(args[0])} in ${r})`; break;
        case 'has': if (args.length === 1) return `(${e(args[0])} in ${r})`; break;
        case 'indexOf': if (args.length === 1) return `${r}.index(${e(args[0])})`; break;
        case 'add': if (args.length === 1) return `${r}.add(${e(args[0])})`; break;
        case 'get': if (args.length === 1) return `${r}.get(${e(args[0])})`; break;
        case 'slice':
          if (args.length === 0) return `${r}[:]`;
          if (args.length === 1) return `${r}[${e(args[0])}:]`;
          if (args.length === 2) return `${r}[${e(args[0])}:${e(args[1])}]`;
          break;
        case 'sort':
          if (args.length === 0 || (args.length === 1 && constantComparator(args[0]))) return `${r}.sort()`;
          fail('A sort comparator with a non-constant body has no documented cost', n);
          break;
        case 'concat': if (args.length >= 1) return `(${[r, ...args.map(e)].join(' + ')})`; break;
        default: break;
      }
      fail(`Method '${method}' has no documented lowering`, n);
    }
    return `${e(callee)}(${args.map(e).join(', ')})`;
  }

  const emit = (indent, text, node) => { if (++statements > 400) fail('Statement limit reached', node); out.push([indent, text, lineOf(node)]); };

  function writes(node, names) {
    let found = false;
    (function visit(x) {
      if (found) return;
      if (ts.isBinaryExpression(x) && x.operatorToken.kind >= ts.SyntaxKind.FirstAssignment && x.operatorToken.kind <= ts.SyntaxKind.LastAssignment
        && ts.isIdentifier(unwrap(x.left)) && names.has(unwrap(x.left).text)) found = true;
      if (isIncrement(x) && ts.isIdentifier(unwrap(x.operand)) && names.has(unwrap(x.operand).text)) found = true;
      if (ts.isVariableDeclaration(x) && ts.isIdentifier(x.name) && names.has(x.name.text)) found = true;
      ts.forEachChild(x, visit);
    })(node);
    return found;
  }

  function simple(n, indent) {
    // One JS statement that becomes one Python statement (plus hoisted increments).
    const before = [], after = [];
    const hoisted = hoist(n, before, after);
    const flush = list => list.forEach(t => emit(indent, t, n));
    let text;
    if (ts.isExpressionStatement(n)) {
      const x = unwrap(n.expression);
      if (isIncrement(x)) {
        if (!ts.isIdentifier(unwrap(x.operand))) fail('Increment of a non-identifier', x);
        emit(indent, `${name(unwrap(x.operand))} ${x.operator === ts.SyntaxKind.PlusPlusToken ? '+' : '-'}= 1`, n);
        return;
      }
      if (ts.isBinaryExpression(x) && x.operatorToken.kind >= ts.SyntaxKind.FirstAssignment && x.operatorToken.kind <= ts.SyntaxKind.LastAssignment) {
        const S = ts.SyntaxKind;
        const aug = {[S.EqualsToken]: '=', [S.PlusEqualsToken]: '+=', [S.MinusEqualsToken]: '-=', [S.AsteriskEqualsToken]: '*=',
          [S.SlashEqualsToken]: '/=', [S.GreaterThanGreaterThanEqualsToken]: '>>=', [S.LessThanLessThanEqualsToken]: '<<=', [S.PercentEqualsToken]: '%='}[x.operatorToken.kind];
        if (!aug) fail('Unsupported assignment operator', x);
        const left = unwrap(x.left);
        if (!(ts.isIdentifier(left) || ts.isElementAccessExpression(left))) fail('Unsupported assignment target', x);
        text = `${expr(left, hoisted)} ${aug} ${expr(x.right, hoisted)}`;
      } else if (ts.isCallExpression(x) && ts.isPropertyAccessExpression(unwrap(x.expression)) && unwrap(x.expression).name.text === 'set'
        && x.arguments.length === 2) {
        text = `${expr(unwrap(x.expression).expression, hoisted)}[${expr(x.arguments[0], hoisted)}] = ${expr(x.arguments[1], hoisted)}`;
      } else {
        text = expr(x, hoisted);
      }
    } else if (ts.isReturnStatement(n)) {
      text = n.expression ? `return ${expr(n.expression, hoisted)}` : 'return None';
      if (after.length) fail('An increment after return cannot be ordered', n);
    } else if (ts.isThrowStatement(n)) {
      text = 'raise ValueError()';
    } else {
      fail('Unsupported statement: ' + ts.SyntaxKind[n.kind], n);
    }
    flush(before); emit(indent, text, n); flush(after);
  }

  function block(list, indent) {
    if (!list.length) { out.push([indent, 'pass', null]); return; }
    for (const st of list) statement(st, indent);
  }
  const body = st => ts.isBlock(st) ? st.statements : [st];

  function statement(n, indent) {
    if (ts.isBlock(n)) return block(n.statements, indent);
    if (ts.isEmptyStatement(n)) return;
    if (ts.isVariableStatement(n)) {
      if (!(n.declarationList.flags & (ts.NodeFlags.Let | ts.NodeFlags.Const))) fail('var declarations are not lowered', n);
      for (const d of n.declarationList.declarations) {
        if (!ts.isIdentifier(d.name)) fail('Destructuring is not lowered', d);
        const before = [], after = [];
        const hoisted = d.initializer ? hoist(d.initializer, before, after) : [];
        before.forEach(t => emit(indent, t, n));
        emit(indent, `${name(d.name)} = ${d.initializer ? expr(d.initializer, hoisted) : 'None'}`, n);
        after.forEach(t => emit(indent, t, n));
      }
      return;
    }
    if (ts.isIfStatement(n)) {
      emit(indent, `if ${expr(n.expression)}:`, n);
      block(body(n.thenStatement), indent + 1);
      let other = n.elseStatement;
      while (other && ts.isIfStatement(other)) {
        emit(indent, `elif ${expr(other.expression)}:`, other);
        block(body(other.thenStatement), indent + 1);
        other = other.elseStatement;
      }
      if (other) { emit(indent, 'else:', other); block(body(other), indent + 1); }
      return;
    }
    if (ts.isWhileStatement(n)) {
      emit(indent, `while ${expr(n.expression)}:`, n);
      block(body(n.statement), indent + 1);
      return;
    }
    if (ts.isForOfStatement(n)) {
      if (n.awaitModifier || !ts.isVariableDeclarationList(n.initializer) || n.initializer.declarations.length !== 1) fail('Unsupported for-of loop', n);
      emit(indent, `for ${name(n.initializer.declarations[0].name)} in ${expr(n.expression)}:`, n);
      block(body(n.statement), indent + 1);
      return;
    }
    if (ts.isForStatement(n)) {
      const init = n.initializer, cond = n.condition && unwrap(n.condition), inc = n.incrementor && unwrap(n.incrementor);
      if (!init || !ts.isVariableDeclarationList(init) || init.declarations.length !== 1 || !cond || !inc) fail('Unsupported for loop', n);
      const d = init.declarations[0];
      if (!ts.isIdentifier(d.name) || !d.initializer) fail('Unsupported for loop binding', n);
      const index = d.name.text;
      const ascending = isIncrement(inc) && inc.operator === ts.SyntaxKind.PlusPlusToken && ts.isIdentifier(unwrap(inc.operand)) && unwrap(inc.operand).text === index;
      if (!ascending || !ts.isBinaryExpression(cond) || !ts.isIdentifier(unwrap(cond.left)) || unwrap(cond.left).text !== index
        || ![ts.SyntaxKind.LessThanToken, ts.SyntaxKind.LessThanEqualsToken].includes(cond.operatorToken.kind)) fail('Only ascending unit-step counting loops are lowered', n);
      const boundNames = new Set([index]);
      (function visit(x) { if (ts.isIdentifier(x)) boundNames.add(x.text); ts.forEachChild(x, visit); })(cond.right);
      if (writes(n.statement, boundNames)) fail('The loop counter or its bound is written inside the loop', n);
      let mutatesBound = false;
      (function visit(x) {
        if (ts.isCallExpression(x) && ts.isPropertyAccessExpression(unwrap(x.expression))) {
          const recv = unwrap(unwrap(x.expression).expression);
          if (ts.isIdentifier(recv) && boundNames.has(recv.text) && !['includes', 'has', 'get', 'indexOf', 'slice'].includes(unwrap(x.expression).name.text)) mutatesBound = true;
        }
        ts.forEachChild(x, visit);
      })(n.statement);
      if (mutatesBound) fail('The loop bound may change inside the loop', n);
      const upper = cond.operatorToken.kind === ts.SyntaxKind.LessThanEqualsToken ? `(${expr(cond.right)} + 1)` : expr(cond.right);
      const start = expr(d.initializer);
      emit(indent, start === '0' ? `for ${name(d.name)} in range(${upper}):` : `for ${name(d.name)} in range(${start}, ${upper}):`, n);
      block(body(n.statement), indent + 1);
      return;
    }
    if (ts.isBreakStatement(n) || ts.isContinueStatement(n)) {
      if (n.label) fail('Labelled jumps are not lowered', n);
      emit(indent, ts.isBreakStatement(n) ? 'break' : 'continue', n);
      return;
    }
    if (ts.isFunctionDeclaration(n)) fail('Nested function declarations are not lowered', n);
    return simple(n, indent);
  }

  try {
    if (fn.asteriskToken) fail('Generators are not lowered', fn);
    if (fn.modifiers && fn.modifiers.some(m => m.kind === ts.SyntaxKind.AsyncKeyword)) fail('Async functions are not lowered', fn);
    const params = fn.parameters.map(p => {
      if (!ts.isIdentifier(p.name) || p.dotDotDotToken) fail('Only simple parameters are lowered', p);
      return p;
    });
    const fname = fn.name && ts.isIdentifier(fn.name) ? name(fn.name) : 'anonymous_function';
    const annotations = {};
    for (const p of params) { const a = annotationOf(ts, p.type, source); if (a) annotations[name(p.name)] = a; }
    const header = `def ${fname}(${params.map(p => name(p.name) + (p.initializer ? '=' + expr(p.initializer) : '')).join(', ')}):`;
    out.push([0, header, lineOf(fn)]);
    if (ts.isBlock(fn.body)) block(fn.body.statements, 1);
    else { const before = [], after = []; const h = hoist(fn.body, before, after); if (before.length || after.length) fail('Increments in an expression body', fn.body); out.push([1, `return ${expr(fn.body, h)}`, lineOf(fn.body)]); }
    const lines = out.map(([indent, text]) => '    '.repeat(indent) + text);
    const lineMap = out.map(([, , tsLine], i) => [i + 1, tsLine]).filter(([, l]) => l !== null);
    return {version: VERSION, status: 'lowered', function: fname, source: lines.join('\n') + '\n', line_map: lineMap, annotations};
  } catch (error) {
    if (error instanceof Unsupported) return {version: VERSION, status: 'unsupported', reason: error.message.slice(0, 200), line: error.line};
    throw error;
  }
}

module.exports = {lower, VERSION};
