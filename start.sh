   #!/bin/bash
   # Start the FastAPI web server in the background
   uvicorn main:app --host 0.0.0.0 --port $PORT &
   
   # Start the Redis Worker in the foreground
   python simulate_vendor.py