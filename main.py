# main.py
import sqlite3
import redis
import json
import threading
import time
import requests
import os
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

# Initialize FastAPI
app = FastAPI(title="Solstice Events Kiosk")

# Connect to Cloud Redis
REDIS_URL = os.getenv("REDIS_URL", "rediss://default:gQAAAAAAAihyAAIgcDIyNjdkMTJmODhmOWQ0ZGFkOWRhODI1NzdmM2NlMzEwOQ@calm-fowl-141426.upstash.io:6379")
redis_client = redis.from_url(REDIS_URL, decode_responses=True)

# ==============================================================================
# DEPRECATED: Removed per Day 4 Pivot.
# This synchronous blocking call was replaced by the Redis queue model.
# ==============================================================================
# @app.post("/api/scan-sync")
# def scan_attendee_sync(qr_code: str):
#     # OLD LOGIC: Waited synchronously for the vendor API to print
#     # response = requests.post("http://vendor-api/print", json={"qr": qr_code})
#     # if response.status_code == 200: ...
#     pass
# ==============================================================================

# Database Setup (SQLite creates 'kiosk.db' automatically)
def get_db():
    return sqlite3.connect('kiosk.db', check_same_thread=False)

def init_db():
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS attendees (
            qr_code TEXT PRIMARY KEY,
            name TEXT,
            status TEXT DEFAULT 'NOT_CHECKED_IN'
        )
    ''')
    # Seed the 3 required test attendees
    cursor.execute("INSERT OR IGNORE INTO attendees (qr_code, name) VALUES ('ATT001', 'Alice Smith')")
    cursor.execute("INSERT OR IGNORE INTO attendees (qr_code, name) VALUES ('ATT002', 'Bob Jones')")
    cursor.execute("INSERT OR IGNORE INTO attendees (qr_code, name) VALUES ('ATT003', 'Charlie Brown')")
    conn.commit()
    conn.close()

init_db()

# Data Models
class ScanRequest(BaseModel):
    qr_code: str

class WebhookPayload(BaseModel):
    qr_code: str
    success: bool

# 1. THE NEW ASYNC SCAN ENDPOINT
@app.post("/api/scan")
def scan_attendee(req: ScanRequest):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT status FROM attendees WHERE qr_code = ?", (req.qr_code,))
    row = cursor.fetchone()
    
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Attendee not found")
        
    current_status = row[0]
    
    # DUPLICATE PROTECTION: Reject if already checked in
    if current_status == 'CHECKED_IN':
        conn.close()
        return {"message": "Error: Attendee already checked in. Duplicate scan rejected."}
        
    # Reject if already pending (prevents queue spam)
    if current_status == 'PENDING':
        conn.close()
        return {"message": "Status: Print job is already pending. Please wait."}

    # Update status to PENDING and push to Redis Queue
    cursor.execute("UPDATE attendees SET status = 'PENDING' WHERE qr_code = ?", (req.qr_code,))
    conn.commit()
    conn.close()
    
    # Publish to Message Queue
    redis_client.lpush('print_queue', json.dumps({"qr_code": req.qr_code}))
    
    return {"message": "Status: Pending. Badge is printing..."}

# 2. THE WEBHOOK ENDPOINT (Receives callback from vendor)
@app.post("/api/webhook/print-complete")
def print_complete_webhook(payload: WebhookPayload):
    if not payload.success:
        return {"message": "Print failed, status remains PENDING."}

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT status FROM attendees WHERE qr_code = ?", (payload.qr_code,))
    row = cursor.fetchone()
    
    if not row:
        conn.close()
        raise HTTPException(status_code=404, detail="Attendee not found")

    # IDEMPOTENCY: Safely ignore duplicate or out-of-order webhooks
    if row[0] == 'CHECKED_IN':
        conn.close()
        return {"message": "Already checked in. Duplicate webhook ignored."}

    # Transition from PENDING to CHECKED_IN
    cursor.execute("UPDATE attendees SET status = 'CHECKED_IN' WHERE qr_code = ?", (payload.qr_code,))
    conn.commit()
    conn.close()
    
    return {"message": "Checked In"}

# 3. UI STATUS CHECK (Frontend polls this to see when to show "Checked In")
@app.get("/api/status/{qr_code}")
def get_status(qr_code: str):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT name, status FROM attendees WHERE qr_code = ?", (qr_code,))
    row = cursor.fetchone()
    conn.close()
    
    if not row:
        raise HTTPException(status_code=404, detail="Attendee not found")
        
    return {"name": row[0], "status": row[1]}

# ==============================================================================
# BACKGROUND WORKER FUNCTION (Processes Redis Queue)
# ==============================================================================
def run_background_worker():
    """This function runs the worker loop"""
    print("🖨️ Background Worker: Starting...")
    
    while True:
        try:
            # Non-blocking check for messages
            message = redis_client.rpop('print_queue')
            
            if message:
                job = json.loads(message)
                qr_code = job['qr_code']
                print(f"✅ Worker: Printing badge for {qr_code}...")
                
                # Simulate printing time
                time.sleep(2)
                
                # Send webhook to ourselves
                print(f"📡 Worker: Sending webhook for {qr_code}...")
                try:
                    # Use localhost because we're calling our own server
                    response = requests.post(
                        "http://127.0.0.1:8000/api/webhook/print-complete", 
                        json={"qr_code": qr_code, "success": True},
                        timeout=5
                    )
                    print(f"✅ Webhook response: {response.status_code}")
                except Exception as e:
                    print(f"❌ Webhook failed: {e}")
            else:
                # No message, wait before checking again
                time.sleep(1)
                
        except Exception as e:
            print(f"❌ Worker error: {e}")
            time.sleep(2)

# Start the background worker thread
print("🚀 Starting Background Worker Thread...")
worker_thread = threading.Thread(target=run_background_worker, daemon=True)
worker_thread.start()
print("✅ Background Worker Thread Started Successfully!")

# ==============================================================================
# REACT UI ENDPOINT
# ==============================================================================
@app.get("/", response_class=HTMLResponse)
def kiosk_ui():
    return """
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <title>Solstice Events Kiosk</title>
        <script src="https://unpkg.com/react@18/umd/react.development.js" crossorigin></script>
        <script src="https://unpkg.com/react-dom@18/umd/react-dom.development.js" crossorigin></script>
        <script src="https://unpkg.com/@babel/standalone/babel.min.js"></script>
        <style>
            * { margin: 0; padding: 0; box-sizing: border-box; }
            body { 
                font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; 
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                min-height: 100vh;
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 20px;
            }
            .kiosk-container { 
                background: white; 
                max-width: 600px; 
                width: 100%;
                padding: 40px; 
                border-radius: 20px; 
                box-shadow: 0 20px 60px rgba(0,0,0,0.3);
            }
            .header { text-align: center; margin-bottom: 30px; }
            .header h1 { 
                font-size: 32px; 
                color: #333; 
                margin-bottom: 10px;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
                -webkit-background-clip: text;
                -webkit-text-fill-color: transparent;
            }
            .header p { color: #666; font-size: 14px; }
            .mode-selector { display: flex; gap: 15px; margin-bottom: 30px; }
            .mode-btn {
                flex: 1; padding: 15px; border: 2px solid #e0e0e0; background: white;
                border-radius: 10px; cursor: pointer; font-weight: 600; transition: all 0.3s; text-align: center;
            }
            .mode-btn.active {
                border-color: #667eea; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white;
            }
            .mode-btn:hover:not(.active) { border-color: #667eea; background: #f5f5f5; }
            .qr-display {
                text-align: center; padding: 30px; background: #f8f9fa;
                border-radius: 15px; margin-bottom: 20px;
            }
            .qr-display img {
                border: 3px solid #667eea; border-radius: 10px; padding: 10px; background: white;
                max-width: 200px;
                height: auto;
            }
            .qr-label { margin-top: 15px; font-size: 14px; color: #666; }
            .attendee-info { margin-top: 10px; font-size: 18px; font-weight: 600; color: #333; }
            .input-field {
                width: 100%; padding: 15px; font-size: 16px; border: 2px solid #e0e0e0;
                border-radius: 10px; margin-bottom: 15px; transition: border-color 0.3s;
            }
            .input-field:focus { outline: none; border-color: #667eea; }
            .select-field {
                width: 100%; padding: 15px; font-size: 16px; border: 2px solid #e0e0e0;
                border-radius: 10px; margin-bottom: 15px; background: white; cursor: pointer;
            }
            .scan-btn {
                width: 100%; padding: 18px; font-size: 18px; font-weight: bold;
                background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white;
                border: none; border-radius: 10px; cursor: pointer; transition: transform 0.2s;
            }
            .scan-btn:hover { transform: translateY(-2px); }
            .status-box {
                margin-top: 25px; padding: 25px; border-radius: 15px; text-align: center;
                font-size: 20px; font-weight: 600; animation: slideIn 0.3s ease-out;
            }
            @keyframes slideIn { from { opacity: 0; transform: translateY(-10px); } to { opacity: 1; transform: translateY(0); } }
            .pending { background: linear-gradient(135deg, #fff3cd 0%, #ffeaa7 100%); color: #856404; border: 2px solid #ffc107; }
            .success { background: linear-gradient(135deg, #d4edda 0%, #c3e6cb 100%); color: #155724; border: 2px solid #28a745; }
            .error { background: linear-gradient(135deg, #f8d7da 0%, #f5c6cb 100%); color: #721c24; border: 2px solid #dc3545; }
            .success-icon { font-size: 60px; margin-bottom: 10px; animation: scaleIn 0.5s ease-out; }
            @keyframes scaleIn { from { transform: scale(0); } 50% { transform: scale(1.2); } to { transform: scale(1); } }
            .error-icon { font-size: 60px; margin-bottom: 10px; }
            .reset-btn {
                margin-top: 15px; padding: 12px 30px; background: white; border: 2px solid #667eea;
                color: #667eea; border-radius: 8px; cursor: pointer; font-weight: 600; transition: all 0.3s;
            }
            .reset-btn:hover { background: #667eea; color: white; }
        </style>
    </head>
    <body>
        <div id="root"></div>

        <script type="text/babel">
            const { useState, useEffect, useRef } = React;

            const attendees = [
                { id: 'ATT001', name: 'Alice Smith' },
                { id: 'ATT002', name: 'Bob Jones' },
                { id: 'ATT003', name: 'Charlie Brown' }
            ];

            function KioskApp() {
                const [mode, setMode] = useState('qr'); 
                const [selectedId, setSelectedId] = useState('ATT001');
                const [manualInput, setManualInput] = useState('');
                const [statusMsg, setStatusMsg] = useState('Ready to scan');
                const [statusClass, setStatusClass] = useState('');
                const [qrCodeDataUrl, setQrCodeDataUrl] = useState('');
                const intervalRef = useRef(null);

                // Generate QR code using a reliable public API
                useEffect(() => {
                    if (mode === 'qr' && selectedId) {
                        setQrCodeDataUrl(`https://api.qrserver.com/v1/create-qr-code/?size=200x200&data=${selectedId}`);
                    }
                }, [mode, selectedId]);

                const stopPolling = () => {
                    if (intervalRef.current) clearInterval(intervalRef.current);
                };

                const pollStatus = (qrCode) => {
                    stopPolling();
                    intervalRef.current = setInterval(async () => {
                        try {
                            const res = await fetch(`/api/status/${qrCode}`);
                            const data = await res.json();
                            
                            if (data.status === 'CHECKED_IN') {
                                setStatusMsg('✅ CHECKED IN SUCCESSFULLY!');
                                setStatusClass('success');
                                stopPolling();
                            } else if (data.status === 'PENDING') {
                                setStatusMsg('⏳ Printing Badge...');
                                setStatusClass('pending');
                            } else {
                                setStatusMsg(`Status: ${data.status}`);
                                setStatusClass('error');
                                stopPolling();
                            }
                        } catch (err) { console.error(err); }
                    }, 1000);
                };

                const handleScan = async () => {
                    const qrCode = mode === 'qr' ? selectedId : manualInput.trim().toUpperCase();
                    
                    if (!qrCode) {
                        setStatusMsg('⚠️ Please enter a valid ID');
                        setStatusClass('error');
                        return;
                    }

                    setStatusMsg('📡 Processing Scan');
                    setStatusClass('pending');
                    
                    try {
                        const res = await fetch('/api/scan', {
                            method: 'POST',
                            headers: { 'Content-Type': 'application/json' },
                            body: JSON.stringify({ qr_code: qrCode })
                        });
                        const data = await res.json();
                        
                        if (data.message && data.message.includes('Error')) {
                            setStatusMsg(`❌ ${data.message}`);
                            setStatusClass('error');
                        } else if (res.ok) {
                            setStatusMsg(' Pending... Badge is printing');
                            setStatusClass('pending');
                            pollStatus(qrCode);
                        } else {
                            setStatusMsg(`❌ ${data.detail || data.message}`);
                            setStatusClass('error');
                        }
                    } catch (err) {
                        setStatusMsg('❌ Network error');
                        setStatusClass('error');
                    }
                };

                const resetKiosk = () => {
                    stopPolling();
                    setStatusMsg('Ready to scan');
                    setStatusClass('');
                    setManualInput('');
                };

                const currentAttendee = attendees.find(a => a.id === selectedId);

                return (
                    <div className="kiosk-container">
                        <div className="header">
                            <h1>🎫 Solstice Events Kiosk</h1>
                            <p>Tech Summit 2026 - Session Check-in</p>
                        </div>

                        <div className="mode-selector">
                            <div className={`mode-btn ${mode === 'qr' ? 'active' : ''}`} onClick={() => { setMode('qr'); resetKiosk(); }}>
                                📱 QR Code Display
                            </div>
                            <div className={`mode-btn ${mode === 'manual' ? 'active' : ''}`} onClick={() => { setMode('manual'); resetKiosk(); }}>
                                ⌨️ Manual Entry
                            </div>
                        </div>

                        {mode === 'qr' ? (
                            <div>
                                <div className="qr-display">
                                    {qrCodeDataUrl && (
                                        <>
                                            <img src={qrCodeDataUrl} alt="QR Code" />
                                            <div className="qr-label">Scan this QR Code</div>
                                            <div className="attendee-info">{currentAttendee?.name}</div>
                                            <div style={{fontSize: '14px', color: '#666', marginTop: '5px'}}>ID: {selectedId}</div>
                                        </>
                                    )}
                                </div>
                                <select className="select-field" value={selectedId} onChange={(e) => setSelectedId(e.target.value)}>
                                    {attendees.map(att => (
                                        <option key={att.id} value={att.id}>{att.name}</option>
                                    ))}
                                </select>
                            </div>
                        ) : (
                            <div>
                                <input
                                    type="text"
                                    className="input-field"
                                    placeholder="Enter Ticket ID (e.g., ATT001)"
                                    value={manualInput}
                                    onChange={(e) => setManualInput(e.target.value)}
                                    onKeyPress={(e) => e.key === 'Enter' && handleScan()}
                                />
                            </div>
                        )}

                        <button className="scan-btn" onClick={handleScan}>
                            {mode === 'qr' ? '🔍 Simulate QR Scan' : '✅ Check In'}
                        </button>

                        {statusClass && (
                            <div className={`status-box ${statusClass}`}>
                                {statusClass === 'success' && (
                                    <div>
                                        <div className="success-icon">✓</div>
                                        <div>{statusMsg}</div>
                                        <button className="reset-btn" onClick={resetKiosk}>Check In Another Attendee</button>
                                    </div>
                                )}
                                {statusClass === 'error' && !statusMsg.includes('Processing') && (
                                    <div>
                                        <div className="error-icon">️</div>
                                        <div>{statusMsg}</div>
                                        <button className="reset-btn" onClick={resetKiosk}>Try Again</button>
                                    </div>
                                )}
                                {statusClass === 'pending' && (
                                    <div>{statusMsg}</div>
                                )}
                            </div>
                        )}
                    </div>
                );
            }

            const root = ReactDOM.createRoot(document.getElementById('root'));
            root.render(<KioskApp />);
        </script>
    </body>
    </html>
    """

# ==============================================================================
# DEMO ONLY: Reset database for testing purposes
# ==============================================================================
@app.get("/reset-database")
def reset_database():
    if os.path.exists('kiosk.db'):
        os.remove('kiosk.db')
        init_db()  # Reinitialize with fresh attendees
        return {"message": "Database reset successfully. All attendees set to NOT_CHECKED_IN"}
    return {"message": "Database not found"}