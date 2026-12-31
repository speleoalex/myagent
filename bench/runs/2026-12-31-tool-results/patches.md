# The two changes, as diffs against `db2d668`

The `100` arms also have `--repeat-penalty 1.0`.

## `file_search`

```diff
diff --git a/server/tools/file_management/file_search/run b/server/tools/file_management/file_search/run
index 5131d36..2aeeff6 100755
--- a/server/tools/file_management/file_search/run
+++ b/server/tools/file_management/file_search/run
@@ -39,6 +39,11 @@ BINARY_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".tif",
 
 NAME_ROW = "  (the file name matches)"
 
+# Above the matches, never below: asked to copy a whole file, the 4B wrote the
+# matched line AND the explanation that followed it (bench, find_and_copy,
+# 2026-12-30, 3 turns of 15). What the rows are is in the tool's description.
+PARTIAL = "Only the matching lines, not the whole files: open a file with file_read."
+
 MAX_FILE_BYTES = 2_000_000
 MAX_FILES = 5_000
 MAX_PER_FILE = 5       # a constant, not a knob: one file with 400 matches must
@@ -328,10 +333,9 @@ def main():
     # has to come from the same place the footer's does. Only its LENGTH is
     # reserved up front, using the longest of the two wordings.
     def render_head(n):
-        return (f'OK: {total} match(es) for "{query}" in {where} ({searched})'
-                if n >= total else
-                f'OK: showing {n} of {approx}{total} match(es) for "{query}" '
-                f'in {where} ({searched})')
+        count = (f"{total} match(es)" if n >= total else
+                 f"showing {n} of {approx}{total} match(es)")
+        return f'OK: {count} for "{query}" in {where} ({searched})\n{PARTIAL}'
 
     # Grouped output: the path is printed ONCE per file, as a heading, instead
     # of on every line. Measured over server/app it is 32% of the whole result
@@ -360,9 +364,6 @@ def main():
     if printed < total:
         foot.append(f"{total - printed} more matches not shown — narrow with "
                     f'pattern="*.md" or a longer query, or raise limit (max {MAX_LIMIT}).')
-    foot.append("Each path heads the matches found in that file, newest file first; "
-                "the numbers are its 1-based line numbers (':' matched, '-' context). "
-                "Open one with file_read.")
     print("\n".join(out + foot + notes))
 
 
diff --git a/server/tools/file_management/file_search/tool.json b/server/tools/file_management/file_search/tool.json
index 46f0773..3d4b83e 100644
--- a/server/tools/file_management/file_search/tool.json
+++ b/server/tools/file_management/file_search/tool.json
@@ -28,7 +28,7 @@
       },
       "context": {
         "type": "integer",
-        "description": "Lines around each match, 0-3"
+        "description": "Lines around each match, marked '-', 0-3"
       }
     },
     "required": [
```

## `file_read`

```diff
diff --git a/server/tools/file_management/file_read/file_read.py b/server/tools/file_management/file_read/file_read.py
index 9c2a065..fc087b1 100644
--- a/server/tools/file_management/file_read/file_read.py
+++ b/server/tools/file_management/file_read/file_read.py
@@ -4,7 +4,9 @@
 The readers (server/readers and ~/myagent/readers, see readerkit.py) turn a
 file into numbered blocks grouped in sections; everything the model sees
 around them is written HERE, the same way for every format: the header, the
-cut at a block boundary, the calls that read the rest. A reader therefore
+cut at a block boundary, the calls that read the rest. All of it goes ABOVE
+the file's text, which stands between two tags that name the file: asked for a
+copy, a 4B wrote the header into it (bench, 2026-12-27/29). A reader therefore
 cannot forget paging, which is what happened to a hand-written Excel reader
 that showed 117 rows of 675 and nothing to read the others with.
 
@@ -39,7 +41,7 @@ import readerkit  # noqa: E402
 DEFAULT_BUDGET = 18000
 MIN_BUDGET = 4000
 MAX_BUDGET = 180000
-# Room kept for the header and the closing lines.
+# Room kept for the lines around the file's text.
 FRAME = 1200
 SECTION_WORDS = ("sheet", "page", "slide", "tab", "section", "part", "foglio",
                  "fogli", "pagina", "pagine", "sezione", "p")
@@ -398,23 +400,23 @@ def main() -> None:
     except ValueError as e:
         fail(f"{e}. Valid for {path.name}: {valid_values(doc)}.")
 
-    header = f"{path.name} — {doc.summary}"
+    header = f"OK: {doc.summary}"
     if doc.unit and len(doc.sections) == 1 and doc.sections[0].title:
         section = doc.sections[0]
         header += f" \"{section.title}\"" + (f" ({section.size})" if section.size else "")
     shown = shown_text(doc, part)
-    out = [header + ".", *([shown] if shown else []), *doc.notes, ""]
-    out.append(part.body if part.body.strip() else "(no text)")
-    tail = []
+    if not (shown or doc.views or doc.inside):
+        header += ", whole file"
+    out = [header + ".", *([shown] if shown else []), *doc.notes]
     if part.next_more:
-        tail.append(f"MORE: {call(path_arg, part.next_more)}")
+        out.append(f"MORE: {call(path_arg, part.next_more)}")
     # Named once, by the call that says what the file is; a text file is its
     # own whole text.
     if (shown and not more and doc.kind != "text"
             and not any(section.slow for section in doc.sections)):
         saved = ctx.text_file(path, doc.text)
         if saved:
-            tail.append(f"WHOLE TEXT: {saved} = a file for other tools")
+            out.append(f"WHOLE TEXT: {saved} = a file for other tools")
     span = range(part.first[0], part.last[0] + 1) if part.first else ()
     others = [i for i, s in enumerate(doc.sections)
               if s.title and i not in part.whole and i not in span]
@@ -423,15 +425,15 @@ def main() -> None:
                            (f" ({doc.sections[i].size})" if doc.sections[i].size else "")
                            for i in others[:MAX_LISTED])
         extra = f", and {len(others) - MAX_LISTED} more" if len(others) > MAX_LISTED else ""
-        tail.append(f"OTHER {doc.unit.upper()}S: {listed}{extra}")
+        out.append(f"OTHER {doc.unit.upper()}S: {listed}{extra}")
     for name, view in doc.views.items():
-        tail.append(f"ALSO: {call(path_arg, name)} = {view.description}")
+        out.append(f"ALSO: {call(path_arg, name)} = {view.description}")
     if doc.inside:
         inside = json.dumps(f"{path_arg.rstrip('/')}/{doc.inside}", ensure_ascii=False)
-        tail.append(f"ALSO: file_read(path={inside}) = a file inside, read by its reader; "
+        out.append(f"ALSO: file_read(path={inside}) = a file inside, read by its reader; "
                     "the others the same way")
-    if tail:
-        out += [""] + tail
+    out += ([f"<content {path_arg}>", part.body, f"</content {path_arg}>"]
+            if part.body.strip() else ["(no text)"])
     print("\n".join(out))
 
 
diff --git a/server/tools/file_management/file_read/tool.json b/server/tools/file_management/file_read/tool.json
index 4b1e117..f571591 100644
--- a/server/tools/file_management/file_read/tool.json
+++ b/server/tools/file_management/file_read/tool.json
@@ -1,6 +1,6 @@
 {
   "name": "Read File",
-  "description": "Read any file as text: plain text and code, PDF, Word, Excel and other spreadsheets, presentations, web pages, images (the text in them), audio and video (the speech). The result ends with the calls that read the rest of the file.",
+  "description": "Read any file as text: plain text and code, PDF, Word, Excel and other spreadsheets, presentations, web pages, images (the text in them), audio and video (the speech). The file's text is between <content path> and </content path>; the calls that read the rest of the file are above it.",
   "parameters": {
     "type": "object",
     "properties": {
```
