import os, requests, json

BASE_URL = "https://ollama.ux.uis.no/api/v1"
API_KEY  = os.getenv("LLM_API_KEY", "sk-86cde045853541aa821d8c84600b67a7")

headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

data = {
    "model": "llama3.3:70b",
    "messages": [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "Say 'pong' if you hear me."}
    ],
    "temperature": 0.0,
    "stream": False
}

r = requests.post(f"{BASE_URL}/chat/completions", headers=headers, json=data)
print(r.status_code)
print(json.dumps(r.json(), indent=2))
