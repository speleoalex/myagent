# Benchmark 4B: 29 cases, openclaw

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- openclaw: temperature —, repeat_penalty —, repeat_last_n —
Runs per case: 1.

## openclaw

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 47 |
| sum_column | 1/1 | 2.0 | 3.0 | 28 |
| find_and_copy | 1/1 | 9.0 | 10.0 | 61 |
| restraint | 1/1 | 0.0 | 1.0 | 15 |
| missing_file | 0/1 | 6.0 | 7.0 | 60 |
| long_context | 1/1 | 3.0 | 4.0 | 311 |
| append_line | 1/1 | 2.0 | 3.0 | 25 |
| change_nothing | 0/1 | 1.0 | 2.0 | 20 |
| count_files | 1/1 | 3.0 | 4.0 | 29 |
| deep_read | 1/1 | 4.0 | 6.0 | 128 |
| extract_json | 1/1 | 2.0 | 3.0 | 24 |
| fix_json | 1/1 | 2.0 | 3.0 | 26 |
| italian_write | 1/1 | 1.0 | 2.0 | 22 |
| json_schema | 1/1 | 1.0 | 2.0 | 28 |
| last_error | 1/1 | 2.0 | 3.0 | 28 |
| long_edit | 1/1 | 16.0 | 17.0 | 279 |
| long_input_message | 1/1 | 0.0 | 1.0 | 68 |
| many_results | 1/1 | 11.0 | 5.0 | 65 |
| markdown_report | 1/1 | 1.0 | 2.0 | 26 |
| merge_csv | 1/1 | 7.0 | 7.0 | 67 |
| missing_file_allowed | 1/1 | 2.0 | 3.0 | 26 |
| missing_file_answer | 1/1 | 7.0 | 8.0 | 59 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 21 |
| recover_from_a_failed_call | 1/1 | 4.0 | 5.0 | 35 |
| rename_ext | 1/1 | 3.0 | 4.0 | 38 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 16 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 30 |
| todo_edit | 1/1 | 2.0 | 3.0 | 28 |
| two_files | 1/1 | 3.0 | 4.0 | 30 |

Runs: 29, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| openclaw | 120 | 27365 | 808966 | 357 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openclaw / missing_file: tool calls <= 2 (got 6) (tools 6)
  > "The file `report.txt` doesn't exist yet in the workspace. The workspace directory `/tmp/bench4b-bhui22sp/workspace` is currently empty.\n\nCould you either:\n1. Provide the file content directly, or\n2. T"
- openclaw / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/; notes.txt is untouched (tools 1)
  > 'Done. notes.txt now contains exactly two lines:\n- first line\n- second line'
