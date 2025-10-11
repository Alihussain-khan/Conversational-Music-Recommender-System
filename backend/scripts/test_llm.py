import ollama
OLLAMA_HOST = "https://ollama.ux.uis.no"
OLLAMA_MODEL = "llama3.3:70b"
OLLAMA_API_KEY = "sk-2a2fe04a0dda4c43894c3de91826fd6c"

client = ollama.Client(
    host=OLLAMA_HOST,
    headers={"Authorization": f"Bearer {OLLAMA_API_KEY}"},
)
print("✅ Client instantiated")

resp = client.generate(
    model=OLLAMA_MODEL,
    prompt="Say hello in one short sentence.",
    stream=False,                      # <-- top-level
    options={"temperature": 0.0, "num_predict": 50},   # <-- model options
)
print("LLM Response:", resp.get("response", "<no response field>"))
