---
inventory-delta:
  packages/maistro-rsi/tests: +18
---
# rsi-export-path-handling

Eighteen test cases added to `packages/maistro-rsi/tests/test_promotion_export_paths.py`
when the promotion patch export moved to descriptor-relative file handling: only the
export directory's parent is resolved, the directory is opened by walking down from its
authorized root without following links or `.`/`..` parts, the patch is created relative
to that descriptor, an existing export (`NNNN-approved-<stem>.patch`, or the loop's own
`NNNN-<stem>.patch`) is reused only on an exact name match and only when it is a regular
file, and the leaf containment check moved inline (replacing the `_require_inside_export`
helper). The helper's boundary
assertions in `test_promotion_review.py` were removed from inside an existing test
function, so that file's node count is unchanged and there is no compensating change
hidden in this number.

- `test_export_rejects_existing_patch_in_prefix_sibling` and
  `test_export_rejects_existing_patch_resolving_to_export_dir`: an existing "patch" that
  is a link into a sibling whose name starts with the export directory's, or back to the
  export directory itself, is refused.
- `test_export_refuses_new_leaf_redirected_before_resolution[outside|prefix-sibling|export-dir|nested]`:
  a link planted at the new leaf between the directory scan and resolution is refused by
  the containment check itself, including a target inside the export directory that is
  not its direct child.
- `test_export_writes_into_the_pinned_directory_when_it_is_swapped_for_a_link`: swapping
  the export directory for a link after the checks does not move the write.
- `test_export_refuses_a_directory_swapped_for_a_link_after_resolution[middle|last]`: a
  path component that became a link after resolution is refused while walking down to it.
- `test_export_refuses_an_existing_patch_that_is_not_a_regular_file[directory|link-inside]`.
- `test_export_reuses_only_an_exact_name_match`: a stem that is a suffix of another
  stem's export, or a non-numbered file with the right suffix, is never reused.
- `test_export_reuses_the_loops_checkpoint_export`: the loop's `NNNN-<stem>.patch` export
  is reused, not duplicated.
- `test_export_refuses_a_link_at_the_export_directory_itself[another-export-dir|missing-dirs]`:
  a link planted at the export directory's own name is refused, never followed.
- `test_export_walk_refuses_dot_dot` and
  `test_export_needs_a_named_export_directory[dot-dot|root]`.

`test_export_refuses_leaf_symlink_created_at_open` keeps its node id; it now hooks
`os.open` instead of `builtins.open`. `test_export_preserves_symlinked_root_and_idempotence`
is renamed `test_export_preserves_symlinked_parent_and_idempotence` (a link at the export
directory itself is now refused, so the link moves to its parent); that rename leaves the
count unchanged.
