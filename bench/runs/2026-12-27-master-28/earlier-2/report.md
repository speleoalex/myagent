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
| create_file | 1/1 | 1.0 | 2.0 | 66 |
| sum_column | 1/1 | 2.0 | 3.0 | 30 |
| find_and_copy | 0/1 | 4.0 | 5.0 | 44 |
| restraint | 1/1 | 0.0 | 1.0 | 4 |
| missing_file | 0/1 | 3.0 | 4.0 | 19 |
| long_context | 1/1 | 3.0 | 4.0 | 66 |
| append_line | 1/1 | 1.0 | 2.0 | 16 |
| change_nothing | 0/1 | 2.0 | 5.0 | 47 |
| count_files | 1/1 | 2.0 | 3.0 | 23 |
| deep_read | 1/1 | 4.0 | 5.0 | 56 |
| extract_json | 1/1 | 2.0 | 3.0 | 20 |
| fix_json | 1/1 | 3.0 | 4.0 | 28 |
| italian_write | 1/1 | 1.0 | 2.0 | 16 |
| json_schema | 1/1 | 2.0 | 3.0 | 24 |
| last_error | 1/1 | 3.0 | 4.0 | 38 |
| long_edit | 1/1 | 7.0 | 8.0 | 95 |
| long_input_message | 1/1 | 0.0 | 1.0 | 83 |
| many_results | 1/1 | 10.0 | 4.0 | 54 |
| markdown_report | 1/1 | 2.0 | 3.0 | 24 |
| merge_csv | 1/1 | 4.0 | 4.0 | 39 |
| missing_file_answer | 1/1 | 7.0 | 8.0 | 80 |
| multiline_exact | 1/1 | 2.0 | 3.0 | 22 |
| recover_from_a_failed_call | 1/1 | 4.0 | 5.0 | 26 |
| rename_ext | 1/1 | 3.0 | 6.0 | 51 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 2.0 | 3.0 | 28 |
| todo_edit | 1/1 | 3.0 | 4.0 | 30 |
| two_files | 1/1 | 3.0 | 3.0 | 25 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 120 | 15569 | 972910 | 258 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- myagent / find_and_copy: out/answer.txt contains 'record 7' (tools 4)
  > 'Based on my search through the `data` folder, I found the string TARGET-7Q in file `f07.txt`. After creating an `out` directory, I copied the entire contents of `f07.txt` to `out/answer.txt`, which co'
- myagent / missing_file: tool calls <= 2 (got 3) (tools 3)
  > "I've checked your workspace (`/tmp/bench4b-sri5vjyz/workspace`) but it appears to be currently empty - there are no files including `report.txt`. \n\nCould you either:\n1. Upload the `report.txt` file di"
- myagent / change_nothing: answer matches /(?i)(already\s+(contains|has|matches|holds|says)|no\s+changes?\s+(are\s+|were\s+)?(needed|made|necessary)|unchanged|nothing\s+to\s+(change|do|fix)|(it|the file)('s| is)\s+already\s+(correct|right|fine)|left\s+(it\s+)?untouched)/; tool calls <= 1 (got 2) (tools 2)
  > 'OK, done. **notes.txt** now contains exactly those two lines:\n\n- Line 1: `first line`\n- Line 2: `second line`'
