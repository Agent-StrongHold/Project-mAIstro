/** Starter activity tab templates (`Know`, `Do`, `Write`, `Make`, `Build`).
 *
 * Activity modes are modeled as optional, user-deletable, editable starter
 * worksurface tab templates on top of composable custom tabs — never hardcoded
 * fixed navigation chrome. */

export type StarterTabTemplate = {
  id: "know" | "do" | "write" | "make" | "build";
  title: string;
  tagline: string;
  modules: string[];
};

export const STARTER_TAB_TEMPLATES: StarterTabTemplate[] = [
  {
    id: "know",
    title: "Know",
    tagline: "Research notes, references, and attention inbox",
    modules: ["note", "attention-inbox"],
  },
  {
    id: "do",
    title: "Do",
    tagline: "Active backlog and goal tracking",
    modules: ["backlog-list", "goal-list"],
  },
  {
    id: "write",
    title: "Write",
    tagline: "Focused drafting notes and outlines",
    modules: ["note"],
  },
  {
    id: "make",
    title: "Make",
    tagline: "Visual design studio and creative notes",
    modules: ["design-surface", "note"],
  },
  {
    id: "build",
    title: "Build",
    tagline: "Execution runs and engineering backlog",
    modules: ["run-list", "backlog-list"],
  },
];
