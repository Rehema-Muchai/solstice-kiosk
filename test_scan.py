import requests

response = requests.post("http://127.0.0.1:8000/api/scan", json={"qr_code": "ATT001"})
print(response.json())