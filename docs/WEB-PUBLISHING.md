# Publishing web apps

Ask an agent for "a web page with the dates of my next appointments" and it can
write it where a browser reaches it from a public URL. MyAgent writes the files;
the web server you already run serves them. This page is for whoever runs that
web server.

## How it works

MyAgent behaves like a Unix user, so it publishes the way a Unix user does: into
`public_html` in the home directory of the account the server runs as.

| Install | Folder |
|---|---|
| per-user (`./install.sh`) | `~/public_html` of that user |
| service account (`sudo ./install.sh`) | `/home/myagent/public_html` |
| as root | `/root/public_html`, not recommended |

The instructions the agent follows are in the `html-page` skill
([SKILLS.md](SKILLS.md)), offered to agents that hold `file_write` and
`make_dir` and `show_file`: a page the user wants online goes to
`~/public_html/<page>/index.html`, and the agent shows its link. MyAgent itself never serves `public_html`:
how the folder is exposed (URL, HTTPS, PHP) is entirely the web server's
business.

## Turning it on

The agent creates `~/public_html` the first time it publishes, but nothing is
reachable until the web server serves the folder. Create it yourself to set
its permissions:

```bash
mkdir -m 755 ~/public_html
chmod o+x ~        # nginx must traverse the home to reach public_html; it cannot list it
```

The skill gives out links in the form `http://localhost/~<user>/<page>/`,
the default of Apache's `mod_userdir`. If your server exposes the folder
elsewhere, copy the skill into your layer and change the two lines with that
URL:

```bash
mkdir -p ~/myagent/skills
cp -r <install dir>/server/skills/html-page ~/myagent/skills/
# in ~/myagent/skills/html-page/SKILL.md, e.g.:
#   show_file("https://example.org/apps/<page>/")
```

Editing the skill in **Tools → Skills** makes the same copy for you.

`<install dir>` is `~/myagent/bin` for a per-user install, or the checkout for
`--dev` and macOS.

## nginx

The example serves the folder under `/apps/`, inside the `server` block that
already proxies MyAgent. Use `^~` so the PHP location below is the only one that
sees these URLs.

```nginx
location ^~ /apps/ {
    alias /home/user/public_html/;
    index index.html index.php;
    location ~ \.php$ {
        if (!-f $request_filename) { return 404; }
        include fastcgi_params;
        fastcgi_param SCRIPT_FILENAME $request_filename;
        fastcgi_pass unix:/run/php/php-fpm-apps.sock;
    }
}
```

Leave the PHP location out for static apps only. With it, do not use Debian's
`snippets/fastcgi-php.conf`: its `try_files` does not work together with
`alias`. `$request_filename` is the right script path here.

**Keep the `/apps/` prefix if MyAgent is served at the root of the same host.**
The UI's service worker caches every same-origin file forever, except the API
and `/apps/`. Apps under any other path would stay frozen in the browser of
whoever has the MyAgent UI open. Serving MyAgent under its own path instead
(`location /myagent/`) also works, since the UI is relative to where it is
served.

## PHP (optional)

PHP lets a page receive data: a booking form, a poll. Run it in a pool of its
own, as the web server's user and never as the account MyAgent runs as, which
owns the API keys and the conversations.

`/etc/php/<version>/fpm/pool.d/apps.conf`:

```ini
[apps]
user = www-data
group = www-data
listen = /run/php/php-fpm-apps.sock
listen.owner = www-data
listen.group = www-data
pm = ondemand
pm.max_children = 2
pm.process_idle_timeout = 30s
php_admin_value[open_basedir] = /home/user/public_html/
php_admin_value[disable_functions] = exec,shell_exec,system,passthru,proc_open,popen,pcntl_exec,dl
php_admin_flag[allow_url_fopen] = off
php_admin_flag[expose_php] = off
php_admin_value[upload_max_filesize] = 8M
php_admin_value[memory_limit] = 64M
```

Disable the default `www.conf` pool if nothing else uses it, then restart
`php<version>-fpm` and reload nginx. With this pool a script cannot read outside
`public_html`, cannot run commands and cannot open remote URLs. `ondemand` keeps
no process alive while nobody visits.

Then tell the agent that the server runs PHP, in the request or in the skill
copy.

### Apps that write

A script writes only into the `data/` folder of its app. Make it writable by the
web server and readable by MyAgent:

```bash
sudo usermod -aG www-data user        # MyAgent's account joins the web server's group, never the reverse
cd ~/public_html/<app-name>
mkdir data && chgrp www-data data && chmod 2775 data
```

Files PHP writes there are readable by the agent, which can then answer
questions about them or have a scheduled task notify you of new entries. The
group membership matters only if the agent should also modify or delete them,
and it takes effect after the account logs in again (for a per-user service,
after a reboot).

Putting `www-data` into the MyAgent account's group instead would let the web
server read everything group-readable in that home, `myagent/config` included.

## What is verified

The nginx location and the pool above were tested together on Debian 13 with
nginx and PHP 8.4: static files and directory index, PHP execution, writing to
`data/`, 404 for a missing script, and refusal of `..` paths. From PHP, reading
the home or `/etc/passwd`, `shell_exec` and remote URLs were all blocked, and the
PHP source was never returned as text.

## Security

- Everything in `public_html` is public. The skill only tells the agent where
  to write, not what to leave out: review what an agent publishes before
  sharing the link widely.
- A model writes the PHP. The pool limits the damage a careless script can do;
  it does not make the script correct. Keep PHP off unless you need forms.
- See also [SECURITY.md](SECURITY.md#published-web-apps).
