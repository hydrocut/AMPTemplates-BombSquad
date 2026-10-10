# -*- coding: utf-8 -*-
"""
Contrôle du template avant de le pousser (même rôle que ceux de Wesnoth, Brickadia, Unciv).

    python verifier.py

1. tous les JSON se parsent ;
2. le .kvp ne référence que des fichiers présents, le port principal existe, le bloc
   Console.* / Limits.* est complet, la console d'AMP écrit dans le script ;
3. chaque réglage exposé dans AMP arrive dans le modèle scripts/AMP_reglages.cfg (ou sur
   la ligne de commande, ou dans l'étape d'installation), chaque {{...}} du modèle a son
   réglage, et chaque clé du modèle est lue par teamkit_bombsquad.py ;
4. valeurs par défaut et listes : énumérations, cases à cocher, niveaux de coopération,
   modes de jeu identiques des deux côtés ;
5. aller-retour : on rend le modèle comme AMP (remplacement brut), on le relit avec le
   script, on construit la config et on la passe en JSON : valeur vide, espaces, accents,
   guillemets, antislash, #, =, | ressortent identiques ; les valeurs fausses sont refusées ;
6. les fichiers téléchargés à l'Update existent dans scripts/, à l'URL du dépôt du manifest ;
7. le script : fins de ligne LF, aucun {{, compile, lit la page de téléchargements
   (extrait réel du 10/10/2026), classe les versions, relaie les commandes de la console ;
8. les regex de console reconnaissent les lignes écrites par le script (relevées le
   10 oct. 2026 dans un conteneur jetable cubecoders/ampbase:debian avec un vrai client
   BombSquad 1.8.0b17) et pas les autres lignes du serveur.
"""
import importlib.util
import io
import json
import os
import py_compile
import re
import sys
import tempfile

ICI = os.path.dirname(os.path.abspath(__file__))
NOM = 'bombsquad'
MODELE = 'scripts/AMP_reglages.cfg'
SCRIPT = 'scripts/teamkit_bombsquad.py'
soucis = []


def lire(nom, binaire=False):
    chemin = os.path.join(ICI, nom)
    if binaire:
        with open(chemin, 'rb') as f:
            return f.read()
    with io.open(chemin, encoding='utf-8') as f:
        return f.read()


def py(motif):
    # AMP est en C# : (?<nom>...) ; Python veut (?P<nom>...)
    return re.compile(motif.replace('(?<', '(?P<'))


# ── 1. JSON ──────────────────────────────────────────────────────────────────
data = {}
for nom in ('manifest.json', NOM + 'config.json', NOM + 'metaconfig.json', NOM + 'ports.json', NOM + 'updates.json'):
    try:
        data[nom] = json.loads(lire(nom))
        print('ok   %-26s JSON valide' % nom)
    except Exception as e:
        soucis.append('%s : JSON invalide (%s)' % (nom, e))
if soucis:
    print('\n'.join('NON  ' + s for s in soucis))
    sys.exit(1)
config = data[NOM + 'config.json']
updates = data[NOM + 'updates.json']
ports = data[NOM + 'ports.json']

# Le script est importé comme un module (ses fonctions servent aux essais).
spec = importlib.util.spec_from_file_location('teamkit_bombsquad', os.path.join(ICI, SCRIPT))
tk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tk)

# ── 2. kvp ───────────────────────────────────────────────────────────────────
kvp = lire(NOM + '.kvp')
cles = dict(l.split('=', 1) for l in kvp.splitlines() if '=' in l)
for ref in re.findall(r'@IncludeJson\[([^\]]+)\]', kvp):
    if not os.path.isfile(os.path.join(ICI, ref)):
        soucis.append('@IncludeJson[%s] : fichier absent' % ref)
for cle in ('Meta.ConfigManifest', 'Meta.MetaConfigManifest'):
    if not os.path.isfile(os.path.join(ICI, cles.get(cle, '?'))):
        soucis.append('%s pointe sur un fichier absent' % cle)
refs = {p['Ref'] for p in ports}
if cles.get('App.PrimaryApplicationPortRef') not in refs:
    soucis.append('PrimaryApplicationPortRef ne correspond à aucun port')
if any(p['Protocol'] != 'UDP' for p in ports) or len(ports) != 1:
    soucis.append('BombSquad n’utilise qu’un port, en UDP')
cmd = cles.get('App.CommandLineArgs', '')
for r in re.findall(r'\{\{\$(\w+)\}\}', cmd):
    if r not in refs and r not in ('FullBaseDir', 'MaxUsers'):
        soucis.append('{{$%s}} : aucun port ne porte ce Ref' % r)
if '"port={{$%s}}"' % cles.get('App.PrimaryApplicationPortRef') not in cmd or '"joueurs={{$MaxUsers}}"' not in cmd:
    soucis.append('le port et le nombre de joueurs doivent être passés au script, entre guillemets')
if not cmd.startswith('-u "{{$FullBaseDir}}teamkit_bombsquad.py" lancer '):
    soucis.append('ligne de commande inattendue : %s' % cmd)
print('ok   ports                      %s' % ', '.join('%s %s/%s' % (p['Ref'], p['Port'], p['Protocol']) for p in ports))
ATTENDUES = ['App.SupportsUniversalSleep', 'App.WakeupMode', 'App.ApplicationReadyMode', 'Console.FilterMatchRegex', 'Console.FilterMatchReplacement', 'Console.ThrowawayMessageRegex', 'Console.AppReadyRegex', 'Console.UserJoinRegex', 'Console.UserLeaveRegex', 'Console.UserChatRegex', 'Console.UpdateAvailableRegex', 'Console.PreConnectRegex', 'Console.ConnectIPRegex', 'Console.MetricsRegex', 'Console.HideFromConsoleRegex', 'Console.SuppressLogAtStart', 'Console.UserActions', 'Limits.SleepMode', 'Limits.SleepOnStart', 'Limits.SleepDelayMinutes', 'Limits.DozeDelay', 'Limits.AutoRetryCount', 'Limits.SleepStartThresholdSeconds']
absentes = [c for c in ATTENDUES if c not in cles]
if absentes:
    soucis.append('clés absentes du .kvp : ' + ', '.join(absentes))
else:
    print('ok   kvp complet                les %d clés Console/Limits sont là' % len(ATTENDUES))
if cles.get('App.ApplicationReadyMode') == 'RegexMatch' and not cles.get('Console.AppReadyRegex'):
    soucis.append('RegexMatch sans AppReadyRegex : l’instance ne serait jamais déclarée prête')
if cles.get('App.HasWriteableConsole') != 'True' or cles.get('App.AdminMethod') != 'STDIO':
    soucis.append('la console d’AMP doit écrire dans le script (HasWriteableConsole=True, AdminMethod=STDIO)')
if cles.get('App.ExitMethod') != 'SIGTERM':
    soucis.append('App.ExitMethod doit être SIGTERM : le script arrête alors la partie proprement')
if cles.get('Meta.URL') != data['manifest.json']['url']:
    soucis.append('Meta.URL et manifest.json ne désignent pas le même dépôt')
if 'python3' not in json.loads(cles.get('Meta.ExtraContainerPackages', '[]')):
    soucis.append('python3 doit être dans Meta.ExtraContainerPackages (script et installation)')
if cles.get('App.ExecutableLinux') != '/usr/bin/python3':
    soucis.append('App.ExecutableLinux doit être /usr/bin/python3')

# ── 3. réglages ↔ modèle ─────────────────────────────────────────────────────
modele = lire(MODELE)
dans_modele = re.findall(r'\{\{([A-Za-z0-9_]+)\}\}', modele)
source = lire(SCRIPT)
params = {}
for c in config:
    p = c.get('ParamFieldName')
    if p in params:
        soucis.append('réglage en double : %s' % p)
    params[p] = c
    if c['FieldName'] != p and c['FieldName'] != '$MaxUsers':
        soucis.append('%s : FieldName et ParamFieldName différents (%s)' % (p, c['FieldName']))
    if c.get('IncludeInCommandLine') is not False:
        soucis.append('%s : IncludeInCommandLine doit être false (tout passe par le fichier ou la ligne du kvp)' % p)
    if c['FieldName'] == '$MaxUsers':
        if p in dans_modele:
            soucis.append('le nombre de joueurs passe par la ligne de commande ({{$MaxUsers}}), pas par le modèle')
        if str(c['DefaultValue']) != cles.get('App.MaxUsers'):
            soucis.append('App.MaxUsers (%s) et la valeur par défaut des joueurs (%s) diffèrent' % (cles.get('App.MaxUsers'), c['DefaultValue']))
        continue
    if p == 'VersionServeur':
        etape = [e for e in updates if e['UpdateSource'] == 'Executable']
        if not etape or '"{{VersionServeur}}"' not in etape[0]['UpdateSourceArgs']:
            soucis.append('VersionServeur doit être passé, entre guillemets, à l’étape d’installation')
        continue
    if p not in dans_modele:
        soucis.append('réglage %s exposé dans AMP mais absent de %s' % (p, MODELE))
    if dans_modele.count(p) > 1:
        soucis.append('{{%s}} écrit deux fois dans le modèle' % p)
    if c['InputType'] == 'number' and not str(c.get('DefaultValue', '')).isdigit():
        soucis.append('%s : valeur par défaut non numérique' % p)
    if c['InputType'] in ('enum', 'checkbox') and str(c.get('DefaultValue')) not in c.get('EnumValues', {}):
        soucis.append('%s : valeur par défaut hors de la liste' % p)
    if c['InputType'] == 'checkbox' and set(c['EnumValues']) != {'True', 'False'}:
        soucis.append('%s : case à cocher sans True/False' % p)
orphelins = set(dans_modele) - set(params)
if orphelins:
    soucis.append('{{...}} sans réglage dans AMP : %s' % ', '.join(sorted(orphelins)))
cles_modele = {}
for l in modele.splitlines():
    if l.startswith('#') or not l.strip():
        continue
    m = re.fullmatch(r'([a-z0-9_]+)=\{\{([A-Za-z0-9_]+)\}\}', l)
    if not m:
        soucis.append('ligne du modèle inattendue (cle={{Reglage}} attendu) : %s' % l)
        continue
    cles_modele[m.group(1)] = m.group(2)
    if "r.get('%s'" % m.group(1) not in source:
        soucis.append('clé %s du modèle jamais lue par %s' % (m.group(1), SCRIPT))
print('ok   correspondance             %d réglages, %d clés dans %s' % (len(params), len(cles_modele), MODELE))
meta = data[NOM + 'metaconfig.json'][0]
racine = cles['App.RootDir'].strip('./').strip('/')
if meta.get('ConfigType') != 'template' or meta.get('ConfigFileTemplate') != racine + '/AMP_reglages.cfg':
    soucis.append('metaconfig : ConfigFileTemplate devrait être %s/AMP_reglages.cfg' % racine)
if meta.get('ConfigFile') != os.path.basename(tk.REGLAGES):
    soucis.append('le fichier rendu par AMP (ConfigFile) n’est pas celui que lit le script')

# ── 4. listes et valeurs par défaut ──────────────────────────────────────────
if set(params['ModeDeJeu']['EnumValues']) != set(tk.MODES):
    soucis.append('modes de jeu différents entre AMP et le script')
if list(params['NiveauCoop']['EnumValues']) != list(tk.NIVEAUX_COOP):
    soucis.append('niveaux de coopération différents entre AMP et le script')
if params['NiveauCoop']['DefaultValue'] != tk.NIVEAUX_COOP[0]:
    soucis.append('niveau de coopération par défaut : le premier de la liste du script')
if params['NomServeur']['DefaultValue'] != tk.NOM_DEFAUT:
    soucis.append('nom du serveur par défaut différent entre AMP et le script')
acc = params['MessageAccueil']['DefaultValue']
if 'TeamKit.fr' not in acc or 'discord.gg/EuAjGMYPHY' not in acc:
    soucis.append('le message d’accueil par défaut doit citer TeamKit.fr et le Discord')
defauts = {p: str(c.get('DefaultValue', '')) for p, c in params.items()}


def rendre(valeurs):
    return re.sub(r'\{\{(\w+)\}\}', lambda m: valeurs.get(m.group(1), ''), modele)


def construire(valeurs, port=43210, joueurs=8):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.cfg', delete=False) as f:
        f.write(rendre(valeurs))
    try:
        r = tk.lire_reglages(f.name)
    finally:
        os.remove(f.name)
    cfg, accueil, avert = tk.construire_config(r, port, joueurs)
    return json.loads(json.dumps(cfg, ensure_ascii=False)), accueil, avert


cfg, accueil, avert = construire(defauts)
attendu = {'party_name': tk.NOM_DEFAUT, 'party_is_public': True, 'port': 43210, 'max_party_size': 9,
           'session_type': 'ffa', 'session_max_players_override': 8, 'admins': [],
           'allow_punch_grab': False, 'legacy_spaz_physics': False, 'enable_default_kick_voting': True,
           'coop_campaign': 'Easy', 'coop_level': 'Onslaught Training', 'teams_series_length': 7,
           'ffa_series_length': 24, 'playlist_shuffle': True, 'auto_balance_teams': True}
for k, v in attendu.items():
    if cfg.get(k) != v:
        soucis.append('valeurs par défaut : %s = %r au lieu de %r' % (k, cfg.get(k), v))
if 'password' in cfg or 'playlist_code' in cfg or 'public_ipv4_address' in cfg or avert or accueil != acc:
    soucis.append('valeurs par défaut : mot de passe, playlist, IPv4 ou avertissement inattendus')
# Les clés écrites doivent exister dans ServerConfig (bacommon/servermanager.py, 1.8.0b18).
SERVERCONFIG = {'party_name', 'party_is_public', 'password', 'authenticate_clients', 'admins',
                'enable_default_kick_voting', 'allow_punch_grab', 'legacy_spaz_physics',
                'public_ipv4_address', 'public_ipv6_address', 'port', 'max_party_size',
                'session_max_players_override', 'session_type', 'playlist_code', 'playlist_inline',
                'playlist_shuffle', 'auto_balance_teams', 'coop_campaign', 'coop_level', 'enable_telnet',
                'teams_series_length', 'ffa_series_length', 'stats_url', 'clean_exit_minutes',
                'unclean_exit_minutes', 'idle_exit_minutes', 'show_tutorial', 'team_names', 'team_colors',
                'enable_queue', 'protocol_version', 'stress_test_players', 'player_rejoin_cooldown',
                'log_levels', 'dont_write_bytecode'}
tout = dict(defauts, MotDePasse='x', CodePlaylist='123', AdresseIPv4='1.2.3.4', Administrateurs='a-x')
inconnues = set(construire(tout)[0]) - SERVERCONFIG
if inconnues:
    soucis.append('clés inconnues de ServerConfig : %s' % ', '.join(sorted(inconnues)))
print('ok   valeurs par défaut         config construite, toutes les clés connues du jeu')

# ── 5. aller-retour et refus ─────────────────────────────────────────────────
ESSAIS = ['avec des espaces', 'Accents éàùç — · « » ñ', 'Guillemets "doubles" et \'simples\'',
          'antislash \\ et \\n', 'diese # pas un commentaire', 'egal = et | barre', 'virgule, point-virgule ;']
n = 0
for p, cle in (('NomServeur', 'party_name'), ('MotDePasse', 'password')):
    for v in ESSAIS:
        n += 1
        cfg = construire(dict(defauts, **{p: v}))[0]
        if cfg.get(cle) != v:
            soucis.append('aller-retour %s : écrit %r, relu %r' % (p, v, cfg.get(cle)))
for v in ESSAIS:
    n += 1
    if construire(dict(defauts, MessageAccueil=v))[1] != v:
        soucis.append('aller-retour MessageAccueil : %r' % v)
n += 3
if construire(dict(defauts, NomServeur=''))[0]['party_name'] != tk.NOM_DEFAUT:
    soucis.append('nom vide : le nom par défaut doit être utilisé')
if 'password' in construire(dict(defauts, MotDePasse='   '))[0]:
    soucis.append('mot de passe fait d’espaces : il ne doit pas être posé')
if construire(dict(defauts, MessageAccueil=''))[1] != '':
    soucis.append('message d’accueil vide : rien ne doit être envoyé')
cfg, _, avert = construire(dict(defauts, Administrateurs=' a-AbC_1, a-xY-2;a-z3  pb-OLD '))
n += 1
if cfg['admins'] != ['a-AbC_1', 'a-xY-2', 'a-z3'] or len(avert) != 1 or 'pb-OLD' not in avert[0]:
    soucis.append('administrateurs : %r / %r' % (cfg['admins'], avert))
cfg = construire(dict(defauts, ModeDeJeu='coop', NiveauCoop='Default|The Last Stand', CodePlaylist='42'), joueurs=4)
n += 1
if (cfg[0]['coop_level'], cfg[0]['coop_campaign']) != ('The Last Stand', 'Default') or 'session_max_players_override' in cfg[0] \
        or 'playlist_code' in cfg[0] or cfg[0]['max_party_size'] != 5:
    soucis.append('mode coopération mal traduit : %r' % (cfg,))
cfg = construire(dict(defauts, ModeDeJeu='teams', CodePlaylist=' 12345 ', AdresseIPv4=' 51.254.47.151 ', ListePublique='False'))[0]
n += 1
if cfg.get('playlist_code') != 12345 or cfg.get('public_ipv4_address') != '51.254.47.151' or cfg['party_is_public'] is not False:
    soucis.append('playlist, IPv4 ou liste publique mal traduits : %r' % cfg)
REFUS = [('ModeDeJeu', 'duel'), ('CodePlaylist', '12a'), ('Administrateurs', 'Kevin'), ('AdresseIPv4', '1.2.3'),
         ('AdresseIPv4', '2001:db8::1'), ('SerieEquipes', '0'), ('PointsPourGagner', '1000'), ('ListePublique', 'peut-être'),
         ('NiveauCoop', 'Easy|Nimporte'), ('MotDePasse', 'x' * 101)]
for p, v in REFUS:
    n += 1
    try:
        construire(dict(defauts, **{p: v}))
        soucis.append('%s = %r aurait dû être refusé' % (p, v))
    except tk.Refus:
        pass
for port, joueurs in ((0, 8), (43210, 0), (43210, 100)):
    n += 1
    try:
        construire(defauts, port, joueurs)
        soucis.append('port %d / joueurs %d aurait dû être refusé' % (port, joueurs))
    except tk.Refus:
        pass
print('ok   aller-retour et refus      %d essais (vide, espaces, accents, ", \\, #, =, |, valeurs fausses)' % n)

# ── 6. fichiers téléchargés à l'Update ───────────────────────────────────────
depot = data['manifest.json']['url'].replace('https://github.com/', '')
fetch = [e for e in updates if e['UpdateSource'] == 'FetchURL']
for e in fetch:
    attendu = 'https://raw.githubusercontent.com/%s/main/scripts/%s' % (depot, e['UpdateSourceArgs'])
    if e['UpdateSourceData'] != attendu:
        soucis.append('URL inattendue pour %s : %s' % (e['UpdateSourceArgs'], e['UpdateSourceData']))
    elif not os.path.isfile(os.path.join(ICI, 'scripts', e['UpdateSourceArgs'])):
        soucis.append('scripts/%s absent du dépôt' % e['UpdateSourceArgs'])
    else:
        print('ok   téléchargé à l’Update      scripts/%s' % e['UpdateSourceArgs'])
if {e['UpdateSourceArgs'] for e in fetch} != {'AMP_reglages.cfg', 'teamkit_bombsquad.py'}:
    soucis.append('l’Update doit déposer AMP_reglages.cfg et teamkit_bombsquad.py')
inst = [e for e in updates if e['UpdateSource'] == 'Executable']
if len(inst) != 1 or updates[-1] is not inst[0] or inst[0]['UpdateSourceData'] != '/usr/bin/python3' \
        or not inst[0]['UpdateSourceArgs'].startswith('-u "{{$FullBaseDir}}teamkit_bombsquad.py" installer '):
    soucis.append('la dernière étape doit être : /usr/bin/python3 -u teamkit_bombsquad.py installer "{{VersionServeur}}"')

# ── 7. le script ─────────────────────────────────────────────────────────────
for nom in (SCRIPT, MODELE):
    if b'\r' in lire(nom, binaire=True):
        soucis.append('%s : fins de ligne Windows (CRLF)' % nom)
if '{{' in source:
    soucis.append('le script contient {{ : AMP pourrait le remplacer')
try:
    py_compile.compile(os.path.join(ICI, SCRIPT), cfile=os.path.join(tempfile.gettempdir(), 'tk_bs_essai.pyc'), doraise=True)
except py_compile.PyCompileError as e:
    soucis.append('le script ne compile pas : %s' % e)
for mineur, (url, somme) in tk.PYTHONS.items():
    if not url.startswith('https://github.com/astral-sh/python-build-standalone/releases/download/') \
            or 'cpython-%s.' % mineur not in url or not re.fullmatch(r'[0-9a-f]{64}', somme) \
            or 'x86_64-unknown-linux-gnu-install_only' not in url:
        soucis.append('Python autonome %s : URL ou somme inattendue' % mineur)
if '3.14' not in tk.PYTHONS:
    soucis.append('le serveur 1.8 demande Python 3.14 : il doit être dans PYTHONS')
# Extrait réel de https://ballistica.net/downloads (10/10/2026, mis en forme).
PAGE = '''<table><tr><th>filename</th><th>size</th></tr>
<tr><td><a href="https://files.ballistica.net/bombsquad/builds/BombSquad_Linux_x86_64_1.8.0b17.tar.gz">BombSquad_Linux_x86_64_1.8.0b17.tar.gz</a></td><td>15.4M</td><td>11h ago</td><td>23047</td><td><code>2ad97728547043850ffe05542bb459f3324ea58b94d655ef53db0fdc337268bc</code></td></tr>
<tr><td><a href="https://files.ballistica.net/bombsquad/builds/BombSquad_Server_Linux_Arm64_1.8.0b17.tar.gz">BombSquad_Server_Linux_Arm64_1.8.0b17.tar.gz</a></td><td>6.2M</td><td>11h ago</td><td>23047</td><td><code>15e421f7e13ccfea4f57c312b75d03234ef1b890014131cbbfdb16b24c2a2d8a</code></td></tr>
<tr><td><a href="https://files.ballistica.net/bombsquad/builds/BombSquad_Server_Linux_x86_64_1.8.0b17.tar.gz">BombSquad_Server_Linux_x86_64_1.8.0b17.tar.gz</a></td><td>6.6M</td><td>11h ago</td><td>23047</td><td><code>d36e72f583df7a3618ea94e9fcd2d5fe9eefdb3fd158e2c735d3bf273f021fe0</code></td></tr>
</table>'''
if tk.paquets_publies(PAGE) != {'1.8.0b17': 'd36e72f583df7a3618ea94e9fcd2d5fe9eefdb3fd158e2c735d3bf273f021fe0'}:
    soucis.append('lecture de la page de téléchargements : %r' % tk.paquets_publies(PAGE))
ordre = ['1.7.63', '1.8.0a100', '1.8.0a116', '1.8.0b9', '1.8.0b17', '1.8.0', '1.8.1', '1.10.0']
if sorted(reversed(ordre), key=tk.cle_version) != ordre:
    soucis.append('classement des versions faux : %r' % sorted(reversed(ordre), key=tk.cle_version))
for v, ok in (('1.8.0b18', True), ('1.8.0', True), ('derniere', False), ('1.8', False), ('1.8.0b18; rm', False)):
    if bool(tk.VERSION.match(v)) != ok:
        soucis.append('motif de version : %r' % v)
print('ok   script                     compile, page de téléchargements lue, versions classées')


class FausseApp:
    def __init__(self):
        self.appels = []

    def __getattr__(self, nom):
        return lambda *a, **k: self.appels.append((nom, a, k))


for ligne, attendu in [
    ('joueurs', [('clientlist', (), {})]),
    ('dire Bonjour à tous, ça va ?', [('cmd', ("import bascenev1; bascenev1.chatmessage('Bonjour à tous, ça va ?', sender_override='TeamKit')",), {})]),
    ("dire l'apostrophe \" et \\", [('cmd', ("import bascenev1; bascenev1.chatmessage('l\\'apostrophe \" et \\\\', sender_override='TeamKit')",), {})]),
    ('annonce Fin dans 5 min', [('screenmessage', ('Fin dans 5 min',), {'color': (1.0, 0.85, 0.2)})]),
    ('expulser 113', [('kick', (113,), {'ban_time': None})]),
    ('KICK 114 10', [('kick', (114,), {'ban_time': 600})]),
    ('expulser 113 0', [('kick', (113,), {'ban_time': 0})]),
    ('expulser Kevin', []),
    ('relancer', [('restart', (), {'immediate': True})]),
    ('py print(1)', [('cmd', ('print(1)',), {})]),
    ('bidule', []),
    ('', []),
]:
    app = FausseApp()
    sortie = io.StringIO()
    vrai, sys.stdout = sys.stdout, sortie
    try:
        tk.traiter_commande(app, ligne)
    finally:
        sys.stdout = vrai
    if app.appels != attendu:
        soucis.append('console %r : %r au lieu de %r' % (ligne, app.appels, attendu))
for code in ("import bascenev1; bascenev1.chatmessage('l\\'apostrophe \" et \\\\', sender_override='TeamKit')",):
    try:
        compile(code, 'console', 'exec')
    except SyntaxError:
        soucis.append('commande dire : code Python invalide')
if tk.nouveaux_messages(['a', 'b', 'c'], ['b', 'c', 'd', 'e']) != ['d', 'e'] or tk.nouveaux_messages([], ['a']) != ['a'] \
        or tk.nouveaux_messages(['a', 'b'], ['a', 'b']) != [] or tk.nouveaux_messages(['x'], ['y']) != ['y']:
    soucis.append('nouveaux_messages : historique du chat mal suivi')
if tk.nettoyer('Server26837632') != 'Server26837632' or tk.nettoyer('  Jean\tLuc\n ') != 'Jean Luc':
    soucis.append('nettoyer : icônes ou blancs non retirés')
print('ok   console                    commandes relayées, chat suivi, noms nettoyés')

# ── 8. regex de console (lignes du 10/10/2026, vrai client 1.8.0b17) ─────────
ESSAIS = [
    ('Console.AppReadyRegex', 'TeamKit : BombSquad pret, partie lancee sur le port 43210 (UDP).', {}),
    ('Console.AppReadyRegex', tk.ligne_pret(43211), {}),
    ('Console.UserJoinRegex', 'TeamKit : b4945ad5c645 a rejoint le serveur (client 113).', {'username': 'b4945ad5c645'}),
    ('Console.UserJoinRegex', tk.ligne_arrivee('Jean (le) Pro', 7), {'username': 'Jean (le) Pro'}),
    ('Console.UserJoinRegex', tk.ligne_arrivee(tk.nettoyer('Élodie ★'), 120), {'username': 'Élodie ★'}),
    ('Console.UserLeaveRegex', 'TeamKit : b4945ad5c645 a quitte le serveur (client 113).', {'username': 'b4945ad5c645'}),
    ('Console.UserLeaveRegex', tk.ligne_depart('Jean (le) Pro', 7), {'username': 'Jean (le) Pro'}),
    ('Console.UserChatRegex', 'TeamKit : [chat] b4945ad5c645: salut du client, ça va ?', {'username': 'b4945ad5c645', 'message': 'salut du client, ça va ?'}),
    ('Console.UserChatRegex', tk.ligne_chat('Kevin: a: b'), {'username': 'Kevin', 'message': 'a: b'}),
]
for cle, ligne, attendu in ESSAIS:
    m = py(cles.get(cle) or '^$').search(ligne)
    if not m or any(m.group(k) != v for k, v in attendu.items()):
        soucis.append('%s ne reconnaît pas : %r' % (cle, ligne))
PIEGES = [
    ('Console.AppReadyRegex', '0.109 INFO ba.app: BombSquad Headless 1.8.0b18 build 23048 starting...'),
    ('Console.AppReadyRegex', 'Launching server subprocess...'),
    ('Console.UserJoinRegex', 'TeamKit : b4945ad5c645 a quitte le serveur (client 113).'),
    ('Console.UserJoinRegex', 'TeamKit : BombSquad 1.8.0b18, Python 3.14.8, port 43210/UDP, 8 joueurs, mode teams, hors liste publique.'),
    ('Console.UserJoinRegex', 'TeamKit : [chat] Kevin: TeamKit : X a rejoint le serveur (client 1).'),
    ('Console.UserLeaveRegex', 'TeamKit : b4945ad5c645 a rejoint le serveur (client 113).'),
    ('Console.UserLeaveRegex', 'Server subprocess exited with code 0.'),
    ('Console.UserChatRegex', 'TeamKit : client 113 expulse.'),
    ('Console.UserChatRegex', 'Client ID  Account Name     Players'),
]
for cle, ligne in PIEGES:
    if py(cles[cle]).search(ligne):
        soucis.append('%s attrape une ligne qui n’est pas pour lui : %r' % (cle, ligne))
print('ok   regex de console           %d lignes réelles ou du script, %d pièges' % (len(ESSAIS), len(PIEGES)))

print()
if soucis:
    print('%d problème(s) :' % len(soucis))
    print('\n'.join('  NON  ' + s for s in soucis))
    sys.exit(1)
print('Tout est bon.')
