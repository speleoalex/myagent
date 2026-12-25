# MCP servers

Besides its own [folder-based tools](TOOLS.md), MyAgent speaks the
[Model Context Protocol](https://modelcontextprotocol.io): add a server under
**Tools → MCP servers** and its tools show up in the agent editor like any
other tool.

Two transports: **stdio**, where the server runs as a local child process, and
**HTTP** (Streamable HTTP) for remote or LAN servers.

```text
Command:    /usr/bin/npx
Arguments:  -y
            @modelcontextprotocol/server-filesystem
            /home/me/documents
```

## Adding one

**Catalogue** lists the servers shipped with the app
(`server/mcp-presets/`, one folder each: address, permissions, the steps to
activate it at the provider, an icon). *Add* opens the new-server form already
filled in; nothing is created until you save. A preset is data: no download, no
code, and the catalogue only changes with a MyAgent update.

**Test connection** probes the server with the values in the form, saved or
not, and lists the tools it found, with the exact name each one will have for
the model (`mcp_<server>_<tool>`).

**Import JSON** takes an `mcpServers` block straight from a Claude Desktop /
VS Code / Cursor configuration, reporting per entry what it created and what it
skipped. An entry using the deprecated `sse` transport is skipped rather than
imported as something that would only fail later.

**From an agent**: MyAgent Manager holds `manage_mcp` (`list`, `save`, `test`,
`delete`), used by `/init` to add a database it found. It never takes nor
shows a secret: bearer tokens, header and environment values are entered here,
and a password written inside a URL is shown as `***`. A server that holds a
secret keeps it when the agent changes something else, and cannot be moved by
the agent to another address, since that would send the secret there. Like the
other tools that change MyAgent it is marked `restore_point`.

## Authorization (OAuth)

Some servers require OAuth instead of a token you paste. Set *How it
authenticates* to **OAuth**, save, and use the authorization panel:

1. the panel shows the **redirect URI**: register it in the provider's OAuth
   client, character for character;
2. *Authorize* opens the provider in a new tab; you sign in and consent;
3. MyAgent holds the tokens in `~/myagent/config/mcp/tokens/` (`0600`), refreshes
   them before they expire, and shows them covered until their eye is pressed,
   like every other secret. *Disconnect* revokes the grant at the provider.

Providers that register clients by themselves need nothing else. Google does
not: create an OAuth client in your own Cloud project, paste its id and secret,
and keep the endpoints the preset already carries. The redirect URI is accepted
only over HTTPS under a name this server answers to, or over HTTP on loopback.

A token belongs to this installation, not to a user: an installation per user,
as everywhere else in MyAgent.

## Granting them to an agent

In the agent editor each server appears as a group with an *all tools from this
server* entry: pick that and tools added on the server later are picked up
automatically, or select them one by one.

**Selecting fewer is often better.** Every tool description ends up in the
model's prompt, which matters a lot with a small local model: a server that
exposes forty tools can cost more context than the conversation. Each server
also has *allowed / excluded tools* fields for the same reason.

## Lifecycle

A server is connected when it is saved or edited (so its tools show up in the
agent editor right away) and otherwise only when an agent that uses it runs a
turn. All of them are shut down with MyAgent.

If a server becomes unreachable the agent keeps working with its other tools:
the failure is reported to the model as a tool error and shown in the servers
list, and its previously discovered tools stay on offer until a refresh
succeeds. Rebuilding an agent's tool list from a temporarily dead server would
silently lose those grants.

## Notes and limits

- `npx` needs `-y`, otherwise it waits for a confirmation nobody can give.
  Under systemd/launchd prefer an absolute path (`/usr/bin/npx`): the service's
  `PATH` is minimal.
- The first connection to an `npx -y` server can take tens of seconds while it
  downloads. Use *Test connection* first; the turn that triggers it does not
  wait forever, it just runs without that server.
- Authentication is OAuth (above), a static bearer token, or custom headers.
- Tokens in `env`/`headers` are stored under `~/myagent/config/mcp/` with
  `0600` permissions; the form shows them, the bearer covered until its eye is
  pressed.
- *Maximum output* is in characters. 0, the default, means automatic: a share
  of the room left in the model's context, the same share a file read gets, so
  a search result fits a large window and does not eat a third of a small one.
  A positive value is a cap for that server, for when you want its answers
  short whatever the model.
- A tool result that is JSON of a listing (a list of records, or a list inside
  an object with a cursor or a count) reaches the model as `key: value`
  records, with nested objects indented under their field: about a third fewer
  tokens, and a small model reads it better than nested JSON. It is applied
  only when the result is shorter. A single flat record becomes records too; a
  nested JSON document is only compacted, so one an agent has to pass on is
  unchanged in meaning.

## Security

Adding a `stdio` server means **MyAgent runs that command locally**, as the
server user, and its tool descriptions become part of your agents' prompts.
Only add servers you trust, like the rest of the
[tool system](../README.md#security).
