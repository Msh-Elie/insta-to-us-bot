"""Envoi à GeeLark pour publication sur le compte Instagram US (API ouverte GeeLark).

Variables d'environnement (à définir dans Render) :
    GEELARK_TOKEN     token API (client GeeLark > menu GeeHub)
    (les cloud phones de chaque modèle sont dans modeles.json)

Étapes :
  1. POST /open/v1/upload/getUrl        -> uploadUrl (valable 30 min) + resourceUrl
  2. PUT  <uploadUrl> avec le fichier   -> la vidéo est hébergée chez GeeLark (3 jours)
  3. POST /open/v1/rpa/task/instagramPubReels       -> réel vidéo
     POST /open/v1/rpa/task/instagramPubReelsImages -> carrousel de photos (publishPost=true)
"""

import hashlib
import os
import time
import uuid
from pathlib import Path

import requests

BASE = "https://openapi.geelark.com/open/v1"
TOKEN = os.getenv("GEELARK_TOKEN", "")      # token OU API Key (GeeHub)
APP_ID = os.getenv("GEELARK_APP_ID", "")    # si renseigné : authentification par clé (API Key + AppId)
PHONE_ID = os.getenv("GEELARK_PHONE_ID", "")
DELAI_PUBLICATION = int(os.getenv("GEELARK_DELAY_SECONDS", "300"))  # 1re publication 5 min après la création de la tâche
ECART_COMPTES = int(os.getenv("GEELARK_STAGGER_SECONDS", "600"))
NB_VIDEOS_PRECHAUFFAGE = int(os.getenv("GEELARK_WARMUP_VIDEOS", "100"))
DELAI_PRECHAUFFAGE = int(os.getenv("GEELARK_WARMUP_DELAY_SECONDS", "60"))     # puis 10 min d'écart entre chaque compte


class GeeLarkError(RuntimeError):
    pass


def est_configure() -> bool:
    return bool(TOKEN)


def entetes(trace_id: str | None = None, ts: int | None = None) -> dict:
    trace_id = trace_id or str(uuid.uuid4())
    if not APP_ID:  # authentification par token
        return {"Content-Type": "application/json", "traceId": trace_id, "Authorization": f"Bearer {TOKEN}"}
    # authentification par clé : sign = SHA256(AppId + traceId + ts + nonce + ApiKey) en hexa majuscules
    ts = str(ts if ts is not None else int(time.time() * 1000))
    nonce = trace_id[:6]
    sign = hashlib.sha256(f"{APP_ID}{trace_id}{ts}{nonce}{TOKEN}".encode()).hexdigest().upper()
    return {"Content-Type": "application/json", "appId": APP_ID, "traceId": trace_id,
            "ts": ts, "nonce": nonce, "sign": sign}


def _post(chemin: str, payload: dict) -> dict:
    headers = entetes()
    r = requests.post(f"{BASE}{chemin}", json=payload, headers=headers, timeout=60)
    r.raise_for_status()
    body = r.json()
    if body.get("code") != 0:
        raise GeeLarkError(f"GeeLark {chemin} -> code {body.get('code')} : {body.get('msg')}")
    return body.get("data") or {}


def envoyer_fichier(fichier: Path) -> str:
    """Héberge un fichier (photo ou vidéo) chez GeeLark et renvoie son resourceUrl."""
    ext = fichier.suffix.lstrip(".").lower() or "mp4"
    data = _post("/upload/getUrl", {"fileType": ext})
    with fichier.open("rb") as f:
        r = requests.put(data["uploadUrl"], data=f, timeout=600)
    if r.status_code != 200:
        raise GeeLarkError(f"Échec de l'envoi de {fichier.name} (HTTP {r.status_code})")
    return data["resourceUrl"]


envoyer_video = envoyer_fichier


def envoyer_medias(medias: list) -> list:
    """Héberge tous les médias une seule fois ; les URLs servent ensuite pour tous les comptes (valables 3 jours)."""
    return [envoyer_fichier(m) for m in medias]


def creer_tache(type_post: str, urls: list, caption: str, phone_id: str, quand: int, nom: str) -> str:
    """Crée la tâche de publication sur un cloud phone. type_post : "reel" ou "carrousel". Renvoie l'ID de tâche."""
    base = {"name": nom[:128], "scheduleAt": int(quand), "id": phone_id, "description": caption[:2200]}
    if type_post == "reel":
        data = _post("/rpa/task/instagramPubReels", {**base, "video": urls[:1]})
    else:
        data = _post("/rpa/task/instagramPubReelsImages", {**base, "image": urls[:10], "publishPost": True})
    return str(data.get("taskId", "?"))


def creer_tache_prechauffage(phone_id: str, quand: int, nom: str,
                            browse_video: int = NB_VIDEOS_PRECHAUFFAGE) -> str:
    """Lance le préchauffage Instagram natif GeeLark sur un cloud phone."""
    if not 1 <= int(browse_video) <= 100:
        raise ValueError("Le nombre de vidéos doit être compris entre 1 et 100.")
    payload = {
        "name": nom[:128],
        "scheduleAt": int(quand),
        "id": str(phone_id),
        "browseVideo": int(browse_video),
    }
    for tentative, attente in enumerate((0, 2, 4, 8), start=1):
        if attente:
            time.sleep(attente)
        try:
            data = _post("/rpa/task/instagramWarmup", payload)
            break
        except GeeLarkError as exc:
            if "40007" not in str(exc) or tentative == 4:
                raise
    task_id = data.get("taskId")
    if not task_id:
        raise GeeLarkError("GeeLark n'a pas renvoyé d'identifiant de tâche de préchauffage.")
    return str(task_id)
