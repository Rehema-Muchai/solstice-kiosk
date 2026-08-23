import subprocess
import sys
import os

def main():
    # Start the FastAPI server as a subprocess
    port = os.environ.get('PORT', '8000')
    api_process = subprocess.Popen([
        sys.executable, '-m', 'uvicorn', 'main:app',
        '--host', '0.0.0.0',
        '--port', port
    ])
    
    # Start the worker
    worker_process = subprocess.Popen([
        sys.executable, 'simulate_vendor.py'
    ])
    
    # Wait for both processes
    api_process.wait()
    worker_process.wait()

if __name__ == '__main__':
    main()