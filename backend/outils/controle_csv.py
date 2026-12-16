"""
controle_csv.py — Détecte les points en double ou en conflit dans le fichier de validation.

Usage (dossier backend, venv activé) :
    python -m outils.controle_csv outils/points_validation_guiers.csv
    python -m outils.controle_csv outils/points_validation_guiers.csv --ecrire outils/points_propres.csv
    python -m outils.controle_csv outils/points_validation_guiers.csv --ecrire outils/points_propres.csv --prefere eau_turbide

Ce qu'il repère :
  - CONFLIT   : mêmes coordonnées dans plusieurs classes (ex. bati ET eau_turbide)
  - DOUBLON   : mêmes coordonnées, même classe
  - PROCHE    : points de classes différentes à moins de --seuil-m mètres (défaut 15 m)

--ecrire : écrit un fichier nettoyé (doublons supprimés ; points en conflit supprimés, sauf si
           --prefere CLASSE : on garde alors la version de cette classe).
"""
import argparse
import csv
import math
from collections import defaultdict

DEC = 6   # 6 décimales ~ 0,1 m


def haversine_m(lon1, lat1, lon2, lat2):
    R = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2)
    return 2 * R * math.asin(math.sqrt(a))


def lire(chemin):
    lignes, entete = [], None
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        brut = [l for l in f if l.strip() and not l.lstrip().startswith("#")]
    rd = csv.DictReader(brut)
    entete = rd.fieldnames
    for r in rd:
        try:
            r["_lon"], r["_lat"] = float(r["longitude"]), float(r["latitude"])
        except (KeyError, ValueError):
            continue
        lignes.append(r)
    return entete, lignes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--ecrire", default=None)
    ap.add_argument("--prefere", default=None)
    ap.add_argument("--seuil-m", type=float, default=15.0)
    a = ap.parse_args()

    entete, pts = lire(a.csv)
    print(f"{len(pts)} points lus.")

    groupes = defaultdict(list)
    for i, r in enumerate(pts):
        groupes[(round(r["_lon"], DEC), round(r["_lat"], DEC))].append(i)

    conflits = {k: v for k, v in groupes.items() if len({pts[i]["classe"] for i in v}) > 1}
    doublons = {k: v for k, v in groupes.items()
                if len(v) > 1 and len({pts[i]["classe"] for i in v}) == 1}

    print(f"\nCONFLITS (mêmes coordonnées, classes différentes) : {len(conflits)} emplacements")
    paires = defaultdict(int)
    for v in conflits.values():
        paires[" + ".join(sorted({pts[i]["classe"] for i in v}))] += 1
    for k, n in sorted(paires.items(), key=lambda x: -x[1]):
        print(f"   {k:<40}{n:>4} emplacements")
    print(f"DOUBLONS (mêmes coordonnées, même classe)        : {len(doublons)} emplacements")

    # Points de classes différentes très proches (mais pas identiques)
    proches = []
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            if pts[i]["classe"] == pts[j]["classe"]:
                continue
            if (round(pts[i]["_lon"], DEC), round(pts[i]["_lat"], DEC)) == \
               (round(pts[j]["_lon"], DEC), round(pts[j]["_lat"], DEC)):
                continue
            d = haversine_m(pts[i]["_lon"], pts[i]["_lat"], pts[j]["_lon"], pts[j]["_lat"])
            if d < a.seuil_m:
                proches.append((d, i, j))
    print(f"PROCHES  (classes différentes, < {a.seuil_m:.0f} m, non identiques)   : {len(proches)} paires")
    for d, i, j in sorted(proches)[:10]:
        print(f"   {d:5.1f} m : {pts[i]['classe']} / {pts[j]['classe']}  ({pts[i]['_lon']:.5f}, {pts[i]['_lat']:.5f})")

    if conflits:
        print("\n⚠ Un point ne peut avoir qu'UNE classe. Décidez pour chaque emplacement, par observation,"
              "\n  quelle classe est la bonne, ou supprimez-le. Tant que des conflits subsistent, les métriques"
              "\n  sont fausses (le même pixel compte à la fois comme eau et comme non-eau).")

    if a.ecrire:
        garde, vus = [], set()
        for k, idx in groupes.items():
            classes = {pts[i]["classe"] for i in idx}
            if len(classes) > 1:
                if a.prefere and a.prefere in classes:
                    i = next(i for i in idx if pts[i]["classe"] == a.prefere)
                    garde.append(i)
                continue                       # conflit non résolu : supprimé
            garde.append(idx[0])               # doublon : on garde la première occurrence
        garde.sort()
        with open(a.ecrire, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=entete, extrasaction="ignore")
            w.writeheader()
            for i in garde:
                w.writerow({k: pts[i].get(k, "") for k in entete})
        print(f"\nFichier nettoyé écrit : {a.ecrire} ({len(garde)} points ; {len(pts) - len(garde)} supprimés)")


if __name__ == "__main__":
    main()