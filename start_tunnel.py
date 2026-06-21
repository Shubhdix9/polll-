#!/usr/bin/env python3
import os
import time
import subprocess
import logging
from pathlib import Path

# Try to extract the requested subdomain from .env's REDIRECT_URI
# e.g., https://ninety-keys-obey.loca.lt/oauth/callback -> ninety-keys-obey
subdomain = "room76-test"
try:
    env_content = Path(".env").read_text()
    for line in env_content.splitlines():
        if line.startswith("REDIRECT_URI="):
            uri = line.split("=", 1)[1].strip()
            # e.g. https://my-subdomain.loca.lt/
            if ".loca.lt" in uri:
                host = uri.split("//")[1].split("/")[0]
                subdomain = host.split(".loca.lt")[0]
                break
except Exception:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

def start_tunnel():
    cmd = ["npx", "localtunnel", "--port", "8000", "--subdomain", subdomain, "--local-host", "127.0.0.1"]
    logging.info(f"Starting Localtunnel: {' '.join(cmd)}")
    
    while True:
        try:
            process = subprocess.Popen(cmd)
            process.wait()
            logging.warning(f"Localtunnel exited with code {process.returncode}. Restarting in 3 seconds...")
        except KeyboardInterrupt:
            logging.info("Stopping tunnel monitor.")
            if process:
                process.terminate()
            break
        except Exception as e:
            logging.error(f"Tunnel error: {e}")
        
        time.sleep(3)

if __name__ == "__main__":
    start_tunnel()
