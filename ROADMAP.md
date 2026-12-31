# Roadmap

What MyAgent is for, what works today, and where help is wanted. There are no
dates: one person maintains it. The tasks are in the
[issues](https://github.com/speleoalex/myagent/issues); how to take one is in
[CONTRIBUTING.md](docs/CONTRIBUTING.md).

## At home, with a small model

**Works today:** a scan of the network that says what could be connected,
commands to devices with a local HTTP API, checks and reminders that write to
you, voice, the offline library ([features](docs/FEATURES.md)).

**Missing:**

- **Home Assistant as an add-on.** Today you write the address, the token and
  each device into the agent's instructions. An add-on should list the devices
  and control them.
- **More devices.** The catalog has one device add-on, a Tuya thermostat. Each
  new one is a folder of its own.

## In a company, on its own machines

**Works today:** everything local with no internet connection, one instance per
person on [the operating system's own permissions](docs/DESIGN.md#one-instance-one-system-user),
one model server shared by all, [masking](docs/PRIVACY.md#masking-personal-data-for-a-model)
of the personal data it recognizes when the model is in the cloud.

**Missing:**

- **A record of what leaves the machine:** when, to which service and how much,
  without the content.
- **Caution after reading outside content.** A web page or a file can hold
  instructions meant for the agent. After reading one, the tools that can do
  harm should ask first.
- **A guide for a small office:** one model server, several people.

## From a 4B model up

**Works today:** each agent can use its own model, and `file_read` returns as
much of a file as the model's context has room for. On a 4B, a
[public benchmark](docs/BENCHMARK.md) with its raw data.

**Missing:**

- **A better Master.** The agent an installation ships passes 48 of 58 turns
  with a 4B. The benchmark lists where it fails and what has already been tried.
- **Measurements with other models and machines**, larger models above all: the
  same agents work with them, but how much better they do is not measured.
- **Cases for what is not covered yet:** web, library, memory, files with
  hostile instructions.

## For those who contribute

**Missing:**

- Automatic checks on every pull request.
- A public test suite.
- Numbered releases with notes. Today every install follows `main`.

## Not planned

- **Accounts and roles inside the app:** the operating system has them.
- **A visual workflow builder,** or a build step for the interface.
- **A core that needs a large model or the network to work.** Features that use
  them are welcome, as long as the rest runs without.

The reasons are in [DESIGN.md](docs/DESIGN.md).
