"""M8-M delegation-stopping-rules lab (#912 slice / issue #3009).

Test-tree machinery measuring delegate-vs-execute-in-line on a
delegation-width-scaled Goal corpus, under the shipped safety controls
(ADR-100126-b118 declared budgets, ``MAX_NODE_VISITS``, Sentinel
authorization via ``security/delegability``, the advisory
``security/dag_shape`` proportionality critic). It adds no execution
authority: both arms drive the shipped ``GraphRun``/``NodeRun`` exactly as
production does, and the tool world is shared with the #925 planning lab.
"""
