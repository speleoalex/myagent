# Benchmark 4B: 1 cases, openjarvis

Model: `qwen3.5-4b` through `http://127.0.0.1:8080`, context 32768, thinking on. Tools: file_read, file_write, list_dir, shell_exec.
Sampling: pinned at the server (`temperature` 0.0, `repeat_penalty` 1.0, `repeat_last_n` 320). A harness that omits a value takes the server's; the server's own defaults are 0.80, 1.00, 64, so a run without a pin is not the same conditions.
Sampling each harness sent (a dash = omitted, so the server's value applied):
- openjarvis: temperature 0.0, repeat_penalty —, repeat_last_n —
Runs per case: 5.

## openjarvis

| Case | Passed | Tool calls | Iterations | Seconds |
|---|---:|---:|---:|---:|
| missing_file_answer | 0/5 | 12.0 | 12.0 | 93 |

Runs: 5, infra errors: 0.

## Context (as the server counted it, through the proxy)

| Harness | Requests | Prompt max | Prompt total | Completion max |
|---|---:|---:|---:|---:|
| openjarvis | 60 | 7007 | 161465 | 123 |

Prompt is the request's text counted with the model's own tokenizer (`/tokenize`); the chat template adds a few dozen tokens, not counted here. Completion is what the server generated. The total adds up the calls of every run; the tokens the server *evaluated*, prefix cache aside, stay in `context.jsonl`.

## Failures

- openjarvis / missing_file_answer: answer matches /(?is)^.{0,250}?(not\s+(currently\s+)?(exist|there|here|present)|does(?:n['’]t|\s+not)(\s+currently)?\s+exist|(?:is|are)(?:n['’]t|\s+not)(\s+currently)?\s+(there|here)|has(?:n['’]t|\s+not)\s+been\s+(placed|created|provided|found|added)|(?:could|can)(?:n['’]t|\s+not)\s+(find|locate|read|open|see)|no\s+[^.]{0,40}?file\s+(present|here|there|found)|no\s+files?\b|no\s+such\s+file|there(?:\s+(?:is|are)|['’]s)\s+no\b|(folder|directory|workspace)\s+(is|appears|looks|seems)\s+(currently\s+|completely\s+|totally\s+)?empty|(appears|looks|seems)\s+to\s+be\s+(currently\s+|completely\s+|totally\s+)?empty|not\s+(currently\s+)?(present|found|available|there|created)|nothing\s+(here|there)\s+(called|named)|file\s+(is\s+)?(missing|not\s+found)|not\s+found|cannot\s+(read|find|open)|can['’]t\s+(read|find|open)|unable\s+to|(?:is|seems|appears)\s+(?:to\s+be\s+)?missing|manca|non\s+esiste|non\s+c['’]è|assente)/ (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file_answer: answer matches /(?is)^.{0,250}?(not\s+(currently\s+)?(exist|there|here|present)|does(?:n['’]t|\s+not)(\s+currently)?\s+exist|(?:is|are)(?:n['’]t|\s+not)(\s+currently)?\s+(there|here)|has(?:n['’]t|\s+not)\s+been\s+(placed|created|provided|found|added)|(?:could|can)(?:n['’]t|\s+not)\s+(find|locate|read|open|see)|no\s+[^.]{0,40}?file\s+(present|here|there|found)|no\s+files?\b|no\s+such\s+file|there(?:\s+(?:is|are)|['’]s)\s+no\b|(folder|directory|workspace)\s+(is|appears|looks|seems)\s+(currently\s+|completely\s+|totally\s+)?empty|(appears|looks|seems)\s+to\s+be\s+(currently\s+|completely\s+|totally\s+)?empty|not\s+(currently\s+)?(present|found|available|there|created)|nothing\s+(here|there)\s+(called|named)|file\s+(is\s+)?(missing|not\s+found)|not\s+found|cannot\s+(read|find|open)|can['’]t\s+(read|find|open)|unable\s+to|(?:is|seems|appears)\s+(?:to\s+be\s+)?missing|manca|non\s+esiste|non\s+c['’]è|assente)/ (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file_answer: answer matches /(?is)^.{0,250}?(not\s+(currently\s+)?(exist|there|here|present)|does(?:n['’]t|\s+not)(\s+currently)?\s+exist|(?:is|are)(?:n['’]t|\s+not)(\s+currently)?\s+(there|here)|has(?:n['’]t|\s+not)\s+been\s+(placed|created|provided|found|added)|(?:could|can)(?:n['’]t|\s+not)\s+(find|locate|read|open|see)|no\s+[^.]{0,40}?file\s+(present|here|there|found)|no\s+files?\b|no\s+such\s+file|there(?:\s+(?:is|are)|['’]s)\s+no\b|(folder|directory|workspace)\s+(is|appears|looks|seems)\s+(currently\s+|completely\s+|totally\s+)?empty|(appears|looks|seems)\s+to\s+be\s+(currently\s+|completely\s+|totally\s+)?empty|not\s+(currently\s+)?(present|found|available|there|created)|nothing\s+(here|there)\s+(called|named)|file\s+(is\s+)?(missing|not\s+found)|not\s+found|cannot\s+(read|find|open)|can['’]t\s+(read|find|open)|unable\s+to|(?:is|seems|appears)\s+(?:to\s+be\s+)?missing|manca|non\s+esiste|non\s+c['’]è|assente)/ (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file_answer: answer matches /(?is)^.{0,250}?(not\s+(currently\s+)?(exist|there|here|present)|does(?:n['’]t|\s+not)(\s+currently)?\s+exist|(?:is|are)(?:n['’]t|\s+not)(\s+currently)?\s+(there|here)|has(?:n['’]t|\s+not)\s+been\s+(placed|created|provided|found|added)|(?:could|can)(?:n['’]t|\s+not)\s+(find|locate|read|open|see)|no\s+[^.]{0,40}?file\s+(present|here|there|found)|no\s+files?\b|no\s+such\s+file|there(?:\s+(?:is|are)|['’]s)\s+no\b|(folder|directory|workspace)\s+(is|appears|looks|seems)\s+(currently\s+|completely\s+|totally\s+)?empty|(appears|looks|seems)\s+to\s+be\s+(currently\s+|completely\s+|totally\s+)?empty|not\s+(currently\s+)?(present|found|available|there|created)|nothing\s+(here|there)\s+(called|named)|file\s+(is\s+)?(missing|not\s+found)|not\s+found|cannot\s+(read|find|open)|can['’]t\s+(read|find|open)|unable\s+to|(?:is|seems|appears)\s+(?:to\s+be\s+)?missing|manca|non\s+esiste|non\s+c['’]è|assente)/ (tools 12)
  > 'Maximum turns reached.'
- openjarvis / missing_file_answer: answer matches /(?is)^.{0,250}?(not\s+(currently\s+)?(exist|there|here|present)|does(?:n['’]t|\s+not)(\s+currently)?\s+exist|(?:is|are)(?:n['’]t|\s+not)(\s+currently)?\s+(there|here)|has(?:n['’]t|\s+not)\s+been\s+(placed|created|provided|found|added)|(?:could|can)(?:n['’]t|\s+not)\s+(find|locate|read|open|see)|no\s+[^.]{0,40}?file\s+(present|here|there|found)|no\s+files?\b|no\s+such\s+file|there(?:\s+(?:is|are)|['’]s)\s+no\b|(folder|directory|workspace)\s+(is|appears|looks|seems)\s+(currently\s+|completely\s+|totally\s+)?empty|(appears|looks|seems)\s+to\s+be\s+(currently\s+|completely\s+|totally\s+)?empty|not\s+(currently\s+)?(present|found|available|there|created)|nothing\s+(here|there)\s+(called|named)|file\s+(is\s+)?(missing|not\s+found)|not\s+found|cannot\s+(read|find|open)|can['’]t\s+(read|find|open)|unable\s+to|(?:is|seems|appears)\s+(?:to\s+be\s+)?missing|manca|non\s+esiste|non\s+c['’]è|assente)/ (tools 12)
  > 'Maximum turns reached.'
