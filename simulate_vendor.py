# simulate_vendor.py
import redis
import json
import requests
import time

# Connect to Cloud Redis (Paste your Upstash TCP URL below)
import os

# If REDIS_URL is in the cloud environment, use it. Otherwise, use your local Upstash URL.
REDIS_URL = os.getenv("REDIS_URL", "rediss://default:gQAAAAAAAihyAAIgcDIyNjdkMTJmODhmOWQ0ZGFkOWRhODI1NzdmM2NlMzEwOQ@calm-fowl-141426.upstash.io:6379")
redis_client = redis.from_url(REDIS_URL, decode_responses=True)


print("Vendor Worker: Listening for print jobs in Redis...")

while True:
    # FIX: Use rpop instead of brpop to prevent cloud socket timeouts
    message = redis_client.rpop('print_queue')
    
    if message:
        job = json.loads(message)
        qr_code = job['qr_code']
        
        print(f"Vendor Worker: Printing badge for {qr_code}...")
        time.sleep(2) # Simulate physical printing time
        print(f"Vendor Worker: Print complete! Sending webhook...")
        
        # Send the webhook callback to our FastAPI app
        response = requests.post("http://127.0.0.1:8000/api/webhook/print-complete", json={
            "qr_code": qr_code,
            "success": True
        })
        print(f"Vendor Worker: Webhook acknowledged with status {response.status_code}")
    else:
        # No message in queue, wait 2 seconds before checking again
        time.sleep(2)

