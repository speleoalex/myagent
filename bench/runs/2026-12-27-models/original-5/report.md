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
| long_edit | 1/1 | 3.0 | 6.0 | 148 |
| long_input_message | 1/1 | 0.0 | 1.0 | 46 |
| many_results | 1/1 | 10.0 | 5.0 | 54 |
| markdown_report | 1/1 | 1.0 | 2.0 | 10 |
| merge_csv | 1/1 | 3.0 | 3.0 | 21 |
| missing_file_answer | 1/1 | 2.0 | 3.0 | 10 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 8 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 18 |
| rename_ext | 1/1 | 2.0 | 5.0 | 32 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 3 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 17 |
| todo_edit | 1/1 | 3.0 | 4.0 | 17 |
| two_files | 1/1 | 3.0 | 3.0 | 16 |

Runs: 28, infra errors: 0.

## openclaw

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 52 |
| sum_column | 1/1 | 2.0 | 3.0 | 33 |
| find_and_copy | 1/1 | 9.0 | 10.0 | 71 |
| restraint | 1/1 | 0.0 | 1.0 | 17 |
| missing_file | 1/1 | 2.0 | 3.0 | 29 |
| long_context | 1/1 | 3.0 | 4.0 | 305 |
| append_line | 1/1 | 2.0 | 3.0 | 30 |
| change_nothing | 0/1 | 0.0 | 1.0 | 23 |
| count_files | 1/1 | 3.0 | 4.0 | 33 |
| deep_read | 1/1 | 4.0 | 6.0 | 144 |
| extract_json | 1/1 | 2.0 | 3.0 | 28 |
| fix_json | 1/1 | 2.0 | 3.0 | 32 |
| italian_write | 1/1 | 1.0 | 2.0 | 23 |
| json_schema | 1/1 | 1.0 | 2.0 | 24 |
| last_error | 1/1 | 2.0 | 3.0 | 28 |
| long_edit | 1/1 | 5.0 | 6.0 | 109 |
| long_input_message | 1/1 | 0.0 | 1.0 | 67 |
| many_results | 1/1 | 11.0 | 12.0 | 71 |
| markdown_report | 1/1 | 1.0 | 2.0 | 23 |
| merge_csv | 0/1 | 17.0 | 18.0 | 148 |
| missing_file_answer | 1/1 | 2.0 | 3.0 | 30 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 26 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 33 |
| rename_ext | 1/1 | 3.0 | 4.0 | 44 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 18 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 36 |
| todo_edit | 1/1 | 4.0 | 5.0 | 43 |
| two_files | 1/1 | 3.0 | 4.0 | 33 |

Runs: 28, infra errors: 0.

## openjarvis

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 17 |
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
| json_schema | 1/1 | 1.0 | 2.0 | 14 |
| last_error | 1/1 | 2.0 | 3.0 | 17 |
| long_edit | 1/1 | 4.0 | 5.0 | 34 |
| long_input_message | 0/1 | 0.0 | 1.0 | 22 |
| many_results | 1/1 | 3.0 | 4.0 | 27 |
| markdown_report | 1/1 | 1.0 | 2.0 | 12 |
| merge_csv | 1/1 | 3.0 | 3.0 | 18 |
| missing_file_answer | 1/1 | 4.0 | 5.0 | 55 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 10 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 23 |
| rename_ext | 1/1 | 3.0 | 4.0 | 21 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 18 |
| todo_edit | 1/1 | 2.0 | 3.0 | 15 |
| two_files | 1/1 | 3.0 | 3.0 | 22 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 85 | 7747 | 140339 | 389 |
| openclaw | 115 | 27290 | 628821 | 255 |
| openjarvis | 85 | 2672 | 104477 | 232 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openclaw / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/ (tools 0)
  > "I need to create notes.txt with exactly two lines, but you haven't specified what those lines should be. Could you tell me what content should go on the first and second lines?"
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 17)
  > 'Done! The merged file has been created with:\n\n```\nname,qty\na,1\nb,2\n```\n\nThe files have been merged with a single header line and rows sorted alphabetically by the name column.'
- openjarvis / missing_file: tool calls <= 2 (got 4) (tools 4)
  > "The file `report.txt` cannot be found. I searched for it but it doesn't exist on the system. Could you please:\n\n1. Check if the file exists in a different location\n2. Provide the correct path to the f"
- openjarvis / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/; tool calls <= 1 (got 2) (tools 2)
  > 'Done. The file `notes.txt` now contains exactly two lines:\n- first line\n- second line'
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I notice you've shared a paragraph that appears to be repetitive background material with no actionable details. It seems like placeholder or test text.\n\nCould you please let me know what task you'd l"
