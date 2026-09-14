import js from "@eslint/js";
import globals from "globals";
import jsxA11y from "eslint-plugin-jsx-a11y";
import noUnsanitized from "eslint-plugin-no-unsanitized";
import react from "eslint-plugin-react";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["dist"] },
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

      // ── Ratcheted, not suppressed ────────────────────────────────────────
      // These remain visible warnings in the checked-in per-file baseline;
      // lint-frontend.mjs makes the baseline ratchet down and rejects growth.
      // Every other rule — no-unused-vars, no-empty, prefer-const and the rest
      // of the two recommended sets — stays a hard error at zero.
      //
      // They are demoted because each needs the running app to change safely,
      // not because they are wrong:
      //
      //   no-explicit-any (48)  — 30 are Dashboard's widget-config blobs, whose
      //                           real shape is decided by the backend widget
      //                           schema. Typing them off the current call
      //                           sites would encode a guess as a contract.
      //   set-state-in-effect   — the `useEffect(() => { void load(); }, [load])`
      //     (36)                  data-loading idiom, 36 times over. The fix is
      //                           a real fetch-on-mount refactor per page; a
      //                           mechanical one risks turning a stale value
      //                           into an infinite render loop, and this
      //                           package has no test that would catch that.
      //   purity (2),           — accumulator-in-`.map()` and `Date.now()` in a
      //   immutability (2)        state initializer. Both look correct on
      //                           inspection; the compiler cannot prove it, and
      //                           "looks correct" is not why a rule gets turned
      //                           off, so they stay visible.
      //   exhaustive-deps (3)   — already warnings upstream.
      "@typescript-eslint/no-explicit-any": "warn",
      "react-hooks/set-state-in-effect": "warn",
      "react-hooks/purity": "warn",
      "react-hooks/immutability": "warn",
    },
  },
);
