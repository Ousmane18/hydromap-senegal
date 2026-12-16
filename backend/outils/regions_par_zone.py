"""
regions_par_zone.py — Régions / départements recouverts par chaque rectangle d'étude.

Usage (dossier backend, venv activé) :
    python regions_par_zone.py ferlo_nord
    python regions_par_zone.py            # toutes les zones

Source des limites : FAO GAUL 2015 (niveau 2 = départements). Ces limites peuvent dater
d'avant les réorganisations administratives récentes : vérifiez les noms affichés.
"""
import sys
import ee
from gee.gee_processor import initialiser_gee, get_zone, ZONES_COORDS

initialiser_gee()
zones = [sys.argv[1]] if len(sys.argv) > 1 else list(ZONES_COORDS)

adm = (ee.FeatureCollection("FAO/GAUL/2015/level2")
       .filter(ee.Filter.eq("ADM0_NAME", "Senegal")))

for nom in zones:
    zone = get_zone(nom)
    a_zone = zone.area(1).divide(1e6).getInfo()

    def calc(f):
        inter = f.geometry().intersection(zone, 1)
        return f.set({
            "km2_dans_zone": inter.area(1).divide(1e6),
            "km2_total": f.geometry().area(1).divide(1e6),
        })

    res = adm.filterBounds(zone).map(calc).getInfo()["features"]
    lignes = []
    for ft in res:
        p = ft["properties"]
        if p["km2_dans_zone"] > 1:
            lignes.append((p["ADM1_NAME"], p["ADM2_NAME"],
                           p["km2_dans_zone"], p["km2_total"]))
    lignes.sort(key=lambda x: -x[2])

    print(f"\n=== {nom} (rectangle : {a_zone:,.0f} km²) ===")
    print(f"{'Région':<16}{'Département':<20}{'km² dans le rectangle':>22}"
          f"{'% du rectangle':>16}{'% du département':>18}")
    for reg, dep, k, t in lignes:
        print(f"{reg:<16}{dep:<20}{k:>22,.0f}{100*k/a_zone:>15.1f}%{100*k/t:>17.1f}%")
    sen = sum(l[2] for l in lignes)
    print(f"Part du rectangle située au Sénégal : {100*sen/a_zone:.1f} %")