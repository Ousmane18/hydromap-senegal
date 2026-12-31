"""
comparer_series.py — Compare deux fichiers de série temporelle (ancien masque QA60 / nouveau masque Cloud Score+).

Usage (dossier backend) :
    python -m outils.comparer_series serie_temporelle_guiers_qa60.csv serie_temporelle_guiers.csv

Affiche, pour chaque période, l'étendue du lac (seuillage) et l'eau libre (AWEI publié) avec l'ancien et le
nouveau masque, et l'écart en %. Les périodes où l'écart dépasse 5 % sont signalées.
"""
import csv
import sys


def lire(chemin):
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        return {(r["annee"], r["saison"]): r for r in csv.DictReader(f)}


def main():
    if len(sys.argv) < 3:
        raise SystemExit("Usage : python -m outils.comparer_series ancien.csv nouveau.csv")
    a, b = lire(sys.argv[1]), lire(sys.argv[2])
    cles = sorted(set(a) & set(b), key=lambda k: (k[0], {"hivernage": 0, "crue": 1, "saison_seche": 2}.get(k[1], 9)))
    col = {"seuillage": "surface_lac_seuillage_km2", "awei": "surface_lac_awei_publie_km2"}
    print(f"{'Période':<20}{'Seuil. ancien':>14}{'Seuil. nouveau':>15}{'écart':>8}{'AWEI ancien':>13}{'AWEI nouveau':>14}{'écart':>8}")
    for k in cles:
        so, sn = float(a[k][col["seuillage"]]), float(b[k][col["seuillage"]])
        ao, an = float(a[k][col["awei"]]), float(b[k][col["awei"]])
        es, ea = 100 * (sn / so - 1), 100 * (an / ao - 1)
        flag = "  <- > 5 %" if max(abs(es), abs(ea)) > 5 else ""
        print(f"{k[1] + ' ' + k[0]:<20}{so:>14.1f}{sn:>15.1f}{es:>+7.1f}%{ao:>13.1f}{an:>14.1f}{ea:>+7.1f}%{flag}")
    manquantes = (set(a) ^ set(b))
    if manquantes:
        print("\nPériodes présentes dans un seul fichier :", sorted(manquantes))


if __name__ == "__main__":
    main()