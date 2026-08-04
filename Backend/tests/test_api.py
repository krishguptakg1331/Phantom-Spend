import requests
token = "NOT_NEEDED_FOR_THIS_TEST"
res = requests.get("http://localhost:8000/api/regions?provider=gcp")
print(res.status_code, res.text[:200])
