"""
diagnostic_masque_nuages.py — Le masque QA60 fonctionne-t-il sur nos périodes ? Quel effet sur les surfaces ?

Contexte : d'après le catalogue Earth Engine, la bande QA60 de Sentinel-2 est « masquée » du 25/01/2022
au 28/02/2024 (les polygones de nuages ne sont plus produits), puis reconstruite depuis le 28/02/2024.
Nos composites de 2022, de 2023 et de février 2024 ont pu être construits sans masque de nuages effectif.

Ce script fait deux choses, pour chaque période demandée :
  1. DIAGNOSTIC : part moyenne de pixels signalés « nuage » par QA60, part de pixels où QA60 est
     absent (masqué), et part signalée par la bande SCL (nuages 8-9, cirrus 10, ombres 3).
  2. SENSIBILITÉ : surface d'eau du lac (seuillage et AWEI publié) avec quatre masques :
     qa60 (celui du mémoire), scl (nuages et cirrus), csplus (Cloud Score+ >= 0,60), aucun.

Usage (dossier backend, venv activé) :
    python -m outils.diagnostic_masque_nuages
    python -m outils.diagnostic_masque_nuages --annees 2021,2022,2023,2024 --saisons hivernage

Lecture : si les surfaces varient peu d'un masque à l'autre (quelques %), l'effet du masque est faible.
Non testé depuis l'environnement de rédaction : à exécuter chez vous.
"""
import argparse
import ee
from gee.gee_processor import initialiser_gee, calculer_indices, detection_seuillage, get_zone

ZONE = "lac_de_guiers"
BOITE_LAC = [-16.00, 15.80, -15.71, 16.42]
BANDES = ["B2", "B3", "B4", "B8", "B11", "B12"]
SAISONS = {
    "hivernage":    ("{a}-08-01", "{a}-09-30"),
    "crue":         ("{a}-10-01", "{a}-11-30"),
    "saison_seche": ("{a}-02-01", "{a}-03-31"),
}
CS_SEUIL = 0.60          # seuil « pixel clair » (Cloud Score+, bande cs_cdf) : valeur d'exemple de Google, à vérifier


def liste_annees(t):
    if "-" in t and "," not in t:
        a, b = t.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in t.split(",") if x.strip()]


def brute(zone, d0, d1):
    return (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED").filterBounds(zone)
            .filterDate(d0, d1).filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 50)))


def avec_masque(col, masque):
    if masque == "aucun":
        return col.map(lambda i: i.select(BANDES).divide(10000))
    if masque == "qa60":
        def f(i):
            qa = i.select("QA60")
            m = qa.bitwiseAnd(1 << 10).eq(0).And(qa.bitwiseAnd(1 << 11).eq(0))
            return i.updateMask(m).select(BANDES).divide(10000)
        return col.map(f)
    if masque == "scl":          # nuages (8, 9) et cirrus (10) ; les ombres (3) sont conservées : elles peuvent être de l'eau
        def f(i):
            scl = i.select("SCL")
            m = scl.eq(8).Or(scl.eq(9)).Or(scl.eq(10)).Not()
            return i.updateMask(m).select(BANDES).divide(10000)
        return col.map(f)
    if masque == "csplus":
        cs = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
        def f(i):
            return i.updateMask(i.select("cs_cdf").gte(CS_SEUIL)).select(BANDES).divide(10000)
        return col.linkCollection(cs, ["cs_cdf"]).map(f)
    raise ValueError(masque)


def diagnostic(col, lac):
    def d(i):
        qa, scl = i.select("QA60"), i.select("SCL")
        nuage_qa = qa.bitwiseAnd(1 << 10).neq(0).Or(qa.bitwiseAnd(1 << 11).neq(0)).unmask(0).rename("qa_nuage")
        absent_qa = qa.mask().Not().rename("qa_absent")
        nuage_scl = scl.eq(8).Or(scl.eq(9)).Or(scl.eq(10)).unmask(0).rename("scl_nuage")
        ombre_scl = scl.eq(3).unmask(0).rename("scl_ombre")
        s = (ee.Image.cat([nuage_qa, absent_qa, nuage_scl, ombre_scl])
             .reduceRegion(ee.Reducer.mean(), ee.Geometry.Rectangle(BOITE_LAC), 60, maxPixels=1e9, bestEffort=True))
        return i.set(s)
    c = col.map(d)
    r = c.reduceColumns(ee.Reducer.mean().repeat(4), ["qa_nuage", "qa_absent", "scl_nuage", "scl_ombre"]).getInfo()["mean"]
    return [100 * x if x is not None else float("nan") for x in r]


def surfaces(col, masque, lac):
    comp = avec_masque(col, masque).median()
    img = calculer_indices(comp)
    awei = (img.select("B3").subtract(img.select("B11")).multiply(4)
            .subtract(img.select("B8").multiply(0.25).add(img.select("B12").multiply(2.75)))).gt(0)
    seuil = detection_seuillage(img)
    aire = (ee.Image.cat([seuil.rename("seuil"), awei.rename("awei")])
            .multiply(ee.Image.pixelArea()).divide(1e6)
            .reduceRegion(ee.Reducer.sum(), lac, 20, maxPixels=1e10, bestEffort=True, tileScale=4).getInfo())
    couv = (comp.select("B3").mask().rename("c")
            .reduceRegion(ee.Reducer.mean(), lac, 20, maxPixels=1e10, bestEffort=True, tileScale=4).getInfo().get("c"))
    return aire.get("seuil"), aire.get("awei"), (100 * couv if couv is not None else float("nan"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--annees", default="2021,2022,2023,2024")
    ap.add_argument("--saisons", default="hivernage")
    a = ap.parse_args()
    initialiser_gee()
    zone = get_zone(ZONE)
    lac = ee.Geometry.Rectangle(BOITE_LAC)
    for an in liste_annees(a.annees):
        for s in [x.strip() for x in a.saisons.split(",") if x.strip()]:
            d0, d1 = (x.format(a=an) for x in SAISONS[s])
            col = brute(zone, d0, d1)
            n = int(col.size().getInfo())
            qn, qa, sn, so = diagnostic(col, lac)
            print(f"\n=== {s} {an} ({d0} -> {d1}) : {n} images ===")
            print(f"QA60 : {qn:5.1f} % de pixels « nuage » | {qa:5.1f} % de pixels sans donnée QA60")
            print(f"SCL  : {sn:5.1f} % nuages/cirrus | {so:5.1f} % ombres")
            print(f"{'Masque':<10}{'Couv. %':>9}{'Seuillage km²':>15}{'AWEI publié km²':>17}")
            res = {}
            for m in ["qa60", "scl", "csplus", "aucun"]:
                try:
                    res[m] = surfaces(col, m, lac)
                    print(f"{m:<10}{res[m][2]:>9.1f}{res[m][0]:>15.1f}{res[m][1]:>17.1f}")
                except Exception as e:
                    print(f"{m:<10}  ⚠ {e}")
            if "qa60" in res:
                for m in ["scl", "csplus", "aucun"]:
                    if m in res and res["qa60"][0]:
                        print(f"   écart {m} vs qa60 : seuillage {100 * (res[m][0] / res['qa60'][0] - 1):+.1f} %"
                              f" | AWEI {100 * (res[m][1] / res['qa60'][1] - 1):+.1f} %")


if __name__ == "__main__":
    main()