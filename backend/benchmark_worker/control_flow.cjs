'use strict';
// Lowers one JS/TS function into the language-neutral flow IR (samanvaya-flow-ir-v2).
// The single analysis for every language lives in
// backend/intelligence/algorithms/discovery/control_flow.py: it validates this IR and
// builds the CFG, reaching definitions and may-alias effects. Constructs outside the IR
// are emitted as 'unknown' with a reason and conservative facts. Nothing is executed.

const VERSION = 'samanvaya-flow-ir-v2';
const LIMIT = 96;

class Unsupported extends Error {}
class Limit extends Error {}

function statements(ts, fn, source, language) {
  const K = ts.SyntaxKind;
  let count = 0;
  const declared = new Set(fn.parameters.filter(p => ts.isIdentifier(p.name)).map(p => p.name.text));
  const line = n => source.getLineAndCharacterOfPosition(n.getStart(source)).line + 1;
  const end = n => Math.max(line(n), source.getLineAndCharacterOfPosition(Math.max(0, n.end - 1)).line + 1);
  const tick = () => { if (++count > LIMIT) throw new Limit(); };
  const LOGICAL = new Set([K.AmpersandAmpersandToken, K.BarBarToken, K.QuestionQuestionToken]);
  const LOGICAL_ASSIGN = new Set([K.AmpersandAmpersandEqualsToken, K.BarBarEqualsToken, K.QuestionQuestionEqualsToken]);
  const COMPARISON = new Set([K.LessThanToken, K.LessThanEqualsToken, K.GreaterThanToken, K.GreaterThanEqualsToken,
    K.EqualsEqualsToken, K.EqualsEqualsEqualsToken, K.ExclamationEqualsToken, K.ExclamationEqualsEqualsToken,
    K.InstanceOfKeyword, K.InKeyword]);
  const OPERATORS = {[K.PlusEqualsToken]: 'add', [K.MinusEqualsToken]: 'sub', [K.AsteriskEqualsToken]: 'mul',
    [K.BarEqualsToken]: 'or', [K.AmpersandEqualsToken]: 'and', [K.CaretEqualsToken]: 'xor'};
  const isAssignment = k => k >= K.FirstAssignment && k <= K.LastAssignment;

  const strip = x => {
    while (x && (ts.isParenthesizedExpression(x) || ts.isAsExpression(x) || ts.isNonNullExpression(x) ||
                 ts.isTypeAssertionExpression(x) || (ts.isSatisfiesExpression && ts.isSatisfiesExpression(x)))) x = x.expression;
    return x;
  };
  const facts = () => ({reads: new Set(), writes: new Set(), may: new Set(), assigns: [], effects: []});
  function doc(f) {
    const names = new Set([...f.reads, ...f.writes, ...f.may]);
    if (names.size > 64 || [...names].some(n => n.length > 128) || f.assigns.length > 64 || f.effects.length > 64) throw new Limit();
    return {reads: [...f.reads].sort(), writes: [...f.writes].sort(), may_writes: [...f.may].filter(n => !f.writes.has(n)).sort(),
      assigns: f.assigns, effects: f.effects};
  }
  // Identifiers an expression loads (conservatively; property names and types are not reads).
  function namesIn(node) {
    const out = new Set();
    (function visit(x) {
      if (!x || ts.isTypeNode(x)) return;
      if (ts.isIdentifier(x)) { if (x.text !== 'undefined') out.add(x.text); return; }
      if (x.kind === K.ThisKeyword) { out.add('this'); return; }
      if (ts.isPropertyAccessExpression(x)) { visit(x.expression); return; }
      if (ts.isPropertyAssignment(x)) { if (ts.isComputedPropertyName(x.name)) visit(x.name); visit(x.initializer); return; }
      if (ts.isShorthandPropertyAssignment(x)) { out.add(x.name.text); return; }
      ts.forEachChild(x, visit);
    })(node);
    return [...out].sort();
  }
  function literalKind(node) {
    const kinds = new Set();
    let opaque = false;
    (function visit(x) {
      if (!x || opaque) return;
      if (ts.isIdentifier(x) || ts.isCallExpression(x) || ts.isPropertyAccessExpression(x) || ts.isElementAccessExpression(x)) { opaque = true; return; }
      if (ts.isNumericLiteral(x) || ts.isBigIntLiteral(x)) kinds.add('float');
      else if (ts.isStringLiteral(x) || ts.isNoSubstitutionTemplateLiteral(x)) kinds.add('str');
      else ts.forEachChild(x, visit);
    })(node);
    if (opaque || kinds.size !== 1) return null;
    return [...kinds][0];
  }
  // The names an object may come from: the root of a property/element chain.
  function ref(expression) {
    let x = strip(expression), element = false;
    while (x && (ts.isPropertyAccessExpression(x) || ts.isElementAccessExpression(x))) { x = strip(x.expression); element = true; }
    if (x && ts.isIdentifier(x)) return {names: [x.text], element};
    if (x && x.kind === K.ThisKeyword) return {names: ['this'], element};
    return null;
  }
  function call(node, construct) {
    const list = Array.from(node.arguments || []);
    const args = list.map(a => namesIn(ts.isSpreadElement(a) ? a.expression : a));
    const common = {args, keywords: {}, starred: list.some(a => ts.isSpreadElement(a))};
    const callee = strip(node.expression);
    if (ts.isIdentifier(callee)) return {kind: 'call', callee: callee.text, construct: !!construct, ...common};
    if (!construct && ts.isPropertyAccessExpression(callee)) {
      const receiver = ref(callee.expression);
      if (receiver) return {kind: 'method', receiver, method: callee.name.text, ...common};
    }
    return {kind: 'call', callee: null, construct: !!construct, ...common, args: [...args, namesIn(callee)]};
  }
  function sourceOf(expression) {
    const x = strip(expression);
    if (ts.isIdentifier(x)) return x.text === 'undefined' ? {kind: 'value', constant: 'none', names: []} : {kind: 'name', names: [x.text]};
    if (x.kind === K.ThisKeyword) return {kind: 'name', names: ['this']};
    if (ts.isPropertyAccessExpression(x) || ts.isElementAccessExpression(x)) {
      const r = ref(x);
      if (r) return {kind: 'element', names: r.names, of: null};
    }
    if (ts.isArrayLiteralExpression(x)) return {kind: 'container', container: 'list', names: namesIn(x)};
    if (ts.isObjectLiteralExpression(x)) return {kind: 'container', container: 'object', names: namesIn(x)};
    if (ts.isStringLiteral(x) || ts.isNoSubstitutionTemplateLiteral(x) || ts.isTemplateExpression(x)) return {kind: 'value', constant: 'str', names: []};
    if (ts.isNumericLiteral(x) || ts.isBigIntLiteral(x)) return {kind: 'value', constant: 'float', names: []};
    if (x.kind === K.TrueKeyword || x.kind === K.FalseKeyword) return {kind: 'value', constant: 'bool', names: []};
    if (x.kind === K.NullKeyword) return {kind: 'value', constant: 'none', names: []};
    if (ts.isCallExpression(x)) return {kind: 'call', call: call(x, false)};
    if (ts.isNewExpression(x)) return {kind: 'call', call: call(x, true)};
    if (ts.isTypeOfExpression(x)) return {kind: 'value', constant: 'str', names: []};
    if (ts.isConditionalExpression(x)) return {kind: 'choice', names: namesIn(x)};
    if (ts.isBinaryExpression(x)) {
      const k = x.operatorToken.kind;
      if (LOGICAL.has(k)) return {kind: 'choice', names: namesIn(x)};
      if (COMPARISON.has(k)) return {kind: 'value', constant: 'bool', names: []};
      if (k === K.EqualsToken) return sourceOf(x.right);
    }
    if (ts.isPrefixUnaryExpression(x) && x.operator === K.ExclamationToken) return {kind: 'value', constant: 'bool', names: []};
    return {kind: 'value', constant: literalKind(x), names: namesIn(x)};
  }

  function assignment(node, f, conditional) {
    const k = node.operatorToken.kind, left = strip(node.left);
    expr(node.right, f, conditional);
    if (ts.isIdentifier(left)) {
      const name = left.text;
      if (k === K.EqualsToken) {
        (conditional ? f.may : f.writes).add(name);
        f.assigns.push({target: name, may: conditional, source: sourceOf(node.right)});
      } else if (LOGICAL_ASSIGN.has(k)) {
        f.reads.add(name);
        f.may.add(name);
        f.assigns.push({target: name, may: true, source: sourceOf(node.right)});
      } else {
        const values = namesIn(node.right), operator = OPERATORS[k] || 'other';
        f.reads.add(name);
        (conditional ? f.may : f.writes).add(name);
        f.effects.push({kind: 'augment', receiver: {names: [name], element: false}, operator, values});
        f.assigns.push({target: name, may: conditional, source: {kind: 'augment', names: [name], values, operator}});
      }
      return;
    }
    if (ts.isPropertyAccessExpression(left) || ts.isElementAccessExpression(left)) {
      storeInto(left, namesIn(node.right), f, conditional);
      return;
    }
    throw new Unsupported('Destructuring assignment');
  }
  function storeInto(target, values, f, conditional) {
    expr(target.expression, f, conditional);
    if (ts.isElementAccessExpression(target)) expr(target.argumentExpression, f, conditional);
    const receiver = ref(target.expression);
    if (!receiver) throw new Unsupported('Store into a computed object');
    f.effects.push({kind: 'store', receiver, values});
  }
  function expr(node, f, conditional) {
    if (!node || ts.isTypeNode(node)) return;
    if (ts.isFunctionLike(node) || ts.isClassLike(node)) throw new Unsupported('Nested function or class expression');
    if (ts.isAwaitExpression(node) || ts.isYieldExpression(node)) throw new Unsupported('await or yield expression');
    if (ts.isTaggedTemplateExpression(node)) throw new Unsupported('Tagged template expression');
    if (ts.isIdentifier(node)) { if (node.text !== 'undefined') f.reads.add(node.text); return; }
    if (node.kind === K.ThisKeyword) { f.reads.add('this'); return; }
    if (ts.isPropertyAccessExpression(node)) { expr(node.expression, f, conditional || !!node.questionDotToken); return; }
    if (ts.isConditionalExpression(node)) {
      expr(node.condition, f, conditional); expr(node.whenTrue, f, true); expr(node.whenFalse, f, true);
      return;
    }
    if (ts.isBinaryExpression(node)) {
      const k = node.operatorToken.kind;
      if (LOGICAL.has(k)) { expr(node.left, f, conditional); expr(node.right, f, true); return; }
      if (isAssignment(k)) { assignment(node, f, conditional); return; }
    }
    if ((ts.isPrefixUnaryExpression(node) || ts.isPostfixUnaryExpression(node)) &&
        (node.operator === K.PlusPlusToken || node.operator === K.MinusMinusToken)) {
      const target = strip(node.operand);
      if (ts.isIdentifier(target)) {
        const name = target.text, operator = node.operator === K.PlusPlusToken ? 'add' : 'sub';
        f.reads.add(name);
        (conditional ? f.may : f.writes).add(name);
        f.effects.push({kind: 'augment', receiver: {names: [name], element: false}, operator, values: []});
        f.assigns.push({target: name, may: conditional, source: {kind: 'augment', names: [name], values: [], operator}});
        return;
      }
      if (ts.isPropertyAccessExpression(target) || ts.isElementAccessExpression(target)) { storeInto(target, [], f, conditional); return; }
      throw new Unsupported('Increment of a computed target');
    }
    if (ts.isDeleteExpression(node)) {
      const target = strip(node.expression);
      if (ts.isPropertyAccessExpression(target) || ts.isElementAccessExpression(target)) { storeInto(target, [], f, conditional); return; }
      throw new Unsupported('delete of a computed target');
    }
    if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
      expr(node.expression, f, conditional || !!node.questionDotToken);
      for (const a of node.arguments || []) expr(a, f, conditional);
      f.effects.push(call(node, ts.isNewExpression(node)));
      return;
    }
    if (ts.isObjectLiteralExpression(node)) {
      for (const p of node.properties) {
        if (ts.isPropertyAssignment(p)) { if (ts.isComputedPropertyName(p.name)) expr(p.name.expression, f, conditional); expr(p.initializer, f, conditional); }
        else if (ts.isShorthandPropertyAssignment(p)) f.reads.add(p.name.text);
        else if (ts.isSpreadAssignment(p)) expr(p.expression, f, conditional);
        else throw new Unsupported('Object literal method or accessor');
      }
      return;
    }
    ts.forEachChild(node, child => expr(child, f, conditional));
  }
  function flatten(op, node) {
    const x = strip(node);
    if (ts.isBinaryExpression(x) && x.operatorToken.kind === op) return [...flatten(op, x.left), ...flatten(op, x.right)];
    return [x];
  }
  function leaf(node) {
    tick();
    const f = facts();
    expr(node, f, false);
    return {op: 'test', line: line(node), end: end(node), ...doc(f)};
  }
  function condition(node) {
    const x = strip(node);
    if (ts.isBinaryExpression(x) && (x.operatorToken.kind === K.AmpersandAmpersandToken || x.operatorToken.kind === K.BarBarToken)) {
      const op = x.operatorToken.kind === K.AmpersandAmpersandToken ? 'and' : 'or';
      return {op, operands: flatten(x.operatorToken.kind, x).map(condition)};
    }
    if (ts.isPrefixUnaryExpression(x) && x.operator === K.ExclamationToken) return {op: 'not', operand: condition(x.operand)};
    return leaf(node);
  }
  function declare(name) {
    if (declared.has(name)) throw new Unsupported(`Name '${name}' is declared more than once`);
    declared.add(name);
  }
  function declarations(list, f) {
    for (const d of list.declarations) {
      if (!ts.isIdentifier(d.name)) throw new Unsupported('Destructuring declaration');
      const name = d.name.text;
      declare(name);
      if (d.initializer) expr(d.initializer, f, false);
      f.writes.add(name);
      f.assigns.push({target: name, may: false, source: d.initializer ? sourceOf(d.initializer) : {kind: 'value', constant: 'none', names: []}});
    }
  }
  function loopVariable(initializer) {
    if (ts.isVariableDeclarationList(initializer) && initializer.declarations.length === 1 &&
        ts.isIdentifier(initializer.declarations[0].name) && !initializer.declarations[0].initializer) {
      const name = initializer.declarations[0].name.text;
      declare(name);
      return name;
    }
    const x = strip(initializer);
    return ts.isIdentifier(x) ? x.text : null;
  }
  function conservative(node) {
    const f = facts();
    namesIn(node).forEach(n => f.reads.add(n));
    (function visit(x) {
      if (!x) return;
      if ((ts.isVariableDeclaration(x) || ts.isParameter(x) || ts.isBindingElement(x)) && ts.isIdentifier(x.name)) f.may.add(x.name.text);
      if (ts.isBinaryExpression(x) && isAssignment(x.operatorToken.kind) && ts.isIdentifier(strip(x.left))) f.may.add(strip(x.left).text);
      if ((ts.isPrefixUnaryExpression(x) || ts.isPostfixUnaryExpression(x)) && ts.isIdentifier(strip(x.operand))) f.may.add(strip(x.operand).text);
      ts.forEachChild(x, visit);
    })(node);
    const named = [...new Set([...f.reads, ...f.may])].sort();
    f.assigns = [...f.may].sort().map(target => ({target, may: true, source: {kind: 'unpack', names: named}}));
    f.effects = [{kind: 'call', callee: null, construct: false, args: [named], keywords: {}, starred: false}];
    return doc(f);
  }
  function group(node) { return ts.isBlock(node) ? Array.from(node.statements, lower) : [lower(node)]; }
  function lower(node) {
    tick();
    const base = {line: line(node), end: end(node), body: [], otherwise: []};
    try {
      return {...base, ...shape(node)};
    } catch (error) {
      if (!(error instanceof Unsupported)) throw error;
      return {...base, op: 'unknown', reason: String(error.message).slice(0, 160), ...conservative(node)};
    }
  }
  function shape(node) {
    const f = facts();
    if (ts.isIfStatement(node)) {
      return {op: 'branch', condition: condition(node.expression), body: group(node.thenStatement),
        otherwise: node.elseStatement ? group(node.elseStatement) : [], ...doc(f)};
    }
    if (ts.isWhileStatement(node)) return {op: 'loop', condition: condition(node.expression), body: group(node.statement), otherwise: [], ...doc(f)};
    if (ts.isForOfStatement(node) || ts.isForInStatement(node)) {
      if (node.awaitModifier) throw new Unsupported('for await loop');
      const name = loopVariable(node.initializer);
      if (!name) throw new Unsupported('Loop target pattern');
      const header = leaf(node.expression);
      tick();
      const bound = facts();
      bound.writes.add(name);
      bound.assigns.push({target: name, may: false, source: ts.isForInStatement(node)
        ? {kind: 'value', constant: 'str', names: []} : {kind: 'element', names: namesIn(node.expression), of: null}});
      // The target is defined only on an iteration edge.
      const bind = {op: 'bind', line: line(node), end: line(node), body: [], otherwise: [], ...doc(bound)};
      return {op: 'loop', condition: header, body: [bind, ...group(node.statement)], otherwise: [], ...doc(f)};
    }
    if (ts.isForStatement(node)) {
      let init = null, update = null;
      if (node.initializer) {
        tick();
        const fi = facts();
        if (ts.isVariableDeclarationList(node.initializer)) declarations(node.initializer, fi); else expr(node.initializer, fi, false);
        init = {op: 'simple', line: line(node.initializer), end: end(node.initializer), body: [], otherwise: [], ...doc(fi)};
      }
      let test;
      if (node.condition) test = condition(node.condition);
      else { tick(); test = {op: 'test', line: line(node), end: line(node), ...doc(facts())}; }
      if (node.incrementor) {
        tick();
        const fu = facts();
        expr(node.incrementor, fu, false);
        update = {op: 'simple', line: line(node.incrementor), end: end(node.incrementor), body: [], otherwise: [], ...doc(fu)};
      }
      return {op: 'loop', init, condition: test, update, body: group(node.statement), otherwise: [], ...doc(f)};
    }
    if (ts.isReturnStatement(node)) { expr(node.expression, f, false); return {op: 'return', ...doc(f)}; }
    if (ts.isThrowStatement(node)) { expr(node.expression, f, false); return {op: 'raise', ...doc(f)}; }
    if (ts.isBreakStatement(node) || ts.isContinueStatement(node)) {
      if (node.label) throw new Unsupported('Labelled jump');
      return {op: ts.isBreakStatement(node) ? 'break' : 'continue', ...doc(f)};
    }
    if (ts.isVariableStatement(node)) { declarations(node.declarationList, f); return {op: 'simple', ...doc(f)}; }
    if (ts.isExpressionStatement(node)) { expr(node.expression, f, false); return {op: 'simple', ...doc(f)}; }
    if (ts.isEmptyStatement(node)) return {op: 'simple', ...doc(f)};
    if (ts.isBlock(node)) return {op: 'sequence', body: Array.from(node.statements, lower), ...doc(f)};
    throw new Unsupported(`${K[node.kind]} statement`);
  }

  try {
    if (fn.body && ts.isBlock(fn.body)) return {version: VERSION, language, status: 'lowered', statements: Array.from(fn.body.statements, lower)};
    if (fn.body) {
      // An expression-bodied arrow function is one return.
      tick();
      const f = facts();
      expr(fn.body, f, false);
      return {version: VERSION, language, status: 'lowered',
        statements: [{op: 'return', line: line(fn.body), end: end(fn.body), body: [], otherwise: [], ...doc(f)}]};
    }
    return {version: VERSION, language, status: 'unsupported', reason: 'The function has no body'};
  } catch (error) {
    if (error instanceof Limit || error instanceof RangeError) return {version: VERSION, language, status: 'unsupported', reason: 'control-flow limit'};
    if (error instanceof Unsupported) return {version: VERSION, language, status: 'unsupported', reason: String(error.message).slice(0, 160)};
    throw error;
  }
}

module.exports = {statements, VERSION};
