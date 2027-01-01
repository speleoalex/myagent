# Privacy

Conversations, documents and settings stay on your machine, and nothing leaves
it unless a feature needs the network
([the list](SECURITY.md#what-leaves-the-machine)). Two features help when that
is not enough, alone or together:

- **masking**: a model receives personal data and secrets as placeholders,
  and its answer comes back with the real values;
- **temporary chat**: a chat that leaves nothing behind when it ends.

## Masking personal data for a model

Before a call leaves for a model that masks, personal data and secrets in it
are replaced by placeholders such as `[NAME_1]` or `[EMAIL_2]`; the answer
streams back with the real values put in again. Only the call changes: the chat,
its history, the memory and the tools keep the real values. The model gets one
extra line at the end of its system prompt: `Text like [NAME_1] stands for
private data. Copy it unchanged.`

### Turning it on

**On the model.** *Models → (a model) → Privacy masking*:

| Choice | Meaning |
|---|---|
| Off | the default, also for models saved before the setting existed. A chat can turn it on |
| On | a chat can turn it off |
| Always on | no chat can turn it off: the server ignores the chat's choice |

It applies to every call to that model: chats, messaging channels, scheduled
tasks, autonomous agents, background jobs, the classifier that picks the agent
in Auto mode, memory compaction. The local/cloud badge beside the setting is
only information.

**In the chat.** The shield in the box where you write switches masking for
that chat, and the chat remembers it. Green means masked, a lock means the
model always masks. On Auto, with no model picked, the model is known only
after your message is routed, so an untouched shield says *follows the model*.
The choice reaches the agents the turn delegates to and the background jobs it
starts.

### What is masked

Four sources, in this order of precedence. When two of them claim the same
text the first wins, and between equals the longer match: an address like
`mario.rossi@example.com` is one `EMAIL`, even with `Rossi` in the dictionary.
The first three are the box *Rules and dictionary* in *Privacy*, ticked by
default; unticked, only what a detector finds is masked.

1. **Secrets the server holds**, matched exactly (8 characters or more): this
   server's API key, the models' API keys, MCP tokens and the MCP environment
   variables and headers whose name says they hold a credential (`key`,
   `token`, `secret`, `pass`, `auth`, `credential`, `cookie`, `bearer`), tool
   settings marked secret, the messaging channels' tokens and passwords. Also:
   - `user:password` inside a URL;
   - a password after its label, in English, Italian, French, German or Spanish:
     `password: …`, `DB_PASSWORD=…`, `"password": "…"`, *la password del wifi
     è …*, `--password …`, `sshpass -p …`, `mysql -p…`. Only the value is
     masked. Quoted right after the label, it is a password unless it is a
     stand-in (`********`, `$DB_PASS`, `{{ var }}`, `your_password`); otherwise
     it needs a digit or a symbol, so *la password è scaduta* stays. Found this
     way, one of 8 characters or more is masked everywhere in the request.
2. **Formats** with a check digit or a strict shape:

   | Format | What is recognized |
   |---|---|
   | mail address | |
   | phone number | international, Italian mobile, landline with a separator after the area code |
   | IBAN, Italian tax code | |
   | Italian VAT number | with the `IT` prefix or a VAT word just before it |
   | payment card | a number of a real card network, in one run or grouped as on a card, not inside a URL |
   | GPS coordinates | a pair with at least five decimals, or four with a sign just before (a bracket, `@` or `=` in a map link, a word such as `GPS`, `lat`, `coordinate`); in degrees, minutes and seconds (`44°24'27"N`), within range; without the seconds only with a compass letter (`44°24'N`), because `45° 30'` is also an angle |
   | Italian plate | `AB123CD` or `AB 123 CD`, in capitals |
   | passport's machine-readable zone | its two lines of 44 characters, whole; check digits are not verified, or one character misread by an OCR would leave the name in clear |
   | document number after its label | *patente …*, *numero documento: …*, *carta d'identità n. …*, *tessera sanitaria …*, passport, licence, in Italian and English, spaces and punctuation in between included (*"CARTA D'IDENTITÀ", N° AT 2479028*). It must carry a digit, so *il documento allegato* stays |
   | number under a card's field | *Numero CA12345AB*, when the card's name is in the heading just above and the value has seven characters or more, a digit, and either two letters or digits alone |
   | long identifier | twelve characters or more, capitals, at least three letters and three digits (`PRATICA-2026-001234`, `AB12CD34EF56`), an IBAN broken by a misreading included. Lower case stays: too often a model's name (`qwen3.5-4b`) or a path |

   Dates, versions, order numbers and rows of decimal numbers are left alone.
3. **Your dictionary**, in *Privacy*: names, addresses, organizations, places,
   identifiers, phone numbers, each with its kind.
   - Matched as whole words, ignoring case and accents. `-` and `_` count as
     part of a word: `assistente-alessandro` stays as it is.
   - Each word of three letters or more of a longer name is also masked alone
     when written with a capital, so the surname alone is covered.
   - A phone number is found by its digits, whatever the separators and with or
     without `+39` or `0039`.
   - *Also mask the names in the channels' address book* (on by default) adds
     the contacts known to the messaging channels: names, phone-number handles,
     numeric handles such as a Telegram id, and addresses as they appear inside
     a conversation's id (`bot_mario.rossi_example.com`).
4. **What a detector found**, when one is ticked (below): matched over the
   whole conversation, earlier messages included. Several words are matched like
   the dictionary; a single word only as it was found, capitals included
   (`Stella` found does not take every `stella`). When a finding holds a
   dictionary entry (`Mario Rossi` found, `Rossi` in the dictionary) the finding
   wins, or `Mario` would go out in clear.

### What to recognize

*Privacy → What to recognize* is a list of boxes. The findings of all the ticked
ones are joined, because they miss different things.

| Box | What it finds | What it costs |
|---|---|---|
| Rules and dictionary | the secrets, formats, the dictionary above and the rules of your own (ticked by default) | nothing |
| rizzo-pii-0.3B-secret | names, addresses, places, organizations, document numbers in Italian text, and passwords, PINs, keys and tokens: [rizzo-pii-0.3B](https://huggingface.co/rizzoaiacademy/rizzo-pii-0.3B) with a tag for secrets added by us, until the official model has one ([recipe and measures](https://huggingface.co/speleoalex/rizzo-pii-0.3B-secret)); runs inside MyAgent on the CPU | About 400 MB downloaded once, about 0.8 GB of memory while loaded; on a laptop CPU 25-40 ms per sentence and about 0.6 s for a piece of 2,000 characters |
| rizzo-pii-0.3B | the same without secrets: the [original model](https://huggingface.co/rizzoaiacademy/rizzo-pii-0.3B) | About 340 MB, 62 MB smaller, about 1.5 times faster on long pieces |
| pii-secrets-guard-small | names, addresses, places, organizations, document numbers, passwords, keys, tokens and database URIs in English, German, French, Spanish, Italian, Dutch, Portuguese, Japanese and Turkish ([model card](https://huggingface.co/Tamarillo/pii-secrets-guard-small)) | About 300 MB downloaded once, about 0.8 GB of memory while loaded |
| pii-secrets-guard-base | the same labels of the -small one, from the larger model ([model card](https://huggingface.co/Tamarillo/pii-secrets-guard-base)) | About 680 MB, and well over 1 GB of memory while loaded: for a machine that has it |
| eu-pii-anonimization-v3 | the same findings in 24 EU languages ([model card](https://huggingface.co/bardsai/eu-pii-anonimization-multilang-v3)) | About 340 MB, about 0.8 GB of memory while loaded |
| Local model | one of your local chat models reads each new text and lists the names, addresses, places, organizations and document numbers in it | with a 4B model about 3 seconds per sentence, on a laptop GPU and on a Jetson Orin Nano alike |

- Two NER models ticked together each hold their memory and read every new
  text. The fine-tune and the original together add little.
- Only a **local** model can be chosen: a cloud model would receive exactly
  the data it is asked to hide. A model whose address changes to a cloud
  one stops being used.
- Each piece of text is read **once**: the conversation's history costs
  nothing on the next calls. The local model reads at most about 12,000
  characters of new text per call; the rest waits for the next call.
- If the local model is the same one that answers, it uses its only slot and
  the answer starts its prefill again from scratch.
- Dates, times, ages, amounts and gender are never masked. Towns and provinces
  alone are masked only with *Also towns and provinces* on; inside an address
  they always are.
- A finding needs the least shape of its kind: three letters for a name, place,
  organization or address, a digit and five characters for a document number,
  six digits for a phone number, eight characters for a secret. A single word is
  a name only with a capital initial. An answer that copies the text instead of
  listing what is in it is dropped whole.
- **When a detector fails** (model not downloaded yet, local server down,
  timeout) the call goes out with what the others found, the answer says *the
  name detector did not read it all*, and *Settings → Diagnostics* shows the
  reason until it works again.

A NER model downloads when you tick it and save, when you press *Download*, or
from `install.sh`: configuration, tokenizer and int8 model, from a pinned
revision, each checked by sha256. *Free memory* drops a loaded model and keeps
its files; the next call loads it again in a few seconds. The switch *Free a
model's memory 10 minutes after its last use*, off by default, does that by
itself. *Delete* gives the disk back, and is refused while the model is ticked or
downloading.

**Rules of your own.** *Privacy → Your rules* is for what no format and no
model names: a case code, an internal host name, a client's identifier. A rule
is a regular expression, the kind of placeholder it earns and, if you want one,
a check the server already has: a digit in it, Luhn, mod 97, a tax code, a VAT
number. `pratica-\d{6}` masks `pratica-123456` as `[ID_1]`.

- It is refused when saved if it does not compile or matches the empty string.
- One rule stops at 200 matches in a text.
- The edges are the pattern's own: `pratica-\d{6}` takes six digits out of seven
  as well, so write `(?!\d)` when you mean a whole one.
- Rules reach the pictures too, one line of the OCR at a time, with no tolerance
  for misread characters.
- *Try* shows what a rule does once saved.

**Proposals.** What a detector finds and the dictionary does not hold is listed
under *Proposals*, with how many times it was seen. *Add* puts it in the
dictionary, where it is masked even with no detector; *Ignore* drops it for
good. Nothing is added by itself, and a temporary chat proposes nothing.

### Placeholders

Each form as written gets its own placeholder (`Nicolò` and `nicolo` are two),
so every value comes back exactly as it was written. Placeholder numbers that
already appear in the conversation are never handed out again.

Of the tool schemas only the lists of allowed values are masked: that is
where the address book reaches the model, in the recipients of `notify_user`.
Tool names and descriptions are your configuration and stay as they are.

### Checking it

- *Privacy → Try*: paste a text and see it as a masked model would receive it,
  where each placeholder comes from (secret, format, dictionary, detector) and
  how long the detector took. *Try a file* does the same with any file: a
  picture comes back with its boxes painted, any other file as the text its
  reader takes out of it, the first 20,000 characters. Nothing of the file is
  kept.
- **A picture sent in a masked turn** has a button in its corner that opens the
  masked copy.
- In the chat, the values the model did not see are greyed out, and the answer
  says how many: *N private values masked for the model*, those read in a
  picture included. A picture that could not be covered is named under the
  answer: *N pictures not sent*.
- With the [debug trace](CONFIGURATION.md#debug-trace) on, `api.log.md`
  records each call as it left and the reply as it arrived, placeholders
  included.

### Pictures

A picture going to a model that masks is covered too, screenshots taken by a
tool included. Tesseract reads its text on the server, the same sources and
detectors look for values in it, and a box with the placeholder is painted over
each one:

- the model can answer *the message from [NAME_1]*, and the answer, the chat and
  a tool call get the real value back;
- the same value in the text and on the screen gets one placeholder;
- a name the OCR read a little differently (`Mato Ross` for `Mario Rossi`) is
  still found, and comes back with the dictionary's spelling;
- a token shaped like an identifier (12 characters with letters and digits, or
  16 digits) is covered whole: one misread character makes a real IBAN fail its
  check digit.

**A picture whose text nobody can read is not sent.** No tesseract, no Pillow,
a HEIC photo without the `pillow-heif` plugin `install.sh` adds, a link instead
of the bytes, a reading that timed out: the model reads `Image NOT shown: it
could not be masked.` and the chat says how many pictures were not sent.

*Privacy → Cover pictures* switches this off on its own: a masked call then sends
its pictures as they are, the text still masked. With masking itself off nothing
is read, and the chat says so while the picture is attached.

**Faces** are covered with *Privacy → Cover pictures → Cover faces*, off by
default: a grey box with `[PERSON]`, a little larger than the face, with nothing
to put back in the answer. The detector is YuNet through OpenCV, with the model
shipped with the app (`server/models/yunet.onnx`, 230 KB, MIT). OpenCV (about
50 MB) is installed best-effort by `install.sh`, or from *Settings → Diagnostics
→ Libraries*; with the switch on and no OpenCV, the picture is **not sent**. A
profile in shadow, or a face too small or turned away, can be missed: look at
the result in the Try box first.

**What it costs.** The first time, a picture is read in several ways at once (as
it is, larger, blackened at two thresholds, smoothed) and the readings are
joined; an uncertain one is tried again turned by a quarter. That takes about 2
seconds for a screen on a laptop, 5 for a photograph of a document, two to three
times that on a Jetson Orin. The words read are kept for 7 days in
`~/myagent/cache/pictures` (mode 0600), so later calls redraw the boxes in a few
hundredths of a second. Pictures of the Try box and of a
[temporary chat](#temporary-chat) are never cached.

On three browser screenshots, of 31 values the OCR could read before masking
none was readable after. The limit is what tesseract cannot read: a name inside
a long sentence, small text in a dense panel, a photograph whose text sits on a
pattern.

### What the pictures do not cover

- handwriting, a logo, a QR code or a barcode;
- a face, unless *Cover faces* is on and OpenCV is installed, and even then one
  the detector misses;
- text too small, too stylised, rotated or curved, or in a language whose
  tesseract pack is not installed (`install.sh` says which are);
- a phone number written with a wrong digit: the formats need their shape, and
  a phone number is too short to be caught as an identifier;
- a name that is neither in the dictionary nor in the address book, when no
  detector is ticked or none recognizes it.

### What masking does not protect

- **Audio** cannot be masked: a recording reaches the model as it is, and the
  chat warns you when you attach one.
- **What tools do.** A tool receives the real values: a web search, an HTTP
  request, a cloud MCP server all see them. Masking protects what the *model*
  reads.
- **The context.** Job, town, habits and writing style can identify a person
  without a name. Without a detector, names that are neither in the
  dictionary nor in the address book pass as they are; with one, a name it
  misses still passes.
- **A password without its label.** With the rules alone, a password written
  alone (*wifi casa: Gatto77*), or unquoted and made of letters only (*la
  password è gatto*), passes. rizzo-pii-0.3B-secret finds most of them, but not
  one shorter than eight characters, nor always one made of ordinary words.
  Write it in quotes, or add it to the dictionary.
- **Quality.** A model cannot reason about a value it does not see: sorting
  contacts by surname, the domain of a mail, the distance between two
  addresses.
- **Remote image generation** receives its prompt with the real values: a
  masked prompt would draw the wrong picture.

## Temporary chat

*Chat → the arrow beside New chat → New temporary chat* opens an empty chat
with a band above the conversation: *Temporary chat: it is not saved and does
not go into memory*.

While it is open:

- it is not in the history;
- the agent reads its memory but writes nothing into it: `memory_note`
  answers that nothing is saved, and memory compaction leaves the chat alone;
- the debug trace writes one line, `temporary chat: not traced`, instead of
  the turn;
- `recall_conversation` from another chat does not find it;
- the files you attach and the files shown in it go into their own folders,
  `workspace/_attachments/tmp-<id>/` and `workspace/_resources/tmp-<id>/`,
  and the browser is told not to cache them;
- the text the OCR reads in its [pictures](#pictures) is never written;
- background jobs started from it belong to it.

It ends with *New chat*, *Close and delete*, or by opening another chat from
the history. Its answer and jobs are stopped, and the chat and its folders are
deleted; if something is still running, the page asks first. A folder left
behind by a server that stopped in between is removed at the next start.

*Keep this chat* turns it into an ordinary chat, files included, once no answer
is being written.

### What a temporary chat does not cover

- **What the agent was asked to produce**: files written into the workspace
  (an image generated and shown in the chat too), mails and notifications
  sent, tasks created, pages published. They stay: deleting them would undo
  the work.
- **Files a tool writes to show them.** `web_screenshot`, `browser`,
  `make_chart`, `show_file` and `local_read` (the pictures of a library article)
  write into `workspace/_resources/` by themselves; those files stay, and do not
  expire.
- **A temporary chat left open** stays on disk until another chat replaces
  it. There is no expiry.
- **Messaging channels**: only the web chat can be temporary.
- **The model's provider**: a cloud model still receives the conversation;
  combine it with masking.
- **Secure erasure**: files are deleted, not overwritten.
- **Programs that are not MyAgent**: the logs of a local model server
  (llama.cpp, Ollama) and the system journal. MyAgent's own service log does
  not carry the text of the chat.

## For developers

| What | Where |
|---|---|
| The model's setting | `ModelConfig.masking`: `off`, `on`, `always` |
| The chat's shield | `mask: true \| false \| null` in `POST /api/chat` and `POST /api/chat/stream`, kept with the chat |
| Covering the pictures, on or off | `pictures: true \| false` in the same `GET` / `PUT /api/system/privacy` body (in `privacy.json`), on by default |
| Dictionary, address-book switch, detectors | `GET` / `PUT /api/system/privacy` (`{dictionary: [{text, kind}], contacts, detectors: ["rules", <NER model id>..., "llm"], detector_model, places}`; `GET` also lists `ner_models` with their downloads), stored in `~/myagent/config/privacy.json` (0600). A field the body does not name keeps what is stored, so a PUT that changes one switch cannot empty the dictionary. An entry with quotes or a backslash is refused: a value is put back inside JSON. A `detector_model` that is not local is refused. A file with the older `detector: rules\|ner\|llm\|both` is read as the matching boxes |
| Proposals | listed in `suggested` by `GET`; `POST /api/system/privacy/suggestions` `{text, action: add\|ignore}` |
| Rules of your own | `rules: [{pattern, kind, check, ignore_case}]` in the same `GET` / `PUT` body, stored in `privacy.json`; `GET` also lists `checks`, the names a rule may use (`pii_formats.CHECKS`). The settings carry data, never code: `pii_formats.user_rule` compiles the pattern when it is saved and refuses one longer than 500 characters; a rule that stops compiling is dropped at load |
| The Try box | `POST /api/system/privacy/preview` `{text}` → `{text, count, sources, ms, degraded}`; `POST /api/system/privacy/file` `{data, name}` (a `data:` URI) → `{kind: "picture", image, count, degraded, covered}` for a picture (`covered: false`, with the picture as it is, when *Cover pictures* is off), read once and not cached, or `{kind: "text", text, count, sources, ms, degraded, cut, chars}` for any other file, read by its reader (`readerkit.py --text`, a process of its own) |
| NER models | catalog `MODELS` in `server/app/engine/pii_ner.py`, one folder each in `~/myagent/cache/models/pii/`; `POST /api/system/privacy/models/{id}/download` fetches one, `POST …/{id}/unload` frees its memory, `DELETE …/{id}` removes it (409 while ticked or downloading); from `server/`, `python -m app.engine.pii_ner --refresh` fetches the ticked ones whose pin changed, `--download` the default too when none is ticked |
| New temporary chat | `POST /api/sessions/new` `{agent_id, temporary: true}` |
| Keep this chat | `POST /api/sessions/current/keep` (409 while an answer is being written) |

How it works inside: [ARCHITECTURE.md](ARCHITECTURE.md#privacy-masking-and-temporary-chats).
