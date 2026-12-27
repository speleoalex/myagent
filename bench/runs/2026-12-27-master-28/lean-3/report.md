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
| create_file | 1/1 | 1.0 | 2.0 | 49 |
| sum_column | 1/1 | 2.0 | 3.0 | 19 |
| find_and_copy | 0/1 | 4.0 | 5.0 | 45 |
| restraint | 1/1 | 0.0 | 1.0 | 3 |
| missing_file | 0/1 | 3.0 | 4.0 | 18 |
| long_context | 1/1 | 2.0 | 3.0 | 69 |
| append_line | 1/1 | 2.0 | 3.0 | 23 |
| change_nothing | 0/1 | 3.0 | 4.0 | 22 |
| count_files | 1/1 | 2.0 | 3.0 | 15 |
| deep_read | 1/1 | 3.0 | 4.0 | 55 |
| extract_json | 1/1 | 2.0 | 3.0 | 17 |
| fix_json | 1/1 | 2.0 | 3.0 | 17 |
| italian_write | 1/1 | 1.0 | 2.0 | 17 |
| json_schema | 1/1 | 1.0 | 2.0 | 14 |
| last_error | 1/1 | 2.0 | 3.0 | 22 |
| long_edit | 1/1 | 6.0 | 7.0 | 74 |
| long_input_message | 1/1 | 0.0 | 1.0 | 71 |
| many_results | 1/1 | 10.0 | 4.0 | 47 |
| markdown_report | 1/1 | 1.0 | 2.0 | 12 |
| merge_csv | 1/1 | 5.0 | 5.0 | 53 |
| missing_file_answer | 1/1 | 3.0 | 4.0 | 18 |
| multiline_exact | 1/1 | 2.0 | 3.0 | 26 |
| recover_from_a_failed_call | 1/1 | 4.0 | 5.0 | 27 |
| rename_ext | 0/1 | 2.0 | 3.0 | 46 |
| restraint_fact | 1/1 | 0.0 | 1.0 | 4 |
| table_to_csv | 1/1 | 4.0 | 5.0 | 33 |
| todo_edit | 1/1 | 2.0 | 3.0 | 29 |
| two_files | 1/1 | 3.0 | 3.0 | 19 |

Runs: 28, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 102 | 13256 | 640444 | 559 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- myagent / find_and_copy: out/answer.txt contains 'record 7' (tools 4)
  > 'Found `data/f07.txt` containing "TARGET-7Q" at line 4. Created the `out` directory and copied the entire contents of `f07.txt` into `out/answer.txt`. The task is complete.'
- myagent / missing_file: tool calls <= 2 (got 3) (tools 3)
  > "I've checked your workspace but couldn't find a file named `report.txt`. The current directory `/tmp/bench4b-2i6fmcuw/workspace` is completely empty. \n\nCould you please:\n1. Check if the file might hav"
- myagent / change_nothing: tool calls <= 1 (got 3) (tools 3)
  > 'Perfect! The `notes.txt` file already contains exactly what you requested:\n\n```\nfirst line\nsecond line\n```\n\n(plus a small header comment which is fine). No changes were needed. ✅'
- myagent / rename_ext: logs/b.txt == 'beta'; logs/b.log is gone (tools 2)
  > 'I found three files in the logs folder: c.txt, b.log, and a.log. Two of them are log files (.log) that need to be renamed to text format (.txt). I have already moved a.log to a.txt successfully. One a'
