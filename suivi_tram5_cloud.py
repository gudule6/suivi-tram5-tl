import os
import json
import datetime as dt
from zoneinfo import ZoneInfo
import requests
import pandas as pd

API_TOKEN = os.environ["OPENTRANSPORT_API_TOKEN"]
URL_API = "https://api.opentransportdata.swiss/la/gtfs-sa?format=json"

NTFY_TOPIC = "suivi_tram5_x92k4"

ARCHIVE_JSONL = "data/tl_lausanne_alerts.jsonl"
ARCHIVE_CSV = "data/tl_lausanne_alerts.csv"
TRAM5_CSV = "data/tram5_incidents.csv"

os.makedirs("data", exist_ok=True)
headers = {"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"}
TZ_CH = ZoneInfo("Europe/Zurich")

def get_fr(obj, camel_key, snake_key):
    block = obj.get(camel_key) or obj.get(snake_key) or {}
    translations = block.get("translation", [])
    for t in translations:
        if t.get("language") == "fr" and t.get("text"):
            return t["text"].strip()
    return translations[0]["text"].strip() if translations and translations[0].get("text") else ""

def parse_active_period(alert):
    periods = alert.get("activePeriod") or alert.get("active_period") or []
    if not periods:
        return "", ""
    p = periods[0]
    start_ts = p.get("start")
    end_ts = p.get("end")
    debut = dt.datetime.fromtimestamp(int(start_ts), tz=TZ_CH).strftime("%Y-%m-%d %H:%M") if start_ts else ""
    fin = dt.datetime.fromtimestamp(int(end_ts), tz=TZ_CH).strftime("%Y-%m-%d %H:%M") if end_ts else ""
    return debut, fin

def envoyer_alerte_ntfy(rec):
    if not NTFY_TOPIC:
        return

    # Titre en gras (le titre officiel TL, sinon un titre par défaut)
    titre_notif = rec["titre_fr"] or f"Incident Tram 5 ({rec['cause']})"

    # Corps du message (le détail s'il existe, puis la cause et la période)
    lignes = []
    if rec.get("detail_fr"):
        lignes.append(rec["detail_fr"])
    lignes.append(f"Cause : {rec['cause']}")
    lignes.append(f"Période : {rec['debut_perturbation']} -> {rec['fin_perturbation'] or 'Indéterminée'}")
    msg = "\n".join(lignes)

    # Envoi en JSON (gère parfaitement les accents et les apostrophes)
    payload = {
        "topic": NTFY_TOPIC,
        "title": titre_notif,
        "message": msg,
        "priority": 4,
        "tags": ["tram", "warning"],
    }
    requests.post("https://ntfy.sh", json=payload, timeout=10)

def main():
    seen = set()
    if os.path.exists(ARCHIVE_JSONL):
        with open(ARCHIVE_JSONL, "r", encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                seen.add((rec.get("alert_id"), rec.get("titre_fr"), rec.get("detail_fr")))

    r = requests.get(URL_API, headers=headers, timeout=25)
    r.raise_for_status()
    entities = r.json().get("entity", [])

    now_ch = dt.datetime.now(TZ_CH).strftime("%Y-%m-%d %H:%M:%S")
    nouveaux_tl = []

    mots_horaire = ("13 décembre", "changement d'horaire", "nouveau terminus")

    for ent in entities:
        alert = ent.get("alert", {})
        informed = alert.get("informedEntity") or alert.get("informed_entity") or []

        agencies = [str(ie.get("agencyId") or ie.get("agency_id") or "") for ie in informed]
        routes = [str(ie.get("routeId") or ie.get("route_id") or "") for ie in informed if (ie.get("routeId") or ie.get("route_id"))]

        has_route_t5 = any(rt.upper().startswith("91-5-N-") for rt in routes)
        is_agency_tl = any(a == "151" or a.endswith(":151") for a in agencies)

        if not (is_agency_tl or has_route_t5):
            continue

        titre_fr = get_fr(alert, "headerText", "header_text")
        detail_fr = get_fr(alert, "descriptionText", "description_text")

        key = (ent.get("id", ""), titre_fr, detail_fr)
        if key in seen:
            continue

        cause = str(alert.get("cause", "")).upper()
        debut_ch, fin_ch = parse_active_period(alert)
        blob_fr = f"{titre_fr} {detail_fr}".lower()

        is_tram5 = has_route_t5
        is_planifie = (
            cause == "CONSTRUCTION"
            or any(k in blob_fr for k in mots_horaire)
        )

        rec = {
            "captured_at": now_ch,
            "alert_id": ent.get("id", ""),
            "is_tram5": is_tram5,
            "is_incident_tram5": is_tram5 and not is_planifie,
            "cause": cause,
            "debut_perturbation": debut_ch,
            "fin_perturbation": fin_ch,
            "routes": ",".join(dict.fromkeys(routes)),
            "titre_fr": titre_fr,
            "detail_fr": detail_fr,
        }
        nouveaux_tl.append(rec)
        seen.add(key)

        if rec["is_incident_tram5"]:
            try:
                envoyer_alerte_ntfy(rec)
            except Exception as e:
                print(f"Erreur envoi ntfy : {e}")

    if nouveaux_tl:
        with open(ARCHIVE_JSONL, "a", encoding="utf-8") as f:
            for rec in nouveaux_tl:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        df_all = pd.read_json(ARCHIVE_JSONL, lines=True)
        df_all.to_csv(ARCHIVE_CSV, index=False, encoding="utf-8-sig")
        df_all[df_all["is_incident_tram5"]].to_csv(TRAM5_CSV, index=False, encoding="utf-8-sig")
        print(f"{len(nouveaux_tl)} nouvelle(s) alerte(s) TL enregistrée(s).")
    else:
        print("Aucune nouvelle alerte TL.")

if __name__ == "__main__":
    main()
