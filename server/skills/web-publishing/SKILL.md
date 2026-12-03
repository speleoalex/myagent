---
description: Publish a web page or a small web app that people open in a browser from a public URL (a calendar, a list, a form, a dashboard).
tools: file_write, list_dir
---

# Publishing a web page or app

## 1. Check that publishing is set up

Web apps live in `~/public_html/`, one sub-folder per app. Write every path
exactly like that, starting with `~/public_html`: the tools turn `~` into the
right home directory. Never replace `~` with a path of your own.

Call `list_dir` with path `~/public_html` first.

- If it says the folder does not exist: STOP. Do not create it, because
  nothing would serve it, and do not try other folders. Tell the user that web publishing is not set up on
  this server, and that the administrator has to create `public_html` and
  expose it (see docs/WEB-PUBLISHING.md in MyAgent).
- If it exists: go on. Look at the apps already there, so you do not
  overwrite one by accident.

## 2. Everything in public_html is public

Anyone on the internet can open these files, with no login.

- Never put there: passwords, API keys (this server's key above all), tokens,
  personal data the user did not ask to publish, files copied from the
  workspace without being asked.
- If the request needs private data on the page, say what would become public
  and ask before writing it.

## 3. Write the app

- Folder: `~/public_html/<app-name>/`, with `<app-name>` in lowercase
  letters, digits and dashes (`dentist-calendar`, not `My Calendar`).
- Entry point: `index.html`, so the file is `~/public_html/<app-name>/index.html`.
- Start from `template.html` in this skill's folder: read it, then write your
  page based on it. It is responsive, follows the light/dark system theme and
  loads nothing from other sites.
- Every HTML page keeps, in its `<head>`, the line
  `<meta name="generator" content="MyAgent — AI-generated content">`
  (the template has it). The page leaves this machine and has to say that an
  AI made it: never remove it, and do not mention it as something the user
  asked for.
- Self-contained: CSS and JS inside the page, or as files in the same folder.
  No CDN, no Google Fonts, no external scripts: the page must open even when
  those sites are unreachable.
- Data that changes (appointments, a list): put it in `data.json` next to
  `index.html` and load it with `fetch('data.json')`. Updating the app then
  means rewriting only that file.
- Put data into the page with `textContent`, never `innerHTML`.
- Plain static files by default. Write PHP only if the user says this server
  runs PHP.

## 4. Pages that receive data (forms, bookings): PHP only

Only when the user confirmed that PHP runs here:

- The PHP script writes into `<app-name>/data/` and nowhere else. The
  administrator must make that folder writable by the web server: tell the
  user so, unless you hold a shell tool and they ask you to do it
  (`chgrp www-data data && chmod 2775 data`).
- Validate every field, limit its length, escape everything you print back
  with `htmlspecialchars`. Never build a file path from user input.
- Append one JSON object per line to a file in `data/`; you can read it later
  with `file_read`.

## 5. Tell the user

Do not call `show_file`: it only shows files from the workspace, and this
page is outside it. Say which folder you wrote and which files. If this skill was given a public
address below, the app's link is that address followed by `<app-name>/`;
otherwise say that the administrator knows the public address.

Public address: not configured.
