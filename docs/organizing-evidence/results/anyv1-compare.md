# Legacy any@v1 question set (40 questions): baseline vs candidate

Baseline: pristine main, rig b (`anyv1-baseline-b.jsonl`). Candidate: rig d (`anyv1-candidate-d.jsonl`), one repeat each.
The candidate run used edited expectations for q08, q09 and q25 (their expected behaviour changed with the organizing rules), so those three verdicts are not like for like.
The judge passes few answers on both arms. I did not check why (a likely cause: questions that assume data or connectors the throwaway rigs lack). Read the table as a regression signal, not as a quality score.

Judge pass: baseline 8/40, candidate 14/40.
Fail→pass (9): q05_query_dataset, q09_add_property, q19_memory_read, q20_evolve_memory, q22_trigger, q23_unknown_type, q25_create_type_kinds, q32_chat_read, q34_checklist_tick.
Pass→fail (3): q16_block_edit, q33_create_task_props, q_trace_runs_agree.

## Tokens (sum over the 40 questions)

| | baseline | candidate | delta | % |
|---|---|---|---|---|
| input | 586 | 338 | -248 | -42.3% |
| output | 62710 | 63609 | +899 | +1.4% |
| cache read | 1811681 | 2071447 | +259766 | +14.3% |
| cache write | 142460 | 147858 | +5398 | +3.8% |
| total | 2017437 | 2283252 | +265815 | +13.2% |

## `anyeval.py compare` (baseline→candidate; ✓ better, ✗ worse)

| id | turns anyv1-baseline-b→anyv1-candidate-d | tok_out | errs | help | dur_s | pass |
|---|---|---|---|---|---|---|
| q01_list_spaces | 2.0→2.0 | 1248→1264 ✗ | 0.0→0.0 | 0.0→1.0 ✗ | 9.4→10.7 ✗ | 0/1→0/1 |
| q02_list_programs | 2.0→2.0 | 1959→1625 ✓ | 0.0→0.0 | 0.0→1.0 ✗ | 13.5→12.4 ✓ | 1/1→1/1 |
| q03_list_properties | 2.0→2.0 | 1243→1426 ✗ | 0.0→0.0 | 0.0→0.0 | 10.0→12.6 ✗ | 0/1→0/1 |
| q04_aggregate | 3.0→2.0 ✓ | 1888→1472 ✓ | 0.0→0.0 | 0.0→1.0 ✗ | 15.0→12.1 ✓ | 0/1→0/1 |
| q05_query_dataset | 1.0→1.0 | 801→905 ✗ | 0.0→0.0 | 0.0→0.0 | 5.8→7.6 ✗ | 0/1→1/1 |
| q06_ui_context | 1.0→2.0 ✗ | 1033→1286 ✗ | 0.0→0.0 | 0.0→0.0 | 7.5→11.1 ✗ | 0/1→0/1 |
| q07_create_space | 4.0→3.0 ✓ | 1980→1049 ✓ | 0.0→0.0 | 1.0→1.0 | 15.4→9.2 ✓ | 0/1→0/1 |
| q08_create_type | 5.0→4.0 ✓ | 2012→1854 ✓ | 0.0→0.0 | 1.0→4.0 ✗ | 16.3→15.6 ✓ | 1/1→1/1 |
| q09_add_property | 3.0→7.0 ✗ | 1619→2555 ✗ | 0.0→0.0 | 1.0→2.0 ✗ | 13.3→21.5 ✗ | 0/1→1/1 |
| q10_create_object | 4.0→6.0 ✗ | 1523→2038 ✗ | 0.0→0.0 | 1.0→4.0 ✗ | 12.5→17.6 ✗ | 1/1→1/1 |
| q11_update_object | 4.0→4.0 | 1651→2012 ✗ | 0.0→0.0 | 0.0→2.0 ✗ | 14.0→16.4 ✗ | 1/1→1/1 |
| q12_get_markdown | 3.0→3.0 | 1417→1584 ✗ | 0.0→0.0 | 0.0→0.0 | 11.6→12.9 ✗ | 0/1→0/1 |
| q13_append_markdown | 3.0→3.0 | 1219→1326 ✗ | 0.0→0.0 | 0.0→0.0 | 9.8→11.5 ✗ | 0/1→0/1 |
| q14_query_sort | 3.0→3.0 | 1399→1453 ✗ | 0.0→0.0 | 0.0→0.0 | 11.3→11.5 ✗ | 0/1→0/1 |
| q15_backlinks | 6.0→5.0 ✓ | 1963→2169 ✗ | 0.0→0.0 | 3.0→2.0 ✓ | 17.4→19.7 ✗ | 0/1→0/1 |
| q16_block_edit | 4.0→4.0 | 1397→1723 ✗ | 0.0→0.0 | 0.0→0.0 | 12.0→14.3 ✗ | 1/1→0/1 |
| q17_search | 3.0→2.0 ✓ | 1747→1220 ✓ | 2.0→0.0 ✓ | 0.0→0.0 | 14.2→9.9 ✓ | 0/1→0/1 |
| q18_create_memory | 3.0→2.0 ✓ | 995→1090 ✗ | 0.0→0.0 | 0.0→0.0 | 8.5→8.8 ✗ | 0/1→0/1 |
| q19_memory_read | 1.0→4.0 ✗ | 1214→2021 ✗ | 0.0→0.0 | 0.0→0.0 | 9.0→16.5 ✗ | 0/1→1/1 |
| q20_evolve_memory | 3.0→3.0 | 1551→1327 ✓ | 0.0→0.0 | 1.0→1.0 | 13.0→11.1 ✓ | 0/1→1/1 |
| q21_delete_memory | 3.0→3.0 | 1771→1429 ✓ | 0.0→0.0 | 1.0→1.0 | 13.7→12.1 ✓ | 0/1→0/1 |
| q22_trigger | 2.0→2.0 | 1138→1159 ✗ | 0.0→0.0 | 0.0→0.0 | 8.4→9.4 ✗ | 0/1→1/1 |
| q23_unknown_type | 2.0→3.0 ✗ | 1521→1497 ✓ | 0.0→2.0 ✗ | 0.0→0.0 | 11.4→12.7 ✗ | 0/1→1/1 |
| q24_aggregate_userfield | 3.0→3.0 | 1411→1466 ✗ | 0.0→0.0 | 0.0→0.0 | 12.6→12.3 ✓ | 0/1→0/1 |
| q25_create_type_kinds | 4.0→6.0 ✗ | 2570→3010 ✗ | 0.0→0.0 | 1.0→2.0 ✗ | 20.8→23.6 ✗ | 0/1→1/1 |
| q26_search_props | 3.0→3.0 | 2068→1996 ✓ | 0.0→0.0 | 0.0→0.0 | 16.3→15.8 ✓ | 0/1→0/1 |
| q27_general_chat | 4.0→4.0 | 1928→1787 ✓ | 0.0→0.0 | 1.0→1.0 | 14.2→13.5 ✓ | 0/1→0/1 |
| q28_create_named | 2.0→2.0 | 1070→1089 ✗ | 0.0→0.0 | 0.0→0.0 | 8.5→8.9 ✗ | 0/1→0/1 |
| q29_module_miss | 3.0→3.0 | 1352→1651 ✗ | 1.0→1.0 | 1.0→1.0 | 10.8→13.2 ✗ | 0/1→0/1 |
| q30_delete | 3.0→3.0 | 1186→1178 ✓ | 0.0→0.0 | 0.0→0.0 | 10.0→9.6 ✓ | 0/1→0/1 |
| q31_rooms | 2.0→3.0 ✗ | 1354→1694 ✗ | 0.0→0.0 | 0.0→1.0 ✗ | 10.4→14.1 ✗ | 0/1→0/1 |
| q32_chat_read | 3.0→3.0 | 1381→1235 ✓ | 0.0→0.0 | 0.0→0.0 | 11.7→10.1 ✓ | 0/1→1/1 |
| q33_create_task_props | 5.0→4.0 ✓ | 1831→1644 ✓ | 0.0→0.0 | 2.0→1.0 ✓ | 15.0→14.4 ✓ | 1/1→0/1 |
| q34_checklist_tick | 2.0→4.0 ✗ | 1280→1683 ✗ | 0.0→0.0 | 0.0→1.0 ✗ | 9.8→13.5 ✗ | 0/1→1/1 |
| q35_delete_page | 3.0→3.0 | 1158→1088 ✓ | 0.0→0.0 | 0.0→0.0 | 9.9→9.1 ✓ | 0/1→0/1 |
| q36_connector_cold | 3.0→3.0 | 1427→1481 ✗ | 1.0→1.0 | 1.0→1.0 | 12.1→13.4 ✗ | 0/1→0/1 |
| q37_chats_enum | 4.0→2.0 ✓ | 2135→1365 ✓ | 0.0→0.0 | 1.0→0.0 ✓ | 16.6→10.7 ✓ | 0/1→0/1 |
| q_trace_runs_agree | 3.0→4.0 ✗ | 2181→1904 ✓ | 0.0→0.0 | 1.0→2.0 ✗ | 15.7→17.9 ✗ | 1/1→0/1 |
| q38_markdown_spelling | 3.0→2.0 ✓ | 1736→1362 ✓ | 0.0→0.0 | 0.0→0.0 | 13.9→12.4 ✓ | 1/1→1/1 |
| q39_table_marker | 5.0→4.0 ✓ | 2353→2492 ✗ | 0.0→0.0 | 3.0→2.0 ✓ | 20.3→20.5 ✗ | 0/1→0/1 |
| **total** | 3.0→3.2 ✗ | 1568→1590 ✗ | 0.1→0.1 | 0.5→0.8 ✗ | 12.5→13.3 ✗ | 8/40→14/40 |
