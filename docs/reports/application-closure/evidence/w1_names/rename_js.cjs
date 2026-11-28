'use strict';
// Renames user-declared identifiers of a JS/TS source in place (positions kept, so
// line numbers do not move). Reads {source, path, names, attrs} JSON on stdin and
// writes {source} JSON. Used only by the closure SEM-01 name-independence check.
const ts = require('typescript');

let input = '';
process.stdin.on('data', chunk => { input += chunk; });
process.stdin.on('end', () => {
  const {source, path, names, attrs} = JSON.parse(input);
  const kind = /\.tsx?$/.test(path) ? ts.ScriptKind.TS : ts.ScriptKind.JS;
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.ES2022, true, kind);
  const edits = [];
  (function visit(node) {
    if (ts.isIdentifier(node)) {
      const parent = node.parent;
      const isProperty = (ts.isPropertyAccessExpression(parent) && parent.name === node) ||
        (ts.isMethodDeclaration(parent) && parent.name === node) ||
        (ts.isPropertyDeclaration(parent) && parent.name === node);
      const isKey = (ts.isPropertyAssignment(parent) && parent.name === node) || ts.isShorthandPropertyAssignment(parent);
      const table = isProperty ? attrs : names;
      if (!isKey && Object.prototype.hasOwnProperty.call(table, node.text)) {
        edits.push([node.getStart(file), node.text.length, table[node.text]]);
      }
    }
    ts.forEachChild(node, visit);
  })(file);
  let out = source;
  for (const [start, length, text] of edits.sort((a, b) => b[0] - a[0])) out = out.slice(0, start) + text + out.slice(start + length);
  process.stdout.write(JSON.stringify({source: out}));
});
