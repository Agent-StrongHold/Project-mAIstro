---
inventory-delta:
  packages/maistro-server/tests: +13
---
# cursor-workspace-run-compare-8551

Adds 13 `maistro-server` tests for Workspace graph-run comparison: the
production app mounts the routes; group fields and an empty comparison;
a faster measured model ranks ahead; unmeasured latency cannot win;
grouping by node kind and refusing an unknown field; an outsider and a
missing Workspace both answer 404; a graph filter and a short window
drop other Attempts; a failed Attempt lowers the success rate and a
result can name the model; timestamp and payload latency count as
measured and a created Attempt is ignored; grouping by node id answers
503 when the Run store is unconfigured; a completed Attempt with a
failed `NodeResult` lowers the success rate; model identity under
`NodeResult.output` groups the bucket; and a graph filter pages past a
newer Run of another graph.
