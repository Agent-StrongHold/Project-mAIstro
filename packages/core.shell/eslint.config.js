import js from "@eslint/js";
import globals from "globals";
import jsxA11y from "eslint-plugin-jsx-a11y";
import noUnsanitized from "eslint-plugin-no-unsanitized";
import react from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

export default tseslint.config(
  // types.gen.ts is openapi-typescript output; CI fails if it differs from a
  // fresh generation, so hand edits (lint fixes included) cannot land.
  { ignores: ["dist", "src/api/types.gen.ts"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    languageOptions: {
      ecmaVersion: 2022,
      globals: globals.browser,
    },
    plugins: {
      "jsx-a11y": jsxA11y,
      "no-unsanitized": noUnsanitized,
      react,
      "react-hooks": reactHooks,
      "react-refresh": reactRefresh,
    },
    rules: {
      // Accessibility debt is warning-baselined by lint-frontend.mjs. New
      // findings exceed the checked-in per-file/rule counts and fail CI.
      ...Object.fromEntries(
        Object.keys(jsxA11y.flatConfigs.recommended.rules).map((rule) => [rule, "warn"]),
      ),
      ...reactHooks.configs.recommended.rules,
      "no-unsanitized/method": "error",
      "no-unsanitized/property": "error",
      "react/no-danger": "error",
      "react/no-danger-with-children": "error",
      "react/jsx-no-target-blank": "error",
      "react/no-unknown-property": "error",
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],

      // ── core.shell boundary (issue #2862) ────────────────────────────────
      // Package UI lives under src/packages/**; the shell consumes it only
      // through src/packageRegistry.ts (the one sanctioned seam). This rule
      // makes a shell import of package UI an ESLint error; the build fails
      // on it via scripts/check-shell-boundary.mjs too.

      // ── Ratcheted, not suppressed ────────────────────────────────────────
      // These remain visible warnings in the checked-in per-file baseline;
      // lint-frontend.mjs makes the baseline ratchet down and rejects growth.
      // Every other rule — no-unused-vars, no-empty, prefer-const and the rest
      // of the two recommended sets — stays a hard error at zero.
      //
      // They are demoted because each needs the running app to change safely,
      // not because they are wrong. As of the #376 develop-sync merge:
      //
      //   jsx-a11y control/label naming (≈190) — the redesign's largest real
      //                           debt group: icon buttons, static-element
      //                           click targets and label associations across
      //                           the workspace pages. Fixed page by page.
      //   set-state-in-effect   — the `useEffect(() => { void load(); }, [load])`
      //     (21)                  data-loading idiom. The fix is a real
      //                           fetch-on-mount refactor per page; a
      //                           mechanical one risks turning a stale value
      //                           into an infinite render loop, and this
      //                           package has no test that would catch that.
      //   no-explicit-any (14), — typing them off the current call sites would
      //   only-export (12)        encode a guess as a contract.
      //   purity (1),           — accumulator-in-`.map()` and `Date.now()` in a
      //   immutability (1)        state initializer. Both look correct on
      //                           inspection; the compiler cannot prove it, and
      //                           "looks correct" is not why a rule gets turned
      //                           off, so they stay visible.
      //   exhaustive-deps (1)   — already a warning upstream.
      "@typescript-eslint/no-explicit-any": "warn",
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/purity": "warn",
      "react-hooks/immutability": "warn",
    },
  },
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/packageRegistry.ts", "src/packages/**"],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["**/packages/**", "packages/**", "./packages/**", "../packages/**"],
              message:
                "core.shell must not import package UI (src/packages/**). Package surfaces reach the shell only through src/packageRegistry.ts (issue #2862).",
            },
          ],
        },
      ],
    },
  },
);
