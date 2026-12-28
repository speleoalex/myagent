# The two patches of the swap

Applied by the swap script before an arm and taken back after it; nothing else changed.

`myagent-noline`: MyAgent's `list_dir` (`server/tools/file_management/list_dir/run`) without the line.

```diff
--- a/server/tools/file_management/list_dir/run
+++ b/server/tools/file_management/list_dir/run
@@ -226,7 +226,7 @@
     total = len(rows)
     if not total:
         what = f" matching {args.get('pattern')}" if pats else ""
-        inband(f"OK: 0 entries{what} in {root} — the folder exists and is empty."
+        inband(f"OK: 0 entries{what} in {root}."
                if not pats else
                f"OK: no files{what} in {root} (depth {depth}). "
                f"Call again without 'pattern' to see everything that is there.")
```

`openjarvis-line`: OpenJarvis's `shell_exec` (checkout `a0b64b0`, `src/openjarvis/tools/shell_exec.py`): a listing of an empty folder is followed by MyAgent's line, and an `ls` with no output becomes the line. The `openjarvis-line-unfired` runs used an earlier version that looked at the command instead of the output: it fired only when the command started with `ls`, and OpenJarvis listed the workspace with `pwd && ls -la`.

```diff
--- a/src/openjarvis/tools/shell_exec.py
+++ b/src/openjarvis/tools/shell_exec.py
@@ -254,6 +254,17 @@
         if stderr:
             sections.append(f"=== STDERR ===\n{stderr}")
         content = "\n".join(sections) if sections else "(no output)"
+        lines = [line for line in stdout.splitlines() if line.strip()]
+        empty_listing = any(
+            line.split() in (["total", "0"], ["totale", "0"])
+            and [entry.split()[-1] for entry in lines[i + 1:i + 3]] == [".", ".."]
+            and (i + 3 == len(lines) or lines[i + 3].endswith(":"))
+            for i, line in enumerate(lines))
+        if result.returncode == 0 and "ls" in command.split():
+            if not lines and not stderr:
+                content = "OK: 0 entries — the folder exists and is empty."
+            elif empty_listing:
+                content += "\nOK: 0 entries — the folder exists and is empty."
 
         return ToolResult(
             tool_name="shell_exec",
```
