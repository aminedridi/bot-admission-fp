import os
import requests
from bs4 import BeautifulSoup 
from datetime import datetime, timezone

canal = os.environ["NTFY_CANAL"]

def envoyer(message):
    print(message)

    requests.post(
        f"https://ntfy.sh/{canal}",
        data=message.encode("utf-8"),
        headers={"Priority": "urgent"}
    )

url = "https://www.admissionfp.com/programmes-et-formations/dep/5295/groupes"
try:
    reponse = requests.get(url, timeout=30)
except Exception as erreur:
    envoyer(f"⚠️ Bot FP : impossible de joindre le site ({erreur})")
    exit()

if reponse.status_code != 200:
    envoyer(f"⚠️ Bot FP : le site a répondu {reponse.status_code}")
    exit()

soup = BeautifulSoup(reponse.text, "html.parser")
lignes = soup.select("table.tblLstOffres tbody tr")

if len(lignes) == 0:
    envoyer("⚠️ Bot FP : 0 groupe trouvé, le site a peut-être changé")
    exit()

maintenant = datetime.now(timezone.utc)
print("Heure UTC :", maintenant.hour, "h", maintenant.minute)

if maintenant.hour == 17 and maintenant.minute < 30:
    envoyer(f"✅ Bot FP en vie : {len(lignes)} groupes lus, tout roule")

print("Nombre de lignes trouvées :", len(lignes))

ecole_actuelle = ""
mes_ecoles = ["École des métiers de la construction de Montréal", "CFP Pierre-Dupuy", "CFP Le Chantier"]

for ligne in lignes:
    cases = ligne.find_all("td")
    if len(cases) < 4:
        continue

    nom = cases[0].get_text(strip=True)
    if nom != "":
        ecole_actuelle = nom

    groupe = cases[1].get_text(strip=True)
    statut = cases[2].get_text(strip=True)
    horaire = cases[3].get_text(strip=True)
 
    if ecole_actuelle in mes_ecoles and statut != "Cours complet":
        message = f"🔔 {ecole_actuelle} | {groupe} | {statut} | {horaire}"
        envoyer(message)
    