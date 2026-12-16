"""
valider_points.py — Métriques de chaque méthode sur VOS points photo-interprétés.

Usage (dossier backend, venv activé) :
    python -m outils.valider_points points_validation.csv 2023-08-01 2023-09-30
    python -m outils.valider_points points_validation.csv 2023-08-01 2023-09-30 --seuils 0.5,0.7,0.85
    python -m outils.valider_points points_validation.csv 2023-08-01 2023-09-30 --partage test
    python -m outils.valider_points points_validation.csv 2023-08-01 2023-09-30 --eau eau_libre,eau_turbide
    python -m outils.valider_points points_validation.csv 2023-08-01 2023-09-30 --eau eau_libre,eau_turbide --variantes

--eau : classes comptées comme « eau » dans les métriques binaires. Deux définitions utiles :
  eau libre            : --eau eau_libre,eau_turbide
  étendue du plan d'eau : --eau eau_libre,eau_turbide,veg_aquatique
(défaut : toutes les classes d'eau,
soit la définition LARGE). Définition de référence conseillée : --eau eau_libre,eau_turbide
(eau libre claire ou turbide). eau_vegetalisee et riziere_inondee restent affichées par classe. Les classes d'eau non listées sont EXCLUES des métriques
binaires (considérées ambiguës) mais restent dans le tableau « part classée eau par classe ».
Utile pour rapporter à la fois une définition stricte (eau libre) et une définition large.

Sorties : tableau de métriques par méthode (avec intervalles de confiance), détection par classe,
et le fichier resultats_validation_points.csv (une ligne par point : à ouvrir dans QGIS/Excel
pour examiner les erreurs).
"""
import argparse
import csv
import math
import ee
from gee.gee_processor import (
    initialiser_gee, charger_s2, calculer_indices, generer_points_train,
    entrainer_rf, classifier_rf, detection_awei, detection_seuillage,
)

ZONE = "lac_de_guiers"
# Correspondance classes -> eau / non-eau (modifiable : justifiez-la dans le mémoire)
EAU     = {"eau_libre", "eau_turbide", "veg_aquatique", "eau_vegetalisee", "riziere_inondee"}
NON_EAU = {"sol_humide", "vegetation", "sol_nu", "bati"}
ECHELLE = 20         # m : échelle de lecture de la carte à chaque point
DIST_MIN_M = 100     # distance minimale recommandée entre deux points


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * (c - h), 100 * (c + h))


def haversine_m(lon1, lat1, lon2, lat2):
    R = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def lire_points(chemin, partage, eau_set):
    pts = []
    with open(chemin, encoding="utf-8-sig", newline="") as f:
        lignes = (l for l in f if l.strip() and not l.lstrip().startswith("#"))
        for r in csv.DictReader(lignes):
            try:
                classe = r["classe"].strip()
                lon, lat = float(r["longitude"]), float(r["latitude"])
            except (KeyError, ValueError):
                continue
            conf = str(r.get("confiance", "1")).strip() or "1"
            if conf not in ("1", "1.0"):
                continue                      # points douteux exclus
            if partage and (r.get("partage") or "").strip() != partage:
                continue
            if classe not in EAU and classe not in NON_EAU:
                print(f"  ⚠ classe inconnue ignorée : {classe!r}")
                continue
            # 1 = eau, 0 = non-eau, None = ambigu (exclu des métriques binaires)
            ref = 1 if classe in eau_set else (0 if classe in NON_EAU else None)
            pts.append({"classe": classe, "lon": lon, "lat": lat, "ref": ref})
    return pts


def controler(pts):
    from collections import Counter
    c = Counter(p["classe"] for p in pts)
    print(f"\n{len(pts)} points retenus :")
    for k in sorted(c):
        alerte = "  ⚠ < 20 points" if c[k] < 20 else ""
        print(f"   {k:<18}{c[k]:>5}{alerte}")
    if len(pts) < 150:
        print("  ⚠ Moins de 150 points : les intervalles de confiance seront larges.")
    proches = 0
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            if haversine_m(pts[i]["lon"], pts[i]["lat"], pts[j]["lon"], pts[j]["lat"]) < DIST_MIN_M:
                proches += 1
    if proches:
        print(f"  ⚠ {proches} paires de points à moins de {DIST_MIN_M} m : "
              f"elles ne sont pas indépendantes (gonflent artificiellement la précision).")


def predire(carte, fc):
    res = (carte.unmask(0).rename("pred")
           .reduceRegions(collection=fc, reducer=ee.Reducer.first(),
                          scale=ECHELLE, tileScale=2).getInfo())
    out = {}
    for f in res["features"]:
        p = f["properties"]
        v = p.get("first", p.get("pred"))
        out[int(p["i"])] = 1 if (v or 0) >= 1 else 0
    return out


def metriques(ref, pred):
    tp = sum(1 for r, p in zip(ref, pred) if r == 1 and p == 1)
    fn = sum(1 for r, p in zip(ref, pred) if r == 1 and p == 0)
    fp = sum(1 for r, p in zip(ref, pred) if r == 0 and p == 1)
    tn = sum(1 for r, p in zip(ref, pred) if r == 0 and p == 0)
    n = tp + fn + fp + tn
    oa = (tp + tn) / n
    prec = tp / (tp + fp) if tp + fp else float("nan")
    rap = tp / (tp + fn) if tp + fn else float("nan")
    f1 = 2 * prec * rap / (prec + rap) if prec + rap else float("nan")
    pe = ((tp + fp) * (tp + fn) + (tn + fn) * (tn + fp)) / (n * n)
    kappa = (oa - pe) / (1 - pe) if pe < 1 else float("nan")
    return dict(tp=tp, fn=fn, fp=fp, tn=tn, n=n, oa=oa, prec=prec, rap=rap, f1=f1, kappa=kappa,
                ic_rap=wilson(tp, tp + fn), ic_prec=wilson(tp, tp + fp), ic_oa=wilson(tp + tn, n))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("debut")
    ap.add_argument("fin")
    ap.add_argument("--seuils", default="0.5,0.7,0.85")
    ap.add_argument("--partage", default=None, help="calib ou test (colonne 'partage' du CSV)")
    ap.add_argument("--variantes", action="store_true",
                    help="ajoute 2 variantes d'AWEI : formule PUBLIÉE (Feyisa 2014, seuil 0) et AWEI codé sans le critère NDWI>0")
    ap.add_argument("--eau", default=",".join(sorted(EAU)),
                    help="classes comptées comme eau dans les métriques binaires")
    a = ap.parse_args()
    eau_set = {x.strip() for x in a.eau.split(",") if x.strip()}
    inconnues = eau_set - EAU
    if inconnues:
        raise SystemExit(f"--eau : classes inconnues {sorted(inconnues)} (valides : {sorted(EAU)})")
    seuils = [float(x) for x in a.seuils.split(",") if x]

    pts = lire_points(a.csv, a.partage, eau_set)
    if not pts:
        raise SystemExit("Aucun point exploitable dans le fichier.")
    controler(pts)

    initialiser_gee()
    img = calculer_indices(charger_s2(ZONE, a.debut, a.fin, 50).median())
    fc = ee.FeatureCollection([
        ee.Feature(ee.Geometry.Point([p["lon"], p["lat"]]), {"i": i}) for i, p in enumerate(pts)])

    cartes = {"AWEI": detection_awei(img), "Seuillage": detection_seuillage(img)}
    if a.variantes:
        # Variantes calculées DIRECTEMENT à partir des bandes (indépendantes de gee_processor)
        B2, B3, B8, B11, B12 = (img.select(b) for b in ["B2", "B3", "B8", "B11", "B12"])
        ndvi, ndwi = img.select("NDVI"), img.select("NDWI")
        # AWEI PUBLIÉ (Feyisa et al., 2014) : 4*(B3-B11) - (0,25*B8 + 2,75*B12), seuil 0
        nsh_pub = B3.subtract(B11).multiply(4).subtract(B8.multiply(0.25).add(B12.multiply(2.75)))
        cartes["AWEI publié nsh>0"] = nsh_pub.gt(0)
        # AWEI tel que CODÉ dans la v12 (formule non publiée, seuil 0,15, filtres NDVI/B11/NDWI)
        nsh_code = B3.multiply(4).subtract(B11.multiply(0.25).add(B12.multiply(2.75)))
        sh_code = B2.add(B3.multiply(2.5)).subtract(B8.multiply(1.5).add(B11.multiply(0.25))).subtract(B12)
        base_code = (nsh_code.gt(0.15).Or(sh_code.gt(0.15)).And(ndvi.lt(0.2)).And(B11.lt(0.20)))
        cartes["AWEI codé v12"] = base_code.And(ndwi.gt(0))
        cartes["AWEI codé sans NDWI"] = base_code
    try:
        pts_train = generer_points_train(img, ZONE)
        clf = entrainer_rf(pts_train, 100)
        for s in seuils:
            cartes[f"RF p>={s}"] = classifier_rf(img, clf, s)
    except ValueError as e:
        print(f"\n⚠ Random Forest non évalué (repli) : {e}")

    preds = {nom: predire(carte, fc) for nom, carte in cartes.items()}
    preds = {nom: [d[i] for i in range(len(pts))] for nom, d in preds.items()}
    idx_bin = [i for i, p in enumerate(pts) if p["ref"] is not None]
    ref = [pts[i]["ref"] for i in idx_bin]

    print(f"\n=== Validation binaire sur {len(idx_bin)} points | {a.debut} -> {a.fin} ===")
    print(f"Classes « eau » : {', '.join(sorted(eau_set))}  |  non-eau : {', '.join(sorted(NON_EAU))}")
    ambig = sorted({p["classe"] for p in pts if p["ref"] is None})
    if ambig:
        print(f"Classes exclues des métriques binaires (ambiguës) : {', '.join(ambig)}")
    print(f"{'Méthode':<22}{'OA %':>7}{'Kappa':>7}{'Précision %':>13}{'Rappel % [IC95]':>22}{'F1 %':>7}  VP/FN/FP/VN")
    for nom, pr_all in preds.items():
        if not idx_bin:
            print("  Aucun point exploitable pour les métriques binaires.")
            break
        pr = [pr_all[i] for i in idx_bin]
        m = metriques(ref, pr)
        print(f"{nom:<22}{100*m['oa']:>7.1f}{m['kappa']:>7.2f}{100*m['prec']:>13.1f}"
              f"{100*m['rap']:>9.1f} [{m['ic_rap'][0]:.0f}-{m['ic_rap'][1]:.0f}]{100*m['f1']:>7.1f}"
              f"  {m['tp']}/{m['fn']}/{m['fp']}/{m['tn']}")

    classes = sorted({p["classe"] for p in pts})
    print("\n=== Part des points classés « eau » par classe de terrain ===")
    print("(classes d'eau : plus c'est haut, mieux c'est ; classes non-eau : plus c'est bas, mieux c'est)")
    print(f"{'Classe':<18}{'n':>5}  " + "  ".join(f"{nom[:20]:>20}" for nom in preds))
    for c in classes:
        idx = [i for i, p in enumerate(pts) if p["classe"] == c]
        cases = []
        for nom, pr in preds.items():
            k = sum(pr[i] for i in idx)
            cases.append(f"{k:>4}/{len(idx):<3}{100*k/len(idx):>4.0f}%")
        marq = "EAU    " if c in eau_set else ("non-eau" if c in NON_EAU else "ambigu ")
        print(f"{c:<18}{len(idx):>5}  " + "  ".join(f"{x:>20}" for x in cases) + f"   [{marq}]")

    with open("resultats_validation_points.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "classe", "longitude", "latitude", "ref"] + list(preds))
        for i, p in enumerate(pts):
            w.writerow([i, p["classe"], p["lon"], p["lat"], "" if p["ref"] is None else p["ref"]]
                       + [preds[n][i] for n in preds])
    print("\nFichier écrit : resultats_validation_points.csv (une ligne par point, prédictions de chaque méthode)")


if __name__ == "__main__":
    main()