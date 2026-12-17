---
description: Build a web page (HTML page, report, dashboard, small web app), shown in the chat or published on the web.
tools: file_write, make_dir, show_file
argument-hint: [what the page shows]
---

# Instructions for creating a web page
1) Create the folder: make_dir("~/public_html/<page>")
2) Write the files it needs: `file_write("~/public_html/<page>/index.html")`
3) Show the page: show_file("http://localhost/~<user>/<page>/")

