# backend/scripts/sim_client.py
import requests, sys, json

URL = "http://127.0.0.1:6000/simulate"
SID = "u1"

def send(msg):
    r = requests.post(URL, json={"session_id": SID, "message": msg})
    print("User:", msg)
    print("Agent:", r.json(), "\n")

send("add Beyoncé: Crazy In Love")
send("recommend")
send("pick 1 2")
send("view")
send("make a chill lofi study playlist for 30 minutes")
