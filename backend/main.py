"""
main.py — HydroMap Sénégal v12 (zone unique : lac de Guiers)
CORS mis à jour pour accepter le domaine Vercel.
Remplacez 'hydromap-senegal.vercel.app' par votre vraie URL Vercel.
"""

import os, time
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from typing import Literal
from dotenv import load_dotenv

load_dotenv()

_gee_ok          = False
_cache_detection: dict = {}
_cache_temporel:  dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _gee_ok
    print("\n" + "="*50)
    print("  HYDROMAP v11 PRODUCTION")
    print("="*50)
    try:
        import ee
        pid = os.getenv("GEE_PROJECT_ID", "")
        sa  = os.getenv("GEE_SERVICE_ACCOUNT", "")
        kf  = os.getenv("GEE_KEY_FILE", "gee-key.json")

        if sa and os.path.exists(kf):
            # Mode production : compte de service
            creds = ee.ServiceAccountCredentials(sa, kf)
            ee.Initialize(creds, project=pid)
            print(f"✓ GEE connecté (compte de service : {sa})")
        elif pid:
            # Mode développement local
            ee.Initialize(project=pid)
            print("✓ GEE connecté (token local)")
        else:
            ee.Initialize()
            print("✓ GEE connecté")

        _gee_ok = True
    except Exception as e:
        print(f"⚠ GEE non connecté : {e}")
        print("  → Vérifiez GEE_PROJECT_ID et gee-key.json sur Render")

    print("✓ API prête")
    print("="*50 + "\n")
    yield
    print("Arrêt API...")


app = FastAPI(
    title="HydroMap Sénégal API",
    version="12.0.0",
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    lifespan=lifespan,
)

# ── CORS ouvert (Vercel génère des URL de prévisualisation dynamiques) ──
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,   # doit être False avec allow_origins=["*"]
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Schémas ────────────────────────────────────
class RequeteDetection(BaseModel):
    zone:           Literal["lac_de_guiers"] = "lac_de_guiers"
    date_debut:     str   = "2023-07-01"
    date_fin:       str   = "2023-10-31"
    methode:        Literal["awei","random_forest","seuillage","les_deux"] = "awei"
    n_arbres:       int   = Field(default=100, ge=10, le=300)
    n_points_train: int   = Field(default=100, ge=20, le=300)
    seuil_ndwi:     float = Field(default=0.0, ge=-1.0, le=1.0)
    seuil_mndwi:    float = Field(default=0.0, ge=-1.0, le=1.0)
    nuage_max:      int   = Field(default=50, ge=5, le=90)
    surface_min_m2: int   = Field(default=2000, ge=400, le=50000)
    seuil_proba:    float = Field(default=0.85, ge=0.5, le=0.99)


class RequeteTemporelle(BaseModel):
    zone:    str       = "lac_de_guiers"
    annees:  list[int] = [2021, 2022, 2023]
    methode: str       = "awei"


# ── Routes ─────────────────────────────────────
@app.get("/")
def racine():
    return {"app":"HydroMap Sénégal","version":"12.0.0","status":"ok","docs":"/api/docs"}


@app.get("/api/health")
def sante():
    return {
        "status":           "ok",
        "gee_connecte":     _gee_ok,
        "cache_detection":  len(_cache_detection),
        "cache_temporel":   len(_cache_temporel),
    }


@app.get("/api/zones")
def zones():
    return {
        "lac_de_guiers": {"label": "Région du lac de Guiers", "centre": [16.11, -15.86]},
    }


@app.post("/api/detection")
async def detection(req: RequeteDetection):
    if not _gee_ok:
        raise HTTPException(503, "GEE non connecté.")

    cle = (f"{req.zone}_{req.date_debut}_{req.date_fin}_"
           f"{req.methode}_{req.n_arbres}_{req.surface_min_m2}_{req.nuage_max}_{req.seuil_proba}")

    if cle in _cache_detection:
        print("  → Cache hit détection")
        return _cache_detection[cle]

    try:
        from gee.gee_processor import pipeline_detection
        res = pipeline_detection(
            zone_nom=req.zone, date_debut=req.date_debut,
            date_fin=req.date_fin, methode=req.methode,
            n_arbres=req.n_arbres, n_points_train=req.n_points_train,
            seuil_ndwi=req.seuil_ndwi, seuil_mndwi=req.seuil_mndwi,
            nuage_max=req.nuage_max, surface_min_m2=req.surface_min_m2,
            seuil_proba=req.seuil_proba,
        )
        _cache_detection[cle] = res
        return res
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"Erreur pipeline : {e}")


@app.post("/api/temporel")
async def temporel(req: RequeteTemporelle):
    if not _gee_ok:
        raise HTTPException(503, "GEE non connecté.")

    resultats = []
    for annee in sorted(set(req.annees)):
        for saison, debut, fin in [
            ("hivernage",    f"{annee}-07-01",   f"{annee}-10-31"),
            ("saison_seche", f"{annee+1}-01-01", f"{annee+1}-03-31"),
        ]:
            cle = f"{req.zone}_{annee}_{saison}_{req.methode}"
            if cle in _cache_temporel:
                resultats.append(_cache_temporel[cle])
                continue
            try:
                from gee.gee_processor import pipeline_detection
                res = pipeline_detection(
                    zone_nom=req.zone, date_debut=debut, date_fin=fin,
                    methode=req.methode, nuage_max=50, surface_min_m2=2000,
                    calculer_metriques=False,
                )
                pt = {
                    "annee":annee, "saison":saison,
                    "n_points":    res["n_points_detectes"],
                    "superficie_ha":res["statistiques"]["superficie_totale_ha"],
                    "n_permanents": res["statistiques"]["n_permanents"],
                    "n_temporaires":res["statistiques"]["n_temporaires"],
                }
                _cache_temporel[cle] = pt
                resultats.append(pt)
            except Exception as e:
                print(f"  ⚠ {saison} {annee} : {e}")
                resultats.append({
                    "annee":annee,"saison":saison,
                    "n_points":0,"superficie_ha":0.0,
                    "n_permanents":0,"n_temporaires":0,
                })

    return {"zone":req.zone,"annees":req.annees,
            "methode":req.methode,"resume":resultats}


@app.get("/api/export/geojson/{zone}/{date_debut}/{date_fin}")
async def export_geojson(zone:str, date_debut:str, date_fin:str):
    import io, json
    from fastapi.responses import StreamingResponse
    res = next((v for k,v in _cache_detection.items()
                if k.startswith(f"{zone}_{date_debut}_{date_fin}_")), None)
    if not res:
        raise HTTPException(404, "Lancez d'abord une détection.")
    return StreamingResponse(
        io.BytesIO(json.dumps(res["geojson"],indent=2,ensure_ascii=False).encode()),
        media_type="application/geo+json",
        headers={"Content-Disposition":
                 f"attachment; filename=hydromap_{zone}_{date_debut}.geojson"}
    )


@app.get("/api/export/csv/{zone}/{date_debut}/{date_fin}")
async def export_csv(zone:str, date_debut:str, date_fin:str):
    import io
    from fastapi.responses import StreamingResponse
    res = next((v for k,v in _cache_detection.items()
                if k.startswith(f"{zone}_{date_debut}_{date_fin}_")), None)
    if not res:
        raise HTTPException(404, "Lancez d'abord une détection.")
    features = res["geojson"].get("features",[])
    head = "id,latitude,longitude,superficie_m2,superficie_ha,type_permanence,zone,date"
    rows = [",".join([str(i+1),
        str(round(f["properties"].get("latitude",0),6)),
        str(round(f["properties"].get("longitude",0),6)),
        str(round(f["properties"].get("superficie_m2",0),1)),
        str(round(f["properties"].get("superficie_ha",0),4)),
        str(f["properties"].get("type_permanence","")),
        str(f["properties"].get("zone","")),
        str(f["properties"].get("date_detection","")),
    ]) for i,f in enumerate(features)]
    return StreamingResponse(
        io.BytesIO("\n".join([head]+rows).encode()),
        media_type="text/csv",
        headers={"Content-Disposition":
                 f"attachment; filename=hydromap_{zone}_{date_debut}.csv"}
    )


@app.delete("/api/cache")
def vider_cache():
    n1,n2 = len(_cache_detection),len(_cache_temporel)
    _cache_detection.clear()
    _cache_temporel.clear()
    return {"message":f"Caches vidés ({n1} détection + {n2} temporel)"}