"""
valider_points_cv.py — Random Forest entraîné sur VOS points photo-interprétés,
évalué par VALIDATION CROISÉE, comparé à l'AWEI et au seuillage.

Pourquoi : le RF du pipeline apprend à partir d'étiquettes fabriquées par seuillage d'indices
(NDWI/MNDWI/NDVI) : il hérite de leurs erreurs. Ici il apprend sur de vraies étiquettes
(photo-interprétation) et peut donc, en principe, apprendre ce que les règles ne savent pas faire
(eau végétalisée, rizières, rejet du bâti).

Usage (dossier backend, venv activé) :
    python -m outils.valider_points_cv outils/points_validation_guiers.csv 2023-08-01 2023-09-30
    python -m outils.valider_points_cv outils/points_validation_guiers.csv 2023-08-01 2023-09-30 --eau eau_libre,eau_turbide
    python -m outils.valider_points_cv outils/points_validation_guiers.csv 2023-08-01 2023-09-30 --eau eau_libre,eau_turbide --blocs

Options :
    --eau    classes comptées comme eau (défaut : toutes ; référence conseillée : eau_libre,eau_turbide)
    --k      nombre de plis (défaut 5)
    --blocs  plis = bandes de latitude (validation SPATIALE, plus exigeante et plus honnête)
    --seuils seuils de probabilité évalués (défaut 0.5,0.7)

Chaque point est prédit par un modèle qui ne l'a JAMAIS vu à l'entraînement (pli exclu).
Limite : des points proches (même parcelle) dans des plis différents rendent le résultat un peu
optimiste ; --blocs réduit ce biais.
"""
import argparse
import csv
import random
import statistics
import ee
from gee.gee_processor import (
    initialiser_gee, charger_s2, calculer_indices, detection_awei, detection_seuillage, FEATURES_RF,
)
from outils.valider_points import (
    lire_points, controler, metriques, predire, EAU, NON_EAU, ZONE, ECHELLE,
)

PROFIL = ["NDVI", "MNDWI", "NDWI", "AWEI_nsh", "B11"]


def affecter_folds(pts, k, seed, blocs):
    n = len(pts)
    folds = [0] * n
    if blocs:                                   # bandes de latitude de taille égale
        ordre = sorted(range(n), key=lambda i: pts[i]["lat"])
        for rang, i in enumerate(ordre):
            folds[i] = min(k - 1, rang * k // n)
    else:                                       # tirage aléatoire stratifié par classe
        rnd = random.Random(seed)
        par_classe = {}
        for i, p in enumerate(pts):
            par_classe.setdefault(p["classe"], []).append(i)
        for idx in par_classe.values():
            rnd.shuffle(idx)
            for rang, i in enumerate(idx):
                folds[i] = rang % k
    return folds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("debut")
    ap.add_argument("fin")
    ap.add_argument("--eau", default=",".join(sorted(EAU)))
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--blocs", action="store_true")
    ap.add_argument("--seuils", default="0.5,0.7")
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    eau_set = {x.strip() for x in a.eau.split(",") if x.strip()}
    if eau_set - EAU:
        raise SystemExit(f"--eau : classes inconnues {sorted(eau_set - EAU)}")
    seuils = [float(x) for x in a.seuils.split(",") if x]

    pts = lire_points(a.csv, None, eau_set)
    if not pts:
        raise SystemExit("Aucun point exploitable.")
    controler(pts)
    folds = affecter_folds(pts, a.k, a.seed, a.blocs)

    initialiser_gee()
    img = calculer_indices(charger_s2(ZONE, a.debut, a.fin, 50).median())
    fc = ee.FeatureCollection([
        ee.Feature(ee.Geometry.Point([p["lon"], p["lat"]]),
                   {"i": i, "ref": (-1 if p["ref"] is None else p["ref"]), "fold": folds[i]})
        for i, p in enumerate(pts)])

    # Valeurs spectrales de l'image à chaque point (les 12 variables du RF)
    data = (img.select(FEATURES_RF)
            .sampleRegions(collection=fc, properties=["i", "ref", "fold"],
                           scale=ECHELLE, tileScale=2))
    info = data.getInfo()["features"]
    if len(info) < len(pts):
        print(f"  ⚠ {len(pts) - len(info)} point(s) sans valeur (pixel masqué) : exclus.")

    # ── Profil spectral moyen par classe (explique pourquoi une classe est détectée ou non) ──
    print("\n=== Profil spectral par classe (médiane [min–max]) ===")
    print("Repères des règles : NDVI < 0,20 (AWEI) ou < 0,25 (seuillage) ; AWEI_nsh > 0,15 ; "
          "NDWI > 0 ; B11 < 0,20/0,22")
    print(f"{'Classe':<18}{'n':>4}  " + "  ".join(f"{b:>22}" for b in PROFIL))
    for c in sorted({p["classe"] for p in pts}):
        feats = [f["properties"] for f in info if pts[int(f["properties"]["i"])]["classe"] == c]
        if not feats:
            continue
        cols = []
        for b in PROFIL:
            v = [f[b] for f in feats if f.get(b) is not None]
            cols.append(f"{statistics.median(v):>7.2f} [{min(v):>5.2f}–{max(v):>5.2f}]" if v else f"{'n/a':>22}")
        print(f"{c:<18}{len(feats):>4}  " + "  ".join(cols))

    # ── Validation croisée du RF entraîné sur les points ──
    print(f"\n=== RF entraîné sur les points : validation croisée {a.k} plis "
          f"({'spatiale par bandes de latitude' if a.blocs else 'aléatoire stratifiée'}) ===")
    proba = {}
    for f in range(a.k):
        train = data.filter(ee.Filter.And(ee.Filter.neq("fold", f), ee.Filter.gte("ref", 0)))
        test = data.filter(ee.Filter.eq("fold", f))
        clf = (ee.Classifier.smileRandomForest(numberOfTrees=100, seed=a.seed)
               .train(features=train, classProperty="ref", inputProperties=FEATURES_RF))
        res = test.classify(clf.setOutputMode("PROBABILITY"), "proba").getInfo()["features"]
        for ft in res:
            pr = ft["properties"]
            proba[int(pr["i"])] = float(pr["proba"])
        print(f"  pli {f + 1}/{a.k} : {len(res)} points prédits")

    # ── Cartes de référence (sans apprentissage) évaluées aux mêmes points ──
    base = {"AWEI": predire(detection_awei(img), fc), "Seuillage": predire(detection_seuillage(img), fc)}
    preds = dict(base)
    for s in seuils:
        preds[f"RF-points p>={s}"] = {i: 1 if p >= s else 0 for i, p in proba.items()}

    ok = [i for i in range(len(pts)) if i in proba]
    idx_bin = [i for i in ok if pts[i]["ref"] is not None]
    ref = [pts[i]["ref"] for i in idx_bin]

    print(f"\n=== Validation binaire sur {len(idx_bin)} points | {a.debut} -> {a.fin} ===")
    print(f"Classes « eau » : {', '.join(sorted(eau_set))}  |  non-eau : {', '.join(sorted(NON_EAU))}")
    ambig = sorted({p["classe"] for p in pts if p["ref"] is None})
    if ambig:
        print(f"Classes exclues des métriques binaires (ambiguës) : {', '.join(ambig)}")
    print(f"{'Méthode':<20}{'OA %':>7}{'Kappa':>7}{'Précision %':>13}{'Rappel % [IC95]':>22}{'F1 %':>7}  VP/FN/FP/VN")
    for nom, d in preds.items():
        m = metriques(ref, [d[i] for i in idx_bin])
        print(f"{nom:<20}{100 * m['oa']:>7.1f}{m['kappa']:>7.2f}{100 * m['prec']:>13.1f}"
              f"{100 * m['rap']:>9.1f} [{m['ic_rap'][0]:.0f}-{m['ic_rap'][1]:.0f}]{100 * m['f1']:>7.1f}"
              f"  {m['tp']}/{m['fn']}/{m['fp']}/{m['tn']}")

    print("\n=== Part des points classés « eau » par classe de terrain ===")
    print(f"{'Classe':<18}{'n':>5}  " + "  ".join(f"{nom:>16}" for nom in preds))
    for c in sorted({p["classe"] for p in pts}):
        idx = [i for i in ok if pts[i]["classe"] == c]
        if not idx:
            continue
        cases = [f"{sum(d[i] for i in idx):>4}/{len(idx):<3}{100 * sum(d[i] for i in idx) / len(idx):>5.0f}%"
                 for d in preds.values()]
        marq = "EAU    " if c in eau_set else ("non-eau" if c in NON_EAU else "ambigu ")
        print(f"{c:<18}{len(idx):>5}  " + "  ".join(f"{x:>16}" for x in cases) + f"   [{marq}]")

    # ── Importance des variables du RF entraîné sur tous les points ──
    try:
        tous = data.filter(ee.Filter.gte("ref", 0))
        clf = (ee.Classifier.smileRandomForest(numberOfTrees=100, seed=a.seed)
               .train(features=tous, classProperty="ref", inputProperties=FEATURES_RF))
        imp = clf.explain().get("importance").getInfo()
        tot = sum(imp.values()) or 1
        print("\n=== Importance des variables (RF sur tous les points ; indicatif, peu de données) ===")
        for k_, v in sorted(imp.items(), key=lambda x: -x[1]):
            print(f"  {k_:<10}{100 * v / tot:>6.1f} %")
    except Exception as e:
        print(f"\n  ⚠ Importance non calculée : {e}")

    with open("resultats_validation_cv.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "classe", "longitude", "latitude", "ref", "pli", "proba_rf"] + list(preds))
        for i, p in enumerate(pts):
            w.writerow([i, p["classe"], p["lon"], p["lat"], "" if p["ref"] is None else p["ref"],
                        folds[i], proba.get(i, "")] + [d.get(i, "") for d in preds.values()])
    print("\nFichier écrit : resultats_validation_cv.csv")


if __name__ == "__main__":
    main()