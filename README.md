# virtual-artist-mcp

A read-only [MCP](https://modelcontextprotocol.io) server for a virtual artist or any recurring character. One Python file, no dependencies. Point it at a JSON character sheet and every MCP client (Claude Desktop, Cursor, Cline, ChatGPT connectors, your own agent) can ask who the character is, what the rules are, and get a ready prompt that keeps the face, the hair and the wardrobe the same from one picture to the next.

It never generates anything. It hands out text and links; the image, video or music model is yours.

Live example: [Mila Zima](https://milazima.com/) runs this at `https://milazima.com/mcp` and is listed in the [MCP Registry](https://registry.modelcontextprotocol.io/) as `com.milazima/mila-zima` and on [Glama](https://glama.ai/mcp/connectors/com.milazima/mila-zima).

## Why

Consistent characters are the hard part of generated pictures and films. The usual fix is a long prompt that everybody copies by hand and slowly drifts. This puts the fixed description in one file and lets the model's client fetch it, so a prompt for "she tunes a guitar on a hotel bed" comes back with the face, the freckles, the septum ring and the no-tattoos line already in place, plus the reference picture to attach and a warning if the scene breaks a rule.

## Tools

| tool | what it answers |
|---|---|
| `get_character` | face, figure, hair, colours, voice, wardrobe, reference pictures |
| `get_rules` | what the character will not do, words to keep out of prompts, terms of use |
| `build_prompt` | a ready prompt for `still`, `full_length`, `clip` or `song`, with warnings |
| `check_prompt` | scan any prompt text against the rules |
| `list_pictures` | published pictures with addresses and sizes |
| `list_songs` | released songs and where to hear them, plus a style text for demos |
| `list_films` | films with page, video, length, shot count |
| `get_film_shots` | every shot of a film; with `shot`, how that one was made (model, inputs, cost) |

Also one resource (`character://sheet`, the whole JSON) and one prompt (`picture`).

## Run

```bash
git clone https://github.com/milazimacom/virtual-artist-mcp
cd virtual-artist-mcp

# try a tool from the shell
python3 server.py examples/mila-zima/character.json --call build_prompt '{"kind":"still","scene":"reads a paperback on a tram","hair":"bun"}'

# stdio, for desktop clients
python3 server.py examples/mila-zima/character.json

# HTTP, for a public endpoint (put nginx or Caddy in front for TLS)
python3 server.py examples/mila-zima/character.json --http 8817
```

Claude Desktop / Cursor (`mcp.json`):

```json
{
  "mcpServers": {
    "mila-zima": {
      "command": "python3",
      "args": ["/path/to/virtual-artist-mcp/server.py", "/path/to/virtual-artist-mcp/examples/mila-zima/character.json"]
    }
  }
}
```

Or skip the install and use the public one:

```json
{ "mcpServers": { "mila-zima": { "type": "http", "url": "https://milazima.com/mcp" } } }
```

Docker, for a check that the server starts and answers `initialize` and `tools/list` with no keys:

```bash
docker build -t virtual-artist-mcp .
docker run -i --rm virtual-artist-mcp
```

## Your own character in five minutes

```bash
cp character.template.json character.json
# 1. open character.json; fill name, pronouns, look.close_up, look.wide, wardrobe, will_not. Leave the rest for later.
# 2. put two or three reference pictures somewhere public and list them under references.
python3 server.py character.json --call get_character '{}'          # does it read?
python3 server.py character.json --call build_prompt '{"kind":"still","scene":"waits at a bus stop in the rain"}'
python3 server.py character.json --call check_prompt '{"text":"a photo of her in a Nike hoodie"}'   # the brand line should warn
```

Then add it to your client and ask it to "build a prompt for a picture of <name> reading on a train":

```json
{ "mcpServers": { "my-character": { "command": "python3", "args": ["/path/to/server.py", "/path/to/character.json"] } } }
```

The long version:

1. Copy `character.template.json` to `character.json` and fill it in. Every text field is plain English; the model reads it as written.
2. `look.close_up` and `look.wide` are the sentences that go into every prompt. Write them once, carefully, from your reference pictures.
3. `prompting.templates` are the prompt shapes. `{scene}`, `{clothes}`, `{hair}`, `{face}`, `{figure}`, `{ring}`, `{always}` and `{name}` are filled in; any other string field of `look` is available too.
4. `prompting.avoid_words` and `prompting.never_patterns` are what `check_prompt` and `build_prompt` warn about. Patterns are Python regular expressions with a reason each.
5. `pictures`, `songs`, `films` are optional lists. A film's `shots_file` is read next to `character.json` (see `examples/mila-zima/media/`); a site-relative address becomes absolute through `site`.
6. `terms` is your licence in short: who may do what, which label to add, when to ask first. Put the full text somewhere public and link it in `terms.licence`.

The server reloads the file when it changes. Nothing is cached across restarts, nothing is written to disk.

## Publish it

- MCP Registry: write a `server.json` (see the [Mila Zima one](https://github.com/milazimacom/mila-zima/blob/main/server.json)) and publish with `mcp-publisher`; domain proof via a DNS or `/.well-known` record, no GitHub needed.
- Glama, PulseMCP, mcp.so and the like pick up registry entries on their own.
- Tool descriptions matter: directories score them. The ones in this file say when to use each tool, what comes back and what it does not do.

## Licence

Code: MIT (`LICENSE`). The example character sheet and reference pictures in `examples/mila-zima/` belong to Mila Zima and come under [her fan licence](https://milazima.com/kit/LICENSE.md): free for fans with an AI label, commercial use needs permission.

Made by Tomas and Gry for [Mila Zima](https://milazima.com/). Issues and pull requests welcome.
