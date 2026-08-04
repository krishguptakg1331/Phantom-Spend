from auth import create_access_token
import requests

token = create_access_token(data={"sub": "123e4567-e89b-12d3-a456-426614174000"})
res = requests.get("http://localhost:8000/api/regions?provider=gcp", headers={"Authorization": f"Bearer {token}"})
print(res.status_code, res.text[:200])
