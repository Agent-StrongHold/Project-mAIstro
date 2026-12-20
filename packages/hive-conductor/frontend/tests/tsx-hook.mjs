/** Minimal Node `module.registerHooks` loader for running frontend TypeScript
 *  and React `.tsx` component tests directly under `node --test` using the
 *  already-installed `typescript` compiler (zero extra devDependencies). */

import { existsSync, readFileSync, statSync } from "node:fs";
import { registerHooks } from "node:module";
import { dirname, extname, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import ts from "typescript";

const TRY_EXTENSIONS = [".ts", ".tsx", ".mts", ".js", ".mjs"];

function resolveRelativeFile(specifier, parentURL) {
  if (!parentURL || !parentURL.startsWith("file:")) return null;
  if (!specifier.startsWith("./") && !specifier.startsWith("../")) return null;
  const basePath = resolve(dirname(fileURLToPath(parentURL)), specifier);

  if (existsSync(basePath) && statSync(basePath).isFile()) {
    return pathToFileURL(basePath).href;
  }
  for (const ext of TRY_EXTENSIONS) {
    const candidate = `${basePath}${ext}`;
    if (existsSync(candidate) && statSync(candidate).isFile()) {
      return pathToFileURL(candidate).href;
    }
  }
  for (const ext of TRY_EXTENSIONS) {
    const indexCandidate = resolve(basePath, `index${ext}`);
    if (existsSync(indexCandidate) && statSync(indexCandidate).isFile()) {
      return pathToFileURL(indexCandidate).href;
    }
  }
  return null;
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    const resolved = resolveRelativeFile(specifier, context.parentURL);
    if (resolved) {
      return { url: resolved, shortCircuit: true };
    }
    return nextResolve(specifier, context);
  },

  load(url, context, nextLoad) {
    if (url.startsWith("file:")) {
      const filePath = fileURLToPath(url);
      const ext = extname(filePath);
      if (ext === ".tsx" || ext === ".ts") {
        const source = readFileSync(filePath, "utf8");
        const transpiled = ts.transpileModule(source, {
          fileName: filePath,
          compilerOptions: {
            module: ts.ModuleKind.ESNext,
            target: ts.ScriptTarget.ES2022,
            jsx: ts.JsxEmit.ReactJSX,
            verbatimModuleSyntax: false,
            esModuleInterop: true,
          },
        });
        return {
          format: "module",
          source: transpiled.outputText,
          shortCircuit: true,
        };
      }
    }
    return nextLoad(url, context);
  },
});
