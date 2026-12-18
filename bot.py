import json
import os
import sys
import unicodedata
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

URL = "https://www.admissionfp.com/programmes-et-formations/dep/5295/groupes"
MES_ECOLES = [
    "École des métiers de la construction de Montréal",
    "CFP Pierre-Dupuy",
    "CFP Le Chantier",
]
STATUT_PLEIN = "cours complet"
HEURE_HEARTBEAT_UTC = 17  # 12h ou 13h a Montreal selon l'heure d'ete
FICHIER_ETAT = os.environ.get("FICHIER_ETAT", "etat/etat.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (bot-admission-fp; surveillance perso)"}


def normaliser(texte):
    """Minuscules, sans accents, espaces (et insecables) compresses."""
    texte = unicodedata.normalize("NFKD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " ".join(texte.lower().split())


MES_ECOLES_NORM = [normaliser(e) for e in MES_ECOLES]


def quelle_ecole(nom):
    """Retourne le nom de MES_ECOLES qui correspond, ou None."""
    n = normaliser(nom)
    if len(n) < 8:
        return None
    for ecole, e in zip(MES_ECOLES, MES_ECOLES_NORM):
        if e in n or n in e:
            return ecole
    return None


def charger_etat():
    try:
        with open(FICHIER_ETAT, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def sauver_etat(etat):
    os.makedirs(os.path.dirname(FICHIER_ETAT) or ".", exist_ok=True)
    with open(FICHIER_ETAT, "w", encoding="utf-8") as f:
        json.dump(etat, f, ensure_ascii=False, indent=2)


def envoyer(message, priorite="urgent"):
    print("NOTIF:", message)
    canal = os.environ.get("NTFY_CANAL")
    if not canal:
        print("NTFY_CANAL absent, notif pas envoyee (mode test)")
        return
    r = requests.post(
        f"https://ntfy.sh/{canal}",
        data=message.encode("utf-8"),
        headers={"Priority": priorite},
        timeout=30,
    )
    # Si ntfy plante, on fait echouer le job: GitHub t'envoie un courriel.
    r.raise_for_status()


def parser_groupes(html):
    """Retourne (nb_lignes, liste de dicts ecole/groupe/statut/horaire)."""
    soup = BeautifulSoup(html, "html.parser")
    lignes = soup.select("table.tblLstOffres tbody tr")
    groupes = []
    ecole_actuelle = ""
    for ligne in lignes:
        cases = [c.get_text(" ", strip=True) for c in ligne.find_all("td")]
        if len(cases) >= 4:
            if cases[0]:
                ecole_actuelle = cases[0]
            groupe, statut, horaire = cases[1], cases[2], cases[3]
            debut = cases[4] if len(cases) > 4 else ""
        elif len(cases) == 3 and ecole_actuelle:
            # Cas rowspan: la case ecole n'est pas repetee sur les lignes suivantes
            groupe, statut, horaire = cases
            debut = ""
        else:
            continue
        groupes.append(
            {"ecole": ecole_actuelle, "groupe": groupe, "statut": statut, "horaire": horaire, "debut": debut}
        )
    return len(lignes), groupes


def signaler_probleme(etat, code, message):
    """Alerte une seule fois par type de probleme, pas a chaque run."""
    if etat.get("probleme") != code:
        envoyer(message, priorite="high")
    etat["probleme"] = code


def fin_probleme(etat):
    if etat.get("probleme"):
        envoyer("✅ Bot FP : le probleme est regle, surveillance normale", priorite="default")
    etat["probleme"] = None


def heartbeat(etat, maintenant, resume):
    """Premier run apres 17h UTC chaque jour, meme si le cron GitHub est en retard."""
    aujourdhui = maintenant.date().isoformat()
    if maintenant.hour < HEURE_HEARTBEAT_UTC or etat.get("heartbeat") == aujourdhui:
        return
    if etat.get("probleme"):
        envoyer(f"⚠️ Bot FP en vie mais toujours en probleme ({etat['probleme']})", priorite="default")
    else:
        envoyer(f"✅ Bot FP en vie : {resume}", priorite="low")
    etat["heartbeat"] = aujourdhui


def main(maintenant=None, html=None):
    maintenant = maintenant or datetime.now(timezone.utc)
    etat = charger_etat()
    resume = ""
    print("Heure UTC :", maintenant.strftime("%Y-%m-%d %H:%M"))

    try:
        if html is None:
            try:
                reponse = requests.get(URL, timeout=30, headers=HEADERS)
            except requests.RequestException as erreur:
                signaler_probleme(etat, "reseau", f"⚠️ Bot FP : impossible de joindre le site ({erreur})")
                return
            if reponse.status_code != 200:
                signaler_probleme(etat, f"http{reponse.status_code}", f"⚠️ Bot FP : le site a repondu {reponse.status_code}")
                return
            html = reponse.text

        nb_lignes, groupes = parser_groupes(html)
        print("Lignes du tableau :", nb_lignes, "| groupes lus :", len(groupes))

        if not groupes:
            signaler_probleme(etat, "zero", "⚠️ Bot FP : 0 groupe trouve, le site a peut-etre change")
            return

        ecoles_vues = sorted({g["ecole"] for g in groupes})
        statuts_vus = sorted({g["statut"] for g in groupes})
        print("Ecoles sur la page :", ecoles_vues)
        print("Statuts sur la page :", statuts_vus)

        miens = [g for g in groupes if quelle_ecole(g["ecole"])]
        trouvees = {quelle_ecole(g["ecole"]) for g in miens}
        manquantes = [e for e in MES_ECOLES if e not in trouvees]
        print("Mes groupes :", len(miens), "| ecoles introuvables :", manquantes)

        if not miens:
            # Pire bug possible: le nom a change et le bot ne dit plus jamais rien.
            signaler_probleme(etat, "ecoles", "⚠️ Bot FP : aucune de tes ecoles trouvee sur la page, verifie les noms")
            return

        fin_probleme(etat)

        ouverts = {}
        for g in miens:
            if normaliser(g["statut"]) != STATUT_PLEIN:
                cle = f'{quelle_ecole(g["ecole"])}|{g["groupe"]}|{g["statut"]}'
                ouverts[cle] = g

        deja = set(etat.get("ouverts", []))
        for cle, g in ouverts.items():
            if cle not in deja:
                envoyer(f'🔔 {g["ecole"]} | {g["groupe"]} | {g["statut"]} | {g["horaire"]} | debut {g["debut"] or "?"}')
            else:
                print("Deja signale :", cle)
        for cle in deja - ouverts.keys():
            print("N'est plus ouvert :", cle)
        etat["ouverts"] = sorted(ouverts)
        resume = f"{len(groupes)} groupes lus, {len(miens)} dans tes ecoles, {len(ouverts)} ouvert(s)"
    finally:
        try:
            heartbeat(etat, maintenant, resume)
        finally:
            sauver_etat(etat)


if __name__ == "__main__":
    try:
        main()
    except requests.RequestException as e:
        print("Echec envoi ntfy :", e)
        sys.exit(1)
