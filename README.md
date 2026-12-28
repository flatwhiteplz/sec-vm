# sec-vm

A Kali Linux box for Hack The Box on Apple Silicon. One script (`htb`) stands up a
dedicated Colima VM running a single persistent Kali container (`kali`), connects the
HTB VPN inside it, and ships a small offline toolkit for working a box: a searchable
library built from pentesting books, an index of the tools actually installed in the
container, and a local-LLM assistant that uses both. It is self-contained and isolated:
it never touches your default Colima VM or Docker context, and only one folder on the
Mac is visible inside it. Requires `colima` and the `docker` CLI.

```
./htb up               # create or start everything (first run: about 12 min, 24 GB)
./htb vpn lab.ovpn     # connect to HTB and print your LHOST
./htb shell            # open a shell in Kali
./htb vpn stop
./htb down             # stop the VM, keep everything
```

Run `./htb help` for the rest.

## What's in the repo

| File | Role |
| --- | --- |
| `htb` | The CLI that drives everything: VM and container lifecycle, VPN, shell, and the `ask` / `books` / `tools` subcommands below. |
| `Dockerfile` | The Kali image — base pinned by digest, HTB staples layered on. `.dockerignore` keeps the build context empty. |
| `ask.py` | A local-LLM assistant (Ollama) that searches the library and checks installed tools before answering, with guards against invented commands and citations. |
| `books.py` | Converts a folder of EPUBs into a searchable Markdown + SQLite library sized for a small context window. |
| `tools.py` | Indexes the tools actually installed in the container, read from Kali's package database. |

Everything else is generated or local and stays out of git (see `.gitignore`): the built
library and your loot live under `shared/`, VPN profiles are `*.ovpn`, and the EPUBs are
not redistributed here — bring your own (see [Book library](#book-library)).

> Authorized use only — Hack The Box labs, training, and in-scope engagements. The
> assistant is told to respect scope and prefers teaching the next step over spoilers.

## What is kept

- `shared/` on the Mac is `/shared` in Kali. It is the only Mac folder the VM can see.
- Everything else in Kali (installed packages, `/root`) survives `down` and `up`,
  but not `rebuild` or `destroy`. Keep notes and loot in `/shared`.
- `/etc/hosts` is reset whenever the container restarts, so re-add target names then.

## VM size

The defaults are 4 CPUs, 4 GiB RAM and 60 GiB disk. To change them, stop the VM first:

    ./htb down && HTB_MEMORY=6 ./htb up

Set the variable on every `up`, or edit the defaults in `htb`. The disk can only grow.

## Updating the pinned image

Kali only publishes moving tags, so the `Dockerfile` pins the arm64 build by digest.
Get the current digest with:

    docker buildx imagetools inspect kalilinux/kali-rolling:arm64

Put it in the `FROM` line, then run `./htb rebuild`.

Only the base image is pinned. Tools come from Kali's rolling repository, so a rebuild
installs their current versions. Until you rebuild, nothing changes.

## Ask the local model

`./htb ask` sends a question to a local Ollama model (default `qwen3.5:9b`, running on the
Mac) that can search and read the book library, and check which tools are installed in
this Kali, before answering. It cannot run commands.

    ./htb ask "how do I find and crack kerberoastable accounts?"
    nmap -sV 10.129.1.2 | ./htb ask "what should I look at first?"
    ./htb ask                 # interactive chat; /new resets, Ctrl-D quits
    ./htb ask -t "..."        # think before answering (slower, often better)

The model must be pulled first on the Mac: `ollama pull qwen3.5:9b`. Set another with
`HTB_MODEL=... ./htb ask ...`. Ollama is reached at `host.docker.internal:11434`.

A 9B model makes mistakes: it sometimes invents flags, tool names or CVEs. `ask` flags
two things under each answer — section IDs it cited without reading, and commands or
`/usr/share` paths in its reply that are not installed in this Kali. Verify before running.

## Book library

`books.py` converts a folder of EPUBs to Markdown chapters with numbered sections and a
search index in `shared/library`, so the model (or you) can find and read one small
section at a time instead of loading a whole book.

The books are not included in this repo — bring your own EPUBs and point `build` at the
folder that holds them:

    ./htb books build ~/epubs               # build shared/library from a folder of EPUBs
    ./htb books search "kerberoasting"      # section IDs, best first
    ./htb books read pentesting-apis:4.7    # one section (add a page number if long)
    ./htb books toc pentesting-apis 4       # browse a book or chapter

`build` reads the folder recursively, so a subject subfolder (e.g. `cloud/`, `web-and-api/`)
becomes a subject in `shared/library/INDEX.md`. Rebuild after adding or moving books.
`TOPICS.md` lists useful sections by task. Images are not extracted, only their captions.

## Installed-tools index

`tools.py` reads Kali's package database and lists the installed tools (the commands each
package provides, with a one-line summary). The assistant uses it through `search_tools`
to check what is present instead of guessing; you can use it directly:

    ./htb tools                 # (re)write shared/library/TOOLS.md
    ./htb tools search smb      # installed packages matching a keyword
    ./htb tools have evil-winrm # is this command installed?

It is a snapshot of the running container, so regenerate it after `apt install`. Nothing
is pinned: it always reflects what is installed now.
