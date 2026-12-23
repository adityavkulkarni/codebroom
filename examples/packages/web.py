import requests
try:
    r = requests.get("http://127.0.0.1:8765/sales.csv", timeout=5)
    print(r.status_code, r.text)
    print(requests.post("http://127.0.0.1:8765/x", json={"a": 1}, timeout=5).status_code)
    requests.get("http://127.0.0.1:1/", timeout=2)
except requests.RequestException as e:
    print(type(e).__name__)
