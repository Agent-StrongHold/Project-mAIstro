---
inventory-delta:
  packages/maistro-core/tests: +8
---
# cursor-starting-autonomy-8551-362d

M1 starting autonomy (#3375). Core gained six tests: a new user starts at
level 0; the Agent answers only when the user asked; the Agent starts a
graph only when the user asked, including delegated Run admission and a
delegated hook start; any other autonomous action asks; and level 4 still
asks for every always-ask action. The parent-limit suite gained one
parametrized case that a child cannot hold a higher autonomy level than
its parent. The hook case is the rest of the +8.
