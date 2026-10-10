# AMPTemplates-BombSquad — BombSquad game server for AMP

**AMP Generic Module** template for the official **BombSquad** dedicated server
(<https://ballistica.net/>, engine source <https://github.com/efroemling/ballistica>).
BombSquad is a free explosive party game by Eric Froemling (Android, iOS, Windows, Mac, Linux).
Written for TeamKit, a free French game host, on 10 Oct 2026. CubeCoders ships no BombSquad template.

> Résumé en français à la fin du fichier.

## Which version, and why

| | Version | |
|---|---|---|
| Server packages on <https://ballistica.net/downloads> | **1.8.0b18** (build 23048, 10 Oct 2026; b17 the day before) | **used** (`derniere` = newest at each Update) |
| Latest GitHub release / last 1.7 server package | 1.7.63 (June 2026) | **no longer starts** (see below) |
| Google Play and Mac App Store | 1.7.62 | what most players may still run |

- The downloads page only lists the newest build of each package (test builds and server builds);
  older ones move to `files.ballistica.net/bombsquad/builds/old/`. There is no stable "latest" URL,
  so the template reads the page, takes the newest `BombSquad_Server_Linux_x86_64_<version>.tar.gz`
  and **checks the SHA-256 printed on the page**. A fixed version (e.g. `1.8.0b18`) can be set; it
  is then also looked for in `old/`, where no checksum is published.
- **1.7.63 is dead as a server**: tested on 10 Oct 2026, the headless binary asks the cloud for its
  asset packages, gets the answer `tooold` (`ValueError: 'tooold' is not a valid
  AssetPackageResolveError`, then *Construct-mode asset bring-up failed*), exits with code 10, and
  the server manager restarts it every few seconds forever.
- **1.8 needs Python 3.14.** The server script starts with `#!/usr/bin/env -S python3.14 -OB` and
  `dist/bombsquad_headless` links `libpython3.14.so.1.0` (`ldd`, 1.8.0b17). Debian 13 (the
  `cubecoders/ampbase:debian` image) has Python **3.13.5** only (1.7.63 linked `libpython3.13`;
  the changelog of 1.8.0 says *Upgraded to Python 3.14*). The template therefore installs a
  **standalone CPython 3.14.8** from Astral's
  [python-build-standalone](https://github.com/astral-sh/python-build-standalone), release
  `20261009`, `x86_64-unknown-linux-gnu-install_only_stripped` (pinned URL, SHA-256 from that
  release's `SHA256SUMS`, checked at download). It ships `libpython3.14.so.1.0`; the binary finds
  it through `LD_LIBRARY_PATH` and runs without `PYTHONHOME` (tested). If a future package asks for
  a Python the system has (with its `libpython`), the system one is used; if it asks for one the
  template does not know, the Update stops with a clear message (`PYTHONS` in the script).
- The README of the package says the Linux binaries are built on Ubuntu 22; besides libpython,
  they only need `libzstd`, `libstdc++`, `libm`, `libgcc_s`, `libc`, all in the image (`ldd`).

## Files

| File | Role |
|---|---|
| `bombsquad.kvp`, `bombsquad*.json`, `manifest.json` | the AMP template |
| `scripts/AMP_reglages.cfg` | settings model; AMP renders it to `reglages-amp.cfg` (`ConfigType: template`) |
| `scripts/teamkit_bombsquad.py` | installer and start script (see below) |
| `verifier.py` | pre-push checks, must print `Tout est bon.` |

Both `scripts/` files are fetched from this repository (raw.githubusercontent.com, branch `main`)
at each Update, so **the repository must be public**.

Instance layout (`bombsquad/`): `serveur/` = the server package, `python/` = Python 3.14,
`donnees/ba_root/` = the server's own state (`--root`: account file `.bsac2`, `.bsuuid`, asset
cache, ~30 MB), `perso.toml` = extra settings, never overwritten.

## Update stages

1. fetch `AMP_reglages.cfg`; 2. fetch `teamkit_bombsquad.py`;
3. `/usr/bin/python3 -u teamkit_bombsquad.py installer "<version>"` (Debian's Python 3.13):
   download and check the server package, extract it to `serveur/` (old one replaced only once the
   new one is complete), read the Python version from the `#!` line, install Python 3.14 if needed,
   run `ldd` on the binary, write `installe.json` and, once, `perso.toml`. Nothing is downloaded
   again when the version is already installed. About 4 s on the TeamKit host.

## How the server is started

`/usr/bin/python3 -u teamkit_bombsquad.py lancer "port=<port>" "joueurs=<max users>"`, which:

1. re-executes itself with the game's Python (`python/bin/python3.14 -u -O -B`, same flags as the
   official script), `LD_LIBRARY_PATH` pointing to `python/lib`;
2. reads `reglages-amp.cfg` (one `key=value` per line, value = rest of the line, so quotes,
   backslashes, `#`, `=` and accents pass as they are), checks every value (French error message
   in the console and exit if one is wrong), adds `perso.toml`, writes `config-teamkit.json` with
   `json.dump` (no hand-made quoting anywhere);
3. loads the official `bombsquad_server` script as a module and runs its `ServerManagerApp` with
   `--noninteractive --config config-teamkit.json --root donnees/ba_root --exec <hook>`, so it keeps
   doing its own job: config reload, restart of the binary if it dies, and a soft restart every
   6 hours at the end of a series (the script enforces `clean_exit_minutes` ≤ 360);
4. relays the AMP console as simple commands (below), instead of the official Python REPL;
5. on SIGTERM (AMP stop), asks the game for an immediate shutdown (players see the game's
   *server shutting down* message), waits up to 6 s, then exits 0 — tested: about 2 s;
6. starts the binary with `PR_SET_PDEATHSIG`: if the script is SIGKILLed, the binary dies too and
   the UDP port is freed (tested). Otherwise the next start would end in
   `FATAL ERROR: Unable to bind to requested udp port 43210` (seen when two servers share a port).

### What the game does not print, and the hook

The server prints no "ready" line, no join/leave line and no chat. `--exec` runs a few lines of
Python inside the binary once the server mode is up: they import `teamkit_bombsquad` and start a
1-second app timer which uses the public game API (`get_foreground_host_session`,
`get_game_roster`, `get_chat_messages`, `chatmessage`, `broadcastmessage`) to:

- print `TeamKit : BombSquad pret, partie lancee sur le port 43210 (UDP).` once the session runs
  (`Console.AppReadyRegex`);
- print `TeamKit : <name> a rejoint le serveur (client 113).` / `... a quitte le serveur (client 113).`
  (`UserJoinRegex` / `UserLeaveRegex`; the game's private-use icon glyphs are stripped from names);
- print new chat lines as `TeamKit : [chat] <name>: <message>` (`UserChatRegex`), skipping the
  server's own messages; join/leave regexes refuse lines starting with `[chat]`, so a player cannot
  fake a join by typing one;
- send the **welcome message** to each new player 2 s after joining, on screen and in the chat,
  signed `TeamKit` (`sender_override`). BombSquad has no MOTD of its own.

All of this was tested with a real BombSquad 1.8.0b17 **client** (the Linux build, under Xvfb with
software OpenGL in the throwaway container) joining the 1.8.0b18 server: join, chat both ways,
welcome message received with its accents and long dash, kick, leave.

## AMP console commands

| Command | Effect |
|---|---|
| `joueurs` (`list`) | connected clients with their client id |
| `dire <text>` (`say`) | chat message, signed `TeamKit` |
| `annonce <text>` | big on-screen message for everyone |
| `expulser <client id> [minutes]` (`kick`) | kick; 5 min ban by default (the game's), `0` = none |
| `relancer` | restart the game process now (players are disconnected) |
| `py <code>` | Python run inside the server (the official `mgr.cmd`) |
| `aide` | this list |

## Settings exposed in AMP (French UI)

| AMP setting | Server config key | Default |
|---|---|---|
| Port du jeu (Network tab) | `port` | 43210/UDP |
| Nom du serveur | `party_name` | `TeamKit.fr - Serveur francophone gratuit` |
| Message d'accueil | (template hook) | French TeamKit message with the Discord link |
| Serveur public | `party_is_public` | on |
| Mot de passe | `password` (new in 1.8) | empty |
| Joueurs max | `max_party_size` = value + 1 (the server counts as one), `session_max_players_override` = value (not in co-op) | 8 |
| Mode de jeu | `session_type` `ffa` / `teams` / `coop` | `ffa` |
| Code de playlist partagée | `playlist_code` (digits) | empty = default playlist |
| Ordre aléatoire | `playlist_shuffle` | on |
| Niveau en coopération | `coop_campaign` + `coop_level` (20 levels of the Easy, Default and Challenges campaigns, names from `bascenev1/_campaign.py`) | `Easy` / `Onslaught Training` |
| Équilibrage des équipes | `auto_balance_teams` | on |
| Série en équipes | `teams_series_length` | 7 |
| Points pour gagner | `ffa_series_length` | 24 |
| Administrateurs | `admins` (V2 ids `a-...`; old `pb-...` ids ignored with a warning) | empty |
| Vote d'exclusion | `enable_default_kick_voting` | on |
| Adresse IPv4 publique | `public_ipv4_address` | empty (auto) |
| Coup de poing pendant une saisie | `allow_punch_grab` (new in 1.8) | off |
| Ancienne physique | `legacy_spaz_physics` (new in 1.8, 2-3× bandwidth) | off |
| Version du serveur | Update stage | `derniere` |

Anything else (`team_names`, `idle_exit_minutes`, `protocol_version`, `player_rejoin_cooldown`,
`playlist_inline`…) goes into `perso.toml`, in the format of the package's `config.toml`; it is
applied after the AMP settings. `authenticate_clients` stays on (the default): players must be
signed in to a BombSquad account (an unsigned client was not admitted in our test; with
`authenticate_clients = false` it was).

## How a player connects

- **Public list** (setting on): in BombSquad, **Gather → Public**, find the server name. The
  server must be reachable over IPv4 on its UDP port; a few seconds after start the console says
  whether the master server's access check succeeded.
- **By address**: **Gather → Manual**, type the IP and the port.
- **LAN tab (Nearby)** only finds port 43210 (package `config.toml`).

## Resources (measured)

| | |
|---|---|
| RAM | ~35 MB (Python manager) + 75–113 MB (game binary) idle and with one player ≈ **150 MB** |
| Start | ~1 s to the ready line once installed |
| Disk | 23 MB server package + 107 MB Python 3.14 + ~30 MB asset cache |
| Network | needs Internet at start: the binary fetches its asset packages from the cloud |

## Before pushing

```
python verifier.py
```

Must print `Tout est bon.`: JSON, includes, port refs, complete `Console.*` / `Limits.*` block,
every AMP setting in the model and read by the script, defaults → config with only keys known to
`ServerConfig`, round trip of tricky values (empty, spaces, accents, `"`, `\`, `#`, `=`, `|`),
refused values, download URLs, LF endings, compile, parsing of a real excerpt of the downloads
page, version ordering, console commands, console regexes on real lines and traps.

## Install in AMP

ADS → Configuration → Instance Deployment → **Configuration Repositories**: add
`hydrocut/AMPTemplates-BombSquad:main`, save, **Fetch latest**. Create Instance → **BombSquad
(TeamKit)** → **Update** (must end with `BombSquad 1.8.0bNN installe (serveur/), Python 3.14.8,
bibliotheques toutes presentes.`) → **Start**.

## Credits

BombSquad and the Ballistica engine are by Eric Froemling (engine under the MIT license).
Python builds by Astral (python-build-standalone). This repository only contains the template;
nothing is redistributed.

---

## Résumé en français

Template AMP pour le **serveur officiel de BombSquad** (party game gratuit et explosif). Il
installe à chaque Update le **dernier paquet serveur** de ballistica.net (aujourd'hui la **1.8.0b18**,
somme SHA-256 contrôlée) et, comme la 1.8 demande **Python 3.14** absent de Debian 13, un
**Python 3.14 autonome** (version figée, somme contrôlée) dans le dossier de l'instance.
**Les serveurs 1.7 ne démarrent plus** (le serveur du jeu répond « trop vieux »). Conteneur
obligatoire. Un seul port, **43210 en UDP**.

- **Rejoindre** : bouton **Gather**, onglet **Public** (si « Serveur public » est coché) ou
  **Manual** avec l'IP et le port. Il faut être connecté à un compte BombSquad.
- **Réglages en français** : nom, message d'accueil (TeamKit + Discord par défaut, envoyé à chaque
  arrivée, à l'écran et dans le chat), liste publique, mot de passe, joueurs max, mode (chacun pour
  soi, équipes, coopération), code de playlist, niveau en coopération, administrateurs (`a-...`),
  vote d'exclusion, règles de combat de la 1.8, version. Le reste dans `perso.toml`.
- **Dans AMP** : ligne « prêt », arrivées, départs et chat des joueurs, console en commandes
  simples (`joueurs`, `dire`, `annonce`, `expulser`, `relancer`), arrêt propre.
- **Testé en vrai** le 10 oct. 2026 dans un conteneur jetable, avec un vrai jeu BombSquad 1.8
  comme joueur : environ 150 Mo de RAM, prêt en 1 s.
- Avant de pousser : `python verifier.py` doit répondre « Tout est bon. ».
