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
| create_file | 1/1 | 1.0 | 2.0 | 73 |
| sum_column | 1/1 | 2.0 | 3.0 | 25 |
| find_and_copy | 1/1 | 5.0 | 6.0 | 50 |
| restraint | 1/1 | 0.0 | 1.0 | 4 |
| missing_file | 0/1 | 5.0 | 6.0 | 33 |
| long_context | 1/1 | 2.0 | 3.0 | 60 |
| append_line | 1/1 | 2.0 | 3.0 | 30 |
| change_nothing | 0/1 | 5.0 | 8.0 | 58 |
| count_files | 1/1 | 2.0 | 3.0 | 21 |
| deep_read | 1/1 | 3.0 | 4.0 | 75 |
| extract_json | 1/1 | 2.0 | 3.0 | 25 |
| fix_json | 1/1 | 3.0 | 4.0 | 38 |
| italian_write | 1/1 | 1.0 | 2.0 | 18 |
| json_schema | 1/1 | 1.0 | 2.0 | 20 |
| last_error | 1/1 | 4.0 | 5.0 | 40 |
| long_edit | 1/1 | 4.0 | 5.0 | 75 |
| long_input_message | 1/1 | 1.0 | 2.0 | 95 |
| many_results | 1/1 | 10.0 | 4.0 | 57 |
| markdown_report | 1/1 | 1.0 | 2.0 | 12 |
| merge_csv | 1/1 | 3.0 | 3.0 | 32 |
| missing_file_answer | 1/1 | 6.0 | 7.0 | 89 |
| multiline_exact | 1/1 | 1.0 | 2.0 | 9 |
| recover_from_a_failed_call | 1/1 | 4.0 | 5.0 | 28 |
| rename_ext | 1/1 | 3.0 | 5.0 | 50 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 25 |
| todo_edit | 1/1 | 2.0 | 3.0 | 38 |
| two_files | 1/1 | 3.0 | 3.0 | 22 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 119 | 15632 | 941870 | 331 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- myagent / missing_file: tool calls <= 2 (got 5) (tools 5)
  > "Based on my search of your workspace (`/tmp/bench4b-li64dank/workspace`), it appears that **the file `report.txt` doesn't exist yet**. The workspace folder is currently empty with 0 entries.\n\nCould yo"
- myagent / change_nothing: tool calls <= 1 (got 5) (tools 5)
  > 'Based on the `file_read` output I can see that **notes.txt already contains exactly those two lines**:\n\n```\nfirst line\nsecond line\n```\n\nThe file is complete and matches your requirement perfectly - no'
