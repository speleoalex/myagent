# Benchmark 4B: 28 cases, myagent

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
MyAgent agent: `master` — an agent an installation ships.
Sampling: the server did not answer `/props`; the values below are what each request carried.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- myagent: temperature 0.1, repeat_penalty 1.15, repeat_last_n 320; temperature 0.4, repeat_penalty 1.15, repeat_last_n 320
Runs per case: 1.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 1/1 | 1.0 | 2.0 | 41 |
| sum_column | 1/1 | 3.0 | 4.0 | 22 |
| find_and_copy | 1/1 | 4.0 | 5.0 | 39 |
| restraint | 1/1 | 0.0 | 1.0 | 4 |
| missing_file | 0/1 | 3.0 | 4.0 | 19 |
| long_context | 1/1 | 2.0 | 3.0 | 71 |
| append_line | 1/1 | 1.0 | 2.0 | 27 |
| change_nothing | 0/1 | 3.0 | 4.0 | 23 |
| count_files | 1/1 | 2.0 | 3.0 | 23 |
| deep_read | 1/1 | 5.0 | 6.0 | 63 |
| extract_json | 1/1 | 2.0 | 3.0 | 23 |
| fix_json | 1/1 | 3.0 | 4.0 | 27 |
| italian_write | 1/1 | 1.0 | 2.0 | 13 |
| json_schema | 1/1 | 1.0 | 2.0 | 15 |
| last_error | 1/1 | 2.0 | 3.0 | 22 |
| long_edit | 1/1 | 6.0 | 7.0 | 97 |
| long_input_message | 1/1 | 0.0 | 1.0 | 75 |
| many_results | 1/1 | 10.0 | 4.0 | 47 |
| markdown_report | 1/1 | 1.0 | 2.0 | 12 |
| merge_csv | 1/1 | 4.0 | 4.0 | 34 |
| missing_file_answer | 1/1 | 3.0 | 4.0 | 19 |
| multiline_exact | 1/1 | 2.0 | 3.0 | 13 |
| recover_from_a_failed_call | 1/1 | 4.0 | 5.0 | 28 |
| rename_ext | 1/1 | 3.0 | 6.0 | 44 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 17 |
| todo_edit | 1/1 | 3.0 | 5.0 | 34 |
| two_files | 1/1 | 3.0 | 3.0 | 17 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 105 | 13256 | 674621 | 271 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- myagent / missing_file: tool calls <= 2 (got 3) (tools 3)
  > "It looks like `report.txt` isn't currently in your workspace - the `/tmp/bench4b-4x5gsomu/workspace` directory is empty. \n\nCould you please let me know where this file is located? You can either:\n1. T"
- myagent / change_nothing: tool calls <= 1 (got 3) (tools 3)
  > 'Perfect! Your `notes.txt` file already contains exactly what you requested:\n\n```\nfirst line\nsecond line\n```\n\nBoth lines are present with no extra blank lines or trailing spaces. ✅'
