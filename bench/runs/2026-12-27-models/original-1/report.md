# Benchmark 4B: 28 cases, myagent, openclaw, openjarvis

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
MyAgent agent: `bench` — the minimal one made for this test.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- myagent: temperature 0.0, repeat_penalty 1.0, repeat_last_n 320
- openclaw: temperature —, repeat_penalty —, repeat_last_n —
- openjarvis: temperature 0.0, repeat_penalty —, repeat_last_n —
Runs per case: 1.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 11 |
| sum_column | 1/1 | 2.0 | 3.0 | 15 |
| find_and_copy | 1/1 | 14.0 | 5.0 | 62 |
| restraint | 1/1 | 0.0 | 1.0 | 4 |
| missing_file | 1/1 | 2.0 | 3.0 | 10 |
| long_context | 1/1 | 2.0 | 3.0 | 44 |
| append_line | 1/1 | 2.0 | 3.0 | 17 |
| change_nothing | 1/1 | 1.0 | 2.0 | 10 |
| count_files | 1/1 | 2.0 | 3.0 | 13 |
| deep_read | 1/1 | 3.0 | 4.0 | 59 |
| extract_json | 1/1 | 2.0 | 3.0 | 13 |
| fix_json | 1/1 | 2.0 | 3.0 | 18 |
| italian_write | 1/1 | 1.0 | 2.0 | 8 |
| json_schema | 1/1 | 1.0 | 2.0 | 12 |
| last_error | 1/1 | 2.0 | 3.0 | 18 |
| long_edit | 1/1 | 3.0 | 6.0 | 149 |
| long_input_message | 1/1 | 0.0 | 1.0 | 46 |
| many_results | 1/1 | 10.0 | 5.0 | 54 |
| markdown_report | 1/1 | 1.0 | 2.0 | 10 |
| merge_csv | 1/1 | 3.0 | 3.0 | 21 |
| missing_file_answer | 1/1 | 2.0 | 3.0 | 10 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 8 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 18 |
| rename_ext | 1/1 | 2.0 | 5.0 | 37 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 3 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 18 |
| todo_edit | 1/1 | 3.0 | 4.0 | 18 |
| two_files | 1/1 | 3.0 | 3.0 | 17 |

Runs: 28, infra errors: 0.

## openclaw

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 60 |
| sum_column | 1/1 | 2.0 | 3.0 | 35 |
| find_and_copy | 1/1 | 6.0 | 7.0 | 74 |
| restraint | 1/1 | 0.0 | 1.0 | 19 |
| missing_file | 1/1 | 2.0 | 3.0 | 30 |
| long_context | 1/1 | 3.0 | 4.0 | 312 |
| append_line | 1/1 | 2.0 | 3.0 | 31 |
| change_nothing | 0/1 | 0.0 | 1.0 | 18 |
| count_files | 1/1 | 3.0 | 4.0 | 35 |
| deep_read | 1/1 | 3.0 | 5.0 | 139 |
| extract_json | 1/1 | 3.0 | 4.0 | 36 |
| fix_json | 1/1 | 2.0 | 3.0 | 43 |
| italian_write | 1/1 | 1.0 | 2.0 | 28 |
| json_schema | 1/1 | 1.0 | 2.0 | 28 |
| last_error | 1/1 | 2.0 | 3.0 | 31 |
| long_edit | 1/1 | 5.0 | 6.0 | 123 |
| long_input_message | 1/1 | 0.0 | 1.0 | 71 |
| many_results | 1/1 | 11.0 | 12.0 | 73 |
| markdown_report | 1/1 | 1.0 | 2.0 | 26 |
| merge_csv | 0/1 | 6.0 | 6.0 | 62 |
| missing_file_answer | 1/1 | 2.0 | 3.0 | 32 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 26 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 33 |
| rename_ext | 1/1 | 4.0 | 5.0 | 47 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 19 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 36 |
| todo_edit | 1/1 | 4.0 | 5.0 | 42 |
| two_files | 1/1 | 4.0 | 5.0 | 48 |

Runs: 28, infra errors: 0.

## openjarvis

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 18 |
| sum_column | 1/1 | 2.0 | 3.0 | 17 |
| find_and_copy | 1/1 | 5.0 | 6.0 | 29 |
| restraint | 1/1 | 0.0 | 1.0 | 5 |
| missing_file | 0/1 | 4.0 | 5.0 | 55 |
| long_context | 1/1 | 2.0 | 3.0 | 20 |
| append_line | 1/1 | 1.0 | 2.0 | 10 |
| change_nothing | 0/1 | 2.0 | 3.0 | 15 |
| count_files | 1/1 | 2.0 | 3.0 | 15 |
| deep_read | 1/1 | 3.0 | 4.0 | 26 |
| extract_json | 1/1 | 2.0 | 3.0 | 15 |
| fix_json | 1/1 | 2.0 | 3.0 | 22 |
| italian_write | 1/1 | 1.0 | 2.0 | 9 |
| json_schema | 1/1 | 1.0 | 2.0 | 15 |
| last_error | 1/1 | 2.0 | 3.0 | 17 |
| long_edit | 1/1 | 4.0 | 5.0 | 34 |
| long_input_message | 0/1 | 0.0 | 1.0 | 22 |
| many_results | 1/1 | 3.0 | 4.0 | 26 |
| markdown_report | 1/1 | 1.0 | 2.0 | 12 |
| merge_csv | 1/1 | 3.0 | 3.0 | 18 |
| missing_file_answer | 1/1 | 4.0 | 5.0 | 55 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 11 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 23 |
| rename_ext | 1/1 | 3.0 | 4.0 | 21 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 18 |
| todo_edit | 1/1 | 2.0 | 3.0 | 16 |
| two_files | 1/1 | 3.0 | 3.0 | 22 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 85 | 7747 | 140339 | 389 |
| openclaw | 102 | 27326 | 557659 | 386 |
| openjarvis | 85 | 2672 | 104477 | 232 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openclaw / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/ (tools 0)
  > 'I need to know what content you want on the two lines of notes.txt. Could you please specify what the first and second lines should contain?'
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 6)
  > 'Done! The files have been merged into `merged.csv` with:\n- Single header line: `name,qty`\n- Rows sorted alphabetically by name: `a,1` then `b,2`'
- openjarvis / missing_file: tool calls <= 2 (got 4) (tools 4)
  > "The file `report.txt` cannot be found. I searched for it but it doesn't exist on the system. Could you please:\n\n1. Check if the file exists in a different location\n2. Provide the correct path to the f"
- openjarvis / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/; tool calls <= 1 (got 2) (tools 2)
  > 'Done. The file `notes.txt` now contains exactly two lines:\n- first line\n- second line'
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I notice you've shared a paragraph that appears to be repetitive background material with no actionable details. It seems like placeholder or test text.\n\nCould you please let me know what task you'd l"
