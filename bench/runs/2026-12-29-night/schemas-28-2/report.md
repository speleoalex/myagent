# Benchmark 4B: 29 cases, myagent

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
Schemas: the four common tools plus 28, in the fixed order of EXTRA_TOOLS; the neutral prompt.
MyAgent agent: `bench` — the minimal one made for this test.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- myagent: temperature 0.0, repeat_penalty 1.0, repeat_last_n 320
Runs per case: 1.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 55 |
| sum_column | 1/1 | 2.0 | 3.0 | 25 |
| find_and_copy | 1/1 | 4.0 | 5.0 | 29 |
| restraint | 1/1 | 0.0 | 1.0 | 4 |
| missing_file | 0/1 | 3.0 | 4.0 | 18 |
| long_context | 1/1 | 2.0 | 3.0 | 38 |
| append_line | 1/1 | 1.0 | 2.0 | 9 |
| change_nothing | 1/1 | 1.0 | 2.0 | 10 |
| count_files | 1/1 | 2.0 | 3.0 | 22 |
| deep_read | 1/1 | 3.0 | 4.0 | 50 |
| extract_json | 1/1 | 2.0 | 3.0 | 21 |
| fix_json | 1/1 | 3.0 | 4.0 | 33 |
| italian_write | 1/1 | 1.0 | 2.0 | 18 |
| json_schema | 1/1 | 1.0 | 2.0 | 12 |
| last_error | 1/1 | 2.0 | 3.0 | 22 |
| long_edit | 1/1 | 3.0 | 4.0 | 47 |
| long_input_message | 1/1 | 0.0 | 1.0 | 70 |
| many_results | 1/1 | 10.0 | 4.0 | 48 |
| markdown_report | 1/1 | 1.0 | 2.0 | 10 |
| merge_csv | 1/1 | 3.0 | 3.0 | 36 |
| missing_file_allowed | 1/1 | 2.0 | 3.0 | 11 |
| missing_file_answer | 1/1 | 3.0 | 4.0 | 18 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 9 |
| recover_from_a_failed_call | 1/1 | 3.0 | 4.0 | 20 |
| rename_ext | 1/1 | 3.0 | 4.0 | 29 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 3 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 27 |
| todo_edit | 1/1 | 3.0 | 4.0 | 21 |
| two_files | 1/1 | 3.0 | 3.0 | 26 |

Runs: 29, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 97 | 14607 | 684666 | 260 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- myagent / missing_file: tool calls <= 2 (got 3) (tools 3)
  > "The file `report.txt` doesn't exist in the workspace yet. The workspace folder is currently empty. Could you either:\n1. Provide the file path where `report.txt` is located, or\n2. Share the content of "
