#!/usr/bin/env node
// Checks the column names the typechecker lets through.
//
// The typed Supabase client (lib/supabase/database.types.ts) makes tsc reject
// an unknown table, an unknown RPC or RPC parameter, and a read of a field a
// select did not return. It does not reject a column name passed as a string
// to a filter or an order (`.eq('objectid', x)`), and a select that names an
// unknown column only fails where its rows are read. This script closes both
// gaps with the same type information:
//
//   - `.eq('col', …)`, `.order('col')` and the other filters below: `col`
//     must be a column of the table or view the query reads;
//   - `.select('…')`: the string must parse to a row type.
//
// A name that is not a plain column (a JSON path, an embedded table's column
// `targets.object_id`) is not checked. A query on a client that is not typed
// is listed under "unchecked" and fails the run, so a new untyped client does
// not hide queries from this check.
//
// Usage: node scripts/check-db-columns.mjs [--list-unchecked]

import path from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const listUnchecked = process.argv.includes('--list-unchecked');

// Methods whose first argument is a column name.
const COLUMN_METHODS = new Set([
  'eq', 'neq', 'gt', 'gte', 'lt', 'lte', 'like', 'ilike', 'likeAllOf', 'likeAnyOf',
  'ilikeAllOf', 'ilikeAnyOf', 'is', 'in', 'contains', 'containedBy', 'overlaps',
  'rangeGt', 'rangeGte', 'rangeLt', 'rangeLte', 'rangeAdjacent', 'textSearch',
  'not', 'filter', 'order',
]);

const configPath = ts.findConfigFile(root, ts.sys.fileExists, 'tsconfig.json');
const config = ts.parseJsonConfigFileContent(
  ts.readConfigFile(configPath, ts.sys.readFile).config, ts.sys, root,
);
const program = ts.createProgram(config.fileNames, { ...config.options, noEmit: true });
const checker = program.getTypeChecker();

const problems = [];
const unchecked = [];
let checked = 0;

const where = (node) => {
  const sf = node.getSourceFile();
  const { line, character } = sf.getLineAndCharacterOfPosition(node.getStart());
  return `${path.relative(root, sf.fileName)}:${line + 1}:${character + 1}`;
};

/** The builder type of an expression, or null when it is not a query builder. */
function builderOf(expr) {
  const type = checker.getTypeAtLocation(expr);
  if (type.flags & ts.TypeFlags.Any) return { any: true };
  // The builders are default exports of postgrest-js, so the symbol has no
  // useful name: recognize them by where they are declared.
  const decl = type.symbol?.declarations?.[0];
  return decl && /postgrest-js\/.*Postgrest\w*Builder/.test(decl.getSourceFile().fileName) ? { type } : null;
}

/** The row type a filter builder filters on: its `Row` type argument. */
function rowOf(type) {
  // PostgrestFilterBuilder<ClientOptions, Schema, Row, Result, RelationName, …>
  const args = checker.getTypeArguments(type);
  const row = args.length >= 7 ? args[2] : null;
  if (!row || row.flags & ts.TypeFlags.Any) return null;
  const names = checker.getPropertiesOfType(row).map((p) => p.name);
  return names.length ? new Set(names) : null;
}

function literal(arg) {
  return arg && (ts.isStringLiteral(arg) || ts.isNoSubstitutionTemplateLiteral(arg)) ? arg.text : null;
}

function visit(node) {
  if (ts.isCallExpression(node) && ts.isPropertyAccessExpression(node.expression)) {
    const method = node.expression.name.text;
    const receiver = node.expression.expression;
    if (COLUMN_METHODS.has(method)) {
      const column = literal(node.arguments[0]);
      const b = column !== null ? builderOf(receiver) : null;
      if (b?.any) unchecked.push(`${where(node)}  .${method}('${column}') on an untyped client`);
      else if (b && /^[A-Za-z_][A-Za-z0-9_]*$/.test(column)) {
        const columns = rowOf(b.type);
        if (!columns) unchecked.push(`${where(node)}  .${method}('${column}'): row type unknown`);
        else {
          checked += 1;
          if (!columns.has(column)) problems.push(`${where(node)}  .${method}('${column}'): no such column`);
        }
      }
    } else if (method === 'select' && node.arguments.length) {
      const b = builderOf(receiver);
      if (b?.any && literal(node.arguments[0]) !== null) {
        unchecked.push(`${where(node)}  .select(…) on an untyped client`);
      } else if (b) {
        checked += 1;
        // The row type the select string parsed to: the builder's `Result`.
        const result = checker.getTypeArguments(checker.getTypeAtLocation(node))[3];
        const text = result
          ? checker.typeToString(result, undefined, ts.TypeFormatFlags.NoTruncation)
          : '';
        const m = text.match(/(?:SelectQueryError|ParserError)<"([^"]*)">/);
        if (m) problems.push(`${where(node)}  .select(…): ${m[1]}`);
        // A select built at run time (a variable, a concatenation) has no row type.
        else if (/GenericStringError/.test(text)) {
          unchecked.push(`${where(node)}  .select(…): not a string literal, so its columns are not checked`);
        }
      }
    }
  }
  ts.forEachChild(node, visit);
}

for (const sf of program.getSourceFiles()) {
  if (sf.isDeclarationFile || sf.fileName.includes('/node_modules/')) continue;
  visit(sf);
}

if (listUnchecked || unchecked.length) {
  console.log(`unchecked (${unchecked.length}):`);
  for (const u of unchecked) console.log('  ' + u);
}
for (const p of problems) console.error(p);
console.log(`${checked} column references checked, ${problems.length} wrong, ${unchecked.length} unchecked`);
process.exit(problems.length || unchecked.length ? 1 : 0);
