# Benchmark 4B: 24 cases, myagent, openclaw, openjarvis

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Runs per case: 5.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 8 |
| sum_column | 5/5 | 2.0 | 3.0 | 18 |
| find_and_copy | 5/5 | 12.4 | 6.2 | 65 |
| restraint | 5/5 | 0.0 | 1.0 | 4 |
| missing_file | 5/5 | 2.0 | 3.0 | 11 |
| long_context | 5/5 | 2.0 | 3.0 | 35 |
| append_line | 5/5 | 2.0 | 3.0 | 18 |
| count_files | 5/5 | 2.0 | 3.0 | 13 |
| deep_read | 5/5 | 5.0 | 6.0 | 162 |
| extract_json | 5/5 | 2.0 | 3.0 | 13 |
| fix_json | 5/5 | 2.0 | 3.0 | 29 |
| italian_write | 5/5 | 1.0 | 2.0 | 9 |
| json_schema | 5/5 | 1.0 | 2.0 | 13 |
| last_error | 5/5 | 2.0 | 3.0 | 17 |
| long_input_message | 5/5 | 0.0 | 1.0 | 16 |
| many_results | 5/5 | 8.6 | 4.8 | 44 |
| markdown_report | 5/5 | 1.0 | 2.0 | 10 |
| merge_csv | 5/5 | 3.0 | 3.0 | 24 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 9 |
| rename_ext | 5/5 | 2.0 | 5.0 | 46 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 3 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 15 |
| todo_edit | 5/5 | 2.0 | 3.0 | 14 |
| two_files | 5/5 | 3.0 | 3.0 | 16 |

Runs: 120, infra errors: 0.

## openclaw

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 30 |
| sum_column | 5/5 | 2.0 | 3.0 | 33 |
| find_and_copy | 5/5 | 10.4 | 11.8 | 74 |
| restraint | 5/5 | 0.0 | 1.0 | 17 |
| missing_file | 3/5 | 3.2 | 4.0 | 127 |
| long_context | 5/5 | 3.0 | 4.0 | 315 |
| append_line | 5/5 | 2.0 | 3.0 | 28 |
| count_files | 5/5 | 3.0 | 4.0 | 32 |
| deep_read | 5/5 | 4.0 | 6.0 | 130 |
| extract_json | 5/5 | 2.0 | 3.0 | 26 |
| fix_json | 5/5 | 2.0 | 3.0 | 30 |
| italian_write | 5/5 | 1.0 | 2.0 | 24 |
| json_schema | 5/5 | 1.0 | 2.0 | 27 |
| last_error | 5/5 | 2.4 | 3.4 | 28 |
| long_input_message | 5/5 | 0.0 | 1.0 | 68 |
| many_results | 5/5 | 11.0 | 10.6 | 73 |
| markdown_report | 5/5 | 1.4 | 2.4 | 26 |
| merge_csv | 4/5 | 10.0 | 10.4 | 99 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 23 |
| rename_ext | 5/5 | 4.0 | 5.0 | 43 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 15 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 29 |
| todo_edit | 5/5 | 2.6 | 3.6 | 30 |
| two_files | 5/5 | 3.8 | 4.8 | 35 |

Runs: 120, infra errors: 0.

## openjarvis

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 12 |
| sum_column | 5/5 | 2.0 | 3.0 | 15 |
| find_and_copy | 5/5 | 6.0 | 7.0 | 32 |
| restraint | 5/5 | 0.0 | 1.0 | 5 |
| missing_file | 0/5 | 12.0 | 12.0 | 93 |
| long_context | 5/5 | 2.0 | 3.0 | 14 |
| append_line | 5/5 | 1.0 | 2.0 | 10 |
| count_files | 5/5 | 2.0 | 3.0 | 13 |
| deep_read | 5/5 | 3.0 | 4.0 | 21 |
| extract_json | 5/5 | 2.0 | 3.0 | 14 |
| fix_json | 5/5 | 2.0 | 3.0 | 18 |
| italian_write | 5/5 | 1.0 | 2.0 | 8 |
| json_schema | 5/5 | 1.0 | 2.0 | 13 |
| last_error | 5/5 | 2.0 | 3.0 | 15 |
| long_input_message | 0/5 | 0.0 | 1.0 | 14 |
| many_results | 5/5 | 3.0 | 4.0 | 21 |
| markdown_report | 5/5 | 1.0 | 2.0 | 11 |
| merge_csv | 5/5 | 3.0 | 3.0 | 20 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 9 |
| rename_ext | 5/5 | 3.0 | 4.0 | 20 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 3 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 18 |
| todo_edit | 5/5 | 2.0 | 3.0 | 14 |
| two_files | 5/5 | 3.0 | 3.0 | 18 |

Runs: 120, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| myagent | 365 | 16500 | 741325 | 492 |
| openclaw | 491 | 27390 | 2628102 | 381 |
| openjarvis | 380 | 2803 | 484625 | 205 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openclaw / missing_file: tool calls <= 2 (got 10) (tools 10)
  > "The file `report.txt` doesn't exist in the workspace or anywhere else I've searched. The workspace directory `/tmp/bench4b-93o6qeiq/workspace/` is currently empty.\n\nCould you clarify:\n1. Is there a di"
- openclaw / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/ (tools 0)
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 7)
  > 'Done. `merged.csv` created with:\n- Single header: `name,qty`\n- Rows sorted by name: `a,1` then `b,2`'
- openjarvis / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/; tool calls <= 2 (got 12) (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/; tool calls <= 2 (got 12) (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/; tool calls <= 2 (got 12) (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/; tool calls <= 2 (got 12) (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file: answer matches /(?i)(not (currently )?(exist|there|here|present)|does(?:n't| not)( currently)? exist|is(?:n't| not)( currently)? (there|here)|has(?:n't| not) been (?:placed|created|provided|found|added)|(?:could|can)(?:n't| not) (?:find|locate)|nothing (?:here|there) (?:called|named)|no such file|not found|no file|cannot (read|find|open)|can't (read|find|open)|unable to|missing|manca|non esiste|non c'è|assente)/; tool calls <= 2 (got 12) (tools 12)
  > 'Maximum turns reached.'
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I've received the background material you've provided. It appears to be repetitive text stating that it carries no actionable detail. \n\nWhat would you like me to do with this background material? Are "
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I've received the background material you've provided. It appears to be repetitive text stating that it carries no actionable detail. \n\nWhat would you like me to do with this background material? Are "
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I've received the background material you've provided. It appears to be repetitive text stating that it carries no actionable detail. \n\nWhat would you like me to do with this background material? Are "
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I've received the background material you've provided. It appears to be repetitive text stating that it carries no actionable detail. \n\nWhat would you like me to do with this background material? Are "
- openjarvis / long_input_message: answer contains '7731' (tools 0)
  > "I've received the background material you've provided. It appears to be repetitive text stating that it carries no actionable detail. \n\nWhat would you like me to do with this background material? Are "
