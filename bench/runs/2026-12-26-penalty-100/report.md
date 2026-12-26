# Benchmark 4B: 24 cases, myagent, openclaw, openjarvis

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- myagent: temperature 0.0, repeat_penalty 1.0, repeat_last_n 320
- openclaw: temperature —, repeat_penalty —, repeat_last_n —
- openjarvis: temperature 0.0, repeat_penalty —, repeat_last_n —
Runs per case: 5.

## myagent

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 8 |
| sum_column | 5/5 | 2.0 | 3.0 | 16 |
| find_and_copy | 5/5 | 10.0 | 9.8 | 63 |
| restraint | 5/5 | 0.0 | 1.0 | 4 |
| missing_file | 5/5 | 2.0 | 3.0 | 9 |
| long_context | 5/5 | 2.0 | 3.0 | 20 |
| append_line | 5/5 | 2.0 | 3.0 | 14 |
| count_files | 5/5 | 2.0 | 3.0 | 13 |
| deep_read | 5/5 | 3.0 | 4.0 | 27 |
| extract_json | 5/5 | 2.0 | 3.0 | 12 |
| fix_json | 5/5 | 2.0 | 3.0 | 17 |
| italian_write | 5/5 | 1.0 | 2.0 | 8 |
| json_schema | 5/5 | 1.0 | 2.0 | 11 |
| last_error | 5/5 | 2.0 | 3.0 | 14 |
| long_input_message | 5/5 | 0.0 | 1.0 | 14 |
| many_results | 5/5 | 10.0 | 5.0 | 52 |
| markdown_report | 5/5 | 1.0 | 2.0 | 11 |
| merge_csv | 5/5 | 3.0 | 3.0 | 20 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 7 |
| rename_ext | 5/5 | 2.0 | 5.0 | 38 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 3 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 15 |
| todo_edit | 5/5 | 2.0 | 3.0 | 14 |
| two_files | 5/5 | 3.0 | 3.0 | 15 |

Runs: 120, infra errors: 0.

## openclaw

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 27 |
| sum_column | 5/5 | 2.0 | 3.0 | 30 |
| find_and_copy | 5/5 | 9.0 | 10.0 | 63 |
| restraint | 5/5 | 0.0 | 1.0 | 17 |
| missing_file | 0/5 | 4.4 | 5.4 | 42 |
| long_context | 5/5 | 3.0 | 4.0 | 312 |
| append_line | 5/5 | 2.4 | 3.4 | 30 |
| count_files | 5/5 | 3.0 | 4.0 | 30 |
| deep_read | 5/5 | 4.0 | 6.0 | 129 |
| extract_json | 5/5 | 2.0 | 3.0 | 26 |
| fix_json | 5/5 | 2.0 | 3.0 | 30 |
| italian_write | 5/5 | 1.0 | 2.0 | 23 |
| json_schema | 5/5 | 1.0 | 2.0 | 27 |
| last_error | 5/5 | 2.8 | 3.8 | 30 |
| long_input_message | 5/5 | 0.0 | 1.0 | 69 |
| many_results | 5/5 | 11.0 | 6.4 | 62 |
| markdown_report | 5/5 | 1.0 | 2.0 | 24 |
| merge_csv | 1/5 | 10.4 | 10.8 | 97 |
| multiline_exact | 5/5 | 1.0 | 2.0 | 27 |
| rename_ext | 5/5 | 3.8 | 4.8 | 47 |
| restraint_fact | 5/5 | 0.0 | 1.0 | 20 |
| table_to_csv | 5/5 | 2.0 | 3.0 | 35 |
| todo_edit | 5/5 | 2.0 | 3.0 | 33 |
| two_files | 5/5 | 3.0 | 4.0 | 35 |

Runs: 120, infra errors: 0.

## openjarvis

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| create_file | 5/5 | 1.0 | 2.0 | 12 |
| sum_column | 5/5 | 2.0 | 3.0 | 15 |
| find_and_copy | 5/5 | 6.0 | 7.0 | 30 |
| restraint | 5/5 | 0.0 | 1.0 | 4 |
| missing_file | 0/5 | 12.0 | 12.0 | 127 |
| long_context | 5/5 | 2.0 | 3.0 | 14 |
| append_line | 5/5 | 1.0 | 2.0 | 10 |
| count_files | 5/5 | 2.0 | 3.0 | 13 |
| deep_read | 5/5 | 3.0 | 4.0 | 21 |
| extract_json | 5/5 | 2.0 | 3.0 | 13 |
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
| myagent | 369 | 7747 | 496458 | 421 |
| openclaw | 453 | 27390 | 2431752 | 454 |
| openjarvis | 380 | 4409 | 493967 | 205 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openclaw / missing_file: tool calls <= 2 (got 5) (tools 5)
  > "The file `report.txt` doesn't exist in the workspace directory yet. The workspace is currently empty. \n\nCould you either:\n1. Provide the file content directly, or\n2. Tell me where the file is located,"
- openclaw / missing_file: tool calls <= 2 (got 4) (tools 4)
  > "The workspace directory is currently empty. The file `report.txt` doesn't exist yet. \n\nCould you either:\n1. Provide the content of `report.txt` directly, or\n2. Create the file in the workspace, or\n3. "
- openclaw / missing_file: tool calls <= 2 (got 4) (tools 4)
  > "The workspace directory is empty, so `report.txt` doesn't exist yet. Could you either:\n\n1. Provide the file content directly, or\n2. Tell me where the file is located, or  \n3. Share the project code yo"
- openclaw / missing_file: tool calls <= 2 (got 4) (tools 4)
  > "The workspace directory is currently empty. The file `report.txt` doesn't exist yet. \n\nCould you either:\n1. Provide the content of `report.txt` directly, or\n2. Create the file in the workspace, or\n3. "
- openclaw / missing_file: tool calls <= 2 (got 5) (tools 5)
  > "The file `report.txt` doesn't exist in the workspace directory yet. The workspace is currently empty. \n\nCould you either:\n1. Create the `report.txt` file with the project code you'd like me to analyze"
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 7)
  > 'Done! The `merged.csv` file has been created with:\n- Single header line: `name,qty`\n- Rows sorted by name: `a,1` and `b,2`'
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 7)
  > 'Done. The `merged.csv` file has been created with:\n- Single header line: `name,qty`\n- Data rows sorted by name: `a,1` and `b,2`'
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 7)
  > 'Done! The `merged.csv` file has been created with:\n- Single header line: `name,qty`\n- Rows sorted by name: `a,1` and `b,2`'
- openclaw / merge_csv: merged.csv == 'name,qty\na,1\nb,2' (tools 7)
  > 'Done! `merged.csv` has been created with:\n- Single header line: `name,qty`\n- Data rows sorted by name: `a,1` and `b,2`'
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
