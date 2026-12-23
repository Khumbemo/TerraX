// Fails the build when an import crosses a package boundary: a tool importing another tool or the app, a shared package
// importing one above it, or a package using a library that its package.json does not list.
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';

/** What each shared package may import; tools may import all of these, never each other. */
const BELOW: Record<string, string[]> = { core: [], ui: ['core'], map: ['core', 'ui'] };
const TOOL = ['core', 'ui', 'map'];

function sources(dir: string): string[] {
  return readdirSync(dir, { recursive: true, encoding: 'utf8' })
    .filter(f => /\.tsx?$/.test(f))
    .map(f => join(dir, f));
}

/** Every module a file names: imports, re-exports, import() and new URL('./x', import.meta.url). */
function imports(source: string): string[] {
  const urls = [...source.matchAll(/new URL\(\s*['"](\.[^'"]+)['"]\s*,\s*import\.meta\.url/g)].map(m => m[1]);
  return [...ts.preProcessFile(source, true, true).importedFiles.map(f => f.fileName), ...urls];
}

/** One message per forbidden import in the web app at `root`; empty when all is well. */
export function checkPackages(root: string): string[] {
  const problems: string[] = [];
  const inspect = (home: string, name: string | null) => {
    const manifest = JSON.parse(readFileSync(join(home, 'package.json'), 'utf8')) as { dependencies?: Record<string, string>; devDependencies?: Record<string, string> };
    const listed = { ...manifest.devDependencies, ...manifest.dependencies };
    const src = join(home, 'src');
    for (const file of sources(src)) {
      const where = relative(root, file);
      for (const spec of imports(readFileSync(file, 'utf8'))) {
        if (spec.startsWith('.')) {
          if (!(resolve(dirname(file), spec) + sep).startsWith(src + sep)) problems.push(`${where}: “${spec}” leaves its package`);
          continue;
        }
        const library = spec.split('/').slice(0, spec.startsWith('@') ? 2 : 1).join('/');
        const other = library.startsWith('@terrax/') ? library.slice('@terrax/'.length) : null;
        if (other && name && !(BELOW[name] ?? TOOL).includes(other)) problems.push(`${where}: ${name} may not import ${other}`);
        else if (name && !listed[library] && !listed[`@types/${library}`]) problems.push(`${where}: ${library} is not listed in the package.json of ${name}`);
      }
    }
  };
  if (existsSync(join(root, 'src'))) inspect(resolve(root), null);
  for (const name of readdirSync(join(root, 'packages'))) inspect(resolve(root, 'packages', name), name);
  return problems;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const problems = checkPackages(fileURLToPath(new URL('..', import.meta.url)));
  for (const p of problems) console.error(p);
  if (problems.length) process.exit(1);
}
