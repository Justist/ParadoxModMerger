# Executed validation — Phase 1

Target interpreter: Python 3.15 (`requires-python >=3.15`, `.python-version = 3.15`).
Executed interpreter: Python 3.12.14. No Python 3.15 interpreter or EU4
engine was available here; neither a Python 3.15 execution nor in-game validation is claimed.
The implementation uses syntax also understood by the available interpreter so its logic
could be tested, rather than inventing a successful 3.15 run.

## Automated suite

52 standard-library unittest tests passed. They cover definition union and whole-body
priority, cross-file/global collisions, events, decisions, mission series and child mission
IDs, GUI windows, sprites, localisation, file-local contexts, optional templates, encodings,
folder masks, assets, unknown-file fallbacks, dry runs, reports, source-change detection,
rollback, CLI imports, check mode, immutable settings, and replaceable/batch-aware policies.

An AST audit confirmed `typing.List`/`Dict`/`Tuple` style annotations and no mistaken runtime
construction through these aliases. The real package entry points were checked against
`src/paradoxmodmerger`, correcting the stale `eu4merge.cli` metadata from the repository.

## End-to-end CLI example

Executed using `python -m paradoxmodmerger examples/A examples/B ... --strict-parse`.
Verified four event IDs remain: B wins the two shared IDs (including one in another file),
A's distinct event remains, B's distinct event remains, and no duplicate event definition
survives. The example also verifies GUI-window selection, unique-window retention, merged
English localisation with non-ASCII text, and separate constant contexts for scripted effects.

```json
{
  "mods": 2,
  "output_files": 6,
  "generated_files": 4,
  "identical_duplicate_files": 0,
  "indexed_definitions": 15,
  "resolutions": 5,
  "errors": 0,
  "warnings": 0
}
```

## Synthetic scale check

10 mods, one shared path, 2,010 source event definitions: output contains 2,001 definitions
(2,000 distinct IDs plus the highest-priority version of the shared ID).
Observed CLI time in this environment: 0.276 seconds. This is a tiny synthetic
measurement, not a real-mod or disk-performance guarantee.

## Test output

```text
test_compatible_constants_and_namespaces_merge (test_eu4merge.ContextTests.test_compatible_constants_and_namespaces_merge) ... ok
test_conflicting_file_local_constants_partition_without_rewriting (test_eu4merge.ContextTests.test_conflicting_file_local_constants_partition_without_rewriting) ... ok
test_context_partition_name_collision_gets_a_different_name (test_eu4merge.ContextTests.test_context_partition_name_collision_gets_a_different_name) ... ok
test_identical_same_path_files_are_byte_preserved (test_eu4merge.ContextTests.test_identical_same_path_files_are_byte_preserved) ... ok
test_merged_cp1252_scripts_retain_a_compatible_encoding (test_eu4merge.ContextTests.test_merged_cp1252_scripts_retain_a_compatible_encoding) ... ok
test_mixed_codepages_upgrade_to_signalled_utf8_when_required (test_eu4merge.ContextTests.test_mixed_codepages_upgrade_to_signalled_utf8_when_required) ... ok
test_optional_macros_and_multiline_quoted_code_are_not_executed (test_eu4merge.ContextTests.test_optional_macros_and_multiline_quoted_code_are_not_executed) ... ok
test_unchanged_files_cp1252_and_bom_are_preserved_exactly (test_eu4merge.ContextTests.test_unchanged_files_cp1252_and_bom_are_preserved_exactly) ... ok
test_unsupported_parse_falls_back_to_highest_file_without_partial_merge (test_eu4merge.ContextTests.test_unsupported_parse_falls_back_to_highest_file_without_partial_merge) ... ok
test_archive_descriptors_require_unpacking_even_for_directory_input (test_eu4merge.LayerAndSafetyTests.test_archive_descriptors_require_unpacking_even_for_directory_input) ... ok
test_batch_policy_gets_the_full_index_once_before_resolution (test_eu4merge.LayerAndSafetyTests.test_batch_policy_gets_the_full_index_once_before_resolution) ... ok
test_case_only_duplicate_inside_one_mod_is_not_silently_discarded (test_eu4merge.LayerAndSafetyTests.test_case_only_duplicate_inside_one_mod_is_not_silently_discarded) ... ok
test_check_mode_retains_no_write_behavior (test_eu4merge.LayerAndSafetyTests.test_check_mode_retains_no_write_behavior) ... ok
test_cli_and_config_immutability (test_eu4merge.LayerAndSafetyTests.test_cli_and_config_immutability) ... ok
test_commit_rollback_on_rename_failure (test_eu4merge.LayerAndSafetyTests.test_commit_rollback_on_rename_failure) ... ok
test_copy_failure_preserves_previous_output_and_cleans_stage (test_eu4merge.LayerAndSafetyTests.test_copy_failure_preserves_previous_output_and_cleans_stage) ... ok
test_dry_run_writes_only_explicit_report (test_eu4merge.LayerAndSafetyTests.test_dry_run_writes_only_explicit_report) ... ok
test_empty_replace_path_masks_persist (test_eu4merge.LayerAndSafetyTests.test_empty_replace_path_masks_persist) ... ok
test_force_only_replaces_marked_outputs (test_eu4merge.LayerAndSafetyTests.test_force_only_replaces_marked_outputs) ... ok
test_history_alias_picks_one_whole_history_file (test_eu4merge.LayerAndSafetyTests.test_history_alias_picks_one_whole_history_file) ... ok
test_invalid_new_input_preserves_previous_output (test_eu4merge.LayerAndSafetyTests.test_invalid_new_input_preserves_previous_output) ... ok
test_invalid_policy_output_is_rejected_before_writing (test_eu4merge.LayerAndSafetyTests.test_invalid_policy_output_is_rejected_before_writing) ... ok
test_launcher_descriptor_and_dependencies (test_eu4merge.LayerAndSafetyTests.test_launcher_descriptor_and_dependencies) ... ok
test_mask_is_a_path_boundary_not_a_string_prefix (test_eu4merge.LayerAndSafetyTests.test_mask_is_a_path_boundary_not_a_string_prefix) ... ok
test_policy_can_be_replaced_without_changing_renderer (test_eu4merge.LayerAndSafetyTests.test_policy_can_be_replaced_without_changing_renderer) ... ok
test_replace_path_masks_earlier_mods_but_not_own_or_later_files (test_eu4merge.LayerAndSafetyTests.test_replace_path_masks_earlier_mods_but_not_own_or_later_files) ... ok
test_report_and_provenance_json_are_serializable (test_eu4merge.LayerAndSafetyTests.test_report_and_provenance_json_are_serializable) ... ok
test_source_and_output_report_overlap_rejected (test_eu4merge.LayerAndSafetyTests.test_source_and_output_report_overlap_rejected) ... ok
test_source_mutation_after_plan_is_detected (test_eu4merge.LayerAndSafetyTests.test_source_mutation_after_plan_is_detected) ... ok
test_unsafe_paths (test_eu4merge.LayerAndSafetyTests.test_unsafe_paths) ... ok
test_5000_level_nesting (test_eu4merge.ParserTests.test_5000_level_nesting) ... ok
test_errors_and_fingerprints (test_eu4merge.ParserTests.test_errors_and_fingerprints) ... ok
test_multiline_strings_quotes_and_optional_markers (test_eu4merge.ParserTests.test_multiline_strings_quotes_and_optional_markers) ... ok
test_order_duplicates_unicode_arrays_and_spans (test_eu4merge.ParserTests.test_order_duplicates_unicode_arrays_and_spans) ... ok
test_decision_wrappers_merge_child_definitions (test_eu4merge.PriorityTests.test_decision_wrappers_merge_child_definitions) ... ok
test_event_id_numeric_suffixes_are_compared_numerically (test_eu4merge.PriorityTests.test_event_id_numeric_suffixes_are_compared_numerically) ... ok
test_file_bound_common_country_and_unit_data_are_not_global_definition_merged (test_eu4merge.PriorityTests.test_file_bound_common_country_and_unit_data_are_not_global_definition_merged) ... ok
test_ids_preserve_case_with_explicit_ignore_option (test_eu4merge.PriorityTests.test_ids_preserve_case_with_explicit_ignore_option) ... ok
test_localisation_duplicate_in_different_paths_removed (test_eu4merge.PriorityTests.test_localisation_duplicate_in_different_paths_removed) ... ok
test_localisation_same_file_and_cross_file_resolution_with_bom (test_eu4merge.PriorityTests.test_localisation_same_file_and_cross_file_resolution_with_bom) ... ok
test_losing_file_remains_to_shadow_vanilla (test_eu4merge.PriorityTests.test_losing_file_remains_to_shadow_vanilla) ... ok
test_mission_series_is_atomic_and_child_ids_are_resolved_across_surviving_series (test_eu4merge.PriorityTests.test_mission_series_is_atomic_and_child_ids_are_resolved_across_surviving_series) ... ok
test_named_declaration_collision_uses_name (test_eu4merge.PriorityTests.test_named_declaration_collision_uses_name) ... ok
test_named_repeated_declaration_identity_even_when_only_one_per_file (test_eu4merge.PriorityTests.test_named_repeated_declaration_identity_even_when_only_one_per_file) ... ok
test_opaque_assets_and_unregistered_files_use_whole_file_priority (test_eu4merge.PriorityTests.test_opaque_assets_and_unregistered_files_use_whole_file_priority) ... ok
test_reversing_mods_reverses_the_winner (test_eu4merge.PriorityTests.test_reversing_mods_reverses_the_winner) ... ok
test_same_file_unique_events_are_united_and_duplicate_uses_last_mod (test_eu4merge.PriorityTests.test_same_file_unique_events_are_united_and_duplicate_uses_last_mod) ... ok
test_same_id_within_one_mod_uses_filename_then_source_order_and_warns (test_eu4merge.PriorityTests.test_same_id_within_one_mod_uses_filename_then_source_order_and_warns) ... ok
test_same_series_does_not_merge_inner_fields (test_eu4merge.PriorityTests.test_same_series_does_not_merge_inner_fields) ... ok
test_sprites_across_filenames_are_globally_deduplicated (test_eu4merge.PriorityTests.test_sprites_across_filenames_are_globally_deduplicated) ... ok
test_ui_keeps_unique_windows_but_replaces_a_window_atomically (test_eu4merge.PriorityTests.test_ui_keeps_unique_windows_but_replaces_a_window_atomically) ... ok
test_whole_definition_not_deep_merged (test_eu4merge.PriorityTests.test_whole_definition_not_deep_merged) ... ok

----------------------------------------------------------------------
Ran 52 tests in 0.137s

OK
```
