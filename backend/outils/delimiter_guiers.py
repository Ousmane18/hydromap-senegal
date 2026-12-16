"""
delimiter_guiers.py — aide à définir la « région du lac de Guiers ».

Usage (dossier backend, venv activé) :
    python delimiter_guiers.py

1. Repère l'eau permanente du JRC Global Surface Water (occurrence >= 75 %) dans une fenêtre
   centrée sur le lac, puis donne son étendue et sa surface.
2. Propose deux emprises rectangulaires (marge ~11 km et ~27 km autour du lac) avec leur
   superficie. L'emprise « région » retenue doit inclure : le lac, le canal de la Taouey et
   les périmètres irrigués de Richard-Toll, le système Ndiael, l'extrémité sud (Keur Momar Sarr)
   et l'amorce de la vallée du Ferlo.
À VÉRIFIER visuellement (Google Earth) avant de figer l'emprise.
"""
import math
import ee
from gee.gee_processor import initialiser_gee

# Fenêtre de recherche du lac (ouest, sud, est, nord) : exclut le fleuve au nord de Richard-Toll
FENETRE = [-16.20, 15.75, -15.55, 16.42]
MARGES  = [0.10, 0.25]          # en degrés (~11 km et ~27 km)
R = 6371.0088


def aire_km2(b):
    w, s, e, n = b
    return math.radians(e - w) * R * R * (math.sin(math.radians(n)) - math.sin(math.radians(s)))


initialiser_gee()
fen = ee.Geometry.Rectangle(FENETRE)
gsw = ee.Image("JRC/GSW1_4/GlobalSurfaceWater")
eau = gsw.select("occurrence").unmask(0).gte(75)

coords = (ee.Image.pixelLonLat().updateMask(eau)
          .reduceRegion(ee.Reducer.minMax(), fen, 30, maxPixels=1e10, bestEffort=True)
          .getInfo())
aire = (eau.multiply(ee.Image.pixelArea()).divide(1e6)
        .reduceRegion(ee.Reducer.sum(), fen, 30, maxPixels=1e10, bestEffort=True)
        .getInfo())

print("\n=== Eau permanente JRC (occurrence >= 75 %) dans la fenêtre de recherche ===")
print(f"Fenêtre            : {FENETRE}")
print(f"Longitude min/max  : {coords.get('longitude_min')} / {coords.get('longitude_max')}")
print(f"Latitude  min/max  : {coords.get('latitude_min')} / {coords.get('latitude_max')}")
print(f"Surface d'eau      : {list(aire.values())[0]:,.1f} km²")

lo0, lo1 = coords.get("longitude_min"), coords.get("longitude_max")
la0, la1 = coords.get("latitude_min"),  coords.get("latitude_max")
if None in (lo0, lo1, la0, la1):
    print("\nAucun pixel trouvé : vérifiez la fenêtre de recherche.")
else:
    print("\n=== Emprises proposées (étendue du lac + marge) ===")
    for m in MARGES:
        bb = [round(lo0 - m, 2), round(la0 - m, 2), round(lo1 + m, 2), round(la1 + m, 2)]
        print(f"Marge {m:.2f}° (~{m*111:.0f} km) : {bb}   superficie ≈ {aire_km2(bb):,.0f} km²")
    print("\nReportez l'emprise choisie dans ZONES_COORDS['lac_de_guiers']['bbox'], puis lancez :")
    print("    python regions_par_zone.py lac_de_guiers")
    print("pour obtenir les départements et la part située au Sénégal (le nord déborde sur la Mauritanie).")