'use strict';
// Lowers JavaScript/TypeScript source to the shared samanvaya-ir/1 semantic IR.
// Parse-only: the pinned TypeScript compiler builds a syntax tree; nothing is
// transpiled for execution, imported or evaluated (I-16). Complexity is NOT
// decided here; the shared Python engine consumes this IR for every language.
const crypto = require('crypto');
const ts = require('typescript');

const IR_VERSION = 'samanvaya-ir/1';
const MAX_FUNCTIONS = 256;
const MAX_NODES = 60000;

const BINOPS = new Map([
  [ts.SyntaxKind.PlusToken, '+'], [ts.SyntaxKind.MinusToken, '-'], [ts.SyntaxKind.AsteriskToken, '*'],
  [ts.SyntaxKind.SlashToken, '/'], [ts.SyntaxKind.PercentToken, '%'], [ts.SyntaxKind.AsteriskAsteriskToken, '**'],
  [ts.SyntaxKind.LessThanLessThanToken, '<<'], [ts.SyntaxKind.GreaterThanGreaterThanToken, '>>'],
  [ts.SyntaxKind.GreaterThanGreaterThanGreaterThanToken, '>>'], [ts.SyntaxKind.AmpersandToken, '&'],
  [ts.SyntaxKind.BarToken, '|'], [ts.SyntaxKind.CaretToken, '^'],
]);
const CMPOPS = new Map([
  [ts.SyntaxKind.LessThanToken, '<'], [ts.SyntaxKind.LessThanEqualsToken, '<='], [ts.SyntaxKind.GreaterThanToken, '>'],
  [ts.SyntaxKind.GreaterThanEqualsToken, '>='], [ts.SyntaxKind.EqualsEqualsEqualsToken, '=='],
  [ts.SyntaxKind.EqualsEqualsToken, '=='], [ts.SyntaxKind.ExclamationEqualsEqualsToken, '!='],
  [ts.SyntaxKind.ExclamationEqualsToken, '!='], [ts.SyntaxKind.InKeyword, 'in'], [ts.SyntaxKind.InstanceOfKeyword, 'is'],
]);
const ASSIGNOPS = new Map([
  [ts.SyntaxKind.EqualsToken, null], [ts.SyntaxKind.PlusEqualsToken, '+'], [ts.SyntaxKind.MinusEqualsToken, '-'],
  [ts.SyntaxKind.AsteriskEqualsToken, '*'], [ts.SyntaxKind.SlashEqualsToken, '/'], [ts.SyntaxKind.PercentEqualsToken, '%'],
  [ts.SyntaxKind.GreaterThanGreaterThanEqualsToken, '>>'], [ts.SyntaxKind.LessThanLessThanEqualsToken, '<<'],
  [ts.SyntaxKind.GreaterThanGreaterThanGreaterThanEqualsToken, '>>'],
]);

function lowerModule(sourceText, filePath) {
  const kind = /\.tsx$/i.test(filePath) ? ts.ScriptKind.TSX : /\.jsx$/i.test(filePath) ? ts.ScriptKind.JSX :
    /\.(ts|mts|cts)$/i.test(filePath) ? ts.ScriptKind.TS : ts.ScriptKind.JS;
  const language = (kind === ts.ScriptKind.TS || kind === ts.ScriptKind.TSX) ? 'typescript' : 'javascript';
  const module = {
    ir_version: IR_VERSION, language, path: filePath,
    source_sha256: crypto.createHash('sha256').update(sourceText, 'utf8').digest('hex'),
    truncated: false, imports: {}, module_bindings: [], classes: {}, functions: {}, diagnostics: [],
  };
  if (Buffer.byteLength(sourceText, 'utf8') > 200000) {
    module.diagnostics.push({kind: 'SizeLimit', line: 0, message: 'Source size limit'});
    return module;
  }
  const source = ts.createSourceFile(filePath, sourceText, ts.ScriptTarget.ES2022, true, kind);
  for (const d of source.parseDiagnostics.slice(0, 16)) {
    module.diagnostics.push({kind: 'SyntaxError', line: source.getLineAndCharacterOfPosition(d.start || 0).line + 1,
      message: 'TypeScript parser reported invalid source (diagnostic ' + d.code + ').'});
  }
  if (module.diagnostics.length) return module;
  const lineOf = n => source.getLineAndCharacterOfPosition(n.getStart(source)).line + 1;
  const endOf = n => source.getLineAndCharacterOfPosition(Math.max(0, n.end - 1)).line + 1;
  let count = 0;
  const bump = () => { if (++count > MAX_NODES) throw new Error('IR node bound exceeded'); };

  const isFunction = n => ts.isFunctionDeclaration(n) || ts.isFunctionExpression(n) || ts.isArrowFunction(n) ||
    ts.isMethodDeclaration(n) || ts.isConstructorDeclaration(n) || ts.isGetAccessor(n) || ts.isSetAccessor(n);

  function unwrap(n) {
    while (n && (ts.isParenthesizedExpression(n) || ts.isAsExpression(n) || ts.isNonNullExpression(n) ||
      ts.isTypeAssertionExpression(n) || (ts.isSatisfiesExpression && ts.isSatisfiesExpression(n)))) n = n.expression;
    return n;
  }

  function lambdaOf(n, unsupported) {
    const params = n.parameters.map(p => ts.isIdentifier(p.name) ? p.name.text : '_');
    if (ts.isBlock(n.body)) return {k: 'lambda', line: lineOf(n), params, body: null, body_stmts: block(n.body.statements, unsupported)};
    return {k: 'lambda', line: lineOf(n), params, body: expr(n.body, unsupported)};
  }

  function expr(n, unsupported) {
    if (!n) return null;
    bump();
    n = unwrap(n);
    const line = lineOf(n);
    if (ts.isNumericLiteral(n)) return {k: 'const', line, value: Number(n.text), type: 'int'};
    if (ts.isStringLiteral(n) || ts.isNoSubstitutionTemplateLiteral(n)) return {k: 'const', line, value: n.text.slice(0, 64), type: 'str'};
    if (n.kind === ts.SyntaxKind.TrueKeyword || n.kind === ts.SyntaxKind.FalseKeyword)
      return {k: 'const', line, value: n.kind === ts.SyntaxKind.TrueKeyword, type: 'bool'};
    if (n.kind === ts.SyntaxKind.NullKeyword) return {k: 'const', line, value: null, type: 'NoneType'};
    if (ts.isIdentifier(n)) return n.text === 'undefined' ? {k: 'const', line, value: null, type: 'NoneType'} : {k: 'name', line, name: n.text};
    if (n.kind === ts.SyntaxKind.ThisKeyword) return {k: 'name', line, name: 'this'};
    if (ts.isTemplateExpression(n)) return {k: 'unknown', line, construct: 'format', parts: n.templateSpans.map(s => expr(s.expression, unsupported))};
    if (ts.isBinaryExpression(n)) {
      const op = n.operatorToken.kind;
      if (BINOPS.has(op)) return {k: 'binop', line, op: BINOPS.get(op), left: expr(n.left, unsupported), right: expr(n.right, unsupported)};
      if (CMPOPS.has(op)) return {k: 'compare', line, op: CMPOPS.get(op), left: expr(n.left, unsupported), right: expr(n.right, unsupported)};
      if (op === ts.SyntaxKind.AmpersandAmpersandToken) return {k: 'bool', line, op: 'and', values: [expr(n.left, unsupported), expr(n.right, unsupported)]};
      if (op === ts.SyntaxKind.BarBarToken || op === ts.SyntaxKind.QuestionQuestionToken)
        return {k: 'bool', line, op: 'or', values: [expr(n.left, unsupported), expr(n.right, unsupported)]};
      if (op === ts.SyntaxKind.CommaToken) return {k: 'binop', line, op: ',', left: expr(n.left, unsupported), right: expr(n.right, unsupported)};
      unsupported.push({line, construct: 'assignment_expression'});
      return {k: 'unknown', line, construct: 'assignment_expression'};
    }
    if (ts.isPrefixUnaryExpression(n)) {
      const map = {[ts.SyntaxKind.ExclamationToken]: '!', [ts.SyntaxKind.MinusToken]: '-', [ts.SyntaxKind.PlusToken]: '+', [ts.SyntaxKind.TildeToken]: '~'};
      if (map[n.operator]) return {k: 'unop', line, op: map[n.operator], operand: expr(n.operand, unsupported)};
      unsupported.push({line, construct: 'update_expression'});
      return {k: 'unknown', line, construct: 'update_expression'};
    }
    if (ts.isPostfixUnaryExpression(n)) {
      unsupported.push({line, construct: 'update_expression'});
      return {k: 'unknown', line, construct: 'update_expression'};
    }
    if (ts.isConditionalExpression(n)) return {k: 'cond', line, test: expr(n.condition, unsupported), then: expr(n.whenTrue, unsupported), else: expr(n.whenFalse, unsupported)};
    if (ts.isCallExpression(n)) return {k: 'call', line, callee: expr(n.expression, unsupported), args: n.arguments.map(a => expr(a, unsupported)), kwargs: []};
    if (ts.isNewExpression(n)) return {k: 'new', line, callee: expr(n.expression, unsupported), args: (n.arguments || []).map(a => expr(a, unsupported))};
    if (ts.isPropertyAccessExpression(n)) return {k: 'attr', line, object: expr(n.expression, unsupported), attr: n.name.text};
    if (ts.isElementAccessExpression(n)) return {k: 'index', line, object: expr(n.expression, unsupported), index: expr(n.argumentExpression, unsupported)};
    if (ts.isArrayLiteralExpression(n)) return {k: 'collection', line, ctype: 'list', items: n.elements.map(e => expr(e, unsupported))};
    if (ts.isObjectLiteralExpression(n)) {
      const items = [];
      for (const p of n.properties) {
        if (ts.isPropertyAssignment(p)) items.push({k: 'collection', line: lineOf(p), ctype: 'pair', items: [{k: 'const', line: lineOf(p), value: p.name.getText(source).slice(0, 64), type: 'str'}, expr(p.initializer, unsupported)]});
        else if (ts.isShorthandPropertyAssignment(p)) items.push({k: 'collection', line: lineOf(p), ctype: 'pair', items: [{k: 'const', line: lineOf(p), value: p.name.text, type: 'str'}, {k: 'name', line: lineOf(p), name: p.name.text}]});
        else if (ts.isSpreadAssignment(p)) items.push({k: 'spread', line: lineOf(p), value: expr(p.expression, unsupported)});
        else { unsupported.push({line: lineOf(p), construct: 'object_member'}); items.push({k: 'unknown', line: lineOf(p), construct: 'object_member'}); }
      }
      return {k: 'collection', line, ctype: 'dict', items};
    }
    if (ts.isArrowFunction(n) || ts.isFunctionExpression(n)) return lambdaOf(n, unsupported);
    if (ts.isSpreadElement(n)) return {k: 'spread', line, value: expr(n.expression, unsupported)};
    if (ts.isAwaitExpression(n)) return {k: 'unknown', line, construct: 'await', operand: expr(n.expression, unsupported)};
    if (ts.isTypeOfExpression(n)) return {k: 'unop', line, op: 'typeof', operand: expr(n.expression, unsupported)};
    unsupported.push({line, construct: ts.SyntaxKind[n.kind]});
    return {k: 'unknown', line, construct: ts.SyntaxKind[n.kind]};
  }

  function target(n, unsupported) {
    if (ts.isIdentifier(n)) return {k: 'name', line: lineOf(n), name: n.text};
    if (ts.isArrayBindingPattern(n) || ts.isArrayLiteralExpression(n)) {
      return {k: 'collection', line: lineOf(n), ctype: 'tuple', items: n.elements.map(e => {
        const inner = ts.isBindingElement(e) ? e.name : e;
        return ts.isOmittedExpression(inner) ? {k: 'name', line: lineOf(n), name: '_'} : target(inner, unsupported);
      })};
    }
    if (ts.isObjectBindingPattern(n)) return {k: 'collection', line: lineOf(n), ctype: 'tuple', items: n.elements.map(e => target(e.name, unsupported))};
    return expr(n, unsupported);
  }

  function assignmentStmt(n, unsupported) {
    const line = lineOf(n);
    if (ts.isBinaryExpression(n) && ASSIGNOPS.has(n.operatorToken.kind)) {
      return {s: 'assign', line, targets: [target(n.left, unsupported)], value: expr(n.right, unsupported), op: ASSIGNOPS.get(n.operatorToken.kind)};
    }
    if ((ts.isPostfixUnaryExpression(n) || ts.isPrefixUnaryExpression(n)) &&
        (n.operator === ts.SyntaxKind.PlusPlusToken || n.operator === ts.SyntaxKind.MinusMinusToken)) {
      return {s: 'assign', line, targets: [target(n.operand, unsupported)], value: {k: 'const', line, value: 1, type: 'int'},
        op: n.operator === ts.SyntaxKind.PlusPlusToken ? '+' : '-'};
    }
    return null;
  }

  // Flatten comma expressions in statement positions without creating synthetic
  // TypeScript nodes (which have no original source positions). Preserve order
  // for nested comma chains and keep assignment/update semantics intact.
  function expressionStatements(node, unsupported) {
    const e = unwrap(node);
    if (ts.isBinaryExpression(e) && e.operatorToken.kind === ts.SyntaxKind.CommaToken) {
      bump();
      return [...expressionStatements(e.left, unsupported), ...expressionStatements(e.right, unsupported)];
    }
    return [assignmentStmt(e, unsupported) || {s: 'expr', line: lineOf(e), value: expr(e, unsupported)}];
  }

  function stmt(n, unsupported) {
    bump();
    const line = lineOf(n);
    if (ts.isBlock(n)) return block(n.statements, unsupported);
    if (ts.isVariableStatement(n)) return declarations(n.declarationList, unsupported);
    if (ts.isExpressionStatement(n)) return expressionStatements(n.expression, unsupported);
    if (ts.isIfStatement(n)) return [{s: 'if', line, test: expr(n.expression, unsupported),
      then: stmt(n.thenStatement, unsupported), else: n.elseStatement ? stmt(n.elseStatement, unsupported) : []}];
    if (ts.isForStatement(n)) {
      const init = !n.initializer ? [] : ts.isVariableDeclarationList(n.initializer) ? declarations(n.initializer, unsupported)
        : expressionStatements(n.initializer, unsupported);
      const update = n.incrementor ? expressionStatements(n.incrementor, unsupported) : [];
      return [...init, {s: 'while', line, test: n.condition ? expr(n.condition, unsupported) : {k: 'const', line, value: true, type: 'bool'},
        body: stmt(n.statement, unsupported), update, else: []}];
    }
    if (ts.isForOfStatement(n) || ts.isForInStatement(n)) {
      let t;
      if (ts.isVariableDeclarationList(n.initializer)) t = target(n.initializer.declarations[0].name, unsupported);
      else t = target(n.initializer, unsupported);
      return [{s: 'for_each', line, target: t, iter: expr(n.expression, unsupported), body: stmt(n.statement, unsupported),
        else: [], keys_only: ts.isForInStatement(n)}];
    }
    if (ts.isWhileStatement(n)) return [{s: 'while', line, test: expr(n.expression, unsupported), body: stmt(n.statement, unsupported), update: [], else: []}];
    if (ts.isDoStatement(n)) {
      const body = stmt(n.statement, unsupported);
      return [...body, {s: 'while', line, test: expr(n.expression, unsupported), body: stmt(n.statement, unsupported), update: [], else: []}];
    }
    if (ts.isReturnStatement(n)) return [{s: 'return', line, value: n.expression ? expr(n.expression, unsupported) : null}];
    if (ts.isThrowStatement(n)) return [{s: 'raise', line, value: expr(n.expression, unsupported)}];
    if (ts.isBreakStatement(n)) return [{s: 'break', line}];
    if (ts.isContinueStatement(n)) return [{s: 'continue', line}];
    if (ts.isEmptyStatement(n)) return [];
    if (ts.isLabeledStatement(n)) return stmt(n.statement, unsupported);
    if (ts.isTryStatement(n)) return [{s: 'try', line, body: block(n.tryBlock.statements, unsupported),
      handlers: n.catchClause ? [block(n.catchClause.block.statements, unsupported)] : [], else: [],
      finally: n.finallyBlock ? block(n.finallyBlock.statements, unsupported) : []}];
    if (ts.isSwitchStatement(n)) {
      const discriminant = expr(n.expression, unsupported);
      let chain = [];
      const clauses = [...n.caseBlock.clauses].reverse();
      for (const clause of clauses) {
        const body = block(clause.statements.filter(s => !ts.isBreakStatement(s)), unsupported);
        if (ts.isDefaultClause(clause)) chain = body;
        else chain = [{s: 'if', line: lineOf(clause), test: {k: 'compare', line: lineOf(clause), op: '==', left: discriminant, right: expr(clause.expression, unsupported)}, then: body, else: chain}];
      }
      return chain;
    }
    if (ts.isFunctionDeclaration(n) || ts.isClassDeclaration(n)) return [{s: 'def', line, name: n.name ? n.name.text : '<anonymous>'}];
    if (ts.isTypeAliasDeclaration(n) || ts.isInterfaceDeclaration(n)) return [];
    unsupported.push({line, construct: ts.SyntaxKind[n.kind]});
    return [{s: 'unsupported', line, construct: ts.SyntaxKind[n.kind]}];
  }

  function declarations(list, unsupported) {
    const out = [];
    for (const d of list.declarations) {
      const line = lineOf(d);
      out.push({s: 'assign', line, targets: [target(d.name, unsupported)],
        value: d.initializer ? expr(d.initializer, unsupported) : {k: 'const', line, value: null, type: 'NoneType'}, op: null});
    }
    return out;
  }

  function block(statements, unsupported) {
    const out = [];
    for (const s of statements) out.push(...stmt(s, unsupported));
    return out;
  }

  function declaredNames(body) {
    const names = new Set();
    const visit = n => {
      if (n !== body && isFunction(n)) {
        if (ts.isFunctionDeclaration(n) && n.name) names.add(n.name.text);
        return;
      }
      if (ts.isVariableDeclaration(n)) collectBinding(n.name, names);
      if (ts.isCatchClause(n) && n.variableDeclaration) collectBinding(n.variableDeclaration.name, names);
      if (ts.isClassDeclaration(n) && n.name) names.add(n.name.text);
      ts.forEachChild(n, visit);
    };
    ts.forEachChild(body, visit);
    return names;
  }

  function collectBinding(name, names) {
    if (ts.isIdentifier(name)) names.add(name.text);
    else if (ts.isObjectBindingPattern(name) || ts.isArrayBindingPattern(name))
      for (const e of name.elements) if (ts.isBindingElement(e)) collectBinding(e.name, names);
  }

  function annotationOf(p) {
    if (p.type) return p.type.getText(source).slice(0, 160);
    const doc = ts.getJSDocType(p);
    return doc ? doc.getText(source).replace(/^\{|\}$/g, '').slice(0, 160) : null;
  }

  function lowerFunction(n, qualified, name, className) {
    const unsupported = [];
    const params = n.parameters.map(p => ({
      name: ts.isIdentifier(p.name) ? p.name.text : p.name.getText(source).slice(0, 80),
      annotation: annotationOf(p), default: p.initializer ? expr(p.initializer, unsupported) : null, rest: !!p.dotDotDotToken,
    }));
    let body;
    if (ts.isBlock(n.body)) body = block(n.body.statements, unsupported);
    else body = [{s: 'return', line: lineOf(n.body), value: expr(n.body, unsupported)}];
    const locals = ts.isBlock(n.body) ? declaredNames(n.body) : new Set();
    for (const p of params) locals.add(p.name);
    return {id: 'fn:' + qualified, name, qualified_name: qualified, class_name: className, line: lineOf(n), end_line: endOf(n),
      is_async: !!(n.modifiers || []).some(m => m.kind === ts.SyntaxKind.AsyncKeyword), decorators: [],
      params, locals: [...locals].sort(), nonlocal: [], body, unsupported};
  }

  const bindings = new Set();
  for (const n of source.statements) {
    if (ts.isImportDeclaration(n) && n.importClause && ts.isStringLiteral(n.moduleSpecifier)) {
      const clause = n.importClause;
      if (clause.name) module.imports[clause.name.text] = n.moduleSpecifier.text + '.default';
      if (clause.namedBindings && ts.isNamedImports(clause.namedBindings))
        for (const b of clause.namedBindings.elements) module.imports[b.name.text] = n.moduleSpecifier.text + '.' + (b.propertyName || b.name).text;
      if (clause.namedBindings && ts.isNamespaceImport(clause.namedBindings)) module.imports[clause.namedBindings.name.text] = n.moduleSpecifier.text;
    } else if ((ts.isFunctionDeclaration(n) || ts.isClassDeclaration(n)) && n.name) bindings.add(n.name.text);
    else if (ts.isVariableStatement(n)) for (const d of n.declarationList.declarations) collectBinding(d.name, bindings);
  }
  for (const name of Object.keys(module.imports)) bindings.add(name);
  module.module_bindings = [...bindings].sort();

  const stack = [[source, '', null]];
  while (stack.length) {
    const [node, scope, className] = stack.pop();
    bump();
    let nestedScope = scope, nestedClass = className;
    if (ts.isClassDeclaration(node) && node.name) {
      nestedScope = scope ? scope + '.' + node.name.text : node.name.text;
      nestedClass = nestedScope;
      const methods = {};
      for (const member of node.members) {
        if ((ts.isMethodDeclaration(member) || ts.isGetAccessor(member)) && member.name) methods[member.name.getText(source)] = nestedScope + '.' + member.name.getText(source);
        if (ts.isConstructorDeclaration(member)) methods.constructor = nestedScope + '.constructor';
      }
      const bases = [];
      for (const clause of node.heritageClauses || []) for (const t of clause.types) bases.push(t.expression.getText(source).slice(0, 80));
      module.classes[nestedScope] = {bases, methods, line: lineOf(node)};
    }
    if (isFunction(node) && node.body) {
      const binding = node.name ? node.name.getText(source) :
        (node.parent && (ts.isVariableDeclaration(node.parent) || ts.isPropertyAssignment(node.parent) || ts.isPropertyDeclaration(node.parent))) ? node.parent.name.getText(source) :
        ts.isConstructorDeclaration(node) ? 'constructor' : '<anonymous@' + lineOf(node) + '>';
      nestedScope = scope ? scope + '.' + binding : binding;
      const owner = (ts.isMethodDeclaration(node) || ts.isConstructorDeclaration(node) || ts.isGetAccessor(node) || ts.isSetAccessor(node)) ? className : null;
      if (Object.keys(module.functions).length >= MAX_FUNCTIONS) module.truncated = true;
      else module.functions[nestedScope] = lowerFunction(node, nestedScope, binding, owner);
      nestedClass = null;
    }
    const children = [];
    ts.forEachChild(node, child => { children.push(child); });
    for (const child of children.reverse()) stack.push([child, nestedScope, nestedClass]);
  }
  return module;
}

if (require.main === module) {
  let input = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', chunk => { input += chunk; if (Buffer.byteLength(input) > 1000000) process.exit(2); });
  process.stdin.on('end', () => {
    try {
      const payload = JSON.parse(input);
      process.stdout.write(JSON.stringify(lowerModule(payload.source, payload.path)));
    } catch (error) {
      process.stdout.write(JSON.stringify({ir_version: IR_VERSION, language: 'javascript', path: '', source_sha256: '', truncated: true,
        imports: {}, module_bindings: [], classes: {}, functions: {}, diagnostics: [{kind: 'ParserError', line: 0, message: 'Source could not be lowered within bounds.'}]}));
    }
  });
}
module.exports = {lowerModule, IR_VERSION};
