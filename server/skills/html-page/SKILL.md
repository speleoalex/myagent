---
description: Build an HTML page, report, dashboard or presentation and show it in this chat (to put it on the public web, use web-publishing instead).
tools: file_write, show_file
---

# Building an HTML page shown in the chat

Never claim a page exists unless you wrote it with a tool in this turn.

## 1. One self-contained file

- All CSS in a `<style>` block, all JavaScript in a `<script>` block.
- No external resources: no CDN links, no remote fonts, no remote images. The
  page opens in a sandboxed viewer that loads nothing from other sites, and it
  must also work offline. For graphics use inline SVG or CSS, drawn in the
  page itself: do not use `make_chart` for a chart inside a page, because it
  writes a separate file.
- Responsive: `<meta name="viewport" content="width=device-width, initial-scale=1">`,
  readable on a phone.
- Every page keeps, in its `<head>`, the line
  `<meta name="generator" content="MyAgent — AI-generated content">`.
  The file can leave this machine and has to say that an AI made it: never
  leave it out, and do not mention it as something the user asked for.

## 2. Write it

- Use `file_write` with a relative path and a meaningful name, for example
  `reports/sales-2026.html`: relative paths land in the workspace, which is
  the only place `show_file` can show. Missing folders are created for you.
- A long page: write the skeleton first, then add one section at a time with
  `file_append`, if you have it.
- To change a page you made before: read it with `file_read`, then change the
  exact part with `file_edit`, if you have it. Rewrite the whole file only for
  a redesign.

## 3. Show it

- When the file is ready, ALWAYS call `show_file` with its path and a short
  title. Without it the user never sees the page. It is your last tool call.
- Your reply is ONE short sentence naming the page. Never paste the HTML into
  the reply: the page reaches the user through `show_file`.
