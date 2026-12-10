#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# teamkit_bombsquad.py - pose par le template AMP TeamKit (recree a chaque Update).
#
#   python3 teamkit_bombsquad.py installer <version|derniere>    etape de l'Update
#   python3 teamkit_bombsquad.py lancer port=43210 joueurs=8      demarrage (ligne d'AMP)
#
# Le serveur officiel de BombSquad (paquet « BombSquad_Server_Linux_x86_64 » de
# ballistica.net) = un script Python, bombsquad_server, qui pilote un binaire sans
# affichage, dist/bombsquad_headless. Depuis la 1.8.0, les deux veulent Python 3.14,
# absent de Debian 13 : l'installation pose alors un Python 3.14 autonome
# (python-build-standalone d'Astral, version figee et somme SHA-256 verifiee).
#
# Au demarrage, ce script :
#  1. lit reglages-amp.cfg (ecrit par AMP), controle chaque valeur, y ajoute
#     perso.toml, et ecrit config-teamkit.json pour bombsquad_server ;
#  2. charge bombsquad_server et le fait tourner sans son interpreteur interactif ;
#  3. relaie la console d'AMP en commandes simples (dire, joueurs, expulser...) ;
#  4. fait tourner dans le binaire du jeu (--exec) un petit suivi qui ecrit la ligne
#     « pret », les arrivees et departs de joueurs, le chat, et envoie le message
#     d'accueil : le jeu n'ecrit rien de tout cela de lui-meme ;
#  5. a l'arret demande par AMP (SIGTERM), previent les joueurs et arrete proprement.
# Aucune valeur n'est jamais passee par un shell.
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import urllib.request

ICI = os.path.dirname(os.path.abspath(__file__))
SERVEUR = os.path.join(ICI, 'serveur')            # paquet serveur extrait
PYTHON_DIR = os.path.join(ICI, 'python')          # Python autonome, si besoin
DONNEES = os.path.join(ICI, 'donnees')            # --root : compte du serveur, caches
BA_ROOT = os.path.join(DONNEES, 'ba_root')
INSTALLE = os.path.join(ICI, 'installe.json')     # ce qui est installe (ecrit ici)
REGLAGES = os.path.join(ICI, 'reglages-amp.cfg')  # rendu par AMP depuis AMP_reglages.cfg
PERSO = os.path.join(ICI, 'perso.toml')           # reglages en plus, jamais ecrase
CONFIG = os.path.join(ICI, 'config-teamkit.json') # lu par bombsquad_server

PAGE_TELECHARGEMENTS = 'https://ballistica.net/downloads'
BUILDS = 'https://files.ballistica.net/bombsquad/builds/'
PAQUET = 'BombSquad_Server_Linux_x86_64_%s.tar.gz'
VERSION = re.compile(r'^\d+\.\d+\.\d+(?:[ab]\d+)?$')

# Python autonome par version mineure demandee par le paquet serveur.
# python-build-standalone (https://github.com/astral-sh/python-build-standalone),
# release 20261009 ; somme lue dans le fichier SHA256SUMS de cette release.
PYTHONS = {
    '3.14': (
        'https://github.com/astral-sh/python-build-standalone/releases/download/20261009/'
        'cpython-3.14.8%2B20261009-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz',
        'ddc902fd26460f728758c67d80417c1031edf97589f1f162c4ba3aa158a35998',
    ),
}

NOM_DEFAUT = 'TeamKit.fr - Serveur francophone gratuit'
NOM_CHAT = 'TeamKit'   # signature des messages du serveur dans le chat
MODES = ('ffa', 'teams', 'coop')
# Niveaux en cooperation : « campagne|niveau », noms relevés dans bascenev1/_campaign.py (1.8.0).
NIVEAUX_COOP = (
    'Easy|Onslaught Training', 'Easy|Rookie Onslaught', 'Default|Rookie Onslaught',
    'Default|Pro Onslaught', 'Default|Uber Onslaught', 'Default|Rookie Football',
    'Default|Pro Football', 'Default|Uber Football', 'Default|Pro Runaround',
    'Default|Uber Runaround', 'Default|The Last Stand', 'Challenges|Infinite Onslaught',
    'Challenges|Infinite Runaround', 'Challenges|Meteor Shower', 'Challenges|Epic Meteor Shower',
    'Challenges|Target Practice', 'Challenges|Easter Egg Hunt', 'Challenges|Race',
    'Challenges|Pro Race', 'Challenges|Lake Frigid Race',
)
ID_COMPTE = re.compile(r'^a-[A-Za-z0-9_-]{1,64}$')


def dire(texte):
    sys.stdout.write(texte + '\n')
    sys.stdout.flush()


class Refus(Exception):
    """Reglage invalide : le message est affiche tel quel dans la console d'AMP."""


# ── Lignes ecrites pour AMP (regex Console.* du .kvp ; verifier.py les essaie) ──
def ligne_pret(port):
    return 'TeamKit : BombSquad pret, partie lancee sur le port %d (UDP).' % port


def ligne_arrivee(nom, client):
    return 'TeamKit : %s a rejoint le serveur (client %d).' % (nom, client)


def ligne_depart(nom, client):
    return 'TeamKit : %s a quitte le serveur (client %d).' % (nom, client)


def ligne_chat(message):
    return 'TeamKit : [chat] %s' % message


def nettoyer(texte, longueur=60):
    """Nom affichable dans AMP : sans caracteres de controle ni icones du jeu
    (BombSquad met des glyphes de la zone privee Unicode devant les pseudos)."""
    sortie = ''.join(' ' if c.isspace() else c for c in str(texte)
                     if c.isspace() or (c.isprintable() and not 0xE000 <= ord(c) <= 0xF8FF))
    sortie = ' '.join(sortie.split())
    return sortie[:longueur]


# ── Reglages ─────────────────────────────────────────────────────────────────
def lire_reglages(chemin=REGLAGES):
    """reglages-amp.cfg : une ligne cle=valeur, valeur brute ecrite par AMP jusqu'au bout."""
    v = {}
    with open(chemin, encoding='utf-8', errors='replace') as f:
        for ligne in f:
            ligne = ligne.rstrip('\r\n')
            if not ligne or ligne.startswith('#') or '=' not in ligne:
                continue
            cle, val = ligne.split('=', 1)
            v[cle.strip()] = val
    return v


def booleen(val, nom, defaut):
    t = (val or '').strip().lower()
    if not t:
        return defaut
    if t in ('true', 'oui', '1', 'yes', 'vrai'):
        return True
    if t in ('false', 'non', '0', 'no', 'faux'):
        return False
    raise Refus('%s : « %s » n\'est ni oui ni non.' % (nom, val))


def entier(val, nom, mini, maxi, defaut):
    t = (val or '').strip()
    if not t:
        return defaut
    if not re.fullmatch(r'\d{1,6}', t) or not mini <= int(t) <= maxi:
        raise Refus('%s : « %s » n\'est pas un nombre entre %d et %d.' % (nom, val, mini, maxi))
    return int(t)


def construire_config(r, port, joueurs):
    """Reglages AMP -> dictionnaire ServerConfig de bombsquad_server. Leve Refus."""
    if not 1 <= port <= 65535:
        raise Refus('port invalide : %r.' % port)
    if not 1 <= joueurs <= 99:
        raise Refus('nombre de joueurs invalide : %r (1 a 99).' % joueurs)
    avert = []
    nom = r.get('nom', '').strip() or NOM_DEFAUT
    mode = (r.get('mode', '').strip() or 'ffa').lower()
    if mode not in MODES:
        raise Refus('mode de jeu « %s » inconnu.' % mode)
    c = {
        'party_name': nom,
        'party_is_public': booleen(r.get('public'), 'Serveur public', True),
        'port': port,
        # max_party_size compte les appareils ET le serveur lui-meme.
        'max_party_size': joueurs + 1,
        'session_type': mode,
        'playlist_shuffle': booleen(r.get('melange'), 'Ordre aleatoire', True),
        'auto_balance_teams': booleen(r.get('equilibrage'), 'Equilibrage des equipes', True),
        'teams_series_length': entier(r.get('serie_equipes'), 'Serie en equipes', 1, 99, 7),
        'ffa_series_length': entier(r.get('serie_ffa'), 'Points pour gagner', 1, 999, 24),
        'enable_default_kick_voting': booleen(r.get('vote_exclusion'), 'Vote d\'exclusion', True),
        'allow_punch_grab': booleen(r.get('coup_saisie'), 'Coup de poing pendant une saisie', False),
        'legacy_spaz_physics': booleen(r.get('ancienne_physique'), 'Ancienne physique', False),
    }
    if len(nom) > 40:
        avert.append('le nom du serveur fait %d caracteres : il sera coupe dans la liste du jeu au-dela d\'une quarantaine.' % len(nom))
    if mode != 'coop':
        c['session_max_players_override'] = joueurs
    mdp = r.get('motdepasse', '')
    if mdp.strip():
        if len(mdp) > 100:
            raise Refus('mot de passe : 100 caracteres au plus.')
        c['password'] = mdp
    plist = r.get('playlist', '').strip()
    if plist:
        if mode == 'coop':
            avert.append('code de playlist ignore en cooperation.')
        elif not re.fullmatch(r'\d{1,12}', plist):
            raise Refus('code de playlist « %s » : des chiffres seulement (le code donne par le bouton Share de l\'editeur de playlists du jeu).' % plist)
        else:
            c['playlist_code'] = int(plist)
    coop = r.get('coop', '').strip() or NIVEAUX_COOP[0]
    if coop not in NIVEAUX_COOP:
        raise Refus('niveau en cooperation « %s » inconnu.' % coop)
    c['coop_campaign'], c['coop_level'] = coop.split('|', 1)
    admins = []
    for morceau in re.split(r'[\s,;]+', r.get('admins', '').strip()):
        if not morceau:
            continue
        if ID_COMPTE.match(morceau):
            admins.append(morceau)
        elif morceau.startswith('pb-'):
            avert.append('administrateur %s ignore : c\'est un ancien identifiant (V1). Depuis la 1.8, il faut l\'identifiant a-... (bouton Manage Account du jeu).' % morceau)
        else:
            raise Refus('administrateur « %s » : un identifiant de compte commence par a- (bouton Manage Account, dans la fenetre du compte du jeu).' % morceau)
    c['admins'] = admins
    ipv4 = r.get('ipv4', '').strip()
    if ipv4:
        try:
            adr = ipaddress.IPv4Address(ipv4)
        except ValueError:
            raise Refus('adresse IPv4 publique « %s » invalide (exemple : 203.0.113.10).' % ipv4)
        c['public_ipv4_address'] = str(adr)
    accueil = r.get('accueil', '').strip()
    return c, accueil, avert


def lire_perso(chemin=PERSO):
    """perso.toml : reglages bombsquad_server en plus (format du config.toml officiel)."""
    if not os.path.isfile(chemin):
        return {}
    import tomllib
    try:
        with open(chemin, 'rb') as f:
            return tomllib.load(f)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise Refus('perso.toml illisible : %s' % exc)


PERSO_MODELE = '''# perso.toml - reglages en plus pour bombsquad_server, format TOML.
# Lu a chaque demarrage, APRES les reglages d'AMP (il les remplace s'il donne la meme cle).
# Le template ne l'ecrase jamais. Liste des cles : config.toml dans le dossier serveur/.
# Exemples (enlever le # pour activer) :
#team_names = ["Bleus", "Rouges"]
#idle_exit_minutes = 30
#player_rejoin_cooldown = 10.0
#protocol_version = 53
'''


# ── Installation (etape de l'Update, Python du systeme) ──────────────────────
def telecharger(url, cible, somme=None):
    dire('Telechargement de %s' % url)
    req = urllib.request.Request(url, headers={'User-Agent': 'TeamKit-AMP/1.0'})
    h = hashlib.sha256()
    with urllib.request.urlopen(req, timeout=120) as rep, open(cible, 'wb') as f:
        while True:
            bloc = rep.read(1 << 16)
            if not bloc:
                break
            h.update(bloc)
            f.write(bloc)
    if somme and h.hexdigest() != somme:
        os.remove(cible)
        raise Refus('somme SHA-256 differente pour %s (attendu %s, recu %s) : fichier rejete.' % (url, somme, h.hexdigest()))
    if somme:
        dire('Somme SHA-256 verifiee.')


def lire_page(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'TeamKit-AMP/1.0'})
    with urllib.request.urlopen(req, timeout=60) as rep:
        return rep.read().decode('utf-8', 'replace')


def paquets_publies(html):
    """Page ballistica.net/downloads -> {version: sha256 ou None} des paquets serveur Linux x86_64."""
    sortie = {}
    for ligne in re.findall(r'<tr.*?</tr>', html, re.S | re.I):
        m = re.search(r'BombSquad_Server_Linux_x86_64_([0-9][0-9A-Za-z.]*)\.tar\.gz', ligne)
        if not m:
            continue
        s = re.search(r'\b([0-9a-f]{64})\b', ligne)
        sortie[m.group(1)] = s.group(1) if s else None
    return sortie


def python_requis(dossier):
    """Version mineure de Python demandee par le script bombsquad_server (ligne #!)."""
    with open(os.path.join(dossier, 'bombsquad_server'), encoding='utf-8', errors='replace') as f:
        m = re.search(r'python(3\.\d+)', f.readline())
    if not m:
        raise Refus('ligne #! de bombsquad_server illisible : version de Python inconnue.')
    return m.group(1)


def bibliotheques_manquantes(binaire, libs):
    env = dict(os.environ)
    if libs:
        env['LD_LIBRARY_PATH'] = libs
    r = subprocess.run(['ldd', binaire], capture_output=True, text=True, env=env)
    return [l.strip() for l in r.stdout.splitlines() if 'not found' in l]


def installer(version):
    os.makedirs(BA_ROOT, exist_ok=True)
    voulue = (version or '').strip().lower() or 'derniere'
    if voulue in ('dernière', 'latest'):
        voulue = 'derniere'
    if voulue != 'derniere' and not VERSION.match(voulue):
        raise Refus('version du serveur « %s » : « derniere » ou un numero comme 1.8.0 ou 1.8.0b17.' % version)
    try:
        publies = paquets_publies(lire_page(PAGE_TELECHARGEMENTS))
    except Exception as exc:
        dire('ATTENTION : page %s illisible (%s).' % (PAGE_TELECHARGEMENTS, exc))
        publies = {}
    if voulue == 'derniere':
        if not publies:
            raise Refus('aucun paquet serveur Linux trouve sur %s : relance la mise a jour (Update) plus tard, ou donne un numero de version.' % PAGE_TELECHARGEMENTS)
        voulue = sorted(publies, key=cle_version)[-1]
    somme = publies.get(voulue)
    deja = lire_installe()
    if deja.get('version') == voulue and os.path.isfile(os.path.join(SERVEUR, 'bombsquad_server')) \
            and os.path.isfile(deja.get('python', '')):
        dire('BombSquad %s deja installe : rien a telecharger.' % voulue)
    else:
        installer_paquet(voulue, somme)
    py_mineur = python_requis(SERVEUR)
    python, libs = installer_python(py_mineur)
    binaire = os.path.join(SERVEUR, 'dist', 'bombsquad_headless')
    manque = bibliotheques_manquantes(binaire, libs)
    if manque:
        raise Refus('bibliotheques manquantes pour bombsquad_headless : %s' % ', '.join(manque))
    v = subprocess.run([python, '--version'], capture_output=True, text=True).stdout.strip()
    with open(INSTALLE, 'w', encoding='utf-8') as f:
        json.dump({'version': voulue, 'python': python, 'libs': libs}, f, indent=1)
    if not os.path.exists(PERSO):
        with open(PERSO, 'w', encoding='utf-8') as f:
            f.write(PERSO_MODELE)
    dire('BombSquad %s installe (serveur/), %s, bibliotheques toutes presentes.' % (voulue, v))


def cle_version(v):
    m = re.match(r'^(\d+)\.(\d+)\.(\d+)(?:([ab])(\d+))?$', v)
    if not m:
        return (0, 0, 0, 0, 0)
    rang = {'a': 0, 'b': 1, None: 2}[m.group(4)]
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), rang, int(m.group(5) or 0))


def lire_installe():
    try:
        with open(INSTALLE, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def extraire(archive, cible):
    with tarfile.open(archive) as t:
        t.extractall(cible, filter='data')


def installer_paquet(version, somme):
    nom = PAQUET % version
    archive = os.path.join(ICI, nom + '.part')
    for base in (BUILDS, BUILDS + 'old/'):
        try:
            telecharger(base + nom, archive, somme)
            break
        except Refus:
            raise
        except Exception as exc:
            dire('  pas a %s (%s)' % (base, exc))
    else:
        raise Refus('paquet %s introuvable sur files.ballistica.net (version mal ecrite ?).' % nom)
    if not somme:
        dire('ATTENTION : pas de somme SHA-256 publiee pour %s (elle n\'est affichee que pour la derniere version).' % version)
    tmp = os.path.join(ICI, 'serveur.nouveau')
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    extraire(archive, tmp)
    os.remove(archive)
    racine = os.path.join(tmp, nom[:-len('.tar.gz')])
    if not os.path.isfile(os.path.join(racine, 'bombsquad_server')):
        raise Refus('archive inattendue : pas de bombsquad_server dans %s.' % nom)
    ancien = os.path.join(ICI, 'serveur.ancien')
    shutil.rmtree(ancien, ignore_errors=True)
    if os.path.isdir(SERVEUR):
        os.rename(SERVEUR, ancien)
    os.rename(racine, SERVEUR)
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(ancien, ignore_errors=True)
    dire('Paquet serveur %s extrait dans serveur/.' % version)


def installer_python(mineur):
    """Renvoie (chemin de python3.X, dossier de libpython a ajouter ou '')."""
    binaire = os.path.join(SERVEUR, 'dist', 'bombsquad_headless')
    systeme = shutil.which('python' + mineur)
    if systeme and not bibliotheques_manquantes(binaire, ''):
        dire('Python %s du systeme utilise (%s).' % (mineur, systeme))
        return systeme, ''
    autonome = os.path.join(PYTHON_DIR, 'bin', 'python' + mineur)
    libs = os.path.join(PYTHON_DIR, 'lib')
    if mineur not in PYTHONS:
        raise Refus('le paquet serveur demande Python %s, absent du systeme, et le script ne sait pas encore l\'installer : mettre le script a jour (PYTHONS dans teamkit_bombsquad.py).' % mineur)
    url, somme = PYTHONS[mineur]
    marque = os.path.join(PYTHON_DIR, 'teamkit-source.txt')
    try:
        with open(marque, encoding='utf-8') as f:
            deja = f.read().strip() == url
    except OSError:
        deja = False
    if deja and os.path.isfile(autonome):
        dire('Python %s autonome deja installe (python/).' % mineur)
        return autonome, libs
    archive = os.path.join(ICI, 'python.tar.gz.part')
    telecharger(url, archive, somme)
    tmp = os.path.join(ICI, 'python.nouveau')
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    extraire(archive, tmp)
    os.remove(archive)
    shutil.rmtree(PYTHON_DIR, ignore_errors=True)
    os.rename(os.path.join(tmp, 'python'), PYTHON_DIR)
    shutil.rmtree(tmp, ignore_errors=True)
    with open(marque, 'w', encoding='utf-8') as f:
        f.write(url + '\n')
    dire('Python %s autonome installe dans python/ (python-build-standalone).' % mineur)
    return autonome, libs


# ── Suivi dans le binaire du jeu (appele par --exec, tourne dans bombsquad_headless) ──
_SUIVI = {}


def suivi_demarrer(port, accueil):
    import babase
    _SUIVI['etat'] = {'port': port, 'accueil': accueil, 'pret': False, 'clients': {},
                      'chat': None, 'erreurs': 0}
    with babase.ContextRef.empty():
        _SUIVI['minuteur'] = babase.AppTimer(1.0, _suivi_tic, repeat=True)


def _suivi_tic():
    st = _SUIVI.get('etat')
    if st is None:
        return
    try:
        import bascenev1
        if not st['pret']:
            if bascenev1.get_foreground_host_session() is None:
                return
            st['pret'] = True
            print(ligne_pret(st['port']), flush=True)
        _suivi_joueurs(st, bascenev1)
        _suivi_chat(st, bascenev1)
    except Exception as exc:  # le suivi ne doit jamais gener la partie
        st['erreurs'] += 1
        if st['erreurs'] <= 3:
            print('TeamKit : suivi des joueurs en erreur (%s: %s).' % (type(exc).__name__, exc), flush=True)


def _suivi_joueurs(st, bs):
    vus = {}
    for c in bs.get_game_roster():
        cid = c.get('client_id')
        if cid is None:
            continue
        nom = ''
        try:
            nom = json.loads(c.get('spec_string') or '{}').get('n', '')
        except ValueError:
            pass
        nom = nettoyer(nom) or nettoyer(c.get('display_string', '')) or 'joueur'
        if cid == -1:
            st['hote'] = nom  # le serveur lui-meme (compte « ServerNNNN »)
            continue
        vus[cid] = nom
    for cid, nom in vus.items():
        if cid not in st['clients']:
            print(ligne_arrivee(nom, cid), flush=True)
            if st['accueil']:
                import babase
                babase.apptimer(2.0, lambda cid=cid: _accueillir(st, cid))
    for cid, nom in st['clients'].items():
        if cid not in vus:
            print(ligne_depart(nom, cid), flush=True)
    st['clients'] = vus


def _accueillir(st, cid):
    import bascenev1
    try:
        bascenev1.broadcastmessage(st['accueil'], color=(1.0, 0.85, 0.2), clients=[cid], transient=True)
        bascenev1.chatmessage(st['accueil'], clients=[cid], sender_override=NOM_CHAT)
    except Exception:
        pass  # le joueur est deja reparti


def _suivi_chat(st, bs):
    msgs = [str(m) for m in bs.get_chat_messages()]
    avant = st['chat']
    st['chat'] = msgs
    if avant is None:
        return  # premier passage : l'historique deja la n'est pas reecrit
    for m in nouveaux_messages(avant, msgs):
        m = nettoyer(m, 300)
        # Les messages du serveur lui-meme (console d'AMP) ne sont pas ceux d'un joueur.
        if m.startswith(NOM_CHAT + ': ') or (st.get('hote') and m.startswith(st['hote'] + ': ')):
            continue
        print(ligne_chat(m), flush=True)


def nouveaux_messages(avant, apres):
    """Messages de « apres » qui n'etaient pas dans « avant » (liste glissante du jeu)."""
    for k in range(min(len(avant), len(apres)), -1, -1):
        if k == 0 or avant[-k:] == apres[:k]:
            return apres[k:]
    return apres


# ── Demarrage (Python du jeu) ────────────────────────────────────────────────
AIDE = '''Commandes de la console (TeamKit) :
  joueurs                      liste des joueurs connectes, avec leur numero de client
  dire <texte>                 message dans le chat de la partie
  annonce <texte>              grand message a l'ecran de tous les joueurs
  expulser <client> [minutes]  expulse un joueur (5 minutes de bannissement par defaut, 0 = aucun)
  relancer                     relance la partie tout de suite (les joueurs sont deconnectes)
  py <code>                    code Python execute dans le serveur (pour les connaisseurs)'''


def traiter_commande(app, ligne):
    ligne = ligne.strip()
    if not ligne:
        return
    mot, _, reste = ligne.partition(' ')
    mot = mot.lower()
    reste = reste.strip()
    if mot in ('aide', 'help', '?'):
        dire(AIDE)
    elif mot in ('joueurs', 'list', 'liste'):
        app.clientlist()
    elif mot in ('dire', 'say', 'chat') and reste:
        # Signe « TeamKit » plutot que du nom du compte du serveur (« Server12345678 »).
        app.cmd('import bascenev1; bascenev1.chatmessage(%r, sender_override=%r)' % (reste, NOM_CHAT))
    elif mot in ('annonce', 'annoncer') and reste:
        app.screenmessage(reste, color=(1.0, 0.85, 0.2))
    elif mot in ('expulser', 'kick') and reste:
        morceaux = reste.split()
        if not re.fullmatch(r'-?\d+', morceaux[0]) or (len(morceaux) > 1 and not morceaux[1].isdigit()):
            dire('TeamKit : usage : expulser <numero de client> [minutes]. Le numero est donne par « joueurs ».')
            return
        duree = int(morceaux[1]) * 60 if len(morceaux) > 1 else None
        app.kick(int(morceaux[0]), ban_time=duree)
        dire('TeamKit : client %s expulse.' % morceaux[0])
    elif mot in ('relancer', 'restart'):
        app.restart(immediate=True)
    elif mot == 'py' and reste:
        app.cmd(reste)
    else:
        dire('TeamKit : commande inconnue. Tape « aide » pour la liste.')


def charger_gestionnaire():
    """Charge le script bombsquad_server comme un module (sans lancer son main)."""
    import importlib.util
    import types
    chemin = os.path.join(SERVEUR, 'bombsquad_server')
    from importlib.machinery import SourceFileLoader
    chargeur = SourceFileLoader('bombsquad_server', chemin)
    spec = importlib.util.spec_from_loader('bombsquad_server', chargeur)
    module = importlib.util.module_from_spec(spec)
    chargeur.exec_module(module)
    # Si ce script est tue net (SIGKILL d'AMP apres le delai d'arret), le binaire du jeu
    # recoit SIGTERM au lieu de rester orphelin sur le port UDP (le prochain demarrage
    # finirait sinon en « Unable to bind to requested udp port »).
    import ctypes
    import signal
    try:
        libc = ctypes.CDLL('libc.so.6', use_errno=True)
    except OSError:
        return module

    def orphelin():
        libc.prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG

    class Popen(subprocess.Popen):
        def __init__(self, *a, **k):
            k.setdefault('preexec_fn', orphelin)
            super().__init__(*a, **k)

    module.subprocess = types.SimpleNamespace(**dict(vars(subprocess), Popen=Popen))
    return module


def lancer(args):
    v = {}
    for a in args:
        if '=' not in a:
            raise Refus('argument inattendu : %s' % a)
        cle, val = a.split('=', 1)
        v[cle] = val
    inst = lire_installe()
    python = inst.get('python', '')
    if not os.path.isfile(os.path.join(SERVEUR, 'bombsquad_server')) or not os.path.isfile(python):
        raise Refus('BombSquad n\'est pas installe : lance la mise a jour (Update) ou reinstalle le serveur depuis le panel.')
    libs = inst.get('libs', '')
    # Le gestionnaire du jeu doit tourner avec SON Python (3.14 pour la 1.8) : on se relance avec.
    if os.path.realpath(sys.executable) != os.path.realpath(python) and not os.environ.get('TK_BOMBSQUAD_RELANCE'):
        env = dict(os.environ, TK_BOMBSQUAD_RELANCE='1')
        if libs:
            env['LD_LIBRARY_PATH'] = libs + (':' + env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
        os.execve(python, [python, '-u', '-O', '-B', os.path.abspath(__file__), 'lancer'] + list(args), env)
    try:
        port = int(v.get('port', ''))
        joueurs = int(v.get('joueurs', '') or 8)
    except ValueError:
        raise Refus('port ou nombre de joueurs illisible dans la ligne de commande : %r.' % args)
    if not os.path.isfile(REGLAGES):
        raise Refus('reglages-amp.cfg absent : le panel l\'ecrit au demarrage (lance la mise a jour, ou reinstalle le serveur).')
    config, accueil, avert = construire_config(lire_reglages(), port, joueurs)
    perso = lire_perso()
    if perso:
        dire('TeamKit : perso.toml ajoute %d reglage(s) : %s.' % (len(perso), ', '.join(sorted(perso))))
        config.update(perso)
    for a in avert:
        dire('TeamKit : ATTENTION, ' + a)
    with open(CONFIG, 'w', encoding='utf-8') as f:
        json.dump(config, f, ensure_ascii=False, indent=1)
    os.makedirs(BA_ROOT, exist_ok=True)
    os.environ['EFRO_TERMCOLORS'] = '0'   # pas de codes couleur dans la console d'AMP
    module = charger_gestionnaire()
    source = open(os.path.join(SERVEUR, 'bombsquad_server'), encoding='utf-8', errors='replace').read()
    argv = [os.path.join(SERVEUR, 'bombsquad_server'), '--noninteractive', '--config', CONFIG, '--root', BA_ROOT]
    if "'--exec'" in source:
        code = ('import sys; sys.dont_write_bytecode = True; sys.path.insert(0, %r); '
                'import teamkit_bombsquad as tk; tk.suivi_demarrer(%d, %r)' % (ICI, port, accueil))
        argv += ['--exec', code]
    else:
        dire('TeamKit : ATTENTION, ce bombsquad_server ne connait pas --exec : pas de ligne « pret » ni de liste des joueurs.')
    sys.argv = argv
    base = module.ServerManagerApp

    class Gestionnaire(base):
        _tk_arret = False

        def _handle_term_signal(self, sig, frame):
            if not self._tk_arret:
                self._tk_arret = True
                dire('TeamKit : arret demande par le panel, fermeture propre de la partie.')
                try:
                    self.shutdown(immediate=True)
                    fin = time.time() + 6
                    while time.time() < fin and getattr(self, '_subprocess', None) is not None:
                        time.sleep(0.2)
                except Exception:
                    pass
            sys.exit(0)

    app = Gestionnaire()

    def relayer_console():
        for brut in sys.stdin:
            try:
                traiter_commande(app, brut)
            except Exception as exc:
                dire('TeamKit : commande refusee (%s).' % exc)

    threading.Thread(target=relayer_console, daemon=True).start()
    dire('TeamKit : BombSquad %s, Python %s, port %d/UDP, %d joueurs, mode %s, %s.' % (
        inst.get('version', '?'), sys.version.split()[0], port, joueurs, config['session_type'],
        'liste publique' if config['party_is_public'] else 'hors liste publique'))
    app.run()


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ('installer', 'lancer'):
        dire('usage : teamkit_bombsquad.py installer <version> | lancer port=... joueurs=...')
        return 2
    try:
        if sys.argv[1] == 'installer':
            installer(sys.argv[2] if len(sys.argv) > 2 else 'derniere')
        else:
            lancer(sys.argv[2:])
    except Refus as exc:
        dire('TeamKit : ERREUR, %s' % exc)
        if sys.argv[1] == 'lancer':
            dire("TeamKit : corrige ce reglage dans les reglages du serveur, dans le panel (ou dans perso.toml), puis relance.")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
