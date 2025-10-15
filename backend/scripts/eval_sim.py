import requests, time, json, os, sys
from datetime import datetime

SIM_URL = os.getenv("SIM_URL", "http://127.0.0.1:6000/simulate")
OUT_DIR = os.getenv("SIM_LOG_DIR", "logs")
SESSION_ID = os.getenv("SIM_SESSION", "eval1")

# Define a scenario (commands + NL)
SCENARIO = [
    "view",
    "add Beyoncé: Crazy In Love",
    "add Britney Spears: Toxic",
    "recommend",
    "pick 1 2",
    "view",
    "summary",
    "make a chill lofi study playlist for 30 minutes",
    "view"
]

def send(msg: str) -> dict:
    t0 = time.perf_counter()
    r = requests.post(SIM_URL, json={"session_id": SESSION_ID, "message": msg}, timeout=25)
    dt = time.perf_counter() - t0
    try:
        data = r.json()
    except Exception:
        data = {"status":"error","error":"non_json","raw":r.text}
    # Attach transport-level info
    data["_http_status"] = r.status_code
    data["_transport_ms"] = round(dt*1000, 1)
    data["_message"] = msg
    data["_ts"] = datetime.utcnow().isoformat() + "Z"
    return data

def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    out_path = os.path.join(OUT_DIR, f"{SESSION_ID}_{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.jsonl")
    ok, total, latencies = 0, 0, []

    with open(out_path, "w", encoding="utf-8") as f:
        for msg in SCENARIO:
            total += 1
            data = send(msg)
            # success = HTTP 200 and status ok
            success = (data.get("_http_status") == 200 and data.get("status") == "ok")
            if success:
                ok += 1
                lat = data.get("latency_ms") or data.get("_transport_ms")
                if isinstance(lat, (int, float)): latencies.append(lat)
            f.write(json.dumps(data, ensure_ascii=False) + "\n")
            # Pretty console line
            print(f"→ {msg}")
            if success:
                print(f"  ✓ ({data.get('latency_ms','?')} ms) {data.get('reply_text')[:100]}")
            else:
                print(f"  ✗ http={data.get('_http_status')} status={data.get('status')} err={data.get('error') or data.get('detail')}")
            print()

    avg_lat = round(sum(latencies)/len(latencies), 1) if latencies else None
    print("=== EVAL SUMMARY ===")
    print(f"Session:  {SESSION_ID}")
    print(f"Turns:    {total}")
    print(f"Success:  {ok}/{total}")
    print(f"Avg ms:   {avg_lat if avg_lat is not None else '-'}")
    print(f"Log:      {out_path}")

if __name__ == "__main__":
    # Optional: allow passing custom messages via args:
    #   python eval_sim.py "add Coldplay: Yellow" "recommend" "pick 1"
    if len(sys.argv) > 1:
        SCENARIO[:] = sys.argv[1:]
    main()
