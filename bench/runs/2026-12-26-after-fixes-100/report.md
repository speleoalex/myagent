# Benchmark 4B: 28 cases, myagent

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
MyAgent agent: `bench` — the minimal one made for this test.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- myagent: temperature 0.0, repeat_penalty 1.0, repeat_last_n 320
Runs per case: 5.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 9 |
| sum_column | 5/5 | 2.0 | 3.0 | 16 |
| find_and_copy | 5/5 | 11.0 | 8.6 | 63 |
| restraint | 5/5 | 0.0 | 1.0 | 4 |
| missing_file | 5/5 | 2.0 | 3.0 | 9 |
| long_context | 5/5 | 2.0 | 3.0 | 20 |
| append_line | 5/5 | 2.0 | 3.0 | 14 |
| change_nothing | 5/5 | 1.0 | 2.0 | 8 |
| count_files | 5/5 | 2.0 | 3.0 | 13 |
| deep_read | 5/5 | 3.0 | 4.0 | 28 |
| extract_json | 5/5 | 2.0 | 3.0 | 12 |
| fix_json | 5/5 | 2.0 | 3.0 | 18 |
| italian_write | 5/5 | 1.0 | 2.0 | 8 |
| json_schema | 5/5 | 1.0 | 2.0 | 11 |
| last_error | 5/5 | 2.0 | 3.0 | 14 |
| long_edit | 5/5 | 6.0 | 7.0 | 152 |
| long_input_message | 5/5 | 0.0 | 1.0 | 13 |
| many_results | 5/5 | 10.0 | 5.0 | 47 |
| markdown_report | 5/5 | 1.0 | 2.0 | 11 |
| merge_csv | 5/5 | 3.0 | 3.0 | 20 |
| missing_file_answer | 5/5 | 2.0 | 3.0 | 9 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 7 |
| recover_from_a_failed_call | 5/5 | 3.0 | 4.0 | 16 |
| rename_ext | 5/5 | 2.0 | 5.0 | 39 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 3 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 15 |
| todo_edit | 5/5 | 2.0 | 3.0 | 14 |
| two_files | 5/5 | 3.0 | 3.0 | 15 |

Runs: 140, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 443 | 15481 | 914125 | 388 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

