# Privacy

MyAgent keeps conversations, documents and settings on your machine, and
nothing leaves it unless a feature needs the network
([the list](SECURITY.md#what-leaves-the-machine)). Two features help when that
is not enough:

- **masking**: a model receives personal data and secrets as placeholders,
  and its answer comes back with the real values;
- **temporary chat**: a chat that leaves nothing behind when it ends.

They are independent, and they combine: a temporary chat with a cloud model
that masks.

## Masking personal data for a model

Before a call leaves for a model that masks, personal data and secrets in it
are replaced by placeholders such as `[NAME_1]` or `[EMAIL_2]`. The answer is
streamed back with the real values put in again, so in the chat nothing looks
different. Only the call changes: the chat, its history, the memory and the
tools keep the real values. The model gets one extra line at the end of its
system prompt: `Text like [NAME_1] stands for private data. Copy it unchanged.`

### Turning it on

**On the model.** *Models → (a model) → Privacy masking*:

| Choice | Meaning |
|---|---|
| Off | the default, also for models saved before the setting existed. A chat can turn it on |
| On | a chat can turn it off |
| Always on | no chat can turn it off: the server ignores the chat's choice |

It applies to every call to that model, with or without someone in front of
it: chats, messaging channels, scheduled tasks, autonomous agents, background
jobs, the classifier that picks the agent in Auto mode, memory compaction. The
local/cloud badge beside the setting is only information: a server of your own
reached by a public name is masked like any other model if you set it so.

**In the chat.** The shield in the box where you write switches masking for
that chat, and the chat remembers it. Green means masked, a lock means the
model always masks. On Auto, with no model picked, the model is known only
after your message is routed, so an untouched shield says *follows the model*.
The choice also reaches the agents the turn delegates to and the background
jobs it starts.

### What is masked

Four sources, in this order of precedence. When two of them claim the same
text the first one wins, and between equals the longer match: an address like
`mario.rossi@example.com` is one `EMAIL`, even with `Rossi` in the dictionary.
The first three are the box *Rules and dictionary* in *Privacy* (the menu entry),
ticked by default; unticked, only what a detector finds is masked.

1. **Secrets the server holds**, matched exactly (8 characters or more): this
   server's API key, the models' API keys, MCP tokens and the MCP environment
   variables and headers whose name says they hold a credential (`key`,
   `token`, `secret`, `pass`, `auth`, `credential`, `cookie`, `bearer`), tool
   settings marked secret, the messaging channels' tokens and passwords. Also
   `user:password` inside a URL, and a password written after its label:
   `password: …`, `DB_PASSWORD=…`, `"password": "…"`, *la password del wifi
   è …*, `--password …`, `sshpass -p …`, `mysql -p…` (the label in English,
   Italian, French, German or Spanish). Only the value is masked. Quoted
   right after the label, it is a password unless it is a stand-in
   (`********`, `$DB_PASS`, `{{ var }}`, `your_password`); otherwise it needs
   a digit or a symbol, so *la password è scaduta* stays as it is. A password
   of 8 characters or more found this way is then masked everywhere in the
   request, like a stored secret, also where it has no label.
2. **Formats** with a check digit or a strict shape: mail address, phone
   number (international, Italian mobile, landline with a separator after the
   area code), IBAN, Italian tax code, Italian VAT number (with the `IT`
   prefix or a VAT word just before it), payment card (a number of a real
   card network, in one run or grouped as on a card, not inside a URL), a pair
   of GPS coordinates with at least five decimals, or four with a sign just
   before (a bracket, `@` or `=` in a map link, a word such as `GPS`, `lat`,
   `coordinate`). A coordinate in degrees, minutes and seconds needs no word
   before it: `44°24'27"N` carries its own sign in the marks, and without the
   seconds it needs a compass letter (`44°24'N`), because `45° 30'` is also an
   angle. The degrees, minutes and seconds have to be in range. An Italian
   plate is two letters, three digits and two letters, `AB123CD` or
   `AB 123 CD`, written in capitals: the same shape in lower case is a code,
   not a plate. A passport's machine-readable zone is its two lines of 44
   characters, masked whole, and their check digits are not verified: one
   character misread by an OCR would leave the name in clear. So is a long
   identifier no other rule reaches: twelve characters or more, capitals, at
   least three letters and three digits (`PRATICA-2026-001234`, `AB12CD34EF56`);
   a token in lower case stays, because it is too often a model's name
   (`qwen3.5-4b`) or a path, and a run of digits alone stays a card's number or
   a timestamp. An IBAN whose check digit a misreading broke is covered as one
   of these, not left out. A document number written under its label — *patente …*,
   *numero documento: …*, *documento n. …*, *carta d'identità n. …*, *tessera
   sanitaria …*, passport, licence, in Italian and English — is masked too: the
   numbers on a card are nine or ten characters, and the identifier rule
   (twelve, in a picture) does not reach them. The card that is printed on
   paper carries a space in its number — *N° AT 2479028* — and a line read off
   one (an OCR line, a form) puts quotes and punctuation between the card's
   name and its field: *"CARTA D'IDENTITÀ", N° AT 2479028* is one value,
   space included. So is the number under the card's own field, *Numero
   CA12345AB*, when the card's name (*carta
   d'identità*, *patente*, *passport*, …) is in the heading just above it and
   the value looks like one: seven characters or more, a digit, and either two
   letters or digits alone. The value has to carry a digit, so *il documento
   allegato* stays as it is, and *Numero ordine 1234567* is an order number and
   not a document. Dates, versions, order numbers and rows of decimal
   numbers are left alone.
3. **Your dictionary**, in *Privacy* (the menu entry): names, addresses,
   organizations, places, identifiers, phone numbers, each with its kind.
   Matched as whole words, ignoring case and accents. A name of several words
   also masks each of its words of three letters or more when written with a
   capital, so the surname alone is masked too. A phone number is found by its
   digits, whatever the separators and with or without `+39` or `0039`
   (`345 67 89 012` and `+39 345.678.9012` are the same number). `-` and `_`
   count as part of a word: an identifier like `assistente-alessandro` stays
   as it is. The switch *Also mask the names in the channels' address book*
   adds the contacts known to the messaging channels (on by default): their
   names, the handles that are phone numbers, numeric handles such as a
   Telegram id, and their addresses as they appear inside the id of a
   channel's conversation (`bot_mario.rossi_example.com`, where the `@` is
   gone).
4. **What a detector found**, when one is ticked (below): matched over the
   whole conversation, so a name found in your last message is masked in the
   earlier ones too. Several words are matched like the dictionary; a single
   word only as it was found, capital letters included (`Stella` found does
   not take every `stella`). What you add to the dictionary is matched
   however it is written. When a finding holds a dictionary entry
   (`Mario Rossi` found, `Rossi` in the dictionary) the finding wins, or
   `Mario` would go out in clear.

### What to recognize

*Privacy → What to recognize* is a list of boxes. Each one ticked
adds what it finds, and the findings of all of them are joined: they miss
different things.

| Box | What it finds | What it costs |
|---|---|---|
| Rules and dictionary | the secrets, formats, the dictionary above and the rules of your own (ticked by default) | nothing |
| rizzo-pii-0.3B-secret | names, addresses, places, organizations, document numbers in Italian text, and passwords, keys and tokens: [rizzo-pii-0.3B](https://huggingface.co/rizzoaiacademy/rizzo-pii-0.3B) with a tag for secrets added by us ([model card](https://huggingface.co/speleoalex/rizzo-pii-0.3B-secret)), run inside MyAgent on the CPU | About 400 MB downloaded once, about 0.8 GB of memory while loaded, given back 10 minutes after its last use when the Settings switch asks for it; on a laptop CPU 25-40 ms per sentence and about 0.6 s for a piece of 2,000 characters, read once |
| rizzo-pii-0.3B | the same without secrets: the [original model](https://huggingface.co/rizzoaiacademy/rizzo-pii-0.3B) | About 340 MB, 58 MB less memory, about 1.2 times faster on long pieces |
| pii-secrets-guard-small | names, addresses, places, organizations, document numbers, passwords, keys, tokens and database URIs in English, German, French, Spanish, Italian, Dutch, Portuguese, Japanese and Turkish ([model card](https://huggingface.co/Tamarillo/pii-secrets-guard-small)) | About 270 MB downloaded once, about 0.8 GB of memory while loaded |
| pii-secrets-guard-base | the same labels of the -small one, from the larger model ([model card](https://huggingface.co/Tamarillo/pii-secrets-guard-base)) | About 640 MB, and well over 1 GB of memory while loaded: for a machine that has it |
| eu-pii-anonimization-v3 | the same findings in 24 EU languages ([model card](https://huggingface.co/bardsai/eu-pii-anonimization-multilang-v3)) | About 310 MB, about 0.8 GB of memory while loaded |
| Local model | one of your local chat models reads each new text and lists the names, addresses, places, organizations and document numbers in it | with a 4B model about 3 seconds per sentence, on a laptop GPU and on a Jetson Orin Nano alike |

- Two NER models ticked together each hold their memory and read every new
  text. The fine-tune gives on everything but secrets what the original
  gives, so together they add little.
- Only a **local** model can be chosen: a cloud model would receive exactly
  the data it is asked to hide. A model whose address changes to a cloud
  one stops being used.
- Each piece of text is read **once**: the conversation's history costs
  nothing on the next calls. The local model reads at most about 12,000
  characters of new text per call; the rest waits for the next call.
- If the local model is the same one that answers, it uses its only slot and
  the answer starts its prefill again from scratch.
- Dates, times, ages, amounts and gender are never masked: they are what most
  tasks are about. Towns and provinces alone are masked only with *Also
  towns and provinces* on; inside an address they always are.
- A finding needs the least shape of its kind, or it is a fragment that
  would be found again in common words and numbers: a name, place,
  organization or address has at least three letters, a document number a
  digit and five characters, a phone number six digits, a secret eight
  characters. A single word is
  taken as a name only with a capital initial. An answer that copies the
  text word by word, instead of listing what is in it, is dropped whole.
- **When a detector fails** (model not downloaded yet, local server down,
  timeout) the call goes out with what the others found, the answer
  in the chat says *the name detector did not read it all*, and *Settings →
  Diagnostics* shows the reason until it works again.

A NER model downloads when you tick it and save, when you press its
*Download* button (to have a big one ready before choosing it), or from
`install.sh`: its configuration, tokenizer and int8 model, from a pinned
revision, each checked by sha256. While a model is in memory the page says so,
with *Free memory*: its instance is dropped, the files kept, and the next call
that needs it loads it again in a few seconds. Off by default, the switch *Free
a model's memory 10 minutes after its last use* does that by itself, so a
machine whose chat model needs the memory gives it back. *Delete* gives its
disk back; it is refused while the model
is ticked or downloading, so untick it first. rizzo-pii-0.3B-secret is
[rizzo-pii-0.3B](https://huggingface.co/rizzoaiacademy/rizzo-pii-0.3B)
trained by us to find secrets as well (`SECRET`: passwords, PINs, API keys,
tokens) and to give on everything else what the original gives; the model
card has the recipe and the measures. When the official model has an
equivalent tag, the fine-tune is no longer needed.

**Rules of your own.** *Privacy → Your rules* is for what no format and no
model names: the code of a practice, an internal host name, a client's
identifier. A rule is a regular expression, the kind of placeholder it earns
and, if you want one, a check that tells a value from a look-alike: a digit in
it, Luhn, mod 97, a tax code, a VAT number. `pratica-\d{6}` masks
`pratica-123456` as `[ID_1]`, and the answer comes back with the real value. A
rule carries no code: the check it names is one the server already has.

It is compiled when you save, and refused then if it does not compile or
matches the empty string, which would cover every character of the payload. A
text yields at most 200 matches of one rule; past that the rule stops, because
what it would cover is a wall of placeholders no model can read. The edges are
the pattern's own: `pratica-\d{6}` takes six digits out of seven as well, so
write `(?!\d)` when you mean a whole one. The rules reach the pictures too, one
line of the OCR at a time, and there they are exact: the errors of a reading are
what the dictionary's tolerant match forgives, and a pattern forgives none.
*Try* shows what a rule does once saved.

**Proposals.** What a detector finds and the dictionary does not hold yet is
listed under *Proposals*, with how many times it was seen. *Add* puts it in
the dictionary, where it is masked always while *Rules and dictionary* is
ticked, also with no detector; *Ignore* drops it for good. Nothing is added by itself, and nothing is
proposed from a temporary chat.

### Placeholders

Each form as written gets its own placeholder (`Nicolò` and `nicolo` are two),
so every value comes back exactly as it was written. Placeholder numbers that
already appear in the conversation are never handed out again.

Of the tool schemas only the lists of allowed values are masked: that is
where the address book reaches the model, in the recipients of `notify_user`.
Tool names and descriptions are your configuration and stay as they are.

### Checking it

- *Privacy → Try*: paste a text and see it as a model that masks
  would receive it. It uses the saved dictionary and boxes, says where each
  placeholder comes from (secret, format, dictionary, detector) and how long
  the detector took. *Try a file* in the same box takes any file and does with
  it what a chat does: a picture comes back with its boxes painted (downscaled
  in your browser like one attached to a chat, read once on the server, and
  nothing of it kept: not the picture, not the words read in it); a PDF, a Word
  file, a sheet or a text file comes back as the text its reader takes out of
  it, masked with the same placeholders — the first 20,000 characters, with a
  line saying so when there are more. Nothing is uploaded anywhere: the file is
  looked at once, and the window lives in your browser.
- **A picture sent in a masked turn carries the same button**, in its corner:
  it opens that copy for the picture as it was sent, so what the model received
  is one click away instead of a promise. With the shield off there is nothing
  masked to show, so the button is not there — and the line under the box says
  the picture goes to the model as it is, names and numbers included.
- In the chat, the values the model did not see are greyed out, in your
  message and in the answer, and the answer says how many: *N private values
  masked for the model*. They are the values of that turn: masked in what
  was sent, or put back into the answer. A name that is only in the
  address book, and not in the conversation, is not counted. A value read in
  a picture is one of them too, and a picture that could not be covered is
  named under the answer: *N pictures not sent*.
- With the [debug trace](CONFIGURATION.md#debug-trace) on, `api.log.md`
  records each call as it left and the reply as it arrived, placeholders
  included.

### Pictures

A picture is covered too, when it goes to a model that masks. Its text is read
on the server with tesseract (the OCR that reads a picture as a file, and the
one the [Desktop channel](TOOLS.md) clicks with), the same sources look for
their values in what it read, and a box is painted over each one with the
placeholder it earned. A HEIC photo from an iPhone is read too: Pillow alone
does not open that container, so `install.sh` puts the `pillow-heif` plugin
next to it; without the plugin the picture is refused like any one this server
cannot read.

- the picture leaves with a box saying `[NAME_1]` in place of the pixels, so a
  model can answer *the message from [NAME_1]*, and the answer, the chat and a
  tool call get the real value back;
- the same value written in the text and on the screen gets one placeholder,
  not two;
- a name the OCR read a little differently (`Mato Ross` for `Mario Rossi`) is
  still found, and comes back with the dictionary's spelling;
- a token shaped like an identifier (12 characters with letters and digits, or
  16 digits) is covered whole. A misread character makes a real IBAN fail its
  check digit, and that is no reason to let it out.

It is the same decision as the text: the model's *Privacy masking*, or the
chat's shield. It reaches every picture of the payload, the screenshots a tool
takes included, and it can be switched off on its own: *Privacy →
Cover pictures*. Off, a masked call sends its pictures as they are — the text
is still masked — and the Try box says so instead of painting boxes the call
would not paint. It is the one switch that lets a picture out uncovered, so the
hint under it says it in as many words.

With masking itself off — the model's *Privacy masking*, or the chat's shield —
nothing is read and nothing is painted: the picture goes as it is, and the chat
says so under the box while the picture is attached, before it is sent.

**Faces can be covered too**, and are off by default: *Privacy →
Cover pictures → Cover faces*. On, every face the detector finds is a grey box
with `[PERSON]` on it (no placeholder: there is nothing to put back in the
answer), drawn a little larger than the face, because hair, ears and the jaw
line identify as much as the face itself. It reaches the screenshots a tool
takes as well, so a video call left open on the desktop an agent controls is a
row of grey boxes.

The detector is YuNet through OpenCV, with the model shipped with the app
(`server/models/yunet.onnx`, 230 KB, MIT): nothing is downloaded while it runs,
so a face is covered with no network at all. OpenCV is the optional piece:
`install.sh` installs it best-effort (about 50 MB, and the switch is off by
default), and `Settings → Diagnostics → Libraries` installs it afterwards for
an install made another way. This is the one promise the server keeps only
with it in place: with the switch on and no OpenCV, a picture is **not sent**,
exactly like one whose text cannot be read, and the Try box says so before you
send anything.

A face is found by a detector, not read: a profile in shadow, a face too small
in a group photo or turned away can be missed, and what the detector misses is
not covered. The Try box is where to look at the result before sending.

The text read in a picture goes through the detectors too — the ticked NER
models and the local model, exactly as a paragraph of the conversation does
(`privacy._detect` receives it along with the payload). So a name that is on
the card and in nobody's dictionary is still found, provided the model
recognizes it in what the OCR wrote; a tax code or a document number is the
*rules*' business, which is why they are covered even with every detector
unticked. What no model and no rule can do is read a value the OCR did not
read at all.

What it costs: the first time a picture is sent it is read several ways at
once — as it is, larger, blackened at two thresholds, and smoothed for the
pages whose text sits on a pattern — and the readings are joined, because one
way finds what another loses. They run together, so it is one wait: about 2
seconds for a screen on this laptop and 5 for a photograph of a document (two
to three times that on a Jetson Orin), and a reading nobody is sure of is tried
again turned by a quarter, because a page scanned sideways reads as noise. The words read are kept for 7 days in
`~/myagent/cache/pictures`, one file per picture, mode 0600, holding the text
of the picture as the OCR read it; with them the boxes are redrawn in a few
hundredths of a second a call. A picture looked at in the Try box is not
cached: it is read once and nothing of it is written. Neither is one sent in a
[temporary chat](#temporary-chat), which leaves nothing on disk: its
pictures are read at every call, and the text read in them is never written.
Placeholder numbers are not cached: they belong to one payload and change with
it.

How much it covers was measured on three browser screenshots: of 31 values the
OCR could read before masking, none is readable after. The gap is in what it
reads, not in what it covers: a name inside a long sentence, a small mail in a
dense panel, and above all a photograph whose text sits on a pattern — a
health card read at the wrong threshold yields a thousand words of guilloche
and none of its fields. Reading the same picture several ways is what closes
most of that gap (a tax code that no threshold read is now found and covered);
what tesseract still cannot read is not covered, and that is the limit to know
about. A value written in a picture that nobody read is also not in the
detectors' hands: the OCR text is what they read.

**A picture whose text nobody can read is not sent.** No tesseract, no Pillow,
a link instead of the bytes, a reading that timed out: the model reads `Image
NOT shown: it could not be masked.` where the picture was, and the chat says
how many pictures were not sent. Sending it uncovered would be the one thing
the setting exists to prevent.

### What the pictures do not cover

- handwriting, a logo, a QR code or a barcode;
- a face, unless *Cover faces* is on (it is off by default) and OpenCV is
  installed — and even then one the detector misses;
- text too small, too stylised, rotated or curved, or in a language whose
  tesseract pack is not installed (`install.sh` says which are);
- a phone number written with a wrong digit: the formats need their shape, and
  a phone number is too short to be caught as an identifier;
- a name that is neither in the dictionary nor in the address book, when no
  detector is ticked.

### What masking does not protect

- **Audio** cannot be masked: a recording reaches the model as it is, and the
  chat warns you when you attach one. A picture is covered as far as the OCR
  reads it, and is not sent at all when it cannot be.
- **What tools do.** A tool receives the real values, because it has to work:
  the query of a web search, an HTTP request, a cloud MCP server all see the
  real data. Masking protects what the *model* reads.
- **The context.** Job, town, habits and writing style can identify a person
  without a name. Without a detector, names that are neither in the
  dictionary nor in the address book pass as they are; with one, a name it
  misses still passes.
- **A password without its label.** With the rules alone, a password written
  alone (*wifi casa: Gatto77*), or unquoted and made of letters only (*la
  password è gatto*), passes as it is. rizzo-pii-0.3B-secret finds most of them, and
  keys and tokens alone on a line, but not all: shorter than eight
  characters it passes anyway, and a password made of ordinary words with
  nothing around it can be missed. Write it in quotes, or add it to the
  dictionary.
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
- the text the OCR reads in its [pictures](#pictures) is not kept in
  `cache/pictures`: they are read at every call, and nothing of the reading is
  written;
- background jobs started from it belong to it.

It ends with *New chat*, *Close and delete*, or by opening another chat from
the history. Then its answer and its jobs are stopped, and the chat and its
folders are deleted. A folder left behind (the server stopped in between) is
removed at the next start.

*Keep this chat* turns it into an ordinary chat, files included. It is not
possible while an answer is being written.

### What a temporary chat does not cover

- **What the agent was asked to produce**: files written into the workspace
  (an image generated and shown in the chat too), mails and notifications
  sent, tasks created, pages published. They stay: deleting them would undo
  the work.
- **Files a tool writes to show them**, even when nobody asked for them. Five
  tools write into `workspace/_resources/` by themselves: `web_screenshot`,
  `browser`, `make_chart`, `show_file` and `local_read` (the pictures of a
  library article). Those files stay, and there they do not expire.
- **A temporary chat left open** stays on disk until another chat replaces
  it. There is no expiry.
- **Messaging channels**: only the web chat can be temporary.
- **The model's provider**: a cloud model still receives the conversation.
  The temporary chat is about what stays on *this* machine; for the rest,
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
| Covering the pictures, on or off | `pictures: true \| false` in the same `GET` / `PUT /api/system/privacy` body (in `privacy.json`), on by default; off, a masked call sends its pictures as they are |
| Dictionary, address-book switch, detectors | `GET` / `PUT /api/system/privacy` (`{dictionary: [{text, kind}], contacts, detectors: ["rules", <NER model id>..., "llm"], detector_model, places}`; `GET` also lists `ner_models` with their downloads), stored in `~/myagent/config/privacy.json` (0600). A field the body does not name keeps what is stored, so a PUT that changes one switch cannot empty the dictionary. An entry with quotes or a backslash is refused: a value is put back inside JSON. A `detector_model` that is not local is refused. A file with the older `detector: rules\|ner\|llm\|both` is read as the matching boxes |
| Proposals | listed in `suggested` by `GET`; `POST /api/system/privacy/suggestions` `{text, action: add\|ignore}` |
| Rules of your own | `rules: [{pattern, kind, check, ignore_case}]` in the same `GET` / `PUT` body, stored in `privacy.json`; `GET` also lists `checks`, the names a rule may use (`pii_formats.CHECKS`). The settings carry data, never code: `pii_formats.user_rule` compiles the pattern when it is saved, and refuses one that does not compile, matches the empty string, or is longer than 500 characters; one text yields at most 200 matches of a rule; a rule that stops compiling is dropped at load |
| The Try box | `POST /api/system/privacy/preview` `{text}` → `{text, count, sources, ms, degraded}`; `POST /api/system/privacy/file` `{data, name}` (a `data:` URI) → `{kind: "picture", image, count, degraded, covered}` for a picture (`covered: false`, with the picture as it is, when *Cover pictures* is off), read once and not cached, or `{kind: "text", text, count, sources, ms, degraded, cut, chars}` for any other file, read by its reader (`readerkit.py --text`, a process of its own) |
| NER models | catalog `MODELS` in `server/app/engine/pii_ner.py`, one folder each in `~/myagent/cache/models/pii/`; `POST` / `DELETE /api/system/privacy/models/{id}/download` fetch or remove one (409 while ticked or downloading); from `server/`, `python -m app.engine.pii_ner --refresh` fetches the ticked ones whose pin changed, `--download` the default too when none is ticked |
| New temporary chat | `POST /api/sessions/new` `{agent_id, temporary: true}` |
| Keep this chat | `POST /api/sessions/current/keep` (409 while an answer is being written) |

How it works inside: [ARCHITECTURE.md](ARCHITECTURE.md#privacy-masking-and-temporary-chats).
