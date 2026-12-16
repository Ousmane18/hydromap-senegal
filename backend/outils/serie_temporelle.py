"""
serie_temporelle.py — Surface d'eau de la région du lac de Guiers, par année et par saison.

Usage (dossier backend, venv activé) :
    python -m outils.serie_temporelle --annees 2019-2024
    python -m outils.serie_temporelle --annees 2021,2022,2023 --saisons hivernage,saison_seche

Pour chaque (année, saison) : composite médian Sentinel-2 (même prétraitement que l'application),
puis surface d'eau (km²) par DEUX méthodes à règles fixes :
    - « AWEI publié »  : AWEI_nsh (Feyisa et al., 2014) > 0
    - « Seuillage »    : NDWI/MNDWI (règle de l'application)
    - « Seuillage seul » : pixels détectés par le seuillage mais PAS par l'AWEI publié. Sur la région du
      lac de Guiers, ces zones correspondent à de la végétation aquatique / eau peu profonde (observation
      visuelle) : grandeur distincte de l'eau libre, à valider par points photo-interprétés.
sur deux emprises : toute la région d'étude, et la « boîte du lac » (étendue JRC +- 3 km).

Contrôle de qualité : nombre d'images et part de pixels valides du composite (couverture).
Une couverture faible = surface sous-estimée : à signaler dans le mémoire.

Limites à écrire : (1) la validation ne porte que sur août-septembre 2023 ; (2) le lac est régulé
par des ouvrages ; (3) l'emprise déborde sur la Mauritanie (~12 %) ; (4) règles fixes = comparable
d'une date à l'autre, mais la turbidité varie d'une saison à l'autre.
"""
import argparse
import csv
import ee
from gee.gee_processor import (
    initialiser_gee, charger_s2, calculer_indices, detection_seuillage, get_zone,
)

ZONE = "lac_de_guiers"
BOITE_LAC = [-16.00, 15.80, -15.71, 16.42]     # étendue JRC du lac (occurrence >= 75 %) +- 0,03°
SAISONS = {
    "hivernage":    ("{a}-08-01", "{a}-09-30"),   # période de la validation
    "crue":         ("{a}-10-01", "{a}-11-30"),   # fin de crue / remplissage
    "saison_seche": ("{a}-02-01", "{a}-03-31"),
}


def liste_annees(texte):
    if "-" in texte and "," not in texte:
        a, b = texte.split("-")
        return list(range(int(a), int(b) + 1))
    return [int(x) for x in texte.split(",") if x.strip()]


def awei_publie(img):
    """AWEI_nsh publié : 4*(B3-B11) - (0,25*B8 + 2,75*B12), seuil 0."""
    nsh = (img.select("B3").subtract(img.select("B11")).multiply(4)
           .subtract(img.select("B8").multiply(0.25).add(img.select("B12").multiply(2.75))))
    return nsh.gt(0)


def surface_km2(masque, geom, echelle):
    r = (masque.rename("eau").multiply(ee.Image.pixelArea()).divide(1e6)
         .reduceRegion(reducer=ee.Reducer.sum(), geometry=geom, scale=echelle,
                       maxPixels=1e10, bestEffort=True, tileScale=4)
         .get("eau").getInfo())
    return None if r is None else round(float(r), 2)


def couverture_pct(comp, geom, echelle):
    r = (comp.select("B3").mask().rename("c")
         .reduceRegion(reducer=ee.Reducer.mean(), geometry=geom, scale=echelle,
                       maxPixels=1e10, bestEffort=True, tileScale=4)
         .get("c").getInfo())
    return None if r is None else round(100 * float(r), 1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--annees", default="2019-2024")
    ap.add_argument("--saisons", default="hivernage,crue,saison_seche")
    ap.add_argument("--nuage", type=int, default=50)
    ap.add_argument("--echelle", type=int, default=20)
    ap.add_argument("--sortie", default="serie_temporelle_guiers.csv")
    a = ap.parse_args()
    annees = liste_annees(a.annees)
    saisons = [s.strip() for s in a.saisons.split(",") if s.strip()]
    for s in saisons:
        if s not in SAISONS:
            raise SystemExit(f"Saison inconnue : {s} (valides : {list(SAISONS)})")

    initialiser_gee()
    zone = get_zone(ZONE)
    lac = ee.Geometry.Rectangle(BOITE_LAC)
    lignes = []
    print(f"\n{'Période':<20}{'Images':>7}{'Couv. %':>9}{'Zone AWEI':>11}{'Zone seuil.':>12}{'Lac AWEI':>10}{'Lac seuil.':>11}{'Lac seul':>10}   (km²)")
    for an in annees:
        for s in saisons:
            d0, d1 = (x.format(a=an) for x in SAISONS[s])
            nom = f"{s} {an}"
            try:
                col = charger_s2(ZONE, d0, d1, a.nuage)
                n_img = int(col.size().getInfo())
                comp = col.median()
                img = calculer_indices(comp)
                cov = couverture_pct(comp, zone, a.echelle)
                m_awei, m_seuil = awei_publie(img), detection_seuillage(img)
                m_seul = m_seuil.And(m_awei.Not())          # seuillage seul = végétation aquatique / eau peu profonde
                v = {
                    "zone_awei": surface_km2(m_awei, zone, a.echelle),
                    "zone_seuil": surface_km2(m_seuil, zone, a.echelle),
                    "lac_awei": surface_km2(m_awei, lac, a.echelle),
                    "lac_seuil": surface_km2(m_seuil, lac, a.echelle),
                    "zone_seul": surface_km2(m_seul, zone, a.echelle),
                    "lac_seul": surface_km2(m_seul, lac, a.echelle),
                }
            except Exception as e:                                   # période sans image, etc.
                print(f"{nom:<20}  ⚠ ignorée : {e}")
                continue
            lignes.append({"annee": an, "saison": s, "debut": d0, "fin": d1, "n_images": n_img,
                           "couverture_pct": cov, "surface_zone_awei_publie_km2": v["zone_awei"],
                           "surface_zone_seuillage_km2": v["zone_seuil"],
                           "surface_lac_awei_publie_km2": v["lac_awei"],
                           "surface_lac_seuillage_km2": v["lac_seuil"],
                           "surface_zone_seuillage_seul_km2": v["zone_seul"],
                           "surface_lac_seuillage_seul_km2": v["lac_seul"]})
            print(f"{nom:<20}{n_img:>7}{cov if cov is not None else float('nan'):>9.1f}"
                  f"{v['zone_awei']:>11}{v['zone_seuil']:>12}{v['lac_awei']:>10}{v['lac_seuil']:>11}{v['lac_seul']:>10}")
            if cov is not None and cov < 90:
                print(f"{'':<20}  ⚠ couverture < 90 % : surface probablement sous-estimée")

    if lignes:
        with open(a.sortie, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(lignes[0].keys()))
            w.writeheader()
            w.writerows(lignes)
        print(f"\nFichier écrit : {a.sortie} ({len(lignes)} périodes)")


if __name__ == "__main__":
    main()