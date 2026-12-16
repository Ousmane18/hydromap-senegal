"""
comparer_methodes.py — Comparaison PAR PAIRES des méthodes (test de McNemar exact).

Toutes les méthodes sont évaluées sur LES MÊMES points : on compare donc, point par point, qui a
raison et qui a tort. C'est plus puissant et plus juste que de comparer deux pourcentages.

Usage (dossier backend) :
    python -m outils.comparer_methodes resultats_validation_points.csv
    python -m outils.comparer_methodes resultats_validation_points.csv --ref Seuillage

Entrée : resultats_validation_points.csv (outils.valider_points) OU resultats_validation_cv.csv
         (outils.valider_points_cv). Colonnes : id, classe, longitude, latitude, ref, [pli, proba_rf],
         puis une colonne par méthode. Les points sans valeur pour une méthode sont exclus.
Seuls les points avec une référence binaire (colonne ref non vide) sont utilisés.

Pour chaque paire (A, B) :
  b = points où A a raison et B a tort ;  c = points où A a tort et B a raison.
  p = p-value exacte bilatérale (binomiale) ; p_Holm = corrigée des comparaisons multiples.
  Une différence est « démontrée » si p_Holm < 0,05. Sinon : pas de différence établie.
"""
import argparse
import csv
import itertools
from math import comb

NON_METHODES = {"id", "classe", "longitude", "latitude", "ref", "pli", "proba_rf"}


def mcnemar_exact(b, c):
    n = b + c
    if n == 0:
        return 1.0
    total = sum(comb(n, k) for k in range(0, min(b, c) + 1))
    return min(1.0, 2 * total / 2 ** n)


def holm(pvals):
    m = len(pvals)
    ordre = sorted(range(m), key=lambda i: pvals[i])
    ajustees = [0.0] * m
    courant = 0.0
    for rang, i in enumerate(ordre):
        courant = max(courant, (m - rang) * pvals[i])
        ajustees[i] = min(1.0, courant)
    return ajustees


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("--ref", default=None, help="ne comparer que cette méthode aux autres")
    a = ap.parse_args()

    with open(a.csv, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        methodes = [c for c in rd.fieldnames if c not in NON_METHODES]
        lignes = [r for r in rd
                  if str(r.get("ref", "")).strip() != ""
                  and all(str(r.get(m, "")).strip() != "" for m in methodes)]
    if not lignes:
        raise SystemExit("Aucun point avec référence binaire dans ce fichier.")
    n = len(lignes)
    ref = [int(float(r["ref"])) for r in lignes]
    juste = {m: [int(float(r[m])) == y for r, y in zip(lignes, ref)] for m in methodes}

    print(f"{n} points avec référence binaire ; {len(methodes)} méthodes.\n")
    print(f"{'Méthode':<24}{'Points corrects':>16}{'Exactitude %':>14}")
    for m in methodes:
        k = sum(juste[m])
        print(f"{m:<24}{k:>10}/{n:<5}{100 * k / n:>13.1f}")

    if a.ref:
        if a.ref not in methodes:
            raise SystemExit(f"--ref inconnue. Méthodes : {methodes}")
        paires = [(a.ref, m) for m in methodes if m != a.ref]
    else:
        paires = list(itertools.combinations(methodes, 2))

    brut = []
    for A, B in paires:
        b = sum(1 for x, y in zip(juste[A], juste[B]) if x and not y)
        c = sum(1 for x, y in zip(juste[A], juste[B]) if (not x) and y)
        brut.append((A, B, b, c, mcnemar_exact(b, c)))
    ajust = holm([p for *_, p in brut])

    print(f"\n{'A':<24}{'B':<24}{'A seul juste':>13}{'B seul juste':>13}{'p':>9}{'p Holm':>9}  Conclusion")
    for (A, B, b, c, p), ph in zip(brut, ajust):
        concl = "différence établie" if ph < 0.05 else "pas de différence établie"
        if ph < 0.05:
            concl += f" (meilleure : {A if b > c else B})"
        print(f"{A:<24}{B:<24}{b:>13}{c:>13}{p:>9.3f}{ph:>9.3f}  {concl}")
    print("\nLecture : « A seul juste » = nombre de points que A classe bien et B classe mal.")
    print("Les points où A et B se trompent tous les deux (ou réussissent tous les deux) ne comptent pas.")


if __name__ == "__main__":
    main()