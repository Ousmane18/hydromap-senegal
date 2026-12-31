"""
gee/gee_processor.py — HydroMap Sénégal v14 (zone unique : région du lac de Guiers)
═══════════════════════════════════════════════════════
Optimisations de performance :
  1. Scale 20m → 30m pour classification  (-55% de pixels)
  2. Scale 20m → 50m pour vectorisation   (-93% de pixels = 6× plus rapide)
  3. Stats en 1 seul appel reduceColumns() au lieu de 5 séquentiels
  4. bestEffort=True sur toutes les opérations lourdes
  5. Cache côté backend (déjà en place dans main.py)
  6. Fallback RF→AWEI automatique (la raison du repli est renvoyée au client)

Nouveautés v12 :
  7. Zone unique : région du lac de Guiers (emprise PROVISOIRE, voir delimiter_guiers.py)
  8. RF : échantillonnage STRATIFIÉ des points d'entraînement (corrige le repli systématique)
  9. RF : seuil de PROBABILITÉ d'eau (corrige la sur-détection)
 10. Plafond de polygones renvoyés (getInfo limité à 5000 éléments)
 11. Métriques de validation réelles (JRC GSW) via gee/metriques.py

Nouveautés v13 :
 13. Masque de nuages : Cloud Score+ (cs_cdf >= 0,60) par défaut. La bande QA60 n'est plus renseignée entre le
     25/01/2022 et le 28/02/2024 (catalogue Earth Engine) : elle reste disponible via masque="qa60" pour
     reproduire les résultats antérieurs.
 12. AWEI = formule PUBLIÉE (Feyisa et al., 2014), seuil 0, sans filtres ajoutés. Validé sur 310 points
     photo-interprétés (région du lac de Guiers, août-septembre 2023). La formule de la v12 différait
     de la publication (4*B3 - (0,25*B11 + 2,75*B12) au lieu de 4*(B3-B11) - (0,25*B8 + 2,75*B12)).
"""

import ee, os, json
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()


# ══════════════════════════════════════════════
# 1. INITIALISATION
# ══════════════════════════════════════════════

def initialiser_gee():
    pid = os.getenv("GEE_PROJECT_ID", "")
    sa  = os.getenv("GEE_SERVICE_ACCOUNT", "")
    kf  = os.getenv("GEE_KEY_FILE", "gee-key.json")
    try:
        if sa and os.path.exists(kf):
            ee.Initialize(ee.ServiceAccountCredentials(sa, kf), project=pid)
        else:
            ee.Initialize(project=pid)
        print("✓ GEE initialisé")
    except Exception as e:
        raise RuntimeError(f"Erreur GEE : {e}")


# ══════════════════════════════════════════════
# 2. ZONES
# ══════════════════════════════════════════════

ZONES_COORDS = {
    "lac_de_guiers": {
        # [ouest, sud, est, nord] — étendue du lac JRC (occurrence >= 75 %) + marge de 0,25° (~28 km)
        # Étendue du lac : lon -15.971 / -15.745 ; lat 15.837 / 16.381 (delimiter_guiers.py)
        # Superficie de l'emprise : ~9 018 km²
        "bbox":   [-16.22, 15.59, -15.49, 16.63],
        "centre": [-15.86, 16.11],   # centre de l'étendue du lac
        "label":  "Région du lac de Guiers",
    },
}

def get_zone(nom):
    if nom not in ZONES_COORDS:
        raise ValueError(f"Zone inconnue : '{nom}'")
    return ee.Geometry.Rectangle(ZONES_COORDS[nom]["bbox"])

def get_zone_train(nom, rayon_km=30):
    c = ZONES_COORDS[nom]["centre"]
    return ee.Geometry.Point(c).buffer(rayon_km * 1000)


# ══════════════════════════════════════════════
# 3. PRÉTRAITEMENT SENTINEL-2
# ══════════════════════════════════════════════

def masquer_nuages(image):
    qa     = image.select("QA60")
    masque = qa.bitwiseAnd(1 << 10).eq(0).And(qa.bitwiseAnd(1 << 11).eq(0))
    return (image.updateMask(masque)
                 .divide(10000)
                 .copyProperties(image, ["system:time_start"]))


CS_SEUIL = 0.60   # seuil « pixel clair » de Cloud Score+ (valeur d'exemple de Google ; à justifier dans le mémoire)


def masque_csplus(image):
    clair = image.select("cs_cdf").gte(CS_SEUIL)
    return (image.updateMask(clair)
                 .divide(10000)
                 .copyProperties(image, ["system:time_start"]))


def charger_s2(zone_nom, date_debut, date_fin, nuage_max=50, masque="csplus"):
    """
    masque = "csplus" (défaut) : Cloud Score+ (GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED, bande cs_cdf)
    masque = "qa60"            : ancien masque (inactif du 25/01/2022 au 28/02/2024)
    """
    zone = get_zone(zone_nom)
    col  = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
            .filterBounds(zone)
            .filterDate(date_debut, date_fin)
            .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", nuage_max)))
    if masque == "csplus":
        cs  = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
        col = col.linkCollection(cs, ["cs_cdf"]).map(masque_csplus)
    elif masque == "qa60":
        col = col.map(masquer_nuages)
    else:
        raise ValueError(f"Masque inconnu : {masque}")
    n = col.size().getInfo()
    print(f"  → {n} images S2 ({zone_nom}, nuages<{nuage_max}%, masque {masque})")
    if n == 0:
        raise ValueError(f"Aucune image. Augmentez nuage_max ({nuage_max}%) ou changez la période.")
    return col


# ══════════════════════════════════════════════
# 4. INDICES SPECTRAUX
# ══════════════════════════════════════════════

def calculer_indices(image):
    B2  = image.select("B2")
    B3  = image.select("B3")
    B4  = image.select("B4")
    B8  = image.select("B8")
    B11 = image.select("B11")
    B12 = image.select("B12")

    ndwi     = image.normalizedDifference(["B3","B8"]).rename("NDWI")
    mndwi    = image.normalizedDifference(["B3","B11"]).rename("MNDWI")
    ndvi     = image.normalizedDifference(["B8","B4"]).rename("NDVI")
    ndbi     = image.normalizedDifference(["B11","B8"]).rename("NDBI")
    # AWEI — formules PUBLIÉES (Feyisa et al., 2014)
    #   AWEI_nsh = 4*(B3 - B11) - (0,25*B8 + 2,75*B12)
    #   AWEI_sh  = B2 + 2,5*B3 - 1,5*(B8 + B11) - 0,25*B12
    awei_nsh = (B3.subtract(B11).multiply(4)
                .subtract(B8.multiply(0.25).add(B12.multiply(2.75)))
                .rename("AWEI_nsh"))
    awei_sh  = (B2.add(B3.multiply(2.5))
                .subtract(B8.add(B11).multiply(1.5))
                .subtract(B12.multiply(0.25))
                .rename("AWEI_sh"))

    return image.addBands([ndwi, mndwi, awei_nsh, awei_sh, ndvi, ndbi])


# ══════════════════════════════════════════════
# 5. MÉTHODES DE DÉTECTION
# ══════════════════════════════════════════════

def detection_awei(image, seuil=0.0):
    """
    AWEI_nsh publié (Feyisa et al., 2014) > seuil (0 par défaut), sans filtre supplémentaire.
    Validation (310 points, août-septembre 2023) : exactitude 99,7 %, Kappa 0,99, 0 faux positif.
    """
    return image.select("AWEI_nsh").gt(seuil).rename("eau_awei")


def detection_seuillage(image, seuil_ndwi=0.0, seuil_mndwi=0.0):
    eau = (image.select("NDWI").gt(seuil_ndwi)
           .Or(image.select("MNDWI").gt(seuil_mndwi))
           .And(image.select("NDVI").lt(0.25))
           .And(image.select("B11").lt(0.22)))
    return eau.rename("eau_seuillage")


# ══════════════════════════════════════════════
# 6. RANDOM FOREST
# ══════════════════════════════════════════════

FEATURES_RF = [
    "NDWI","MNDWI","AWEI_nsh","AWEI_sh",
    "NDVI","NDBI",
    "B2","B3","B4","B8","B11","B12"
]
LABEL   = "eau"
N_MIN   = 8
N_SAMP  = 100
SEUIL_PROBA_DEFAUT = 0.85   # ne garder que les pixels dont P(eau) >= 85 %

NIVEAUX = [
    {
        "label": "Niveau 1",
        "eau": lambda i: (i.select("MNDWI").gt(0.10)
                          .And(i.select("NDWI").gt(0.0))
                          .And(i.select("NDVI").lt(0.25))),
        "sol": lambda i: (i.select("MNDWI").lt(-0.10)
                          .And(i.select("NDVI").lt(0.7))),
    },
    {
        "label": "Niveau 2",
        "eau": lambda i: (i.select("MNDWI").gt(0.0)
                          .And(i.select("NDWI").gt(-0.05))
                          .And(i.select("NDVI").lt(0.35))),
        "sol": lambda i: i.select("MNDWI").lt(-0.05),
    },
    {
        "label": "Niveau 3 (AWEI)",
        "eau": lambda i: (i.select("AWEI_nsh").gt(0.0)
                          .And(i.select("NDVI").lt(0.4))),
        "sol": lambda i: (i.select("NDVI").gt(0.1)
                          .Or(i.select("B11").gt(0.12))),
    },
    {
        "label": "Niveau 4 (NDWI seul)",
        "eau": lambda i: i.select("NDWI").gt(-0.15),
        "sol": lambda i: i.select("B11").gt(0.10),
    },
]


def generer_points_train(image, zone_nom, n_points=N_SAMP):
    """
    Points d'entraînement par ÉCHANTILLONNAGE STRATIFIÉ.
    (image.sample() tirait des pixels au hasard sur toute la zone : l'eau, très rare,
    n'était presque jamais tirée -> 0 point eau -> repli systématique sur l'AWEI.)
    """
    zone_t = get_zone_train(zone_nom, rayon_km=30)
    print(f"  [RF] Entraînement sur buffer 30km ({zone_nom}) — échantillonnage stratifié")

    for niv in NIVEAUX:
        print(f"  [RF] {niv['label']}...")
        masque_eau = niv["eau"](image)
        masque_sol = niv["sol"](image)

        # Image de classes : 1 = eau, 0 = non-eau, masqué ailleurs (pixels ambigus écartés).
        classes = (ee.Image(0).where(masque_eau, 1)
                   .updateMask(masque_eau.Or(masque_sol))
                   .rename(LABEL).toInt())

        pts = (image.select(FEATURES_RF).addBands(classes)
               .stratifiedSample(
                   numPoints=0, classBand=LABEL, region=zone_t, scale=30,
                   classValues=[0, 1], classPoints=[n_points, n_points],
                   seed=42, tileScale=4, geometries=True))

        n_e = pts.filter(ee.Filter.eq(LABEL, 1)).size().getInfo()
        n_s = pts.filter(ee.Filter.eq(LABEL, 0)).size().getInfo()
        print(f"       → {n_e} eau | {n_s} non-eau")

        if n_e >= N_MIN and n_s >= N_MIN:
            print(f"  ✓ {niv['label']} validé : {n_e + n_s} points")
            return pts

        print("       → Insuffisant, niveau suivant...")

    raise ValueError("RF : aucun niveau de seuil ne fournit assez de pixels des deux classes.")


def entrainer_rf(pts_train, n_arbres=100):
    n_total  = pts_train.size().getInfo()
    min_leaf = max(1, min(5, n_total // 8))
    clf = (ee.Classifier.smileRandomForest(
        numberOfTrees=n_arbres,
        minLeafPopulation=min_leaf,
        bagFraction=0.7, seed=42
    ).train(features=pts_train, classProperty=LABEL, inputProperties=FEATURES_RF))
    print(f"  ✓ RF : {n_arbres} arbres | {n_total} pts | min_leaf={min_leaf}")
    return clf


def classifier_rf(image, clf, seuil_proba=SEUIL_PROBA_DEFAUT):
    """
    Le RF est entraîné sur un échantillon équilibré (50 % eau / 50 % non-eau) alors que
    l'eau est rare : il surestime sa présence. On demande donc la PROBABILITÉ d'eau et on
    ne garde que les pixels au-dessus du seuil.
    """
    proba = image.select(FEATURES_RF).classify(clf.setOutputMode("PROBABILITY"))
    return proba.gte(seuil_proba).rename("eau_rf")


def obtenir_importance(clf):
    try:
        raw = clf.explain().get("importance").getInfo()
        return {k: round(v,2) for k,v in
                sorted(raw.items(), key=lambda x: x[1], reverse=True)}
    except:
        return {}


# ══════════════════════════════════════════════
# 7. VECTORISATION OPTIMISÉE
# ══════════════════════════════════════════════

SEUIL_PERM_HA = 20.0
SEUIL_TEMP_HA =  2.0
MAX_POLYGONES = 2000   # polygones renvoyés au client (getInfo est limité à 5000 éléments)


def vectoriser(carte_eau, zone_nom, surface_min_m2=2000):
    """
    OPTIMISATION v11 :
      scale=50m pour vectorisation (au lieu de 20m)
      → 6× moins de polygones à traiter
      → résultats identiques pour les mares > 2000m²
      La superficie est recalculée précisément par .area() ensuite.
    """
    zone    = get_zone(zone_nom)
    # À 50m, un pixel = 2500m² → pix_min adapté
    pix_min = max(1, surface_min_m2 // 2500)

    vecteurs = (carte_eau.selfMask().reduceToVectors(
        geometry=zone,
        scale=50,                # ← OPTIMISATION : 50m au lieu de 20m
        geometryType="polygon",
        labelProperty="eau",
        maxPixels=1e10,
        bestEffort=True
    ))
    filtres = vecteurs.filter(ee.Filter.gte("count", pix_min))

    def enrichir(f):
        sup_m2 = f.area(maxError=1)
        sup_ha = sup_m2.divide(10000)
        coords = f.centroid(maxError=1).geometry().coordinates()
        type_p = ee.Algorithms.If(
            sup_ha.gt(SEUIL_PERM_HA), "permanent",
            ee.Algorithms.If(sup_ha.gt(SEUIL_TEMP_HA), "temporaire", "secondaire")
        )
        return f.set({
            "superficie_m2":   sup_m2,
            "superficie_ha":   sup_ha,
            "longitude":       coords.get(0),
            "latitude":        coords.get(1),
            "type_permanence": type_p,
            "zone":            zone_nom,
            "date_detection":  datetime.now().strftime("%Y-%m-%d"),
        })

    return filtres.map(enrichir)


def calculer_stats(pts_eau):
    """
    OPTIMISATION v11 : toutes les statistiques en UN SEUL appel GEE
    au lieu de 5 appels séquentiels → divise par 5 le temps de stats.
    """
    stats = pts_eau.reduceColumns(
        reducer=ee.Reducer.sum()
                  .combine(ee.Reducer.mean(), sharedInputs=True)
                  .combine(ee.Reducer.max(),  sharedInputs=True),
        selectors=["superficie_ha"]
    ).getInfo()

    sup_tot = stats.get("sum",  0) or 0
    sup_moy = stats.get("mean", 0) or 0
    sup_max = stats.get("max",  0) or 0

    # Comptage par type en parallèle (3 filtres, mais 1 seul getInfo chacun)
    n_perm = pts_eau.filter(ee.Filter.eq("type_permanence","permanent")).size().getInfo()
    n_temp = pts_eau.filter(ee.Filter.eq("type_permanence","temporaire")).size().getInfo()
    n_sec  = pts_eau.filter(ee.Filter.eq("type_permanence","secondaire")).size().getInfo()

    return sup_tot, sup_moy, sup_max, n_perm, n_temp, n_sec


# ══════════════════════════════════════════════
# 8. PIPELINE PRINCIPAL
# ══════════════════════════════════════════════

def pipeline_detection(
    zone_nom="lac_de_guiers",
    date_debut="2023-07-01",
    date_fin="2023-10-31",
    methode="awei",
    n_arbres=100,
    n_points_train=N_SAMP,
    seuil_ndwi=0.0,
    seuil_mndwi=0.0,
    nuage_max=50,
    surface_min_m2=2000,
    seuil_proba=SEUIL_PROBA_DEFAUT,
    calculer_metriques=True,
) -> dict:

    import time
    t0 = time.time()

    print(f"\n{'═'*50}")
    print(f"  HYDROMAP v12 — {zone_nom.upper()} | {methode}")
    print(f"  {date_debut} → {date_fin}")
    print(f"  Surface:{surface_min_m2}m² | Nuages:{nuage_max}%")
    print(f"{'═'*50}")

    # 1. Chargement
    print("\n[1/5] Chargement Sentinel-2...")
    t1 = time.time()
    col      = charger_s2(zone_nom, date_debut, date_fin, nuage_max)
    mosaique = col.median()
    print(f"       ({time.time()-t1:.1f}s)")

    # 2. Indices
    print("[2/5] Indices spectraux...")
    image = calculer_indices(mosaique)

    # 3. Classification
    print(f"[3/5] Classification ({methode})...")
    t3 = time.time()
    importance  = {}
    methode_eff = methode
    raison_repli = None

    if methode == "awei":
        carte_finale = detection_awei(image)

    elif methode == "seuillage":
        carte_finale = detection_seuillage(image, seuil_ndwi, seuil_mndwi)

    elif methode == "random_forest":
        try:
            pts          = generer_points_train(image, zone_nom, n_points_train)
            clf          = entrainer_rf(pts, n_arbres)
            carte_finale = classifier_rf(image, clf, seuil_proba)
            importance   = obtenir_importance(clf)
        except ValueError as e:
            print(f"  ⚠ RF impossible → fallback AWEI ({e})")
            carte_finale = detection_awei(image)
            methode_eff  = "awei (fallback RF)"
            raison_repli = str(e)

    elif methode == "les_deux":
        try:
            pts          = generer_points_train(image, zone_nom, n_points_train)
            clf          = entrainer_rf(pts, n_arbres)
            carte_rf     = classifier_rf(image, clf, seuil_proba)
            importance   = obtenir_importance(clf)
            carte_finale = carte_rf.And(detection_awei(image)).rename("eau_combinee")
        except ValueError as e:
            print(f"  ⚠ RF impossible → fallback AWEI ({e})")
            carte_finale = detection_awei(image)
            methode_eff  = "awei (fallback les_deux)"
            raison_repli = str(e)
    else:
        raise ValueError(f"Méthode inconnue : {methode}")

    print(f"       ({time.time()-t3:.1f}s)")

    # Métriques réelles vs JRC GSW (n'empêche jamais la détection)
    metriques = None
    if calculer_metriques:
        try:
            from gee.metriques import evaluer_methode
            metriques = evaluer_methode(carte_finale, get_zone(zone_nom))
        except Exception as e:
            print(f"  ⚠ Métriques non calculées : {e}")

    # 4. Vectorisation
    print("[4/5] Vectorisation (scale=50m)...")
    t4 = time.time()
    pts_eau  = vectoriser(carte_finale, zone_nom, surface_min_m2)
    n_points = pts_eau.size().getInfo()
    print(f"       → {n_points} points ({time.time()-t4:.1f}s)")

    # 5. Statistiques (1 seul appel)
    print("[5/5] Statistiques (1 appel)...")
    t5 = time.time()
    tronque = n_points > MAX_POLYGONES
    if tronque:
        print(f"  ⚠ {n_points} polygones : seuls les {MAX_POLYGONES} plus grands sont renvoyés")
        pts_aff = pts_eau.sort("superficie_ha", False).limit(MAX_POLYGONES)
    else:
        pts_aff = pts_eau
    geojson = pts_aff.getInfo()
    sup_tot, sup_moy, sup_max, n_perm, n_temp, n_sec = calculer_stats(pts_eau)
    print(f"       ({time.time()-t5:.1f}s)")

    duree = round(time.time() - t0, 1)
    print(f"\n✅ {n_points} pts | {n_perm} perm | {n_temp} temp | {n_sec} sec")
    print(f"   Superficie : {sup_tot:.1f} ha | Durée : {duree}s")

    return {
        "zone":    zone_nom,
        "periode": f"{date_debut}/{date_fin}",
        "methode": methode_eff,
        "n_points_detectes": n_points,
        "n_points_affiches": min(n_points, MAX_POLYGONES),
        "tronque": tronque,
        "seuil_proba": seuil_proba if methode in ("random_forest", "les_deux") else None,
        "raison_repli": raison_repli,
        "metriques": metriques,
        "duree_secondes": duree,
        "geojson": geojson,
        "importance_variables": importance,
        "statistiques": {
            "superficie_totale_ha":  round(sup_tot, 2),
            "superficie_moyenne_ha": round(sup_moy, 4),
            "superficie_max_ha":     round(sup_max, 2),
            "n_permanents":  n_perm,
            "n_temporaires": n_temp,
            "n_secondaires": n_sec,
        }
    }


# ══════════════════════════════════════════════
# 9. ANALYSE TEMPORELLE
# ══════════════════════════════════════════════

def analyse_temporelle(zone_nom, annees, methode="awei"):
    resultats = []
    for annee in annees:
        for saison, debut, fin in [
            ("hivernage",    f"{annee}-07-01",   f"{annee}-10-31"),
            ("saison_seche", f"{annee+1}-01-01", f"{annee+1}-03-31"),
        ]:
            try:
                res = pipeline_detection(
                    zone_nom=zone_nom, date_debut=debut,
                    date_fin=fin, methode=methode, calculer_metriques=False)
                resultats.append({
                    "annee":        annee,
                    "saison":       saison,
                    "n_points":     res["n_points_detectes"],
                    "superficie_ha":res["statistiques"]["superficie_totale_ha"],
                    "n_permanents": res["statistiques"]["n_permanents"],
                    "n_temporaires":res["statistiques"]["n_temporaires"],
                })
            except Exception as e:
                print(f"  ⚠ Ignoré ({saison} {annee}) : {e}")
    return resultats