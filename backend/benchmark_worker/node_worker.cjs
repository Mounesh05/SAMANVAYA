'use strict';
// Untrusted call-server for the Python supervisor (python_worker.py --runtime node).
// It runs submitted code; the supervisor times every call and validates every output.
const fs = require('node:fs');
const os = require('node:os');
const vm = require('node:vm');
// Lazy loading keeps the data-only helpers usable without compiler installation.
let compiler;
function typescript() { return compiler || (compiler = require('typescript')); }

const own = (value, key) => Object.prototype.hasOwnProperty.call(value, key);
function requireValue(condition, message) { if (!condition) throw new Error(message); }

function plainObject(value) {
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value);
  if (proto === null) return true;
  const constructor = Object.getOwnPropertyDescriptor(proto, 'constructor');
  return Object.getPrototypeOf(proto) === null && constructor &&
    typeof constructor.value === 'function' &&
    Function.prototype.toString.call(constructor.value) === Function.prototype.toString.call(Object);
}

// This is a portability check, NOT a hostile-object security boundary. Proxies and
// deliberately spoofed prototypes can run traps; Docker remains the trust boundary.
// Descriptors reject normal getters, hidden/symbol properties, and sparse arrays.
function portableJSON(value) {
  const stack = [[value, 0]];
  let nodes = 0;
  while (stack.length) {
    const [item, depth] = stack.pop();
    requireValue(++nodes <= 50000, 'JSON exceeds 50000 nodes');
    requireValue(depth <= 32, 'JSON exceeds depth 32');
    if (item === null || typeof item === 'boolean') continue;
    if (typeof item === 'string') {
      for (const char of item) {
        const code = char.codePointAt(0);
        requireValue(code < 0xD800 || code > 0xDFFF, 'JSON strings must be valid UTF-8');
      }
    } else if (typeof item === 'number') {
      requireValue(Number.isFinite(item), 'JSON numbers must be finite');
      requireValue(!Number.isInteger(item) || Number.isSafeInteger(item), 'JSON integer exceeds safe integer range');
    } else if (Array.isArray(item)) {
      requireValue(nodes + stack.length + item.length <= 50000, 'JSON exceeds 50000 nodes');
      requireValue(Reflect.ownKeys(item).length === item.length + 1, 'JSON arrays must be dense without extra properties');
      for (let i = 0; i < item.length; i++) {
        const descriptor = Object.getOwnPropertyDescriptor(item, String(i));
        requireValue(descriptor && own(descriptor, 'value') && descriptor.enumerable, 'JSON arrays must be dense data');
        stack.push([descriptor.value, depth + 1]);
      }
    } else if (plainObject(item)) {
      const keys = Reflect.ownKeys(item);
      requireValue(nodes + stack.length + 2 * keys.length <= 50000, 'JSON exceeds 50000 nodes');
      for (const key of keys) {
        const descriptor = Object.getOwnPropertyDescriptor(item, key);
        requireValue(typeof key === 'string' && descriptor.enumerable && own(descriptor, 'value'),
          'JSON objects require enumerable string data properties');
        stack.push([key, depth + 1], [descriptor.value, depth + 1]);
      }
    } else throw new Error('Value is not portable JSON');
  }
}

function analyzeStructure(candidate, language) {
  const ts = typescript();
  const result = {status: 'available', parser: 'typescript', entrypoint: candidate.entrypoint,
    functions: [], limitations: [
      'Syntactic observations only; no Big-O inference, type checking, or call resolution.',
      'Counts cover each function body, excluding nested function bodies; lines are 1-based inclusive.',
      'Branches count if, conditional expressions, switch clauses, and catch clauses.',
      'Direct recursion counts identifier calls to the function name or its variable binding only.',
      'Allocations count array literals, object literals, and new expressions, not runtime allocations.',
      'Reports retain at most 128 functions, 512 call labels, and 1024 allocation sites; labels are bounded.',
    ]};
  try {
    const source = ts.createSourceFile(language === 'typescript' ? 'candidate.ts' : 'candidate.js',
      candidate.source, ts.ScriptTarget.ES2022, true,
      language === 'typescript' ? ts.ScriptKind.TS : ts.ScriptKind.JS);
    const line = position => source.getLineAndCharacterOfPosition(position).line + 1;
    if (source.parseDiagnostics.length) {
      result.status = 'unavailable';
      result.diagnostics = source.parseDiagnostics.map(diagnostic => ({
        message: ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n'),
        line: line(diagnostic.start || 0),
        column: source.getLineAndCharacterOfPosition(diagnostic.start || 0).character + 1,
      }));
      return result;
    }
    const isFunction = node => ts.isFunctionDeclaration(node) || ts.isFunctionExpression(node) ||
      ts.isArrowFunction(node) || ts.isMethodDeclaration(node) || ts.isConstructorDeclaration(node) ||
      ts.isGetAccessorDeclaration(node) || ts.isSetAccessorDeclaration(node);
    function bindingName(node) {
      if (ts.isVariableDeclaration(node.parent) || ts.isPropertyAssignment(node.parent) || ts.isPropertyDeclaration(node.parent)) {
        return node.parent.name.getText(source);
      }
      return null;
    }
    const budget = {nodes: 0, calls: 512, allocations: 1024, truncated: false};
    function callName(node) {
      const parts = [];
      while (ts.isPropertyAccessExpression(node) && parts.length < 32) {
        parts.push(node.name.text);
        node = node.expression;
      }
      if (!ts.isIdentifier(node)) return null;
      parts.push(node.text);
      return parts.reverse().join('.').slice(0, 120);
    }
    function collect(node) {
      requireValue(++budget.nodes <= 50000, 'AST exceeds 50000 nodes');
      if (isFunction(node) && node.body && result.functions.length < 128) {
        const name = (node.name ? node.name.getText(source) : bindingName(node) ||
          (ts.isConstructorDeclaration(node) ? 'constructor' : `<anonymous@${line(node.getStart(source))}>`)).slice(0, 120);
        const record = {name, line: line(node.getStart(source)), end_line: line(Math.max(node.getStart(source), node.end - 1)),
          loops: 0, max_loop_nesting: 0, branches: 0, direct_recursive_calls: 0, calls: [], allocations: []};
        const calls = new Set();
        const recursiveNames = new Set([node.name && ts.isIdentifier(node.name) ? node.name.text : null, bindingName(node)]);
        function observe(child, nesting) {
          if (isFunction(child)) return;
          const loop = ts.isForStatement(child) || ts.isForInStatement(child) || ts.isForOfStatement(child) ||
            ts.isWhileStatement(child) || ts.isDoStatement(child);
          if (loop) {
            record.loops++;
            nesting++;
            record.max_loop_nesting = Math.max(record.max_loop_nesting, nesting);
          }
          if (ts.isIfStatement(child) || ts.isConditionalExpression(child) || ts.isCaseClause(child) ||
              ts.isDefaultClause(child) || ts.isCatchClause(child)) record.branches++;
          if (ts.isCallExpression(child)) {
            const label = callName(child.expression);
            if (label && !calls.has(label)) {
              if (budget.calls > 0) { calls.add(label); budget.calls--; }
              else budget.truncated = true;
            }
            if (ts.isIdentifier(child.expression) && recursiveNames.has(child.expression.text)) record.direct_recursive_calls++;
          }
          const kind = ts.isArrayLiteralExpression(child) ? 'array_literal' :
            ts.isObjectLiteralExpression(child) ? 'object_literal' : ts.isNewExpression(child) ? 'new_expression' : null;
          if (kind) {
            if (budget.allocations > 0) { record.allocations.push({kind, line: line(child.getStart(source))}); budget.allocations--; }
            else budget.truncated = true;
          }
          ts.forEachChild(child, nested => observe(nested, nesting));
        }
        observe(node.body, 0);
        record.calls = [...calls];
        result.functions.push(record);
      } else if (isFunction(node) && node.body) budget.truncated = true;
      ts.forEachChild(node, collect);
    }
    collect(source);
    if (budget.truncated) result.limitations.push('Structural output was truncated to its documented bounds.');
  } catch (error) {
    result.status = 'unavailable';
    result.functions = [];
    result.diagnostics = [{message: String(error).slice(0, 1500)}];
  }
  return result;
}

function compile(candidate, language) {
  const ts = typescript();
  let source = candidate.source;
  if (language === 'typescript') {
    // transpileModule reports syntax/options diagnostics, not whole-program type errors.
    const compiled = ts.transpileModule(source, {
      fileName: 'candidate.ts', reportDiagnostics: true,
      compilerOptions: {target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS,
        isolatedModules: true},
    });
    const errors = (compiled.diagnostics || []).filter(d => d.category === ts.DiagnosticCategory.Error);
    if (errors.length) {
      throw new Error('TypeScript transpilation failed: ' + errors.map(d =>
        ts.flattenDiagnosticMessageText(d.messageText, '\n')).join('; ').slice(0, 1500));
    }
    source = compiled.outputText;
  }
  const module = {exports: {}};
  // vm supplies a lexical namespace, NOT a security boundary. Docker is the boundary.
  const context = vm.createContext({module, exports: module.exports, require, console, process,
    Buffer, setTimeout, clearTimeout, setInterval, clearInterval});
  new vm.Script(source, {filename: 'candidate.js'}).runInContext(context);
  const functionValue = new vm.Script(
    `typeof ${candidate.entrypoint} !== 'undefined' ? ${candidate.entrypoint} : module.exports[${JSON.stringify(candidate.entrypoint)}]`
  ).runInContext(context);
  if (typeof functionValue !== 'function' ||
      ['AsyncFunction', 'GeneratorFunction', 'AsyncGeneratorFunction'].includes(functionValue.constructor.name)) {
    throw new Error('entrypoint must be a named synchronous function');
  }
  return functionValue;
}
function tag(value) {
  if (value === undefined) return ['u'];
  if (value !== null && (typeof value === 'object' || typeof value === 'function')) {
    try {
      if (typeof value.then === 'function' || (typeof value.next === 'function' &&
          (typeof value[Symbol.iterator] === 'function' || typeof value[Symbol.asyncIterator] === 'function'))) return ['a'];
    } catch { return ['x']; }
    try { return ['s', Array.from(Set.prototype.values.call(value))]; } catch { /* Not a native Set. */ }
  }
  return ['v', value];
}

// Fast serialization inside the timed region; strict portability is reported afterwards.
function encode(results, extra = {}) {
  const tagged = results.map(([output, args]) => [tag(output), args === null ? null : args.map(tag)]);
  try { return JSON.stringify({results: tagged, ...extra}) + '\n'; } catch { /* BigInt, cycles, throwing toJSON. */ }
  const one = item => { try { JSON.stringify(item); return item; } catch { return ['x']; } };
  return JSON.stringify({results: tagged.map(([output, args]) => [one(output), args === null ? null : args.map(one)]), ...extra}) + '\n';
}

function unportable(results) {
  const marks = [];
  const portable = value => { try { portableJSON(value); return true; } catch { return false; } };
  results.forEach(([output, args], index) => {
    const tagged = tag(output);
    if (tagged[0] === 'v' || tagged[0] === 's') { if (!portable(tagged[1])) marks.push([index, -1]); }
    else if (tagged[0] === 'x') marks.push([index, -1]);
    (args || []).forEach((arg, position) => { if (!portable(arg)) marks.push([index, position]); });
  });
  return {unportable: marks};
}

function lineReader() {
  const chunk = Buffer.alloc(1 << 20);
  let pending = Buffer.alloc(0);
  return () => {
    for (;;) {
      const end = pending.indexOf(10);
      if (end >= 0) {
        const line = pending.subarray(0, end).toString('utf8');
        pending = pending.subarray(end + 1);
        return line;
      }
      let count;
      try { count = fs.readSync(0, chunk, 0, chunk.length, null); }
      catch (error) { if (error.code === 'EAGAIN') continue; throw error; }
      if (!count) return null;
      pending = Buffer.concat([pending, chunk.subarray(0, count)]);
    }
  };
}

function serveChild(fd) {
  const next = lineReader();
  const send = value => {
    const data = Buffer.from(typeof value === 'string' ? value : JSON.stringify(value) + '\n', 'utf8');
    for (let offset = 0; offset < data.length;) offset += fs.writeSync(fd, data, offset);
  };
  const load = JSON.parse(next());
  const candidate = load.candidate;
  // Sent before candidate code loads, so the supervisor can trust it.
  send({hello: {environment: {runtime: process.version, platform: `${os.platform()} ${os.arch()}`},
    tools: {node: process.version, typescript: typescript().version},
    structure: analyzeStructure(candidate, load.language)}});
  if (!load.compile) return;
  let fn;
  try { fn = compile(candidate, load.language); }
  catch (error) { send({error: String(error).slice(0, 1500) || 'candidate compilation failed'}); return; }
  send({loaded: true});
  let original = null, returnArgs = 'never', batch = [];
  const clone = () => JSON.parse(JSON.stringify(original));
  const keep = output => returnArgs === 'always' || returnArgs === 'if_no_return' && output === undefined;
  for (let line = next(); line !== null; line = next()) {
    if (line === 'go') {
      const results = [];
      try {
        for (const args of batch) { const output = fn(...args); results.push([output, keep(output) ? args : null]); }
      } catch (error) { send({error: String(error).slice(0, 1500) || 'Candidate invocation failed'}); continue; }
      send(encode(results));
      send(unportable(results));
      continue;
    }
    const command = JSON.parse(line);
    if (command.op === 'case') {
      original = command.args;
      returnArgs = command.return_args;
      send({ok: true});
    } else if (command.op === 'prepare') {
      batch = Array.from({length: command.loops}, clone);
      if (global.gc) global.gc();
      send({ready: true});
    } else if (command.op === 'memory') {
      const args = clone();
      let before = null, after = null, error = null, output;
      try {
        try { if (global.gc) global.gc(); before = process.memoryUsage().heapUsed; } catch { error = 'Memory instrumentation unavailable'; }
        output = fn(...args);
        try { after = process.memoryUsage().heapUsed; } catch { error = 'Memory instrumentation unavailable'; }
      } catch (failure) { send({error: String(failure).slice(0, 1500) || 'Candidate invocation failed'}); continue; }
      // Signed heapUsed delta is neither peak memory nor allocations.
      const results = [[output, keep(output) ? args : null]];
      send(encode(results, {memory: error === null ? after - before : null, memory_error: error}));
      send(unportable(results));
    }
  }
}

if (require.main === module && process.argv[2] === '--child') serveChild(Number(process.argv[3]));
module.exports = {portableJSON, analyzeStructure};
