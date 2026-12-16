"""
croiser_jrc_mensuel.py — Recoupe la série temporelle avec une source INDÉPENDANTE :
le JRC Global Surface Water, historique MENSUEL (Landsat 30 m), sur la boîte du lac.

But : trancher entre l'AWEI publié et le seuillage quand ils divergent (surtout en août-septembre).
Le JRC mensuel s'arrête fin 2021 : le recoupement porte donc sur 2019-2021.

Usage (dossier backend, venv activé) :
    python -m outils.croiser_jrc_mensuel
    python -m outils.croiser_jrc_mensuel --annees 2019-2021

Pour chaque mois : surface d'eau (km²) du JRC dans la boîte du lac et part de pixels valides.
Un mois à faible part de pixels valides (nuages) est peu fiable : le script le signale.
Lecture : comparez la colonne « eau JRC » aux surfaces de la série (AWEI publié vs seuillage).
"""
import argparse
import ee
from gee.gee_processor import initialiser_gee

BOITE_LAC = [-16.00, 15.80, -15.71, 16.42]     # même boîte que serie_temporelle.py


def liste_annees(texte):
    if "-" in texte and "," not in texte:
        a, b = texte.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in texte.split(",") if x.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--annees", default="2019-2021")
    a = ap.parse_args()
    initialiser_gee()
    lac = ee.Geometry.Rectangle(BOITE_LAC)
    mh = ee.ImageCollection("JRC/GSW1_4/MonthlyHistory")      # 0 = pas de donnée, 1 = non-eau, 2 = eau

    print(f"\n{'Mois':<10}{'Eau JRC km²':>13}{'Valide %':>10}   remarque")
    for an in liste_annees(a.annees):
        for mois in range(1, 13):
            d0 = f"{an}-{mois:02d}-01"
            d1 = f"{an + 1}-01-01" if mois == 12 else f"{an}-{mois + 1:02d}-01"
            img = mh.filterDate(d0, d1).first()
            if img is None:
                continue
            eau = img.eq(2).rename("eau")
            val = img.gt(0).rename("val")
            try:
                aire = (eau.multiply(ee.Image.pixelArea()).divide(1e6)
                        .reduceRegion(ee.Reducer.sum(), lac, 30, maxPixels=1e10, bestEffort=True, tileScale=4)
                        .get("eau").getInfo())
                cov = (val.reduceRegion(ee.Reducer.mean(), lac, 30, maxPixels=1e10, bestEffort=True, tileScale=4)
                       .get("val").getInfo())
            except Exception as e:
                print(f"{d0[:7]:<10}  ⚠ {e}")
                continue
            if aire is None or cov is None:
                continue
            rem = "peu fiable (nuages)" if cov < 0.8 else ""
            print(f"{d0[:7]:<10}{aire:>13.1f}{100 * cov:>10.0f}   {rem}")


if __name__ == "__main__":
    main()